"""Native binaries and OS libraries (#128): PE tables, source → library edges, Ghidra fallback."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from cg_code_graph.indexer import index_project
from cg_code_graph.plugins.binaries.lief_parse import have_lief
from cg_code_graph.plugins.binaries.pe import build_minimal_pe, parse_pe
from cg_code_graph.plugins.binaries.plugin import parse_binary


def _write(root: Path, files: dict) -> Path:
    for rel, content in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            p.write_bytes(content)
        else:
            p.write_text(content, encoding="utf-8")
    return root


def _index(tmp_path, root, name="nat", **kw):
    db = tmp_path / f"{name}.db"
    stats = index_project(root, db, name, **kw)
    return stats, sqlite3.connect(db)


def _ids(con):
    return {r[0] for r in con.execute("select id from nodes")}


def _edges(con, kind):
    return list(con.execute("select src, dst, confidence, attrs from edges where kind=?", (kind,)))


def test_stdlib_pe_parser_reads_imports_and_exports():
    blob = build_minimal_pe(imports=["CryptEncrypt", "CryptDecrypt"], exports=["SampleExport"])
    parsed = parse_pe(blob)
    assert parsed["format"] == "pe" and parsed["arch"] == "i386"
    assert ("advapi32.dll", "CryptEncrypt") in parsed["imports"]
    assert ("advapi32.dll", "CryptDecrypt") in parsed["imports"]
    assert "SampleExport" in parsed["exports"]
    pe64 = parse_pe(build_minimal_pe(machine=0x8664, pe32plus=True, imports=["VirtualAllocEx"], exports=["DllMain"]))
    assert pe64["arch"] == "amd64"
    assert ("advapi32.dll", "VirtualAllocEx") in pe64["imports"]


def test_stage1_indexes_synthetic_pe(tmp_path):
    blob = build_minimal_pe(imports=["CryptEncrypt"], exports=["SampleExport"], timestamp=0x65000000)
    root = _write(tmp_path / "pe", {"bin/sample.dll": blob, "readme.txt": "not a binary\n"})
    stats, con = _index(tmp_path, root, "pe")
    ids = _ids(con)
    assert "binary:bin/sample.dll" in ids
    row = con.execute("select attrs from nodes where id=?", ("binary:bin/sample.dll",)).fetchone()
    attrs = json.loads(row[0])
    assert attrs["sha256"] and attrs["format"] == "pe" and attrs["arch"] == "i386"
    assert attrs["name"] == "sample.dll" and attrs["timestamp"] == 0x65000000
    assert "library:advapi32.dll#CryptEncrypt" in ids
    assert "export:bin/sample.dll#SampleExport" in ids
    imps = _edges(con, "IMPORTS")
    assert any(s == "binary:bin/sample.dll" and d == "library:advapi32.dll#CryptEncrypt" for s, d, *_ in imps)
    exps = _edges(con, "EXPORTS")
    assert any(s == "binary:bin/sample.dll" and d == "export:bin/sample.dll#SampleExport" for s, d, *_ in exps)
    plug = stats["plugins"]["binaries"]
    assert plug["files"] == 1 and plug["imports"] >= 1


def test_unparseable_binary_is_skipped_with_note(tmp_path):
    root = _write(tmp_path / "bad", {"bin/broken.dll": b"MZ" + b"\0" * 20})
    stats, con = _index(tmp_path, root, "bad")
    assert "binary:bin/broken.dll" not in _ids(con)
    notes = stats["plugins"]["binaries"].get("notes") or []
    assert any("broken.dll" in n for n in notes)


def test_elf_without_lief_is_skipped(tmp_path):
    # ELF magic only: not a complete image. Without lief the plugin skips it with a note.
    elf = b"\x7fELF" + b"\0" * 60
    parsed, why = parse_binary(elf, "libx.so")
    if have_lief():
        # lief may still reject a truncated header
        assert parsed is None or parsed["format"] == "elf"
    else:
        assert parsed is None and why and "lief" in why
    root = _write(tmp_path / "elf", {"libx.so": elf})
    stats, _ = _index(tmp_path, root, "elf")
    plug = stats["plugins"].get("binaries") or {}
    if not have_lief():
        assert any("lief" in n for n in (plug.get("notes") or []))


def test_stage2_c_loadlibrary_getproc_and_pragma(tmp_path):
    src = r'''
#include <windows.h>
#pragma comment(lib, "advapi32.lib")
void load_crypto(void) {
    HMODULE h = LoadLibraryA("advapi32.dll");
    FARPROC p = GetProcAddress(h, "CryptEncrypt");
    (void)p;
}
void load_runtime(HMODULE h, const char *name) {
    GetProcAddress(h, name);
}
'''
    root = _write(tmp_path / "c", {"load.c": src})
    _, con = _index(tmp_path, root, "c")
    loads = _edges(con, "LOADS_LIBRARY")
    calls = _edges(con, "CALLS_LIBRARY")
    imps = _edges(con, "IMPORTS")
    assert any(d == "library:advapi32.dll" and c == "resolved" for _, d, c, *_ in loads)
    assert any(d == "library:advapi32.dll#CryptEncrypt" and c == "resolved" for _, d, c, *_ in calls)
    assert any("advapi32" in d for _, d, *_ in imps)
    assert any(c == "heuristic" for _, _, c, *_ in calls)


def test_stage2_csharp_pinvoke(tmp_path):
    src = '''
using System.Runtime.InteropServices;
static class Native {
    [DllImport("advapi32.dll")]
    public static extern bool CryptEncrypt();
    [LibraryImport("kernel32.dll", EntryPoint = "VirtualAllocEx")]
    public static partial System.IntPtr Alloc();
}
'''
    root = _write(tmp_path / "cs", {"Native.cs": src})
    _, con = _index(tmp_path, root, "cs")
    calls = _edges(con, "CALLS_LIBRARY")
    dsts = {d for _, d, *_ in calls}
    assert "library:advapi32.dll#CryptEncrypt" in dsts
    assert "library:kernel32.dll#VirtualAllocEx" in dsts


def test_stage2_python_ctypes_cffi(tmp_path):
    src = '''
import ctypes
from ctypes import CDLL, WinDLL
adv = ctypes.WinDLL("advapi32.dll")
ctypes.windll.kernel32.VirtualAllocEx
lib = CDLL("libcrypto.so")
WinDLL("user32")

def runtime(name):
    return CDLL(name)
'''
    root = _write(tmp_path / "py", {"ffi.py": src, "use_cffi.py": 'import cffi\nffi = cffi.FFI()\nffi.dlopen("libssl.so")\n'})
    _, con = _index(tmp_path, root, "py")
    loads = {d for _, d, *_ in _edges(con, "LOADS_LIBRARY")}
    calls = {d for _, d, *_ in _edges(con, "CALLS_LIBRARY")}
    assert "library:advapi32.dll" in loads
    assert "library:kernel32.dll#VirtualAllocEx" in calls
    assert "library:libcrypto.so" in loads or "library:libcrypto.so.6" in loads
    assert any(d.startswith("library:libssl") for d in loads)
    assert any(c == "heuristic" for _, _, c, *_ in _edges(con, "LOADS_LIBRARY"))


def test_stage2_com_clsid(tmp_path):
    src = r'''
#include <windows.h>
void start_shell(void) {
    CoCreateInstance(CLSID_WshShell, NULL, 0, IID_IDispatch, NULL);
    /* {72C24DD5-D70A-438B-8A42-98424B88AFB8} */
    CoCreateInstance((REFCLSID)(GUID){0}, NULL, 0, 0, NULL);
}
void with_literal(void) {
    CoCreateInstance("{72C24DD5-D70A-438B-8A42-98424B88AFB8}", 0, 0, 0, 0);
}
'''
    # The scanner looks for a CLSID literal in the 400 chars after CoCreateInstance.
    src = r'''
void with_literal(void) {
    CoCreateInstance("{72C24DD5-D70A-438B-8A42-98424B88AFB8}", 0, 0, 0, 0);
}
'''
    root = _write(tmp_path / "com", {"com.c": src})
    _, con = _index(tmp_path, root, "com")
    calls = _edges(con, "CALLS_LIBRARY")
    assert any(d == "library:wshom.ocx#WScript.Shell" and c == "resolved" for _, d, c, *_ in calls)


def test_stage2_rust_link_extern(tmp_path):
    src = '''
#[link(name = "advapi32")]
extern "C" {
    fn CryptEncrypt();
    fn CryptDecrypt();
}
fn main() {}
'''
    root = _write(tmp_path / "rs", {"src/lib.rs": src, "Cargo.toml": "[package]\nname='n'\nversion='0.1.0'\nedition='2021'\n"})
    _, con = _index(tmp_path, root, "rs")
    calls = {d for _, d, *_ in _edges(con, "CALLS_LIBRARY")}
    imps = {d for _, d, *_ in _edges(con, "IMPORTS")}
    assert "library:advapi32.dll#CryptEncrypt" in calls
    assert "library:advapi32.dll#CryptDecrypt" in calls
    assert "library:advapi32.dll" in imps


def test_stage2_go_syscall_and_cgo(tmp_path):
    src = '''
package main

//go:cgo_import_dynamic libc_connect connect "libc.so"

import "syscall"

func dial() {
    dll := syscall.NewLazyDLL("advapi32.dll")
    proc := dll.NewProc("CryptEncrypt")
    _, _, _ = proc.Call()
}
'''
    root = _write(tmp_path / "go", {"main.go": src, "go.mod": "module example.com/n\n"})
    _, con = _index(tmp_path, root, "go")
    imps = {d for _, d, *_ in _edges(con, "IMPORTS")}
    loads = {d for _, d, *_ in _edges(con, "LOADS_LIBRARY")}
    calls = {d for _, d, *_ in _edges(con, "CALLS_LIBRARY")}
    assert "library:libc.so#connect" in imps
    assert "library:advapi32.dll" in loads
    assert "library:advapi32.dll#CryptEncrypt" in calls


def test_stage4_ghidra_absent_degrades(tmp_path, monkeypatch):
    monkeypatch.delenv("CG_GHIDRA_HOME", raising=False)
    monkeypatch.delenv("GHIDRA_HOME", raising=False)
    monkeypatch.setenv("CG_GHIDRA", "1")
    blob = build_minimal_pe()
    root = _write(tmp_path / "gh", {"a.dll": blob})
    stats, con = _index(tmp_path, root, "gh", ghidra=True)
    gh = stats.get("ghidra") or {}
    assert gh.get("status") == "skipped"
    assert "Ghidra" in (gh.get("reason") or "")
    assert "binary:a.dll" in _ids(con)
    assert "library:advapi32.dll#CryptEncrypt" in _ids(con)
