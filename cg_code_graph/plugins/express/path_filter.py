"""Early-return path filters on Elysia hooks and Express / Hono middleware (#186).

A hook that returns before its check when the request path is outside a simple
literal filter guards only the routes that match. A path check that is present
but not one of those forms is `unknown`: the hook stays on every route in scope.
"""
from __future__ import annotations

import re

# Path-like receivers named in the issue, plus the usual request aliases.
_PATH_EXPR = re.compile(
    r"""(?x)
    (?:
        new\s+URL\s*\(\s*(?:request|req)\.url\s*\)\s*\.\s*pathname
      | (?:request|req)\.url
      | (?:c\s*\.\s*)?req\s*\.\s*path
      | (?:url|uri)\s*\.\s*pathname
      | \b(?:pathname|path|url|uri)\b
    )
    """
)
_PATH_HINT = re.compile(
    r"\b(?:pathname|request\.url|req\.url|req\.path|c\.req\.path|url\.pathname)\b"
    r"|new\s+URL\s*\("
)
_STR = r"""(?:'([^'\\]*(?:\\.[^'\\]*)*)'|"([^"\\]*(?:\\.[^"\\]*)*)"|`([^`\\]*(?:\\.[^`\\]*)*)`)"""
_IDENT = r"[A-Za-z_$][\w$]*"
_STARTS = re.compile(rf"(?P<neg>!\s*)?(?P<expr>.+?)\s*\??\.\s*startsWith\s*\(\s*{_STR}\s*\)\s*$")
_EQ = re.compile(rf"(?P<expr>.+?)\s*(?P<op>===|!==|==|!=)\s*{_STR}\s*$")
_EQ_REV = re.compile(rf"{_STR}\s*(?P<op>===|!==|==|!=)\s*(?P<expr>.+?)\s*$")
_INCLUDES = re.compile(rf"(?P<neg>!\s*)?(?P<recv>.+?)\s*\??\.\s*includes\s*\(\s*(?P<arg>.+?)\s*\)\s*$")
_TEST = re.compile(rf"(?P<neg>!\s*)?(?P<re>/(?:\\.|[^/\\])+/[gimsuy]*)\s*\.\s*test\s*\(\s*(?P<expr>.+?)\s*\)\s*$")
_TEST_IDENT = re.compile(rf"(?P<neg>!\s*)?(?P<name>{_IDENT})\s*\.\s*test\s*\(\s*(?P<expr>.+?)\s*\)\s*$")
_ARR_LIT = re.compile(r"^\[(.*)\]$", re.S)
_BIND = re.compile(
    rf"^(?:const|let|var)\s+(?P<name>{_IDENT})\s*=\s*(?P<expr>.+?)\s*;?\s*$",
    re.S,
)
def parse_path_filter(src: str, file_src: str = "") -> dict | None:
    """Filter from the first statement of a hook / middleware body.

    Returns None when the top of the function is not a path early-return.
    `{"scope": "known", ...}` when the filter is a simple literal form.
    `{"scope": "unknown"}` when an early return tests the path in a form that
    cannot be evaluated statically.
    """
    body = _strip_body(src)
    if not body:
        return None
    aliases: dict[str, str] = {}
    rest = body
    while True:
        stmt, rest = _next_stmt(rest)
        if stmt is None:
            return None
        bind = _BIND.match(stmt.strip())
        if bind:
            if _is_path_expr(bind.group("expr"), aliases):
                aliases[bind.group("name")] = bind.group("expr")
            continue
        cond, early = _if_early_return(stmt)
        if cond is None or not early:
            return None
        parsed = _parse_cond(cond, aliases, file_src)
        if parsed is not None:
            return parsed
        if _PATH_HINT.search(cond) or any(a in cond for a in aliases):
            return {"scope": "unknown"}
        return None


def filter_applies(filt: dict | None, uri: str) -> bool | None:
    """True / False when the filter is known; None when the hook may or may not apply."""
    if not filt:
        return True
    if filt.get("scope") == "unknown":
        return None
    hit = _matches(filt, uri or "")
    return (not hit) if filt.get("skip") else hit


def _matches(filt: dict, uri: str) -> bool:
    op, value = filt.get("op"), filt.get("value")
    path = uri or ""
    if op == "prefix":
        p = (value or "").rstrip("/") or "/"
        return path == p or path.startswith(p + "/") if p != "/" else path.startswith("/")
    if op == "eq":
        return path == value
    if op == "includes":
        return (value or "") in path
    if op == "regex":
        try:
            return re.search(value, path) is not None
        except re.error:
            return False
    if op == "in":
        return path in (value or [])
    return False


