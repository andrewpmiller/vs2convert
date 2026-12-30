"""Scalar accumulator buffer flattening for the ISF conversion path.

A *scalar accumulator buffer* is a tiny (at most 8x8 px) persistent float ISF
TARGET pass. *Flattening* deletes those passes and maps each channel they hold
into the final pass:

- an easing channel (a mix toward an input with a frame-delta factor) becomes
  the input itself;
- an integration channel (previous value plus a rate times the frame delta,
  the rate easing toward a speed-style input) becomes native `time` scaled by
  that input, which the existing rule-4 bake fixes at its source default;
- a constant channel stays that constant.

Any channel that does not fit one of those classes declines the whole
conversion with the existing feedback gate message; there is no partial
flattening.
"""
import ast
import re

from .textutil import code_only

# The existing isf-feedback-buffer message. A decline through this module uses
# it verbatim so the user sees one gate and one remedy, not a second gate.
FEEDBACK_MESSAGE = ("feedback buffer (ISF TARGET input/pass): VS-2 is "
                    "single-pass with no feedback; convert it by hand")

SPEED_KEYWORDS = ('speed', 'rate', 'frequency', 'freq')
TINY_LIMIT = 8

_SWIZZLE_IDX = {'r': 0, 'g': 1, 'b': 2, 'a': 3,
                'x': 0, 'y': 1, 'z': 2, 'w': 3}
_NUM_RE = re.compile(
    r'^[+-]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?$')
_IDENT_RE = re.compile(r'^[A-Za-z_]\w*$')
_TOKEN_RE = re.compile(
    r'(?<![\w.])([A-Za-z_]\w*)(?:\s*\.\s*([rgbaxyzw]+))?')


class FlattenDecline(Exception):
    """The flattener cannot classify the accumulator with certainty."""


class _Vec:
    __slots__ = ('comps',)

    def __init__(self, comps):
        self.comps = list(comps)

    def copy(self):
        return _Vec(self.comps)


def _fmt_num(v) -> str:
    f = float(v)
    s = f"{f:.6g}"
    if '.' not in s and 'e' not in s and 'E' not in s:
        s += '.0'
    return s


def _is_speed_name(name: str) -> bool:
    low = name.lower()
    return any(kw in low for kw in SPEED_KEYWORDS)


def _safe_target(name: str) -> str:
    return re.sub(r'\W', '_', name)


def _marker(target: str, idx: int) -> str:
    return '__BUF_%s_%d__' % (_safe_target(target), idx)


def _marker_re(target: str, idx=None):
    if idx is None:
        return re.compile(r'^__BUF_%s_(\d+)__$' % re.escape(_safe_target(target)))
    return re.compile(r'^__BUF_%s_%d__$' % (re.escape(_safe_target(target)), idx))


def _strip_outer_parens(text: str) -> str:
    text = text.strip()
    while text.startswith('(') and text.endswith(')'):
        depth = 0
        balanced = True
        for i, ch in enumerate(text):
            if ch == '(':
                depth += 1
            elif ch == ')':
                depth -= 1
                if depth == 0 and i != len(text) - 1:
                    balanced = False
                    break
        if not balanced or depth != 0:
            break
        text = text[1:-1].strip()
    return text


def _const_num(text):
    """Evaluate a constant arithmetic GLSL expression to float, or None."""
    if not isinstance(text, str):
        return None
    t = _strip_outer_parens(text)
    if not t:
        return None
    try:
        node = ast.parse(t, mode='eval')
    except (SyntaxError, ValueError):
        return None

    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            if isinstance(n.value, bool):
                raise ValueError
            return float(n.value)
        if isinstance(n, ast.UnaryOp):
            v = ev(n.operand)
            if isinstance(n.op, ast.UAdd):
                return +v
            if isinstance(n.op, ast.USub):
                return -v
        if isinstance(n, ast.BinOp):
            a, b = ev(n.left), ev(n.right)
            if isinstance(n.op, ast.Add):
                return a + b
            if isinstance(n.op, ast.Sub):
                return a - b
            if isinstance(n.op, ast.Mult):
                return a * b
            if isinstance(n.op, ast.Div) and b != 0:
                return a / b
        raise ValueError

    try:
        return ev(node)
    except (ValueError, ZeroDivisionError, TypeError, OverflowError):
        return None


def _is_number(text) -> bool:
    return _const_num(text) is not None


def _number(text) -> float:
    return _const_num(text)


def _const_vec2(text):
    """Evaluate a constant vec2/ivec2 to (x, y), or None."""
    t = _strip_outer_parens(text)
    shape = _call_shape(t)
    if shape and shape[0] in ('vec2', 'ivec2', 'uvec2') and \
            shape[2] == len(t):
        args = _split_top(shape[1])
        if len(args) == 1:
            v = _const_num(args[0])
            return (v, v) if v is not None else None
        if len(args) == 2:
            a, b = _const_num(args[0]), _const_num(args[1])
            if a is not None and b is not None:
                return (a, b)
    return None


def _binop_values(left, right, op):
    """Componentwise arithmetic; broadcast a scalar string over a vector."""
    if isinstance(left, _Vec) and isinstance(right, _Vec):
        if len(left.comps) != len(right.comps):
            raise FlattenDecline('vector length mismatch')
        return _Vec(['(%s %s %s)' % (a, op, b)
                     for a, b in zip(left.comps, right.comps)])
    if isinstance(left, _Vec):
        return _Vec(['(%s %s %s)' % (a, op, right) for a in left.comps])
    if isinstance(right, _Vec):
        return _Vec(['(%s %s %s)' % (left, op, b) for b in right.comps])
    return '(%s %s %s)' % (left, op, right)


def _split_top_binary(expr, ops):
    """Split at the last top-level binary operator in `ops`, or return None."""
    depth = 0
    found = None
    for i, ch in enumerate(expr):
        if ch in '([{':
            depth += 1
        elif ch in ')]}':
            depth -= 1
        elif depth == 0 and ch in ops:
            if not expr[:i].strip():
                continue
            prev = expr[:i].rstrip()
            if prev and prev[-1] in '+-*/<>=&|!':
                continue
            found = i
    if found is None:
        return None
    return expr[:found].strip(), expr[found], expr[found + 1:].strip()


def classify_isf_targets(header: dict, inputs: list) -> list:
    """Return the tiny scalar accumulator buffers from the ISF header.

    A TARGET INPUTS entry, or a TARGET/persistent PASSES entry that is not a
    tiny persistent float buffer (the final output pass's TARGET name is an
    output label, not a buffer), raises FlattenDecline so the generator can
    apply the existing feedback gate.
    """
    if any(isinstance(inp, dict) and inp.get('TARGET')
           for inp in (inputs or [])):
        raise FlattenDecline('TARGET input')
    passes = header.get('PASSES') or []
    buffers = []
    for idx, p in enumerate(passes):
        if not isinstance(p, dict):
            continue
        is_last = idx == len(passes) - 1
        persistent = bool(p.get('PERSISTENT'))
        # The last pass is the final render; its TARGET names the output, not
        # a feedback buffer (dot2dot writes "finalOutput" there).
        if is_last and not persistent:
            continue
        if not p.get('TARGET') and not persistent:
            continue
        w = p.get('WIDTH')
        h = p.get('HEIGHT')
        tiny = (persistent and p.get('FLOAT') and p.get('TARGET')
                and isinstance(w, int) and isinstance(h, int)
                and 0 < w <= TINY_LIMIT and 0 < h <= TINY_LIMIT)
        if not tiny:
            raise FlattenDecline('non-tiny or non-persistent target pass %r'
                                 % (p,))
        buffers.append((idx, p.get('TARGET'), p))
    return buffers


