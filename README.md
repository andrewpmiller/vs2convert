# vs2convert

Turn a Shadertoy, ISF, or GLSLSandbox shader into a `.frag` file for VS 2.

```sh
pipx install vs2convert
vs2convert my-shader.fs
```

That writes `my-shader.frag` beside the input. Load it in VS 2 and check the
result. The sections below cover the choices you'll actually make:
sound-reactive shaders, checking a conversion before you trust it, and what
to do when the converter stops.

## Install

You need Python 3.10+ and VS 2.

```sh
pipx install vs2convert              # command only, isolated (recommended)
uv tool install vs2convert           # same, with uv
pip install vs2convert               # library use
```

Run it once without installing:

```sh
uvx vs2convert my-shader.fs
```

`--verify` needs a render stack. Add the `render` extra to whichever install
you chose:

```sh
pipx install "vs2convert[render]"
```

## Convert a shader

```sh
vs2convert my-shader.fs
```

The output goes beside the input by default. Name it yourself when you want
it somewhere else:

```sh
vs2convert my-shader.fs path/to/output.frag
```

A good run looks like this:

```text
✅ julia.fs  ->  julia.frag
  ISF · 2 params · validated

  note: baked: speed -> 0.5 (speed baked per rule 4)
```

Notes like `speed` above mean the converter folded that control into the
shader at its source default, so VS 2's own speed control drives the
animation. Add `-v` when you want every note in full.

Common runs:

```sh
vs2convert my-shader.fs --dry-run         # print the converted shader, write nothing
vs2convert my-shader.fs --verify          # convert, render headlessly, print measurements
vs2convert my-shader.fs --meta pass.json  # Shadertoy pass/channel metadata
cat my-shader.glsl | vs2convert - out.frag
```

Reading from stdin requires an explicit output path.

## Load it in VS 2

A written file has passed VS 2's structural checks. Those checks cover the
manifest shape, the parameter count, and the body form. Load it, set the
knobs, and look at it moving. Conversion preserves the source's default
look. Knob ranges then follow VS 2's fixed positions from 0 to 1. The
shader recovers real magnitudes inside its body.

Two kinds of output deserve attention:

- An `unverified` warning means the file was written and one part of the
  mapping is a best guess. The usual case is a Shadertoy channel with no
  metadata saying what it holds. VS 2 binds that channel to its image input. That is right
  for a picture and wrong for a buffer or video. Check the result in VS 2
  before trusting it. Add metadata to settle it.
