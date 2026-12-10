# Troubleshooting

This page is organised by what you see, not by what the tool calls it. Find the
symptom that matches your screen, read what it means, and do the action at the
end of the entry. Every entry ends in an action. Gate ids are kept in the text
so the page is searchable by the name the terminal printed; the full gate
table, with triggers and exit codes, is in [What converts](what-converts.md).

## "It declined my shader"

A decline prints the stage and gate id, the reason, a next step, and
`exit N . nothing written`, followed by an issue link (see
[I think the converter got this wrong](#i-think-the-converter-got-this-wrong)
below). It also writes nothing. Short entries per gate, one action each:

- **`suitability/hlsl-milkdrop`** — HLSL/MilkDrop tokens in code: `frac(`,
  `lerp(`, `texture2D(`/`tex2D(`, `SV_Target`, `Texture2D`, `technique*`, or a
  `floatN`/`halfN main(` entry point. **Do:** rewrite as GLSL, or convert by
  hand; `--force` does not get past this gate.
- **`suitability/glsl-texture2d`** — an ISF source calling
  `texture2D()`/`tex2D()`: "Contains texture2D()/tex2D() (use 'texture()' in
  GLSL)". **Do:** replace the call with `texture(imageTex, uv)` in the source
  and reconvert, or convert by hand. `--force` does not help here either.
- **`suitability/shadertoy-multi-channel`** — "reads 2 distinct iChannels";
  two or more distinct `iChannelN` reads in one body. **Do:** reduce the body
  to one channel, or convert by hand. The channels will not be collapsed onto
  `imageTex` for you, and `--force` does not override this.
- **`suitability/engine-var-redeclaration`** — a top-level declaration of an
  engine variable (`resolution`, `time`, `texCoord`, …). **Do:** delete the
  redeclaration; VS 2 supplies the name. (`--force` gets past suitability
  only to decline at validation, so deleting it is the real fix.)
- **`suitability/too-many-parameters`** — "Too many parameters: 8 (max 7)" on
  a Shadertoy or GLSLSandbox source; **exit 3**. **Do:** bring the counted
  parameters down to seven, or fix their values in the source. `--force` does
  not override this gate at either stage.
- **`convert/isf-feedback-buffer`** — an ISF `INPUTS` or `PASSES` entry with a
  `TARGET`: a feedback buffer VS 2 cannot express in one pass. **Do:** rewrite
  as a single pass with no feedback buffer, or convert by hand. `--force`
  writes a fallback starting point that is very likely broken.
- **`convert/isf-imported-resources`** — a top-level `IMPORTED` dict (bundled
  image files) that the body samples. **Do:** supply the image as an ordinary
  image input, or convert by hand. `--force` writes a fallback starting point.
- **`convert/body-feedback-refs`** — `PASSINDEX` together with
  `bufferA`–`bufferD` / `BufferA`–`BufferD` / feedback references. **Do:** keep
  only the final pass and remove the buffer reads, or convert by hand.
  `PASSINDEX` alone converts; `--force` writes a fallback starting point.
