"""Shared multi-repo MCP server: YAML repo registry, `repo` argument, `repos` tool (0.37.0)."""
import asyncio
import importlib
import os
import shutil
import sys
from pathlib import Path

import pytest

from cg_code_graph.core.store import GraphStore
from cg_code_graph.mcp_registry import load_yaml_registry
from cg_code_graph.mcp_graphs import GraphError


@pytest.fixture
def mcp():
    from cg_code_graph import mcp_server as M
    yield M
    importlib.reload(M)


def _db(path: Path, project: str, root: Path, commit: str | None = None) -> None:
    root.mkdir(parents=True, exist_ok=True)
    st = GraphStore.create(path)
    meta = {"project": project, "root": str(root), "languages": ["php"], "stats": {}}
    if commit:
        meta["commit"] = commit
    st.set_meta(**meta)
    st.db.close()


def _registry(tmp_path: Path) -> Path:
    _db(tmp_path / "g" / "api.db", "api", tmp_path / "api")
    _db(tmp_path / "g" / "web.db", "web", tmp_path / "web")
    _db(tmp_path / "g" / "web+api.db", "web+api", tmp_path / "web")
    reg = tmp_path / "registry.yaml"
    reg.write_text("""default: api
repos:
  api:
    root: api
    db: g/api.db
  web:
    root: web
    source: g/web.db
    linked: g/web+api.db
""", encoding="utf-8")
    return reg


def _serve(mcp, monkeypatch, reg: Path):
    monkeypatch.setattr(sys, "argv", ["cg-mcp", "--registry", str(reg)])
    monkeypatch.setattr(mcp.server, "run", lambda *a, **k: None)
    mcp.main(["--registry", str(reg)])


def test_yaml_registry_loads_relative_paths_source_and_linked(tmp_path):
    reg = load_yaml_registry(_registry(tmp_path))
    assert reg.names() == ["api", "web", "web+linked"]
    assert reg.default == "api"
    by = reg.by_name()
    assert by["web"].db == (tmp_path / "g" / "web.db").resolve()
    assert by["web+linked"].db == (tmp_path / "g" / "web+api.db").resolve()
    assert by["api"].roots == [(tmp_path / "api").resolve()]


def test_yaml_registry_errors(tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("default: nope\nrepos:\n  api: {db: a.db}\n", encoding="utf-8")
    with pytest.raises(GraphError, match="default 'nope' is not a registered repo"):
        load_yaml_registry(bad)
    with pytest.raises(GraphError, match="not found"):
        load_yaml_registry(tmp_path / "missing.yaml")


def test_registry_mode_repo_argument_default_and_unknown_hint(mcp, tmp_path, monkeypatch):
    reg = _registry(tmp_path)
    _serve(mcp, monkeypatch, reg)
    assert mcp.STATE["registry_mode"] is True
    tools = {t.name: t for t in asyncio.run(mcp.server.list_tools())}
    assert "repos" in tools
    props = tools["stats"].input_schema.get("properties") or {}
    assert "repo" in props and "graph" in props
    assert "project=api" in mcp.stats()
    assert "project=web" in mcp.stats(repo="web")
    assert "project=web" in mcp.stats(graph="web")
    msg = mcp.stats(repo="nope")
    assert "unknown repo 'nope'" in msg and "repos()" in msg and "default repo: api" in msg


def test_repos_tool_reports_freshness_and_age(mcp, tmp_path, monkeypatch):
    reg = _registry(tmp_path)
    _serve(mcp, monkeypatch, reg)
    txt = mcp.repos()
    assert "3 repo(s), default=api" in txt
    assert "api (default):" in txt and "age " in txt and "graph commit" in txt
    assert "web+linked:" in txt


def test_changed_db_file_is_picked_up_without_restart(mcp, tmp_path, monkeypatch):
    reg = _registry(tmp_path)
    _serve(mcp, monkeypatch, reg)
    assert "project=web" in mcp.stats(repo="web")
    new = tmp_path / "g" / "web.new.db"
    _db(new, "web-refreshed", tmp_path / "web")
    os.replace(new, tmp_path / "g" / "web.db")
    assert "project=web-refreshed" in mcp.stats(repo="web")


def test_single_repo_mode_unchanged(mcp, tmp_path, monkeypatch):
    _db(tmp_path / "only.db", "only", tmp_path / "only")
    monkeypatch.chdir(tmp_path / "only")
    mcp.configure(single_db=str(tmp_path / "only.db"))
    tools = {t.name: t for t in asyncio.run(mcp.server.list_tools())}
    props = tools["stats"].input_schema.get("properties") or {}
    assert "repo" not in props and "graph" not in props
    assert not mcp.stats().startswith("graph ")


def test_registry_mode_keeps_a_tools_own_repo_argument(mcp, tmp_path, monkeypatch):
    reg = _registry(tmp_path)
    _serve(mcp, monkeypatch, reg)
    tools = {t.name: t for t in asyncio.run(mcp.server.list_tools())}
    assert "repo" in (tools["index"].input_schema.get("properties") or {})
    out = mcp._run(mcp.index.__wrapped__ if hasattr(mcp.index, "__wrapped__") else mcp.index, (), {"repo": "web"})[0]
    assert "unknown repo 'web'" not in out
