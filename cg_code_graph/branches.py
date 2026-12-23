"""Enum / sealed-type / discriminated-union branch sites.

`cg branches <EnumSymbol>` (and MCP `branches`) lists every `switch` / `when` /
`match` / chained-equality site over a named enum, sealed type or string union,
with the cases each site handles explicitly, the declared cases it misses, and
whether a `default` / `else` / `_` catch-all is present.

Extraction is source-based and stack-agnostic: TypeScript enums and string /
discriminated unions, Python `Enum` / `StrEnum` / `Literal` with `match` /
`elif`, Swift `enum` + `switch`, Kotlin `enum class` / `sealed class` /
`sealed interface` + `when`, Dart `enum` / `sealed class` + `switch`, Rust
`enum` + `match`, Go typed `const` / `iota` + `switch`, PHP `enum` + `match` /
`switch`, and Java / C# enums and sealed types where they appear.
"""
from __future__ import annotations

import ast
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

SOURCE_EXTS = {
    ".py", ".pyi",
    ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs",
    ".swift",
    ".kt", ".kts",
    ".dart",
    ".rs",
    ".go",
    ".php",
    ".java",
    ".cs",
}
SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "vendor", "out", "dist", "build",
    ".venv", "venv", "__pycache__", ".dart_tool", "target", "Pods", ".build",
    "coverage", ".nuxt", ".next", ".output", ".tox", ".mypy_cache", ".pytest_cache",
    "DerivedData", ".gradle", "bin", "obj",
}
CATCH_ALL = frozenset({
    "default", "else", "_", "case _", "*", "otherwise",
})
IDENT = r"[A-Za-z_][\w]*"
QUAL = rf"(?:{IDENT}(?:\.|::))*{IDENT}"

LANG_OF = {
    ".py": "python", ".pyi": "python",
    ".ts": "typescript", ".tsx": "typescript", ".js": "javascript",
    ".jsx": "javascript", ".mjs": "javascript", ".cjs": "javascript",
    ".swift": "swift", ".kt": "kotlin", ".kts": "kotlin", ".dart": "dart",
    ".rs": "rust", ".go": "go", ".php": "php", ".java": "java", ".cs": "csharp",
}


@dataclass
class TypeDef:
    name: str
    kind: str  # enum | sealed | union | literal | const
    file: str
    line: int
    lang: str
    cases: list[str] = field(default_factory=list)
    values: dict[str, str] = field(default_factory=dict)  # case -> literal
    discriminant: str | None = None
    aliases: list[str] = field(default_factory=list)

    def all_names(self) -> set[str]:
        names = {self.name, *self.aliases}
        names.update(self.cases)
        names.update(self.values.values())
        return names


@dataclass
class BranchSite:
    file: str
    line: int
    symbol: str
    form: str
    scrutinee: str
    type_hint: str | None
    cases: list[str]
    has_catch_all: bool
    lang: str
    raw_cases: list[str] = field(default_factory=list)


def _norm(path: str | None) -> str:
    return (path or "").replace("\\", "/")


def _line_of(src: str, idx: int) -> int:
    return src.count("\n", 0, max(0, idx)) + 1


def _lang(path: str) -> str:
    return LANG_OF.get(Path(path).suffix.lower(), "")


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def collect_files(root: str | Path, extra: list[str] | None = None) -> dict[str, str]:
    """Repo-relative path -> source for every supported file under `root`."""
    root = Path(root)
    out: dict[str, str] = {}
    if root.is_dir():
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
            for name in filenames:
                p = Path(dirpath) / name
                if p.suffix.lower() not in SOURCE_EXTS:
                    continue
                rel = _norm(str(p.relative_to(root)))
                text = _read(p)
                if text is not None:
                    out[rel] = text
    for rel in extra or []:
        rel = _norm(rel)
        if rel in out:
            continue
        p = root / rel
        if p.is_file() and p.suffix.lower() in SOURCE_EXTS:
            text = _read(p)
            if text is not None:
                out[rel] = text
    return out


def files_from_store(st, root: str | Path) -> dict[str, str]:
    extra = []
    try:
        extra = [r["path"] for r in st.q("SELECT path FROM files")]
    except Exception:  # noqa: BLE001
        extra = []
    try:
        extra += [r["file"] for r in st.q("SELECT DISTINCT file FROM nodes WHERE file IS NOT NULL")]
    except Exception:  # noqa: BLE001
        pass
    return collect_files(root, extra)


# --------------------------------------------------------------------------- comments / strings

