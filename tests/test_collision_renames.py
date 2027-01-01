"""Collision renames for user functions (ticket 03).

A user function named like a VS 2 engine variable, a GLSL ES 3.00 built-in or
a legacy desktop-GLSL built-in is renamed at its definition and call sites
before the collision checks. Variable declarations keep the existing
engine-var-redeclaration decline. GLSL ES 3.00 built-in collisions are a VS 2
error; the legacy built-in class is a portability hazard, not a VS 2 error.
"""
import re
import unittest

from vs2convert.api import convert as api_convert
from vs2convert.core.generator import convert
from vs2convert.core.textutil import code_only


def _isf(body):
    return (
        '/*{"INPUTS": [{"NAME": "Zoom", "TYPE": "float", '
        '"DEFAULT": 0.5, "MIN": 0.0, "MAX": 1.0}]}*/\n'
        + body)


class FunctionCollisionRenameTests(unittest.TestCase):

    def test_color_function_converts_with_definition_and_calls_renamed(self):
        src = _isf(
            'float color(float x) { return x * 0.5; }\n'
            'void main() {\n'
            '    vec2 uv = gl_FragCoord.xy / RENDERSIZE.xy;\n'
            '    vec3 c = vec3(color(uv.x) * Zoom);\n'
            '    gl_FragColor = vec4(c, 1.0);\n'
            '}\n')
        result = api_convert(src, name='color_fn')
        self.assertTrue(result.ok, result.rejections)
        code = code_only(result.frag)
        self.assertNotRegex(code, r'\bcolor\s*\(')
        self.assertRegex(code, r'\bfloat\s+srcColor\s*\(')
        self.assertRegex(code, r'\bsrcColor\s*\(\s*uv\.x\s*\)')
        self.assertIn('color.rgb', result.frag)
        self.assertTrue(any("'color' -> 'srcColor'" in w
                            for w in result.warnings), result.warnings)

    def test_variable_redeclaration_still_declines(self):
        src = ('vec2 resolution;\n'
               'void main() { fragColor = vec4(resolution, 0.0, 1.0); }\n')
        result = api_convert(src)
        self.assertFalse(result.ok)
        self.assertIn('engine-var-redeclaration',
                      [r.gate for r in result.rejections])

    def test_legacy_builtin_functions_rename_all_calls(self):
        for name in ('noise1', 'noise2', 'noise3', 'noise4'):
            with self.subTest(name=name):
                src = _isf(
                    'float %s(float x) { return x * 0.5; }\n'
                    'void main() {\n'
                    '    vec2 uv = gl_FragCoord.xy / RENDERSIZE.xy;\n'
                    '    float v = %s(uv.x) * Zoom;\n'
                    '    gl_FragColor = vec4(vec3(v), 1.0);\n'
                    '}\n' % (name, name))
                report = convert(src, 'ISF', 'probe')
                code = code_only(report['frag'])
                new_name = 'src' + name[0].upper() + name[1:]
                self.assertNotRegex(code, r'\b%s\s*\(' % name)
                self.assertRegex(code, r'\bfloat\s+%s\s*\(' % new_name)
                self.assertRegex(code, r'\b%s\s*\(\s*uv\.x\s*\)'
                                 % new_name)
                rename_warnings = [w for w in report['warnings']
                                   if "renamed colliding function" in w]
                self.assertEqual(len(rename_warnings), 1)
                self.assertIn("'%s' -> '%s'" % (name, new_name),
                              rename_warnings[0])
                self.assertIn('legacy GLSL built-in', rename_warnings[0])
                self.assertIn('portability hazard', rename_warnings[0])

    def test_es3_builtin_round_function_renames_definition_and_calls(self):
        # Shape from IM-SpikedBall.fs: GLSL ES 1.00 shim `float round(float x)`
        # collides with GLSL ES 3.00's built-in round.
        src = _isf(
            'float round(float x) { return floor(x + 0.5); }\n'
            'float map(float y) {\n'
            '    return round(y) + round(y * 2.0);\n'
            '}\n'
            'void main() {\n'
            '    vec2 uv = gl_FragCoord.xy / RENDERSIZE.xy;\n'
            '    float v = map(uv.x) * Zoom;\n'
            '    gl_FragColor = vec4(vec3(v), 1.0);\n'
            '}\n')
        result = api_convert(src, name='round_fn')
        self.assertTrue(result.ok, result.rejections)
        code = code_only(result.frag)
        self.assertNotRegex(code, r'(?<![\w.])round\s*\(')
        self.assertRegex(code, r'\bfloat\s+srcRound\s*\(')
        self.assertRegex(code, r'\bsrcRound\s*\(\s*y\s*\)')
        self.assertRegex(code, r'\bsrcRound\s*\(\s*y\s*\*\s*2\.0\s*\)')
        rename_warnings = [w for w in result.warnings
                           if "renamed colliding function" in w]
        self.assertEqual(len(rename_warnings), 1)
        self.assertIn("'round' -> 'srcRound'", rename_warnings[0])
        self.assertIn('GLSL ES 3.0 built-in', rename_warnings[0])
        self.assertIn('VS 2 error', rename_warnings[0])

    def test_builtin_call_without_user_definition_stays(self):
        src = _isf(
            'void main() {\n'
            '    vec2 uv = gl_FragCoord.xy / RENDERSIZE.xy;\n'
            '    float v = round(uv.x) * Zoom;\n'
            '    gl_FragColor = vec4(vec3(v), 1.0);\n'
            '}\n')
        result = api_convert(src, name='round_builtin')
        self.assertTrue(result.ok, result.rejections)
        code = code_only(result.frag)
        self.assertRegex(code, r'(?<![\w.])round\s*\(')
        self.assertNotIn('srcRound', result.frag)
        self.assertFalse(any("renamed colliding function" in w
                             for w in result.warnings))

    def test_non_colliding_noise_prefixed_function_is_untouched(self):
        src = _isf(
            'float noise2d(vec2 p) { return p.x; }\n'
            'void main() {\n'
            '    vec2 uv = gl_FragCoord.xy / RENDERSIZE.xy;\n'
            '    float v = noise2d(uv) * Zoom;\n'
            '    gl_FragColor = vec4(vec3(v), 1.0);\n'
            '}\n')
        report = convert(src, 'ISF', 'probe')
        code = code_only(report['frag'])
        self.assertRegex(code, r'\bfloat\s+noise2d\s*\(')
        self.assertRegex(code, r'\bnoise2d\s*\(\s*uv\s*\)')
        self.assertNotIn('srcNoise2d', report['frag'])
        self.assertFalse(any("renamed colliding function" in w
                             for w in report['warnings']))

    def test_comment_and_local_variable_are_not_renamed_as_calls(self):
        src = _isf(
            '// color(uv) in a comment stays a comment\n'
            'float color(float x) { return x; }\n'
            'void main() {\n'
            '    vec2 uv = gl_FragCoord.xy / RENDERSIZE.xy;\n'
            '    float color = uv.x;\n'
            '    float v = color(Zoom) + color;\n'
            '    gl_FragColor = vec4(vec3(v), 1.0);\n'
            '}\n')
        report = convert(src, 'ISF', 'probe')
        self.assertIn('// color(uv) in a comment stays a comment',
                      report['frag'])
        code = code_only(report['frag'])
        # The future shadow rename also uses srcColor, so the function gets a
        # distinct name instead of colliding with the renamed local.
        self.assertNotRegex(code, r'\bcolor\s*\(')
        self.assertRegex(code, r'\bfloat\s+srcColor_amt\s*\(')
        self.assertIn('float srcColor = uv.x;', report['frag'])
        self.assertRegex(code, r'\bsrcColor_amt\s*\(\s*\(0 \+ zoom')
        self.assertRegex(code, r'\+\s*srcColor\b')


if __name__ == '__main__':
    unittest.main(verbosity=2)