# --- low-level GLSL text scanning (positions follow code_only(body)) -------

def _skip_ws(code, i, end):
    while i < end and code[i].isspace():
        i += 1
    return i


def _match_pair(code, open_idx, end, op, cl):
    depth = 0
    for i in range(open_idx, end):
        if code[i] == op:
            depth += 1
        elif code[i] == cl:
            depth -= 1
            if depth == 0:
                return i + 1
    raise FlattenDecline('unbalanced %s' % op)


def _match_brace(code, open_idx, end):
    return _match_pair(code, open_idx, end, '{', '}')


def _match_paren(code, open_idx, end):
    return _match_pair(code, open_idx, end, '(', ')')


def _parse_if_at(code, pos, end):
    """Return (cond, brace_open, close_exclusive) for the if at pos."""
    i = _skip_ws(code, pos + 2, end)
    if i >= end or code[i] != '(':
        raise FlattenDecline('malformed if')
    p_close = _match_paren(code, i, end)
    cond = code[i + 1:p_close - 1]
    b = _skip_ws(code, p_close, end)
    if b >= end or code[b] != '{':
        raise FlattenDecline('if without a block')
    close = _match_brace(code, b, end)
    return cond, b, close


def _stmt_end(code, start, end):
    depth = 0
    for i in range(start, end):
        ch = code[i]
        if ch in '([{':
            depth += 1
        elif ch in ')]}':
            depth -= 1
        elif ch == ';' and depth == 0:
            return i + 1
    raise FlattenDecline('unterminated statement')


def _parse_if_chain(code, pos, end):
    """Parse an if / else-if / else chain, with or without braces."""
    i = _skip_ws(code, pos + 2, end)
    if i >= end or code[i] != '(':
        raise FlattenDecline('malformed if')
    p_close = _match_paren(code, i, end)
    cond = code[i + 1:p_close - 1]
    b = _skip_ws(code, p_close, end)
    if b >= end:
        raise FlattenDecline('malformed if')
    if code[b] == '{':
        then_close = _match_brace(code, b, end)
        then_code = code[b + 1:then_close - 1]
        next_i = then_close
    else:
        then_end = _stmt_end(code, b, end)
        then_code = code[b:then_end]
        next_i = then_end
    j = _skip_ws(code, next_i, end)
    else_code = None
    if re.match(r'else\b', code[j:]):
        k = _skip_ws(code, j + 4, end)
        if re.match(r'if\b', code[k:]):
            sub_stmt, sub_end = _parse_if_chain(code, k, end)
            # keep the nested chain as source so recursion re-parses it
            else_code = code[k:sub_end]
            next_i = sub_end
        elif k < end and code[k] == '{':
            ec = _match_brace(code, k, end)
            else_code = code[k + 1:ec - 1]
            next_i = ec
        else:
            k2 = _stmt_end(code, k, end)
            else_code = code[k:k2]
            next_i = k2
    return ('if', cond, then_code, else_code), next_i


def _parse_statements(code):
    stmts = []
    i, n = 0, len(code)
    while True:
        i = _skip_ws(code, i, n)
        if i >= n:
            break
        if re.match(r'if\b', code[i:]):
            stmt, i = _parse_if_chain(code, i, n)
            stmts.append(stmt)
            continue
        if re.match(r'(for|while|switch|do)\b', code[i:]):
            raise FlattenDecline('loop in accumulator pass')
        j = _stmt_end(code, i, n)
        text = code[i:j].strip()
        if text:
            stmts.append(('stmt', text))
        i = j
    return stmts


def _split_top(text, sep=','):
    parts, cur, depth = [], '', 0
    for ch in text:
        if ch in '([{':
            depth += 1
        elif ch in ')]}':
            depth -= 1
        if ch == sep and depth == 0:
            parts.append(cur)
            cur = ''
        else:
            cur += ch
    parts.append(cur)
    return parts


def _call_shape(expr):
    m = re.match(r'\s*([A-Za-z_]\w*)\s*\(', expr)
    if not m:
        return None
    open_idx = expr.find('(', m.start(1) + len(m.group(1)))
    close = _match_paren(expr, open_idx, len(expr))
    return m.group(1), expr[open_idx + 1:close - 1], close, m.start(1)


def _select_frame_ternary(text, mode):
    """Pick the seed or steady arm of a frame-index ternary in a statement."""
    pat = re.compile(r'(?:\(\s*)?FRAMEINDEX\s*==\s*0(?:\s*\))?\s*\?')
    while True:
        m = pat.search(text)
        if not m:
            return text
        q = m.end() - 1
        depth = 0
        tern = 0
        colon = None
        for k in range(q + 1, len(text)):
            ch = text[k]
            if ch in '([':
                depth += 1
            elif ch in ')]':
                depth -= 1
            elif ch == '?' and depth == 0:
                tern += 1
            elif ch == ':' and depth == 0:
                if tern == 0:
                    colon = k
                    break
                tern -= 1
        if colon is None:
            raise FlattenDecline('malformed frame-index ternary')
        depth = 0
        end = len(text)
        for k in range(colon + 1, len(text)):
            ch = text[k]
            if ch in '([':
                depth += 1
            elif ch in ')]':
                if depth > 0:
                    depth -= 1
                else:
                    end = k
                    break
            elif ch == ',' and depth == 0:
                end = k
                break
        then_arm = text[q + 1:colon].strip()
        else_arm = text[colon + 1:end].strip()
        chosen = then_arm if mode == 'seed' else else_arm
        text = text[:m.start()] + chosen + text[end:]


def _apply_swizzle(val, swiz):
    if not isinstance(val, _Vec):
        raise FlattenDecline('swizzle on a scalar')
    comps = []
    for ch in swiz:
        idx = _SWIZZLE_IDX[ch]
        if idx >= len(val.comps) or val.comps[idx] is None:
            raise FlattenDecline('swizzle reads an unset component')
        comps.append(val.comps[idx])
    if len(comps) == 1:
        return comps[0]
    return _Vec(comps)


def _resolve_expr(expr, env):
    out = []
    idx = 0
    for m in _TOKEN_RE.finditer(expr):
        out.append(expr[idx:m.start()])
        name, swiz = m.group(1), m.group(2)
        if name in env:
            val = env[name]
            if swiz:
                got = _apply_swizzle(val, swiz)
                if isinstance(got, _Vec):
                    out.append('vec%d(%s)' % (len(got.comps),
                                              ', '.join(got.comps)))
                else:
                    out.append(got)
            else:
                if isinstance(val, str):
                    out.append(val)
                elif isinstance(val, _Vec):
                    if len(val.comps) == 1:
                        out.append(val.comps[0] or '')
                    else:
                        raise FlattenDecline('bare vector in scalar expression')
                else:
                    raise FlattenDecline('uninitialised local')
        else:
            out.append(m.group(0))
        idx = m.end()
    out.append(expr[idx:])
    return ''.join(out)


