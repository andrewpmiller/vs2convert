"""VS-2 audio band grammar, as pure string emitters.

The grammar is one implementation shared by the skill template
(`docs/templates/audio.frag`), the Shadertoy audio path and the paired
`_audio.frag` emitter. Emit text, never a parsed GLSL tree: the output is
byte-stable, so a golden test can pin it.

The emitted GLSL is the template's `hzToX`/`band` text, line for line. The
FFT axis constants are the measured ones (2026-12-07, VS 2 2.4.0, 48 kHz,
Spectrum Speed 0.15 s); they are defaults with a re-calibration note, not a
claim about another build or sample rate.

The Shadertoy audio path (ticket 05) emits `render_hz_to_x` and
`render_audio_tex`; ticket 07's paired emitter uses `render_band_helpers`,
`render_band_levels` and `render_knob_drive` for the `_audio.frag` companion.
"""

from dataclasses import dataclass

__all__ = ['BandSpec', 'render_band_helpers', 'render_band_levels',
           'render_band_ranges', 'render_band_function',
           'render_hz_to_x', 'render_audio_tex', 'render_knob_drive']


@dataclass(frozen=True)
class BandSpec:
    """Frequency ranges in Hz plus the measured FFT layout constants.

    `log_spacing` picks between the log axis and the linear one by emitting
    FFT_LOG = 1.0 or 0.0; `hzToX` always averages both with `mix`.
    """
    bass: tuple = (40.0, 150.0)
    mid: tuple = (250.0, 2000.0)
    high: tuple = (4000.0, 12000.0)
    fft_min_hz: float = 20.0
    fft_max_hz: float = 24000.0
    log_spacing: bool = True


def _f(v) -> str:
    """GLSL float literal, fixed precision so the output is byte-stable."""
    s = f"{float(v):.6g}"
    if '.' not in s and 'e' not in s and 'E' not in s:
        s += '.0'
    return s


def render_hz_to_x(spec: BandSpec) -> list:
    """Global-scope text: the measured FFT constants and hzToX.

    Split out of render_band_helpers so the Shadertoy sound reader can use
    the same axis without emitting Hz band ranges it does not read.
    """
    return [
        "// Measured FFT layout (2026-12-07, VS 2 2.4.0, 48 kHz): x is a spectrum",
        "// position, not a frequency. The log law does not describe below 100 Hz.",
        "// FFT_MAX_HZ = %s; the axis top tracks the host rate, so set it to" % _f(spec.fft_max_hz),
        "// that rate's Nyquist (24000 at 48 kHz, 22050 at 44.1 kHz). Keep",
        "// FFT_MIN_HZ above 0 (hzToX divides by it) and recalibrate on another build.",
        "const float FFT_MIN_HZ = %s;" % _f(spec.fft_min_hz),
        "const float FFT_MAX_HZ = %s;" % _f(spec.fft_max_hz),
        "const float FFT_LOG    = %s;" % ('1.0' if spec.log_spacing else '0.0'),
        "",
        "float hzToX(float hz)",
        "{",
        "    float h = clamp(hz, FFT_MIN_HZ, FFT_MAX_HZ);",
        "    float lin = (h - FFT_MIN_HZ) / (FFT_MAX_HZ - FFT_MIN_HZ);",
        "    float lg = log(h / FFT_MIN_HZ) / log(FFT_MAX_HZ / FFT_MIN_HZ);",
        "    return mix(lin, lg, FFT_LOG);",
        "}",
    ]


def render_band_ranges(spec: BandSpec) -> list:
    """Global-scope text: the Hz range constants, before the axis and band()."""
    return [
        "// --- BAND GRAMMAR: ranges in Hz, not texture positions ---------------------",
        "// Retune a band by changing its Hz range; never move a hardcoded x.",
        "const vec2 BASS_HZ = vec2(%s, %s);" % (_f(spec.bass[0]), _f(spec.bass[1])),
        "const vec2 MID_HZ  = vec2(%s, %s);" % (_f(spec.mid[0]), _f(spec.mid[1])),
        "const vec2 HIGH_HZ = vec2(%s, %s);" % (_f(spec.high[0]), _f(spec.high[1])),
        "",
    ]