- **`convert/isf-multiple-image-inputs`** — "declares 2 distinct image inputs
  … VS-2 binds a single image to imageTex, so they cannot all be preserved".
  Two or more ISF `INPUTS` entries with `TYPE: "image"`. **Do:** keep one image
  input, or convert by hand. `--force` will not collapse them either (see
  [Two image inputs](#two-image-inputs)).
- **`convert/shadertoy-unrepresentable-channel`** — "iChannel0 is a buffer,
  which VS-2 has no input for"; metadata declaring a channel as a buffer,
  cubemap or keyboard. **Do:** if the channel is really a texture or a sound,
  fix the metadata; otherwise rewrite the shader without it, or convert by
  hand. `--force` does not supply the missing input.
- **`convert/shadertoy-audio-sample-shape`** — see
  [It declined my sound shader](#it-declined-my-sound-shader) below. **Do:**
  rewrite the reads to a covered shape, or convert by hand.
- **`convert/too-many-parameters`** — seven knobs already spent, no slot for
  `react`; **exit 1**, not the suitability exit 3 above. See
  [It declined my sound shader](#it-declined-my-sound-shader). **Do:** free one
  source parameter, or convert by hand.
- **`convert/missing-entry-point`** — "no mainImage() or main() entry point
  found": no `mainImage()` for Shadertoy/plain GLSL, or no `main()` for GLSLSandbox.
  **Do:** add the entry point the format expects, or convert by hand.
  `--force` does not override this gate.
- **`convert/isf-parse-failure`** — an ISF file whose JSON manifest does not
  parse. **Do:** fix the manifest so it parses and reconvert. `--force` writes
  a fallback starting point.
- **`convert/unsupported-format`** — a format name with no body converter
  (API only; no CLI input reaches this gate). **Do:** use an ISF, Shadertoy,
  GLSLSandbox or plain-GLSL source.
- **`validate/structural-validation`** — "Engine variables redeclared at global
  scope", a camelCase parameter name, a malformed manifest: the converted file
  failed the structural validator. **Do:** fix the named problem in the source
  and reconvert. Validation runs after any forced conversion, so `--force`
  cannot get a failing file written.
- **`internal-error`** — an unexpected exception while converting or
  validating. **Do:** report it with the source, the command and the full
  output, using the issue link the decline prints.
- **`shadertoy-channel-uncertainty`** is not a decline: a single `iChannelN`
  read mapped to `imageTex` without evidence converts at exit 0 as
  `unverified:` and the file carries an `UNVERIFIED` marker. **Do:** declare
  the channel in metadata (see [Shadertoy sources](shadertoy.md)), or accept
  the marker; `--strict` declines it at exit 5 and writes nothing.

Exit 3 is the suitability stage only; `convert/...` and `validate/...`
declines exit 1 — that is why `too-many-parameters` above is two entries
([Exit codes](cli.md#exit-codes)). If none of these match what you saw, the
symptoms below are next.

## "VS 2 shows nothing / a black rectangle"

Work these in order; each is a likely cause, not a certainty:

1. **The shader needs an image bound to `imageTex`.** An image-input shader
   samples the image bound to its layer; with no image bound there is nothing
   to draw, and the layer shows black. **Do:** bind an image to the layer in
   VS 2, then look again.
2. **The alpha path is wrong for the shader type.** The converter picks the
   transparency pattern from whether the converted body samples `imageTex`:
   procedural shaders use the `coloredPixels` pattern, image shaders use the
   image's own alpha. Swapping them still validates but renders wrong — alpha
   follows the image's brightness instead of its transparency, which is the
   black rectangle where the alpha should be. **Do:** open the `.frag` and
   check which pattern it carries against what the source does ([Transparency](conversion-rules.md#transparency));
   if they disagree, fix the source's sampling and reconvert, or convert by
   hand.
3. **`--verify` was never run.** A structurally validated file is not compiled
   by the validator, so a file can pass conversion and still draw nothing in
   VS 2. **Do:** run `vs2convert --verify <source>` before opening VS 2 — it
   renders headlessly and fails on an empty, flat or dark result, which is the
   check that would have said so ([`--verify`](cli.md#--verify)).

## "The knobs do nothing"

A knob whose parameter is unread is **dropped**, with a terminal note —
`param 'ghost' dropped: not referenced in the shader body (dead knob)` — so VS 2
never draws a knob that changes nothing ([Dead parameters](conversion-rules.md#dead-parameters)).
Or a `--force` run past a forceable gate emitted the minimal fallback body, so
the knobs you expect were never wired into a real body. **Do:** read the notes
under the verdict line of the run: if the terminal said the parameter was
dropped, make the body read it and reconvert; if the run was forced (look for
`FORCED past a hard conversion gate`), treat the output as a starting point,
not a working shader, and reconvert without `--force` after fixing the gate's
cause.

## "My sound shader does not react in VS 2"

Work these in order; each ends in the check that settles it:

- **Wrong or missing metadata.** Without a declaration the channel is
  unverified as `imageTex`, so VS 2 shows whatever image is bound, not sound.
  **Do:** declare the channel `audio` (`--meta`, a sidecar, or an inline block
  — see [Shadertoy sources](shadertoy.md)), reconvert, and check the terminal
  for the note `audio: iChannel0 is audio: mapped to VS-2's audio input, fftTex`.
  If that note is absent, the declaration did not take.
- **`react` at 0.** The knob scales the read to silence at 0. **Do:** turn
  `react` up — `1.0` is full. (If your source declared `react`, its default
  was forced to `1.0` — see [below](#my-react-loads-at-a-different-value-than-my-source-default) —
  so a loaded `0` is a saved knob position, not the shipped default.)
- **No audio input wired in VS 2.** The converted file reads `fftTex`; the
  layer still needs its audio/spectrum source. **Do:** wire the audio input to
  the layer in VS 2, then retest with sound playing.
- **A passing `--verify` told you so.** It did not: `--verify` binds a
  synthetic `fftTex` so the file compiles and draws, but the CLI never runs
  the quiet-versus-loud comparison, so a pass proves the file compiles and
  draws, not that it reacts. **Do:** judge the reaction by eye in VS 2 with
  sound playing.

## "It declined my sound shader"

Two named causes, both exit 1 and neither `--force`-able:

- **`convert/shadertoy-audio-sample-shape`** — "a channel declared `audio` is
  used in a sample shape the converter does not handle (iChannel0): refusing
  rather than letting the imageTex rename sample the wrong texture". The
  declared channel is used in a shape the rewrite does not cover — `textureGrad(...)`,
  or the sampler handed to a helper function. **Do:** convert that read by
  hand, or reshape the source to a direct `texture(...)`, `textureLod(...)` or
  `texelFetch(...)` sample on the channel and reconvert.
- **`convert/too-many-parameters`** — "a channel declared `audio` needs room
  for its `react` knob, but the source already spends all 7 parameter slots".
  Seven knobs already spent, no slot for `react`. **Do:** free one source
  parameter (drop it, or fix its value in the source) and reconvert, or convert
  by hand. This is the convert-stage exit 1, not the suitability exit 3 for
  over-budget sources generally.

## "The waveform looks wrong / synthetic"

Expected, and labelled: VS 2 supplies no waveform, so the bottom row of the
audio reader is a stand-in derived from the spectrum level — the conversion's
`audio:` note and the reader's own comments in the file both say so. **Do:**
nothing to the source; judge the spectrum row, and know the waveform row is an
approximation ([Converting a sound channel](conversion-rules.md#converting-a-sound-channel)).

## "My `react` loads at a different value than my source default"

By design on a declared-audio conversion: a source `react` default is forced
to `1.0` so the sound read starts full, stated in a terminal deviation warning
— `source parameter \`react\` default 0.25 forced to 1.0 … (DEVIATION: source 0.25,
shipped 1.0; …)`. **Do:** set the knob in VS 2 after loading if you need the
old default.

## "It looks different from the original"

What the tool does not promise, in the same words as
[What converts](what-converts.md#what-validated-means): a passing render is
evidence the file compiles and draws under the harness's synthetic inputs —
not proof the conversion matches the source shader — and the `UNVERIFIED`
marker names the part it could not prove. For a declared sound channel there
is no marker for the waveform stand-in: the `audio:` notes and the file's own
comments name it instead, deliberately — so do not search the file for a
marker that is absent by design. **Do:** compare the converted file against
the original in VS 2 side by side; check the file for a `// UNVERIFIED:` line
after the manifest, and check the terminal notes for what was baked, dropped
or approximated; then fix the source or the metadata and reconvert.

## "Exit 2" / render verification unavailable

You see `render verification unavailable: No module named 'moderngl'
(rendering needs moderngl+numpy+Pillow; install vs2convert[render])` and
`exit 2`, or the same exit 2 with no usable GL context. That is the missing
render extra, not a shader failure — and nothing is written on that path. CI
and headless machines hit this by design. **Do:** install the render extra
(`vs2convert[render]` — see [Render verification](install.md#render-verification)),
or drop `--verify` and convert normally without the render check.

## "Would overwrite"

You see `refusing to overwrite the input` / `the output path is the input
file: ok.fs` and `exit 4 . nothing written`. The output path equals the input
— including the default `.frag` colliding with a `.frag` input, where
`vs2convert ok.frag` would write to `ok.frag` itself. **Do:** pass a different
output filename, for example `vs2convert ok.frag out.frag`.

## "Two image inputs"

`convert/isf-multiple-image-inputs`: "declares 2 distinct image inputs (src0,
src1): VS-2 binds a single image to imageTex, so they cannot all be
preserved", exit 1, nothing written. The tool will not collapse them onto one
sampler, because which image wins would be a guess that silently changes the
shader — and `--force` will not either. **Do:** keep one image input and
convert the rest by hand, or convert the whole shader by hand.

## "I think the converter got this wrong"

A decline prints its own report link: `Report this with the source:` followed
by a GitHub issue URL for this repo. A report is actionable with three things:
the source, the command you ran, and the full output. A wrong conversion that
did **not** decline is the most valuable report of all — it means a gate that
should have fired did not. **Do:** open the issue link from the decline (or
file the issue with the source, the command and the full output attached); if
nothing declined, say what looks wrong against the original and include the
same three things.
