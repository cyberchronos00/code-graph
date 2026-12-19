"""`cg rules` writes an idempotent code-graph snippet into AGENTS.md, CLAUDE.md and
.cursor/rules/code-graph.mdc. Fixtures are synthetic files in a temp dir."""
from cg_code_graph.cli import main
from cg_code_graph import repo_rules as RR


def test_snippet_is_short_and_names_brief_and_check():
    lines = [ln for ln in RR.SNIPPET.strip().splitlines() if ln.strip()]
    assert 5 <= len(lines) <= 8
    text = RR.SNIPPET
    assert "`cg brief`" in text and "MCP `brief`" in text
    assert "`cg snippet`" in text and "`cg affected`" in text
    assert "`cg check`" in text and "MCP `check`" in text
    assert "touches" not in text.lower()


def test_rules_default_writes_agents_md_idempotently(tmp_path, capsys):
    agents = tmp_path / "AGENTS.md"
    agents.write_text("# Team notes\n\nRun the linter first.\n", encoding="utf-8")
    assert main(["rules", "--dir", str(tmp_path)]) == 0
    first = agents.read_text(encoding="utf-8")
    assert first.startswith("# Team notes\n\nRun the linter first.\n")
    assert first.count(RR.START) == 1 and first.count(RR.END) == 1
    assert RR.SNIPPET.strip() in first
    assert not (tmp_path / "CLAUDE.md").exists()
    assert not (tmp_path / ".cursor").exists()
    assert not (tmp_path / ".git").exists()
    # user text after the block survives; a re-run changes nothing
    agents.write_text(first + "\n## Release\n\nTag from main.\n", encoding="utf-8")
    kept = agents.read_text(encoding="utf-8")
    assert main(["rules", "--dir", str(tmp_path)]) == 0
    assert agents.read_text(encoding="utf-8") == kept
    # a stale inner block is replaced in place
    stale = kept.replace("Start unfamiliar tasks", "OLD LINE")
    agents.write_text(stale, encoding="utf-8")
    assert main(["rules", "--dir", str(tmp_path)]) == 0
    assert agents.read_text(encoding="utf-8") == kept
    out = capsys.readouterr().out
    assert "wrote" in out


def test_rules_claude_and_cursor_targets(tmp_path):
    (tmp_path / "CLAUDE.md").write_text("# Claude notes\n", encoding="utf-8")
    assert main(["rules", "--dir", str(tmp_path), "--target", "claude", "--target", "cursor"]) == 0
    claude = (tmp_path / "CLAUDE.md").read_text(encoding="utf-8")
    mdc = (tmp_path / ".cursor" / "rules" / "code-graph.mdc").read_text(encoding="utf-8")
    assert claude.startswith("# Claude notes\n")
    assert RR.START in claude and RR.SNIPPET.strip() in claude
    assert mdc.startswith("---\n") and "alwaysApply: true" in mdc
    assert mdc.count(RR.START) == 1 and RR.END in mdc
    assert not (tmp_path / "AGENTS.md").exists()
    # re-run is a no-op
    before = mdc
    assert main(["rules", "--dir", str(tmp_path), "--target", "cursor"]) == 0
    assert (tmp_path / ".cursor" / "rules" / "code-graph.mdc").read_text(encoding="utf-8") == before


def test_rules_all_and_dry_run(tmp_path, capsys):
    assert main(["rules", "--dir", str(tmp_path), "--all", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "AGENTS.md" in out and "CLAUDE.md" in out and "code-graph.mdc" in out
    assert "(dry run: nothing written)" in out
    assert not (tmp_path / "AGENTS.md").exists()
    assert main(["rules", "--dir", str(tmp_path), "--all"]) == 0
    for rel in ("AGENTS.md", "CLAUDE.md", ".cursor/rules/code-graph.mdc"):
        text = (tmp_path / rel).read_text(encoding="utf-8")
        assert text.count(RR.START) == 1 and text.count(RR.END) == 1
