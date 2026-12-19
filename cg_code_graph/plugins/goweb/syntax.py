"""Tree-sitter helpers for Go web extraction."""
from __future__ import annotations

import re

PARAM_COLON = re.compile(r":(\w+)")
WILDCARD_DOTS = re.compile(r"\{(\w+)\.\.\.\}")
PATH_CONSTRAINT = re.compile(r"\{(\w+)(?::[^{}]+)?\}")


def text(gf, n) -> str:
    if n is None:
        return ""
    return gf.src[n.start_byte:n.end_byte].decode("utf-8", "replace")


def named(n):
    return [c for c in (n.children if n is not None else ()) if c.is_named]


def child(n, *types):
    if n is None:
        return None
    for c in n.children:
        if c.type in types:
            return c
    return None


def unwrap(n):
    """`literal_element` wraps the real value in a composite literal."""
    while n is not None and n.type == "literal_element":
        inner = next((c for c in n.children if c.is_named), None)
        if inner is None:
            break
        n = inner
    return n


def string_lit(gf, n) -> str | None:
    n = unwrap(n)
    if n is None:
        return None
    if n.type in ("interpreted_string_literal", "raw_string_literal"):
        raw = text(gf, n)
        if len(raw) >= 2 and raw[0] in "\"'`" and raw[-1] == raw[0]:
            body = raw[1:-1]
            if n.type == "interpreted_string_literal":
                body = bytes(body, "utf-8").decode("unicode_escape") if "\\" in body else body
            return body
        return raw.strip("\"'`")
    if n.type == "identifier":
        return None
    return None


def call_parts(gf, n):
    """(receiver text or None, method/func name, argument nodes) of a call_expression."""
    if n is None or n.type != "call_expression":
        return None, None, []
    fn = n.children[0] if n.children else None
    args_n = child(n, "argument_list")
    args = [c for c in (args_n.children if args_n is not None else ()) if c.is_named]
    if fn is None:
        return None, None, args
    if fn.type == "identifier":
        return None, text(gf, fn), args
    if fn.type == "selector_expression":
        recv_n = fn.children[0] if fn.children else None
        name_n = next((c for c in reversed(fn.children) if c.type == "field_identifier"), None)
        return text(gf, recv_n) if recv_n is not None else None, text(gf, name_n) if name_n is not None else None, args
    if fn.type == "call_expression":
        # chained: r.With(mw).Get(...)
        return text(gf, fn), None, args
    return text(gf, fn), None, args


def selector_chain(gf, n) -> list[tuple[str | None, str | None, list]]:
    """Innermost-first calls of `db.Model(&X{}).Find(...)`."""
    out = []
    cur = n
    while cur is not None and cur.type == "call_expression":
        recv, name, args = call_parts(gf, cur)
        out.append((recv, name, args))
        fn = cur.children[0] if cur.children else None
        if fn is not None and fn.type == "selector_expression":
            op = fn.children[0] if fn.children else None
            cur = op if op is not None and op.type == "call_expression" else None
        else:
            cur = None
    out.reverse()
    return out


def walk(n):
    stack = [n]
    while stack:
        cur = stack.pop()
        yield cur
        stack.extend(reversed(cur.children))


def enclosing_func_literal_call(n):
    """The call whose argument is the func literal that contains `n`, if any."""
    cur = n.parent if n is not None else None
    lit = None
    while cur is not None:
        if cur.type == "func_literal":
            lit = cur
            break
        cur = cur.parent
    if lit is None:
        return None
    p = lit.parent
    while p is not None and p.type != "call_expression":
        if p.type in ("function_declaration", "method_declaration", "source_file"):
            return None
        p = p.parent
    return p


