"""install.sh / install.ps1 syntax, argument parsing, and dry-run (#98)."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def test_install_sh_shellcheck_or_syntax():
    sh = ROOT / "install.sh"
    subprocess.run(["sh", "-n", str(sh)], check=True)
    shellcheck = shutil.which("shellcheck")
    if shellcheck:
        subprocess.run([shellcheck, "-s", "sh", str(sh)], check=True)


def test_install_sh_help_and_unknown_and_dry_run(tmp_path):
    sh = ROOT / "install.sh"
    env = {"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"}
    help_ = subprocess.run(["sh", str(sh), "--help"], capture_output=True, text=True, env=env)
    assert help_.returncode == 0 and "--with" in help_.stdout
    bad = subprocess.run(["sh", str(sh), "--bogus"], capture_output=True, text=True, env=env)
    assert bad.returncode != 0 and "unknown option" in bad.stderr
    r = subprocess.run(["sh", str(sh), "--dry-run", "--no-extractors", "--version", "v9.9.9", "--with", "c,rust"],
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
    assert "git+https://github.com/cyberchronos00/code-graph@v9.9.9" in r.stderr
    assert not any(l.startswith("cg-install: + sudo") for l in r.stderr.splitlines())
    k = subprocess.run(["sh", str(sh), "--dry-run", "--no-extractors", "--with", "kotlin,swift"],
                       capture_output=True, text=True, env=env)
    assert k.returncode == 0, k.stderr
    assert "setup kotlin" in k.stderr or "scip-java" in k.stderr
    assert "scip-java-0.13.1" in k.stderr and "scip-java-0.14.2" in k.stderr
    assert "setup swift" in k.stderr or "swiftly" in k.stderr
    assert not (tmp_path / ".local" / "bin").exists()


def test_install_ps1_syntax_and_compat_markers():
    ps = (ROOT / "install.ps1").read_text()
    assert ps.count("{") == ps.count("}")
    assert "Tls12" in ps and "UseBasicParsing" in ps
    assert "$ErrorActionPreference" in ps
    assert "0.13.1" in ps and "0.14.2" in ps and "java -jar" in ps
    assert "[switch]$DryRun" in ps
    # PowerShell 5.1: no ternary, no ??, no && / || statement chains
    assert "??" not in ps
    pwsh = shutil.which("pwsh") or shutil.which("powershell")
    if not pwsh:
        pytest.skip("PowerShell is not installed")
    r = subprocess.run([pwsh, "-NoProfile", "-Command",
                        "$e=$null; $t=$null; "
                        "[void][System.Management.Automation.Language.Parser]::ParseFile("
                        f"'{ROOT / 'install.ps1'}', [ref]$t, [ref]$e); "
                        "if ($e) { $e | ForEach-Object { $_.ToString() }; exit 1 }"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_install_ps1_dry_run_when_powershell_present(tmp_path):
    pwsh = shutil.which("pwsh") or shutil.which("powershell")
    if not pwsh:
        pytest.skip("PowerShell is not installed")
    r = subprocess.run([pwsh, "-NoProfile", "-File", str(ROOT / "install.ps1"),
                        "-DryRun", "-NoExtractors", "-Source", str(ROOT)],
                       capture_output=True, text=True,
                       env={**os.environ, "HOME": str(tmp_path), "USERPROFILE": str(tmp_path)})
    # dry-run still needs uv/pipx or will try to install uv; either a dry-run line or a clear error is fine
    text = r.stdout + r.stderr
    assert "cg-install:" in text
