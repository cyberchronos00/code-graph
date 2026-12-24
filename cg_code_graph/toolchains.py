"""User-directory exact-mode toolchains (#98): JDK, coursier / scip-java, and Swift via swiftly.

Installs land under the user cache (`<cache root>/tools`) and `~/.local/bin`. Nothing uses sudo.
Network is used only when `cg setup kotlin|java|swift` or `install.sh --with kotlin|swift` asks for it.
Tests replace `download` / `run_cmd` so the suite stays hermetic.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

from .core import cache

SCIP_JAVA_13 = "0.13.1"
SCIP_JAVA_14 = "0.14.2"
SCIP_JAVA_RELEASES = (
    (SCIP_JAVA_13, "Kotlin 2.2.0 - 2.2.10"),
    (SCIP_JAVA_14, "Kotlin 2.2.20+"),
)
JDK_FEATURE = 21
ADOPTIUM_ASSETS = (
    "https://api.adoptium.net/v3/assets/latest/{feature}/hotspot"
    "?architecture={arch}&image_type=jdk&os={os}&vendor=eclipse"
)
COURSIER_LAUNCHER = "https://github.com/coursier/launchers/raw/master/{name}"
SWIFTLY_LINUX = "https://download.swift.org/swiftly/linux/swiftly-{arch}.tar.gz"

# tests replace these
download = None
run_cmd = None


def tools_root() -> Path:
    return cache.root() / "tools"


def bin_dir() -> Path:
    return Path.home() / ".local" / "bin"


def stamp_used(path: Path) -> None:
    """Touch `<dir>/.last_used` so `cg setup --prune` can keep a recently used install."""
    d = path if path.is_dir() else path.parent
    try:
        d.mkdir(parents=True, exist_ok=True)
        (d / ".last_used").touch()
    except OSError:
        pass


def _download(url: str, dest: Path, timeout: float = 120) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if download is not None:
        download(url, dest)
        return
    req = urllib.request.Request(url, headers={"User-Agent": "cg-code-graph"})
    with urllib.request.urlopen(req, timeout=timeout) as r, dest.open("wb") as out:
        shutil.copyfileobj(r, out)


def _run(cmd: list[str], env: dict | None = None, cwd: Path | None = None) -> subprocess.CompletedProcess:
    if run_cmd is not None:
        return run_cmd(cmd, env=env, cwd=cwd)
    return subprocess.run(cmd, env=env, cwd=cwd, capture_output=True, text=True)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _chmod_x(path: Path) -> None:
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _os_arch() -> tuple[str, str]:
    sysname = platform.system()
    machine = platform.machine().lower()
    arch = {"x86_64": "x64", "amd64": "x64", "aarch64": "aarch64", "arm64": "aarch64"}.get(machine, machine)
    os_name = {"Linux": "linux", "Darwin": "mac", "Windows": "windows"}.get(sysname, sysname.lower())
    return os_name, arch


def user_jdk_home() -> Path | None:
    root = tools_root()
    if not root.is_dir():
        return None
    hits = sorted(p for p in root.glob("jdk-*") if (p / "bin" / "java").exists() or (p / "bin" / "java.exe").exists())
    return hits[-1] if hits else None


def find_user_java() -> str | None:
    home = user_jdk_home()
    if not home:
        return None
    for name in ("java", "java.exe"):
        p = home / "bin" / name
        if p.exists():
            stamp_used(home)
            return str(p)
    return None


def install_user_jdk(feature: int = JDK_FEATURE) -> Path | None:
    """Download a Temurin JDK tarball into `<cache>/tools/jdk-<feature>` when no JDK is on PATH."""
    existing = user_jdk_home()
    if existing:
        stamp_used(existing)
        return existing
    os_name, arch = _os_arch()
    meta_url = ADOPTIUM_ASSETS.format(feature=feature, arch=arch, os=os_name)
    with tempfile.TemporaryDirectory(prefix="cg-jdk-") as td:
        tdir = Path(td)
        meta_path = tdir / "assets.json"
        try:
            _download(meta_url, meta_path, timeout=30)
            assets = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            return None
        if not isinstance(assets, list) or not assets:
            return None
        binary = ((assets[0] or {}).get("binary") or {}).get("package") or {}
        link, checksum = binary.get("link"), (binary.get("checksum") or "").lower()
        name = binary.get("name") or "jdk-archive"
        if not link:
            return None
        archive = tdir / name
        try:
            _download(link, archive)
        except Exception:
            return None
        if checksum and _sha256(archive) != checksum:
            return None
        extract = tdir / "extract"
        extract.mkdir()
        try:
            if name.endswith(".zip"):
                with zipfile.ZipFile(archive) as zf:
                    zf.extractall(extract)
            else:
                with tarfile.open(archive, "r:*") as tar:
                    try:
                        tar.extractall(extract, filter="data")
                    except TypeError:
                        tar.extractall(extract)
        except Exception:
            return None
        home = _jdk_home_in(extract)
        if home is None:
            return None
        dest = tools_root() / f"jdk-{feature}"
        if dest.exists():
            shutil.rmtree(dest, ignore_errors=True)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(home), dest)
        stamp_used(dest)
        java = dest / "bin" / ("java.exe" if os_name == "windows" else "java")
        return dest if java.exists() else None


def _jdk_home_in(extract: Path) -> Path | None:
    for java in list(extract.rglob("bin/java")) + list(extract.rglob("bin/java.exe")):
        return java.parent.parent
    return None


def coursier_asset() -> str | None:
    sysname, machine = platform.system(), platform.machine().lower()
    arm = machine in ("aarch64", "arm64")
    x64 = machine in ("x86_64", "amd64")
    if sysname == "Linux" and x64:
        return "cs-x86_64-pc-linux.gz"
    if sysname == "Linux" and arm:
        return "cs-aarch64-pc-linux.gz"
    if sysname == "Darwin" and arm:
        return "cs-aarch64-apple-darwin.gz"
    if sysname == "Darwin" and x64:
        return "cs-x86_64-apple-darwin.gz"
    if sysname == "Windows" and x64:
        return "cs-x86_64-pc-win32.zip"
    return None


def find_cs() -> str | None:
    w = shutil.which("cs") or shutil.which("coursier")
    if w:
        return w
    for p in (bin_dir() / "cs", bin_dir() / "cs.exe", Path.home() / ".local" / "share" / "coursier" / "bin" / "cs"):
        if p.is_file():
            return str(p)
    return None


def install_coursier() -> str | None:
    found = find_cs()
    if found:
        return found
    asset = coursier_asset()
    if not asset:
        return None
    dest = bin_dir() / ("cs.exe" if asset.endswith(".zip") else "cs")
    with tempfile.TemporaryDirectory(prefix="cg-cs-") as td:
        tdir = Path(td)
        archive = tdir / asset
        try:
            _download(COURSIER_LAUNCHER.format(name=asset), archive)
        except Exception:
            return None
        payload = archive
        if asset.endswith(".gz"):
            import gzip
            payload = tdir / "cs"
            with gzip.open(archive, "rb") as src, payload.open("wb") as out:
                shutil.copyfileobj(src, out)
        elif asset.endswith(".zip"):
            with zipfile.ZipFile(archive) as zf:
                zf.extractall(tdir)
            cand = next((p for p in tdir.rglob("cs*.exe") if p.is_file()), None)
            if cand is None:
                return None
            payload = cand
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(payload, dest)
        if dest.suffix != ".exe":
            _chmod_x(dest)
    return str(dest) if dest.exists() else None


def install_scip_java_launcher(ver: str) -> Path | None:
    dest = bin_dir() / f"scip-java-{ver}"
    cmd = dest.with_suffix(dest.suffix + ".cmd") if os.name == "nt" else None
    if dest.is_file() and (os.name != "nt" or (cmd and cmd.is_file())):
        stamp_used(dest.parent)
        return dest
    tools_copy = Path.home() / "tools" / f"scip-java-{ver}" / "scip-java"
    if tools_copy.is_file():
        return tools_copy
    base = f"https://github.com/scip-code/scip-java/releases/download/v{ver}/scip-java-v{ver}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    part, sha = dest.with_name(dest.name + ".part"), dest.with_name(dest.name + ".sha256")
    try:
        _download(base, part)
        _download(base + ".sha256", sha)
        want = sha.read_text(encoding="utf-8", errors="replace").split()[0].strip().lower()
        got = _sha256(part)
        sha.unlink(missing_ok=True)
        if not want or want != got:
            part.unlink(missing_ok=True)
            return None
        part.replace(dest)
        if os.name != "nt":
            _chmod_x(dest)
        else:
            cmd.write_text(f'@echo off\r\njava -jar "%~dp0scip-java-{ver}" %*\r\n', encoding="ascii")
        stamp_used(dest.parent)
        return dest
    except Exception:
        part.unlink(missing_ok=True)
        sha.unlink(missing_ok=True)
        return None


def install_scip_java_with_cs(cs: str) -> bool:
    env = dict(os.environ)
    env["PATH"] = str(bin_dir()) + os.pathsep + env.get("PATH", "")
    jdk = user_jdk_home()
    if jdk:
        env["JAVA_HOME"] = str(jdk)
        env["PATH"] = str(jdk / "bin") + os.pathsep + env["PATH"]
    r = _run([cs, "install", "scip-java"], env=env)
    return r.returncode == 0


def setup_kotlin(quiet: bool = False, label: str = "kotlin") -> int:
    """`cg setup kotlin` / `java`: user-directory JDK, coursier, scip-java launchers. Heuristic mode needs none of this."""
    from .plugins.kotlin.exact import find_java, scip_java_candidates

    jdk = find_java()
    if jdk:
        if not quiet:
            print(f"{label}: JDK found ({jdk}). scip-java needs JDK 17+ (17, 21 or 25).")
    else:
        print(f"{label}: no JDK on PATH; downloading a Temurin {JDK_FEATURE} JDK into the user cache", file=sys.stderr)
        home = install_user_jdk()
        if home:
            os.environ["JAVA_HOME"] = str(home)
            os.environ["PATH"] = str(home / "bin") + os.pathsep + os.environ.get("PATH", "")
            print(f"{label}: JDK installed ({home}). scip-java needs JDK 17+ (17, 21 or 25).")
        else:
            print(f"{label}: could not install a user-directory JDK. Install JDK 17+ (https://adoptium.net) "
                  "into ~/tools or set JAVA_HOME. Heuristic indexing does not need a JDK.", file=sys.stderr)

    tools = scip_java_candidates()
    if tools:
        if not quiet:
            print(f"{label}: scip-java found ({tools[0]}).")
    else:
        cs = find_cs() or install_coursier()
        if cs:
            print(f"{label}: installing scip-java with coursier ({cs})")
            if not install_scip_java_with_cs(cs):
                print(f"{label}: `cs install scip-java` failed; installing the release launchers instead",
                      file=sys.stderr)
        else:
            print(f"{label}: coursier not installed and the launcher could not be downloaded; "
                  "installing the checksum-verified scip-java launchers", file=sys.stderr)

    installed = []
    for ver, _range in SCIP_JAVA_RELEASES:
        p = install_scip_java_launcher(ver)
        if p:
            installed.append(ver)
        else:
            print(f"{label}: scip-java {ver} launcher was not installed", file=sys.stderr)
    tools = scip_java_candidates()
    if tools or installed:
        print(f"{label}: exact mode runs the project's Gradle / Maven build; opt in with "
              "CG_KOTLIN_SCIP=1 or CG_JAVA_SCIP=1")
        if not quiet:
            print(f"{label}: heuristic indexing uses tree-sitter and does not need a JDK.")
        return 0
    print(f"{label}: scip-java not installed. Heuristic mode still works.", file=sys.stderr)
    return 1


def find_swiftly() -> str | None:
    w = shutil.which("swiftly")
    if w:
        return w
    home = Path.home()
    for p in (home / ".local" / "share" / "swiftly" / "bin" / "swiftly",
              home / ".swiftly" / "bin" / "swiftly",
              bin_dir() / "swiftly"):
        if p.is_file():
            return str(p)
    return None


def swiftly_swift() -> str | None:
    home = Path.home()
    for p in (home / ".local" / "share" / "swiftly" / "bin" / "swift",
              home / ".swiftly" / "bin" / "swift"):
        if p.is_file():
            return str(p)
    return None


def install_swiftly() -> str | None:
    found = find_swiftly()
    if found:
        return found
    if platform.system() != "Linux":
        return None
    machine = platform.machine().lower()
    arch = {"x86_64": "x86_64", "amd64": "x86_64", "aarch64": "aarch64", "arm64": "aarch64"}.get(machine)
    if not arch:
        return None
    url = SWIFTLY_LINUX.format(arch=arch)
    with tempfile.TemporaryDirectory(prefix="cg-swiftly-") as td:
        tdir = Path(td)
        archive = tdir / "swiftly.tar.gz"
        try:
            _download(url, archive)
            with tarfile.open(archive, "r:gz") as tar:
                try:
                    tar.extractall(tdir, filter="data")
                except TypeError:
                    tar.extractall(tdir)
        except Exception:
            return None
        binary = next((p for p in tdir.rglob("swiftly") if p.is_file()), None)
        if binary is None:
            return None
        dest_dir = Path.home() / ".local" / "share" / "swiftly" / "bin"
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / "swiftly"
        shutil.copy2(binary, dest)
        _chmod_x(dest)
        init = _run([str(dest), "init", "--quiet-shell-followup", "--assume-yes"],
                    env={**os.environ, "PATH": str(dest_dir) + os.pathsep + os.environ.get("PATH", "")})
        if init.returncode != 0:
            # older swiftly: `init` without --assume-yes
            _run([str(dest), "init", "--quiet-shell-followup"])
        return str(dest) if dest.exists() else None


def setup_swift(quiet: bool = False) -> int:
    """`cg setup swift`: install swiftly (Linux) and a Swift toolchain into the user directory."""
    from .plugins.swift.exact import find_swift

    swift = find_swift() or swiftly_swift()
    if swift:
        if not quiet:
            print(f"swift: toolchain found ({swift})")
        print("swift: exact mode builds the SwiftPM package with an index store; opt in with CG_SWIFT_INDEX=1")
        return 0
    if platform.system() == "Darwin":
        print("swift: install the Xcode command line tools: xcode-select --install", file=sys.stderr)
        print("swift: exact mode builds the SwiftPM package with an index store; opt in with CG_SWIFT_INDEX=1")
        return 1
    swiftly = find_swiftly() or install_swiftly()
    if not swiftly:
        print("swift: swiftly is unavailable. Install a Swift toolchain with swiftly "
              "(https://www.swift.org/install/linux/) or from https://www.swift.org/install/. "
              "Heuristic indexing does not need Swift.", file=sys.stderr)
        return 1
    print(f"swift: installing the latest toolchain with swiftly ({swiftly})")
    env = dict(os.environ)
    swiftly_bin = str(Path(swiftly).parent)
    env["PATH"] = swiftly_bin + os.pathsep + env.get("PATH", "")
    r = _run([swiftly, "install", "latest", "--assume-yes"], env=env)
    if r.returncode != 0:
        r = _run([swiftly, "install", "latest"], env=env)
    found = find_swift() or swiftly_swift()
    if found:
        stamp_used(Path(swiftly).parent)
        print(f"swift: toolchain installed ({found})")
        print("swift: exact mode builds the SwiftPM package with an index store; opt in with CG_SWIFT_INDEX=1")
        print(f"swift: add {swiftly_bin} to PATH if `swift` is not found")
        return 0
    print("swift: swiftly did not install a toolchain. Heuristic indexing does not need Swift. "
          "Retry: swiftly install latest", file=sys.stderr)
    if r.stderr:
        print(r.stderr[-500:], file=sys.stderr)
    return 1
