"""Index PE / ELF / Mach-O binaries: identity, imports and exports.

Each binary is `binary:<repo-relative path>` with attrs name, sha256, arch, timestamp
and format. An imported symbol is `library:<dll>#<symbol>` linked with IMPORTS. An
exported symbol is `export:<path>#<symbol>` linked with EXPORTS.

PE files parse with optional `pefile`, else a stdlib reader. ELF and Mach-O parse
with optional `lief`. A file cg cannot parse is skipped and named in the plugin stats.
"""
from __future__ import annotations

import hashlib
import os
import time
from pathlib import Path

from ...core.fsutil import keep_file
from ...core.model import EXACT
from ...core.paths import rel_dir, rules as path_rules
from ...core.plugin import GraphBuilder, LanguagePlugin, Project
from ... import presets
from .lief_parse import have_lief, parse_lief
from .pe import parse_pe

EXTS = (".exe", ".dll", ".sys", ".ocx", ".scr", ".cpl", ".drv", ".efi",
        ".so", ".dylib", ".bundle")
MAX_FILE_BYTES = 64 * 1024 * 1024
SKIP_DIRS = presets.skip_dirs("common") | presets.skip_dirs("common", "scan_skip_dirs")


def library_id(dll: str, symbol: str | None = None) -> str:
    lib = normalize_lib(dll)
    if not symbol or symbol == "*":
        return f"library:{lib}"
    return f"library:{lib}#{symbol}"


def normalize_lib(name: str) -> str:
    n = (name or "").strip().replace("\\", "/").split("/")[-1]
    if not n:
        return "unknown"
    low = n.lower()
    if low.endswith((".dll", ".drv", ".sys", ".ocx", ".exe", ".so", ".dylib")) or ".so." in low:
        return low if low.endswith((".dll", ".drv", ".sys", ".ocx")) else n
    # Windows APIs often omit the extension in source
    if n.replace("_", "").isalnum() and "." not in n:
        return low + ".dll"
    return n


def binary_files(root: Path, project: Project | None = None) -> list[str]:
    root = Path(root)
    rules = path_rules(project, "common") if project is not None else None
    out = []
    for dp, dn, fn in os.walk(root):
        rd = rel_dir(str(root), dp)
        if rules is not None:
            dn[:] = rules.prune(rd, dn, dot=True)
        else:
            dn[:] = [d for d in dn if d not in SKIP_DIRS and not d.startswith(".")]
        for name in fn:
            rel = f"{rd}/{name}" if rd else name
            full = os.path.join(dp, name)
            if not keep_file(full):
                continue
            if rules is not None and rules.excluded(rel):
                continue
            low = name.lower()
            if any(low.endswith(ext) or (ext == ".so" and ".so." in low) for ext in EXTS):
                out.append(rel)
                continue
            # extensionless PE / ELF / Mach-O by magic
            try:
                with open(full, "rb") as f:
                    magic = f.read(4)
            except OSError:
                continue
            if magic[:2] == b"MZ" or magic == b"\x7fELF" or magic in (
                    b"\xfe\xed\xfa\xce", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xcf\xfa\xed\xfe",
                    b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca"):
                out.append(rel)
    return sorted(out)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sniff_format(data: bytes) -> str | None:
    if len(data) >= 2 and data[:2] == b"MZ":
        return "pe"
    if len(data) >= 4 and data[:4] == b"\x7fELF":
        return "elf"
    if len(data) >= 4 and data[:4] in (
            b"\xfe\xed\xfa\xce", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xcf\xfa\xed\xfe",
            b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca"):
        return "macho"
    return None


def parse_binary(data: bytes, path: str = "") -> tuple[dict | None, str | None]:
    """(parsed, skip_reason). skip_reason is set when the file is a binary cg cannot read."""
    kind = sniff_format(data)
    if kind is None:
        return None, "not a PE / ELF / Mach-O image"
    if kind == "pe":
        parsed = parse_pe(data)
        if parsed is None:
            return None, "PE headers could not be read"
        return parsed, None
    parsed = parse_lief(data, path)
    if parsed is None:
        if not have_lief():
            return None, f"{kind} needs the optional extra `lief` (pip install cg-code-graph[binary-lief] or pip install lief)"
        return None, f"{kind} could not be parsed"
    return parsed, None


class BinaryPlugin(LanguagePlugin):
    name = "binaries"

    def detect(self, project: Project) -> bool:
        self._files = binary_files(Path(project.root), project)
        return bool(self._files)

    def index(self, project: Project, builder: GraphBuilder, frameworks) -> dict:
        t0 = time.time()
        root = Path(project.root)
        files = getattr(self, "_files", None) or binary_files(root, project)
        seen, skipped, notes = [], [], []
        n_imp = n_exp = 0
        for rel in files:
            path = root / rel
            try:
                size = path.stat().st_size
            except OSError as ex:
                skipped.append(rel)
                notes.append(f"{rel}: {ex}")
                continue
            if size > MAX_FILE_BYTES:
                skipped.append(rel)
                notes.append(f"{rel}: larger than {MAX_FILE_BYTES} bytes")
                continue
            try:
                data = path.read_bytes()
            except OSError as ex:
                skipped.append(rel)
                notes.append(f"{rel}: {ex}")
                continue
            parsed, why = parse_binary(data, str(path))
            if parsed is None:
                skipped.append(rel)
                notes.append(f"{rel}: {why}")
                continue
            seen.append(rel)
            digest = _sha256(data)
            bid = builder.add_node(
                "binary", rel, name=Path(rel).name, file=rel, lang="binary",
                attrs={
                    "name": Path(rel).name,
                    "sha256": digest,
                    "arch": parsed.get("arch"),
                    "timestamp": parsed.get("timestamp") or 0,
                    "format": parsed.get("format"),
                    "parser": parsed.get("parser"),
                    "size": size,
                },
            )
            for dll, sym in parsed.get("imports") or []:
                lid = library_id(dll, None if sym == "*" else sym)
                builder.add_node("library", lid.split(":", 1)[1], name=sym if sym != "*" else normalize_lib(dll),
                                 lang="binary", attrs={"library": normalize_lib(dll), "symbol": None if sym == "*" else sym,
                                                       "external": True})
                builder.add_edge(bid, lid, "IMPORTS", file=rel, line=1, confidence=EXACT,
                                 library=normalize_lib(dll), symbol=None if sym == "*" else sym)
                n_imp += 1
            for sym in parsed.get("exports") or []:
                eid = builder.add_node("export", f"{rel}#{sym}", name=sym, file=rel, lang="binary",
                                       attrs={"binary": rel, "symbol": sym})
                builder.add_edge(bid, eid, "EXPORTS", file=rel, line=1, confidence=EXACT, symbol=sym)
                n_exp += 1
        self.file_report = {"seen": seen, "parse_failed": skipped}
        return {
            "files": len(seen),
            "skipped": skipped,
            "notes": notes,
            "imports": n_imp,
            "exports": n_exp,
            "mode": "pefile" if _have_pefile() else "stdlib-pe",
            "lief": have_lief(),
            "seconds": round(time.time() - t0, 3),
        }


def _have_pefile() -> bool:
    try:
        import pefile  # noqa: F401
        return True
    except ImportError:
        return False
