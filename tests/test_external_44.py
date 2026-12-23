"""Issue #44: SMTP / IMAP / POP3 transports, TLS mode, mail-sending impact, unified mail view."""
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

FX = ROOT / "tests" / "external_fixture" / "mail44"
SECRETS = (
    b"fixture-smtp-literal-pw",
    b"fixture-django-literal-pw",
    b"fixture-ts-literal-pw",
    b"fixture-java-literal-pw",
    b"fixture-php-literal-pw",
    b"fixture-mailer-pw",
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


def test_python_smtplib_imap_pop3(tmp_path):
    st, db = _index(tmp_path, "py")
    e, ct = _ext(st), _ct(st)
    starttls = "external:smtp:smtp.starttls.example:587"
    implicit = "external:smtp:smtp.implicit.example:465"
    plain = "external:smtp:smtp.plain.example:25"
    imap = "external:imap:imap.implicit.example:993"
    pop = "external:pop3:pop.implicit.example:995"
    assert starttls in e and implicit in e and plain in e
    assert e[implicit].get("tls") is True
    assert e[implicit].get("tls_mode") == "implicit" and e[implicit].get("scheme") == "smtps"
    assert e[starttls].get("tls_mode") == "starttls"
    assert e[plain].get("tls") is False and e[plain].get("tls_mode") == "none"
    assert e[plain].get("credential_literal") is True
    assert "fixture-smtp-literal-pw" not in json.dumps(e[plain])
    assert imap in e and pop in e
    assert e[imap].get("resource") == "INBOX" or any(
        d == imap and a.get("resource") == "INBOX" for _s, d, a in ct)
    assert any(d == starttls and a.get("op") == "send" for _s, d, a in ct)
    assert any(d == imap and a.get("op") == "fetch" for _s, d, a in ct)
    assert any(d == imap and a.get("op") == "idle" for _s, d, a in ct)
    assert any(d == pop and a.get("op") == "fetch" for _s, d, a in ct)
    raw = db.read_bytes()
    for secret in SECRETS:
        assert secret not in raw
    listed = external(st, protocol="smtp")
    assert any(s["id"] == implicit for s in listed["systems"])
    smtps = external(st, protocol="smtps")
    assert any(s["id"] == implicit for s in smtps["systems"])
    r = cli("external", "--db", str(db), "--protocol", "imap")
    assert r.returncode == 0 and "imap.implicit.example" in r.stdout


def test_django_send_mail_reaches_smtp(tmp_path):
    st, db = _index(tmp_path, "django")
    e, ct = _ext(st), _ct(st)
    smtp = next(i for i in e if i.startswith("external:smtp:") and "django.example" in i)
    assert e[smtp].get("tls_mode") == "starttls"
    assert e[smtp].get("credential_literal") is True
    assert any("notify" in s and d == smtp for s, d, _a in ct)
    callers = {c["name"] for c in impact(st, smtp)["callers"]}
    entries = {x["id"] for x in impact(st, smtp).get("entry_points") or []}
    assert any("notify" in n for n in callers)
    assert any("notify" in i for i in entries)
    raw = db.read_bytes()
    assert b"fixture-django-literal-pw" not in raw


@pytest.mark.skipif(not (ROOT / "cg_code_graph" / "plugins" / "ts" / "extractor" / "node_modules").exists(),
                    reason="run npm ci in cg_code_graph/plugins/ts/extractor")
def test_nodemailer_and_imap_ts(tmp_path):
    st, db = _index(tmp_path, "ts")
    e, ct = _ext(st), _ct(st)
    starttls = next(i for i in e if i.startswith("external:smtp:") and "smtp.ts.example" in i)
    assert e[starttls].get("tls_mode") == "starttls"
    assert e[starttls].get("ignore_tls") is not True
    implicit = next(i for i in e if "smtps.ts.example" in i)
    assert e[implicit].get("tls") is True and e[implicit].get("tls_mode") == "implicit"
    insecure = next((i for i in e if "smtp.insecure.example" in i), None)
    assert insecure, e
    assert e[insecure].get("tls_verify") is False and e[insecure].get("ignore_tls") is True
    assert e[insecure].get("tls_mode") == "none"
    assert e[insecure].get("credential_literal") is True
    assert any(i.startswith("external:imap:") and "imap.ts.example" in i for i in e)
    imap = next(i for i in e if i.startswith("external:imap:") and "imap.ts.example" in i)
    assert e[imap].get("resource") == "INBOX" or any(d == imap and a.get("op") in ("fetch", "idle") for _s, d, a in ct)
    raw = db.read_bytes()
    assert b"fixture-ts-literal-pw" not in raw
    r = cli("external", "--db", str(db), "--protocol", "mail")
    assert r.returncode == 0 and "smtp.ts.example" in r.stdout


def test_lettre_rust(tmp_path):
    st, _db = _index(tmp_path, "rs")
    e, ct = _ext(st), _ct(st)
    implicit = next(i for i in e if "smtp.lettre.example" in i and i.startswith("external:smtp:"))
    assert e[implicit].get("tls_mode") == "implicit"
    assert e[implicit].get("builder_dangerous") is not True
    starttls = next(i for i in e if "smtp.starttls.lettre.example" in i)
    assert e[starttls].get("tls_mode") == "starttls"
    assert e[starttls].get("builder_dangerous") is not True
    danger = next(i for i in e if "smtp.danger.lettre.example" in i)
    assert e[danger].get("builder_dangerous") is True and e[danger].get("tls_verify") is False
    assert e[danger].get("tls_mode") == "none"
    assert any(i.startswith("external:imap:") and "imap.lettre.example" in i for i in e)
    assert not any(i.startswith("external:imap:") and "smtp.lettre.example" in i for i in e)
    assert any(d == implicit for _s, d, _a in ct)


def test_jakarta_and_spring(tmp_path):
    st, db = _index(tmp_path, "java")
    e = _ext(st)
    implicit = next(i for i in e if "smtp.jakarta.example" in i)
    assert e[implicit].get("tls_mode") == "implicit"
    assert e[implicit].get("credential_literal") is True
    starttls = next(i for i in e if "smtp.starttls.jakarta.example" in i)
    assert e[starttls].get("tls_mode") == "starttls"
    assert e[starttls].get("credential_literal") is not True
    imap = next(i for i in e if i.startswith("external:imap:") and "imap.jakarta.example" in i)
    pop = next(i for i in e if i.startswith("external:pop3:") and "pop.jakarta.example" in i)
    creds = _creds(st)
    assert (imap, "env:IMAP_PASSWORD") in creds
    assert (pop, "env:POP3_PASSWORD") in creds
    spring = next(i for i in e if "smtp.spring.example" in i)
    assert e[spring].get("tls_mode") == "starttls"
    raw = db.read_bytes()
    assert b"fixture-java-literal-pw" not in raw
    r = cli("external", "--db", str(db), "--protocol", "imaps")
    assert r.returncode == 0 and "imap.jakarta.example" in r.stdout


@pytest.mark.skipif(not shutil.which("php"), reason="php not installed")
def test_laravel_mailable_and_route(tmp_path):
    st, db = _index(tmp_path, "laravel")
    e, ct = _ext(st), _ct(st)
    smtp = next(i for i in e if i.startswith("external:smtp:") and "smtp.laravel.example" in i)
    assert e[smtp].get("tls_mode") == "starttls"
    smtps = next(i for i in e if "smtps.laravel.example" in i)
    assert smtps.endswith(":465")
    assert e[smtps].get("tls_mode") == "implicit" or e[smtps].get("scheme") == "smtps"
    assert any("OrderController" in s and "ship" in s and d == smtp for s, d, _a in ct)
    assert any("OrderShipped" in s and d == smtp for s, d, _a in ct)
    assert any("SendReceipt" in s and d == smtp for s, d, _a in ct)
    imp = impact(st, smtp)
    names = {c["name"] for c in imp["callers"]} | {c["id"] for c in imp["callers"]}
    entries = {x["id"] for x in imp.get("entry_points") or []}
    assert any("ship" in n or "OrderShipped" in n or "SendReceipt" in n for n in names)
    assert any("ship" in i or "SendReceipt" in i for i in entries)
    r = cli("impact", smtp, "--db", str(db))
    assert r.returncode == 0
    tenant = [a for s, d, a in ct if d == smtp and a.get("heuristic")]
    assert tenant or any(e[smtp].get("heuristic") for _ in [0])
    from cg_code_graph import mcp_server
    prev = mcp_server._st
    mcp_server._st = lambda: st
    try:
        out = str(mcp_server.external_systems(protocol="mail"))
    finally:
        mcp_server._st = prev
    assert "smtp.laravel.example" in out


@pytest.mark.skipif(not shutil.which("php"), reason="php not installed")
def test_symfony_phpmailer_imap(tmp_path):
    st, db = _index(tmp_path, "symfony")
    e, ct = _ext(st), _ct(st)
    smtp = next(i for i in e if "smtp.symfony.example" in i)
    assert e[smtp].get("tls_mode") == "implicit"
    assert any("send_welcome" in s and d == smtp for s, d, _a in ct)
    raw = db.read_bytes()
    assert b"fixture-mailer-pw" not in raw
    st, db = _index(tmp_path, "php")
    e, ct = _ext(st), _ct(st)
    assert any("smtp.phpmailer.example" in i for i in e)
    plain = next(i for i in e if "smtp.plain.phpmailer.example" in i)
    assert e[plain].get("credential_literal") is True or e[plain].get("tls_mode") == "none" or e[plain].get("tls") is False
    assert any("smtp.pear.example" in i for i in e)
    assert any(i.startswith("external:imap:") and "imap.php.example" in i for i in e)
    assert any(i.startswith("external:imap:") and "imap.socket.example" in i for i in e)
    raw = db.read_bytes()
    assert b"fixture-php-literal-pw" not in raw
    st, _db = _index(tmp_path, "imap")
    e = _ext(st)
    assert any("imap.webklex.example" in i for i in e)
    webklex = next(i for i in e if "imap.webklex.example" in i)
    assert e[webklex].get("resource") == "INBOX" or e[webklex].get("tls_mode") == "implicit"
    assert any("imap.horde.example" in i for i in e)


def test_protocol_mail_includes_saas_providers(tmp_path):
    db = tmp_path / "laravel-mail.db"
    index_project(ROOT / "tests" / "external_fixture" / "laravel-mail", db, "laravel-mail")
    st = GraphStore(db)
    listed = external(st, protocol="mail")
    ids = {s["id"] for s in listed["systems"]}
    assert "external:saas:mailgun" in ids or "external:saas:postmark" in ids or "external:aws:ses" in ids
    r = cli("external", "--db", str(db), "--protocol", "mail")
    assert r.returncode == 0
