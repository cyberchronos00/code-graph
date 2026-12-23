"""#114: PHP PDO variables / config, Laravel facades linked to externals, `cg external --check`,
table impact column grouping and `--exclude-pk`."""
import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cg_code_graph.core.model import Edge, Node  # noqa: E402
from cg_code_graph.core.store import GraphStore  # noqa: E402
from cg_code_graph.external import check_external, is_internal_host  # noqa: E402
from cg_code_graph.indexer import index_project  # noqa: E402
from cg_code_graph.query import impact  # noqa: E402

FX = ROOT / "tests" / "external_fixture"
needs_php = pytest.mark.skipif(not shutil.which("php"), reason="php not installed")


def cli(*a):
    import subprocess
    return subprocess.run([sys.executable, "-m", "cg_code_graph.cli", *a], cwd=ROOT, capture_output=True, text=True)


def _ext(st):
    return {r["id"]: json.loads(r["attrs"] or "{}") for r in st.q("SELECT id, attrs FROM nodes WHERE kind='external'")}


def _ct(st):
    return {(r["src"], r["dst"]) for r in st.q("SELECT src, dst FROM edges WHERE kind='CONNECTS_TO'")}


@needs_php
def test_pdo_resolves_literal_variable_env_and_config(tmp_path):
    db = tmp_path / "pdo.db"
    index_project(FX / "php-pdo-vars", db, "pdo-vars")
    st = GraphStore(db)
    e, ct = _ext(st), _ct(st)
    assert "external:mysql:reports.internal:3306" in e
    assert e["external:mysql:reports.internal:3306"]["credential_source"] == "literal"
    assert "external:postgres:pg.internal:5432" in e
    assert ("function:from_literal", "external:mysql:reports.internal:3306") in ct
    assert ("function:from_variable", "external:postgres:pg.internal:5432") in ct
    assert ("function:from_config", "external:postgres:pg.internal:5432") in ct
    assert ("function:from_config_var", "external:mysql:reports.internal:3306") in ct
    raw = db.read_bytes()
    assert b"lit-pdo-pw" not in raw and b"pdo-vars-fixture-pw" not in raw


@needs_php
def test_laravel_facades_link_to_configured_externals(tmp_path):
    db = tmp_path / "facades.db"
    index_project(FX / "laravel-facades", db, "facades")
    st = GraphStore(db)
    e, ct = _ext(st), _ct(st)
    redis = next(i for i in e if i.startswith("external:redis:"))
    smtp = next(i for i in e if i.startswith("external:smtp:"))
    sftp = next(i for i in e if i.startswith("external:sftp:"))
    remember = "method:App\\Services\\Infra::remember"
    named = "method:App\\Services\\Infra::namedCache"
    notify = "method:App\\Services\\Infra::notify"
    archive = "method:App\\Services\\Infra::archive"
    assert (remember, redis) in ct
    assert (named, redis) in ct
    assert (notify, smtp) in ct
    assert (archive, sftp) in ct
    # config script still records the env read that created the redis system
    assert ("script:config/database.php", redis) in ct
    r = cli("external", "--db", str(db), "--protocol", "sftp")
    assert r.returncode == 0 and "files.example.net" in r.stdout
    r = cli("impact", redis, "--db", str(db))
    assert "Infra::remember" in r.stdout or "remember" in r.stdout


@needs_php
def test_existing_laravel_disk_and_mail_still_link(tmp_path):
    disk = tmp_path / "disk.db"
    index_project(FX / "laravel-disk", disk, "disk")
    st = GraphStore(disk)
    assert any(d.startswith("external:s3:") for _, d in _ct(st))
    mail = tmp_path / "mail.db"
    index_project(FX / "laravel-mail", mail, "mail")
    st = GraphStore(mail)
    ids = _ext(st)
    assert "external:saas:mailgun" in ids and "external:saas:postmark" in ids
    assert not any(i.startswith("external:smtp:") for i in ids)


def test_internal_host_rule():
    assert is_internal_host("localhost")
    assert is_internal_host("127.0.0.1")
    assert is_internal_host("::1")
    assert is_internal_host("db.local")
    assert is_internal_host("redis")
    assert is_internal_host("cache", {"deployment_name": "cache"})
    assert not is_internal_host("db.remote.example")
    assert not is_internal_host("smtp.example.net")


