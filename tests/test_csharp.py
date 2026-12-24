"""C# heuristic plugin: namespaces, types, partial classes, usings, calls, inheritance, generated files."""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
pytest.importorskip("tree_sitter_c_sharp")
from cg_code_graph.core.detect import detect  # noqa: E402
from cg_code_graph.indexer import index_project  # noqa: E402

SHOP = ROOT / "examples" / "bookstore-aspnet"


def _write(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return root


def _index(tmp_path, root, name="csharp"):
    db = tmp_path / f"{name}.db"
    st = index_project(root, db, name)
    return st, sqlite3.connect(db)


def _ids(con):
    return {r[0] for r in con.execute("select id from nodes")}


def _edges(con, kind):
    return {(s, d, c) for s, d, c in con.execute(
        "select src, dst, confidence from edges where kind=?", (kind,))}


def test_node_kinds_namespaces_partial_and_usings(tmp_path):
    root = _write(tmp_path / "proj", {
        "Demo.csproj": '<Project Sdk="Microsoft.NET.Sdk"></Project>\n',
        "GlobalUsings.cs": "global using Demo.Util;\n",
        "Models.cs": """\
namespace Demo.Models;

public partial class Box
{
    public string Name { get; set; }
}

public record Rec(string Title);
public struct Point { public int X; }
public interface IBox { int Size(); }
public enum Color { Red, Blue }
""",
        "Box.More.cs": """\
namespace Demo.Models;

public partial class Box : IBox
{
    public int Size() => Name.Length;
    public Box() { }
}
""",
        "FileScoped.cs": """\
namespace Demo.App;

public class Runner
{
    public int Run(Box box) => box.Size();
}
""",
        "Util/Helper.cs": """\
namespace Demo.Util;

public static class Helper
{
    public static int Twice(int n) => n * 2;
}
""",
        "Use.cs": """\
using Demo.Models;
using Demo.Util;
using Alias = Demo.Util.Helper;

namespace Demo.App;

public class Use
{
    public int Go(Box box)
    {
        var n = box.Size();
        n += Helper.Twice(n);
        n += Alias.Twice(1);
        var r = new Rec("x");
        Color c = Color.Red;
        return n + r.Title.Length + (int)c;
    }
}
""",
    })
    st, con = _index(tmp_path, root, "csharp-nodes")
    assert st["plugins"]["csharp"]["mode"] == "heuristic"
    ids = _ids(con)
    assert "namespace:Demo.Models" in ids
    assert "namespace:Demo.App" in ids
    assert "class:Demo.Models.Box" in ids
    assert "class:Demo.Models.Rec" in ids
    assert "class:Demo.Models.Point" in ids
    assert "class:Demo.Models.IBox" in ids
    assert "class:Demo.Models.Color" in ids
    assert "method:Demo.Models.Box.Size" in ids
    assert "constructor:Demo.Models.Box.<init>" in ids
    assert "property:Demo.Models.Box.Name" in ids
    assert "property:Demo.Models.Rec.Title" in ids
    assert "enum_case:Demo.Models.Color.Red" in ids
    assert "method:Demo.App.Use.Go" in ids
    kinds = {r[0]: r[1] for r in con.execute(
        "select id, json_extract(attrs, '$.cs_kind') from nodes where kind='class'")}
    assert kinds["class:Demo.Models.IBox"] == "interface"
    assert kinds["class:Demo.Models.Color"] == "enum"
    assert kinds["class:Demo.Models.Rec"] == "record"
    assert kinds["class:Demo.Models.Point"] == "struct"
    # partial Box is one node; Size lives on it even though it is declared in the second file
    assert sum(1 for i in ids if i == "class:Demo.Models.Box") == 1
    impl = _edges(con, "IMPLEMENTS")
    assert ("class:Demo.Models.Box", "class:Demo.Models.IBox", "heuristic") in impl
    calls = _edges(con, "CALLS")
    assert ("method:Demo.App.Use.Go", "method:Demo.Models.Box.Size", "heuristic") in calls
    assert ("method:Demo.App.Use.Go", "method:Demo.Util.Helper.Twice", "heuristic") in calls
    inst = _edges(con, "INSTANTIATES")
    assert ("method:Demo.App.Use.Go", "class:Demo.Models.Rec", "heuristic") in inst
    mods = {r[0] for r in con.execute("select id from nodes where kind='module'")}
    assert "module:csharp:Demo.csproj" in mods


def test_block_namespace_and_project_references(tmp_path):
    root = _write(tmp_path / "proj", {
        "App.sln": 'Project("{FAE04EC0-301F-11D3-BF4B-00C04F79EFBC}") = "Lib", "Lib\\\\Lib.csproj", "{1}"\n',
        "Lib/Lib.csproj": '<Project Sdk="Microsoft.NET.Sdk"></Project>\n',
        "Lib/Widget.cs": """\
namespace Lib
{
    public class Widget
    {
        public int Spin() => 1;
    }
}
""",
        "Web/Web.csproj": '''<Project Sdk="Microsoft.NET.Sdk">
  <ItemGroup>
    <ProjectReference Include="..\\Lib\\Lib.csproj" />
  </ItemGroup>
</Project>
''',
        "Web/Host.cs": """\
using Lib;

namespace Web;

public class Host
{
    public int Run()
    {
        var w = new Widget();
        return w.Spin();
    }
}
""",
    })
    st, con = _index(tmp_path, root, "csharp-mods")
    ids = _ids(con)
    assert "class:Lib.Widget" in ids
    assert "method:Lib.Widget.Spin" in ids
    assert "class:Web.Host" in ids
    calls = _edges(con, "CALLS")
    assert ("method:Web.Host.Run", "method:Lib.Widget.Spin", "heuristic") in calls
    imports = {(s, d) for s, d, _ in _edges(con, "IMPORTS")}
    assert ("module:csharp:Web/Web.csproj", "module:csharp:Lib/Lib.csproj") in imports
    detected = detect(root)
    assert "csharp" in detected["languages"]
    assert any(x.endswith(".csproj") or x.endswith(".sln") for x in detected["languages"]["csharp"])


def test_generated_banner_is_excluded(tmp_path):
    root = _write(tmp_path / "proj", {
        "Keep.cs": "namespace Demo; public class Keep { public int N() => 1; }\n",
        "Generated.cs": """\
//------------------------------------------------------------------------------
// <auto-generated>
//     This code was generated by a tool.
// </auto-generated>
//------------------------------------------------------------------------------
namespace Demo;
public class Generated { public int N() => 2; }
""",
    })
    st, con = _index(tmp_path, root, "csharp-gen")
    ids = _ids(con)
    assert "class:Demo.Keep" in ids
    assert "class:Demo.Generated" not in ids
    cov = next(e for e in st["coverage"]["languages"] if e["language"] == "csharp")
    assert cov["files"] == 1


def test_syntax_error_is_recorded_and_index_continues(tmp_path):
    root = _write(tmp_path / "proj", {
        "Ok.cs": "namespace Demo; public class Ok { public int N() => 1; }\n",
        "Broken.cs": "namespace Demo; public class Broken { public int N( => 1; }\n",
    })
    st, con = _index(tmp_path, root, "csharp-broken")
    cov = next(e for e in st["coverage"]["languages"] if e["language"] == "csharp")
    assert cov["status"] == "heuristic"
    assert any(e["file"].endswith("Broken.cs") for e in cov.get("syntax_errors") or [])
    assert "class:Demo.Ok" in _ids(con)


def test_doctor_coverage_and_setup(tmp_path):
    env = {**os.environ, "CG_CSHARP_SCIP": ""}
    r = subprocess.run([sys.executable, "-m", "cg_code_graph.cli", "doctor", "--json"],
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr[-400:]
    langs = {x["language"]: x for x in json.loads(r.stdout)["languages"]}
    assert "csharp" in langs
    assert langs["csharp"]["mode"] in ("heuristic", "exact", "unavailable")
    if langs["csharp"]["mode"] == "heuristic":
        assert "tree-sitter" in langs["csharp"]["why"]
    setup = subprocess.run([sys.executable, "-m", "cg_code_graph.cli", "setup", "csharp"],
                           capture_output=True, text=True, env=env)
    assert "csharp:" in (setup.stdout + setup.stderr)
    # no .NET SDK on this image: setup names the missing toolchain and heuristic mode still works
    if setup.returncode != 0:
        assert "scip-dotnet" in (setup.stdout + setup.stderr) or ".NET" in (setup.stdout + setup.stderr)


def test_bookstore_aspnet_example(tmp_path):
    st, con = _index(tmp_path, SHOP, "bookstore-aspnet")
    langs = {e["language"]: e for e in st["coverage"]["languages"]}
    assert langs["csharp"]["status"] == "heuristic" and langs["csharp"]["files"] == 9
    assert st["coverage"]["setup"]["frameworks"] == ["aspnetcore"]
    assert st["coverage"]["setup"]["presets"] == ["common", "csharp", "aspnetcore"]
    ids = _ids(con)
    assert "method:Bookstore.Pricing.PricingService.LineTotal" in ids
    assert "class:Bookstore.Data.Book" in ids
    calls = _edges(con, "CALLS") | _edges(con, "TEST_CALLS")
    assert ("method:Bookstore.Services.OrderService.PlaceAsync",
            "method:Bookstore.Pricing.IPricingService.LineTotal", "heuristic") in calls
    detected = detect(SHOP)
    assert "csharp" in detected["languages"]
    assert "aspnetcore" in detected["frameworks"]
