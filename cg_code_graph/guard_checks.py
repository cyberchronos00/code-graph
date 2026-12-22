"""Guard checks and client signing headers (#189).

A hook or middleware records every HTTP status it sets or returns before the handler,
the request headers it reads (including a helper one call down), and an HMAC scheme
when it computes a signature and compares it with a header. Timestamp and nonce replay
checks are stored on the same `checks` object. Client `HTTP_CALLS` edges record the
literal header names they send, and `signed: hmac` when a value comes from an HMAC.
"""
from __future__ import annotations

import re
from pathlib import Path

from .webhooks import CT_RX, HMAC_RX

AUTH_STATUS = {401, 403}

# Status a guard sets or returns before the handler. Any 1xx-5xx literal counts.
_STATUS_RES = (
    re.compile(r"\bset\.status\s*=\s*(\d{3})\b"),
    re.compile(r"\b(?:res|response|reply|ctx|c)\.(?:status|code)\s*\(\s*(\d{3})\b"),
    re.compile(r"(?<![\w.])status\s*\(\s*(\d{3})\b"),
    re.compile(r"\berror\s*\(\s*(\d{3})\b"),
    re.compile(r"\babort(?:_if|_unless)?\s*\([^;\n]{0,160}?,\s*(\d{3})\b"),
    re.compile(r"\babort(?:_if|_unless)?\s*\(\s*(\d{3})\b"),
    re.compile(r"\bthrow\b[^\n;]{0,200}?\b(?:HttpException|HTTPException|HttpError)\s*\(\s*(\d{3})\b"),
    re.compile(r"\bthrow\b[^\n;]{0,160}?\b(401|403)\b"),
    re.compile(r"\b(?:statusCode|status_code)\s*[=:]\s*(\d{3})\b"),
)
_AUTH_WORD = re.compile(r"\bthrow\b[^\n;]{0,160}\b(Unauthorized|Forbidden|AuthError)\b")

# Request header reads. Response writes (`set.headers[...] =`) are left out.
_HEADER_RES = (
    re.compile(r"""(?:request|req|c\.req|ctx\.request|ctx\.req)\s*\.\s*headers\s*\.\s*get\s*\(\s*['"]([^'"]+)['"]""", re.I),
    re.compile(r"""(?:request|req)\s*\.\s*headers\s*\[\s*['"]([^'"]+)['"]\s*\]""", re.I),
    re.compile(r"""(?:request|req)\s*\.\s*headers\s*\.\s*([A-Za-z_][\w-]*)""", re.I),
    re.compile(r"""(?:request|req|c\.req)\s*\.\s*(?:get|header)\s*\(\s*['"]([^'"]+)['"]""", re.I),
    re.compile(r"""\$\w+\s*->\s*header\s*\(\s*['"]([^'"]+)['"]"""),
    re.compile(r"""\$\w+\s*->\s*headers\s*->\s*get\s*\(\s*['"]([^'"]+)['"]"""),
    re.compile(r"""headers\s*\.\s*get\s*\(\s*['"]([^'"]+)['"]""", re.I),
)

_HMAC_EXTRA = re.compile(r"\bcrypto\s*\.\s*subtle\s*\.\s*sign\s*\(")
_CLOCK = re.compile(r"\bDate\.now\s*\(|\btime\s*\(|\bmicrotime\s*\(|\bhrtime\s*\(|\bdatetime\s*\.\s*now\s*\(", re.I)
_ABS = re.compile(r"\b(?:Math\s*\.\s*)?abs\s*\(", re.I)
_TS_NAME = re.compile(r"(?i)time|timestamp|\bts\b")
_NONCE_NAME = re.compile(r"(?i)nonce")
_STORE = re.compile(
    r"\b(?:cache|redis|store|seen|used|nonces?)\b|\bCache\s*::|\.\s*(?:has|get|set|add|put)\s*\(|"
    r"\bin\s+\w*(?:nonce|seen|used|cache)",
    re.I,
)

