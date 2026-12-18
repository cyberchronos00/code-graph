"""`cg stale`: oldest symbols by last real change (git blame, reformats ignored) labelled from graph signals."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cg_code_graph.indexer import index_project

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="git not installed")

OLD = "2024-01-10T10:00:00+00:00"
MID = "2024-06-10T10:00:00+00:00"
NEW = "2026-12-01T10:00:00+00:00"

BASE = '''<?php

function old_stable_helper(int $x): int
{
    return $x + 1;
}

function orphan_legacy(int $x): int
{
    return $x * 3;
}

function legacy_total(int $x): int
{
    return old_callee($x) + 1;
}

function old_callee(int $x): int
{
    return $x - 1;
}
'''


def _git(r, *args, date=None):
    env = {**os.environ}
    if date:
        env.update(GIT_AUTHOR_DATE=date, GIT_COMMITTER_DATE=date)
    subprocess.run(["git", "-C", str(r), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
                   check=True, capture_output=True, env=env)


def _cg(cwd, *args):
    e = {**os.environ, "PYTHONPATH": str(ROOT), "CG_CACHE": str(Path(cwd).parent / "cache")}
    return subprocess.run([sys.executable, "-m", "cg_code_graph.cli", *map(str, args)], cwd=cwd, capture_output=True,
                          text=True, env=e)


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "app"
    (r / "src").mkdir(parents=True)
    (r / "tests").mkdir()
    (r / "composer.json").write_text('{"autoload": {"psr-4": {"": "src/"}}}')
    (r / "src/helpers.php").write_text(BASE)
    (r / "src/caller.php").write_text("<?php\n\nfunction stable_caller(int $x): int\n{\n    return old_stable_helper($x);\n}\n")
    (r / "tests/HelpersTest.php").write_text(
        "<?php\nuse PHPUnit\\Framework\\TestCase;\n\nclass HelpersTest extends TestCase\n{\n"
        "    public function test_helper(): void\n    {\n        $this->assertSame(2, old_stable_helper(1));\n    }\n}\n")
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=r, check=True)
    _git(r, "add", ".")
    _git(r, "commit", "-qm", "old", date=OLD)
    # a recent change to the callee of legacy_total
    p = r / "src/helpers.php"
    p.write_text(p.read_text().replace("return $x - 1;", "return $x - 2;"))
    _git(r, "commit", "-qam", "callee changed", date=NEW)
    # a reformat of orphan_legacy, committed later: must not make it look fresh
    p.write_text(p.read_text().replace("function orphan_legacy(int $x): int\n{", "function orphan_legacy(int $x): int\n{\n"))
    _git(r, "commit", "-qam", "reformat", date=NEW)
    (r / "out").mkdir()
    index_project(r, r / "out/graph.db", "app")
    return r


def _rows(res):
    return {s["name"].split("::")[-1]: s for g in res["modules"] for s in g["symbols"]}


def test_labels_and_reformat_ignored(repo):
    p = _cg(repo, "stale", "--db", "out/graph.db", "--older-than", "6m", "--json", "--limit", "0")
    assert p.returncode == 0, p.stderr
    res = json.loads(p.stdout)
    rows = _rows(res)
    assert rows["orphan_legacy"]["label"] == "likely unused", rows.get("orphan_legacy")
    assert rows["orphan_legacy"]["last_change"].startswith("2024-01"), rows["orphan_legacy"]
    assert rows["legacy_total"]["label"] == "likely left behind", rows.get("legacy_total")
    assert rows["old_stable_helper"]["label"] == "likely stable", rows.get("old_stable_helper")
    assert "old_callee" not in rows
    assert "candidates to check, not to delete" in res["caveat"]


def test_text_md_kind_and_limit(repo):
    t = _cg(repo, "stale", "--db", "out/graph.db")
    assert t.returncode == 0, t.stderr
    assert t.stdout.startswith("stale:") and "not to delete" in t.stdout
    md = _cg(repo, "stale", "--db", "out/graph.db", "--md")
    assert md.stdout.startswith("## stale:")
    k = json.loads(_cg(repo, "stale", "--db", "out/graph.db", "--kind", "class", "--json").stdout)
    assert k["total"] == 0
    one = json.loads(_cg(repo, "stale", "--db", "out/graph.db", "--limit", "1", "--json").stdout)
    assert one["shown"] == 1
    bad = _cg(repo, "stale", "--db", "out/graph.db", "--older-than", "soon")
    assert bad.returncode == 2


def test_blame_cache_and_ignore_revs(repo):
    first = json.loads(_cg(repo, "stale", "--db", "out/graph.db", "--json").stdout)
    cache = repo.parent / "cache" / "blame" / "blame.sqlite"
    assert cache.is_file()
    second = json.loads(_cg(repo, "stale", "--db", "out/graph.db", "--json").stdout)
    assert first == second
    # ignore the commit that changed old_callee: legacy_total is no longer left behind by it
    sha = subprocess.run(["git", "-C", str(repo), "log", "--format=%H", "--grep", "callee changed"],
                         capture_output=True, text=True).stdout.strip()
    (repo / ".git-blame-ignore-revs").write_text(f"# reformat-like\n{sha}\n")
    rows = _rows(json.loads(_cg(repo, "stale", "--db", "out/graph.db", "--json").stdout))
    assert rows["legacy_total"]["label"] != "likely left behind", rows["legacy_total"]


def test_linked_graph_uses_the_member_checkout(repo, tmp_path):
    from tests.test_overlay_linked import BACK, _repo, link_many
    back = _repo(tmp_path, "back", BACK)
    index_project(back, tmp_path / "back.db", "back")
    link_many([("back", str(tmp_path / "back.db"), "backend"), ("app", str(repo / "out/graph.db"), "frontend")],
              str(repo / "out/linked.db"))
    single = json.loads(_cg(repo, "stale", "--db", "out/graph.db", "--json", "--limit", "0").stdout)
    p = _cg(repo, "stale", "--db", "out/linked.db", "--json", "--limit", "0")
    assert p.returncode == 0, p.stderr
    linked = json.loads(p.stdout)
    assert _rows(linked) == _rows(single)
    assert all(not s["file"].startswith("app/") for g in linked["modules"] for s in g["symbols"])
    assert not any(s["file"].startswith("back/") for g in linked["modules"] for s in g["symbols"])
