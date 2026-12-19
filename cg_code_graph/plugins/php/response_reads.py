"""Response keys a PHP HTTP client reads from a decoded body.

Recorded on the `HTTP_CALLS` edge as `response_keys`: `[{key, path, line, file, coalesce}]`.
Covered reads: `->json('a.b')`, `->json()['a']`, `->object()->a`, and a decoded array
returned through a helper and indexed by the caller (one level). `??`, `isset` and
nullsafe reads are `coalesce`. `return $res->json()` with no key read records nothing.
"""
from __future__ import annotations

DECODE = {"json", "object", "collect"}
HTTP_DONE = {"json", "object", "collect", "body", "getbody"}


def response_keys_for(ev, rec, caller=None, call_fact=None) -> list[dict]:
    """Keys read on this HTTP call, plus one caller level when a helper returns the decoded body."""
    fn = rec["fn"]
    keys = collect_reads(fn, http_fact=rec.get("fact"))
    if caller is not None and call_fact is not None:
        keys += collect_helper_result(caller, call_fact)
    elif _returns_decoded(fn):
        for site_fn, fact in ev.call_sites(fn):
            keys += collect_helper_result(site_fn, fact)
    return _unique(keys)


def collect_reads(fn, http_fact=None) -> list[dict]:
    roots = _decoded_roots(fn, http_fact)
    return _reads_in(fn, roots, _http_vars(fn, http_fact))


def collect_helper_result(caller, call_fact) -> list[dict]:
    """`$data = $this->request(...); $data['status']` and chained reads of the call."""
    roots = {"": ""}  # the call expression itself, unnamed
    line = call_fact.get("line")
    assigned = []
    for f in caller.facts:
        if f.get("t") == "assign" and _is_this_call(f.get("expr"), call_fact):
            assigned.append(f.get("var"))
            roots[f["var"]] = ""
        if f.get("t") == "assign" and _decodes_call(f.get("expr"), call_fact):
            assigned.append(f.get("var"))
            roots[f["var"]] = ""
    # follow one more assignment `$x = $data`
    for f in caller.facts:
        if f.get("t") == "assign" and (f.get("expr") or {}).get("k") == "var" and f["expr"].get("n") in roots:
            roots[f["var"]] = roots[f["expr"]["n"]]
    keys = _reads_in(caller, roots, _http_vars(caller))
    # chained `$this->request(... )['status']` / `->json('id')` live in dims / calls of this line
    keys += _reads_of_call_chain(caller, call_fact)
    for k in keys:
        k.setdefault("file", caller.file)
        k.setdefault("line", line)
    return keys


def _decoded_roots(fn, http_fact) -> dict[str, str]:
    """var name -> JSON path prefix ('' for the body root)."""
    roots: dict[str, str] = {}
    for f in fn.facts:
        if f.get("t") != "assign" or f.get("ctx"):
            continue
        expr = f.get("expr") or {}
        path = _decoded_path(expr, fn, http_fact)
        if path is not None:
            roots[f["var"]] = path
    changed = True
    while changed:
        changed = False
        for f in fn.facts:
            if f.get("t") != "assign" or f.get("ctx"):
                continue
            expr = f.get("expr") or {}
            if expr.get("k") == "var" and expr.get("n") in roots and f.get("var") not in roots:
                roots[f["var"]] = roots[expr["n"]]
                changed = True
            if expr.get("k") == "dim" and (expr.get("of") or {}).get("k") == "var" and expr["of"].get("n") in roots:
                key = _str_key(expr.get("key"))
                if key and f.get("var") not in roots:
                    base = roots[expr["of"]["n"]]
                    roots[f["var"]] = (base + "." if base else "") + key
                    changed = True
    return roots


def _http_vars(fn, http_fact=None) -> set[str]:
    """Variables that hold the HTTP Response (`$res = $http->post(...)`), not the decoded body."""
    out: set[str] = set()
    for f in fn.facts:
        if f.get("t") != "assign" or f.get("ctx"):
            continue
        expr = _unwrap(f.get("expr") or {})
        if not isinstance(expr, dict):
            continue
        if expr.get("k") == "var" and expr.get("n") in out:
            out.add(f["var"])
            continue
        if expr.get("k") in ("mcall", "scall") and (expr.get("m") or "").lower() not in DECODE:
            if http_fact is not None and _same_http(expr, http_fact):
                out.add(f["var"])
            elif _looks_like_http(expr) and _decoded_path(expr, fn, http_fact) is None:
                out.add(f["var"])
    changed = True
    while changed:
        changed = False
        for f in fn.facts:
            if f.get("t") != "assign" or f.get("ctx"):
                continue
            expr = f.get("expr") or {}
            if expr.get("k") == "var" and expr.get("n") in out and f.get("var") not in out:
                out.add(f["var"])
                changed = True
    return out