def render_band_function() -> list:
    """Global-scope text: band(), which needs hzToX() declared before it."""
    return [
        "// One band = 4 taps at the midpoints of four equal spans of x. Averaging tames",
        "// the spiky high bins without hiding the band's shape.",
        "float band(vec2 hz)",
        "{",
        "    float x0 = hzToX(hz.x);",
        "    float x1 = hzToX(hz.y);",
        "    float sum = 0.0;",
        "    for (int i = 0; i < 4; i++) {",
        "        sum += texture(fftTex, vec2(mix(x0, x1, (float(i) + 0.5) / 4.0), 0.0)).r;",
        "    }",
        "    return sum / 4.0;",
        "}",
    ]


def render_band_helpers(spec: BandSpec) -> list:
    """Global-scope text: the Hz ranges, the axis constants, hzToX and band."""
    return (render_band_ranges(spec) + render_hz_to_x(spec)
            + [""] + render_band_function())


def render_audio_tex(audio: bool = True) -> list:
    """Global-scope Shadertoy sound reader, emitted next to render_hz_to_x.

    Transcribed from the reference project's shadertoy-converter
    (index.html:934-945), with iTime rewritten to the engine's `time`.

    DEVIATION: the reference multiplies the sampled level by `react * 0.5`
    (index.html:936), where its `react` uniform starts at 2 and tops out at 4
    (normalised default 0.5, index.html:816). This emits a plain `react`; the
    caller sets the knob. The sound-channel path defaults it to 1.0, the gain
    the reference produces at its own default, and silence at 0. The paired
    companion (ticket 07) defaults it to 0.5, so its gain halves; ticket 02
    removes that path.

    The waveform row is an approximation: VS 2 has no waveform, so it is
    derived from the spectrum level, matching the reference.
    """
    level = (
        "    return clamp(texture(fftTex, vec2(hzToX(x * 22050.0), 0.0)).r * react, 0.0, 1.0);"
        if audio else
        "    return 0.3 * exp(-x * 3.0) * (0.6 + 0.4 * sin(x * 40.0 + time * 2.0)); // no audio in the plain version: a slow made-up spectrum"
    )
    return [
        "// stands in for the Shadertoy sound texture: the top row (y = 0.25) is the",
        "// spectrum from 0 to 22 kHz; the bottom row (y = 0.75) is the waveform.",
        "// VS 2 gives no waveform, so that row is an approximation.",
        "float stAudioLevel(float x)",
        "{",
        level,
        "}",
        "vec4 stAudioTex(vec2 uv)",
        "{",
        "    float lvl = stAudioLevel(uv.x);",
        "    if (uv.y < 0.5) return vec4(lvl, lvl, lvl, 1.0);",
        "    float w = 0.5 + 0.5 * lvl * sin(uv.x * 300.0 + time * 12.0);",
        "    return vec4(w, w, w, 1.0);",
        "}",
    ]


def render_band_levels(spec: BandSpec) -> list:
    """main()-scope text: three band levels, react gain, then headroom.

    Bands are read once and reused; the headroom (0.15 + 0.85 * v) leaves
    room because the real amplitude range is unmeasured.
    """
    return [
        "// Three band() calls = 12 fetches, computed once and reused below.",
        "// `react` is a 0..1 knob; the engine gain is 4 * react.",
        "float reactGain = 4.0 * react;",
        "float bassLv = clamp(band(BASS_HZ) * reactGain, 0.0, 1.0);",
        "float midLv  = clamp(band(MID_HZ)  * reactGain, 0.0, 1.0);",
        "float highLv = clamp(band(HIGH_HZ) * reactGain, 0.0, 1.0);",
        "",
        "// Headroom: the real amplitude range is unmeasured.",
        "bassLv = 0.15 + 0.85 * bassLv;",
        "midLv  = 0.15 + 0.85 * midLv;",
        "highLv = 0.15 + 0.85 * highLv;",
    ]


def render_knob_drive(name, uniform, minimum, maximum,
                      bass, mid, high) -> str:
    """One statement moving `uniform` by the band levels, clamped to its range.

    A strength of 1.0 moves the knob a quarter of its range, so the range
    factor is always 0.25 * (maximum - minimum) and the strengths scale only
    the band levels. All-zero strengths emit `name = uniform;` unchanged.
    """
    terms = []
    for strength, level in ((bass, 'bassLv'), (mid, 'midLv'),
                            (high, 'highLv')):
        if strength:
            terms.append('%s * %s' % (_f(strength), level))
    if not terms:
        return '%s = %s;' % (name, uniform)
    drive = terms[0] if len(terms) == 1 else '(%s)' % ' + '.join(terms)
    return ('%s = clamp(%s + 0.25 * %s * %s, %s, %s);'
            % (name, uniform, _f(float(maximum) - float(minimum)), drive,
               _f(minimum), _f(maximum)))
