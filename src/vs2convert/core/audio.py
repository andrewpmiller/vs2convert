"""VS-2 audio band grammar, as pure string emitters.

The grammar is one implementation shared by the skill template
(`docs/templates/audio.frag`), the Shadertoy audio path and the paired
`_audio.frag` emitter. Emit text, never a parsed GLSL tree: the output is
byte-stable, so a golden test can pin it.

The emitted GLSL is the template's `hzToX`/`band` text, line for line. The
FFT axis constants are the measured ones (2026-12-07, VS 2 2.4.0, 48 kHz,
Spectrum Speed 0.15 s); they are defaults with a re-calibration note, not a
claim about another build or sample rate.

Nothing here is wired into the generator yet (tickets 05 and 07).
"""

from dataclasses import dataclass

__all__ = ['BandSpec', 'render_band_helpers', 'render_band_levels',
           'render_knob_drive']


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


def render_band_helpers(spec: BandSpec) -> list:
    """Global-scope text: the Hz ranges, the axis constants, hzToX and band."""
    return [
        "// --- BAND GRAMMAR: ranges in Hz, not texture positions ---------------------",
        "// Retune a band by changing its Hz range; never move a hardcoded x.",
        "const vec2 BASS_HZ = vec2(%s, %s);" % (_f(spec.bass[0]), _f(spec.bass[1])),
        "const vec2 MID_HZ  = vec2(%s, %s);" % (_f(spec.mid[0]), _f(spec.mid[1])),
        "const vec2 HIGH_HZ = vec2(%s, %s);" % (_f(spec.high[0]), _f(spec.high[1])),
        "",
        "// Measured FFT layout (2026-12-07, VS 2 2.4.0, 48 kHz): x is a spectrum",
        "// position, not a frequency. The log law does not describe below 100 Hz.",
        "// Recalibrate these on a different build or sample rate, and keep",
        "// FFT_MIN_HZ above 0 (hzToX divides by it).",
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
        "",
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
