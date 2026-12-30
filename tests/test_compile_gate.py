"""Emit-time GLSL compile gate (ticket 02).

The gate compiles the emitted .frag before the conversion is returned. The
acceptance fixtures arbitrate the dialect: source-carried constructor-arity
errors must decline naming the error and line, while a user-defined `noise3`
function (desktop-GLSL-strict, VS 2-clean) must still convert.
"""
import os
import shutil
import unittest

from vs2convert.api import convert

HEAD = (
    '/*{\n'
    '  "INPUTS": [{"NAME": "Zoom", "TYPE": "float", "DEFAULT": 0.5,'
    ' "MIN": 0.0, "MAX": 1.0}]\n'
    '}*/\n'
)

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        'fixtures', 'reference')


def _source(expr):
    return HEAD + (
        'void main() {\n'
        '    vec2 p = vec2(0.5);\n'
        '    vec3 v = %s;\n'
        '    gl_FragColor = vec4(v * Zoom, 1.0);\n'
        '}\n' % expr)


class CompileGateTests(unittest.TestCase):

    def test_constructor_arity_failure_declines_with_error_and_line(self):
        good = convert(_source('vec3(p, 0.1)'), name='good.fs')
        self.assertTrue(good.ok, good.rejections)
        line_no = next(
            i for i, line in enumerate(good.frag.splitlines(), 1)
            if 'vec3(p, 0.1)' in line)

        bad = convert(_source('vec3(p, 0.1, 0.2)'), name='bad.fs')
        self.assertFalse(bad.ok)
        self.assertEqual(len(bad.rejections), 1)
        rejection = bad.rejections[0]
        self.assertEqual(rejection.stage, 'convert')
        self.assertEqual(rejection.gate, 'glsl-compile')
        self.assertIn('line %d:' % line_no, rejection.reason)
        self.assertIn('constructor', rejection.reason)
        self.assertIn('too many arguments', rejection.reason)

    def test_force_does_not_bypass_the_compile_gate(self):
        bad = convert(_source('vec3(p, 0.1, 0.2)'), name='bad.fs', force=True)
        self.assertFalse(bad.ok)
        self.assertEqual([r.gate for r in bad.rejections], ['glsl-compile'])

    def test_user_noise3_function_still_converts(self):
        src = HEAD + (
            'float noise3(vec3 p) { return p.x; }\n'
            'void main() {\n'
            '    vec2 uv = gl_FragCoord.xy / RENDERSIZE.xy;\n'
            '    gl_FragColor = vec4(vec3(noise3(vec3(uv, 0.5)) * Zoom), 1.0);\n'
            '}\n')
        result = convert(src, name='noise3.fs')
        self.assertTrue(result.ok, result.rejections)
        self.assertIn('return p.x;', result.frag)

    def test_known_good_reference_fixture_converts(self):
        path = os.path.join(FIXTURES, 'waves.fs')
        with open(path, encoding='utf-8-sig') as fh:
            src = fh.read()
        result = convert(src, name='waves.fs')
        self.assertTrue(result.ok, result.rejections)
        self.assertFalse(any('compile gate' in w for w in result.warnings))

    def test_compiler_warning_is_visible_when_glslang_is_missing(self):
        if shutil.which('glslangValidator') or shutil.which('glslang'):
            self.skipTest('glslang is installed; missing-compiler path only')
        result = convert(_source('vec3(p, 0.1)'), name='good.fs')
        self.assertTrue(result.ok, result.rejections)
        self.assertTrue(any('compile gate skipped' in w
                            for w in result.warnings))


if __name__ == '__main__':
    unittest.main(verbosity=2)
