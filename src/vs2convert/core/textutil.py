"""Shared text helpers for the conversion core.

Kept separate from detector and generator because BOTH must apply the same
comment-stripping before scanning for API names. When only the detector did
it, `convert()` still scanned raw text and refused a valid shader whose
comment merely mentioned `lerp()` - the same false positive, fixed in one
place and reintroduced in the other.
"""
import re


# The names VS 2 supplies itself. A declaration of one is a redeclaration,
# never a parameter - so the detector's budget and the validator's
# redeclaration check must read the same list, or a name added to one drifts
# from the other.
ENGINE_VARS = ('resolution', 'time', 'texCoord', 'color', 'alpha',
               'imageTex', 'imageResolution', 'fftTex')
ENGINE_VAR_RE = re.compile(
    r'^(float|vec2|vec3|vec4|int|mat2|mat3|sampler2D)\s+('
    + '|'.join(ENGINE_VARS) + r')\b')

# A `uniform` declaration that names a candidate parameter. Numeric types only:
# a sampler is an image binding, not a knob, and VS 2 supplies imageTex.
UNIFORM_NAME_RE = re.compile(
    r'uniform\s+(?:float|vec2|vec3|vec4|int|mat2|mat3)\s+(\w+)')

# Manifest author strings that name the converter/tool, not a source author.
# Pre-provenance vs2convert outputs carry "VS-2 Convert"; reconverting one
# must drop that author rather than carry it into the new manifest.
TOOL_AUTHOR_RE = re.compile(
    r'^(?:vs-?2[ _-]?(?:convert(?:er)?|shader[ _-]?expert)'
    r'|vs2convert|vs2-shadermaker)$', re.IGNORECASE)

# Legacy desktop-GLSL noise built-ins. VS 2's GLSL ES dialect does not expose
# them, so a user function with one of these names still compiles in VS 2; the
# collision is a portability hazard (desktop GL rejects the redefinition), so
# the converter renames it like an engine-variable function collision.
LEGACY_GLSL_BUILTINS = ('noise1', 'noise2', 'noise3', 'noise4')

# GLSL ES 3.00 built-in functions (the dialect VS 2 compiles). A user function
# with one of these names is a VS 2 error, not a portability hazard: VS 2
# already defines the built-in and GLSL ES enforces matching parameter
# precision qualifiers on overloads, so `float round(float x)` fails in the
# VS 2 editor even though desktop GLSL (the compile gate) ignores precision.
GLSL_ES3_BUILTINS = (
    # angle and trigonometry
    'radians', 'degrees', 'sin', 'cos', 'tan', 'asin', 'acos', 'atan',
    # exponential
    'pow', 'exp', 'log', 'exp2', 'log2', 'sqrt', 'inversesqrt',
    # common
    'abs', 'sign', 'floor', 'trunc', 'round', 'roundEven', 'ceil', 'fract',
    'mod', 'modf', 'min', 'max', 'clamp', 'mix', 'step', 'smoothstep',
    'isnan', 'isinf', 'floatBitsToInt', 'floatBitsToUint', 'intBitsToFloat',
    'uintBitsToFloat',
    # packing
    'packSnorm2x16', 'unpackSnorm2x16', 'packUnorm2x16', 'unpackUnorm2x16',
    'packHalf2x16', 'unpackHalf2x16',
    # geometric
    'length', 'distance', 'dot', 'cross', 'normalize', 'faceforward',
    'reflect', 'refract',
    # matrix
    'matrixCompMult', 'outerProduct', 'transpose', 'determinant', 'inverse',
    # vector relational
    'lessThan', 'lessThanEqual', 'greaterThan', 'greaterThanEqual', 'equal',
    'notEqual', 'any', 'all', 'not',
    # texture lookup
    'textureSize', 'texture', 'textureProj', 'textureLod', 'textureOffset',
    'texelFetch', 'texelFetchOffset', 'textureProjOffset', 'textureLodOffset',
    'textureProjLod', 'textureProjLodOffset', 'textureGrad',
    'textureGradOffset', 'textureProjGrad', 'textureProjGradOffset',
    # fragment processing
    'dFdx', 'dFdy', 'fwidth',
)

_FUNC_RETURN_TYPES = ('void', 'float', 'vec2', 'vec3', 'vec4', 'int', 'bool',
                      'mat2', 'mat3', 'mat4')
_COLLIDING_FUNCS = ENGINE_VARS + LEGACY_GLSL_BUILTINS + GLSL_ES3_BUILTINS


