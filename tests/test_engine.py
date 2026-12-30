"""Deterministic tests for the conversion engine.

Run with the rest of the suite: python -m pytest tests/test_engine.py
"""
import json
import os
import re
import unittest

import vs2convert
from vs2convert.core.detector import detect_format
from vs2convert.core.generator import convert, ConversionError
from vs2convert.core.textutil import code_only

PACKAGE_DIR = os.path.dirname(os.path.abspath(vs2convert.__file__))


def _read_fixture(name):
    import os
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, name)) as f:
        return f.read()



SHADERTOY = """// test
/*
{ "parameters": [
    {"name": "detail", "default": 0.5},
    {"name": "speed", "default": 0.5} ] }
*/
void mainImage(out vec4 fragColor, in vec2 fragCoord)
{
    vec2 uv = fragCoord / iResolution.xy;
    float t = iTime * 0.5;
    vec3 color = vec3(sin(uv.x * 10.0 + t));
    fragColor = vec4(color, 1.0);
}
"""

ISF = """/*{
 "INPUTS": [
  {"NAME": "Zoom", "TYPE": "float", "DEFAULT": 3.0, "MIN": 1.0, "MAX": 6.0},
  {"NAME": "RotateSpeed", "TYPE": "float", "DEFAULT": 0.4, "MIN": 0.0, "MAX": 2.0},
  {"NAME": "Tint", "TYPE": "color", "DEFAULT": [0.3, 0.7, 0.9, 1.0]}
 ]
}*/

float helper(float zoom, float x)
{
    return zoom * x;
}

void main() {
    vec2 uv = gl_FragCoord.xy / RENDERSIZE.xy;
    float v = helper(Zoom, uv.x + TIME * RotateSpeed);
    vec3 c = vec3(v) * Tint.rgb;
    gl_FragColor = vec4(c, 1.0);
}
"""

ISF_FEEDBACK = """/*{
 "INPUTS": [{"NAME": "Zoom", "TYPE": "float", "DEFAULT": 1.0, "MIN": 0.0, "MAX": 2.0}],
 "PASSES": [{"TARGET": "bufferA", "PERSISTENT": true}, {}]
}*/
void main() {
    vec4 prev = IMG_NORM_PIXEL(bufferA, isf_FragNormCoord);
    gl_FragColor = prev;
}
"""

# A declared image INPUT: the shader says it requires an image. VS-2 satisfies
# this from the layer's configured image via imageTex, so it must convert.
ISF_IMAGE = """/*{
 "INPUTS": [{"NAME": "img", "TYPE": "image"},
            {"NAME": "Zoom", "TYPE": "float", "DEFAULT": 0.5,
             "MIN": 0.0, "MAX": 1.0}]
}*/
uniform sampler2D img;
void main() {
    vec2 uv = gl_FragCoord.xy / RENDERSIZE.xy;
    vec3 c = texture(img, uv * (0.5 + Zoom)).rgb;
    gl_FragColor = vec4(c, 1.0);
}
"""

# A BUNDLED texture: the source embeds pixel data (TEXTURE_0), so there is no
# image for VS-2 to bind and nothing to sample. Still a hard gate. Note this is
# NOT the same as IMG_NORM_PIXEL(img, ...) which names a declared input.
# GLSL texture2D/tex2D is not a VS-2 API (formal-spec.md:185). Not the same
# thing as an ISF image INPUT, which uses the IMG_* accessors.
ISF_BUNDLED_TEXTURE = """/*{
 "INPUTS": [{"NAME": "Zoom", "TYPE": "float", "DEFAULT": 0.5,
             "MIN": 0.0, "MAX": 1.0}]
}*/
uniform sampler2D tex;
void main() { gl_FragColor = texture2D(tex, gl_FragCoord.xy / 100.0); }
"""


class ConvertShadertoyTests(unittest.TestCase):
    def test_output_pattern_and_aliases(self):
        frag = convert(SHADERTOY, 'Shadertoy', 'probe')['frag']
        self.assertIn('coloredPixels', frag)
        self.assertIn('void main(void)', frag)
        self.assertNotIn('iResolution', frag)
        self.assertNotIn('iTime', frag)

    def test_speed_param_baked_not_in_manifest(self):
        result = convert(SHADERTOY, 'Shadertoy', 'probe')
        names = [p['name'] for p in result['params']]
        # `detail` is declared but the SHADERTOY body never reads it: the
        # converter drops the dead parameter and warns (conversion-guide.md
        # rule 9: "A dead parameter is a lie with a knob.").
        self.assertNotIn('detail', names)
        self.assertTrue(any("'detail'" in w and 'dropped' in w
                            for w in result['warnings']))
        self.assertNotIn('speed', names)
        self.assertTrue(any('speed' in b for b in result['baked']))

    def test_local_color_shadow_renamed(self):
        frag = convert(SHADERTOY, 'Shadertoy', 'probe')['frag']
        # the local `vec3 color` must not shadow the engine tint uniform
        self.assertIn('srcColor', frag)
        self.assertIn('color.rgb', frag)


class SnakeCaseCollisionTests(unittest.TestCase):
    """Two source names that snake-case onto one must not emit duplicates.

    Reproduced 2026-10-14: uniforms `fooBar` + `foo_bar` produced
    params ['foo_bar', 'foo_bar'] - rejected as duplicate manifest names
    by the external validator (validate_shader.py duplicate check).
    """

    SRC = ('uniform float fooBar;\n'
           'uniform float foo_bar;\n'
           'void mainImage(out vec4 fragColor, in vec2 fragCoord){\n'
           '    fragColor = vec4(fooBar * foo_bar, 1.0, 1.0, 1.0);\n'
           '}\n')

    def test_collision_gets_distinct_names(self):
        names = [p['name'] for p in
                 convert(self.SRC, 'Shadertoy', 'p')['params']]
        self.assertEqual(len(names), len(set(names)),
                         'duplicate manifest param names: %r' % names)
        self.assertIn('foo_bar', names)
        self.assertIn('foo_bar_amt', names)

    def test_both_uniforms_still_reach_the_body(self):
        # the dedupe must not let the second rename re-rename the first
        # uniform's references (foo_bar -> foo_bar_amt would leave the
        # foo_bar knob driving nothing). Split off the /* ... */ manifest
        # first: it names both params, so a whole-file regex would pass
        # even if the GLSL body lost the references.
        frag = convert(self.SRC, 'Shadertoy', 'p')['frag']
        body = frag.split('*/', 1)[1]
        self.assertRegex(body, r'\bfoo_bar\b')
        self.assertRegex(body, r'\bfoo_bar_amt\b')


