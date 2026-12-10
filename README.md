# vs2convert

Turn a Shadertoy, ISF, or GLSLSandbox shader into a `.frag` file for VS 2.

![Happy-path conversion](https://raw.githubusercontent.com/andrewpmiller/vs2convert/main/docs/assets/happy.gif)

*A real conversion succeeding — command typed, output written beside the input, knobs kept in the ✅ line.*

It works out what VS 2 can express, rewrites the code to match, and declines by name the parts it can't — with the source's knobs kept as VS 2 knobs, so you load the result in VS 2 and turn the same controls.

## Install

```sh
pipx install vs2convert
uv tool install vs2convert
```

The first is the persistent install. Run it once without installing instead:

```sh
uvx vs2convert my-shader.fs
```

## Convert a shader

```sh
vs2convert my-shader.fs
```

That writes `my-shader.frag` beside the input. Name it yourself when you want it somewhere else:

```sh
vs2convert my-shader.fs path/to/output.frag
```

## Shaders that read sound

If your Shadertoy shader reads a sound channel, declare that channel as audio in its pass metadata, then convert as usual:

```sh
vs2convert my-shader.fs --meta pass.json
```

It reads VS 2's real spectrum through `fftTex`, with a `react` knob that starts full. Its waveform row is a labelled stand-in built from the spectrum level, because VS 2 supplies no waveform — check that part by eye in VS 2.

Two cases stop with a decline: the source already spends all seven knobs, leaving no room for `react`; or the sound channel is read in a shape the converter does not handle. Either way the message names the problem, and the fix is a knob to spare or converting that one by hand. Neither decline can be forced past with `--force`.

## When it declines

![A conversion declining](https://raw.githubusercontent.com/andrewpmiller/vs2convert/main/docs/assets/decline.gif)

*A shader VS 2 cannot express declines by name, with the reason and what to do next, and nothing written.*

## Where the detail is

- [docs/install.md](docs/install.md) — every install path, including the `render` extra `--verify` needs.
- [docs/cli.md](docs/cli.md) — every flag, exit codes, and what goes to stdout.
- [docs/what-converts.md](docs/what-converts.md) — formats, the seven-knob budget, and what is refused and why.
- [docs/conversion-rules.md](docs/conversion-rules.md) — how the manifest and body are built, pan and aspect, transparency, and the sound reader.
- [docs/troubleshooting.md](docs/troubleshooting.md) — the decline catalogue, symptom to cause.
- [docs/shadertoy.md](docs/shadertoy.md) — channel metadata, including declaring a sound channel.

---

Bugs and bad conversions: <https://github.com/andrewpmiller/vs2convert/issues>. Include the source, the exact command, and the full output.

`vs2convert` is an independent project and is not affiliated with Imaginando, the maker of VS 2.

MIT. See `LICENSE`.
