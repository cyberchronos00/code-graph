"""`cg surface` findings over the #43-#46 external-system facts: hardcoded protocol credentials, plaintext LDAP /
SMTP / FTP / SNMP / industrial clients, TLS and SSH verification off, LDAP / DNS / HTTP input, unverified webhooks
and unguarded routes. Fixtures live in tests/surface_proto_fixture (py, ts, php, rs). Fake secrets start with
`SURFEXT-`; test_no_secret_values greps text, JSON, SARIF and MCP output for every one of them."""
import json
import re
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from cg_code_graph import surface as S  # noqa: E402
from cg_code_graph.cli import main  # noqa: E402
from cg_code_graph.core.store import GraphStore  # noqa: E402
from cg_code_graph.indexer import index_project  # noqa: E402

FIX = ROOT / "tests" / "surface_proto_fixture"
SECRET_RE = re.compile(r"SURFEXT-[A-Z]+-[A-Z0-9-]+")
LANGS = ["py", "ts", "php", "rs"]
NEEDS = {"ts": ("node", "node is not installed (TS extractor)"), "php": ("php", "php is not installed (PHP extractor)")}

# finding types each language must produce; protocol-level, no line numbers
MUST = {
    "py": {"hardcoded", "plaintext", "tls-off", "ssrf", "unverified", "unguarded"},
    "ts": {"hardcoded", "plaintext", "tls-off", "ssrf", "unverified", "unguarded"},
    "php": {"hardcoded", "plaintext", "tls-off", "ssrf", "unverified", "unguarded"},
    "rs": {"plaintext", "tls-off", "exposed-listener"},
}

# (finding, protocol, file suffix) that must appear, with a reaching entry point when the language has routes
SITES = {
    "py": [
        ("hardcoded", "ldap", "shop/views.py"),
        ("hardcoded", "smtp", "shop/views.py"),
        ("hardcoded", "snmp", "shop/views.py"),
        ("hardcoded", "ssh", "shop/views.py"),
        ("plaintext", "ldap", "shop/views.py"),
        ("plaintext", "smtp", "shop/views.py"),
        ("plaintext", "ftp", "shop/views.py"),
        ("plaintext", "snmp", "shop/views.py"),
        ("tls-off", "ldaps", "shop/views.py"),
        ("tls-off", "ssh", "shop/views.py"),
        ("ssrf", "ldap", "shop/views.py"),
        ("ssrf", "dns", "shop/views.py"),
        ("ssrf", "http", "shop/views.py"),
        ("unverified", "http", "shop/urls.py"),
        ("unguarded", "http", "shop/urls.py"),
    ],
    "ts": [
        ("hardcoded", "ldap", "src/clients.ts"),
        ("hardcoded", "smtp", "src/clients.ts"),
        ("hardcoded", "snmp", "src/clients.ts"),
        ("hardcoded", "ssh", "src/clients.ts"),
        ("plaintext", "ldap", "src/clients.ts"),
        ("plaintext", "ftp", "src/clients.ts"),
        ("plaintext", "snmp", "src/clients.ts"),
        ("tls-off", "ldaps", "src/clients.ts"),
        ("tls-off", "ssh", "src/clients.ts"),
        ("ssrf", "ldap", "src/clients.ts"),
        ("ssrf", "dns", "src/clients.ts"),
        ("ssrf", "http", "src/clients.ts"),
        ("unverified", "http", "src/server.ts"),
        ("unguarded", "http", "src/server.ts"),
    ],
    "php": [
        ("hardcoded", "ldap", "app/Services/Directory.php"),
        ("hardcoded", "smtp", "app/Services/Mailer.php"),
        ("hardcoded", "snmp", "app/Services/SnmpPoll.php"),
        ("plaintext", "ldap", "app/Services/Directory.php"),
        ("plaintext", "smtp", "app/Services/Mailer.php"),
        ("plaintext", "ftp", "app/Services/FtpFetch.php"),
        ("plaintext", "snmp", "app/Services/SnmpPoll.php"),
        ("tls-off", "ldaps", "app/Services/Directory.php"),
        ("ssrf", "ldap", "app/Services/Directory.php"),
        ("ssrf", "dns", "app/Services/DnsLookup.php"),
        ("ssrf", "http", "app/Services/Fetcher.php"),
        ("unverified", "http", "routes/api.php"),
        ("unguarded", "http", "routes/api.php"),
    ],
    "rs": [
        ("plaintext", "ldap", "src/main.rs"),
        ("plaintext", "smtp", "src/main.rs"),
        ("plaintext", "snmp", "src/main.rs"),
        ("plaintext", "modbus", "src/main.rs"),
        ("tls-off", "smtp", "src/main.rs"),
        ("tls-off", "tls", "src/main.rs"),
        ("exposed-listener", "tcp", "src/main.rs"),
    ],
}


