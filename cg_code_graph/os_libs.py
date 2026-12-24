"""Stage 2: source code → OS library edges.

Literal library and symbol names are `resolved`. A name built at runtime is
`heuristic` and tagged `runtime_name`. Edges:

  CALLS_LIBRARY   code calls a named library symbol
  LOADS_LIBRARY   code loads a library (LoadLibrary, CDLL, dlopen, NewLazyDLL)
  IMPORTS         static / P/Invoke / #[link] / cgo import of a library or symbol

COM `CoCreateInstance` with a literal CLSID maps through a curated CLSID table.
"""
from __future__ import annotations

import ast
import os
import re
from pathlib import Path

from .core.fsutil import keep_file
from .core.model import HEURISTIC, RESOLVED
from .core.paths import rel_dir, rules as path_rules
from .plugins.binaries.plugin import library_id, normalize_lib
from . import presets

SKIP_DIRS = presets.skip_dirs("common") | presets.skip_dirs("common", "scan_skip_dirs")

SOURCE_EXTS = {
    ".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hh",
    ".cs", ".py", ".rs", ".go",
}

# Well-known COM CLSIDs (lowercase, no braces) → (library label, interface / class)
COM_CLSIDS = {
    "00021401-0000-0000-c000-000000000046": ("shell32.dll", "ShellLink"),
    "0002df01-0000-0000-c000-000000000046": ("ieframe.dll", "InternetExplorer"),
    "0a89a860-d7b1-11ce-8350-444553540000": ("shell32.dll", "Shell.Application"),
    "13709620-c279-11ce-a49e-444553540000": ("shell32.dll", "Shell.Application.1"),
    "72c24dd5-d70a-438b-8a42-98424b88afb8": ("wshom.ocx", "WScript.Shell"),
    "0d43fe01-f093-11cf-8940-00a0c9054228": ("scrrun.dll", "Scripting.FileSystemObject"),
    "00000514-0000-0010-8000-00aa006d2ea4": ("msado15.dll", "ADODB.Connection"),
    "00000535-0000-0010-8000-00aa006d2ea4": ("msado15.dll", "ADODB.Recordset"),
    "f935dc22-1cf0-11d0-adb9-00c04fd58a0b": ("wshext.dll", "WScript.Network"),
    "4590f811-1d3a-11d0-891f-00aa004b2e24": ("wbemdisp.dll", "WbemScripting.SWbemLocator"),
    "00000323-0000-0000-c000-000000000046": ("ole32.dll", "StdComponentCategoriesMgr"),
}

LOAD_LIB_RE = re.compile(
    r"\b(LoadLibrary(?:A|W|ExA|ExW)?)\s*\(\s*(?:L|u8|u|U)?\"([^\"]+)\"",
)
LOAD_LIB_DYN_RE = re.compile(r"\b(LoadLibrary(?:A|W|ExA|ExW)?)\s*\(\s*([^)\s]+)")
GETPROC_RE = re.compile(
    r"\bGetProcAddress\s*\(\s*[^,]+,\s*(?:\"([^\"]+)\"|([A-Za-z_]\w*))",
)
PRAGMA_LIB_RE = re.compile(
    r"#\s*pragma\s+comment\s*\(\s*lib\s*,\s*\"([^\"]+)\"\s*\)",
    re.I,
)
COCREATE_RE = re.compile(
    r"\bCoCreateInstance\s*\(",
)
CLSID_RE = re.compile(
    r"\{?([0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12})\}?",
)
DLLIMPORT_RE = re.compile(
    r"\[\s*(?:DllImport|LibraryImport)\s*\(\s*\"([^\"]+)\"([^\]]*)\]\s*"
    r"(?:\[[^\]]*\]\s*)*"
    r"(?:public|private|internal|protected|static|extern|unsafe|async|partial|\s)+"
    r"[\w.<>,\[\]\?]+\s+(\w+)\s*\(",
    re.S,
)
ENTRYPOINT_RE = re.compile(r"EntryPoint\s*=\s*\"([^\"]+)\"")
RUST_LINK_RE = re.compile(r"#\s*\[\s*link\s*\(\s*name\s*=\s*\"([^\"]+)\"")
RUST_EXTERN_RE = re.compile(
    r"extern\s+\"C\"\s*\{([^}]*)\}",
    re.S,
)
RUST_FN_RE = re.compile(r"\bfn\s+(\w+)\s*\(")
GO_CGO_RE = re.compile(
    r"//\s*go:cgo_import_dynamic\s+(\S+)\s+(\S+)\s+\"([^\"]+)\"",
)
GO_LAZY_RE = re.compile(
    r"(?:syscall\.)?(?:NewLazyDLL|LoadDLL)\s*\(\s*\"([^\"]+)\"\s*\)",
)
GO_PROC_RE = re.compile(
    r"\.(?:NewProc|FindProc)\s*\(\s*\"([^\"]+)\"\s*\)",
)
GO_PROC_DYN_RE = re.compile(r'\.(?:NewProc|FindProc)\s*\(\s*(?!")')


