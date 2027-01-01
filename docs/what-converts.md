# What converts

*Part of the [vs2convert](../README.md) documentation.*

This page helps you predict a conversion before you run the tool. It
lists the accepted inputs. It lists the one-image limit and the
seven-parameter limit. It names every decline gate. It identifies each
approximation. Those conversions are approximations. They are not
faithful rewrites. If your shader declines, the page states the gate. It
states whether `--force` helps. It states what to do instead.

## Inputs

`vs2convert` accepts ISF, Shadertoy and GLSLSandbox sources (a plain GLSL body
with a `mainImage()` or `main()` entry point takes the Shadertoy path).

HLSL is a different language. MilkDrop also needs multi-pass rendering.
VS 2 cannot express multi-pass rendering. The tool declines both
formats. The tool is not narrow here. VS 2 has no single-pass form for
the tool to emit. Detection looks for these tokens in code. It strips
comments first. A comment that mentions a token still converts
normally:

- `frac(`
- `lerp(`
- `texture2D(`, `tex2D(`
- `SV_Target`, `Texture2D`, `technique`, `technique10`, `technique11`
- `(float|half)[234](x[234])? main(`, for example `float4 main(` or
  `half2 main(`

For an ISF source, the tool reports `texture2D(`/`tex2D(` under its own
gate, `glsl-texture2d`. On any other source the same token is
`hlsl-milkdrop`.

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
  input never becomes a parameter. The image is implicit.

## Sound channels declared `audio`

A Shadertoy channel the metadata declares `audio` **converts**. It reads
VS 2's `fftTex` through an emitted `stAudioTex` reader. It gains a
`react` knob. The default is `1.0`. It reacts on load. `0` silences the
read. The tool does not decline the `audio` sampler as a whole. VS 2 has
`fftTex`. The tool implements the mapping. Two conditions control the
conversion:

