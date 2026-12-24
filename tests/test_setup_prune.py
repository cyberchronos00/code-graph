"""`cg setup --prune` keeps extractor installs used within --max-age-days (#98)."""
import os
import time
from pathlib import Path

from cg_code_graph.core import extractors


def _fake_spec(tmp_path, monkeypatch):
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "extract.mjs").write_text("// v1\n")
    (pkg / "package-lock.json").write_text('{"lockfileVersion": 3}\n')
    spec = extractors.Spec("typescript", pkg, ("extract.mjs", "package-lock.json"), "package-lock.json",
                           ("node_modules/typescript/package.json",), "npm", "TypeScript")
    monkeypatch.setitem(extractors.SPECS, "typescript", spec)
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    return pkg


def test_workdir_writes_last_used_stamp(tmp_path, monkeypatch):
    _fake_spec(tmp_path, monkeypatch)
    d = extractors.workdir("typescript")
    stamp = d / extractors.LAST_USED
    assert stamp.is_file()
    old = stamp.stat().st_mtime
    time.sleep(0.05)
    extractors.workdir("typescript")
    assert stamp.stat().st_mtime >= old


def test_prune_keeps_recent_last_used_and_all_forces(tmp_path, monkeypatch):
    _fake_spec(tmp_path, monkeypatch)
    cur = extractors.workdir("typescript")
    root = cur.parent
    recent, stale, bare = root / "typescript-aaaaaaaaaaaa", root / "php-bbbbbbbbbbbb", root / "dart-cccccccccccc"
    for d in (recent, stale, bare):
        d.mkdir(parents=True)
        (d / "x").write_text("12345")
    now = time.time()
    (recent / extractors.LAST_USED).touch()
    stale_stamp = stale / extractors.LAST_USED
    stale_stamp.touch()
    os.utime(stale_stamp, (now - 40 * 86400, now - 40 * 86400))
    gone = {p.name for p, _ in extractors.prune(now=now)}
    assert stale.name in gone and bare.name in gone
    assert recent.name not in gone and recent.exists() and cur.exists()
    # --all removes the recently used non-current directory too
    gone_all = {p.name for p, _ in extractors.prune(force_all=True, now=now)}
    assert recent.name in gone_all and not recent.exists() and cur.exists()


def test_prune_cli_max_age_and_all(tmp_path, monkeypatch):
    import subprocess
    import sys
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    root_ex = extractors.cache_root()
    root_ex.mkdir(parents=True)
    other = root_ex / "typescript-dddddddddddd"
    other.mkdir()
    (other / "f").write_text("x")
    (other / extractors.LAST_USED).touch()
    env = {**os.environ, "CG_CACHE": str(tmp_path / "cache")}
    root = Path(__file__).resolve().parent.parent
    dry = subprocess.run([sys.executable, "-m", "cg_code_graph.cli", "setup", "--prune", "--dry-run"],
                         capture_output=True, text=True, cwd=root, env=env)
    assert dry.returncode == 0, dry.stderr
    assert other.exists()
    forced = subprocess.run([sys.executable, "-m", "cg_code_graph.cli", "setup", "--prune", "--all"],
                            capture_output=True, text=True, cwd=root, env=env)
    assert forced.returncode == 0, forced.stderr
    assert not other.exists()