def apply(project, builder) -> dict:
    root = Path(project.root)
    files = _source_files(root, project)
    owners = _owners(builder)
    stats = {"files": 0, "edges": 0, "resolved": 0, "heuristic": 0}
    for rel in files:
        path = root / rel
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        stats["files"] += 1
        ext = path.suffix.lower()
        hits = []
        if ext in {".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hh"}:
            hits.extend(_scan_c(text))
        elif ext == ".cs":
            hits.extend(_scan_cs(text))
        elif ext == ".py":
            hits.extend(_scan_py(text))
        elif ext == ".rs":
            hits.extend(_scan_rust(text))
        elif ext == ".go":
            hits.extend(_scan_go(text))
        for hit in hits:
            src = _owner_at(owners, rel, hit["line"]) or _file_node(builder, rel)
            if src is None:
                src = builder.add_node("file", f"oslibs:{rel}", name=rel, file=rel, lang="oslibs")
            dst = _ensure_library(builder, hit.get("lib"), hit.get("symbol"))
            kind = hit["kind"]
            conf = hit["confidence"]
            attrs = {k: hit[k] for k in ("via", "runtime_name", "clsid", "com") if k in hit}
            builder.add_edge(src, dst, kind, file=rel, line=hit["line"], confidence=conf, **attrs)
            stats["edges"] += 1
            stats["resolved" if conf == RESOLVED else "heuristic"] += 1
    return stats if stats["edges"] or stats["files"] else {}


def _source_files(root: Path, project) -> list[str]:
    rules = path_rules(project, "common")
    out = []
    for dp, dn, fn in os.walk(root):
        rd = rel_dir(str(root), dp)
        dn[:] = rules.prune(rd, dn, dot=True)
        for name in fn:
            ext = os.path.splitext(name)[1].lower()
            if ext not in SOURCE_EXTS:
                continue
            rel = f"{rd}/{name}" if rd else name
            full = os.path.join(dp, name)
            if keep_file(full) and not rules.excluded(rel):
                out.append(rel)
    return out


def _owners(builder) -> dict[str, list[tuple[int, int, str]]]:
    by: dict[str, list[tuple[int, int, str]]] = {}
    kinds = {"function", "method", "script", "constructor", "ffi"}
    for n in builder.nodes.values():
        if n.kind not in kinds or not n.file or not n.line:
            continue
        lo = n.line
        hi = n.end_line or n.line
        by.setdefault(n.file, []).append((lo, hi, n.id))
    for rel in by:
        by[rel].sort(key=lambda r: (r[0], -(r[1] - r[0])))
    return by


def _owner_at(owners, rel: str, line: int) -> str | None:
    rows = owners.get(rel) or []
    hit = [r for r in rows if r[0] <= line <= max(r[1], r[0])]
    if hit:
        return min(hit, key=lambda r: (r[1] - r[0], -r[0]))[2]
    before = [r for r in rows if r[0] <= line]
    if before:
        return max(before, key=lambda r: r[0])[2]
    return None


