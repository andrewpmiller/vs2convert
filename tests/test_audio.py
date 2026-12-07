"""Tests for the audio band grammar emitters.

Every assertion is on emitted text, not intent. There is no GLSL compiler
reachable from this suite (moderngl is not installed and
validators.validator is structural), so the helper bodies are pinned to the
exact text the skill template ships and validated there.
"""
import unittest

from vs2convert.core.audio import (BandSpec, render_band_helpers,
                                   render_band_levels, render_knob_drive)

HZ_TO_X = (
    "float hzToX(float hz)\n"
    "{\n"
    "    float h = clamp(hz, FFT_MIN_HZ, FFT_MAX_HZ);\n"
    "    float lin = (h - FFT_MIN_HZ) / (FFT_MAX_HZ - FFT_MIN_HZ);\n"
    "    float lg = log(h / FFT_MIN_HZ) / log(FFT_MAX_HZ / FFT_MIN_HZ);\n"
    "    return mix(lin, lg, FFT_LOG);\n"
    "}"
)

BAND = (
    "// One band = 4 taps at the midpoints of four equal spans of x. Averaging tames\n"
    "// the spiky high bins without hiding the band's shape.\n"
    "float band(vec2 hz)\n"
    "{\n"
    "    float x0 = hzToX(hz.x);\n"
    "    float x1 = hzToX(hz.y);\n"
    "    float sum = 0.0;\n"
    "    for (int i = 0; i < 4; i++) {\n"
    "        sum += texture(fftTex, vec2(mix(x0, x1, (float(i) + 0.5) / 4.0), 0.0)).r;\n"
    "    }\n"
    "    return sum / 4.0;\n"
    "}"
)


def _helpers(spec=None):
    return "\n".join(render_band_helpers(spec or BandSpec()))


class BandHelpersTests(unittest.TestCase):

    def test_default_layout_constants_are_the_measured_values(self):
        text = _helpers()
        self.assertIn("const float FFT_MIN_HZ = 20.0;", text)
        self.assertIn("const float FFT_MAX_HZ = 24000.0;", text)
        self.assertNotIn("20000", text)

    def test_log_spacing_true_selects_the_log_axis(self):
        text = _helpers()
        self.assertIn("const float FFT_LOG    = 1.0;", text)
        self.assertIn(HZ_TO_X, text)

    def test_log_spacing_false_selects_the_linear_axis(self):
        text = _helpers(BandSpec(log_spacing=False))
        self.assertIn("const float FFT_LOG    = 0.0;", text)
        self.assertIn(HZ_TO_X, text)

    def test_band_ranges_are_emitted_in_hz(self):
        spec = BandSpec(bass=(30.0, 120.0), mid=(200.0, 1800.0),
                        high=(3500.0, 11000.0))
        text = _helpers(spec)
        self.assertIn("const vec2 BASS_HZ = vec2(30.0, 120.0);", text)
        self.assertIn("const vec2 MID_HZ  = vec2(200.0, 1800.0);", text)
        self.assertIn("const vec2 HIGH_HZ = vec2(3500.0, 11000.0);", text)

    def test_band_averages_four_taps(self):
        text = _helpers()
        self.assertIn(BAND, text)


class BandLevelTests(unittest.TestCase):

    def test_levels_read_once_then_apply_headroom(self):
        text = "\n".join(render_band_levels(BandSpec()))
        self.assertIn(
            "float reactGain = 4.0 * react;\n"
            "float bassLv = clamp(band(BASS_HZ) * reactGain, 0.0, 1.0);\n"
            "float midLv  = clamp(band(MID_HZ)  * reactGain, 0.0, 1.0);\n"
            "float highLv = clamp(band(HIGH_HZ) * reactGain, 0.0, 1.0);",
            text)
        # Headroom on every band, including the spiky highs.
        self.assertIn(
            "bassLv = 0.15 + 0.85 * bassLv;\n"
            "midLv  = 0.15 + 0.85 * midLv;\n"
            "highLv = 0.15 + 0.85 * highLv;",
            text)


class KnobDriveTests(unittest.TestCase):

    def test_zero_strengths_leave_the_uniform_untouched(self):
        self.assertEqual(render_knob_drive('glowEff', 'glow', 0.0, 1.0,
                                           0, 0, 0),
                         'glowEff = glow;')

    def test_clamp_uses_the_knobs_own_min_and_max(self):
        line = render_knob_drive('k', 'knob', 1.5, 4.0, 0.5, 0, 0)
        self.assertEqual(
            line, 'k = clamp(knob + 0.25 * 2.5 * 0.5 * bassLv, 1.5, 4.0);')
        self.assertNotIn('0.0, 1.0', line)

    def test_strength_one_moves_a_quarter_of_the_range(self):
        line = render_knob_drive('k', 'knob', 0.0, 4.0, 1, 0, 0)
        self.assertEqual(
            line, 'k = clamp(knob + 0.25 * 4.0 * 1.0 * bassLv, 0.0, 4.0);')

    def test_three_strengths_are_parenthesised(self):
        line = render_knob_drive('k', 'knob', 0.0, 1.0, 1, 0.5, 0.25)
        self.assertEqual(
            line,
            'k = clamp(knob + 0.25 * 1.0 * '
            '(1.0 * bassLv + 0.5 * midLv + 0.25 * highLv), 0.0, 1.0);')


if __name__ == '__main__':
    unittest.main()