def _need(name):
    if name in NEEDS and shutil.which(NEEDS[name][0]) is None:
        pytest.skip(NEEDS[name][1])
    if name == "php":
        extractor = Path.home() / ".cache" / "cg" / "extractors"
        if not any(extractor.glob("php-*")) and shutil.which("composer") is None:
            pytest.skip("PHP extractor is not installed (`cg setup php`)")
    if name == "ts" and not (ROOT / "cg_code_graph" / "plugins" / "ts" / "extractor" / "node_modules").exists():
        pytest.skip("run `npm ci` in cg_code_graph/plugins/ts/extractor")


@pytest.fixture(scope="module")
def dbs(tmp_path_factory):
    d = tmp_path_factory.mktemp("surface-proto")
    cache: dict = {}

    def get(name):
        _need(name)
        if name not in cache:
            cache[name] = d / f"{name}.db"
            index_project(FIX / name, cache[name], name)
        return cache[name]
    return get


def cg(capsys, *args):
    rc = main([str(a) for a in args]) or 0
    out = capsys.readouterr()
    return rc, out.out, out.err


def run_json(capsys, db, *args):
    rc, out, _ = cg(capsys, "surface", "--db", db, "--format", "json", *args)
    return rc, json.loads(out)


def _secrets():
    found = set()
    for p in FIX.rglob("*"):
        if p.is_file():
            found |= set(SECRET_RE.findall(p.read_text(errors="ignore")))
    return found


def test_hermetic_fixtures():
    bad = [p for p in FIX.rglob("*") if p.is_dir() and p.name in ("node_modules", "vendor", "__pycache__", ".venv", "target")]
    assert not bad, f"fixtures must not carry dependency directories: {bad}"
    assert len(_secrets()) >= 10


@pytest.mark.parametrize("lang", LANGS)
def test_finding_types_and_sites(dbs, capsys, lang):
    rc, res = run_json(capsys, dbs(lang), "--inbound", "--outbound")
    assert rc == 0
    kinds = {f["finding"] for f in res["findings"]}
    assert MUST[lang] <= kinds
    by = {(f["finding"], f["protocol"], f["file"]): f for f in res["findings"]}
    for finding, proto, path in SITES[lang]:
        hit = next((f for f in res["findings"]
                    if f["finding"] == finding and f["protocol"] == proto and (f["file"] or "").endswith(path)), None)
        assert hit, (lang, finding, proto, path, sorted(by))
        assert hit["file"] and isinstance(hit["line"], int) and hit["line"] >= 1
        assert hit["confidence"] in ("exact", "resolved", "heuristic")
        assert (FIX / lang / hit["file"]).is_file()
        if lang != "rs" and finding != "exposed-listener":
            assert hit["entry_points"], (lang, finding, proto, hit)
            assert hit["entry_points"][0]["kind"] in ("http_route", "message_handler")
        assert "SURFEXT-" not in json.dumps(hit)


@pytest.mark.parametrize("lang", ["py", "ts", "php"])
def test_outbound_lists_transport_and_sources(dbs, capsys, lang):
    _, res = run_json(capsys, dbs(lang), "--outbound")
    assert res["outbound"]
    for item in res["outbound"]:
        assert item["protocol"] and item.get("transport")
        assert "address_source" in item
        assert "entry_points" in item
    snmp = next(o for o in res["outbound"] if o["protocol"] == "snmp")
    assert snmp["transport"] == "udp" and snmp.get("credential_source") == "literal"


def test_plaintext_snmp_and_industrial_detail(dbs, capsys):
    _, py = run_json(capsys, dbs("py"), "--finding", "plaintext", "--protocol", "snmp")
    assert py["findings"] and "SNMP" in py["findings"][0]["detail"]
    _, rs = run_json(capsys, dbs("rs"), "--finding", "plaintext", "--protocol", "modbus")
    assert rs["findings"] and "unauthenticated" in rs["findings"][0]["detail"]


def test_ssrf_ldap_filter_has_entry_point(dbs, capsys):
    _, res = run_json(capsys, dbs("py"), "--finding", "ssrf", "--protocol", "ldap")
    (f,) = [x for x in res["findings"] if "LDAP filter" in x["detail"]]
    assert f["file"] == "shop/views.py" and f["line"] >= 1
    assert f["entry_points"][0]["sample"].startswith("route:")


