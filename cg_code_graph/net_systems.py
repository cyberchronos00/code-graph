"""Network infrastructure, telemetry and device protocols as external systems (#46).

DNS, SNMP, Syslog, StatsD / DogStatsD, OTLP, GELF, Fluentd forward, NTP,
Modbus, OPC UA, BACnet, XMPP, IRC and SIP become
`external:dns|snmp|syslog|statsd|otlp|gelf|fluentd|ntp|modbus|opcua|bacnet|xmpp|irc|sip:<target>`.
Prometheus pushgateway is recorded as `external:http:<target>` with library
`prometheus-pushgateway`. CONNECTS_TO carries `op` and `resource` (metric
name, OID, register, node id, DNS type / name). CONFIGURED_BY and
CREDENTIAL_FROM record address and secret *locations* only.

`transport` (`udp` / `tcp` / `tls` / `grpc` / `http`) is stored on the node
and the CONNECTS_TO edge so `cg external --transport udp` and the TCP / UDP
split work across every external system.

Security metadata for #47 (never secret values): SNMP v1 / v2c and a literal
community string, syslog over UDP used for audit logs, unauthenticated
industrial protocols reachable from a request handler, DNS lookups of
request input.

Heuristic (flagged): a host read from env with no `.env.example` value;
metric names built from templates, kept as `{param}` patterns.

Implicit name resolution inside every other connection is out of scope.
Inbound listeners (a StatsD server, a syslog receiver) are not clients.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from .external import LOOPBACK, read_env_example, target_of
from .presets import skip_dirs
from .tests_index import is_test_node

SKIP = skip_dirs("common") | {
    "vendor", "target", "build", "dist", ".dart_tool", ".venv", "venv", ".tox",
    ".mypy_cache", ".pytest_cache", ".next", ".output", "out", ".gradle", ".idea",
    "Pods", ".build", ".swiftpm", "DerivedData", "Carthage", "coverage", "node_modules",
}
EXTS = {
    ".py", ".php", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".rs", ".kt", ".kts",
    ".java", ".swift", ".dart", ".c", ".cc", ".cpp", ".h", ".hpp",
    ".sh", ".bash", ".zsh",
}
CONFIG_NAMES = {
    ".env.example", ".env.sample", ".env.dist",
    "logging.yaml", "logging.yml", "logging.php", "logging.json",
    "logback.xml", "logback-spring.xml", "log4j2.xml", "log4j2-spring.xml",
    "application.properties", "application.yml", "application.yaml",
}
CONFIG_EXTS = {".properties", ".yml", ".yaml", ".env", ".xml"}
_TEST_PATH = re.compile(
    r"(^|/)(tests?|__tests__|spec)(/|$)|\.(test|spec)\.[cm]?[jt]sx?$|Test\.php$|(^|/)test_.*\.py$"
    r"|_test\.(?:rs|dart|kt)$|Tests?\.swift$"
)
MARK = re.compile(
    r"dns_get_record|checkdnsrr|dns_check_record|getmxrr|gethostbyname|"
    r"dns\.promises|dns\.Resolver|dns\.resolve|dns\.lookup|require\(['\"]dns|"
    r"dnspython|dns\.resolver|hickory.resolver|dnsjava|org\.xbill\.DNS|"
    r"c-ares|ares_get|Lookup\s*\(|SimpleResolver|"
    r"\bsnmp\b|pysnmp|easysnmp|net-snmp|SNMP4J|CommunityTarget|UdpTransportTarget|"
    r"snmpget|snmpwalk|snmpset|snmp_get|snmp2_get|dart_snmp|"
    r"SysLogHandler|SyslogUdpHandler|winston-syslog|SyslogAppender|"
    r"logging\.handlers|syslog\s*\(|openlog\s*\(|graypy|GelfHandler|GELF|"
    r"fluent-logger|FluentSender|Fluentd|fluentd|"
    r"statsd|StatsD|hot-shots|dogstatsd|DogStatsD|cadence|java-dogstatsd|"
    r"NonBlockingStatsDClient|league/statsd|League\\StatsD|"
    r"opentelemetry|OTLP|otlp|exporter-trace|exporter-metrics|OTEL_EXPORTER|"
    r"swift-otel|OtlpGrpc|OtlpHttp|"
    r"ntplib|NTPClient|ntp\.|"
    r"pymodbus|modbus-serial|ModbusTcp|tokio-modbus|j2mod|libmodbus|modbus_client|"
    r"modbus_new_tcp|read_holding_registers|"
    r"asyncua|opcua|node-opcua|open62541|Eclipse Milo|OpcUaClient|UA_Client|"
    r"opc\.tcp://|"
    r"BAC0|bacpypes|BACnet|"
    r"slixmpp|xmpp|@xmpp/client|sleekxmpp|"
    r"\birc\b|IRCClient|irc\.client|"
    r"JsSIP|SIP\.js|jssip|sip\.js|"
    r"pushgateway|PushGateway|prometheus.?push|"
    r"STATSD_HOST|DD_AGENT_HOST|SYSLOG_|SNMP_|NTP_|MODBUS_|OPCUA_|"
    r"\bdig\s|\bnslookup\s",
    re.I,
)
INBOUND = re.compile(
    r"statsd\.serve|StatsDServer|createStatsDServer|syslog.?server|"
    r"SyslogServer|snmp.?agent|SnmpAgent|listen.*514|bind.*8125",
    re.I,
)
CLIENTISH = re.compile(
    r"StatsClient|StatsD\s*\(|hot-shots|SysLogHandler|SyslogUdpHandler|"
    r"createSession|CommunityData|dns\.resolver|dns_get_record|"
    r"OTLP|ModbusTcp|opc\.tcp|NTPClient",
    re.I,
)
ALL_PROTO = {
    "dns", "snmp", "syslog", "statsd", "otlp", "gelf", "fluentd", "ntp",
    "modbus", "opcua", "bacnet", "xmpp", "irc", "sip",
}
INDUSTRIAL = {"modbus", "opcua", "bacnet"}
UDP_DEFAULT = {"dns", "snmp", "syslog", "statsd", "gelf", "ntp", "bacnet", "sip", "radius", "tftp"}
DEFAULT_PORT = {
    "dns": 53, "snmp": 161, "syslog": 514, "statsd": 8125, "otlp": 4317,
    "gelf": 12201, "fluentd": 24224, "ntp": 123, "modbus": 502, "opcua": 4840,
    "bacnet": 47808, "xmpp": 5222, "irc": 6667, "sip": 5060,
}
DEFAULT_TRANSPORT = {
    "dns": "udp", "snmp": "udp", "syslog": "udp", "statsd": "udp", "otlp": "grpc",
    "gelf": "udp", "fluentd": "tcp", "ntp": "udp", "modbus": "tcp", "opcua": "tcp",
    "bacnet": "udp", "xmpp": "tcp", "irc": "tcp", "sip": "udp",
    "radius": "udp", "tftp": "udp",
    "http": "http", "https": "tls",
    "smtps": "tls", "ldaps": "tls", "imaps": "tls", "pop3s": "tls", "ftps": "tls",
    "mqtts": "tls", "rediss": "tls", "amqps": "tls",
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
HOST_KV = re.compile(
    r"""(?:hostname|host|server_name|server|nameserver|syslogHost|address|endpoint|url|uri|"""
    r"""collector|agent_host|statsd_host|broker)"""
    r"""\s*[=:>]\s*['\"]?([^'\"\s,;)\]]+)""",
    re.I,
)
PORT_KV = re.compile(r"""(?:port|syslogPort)['\"]?\s*[=:>]+\s*['\"]?(\d{2,5})""", re.I)
LIT_HOST = re.compile(
    r"""['\"]((?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,}|(?:\d{1,3}\.){3}\d{1,3})"""
    r"""(?:[:/](\d{2,5}))?['\"]"""
)
SIP_URI = re.compile(
    r"""sips?:(?:[^@\s'\"]+@)?((?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}|(?:\d{1,3}\.){3}\d{1,3})(?::(\d{2,5}))?""",
    re.I,
)
AT_HOST = re.compile(
    r"""@((?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}|(?:\d{1,3}\.){3}\d{1,3})""",
)
URL_RX = re.compile(
    r"""((?:opc\.tcp|https?|grpc|dns\+https|tls|xmpp|sip|sips)://[^\s'\"<>]+)""",
    re.I,
)
OID_RX = re.compile(r"""['\"]((?:1\.)?(?:\d+\.){3,}\d+)['\"]""")
METRIC_LIT = re.compile(
    r"""(?:incr|increment|gauge|timing|histogram|decrement|count|timer|set)\s*\(\s*['\"]([^'\"]+)['\"]""",
    re.I,
)
METRIC_TPL = re.compile(
    r"""(?:incr|increment|gauge|timing|histogram|decrement|count|timer)\s*\(\s*(?:f|F)?['\"]([^'\"]*\{[^}]+\}[^'\"]*)['\"]"""
    r"""|(?:incr|increment|gauge|timing|histogram)\s*\(\s*`([^`]*\$\{[^}]+\}[^`]*)`""",
    re.I,
)
DNS_QUERY = re.compile(
    r"""(?:resolve|lookup|dns_get_record|checkdnsrr|dns_check_record|getmxrr|query|"""
    r"""gethostbyname|resolve4|resolve6|resolveMx|resolveTxt|resolveSrv)"""
    r"""\s*\(\s*['\"]([^'\"]+)['\"](?:\s*,\s*['\"]?([A-Za-z0-9]+)['\"]?)?""",
    re.I,
)
COMMUNITY_LIT = re.compile(
    r"""(?:community|CommunityData|communityString|-c)\s*[=:,(\s]\s*['\"]([^'\"]+)['\"]"""
    r"""|snmp(?:get|walk|set|2_get|2_walk|getnext)?\s*\(\s*['\"][^'\"]+['\"]\s*,\s*['\"]([^'\"]+)['\"]"""
    r"""|createSession\s*\(\s*['\"][^'\"]+['\"]\s*,\s*['\"]([^'\"]+)['\"]""",
    re.I,
)
COMMUNITY_ENV = re.compile(
    r"""(?:community|CommunityData|communityString)\s*[=:,(\s]\s*(?:os\.environ(?:\.get)?\s*[\[\(]\s*|"""
    r"""os\.getenv\s*\(\s*|process\.env\.|getenv\s*\(\s*|env\s*\(\s*)['\"]?([A-Z][A-Z0-9_]*)""",
    re.I,
)
V3_USER = re.compile(
    r"""(?:UsmUserData|userName|securityName|v3.?user|snmp_v3)\s*[=:,(\s]\s*['\"]([^'\"]+)['\"]""",
    re.I,
)
SNMP_VER = re.compile(r"""(?:version|ver|-v)\s*[=:]?\s*['\"]?(v?1|v?2c?|v?3|2c)['\"]?""", re.I)
MODBUS_REG = re.compile(
    r"""(?:read_holding_registers|read_input_registers|write_register|write_registers|"""
    r"""readHoldingRegisters|writeRegister|read_coils|write_coil)\s*\(\s*(\d+)""",
    re.I,
)
OPCUA_NODE = re.compile(r"""['\"](ns=\d+;[isgb]=[^'\"]+)['\"]""", re.I)
INPUT_RX = re.compile(
    r"request\.(?:args|form|GET|POST|values|json|query_params|query)|"
    r"req\.(?:query|body|params)|"
    r"\$_(?:GET|POST|REQUEST)|"
    r"\$request->(?:input|query|get|post)|"
    r"@RequestParam|@QueryParam|@PathVariable|"
    r"request\.queryParameters",
    re.I,
)
AUDIT_RX = re.compile(r"\baudit\b|audit.?log|security.?log", re.I)
HANDLER_RX = re.compile(
    r"@app\.(?:route|get|post)|@router\.|@RequestMapping|Route::|"
    r"request\.(?:args|GET|POST)|req\.(?:query|body)|"
    r"def\s+\w*(?:view|handler|route|api)|function\s+\w*(?:Handler|Controller)",
    re.I,
)
CLI_SNMP = re.compile(
    r"\b(snmpget|snmpwalk|snmpset|snmpgetnext|snmpbulkwalk|snmpstatus)\b",
)
CLI_DNS = re.compile(r"(?:^|[\s;|&])(dig|nslookup)(?:\s|$)", re.I | re.M)
_NOT_TLD = {
    "tar", "gz", "py", "js", "ts", "php", "rs", "json", "yml", "yaml", "txt", "md",
    "xml", "html", "css", "png", "jpg", "pem", "host", "conf", "class", "created",
    "environ", "examplecom",
}
_OK_TLD = {
    "com", "org", "net", "edu", "gov", "mil", "int", "io", "co", "app", "dev",
    "example", "test", "invalid", "local", "internal", "lan", "corp", "home",
    "uk", "us", "de", "fr", "nl", "eu", "info", "biz", "cloud",
}
OTEL_KEYS = (
    "OTEL_EXPORTER_OTLP_ENDPOINT", "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT",
    "OTEL_EXPORTER_OTLP_METRICS_ENDPOINT", "OTEL_EXPORTER_OTLP_LOGS_ENDPOINT",
)
STATSD_KEYS = ("STATSD_HOST", "DD_AGENT_HOST", "STATSD_ADDR", "DOGSTATSD_HOST")
SYSLOG_KEYS = ("SYSLOG_HOST", "SYSLOG_SERVER", "PAPERTRAIL_HOST")
SNMP_KEYS = ("SNMP_HOST", "SNMP_TARGET", "SNMP_AGENT")
NTP_KEYS = ("NTP_SERVER", "NTP_HOST", "NTP_POOL")
MODBUS_KEYS = ("MODBUS_HOST", "MODBUS_ADDR")
OPCUA_KEYS = ("OPCUA_ENDPOINT", "OPCUA_URL", "OPC_UA_ENDPOINT")
DNS_KEYS = ("DNS_SERVER", "NAMESERVER", "DNS_HOST")