def _eval_expr(expr, env, buffer_targets):
    expr = expr.strip()
    if not expr:
        raise FlattenDecline('empty expression')
    if expr.startswith('(') and _strip_outer_parens(expr) != expr:
        expr = _strip_outer_parens(expr)

    # Binary arithmetic: evaluate componentwise when either side is a vector.
    # Scalar-only expressions keep the old textual substitution path, so the
    # emitted mapped expressions are unchanged for the existing fixtures.
    for ops in ('+-', '*/'):
        split = _split_top_binary(expr, ops)
        if split:
            left_s, op, right_s = split
            left = _eval_expr(left_s, env, buffer_targets)
            right = _eval_expr(right_s, env, buffer_targets)
            if isinstance(left, _Vec) or isinstance(right, _Vec):
                return _binop_values(left, right, op)
            return _resolve_expr(expr, env)

    shape = _call_shape(expr)
    if shape:
        name, inner, close, _ = shape
        if name in ('vec2', 'vec3', 'vec4') and close == len(expr):
            n = int(name[-1])
            vals = [_eval_expr(a, env, buffer_targets)
                    for a in _split_top(inner)]
            if (len(vals) == 1 and isinstance(vals[0], str)):
                return _Vec([vals[0]] * n)
            comps = []
            for v in vals:
                if isinstance(v, _Vec):
                    comps.extend(v.comps)
                elif isinstance(v, str):
                    comps.append(v)
                else:
                    raise FlattenDecline('uninitialised constructor argument')
            if len(comps) != n:
                raise FlattenDecline('vec%d with %d components'
                                     % (n, len(comps)))
            return _Vec(comps)
        if name == 'mix' and close == len(expr):
            args = _split_top(inner)
            if len(args) != 3:
                raise FlattenDecline('mix with %d arguments' % len(args))
            a = _eval_expr(args[0], env, buffer_targets)
            b = _eval_expr(args[1], env, buffer_targets)
            c = _eval_expr(args[2], env, buffer_targets)
            if isinstance(c, _Vec):
                raise FlattenDecline('vector mix factor')
            inputs = env.get('__inputs__') or {}
            if isinstance(a, _Vec) and isinstance(b, str):
                b_type = (inputs.get(b, {}).get('TYPE')
                          if re.fullmatch(r'[A-Za-z_]\w*', b) else None)
                if b_type and str(b_type).lower() != 'float':
                    comps = 'xyzw'[:len(a.comps)]
                    return _Vec(['mix(%s, %s.%s, %s)' % (x, b, comp, c)
                                 for x, comp in zip(a.comps, comps)])
                return _Vec(['mix(%s, %s, %s)' % (x, b, c)
                             for x in a.comps])
            if isinstance(b, _Vec) and isinstance(a, str):
                a_type = (inputs.get(a, {}).get('TYPE')
                          if re.fullmatch(r'[A-Za-z_]\w*', a) else None)
                if a_type and str(a_type).lower() != 'float':
                    comps = 'xyzw'[:len(b.comps)]
                    return _Vec(['mix(%s.%s, %s, %s)' % (a, comp, y, c)
                                 for y, comp in zip(b.comps, comps)])
                return _Vec(['mix(%s, %s, %s)' % (a, y, c)
                             for y in b.comps])
            if isinstance(a, _Vec) and isinstance(b, _Vec):
                if len(a.comps) != len(b.comps):
                    raise FlattenDecline('mix vector length mismatch')
                return _Vec(['mix(%s, %s, %s)' % (x, y, c)
                             for x, y in zip(a.comps, b.comps)])
            if isinstance(a, str) and isinstance(b, str):
                return 'mix(%s, %s, %s)' % (a, b, c)
            raise FlattenDecline('mixed scalar/vector mix')
        if name in ('IMG_NORM_PIXEL', 'IMG_THIS_PIXEL', 'IMG_PIXEL'):
            rest = expr[close:]
            swiz = None
            rest = rest.strip()
            if rest.startswith('.'):
                swiz = rest[1:].strip()
                if not re.fullmatch(r'[rgbaxyzw]+', swiz):
                    raise FlattenDecline('unrecognised accessor swizzle')
                rest = ''
            if rest:
                raise FlattenDecline('accessor with trailing text')
            args = _split_top(inner)
            target = args[0].strip() if args else ''
            if not _IDENT_RE.fullmatch(target):
                raise FlattenDecline('accessor target not an identifier')
            val = _Vec([_marker(target, i) for i in range(4)])
            return _apply_swizzle(val, swiz) if swiz else val

    simple = re.fullmatch(r'([A-Za-z_]\w*)(?:\s*\.\s*([rgbaxyzw]+))?',
                          expr)
    if simple:
        name, swiz = simple.group(1), simple.group(2)
        if name in env:
            val = env[name]
            if val is None:
                raise FlattenDecline('uninitialised local %s' % name)
            if swiz:
                if isinstance(val, _Vec):
                    return _apply_swizzle(val, swiz)
                if isinstance(val, str) and _IDENT_RE.fullmatch(val):
                    if len(swiz) == 1:
                        return '%s.%s' % (val, swiz)
                    return _Vec(['%s.%s' % (val, ch) for ch in swiz])
                raise FlattenDecline('swizzle on a scalar')
            return val.copy() if isinstance(val, _Vec) else val
        if swiz is None:
            return name
        # A swizzle on an input or engine variable is a vector of its
        # components, so vec4(colorInput.rgb, 1.0) has four components.
        if len(swiz) == 1:
            return '%s.%s' % (name, swiz)
        return _Vec(['%s.%s' % (name, ch) for ch in swiz])

    return _resolve_expr(expr, env)


def _eval_declaration(text, env, buffer_targets):
    m = re.match(
        r'^(?:(?:const|highp|mediump|lowp)\s+)*'
        r'(float|int|bool|vec2|vec3|vec4|mat2|mat3|mat4)\s+(.+)$',
        text, re.DOTALL)
    if not m:
        return False
    typ, rest = m.group(1), m.group(2)
    vec_len = {'vec2': 2, 'vec3': 3, 'vec4': 4}.get(typ)
    for decl in _split_top(rest):
        decl = decl.strip()
        if not decl:
            continue
        dm = re.fullmatch(r'([A-Za-z_]\w*)(?:\s*=\s*(.*))?', decl,
                          re.DOTALL)
        if not dm:
            raise FlattenDecline('unrecognised declaration %r' % decl)
        name, init = dm.group(1), dm.group(2)
        if init is None:
            env[name] = _Vec([None] * vec_len) if vec_len else None
        else:
            val = _eval_expr(init, env, buffer_targets)
            if vec_len and not isinstance(val, _Vec):
                val = _Vec([val] * vec_len)
            env[name] = val.copy() if isinstance(val, _Vec) else val
    return True


