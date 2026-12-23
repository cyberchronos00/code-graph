"""Directory and authentication services as external systems (#45).

LDAP / LDAPS, Kerberos, RADIUS, OIDC and SAML become
`external:ldap|ldaps|kerberos|radius|oidc|saml:<target>`. Kerberos targets a
realm (`external:kerberos:<realm or unknown>`). CONNECTS_TO carries `op`
(`bind`, `search`, `modify`, `authenticate`, `token`). CONFIGURED_BY and
CREDENTIAL_FROM record address and secret *locations* only.

Security metadata for #47 (never secret values): `ldap://` without StartTLS,
certificate checks disabled, anonymous binds, literal bind passwords and
RADIUS secrets, LDAP filters built from request input without escaping,
JNDI lookups with input, OIDC clients with `none` / disabled state or nonce.

Inbound LDAP *servers* (for example a Rust `lldap` listener) are not clients
and are left unclassified here.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from urllib.parse import urlsplit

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
    ".java", ".swift", ".dart", ".c", ".h",
}
CONFIG_NAMES = {
    ".env.example", ".env.sample", ".env.dist",
    "services.php", "ldap.php", "auth.php", "settings.py",
    "application.properties", "application.yml", "application.yaml",
    "krb5.conf",
}
CONFIG_EXTS = {".properties", ".yml", ".yaml", ".env", ".conf"}
_TEST_PATH = re.compile(
    r"(^|/)(tests?|__tests__|spec)(/|$)|\.(test|spec)\.[cm]?[jt]sx?$|Test\.php$|(^|/)test_.*\.py$"
    r"|_test\.(?:rs|dart|kt)$|Tests?\.swift$"
)
MARK = re.compile(
    r"ldap3|python-ldap|\bimport ldap\b|ldap\.initialize|django_auth_ldap|AUTH_LDAP_|"
    r"ldapts|ldapjs|passport-ldapauth|createClient\s*\(|"
    r"ldap_connect|ldap_bind|ldap_search|ldap_start_tls|LdapRecord|Symfony\\Component\\Ldap|"
    r"gssapi|requests_gssapi|requests_kerberos|HTTPKerberosAuth|HTTPSPNEGOAuth|python-kadmin|"
    r"libgssapi|cross.krb5|krb5|Krb5LoginModule|SPNEGO|"
    r"pyrad|dapphp|Radius\\Radius|radius\.|RadiusClient|TinyRadius|radcli|"
    r"openid-client|openidconnect|Issuer\.discover|next-auth|NextAuth|Auth\.js|"
    r"passport-|Socialite|oauth2-client|authlib|social_django|social_core|SOCIAL_AUTH_|"
    r"python3-saml|onelogin|OneLogin|php-saml|saml2|"
    r"UnboundID|LDAPConnection|Spring LDAP|spring\.ldap|InitialDirContext|PROVIDER_URL|"
    r"spring\.security\.oauth2\.client|AppAuth|ASWebAuthenticationSession|"
    r"flutter_appauth|dartdap|ldap_initialize|ldap://|ldaps://|"
    r"OIDC_|OAUTH_|SAML_|RADIUS_|LDAP_|KERBEROS_|KRB5_",
    re.I,
)
INBOUND_LDAP = re.compile(
    r"\blldap\b|LdapServer\b|ldap3::server|slapd\b|directory.?server|"
    r"listen.*389|LDAPServer\s*\(",
    re.I,
)
CLIENT_LDAP = re.compile(
    r"ldap_bind|ldap_search|\.bind\s*\(|simple_bind|LdapConn|createClient|"
    r"ldap3\.Server|ldap\.initialize|Connection\s*\(|AUTH_LDAP_|PROVIDER_URL|"
    r"UnboundID|LDAPConnection",
    re.I,
)
DIR_FAMILY = {"ldap", "ldaps"}
AUTH_FAMILY = {"kerberos", "radius", "oidc", "saml"}
ALL_PROTO = DIR_FAMILY | AUTH_FAMILY
DEFAULT_PORT = {
    "ldap": 389, "ldaps": 636, "kerberos": 88, "radius": 1812, "oidc": 443, "saml": 443,
}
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
LDAP_URL = re.compile(r"""((?:ldaps?)://[^\s'\"<>]+)""", re.I)
HTTP_URL = re.compile(r"""(https?://[^\s'\"<>]+)""", re.I)
HOST_KV = re.compile(
    r"""(?:hostname|host|server_name|server|url|uri|issuer|ldap_uri|PROVIDER_URL)"""
    r"""\s*[=:>]\s*['\"]?([^'\"\s,;]+)""",
    re.I,
)
PORT_KV = re.compile(r"""(?:port|authPort|acctPort)['\"]?\s*[=:>]+\s*['\"]?(\d{2,5})""", re.I)
LIT_HOST = re.compile(
    r"""['\"]((?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,}|(?:\d{1,3}\.){3}\d{1,3})['\"]"""
)
LIT_PW = re.compile(
    r"""(?:password|passwd|pass|pwd|secret|bind_password|BIND_PASSWORD|clientSecret|client_secret|"""
    r"""shared.?secret|AUTH_LDAP_BIND_PASSWORD)\s*[=:>]\s*(?:b)?['\"][^'\"]+['\"]"""
    r"""|ldap_bind\s*\([^)]*,\s*['\"][^'\"]+['\"]\s*,\s*['\"][^'\"]+['\"]"""
    r"""|\.bind\s*\(\s*['\"][^'\"]+['\"]\s*,\s*['\"][^'\"]+['\"]"""
    r"""|setSecret\s*\(\s*['\"][^'\"]+['\"]"""
    r"""|Radius(?:Client)?\s*\([^)]*['\"][^'\"]+['\"]""",
    re.I,
)
ENV_PW = re.compile(
    r"""(?:password|passwd|pass|pwd|secret|bind_password|clientSecret|client_secret|shared.?secret)"""
    r"""\s*[=:>]\s*(?:os\.environ(?:\.get)?\s*[\[\(]\s*|os\.getenv\s*\(\s*|"""
    r"""process\.env\.|getenv\s*\(\s*|env\s*\(\s*)['\"]?([A-Z][A-Z0-9_]*)""",
    re.I,
)
STARTTLS = re.compile(
    r"ldap_start_tls|\.start_tls\s*\(|\bstart_tls\s*\(|\.startTLS\s*\(|\bstartTLS\s*\(|"
    r"AUTH_LDAP_START_TLS\s*=\s*True",
)
CERT_OFF = re.compile(
    r"LDAP_OPT_X_TLS_REQUIRE_CERT|OPT_X_TLS_NEVER|OPT_X_TLS_REQUIRE_CERT|"
    r"tls_require_cert\s*[=:]\s*(?:NEVER|never|0)|"
    r"rejectUnauthorized\s*[:=]\s*false|verify\s*=\s*False|"
    r"set_option\s*\([^)]*NEVER",
    re.I,
)
ANON_BIND = re.compile(
    r"ldap_bind\s*\(\s*\$?\w+\s*\)|"
    r"ldap_bind\s*\([^,]+,\s*(?:null|None|''|\"\")|"
    r"anonymous\s*[=:]\s*true|"
    r"AUTHENTICATION\s*=\s*['\"]none['\"]|"
    r"simple_bind(?:_s)?\s*\(\s*['\"]['\"]|"
    r"Connection\s*\([^)]*\)\s*$",
    re.I,
)
ESCAPE_OK = re.compile(
    r"ldap_escape|escape_filter_chars|escapeFilter|ldap\.filter\.escape|"
    r"Filter\.encode|encode_filter",
    re.I,
)
INPUT_RX = re.compile(
    r"request\.(?:args|form|GET|POST|values|json|query_params|query)|"
    r"req\.(?:query|body|params)|"
    r"\$_(?:GET|POST|REQUEST)|"
    r"\$request->(?:input|query|get|post)|"
    r"@RequestParam|@QueryParam|@PathVariable|"
    r"request\.queryParameters",
    re.I,
)
FILTER_RX = re.compile(
    r"ldap_search|search_s|\.search\s*\(|search_ext|ldapjs.*search|"
    r"filter\s*[=:]|\(uid=|\(cn=|\(mail=",
    re.I,
)
JNDI_RX = re.compile(
    r"InitialDirContext|\.lookup\s*\(|\.search\s*\(|PROVIDER_URL|Context\.PROVIDER_URL",
    re.I,
)
OIDC_STATE_OFF = re.compile(
    r"""(?:checks|check)\s*[:=]\s*\[\s*['\"]none['\"]"""
    r"""|checks\s*[:=]\s*['\"]none['\"]"""
    r"""|state\s*[:=]\s*(?:false|False|0)"""
    r"""|skipStateCheck|disableState|stateCheck\s*[:=]\s*false"""
    r"""|nonce\s*[:=]\s*(?:false|False|0)|disableNonce|skipNonce""",
    re.I,
)
REALM_RX = re.compile(
    r"""(?:realm|default_realm|krb5_realm|KERBEROS_REALM)\s*[=:]\s*['\"]([A-Za-z0-9._-]+)['\"]""",
    re.I,
)
KEYTAB_RX = re.compile(
    r"""(?:keytab|KRB5_KTNAME|with_keytab)\s*[=:(]\s*['\"]([^'\"]+)['\"]""",
    re.I,
)
_NOT_TLD = {
    "tar", "gz", "py", "js", "ts", "php", "rs", "json", "yml", "yaml", "txt", "md",
    "xml", "html", "css", "png", "jpg", "pem", "host", "conf",
}


def _test_path(rel: str) -> bool:
    return bool(_TEST_PATH.search(rel.replace("\\", "/")))


def _line_at(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def _lang(rel: str) -> str:
    ext = os.path.splitext(rel)[1].lower()
    return {
        ".py": "python", ".php": "php", ".rs": "rust", ".kt": "kotlin", ".kts": "kotlin",
        ".java": "java", ".swift": "swift", ".dart": "dart", ".c": "c", ".h": "c",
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
    end = nxt[0] if nxt else min(len(text), pos + 900)
    return text[start:end]


def _looks_host(h: str) -> bool:
    h = (h or "").strip().strip("[]").lower()
    if not h or h in LOOPBACK or h.startswith("127.") or "{" in h or "$" in h:
        return False
    if h in ("localhost", "example", "host", "hostname", "server", "ldap", "idp"):
        return False
    if not re.fullmatch(r"[a-z0-9._:-]+", h):
        return False
    if re.fullmatch(r"(?:\d{1,3}\.){3}\d{1,3}", h):
        return True
    last = h.rsplit(".", 1)[-1]
    if last in _NOT_TLD or last.isdigit():
        return False
    return "." in h


def _looks_realm(r: str) -> bool:
    r = (r or "").strip()
    if not r or r.lower() in ("unknown", "realm"):
        return False
    return bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,253}", r))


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
            if any(tok in k for tok in ("PASS", "PASSWORD", "SECRET", "PWD", "BIND", "KEYTAB")):
                if not k.endswith(("_HOST", "_URL", "_URI", "_SERVER", "_PORT")):
                    return k
    return None


def _literal_password(chunk: str) -> bool:
    if not LIT_PW.search(chunk):
        return False
    if ENV_PW.search(chunk):
        return False
    return True


def _http_target(url: str) -> tuple[str | None, int | None]:
    try:
        p = urlsplit(url.strip())
        host = (p.hostname or "").lower()
        port = p.port or (443 if p.scheme == "https" else 80 if p.scheme == "http" else None)
    except ValueError:
        return None, None
    if not host or not _looks_host(host):
        return None, None
    return host, port


def _ldap_from_url(raw: str) -> tuple[str, str, int | None, bool | None] | None:
    d = parse_dsn(raw)
    scheme = raw.split("://", 1)[0].lower()
    if d and d.get("host") and _looks_host(d["host"]):
        proto = "ldaps" if scheme == "ldaps" or d.get("tls") is True and (d.get("port") == 636) else "ldap"
        if scheme == "ldaps":
            proto = "ldaps"
        port = d.get("port") or DEFAULT_PORT[proto]
        tls = True if proto == "ldaps" else False
        return proto, target_of(d["host"], port), port, tls
    m = re.match(r"(ldaps?)://(?:[^@/]+@)?([^/:]+)(?::(\d+))?", raw, re.I)
    if m and _looks_host(m.group(2)):
        proto = "ldaps" if m.group(1).lower() == "ldaps" else "ldap"
        port = int(m.group(3)) if m.group(3) else DEFAULT_PORT[proto]
        return proto, target_of(m.group(2).lower(), port), port, proto == "ldaps"
    return None


def _host_port(chunk: str, proto: str) -> tuple[str | None, int | None, str, str | None, str]:
    """Return target, port, address_source, env_key, protocol (ldap vs ldaps)."""
    if proto in ("ldap", "ldaps"):
        um = LDAP_URL.search(chunk)
        if um:
            got = _ldap_from_url(um.group(1))
            if got:
                p, target, port, _tls = got
                return target, port, "literal", None, p
    if proto in ("oidc", "saml"):
        ranked = []
        for hm in HTTP_URL.finditer(chunk):
            raw = hm.group(1)
            host, port = _http_target(raw)
            if not host:
                continue
            low = raw.lower()
            score = 0
            if any(tok in low for tok in ("idp.", "/authorize", "issuer", "sso", "metadata", "openid", "/realms/")):
                score += 3
            if proto == "saml" and "saml" in low:
                score += 4
            if proto == "oidc" and any(tok in low for tok in ("oidc", "openid", "/authorize", "issuer")):
                score += 2
            if any(tok in low for tok in ("/callback", "redirect", "app.example")):
                score -= 2
            ranked.append((score, host, port or DEFAULT_PORT[proto]))
        if ranked:
            ranked.sort(key=lambda x: -x[0])
            _sc, host, port = ranked[0]
            return target_of(host, port), port, "literal", None, proto
    if proto == "kerberos":
        rm = REALM_RX.search(chunk)
        if rm and _looks_realm(rm.group(1)):
            return rm.group(1), None, "literal", None, proto
        return "unknown", None, "unknown", None, proto
    hm = HOST_KV.search(chunk)
    if hm:
        host = hm.group(1).strip().strip("'\"")
        if "://" in host:
            if host.lower().startswith("ldap"):
                got = _ldap_from_url(host)
                if got:
                    p, target, port, _tls = got
                    return target, port, "literal", None, p
            h, port = _http_target(host)
            if h and proto in ("oidc", "saml"):
                return target_of(h, port or DEFAULT_PORT[proto]), port, "literal", None, proto
        if host.lower() in LOOPBACK or host.startswith("127."):
            return None, None, "literal", None, proto
        if _looks_host(host):
            pm = PORT_KV.search(chunk)
            port = int(pm.group(1)) if pm else DEFAULT_PORT.get(proto)
            use = proto
            if proto == "ldap" and port == 636:
                use = "ldaps"
            return target_of(host.lower(), port), port, "literal", None, use
        ek = _env_key(hm.group(0) + " " + chunk)
        if ek:
            return f"env:{ek}", DEFAULT_PORT.get(proto), "env", ek, proto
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
            use = proto
            if proto == "ldap" and port == 636:
                use = "ldaps"
            return target_of(lm.group(1).lower(), port), port, "literal", None, use
    ek = _env_key(chunk)
    if ek and any(tok in ek for tok in (
        "LDAP", "LDAPS", "RADIUS", "OIDC", "OAUTH", "SAML", "ISSUER", "IDP", "KERBEROS", "KRB5",
    )):
        if ek.endswith(("_PASSWORD", "_PASS", "_SECRET", "_PWD", "_USER", "_USERNAME", "_DN")):
            ek = None
        else:
            return f"env:{ek}", DEFAULT_PORT.get(proto), "env", ek, proto
    return None, None, "unknown", None, proto


def _tls_mode(chunk: str, proto: str, port: int | None) -> tuple[str, bool | None]:
    if proto == "ldaps" or (proto == "ldap" and port == 636):
        return "implicit", True
    if proto in ("oidc", "saml"):
        return "implicit", True
    if proto == "radius":
        if re.search(r"radsec|RadiusTLS|tls\s*[:=]\s*true", chunk, re.I):
            return "implicit", True
        return "none", False
    if proto == "kerberos":
        return "unknown", None
    if STARTTLS.search(chunk):
        return "starttls", True
    if proto == "ldap":
        return "none", False
    return "unknown", None


def _op(chunk: str, proto: str, default: str | None = None) -> str:
    if default:
        return default
    if proto in ("ldap", "ldaps"):
        if re.search(r"ldap_modify|ldap_add|ldap_delete|\.modify\s*\(|modify_s", chunk, re.I):
            return "modify"
        if FILTER_RX.search(chunk):
            return "search"
        if re.search(r"ldap_bind|\.bind\s*\(|simple_bind|bind_s", chunk, re.I):
            return "bind"
        return "bind"
    if proto in ("oidc", "saml"):
        if re.search(r"token|callback|authorization_code|grant", chunk, re.I):
            return "token"
        return "authenticate"
    if proto == "radius":
        return "authenticate"
    if proto == "kerberos":
        return "authenticate"
    return "authenticate"


def _security(chunk: str, proto: str, file_text: str) -> dict:
    extra: dict = {}
    if CERT_OFF.search(chunk):
        extra["tls_verify"] = False
    if proto in ("ldap", "ldaps") and ANON_BIND.search(chunk):
        extra["anonymous_bind"] = True
    elif proto in ("ldap", "ldaps") and re.search(r"\.bind\s*\(\s*\)", chunk) and not re.search(
            r"password|passwd|user\s*=|bind_dn|BIND_DN|simple_bind", chunk, re.I):
        extra["anonymous_bind"] = True
    if proto in ("ldap", "ldaps") and FILTER_RX.search(chunk) and INPUT_RX.search(chunk):
        if not ESCAPE_OK.search(chunk):
            extra["unescaped_filter"] = True
            extra["filter_from_input"] = True
    if JNDI_RX.search(chunk) and INPUT_RX.search(chunk):
        extra["jndi_from_input"] = True
    if proto == "oidc" and OIDC_STATE_OFF.search(chunk):
        extra["oidc_checks_disabled"] = True
        if re.search(r"state\s*[:=]\s*(?:false|False)|skipState|disableState|checks.*none", chunk, re.I):
            extra["oidc_state"] = False
        if re.search(r"nonce\s*[:=]\s*(?:false|False)|skipNonce|disableNonce|checks.*none", chunk, re.I):
            extra["oidc_nonce"] = False
        if extra.get("oidc_state") is None and extra.get("oidc_nonce") is None:
            extra["oidc_state"] = False
            extra["oidc_nonce"] = False
    km = KEYTAB_RX.search(chunk)
    if km:
        extra["keytab"] = km.group(1)
    return extra


def _fact(rel, line, proto, target, op, via, chunk, conf="exact", extra=None, file_text=""):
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
    sec = _security(chunk, proto, file_text or chunk)
    f = {
        "file": rel, "line": line, "protocol": proto, "target": target, "op": op, "via": via,
        "creds": creds, "literal_credential": lit, "tls": tls, "tls_mode": mode,
        "tls_verify": sec.get("tls_verify"),
        "plaintext": mode == "none" or tls is False,
        "confidence": conf, "address_source": "literal" if not str(target).startswith("env:") else "env",
        "heuristic": conf == "heuristic", "resource": None,
        "scheme": "ldaps" if proto == "ldaps" or mode == "implicit" and proto == "ldap" else proto,
        "env_key": None, "bind_default": False,
        "anonymous_bind": sec.get("anonymous_bind"),
        "unescaped_filter": sec.get("unescaped_filter"),
        "filter_from_input": sec.get("filter_from_input"),
        "jndi_from_input": sec.get("jndi_from_input"),
        "oidc_checks_disabled": sec.get("oidc_checks_disabled"),
        "oidc_state": sec.get("oidc_state"),
        "oidc_nonce": sec.get("oidc_nonce"),
        "keytab": sec.get("keytab"),
    }
    if extra:
        f.update({k: v for k, v in extra.items() if v is not None or k in extra})
    return f


def _add(facts, rel, text, pos, proto, via, chunk=None, conf="exact", extra=None, default_op=None):
    chunk = chunk if chunk is not None else _fn_chunk(text, pos)
    target, _port, src, ek, proto2 = _host_port(chunk, proto)
    if not target:
        # keep op-only facts so login / bind sites attach to the configured directory
        if default_op or _op(chunk, proto) in ("bind", "search", "modify", "authenticate", "token"):
            f = _fact(rel, _line_at(text, pos), proto, f"config:{via}", default_op or _op(chunk, proto),
                      via, chunk, conf="heuristic", extra={"bind_default": True, **(extra or {})},
                      file_text=text)
            if f:
                f["target"] = None
                f["bind_default"] = True
                facts.append(f)
        return
    op = default_op or _op(chunk, proto2)
    extra = dict(extra or {})
    extra.setdefault("address_source", src)
    extra.setdefault("env_key", ek)
    f = _fact(rel, _line_at(text, pos), proto2, target, op, via, chunk, conf=conf, extra=extra, file_text=text)
    if f:
        facts.append(f)


def _inbound_only(rel: str, text: str) -> bool:
    if INBOUND_LDAP.search(text) and not CLIENT_LDAP.search(text):
        return True
    name = os.path.basename(rel).lower()
    if name in ("lldap.rs",) or "/lldap/" in rel.replace("\\", "/"):
        if not CLIENT_LDAP.search(text):
            return True
    return False


# ---------------------------------------------------------------- per-language scans
def _scan_python(rel: str, text: str) -> list:
    facts: list = []
    if re.search(r"\bldap3\b", text):
        for m in re.finditer(r"\b(?:ldap3\.)?Server\s*\(", text):
            extra = {}
            chunk = _fn_chunk(text, m.start())
            if re.search(r"use_ssl\s*=\s*True|port\s*=\s*636", chunk):
                extra["tls_mode"] = "implicit"
            _add(facts, rel, text, m.start(), "ldap", "ldap3", extra=extra, default_op="bind")
        for m in re.finditer(r"\b(?:ldap3\.)?Connection\s*\(", text):
            chunk = _fn_chunk(text, m.start())
            op = "bind" if re.search(r"auto_bind|user\s*=", chunk) else "bind"
            if FILTER_RX.search(chunk):
                op = "search"
            _add(facts, rel, text, m.start(), "ldap", "ldap3", default_op=op)
        if STARTTLS.search(text):
            for m in STARTTLS.finditer(text):
                _add(facts, rel, text, m.start(), "ldap", "ldap3", extra={"tls_mode": "starttls"}, default_op="bind")
    if re.search(r"\bldap\.initialize\b", text) or (
            re.search(r"\bimport ldap\b", text) and not re.search(r"\bldap3\b", text)):
        for m in re.finditer(r"\bldap\.initialize\s*\(", text):
            _add(facts, rel, text, m.start(), "ldap", "python-ldap", default_op="bind")
        for m in re.finditer(r"\.(simple_bind(?:_s)?|bind_s|search(?:_s|_ext)?|modify)\s*\(", text):
            op = "modify" if "modify" in m.group(1) else "search" if "search" in m.group(1) else "bind"
            _add(facts, rel, text, m.start(), "ldap", "python-ldap", default_op=op)
        if STARTTLS.search(text):
            for m in STARTTLS.finditer(text):
                _add(facts, rel, text, m.start(), "ldap", "python-ldap", extra={"tls_mode": "starttls"})
    if re.search(r"AUTH_LDAP_|django_auth_ldap", text):
        um = re.search(r"""AUTH_LDAP_SERVER_URI\s*=\s*(.+)""", text)
        pos = um.start() if um else 0
        extra = {}
        if re.search(r"AUTH_LDAP_START_TLS\s*=\s*True", text):
            extra["tls_mode"] = "starttls"
        pw = re.search(r"""AUTH_LDAP_BIND_PASSWORD\s*=\s*(.+)""", text)
        if pw and re.search(r"""['\"][^'\"]+['\"]""", pw.group(1)) and "environ" not in pw.group(1) and "getenv" not in pw.group(1):
            extra["literal_credential"] = True
        _add(facts, rel, text, pos, "ldap", "django-auth-ldap", chunk=text, extra=extra, default_op="bind")
        if pw:
            ck = _env_key(pw.group(1)) or _cred_env(pw.group(0))
            if ck and facts:
                facts[-1]["creds"] = list({*(facts[-1].get("creds") or []), ck})
    if re.search(r"\bpyrad\b|pyrad\.client", text):
        for m in re.finditer(r"\b(?:pyrad\.client\.)?Client\s*\(", text):
            _add(facts, rel, text, m.start(), "radius", "pyrad", default_op="authenticate")
    if re.search(r"gssapi|requests_gssapi|requests_kerberos|HTTPKerberosAuth|HTTPSPNEGOAuth|kadmin", text):
        rm = REALM_RX.search(text)
        extra = {}
        if rm:
            extra["realm"] = rm.group(1)
        for m in re.finditer(
            r"HTTPKerberosAuth\s*\(|HTTPSPNEGOAuth\s*\(|requests_gssapi|requests_kerberos|"
            r"gssapi\.(?:SecurityContext|Name)|kerberos",
            text, re.I,
        ):
            _add(facts, rel, text, m.start(), "kerberos", "gssapi", extra=extra, default_op="authenticate")
            break
        if not any(f["protocol"] == "kerberos" for f in facts):
            _add(facts, rel, text, 0, "kerberos", "gssapi", chunk=text, extra=extra, default_op="authenticate")
    if re.search(r"\bauthlib\b|OAuth2Session|openid", text, re.I) and re.search(r"issuer|OIDC|openid|authorize", text, re.I):
        seen_oidc = set()
        for m in re.finditer(r"OAuth2Session\s*\(|create_authorization_url\s*\(|issuer|OIDC_|server_metadata_url|authorize_url", text, re.I):
            chunk = _fn_chunk(text, m.start())
            key = chunk[:80]
            if key in seen_oidc:
                continue
            seen_oidc.add(key)
            extra = {}
            if OIDC_STATE_OFF.search(chunk):
                extra["oidc_checks_disabled"] = True
            _add(facts, rel, text, m.start(), "oidc", "authlib", chunk=chunk, extra=extra, default_op="authenticate")
    if re.search(r"SOCIAL_AUTH_|social_django|social_core", text):
        for m in re.finditer(r"SOCIAL_AUTH_[A-Z0-9_]+", text):
            key = m.group(0)
            if any(tok in key for tok in ("SECRET", "KEY")) and "PUBLIC" not in key:
                continue
            proto = "saml" if "SAML" in key else "oidc"
            _add(facts, rel, text, m.start(), proto, "social-auth", chunk=text, default_op="authenticate")
            break
    if re.search(r"onelogin|saml2|python3-saml|OneLogin_Saml2", text):
        sm = re.search(r"singleSignOnService|OneLogin_Saml2_Auth\s*\(", text)
        pos = sm.start() if sm else 0
        _add(facts, rel, text, pos, "saml", "python3-saml",
             chunk=_fn_chunk(text, pos), default_op="authenticate")
    return facts


def _scan_js(rel: str, text: str) -> list:
    facts: list = []
    if re.search(r"\bldapts\b|\bldapjs\b|passport-ldapauth|createClient\s*\(", text):
        via = "ldapts" if "ldapts" in text else "ldapjs" if "ldapjs" in text else "passport-ldapauth"
        for m in re.finditer(r"\b(?:new\s+Client|createClient|LdapAuth)\s*\(", text):
            extra = {}
            chunk = _call_or_fn(text, m.start())
            if re.search(r"ldaps://|port\s*:\s*636", chunk):
                extra["tls_mode"] = "implicit"
            _add(facts, rel, text, m.start(), "ldap", via, chunk=chunk, extra=extra, default_op="bind")
        for m in re.finditer(r"\.(bind|search|modify|startTLS|starttls)\s*\(", text):
            op = "search" if m.group(1) == "search" else "modify" if m.group(1) == "modify" else "bind"
            extra = {"tls_mode": "starttls"} if "tls" in m.group(1).lower() else {}
            _add(facts, rel, text, m.start(), "ldap", via, extra=extra, default_op=op)
    if re.search(r"openid-client|Issuer\.discover|passport-|next-auth|NextAuth|Auth\.js|openid", text, re.I):
        via = "openid-client" if "openid-client" in text or "Issuer.discover" in text else (
            "next-auth" if re.search(r"next-auth|NextAuth", text) else "passport")
        for m in re.finditer(r"Issuer\.discover\s*\(|issuer\s*:|wellKnown|OIDC_ISSUER", text):
            _add(facts, rel, text, m.start(), "oidc", via, default_op="authenticate")
        if OIDC_STATE_OFF.search(text):
            for m in OIDC_STATE_OFF.finditer(text):
                _add(facts, rel, text, m.start(), "oidc", via, default_op="token",
                     extra={"oidc_checks_disabled": True})
                break
        if not any(f["protocol"] == "oidc" for f in facts) and re.search(r"clientId|clientSecret|providers", text):
            _add(facts, rel, text, 0, "oidc", via, chunk=text, default_op="authenticate")
    if re.search(r"\bradius\b|node-radius", text) and re.search(r"radius", text, re.I):
        for m in re.finditer(r"radius\.(?:add_server|authenticate|encode)|createClient\s*\(|new\s+Radius", text):
            _add(facts, rel, text, m.start(), "radius", "radius", default_op="authenticate")
        if not any(f.get("target") for f in facts if f["protocol"] == "radius"):
            _add(facts, rel, text, 0, "radius", "radius", chunk=text, default_op="authenticate")
    if re.search(r"saml|passport-saml", text, re.I):
        _add(facts, rel, text, 0, "saml", "passport-saml", chunk=text, default_op="authenticate")
    return facts


def _call_or_fn(text: str, pos: int) -> str:
    i = text.find("(", pos)
    if i < 0 or i > pos + 80:
        return _fn_chunk(text, pos)
    depth, j, n = 0, i, len(text)
    while j < n and j < i + 800:
        c = text[j]
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if depth == 0:
                return text[pos: j + 1] + "\n" + _fn_chunk(text, pos)
        j += 1
    return _fn_chunk(text, pos)


def _scan_php(rel: str, text: str) -> list:
    facts: list = []
    if re.search(r"ldap_connect|ldap_bind|LdapRecord|Symfony\\Component\\Ldap|\\\\Ldap\\\\", text):
        via = "ext-ldap" if "ldap_connect" in text or "ldap_bind" in text else (
            "ldaprecord" if "LdapRecord" in text else "symfony-ldap")
        for m in re.finditer(r"\bldap_connect\s*\(|LdapRecord|new\s+Ldap\s*\(|new\s+Connection\s*\(", text):
            extra = {}
            chunk = _fn_chunk(text, m.start())
            if "ldaps://" in chunk or "636" in chunk:
                extra["tls_mode"] = "implicit"
            _add(facts, rel, text, m.start(), "ldap", via, extra=extra, default_op="bind")
        for m in re.finditer(r"\bldap_(bind|search|list|read|modify|add|delete|start_tls)\s*\(", text):
            name = m.group(1)
            op = "search" if name in ("search", "list", "read") else "modify" if name in ("modify", "add", "delete") else "bind"
            extra = {"tls_mode": "starttls"} if name == "start_tls" else {}
            _add(facts, rel, text, m.start(), "ldap", via, extra=extra, default_op=op)
    if re.search(r"Socialite|oauth2-client|League\\OAuth2", text):
        via = "socialite" if "Socialite" in text else "league-oauth2"
        hits = list(re.finditer(r"Socialite::|oauth2-client|League\\OAuth2|client_id|issuer", text))
        if not hits:
            _add(facts, rel, text, 0, "oidc", via, chunk=text, default_op="authenticate")
        for m in hits:
            _add(facts, rel, text, m.start(), "oidc", via, default_op="authenticate")
    if re.search(r"onelogin|OneLogin|php-saml|Saml2", text):
        _add(facts, rel, text, 0, "saml", "php-saml", chunk=text, default_op="authenticate")
    if re.search(r"dapphp|Radius\\Radius|new\s+Radius", text):
        for m in re.finditer(r"new\s+Radius|Radius\\Radius|setServer\s*\(", text):
            _add(facts, rel, text, m.start(), "radius", "dapphp-radius", default_op="authenticate")
        if not any(f["protocol"] == "radius" for f in facts):
            _add(facts, rel, text, 0, "radius", "dapphp-radius", chunk=text, default_op="authenticate")
    # Laravel Socialite config/services.php
    if os.path.basename(rel) == "services.php" or "config/services.php" in rel.replace("\\", "/"):
        for m in re.finditer(
            r"""['\"](\w+)['\"]\s*=>\s*\[(.*?)\]""",
            text, re.S,
        ):
            body = m.group(2)
            if not re.search(r"client_id|client_secret|redirect", body):
                continue
            proto = "oidc"
            extra = {}
            ck = _cred_env(body) or (re.search(r"""env\(\s*['\"]([A-Z0-9_]*SECRET[A-Z0-9_]*)['\"]""", body) or [None, None])[1]
            if ck:
                extra["creds"] = [ck]
            if re.search(r"""['\"]client_secret['\"]\s*=>\s*['\"][^'\"]+['\"]""", body) and "env(" not in body:
                extra["literal_credential"] = True
            _add(facts, rel, text, m.start(), proto, "socialite", chunk=body, extra=extra, default_op="authenticate")
    return facts


def _scan_java(rel: str, text: str) -> list:
    facts: list = []
    if re.search(r"UnboundID|LDAPConnection|com\.unboundid", text):
        for m in re.finditer(r"\b(?:new\s+)?LDAPConnection\s*\(", text):
            extra = {}
            chunk = _fn_chunk(text, m.start())
            if re.search(r"636|ldaps://|SSLUtil|useSSL", chunk):
                extra["tls_mode"] = "implicit"
            _add(facts, rel, text, m.start(), "ldap", "unboundid", extra=extra, default_op="bind")
        for m in re.finditer(r"\.(bind|search|modify)\s*\(", text):
            _add(facts, rel, text, m.start(), "ldap", "unboundid", default_op=m.group(1))
    if re.search(r"InitialDirContext|PROVIDER_URL|javax\.naming|jakarta\.naming", text):
        for m in re.finditer(r"PROVIDER_URL|InitialDirContext|\.lookup\s*\(|DirContext", text):
            extra = {}
            chunk = _fn_chunk(text, m.start()) + "\n" + text
            if INPUT_RX.search(_fn_chunk(text, m.start())):
                extra["jndi_from_input"] = True
            _add(facts, rel, text, m.start(), "ldap", "jndi", chunk=_fn_chunk(text, m.start()), extra=extra,
                 default_op="search")
    if re.search(r"spring\.ldap|LdapTemplate|LdapContextSource", text):
        _add(facts, rel, text, 0, "ldap", "spring-ldap", chunk=text, default_op="bind")
    if re.search(r"Krb5LoginModule|JAAS|GSSContext|Subject\.doAs", text):
        extra = {}
        rm = REALM_RX.search(text)
        if rm:
            extra["realm"] = rm.group(1)
        _add(facts, rel, text, 0, "kerberos", "jaas-krb5", chunk=text, extra=extra, default_op="authenticate")
    if re.search(r"TinyRadius|RadiusClient|org\.tinyradius", text):
        for m in re.finditer(r"RadiusClient\s*\(|new\s+RadiusClient", text):
            _add(facts, rel, text, m.start(), "radius", "tinyradius", default_op="authenticate")
        if not any(f["protocol"] == "radius" for f in facts):
            _add(facts, rel, text, 0, "radius", "tinyradius", chunk=text, default_op="authenticate")
    if re.search(r"spring\.security\.oauth2\.client|ClientRegistration|issuer-uri|issuerUri", text):
        _add(facts, rel, text, 0, "oidc", "spring-oauth2", chunk=text, default_op="authenticate")
    return facts


def _scan_rust(rel: str, text: str) -> list:
    facts: list = []
    if _inbound_only(rel, text):
        return facts
    if re.search(r"\bldap3\b|LdapConn", text) and CLIENT_LDAP.search(text):
        for m in re.finditer(r"LdapConn(?:Async)?::(?:new|with_settings)|ldap3::LdapConn", text):
            _add(facts, rel, text, m.start(), "ldap", "ldap3-rs", default_op="bind")
        for m in re.finditer(r"\.(simple_bind|search|with_search)\s*\(", text):
            op = "search" if "search" in m.group(1) else "bind"
            _add(facts, rel, text, m.start(), "ldap", "ldap3-rs", default_op=op)
    if re.search(r"libgssapi|cross.krb5|krb5", text, re.I):
        _add(facts, rel, text, 0, "kerberos", "gssapi-rs", chunk=text, default_op="authenticate")
    if re.search(r"\bradius\b", text) and re.search(r"Radius|authenticate", text):
        _add(facts, rel, text, 0, "radius", "radius-rs", chunk=text, default_op="authenticate")
    if re.search(r"openidconnect|CoreClient|IssuerUrl", text):
        _add(facts, rel, text, 0, "oidc", "openidconnect", chunk=text, default_op="authenticate")
    return facts


def _scan_c_swift_dart(rel: str, text: str) -> list:
    facts: list = []
    if re.search(r"ldap_initialize|ldap_bind|ldap_start_tls|ldap_search", text):
        for m in re.finditer(r"ldap_initialize\s*\(|ldap_open\s*\(", text):
            _add(facts, rel, text, m.start(), "ldap", "libldap", default_op="bind")
        if STARTTLS.search(text):
            for m in STARTTLS.finditer(text):
                _add(facts, rel, text, m.start(), "ldap", "libldap", extra={"tls_mode": "starttls"})
    if re.search(r"krb5_|gss_init_sec_context|gss_acquire_cred", text):
        _add(facts, rel, text, 0, "kerberos", "mit-krb5", chunk=text, default_op="authenticate")
    if re.search(r"\brc_auth\b|radcli|radius_client", text):
        _add(facts, rel, text, 0, "radius", "radcli", chunk=text, default_op="authenticate")
    if re.search(r"AppAuth|OIDAuthorizationService|ASWebAuthenticationSession", text):
        _add(facts, rel, text, 0, "oidc", "appauth", chunk=text, default_op="authenticate")
    if re.search(r"flutter_appauth|FlutterAppAuth|authorizeAndExchangeCode", text):
        _add(facts, rel, text, 0, "oidc", "flutter-appauth", chunk=text, default_op="authenticate")
    if re.search(r"dartdap|LdapConnection", text):
        _add(facts, rel, text, 0, "ldap", "dartdap", chunk=text, default_op="bind")
    return facts


def _scan_config(rel: str, text: str) -> list:
    facts: list = []
    name = os.path.basename(rel)
    if name in ("application.properties", "application.yml", "application.yaml") or rel.endswith((".properties", ".yml", ".yaml")):
        um = re.search(r"spring\.ldap\.urls\s*[=:]\s*(\S+)", text)
        if um:
            _add(facts, rel, text, um.start(), "ldap", "spring-ldap", chunk=text, default_op="bind")
        if re.search(r"spring\.security\.oauth2\.client", text):
            im = re.search(r"issuer-uri\s*[=:]\s*(\S+)", text)
            _add(facts, rel, text, (im or um or re.search(r"spring\.security", text)).start(),
                 "oidc", "spring-oauth2", chunk=text, default_op="authenticate")
    if "AUTH_LDAP_SERVER_URI" in text:
        facts += _scan_python(rel, text)
    if name == "services.php":
        facts += _scan_php(rel, text)
    if name == "krb5.conf" or "default_realm" in text:
        rm = re.search(r"default_realm\s*=\s*(\S+)", text)
        extra = {"realm": rm.group(1)} if rm else {}
        target = rm.group(1) if rm else "unknown"
        f = _fact(rel, 1, "kerberos", target, "authenticate", "krb5.conf", text, extra=extra, file_text=text)
        if f:
            facts.append(f)
    # generic LDAP / RADIUS / OIDC keys
    for key, proto, op in (
        ("LDAP_URL", "ldap", "bind"), ("LDAP_URI", "ldap", "bind"), ("LDAP_HOST", "ldap", "bind"),
        ("LDAPS_URL", "ldaps", "bind"), ("RADIUS_HOST", "radius", "authenticate"),
        ("RADIUS_SERVER", "radius", "authenticate"), ("OIDC_ISSUER", "oidc", "authenticate"),
        ("OAUTH_ISSUER", "oidc", "authenticate"), ("SAML_IDP", "saml", "authenticate"),
        ("SAML_SSO_URL", "saml", "authenticate"),
    ):
        m = re.search(rf"""(?:^|\n)\s*{key}\s*[=:]\s*['\"]?([^\s'\"]+)""", text)
        if not m:
            continue
        raw = m.group(1)
        extra = {"env_key": key, "address_source": "config"}
        if "://" in raw and raw.lower().startswith("ldap"):
            got = _ldap_from_url(raw)
            if got:
                p, target, _port, _tls = got
                f = _fact(rel, _line_at(text, m.start()), p, target, op, "config", text, extra=extra, file_text=text)
                if f:
                    facts.append(f)
                continue
        if "://" in raw and proto in ("oidc", "saml"):
            host, port = _http_target(raw)
            if host:
                f = _fact(rel, _line_at(text, m.start()), proto, target_of(host, port or 443), op, "config",
                          text, extra=extra, file_text=text)
                if f:
                    facts.append(f)
                continue
        if _looks_host(raw.split(":")[0]):
            port = DEFAULT_PORT[proto]
            if ":" in raw and raw.rsplit(":", 1)[-1].isdigit():
                port = int(raw.rsplit(":", 1)[-1])
            use = "ldaps" if proto == "ldap" and (port == 636 or key.startswith("LDAPS")) else proto
            f = _fact(rel, _line_at(text, m.start()), use, target_of(raw.split(":")[0].lower(), port), op,
                      "config", text, extra=extra, file_text=text)
            if f:
                facts.append(f)
    return facts


def collect_file(rel: str, text: str) -> list:
    if _test_path(rel):
        return []
    if _inbound_only(rel, text):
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
    elif ext in (".dart", ".swift", ".c", ".h"):
        facts += _scan_c_swift_dart(rel, text)
    if name in CONFIG_NAMES or ext in CONFIG_EXTS or name.startswith(".env"):
        facts += _scan_config(rel, text)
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


def _pick(builder, proto: str, host: str | None = None):
    family = DIR_FAMILY if proto in DIR_FAMILY else {proto}
    hits = [n for n in builder.nodes.values()
            if n.kind == "external" and (n.attrs or {}).get("protocol") in family]
    if host:
        for n in hits:
            a = n.attrs or {}
            if (a.get("host") or "").lower() == host.lower() or host.lower() in n.id.lower():
                return n
        return None
    return hits[0] if len(hits) == 1 else None


def _merge(n, f):
    if f.get("tls_mode") and f["tls_mode"] != "unknown":
        prev = n.attrs.get("tls_mode")
        rank = {"none": 0, "unknown": 1, "starttls": 2, "implicit": 3}
        if prev is None or rank.get(f["tls_mode"], 0) >= rank.get(prev, 0):
            n.attrs["tls_mode"] = f["tls_mode"]
    if f.get("scheme"):
        if f["scheme"] == "ldaps" or not n.attrs.get("scheme"):
            n.attrs["scheme"] = f["scheme"]
    if f.get("tls_mode") in ("starttls", "implicit") or f.get("tls") is True:
        n.attrs["tls"] = True
        n.attrs.pop("plaintext", None)
    elif f.get("tls") is False:
        n.attrs["tls"] = False
    if f.get("plaintext") and n.attrs.get("tls") is not True:
        n.attrs["plaintext"] = True
    if f.get("tls_verify") is False:
        n.attrs["tls_verify"] = False
    for k in ("anonymous_bind", "unescaped_filter", "filter_from_input", "jndi_from_input",
              "oidc_checks_disabled", "keytab"):
        if f.get(k):
            n.attrs[k] = f[k]
    if f.get("oidc_state") is False:
        n.attrs["oidc_state"] = False
    if f.get("oidc_nonce") is False:
        n.attrs["oidc_nonce"] = False
    if f.get("literal_credential"):
        n.attrs["credential_literal"] = True
        if n.attrs.get("credential_source") != "env":
            n.attrs["credential_source"] = "literal"
            n.attrs["credential_at"] = f"{f['file']}:{f['line']}"
    if f.get("library") or f.get("via"):
        n.attrs.setdefault("library", f.get("via"))


def attach_directory(builder, root, node, cred, st) -> None:
    root = Path(root)
    try:
        facts = collect(root)
    except OSError:
        return
    ex = read_env_example(root)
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
                if raw.lower().startswith("ldap"):
                    got = _ldap_from_url(raw) if "://" in raw else None
                    if got:
                        p, target, _port, _tls = got
                        f["protocol"] = p
                        addr_src = "env-example"
                        conf = "resolved" if conf == "exact" else conf
                    elif _looks_host(raw.split(":")[0]):
                        host = raw.split(":")[0].lower()
                        port = DEFAULT_PORT.get(f["protocol"])
                        target = target_of(host, port)
                        addr_src = "env-example"
                        conf = "resolved" if conf == "exact" else conf
                elif f["protocol"] in ("oidc", "saml") and "://" in raw:
                    host, port = _http_target(raw)
                    if host:
                        target = target_of(host, port or 443)
                        addr_src = "env-example"
                        conf = "resolved" if conf == "exact" else conf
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
        }
        if host:
            attrs["host"] = host
        nid = node(f["protocol"], target, attrs, conf)
        n = builder.nodes[nid]
        _merge(n, f)
        # Existing ldap3 / python-ldap client facts keep protocol `ldap` even for ldaps://.
        if f["protocol"] in DIR_FAMILY:
            alt = "ldap" if f["protocol"] == "ldaps" else "ldaps"
            other = f"external:{alt}:{target}"
            if other in builder.nodes:
                _merge(builder.nodes[other], f)
        extra = {"via": f["via"], "op": f["op"]}
        if f.get("literal_credential"):
            extra["literal_credential"] = True
        if f.get("tls_verify") is False:
            extra["tls_verify"] = False
        if f.get("heuristic"):
            extra["heuristic"] = True
        for k in ("unescaped_filter", "filter_from_input", "jndi_from_input", "anonymous_bind",
                  "oidc_checks_disabled"):
            if f.get(k):
                extra[k] = True
        if not _skip_src(builder, src):
            builder.add_edge(src, nid, "CONNECTS_TO", f["file"], f["line"], conf, **extra)
            st["connects"] = st.get("connects", 0) + 1
            st["directory"] = st.get("directory", 0) + 1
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

    defaults = {p: _pick(builder, p) for p in ALL_PROTO}
    # AUTH_LDAP / LDAP_HOST from env example if still missing
    if defaults["ldap"] is None and defaults["ldaps"] is None:
        for key in ("AUTH_LDAP_SERVER_URI", "LDAP_URL", "LDAP_URI", "LDAP_HOST"):
            sample = ex.get(key)
            if sample and sample[0]:
                raw = str(sample[0])
                if raw.lower().startswith("ldap"):
                    got = _ldap_from_url(raw) if "://" in raw else None
                    if got:
                        p, tgt, _po, _tl = got
                        nid = node(p, tgt, {"address_source": "env-example", "library": "ldap-config"}, "resolved")
                        defaults[p] = builder.nodes[nid]
                        break
                elif _looks_host(raw.split(":")[0]):
                    nid = node("ldap", target_of(raw.split(":")[0].lower(), 389),
                               {"address_source": "env-example", "library": "ldap-config"}, "resolved")
                    defaults["ldap"] = builder.nodes[nid]
                    break

    for f in pending_bind:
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
        for k in ("unescaped_filter", "filter_from_input", "jndi_from_input", "anonymous_bind",
                  "oidc_checks_disabled"):
            if f.get(k):
                extra[k] = True
        builder.add_edge(src, hit.id, "CONNECTS_TO", f["file"], f["line"], f["confidence"], **extra)
        st["connects"] = st.get("connects", 0) + 1
        st["directory"] = st.get("directory", 0) + 1
        _merge(hit, f)

    # login routes reach the directory / IdP their handler already CONNECTS_TO
    dir_ids = {n.id for n in builder.nodes.values()
               if n.kind == "external" and (n.attrs or {}).get("protocol") in ALL_PROTO}
    handler_dirs: dict[str, set] = {}
    for e in list(builder.edges.values()):
        if e.kind == "CONNECTS_TO" and e.dst in dir_ids:
            handler_dirs.setdefault(e.src, set()).add(e.dst)
    login_rx = re.compile(r"login|signin|sign-in|sso|oidc|saml|callback|acs|/auth", re.I)
    for n in builder.nodes.values():
        label = " ".join(str(x) for x in (n.name, n.id, (n.attrs or {}).get("path"),
                                          (n.attrs or {}).get("uri")) if x)
        is_route = n.kind == "route" or n.entry_kind == "http_route"
        is_login_fn = n.kind in ("function", "method") and login_rx.search(n.name or "")
        if not ((is_route and login_rx.search(label)) or is_login_fn):
            continue
        targets = set(handler_dirs.get(n.id) or ())
        if n.kind == "route":
            for e in builder.edges.values():
                if e.src == n.id and e.kind in ("ROUTES_TO", "HANDLED_BY", "HANDLES"):
                    targets |= handler_dirs.get(e.dst) or set()
        for did in targets:
            if n.id == did:
                continue
            builder.add_edge(n.id, did, "CONNECTS_TO", n.file, n.line, "resolved",
                             op="authenticate", via="login-route")
            st["connects"] = st.get("connects", 0) + 1
