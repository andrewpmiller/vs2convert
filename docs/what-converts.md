# What converts

This page is the honest map to run before you run the tool: which inputs it
accepts, the one-image and seven-parameter limits, every decline by name, and
the places where a conversion is an approximation rather than a faithful
rewrite. If your shader will convert, this page should let you predict it;
if it will decline, it should say which gate, whether `--force` helps, and
what to do instead.

## Inputs

`vs2convert` accepts ISF, Shadertoy and GLSLSandbox sources (a plain GLSL body
with a `mainImage()` or `main()` entry point takes the Shadertoy path).

HLSL is a different language, and MilkDrop additionally needs multi-pass
rendering, which VS 2 cannot express. Neither decline is narrowness in this
tool: there is no single-pass VS 2 form to emit. Detection looks for these
tokens in code (comments are stripped first, so a comment mentioning them
converts normally):

- `frac(`
- `lerp(`
- `texture2D(`, `tex2D(`
- `SV_Target`, `Texture2D`, `technique`, `technique10`, `technique11`
- `(float|half)[234](x[234])? main(` — for example `float4 main(` or
  `half2 main(`

For an ISF source, `texture2D(`/`tex2D(` is reported under its own gate,
`glsl-texture2d`; on any other source the same token is `hlsl-milkdrop`.

An unusual HLSL file that uses none of these tokens can slip through
detection. Only `--verify` is likely to catch it, by failing to render.

## One image

VS 2 binds one image, exposed to the body as `imageTex`. So:

- an ISF source with **two or more** `INPUTS` entries of `TYPE: "image"` is
  declined (`isf-multiple-image-inputs`) rather than silently collapsing
  them onto one sampler;
- a Shadertoy body reading **two or more distinct** `iChannelN` slots is
  declined (`shadertoy-multi-channel`) for the same reason;
- a single image input, or a single channel read, converts. A single image
  input never becomes a parameter: the image is implicit.

## Sound channels declared `audio`

A Shadertoy channel the metadata declares `audio` **converts**. It reads
VS 2's `fftTex` through an emitted `stAudioTex` reader, and gains a `react`
knob — default `1.0`, so it reacts on load; `0` silences the read. There is
no wholesale decline of the `audio` sampler: VS 2 has `fftTex`, and the
mapping is implemented. Two conditions gate it:

- **The sample shape is one the rewrite covers.** `texture(...)` on the
  channel, `textureLod(...)` (bias/lod dropped) and `texelFetch(...)`
  (mapped onto the 512-wide row) convert. Anything else — `textureGrad(...)`,
  or passing the channel sampler into a helper function — declines with
  `shadertoy-audio-sample-shape`, because leaving the identifier behind
  would let the image rename sample the wrong texture.
- **A `react` slot exists.** If the source has a free parameter slot, the
  knob is added. If the source already declares a parameter named `react`,
  that parameter is reused and its default is forced to `1.0`, with a
  terminal warning stating the deviation (source default, shipped default,
  and the resulting read gain). If all seven slots are already spent by
  other parameters, the source declines at the convert stage
  (`convert/too-many-parameters`, exit 1 — not the suitability exit 3
  below). `--force` overrides neither audio decline.

With no metadata at all, the same channel stays unverified: it converts as
a plain `imageTex` image and the file carries an `UNVERIFIED` marker. That
guess is what declaring the channel `audio` settles. See
[Shadertoy sources](shadertoy.md) for the metadata forms.

## Seven parameters

A VS 2 manifest carries at most seven parameters — seven knobs. What counts
toward the budget:

- the names in a Shadertoy `"parameters"` block, if one is present;
- otherwise, custom `uniform` declarations (this is also how a GLSLSandbox
  source is counted).

What does **not** count is whatever VS 2 supplies itself: `time`,
`resolution`, `texCoord`, `color`, `alpha`, `imageTex`, `imageResolution`
and `fftTex` cost nothing.

Exactly seven converts. Eight does not — but what happens at eight depends
on the source format, and the two treatments are not the same.

### The asymmetry, stated plainly

A Shadertoy or GLSLSandbox source over the budget is **declined**: its
parameter block or uniform declarations count, the count is checked at the
suitability stage, and the run exits 3 with nothing written.

