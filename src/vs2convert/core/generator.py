"""
VS-2 conversion engine - transforms source shaders into complete VS-2 .frag files.

Pipeline: consume source metadata -> format-specific body transforms (scope-aware
parameter remapping, builtin renames) -> output-pattern rewrite -> precision block
-> manifest header.

Hard gates (ConversionError): MilkDrop/HLSL, bundled textures, feedback buffers /
ISF TARGET inputs, and Shadertoy shaders reading more than one distinct
iChannel (VS-2 binds one imageTex plus the engine audio sampler fftTex).

Image inputs are NOT gated. A single iChannel0 read, or an ISF
`TYPE: image` input, renames to `imageTex` per formal-spec.md, which VS-2
binds from the layer's configured image. The image is implicit: no manifest
parameter is created for it.

A channel the pass metadata declares `audio` is not an image: it is
converted against the engine's fixed `fftTex` sampler through an emitted
Shadertoy-shaped reader. Absent that metadata the imageTex path is unchanged.

Manifest knobs are injected by the VS-2 engine as uniforms; body references to
knob names are valid as-is.
"""
import re
import json
import uuid as _uuid

from .gates import NON_FORCEABLE
from .textutil import code_only, ENGINE_VARS, UNIFORM_NAME_RE

MAX_PARAMS = 7
SPEED_KEYWORDS = ('speed', 'rate', 'frequency', 'freq')

# Longest UNVERIFIED marker body written into a .frag, before the trailing
# "...". The terminal keeps the full paragraph; the file gets the fact and
# the subject.
_UNVERIFIED_MARKER_MAX = 100

GLSL_TYPES = ('float', 'vec2', 'vec3', 'vec4', 'int', 'bool',
              'mat2', 'mat3', 'mat4')

MANIFEST_BLOCK_RE = re.compile(r'/\*(.*?)\*/', re.DOTALL)
UNIFORM_DECL_RE = re.compile(
    r'^[ \t]*uniform\b[^;]*;', re.MULTILINE | re.DOTALL)
PRECISION_RE = re.compile(r'#ifdef\s+GL_ES')
# One literal, so the block we prepend and the block we search for cannot drift.
_PRECISION_HEADER = "#ifdef GL_ES\nprecision highp float;\n#endif\n\n"


class ConversionError(Exception):
    """Fatal: source cannot be converted automatically.

    `gate` is a stable id from core.gates.GATES (or None for a bare format
    complaint). The public API turns it into a structured Rejection; it is
    set at the raise site so no message-to-id table has to be maintained.
    """

    def __init__(self, message: str, gate: str = None):
        super().__init__(message)
        self.gate = gate


def _fmt_num(v) -> str:
    """GLSL-safe float literal."""
    f = float(v)
    s = f"{f:.6g}"
    if '.' not in s and 'e' not in s and 'E' not in s:
        s += '.0'
    return s


def _snake(name: str) -> str:
    s = re.sub(r'[^a-zA-Z0-9_]', '_', name)
    s = re.sub(r'([a-z0-9])([A-Z])', r'\1_\2', s)
    s = s.lower()
    s = re.sub(r'_+', '_', s).strip('_')
    if not s:
        s = 'param'
    if s[0].isdigit():
        s = '_' + s
    return s


def _referenced(name: str, code: str) -> bool:
    r"""True when `name` is an identifier in `code`, which must already have
    comments and string literals stripped (`code_only`). A declared knob the
    body never reads is a dead slider; the external validator rejects it, so
    the knob is dropped with a warning.

    The `(?<!\w.)` guard is the one the mouse-axis and rename passes use: a
    knob named `x` must not be "referenced" by `uv.x`."""
    return bool(re.search(r'(?<![\w.])' + re.escape(name) + r'\b', code))


def _find_manifest_params(source: str) -> dict:
    """Extract {name: {default, min, max}} from a /* {json} */ manifest block."""
    for block in MANIFEST_BLOCK_RE.findall(source):
        try:
            data = json.loads(block.strip())
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(data, dict) and 'parameters' in data:
            out = {}
            for p in data.get('parameters', []):
                if isinstance(p, dict) and p.get('name'):
                    out[p['name']] = {
                        'default': p.get('default', 0.5),
                        'min': p.get('min', 0.0),
                        'max': p.get('max', 1.0),
                    }
            return out
    return {}


def _strip_uniforms(source: str) -> str:
    """Remove uniform declarations (engine/manifest inject these)."""
    return UNIFORM_DECL_RE.sub('', source)


def _strip_consumed_manifests(source: str) -> str:
    """Remove comment blocks that parsed as JSON metadata (manifest/ISF INPUTS)."""
    def _keep(m):
        try:
            data = json.loads(m.group(1).strip())
        except (json.JSONDecodeError, ValueError):
            return m.group(0)
        if isinstance(data, dict) and ('parameters' in data or 'INPUTS' in data):
            return ''
        return m.group(0)
    return MANIFEST_BLOCK_RE.sub(_keep, source)


def _ensure_precision(source: str) -> str:
    if PRECISION_RE.search(source):
        return source
    return _PRECISION_HEADER + source


def _insert_after_precision(body: str, text: str) -> str:
    """Insert global-scope text after the precision block.

    GLSL requires a function to be declared before it is called, so the
    sound reader must precede main(). The precision statement must precede
    any float declaration, so it stays first.
    """
    header = _PRECISION_HEADER
    if body.startswith(header):
        return header + text + body[len(header):]
    # A source may carry its own block behind a comment; prepending `text`
    # there put `const float` ahead of `precision` and would not compile.
    m = PRECISION_RE.search(body)
    if m:
        end = body.find('#endif', m.start())
        if end != -1:
            end = body.find('\n', end)
            end = len(body) if end == -1 else end + 1
            return body[:end] + text + body[end:]
    return text + body


def _enclosing_block(src: str, pos: int):
    """Innermost {...} block containing pos. Returns (start, end) or None.
    When the block is a function body, the range is extended back over the
    signature so parameter declarations fall inside it.

    Braces inside comments and string literals are ignored: a `}` in a
    comment used to inflate the backward depth count and return a span one
    character past the real closing brace.
    """
    src = code_only(src)
    depth = 0
    open_pos = None
    for i in range(pos, -1, -1):
        c = src[i]
        if c == '}':
            depth += 1
        elif c == '{':
            if depth == 0:
                open_pos = i
                break
            depth -= 1
    if open_pos is None:
        return None
    depth = 0
    close_pos = None
    for j in range(open_pos, len(src)):
        if src[j] == '{':
            depth += 1
        elif src[j] == '}':
            depth -= 1
            if depth == 0:
                close_pos = j + 1
                break
    if close_pos is None:
        return None
    k = open_pos - 1
    while k >= 0 and src[k] in ' \t\n\r':
        k -= 1
    if k >= 0 and src[k] == ')':
        pdepth = 0
        for i in range(k, -1, -1):
            if src[i] == ')':
                pdepth += 1
            elif src[i] == '(':
                pdepth -= 1
                if pdepth == 0:
                    m = i
                    while m >= 0 and (src[m].isalnum() or src[m] in '_'):
                        m -= 1
                    return (m + 1, close_pos)
    return (open_pos, close_pos)


def _replace_scoped(src: str, name: str, plain: str, wrapped: str,
                    guard: bool = False) -> str:
    """Replace `name` refs: plain inside blocks that declare it (local scope,
    e.g. function parameters), wrapped everywhere else (global/knob reference).

    `guard` adds the `(?<![\\w.])` exclusion used by `_referenced`, so a knob
    named `x` never rewrites the x in `uv.x` (ticket 07's drive pass).
    Existing callers leave it off, keeping their output byte-identical.
    """
    prefix = r'(?<![\w.])' if guard else ''
    ref_re = prefix + r'\b' + re.escape(name) + r'\b'
    decl_re = re.compile(
        r'\b(?:' + '|'.join(GLSL_TYPES) + r')\s+' + re.escape(name) + r'\b')
    decls = list(decl_re.finditer(src))
    if not decls:
        return re.sub(ref_re, wrapped, src)

    plain_ranges = []
    for d in decls:
        blk = _enclosing_block(src, d.start())
        if blk:
            plain_ranges.append(blk)
        else:
            # global-scope declaration: entire file is plain for this name
            return re.sub(ref_re, plain, src)
    plain_ranges.sort()

    out = []
    idx = 0
    for m in re.finditer(ref_re, src):
        if m.start() < idx:
            continue
        in_plain = any(s <= m.start() < e for s, e in plain_ranges)
        out.append(src[idx:m.start()])
        out.append(plain if in_plain else wrapped)
        idx = m.end()
    out.append(src[idx:])
    return ''.join(out)