def _eval_condition(cond, mode, env, buffer_targets):
    c = re.sub(r'\s+', '', cond)
    if c in ('FRAMEINDEX==0', '0==FRAMEINDEX'):
        return mode == 'seed'
    if c in ('FRAMEINDEX!=0', '0!=FRAMEINDEX'):
        return mode == 'steady'
    for sep, is_and in (('&&', True), ('||', False)):
        depth = 0
        for i, ch in enumerate(cond):
            if ch in '([{':
                depth += 1
            elif ch in ')]}':
                depth -= 1
            elif depth == 0 and cond.startswith(sep, i):
                left = _eval_condition(cond[:i], mode, env, buffer_targets)
                right = _eval_condition(cond[i + 2:], mode, env,
                                        buffer_targets)
                return (left and right) if is_and else (left or right)
    m = re.fullmatch(r'\s*(.+?)\s*(==|!=|<=|>=|<|>)\s*(.+?)\s*', cond,
                     re.DOTALL)
    if m:
        try:
            left = _eval_expr(m.group(1), env, buffer_targets)
            right = _eval_expr(m.group(3), env, buffer_targets)
        except FlattenDecline:
            raise FlattenDecline('unhandled branch %r' % cond)
        if isinstance(left, _Vec) or isinstance(right, _Vec):
            raise FlattenDecline('unhandled branch %r' % cond)
        lv, rv = _const_num(left), _const_num(right)
        if lv is None or rv is None:
            raise FlattenDecline('unhandled branch %r' % cond)
        op = m.group(2)
        return {'==': lv == rv, '!=': lv != rv, '<': lv < rv,
                '<=': lv <= rv, '>': lv > rv, '>=': lv >= rv}[op]
    raise FlattenDecline('unhandled branch %r' % cond)


def _run_statements(stmts, env, mode, buffer_targets):
    for st in stmts:
        if st[0] == 'if':
            take_then = _eval_condition(st[1], mode, env, buffer_targets)
            code = st[2] if take_then else st[3]
            if code is not None:
                _run_statements(_parse_statements(code), env, mode,
                                buffer_targets)
            continue
        text = st[1].strip()
        if text.endswith(';'):
            text = text[:-1].strip()
        if not text:
            continue
        if re.match(r'(return|break|continue|discard)\b', text):
            continue
        text = _select_frame_ternary(text, mode)
        am = re.fullmatch(
            r'([A-Za-z_]\w*)(?:\s*\.\s*([rgbaxyzw]+))?\s*'
            r'(\+=|-=|=)\s*(.+)', text, re.DOTALL)
        is_assign = am is not None
        try:
            if not is_assign and _eval_declaration(text, env, buffer_targets):
                continue
            if not is_assign:
                raise FlattenDecline('unrecognised statement %r'
                                     % ' '.join(text.split())[:80])
            name, swiz, op, rhs = (am.group(1), am.group(2), am.group(3),
                                   am.group(4))
            val = _eval_expr(rhs, env, buffer_targets)
        except FlattenDecline as exc:
            # A dead local computed from an uninitialised local (a source
            # slip in e.g. IM-EthernalWaves-Star) is not stored in the
            # accumulator output; keep it unknown rather than declining unless
            # the output channel itself depends on it.
            if 'uninitialised local' in str(exc):
                dm = re.match(
                    r'^(?:(?:const|highp|mediump|lowp)\s+)*'
                    r'(?:float|int|bool|vec[234]|mat[234])\s+([A-Za-z_]\w*)',
                    text)
                if dm and dm.group(1) != 'gl_FragColor':
                    env[dm.group(1)] = None
                    continue
                if is_assign and am.group(1) != 'gl_FragColor':
                    env[am.group(1)] = None
                    continue
            raise
        if op in ('+=', '-='):
            base = env.get(name)
            if swiz:
                cur = _apply_swizzle(base, swiz)
            else:
                cur = base
            if isinstance(cur, _Vec) or isinstance(val, _Vec):
                if isinstance(cur, _Vec) and isinstance(val, _Vec):
                    val = _binop_values(cur, val, '+' if op == '+=' else '-')
                else:
                    raise FlattenDecline('compound vector assignment')
            else:
                if not isinstance(cur, str):
                    raise FlattenDecline('compound assignment on unset value')
                sign = '+' if op == '+=' else '-'
                val = '(%s %s %s)' % (cur, sign, val)
            if swiz:
                swiz = None
                env[name] = val
                continue
        if swiz:
            base = env.get(name)
            if not isinstance(base, _Vec):
                raise FlattenDecline('component write on non-vector %s' % name)
            if len(swiz) == 1:
                if not isinstance(val, str):
                    raise FlattenDecline('non-scalar component write')
                base.comps[_SWIZZLE_IDX[swiz]] = val
            else:
                if not isinstance(val, _Vec) or len(val.comps) != len(swiz):
                    raise FlattenDecline('component vector write mismatch')
                for ch, comp in zip(swiz, val.comps):
                    base.comps[_SWIZZLE_IDX[ch]] = comp
        else:
            env[name] = val.copy() if isinstance(val, _Vec) else val


def _evaluate_block(block_code, mode, buffer_targets, base_env=None,
                    pixel=None, inputs_by_name=None):
    env = {}
    if base_env:
        env = {k: (v.copy() if isinstance(v, _Vec) else v)
               for k, v in base_env.items() if k != '__inputs__'}
    if inputs_by_name is not None:
        env['__inputs__'] = inputs_by_name
    if pixel is not None:
        px, py = pixel
        env['gl_FragCoord'] = _Vec([_fmt_num(px + 0.5), _fmt_num(py + 0.5),
                                    '0.0', '1.0'])
    _run_statements(_parse_statements(block_code), env, mode,
                    buffer_targets)
    out = env.get('gl_FragColor')
    if not isinstance(out, _Vec) or len(out.comps) != 4:
        # Some templates write a local `fragColor` and assign gl_FragColor
        # once after the PASSINDEX chain.
        local = env.get('fragColor')
        if isinstance(local, _Vec) and len(local.comps) == 4:
            out = local
    if not isinstance(out, _Vec) or len(out.comps) != 4:
        raise FlattenDecline('accumulator pass does not write gl_FragColor '
                             'as a vec4')
    return out


# --- pass-branch extraction from main() ------------------------------------

def _scan_pass_branches(code, start, end):
    """Find top-level PASSINDEX if-blocks and a final else-block in main."""
    explicit = {}
    else_block = None
    depth = 0
    for m in re.finditer(r'[{}]|\bif\b|\belse\b', code[start:end]):
        tok = m.group(0)
        pos = start + m.start()
        if tok == '{':
            depth += 1
            continue
        if tok == '}':
            depth -= 1
            continue
        if depth != 0:
            continue
        if tok == 'if':
            cond, bo, bc = _parse_if_at(code, pos, end)
            if 'PASSINDEX' not in cond:
                continue
            cm = re.fullmatch(r'\s*PASSINDEX\s*==\s*(\d+)\s*', cond)
            if not cm:
                raise FlattenDecline('unhandled PASSINDEX condition %r'
                                     % cond)
            idx = int(cm.group(1))
            explicit[idx] = {'start': pos, 'open': bo, 'close': bc}
        elif tok == 'else':
            j = _skip_ws(code, pos + 4, end)
            if re.match(r'if\b', code[j:]):
                continue
            if j >= end or code[j] != '{':
                raise FlattenDecline('else without a block')
            bc = _match_brace(code, j, end)
            else_block = {'start': pos, 'open': j, 'close': bc}
    return explicit, else_block