class ConvertIsfTests(unittest.TestCase):
    def test_knob_range_remap(self):
        frag = convert(ISF, 'ISF', 'probe')['frag']
        # Zoom default 3.0 in [1,6] -> knob 0.4, body keeps absolute range
        self.assertIn('(1 + zoom * (6 - 1))', frag.replace('.0', ''))

    def test_unread_input_is_dropped_and_named_as_declared(self):
        """conversion-guide.md rule 9: a knob the body never reads is a dead
        slider. The ISF path drops it after the output rewrite and warns with
        the DECLARED name, not the snake-cased manifest name, so the user can
        match the warning to the input they wrote."""
        r = convert(
            '/*{"INPUTS": [{"NAME": "Alpha Amt", "TYPE": "float",'
            ' "DEFAULT": 0.5, "MIN": 0, "MAX": 1}]}*/'
            ' void main(){ gl_FragColor = vec4(0.0); }', 'ISF', 'probe')
        self.assertEqual([], r['params'])
        self.assertTrue(any("'Alpha Amt'" in w and 'dropped' in w
                            for w in r['warnings']), r['warnings'])

    def test_a_dot_member_does_not_count_as_a_reference(self):
        """A knob named `X` is not read by `gl_FragCoord.x`. Without the
        lookbehind guard the drop rule kept it and shipped a dead slider with
        no warning; the guard is the one the mouse-axis drop already uses."""
        r = convert(
            '/*{"INPUTS": [{"NAME": "X", "TYPE": "float",'
            ' "DEFAULT": 0.5, "MIN": 0, "MAX": 1}]}*/'
            ' void main(){ gl_FragColor = vec4(gl_FragCoord.x / 100.0); }',
            'ISF', 'probe')
        self.assertEqual([], r['params'])
        self.assertTrue(any("'X'" in w and 'dropped' in w
                            for w in r['warnings']), r['warnings'])

    def test_source_alpha_control_is_reported_when_the_rewrite_kills_it(self):
        """VS-2 procedural transparency is the coloredPixels convention, so a
        source alpha argument cannot survive the output rewrite. The input
        becomes a dead parameter: it must be dropped AND the user told,
        because the render loses the source's transparency control."""
        r = convert(
            '/*{"INPUTS": [{"NAME": "Transparency", "TYPE": "float",'
            ' "DEFAULT": 1.0, "MIN": 0, "MAX": 1}]}*/'
            ' void main(){ vec3 col = vec3(0.5);'
            ' gl_FragColor = vec4(col, Transparency); }', 'ISF', 'probe')
        self.assertEqual([], r['params'])
        self.assertTrue(any("'Transparency'" in w and 'dropped' in w
                            for w in r['warnings']), r['warnings'])

    def test_speed_input_baked(self):
        result = convert(ISF, 'ISF', 'probe')
        names = [p['name'] for p in result['params']]
        self.assertNotIn('rotate_speed', names)

    def test_param_declaration_not_wrapped(self):
        # helper(float zoom, ...) must stay a declaration, not an expression
        frag = convert(ISF, 'ISF', 'probe')['frag']
        self.assertNotRegex(frag, r'float\s*\(')

    def test_color_input_baked_to_literal(self):
        frag = convert(ISF, 'ISF', 'probe')['frag']
        self.assertIn('vec4(0.3, 0.7, 0.9, 1.0)', frag)

    def test_seven_param_budget_enforced(self):
        """Hard rule 2: at most 7 manifest parameters.

        Found by the mutation harness - `generator: drop the 7-parameter
        budget` survived, meaning nothing asserted this. VS-2 will not load
        a shader declaring more than 7, so silently emitting 8 is a hard
        failure at runtime, not a cosmetic overrun.
        """
        # Ten float inputs, no speed keywords, so none get baked for other
        # reasons and the budget is the only thing that can cap the count.
        inputs = ', '.join(
            '{"NAME": "Level%d", "TYPE": "float", "DEFAULT": 0.5, '
            '"MIN": 0.0, "MAX": 1.0}' % i for i in range(10))
        src = '/*{\n "INPUTS": [%s]\n}*/\nvoid main() {\n' % inputs
        src += '    vec2 uv = gl_FragCoord.xy / RENDERSIZE.xy;\n'
        src += '    float v = uv.x + %s;\n' % ' + '.join(
            'Level%d' % i for i in range(10))
        src += '    gl_FragColor = vec4(v, v, v, 1.0);\n}\n'

        result = convert(src, 'ISF', 'probe')
        names = [p['name'] for p in result['params']]
        self.assertLessEqual(
            len(names), 7,
            'emitted %d parameters, over the 7-param budget: %s'
            % (len(names), names))
        self.assertTrue(
            any('budget' in b for b in result['baked']),
            'over-budget inputs must be reported as baked, got: %s'
            % result['baked'])

    def test_magnitude_fidelity_round_trip(self):
        """The knob default in the emitted manifest, substituted into the
        emitted body formula, must reproduce the source's original DEFAULT.

        This is the single most important correctness property of a
        conversion tool: a knob sitting at its default position must render
        what the source shader rendered at its default. String-matching the
        formula (as test_knob_range_remap does) proves the text is present,
        not that the arithmetic round-trips.
        """
        frag = convert(ISF, 'ISF', 'probe')['frag']

        # Source INPUTS defaults, keyed by the knob name they map to.
        # (ISF fixture: Zoom DEFAULT 3.0 over MIN 1.0 / MAX 6.0.)
        source_default = {'zoom': 3.0}

        # 1. knob defaults from the emitted manifest
        manifest = json.loads(re.search(r'/\*(.*?)\*/', frag, re.DOTALL).group(1))
        knob_defaults = {p['name']: p['default']
                         for p in manifest.get('parameters', [])}

        # 2. body formulas: "(LO + name * (HI - LO))"
        pattern = re.compile(
            r'\(\s*([-\d.]+)\s*\+\s*(\w+)\s*\*\s*\(([-\d.]+)\s*-\s*([-\d.]+)\)\s*\)')

        checked = 0
        for lo_s, name, hi_s, lo2_s in pattern.findall(frag):
            if name not in knob_defaults or name not in source_default:
                continue
            lo, hi, lo2 = float(lo_s), float(hi_s), float(lo2_s)
            self.assertEqual(lo, lo2,
                             f"formula for '{name}' has mismatched lo bounds")
            # 3. substitute the knob default and evaluate the arithmetic
            knob = knob_defaults[name]
            restored = lo + knob * (hi - lo)
            checked += 1
            self.assertAlmostEqual(
                restored, source_default[name], places=6,
                msg=(f"magnitude drift on '{name}': knob {knob} in range "
                     f"[{lo}, {hi}] restored {restored}, expected "
                     f"{source_default[name]}"))

        self.assertGreater(checked, 0,
                           'no knob formula matched - test would be vacuous')


ISF_IMPORTED = """/*
{
"ISFVSN": "2.0",
"INPUTS": [ { "NAME": "inputImage", "TYPE": "image" } ],
"IMPORTED": { "blendImage": { "PATH": "Hexagon.tiff" } }
}
*/
void main()
{
vec4 srcPixel = IMG_NORM_PIXEL(inputImage, isf_FragNormCoord);
vec4 blendPixel = IMG_NORM_PIXEL(blendImage, isf_FragNormCoord);
gl_FragColor = (srcPixel + blendPixel) / 2.0;
}
"""

ISF_IMAGE_INPUT = """/*
{ "ISFVSN": "2.0",
  "INPUTS": [ { "NAME": "inputImage", "TYPE": "image" } ] }
*/
void main()
{
vec4 srcPixel = IMG_NORM_PIXEL(inputImage, isf_FragNormCoord);
gl_FragColor = vec4(srcPixel.rgb, 1.0);
}
"""


class IsfImageSpecTests(unittest.TestCase):
    """ISF image handling, per docs.isf.video/ref_json and the canonical
    Test-ImportedImage.fs example.

    An earlier gate invented a `TEXTURE_*` macro concept. ISF has no such
    thing: bundled images are declared under a top-level IMPORTED key with a
    PATH, and ALL image access - bundled or host-supplied - goes through the
    IMG_* accessor family. Researched 2026-09-25.
    """

    def test_imported_bundle_is_refused(self):
        """IMPORTED means image files ship with the .fs; VS-2 cannot hold them."""
        with self.assertRaises(ConversionError) as ctx:
            convert(ISF_IMPORTED, 'ISF', 'p')
        self.assertIn('IMPORTED', str(ctx.exception))

    def test_img_norm_pixel_never_survives_into_output(self):
        """The bug this caught: the canonical spec shader converted to output
        that still called IMG_NORM_PIXEL - an ISF host function, not GLSL.
        The result would not compile, and the converter reported success."""
        frag = convert(ISF_IMAGE_INPUT, 'ISF', 'p')['frag']
        self.assertNotIn('IMG_NORM_PIXEL', frag)
        self.assertNotIn('IMG_THIS_PIXEL', frag)
        self.assertIn('texture(imageTex', frag)

    def test_host_supplied_image_input_converts_with_a_warning(self):
        report = convert(ISF_IMAGE_INPUT, 'ISF', 'p')
        names = [p['name'] for p in report['params']]
        self.assertNotIn('inputImage', names,
                         'the image is implicit, not a manifest knob')
        self.assertTrue(any('image' in w and 'VS-2' in w
                            for w in report['warnings']),
                        'must warn that an image must be set in VS-2')


class ShadertoyChannelUncertaintyTests(unittest.TestCase):
    """A Shadertoy iChannel is a binding SLOT, not a known image.

    It may hold a texture, feedback buffer, cubemap, video, keyboard or audio
    data, and the pass configuration that decides lives on the Shadertoy page
    rather than in the .txt. So mapping it to VS-2's imageTex is a guess, and
    a wrong guess yields a shader that renders but is not the original.
    """

    SRC = ('void mainImage(out vec4 f, in vec2 c){'
           ' f = vec4(texture(iChannel0, c / 9.0).rgb, 1.0); }')

    def test_channel_conversion_is_marked_unverified(self):
        report = convert(self.SRC, 'Shadertoy', 'p')
        self.assertTrue(any(w.startswith('UNVERIFIED')
                            for w in report['warnings']),
                        'a guessed iChannel mapping must be disclosed')

    def test_channel_still_converts(self):
        """Refusing every channel shader would block the common legitimate
        case of a single user-supplied image."""
        frag = convert(self.SRC, 'Shadertoy', 'p')['frag']
        self.assertIn('imageTex', frag)
        # Code, not comments: the UNVERIFIED marker names iChannel0 on purpose.
        self.assertNotRegex(code_only(frag), r'\biChannel[0-3]\b')

    def test_shader_already_using_image_tex_is_not_flagged(self):
        report = convert('void main() { fragColor = texture(imageTex, texCoord); }',
                         'PlainGLSL', 'p')
        self.assertFalse(any(w.startswith('UNVERIFIED')
                             for w in report['warnings']))

    def test_channel_metadata_references_warn(self):
        src = ('void mainImage(out vec4 f, in vec2 c){'
               ' vec2 s = iChannelResolution.xy;'
               ' f = vec4(texture(iChannel0, c / s).rgb, 1.0); }')
        report = convert(src, 'Shadertoy', 'p')
        self.assertTrue(any('iChannelResolution' in w
                            for w in report['warnings']),
                        'channel metadata has no VS-2 equivalent and must warn')