_JS_CALL = re.compile(r"(?<![\w.$])([A-Za-z_]\w*)\s*\(")
_JS_SKIP = {
    "if", "for", "while", "switch", "catch", "function", "return", "typeof", "await", "new",
    "Number", "String", "Boolean", "Array", "Object", "Math", "JSON", "Date", "Promise",
    "parseInt", "parseFloat", "encodeURIComponent", "decodeURIComponent", "setTimeout",
    "require", "import", "Error", "Map", "Set", "Buffer", "console",
}
_PHP_THIS_CALL = re.compile(r"\$this\s*->\s*([A-Za-z_]\w*)\s*\(")
_IMPORT_NAMED = re.compile(
    r"""import\s+(?:type\s+)?(?:\{([^}]+)\}|([A-Za-z_]\w*))\s+from\s+['"](\.[^'"]+)['"]""")
_FN_DEF = re.compile(
    r"(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_]\w*)\s*\("
    r"|(?:export\s+)?(?:const|let|var)\s+([A-Za-z_]\w*)\s*=")


def hmac_computes(text: str) -> bool:
    """True when the text computes an HMAC or a WebCrypto signature."""
    return bool(text) and bool(HMAC_RX.search(text) or _HMAC_EXTRA.search(text))


def _ok_status(n: int) -> bool:
    return 100 <= n <= 599


def reject_statuses(text: str) -> list[int]:
    found: list[int] = []
    for rx in _STATUS_RES:
        for m in rx.finditer(text or ""):
            n = int(m.group(1))
            if _ok_status(n) and n not in found:
                found.append(n)
    for m in _AUTH_WORD.finditer(text or ""):
        n = 403 if m.group(1) == "Forbidden" else 401
        if n not in found:
            found.append(n)
    return sorted(found)


def header_reads(text: str) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for rx in _HEADER_RES:
        for m in rx.finditer(text or ""):
            name = m.group(1)
            if not name or name.lower() in {"get", "has", "set", "header", "headers"}:
                continue
            key = name.lower()
            if key not in seen:
                seen.add(key)
                found.append(name)
    return found


def _compares_header(text: str, headers: list[str]) -> bool:
    if CT_RX.search(text or ""):
        return True
    if not headers:
        return False
    # a signature variable compared with === / !== / hash_equals, or passed to timingSafeEqual
    return bool(re.search(r"===|!==|==|!=", text or ""))


def replay_flags(text: str, headers: list[str]) -> dict:
    out = {}
    blob = text or ""
    names = " ".join(headers)
    if (_CLOCK.search(blob) or _ABS.search(blob)) and (_TS_NAME.search(blob) or _TS_NAME.search(names)):
        out["timestamp"] = True
    if _NONCE_NAME.search(blob) or _NONCE_NAME.search(names):
        if _STORE.search(blob):
            out["nonce"] = True
    return out


def scan_guard(text: str) -> dict | None:
    """`checks` for one guard body (already including helper text), or None when nothing was found."""
    if not text:
        return None
    rejects = reject_statuses(text)
    headers = header_reads(text)
    scheme = None
    if hmac_computes(text) and headers and _compares_header(text, headers):
        scheme = "hmac"
    extra = replay_flags(text, headers)
    if not rejects and not headers and not scheme and not extra:
        return None
    checks: dict = {}
    if rejects:
        checks["effect"] = "rejects"
        checks["rejects"] = rejects
    elif headers or scheme:
        checks["effect"] = "reads"
    if headers:
        checks["headers"] = headers
    if scheme:
        checks["scheme"] = scheme
    checks.update(extra)
    return checks


def merge_checks(a: dict | None, b: dict | None) -> dict | None:
    if not a:
        return dict(b) if b else None
    if not b:
        return dict(a)
    out = dict(a)
    rejects = sorted(set(a.get("rejects") or []) | set(b.get("rejects") or []))
    if rejects:
        out["rejects"] = rejects
        out["effect"] = "rejects"
    headers, seen = [], set()
    for name in list(a.get("headers") or []) + list(b.get("headers") or []):
        key = name.lower()
        if key not in seen:
            seen.add(key)
            headers.append(name)
    if headers:
        out["headers"] = headers
    if a.get("scheme") or b.get("scheme"):
        out["scheme"] = a.get("scheme") or b.get("scheme")
    if a.get("timestamp") or b.get("timestamp"):
        out["timestamp"] = True
    if a.get("nonce") or b.get("nonce"):
        out["nonce"] = True
    if "effect" not in out and (headers or out.get("scheme")):
        out["effect"] = "reads"
    return out


