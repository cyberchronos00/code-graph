"""Newer-release notice (#98): opt-in, hermetic. Default CLI / check() never contacts PyPI."""
import json
import subprocess
import sys
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cg_code_graph import update_check as U  # noqa: E402


@pytest.fixture
def cache_env(monkeypatch, tmp_path):
    for k in ("CG_NO_UPDATE_CHECK", "CG_CHECK_UPDATES", "CI"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    calls = []

    def fake(timeout=U.TIMEOUT):
        calls.append(timeout)
        return fake.latest
    fake.latest = "0.30.0"
    monkeypatch.setattr(U, "fetch_latest", fake)
    return fake, calls, tmp_path / "cache" / "update-check.json"


def test_versions():
    assert U.is_newer("0.24.0", "0.23.2") and U.is_newer("1.0", "0.99.9") and U.is_newer("0.23.10", "0.23.9")
    assert not U.is_newer("0.23.2", "0.23.2") and not U.is_newer("0.23.1", "0.23.2")
    assert not U.is_newer("0.24.0rc1", "0.23.2") and not U.is_newer(None, "0.23.2") and not U.is_newer("0.24.0", "0.24.0.dev1")


def test_default_makes_zero_network_calls(cache_env, monkeypatch):
    fake, calls, path = cache_env

    def boom(*a, **k):
        raise AssertionError("default update check must not open a network connection")
    monkeypatch.setattr(urllib.request, "urlopen", boom)
    r = U.check("0.23.2", now=1000.0)
    assert r["disabled"] == "opt-in" and r["latest"] is None and calls == [] and not path.exists()
    assert U.notice(r) is None


def test_opt_in_fetches_once_then_caches(cache_env, monkeypatch):
    fake, calls, path = cache_env
    monkeypatch.setenv("CG_CHECK_UPDATES", "1")
    r = U.check("0.23.2", now=1000.0)
    assert r["source"] == "pypi" and r["latest"] == "0.30.0" and r["newer"] and len(calls) == 1
    assert json.loads(path.read_text()) == {"latest": "0.30.0", "checked_at": 1000.0}
    assert U.check("0.23.2", now=1000.0 + U.MAX_AGE - 1)["source"] == "cache" and len(calls) == 1
    fake.latest = "0.31.0"
    assert U.check("0.23.2", now=1000.0 + U.MAX_AGE + 1)["latest"] == "0.31.0" and len(calls) == 2
    assert "cg 0.31.0 is available (this is 0.23.2)" in U.notice(U.check("0.23.2", network=False))


def test_flag_opt_in(cache_env):
    fake, calls, path = cache_env
    r = U.check("0.23.2", now=5.0, check_updates=True)
    assert r["source"] == "pypi" and len(calls) == 1 and path.exists()


def test_offline_is_silent(cache_env, monkeypatch):
    fake, calls, path = cache_env
    monkeypatch.setenv("CG_CHECK_UPDATES", "1")
    fake.latest = None    # offline / timeout / bad JSON
    r = U.check("0.23.2", now=5.0)
    assert r["latest"] is None and not r["newer"] and U.notice(r) is None and not path.exists()
    path.parent.mkdir(parents=True)
    path.write_text("{not json")
    assert U.check("0.23.2", now=5.0)["newer"] is False


def test_cache_only_never_fetches(cache_env):
    fake, calls, path = cache_env
    assert U.check("0.23.2", network=False)["source"] == "none" and calls == []


@pytest.mark.parametrize("var,val", [("CG_NO_UPDATE_CHECK", "1")])
def test_force_disabled(cache_env, monkeypatch, var, val):
    fake, calls, path = cache_env
    monkeypatch.setenv("CG_CHECK_UPDATES", "1")
    monkeypatch.setenv(var, val)
    r = U.check("0.23.2")
    assert r["disabled"] and r["latest"] is None and calls == [] and not path.exists()


def test_fetch_latest_failure_returns_none(monkeypatch):
    def boom(*a, **k):
        raise OSError("offline")
    monkeypatch.setattr(urllib.request, "urlopen", boom)
    assert U.fetch_latest(0.01) is None


def test_version_and_doctor_cli_show_cached_notice(tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "update-check.json").write_text(json.dumps({"latest": "99.0.0", "checked_at": 4e9}))
    env = {k: v for k, v in __import__("os").environ.items()
           if k not in ("CG_NO_UPDATE_CHECK", "CG_CHECK_UPDATES", "CI", "PYTEST_CURRENT_TEST")}
    env["CG_CACHE"] = str(cache)
    out = subprocess.run([sys.executable, "-m", "cg_code_graph.cli", "--version"], capture_output=True, text=True, env=env, cwd=ROOT)
    assert out.returncode == 0 and out.stdout.splitlines()[1].startswith("cg 99.0.0 is available")
    import time
    (cache / "update-check.json").write_text(json.dumps({"latest": "99.0.0", "checked_at": time.time()}))
    doc = subprocess.run([sys.executable, "-m", "cg_code_graph.cli", "doctor"], capture_output=True, text=True, env=env, cwd=ROOT)
    assert "newer release: cg 99.0.0 is available" in doc.stdout
    env["CG_NO_UPDATE_CHECK"] = "1"
    out = subprocess.run([sys.executable, "-m", "cg_code_graph.cli", "--version"], capture_output=True, text=True, env=env, cwd=ROOT)
    assert out.stdout.strip().splitlines() == [out.stdout.strip().splitlines()[0]]


def test_cli_default_does_not_fetch(tmp_path, monkeypatch):
    env = {k: v for k, v in __import__("os").environ.items()
           if k not in ("CG_NO_UPDATE_CHECK", "CG_CHECK_UPDATES", "CI")}
    env["CG_CACHE"] = str(tmp_path / "cache")
    # a sitecustomize-style guard: wrap the module after import in a subprocess via env is not enough,
    # so run a tiny interpreter snippet that patches urlopen before importing cg.
    code = (
        "import urllib.request, sys\n"
        "def boom(*a, **k):\n"
        "    raise AssertionError('network')\n"
        "urllib.request.urlopen = boom\n"
        "from cg_code_graph.cli import main\n"
        "sys.argv = ['cg', '--version']\n"
        "raise SystemExit(main(['--version']))\n"
    )
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, cwd=ROOT)
    assert r.returncode == 0, r.stderr
    assert r.stdout.startswith("cg ")
    r = subprocess.run([sys.executable, "-c", code.replace("['--version']", "['doctor']").replace(
        "sys.argv = ['cg', '--version']", "sys.argv = ['cg', 'doctor']")],
                       capture_output=True, text=True, env=env, cwd=ROOT)
    assert r.returncode == 0, r.stderr
    assert "cg " in r.stdout