def _test_path(rel: str) -> bool:
    return bool(_TEST_PATH.search(rel.replace("\\", "/")))


def _line_at(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def _lang(rel: str) -> str:
    ext = os.path.splitext(rel)[1].lower()
    return {
        ".py": "python", ".php": "php", ".rs": "rust", ".kt": "kotlin", ".kts": "kotlin",
        ".java": "java", ".swift": "swift", ".dart": "dart", ".c": "c", ".h": "c",
        ".cc": "cpp", ".cpp": "cpp", ".hpp": "cpp",
        ".sh": "shell", ".bash": "shell", ".zsh": "shell",
    }.get(ext, "javascript")


_DECL = re.compile(
    r"(?:^|\n)[ \t]*(?:"
    r"(?:export\s+)?(?:async\s+)?function\s+\w+"
    r"|export\s+(?:const|let|var)\s+\w+"
    r"|(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?fn\s+\w+"
    r"|def\s+\w+"
    r"|fun\s+\w+"
    r"|func\s+\w+"
    r"|Future(?:<[^>]+>)?\s+\w+\s*\("
    r"|(?:public|private|protected)\s+"
    r"|function\s+\w+"
    r"|class\s+\w+"
    r"|(?:static\s+)?(?:void|int|char|bool|long|unsigned)\s+\w+\s*\("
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
    if h in ("localhost", "example", "host", "hostname", "server", "syslog", "statsd",
             "os.environ", "process.env"):
        return False
    if h.startswith(("os.", "process.", "std.", "system.")):
        return False
    if not re.fullmatch(r"[a-z0-9._:-]+", h):
        return False
    if re.fullmatch(r"(?:\d{1,3}\.){3}\d{1,3}", h):
        return True
    last = h.rsplit(".", 1)[-1]
    if last in _NOT_TLD or last.isdigit():
        return False
    if last not in _OK_TLD and len(last) != 2:
        return False
    return "." in h


def _env_key(chunk: str) -> str | None:
    for rx in ENV_RX:
        m = rx.search(chunk)
        if m:
            return m.group(1)
    return None


def _http_target(url: str) -> tuple[str | None, int | None, str | None]:
    try:
        p = urlsplit(url.strip())
        host = (p.hostname or "").lower()
        scheme = (p.scheme or "").lower()
        default = {"https": 443, "http": 80, "grpc": 4317, "opc.tcp": 4840,
                   "dns+https": 443, "tls": 853, "xmpp": 5222, "sip": 5060, "sips": 5061}
        port = p.port or default.get(scheme)
    except ValueError:
        return None, None, None
    if not host or not _looks_host(host):
        return None, None, None
    return host, port, scheme


def _transport(proto: str, chunk: str, port: int | None, scheme: str | None = None) -> str:
    low = (chunk or "").lower()
    sch = (scheme or "").lower()
    if proto == "otlp":
        if "http" in low or "4318" in low or (port == 4318) or sch in ("http", "https"):
            return "http" if sch != "https" else "http"
        if sch == "https" or "tls" in low:
            return "grpc"
        return "grpc"
    if proto == "dns":
        if "dns+https" in low or "doh" in low or sch in ("https", "dns+https"):
            return "http"
        if "dns+tls" in low or "dot" in low or sch == "tls" or port == 853:
            return "tls"
        if re.search(r"\btcp\b|dns over tcp", low):
            return "tcp"
        return "udp"
    if proto == "syslog":
        if port == 6514 or "tls" in low or "ssl" in low or "syslogtlshandler" in low:
            return "tls"
        if "tcp" in low or "syslogtcphandler" in low or port == 601:
            return "tcp"
        return "udp"
    if proto == "gelf":
        if "tcp" in low or "geltcphandler" in low.replace("gelf", "gel"):
            return "tcp"
        if "GelfTcp" in chunk or "GELFTCP" in chunk:
            return "tcp"
        return "udp"
    if proto == "sip":
        if "sips:" in low or "tls" in low or port == 5061:
            return "tls"
        if "transport=tcp" in low or re.search(r"\btcp\b", low):
            return "tcp"
        return "udp"
    if proto == "snmp" and re.search(r"\btcp\b", low):
        return "tcp"
    if proto in DEFAULT_TRANSPORT:
        return DEFAULT_TRANSPORT[proto]
    return "tcp"


def infer_transport(proto: str | None, attrs: dict | None = None) -> str:
    """Transport for a stored external node. Existing systems without the attr
    take the protocol default so `--transport udp` still splits TCP / UDP."""
    a = attrs or {}
    if a.get("transport") in ("udp", "tcp", "tls", "grpc", "http"):
        return a["transport"]
    p = (proto or a.get("protocol") or "").lower()
    scheme = str(a.get("scheme") or "").lower()
    if a.get("tls") is True or scheme in ("https", "smtps", "ldaps", "imaps", "pop3s", "ftps"):
        if p in ("http", "https") or scheme in ("http", "https"):
            return "http" if scheme == "http" or p == "http" else "tls"
        return "tls"
    if p in DEFAULT_TRANSPORT:
        return DEFAULT_TRANSPORT[p]
    if p in UDP_DEFAULT:
        return "udp"
    if p in ("http",):
        return "http"
    if p in ("https",):
        return "tls"
    return "tcp"


def transport_bucket(transport: str) -> str:
    return "udp" if transport == "udp" else "tcp"


def _resource(chunk: str, proto: str) -> tuple[str | None, bool]:
    """Return (resource, heuristic). Metric templates become `{param}`."""
    if proto == "statsd":
        tm = METRIC_TPL.search(chunk)
        if tm:
            raw = tm.group(1) or tm.group(2) or ""
            pat = re.sub(r"\{[^}]+\}", "{param}", raw)
            pat = re.sub(r"\$\{[^}]+\}", "{param}", pat)
            return pat, True
        mm = METRIC_LIT.search(chunk)
        if mm:
            return mm.group(1), False
    if proto == "snmp":
        om = OID_RX.search(chunk)
        if om:
            return om.group(1), False
    if proto == "modbus":
        rm = MODBUS_REG.search(chunk)
        if rm:
            return f"reg:{rm.group(1)}", False
    if proto == "opcua":
        nm = OPCUA_NODE.search(chunk)
        if nm:
            return nm.group(1), False
    if proto == "dns":
        dm = DNS_QUERY.search(chunk)
        if dm:
            name, rtype = dm.group(1), (dm.group(2) or "A").upper()
            if rtype.isdigit() or rtype in ("TRUE", "FALSE"):
                rtype = "A"
            return f"{rtype} {name}", False
    return None, False


def _op(chunk: str, proto: str, default: str | None = None) -> str:
    if default:
        return default
    low = chunk.lower()
    if proto == "dns":
        return "query"
    if proto == "snmp":
        if "walk" in low:
            return "walk"
        if "set" in low and "snmp" in low:
            return "set"
        if "trap" in low:
            return "trap"
        return "get"
    if proto in ("syslog", "gelf", "fluentd"):
        return "emit"
    if proto == "statsd":
        return "metric"
    if proto == "otlp":
        return "export"
    if proto == "ntp":
        return "sync"
    if proto == "modbus":
        if "write" in low:
            return "write"
        return "read"
    if proto == "opcua":
        if "write" in low:
            return "write"
        if "subscri" in low:
            return "subscribe"
        return "read"
    if proto == "bacnet":
        return "read"
    if proto in ("xmpp", "irc"):
        return "connect"
    if proto == "sip":
        return "register"
    return "connect"


def _host_port(chunk: str, proto: str) -> tuple[str | None, int | None, str, str | None, str | None]:
    """Return target, port, address_source, env_key, scheme."""
    um = URL_RX.search(chunk)
    if um:
        host, port, scheme = _http_target(um.group(1))
        if host:
            port = port or DEFAULT_PORT.get(proto)
            return target_of(host, port), port, "literal", None, scheme
    if proto in ("sip", "xmpp"):
        sm = SIP_URI.search(chunk)
        if sm and _looks_host(sm.group(1)):
            port = int(sm.group(2)) if sm.group(2) else DEFAULT_PORT.get(proto)
            scheme = "sips" if sm.group(0).lower().startswith("sips:") else proto
            return target_of(sm.group(1).lower(), port), port, "literal", None, scheme
        am = AT_HOST.search(chunk)
        if am and _looks_host(am.group(1)):
            port = DEFAULT_PORT.get(proto)
            return target_of(am.group(1).lower(), port), port, "literal", None, None
    hm = HOST_KV.search(chunk)
    if hm:
        host = hm.group(1).strip().strip("'\"[]")
        if "://" in host:
            h, port, scheme = _http_target(host)
            if h:
                return target_of(h, port or DEFAULT_PORT.get(proto)), port, "literal", None, scheme
        if host.lower() in LOOPBACK or host.startswith("127."):
            return None, None, "literal", None, None
        if _looks_host(host):
            pm = PORT_KV.search(chunk)
            port = DEFAULT_PORT.get(proto)
            if pm:
                cand = int(pm.group(1))
                default = DEFAULT_PORT.get(proto)
                if default is None or cand == default or cand not in DEFAULT_PORT.values():
                    port = cand
            return target_of(host.lower(), port), port, "literal", None, None
        ek = _env_key(hm.group(0) + " " + chunk)
        if ek:
            return f"env:{ek}", DEFAULT_PORT.get(proto), "env", ek, None
    # address tuple ("host", 514) / ["host", 514]
    tm = re.search(
        r"""[\[\(]\s*['\"]?([A-Za-z0-9._-]+)['\"]?\s*,\s*(\d{2,5})\s*[\]\)]""",
        chunk,
    )
    if tm and _looks_host(tm.group(1)):
        port = int(tm.group(2))
        return target_of(tm.group(1).lower(), port), port, "literal", None, None
    for lm in LIT_HOST.finditer(chunk):
        if _looks_host(lm.group(1)):
            port = int(lm.group(2)) if lm.group(2) else None
            if port is None:
                pm = PORT_KV.search(chunk)
                if pm:
                    cand = int(pm.group(1))
                    default = DEFAULT_PORT.get(proto)
                    # A neighbouring protocol's port (Modbus 502 next to SNMP) stays out.
                    if default is None or cand == default or cand not in DEFAULT_PORT.values():
                        port = cand
            if port is None:
                after = chunk[lm.end(): lm.end() + 16]
                nm = re.match(r"""\s*[,:]\s*(\d{2,5})""", after)
                if nm:
                    port = int(nm.group(1))
            port = port or DEFAULT_PORT.get(proto)
            return target_of(lm.group(1).lower(), port), port, "literal", None, None
    ek = _env_key(chunk)
    if ek and any(tok in ek for tok in (
        "HOST", "SERVER", "ENDPOINT", "ADDR", "URL", "URI", "COLLECTOR", "AGENT",
        "STATSD", "SYSLOG", "SNMP", "NTP", "MODBUS", "OPCUA", "OTEL", "DNS", "NAMESERVER",
        "GELF", "FLUENT", "XMPP", "SIP",
    )):
        if ek.endswith(("_PASSWORD", "_PASS", "_SECRET", "_PWD", "_COMMUNITY", "_TOKEN", "_KEY")):
            ek = None
        else:
            return f"env:{ek}", DEFAULT_PORT.get(proto), "env", ek, None
    return None, None, "unknown", None, None


def _snmp_facts(chunk: str) -> dict:
    extra: dict = {}
    vm = SNMP_VER.search(chunk)
    if vm:
        v = vm.group(1).lower().lstrip("v")
        extra["snmp_version"] = "v2c" if v in ("2", "2c") else f"v{v}" if v in ("1", "3") else v
    else:
        extra["snmp_version"] = "v2c"
    cm = COMMUNITY_LIT.search(chunk)
    if cm:
        extra["literal_credential"] = True
        extra["snmp_community_literal"] = True
        extra["credential_source"] = "literal"
        # never store the community value
    ek = None
    em = COMMUNITY_ENV.search(chunk)
    if em:
        ek = em.group(1)
    if ek:
        extra["creds"] = [ek]
        extra["credential_source"] = "env"
    if extra.get("snmp_version") in ("v1", "v2c") or extra.get("snmp_community_literal"):
        extra["snmp_v1_v2c"] = True
    um = V3_USER.search(chunk)
    if um:
        extra["snmp_version"] = "v3"
        extra["snmp_v3_user"] = True
        extra.pop("snmp_v1_v2c", None)
    return extra


def _security(chunk: str, proto: str, file_text: str) -> dict:
    extra: dict = {}
    blob = chunk + "\n" + (file_text or "")
    if proto == "snmp":
        extra.update(_snmp_facts(chunk if COMMUNITY_LIT.search(chunk) or COMMUNITY_ENV.search(chunk)
                                 or SNMP_VER.search(chunk) else blob))
    if proto == "dns" and INPUT_RX.search(chunk):
        extra["dns_from_input"] = True
    if proto == "syslog":
        tr = extra.get("transport")
        if (tr in (None, "udp") or "udp" in chunk.lower() or "SyslogUdp" in chunk) and AUDIT_RX.search(chunk):
            extra["syslog_udp_audit"] = True
    if proto in INDUSTRIAL:
        extra["unauthenticated_industrial"] = True
        if HANDLER_RX.search(chunk) or INPUT_RX.search(chunk):
            extra["industrial_from_handler"] = True
    return extra


def _fact(rel, line, proto, target, op, via, chunk, conf="exact", extra=None, file_text=""):
    if not target or _test_path(rel):
        return None
    port = None
    if target and not str(target).startswith(("env:", "config:")) and ":" in str(target):
        p = str(target).rsplit(":", 1)[-1]
        if p.isdigit():
            port = int(p)
    scheme = None
    if extra and extra.get("scheme"):
        scheme = extra["scheme"]
    transport = _transport(proto, chunk, port, scheme)
    if extra and extra.get("transport"):
        transport = extra["transport"]
    resource, metric_h = _resource(chunk, proto)
    if extra and extra.get("resource"):
        resource = extra["resource"]
    creds = []
    if extra and extra.get("creds"):
        creds = list(extra["creds"])
    sec = _security(chunk, proto, file_text or chunk)
    if sec.get("creds"):
        creds = list({*creds, *sec["creds"]})
    lit = bool(sec.get("literal_credential") or (extra or {}).get("literal_credential"))
    tls = True if transport in ("tls",) or (proto == "otlp" and "https" in chunk.lower()) else (
        False if transport in ("udp", "tcp", "grpc", "http") and proto not in ("https",) else None
    )
    if transport == "http" and "https://" in chunk.lower():
        tls = True
    f = {
        "file": rel, "line": line, "protocol": proto, "target": target, "op": op, "via": via,
        "creds": creds, "literal_credential": lit, "tls": tls, "transport": transport,
        "plaintext": transport in ("udp", "tcp", "grpc", "http") and tls is not True,
        "confidence": "heuristic" if metric_h or conf == "heuristic" else conf,
        "address_source": "literal" if not str(target).startswith("env:") else "env",
        "heuristic": metric_h or conf == "heuristic" or str(target).startswith("env:"),
        "resource": resource, "metric_template": metric_h,
        "scheme": scheme or proto, "env_key": None,
        "snmp_version": sec.get("snmp_version"),
        "snmp_v1_v2c": sec.get("snmp_v1_v2c"),
        "snmp_community_literal": sec.get("snmp_community_literal"),
        "snmp_v3_user": sec.get("snmp_v3_user"),
        "dns_from_input": sec.get("dns_from_input"),
        "syslog_udp_audit": sec.get("syslog_udp_audit"),
        "unauthenticated_industrial": sec.get("unauthenticated_industrial"),
        "industrial_from_handler": sec.get("industrial_from_handler"),
    }
    if extra:
        f.update({k: v for k, v in extra.items() if v is not None or k in extra})
        if extra.get("creds"):
            f["creds"] = list({*(f.get("creds") or []), *extra["creds"]})
    if f.get("heuristic") and f["confidence"] == "exact" and str(target).startswith("env:"):
        f["confidence"] = "heuristic"
    return f


def _add(facts, rel, text, pos, proto, via, chunk=None, conf="exact", extra=None, default_op=None):
    chunk = chunk if chunk is not None else _fn_chunk(text, pos)
    target, _port, src, ek, scheme = _host_port(chunk, proto)
    if not target:
        # DNS query of a literal name with the system resolver
        if proto == "dns":
            dm = DNS_QUERY.search(chunk)
            if dm and _looks_host(dm.group(1)):
                target = target_of(dm.group(1).lower(), DEFAULT_PORT["dns"])
                src, ek = "literal", None
        if not target:
            return
    op = default_op or _op(chunk, proto)
    extra = dict(extra or {})
    extra.setdefault("address_source", src)
    extra.setdefault("env_key", ek)
    if scheme:
        extra.setdefault("scheme", scheme)
    if src == "env":
        conf = "heuristic" if conf == "exact" else conf
    f = _fact(rel, _line_at(text, pos), proto, target, op, via, chunk, conf=conf, extra=extra, file_text=text)
    if f:
        facts.append(f)


def _inbound_only(rel: str, text: str) -> bool:
    if INBOUND.search(text) and not CLIENTISH.search(text):
        return True
    return False


# ---------------------------------------------------------------- per-language scans
def _scan_python(rel: str, text: str) -> list:
    facts: list = []
    if re.search(r"dns\.resolver|dnspython|dns\.query|import dns\b", text):
        for m in re.finditer(r"dns\.resolver\.(?:resolve|query)\s*\(|Resolver\s*\(|nameservers\s*=", text):
            _add(facts, rel, text, m.start(), "dns", "dnspython", default_op="query")
        if not any(f["protocol"] == "dns" for f in facts):
            for m in DNS_QUERY.finditer(text):
                _add(facts, rel, text, m.start(), "dns", "dnspython", default_op="query")
    if re.search(r"\bdns\.lookup\b|socket\.gethostbyname|getaddrinfo", text):
        for m in re.finditer(r"dns\.lookup\s*\(|gethostbyname\s*\(|getaddrinfo\s*\(", text):
            _add(facts, rel, text, m.start(), "dns", "python-dns", default_op="query")
    if re.search(r"pysnmp|easysnmp|CommunityData|UdpTransportTarget|SnmpEngine", text):
        via = "easysnmp" if "easysnmp" in text else "pysnmp"
        for m in re.finditer(
            r"CommunityData\s*\(|UdpTransportTarget\s*\(|getCmd\s*\(|nextCmd\s*\(|setCmd\s*\(|"
            r"Session\s*\(|snmp_get|snmp_walk",
            text,
        ):
            op = "walk" if re.search(r"walk|nextCmd", text[m.start(): m.start() + 40], re.I) else (
                "set" if "setCmd" in text[m.start(): m.start() + 20] else "get")
            _add(facts, rel, text, m.start(), "snmp", via, default_op=op)
    if re.search(r"SysLogHandler|logging\.handlers", text):
        for m in re.finditer(r"SysLogHandler\s*\(", text):
            extra = {}
            chunk = _fn_chunk(text, m.start())
            if re.search(r"SOCK_STREAM|TCP", chunk):
                extra["transport"] = "tcp"
            _add(facts, rel, text, m.start(), "syslog", "SysLogHandler", extra=extra, default_op="emit")
    if re.search(r"\bstatsd\b|datadog|DogStatsd|dogstatsd", text, re.I):
        via = "datadog" if re.search(r"datadog|DogStatsd|dogstatsd", text, re.I) else "statsd"
        for m in re.finditer(r"StatsClient\s*\(|DogStatsd\s*\(|initialize\s*\(|statsd\.", text):
            _add(facts, rel, text, m.start(), "statsd", via, default_op="metric")
        if not any(f["protocol"] == "statsd" for f in facts):
            _add(facts, rel, text, 0, "statsd", via, chunk=text, default_op="metric")
    if re.search(r"opentelemetry|OTLPSpanExporter|OTLPMetricExporter|OTLPLogExporter", text):
        for m in re.finditer(
            r"OTLP(?:Span|Metric|Log)Exporter\s*\(|OTLPExporter\s*\(|endpoint\s*=",
            text,
        ):
            extra = {}
            chunk = _fn_chunk(text, m.start())
            if re.search(r"http|4318", chunk, re.I):
                extra["transport"] = "http"
            _add(facts, rel, text, m.start(), "otlp", "opentelemetry", extra=extra, default_op="export")
        if not any(f["protocol"] == "otlp" for f in facts) and re.search(r"OTEL_EXPORTER_OTLP", text):
            _add(facts, rel, text, 0, "otlp", "opentelemetry", chunk=text, default_op="export")
    if re.search(r"graypy|GELF", text):
        for m in re.finditer(r"GELF(?:UDP|TCP)?Handler\s*\(|graypy\.", text):
            extra = {"transport": "tcp"} if "TCP" in text[m.start(): m.start() + 20] else {}
            _add(facts, rel, text, m.start(), "gelf", "graypy", extra=extra, default_op="emit")
    if re.search(r"fluent\.sender|FluentSender|fluentd", text, re.I):
        for m in re.finditer(r"FluentSender\s*\(|fluent\.sender", text):
            _add(facts, rel, text, m.start(), "fluentd", "fluent-logger", default_op="emit")
    if re.search(r"ntplib|NTPClient", text):
        for m in re.finditer(r"NTPClient\s*\(|\.request\s*\(", text):
            _add(facts, rel, text, m.start(), "ntp", "ntplib", default_op="sync")
    if re.search(r"pymodbus|ModbusTcpClient|ModbusUdpClient", text):
        for m in re.finditer(r"ModbusTcpClient\s*\(|ModbusUdpClient\s*\(|read_holding_registers|write_register", text):
            extra = {"transport": "udp"} if "Udp" in text[m.start(): m.start() + 24] else {}
            op = "write" if "write" in text[m.start(): m.start() + 30] else "read"
            _add(facts, rel, text, m.start(), "modbus", "pymodbus", extra=extra, default_op=op)
    if re.search(r"asyncua|opcua|opc\.tcp", text, re.I):
        for m in re.finditer(r"(?:OpcClient|opcua\.Client|asyncua\.Client)\s*\(|opc\.tcp://|from asyncua import Client", text):
            _add(facts, rel, text, m.start(), "opcua", "asyncua", default_op="read")
        if not any(f["protocol"] == "opcua" for f in facts):
            for m in re.finditer(r"\bClient\s*\(\s*['\"]opc\.tcp://", text):
                _add(facts, rel, text, m.start(), "opcua", "asyncua", default_op="read")
    if re.search(r"\bBAC0\b|bacpypes", text):
        for m in re.finditer(r"BAC0\.connect|BAC0\.lite|bacpypes", text):
            _add(facts, rel, text, m.start(), "bacnet", "BAC0", default_op="read")
    if re.search(r"slixmpp|sleekxmpp", text):
        for m in re.finditer(r"ClientXMPP\s*\(|slixmpp\.|sleekxmpp\.", text):
            _add(facts, rel, text, m.start(), "xmpp", "slixmpp", default_op="connect")
    if re.search(r"irc\.client|IRCClient|import irc\b", text):
        for m in re.finditer(r"irc\.client|\.connect\s*\(\s*['\"]irc\.|connect\s*\(\s*['\"][^'\"]+['\"]\s*,\s*6667", text):
            _add(facts, rel, text, m.start(), "irc", "irc", default_op="connect")
    if re.search(r"pushgateway|push_to_gateway", text, re.I):
        for m in re.finditer(r"push_to_gateway\s*\(|pushgateway", text, re.I):
            _add(facts, rel, text, m.start(), "http", "prometheus-pushgateway", default_op="push")
    return facts


def _scan_js(rel: str, text: str) -> list:
    facts: list = []
    if re.search(r"dns\.promises|dns\.Resolver|require\(['\"](?:node:)?dns|from ['\"](?:node:)?dns", text):
        for m in re.finditer(
            r"dns\.promises|new\s+(?:dns\.)?Resolver|setServers\s*\(|\.resolve(?:4|6|Mx|Txt|Srv)?\s*\(|dns\.lookup",
            text,
        ):
            _add(facts, rel, text, m.start(), "dns", "dns.promises", default_op="query")
    if re.search(r"net-snmp|snmp\.createSession|snmp\.createV3Session", text):
        for m in re.finditer(r"createSession\s*\(|createV3Session\s*\(|session\.(?:get|walk|set)", text):
            op = "walk" if "walk" in text[m.start(): m.start() + 40] else (
                "set" if ".set" in text[m.start(): m.start() + 20] else "get")
            extra = {"snmp_version": "v3"} if "V3" in text[m.start(): m.start() + 24] else {}
            _add(facts, rel, text, m.start(), "snmp", "net-snmp", extra=extra, default_op=op)
    if re.search(r"winston-syslog|Syslog", text):
        for m in re.finditer(r"winston\.transports\.Syslog|new\s+Syslog\s*\(|winston-syslog", text):
            extra = {}
            chunk = _fn_chunk(text, m.start())
            if re.search(r"tcp|protocol:\s*['\"]tcp", chunk, re.I):
                extra["transport"] = "tcp"
            _add(facts, rel, text, m.start(), "syslog", "winston-syslog", extra=extra, default_op="emit")
    if re.search(r"hot-shots|node-statsd|statsd-client|StatsD", text):
        via = "hot-shots" if "hot-shots" in text else "statsd"
        for m in re.finditer(r"new\s+StatsD\s*\(|hot-shots|StatsD\s*\(", text):
            _add(facts, rel, text, m.start(), "statsd", via, default_op="metric")
    if re.search(r"@opentelemetry/exporter|OTLPTraceExporter|OTLPMetricExporter", text):
        for m in re.finditer(r"OTLP(?:Trace|Metric|Log)Exporter\s*\(|url\s*:", text):
            extra = {}
            chunk = _fn_chunk(text, m.start())
            if re.search(r"http|4318|exporter-trace-otlp-http", chunk + text[:200], re.I):
                extra["transport"] = "http"
            _add(facts, rel, text, m.start(), "otlp", "opentelemetry", extra=extra, default_op="export")
    if re.search(r"gelf|graylog", text, re.I):
        for m in re.finditer(r"gelf|Gelf|graylog", text, re.I):
            _add(facts, rel, text, m.start(), "gelf", "gelf", default_op="emit")
            break
    if re.search(r"fluent-logger|fluentd", text, re.I):
        for m in re.finditer(r"fluent-logger|createFluentSender|FluentSender", text):
            _add(facts, rel, text, m.start(), "fluentd", "fluent-logger", default_op="emit")
    if re.search(r"node-opcua|OPCUAClient|opc\.tcp", text):
        for m in re.finditer(r"OPCUAClient|connect\s*\(\s*['\"]opc\.tcp|opc\.tcp://", text):
            _add(facts, rel, text, m.start(), "opcua", "node-opcua", default_op="read")
    if re.search(r"modbus-serial|ModbusRTU", text):
        for m in re.finditer(r"connectTCP\s*\(|connectRTU|readHoldingRegisters|writeRegister", text):
            op = "write" if "write" in text[m.start(): m.start() + 30] else "read"
            _add(facts, rel, text, m.start(), "modbus", "modbus-serial", default_op=op)
    if re.search(r"@xmpp/client|xmpp\.js|createClient.*xmpp", text):
        for m in re.finditer(r"service\s*:|xmpp://|@xmpp/client", text):
            _add(facts, rel, text, m.start(), "xmpp", "@xmpp/client", default_op="connect")
    if re.search(r"JsSIP|SIP\.js|jssip|sip\.js", text):
        via = "JsSIP" if re.search(r"JsSIP|jssip", text) else "SIP.js"
        for m in re.finditer(r"new\s+(?:JsSIP\.)?UA\s*\(|SIP\.UA|WebSocketInterface|uri\s*:", text):
            _add(facts, rel, text, m.start(), "sip", via, default_op="register")
    if re.search(r"\birc\b|irc-framework", text):
        for m in re.finditer(r"irc\.Client|new\s+irc\.Client\s*\(|irc-framework", text):
            _add(facts, rel, text, m.start(), "irc", "irc", default_op="connect")
    if re.search(r"ntp-client|ntpClient|getNetworkTime", text):
        for m in re.finditer(r"getNetworkTime\s*\(|ntp-client|ntpClient", text):
            _add(facts, rel, text, m.start(), "ntp", "ntp-client", default_op="sync")
    if re.search(r"node-bacnet|bacnet\s*\(", text):
        for m in re.finditer(r"node-bacnet|bacnet\s*\(", text):
            _add(facts, rel, text, m.start(), "bacnet", "node-bacnet", default_op="read")
    if re.search(r"pushgateway|Pushgateway", text):
        for m in re.finditer(r"Pushgateway|pushgateway", text):
            _add(facts, rel, text, m.start(), "http", "prometheus-pushgateway", default_op="push")
    return facts


def _scan_php(rel: str, text: str) -> list:
    facts: list = []
    if re.search(r"dns_get_record|checkdnsrr|dns_check_record|getmxrr", text):
        for m in re.finditer(r"dns_get_record\s*\(|checkdnsrr\s*\(|dns_check_record\s*\(|getmxrr\s*\(", text):
            _add(facts, rel, text, m.start(), "dns", "php-dns", default_op="query")
    if re.search(r"\bsnmp(?:get|walk|set|2_get|2_walk|3_get)\b|ext-snmp", text):
        for m in re.finditer(r"\bsnmp(?:get|walk|set|2_get|2_walk|3_get|getnext)\s*\(", text):
            op = "walk" if "walk" in m.group(0) else "set" if "set" in m.group(0) else "get"
            extra = {"snmp_version": "v3"} if "snmp3" in m.group(0) else {}
            _add(facts, rel, text, m.start(), "snmp", "ext-snmp", extra=extra, default_op=op)
    if CLI_SNMP.search(text):
        for m in CLI_SNMP.finditer(text):
            op = "walk" if "walk" in m.group(1).lower() else "set" if "set" in m.group(1).lower() else "get"
            _add(facts, rel, text, m.start(), "snmp", "net-snmp-cli", default_op=op)
    if CLI_DNS.search(text):
        for m in CLI_DNS.finditer(text):
            _add(facts, rel, text, m.start(), "dns", m.group(1).lower(), default_op="query")
    if re.search(r"SyslogUdpHandler|SyslogHandler|Monolog", text):
        for m in re.finditer(r"SyslogUdpHandler\s*\(|SyslogHandler\s*\(", text):
            extra = {"transport": "udp"} if "Udp" in m.group(0) else {}
            _add(facts, rel, text, m.start(), "syslog", "monolog", extra=extra, default_op="emit")
    if re.search(r"GelfHandler|Gelf", text):
        for m in re.finditer(r"GelfHandler\s*\(|UdpTransport\s*\(|TcpTransport\s*\(", text):
            extra = {"transport": "tcp"} if "Tcp" in m.group(0) else {"transport": "udp"}
            _add(facts, rel, text, m.start(), "gelf", "monolog-gelf", extra=extra, default_op="emit")
    if re.search(r"League\\StatsD|StatsD\\\\Client|league/statsd", text):
        for m in re.finditer(r"configure\s*\(|increment\s*\(|League\\StatsD\\Client|new\s+StatsD", text):
            _add(facts, rel, text, m.start(), "statsd", "league/statsd", default_op="metric")
    if re.search(r"logging\.php|SyslogUdpHandler", text) and "logging.php" in rel:
        pass
    return facts


def _scan_rust(rel: str, text: str) -> list:
    facts: list = []
    if re.search(r"hickory.resolver|trust_dns|Resolver", text):
        for m in re.finditer(r"TokioAsyncResolver|hickory_resolver|lookup_ip|Resolver::", text):
            _add(facts, rel, text, m.start(), "dns", "hickory-resolver", default_op="query")
    if re.search(r"\bsnmp\b|csnmp|SyncSession|AsyncSession", text):
        via = "csnmp" if "csnmp" in text else "snmp"
        for m in re.finditer(r"SyncSession::new|AsyncSession|snmp::|csnmp::", text):
            _add(facts, rel, text, m.start(), "snmp", via, default_op="get")
    if re.search(r"\bsyslog\b", text) and re.search(r"syslog(?:Host|_host)|udp://|tcp://|[A-Za-z0-9.-]+\.example", text):
        for m in re.finditer(r"syslog::|unix_socket|Formatter3164", text):
            _add(facts, rel, text, m.start(), "syslog", "syslog", default_op="emit")
            break
    if re.search(r"cadence|StatsdClient", text):
        for m in re.finditer(r"UdpMetricSink::from|StatsdClient::from_sink|cadence::", text):
            _add(facts, rel, text, m.start(), "statsd", "cadence", default_op="metric")
    if re.search(r"opentelemetry.otlp|opentelemetry_otlp", text):
        for m in re.finditer(r"opentelemetry.otlp|with_endpoint|SpanExporter", text):
            extra = {}
            if re.search(r"HttpExporter|http", text, re.I):
                extra["transport"] = "http"
            _add(facts, rel, text, m.start(), "otlp", "opentelemetry-otlp", extra=extra, default_op="export")
    if re.search(r"tokio.modbus|tokio_modbus", text):
        for m in re.finditer(r"tcp::connect|tokio_modbus|read_holding", text):
            _add(facts, rel, text, m.start(), "modbus", "tokio-modbus", default_op="read")
    if re.search(r"\bopcua\b|opc\.tcp", text):
        for m in re.finditer(r"opcua::|ClientBuilder|opc\.tcp://", text):
            _add(facts, rel, text, m.start(), "opcua", "opcua", default_op="read")
    return facts


def _scan_java(rel: str, text: str) -> list:
    facts: list = []
    if re.search(r"org\.xbill\.DNS|dnsjava|SimpleResolver|Lookup\s*\(", text):
        for m in re.finditer(r"new\s+Lookup\s*\(|SimpleResolver\s*\(|org\.xbill\.DNS", text):
            _add(facts, rel, text, m.start(), "dns", "dnsjava", default_op="query")
    if re.search(r"SNMP4J|org\.snmp4j|CommunityTarget|UdpAddress", text):
        for m in re.finditer(r"setAddress|CommunityTarget|UdpAddress|Snmp\s*\(|snmp\.get|snmp\.send", text):
            _add(facts, rel, text, m.start(), "snmp", "SNMP4J", default_op="get")
    if re.search(r"SyslogAppender|SyslogStart|logging.Syslog", text):
        for m in re.finditer(r"SyslogAppender|syslogHost|SyslogStart", text):
            _add(facts, rel, text, m.start(), "syslog", "logback-syslog", default_op="emit")
    if re.search(r"NonBlockingStatsDClient|java-dogstatsd|StatsDClient", text):
        for m in re.finditer(r"NonBlockingStatsDClient|StatsDClient", text):
            _add(facts, rel, text, m.start(), "statsd", "java-dogstatsd-client", default_op="metric")
    if re.search(r"opentelemetry|OtlpGrpc|OtlpHttp", text):
        for m in re.finditer(r"OtlpGrpc\w*Exporter|OtlpHttp\w*Exporter|setEndpoint", text):
            extra = {"transport": "http"} if "Http" in text[m.start(): m.start() + 30] else {}
            _add(facts, rel, text, m.start(), "otlp", "opentelemetry-java", extra=extra, default_op="export")
    if re.search(r"j2mod|ModbusTCP|ModbusTcpMaster|de\.re\.easymodbus", text):
        for m in re.finditer(r"ModbusTcpMaster|TCPMasterConnection|ModbusTCPTransaction", text):
            _add(facts, rel, text, m.start(), "modbus", "j2mod", default_op="read")
    if re.search(r"OpcUaClient|Eclipse Milo|org\.eclipse\.milo", text):
        for m in re.finditer(r"OpcUaClient\.create|OpcUaClient", text):
            _add(facts, rel, text, m.start(), "opcua", "eclipse-milo", default_op="read")
    return facts


def _scan_c_swift_dart(rel: str, text: str) -> list:
    facts: list = []
    lang_via = {
        ".c": "c", ".h": "c", ".cc": "cpp", ".cpp": "cpp", ".hpp": "cpp",
        ".swift": "swift", ".dart": "dart",
    }
    via_lang = lang_via.get(os.path.splitext(rel)[1].lower(), "c")
    if re.search(r"ares_get|c-ares|ares_init", text):
        for m in re.finditer(r"ares_gethostbyname|ares_query|ares_search", text):
            _add(facts, rel, text, m.start(), "dns", "c-ares", default_op="query")
    if re.search(r"snmp_open|snmp_get|net-snmp|dart_snmp|Snmp\.createSession", text):
        via = "dart_snmp" if "dart_snmp" in text or via_lang == "dart" else "net-snmp"
        snmp_rx = r"Snmp\.createSession|session\.get\s*\(" if via_lang == "dart" else (
            r"snmp_open|snmp_get|snmp_walk")
        for m in re.finditer(snmp_rx, text):
            _add(facts, rel, text, m.start(), "snmp", via, default_op="get")
    if re.search(r"\bsyslog\s*\(|openlog\s*\(", text) and LIT_HOST.search(text):
        # Local syslog(3) with no remote collector is an OS service, not an external system.
        remote = re.search(r"syslog(?:Host|_host)|udp://|tcp://", text, re.I)
        if remote:
            for m in re.finditer(r"\bsyslog\s*\(|openlog\s*\(", text):
                _add(facts, rel, text, m.start(), "syslog", "syslog(3)", default_op="emit")
    if re.search(r"UA_Client|open62541", text):
        for m in re.finditer(r"UA_Client_new|UA_Client_connect|opc\.tcp://", text):
            _add(facts, rel, text, m.start(), "opcua", "open62541", default_op="read")
    if re.search(r"modbus_new_tcp|libmodbus|modbus_client|ModbusClientTcp", text):
        via = "modbus_client" if via_lang == "dart" or "modbus_client" in text else "libmodbus"
        modbus_rx = r"ModbusClientTcp\s*\(|ModbusClient\s*\(" if via_lang == "dart" else (
            r"modbus_new_tcp|modbus_read_registers")
        for m in re.finditer(modbus_rx, text):
            _add(facts, rel, text, m.start(), "modbus", via, default_op="read")
    if via_lang == "swift" and re.search(r"Otlp|OpenTelemetry|swift-otel", text, re.I):
        for m in re.finditer(r"Otlp\w*|OtlpTraceExporter|swift-otel", text, re.I):
            before = len(facts)
            _add(facts, rel, text, m.start(), "otlp", "swift-otel", default_op="export")
            if len(facts) > before:
                break
    return facts


def _scan_shell(rel: str, text: str) -> list:
    facts: list = []
    if CLI_SNMP.search(text):
        for m in CLI_SNMP.finditer(text):
            op = "walk" if "walk" in m.group(1).lower() else "set" if "set" in m.group(1).lower() else "get"
            line_start = text.rfind("\n", 0, m.start()) + 1
            line_end = text.find("\n", m.start())
            chunk = text[line_start: line_end if line_end != -1 else m.start() + 240]
            extra = {}
            if re.search(r"-v\s*2c|-v2c", chunk):
                extra["snmp_version"] = "v2c"
            if re.search(r"-v\s*1\b", chunk):
                extra["snmp_version"] = "v1"
            if re.search(r"-v\s*3\b", chunk):
                extra["snmp_version"] = "v3"
            cm = re.search(r"""-c\s+['\"]?([^\s'\"]+)""", chunk)
            if cm and extra.get("snmp_version") != "v3":
                extra["literal_credential"] = True
                extra["snmp_community_literal"] = True
                extra["snmp_v1_v2c"] = True
            # host is often the last non-flag token before the OID
            hm = re.search(
                r"(?:snmpget|snmpwalk|snmpset|snmpgetnext|snmpbulkwalk)\s+(?:-\S+(?:\s+\S+)?\s+)*"
                r"((?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}|(?:\d{1,3}\.){3}\d{1,3})",
                chunk, re.I,
            )
            if hm and _looks_host(hm.group(1)):
                extra["address_source"] = "literal"
                f = _fact(rel, _line_at(text, m.start()), "snmp",
                          target_of(hm.group(1).lower(), 161), op, "net-snmp-cli", chunk,
                          extra=extra, file_text=text)
                if f:
                    facts.append(f)
                    continue
            _add(facts, rel, text, m.start(), "snmp", "net-snmp-cli", chunk=chunk, extra=extra, default_op=op)
    if CLI_DNS.search(text):
        for m in CLI_DNS.finditer(text):
            line_start = text.rfind("\n", 0, m.start()) + 1
            line_end = text.find("\n", m.start())
            chunk = text[line_start: line_end if line_end != -1 else m.start() + 200]
            hm = re.search(r"@((?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}|(?:\d{1,3}\.){3}\d{1,3})", chunk)
            extra = {}
            if hm and _looks_host(hm.group(1)):
                f = _fact(rel, _line_at(text, m.start()), "dns",
                          target_of(hm.group(1).lower(), 53), "query", m.group(1).lower(), chunk,
                          extra=extra, file_text=text)
                if f:
                    facts.append(f)
                    continue
            _add(facts, rel, text, m.start(), "dns", m.group(1).lower(), chunk=chunk, default_op="query")
    return facts


def _scan_config(rel: str, text: str) -> list:
    facts: list = []
    name = os.path.basename(rel)
    # logging.yaml SysLogHandler
    if name in ("logging.yaml", "logging.yml") or (
            name.endswith((".yaml", ".yml")) and "SysLogHandler" in text):
        for m in re.finditer(r"SysLogHandler|address\s*:", text):
            extra = {}
            if re.search(r"SOCK_STREAM|tcp", text, re.I):
                extra["transport"] = "tcp"
            am = re.search(r"address\s*:\s*\[\s*([A-Za-z0-9._-]+)\s*,\s*(\d+)", text)
            chunk = am.group(0) if am else text
            _add(facts, rel, text, am.start() if am else m.start(), "syslog", "logging.yaml",
                 chunk=chunk, extra=extra, default_op="emit")
            break
        if "GELF" in text or "graypy" in text:
            _add(facts, rel, text, 0, "gelf", "logging.yaml", chunk=text, default_op="emit")
    if name in ("logback.xml", "logback-spring.xml", "log4j2.xml", "log4j2-spring.xml") or (
            name.endswith(".xml") and re.search(r"SyslogAppender|syslogHost", text)):
        hm = re.search(r"<syslogHost>\s*([^<]+)\s*</syslogHost>|syslogHost\s*=\s*['\"]([^'\"]+)", text, re.I)
        pm = re.search(r"<port>\s*(\d+)\s*</port>|port\s*=\s*['\"]?(\d+)", text, re.I)
        host = None
        if hm:
            host = (hm.group(1) or hm.group(2) or "").strip()
        port = 514
        if pm:
            port = int(pm.group(1) or pm.group(2))
        extra = {}
        if re.search(r"ssl|tls", text, re.I) or port == 6514:
            extra["transport"] = "tls"
        elif re.search(r"protocol\s*=\s*['\"]TCP|tcp", text, re.I):
            extra["transport"] = "tcp"
        if host and _looks_host(host):
            f = _fact(rel, 1, "syslog", target_of(host.lower(), port), "emit", name, text,
                      extra=extra, file_text=text)
            if f:
                facts.append(f)
        else:
            _add(facts, rel, text, 0, "syslog", name, chunk=text, extra=extra, default_op="emit")
    if name == "logging.php" or rel.endswith("config/logging.php"):
        if re.search(r"SyslogUdpHandler|syslog", text, re.I):
            extra = {"transport": "udp"} if "SyslogUdp" in text or "udp" in text.lower() else {}
            sm = re.search(r"SyslogUdpHandler[\s\S]{0,400}?['\"]host['\"]\s*=>\s*['\"]([^'\"]+)['\"]", text)
            chunk = sm.group(0) if sm else text
            _add(facts, rel, text, sm.start() if sm else 0, "syslog", "config/logging.php",
                 chunk=chunk, extra=extra, default_op="emit")
        if re.search(r"GelfHandler|gelf", text, re.I):
            gm = re.search(r"GelfHandler[\s\S]{0,400}?UdpTransport\s*\(\s*['\"]([^'\"]+)['\"]", text)
            chunk = gm.group(0) if gm else text
            _add(facts, rel, text, gm.start() if gm else 0, "gelf", "config/logging.php",
                 chunk=chunk, default_op="emit")
    # env example keys
    if name.startswith(".env"):
        for key, proto, via in (
            *[(k, "otlp", "otel-env") for k in OTEL_KEYS],
            *[(k, "statsd", "statsd-env") for k in STATSD_KEYS],
            *[(k, "syslog", "syslog-env") for k in SYSLOG_KEYS],
            *[(k, "snmp", "snmp-env") for k in SNMP_KEYS],
            *[(k, "ntp", "ntp-env") for k in NTP_KEYS],
            *[(k, "modbus", "modbus-env") for k in MODBUS_KEYS],
            *[(k, "opcua", "opcua-env") for k in OPCUA_KEYS],
            *[(k, "dns", "dns-env") for k in DNS_KEYS],
        ):
            m = re.search(rf"^{key}\s*=\s*(.+)$", text, re.M)
            if not m:
                continue
            raw = m.group(1).strip().strip("'\"")
            if not raw or raw.startswith("#"):
                continue
            extra = {"address_source": "env-example", "env_key": key}
            if "://" in raw:
                host, port, scheme = _http_target(raw)
                if host:
                    extra["scheme"] = scheme
                    if proto == "otlp":
                        extra["transport"] = "http" if (port == 4318 or scheme in ("http", "https")) else "grpc"
                    f = _fact(rel, _line_at(text, m.start()), proto, target_of(host, port or DEFAULT_PORT.get(proto)),
                              _op("", proto), via, raw, conf="resolved", extra=extra, file_text=text)
                    if f:
                        facts.append(f)
                    continue
            host = raw.split(":")[0]
            port = DEFAULT_PORT.get(proto)
            if ":" in raw and raw.rsplit(":", 1)[-1].isdigit():
                port = int(raw.rsplit(":", 1)[-1])
            if _looks_host(host):
                f = _fact(rel, _line_at(text, m.start()), proto, target_of(host.lower(), port),
                          _op("", proto), via, raw, conf="resolved", extra=extra, file_text=text)
                if f:
                    facts.append(f)
    # Spring / generic properties
    if name in ("application.properties", "application.yml", "application.yaml"):
        if re.search(r"otel|opentelemetry", text, re.I):
            _add(facts, rel, text, 0, "otlp", "spring-otel", chunk=text, default_op="export")
        if re.search(r"statsd|dogstatsd", text, re.I):
            _add(facts, rel, text, 0, "statsd", "spring-statsd", chunk=text, default_op="metric")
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
    elif ext in (".dart", ".swift", ".c", ".h", ".cc", ".cpp", ".hpp"):
        facts += _scan_c_swift_dart(rel, text)
    elif ext in (".sh", ".bash", ".zsh"):
        facts += _scan_shell(rel, text)
    if name in CONFIG_NAMES or ext in CONFIG_EXTS or name.startswith(".env") or name.endswith(".xml"):
        facts += _scan_config(rel, text)
    # subprocess / Process CLI in any language
    if ext not in (".sh", ".bash", ".zsh") and (CLI_SNMP.search(text) or CLI_DNS.search(text)):
        facts += _scan_shell(rel, text)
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
            special = fn in CONFIG_NAMES or fn.startswith(".env") or ext in CONFIG_EXTS or fn.endswith(".xml")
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


def _merge(n, f):
    if f.get("transport"):
        prev = n.attrs.get("transport")
        # keep a more specific transport (tls / grpc / http) over a default udp/tcp
        rank = {"udp": 0, "tcp": 1, "http": 2, "grpc": 3, "tls": 4}
        if prev is None or rank.get(f["transport"], 0) >= rank.get(prev, 0):
            n.attrs["transport"] = f["transport"]
    if f.get("tls") is True:
        n.attrs["tls"] = True
        n.attrs.pop("plaintext", None)
    elif f.get("tls") is False and n.attrs.get("tls") is not True:
        n.attrs["tls"] = False
    if f.get("plaintext") and n.attrs.get("tls") is not True:
        n.attrs["plaintext"] = True
    for k in ("snmp_version", "snmp_v1_v2c", "snmp_community_literal", "snmp_v3_user",
              "dns_from_input", "syslog_udp_audit", "unauthenticated_industrial",
              "industrial_from_handler", "metric_template", "resource"):
        if f.get(k):
            n.attrs[k] = f[k]
    if f.get("literal_credential"):
        n.attrs["credential_literal"] = True
        if n.attrs.get("credential_source") != "env":
            n.attrs["credential_source"] = "literal"
            n.attrs["credential_at"] = f"{f['file']}:{f['line']}"
    if f.get("heuristic"):
        n.attrs["heuristic"] = True
    if f.get("library") or f.get("via"):
        n.attrs.setdefault("library", f.get("via"))


def _resolve_env(f, ex):
    target = f.get("target")
    conf = f["confidence"]
    addr_src = f.get("address_source") or "literal"
    env_key = f.get("env_key")
    if isinstance(target, str) and target.startswith("env:"):
        env_key = env_key or target[4:]
        sample = ex.get(env_key)
        if sample and sample[0]:
            raw = str(sample[0])
            if "://" in raw:
                host, port, scheme = _http_target(raw)
                if host:
                    target = target_of(host, port or DEFAULT_PORT.get(f["protocol"]))
                    addr_src = "env-example"
                    conf = "resolved" if conf in ("exact", "heuristic") else conf
                    if scheme:
                        f["scheme"] = scheme
            elif _looks_host(raw.split(":")[0]):
                host = raw.split(":")[0].lower()
                port = DEFAULT_PORT.get(f["protocol"])
                if ":" in raw and raw.rsplit(":", 1)[-1].isdigit():
                    port = int(raw.rsplit(":", 1)[-1])
                target = target_of(host, port)
                addr_src = "env-example"
                conf = "resolved" if conf in ("exact", "heuristic") else conf
        else:
            f["heuristic"] = True
            conf = "heuristic"
    return target, conf, addr_src, env_key


def attach_net(builder, root, node, cred, st) -> None:
    root = Path(root)
    try:
        facts = collect(root)
    except OSError:
        return
    ex = read_env_example(root)
    for f in facts:
        target, conf, addr_src, env_key = _resolve_env(f, ex)
        if not target:
            continue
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
            "scheme": f.get("scheme") or f["protocol"], "transport": f.get("transport"),
        }
        if host:
            attrs["host"] = host
        if f.get("resource"):
            attrs["resource"] = f["resource"]
        nid = node(f["protocol"], target, attrs, conf)
        n = builder.nodes[nid]
        _merge(n, f)
        extra = {"via": f["via"], "op": f["op"], "transport": f.get("transport")}
        if f.get("resource"):
            extra["resource"] = f["resource"]
        if f.get("literal_credential"):
            extra["literal_credential"] = True
        if f.get("heuristic"):
            extra["heuristic"] = True
        for k in ("snmp_v1_v2c", "snmp_community_literal", "dns_from_input",
                  "syslog_udp_audit", "unauthenticated_industrial", "industrial_from_handler",
                  "metric_template"):
            if f.get(k):
                extra[k] = True
        if not _skip_src(builder, src):
            builder.add_edge(src, nid, "CONNECTS_TO", f["file"], f["line"], conf, **extra)
            st["connects"] = st.get("connects", 0) + 1
            st["net"] = st.get("net", 0) + 1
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

    # request handlers reach industrial / DNS nodes their handler already CONNECTS_TO
    net_ids = {n.id for n in builder.nodes.values()
               if n.kind == "external" and (n.attrs or {}).get("protocol") in (INDUSTRIAL | {"dns", "snmp"})}
    handler_nets: dict[str, set] = {}
    for e in list(builder.edges.values()):
        if e.kind == "CONNECTS_TO" and e.dst in net_ids:
            handler_nets.setdefault(e.src, set()).add(e.dst)
    for n in builder.nodes.values():
        is_route = n.kind == "route" or n.entry_kind == "http_route"
        if not is_route:
            continue
        targets = set()
        for e in builder.edges.values():
            if e.src == n.id and e.kind in ("ROUTES_TO", "HANDLED_BY", "HANDLES"):
                targets |= handler_nets.get(e.dst) or set()
        for did in targets:
            if n.id == did:
                continue
            proto = (builder.nodes[did].attrs or {}).get("protocol")
            op = "query" if proto == "dns" else "read"
            builder.add_edge(n.id, did, "CONNECTS_TO", n.file, n.line, "resolved",
                             op=op, via="request-handler")
            st["connects"] = st.get("connects", 0) + 1
            if proto in INDUSTRIAL:
                builder.nodes[did].attrs["industrial_from_handler"] = True
            if proto == "dns":
                builder.nodes[did].attrs.setdefault("dns_from_input", True)


def stamp_transport(builder) -> None:
    """Fill `transport` on every external node that does not already have one."""
    for n in builder.nodes.values():
        if n.kind != "external":
            continue
        a = n.attrs or {}
        if a.get("transport") in ("udp", "tcp", "tls", "grpc", "http"):
            continue
        n.attrs["transport"] = infer_transport(a.get("protocol"), a)
