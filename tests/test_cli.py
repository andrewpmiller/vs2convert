"""End-to-end CLI tests: argument handling, output paths, exit codes.

Design decision 2 (PRD §8) is a user-facing contract: the default writes
`<name>.frag` into the same directory as the input, never a
`converted_<name>.frag` in the current directory. These tests pin it.

The CLI is invoked as `python -m vs2convert.cli`, so the tests exercise the
installed entry point rather than a private script path.
"""
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

SIMPLE_ISF = '''/*{
  "INPUTS": [{"NAME": "Zoom", "TYPE": "float", "DEFAULT": 0.5,
              "MIN": 0.0, "MAX": 1.0}]
}*/
void main() {
    vec2 uv = gl_FragCoord.xy / RENDERSIZE.xy;
    float w = sin(uv.x * 8.0 + TIME);
    gl_FragColor = vec4(vec3(w * 0.5 + 0.5) * Zoom, 1.0);
}
'''

# A single-channel Shadertoy with no metadata: converts, but the channel
# binding is a guess, so the run must disclose it as UNVERIFIED.
SHADERTOY_ONE_CHANNEL = ('void mainImage(out vec4 f, in vec2 c){'
                         ' f = vec4(texture(iChannel0, c / 9.0).rgb, 1.0); }')

# A converted output with no uv math at all: validator warns about the
# missing coordinate setup but the run still succeeds. (An EMPTY INPUTS
# block declines - _convert_isf treats [] as unparseable - so one knob.)
NOUV_ISF = ('/*{"INPUTS": [{"NAME": "Zoom", "TYPE": "float",'
            ' "DEFAULT": 0.5, "MIN": 0.0, "MAX": 1.0}]}*/\n'
            'void main() { gl_FragColor = vec4(vec3(0.7 * Zoom), 1.0); }\n')

# A real ISF block with no main(): the generator raises its entry-point gate,
# whatever --force says, because --force only overrides suitability.
NO_ENTRY_ISF = ('/*{"INPUTS": [{"NAME": "Zoom", "TYPE": "float",'
                ' "DEFAULT": 0.5, "MIN": 0.0, "MAX": 1.0}]}*/\n'
                'varying vec2 vPos;\n')

# Two distinct image inputs: suits detection, but the generator gate refuses
# because VS-2 exposes one imageTex. Exit 1, not the suitability exit 3.
MULTI_IMAGE_ISF = '''/*{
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
'''

# Bright, static, non-flat: passes empty/flat/dark, fails the motion check
# (manifest movement defaults to true), so --verify must exit 1 "frozen".
# One knob, because an EMPTY INPUTS block declines.
STATIC_ISF = ('/*{"INPUTS": [{"NAME": "Zoom", "TYPE": "float",'
              ' "DEFAULT": 1.0, "MIN": 0.0, "MAX": 1.0}]}*/\n'
              'void main() {\n'
              '    vec2 uv = gl_FragCoord.xy / RENDERSIZE.xy;\n'
              '    gl_FragColor = vec4(vec3(uv.x * 60.0 * Zoom), 1.0);\n'
              '}\n')

# Seven knobs: --audio must spend one slot on react and demote slot 4.
SEVEN_ISF = ('/*{"INPUTS": [%s]}*/\n'
             'void main() {\n'
             '    vec2 uv = gl_FragCoord.xy / RENDERSIZE.xy;\n'
             '    gl_FragColor = vec4(vec3((%s) / 7.0) * uv.x, 1.0);\n'
             '}\n' % (
                 ', '.join('{"NAME": "p%d", "TYPE": "float", "DEFAULT": 0.5,'
                           ' "MIN": 0, "MAX": 1}' % i for i in range(7)),
                 ' + '.join('p%d' % i for i in range(7))))

_ABSENT = object()


def run(args, cwd, stdin=None, env=None):
    return subprocess.run([sys.executable, '-m', 'vs2convert.cli'] + args,
                          cwd=cwd, capture_output=True, text=True,
                          input=stdin, env=env)


