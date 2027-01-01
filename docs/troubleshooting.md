# Troubleshooting

*Part of the [vs2convert](../README.md) documentation.*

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

- **`suitability/hlsl-milkdrop`** covers HLSL/MilkDrop tokens in code: `frac(`,
  `lerp(`, `texture2D(`/`tex2D(`, `SV_Target`, `Texture2D`, `technique*`, or a
  `floatN`/`halfN main(` entry point. **Do.** Rewrite as GLSL, or convert by
  hand; `--force` does not get past this gate.
- **`suitability/glsl-texture2d`** covers an ISF source calling
  `texture2D()`/`tex2D()`: "Contains texture2D()/tex2D() (use 'texture()' in
  GLSL)". **Do.** Replace the call with `texture(imageTex, uv)` in the source
  and reconvert, or convert by hand. `--force` does not help here either.
- **`suitability/shadertoy-multi-channel`** covers the message "reads 2 distinct iChannels";
  two or more distinct `iChannelN` reads in one body. **Do.** Reduce the body
  to one channel, or convert by hand. The channels will not be collapsed onto
  `imageTex` for you, and `--force` does not override this.
- **`suitability/engine-var-redeclaration`** covers a top-level variable
  declaration of an engine variable (`resolution`, `time`, `texCoord`,
  and others). **Do.** Delete the
  redeclaration; VS 2 supplies the name. (`--force` gets past suitability
  only to decline at validation, so deleting it is the real fix.) A user
  function named like an engine variable, a GLSL ES 3.00 built-in (such as
  `round`; a VS 2 error), or a legacy GLSL built-in (`noise1` to `noise4`; a
  portability hazard only) is renamed instead and does not decline.
- **`suitability/too-many-parameters`** covers the message "Too many parameters: 8 (max 7)" on
  a Shadertoy or GLSLSandbox source; **exit 3**. **Do.** Bring the counted
  parameters down to seven, or fix their values in the source. `--force` does
  not override this gate at either stage.
