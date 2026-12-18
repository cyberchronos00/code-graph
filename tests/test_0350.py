"""0.35.0: cg stale entry points, Nuxt directory-prefixed component names, TS/JS READS_CONST, cg verify --pr-head."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cg_code_graph.core.extractors import status as extractor_status
from cg_code_graph.indexer import index_project

ROOT = Path(__file__).resolve().parents[1]
GIT = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
OLD = "2024-01-10T10:00:00+00:00"
needs_git = pytest.mark.skipif(not shutil.which("git"), reason="git not installed")
needs_ts = pytest.mark.skipif(not (shutil.which("node") and extractor_status("typescript")["installed"]),
                              reason="node + the TypeScript extractor are needed")
needs_php = pytest.mark.skipif(not shutil.which("php"), reason="php not installed")


def _git(r, *args, date=None, check=True):
    env = {**os.environ}
    if date:
        env.update(GIT_AUTHOR_DATE=date, GIT_COMMITTER_DATE=date)
    return subprocess.run(["git", "-C", str(r), *GIT, *args], check=check, capture_output=True, text=True, env=env)


def _cg(cwd, *args, env=None):
    e = {**os.environ, "PYTHONPATH": str(ROOT), "CG_CACHE": str(Path(cwd).parent / "cache"), **(env or {})}
    e.pop("CG_OVERLAY", None)
    return subprocess.run([sys.executable, "-m", "cg_code_graph.cli", *map(str, args)], cwd=cwd, capture_output=True,
                          text=True, env=e)


def _write(base: Path, files: dict):
    for rel, body in files.items():
        (base / rel).parent.mkdir(parents=True, exist_ok=True)
        (base / rel).write_text(body)


def _init(r: Path, date=None):
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=r, check=True)
    _git(r, "add", ".")
    _git(r, "commit", "-qm", "A", date=date)


# ------------------------------------------------------------------ stale entry points
@needs_git
@needs_php
def test_stale_labels_entry_points_not_unused(tmp_path):
    r = tmp_path / "app"
    _write(r, {
        "composer.json": '{"require": {"laravel/framework": "^11.0"}, "autoload": {"psr-4": {"App\\\\": "app/"}}}',
        "artisan": "",
        "app/Http/Controllers/ReportController.php": "<?php\nnamespace App\\Http\\Controllers;\n\nclass ReportController\n{\n"
                                                     "    public function index() { return []; }\n}\n",
        "routes/api.php": "<?php\nuse App\\Http\\Controllers\\ReportController;\nuse Illuminate\\Support\\Facades\\Route;\n\n"
                          "Route::get('/reports', [ReportController::class, 'index']);\n",
        "app/Support/Legacy.php": "<?php\nnamespace App\\Support;\n\nfunction orphan_helper() { return 1; }\n",
    })
    _init(r, OLD)
    (r / "out").mkdir()
    index_project(r, r / "out/graph.db", "app")
    res = json.loads(_cg(r, "stale", "--db", "out/graph.db", "--json", "--limit", "0").stdout)
    rows = {s["name"]: s for g in res["modules"] for s in g["symbols"]}
    ctrl = [s for n, s in rows.items() if "ReportController" in n or n.endswith("index")]
    assert ctrl and all(s["label"] != "likely unused" for s in ctrl), rows
    assert any(s["label"] == "entry point (old)" for s in ctrl), rows
    orph = [s for n, s in rows.items() if "orphan_helper" in n]
    assert orph and orph[0]["label"] == "likely unused", rows


# ------------------------------------------------------------------ Nuxt directory-prefixed names
@needs_ts
def _nuxt(tmp_path, prepared: bool, name: str):
    r = tmp_path / name
    _write(r, {
        "package.json": '{"name": "n", "private": true, "dependencies": {"nuxt": "^3.12.0", "vue": "^3.4.0"}}',
        "tsconfig.json": '{"extends": "./.nuxt/tsconfig.json"}',
        "nuxt.config.ts": "export default defineNuxtConfig({})\n",
        "components/foo/Bar.vue": "<template><div/></template>\n",
        "pages/index.vue": "<template>\n<div>\n<FooBar/>\n<foo-bar/>\n<LazyFooBar/>\n<Bar/>\n</div>\n</template>\n",
    })
    if prepared:
        _write(r, {".nuxt/types/components.d.ts":
                   "declare module 'vue' {\n  export interface GlobalComponents {\n"
                   "    Bar: typeof import(\"../../components/foo/Bar.vue\")['default']\n"
                   "    LazyBar: LazyComponent<typeof import(\"../../components/foo/Bar.vue\")['default']>\n  }\n}\n",
                   ".nuxt/tsconfig.json": "{}", ".nuxt/tsconfig.app.json": '{"extends": "./.nuxt/tsconfig.json"}'})
    (r / "out").mkdir()
    index_project(r, r / "out/graph.db", "n")
    return r


@pytest.mark.parametrize("prepared", [False, True])
def test_nuxt_directory_prefixed_component_tags_resolve(tmp_path, prepared):
    import sqlite3
    r = _nuxt(tmp_path, prepared, f"n{int(prepared)}")
    c = sqlite3.connect(r / "out/graph.db")
    got = {a and json.loads(a).get("tag"): d for d, a in c.execute(
        "SELECT dst, attrs FROM edges WHERE kind='RENDERS' AND src='page:pages/index.vue'")}
    for tag in ("FooBar", "foo-bar", "LazyFooBar", "Bar"):
        assert got.get(tag) == "component:components/foo/Bar.vue", (prepared, got)
    from cg_code_graph.core.store import GraphStore
    from cg_code_graph.vue_names import components_named
    assert components_named(GraphStore(str(r / "out/graph.db")), "FooBar") == ["component:components/foo/Bar.vue"]


# ------------------------------------------------------------------ TS READS_CONST
@needs_ts
def test_ts_reads_const(tmp_path):
    import sqlite3
    r = tmp_path / "ts"
    _write(r, {"package.json": '{"name": "t"}', "tsconfig.json": "{}",
               "src/c.ts": "export const MAX = 3\nexport enum Color { Red, Blue }\n"
                           "export const STATUS = { Open: 'open', Closed: 'closed' } as const\n",
               "src/use.ts": "import { MAX, Color, STATUS } from './c'\n"
                             "export function f() { return MAX + Color.Red + (STATUS.Open === 'open' ? 1 : 0) }\n"})
    _init(r)
    (r / "out").mkdir()
    index_project(r, r / "out/graph.db", "t")
    c = sqlite3.connect(r / "out/graph.db")
    reads = {d for (d,) in c.execute("SELECT dst FROM edges WHERE kind='READS_CONST' AND src='function:src/use.ts#f'")}
    assert {"constant:src/c.ts#MAX", "enum_case:src/c.ts#Color.Red", "constant:src/c.ts#STATUS.Open"} <= reads, reads
    for spec in ("MAX", "Color.Red", "STATUS.Open"):
        p = _cg(r, "readers", spec, "--db", "out/graph.db")
        assert p.returncode == 0 and "f" in p.stdout, (spec, p.stdout, p.stderr)
    (r / "src/c.ts").write_text((r / "src/c.ts").read_text().replace("MAX = 3", "MAX = 4"))
    p = _cg(r, "diff-impact", "HEAD", "--db", "out/graph.db")
    assert "(reads const)" in p.stdout, p.stdout


# ------------------------------------------------------------------ verify --pr-head
@needs_git
@needs_ts
def test_verify_pr_head_uses_the_pr_code(tmp_path):
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    src = tmp_path / "src"
    src.mkdir()
    _write(src, {"package.json": '{"name": "f", "private": true}', "tsconfig.json": "{}",
                 "composables/useOrders.ts": "export function useOrders() {\n  return 1\n}\n"})
    _init(src)
    _git(src, "remote", "add", "origin", str(remote))
    _git(src, "push", "-q", "origin", "main")
    _git(src, "checkout", "-q", "-b", "feature")
    (src / "composables/useOrders.ts").write_text("export function useOrders() {\n  return 2 /*pr*/\n}\n")
    _git(src, "commit", "-qam", "PR")
    _git(src, "push", "-q", "origin", "feature:refs/pull/7/head")
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(remote), str(clone)], check=True)
    (clone / "out").mkdir()
    index_project(clone, clone / "out/graph.db", "f")
    (tmp_path / "plan.md").write_text("```cg-plan\nchange: useOrders\n```\n")
    before = _git(clone, "rev-parse", "HEAD").stdout
    plain = json.loads(_cg(clone, "verify", "--issue", tmp_path / "plan.md", "--db", "out/graph.db", "--json").stdout)
    assert next(i for i in plain["items"] if i["spec"] == "useOrders")["status"] == "missing"
    p = _cg(clone, "verify", "--issue", tmp_path / "plan.md", "--pr", "7", "--pr-head", "--db", "out/graph.db", "--json")
    assert p.stdout, p.stderr
    res = json.loads(p.stdout)
    assert next(i for i in res["items"] if i["spec"] == "useOrders")["status"] in ("done", "untested"), (res["items"], p.stderr)
    assert res["pr_head"]["pr"] == "7"
    assert _git(clone, "rev-parse", "HEAD").stdout == before
    assert len(_git(clone, "worktree", "list").stdout.splitlines()) == 1
    assert _git(remote, "for-each-ref", "--format=%(refname)").stdout.split() == ["refs/heads/main", "refs/pull/7/head"]
