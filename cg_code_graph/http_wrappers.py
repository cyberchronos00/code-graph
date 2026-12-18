"""Frontend calls made through project HTTP wrappers, linked to routes in the same graph.

A wrapper is a function, composable or object/class method that forwards a URL (and a method) to fetch, $fetch,
ofetch, axios or ky. Examples: `useApi('/x')`, `api.get('/x')`, `http.post('playlists', data)`, `request('POST', '/x')`.
Each call with a literal or template URL becomes a client endpoint (`http:<METHOD> <path>`, base prefix folded in)
sent by the calling function, and is matched to routes of the same graph (MATCHES_ROUTE), also inside a linked graph.

`.cg.yaml` `http_wrappers`: a list of {name, url_arg, method_arg, method, base_prefix}, plus `exclude: [name]`.
"""
from __future__ import annotations

import re
from pathlib import Path

from . import presets
SKIP_DIRS = set(presets.skip_dirs("common", "scan_skip_dirs"))
TS_EXT = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".vue"}
VERBS = {"get", "post", "put", "patch", "delete", "head", "options"}
CLIENT_CALL = re.compile(r"(?<![\w.])(fetch|\$fetch|ofetch|axios|ky)\s*(?:\.\s*(get|post|put|patch|delete|head|options|request))?\s*(?:<[^>()]*>)?\s*\(")
INSTANCE_CREATE = re.compile(r"\b(?:const|let|var)\s+(\w+)\s*=\s*(axios|ky|\$fetch|ofetch)\s*\.\s*create\s*\(")
THIS_CREATE = re.compile(r"this\.(\w+)\s*=\s*(axios|ky|\$fetch|ofetch)\s*\.\s*create\s*\(")

_FUNC = re.compile(
    r"(?:\bfunction\s+(\w+)\s*\(([^)]*)\)[^{;]*\{)"
    r"|(?:\b(?:const|let|var)\s+(\w+)\s*=\s*(?:async\s*)?\(([^)]*)\)\s*(?::[^=\n]+)?=>\s*\{)"
    r"|(?:^\s*(?:(?:public|private|protected|static|async|readonly|override)\s+)*(\w+)\s*\(([^)]*)\)\s*(?::\s*[^{;=]+)?\{)",
    re.M)
_ARROW_EXPR = re.compile(r"\b(?:const|let|var)\s+(\w+)\s*=\s*(?:async\s*)?\(([^)]*)\)\s*(?::[^=\n]+)?=>\s*([^;{\n]+)")


def _files(root: Path):
    for p in root.rglob("*"):
        if p.suffix in TS_EXT and p.is_file() and SKIP_DIRS.isdisjoint(p.relative_to(root).parts) \
                and not re.search(r"\.(test|spec)\.[jt]sx?$", p.name):
            yield p


def _block(text: str, start: int) -> str:
    depth, i, n, q = 1, start, len(text), None
    while i < n and depth:
        c = text[i]
        if q:
            if c == "\\":
                i += 1
            elif c == q:
                q = None
        elif c in "'\"`":
            q = c
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
        i += 1
    return text[start:i - 1]


def _paren(text: str, start: int) -> str:
    depth, i, n, q = 1, start, len(text), None
    while i < n and depth:
        c = text[i]
        if q:
            if c == "\\":
                i += 1
            elif c == q:
                q = None
        elif c in "'\"`":
            q = c
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
        i += 1
    return text[start:i - 1]


def _split_args(s: str) -> list[str]:
    out, depth, cur, q = [], 0, "", None
    for c in s:
        if q:
            cur += c
            if c == q:
                q = None
            continue
        if c in "'\"`":
            q = c
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        if c == "," and depth == 0:
            out.append(cur.strip())
            cur = ""
        else:
            cur += c
    if cur.strip():
        out.append(cur.strip())
    return out


def _params(sig: str) -> list[str]:
    out = []
    for part in _split_args(sig):
        m = re.match(r"(?:\.\.\.)?([A-Za-z_$][\w$]*)", part.strip())
        out.append(m.group(1) if m else "")
    return out