def _rewrite_output(source: str) -> str:
    """Replace the final fragColor/gl_FragColor = vec4(...) assignment with the
    VS-2 coloredPixels pattern. Paren-depth aware (handles nested commas)."""
    pat = re.compile(r'\b(fragColor|gl_FragColor)\s*=\s*vec4\s*\(')
    matches = list(pat.finditer(source))
    if not matches:
        return source
    # KNOWN LIMITATION (2026-09-25, deliberately left unfixed - see PRD 14).
    # Only the LAST fragColor assignment is rewritten. A shader that sets its
    # output inside an if/else chain therefore gets the VS-2 transparency
    # convention on one branch and not the others, so the screen shows a seam
    # where alpha behaviour changes mid-frame. Raw `fragColor = vec4(...)` is
    # still valid GLSL, so this is cosmetic, NOT a compile failure.
    #
    # Evidence: 0 of the 79 shipped shaders branch on output, and all 15
    # VS-2-native shaders (12 factory + 3 image-input) have exactly ONE
    # assignment - so nothing currently exercises it.
    #
    # The fix is NOT to rewrite each branch independently (that is what
    # produces the seam). It is to hoist the branch outputs into temporaries
    # and emit ONE final assignment, matching the native convention:
    #     vec3 vs2Final; float vs2Alpha;
    #     if (...) { vs2Final = ...; vs2Alpha = ...; } else { ... }
    #     { ...one output pattern, applied uniformly... }
    # That is a real GLSL transform, not a regex, and it needs a branched
    # shader checked in VS-2 before it can be trusted.
    m = matches[-1]
    open_idx = m.end() - 1
    depth = 0
    close_idx = None
    for i in range(open_idx, len(source)):
        if source[i] == '(':
            depth += 1
        elif source[i] == ')':
            depth -= 1
            if depth == 0:
                close_idx = i
                break
    if close_idx is None:
        return source
    inner = source[open_idx + 1:close_idx]
    args, cur, d = [], '', 0
    for ch in inner:
        if ch == '(':
            d += 1
        elif ch == ')':
            d -= 1
        if ch == ',' and d == 0:
            args.append(cur)
            cur = ''
        else:
            cur += ch
    args.append(cur)
    args = [a.strip() for a in args]
    # The match regex only ever matches a `vec4(` call. Every valid shape:
    #   vec4(r,g,b,a)      4 args
    #   vec4(vec2,g,b)     3 args
    #   vec4(rgb, a)       2 args
    #   vec4(v)            1 arg
    # A three-arg vec4 whose first argument is a vec2 needs vec3(v2, g),
    # not vec3(v2, g, b) - the old code emitted four components and produced
    # GLSL that did not compile (found 2026-10-20: fragColor = vec4(uv, .5, 1)).
    vec2_names = set(re.findall(r'\bvec2\s+([A-Za-z_]\w*)', source))

    def is_vec2(text):
        return (text.startswith('vec2(') or text in vec2_names
                or bool(re.search(r'\.(?:xy|rg|st)$', text)))

    if len(args) == 4:
        expr = f"vec3({args[0]}, {args[1]}, {args[2]})"
    elif len(args) == 3 and is_vec2(args[0]):
        expr = f"vec3({args[0]}, {args[1]})"
    elif len(args) == 2 and not is_vec2(args[0]):
        expr = args[0]
    elif len(args) == 1:
        expr = f"({args[0]}).rgb"
    else:
        return source  # ambiguous shape; leave it rather than corrupt it
    end = close_idx + 1
    while end < len(source) and source[end] in ' \t':
        end += 1
    if end < len(source) and source[end] == ';':
        end += 1
    # Two different transparency conventions, and picking the wrong one is
    # invisible to every structural check.
    #
    #   PROCEDURAL (no image sampling): alpha = how BRIGHT the pixel is.
    #     float coloredPixels = dot(clamp(vs2Final,0,1), vec3(1.0));
    #     fragColor = vec4(vs2Final * color.rgb, alpha * coloredPixels);
    #
    #   IMAGE-INPUT (samples imageTex): alpha = the IMAGE'S OWN alpha.
    #     fragColor = vec4(vs2Final * color.rgb, srcAlpha * alpha);
    #   Confirmed against all three authoritative references in
    #   factory-references/VS2-image-input/ (texture-glitch:162,
    #   texture-kaleidoscope:95, texture-ripple:85) - all use col.a, never
    #   coloredPixels.
    #
    # Using the procedural pattern on an image shader makes alpha ~1.0
    # wherever the sampled image is bright, so the shader renders as a solid
    # full-bleed rectangle and ignores the image's own transparency. A real
    # Shadertoy glitch does `texture(iChannel0, uv * 0.5)`, averaging the same
    # half-image 20 times, so it is bright almost everywhere.
    if _samples_image(source):
        # Recover the source's own alpha, which is the whole point of the
        # image pattern. `vec4(rgb, a)` arrives as 2 args and `vec4(r,g,b,a)`
        # as 4; `vec3(rgb)` has none. Picking wrong silently drops the alpha,
        # which is how a first attempt produced `1.0 * alpha` for a shader
        # whose alpha came from `sum.a`.
        if len(args) == 4:
            alpha_expr = args[3]
        elif len(args) == 3:
            alpha_expr = args[2]
        elif len(args) == 2:
            alpha_expr = args[1]
        elif len(args) == 1:
            alpha_expr = "(%s).a" % args[0]
        else:
            return source  # ambiguous shape; leave it rather than guess
        replacement = ("{\n"
                       "    vec3 vs2Final = " + expr + ";\n"
                       "    fragColor = vec4(vs2Final * color.rgb, "
                       + alpha_expr + " * alpha);\n"
                       "}")
    else:
        replacement = (
            "{\n"
            "    vec3 vs2Final = " + expr + ";\n"
            "    float coloredPixels = dot(clamp(vs2Final, 0.0, 1.0), vec3(1.0));\n"
            "    fragColor = vec4(vs2Final * color.rgb, alpha * coloredPixels);\n"
            "}")
    return source[:m.start()] + replacement + source[end:]


def _samples_image(body: str) -> bool:
    """True if the body reads VS-2's image sampler.

    Matches `texture(imageTex, ...)`, `textureLod`, and the ISF accessors
    after they have been rewritten. Comments are ignored: a shader whose
    comment says "samples imageTex" is still procedural.
    """
    code = code_only(body)
    return bool(re.search(r'\btexture\w*\s*\(\s*imageTex\b', code)
                or re.search(r'\bimageTex\s*[,)]', code))


def _rename_shadowed_engine_vars(source: str) -> str:
    """Rename local declarations that shadow an engine uniform, keeping the
    initializer's reference to the engine value intact.

    Every engine uniform is in scope, not just `color`/`alpha`.

    A real case: Shadertoy
        float time = mod(iTime*100.0, 32.0)/110.0;
    becomes, after the iTime->time rename,
        float time = mod(time*100.0, 32.0)/110.0;
    which initialises `time` from itself. The shader still compiles and
    renders - it simply stops animating. Structural validation cannot see
    that; the render gate's motion check is what catches it.

    The fix renames the LOCAL to `srcTime` and leaves the engine `time` on
    the right-hand side, so the source's own arithmetic is preserved and the
    engine uniform stays reachable.
    """
    lines = source.split('\n')
    # Byte offset of each line start, so a declaration can be located in the
    # whole source and its enclosing block resolved.
    starts = [0]
    for line in lines[:-1]:
        starts.append(starts[-1] + len(line) + 1)
    type_alt = '|'.join(GLSL_TYPES)
    for var in sorted(ENGINE_VARS):
        decl = re.compile(
            r'^(\s*)(' + type_alt + r')\s+' + var + r'\s*=\s*(.*)$')
        # Rename ONLY when a real shadowing declaration exists. Renaming
        # unconditionally would rewrite every legitimate engine reference,
        # including the `imageTex` the iChannel rename just produced.
        decl_lines = [i for i, l in enumerate(lines) if decl.match(l)]
        if not decl_lines:
            continue
        renamed = 'src' + var[0].upper() + var[1:]
        # A shadowing declaration only shadows INSIDE its own block. Renaming
        # file-wide rewrote the engine uniform inside functions that never
        # declared the name: Jazz_Universe's `volumetricFog` reads the engine
        # `time`, received `srcTime`, and the GLSL did not compile. A
        # top-level declaration (no enclosing block) shadows everywhere.
        scopes = [_enclosing_block(source, starts[i]) or (0, len(source))
                  for i in decl_lines]
        for i, line in enumerate(lines):
            m = decl.match(line)
            if m:
                # Declaration: rename the declared name, keep the init as-is.
                lines[i] = '%s%s %s = %s' % (m.group(1), m.group(2),
                                             renamed, m.group(3))
            elif any(s <= starts[i] < e for s, e in scopes):
                lines[i] = re.sub(r'\b' + var + r'\b', renamed, line)
    return '\n'.join(lines)


def _coalesce_frag_color_writes(body: str) -> str:
    """Fold `fragColor.a = X; fragColor.rgb = Y;` into one `fragColor = ...`.

    Some sources - a real Shadertoy glitch among them - write the output in
    two component assignments. That is equivalent GLSL, but the external
    validator requires a single `fragColor =` (validate_shader.py:156) and
    every golden VS-2 shader uses one. Left split, a correct conversion
    reports as a hard error.
    """
    if re.search(r'\bfragColor\s*=', body) and not re.search(
            r'\bfragColor\s*\.\s*[argb]\w*\s*=', body):
        return body
    lines = body.split('\n')
    out, i = [], 0
    while i < len(lines):
        m = re.match(r'^(\s*)fragColor\.(\w+)\s*=\s*(.+?);\s*$', lines[i])
        if not m:
            out.append(lines[i])
            i += 1
            continue
        indent, comp, expr = m.group(1), m.group(2), m.group(3)
        comps = {}
        # Gather consecutive component writes in any order.
        j = i
        while j < len(lines):
            m2 = re.match(r'^(\s*)fragColor\.(\w+)\s*=\s*(.+?);\s*$',
                          lines[j])
            if not m2 or m2.group(1) != indent:
                break
            comps[m2.group(2)] = m2.group(3)
            j += 1
        if set(comps) <= {'rgb', 'a'} and 'rgb' in comps:
            alpha = comps.get('a', '1.0')
            out.append('%sfragColor = vec4(%s, %s);' % (indent, comps['rgb'],
                                                       alpha))
            i = j
        else:
            out.append(lines[i])
            i += 1
    return '\n'.join(out)


