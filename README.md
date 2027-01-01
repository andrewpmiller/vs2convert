# vs2convert

Turn a Shadertoy, ISF, or GLSLSandbox shader into a `.frag` file for VS 2.

![Happy-path conversion](https://raw.githubusercontent.com/andrewpmiller/vs2convert/main/docs/assets/happy.gif)

*This is a real conversion that succeeded. The converted file sits beside the input. The first line lists the knobs.*

![polyhedral playing in VS 2](https://raw.githubusercontent.com/andrewpmiller/vs2convert/main/docs/assets/VS2-UI-detail.png)

*Detail of `polyhedral` playing in VS 2, converted from its ISF source — after VS 2's own `speed` knob, the source's knobs arrive as `morph_strength`, `color_pulse`, `grid_tiling`.*

The converter works out what VS 2 can express. It rewrites the code to match. It names the parts it cannot express instead of converting them. It keeps the source knobs as VS 2 knobs. You load the converted shader in VS 2 and turn the same knobs.

Source credits and licenses are kept: a source's declared credit, license and URL (ISF `AUTHOR`/`CREDIT`/`LICENSE`/`URL`, or metadata `author`/`credit`/`license`/`url`) become the manifest's `author`/`url` and a provenance comment after the manifest. A source that declares no credit gets an empty `author` — the converter never claims authorship.

## Install

For a persistent install, use one of these. You only need one:

```sh
uv tool install vs2convert
```

or

```sh
pipx install vs2convert
```

Run it once without installing anything instead:

```sh
uvx vs2convert my-shader.fs
```

## Convert a shader

```sh
vs2convert my-shader.fs
```

That writes `my-shader.frag` beside the input. Give an output path when you want the file somewhere else:

```sh
vs2convert my-shader.fs path/to/output.frag
```

## When it declines

![A conversion declining](https://raw.githubusercontent.com/andrewpmiller/vs2convert/main/docs/assets/decline.gif)

*The converter declines a shader that VS 2 cannot express. It prints the reason and the next step. It writes nothing.*

## Where the detail is

- [docs/install.md](docs/install.md) covers every install path. It includes the `render` extra that `--verify` needs.
- [docs/cli.md](docs/cli.md) lists every flag and exit code. It states what goes to stdout.
- [docs/what-converts.md](docs/what-converts.md) lists the formats, the seven-knob budget, source credits and provenance, and the declines with their reasons.
- [docs/conversion-rules.md](docs/conversion-rules.md) explains how the converter builds the manifest, the provenance comment, and the body. It covers pan and aspect, transparency, and the sound reader.
- [docs/troubleshooting.md](docs/troubleshooting.md) gives the cause for each symptom in the decline catalogue.
- [docs/shadertoy.md](docs/shadertoy.md) covers channel metadata and the optional source-credit/license/url keys, including how to declare a sound channel.

---

Report bugs and bad conversions at <https://github.com/andrewpmiller/vs2convert/issues>. Include the source, the exact command, and the full output.

`vs2convert` is an independent project and is not affiliated with Imaginando, the maker of VS 2.

MIT. See `LICENSE`.