def js_span(text: str, line: int, n: int = 80) -> str:
    """The function body starting at `line` (1-based), so a later function is not part of the check."""
    if not text or not line:
        return ""
    lines = text.splitlines()
    i = max(0, int(line) - 1)
    src = "\n".join(lines[i:i + n])
    func = re.search(r"\bfunction\b", src)
    arrow = src.find("=>")
    if func and (arrow < 0 or func.start() < arrow):
        j = func.end()
        while j < len(src) and src[j] not in "({":
            j += 1
        if j < len(src) and src[j] == "(":
            depth = 0
            for k in range(j, len(src)):
                if src[k] == "(":
                    depth += 1
                elif src[k] == ")":
                    depth -= 1
                    if depth == 0:
                        j = k + 1
                        break
        s = src[j:].lstrip()
    elif arrow >= 0:
        s = src[arrow + 2:].lstrip()
    else:
        # a named function whose `function` keyword sits on an earlier line
        brace = src.find("{")
        s = src[brace:] if brace >= 0 else src
    if s.startswith(":"):
        # TypeScript return type: `function f(): boolean {` / `): Promise<X> {`
        brace, arr = s.find("{"), s.find("=>")
        cut = min(x for x in (brace, arr) if x >= 0) if brace >= 0 or arr >= 0 else -1
        if cut >= 0:
            s = s[cut + (2 if arr == cut else 0):].lstrip()
    if not s.startswith("{"):
        return s.splitlines()[0] if s else ""
    depth = 0
    for i, ch in enumerate(s):
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return s[:i + 1]
    return s


def php_span(text: str, line: int, end_line: int | None = None) -> str:
    if not text or not line:
        return ""
    lines = text.splitlines()
    start = max(0, int(line) - 1)
    stop = int(end_line) if end_line else min(len(lines), start + 80)
    return "\n".join(lines[start:stop])