class ShadertoyMetaTests(unittest.TestCase):
    """Optional pass metadata resolves the iChannel guessing problem.

    A Shadertoy .txt is the body only; what each channel is bound to lives in
    the web UI. With metadata the verdict is confirmed; without it the
    conversion is marked UNVERIFIED; a buffer/cubemap/keyboard channel is
    refused outright, while a channel declared `audio` converts against fftTex.
    """

    SRC = ('void mainImage(out vec4 f, in vec2 c){'
           ' f = vec4(texture(iChannel0, c / 9.0).rgb, 1.0); }')

    def test_absent_metadata_is_unverified(self):
        report = convert(self.SRC, 'Shadertoy', 'p')
        self.assertTrue(any(w.startswith('UNVERIFIED')
                            for w in report['warnings']))

    def test_texture_metadata_confirms(self):
        report = convert(self.SRC, 'Shadertoy', 'p', meta={
            'channels': {'iChannel0': {'sampler': 'texture',
                                       'source': 'user image'}}})
        self.assertFalse(any(w.startswith('UNVERIFIED')
                             for w in report['warnings']),
                         'metadata supplied but still flagged unverified')
        self.assertTrue(any('verified' in w for w in report['warnings']))

    def test_buffer_channel_is_refused(self):
        with self.assertRaises(ConversionError) as ctx:
            convert(self.SRC, 'Shadertoy', 'p', meta={
                'channels': {'iChannel0': {'sampler': 'buffer'}}})
        self.assertIn('buffer', str(ctx.exception))

    def test_cubemap_is_refused(self):
        with self.assertRaises(ConversionError):
            convert(self.SRC, 'Shadertoy', 'p', meta={
                'channels': {'iChannel0': {'sampler': 'cubemap'}}})

    def test_audio_is_converted(self):
        report = convert(self.SRC, 'Shadertoy', 'p', meta={
            'channels': {'iChannel0': {'sampler': 'audio'}}})
        self.assertIn('fftTex', report['frag'])
        self.assertIn('stAudioTex', report['frag'])
        self.assertNotIn('imageTex', report['frag'])
        # The reader is scaled by a normal knob, full by default (ticket 01).
        self.assertIn({'name': 'react', 'default': 1.0}, report['params'])

    def test_non_image_channels_keep_their_gate(self):
        for sampler in ('cubemap', 'buffer', 'keyboard'):
            with self.subTest(sampler=sampler):
                with self.assertRaises(ConversionError) as ctx:
                    convert(self.SRC, 'Shadertoy', 'p', meta={
                        'channels': {'iChannel0': {'sampler': sampler}}})
                self.assertEqual(ctx.exception.gate,
                                 'shadertoy-unrepresentable-channel')

    def test_audio_helpers_follow_a_source_precision_block(self):
        src = ('// leading comment\n'
               '#ifdef GL_ES\nprecision highp float;\n#endif\n'
               'void mainImage(out vec4 f, in vec2 c){'
               ' f = texture(iChannel0, c / 9.0); }')
        frag = convert(src, 'Shadertoy', 'p', meta={
            'channels': {'iChannel0': {'sampler': 'audio'}}})['frag']
        self.assertLess(frag.index('precision highp float'),
                        frag.index('float hzToX'),
                        'float declarations must follow the precision block')

    def test_hz_to_x_is_emitted_once(self):
        report = convert(self.SRC, 'Shadertoy', 'p', meta={
            'channels': {'iChannel0': {'sampler': 'audio'}}})
        self.assertEqual(report['frag'].count('float hzToX(float hz)'), 1)

    def test_audio_sample_forms_are_rewritten(self):
        cases = {
            'texture(iChannel0, uv)': 'stAudioTex(uv)',
            'texture(iChannel0, uv, -10.0)': 'stAudioTex(uv)',
            'textureLod(iChannel0, uv, 2.0)': 'stAudioTex(uv)',
            'texelFetch(iChannel0, p, 0)':
                'stAudioTex(vec2((float(p.x) + 0.5) / 512.0, '
                'p.y == 0 ? 0.25 : 0.75))',
        }
        for call, expected in cases.items():
            with self.subTest(call=call):
                src = ('void mainImage(out vec4 f, in vec2 c){'
                       ' vec2 uv = c / 9.0; ivec2 p = ivec2(1);'
                       ' f = %s; }' % call)
                report = convert(src, 'Shadertoy', 'p', meta={
                    'channels': {'iChannel0': {'sampler': 'audio'}}})
                self.assertIn(expected, report['frag'])
                self.assertNotIn('iChannel0', report['frag'])

    def test_unhandled_audio_sample_shape_is_refused(self):
        src = ('void mainImage(out vec4 f, in vec2 c){'
               ' f = mySample(iChannel0, c); }')
        with self.assertRaises(ConversionError) as ctx:
            convert(src, 'Shadertoy', 'p', meta={
                'channels': {'iChannel0': {'sampler': 'audio'}}})
        self.assertEqual(ctx.exception.gate,
                         'shadertoy-audio-sample-shape')

    def test_channel_without_sampler_stays_unverified(self):
        report = convert(self.SRC, 'Shadertoy', 'p', meta={
            'channels': {'iChannel0': {}}})
        self.assertTrue(any(w.startswith('UNVERIFIED')
                            for w in report['warnings']))

    def test_meta_resolution_helper(self):
        from vs2convert.core.shadertoy_meta import resolve_channels
        self.assertEqual(resolve_channels(None, ['0'])[0], 'unverified')
        self.assertEqual(resolve_channels(
            {'channels': {'iChannel0': {'sampler': 'texture'}}}, ['0'])[0],
            'confirmed')
        self.assertEqual(resolve_channels(
            {'channels': {'iChannel0': {'sampler': 'buffer'}}}, ['0'])[0],
            'unrepresentable')
        self.assertEqual(resolve_channels(
            {'channels': {'iChannel0': {'sampler': 'audio'}}}, ['0'])[0],
            'audio')


GLITCH = """float sat( float t ) { return clamp( t, 0.0, 1.0 ); }

void mainImage( out vec4 fragColor, in vec2 fragCoord )
{
\tvec2 uv = fragCoord.xy / iResolution.xy;
\t//note: /\\ t=[0;0.5;1], y=[0;1;0]   <-- a bare 'y' inside a COMMENT
\tfloat time = mod(iTime*100.0, 32.0)/110.0;
\tfloat GLITCH = 0.1 + iMouse.x / iResolution.x;
\tfloat r0 = sat(GLITCH);
\tvec4 sum = vec4(0.0);
\tfor( int i=0; i<20; ++i )
\t{
\t\tvec4 samplecol = texture( iChannel0, uv );
\t\tsum += samplecol;
\t}
\tfragColor.a = sum.a;
\tfragColor.rgb = sum.rgb;
}
"""


