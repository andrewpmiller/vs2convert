"""Deterministic tests for vs2convert/validators/validator.py.

These exist because two agent-flagged "Critical" findings were adjudicated as
false positives by hand. Hand adjudication is not a safeguard - it is exactly
the kind of claim that failed review. Each adjudication is pinned here as an
executable assertion instead, so a change that reintroduces the reviewed-for
regression fails the suite rather than passing on my say-so.

Run: pytest tests/test_validator.py
"""
import os
import re
import unittest

import vs2convert
from vs2convert.core.detector import check_suitability
from vs2convert.validators.validator import (
    run_validation,
    _has_uniform_declarations,
    _has_engine_var_redecl,
    _has_custom_speed_params,
    _has_coordinate_setup,
    _has_converter_as_author,
)

PACKAGE_DIR = os.path.dirname(os.path.abspath(vs2convert.__file__))

MINIMAL_VALID = '\n'.join([
    '/*{"parameters": [{"name": "level", "default": 0.5}]}*/',
    '#ifdef GL_ES',
    'precision highp float;',
    '#endif',
    'void main() {',
    '    vec2 uv = gl_FragCoord.xy / resolution.xy;',
    '    float div = resolution.y / resolution.x;',
    '    vec3 c = vec3(level) * color.rgb;',
    '    float coloredPixels = dot(clamp(c, 0.0, 1.0), vec3(1.0));',
    '    fragColor = vec4(c, alpha * coloredPixels);',
    '}',
])


def _read(path):
    with open(path) as fh:
        return fh.read()


class UniformRuleAdjudicationTests(unittest.TestCase):
    """ADJUDICATION: any uniform/varying declaration is an ERROR.

    A review claimed this rule was a bug that "rejects valid code", on the
    grounds that PRD hard rule 5 only forbids redeclaring the 7 engine vars.
    That claim was false. VS-2 injects its own uniforms and varyings; ANY
    declaration in the body shadows engine state. Ground truth: 0
    uniform/varying declarations across every shipped shader (checked by the
    private oracle, which keeps the corpus).

    These tests exist so that "relax the rule to allow custom uniforms" cannot
    land silently. It would be a real regression, not a fix.
    """

    def test_custom_uniform_is_an_error_not_a_pass(self):
        """A CUSTOM uniform must still be rejected - the engine owns the
        uniform namespace. This is the exact behaviour the review wanted
        reversed; reversing it is the regression these tests guard."""
        self.assertTrue(_has_uniform_declarations('uniform float myParam;'))

    def test_indented_uniform_is_caught(self):
        # Pre-fix regex was anchored at column 0 and missed indented decls.
        self.assertTrue(_has_uniform_declarations('    uniform float x;'))

    def test_varying_is_caught(self):
        self.assertTrue(_has_uniform_declarations('varying vec2 vUv;'))

    def test_commented_uniform_is_not_a_declaration(self):
        self.assertFalse(_has_uniform_declarations('// uniform float x;'))
        self.assertFalse(_has_uniform_declarations('    // uniform float x;'))

    def test_clean_shader_has_no_uniform_declarations(self):
        self.assertFalse(_has_uniform_declarations(MINIMAL_VALID))


class EngineVarRedeclTests(unittest.TestCase):
    def test_engine_var_redecl_caught(self):
        self.assertTrue(_has_engine_var_redecl('vec2 resolution;'))
        self.assertTrue(_has_engine_var_redecl('float time;'))

    def test_indented_engine_var_is_not_global_scope(self):
        self.assertFalse(_has_engine_var_redecl('    vec2 resolution;'))


class SpeedKeywordParityTests(unittest.TestCase):
    """ADJUDICATION: the validator's keyword list must cover the generator's.

    A review found validator.py missing 'twist_speed'. The validator is
    defense-in-depth: it exists to catch what the conversion path missed, so
    a NARROWER list defeats the purpose. The live counterpart list is the
    generator's SPEED_KEYWORDS. Pinned so the two cannot silently drift.
    """

    def test_validator_catches_each_speed_keyword(self):
        for kw in ['speed', 'rate', 'frequency', 'freq', 'twist_speed']:
            probe = '/*{"parameters": [{"name": "x_%s", "default": 0.5}]}*/' % kw
            self.assertTrue(
                _has_custom_speed_params(probe),
                "validator misses speed keyword '%s'" % kw)

    def test_validator_keyword_list_is_a_superset_of_generator_list(self):
        """Structural pin, because the behavioural test above cannot catch
        keyword-list drift here.

        Deleting 'twist_speed' from the validator is a NO-OP: the substring
        'speed' already matches any name containing 'twist_speed'. That makes
        it an equivalent mutant - the behaviour is identical, so no
        behaviour-based test can fail. Pinned structurally instead so the
        lists cannot silently diverge.

        (Recorded because a review reported the missing 'twist_speed' as a
        High-severity defense-in-depth gap. It is defensive bookkeeping, not
        a behavioural defect.)
        """
        from vs2convert.core.generator import SPEED_KEYWORDS
        val_src = _read(os.path.join(PACKAGE_DIR, 'validators', 'validator.py'))

        def _list_from(src, varname):
            m = re.search(varname + r"\s*=\s*\[(.*?)\]", src, re.DOTALL)
            self.assertIsNotNone(m, "could not find %s" % varname)
            return set(re.findall(r"'([^']+)'", m.group(1)))

        val_kws = _list_from(val_src, 'speed_patterns')
        gen_kws = set(SPEED_KEYWORDS)
        self.assertTrue(
            gen_kws.issubset(val_kws),
            "validator keywords %s do not cover generator keywords %s"
            % (sorted(val_kws), sorted(gen_kws)))

    def test_speed_check_reads_params_not_raw_text(self):
        """The pre-fix version regexed the whole file, so the word 'speed' in
        a comment or variable name produced a false positive."""
        noisy = ('// this shader moves at high speed\n'
                 '/*{"parameters": [{"name": "level", "default": 0.5}]}*/\n')
        self.assertFalse(_has_custom_speed_params(noisy))


