"""Optional Shadertoy pass/channel metadata, supplied alongside the code.

WHY THIS EXISTS
---------------
A Shadertoy ".txt" paste is the shader BODY only. Everything that makes a
Shadertoy shader what it is - how many passes, which pass writes the screen,
and crucially what each iChannel is bound to - lives in the web UI, not in
the file. Shadertoy's own guidance is to inspect the pass configuration
before assuming what a channel holds, because a channel may be a texture, a
feedback buffer, a cubemap, video, keyboard or audio.

The site being unavailable makes that inspection harder, not the problem
easier. So rather than guess, the converter accepts a small JSON sidecar
that states what the body needs, and downgrades its confidence when it is
absent.

HOW TO SUPPLY IT
----------------
Any of these, all equivalent:

  1. A sidecar file next to the body: `my-shader.stmeta.json` or
     `my-shader.shadertoy.stmeta.json` beside `my-shader.shadertoy`, or any
     single `*.stmeta.json` in the directory.
  2. A JSON block in the first /*...*/ comment block of the .txt, wherever
     it sits (only that first block is tried):

         /*{
             "passes": 1,
             "final_pass": 0,
             "channels": {"iChannel0": {"sampler": "texture",
                                       "source": "a user-supplied image"}}
         }*/
         ... body follows ...

  3. `--meta path/to/file.json` on the command line.

WHAT IT RESOLVES
----------------
  channels  : replaces the UNVERIFIED warning with a CONFIRMED one when the
              sampler is an ordinary user image, reports AUDIO when it is the
              sound channel (converted against `fftTex`), or refuses when the
              channel is a buffer/cubemap/keyboard.
  author / credit / license / url : optional source provenance. `author` (or
              `credit` when no author is given) becomes the manifest author;
              the credit/license also emit as a body comment. Missing fields
              leave the manifest author empty - the converter never claims
              authorship.
  passes / final_pass / uniforms : accepted but ignored. No pass is ever
              selected from them; the supplied body is converted as-is.

Only `channels` changes the safety verdict; without it, the conversion still
happens, just marked unverified.
"""

import json
import os
import re

# Sampler kinds VS-2 can bind. VS-2 binds one image to `imageTex`.
REPRESENTABLE_SAMPLERS = {'texture', 'image', 'video', '2d'}
# Refused: VS-2 has no input for these.
UNREPRESENTABLE_SAMPLERS = {'buffer', 'cube', 'cubemap', 'keyboard'}
# A third kind, neither an image nor a refusal: VS-2's `fftTex` is the sound
# sampler, and the generator emits a Shadertoy-shaped reader against it.
AUDIO_SAMPLERS = {'audio'}

_META_BLOCK_RE = re.compile(r'/\*(.*?)\*/', re.DOTALL)


def find_meta_file(body_path):
    """Sidecar next to the body: <stem>.stmeta.json or <full-filename>.stmeta.json,
    else a lone one nearby.

    `None` means there is no file (stdin); only --meta and the inline block
    can supply metadata then.
    """
    if not body_path:
        return None
    stem, _ = os.path.splitext(body_path)
    for cand in (stem + '.stmeta.json', body_path + '.stmeta.json'):
        if os.path.exists(cand):
            return cand
    d = os.path.dirname(os.path.abspath(body_path)) or '.'
    try:
        found = [f for f in os.listdir(d) if f.endswith('.stmeta.json')]
    except OSError:
        return None
    return os.path.join(d, found[0]) if len(found) == 1 else None


def meta_from_source(source):
    """The first /*...*/ block in the .txt, wherever it is, parsed as JSON."""
    m = _META_BLOCK_RE.search(source)
    if not m:
        return None
    try:
        data = json.loads(m.group(1).strip())
    except (json.JSONDecodeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def load_meta(body_path, source, explicit=None):
    """Resolve metadata from, in order: --meta, sidecar, inline block.

    Returns (meta_dict_or_None, where_it_came_from).
    """
    if explicit:
        if not os.path.exists(explicit):
            raise ValueError('meta file not found: %s' % explicit)
        with open(explicit) as f:
            return json.load(f), explicit
    path = find_meta_file(body_path)
    if path:
        with open(path) as f:
            return json.load(f), path
    inline = meta_from_source(source)
    if inline is not None:
        return inline, 'inline block'
    return None, None


def resolve_channels(meta, channels_found):
    """Decide the safety verdict for each iChannel the body reads.

    Returns (status, notes) where status is:
      'confirmed'    - metadata says it is an ordinary image; safe
      'unverified'   - no metadata; we are guessing
      'audio'        - metadata says the sound channel; emits against fftTex
      'unrepresentable' - metadata says buffer/cubemap/keyboard; refuse
    """
    if not meta or 'channels' not in meta:
        return 'unverified', []
    declared = meta.get('channels') or {}
    notes = []
    worst = 'confirmed'
    for ch in channels_found:
        entry = declared.get('iChannel%s' % ch) or declared.get(ch) or {}
        sampler = str(entry.get('sampler', '')).strip().lower()
        if not sampler:
            notes.append('iChannel%s: declared but no sampler given' % ch)
            worst = 'unverified' if worst == 'confirmed' else worst
        elif sampler in UNREPRESENTABLE_SAMPLERS:
            notes.append('iChannel%s is a %s, which VS-2 has no input '
                         'for' % (ch, sampler))
            worst = 'unrepresentable'
        elif sampler in AUDIO_SAMPLERS:
            notes.append("iChannel%s is audio: mapped to VS-2's audio input, "
                         "fftTex" % ch)
            if worst != 'unrepresentable':
                worst = 'audio'
        elif sampler in REPRESENTABLE_SAMPLERS:
            src = entry.get('source', '')
            notes.append('iChannel%s confirmed: %s%s'
                         % (ch, sampler,
                            ' (%s)' % src if src else ''))
    return worst, notes
