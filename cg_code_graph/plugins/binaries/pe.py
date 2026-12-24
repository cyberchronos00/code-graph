"""PE / DLL import and export tables.

Uses `pefile` when it is installed. Otherwise a stdlib parser reads the COFF header,
optional header data directories, import descriptors and the export directory, so
hermetic tests do not need the optional extra.
"""
from __future__ import annotations

import struct
from typing import Any

MACHINES = {
    0x14C: "i386",
    0x8664: "amd64",
    0x1C0: "arm",
    0xAA64: "arm64",
    0x1C4: "armnt",
    0x200: "ia64",
}

IMAGE_DIRECTORY_ENTRY_EXPORT = 0
IMAGE_DIRECTORY_ENTRY_IMPORT = 1
IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT = 13
IMAGE_ORDINAL_FLAG32 = 0x80000000
IMAGE_ORDINAL_FLAG64 = 0x8000000000000000


def parse_pe(data: bytes) -> dict[str, Any] | None:
    """Return {format, arch, timestamp, imports, exports} or None when `data` is not a PE."""
    if len(data) < 0x40 or data[:2] != b"MZ":
        return None
    parsed = _parse_pefile(data)
    if parsed is not None:
        return parsed
    return _parse_pe_stdlib(data)


def _parse_pefile(data: bytes) -> dict[str, Any] | None:
    try:
        import pefile  # type: ignore
    except ImportError:
        return None
    try:
        pe = pefile.PE(data=data, fast_load=True)
        pe.parse_data_directories(directories=[
            pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"],
            pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_EXPORT"],
            pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT"],
        ])
    except Exception:
        return None
    machine = getattr(pe.FILE_HEADER, "Machine", 0)
    imports: list[tuple[str, str]] = []
    for attr in ("DIRECTORY_ENTRY_IMPORT", "DIRECTORY_ENTRY_DELAY_IMPORT"):
        for entry in getattr(pe, attr, None) or []:
            dll = _dll_name(getattr(entry, "dll", b"") or b"")
            for imp in entry.imports or []:
                if imp.name:
                    name = imp.name.decode("utf-8", "replace") if isinstance(imp.name, bytes) else str(imp.name)
                elif imp.ordinal is not None:
                    name = f"#{imp.ordinal}"
                else:
                    continue
                imports.append((dll, name))
    exports: list[str] = []
    exp = getattr(pe, "DIRECTORY_ENTRY_EXPORT", None)
    if exp is not None:
        for sym in exp.symbols or []:
            if sym.name:
                exports.append(sym.name.decode("utf-8", "replace") if isinstance(sym.name, bytes) else str(sym.name))
            elif getattr(sym, "ordinal", None) is not None:
                exports.append(f"#{sym.ordinal}")
    pe.close()
    return {
        "format": "pe",
        "arch": MACHINES.get(machine, f"machine_{machine:x}"),
        "timestamp": int(getattr(pe.FILE_HEADER, "TimeDateStamp", 0) or 0),
        "imports": imports,
        "exports": exports,
        "parser": "pefile",
    }


def _dll_name(raw) -> str:
    if isinstance(raw, bytes):
        name = raw.split(b"\0", 1)[0].decode("utf-8", "replace")
    else:
        name = str(raw)
    return name.strip() or "unknown"


