"""Read-only checks that reference docs stay aligned with the live code."""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
NAV = ROOT / "docs-site" / "app" / "utils" / "docs-nav.ts"
MODEL = ROOT / "cg_code_graph" / "core" / "model.py"
STORE = ROOT / "cg_code_graph" / "core" / "store.py"
MCP = ROOT / "cg_code_graph" / "mcp_server.py"
CONFIG = ROOT / "cg_code_graph" / "config.py"

EDGE_KEY = re.compile(r'^\s+"([A-Z][A-Z0-9_]*)":', re.M)
TABLE = re.compile(r"CREATE TABLE IF NOT EXISTS (\w+)", re.I)
TOOL_DEF = re.compile(r"^@tool\ndef ([a-z_][a-z0-9_]*)\(", re.M)
NAV_SLUG = re.compile(r"slug:\s*'([^']+)'")
FRAMEWORKS = re.compile(r"FRAMEWORK_PLUGIN_NAMES\s*=\s*\((.*?)\)", re.S)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _edge_kinds() -> list[str]:
    text = _read(MODEL)
    start = text.index("EDGE_KINDS")
    end = text.index("\n}", start)
    return EDGE_KEY.findall(text[start:end])


def _tables() -> list[str]:
    return TABLE.findall(_read(STORE))


def _mcp_tools() -> list[str]:
    return TOOL_DEF.findall(_read(MCP))


def _frameworks() -> list[str]:
    match = FRAMEWORKS.search(_read(CONFIG))
    assert match, "FRAMEWORK_PLUGIN_NAMES missing from config.py"
    return ast.literal_eval("(" + match.group(1) + ")")


def test_schema_docs_mention_every_edge_kind():
    schema = _read(DOCS / "schema.md")
    missing = [kind for kind in _edge_kinds() if kind not in schema]
    assert missing == [], f"docs/schema.md missing EDGE_KINDS: {missing}"


def test_schema_docs_mention_every_store_table():
    schema = _read(DOCS / "schema.md")
    missing = [name for name in _tables() if name not in schema]
    assert missing == [], f"docs/schema.md missing SQLite tables: {missing}"


def test_mcp_docs_mention_every_registered_tool():
    page = _read(DOCS / "mcp.md")
    missing = [name for name in _mcp_tools() if f"`{name}`" not in page]
    assert missing == [], f"docs/mcp.md missing MCP tools: {missing}"


def test_configuration_docs_mention_every_framework_plugin():
    page = _read(DOCS / "configuration.md")
    missing = [name for name in _frameworks() if name not in page]
    assert missing == [], f"docs/configuration.md missing frameworks: {missing}"


def test_every_docs_markdown_file_is_in_the_docs_nav():
    nav = _read(NAV)
    slugs = set(NAV_SLUG.findall(nav))
    missing = []
    for path in sorted(DOCS.glob("*.md")):
        slug = path.stem
        if slug not in slugs:
            missing.append(path.name)
    assert missing == [], f"docs-nav.ts missing docs pages: {missing}"
