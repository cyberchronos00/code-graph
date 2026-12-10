"""Constant readers: READS_CONST edges for PHP class constants, enum cases and global constants, `cg readers Class::CONST`,
constants as impact / diff-impact callers (`reads const`), and the stale marks / overlay with the new edges."""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from cg_code_graph.core.store import GraphStore
from cg_code_graph.indexer import index_project

pytestmark = pytest.mark.skipif(not shutil.which("php") or not shutil.which("git"), reason="php and git are needed")

FILES = {
    "composer.json": '{"name":"t/t","autoload":{"psr-4":{"App\\\\":"app/"}}}\n',
    "app/Models/StockBatch.php": """<?php
namespace App\\Models;

interface HasKinds { const KIND_IFACE = 'iface'; }

class BaseBatch implements HasKinds { public const KIND_BASE = 'base'; }

class StockBatch extends BaseBatch
{
    public const KIND_OPENING = 'opening';
    public const KIND_RECEIPT = 'receipt';
    const KIND_DEFAULT = self::KIND_OPENING;
    const UNUSED = 'x';
    protected string $kind = self::KIND_RECEIPT;

    public function isOpening(): bool { return $this->kind === self::KIND_OPENING; }
    public function lateBound(): string { return static::KIND_OPENING; }
    public function inherited(): string { return self::KIND_BASE . self::KIND_IFACE; }
}

class ChildBatch extends StockBatch
{
    public function up(): string { return parent::KIND_OPENING . parent::KIND_BASE; }
}
""",
    "app/Models/Status.php": "<?php\nnamespace App\\Models;\n\nenum Status: string\n{\n    case Paid = 'paid';\n    case Open = 'open';\n}\n",
    "app/Models/Other.php": "<?php\nnamespace App\\Models;\n\nclass Other { const KIND_RECEIPT = 'r2'; }\n",
    "app/Services/Report.php": """<?php
namespace App\\Services;

use App\\Models\\StockBatch as Batch;
use App\\Models\\StockBatch;
use App\\Models\\Status;

const GLOBAL_LIMIT = 5;
define('LEGACY_FLAG', true);

class Report
{
    public function plain() { return StockBatch::KIND_OPENING; }
    public function fq() { return \\App\\Models\\StockBatch::KIND_OPENING; }
    public function alias() { return Batch::KIND_OPENING; }
    public function enum() { return Status::Paid->value . Status::Open->name; }
    public function global() { return GLOBAL_LIMIT + (LEGACY_FLAG ? 1 : 0); }
    public function typed(Batch $b) { return $b::KIND_RECEIPT; }
    public function dyn(string $c) { return $c::UNUSED; }
    public function unknown() { return Missing::UNUSED; }
}
""",
    "app/Services/Hook.php": """<?php
namespace App\\Services;

use App\\Models\\StockBatch;

#[Marker(StockBatch::KIND_DEFAULT)]
class Hook
{
    public string $default = StockBatch::KIND_OPENING;
    public function run(string $k = StockBatch::KIND_OPENING) { return $k; }
}
""",
}
OPENING = "constant:App\\Models\\StockBatch::KIND_OPENING"


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
                          capture_output=True, text=True, check=True).stdout


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    d = tmp_path_factory.mktemp("constreaders")
    r = d / "r"
    for rel, body in FILES.items():
        (r / rel).parent.mkdir(parents=True, exist_ok=True)
        (r / rel).write_text(body)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=r, check=True)
    _git(r, "add", ".")
    _git(r, "commit", "-qm", "A")
    db = d / "g.db"
    index_project(r, db, "r")
    return r, db, d


def _cg(repo, *args, env=None):
    e = {**os.environ, **(env or {})}
    return subprocess.run([sys.executable, "-m", "cg_code_graph.cli", *args], cwd=repo, capture_output=True, text=True, env=e)


def _edges(db):
    c = sqlite3.connect(db)
    return {(s.split("::")[-1] if "::" in s else s, d, ln, conf)
            for s, d, ln, conf in c.execute("SELECT src, dst, line, confidence FROM edges WHERE kind='READS_CONST'")}


def _short(e):
    return {(s, d.split("::")[-1], ln, c) for s, d, ln, c in e}