def _line(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def _prefix_of(opts: str) -> str:
    m = re.search(r"\b(?:prefix|prefixUrl|baseURL|baseUrl)\s*:\s*(['\"`])(.*?)\1", opts)
    if not m:
        return ""
    val = m.group(2)
    # template parts that read runtime values become nothing; keep the literal tail
    val = re.sub(r"\$\{[^}]*\}", "", val)
    val = re.sub(r"^https?://[^/]*", "", val)
    return val.strip("/")


def _url_literal(a: str) -> str | None:
    a = a.strip()
    m = re.fullmatch(r"""(['"`])(.*)\1""", a, re.S)
    if not m:
        return None
    v = m.group(2)
    v = re.sub(r"\$\{[^}]*\}", "{}", v)
    v = v.split("?")[0]
    if "://" in v:
        v = re.sub(r"^https?://[^/]*", "", v)
    return v


def detect(root: Path) -> tuple[dict, dict]:
    """(wrappers, texts). wrappers: key -> {url_arg, method_arg, method, prefix, receiver}."""
    texts = {}
    for p in _files(root):
        try:
            texts[p.relative_to(root).as_posix()] = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            pass
    instances: dict[str, str] = {}
    for t in texts.values():
        for m in INSTANCE_CREATE.finditer(t):
            instances[m.group(1)] = _prefix_of(_paren(t, m.end()))
        for m in THIS_CREATE.finditer(t):
            instances["this." + m.group(1)] = _prefix_of(_paren(t, m.end()))
    funcs = []   # (name, params, body, file)
    for rel, t in texts.items():
        for m in _FUNC.finditer(t):
            g = m.groups()
            name, sig = next(((g[i], g[i + 1]) for i in (0, 2, 4) if g[i]), (None, None))
            if not name or name in ("if", "for", "while", "switch", "catch", "constructor"):
                continue
            funcs.append((name, _params(sig or ""), _block(t, m.end()), rel))
        for m in _ARROW_EXPR.finditer(t):
            funcs.append((m.group(1), _params(m.group(2)), "return " + m.group(3), rel))

    def client_in(body: str):
        """(prefix, verb or None, args) of a client call in body, or None."""
        for m in CLIENT_CALL.finditer(body):
            return "", (m.group(2) or None), _split_args(_paren(body, m.end())), m.group(1)
        for inst, pre in instances.items():
            for m in re.finditer(re.escape(inst) + r"\s*(?:\.\s*(get|post|put|patch|delete|head|options|request))?\s*(?:<[^>()]*>)?\s*\(", body):
                if inst in ("get", "post"):
                    continue
                return pre, (m.group(1) or None), _split_args(_paren(body, m.end())), inst
        return None

    wrappers: dict[str, dict] = {}
    level = {}
    for name, params, body, rel in funcs:
        c = client_in(body)
        if not c:
            continue
        pre, verb, args, client = c
        url_arg = method_arg = None
        order = sorted(range(len(params)), key=lambda i: (params[i].lower() not in ("url", "path", "endpoint", "uri", "route"), i))
        for i in order:
            prm = params[i]
            if not prm:
                continue
            for j, a in enumerate(args):
                if re.search(r"(?<![\w.$])" + re.escape(prm) + r"\b", a) and "method" not in a.split(":")[0]:
                    if url_arg is None and prm.lower() not in ("method", "verb"):
                        url_arg = i
            if prm.lower() in ("method", "verb") or re.search(r"method\s*:\s*" + re.escape(prm), " ".join(args)):
                method_arg = i
        joined = " ".join(args)
        if url_arg is None:
            # axios / ky instance: client.request({ method, url, data }) or client({ url, method })
            for i in order:
                prm = params[i]
                if prm and prm.lower() not in ("method", "verb") and (re.search(r"\burl\s*:\s*" + re.escape(prm) + r"\b", joined)
                            or (verb == "request" and re.search(r"[{,]\s*" + re.escape(prm) + r"\s*[,}]", joined))):
                    url_arg = i
                    break
        if method_arg is None:
            for i, prm in enumerate(params):
                if prm and (prm.lower() in ("method", "verb") or re.search(r"\bmethod\s*:\s*" + re.escape(prm) + r"\b", joined)
                            or (verb == "request" and re.search(r"[{,]\s*" + re.escape(prm) + r"\s*[,}]", joined)
                                and prm.lower() in ("method", "verb"))):
                    method_arg = i
                    break
        if url_arg is None:
            continue
        method = verb.upper() if verb and verb != "request" else None
        if method is None and name.lower() in VERBS:
            method = name.upper()
        if method is None and method_arg is None and client in ("fetch", "$fetch", "ofetch", "axios", "ky"):
            method = "GET"
        wrappers[name] = {"name": name, "url_arg": url_arg, "method_arg": method_arg, "method": method, "prefix": pre,
                          "file": rel}
        level[name] = 0
    # second level: methods that call a wrapper with their own URL parameter (post -> request)
    for _ in range(2):
        for name, params, body, rel in funcs:
            if name in wrappers:
                continue
            for wn, w in list(wrappers.items()):
                for m in re.finditer(r"(?:\.|\b)" + re.escape(wn) + r"\s*(?:<[^>()]*>)?\s*\(", body):
                    before = body[max(0, m.start() - 10):m.start()]
                    if re.search(r"function\s*$", before):
                        continue
                    args = _split_args(_paren(body, m.end()))
                    ua = w["url_arg"]
                    if ua >= len(args):
                        continue
                    idx = next((i for i, prm in enumerate(params) if prm and args[ua].strip() == prm), None)
                    if idx is None:
                        continue
                    method = name.upper() if name.lower() in VERBS else w["method"]
                    ma = None
                    if w.get("method_arg") is not None and w["method_arg"] < len(args):
                        a = args[w["method_arg"]].strip()
                        lit = _url_literal(a)
                        if lit:
                            method = lit.upper()
                        else:
                            ma = next((i for i, prm in enumerate(params) if prm and a == prm), None)
                    wrappers[name] = {"name": name, "url_arg": idx, "method_arg": ma, "method": method,
                                      "prefix": w["prefix"], "file": rel, "via": wn}
                    break
                if name in wrappers:
                    break
    # a wrapper must be used with a literal URL somewhere; drop generic names that are plain client names
    for n in ("fetch", "$fetch", "ofetch", "axios", "ky", "useFetch", "useLazyFetch", "useAsyncData"):
        wrappers.pop(n, None)
    try:
        from .config import load
        cfg = (load(root) or {}).get("http_wrappers") or {}
    except Exception:  # noqa: BLE001
        cfg = {}
    entries = cfg if isinstance(cfg, list) else (cfg.get("wrappers") or [])
    for e in entries:
        if isinstance(e, dict) and e.get("name"):
            wrappers[e["name"]] = {"name": e["name"], "url_arg": int(e.get("url_arg", 0)), "method_arg": e.get("method_arg"),
                                   "method": (e.get("method") or "").upper() or None, "prefix": (e.get("base_prefix") or "").strip("/"),
                                   "file": None, "config": True}
    for x in ([] if isinstance(cfg, list) else cfg.get("exclude") or []):
        wrappers.pop(str(x), None)
    return wrappers, texts


def call_sites(wrappers: dict, texts: dict) -> list[dict]:
    # objects that hold a detected wrapper method: class instances (`new Http()`) and object literals
    # whose own method is a wrapper; a verb-named wrapper call counts only on such an object
    names = [w for w, d in wrappers.items() if not d.get("config")]
    holder_classes, receivers = set(), set()
    for rel, t in texts.items():
        for cm in re.finditer(r"\bclass\s+(\w+)[^{]*\{", t):
            body = _block(t, cm.end())
            if any(d.get("file") == rel and re.search(r"(^|[\s;}])" + re.escape(w) + r"\s*(?:<[^>()]*>)?\s*\(", body)
                   for w, d in wrappers.items() if not d.get("config")):
                holder_classes.add(cm.group(1))
    for rel, t in texts.items():
        for m in re.finditer(r"\b(?:const|let|var)\s+(\w+)\s*=\s*new\s+(\w+)\s*\(", t):
            if m.group(2) in holder_classes:
                receivers.add(m.group(1))
        for m in re.finditer(r"\b(?:const|let|var)\s+(\w+)\s*=\s*(?:\w+\s*\()?\s*\{", t):
            body = _block(t, m.end())
            if any(wrappers.get(w, {}).get("file") == rel and re.search(
                    r"(^|[\s;,{])(?:async\s+)?" + re.escape(w) + r"\s*(?::\s*(?:async\s*)?(?:function\s*)?\(|\()", body)
                   for w in names):
                receivers.add(m.group(1))
    receivers |= holder_classes   # static calls `Http.get(...)`
    out = []
    for rel, t in texts.items():
        for wn, w in wrappers.items():
            if not re.search(r"\b" + re.escape(wn) + r"\s*(?:<[^>()]*>)?\s*\(", t):
                continue
            if w.get("file") == rel:
                pass
            for m in re.finditer(r"(?<![\w$])" + re.escape(wn) + r"\s*(?:<[^>()]*>)?\s*\(", t):
                if wn.lower() in VERBS and not w.get("config"):
                    rm = re.search(r"([\w$]+)\s*\.\s*$", t[max(0, m.start() - 60):m.start()])
                    recv = rm.group(1) if rm else None
                    if not recv or recv not in receivers:
                        continue
                before = t[max(0, m.start() - 12):m.start()]
                if re.search(r"(function|class)\s+$", before):
                    continue
                # method definitions: `post(url) {`
                after = _paren(t, m.end())
                tail = t[m.end() + len(after) + 1: m.end() + len(after) + 40]
                if re.match(r"\s*(?::[^{;=]+)?\{", tail) and re.search(r"(^|[\s;}])$", before) and not before.rstrip().endswith(("=", "(", ",", "return")):
                    continue
                args = _split_args(after)
                ua = w["url_arg"]
                if ua >= len(args):
                    continue
                url = _url_literal(args[ua])
                if url is None or not url or url.startswith("{}"):
                    continue
                method = w.get("method")
                ma = w.get("method_arg")
                if ma is not None and ma < len(args):
                    lit = _url_literal(args[ma])
                    if lit:
                        method = lit.upper()
                if not method:
                    mm = re.search(r"method\s*:\s*['\"](\w+)['\"]", after)
                    method = mm.group(1).upper() if mm else "GET"
                prefix = (w.get("prefix") or "").strip("/")
                path = url if url.startswith("/") else "/" + url
                if prefix and not path.strip("/").startswith(prefix + "/") and path.strip("/") != prefix:
                    path = "/" + prefix + path
                out.append({"wrapper": wn, "method": method, "path": path, "file": rel, "line": _line(t, m.start())})
    return out


def apply(project, builder) -> dict | None:
    root = Path(project.root)
    try:
        wrappers, texts = detect(root)
        sites = call_sites(wrappers, texts) if wrappers else []
    except Exception as ex:  # noqa: BLE001
        return {"status": "skipped", "reason": f"{type(ex).__name__}: {ex}"}
    if not sites:
        return {"wrappers": sorted(wrappers), "calls": 0} if wrappers else None
    by_file: dict[str, list] = {}
    for n in builder.nodes.values():
        if n.file and n.line and n.kind in ("method", "function", "composable", "component", "page", "store", "closure"):
            by_file.setdefault(n.file, []).append(n)

    def owner(rel, line):
        best = None
        for n in by_file.get(rel, []):
            if n.line <= line <= (n.end_line or n.line) and (best is None or n.line > best.line):
                best = n
        if best:
            return best.id
        ids = [n.id for n in builder.nodes.values() if n.file == rel and n.kind in ("component", "page", "module", "layout")]
        return ids[0] if ids else None

    existing = {(e.src, e.dst, e.line) for e in builder.edges.values() if e.kind == "HTTP_CALLS"}
    added = 0
    for s in sites:
        src = owner(s["file"], s["line"])
        if not src:
            continue
        key = f"{s['method']} {s['path']}"
        nid = builder.add_node("http", key, key, fqn=key, lang="ts",
                               attrs={"method": s["method"], "path": s["path"], "client": "wrapper", "origin_kind": "same-origin"})
        if (src, nid, s["line"]) in existing:
            continue
        builder.add_edge(src, nid, "HTTP_CALLS", s["file"], s["line"], "resolved", client="wrapper", via_wrapper=s["wrapper"])
        added += 1
    matched = link_same_graph(builder)
    return {"wrappers": sorted(wrappers), "calls": added, "matched": matched}


def link_same_graph(builder) -> int:
    """Match client endpoints to routes held in the same graph."""
    from . import link as L
    routes = []
    for n in builder.nodes.values():
        if n.kind != "route":
            continue
        attrs = n.attrs or {}
        method = (attrs.get("method") or n.name.split(" ")[0] if n.name else "GET") or "GET"
        uri = attrs.get("uri") or attrs.get("path") or (n.name.split(" ", 1)[1] if n.name and " " in n.name else n.name)
        routes.append({"id": n.id, "method": str(method).upper(), "uri": uri, "file": n.file, "line": n.line, "attrs": attrs,
                       "uris": L.route_uri_variants(n.file, {**attrs, "uri": attrs.get("uri") or uri})})
    if not routes:
        return 0
    matched = 0
    for n in list(builder.nodes.values()):
        if n.kind != "http":
            continue
        a = n.attrs or {}
        method, path = a.get("method"), a.get("path")
        if not method or not path:
            continue
        try:
            res = L.match_endpoint(method, path, routes, a.get("origin_kind") or "same-origin", a.get("origin"))
        except Exception:  # noqa: BLE001
            continue
        for m in res.get("matched") or []:
            builder.add_edge(n.id, m["route"], "MATCHES_ROUTE", None, None, m.get("confidence") or "resolved", same_graph=True)
            matched += 1
    return matched