def _rewrite_audio_samples(body: str) -> str:
    """Shadertoy sound sample -> stAudioTex, over the shapes the corpus uses.

    texture/textureLod keep only the uv (a bias or lod has no meaning for a
    synthesised spectrum row). texelFetch maps a 512-wide row to the same
    texture: y == 0 is the spectrum row, any other row the waveform, matching
    the reference converter. A shape this does not cover is left alone; the
    caller declines on a remaining iChannel identifier rather than letting the
    imageTex rename sample the wrong texture.
    """
    pat = re.compile(
        r'\b(texture|textureLod|texelFetch)\s*\(\s*iChannel[0-3]\b')
    out, i, n = [], 0, len(body)
    while i < n:
        m = pat.search(body, i)
        if not m:
            out.append(body[i:])
            break
        out.append(body[i:m.start()])
        open_idx = body.index('(', m.start())
        depth, close_idx = 0, None
        for j in range(open_idx, n):
            if body[j] == '(':
                depth += 1
            elif body[j] == ')':
                depth -= 1
                if depth == 0:
                    close_idx = j
                    break
        if close_idx is None:
            out.append(body[m.start():])
            break
        inner = body[open_idx + 1:close_idx]
        args, cur, d = [], '', 0
        for ch in inner:
            if ch == '(':
                d += 1
            elif ch == ')':
                d -= 1
            if ch == ',' and d == 0:
                args.append(cur)
                cur = ''
            else:
                cur += ch
        args.append(cur)
        args = [a.strip() for a in args]
        uv = args[1] if len(args) > 1 and args[1] else 'texCoord'
        if m.group(1) == 'texelFetch':
            out.append('stAudioTex(vec2((float(%s.x) + 0.5) / 512.0, '
                       '%s.y == 0 ? 0.25 : 0.75))' % (uv, uv))
        else:
            out.append('stAudioTex(%s)' % uv)
        i = close_idx + 1
    return ''.join(out)


def _flip_image_sample_v(body: str) -> str:
    """`texture(iChannel0, uv)` -> `texture(imageTex, vec2(uv.x, 1.0 - uv.y))`.

    Single left-to-right pass, depth-aware, so nested calls and extra
    arguments (Shadertoy allows a bias third arg) survive intact.
    """
    out = []
    i = 0
    n = len(body)
    while i < n:
        m = re.compile(r'\btexture\s*\(\s*iChannel[0-3]\b').search(body, i)
        if not m:
            out.append(body[i:])
            break
        out.append(body[i:m.start()])
        open_idx = body.index('(', m.start())
        depth, close_idx = 0, None
        for j in range(open_idx, n):
            if body[j] == '(':
                depth += 1
            elif body[j] == ')':
                depth -= 1
                if depth == 0:
                    close_idx = j
                    break
        if close_idx is None:
            out.append(body[m.start():])
            break
        inner = body[open_idx + 1:close_idx]
        args, cur, d = [], '', 0
        for ch in inner:
            if ch == '(':
                d += 1
            elif ch == ')':
                d -= 1
            if ch == ',' and d == 0:
                args.append(cur)
                cur = ''
            else:
                cur += ch
        args.append(cur)
        # args[0] is the SAMPLER (iChannel0); the uv is args[1]. Taking
        # args[0] produced texture(imageTex, vec2((imageTex).x, ...)).
        uv = args[1].strip() if len(args) > 1 and args[1].strip() else 'texCoord'
        rest = ', '.join(a.strip() for a in args[2:])
        new_inner = 'imageTex, vec2((%s).x, 1.0 - (%s).y)' % (uv, uv)
        if rest:
            new_inner += ', ' + rest
        out.append('texture(' + new_inner + ')')
        i = close_idx + 1
    return ''.join(out)


def _build_manifest(params: list, shader_name: str) -> tuple:
    """params: [{'name': ..., 'default': ...}] already sanitized and clamped.

    Returns (header, manifest): the serialised comment written to the .frag
    and the same data as a dict, so callers need not re-parse it.
    """
    manifest = {
        "author": "VS-2 Convert",
        "color": "#ffffff",
        "movement": True,
        "parameters": [
            {"default": round(float(p['default']), 4), "name": p['name']}
            for p in params[:MAX_PARAMS]
        ],
        "url": "",
        "uuid": str(_uuid.uuid4()),
    }
    return "/*\n" + json.dumps(manifest, indent=4) + "\n*/\n\n", manifest


# ---------------------------------------------------------------------------
# paired audio output (ticket 07)
# ---------------------------------------------------------------------------

_REACT = {'name': 'react', 'default': 0.5}
_AUDIO_MOVEMENT = (
    '// movement: true animates on the time term alone; the audio bands are a\n'
    '// second, optional source, so the shader still moves with no sound.')


def _main_span(src: str):
    """(offset just past main's opening brace, offset of its closing brace)."""
    # Scan the comment-blanked copy: a source can carry a comment between the
    # signature and `{` (`void main() // Replaced mainImage with main`), and a
    # comment there made the brace search miss and drop the drive.
    code = code_only(src)          # same length as src
    m = re.search(r'\bvoid\s+main\s*\([^)]*\)\s*\{', code)
    if not m:
        return None
    depth = 1
    for i in range(m.end(), len(code)):
        if code[i] == '{':
            depth += 1
        elif code[i] == '}':
            depth -= 1
            if depth == 0:
                return (m.end(), i)
    return None


def _insert_at_main_top(body: str, text: str) -> str:
    span = _main_span(body)
    if span is None:
        return body
    pos = span[0]
    if pos < len(body) and body[pos] == '\n':
        pos += 1
    return body[:pos] + text + '\n' + body[pos:]


def _audio_variant(body: str, params: list, ranges: dict, warnings: list,
                   options: dict) -> tuple:
    """Return (audio_body, audio_params) for the companion `.frag`.

    Our own demotion rule, because the reference is not uniform (21 of its 22
    pairs demote index 4; lissajous demotes `angle` at index 1):
      react position = min(4, len(params));
      exactly 7 params -> the parameter at index 4 is demoted to <NAME>_BASE;
      fewer than 7    -> nothing is demoted.
    """
    from .audio import (BandSpec, render_band_function, render_band_levels,
                        render_band_ranges, render_hz_to_x, render_knob_drive)

    options = options or {}
    bands = options.get('bands') or BandSpec()
    # A declared sound channel now carries `react` in its own params (ticket
    # 01). This builder owns the companion's react slot and its demotion rule,
    # so remove the source's before choosing where react sits.
    params = [dict(p) for p in params if p['name'] != 'react']
    n = len(params)

    if n >= MAX_PARAMS:
        demoted = params[4]['name']
        audio_params = params[:4] + [dict(_REACT)] + params[5:]
    else:
        demoted = None
        pos = min(4, n)
        audio_params = params[:pos] + [dict(_REACT)] + params[pos:]

    constants = []
    if demoted:
        lo, hi = ranges.get(demoted, (0.0, 1.0))
        default = next(p['default'] for p in params
                       if p['name'] == demoted)
        real = lo + float(default) * (hi - lo)
        const = demoted.upper() + '_BASE'
        if demoted in ranges:
            # ISF: the body reads the existing `(lo + knob * (hi - lo))` wrap,
            # so replace the whole wrap with the constant in source units.
            wrap = '(%s + %s * (%s - %s))' % (
                '%.6g' % lo, demoted, '%.6g' % hi, '%.6g' % lo)
            body = body.replace(wrap, const)
        else:
            body = _replace_scoped(body, demoted, demoted, const, guard=True)
        constants.append('const float %s = %s;' % (const, _fmt_num(real)))

    shared = [p['name'] for p in params]
    drives = options.get('drives')
    if drives is None:
        drives = [(shared[0], 1.0, 0.0, 0.0)] if shared else []
        if not shared:
            warnings.append(
                "audio pair: no knob to drive (the source declares no "
                "parameters); only react was added")
    drives_out = []
    global_knobs = []
    for knob, bass, mid, high in drives:
        bass, mid, high = float(bass), float(mid), float(high)
        if not (bass or mid or high):
            continue
        if knob == demoted:
            warnings.append(
                "audio pair: drive for '%s' dropped: it was demoted to %s_BASE "
                "in the audio file" % (knob, knob.upper()))
            continue
        if knob not in shared:
            warnings.append(
                "audio pair: drive for '%s' dropped: not a knob in the "
                "converted manifest" % knob)
            continue
        # The band levels are main-local. A knob read in a helper cannot see
        # them, so `Eff` is declared globally and assigned at the top of main;
        # the helper reads the global.
        span = _main_span(body)
        if span is None:
            warnings.append(
                "audio pair: drive for '%s' dropped: no main() to insert the "
                "band levels into" % knob)
            continue
        refs = [m.start() for m in re.finditer(
            r'(?<![\w.])' + re.escape(knob) + r'\b', code_only(body))]
        if any(not (span[0] <= i < span[1]) for i in refs):
            global_knobs.append(knob)
        body = _replace_scoped(body, knob, knob, knob + 'Eff', guard=True)
        drives_out.append((knob, bass, mid, high))

    # One hoisted read per band, then the driven knobs, at the top of main().
    # With nothing driven, no band is read: 12 unused fftTex fetches would be
    # dead work in the emitted shader.
    lines = list(render_band_levels(bands)) if drives_out else []
    if drives_out:
        lines.append('')
        for knob, bass, mid, high in drives_out:
            # render_knob_drive's 0..1 range is the knob position; the ISF wrap
            # already maps that into the source range, so no min/max is emitted.
            # A knob read outside main() is assigned, not declared, into the
            # global below.
            decl = '' if knob in global_knobs else 'float '
            lines.append(decl + render_knob_drive(
                knob + 'Eff', knob, 0.0, 1.0, bass, mid, high))
    if lines:
        body = _insert_at_main_top(body, '\n'.join(lines))

    if drives_out:
        # The Shadertoy audio reader already emitted hzToX (and the measured
        # constants) for a declared sound channel; emitting them again is a
        # GLSL redeclaration. band() must still follow hzToX's declaration.
        globals_text = [_AUDIO_MOVEMENT] + list(render_band_ranges(bands))
        if 'float hzToX(float hz)' not in body:
            globals_text += list(render_hz_to_x(bands))
        globals_text += [''] + list(render_band_function())
    else:
        globals_text = [_AUDIO_MOVEMENT]
    if global_knobs:
        # Declared here, assigned at the top of main(); a helper that reads
        # the knob must see a global.
        globals_text += [''] + ['float %sEff;' % knob for knob in global_knobs]
    if constants:
        globals_text += [''] + constants

    axis = re.search(r'float hzToX\(float hz\)\s*\{[^}]*\}', body)
    if axis and drives_out and 'float stAudioLevel' in body:
        # hzToX is already in the body (declared sound channel): insert after
        # it, so band() is declared after the function it calls.
        body = (body[:axis.end()] + '\n\n' + '\n'.join(globals_text) + '\n'
                + body[axis.end():])
    else:
        body = _insert_after_precision(body, '\n'.join(globals_text) + '\n\n')

    return body, audio_params