class RealShadertoyGlitchTests(unittest.TestCase):
    """Defects found by running a real Shadertoy glitch shader through it.

    Every case here is a genuine bug this class previously shipped, found by
    feeding it a real shader rather than a fixture designed to pass.
    """

    def test_local_named_time_does_not_self_shadow(self):
        """`float time = mod(iTime*100.0, 32.0)/110.0;` renames to
        `float time = mod(time*...)`, which initialises time from itself. The
        shader compiles and renders; it just stops animating. Structural
        validation cannot see this - only a motion check can."""
        frag = convert(GLITCH, 'Shadertoy', 'glitch')['frag']
        self.assertIn('float srcTime', frag)
        self.assertRegex(frag, r'srcTime\s*=\s*mod\(time\*',
                         'the initializer must still read the engine time')

    def test_imouse_becomes_manifest_params(self):
        """iMouse was replaced with a constant vec4(0.0), silently freezing
        every pointer-driven term. formal-spec.md:25 maps it to x/y params."""
        result = convert(GLITCH, 'Shadertoy', 'glitch')
        names = [p['name'] for p in result['params']]
        # Only the axis the body actually READS becomes a parameter. The body
        # mentions `y` twice in ways that must NOT create a knob: as member
        # access (`uv.y`) and inside a comment (`y=[0;1;0]`). Only iMouse.x
        # is a real read.
        self.assertIn('x', names)
        self.assertNotIn('y', names)
        self.assertEqual(len(names), 1, 'exactly one axis knob expected')
        self.assertNotIn('vec4(0.0))', result['frag'])
        # UNITS: Shadertoy's iMouse.xy is in PIXELS, a VS-2 knob is 0..1.
        # Emitting a bare `x` under a `/ iResolution.x` divisor would shrink
        # the term ~1000x. Emitting `x * resolution.x` preserves the source's
        # arithmetic exactly.
        self.assertRegex(result['frag'],
                         r'0\.1\s*\+\s*\(x\s*\*\s*resolution\.x\)\s*/'
                         r'\s*resolution\.x')

    def test_ishadertoy_mouse_is_expressed_in_pixels(self):
        """iMouse.xy is in PIXELS on Shadertoy; a VS-2 knob is 0..1.

        Two source forms, both of which must keep their arithmetic:
          0.1 + iMouse.x / iResolution.x   ->  0.1 + (x*resolution.x)/resolution.x
          iMouse.x / 100.0                 ->  (x*resolution.x)/100.0
        A bare `x` in the first form would give 0.5/1920 instead of 0.5.
        """
        divided = convert(
            'void mainImage(out vec4 f, in vec2 c){'
            ' float g = 0.1 + iMouse.x / iResolution.x;'
            ' f = vec4(g, g, g, 1.0); }', 'Shadertoy', 'p')['frag']
        self.assertIn('(x * resolution.x) / resolution.x', divided)
        self.assertNotRegex(divided, r'\+\s*x\s*/\s*resolution\.x')

        scaled = convert(
            'void mainImage(out vec4 f, in vec2 c){'
            ' float m = iMouse.x / 100.0;'
            ' f = vec4(m, m, m, 1.0); }', 'Shadertoy', 'p')['frag']
        self.assertIn('(x * resolution.x) / 100.0', scaled)

    def test_image_sample_v_is_not_flipped_for_vs2(self):
        """The image sample keeps the source V. No flip at the sample site.

        Supersedes the 2026-09-25 flip (test_image_sample_v_is_flipped_for_vs2):
        that claim rested on one VS-2 glitch run. The ticket-13 owner hold
        (2026-12-12) loaded plain.frag - a direct texture(iChannel0, uv)
        sample, this fixture's shape - in VS 2 and it displayed upside down
        WITH the flip. Direct sample now renames to imageTex with the uv
        expression untouched; procedural uv was never flipped either.
        """
        frag = convert(GLITCH, 'Shadertoy', 'glitch')['frag']
        self.assertNotIn('1.0 - (', frag, 'image sample V must not be flipped')
        self.assertRegex(frag, r'texture\(\s*imageTex\s*,\s*uv\s*\)')

    def test_procedural_uv_is_not_flipped(self):
        """Counterpart: a shader with no image sampling must be untouched, or
        this fix would invert every procedural shader."""
        frag = convert('void main(){ vec2 uv = texCoord;'
                       ' fragColor = vec4(uv, 0.5, 1.0); }',
                       'PlainGLSL', 'p')['frag']
        self.assertNotIn('1.0 -', frag)

    def test_vec4_float_splat_output_rewrites_to_vec3_splat(self):
        """vec4(amt) with a scalar argument must not become a swizzle on a
        float. Ticket 13 final-check defect: the rewrite emitted
        ((0 + amt * (1 - 0))).rgb, which fails to compile."""
        src = ('/*{"DESCRIPTION":"p","INPUTS":'
               '[{"NAME":"amt","TYPE":"float","DEFAULT":0.5}]}*/\n'
               'void main(){ gl_FragColor = vec4(amt); }\n')
        frag = convert(src, 'ISF', 'splat')['frag']
        self.assertIn('vec3((0 + amt * (1 - 0)))', frag)
        self.assertNotIn('(0 + amt * (1 - 0))).rgb', frag)

    def test_vec4_vec3_output_image_alpha_is_one(self):
        """vec4(vec3) on the image path: alpha is the constructor's implicit
        1.0, not (vec3).a, which does not compile."""
        src = ('void mainImage(out vec4 fragColor, in vec2 fragCoord){'
               ' vec2 uv = fragCoord / iResolution.xy;'
               ' vec3 c = texture(iChannel0, uv).rgb;'
               ' fragColor = vec4(c); }')
        frag = convert(src, 'Shadertoy', 'v3')['frag']
        self.assertIn('vec3 vs2Final = c;', frag)
        self.assertIn('1.0 * alpha', frag)

    def test_sample_survives_extra_bias_argument(self):
        """Shadertoy allows a third bias arg on texture(); it must be kept."""
        src = ('void mainImage(out vec4 f, in vec2 c){'
               ' f = texture(iChannel0, c / iResolution.xy, -10.0); }')
        frag = convert(src, 'Shadertoy', 'p')['frag']
        self.assertIn('-10.0', frag)
        self.assertNotIn('1.0 - (', frag, 'image sample V must not be flipped')

    def test_image_input_uses_image_alpha_not_colored_pixels(self):
        """An image-sampling shader must take alpha from the IMAGE.

        `coloredPixels` sets alpha from pixel BRIGHTNESS, which on an image
        shader makes it ~1.0 almost everywhere - the shader renders as a solid
        full-bleed rectangle and ignores the image's transparency. All three
        authoritative references use col.a, never coloredPixels
        (factory-references/VS2-image-input/: 162, :95, :85).
        """
        frag = convert(GLITCH, 'Shadertoy', 'glitch')['frag']
        self.assertIn('sum.a * alpha', frag)
        self.assertNotIn('coloredPixels', frag)

    def test_procedural_shader_keeps_colored_pixels(self):
        """The counterpart: a shader with no image sampling must be unchanged,
        or the fix would have gutted the procedural pattern."""
        src = ('void main(){ vec2 uv = gl_FragCoord.xy / resolution.xy;'
               ' fragColor = vec4(uv, 0.5, 1.0); }')
        frag = convert(src, 'PlainGLSL', 'p')['frag']
        self.assertIn('coloredPixels', frag)

    def test_vec2_first_output_rewrite_keeps_the_components(self):
        """vec4(vec2, a, b) has three arguments but four components. The old
        rewrite emitted vec3(v2, a, b), which does not compile."""
        src = ('void main(){ vec2 uv = gl_FragCoord.xy / resolution.xy;'
               ' fragColor = vec4(uv, 0.5, 1.0); }')
        frag = convert(src, 'PlainGLSL', 'p')['frag']
        self.assertIn('vec3(uv, 0.5)', frag)
        self.assertNotIn('vec3(uv, 0.5, 1.0)', frag)

    def test_mainimage_params_are_rewritten_by_name(self):
        """Shadertoy parameter names are arbitrary. Stripping the signature
        without rewriting the body left `f`/`c` referring to identifiers that
        no longer existed."""
        src = ('void mainImage(out vec4 f, in vec2 c){'
               ' vec2 uv = c / iResolution.xy;'
               ' vec4 s = texture(iChannel0, uv);'
               ' f = vec4(s.rgb, s.a); }')
        frag = convert(src, 'Shadertoy', 'p')['frag']
        # The in-parameter is a vec2 UV, so it becomes texCoord - which is
        # already 0..1, the same value Shadertoy builds with
        # `fragCoord / iResolution.xy`. Mapping it to gl_FragCoord instead is
        # what made a raymarched shader render black in VS-2
        # (author-verified 2026-09-25).
        self.assertIn('texCoord', frag)
        self.assertNotIn('gl_FragCoord', frag)
        self.assertIn('fragColor', frag)
        self.assertNotRegex(frag, r'\b[fc]\s*/')
        # the redundant divide is cancelled, not doubled
        self.assertNotIn('texCoord / resolution.xy', frag)

    def test_mainimage_is_inlined_into_main(self):
        """The wrapper form `mainImage(fragColor, gl_FragCoord.xy)` assigns
        fragColor only inside mainImage, so the external validator reports
        'no assignment to fragColor' (validate_shader.py:156) on a correct
        conversion. Every golden VS-2 shader assigns in main() directly."""
        frag = convert(GLITCH, 'Shadertoy', 'glitch')['frag']
        self.assertIn('void main(void)', frag)
        self.assertNotIn('mainImage(', frag)
        self.assertRegex(frag, r'\bfragColor\s*=\s*vec4\(')

    def test_split_fragcolor_writes_are_coalesced(self):
        """`fragColor.a = X; fragColor.rgb = Y;` is equivalent GLSL but the
        external validator requires a single `fragColor =`."""
        frag = convert(GLITCH, 'Shadertoy', 'glitch')['frag']
        self.assertNotRegex(frag, r'fragColor\s*\.\s*\w+\s*=')

    def test_image_tex_rename_survives_the_shadow_pass(self):
        """The iChannel rename produces imageTex; a broadened shadow rename
        then turned it into srcImageTex and the shader stopped compiling."""
        frag = convert(GLITCH, 'Shadertoy', 'glitch')['frag']
        self.assertIn('imageTex', frag)
        self.assertNotIn('srcImageTex', frag)

    def test_engine_vars_are_not_renamed_without_a_shadow(self):
        frag = convert('void main(){ fragColor = vec4(time, time,'
                       ' time, 1.0); }',
                       'PlainGLSL', 'p')['frag']
        self.assertNotIn('srcTime', frag)


