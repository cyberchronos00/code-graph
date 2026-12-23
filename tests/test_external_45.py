"""Issue #45: LDAP / LDAPS, Kerberos, RADIUS, OIDC / SAML directory and authentication services."""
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

FX = ROOT / "tests" / "external_fixture" / "dir45"
SECRETS = (
    b"fixture-ldap-literal-pw",
    b"fixture-ldap-filter-pw",
    b"fixture-radius-literal-secret",
    b"fixture-ts-ldap-literal-pw",
    b"fixture-ts-radius-literal-secret",
    b"fixture-php-ldap-literal-pw",
    b"fixture-php-radius-literal-secret",
    b"fixture-java-ldap-literal-pw",
    b"fixture-java-radius-literal-secret",
    b"fixture-rs-ldap-literal-pw",
)


def cli(*a):
    return subprocess.run([sys.executable, "-m", "cg_code_graph.cli", *a], cwd=ROOT, capture_output=True, text=True)


def _index(tmp_path, name):
    db = tmp_path / f"{name.replace('/', '-')}.db"
    index_project(FX / name, db, name.replace("/", "-"))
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


def test_python_ldap_radius_oidc_saml_kerberos(tmp_path):
    st, db = _index(tmp_path, "py")
    e, ct = _ext(st), _ct(st)
    plain = _find(e, "ldap", "dir.plain.example")
    assert e[plain].get("tls") is False or e[plain].get("tls_mode") == "none" or e[plain].get("plaintext")
    assert e[plain].get("credential_literal") is True
    starttls = _find(e, "ldap", "dir.starttls.example")
    assert e[starttls].get("tls_mode") == "starttls"
    ldaps = next(i for i in e if "dir.ldaps.example" in i)
    assert ldaps.startswith("external:ldaps:") or e[ldaps].get("tls") is True
    anon = _find(e, "ldap", "dir.anon.example")
    assert e[anon].get("anonymous_bind") is True
    insecure_ids = [i for i in e if "dir.insecure.example" in i]
    assert insecure_ids
    assert any(e[i].get("tls_verify") is False for i in insecure_ids)
    filt = _find(e, "ldap", "dir.filter.example")
    assert e[filt].get("unescaped_filter") is True or any(
        d == filt and a.get("unescaped_filter") for _s, d, a in ct)
    assert any(d == plain and a.get("op") in ("bind", "search") for _s, d, a in ct)
    rad_lit = _find(e, "radius", "radius.literal.example")
    assert e[rad_lit].get("credential_literal") is True
    rad_env = _find(e, "radius", "radius.env.example")
    creds = _creds(st)
    assert (rad_env, "env:RADIUS_SECRET") in creds or e[rad_env].get("credential_source") == "env"
    assert any(i.startswith("external:kerberos:") for i in e)
    oidc = next(i for i in e if i.startswith("external:oidc:") and "idp.oidc.example" in i)
    bad = next(i for i in e if i.startswith("external:oidc:") and "idp.insecure.example" in i)
    assert e[bad].get("oidc_checks_disabled") is True or e[bad].get("oidc_state") is False
    assert any(i.startswith("external:saml:") and "idp.saml.example" in i for i in e)
    raw = db.read_bytes()
    for secret in SECRETS:
        assert secret not in raw
    listed = external(st, protocol="ldap")
    assert any("dir.plain.example" in s["id"] or "dir.ldaps.example" in s["id"] for s in listed["systems"])
    auth = external(st, protocol="auth")
    assert any(s["id"].startswith("external:oidc:") for s in auth["systems"])
    r = cli("external", "--db", str(db), "--protocol", "radius")
    assert r.returncode == 0 and "radius.literal.example" in r.stdout
    imp = impact(st, plain)
    entries = {x["id"] for x in imp.get("entry_points") or []}
    names = {c["name"] for c in imp["callers"]} | {c["id"] for c in imp["callers"]}
    assert any("login" in n for n in names) or any("login" in i for i in entries)
    r = cli("reaches", plain, "--db", str(db))
    assert r.returncode == 0
    assert "login" in r.stdout.lower() or any("login" in i for i in entries)


def test_django_auth_ldap_login_reaches_directory(tmp_path):
    st, db = _index(tmp_path, "django")
    e, ct = _ext(st), _ct(st)
    ldap = next(i for i in e if "dir.django.example" in i)
    assert e[ldap].get("tls_mode") == "starttls" or any(
        d == ldap and a.get("op") in ("bind", "search") for _s, d, a in ct)
    creds = _creds(st)
    assert (ldap, "env:AUTH_LDAP_BIND_PASSWORD") in creds or e[ldap].get("credential_source") == "env"
    imp = impact(st, ldap)
    entries = {x["id"] for x in imp.get("entry_points") or []}
    names = {c["name"] for c in imp["callers"]} | {c["id"] for c in imp["callers"]}
    assert any("login" in n for n in names) or any("login" in i for i in entries)
    r = cli("impact", ldap, "--db", str(db))
    assert r.returncode == 0


@pytest.mark.skipif(not (ROOT / "cg_code_graph" / "plugins" / "ts" / "extractor" / "node_modules").exists(),
                    reason="run npm ci in cg_code_graph/plugins/ts/extractor")