# ---------------------------------------------------------------------------
# format-specific body transforms
# ---------------------------------------------------------------------------

def _params_from(raw_params: dict, body: str, report: dict) -> tuple:
    """Normalise candidate parameters into manifest entries.

    Shared by the Shadertoy and GLSLSandbox paths: snake_case, engine-name
    collisions, the 0..1 clamp, speed baking (rule 4), the dead-knob drop, and
    the body renames the snake_case needs. The caller supplies the default:
    a manifest states one, a GLSLSandbox uniform does not.
    """
    params = []
    seen = set()
    renames = {}
    for name, info in raw_params.items():
        clean = _snake(name)
        # two source names can snake-case onto one (fooBar and foo_bar both
        # become foo_bar) and the external validator rejects duplicate
        # manifest names, so a collision gets an _amt suffix, as on the ISF
        # path. test_engine.SnakeCaseCollisionTests.
        while clean in seen or clean in ENGINE_VARS:
            clean += '_amt'
        seen.add(clean)
        default = min(1.0, max(0.0, float(info['default'])))
        if any(kw in clean for kw in SPEED_KEYWORDS):
            body = re.sub(r'\b' + re.escape(name) + r'\b',
                          _fmt_num(info['default']), body)
            report['baked'].append(
                f"{name} -> {_fmt_num(info['default'])} (speed baked per rule 4)")
            continue
        if not _referenced(name, code_only(body)):
            report['warnings'].append(
                f"param '{name}' dropped: not referenced in the shader body "
                "(dead knob)")
            continue
        if default != float(info['default']):
            report['warnings'].append(
                f"param '{clean}': default {info['default']} clamped to "
                f"{default} (knob range 0..1)")
        if clean != name:
            renames[name] = clean
        params.append({'name': clean, 'default': default})
    if renames:
        # one pass over every rename: per-name subs in sequence let a later
        # rename re-rename an earlier one's references (fooBar -> foo_bar,
        # then foo_bar -> foo_bar_amt, would clobber the first knob's uses).
        # test_engine.SnakeCaseCollisionTests.
        body = re.sub(r'\b(?:%s)\b' % '|'.join(re.escape(n) for n in renames),
                      lambda m: renames[m.group(0)], body)
    return body, params