def _strip_comments(src: str, lang: str) -> str:
    """Replace comments with spaces so line numbers stay stable."""
    if lang == "python":
        return _strip_python_comments(src)
    out = []
    i, n = 0, len(src)
    while i < n:
        ch = src[i]
        nxt = src[i + 1] if i + 1 < n else ""
        if ch in ("'", '"', "`"):
            q = ch
            out.append(ch)
            i += 1
            while i < n:
                out.append(src[i])
                if src[i] == "\\" and i + 1 < n:
                    out.append(src[i + 1])
                    i += 2
                    continue
                if src[i] == q:
                    i += 1
                    break
                i += 1
            continue
        if ch == "/" and nxt == "/":
            while i < n and src[i] != "\n":
                out.append(" ")
                i += 1
            continue
        if ch == "/" and nxt == "*":
            out.append("  ")
            i += 2
            while i < n and not (src[i] == "*" and i + 1 < n and src[i + 1] == "/"):
                out.append("\n" if src[i] == "\n" else " ")
                i += 1
            if i < n:
                out.append("  ")
                i += 2
            continue
        if lang == "php" and ch == "#":
            while i < n and src[i] != "\n":
                out.append(" ")
                i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _strip_python_comments(src: str) -> str:
    out = []
    i, n = 0, len(src)
    while i < n:
        ch = src[i]
        if ch in ("'", '"'):
            q = ch
            triple = src[i:i + 3] == q * 3
            out.append(src[i:i + (3 if triple else 1)])
            i += 3 if triple else 1
            end = q * (3 if triple else 1)
            while i < n:
                if src[i] == "\\" and not triple and i + 1 < n:
                    out.append(src[i:i + 2])
                    i += 2
                    continue
                if src.startswith(end, i):
                    out.append(end)
                    i += len(end)
                    break
                out.append(src[i])
                i += 1
            continue
        if ch == "#":
            while i < n and src[i] != "\n":
                out.append(" ")
                i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _match_pair(src: str, open_idx: int, open_ch: str = "{", close_ch: str = "}") -> int:
    """Index of the matching closer, or -1."""
    depth = 0
    i, n = open_idx, len(src)
    while i < n:
        ch = src[i]
        if ch in ("'", '"', "`"):
            q = ch
            i += 1
            while i < n:
                if src[i] == "\\":
                    i += 2
                    continue
                if src[i] == q:
                    i += 1
                    break
                i += 1
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _norm_case(raw: str) -> str:
    s = (raw or "").strip()
    s = s.strip("'\"`")
    s = s.lstrip(".")
    if "::" in s:
        s = s.split("::")[-1]
    if "." in s:
        s = s.split(".")[-1]
    s = s.split("(")[0].strip()
    s = re.sub(r"\s+.*", "", s)
    return s


def _is_catch(label: str) -> bool:
    t = (label or "").strip().rstrip(":")
    t = t.replace("case ", "").strip()
    return t.lower() in CATCH_ALL or t in ("_", "default", "else")


# --------------------------------------------------------------------------- enclosing symbol

_SYM_RES = [
    re.compile(rf"^\s*(?:async\s+)?def\s+({IDENT})\s*\("),
    re.compile(rf"^\s*(?:export\s+)?(?:async\s+)?function\s+({IDENT})\s*\("),
    re.compile(rf"^\s*(?:export\s+)?(?:const|let|var)\s+({IDENT})\s*="),
    re.compile(rf"^\s*(?:public|private|protected|internal|fileprivate|open|override|static|final|suspend|mutating|\s)*func\s+({IDENT})\s*\("),
    re.compile(rf"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?fn\s+({IDENT})\s*\("),
    re.compile(rf"^\s*func\s+(?:\([^)]+\)\s+)?({IDENT})\s*\("),
    re.compile(rf"^\s*(?:(?:public|private|protected|internal|static|final|override|suspend|open|abstract)\s+)*fun\s+({IDENT})\s*\("),
    re.compile(rf"^\s*(?:(?:public|private|protected|static|final|synchronized)\s+)*[\w.<>,\[\]?]+\s+({IDENT})\s*\("),
    re.compile(rf"^\s*(?:(?:public|private|protected|static)\s+)*function\s+({IDENT})\s*\("),
]


def enclosing_symbol(src: str, line: int) -> str:
    lines = src.splitlines()
    for i in range(min(line, len(lines)) - 1, -1, -1):
        text = lines[i]
        for rx in _SYM_RES:
            m = rx.search(text)
            if m and m.group(1) not in ("if", "for", "while", "switch", "match", "when", "catch"):
                return m.group(1)
    return ""


# --------------------------------------------------------------------------- type extraction

def extract_types(path: str, src: str) -> list[TypeDef]:
    lang = _lang(path)
    clean = _strip_comments(src, lang)
    if lang == "python":
        return _py_types(path, src, clean)
    if lang in ("typescript", "javascript"):
        return _ts_types(path, clean, lang)
    if lang == "swift":
        return _swift_types(path, clean)
    if lang == "kotlin":
        return _kotlin_types(path, clean)
    if lang == "dart":
        return _dart_types(path, clean)
    if lang == "rust":
        return _rust_types(path, clean)
    if lang == "go":
        return _go_types(path, clean)
    if lang == "php":
        return _php_types(path, clean)
    if lang == "java":
        return _java_types(path, clean)
    if lang == "csharp":
        return _cs_types(path, clean)
    return []


def _add_case(td: TypeDef, name: str, value: str | None = None) -> None:
    name = _norm_case(name)
    if not name or name in CATCH_ALL or name in td.cases:
        if value and name:
            td.values[name] = value
        return
    td.cases.append(name)
    if value:
        td.values[name] = value.strip("'\"")


def _py_types(path: str, raw: str, clean: str) -> list[TypeDef]:
    out: list[TypeDef] = []
    try:
        tree = ast.parse(raw)
    except SyntaxError:
        return _py_types_regex(path, clean)
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            bases = []
            for b in node.bases:
                if isinstance(b, ast.Name):
                    bases.append(b.id)
                elif isinstance(b, ast.Attribute):
                    bases.append(b.attr)
            if not any(x in ("Enum", "StrEnum", "IntEnum", "Flag", "IntFlag") for x in bases):
                continue
            td = TypeDef(node.name, "enum", path, node.lineno, "python")
            for stmt in node.body:
                if isinstance(stmt, ast.Assign):
                    for t in stmt.targets:
                        if isinstance(t, ast.Name) and not t.id.startswith("_"):
                            val = None
                            if isinstance(stmt.value, ast.Constant):
                                val = str(stmt.value.value)
                            _add_case(td, t.id, val)
                elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                    if not stmt.target.id.startswith("_"):
                        val = None
                        if isinstance(stmt.value, ast.Constant):
                            val = str(stmt.value.value)
                        _add_case(td, stmt.target.id, val)
            if td.cases:
                out.append(td)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            lits = _literal_values(node.annotation)
            if lits:
                td = TypeDef(node.target.id, "literal", path, node.lineno, "python", cases=list(lits))
                td.values = {v: v for v in lits}
                out.append(td)
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            # Status = Literal["a", "b"]  (no annotation on the name)
            lits = _literal_values(node.value) if isinstance(node.value, ast.Subscript) else []
            if not lits and isinstance(node.value, ast.Call):
                pass
            # also: X: TypeAlias = Literal[...] handled above via AnnAssign
    # module-level `Name = Literal[...]` without annotation
    for node in getattr(tree, "body", []):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            lits = _literal_from_expr(node.value)
            if lits:
                td = TypeDef(node.targets[0].id, "literal", path, node.lineno, "python", cases=list(lits))
                td.values = {v: v for v in lits}
                out.append(td)
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
            lits = _literal_from_expr(node.value) or _literal_values(node.annotation)
            if lits and not any(t.name == node.target.id for t in out):
                td = TypeDef(node.target.id, "literal", path, node.lineno, "python", cases=list(lits))
                td.values = {v: v for v in lits}
                out.append(td)
    return out


