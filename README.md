# vs2convert

Turn a Shadertoy, ISF, or GLSLSandbox shader into a `.frag` file for VS 2.

One command reads the source, works out what kind of shader it is, converts
the body and parameters, checks the result against VS 2's rules, and writes
the file. Converting doesn't download anything, and it doesn't need a GPU
unless you ask it to render the result.

This is an independent project. It is not affiliated with or endorsed by
Imaginando, the maker of VS 2.

## Example

```sh
$ vs2convert shader.fs
✅ shader.fs  ->  shader.frag
  GLSLSandbox · 0 params · validated
```

## What you need

- Python 3.10 or newer. Development and testing use 3.13.
- VS 2, to load the finished `.frag`.
- For `--verify`: `moderngl`, NumPy, Pillow, and a working OpenGL driver.

## Install

```sh
pipx install vs2convert            # the command, isolated
uv tool install vs2convert         # the same, with uv
pip install vs2convert             # library use
pip install "vs2convert[render]"   # plus --verify
```

`pipx` and `uv` print where they put the command. If `vs2convert` is not
found afterwards, run `pipx ensurepath` or `uv tool update-shell` and open a
new shell.

Or run it once without installing:

```sh
uvx vs2convert shader.fs
```

### Render verification

`--verify` needs three extra packages. Add the `render` extra to whichever
install you used:

```sh
pipx install "vs2convert[render]"
# or
uv tool install "vs2convert[render]"
# or
pip install "vs2convert[render]"
# or, for a one-off run
uvx --from "vs2convert[render]" vs2convert shader.fs --verify
```

## Convert a shader

```sh
vs2convert shader.fs
```

That writes `shader.frag` next to the input. You can name the output
yourself:

```sh
vs2convert shader.fs path/to/output.frag
```

Other common runs:

```sh
vs2convert shader.fs --dry-run        # print the result, write nothing
vs2convert shader.fs --verify         # convert, then render and measure it
vs2convert shader.fs --audio          # also write shader_audio.frag
cat shader.glsl | vs2convert - out.frag
```

With stdin you must give the output path. There is nowhere else to put it.

A successful run looks like this:


```sh
✅ julia.fs  ->  julia.frag
  ISF · 2 params · validated

  note: baked: speed -> 0.5 (speed baked per rule 4)
```

`-v` shows the steps it took and the full text of every note.

## What it can and cannot convert

It reads ISF, Shadertoy, and GLSLSandbox sources. HLSL and MilkDrop shaders
are detected and declined; `--force` cannot override that. Detection looks
for HLSL syntax (`frac`, `lerp`, `texture2D`, `SV_Target`, `Texture2D`,
`technique`, `floatN main`), so an unusual HLSL file can slip through;
`--verify` will usually catch it.

VS 2 binds one image, exposed as `imageTex`, so a shader may use one image
input. Two distinct image inputs, or two different `iChannel`s, are declined
rather than silently collapsed onto the first; `--force` cannot override that
either.

VS 2 takes at most 7 parameters. A source whose Shadertoy parameters block
or uniform declarations name more than 7 knobs is declined, and `--force`
does not override it. Engine variables (`time`, `resolution`, `imageTex` and
the rest) are supplied by VS 2 and cost no slot. ISF INPUTS are handled
differently: beyond the first 7 they are
baked into the shader at their default values, and every baked input is
listed by name in the output, not only under `-v`. None are dropped
silently.

Every file that gets written has passed the structural validator. That check
covers the manifest and the shape of the body; it does not compile the GLSL.
If the result is structurally invalid, the run declines instead of writing
it. There is no `--validate` flag because validation is not optional. Use
`--verify` when you need evidence that the shader compiles and draws.

## Reading the output

Declines print the stage and gate that stopped the conversion, what to do
about it, and a link that opens a GitHub issue with the command and source
already in the body:

```

❌ broken.fs - declined
  convert/missing-entry-point: no mainImage() or main() entry point
  found
    The source has no mainImage()/main(). Check that it is a
  complete shader.
  -> fix the source, or convert it by hand
  exit 1 . nothing written
```

A note that starts with `UNVERIFIED` is different from a refusal. The
conversion was written, but the tool could not prove one part of the mapping
matches the original. One case is a Shadertoy `iChannel`: VS 2's `imageTex`
is not a drop-in replacement for every channel type, so the output is marked
and you should look at it in VS 2 before trusting it. The file is written and
the run exits 0. With `--strict` the run exits 5 instead, and writes nothing.

## Options

**`--verify`** renders the converted file headlessly and prints the measured
luminance mean, spread, alpha and motion. It answers "does this compile and
draw something that moves", not "does this match VS 2". A passing render is
evidence the file works, not proof it looks like the original. Needs the
render extra and a GL driver.

**`--dry-run`** prints the converted shader instead of writing it. Useful
when you want to read the manifest or diff two attempts. The shader is the
only thing on stdout, so `vs2convert x.fs --dry-run > x.frag` writes a
valid file; the verdict goes to stderr.

