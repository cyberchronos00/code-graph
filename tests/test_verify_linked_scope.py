"""`cg verify` on a linked graph: scope globs and `change:` items are read relative to the member whose checkout is
verified, and the graph commit comes from that member's metadata (no "graph unknown")."""
import json
import subprocess

import pytest

from test_overlay_linked import BACK, FRONT, _cg, _repo, link_many, index_project, pytestmark  # noqa: F401


@pytest.fixture
def linked(tmp_path, monkeypatch):
    import shutil
    if not shutil.which("git"):
        pytest.skip("git not installed")
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    back = _repo(tmp_path, "back", BACK)
    front = _repo(tmp_path, "front", {**FRONT, ".gitignore": "out/\n"})
    (front / "out").mkdir()
    index_project(back, tmp_path / "back.db", "back")
    index_project(front, front / "out/front.db", "front")
    link_many([("back", str(tmp_path / "back.db"), "backend"), ("front", str(front / "out/front.db"), "frontend")],
              str(front / "out/graph.db"))
    p = front / "composables/useOrders.ts"
    p.write_text(p.read_text().replace("return $fetch", "return $fetch /*x*/"))
    g = ["git", "-C", str(front), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run(g + ["commit", "-qam", "B"], check=True)
    (front / "composables/useCart.ts").write_text("export function useCart() {\n  return $fetch('/api/orders')\n}\n")
    (tmp_path / "plan.md").write_text("```cg-plan\nchange: useOrders\nscope: composables/*\n```\n")
    return front, tmp_path


def _run(front, tmp, db, *extra):
    p = _cg(front, "verify", "--issue", tmp / "plan.md", "--db", db, "--json", *extra)
    return json.loads(p.stdout)


@pytest.mark.parametrize("extra", [(), ("--no-overlay",)])
def test_linked_verify_matches_the_member_relative_paths(linked, extra):
    front, tmp = linked
    single = _run(front, tmp, "out/front.db", *extra)
    linked_ = _run(front, tmp, "out/graph.db", *extra)
    st = {i["spec"]: i["status"] for i in linked_["items"]}
    assert st["useOrders"] == {i["spec"]: i["status"] for i in single["items"]}["useOrders"] != "missing"
    assert linked_["scope_creep"] == single["scope_creep"] == 0
    assert linked_["ok"] == single["ok"]
    assert "graph unknown" not in linked_["freshness"]
    assert linked_["base"] == single["base"] != "HEAD"


def test_linked_verify_accepts_prefixed_scope_globs(linked):
    front, tmp = linked
    (tmp / "plan.md").write_text("```cg-plan\nchange: useOrders\nscope: front/composables/*\n```\n")
    assert _run(front, tmp, "out/graph.db")["scope_creep"] == 0


def test_linked_verify_still_reports_real_scope_creep(linked):
    front, tmp = linked
    (tmp / "plan.md").write_text("```cg-plan\nchange: useOrders\nscope: pages/*\n```\n")
    r = _run(front, tmp, "out/graph.db")
    assert r["scope_creep"] >= 1 and not r["ok"]
