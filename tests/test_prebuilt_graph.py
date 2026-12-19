"""Pack and restore a prebuilt graph (`cg pack`, `cg fetch`)."""
import json
import os
import sqlite3
import subprocess
import sys
import tarfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from cg_code_graph.core.store import GRAPH_SCHEMA_VERSION, GraphStore
from cg_code_graph.indexer import index_project
from cg_code_graph.prebuilt import inspect_db, pack, sha256_file

ROOT = Path(__file__).resolve().parents[1]


def cg(*args, env=None, cwd=None):
    merged = {**os.environ, "CG_NO_CACHE": "1", **(env or {})}
    return subprocess.run([sys.executable, "-m", "cg_code_graph.cli", *map(str, args)],
                          cwd=cwd or ROOT, capture_output=True, text=True, env=merged)


def _git(repo, *args):
    cmd = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t",
           "-c", "commit.gpgsign=false", *args]
    return subprocess.run(cmd, capture_output=True, text=True, timeout=20)


def _init(repo: Path):
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True, text=True)
    (repo / "a.py").write_text("def hello():\n    return 1\n", encoding="utf-8")
    (repo / "b.py").write_text("def world():\n    return 2\n", encoding="utf-8")
    _git(repo, "add", "a.py", "b.py")
    made = _git(repo, "commit", "-m", "init")
    assert made.returncode == 0, made.stderr


def _nodes(db: Path) -> int:
    store = GraphStore(db)
    try:
        return store.db.execute("select count(*) c from nodes").fetchone()["c"]
    finally:
        store.db.close()


def _names(db: Path) -> set[str]:
    store = GraphStore(db)
    try:
        return {r["name"] for r in store.db.execute("select name from nodes")}
    finally:
        store.db.close()


def _index(repo: Path, db: Path) -> None:
    index_project(repo, db, "sample")
    assert _nodes(db) > 0


class _BundleHandler(BaseHTTPRequestHandler):
    payload = b""
    sidecar = b""
    token = None

    def log_message(self, *_args):
        return

    def do_GET(self):
        if self.token is not None:
            got = self.headers.get("Authorization")
            if got != f"Bearer {self.token}":
                self.send_response(401)
                self.end_headers()
                return
        if self.path.endswith(".sha256"):
            body = self.sidecar
        else:
            body = self.payload
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _serve(bundle: Path, token: str | None = None):
    handler = type("H", (_BundleHandler,), {
        "payload": bundle.read_bytes(),
        "sidecar": Path(str(bundle) + ".sha256").read_bytes(),
        "token": token,
    })
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}/{bundle.name}"
    return httpd, url


def test_pack_and_restore_roundtrip(tmp_path):
    repo = tmp_path / "repo"
    _init(repo)
    db = tmp_path / "graph.db"
    _index(repo, db)
    bundle = tmp_path / "code-graph.tar.gz"
    packed = cg("pack", "--db", db, "-o", bundle, "--json")
    assert packed.returncode == 0, packed.stderr
    manifest = json.loads(packed.stdout)
    assert manifest["nodes"] == _nodes(db) > 0
    assert manifest["schema_version"] == GRAPH_SCHEMA_VERSION
    sidecar = Path(str(bundle) + ".sha256")
    assert sidecar.is_file()
    assert sidecar.read_text(encoding="utf-8").split()[0] == sha256_file(bundle)
    dest = tmp_path / "out" / "graph.db"
    restored = cg("fetch", bundle, "--db", dest, "--json")
    assert restored.returncode == 0, restored.stderr
    body = json.loads(restored.stdout)
    assert body["restored"] is True
    assert body["nodes"] == manifest["nodes"]
    assert dest.is_file()
    assert Path(str(dest) + ".cg-head").is_file()
    info = inspect_db(dest)
    assert info["nodes"] == manifest["nodes"]
    assert info["meta"].get("schema_version") == GRAPH_SCHEMA_VERSION


def test_restore_from_directory_and_file_url(tmp_path):
    repo = tmp_path / "repo"
    _init(repo)
    db = tmp_path / "graph.db"
    _index(repo, db)
    cache = tmp_path / "cache"
    cache.mkdir()
    bundle = cache / "code-graph.tar.gz"
    pack(db, bundle)
    dest = tmp_path / "from-dir.db"
    got = cg("fetch", cache, "--db", dest)
    assert got.returncode == 0, got.stderr
    assert _nodes(dest) == _nodes(db)
    dest2 = tmp_path / "from-file-url.db"
    got = cg("fetch", bundle.resolve().as_uri(), "--db", dest2)
    assert got.returncode == 0, got.stderr
    assert _nodes(dest2) == _nodes(db)


