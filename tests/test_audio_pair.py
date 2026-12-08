"""The paired plain + audio-reactive output (ticket 07).

One input, two converted shaders: the plain one without audio code, and an
audio companion that adds `react`, one band-driven knob and (when the plain
manifest already spent all seven slots) one demoted `_BASE` constant.

Assertions are on emitted text and parsed manifests, not intent: the pair is
the product, so the files are the contract.
"""
import json
import re
import unittest
from unittest import mock

from vs2convert.api import convert
from vs2convert.core.audio import BandSpec, render_band_helpers, render_band_levels

AUDIO_HELPERS = "\n".join(render_band_helpers(BandSpec()))
AUDIO_LEVELS = "\n".join(render_band_levels(BandSpec()))
MOVEMENT_COMMENT = "// movement: true animates on the time term alone"


def manifest(frag):
    return json.loads(re.search(r'/\*(.*?)\*/', frag, re.S).group(1))


def names(frag):
    return [p["name"] for p in manifest(frag)["parameters"]]


def isf_source(inputs):
    """An ISF whose every float input is read by the body."""
    used = " + ".join(i["NAME"] for i in inputs)
    block = json.dumps({"INPUTS": inputs})
    return ("/*%s*/\n"
            "void main() {\n"
            "    vec2 uv = gl_FragCoord.xy / RENDERSIZE.xy;\n"
            "    gl_FragColor = vec4(vec3((%s) / %d.0) * uv.x, 1.0);\n"
            "}\n" % (block, used, len(inputs)))


def floats(names_, default=0.5, lo=0.0, hi=1.0):
    return [{"NAME": n, "TYPE": "float", "DEFAULT": default,
             "MIN": lo, "MAX": hi} for n in names_]


def shadertoy(params, body):
    block = json.dumps({"parameters": [{"name": n, "default": d}
                                       for n, d in params]})
    return "/*%s*/%s" % (block, body)


SEVEN = isf_source(floats(["p%d" % i for i in range(7)]))
SIX = isf_source(floats(["p%d" % i for i in range(6)]))
MEASURED = isf_source([
    {"NAME": "k0", "TYPE": "float", "DEFAULT": 0.5, "MIN": 0, "MAX": 1},
    {"NAME": "k1", "TYPE": "float", "DEFAULT": 0.5, "MIN": 0, "MAX": 1},
    {"NAME": "k2", "TYPE": "float", "DEFAULT": 5, "MIN": 2, "MAX": 10},
    {"NAME": "k3", "TYPE": "float", "DEFAULT": 0.5, "MIN": 0, "MAX": 1},
    {"NAME": "x", "TYPE": "float", "DEFAULT": 5, "MIN": 2, "MAX": 10},
    {"NAME": "k5", "TYPE": "float", "DEFAULT": 0.5, "MIN": 0, "MAX": 1},
    {"NAME": "k6", "TYPE": "float", "DEFAULT": 0.5, "MIN": 0, "MAX": 1},
])

NO_KNOBS = ('void mainImage(out vec4 f, in vec2 c){'
            ' f = vec4(c / iResolution.xy, 0.0, 1.0); }')