class ShadowRenameScopeTests(unittest.TestCase):
    """A shadowing declaration only shadows INSIDE its own block.

    Reproduced with shaders-to-convert/Jazz_Universe.fs (2026-11-11). The ISF
    declares `float time = TIME;` inside main(), and volumetricFog() reads the
    engine clock through the TIME macro. The rename ran file-wide, so
    volumetricFog received `srcTime`, which is not declared there, and the
    emitted GLSL did not compile:

        ERROR: 0:101: Use of undeclared identifier 'srcTime'
        ERROR: 0:105: Use of undeclared identifier 'edge'

    (the second error shares the cause: the `edge` declaration above it was
    rejected, so the later read of `edge` had nothing to bind to).
    """

    SRC = ('/*{"INPUTS": [{"NAME": "Zoom", "TYPE": "float",'
           ' "DEFAULT": 0.5, "MIN": 0.0, "MAX": 1.0}]}*/\n'
           'float helper(float x) { return x + TIME; }\n'
           'void main() {\n'
           '    float time = TIME;\n'
           '    fragColor = vec4(vec3(helper(time) * time * Zoom), 1.0);\n'
           '}\n')

    def test_engine_time_survives_outside_the_declaring_block(self):
        frag = convert(self.SRC, 'ISF', 'scope')['frag']
        # helper() never declares `time`, so its TIME reference must stay the
        # engine uniform rather than become an undeclared `srcTime`.
        self.assertRegex(frag, r'return x \+ time;',
                         'the engine clock inside helper() was renamed')

    def test_local_is_renamed_and_passed_to_the_helper(self):
        frag = convert(self.SRC, 'ISF', 'scope')['frag']
        self.assertIn('float srcTime = time;', frag)
        self.assertIn('helper(srcTime)', frag)


class GLSLSandboxTests(unittest.TestCase):
    """GLSLSandbox: uniform time/resolution declarations, no JSON manifest.

    Advertised in --help as supported but had zero test coverage until
    2026-09-25 (PRD limitation 14.2). The single manual run that "verified"
    it was exactly the kind of unverified claim this suite exists to prevent.
    """

    def test_detected_as_glslsandbox(self):
        src = _read_fixture('test_glslsandbox.shadertoy')
        self.assertEqual(detect_format(src)['format'], 'GLSLSandbox')

    def test_resolution_only_variant_is_detected(self):
        src = _read_fixture('test_glslsandbox_resolution.fragshadertoy')
        self.assertEqual(detect_format(src)['format'], 'GLSLSandbox')

    def test_converts_and_strips_uniforms(self):
        frag = convert(_read_fixture('test_glslsandbox.shadertoy'),
                       'GLSLSandbox', 'gs')['frag']
        # the `uniform` declarations must be gone: VS-2 injects them
        self.assertNotIn('uniform float time', frag)
        self.assertNotIn('uniform vec2 resolution', frag)
        # ...and the engine names must be used instead
        self.assertIn('resolution.xy', frag)
        # gl_FragColor must be rewritten to the VS-2 name, not left behind
        self.assertNotIn('gl_FragColor', frag)
        self.assertRegex(frag, r'fragColor\s*=')

    def test_output_uses_the_procedural_pattern(self):
        frag = convert(_read_fixture('test_glslsandbox.shadertoy'),
                       'GLSLSandbox', 'gs')['frag']
        self.assertIn('coloredPixels', frag)
        self.assertRegex(frag, r'fragColor\s*=\s*vec4\(')


class DetectorPrecedenceTests(unittest.TestCase):
    """A real ISF INPUTS block must not be overridden by a mainImage().

    Found in the 2026-09-25 audit: a file carrying BOTH had its ISF manifest
    silently discarded, its knobs dropped, and undeclared names left in the
    body - producing GLSL that would not compile. ISF is self-describing, so
    the manifest outranks a coincidental mainImage.
    """

    ISF_WITH_MAINIMAGE = """/*{
  "INPUTS": [ {"NAME": "Zoom", "TYPE": "float", "DEFAULT": 3.0,
               "MIN": 1.0, "MAX": 6.0} ]
}*/
void mainImage(out vec4 fragColor, in vec2 fragCoord) {
    vec2 uv = fragCoord / iResolution.xy;
    fragColor = vec4(uv * Zoom, 1.0);
}
"""

    def test_isf_manifest_wins_over_mainimage(self):
        self.assertEqual(detect_format(self.ISF_WITH_MAINIMAGE)['format'],
                         'ISF')

    def test_isf_params_are_not_lost(self):
        src = '''/*{
  "INPUTS": [ {"NAME": "Zoom", "TYPE": "float", "DEFAULT": 3.0,
               "MIN": 1.0, "MAX": 6.0} ]
}*/
void main() {
    vec2 uv = gl_FragCoord.xy / RENDERSIZE.xy;
    fragColor = vec4(uv * Zoom, 0.0, 1.0);
}
'''
        result = convert(src, 'ISF', 'both')
        names = [p['name'] for p in result['params']]
        self.assertIn('zoom', names, 'the ISF knob was discarded')
        self.assertIn('fragColor', result['frag'])

    def test_isf_with_only_mainimage_is_declined(self):
        """ISF requires void main(). A Shadertoy-style mainImage without the
        wrapper used to be written as a file with no entry point and reported
        validated."""
        with self.assertRaises(ConversionError) as ctx:
            convert(self.ISF_WITH_MAINIMAGE, 'ISF', 'both')
        self.assertEqual(ctx.exception.gate, 'missing-entry-point')

    def test_commented_mainimage_only_is_declined(self):
        """Ticket 14: a mainImage() that exists only inside a comment must
        not satisfy entry-point detection. The run used to write a
        'validated' file with no real entry point."""
        src = ('// void mainImage(out vec4 fragColor, in vec2 fragCoord)'
               '{ fragColor = vec4(1.0); }\n'
               'void helper(out vec4 fragColor, in vec2 fragCoord)'
               '{ fragColor = vec4(1.0); }\n')
        with self.assertRaises(ConversionError) as ctx:
            convert(src, 'Shadertoy', 'commented')
        self.assertEqual(ctx.exception.gate, 'missing-entry-point')

    def test_commented_signature_before_real_mainimage(self):
        """A commented-out signature ahead of the real mainImage must not be
        the one inlined: the real signature is renamed to main()."""
        src = ('// void mainImage(out vec4 fragColor, in vec2 fragCoord)'
               ' { fragColor = vec4(0.0); }\n'
               'void mainImage(out vec4 fragColor, in vec2 fragCoord)'
               ' { fragColor = vec4(1.0); }\n')
        frag = convert(src, 'Shadertoy', 'commented-before-real')['frag']
        self.assertRegex(frag, r'(?m)^void main\(void\)')
        self.assertNotIn('// void main(void){ {', frag)

    def test_glslsandbox_commented_main_only_is_declined(self):
        src = ('// void main(){ gl_FragColor = vec4(1.0); }\n'
               'uniform float zoom;\nvoid helper(){}\n')
        with self.assertRaises(ConversionError) as ctx:
            convert(src, 'GLSLSandbox', 'commented')
        self.assertEqual(ctx.exception.gate, 'missing-entry-point')

    def test_isf_commented_main_only_is_declined(self):
        src = ('/*{"DESCRIPTION":"p","INPUTS":'
               '[{"NAME":"amt","TYPE":"float","DEFAULT":0.5}]}*/\n'
               '// void main(){ gl_FragColor = vec4(amt); }\n'
               'void helper(){}\n')
        with self.assertRaises(ConversionError) as ctx:
            convert(src, 'ISF', 'commented')
        self.assertEqual(ctx.exception.gate, 'missing-entry-point')

    def test_shadertoy_with_vs2_params_block_is_still_shadertoy(self):
        """Lowercase "parameters" is a VS-2-style manifest a Shadertoy .txt
        may carry. It must not make the file look like ISF."""
        src = ('/*{"parameters": [{"name": "detail", "default": 0.5}]}*/\n'
               'void mainImage(out vec4 f, in vec2 c){'
               ' f = vec4(0.5, 0.2, 0.1, 1.0); }')
        self.assertEqual(detect_format(src)['format'], 'Shadertoy')

    def test_itime_with_parameters_block_is_plain_glsl(self):
        """The iTime branch specifically, with no mainImage to fall back on.

        Without this case the whole VS2_PARAMETERS_RE guard was untested: a
        mutation removing it survived, because every other fixture still
        matched via mainImage and so detected correctly either way.

        The guard routes this to PlainGLSL, NOT Shadertoy, and that is
        correct: a VS-2-style `parameters` manifest must go through the path
        that reads it, or the knob is silently dropped. Verified - the knob
        survives as a param, whereas the Shadertoy path would lose it.
        """
        src = ('/*{"parameters": [{"name": "detail", "default": 0.5}]}*/\n'
               'void main(){ fragColor = vec4(vec3(iTime * 0.1 * detail), 1.0); }')
        self.assertEqual(detect_format(src)['format'], 'PlainGLSL')
        result = convert(src, 'PlainGLSL', 'p')
        self.assertIn('detail', [p['name'] for p in result['params']],
                      'the manifest knob was lost on the way through')

    def test_itime_with_isf_inputs_block_is_isf(self):
        """And the mirror case: ISF INPUTS still outranks an iTime body."""
        src = ('/*{"INPUTS": [{"NAME": "Zoom", "TYPE": "float",'
               ' "DEFAULT": 1.0}]}*/\n'
               'void main(){ fragColor = vec4(iTime * Zoom); }')
        self.assertEqual(detect_format(src)['format'], 'ISF')

    def test_plain_shadertoy_still_detected(self):
        src = ('void mainImage(out vec4 f, in vec2 c){'
               ' f = vec4(0.5, 0.2, 0.1, 1.0); }')
        self.assertEqual(detect_format(src)['format'], 'Shadertoy')