def test_restore_from_http_with_and_without_auth(tmp_path):
    repo = tmp_path / "repo"
    _init(repo)
    db = tmp_path / "graph.db"
    _index(repo, db)
    bundle = tmp_path / "code-graph.tar.gz"
    pack(db, bundle)

    httpd, url = _serve(bundle)
    try:
        dest = tmp_path / "http.db"
        got = cg("fetch", url, "--db", dest)
        assert got.returncode == 0, got.stderr
        assert _nodes(dest) == _nodes(db)
    finally:
        httpd.shutdown()

    httpd, url = _serve(bundle, token="s3cret")
    try:
        dest = tmp_path / "auth.db"
        denied = cg("fetch", url, "--db", dest)
        assert denied.returncode != 0
        assert not dest.exists()
        missing_env = cg("fetch", url, "--db", dest, "--auth-env", "CG_GRAPH_TOKEN")
        assert missing_env.returncode != 0
        ok = cg("fetch", url, "--db", dest, "--auth-env", "CG_GRAPH_TOKEN",
                env={"CG_GRAPH_TOKEN": "s3cret"})
        assert ok.returncode == 0, ok.stderr
        assert _nodes(dest) == _nodes(db)
    finally:
        httpd.shutdown()


def _rewrite_bundle(src: Path, dest: Path, mutate):
    with tarfile.open(src, "r:gz") as tar:
        members = {m.name: tar.extractfile(m).read() for m in tar.getmembers()}
    mutate(members)
    with tarfile.open(dest, "w:gz") as tar:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, fileobj=__import__("io").BytesIO(data))
    Path(str(dest) + ".sha256").write_text(f"{sha256_file(dest)}  {dest.name}\n", encoding="utf-8")


def test_reject_corrupt_checksum_empty_and_bad_schema_without_clobber(tmp_path):
    repo = tmp_path / "repo"
    _init(repo)
    live = tmp_path / "live.db"
    _index(repo, live)
    before = live.read_bytes()
    names = _names(live)
    bundle = tmp_path / "code-graph.tar.gz"
    pack(live, bundle)

    bad = tmp_path / "bad-sum.tar.gz"
    bad.write_bytes(bundle.read_bytes())
    Path(str(bad) + ".sha256").write_text("0" * 64 + "  bad-sum.tar.gz\n", encoding="utf-8")
    got = cg("fetch", bad, "--db", live)
    assert got.returncode != 0
    assert "checksum" in got.stderr
    assert live.read_bytes() == before
    assert _names(live) == names

    empty_db = tmp_path / "empty.db"
    GraphStore.create(empty_db).db.close()
    empty_bundle = tmp_path / "empty.tar.gz"

    def use_empty(members):
        members["graph.db"] = empty_db.read_bytes()
        man = json.loads(members["manifest.json"])
        man["sha256"] = __import__("hashlib").sha256(members["graph.db"]).hexdigest()
        man["nodes"] = 0
        members["manifest.json"] = (json.dumps(man) + "\n").encode()

    _rewrite_bundle(bundle, empty_bundle, use_empty)
    got = cg("fetch", empty_bundle, "--db", live)
    assert got.returncode != 0
    assert "0 nodes" in got.stderr
    assert live.read_bytes() == before

    bad_schema = tmp_path / "schema.tar.gz"
    other = tmp_path / "other.db"
    conn = sqlite3.connect(other)
    conn.execute("CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT)")
    conn.execute("CREATE TABLE nodes(id TEXT PRIMARY KEY)")
    conn.commit()
    conn.close()

    def use_schema(members):
        members["graph.db"] = other.read_bytes()
        man = json.loads(members["manifest.json"])
        man["sha256"] = __import__("hashlib").sha256(members["graph.db"]).hexdigest()
        man["schema_version"] = GRAPH_SCHEMA_VERSION + 1
        members["manifest.json"] = (json.dumps(man) + "\n").encode()

    _rewrite_bundle(bundle, bad_schema, use_schema)
    got = cg("fetch", bad_schema, "--db", live)
    assert got.returncode != 0
    assert "schema" in got.stderr
    assert live.read_bytes() == before
    assert _names(live) == names


def test_refresh_after_restore_catches_up(tmp_path):
    repo = tmp_path / "repo"
    _init(repo)
    db = tmp_path / "graph.db"
    _index(repo, db)
    bundle = tmp_path / "code-graph.tar.gz"
    pack(db, bundle)
    (repo / "a.py").write_text("def hello():\n    return 1\n\ndef extra():\n    return 3\n", encoding="utf-8")
    _git(repo, "add", "a.py")
    made = _git(repo, "commit", "-m", "extra")
    assert made.returncode == 0, made.stderr
    dest = tmp_path / "restored.db"
    got = cg("fetch", bundle, "--db", dest, "--refresh", "--root", repo)
    assert got.returncode == 0, got.stderr + got.stdout
    assert "extra" in _names(dest)
    assert "world" in _names(dest)
    head = _git(repo, "rev-parse", "HEAD").stdout.strip()
    stamp = Path(str(dest) + ".cg-head").read_text(encoding="utf-8").strip()
    assert stamp == head


def test_fallback_index_when_no_bundle(tmp_path):
    repo = tmp_path / "repo"
    _init(repo)
    dest = tmp_path / "out" / "graph.db"
    missing = tmp_path / "no-such-bundle.tar.gz"
    got = cg("fetch", missing, "--db", dest, "--fallback-index", "--root", repo, "--name", "sample")
    assert got.returncode == 0, got.stderr + got.stdout
    assert dest.is_file()
    assert _nodes(dest) > 0
    assert "hello" in _names(dest)
    alone = cg("fetch", missing, "--db", tmp_path / "other.db")
    assert alone.returncode != 0
    assert not (tmp_path / "other.db").exists()