def _parse_pe_stdlib(data: bytes) -> dict[str, Any] | None:
    try:
        e_lfanew = struct.unpack_from("<I", data, 0x3C)[0]
        if e_lfanew + 24 > len(data) or data[e_lfanew:e_lfanew + 4] != b"PE\0\0":
            return None
        machine, nsections, timestamp, _, _, opt_size, _ = struct.unpack_from("<HHIIIHH", data, e_lfanew + 4)
        opt_off = e_lfanew + 24
        if opt_off + opt_size > len(data) or opt_size < 2:
            return None
        magic = struct.unpack_from("<H", data, opt_off)[0]
        if magic == 0x10B:  # PE32
            dd_off = opt_off + 96
            ptr_size = 4
            ordinal_flag = IMAGE_ORDINAL_FLAG32
        elif magic == 0x20B:  # PE32+
            dd_off = opt_off + 112
            ptr_size = 8
            ordinal_flag = IMAGE_ORDINAL_FLAG64
        else:
            return None
        if dd_off + 8 > opt_off + opt_size:
            return None
        n_rva = struct.unpack_from("<I", data, dd_off - 4)[0]
        sections = _sections(data, opt_off + opt_size, nsections)

        def dir_entry(idx: int) -> tuple[int, int]:
            if idx >= n_rva:
                return 0, 0
            off = dd_off + idx * 8
            if off + 8 > len(data):
                return 0, 0
            return struct.unpack_from("<II", data, off)

        imports: list[tuple[str, str]] = []
        imports.extend(_read_imports(data, sections, dir_entry(IMAGE_DIRECTORY_ENTRY_IMPORT), ptr_size, ordinal_flag, delay=False))
        imports.extend(_read_imports(data, sections, dir_entry(IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT), ptr_size, ordinal_flag, delay=True))
        exports = _read_exports(data, sections, dir_entry(IMAGE_DIRECTORY_ENTRY_EXPORT))
        return {
            "format": "pe",
            "arch": MACHINES.get(machine, f"machine_{machine:x}"),
            "timestamp": int(timestamp),
            "imports": imports,
            "exports": exports,
            "parser": "stdlib",
        }
    except (struct.error, ValueError, IndexError):
        return None


def _sections(data: bytes, off: int, n: int) -> list[tuple[int, int, int, int]]:
    """(virtual_address, virtual_size, raw_ptr, raw_size) per section."""
    out = []
    for i in range(n):
        base = off + i * 40
        if base + 40 > len(data):
            break
        vsize, va, raw_size, raw_ptr = struct.unpack_from("<IIII", data, base + 8)
        out.append((va, vsize or raw_size, raw_ptr, raw_size))
    return out


def _rva_to_off(sections: list[tuple[int, int, int, int]], rva: int) -> int | None:
    if rva <= 0:
        return None
    for va, vsize, raw_ptr, raw_size in sections:
        span = max(vsize, raw_size)
        if va <= rva < va + span:
            delta = rva - va
            if delta >= raw_size:
                return None
            return raw_ptr + delta
    return None


def _read_cstr(data: bytes, off: int, limit: int = 512) -> str:
    if off is None or off < 0 or off >= len(data):
        return ""
    end = data.find(b"\0", off, min(len(data), off + limit))
    if end < 0:
        end = min(len(data), off + limit)
    return data[off:end].decode("utf-8", "replace")


