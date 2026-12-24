"""Find `dotnet` / `scip-dotnet` and install the indexer with `dotnet tool install --global`."""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path


def find_dotnet() -> str | None:
    from ...core.env import get as cg_env
    override = cg_env("DOTNET")
    if override:
        return override if (Path(override).exists() or shutil.which(override)) else None
    return shutil.which("dotnet")


def find_scip_dotnet() -> str | None:
    from ..native.runner import find_tool
    home = Path.home()
    return find_tool("CG_SCIP_DOTNET", ["scip-dotnet"],
                     [home / ".dotnet" / "tools", home / ".local" / "bin"])


def setup_csharp(quiet: bool = False) -> int:
    """`cg setup csharp`: install scip-dotnet when the .NET SDK is present."""
    dotnet = find_dotnet()
    if dotnet:
        print(f"csharp: .NET SDK found ({dotnet}).")
    else:
        print("csharp: no .NET SDK found. Install the .NET 8+ SDK (https://dotnet.microsoft.com/download) "
              "for exact mode. Heuristic indexing uses tree-sitter-c-sharp and does not need it.",
              file=sys.stderr)
    existing = find_scip_dotnet()
    if existing:
        print(f"csharp: scip-dotnet found ({existing}). Exact mode stays opt-in: CG_CSHARP_SCIP=1")
        if not quiet:
            print("csharp: heuristic indexing uses tree-sitter-c-sharp and does not need scip-dotnet.")
        return 0
    if not dotnet:
        print("csharp: scip-dotnet not installed. Heuristic mode still works with tree-sitter-c-sharp.",
              file=sys.stderr)
        print("csharp: install the .NET SDK, then: dotnet tool install --global scip-dotnet", file=sys.stderr)
        return 1
    print("csharp: installing scip-dotnet with `dotnet tool install --global scip-dotnet`")
    try:
        subprocess.run([dotnet, "tool", "install", "--global", "scip-dotnet"], check=True)
    except (subprocess.CalledProcessError, OSError) as e:
        print(f"csharp: `dotnet tool install --global scip-dotnet` failed: {e}", file=sys.stderr)
        return 1
    found = find_scip_dotnet()
    if found:
        print(f"csharp: installed scip-dotnet ({found}). Opt in with CG_CSHARP_SCIP=1.")
        return 0
    print("csharp: install finished but scip-dotnet is not on PATH (add ~/.dotnet/tools).", file=sys.stderr)
    return 1