def test_every_form_records_a_reads_const_edge(built):
    _, db, _ = built
    c = sqlite3.connect(db)
    got = {(s, d, ln, conf) for s, d, ln, conf in c.execute("SELECT src, dst, line, confidence FROM edges WHERE kind='READS_CONST'")}
    M, S = "App\\Models\\", "App\\Services\\"
    want = {
        (f"method:{S}Report::plain", OPENING, 13, "resolved"),                    # Foo::BAR
        (f"method:{S}Report::fq", OPENING, 14, "resolved"),                       # \Ns\Foo::BAR
        (f"method:{S}Report::alias", OPENING, 15, "resolved"),                    # imported alias
        (f"method:{M}StockBatch::isOpening", OPENING, 16, "resolved"),            # self::
        (f"method:{M}StockBatch::lateBound", OPENING, 17, "resolved"),            # static::
        (f"method:{M}ChildBatch::up", OPENING, 23, "resolved"),                   # parent::
        (f"method:{M}ChildBatch::up", f"constant:{M}BaseBatch::KIND_BASE", 23, "resolved"),         # inherited through parent::
        (f"method:{M}StockBatch::inherited", f"constant:{M}BaseBatch::KIND_BASE", 18, "resolved"),  # inherited
        (f"method:{M}StockBatch::inherited", f"constant:{M}HasKinds::KIND_IFACE", 18, "resolved"),  # an interface's
        (f"method:{S}Report::enum", f"enum_case:{M}Status::Paid", 16, "resolved"),                  # enum case, `->value`
        (f"method:{S}Report::enum", f"enum_case:{M}Status::Open", 16, "resolved"),
        (f"method:{S}Report::global", f"constant:{S}GLOBAL_LIMIT", 17, "resolved"),   # const NAME in a namespace
        (f"method:{S}Report::global", "constant:LEGACY_FLAG", 17, "resolved"),         # define()
        (f"method:{S}Report::typed", f"constant:{M}StockBatch::KIND_RECEIPT", 18, "resolved"),     # `$typed::X`
        (f"class:{M}StockBatch", OPENING, 12, "resolved"),                         # class-level: a constant's value
        (f"class:{M}StockBatch", f"constant:{M}StockBatch::KIND_RECEIPT", 14, "resolved"),         # a property default
        (f"class:{S}Hook", OPENING, 9, "resolved"),
        (f"method:{S}Hook::run", OPENING, 10, "resolved"),                          # a parameter default
        (f"class:{S}Hook", f"constant:{M}StockBatch::KIND_DEFAULT", 6, "resolved"),                # an attribute argument
    }
    assert want <= got, sorted(want - got)


def test_unknown_class_and_dynamic_class_fall_back_to_heuristic(built):
    _, db, _ = built
    c = sqlite3.connect(db)
    rows = {(s.split("::")[-1], d, conf) for s, d, conf in c.execute(
        "SELECT src, dst, confidence FROM edges WHERE kind='READS_CONST' AND src LIKE '%Report::%' AND confidence='heuristic'")}
    # `UNUSED` is declared once, so `Missing::UNUSED` and `$string::UNUSED` bind to it by name
    assert rows == {("dyn", "constant:App\\Models\\StockBatch::UNUSED", "heuristic"),
                    ("unknown", "constant:App\\Models\\StockBatch::UNUSED", "heuristic")}
    # `KIND_RECEIPT` is declared twice: a name-only read would be ambiguous, so none is recorded
    assert not c.execute("SELECT 1 FROM edges WHERE kind='READS_CONST' AND confidence='heuristic' AND dst LIKE '%KIND_RECEIPT'").fetchall()


def test_global_constants_are_nodes(built):
    _, db, _ = built
    c = sqlite3.connect(db)
    got = {r[0] for r in c.execute("SELECT id FROM nodes WHERE kind='constant' AND attrs LIKE '%\"global\"%'")}
    assert got == {"constant:App\\Services\\GLOBAL_LIMIT", "constant:LEGACY_FLAG"}