def _input_ref(expr, inputs_by_name):
    """Return the canonical input reference for `expr`, or None.

    Accepts a scalar input name, or a component swizzle of a non-scalar input
    such as `mainLightColor.rgb`'s components `mainLightColor.r`.
    """
    t = _strip_outer_parens(expr)
    if t in inputs_by_name:
        return t
    m = re.fullmatch(r'([A-Za-z_]\w*)\s*\.\s*([rgbaxyzw]+)', t)
    if m and m.group(1) in inputs_by_name:
        return '%s.%s' % (m.group(1), m.group(2))
    return None


def _base_input(name):
    return name.split('.', 1)[0]


def _substitute_markers(expr, buffer_map):
    """Replace flattened-buffer markers with their mapped expressions."""
    if not buffer_map or not isinstance(expr, str):
        return expr
    by_safe = {}
    for target, pmap in buffer_map.items():
        exprs = pmap.get((0, 0))
        if exprs is None and pmap:
            exprs = next(iter(pmap.values()))
        if exprs is not None:
            by_safe[_safe_target(target)] = exprs

    def repl(m):
        exprs = by_safe.get(m.group(1))
        idx = int(m.group(2))
        if exprs is None or idx >= len(exprs) or exprs[idx] is None:
            return m.group(0)
        return '(%s)' % exprs[idx]

    return re.sub(r'__BUF_([A-Za-z0-9_]+)_(\d+)__', repl, expr)


def _split_top_all(text, sep):
    parts, cur, depth = [], '', 0
    for ch in text:
        if ch in '([{':
            depth += 1
        elif ch in ')]}':
            depth -= 1
        if ch == sep and depth == 0:
            parts.append(cur)
            cur = ''
        else:
            cur += ch
    parts.append(cur)
    return parts


def _is_marker_text(text, target, idx=None):
    t = _strip_outer_parens(text)
    if idx is None:
        return bool(_marker_re(target).fullmatch(t))
    return t == _marker(target, idx)


def _linear_easing(st_clean, target, idx, inputs_by_name):
    """Parse `prev + (target - prev) * factor` as an easing channel."""
    split = _split_top_binary(st_clean, '+-')
    if not split:
        return None
    left, op, right = split
    if op != '+':
        return None
    if not _is_marker_text(left, target, idx):
        return None
    term = _strip_outer_parens(right)
    factors = [f.strip() for f in _split_top_all(term, '*')]
    if len(factors) != 2:
        return None
    diff_idx = None
    for i, f in enumerate(factors):
        fs = _strip_outer_parens(f)
        minus = _split_top_binary(fs, '+-')
        if minus and minus[1] == '-':
            a, b = minus[0], minus[2]
            if (_is_marker_text(b, target, idx)
                    and _input_ref(a, inputs_by_name)):
                diff_idx = i
                target_ref = _input_ref(a, inputs_by_name)
                break
    if diff_idx is None:
        return None
    factor = _strip_outer_parens(factors[1 - diff_idx])
    if not re.search(r'\bTIMEDELTA\b', factor):
        raise FlattenDecline('easing factor is not a frame-delta expression')
    return target_ref, factor


def _integration_rate(st_clean, target, idx):
    """Return the rate expression from `prev + rate * TIMEDELTA`, or None."""
    split = _split_top_binary(st_clean, '+-')
    if not split:
        return None
    left, op, right = split
    if op != '+':
        return None
    if _is_marker_text(left, target, idx):
        term = right
    elif _is_marker_text(right, target, idx):
        term = left
    else:
        return None
    term = _strip_outer_parens(term)
    factors = [f.strip() for f in _split_top_all(term, '*')]
    td = [i for i, f in enumerate(factors)
          if re.fullmatch(r'\(?\s*TIMEDELTA\s*\)?', f.strip())]
    if len(td) != 1:
        return None
    rest = [f.strip() for i, f in enumerate(factors) if i != td[0]]
    if not rest:
        return None
    return ' * '.join('(%s)' % _strip_outer_parens(f) for f in rest)


def _rate_input_ref(ref, inputs_by_name):
    """Return (mapped_expr, input_name) for an integration rate input.

    Speed-style names stay as references (the generator bakes them per rule
    4). A rate input whose name lacks a speed keyword is semantically a speed
    too (e.g. timeScale, viewRotationFactorInput), so bake its default literal
    here and let the unused knob be dropped.
    """
    base = _base_input(ref)
    if _is_speed_name(base):
        return ref, base
    raw = inputs_by_name.get(base, {}).get('DEFAULT')
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return _fmt_num(float(raw)), base
    return None


def _classify_rate(rate, target, idx, inputs_by_name, buffer_map):
    """Classify an integration rate; returns (expression, detail)."""
    rate = _strip_outer_parens(_substitute_markers(rate, buffer_map))
    shape = _call_shape(rate)
    if shape and shape[0] == 'mix' and shape[2] == len(rate):
        args = _split_top(shape[1])
        if len(args) == 3:
            a, b, c = [x.strip() for x in args]
            ref = _input_ref(b, inputs_by_name)
            if _is_marker_text(a, target) and ref:
                mapped = _rate_input_ref(ref, inputs_by_name)
                if not mapped:
                    raise FlattenDecline(
                        '%s channel %d rate does not ease toward a '
                        'speed-style input' % (target, idx))
                if not re.search(r'\bTIMEDELTA\b', c):
                    raise FlattenDecline('integration rate factor is not a '
                                         'frame-delta expression')
                return mapped[0], ('speed', mapped[0], c, mapped[1])
    ref = _input_ref(rate, inputs_by_name)
    if ref:
        mapped = _rate_input_ref(ref, inputs_by_name)
        if mapped:
            return mapped[0], ('speed', mapped[0], None, mapped[1])
    if ('__BUF_' not in rate
            and not re.search(r'\b(TIMEDELTA|FRAMEINDEX|PASSINDEX)\b',
                              rate)
            and re.fullmatch(r'[A-Za-z0-9_.\s+\-*/()]+', rate)):
        tokens = re.findall(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)?', rate)
        speed_found = []
        for tok in tokens:
            base = _base_input(tok)
            if base in inputs_by_name:
                if _is_speed_name(base):
                    speed_found.append(base)
            elif base in ('min', 'max', 'clamp', 'abs'):
                continue
            else:
                raise FlattenDecline('%s channel %d rate does not ease '
                                     'toward a speed-style input'
                                     % (target, idx))
        if speed_found:
            return rate, ('rate', rate, None, speed_found)
    raise FlattenDecline('%s channel %d rate does not ease toward '
                         'a speed-style input' % (target, idx))