class PairTests(unittest.TestCase):

    def test_pair_returns_both_fragments(self):
        r = convert(SEVEN, name="pair", emit_audio_pair=True)
        self.assertTrue(r.ok, r.rejections)
        self.assertIsInstance(r.frag, str)
        self.assertIsInstance(r.audio_frag, str)
        for frag in (r.frag, r.audio_frag):
            self.assertIn("void main", frag)
            self.assertIsInstance(manifest(frag), dict)

    def test_default_result_has_no_audio_frag(self):
        r = convert(SEVEN, name="pair")
        self.assertTrue(r.ok, r.rejections)
        self.assertIsNone(r.audio_frag)

    def test_pair_option_does_not_change_the_plain_file(self):
        # Without --audio the output is byte-identical; the only difference
        # between two runs is the random manifest uuid.
        def norm(frag):
            return re.sub(r'"uuid": "[^"]+"', '"uuid": "X"', frag)
        plain = convert(SEVEN, name="pair").frag
        paired = convert(SEVEN, name="pair", emit_audio_pair=True).frag
        self.assertEqual(norm(plain), norm(paired))

    def test_decline_returns_no_files(self):
        r = convert('void mainImage(out vec4 f, in vec2 c){'
                    ' f = texture(iChannel0, c) * texture(iChannel1, c); }',
                    emit_audio_pair=True)
        self.assertFalse(r.ok)
        self.assertIsNone(r.frag)
        self.assertIsNone(r.audio_frag)

    def test_audio_param_count_is_at_most_seven_and_plain_is_unchanged(self):
        r = convert(SEVEN, name="pair", emit_audio_pair=True)
        self.assertLessEqual(len(names(r.audio_frag)), 7)
        self.assertEqual(7, len(names(r.frag)))
        self.assertEqual(set(names(r.frag)) - {"p4"},
                         set(names(r.audio_frag)) - {"react"})
        r6 = convert(SIX, name="pair", emit_audio_pair=True)
        self.assertEqual(6, len(names(r6.frag)))
        self.assertEqual(7, len(names(r6.audio_frag)))

    def test_react_is_only_in_the_audio_file_at_the_reference_slot(self):
        for source, knobs, expected in ((SEVEN, 7, 4), (SIX, 6, 4)):
            with self.subTest(knobs=knobs):
                r = convert(source, emit_audio_pair=True)
                self.assertNotIn("react", names(r.frag))
                self.assertEqual(expected, names(r.audio_frag).index("react"))

    def test_plain_file_has_no_audio_code(self):
        r = convert(SEVEN, emit_audio_pair=True)
        self.assertNotIn(AUDIO_HELPERS, r.frag)
        self.assertNotIn(AUDIO_LEVELS, r.frag)
        self.assertNotIn("bassLv", r.frag)
        self.assertNotIn("Eff", r.frag)
        self.assertNotIn(MOVEMENT_COMMENT, r.frag)
        self.assertIn(AUDIO_HELPERS, r.audio_frag)
        self.assertIn(AUDIO_LEVELS, r.audio_frag)
        self.assertIn(MOVEMENT_COMMENT, r.audio_frag)

    def test_seven_params_demote_index_four_to_a_base_constant(self):
        r = convert(SEVEN, emit_audio_pair=True)
        self.assertNotIn("p4", names(r.audio_frag))
        self.assertIn("const float P4_BASE = 0.5;", r.audio_frag)
        # The plain file keeps all seven, including p4.
        self.assertIn("p4", names(r.frag))
        self.assertNotIn("P4_BASE", r.frag)

    def test_six_params_demote_nothing(self):
        r = convert(SIX, emit_audio_pair=True)
        self.assertNotIn("_BASE", r.audio_frag)
        self.assertEqual(["p0", "p1", "p2", "p3", "react", "p4", "p5"],
                         names(r.audio_frag))

    def test_zero_knobs_add_react_and_warn_without_a_drive(self):
        r = convert(NO_KNOBS, emit_audio_pair=True)
        self.assertTrue(r.ok, r.rejections)
        self.assertEqual(["react"], names(r.audio_frag))
        self.assertNotIn("Eff =", r.audio_frag)
        # Nothing is driven, so no band is read: 12 unused fftTex fetches
        # would be dead work in the emitted shader.
        self.assertNotIn("bassLv", r.audio_frag)
        self.assertNotIn("float band(vec2 hz)", r.audio_frag)
        self.assertTrue(any("no knob to drive" in w for w in r.warnings),
                        r.warnings)

    def test_zero_strengths_emit_no_drive_line(self):
        r = convert(SEVEN, emit_audio_pair=True,
                    audio_options={"drives": [("p0", 0.0, 0.0, 0.0)]})
        self.assertNotIn("p0Eff", r.audio_frag)

    def test_uuids_differ_between_the_pair(self):
        r = convert(SEVEN, emit_audio_pair=True)
        self.assertNotEqual(manifest(r.frag)["uuid"],
                            manifest(r.audio_frag)["uuid"])

    def test_band_reads_happen_once_not_per_pixel(self):
        # Three band() calls, one per band, at the top of main; the audio
        # input is fetched inside band() only.
        r = convert(SEVEN, emit_audio_pair=True)
        a = r.audio_frag
        for band in ('BASS_HZ', 'MID_HZ', 'HIGH_HZ'):
            self.assertEqual(1, a.count('band(%s)' % band), band)
        self.assertEqual(1, a.count('texture(fftTex'))

    def test_isf_ranges_drive_the_knob_position_not_the_source_value(self):
        # x is slot 4 (MIN 2, MAX 10, DEFAULT 5), so it is demoted to X_BASE
        # in source units (5.0, not the 0.375 knob position). Drive k2.
        r = convert(MEASURED, emit_audio_pair=True,
                    audio_options={"drives": [("k2", 1.0, 0.0, 0.0)]})
        self.assertIn("const float X_BASE = 5.0;", r.audio_frag)
        self.assertIn(
            "float k2Eff = clamp(k2 + 0.25 * 1.0 * 1.0 * bassLv, 0.0, 1.0);",
            r.audio_frag)
        # The existing ISF wrap still maps the 0..1 knob into 2..10.
        self.assertIn("(2 + k2Eff * (10 - 2))", r.audio_frag)