def test_readers_short_name_fqn_and_inherited(built):
    r, db, _ = built
    outs = {}
    for spec in ("StockBatch::KIND_OPENING", "App\\Models\\StockBatch::KIND_OPENING", "ChildBatch::KIND_OPENING", "KIND_OPENING"):
        p = _cg(r, "readers", spec, "--db", str(db))
        assert p.returncode == 0, p.stderr
        outs[spec] = p.stdout
    assert len(set(outs.values())) == 1                       # one constant, however it is named
    out = outs["KIND_OPENING"]
    assert "READS_CONST" in out and "Report::alias" in out and "StockBatch::isOpening" in out
    assert out.strip().splitlines()[-1].startswith("9 read edges")       # 7 methods + 2 classes (class-level reads)
    js = json.loads(_cg(r, "readers", "StockBatch::KIND_OPENING", "--db", str(db), "--json").stdout)
    assert {x["confidence"] for x in js} == {"resolved"} and all(x["kind"] == "READS_CONST" for x in js)
    assert any(x["src"] == "class:App\\Services\\Hook" for x in js)


def test_readers_enum_case_and_global(built):
    r, db, _ = built
    assert "Report::enum" in _cg(r, "readers", "Status::Paid", "--db", str(db)).stdout
    assert "Report::global" in _cg(r, "readers", "GLOBAL_LIMIT", "--db", str(db)).stdout
    assert "Report::global" in _cg(r, "readers", "LEGACY_FLAG", "--db", str(db)).stdout


def test_ambiguous_name_lists_candidates(built):
    r, db, _ = built
    p = _cg(r, "readers", "KIND_RECEIPT", "--db", str(db))
    assert p.returncode == 0
    assert "2 constants match" in p.stdout
    assert "constant:App\\Models\\Other::KIND_RECEIPT" in p.stdout and "constant:App\\Models\\StockBatch::KIND_RECEIPT" in p.stdout
    js = json.loads(_cg(r, "readers", "KIND_RECEIPT", "--db", str(db), "--json").stdout)
    assert js["status"] == "ambiguous" and len(js["candidates"]) == 2


def test_unread_constant_and_writers_do_not_crash(built):
    r, db, _ = built
    p = _cg(r, "readers", "StockBatch::KIND_RECEIPT", "--db", str(db))
    assert p.returncode == 0
    p = _cg(r, "readers", "Other::KIND_RECEIPT", "--db", str(db))
    assert p.returncode == 0 and "no readers recorded for constant" in p.stdout and "Traceback" not in p.stderr
    p = _cg(r, "writers", "StockBatch::KIND_OPENING", "--db", str(db))
    assert p.returncode == 0 and "nothing writes it" in p.stdout and "Traceback" not in p.stderr


def test_impact_lists_readers_as_callers(built):
    r, db, _ = built
    out = _cg(r, "impact", "StockBatch::KIND_OPENING", "--db", str(db)).stdout
    assert "Report::plain" in out and "ChildBatch::up" in out


def test_diff_impact_tags_readers_and_marks_stale_then_overlay_is_current(built):
    r, db, d = built
    f = r / "app/Models/StockBatch.php"
    orig = f.read_text()
    f.write_text(orig.replace("KIND_OPENING = 'opening'", "KIND_OPENING = 'opened'"))
    try:
        env = {"CG_CACHE": str(d / "cache")}
        out = _cg(r, "diff-impact", "HEAD", "--db", str(db), "--no-tests", env=env).stdout
        assert "KIND_OPENING  (constant)" in out
        assert "plain  (reads const)" in out
        assert "StockBatch.php:16  isOpening  (reads const)" in out
        line = next(x for x in out.splitlines() if "isOpening" in x)
        assert "stale: re-read" in line                                  # its file changed since the graph
        assert "stale" not in next(x for x in out.splitlines() if " plain " in x)
        ov = _cg(r, "diff-impact", "HEAD", "--db", str(db), "--no-tests", "--overlay", env=env)
        assert ov.returncode == 0
        assert "(reads const)" in ov.stdout and "stale: re-read" not in ov.stdout
        assert "overlay" in ov.stderr
        rd = _cg(r, "readers", "StockBatch::KIND_OPENING", "--db", str(db), "--overlay", env=env)
        assert rd.returncode == 0 and "Report::alias" in rd.stdout
    finally:
        f.write_text(orig)
