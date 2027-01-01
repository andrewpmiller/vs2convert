# Shadertoy sources

*Part of the [vs2convert](../README.md) documentation.*

A Shadertoy `.txt` paste contains the **body only**. The file does not
state how many passes the shader has. It does not state which pass
writes the screen. It does not state the binding for each `iChannel`.
That information lives on the Shadertoy page.

`vs2convert` therefore converts the body, and tells you when the conversion rests
on a guess. You can remove the guess by supplying the channel data.

## Save two files

```
my-shader.shadertoy      # the body: mainImage(), iTime, iChannel0, ...
my-shader.stmeta.json    # what the channel slots are bound to
```

The sidecar is found automatically when it sits beside the source and is named
either `<stem>.stmeta.json` (`my-shader.stmeta.json` beside
`my-shader.shadertoy`) or `<full-filename>.stmeta.json`
(`my-shader.shadertoy.stmeta.json`); if both exist, the stem name is tried
first. As a fallback, if the directory contains
exactly one `*.stmeta.json`, the tool uses that file. This helps when
you keep the body and its metadata under different names. If two or
more sidecars are present and
none matches either name, none is used, and resolution falls through to the
inline block (or to no metadata).

Every path below is equivalent, in this precedence order:

1. `--meta FILE`
2. a sidecar beside the source (either name above, or the lone `*.stmeta.json`)
3. the first `/* ... */` comment block in the body, wherever it is

Precedence is not a fallback chain for a broken file. A missing
`--meta` file aborts the run with exit 1. A `--meta` or sidecar file
that does not parse also aborts the run with exit 1 (`could not read
pass metadata`). The run does not fall through to the next source. Fix
the file or remove it. The inline block is the exception. The tool
tries only the first comment block. If that block is an ordinary
comment rather than JSON metadata, there is no inline metadata. The
tool does not look at later blocks.

## The sidecar

The key that changes the safety verdict is `channels`:

```json
{
  "channels": {
    "iChannel0": { "sampler": "texture", "source": "a photo I supplied" }
  }
}
```

`sampler` is the important field. `source` is free text and only appears in
the confirmation message.

Optional provenance keys credit the source author in the converted manifest
and body:

```json
{
  "author": "Ada Lovelace",
  "credit": "after a shader by Charles Babbage",
  "license": "CC BY 4.0",
  "url": "https://example.com/shader"
}
```

`author` (or `credit` when `author` is absent) becomes the manifest `author`
verbatim; `url` becomes the manifest `url`. `license` and the credit are also
written into the provenance comment after the manifest, along with the
converting tool name. With none of these keys the manifest `author` is empty —
the converter never claims authorship. The same keys work through `--meta`,
the sidecar and the inline block; ISF sources use their own header fields
instead. See [The manifest](conversion-rules.md#the-manifest) and [Source
credits and provenance](what-converts.md#source-credits-and-provenance).

The inline form is the same JSON in a `/*{ ... }*/` block anywhere in
the `.shadertoy` file. It does not have to sit at the top. The tool
tries only the first comment block in the file:

```
/*{
  "channels": {"iChannel0": {"sampler": "texture"}}
}*/
void mainImage(out vec4 fragColor, in vec2 fragCoord) { ... }
```

`passes`, `final_pass` and `uniforms` are accepted if present. The tool
ignores them. It never selects a pass from them. The converter converts
the one body in the source file as supplied. If your Shadertoy shader
has several passes, supply the body you want converted. Use the final
pass body if you want the screen image. Supply its channel bindings
with it.

## What VS 2 can represent

VS 2 binds **one** image, exposed as `imageTex`; it also has a fixed audio
sampler, `fftTex`, which a channel declared `audio` reads. A Shadertoy channel
slot can hold many things, and only the shader page says which.

| `sampler` in the sidecar | Outcome |
|---|---|
| `texture`, `image`, `video`, `2d` | Converts; the channel is marked **CONFIRMED** |
| no sidecar, or the channel is absent from it | Converts, marked **UNVERIFIED**; `--strict` exits 5 |
| declared with no `sampler` | Converts, marked **UNVERIFIED** |
| `buffer`, `cube`, `cubemap`, `keyboard` | **Declined**: `shadertoy-unrepresentable-channel` |
| `audio` | Converts when the body reads the channel in a [covered sample shape](conversion-rules.md#supported-sample-rewrites) and a slot is free for `react`. The shader reads `fftTex` through an emitted `stAudioTex`. The manifest carries a `react` knob with default 1.0. That knob scales the read to silence at 0. The spectrum row is real. The waveform row is a labelled stand-in. No companion file is written |

Two rules hold regardless of the sidecar:

- A body that reads **two or more distinct** channels is declined with
  `shadertoy-multi-channel`, because both would have to be collapsed onto one
  `imageTex`.
- A body that reads a single channel converts, even with no metadata; it is
  simply flagged as unverified.

## Scope

Metadata is consulted for Shadertoy-style, PlainGLSL and GLSLSandbox
sources. ISF sources ignore it. `--meta` on an ISF source is ignored with a
warning. The tool does not load a sidecar beside an ISF source. See [The
command line](cli.md#--meta-file) for the precedence order.

## Worked example

```
mkdir -p shaders
# paste the body from the Shadertoy page
$EDITOR shaders/gradient.shadertoy
cat > shaders/gradient.stmeta.json <<'JSON'
{
  "channels": {"iChannel0": {"sampler": "texture", "source": "u.jpg"}}
}
JSON
vs2convert shaders/gradient.shadertoy
```

That converts with a confirmed channel binding. Without the sidecar the same
command still converts, but prints an `unverified:` block, and `--strict`
would exit 5.