class ScopeSafetyTests(unittest.TestCase):

    def test_knob_named_x_does_not_rewrite_uv_x(self):
        src = shadertoy(
            [("x", 0.5)],
            'void mainImage(out vec4 f, in vec2 c){'
            ' vec2 uv = c / iResolution.xy; f = vec4(uv.x, x, 0.0, 1.0); }')
        r = convert(src, emit_audio_pair=True)
        self.assertTrue(r.ok, r.rejections)
        self.assertIn("float xEff = clamp(x + ", r.audio_frag)
        self.assertIn("uv.x", r.audio_frag)
        self.assertNotIn("uv.xEff", r.audio_frag)

    def test_a_local_that_shadows_the_knob_is_left_alone(self):
        src = isf_source(floats(["zoom"]))
        src = src.replace(
            "    vec2 uv = gl_FragCoord.xy / RENDERSIZE.xy;\n",
            "    vec2 uv = gl_FragCoord.xy / RENDERSIZE.xy;\n"
            "    float a = zoom * 0.5;\n"
            "    float zoom = 0.2;\n")
        src = src.replace("vec3((zoom)", "vec3((a + zoom)")
        r = convert(src, emit_audio_pair=True)
        self.assertTrue(r.ok, r.rejections)
        self.assertIn("float zoom = 0.2;", r.audio_frag)
        self.assertNotIn("float zoomEff = 0.2", r.audio_frag)

    def test_a_comment_between_main_signature_and_brace_keeps_the_drive(self):
        # phreax hexflower's `void main() // Replaced mainImage with main`
        # hid main() from the brace search, and the drive was dropped.
        src = isf_source(floats(["zoom"])).replace(
            "void main() {", "void main() // note\n{")
        r = convert(src, emit_audio_pair=True)
        self.assertTrue(r.ok, r.rejections)
        self.assertIn("zoomEff = clamp(zoom + ", r.audio_frag)
        self.assertFalse(any("dropped" in w for w in r.warnings), r.warnings)

    def test_a_helper_scope_reference_is_driven_through_a_global(self):
        # The band levels are main-local; a knob read in a helper is driven
        # through a global `Eff` assigned at the top of main, before any call.
        src = shadertoy(
            [("zoom", 0.5)],
            'float helper(float t){ return t * zoom; }'
            'void mainImage(out vec4 f, in vec2 c){'
            ' vec2 uv = c / iResolution.xy;'
            ' f = vec4(helper(uv.x), uv.y, 0.0, 1.0); }')
        r = convert(src, emit_audio_pair=True)
        self.assertTrue(r.ok, r.rejections)
        self.assertIn("float zoomEff;", r.audio_frag)
        self.assertIn("zoomEff = clamp(zoom + ", r.audio_frag)
        self.assertIn("return t * zoomEff;", r.audio_frag)
        self.assertFalse(any("outside main" in w for w in r.warnings),
                         r.warnings)
        # The assignment precedes the helper's call site.
        self.assertLess(r.audio_frag.index("zoomEff = clamp("),
                        r.audio_frag.index("helper(uv.x)"))


