# The command line

*Part of the [vs2convert](../README.md) documentation.*

The basic form takes a source file and, optionally, where to write the
converted shader:

```sh
vs2convert my-shader.fs                  # writes my-shader.frag beside the input
vs2convert my-shader.fs path/to/out.frag # writes where you say
cat my-shader.glsl | vs2convert - out.frag
```

With no output path, the converted file lands beside the input with the
same stem and a `.frag` ending. The manifest and the body in that file are
plain text you can edit by hand and load in VS 2.

## Reading from stdin

`-` as the source reads the shader from stdin, and then an output path is
mandatory:

```sh
cat my-shader.glsl | vs2convert - out.frag
```

There is no input filename to take the output name from. The run stops
with exit 2 and writes nothing if you leave it out. That rule applies
even with `--dry-run`. The output path is required before anything else
happens. A dry run still writes nothing to it.

## `--dry-run`

**What it changes.** Nothing is written. The converted shader is the only
thing on stdout, and the verdict line and warnings go to stderr, so this
redirects to a valid file:

```sh
vs2convert my-shader.fs --dry-run > my-shader.frag
```

**What it costs.** No file appears unless you save stdout yourself.

**Reach for it when** you want to read or diff a conversion, or pipe the
result somewhere, without writing into the source folder.

## `--verify`

**What it changes.** After converting, it renders the result headlessly
and prints the measurements on the success line: luminance mean, spread,
alpha and motion. It needs the `render` extra and a working GL driver; see
[install.md](install.md). Without them the run exits 2, reports "render
verification unavailable", and writes nothing. That is a missing render
stack, not a shader failure.

**What it costs.** The render extra, a GL driver, and the time to render.

**Reach for it when** you want machine evidence that the file compiles and
draws before opening VS 2. Your eyes in VS 2 still judge whether it looks
right.

For a shader with a declared sound channel, the render pipeline binds a
synthetic `fftTex`. The file compiles and draws. The command-line tool
does not run the quiet-versus-loud comparison (`run_audio_reaction`).
**A passing `--verify` does not prove the shader reacts to sound.**

## `--force`

**What it changes.** It converts past a forceable capability gate instead
of declining, and warns that the result is very likely broken. At the
convert stage the warning reads:

```text
note: FORCED past a hard conversion gate: the output is very likely
      broken. Treat it as a starting point for a manual conversion, not
      as a working shader.
```

**What it costs.** The converted shader is a starting point, not a working shader.
Some forced conversions come out as a minimal fallback body. A forced
conversion still has to pass VS 2's structural validation. `--force`
does not override the validator. A forced result that fails validation
still declines.

**Reach for it when** you know the gate is wrong for this source and accept
the risk, or you want that starting point for a manual conversion.

`--force` cannot override nine gates:

- an HLSL or MilkDrop source (`hlsl-milkdrop`)
- an ISF source calling `texture2D()` or `tex2D()` (`glsl-texture2d`)
- two or more distinct Shadertoy channels (`shadertoy-multi-channel`)
- a channel the metadata declares a buffer, cubemap or keyboard
  (`shadertoy-unrepresentable-channel`)
- a channel declared `audio` read in a sample shape the converter does not
  handle (`shadertoy-audio-sample-shape`)
