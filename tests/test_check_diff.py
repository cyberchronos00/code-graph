"""`cg check --diff` / `--since`: structural diff gate. Fixtures are temp git repos."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from cg_code_graph.indexer import index_project

ROOT = Path(__file__).resolve().parents[1]
G = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="git not installed")

PY = {
    "pyproject.toml": '[project]\nname = "gate"\nversion = "0"\n\n[tool.pytest.ini_options]\ntestpaths = ["tests"]\n',
    ".gitignore": "out/\n*.db\n",
    "app/__init__.py": "",
    "app/util.py": "def add(a, b):\n    return a + b\n\n\ndef orphan():\n    return 7\n",
    "app/svc.py": "from app.util import add, orphan\n\ndef total():\n    return add(1, 2) + orphan()\n",
    "tests/test_svc.py": "from app.svc import total\n\ndef test_total():\n    assert total() == 10\n",
}


def _git(repo: Path, *args):
    subprocess.run(["git", "-C", str(repo), *G, *args], check=True, capture_output=True)


def _write(root: Path, files: dict) -> Path:
    for rel, body in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    return root


def _repo(tmp: Path, files: dict | None = None, name: str = "gate") -> Path:
    r = _write(tmp / name, files or PY)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=r, check=True)
    _git(r, "add", ".")
    _git(r, "commit", "-qm", "A")
    (r / "out").mkdir()
    index_project(r, r / "out/graph.db", name)
    return r


def _cg(cwd, *args):
    e = {**os.environ, "PYTHONPATH": str(ROOT)}
    e.pop("CG_OVERLAY", None)
    return subprocess.run([sys.executable, "-m", "cg_code_graph.cli", *map(str, args)],
                          cwd=cwd, capture_output=True, text=True, env=e)


def _edit(repo: Path, rel: str, old: str, new: str):
    p = repo / rel
    p.write_text(p.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    return _repo(tmp_path)


def _json(proc):
    assert proc.stdout.strip(), proc.stderr
    return json.loads(proc.stdout)


def test_clean_diff_passes_without_errors(repo):
    _edit(repo, "app/util.py", "return a + b", "return a + b + 0")
    p = _cg(repo, "check", "--diff", "--format", "json")
    data = _json(p)
    assert p.returncode == 0, p.stderr + p.stdout
    assert data["ok"] is True and data["mode"] == "diff"
    errors = [f for f in data["findings"] if f["severity"] == "error"]
    assert errors == []
    assert "affected_tests" in data
    assert data["affected_tests"]["tests"]
    assert any("test_total" in (t.get("name") or "") for t in data["affected_tests"]["tests"])


def test_legacy_check_unchanged_without_diff(repo):
    _edit(repo, "app/util.py", "return a + b", "return a + b + 0")
    p = _cg(repo, "check", "--base", "main")
    assert "check: PASS" in p.stdout or "check: FAIL" in p.stdout
    assert "fail-on" not in p.stdout
    js = _cg(repo, "check", "--base", "main", "--json")
    data = _json(js)
    assert "findings_new" in data["counts"]
    assert data.get("mode") != "diff"


def test_signature_mismatch_unupdated_caller(repo):
    _edit(repo, "app/util.py", "def add(a, b):", "def add(a, b, c):")
    _edit(repo, "app/util.py", "return a + b", "return a + b + c")
    p = _cg(repo, "check", "--diff", "--format", "json")
    data = _json(p)
    assert p.returncode == 1, p.stderr + p.stdout
    rules = {f["rule"] for f in data["findings"]}
    assert "signature_mismatch" in rules
    assert any("add" in (f.get("message") or "") for f in data["findings"])


def test_signature_updated_caller_is_clean(repo):
    _edit(repo, "app/util.py", "def add(a, b):", "def add(a, b, c=0):")
    _edit(repo, "app/util.py", "return a + b", "return a + b + c")
    p = _cg(repo, "check", "--diff", "--format", "json")
    data = _json(p)
    assert "signature_mismatch" not in {f["rule"] for f in data["findings"]}
    errors = [f for f in data["findings"] if f["severity"] == "error"]
    assert errors == [], errors


def test_renamed_callee_dangling_caller(repo):
    _edit(repo, "app/util.py", "def add(", "def plus(")
    p = _cg(repo, "check", "--diff", "--format", "json")
    data = _json(p)
    assert p.returncode == 1, p.stderr + p.stdout
    rules = {f["rule"] for f in data["findings"]}
    assert "dangling_reference" in rules or "signature_mismatch" in rules


def test_dead_export_when_last_caller_drops(repo):
    _edit(repo, "app/svc.py", "from app.util import add, orphan", "from app.util import add")
    _edit(repo, "app/svc.py", "return add(1, 2) + orphan()", "return add(1, 2)")
    p = _cg(repo, "check", "--diff", "--fail-on", "warning", "--format", "json")
    data = _json(p)
    rules = {f["rule"] for f in data["findings"]}
    assert "dead_export" in rules
    assert p.returncode == 1


def test_new_cycle(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    files = {
        **PY,
        "app/a.py": "from app.b import bee\n\ndef aye():\n    return bee()\n",
        "app/b.py": "def bee():\n    return 1\n",
        "app/svc.py": "from app.util import add, orphan\nfrom app.a import aye\n\n"
                      "def total():\n    return add(1, 2) + orphan() + aye()\n",
        "tests/test_svc.py": "from app.svc import total\n\ndef test_total():\n    assert total() == 11\n",
    }
    r = _repo(tmp_path, files)
    _edit(r, "app/b.py", "def bee():\n    return 1\n",
          "from app.a import aye\n\ndef bee():\n    return 1\n")
    p = _cg(r, "check", "--diff", "--format", "json")
    data = _json(p)
    assert p.returncode == 1, p.stderr + p.stdout
    assert "dependency_cycle" in {f["rule"] for f in data["findings"]}


def test_boundary_rule(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    files = {
        **PY,
        ".cg.yaml": "boundaries:\n  - from: app/api/**\n    forbid: app/db/**\n"
                    "    message: API must not import DB\n    severity: error\n",
        "app/db/__init__.py": "",
        "app/db/store.py": "def ping():\n    return 1\n",
        "app/api/__init__.py": "",
        "app/api/handlers.py": "def handle():\n    return 0\n",
    }
    r = _repo(tmp_path, files)
    (r / "app/api/handlers.py").write_text(
        "from app.db.store import ping\n\ndef handle():\n    return ping()\n", encoding="utf-8")
    p = _cg(r, "check", "--diff", "--format", "json")
    data = _json(p)
    assert p.returncode == 1, p.stderr + p.stdout
    hits = [f for f in data["findings"] if f["rule"] == "forbidden_import"]
    assert hits
    assert "API must not import DB" in hits[0]["message"]


def test_boundary_clean_when_allowed(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    files = {
        **PY,
        ".cg.yaml": "forbidden_imports:\n  - {from: app/api/**, forbid: app/db/**}\n",
        "app/api/__init__.py": "",
        "app/api/handlers.py": "def handle():\n    return 0\n",
    }
    r = _repo(tmp_path, files)
    _edit(r, "app/api/handlers.py", "return 0", "return 1")
    p = _cg(r, "check", "--diff", "--format", "json")
    data = _json(p)
    assert "forbidden_import" not in {f["rule"] for f in data["findings"]}
    assert p.returncode == 0, p.stderr + p.stdout


def test_route_contract_mismatch(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    files = {
        "requirements.txt": "flask\nrequests\n",
        "pyproject.toml": '[project]\nname = "web"\nversion = "0"\n\n[tool.pytest.ini_options]\ntestpaths = ["tests"]\n',
        ".gitignore": "out/\n",
        "app/__init__.py": "",
        "app/api.py": "from flask import Flask\napp = Flask(__name__)\n\n"
                      "@app.get('/items')\ndef items():\n    return {'ok': True}\n",
        "app/client.py": "import requests\n\ndef load():\n    return requests.get('/items')\n",
        "tests/test_load.py": "from app.client import load\n\ndef test_load():\n    assert load is not None\n",
    }
    r = _repo(tmp_path, files, name="web")
    _edit(r, "app/api.py", "/items", "/items/v2")
    p = _cg(r, "check", "--diff", "--format", "json")
    data = _json(p)
    assert p.returncode == 1, p.stderr + p.stdout
    assert "contract_mismatch" in {f["rule"] for f in data["findings"]}


def test_dto_field_contract_mismatch(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    files = {
        **PY,
        "app/dto.py": "class Item:\n    def __init__(self, name):\n        self.name = name\n",
        "app/use.py": "from app.dto import Item\n\ndef show(it: Item):\n    return it.name\n",
        "tests/test_show.py": "from app.dto import Item\nfrom app.use import show\n\n"
                              "def test_show():\n    assert show(Item('a')) == 'a'\n",
    }
    r = _repo(tmp_path, files)
    _edit(r, "app/dto.py", "self.name", "self.title")
    p = _cg(r, "check", "--diff", "--format", "json")
    data = _json(p)
    assert "contract_mismatch" in {f["rule"] for f in data["findings"]}, data["findings"]
    assert p.returncode == 1


def test_untested_change_is_warning(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    files = {
        **PY,
        "app/lonely.py": "def lonely():\n    return 0\n",
    }
    r = _repo(tmp_path, files)
    _edit(r, "app/lonely.py", "return 0", "return 1")
    warn = _cg(r, "check", "--diff", "--fail-on", "warning", "--format", "json")
    data = _json(warn)
    assert "untested_change" in {f["rule"] for f in data["findings"]}
    assert warn.returncode == 1
    err_gate = _cg(r, "check", "--diff", "--fail-on", "error", "--format", "json")
    assert err_gate.returncode == 0, err_gate.stderr + err_gate.stdout
    none = _cg(r, "check", "--diff", "--fail-on", "none", "--format", "json")
    assert none.returncode == 0


def test_since_sha_and_range(repo):
    sha = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
    _edit(repo, "app/util.py", "def add(a, b):", "def add(a, b, c):")
    _edit(repo, "app/util.py", "return a + b", "return a + b + c")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "B")
    index_project(repo, repo / "out/graph.db", "gate")
    p = _cg(repo, "check", "--since", sha, "--format", "json")
    data = _json(p)
    assert p.returncode == 1, p.stderr + p.stdout
    assert data["since"] == sha
    rng = _cg(repo, "check", "--diff", f"{sha}..HEAD", "--format", "json")
    assert rng.returncode == 1, rng.stderr + rng.stdout


def test_sarif_output(repo):
    _edit(repo, "app/util.py", "def add(a, b):", "def add(a, b, c):")
    _edit(repo, "app/util.py", "return a + b", "return a + b + c")
    p = _cg(repo, "check", "--diff", "--format", "sarif")
    data = _json(p)
    assert data["version"] == "2.1.0"
    assert data["runs"][0]["tool"]["driver"]["name"] == "cg"
    assert data["runs"][0]["results"]
    assert data["runs"][0]["results"][0]["ruleId"].startswith("cg.check.")


def test_text_output_lists_affected_tests(repo):
    _edit(repo, "app/util.py", "return a + b", "return a + b + 0")
    p = _cg(repo, "check", "--diff")
    assert p.returncode == 0, p.stderr + p.stdout
    assert "affected tests:" in p.stdout
    assert "check: PASS" in p.stdout


def test_new_enum_case_hits_catch_all(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    files = {
        "pyproject.toml": '[project]\nname = "en"\nversion = "0"\n',
        ".gitignore": "out/\n",
        "app/__init__.py": "",
        "app/status.py": (
            "from enum import Enum\n\n"
            "class Status(Enum):\n"
            "    OPEN = 1\n"
            "    CLOSED = 2\n\n"
            "def handle(s):\n"
            "    match s:\n"
            "        case Status.OPEN:\n"
            "            return 1\n"
            "        case Status.CLOSED:\n"
            "            return 2\n"
            "        case _:\n"
            "            return 0\n"
        ),
    }
    r = _repo(tmp_path, files, name="en")
    src = (r / "app/status.py").read_text(encoding="utf-8")
    (r / "app/status.py").write_text(src.replace("    CLOSED = 2\n", "    CLOSED = 2\n    PENDING = 3\n"),
                                    encoding="utf-8")
    p = _cg(r, "check", "--diff", "--fail-on", "warning", "--format", "json")
    data = _json(p)
    assert any(f["rule"] == "enum_catch_all" for f in data["findings"]), data["findings"]
    assert p.returncode == 1


def test_auto_refresh_flag_accepted(repo):
    _edit(repo, "app/util.py", "return a + b", "return a + b + 0")
    p = _cg(repo, "check", "--diff", "--auto-refresh", "--format", "json")
    assert p.returncode == 0, p.stderr + p.stdout


def test_config_validate_boundaries(tmp_path):
    from cg_code_graph.config import ConfigError, parse
    cfg = parse({"boundaries": [{"from": "a/**", "forbid": "b/**", "severity": "warning"}]})
    assert cfg["boundaries"][0]["severity"] == "warning"
    with pytest.raises(ConfigError):
        parse({"boundaries": [{"from": "a/**"}]})