class DeclaredAudioTests(unittest.TestCase):
    """Ticket 05's sound channel: the plain file keeps the made-up spectrum."""

    AUDIO_META = {"channels": {"iChannel0": {"sampler": "audio"}}}
    SRC = ('void mainImage(out vec4 f, in vec2 c){'
           ' f = vec4(texture(iChannel0, c / 9.0).rgb, 1.0); }')

    def test_plain_gets_the_fake_spectrum_and_the_audio_file_reads_ffttex(self):
        r = convert(self.SRC, meta=self.AUDIO_META, emit_audio_pair=True)
        self.assertTrue(r.ok, r.rejections)
        self.assertIn("no audio in the plain version", r.frag)
        self.assertNotIn("texture(fftTex", r.frag)
        self.assertIn("texture(fftTex", r.audio_frag)
        self.assertIn("stAudioTex", r.audio_frag)
        self.assertNotIn("float band(vec2 hz)", r.frag)
        # No knob is driven in this source, so no band is read; the sound
        # reader is the whole audio path.
        self.assertNotIn("float band(vec2 hz)", r.audio_frag)

    def test_the_companion_defines_the_reader_helpers_once(self):
        # The audio reader already emitted hzToX and the measured constants;
        # band() must not re-emit them. A second copy is a GLSL redeclaration.
        r = convert(self.SRC, meta=self.AUDIO_META, emit_audio_pair=True)
        self.assertTrue(r.ok, r.rejections)
        self.assertEqual(1, r.audio_frag.count("float hzToX(float hz)"))
        self.assertEqual(1, r.audio_frag.count("const float FFT_MIN_HZ"))

    def test_react_scales_the_sound_reader_in_the_companion(self):
        # 05 emitted `* 0.5` because it adds no knob; the companion has one,
        # and the reference scales the level by it.
        r = convert(self.SRC, meta=self.AUDIO_META, emit_audio_pair=True)
        self.assertTrue(r.ok, r.rejections)
        self.assertIn("texture(fftTex, vec2(hzToX(x * 22050.0), 0.0)).r * "
                      "react * 0.5", r.audio_frag)

    def test_band_follows_hz_to_x_when_both_are_emitted(self):
        src = ('/*{"parameters":[{"name":"glow","default":0.5}]}*/'
               'void mainImage(out vec4 f, in vec2 c){'
               ' f = vec4(texture(iChannel0, c / 9.0).rgb * glow, 1.0); }')
        r = convert(src, meta=self.AUDIO_META, emit_audio_pair=True)
        self.assertTrue(r.ok, r.rejections)
        self.assertEqual(1, r.audio_frag.count("float hzToX(float hz)"))
        self.assertEqual(1, r.audio_frag.count("float band(vec2 hz)"))
        self.assertLess(r.audio_frag.index("float hzToX(float hz)"),
                        r.audio_frag.index("float band(vec2 hz)"),
                        "band() calls hzToX() and must follow its declaration")

    def test_a_normal_source_never_gets_staudiotext(self):
        r = convert(SEVEN, emit_audio_pair=True)
        self.assertNotIn("stAudioTex", r.frag)
        self.assertNotIn("stAudioTex", r.audio_frag)


class ValidationTests(unittest.TestCase):

    def test_the_audio_fragment_is_validated_too(self):
        def check(content, name):
            if "bassLv" in content:
                return {"errors": ["probe: audio body rejected"],
                        "warnings": []}
            return {"errors": [], "warnings": []}

        with mock.patch("vs2convert.api.run_validation", side_effect=check):
            r = convert(SEVEN, emit_audio_pair=True)
        self.assertFalse(r.ok)
        self.assertIn("probe: audio body rejected",
                      [x.reason for x in r.rejections])


if __name__ == "__main__":
    unittest.main(verbosity=2)