def _literal_values(node) -> list[str]:
    if node is None:
        return []
    return _literal_from_expr(node)


def _literal_from_expr(node) -> list[str]:
    if isinstance(node, ast.Subscript):
        base = node.value
        name = base.id if isinstance(base, ast.Name) else (base.attr if isinstance(base, ast.Attribute) else "")
        if name != "Literal":
            return []
        sl = node.slice
        elts = sl.elts if isinstance(sl, ast.Tuple) else [sl]
        vals = []
        for e in elts:
            if isinstance(e, ast.Constant) and isinstance(e.value, (str, int)):
                vals.append(str(e.value))
        return vals
    return []


def _py_types_regex(path: str, src: str) -> list[TypeDef]:
    out = []
    for m in re.finditer(rf"^class\s+({IDENT})\s*\([^)]*(?:Enum|StrEnum|IntEnum)[^)]*\)\s*:", src, re.M):
        td = TypeDef(m.group(1), "enum", path, _line_of(src, m.start()), "python")
        body = src[m.end():]
        for cm in re.finditer(rf"(?m)^\s+({IDENT})\s*=", body):
            if cm.group(1).startswith("_"):
                continue
            # stop at next top-level class/def roughly: indent of first member
            _add_case(td, cm.group(1))
            if body[cm.end():].lstrip().startswith(("class ", "def ")):
                break
        if td.cases:
            out.append(td)
    for m in re.finditer(rf"^({IDENT})\s*(?::[^=]+)?=\s*Literal\[([^\]]+)\]", src, re.M):
        vals = re.findall(r"""['"]([^'"]+)['"]""", m.group(2))
        if vals:
            td = TypeDef(m.group(1), "literal", path, _line_of(src, m.start()), "python", cases=vals)
            td.values = {v: v for v in vals}
            out.append(td)
    return out


def _brace_body(src: str, open_idx: int) -> str:
    end = _match_pair(src, open_idx)
    return src[open_idx + 1:end] if end > open_idx else ""


def _ts_type_body(src: str, start: int) -> str:
    """Text of a TypeScript type alias, stopping at a `;` outside braces / strings."""
    i, n = start, len(src)
    depth = 0
    while i < n:
        ch = src[i]
        if ch in ("'", '"', "`"):
            q = ch
            i += 1
            while i < n:
                if src[i] == "\\":
                    i += 2
                    continue
                if src[i] == q:
                    i += 1
                    break
                i += 1
            continue
        if ch in "{[(":
            depth += 1
        elif ch in "}])":
            depth = max(0, depth - 1)
        elif ch == ";" and depth == 0:
            return src[start:i]
        elif ch == "\n" and depth == 0 and i + 1 < n and src[i + 1] not in " \t|&":
            # next declaration
            rest = src[i + 1:].lstrip()
            if rest.startswith(("export ", "type ", "enum ", "function ", "const ", "class ", "interface ")):
                return src[start:i]
        i += 1
    return src[start:]


def _ts_types(path: str, src: str, lang: str) -> list[TypeDef]:
    out = []
    for m in re.finditer(rf"\b(?:export\s+)?(?:const\s+)?enum\s+({IDENT})\s*\{{", src):
        td = TypeDef(m.group(1), "enum", path, _line_of(src, m.start()), lang)
        body = _brace_body(src, m.end() - 1)
        for cm in re.finditer(rf"({IDENT})\s*(?:=\s*([^,\n]+))?", body):
            name = cm.group(1)
            if name in ("enum",):
                continue
            val = (cm.group(2) or "").strip().rstrip(",")
            lit = None
            sm = re.match(r"""['"]([^'"]+)['"]""", val)
            if sm:
                lit = sm.group(1)
            _add_case(td, name, lit)
        if td.cases:
            out.append(td)
    for m in re.finditer(
            rf"\b(?:export\s+)?type\s+({IDENT})\s*=\s*((?:\|?\s*['\"][^'\"]+['\"]\s*)+)\s*;?", src):
        vals = re.findall(r"""['"]([^'"]+)['"]""", m.group(2))
        if len(vals) >= 2:
            td = TypeDef(m.group(1), "union", path, _line_of(src, m.start()), lang, cases=list(vals))
            td.values = {v: v for v in vals}
            out.append(td)
    # discriminated unions: type Event = { kind: "a"; ... } | { kind: "b"; ... }
    for m in re.finditer(rf"\b(?:export\s+)?type\s+({IDENT})\s*=\s*", src):
        body = _ts_type_body(src, m.end())
        if "{" not in body or "|" not in body:
            continue
        discs = re.findall(
            r"""(?:kind|type|tag|status|variant)\s*[?]?\s*:\s*['"]([^'"]+)['"]""", body)
        if len(set(discs)) >= 2:
            field = "kind"
            fm = re.search(r"""\b(kind|type|tag|status|variant)\s*[?]?\s*:""", body)
            if fm:
                field = fm.group(1)
            td = TypeDef(m.group(1), "union", path, _line_of(src, m.start()), lang,
                         cases=list(dict.fromkeys(discs)), discriminant=field)
            td.values = {v: v for v in td.cases}
            out.append(td)
    return out