MULTI_IMAGE_ISF = """/*{
  "INPUTS": [
    {"NAME": "src0", "TYPE": "image", "SOURCE": "a"},
    {"NAME": "src1", "TYPE": "image", "SOURCE": "b"}
  ]
}*/
uniform sampler2D src0;
uniform sampler2D src1;
void main() {
    fragColor = texture(src0, gl_FragCoord.xy / 100.0)
              + texture(src1, gl_FragCoord.xy / 100.0);
}
"""

SINGLE_IMAGE_ISF = """/*{
  "INPUTS": [ {"NAME": "src0", "TYPE": "image", "SOURCE": "a"} ]
}*/
uniform sampler2D src0;
void main() {
    fragColor = texture(src0, gl_FragCoord.xy / 100.0);
}
"""


class IsfImageInputTests(unittest.TestCase):
    """Multiple distinct ISF image inputs cannot be represented.

    Found 2026-09-25 running a real multi-image ISF source, which
    declares six image inputs (src0..src5) and passes each to a different
    call. The converter collapsed them all onto imageTex, leaving the body
    referencing samplers that were never declared - GLSL that does not
    compile. Found by a real collection, not by any test.

    This is the ISF counterpart of the Shadertoy multi-channel gate and rests
    on the same evidence: formal-spec.md:26 and :274 map every image input to
    a SINGLE sampler.
    """

    def test_multiple_image_inputs_are_declined(self):
        with self.assertRaises(ConversionError) as ctx:
            convert(MULTI_IMAGE_ISF, 'ISF', 'p')
        self.assertIn('image input', str(ctx.exception))
        self.assertIn('imageTex', str(ctx.exception))

    def test_single_image_input_still_converts(self):
        """Counterpart, so the fix cannot have blocked ordinary image shaders."""
        frag = convert(SINGLE_IMAGE_ISF, 'ISF', 'p')['frag']
        self.assertIn('imageTex', frag)
        self.assertNotIn('src0', frag)

    def test_image_input_never_becomes_a_manifest_knob(self):
        names = [p['name'] for p in
                 convert(SINGLE_IMAGE_ISF, 'ISF', 'p')['params']]
        self.assertNotIn('src0', names)



class ISFFragCoordTests(unittest.TestCase):
    """gl_FragCoord is not usable in VS-2.

    Author-verified 2026-09-25: three variants of one julia shader differing
    ONLY in how uv was derived. The texCoord variant rendered and animated;
    both gl_FragCoord variants failed. Variants B and C were arithmetically
    identical, which is what established gl_FragCoord itself - not the
    normalisation - as the variable.

    These guard the ISF/RENDERSIZE path specifically. The Shadertoy
    mainImage path has its own tests; that one passing says nothing about
    this one, which is how a whole-shader black screen shipped.
    """

    ISF_HEAD = (
        '/*{\n'
        '    "INPUTS": [\n'
        '        {"NAME": "Dummy", "TYPE": "float", "DEFAULT": 1.0,'
        ' "MIN": 0.0, "MAX": 2.0}\n'
        '    ]\n'
        '}*/\n\n'
    )

    def _convert(self, body):
        src = (self.ISF_HEAD + 'void main() {\n' + body + '\n'
               '    gl_FragColor = vec4(color, 1.0);\n}\n')
        return convert(src, 'ISF', 'p')['frag']

    def test_isf_never_emits_gl_fragcoord(self):
        # Several algebraic shapes, all of which occur in the corpus.
        shapes = [
            '    vec3 color = vec3(gl_FragCoord.xy / RENDERSIZE.xy, 0.0);',
            '    vec3 color = vec3((gl_FragCoord.xy * 2.0 - RENDERSIZE.xy)'
            ' / RENDERSIZE.y, 0.5);',
            '    vec3 color = vec3((gl_FragCoord.xy - 2.0 * RENDERSIZE)'
            ' / RENDERSIZE.y, 0.5);',
            '    vec3 color = vec3(gl_FragCoord.xy / RENDERSIZE.xy * 2.0 - 1.0, 0.5);',
        ]
        for shape in shapes:
            with self.subTest(shape=shape):
                frag = self._convert(shape)
                self.assertNotIn('gl_FragCoord', frag,
                                 'gl_FragCoord survived: %r' % shape)

    def test_scalar_fragcoord_swizzles_become_the_pixel_coordinate(self):
        # A pixel-scale hash, as in phreax hexflower.
        frag = self._convert(
            '    vec3 color = vec3(fract(sin(gl_FragCoord.x * 12.9898'
            ' + gl_FragCoord.y * 75.5914)));')
        self.assertNotIn('gl_FragCoord', frag)
        self.assertIn('texCoord', frag)

    def test_uv_from_texcoord_does_not_carry_a_noop_divide(self):
        frag = self._convert('    vec3 color = vec3(texCoord * 2.0 - 1.0, 0.0);')
        self.assertNotIn('gl_FragCoord', frag)
        self.assertNotIn('resolution.xy / resolution.xy', frag)

    def test_shadertoy_path_never_emits_gl_fragcoord(self):
        """The same guarantee for the Shadertoy converter.

        A Julia-shape Shadertoy source is the case the author verified, and
        the ISF corpus does not contain one, so without this the whole
        Shadertoy half of the rule is unguarded.
        """
        body = ('void mainImage(out vec4 fragColor, in vec2 fragCoord) {\n'
                '    vec2 uv = (fragCoord * 2.0 - iResolution.xy)\n'
                '        / iResolution.y;\n'
                '    fragColor = vec4(uv, 0.0, 1.0);\n}\n')
        frag = convert(body, 'Shadertoy', 'p')['frag']
        self.assertNotIn(
            'gl_FragCoord', frag,
            'the Shadertoy mainImage in-param must map to texCoord, which is '
            'already 0..1 - mapping it to gl_FragCoord produced a black '
            'screen in VS-2')

