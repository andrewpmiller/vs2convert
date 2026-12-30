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

    def test_multipixel_buffer_maps_each_read_after_imported_passrefs(self):
        # A 4x1 state buffer stores one scalar per pixel; reads select the
        # pixel from the UV. IMPORTED PASSINDEX entries are pass references,
        # not bundled image files.
        src = (
            '/*{"INPUTS": [{"NAME": "speed", "TYPE": "float",'
            ' "DEFAULT": 2.0, "MIN": 0.0, "MAX": 4.0}],'
            ' "IMPORTED": {"state": {"PASSINDEX": 0}},'
            ' "PASSES": [{"TARGET": "state", "PERSISTENT": true,'
            ' "FLOAT": true, "WIDTH": 2, "HEIGHT": 1},'
            ' {"TARGET": "finalOutput"}]}*/\n'
            'void main() {\n'
            '    if (PASSINDEX == 0) {\n'
            '        float prev = IMG_THIS_PIXEL(state).r;\n'
            '        float next = prev + speed * TIMEDELTA;\n'
            '        if (gl_FragCoord.x < 1.0) {\n'
            '            gl_FragColor = vec4(next, 0.0, 0.0, 1.0);\n'
            '        } else {\n'
            '            gl_FragColor = vec4(next, 0.0, 0.0, 1.0);\n'
            '        }\n'
            '    } else {\n'
            '        float a = IMG_NORM_PIXEL(state, vec2(0.25, 0.5)).r;\n'
            '        float b = IMG_NORM_PIXEL(state, vec2(0.75, 0.5)).r;\n'
            '        gl_FragColor = vec4(fract(a), fract(b), 0.0, 1.0);\n'
            '    }\n'
            '}\n')
        report = convert(src, 'ISF', 'multi.fs')
        code = code_only(report['frag'])
        self.assertNotIn('IMG_NORM_PIXEL', code)
        self.assertNotIn('PASSINDEX', code)
        self.assertRegex(code, r'time\s*\*\s*2\.0')

    def test_vector_easing_local_fragcolor_and_vv_alias(self):
        src = (
            '/*{"INPUTS": ['
            '{"NAME": "rotationX", "TYPE": "float", "DEFAULT": 0.0,'
            ' "MIN": -1.0, "MAX": 1.0},'
            '{"NAME": "transitionSpeed", "TYPE": "float", "DEFAULT": 2.0,'
            ' "MIN": 0.1, "MAX": 10.0}],'
            ' "PASSES": [{"TARGET": "rotationBuffer", "PERSISTENT": true,'
            ' "FLOAT": true, "WIDTH": 1, "HEIGHT": 1},'
            ' {"TARGET": "finalOutput"}]}*/\n'
            'void main() {\n'
            '    vec4 fragColor = vec4(0.0);\n'
            '    float smoothingFactor = min(1.0, TIMEDELTA * transitionSpeed);\n'
            '    if (PASSINDEX == 0) {\n'
            '        vec4 prevRotData = IMG_NORM_PIXEL(rotationBuffer, vec2(0.5));\n'
            '        vec3 prevRot = prevRotData.rgb;\n'
            '        vec3 targetRot = vec3(rotationX, rotationX, rotationX);\n'
            '        vec3 newRot = (FRAMEINDEX == 0) ? targetRot\n'
            '            : prevRot + (targetRot - prevRot) * smoothingFactor;\n'
            '        fragColor = vec4(newRot, 1.0);\n'
            '    } else {\n'
            '        vec3 rot = IMG_NORM_PIXEL(rotationBuffer, vec2(0.5)).rgb;\n'
            '        vec2 uv = vv_FragNormCoord;\n'
            '        fragColor = vec4(vec3(rot.x + 0.1 * uv.x), 1.0);\n'
            '    }\n'
            '    gl_FragColor = fragColor;\n'
            '}\n')
        report = convert(src, 'ISF', 'vec.fs')
        code = code_only(report['frag'])
        self.assertNotIn('TIMEDELTA', code)
        self.assertNotIn('vv_FragNormCoord', code)
        self.assertIn('srcFragColor', report['frag'])
        self.assertNotIn('IMG_NORM_PIXEL', code)

    def test_mix_toward_constant_channel_flattens(self):
        src = (
            '/*{"INPUTS": ['
            '{"NAME": "amount", "TYPE": "float", "DEFAULT": 0.5,'
            ' "MIN": 0.0, "MAX": 1.0},'
            '{"NAME": "transitionSpeed", "TYPE": "float", "DEFAULT": 2.0,'
            ' "MIN": 0.1, "MAX": 10.0}],'
            ' "PASSES": [{"TARGET": "paramBuffer", "PERSISTENT": true,'
            ' "FLOAT": true, "WIDTH": 1, "HEIGHT": 1},'
            ' {"TARGET": "finalOutput"}]}*/\n'
            'void main() {\n'
            '    if (PASSINDEX == 0) {\n'
            '        vec4 prev = IMG_NORM_PIXEL(paramBuffer, vec2(0.5));\n'
            '        vec4 target = vec4(amount, 0.0, 0.0, 1.0);\n'
            '        gl_FragColor = mix(prev, target,'
            ' min(1.0, TIMEDELTA * transitionSpeed));\n'
            '    } else {\n'
            '        vec4 p = IMG_NORM_PIXEL(paramBuffer, vec2(0.5));\n'
            '        gl_FragColor = vec4(fract(p.r), p.g, p.b, 1.0);\n'
            '    }\n'
            '}\n')
        report = convert(src, 'ISF', 'const.fs')
        code = code_only(report['frag'])
        self.assertNotIn('IMG_NORM_PIXEL', code)
        self.assertNotIn('TIMEDELTA', code)
        self.assertIn('transitionSpeed default 2.0', report['frag'])

    def test_isf_audio_input_maps_to_fftex_without_react(self):
        src = (
            '/*{"INPUTS": ['
            '{"NAME": "audio", "TYPE": "audioFFT"},'
            '{"NAME": "audioSmoothness", "TYPE": "float", "DEFAULT": 1.0,'
            ' "MIN": 0.0, "MAX": 2.0}],'
            ' "PASSES": [{"TARGET": "audioBuffer", "PERSISTENT": true,'
            ' "FLOAT": true, "WIDTH": 1, "HEIGHT": 1},'
            ' {"TARGET": "finalOutput"}]}*/\n'
            'void main() {\n'
            '    if (PASSINDEX == 0) {\n'
            '        vec4 prev = IMG_NORM_PIXEL(audioBuffer, vec2(0.5));\n'
            '        float level = texture(audio, vec2(0.1, 0.5)).r;\n'
            '        float sm = (FRAMEINDEX == 0) ? 0.0\n'
            '            : mix(prev.r, level,'
            ' min(1.0, TIMEDELTA * audioSmoothness));\n'
            '        gl_FragColor = vec4(sm, 0.0, 0.0, 1.0);\n'
            '    } else {\n'
            '        float a = IMG_NORM_PIXEL(audioBuffer, vec2(0.5)).r;\n'
            '        gl_FragColor = vec4(vec3(fract(time * 0.1 + a)), 1.0);\n'
            '    }\n'
            '}\n')
        report = convert(src, 'ISF', 'audio.fs')
        self.assertNotIn('react', [p['name'] for p in report['params']])
        self.assertIn('fftTex', code_only(report['frag']))
        self.assertNotIn('texture(audio', report['frag'])
        self.assertTrue(any('ISF audio input' in w
                            for w in report['warnings']),
                        report['warnings'])

    def test_static_isf_body_declares_no_movement(self):
        static_src = (
            '/*{"INPUTS": [{"NAME": "Zoom", "TYPE": "float",'
            ' "DEFAULT": 0.5, "MIN": 0.0, "MAX": 1.0}]}*/\n'
            'void main() { gl_FragColor = vec4(vec3(Zoom), 1.0); }\n')
        moving_src = (
            '/*{"INPUTS": [{"NAME": "Zoom", "TYPE": "float",'
            ' "DEFAULT": 0.5, "MIN": 0.0, "MAX": 1.0}]}*/\n'
            'void main() { gl_FragColor = vec4(vec3(fract(TIME) * Zoom),'
            ' 1.0); }\n')
        static = convert(static_src, 'ISF', 'static.fs')
        moving = convert(moving_src, 'ISF', 'moving.fs')
        self.assertIs(static['manifest']['movement'], False)
        self.assertIs(moving['manifest']['movement'], True)

    def test_local_resolution_and_fragcoord_do_not_collide_with_engine(self):
        src = (
            '/*{"INPUTS": [{"NAME": "Zoom", "TYPE": "float",'
            ' "DEFAULT": 0.5, "MIN": 0.0, "MAX": 1.0}]}*/\n'
            'void main() {\n'
            '    vec2 resolution;\n'
            '    vec2 R, fragCoord, m, j;\n'
            '    resolution = RENDERSIZE;\n'
            '    fragCoord = gl_FragCoord.xy;\n'
            '    vec2 uv = fragCoord / resolution;\n'
            '    gl_FragColor = vec4(uv, Zoom, 1.0);\n'
            '}\n')
        report = convert(src, 'ISF', 'shadow.fs')
        code = code_only(report['frag'])
        self.assertIn('vec2 srcResolution;', code)
        self.assertRegex(code, r'vec2 R,\s*srcTexCoord,\s*m,\s*j;')
        self.assertNotRegex(code, r'resolution\s*=\s*srcResolution')
        self.assertRegex(code, r'srcResolution\s*=\s*resolution;')

    def test_long_input_without_values_bakes_its_numeric_default(self):
        src = (
            '/*{"INPUTS": [{"NAME": "steps", "TYPE": "long",'
            ' "DEFAULT": 25, "MIN": 5, "MAX": 50}]}*/\n'
            'void main() {\n'
            '    float n = 0.0;\n'
            '    for (int i = 0; i < int(steps); i++) { n += 0.1; }\n'
            '    gl_FragColor = vec4(vec3(fract(n)), 1.0);\n'
            '}\n')
        report = convert(src, 'ISF', 'long.fs')
        self.assertIn('int(25)', report['frag'])
        self.assertNotIn('int(0)', report['frag'])

    def test_struct_member_named_color_is_not_renamed(self):
        src = (
            '/*{"INPUTS": [{"NAME": "Zoom", "TYPE": "float",'
            ' "DEFAULT": 0.5, "MIN": 0.0, "MAX": 1.0}]}*/\n'
            'struct ColorHolder { vec3 color; };\n'
            'void main() {\n'
            '    ColorHolder h;\n'
            '    h.color = vec3(Zoom);\n'
            '    gl_FragColor = vec4(h.color, 1.0);\n'
            '}\n')
        report = convert(src, 'ISF', 'struct.fs')
        self.assertIn('vec3 color;', report['frag'])
        self.assertIn('h.color', report['frag'])
        self.assertNotIn('h.srcColor', report['frag'])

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
