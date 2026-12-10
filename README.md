# vs2convert

Turn a Shadertoy, ISF, or GLSLSandbox shader into a `.frag` file for VS 2.

```text
$ vs2convert polyhedral.fs
✅ polyhedral.fs  ->  polyhedral.frag
  ISF · 3 params · validated

  note: baked: Speed -> 1.0 (speed baked per rule 4)
```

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

```text
$ vs2convert two_ch.txt
❌ two_ch.txt - declined
  suitability/shadertoy-multi-channel: reads 2 distinct iChannels
  (iChannel01); VS-2 binds one imageTex and one fixed audio sampler
  (fftTex), so the channels would have to be collapsed. Convert by
  hand
    VS-2 binds one image. Strip the shader down to a single channel,
  or convert by hand.
  -> fix the source, or convert it by hand
  exit 3 . nothing written

Report this with the source: https://github.com/andrewpmiller/vs2convert/issues/new?title=Declined%3A+two_ch.txt+%28shadertoy-multi-channel%29&body=Command%3A+vs2convert+two_ch.txt%0A%0ARejections%3A%0A-+suitability%2Fshadertoy-multi-channel%3A+reads+2+distinct+iChannels+%28iChannel01%29%3B+VS-2+binds+one+imageTex+and+one+fixed+audio+sampler+%28fftTex%29%2C+so+the+channels+would+have+to+be+collapsed.+Convert+by+hand%0A%0ASource+%28truncated%29%3A%0Avoid+mainImage%28out+vec4+fragColor%2C+in+vec2+fragCoord%29+%7B%0A++++vec2+uv+%3D+fragCoord+%2F+iResolution.xy%3B%0A++++fragColor+%3D+texture%28iChannel0%2C+uv%29+%2B+texture%28iChannel1%2C+uv%29%3B%0A%7D%0A
```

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