def normalize_path(path: str) -> str:
    """`:id` -> `{id}`, `*path` -> `{path*}`, `{rest...}` -> `{rest*}`."""
    if not path:
        return "/"
    p = path.split("?")[0].split("#")[0]
    p = WILDCARD_DOTS.sub(r"{\1*}", p)
    p = PATH_CONSTRAINT.sub(r"{\1}", p)
    p = PARAM_COLON.sub(r"{\1}", p)
    segs = []
    for seg in p.split("/"):
        if seg.startswith("*") and not seg.startswith("*{"):
            name = seg[1:] or "wildcard"
            segs.append("{" + name + "*}")
        else:
            segs.append(seg)
    p = "/".join(segs)
    if not p.startswith("/"):
        p = "/" + p
    if p != "/" and p.endswith("/") and "{" not in p.rsplit("/", 1)[-1]:
        # keep a trailing slash only when the route was registered as "/"
        pass
    return p


def join_path(prefix: str, path: str) -> str:
    prefix = normalize_path(prefix) if prefix else ""
    path = path or ""
    if path in ("", "/"):
        out = prefix or "/"
    elif not prefix or prefix == "/":
        out = normalize_path(path)
    else:
        out = prefix.rstrip("/") + "/" + normalize_path(path).lstrip("/")
    if out != "/" and out.endswith("/"):
        out = out.rstrip("/")
    return out or "/"


def split_http_pattern(pat: str) -> tuple[str | None, str]:
    """Go 1.22 `[METHOD ][HOST]/path` -> (method or None, path)."""
    s = (pat or "").strip()
    method = None
    parts = s.split()
    if len(parts) >= 2 and parts[0].isupper() and parts[0].isalpha():
        method = parts[0]
        s = parts[-1]
    elif len(parts) == 1:
        s = parts[0]
    if "://" in s:
        s = "/" + s.split("://", 1)[1].split("/", 1)[-1]
    return method, s


def snake_plural(name: str) -> str:
    """GORM default table name: `Book` -> `books`, `OrderItem` -> `order_items`."""
    s = re.sub(r"(.)([A-Z][a-z]+)", r"\1_\2", name)
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", s).lower()
    if s.endswith("s") or s.endswith("x") or s.endswith("ch") or s.endswith("sh"):
        return s + "es"
    if s.endswith("y") and len(s) > 1 and s[-2] not in "aeiou":
        return s[:-1] + "ies"
    return s + "s"


def sql_tables(sql: str) -> tuple[set[str], set[str]]:
    """Tables a SQL statement reads and writes (heuristic, literals only)."""
    reads, writes = set(), set()
    t = re.sub(r"--.*?$", " ", sql, flags=re.M)
    t = re.sub(r"/\*.*?\*/", " ", t, flags=re.S)
    ident = r'(?:["`]?([A-Za-z_][\w]*)["`]?\.)?["`]?([A-Za-z_][\w]*)["`]?'
    for m in re.finditer(rf"\b(?:FROM|JOIN)\s+{ident}", t, re.I):
        reads.add(m.group(2))
    for m in re.finditer(rf"\bINSERT\s+INTO\s+{ident}", t, re.I):
        writes.add(m.group(2))
    for m in re.finditer(rf"\bUPDATE\s+{ident}", t, re.I):
        writes.add(m.group(2))
    for m in re.finditer(rf"\bDELETE\s+FROM\s+{ident}", t, re.I):
        writes.add(m.group(2))
    skip = {"select", "where", "set", "values", "as", "on", "and", "or", "left", "right", "inner", "outer"}
    reads = {x for x in reads if x.lower() not in skip}
    writes = {x for x in writes if x.lower() not in skip}
    reads -= writes
    return reads, writes


def url_path(url: str) -> str | None:
    if not url:
        return None
    s = url.strip()
    if "://" in s:
        rest = s.split("://", 1)[1]
        s = "/" + rest.split("/", 1)[1] if "/" in rest else "/"
    if not s.startswith("/"):
        # httptest.NewServer URL + "/api/..."
        m = re.search(r"(/[A-Za-z0-9_\-./{}:]*)", s)
        if not m:
            return None
        s = m.group(1)
    return normalize_path(s.split("?")[0].split("#")[0])
