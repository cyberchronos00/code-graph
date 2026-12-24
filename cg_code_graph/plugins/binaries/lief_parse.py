"""ELF and Mach-O import / export tables via optional `lief`.

Without lief, or when lief cannot parse the file, the caller skips the binary and
records a note. PE stays on the stdlib / pefile path.
"""
from __future__ import annotations

from typing import Any


def have_lief() -> bool:
    try:
        import lief  # noqa: F401
        return True
    except ImportError:
        return False


def parse_lief(data: bytes, path: str = "") -> dict[str, Any] | None:
    """Parse ELF or Mach-O bytes. Returns None when lief is missing or the file is not recognised."""
    try:
        import lief
    except ImportError:
        return None
    try:
        binary = lief.parse(list(data) if not hasattr(lief, "parse") else data)
    except Exception:
        try:
            binary = lief.parse(path) if path else None
        except Exception:
            return None
    if binary is None:
        return None
    fmt = _format_of(binary)
    if fmt is None:
        return None
    arch = _arch_of(binary, fmt)
    imports = _imports_of(binary, fmt)
    exports = _exports_of(binary, fmt)
    return {
        "format": fmt,
        "arch": arch,
        "timestamp": 0,
        "imports": imports,
        "exports": exports,
        "parser": "lief",
    }


def _format_of(binary) -> str | None:
    name = type(binary).__module__ + "." + type(binary).__name__
    low = name.lower()
    if "elf" in low:
        return "elf"
    if "macho" in low or "mach_o" in low:
        return "macho"
    fmt = str(getattr(binary, "format", "") or "").lower()
    if "elf" in fmt:
        return "elf"
    if "mach" in fmt:
        return "macho"
    if "pe" in fmt:
        return "pe"
    return None


def _arch_of(binary, fmt: str) -> str:
    try:
        if fmt == "elf":
            machine = getattr(getattr(binary, "header", None), "machine_type", None)
            return str(machine).split(".")[-1].lower() if machine is not None else "unknown"
        header = getattr(binary, "header", None)
        cpu = getattr(header, "cpu_type", None)
        return str(cpu).split(".")[-1].lower() if cpu is not None else "unknown"
    except Exception:
        return "unknown"


def _imports_of(binary, fmt: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    try:
        if fmt == "elf":
            libs = []
            try:
                libs = [str(x) for x in (binary.libraries or [])]
            except Exception:
                libs = []
            default_lib = libs[0] if libs else "libc.so"
            imported = []
            try:
                imported = list(binary.imported_symbols or [])
            except Exception:
                imported = []
            for sym in imported:
                name = getattr(sym, "name", None) or str(sym)
                if not name:
                    continue
                lib = default_lib
                shndx = getattr(sym, "shndx", None)
                # version / library hint when lief exposes it
                ver = getattr(sym, "symbol_version", None)
                if ver is not None:
                    aux = getattr(ver, "symbol_version_auxiliary", None)
                    if aux is not None and getattr(aux, "name", None):
                        lib = str(aux.name)
                out.append((lib, str(name)))
            if not out:
                for lib in libs:
                    out.append((lib, "*"))
            return out
        # Mach-O
        libs = []
        try:
            libs = [str(getattr(lib, "name", lib)) for lib in (binary.libraries or [])]
        except Exception:
            libs = []
        default_lib = libs[0] if libs else "libSystem.dylib"
        imported = []
        try:
            imported = list(binary.imported_symbols or [])
        except Exception:
            imported = []
        for sym in imported:
            name = getattr(sym, "name", None) or str(sym)
            if name:
                out.append((default_lib, str(name).lstrip("_")))
        if not out:
            for lib in libs:
                out.append((lib, "*"))
    except Exception:
        return out
    return out


def _exports_of(binary, fmt: str) -> list[str]:
    out: list[str] = []
    try:
        exported = list(getattr(binary, "exported_symbols", None) or [])
        for sym in exported:
            name = getattr(sym, "name", None) or str(sym)
            if name:
                out.append(str(name).lstrip("_") if fmt == "macho" else str(name))
    except Exception:
        return out
    return out