def _parse_cond(cond: str, aliases: dict[str, str], file_src: str) -> dict | None:
    c = cond.strip()
    flipped = False
    while True:
        c = _unwrap_parens(c)
        if c.startswith("!") and not c.startswith("!="):
            flipped = not flipped
            c = c[1:].strip()
            continue
        break
    # startsWith
    m = _STARTS.match(c)
    if m and _is_path_expr(m.group("expr"), aliases):
        lit = _lit(m)
        if lit is None:
            return None
        # `if (!path.startsWith('/x')) return` → hook runs on the prefix
        return _flip({"scope": "known", "op": "prefix", "value": lit, "skip": not bool(m.group("neg"))}, flipped)
    # equality
    m = _EQ.match(c) or _EQ_REV.match(c)
    if m and _is_path_expr(m.group("expr"), aliases):
        lit = _lit(m)
        if lit is None:
            return None
        negated = m.group("op") in ("!==", "!=")
        # `if (path === '/health') return` skips /health; `if (path !== '/health') return` guards /health
        return _flip({"scope": "known", "op": "eq", "value": lit, "skip": not negated}, flipped)
    # includes: path.includes('/x') or ARR.includes(path)
    m = _INCLUDES.match(c)
    if m:
        recv, arg = m.group("recv").strip(), m.group("arg").strip()
        skip = not bool(m.group("neg"))
        if _is_path_expr(recv, aliases):
            lit = _string_lit(arg)
            if lit is None:
                return None
            return _flip({"scope": "known", "op": "includes", "value": lit, "skip": skip}, flipped)
        if _is_path_expr(arg, aliases):
            names = _array_strings(recv, file_src)
            if names is None:
                return None
            return _flip({"scope": "known", "op": "in", "value": names, "skip": skip}, flipped)
    # regex .test(path)
    m = _TEST.match(c)
    if m and _is_path_expr(m.group("expr"), aliases):
        py = _js_regex(m.group("re"))
        if py is None:
            return None
        return _flip({"scope": "known", "op": "regex", "value": py, "skip": not bool(m.group("neg"))}, flipped)
    m = _TEST_IDENT.match(c)
    if m and _is_path_expr(m.group("expr"), aliases):
        raw = _const_regex(m.group("name"), file_src)
        py = _js_regex(raw) if raw else None
        if py is None:
            return None
        return _flip({"scope": "known", "op": "regex", "value": py, "skip": not bool(m.group("neg"))}, flipped)
    return None


def _flip(parsed: dict, flipped: bool) -> dict:
    if flipped:
        parsed["skip"] = not parsed["skip"]
    return parsed


def _is_path_expr(expr: str, aliases: dict[str, str]) -> bool:
    e = _unwrap_parens(expr.strip())
    if e in aliases:
        return True
    return bool(_PATH_EXPR.fullmatch(e))


def _strip_body(src: str) -> str:
    s = (src or "").strip()
    if s.startswith("{"):
        s = s[1:]
        if s.endswith("}"):
            s = s[:-1]
    return s.strip()


def _next_stmt(src: str) -> tuple[str | None, str]:
    s = src.lstrip()
    if not s:
        return None, ""
    if s.startswith("//"):
        nl = s.find("\n")
        return _next_stmt("" if nl < 0 else s[nl + 1:])
    if s.startswith("/*"):
        end = s.find("*/")
        return _next_stmt("" if end < 0 else s[end + 2:])
    # if (...) ...  — take the if and its consequent as one statement
    if s.startswith("if"):
        i = s.find("(")
        if i < 0:
            return None, ""
        close = _match_pair(s, i, "(", ")")
        if close < 0:
            return None, ""
        j = close + 1
        while j < len(s) and s[j] in " \t\r\n":
            j += 1
        if j < len(s) and s[j] == "{":
            end = _match_pair(s, j, "{", "}")
            if end < 0:
                return s, ""
            return s[:end + 1], s[end + 1:]
        # single-statement consequent, through `;` or newline
        k = j
        while k < len(s) and s[k] not in ";\n":
            k += 1
        if k < len(s) and s[k] == ";":
            k += 1
        return s[:k], s[k:]
    # other statement: through `;` at depth 0, or a block
    depth_p = depth_b = depth_c = 0
    for i, ch in enumerate(s):
        if ch == "(":
            depth_p += 1
        elif ch == ")":
            depth_p -= 1
        elif ch == "{":
            depth_c += 1
        elif ch == "}":
            depth_c -= 1
        elif ch == "[":
            depth_b += 1
        elif ch == "]":
            depth_b -= 1
        elif ch == ";" and depth_p == depth_b == depth_c == 0:
            return s[:i + 1], s[i + 1:]
        elif ch == "\n" and depth_p == depth_b == depth_c == 0 and i > 0:
            return s[:i], s[i:]
    return s, ""