def _classify_channel(st, sd, target, idx, inputs_by_name, buffer_map=None):
    """Return (kind, expression, detail) for one accumulator channel."""
    marker_re = _marker_re(target, idx)
    st_clean = _strip_outer_parens(st) if isinstance(st, str) else st

    # constant channel
    if st is None:
        if _is_number(sd):
            return 'constant', _strip_outer_parens(sd), None
        raise FlattenDecline('%s channel %d is unset' % (target, idx))
    if _is_number(st_clean):
        return 'constant', st_clean, None

    # easing channel: mix(prev_channel, input, frame_delta_factor)
    shape = _call_shape(st_clean)
    if shape and shape[0] == 'mix' and shape[2] == len(st_clean):
        args = _split_top(shape[1])
        if len(args) == 3:
            a, b, c = [x.strip() for x in args]
            if marker_re.fullmatch(_strip_outer_parens(a)):
                b_clean = _input_ref(b, inputs_by_name)
                if b_clean:
                    if not re.search(r'\bTIMEDELTA\b', c):
                        raise FlattenDecline('easing factor is not a '
                                             'frame-delta expression')
                    return 'easing', b_clean, ('factor', c)
                b_expr = _strip_outer_parens(b)
                if (re.search(r'\bfftTex\b', b_expr)
                        and '__BUF_' not in b_expr
                        and not re.search(
                            r'\b(FRAMEINDEX|TIMEDELTA|PASSINDEX)\b', b_expr)
                        and re.fullmatch(r'[A-Za-z0-9_.\s,+\-*/()]+',
                                         b_expr)):
                    if not re.search(r'\bTIMEDELTA\b', c):
                        raise FlattenDecline('easing factor is not a '
                                             'frame-delta expression')
                    return 'easing', b_expr, ('factor', c)
                if _is_number(b):
                    if not re.search(r'\bTIMEDELTA\b', c):
                        raise FlattenDecline('easing factor is not a '
                                             'frame-delta expression')
                    return 'constant', _strip_outer_parens(b), ('factor', c)

    # A constant expression over baked (non-float) inputs is a constant
    # channel after the input substitution (e.g. float(colorPalette)).
    if '__BUF_' not in st_clean:
        toks = [t for t in re.findall(r'[A-Za-z_]\w*', st_clean)
                if t not in ('float', 'int', 'bool', 'vec2', 'vec3', 'vec4',
                             'min', 'max', 'clamp', 'abs')]
        if toks and all(_base_input(t) in inputs_by_name
                        and str(inputs_by_name[_base_input(t)].get(
                            'TYPE', 'float')).lower() != 'float'
                        for t in toks):
            return 'constant', st_clean, None

    # easing channel written out: prev + (input - prev) * factor
    linear = _linear_easing(st_clean, target, idx, inputs_by_name)
    if linear is not None:
        target_ref, factor = linear
        return 'easing', target_ref, ('factor', factor)

    # integration channel: prev_channel + rate * TIMEDELTA
    rate = _integration_rate(st_clean, target, idx)
    if rate is not None:
        speed_expr, detail = _classify_rate(
            rate, target, idx, inputs_by_name, buffer_map)
        if ' * ' in speed_expr or '/' in speed_expr:
            mapped = '(TIME * (%s))' % speed_expr
        else:
            mapped = '(TIME * %s)' % speed_expr
        return 'integration', mapped, detail

    raise FlattenDecline('%s channel %d is neither easing nor integration'
                         % (target, idx))


def _factor_inputs(factor, inputs_by_name):
    found = set()
    for m in _TOKEN_RE.finditer(factor or ''):
        if m.group(1) in inputs_by_name:
            found.add(m.group(1))
    return found


def _seed_transient(target, idx, kind, mapped, sd, detail, inputs_by_name):
    """Describe a dropped first-frame seed value when it differs from time 0."""
    letter = 'rgba'[idx]
    base = _base_input(mapped) if isinstance(mapped, str) else mapped
    entry = inputs_by_name.get(base, {})
    raw_default = entry.get('DEFAULT', 0.0)
    default = (float(raw_default) if isinstance(raw_default, (int, float))
               and not isinstance(raw_default, bool) else None)
    if kind == 'easing':
        if default is not None and _is_number(sd):
            seed = _number(sd)
            if abs(seed - default) > 1e-9:
                return ('%s channel %s seeded at %s, source default %s = %s'
                        % (target, letter, _fmt_num(seed), mapped,
                           _fmt_num(default)))
        elif isinstance(sd, str) and _strip_outer_parens(sd) not in (
                mapped, '', '0.0', '0'):
            other = _strip_outer_parens(sd)
            if other in inputs_by_name and default is not None:
                od_raw = inputs_by_name[other].get('DEFAULT', 0.0)
                if isinstance(od_raw, (int, float)) and \
                        not isinstance(od_raw, bool):
                    od = float(od_raw)
                    if abs(od - default) > 1e-9:
                        return ('%s channel %s seeded at %s default %s, '
                                'source default %s = %s'
                                % (target, letter, other, _fmt_num(od),
                                   mapped, _fmt_num(default)))
    elif kind == 'integration':
        if _is_number(sd) and abs(_number(sd)) > 1e-9:
            return ('%s channel %s seeded at %s; flattened value starts at 0'
                    % (target, letter, _fmt_num(_number(sd))))
    elif kind == 'constant':
        if _is_number(sd) and _is_number(mapped):
            if abs(_number(sd) - _number(mapped)) > 1e-9:
                return ('%s channel %s seeded at %s, steady constant %s'
                        % (target, letter, _fmt_num(_number(sd)),
                           _fmt_num(_number(mapped))))
    return None


def _deviations_comment(smoothing_names, speed_names, transients,
                        inputs_by_name):
    lines = ['// DEVIATIONS: scalar accumulator buffer flattening.']
    bits = []
    for name in sorted(smoothing_names):
        default = float(inputs_by_name[name].get('DEFAULT', 1.0))
        inv = (1.0 / default) if default else None
        inv_s = _fmt_num(inv) if inv is not None else 'undefined'
        bits.append('%s default %s (inverse ~%s s)'
                    % (name, _fmt_num(default), inv_s))
    if bits:
        lines.append(
            '// - smoothing dropped: eased knob values read their inputs '
            'directly (instant response); source eased them over roughly the '
            'inverse of the transition-smoothness input: ' + '; '.join(bits)
            + '.')
    else:
        lines.append(
            '// - smoothing dropped: eased knob values read their inputs '
            'directly (instant response); source eased them with a '
            'frame-delta factor.')
    speed_bits = ['%s fixed at source default %s'
                  % (name, _fmt_num(inputs_by_name[name].get('DEFAULT', 0.0)))
                  for name in sorted(speed_names)]
    if speed_bits:
        lines.append(
            '// - speed baked: ' + '; '.join(speed_bits)
            + ' (rule 4: no custom speed parameter; animation driven by '
            'native time).')
    else:
        lines.append(
            '// - speed baked: no speed-style input in the flattened '
            'accumulators.')
    if transients:
        for t in transients:
            lines.append(
                '// - first-frame transient dropped: ' + t
                + ' (the first-frame seed branch is removed).')
    else:
        lines.append(
            '// - first-frame transient dropped: none beyond the seed frame; '
            'first-frame seed branches are removed and time 0 matches the '
            'flattened expressions.')
    return '\n'.join(lines) + '\n\n'


