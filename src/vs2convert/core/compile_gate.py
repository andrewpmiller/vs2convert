"""Emit-time GLSL compile gate.

The emitted `.frag` is wrapped with VS 2's engine declarations and compiled
with `glslangValidator` before the conversion is returned. A failure declines
the conversion with the first compiler error and its line in the emitted file.

Dialect: VS 2's sampling is GLSL ES 3.0 style, and its compiler does not expose
the legacy desktop `noise1`-`noise4` built-ins. glslang's strict
`#version 300 es` profile rejects implicit int/float arithmetic that VS 2
accepts and that the converter emits (`time * (0 + knob * (5 - 0))`), while
desktop `#version 330` exposes `noise1`-`noise4` and would false-decline a user
function named `noise3` (gpt-cosmic). The compile copy therefore uses desktop
330 with those four legacy built-in names renamed: VS 2-clean `noise3`
functions compile; source-carried constructor-arity errors still fail.
"""
import json
import os
import re
import shutil
import subprocess
import tempfile

_LEGACY_NOISE_RE = re.compile(r'\bnoise([1-4])\b')
_ERROR_RE = re.compile(r'ERROR:\s*\d+:(\d+):\s*(.*?\S)\s*$', re.M)


def _compiler():
    return (os.environ.get('VS2CONVERT_GLSLANG')
            or shutil.which('glslangValidator')
            or shutil.which('glslang'))


def _manifest_params(frag):
    """Parameter names from the leading JSON manifest, if present."""
    m = re.search(r'/\*(.*?)\*/', frag, re.DOTALL)
    if not m:
        return []
    try:
        data = json.loads(m.group(1).strip())
    except (json.JSONDecodeError, ValueError):
        return []
    if not isinstance(data, dict):
        return []
    return [p.get('name') for p in data.get('parameters', [])
            if isinstance(p, dict) and p.get('name')]


def _wrap(frag):
    """Declare VS 2's engine state above the emitted body, keeping the body's
    line numbers through `#line 1`."""
    lines = [
        '#version 330',
        'precision highp float;',
        'precision highp int;',
        'uniform vec2 resolution;',
        'uniform float time;',
        'uniform vec3 color;',
        'uniform float alpha;',
        'uniform vec2 imageResolution;',
        'uniform sampler2D imageTex;',
        'uniform sampler2D fftTex;',
        'in vec2 texCoord;',
        'out vec4 fragColor;',
    ]
    lines += ['uniform float %s;' % name for name in _manifest_params(frag)]
    lines.append('#line 1')
    body = frag.lstrip('\ufeff')
    body = _LEGACY_NOISE_RE.sub(r'vs2_user_noise\1', body)
    return '\n'.join(lines) + '\n' + body


def check_compile(frag):
    """Return (error_message, warning_message).

    `error_message` is None when the emitted GLSL compiles. `warning_message`
    is set only when no compiler is available to run the gate.
    """
    compiler = _compiler()
    if not compiler:
        return None, ('compile gate skipped: glslangValidator not found on '
                      'PATH (install glslang or set VS2CONVERT_GLSLANG)')
    path = None
    try:
        with tempfile.NamedTemporaryFile('w', suffix='.frag', delete=False,
                                         encoding='utf-8') as fh:
            fh.write(_wrap(frag))
            path = fh.name
        proc = subprocess.run(
            [compiler, '-S', 'frag', path],
            capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        return None, ('compile gate skipped: could not run %s: %s'
                      % (compiler, exc))
    finally:
        if path and os.path.exists(path):
            os.unlink(path)
    if proc.returncode == 0:
        return None, None
    out = proc.stdout + proc.stderr
    m = _ERROR_RE.search(out)
    if m:
        return ('GLSL compile error at line %s: %s'
                % (m.group(1), m.group(2)), None)
    tail = ' / '.join(out.split())[-200:]
    return ('GLSL compile failed (glslang exit %d): %s'
            % (proc.returncode, tail), None)