class OutputPathTests(unittest.TestCase):
    """PRD §8 design decision 2: same directory as input, .frag extension."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.src = os.path.join(self.dir, 'sample-isf.fs')
        with open(self.src, 'w') as f:
            f.write(SIMPLE_ISF)

    def test_default_output_is_beside_input_with_frag_extension(self):
        r = run(['sample-isf.fs'], self.dir)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        expected = os.path.join(self.dir, 'sample-isf.frag')
        self.assertTrue(os.path.exists(expected),
                        'expected %s; directory holds %s'
                        % (expected, os.listdir(self.dir)))
        # the input is untouched and both files sit side by side
        self.assertTrue(os.path.exists(self.src))
        self.assertEqual(sorted(os.listdir(self.dir)),
                         sorted(['sample-isf.fs', 'sample-isf.frag']))
        self.assertEqual(len(os.listdir(self.dir)), 2,
                         'exactly two files, side by side, as decided')

    def test_no_converted_prefix_in_default_name(self):
        """Regression guard: the old default was converted_<name>.frag."""
        run(['sample-isf.fs'], self.dir)
        self.assertNotIn('converted_sample-isf.frag', os.listdir(self.dir))

    def test_explicit_output_argument_wins(self):
        out = os.path.join(self.dir, 'star-VS.frag')
        r = run(['sample-isf.fs', 'star-VS.frag'], self.dir)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(os.path.exists(out))

    def test_output_directory_that_does_not_exist_is_reported(self):
        r = run(['sample-isf.fs', 'no/such/dir/out.frag'], self.dir)
        self.assertEqual(r.returncode, 4,
                         'a missing output directory is exit 4')
        self.assertIn('output directory does not exist',
                      r.stdout.lower())


class FlagTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.src = os.path.join(self.dir, 'ok.fs')
        with open(self.src, 'w') as f:
            f.write(SIMPLE_ISF)

    def test_dry_run_writes_nothing(self):
        r = run(['ok.fs', '--dry-run'], self.dir)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'ok.frag')))
        # The verdict goes to stderr so `--dry-run > out.frag` writes a valid
        # shader. It used to land on stdout, and the file began with the
        # banner instead of GLSL.
        self.assertIn('dry run', r.stderr.lower())
        self.assertNotIn('dry run', r.stdout)
        self.assertTrue(r.stdout.lstrip().startswith('/*'),
                        'stdout is not the shader: %r' % r.stdout[:80])

    def test_dry_run_decline_keeps_stdout_clean(self):
        bad = os.path.join(self.dir, 'bad.fs')
        with open(bad, 'w') as f:
            f.write('void mainImage(out vec4 f, in vec2 c){'
                    ' f = texture(iChannel0, c) * texture(iChannel1, c); }')
        r = run(['bad.fs', '--dry-run'], self.dir)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertEqual(r.stdout, '',
                         'a decline must not put anything on stdout')
        self.assertIn('github.com/andrewpmiller/vs2convert/issues/new',
                      r.stderr)

    def test_version_flag_prints_the_package_version(self):
        from vs2convert import __version__
        r = run(['--version'], self.dir)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout.strip(), 'vs2convert ' + __version__)
        self.assertEqual(len(r.stdout.strip().splitlines()), 1)

    def test_validation_is_always_on(self):
        """There is no --validate flag: every conversion is validated before
        it is reported ok, and the verdict says so."""
        r = run(['ok.fs'], self.dir)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('validated', r.stdout)

    def test_decline_exits_three_and_writes_nothing(self):
        bad = os.path.join(self.dir, 'multi.fs')
        with open(bad, 'w') as f:
            f.write('void mainImage(out vec4 f, in vec2 c){'
                    ' f = texture(iChannel0, c) * texture(iChannel1, c); }')
        r = run(['multi.fs'], self.dir)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'multi.frag')))
        self.assertIn('github.com/andrewpmiller/vs2convert/issues/new',
                      r.stdout)

    def test_force_overrides_the_suitability_decline(self):
        # engine-var-redeclaration is a limitation the user can knowingly
        # accept; the multi-channel gate below is not.
        bad = os.path.join(self.dir, 'redecl.fs')
        with open(bad, 'w') as f:
            f.write('vec2 resolution;\n'
                    'void main(){ fragColor = vec4(resolution, 0.0, 1.0); }')
        r = run(['redecl.fs', '--force'], self.dir)
        # The suitability decline is overridden; the resulting body still
        # fails the structural validator, so nothing is written.
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertNotIn('suitability/engine-var-redeclaration', r.stdout)
        self.assertIn('structural-validation', r.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'redecl.frag')))

    def test_force_does_not_collapse_distinct_channels(self):
        """VS-2 exposes one imageTex. Forcing this used to drop one channel
        and still exit 0; the output cannot be made correct."""
        bad = os.path.join(self.dir, 'multi.fs')
        with open(bad, 'w') as f:
            f.write('void mainImage(out vec4 f, in vec2 c){'
                    ' f = texture(iChannel0, c) * texture(iChannel1, c); }')
        r = run(['multi.fs', '--force'], self.dir)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn('shadertoy-multi-channel', r.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'multi.frag')))

    def test_force_refuses_a_source_with_no_entry_point(self):
        """--force accepts a limitation, not the absence of a shader.

        The fallback body has no entry point, so the output drew nothing: on
        PlainGLSL it was written and reported `validated` with exit 0; on ISF
        it died later in the validator with a misleading structural error.
        Same refusal for every format, and the flag stays useful for gates
        that a human really can accept (below).
        """
        cases = (
            ('plain.fs', 'float k = Zoom;\n'),
            ('nomain.fs', NO_ENTRY_ISF),
            ('nomain.shadertoy',
             'vec2 uv = gl_FragCoord.xy; float k = sin(iTime + uv.x);\n'),
            ('nomain.glslsandbox',
             'uniform float time;\nfloat k = sin(time);\n'),
        )
        for name, body in cases:
            with self.subTest(name=name):
                with open(os.path.join(self.dir, name), 'w') as f:
                    f.write(body)
                r = run(['--force', name], self.dir)
                # Exit 1, not 3: this gate is raised at the convert stage,
                # and cli.py maps every post-suitability decline to 1. The
                # ticket's "exit 3" would need a second entry-point check in
                # the suitability pass, which its own scope note rules out.
                self.assertEqual(r.returncode, 1, name + r.stdout + r.stderr)
                self.assertIn('missing-entry-point', r.stdout)
                out = os.path.splitext(name)[0] + '.frag'
                self.assertFalse(os.path.exists(os.path.join(self.dir, out)),
                                 '%s was written' % out)

    def test_force_cannot_launder_a_missing_entry_point(self):
        """A forceable gate must not become a back door around the entry
        point: the fallback body would draw nothing and be reported ok."""
        with open(os.path.join(self.dir, 'borked-nomain.fs'), 'w') as f:
            f.write('/*{"INPUTS": [ broken }*/\nfloat k = Zoom;\n')
        r = run(['--force', 'borked-nomain.fs'], self.dir)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn('missing-entry-point', r.stdout)
        self.assertFalse(
            os.path.exists(os.path.join(self.dir, 'borked-nomain.frag')))

    def test_force_still_overrides_a_forceable_gate(self):
        """isf-parse-failure stays forceable: adding the entry point to
        NON_FORCEABLE must not turn --force into a no-op."""
        with open(os.path.join(self.dir, 'borked.fs'), 'w') as f:
            f.write('/*{"INPUTS": [ broken }*/\n'
                    'void main() { fragColor = vec4(0.5, 0.2, 0.7, 1.0); }\n')
        r = run(['--force', 'borked.fs'], self.dir)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('FORCED past a hard conversion gate', r.stdout)
        self.assertTrue(os.path.exists(os.path.join(self.dir, 'borked.frag')))

    def test_force_with_a_real_entry_point_is_unchanged(self):
        r = run(['--force', 'ok.fs'], self.dir)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(os.path.exists(os.path.join(self.dir, 'ok.frag')))

    def test_verify_without_render_deps_fails_loudly(self):
        """--verify must never exit 0 when it could not run."""
        try:
            import moderngl  # noqa: F401
        except ImportError:
            pass
        else:
            self.skipTest('render deps present: the gate can actually run')
        r = run(['ok.fs', '--verify'], self.dir)
        self.assertEqual(r.returncode, 2,
                         'verify did not run but reported success: %s'
                         % (r.stdout + r.stderr))
        self.assertIn('not verified', r.stdout.lower())


class VerdictShapeTests(unittest.TestCase):
    """The verdict must be the last thing on stdout, and must be obvious."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.src = os.path.join(self.dir, 'ok.fs')
        with open(self.src, 'w') as f:
            f.write(SIMPLE_ISF)

    def test_success_glyph_and_name_present(self):
        r = run(['ok.fs'], self.dir)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertRegex(r.stdout, r'(✅|\[ok\])')
        self.assertIn('ok.frag', r.stdout)

    def test_ascii_mode_avoids_wide_glyphs(self):
        env = dict(os.environ, VS2_ASCII='1')
        r = run(['ok.fs'], self.dir, env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for ch in ('\u2705', '\u26a0', '\u274c'):
            self.assertNotIn(ch, r.stdout,
                             'emoji present despite VS2_ASCII=1')


class StdinTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)

    def test_stdin_requires_an_output_path(self):
        r = run(['-'], self.dir, stdin=SIMPLE_ISF)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn('OUTPUT is required', r.stderr)

    def test_stdin_converts_to_an_explicit_output(self):
        out = os.path.join(self.dir, 'from-stdin.frag')
        r = run(['-', out], self.dir, stdin=SIMPLE_ISF)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(os.path.exists(out))


