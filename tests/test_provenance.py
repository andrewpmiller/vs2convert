"""Source provenance: credit the real author, never the converter.

ISF CREDIT/LICENSE/URL map into the manifest and a provenance comment;
Shadertoy/PlainGLSL/GLSLSandbox metadata supplies author/credit/license/url.
A source with no credit gets an empty manifest author. The converter names
itself only in the provenance comment, never as the author.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

from vs2convert.api import convert

ISF_WITH_CREDIT = '''/*{
  "CREDIT": "@nimitz (Shadertoy), @ISF 2.0 version by @dot2dot",
  "DESCRIPTION": "a test shader",
  "LICENSE": "MIT",
  "URL": "https://example.test/source",
  "INPUTS": [{"NAME": "Zoom", "TYPE": "float", "DEFAULT": 0.5,
              "MIN": 0.0, "MAX": 1.0}]
}*/
// LICENSE: keep this source comment in the body
void main() {
    vec2 uv = gl_FragCoord.xy / RENDERSIZE.xy;
    gl_FragColor = vec4(vec3(uv.x * Zoom), 1.0);
}
'''

ISF_NO_CREDIT = '''/*{
  "DESCRIPTION": "no credit declared",
  "INPUTS": [{"NAME": "Zoom", "TYPE": "float", "DEFAULT": 0.5,
              "MIN": 0.0, "MAX": 1.0}]
}*/
void main() {
    vec2 uv = gl_FragCoord.xy / RENDERSIZE.xy;
    gl_FragColor = vec4(vec3(uv.x * Zoom), 1.0);
}
'''

BODY = ('void mainImage(out vec4 f, in vec2 c){'
        ' f = vec4(c / iResolution.xy, 0.0, 1.0); }')


def _manifest(frag):
    start = frag.index('{')
    return json.loads(frag[start:frag.index('*/')])


class ProvenanceTests(unittest.TestCase):

    def test_isf_credit_license_and_url_reach_manifest_and_body(self):
        r = convert(ISF_WITH_CREDIT, name='credit.fs')
        self.assertTrue(r.ok, r.rejections)
        m = _manifest(r.frag)
        self.assertEqual(
            '@nimitz (Shadertoy), @ISF 2.0 version by @dot2dot',
            m['author'])
        self.assertEqual('https://example.test/source', m['url'])
        self.assertIn(
            '// Source credit: @nimitz (Shadertoy), @ISF 2.0 version by @dot2dot',
            r.frag)
        self.assertIn('// Source license: MIT', r.frag)
        self.assertIn('// Converted to VS 2 with vs2convert.', r.frag)
        self.assertNotIn('VS-2 Convert', r.frag)
        self.assertIn('// LICENSE: keep this source comment in the body',
                      r.frag)
        self.assertEqual(m['author'], r.manifest['author'])

    def test_isf_without_credit_has_empty_author_not_the_converter(self):
        r = convert(ISF_NO_CREDIT, name='nocredit.fs')
        self.assertTrue(r.ok, r.rejections)
        m = _manifest(r.frag)
        self.assertEqual('', m['author'])
        self.assertEqual('', m['url'])
        self.assertIn('// Converted to VS 2 with vs2convert.', r.frag)
        self.assertNotIn('VS-2 Convert', r.frag)
        self.assertNotIn('// Source credit:', r.frag)

    def test_shadertoy_metadata_author_credit_license_url(self):
        meta = {
            'channels': {'iChannel0': {'sampler': 'texture'}},
            'author': 'Ada Lovelace',
            'credit': 'after Charles Babbage',
            'license': 'CC BY 4.0',
            'url': 'https://example.test/ada',
        }
        r = convert(BODY, name='ada.shadertoy', meta=meta)
        self.assertTrue(r.ok, r.rejections)
        m = _manifest(r.frag)
        self.assertEqual('Ada Lovelace', m['author'])
        self.assertEqual('https://example.test/ada', m['url'])
        self.assertIn('// Source author: Ada Lovelace', r.frag)
        self.assertIn('// Source credit: after Charles Babbage', r.frag)
        self.assertIn('// Source license: CC BY 4.0', r.frag)
        self.assertIn('// Converted to VS 2 with vs2convert.', r.frag)

    def test_credit_only_becomes_author(self):
        meta = {'channels': {'iChannel0': {'sampler': 'texture'}},
                'credit': 'Original by Someone', 'license': 'CC BY-NC-SA 4.0'}
        r = convert(BODY, name='credit_only.shadertoy', meta=meta)
        self.assertTrue(r.ok, r.rejections)
        self.assertEqual('Original by Someone',
                         _manifest(r.frag)['author'])
        self.assertIn('// Source credit: Original by Someone', r.frag)
        self.assertIn('// Source license: CC BY-NC-SA 4.0', r.frag)

    def test_shadertoy_without_metadata_has_empty_author(self):
        r = convert(BODY, name='nometa.shadertoy')
        self.assertTrue(r.ok, r.rejections)
        self.assertEqual('', _manifest(r.frag)['author'])
        self.assertIn('// Converted to VS 2 with vs2convert.', r.frag)
        self.assertNotIn('VS-2 Convert', r.frag)

    def test_glslsandbox_accepts_author_metadata(self):
        src = '''// GLSLSandbox source
uniform float time;
uniform vec2 resolution;
void main() {
    vec2 uv = gl_FragCoord.xy / resolution.xy;
    gl_FragColor = vec4(vec3(uv.x + time * 0.0), 1.0);
}
'''
        r = convert(src, name='gs', meta={'author': 'Sandbox Author',
                                          'license': 'MIT'})
        self.assertTrue(r.ok, r.rejections)
        self.assertEqual('Sandbox Author', _manifest(r.frag)['author'])
        self.assertIn('// Source license: MIT', r.frag)

    def test_cli_passes_metadata_to_glslsandbox(self):
        pkg_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        cli = [sys.executable, '-m', 'vs2convert.cli']
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, 'gs.shadertoy')
            meta = os.path.join(d, 'meta.json')
            out = os.path.join(d, 'gs.frag')
            with open(src, 'w') as fh:
                fh.write('uniform float time;\nuniform vec2 resolution;\n'
                         'void main(){ vec2 uv=gl_FragCoord.xy/resolution.xy;'
                         ' gl_FragColor=vec4(uv,0.0,1.0); }\n')
            with open(meta, 'w') as fh:
                json.dump({'author': 'Sandbox Author'}, fh)
            proc = subprocess.run(cli + ['--meta', meta, src, out],
                                  cwd=pkg_root, capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            frag = open(out).read()
            self.assertEqual('Sandbox Author', _manifest(frag)['author'])
            self.assertNotIn('ignoring --meta', proc.stdout + proc.stderr)


    def test_reconvert_drops_converter_author_from_old_output(self):
        pkg_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        cli = [sys.executable, '-m', 'vs2convert.cli']
        old = """/*
{
    "author": "VS-2 Convert",
    "color": "#ffffff",
    "movement": true,
    "parameters": [{"default": 0.5, "name": "zoom"}],
    "url": "",
    "uuid": "11111111-1111-1111-1111-111111111111"
}
*/

#ifdef GL_ES
precision highp float;
#endif

void main() {
    vec2 uv = gl_FragCoord.xy / resolution.xy;
    gl_FragColor = vec4(uv, 0.0, 1.0);
}
"""
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, 'old.frag')
            out = os.path.join(d, 'new.frag')
            with open(src, 'w') as fh:
                fh.write(old)
            proc = subprocess.run(cli + [src, out], cwd=pkg_root,
                                  capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            frag = open(out).read()
            self.assertEqual('', _manifest(frag)['author'])
            self.assertIn('// Converted to VS 2 with vs2convert.', frag)
            self.assertNotIn('VS-2 Convert', frag)


if __name__ == '__main__':
    unittest.main(verbosity=2)
