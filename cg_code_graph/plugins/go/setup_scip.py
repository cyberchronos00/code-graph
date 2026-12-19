"""Install the scip-go indexer: checksum-verified release binary, else `go install`."""
from __future__ import annotations

import hashlib
import os
import platform
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

SCIP_GO_VERSION = "0.2.10"
RELEASE = f"https://github.com/scip-code/scip-go/releases/download/v{SCIP_GO_VERSION}"
GO_INSTALL = "github.com/scip-code/scip-go/cmd/scip-go@latest"


def asset_name() -> str | None:
    sysname, machine = platform.system(), platform.machine().lower()
    arch = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(machine)
    if sysname == "Linux" and arch in ("amd64", "arm64"):
        return f"scip-go-linux-{arch}.tar.gz"
    if sysname == "Darwin" and arch == "arm64":
        return "scip-go-darwin-arm64.tar.gz"
    return None


def find_scip_go() -> str | None:
    from ..native.runner import find_tool
    home = Path.home()
    return find_tool("CG_SCIP_GO", ["scip-go"], [home / ".local" / "bin", home / "go" / "bin"])


def find_go() -> str | None:
    from ...core.env import get as cg_env
    override = cg_env("GO")
    if override:
        return override if (Path(override).exists() or shutil.which(override)) else None
    return shutil.which("go")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _download(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(url, timeout=60) as r, dest.open("wb") as out:
        shutil.copyfileobj(r, out)


def install_release(bin_dir: Path | None = None) -> Path | None:
    """Download the release tarball for this OS/arch, verify `.sha256`, install `scip-go` into bin_dir."""
    name = asset_name()
    if name is None:
        return None
    bin_dir = Path(bin_dir or (Path.home() / ".local" / "bin"))
    dest = bin_dir / "scip-go"
    url = f"{RELEASE}/{name}"
    with tempfile.TemporaryDirectory(prefix="scip-go-") as td:
        tdir = Path(td)
        archive = tdir / name
        checksum = tdir / f"{name}.sha256"
        _download(url, archive)
        _download(url + ".sha256", checksum)
        want = checksum.read_text(encoding="utf-8", errors="replace").split()[0].strip()
        got = _sha256(archive)
        if not want or want != got:
            raise RuntimeError(f"scip-go checksum mismatch for {name}")
        with tarfile.open(archive, "r:gz") as tar:
            member = next((m for m in tar.getmembers() if Path(m.name).name == "scip-go" and m.isfile()), None)
            if member is None:
                raise RuntimeError(f"{name} has no scip-go binary")
            try:
                tar.extract(member, tdir, filter="data")
            except TypeError:
                tar.extract(member, tdir)
            extracted = tdir / member.name
        bin_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(extracted, dest)
        dest.chmod(dest.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return dest


def install_with_go() -> Path | None:
    go = find_go()
    if not go:
        return None
    env = dict(os.environ)
    subprocess.run([go, "install", GO_INSTALL], check=True, env=env)
    return Path(find_scip_go() or "")


def setup_go(quiet: bool = False) -> int:
    """`cg setup go`: install scip-go when missing. Heuristic indexing only needs tree-sitter-go."""
    go = find_go()
    if go:
        print(f"go: toolchain found ({go}).")
    else:
        print("go: no Go toolchain found. Install Go (https://go.dev/dl/) for exact mode.", file=sys.stderr)
    existing = find_scip_go()
    if existing:
        print(f"go: scip-go found ({existing}). Exact mode is on by default; turn it off with CG_GO_SCIP=0.")
        if not quiet:
            print("go: heuristic indexing uses tree-sitter-go and does not need scip-go.")
        return 0
    try:
        installed = install_release()
        if installed:
            print(f"go: installed scip-go {SCIP_GO_VERSION} ({installed}), checksum verified.")
            return 0
        print("go: no scip-go release binary for this OS/arch; trying `go install`.", file=sys.stderr)
    except Exception as e:  # noqa: BLE001
        print(f"go: release install failed ({e}); trying `go install`.", file=sys.stderr)
    if not go:
        print("go: scip-go not installed. Heuristic mode still works with tree-sitter-go.", file=sys.stderr)
        return 1
    try:
        install_with_go()
        found = find_scip_go()
        if found:
            print(f"go: installed scip-go with `go install` ({found}).")
            return 0
        print("go: `go install` finished but scip-go is not on PATH (add ~/go/bin).", file=sys.stderr)
        return 1
    except (subprocess.CalledProcessError, OSError) as e:
        print(f"go: `go install` failed: {e}", file=sys.stderr)
        return 1
