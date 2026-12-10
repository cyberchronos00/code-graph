"""Published and compiled web assets of a PHP app (Filament / vendor:publish / Vite build output) are generated files:
kept out of the TypeScript coverage count instead of showing up as unmapped; a hand-written script next to them still
counts, and `include:` brings a docs directory with a contract file into the graph."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cg_code_graph.indexer import index_project  # noqa: E402
from test_generated import classify, reason, write  # noqa: E402

from cg_code_graph.core import extractors  # noqa: E402

needs_ts = pytest.mark.skipif(not (shutil.which("node") and extractors.status("typescript")["installed"]),
                              reason="node + the TypeScript extractor are needed")

APP = {
    "composer.json": '{"require": {"laravel/framework": "^11.0"}, "autoload": {"psr-4": {"App\\\\": "app/"}}}',
    "artisan": "",
    "package.json": '{"private": true, "devDependencies": {"vite": "^7.0.0"}}',
    "app/Thing.php": "<?php\nnamespace App;\nclass Thing {}\n",
    "resources/js/app.js": "export const hello = () => 1;\n",
    "public/js/filament/filament/app.js": "(()=>{var a=1,b=2;console.log(a+b)})();\n",
    "public/js/filament/forms/components/select.js": "(()=>{var s=1})();\n",
    "public/css/filament/filament/app.css": "a{color:red}\n",
    "ai-docs/contract.ts": "export type Money = { amount: number };\n",
}


def test_path_rules_name_the_reason(tmp_path):
    clf = classify(tmp_path, APP)
    assert reason(clf, "public/js/filament/forms/components/select.js") == ("generated", "Filament published assets (filament:assets)")
    assert reason(clf, "web/public/build/assets/app-1a2b.js")[1] == "Vite build output (public/build/)"
    assert reason(clf, "public/vendor/telescope/app.js")[1] == "published package assets (vendor:publish)"
    # hand-written code in public/ and the app's own scripts are not classified
    assert reason(clf, "public/js/site.js") is None and reason(clf, "resources/js/app.js") is None


def _coverage(root: Path, db: Path, *extra) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "cg_code_graph.cli", "coverage", "--db", str(db), *extra], cwd=root,
                          capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(ROOT)})


def _ts(root: Path, db: Path) -> tuple[dict, dict]:
    out = _coverage(root, db, "--json")
    assert out.returncode == 0, out.stderr
    cov = next(iter(json.loads(out.stdout).values()))
    return next(e for e in cov["languages"] if e["language"] == "typescript"), cov


@needs_ts
def test_coverage_counts_only_hand_written_files(tmp_path):
    root = write(tmp_path / "app", APP)
    db = tmp_path / "g.db"
    index_project(root, db, "app")
    ts, cov = _ts(root, db)
    assert (ts["discovered"], ts["indexed"], ts["unmapped"]) == (2, 1, 1)          # app.js, and the docs contract
    assert ts["paths"]["unmapped"] == ["ai-docs/contract.ts"]
    assert cov["generated"]["files"] == 2          # the two .js bundles (CSS is not source)
    assert "Filament published assets (filament:assets)" in _coverage(root, db, "--details").stdout


@needs_ts
def test_include_brings_the_docs_contract_in(tmp_path):
    root = write(tmp_path / "app", {**APP, ".cg.yaml": "include: [ai-docs]\n"})
    db = tmp_path / "g.db"
    index_project(root, db, "app")
    ts, _ = _ts(root, db)
    assert (ts["discovered"], ts["indexed"], ts["unmapped"]) == (2, 2, 0)