- A decline means nothing was written. The message says why and what to do
  next. See [When a conversion stops](#when-a-conversion-stops).

For scripts and batch runs, `--strict` fails `unverified` results with exit
5 and writes nothing.

Use `--verify` when you want machine evidence before opening VS 2. It
renders the file headlessly and prints luminance mean, spread, alpha, and
motion. A pass means the shader compiles and draws something moving. Your
eyes in VS 2 judge whether it looks right.

## Shaders that read sound

### Shadertoy sound channels

If your Shadertoy shader reads a sound channel, name that channel in the
pass metadata. Use `--meta`, a `.stmeta.json` sidecar beside the source, or
an inline `/*{...}*/` block at the top of the file. Then convert as usual:

```sh
vs2convert my-shader.fs --meta pass.json
```

The converted shader reads VS 2's `fftTex` spectrum sampler and carries a
`react` knob, full by default, so it reacts as soon as you load it. Turn
`react` to 0 and the sound stops affecting it.

The spectrum the shader reads is real. The waveform row is a stand-in built
from the spectrum level, because VS 2 gives the converter no waveform to
read. Check that part by eye in VS 2.

Two cases stop with a decline. The source already spends all seven knobs,
so adding `react` means dropping one of yours. The other case is a sound
channel read in a shape the reader cannot express. The message names the
problem. The fix is a source knob to spare, or converting that one by hand.

### All other shaders

Wire the sound response in VS 2's Matrix:

1. Load the converted shader and set the knobs to a baseline look you like.
2. Map a knob to an audio trigger or a spectrum band.
3. Play the track and tune the mapping live.

Motion and scale knobs respond well to bass. Colour knobs respond well to
the highs. The converted knobs are the visual controls the Matrix drives.

## Options

| Option | What it does | Reach for it when |
|---|---|---|
| `--verify` | Converts, renders headlessly, prints mean / spread / alpha / motion | You want evidence it compiles and moves before opening VS 2 |
| `--dry-run` | Prints the converted shader; verdict goes to stderr | You want to read or diff the result without writing a file |
| `--force` | Converts past soft capability gates, with a loud warning | You know the gate is wrong for this source and accept the risk |
| `--strict` | Fails the run with exit 5 and writes nothing when the result carries an `unverified` warning | Scripts and batch jobs that should only accept settled conversions |
| `--meta FILE` | Supplies Shadertoy pass/channel metadata | A Shadertoy channel needs declaring, texture, sound, or otherwise |
| `-v`, `--verbose` | Shows every step and the full text of each note | A note was cut short and you need the whole story |

`--force` still stops for hard limits: HLSL/MilkDrop sources, more than one
image/channel input, Shadertoy sources over seven knobs, and files with no
`mainImage()`/`main()`.

`--meta FILE` takes precedence. Without it, the tool uses, in this order, a
`<stem>.stmeta.json` sidecar beside the source, a lone `*.stmeta.json` in
the same folder, or an inline block. Details are in
[docs/shadertoy.md](https://github.com/andrewpmiller/vs2convert/blob/main/docs/shadertoy.md).
Metadata only affects Shadertoy-style sources; ISF and GLSLSandbox sources
ignore it.

Exit codes and full flag help: `vs2convert --help`.

## When a conversion stops

The message prints the reason, the next step, and a link that opens a
GitHub issue with your command, the refusal, and the source already filled
in. Grouped by what to do:

- **The file is incomplete.** No `mainImage()`/`main()` found. Point
  `vs2convert` at the complete shader.
- **VS 2 has no input for what the source reads.** HLSL and MilkDrop
  sources, two image inputs or two Shadertoy channels, and channels
  declared as buffer, cubemap, or keyboard all stop here. Keep one image
  path, or convert by hand. A channel declared as sound follows the sound
  path above.
- **Too many knobs.** VS 2 offers seven. Shadertoy sources over seven stop;
  remove a parameter or convert by hand. ISF sources keep their first seven
  as knobs and bake the rest at their defaults. Every baked input is listed
  by name in the output.
- **The output would overwrite the input.** Give the run a different output
  name.
- **Render verification unavailable.** `--verify` could not run. The
  `render` extra is missing, or the machine has no usable GL context.
  Install `"vs2convert[render]"` or fix the driver, then retry. The run
  exits with code 2.

If you think the converter got it wrong, use that issue link. It makes the
report actionable without extra digging.

## Worth knowing

- VS 2 binds one image, `imageTex`, plus the spectrum sampler, `fftTex`.
  One image input converts. Two distinct inputs stop.
- Engine variables such as `time`, `resolution`, and `imageTex` come from
  VS 2 and cost no knob slot.
- Format detection looks for common HLSL markers, so an unusual HLSL file
  can slip through. `--verify` catches the result in this case.
- Converting needs no network and no GPU. Rendering with `--verify` needs
  the render extra and a GL driver.

## Help and development

```sh
vs2convert --help
```

Bugs and bad conversions: <https://github.com/andrewpmiller/vs2convert/issues>.
Include the source, the exact command, and the full output.

Contributions are MIT-licensed with a DCO sign-off, `git commit -s`. Start
from a checkout:

```sh
git clone https://github.com/andrewpmiller/vs2convert.git
cd vs2convert
uv venv --python 3.13 .venv
uv pip install -e ".[dev,render]"
.venv/bin/python -m pytest
```

Hooks, coverage, and test rules live in
[CONTRIBUTING.md](https://github.com/andrewpmiller/vs2convert/blob/main/CONTRIBUTING.md).

`vs2convert` is an independent project and is not affiliated with
Imaginando, the maker of VS 2.

MIT. See `LICENSE`.