def _file_node(builder, rel: str) -> str | None:
    for n in builder.nodes.values():
        if n.file == rel and n.kind in {"file", "module"}:
            return n.id
    # last resort: a node whose file matches
    for n in builder.nodes.values():
        if n.file == rel:
            return n.id
    return None


def _ensure_library(builder, lib: str | None, symbol: str | None) -> str:
    lib_n = normalize_lib(lib or "unknown")
    if symbol:
        key = f"{lib_n}#{symbol}"
        nid = f"library:{key}"
        builder.add_node("library", key, name=symbol, lang="binary",
                         attrs={"library": lib_n, "symbol": symbol, "external": True})
        parent = f"library:{lib_n}"
        builder.add_node("library", lib_n, name=lib_n, lang="binary",
                         attrs={"library": lib_n, "external": True})
        builder.add_edge(parent, nid, "CONTAINS", confidence=RESOLVED)
        return nid
    builder.add_node("library", lib_n, name=lib_n, lang="binary",
                     attrs={"library": lib_n, "external": True})
    return f"library:{lib_n}"


def _line_of(text: str, idx: int) -> int:
    return text.count("\n", 0, idx) + 1


def _scan_c(text: str) -> list[dict]:
    hits = []
    last_lib = None
    last_lib_line = 0
    for m in PRAGMA_LIB_RE.finditer(text):
        lib = m.group(1)
        hits.append({"kind": "IMPORTS", "lib": lib, "symbol": None, "line": _line_of(text, m.start()),
                     "confidence": RESOLVED, "via": "pragma-comment-lib"})
    for m in LOAD_LIB_RE.finditer(text):
        last_lib = m.group(2)
        last_lib_line = _line_of(text, m.start())
        hits.append({"kind": "LOADS_LIBRARY", "lib": last_lib, "symbol": None, "line": last_lib_line,
                     "confidence": RESOLVED, "via": m.group(1)})
    for m in LOAD_LIB_DYN_RE.finditer(text):
        arg = (m.group(2) or "").lstrip("LuU")
        if arg.startswith(("\"", "'")):
            continue
        hits.append({"kind": "LOADS_LIBRARY", "lib": "unknown", "symbol": None, "line": _line_of(text, m.start()),
                     "confidence": HEURISTIC, "via": m.group(1), "runtime_name": True})
    for m in GETPROC_RE.finditer(text):
        line = _line_of(text, m.start())
        if m.group(1):
            lib = last_lib if last_lib and line - last_lib_line < 40 else "unknown"
            hits.append({"kind": "CALLS_LIBRARY", "lib": lib, "symbol": m.group(1), "line": line,
                         "confidence": RESOLVED if lib != "unknown" else HEURISTIC, "via": "GetProcAddress"})
        else:
            hits.append({"kind": "CALLS_LIBRARY", "lib": last_lib or "unknown", "symbol": m.group(2) or "?",
                         "line": line, "confidence": HEURISTIC, "via": "GetProcAddress", "runtime_name": True})
    if COCREATE_RE.search(text):
        hits.extend(_scan_com(text))
    return hits


def _scan_com(text: str) -> list[dict]:
    hits = []
    for m in COCREATE_RE.finditer(text):
        window = text[m.start(): m.start() + 400]
        line = _line_of(text, m.start())
        found = CLSID_RE.search(window)
        if not found:
            hits.append({"kind": "LOADS_LIBRARY", "lib": "ole32.dll", "symbol": "CoCreateInstance",
                         "line": line, "confidence": HEURISTIC, "via": "CoCreateInstance", "runtime_name": True})
            continue
        clsid = found.group(1).lower()
        mapped = COM_CLSIDS.get(clsid)
        if mapped:
            lib, iface = mapped
            hits.append({"kind": "CALLS_LIBRARY", "lib": lib, "symbol": iface, "line": line,
                         "confidence": RESOLVED, "via": "CoCreateInstance", "clsid": clsid, "com": iface})
        else:
            hits.append({"kind": "CALLS_LIBRARY", "lib": "ole32.dll", "symbol": "CoCreateInstance",
                         "line": line, "confidence": HEURISTIC, "via": "CoCreateInstance", "clsid": clsid})
    return hits


