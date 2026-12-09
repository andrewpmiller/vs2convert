"""VS-2 audio grammar, as pure string emitters.

The grammar is one implementation shared by the skill template
(`docs/templates/audio.frag`) and the Shadertoy audio path. Emit text, never a
parsed GLSL tree: the output is byte-stable, so a golden test can pin it.

The emitted GLSL is the template's `hzToX` text, line for line. The FFT axis
constants are the measured ones (2026-12-07, VS 2 2.4.0, 48 kHz, Spectrum
Speed 0.15 s); they are defaults with a re-calibration note, not a claim about
another build or sample rate.

The Shadertoy audio path emits `render_hz_to_x` and `render_audio_tex`. A
conversion produces one file; the band/drive emitters and the `_audio.frag`
companion are gone (ticket 02), and audio reactivity for every other source
belongs to the Matrix.
"""

from dataclasses import dataclass

__all__ = ['BandSpec', 'render_hz_to_x', 'render_audio_tex']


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

    Used by the Shadertoy sound reader. The Hz band ranges `BandSpec` still
    carries are not emitted: only a sound-reading source needs an axis.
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


def render_audio_tex() -> list:
    """Global-scope Shadertoy sound reader, emitted next to render_hz_to_x.

    Transcribed from the reference project's shadertoy-converter
    (index.html:934-945), with iTime rewritten to the engine's `time`.

    DEVIATION: the reference multiplies the sampled level by `react * 0.5`
    (index.html:936), where its `react` uniform starts at 2 and tops out at 4
    (normalised default 0.5, index.html:816). This emits a plain `react`; the
    caller sets the knob. The sound-channel path defaults it to 1.0, the gain
    the reference produces at its own default, and silence at 0.

    The waveform row is an approximation: VS 2 has no waveform, so it is
    derived from the spectrum level, matching the reference.
    """
    return [
        "// stands in for the Shadertoy sound texture: the top row (y = 0.25) is the",
        "// spectrum from 0 to 22 kHz; the bottom row (y = 0.75) is the waveform.",
        "// VS 2 gives no waveform, so that row is an approximation.",
        "float stAudioLevel(float x)",
        "{",
        "    return clamp(texture(fftTex, vec2(hzToX(x * 22050.0), 0.0)).r * react, 0.0, 1.0);",
        "}",
        "vec4 stAudioTex(vec2 uv)",
        "{",
        "    float lvl = stAudioLevel(uv.x);",
        "    if (uv.y < 0.5) return vec4(lvl, lvl, lvl, 1.0);",
        "    float w = 0.5 + 0.5 * lvl * sin(uv.x * 300.0 + time * 12.0);",
        "    return vec4(w, w, w, 1.0);",
        "}",
    ]
