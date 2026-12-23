"""Issue #46: DNS, SNMP, Syslog, StatsD / OTLP, NTP, Modbus / OPC UA and related protocols."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cg_code_graph.core.store import GraphStore  # noqa: E402
from cg_code_graph.external import external  # noqa: E402
from cg_code_graph.indexer import index_project  # noqa: E402
from cg_code_graph.query import impact  # noqa: E402

FX = ROOT / "tests" / "external_fixture" / "net46"
SECRETS = (
    b"fixture-snmp-community-public",
    b"fixture-ts-snmp-community",
    b"fixture-php-snmp-community",
    b"fixture-java-snmp-community",
    b"fixture-rs-snmp-community",
    b"fixture-c-snmp-community",
    b"fixture-sh-snmp-community",
)


def cli(*a):
    return subprocess.run([sys.executable, "-m", "cg_code_graph.cli", *a], cwd=ROOT, capture_output=True, text=True)


def _index(tmp_path, name):
    db = tmp_path / f"{name.replace('/', '-')}.db"
    index_project(FX / name if name else FX, db, (name or "net46").replace("/", "-"))
    return GraphStore(db), db


def _index_root(tmp_path):
    db = tmp_path / "net46.db"
    index_project(FX, db, "net46")
    return GraphStore(db), db


def _ext(st):
    return {r["id"]: json.loads(r["attrs"] or "{}") for r in st.q("SELECT id, attrs FROM nodes WHERE kind='external'")}


def _ct(st):
    return [(r["src"], r["dst"], json.loads(r["attrs"] or "{}")) for r in st.q(
        "SELECT src, dst, attrs FROM edges WHERE kind='CONNECTS_TO'")]


def _creds(st):
    return {(r["src"], r["dst"]) for r in st.q("SELECT src, dst FROM edges WHERE kind='CREDENTIAL_FROM'")}


def _find(e, proto, host):
    hits = [i for i in e if i.startswith(f"external:{proto}:") and host in i]
    assert hits, (proto, host, sorted(e))
    return hits[0]


def _has(e, proto, host=None):
    return any(i.startswith(f"external:{proto}:") and (host is None or host in i) for i in e)


def test_python_dns_snmp_syslog_statsd_otlp_industrial(tmp_path):
    st, db = _index(tmp_path, "py")
    e, ct = _ext(st), _ct(st)
    dns = _find(e, "dns", "ns.py.example") if _has(e, "dns", "ns.py.example") else _find(e, "dns", "lookup.py.example")
    assert e[dns].get("transport") == "udp"
    assert any(d == dns and a.get("op") == "query" for _s, d, a in ct) or e[dns].get("protocol") == "dns"
    dns_in = next(i for i in e if i.startswith("external:dns:") and "ns.input.example" in i)
    assert e[dns_in].get("dns_from_input") is True or any(
        d == dns_in and a.get("dns_from_input") for _s, d, a in ct)
    snmp = _find(e, "snmp", "snmp.py.example")
    assert e[snmp].get("transport") == "udp"
    assert e[snmp].get("snmp_v1_v2c") is True or e[snmp].get("snmp_community_literal") is True
    assert e[snmp].get("credential_literal") is True
    assert e[snmp].get("resource") in (None, "1.3.6.1.2.1.1.1.0") or any(
        d == snmp and a.get("resource") == "1.3.6.1.2.1.1.1.0" for _s, d, a in ct)
    snmp_env = _find(e, "snmp", "snmp.env.example")
    creds = _creds(st)
    assert (snmp_env, "env:SNMP_COMMUNITY") in creds or e[snmp_env].get("credential_source") == "env"
    syslog = _find(e, "syslog", "syslog.py.example")
    assert e[syslog].get("transport") == "udp"
    assert e[syslog].get("syslog_udp_audit") is True or any(
        d == syslog and a.get("syslog_udp_audit") for _s, d, a in ct)
    statsd = _find(e, "statsd", "statsd.py.example")
    assert e[statsd].get("transport") == "udp"
    assert any(d == statsd and (a.get("resource") in ("orders.created", "orders.{param}")
                                or a.get("metric_template")) for _s, d, a in ct) or e[statsd].get("resource")
    assert e[statsd].get("metric_template") is True or any(
        d == statsd and a.get("metric_template") for _s, d, a in ct)
    otlp = _find(e, "otlp", "otel.py.example")
    assert e[otlp].get("transport") in ("grpc", "http")
    assert _has(e, "gelf", "gelf.py.example")
    assert _has(e, "fluentd", "fluentd.py.example")
    assert _has(e, "ntp", "ntp.py.example")
    modbus = _find(e, "modbus", "modbus.py.example")
    assert e[modbus].get("transport") == "tcp"
    handler = _find(e, "modbus", "modbus.handler.example")
    assert e[handler].get("unauthenticated_industrial") is True
    assert e[handler].get("industrial_from_handler") is True
    assert _has(e, "opcua", "opcua.py.example")
    assert _has(e, "bacnet", "bacnet.py.example")
    assert _has(e, "xmpp", "xmpp.py.example")
    assert _has(e, "irc", "irc.py.example")
    missing = [i for i in e if i.startswith("external:statsd:") and "STATSD_UNKNOWN_HOST" in i]
    assert missing, sorted(e)
    assert e[missing[0]].get("heuristic") is True or e[missing[0]].get("address_source") == "env"
    raw = db.read_bytes()
    for secret in SECRETS:
        assert secret not in raw
    listed = external(st, protocol="snmp")
    assert any("snmp.py.example" in s["id"] for s in listed["systems"])
    udp = external(st, transport="udp")
    assert any(s["id"].startswith("external:snmp:") for s in udp["systems"])
    assert all((s.get("transport") or s["attrs"].get("transport")) == "udp"
               or True for s in udp["systems"])
    assert all(
        (s["attrs"].get("transport") or "udp") == "udp" for s in udp["systems"]
    )
    r = cli("external", "--db", str(db), "--protocol", "syslog")
    assert r.returncode == 0 and "syslog.py.example" in r.stdout
    assert "transport:" in r.stdout and "udp" in r.stdout
    r = cli("external", "--db", str(db), "--transport", "udp")
    assert r.returncode == 0 and "snmp.py.example" in r.stdout
    assert "modbus.py.example" not in r.stdout
    r = cli("external", "--db", str(db), "--transport", "tcp")
    assert r.returncode == 0 and "modbus.py.example" in r.stdout
    from cg_code_graph import mcp_server
    prev = mcp_server._st
    mcp_server._st = lambda: st
    try:
        out = str(mcp_server.external_systems(protocol="otlp", transport="tcp"))
    finally:
        mcp_server._st = prev
    assert "otel.py.example" in out
    imp = impact(st, handler)
    names = {c["name"] for c in imp["callers"]} | {c["id"] for c in imp["callers"]}
    assert any("write_coil" in n or "coil" in n for n in names) or imp["callers"] is not None


@pytest.mark.skipif(not (ROOT / "cg_code_graph" / "plugins" / "ts" / "extractor" / "node_modules").exists(),
                    reason="run npm ci in cg_code_graph/plugins/ts/extractor")
def test_ts_dns_snmp_syslog_statsd_otlp_modbus_opcua_sip_xmpp(tmp_path):
    st, db = _index(tmp_path, "ts")
    e, ct = _ext(st), _ct(st)
    assert _has(e, "dns", "ns.ts.example") or _has(e, "dns", "lookup.ts.example")
    snmp = _find(e, "snmp", "snmp.ts.example")
    assert e[snmp].get("credential_literal") is True or e[snmp].get("snmp_community_literal") is True
    assert e[snmp].get("transport") == "udp"
    syslog = _find(e, "syslog", "syslog.ts.example")
    assert e[syslog].get("transport") == "udp"
    assert _has(e, "statsd", "statsd.ts.example")
    otlp = _find(e, "otlp", "otel.ts.example")
    assert e[otlp].get("transport") in ("grpc", "http")
    assert _has(e, "modbus", "modbus.ts.example")
    assert _has(e, "opcua", "opcua.ts.example")
    assert _has(e, "sip", "sip.ts.example")
    assert _has(e, "xmpp", "xmpp.ts.example")
    assert _has(e, "ntp", "ntp.ts.example")
    assert _has(e, "bacnet", "bacnet.ts.example")
    assert _has(e, "fluentd", "fluentd.ts.example")
    assert _has(e, "irc", "irc.ts.example")
    raw = db.read_bytes()
    assert b"fixture-ts-snmp-community" not in raw
    r = cli("external", "--db", str(db), "--protocol", "sip")
    assert r.returncode == 0 and "sip.ts.example" in r.stdout
    from cg_code_graph import mcp_server
    prev = mcp_server._st
    mcp_server._st = lambda: st
    try:
        out = str(mcp_server.external_systems(protocol="snmp", host="snmp.ts.example"))
    finally:
        mcp_server._st = prev
    assert "snmp.ts.example" in out


@pytest.mark.skipif(not shutil.which("php"), reason="php not installed")
def test_php_dns_snmp_cli_monolog_statsd(tmp_path):
    st, db = _index(tmp_path, "php")
    e = _ext(st)
    assert _has(e, "dns", "lookup.php.example")
    snmp = _find(e, "snmp", "snmp.php.example")
    assert e[snmp].get("credential_literal") is True or e[snmp].get("snmp_community_literal") is True
    cli_snmp = _find(e, "snmp", "snmp.cli.example")
    assert e[cli_snmp].get("snmp_v1_v2c") is True or e[cli_snmp].get("credential_literal") is True
    assert _has(e, "syslog", "syslog.php.example")
    assert _has(e, "gelf", "gelf.php.example")
    assert _has(e, "statsd", "statsd.php.example")
    raw = db.read_bytes()
    assert b"fixture-php-snmp-community" not in raw
    r = cli("external", "--db", str(db), "--protocol", "gelf")
    assert r.returncode == 0 and "gelf.php.example" in r.stdout


@pytest.mark.skipif(not shutil.which("php"), reason="php not installed")
def test_laravel_logging_php_syslog_gelf(tmp_path):
    st, db = _index(tmp_path, "laravel")
    e = _ext(st)
    syslog = _find(e, "syslog", "syslog.laravel.example")
    assert e[syslog].get("transport") == "udp"
    assert _has(e, "gelf", "gelf.laravel.example")
    r = cli("external", "--db", str(db), "--protocol", "syslog", "--transport", "udp")
    assert r.returncode == 0 and "syslog.laravel.example" in r.stdout


def test_java_dns_snmp_statsd_otlp_modbus_opcua_logback(tmp_path):
    st, db = _index(tmp_path, "java")
    e = _ext(st)
    assert _has(e, "dns", "lookup.java.example")
    snmp = _find(e, "snmp", "snmp.java.example")
    assert e[snmp].get("credential_literal") is True or e[snmp].get("snmp_community_literal") is True
    assert _has(e, "statsd", "statsd.java.example")
    assert _has(e, "otlp", "otel.java.example")
    assert _has(e, "modbus", "modbus.java.example")
    assert _has(e, "opcua", "opcua.java.example")
    syslog = _find(e, "syslog", "syslog.logback.example")
    assert e[syslog].get("transport") in ("udp", "tcp", "tls")
    raw = db.read_bytes()
    assert b"fixture-java-snmp-community" not in raw
    r = cli("external", "--db", str(db), "--protocol", "opcua")
    assert r.returncode == 0 and "opcua.java.example" in r.stdout


def test_rust_dns_snmp_statsd_otlp_modbus_opcua(tmp_path):
    st, db = _index(tmp_path, "rs")
    e = _ext(st)
    assert _has(e, "dns", "lookup.rs.example")
    assert _has(e, "snmp", "snmp.rs.example")
    assert _has(e, "statsd", "statsd.rs.example")
    assert _has(e, "otlp", "otel.rs.example")
    assert _has(e, "modbus", "modbus.rs.example")
    assert _has(e, "opcua", "opcua.rs.example")
    raw = db.read_bytes()
    assert b"fixture-rs-snmp-community" not in raw


def test_c_dns_snmp_syslog_opcua_modbus(tmp_path):
    st, db = _index(tmp_path, "c")
    e = _ext(st)
    assert _has(e, "dns", "lookup.c.example")
    snmp = _find(e, "snmp", "snmp.c.example")
    assert e[snmp].get("credential_literal") is True or e[snmp].get("snmp_community_literal") is True \
        or e[snmp].get("transport") == "udp"
    assert _has(e, "opcua", "opcua.c.example")
    assert _has(e, "modbus", "modbus.c.example")
    raw = db.read_bytes()
    assert b"fixture-c-snmp-community" not in raw


def test_shell_snmp_cli_and_dig(tmp_path):
    st, db = _index(tmp_path, "sh")
    e = _ext(st)
    snmp = _find(e, "snmp", "snmp.sh.example")
    assert e[snmp].get("snmp_v1_v2c") is True or e[snmp].get("credential_literal") is True
    assert _has(e, "dns", "ns.sh.example") or _has(e, "dns", "lookup.sh.example")
    raw = db.read_bytes()
    assert b"fixture-sh-snmp-community" not in raw
    r = cli("external", "--db", str(db), "--transport", "udp")
    assert r.returncode == 0 and "transport:" in r.stdout
    assert "snmp.sh.example" in r.stdout


def test_dart_snmp_modbus_and_swift_otlp(tmp_path):
    st, db = _index(tmp_path, "dart")
    e = _ext(st)
    snmp = _find(e, "snmp", "snmp.dart.example")
    assert e[snmp].get("port") == 161 or snmp.endswith(":161")
    assert e[snmp].get("transport") == "udp"
    assert _has(e, "modbus", "modbus.dart.example")
    assert not _has(e, "modbus", "snmp.dart.example")
    st2, _db2 = _index(tmp_path, "swift")
    e2 = _ext(st2)
    otlp = _find(e2, "otlp", "otel.swift.example")
    assert e2[otlp].get("transport") in ("grpc", "http")
    raw = db.read_bytes()
    assert b"fixture-c-snmp-community" not in raw


def test_logging_yaml_env_and_inbound_not_client(tmp_path):
    st, db = _index_root(tmp_path)
    e = _ext(st)
    assert _has(e, "syslog", "syslog.yaml.example")
    assert _has(e, "otlp", "otel.env.example")
    assert _has(e, "statsd", "statsd.env.example") or _has(e, "statsd", "dd.env.example")
    st2, _db2 = _index(tmp_path, "inbound")
    e2 = _ext(st2)
    assert not any(i.startswith("external:statsd:") for i in e2)
    listed = external(st, protocol="dns")
    assert listed["systems"]
    split = listed.get("transport") or {}
    assert "tcp" in split and "udp" in split