def _reads_in(fn, roots: dict[str, str], http_vars: set[str] | None = None) -> list[dict]:
    http_vars = http_vars or set()
    keys = []
    coalesce_exprs = set()
    for f in fn.facts:
        if f.get("t") == "isset":
            keys += _read_desc(f.get("expr"), roots, fn, f.get("line"), coalesce=True, http_vars=http_vars)
        expr = None
        if f.get("t") == "assign":
            expr = f.get("expr")
        elif f.get("t") == "return":
            expr = f.get("expr")
        elif f.get("t") == "call":
            for a in f.get("args") or []:
                keys += _walk_desc(a, roots, fn, f.get("line"), False, http_vars)
            keys += _walk_desc(f.get("recv"), roots, fn, f.get("line"), False, http_vars)
            continue
        elif f.get("t") == "dim":
            expr = {"k": "dim", "of": f.get("of"), "key": f.get("key")}
        elif f.get("t") == "fetch" and not f.get("write"):
            expr = {"k": "prop", "of": f.get("recv"), "n": f.get("prop"), "nullsafe": f.get("nullsafe")}
        if expr is not None:
            keys += _walk_desc(expr, roots, fn, f.get("line"), False, http_vars)
    return keys


def _reads_of_call_chain(caller, call_fact) -> list[dict]:
    keys = []
    line = call_fact.get("line")
    for f in caller.facts:
        if f.get("line") != line:
            continue
        if f.get("t") == "call" and (f.get("m") or "").lower() in DECODE:
            arg = (f.get("args") or [None])[0]
            path = _str_key(arg) if arg else None
            if path:
                keys += _split_path(path, caller.file, f.get("line"), False)
        if f.get("t") == "dim":
            keys += _read_desc({"k": "dim", "of": f.get("of"), "key": f.get("key")}, {"": ""}, caller, f.get("line"), False)
        if f.get("t") == "fetch" and not f.get("write"):
            keys += _read_desc({"k": "prop", "of": f.get("recv"), "n": f.get("prop"), "nullsafe": f.get("nullsafe")},
                               {"": ""}, caller, f.get("line"), bool(f.get("nullsafe")))
    return keys


def _walk_desc(d, roots, fn, line, coalesce, http_vars=None) -> list[dict]:
    http_vars = http_vars or set()
    if not isinstance(d, dict):
        return []
    if d.get("k") == "alt" and d.get("op") == "coalesce":
        out = []
        for o in d.get("opts") or []:
            out += _walk_desc(o, roots, fn, line, True, http_vars)
        return out
    out = _read_desc(d, roots, fn, line, coalesce or bool(d.get("nullsafe")), http_vars)
    for child in _children(d):
        out += _walk_desc(child, roots, fn, line, coalesce, http_vars)
    return out


def _read_desc(d, roots, fn, line, coalesce, http_vars=None) -> list[dict]:
    http_vars = http_vars or set()
    if not isinstance(d, dict):
        return []
    if d.get("k") == "mcall" and (d.get("m") or "").lower() == "json":
        path = _str_key((d.get("args") or [None])[0]) if d.get("args") else None
        if path and _is_decoded_base(d.get("of"), roots, fn, http_vars):
            return _split_path(path, fn.file, line, coalesce)
        return []
    if d.get("k") == "dim":
        key = _str_key(d.get("key"))
        base = _root_path(d.get("of"), roots, fn, http_vars)
        if key and base is not None:
            path, name = _join(base, key)
            return [{"key": name, "path": path, "line": line, "file": fn.file, "coalesce": coalesce}]
        return []
    if d.get("k") == "prop":
        name = d.get("n")
        base = _root_path(d.get("of"), roots, fn, http_vars)
        if name and base is not None and name not in DECODE:
            path, key = _join(base, name)
            return [{"key": key, "path": path, "line": line, "file": fn.file,
                     "coalesce": coalesce or bool(d.get("nullsafe"))}]
    return []


def _root_path(d, roots, fn, http_vars=None) -> str | None:
    http_vars = http_vars or set()
    d = _unwrap(d)
    if not isinstance(d, dict):
        return None
    if d.get("k") == "var" and d.get("n") in roots:
        return roots[d["n"]]
    if d.get("k") == "" or d.get("k") is None:
        return None
    path = _decoded_path(d, fn, None)
    if path is not None:
        return path
    if d.get("k") == "mcall" and (d.get("m") or "").lower() in DECODE:
        inner = _root_path(d.get("of"), roots, fn, http_vars)
        if inner is not None:
            return inner
        of = _unwrap(d.get("of"))
        if isinstance(of, dict) and of.get("k") == "var" and of.get("n") in http_vars:
            return ""
        if _looks_like_http(d.get("of")):
            return ""
    if d.get("k") == "dim":
        base = _root_path(d.get("of"), roots, fn, http_vars)
        key = _str_key(d.get("key"))
        if base is not None and key:
            return (base + "." if base else "") + key
    if d.get("k") == "prop":
        base = _root_path(d.get("of"), roots, fn, http_vars)
        if base is not None and d.get("n"):
            return (base + "." if base else "") + d["n"]
    return None


