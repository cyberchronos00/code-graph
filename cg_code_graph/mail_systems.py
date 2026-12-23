"""Email transports as external systems (#44).

SMTP relays and IMAP / POP3 mailbox clients become
`external:smtp|imap|pop3:<target>`. Implicit TLS records `scheme` `smtps` /
`imaps` / `pop3s` and `tls_mode` `implicit` (STARTTLS is `starttls`, a clear
session is `none`). CONNECTS_TO carries `op` (`send`, `fetch`, `idle`).
Security metadata for #47: non-TLS transports, `builder_dangerous`,
`ignoreTLS`, `rejectUnauthorized: false`, and a literal password (location
only; the value is never stored).

API mail providers from #42 (`external:saas:sendgrid|mailgun|postmark|resend`,
`external:aws:ses`) stay those nodes; `cg external --protocol mail` lists them
with the SMTP / IMAP / POP3 transports.

Detection walks source and framework config. Transports chosen per tenant at
run time, and mailer DSNs assembled from several keys, are heuristic.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from .external import LOOPBACK, parse_dsn, read_env_example, target_of
from .presets import skip_dirs
from .tests_index import is_test_node

SKIP = skip_dirs("common") | {
    "vendor", "target", "build", "dist", ".dart_tool", ".venv", "venv", ".tox",
    ".mypy_cache", ".pytest_cache", ".next", ".output", "out", ".gradle", ".idea",
    "Pods", ".build", ".swiftpm", "DerivedData", "Carthage", "coverage", "node_modules",
}
EXTS = {
    ".py", ".php", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".rs", ".kt", ".kts",
    ".java", ".swift", ".dart",
}
CONFIG_NAMES = {
    ".env.example", ".env.sample", ".env.dist",
    "mail.php", "mailer.yaml", "mailer.yml",
}
CONFIG_EXTS = {".properties", ".yml", ".yaml", ".env"}
_TEST_PATH = re.compile(
    r"(^|/)(tests?|__tests__|spec)(/|$)|\.(test|spec)\.[cm]?[jt]sx?$|Test\.php$|(^|/)test_.*\.py$"
    r"|_test\.(?:rs|dart|kt)$|Tests?\.swift$"
)
MARK = re.compile(
    r"smtplib|aiosmtplib|imaplib|imap_tools|aioimaplib|poplib|nodemailer|emailjs|"
    r"imapflow|node-imap|\bImap\b|PHPMailer|isSMTP|Net_SMTP|Mail_smtp|MAILER_DSN|"
    r"webklex|php-imap|imap_open|stream_socket_client|Horde_Imap|lettre|"
    r"SmtpTransport|builder_dangerous|async.imap|AsyncImap|jakarta\.mail|"
    r"javax\.mail|JavaMailSender|mail\.smtp\.|mail\.imap|mail\.imaps|mail\.pop3|"
    r"SmtpServer|enough_mail|MailCore|MCOSMTP|EMAIL_HOST|EMAIL_USE_TLS|EMAIL_URL|"
    r"EMAIL_PORT|MAIL_HOST|MAIL_ENCRYPTION|MAIL_MAILER|spring\.mail|"
    r"send_mail|sendMail|Flask-Mail|flask_mail|Mail::|smtp://|smtps://|imap://|"
    r"imaps://|pop3://|pop3s://|IMAP4|SMTP_SSL|starttls|ignoreTLS|"
    r"rejectUnauthorized|createTransport|function\s+via\s*\(|imap_open|"
    r"stream_socket_client",
    re.I,
)
MAIL_FAMILY = {"smtp", "imap", "pop3"}
IMPLICIT_PORT = {"smtp": 465, "imap": 993, "pop3": 995}
PLAIN_PORT = {"smtp": 25, "imap": 143, "pop3": 110}
DEFAULT_PORT = {"smtp": 587, "imap": 143, "pop3": 110}
TLS_SCHEME = {"smtp": "smtps", "imap": "imaps", "pop3": "pop3s"}
ENV_RX = [
    re.compile(r"""os\.environ(?:\.get)?\s*[\[\(]\s*['\"]([A-Z][A-Z0-9_]*)['\"]"""),
    re.compile(r"""os\.getenv\s*\(\s*['\"]([A-Z][A-Z0-9_]*)['\"]"""),
    re.compile(r"""process\.env\.([A-Z][A-Z0-9_]*)"""),
    re.compile(r"""process\.env\[\s*['\"]([A-Z][A-Z0-9_]*)['\"]\s*\]"""),
    re.compile(r"""(?:getenv|\benv)\s*\(\s*['\"]([A-Z][A-Z0-9_]*)['\"]"""),
    re.compile(r"""(?:std\s*::\s*)?env\s*::\s*var\s*\(\s*['\"]([A-Z][A-Z0-9_]*)['\"]"""),
    re.compile(r"""System\s*\.\s*getenv\s*\(\s*['\"]([A-Z][A-Z0-9_]*)['\"]"""),
    re.compile(r"""\$\{([A-Z][A-Z0-9_]*)\}"""),
]
HOST_KV = re.compile(
    r"""(?:hostname|host|server_name|server|mail\.smtp\.host|EMAIL_HOST|MAIL_HOST|MAIL_SERVER)"""
    r"""\s*[=:>]\s*['\"]?([^'\"\s,;]+)""",
    re.I,
)
PORT_KV = re.compile(
    r"""(?:port|EMAIL_PORT|MAIL_PORT|mail\.smtp\.port)['\"]?\s*[=:>]+\s*['\"]?(\d{2,5})""",
    re.I,
)
URL_RX = re.compile(
    r"""((?:smtps?|imaps?|pop3s?)://[^\s'\"<>]+)""",
    re.I,
)
LIT_HOST = re.compile(
    r"""['\"]((?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,}|(?:\d{1,3}\.){3}\d{1,3})['\"]"""
)
LIT_PW = re.compile(
    r"""(?:password|passwd|pass|pwd|Password|EMAIL_HOST_PASSWORD|MAIL_PASSWORD)\s*[=:>]\s*['\"][^'\"]+['\"]"""
    r"""|\.login\s*\(\s*['\"][^'\"]+['\"]\s*,\s*['\"][^'\"]+['\"]"""
    r"""|\.pass_\s*\(\s*['\"][^'\"]+['\"]""",
    re.I,
)
ENV_PW = re.compile(
    r"""(?:password|passwd|pass|pwd)\s*[=:>]\s*(?:os\.environ(?:\.get)?\s*[\[\(]\s*|os\.getenv\s*\(\s*|"""
    r"""process\.env\.|getenv\s*\(\s*|env\s*\(\s*)['\"]?([A-Z][A-Z0-9_]*)""",
    re.I,
)
MAILBOX = re.compile(
    r"""(?:select|select_folder|mailboxOpen|openBox|openFolder|getFolder|openMailbox|examine)\s*\(\s*['\"]([^'\"]+)['\"]""",
    re.I,
)
VERIFY_OFF = re.compile(
    r"builder_dangerous|ignoreTLS\s*[:=]\s*true|rejectUnauthorized\s*[:=]\s*false|"
    r"SMTPSecure\s*=\s*false|verify\s*=\s*False|ssl\s*[:=]\s*false",
    re.I,
)
STARTTLS = re.compile(
    r"\.starttls\s*\(|starttls_relay|STARTTLS|EMAIL_USE_TLS\s*=\s*True|"
    r"MAIL_ENCRYPTION.*=.*['\"]tls['\"]|SMTPSecure\s*=\s*['\"]tls['\"]|"
    r"requireTLS\s*[:=]\s*true",
    re.I,
)
IMPLICIT = re.compile(
    r"SMTP_SSL|IMAP4_SSL|POP3_SSL|smtps://|imaps://|pop3s://|secure\s*[:=]\s*true|"
    r"SmtpTransport::relay\b|MAIL_ENCRYPTION.*=.*['\"]ssl['\"]|"
    r"SMTPSecure\s*=\s*['\"]ssl['\"]|ssl\s*[:=]\s*true",
    re.I,
)
SEND_OP = re.compile(
    r"send_mail|send_message|sendmail|sendMail|\.send\s*\(|Mail::|JavaMailSender|"
    r"\.send_raw|emails\.send",
    re.I,
)
FETCH_OP = re.compile(
    r"\.fetch\s*\(|\.uid\s*\(|imap_fetch|fetch\(|getMailbox|select_folder|select\(",
    re.I,
)
IDLE_OP = re.compile(r"\.idle\s*\(|\bidle\s*\(", re.I)
_NOT_TLD = {
    "tar", "gz", "py", "js", "ts", "php", "rs", "json", "yml", "yaml", "txt", "md",
    "xml", "html", "css", "png", "jpg", "pem", "host",
}


def _test_path(rel: str) -> bool:
    return bool(_TEST_PATH.search(rel.replace("\\", "/")))


def _line_at(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def _lang(rel: str) -> str:
    ext = os.path.splitext(rel)[1].lower()
    return {
        ".py": "python", ".php": "php", ".rs": "rust", ".kt": "kotlin", ".kts": "kotlin",
        ".java": "java", ".swift": "swift", ".dart": "dart",
    }.get(ext, "javascript")


_DECL = re.compile(
    r"(?:^|\n)[ \t]*(?:"
    r"(?:export\s+)?(?:async\s+)?function\s+\w+"
    r"|export\s+(?:const|let|var)\s+\w+"
    r"|(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?fn\s+\w+"
    r"|def\s+\w+"
    r"|fun\s+\w+"
    r"|func\s+\w+"
    r"|(?:public|private|protected)\s+"
    r"|function\s+\w+"
    r"|class\s+\w+"
    r")"
)


def _fn_chunk(text: str, pos: int) -> str:
    starts = [m.start() + (1 if m.group(0).startswith("\n") else 0) for m in _DECL.finditer(text)]
    prev = [s for s in starts if s <= pos]
    nxt = [s for s in starts if s > pos]
    start = prev[-1] if prev else max(0, pos - 240)
    end = nxt[0] if nxt else min(len(text), pos + 800)
    return text[start:end]


def _call_chunk(text: str, pos: int, limit: int = 600) -> str:
    """Slice one call / object literal so neighbouring transports do not share TLS facts."""
    i = text.find("(", pos)
    if i < 0 or i > pos + 80:
        return text[pos: min(len(text), pos + limit)]
    depth, j, n = 0, i, len(text)
    while j < n and j < i + limit:
        c = text[j]
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if depth == 0:
                return text[pos: j + 1]
        j += 1
    return text[pos: min(n, pos + limit)]


def _looks_host(h: str) -> bool:
    h = (h or "").strip().strip("[]").lower()
    if not h or h in LOOPBACK or h.startswith("127.") or "{" in h or "$" in h:
        return False
    if h in ("localhost", "example", "host", "hostname", "server", "mail"):
        return False
    if not re.fullmatch(r"[a-z0-9._:-]+", h):
        return False
    if re.fullmatch(r"(?:\d{1,3}\.){3}\d{1,3}", h):
        return True
    last = h.rsplit(".", 1)[-1]
    if last in _NOT_TLD or last.isdigit():
        return False
    return "." in h


def _env_key(chunk: str) -> str | None:
    for rx in ENV_RX:
        m = rx.search(chunk)
        if m:
            return m.group(1)
    return None


def _cred_env(chunk: str) -> str | None:
    m = ENV_PW.search(chunk)
    if m:
        return m.group(1)
    for rx in ENV_RX:
        for hit in rx.finditer(chunk):
            k = hit.group(1)
            if any(tok in k for tok in ("PASS", "PASSWORD", "SECRET", "PWD")):
                return k
    return None


def _literal_password(chunk: str) -> bool:
    if not LIT_PW.search(chunk):
        return False
    # env / getenv reads are not literals
    if ENV_PW.search(chunk):
        return False
    return True


def _tls_mode(chunk: str, proto: str, port: int | None) -> tuple[str, bool | None]:
    if VERIFY_OFF.search(chunk) and re.search(r"ignoreTLS\s*[:=]\s*true", chunk, re.I):
        return "none", False
    if IMPLICIT.search(chunk) or (port in (IMPLICIT_PORT.get(proto),) if port else False):
        return "implicit", True
    if STARTTLS.search(chunk) or (proto == "smtp" and port == 587):
        return "starttls", True
    if port == PLAIN_PORT.get(proto) or re.search(r"secure\s*[:=]\s*false|EMAIL_USE_TLS\s*=\s*False", chunk):
        return "none", False
    if port == 587 and proto == "smtp":
        return "starttls", True
    return "unknown", None


def _op(chunk: str, proto: str) -> str:
    if proto in ("imap", "pop3"):
        if IDLE_OP.search(chunk):
            return "idle"
        return "fetch"
    return "send"


def _mailbox(chunk: str) -> str | None:
    m = MAILBOX.search(chunk)
    return m.group(1) if m else None


def _host_port(chunk: str, proto: str) -> tuple[str | None, int | None, str, str | None]:
    um = URL_RX.search(chunk)
    if um:
        raw = um.group(1)
        d = parse_dsn(raw)
        if d and d.get("host") and _looks_host(d["host"]):
            port = d.get("port") or DEFAULT_PORT.get(proto)
            return target_of(d["host"], port), port, "literal", None
        # user:pass@host in DSN: parse_dsn drops the password
        m = re.match(r"(?:smtps?|imaps?|pop3s?)://(?:[^@/]+@)?([^/:]+)(?::(\d+))?", raw, re.I)
        if m and _looks_host(m.group(1)):
            port = int(m.group(2)) if m.group(2) else DEFAULT_PORT.get(proto)
            return target_of(m.group(1).lower(), port), port, "literal", None
    hm = HOST_KV.search(chunk)
    if hm:
        host = hm.group(1).strip().strip("'\"")
        if host.lower() in LOOPBACK or host.startswith("127."):
            return None, None, "literal", None
        if _looks_host(host):
            pm = PORT_KV.search(chunk)
            port = int(pm.group(1)) if pm else DEFAULT_PORT.get(proto)
            return target_of(host.lower(), port), port, "literal", None
        ek = _env_key(hm.group(0) + " " + chunk)
        if ek:
            return f"env:{ek}", DEFAULT_PORT.get(proto), "env", ek
    # constructor first-arg host: SMTP("smtp.example.com")
    for lm in LIT_HOST.finditer(chunk):
        if _looks_host(lm.group(1)):
            pm = PORT_KV.search(chunk)
            port = int(pm.group(1)) if pm else None
            if port is None:
                after = chunk[lm.end(): lm.end() + 12]
                nm = re.match(r"""\s*,\s*(\d{2,5})""", after)
                if nm:
                    port = int(nm.group(1))
            port = port or DEFAULT_PORT.get(proto)
            return target_of(lm.group(1).lower(), port), port, "literal", None
    ek = _env_key(chunk)
    if ek and any(tok in ek for tok in ("HOST", "SMTP", "MAIL", "IMAP", "POP", "EMAIL", "MAILER")):
        if ek.endswith(("_PASSWORD", "_PASS", "_SECRET", "_PWD", "_USER", "_USERNAME")):
            ek = None
        else:
            return f"env:{ek}", DEFAULT_PORT.get(proto), "env", ek
    return None, None, "unknown", None


def _fact(rel, line, proto, target, op, via, chunk, conf="exact", extra=None):
    if not target or _test_path(rel):
        return None
    port = None
    if target and not str(target).startswith(("env:", "config:")) and ":" in str(target):
        p = str(target).rsplit(":", 1)[-1]
        if p.isdigit():
            port = int(p)
    mode, tls = _tls_mode(chunk, proto, port)
    if extra and extra.get("tls_mode"):
        mode = extra["tls_mode"]
        tls = True if mode in ("implicit", "starttls") else False if mode == "none" else tls
    creds = []
    ck = _cred_env(chunk)
    if ck:
        creds.append(ck)
    lit = _literal_password(chunk)
    verify_off = bool(VERIFY_OFF.search(chunk))
    f = {
        "file": rel, "line": line, "protocol": proto, "target": target, "op": op, "via": via,
        "creds": creds, "literal_credential": lit, "tls": tls, "tls_mode": mode,
        "tls_verify": False if verify_off else None,
        "plaintext": mode == "none" or tls is False,
        "confidence": conf, "address_source": "literal" if not str(target).startswith("env:") else "env",
        "heuristic": conf == "heuristic", "resource": _mailbox(chunk) if proto in ("imap", "pop3") else None,
        "scheme": TLS_SCHEME[proto] if mode == "implicit" else proto,
        "builder_dangerous": bool(re.search(r"builder_dangerous", chunk)),
        "ignore_tls": bool(re.search(r"ignoreTLS\s*[:=]\s*true", chunk, re.I)),
        "mailable": None, "env_key": None,
    }
    if extra:
        f.update({k: v for k, v in extra.items() if v is not None or k in extra})
    return f


def _add(facts, rel, text, pos, proto, via, chunk=None, conf="exact", extra=None, default_op=None):
    chunk = chunk if chunk is not None else _fn_chunk(text, pos)
    target, _port, src, ek = _host_port(chunk, proto)
    if not target:
        return
    op = default_op or _op(chunk, proto)
    if proto in ("imap", "pop3") and IDLE_OP.search(chunk):
        op = "idle"
    extra = dict(extra or {})
    extra.setdefault("address_source", src)
    extra.setdefault("env_key", ek)
    f = _fact(rel, _line_at(text, pos), proto, target, op, via, chunk, conf=conf, extra=extra)
    if f:
        facts.append(f)


# ---------------------------------------------------------------- per-language scans
def _scan_python(rel: str, text: str) -> list:
    facts: list = []
    if re.search(r"\bsmtplib\b|\baiosmtplib\b", text):
        for m in re.finditer(r"\b(?:smtplib\.)?(SMTP_SSL|SMTP)\s*\(|\baiosmtplib\.(SMTP|send)\s*\(", text):
            ctor = m.group(1) or m.group(2) or "SMTP"
            extra = {}
            if ctor == "SMTP_SSL":
                extra["tls_mode"] = "implicit"
            _add(facts, rel, text, m.start(), "smtp", "smtplib" if "smtplib" in text else "aiosmtplib",
                 extra=extra, default_op="send")
        for m in re.finditer(r"\.starttls\s*\(", text):
            _add(facts, rel, text, m.start(), "smtp", "smtplib", default_op="send",
                 extra={"tls_mode": "starttls"})
        for m in re.finditer(r"\.(send_message|sendmail|send)\s*\(", text):
            if "smtp" in _fn_chunk(text, m.start()).lower() or "smtplib" in text:
                _add(facts, rel, text, m.start(), "smtp", "smtplib", default_op="send")
    if re.search(r"\bimaplib\b|\bIMAP4", text):
        for m in re.finditer(r"\b(?:imaplib\.)?(IMAP4_SSL|IMAP4)\s*\(", text):
            extra = {"tls_mode": "implicit"} if m.group(1) == "IMAP4_SSL" else {}
            _add(facts, rel, text, m.start(), "imap", "imaplib", extra=extra, default_op="fetch")
    if re.search(r"imap_tools|MailBox\s*\(|MailBoxUnencrypted", text):
        for m in re.finditer(r"\bMailBox(?:Unencrypted|StartTls)?\s*\(", text):
            extra = {}
            if "Unencrypted" in m.group(0):
                extra["tls_mode"] = "none"
            elif "StartTls" in m.group(0):
                extra["tls_mode"] = "starttls"
            else:
                extra["tls_mode"] = "implicit"
            _add(facts, rel, text, m.start(), "imap", "imap-tools", extra=extra, default_op="fetch")
    if "aioimaplib" in text:
        for m in re.finditer(r"\b(?:IMAP4_SSL|IMAP4)\s*\(", text):
            extra = {"tls_mode": "implicit"} if "SSL" in m.group(0) else {}
            _add(facts, rel, text, m.start(), "imap", "aioimaplib", extra=extra, default_op="fetch")
    if re.search(r"\bpoplib\b|\bPOP3", text):
        for m in re.finditer(r"\b(?:poplib\.)?(POP3_SSL|POP3)\s*\(", text):
            extra = {"tls_mode": "implicit"} if m.group(1) == "POP3_SSL" else {}
            _add(facts, rel, text, m.start(), "pop3", "poplib", extra=extra, default_op="fetch")
    # Django settings
    if re.search(r"^EMAIL_HOST\s*=", text, re.M) or "EMAIL_URL" in text or "EMAIL_USE_TLS" in text:
        hm = re.search(r"""^EMAIL_HOST\s*=\s*(.+)$""", text, re.M)
        um = re.search(r"""^EMAIL_URL\s*=\s*(.+)$""", text, re.M)
        pos = (hm or um).start() if (hm or um) else 0
        chunk = text
        extra = {}
        if re.search(r"^EMAIL_USE_TLS\s*=\s*True", text, re.M) or re.search(r"^EMAIL_USE_SSL\s*=\s*True", text, re.M):
            extra["tls_mode"] = "implicit" if re.search(r"^EMAIL_USE_SSL\s*=\s*True", text, re.M) else "starttls"
        elif re.search(r"^EMAIL_USE_TLS\s*=\s*False", text, re.M):
            extra["tls_mode"] = "none"
        pm = re.search(r"""^EMAIL_PORT\s*=\s*(\d+)""", text, re.M)
        target, port, src, ek = _host_port(chunk, "smtp")
        if pm and target and not str(target).startswith("env:"):
            host = str(target).rsplit(":", 1)[0]
            port = int(pm.group(1))
            target = target_of(host, port)
        if target:
            f = _fact(rel, _line_at(text, pos), "smtp", target, "send", "django", chunk,
                      extra={**extra, "address_source": src, "env_key": ek})
            if f:
                facts.append(f)
    if re.search(r"django\.core\.mail|send_mail\s*\(|EmailMessage\s*\(", text):
        for m in re.finditer(r"(?<![\w.])(?:send_mail|send_mass_mail|mail_admins)\s*\(", text):
            if re.search(r"def\s+send_mail", text[max(0, m.start() - 8):m.start() + 12]):
                continue
            facts.append({
                "file": rel, "line": _line_at(text, m.start()), "protocol": "smtp",
                "target": None, "op": "send", "via": "django", "creds": [],
                "literal_credential": False, "tls": None, "tls_mode": None, "tls_verify": None,
                "plaintext": False, "confidence": "resolved", "address_source": "config",
                "heuristic": False, "resource": None, "scheme": "smtp",
                "builder_dangerous": False, "ignore_tls": False, "mailable": None,
                "env_key": None, "bind_default": True,
            })
        for m in re.finditer(r"\b(?:EmailMessage|EmailMultiAlternatives)\s*\(", text):
            facts.append({
                "file": rel, "line": _line_at(text, m.start()), "protocol": "smtp",
                "target": None, "op": "send", "via": "django", "creds": [],
                "literal_credential": False, "tls": None, "tls_mode": None, "tls_verify": None,
                "plaintext": False, "confidence": "resolved", "address_source": "config",
                "heuristic": False, "resource": None, "scheme": "smtp",
                "builder_dangerous": False, "ignore_tls": False, "mailable": None,
                "env_key": None, "bind_default": True,
            })
    if re.search(r"flask_mail|Flask-Mail|Mail\s*\(\s*app", text):
        _add(facts, rel, text, 0, "smtp", "flask-mail", chunk=text, default_op="send")
        if re.search(r"^MAIL_SERVER\s*=", text, re.M):
            hm = re.search(r"""^MAIL_SERVER\s*=\s*['\"]([^'\"]+)['\"]""", text, re.M)
            if hm and _looks_host(hm.group(1)):
                pm = re.search(r"""^MAIL_PORT\s*=\s*(\d+)""", text, re.M)
                port = int(pm.group(1)) if pm else 587
                extra = {}
                if re.search(r"^MAIL_USE_SSL\s*=\s*True", text, re.M):
                    extra["tls_mode"] = "implicit"
                    port = port if pm else 465
                elif re.search(r"^MAIL_USE_TLS\s*=\s*True", text, re.M):
                    extra["tls_mode"] = "starttls"
                f = _fact(rel, _line_at(text, hm.start()), "smtp", target_of(hm.group(1).lower(), port),
                          "send", "flask-mail", text, extra=extra)
                if f:
                    facts.append(f)
    return facts


def _scan_js(rel: str, text: str) -> list:
    facts: list = []
    if re.search(r"nodemailer|createTransport", text):
        for m in re.finditer(r"(?:nodemailer\.)?createTransport\s*\(", text):
            chunk = _call_chunk(text, m.start())
            extra = {}
            if re.search(r"secure\s*:\s*true", chunk):
                extra["tls_mode"] = "implicit"
            elif re.search(r"ignoreTLS\s*:\s*true", chunk):
                extra["tls_mode"] = "none"
            elif re.search(r"requireTLS\s*:\s*true", chunk):
                extra["tls_mode"] = "starttls"
            elif re.search(r"secure\s*:\s*false", chunk):
                extra["tls_mode"] = "starttls"
            _add(facts, rel, text, m.start(), "smtp", "nodemailer", chunk=chunk, extra=extra, default_op="send")
        for m in re.finditer(r"\.sendMail\s*\(", text):
            _add(facts, rel, text, m.start(), "smtp", "nodemailer", default_op="send")
            # sendMail may not repeat the host; bind to the file's transport later
            if facts and facts[-1].get("target") is None:
                facts[-1]["bind_default"] = True
            elif not any(f.get("via") == "nodemailer" and f["file"] == rel and f.get("target") for f in facts):
                facts.append({
                    "file": rel, "line": _line_at(text, m.start()), "protocol": "smtp",
                    "target": None, "op": "send", "via": "nodemailer", "creds": [],
                    "literal_credential": False, "tls": None, "tls_mode": None, "tls_verify": None,
                    "plaintext": False, "confidence": "resolved", "address_source": "config",
                    "heuristic": False, "resource": None, "scheme": "smtp",
                    "builder_dangerous": False, "ignore_tls": False, "mailable": None,
                    "env_key": None, "bind_default": True,
                })
    if re.search(r"emailjs|email\.server\.connect|SMTPClient", text):
        for m in re.finditer(r"(?:email\.server\.connect|SMTPClient|emailjs\.server\.connect)\s*\(", text):
            _add(facts, rel, text, m.start(), "smtp", "emailjs", default_op="send")
    if re.search(r"imapflow|ImapFlow", text):
        for m in re.finditer(r"new\s+ImapFlow\s*\(|ImapFlow\s*\(", text):
            extra = {}
            chunk = _call_chunk(text, m.start()) + _fn_chunk(text, m.start())
            if re.search(r"secure\s*:\s*true", chunk):
                extra["tls_mode"] = "implicit"
            _add(facts, rel, text, m.start(), "imap", "imapflow", chunk=chunk,
                 extra=extra, default_op="fetch")
        for m in re.finditer(r"\.idle\s*\(", text):
            _add(facts, rel, text, m.start(), "imap", "imapflow", default_op="idle")
    if re.search(r"""['\"]imap['\"]|node-imap|new\s+Imap\s*\(""", text):
        for m in re.finditer(r"new\s+Imap\s*\(", text):
            extra = {}
            chunk = _call_chunk(text, m.start())
            if re.search(r"tls\s*:\s*true", chunk):
                extra["tls_mode"] = "implicit"
            elif re.search(r"tls\s*:\s*false", chunk):
                extra["tls_mode"] = "none"
            _add(facts, rel, text, m.start(), "imap", "node-imap", chunk=chunk,
                 extra=extra, default_op="fetch")
    return facts


def _scan_php(rel: str, text: str) -> list:
    facts: list = []
    if "PHPMailer" in text or "isSMTP" in text:
        for m in re.finditer(r"->isSMTP\s*\(|new\s+PHPMailer", text):
            chunk = _fn_chunk(text, m.start())
            extra = {}
            if re.search(r"SMTPSecure\s*=\s*['\"]ssl['\"]", chunk):
                extra["tls_mode"] = "implicit"
            elif re.search(r"SMTPSecure\s*=\s*['\"]tls['\"]", chunk):
                extra["tls_mode"] = "starttls"
            elif re.search(r"SMTPSecure\s*=\s*(?:false|['\"]['\"])", chunk):
                extra["tls_mode"] = "none"
            hm = re.search(r"""->Host\s*=\s*['\"]([^'\"]+)['\"]""", chunk)
            if hm and _looks_host(hm.group(1)):
                pm = re.search(r"""->Port\s*=\s*(\d+)""", chunk)
                port = int(pm.group(1)) if pm else DEFAULT_PORT["smtp"]
                f = _fact(rel, _line_at(text, m.start()), "smtp",
                          target_of(hm.group(1).lower(), port), "send", "phpmailer", chunk, extra=extra)
                if f:
                    facts.append(f)
            else:
                _add(facts, rel, text, m.start(), "smtp", "phpmailer", chunk=chunk, extra=extra, default_op="send")
    if re.search(r"Net_SMTP|Mail_smtp|pear/net_smtp", text):
        for m in re.finditer(r"new\s+(?:Net_SMTP|Mail_smtp)\s*\(", text):
            _add(facts, rel, text, m.start(), "smtp", "pear/net_smtp", default_op="send")
    if "MAILER_DSN" in text or re.search(r"smtp(?:s)?://", text):
        for m in URL_RX.finditer(text):
            proto = "smtp"
            scheme = m.group(1).split("://", 1)[0].lower()
            if scheme.startswith("imap"):
                proto = "imap"
            elif scheme.startswith("pop"):
                proto = "pop3"
            extra = {"tls_mode": "implicit"} if scheme.endswith("s") else {}
            _add(facts, rel, text, m.start(), proto, "symfony-mailer", extra=extra,
                 default_op="send" if proto == "smtp" else "fetch")
        if re.search(r"MAILER_DSN.*=.*\$|MAILER_DSN.*%env|sprintf\s*\(.*smtp", text):
            facts.append({
                "file": rel, "line": 1, "protocol": "smtp", "target": "env:MAILER_DSN",
                "op": "send", "via": "symfony-mailer", "creds": [], "literal_credential": False,
                "tls": None, "tls_mode": None, "tls_verify": None, "plaintext": False,
                "confidence": "heuristic", "address_source": "env", "heuristic": True,
                "resource": None, "scheme": "smtp", "builder_dangerous": False,
                "ignore_tls": False, "mailable": None, "env_key": "MAILER_DSN",
            })
    if re.search(r"Mail::|->send\s*\(\s*new\s+", text):
        for m in re.finditer(
            r"""Mail::(?:mailer\(\s*['\"]smtp['\"]\s*\)\s*->)?(?:to|cc|bcc|send|raw|html|queue|later)\s*\(""",
            text,
        ):
            window = text[m.start(): m.start() + 400]
            mm = re.search(r"new\s+\\?([A-Z][\w\\]+)\s*\(", window)
            mailable = mm.group(1).split("\\")[-1] if mm else None
            heuristic = bool(re.search(r"Mail::mailer\(\s*\$", text[m.start(): m.start() + 80]))
            named_smtp = bool(re.search(r"""Mail::mailer\(\s*['\"]smtp['\"]""", text[max(0, m.start() - 40): m.start() + 80]))
            facts.append({
                "file": rel, "line": _line_at(text, m.start()), "protocol": "smtp",
                "target": None, "op": "send", "via": "laravel-mail", "creds": [],
                "literal_credential": False, "tls": None, "tls_mode": None, "tls_verify": None,
                "plaintext": False, "confidence": "heuristic" if heuristic else "resolved",
                "address_source": "config", "heuristic": heuristic, "resource": None,
                "scheme": "smtp", "builder_dangerous": False, "ignore_tls": False,
                "mailable": mailable, "env_key": None, "bind_default": True,
                "named_smtp": named_smtp, "needs_default_smtp": not named_smtp and not heuristic,
            })
        if re.search(r"Mail::mailer\(\s*\$", text):
            facts.append({
                "file": rel, "line": 1, "protocol": "smtp", "target": None, "op": "send",
                "via": "laravel-mail", "creds": [], "literal_credential": False, "tls": None,
                "tls_mode": None, "tls_verify": None, "plaintext": False, "confidence": "heuristic",
                "address_source": "config", "heuristic": True, "resource": None, "scheme": "smtp",
                "builder_dangerous": False, "ignore_tls": False, "mailable": None,
                "env_key": None, "bind_default": True,
            })
    if re.search(r"function\s+via\s*\(", text) and re.search(r"""['\"]mail['\"]""", text):
        facts.append({
            "file": rel, "line": 1, "protocol": "smtp", "target": None, "op": "send",
            "via": "laravel-notification", "creds": [], "literal_credential": False,
            "tls": None, "tls_mode": None, "tls_verify": None, "plaintext": False,
            "confidence": "resolved", "address_source": "config", "heuristic": False,
            "resource": None, "scheme": "smtp", "builder_dangerous": False, "ignore_tls": False,
            "mailable": None, "env_key": None, "bind_default": True,
        })
    # IMAP
    if re.search(r"imap_open\s*\(", text):
        for m in re.finditer(r"""imap_open\s*\(\s*['\"]\{([^}:'\"]+)(?::(\d+))?[^'\"]*\}""", text):
            host = m.group(1).lower()
            port = int(m.group(2)) if m.group(2) else 143
            extra = {}
            chunk = text[m.start(): m.start() + 300]
            if re.search(r"/ssl|/imap/ssl|:993", chunk) or port == 993:
                extra["tls_mode"] = "implicit"
                port = port if m.group(2) else 993
            if _looks_host(host):
                f = _fact(rel, _line_at(text, m.start()), "imap", target_of(host, port),
                          "fetch", "ext-imap", chunk, extra=extra)
                if f:
                    facts.append(f)
    if re.search(r"Webklex|PhpImap|php-imap", text):
        for m in re.finditer(r"(?:ClientManager|Client)\s*\(|->make\s*\(", text):
            chunk = _fn_chunk(text, m.start())
            extra = {}
            if re.search(r"encryption['\"]?\s*=>\s*['\"]ssl['\"]|port['\"]?\s*=>\s*993", chunk):
                extra["tls_mode"] = "implicit"
            hm = re.search(r"""['\"]host['\"]\s*=>\s*['\"]([^'\"]+)['\"]""", chunk)
            pm = re.search(r"""['\"]port['\"]\s*=>\s*(\d+)""", chunk)
            if hm and _looks_host(hm.group(1)):
                port = int(pm.group(1)) if pm else (993 if extra.get("tls_mode") == "implicit" else 143)
                f = _fact(rel, _line_at(text, m.start()), "imap",
                          target_of(hm.group(1).lower(), port), "fetch", "webklex/php-imap",
                          chunk, extra=extra)
                if f:
                    facts.append(f)
            else:
                _add(facts, rel, text, m.start(), "imap", "webklex/php-imap", extra=extra, default_op="fetch")
    if re.search(r"Horde_Imap_Client|horde/imap", text):
        for m in re.finditer(r"Horde_Imap_Client_\w+\s*\(", text):
            chunk = _call_chunk(text, m.start()) + _fn_chunk(text, m.start())
            extra = {}
            if re.search(r"secure['\"]?\s*=>\s*['\"]ssl['\"]|port['\"]?\s*=>\s*993", chunk):
                extra["tls_mode"] = "implicit"
            hm = re.search(r"""['\"]hostspec['\"]\s*=>\s*['\"]([^'\"]+)['\"]""", chunk)
            pm = re.search(r"""['\"]port['\"]\s*=>\s*(\d+)""", chunk)
            if hm and _looks_host(hm.group(1)):
                port = int(pm.group(1)) if pm else (993 if extra.get("tls_mode") == "implicit" else 143)
                f = _fact(rel, _line_at(text, m.start()), "imap",
                          target_of(hm.group(1).lower(), port), "fetch", "horde/imap_client",
                          chunk, extra=extra)
                if f:
                    facts.append(f)
            else:
                _add(facts, rel, text, m.start(), "imap", "horde/imap_client", chunk=chunk,
                     extra=extra, default_op="fetch")
    if "stream_socket_client" in text and re.search(r"imap|993|143", text, re.I):
        for m in re.finditer(r"stream_socket_client\s*\(", text):
            chunk = text[m.start(): m.start() + 250]
            extra = {"tls_mode": "implicit"} if re.search(r"ssl://|:993", chunk) else {}
            sm = re.search(r"(?:ssl|tls|imap)://([A-Za-z0-9._-]+)(?::(\d+))?", chunk)
            if sm and _looks_host(sm.group(1)):
                port = int(sm.group(2)) if sm.group(2) else (993 if extra else 143)
                f = _fact(rel, _line_at(text, m.start()), "imap",
                          target_of(sm.group(1).lower(), port), "fetch", "stream_socket_client",
                          chunk, extra=extra)
                if f:
                    facts.append(f)
            else:
                _add(facts, rel, text, m.start(), "imap", "stream_socket_client", chunk=chunk,
                     extra=extra, default_op="fetch")
    # Laravel mail.php: one fact per smtp mailer block
    if rel.endswith("config/mail.php") or rel.endswith("mail.php") and "mailers" in text:
        for hm in re.finditer(r"""['\"]host['\"]\s*=>\s*([^,\n]+)""", text):
            window = text[hm.start(): hm.start() + 220]
            back = text[max(0, hm.start() - 120): hm.start()]
            tm = re.search(r"""['\"]transport['\"]\s*=>\s*['\"](\w+)['\"]""", back)
            if tm and tm.group(1).lower() != "smtp":
                continue
            port_m = re.search(r"""['\"]port['\"]\s*=>\s*([^,\n]+)""", window)
            enc_m = re.search(r"""['\"]encryption['\"]\s*=>\s*([^,\n]+)""", window)
            extra = {}
            if enc_m:
                ev = enc_m.group(1)
                if re.search(r"ssl", ev, re.I):
                    extra["tls_mode"] = "implicit"
                elif re.search(r"tls", ev, re.I):
                    extra["tls_mode"] = "starttls"
                elif re.search(r"null|false|none", ev, re.I):
                    extra["tls_mode"] = "none"
            expr = hm.group(1)
            ek = _env_key(expr)
            lit = re.search(r"""['\"]([^'\"]+)['\"]""", expr)
            target, src = None, "config"
            if ek:
                target, src = f"env:{ek}", "env"
            elif lit and _looks_host(lit.group(1)):
                pw = None
                if port_m:
                    pl = re.search(r"(\d{2,5})", port_m.group(1))
                    pw = int(pl.group(1)) if pl else None
                target = target_of(lit.group(1).lower(), pw or DEFAULT_PORT["smtp"])
                src = "literal"
            if target:
                f = _fact(rel, _line_at(text, hm.start()), "smtp", target, "send", "laravel-mail",
                          window, extra={**extra, "address_source": src, "env_key": ek})
                if f:
                    facts.append(f)
    if re.search(r"Transport::fromDsn|Mailer\s*\(", text) or "MAILER_DSN" in text:
        for m in re.finditer(r"Transport::fromDsn|->send\s*\(", text):
            facts.append({
                "file": rel, "line": _line_at(text, m.start()), "protocol": "smtp",
                "target": None, "op": "send", "via": "symfony-mailer", "creds": [],
                "literal_credential": False, "tls": None, "tls_mode": None, "tls_verify": None,
                "plaintext": False, "confidence": "resolved", "address_source": "config",
                "heuristic": False, "resource": None, "scheme": "smtp",
                "builder_dangerous": False, "ignore_tls": False, "mailable": None,
                "env_key": None, "bind_default": True,
            })
    return facts


def _scan_rust(rel: str, text: str) -> list:
    facts: list = []
    if "SmtpTransport" in text or "lettre" in text:
        for m in re.finditer(
            r"SmtpTransport::(relay|starttls_relay|builder_dangerous)\s*\(",
            text,
        ):
            kind = m.group(1)
            extra = {
                "relay": {"tls_mode": "implicit"},
                "starttls_relay": {"tls_mode": "starttls"},
                "builder_dangerous": {"tls_mode": "none"},
            }[kind]
            chunk = _call_chunk(text, m.start()) 
            hm = re.search(r"""\(\s*['\"]([^'\"]+)['\"]""", chunk)
            if hm and _looks_host(hm.group(1)):
                port = 465 if kind == "relay" else 587 if kind == "starttls_relay" else 25
                f = _fact(rel, _line_at(text, m.start()), "smtp",
                          target_of(hm.group(1).lower(), port), "send", "lettre",
                          chunk, extra=extra)
                if f:
                    if kind == "builder_dangerous":
                        f["tls_verify"] = False
                        f["builder_dangerous"] = True
                        f["plaintext"] = True
                    facts.append(f)
            else:
                _add(facts, rel, text, m.start(), "smtp", "lettre", extra=extra, default_op="send")
        for m in re.finditer(r"\.send\s*\(", text):
            if "SmtpTransport" in text or "lettre" in text:
                facts.append({
                    "file": rel, "line": _line_at(text, m.start()), "protocol": "smtp",
                    "target": None, "op": "send", "via": "lettre", "creds": [],
                    "literal_credential": False, "tls": None, "tls_mode": None, "tls_verify": None,
                    "plaintext": False, "confidence": "resolved", "address_source": "config",
                    "heuristic": False, "resource": None, "scheme": "smtp",
                    "builder_dangerous": False, "ignore_tls": False, "mailable": None,
                    "env_key": None, "bind_default": True,
                })
    if re.search(r"async.imap|async_imap|AsyncImap", text):
        for m in re.finditer(r"async_imap::connect\s*\(|async_imap::Client::connect\s*\(", text):
            chunk = _call_chunk(text, m.start()) + _fn_chunk(text, m.start())
            extra = {"tls_mode": "implicit"}
            hm = re.search(r"""['\"]([^'\"]+)['\"]""", chunk)
            pm = re.search(r",\s*(\d{2,5})", chunk)
            if hm and _looks_host(hm.group(1)):
                port = int(pm.group(1)) if pm else 993
                if port != 993:
                    extra["tls_mode"] = "none" if port == 143 else extra["tls_mode"]
                f = _fact(rel, _line_at(text, m.start()), "imap",
                          target_of(hm.group(1).lower(), port), "fetch", "async-imap",
                          chunk, extra=extra)
                if f:
                    facts.append(f)
            else:
                _add(facts, rel, text, m.start(), "imap", "async-imap", chunk=chunk,
                     extra=extra, default_op="fetch")
    return facts


def _scan_java(rel: str, text: str) -> list:
    facts: list = []
    if re.search(r"jakarta\.mail|javax\.mail|JavaMailSender|Session\.getInstance|mail\.smtp", text):
        extra_file = {}
        for hm in re.finditer(r"""mail\.smtp\.host['\"]?\s*[,:=]\s*['\"]([^'\"]+)['\"]""", text):
            chunk = _fn_chunk(text, hm.start())
            extra = {}
            pm = re.search(r"""mail\.smtp\.port['\"]?\s*[,:=]\s*['\"]?(\d+)""", chunk)
            if re.search(r"mail\.smtp\.ssl\.enable['\"]?\s*[,:=]\s*['\"]?true|mail\.smtp\.socketFactory", chunk):
                extra["tls_mode"] = "implicit"
            elif re.search(r"mail\.smtp\.starttls\.enable['\"]?\s*[,:=]\s*['\"]?true", chunk):
                extra["tls_mode"] = "starttls"
            if _looks_host(hm.group(1)):
                port = int(pm.group(1)) if pm else DEFAULT_PORT["smtp"]
                f = _fact(rel, _line_at(text, hm.start()), "smtp",
                          target_of(hm.group(1).lower(), port), "send", "jakarta-mail", chunk, extra=extra)
                if f:
                    pw = re.search(r"""mail\.smtp\.password['\"]?\s*[,:=]\s*['\"]([^'\"]+)['\"]""", chunk)
                    if pw:
                        f["literal_credential"] = True
                    facts.append(f)
        if not facts and ("JavaMailSender" in text or "mail.smtp" in text):
            _add(facts, rel, text, 0, "smtp", "jakarta-mail", chunk=text, extra=extra_file, default_op="send")
    if re.search(r"spring\.mail\.|JavaMailSender", text):
        _add(facts, rel, text, 0, "smtp", "spring-mail", chunk=text, default_op="send")
        for m in re.finditer(r"\.(send|sendMail)\s*\(", text):
            facts.append({
                "file": rel, "line": _line_at(text, m.start()), "protocol": "smtp",
                "target": None, "op": "send", "via": "spring-mail", "creds": [],
                "literal_credential": False, "tls": None, "tls_mode": None, "tls_verify": None,
                "plaintext": False, "confidence": "resolved", "address_source": "config",
                "heuristic": False, "resource": None, "scheme": "smtp",
                "builder_dangerous": False, "ignore_tls": False, "mailable": None,
                "env_key": None, "bind_default": True,
            })
    # IMAP / POP3 stores
    sm = re.search(r"""(?:getStore|Store)\s*\(\s*['\"](imaps?|pop3s?)['\"]""", text)
    if sm or re.search(r"mail\.imap|mail\.imaps|mail\.pop3|mail\.store\.protocol", text):
        proto = "imap"
        extra = {}
        scheme = sm.group(1) if sm else ""
        if scheme.startswith("pop"):
            proto = "pop3"
        if scheme.endswith("s") or "imaps" in text or "pop3s" in text:
            extra["tls_mode"] = "implicit"
        hosts = []
        for hm in re.finditer(
            r"""(?:mail\.imaps?\.host|mail\.pop3s?\.host)['\"]?\s*[,:=]\s*['\"]([^'\"]+)['\"]""", text
        ):
            hosts.append((hm.group(1), hm.start()))
        for cm in re.finditer(r"""\.connect\s*\(\s*['\"]([^'\"]+)['\"]""", text):
            hosts.append((cm.group(1), cm.start()))
        found = False
        seen_h = set()
        for host, pos in hosts:
            if not _looks_host(host) or host.lower() in seen_h:
                continue
            seen_h.add(host.lower())
            chunk = _fn_chunk(text, pos)
            p = proto
            ex = dict(extra)
            local_scheme = ""
            sm2 = re.search(r"""getStore\s*\(\s*['\"](imaps?|pop3s?)['\"]""", chunk)
            if sm2:
                local_scheme = sm2.group(1)
            if host.startswith("pop.") or "pop3" in (local_scheme or scheme):
                p = "pop3"
            elif host.startswith("imap.") or (local_scheme or scheme).startswith("imap"):
                p = "imap"
            if (local_scheme or scheme).endswith("s") or "imaps" in chunk or "pop3s" in chunk:
                ex["tls_mode"] = "implicit"
            port = IMPLICIT_PORT[p] if ex.get("tls_mode") == "implicit" else DEFAULT_PORT[p]
            f = _fact(rel, _line_at(text, pos), p, target_of(host.lower(), port), "fetch",
                      "jakarta-mail", chunk, extra=ex)
            if f:
                facts.append(f)
                found = True
        if not found:
            _add(facts, rel, text, 0, proto, "jakarta-mail", chunk=_fn_chunk(text, 0), extra=extra,
                 default_op="fetch")
    return facts


def _scan_dart_swift(rel: str, text: str) -> list:
    facts: list = []
    if "SmtpServer" in text or "package:mailer" in text:
        for m in re.finditer(r"SmtpServer\s*\(", text):
            chunk = text[m.start(): m.start() + 300]
            extra = {}
            if re.search(r"ssl\s*:\s*true", chunk):
                extra["tls_mode"] = "implicit"
            elif re.search(r"allowInsecure\s*:\s*true", chunk):
                extra["tls_mode"] = "none"
            hm = re.search(r"""SmtpServer\s*\(\s*['\"]([^'\"]+)['\"]""", chunk)
            if hm and _looks_host(hm.group(1)):
                pm = re.search(r"port\s*:\s*(\d+)", chunk)
                port = int(pm.group(1)) if pm else (465 if extra.get("tls_mode") == "implicit" else 587)
                f = _fact(rel, _line_at(text, m.start()), "smtp",
                          target_of(hm.group(1).lower(), port), "send", "mailer",
                          _fn_chunk(text, m.start()), extra=extra)
                if f:
                    facts.append(f)
            else:
                _add(facts, rel, text, m.start(), "smtp", "mailer", extra=extra, default_op="send")
    if "enough_mail" in text or "MailClient" in text:
        for m in re.finditer(r"MailAccount|MailClient|discover\s*\(", text):
            _add(facts, rel, text, m.start(), "imap", "enough_mail", default_op="fetch")
            break
    if re.search(r"MailCore|MCOSMTPSession|MCOIMAPSession|MCOPOPSession", text):
        if "MCOSMTPSession" in text or "SMTP" in text:
            hm = re.search(r"""hostname\s*=\s*['\"]([^'\"]+)['\"]""", text)
            if hm and _looks_host(hm.group(1)):
                f = _fact(rel, 1, "smtp", target_of(hm.group(1).lower(), 587), "send", "MailCore2", text)
                if f:
                    facts.append(f)
        if "MCOIMAPSession" in text:
            hm = re.search(r"""hostname\s*=\s*['\"]([^'\"]+)['\"]""", text)
            if hm and _looks_host(hm.group(1)):
                f = _fact(rel, 1, "imap", target_of(hm.group(1).lower(), 993), "fetch", "MailCore2",
                          text, extra={"tls_mode": "implicit"})
                if f:
                    facts.append(f)
        if "MCOPOPSession" in text:
            hm = re.search(r"""hostname\s*=\s*['\"]([^'\"]+)['\"]""", text)
            if hm and _looks_host(hm.group(1)):
                f = _fact(rel, 1, "pop3", target_of(hm.group(1).lower(), 995), "fetch", "MailCore2",
                          text, extra={"tls_mode": "implicit"})
                if f:
                    facts.append(f)
    return facts


def _scan_config(rel: str, text: str) -> list:
    facts: list = []
    # Symfony MAILER_DSN
    m = re.search(r"""^MAILER_DSN\s*=\s*(\S+)""", text, re.M)
    if m:
        raw = m.group(1).strip().strip("\"'")
        d = parse_dsn(raw) if "://" in raw else None
        extra = {}
        if raw.lower().startswith("smtps://"):
            extra["tls_mode"] = "implicit"
        elif raw.lower().startswith("smtp://"):
            extra["tls_mode"] = "starttls" if ":587" in raw or raw.count(":") <= 2 else extra.get("tls_mode")
        if d and d.get("host") and _looks_host(d["host"]):
            f = _fact(rel, _line_at(text, m.start()), "smtp",
                      target_of(d["host"], d.get("port") or DEFAULT_PORT["smtp"]),
                      "send", "symfony-mailer", raw, extra=extra)
            if f:
                if d.get("has_password"):
                    f["literal_credential"] = True
                facts.append(f)
        elif "${" in raw or "%" in raw:
            facts.append({
                "file": rel, "line": _line_at(text, m.start()), "protocol": "smtp",
                "target": "env:MAILER_DSN", "op": "send", "via": "symfony-mailer", "creds": [],
                "literal_credential": False, "tls": None, "tls_mode": None, "tls_verify": None,
                "plaintext": False, "confidence": "heuristic", "address_source": "env",
                "heuristic": True, "resource": None, "scheme": "smtp",
                "builder_dangerous": False, "ignore_tls": False, "mailable": None,
                "env_key": "MAILER_DSN",
            })
    # Spring / Jakarta properties
    hm = re.search(r"""^(?:spring\.mail\.host|mail\.smtp\.host)\s*[=:]\s*(\S+)""", text, re.M)
    if hm:
        host = hm.group(1).strip().strip("\"'")
        pm = re.search(r"""^(?:spring\.mail\.port|mail\.smtp\.port)\s*[=:]\s*(\d+)""", text, re.M)
        port = int(pm.group(1)) if pm else DEFAULT_PORT["smtp"]
        extra = {}
        if re.search(r"spring\.mail\.properties\.mail\.smtp\.ssl\.enable\s*[=:]\s*true|mail\.smtp\.ssl\.enable\s*[=:]\s*true", text):
            extra["tls_mode"] = "implicit"
        elif re.search(r"starttls\.enable\s*[=:]\s*true|spring\.mail\.properties\.mail\.smtp\.starttls", text):
            extra["tls_mode"] = "starttls"
        if host.startswith("${"):
            ek = re.search(r"\$\{(\w+)", host)
            target = f"env:{ek.group(1)}" if ek else None
            src = "env"
        elif _looks_host(host):
            target, src = target_of(host.lower(), port), "literal"
        else:
            target, src = None, "config"
        if target:
            f = _fact(rel, _line_at(text, hm.start()), "smtp", target, "send", "spring-mail", text,
                      extra={**extra, "address_source": src})
            if f:
                facts.append(f)
    return facts


def collect_file(rel: str, text: str) -> list:
    if _test_path(rel):
        return []
    facts: list = []
    ext = os.path.splitext(rel)[1].lower()
    name = os.path.basename(rel)
    if ext == ".py":
        facts += _scan_python(rel, text)
    elif ext in (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx"):
        facts += _scan_js(rel, text)
    elif ext == ".php":
        facts += _scan_php(rel, text)
    elif ext == ".rs":
        facts += _scan_rust(rel, text)
    elif ext in (".java", ".kt", ".kts"):
        facts += _scan_java(rel, text)
    elif ext in (".dart", ".swift"):
        facts += _scan_dart_swift(rel, text)
    if name in CONFIG_NAMES or ext in CONFIG_EXTS or name.startswith(".env"):
        facts += _scan_config(rel, text)
        if ext == ".php":
            facts += _scan_php(rel, text)
    # DSN literals in any scanned file
    if URL_RX.search(text) and ext not in (".php",):
        for m in URL_RX.finditer(text):
            scheme = m.group(1).split("://", 1)[0].lower()
            proto = "imap" if scheme.startswith("imap") else "pop3" if scheme.startswith("pop") else "smtp"
            extra = {"tls_mode": "implicit"} if scheme.endswith("s") else {}
            _add(facts, rel, text, m.start(), proto, "dsn", extra=extra,
                 default_op="send" if proto == "smtp" else "fetch")
    seen = set()
    out = []
    for f in facts:
        key = (f["file"], f["line"], f["protocol"], f.get("target"), f["op"], f["via"])
        if key in seen:
            continue
        seen.add(key)
        out.append(f)
    return out


def collect(root) -> list:
    root = Path(root)
    facts: list = []
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in SKIP and not d.startswith(".")]
        for fn in fns:
            ext = os.path.splitext(fn)[1].lower()
            special = fn in CONFIG_NAMES or fn.startswith(".env") or ext in CONFIG_EXTS
            if ext not in EXTS and not special:
                continue
            p = os.path.join(dp, fn)
            try:
                if os.path.getsize(p) > 1_500_000:
                    continue
                text = open(p, errors="replace").read()
            except OSError:
                continue
            if fn == ".env":
                continue
            if not special and not MARK.search(text):
                continue
            rel = os.path.relpath(p, root).replace(os.sep, "/")
            facts += collect_file(rel, text)
    return facts


def _owner(builder, rel: str, line: int) -> str | None:
    best = None
    best_span = None
    for n in builder.nodes.values():
        if (n.file or "").replace("\\", "/") != rel or n.kind not in ("function", "method"):
            continue
        lo = n.line or 0
        hi = n.end_line or lo
        if lo <= line <= hi:
            span = hi - lo
            if best is None or span < best_span:
                best, best_span = n, span
    if best is not None:
        return best.id
    for n in builder.nodes.values():
        if (n.file or "").replace("\\", "/") == rel and n.kind in ("module", "script", "class"):
            return n.id
    return None


def _skip_src(builder, src: str) -> bool:
    if src.startswith("test:"):
        return True
    n = builder.nodes.get(src)
    if n is None:
        return False
    if is_test_node(n) or (n.attrs or {}).get("test_only"):
        return True
    return False


def _pick_mail(builder, proto: str, host: str | None = None):
    hits = [n for n in builder.nodes.values()
            if n.kind == "external" and (n.attrs or {}).get("protocol") == proto]
    if host:
        for n in hits:
            a = n.attrs or {}
            if (a.get("host") or "").lower() == host.lower() or host.lower() in n.id.lower():
                return n
        return None
    return hits[0] if len(hits) == 1 else (hits[0] if hits else None)


def _class_id(builder, name: str) -> str | None:
    if not name:
        return None
    hits = [n.id for n in builder.nodes.values()
            if n.kind == "class" and (n.name == name or (n.fqn or "").endswith("\\" + name) or (n.fqn or "").endswith("." + name))]
    return hits[0] if len(hits) == 1 else (hits[0] if hits else None)


def _merge_tls(n, f):
    if f.get("tls_mode") and f["tls_mode"] != "unknown":
        prev = n.attrs.get("tls_mode")
        rank = {"none": 0, "unknown": 1, "starttls": 2, "implicit": 3}
        if prev is None or rank.get(f["tls_mode"], 0) >= rank.get(prev, 0):
            n.attrs["tls_mode"] = f["tls_mode"]
    if f.get("scheme"):
        if f["scheme"] in ("smtps", "imaps", "pop3s") or not n.attrs.get("scheme"):
            n.attrs["scheme"] = f["scheme"]
    if f.get("tls") is False:
        n.attrs["tls"] = False
    elif f.get("tls") is True and n.attrs.get("tls") is None:
        n.attrs["tls"] = True
    if f.get("plaintext"):
        n.attrs["plaintext"] = True
    if f.get("tls_verify") is False:
        n.attrs["tls_verify"] = False
    if f.get("builder_dangerous"):
        n.attrs["builder_dangerous"] = True
    if f.get("ignore_tls"):
        n.attrs["ignore_tls"] = True
    if f.get("resource") and not n.attrs.get("resource"):
        n.attrs["resource"] = f["resource"]
    if f.get("literal_credential"):
        n.attrs["credential_literal"] = True
        if n.attrs.get("credential_source") != "env":
            n.attrs["credential_source"] = "literal"
            n.attrs["credential_at"] = f"{f['file']}:{f['line']}"


def attach_mail(builder, root, node, cred, st) -> None:
    root = Path(root)
    try:
        facts = collect(root)
    except OSError:
        return
    ex = read_env_example(root)
    # first pass: facts with a target create / update nodes
    pending_bind = []
    for f in facts:
        if f.get("bind_default") and not f.get("target"):
            pending_bind.append(f)
            continue
        target = f.get("target")
        if not target:
            pending_bind.append(f)
            continue
        conf = f["confidence"]
        addr_src = f.get("address_source") or "literal"
        env_key = f.get("env_key")
        if isinstance(target, str) and target.startswith("env:"):
            env_key = env_key or target[4:]
            sample = ex.get(env_key)
            if sample and sample[0]:
                raw = str(sample[0])
                d = parse_dsn(raw) if "://" in raw else None
                if d and d.get("host") and _looks_host(d["host"]):
                    target = target_of(d["host"], d.get("port") or DEFAULT_PORT.get(f["protocol"]))
                    addr_src = "env-example"
                    conf = "resolved" if conf == "exact" else conf
                    if d.get("scheme", "").endswith("s"):
                        f["tls_mode"] = "implicit"
                        f["scheme"] = d["scheme"]
                        f["tls"] = True
                elif _looks_host(raw.split(":")[0]):
                    host = raw.split(":")[0].lower()
                    port = DEFAULT_PORT.get(f["protocol"])
                    if ":" in raw and raw.rsplit(":", 1)[-1].isdigit():
                        port = int(raw.rsplit(":", 1)[-1])
                    target = target_of(host, port)
                    addr_src = "env-example"
                    conf = "resolved" if conf == "exact" else conf
        host = None
        if target and not str(target).startswith(("env:", "config:")) and ":" in str(target):
            h, _, p = str(target).rpartition(":")
            if p.isdigit():
                host = h
        if host and (host in LOOPBACK or host.startswith("127.")):
            continue
        src = _owner(builder, f["file"], f["line"])
        if not src:
            src = builder.add_node("script", f["file"], name=f["file"], file=f["file"], line=1,
                                   lang=_lang(f["file"]))
        attrs = {
            "library": f["via"], "address_source": addr_src, "tls": f.get("tls"),
            "tls_mode": f.get("tls_mode"), "scheme": f.get("scheme") or f["protocol"],
            "resource": f.get("resource"),
        }
        if host:
            attrs["host"] = host
        nid = node(f["protocol"], target, attrs, conf)
        n = builder.nodes[nid]
        _merge_tls(n, f)
        extra = {"via": f["via"], "op": f["op"]}
        if f.get("literal_credential"):
            extra["literal_credential"] = True
        if f.get("tls_verify") is False:
            extra["tls_verify"] = False
        if f.get("heuristic"):
            extra["heuristic"] = True
        if f.get("resource"):
            extra["resource"] = f["resource"]
        if not _skip_src(builder, src):
            builder.add_edge(src, nid, "CONNECTS_TO", f["file"], f["line"], conf, **extra)
            st["connects"] = st.get("connects", 0) + 1
            st["mail"] = st.get("mail", 0) + 1
        if f.get("mailable"):
            cid = _class_id(builder, f["mailable"])
            if cid:
                builder.add_edge(cid, nid, "CONNECTS_TO", f["file"], f["line"], conf, op="send",
                                 via="laravel-mailable")
        if env_key:
            eid = f"env:{env_key}"
            if eid not in builder.nodes:
                builder.add_node("env", env_key, lang="env")
            builder.add_edge(nid, eid, "CONFIGURED_BY", None, None, conf)
        if f.get("creds"):
            for k in f["creds"]:
                if f"env:{k}" not in builder.nodes:
                    builder.add_node("env", k, lang="env")
            cred(nid, f["creds"])
            n.attrs["credential_source"] = "env"
            n.attrs["credential_at"] = f"env:{f['creds'][0]}"

    # bind send / fetch sites that use the configured default transport
    defaults = {p: _pick_mail(builder, p) for p in MAIL_FAMILY}
    # Laravel MAIL_HOST from env example if still missing
    if defaults["smtp"] is None:
        for key in ("MAIL_HOST", "SMTP_HOST", "EMAIL_HOST", "MAIL_SERVER"):
            sample = ex.get(key)
            if sample and sample[0] and _looks_host(str(sample[0]).split(":")[0]):
                host = str(sample[0]).split(":")[0].lower()
                port = DEFAULT_PORT["smtp"]
                pk = {"MAIL_HOST": "MAIL_PORT", "SMTP_HOST": "SMTP_PORT", "EMAIL_HOST": "EMAIL_PORT"}.get(key)
                if pk and ex.get(pk) and str(ex[pk][0] or "").isdigit():
                    port = int(ex[pk][0])
                nid = node("smtp", target_of(host, port),
                           {"address_source": "env-example", "library": "mail-config"}, "resolved")
                defaults["smtp"] = builder.nodes[nid]
                eid = f"env:{key}"
                if eid not in builder.nodes:
                    builder.add_node("env", key, lang="env")
                builder.add_edge(nid, eid, "CONFIGURED_BY", None, None, "resolved")
                break
        dsn = ex.get("MAILER_DSN") or ex.get("EMAIL_URL") or ex.get("SMTP_URL")
        if defaults["smtp"] is None and dsn and dsn[0] and "://" in str(dsn[0]):
            parsed = parse_dsn(str(dsn[0]))
            if parsed and parsed.get("host") and _looks_host(parsed["host"]):
                nid = node("smtp", target_of(parsed["host"], parsed.get("port") or DEFAULT_PORT["smtp"]),
                           {"address_source": "env-example", "scheme": parsed.get("scheme"),
                            "tls": parsed.get("tls")}, "resolved")
                defaults["smtp"] = builder.nodes[nid]

    default_mailer = (ex.get("MAIL_MAILER") or ex.get("MAIL_DRIVER") or (None, None))[0]
    mail_php = root / "config" / "mail.php"
    if not default_mailer and mail_php.is_file():
        mt = mail_php.read_text(errors="replace")
        dm = re.search(r"""['\"]default['\"]\s*=>\s*env\(\s*['\"]MAIL_MAILER['\"]\s*,\s*['\"](\w+)['\"]""", mt)
        default_mailer = dm.group(1) if dm else None
        if not default_mailer:
            dl = re.search(r"""['\"]default['\"]\s*=>\s*['\"](\w+)['\"]""", mt)
            default_mailer = dl.group(1) if dl else None
    default_is_smtp = (default_mailer or "smtp").lower() == "smtp"

    for f in pending_bind:
        if f.get("via") in ("laravel-mail", "laravel-notification", "laravel-mailable"):
            if f.get("named_smtp"):
                pass
            elif f.get("via") == "laravel-notification" and not default_is_smtp:
                continue
            elif f.get("needs_default_smtp") and not default_is_smtp:
                continue
            elif f.get("heuristic"):
                pass
            elif not default_is_smtp and f.get("via") != "laravel-mail":
                continue
        hit = defaults.get(f["protocol"])
        if hit is None:
            continue
        src = _owner(builder, f["file"], f["line"])
        if not src:
            src = builder.add_node("script", f["file"], name=f["file"], file=f["file"], line=1,
                                   lang=_lang(f["file"]))
        if _skip_src(builder, src):
            continue
        extra = {"via": f["via"], "op": f["op"]}
        if f.get("heuristic"):
            extra["heuristic"] = True
        builder.add_edge(src, hit.id, "CONNECTS_TO", f["file"], f["line"], f["confidence"], **extra)
        st["connects"] = st.get("connects", 0) + 1
        st["mail"] = st.get("mail", 0) + 1
        if f.get("mailable"):
            cid = _class_id(builder, f["mailable"])
            if cid:
                builder.add_edge(cid, hit.id, "CONNECTS_TO", f["file"], f["line"], f["confidence"],
                                 op="send", via="laravel-mailable")
        _merge_tls(hit, f)

    enc = (ex.get("MAIL_ENCRYPTION") or (None, None))[0]
    if defaults.get("smtp") is not None and enc:
        ev = str(enc).lower()
        n = defaults["smtp"]
        if ev in ("ssl", "smtps"):
            n.attrs["tls_mode"] = "implicit"
            n.attrs["scheme"] = "smtps"
            n.attrs["tls"] = True
        elif ev in ("tls", "starttls"):
            if n.attrs.get("tls_mode") in (None, "unknown"):
                n.attrs["tls_mode"] = "starttls"
            n.attrs.setdefault("tls", True)
        elif ev in ("", "null", "none", "false"):
            n.attrs["tls_mode"] = "none"
            n.attrs["tls"] = False
            n.attrs["plaintext"] = True

    # tls_mode from port on mail nodes that still lack it
    for n in builder.nodes.values():
        if n.kind != "external":
            continue
        proto = (n.attrs or {}).get("protocol")
        if proto not in MAIL_FAMILY:
            continue
        port = n.attrs.get("port")
        if n.attrs.get("tls_mode") in (None, "unknown") and port:
            if port == IMPLICIT_PORT.get(proto):
                n.attrs["tls_mode"] = "implicit"
                n.attrs["scheme"] = TLS_SCHEME[proto]
                n.attrs.setdefault("tls", True)
            elif proto == "smtp" and port == 587:
                n.attrs.setdefault("tls_mode", "starttls")
                n.attrs.setdefault("tls", True)
            elif port == PLAIN_PORT.get(proto):
                n.attrs.setdefault("tls_mode", "none")
                n.attrs.setdefault("tls", False)
                n.attrs["plaintext"] = True
        n.attrs.setdefault("scheme", proto)
