"""Vue components by the names people use for them: the file basename (PascalCase or kebab-case), and a
`defineOptions({ name })` / `export default { name }` name read from the file."""
from __future__ import annotations

import os
import re
from pathlib import Path

_NAME = re.compile(r"""(?:defineOptions\s*\(\s*\{[^{}]*?|export\s+default\s+(?:defineComponent\s*\(\s*)?\{[^{}]*?)\bname\s*:\s*['"]([A-Za-z][\w-]*)['"]""",
                   re.S)
_SRC_ROOTS: dict[str, list[str]] = {}


def _norm(s: str) -> str:
    return re.sub(r"[-_\s]", "", s).lower()


def pascal(stem: str) -> str:
    return "".join(p[:1].upper() + p[1:] for p in re.split(r"[-_]", stem) if p)


def kebab(stem: str) -> str:
    return re.sub(r"([a-z0-9])([A-Z])", r"\1-\2", stem).replace("_", "-").lower()


def _roots(st) -> list[str]:
    meta = st.meta() or {}
    key = str(id(st)) + str(meta.get("root")) + str(meta.get("sources"))
    if key in _SRC_ROOTS:
        return _SRC_ROOTS[key]
    roots = []
    if meta.get("root"):
        roots.append(meta["root"])
    for src in (meta.get("sources") or {}).values():
        try:
            from .core.store import GraphStore
            s = GraphStore(src)
            try:
                r = (s.meta() or {}).get("root")
            finally:
                s.db.close()
            if r:
                roots.append(r)
        except Exception:  # noqa: BLE001
            pass
    _SRC_ROOTS[key] = roots
    return roots


def component_names(st, nid: str, file: str | None) -> set[str]:
    """The names a component node answers to (file stem forms plus declared names)."""
    stem = os.path.basename(file or nid.split(":", 1)[-1])
    stem = re.sub(r"\.(vue|svelte)$", "", stem)
    names = {stem, pascal(stem), kebab(stem)}
    if stem.lower() == "index" and file:
        parent = os.path.basename(os.path.dirname(file))
        names |= {parent, pascal(parent), kebab(parent)}
    if file:
        rel = file
        repos = list((st.meta() or {}).get("repos") or [])
        if repos and "/" in file and file.split("/", 1)[0] in repos:
            rel = file.split("/", 1)[1]
        for root in _roots(st):
            p = Path(root) / rel
            try:
                if p.is_file() and p.stat().st_size < 400_000:
                    names |= set(_NAME.findall(p.read_text(encoding="utf-8", errors="replace")))
                    break
            except OSError:
                continue
    return {n for n in names if n}


def components_named(st, spec: str) -> list[str]:
    """Component nodes whose file basename or declared name equals spec (case-insensitive, `-` / `_` ignored)."""
    if not spec or "/" in spec or ":" in spec or "::" in spec or not re.fullmatch(r"[A-Za-z][\w-]*", spec):
        return []
    want = _norm(spec)
    out = []
    for r in st.q("SELECT id, file FROM nodes WHERE kind IN ('component','page','layout') AND (file LIKE '%.vue' OR file LIKE '%.svelte')"):
        if want in {_norm(n) for n in component_names(st, r["id"], r["file"])}:
            out.append(r["id"])
    return out