def _convert_shadertoy(source: str, report: dict, meta: dict = None,
                       audio: bool = True) -> tuple:
    """Returns (body, manifest_params).

    `audio=True` reads a channel the metadata declares `audio` from the
    engine's fftTex, and the body gains a `react` knob (default 1.0) that
    scales the read to silence at 0; `audio=False` emits the same reader with
    the reference's plain made-up spectrum, so a preview still animates.
    """
    raw_params = _find_manifest_params(source)
    # iMouse axes become manifest params; collected here and merged below,
    # because the Shadertoy path builds `params` after the body rewrite.
    mouse_axes = []
    if not raw_params:
        for m in re.finditer(
                r'uniform\s+(float|vec2|vec3|vec4)\s+(\w+)\s*;', source):
            raw_params[m.group(2)] = {'default': 0.5, 'min': 0.0, 'max': 1.0}

    body = _strip_uniforms(source)
    body = _strip_consumed_manifests(body)

    # formal-spec.md: `iChannel0..3` maps to `imageTex`. VS-2 binds the
    # layer's configured image there, and ignores a configured image for
    # shaders that do not sample it. So a single-channel read is an ordinary
    # image-input shader, not something to refuse. A channel the metadata
    # declares `audio` is different: it reads the engine's fftTex through the
    # Shadertoy-shaped stAudioTex reader instead.
    _channels = sorted(set(re.findall(r'\biChannel([0-3])\b', body)))
    _chan_meta = sorted(set(re.findall(r'\biChannel(?:Resolution|Time)\b', body)))
    _audio_reader = False
    if len(_channels) > 1:
        raise ConversionError(
            "reads %d distinct iChannels (iChannel%s): VS-2 binds one "
            "imageTex and one fixed audio sampler (fftTex), so the channels "
            "cannot be preserved. Convert by hand"
            % (len(_channels), ''.join(_channels)), gate='shadertoy-multi-channel')
    if _channels:
        # SAFETY: a Shadertoy iChannel is a binding SLOT, not a known image.
        # Per Shadertoy's own model it may hold a texture, a feedback buffer,
        # a cubemap, a video source, keyboard data, or an audio input, and
        # "iChannel0 does not always mean the main texture" - it means whatever
        # the pass configuration attached to slot 0. The pass configuration
        # lives on the Shadertoy page, not in the .txt, so from source alone
        # we cannot know. Mapping an unknown slot onto imageTex is therefore
        # a GUESS, and a wrong guess produces a shader that
        # renders but is not the original.
        #
        # So: the conversion is allowed to proceed, because refusing every
        # channel shader would block the common and legitimate case of a
        # single user-supplied image, but the uncertainty is stated loudly and
        # the output is marked so it cannot be mistaken for a verified
        # conversion. See gates.py:shadertoy-channel-uncertainty.
        _slot = _channels[0]
        # If the user supplied pass metadata, we no longer have to guess.
        from .shadertoy_meta import resolve_channels
        _status, _notes = resolve_channels(meta, _channels)
        if _status == 'confirmed':
            for _n in _notes:
                report['warnings'].append('confirmed: ' + _n)
            report['warnings'].append(
                "iChannel%s verified from the supplied pass metadata as an "
                "ordinary image; mapped to VS-2's imageTex." % _slot)
        elif _status == 'unrepresentable':
            raise ConversionError(
                "cannot be mapped to VS-2: %s. Convert it by hand"
                % ('; '.join(_notes) or 'unrepresentable sampler'),
                gate='shadertoy-unrepresentable-channel')
        elif _status == 'audio':
            for _n in _notes:
                report['warnings'].append('audio: ' + _n)
            report['warnings'].append(
                "iChannel%s is audio: converted against VS-2's fixed audio "
                "sampler fftTex. The spectrum row is real; the waveform row "
                "is an approximation (VS 2 supplies none)." % _slot)
            body = _rewrite_audio_samples(body)
            _left = re.search(r'\biChannel[0-3]\b', code_only(body))
            if _left:
                raise ConversionError(
                    "a channel declared `audio` is used in a sample shape the "
                    "converter does not handle (%s): refusing rather than "
                    "letting the imageTex rename sample the wrong texture. "
                    "Convert by hand" % _left.group(0),
                    gate='shadertoy-audio-sample-shape')
            _audio_reader = True
        else:
            report['warnings'].append(
                "UNVERIFIED: iChannel%s is a Shadertoy binding slot, not a "
                "guaranteed image - it may be a feedback buffer, cubemap or "
                "video. Mapped to VS-2's imageTex, which binds the "
                "image set on the layer. If it is a sound channel, declare it "
                "as audio in the pass metadata to read fftTex instead. Supply "
                "pass metadata to confirm (see "
                "core/shadertoy_meta.py), or check the Shadertoy page's pass "
                "settings by hand." % _slot)
            for _n in _notes:
                report['warnings'].append('meta: ' + _n)
        if _chan_meta:
            report['warnings'].append(
                "iChannelResolution/iChannelTime referenced: these describe "
                "the bound slot and have no VS-2 equivalent. Any scaling or "
                "sync built on them is not preserved.")
        # Y ORIENTATION. Shadertoy and VS-2 disagree about which way image V
        # runs, so a Shadertoy image shader converted verbatim renders its
        # image upside down in VS-2. Established empirically by the author
        # running a real Shadertoy glitch in VS-2 (2026-09-25) - NOT by a spec
        # line: the skill docs document no flip rule, and
        # factory-references/VS2-image-input/ are VS-2-native so they carry no
        # flip either. Do not add a second flip if this ever looks wrong.
        #
        # Flipped at the sample site, not at the uv assignment: a converted
        # shader typically reuses one uv for procedural work too, and
        # flipping it at the declaration would invert that as well. An audio
        # channel is not an image: stAudioTex already consumes the uv, and
        # neither the flip nor the imageTex rename may run on it.
        if _status != 'audio':
            body = _flip_image_sample_v(body)
            body = re.sub(r'\biChannel[0-3]\b', 'imageTex', body)
        body = re.sub(r'\biChannelResolution\b', 'imageResolution', body)
        body = re.sub(r'\biChannelTime\b', 'time', body)
    body = re.sub(r'\biResolution\b', 'resolution', body)
    body = re.sub(r'\biTime\b', 'time', body)
    # iMouse -> x / y manifest parameters, per formal-spec.md:25 and
    # conversion-guide.md:130 ("iMouse (point2D) -> x, y (two float params)").
    # Substituting a constant vec4(0.0) instead silently froze every
    # mouse-driven term: a real Shadertoy glitch shader used
    # `GLITCH = 0.1 + iMouse.x / iResolution.x`, which became a constant 0.1
    # and lost its interaction entirely while still validating clean.
    if re.search(r'\biMouse\b', body):
        # UNITS. Shadertoy's iMouse.xy is in PIXELS, not normalized - confirmed
        # in the Shadertoy/Natron porting docs ("Mouse position, in pixels") and
        # in Shadertoy's own idiom `vec2 mouse = iMouse.xy / iResolution.xy`.
        # A VS-2 knob is 0..1, so substituting one directly under a
        # `/ iResolution.x` divisor changes the term by ~1000x: a real glitch
        # shader used `0.1 + iMouse.x / iResolution.x`, and the naive mapping
        # produced `0.1 + x / resolution.x` = 0.1 + 0.5/1920 instead of 0.6.
        #
        # So: emit iMouse in PIXELS (`x * resolution.x`), which preserves the
        # source's arithmetic exactly. The source's own division then yields
        # the normalized value it always did.
        body = re.sub(r'\biMouse\.x\b', '(x * resolution.x)', body)
        body = re.sub(r'\biMouse\.y\b', '(y * resolution.y)', body)
        body = re.sub(r'\biMouse\b',
                      'vec4(x * resolution.x, y * resolution.y, 0.0, 0.0)',
                      body)
        # Bare identifier only, in CODE only. `\by\b` also matches member
        # access (`uv.y`, which nearly every shader has) and, on the real
        # glitch shader, the comment `//note: /\ t=[0;0.5;1], y=[0;1;0]`.
        # Both produced a spurious `y` knob. Strip comments first, then
        # exclude member access.
        _code = code_only(body)
        for _ax in ('x', 'y'):
            if re.search(r'(?<![\w.])' + _ax + r'\b', _code):
                mouse_axes.append(_ax)
        report['warnings'].append(
            "iMouse -> x / y manifest parameters (formal-spec.md:25), "
            "expressed in PIXELS to match Shadertoy's units, so the source's "
            "own / iResolution arithmetic is preserved. Wire these up in VS-2.")
    body = re.sub(r'\biDate\b', 'vec4(0.0)', body)

    body = _rename_shadowed_engine_vars(body)

    if re.search(r'\bmainImage\s*\(', body) and \
            not re.search(r'\bvoid\s+main\s*\(', body):
        # INLINE the Shadertoy entry point into main(), rather than wrapping:
        #     void mainImage(out vec4 fragColor, in vec2 fragCoord) { ... }
        #     mainImage(fragColor, gl_FragCoord.xy)
        # The wrapper form assigns fragColor only inside mainImage, and both
        # the external validator and a human reading the file miss that. VS-2
        # shaders put the assignment directly in main() - see every golden
        # example - so rename the signature and rewrite the two Shadertoy
        # out/in params to the engine names.
        # Capture the Shadertoy parameter NAMES, which may be anything
        # (commonly `fragColor`/`fragCoord`, but not required), strip the
        # signature, and rewrite every reference to the engine equivalents.
        # Rewriting only the declaration left bodies using `f`/`c` referring
        # to identifiers that no longer existed.
        sig = re.compile(
            r'void\s+mainImage\s*\(\s*out\s+vec4\s+(\w+)\s*,'
            r'\s*in\s+vec2\s+(\w+)\s*\)\s*(\{)', re.DOTALL)
        msig = sig.search(body)
        if msig:
            out_name, in_name, brace = msig.group(1), msig.group(2), msig.group(3)
            body = sig.sub('void main(void)' + brace, body, count=1)
            # The in-parameter is a vec2. Shadertoy passes fragCoord in PIXELS,
            # so `fragCoord / iResolution.xy` normalises it. VS-2's texCoord is
            # ALREADY a normalised 0..1 uv, so the two are not interchangeable:
            # mapping the param to `gl_FragCoord` is wrong, and a shader that
            # divides by resolution afterwards ends up with pixel coordinates
            # again. Confirmed by the author: a raymarched ISF converted this way
            # rendered a BLACK SCREEN in VS-2 and appeared the moment the line
            # was changed to `texCoord` (PR feedback 2026-09-25).
            for old_name, new_name in ((out_name, 'fragColor'),
                                       (in_name, 'texCoord')):
                if old_name == new_name:
                    continue
                # Don't touch struct field access (`.name`) or declarations.
                body = re.sub(r'(?<![\w.])' + re.escape(old_name)
                              + r'\b', new_name, body)
            # `fragCoord` is now `texCoord`, which is ALREADY a 0..1 uv, but
            # the Shadertoy body still multiplies by and divides by the render
            # size to construct one. Cancel the shared factor:
            #   (texCoord * 2.0 - resolution.xy) / resolution.y  ==  texCoord*2 - 1
            # Author-verified 2026-09-25: the reduced form renders and
            # animates; the unreduced one renders flat or black.
            for _ in range(3):
                body = re.sub(
                    r'\(\s*texCoord\s*\*\s*([\d.]+)\s*-\s*'
                    r'resolution\s*\.\s*xy\s*\)\s*/\s*resolution\s*\.\s*y',
                    r'(texCoord * \1 - 1.0)', body)
                body = re.sub(
                    r'\(\s*texCoord\s*-\s*([\d.]+)\s*\*\s*'
                    r'resolution\s*\.\s*xy\s*\)\s*/\s*resolution\s*\.\s*y',
                    r'(texCoord - \1)', body)
            # A Shadertoy body that divided by resolution to normalise now
            # divides an already-normalised uv again. Cancel the division so the
            # value matches what the source computed.
            body = re.sub(
                r'texCoord\s*/\s*resolution\.xy', 'texCoord', body)
            body = re.sub(
                r'texCoord\.xy\s*/\s*resolution\.xy', 'texCoord', body)
        else:
            body = body.replace('fragCoord', 'texCoord')
    elif not re.search(r'\bvoid\s+main\s*\(', body):
        raise ConversionError("no mainImage() or main() entry point found",
                              gate='missing-entry-point')

    body = _coalesce_frag_color_writes(body)
    body = _rewrite_output(body)
    body = _ensure_precision(body)

    body, params = _params_from(raw_params, body, report)

    for _ax in mouse_axes:
        if not any(p['name'] == _ax for p in params):
            if len(params) >= MAX_PARAMS:
                report['warnings'].append(
                    "iMouse axis '%s' dropped: over the 7-param budget" % _ax)
                # dropping the axis must not eat member access: \bx\b also matches the x in
                # resolution.x, and produced `resolution.0.5` (invalid GLSL). test_engine.
                body = re.sub(r'(?<![\w.])' + _ax + r'\b', '0.5', body)
                continue
            params.append({'name': _ax, 'default': 0.5})
    if _audio_reader:
        from .audio import BandSpec, render_audio_tex, render_hz_to_x
        # The reader scales the sampled level by `react`. It is a normal knob
        # at the house default (1.0, no min/max), so a fresh material reacts.
        # A source that already declares `react` keeps that one knob (it is
        # now the sound knob too), but its default is forced full so the
        # read starts where the reference tool starts. With no react and no
        # free slot there is no honest output: dropping a source knob from
        # the manifest leaves the body naming an undeclared uniform, and
        # dropping react leaves the reader naming one. Decline instead.
        if audio:
            existing = next((p for p in params if p['name'] == 'react'),
                            None)
            if existing is not None:
                if float(existing['default']) != 1.0:
                    report['warnings'].append(
                        "source parameter `react` default %s forced to 1.0: "
                        "it now also scales the sound read, which starts full "
                        "(DEVIATION: source %s, shipped 1.0; read gain 1.0 "
                        "instead of %s)"
                        % (existing['default'], existing['default'],
                           existing['default']))
                    existing['default'] = 1.0
            elif len(params) >= MAX_PARAMS:
                raise ConversionError(
                    "a channel declared `audio` needs room for its `react` "
                    "knob, but the source already spends all %d parameter "
                    "slots. Remove one source parameter, or convert by hand"
                    % MAX_PARAMS, gate='too-many-parameters')
            else:
                params.append({'name': 'react', 'default': 1.0})
        body = _insert_after_precision(
            body,
            '\n'.join(render_hz_to_x(BandSpec())) + '\n\n'
            + '\n'.join(render_audio_tex(audio=audio)) + '\n\n')
    return body, params




def _convert_glslsandbox(source: str, report: dict, meta: dict = None) -> tuple:
    """uniform time/resolution/mouse style source."""
    body = _strip_uniforms(source)
    # The declarations are stripped, so a non-engine uniform the body still
    # reads must reach the manifest or the output names an undeclared
    # identifier. There is no declared default or range, so each starts at
    # 0.5 - the same value the mouse-axis knobs use. `mouse` is not a knob:
    # the pass below rewrites it to the x/y pan, the same as on Shadertoy.
    # _params_from applies the snake_case, clamp and dead-knob rules.
    _raw = {_n: {'default': 0.5}
            for _n in UNIFORM_NAME_RE.findall(source)
            if _n not in ENGINE_VARS and _n != 'mouse'}
    if re.search(r'\bsurfacePosition\b', body):
        body = re.sub(
            r'\bsurfacePosition\b',
            'vec2(texCoord.x, texCoord.y * resolution.y / resolution.x)',
            body)
    wants_mouse = bool(re.search(r'\bmouse\b', body, re.IGNORECASE))
    if wants_mouse:
        body = re.sub(r'\bmouse\b', 'vec2(x, y)', body)
        report['warnings'].append("mouse -> vec2(x, y) pan parameters")
    body = _rename_shadowed_engine_vars(body)
    body = re.sub(r'\bgl_FragColor\b', 'fragColor', body)
    body = _rewrite_output(body)
    body = _ensure_precision(body)
    if not re.search(r'\bvoid\s+main\s*\(', body):
        raise ConversionError("no main() entry point found",
                              gate='missing-entry-point')
    body, knobs = _params_from(_raw, body, report)
    # A pan axis never overwrites a real knob of the same name.
    pan_params = [{'name': _ax, 'default': 0.5}
                  for _ax in ('x', 'y')
                  if wants_mouse and not any(p['name'] == _ax for p in knobs)]
    return body, knobs + pan_params