- **`convert/isf-feedback-buffer`** covers an ISF `INPUTS` or `PASSES` entry with a
  `TARGET` that is not a tiny (≤8×8 px) persistent float **scalar
  accumulator buffer**. True feedback and full-resolution intermediates are
  what VS 2 cannot express in one pass.
  **Do.** Rewrite
  as a single pass with no feedback buffer, or convert by hand. A tiny
  persistent float TARGET pass is flattened instead (see [Scalar accumulator
  buffers](what-converts.md#scalar-accumulator-buffers)); anything the
  flattener cannot classify declines here. `--force`
  writes a fallback starting point that is very likely broken.
- **`convert/isf-imported-resources`** covers a top-level `IMPORTED` dict (bundled
  image files) that the body samples. **Do.** Supply the image as an ordinary
  image input, or convert by hand. `--force` writes a fallback starting point.
- **`convert/body-feedback-refs`** covers `PASSINDEX` together with
  `bufferA` to `bufferD`, `BufferA` to `BufferD`, or feedback references.
  **Do.** Keep
  only the final pass and remove the buffer reads, or convert by hand.
  `PASSINDEX` alone converts; `--force` writes a fallback starting point.
- **`convert/isf-multiple-image-inputs`** covers the message "declares 2
  distinct image inputs ... VS-2 binds a single image to imageTex, so
  they cannot all be preserved".
  Two or more ISF `INPUTS` entries with `TYPE: "image"`. **Do.** Keep one image
  input, or convert by hand. `--force` will not collapse them either (see
  [Two image inputs](#two-image-inputs)).
- **`convert/shadertoy-unrepresentable-channel`** covers the message "iChannel0 is a buffer,
  which VS-2 has no input for"; metadata declaring a channel as a buffer,
  cubemap or keyboard. **Do.** If the channel is really a texture or a sound,
  fix the metadata; otherwise rewrite the shader without it, or convert by
  hand. `--force` does not supply the missing input.
- **`convert/shadertoy-audio-sample-shape`**. See
  [It declined my sound shader](#it-declined-my-sound-shader) below.
  **Do.** Rewrite the reads to a covered shape, or convert by hand.
- **`convert/too-many-parameters`** covers seven knobs already spent and no slot for
  `react`; **exit 1**, not the suitability exit 3 above. See
  [It declined my sound shader](#it-declined-my-sound-shader). **Do.** Free one
  source parameter, or convert by hand.
- **`convert/missing-entry-point`** covers the message "no mainImage()
  or main() entry point found". The source has no `mainImage()` for a
  Shadertoy or plain GLSL body. It has no `main()` for a GLSLSandbox
  source.
  **Do.** Add the entry point the format expects, or convert by hand.
  `--force` does not override this gate.
- **`convert/isf-parse-failure`** covers an ISF file whose JSON manifest does not
  parse. **Do.** Fix the manifest so it parses and reconvert. `--force` writes
  a fallback starting point.
- **`convert/unsupported-format`** covers a format name with no body converter
  (API only; no CLI input reaches this gate). **Do.** Use an ISF, Shadertoy,
  GLSLSandbox or plain-GLSL source.
- **`convert/glsl-compile`** covers emitted GLSL that fails to compile; the
  message names the first compiler error and its line in the emitted file.
  **Do.** Fix that error at the reported line in the source and reconvert,
  or convert by hand. `--force` does not override this gate.
- **`validate/structural-validation`** covers "Engine variables
  redeclared at global scope", a camelCase parameter name, a malformed
  manifest, and a manifest author that is a converter/tool name:
  `Manifest author is the converter/tool name, not the source author; credit
  the source author or leave author empty`. The converted file failed the
  structural validator. **Do.** Fix the named problem in the source
  and reconvert. Validation runs after any forced conversion, so `--force`
  cannot get a failing file written.
- **`internal-error`** covers an unexpected exception while converting or
  validating. **Do.** Report it with the source, the command and the full
  output. Use the issue link the decline prints.
- **`shadertoy-channel-uncertainty`** is not a decline. A single
  `iChannelN` read maps to `imageTex` without evidence. It converts at
  exit 0 as
  `unverified:` and the file carries an `UNVERIFIED` marker. **Do.** Declare
  the channel in metadata (see [Shadertoy sources](shadertoy.md)), or accept
  the marker; `--strict` declines it at exit 5 and writes nothing.

Exit 3 is the suitability stage only. `convert/...` and `validate/...`
declines exit 1. That is why the list above has two
`too-many-parameters` entries. See [Exit codes](cli.md#exit-codes). If
none of these match what you saw, the symptoms below are next.

## "VS 2 shows nothing / a black rectangle"

Work these in order; each is a likely cause, not a certainty:

1. **The shader needs an image bound to `imageTex`.** An image-input shader
   samples the image bound to its layer; with no image bound there is nothing
   to draw, and the layer shows black. **Do.** Bind an image to the layer in
   VS 2, then look again.
2. **The alpha path is wrong for the shader type.** The converter picks the
   transparency pattern from whether the converted body samples
   `imageTex`. Procedural shaders use the `coloredPixels` pattern. Image
   shaders use the image alpha. Swapping the patterns still validates.
   It renders wrong. Alpha follows the image brightness. It does not
   follow image transparency. That produces the black rectangle where
   alpha should be. **Do.** Open the `.frag`. Check which pattern it
   carries. Compare that pattern with what the source does. See
   [Transparency](conversion-rules.md#transparency). If they disagree,
   fix the source sampling and reconvert, or convert by hand.
3. **`--verify` was never run.** The compile gate proves the emitted GLSL
   compiles, and the structural validator checks its shape, but neither
   renders it. A file can compile and still draw nothing in VS 2. **Do.**
   Run `vs2convert --verify <source>` before
   opening VS 2. It renders headlessly. It fails on an empty, flat or
   dark result. That check would have said so. See
   [`--verify`](cli.md#--verify).

## "The knobs do nothing"

A knob whose parameter is unread is **dropped**. The converter prints a
terminal warning. It reads `param 'ghost' dropped: not referenced in
the shader body (dead knob)`. VS 2 never draws a knob that changes
nothing. See [Dead parameters](conversion-rules.md#dead-parameters). A
`--force` run past a forceable gate can emit the minimal fallback body.
The knobs you expect were never wired into a real body. **Do.** Read the
warnings under the verdict line of the run. If the terminal said the
parameter was dropped, make the body read it and reconvert. If the run
was forced, look for `FORCED past a hard conversion gate` in the warnings.
Treat the converted shader as a starting point. It is not a working shader. Fix
the gate cause. Reconvert without `--force`.

## "My sound shader does not react in VS 2"

Work these in order; each ends in the check that settles it:

- **Wrong or missing metadata.** Without a declaration the channel is
  unverified as `imageTex`. VS 2 shows whatever image is bound. It does
  not show sound. **Do.** Declare the channel `audio`. Use `--meta`, a
  sidecar, or an inline block. See [Shadertoy sources](shadertoy.md).
  Reconvert. Check the terminal for the warning `audio: iChannel0 is audio:
  mapped to VS-2's audio input, fftTex`. If that warning is absent, the
  declaration did not take.
- **`react` at 0.** The knob scales the read to silence at 0. **Do.** Turn
  `react` up. `1.0` is full. If your source declared `react`, the tool
  forced its default to `1.0`. See
  [below](#my-react-loads-at-a-different-value-than-my-source-default). A
  loaded `0` is a saved knob position. It is not the shipped default.
- **No audio input wired in VS 2.** The converted file reads `fftTex`; the
  layer still needs its audio/spectrum source. **Do.** Wire the audio input to
  the layer in VS 2, then retest with sound playing.
- **A passing `--verify` told you so.** It did not prove a sound reaction.
  See [`--verify`](cli.md#--verify). **Do.** Judge the
  reaction by eye in VS 2 with sound playing.

## "It declined my sound shader"

Two named causes, both exit 1 and neither `--force`-able:

- **`convert/shadertoy-audio-sample-shape`** covers the message "a
  channel declared `audio` is used in a sample shape the converter does
  not handle (iChannel0): refusing rather than letting the imageTex
  rename sample the wrong texture". The declared channel uses a shape
  the rewrite does not cover. Examples include `textureGrad(...)` and
  the sampler handed to a helper function. **Do.** Convert that read by
  hand, or reshape the source to a direct `texture(...)`, `textureLod(...)` or
  `texelFetch(...)` sample on the channel and reconvert.
- **`convert/too-many-parameters`** covers the message "a channel
  declared `audio` needs room for its `react` knob, but the source
  already spends all 7 parameter slots".
  Seven knobs already spent, no slot for `react`. **Do.** Free one source
  parameter (drop it, or fix its value in the source) and reconvert, or convert
  by hand. This is the convert-stage exit 1, not the suitability exit 3 for
  over-budget sources generally.

## "The waveform looks wrong / synthetic"

This result is expected. The file labels the row as a stand-in. VS 2
supplies no waveform. The bottom row of the audio reader derives from
the spectrum level. The conversion `audio:` warning says so. The reader
comments in the file say so. **Do.** Leave the source unchanged. Judge the
spectrum row. Know that the waveform row is an approximation. See
[Converting a sound channel](conversion-rules.md#converting-a-sound-channel).

## "My `react` loads at a different value than my source default"

A declared-audio conversion does this by design. The tool forces a
source `react` default to `1.0`. The sound read starts full. The tool
states the deviation in a terminal warning. The warning reads `source
parameter \`react\` default 0.25 forced to 1.0 ... (DEVIATION: source
0.25, shipped 1.0; ...)`. **Do.** Set the knob in VS 2 after loading if
you need the old default.

## "The source credit is missing, blank, or wrong"

The manifest `author` comes from the source, never from the converter. A blank
`author` means the source declared no credit; the converter does not invent
one. **Do.** one of these, per case:

- **Blank manifest `author` (`""`).** The source declared no credit. Add ISF
  `CREDIT` (and `LICENSE`/`URL`) to the source header, or metadata
  `author`/`credit`/`license`/`url` for Shadertoy, PlainGLSL or GLSLSandbox,
  then reconvert. See [Source credits and
  provenance](what-converts.md#source-credits-and-provenance).
- **Wrong credit, license or URL.** The converter copies the source's
  declaration verbatim (ISF `AUTHOR`/`CREDIT`/`LICENSE`/`URL`, or the metadata
  keys). Fix the source header or metadata, then reconvert.
- **Manifest `author` says `VS-2 Convert` (or another converter/tool name).**
  The file came from an older converter version that claimed authorship.
  Reconvert it with this release, or edit the manifest `author` to the source
  credit or `""` and add the provenance comment. The validator rejects
  converter-as-author: `Manifest author is the converter/tool name, not the
  source author; credit the source author or leave author empty`. See [The
  manifest](conversion-rules.md#the-manifest).
- **No provenance comment after the manifest.** Older outputs lack it.
  Reconvert to add the source credit/license lines and
  `// Converted to VS 2 with vs2convert.`, or add the comment lines by hand.

## "VS 2 reports a built-in function or precision error"

You see an editor error such as `Error Line 71: overloaded functions must have
the same parameter precision qualifiers for argument 1 'highp'`. The source
defines a user function named like a GLSL ES 3.00 built-in, such as
`float round(float x)`. VS 2 compiles GLSL ES 3.00, which already defines
`round` and the rest of its built-in function set and enforces matching
parameter precision qualifiers on overloads, so the unmodified source fails in
VS 2 even though desktop GLSL accepts it. The converter renames that class to
`srcRound` at the definition and call sites. A user function named like a
legacy desktop-GLSL built-in (`noise1` to `noise4`) is a portability hazard
only, not a VS 2 error; it is renamed for portability. **Do.** Reconvert with
this release. If the error survives reconversion, report it with the source,
the command and the full output. See [Naming](conversion-rules.md#naming).

## "It looks different from the original"

[What converts](what-converts.md#what-validated-means) states what the
tool does not promise. It uses the same words there. A passing render
shows that the file compiles and draws with the synthetic inputs from
the render pipeline. It does not prove that the conversion matches the
source shader. The `UNVERIFIED` marker names the part the tool could not
prove. A declared sound channel has no marker for the waveform
stand-in. The `audio:` warnings name it. The file comments name it. The
tool omits the marker by design. Do not search the file for a marker
that is absent by design. **Do.** Compare the converted file against the
original in VS 2 side by side. Check the file for a `// UNVERIFIED:`
line after the manifest. Check the terminal warnings for baked, dropped or
approximated items. Fix the source or the metadata. Reconvert.

## "Exit 2" / render verification unavailable

You see `render verification unavailable: No module named 'moderngl'
(rendering needs moderngl+numpy+Pillow; install vs2convert[render])` and
`exit 2`. You can see the same exit 2 with no usable GL context. The
cause is the missing render extra. It is not a shader failure. Nothing
is written on that path. CI and headless machines hit this by design.
**Do.** Install the render extra `vs2convert[render]`. See [Render
verification](install.md#render-verification). Or drop `--verify` and
convert normally without the render check.

## "Would overwrite"

You see `refusing to overwrite the input` / `the output path is the input
file: ok.fs` and `exit 4 . nothing written`. The output path equals the
input. This includes the default `.frag` name for a `.frag` input.
`vs2convert ok.frag` would write to `ok.frag` itself. **Do.** Pass a different
output filename, for example `vs2convert ok.frag out.frag`.

## "Two image inputs"

`convert/isf-multiple-image-inputs`: "declares 2 distinct image inputs (src0,
src1): VS-2 binds a single image to imageTex, so they cannot all be
preserved", exit 1, nothing written. The tool will not collapse them onto one
sampler. Choosing a winning image would be a guess. That guess would
silently change the shader. `--force` will not collapse them either.
**Do.** Keep one image input and
convert the rest by hand, or convert the whole shader by hand.

## "I think the converter got this wrong"

A decline prints its own report link: `Report this with the source:` followed
by a GitHub issue URL for this repo. A report is actionable with three things:
the source, the command you ran, and the full output. A wrong conversion
that did **not** decline is the most valuable report. It means a gate
should have fired and did not fire. **Do.** Open the issue link from the
decline (or
file the issue with the source, the command and the full output attached); if
nothing declined, say what looks wrong against the original and include the
same three things.