class CensusSubstitutionTests(unittest.TestCase):
    """Regression fixtures for the GhostArcade-ISF census defects (ticket 01).

    Each fixture is the source shape the census found, reduced to the lines
    that triggered the defect.
    """

    ISF_HEAD = (
        '/*{\n'
        '    "INPUTS": [\n'
        '        {"NAME": "Dummy", "TYPE": "float", "DEFAULT": 1.0,'
        ' "MIN": 0.0, "MAX": 2.0}\n'
        '    ]\n'
        '}*/\n\n'
    )

    def test_baked_input_does_not_rename_a_local_declaration(self):
        # organic-dimension: an over-budget input is baked to its default,
        # and a function declares a local of the same name. The bake must
        # replace the input reference in main() and leave the local alone.
        inputs = ', '.join(
            '{"NAME": "Level%d", "TYPE": "float", "DEFAULT": 0.5,'
            ' "MIN": 0.0, "MAX": 1.0}' % i for i in range(7))
        src = (
            '/*{\n "INPUTS": [%s,'
            ' {"NAME": "distortion", "TYPE": "float", "DEFAULT": 0.25,'
            ' "MIN": 0.0, "MAX": 1.0}]\n}*/\n'
            'float local_fn(float x) {\n'
            '    float distortion = x * 2.0;\n'
            '    return distortion + 0.1;\n'
            '}\n'
            'void main() {\n'
            '    vec2 uv = gl_FragCoord.xy / RENDERSIZE.xy;\n'
            '    float v = uv.x;\n'
            '    if (distortion > 0.0) { v = 1.0; }\n'
            '    gl_FragColor = vec4(v, local_fn(v), 0.0, 1.0);\n'
            '}\n' % inputs)
        frag = convert(src, 'ISF', 'probe')['frag']
        self.assertNotIn('float 0.25', frag,
                         'baked input overwrote the local declaration')
        self.assertIn('float distortion = x * 2.0;', frag)
        self.assertIn('return distortion + 0.1;', frag)
        self.assertIn('if (0.25 > 0.0)', frag,
                      'the true input reference must still be baked')

    def test_lowercase_render_size_is_substituted_alongside_canonical(self):
        # 01-cosmic: the source mixes `renderSize` with `RENDERSIZE`.
        src = self.ISF_HEAD + (
            'void main() {\n'
            '    vec2 uv = gl_FragCoord.xy / renderSize.xy;\n'
            '    vec2 cent = uv * 2.0 - 1.0;\n'
            '    cent.x *= renderSize.x / RENDERSIZE.y;\n'
            '    gl_FragColor = vec4(cent, 0.0, 1.0);\n'
            '}\n')
        frag = convert(src, 'ISF', 'probe')['frag']
        self.assertNotIn('renderSize', frag,
                         'lowercase render-size synonym was left undeclared')
        self.assertNotIn('RENDERSIZE', frag)
        self.assertIn('resolution.x / resolution.y', frag)

    def test_squash_helper_is_declared_when_the_brace_is_on_its_own_line(self):
        # InnerDimensionalMatrix: `void main() ` then `{` on the next line.
        # The squash rewrite references `div`, so its declaration must land
        # in the body for every main() brace layout.
        src = self.ISF_HEAD + (
            'void main() \n'
            '{\n'
            '    vec2 uv = (gl_FragCoord.xy - 0.5 * RENDERSIZE.xy)'
            ' / RENDERSIZE.y;\n'
            '    gl_FragColor = vec4(uv, 0.0, 1.0);\n'
            '}\n')
        frag = convert(src, 'ISF', 'probe')['frag']
        self.assertIn('vec2(1.0, div)', frag)
        decl = 'float div = resolution.y / resolution.x;'
        self.assertIn(decl, frag, 'squash helper declaration missing')
        self.assertLess(frag.index(decl), frag.index('vec2(1.0, div)'),
                        'the helper must be declared before it is used')

class SingleDefinitionTests(unittest.TestCase):
    """Each converter entry point must be defined exactly once.

    Found by the mutation harness: seven mutations "survived" because
    generator.py contained THREE copies of _convert_isf and three of
    _convert_glslsandbox. In Python the last definition wins, so the earlier
    copies were dead code - and apply_mutation replaces only the FIRST
    occurrence, so every one of those mutations was patching a function that
    never runs. The tests were not weak; they were pointed at live code while
    the mutation edited a corpse.

    The duplicates came from scripted edits that appended instead of
    replacing, after a failed first attempt. This test is the check that would
    have caught it.
    """

    ENTRY_POINTS = ('_convert_shadertoy', '_convert_glslsandbox',
                    '_convert_isf', '_forced_fallback')

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(PACKAGE_DIR, 'core',
                               'generator.py')) as fh:
            cls.src = fh.read()

    def test_entry_points_are_defined_exactly_once(self):
        import ast
        tree = ast.parse(self.src)
        counts = {}
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name in self.ENTRY_POINTS:
                counts.setdefault(node.name, []).append(node.lineno)
        for name in self.ENTRY_POINTS:
            found = counts.get(name, [])
            self.assertEqual(
                1, len(found),
                '%s is defined %d times at lines %s. Only the last is live; '
                'the rest is dead code that mutations will patch instead of '
                'the real function.' % (name, len(found), found))

    def test_fmt_map_binds_the_live_definitions(self):
        """fmt_map must reference names, not re-wrap them.

        A cheap second check: convert() dispatches through fmt_map, so if a
        wrapper ever shadowed a name the duplication above would be hard to
        see from the call site alone."""
        import ast
        tree = ast.parse(self.src)
        convert_fn = None
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name == 'convert':
                convert_fn = node
        self.assertIsNotNone(convert_fn, 'convert() not found')
        src = ast.get_source_segment(self.src, convert_fn)
        for name in ('_convert_isf', '_convert_glslsandbox'):
            self.assertIn(name, src,
                          'convert() no longer dispatches through %s' % name)



class HardGateTests(unittest.TestCase):
    def test_feedback_buffer_rejected(self):
        with self.assertRaises(ConversionError) as ctx:
            convert(ISF_FEEDBACK, 'ISF', 'probe')
        self.assertIn('feedback', str(ctx.exception))

    def test_declared_image_input_converts_to_image_tex(self):
        """An ISF `TYPE: image` input is NOT an image to be emitted.

        An earlier revision rejected these, claiming the converter "would have
        to emit an image the user hasn't supplied". That was wrong: the input
        is the shader declaring that it REQUIRES an image, the same role as a
        Shadertoy iChannel0 read. VS-2 binds the layer's configured image to
        imageTex, and ignores a configured image for shaders that don't sample
        it. Nothing is emitted, so nothing needs supplying.

        formal-spec.md: "No image parameter is declared in the manifest. The
        image is implicit."
        """
        result = convert(ISF_IMAGE, 'ISF', 'probe')
        frag = result['frag']
        # the sampler resolves against the engine's binding
        self.assertIn('texture(imageTex', frag)
        # and the image input never becomes a manifest knob
        names = [p['name'] for p in result['params']]
        self.assertNotIn('img', names)
        self.assertIn('zoom', names)
        # the user is told it needs an image configured in VS-2
        self.assertTrue(any('image' in w and 'VS-2' in w
                            for w in result['warnings']),
                        'must warn that an image is required in VS-2')

    def test_bundled_texture_still_rejected(self):
        """Distinct case: GLSL texture2D/tex2D is unrepresentable, and an ISF
        IMPORTED bundle has nowhere to live in VS-2. Both are covered; see
        IsfImageSpecTests for the researched spec constructs."""
        with self.assertRaises(ConversionError) as ctx:
            convert(ISF_BUNDLED_TEXTURE, 'ISF', 'probe')
        self.assertIn('texture', str(ctx.exception).lower())
        with self.assertRaises(ConversionError) as ctx2:
            convert(ISF_IMPORTED, 'ISF', 'probe')
        self.assertIn('IMPORTED', str(ctx2.exception))

    def test_isf_texture2d_is_labelled_glsl_texture2d(self):
        with self.assertRaises(ConversionError) as ctx:
            convert(ISF_BUNDLED_TEXTURE, 'ISF', 'probe')
        self.assertEqual(ctx.exception.gate, 'glsl-texture2d')

    def test_texture2d_in_comment_only_converts(self):
        """A comment naming texture2D is not a texture call (gates.py allows)."""
        src = ('/*{"INPUTS": [{"NAME": "Zoom", "TYPE": "float", "DEFAULT": 0.5,'
               ' "MIN": 0.0, "MAX": 1.0}]}*/\n'
               '// original used texture2D(tex, uv) here\n'
               'void main() { gl_FragColor = vec4(Zoom); }\n')
        self.assertTrue(convert(src, 'ISF', 'probe')['frag'])

    def test_hlsl_rejected(self):
        with self.assertRaises(ConversionError):
            convert('void main(){ float x = frac(1.0); }', 'PlainGLSL', 'p')

    def test_single_ichannel_renames_to_image_tex(self):
        """A single iChannel0 read is an ordinary image-input shader, not a
        hard gate.

        An earlier revision raised ConversionError here on the premise that
        image input was "not understood". formal-spec.md documents the
        mapping as a rename (iChannel0..3 -> imageTex), VS-2 binds the layer's
        configured image there, and the gallery previews such shaders against
        a default image. Converted output must sample imageTex and carry a
        warning that the shader needs an image set in VS-2.
        """
        src = SHADERTOY.replace('fragColor = vec4(color, 1.0);',
                                'fragColor = texture(iChannel0, uv);')
        report = convert(src, 'Shadertoy', 'p')
        frag = report['frag']
        self.assertIn('imageTex', frag)
        # Code, not comments: the UNVERIFIED marker names iChannel0 on purpose.
        self.assertNotRegex(code_only(frag), r'\biChannel[0-3]\b')
        self.assertTrue(any('imageTex' in w for w in report['warnings']),
                        'must warn that an image is required in VS-2')

    def test_multiple_channels_rejected(self):
        """VS-2 exposes a single imageTex, so reading two distinct channels
        cannot be preserved. This is a real limit and stays a hard gate."""
        src = SHADERTOY.replace('fragColor = vec4(color, 1.0);',
                                'fragColor = texture(iChannel0, uv) '
                                '* texture(iChannel1, uv);')
        with self.assertRaises(ConversionError) as ctx:
            convert(src, 'Shadertoy', 'p')
        self.assertIn('iChannel', str(ctx.exception))