**`--force`** converts past a capability gate. It warns that the output is
very likely broken, because it usually is. It cannot override HLSL/MilkDrop,
image-input and channel limits, the 7-parameter budget, or a source with no
`mainImage()`/`main()` entry point.

**`--strict`** exits 5 if the conversion is only `UNVERIFIED`, and writes
nothing. Use it in scripts that should not accept a maybe.

**`--audio`** writes two files from one input: `<name>.frag`, the plain
conversion, and `<name>_audio.frag` with a `react` knob and one knob driven by
the audio bands. A source that declares a Shadertoy sound channel gets 05's
made-up spectrum in the plain file, so the companion is the one that reads
`fftTex`; every other source keeps the plain body it would get without
`--audio`. When the plain manifest already uses all seven slots, the knob in slot
5 (index 4) becomes a `const <NAME>_BASE` so `react` can take the slot; with
fewer than seven, nothing is demoted. The pair carries different UUIDs, so
VS 2 treats them as two Materials. Without `--audio`, output is byte-identical
to before. Needs an explicit
output path with stdin, and cannot be combined with `--dry-run`.

**`--bass LO-HI`, `--mid LO-HI`, `--high LO-HI`** set the three band ranges
in Hz for `--audio` (defaults `40-150`, `250-2000`, `4000-12000`). LO must be
at least 0 and less than HI. The ranges are emitted into the audio file as
constants; retune them there or here.

**`--react KNOB=BAND:STRENGTH[,...]`** picks which knob the audio file drives,
e.g. `--react glow=bass:1,mid:0.5`. Repeatable for more knobs. Bands are
`bass`, `mid` and `high`; strength 1 moves the knob a quarter of its range at
full band. Without `--react`, bass drives the first knob at strength 1. With
no knobs at all, the audio file gets `react` and the reader, and the run says
why nothing is driven.

**`--meta FILE`** supplies Shadertoy pass and channel metadata. The tool also
looks for `<stem>.stmeta.json` beside the source, a lone `*.stmeta.json` in
the same directory, or an inline `/*{...}*/` JSON block at the top of the
source. Precedence is `--meta`, then sidecar, then inline. Only
Shadertoy-style sources consult it; passing `--meta` with an ISF or
GLSLSandbox file is ignored, with a note. Details are in
[docs/shadertoy.md](https://github.com/andrewpmiller/vs2convert/blob/main/docs/shadertoy.md).

**`-v`, `--verbose`** shows every step and the full text of each note.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Converted, validated, and rendered if you asked for it |
| 1 | Declined, including a validation failure or a failed render check; also the input or metadata could not be read |
| 2 | Render verification unavailable (missing packages or no usable GL context), or bad command-line usage |
| 3 | Declined at the suitability stage: the format is recognised but cannot be converted |
| 4 | Could not write the output: missing directory, write error, or the output path is the input |
| 5 | `--strict` was set and the conversion was unverified |

## When it declines

The message names the gate, so start there.

- **`convert/missing-entry-point`** means the file has no `mainImage()` or
  `main()`. It is not a complete shader, or it was truncated.
- **A suitability decline (exit 3)** means the format is recognised but
  cannot be converted: HLSL or MilkDrop, more than 7 parameters, or distinct
  `iChannel`s. `--force` does not override these. The action line says whether
  to edit the source or port it by hand.
- **A channel the metadata declares (exit 1)** means the source reads a
  channel VS 2 has no input for (buffer, cubemap, keyboard). Change the
  channel to a texture, or convert by hand. `--force` does not override it.
  An `audio` channel is not declined: it reads VS 2's `fftTex` sampler.
- **"would overwrite"** means the output path is the input, whether you named
  it or the default `.frag` would replace a `.frag` input. Give the output a
  different name.
- **"render verification unavailable"** means `--verify` could not run. Install
  the render extra or fix the OpenGL driver. It is not a shader failure; a
  machine with no usable GL context exits 2 and says so.
- **"two image inputs"** means exactly that. Keep one image path; `--force`
  will not collapse them.

If you think the converter got it wrong, use the issue link the decline
prints. It includes the command, the rejection, and the source, which is what
makes the report actionable.

## Contributing

Start from a checkout:

```sh
git clone https://github.com/andrewpmiller/vs2convert.git
cd vs2convert
uv venv --python 3.13 .venv
uv pip install -e ".[dev,render]"
.venv/bin/python -m pytest
```

Contributions are accepted under the MIT license with a DCO sign-off. Use
`git commit -s`. The hooks, coverage and test rules are in
[CONTRIBUTING.md](https://github.com/andrewpmiller/vs2convert/blob/main/CONTRIBUTING.md).

Bugs and bad conversions: open an issue at
<https://github.com/andrewpmiller/vs2convert/issues>.

## License

MIT. See `LICENSE`.