def _swift_types(path: str, src: str) -> list[TypeDef]:
    out = []
    for m in re.finditer(rf"\benum\s+({IDENT})\b[^{{]*\{{", src):
        td = TypeDef(m.group(1), "enum", path, _line_of(src, m.start()), "swift")
        body = _brace_body(src, m.end() - 1)
        for cm in re.finditer(r"\bcase\s+([^:\n]+)", body):
            chunk = cm.group(1)
            # stop at nested decls
            for part in chunk.split(","):
                name = part.strip().split("(")[0].split("=")[0].strip()
                if name and name[0].isalpha() or (name and name[0] == "_"):
                    val = None
                    vm = re.search(r"""=\s*['"]([^'"]+)['"]""", part)
                    if vm:
                        val = vm.group(1)
                    _add_case(td, name, val)
        if td.cases:
            out.append(td)
    return out


def _kotlin_types(path: str, src: str) -> list[TypeDef]:
    out = []
    for m in re.finditer(rf"\benum\s+class\s+({IDENT})\b[^{{]*\{{", src):
        td = TypeDef(m.group(1), "enum", path, _line_of(src, m.start()), "kotlin")
        body = _brace_body(src, m.end() - 1)
        head = body.split(";")[0]
        for part in head.split(","):
            cm = re.match(rf"\s*({IDENT})\b", part)
            if not cm:
                continue
            name = cm.group(1)
            if name in ("companion", "object", "fun", "val", "var", "constructor"):
                continue
            _add_case(td, name)
        if td.cases:
            out.append(td)
    sealed = {}
    for m in re.finditer(rf"\bsealed\s+(?:class|interface)\s+({IDENT})\b", src):
        td = TypeDef(m.group(1), "sealed", path, _line_of(src, m.start()), "kotlin")
        sealed[m.group(1)] = td
        out.append(td)
    if sealed:
        for m in re.finditer(
                rf"\b(?:data\s+|class|object)\s+({IDENT})\b[^{{\n]*[:]\s*({IDENT})\b", src):
            parent = m.group(2)
            if parent in sealed:
                _add_case(sealed[parent], m.group(1))
        # nested subclasses inside the sealed body
        for name, td in sealed.items():
            m = re.search(rf"\bsealed\s+(?:class|interface)\s+{name}\b[^{{]*\{{", src)
            if not m:
                continue
            body = _brace_body(src, m.end() - 1)
            for cm in re.finditer(rf"\b(?:data\s+)?(?:class|object)\s+({IDENT})\b", body):
                if cm.group(1) != name:
                    _add_case(td, cm.group(1))
    return [t for t in out if t.cases]


def _dart_types(path: str, src: str) -> list[TypeDef]:
    out = []
    for m in re.finditer(rf"\benum\s+({IDENT})\s*(?:<[^>]+>)?\s*\{{", src):
        td = TypeDef(m.group(1), "enum", path, _line_of(src, m.start()), "dart")
        body = _brace_body(src, m.end() - 1)
        head = body.split(";")[0]
        for part in head.split(","):
            cm = re.match(rf"\s*({IDENT})\b", part)
            if cm and cm.group(1) not in ("const",):
                _add_case(td, cm.group(1))
        if td.cases:
            out.append(td)
    sealed = {}
    for m in re.finditer(rf"\bsealed\s+class\s+({IDENT})\b", src):
        td = TypeDef(m.group(1), "sealed", path, _line_of(src, m.start()), "dart")
        sealed[m.group(1)] = td
        out.append(td)
    for m in re.finditer(rf"\bclass\s+({IDENT})\s+extends\s+({IDENT})\b", src):
        if m.group(2) in sealed:
            _add_case(sealed[m.group(2)], m.group(1))
    return [t for t in out if t.cases]


def _rust_types(path: str, src: str) -> list[TypeDef]:
    out = []
    for m in re.finditer(rf"\benum\s+({IDENT})\b[^{{]*\{{", src):
        td = TypeDef(m.group(1), "enum", path, _line_of(src, m.start()), "rust")
        body = _brace_body(src, m.end() - 1)
        depth = 0
        buf = []
        parts = []
        for ch in body:
            if ch in "{([":
                depth += 1
            elif ch in "})]":
                depth = max(0, depth - 1)
            if ch == "," and depth == 0:
                parts.append("".join(buf))
                buf = []
            else:
                buf.append(ch)
        if buf:
            parts.append("".join(buf))
        for part in parts:
            name = part.strip().split("(")[0].split("{")[0].split("=")[0].strip()
            name = name.split()[-1] if name.split() else ""
            if name and re.match(IDENT + r"$", name):
                _add_case(td, name)
        if td.cases:
            out.append(td)
    return out