def _read_imports(data, sections, directory, ptr_size, ordinal_flag, delay: bool) -> list[tuple[str, str]]:
    rva, size = directory
    if not rva or not size:
        return []
    off = _rva_to_off(sections, rva)
    if off is None:
        return []
    out: list[tuple[str, str]] = []
    # IMAGE_IMPORT_DESCRIPTOR is 20 bytes; delay-load descriptor is 32 bytes
    step = 32 if delay else 20
    max_desc = max(1, size // step) + 2
    for i in range(max_desc):
        base = off + i * step
        if base + step > len(data):
            break
        if delay:
            # Attributes, DllNameRVA, ModuleHandleRVA, ImportAddressTableRVA, ImportNameTableRVA, ...
            attrs, name_rva, _, iat_rva, int_rva = struct.unpack_from("<IIIII", data, base)
            if attrs == 0 and name_rva == 0 and iat_rva == 0:
                break
            thunk_rva = int_rva or iat_rva
            name_is_rva = True
            if attrs & 1 == 0:  # old-style delay: VAs not RVAs — skip rather than guess
                continue
        else:
            orig, _, _, name_rva, first = struct.unpack_from("<IIIII", data, base)
            if orig == 0 and name_rva == 0 and first == 0:
                break
            thunk_rva = orig or first
            name_is_rva = True
        if not name_is_rva or not name_rva:
            continue
        name_off = _rva_to_off(sections, name_rva)
        dll = _read_cstr(data, name_off) if name_off is not None else ""
        dll = dll or "unknown"
        thunk_off = _rva_to_off(sections, thunk_rva) if thunk_rva else None
        if thunk_off is None:
            continue
        fmt = "<Q" if ptr_size == 8 else "<I"
        for t in range(4096):
            toff = thunk_off + t * ptr_size
            if toff + ptr_size > len(data):
                break
            thunk = struct.unpack_from(fmt, data, toff)[0]
            if thunk == 0:
                break
            if thunk & ordinal_flag:
                out.append((dll, f"#{thunk & 0xFFFF}"))
                continue
            ibn = _rva_to_off(sections, thunk)
            if ibn is None or ibn + 2 >= len(data):
                continue
            sym = _read_cstr(data, ibn + 2)
            if sym:
                out.append((dll, sym))
    return out


def _read_exports(data, sections, directory) -> list[str]:
    rva, size = directory
    if not rva or not size:
        return []
    off = _rva_to_off(sections, rva)
    if off is None or off + 40 > len(data):
        return []
    (_ch, _ts, _maj, _min, _name, base, nfunc, nnames,
     _funcs, names_rva, ords_rva) = struct.unpack_from("<IIHHIIIIIII", data, off)
    names_off = _rva_to_off(sections, names_rva) if nnames else None
    ords_off = _rva_to_off(sections, ords_rva) if nnames else None
    out: list[str] = []
    if names_off is None:
        for i in range(min(nfunc, 4096)):
            out.append(f"#{base + i}")
        return out
    for i in range(min(nnames, 4096)):
        noff = names_off + i * 4
        if noff + 4 > len(data):
            break
        nrva = struct.unpack_from("<I", data, noff)[0]
        so = _rva_to_off(sections, nrva)
        name = _read_cstr(data, so) if so is not None else ""
        if name:
            out.append(name)
        elif ords_off is not None and ords_off + i * 2 + 2 <= len(data):
            ordinal = struct.unpack_from("<H", data, ords_off + i * 2)[0]
            out.append(f"#{base + ordinal}")
    return out


def build_minimal_pe(*, machine: int = 0x14C, timestamp: int = 0x65000000,
                     dll: str = "advapi32.dll", imports: list[str] | None = None,
                     exports: list[str] | None = None, pe32plus: bool = False) -> bytes:
    """A tiny valid PE32 (or PE32+) with one import DLL and optional named exports.

    Used by hermetic tests. Not a runnable image: section layout is the minimum the
    parsers need (headers + one `.rdata` that holds the tables).
    """
    imports = list(imports or ["CryptEncrypt"])
    exports = list(exports or ["SampleExport"])
    ptr = 8 if pe32plus else 4
    magic = 0x20B if pe32plus else 0x10B
    e_lfanew = 0x80
    opt_size = 240 if pe32plus else 224
    nsections = 1
    file_align = 0x200
    sect_align = 0x1000
    headers_size = 0x200

    # Build .rdata payload at RVA 0x1000
    rdata = bytearray()

    def align(n=2):
        while len(rdata) % n:
            rdata.append(0)

    def add(b: bytes) -> int:
        rva = 0x1000 + len(rdata)
        rdata.extend(b)
        return rva

    dll_rva = add(dll.encode("ascii") + b"\0")
    align(2)
    ibn_rvas = []
    for i, name in enumerate(imports):
        ibn_rvas.append(add(struct.pack("<H", i) + name.encode("ascii") + b"\0"))
        align(2)
    align(ptr)
    ilt_rva = 0x1000 + len(rdata)
    thunk_fmt = "<Q" if pe32plus else "<I"
    for r in ibn_rvas:
        rdata.extend(struct.pack(thunk_fmt, r))
    rdata.extend(struct.pack(thunk_fmt, 0))
    align(ptr)
    iat_rva = 0x1000 + len(rdata)
    for r in ibn_rvas:
        rdata.extend(struct.pack(thunk_fmt, r))
    rdata.extend(struct.pack(thunk_fmt, 0))

    export_dir_rva = 0
    if exports:
        align(4)
        exp_name_rvas = []
        for name in exports:
            exp_name_rvas.append(add(name.encode("ascii") + b"\0"))
            align(2)
        dll_export_name_rva = add(b"sample.dll\0")
        align(4)
        func_rva_table = 0x1000 + len(rdata)
        for i, _ in enumerate(exports):
            rdata.extend(struct.pack("<I", 0x1000))  # dummy code RVA
        align(4)
        names_table = 0x1000 + len(rdata)
        for r in exp_name_rvas:
            rdata.extend(struct.pack("<I", r))
        align(2)
        ords_table = 0x1000 + len(rdata)
        for i, _ in enumerate(exports):
            rdata.extend(struct.pack("<H", i))
        align(4)
        export_dir_rva = 0x1000 + len(rdata)
        rdata.extend(struct.pack(
            "<IIHHIIIIIII",
            0, timestamp, 0, 0, dll_export_name_rva, 1, len(exports), len(exports),
            func_rva_table, names_table, ords_table,
        ))

    align(4)
    import_dir_rva = 0x1000 + len(rdata)
    rdata.extend(struct.pack("<IIIII", ilt_rva, 0, 0, dll_rva, iat_rva))
    rdata.extend(struct.pack("<IIIII", 0, 0, 0, 0, 0))

    raw_size = (len(rdata) + file_align - 1) // file_align * file_align
    rdata.extend(b"\0" * (raw_size - len(rdata)))
    image_size = 0x1000 + ((len(rdata) + sect_align - 1) // sect_align * sect_align)

    buf = bytearray(headers_size + raw_size)
    buf[0:2] = b"MZ"
    struct.pack_into("<I", buf, 0x3C, e_lfanew)
    buf[e_lfanew:e_lfanew + 4] = b"PE\0\0"
    struct.pack_into("<HHIIIHH", buf, e_lfanew + 4,
                     machine, nsections, timestamp, 0, 0, opt_size, 0x2102)
    opt = e_lfanew + 24
    struct.pack_into("<H", buf, opt, magic)
    struct.pack_into("<I", buf, opt + 16, 0x1000)  # AddressOfEntryPoint
    if pe32plus:
        struct.pack_into("<Q", buf, opt + 24, 0x140000000)
        struct.pack_into("<I", buf, opt + 32, sect_align)
        struct.pack_into("<I", buf, opt + 36, file_align)
        struct.pack_into("<I", buf, opt + 56, image_size)
        struct.pack_into("<I", buf, opt + 60, headers_size)
        struct.pack_into("<H", buf, opt + 68, 3)  # subsystem console
        struct.pack_into("<I", buf, opt + 108, 16)
        dd = opt + 112
    else:
        struct.pack_into("<I", buf, opt + 28, 0x400000)
        struct.pack_into("<I", buf, opt + 32, sect_align)
        struct.pack_into("<I", buf, opt + 36, file_align)
        struct.pack_into("<I", buf, opt + 56, image_size)
        struct.pack_into("<I", buf, opt + 60, headers_size)
        struct.pack_into("<H", buf, opt + 68, 3)
        struct.pack_into("<I", buf, opt + 92, 16)
        dd = opt + 96
    if export_dir_rva:
        struct.pack_into("<II", buf, dd + 0 * 8, export_dir_rva, 40)
    struct.pack_into("<II", buf, dd + 1 * 8, import_dir_rva, 40)
    sect = opt + opt_size
    buf[sect:sect + 8] = b".rdata\0\0"
    struct.pack_into("<IIII", buf, sect + 8, len(rdata), 0x1000, raw_size, headers_size)
    struct.pack_into("<I", buf, sect + 36, 0x40000040)  # initialized data, readable
    buf[headers_size:headers_size + raw_size] = rdata
    return bytes(buf)