def _if_early_return(stmt: str) -> tuple[str | None, bool]:
    s = stmt.strip()
    if not s.startswith("if"):
        return None, False
    i = s.find("(")
    if i < 0:
        return None, False
    close = _match_pair(s, i, "(", ")")
    if close < 0:
        return None, False
    cond = s[i + 1:close]
    cons = s[close + 1:].strip()
    if cons.startswith("{"):
        end = _match_pair(cons, 0, "{", "}")
        inner = cons[1:end] if end > 0 else cons[1:]
        return cond, _is_early_return(inner)
    return cond, _is_early_return(cons)


def _is_early_return(cons: str) -> bool:
    t = re.sub(r"//.*?$", "", cons, flags=re.M)
    t = re.sub(r"/\*.*?\*/", "", t, flags=re.S).strip().rstrip(";").strip()
    if re.fullmatch(r"return(?:\s+next\s*\(\s*\))?", t):
        return True
    if re.fullmatch(r"next\s*\(\s*\)\s*;\s*return", t):
        return True
    # `{ next(); return }` already stripped of braces by caller when block
    parts = [p.strip().rstrip(";") for p in re.split(r"[;\n]", t) if p.strip()]
    if parts == ["return"] or parts == ["return next()"] or parts == ["next()", "return"]:
        return True
    return False


def _array_strings(recv: str, file_src: str) -> list[str] | None:
    r = recv.strip()
    lit = _ARR_LIT.match(r)
    raw = lit.group(1) if lit else None
    if raw is None and re.fullmatch(_IDENT, r) and file_src:
        m = re.search(rf"(?:const|let|var)\s+{re.escape(r)}\s*=\s*(\[[^\]]*\])", file_src)
        if m:
            raw = m.group(1)[1:-1]
    if raw is None:
        return None
    out = []
    for part in _split_args(raw):
        s = _string_lit(part.strip())
        if s is None:
            return None
        out.append(s)
    return out


def _const_regex(name: str, file_src: str) -> str | None:
    if not file_src:
        return None
    m = re.search(rf"(?:const|let|var)\s+{re.escape(name)}\s*=\s*(/(?:\\.|[^/\\])+/[gimsuy]*)", file_src)
    return m.group(1) if m else None


def _js_regex(raw: str | None) -> str | None:
    if not raw or not raw.startswith("/"):
        return None
    last = raw.rfind("/")
    if last <= 0:
        return None
    body = raw[1:last]
    try:
        re.compile(body)
    except re.error:
        return None
    return body


def _lit(m: re.Match) -> str | None:
    sm = re.search(_STR, m.group(0))
    if not sm:
        return None
    return next(x for x in sm.groups() if x is not None)


def _string_lit(s: str) -> str | None:
    m = re.fullmatch(_STR, s.strip())
    if not m:
        return None
    return next(x for x in m.groups() if x is not None)


def _unwrap_parens(s: str) -> str:
    t = s.strip()
    while t.startswith("(") and _match_pair(t, 0, "(", ")") == len(t) - 1:
        t = t[1:-1].strip()
    return t


def _match_pair(s: str, i: int, opener: str, closer: str) -> int:
    depth = 0
    quote = None
    j = i
    while j < len(s):
        ch = s[j]
        if quote:
            if ch == "\\":
                j += 2
                continue
            if ch == quote:
                quote = None
            j += 1
            continue
        if ch in ("'", '"', "`"):
            quote = ch
        elif ch == opener:
            depth += 1
        elif ch == closer:
            depth -= 1
            if depth == 0:
                return j
        j += 1
    return -1


def _split_args(s: str) -> list[str]:
    out, cur, depth, quote = [], [], 0, None
    i = 0
    while i < len(s):
        ch = s[i]
        if quote:
            cur.append(ch)
            if ch == "\\" and i + 1 < len(s):
                cur.append(s[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            cur.append(ch)
        elif ch in "([{":
            depth += 1
            cur.append(ch)
        elif ch in ")]}":
            depth -= 1
            cur.append(ch)
        elif ch == "," and depth == 0:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
        i += 1
    if cur:
        out.append("".join(cur))
    return out