def _go_types(path: str, src: str) -> list[TypeDef]:
    out = []
    types = {m.group(1) for m in re.finditer(rf"\btype\s+({IDENT})\s+(?:int|string|byte|uint\w*)\b", src)}
    for m in re.finditer(r"\bconst\s*\((.*?)\)", src, re.S):
        body = m.group(1)
        current_type = None
        td = None
        iota = "iota" in body
        if not iota and not types:
            continue
        names = []
        typed = None
        for line in body.splitlines():
            line = line.split("//")[0].strip().rstrip(",")
            if not line:
                continue
            tm = re.search(rf"\b({IDENT})\s*$", line)
            # Name Type = iota   or   Name Type
            m1 = re.match(rf"({IDENT})\s+({IDENT})\s*(?:=|$)", line)
            m2 = re.match(rf"({IDENT})\s*=", line)
            m3 = re.match(rf"({IDENT})\s*$", line)
            if m1 and (m1.group(2) in types or m1.group(2)[0].isupper()):
                typed = m1.group(2)
                names.append(m1.group(1))
            elif m2:
                names.append(m2.group(1))
            elif m3:
                names.append(m3.group(1))
        if typed and typed in types and names:
            td = TypeDef(typed, "const", path, _line_of(src, m.start()), "go", cases=list(dict.fromkeys(names)))
            out.append(td)
        elif iota and names and types:
            # untyped iota block: attach to the single nearby type if unique
            if len(types) == 1:
                tname = next(iter(types))
                td = TypeDef(tname, "const", path, _line_of(src, m.start()), "go",
                             cases=list(dict.fromkeys(names)))
                out.append(td)
    return out


def _php_types(path: str, src: str) -> list[TypeDef]:
    out = []
    for m in re.finditer(rf"\benum\s+({IDENT})\b[^{{]*\{{", src):
        td = TypeDef(m.group(1), "enum", path, _line_of(src, m.start()), "php")
        body = _brace_body(src, m.end() - 1)
        for cm in re.finditer(rf"\bcase\s+({IDENT})\s*(?:=\s*([^;]+))?", body):
            val = None
            if cm.group(2):
                sm = re.search(r"""['"]([^'"]+)['"]""", cm.group(2))
                if sm:
                    val = sm.group(1)
            _add_case(td, cm.group(1), val)
        if td.cases:
            out.append(td)
    return out


def _java_types(path: str, src: str) -> list[TypeDef]:
    out = []
    for m in re.finditer(rf"\benum\s+({IDENT})\b[^{{]*\{{", src):
        td = TypeDef(m.group(1), "enum", path, _line_of(src, m.start()), "java")
        body = _brace_body(src, m.end() - 1)
        head = body.split(";")[0]
        for part in head.split(","):
            cm = re.match(rf"\s*({IDENT})\b", part)
            if cm:
                _add_case(td, cm.group(1))
        if td.cases:
            out.append(td)
    sealed = {}
    for m in re.finditer(rf"\bsealed\s+(?:class|interface)\s+({IDENT})\b[^{{]*", src):
        td = TypeDef(m.group(1), "sealed", path, _line_of(src, m.start()), "java")
        sealed[m.group(1)] = td
        permits = re.search(r"permits\s+([^{]+)", m.group(0) + src[m.end():m.end() + 200])
        if permits:
            for name in re.findall(IDENT, permits.group(1)):
                if name != "permits":
                    _add_case(td, name)
        out.append(td)
    return [t for t in out if t.cases]


def _cs_types(path: str, src: str) -> list[TypeDef]:
    out = []
    for m in re.finditer(rf"\benum\s+({IDENT})\b[^{{]*\{{", src):
        td = TypeDef(m.group(1), "enum", path, _line_of(src, m.start()), "csharp")
        body = _brace_body(src, m.end() - 1)
        for part in body.split(","):
            cm = re.match(rf"\s*({IDENT})\b", part)
            if cm:
                _add_case(td, cm.group(1))
        if td.cases:
            out.append(td)
    return out


# --------------------------------------------------------------------------- branch sites

def extract_sites(path: str, src: str) -> list[BranchSite]:
    lang = _lang(path)
    clean = _strip_comments(src, lang)
    sites: list[BranchSite] = []
    if lang == "python":
        sites.extend(_py_sites(path, src, clean))
    else:
        sites.extend(_c_like_sites(path, clean, lang))
    sites.extend(_if_chain_sites(path, clean, lang))
    # de-dupe by (line, form)
    seen, uniq = set(), []
    for s in sites:
        key = (s.line, s.form, s.scrutinee)
        if key in seen:
            continue
        seen.add(key)
        uniq.append(s)
    return uniq


def _site(path, src, line, form, scrutinee, cases, catch, lang, type_hint=None) -> BranchSite:
    explicit = []
    for c in cases:
        n = _norm_case(c)
        if not n or _is_catch(c) or _is_catch(n):
            catch = True
            continue
        if n not in explicit:
            explicit.append(n)
    return BranchSite(
        file=path, line=line, symbol=enclosing_symbol(src, line), form=form,
        scrutinee=scrutinee.strip(), type_hint=type_hint, cases=explicit,
        has_catch_all=catch, lang=lang, raw_cases=list(cases),
    )


def _py_sites(path: str, raw: str, clean: str) -> list[BranchSite]:
    out = []
    try:
        tree = ast.parse(raw)
    except SyntaxError:
        return _py_match_regex(path, clean)
    for node in ast.walk(tree):
        if isinstance(node, ast.Match):
            scr = ast.unparse(node.subject) if hasattr(ast, "unparse") else ""
            cases, catch = [], False
            for arm in node.cases:
                pat = arm.pattern
                labels = _py_pattern_labels(pat)
                if not labels:
                    catch = True
                for lb in labels:
                    if lb == "_":
                        catch = True
                    else:
                        cases.append(lb)
            hint = None
            out.append(_site(path, raw, node.lineno, "match", scr, cases, catch, "python", hint))
    return out


