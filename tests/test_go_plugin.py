"""Go language plugin (#166 part 1): modules, symbols, heuristic calls, platforms, jobs, scip-go exact mode."""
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
pytest.importorskip("tree_sitter_go")
from cg_code_graph.indexer import index_project  # noqa: E402


def _write(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return root


def _index(tmp_path, root, name="go", scip=None, **env):
    db = tmp_path / f"{name}.db"
    old = {k: os.environ.get(k) for k in env}
    os.environ.update({k: str(v) for k, v in env.items()})
    os.environ.setdefault("CG_GO_SCIP", "0")
    try:
        st = index_project(root, db, name, scip=scip)
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        if "CG_GO_SCIP" not in env:
            os.environ.pop("CG_GO_SCIP", None)
    return st, sqlite3.connect(db)


def _ids(con):
    return {r[0] for r in con.execute("select id from nodes")}


def _edges(con, kind):
    return {(s, d, c) for s, d, c in con.execute(
        "select src, dst, confidence from edges where kind=?", (kind,))}


def _mod_files():
    return {
        "go.mod": "module example.com/demo\n\ngo 1.22\n",
        "pkg/types.go": '''package pkg

type Reader interface {
	Read() string
}

type Inner struct {
	N int
}

func (i Inner) Read() string { return "inner" }

type Person struct {
	Name string
	Inner
}

func (p Person) Hello() string { return p.Name }

func (p *Person) Set(n string) { p.Name = n }

func NewPerson(n string) Person { return Person{Name: n} }

const Answer = 42
var Count = 1

type Alias = Person
type Defined Person
''',
        "pkg/use.go": '''package pkg

func Use() string {
	p := NewPerson("a")
	q := &Person{}
	var r Person
	_ = q
	_ = r
	return p.Hello()
}
''',
        "other/lib.go": '''package other

func Ping() string { return "pong" }
''',
        "app/main.go": '''package main

import (
	f "example.com/demo/other"
	. "example.com/demo/pkg"
)

func init() {}

func main() {
	p := NewPerson("b")
	_ = p.Hello()
	_ = f.Ping()
	_ = Use()
}
''',
    }


def test_gomod_packages_and_symbols(tmp_path):
    root = _write(tmp_path / "mod", _mod_files())
    st, con = _index(tmp_path, root, "mod", CG_GO_SCIP="0")
    assert st["plugins"]["go"]["mode"] == "heuristic"
    ids = _ids(con)
    assert "package:example.com/demo/pkg" in ids
    assert "package:example.com/demo/other" in ids
    assert "package:example.com/demo/app" in ids
    assert "class:example.com/demo/pkg.Person" in ids
    assert "class:example.com/demo/pkg.Reader" in ids
    assert "class:example.com/demo/pkg.Inner" in ids
    assert "class:example.com/demo/pkg.Alias" in ids
    assert "class:example.com/demo/pkg.Defined" in ids
    assert "method:example.com/demo/pkg.Person.Hello" in ids
    assert "method:example.com/demo/pkg.Person.Set" in ids
    assert "function:example.com/demo/pkg.NewPerson" in ids
    assert "field:example.com/demo/pkg.Person.Name" in ids
    assert "field:example.com/demo/pkg.Person.Inner" in ids
    assert "constant:example.com/demo/pkg.Answer" in ids
    assert "variable:example.com/demo/pkg.Count" in ids
    kinds = {r[0]: r[1] for r in con.execute(
        "select id, json_extract(attrs, '$.go_kind') from nodes where kind='class'")}
    assert kinds["class:example.com/demo/pkg.Person"] == "struct"
    assert kinds["class:example.com/demo/pkg.Reader"] == "interface"
    embedded = con.execute(
        "select json_extract(attrs, '$.embedded') from nodes where id=?",
        ("field:example.com/demo/pkg.Person.Inner",)).fetchone()
    assert embedded and embedded[0] in (1, "1", True)


def test_gowork_and_directory_fallback(tmp_path):
    root = tmp_path / "work"
    _write(root, {
        "go.work": "go 1.22\n\nuse (\n\t./moda\n\t./modb\n)\n",
        "moda/go.mod": "module example.com/a\n\ngo 1.22\n",
        "moda/lib.go": "package a\n\nfunc A() {}\n",
        "modb/go.mod": "module example.com/b\n\ngo 1.22\n",
        "modb/sub/x.go": "package sub\n\nfunc B() {}\n",
    })
    _, con = _index(tmp_path, root, "work", CG_GO_SCIP="0")
    ids = _ids(con)
    assert "package:example.com/a" in ids
    assert "package:example.com/b/sub" in ids
    assert "function:example.com/a.A" in ids
    assert "function:example.com/b/sub.B" in ids

    loose = _write(tmp_path / "loose", {"svc/main.go": "package main\n\nfunc main() {}\n"})
    _, con2 = _index(tmp_path, loose, "loose", CG_GO_SCIP="0")
    assert "package:svc" in _ids(con2)
    assert "function:svc.main" in _ids(con2)


def test_call_resolution_imports_aliases_locals(tmp_path):
    root = _write(tmp_path / "mod", _mod_files())
    _, con = _index(tmp_path, root, "calls", CG_GO_SCIP="0")
    calls = _edges(con, "CALLS")

    def called(src, dst):
        return any(s == src and d == dst and c == "heuristic" for s, d, c in calls)

    assert called("function:example.com/demo/pkg.Use", "function:example.com/demo/pkg.NewPerson")
    assert called("function:example.com/demo/pkg.Use", "method:example.com/demo/pkg.Person.Hello")
    assert called("function:example.com/demo/app.main", "function:example.com/demo/pkg.NewPerson")  # dot import
    assert called("function:example.com/demo/app.main", "method:example.com/demo/pkg.Person.Hello")
    assert called("function:example.com/demo/app.main", "function:example.com/demo/other.Ping")  # aliased import
    assert called("function:example.com/demo/app.main", "function:example.com/demo/pkg.Use")


def test_implicit_implemented_by_including_embedded(tmp_path):
    root = _write(tmp_path / "mod", _mod_files())
    _, con = _index(tmp_path, root, "iface", CG_GO_SCIP="0")
    by = _edges(con, "IMPLEMENTED_BY")
    impl = _edges(con, "IMPLEMENTS")
    assert ("class:example.com/demo/pkg.Reader", "class:example.com/demo/pkg.Inner", "heuristic") in impl
    assert ("method:example.com/demo/pkg.Reader.Read", "method:example.com/demo/pkg.Inner.Read", "heuristic") in by
    # Person embeds Inner, so it promotes Read and also implements Reader
    assert ("class:example.com/demo/pkg.Reader", "class:example.com/demo/pkg.Person", "heuristic") in impl
    assert ("method:example.com/demo/pkg.Reader.Read", "method:example.com/demo/pkg.Inner.Read", "heuristic") in by


def test_main_and_init_are_entry_points(tmp_path):
    root = _write(tmp_path / "mod", _mod_files())
    _, con = _index(tmp_path, root, "entry", CG_GO_SCIP="0")
    rows = {r[0]: r[1] for r in con.execute("select id, entry_kind from nodes where entry_kind is not null")}
    assert rows.get("function:example.com/demo/app.main") == "main"
    assert rows.get("function:example.com/demo/app.init") == "main"


def test_platform_suffix_and_gobuild(tmp_path):
    root = _write(tmp_path / "plat", {
        "go.mod": "module example.com/plat\n\ngo 1.22\n",
        "os_linux.go": "package plat\n\nfunc LinuxOnly() {}\n",
        "os_darwin.go": "package plat\n\nfunc DarwinOnly() {}\n",
        "arch_amd64.go": "package plat\n\nfunc Amd64() {}\n",
        "unix.go": "//go:build unix\n\npackage plat\n\nfunc UnixOnly() {}\n",
        "legacy.go": "// +build windows\n\npackage plat\n\nfunc WinOnly() {}\n",
        "both.go": "//go:build linux && amd64\n\npackage plat\n\nfunc Both() {}\n",
    })
    st, con = _index(tmp_path, root, "plat", CG_GO_SCIP="0")
    plats = st.get("platforms") or {}
    assert plats, st
    tagged = {r[0]: r[1] for r in con.execute(
        "select id, json_extract(attrs, '$.platforms') from nodes where file like 'os_%' or file in ('unix.go','legacy.go','both.go','arch_amd64.go')")}
    # platform pass writes platforms onto nodes; at least the linux file's function is tagged
    linux = con.execute("select attrs from nodes where id=?",
                        ("function:example.com/plat.LinuxOnly",)).fetchone()
    assert linux is not None
    attrs = json.loads(linux[0] or "{}")
    # either platforms on the node or the platforms stats name linux
    text = json.dumps(st.get("platforms"))
    assert "linux" in text or "linux" in json.dumps(attrs)
    darwin = json.dumps(st.get("platforms"))
    assert "macos" in darwin or "darwin" in darwin or "macos" in json.dumps(
        json.loads((con.execute("select attrs from nodes where id=?",
                                ("function:example.com/plat.DarwinOnly",)).fetchone() or ["{}"])[0] or "{}"))


def test_cg_jobs_determinism(tmp_path):
    root = tmp_path / "jobs"
    files = {"go.mod": "module example.com/jobs\n\ngo 1.22\n"}
    for i in range(30):
        prev = f"F{i-1}()" if i else "0"
        files[f"p/f{i}.go"] = f"package p\n\nfunc F{i}() int {{ return {prev} }}\n"
    _write(root, files)
    st1, con1 = _index(tmp_path, root, "j1", CG_GO_SCIP="0", CG_JOBS="1")
    st4, con4 = _index(tmp_path, root, "j4", CG_GO_SCIP="0", CG_JOBS="4")
    assert st1["plugins"]["go"]["timings"]["parse_extract"] >= 0
    assert st4["timings"]["plugins"]["go"]["total"] >= 0

    def dump(con):
        nodes = list(con.execute("select id, kind, name, file, line from nodes order by id"))
        edges = list(con.execute("select src, dst, kind, file, line, confidence from edges order by src, dst, kind, file, line"))
        return nodes, edges

    assert dump(con1) == dump(con4)
    calls = _edges(con1, "CALLS")
    assert ("function:example.com/jobs/p.F1", "function:example.com/jobs/p.F0", "heuristic") in calls


def _write_scip(path: Path, docs: list[tuple]) -> None:
    sys.path.insert(0, str(ROOT / "cg_code_graph" / "plugins" / "scip"))
    import scip_pb2
    idx = scip_pb2.Index()
    idx.metadata.tool_info.name = "scip-go"
    idx.metadata.tool_info.version = "synthetic"
    for rel, occs in docs:
        doc = idx.documents.add()
        doc.relative_path = rel
        doc.language = "go"
        for line, col, symbol, definition in occs:
            o = doc.occurrences.add()
            o.range.extend([line, col, col + 1])
            o.symbol = symbol
            if definition:
                o.symbol_roles = scip_pb2.SymbolRole.Definition
    path.write_bytes(idx.SerializeToString())


def test_scip_flag_maps_go_documents(tmp_path):
    root = _write(tmp_path / "mod", {
        "go.mod": "module example.com/demo\n\ngo 1.22\n",
        "lib.go": "package demo\n\nfunc Hello() {}\n\nfunc Use() { Hello() }\n",
    })
    scip = tmp_path / "index.scip"
    P = "scip-go gomod example.com/demo . "
    _write_scip(scip, [(
        "lib.go",
        [
            (2, 5, P + "`example.com/demo`/Hello().", True),
            (4, 5, P + "`example.com/demo`/Use().", True),
            (4, 16, P + "`example.com/demo`/Hello().", False),
        ],
    )])
    st, con = _index(tmp_path, root, "scip", scip=[str(scip)], CG_GO_SCIP="0")
    assert st["plugins"]["go"]["mode"] == "scip"
    assert "imported by the Go plugin" in str(st["plugins"].get(f"scip:{scip}", {}))
    calls = _edges(con, "CALLS")
    assert ("function:example.com/demo.Use", "function:example.com/demo.Hello", "exact") in calls
    cov = next(e for e in st["coverage"]["languages"] if e["language"] == "go")
    assert cov["status"] == "exact"


def test_exact_opt_out_and_fallback_reason_in_coverage(tmp_path, monkeypatch):
    root = _write(tmp_path / "mod", {
        "go.mod": "module example.com/demo\n\ngo 1.22\n",
        "lib.go": "package demo\n\nfunc Hello() {}\n",
    })
    db = tmp_path / "off.db"
    env = dict(os.environ, CG_GO_SCIP="0", CG_NO_CACHE="1")
    r = subprocess.run([sys.executable, "-m", "cg_code_graph.cli", "index", str(root), "--db", str(db), "--name", "off"],
                       cwd=ROOT, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-800:]
    cov = json.loads(r.stdout)["coverage"]
    go = next(e for e in cov["languages"] if e["language"] == "go")
    assert go["status"] == "heuristic"
    assert "CG_GO_SCIP=0" in (go.get("reason") or "")

    monkeypatch.setenv("CG_GO_SCIP", "1")
    monkeypatch.setenv("PATH", str(tmp_path / "empty-bin"))
    (tmp_path / "empty-bin").mkdir()
    st = index_project(root, tmp_path / "fb.db", "fb")
    go_st = st["plugins"]["go"]
    assert go_st["mode"] == "heuristic"
    status = (go_st.get("scip") or {}).get("status") or ""
    assert "not installed" in status or "heuristic" in status
    cov2 = next(e for e in st["coverage"]["languages"] if e["language"] == "go")
    assert cov2["status"] == "heuristic"
    assert cov2.get("reason")


def test_doctor_and_setup_go(tmp_path, monkeypatch, capsys):
    from cg_code_graph import doctor
    root = _write(tmp_path / "mod", {
        "go.mod": "module example.com/demo\n\ngo 1.22\n",
        "lib.go": "package demo\n\nfunc Hello() {}\n",
    })
    monkeypatch.setenv("CG_GO_SCIP", "0")
    row = next(x for x in doctor.report(root)["languages"] if x["language"] == "go")
    assert row["mode"] == "heuristic" and "CG_GO_SCIP=0" in row["why"]

    monkeypatch.delenv("CG_GO_SCIP", raising=False)
    row = next(x for x in doctor.report(root)["languages"] if x["language"] == "go")
    assert row["mode"] in ("exact", "heuristic")
    assert "scip-go" in row["why"] or "go" in row["why"] or "scip-go" in (row.get("fix") or "")

    monkeypatch.setattr("cg_code_graph.plugins.go.setup_scip.find_scip_go", lambda: "/usr/bin/scip-go")
    monkeypatch.setattr("cg_code_graph.plugins.go.setup_scip.find_go", lambda: "/usr/bin/go")
    rc = doctor.setup(["go"], quiet=True)
    assert rc == 0
    out = capsys.readouterr().out + capsys.readouterr().err
    # setup_go prints to stdout
    captured = capsys.readouterr()
    text = out + captured.out + captured.err
    # call again to capture
    rc = doctor.setup(["go"], quiet=False)
    captured = capsys.readouterr()
    assert rc == 0
    assert "scip-go found" in captured.out or "go:" in captured.out


def test_cli_setup_knows_go():
    r = subprocess.run([sys.executable, "-m", "cg_code_graph.cli", "setup", "cobol"],
                       capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 2 and "go" in r.stderr


def _have_scip_go():
    from cg_code_graph.plugins.go.setup_scip import find_go, find_scip_go
    return bool(find_go() and find_scip_go())


@pytest.mark.skipif(not _have_scip_go(), reason="live scip-go exact mode needs go and scip-go")
def test_live_scip_go_exact_mode(tmp_path, monkeypatch):
    monkeypatch.delenv("CG_GO_SCIP", raising=False)
    monkeypatch.setenv("CG_NO_CACHE", "1")
    root = _write(tmp_path / "live", {
        "go.mod": "module example.com/live\n\ngo 1.22\n",
        "lib.go": "package live\n\nfunc Hello() string { return \"hi\" }\n\nfunc Use() string { return Hello() }\n",
    })
    st = index_project(root, tmp_path / "live.db", "live")
    assert st["plugins"]["go"]["mode"] == "scip"
    cov = next(e for e in st["coverage"]["languages"] if e["language"] == "go")
    assert cov["status"] == "exact"
    con = sqlite3.connect(tmp_path / "live.db")
    calls = _edges(con, "CALLS")
    assert ("function:example.com/live.Use", "function:example.com/live.Hello", "exact") in calls
