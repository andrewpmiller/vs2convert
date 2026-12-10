# Conversion rules

This page is the deep one: how a source shader becomes the manifest and the
body of a converted `.frag`, and why the result looks the way it does. Read it
before you change the converter, review a conversion, or wonder why a knob is
missing, a value is written out in full in the body, or a line you never wrote
is sitting above `main()`.

Two words carry the whole page. A **parameter** is a named field in the
manifest that the body reads; it is code. A **knob** is what VS 2 draws for
that parameter; it shows the parameter's position and is UI, not code. A
**body** is everything after the manifest: the GLSL VS 2 runs. A converted
file is, top to bottom: the manifest, an optional `UNVERIFIED` line (see
[The `UNVERIFIED` marker](#the-unverified-marker)), the precision block, the
sound reader when there is one, and the body.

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
| `author` | `"VS-2 Convert"` | constant |
| `color` | `"#ffffff"` | constant |
| `movement` | `true` | constant |
| `parameters` | the knob list (see below) | varies |
| `url` | `""` (empty) | constant |
| `uuid` | a random identifier | varies every run |

`uuid` is generated fresh for each conversion, so two runs of the same command
on the same source produce files that differ in that one line. Byte-compare
two runs and strip the `uuid` line first, or every comparison reports a diff
that means nothing.

Each entry in `parameters` carries exactly two keys: `name` and `default`.
There is no `min` or `max` in anything the converter emits, whatever the
source declared — the next section explains where the real range goes instead.
`default` is rounded to four decimal places. The list holds at most seven
entries; [What converts](what-converts.md#seven-parameters) covers what counts
toward that budget and what happens over it.

## Parameters are knobs

A manifest parameter is code; the VS 2 knob is UI. Every emitted knob position
is between `0.0` and `1.0`, including the position the knob sits at when the
shader loads. Real source magnitudes — a zoom range of 1 to 6, say — therefore
cannot live in the manifest. Where a source range exists, the body recovers
the magnitude from the knob position.

An ISF float input is the clean case. The knob position maps the source
default inside its declared range, and the body wraps every use of the knob in
the inverse mapping:

```text
knob position = (source default − MIN) / (MAX − MIN)
body reads    = (MIN + knob * (MAX − MIN))
```

So an ISF `Zoom` input with range `[1, 6]` and default `3.0` becomes knob
position `0.4` — `(3.0 − 1) / (6 − 1)` — and the body keeps
`(1 + zoom * (6 - 1))`, which is `3.0` at the shipped position. The full run
is the [worked example](#a-worked-example-end-to-end) at the end of this page.

Shadertoy and PlainGLSL parameter-block entries and GLSLSandbox uniforms
declare no usable range to invert, so no wrap is emitted: the body reads the
knob by its manifest name, and the declared default is shipped as the knob
position, clamped into `0.0–1.0` with a terminal note when it falls outside:

```text
note: param 'zoom': default 2.5 clamped to 1.0 (knob range 0..1)
```

A GLSLSandbox uniform declares no default at all, so each one starts at knob
position `0.5`, the middle of the range.

One naming exception overrides all of this: a speed-named input is never a
knob, bipolar or otherwise. A parameter whose snake-cased name contains
`speed`, `rate`, `frequency` or `freq` is baked into the body instead (see
[Baking](#baking)). VS 2's own `time` drives the animation; there is no speed
knob in the output for the converter to set.

## Naming

Manifest names are snake_case, lowercase, at most seven of them. The
conversion is mechanical: non-alphanumeric characters become `_`, a camelCase
boundary gains an underscore, everything lowercases, and runs of underscores
collapse — `Zoom` becomes `zoom`, `colorIntensity` becomes
`color_intensity`. If two source names land on the same snake_case name, or on
an engine variable's name (next section), `_amt` is appended until the name is
unique, and the body's references are renamed to match.

Where the source's mouse becomes knobs, those knobs take the plain names `x`
and `y` — see [Pan and aspect](#pan-and-aspect). That is the one renaming done
for clarity; the remaining name changes are mechanical: the snake_case
transform, `_amt` suffixes on collisions, and the `src` prefix below.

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

and the engine `color` tint is still reachable where the source meant it. A
declaration at global scope is a different matter: that is the
`engine-var-redeclaration` gate in [What converts](what-converts.md), not a
rename.

## Dead parameters

A parameter the body never reads is dropped, with a warning. A knob that
changes nothing is worse than a missing one: VS 2 would draw a knob that
changes nothing, and the reader would reasonably trust it. "Reads" means the name
appears as an identifier in the code — a mention in a comment does not count,
and neither does a member access such as `uv.x` for a knob named `x`.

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

The written `dead.frag` contains no `ghost` anywhere: the manifest lists only
`used`, and the body reads only `used`. On the ISF path the same check runs
again after the output rewrite below, because a rewrite can consume a knob's
only use — the warning then names the source parameter the same way. Close the
terminal and the drop is not recorded in the file; the knob simply is not
there.

## Baking

Some source inputs are fixed at one value in the body instead of becoming
knobs. That is **baking**: the value is substituted as a literal everywhere the
source read the input, and no parameter is emitted. Three kinds of input are
baked:

- **ISF inputs beyond the seven-knob budget.** Eligible float inputs become
  knobs up to seven; each surplus one is baked at its source default. The
  terminal names each one:

  ```text
  note: baked: k7 -> 0.5 (over 7-param budget)
  note: baked: k8 -> 0.5 (over 7-param budget)
  ```

- **Non-float ISF inputs.** A colour, point, bool, long or string input has no
  knob form, so it is baked as a GLSL literal of its default — a colour default
  becomes a `vec4(...)`, a `long` becomes its index in its `VALUES` list:

  ```text
  note: input 'tint' (type color) baked to vec4(1.0, 0.5, 0.25, 1.0)
  ```

- **Speed-named floats**, as above: any parameter whose snake-cased name
  contains `speed`, `rate`, `frequency` or `freq`, on any source format. The
  source default is baked **verbatim**, not clamped to knob range — a
  `frequency` default of `2.0` is written into the body as `2.0`:

  ```text
  note: baked: speed -> 0.5 (speed baked per rule 4)
  ```

The order matters on the ISF path: image, non-float and speed-named inputs are
settled before the budget is applied, so the seven knobs are the first seven
eligible inputs, not simply the first seven inputs in the file.

Baked inputs are named **on the terminal** — in the `note:` lines above — and
the file does not list them. Open the `.frag` and you find only the substituted
literals; there is no baked-input list to read back. Baked and dropped notices
are terminal-only. Two other disclosures do live in the file — the
`UNVERIFIED` marker for an unchecked assumption, and the audio reader's
comments for the waveform stand-in — but neither lists a baked or dropped
input ([below](#the-unverified-marker)).

## Pan and aspect

**Pan** is the parameters named `x` and `y` that move the image. They exist
only when the source asks for a mouse position: an ISF `MOUSE`, a GLSLSandbox
`mouse` uniform, or Shadertoy's `iMouse`. How many pan knobs appear depends on
the format:

- **ISF:** the pair is added at position `0.5` only when two budget slots are
  free and `x`/`y` are unused; otherwise the mouse is fixed at the centre and
  the terminal says so (`MOUSE -> static centre`). The substitution is
  `vec2(x, y)`, or `vec4(x, y, 0.0, 0.0)` when the source declares
  `uniform vec4 MOUSE`.
- **Shadertoy:** each `iMouse` axis the body actually reads becomes a knob at
  `0.5` — a body reading only `iMouse.x` gains only `x`. Axes are emitted in
  pixel units (`x * resolution.x`), so the source's own `/ iResolution`
  arithmetic still normalises them.
- **GLSLSandbox:** both `x` and `y` are appended after the uniform knobs, at
  `0.5`, and `mouse` is substituted as `vec2(x, y)`. **Known defect:** with
  seven uniform knobs already spent, the manifest is truncated to seven and
  omits `x`/`y`, while the body still reads `vec2(x, y)` — the run reports
  `7 params · validated` for a body naming two undeclared identifiers. Do not
  rely on pan surviving a full GLSLSandbox budget.

**Aspect** keeps shapes round on a non-square canvas. The factor is always
`resolution.y / resolution.x` — `div` — applied to the y axis. On the ISF path,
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

Note what is *not* in the output: there is no blanket
`uv -= vec2(x, y * div)` line. Pan knobs replace the mouse expression where it
stood in the source, and the aspect factor scales the centred uv separately.
The two meet only when the source itself combined them.

## Transparency

The final output assignment is rewritten into one of two patterns, and picking
the wrong one is invisible to every structural check the converter runs.

A **procedural** shader — one that never samples the image — uses
`coloredPixels`: alpha is how bright the pixel is.

```glsl
{
    vec3 vs2Final = vec3(uv.x, uv.y, 0.5);
    float coloredPixels = dot(clamp(vs2Final, 0.0, 1.0), vec3(1.0));
    fragColor = vec4(vs2Final * color.rgb, alpha * coloredPixels);
}
```

An **image-input** shader — one that samples `imageTex` after conversion —
uses the image's own alpha instead:

```glsl
{
    vec3 vs2Final = c.rgb * (0 + amount * (1 - 0));
    fragColor = vec4(vs2Final * color.rgb, c.a * alpha);
}
```

Swap them and the shader still validates, but it is wrong on screen. The
procedural pattern on an image shader makes alpha follow the image's
brightness, so it renders as a solid rectangle wherever the image is bright
and ignores the image's own transparency — the black rectangle where the alpha
should be. The converter therefore decides from whether the converted body
actually samples `imageTex`, not from the source format. The image pattern
adds no bounds mask of its own: alpha is the source's alpha term times the
engine `alpha`, nothing else. Only the final `fragColor` assignment is
rewritten; a source that writes output on several branches keeps its raw
assignments on the others.

## The entry point

Shadertoy and PlainGLSL sources enter through `mainImage()`; GLSLSandbox and
ISF sources through `main()`. Both are normalised to a single shape:

- A `mainImage(out vec4 <out>, in vec2 <in>)` signature is **inlined**:
  the signature becomes `void main(void)`, the out parameter's uses become
  `fragColor`, and the in parameter's uses become `texCoord` — already a
  normalised 0–1 uv in VS 2, unlike Shadertoy's pixel-space `fragCoord`.
  There is no global `gl_FragColor` rename on this path: the transparency
  rewrite accepts a final `gl_FragColor = vec4(...)` assignment, and a
  non-final `gl_FragColor` left in the body declines at structural
  validation. The transparency rewrite above then runs inside `main()`, so
  `coloredPixels` (or the image-alpha form) follows the wrapped body.
- A GLSLSandbox or ISF `void main()` — or a PlainGLSL body that already has
  one — is already the entry point and is kept as written; the same output
  rewrite runs inside it, and `gl_FragColor` is renamed to `fragColor`
  throughout these bodies.

No entry point at all declines with `missing-entry-point` — see
[What converts](what-converts.md).

**Known defect:** the entry-point search runs on the body with comments
intact — only the `--force` fallback strips comments before checking. A
commented-out `mainImage(...)` therefore satisfies the search, and the run
writes a file reported as validated that contains no real entry point. The
source's only entry point is the comment on its first line:

```glsl
// void mainImage(out vec4 fragColor, in vec2 fragCoord) { fragColor = vec4(1.0); }
float helper(vec2 uv) { return uv.x; }
```

```text
$ vs2convert commented.shadertoy
[ok] commented.shadertoy  ->  commented.frag
    Shadertoy · 0 params · validated
```

```glsl
// void main(void){ {
    vec3 vs2Final = (1.0).rgb;
```

That is a bug to fix, not a behaviour to rely on: detection does not ignore
comments here, whatever it does everywhere else.

## Engine variables

VS 2 supplies these names to every shader. They cost no parameter slot, a
converted shader never redeclares one, and the converter strips the source's
uniform declarations for them (the engine and the manifest supply them):

| Name | VS 2 supplies |
|---|---|
| `resolution` | output size |
| `time` | seconds |
| `texCoord` | the 0–1 uv |
| `color` | the layer tint |
| `alpha` | the layer alpha |
| `imageTex` | the image bound to the layer |
| `imageResolution` | the bound image's size |
| `fftTex` | the audio spectrum sampler |

`fftTex` belongs on this list for the same reason `imageTex` does: it is an
engine binding, not a parameter. A shader that declares a sound channel reads
it (below) and spends no knob slot doing so — the `react` knob that scales the
read is a separate, ordinary parameter. A global redeclaration of any of these
names is a suitability decline; a local shadowing declaration is renamed
([Naming](#naming)).

## Converting a sound channel

When pass metadata declares a channel `audio`, that channel is not an image.
It is converted against VS 2's fixed audio sampler, `fftTex`, through a reader
the converter emits into the file. Here is what that involves, in the order
the pieces appear.

### The reader sits after the precision block

The emitted order is: manifest, precision block, the `hzToX` / `stAudioTex`
block, then `main()`. GLSL needs the functions declared before the body calls
them, and the precision statement before any `const float`, so the reader is
inserted after the `#ifdef GL_ES` block and before `main()`.

`hzToX` is the FFT axis the reader ships: three constants — `FFT_MIN_HZ`,
`FFT_MAX_HZ` and `FFT_LOG` — plus a function that clamps a frequency and mixes
its linear and log positions (`mix(lin, lg, FFT_LOG)`). The comments above the
constants in the file state the build and sample rate they came from (VS 2
2.4.0, 48 kHz), that the axis top should track the host rate's Nyquist, and
that you should recalibrate on another build. `stAudioLevel` then samples
`fftTex` at `vec2(hzToX(x * 22050.0), 0.0)`, scaled by `react` and clamped to
`0.0–1.0`. That level is the spectrum row (`y < 0.5` in `stAudioTex`). The
waveform row (`y >= 0.5`) is the labelled stand-in
`0.5 + 0.5 * lvl * sin(uv.x * 300.0 + time * 12.0)`, because VS 2 supplies no
waveform — the comments above the reader say so in the file.

### Supported sample rewrites

Only direct samples on the declared channel rewrite:

| Source shape | Emitted form |
|---|---|
| `texture(iChannelN, uv)` | `stAudioTex(uv)` |
| `texture(iChannelN, uv, bias)` | `stAudioTex(uv)` — bias dropped |
| `textureLod(iChannelN, uv, lod)` | `stAudioTex(uv)` — lod dropped |
| `texelFetch(iChannelN, xy, lod)` | `stAudioTex(vec2((float(xy.x) + 0.5) / 512.0, xy.y == 0 ? 0.25 : 0.75))` |

A bias or lod argument has no meaning for a synthesised spectrum row, so both
are dropped rather than carried. `texelFetch` maps onto the same texture:
`x` is scaled across the 512-wide row, `y == 0` selects the spectrum row
(`0.25`), any other row selects the waveform row (`0.75`).

### Anything else declines

If an `iChannelN` identifier survives the rewrite — the channel passed to a
helper function, a `textureGrad(...)` call, any shape not in the table — the
conversion declines with `shadertoy-audio-sample-shape`, exit 1, rather than
letting the image rename sample the wrong texture. `--force` does not override
it. Rewrite the reads into a supported shape, or convert by hand.

### The `react` knob

The reader scales every level by `react`, so the manifest must carry that
knob, at default `1.0` with no `min`/`max`, like every other parameter:

- **No source `react`, a slot free:** the knob is added. One conversion of a
  sound-reading body with no other parameters reports `1 param` — just
  `react`.
- **No source `react`, all seven slots spent:** the conversion declines with
  `convert/too-many-parameters`, exit 1, rather than dropping one of the
  source's knobs or the reader. `--force` does not override it either. Free a
  slot and reconvert.
- **The source declares `react` and the body reads it:** that knob is kept,
  but its default is **forced to `1.0`** so the sound read starts full. The terminal
  warning states the deviation with all three values — source default, shipped
  default, and the resulting level of the read:

  ```text
  note: source parameter `react` default 0.25 forced to 1.0: it now also
        scales the sound read, which starts full (DEVIATION: source 0.25,
        shipped 1.0; read gain 1.0 instead of 0.25)
  ```

  If the body never reads its declared `react`, the knob is first dropped as
  dead (see [Dead parameters](#dead-parameters)), and the reader then adds a
  fresh `react` at `1.0` — with no deviation warning, because the dropped
  knob was never scaling anything.

### Notes versus the marker

Declared audio produces its disclosure on the terminal, as `audio:` notes:

```text
note: audio: iChannel0 is audio: mapped to VS-2's audio input, fftTex
note: iChannel0 is audio: converted against VS-2's fixed audio sampler
      fftTex. The spectrum row is real; the waveform row is an
      approximation (VS 2 supplies none).
```

The same statement sits in the emitted reader's comments in the file. But **no
`UNVERIFIED` marker is added** for the waveform stand-in, on either surface:
the notes and the comments are the disclosure, and they are not a marker.

Contrast the undeclared case: the same body with no metadata converts as an
unverified image — the channel is mapped to `imageTex`, `fftTex` never appears,
and the file carries an `UNVERIFIED` marker (next section). Which surface
carries which signal:

| Case | Terminal | File |
|---|---|---|
| Channel declared `audio` | `audio:` notes; spectrum real, waveform an approximation | reader comments say the same; **no** `UNVERIFIED` marker |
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

When a conversion rests on an assumption the tool could not check — the usual
case is a single Shadertoy channel with no metadata saying what it holds — the
doubt is written into the file, because the terminal is closed by the time
anyone opens the `.frag` in VS 2. It is a single comment line after the
manifest:

```text
// UNVERIFIED: iChannel0 is a Shadertoy binding slot, not a guaranteed image - it may be a feedback buffer,...
```

The marker body is the first sentence of the warning, capped at 100
characters and cut on a word boundary, with `...` where it was cut. That cap
is the only shortening the file gets. The default terminal shows a short
version — a headline and two lines of consequence:

```text
[!] unverified: iChannel assumed to be a plain image
    Shadertoy channels can also be buffers, cubemaps or video,
    and only the shader page says which. Check it there, or add a
    <name>.stmeta.json beside the .txt. A sound channel declared
    as audio reads VS 2's fftTex.
```

`-v` adds the full paragraph on stderr; it does not gate the other notes,
which print in full either way (see [Reading the output](cli.md#reading-the-output)). Under
`--strict` the run exits 5 before writing anything, so a strict run never
produces this marker at all.

This marker is the only *marker* the file carries: a one-line record, in the
file itself, that an assumption went unchecked. Baked and dropped notices stay
on the terminal, and the declared-audio waveform disclosure is terminal notes
plus reader comments — neither is written as an `UNVERIFIED` marker, for the
reasons in the [sound-channel section](#converting-a-sound-channel) above.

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

The manifest it writes (`uuid` shown from this run; yours will differ):

```json
/*
{
    "author": "VS-2 Convert",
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

At the shipped position `0.4` the wrap evaluates to `3.0`, the source default,
so the first frame matches the source; turning the knob sweeps `1` to `6`
through the same expression. That is the whole bargain of this page: the
manifest stays inside `0.0–1.0`, and the body keeps the real numbers.