def _rewrite_final_reads(final_text, buffer_map, buffer_sizes=None):
    code = code_only(final_text)
    buffer_sizes = buffer_sizes or {}
    out = []
    i = 0
    pat = re.compile(r'\b(IMG_NORM_PIXEL|IMG_THIS_PIXEL|IMG_PIXEL)\s*\(')
    while True:
        m = pat.search(code, i)
        if not m:
            out.append(final_text[i:])
            break
        out.append(final_text[i:m.start()])
        open_idx = code.find('(', m.start())
        close = _match_paren(code, open_idx, len(code))
        inner = code[open_idx + 1:close - 1]
        args = _split_top(inner)
        target = args[0].strip() if args else ''
        if target not in buffer_map:
            out.append(final_text[m.start():close])
            i = close
            continue
        w, h = buffer_sizes.get(target, (1, 1))
        if m.group(1) == 'IMG_THIS_PIXEL':
            if (w, h) != (1, 1):
                raise FlattenDecline('buffer read is not a whole-pixel read')
            pixel = (0, 0)
        else:
            if len(args) < 2:
                raise FlattenDecline('buffer read is not a whole-pixel read')
            coords = _const_vec2(args[1])
            if coords is None:
                raise FlattenDecline('buffer read is not a whole-pixel read')
            cx, cy = coords
            if m.group(1) == 'IMG_NORM_PIXEL':
                px = max(0, min(w - 1, int(cx * w)))
                py = max(0, min(h - 1, int(cy * h)))
            else:
                px = max(0, min(w - 1, int(cx)))
                py = max(0, min(h - 1, int(cy)))
            pixel = (px, py)
        pmap = buffer_map[target]
        exprs = pmap.get(pixel)
        if exprs is None:
            raise FlattenDecline('buffer read is not a whole-pixel read')
        out.append('vec4(%s)' % ', '.join(exprs))
        i = close
    return ''.join(out)


_FUNC_SIG_RE = re.compile(
    r'\b(?:void|float|int|bool|vec2|vec3|vec4|mat2|mat3|mat4)\s+'
    r'[A-Za-z_]\w*\s*\(([^()]*)\)\s*\{')
_PARAM_NAME_RE = re.compile(r'([A-Za-z_]\w*)\s*$')


def _rename_parameter_shadows(body, input_names):
    """Rename helper-function parameters that share an input name.

    The converter's _replace_scoped treats a declaration inside a parameter
    list as global scope (it sits before the body brace), so a helper like
    `float glow(float radius, float intensity)` made every knob and baked-input
    substitution plain across the whole file. Renaming only the helper's own
    parameter and its uses keeps that function's arithmetic intact and lets
    the converter wrap/bake the real input references in main().
    """
    code = code_only(body)
    edits = []
    for m in _FUNC_SIG_RE.finditer(code):
        params = m.group(1)
        p_start = m.start(1)
        renames = {}
        for part in _split_top(params):
            pm = _PARAM_NAME_RE.search(part.strip())
            if not pm:
                continue
            old = pm.group(1)
            if old in input_names and old not in renames:
                renames[old] = None
        if not renames:
            continue
        open_idx = code.find('{', m.end(1))
        close = _match_brace(code, open_idx, len(code))
        sig_text = code[m.start():close]
        func_text = body[m.start():close]
        for old in list(renames):
            new = old + '_local'
            n = 1
            while (new in input_names
                   or re.search(r'\b' + re.escape(new) + r'\b', sig_text)):
                new = '%s_local_%d' % (old, n)
                n += 1
            renames[old] = new
        new_sig = func_text
        for old, new in renames.items():
            new_sig = re.sub(r'(?<![\w.])' + re.escape(old) + r'\b',
                             new, new_sig)
        edits.append((m.start(), close, new_sig))
    for start, end, text in sorted(edits, reverse=True):
        body = body[:start] + text + body[end:]
    return body


def _find_main(code):
    m = re.search(r'\bvoid\s+main\s*\(\s*(?:void)?\s*\)\s*\{', code)
    if not m:
        raise FlattenDecline('no main() to flatten into')
    open_idx = m.end() - 1
    close = _match_brace(code, open_idx, len(code))
    return open_idx, close


def _helper_return_expr(block, mode):
    """Return the chosen return expression of a simple frame-branch helper."""
    try:
        stmts = _parse_statements(block)
    except FlattenDecline:
        return None

    def walk(sts):
        for st in sts:
            if st[0] == 'if':
                cond = re.sub(r'\s+', '', st[1])
                if cond in ('FRAMEINDEX==0', '0==FRAMEINDEX'):
                    if mode == 'seed':
                        r = walk(_parse_statements(st[2]))
                        if r is not None:
                            return r
                    if st[3] is not None:
                        r = walk(_parse_statements(st[3]))
                        if r is not None:
                            return r
                    continue
                if cond in ('FRAMEINDEX!=0', '0!=FRAMEINDEX'):
                    if mode == 'steady':
                        r = walk(_parse_statements(st[2]))
                        if r is not None:
                            return r
                    if st[3] is not None:
                        r = walk(_parse_statements(st[3]))
                        if r is not None:
                            return r
                    continue
                return None
            if st[0] == 'stmt':
                text = st[1].strip()
                if text.startswith('return'):
                    return text[6:].strip().rstrip(';').strip()
        return None

    return walk(stmts)


def _collect_simple_helpers(code):
    """Collect scalar/vector helpers with a FRAMEINDEX seed/steady return."""
    helpers = {}
    pat = re.compile(
        r'\b(?:float|vec[234])\s+([A-Za-z_]\w*)\s*\(([^()]*)\)\s*\{')
    for m in list(pat.finditer(code)):
        name = m.group(1)
        if name in ('main', 'if', 'for', 'while'):
            continue
        open_idx = code.find('{', m.end() - 1)
        try:
            close = _match_brace(code, open_idx, len(code))
        except FlattenDecline:
            continue
        block = code[open_idx + 1:close - 1]
        params = []
        ok = True
        for part in _split_top(m.group(2)):
            part = part.strip()
            if not part:
                continue
            pm = re.search(r'([A-Za-z_]\w*)\s*$', part)
            if not pm:
                ok = False
                break
            params.append(pm.group(1))
        if not ok:
            continue
        seed = _helper_return_expr(block, 'seed')
        steady = _helper_return_expr(block, 'steady')
        if seed and steady:
            helpers[name] = (params, seed, steady)
    return helpers


def _expand_helper_calls(code, helpers, mode):
    if not helpers:
        return code
    pat = re.compile(r'(?<![\w.])([A-Za-z_]\w*)\s*\(')
    for _ in range(20):
        changed = False
        pos = 0
        while True:
            m = pat.search(code, pos)
            if not m:
                break
            name = m.group(1)
            if name not in helpers:
                pos = m.start() + 1
                continue
            open_idx = code.find('(', m.start())
            try:
                close = _match_paren(code, open_idx, len(code))
            except FlattenDecline:
                pos = m.start() + 1
                continue
            args = _split_top(code[open_idx + 1:close - 1])
            params, seed, steady = helpers[name]
            if len(args) != len(params):
                pos = m.start() + 1
                continue
            expr = seed if mode == 'seed' else steady
            for param, arg in zip(params, args):
                expr = re.sub(r'\b' + re.escape(param) + r'\b',
                              '(' + arg.strip() + ')', expr)
            code = code[:m.start()] + '(' + expr + ')' + code[close:]
            changed = True
            pos = m.start()
        if not changed:
            break
    return code


def _host_var_spans(prelude_code):
    """Spans (and declared names) of prelude statements using host frame vars."""
    spans = []
    names = set()
    i, n = 0, len(prelude_code)
    while i < n:
        while i < n and prelude_code[i].isspace():
            i += 1
        if i >= n:
            break
        try:
            j = _stmt_end(prelude_code, i, n)
        except FlattenDecline:
            break
        text = prelude_code[i:j]
        if re.search(r'\b(FRAMEINDEX|TIMEDELTA|PASSINDEX)\b', text):
            spans.append((i, j))
            dm = re.match(
                r'\s*(?:const\s+)?(?:float|int|bool|vec[234])\s+'
                r'([A-Za-z_]\w*)', text)
            if dm:
                names.add(dm.group(1))
        i = j
    return spans, names