class UnicodeProbeTests(unittest.TestCase):
    """supports_unicode must decide without writing to the stream it probes.

    The old probe tested encodability by writing the three glyphs into the
    caller's stream, so a writable stream with no `encoding` came back True
    with the glyphs already emitted. test_probe_writes_nothing pins it.
    """

    def test_probe_writes_nothing(self):
        from vs2convert.core import report
        s = io.StringIO()
        self.assertTrue(report.supports_unicode(s))
        self.assertEqual(s.getvalue(), '',
                         'probe wrote into the stream it was checking')


class CliInnerPathTests(unittest.TestCase):
    """The CLI's error and diagnostic branches, driven in-process.

    In-process lets a test block an import with `sys.modules[name] = None`
    against the real module, which is how the --verify degradation contract
    is forced even in an interpreter that has the render dependencies.
    """

    @classmethod
    def setUpClass(cls):
        from vs2convert import cli
        cls.cli = cli

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)

    def _run(self, argv):
        """Run cli.main() with argv. Returns (exit_code, stdout_text)."""
        out = io.StringIO()
        saved_argv = sys.argv
        sys.argv = ['vs2convert'] + argv
        try:
            with redirect_stdout(out), redirect_stderr(io.StringIO()):
                try:
                    code = self.cli.main()
                except SystemExit as e:
                    code = e.code if isinstance(e.code, int) else 0
        finally:
            sys.argv = saved_argv
        return code, out.getvalue()

    def _write(self, name, text):
        path = os.path.join(self.dir, name)
        with open(path, 'w') as f:
            f.write(text)
        return path

    # -- input / detection ------------------------------------------------

    def test_missing_input_exits_1(self):
        code, out = self._run([os.path.join(self.dir, 'nope.fs')])
        self.assertEqual(code, 1, out)
        self.assertIn('input not found', out.lower())

    def test_detector_warnings_reach_the_verdict(self):
        """Wiring test. detect_format's own warnings list is never filled
        (no `warnings.append` exists in detector.py today), so a warning is
        stubbed on the function to prove the CLI loop that surfaces detector
        warnings is live rather than dead code."""
        from vs2convert.core import detector
        real = detector.detect_format

        def with_warning(source):
            info = dict(real(source))
            info['warnings'] = list(info.get('warnings') or []) + [
                'stub warning surfacing probe']
            return info

        detector.detect_format = with_warning
        self.addCleanup(setattr, detector, 'detect_format', real)
        src = self._write('w.fs', SIMPLE_ISF)
        code, out = self._run([src])
        self.assertEqual(code, 0, out)
        self.assertIn('stub warning surfacing probe', out)

    def test_speed_warning_and_baked_step_shown(self):
        """One run, two lines: check_suitability warns about the `speed`
        parameter, and the generator's baked-input report reaches -v
        output. (The speed keyword is why it is baked, not a knob.)"""
        src = self._write(
            'spd.shadertoy',
            '/*{"parameters": [{"name": "speed", "default": 0.5}]}*/'
            'void mainImage(out vec4 f, in vec2 c){ f = vec4(c, 1.0); }')
        code, out = self._run(['-v', src])
        self.assertEqual(code, 0, out)
        self.assertIn('may be a custom speed parameter', out)
        self.assertIn('baked:', out)

    def test_surplus_isf_inputs_are_reported_by_default(self):
        """Baked inputs must be visible without -v: they are real defaults,
        not silent drops."""
        inputs = ', '.join(
            '{"NAME": "k%d", "TYPE": "float", "DEFAULT": 0.5,'
            ' "MIN": 0.0, "MAX": 1.0}' % i for i in range(9))
        used = ' + '.join('k%d' % i for i in range(9))
        src = self._write(
            'many.fs',
            '/*{"INPUTS": [%s]}*/\n'
            'void main(){ gl_FragColor = vec4(vec3(%s), 1.0); }'
            % (inputs, used))
        code, out = self._run([src])
        self.assertEqual(code, 0, out)
        self.assertIn('baked:', out)
        self.assertIn('k8', out)

    # -- pass metadata ----------------------------------------------------

    def test_missing_explicit_meta_file_exits_1(self):
        src = self._write('m.shadertoy', SHADERTOY_ONE_CHANNEL)
        code, out = self._run(['--meta',
                               os.path.join(self.dir, 'absent.json'), src])
        self.assertEqual(code, 1, out)
        self.assertIn('could not read pass metadata', out)

    def test_explicit_meta_file_is_announced(self):
        meta = os.path.join(self.dir, 'ch.json')
        with open(meta, 'w') as f:
            f.write('{"channels": {"iChannel0": {"sampler": "texture"}}}')
        src = self._write('m.shadertoy', SHADERTOY_ONE_CHANNEL)
        code, out = self._run(['-v', '--meta', meta, src])
        self.assertEqual(code, 0, out)
        self.assertIn('pass metadata from', out)

    def test_malformed_sidecar_does_not_abort_an_isf(self):
        """Pass metadata belongs to Shadertoy. Loading it for every format
        let a stray .stmeta.json fail an ISF conversion."""
        src = self._write('side.fs', SIMPLE_ISF)
        with open(src + '.stmeta.json', 'w') as f:
            f.write('not json')
        code, out = self._run([src])
        self.assertEqual(code, 0, out)

    def test_explicit_meta_is_ignored_for_isf(self):
        meta = os.path.join(self.dir, 'ch.json')
        with open(meta, 'w') as f:
            f.write('{"channels": {}}')
        src = self._write('m.fs', SIMPLE_ISF)
        code, out = self._run(['--meta', meta, src])
        self.assertEqual(code, 0, out)
        self.assertIn('ignoring --meta', out)

    # -- declines ---------------------------------------------------------

    def test_converter_gate_after_suitability_exits_1(self):
        """The multi-image ISF gate sits in the generator, PAST the
        suitability check: the verdict is exit 1 with the gate id, not the
        suitability gate's exit 3."""
        src = self._write('two-images.fs', MULTI_IMAGE_ISF)
        code, out = self._run([src, os.path.join(self.dir, 'out.frag')])
        self.assertEqual(code, 1, out)
        self.assertIn('declined', out)
        self.assertIn('isf-multiple-image-inputs', out)

    # -- unverified disclosure --------------------------------------------

    def test_unverified_channel_block_names_the_assumption(self):
        src = self._write('ch.shadertoy', SHADERTOY_ONE_CHANNEL)
        code, out = self._run([src])
        self.assertEqual(code, 0, out)
        self.assertIn('unverified: iChannel assumed to be a plain image', out)
        self.assertIn('Shadertoy channels can also be buffers', out)

    def test_dry_run_puts_the_unverified_marker_on_stdout(self):
        src = self._write('ch.shadertoy', SHADERTOY_ONE_CHANNEL)
        code, out = self._run([src, '--dry-run'])
        self.assertEqual(code, 0, out)
        self.assertIn('// UNVERIFIED:', out)

    def test_strict_exits_5_before_the_marker_would_be_written(self):
        src = self._write('ch.shadertoy', SHADERTOY_ONE_CHANNEL)
        code, out = self._run([src, '--strict'])
        self.assertEqual(code, 5, out)
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'ch.frag')))

    # -- output paths -----------------------------------------------------

    def test_refuses_to_overwrite_a_frag_input(self):
        src = self._write('keep.frag', SIMPLE_ISF)
        code, out = self._run([src])
        self.assertEqual(code, 4, out)
        self.assertIn('refusing to overwrite', out)
        with open(src) as f:
            self.assertIn('INPUTS', f.read(),
                          'the input must be untouched after the refusal')

    def test_refuses_to_overwrite_an_explicit_input_path(self):
        """`vs2convert in.fs in.fs` used to overwrite the source, exit 0."""
        src = self._write('same.fs', SIMPLE_ISF)
        code, out = self._run([src, src])
        self.assertEqual(code, 4, out)
        self.assertIn('refusing to overwrite', out)
        with open(src) as f:
            self.assertIn('INPUTS', f.read(), 'the input was overwritten')

    def test_unwritable_output_exits_4(self):
        src = self._write('ok.fs', SIMPLE_ISF)
        subdir = os.path.join(self.dir, 'adir')
        os.mkdir(subdir)
        code, out = self._run([src, subdir])
        self.assertEqual(code, 4, out)
        self.assertIn('could not write', out)

    # -- validation -------------------------------------------------------

    def test_validation_warnings_do_not_fail_the_run(self):
        src = self._write('plain.fs', NOUV_ISF)
        code, out = self._run([src])
        self.assertEqual(code, 0, out)
        self.assertIn('Missing coordinate setup', out)

    def test_gl_context_failure_is_reported_as_unavailable(self):
        """A machine whose OpenGL driver cannot create a context has not
        produced a failed shader; exit 2, like missing render deps."""
        import vs2convert.renderer.pipeline as pipeline
        real = pipeline.run_verification
        pipeline.run_verification = lambda *a, **k: {
            'passed': False,
            'errors': ['could not create a GL context: simulated'],
            'metrics': {}}
        self.addCleanup(setattr, pipeline, 'run_verification', real)
        src = self._write('gl.fs', SIMPLE_ISF)
        code, out = self._run(['--verify', src])
        self.assertEqual(code, 2, out)
        self.assertIn('OpenGL is not working', out)

    def test_verify_prints_the_measured_metrics(self):
        src = self._write('anim.fs', SIMPLE_ISF)
        code, out = self._run(['--verify', src])
        if code == 2:
            self.skipTest('render verification unavailable')
        self.assertEqual(code, 0, out)
        self.assertIn('rendered (mean', out)

    def test_decline_issue_url_keeps_the_command_line(self):
        from urllib.parse import unquote_plus
        from vs2convert.api import convert
        r = convert(
            'void mainImage(out vec4 f, in vec2 c){'
            ' f = texture(iChannel0, c) * texture(iChannel1, c); }',
            force=True)
        self.assertFalse(r.ok)
        url = self.cli._issue_url('two.fs', r, 'source',
                                  ['--force', 'two.fs', 'out.frag'])
        body = unquote_plus(url)
        self.assertIn('vs2convert --force two.fs out.frag', body)

    def test_forced_source_without_an_entry_point_is_declined(self):
        """--force only overrides forceable gates. An ISF with no main()
        cannot be made to draw anything, so the decline stands - it does not
        fall through to the validator with a misleading structural error."""
        src = self._write('nomain.fs', NO_ENTRY_ISF)
        code, out = self._run(['--force', src])
        self.assertEqual(code, 1, out)
        self.assertIn('convert/missing-entry-point', out)
        self.assertNotIn('structural-validation', out)
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'nomain.frag')))

    # -- verify: the exit routes ------------------------------------------

    def test_renderer_import_failure_exits_2_in_process(self):
        """sys.modules[..] = None raises ImportError for those names, which
        is what a missing renderer package raises - in-process, against the
        real module, wherever moderngl is installed or not."""
        key = 'vs2convert.renderer.pipeline'
        saved = sys.modules.get(key, _ABSENT)
        sys.modules[key] = None

        def restore():
            if saved is _ABSENT:
                sys.modules.pop(key, None)
            else:
                sys.modules[key] = saved

        self.addCleanup(restore)
        src = self._write('ok.fs', SIMPLE_ISF)
        code, out = self._run(['--verify', src])
        self.assertEqual(code, 2, out)
        self.assertIn('not verified', out.lower())
        self.assertNotIn('failed', out.lower())

    def test_verify_unavailable_exits_2_not_0_or_1(self):
        """moderngl blocked: run_verification reports "unavailable". That
        is a tooling problem - exit 2, disclosed - not a shader failure
        (1) and not success (0). Also the branch where pipeline.py reports
        its own missing dependency."""
        saved = sys.modules.get('moderngl', _ABSENT)
        sys.modules['moderngl'] = None

        def restore():
            if saved is _ABSENT:
                sys.modules.pop('moderngl', None)
            else:
                sys.modules['moderngl'] = saved

        self.addCleanup(restore)
        src = self._write('ok.fs', SIMPLE_ISF)
        code, out = self._run(['--verify', src])
        self.assertEqual(code, 2, out)
        self.assertIn('not verified', out.lower())
        self.assertIn('render verification unavailable', out)

    def test_static_shader_verify_failure_exits_1_with_gate_output(self):
        """The render-failure path end to end: a bright shader that ignores
        `time` is flagged frozen, _gate_lines prints the reason, and the
        run exits 1. Needs a real GL context; skipped where there is none."""
        try:
            import moderngl
            ctx = moderngl.create_standalone_context()
            ctx.release()
        except Exception as e:
            self.skipTest('no usable GL context: %s' % e)
        src = self._write('static.fs', STATIC_ISF)
        code, out = self._run(['--verify', src])
        self.assertEqual(code, 1, out)
        self.assertIn('render check failed', out)
        self.assertIn('frozen', out)

    # -- strict -----------------------------------------------------------

    def test_strict_unverified_exits_5(self):
        src = self._write('ch.shadertoy', SHADERTOY_ONE_CHANNEL)
        code, out = self._run(['--strict', src])
        self.assertEqual(code, 5, out)
        self.assertIn('UNVERIFIED under --strict', out)


