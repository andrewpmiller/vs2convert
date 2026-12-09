"""The sidecar / inline metadata rules documented in docs/shadertoy.md."""
import json
import os
import shutil
import tempfile
import unittest

from vs2convert.api import convert
from vs2convert.core.shadertoy_meta import find_meta_file, load_meta

BODY = ('void mainImage(out vec4 f, in vec2 c){'
        ' f = vec4(texture(iChannel0, c / 9.0).rgb, 1.0); }')

TEXTURE_META = {'channels': {'iChannel0': {'sampler': 'texture'}}}


class SidecarDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)

    def _write(self, name, text='{}'):
        path = os.path.join(self.dir, name)
        with open(path, 'w') as f:
            f.write(text)
        return path

    def test_find_meta_file_none_for_stdin(self):
        self.assertIsNone(find_meta_file(None))

    def test_stem_match_wins(self):
        body = self._write('shader.shadertoy', BODY)
        wanted = self._write('shader.stmeta.json')
        self._write('other.stmeta.json')
        self.assertEqual(wanted, find_meta_file(body))

    def test_lone_sidecar_is_the_fallback(self):
        body = self._write('shader.shadertoy', BODY)
        lone = self._write('anything.stmeta.json')
        self.assertEqual(lone, find_meta_file(body))

    def test_two_unrelated_sidecars_are_ambiguous(self):
        body = self._write('shader.shadertoy', BODY)
        self._write('a.stmeta.json')
        self._write('b.stmeta.json')
        self.assertIsNone(find_meta_file(body))

    def test_precedence_explicit_then_sidecar_then_inline(self):
        body = self._write('shader.shadertoy', BODY)
        sidecar = self._write('shader.stmeta.json',
                              json.dumps({'channels': {'iChannel0': {
                                  'sampler': 'texture'}}}))
        explicit = self._write('explicit.json',
                               json.dumps({'channels': {'iChannel0': {
                                   'sampler': 'video'}}}))
        source = '/*{"channels": {"iChannel0": {"sampler": "2d"}}}*/' + BODY

        self.assertEqual(explicit, load_meta(body, source, explicit)[1])
        self.assertEqual(sidecar, load_meta(body, source)[1])
        inline = load_meta(None, source)
        self.assertEqual('inline block', inline[1])
        self.assertEqual('2d', inline[0]['channels']['iChannel0']['sampler'])

    def test_missing_explicit_file_raises(self):
        body = self._write('shader.shadertoy', BODY)
        with self.assertRaises(ValueError):
            load_meta(body, BODY, os.path.join(self.dir, 'absent.json'))


class VerdictTests(unittest.TestCase):
    def test_texture_sidecar_confirms_the_binding(self):
        r = convert(BODY, meta=TEXTURE_META)
        self.assertTrue(r.ok, r.rejections)
        self.assertFalse(any(w.startswith('UNVERIFIED') for w in r.warnings),
                         r.warnings)
        self.assertTrue(any('confirmed' in w for w in r.warnings), r.warnings)

    def test_no_metadata_is_unverified(self):
        r = convert(BODY)
        self.assertTrue(r.ok, r.rejections)
        self.assertTrue(any(w.startswith('UNVERIFIED') for w in r.warnings),
                        r.warnings)

    def test_buffer_channel_is_declined(self):
        r = convert(BODY, meta={'channels': {'iChannel0': {
            'sampler': 'buffer'}}})
        self.assertFalse(r.ok)
        self.assertIn('shadertoy-unrepresentable-channel',
                      [x.gate for x in r.rejections])

    def test_buffer_channel_cannot_be_forced(self):
        r = convert(BODY, force=True,
                    meta={'channels': {'iChannel0': {'sampler': 'buffer'}}})
        self.assertFalse(r.ok)
        self.assertIn('shadertoy-unrepresentable-channel',
                      [x.gate for x in r.rejections])

    def test_audio_channel_converts_to_fft_tex(self):
        r = convert(BODY, meta={'channels': {'iChannel0': {
            'sampler': 'audio'}}})
        self.assertTrue(r.ok, r.rejections)
        self.assertIn('fftTex', r.frag)
        self.assertNotIn('imageTex', r.frag)

    def test_metadata_is_ignored_for_isf(self):
        """A sidecar sits next to an ISF file too, but ISF carries its own
        declarations, so a buffer declaration must not leak into it."""
        isf = ('/*{"INPUTS": [{"NAME": "Zoom", "TYPE": "float",'
               ' "DEFAULT": 0.5, "MIN": 0.0, "MAX": 1.0}]}*/\n'
               'void main() { gl_FragColor = vec4(vec3(Zoom), 1.0); }\n')
        r = convert(isf, meta={'channels': {'iChannel0': {
            'sampler': 'buffer'}}})
        self.assertTrue(r.ok, r.rejections)


SOUND_BODY = ('void mainImage(out vec4 f, in vec2 c){'
              ' vec2 uv = c / iResolution.xy;'
              ' f = vec4(vec3(texture(iChannel0, uv).r), 1.0); }')
SOUND_META = {'channels': {'iChannel0': {'sampler': 'audio'}}}


class SoundChannelTests(unittest.TestCase):
    """Ticket 01: one fragment that reacts through a full `react` knob."""

    def test_one_fragment_with_react_full_by_default(self):
        r = convert(SOUND_BODY, meta=SOUND_META)
        self.assertTrue(r.ok, r.rejections)
        self.assertFalse(hasattr(r, 'audio_frag'), 'no companion is reported')
        react = [p for p in r.manifest['parameters']
                 if p['name'] == 'react']
        self.assertEqual([{'name': 'react', 'default': 1.0}], react)
        self.assertNotIn('min', react[0])
        self.assertNotIn('max', react[0])

    def test_a_source_react_knob_is_forced_full_and_flagged(self):
        # The source's own `react` is now the sound knob too. Keeping its
        # quarter default would load the read at quarter gain, so the shipped
        # default is full and the deviation is stated.
        src = ('/*{"parameters":[{"name":"react","default":0.25}]}*/'
               'void mainImage(out vec4 f, in vec2 c){'
               ' f = vec4(vec3(texture(iChannel0, c / iResolution.xy).r)'
               ' * react, 1.0); }')
        r = convert(src, meta=SOUND_META)
        self.assertTrue(r.ok, r.rejections)
        self.assertEqual([1.0], [p['default'] for p in r.params
                                 if p['name'] == 'react'])
        self.assertTrue(any('forced to 1.0' in w for w in r.warnings),
                        r.warnings)

    def test_a_sound_source_that_already_spends_seven_knobs_is_declined(self):
        # `react` has no slot left. Dropping it would leave the reader naming
        # an undeclared uniform; dropping a source knob would leave the body
        # naming one. Decline instead of emitting either.
        seven = ', '.join('p%d' % i for i in range(7))
        src = ('/*{"parameters":[%s]}*/'
               'void mainImage(out vec4 f, in vec2 c){'
               ' f = vec4(vec3(texture(iChannel0, c / iResolution.xy).r)'
               ' * (%s), 1.0); }'
               % (','.join('{"name":"p%d"}' % i for i in range(7)), seven))
        r = convert(src, meta=SOUND_META)
        self.assertFalse(r.ok)
        self.assertIn('too-many-parameters',
                      [x.gate for x in r.rejections])


if __name__ == '__main__':
    unittest.main()
