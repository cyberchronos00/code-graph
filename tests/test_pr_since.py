"""Warnings of `cg diff-impact` and `cg verify` are marked new in this PR or already on base, compared from the
merge-base of base and head, so changes the base got after the branch point are not blamed on the PR."""
import json
import shutil
import subprocess

import pytest

from tests.test_overlay_linked import FRONT, _cg, _repo, index_project, link_many, pytestmark  # noqa: F401

G = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]


def _git(r, *args):
    subprocess.run(["git", "-C", str(r), *G, *args], check=True, capture_output=True)


def _edit(r, rel, old, new):
    p = r / rel
    p.write_text(p.read_text().replace(old, new))


FILES = {**FRONT, ".gitignore": "out/\n",
         "composables/useCart.ts": "export function useCart() {\n  return $fetch('/api/orders')\n}\n"}


@pytest.fixture
def drifted(tmp_path, monkeypatch):
    """main: A -> C (useCart changed on the base). branch from A: B (useOrders changed by the PR)."""
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    r = _repo(tmp_path, "front", FILES)
    _git(r, "checkout", "-q", "-b", "pr")
    _edit(r, "composables/useOrders.ts", "return $fetch", "return $fetch /*pr*/")
    _git(r, "commit", "-qam", "B")
    _git(r, "checkout", "-q", "main")
    _edit(r, "composables/useCart.ts", "return $fetch", "return $fetch /*base*/")
    _git(r, "commit", "-qam", "C")
    (r / "out").mkdir()
    index_project(r, r / "out/graph.db", "front")
    _git(r, "checkout", "-q", "pr")
    return r


def _changed(res):
    return {c["name"].split("::")[-1]: c.get("since") for c in res["changed"]}


def test_diff_impact_marks_base_drift_as_already_on_base(drifted):
    p = _cg(drifted, "diff-impact", "main", "--db", "out/graph.db", "--overlay", "--json")
    res = json.loads(p.stdout)
    ch = _changed(res)
    assert ch.get("useCart") == "already on base", ch
    assert ch.get("useOrders") == "new in this PR", ch
    assert res["findings"]["already_on_base"] >= 0 and res["findings"]["base_moved"] is True
    t = _cg(drifted, "diff-impact", "main", "--db", "out/graph.db", "--overlay")
    assert "findings:" in t.stdout and "already on base" in t.stdout


def test_diff_impact_new_only_hides_base_drift(drifted):
    res = json.loads(_cg(drifted, "diff-impact", "main", "--db", "out/graph.db", "--overlay", "--json", "--new-only").stdout)
    ch = _changed(res)
    assert "useCart" not in ch and "useOrders" in ch, ch


def test_no_drift_means_everything_is_new(drifted):
    mb = subprocess.run(["git", "-C", str(drifted), "merge-base", "main", "HEAD"], capture_output=True, text=True).stdout.strip()
    res = json.loads(_cg(drifted, "diff-impact", mb, "--db", "out/graph.db", "--overlay", "--json").stdout)
    assert set(_changed(res).values()) == {"new in this PR"}
    assert res["findings"]["base_moved"] is False


def test_verify_marks_unplanned_drift(drifted, tmp_path):
    (tmp_path / "plan.md").write_text("```cg-plan\nchange: useOrders\n```\n")
    res = json.loads(_cg(drifted, "verify", "--issue", tmp_path / "plan.md", "--db", "out/graph.db", "--json").stdout)
    un = {u["name"].split("::")[-1]: u.get("since") for u in res["unplanned"]}
    assert un.get("useCart") == "already on base", (un, res["unplanned"])
    assert "findings:" in _cg(drifted, "verify", "--issue", tmp_path / "plan.md", "--db", "out/graph.db").stdout
    res = json.loads(_cg(drifted, "verify", "--issue", tmp_path / "plan.md", "--db", "out/graph.db", "--json",
                         "--new-only").stdout)
    assert "useCart" not in {u["name"].split("::")[-1] for u in res["unplanned"]}


def test_linked_graph_marks_base_drift(drifted, tmp_path):
    from tests.test_overlay_linked import BACK
    back = _repo(tmp_path, "back", BACK)
    index_project(back, tmp_path / "back.db", "back")
    link_many([("back", str(tmp_path / "back.db"), "backend"), ("front", str(drifted / "out/graph.db"), "frontend")],
              str(drifted / "out/linked.db"))
    res = json.loads(_cg(drifted, "diff-impact", "main", "--db", "out/linked.db", "--overlay", "--json").stdout)
    ch = _changed(res)
    assert ch.get("useCart") == "already on base" and ch.get("useOrders") == "new in this PR", ch


SIB = {
    "composer.json": '{"require": {"laravel/framework": "^11.0"}, "autoload": {"psr-4": {"App\\\\": "app/"}}}',
    "artisan": "",
    "app/Batch.php": ("<?php\nnamespace App;\n\nclass Batch { public function isOpen(): bool { return true; } }\n\n"
                      "class Stock extends Batch { public function isOpen(): bool { return true; } }\n\n"
                      "class Transfer extends Batch { public function isOpen(): bool { return true; } }\n"),
}


def _siblings(tmp_path, monkeypatch, drift: bool):
    """drift: the base changes Stock after the branch point and the PR changes nothing related.
    else: the PR itself changes Stock."""
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    r = _repo(tmp_path, "sib", SIB)
    _git(r, "checkout", "-q", "-b", "pr")
    rel, old, new = ("app/Batch.php", "class Stock extends Batch { public function isOpen(): bool { return true;",
                     "class Stock extends Batch { public function isOpen(): bool { return false;")
    if not drift:
        _edit(r, rel, old, new)
    _git(r, "commit", "-qam", "B", "--allow-empty")
    _git(r, "checkout", "-q", "main")
    if drift:
        _edit(r, rel, old, new)
    _git(r, "commit", "-qam", "C", "--allow-empty")
    (r / "out").mkdir()
    index_project(r, r / "out/graph.db", "sib")
    _git(r, "checkout", "-q", "pr")
    return json.loads(_cg(r, "diff-impact", "main", "--db", "out/graph.db", "--overlay", "--siblings", "--json").stdout)


@pytest.mark.skipif(not shutil.which("php"), reason="php not installed")
def test_sibling_finding_marked_new_or_already_on_base(tmp_path, monkeypatch):
    import shutil as _s  # noqa: F401
    res = _siblings(tmp_path / "a", monkeypatch, drift=False)
    sibs = {s["name"]: s.get("since") for s in res.get("siblings") or []}
    assert sibs and set(sibs.values()) == {"new in this PR"}, (sibs, res.get("siblings"))
    assert res["findings"]["new_in_pr"] >= 1
    res = _siblings(tmp_path / "b", monkeypatch, drift=True)
    sibs = {s["name"]: s.get("since") for s in res.get("siblings") or []}
    assert sibs and set(sibs.values()) == {"already on base"}, (sibs, res.get("siblings"))
    assert res["findings"]["already_on_base"] >= 1