def _convert_isf(source: str, report: dict, meta: dict = None) -> tuple:
    """Returns (body, manifest_params). Parses the ISF INPUTS block."""
    inputs = None
    m = MANIFEST_BLOCK_RE.search(source)
    if m:
        try:
            header = json.loads(m.group(1).strip())
            inputs = header.get('INPUTS', [])
        except (json.JSONDecodeError, ValueError):
            inputs = None
    if not inputs:
        raise ConversionError("ISF INPUTS block not found or not parseable",
                              gate='isf-parse-failure')

    # --- hard gates before any transformation ---
    header_all = {}
    if m:
        try:
            header_all = json.loads(m.group(1).strip())
        except (json.JSONDecodeError, ValueError):
            header_all = {}
    if any(inp.get('TARGET') for inp in inputs) or \
            any(p.get('TARGET') for p in header_all.get('PASSES', [])):
        raise ConversionError(
            "feedback buffer (ISF TARGET input/pass): VS-2 is single-pass "
            "with no feedback; convert it by hand", gate='isf-feedback-buffer')
    # BUNDLED image resources: a top-level "IMPORTED" dict naming files the
    # composition ships with, e.g. {"blendImage": {"PATH": "Hexagon.tiff"}}.
    # Per docs.isf.video/ref_json and the canonical Test-ImportedImage.fs.
    # These are pixel data travelling with the .fs; VS-2 has no equivalent,
    # so refuse rather than silently drop the blend.
    #
    # USAGE, NOT DECLARATION. Only refuse when the body actually SAMPLES an
    # imported resource. Declaring one is not the same as using one:
    # `phreax twisted carbon.fs` declares TEXTURE_0 in IMPORTED but its only
    # reference is inside a `//` comment, so it converts fine without one.
    # The first version of this gate keyed on the manifest alone and declined
    # a perfectly good shader - caught by running the 41-source ISF corpus,
    # not by any test. Same error class as the earlier blanket image-input
    # decline: refusing on a structural fact instead of actual usage.
    _imported = header_all.get('IMPORTED') if isinstance(header_all, dict) else None
    if _imported:
        _body = code_only(source)
        _used = [n for n in sorted(_imported)
                 if re.search(r'\b' + re.escape(str(n)) + r'\b', _body)]
        if _used:
            raise ConversionError(
                f"bundled image resources in IMPORTED ({', '.join(_used[:4])}): "
                f"the body samples them, and they are image files shipped with "
                f"the .fs, so VS-2 has nowhere to put them. Supply the image in "
                f"VS-2 instead, or convert it by hand",
                gate='isf-imported-resources')
        report['warnings'].append(
            "IMPORTED declares %d image resource(s) that the body never "
            "samples, so they were dropped. Harmless, but check the source if "
            "that is not expected." % len(_imported))

    # Non-ISF GLSL texture calls. Genuinely unrepresentable: these imply a
    # multi-pass merge, which VS-2 does not have.
    if re.search(r'\btexture2D\s*\(|\btex2D\s*\(', code_only(source)):
        raise ConversionError(
            "bundled texture input (texture2D/tex2D): hard gate; convert by "
            "hand", gate='glsl-texture2d')

    body = source[m.end():] if m else source
    body = _strip_uniforms(body)

    # --- classify inputs: knob vs baked-to-default constant ---
    manifest = []
    baked = {}
    used_names = set()
    seen_image = False
    _image_inputs = []
    for inp in inputs:
        name = inp.get('NAME', '')
        itype = inp.get('TYPE', 'float')
        default = inp.get('DEFAULT', 0.0)
        if itype == 'image':
            # An ISF `TYPE: image` input is not an image the converter has to
            # supply. It is the shader declaring that it REQUIRES an image -
            # the same role as a Shadertoy iChannel0 read. VS-2 satisfies it
            # from the layer's configured image via `imageTex`, and ignores a
            # configured image for shaders that do not sample one.
            #
            # So: do not turn it into a manifest parameter (formal-spec.md:
            # "No image parameter is declared in the manifest. The image is
            # implicit."), and do not reject it. The body samples whatever
            # sampler the source used; rename to imageTex so it resolves
            # against the engine's binding.
            report['warnings'].append(
                f"input '{name}' is an image: the converted shader samples "
                f"imageTex, which VS-2 binds from the image configured on the "
                f"layer. It needs an image set in VS-2 to show anything.")
            seen_image = True
            _image_inputs.append(str(name))
            continue
        clean = _snake(name)
        while clean in used_names or clean in ENGINE_VARS:
            clean += '_amt'
        if itype != 'float':
            if isinstance(default, (list, tuple)) and len(default) == 4:
                literal = ("vec4(" + ", ".join(_fmt_num(v) for v in default)
                           + ")")
            elif isinstance(default, (list, tuple)) and len(default) == 2:
                literal = f"vec2({default[0]}, {default[1]})"
            elif default is True or default is False:
                literal = 'true' if default else 'false'
            elif itype == 'long':
                values = inp.get('VALUES', [])
                literal = (str(values.index(default)) if default in values
                           else '0')
            elif isinstance(default, str):
                literal = '0'
                report['warnings'].append(
                    f"input '{name}' (type {itype}, default '{default}') "
                    f"baked to 0 - not expressible in GLSL")
            else:
                literal = _fmt_num(default)
            baked[name] = literal
            report['warnings'].append(
                f"input '{name}' (type {itype}) baked to {literal}")
            continue
        if any(kw in clean for kw in SPEED_KEYWORDS):
            baked[name] = _fmt_num(default)
            report['baked'].append(
                f"{name} -> {_fmt_num(default)} (speed baked per rule 4)")
            continue
        if len(manifest) >= MAX_PARAMS:
            baked[name] = _fmt_num(default)
            report['baked'].append(
                f"{name} -> {_fmt_num(default)} (over 7-param budget)")
            continue
        lo = float(inp.get('MIN', 0.0))
        hi = float(inp.get('MAX', 1.0))
        dflt = float(default)
        if hi <= lo:
            lo, hi = 0.0, 1.0
        knob = min(1.0, max(0.0, (dflt - lo) / (hi - lo)))
        manifest.append({'name': clean, 'default': knob,
                         '_lo': lo, '_hi': hi, '_orig': name})
        used_names.add(clean)
        baked[name] = None  # marker: kept as knob

    # An ISF that declares an image input almost certainly samples a sampler.
    # ISF spells the sampler as `sampler_main`/`sampler_image`/`sampler`, or
    # uses an image uniform directly; all of them become the engine's
    # imageTex, which VS-2 binds from the layer's configured image.
    # MULTIPLE distinct image inputs cannot be represented. VS-2 binds ONE
    # image to imageTex, so N image inputs would all collapse onto the same
    # sampler - and the shader passes them to different places, so the result
    # is not merely imprecise, it references samplers that were never declared
    # and will not compile. Real case: GLSLOP developer-k0rz1pe2.fs declares
    # six (src0..src5) and passed each to a different call.
    #
    # This is the ISF counterpart of the Shadertoy multi-channel gate, and it
    # rests on the same evidence: formal-spec.md:26 and :274 map every image
    # input to a SINGLE sampler, imageTex.
    if len(_image_inputs) > 1:
        raise ConversionError(
            "declares %d distinct image inputs (%s): VS-2 binds a single "
            "image to imageTex, so they cannot all be preserved. Convert by "
            "hand"
            % (len(_image_inputs), ', '.join(_image_inputs[:4])),
            gate='isf-multiple-image-inputs')

    if seen_image:
        # ISF image accessors (docs.isf.video/ref_json): IMG_NORM_PIXEL(name, uv)
        # and IMG_THIS_PIXEL(name) read the image named in INPUTS. VS-2 exposes a
        # single sampler, imageTex, so every one of these becomes a texture()
        # call against it. Leaving them in would emit a shader that cannot
        # compile - these are ISF host functions, not GLSL.
        body = re.sub(r'\bIMG_NORM_PIXEL\s*\(\s*\w+\s*,', 'texture(imageTex,', body)
        body = re.sub(r'\bIMG_THIS_PIXEL\s*\(\s*\w+\s*\)', 'texture(imageTex, texCoord)', body)
        body = re.sub(r'\bIMG_PIXEL\s*\(\s*\w+\s*,', 'texture(imageTex,', body)
        body = re.sub(r'\btexture2D\s*\(\s*\w+\s*,', 'texture(imageTex,', body)
        body = re.sub(r'\btexture\s*\(\s*\w+\s*,', 'texture(imageTex,', body)

    # --- ISF builtins ---
    if re.search(r'\bPASSINDEX\b', body):
        if re.search(r'\bbuffer[A-D]\b|\bBuffer[A-D]\b|\bfeedback\b', body):
            raise ConversionError(
                "multi-pass feedback (buffer/feedback refs): VS-2 is "
                "single-pass; convert it by hand", gate='body-feedback-refs')
        # project onto the FINAL pass (the composite that writes fragColor);
        # count comes from the header PASSES array, default 2. The
        # `passes = 1` that used to sit here was dead - the next line
        # reassigns it unconditionally; test_gates.py body-feedback-refs
        # covers this path.
        passes = max(1, len(header_all.get('PASSES', [])) or 1)
        final_pass = str(passes - 1)
        body = re.sub(r'\bPASSINDEX\b', final_pass, body)
        report['warnings'].append(
            f"PASSINDEX -> {final_pass} (single-pass projection onto the "
            f"final pass of {passes})")
    if re.search(r'\bMOUSE\b', body):
        mouse_is_vec4 = bool(re.search(
            r'uniform\s+vec4\s+MOUSE\b', source))
        mouse_expr = ('vec4(x, y, 0.0, 0.0)' if mouse_is_vec4
                      else 'vec2(x, y)')
        if len(manifest) + 2 <= MAX_PARAMS and 'x' not in used_names \
                and 'y' not in used_names:
            body = re.sub(r'\bMOUSE\b', mouse_expr, body)
            manifest.append({'name': 'x', 'default': 0.5})
            manifest.append({'name': 'y', 'default': 0.5})
            used_names.update({'x', 'y'})
            report['warnings'].append(
                f"MOUSE -> {mouse_expr} pan parameters")
        else:
            body = re.sub(r'\bMOUSE\b',
                          'vec4(0.5, 0.5, 0.0, 0.0)' if mouse_is_vec4
                          else 'vec2(0.5)', body)
            report['warnings'].append("MOUSE -> static centre")
    # Shadertoy helper functions take the fragment coordinate as a vec2 uv
    # parameter - `float raymarch(vec3 from, vec3 dir, vec2 fragCoord, ...)`.
    # The mainImage in-param is renamed above; these are ordinary helpers and
    # were missed, so they kept calling an identifier VS-2 no longer defines.
    # Same reasoning: the parameter IS a 0..1 uv, so texCoord is the right
    # name, and `fragCoord / resolution.xy` inside them becomes texCoord.
    body = re.sub(
        r'\bin\s+vec2\s+fragCoord\b', 'in vec2 texCoord', body)
    body = re.sub(r'(?<![\w.])fragCoord(?![\w])', 'texCoord', body)

    # Prose mentions, e.g. "// Replaced fragCoord and iResolution with
    # gl_FragCoord and RENDERSIZE". Not code, but leaving it makes a
    # completeness check for gl_FragCoord impossible to run over the corpus.
    body = re.sub(r'(//[^\n]*?)\bgl_FragCoord\b',
                  r'\1the fragment coordinate', body)

    # RENDERSIZE is the render target size in pixels. The normal way an ISF
    # source turns the fragment coordinate into a 0..1 uv is
    # `gl_FragCoord.xy / RENDERSIZE.xy`. VS-2's `texCoord` IS that 0..1 uv
    # already, so the whole expression becomes `texCoord`.
    #
    # Leaving it as gl_FragCoord/resolution is NOT equivalent: it depends on
    # gl_FragCoord behaving as it does on the desktop GL the source assumed.
    # A raymarched ISF converted this way rendered a BLACK SCREEN in VS-2 and
    # appeared the instant the line used `texCoord` (author-verified,
    # 2026-09-25). Do this substitution BEFORE RENDERSIZE -> resolution, so
    # the composed pattern is still recognisable.
    body = re.sub(
        r'gl_FragCoord\s*\.\s*xy\s*/\s*RENDERSIZE\s*\.\s*xy', 'texCoord', body)
    # Dividing by RENDERSIZE.y (not RENDERSIZE.xy) is a per-axis squash the
    # source wrote deliberately, e.g.
    #     (gl_FragCoord.xy / RENDERSIZE.y - RENDERSIZE.xy / RENDERSIZE.y)
    # The `.xy` MUST be preserved: collapsing it to a bare `texCoord` yields
    # `texCoord.y - RENDERSIZE.xy / RENDERSIZE.y`, a FLOAT minus a vec2 -
    # ill-typed GLSL. On the author's VS-2 that rendered as horizontal lines
    # with no circular shapes at all. Keep the pair so the identity above can
    # reduce it to a well-typed vec2.
    body = re.sub(
        r'gl_FragCoord\s*\.\s*xy\s*/\s*RENDERSIZE\b',
        'texCoord * RENDERSIZE.xy / RENDERSIZE', body)
    body = re.sub(
        r'gl_FragCoord\s*/\s*RENDERSIZE\s*\.\s*xy', 'texCoord', body)
    body = re.sub(
        r'gl_FragCoord\s*/\s*RENDERSIZE\b', 'texCoord', body)
    body = re.sub(r'\bRENDERSIZE\b', 'resolution', body)

    # A source that normalised as `gl_FragCoord.xy / RENDERSIZE.xy` is fully
    # reduced to texCoord above. But `fragCoord / resolution.xy` inside a
    # helper, or a `texCoord / RENDERSIZE.xy` the source wrote directly, is
    # still a divide by the size applied to an already-normalised uv. Cancel it.
    for _ in range(3):
        body = re.sub(
            r'texCoord\s*/\s*resolution\.xy', 'texCoord', body)
    # gl_FragCoord is not usable in VS-2. Author-verified 2026-09-25: three
    # julia variants differing only in the uv derivation - the texCoord one
    # rendered and animated, both gl_FragCoord ones failed.
    #
    # Identity FIRST: the fragment coordinate in pixels IS the normalised
    # texCoord times the render size,
    #     gl_FragCoord.xy  ==  texCoord * RENDERSIZE.xy
    # so every algebraic shape reduces correctly:
    #     (gl_FragCoord.xy*2 - RENDERSIZE.xy)/RENDERSIZE.y
    #   -> (texCoord*RENDERSIZE.xy*2 - RENDERSIZE.xy)/RENDERSIZE.y
    #   -> texCoord*2 - 1
    # which is the form the author verified renders. Without the identity the
    # four `*2 - RENDERSIZE.xy)/RENDERSIZE.y` shaders emit
    # `texCoord*2 - resolution.xy`, a vec2 minus a differently-scaled vec2,
    # and render flat.
    #
    # This MUST precede the scalar rules: a rule matching `gl_FragCoord\.x`
    # matches the leading x of `.xy` and mangles the pair.
    body = re.sub(r'gl_FragCoord\s*\.\s*xy',
                  'texCoord * RENDERSIZE.xy', body)
    body = re.sub(
        r'texCoord\s*\*\s*RENDERSIZE\s*\.\s*xy\s*/\s*RENDERSIZE\s*\.\s*xy',
        'texCoord', body)
    body = re.sub(
        r'texCoord\s*\*\s*RENDERSIZE\s*\.\s*xy\s*/\s*RENDERSIZE\b',
        'texCoord', body)
    # a scalar swizzle of the identity: (texCoord * RENDERSIZE.xy).x
    body = re.sub(
        r'\(\s*texCoord\s*\*\s*RENDERSIZE\s*\.\s*xy\s*\)\s*\.\s*xy',
        'texCoord', body)
    body = re.sub(r'\bRENDERSIZE\b', 'resolution', body)

    # The identity leaves `(texCoord * resolution.xy * 2.0 - resolution.xy)`.
    # Factor the shared resolution.xy out of the pair and cancel the divisor:
    #     (T*S*2 - S) / S  ==  T*2 - 1
    # Applied to the whole parenthesised group, not just a bare divide, so
    # the emitted uv reads like the hand-written factory shaders.
    for _ in range(3):
        body = re.sub(
            r'\(\s*texCoord\s*\*\s*resolution\s*\.\s*xy\s*\*\s*'
            r'([\d.]+)\s*-\s*resolution\s*\.\s*xy\s*\)\s*'
            r'/\s*resolution\s*\.\s*y',
            r'(texCoord * \1 - 1.0)', body)
        body = re.sub(
            r'\(\s*texCoord\s*\*\s*resolution\s*\.\s*xy\s*\*\s*'
            r'([\d.]+)\s*-\s*resolution\s*\.\s*xy\s*\)\s*'
            r'/\s*resolution\s*\.\s*xy',
            r'(texCoord * \1 - 1.0)', body)
        body = re.sub(
            r'\(\s*texCoord\s*\*\s*resolution\s*\.\s*xy\s*-\s*'
            r'([\d.]+)\s*\*\s*resolution\s*\.\s*xy\s*\)\s*'
            r'/\s*resolution\s*\.\s*y',
            r'(texCoord - \1)', body)
        # Same fold, operands in the other order: the source may write
        # `RENDERSIZE.xy * 0.5` rather than `0.5 * RENDERSIZE.xy`, which
        # leaves (texCoord * resolution.xy - resolution.xy * K) after the
        # identity - a different string from the case above.
        body = re.sub(
            r'\(\s*texCoord\s*\*\s*resolution\s*\.\s*xy\s*-\s*'
            r'resolution\s*\.\s*xy\s*\*\s*([\d.]+)\s*\)\s*'
            r'/\s*resolution\s*\.\s*y',
            r'(texCoord - \1)', body)

    # Engine aspect factor, matching the expert reference conversions.
    # texCoord is NOT pre-corrected by VS-2 (author
    # verified 2026-09-26: an uncorrected circle renders wider than tall) and
    # the golden form scales Y: `* vec2(1.0, div)` with
    # div = resolution.y / resolution.x (author verified: renders round).
    #
    # A deliberate DEPARTURE from source fidelity. 17 of the 18 expert
    # conversions carry the factor even where the ISF source has no aspect
    # correction at all; the expert comment reads "engine convention
    # (div = y/x); matches source framing on square canvases". The ISF
    # sources divide by RENDERSIZE.y, which is square-canvas framing, so on a
    # landscape canvas the source IS stretched and the engine form is right.
    # Staying faithful to the source contradicted the reference set 17/18.
    _DIV = '    float div = resolution.y / resolution.x;\n'
    for _pat, _rep in (
            (r'\(\s*texCoord\s*\*\s*([\d.]+)\s*-\s*1\.0\s*\)',
             r'(texCoord * \1 - 1.0) * vec2(1.0, div)'),
            (r'\(\s*texCoord\s*-\s*([\d.]+)\s*\)',
             r'(texCoord - \1) * vec2(1.0, div)')):
        _new, _n = re.subn(_pat, _rep, body)
        if _n:
            body = _new
            break
    if 'vec2(1.0, div)' in body and _DIV not in body:
        body = body.replace('void main() {\n', 'void main() {\n' + _DIV, 1)

    # Scalar swizzles, applied AFTER the .xy normalisation above: a
    # `gl_FragCoord.x` must not be eaten by an .xy rule, and the .xy
    # form must be reduced before these run. These feed pixel-scale
    # hashes (fract(sin(gl_FragCoord.x * 12.9898 + ...))), so they are
    # the pixel coordinate per component, not a normalised uv.
    # Load-bearing: no normalisation pattern covers a bare swizzle.
    body = re.sub(r'gl_FragCoord\s*\.\s*x',
                  '(texCoord * resolution.xy).x', body)
    body = re.sub(r'gl_FragCoord\s*\.\s*y',
                  '(texCoord * resolution.xy).y', body)
    body = re.sub(r'gl_FragCoord\s*\.\s*z',
                  '(texCoord * resolution.xy).z', body)



    # (texCoord * resolution.xy / resolution.xy) is just texCoord. The
    # identity substitution above introduces the cancel wherever a source
    # already normalised by RENDERSIZE.xy; fold it so the emitted uv reads
    # like the hand-written factory shaders rather than carrying a no-op.
    for _ in range(3):
        # Cancel the divide first: this only matches a genuine division, so
        # it cannot damage a swizzle of the identity. Doing it in the other
        # order rewrites `(texCoord * resolution.xy).xy / resolution.xy`
        # into `texCoord / resolution.xy`, which is a different shader.
        body = re.sub(
            r'texCoord\s*\*\s*resolution\.xy\s*/\s*resolution\.xy',
            'texCoord', body)
        # Then the swizzle of the identity is just texCoord.
        body = re.sub(
            r'\(\s*texCoord\s*\*\s*resolution\.xy\s*\)\s*\.\s*xy',
            'texCoord', body)

    body = re.sub(r'\bisf_FragNormCoord\b', 'texCoord', body)
    body = re.sub(r'\bgl_FragColor\b', 'fragColor', body)

    # --- input substitution: baked -> literal everywhere; knobs -> scoped wrap
    # NOTE: runs BEFORE the uppercase builtin TIME rename so an ISF input
    # literally named `time` cannot collide with the engine clock.
    for orig, literal in baked.items():
        if literal is not None:
            body = _replace_scoped(body, orig, literal, literal)
    for p in manifest:
        orig = p.get('_orig')
        if orig is None:  # synthetic knob (x/y from MOUSE)
            continue
        wrap = (f"({p['_lo']:.6g} + {p['name']} * "
                f"({p['_hi']:.6g} - {p['_lo']:.6g}))")
        body = _replace_scoped(body, orig, p['name'], wrap)

    body = re.sub(r'\bTIME\b', 'time', body)

    body = _rename_shadowed_engine_vars(body)
    body = _rewrite_output(body)
    body = _ensure_precision(body)
    if not re.search(r'\bvoid\s+main\s*\(', body):
        raise ConversionError("no main() entry point found",
                              gate='missing-entry-point')
    # A knob can lose its only use during the rewrites above (e.g. an alpha
    # argument the coloredPixels output rewrite replaces). Drop it now and warn
    # so the validator never sees a dead slider. Synthetic pan knobs (_orig
    # absent) are used by construction; an image input never reaches here.
    _code = code_only(body)
    _kept = []
    for p in manifest:
        if p.get('_orig') is not None and not _referenced(p['name'], _code):
            report['warnings'].append(
                f"param '{p['_orig']}' dropped: not referenced in the shader "
                "body (dead knob)")
            continue
        _kept.append(p)
    manifest = _kept
    # Keep the source range for the paired emitter before it is stripped: the
    # audio body must recover the real default (`_BASE`) and the drive has to
    # stay inside the declared range. Absent from the returned manifest.
    report['knob_ranges'] = {p['name']: (p['_lo'], p['_hi'])
                             for p in manifest if '_lo' in p}
    for p in manifest:
        p.pop('_lo', None)
        p.pop('_hi', None)
        p.pop('_orig', None)
    return body, manifest



