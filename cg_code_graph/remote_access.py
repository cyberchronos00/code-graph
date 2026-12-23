"""Remote access and file transfer as external systems (#43).

`external:ssh|sftp|scp|ftp|ftps|tftp|smb|telnet|rdp|vnc:<target>`. CONNECTS_TO carries
`op` (`exec`, `upload`, `download`, `list`, `mount`). Security metadata for #47:
`host_key_check` (`on` / `off` / `unknown`), `auth` (`password` / `key` / `agent`),
plaintext flags (plain FTP, Telnet, TFTP, SMBv1), a literal password (location only),
and a private key path that lives in the repo. RDP / VNC are inventory only: the
client library or launcher and its target source.

Detection walks source, scripts, compose and fstab. Libraries and command lines
listed in docs/external.md. UNC paths and compose / fstab mount points used through
plain file APIs are heuristic.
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
    ".java", ".swift", ".dart", ".c", ".cc", ".cpp", ".h", ".hpp", ".go",
    ".sh", ".bash", ".zsh",
}
COMPOSE_NAMES = ("docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml")
FSTAB_NAMES = ("fstab", "fstab.example")
_TEST_PATH = re.compile(
    r"(^|/)(tests?|__tests__|spec)(/|$)|\.(test|spec)\.[cm]?[jt]sx?$|Test\.php$|(^|/)test_.*\.py$"
    r"|_test\.(?:rs|dart|kt)$|Tests?\.swift$"
)
MARK = re.compile(
    r"paramiko|asyncssh|fabric|pysftp|ftplib|FTP_TLS|tftpy|smbprotocol|pysmb|SMBConnection|"
    r"telnetlib|ssh2|node-ssh|ssh2-sftp-client|basic-ftp|smb2|telnet-client|noVNC|novnc|"
    r"Guacamole|RFB\s*\(|phpseclib|ssh2_connect|ftp_connect|ftp_ssl_connect|icewind|"
    r"Spatie\\Ssh|league\\Flysystem|russh|suppaftp|pavao|openssh|JSch|sshj|sshd|"
    r"FTPClient|FTPSClient|TelnetClient|TFTPClient|jcifs|smbj|Citadel|NMSSH|AMSMB2|"
    r"dartssh2|ftpconnect|libssh|libsmb2|FreeRDP|libvncclient|sftp://|ftp://|ftps://|"
    r"smb://|\\\\[A-Za-z0-9._-]+\\|//[A-Za-z0-9._-]+/|"
    r"\b(?:ssh|scp|sftp|rsync|smbclient|xfreerdp|vncviewer)\b|mount\s+-t\s+cifs|"
    r"StrictHostKeyChecking|AutoAddPolicy|hostVerifier|UserKnownHostsFile",
    re.I,
)

SSH_FAMILY = {"ssh", "sftp", "scp"}
PLAINTEXT = {"ftp", "tftp", "telnet"}
INVENTORY = {"rdp", "vnc"}
DEFAULT_PORT = {
    "ssh": 22, "sftp": 22, "scp": 22, "ftp": 21, "ftps": 990, "tftp": 69,
    "smb": 445, "telnet": 23, "rdp": 3389, "vnc": 5900,
}

ENV_RX = [
    re.compile(r"""os\.environ(?:\.get)?\s*[\[\(]\s*['\"]([A-Z][A-Z0-9_]*)['\"]"""),
    re.compile(r"""os\.getenv\s*\(\s*['\"]([A-Z][A-Z0-9_]*)['\"]"""),
    re.compile(r"""process\.env\.([A-Z][A-Z0-9_]*)"""),
    re.compile(r"""process\.env\[\s*['\"]([A-Z][A-Z0-9_]*)['\"]\s*\]"""),
    re.compile(r"""(?:getenv|env)\s*\(\s*['\"]([A-Z][A-Z0-9_]*)['\"]"""),
    re.compile(r"""(?:std\s*::\s*)?env\s*::\s*var\s*\(\s*['\"]([A-Z][A-Z0-9_]*)['\"]"""),
    re.compile(r"""System\s*\.\s*getenv\s*\(\s*['\"]([A-Z][A-Z0-9_]*)['\"]"""),
    re.compile(r"""\$\{?([A-Z][A-Z0-9_]*)\}?"""),
]
HOST_KV = re.compile(
    r"""(?:hostname|host|server_name|server|address|addr)\s*[=:>]\s*['\"]([^'\"]+)['\"]""",
    re.I,
)
PORT_KV = re.compile(r"""(?:port)\s*[=:>]\s*['\"]?(\d{2,5})""", re.I)
URL_RX = re.compile(
    r"""((?:sftp|scp|ssh|ftps|ftp|tftp|smb|cifs|telnet|rdp|vnc|ws|wss)://[^\s'\"<>]+)""",
    re.I,
)
USER_HOST = re.compile(
    r"""(?:^|[\s'\"=,/])(?:[A-Za-z0-9._-]+@)?((?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,}|(?:\d{1,3}\.){3}\d{1,3})(?![A-Za-z0-9_])(?::(\d{2,5}))?"""
)
LIT_HOST = re.compile(
    r"""['\"]((?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,}|(?:\d{1,3}\.){3}\d{1,3})['\"]"""
)
UNC_RX = re.compile(r"""(?:\\\\|//)([A-Za-z0-9._-]+)\\+([A-Za-z0-9._$-]+)""")
MOUNT_PATH = re.compile(r"""['\"](/(?:mnt|media|Volumes)/[A-Za-z0-9._/-]+)['\"]""")
CMD_LINE = re.compile(
    r"""(?<![.\w$])(ssh|scp|sftp|rsync|smbclient|xfreerdp|vncviewer|telnet|tftp)(?=[\s\"'\]]|$)([^\n;|&]*)""",
)
MOUNT_CIFS = re.compile(
    r"""mount\s+(?:-t\s+cifs\s+)?(?://|\\\\\\\\)([A-Za-z0-9._-]+)[/\\]+([A-Za-z0-9._$-]+)""",
    re.I,
)
HOSTKEY_OFF = re.compile(
    r"AutoAddPolicy|WarningPolicy|"
    r"""StrictHostKeyChecking["']?\s*[=:,\s]\s*["']?(?:no|off|false)|"""
    r"""UserKnownHostsFile["']?\s*[=:,\s]\s*["']?/dev/null|"""
    r"""hostVerifier\s*:\s*(?:\([^)]*\)|\w+)\s*=>\s*true|"""
    r"""hostVerifier\s*:\s*function\s*\([^)]*\)\s*\{\s*return\s+true|"""
    r"""setConfig\s*\(\s*['\"]StrictHostKeyChecking['\"]\s*,\s*['\"]no['\"]\)|"""
    r"InsecureIgnoreHostKey|dangerously_accept_unknown_host_keys",
    re.I,
)
HOSTKEY_ON = re.compile(
    r"RejectPolicy|StrictHostKeyChecking\s*[=:]\s*yes|known_hosts",
    re.I,
)
LIT_PW = re.compile(
    r"""(?:password|passwd|pass|pwd)\s*[=:>]\s*['\"][^'\"]+['\"]""",
    re.I,
)
ENV_PW = re.compile(
    r"""(?:password|passwd|pass|pwd)\s*[=:>]\s*(?:os\.environ(?:\.get)?\s*[\[\(]\s*|os\.getenv\s*\(\s*|process\.env\.|getenv\s*\(\s*|env\s*\(\s*)['\"]?([A-Z][A-Z0-9_]*)""",
    re.I,
)
KEY_PATH = re.compile(
    r"""(?:key_filename|privateKey|private_key|identity_file|IdentityFile|pkey|key_file|"""
    r"""ssh_key|client_keys)\s*[=:(]\s*(?:open\s*\(\s*)?['\"]([^'\"]+)['\"]""",
    re.I,
)
KEY_READ = re.compile(
    r"""(?:readFileSync|read_text|Path)\s*\(\s*['\"]([^'\"]*(?:id_rsa|id_ed25519|id_ecdsa|\.pem)[^'\"]*)['\"]""",
    re.I,
)
AUTH_AGENT = re.compile(r"SSH_AUTH_SOCK|allowAgent|Agent\(|ssh-agent|authAgent", re.I)
AUTH_KEY = re.compile(
    r"key_filename|privateKey|private_key|pkey|RSAKey|Ed25519Key|IdentityFile|client_keys|ssh_key",
    re.I,
)
AUTH_PW = re.compile(r"\b(?:password|passwd|pwd)\b", re.I)
SMBV1 = re.compile(r"SMBv1|SMB1|NT1|vers(?:ion)?\s*[=:]\s*['\"]?1(?:\.0)?\b|dialect.*NT1", re.I)
OP_UPLOAD = re.compile(
    r"\.(?:put|putfo|storbinary|storlines|upload|write|put_file|putFile|uploadFile|stor)\s*\(|"
    r"\b(?:scp|rsync)\b.+\s+\S+:",
    re.I,
)
OP_DOWNLOAD = re.compile(
    r"\.(?:get|getfo|retrbinary|retrlines|download|read_file|getFile|downloadFile)\s*\(",
    re.I,
)
OP_LIST = re.compile(r"\.(?:listdir|nlst|dir|list|list_dir|readdir|scandir)\s*\(", re.I)
OP_EXEC = re.compile(
    r"\.(?:exec_command|exec|run|execute|sudo)\s*\(|\bssh\b.+\s+\S+",
    re.I,
)
OP_MOUNT = re.compile(r"\bmount\b|register_session|smbclient", re.I)

# (regex, protocol, library, default op)
LIB_RULES: list[tuple[re.Pattern, str, str, str]] = [
    # Python
    (re.compile(r"\bparamiko\b"), "ssh", "paramiko", "exec"),
    (re.compile(r"\basyncssh\b"), "ssh", "asyncssh", "exec"),
    (re.compile(r"\bfabric\b"), "ssh", "fabric", "exec"),
    (re.compile(r"\bpysftp\b"), "sftp", "pysftp", "upload"),
    (re.compile(r"\bFTP_TLS\b"), "ftps", "ftplib", "upload"),
    (re.compile(r"\bftplib\b|\bFTP\s*\("), "ftp", "ftplib", "upload"),
    (re.compile(r"\btftpy\b"), "tftp", "tftpy", "download"),
    (re.compile(r"\bsmbprotocol\b"), "smb", "smbprotocol", "upload"),
    (re.compile(r"\bpysmb\b|\bSMBConnection\b"), "smb", "pysmb", "list"),
    (re.compile(r"\btelnetlib3?\b"), "telnet", "telnetlib", "exec"),
    # JS / TS
    (re.compile(r"ssh2-sftp-client|SftpClient"), "sftp", "ssh2-sftp-client", "upload"),
    (re.compile(r"""['\"]ssh2['\"]|require\(['\"]ssh2['\"]\)|from ['\"]ssh2['\"]"""), "ssh", "ssh2", "exec"),
    (re.compile(r"node-ssh|NodeSSH"), "ssh", "node-ssh", "exec"),
    (re.compile(r"basic-ftp"), "ftp", "basic-ftp", "upload"),
    (re.compile(r"@marsaud/smb2|SMB2\s*\("), "smb", "@marsaud/smb2", "upload"),
    (re.compile(r"telnet-client|Telnet\s*\("), "telnet", "telnet-client", "exec"),
    (re.compile(r"new\s+RFB\s*\(|@novnc/novnc|from ['\"]@novnc"), "vnc", "novnc", "connect"),
    (re.compile(r"Guacamole"), "rdp", "guacamole", "connect"),
    # PHP
    (re.compile(r"phpseclib.*SFTP|Net\\SFTP|new\s+SFTP\s*\("), "sftp", "phpseclib", "upload"),
    (re.compile(r"phpseclib.*SSH2|Net\\SSH2|new\s+SSH2\s*\("), "ssh", "phpseclib", "exec"),
    (re.compile(r"\bssh2_connect\s*\("), "ssh", "ext-ssh2", "exec"),
    (re.compile(r"\bssh2_sftp\s*\("), "sftp", "ext-ssh2", "upload"),
    (re.compile(r"\bftp_ssl_connect\s*\("), "ftps", "ext-ftp", "upload"),
    (re.compile(r"\bftp_connect\s*\("), "ftp", "ext-ftp", "upload"),
    (re.compile(r"Icewind\\SMB|icewind/smb"), "smb", "icewind/smb", "list"),
    (re.compile(r"Spatie\\Ssh|Spatie\\\\Ssh"), "ssh", "spatie/ssh", "exec"),
    (re.compile(r"Flysystem\\Ftp|league/flysystem-ftp"), "ftp", "flysystem-ftp", "upload"),
    (re.compile(r"Flysystem\\PhpseclibV3|league/flysystem-sftp"), "sftp", "flysystem-sftp", "upload"),
    # Rust
    (re.compile(r"\brussh\b"), "ssh", "russh", "exec"),
    (re.compile(r"""Command::new\s*\(\s*['\"]ssh['\"]"""), "ssh", "openssh", "exec"),
    (re.compile(r"\bssh2::|\bssh2::Session"), "ssh", "ssh2", "exec"),
    (re.compile(r"\bopenssh\b"), "ssh", "openssh", "exec"),
    (re.compile(r"\bsuppaftp\b"), "ftp", "suppaftp", "upload"),
    (re.compile(r"\bpavao\b|\bsmb::"), "smb", "pavao", "list"),
    # Java / Kotlin
    (re.compile(r"\bJSch\b|com\.jcraft\.jsch"), "ssh", "jsch", "exec"),
    (re.compile(r"net\.schmizz\.sshj|new\s+SSHClient\s*\("), "ssh", "sshj", "exec"),
    (re.compile(r"org\.apache\.sshd|SshClient"), "ssh", "mina-sshd", "exec"),
    (re.compile(r"\bFTPSClient\b"), "ftps", "commons-net", "upload"),
    (re.compile(r"\bFTPClient\b"), "ftp", "commons-net", "upload"),
    (re.compile(r"\bTelnetClient\b"), "telnet", "commons-net", "exec"),
    (re.compile(r"\bTFTPClient\b"), "tftp", "commons-net", "download"),
    (re.compile(r"\bjcifs\b"), "smb", "jcifs-ng", "list"),
    (re.compile(r"\bsmbj\b|com\.hierynomus\.smbj"), "smb", "smbj", "list"),
    # Swift / Dart / C++
    (re.compile(r"\bCitadel\b"), "ssh", "citadel", "exec"),
    (re.compile(r"\bNMSSH\b"), "ssh", "nmssh", "exec"),
    (re.compile(r"\bAMSMB2\b"), "smb", "amsmb2", "list"),
    (re.compile(r"\bdartssh2\b"), "ssh", "dartssh2", "exec"),
    (re.compile(r"\bftpconnect\b|FTPConnect"), "ftp", "ftpconnect", "upload"),
    (re.compile(r"\blibssh2?_"), "ssh", "libssh", "exec"),
    (re.compile(r"sftp://"), "sftp", "libcurl", "download"),
    (re.compile(r"ftps://"), "ftps", "libcurl", "download"),
    (re.compile(r"(?<![a-z])ftp://"), "ftp", "libcurl", "download"),
    (re.compile(r"\blibsmb2\b|smb2_"), "smb", "libsmb2", "list"),
    (re.compile(r"\bFreeRDP\b|\bfreerdp_"), "rdp", "freerdp", "connect"),
    (re.compile(r"\blibvncclient\b|rfbGetClient"), "vnc", "libvncclient", "connect"),
]


def _test_path(rel: str) -> bool:
    return bool(_TEST_PATH.search(str(rel).replace("\\", "/")))


def _line_at(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def _lang(rel: str) -> str:
    ext = os.path.splitext(rel)[1].lower()
    return {
        ".py": "python", ".php": "php", ".rs": "rust", ".kt": "kotlin", ".kts": "kotlin",
        ".java": "java", ".swift": "swift", ".dart": "dart", ".go": "go",
        ".sh": "shell", ".bash": "shell", ".zsh": "shell",
        ".c": "c", ".cc": "cpp", ".cpp": "cpp", ".h": "c", ".hpp": "cpp",
    }.get(ext, "javascript")


def _window(text: str, pos: int, before: int = 80, after: int = 280) -> str:
    return text[max(0, pos - before): min(len(text), pos + after)]


def _line_window(text: str, pos: int, after_lines: int = 8) -> str:
    start = text.rfind("\n", 0, pos) + 1
    end = pos
    for _ in range(after_lines):
        nxt = text.find("\n", end + 1)
        if nxt < 0:
            return text[start:]
        end = nxt
    return text[start:end]


def _is_import_line(text: str, pos: int) -> bool:
    start = text.rfind("\n", 0, pos) + 1
    end = text.find("\n", pos)
    line = text[start: end if end >= 0 else len(text)].strip()
    return bool(re.match(r"(?:from |import |use |require\(|const \{|import )", line))


def _fn_chunk(text: str, pos: int) -> str:
    marks = [text.rfind(s, 0, pos) for s in (
        "\ndef ", "\nfunction ", "\nasync function ", "\nexport function ", "\nexport async function ",
        "\nfn ", "\nfun ", "\nfunc ", "\npublic ",
    )]
    found = [m for m in marks if m >= 0]
    start = max(found) if found else 0
    end_m = re.search(
        r"\n(?:def |function |async function |export function |export async function |fn |fun |func |public )",
        text[pos + 1:],
    )
    end = pos + 1 + end_m.start() if end_m else min(len(text), pos + 1200)
    return text[start:end]


def _env_key(chunk: str) -> str | None:
    for rx in ENV_RX:
        m = rx.search(chunk)
        if m:
            return m.group(1)
    return None


_NOT_TLD = {
    "tar", "gz", "tgz", "zip", "py", "js", "ts", "tsx", "php", "rs", "sh", "bin", "csv",
    "json", "yml", "yaml", "txt", "md", "xml", "read", "connect", "connection", "put",
    "get", "exec", "login", "open", "close", "png", "jpg", "pem", "key", "rsa",
    "run", "call", "main", "init", "util", "utils", "client", "server",
}


def _looks_host(h: str) -> bool:
    h = (h or "").strip().strip("[]").lower()
    if not h or h in LOOPBACK or h.startswith("127.") or "{" in h or "$" in h:
        return False
    if h in ("localhost", "example", "host", "hostname", "server"):
        return False
    if not re.fullmatch(r"[a-z0-9._:-]+", h):
        return False
    if re.fullmatch(r"(?:\d{1,3}\.){3}\d{1,3}", h):
        return True
    last = h.rsplit(".", 1)[-1]
    if last in _NOT_TLD or last.isdigit():
        return False
    return "." in h


def _host_port(chunk: str, proto: str) -> tuple[str | None, int | None, str, str | None]:
    """(target, port, address_source, env_key). target is host:port or env:KEY."""
    hm = HOST_KV.search(chunk)
    if hm and _looks_host(hm.group(1)):
        pm = PORT_KV.search(chunk)
        port = int(pm.group(1)) if pm else DEFAULT_PORT.get(proto)
        return target_of(hm.group(1).lower(), port), port, "literal", None
    um = URL_RX.search(chunk)
    if um:
        raw = um.group(1)
        d = parse_dsn(raw.replace("cifs://", "smb://").replace("ws://", "http://").replace("wss://", "https://"))
        if d and d.get("host") and _looks_host(d["host"]):
            port = d.get("port") or DEFAULT_PORT.get(proto)
            return target_of(d["host"], port), port, "literal", None
        # ws(s) VNC / Guacamole URLs
        m = re.match(r"(?:ws|wss|vnc|rdp)://([^/:]+)(?::(\d+))?", raw, re.I)
        if m and _looks_host(m.group(1)):
            port = int(m.group(2)) if m.group(2) else DEFAULT_PORT.get(proto)
            return target_of(m.group(1).lower(), port), port, "literal", None
    ek = None
    # host read from env
    host_env = re.search(
        r"""(?:hostname|host|server)\s*[=:>]\s*(?:os\.environ(?:\.get)?\s*[\[\(]\s*|os\.getenv\s*\(\s*|"""
        r"""process\.env\.|getenv\s*\(\s*|env\s*\(\s*|env\s*::\s*var\s*\(\s*)['\"]?([A-Z][A-Z0-9_]*)""",
        chunk, re.I,
    )
    if host_env:
        ek = host_env.group(1)
        return f"env:{ek}", DEFAULT_PORT.get(proto), "env", ek
    for umh in USER_HOST.finditer(chunk):
        after = chunk[umh.end(): umh.end() + 1]
        if after == "(":
            continue
        if _looks_host(umh.group(1)):
            port = int(umh.group(2)) if umh.group(2) else DEFAULT_PORT.get(proto)
            return target_of(umh.group(1).lower(), port), port, "literal", None
    lm = LIT_HOST.search(chunk)
    if lm and _looks_host(lm.group(1)):
        pm = PORT_KV.search(chunk)
        port = int(pm.group(1)) if pm else DEFAULT_PORT.get(proto)
        return target_of(lm.group(1).lower(), port), port, "literal", None
    ek = _env_key(chunk)
    if ek and any(tok in ek for tok in ("HOST", "SSH", "SFTP", "FTP", "SMB", "RDP", "VNC", "TELNET")):
        return f"env:{ek}", DEFAULT_PORT.get(proto), "env", ek
    unc = UNC_RX.search(chunk)
    if unc and _looks_host(unc.group(1)):
        return target_of(unc.group(1).lower(), DEFAULT_PORT["smb"]), DEFAULT_PORT["smb"], "literal", None
    return None, None, "unknown", None


def _op(chunk: str, default: str, proto: str) -> str:
    if proto in INVENTORY:
        return "connect"
    if OP_MOUNT.search(chunk) and proto == "smb":
        return "mount"
    if OP_UPLOAD.search(chunk):
        return "upload"
    if OP_DOWNLOAD.search(chunk):
        return "download"
    if OP_LIST.search(chunk):
        return "list"
    if OP_EXEC.search(chunk) and proto in SSH_FAMILY | {"telnet"}:
        return "exec"
    return default if default in ("exec", "upload", "download", "list", "mount", "connect") else "exec"


def _auth(chunk: str) -> str:
    if AUTH_AGENT.search(chunk):
        return "agent"
    if AUTH_KEY.search(chunk):
        return "key"
    if AUTH_PW.search(chunk):
        return "password"
    return "unknown"


def _host_key(chunk: str, proto: str) -> str | None:
    if proto not in SSH_FAMILY:
        return None
    if HOSTKEY_OFF.search(chunk):
        return "off"
    if HOSTKEY_ON.search(chunk):
        return "on"
    return "unknown"


def _cred_env(chunk: str) -> str | None:
    m = ENV_PW.search(chunk)
    return m.group(1) if m else None


def _literal_password(chunk: str) -> bool:
    if not LIT_PW.search(chunk):
        return False
    # env / getenv on the same assignment is not a literal
    if ENV_PW.search(chunk):
        return False
    if re.search(r"""(?:password|passwd|pass)\s*[=:>]\s*(?:os\.|process\.env|getenv|env\s*\()""", chunk, re.I):
        return False
    return True


def _repo_key(chunk: str, root: Path | None) -> str | None:
    for rx in (KEY_PATH, KEY_READ):
        m = rx.search(chunk)
        if not m:
            continue
        p = m.group(1).strip()
        if p.startswith(("~", "/home/", "/Users/", "/root/")) or p.startswith("/.ssh"):
            continue
        if p.startswith("/") and root is not None:
            try:
                Path(p).resolve().relative_to(root.resolve())
            except (ValueError, OSError):
                continue
        if p.startswith("/etc/") or p.startswith("/usr/"):
            continue
        return p
    return None


def _fact(rel, line, proto, target, op, via, chunk, conf="exact", extra=None, root=None, sec=None):
    if not target or _test_path(rel):
        return None
    sec = sec if sec is not None else chunk
    auth = _auth(sec)
    creds = []
    ck = _cred_env(sec)
    if ck:
        creds.append(ck)
        if auth == "unknown":
            auth = "password"
    lit = _literal_password(sec)
    if lit:
        auth = "password"
    key_path = _repo_key(sec, root)
    if key_path and auth == "unknown":
        auth = "key"
    hk = _host_key(sec, proto)
    tls = False if proto in PLAINTEXT else True if proto in SSH_FAMILY | {"ftps"} else None
    plaintext = proto in PLAINTEXT or (proto == "smb" and bool(SMBV1.search(sec)))
    if proto == "smb" and SMBV1.search(sec):
        tls = False
    f = {
        "file": rel, "line": line, "protocol": proto, "target": target, "op": op, "via": via,
        "auth": auth, "creds": creds, "literal_credential": lit, "host_key_check": hk,
        "tls": tls, "plaintext": plaintext, "confidence": conf,
        "address_source": "literal" if not str(target).startswith("env:") else "env",
        "inventory_only": proto in INVENTORY, "key_from_repo": bool(key_path),
        "credential_file": key_path, "heuristic": conf == "heuristic",
        "smbv1": proto == "smb" and bool(SMBV1.search(sec)),
    }
    if extra:
        f.update(extra)
    return f


def _cmd_proto(cmd: str, rest: str) -> tuple[str, str]:
    c = cmd.lower()
    if c == "ssh":
        return "ssh", "exec"
    if c == "scp":
        return "scp", "upload"
    if c == "sftp":
        return "sftp", "upload"
    if c == "rsync":
        if re.search(r"\bssh\b|-e\s", rest):
            return "scp" if "scp" in rest else "ssh", "upload"
        return "ssh", "upload"
    if c == "smbclient":
        return "smb", "list"
    if c == "xfreerdp":
        return "rdp", "connect"
    if c == "vncviewer":
        return "vnc", "connect"
    if c == "telnet":
        return "telnet", "exec"
    if c == "tftp":
        return "tftp", "download"
    return "ssh", "exec"


def collect_file(rel: str, text: str, root: Path | None = None, mounts: dict | None = None) -> list:
    facts: list = []
    if _test_path(rel):
        return facts
    mounts = mounts or {}

    # command lines (libraries, subprocess, shell)
    for m in CMD_LINE.finditer(text):
        cmd, rest = m.group(1), m.group(2) or ""
        proto, default_op = _cmd_proto(cmd, rest)
        chunk = _line_window(text, m.start(), 0) + " " + rest
        if cmd.lower() == "xfreerdp":
            vm = re.search(r"/v:([^\s]+)", rest, re.I)
            if vm and _looks_host(vm.group(1).split(":")[0]):
                host = vm.group(1).split(":")[0].lower()
                port = DEFAULT_PORT["rdp"]
                if ":" in vm.group(1) and vm.group(1).rsplit(":", 1)[-1].isdigit():
                    port = int(vm.group(1).rsplit(":", 1)[-1])
                f = _fact(rel, _line_at(text, m.start()), "rdp", target_of(host, port), "connect",
                          "xfreerdp", chunk, extra={"address_source": "literal"}, root=root, sec=chunk)
                if f:
                    facts.append(f)
                continue
        if cmd.lower() == "smbclient":
            um = UNC_RX.search(rest) or re.search(r"//([A-Za-z0-9._-]+)/([A-Za-z0-9._$-]+)", rest)
            if um:
                host = um.group(1).lower()
                f = _fact(rel, _line_at(text, m.start()), "smb", target_of(host, 445), "list",
                          "smbclient", chunk, extra={"resource": um.group(2)}, root=root, sec=chunk)
                if f:
                    facts.append(f)
                continue
        target, _port, src, ek = _host_port(chunk, proto)
        if not target:
            continue
        op = default_op
        if cmd.lower() == "ssh" and rest.strip():
            op = "exec"
        f = _fact(rel, _line_at(text, m.start()), proto, target, op, cmd.lower(), chunk,
                  extra={"address_source": src, "env_key": ek}, root=root, sec=chunk)
        if f:
            facts.append(f)

    for m in MOUNT_CIFS.finditer(text):
        host, share = m.group(1).lower(), m.group(2)
        chunk = _window(text, m.start())
        f = _fact(rel, _line_at(text, m.start()), "smb", target_of(host, 445), "mount",
                  "mount.cifs", chunk, extra={"resource": share}, root=root, sec=chunk)
        if f:
            facts.append(f)

    # library rules: first matching rule per window wins for that protocol+line
    seen_line_proto: set = set()
    for rx, proto, via, default_op in LIB_RULES:
        for m in rx.finditer(text):
            line = _line_at(text, m.start())
            key = (line, proto, via)
            if key in seen_line_proto:
                continue
            if _is_import_line(text, m.start()):
                continue
            chunk = _line_window(text, m.start(), 10)
            fn = _fn_chunk(text, m.start())
            target, _port, src, ek = _host_port(fn, proto)
            if not target:
                continue
            # FTP_TLS rule must win over generic FTP
            if proto == "ftp" and re.search(r"FTP_TLS|ftp_ssl_connect|FTPSClient|secure\s*:\s*true", fn):
                proto, via = "ftps", via
            seen_line_proto.add((line, proto, via))
            op = _op(fn, default_op, proto)
            f = _fact(rel, line, proto, target, op, via, chunk,
                      extra={"address_source": src, "env_key": ek}, root=root, sec=fn)
            if f:
                facts.append(f)

    # JS clients whose import line has no host: connect / access in the same file
    if re.search(r"""(?:from\s+['\"]ssh2['\"]|require\(\s*['\"]ssh2['\"]\s*\))""", text):
        for m in re.finditer(r"\.connect\s*\(", text):
            fn = _fn_chunk(text, m.start())
            if re.search(r"SftpClient|ssh2-sftp-client", fn):
                continue
            chunk = _line_window(text, m.start(), 10)
            target, _port, src, ek = _host_port(chunk, "ssh")
            if not target:
                continue
            f = _fact(rel, _line_at(text, m.start()), "ssh", target, _op(fn, "exec", "ssh"), "ssh2",
                      chunk, extra={"address_source": src, "env_key": ek}, root=root, sec=fn)
            if f:
                facts.append(f)
    if "basic-ftp" in text:
        for m in re.finditer(r"\.access\s*\(", text):
            fn = _fn_chunk(text, m.start())
            chunk = _line_window(text, m.start(), 8)
            proto = "ftps" if re.search(r"secure\s*:\s*true", fn) else "ftp"
            target, _port, src, ek = _host_port(chunk, proto)
            if not target:
                continue
            f = _fact(rel, _line_at(text, m.start()), proto, target, _op(fn, "upload", proto), "basic-ftp",
                      chunk, extra={"address_source": src, "env_key": ek}, root=root, sec=fn)
            if f:
                facts.append(f)
    # smbprotocol names the library on the import; Connection / register_session carry the host
    if re.search(r"\bsmbprotocol\b", text):
        for m in re.finditer(
            r"(?:(?<![.\w])Connection|(?:smbprotocol(?:\.\w+)*)\.Connection|register_session)\s*\(",
            text,
        ):
            if _is_import_line(text, m.start()):
                continue
            fn = _fn_chunk(text, m.start())
            chunk = _line_window(text, m.start(), 6)
            target, _port, src, ek = _host_port(fn, "smb")
            if not target:
                target, _port, src, ek = _host_port(chunk, "smb")
            if not target:
                continue
            f = _fact(rel, _line_at(text, m.start()), "smb", target, _op(fn, "list", "smb"), "smbprotocol",
                      chunk, extra={"address_source": src, "env_key": ek}, root=root, sec=fn)
            if f:
                facts.append(f)

    # heuristic: UNC paths through plain file APIs
    if re.search(r"\b(?:open|read|write|Path|fopen|file_get_contents|readFile|createReadStream)\b", text):
        for m in UNC_RX.finditer(text):
            host, share = m.group(1).lower(), m.group(2)
            if not _looks_host(host):
                continue
            chunk = _line_window(text, m.start(), 2)
            f = _fact(rel, _line_at(text, m.start()), "smb", target_of(host, 445), "download",
                      "unc", chunk, conf="heuristic",
                      extra={"resource": share, "heuristic": True}, root=root)
            if f:
                facts.append(f)

    # heuristic: /mnt|/media paths whose mount is defined in compose / fstab
    for m in MOUNT_PATH.finditer(text):
        path = m.group(1)
        hit = None
        for prefix, info in mounts.items():
            if path == prefix or path.startswith(prefix.rstrip("/") + "/"):
                hit = info
                break
        if not hit:
            continue
        chunk = _line_window(text, m.start(), 2)
        f = _fact(rel, _line_at(text, m.start()), "smb", target_of(hit["host"], 445), "download",
                  "mount", chunk, conf="heuristic",
                  extra={"resource": hit.get("share"), "heuristic": True,
                         "address_source": hit.get("source", "config")},
                  root=root)
        if f:
            facts.append(f)

    return facts


def _parse_mounts(root: Path) -> dict:
    """mount prefix -> {host, share, source} from fstab and compose cifs / smb volumes."""
    out: dict = {}
    for name in FSTAB_NAMES:
        p = root / name
        if not p.is_file():
            # also etc/fstab
            continue
        try:
            text = p.read_text(errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            m = re.search(r"(?://|\\\\\\\\)([A-Za-z0-9._-]+)[/\\]+([A-Za-z0-9._$-]+)\s+(/\S+)\s+(?:cifs|smb)", s, re.I)
            if m:
                out[m.group(3)] = {"host": m.group(1).lower(), "share": m.group(2), "source": "config"}
    etc = root / "etc" / "fstab"
    if etc.is_file():
        try:
            text = etc.read_text(errors="replace")
        except OSError:
            text = ""
        for line in text.splitlines():
            s = line.strip()
            m = re.search(r"(?://|\\\\\\\\)([A-Za-z0-9._-]+)[/\\]+([A-Za-z0-9._$-]+)\s+(/\S+)\s+(?:cifs|smb)", s, re.I)
            if m:
                out[m.group(3)] = {"host": m.group(1).lower(), "share": m.group(2), "source": "config"}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP and not d.startswith(".")]
        for fn in filenames:
            if fn not in COMPOSE_NAMES and not fn.startswith("docker-compose"):
                continue
            p = Path(dirpath) / fn
            try:
                text = p.read_text(errors="replace")
            except OSError:
                continue
            # device: //host/share  + a nearby mount path is rare; record host and conventional /mnt/<share>
            for m in re.finditer(
                r"""(?:device|o)\s*[:=]\s*['\"]?(?://|\\\\\\\\)([A-Za-z0-9._-]+)[/\\]+([A-Za-z0-9._$-]+)""",
                text, re.I,
            ):
                host, share = m.group(1).lower(), m.group(2)
                out.setdefault(f"/mnt/{share}", {"host": host, "share": share, "source": "compose"})
            for m in re.finditer(
                r"""['\"]?(/(?:mnt|media)/[A-Za-z0-9._/-]+)['\"]?\s*:\s*['\"]?(/(?:mnt|media)/[A-Za-z0-9._/-]+)""",
                text,
            ):
                # bind of a host mount; keep if we already know the share from device
                pass
            for m in re.finditer(
                r"""-\s+['\"]?(/(?:mnt|media)/[A-Za-z0-9._/-]+):/(?:mnt|media)/""",
                text,
            ):
                prefix = m.group(1)
                if prefix not in out:
                    # look back for a cifs device in the same file
                    dm = re.search(
                        r"(?://|\\\\\\\\)([A-Za-z0-9._-]+)[/\\]+([A-Za-z0-9._$-]+)",
                        text,
                    )
                    if dm:
                        out[prefix] = {"host": dm.group(1).lower(), "share": dm.group(2), "source": "compose"}
    return out


def collect(root) -> list:
    root = Path(root)
    mounts = _parse_mounts(root)
    facts: list = []
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in SKIP and not d.startswith(".")]
        for fn in fns:
            ext = os.path.splitext(fn)[1].lower()
            special = fn in FSTAB_NAMES or fn in COMPOSE_NAMES or fn.startswith("docker-compose")
            if ext not in EXTS and not special and fn not in ("fstab",):
                continue
            p = os.path.join(dp, fn)
            try:
                if os.path.getsize(p) > 1_500_000:
                    continue
                text = open(p, errors="replace").read()
            except OSError:
                continue
            if not special and not MARK.search(text) and not UNC_RX.search(text) and not MOUNT_PATH.search(text):
                continue
            rel = os.path.relpath(p, root).replace(os.sep, "/")
            facts += collect_file(rel, text, root, mounts)
    # fstab itself is a mount declaration
    for prefix, info in mounts.items():
        facts.append({
            "file": "fstab" if (root / "fstab").exists() else "docker-compose.yml",
            "line": 1, "protocol": "smb", "target": target_of(info["host"], 445),
            "op": "mount", "via": "fstab" if info.get("source") == "config" else "compose",
            "auth": "unknown", "creds": [], "literal_credential": False,
            "host_key_check": None, "tls": None, "plaintext": False,
            "confidence": "resolved", "address_source": info.get("source", "config"),
            "inventory_only": False, "key_from_repo": False, "credential_file": None,
            "heuristic": False, "resource": info.get("share"), "smbv1": False,
            "mount_point": prefix,
        })
    # dedupe
    seen = set()
    out = []
    for f in facts:
        key = (f["file"], f["line"], f["protocol"], f["target"], f["op"], f["via"])
        if key in seen:
            continue
        seen.add(key)
        out.append(f)
    return out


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
        if (n.file or "").replace("\\", "/") == rel and n.kind in ("module", "script"):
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


def attach_remote(builder, root, node, cred, st) -> None:
    root = Path(root)
    try:
        facts = collect(root)
    except OSError:
        return
    ex = read_env_example(root)
    for f in facts:
        target = f["target"]
        conf = f["confidence"]
        addr_src = f.get("address_source") or "literal"
        env_key = f.get("env_key")
        if isinstance(target, str) and target.startswith("env:"):
            env_key = env_key or target[4:]
            sample = ex.get(env_key)
            if sample and sample[0] and _looks_host(str(sample[0]).split(":")[0]):
                host = str(sample[0]).split(":")[0].lower()
                port = DEFAULT_PORT.get(f["protocol"])
                if ":" in str(sample[0]) and str(sample[0]).rsplit(":", 1)[-1].isdigit():
                    port = int(str(sample[0]).rsplit(":", 1)[-1])
                target = target_of(host, port)
                addr_src = "env-example"
                conf = "resolved" if conf == "exact" else conf
        src = _owner(builder, f["file"], f["line"])
        if not src:
            src = builder.add_node("script", f["file"], name=f["file"], file=f["file"], line=1,
                                   lang=_lang(f["file"]))
        if _skip_src(builder, src):
            continue
        host = None
        port = None
        if target and not str(target).startswith(("env:", "config:")) and ":" in str(target):
            h, _, p = str(target).rpartition(":")
            if p.isdigit():
                host, port = h, int(p)
        attrs = {
            "library": f["via"], "address_source": addr_src, "auth": f.get("auth") or "unknown",
            "tls": f.get("tls"), "resource": f.get("resource"),
        }
        if host:
            attrs["host"] = host
        if port:
            attrs["port"] = port
        if f.get("host_key_check"):
            attrs["host_key_check"] = f["host_key_check"]
        if f.get("plaintext"):
            attrs["plaintext"] = True
        if f.get("inventory_only"):
            attrs["inventory_only"] = True
        if f.get("heuristic"):
            attrs["heuristic"] = True
        if f.get("smbv1"):
            attrs["smbv1"] = True
        if f.get("literal_credential"):
            attrs["credential_literal"] = True
            attrs["credential_source"] = "literal"
            attrs["credential_at"] = f"{f['file']}:{f['line']}"
        if f.get("key_from_repo"):
            attrs["key_from_repo"] = True
            attrs["credential_source"] = attrs.get("credential_source") or "file"
            attrs["credential_file"] = f.get("credential_file")
            attrs["auth"] = "key"
        nid = node(f["protocol"], target, attrs, conf)
        n = builder.nodes[nid]
        # later facts can tighten security metadata; plugin-created nodes may lack tls / plaintext
        if f.get("tls") is False:
            n.attrs["tls"] = False
        elif f.get("tls") is True and n.attrs.get("tls") is None:
            n.attrs["tls"] = True
        if f.get("plaintext"):
            n.attrs["plaintext"] = True
        if f.get("literal_credential"):
            n.attrs["credential_literal"] = True
            if n.attrs.get("credential_source") != "env":
                n.attrs["credential_source"] = "literal"
                n.attrs["credential_at"] = f"{f['file']}:{f['line']}"
        if f.get("host_key_check") == "off":
            n.attrs["host_key_check"] = "off"
        elif f.get("host_key_check") and n.attrs.get("host_key_check") in (None, "unknown"):
            n.attrs["host_key_check"] = f["host_key_check"]
        if f.get("auth") and f["auth"] != "unknown":
            if n.attrs.get("auth") in (None, "unknown", "ambient", "explicit"):
                n.attrs["auth"] = f["auth"]
        extra = {"via": f["via"], "op": f["op"], "auth": f.get("auth")}
        if f.get("literal_credential"):
            extra["literal_credential"] = True
        if f.get("host_key_check"):
            extra["host_key_check"] = f["host_key_check"]
        if f.get("inventory_only"):
            extra["inventory_only"] = True
        if f.get("heuristic"):
            extra["heuristic"] = True
        builder.add_edge(src, nid, "CONNECTS_TO", f["file"], f["line"], conf, **extra)
        st["connects"] = st.get("connects", 0) + 1
        st["remote"] = st.get("remote", 0) + 1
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