def _py_pattern_labels(pat) -> list[str]:
    if isinstance(pat, ast.MatchAs):
        if pat.pattern is None:
            return ["_"] if (pat.name in (None, "_")) else [pat.name or "_"]
        return _py_pattern_labels(pat.pattern)
    if isinstance(pat, ast.MatchOr):
        out = []
        for p in pat.patterns:
            out.extend(_py_pattern_labels(p))
        return out
    if isinstance(pat, ast.MatchValue):
        try:
            return [ast.unparse(pat.value)]
        except Exception:  # noqa: BLE001
            return []
    if isinstance(pat, ast.MatchSingleton):
        return [str(pat.value)]
    if isinstance(pat, ast.MatchClass):
        try:
            return [ast.unparse(pat.cls)]
        except Exception:  # noqa: BLE001
            return []
    if isinstance(pat, ast.MatchStar):
        return ["_"]
    return []


def _py_match_regex(path: str, src: str) -> list[BranchSite]:
    out = []
    for m in re.finditer(r"(?m)^([ \t]*)match\s+(.+):\s*$", src):
        indent = m.group(1)
        line = _line_of(src, m.start())
        rest = src[m.end():]
        cases, catch = [], False
        for cm in re.finditer(rf"(?m)^{indent}[ \t]+case\s+(.+):", rest):
            label = cm.group(1).strip()
            if label == "_" or label.startswith("_ "):
                catch = True
            else:
                cases.append(label.split()[0])
        out.append(_site(path, src, line, "match", m.group(2), cases, catch, "python"))
    return out


def _c_like_sites(path: str, src: str, lang: str) -> list[BranchSite]:
    out = []
    # switch (x) { ... }  /  switch x { ... }
    for m in re.finditer(r"\bswitch\s*(?:\(([^)]*)\)|([^{\n]+))\s*\{", src):
        scr = (m.group(1) or m.group(2) or "").strip()
        body = _brace_body(src, m.end() - 1)
        cases, catch = _switch_cases(body, lang)
        hint = _scrutinee_type(scr)
        out.append(_site(path, src, _line_of(src, m.start()), "switch", scr, cases, catch, lang, hint))
    # Kotlin when (x) { ... }  / when { ... }
    if lang == "kotlin":
        for m in re.finditer(r"\bwhen\s*(?:\(([^)]*)\))?\s*\{", src):
            scr = (m.group(1) or "").strip()
            body = _brace_body(src, m.end() - 1)
            cases, catch = _when_cases(body)
            out.append(_site(path, src, _line_of(src, m.start()), "when", scr, cases, catch, lang,
                             _scrutinee_type(scr)))
    # match x { ... }  (Rust)  /  PHP match (x) { ... }
    if lang in ("rust", "php"):
        for m in re.finditer(r"\bmatch\s*(?:\(([^)]*)\)|([^{\n]+))\s*\{", src):
            scr = (m.group(1) or m.group(2) or "").strip()
            body = _brace_body(src, m.end() - 1)
            cases, catch = _match_arms(body, lang)
            out.append(_site(path, src, _line_of(src, m.start()), "match", scr, cases, catch, lang,
                             _scrutinee_type(scr)))
    # Dart 3 switch expression: switch (x) { A => ..., _ => ... }
    if lang == "dart":
        for m in re.finditer(r"\bswitch\s*\(([^)]*)\)\s*\{", src):
            # already captured as switch; if body uses => also parse match-style arms
            body = _brace_body(src, m.end() - 1)
            if "=>" in body:
                cases, catch = _match_arms(body, lang)
                # replace the last switch site at this line if we got more cases
                line = _line_of(src, m.start())
                for s in out:
                    if s.line == line and s.form == "switch" and cases:
                        s.cases = [_norm_case(c) for c in cases if not _is_catch(c)]
                        s.has_catch_all = s.has_catch_all or catch
    return out


def _switch_cases(body: str, lang: str) -> tuple[list[str], bool]:
    cases, catch = [], False
    if lang == "swift":
        for m in re.finditer(r"\bcase\s+([^:\n]+):", body):
            for part in m.group(1).split(","):
                lab = part.strip()
                if _is_catch(lab) or lab == "_":
                    catch = True
                else:
                    cases.append(lab)
        if re.search(r"\bdefault\s*:", body):
            catch = True
        return cases, catch
    for m in re.finditer(r"\bcase\s+([^:\n]+):", body):
        for part in re.split(r",", m.group(1)):
            lab = part.strip()
            if not lab:
                continue
            if _is_catch(lab):
                catch = True
            else:
                cases.append(lab)
    if re.search(r"\bdefault\s*:", body):
        catch = True
    # Dart / others: `default =>` or `_ =>`
    if re.search(r"(?:^|\n)\s*(?:default|_)\s*=>", body):
        catch = True
    return cases, catch


def _when_cases(body: str) -> tuple[list[str], bool]:
    cases, catch = [], False
    for m in re.finditer(r"(?m)^\s*(.+?)\s*->", body):
        lab = m.group(1).strip()
        if lab.startswith("else"):
            catch = True
            continue
        # is Foo, Foo.BAR, BAR
        lab = re.sub(r"^is\s+", "", lab)
        for part in lab.split(","):
            p = part.strip()
            if _is_catch(p):
                catch = True
            elif p:
                cases.append(p)
    if re.search(r"\belse\s*->", body):
        catch = True
    return cases, catch


def _match_arms(body: str, lang: str) -> tuple[list[str], bool]:
    cases, catch = [], False
    for m in re.finditer(r"(?m)^\s*(.+?)\s*=>", body):
        lab = m.group(1).strip().rstrip(",")
        if lab in ("_", "default") or lab.startswith("_ "):
            catch = True
            continue
        # PHP: Status::Open, 'open'
        for part in lab.split(","):
            p = part.strip()
            if _is_catch(p):
                catch = True
            elif p:
                cases.append(p)
    if re.search(r"(?:^|\n)\s*(?:_|default)\s*=>", body):
        catch = True
    return cases, catch