# ---------------------------------------------------------------------------
# public API
# ---------------------------------------------------------------------------

def _unverified_marker(warnings: list) -> str:
    """One-line `// UNVERIFIED:` comment for the .frag, or ''.

    The terminal prints the whole paragraph. The file gets the fact and the
    subject - the reader who closes the terminal and opens the .frag in VS 2
    otherwise has no trace of the doubt. Capped on a word boundary.
    """
    for w in warnings:
        if w.startswith('UNVERIFIED'):
            text = re.sub(r'^UNVERIFIED:\s*', '', w.split('. ')[0].rstrip('.'))
            if len(text) > _UNVERIFIED_MARKER_MAX:
                text = text[:_UNVERIFIED_MARKER_MAX].rsplit(' ', 1)[0] + '...'
            return '// UNVERIFIED: %s\n\n' % text
    return ''


def _forced_fallback(source: str, report: dict) -> tuple:
    """Best-effort body when --force overrides a hard gate.

    Deliberately minimal and honest: strip uniforms, do the mechanical
    builtin renames, and hand the result over marked as forced. It does NOT
    try to be clever, because a forced conversion is a starting point for a
    human, not a working shader.
    """
    body = _strip_uniforms(source)
    body = re.sub(r'\biResolution\b', 'resolution', body)
    body = re.sub(r'\biTime\b', 'time', body)
    body = re.sub(r'\biChannel[0-3]\b', 'imageTex', body)
    body = re.sub(r'\bgl_FragColor\b', 'fragColor', body)
    body = re.sub(r'\btexture2D\s*\(', 'texture(', body)
    return body, []


