"""Language / framework detection for C# projects (`.sln` / `.slnx` / `.csproj`)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cg_code_graph.core.detect import detect  # noqa: E402

SHOP = ROOT / "examples" / "bookstore-aspnet"


def test_detect_bookstore_aspnet():
    d = detect(SHOP)
    assert "csharp" in d["languages"]
    marks = d["languages"]["csharp"]
    assert any(m.endswith(".csproj") or m.endswith(".sln") for m in marks)
    assert "aspnetcore" in d["frameworks"]


def test_detect_csproj_one_down(tmp_path):
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "src" / "Lib.csproj").write_text('<Project Sdk="Microsoft.NET.Sdk"></Project>\n')
    (root / "src" / "Lib.cs").write_text("namespace Lib; public class Lib {}\n")
    d = detect(root)
    assert "csharp" in d["languages"]
    assert "src/Lib.csproj" in d["languages"]["csharp"]


def test_detect_slnx(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "App.slnx").write_text('<Solution><Project Path="App.csproj" /></Solution>\n')
    (root / "App.csproj").write_text('<Project Sdk="Microsoft.NET.Sdk.Web"></Project>\n')
    (root / "Program.cs").write_text("var app = WebApplication.CreateBuilder(args).Build();\n")
    d = detect(root)
    assert "csharp" in d["languages"]
    assert "App.slnx" in d["languages"]["csharp"]
    assert "aspnetcore" in d["frameworks"]


def test_detect_cs_files_without_project(tmp_path):
    root = tmp_path / "loose"
    root.mkdir()
    (root / "Loose.cs").write_text("public class Loose { }\n")
    d = detect(root)
    assert d["languages"].get("csharp") == ["*.cs"]
