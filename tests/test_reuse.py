"""`cg reuse` and possible duplicates: Vue components, composables and PHP services, with near-duplicates that must be
found and look-alikes that must not (precision)."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cg_code_graph import reuse as R
from cg_code_graph.core.extractors import status as extractor_status
from cg_code_graph.core.store import GraphStore
from cg_code_graph.indexer import index_project

ROOT = Path(__file__).resolve().parents[1]
needs_git = pytest.mark.skipif(not shutil.which("git"), reason="git not installed")
needs_ts = pytest.mark.skipif(not (shutil.which("node") and extractor_status("typescript")["installed"]),
                              reason="node + the TypeScript extractor are needed")
needs_php = pytest.mark.skipif(not shutil.which("php"), reason="php not installed")

WEB = {
    "package.json": '{"name": "w", "private": true, "dependencies": {"nuxt": "^3.12.0", "vue": "^3.4.0"}}',
    "tsconfig.json": '{"extends": "./.nuxt/tsconfig.json"}',
    "nuxt.config.ts": "export default defineNuxtConfig({})\n",
    "components/UserAvatar.vue": '<script setup lang="ts">\ndefineProps<{ src: string }>()\n</script>\n<template><img :src="src" /></template>\n',
    "components/EmployeeChip.vue": ('<script setup lang="ts">\n/** A small chip with an employee\'s avatar and name. */\n'
                                    "const props = defineProps<{ name: string; avatar: string; role?: string }>()\n</script>\n"
                                    '<template><span class="chip"><UserAvatar :src="props.avatar" /> {{ props.name }}</span></template>\n'),
    "components/OrderTable.vue": ('<script setup lang="ts">\ndefineProps<{ orders: unknown[]; currency: string }>()\n</script>\n'
                                  '<template><table><tr v-for="o in orders"><td>{{ o }}</td></tr></table></template>\n'),
    "composables/useEmployees.ts": "/** Loads the employee list from the API. */\nexport function useEmployees() {\n  return $fetch('/api/employees')\n}\n",
    "composables/useOrders.ts": "/** Loads the orders of a store. */\nexport function useOrders() {\n  return $fetch('/api/orders')\n}\n",
    "pages/index.vue": "<template>\n  <div>\n    <EmployeeChip name=\"a\" avatar=\"b\" />\n    <OrderTable :orders=\"[]\" currency=\"USD\" />\n  </div>\n</template>\n",
    "pages/team.vue": ('<script setup lang="ts">\nconst list = useEmployees()\n</script>\n'
                       '<template>\n  <EmployeeChip name="x" avatar="y" />\n</template>\n'),
}
# the PR: a near-duplicate component and composable, plus look-alikes that are not duplicates
WEB_PR = {
    "components/StaffBadge.vue": ('<script setup lang="ts">\nconst props = defineProps<{ name: string; avatar: string }>()\n</script>\n'
                                  '<template><span class="badge"><UserAvatar :src="props.avatar" /> <b>{{ props.name }}</b></span></template>\n'),
    "components/OrderList.vue": ('<script setup lang="ts">\ndefineProps<{ orders: unknown[]; title: string }>()\n</script>\n'
                                 '<template><ul><li v-for="o in orders">{{ o }}</li></ul></template>\n'),
    "components/EmployeeStats.vue": ('<script setup lang="ts">\ndefineProps<{ total: number; month: string }>()\n</script>\n'
                                     '<template><div>{{ total }} / {{ month }}</div></template>\n'),
    "composables/useStaffList.ts": "/** Loads the staff list from the API. */\nexport function useStaffList() {\n  return $fetch('/api/employees')\n}\n",
}

COMPOSER = '{"require": {"laravel/framework": "^11.0"}, "autoload": {"psr-4": {"App\\\\": "app/"}}}'
PHP = {
    "composer.json": COMPOSER, "artisan": "",
    "app/Services/EmployeeService.php": (
        "<?php\nnamespace App\\Services;\nuse Illuminate\\Support\\Facades\\DB;\n\nclass EmployeeService\n{\n"
        "    /** Active employees of one store. */\n"
        "    public function findActive(int $storeId, bool $withRoles = false)\n    {\n"
        "        return DB::table('employees')->where('store_id', $storeId)->where('status', 'active')->get();\n    }\n}\n"),
    "app/Services/OrderService.php": (
        "<?php\nnamespace App\\Services;\nuse Illuminate\\Support\\Facades\\DB;\n\nclass OrderService\n{\n"
        "    public function totals(int $storeId)\n    {\n        return DB::table('orders')->where('store_id', $storeId)->sum('total');\n    }\n}\n"),
    "app/Http/Controllers/TeamController.php": (
        "<?php\nnamespace App\\Http\\Controllers;\nuse App\\Services\\EmployeeService;\n\nclass TeamController\n{\n"
        "    public function index(EmployeeService $s) { return $s->findActive(1); }\n"
        "    public function show(EmployeeService $s) { return $s->findActive(2); }\n}\n"),
}
PHP_PR = {
    "app/Services/StaffService.php": (
        "<?php\nnamespace App\\Services;\nuse Illuminate\\Support\\Facades\\DB;\n\nclass StaffService\n{\n"
        "    public function findActive(int $storeId, bool $withRoles = false)\n    {\n"
        "        return DB::table('employees')->where('store_id', $storeId)->where('status', 'active')->get();\n    }\n}\n"),
    "app/Services/ReportService.php": (
        "<?php\nnamespace App\\Services;\nuse Illuminate\\Support\\Facades\\DB;\n\nclass ReportService\n{\n"
        "    public function monthly(string $month)\n    {\n        return DB::table('reports')->where('month', $month)->get();\n    }\n}\n"),
}


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
                          capture_output=True, text=True, check=True).stdout


def _repo(base: Path, files: dict, name="r") -> Path:
    r = base / name
    for rel, body in files.items():
        (r / rel).parent.mkdir(parents=True, exist_ok=True)
        (r / rel).write_text(body)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=r, check=True)
    _git(r, "add", ".")
    _git(r, "commit", "-qm", "A")
    return r


def _cg(cwd, *args):
    e = {**os.environ, "PYTHONPATH": str(ROOT)}
    e.pop("CG_OVERLAY", None)
    return subprocess.run([sys.executable, "-m", "cg_code_graph.cli", *map(str, args)], cwd=cwd, capture_output=True, text=True, env=e)


def _write(r: Path, files: dict):
    for rel, body in files.items():
        (r / rel).parent.mkdir(parents=True, exist_ok=True)
        (r / rel).write_text(body)


def test_tokens_split_stem_and_synonyms():
    assert set(R.tokens("StaffBadge")) == set(R.tokens("employee_chip")) == {"badge", "employee"}
    assert set(R.tokens("loadEmployees")) == {"fetch", "employee"}
    assert R.vue_facts('<script setup>\ndefineProps({ name: String, avatar: { type: String, required: true } })\n</script>')["props"] == ["name", "avatar"]
    assert R.fn_params("public function findActive(int $storeId, bool $withRoles = false)\n{", 1, "findActive") == ["storeId", "withRoles"]
    assert R.fn_params("export function fmt(amount: number, opts: { currency: string } = {}) {", 1, "fmt") == ["amount", "opts"]


@pytest.fixture
def web(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    r = _repo(tmp_path, WEB)
    db = tmp_path / "w.db"
    index_project(r, db, "w")
    return r, db


@needs_git
@needs_ts
def test_reuse_text_finds_the_component_with_usage(web):
    r, db = web
    res = json.loads(_cg(r, "reuse", "employee", "avatar", "with", "name", "--db", db, "--json").stdout)
    top = res["results"][0]
    assert top["name"] == "EmployeeChip" and top["usage"]["count"] == 2 and top["doc"].startswith("A small chip")
    assert {"avatar", "name"} <= set(top["params"])
    text = _cg(r, "reuse", "avatar", "--db", db, "--limit", "1").stdout
    assert "more (--limit 0 for all)" in text
    assert _cg(r, "reuse", "--db", db).returncode == 2


@needs_git
@needs_ts
def test_reuse_like_draft_file_and_symbol(web):
    r, db = web
    _write(r, WEB_PR)
    res = json.loads(_cg(r, "reuse", "--like", "components/StaffBadge.vue", "--db", db, "--json").stdout)
    assert res["results"][0]["name"] == "EmployeeChip"
    res = json.loads(_cg(r, "reuse", "--like", "useEmployees", "--db", db, "--json", "--limit", "3").stdout)
    assert all(x["name"] != "useEmployees (useEmployees.ts)" for x in res["results"])
    assert _cg(r, "reuse", "--like", "NoSuchThing", "--db", db).returncode == 2


@needs_git
@needs_ts
def test_duplicates_in_diff_impact_precision(web):
    r, db = web
    _write(r, WEB_PR)
    res = json.loads(_cg(r, "diff-impact", "HEAD", "--db", db, "--json", "--overlay", "--no-tests").stdout)
    pairs = {(d["new_name"], d["like_name"]) for d in res["duplicates"]}
    assert ("StaffBadge", "EmployeeChip") in pairs
    assert any(n.startswith("useStaffList") and l.startswith("useEmployees") for n, l in pairs)
    news = {n for n, _ in pairs}
    assert "OrderList" not in news and "EmployeeStats" not in news         # look-alikes are not duplicates
    d = next(d for d in res["duplicates"] if d["new_name"] == "StaffBadge")
    assert d["usage"]["count"] == 2 and any("avatar" in w and "name" in w for w in d["why"])
    text = _cg(r, "diff-impact", "HEAD", "--db", db, "--overlay", "--no-tests").stdout
    assert "Possible duplicates (" in text and "new StaffBadge looks like EmployeeChip" in text
    # off by config, and without the overlay (new symbols come from the overlay)
    (r / ".cg.yaml").write_text("diff_impact:\n  duplicates: false\n")
    assert "duplicates" not in json.loads(_cg(r, "diff-impact", "HEAD", "--db", db, "--json", "--overlay").stdout)
    (r / ".cg.yaml").unlink()
    assert "duplicates" not in json.loads(_cg(r, "diff-impact", "HEAD", "--db", db, "--json").stdout)


@needs_git
@needs_ts
def test_verify_notes_unplanned_duplicates(web, tmp_path):
    r, db = web
    _write(r, WEB_PR)
    (tmp_path / "p.md").write_text("```cg-plan\nadd: OrderList\n```\n")
    md = _cg(r, "verify", "--issue", tmp_path / "p.md", "--db", db, "--md").stdout
    assert "### Possible duplicates" in md and "new StaffBadge looks like EmployeeChip" in md and "unplanned duplicate" in md


@needs_git
@needs_php
def test_php_service_duplicate_and_reuse(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    r = _repo(tmp_path, PHP)
    db = tmp_path / "p.db"
    index_project(r, db, "p")
    res = json.loads(_cg(r, "reuse", "active", "employees", "of", "a", "store", "--db", db, "--json").stdout)
    assert res["results"][0]["id"] == "method:App\\Services\\EmployeeService::findActive"
    assert res["results"][0]["usage"]["count"] == 2
    _write(r, PHP_PR)
    res = json.loads(_cg(r, "diff-impact", "HEAD", "--db", db, "--json", "--overlay", "--no-tests").stdout)
    pairs = {(d["new"], d["like"]) for d in res["duplicates"]}
    assert ("method:App\\Services\\StaffService::findActive", "method:App\\Services\\EmployeeService::findActive") in pairs
    assert not any("ReportService" in n for n, _ in pairs)


def test_mcp_reuse_tool_description_has_an_example():
    from cg_code_graph import mcp_server as M
    doc = M.reuse.__doc__ if hasattr(M.reuse, "__doc__") else ""
    assert "reuse(text=" in (doc or "") and "BEFORE" in doc