An ISF source over the budget is **baked**: eligible numeric inputs become
knobs up to seven, and each surplus one is baked into the body at its source
default, named on the terminal (on the terminal only — the written `.frag`
contains no baked list, only the substituted values). Image, non-numeric
and speed-named inputs are settled before the budget is applied, so the
seven knobs are the first seven eligible inputs, not simply the first seven
inputs in the file.

Same limit, two treatments, and the ISF one is the friendlier. The decline
is not a safety property the ISF path lacks; it is simply stricter for
Shadertoy and GLSLSandbox sources. Do not read it as one being safer.

The declared-audio case above is a third shape of the same limit: seven
source parameters plus a sound channel declines at the convert stage (exit
1) for want of a `react` slot, even though the count itself passed
suitability.

## Every decline: the 17 gates

There are 17 gates. Eight of them cannot be overridden by `--force` at all
(marked **No** below); a ninth, `structural-validation`, is **No** in effect,
because validation runs after any forced conversion. `--force` on a
forceable gate proceeds with a warning at the suitability stage, or emits a
minimal fallback body at the convert
stage; it never overrides the structural validator, so a forced result that
fails validation still declines. See [the command line](cli.md#--force) for
the flag itself.

| Gate | What triggers it | `--force`? | What to do instead |
|---|---|---|---|
| `hlsl-milkdrop` (suitability, exit 3) | HLSL/MilkDrop tokens in code: `frac(`, `lerp(`, `texture2D(`/`tex2D(`, `SV_Target`, `Texture2D`, `technique*`, or a `floatN`/`halfN main(` entry point | **No** | Rewrite as GLSL, or convert by hand. MilkDrop additionally needs multi-pass, which VS 2 cannot express. |
| `isf-feedback-buffer` (convert, exit 1) | ISF `INPUTS` entry with `TARGET`, or a `PASSES` entry with `TARGET` | Yes | Rewrite as a single pass with no feedback buffer, or convert by hand. `--force` writes a fallback starting point that is very likely broken. |
| `isf-imported-resources` (convert, exit 1) | A top-level `IMPORTED` dict in the ISF JSON (bundled image files) that the body samples | Yes | Supply the image as an ordinary host image input instead, or convert by hand. `--force` writes a fallback starting point. |
| `glsl-texture2d` (suitability, ISF-labelled, exit 3) | A `texture2D()` or `tex2D()` call in an ISF source | **No** | Replace the call with `texture(imageTex, uv)` in the source, then convert; or convert by hand. See the known-limits section below — this one is the tool being narrow. |
| `shadertoy-multi-channel` (suitability, exit 3) | Two or more distinct `iChannelN` reads in one body | **No** | Reduce the body to one channel (merge or bake the others by hand), or convert by hand. The channels will not be collapsed onto `imageTex` for you. |
| `body-feedback-refs` (convert, exit 1) | `PASSINDEX` together with `bufferA`–`bufferD` / `BufferA`–`BufferD` / feedback references in the body | Yes | Keep only the final pass and remove the buffer reads, or convert by hand. `--force` writes a fallback starting point. `PASSINDEX` alone converts; it is only the feedback reads that trip this gate. |
| `isf-multiple-image-inputs` (convert, exit 1) | Two or more ISF `INPUTS` entries with `TYPE: "image"` | **No** | Keep one image input, or convert by hand. One image becomes `imageTex`; the rest have nowhere to bind. |
| `shadertoy-unrepresentable-channel` (convert, exit 1) | Metadata declaring a channel as a buffer, cubemap or keyboard | **No** | If the channel is really a texture or sound, fix the metadata. A buffer, cubemap or keyboard channel has no VS 2 input at all; rewrite the shader without it, or convert by hand. |
| `shadertoy-audio-sample-shape` (convert, exit 1) | A channel declared `audio` is read in a shape the rewrite does not cover: an `iChannelN` identifier survives the audio sample rewrite (for example `textureGrad(...)`, or the sampler passed to a helper) | **No** | Rewrite the reads as `texture(...)`, `textureLod(...)` or `texelFetch(...)` directly on the declared channel, or convert by hand. |
| `shadertoy-channel-uncertainty` (convert, exit 0 — not a decline) | A single `iChannelN` read mapped to `imageTex` without metadata saying what the channel holds | n/a — converts either way | Supply metadata declaring the channel (see [Shadertoy sources](shadertoy.md)), or accept the `UNVERIFIED` marker in the file. `--strict` declines it with exit 5 and writes nothing. |
| `engine-var-redeclaration` (suitability, exit 3) | A top-level declaration of an engine variable (`resolution`, `time`, `texCoord`, …) | Yes, past suitability only | Delete the redeclaration; VS 2 supplies the name. Note the forced path then declines at validation (`validate/structural-validation`), so deleting it is the real fix either way. |
| `too-many-parameters` (suitability, exit 3; convert, exit 1) | More than seven counted parameters; or a channel declared `audio` with all seven slots spent and no room for `react` | **No**, at either stage | Bring the counted parameters down to seven — drop extras, or fix their values in the source. For the audio case, free one slot so `react` fits. An over-budget ISF source does not reach this gate at all — it is baked instead (see the asymmetry above). |
| `missing-entry-point` (convert, exit 1) | No `mainImage()` for a Shadertoy or plain-GLSL body, or no `main()` for GLSLSandbox | **No** | Add the entry point the format expects, or convert by hand. |
| `isf-parse-failure` (convert, exit 1) | An ISF file whose JSON manifest does not parse | Yes | Fix the `INPUTS` manifest so it parses. `--force` writes a fallback starting point. |
| `unsupported-format` (convert, API only) | A format name that has no body converter | Yes, by membership | Use an ISF, Shadertoy, GLSLSandbox or plain-GLSL source. No CLI input reaches this gate: format detection only ever names formats that have a converter, and MilkDrop is refused earlier. |
| `structural-validation` (validate, exit 1) | The converted `.frag` fails the structural validator (for example a redeclared engine variable, a camelCase parameter name, or a malformed manifest) | **No**, in effect | Fix the named problem in the source and reconvert. Validation runs after any forced conversion, so `--force` cannot get a failing file written. |
| `internal-error` (convert/validate boundary, API) | An unexpected exception while converting or validating | n/a | Report it with the source; the decline line carries an issue link. Well-formed sources do not reach this gate. |

Exit 3 is the suitability stage only; `convert/...` and `validate/...`
declines exit 1. That is why `too-many-parameters` carries two codes: over
budget at suitability exits 3, while the audio-slot case at the convert
stage exits 1. See [Exit codes](cli.md#exit-codes).

## Known limits: three kinds of "no"

These are kept apart on purpose. They are not one decline list.

### True gaps

- **`glsl-texture2d` is the tool being narrow, not VS 2 being unable.** An
  ISF source calling `texture2D(...)` or `tex2D(...)` declines at exit 3,
  with and without `--force`, even though `texture()` is the GLSL mapping
  and the rename is mechanical. Reproduced directly:

  ```text
  $ vs2convert tex2d.fs
  [X] tex2d.fs - declined
      suitability/glsl-texture2d: Contains texture2D()/tex2D() (use
      'texture()' in GLSL)
        Replace texture2D()/tex2D() with texture(imageTex, uv), or
      convert by hand.
      exit 3 . nothing written
  ```

  Replace the call in the source and the same shader converts (subject to
  the other gates). If you know that answer, the decline is the tool's
  narrowness — do not mistake it for a limit in VS 2.

- **Buffer, cubemap and keyboard channels have no VS 2 input at all.** When
  the metadata declares a channel as one of these, the converter declines
  (`shadertoy-unrepresentable-channel`) rather than guessing it is an
  image. No flag supplies the missing input, because VS 2 has nowhere to
  bind it.

### Approximations

These convert, and are stated as approximations, not presented as faithful:

- **The waveform row of the audio reader is a stand-in.** VS 2 supplies no
  waveform, so the emitted `stAudioTex` derives the waveform row from the
  spectrum level. The conversion prints an `audio:` note saying so, and the
  emitted reader carries the same statement in its comments. There is no
  `UNVERIFIED` marker for this approximation, on the terminal or in the
  file — the note is the disclosure.
- **The `hzToX` FFT axis is a fixed default, not a tuned mapping.** It
  assumes 20–24000 Hz with log spacing, is untuned below 100 Hz (the log law
  does not describe that range), and its top should track the host rate's
  Nyquist — 24000 at 48 kHz, 22050 at 44.1 kHz. The emitted reader states
  that these constants were measured on VS 2 2.4.0 at 48 kHz and tells you
  to recalibrate on another build. Treat frequency placement below 100 Hz
  as approximate.

### Deliberate declines

These are declines where a guess or a collapse would silently change the
shader, so the tool declines and names the gate. The table above gives the
remedy for each row; in short:

- **Multi-channel reads and multiple image inputs** decline rather than
  collapse two channels or two images onto one `imageTex`
  (`shadertoy-multi-channel`, `isf-multiple-image-inputs`). Keep one, or
  convert by hand.
- **Unrepresentable channels** decline rather than being guessed as images
  (`shadertoy-unrepresentable-channel`) — see the true gap above for why no
  input exists.
- **An audio sample shape the rewrite cannot express** declines
  (`shadertoy-audio-sample-shape`), because the leftover identifier would
  otherwise be renamed to `imageTex` and sample the wrong texture. Rewrite
  the reads to a covered shape, or convert by hand.
- **A declared-audio source with no `react` slot** declines
  (`convert/too-many-parameters`, exit 1). Free a slot by dropping a
  parameter, or fix an extra's value in the source.
- **Suitability over-budget sources** decline (`suitability/too-many-parameters`,
  exit 3): Shadertoy and GLSLSandbox sources over seven counted parameters.
  Bring the count down to seven, or fix extras' values in the source. This is stricter than the ISF
  treatment, not safer than it.
- **A missing entry point** declines (`missing-entry-point`): no
  `mainImage()` or `main()` to wrap. Add the entry point, or convert by
  hand.

## What "validated" means

A successful run says `validated`. That word has a narrow meaning:

- **The structural validator checks the manifest and the shape of the
  body.** It does not compile the GLSL. A file can be validated and still
  not compile in VS 2 — validation is a structural check, not a build.
- **`--verify` renders and measures.** It reports luminance mean, spread,
  alpha and motion, and fails on an empty, flat, dark or (for a shader whose
  manifest declares movement) frozen result. For a sound shader it binds a
  synthetic `fftTex`, so the file compiles and draws — but the CLI never
  calls the quiet-versus-loud comparison (`run_audio_reaction`), so a
  passing `--verify` does **not** prove the shader reacts to sound. And a
  shader whose manifest does not declare movement can pass without moving
  at all.

So a passing render is evidence the file works under the harness's synthetic
inputs and draws something that moves (when movement is declared). It is
not proof the conversion matches the source shader, and it is not proof
a sound shader reacts to sound. Your eyes in VS 2 still judge both.

## Measured coverage

Measured against candidate `959787b` (the frozen pre-release commit these
docs were written against), over the development corpus this project
converts against — 56 discovered sources: the 48-source corpus (41 ISF + 7
GLSLSandbox) plus 8 test fixtures. The split settles an older disagreement
between two sweeps (45/11 against 45/13) at **45 converted, 11 declined, 0
errors** over the 56. Of the 48 corpus sources alone, 38 convert and 10
decline; the 11th decline is a fixture, not a corpus source.

Run from the development repo root — first the source count, then the
census itself (the full API: suitability, convert, validate; no rendering;
an `internal-error` rejection counts as an error):

```sh
$ ../vs2convert/.venv/bin/python vs2_convert/tests/count_corpus.py
corpus 48 = 41 ISF + 7 GLSLSandbox (+ 8 fixtures, 56 discovered)
$ ../vs2convert/.venv/bin/python - <<'PY'
import sys
sys.path.insert(0, 'vs2_convert/tests')
from collections import Counter
from corpus_scan import discover, sources
from vs2convert.api import convert
ok = declined = error = 0
gates = Counter()
for d in discover():
    for s in sources(d):
        text = open(s, encoding='utf-8-sig', errors='ignore').read()
        r = convert(text, name=s)
        if r.ok:
            ok += 1
        elif r.rejections and any(x.stage == 'convert' and x.gate == 'internal-error' for x in r.rejections):
            error += 1
        else:
            declined += 1
            for x in r.rejections:
                gates[f'{x.stage}/{x.gate}'] += 1
print(f'API CENSUS: sources={ok+declined+error} ok={ok} declined={declined} error={error}')
print('DECLINE GATES:', dict(gates))
PY
API CENSUS: sources=56 ok=45 declined=11 error=0
DECLINE GATES: {'convert/isf-feedback-buffer': 6, 'suitability/glsl-texture2d': 3, 'convert/isf-multiple-image-inputs': 1, 'suitability/shadertoy-multi-channel': 1}
```

Two corpus patterns account for 9 of the 11 declines: ISF feedback buffers,
and ISF files still calling `texture2D(...)`. Those are the corpus's common
shapes, with the same remedies the table above names.