def _scan_cs(text: str) -> list[dict]:
    hits = []
    for m in DLLIMPORT_RE.finditer(text):
        lib, rest, method = m.group(1), m.group(2) or "", m.group(3)
        ep = ENTRYPOINT_RE.search(rest)
        symbol = ep.group(1) if ep else method
        via = "LibraryImport" if "LibraryImport" in m.group(0) else "DllImport"
        hits.append({"kind": "CALLS_LIBRARY", "lib": lib, "symbol": symbol, "line": _line_of(text, m.start()),
                     "confidence": RESOLVED, "via": via})
    if "CoCreateInstance" in text or "CLSID" in text:
        hits.extend(_scan_com(text) if "CoCreateInstance" in text else [])
    return hits


def _scan_py(text: str) -> list[dict]:
    hits = []
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return _scan_py_regex(text)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            hits.extend(_py_call(node))
        elif isinstance(node, ast.Attribute):
            hit = _py_windll_attr(node)
            if hit:
                hits.append(hit)
    # CoCreateInstance in Python COM (pythoncom / comtypes)
    if "CoCreateInstance" in text:
        hits.extend(_scan_com(text))
    return hits


def _py_call(node: ast.Call) -> list[dict]:
    name = _py_name(node.func)
    line = getattr(node, "lineno", 1)
    loaders = {
        "ctypes.CDLL", "ctypes.WinDLL", "ctypes.OleDLL", "ctypes.PyDLL",
        "CDLL", "WinDLL", "OleDLL", "PyDLL",
        "ctypes.cdll.LoadLibrary", "cdll.LoadLibrary", "windll.LoadLibrary",
        "cffi.FFI.dlopen", "ffi.dlopen",
    }
    short = name.split(".")[-1] if name else ""
    if name in loaders or short in {"CDLL", "WinDLL", "OleDLL", "PyDLL", "dlopen", "LoadLibrary"}:
        lib, runtime = _py_str_arg(node)
        via = short or name
        if lib:
            return [{"kind": "LOADS_LIBRARY", "lib": lib, "symbol": None, "line": line,
                     "confidence": RESOLVED, "via": via}]
        return [{"kind": "LOADS_LIBRARY", "lib": "unknown", "symbol": None, "line": line,
                 "confidence": HEURISTIC, "via": via, "runtime_name": True}]
    return []


def _py_windll_attr(node: ast.Attribute) -> dict | None:
    # ctypes.windll.advapi32.CryptEncrypt  /  windll.kernel32.VirtualAlloc
    chain = _py_attr_chain(node)
    if not chain:
        return None
    parts = chain.split(".")
    for i, p in enumerate(parts):
        if p in {"windll", "cdll", "oledll", "pydll"} and i + 2 < len(parts):
            lib, sym = parts[i + 1], parts[i + 2]
            if lib and sym and not sym.startswith("_"):
                return {"kind": "CALLS_LIBRARY", "lib": lib, "symbol": sym,
                        "line": getattr(node, "lineno", 1), "confidence": RESOLVED, "via": f"ctypes.{p}"}
        if p in {"windll", "cdll", "oledll"} and i + 1 < len(parts) and i + 2 == len(parts):
            lib = parts[i + 1]
            return {"kind": "LOADS_LIBRARY", "lib": lib, "symbol": None,
                    "line": getattr(node, "lineno", 1), "confidence": RESOLVED, "via": f"ctypes.{p}"}
    return None


def _py_attr_chain(node) -> str | None:
    parts = []
    cur = node
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        parts.append(cur.id)
        return ".".join(reversed(parts))
    return None


def _py_name(node) -> str:
    if isinstance(node, ast.Name):
        return node.id
    chain = _py_attr_chain(node) if isinstance(node, ast.Attribute) else None
    return chain or ""