- **The sample shape is one the rewrite covers.** The tool declines
  anything else with `shadertoy-audio-sample-shape`. Examples include
  `textureGrad(...)` and passing the channel sampler into a helper
  function. [Supported sample
  rewrites](conversion-rules.md#supported-sample-rewrites) lists the
  covered shapes.
- **A `react` slot exists.** If the source has a free parameter slot, the
  knob is added. If the source already declares a parameter named `react`,
  that parameter is reused and its default is forced to `1.0`, with a
  terminal warning stating the deviation (source default, shipped default,
  and the resulting read gain). If all seven slots are already spent by
  other parameters, the source declines at the convert stage
  (`convert/too-many-parameters`, exit 1, not the suitability exit 3
  below). `--force` overrides neither audio decline.

With no metadata at all, the same channel stays unverified. It converts
as a plain `imageTex` image. The file carries an `UNVERIFIED` marker.
Declaring the channel `audio` replaces that guess. See
[Shadertoy sources](shadertoy.md) for the metadata forms.

## Seven parameters

A VS 2 manifest carries at most seven parameters. It has at most seven
knobs. What counts toward the budget:

- the names in a Shadertoy `"parameters"` block, if one is present;
- otherwise, custom `uniform` declarations (this is also how a GLSLSandbox
  source is counted).

What does **not** count is whatever VS 2 supplies itself: `time`,
`resolution`, `texCoord`, `color`, `alpha`, `imageTex`, `imageResolution`
and `fftTex` cost nothing.

Exactly seven parameters convert. The
source format decides the treatment at eight. The tool treats the
formats differently.

### The asymmetry, stated plainly

A Shadertoy or GLSLSandbox source over the budget is **declined**. Its
parameter block or uniform declarations count toward the budget. The
tool checks the count at the suitability stage. The run exits 3. It
writes nothing.

An ISF source over the budget is **baked**. Eligible numeric inputs
become knobs up to seven. The tool bakes each surplus input into the
body at its source default. [Baking](conversion-rules.md#baking) covers
which inputs settle before the budget and where the baked names appear.

The same limit applies to both paths. The tool treats them differently.
It declines Shadertoy and GLSLSandbox sources over the budget. It bakes
surplus ISF inputs instead. That difference is strictness. It is not a
safety difference.

The declared-audio case above is a third shape of the same limit. Seven
source parameters plus a sound channel decline at the convert stage
(exit 1). The case declines for want of a `react` slot. The count itself
passed suitability.

## Scalar accumulator buffers

A tiny (at most 8×8 px) persistent float ISF `TARGET` pass is a **scalar
accumulator buffer**, not true feedback. **Flattening** deletes those passes
and maps every channel into the final pass:

- an easing channel (`mix(previous, knob, frame-delta factor)`) becomes the
  knob input directly;
- an integration channel (`previous + rate * frame-delta`, with the rate
  easing toward a speed-style input) becomes native `time` multiplied by that
  input's default, which the rule-4 bake fixes (`time * speedDefault`);
- a constant channel stays that constant.

Each flattened conversion carries a `DEVIATIONS` block recording the dropped
smoothing, the baked speed default, and any dropped first-frame transient.
Speed-style and transition-smoothness inputs never enter the manifest. If any
channel cannot be classified with certainty, the whole conversion declines
with `isf-feedback-buffer`; there is no partial flattening. Persistent
full-resolution TARGET passes and non-persistent full-resolution
intermediates still decline.

## Source credits and provenance

The converter credits the source, never itself. The manifest `author` holds
the source's declared credit, or `""` when the source declares none. The
converter's name appears only in the provenance comment after the manifest.

- **ISF.** `AUTHOR` (when present) or `CREDIT` becomes the manifest `author`;
  `URL` becomes `url`; `LICENSE` is kept. The ISF header is stripped from the
  body, so these values also become provenance comment lines:
  `// Source author: ...` when `AUTHOR` and `CREDIT` both exist and differ,
  `// Source credit: ...`, `// Source license: ...` when declared, and
  `// Converted to VS 2 with vs2convert.`
- **Shadertoy, PlainGLSL and GLSLSandbox.** Metadata accepts optional
  `author`, `credit`, `license` and `url` keys. `author` (or `credit` when
  `author` is absent) becomes the manifest `author`; `url` becomes `url`;
  the credit and license are written into the provenance comment. Supply
  them with `--meta`, a sidecar, or the inline block. See [Shadertoy
  sources](shadertoy.md#the-sidecar).
- **No declared credit.** The manifest `author` is empty (`""`) and the
  provenance comment still names the converting tool. The converter never
  fills `author` with its own name. The validator rejects a manifest whose
  `author` is a converter/tool name.

Conversions from older versions may carry `"author": "VS-2 Convert"`; that
names the converter, not the source. Reconvert them with this release (or
replace `author` with the source credit or `""` and add the provenance
comment) to restore the source credit and license. See [The
manifest](conversion-rules.md#the-manifest) for the exact comment lines, and
[Troubleshooting](troubleshooting.md#the-source-credit-is-missing-blank-or-wrong)
if the manifest author is blank or wrong.

## The 18 gates

There are 18 gates. Nine cannot be overridden by `--force` at all. The
table marks them **No**. A tenth gate, `structural-validation`, is also
**No** in effect. The compile gate runs after any forced conversion too.
Validation runs after the compile gate. `--force` on a forceable gate
proceeds with a warning at the suitability stage. At the convert stage
it emits a minimal fallback body. It never overrides the compile gate or
the structural validator. A forced result that fails either still
declines. See [the command line](cli.md#--force) for the flag itself.

| Gate | What triggers it | `--force`? | What to do instead |
|---|---|---|---|
| `hlsl-milkdrop` (suitability, exit 3) | HLSL/MilkDrop tokens in code: `frac(`, `lerp(`, `texture2D(`/`tex2D(`, `SV_Target`, `Texture2D`, `technique*`, or a `floatN`/`halfN main(` entry point | **No** | Rewrite as GLSL, or convert by hand. MilkDrop also needs multi-pass rendering. VS 2 cannot express it. |
| `isf-feedback-buffer` (convert, exit 1) | ISF `INPUTS` entry with `TARGET`, or a `PASSES` entry with `TARGET` that is not a tiny (≤8×8 px) persistent float **scalar accumulator buffer** | Yes | Rewrite as a single pass with no feedback buffer, or convert by hand. A tiny persistent float TARGET pass is flattened instead (see [Scalar accumulator buffers](#scalar-accumulator-buffers)); anything the flattener cannot classify declines here. `--force` writes a fallback starting point that is very likely broken. |
| `isf-imported-resources` (convert, exit 1) | A top-level `IMPORTED` dict in the ISF JSON (bundled image files) that the body samples | Yes | Supply the image as an ordinary host image input instead, or convert by hand. `--force` writes a fallback starting point. |
| `glsl-texture2d` (suitability, ISF-labelled, exit 3) | A `texture2D()` or `tex2D()` call in an ISF source | **No** | Replace the call with `texture(imageTex, uv)` in the source, then convert; or convert by hand. See the known-limits section below. The tool is narrow here. |
| `shadertoy-multi-channel` (suitability, exit 3) | Two or more distinct `iChannelN` reads in one body | **No** | Reduce the body to one channel (merge or bake the others by hand), or convert by hand. The channels will not be collapsed onto `imageTex` for you. |
| `body-feedback-refs` (convert, exit 1) | `PASSINDEX` together with `bufferA` to `bufferD`, `BufferA` to `BufferD`, or feedback references in the body | Yes | Keep only the final pass and remove the buffer reads, or convert by hand. `--force` writes a fallback starting point. `PASSINDEX` alone converts; it is only the feedback reads that trip this gate. |
| `isf-multiple-image-inputs` (convert, exit 1) | Two or more ISF `INPUTS` entries with `TYPE: "image"` | **No** | Keep one image input, or convert by hand. One image becomes `imageTex`; the rest have nowhere to bind. |
| `shadertoy-unrepresentable-channel` (convert, exit 1) | Metadata declaring a channel as a buffer, cubemap or keyboard | **No** | If the channel is really a texture or sound, fix the metadata. A buffer, cubemap or keyboard channel has no VS 2 input at all; rewrite the shader without it, or convert by hand. |
| `shadertoy-audio-sample-shape` (convert, exit 1) | A channel declared `audio` is read in a shape the rewrite does not cover. An `iChannelN` identifier survives the audio sample rewrite. Examples include `textureGrad(...)` and the sampler passed to a helper | **No** | Rewrite the reads into a covered shape directly on the declared channel (see [Supported sample rewrites](conversion-rules.md#supported-sample-rewrites)), or convert by hand. |
| `shadertoy-channel-uncertainty` (convert, exit 0, not a decline) | A single `iChannelN` read mapped to `imageTex` without metadata saying what the channel holds | n/a, converts either way | Supply metadata declaring the channel (see [Shadertoy sources](shadertoy.md)), or accept the `UNVERIFIED` marker in the file. `--strict` declines it with exit 5 and writes nothing. |
| `engine-var-redeclaration` (suitability, exit 3) | A top-level variable declaration of an engine variable (`resolution`, `time`, `texCoord`, and others) | Yes, past suitability only | Delete the redeclaration; VS 2 supplies the name. Note the forced path then declines at validation (`validate/structural-validation`), so deleting it is the real fix either way. A user function named like an engine variable, a GLSL ES 3.00 built-in (such as `round`; a VS 2 error), or a legacy GLSL built-in (`noise1` to `noise4`; a portability hazard only) is renamed instead (see [Naming](conversion-rules.md#naming)). |
| `too-many-parameters` (suitability, exit 3; convert, exit 1) | More than seven counted parameters; or a channel declared `audio` with all seven slots spent and no room for `react` | **No**, at either stage | Bring the counted parameters down to seven. Drop extras. Fix their values in the source. For the audio case, free one slot so `react` fits. An over-budget ISF source does not reach this gate at all. The tool bakes it instead. See the asymmetry above. |
| `missing-entry-point` (convert, exit 1) | No `mainImage()` for a Shadertoy or plain-GLSL body, or no `main()` for GLSLSandbox | **No** | Add the entry point the format expects, or convert by hand. |
| `isf-parse-failure` (convert, exit 1) | An ISF file whose JSON manifest does not parse | Yes | Fix the `INPUTS` manifest so it parses. `--force` writes a fallback starting point. |
| `unsupported-format` (convert, API only) | A format name that has no body converter | Yes, by membership | Use an ISF, Shadertoy, GLSLSandbox or plain-GLSL source. No CLI input reaches this gate. Format detection only ever names formats that have a converter. The tool declines MilkDrop earlier. |
| `glsl-compile` (convert, exit 1) | The emitted GLSL does not compile in VS 2's dialect (for example a source-carried constructor-arity error). The decline names the first compiler error and its line in the emitted file | **No** | Fix the named GLSL error at the reported line in the source, or convert by hand. |
| `structural-validation` (validate, exit 1) | The converted `.frag` fails the structural validator (for example a redeclared engine variable, a camelCase parameter name, or a malformed manifest) | **No**, in effect | Fix the named problem in the source and reconvert. Validation runs after any forced conversion, so `--force` cannot get a failing file written. |
| `internal-error` (convert/validate boundary, API) | An unexpected exception while converting or validating | n/a | Report it with the source; the decline line carries an issue link. Well-formed sources do not reach this gate. |

Exit 3 is the suitability stage only. `convert/...` and `validate/...`
declines exit 1. That is why `too-many-parameters` carries two codes.
Over budget at the suitability stage exits 3. The audio-slot case at the
convert stage exits 1. See [Exit codes](cli.md#exit-codes).

## Known limits with three kinds of no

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

  Replace the call in the source and the same shader converts. The other
  gates still apply. If you know that answer, do not mistake the decline
  for a limit in VS 2. The decline shows narrowness in the tool.

- **Buffer, cubemap and keyboard channels have no VS 2 input at all.** When
  the metadata declares a channel as one of these, the converter declines
  (`shadertoy-unrepresentable-channel`) rather than guessing it is an
  image. No flag supplies the missing input, because VS 2 has nowhere to
  bind it.

### Approximations

These convert, and are stated as approximations, not presented as faithful:

- **The waveform row of the audio reader is a stand-in.** VS 2 supplies no
  waveform, so the emitted `stAudioTex` derives the waveform row from the
  spectrum level. The conversion prints an `audio:` warning saying so, and the
  emitted reader carries the same statement in its comments. There is no
  `UNVERIFIED` marker for this approximation. It appears on neither the
  terminal nor the file. The warning is the disclosure.
- **The `hzToX` FFT axis is a fixed default. It is not a tuned mapping.**
  It assumes 20 to 24000 Hz with log spacing. It is untuned below 100 Hz.
  The log law does not describe that range. The top should track the
  host rate Nyquist. The top is 24000 at 48 kHz. It is 22050 at 44.1 kHz.
  The emitted reader states the measured constants. It states VS 2 2.4.0
  at 48 kHz as the measurement setup. It tells you to recalibrate on
  another build. Treat frequency placement below 100 Hz as approximate.

### Deliberate declines

These are declines where a guess or a collapse would silently change the
shader, so the tool declines and names the gate. The table above gives the
remedy for each row; in short:

- **Multi-channel reads and multiple image inputs** decline rather than
  collapse two channels or two images onto one `imageTex`
  (`shadertoy-multi-channel`, `isf-multiple-image-inputs`). Keep one, or
  convert by hand.
- **Unrepresentable channels** decline. The tool does not guess that
  they are images (`shadertoy-unrepresentable-channel`). See the true
  gap above. That section explains why no input exists.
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
- **A missing entry point** declines (`missing-entry-point`). The source
  has no `mainImage()` or `main()` to wrap. Add the entry point, or
  convert by hand.

## What "validated" means

A successful run says `validated`. That word has a narrow meaning:

- **The structural validator checks the manifest and the shape of the
  body.** It is not a build. The emit-time compile gate compiles the
  emitted GLSL with `glslangValidator` before the conversion is written,
  and a compile failure declines as `glsl-compile` naming the first error
  and line. If `glslangValidator` is not installed, the gate adds a
  visible `compile gate skipped` warning instead of declining.
- **`--verify` renders and measures.** It reports luminance mean, spread,
  alpha and motion. It fails on an empty, flat or dark result. It also
  fails on a frozen result from a shader whose manifest declares movement.
  For a sound shader, a passing `--verify` does not prove that the shader
  reacts to sound. See [`--verify`](cli.md#--verify).
  A shader whose manifest does not declare movement can pass without
  moving at all.

A passing render shows that the file works with the synthetic inputs from
the render pipeline. It shows that the file draws something that moves
when the manifest declares movement. It does not prove that the
conversion matches the source shader. It does not prove that a sound
shader reacts to sound. Your eyes in VS 2 still judge both.

## Measured coverage

The measurement uses the release-candidate converter tree at commit
`79d47ee` on branch `scalar-buffer-flattening/06-batch` (the package-docs
commit on top changes only documentation). The development corpus has 56
discovered sources. The corpus has 48 sources: 41 ISF sources and 7
GLSLSandbox sources. Eight test fixtures bring the total to 56. The census
says **45 converted, 11 declined, 0 errors** over the 56 sources. The 48
corpus sources alone have 38 conversions and 10 declines. The 11th decline
is a fixture. It is not a corpus source.

Run the commands from the development repo root. The first pins the
converter commit. The second counts the sources. The third runs the census.
The census uses the full API. It covers suitability, convert and validate.
It does not render. An `internal-error` report counts as an error:

```sh
$ git -C ../vs2convert rev-parse 79d47ee
79d47ee517ad9c776ed624ba689e80c8e0a28fa5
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
