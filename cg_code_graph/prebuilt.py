"""Pack and restore a prebuilt graph DB (`cg pack`, `cg fetch`).

A bundle is a gzip tar with `manifest.json`, `graph.db`, and optional `.cg-head`
stamps. Restore checks the SHA-256, schema, and a non-zero node count, then
replaces `--db` with an atomic rename. `--refresh` reuses `hooks.refresh`.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import tarfile
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .core.store import GRAPH_SCHEMA_VERSION, GraphStore

BUNDLE_FORMAT = 1
DEFAULT_DB = "out/graph.db"
DEFAULT_BUNDLE = "code-graph.tar.gz"
DEFAULT_ARTIFACT = "code-graph"
MANIFEST_NAME = "manifest.json"
DB_MEMBER = "graph.db"
HEAD_MEMBER = "graph.db.cg-head"
DIR_HEAD_MEMBER = ".cg-head"
USER_AGENT = "cg-code-graph-fetch"

REQUIRED_COLUMNS = {
    "meta": {"key", "value"},
    "nodes": {"id", "kind", "name", "fqn", "file", "line", "end_line", "module", "doc", "lang",
              "entry_kind", "attrs"},
    "edges": {"id", "src", "dst", "kind", "file", "line", "confidence", "conf_rank", "attrs", "gate"},
    "edge_kinds": {"kind", "propagates", "description"},
}

ALLOWED_MEMBERS = {MANIFEST_NAME, DB_MEMBER, HEAD_MEMBER, DIR_HEAD_MEMBER}


class PrebuiltError(Exception):
    """A pack or restore that must leave the destination graph unchanged."""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _checkpoint(path: Path) -> None:
    if not path.is_file():
        return
    conn = sqlite3.connect(path)
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()


def _rm_sidecars(db: Path) -> None:
    for suffix in ("-wal", "-shm", "-journal"):
        candidate = Path(str(db) + suffix)
        if candidate.exists():
            try:
                candidate.unlink()
            except OSError:
                pass


def inspect_db(path: Path) -> dict:
    """Schema version, node count, and meta of a graph DB. Raises PrebuiltError when unusable."""
    if not path.is_file() or path.stat().st_size == 0:
        raise PrebuiltError(f"no graph at {path}")
    try:
        conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
    except sqlite3.Error as ex:
        raise PrebuiltError(f"cannot open {path}: {ex}") from ex
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        missing = [name for name in REQUIRED_COLUMNS if name not in tables]
        if missing:
            raise PrebuiltError(f"incompatible schema: missing table {missing[0]}")
        for table, needed in REQUIRED_COLUMNS.items():
            cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
            absent = sorted(needed - cols)
            if absent:
                raise PrebuiltError(f"incompatible schema: {table} missing column {absent[0]}")
        nodes = int(conn.execute("SELECT count(*) FROM nodes").fetchone()[0])
        meta = {}
        try:
            meta = {r["key"]: json.loads(r["value"]) for r in conn.execute("SELECT key, value FROM meta")}
        except (ValueError, sqlite3.Error, TypeError):
            meta = {}
        stored = meta.get("schema_version")
        if stored is not None:
            try:
                stored_n = int(stored)
            except (TypeError, ValueError):
                raise PrebuiltError(f"incompatible schema: schema_version {stored!r}") from None
            if stored_n != GRAPH_SCHEMA_VERSION:
                raise PrebuiltError(
                    f"incompatible schema: graph schema_version {stored_n} != {GRAPH_SCHEMA_VERSION}")
        return {"nodes": nodes, "meta": meta, "schema_version": GRAPH_SCHEMA_VERSION}
    except sqlite3.Error as ex:
        raise PrebuiltError(f"cannot read {path}: {ex}") from ex
    finally:
        conn.close()


def _read_head(db: Path) -> str | None:
    from .mcp_graphs import read_cg_head
    sha, _failed = read_cg_head(db)
    if sha:
        return sha
    try:
        info = inspect_db(db)
    except PrebuiltError:
        return None
    commit = (info.get("meta") or {}).get("commit")
    return str(commit) if commit else None


def pack(db: str | Path, out: str | Path | None = None) -> dict:
    """Write a tar.gz bundle of `db` and a `.sha256` sidecar. Returns the manifest plus paths."""
    from . import __version__

    src = Path(db)
    dest = Path(out) if out else Path(DEFAULT_BUNDLE)
    if dest.is_dir():
        dest = dest / DEFAULT_BUNDLE
    info = inspect_db(src)
    if info["nodes"] <= 0:
        raise PrebuiltError("pack refused: 0 nodes")
    dest.parent.mkdir(parents=True, exist_ok=True)
    _checkpoint(src)
    commit = _read_head(src) or (info["meta"] or {}).get("commit")
    with tempfile.TemporaryDirectory(prefix="cg-pack-") as tmp:
        work = Path(tmp)
        snap = work / DB_MEMBER
        src_conn = sqlite3.connect(src)
        dst_conn = sqlite3.connect(snap)
        try:
            src_conn.backup(dst_conn)
        finally:
            src_conn.close()
            dst_conn.close()
        _checkpoint(snap)
        _rm_sidecars(snap)
        packed = GraphStore(snap)
        try:
            packed.set_meta(schema_version=GRAPH_SCHEMA_VERSION)
        finally:
            packed.db.close()
        _checkpoint(snap)
        _rm_sidecars(snap)
        db_hash = sha256_file(snap)
        manifest = {
            "format": BUNDLE_FORMAT,
            "schema_version": GRAPH_SCHEMA_VERSION,
            "cg_version": __version__,
            "commit": commit,
            "nodes": info["nodes"],
            "db": DB_MEMBER,
            "sha256": db_hash,
        }
        (work / MANIFEST_NAME).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        if commit:
            (work / HEAD_MEMBER).write_text(str(commit).strip() + "\n", encoding="utf-8")
            (work / DIR_HEAD_MEMBER).write_text(f"{DB_MEMBER} {str(commit).strip()}\n", encoding="utf-8")
        tmp_bundle = dest.parent / (dest.name + ".tmp")
        with tarfile.open(tmp_bundle, "w:gz") as tar:
            for name in (MANIFEST_NAME, DB_MEMBER, HEAD_MEMBER, DIR_HEAD_MEMBER):
                member = work / name
                if member.is_file():
                    tar.add(member, arcname=name)
        os.replace(tmp_bundle, dest)
    bundle_hash = sha256_file(dest)
    sidecar = Path(str(dest) + ".sha256")
    sidecar.write_text(f"{bundle_hash}  {dest.name}\n", encoding="utf-8")
    manifest["bundle"] = str(dest)
    manifest["bundle_sha256"] = bundle_hash
    manifest["sidecar"] = str(sidecar)
    return manifest


def _safe_extract(bundle: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(bundle, "r:gz") as tar:
        for member in tar.getmembers():
            name = Path(member.name).name
            if member.name != name or name not in ALLOWED_MEMBERS:
                raise PrebuiltError(f"bundle member not allowed: {member.name}")
            if not member.isfile():
                raise PrebuiltError(f"bundle member is not a file: {member.name}")
            extracted = tar.extractfile(member)
            if extracted is None:
                raise PrebuiltError(f"cannot read bundle member {member.name}")
            (dest / name).write_bytes(extracted.read())


def _verify_sidecar(bundle: Path) -> None:
    sidecar = Path(str(bundle) + ".sha256")
    if not sidecar.is_file():
        return
    line = sidecar.read_text(encoding="utf-8").strip().split()
    if not line:
        raise PrebuiltError(f"empty checksum file {sidecar}")
    expected = line[0].lower()
    actual = sha256_file(bundle)
    if actual != expected:
        raise PrebuiltError(f"checksum mismatch for {bundle.name}")


def _load_unpacked(root: Path) -> tuple[Path, dict]:
    manifest_path = root / MANIFEST_NAME
    db_path = root / DB_MEMBER
    if not db_path.is_file():
        # a directory that holds the live graph under another name
        dbs = sorted(p for p in root.glob("*.db") if p.is_file())
        if len(dbs) == 1:
            db_path = dbs[0]
        elif (root / "graph.db").is_file():
            db_path = root / "graph.db"
        else:
            raise PrebuiltError(f"no graph.db in {root}")
    manifest: dict = {}
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except ValueError as ex:
            raise PrebuiltError(f"invalid {MANIFEST_NAME}: {ex}") from ex
        if not isinstance(manifest, dict):
            raise PrebuiltError(f"invalid {MANIFEST_NAME}")
        fmt = manifest.get("format", BUNDLE_FORMAT)
        if fmt != BUNDLE_FORMAT:
            raise PrebuiltError(f"unsupported bundle format {fmt}")
        schema = manifest.get("schema_version", GRAPH_SCHEMA_VERSION)
        try:
            schema_n = int(schema)
        except (TypeError, ValueError):
            raise PrebuiltError(f"incompatible schema: schema_version {schema!r}") from None
        if schema_n != GRAPH_SCHEMA_VERSION:
            raise PrebuiltError(
                f"incompatible schema: bundle schema_version {schema_n} != {GRAPH_SCHEMA_VERSION}")
        expected = manifest.get("sha256")
        if expected:
            actual = sha256_file(db_path)
            if actual != str(expected).lower():
                raise PrebuiltError("checksum mismatch for graph.db")
    info = inspect_db(db_path)
    if info["nodes"] <= 0:
        raise PrebuiltError("restore refused: 0 nodes")
    declared = manifest.get("nodes")
    if declared is not None and int(declared) != info["nodes"]:
        raise PrebuiltError("manifest node count does not match graph.db")
    return db_path, {"manifest": manifest, "info": info, "root": root}


def _find_bundle_in_dir(directory: Path) -> Path | None:
    named = directory / DEFAULT_BUNDLE
    if named.is_file():
        return named
    tars = sorted(directory.glob("*.tar.gz")) + sorted(directory.glob("*.tgz"))
    if len(tars) == 1:
        return tars[0]
    if (directory / DB_MEMBER).is_file() or (directory / MANIFEST_NAME).is_file():
        return directory
    return None


def _download_http(url: str, dest: Path, auth_env: str | None, timeout: float = 60.0) -> None:
    headers = {"User-Agent": USER_AGENT, "Accept": "*/*"}
    if auth_env:
        token = os.environ.get(auth_env)
        if not token:
            raise PrebuiltError(f"environment variable {auth_env} is unset")
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            dest.write_bytes(resp.read())
    except urllib.error.HTTPError as ex:
        raise PrebuiltError(f"download failed: HTTP {ex.code}") from ex
    except urllib.error.URLError as ex:
        raise PrebuiltError(f"download failed: {ex.reason}") from ex


def _gh_available() -> bool:
    return shutil.which("gh") is not None


def _run_gh(args: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["gh", *args], cwd=cwd, capture_output=True, text=True, timeout=120)


def _fetch_gh_artifact(repo: str, artifact: str, dest_dir: Path) -> Path:
    if not _gh_available():
        raise PrebuiltError("gh is not available")
    dest_dir.mkdir(parents=True, exist_ok=True)
    listed = _run_gh(["run", "list", "--repo", repo, "--status", "success", "--limit", "20",
                      "--json", "databaseId,headBranch,conclusion"])
    if listed.returncode != 0:
        raise PrebuiltError("gh run list failed")
    try:
        runs = json.loads(listed.stdout or "[]")
    except ValueError as ex:
        raise PrebuiltError("gh run list returned invalid JSON") from ex
    last_err = "no successful run with that artifact"
    for run in runs:
        run_id = run.get("databaseId")
        if not run_id:
            continue
        downloaded = _run_gh(["run", "download", str(run_id), "--repo", repo, "-n", artifact,
                              "-D", str(dest_dir)])
        if downloaded.returncode == 0:
            found = _find_bundle_in_dir(dest_dir)
            if found is None:
                # artifact may unpack into a nested folder
                nested = list(dest_dir.rglob(DEFAULT_BUNDLE)) + list(dest_dir.rglob("*.tar.gz"))
                if nested:
                    found = nested[0]
            if found is not None:
                return found
            last_err = f"artifact {artifact} had no graph bundle"
        else:
            last_err = (downloaded.stderr or downloaded.stdout or last_err).strip() or last_err
    raise PrebuiltError(last_err)


def _fetch_gh_release(repo: str, tag: str, dest_dir: Path, asset: str | None) -> Path:
    if not _gh_available():
        raise PrebuiltError("gh is not available")
    dest_dir.mkdir(parents=True, exist_ok=True)
    pattern = asset or DEFAULT_BUNDLE
    args = ["release", "download", tag, "--repo", repo, "--dir", str(dest_dir), "--pattern", pattern]
    if not asset:
        args.extend(["--pattern", pattern + ".sha256"])
    downloaded = _run_gh(args)
    if downloaded.returncode != 0:
        err = (downloaded.stderr or downloaded.stdout or "release download failed").strip()
        raise PrebuiltError(err)
    found = _find_bundle_in_dir(dest_dir)
    if found is None:
        nested = list(dest_dir.rglob(pattern))
        found = nested[0] if nested else None
    if found is None:
        raise PrebuiltError(f"release {tag} had no {pattern}")
    return found


def resolve_source(source: str | None, *, gh_repo: str | None = None, artifact: str | None = None,
                   release_tag: str | None = None, release_asset: str | None = None,
                   auth_env: str | None = None, work: Path) -> Path:
    """Return a local bundle file or unpacked directory for `source` / GitHub flags."""
    if source:
        parsed = urllib.parse.urlparse(source)
        if parsed.scheme in ("http", "https"):
            dest = work / DEFAULT_BUNDLE
            _download_http(source, dest, auth_env)
            sidecar_url = source + ".sha256" if not source.endswith(".sha256") else None
            if sidecar_url:
                try:
                    _download_http(sidecar_url, Path(str(dest) + ".sha256"), auth_env)
                except PrebuiltError:
                    pass
            return dest
        if parsed.scheme == "file":
            path = Path(urllib.request.url2pathname(parsed.path))
        elif parsed.scheme == "":
            path = Path(source)
        else:
            raise PrebuiltError(f"unsupported source scheme {parsed.scheme}")
        if path.is_dir():
            found = _find_bundle_in_dir(path)
            if found is None:
                raise PrebuiltError(f"no graph bundle in {path}")
            return found
        if path.is_file():
            return path
        raise PrebuiltError(f"no bundle at {path}")
    if gh_repo and release_tag:
        return _fetch_gh_release(gh_repo, release_tag, work / "gh", release_asset)
    if gh_repo:
        return _fetch_gh_artifact(gh_repo, artifact or DEFAULT_ARTIFACT, work / "gh")
    raise PrebuiltError("give a local path, file:// or http(s) URL, or --gh-repo")


def _atomic_install(src_db: Path, dest_db: Path, head: str | None) -> None:
    from .mcp_graphs import write_cg_head

    dest_db.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(str(dest_db) + ".fetch.tmp")
    if tmp.exists():
        tmp.unlink()
    shutil.copy2(src_db, tmp)
    _checkpoint(tmp)
    _rm_sidecars(tmp)
    os.replace(tmp, dest_db)
    _rm_sidecars(dest_db)
    if head:
        write_cg_head(dest_db, head)


def restore_bundle(bundle: Path, dest_db: Path) -> dict:
    """Validate `bundle` and atomically replace `dest_db`. Existing dest stays on failure."""
    with tempfile.TemporaryDirectory(prefix="cg-fetch-") as tmp:
        work = Path(tmp)
        if bundle.is_dir():
            db_path, loaded = _load_unpacked(bundle)
        elif tarfile.is_tarfile(bundle):
            _verify_sidecar(bundle)
            unpacked = work / "unpacked"
            _safe_extract(bundle, unpacked)
            db_path, loaded = _load_unpacked(unpacked)
        elif bundle.suffix == ".db" or bundle.name.endswith(".db"):
            info = inspect_db(bundle)
            if info["nodes"] <= 0:
                raise PrebuiltError("restore refused: 0 nodes")
            db_path, loaded = bundle, {"manifest": {}, "info": info, "root": bundle.parent}
        else:
            # downloaded HTTP body may lack a suffix; try tar, then sqlite
            try:
                _verify_sidecar(bundle)
                unpacked = work / "unpacked"
                _safe_extract(bundle, unpacked)
                db_path, loaded = _load_unpacked(unpacked)
            except (tarfile.TarError, PrebuiltError) as ex:
                if isinstance(ex, PrebuiltError) and "checksum" in str(ex):
                    raise
                info = inspect_db(bundle)
                if info["nodes"] <= 0:
                    raise PrebuiltError("restore refused: 0 nodes")
                db_path, loaded = bundle, {"manifest": {}, "info": info, "root": bundle.parent}
        manifest = loaded["manifest"]
        info = loaded["info"]
        head = None
        root = loaded["root"]
        for candidate in (root / HEAD_MEMBER, Path(str(db_path) + ".cg-head"), root / DIR_HEAD_MEMBER):
            if candidate.is_file():
                text = candidate.read_text(encoding="utf-8").strip().split()
                if text:
                    head = text[-1]
                    break
        if not head:
            head = manifest.get("commit") or (info.get("meta") or {}).get("commit")
        _atomic_install(db_path, dest_db, str(head) if head else None)
        return {
            "db": str(dest_db),
            "nodes": info["nodes"],
            "commit": head,
            "schema_version": GRAPH_SCHEMA_VERSION,
            "cg_version": manifest.get("cg_version"),
            "sha256": manifest.get("sha256") or sha256_file(dest_db),
        }


def _index_fallback(root: str, db: str, name: str | None) -> dict:
    from .config import ConfigError, load as load_config
    from .indexer import index_project

    try:
        cfg = load_config(root)
        if cfg.get("apps"):
            from .apps import index_apps
            return index_apps(root, db, cfg)
        return index_project(root, db, name)
    except ConfigError as ex:
        raise PrebuiltError(str(ex)) from ex


def fetch(*, db: str | Path = DEFAULT_DB, source: str | None = None, gh_repo: str | None = None,
          artifact: str | None = None, release_tag: str | None = None, release_asset: str | None = None,
          auth_env: str | None = None, refresh: bool = False, fallback_index: bool = False,
          root: str = ".", name: str | None = None) -> dict:
    """Restore a prebuilt graph into `db`. Optionally refresh, or index when nothing is available."""
    dest = Path(db)
    result: dict = {"db": str(dest), "restored": False, "refreshed": False, "indexed": False}
    restore_error = None
    with tempfile.TemporaryDirectory(prefix="cg-fetch-src-") as tmp:
        work = Path(tmp)
        try:
            bundle = resolve_source(source, gh_repo=gh_repo, artifact=artifact, release_tag=release_tag,
                                    release_asset=release_asset, auth_env=auth_env, work=work)
            restored = restore_bundle(bundle, dest)
            result.update(restored)
            result["restored"] = True
        except PrebuiltError as ex:
            restore_error = ex
            missing = _is_missing(ex)
            if not (fallback_index and missing):
                raise
    if restore_error is not None:
        stats = _index_fallback(root, str(dest), name)
        nodes = int(stats.get("nodes") or 0)
        if nodes <= 0 and dest.is_file():
            nodes = inspect_db(dest)["nodes"]
        result.update({"indexed": True, "nodes": nodes, "fallback": str(restore_error)})
        return result
    if refresh:
        from .hooks import refresh as refresh_graph
        rc = refresh_graph(root, str(dest), name=name, quiet=True)
        if rc != 0:
            raise PrebuiltError(f"refresh failed with exit {rc}")
        result["refreshed"] = True
        if dest.is_file():
            result["nodes"] = inspect_db(dest)["nodes"]
            result["commit"] = _read_head(dest)
    return result


def _is_missing(ex: PrebuiltError) -> bool:
    text = str(ex).lower()
    needles = ("no bundle", "no graph bundle", "gh is not available", "no successful run",
               "had no graph", "had no ", "download failed", "give a local path",
               "release download failed", "not found", "http 404")
    return any(n in text for n in needles)


def pack_cmd(db: str, out: str | None, as_json: bool) -> int:
    try:
        manifest = pack(db, out)
    except PrebuiltError as ex:
        print(f"cg pack: {ex}", file=__import__("sys").stderr)
        return 2
    if as_json:
        print(json.dumps(manifest, indent=2))
    else:
        print(f"packed {manifest['nodes']} nodes -> {manifest['bundle']}")
        print(f"sha256 {manifest['bundle_sha256']}")
        if manifest.get("commit"):
            print(f"commit {manifest['commit']}")
    return 0


def fetch_cmd(*, db: str, source: str | None, gh_repo: str | None, artifact: str | None,
              release_tag: str | None, release_asset: str | None, auth_env: str | None,
              refresh: bool, fallback_index: bool, root: str, name: str | None, as_json: bool) -> int:
    try:
        result = fetch(db=db, source=source, gh_repo=gh_repo, artifact=artifact, release_tag=release_tag,
                       release_asset=release_asset, auth_env=auth_env, refresh=refresh,
                       fallback_index=fallback_index, root=root, name=name)
    except PrebuiltError as ex:
        print(f"cg fetch: {ex}", file=__import__("sys").stderr)
        return 2
    if as_json:
        print(json.dumps(result, indent=2, default=str))
    else:
        if result.get("indexed"):
            print(f"no prebuilt graph ({result.get('fallback')}); indexed {result.get('nodes')} nodes -> {result['db']}")
        else:
            bits = [f"restored {result.get('nodes')} nodes -> {result['db']}"]
            if result.get("commit"):
                bits.append(f"commit {result['commit']}")
            if result.get("refreshed"):
                bits.append("refreshed")
            print("; ".join(bits))
    return 0
