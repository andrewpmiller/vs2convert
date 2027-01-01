# Conversion rules

*Part of the [vs2convert](../README.md) documentation.*

This page explains how a source shader becomes the manifest and the body
of a converted `.frag`. It explains why the result looks the way it does.
Read it before you change the converter. Read it before you review a
conversion. Read it when you wonder why a knob is missing. Read it when
you wonder why a value is written out in full in the body. Read it when
you wonder why a line you never wrote sits above `main()`.

This page uses three terms. A **parameter** is a named field in the
manifest. The body reads the parameter. A parameter is code. A **knob**
is what VS 2 draws for that parameter. It shows the parameter position.
It is UI. It is not code. A **body** is everything after the manifest.
It is the GLSL VS 2 runs. A converted file has this order from top to
bottom. It has the manifest. It has the provenance comment: the source
credit, the source license when declared, and
`// Converted to VS 2 with vs2convert.` See [The manifest](#the-manifest).
It has an optional `UNVERIFIED` line. See
[The `UNVERIFIED` marker](#the-unverified-marker). It has the precision
block. It has the sound reader when one exists. The body comes last.

Run transcripts on this page were taken with `VS2_ASCII=1`, so verdicts show
`[ok]` / `[!]` where a UTF-8 terminal shows the emoji forms.

Which sources convert at all, and which gates decline them, is
[What converts](what-converts.md). This page assumes your source got through
and explains what was done to it.

## The manifest

Every converted file starts with a JSON block in a comment. It has exactly six
fields:

| Field | Value | Constant or per-run |
|---|---|---|
| `author` | the source's declared credit/author (ISF `AUTHOR`, else `CREDIT`; metadata `author`, else `credit`), or `""` when the source declares none | per-run |
| `color` | `"#ffffff"` | constant |
| `movement` | `true`, or `false` for a static ISF body that never reads `TIME` or `fftTex` | per-run |
| `parameters` | the knob list (see below) | varies |
| `url` | the source's declared URL (ISF `URL`; metadata `url`), or `""` | per-run |
| `uuid` | a random identifier | varies every run |

The converter never puts its own name in `author`: claiming authorship of a
CC-licensed source would violate the attribution terms. An ISF source's
`AUTHOR` (when present) or `CREDIT` becomes the manifest `author` verbatim;
`URL` becomes `url`, and `LICENSE` is preserved. Metadata on Shadertoy,
PlainGLSL and GLSLSandbox sources accepts optional `author`, `credit`,
`license` and `url` keys; `author`, or `credit` when `author` is absent,
becomes `author`, and `url` becomes `url`. All of this is also emitted as a
provenance comment after the manifest: `// Source author: ...` when author
and credit both exist and differ, `// Source credit: ...`,
`// Source license: ...` when declared, and always
`// Converted to VS 2 with vs2convert.` That keeps the credit even where
VS 2 does not display the manifest field. A source that declares no credit
gets `author: ""`. Source license comments already in the body are kept
untouched.

`uuid` is generated fresh for each conversion, so two runs of the same command
on the same source produce files that differ in that one line. Byte-compare
two runs and strip the `uuid` line first, or every comparison reports a diff
that means nothing.

Each entry in `parameters` carries exactly two keys: `name` and
`default`. The converter emits no `min` or `max`. A source declaration
does not change that rule. The next section explains where the real
range goes instead. `default` is rounded to four decimal places. The
list holds at most seven entries. [What
converts](what-converts.md#seven-parameters) covers what counts toward
that budget. It covers what happens over the budget.

## Parameters are knobs

A manifest parameter is code. The VS 2 knob is UI. Every emitted knob
position lies between `0.0` and `1.0`. The load position also lies in
that range. Real source magnitudes cannot live in the manifest. A zoom
range of 1 to 6 is one example. Where a source range exists, the body
recovers the magnitude from the knob position.

An ISF float input is the clean case. The knob position maps the source
default inside its declared range, and the body wraps every use of the knob in
the inverse mapping:

```text
knob position = (source default − MIN) / (MAX − MIN)
body reads    = (MIN + knob * (MAX − MIN))
```

An ISF `Zoom` input with range `[1, 6]` and default `3.0` becomes knob
position `0.4`. The formula is `(3.0 - 1) / (6 - 1)`. The body keeps
`(1 + zoom * (6 - 1))`. That expression is `3.0` at the shipped position.
The full run is the [worked example](#a-worked-example-end-to-end) at the
end of this page.

Shadertoy and PlainGLSL parameter-block entries declare no usable range
to invert. GLSLSandbox uniforms also declare no usable range. The
converter emits no wrap for those entries. The body reads the knob by
its manifest name. The converter ships the declared default as the knob
position. It clamps the position into `0.0` to `1.0`. It prints a
terminal warning when the position falls outside:

```text
note: param 'zoom': default 2.5 clamped to 1.0 (knob range 0..1)
```

A GLSLSandbox uniform declares no default at all, so each one starts at knob
position `0.5`, the middle of the range.

One naming exception overrides all of this. A speed-named input is never
a knob. That rule applies to bipolar inputs too. A parameter with a
snake-cased name that contains `speed`, `rate`, `frequency` or `freq`
is baked into the body instead. See [Baking](#baking). VS 2 `time`
drives the animation. The converter sets no speed knob in the converted
shader.

## Naming

Manifest names are snake_case and lowercase. The tool emits at most seven
names. The conversion is mechanical. Non-alphanumeric characters become
`_`. A camelCase boundary gains a `_`. The tool lowercases all remaining
letters. It collapses repeated `_` characters to one. `Zoom` becomes
`zoom`. `colorIntensity` becomes `color_intensity`. If two source names land on the same snake_case name, or on
an engine variable's name (next section), `_amt` is appended until the name is
unique, and the body's references are renamed to match.

Where the source mouse becomes knobs, those knobs take the plain names
`x` and `y`. See [Pan and aspect](#pan-and-aspect). That renaming is the
only renaming done for clarity. The remaining name changes are
mechanical. They are the snake_case transform, `_amt` suffixes on
collisions, and the `src` prefix below.

A local variable that shadows an engine variable is renamed in place, scoped
to the block that declares it: `color` becomes `srcColor`, `time` becomes
`srcTime`. The initializer keeps referring to the engine value, so

```glsl
vec3 color = vec3(uv.x);
```

comes out as

```glsl
vec3 srcColor = vec3(uv.x);
```

The engine `color` tint stays reachable where the source meant the
engine value. A global variable declaration is a different case. The tool
declines it with the `engine-var-redeclaration` gate in [What
converts](what-converts.md). The tool does not rename a global variable
declaration.

A function declaration is renamed instead. A user function named like an
engine variable, such as `color(...)`, has its definition and every call site
renamed to `srcColor(...)` before the collision check. A user function named
like a GLSL ES 3.00 built-in, such as the `float round(float x)` shim older
ISF sources carry, is renamed the same way to `srcRound`. That class is a
**VS 2 error**: VS 2 compiles GLSL ES 3.00, which already defines `round`
and the rest of its built-in function set and enforces matching parameter
precision qualifiers on overloads, so the unmodified source fails in the VS 2
editor even though desktop GLSL accepts it. A user function named like a
legacy desktop-GLSL built-in, the `noise1` to `noise4` family, is renamed the
same way to `srcNoise1` to `srcNoise4`. That class is a **portability hazard,
not a VS 2 error**: VS 2's GLSL ES dialect does not expose those built-ins
and compiles such a source unmodified. Its rename exists so the output is
portable across GLSL dialects, including desktop GL and the Shader Lab.
Comments and string literals are not rewritten. Only function collisions
rename; a variable declaration named like an engine variable still declines
with `engine-var-redeclaration`.

## Dead parameters

The tool drops a parameter the body never reads. It prints a warning. A
knob that changes nothing is worse than a missing knob. VS 2 would draw
a knob that changes nothing. The reader would reasonably trust that
knob. "Reads" means the name appears as an identifier in the code. A
mention in a comment does not count. A member access such as `uv.x` does
not count for a knob named `x`.

The reader sees the warning **on the terminal**, as a `note:` line under the
verdict, and the file does not repeat it. The source declares two parameters
and reads only one:

```glsl
/*{
    "parameters": [
        {"name": "used", "default": 0.5},
        {"name": "ghost", "default": 0.5}
    ]
}*/
void mainImage(out vec4 fragColor, in vec2 fragCoord) {
    vec2 uv = fragCoord / iResolution.xy;
    fragColor = vec4(vec3(uv.x * used), 1.0);
}
```

```text
$ vs2convert dead.shadertoy
[ok] dead.shadertoy  ->  dead.frag
    Shadertoy · 1 param · validated

  note: param 'ghost' dropped: not referenced in the shader body (dead
        knob)
```

The written `dead.frag` contains no `ghost` anywhere. The manifest lists
only `used`. The body reads only `used`. On the ISF path, the tool runs
the same check again after the output rewrite below. A rewrite can
consume the only use of a knob. The warning then names the source
parameter in the same way. Close the terminal. The file does not record
the drop. The knob is not there.

## Baking

Some source inputs are fixed at one value in the body instead of becoming
knobs. That process is **baking**. The tool substitutes the value as a
literal everywhere the source read the input. It emits no parameter for
that input. Three kinds of input are baked:

- **ISF inputs beyond the seven-knob budget.** Eligible float inputs become
  knobs up to seven; each surplus one is baked at its source default. The
  terminal names each one:

  ```text
  note: baked: k7 -> 0.5 (over 7-param budget)
  note: baked: k8 -> 0.5 (over 7-param budget)
  ```

- **Non-float ISF inputs.** A colour, point, bool, long or string input has no
  knob form. The tool bakes it as a GLSL literal of its default. A colour
  default becomes a `vec4(...)`. A `long` input becomes its index in its
  `VALUES` list:

  ```text
  note: input 'tint' (type color) baked to vec4(1.0, 0.5, 0.25, 1.0)
  ```

- **Speed-named floats** work as above. Any parameter on any source format
  counts. Its snake-cased name must contain `speed`, `rate`, `frequency`
  or `freq`. The source default is baked **verbatim**. The tool does not
  clamp it to knob range. A `frequency` default of `2.0` is written into
  the body as `2.0`:

  ```text
  note: baked: speed -> 0.5 (speed baked per rule 4)
  ```

The order matters on the ISF path. The tool settles image, non-float and
speed-named inputs before it applies the budget. The seven knobs are the
first seven eligible inputs. They are not simply the first seven inputs
in the file.

Baked inputs are named **on the terminal**. The `note:` lines above name
them. The file does not list them. Open the `.frag`. You find only the
substituted literals. There is no baked-input list to read back. Baked
and dropped notices stay on the terminal. Two other disclosures live in
the file. One is the `UNVERIFIED` marker for an unchecked assumption.
The other is the audio reader comments for the waveform stand-in.
Neither lists a baked or dropped input. See [below](#the-unverified-marker).

## Scalar accumulator buffers

A tiny (at most 8×8 px) persistent float ISF `TARGET` pass is a **scalar
accumulator buffer**. **Flattening** deletes those passes and rewrites the
final pass so no buffer read survives:

- an easing channel (`mix(previous, input, frame-delta factor)`) maps to the
  input directly, so the knob responds at once;
- an integration channel (`previous + rate * frame-delta`, the rate easing
  toward a speed-style input) maps to native `time` multiplied by that
  input's default (`time * speedDefault`), the rule-4 bake;
- a constant channel keeps its literal.

The emitted body starts with a `DEVIATIONS` block recording the dropped
smoothing (knob response instant versus eased over roughly the inverse of the
transition-smoothness input), the speed baked at its source default, and any
dropped first-frame transient. Speed-style and transition-smoothness inputs
never enter the manifest. Anything the flattener cannot classify declines
with the existing `isf-feedback-buffer` message rather than guessing.

## Pan and aspect

**Pan** is the parameters named `x` and `y` that move the image. They exist
only when the source asks for a mouse position: an ISF `MOUSE`, a GLSLSandbox
`mouse` uniform, or Shadertoy's `iMouse`. How many pan knobs appear depends on
the format:

- **ISF.** The tool adds the pair at position `0.5` only when two budget
  slots are free and `x` and `y` are unused. Otherwise the tool fixes the
  mouse at the centre. The terminal says so (`MOUSE -> static centre`).
  The substitution is `vec2(x, y)`. It is `vec4(x, y, 0.0, 0.0)` when the
  source declares `uniform vec4 MOUSE`.
- **Shadertoy.** Each `iMouse` axis the body actually reads becomes a knob
  at `0.5`. A body reading only `iMouse.x` gains only `x`. Axes are
  emitted in pixel units (`x * resolution.x`). The source `/ iResolution`
  arithmetic still normalises them.
- **GLSLSandbox.** The tool appends both `x` and `y` after the uniform
  knobs at `0.5`. It substitutes `mouse` as `vec2(x, y)`. **Known defect.**
  Seven uniform knobs can already spend the budget. The manifest is then
  truncated to seven entries. It omits `x` and `y`. The body still reads
  `vec2(x, y)`. The run reports `7 params · validated`. The body names two
  undeclared identifiers. Do not rely on pan surviving a full GLSLSandbox
  budget.

**Aspect** keeps shapes round on a non-square canvas. The factor is
always `resolution.y / resolution.x`. The converter calls the factor
`div`. It applies the factor to the y axis. On the ISF path,
when a source's centred uv reduces to `(texCoord * K - 1.0)` or
`(texCoord - K)`, the converter appends `* vec2(1.0, div)` and puts
`float div = resolution.y / resolution.x;` at the top of `main()`. On the
GLSLSandbox path, `surfacePosition` becomes
`vec2(texCoord.x, texCoord.y * resolution.y / resolution.x)`. A GLSLSandbox
conversion shows both halves together:

```glsl
vec2 uv = vec2(texCoord.x, texCoord.y * resolution.y / resolution.x);
uv = uv + vec2(x, y);
```

Note what is *not* in the output. There is no blanket
`uv -= vec2(x, y * div)` line. Pan knobs replace the mouse expression
where it stood in the source. The aspect factor scales the centred uv
separately. The two meet only when the source itself combined them.

## Transparency

The final output assignment is rewritten into one of two patterns, and picking
the wrong one is invisible to every structural check the converter runs.

A **procedural** shader never samples the image. It uses
`coloredPixels`. Alpha is how bright the pixel is.

```glsl
{
    vec3 vs2Final = vec3(uv.x, uv.y, 0.5);
    float coloredPixels = dot(clamp(vs2Final, 0.0, 1.0), vec3(1.0));
    fragColor = vec4(vs2Final * color.rgb, alpha * coloredPixels);
}
```

An **image-input** shader samples `imageTex` after conversion. It uses
the image alpha instead:

```glsl
{
    vec3 vs2Final = c.rgb * (0 + amount * (1 - 0));
    fragColor = vec4(vs2Final * color.rgb, c.a * alpha);
}
```

Swap them and the shader still validates. It is wrong on screen. The
procedural pattern on an image shader makes alpha follow the image
brightness. It renders as a solid rectangle wherever the image is bright.
It ignores the image transparency. That produces the black rectangle
where alpha should be. The converter decides the pattern from whether
the converted body actually samples `imageTex`. It does not decide from
the source format. The image pattern adds no bounds mask of its own.
Alpha is the source alpha term times the engine `alpha`. Nothing else
enters alpha. The converter rewrites only the final `fragColor`
assignment. A source that writes output on several branches keeps its
raw assignments on the other branches.

## The entry point

Shadertoy and PlainGLSL sources enter through `mainImage()`. GLSLSandbox
and ISF sources enter through `main()`. The converter normalises both to
a single shape:

- A `mainImage(out vec4 <out>, in vec2 <in>)` signature is **inlined**.
  The signature becomes `void main(void)`. The out parameter uses become
  `fragColor`. The in parameter uses become `texCoord`. `texCoord` is
  already a normalised 0 to 1 uv in VS 2. Shadertoy `fragCoord` uses
  pixel space. The converter does not rename global `gl_FragColor` on
  this path. The transparency rewrite accepts a final
  `gl_FragColor = vec4(...)` assignment. A non-final `gl_FragColor`
  left in the body declines at structural validation. The transparency
  rewrite then runs inside `main()`. `coloredPixels` follows the wrapped
  body. The image-alpha form also follows the wrapped body.
- A GLSLSandbox or ISF `void main()` is already the entry point. The
  converter keeps it as written. The same rule applies to a PlainGLSL
  body that already has `void main()`. The same output rewrite runs
  inside it. The converter renames `gl_FragColor` to `fragColor`
  throughout these bodies.

No entry point at all declines with `missing-entry-point`. See [What
converts](what-converts.md).

**Commented-out entry points do not count.** The entry-point search
strips comments first, in every path — the Shadertoy and PlainGLSL
`mainImage(...)` search, the GLSLSandbox and ISF `void main()` searches,
and the `--force` fallback alike. A signature that exists only inside a
comment does not satisfy the search. The run declines
`convert/missing-entry-point` at exit 1 and writes nothing. The source's
only entry point is the comment on its first line:

```glsl
// void mainImage(out vec4 fragColor, in vec2 fragCoord) { fragColor = vec4(1.0); }
float helper(vec2 uv) { return uv.x; }
```

```text
$ vs2convert commented.shadertoy
[X] commented.shadertoy - declined
    convert/missing-entry-point: no mainImage() or main() entry point
    found
    exit 1 . nothing written
```

A commented-out signature ahead of a real `mainImage(...)` is ignored.
The real signature is the one renamed to `main()`.

## The compile gate

Before a conversion is returned, the emitted `.frag` is wrapped with
VS 2's engine declarations and compiled with `glslangValidator`. A compile
error declines the conversion as `glsl-compile` with the first error and
its line in the emitted file. The compile copy uses glslang's desktop
profile with the legacy `noise1`-`noise4` built-in names renamed: VS 2
accepts the converter's implicit int/float arithmetic and does not expose
those legacy built-ins, so a user-defined `noise3` function still converts.
Desktop GLSL ignores precision qualifiers, so the gate cannot see the VS 2
rule that rejects a user overload of a GLSL ES 3.00 built-in such as
`float round(float x)`; the collision rename above removes that class before
the gate runs. See [What converts](what-converts.md#the-18-gates).

## Engine variables

VS 2 supplies these names to every shader. They cost no parameter slot, a
converted shader never redeclares one, and the converter strips the source's
uniform declarations for them (the engine and the manifest supply them):

| Name | VS 2 supplies |
|---|---|
| `resolution` | output size |
| `time` | seconds |
| `texCoord` | the 0 to 1 uv |
| `color` | the layer tint |
| `alpha` | the layer alpha |
| `imageTex` | the image bound to the layer |
| `imageResolution` | the bound image's size |
| `fftTex` | the audio spectrum sampler |

`fftTex` belongs on this list for the same reason `imageTex` does. It is
an engine binding. It is not a parameter. A shader that declares a sound
channel reads it below. It spends no knob slot for that read. The
`react` knob scales the read. That knob is a separate ordinary
parameter. A global redeclaration of any listed name is a suitability
decline. The tool renames a local shadowing declaration. See
[Naming](#naming).

## Converting a sound channel

When pass metadata declares a channel `audio`, that channel is not an image.
It is converted against VS 2's fixed audio sampler, `fftTex`, through a reader
the converter emits into the file. Here is what that involves, in the order
the pieces appear.

### The reader sits after the precision block

The emitted order is: manifest, provenance comment, precision block, the
`hzToX` / `stAudioTex` block, then `main()`. GLSL needs the functions
declared before the body calls them, and the precision statement before any
`const float`, so the reader is inserted after the `#ifdef GL_ES` block and
before `main()`.

`hzToX` is the FFT axis the reader ships. It has three constants. The
constants are `FFT_MIN_HZ`, `FFT_MAX_HZ` and `FFT_LOG`. It has a function
that clamps a frequency. The function mixes linear and log positions
with `mix(lin, lg, FFT_LOG)`. The comments above the constants in the
file state the build and sample rate. The build is VS 2 2.4.0 at 48 kHz.
The comments state that the axis top should track the host rate Nyquist.
They state that you should recalibrate on another build. `stAudioLevel`
samples `fftTex` at `vec2(hzToX(x * 22050.0), 0.0)`. It scales the sample
by `react`. It clamps the result to `0.0` to `1.0`. That level is the
spectrum row. `y < 0.5` selects the spectrum row in `stAudioTex`. The
waveform row uses `y >= 0.5`. The tool labels the stand-in formula
`0.5 + 0.5 * lvl * sin(uv.x * 300.0 + time * 12.0)`. VS 2 supplies no
waveform. The comments above the reader say so in the file.

### Supported sample rewrites

Only direct samples on the declared channel rewrite:

| Source shape | Emitted form |
|---|---|
| `texture(iChannelN, uv)` | `stAudioTex(uv)` |
| `texture(iChannelN, uv, bias)` | `stAudioTex(uv)`, bias dropped |
| `textureLod(iChannelN, uv, lod)` | `stAudioTex(uv)`, lod dropped |
| `texelFetch(iChannelN, xy, lod)` | `stAudioTex(vec2((float(xy.x) + 0.5) / 512.0, xy.y == 0 ? 0.25 : 0.75))` |

A bias or lod argument has no meaning for a synthesised spectrum row, so both
are dropped rather than carried. `texelFetch` maps onto the same texture:
`x` is scaled across the 512-wide row, `y == 0` selects the spectrum row
(`0.25`), any other row selects the waveform row (`0.75`).

### Anything else declines

An `iChannelN` identifier can survive the rewrite. The channel can pass
to a helper function. The body can call `textureGrad(...)`. The body can
use any shape outside the table. The conversion then declines with
`shadertoy-audio-sample-shape` at exit 1. The tool does not let the image
rename sample the wrong texture. `--force` does not override the
decline. Rewrite the reads into a supported shape. Convert by hand if
the rewrite cannot express the shape.

### The `react` knob

The reader scales every level by `react`, so the manifest must carry that
knob, at default `1.0` with no `min`/`max`, like every other parameter:

- **No source `react` and a free slot.** The tool adds the knob. One
  conversion of a sound-reading body with no other parameters reports
  `1 param`. That parameter is just `react`.
- **No source `react` and all seven slots spent.** The conversion declines
  with `convert/too-many-parameters` at exit 1. The tool does not drop a
  source knob. It does not drop the reader either. `--force` does not
  override the decline. Free a slot. Reconvert.
- **The source declares `react` and the body reads it.** The tool keeps
  that knob. It forces the default to `1.0`. The sound read starts full.
  The terminal warning states the deviation. It states all three values.
  The values are the source default, the shipped default, and the
  resulting level of the read:

  ```text
  note: source parameter `react` default 0.25 forced to 1.0: it now also
        scales the sound read, which starts full (DEVIATION: source 0.25,
        shipped 1.0; read gain 1.0 instead of 0.25)
  ```

  If the body never reads its declared `react`, the tool first drops the
  knob as dead. See [Dead parameters](#dead-parameters). The reader then
  adds a fresh `react` at `1.0`. The tool prints no deviation warning.
  The dropped knob never scaled anything.

### Warnings versus the marker

Declared audio produces its disclosure on the terminal, as `audio:` warnings:

```text
note: audio: iChannel0 is audio: mapped to VS-2's audio input, fftTex
note: iChannel0 is audio: converted against VS-2's fixed audio sampler
      fftTex. The spectrum row is real; the waveform row is an
      approximation (VS 2 supplies none).
```

The same statement sits in the emitted reader comments in the file. The
tool adds **no `UNVERIFIED` marker** for the waveform stand-in. It adds a
marker on neither the terminal nor the file. The warnings and the comments
are the disclosure. They are not a marker.

Contrast the undeclared case. The same body with no metadata converts as
an unverified image. The tool maps the channel to `imageTex`. `fftTex`
never appears. The file carries an `UNVERIFIED` marker. See the next
section. The outputs carry these signals:

| Case | Terminal | File |
|---|---|---|
| Channel declared `audio` | `audio:` warnings; spectrum real, waveform an approximation | reader comments say the same; **no** `UNVERIFIED` marker |
| No metadata | short `unverified:` block | `UNVERIFIED` marker after the manifest |

### The audio worked example, in file order

Source body and metadata:

```glsl
void mainImage(out vec4 fragColor, in vec2 fragCoord) {
    vec2 uv = fragCoord / iResolution.xy;
    float s = texture(iChannel0, uv).r;
    fragColor = vec4(vec3(s), 1.0);
}
```

```json
{"channels": {"iChannel0": {"sampler": "audio"}}}
```

Converted with `vs2convert --meta pass.json sound.shadertoy`, the file runs:
precision block, then the reader block, then the rewritten sample site:

```glsl
#ifdef GL_ES
precision highp float;
#endif

// Measured FFT layout (2026-12-07, VS 2 2.4.0, 48 kHz): x is a spectrum
// position, not a frequency. The log law does not describe below 100 Hz.
// FFT_MAX_HZ = 24000.0; the axis top tracks the host rate, so set it to
// that rate's Nyquist (24000 at 48 kHz, 22050 at 44.1 kHz). Keep
// FFT_MIN_HZ above 0 (hzToX divides by it) and recalibrate on another build.
const float FFT_MIN_HZ = 20.0;
const float FFT_MAX_HZ = 24000.0;
const float FFT_LOG    = 1.0;

float hzToX(float hz)
{
    float h = clamp(hz, FFT_MIN_HZ, FFT_MAX_HZ);
    float lin = (h - FFT_MIN_HZ) / (FFT_MAX_HZ - FFT_MIN_HZ);
    float lg = log(h / FFT_MIN_HZ) / log(FFT_MAX_HZ / FFT_MIN_HZ);
    return mix(lin, lg, FFT_LOG);
}

// stands in for the Shadertoy sound texture: the top row (y = 0.25) is the
// spectrum from 0 to 22 kHz; the bottom row (y = 0.75) is the waveform.
// VS 2 gives no waveform, so that row is an approximation.
float stAudioLevel(float x)
{
    return clamp(texture(fftTex, vec2(hzToX(x * 22050.0), 0.0)).r * react, 0.0, 1.0);
}
vec4 stAudioTex(vec2 uv)
{
    float lvl = stAudioLevel(uv.x);
    if (uv.y < 0.5) return vec4(lvl, lvl, lvl, 1.0);
    float w = 0.5 + 0.5 * lvl * sin(uv.x * 300.0 + time * 12.0);
    return vec4(w, w, w, 1.0);
}

void main(void){
    vec2 uv = texCoord;
    float s = stAudioTex(uv).r;
```

## The `UNVERIFIED` marker

When a conversion rests on an assumption the tool could not check, the
tool writes the doubt into the file. The usual case is a single Shadertoy
channel. No metadata states what the channel holds. The terminal closes
before anyone opens the `.frag` in VS 2. The marker is a single comment
line after the manifest:

```text
// UNVERIFIED: iChannel0 is a Shadertoy binding slot, not a guaranteed image - it may be a feedback buffer,...
```

The marker body is the first sentence of the warning, capped at 100
characters and cut on a word boundary, with `...` where it was cut. That cap
is the only shortening the file gets. The default terminal shows a short
version. It has a headline. It has two lines of consequence:

```text
[!] unverified: iChannel assumed to be a plain image
    Shadertoy channels can also be buffers, cubemaps or video,
    and only the shader page says which. Check it there, or add a
    <name>.stmeta.json beside the .txt. A sound channel declared
    as audio reads VS 2's fftTex.
```

`-v` adds the full paragraph on stderr. It does not gate the other
warnings. The other warnings print in full either way. See [Reading the
output](cli.md#reading-the-output). Under `--strict`, the run exits 5
before writing anything. A strict run never produces this marker.

This marker is the only *marker* the file carries. It is a one-line
record in the file itself. It states that an assumption went unchecked.
Baked and dropped notices stay on the terminal. The declared-audio
waveform disclosure uses terminal warnings plus reader comments. Neither
disclosure is written as an `UNVERIFIED` marker. The [sound-channel
section](#converting-a-sound-channel) explains the reasons.

## A worked example, end to end

One small ISF source, converted whole. The source declares a single float
input, `Zoom`, over the range `[1, 6]` with default `3.0`:

```glsl
/*{
    "INPUTS": [
        {"NAME": "Zoom", "TYPE": "float", "DEFAULT": 3.0, "MIN": 1.0, "MAX": 6.0}
    ]
}*/
void main() {
    vec2 uv = texCoord * Zoom;
    gl_FragColor = vec4(vec3(uv.x, uv.y, 0.5), 1.0);
}
```

```text
$ vs2convert zoom.fs
[ok] zoom.fs  ->  zoom.frag
    ISF · 1 param · validated
```

This run wrote the following manifest. This run shows its `uuid`. Your
run will differ:

```json
/*
{
    "author": "",
    "color": "#ffffff",
    "movement": true,
    "parameters": [
        {
            "default": 0.4,
            "name": "zoom"
        }
    ],
    "url": "",
    "uuid": "13f2a065-d54b-479a-817c-b971e1b77197"
}
*/
```

`3.0` inside `[1, 6]` is knob position `0.4`, and the name snake-cases to
`zoom`. The first lines of the body recover the magnitude and apply the
procedural transparency pattern:

```glsl
// Converted to VS 2 with vs2convert.

#ifdef GL_ES
precision highp float;
#endif


void main() {
    vec2 uv = texCoord * (1 + zoom * (6 - 1));
    {
    vec3 vs2Final = vec3(uv.x, uv.y, 0.5);
    float coloredPixels = dot(clamp(vs2Final, 0.0, 1.0), vec3(1.0));
    fragColor = vec4(vs2Final * color.rgb, alpha * coloredPixels);
}
}
```

At the shipped position `0.4`, the wrap evaluates to `3.0`. That value is
the source default. The first frame matches the source. Turning the knob
sweeps `1` to `6` through the same expression. The manifest stays inside
`0.0` to `1.0`. The body keeps the real numbers.
