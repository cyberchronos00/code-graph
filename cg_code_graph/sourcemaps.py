"""Rebuild original sources from JavaScript bundles and source maps (#127 a).

Reads `//# sourceMappingURL` (external `.map` or inline `data:` URLs), expands
`sourcesContent` into a project tree the TypeScript / Vue indexer can read, and
falls back to the minified bundle when a map or `sourcesContent` is missing.
URL fetch is opt-in (`fetch=True`) and size-capped. Path traversal is rejected.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

SOURCE_MAP_URL = re.compile(
    r"(?://[#@]|/\*)\s*sourceMappingURL\s*=\s*([^\s*]+)", re.I)
DEFAULT_MAX_BYTES = 20 * 1024 * 1024
VENDOR_MARKERS = ("node_modules/", "/node_modules/", "webpack/bootstrap",
                  "webpack/runtime", "vite/preload-helper", "vite/modulepreload-polyfill")
SAFE_EXT = {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts",
            ".vue", ".json", ".css", ".scss", ".html", ".svg"}


class SourceMapError(ValueError):
    """A bundle, map, or output path could not be used."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read_capped(path: Path, max_bytes: int) -> bytes:
    size = path.stat().st_size
    if size > max_bytes:
        raise SourceMapError(f"{path} is {size} bytes; cap is {max_bytes}")
    return path.read_bytes()