class SanityTests(unittest.TestCase):
    def test_minimal_valid_shader_passes(self):
        result = run_validation(MINIMAL_VALID, 'minimal')
        self.assertEqual(result['errors'], [],
                         'unexpected errors: %s' % result['errors'])

    def test_custom_uniform_surfaces_as_error(self):
        src = MINIMAL_VALID.replace('void main() {',
                                    'uniform float sneaky;\nvoid main() {')
        result = run_validation(src, 'probe')
        self.assertFalse(result['passed'])
        self.assertTrue(any('uniform' in e.lower() for e in result['errors']))

    def test_converter_as_author_is_an_error(self):
        for name in ('VS-2 Convert', 'VS-2 Converter', 'VS-2 Shader Expert',
                     'vs2convert', 'VS2-ShaderMaker'):
            with self.subTest(name=name):
                src = MINIMAL_VALID.replace(
                    '/*{"parameters":',
                    '/*{"author": "%s", "parameters":' % name)
                self.assertTrue(_has_converter_as_author(src))
                result = run_validation(src, 'probe')
                self.assertFalse(result['passed'])
                self.assertTrue(any('converter/tool name' in e
                                    for e in result['errors']), result)

    def test_real_or_empty_author_is_accepted(self):
        for author in ('Ada Lovelace', '', '@nimitz (Shadertoy)'):
            src = MINIMAL_VALID.replace(
                '/*{"parameters":',
                '/*{"author": "%s", "parameters":' % author)
            self.assertFalse(_has_converter_as_author(src))
            result = run_validation(src, 'probe')
            self.assertEqual([], result['errors'], result)