def _eval_prelude(prelude_code, mode, buffer_targets):
    """Evaluate simple declarations before the PASSINDEX chain (e.g. a shared
    smoothing factor); statements the evaluator cannot handle are skipped,
    leaving them untouched in the body."""
    env = {}
    try:
        stmts = _parse_statements(prelude_code)
    except FlattenDecline:
        return env
    for st in stmts:
        if st[0] != 'stmt':
            continue
        try:
            _run_statements([st], env, mode, buffer_targets)
        except FlattenDecline:
            continue
    return env


def flatten_scalar_accumulators(body, header, buffers):
    """Flatten the tiny scalar accumulator buffers into the final pass.

    `buffers` is the list from classify_isf_targets: (pass_index, target, pass).
    Raises FlattenDecline on anything not classified with certainty.
    """
    inputs_by_name = {
        inp['NAME']: inp for inp in (header.get('INPUTS') or [])
        if isinstance(inp, dict) and inp.get('NAME')
    }
    buffer_targets = {name for _, name, _ in buffers}
    code = code_only(body)
    main_open, main_close = _find_main(code)
    passes = header.get('PASSES') or []
    explicit, else_block = _scan_pass_branches(code, main_open + 1,
                                               main_close - 1)
    final_index = len(passes) - 1
    final_rec = explicit.get(final_index) or else_block
    if final_rec is None:
        raise FlattenDecline('final pass block not found')

    all_recs = list(explicit.values())
    if else_block is not None:
        all_recs.append(else_block)
    chain_start = min(r['start'] for r in all_recs)
    chain_end = max(r['close'] for r in all_recs)
    prelude_code = code[main_open + 1:chain_start]
    prelude_seed = _eval_prelude(prelude_code, 'seed', buffer_targets)
    prelude_steady = _eval_prelude(prelude_code, 'steady', buffer_targets)
    helpers = _collect_simple_helpers(code)

    buffer_map = {}
    buffer_sizes = {}
    smoothing_names = set()
    speed_names = set()
    transients = []
    seen_indices = set()
    for pidx, target, pentry in buffers:
        if pidx in seen_indices:
            continue
        seen_indices.add(pidx)
        rec = explicit.get(pidx)
        if rec is None:
            raise FlattenDecline('no PASSINDEX branch for buffer %s' % target)
        w = pentry.get('WIDTH', 1) or 1
        h = pentry.get('HEIGHT', 1) or 1
        buffer_sizes[target] = (int(w), int(h))
        block_code = code[rec['open'] + 1:rec['close'] - 1]
        steady_block = _expand_helper_calls(block_code, helpers, 'steady')
        seed_block = _expand_helper_calls(block_code, helpers, 'seed')
        pmap = {}
        for py in range(int(h)):
            for px in range(int(w)):
                steady = _evaluate_block(
                    steady_block, 'steady', buffer_targets, prelude_steady,
                    pixel=(px, py), inputs_by_name=inputs_by_name)
                seed = _evaluate_block(
                    seed_block, 'seed', buffer_targets, prelude_seed,
                    pixel=(px, py), inputs_by_name=inputs_by_name)
                exprs = []
                for idx in range(4):
                    st = steady.comps[idx]
                    sd = seed.comps[idx]
                    kind, mapped, detail = _classify_channel(
                        st, sd, target, idx, inputs_by_name, buffer_map)
                    exprs.append(mapped)
                    if kind == 'easing':
                        smoothing_names |= _factor_inputs(
                            detail[1] if detail else '', inputs_by_name)
                        if _is_speed_name(_base_input(mapped)):
                            speed_names.add(_base_input(mapped))
                    elif kind == 'constant' and detail:
                        smoothing_names |= _factor_inputs(
                            detail[1] if detail else '', inputs_by_name)
                    elif kind == 'integration':
                        speed_expr = detail[1]
                        factor = detail[2] if len(detail) > 2 else None
                        if detail[0] == 'rate':
                            for nm in detail[3]:
                                speed_names.add(nm)
                        else:
                            nm = detail[3] if len(detail) > 3 else speed_expr
                            if nm in inputs_by_name:
                                speed_names.add(nm)
                        if factor:
                            smoothing_names |= _factor_inputs(
                                factor, inputs_by_name)
                    t = _seed_transient(target, idx, kind, mapped, sd,
                                        detail, inputs_by_name)
                    if t:
                        transients.append(t)
                pmap[(px, py)] = exprs
        buffer_map[target] = pmap

    # Every speed-style header input is baked (rule 4) whether it is an
    # integration rate or an eased speed channel; list it unless the smoothing
    # deviation already names it.
    speed_names |= ({name for name in inputs_by_name
                     if _is_speed_name(name)} - smoothing_names)

    final_text = body[final_rec['open'] + 1:final_rec['close'] - 1]
    final_text = _rewrite_final_reads(final_text, buffer_map, buffer_sizes)
    if buffer_targets & set(re.findall(
            r'\bIMG_(?:NORM_PIXEL|THIS_PIXEL|PIXEL)\s*\(\s*(\w+)',
            code_only(final_text))):
        raise FlattenDecline('unreplaced buffer read in final pass')

    prelude_text = body[main_open + 1:chain_start]
    spans, removed_vars = _host_var_spans(prelude_code)
    for s, e in reversed(spans):
        prelude_text = prelude_text[:s] + prelude_text[e:]
    final_code = code_only(final_text)
    for var in removed_vars:
        if re.search(r'\b' + re.escape(var) + r'\b', final_code):
            raise FlattenDecline('host frame variable survives flattening')

    main_body = (prelude_text + final_text
                 + body[chain_end:main_close - 1])
    new_body = body[:main_open + 1] + main_body + body[main_close - 1:]

    # A helper that read host frame variables was inlined into the deleted
    # accumulator passes; drop its definition when the final pass no longer
    # calls it, otherwise host variables would survive in the output.
    for name in list(helpers):
        new_code = code_only(new_body)
        pat = re.compile(
            r'\b(?:float|vec[234])\s+' + re.escape(name)
            + r'\s*\([^()]*\)\s*\{')
        m = pat.search(new_code)
        if not m:
            continue
        open_idx = new_code.find('{', m.end() - 1)
        close = _match_brace(new_code, open_idx, len(new_code))
        if not re.search(r'\b(FRAMEINDEX|TIMEDELTA|PASSINDEX)\b',
                         new_code[m.start():close]):
            continue
        outside = new_code[:m.start()] + new_code[close:]
        if re.search(r'(?<![\w.])' + re.escape(name) + r'\s*\(', outside):
            raise FlattenDecline('host frame variable survives flattening')
        new_body = new_body[:m.start()] + new_body[close:]

    new_body = _rename_parameter_shadows(new_body, set(inputs_by_name))
    if re.search(r'\b(FRAMEINDEX|TIMEDELTA|PASSINDEX)\b',
                 code_only(new_body)):
        raise FlattenDecline('host frame variable survives flattening')
    comment = _deviations_comment(smoothing_names, speed_names, transients,
                                  inputs_by_name)
    return new_body, comment