class AudioPairCliTests(unittest.TestCase):
    """`--audio` writes the plain file and its audio-reactive companion."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.src = os.path.join(self.dir, 'pair.fs')
        with open(self.src, 'w') as f:
            f.write(SEVEN_ISF)

    def _manifests(self, names):
        import json
        import re
        out = []
        for name in names:
            with open(os.path.join(self.dir, name)) as f:
                text = f.read()
            block = re.search(r'/\*(.*?)\*/', text, re.S).group(1)
            out.append(json.loads(block))
        return out

    def test_writes_the_pair_in_a_temp_dir(self):
        r = run(['pair.fs', '--audio'], self.dir)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(sorted(['pair.fs', 'pair.frag', 'pair_audio.frag']),
                         sorted(os.listdir(self.dir)))
        plain, audio = self._manifests(['pair.frag', 'pair_audio.frag'])
        self.assertNotIn('react', [p['name'] for p in plain['parameters']])
        self.assertEqual(4, [p['name'] for p in audio['parameters']]
                         .index('react'))
        self.assertNotEqual(plain['uuid'], audio['uuid'])
        self.assertIn('pair.frag', r.stdout)
        self.assertIn('pair_audio.frag', r.stdout)

    def test_explicit_output_gets_an_audio_companion(self):
        r = run(['pair.fs', 'out.frag', '--audio'], self.dir)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(os.path.exists(os.path.join(self.dir, 'out.frag')))
        self.assertTrue(os.path.exists(os.path.join(self.dir, 'out_audio.frag')))

    def test_companion_cannot_overwrite_the_input(self):
        src = os.path.join(self.dir, 'foo_audio.frag')
        with open(src, 'w') as f:
            f.write(SEVEN_ISF)
        r = run(['foo_audio.frag', 'foo.frag', '--audio'], self.dir)
        self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
        self.assertIn('refusing to overwrite', r.stdout)
        with open(src) as f:
            self.assertIn('INPUTS', f.read())

    def test_audio_with_dry_run_exits_2(self):
        r = run(['pair.fs', '--audio', '--dry-run'], self.dir)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn('--audio', r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'pair.frag')))

    def test_audio_with_stdin_needs_an_explicit_output(self):
        r = run(['-', '--audio'], self.dir, stdin=SEVEN_ISF)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn('OUTPUT is required', r.stderr)

    def test_audio_options_without_audio_are_refused_not_ignored(self):
        for flag in (['--bass', '40-150'], ['--mid', '250-2000'],
                     ['--high', '4000-12000'], ['--react', 'p0=bass:1']):
            with self.subTest(flag=flag[0]):
                r = run(['pair.fs'] + flag, self.dir)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn('only applies with --audio', r.stderr)
                self.assertFalse(
                    os.path.exists(os.path.join(self.dir, 'pair.frag')))

    def test_react_needs_a_known_knob(self):
        r = run(['pair.fs', '--audio', '--react', 'nope=bass:1'], self.dir)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn('unknown knob', r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'pair.frag')))

    def test_react_needs_a_known_band(self):
        r = run(['pair.fs', '--audio', '--react', 'p0=treble:1'], self.dir)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn('unknown band', r.stderr)

    def test_band_range_must_be_ordered_and_non_negative(self):
        for value in ('150-40', '-1-40'):
            with self.subTest(value=value):
                r = run(['pair.fs', '--audio', '--bass', value], self.dir)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)

    def test_react_produces_the_requested_drive(self):
        r = run(['pair.fs', '--audio', '--react', 'p0=bass:1,mid:0.5'],
                self.dir)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        with open(os.path.join(self.dir, 'pair_audio.frag')) as f:
            text = f.read()
        self.assertIn(
            'float p0Eff = clamp(p0 + 0.25 * 1.0 * '
            '(1.0 * bassLv + 0.5 * midLv), 0.0, 1.0);', text)


if __name__ == '__main__':
    unittest.main(verbosity=2)