class SuitabilityGateTests(unittest.TestCase):
    """ADJUDICATION: the detector's suitability verdict must be ENFORCED.

    The detector computed `suitable` but the CLI ignored it and converted
    anyway. A shader redeclaring `resolution` was emitted as a .frag that
    shadows the engine's uniform. These tests pin the decline reasons.
    """

    def test_clean_shader_is_suitable(self):
        r = check_suitability(MINIMAL_VALID)
        self.assertTrue(r['suitable'], 'unexpected errors: %s' % r['errors'])

    def test_engine_var_redeclaration_declines(self):
        r = check_suitability('vec2 resolution;\nvoid main(){}')
        self.assertFalse(r['suitable'])
        self.assertTrue(any('resolution' in e for e in r['errors']))

    def test_image_tex_usage_is_not_declined(self):
        """ADJUDICATION: a shader sampling `imageTex` is ORDINARY.

        An earlier revision declined these as "image-input, not understood".
        That was wrong: VS-2 binds the layer's configured image to imageTex,
        ignores a configured image for shaders that do not sample it, and
        previews these shaders in the gallery against a default image. Do not
        re-add a blanket decline without a named failing shader.
        """
        r = check_suitability('void main(){ fragColor = texture(imageTex, texCoord); }')
        self.assertTrue(r['suitable'],
                        'imageTex wrongly declined: %s' % r['errors'])

    def test_single_ishadertoy_channel_is_not_declined(self):
        src = ('void mainImage(out vec4 f, in vec2 c){'
               ' f = vec4(texture(iChannel0, c / 10.0).rgb, 1.0); }')
        r = check_suitability(src)
        self.assertTrue(r['suitable'],
                        'single iChannel wrongly declined: %s' % r['errors'])

    def test_multiple_ishadertoy_channels_still_declines(self):
        """VS-2 exposes ONE imageTex, so several distinct channels cannot be
        preserved. That is a real, demonstrable limit, so it still declines."""
        src = ('void mainImage(out vec4 f, in vec2 c){'
               ' f = texture(iChannel0, c) * texture(iChannel1, c); }')
        r = check_suitability(src)
        self.assertFalse(r['suitable'], 'multi-channel image input not declined')
        self.assertTrue(any('iChannel' in e for e in r['errors']))

    def test_too_many_params_declines(self):
        params = ', '.join('{"name": "p%d", "default": 0.5}' % i
                           for i in range(9))
        r = check_suitability('/*{"parameters": [%s]}*/\nvoid main(){}' % params)
        self.assertFalse(r['suitable'])
        self.assertTrue(any('parameters' in e for e in r['errors']))

    def test_hlsl_mention_in_a_comment_does_not_decline(self):
        """A comment documenting the shader's origin must not be read as
        unconverted HLSL.

        The real instance is a shipped reference conversion carrying
        "// ... (original: lerp(blur1+blur3, ret, ret))", which is a valid
        shader that the gate must not decline.
        """
        src = ('/*{"parameters": [{"name": "level", "default": 0.5}]}*/\n'
               '// Blurred blend (original: lerp(a, b, c))\n'
               'void main() { fragColor = vec4(level); }')
        r = check_suitability(src)
        self.assertTrue(r['suitable'],
                        'comment mentioning lerp() caused a false decline: %s'
                        % r['errors'])

    def test_real_hlsl_call_still_declines(self):
        """The counterpart: an actual `lerp(` CALL in code must still be
        caught, or the fix above would have gutted the check."""
        src = 'void main() { fragColor = vec4(lerp(vec3(0.0), vec3(1.0), 0.5)); }'
        r = check_suitability(src)
        self.assertFalse(r['suitable'], 'real HLSL lerp() was not detected')

    def test_camelcase_source_params_do_not_error(self):
        """A camelCase SOURCE name is normal (iResolution etc.); the
        generator snake-cases the OUTPUT and the validator checks that.
        Regression: the old check appended its error AFTER `suitable` was
        computed, so it was invisible twice over."""
        r = check_suitability('uniform float badName;\nvoid main(){}')
        self.assertEqual(r['errors'], [],
                         'camelCase source param wrongly errored: %s' % r['errors'])
        self.assertTrue(r['suitable'])

    def test_suitable_is_consistent_with_errors(self):
        """suitable must be exactly `no errors`, or the CLI gate is a lie."""
        for src in [MINIMAL_VALID,
                    'vec2 resolution;\nvoid main(){}',
                    'void main(){ fragColor = texture(imageTex, texCoord); }',
                    'uniform float badName;\nvoid main(){}']:
            r = check_suitability(src)
            self.assertEqual(r['suitable'], len(r['errors']) == 0,
                             'suitable/errors disagree for: %r' % src[:40])


class CommentedTextureCallTests(unittest.TestCase):
    """A comment naming texture2D is documentation, not a bundled texture."""

    def test_converted_comment_only_texture2d_passes_validation(self):
        from vs2convert.core.generator import convert
        src = ('/*{"INPUTS": [{"NAME": "Zoom", "TYPE": "float",'
               ' "DEFAULT": 0.5, "MIN": 0.0, "MAX": 1.0}]}*/\n'
               '// original used texture2D(tex, uv) here\n'
               'void main() { gl_FragColor = vec4(Zoom); }\n')
        frag = convert(src, 'ISF', 'probe')['frag']
        self.assertEqual(run_validation(frag, 'probe')['errors'], [])


class CoordinateSetupTests(unittest.TestCase):
    """The coordinate-setup warning must accept every spelling that appears in
    the shipped corpus, and nothing that is not an aspect correction."""

    REAL = [
        'float div = resolution.y / resolution.x;',
        'float ar = resolution.x / resolution.y;',
        'uv.x *= resolution.x / resolution.y;',
        'vec2 res = resolution.xy / resolution.y;',
        'vec2 p = texCoord * 2.0 - 1.0; p *= resolution / resolution.y;',
    ]

    def test_real_spellings_are_recognised(self):
        for src in self.REAL:
            with self.subTest(src=src):
                self.assertTrue(_has_coordinate_setup(src))

    def test_self_division_is_not_an_aspect_correction(self):
        """`resolution.x / resolution.x` cancels out; the old width-agnostic
        pattern accepted it as a correction."""
        for src in ['uv.x *= resolution.x / resolution.x;',
                    'uv.y *= resolution.y / resolution.y;']:
            with self.subTest(src=src):
                self.assertFalse(_has_coordinate_setup(src))

    def test_converted_file_with_ratio_correction_is_recognised(self):
        """Real file through the converter: fails at v0.1.2, passes at 0.1.3."""
        from vs2convert.core.generator import convert
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            'fixtures', 'reference', 'aspect_ratio_xy.fs')
        with open(path, encoding='utf-8') as fh:
            frag = convert(fh.read(), 'ISF', 'probe')['frag']
        self.assertTrue(_has_coordinate_setup(frag))

    def test_uncorrected_body_is_not_recognised(self):
        self.assertFalse(_has_coordinate_setup(
            'vec2 p = texCoord * 2.0 - 1.0;\nfragColor = vec4(p, 0.0, 1.0);'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