- an ISF source with two or more image inputs (`isf-multiple-image-inputs`)
- the seven-parameter budget (`too-many-parameters`, at either stage; see
  [Exit codes](#exit-codes))
- no entry point. The source has no `mainImage()` or `main()`
  (`missing-entry-point`)
- emitted GLSL that does not compile (`glsl-compile`)

In particular, `--force` overrides neither audio decline. It does not get
past an unsupported audio sample shape, and it does not get past a declared
sound channel that has no free slot for its `react` knob. Both still exit
1 with `--force`. And a `--force` run that trips a forceable gate still
declines when the source has no entry point.

Why each gate exists is covered in [What converts](what-converts.md).

## `--strict`

**What it changes.** If the conversion carries an `unverified` warning,
the run exits 5 and writes nothing. The check runs before the write, so no
`.frag` file appears.

**What it costs.** An unverified conversion produces no file at all, which
is the point in a script but a surprise interactively.

**Reach for it when** you run a batch or a script that should only accept
settled conversions. Drop `--strict` to get the file with its warning
marker instead.

## `--meta FILE`

**What it changes.** It supplies pass and channel metadata as JSON,
telling the converter what each `iChannel` slot holds. The
metadata comes from the first of these sources that applies, in this
precedence order:

1. `--meta FILE` on the command line
2. a sidecar beside the source: `<stem>.stmeta.json`, the full filename
   with `.stmeta.json` appended, or a lone `*.stmeta.json` in the same
   folder
3. the first inline `/*{...}*/` block in the source

That order is a precedence order, not a fallback chain. On a
Shadertoy-style or PlainGLSL source, the sidecar the run selects, if it
does not parse, aborts the run with exit 1 rather than falling through to
the inline block. If no sidecar matches, for example
two unrelated sidecars sit beside the source, none is used and resolution
reaches the inline block. A missing or malformed `--meta` file aborts the
same way. Only the first `/*...*/` block counts as inline metadata. If
it is not metadata JSON, inline metadata is absent. Later blocks are not
tried. See [shadertoy.md](shadertoy.md) for the metadata forms.

Shadertoy-style, PlainGLSL and GLSLSandbox sources consult metadata. ISF
sources ignore it. `--meta` on an ISF source is ignored with an
`ignoring --meta:` warning. A sidecar beside one is ignored silently.

Metadata also accepts optional provenance keys `author`, `credit`, `license`
and `url`. `author` (or `credit` when `author` is absent) becomes the manifest
`author`; `url` becomes the manifest `url`; the credit and license are
written into the provenance comment after the manifest. With none of these
keys the manifest `author` is empty — the converter never claims authorship.
ISF sources use their own header fields (`AUTHOR`, `CREDIT`, `LICENSE`,
`URL`) instead. See [Shadertoy sources](shadertoy.md#the-sidecar) and
[Source credits and provenance](what-converts.md#source-credits-and-provenance).

A channel can be declared `audio` in the metadata. That declaration
gives the channel the `audio` status. `audio` differs from `confirmed`
and from `unverified`. The generator converts that channel against VS
2's `fftTex` sound sampler. It adds a `react` knob. The run reports it
with terminal `audio:` warnings.
With no metadata at all, the channel stays `unverified` and is guessed as
the `imageTex` image. Declaring `audio` is what opts a sound channel out
of that guess.

**What it costs.** You have to supply correct JSON. On a source that
consults metadata, a broken file stops the run instead of being skipped.

**Reach for it when** a Shadertoy channel needs declaring, sound above all,
or when the warning below tells you a channel was guessed.

## `-v`, `--verbose`

**What it changes.** It adds progress steps (`reading ...`, `converting`)
and prints the full `UNVERIFIED` paragraph on stderr. Warnings already print
in full without it, and the flag does not change the conversion or the
file.

**What it costs.** More output to read.

**Reach for it when** the short warning block is not enough and you want
the full paragraph that explains the guess.

## Reading the output

A good run looks like this:

```text
✅ julia.fs  ->  julia.frag
    ISF · 2 params · validated

  note: baked: speed -> 0.5 (speed baked per rule 4)
```

The success line means the shader converted and passed validation. It
names the file that was written. With `--verify` the same line carries
the render measurements. It does not stop at `validated`.

A warning block means the file was written. One part of the mapping is a
best guess. The usual case is a single Shadertoy channel with no metadata
saying what it holds, assumed to be a plain image. The written file
carries an `// UNVERIFIED:` line saying so ([The `UNVERIFIED`
marker](conversion-rules.md#the-unverified-marker)). Check the converted
shader against the original, or add metadata to settle it.

Lines beginning `note:` explain what the converter did along the way:
inputs baked at their source defaults, dead parameters dropped, defaults
clamped into knob range. For a declared sound channel they include:

```text
note: audio: iChannel0 is audio: mapped to VS-2's audio input, fftTex
note: iChannel0 is audio: converted against VS-2's fixed audio sampler
      fftTex. The spectrum row is real; the waveform row is an
      approximation (VS 2 supplies none).
```

A declared-audio run carries no `UNVERIFIED` marker for that waveform
approximation, on the terminal or in the file. An undeclared channel does
carry the marker, because it was guessed as an image instead.

If the source already has a `react` parameter, its default is forced to
`1.0` so the sound read starts full, and the run warns about it:

```text
note: source parameter `react` default 0.25 forced to 1.0: it now also
      scales the sound read, which starts full (DEVIATION: source 0.25,
      shipped 1.0; read gain 1.0 instead of 0.25)
```

A decline prints the reason, the next step and `exit N . nothing written`.
The stage in the decline line decides the code. `suitability/...` exits 3.
`convert/...` and `validate/...` exit 1.

## Exit codes

| Exit | Meaning | Real example |
|---|---|---|
| 0 | Converted and validated. With `--verify`, also rendered. | `vs2convert seven.shadertoy` |
| 1 | Declined at the convert or validate stage, or the input or metadata could not be read, or a render check failed. Nothing written. | `vs2convert --meta buf.json buf.shadertoy` (channel declared a buffer) |
| 2 | Render verification unavailable, or bad command-line usage. Nothing is written in either case. | `vs2convert --verify ok.fs` without the render extra; also `vs2convert --bogus ok.fs` and `vs2convert -` with no output path |
| 3 | Suitability decline. The source is not suitable for conversion at the first stage. Nothing written. | `vs2convert multi.shadertoy` (two distinct channels) |
| 4 | The output could not be written, for example an output path that is the input file, or a folder that does not exist. Nothing written. | `vs2convert ok.fs ok.fs` |
| 5 | `--strict` stopped an unverified conversion. Nothing is written. | `vs2convert --strict ch.shadertoy` |

One gate carries two codes. Read the stage word before the slash, not
the gate name after it. The stages are points in the run: `suitability`
is the first check, before conversion starts. `convert` is during
conversion. `validate` is the structural check on the finished file.

The seven-parameter budget is the case to watch:

- `suitability/too-many-parameters` exits **3**. A Shadertoy or
  GLSLSandbox source already over seven parameters declines at the
  first check, for example `vs2convert eight.shadertoy`.
- `convert/too-many-parameters` exits **1**. A source passed the first
  check with exactly seven parameters. A channel declared `audio` then
  needs an eighth slot for its `react` knob, so it declines during
  conversion, for example
  `vs2convert --meta pass.json noslot.shadertoy`.

Channel declines split by stage too. Two or more distinct `iChannel`s
decline at the first check (exit **3**). One channel declared a buffer,
cubemap or keyboard declines during conversion (exit **1**). Both audio
declines are convert-stage declines (exit **1**).
