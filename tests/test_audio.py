"""Tests for the surviving audio emitters: the measured hzToX axis.

Every assertion is on emitted text, not intent. The output is byte-stable by
design, so a golden test is the contract. The band/drive emitters and the
companion they served were removed with ticket 02.
"""
import unittest

from vs2convert.core.audio import BandSpec, render_hz_to_x

HZ_TO_X = (
    "float hzToX(float hz)\n"
    "{\n"
    "    float h = clamp(hz, FFT_MIN_HZ, FFT_MAX_HZ);\n"
    "    float lin = (h - FFT_MIN_HZ) / (FFT_MAX_HZ - FFT_MIN_HZ);\n"
    "    float lg = log(h / FFT_MIN_HZ) / log(FFT_MAX_HZ / FFT_MIN_HZ);\n"
    "    return mix(lin, lg, FFT_LOG);\n"
    "}"
)


def _axis(spec=None):
    return "\n".join(render_hz_to_x(spec or BandSpec()))


class AxisTests(unittest.TestCase):

    def test_default_constants_are_the_measured_values(self):
        text = _axis()
        self.assertIn("const float FFT_MIN_HZ = 20.0;", text)
        self.assertIn("const float FFT_MAX_HZ = 24000.0;", text)
        self.assertNotIn("20000", text)

    def test_log_spacing_true_selects_the_log_axis(self):
        text = _axis()
        self.assertIn("const float FFT_LOG    = 1.0;", text)
        self.assertIn(HZ_TO_X, text)

    def test_log_spacing_false_selects_the_linear_axis(self):
        text = _axis(BandSpec(log_spacing=False))
        self.assertIn("const float FFT_LOG    = 0.0;", text)
        self.assertIn(HZ_TO_X, text)

    def test_the_axis_top_follows_the_host_rate(self):
        text = _axis(BandSpec(fft_max_hz=22050.0))
        self.assertIn("const float FFT_MAX_HZ = 22050.0;", text)


if __name__ == '__main__':
    unittest.main()
