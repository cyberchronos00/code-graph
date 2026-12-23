"""Python outbound HTTP as client endpoints (#42).

`requests` / `httpx` / `aiohttp` / `urllib.request` calls become `http:` nodes with `HTTP_CALLS`,
the same shape TypeScript, PHP, Dart, Kotlin and Swift clients use. A literal third-party host is
`origin_kind` `other` so `attach` can group it under `external:http(s):<host>:<port>`. A base URL
read from `os.environ` / `os.getenv` is `origin_kind` `env` (and `attrs.base` when `.env.example`
names a sample), so `cg link` still matches the app's own API by path. Relative paths stay `api`.
Test files are left to `tests.py` (`TEST_HTTP`).
"""
from __future__ import annotations

import ast
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from ...core.model import EXACT, HEURISTIC, RESOLVED
from ...external import ENV_FILES, LOOPBACK

VERBS = {"get", "post", "put", "patch", "delete", "head", "options"}
MODS = {"requests", "httpx", "aiohttp"}
TEST_PATH = re.compile(r"(^|/)(tests?|__tests__)(/|$)|(^|/)test_[^/]+\.py$|_test\.py$")
ENV_CALL = re.compile(r"^(?:os\.)?(?:environ(?:\.get)?|getenv)$")


def _is_test(rel: str) -> bool:
    return bool(TEST_PATH.search((rel or "").replace("\\", "/")))