def _fresh_identifier(base, code):
    name = base
    # Keep clear of names the later shadow-variable pass would generate.
    reserved = {'src' + var[0].upper() + var[1:] for var in ENGINE_VARS
                if re.search(r'(?<![\w.])(?:' + '|'.join(_FUNC_RETURN_TYPES)
                             + r')\s+' + re.escape(var) + r'\s*=', code)}
    while name in reserved or re.search(
            r'(?<![\w.])' + re.escape(name) + r'\b', code):
        name += '_amt'
    return name


def rename_colliding_functions(source):
    """Rename user functions colliding with engine vars or GLSL built-ins.

    Returns (renamed_source, warnings). The scoped rename covers the function
    definition and its call sites (`name(` in live code): comments, string
    literals, struct-member accesses and variable declarations named like an
    engine variable are left untouched, so `vec2 resolution;` still declines
    with engine-var-redeclaration. Engine-variable collisions avoid the VS 2
    engine namespace. GLSL ES 3.00 built-in collisions (`round` and the rest
    of the ES 3.00 function set) are a VS 2 error: VS 2's dialect already
    defines the built-in and enforces matching parameter precision qualifiers
    on overloads, which desktop GLSL (the compile gate) cannot see. Legacy
    GLSL built-in collisions (`noise1`-`noise4`) are a portability hazard
    rather than a VS 2 error, since VS 2's GLSL ES dialect has no such
    built-ins. The `src` rename keeps the output portable across GLSL
    dialects.
    """
    warnings = []
    type_alt = '|'.join(_FUNC_RETURN_TYPES)
    for name in sorted(set(_COLLIDING_FUNCS)):
        code = code_only(source)
        def_re = re.compile(
            r'(?<![\w.])(?:(?:highp|mediump|lowp)\s+)?(?:' + type_alt
            + r')\s+' + re.escape(name) + r'\s*\(')
        if not def_re.search(code):
            continue
        new_name = _fresh_identifier(
            'src' + name[0].upper() + name[1:], code)
        call_re = re.compile(
            r'(?<![\w.])' + re.escape(name) + r'\b(?=\s*\()')
        out, idx = [], 0
        for m in call_re.finditer(code):
            out.append(source[idx:m.start()])
            out.append(new_name)
            idx = m.end()
        out.append(source[idx:])
        source = ''.join(out)
        if name in LEGACY_GLSL_BUILTINS:
            kind = ('legacy GLSL built-in, portability hazard: VS 2\'s GLSL ES '
                    'dialect has no such built-in; rename keeps output portable')
        elif name in GLSL_ES3_BUILTINS:
            kind = ('GLSL ES 3.0 built-in, VS 2 error: VS 2 defines this '
                    'built-in and requires matching parameter precision '
                    'qualifiers on overloads')
        else:
            kind = 'engine variable'
        warnings.append(
            "renamed colliding function '%s' -> '%s' (%s)"
            % (name, new_name, kind))
    return source, warnings


def code_only(source: str) -> str:
    """Source with comments and string-literal contents blanked, preserving
    line structure.

    API and HLSL checks must not fire on a mention inside a comment. A
    converted shader legitimately carries comments like
    "// original: lerp(a, b, c)" documenting where the math came from, and
    scanning raw text reads that as unconverted HLSL.

    String literals are masked because generator._enclosing_block counts
    braces on this output: a `}` in a string used to shift the depth count
    and return a span one character past the real closing brace
    (test_scope_helpers.EnclosingBlockTests.test_braces_in_strings_and_comments_are_ignored).

    Newlines are preserved so per-line checks (engine-var redeclaration) keep
    their reported line numbers.
    """
    def _blank(m):
        return re.sub(r'[^\n]', ' ', m.group(0))
    out = re.sub(r'/\*.*?\*/', _blank, source, flags=re.DOTALL)
    out = re.sub(r'//[^\n]*', _blank, out)
    return _blank_string_literals(out)


def _blank_string_literals(src: str) -> str:
    """Blank the contents of "..." and '...' literals; the quotes stay put.

    Same-length output, escape-aware. Carried over from the deleted
    generator._mask_comments_and_strings; newlines inside a literal are kept
    (code_only's line-structure contract, and brace counting treats ' ' and
    '\\n' alike). test_scope_helpers.EnclosingBlockTests.
    """
    out = list(src)
    i, n = 0, len(src)
    while i < n:
        c = src[i]
        if c in '"\'':
            quote = c
            j = i + 1
            while j < n:
                if src[j] == '\\' and j + 1 < n:
                    j += 2
                    continue
                if src[j] == quote:
                    break
                j += 1
            for k in range(i + 1, min(j, n - 1)):
                if out[k] != '\n':
                    out[k] = ' '
            i = j + 1
        else:
            i += 1
    return ''.join(out)
