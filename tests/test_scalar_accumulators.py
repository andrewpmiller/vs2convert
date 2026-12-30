"""Scalar accumulator buffer flattening (ticket 05).

The fixtures are real dot2dot/bareimage ISF sources (CC BY-NC-SA, same license
family as the other corpus material), except the negative fixture, a
hand-stripped copy of IM-GLowHeart.fs with one channel changed to a geometric
decay so the flattener must decline the whole conversion. See the fixtures
README for provenance.
"""
import os
import re
import unittest

from vs2convert.core.generator import convert, ConversionError
from vs2convert.core.textutil import code_only

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        'fixtures', 'scalar_accumulators')
FEEDBACK_MESSAGE = ('feedback buffer (ISF TARGET input/pass): VS-2 is '
                    'single-pass with no feedback; convert it by hand')


def _fixture(name):
    with open(os.path.join(FIXTURES, name), encoding='utf-8-sig') as fh:
        return fh.read()


class ScalarAccumulatorFlatteningTests(unittest.TestCase):
    """Given a source with tiny persistent float TARGET passes, the public
    conversion entry point either flattens every channel into one pass or
    declines with the existing feedback gate message."""

    def _convert(self, name):
        return convert(_fixture(name), 'ISF', name)

    def _assert_clean_body(self, report, label):
        frag = report['frag']
        code = code_only(frag)
        for var in ('FRAMEINDEX', 'TIMEDELTA', 'PASSINDEX'):
            self.assertNotRegex(
                code, r'\b%s\b' % var,
                '%s: host frame variable %s survived flattening'
                % (label, var))
        self.assertNotIn('IMG_NORM_PIXEL', code)
        self.assertNotIn('imageTex', code,
                         '%s: a scalar accumulator buffer read became an '
                         'imageTex read' % label)
        self.assertIn('// DEVIATIONS: scalar accumulator buffer flattening.',
                      frag)
        for phrase in ('smoothing dropped', 'speed baked',
                       'first-frame transient dropped'):
            self.assertIn(phrase, frag)

    def test_time_plus_parameter_fixture_flattens(self):
        report = self._convert('IM-GLowHeart.fs')
        frag = report['frag']
        self._assert_clean_body(report, 'IM-GLowHeart.fs')
        names = [p['name'] for p in report['params']]
        self.assertEqual(['intensity', 'radius'], names)
        # Native time scaled by the source speed default (0.5), baked per
        # rule 4; no custom speed or transition-smoothness knob.
        self.assertRegex(code_only(frag),
                         r'\(\s*time\s*\*\s*0\.5\s*\)')
        # Eased knob channels read the inputs directly, wrapped to their
        # declared range so the default knob position restores 1.3 / 0.015.
        self.assertIn('(0.1 + intensity * (3 - 0.1))', frag)
        self.assertIn('(0.001 + radius * (0.05 - 0.001))', frag)
        # Deviations state the dropped smoothing, baked speed, and the
        # dropped initial speed buildup (seed 10.0 versus default 0.5).
        self.assertIn('transitionSpeed default 2.0 (inverse ~0.5 s)', frag)
        self.assertIn('speed fixed at source default 0.5', frag)
        self.assertIn('seeded at 10.0', frag)

    def test_rotation_buffer_fixture_flattens(self):
        report = self._convert('IM-SWIRL-SmoothTransition.fs')
        frag = report['frag']
        self._assert_clean_body(report, 'IM-SWIRL-SmoothTransition.fs')
        names = [p['name'] for p in report['params']]
        self.assertEqual(['rotation_direction'], names)
        self.assertRegex(code_only(frag),
                         r'\(\s*time\s*\*\s*1\.0\s*\)')
        self.assertIn('(-1 + rotation_direction * (1 - -1))', frag)
        self.assertIn('transitionSpeed default 2.0 (inverse ~0.5 s)', frag)
        self.assertIn('speed fixed at source default 1.0', frag)

    def test_shadertoy_named_buffers_fixture_converts(self):
        report = self._convert('IM-SnowShade1.fs')
        frag = report['frag']
        self._assert_clean_body(report, 'IM-SnowShade1.fs')
        names = [p['name'] for p in report['params']]
        self.assertEqual(
            ['rotation_x', 'rotation_y', 'rotation_z', 'scale',
             'brightness', 'detail', 'complexity'], names)
        self.assertNotIn('rotation_speed', names)
        self.assertNotIn('transition_speed', names)
        self.assertIn('rotationSpeed fixed at source default 0.1', frag)
        self.assertRegex(code_only(frag), r'\btime\s*\*\s*effectiveRotationSpeed\b')
        self.assertNotIn('bufferA', code_only(frag))
        self.assertNotIn('bufferB', code_only(frag))

    def test_negative_fixture_declines_with_feedback_gate_message(self):
        # The negative fixture keeps a classifiable timeBuffer pass and strips
        # one paramBuffer channel to a geometric decay: no partial flattening.
        with self.assertRaises(ConversionError) as ctx:
            self._convert('negative-unclassifiable.fs')
        self.assertEqual(ctx.exception.gate, 'isf-feedback-buffer')
        self.assertEqual(str(ctx.exception), FEEDBACK_MESSAGE)

    def test_true_feedback_full_resolution_declines_unchanged(self):
        with self.assertRaises(ConversionError) as ctx:
            self._convert('IM-Flowers.fs')
        self.assertEqual(ctx.exception.gate, 'isf-feedback-buffer')
        self.assertEqual(str(ctx.exception), FEEDBACK_MESSAGE)

    def test_non_persistent_full_resolution_intermediate_declines(self):
        src = (
            '/*{"INPUTS": [{"NAME": "Zoom", "TYPE": "float",'
            ' "DEFAULT": 0.5, "MIN": 0.0, "MAX": 1.0}],'
            ' "PASSES": [{"TARGET": "scene"}, {"TARGET": "finalOutput"}]}*/\n'
            'void main() {\n'
            '    gl_FragColor = vec4(Zoom);\n'
            '}\n')
        with self.assertRaises(ConversionError) as ctx:
            convert(src, 'ISF', 'probe')
        self.assertEqual(ctx.exception.gate, 'isf-feedback-buffer')
        self.assertEqual(str(ctx.exception), FEEDBACK_MESSAGE)

    def test_tiny_accumulator_that_cannot_be_classified_declines(self):
        # A single unclassifiable channel declines even when every other
        # channel is classifiable; the gate message is the existing one.
        src = (
            '/*{"INPUTS": [{"NAME": "amount", "TYPE": "float",'
            ' "DEFAULT": 0.5, "MIN": 0.0, "MAX": 1.0}],'
            ' "PASSES": [{"TARGET": "acc", "PERSISTENT": true,'
            ' "FLOAT": true, "WIDTH": 1, "HEIGHT": 1},'
            ' {"TARGET": "finalOutput"}]}*/\n'
            'void main() {\n'
            '    if (PASSINDEX == 0) {\n'
            '        vec4 prev = IMG_NORM_PIXEL(acc, vec2(0.5, 0.5));\n'
            '        gl_FragColor = vec4(prev.r * 0.5 + 0.1, 0.0, 0.0, 1.0);\n'
            '    } else {\n'
            '        vec4 v = IMG_NORM_PIXEL(acc, vec2(0.5, 0.5));\n'
            '        gl_FragColor = vec4(v.r, v.g, v.b, 1.0);\n'
            '    }\n'
            '}\n')
        with self.assertRaises(ConversionError) as ctx:
            convert(src, 'ISF', 'probe')
        self.assertEqual(ctx.exception.gate, 'isf-feedback-buffer')
        self.assertEqual(str(ctx.exception), FEEDBACK_MESSAGE)


if __name__ == '__main__':
    unittest.main(verbosity=2)