def _example_env(root: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for name in ENV_FILES:
        p = root / name
        if not p.is_file():
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, _, v = s.partition("=")
            k, v = k.strip(), v.strip().strip("'\"")
            if k and v and "://" in v and k not in out:
                out[k] = v
    return out


def _const_str(node) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _env_key(node) -> str | None:
    if isinstance(node, ast.Subscript):
        sl = node.slice
        key = _const_str(sl)
        base = node.value
        if key and isinstance(base, ast.Attribute) and base.attr == "environ":
            return key
        if key and isinstance(base, ast.Name) and base.id in ("environ", "ENV"):
            return key
    if isinstance(node, ast.Call):
        fn = node.func
        name = fn.attr if isinstance(fn, ast.Attribute) else fn.id if isinstance(fn, ast.Name) else ""
        recv = fn.value if isinstance(fn, ast.Attribute) else None
        rname = recv.id if isinstance(recv, ast.Name) else (recv.attr if isinstance(recv, ast.Attribute) else "")
        if node.args and (key := _const_str(node.args[0])):
            if name in ("getenv", "get") and (rname in ("os", "environ", "") or name == "getenv"):
                if name == "getenv" or rname == "environ" or (isinstance(recv, ast.Attribute) and recv.attr == "environ"):
                    return key
            if name == "get" and isinstance(recv, ast.Name) and recv.id == "environ":
                return key
    return None


def _url_of(node, env_sample: dict[str, str]) -> tuple[str | None, str | None, str]:
    """(url template, env key or None, confidence)."""
    if node is None:
        return None, None, HEURISTIC
    if (s := _const_str(node)) is not None:
        return s, None, EXACT
    if (k := _env_key(node)):
        sample = env_sample.get(k)
        return (sample or f"{{env.{k}}}"), k, RESOLVED if sample else HEURISTIC
    if isinstance(node, ast.JoinedStr):
        parts = []
        env = None
        for v in node.values:
            if isinstance(v, ast.Constant) and isinstance(v.value, str):
                parts.append(v.value)
            elif isinstance(v, ast.FormattedValue):
                if (k := _env_key(v.value)):
                    env = env or k
                    parts.append(env_sample.get(k) or f"{{env.{k}}}")
                elif isinstance(v.value, ast.Name):
                    parts.append("{" + v.value.id + "}")
                else:
                    parts.append("{?}")
            else:
                parts.append("{?}")
        return "".join(parts), env, RESOLVED
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, ek, _c = _url_of(node.left, env_sample)
        right, ek2, _c2 = _url_of(node.right, env_sample)
        if left is not None and right is not None:
            return left + right, ek or ek2, RESOLVED
    if isinstance(node, ast.Name):
        return "{" + node.id + "}", None, HEURISTIC
    return None, None, HEURISTIC


def _split_url(url: str) -> tuple[str | None, str]:
    if not url:
        return None, "/"
    if url.startswith("{") and "}" in url:
        end = url.index("}")
        origin, rest = url[: end + 1], url[end + 1 :] or "/"
        if not rest.startswith("/"):
            rest = "/" + rest
        return origin, rest.split("?", 1)[0] or "/"
    if "://" in url:
        p = urlsplit(url)
        origin = f"{p.scheme}://{p.netloc}" if p.scheme and p.netloc else None
        path = p.path or "/"
        return origin, path
    path = url.split("?", 1)[0] or "/"
    if not path.startswith("/"):
        path = "/" + path
    return None, path


def _okind(origin: str | None, env_key: str | None) -> str:
    if env_key:
        return "env"
    if origin and origin.startswith("{"):
        return "unknown"
    if origin and "://" in origin:
        host = urlsplit(origin).hostname or ""
        return "other"
    if not origin:
        return "api"
    return "unknown"


def _recv_name(node) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _call_mod(func) -> tuple[str, str] | None:
    """(library, verb) for requests.get / httpx.post / session.get / urlopen."""
    if isinstance(func, ast.Attribute):
        verb = func.attr
        recv = func.value
        if isinstance(recv, ast.Name) and recv.id in MODS and (verb in VERBS or verb in ("request", "urlopen")):
            return recv.id, verb
        if isinstance(recv, ast.Attribute) and recv.attr == "request" and isinstance(recv.value, ast.Name) and recv.value.id == "urllib":
            return "urllib", verb
        if verb in VERBS or verb in ("request",):
            rname = _recv_name(recv).lower()
            if any(tok in rname for tok in ("session", "client", "http", "sess")):
                lib = "httpx" if "httpx" in rname else "requests"
                return lib, verb
        if verb == "urlopen":
            return "urllib", "GET"
    if isinstance(func, ast.Name) and func.id in ("urlopen", "urlretrieve"):
        return "urllib", "GET"
    if isinstance(func, ast.Name) and func.id in VERBS:
        return "requests", func.id
    return None


def _method_url(verb: str, call: ast.Call, env_sample) -> tuple[str, ast.AST | None]:
    if verb == "request" and len(call.args) >= 2:
        m = _const_str(call.args[0]) or "GET"
        return m.upper(), call.args[1]
    if verb == "request" and call.args:
        return "GET", call.args[0]
    url = call.args[0] if call.args else None
    for kw in call.keywords:
        if kw.arg in ("url", "uri"):
            url = kw.value
        if kw.arg == "method" and (m := _const_str(kw.value)):
            verb = m
    method = "GET" if verb in ("urlopen", "urlretrieve", "GET") else verb.upper()
    if verb == "request":
        method = "GET"
    return method, url


def _headers_of(call: ast.Call) -> list[dict]:
    for kw in call.keywords:
        if kw.arg == "headers" and isinstance(kw.value, ast.Dict):
            out = []
            for k, v in zip(kw.value.keys, kw.value.values):
                name = _const_str(k) if k is not None else None
                if not name:
                    continue
                item = {"name": name}
                ek = _env_key(v) if v is not None else None
                if not ek and isinstance(v, ast.BinOp):
                    ek = _env_key(v.left) or _env_key(v.right)
                if ek:
                    item["env"] = ek
                elif isinstance(v, ast.JoinedStr):
                    for part in v.values:
                        if isinstance(part, ast.FormattedValue) and (ek := _env_key(part.value)):
                            item["env"] = ek
                elif _const_str(v) or (isinstance(v, ast.BinOp) and (_const_str(v.left) or _const_str(v.right))
                                       and not ek):
                    lit = _const_str(v) or _const_str(v.left) or _const_str(v.right) or ""
                    if len(lit) >= 12:
                        item["literal"] = True
                out.append(item)
            return out
    return []


class _Clients(ast.NodeVisitor):
    def __init__(self):
        self.names: dict[str, str] = {}

    def visit_Assign(self, node: ast.Assign):
        if len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) and isinstance(node.value, ast.Call):
            fn = node.value.func
            last = fn.attr if isinstance(fn, ast.Attribute) else fn.id if isinstance(fn, ast.Name) else ""
            recv = fn.value.id if isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name) else ""
            if last in ("Session", "Client", "AsyncClient", "ClientSession") or recv in MODS:
                self.names[node.targets[0].id] = recv or last
        self.generic_visit(node)

    def visit_With(self, node: ast.With):
        for item in node.items:
            if isinstance(item.optional_vars, ast.Name) and isinstance(item.context_expr, ast.Call):
                fn = item.context_expr.func
                last = fn.attr if isinstance(fn, ast.Attribute) else fn.id if isinstance(fn, ast.Name) else ""
                if last in ("Session", "Client", "AsyncClient", "ClientSession"):
                    self.names[item.optional_vars.id] = last
        self.generic_visit(node)