def _read(root: Path, rel: str) -> str:
    try:
        return (root / rel).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _resolve_rel(root: Path, from_file: str, spec: str) -> str | None:
    base = (root / from_file).parent
    cand = (base / spec).resolve()
    for ext in ("", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"):
        p = Path(str(cand) + ext) if ext else cand
        if p.is_file():
            try:
                return str(p.relative_to(root.resolve()))
            except ValueError:
                return None
    for idx in ("index.ts", "index.js"):
        p = cand / idx
        if p.is_file():
            try:
                return str(p.relative_to(root.resolve()))
            except ValueError:
                return None
    return None


def _fn_line(file_src: str, name: str) -> int | None:
    for i, line in enumerate(file_src.splitlines(), 1):
        if re.search(rf"\bfunction\s+{re.escape(name)}\s*\(", line):
            return i
        if re.search(rf"\b(?:const|let|var)\s+{re.escape(name)}\s*=", line):
            return i
    return None


def helper_texts_js(root: Path, file: str, body: str, file_src: str | None = None) -> list[str]:
    """Bodies of functions the guard calls by bare name, same file or one relative import."""
    src = file_src if file_src is not None else _read(root, file)
    names = [n for n in _JS_CALL.findall(body or "") if n not in _JS_SKIP]
    out, seen = [], set()
    imports: dict[str, str] = {}
    for m in _IMPORT_NAMED.finditer(src):
        spec = m.group(3)
        if m.group(2):
            imports[m.group(2)] = spec
        for part in (m.group(1) or "").split(","):
            bit = part.strip()
            if not bit:
                continue
            local = bit.split(" as ")[-1].strip()
            if local:
                imports[local] = spec
    for name in names:
        if name in seen:
            continue
        seen.add(name)
        line = _fn_line(src, name)
        target_src, target_file = src, file
        if line is None and name in imports:
            rel = _resolve_rel(root, file, imports[name])
            if rel:
                target_file, target_src = rel, _read(root, rel)
                line = _fn_line(target_src, name)
        if line is None:
            continue
        span = js_span(target_src, line)
        if span:
            out.append(span)
    return out


def scan_js_guard(root: Path, file: str, line: int, file_src: str | None = None) -> dict | None:
    src = file_src if file_src is not None else _read(root, file)
    body = js_span(src, line)
    checks = scan_guard(body)
    for helper in helper_texts_js(root, file, body, src):
        checks = merge_checks(checks, scan_guard(helper))
        # HMAC in the helper still needs a header comparison: if the helper compares and the
        # guard (or helper) read a header, keep the scheme from the merged text.
        if hmac_computes(helper) and (checks or {}).get("headers") and _compares_header(helper + body, (checks or {}).get("headers") or []):
            checks = merge_checks(checks, {"scheme": "hmac", "effect": (checks or {}).get("effect") or "reads"})
        extra = replay_flags(helper, (checks or {}).get("headers") or [])
        if extra:
            checks = merge_checks(checks, extra)
    # scheme across the combined text (headers in the guard, HMAC in the helper)
    combined = body + "\n" + "\n".join(helper_texts_js(root, file, body, src))
    headers = (checks or {}).get("headers") or header_reads(combined)
    if hmac_computes(combined) and headers and _compares_header(combined, headers):
        checks = merge_checks(checks, {"scheme": "hmac"})
        extra = replay_flags(combined, headers)
        if extra:
            checks = merge_checks(checks, extra)
        if headers and not (checks or {}).get("headers"):
            checks = merge_checks(checks, {"headers": headers, "effect": (checks or {}).get("effect") or "reads"})
    return checks


def scan_php_guard(root: Path, file: str, line: int, end_line: int | None, helpers: list[tuple[str, int, int | None]] | None = None) -> dict | None:
    src = _read(root, file)
    body = php_span(src, line, end_line)
    texts = [body]
    for hf, hl, he in helpers or []:
        texts.append(php_span(_read(root, hf), hl, he))
    combined = "\n".join(texts)
    return scan_guard(combined)


def php_this_helpers(body: str) -> list[str]:
    return list(dict.fromkeys(_PHP_THIS_CALL.findall(body or "")))


def header_names(headers) -> list[str]:
    """Header names from `attrs.headers` (strings or `{name, signed}` entries)."""
    out = []
    for h in headers or []:
        if isinstance(h, str) and h:
            out.append(h)
        elif isinstance(h, dict) and h.get("name"):
            out.append(h["name"])
    return out


def required_headers(route_attrs: dict) -> list[str]:
    found, seen = [], set()
    for mw in route_attrs.get("middleware") or []:
        checks = mw.get("checks") if isinstance(mw, dict) else None
        for name in (checks or {}).get("headers") or []:
            key = name.lower()
            if key not in seen:
                seen.add(key)
                found.append(name)
    return found


def sent_headers(call: dict) -> set[str] | None:
    """Lower-case names the client recorded, or None when the extractor did not record headers."""
    if "headers" not in call:
        return None
    return {n.lower() for n in header_names(call.get("headers"))}


def format_guard_checks(checks: dict | None) -> str:
    if not checks:
        return ""
    parts = []
    if checks.get("rejects"):
        parts.append("rejects " + "/".join(str(x) for x in checks["rejects"]))
    if checks.get("headers"):
        parts.append("headers " + ", ".join(checks["headers"]))
    if checks.get("scheme"):
        parts.append(str(checks["scheme"]))
    return "; ".join(parts)


def format_client_headers(headers) -> str:
    bits = []
    for h in headers or []:
        if isinstance(h, str):
            bits.append(h)
        elif isinstance(h, dict) and h.get("name"):
            bits.append(h["name"] + (f" ({h['signed']})" if h.get("signed") else ""))
    return ", ".join(bits)