def test_fail_on_and_ignore(dbs, capsys, tmp_path):
    db = dbs("py")
    assert cg(capsys, "surface", "--db", db, "--fail-on", "hardcoded,tls-off,ssrf")[0] == 1
    assert cg(capsys, "surface", "--db", db, "--fail-on", "ipc-exposed")[0] == 0
    root = tmp_path / "py"
    shutil.copytree(FIX / "py", root)
    (root / ".cg.yaml").write_text(
        "version: 1\nsurface:\n  ignore:\n"
        "    - {finding: hardcoded, path: \"shop/views.py\", reason: fixture credentials}\n"
        "    - {finding: ssrf, id: \"external:ldap:*\", reason: directory search is internal}\n"
    )
    ignored = tmp_path / "ignored.db"
    index_project(root, ignored, "py")
    rc, res = run_json(capsys, ignored, "--show-ignored")
    assert rc == 0
    assert not any(f["finding"] == "hardcoded" for f in res["findings"])
    assert not any(f["finding"] == "ssrf" and f["protocol"] == "ldap" for f in res["findings"])
    assert res["ignored_count"] >= 2
    assert {f["ignored_by"]["reason"] for f in res["ignored"]} >= {"fixture credentials", "directory search is internal"}
    assert cg(capsys, "surface", "--db", ignored, "--fail-on", "hardcoded")[0] == 0
    assert cg(capsys, "surface", "--db", ignored, "--fail-on", "plaintext")[0] == 1


def test_min_confidence_resolved_keeps_exact_and_resolved(dbs, capsys):
    _, all_ = run_json(capsys, dbs("py"))
    _, res = run_json(capsys, dbs("py"), "--min-confidence", "resolved")
    assert res["findings"]
    assert all(f["confidence"] in ("exact", "resolved") for f in res["findings"])
    assert len(res["findings"]) <= len(all_["findings"])


@pytest.mark.parametrize("lang", LANGS)
def test_sarif_structure(dbs, capsys, lang):
    rc, out, _ = cg(capsys, "surface", "--db", dbs(lang), "--format", "sarif")
    sarif = json.loads(out)
    assert rc == 0 and sarif["version"] == "2.1.0" and sarif["$schema"].endswith("sarif-schema-2.1.0.json")
    (run,) = sarif["runs"]
    rules = {r["id"]: r for r in run["tool"]["driver"]["rules"]}
    assert set(rules) == {f"cg.surface.{n}" for n in S.FINDINGS}
    assert run["results"]
    for r in run["results"]:
        assert r["ruleId"] in rules and r["level"] in ("error", "warning", "note") and r["message"]["text"]
        (loc,) = r["locations"]
        pl = loc["physicalLocation"]
        assert pl["region"]["startLine"] >= 1
        assert (FIX / lang / pl["artifactLocation"]["uri"]).is_file()


def test_sarif_validates_against_the_2_1_0_schema(dbs, capsys):
    jsonschema = pytest.importorskip("jsonschema", reason="jsonschema is not installed: SARIF schema validation skipped")
    schema = json.loads((ROOT / "tests" / "sarif-schema-2.1.0.json").read_text())
    validator = jsonschema.Draft4Validator(schema)
    for lang in LANGS:
        _need(lang)
        sarif = json.loads(cg(capsys, "surface", "--db", dbs(lang), "--format", "sarif", "--show-ignored")[1])
        errors = [e.message for e in validator.iter_errors(sarif)]
        assert not errors, (lang, errors[:3])


def test_no_secret_values(dbs, capsys, monkeypatch):
    secrets = _secrets()
    assert secrets
    outputs = []
    for lang in LANGS:
        _need(lang)
        db = dbs(lang)
        for fmt in ("text", "json", "sarif"):
            outputs.append(cg(capsys, "surface", "--db", db, "--format", fmt, "--inbound", "--outbound", "--show-ignored")[1])
    from cg_code_graph import mcp_server
    monkeypatch.setattr(mcp_server, "_st", lambda: GraphStore(dbs("py")))
    outputs.append(str(mcp_server.attack_surface(inbound=True, outbound=True)))
    outputs.append(json.dumps(mcp_server.attack_surface.structured(inbound=True, outbound=True)))
    blob = "\n".join(outputs)
    for secret in secrets:
        assert secret not in blob, secret
    assert "value not shown" in blob


def test_mcp_attack_surface_protocol_filters(dbs, monkeypatch):
    from cg_code_graph import mcp_server
    monkeypatch.setattr(mcp_server, "_st", lambda: GraphStore(dbs("py")))
    s = mcp_server.attack_surface.structured(outbound=True, finding="hardcoded", protocol="snmp")
    assert {f["protocol"] for f in s["surface"]["findings"]} == {"snmp"}
    assert any(o["protocol"] == "snmp" and o.get("transport") == "udp" for o in s["surface"]["outbound"])
    txt = str(mcp_server.attack_surface(finding="ssrf", protocol="ldap"))
    assert "LDAP filter" in txt and "SURFEXT-" not in txt