def _is_decoded_base(d, roots, fn, http_vars=None) -> bool:
    http_vars = http_vars or set()
    d0 = _unwrap(d)
    if isinstance(d0, dict) and d0.get("k") == "var" and d0.get("n") in http_vars:
        return True
    return _root_path(d, roots, fn, http_vars) is not None or _looks_like_http(d)


def _decoded_path(expr, fn, http_fact) -> str | None:
    expr = _unwrap(expr)
    if not isinstance(expr, dict):
        return None
    if expr.get("k") == "mcall" and (expr.get("m") or "").lower() in DECODE:
        if http_fact is None or _same_http(expr.get("of"), http_fact) or _looks_like_http(expr.get("of")):
            arg = (expr.get("args") or [None])[0]
            dotted = _str_key(arg) if arg else None
            return dotted or ""
    if expr.get("k") == "func" and (expr.get("n") or "").split("\\")[-1].lower() == "json_decode":
        return ""
    if _looks_like_http(expr) and http_fact is not None and _same_http(expr, http_fact):
        # `$res = $http->post(...)` is the Response, not the decoded body
        return None
    return None


def _returns_decoded(fn) -> bool:
    for f in fn.facts:
        if f.get("t") != "return" or f.get("ctx"):
            continue
        expr = _unwrap(f.get("expr"))
        if _decoded_path(expr, fn, None) is not None:
            return True
        if isinstance(expr, dict) and expr.get("k") == "var":
            roots = _decoded_roots(fn, None)
            if expr.get("n") in roots:
                return True
    return False


def _is_this_call(expr, call_fact) -> bool:
    expr = _unwrap(expr)
    if not isinstance(expr, dict):
        return False
    if expr.get("k") == "mcall" and (expr.get("m") or "").lower() == (call_fact.get("m") or "").lower():
        return True
    if expr.get("k") == "mcall":
        return _is_this_call(expr.get("of"), call_fact)
    return False


def _decodes_call(expr, call_fact) -> bool:
    expr = _unwrap(expr)
    if not isinstance(expr, dict):
        return False
    if expr.get("k") == "mcall" and (expr.get("m") or "").lower() in DECODE:
        return _is_this_call(expr.get("of"), call_fact) or _is_this_call(expr, call_fact)
    return _is_this_call(expr, call_fact)


def _same_http(d, http_fact) -> bool:
    d = _unwrap(d)
    if not isinstance(d, dict) or not http_fact:
        return False
    if d.get("k") == "mcall" and (d.get("m") or "").lower() == (http_fact.get("m") or "").lower():
        return True
    if d.get("k") == "scall" and (d.get("m") or "").lower() == (http_fact.get("m") or "").lower():
        return True
    if d.get("k") in ("mcall", "scall"):
        return _same_http(d.get("of"), http_fact)
    return False


def _looks_like_http(d) -> bool:
    d = _unwrap(d)
    if not isinstance(d, dict):
        return False
    if d.get("k") in ("mcall", "scall"):
        m = (d.get("m") or "").lower()
        if m in {"get", "post", "put", "patch", "delete", "head", "send", "request"} | HTTP_DONE:
            return True
        return _looks_like_http(d.get("of"))
    return False


def _split_path(dotted: str, file, line, coalesce) -> list[dict]:
    parts = [p for p in dotted.split(".") if p]
    if not parts:
        return []
    path = ".".join(parts[:-1]) or None
    return [{"key": parts[-1], "path": path, "line": line, "file": file, "coalesce": coalesce}]


def _join(base: str, key: str) -> tuple[str | None, str]:
    if not base:
        if "." in key:
            parts = key.split(".")
            return (".".join(parts[:-1]) or None), parts[-1]
        return None, key
    if "." in key:
        parts = key.split(".")
        return (base + "." + ".".join(parts[:-1])), parts[-1]
    return base, key


def _str_key(d) -> str | None:
    if isinstance(d, dict) and d.get("k") == "str" and d.get("v"):
        return str(d["v"])
    if isinstance(d, dict) and d.get("k") == "int":
        return str(d["v"])
    return None


def _unwrap(d):
    while isinstance(d, dict) and d.get("k") == "alt" and d.get("opts"):
        d = d["opts"][0]
    return d


def _children(d) -> list:
    out = []
    for k in ("of", "l", "r", "expr", "key"):
        if isinstance(d.get(k), dict):
            out.append(d[k])
    for a in d.get("args") or []:
        if isinstance(a, dict):
            out.append(a)
    for o in d.get("opts") or []:
        if isinstance(o, dict):
            out.append(o)
    for it in d.get("items") or []:
        if isinstance(it, dict) and isinstance(it.get("v"), dict):
            out.append(it["v"])
    return out


def _unique(keys: list[dict]) -> list[dict]:
    seen, out = set(), []
    for k in keys:
        if not k.get("key"):
            continue
        sig = (k.get("key"), k.get("path"), k.get("line"), bool(k.get("coalesce")))
        if sig in seen:
            continue
        seen.add(sig)
        out.append(k)
    return out