def test_ts_ldapts_oidc_radius(tmp_path):
    st, db = _index(tmp_path, "ts")
    e, ct = _ext(st), _ct(st)
    plain = _find(e, "ldap", "dir.ts.example")
    assert e[plain].get("credential_literal") is True
    assert e[plain].get("unescaped_filter") is True or any(
        d == plain and (a.get("unescaped_filter") or a.get("op") == "search") for _s, d, a in ct)
    starttls = _find(e, "ldap", "dir.ts.starttls.example")
    assert e[starttls].get("tls_mode") == "starttls"
    ldaps = next(i for i in e if "dir.ts.ldaps.example" in i)
    assert "ldaps" in ldaps or e[ldaps].get("tls") is True
    oidc = next(i for i in e if i.startswith("external:oidc:") and "idp.ts.example" in i)
    bad = next(i for i in e if i.startswith("external:oidc:") and "idp.ts.insecure.example" in i)
    assert e[bad].get("oidc_checks_disabled") is True or e[bad].get("oidc_state") is False
    assert any(i.startswith("external:radius:") for i in e)
    raw = db.read_bytes()
    assert b"fixture-ts-ldap-literal-pw" not in raw
    assert b"fixture-ts-radius-literal-secret" not in raw
    r = cli("external", "--db", str(db), "--protocol", "oidc")
    assert r.returncode == 0 and "idp.ts.example" in r.stdout
    from cg_code_graph import mcp_server
    prev = mcp_server._st
    mcp_server._st = lambda: st
    try:
        out = str(mcp_server.external_systems(protocol="auth"))
    finally:
        mcp_server._st = prev
    assert "idp.ts.example" in out or "dir.ts.example" in out


@pytest.mark.skipif(not shutil.which("php"), reason="php not installed")
def test_php_ldap_radius_saml(tmp_path):
    st, db = _index(tmp_path, "php")
    e, ct = _ext(st), _ct(st)
    plain = _find(e, "ldap", "dir.php.example")
    assert e[plain].get("credential_literal") is True
    starttls = _find(e, "ldap", "dir.php.starttls.example")
    assert e[starttls].get("tls_mode") == "starttls"
    ldaps = next(i for i in e if "dir.php.ldaps.example" in i)
    assert "ldaps" in ldaps or e[ldaps].get("tls") is True
    anon = _find(e, "ldap", "dir.php.anon.example")
    assert e[anon].get("anonymous_bind") is True
    insecure = next(i for i in e if "dir.php.insecure.example" in i)
    assert e[insecure].get("tls_verify") is False
    filt = _find(e, "ldap", "dir.php.filter.example")
    assert e[filt].get("unescaped_filter") is True or any(
        d == filt and a.get("unescaped_filter") for _s, d, a in ct)
    rad = _find(e, "radius", "radius.php.literal.example")
    assert e[rad].get("credential_literal") is True
    assert any(i.startswith("external:saml:") and "idp.php.saml.example" in i for i in e)
    raw = db.read_bytes()
    assert b"fixture-php-ldap-literal-pw" not in raw
    r = cli("external", "--db", str(db), "--protocol", "saml")
    assert r.returncode == 0 and "saml" in r.stdout


@pytest.mark.skipif(not shutil.which("php"), reason="php not installed")
def test_laravel_socialite_login_route(tmp_path):
    st, db = _index(tmp_path, "laravel")
    e, ct = _ext(st), _ct(st)
    oidc = next(i for i in e if i.startswith("external:oidc:"))
    creds = _creds(st)
    assert (oidc, "env:OIDC_CLIENT_SECRET") in creds or (oidc, "env:GITHUB_CLIENT_SECRET") in creds \
        or e[oidc].get("credential_source") == "env"
    imp = impact(st, oidc)
    entries = {x["id"] for x in imp.get("entry_points") or []}
    names = {c["name"] for c in imp["callers"]} | {c["id"] for c in imp["callers"]}
    assert any("redirect" in n or "callback" in n or "login" in n or "Login" in n for n in names | entries)
    r = cli("reaches", oidc, "--db", str(db))
    assert r.returncode == 0


def test_java_unboundid_jndi_radius_spring(tmp_path):
    st, db = _index(tmp_path, "java")
    e, ct = _ext(st), _ct(st)
    plain = _find(e, "ldap", "dir.java.example")
    assert e[plain].get("credential_literal") is True
    jndi = _find(e, "ldap", "dir.jndi.example")
    assert e[jndi].get("jndi_from_input") is True or any(
        d == jndi and a.get("jndi_from_input") for _s, d, a in ct)
    rad = _find(e, "radius", "radius.java.example")
    assert e[rad].get("credential_literal") is True
    spring_ldap = next((i for i in e if "dir.spring.example" in i), None)
    spring_oidc = next((i for i in e if i.startswith("external:oidc:") and "idp.spring.example" in i), None)
    assert spring_ldap or spring_oidc
    raw = db.read_bytes()
    assert b"fixture-java-ldap-literal-pw" not in raw
    imp = impact(st, plain)
    entries = {x["id"] for x in imp.get("entry_points") or []}
    names = {c["name"] for c in imp["callers"]} | {c["id"] for c in imp["callers"]}
    assert any("login" in n.lower() for n in names) or any("login" in i.lower() for i in entries)
    r = cli("external", "--db", str(db), "--protocol", "ldaps")
    assert r.returncode == 0


def test_rust_ldap_client_not_lldap_server(tmp_path):
    st, _db = _index(tmp_path, "rs")
    e = _ext(st)
    assert any("dir.rs.example" in i for i in e)
    st, _db = _index(tmp_path, "lldap")
    e = _ext(st)
    assert not any(i.startswith("external:ldap") or i.startswith("external:ldaps") for i in e)
