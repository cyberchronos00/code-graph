"""MCP usage log and `cg stats --session`. Fixtures are a tiny synthetic shop in a temp dir."""
import asyncio
import contextlib
import io
import json
from pathlib import Path

from cg_code_graph.cli import main
from cg_code_graph.indexer import index_project

SHOP = {
    "shop/__init__.py": "",
    "shop/orders.py": "def place():\n    return 1\n",
}


def _index(tmp: Path) -> Path:
    root = tmp / "shop"
    for rel, body in SHOP.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    db = tmp / "g.db"
    index_project(str(root), str(db), "shop")
    return db


def _mcp_calls(db: Path):
    from cg_code_graph import mcp_server as M

    old = dict(M.STATE)
    M.configure(single_db=str(db))
    try:
        ok = asyncio.run(M.server.call_tool("stats", {}))
        miss = asyncio.run(M.server.call_tool("search", {"name": "NoSuchSymbolXYZ"}))
        return ok, miss
    finally:
        M.STATE.clear()
        M.STATE.update(old)


def _cli(argv):
    buf = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
        rc = main(argv)
    return rc, buf.getvalue(), err.getvalue()


def test_mcp_usage_logged_and_stats_session_json(tmp_path, monkeypatch):
    db = _index(tmp_path)
    log = tmp_path / "usage.jsonl"
    monkeypatch.setenv("CG_USAGE_LOG", str(log))
    monkeypatch.delenv("CG_NO_USAGE_LOG", raising=False)
    _mcp_calls(db)
    assert log.is_file()
    rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert rows
    for row in rows:
        assert set(row) >= {"ts", "tool", "repo", "duration_ms", "result_bytes", "ok"}
        assert row["ts"].endswith("Z")
        assert isinstance(row["duration_ms"], (int, float))
        assert isinstance(row["result_bytes"], int)
    tools = {r["tool"] for r in rows}
    assert "stats" in tools and "search" in tools
    assert any(r.get("repo") == "shop" for r in rows)
    rc, out, _err = _cli(["stats", "--session", "--json"])
    assert rc == 0
    doc = json.loads(out)
    assert doc["calls"] == len(rows)
    assert doc["by_tool"]["stats"] >= 1
    assert doc["by_repo"]["shop"] >= 1
    assert doc["total_bytes"] == sum(r["result_bytes"] for r in rows)
    assert "avg_latency_ms" in doc and "errors" in doc
    rc, text, _err = _cli(["stats", "--usage"])
    assert rc == 0
    assert "calls" in text and "by tool:" in text


def test_no_usage_log_opt_out(tmp_path, monkeypatch):
    db = _index(tmp_path)
    log = tmp_path / "usage.jsonl"
    monkeypatch.setenv("CG_USAGE_LOG", str(log))
    monkeypatch.setenv("CG_NO_USAGE_LOG", "1")
    _mcp_calls(db)
    assert not log.exists()


def test_logging_failure_does_not_fail_mcp(tmp_path, monkeypatch):
    db = _index(tmp_path)
    blocked = tmp_path / "not-a-file"
    blocked.mkdir()
    monkeypatch.setenv("CG_USAGE_LOG", str(blocked))
    monkeypatch.delenv("CG_NO_USAGE_LOG", raising=False)
    ok, _miss = _mcp_calls(db)
    assert ok is not None
    assert ok.content


def test_stats_session_since_and_missing_db(tmp_path, monkeypatch):
    log = tmp_path / "usage.jsonl"
    log.write_text(
        json.dumps({"ts": "2026-01-01T00:00:00Z", "tool": "brief", "repo": "alpha",
                    "duration_ms": 10, "result_bytes": 20, "ok": True}) + "\n"
        + json.dumps({"ts": "2026-12-19T00:00:00Z", "tool": "check", "repo": "alpha",
                      "duration_ms": 30, "result_bytes": 40, "ok": False}) + "\n",
        encoding="utf-8")
    monkeypatch.setenv("CG_USAGE_LOG", str(log))
    rc, out, _err = _cli(["stats", "--session", "--json", "--since", "2026-06-01T00:00:00Z"])
    assert rc == 0
    doc = json.loads(out)
    assert doc["calls"] == 1 and doc["errors"] == 1
    assert doc["by_tool"] == {"check": 1}
    assert doc["avg_latency_ms"] == 30
    assert doc["total_bytes"] == 40
    rc, _out, err = _cli(["stats"])
    assert rc == 2
    assert "--db is required unless --session" in err