def index(prog, builder, root) -> int:
    """Emit http nodes for outbound Python clients. Returns the number of HTTP_CALLS edges."""
    env_sample = _example_env(Path(root))
    n = 0
    imported_verbs: dict[str, set[str]] = {}
    for m in prog.modules.values():
        names = set()
        for node in ast.walk(m.tree):
            if isinstance(node, ast.ImportFrom) and node.module in ("requests", "httpx"):
                for a in node.names:
                    if a.name in VERBS or a.name == "request":
                        names.add(a.asname or a.name)
            if isinstance(node, ast.ImportFrom) and node.module in ("urllib.request",):
                for a in node.names:
                    if a.name in ("urlopen", "urlretrieve"):
                        names.add(a.asname or a.name)
        imported_verbs[m.name] = names

    for f in prog.funcs.values():
        rel = (f.file or "").replace("\\", "/")
        if _is_test(rel) or (builder.nodes.get(f.id) and (builder.nodes[f.id].attrs or {}).get("test")):
            continue
        clients = _Clients()
        clients.visit(f.node)
        imported = imported_verbs.get(f.module.name, set())
        for node in ast.walk(f.node):
            if not isinstance(node, ast.Call):
                continue
            spec = _call_mod(node.func)
            if spec is None and isinstance(node.func, ast.Name) and node.func.id in imported:
                spec = ("requests" if node.func.id != "urlopen" else "urllib",
                        "GET" if node.func.id == "urlopen" else node.func.id)
            if spec is None and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
                if node.func.value.id in clients.names and (node.func.attr in VERBS or node.func.attr == "request"):
                    spec = (clients.names[node.func.value.id], node.func.attr)
            if spec is None:
                continue
            lib, verb = spec
            method, url_node = _method_url(verb if verb != "GET" or lib != "urllib" else "urlopen", node, env_sample)
            if verb == "urlopen" or (isinstance(node.func, ast.Name) and node.func.id == "urlopen"):
                method, url_node = "GET", (node.args[0] if node.args else None)
            url, env_key, conf = _url_of(url_node, env_sample)
            if not url:
                continue
            origin, path = _split_url(url)
            okind = _okind(origin, env_key)
            if env_key and origin and "://" in (env_sample.get(env_key) or origin):
                sample = env_sample.get(env_key)
                if sample:
                    origin, path = _split_url(sample if sample.endswith(path) or path == "/" else sample.rstrip("/") + path)
                    okind = "env"
            key = f"{method} {path}" if okind in ("api", "unknown", "env") else f"{method} {origin or ''}{path}"
            nid = builder.add_node("http", key, key, fqn=key, lang="python",
                                   attrs={"method": method, "path": path, "client": lib, "origin": origin,
                                          "origin_kind": okind})
            if env_key:
                sample = env_sample.get(env_key) or ""
                builder.nodes[nid].attrs["base"] = {"placeholder": f"{{env.{env_key}}}", "value": sample,
                                                    "from": ".env.example" if sample else "env"}
            headers = _headers_of(node)
            builder.add_edge(f.id, nid, "HTTP_CALLS", f.file, getattr(node, "lineno", f.line), conf,
                             client=lib, url=url, origin=origin, **({"headers": headers} if headers else {}))
            n += 1
    return n