def _scrutinee_type(scr: str) -> str | None:
    # `x as Status`, typed scrutinee is rare; look for EnumName. or EnumName::
    m = re.search(rf"\b({IDENT})\s*(?:\.|::)", scr)
    if m and m.group(1)[0].isupper():
        return m.group(1)
    return None


def _if_chain_sites(path: str, src: str, lang: str) -> list[BranchSite]:
    """Chained equality dispatch: if x == A / elif x == B / else."""
    out = []
    if lang == "python":
        return _py_if_chains(path, src)
    # generic: if (... == CASE) ... else if ... else
    lines = src.splitlines()
    i = 0
    eq = re.compile(
        rf"""(?:if|else\s+if|elif)\s*\(?\s*([^)=]+?)\s*(?:===|==|!=)\s*([^\s)&|]+)|"""
        rf"""(?:if|else\s+if|elif)\s*\(?\s*([^\s)&|]+)\s*(?:===|==)\s*([^)=]+?)\)?"""
    )
    while i < len(lines):
        line = lines[i]
        if not re.search(r"\bif\b", line) or not re.search(r"===|==", line):
            i += 1
            continue
        cases, catch, scr = [], False, ""
        start = i + 1
        j = i
        while j < len(lines):
            t = lines[j]
            m = re.search(
                rf"""(?:if|elif|else\s+if)\s*\(?\s*(.+?)\s*(?:===|==)\s*(.+?)(?:\)|\s*\{{|\s*:|$)""",
                t)
            if m and (j == i or re.search(r"\b(?:elif|else\s+if)\b", t)):
                left, right = m.group(1).strip(), m.group(2).strip().rstrip("{:").strip()
                # pick the side that looks like a case
                case, other = right, left
                if re.match(rf"""['"]?.?{IDENT}""", left) and not re.search(r"\.|::|['\"]", right or ""):
                    pass
                if re.search(r"""['"]|\.|::|^[A-Z_]""", right) or right[:1].isupper():
                    case, other = right, left
                elif re.search(r"""['"]|\.|::|^[A-Z_]""", left):
                    case, other = left, right
                scr = scr or other
                cases.append(case)
                j += 1
                continue
            if re.search(r"\belse\b", t) and not re.search(r"\belse\s+if\b", t):
                catch = True
                break
            if j > i and t.strip() and not t.strip().startswith(("}", "{", "//")):
                # still inside chain?
                if re.search(r"\b(?:elif|else if|else)\b", t):
                    j += 1
                    continue
                break
            j += 1
            if j - i > 40:
                break
        if len(cases) >= 2:
            out.append(_site(path, src, start, "if_chain", scr, cases, catch, lang))
            i = j
        else:
            i += 1
    return out


def _py_if_chains(path: str, src: str) -> list[BranchSite]:
    out = []
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return out

    def eq_case(test):
        if not isinstance(test, ast.Compare) or len(test.ops) != 1:
            return None
        if not isinstance(test.ops[0], (ast.Eq, ast.Is)):
            return None
        left, right = test.left, test.comparators[0]
        def dump(n):
            try:
                return ast.unparse(n)
            except Exception:  # noqa: BLE001
                return ""
        ls, rs = dump(left), dump(right)
        # prefer the constant / attribute side as the case
        if isinstance(right, (ast.Constant, ast.Attribute)):
            return ls, rs
        if isinstance(left, (ast.Constant, ast.Attribute)):
            return rs, ls
        return ls, rs

    def walk_if(node: ast.If, scr_hint=None):
        cases, catch = [], False
        scr = scr_hint
        cur = node
        while isinstance(cur, ast.If):
            parsed = eq_case(cur.test)
            if not parsed:
                return None
            s, c = parsed
            scr = scr or s
            cases.append(c)
            if len(cur.orelse) == 1 and isinstance(cur.orelse[0], ast.If):
                cur = cur.orelse[0]
                continue
            if cur.orelse:
                catch = True
            break
        if len(cases) >= 2:
            return _site(path, src, node.lineno, "if_chain", scr or "", cases, catch, "python")
        return None

    for node in ast.walk(tree):
        if isinstance(node, ast.If):
            site = walk_if(node)
            if site:
                out.append(site)
    return out


# --------------------------------------------------------------------------- matching

def _short(name: str) -> str:
    name = (name or "").strip()
    name = name.split(":")[-1]
    name = name.replace("::", ".").split(".")[-1]
    return name


def resolve_type(types: list[TypeDef], spec: str) -> list[TypeDef]:
    spec = (spec or "").strip()
    if not spec:
        return []
    short = _short(spec)
    hits = [t for t in types if t.name == spec or t.name == short or spec.endswith("." + t.name)
            or spec.endswith(":" + t.name)]
    if hits:
        return hits
    # case of a type?
    hits = [t for t in types if short in t.cases or spec in t.cases]
    return hits


def site_matches(site: BranchSite, td: TypeDef) -> bool:
    if site.lang and td.lang and site.lang != td.lang:
        # javascript / typescript share syntax
        pair = {site.lang, td.lang}
        if pair != {"javascript", "typescript"}:
            return False
    names = {td.name, *td.aliases}
    blob = " ".join([site.scrutinee, site.type_hint or "", *site.raw_cases, *site.cases])
    if site.type_hint and _short(site.type_hint) in names:
        return True
    named = any(re.search(rf"\b{re.escape(n)}\b", blob) for n in names)
    if named:
        return True
    handled = {_norm_case(c) for c in site.cases}
    declared = set(td.cases) | set(td.values.values())
    overlap = handled & declared
    if td.discriminant and td.discriminant in (site.scrutinee or "") and overlap:
        return True
    if len(overlap) >= 2:
        return True
    if len(overlap) == 1 and len(td.cases) <= 2:
        return True
    return False


