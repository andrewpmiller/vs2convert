# vs2convert

Turn a Shadertoy, ISF, or GLSLSandbox shader into a `.frag` file for VS 2.

```text
$ vs2convert polyhedral.fs
✅ polyhedral.fs  ->  polyhedral.frag
  ISF · 3 params · validated

  note: baked: Speed -> 1.0 (speed baked per rule 4)
```

*This is a real conversion that succeeded. The converted file sits beside the input. The first line lists the knobs.*

The converter works out what VS 2 can express. It rewrites the code to match. It names the parts it cannot express instead of converting them. It keeps the source knobs as VS 2 knobs. You load the converted shader in VS 2 and turn the same knobs.

## Install

For a persistent install, use one of these. You only need one:

```sh
pipx install vs2convert
```

or

```sh
uv tool install vs2convert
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

*The converter declines a shader that VS 2 cannot express. It prints the reason and the next step. It writes nothing.*

## Where the detail is

- [docs/install.md](docs/install.md) covers every install path. It includes the `render` extra that `--verify` needs.
- [docs/cli.md](docs/cli.md) lists every flag and exit code. It states what goes to stdout.
- [docs/what-converts.md](docs/what-converts.md) lists the formats, the seven-knob budget, and the declines with their reasons.
- [docs/conversion-rules.md](docs/conversion-rules.md) explains how the converter builds the manifest and the body. It covers pan and aspect, transparency, and the sound reader.
- [docs/troubleshooting.md](docs/troubleshooting.md) gives the cause for each symptom in the decline catalogue.
- [docs/shadertoy.md](docs/shadertoy.md) covers channel metadata, including how to declare a sound channel.

---

Report bugs and bad conversions at <https://github.com/andrewpmiller/vs2convert/issues>. Include the source, the exact command, and the full output.

`vs2convert` is an independent project and is not affiliated with Imaginando, the maker of VS 2.

MIT. See `LICENSE`.