def fetch_url(url: str, max_bytes: int = DEFAULT_MAX_BYTES, timeout: float = 15.0) -> bytes:
    """Download one URL the user named. Size-capped. Not used unless fetch is requested."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise SourceMapError(f"refusing non-http(s) URL {url!r}")
    req = urllib.request.Request(url, headers={"User-Agent": "cg-code-graph-sourcemaps"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - user-requested URL
            length = resp.headers.get("Content-Length")
            if length and int(length) > max_bytes:
                raise SourceMapError(f"{url} Content-Length {length} exceeds cap {max_bytes}")
            chunks, total = [], 0
            while True:
                block = resp.read(64 * 1024)
                if not block:
                    break
                total += len(block)
                if total > max_bytes:
                    raise SourceMapError(f"{url} exceeded cap {max_bytes}")
                chunks.append(block)
            return b"".join(chunks)
    except urllib.error.URLError as ex:
        raise SourceMapError(f"could not fetch {url}: {ex}") from ex


def find_mapping_url(js_text: str) -> str | None:
    matches = list(SOURCE_MAP_URL.finditer(js_text))
    if not matches:
        return None
    return matches[-1].group(1).strip().strip("'\"")


def decode_inline_map(spec: str) -> dict | None:
    """`data:application/json;base64,...` or `data:application/json,...`."""
    if not spec.startswith("data:"):
        return None
    header, _, payload = spec.partition(",")
    if not payload:
        return None
    raw = payload.encode("utf-8")
    if ";base64" in header.lower():
        raw = base64.b64decode(payload)
    else:
        raw = urllib.parse.unquote_to_bytes(payload)
    return json.loads(raw.decode("utf-8"))


def load_map_json(data: bytes | str) -> dict:
    if isinstance(data, bytes):
        text = data.decode("utf-8")
    else:
        text = data
    obj = json.loads(text)
    if not isinstance(obj, dict):
        raise SourceMapError("source map is not a JSON object")
    return obj


_SOURCE_ROOTS = frozenset(("src", "app", "lib", "pages", "components", "node_modules", "source", "www"))


def _strip_webpack_prefix(src: str) -> tuple[str, bool]:
    s = src.replace("\\", "/")
    bundled = False
    for prefix in ("webpack://", "webpack:///", "ng://", "rollup://", "vite://"):
        if s.startswith(prefix):
            s = s[len(prefix):]
            bundled = True
            break
    if s.startswith("webpack:"):
        s = s[len("webpack:"):]
        bundled = True
    # webpack://name/./src/foo.ts  or  webpack:///./src/foo.ts
    if s.startswith("/"):
        s = s.lstrip("/")
    parts = [p for p in s.split("/") if p not in ("", ".")]
    # Drop the webpack namespace (`shop`, or even `app`) so `src/…` stays at the tree root.
    keep_first = frozenset(("src", "lib", "pages", "components", "node_modules", "source", "www"))
    if bundled and parts and len(parts) > 1 and parts[0] not in keep_first:
        parts = parts[1:]
    elif parts and parts[0] not in _SOURCE_ROOTS and len(parts) > 1 and parts[1] in _SOURCE_ROOTS:
        parts = parts[1:]
    return "/".join(parts), bundled


def normalize_source_path(src: str, *, include_vendor: bool = False) -> str | None:
    """Return a relative POSIX path inside the output root, or None to skip.

    Rejects `..` traversal, absolute leftovers, and (by default) vendored chunks.
    """
    if not src or src.startswith("webpack/runtime") or src in (".", "/"):
        return None
    raw = src.replace("\\", "/")
    if raw.startswith("~"):
        raw = raw[1:]
        if raw.startswith("/"):
            raw = raw[1:]
    raw, _bundled = _strip_webpack_prefix(raw)
    # Windows drive
    if re.match(r"^[A-Za-z]:/", raw):
        raw = raw.split(":/", 1)[-1]
    raw = raw.lstrip("/")
    parts: list[str] = []
    for part in raw.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            return None  # traversal: refuse rather than clamp into a neighbour
        if part in ("node_modules",) and not include_vendor:
            return None
        parts.append(part)
    if not parts:
        return None
    rel = "/".join(parts)
    if not include_vendor and any(m in f"/{rel}" or rel.startswith(m.lstrip("/")) for m in VENDOR_MARKERS):
        if "node_modules/" in f"/{rel}/" or rel.startswith("node_modules/"):
            return None
    # keep a usable extension; unknown extensions still write as .js so the indexer can read them
    return rel


def safe_output_path(root: Path, rel: str) -> Path:
    """Resolve `rel` under `root` and refuse anything that escapes."""
    root = root.resolve()
    dest = (root / rel).resolve()
    try:
        dest.relative_to(root)
    except ValueError as ex:
        raise SourceMapError(f"path {rel!r} escapes output root {root}") from ex
    return dest


def _guess_ext(rel: str, content: str) -> str:
    p = Path(rel)
    if p.suffix.lower() in SAFE_EXT or p.suffix:
        return rel
    if content.lstrip().startswith("<"):
        return rel + ".html"
    return rel + ".js"


def _write_project_skeleton(out: Path) -> None:
    pkg = out / "package.json"
    if not pkg.exists():
        pkg.write_text(json.dumps({"name": "cg-rebuilt", "private": True, "type": "module"}, indent=2) + "\n",
                       encoding="utf-8")
    ts = out / "tsconfig.json"
    if not ts.exists():
        ts.write_text(json.dumps({
            "compilerOptions": {
                "allowJs": True, "checkJs": False, "jsx": "react",
                "target": "ES2020", "module": "ESNext", "moduleResolution": "bundler",
                "strict": False, "skipLibCheck": True,
            },
            "include": ["**/*"],
        }, indent=2) + "\n", encoding="utf-8")


def _minified_name(bundle_name: str) -> str:
    name = Path(bundle_name).name
    if name.endswith(".min.js"):
        name = name[: -len(".min.js")] + ".js"
    elif not name.endswith((".js", ".mjs", ".cjs")):
        name = name + ".js"
    return f"minified/{name}"


def _has_sources_content(smap: dict) -> bool:
    contents = smap.get("sourcesContent")
    if not isinstance(contents, list) or not contents:
        return False
    return any(isinstance(c, str) and c for c in contents)


def _load_bundle_bytes(spec: str, *, fetch: bool, max_bytes: int) -> tuple[bytes, str]:
    if spec.startswith(("http://", "https://")):
        if not fetch:
            raise SourceMapError(f"{spec} is a URL; pass --fetch to download (size-capped)")
        return fetch_url(spec, max_bytes=max_bytes), spec
    path = Path(spec)
    if not path.is_file():
        raise SourceMapError(f"bundle not found: {spec}")
    return _read_capped(path, max_bytes), str(path)


def _resolve_map(bundle_spec: str, js_text: str, bundle_dir: Path | None, *,
                 fetch: bool, max_bytes: int, explicit_map: Path | None) -> tuple[dict | None, str | None]:
    if explicit_map is not None:
        return load_map_json(_read_capped(explicit_map, max_bytes)), str(explicit_map)
    spec = find_mapping_url(js_text)
    if not spec:
        # sibling .map
        if bundle_dir is not None:
            guess = Path(str(bundle_spec) + ".map") if not str(bundle_spec).endswith(".map") else Path(bundle_spec)
            sibling = Path(bundle_spec).with_suffix(Path(bundle_spec).suffix + ".map")
            for cand in (sibling, Path(bundle_spec).with_suffix(".map")):
                if cand.is_file():
                    return load_map_json(_read_capped(cand, max_bytes)), str(cand)
        return None, None
    inline = decode_inline_map(spec)
    if inline is not None:
        return inline, "inline"
    if spec.startswith("data:"):
        return None, spec
    if spec.startswith(("http://", "https://")):
        if not fetch:
            return None, spec
        return load_map_json(fetch_url(spec, max_bytes=max_bytes)), spec
    # relative to the bundle
    base = bundle_dir or Path(".")
    cand = (base / spec).resolve()
    if cand.is_file():
        return load_map_json(_read_capped(cand, max_bytes)), str(cand)
    return None, spec


def rebuild(inputs: list[str], out_dir: str | Path, *, include_vendor: bool = False,
            fetch: bool = False, max_bytes: int = DEFAULT_MAX_BYTES,
            maps: dict[str, str] | None = None) -> dict:
    """Expand bundles / maps into `out_dir`. Returns the manifest dict (also written as manifest.json)."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    _write_project_skeleton(out)
    maps = maps or {}
    written: dict[str, str] = {}  # sha256 -> output relative path
    files: list[dict] = []
    skipped: list[dict] = []
    minified_files: list[str] = []

    # standalone .map files with no matching bundle still expand
    pending = list(inputs)
    for spec in pending:
        path_guess = Path(spec) if not spec.startswith(("http://", "https://")) else None
        if path_guess and path_guess.suffix == ".map" and path_guess.is_file():
            smap = load_map_json(_read_capped(path_guess, max_bytes))
            if _has_sources_content(smap):
                _expand_map(smap, spec, spec, out, include_vendor, written, files, skipped)
                continue
            skipped.append({"bundle": spec, "reason": "map has no sourcesContent"})
            continue

        js_bytes, bundle_label = _load_bundle_bytes(spec, fetch=fetch, max_bytes=max_bytes)
        try:
            js_text = js_bytes.decode("utf-8")
        except UnicodeDecodeError:
            js_text = js_bytes.decode("utf-8", errors="replace")
        if not spec.startswith(("http://", "https://")):
            bundle_dir = Path(spec).resolve().parent
        map_path = Path(maps[spec]) if spec in maps else None
        smap, map_label = _resolve_map(spec, js_text, bundle_dir, fetch=fetch, max_bytes=max_bytes,
                                       explicit_map=map_path)
        if smap and _has_sources_content(smap):
            _expand_map(smap, bundle_label, map_label, out, include_vendor, written, files, skipped)
            continue
        # minified fallback
        rel = _minified_name(Path(urllib.parse.urlparse(spec).path or spec).name)
        dest = safe_output_path(out, rel)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(js_bytes)
        digest = sha256_bytes(js_bytes)
        files.append({
            "bundle": bundle_label, "map": map_label, "original": None,
            "output": rel, "sha256": digest, "minified": True,
            "reason": "missing map" if not smap else "map has no sourcesContent",
        })
        minified_files.append(rel)

    manifest = {
        "out": str(out.resolve()),
        "include_vendor": include_vendor,
        "files": files,
        "skipped": skipped,
        "minified": minified_files,
        "counts": {
            "written": len({f["output"] for f in files if not f.get("minified")}),
            "minified": len(minified_files),
            "skipped": len(skipped),
            "deduped": sum(1 for f in files if f.get("deduped")),
        },
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def _expand_map(smap: dict, bundle_label: str, map_label: str | None, out: Path,
                include_vendor: bool, written: dict[str, str], files: list[dict],
                skipped: list[dict]) -> None:
    sources = smap.get("sources") or []
    contents = smap.get("sourcesContent") or []
    root_prefix = (smap.get("sourceRoot") or "").replace("\\", "/")
    for i, src in enumerate(sources):
        original = src if not root_prefix else f"{root_prefix.rstrip('/')}/{str(src).lstrip('/')}"
        content = contents[i] if i < len(contents) else None
        if not isinstance(content, str):
            skipped.append({"bundle": bundle_label, "map": map_label, "original": original,
                            "reason": "no sourcesContent for this source"})
            continue
        rel = normalize_source_path(original, include_vendor=include_vendor)
        if rel is None:
            skipped.append({"bundle": bundle_label, "map": map_label, "original": original,
                            "reason": "vendor, empty, or path traversal"})
            continue
        rel = _guess_ext(rel, content)
        data = content.encode("utf-8")
        digest = sha256_bytes(data)
        if digest in written:
            files.append({
                "bundle": bundle_label, "map": map_label, "original": original,
                "output": written[digest], "sha256": digest, "deduped": True,
            })
            continue
        dest = safe_output_path(out, rel)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        written[digest] = rel
        files.append({
            "bundle": bundle_label, "map": map_label, "original": original,
            "output": rel, "sha256": digest, "minified": False,
        })


def mark_minified_nodes(db_path: str | Path, minified_files: list[str]) -> int:
    """Set attrs.minified = true on every node whose file is a minified fallback."""
    from .core.store import GraphStore, _attrs_json
    if not minified_files:
        return 0
    st = GraphStore(db_path)
    n = 0
    wanted = set(minified_files)
    for row in st.q("SELECT id, file, attrs FROM nodes"):
        f = row["file"] or ""
        if f not in wanted and Path(f).as_posix() not in wanted:
            continue
        try:
            attrs = json.loads(row["attrs"] or "{}")
        except (TypeError, ValueError):
            attrs = {}
        if attrs.get("minified") is True:
            continue
        attrs["minified"] = True
        st.db.execute("UPDATE nodes SET attrs=? WHERE id=?", (_attrs_json(attrs), row["id"]))
        n += 1
    st.db.commit()
    return n


def render_rebuild(manifest: dict) -> str:
    c = manifest.get("counts") or {}
    lines = [
        f"rebuilt sources -> {manifest.get('out')}",
        f"  written {c.get('written', 0)}  minified fallback {c.get('minified', 0)}  "
        f"skipped {c.get('skipped', 0)}  deduped {c.get('deduped', 0)}",
    ]
    if manifest.get("minified"):
        lines.append("  minified-only coverage (attrs.minified after index):")
        for p in manifest["minified"][:20]:
            lines.append(f"    {p}")
    for row in (manifest.get("files") or [])[:30]:
        tag = " minified" if row.get("minified") else (" deduped" if row.get("deduped") else "")
        lines.append(f"  {row.get('original') or row.get('bundle')} -> {row.get('output')}{tag}")
    extra = len(manifest.get("files") or []) - 30
    if extra > 0:
        lines.append(f"  … +{extra} more (see manifest.json)")
    return "\n".join(lines)