def analyze_type(td: TypeDef, sites: list[BranchSite]) -> dict:
    rows = []
    for s in sites:
        if not site_matches(s, td):
            continue
        handled = []
        declared = list(td.cases)
        declared_set = set(declared) | set(td.values.values())
        # map values back to case names
        value_to_case = {v: k for k, v in td.values.items()}
        for c in s.cases:
            n = _norm_case(c)
            if n in td.cases:
                handled.append(n)
            elif n in value_to_case:
                handled.append(value_to_case[n])
            elif n in declared_set:
                handled.append(n)
        handled = list(dict.fromkeys(handled))
        missing = [c for c in declared if c not in handled]
        rows.append({
            "file": s.file,
            "line": s.line,
            "symbol": s.symbol,
            "form": s.form,
            "scrutinee": s.scrutinee,
            "explicit_cases": handled,
            "missing_cases": missing,
            "has_catch_all": bool(s.has_catch_all),
        })
    rows.sort(key=lambda r: (r["file"], r["line"], r["symbol"]))
    return {
        "name": td.name,
        "kind": td.kind,
        "file": td.file,
        "line": td.line,
        "lang": td.lang,
        "cases": list(td.cases),
        "discriminant": td.discriminant,
        "sites": rows,
        "site_count": len(rows),
        "catch_all_count": sum(1 for r in rows if r["has_catch_all"]),
    }


def scan(files: dict[str, str]) -> tuple[list[TypeDef], list[BranchSite]]:
    types, sites = [], []
    for path, src in sorted(files.items()):
        types.extend(extract_types(path, src))
        sites.extend(extract_sites(path, src))
    return types, sites


def branches(st, spec: str, *, root: str | None = None, catch_all_only: bool = False) -> dict:
    meta = {}
    try:
        meta = st.meta() or {}
    except Exception:  # noqa: BLE001
        meta = {}
    root = root or meta.get("root") or os.getcwd()
    files = files_from_store(st, root) if st is not None else collect_files(root)
    types, sites = scan(files)
    hits = resolve_type(types, spec)
    if not hits:
        return {"status": "not_found", "spec": spec, "candidates": sorted({t.name for t in types})[:20],
                "types": [], "sites": []}
    reports = [analyze_type(td, sites) for td in hits]
    if catch_all_only:
        for r in reports:
            r["sites"] = [s for s in r["sites"] if s["has_catch_all"]]
            r["site_count"] = len(r["sites"])
            r["catch_all_count"] = len(r["sites"])
    return {
        "status": "ok",
        "spec": spec,
        "types": reports,
        "sites": [s for r in reports for s in r["sites"]],
    }


def format_result(res: dict, fmt: str = "text") -> str:
    if fmt == "json":
        return json.dumps(res, indent=1, default=str)
    if res.get("status") == "not_found":
        cands = res.get("candidates") or []
        extra = (" candidates: " + ", ".join(cands)) if cands else ""
        return f"branches: no enum / union named {res.get('spec')!r}.{extra}"
    lines = []
    for t in res.get("types") or []:
        lines.append(
            f"{t['name']}  {t['kind']}  {t['file']}:{t['line']}  "
            f"cases: {', '.join(t['cases']) or '-'}"
        )
        lines.append(f"sites: {t['site_count']}  catch-all: {t['catch_all_count']}")
        for s in t["sites"]:
            loc = f"{s['file']}:{s['line']}"
            sym = s.get("symbol") or "-"
            expl = ", ".join(s["explicit_cases"]) or "-"
            miss = ", ".join(s["missing_cases"]) or "-"
            ca = "yes" if s["has_catch_all"] else "no"
            lines.append(
                f"  {loc}  {sym}  {s['form']}  explicit: {expl}  missing: {miss}  catch-all: {ca}"
            )
        if not t["sites"]:
            lines.append("  (no branch sites)")
    return "\n".join(lines)


# --------------------------------------------------------------------------- diff gate

def new_cases(base_files: dict[str, str], head_files: dict[str, str]) -> list[tuple[TypeDef, list[str]]]:
    """Types whose head declaration gained cases that the base declaration lacked."""
    base_types, _ = scan(base_files)
    head_types, _ = scan(head_files)
    base_map: dict[tuple[str, str], TypeDef] = {}
    for t in base_types:
        base_map[(t.name, t.lang)] = t
        base_map[(t.name, "")] = t
    out = []
    for t in head_types:
        prev = base_map.get((t.name, t.lang)) or base_map.get((t.name, ""))
        old = set(prev.cases) if prev else set()
        added = [c for c in t.cases if c not in old]
        if added:
            out.append((t, added))
    return out


def diff_findings(root: str, base_changed: dict[str, str], head_changed: dict[str, str],
                  head_all: dict[str, str] | None = None) -> list[dict]:
    """Findings for newly added cases that a branch site does not handle explicitly."""
    # Merge: type decls from changed files (base vs head); sites from the whole head tree.
    added = new_cases(base_changed, head_changed)
    if not added:
        return []
    files = dict(head_all or {})
    files.update(head_changed)
    _types, sites = scan(files)
    findings = []
    for td, cases in added:
        report = analyze_type(td, sites)
        for site in report["sites"]:
            for case in cases:
                if case in site["explicit_cases"]:
                    continue
                how = "falls into a catch-all" if site["has_catch_all"] else "is not handled"
                findings.append({
                    "type": td.name,
                    "case": case,
                    "file": site["file"],
                    "line": site["line"],
                    "symbol": site["symbol"],
                    "has_catch_all": site["has_catch_all"],
                    "form": site["form"],
                    "message": (
                        f"new {td.kind} case {td.name}.{case} {how} at "
                        f"{site['file']}:{site['line']}"
                    ),
                })
    findings.sort(key=lambda f: (f["file"], f["line"], f["type"], f["case"]))
    return findings