class UnverifiedMarkerTests(unittest.TestCase):
    """README: "the output is marked". Only the terminal was.

    The marker sits between the manifest and the body - a comment, so the
    validator ignores it - so the doubt survives the terminal and reaches the
    person who loads the file in VS 2.
    """

    SRC = ('void mainImage(out vec4 f, in vec2 c){'
           ' f = vec4(texture(iChannel0, c / 9.0).rgb, 1.0); }')
    PLAIN = ('void mainImage(out vec4 f, in vec2 c){'
             ' f = vec4(c / 9.0, 0.0, 1.0); }')

    def _marker(self, frag):
        lines = [l for l in frag.splitlines() if l.startswith('// UNVERIFIED:')]
        self.assertEqual(len(lines), 1, frag)
        return lines[0]

    def test_marker_names_the_channel_after_the_manifest(self):
        frag = convert(self.SRC, 'Shadertoy', 'p')['frag']
        marker = self._marker(frag)
        self.assertIn('iChannel0', marker)
        self.assertGreater(frag.index(marker), frag.index('*/'),
                           'the marker must follow the manifest')

    def test_marker_is_one_line_not_the_warning_paragraph(self):
        from vs2convert.core.generator import _UNVERIFIED_MARKER_MAX
        report = convert(self.SRC, 'Shadertoy', 'p')
        marker = self._marker(report['frag'])
        full = [w for w in report['warnings'] if w.startswith('UNVERIFIED')][0]
        self.assertLessEqual(
            len(marker),
            len('// UNVERIFIED: ') + _UNVERIFIED_MARKER_MAX + len('...'))
        self.assertNotIn(full, report['frag'],
                         'the .frag must not carry the whole paragraph')

    def test_confirmed_channel_has_no_marker(self):
        frag = convert(self.SRC, 'Shadertoy', 'p', meta={
            'channels': {'iChannel0': {'sampler': 'texture'}}})['frag']
        self.assertNotIn('UNVERIFIED', frag)

    def test_source_without_the_warning_has_no_marker(self):
        frag = convert(self.PLAIN, 'Shadertoy', 'p')['frag']
        self.assertNotIn('UNVERIFIED', frag)

    def test_marked_file_passes_the_validator(self):
        from vs2convert.validators.validator import run_validation
        frag = convert(self.SRC, 'Shadertoy', 'p')['frag']
        check = run_validation(frag, 'p')
        self.assertTrue(check['passed'], check['errors'])


class EngineVarBudgetTests(unittest.TestCase):
    """A VS-2 engine variable is not a parameter.

    The budget is seven manifest entries. Without a JSON manifest the count
    fell back to every `uniform` line, so a GLSLSandbox source with 6 knobs
    plus `uniform float time;` and `uniform vec2 resolution;` declined at
    "8 (max 7)" - a count of declarations, not of knobs.
    """

    @staticmethod
    def _source(knobs):
        decls = ''.join('uniform float %s;\n' % k for k in knobs)
        decls += ('uniform float time;\n'
                  'uniform vec2 resolution;\n'
                  'uniform sampler2D imageTex;\n')
        total = ' + '.join(knobs) if knobs else '0.0'
        return (decls +
                'void main() {\n'
                '    vec2 uv = gl_FragCoord.xy / resolution.xy;\n'
                '    gl_FragColor = vec4(vec3(%s) * time * texture(imageTex, uv).r, 1.0);\n'
                '}\n' % total)

    def _params(self, knobs):
        from vs2convert.api import convert as api_convert
        r = api_convert(self._source(knobs))
        self.assertTrue(r.ok, r.rejections)
        return [p['name'] for p in r.manifest['parameters']]

    def test_six_knobs_plus_engine_uniforms_convert(self):
        names = self._params('abcdef')
        self.assertEqual(names, list('abcdef'))
        for engine in ('time', 'resolution'):
            self.assertNotIn(engine, names)

    def test_seven_knobs_plus_engine_uniforms_convert(self):
        # Seven is the boundary: with `time`, `resolution` and `imageTex` also
        # declared, any one of them counting would push this to 8 and decline.
        self.assertEqual(len(self._params('abcdefg')), 7)

    def test_eight_knobs_still_decline(self):
        from vs2convert.core.detector import check_suitability
        verdict = check_suitability(self._source('abcdefgh'))
        self.assertIn('too-many-parameters', verdict['error_gates'])
        self.assertTrue(any('8 (max 7)' in e for e in verdict['errors']),
                        verdict['errors'])

    def test_redeclaration_fires_on_its_own_gate_not_the_budget(self):
        """The two checks read the same names; prove they did not merge."""
        from vs2convert.core.detector import check_suitability
        verdict = check_suitability('vec2 resolution;\n'
                                    + self._source('abcdef'))
        self.assertIn('engine-var-redeclaration', verdict['error_gates'])
        self.assertNotIn('too-many-parameters', verdict['error_gates'])

    def test_detector_and_validator_share_one_list(self):
        """One list, imported in both places - a name added once applies
        twice. A pasted second copy fails this identity check."""
        from vs2convert.core import textutil, detector
        from vs2convert.validators import validator
        self.assertIs(detector.ENGINE_VARS, textutil.ENGINE_VARS)
        self.assertIs(validator.ENGINE_VARS, textutil.ENGINE_VARS)

    def test_camelcase_uniform_is_renamed_to_snake_case(self):
        """A source name is not a manifest name: `Zoom` fails the validator's
        snake_case rule. The GLSLSandbox knobs go through the same normaliser
        as the Shadertoy ones, so the rename lands on the body too."""
        from vs2convert.api import convert as api_convert
        r = api_convert(self._source(['Zoom']))
        self.assertTrue(r.ok, r.rejections)
        self.assertEqual([p['name'] for p in r.manifest['parameters']],
                         ['zoom'])
        self.assertIn('zoom', r.frag)
        self.assertNotIn('Zoom', r.frag)

    def test_mouse_is_the_pan_not_a_knob(self):
        """`mouse` is rewritten to the x/y pan; a declared `uniform vec2
        mouse;` used to become a dead third knob, and a real knob named x
        used to appear twice."""
        from vs2convert.api import convert as api_convert
        src = ('uniform vec2 mouse;\n'
               'uniform float x;\n'
               'uniform vec2 resolution;\n'
               'void main() {\n'
               '    vec2 uv = gl_FragCoord.xy / resolution.xy;\n'
               '    gl_FragColor = vec4(vec3(x) + mouse.xyx, 1.0);\n'
               '}\n')
        r = api_convert(src)
        self.assertTrue(r.ok, r.rejections)
        names = [p['name'] for p in r.manifest['parameters']]
        self.assertEqual(names, ['x', 'y'], names)


class MouseBudgetTests(unittest.TestCase):
    """Over-budget iMouse axis drop (generator._convert_shadertoy)."""

    SRC = '''/*{"parameters":[
 {"name":"a","default":0.5},{"name":"b","default":0.5},{"name":"c","default":0.5},
 {"name":"d","default":0.5},{"name":"e","default":0.5},{"name":"f","default":0.5},
 {"name":"g","default":0.5}]}*/
void mainImage(out vec4 fragColor, in vec2 fragCoord){
  vec2 uv = fragCoord / iResolution.xy;
  float m = iMouse.x / iResolution.x + a + b + c + d + e + f + g;
  fragColor = vec4(uv, m, 1.0);
}
'''

    def test_dropped_mouse_axis_does_not_touch_swizzles(self):
        """test_engine: the drop substitution uses a lookbehind so \bx\b no
        longer matches the x in `resolution.x`; without it the emitted GLSL
        contained `resolution.0.5` (invalid). This test fails on the
        unguarded `re.sub(r'\\b%s\\b' % _ax, ...)`."""
        report = convert(self.SRC, 'Shadertoy', 't')
        frag = report['frag']
        self.assertNotIn('resolution.0.5', frag, 'swizzle corrupted by axis drop')
        self.assertNotIn('uv.0.5', frag, 'swizzle corrupted by axis drop')
        self.assertTrue(
            any("iMouse axis 'x' dropped" in w for w in report['warnings']),
            'the drop itself must still happen')


if __name__ == '__main__':
    unittest.main(verbosity=2)
