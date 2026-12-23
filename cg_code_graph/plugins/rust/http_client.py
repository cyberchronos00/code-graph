"""Rust outbound HTTP (`reqwest`) as client endpoints (#42).

Literal third-party hosts become `http:` nodes with `origin_kind` `other`. A URL read from
`std::env::var` is `origin_kind` `env`. Relative paths stay `api` so `cg link` can match the
app's own routes. Test modules (`#[cfg(test)]`, `tests/`) are skipped.
"""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urlsplit

from ...core.model import HEURISTIC, RESOLVED
from ...external import ENV_FILES, LOOPBACK

TEST_PATH = re.compile(r"(^|/)tests?(/|$)|_test\.rs$")
CALL = re.compile(
    r"""(?:reqwest\s*::\s*(?:blocking\s*::\s*)?(?:get|Client)|(?:\w+)\s*\.\s*(get|post|put|patch|delete|head|request))\s*\(""",
)
GET_FN = re.compile(r"""reqwest\s*::\s*(?:blocking\s*::\s*)?get\s*\(""")
VERB_METH = re.compile(r"""\.\s*(get|post|put|patch|delete|head)\s*\(""")
ENV_VAR = re.compile(r"""(?:std\s*::\s*)?env\s*::\s*var\s*\(\s*"([A-Z][A-Z0-9_]*)"\s*\)""")
LOCAL_ENV = re.compile(
    r"""(?:let|const)\s+(?:mut\s+)?([A-Za-z_]\w*)\s*=\s*(?:std\s*::\s*)?env\s*::\s*var\s*\(\s*"([A-Z][A-Z0-9_]*)"\s*\)"""
)
IDENT = re.compile(r"""^\s*([A-Za-z_]\w*)\b""")
LIT_URL = re.compile(r'''["'](https?://[^"']+)["']''')
FMT_URL = re.compile(r'''(?:format!\s*\(\s*)?["'](https?://[^"']+)["']''')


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


def _line_at(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def _split(url: str) -> tuple[str | None, str]:
    if url.startswith("{") and "}" in url:
        end = url.index("}")
        origin, rest = url[: end + 1], url[end + 1 :] or "/"
        if rest and not rest.startswith("/"):
            rest = "/" + rest
        return origin, (rest.split("?", 1)[0] or "/")
    if "://" in url:
        p = urlsplit(url)
        origin = f"{p.scheme}://{p.netloc}" if p.scheme and p.netloc else None
        return origin, p.path or "/"
    path = url.split("?", 1)[0] or "/"
    return None, path if path.startswith("/") else "/" + path


def _owner(builder, rel: str, line: int) -> str | None:
    best, span = None, None
    for n in builder.nodes.values():
        if (n.file or "").replace("\\", "/") != rel or n.kind not in ("function", "method"):
            continue
        lo, hi = n.line or 0, n.end_line or n.line or 0
        if lo <= line <= hi:
            s = hi - lo
            if best is None or s < span:
                best, span = n.id, s
    return best


def emit(builder, root, files: dict) -> int:
    env_sample = _example_env(Path(root))
    n = 0
    for rel, rf in files.items():
        rel = rel.replace("\\", "/")
        if TEST_PATH.search(rel):
            continue
        try:
            text = (Path(root) / rel).read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = rf.src.decode("utf-8", "replace") if getattr(rf, "src", None) else ""
        if "reqwest" not in text and "http://" not in text and "https://" not in text:
            continue
        # drop cfg(test) modules roughly
        cut = re.search(r"#\s*\[\s*cfg\s*\(\s*test\s*\)\s*\]", text)
        body = text[: cut.start()] if cut else text
        locals_env = {m.group(1): m.group(2) for m in LOCAL_ENV.finditer(body)}
        hits = []
        for m in GET_FN.finditer(body):
            hits.append((m.start(), "GET", m.end()))
        for m in VERB_METH.finditer(body):
            window = body[max(0, m.start() - 80) : m.start()]
            if "reqwest" in body or "Client" in window or "client" in window.lower() or "http" in window.lower():
                hits.append((m.start(), m.group(1).upper(), m.end()))
        seen = set()
        for start, method, end in hits:
            if start in seen:
                continue
            seen.add(start)
            arg = body[end : end + 240]
            url, env_key, conf = None, None, HEURISTIC
            if (lm := LIT_URL.search(arg)):
                url, conf = lm.group(1), RESOLVED
            elif (em := ENV_VAR.search(arg)):
                env_key = em.group(1)
                url = env_sample.get(env_key) or f"{{env.{env_key}}}"
                conf = RESOLVED if env_key in env_sample else HEURISTIC
            elif (im := IDENT.match(arg)) and im.group(1) in locals_env:
                env_key = locals_env[im.group(1)]
                url = env_sample.get(env_key) or f"{{env.{env_key}}}"
                conf = RESOLVED if env_key in env_sample else HEURISTIC
            elif (fm := FMT_URL.search(arg)):
                url, conf = fm.group(1), RESOLVED
            if not url:
                continue
            origin, path = _split(url)
            if env_key:
                okind = "env"
            elif origin and "://" in origin:
                host = (urlsplit(origin).hostname or "").lower()
                okind = "other"
                if host in LOOPBACK:
                    okind = "other"
            elif origin and origin.startswith("{"):
                okind = "unknown"
            else:
                okind = "api"
            key = f"{method} {path}" if okind in ("api", "unknown", "env") else f"{method} {origin or ''}{path}"
            nid = builder.add_node("http", key, key, fqn=key, lang="rust",
                                   attrs={"method": method, "path": path, "client": "reqwest", "origin": origin,
                                          "origin_kind": okind})
            if env_key:
                sample = env_sample.get(env_key) or ""
                builder.nodes[nid].attrs["base"] = {"placeholder": f"{{env.{env_key}}}", "value": sample,
                                                    "from": ".env.example" if sample else "env"}
            src = _owner(builder, rel, _line_at(body, start))
            if not src:
                continue
            builder.add_edge(src, nid, "HTTP_CALLS", rel, _line_at(body, start), conf,
                             client="reqwest", url=url, origin=origin)
            n += 1
    return n
