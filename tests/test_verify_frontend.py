"""0.33.1: `test: e2e/foo.spec.ts#title` (Playwright / Vitest cases, title or `prefix*` glob) and Vue components by
name (`StaffPanel`, `staff-panel`, a `defineOptions` / `export default` name) in verify, search and node."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cg_code_graph.core.extractors import status as extractor_status
from cg_code_graph.indexer import index_project

ROOT = Path(__file__).resolve().parents[1]
pytestmark = [pytest.mark.skipif(not shutil.which("git"), reason="git not installed"),
              pytest.mark.skipif(not (shutil.which("node") and extractor_status("typescript")["installed"]),
                                 reason="node + the TypeScript extractor are needed")]

FILES = {
    "package.json": '{"name": "front", "private": true, "dependencies": {"nuxt": "^3.12.0", "vue": "^3.4.0"},'
                    ' "devDependencies": {"@playwright/test": "^1.40.0"}}',
    "tsconfig.json": '{"extends": "./.nuxt/tsconfig.json"}',
    "nuxt.config.ts": "export default defineNuxtConfig({})\n",
    "app/components/StaffPanel.vue": '<script setup lang="ts">\ndefineOptions({ name: "StaffPanelRoot" })\n</script>\n'
                                     '<template><div>x</div></template>\n',
    "app/components/order-desk.vue": '<script lang="ts">\nexport default { name: "OrderDesk" }\n</script>\n'
                                     '<template><div>x</div></template>\n',
    "e2e/foo.spec.ts": "import { test } from '@playwright/test'\n\ntest.describe('foo page', () => {\n"
                       "  test('shows the list', async ({ page }) => {\n    await page.goto('/foo')\n  })\n"
                       "  test('filters by name', async ({ page }) => {\n    await page.goto('/foo?q=x')\n  })\n})\n",
}


def _cg(cwd, *args):
    e = {**os.environ, "PYTHONPATH": str(ROOT)}
    e.pop("CG_OVERLAY", None)
    return subprocess.run([sys.executable, "-m", "cg_code_graph.cli", *map(str, args)], cwd=cwd, capture_output=True, text=True, env=e)


def _plan(tmp, *lines):
    p = tmp / "p.md"
    p.write_text("```cg-plan\n" + "\n".join(lines) + "\n```\n")
    return p


@pytest.fixture
def front(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    r = tmp_path / "front"
    for rel, body in FILES.items():
        (r / rel).parent.mkdir(parents=True, exist_ok=True)
        (r / rel).write_text(body)
    g = ["git", "-C", str(r), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=r, check=True)
    subprocess.run(g + ["add", "."], check=True)
    subprocess.run(g + ["commit", "-qm", "A"], check=True)
    db = tmp_path / "g.db"
    index_project(r, db, "front")
    return r, db, tmp_path


def _status(r, db, tmp, line):
    out = _cg(r, "verify", "--issue", _plan(tmp, line), "--db", db).stdout
    return next((ln for ln in out.splitlines() if ln.split(" ")[0] in ("done", "missing", "untested", "unclear")), out)


def test_test_case_by_file_and_title(front):
    r, db, tmp = front
    assert _status(r, db, tmp, "test: e2e/foo.spec.ts").startswith("done")
    assert _status(r, db, tmp, "test: e2e/foo.spec.ts#shows the list").startswith("done")
    assert _status(r, db, tmp, "test: e2e/foo.spec.ts#foo page > filters by name").startswith("done")
    assert _status(r, db, tmp, "test: e2e/foo.spec.ts#shows*").startswith("done")
    s = _status(r, db, tmp, "test: e2e/foo.spec.ts#some_title")
    assert s.startswith("missing") and "no such test case at head" in s


def test_new_spec_case_in_overlay(front):
    r, db, tmp = front
    (r / "e2e/refund.spec.ts").write_text("import { test } from '@playwright/test'\ntest('lists refunds', async ({ page }) => {\n"
                                         "  await page.goto('/refunds')\n})\n")
    assert _status(r, db, tmp, "test: e2e/refund.spec.ts#lists refunds").startswith("done")


def test_vue_component_names(front):
    r, db, tmp = front
    (r / "app/components/NewCard.vue").write_text("<template><div>new</div></template>\n")
    assert "new in the PR" in _status(r, db, tmp, "add: NewCard")
    for spec in ("StaffPanel", "staff-panel", "StaffPanelRoot"):
        assert "no symbol of that name" not in _status(r, db, tmp, f"change: {spec}"), spec
    for spec in ("OrderDesk", "order-desk"):
        assert "no such symbol" not in _status(r, db, tmp, f"add: {spec}"), spec
        assert "component:app/components/order-desk.vue" in _cg(r, "node", spec, "--db", db).stdout, spec
    assert "component:app/components/StaffPanel.vue" in _cg(r, "search", "staff-panel", "--db", db).stdout