def convert(source: str, fmt: str, shader_name: str,
             force: bool = False, meta: dict = None, *,
             audio: bool = True, audio_pair: dict = None) -> dict:
    """Convert source shader to a complete VS-2 .frag string.

    `audio=True` reads an input the metadata declares `audio` from `fftTex`;
    `audio=False` emits the plain made-up spectrum instead (ticket 07 exposes
    the choice; 05 adds no flag). Both only apply when the metadata declares
    the channel audio.

    `audio_pair` (ticket 07) is a dict of {'bands': BandSpec, 'drives':
    [(knob, bass, mid, high)]}. When given, the source is converted twice:
    the returned `frag` is the plain file (`audio=False`, so a declared sound
    channel gets 05's made-up spectrum) and `report['audio_frag']` is the
    companion with `react` and band-driven knobs. They share the source and
    the manifest parameters, not the UUID.

    Returns {'frag': str, 'manifest': dict, 'warnings': [..], 'baked': [..],
    'params': [..], 'audio_frag': str|None} - `params` are the ones actually
    emitted, so at most MAX_PARAMS entries.
    Raises ConversionError for sources that cannot be converted safely.
    """
    report = {'warnings': [], 'baked': [], 'params': [], 'meta': meta or {}}

    # Scan code with comments blanked: a comment naming frac()/lerp() is
    # documentation of the original, not unconverted HLSL.
    # ISF takes texture2D through _convert_isf, which labels it glsl-texture2d.
    _hlsl_texture = r'|tex2D|texture2D' if fmt != 'ISF' else ''
    if re.search(r'\b(frac|lerp%s)\s*\(' % _hlsl_texture, code_only(source)):
        raise ConversionError(
            "HLSL/bundled-texture source (MilkDrop): multi-pass merge is not "
            "automated; convert it by hand", gate='hlsl-milkdrop')

    fmt_map = {
        'Shadertoy': _convert_shadertoy,
        'ISF': _convert_isf,
        'GLSLSandbox': _convert_glslsandbox,
        'PlainGLSL': _convert_shadertoy,
    }
    if fmt not in fmt_map:
        raise ConversionError(f"unsupported format: {fmt}",
                              gate='unsupported-format')

    def _build(target, audio_flag):
        try:
            if fmt in ('Shadertoy', 'PlainGLSL'):
                return fmt_map[fmt](source, target, meta=meta,
                                    audio=audio_flag)
            return fmt_map[fmt](source, target, meta=meta)
        except ConversionError as exc:
            # --force means "convert anyway", so a capability gate the user has
            # explicitly overridden must not abort the run. Gates in
            # NON_FORCEABLE are different: no fallback can express them.
            if not force or exc.gate in NON_FORCEABLE:
                raise
            target['warnings'].append(
                "FORCED past a hard conversion gate: the output is very likely "
                "broken. Treat it as a starting point for a manual conversion, "
                "not as a working shader.")
            fallback, fallback_params = _forced_fallback(source, target)
            # The fallback renames; it cannot invent an entry point. Without
            # this, a forceable gate is a back door around missing-entry-point:
            # the output draws nothing and the run reports ok.
            if not re.search(r'\b(?:mainImage|main)\s*\(', code_only(fallback)):
                raise ConversionError(
                    "no mainImage() or main() entry point found",
                    gate='missing-entry-point')
            return fallback, fallback_params

    # With --audio the plain file gets 05's made-up spectrum for a declared
    # sound channel; the companion reads the real fftTex.
    body, params = _build(report, False if audio_pair is not None else audio)
    header, manifest = _build_manifest(params, shader_name)
    report['params'] = params[:MAX_PARAMS]
    report['manifest'] = manifest
    report['frag'] = header + _unverified_marker(report['warnings']) + body
    report['audio_frag'] = None

    if audio_pair is not None:
        audio_report = {'warnings': [], 'baked': [], 'params': [],
                        'meta': meta or {}}
        audio_body, audio_params = _build(audio_report, True)
        audio_body, audio_params = _audio_variant(
            audio_body, audio_params, audio_report.get('knob_ranges') or {},
            report['warnings'], audio_pair)
        audio_header, _ = _build_manifest(audio_params, shader_name)
        report['audio_frag'] = (audio_header
                                + _unverified_marker(report['warnings'])
                                + audio_body)
    return report