def _py_str_arg(node: ast.Call) -> tuple[str | None, bool]:
    if not node.args:
        return None, True
    a0 = node.args[0]
    if isinstance(a0, ast.Constant) and isinstance(a0.value, str):
        return a0.value, False
    return None, True


def _scan_py_regex(text: str) -> list[dict]:
    hits = []
    for m in re.finditer(r"\b(?:ctypes\.)?(?:CDLL|WinDLL|OleDLL|PyDLL)\s*\(\s*['\"]([^'\"]+)['\"]", text):
        hits.append({"kind": "LOADS_LIBRARY", "lib": m.group(1), "symbol": None,
                     "line": _line_of(text, m.start()), "confidence": RESOLVED, "via": "ctypes"})
    for m in re.finditer(r"\b(?:ctypes\.)?(?:windll|cdll|oledll)\.(\w+)\.(\w+)", text):
        hits.append({"kind": "CALLS_LIBRARY", "lib": m.group(1), "symbol": m.group(2),
                     "line": _line_of(text, m.start()), "confidence": RESOLVED, "via": "ctypes.windll"})
    for m in re.finditer(r"\b(?:ffi\.)?dlopen\s*\(\s*['\"]([^'\"]+)['\"]", text):
        hits.append({"kind": "LOADS_LIBRARY", "lib": m.group(1), "symbol": None,
                     "line": _line_of(text, m.start()), "confidence": RESOLVED, "via": "cffi.dlopen"})
    return hits


def _scan_rust(text: str) -> list[dict]:
    hits = []
    links = [(m.start(), m.group(1), _line_of(text, m.start())) for m in RUST_LINK_RE.finditer(text)]
    for start, lib, line in links:
        hits.append({"kind": "IMPORTS", "lib": lib, "symbol": None, "line": line,
                     "confidence": RESOLVED, "via": "link"})
    for m in RUST_EXTERN_RE.finditer(text):
        line = _line_of(text, m.start())
        # nearest preceding #[link]
        lib = "unknown"
        for start, name, _ in links:
            if start < m.start():
                lib = name
        body = m.group(1)
        fns = RUST_FN_RE.findall(body)
        if not fns:
            hits.append({"kind": "IMPORTS", "lib": lib, "symbol": None, "line": line,
                         "confidence": RESOLVED if lib != "unknown" else HEURISTIC, "via": "extern-C"})
        for fn in fns:
            hits.append({"kind": "CALLS_LIBRARY", "lib": lib, "symbol": fn, "line": line,
                         "confidence": RESOLVED if lib != "unknown" else HEURISTIC, "via": "extern-C"})
    return hits


def _scan_go(text: str) -> list[dict]:
    hits = []
    last_lib = None
    for m in GO_CGO_RE.finditer(text):
        local, sym, lib = m.group(1), m.group(2), m.group(3)
        hits.append({"kind": "IMPORTS", "lib": lib, "symbol": sym, "line": _line_of(text, m.start()),
                     "confidence": RESOLVED, "via": "cgo_import_dynamic", "local": local})
    for m in GO_LAZY_RE.finditer(text):
        last_lib = m.group(1)
        hits.append({"kind": "LOADS_LIBRARY", "lib": last_lib, "symbol": None, "line": _line_of(text, m.start()),
                     "confidence": RESOLVED, "via": "NewLazyDLL"})
    for m in GO_PROC_RE.finditer(text):
        hits.append({"kind": "CALLS_LIBRARY", "lib": last_lib or "unknown", "symbol": m.group(1),
                     "line": _line_of(text, m.start()),
                     "confidence": RESOLVED if last_lib else HEURISTIC, "via": "NewProc"})
    for m in GO_PROC_DYN_RE.finditer(text):
        hits.append({"kind": "CALLS_LIBRARY", "lib": last_lib or "unknown", "symbol": "?",
                     "line": _line_of(text, m.start()), "confidence": HEURISTIC, "via": "NewProc",
                     "runtime_name": True})
    return hits