@needs_php
def test_external_check_hardcoded_and_plaintext(tmp_path):
    db = tmp_path / "hard.db"
    index_project(FX / "check-hardcoded", db, "hard")
    st = GraphStore(db)
    res = check_external(st)
    kinds = {f["kind"] for f in res["findings"]}
    assert "hardcoded" in kinds and "plaintext" in kinds
    assert not res["ok"]
    dumped = json.dumps(res)
    assert "hardcoded-fixture-pw" not in dumped and "local-fixture-pw" not in dumped
    r = cli("external", "--check", "--db", str(db))
    assert r.returncode == 1 and "hardcoded" in r.stdout and "plaintext" in r.stdout
    r = cli("external", "--check", "--json", "--db", str(db))
    assert r.returncode == 1
    js = json.loads(r.stdout)
    assert js["ok"] is False and js["findings"]
    assert b"hardcoded-fixture-pw" not in db.read_bytes()


@needs_php
def test_external_check_clean_loopback(tmp_path):
    db = tmp_path / "clean.db"
    index_project(FX / "check-clean", db, "clean")
    r = cli("external", "--check", "--db", str(db))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "clean" in r.stdout
    r = cli("external", "--check", "--json", "--db", str(db))
    assert r.returncode == 0 and json.loads(r.stdout)["ok"] is True


@needs_php
def test_external_check_mixed_credentials_across_repos(tmp_path):
    a, b, linked = tmp_path / "a.db", tmp_path / "b.db", tmp_path / "link.db"
    index_project(FX / "cred-a", a, "cred-a")
    index_project(FX / "cred-b", b, "cred-b")
    r = cli("link", "--backend", str(a), "--frontend", str(b), "--db", str(linked),
            "--backend-name", "cred-a", "--frontend-name", "cred-b")
    assert r.returncode == 0, r.stderr
    st = GraphStore(linked)
    res = check_external(st)
    mixed = [f for f in res["findings"] if f["kind"] == "mixed_credentials"]
    assert mixed, res
    assert any("db.shared.example" in f["system"] for f in mixed)
    dumped = json.dumps(res)
    assert "DB_PASSWORD_A" in dumped and "DB_PASSWORD_B" in dumped
    r = cli("external", "--check", "--db", str(linked))
    assert r.returncode == 1 and "mixed_credentials" in r.stdout


def test_impact_table_groups_column_only_callers(tmp_path):
    st = GraphStore.create(tmp_path / "g.db")
    st.write([Node("table:orders", "table", "orders"),
              Node("column:orders.id", "column", "id", attrs={"primary_key": True}),
              Node("column:orders.total", "column", "total"),
              Node("function:repo", "function", "repo", file="a.py", line=1, lang="python"),
              Node("function:report", "function", "report", file="a.py", line=2, lang="python"),
              Node("function:pk", "function", "pk", file="a.py", line=3, lang="python"),
              Node("function:handler", "function", "handler", file="a.py", line=4, lang="python")],
             [Edge("table:orders", "column:orders.id", "CONTAINS"),
              Edge("table:orders", "column:orders.total", "CONTAINS"),
              Edge("function:repo", "table:orders", "READS_TABLE", "a.py", 1),
              Edge("function:report", "column:orders.total", "READS_COLUMN", "a.py", 2),
              Edge("function:pk", "column:orders.id", "READS_COLUMN", "a.py", 3),
              Edge("function:handler", "function:report", "CALLS", "a.py", 4)])
    res = impact(st, "table:orders")
    assert {c["name"] for c in res["table_callers"]} == {"repo"}
    assert {c["name"] for c in res["column_callers"]["orders.total"]} == {"report", "handler"}
    assert {c["name"] for c in res["column_callers"]["orders.id"]} == {"pk"}
    assert {c["name"] for c in res["callers"]} == {"repo", "report", "pk", "handler"}
    slim = impact(st, "table:orders", exclude_pk=True)
    assert {c["name"] for c in slim["callers"]} == {"repo", "report", "handler"}
    assert "orders.id" not in slim["column_callers"]


@needs_php
def test_impact_cli_groups_and_exclude_pk(tmp_path):
    db = tmp_path / "books.db"
    index_project(ROOT / "examples" / "bookstore-api", db, "books")
    r = cli("impact", "table:books", "--db", str(db), "--no-paths")
    assert r.returncode == 0, r.stderr
    assert "table-level:" in r.stdout and "column-only:" in r.stdout
    assert "books.is_active" in r.stdout
    js = json.loads(cli("impact", "table:books", "--db", str(db), "--json").stdout)
    assert "column_callers" in js and "table_callers" in js
    assert "books.is_active" in js["column_callers"]
    slim = cli("impact", "table:books", "--db", str(db), "--exclude-pk", "--json")
    assert slim.returncode == 0
    body = json.loads(slim.stdout)
    assert body.get("exclude_pk") is True
    assert "books.id" not in (body.get("column_callers") or {})
    names = {c.get("fqn") or c["name"] for c in body["callers"]}
    assert "App\\Services\\StockService::recordSale" in names  # also writes the table / sold_count
