"""code-graph CLI.

  python -m cg_code_graph.cli index   <project_root> --db out/x.db [--scip index.scip] [--gates config/x.gates.json]
  python -m cg_code_graph.cli reaches <spec>... --db out/x.db [--min-confidence resolved] [--json] [--no-paths]
  python -m cg_code_graph.cli siblings <symbol> --db ...
  python -m cg_code_graph.cli writers <table> --db ...
  python -m cg_code_graph.cli impact <Class::method> --db ...
  python -m cg_code_graph.cli stats --db ...
  python -m cg_code_graph.cli detect <project_root>
  python -m cg_code_graph.cli link --backend out/api.db --frontend out/web.db --db out/combined.db [--report out/x]
  python -m cg_code_graph.cli downstream <spec> --db out/combined.db        (forward: page -> ... -> routes/tables)
  python -m cg_code_graph.cli api-calls <all|unmatched|substring|glob*> --db out/combined.db
  python -m cg_code_graph.cli plan list|load|validate|check|baseline [<name>] --db out/combined.db [--verify] [--summary] [--json]
  python -m cg_code_graph.cli routes --db ... [--writes [TABLE]] [--reaches SPEC...] [--missing NAME] [--unguarded]
  python -m cg_code_graph.cli search <name> --db ... [--kind route] [--compact]
  python -m cg_code_graph.cli brief <task> --db ... [--files F] [--symbols S] [--max-lines N] [--no-snippets] [--json]
  python -m cg_code_graph.cli check [--db DB] [--base REF] [--head REF] [--scope GLOB] [--new-only|--all] [--json]
  python -m cg_code_graph.cli check --diff [REF] [--since SHA] [--fail-on error|warning|none] [--format text|json|sarif]
  python -m cg_code_graph.cli rules [--dir ROOT] [--target agents|claude|cursor] [--all] [--dry-run]
  python -m cg_code_graph.cli pack --db out/graph.db [-o code-graph.tar.gz]
  python -m cg_code_graph.cli pack <target> --budget 4000 --db ...   (token-budgeted context pack)
  python -m cg_code_graph.cli onboard --db ... [--budget 1200] [--format markdown|json] [--output PATH]
  python -m cg_code_graph.cli primitives --db ... [--path DIR] [--kind KIND] [--category CAT] [--query Q] [--limit N] [--min-callers N] [--format text|json]
  python -m cg_code_graph.cli overlap [BRANCH...] --db ... [--base REF] [--all] [--pattern GLOB] [--format text|json]
  python -m cg_code_graph.cli fetch [SOURCE] [--db out/graph.db] [--refresh] [--fallback-index]
  python -m cg_code_graph.cli stats --session [--since TS] [--json]
  python -m cg_code_graph.cli channels [PATTERN] --db ...   (who can join, which events publish, which client code listens)
  python -m cg_code_graph.cli tests <spec> --db ...          (tests covering a symbol / route / table: direct + transitive)
  python -m cg_code_graph.cli tests-for --diff --db ...      (covering tests and runner-ready commands for a change)
  python -m cg_code_graph.cli branches <EnumSymbol> --db ... (switch / when / match sites, missing cases, catch-all)
  python -m cg_code_graph.cli bridges [PATTERN] --db ... [--protocol capacitor] [--unmatched]   (web / native bridge calls)
  python -m cg_code_graph.cli external [PATTERN] --db ... [--protocol P] [--source S] [--tls-off] [--transport udp|tcp] [--check]   (databases, caches, brokers, mail ... and who reaches them)
  python -m cg_code_graph.cli tools [PATTERN] --db ... [--framework F] [--agent A] [--unmatched]   (LLM / MCP tools: handler, tables, agents, checks)
  python -m cg_code_graph.cli protocols [PATTERN] --db ... [--protocol P] [--side send|receive] [--unmatched] [--listeners]   (every protocol endpoint: senders, receivers, checks; listening sockets)
  python -m cg_code_graph.cli platforms [summary|divergence] --db ... [--target ios]   (platform-specific code, gaps between variants)
  python -m cg_code_graph.cli sourcemaps BUNDLE... -o DIR [--index --db DB]   (rebuild sources from JS bundles + source maps)
  python -m cg_code_graph.cli import-traffic EXPORT --db DB   (read-only Burp / ZAP / Caido history -> observed_route)
  python -m cg_code_graph.cli observed-routes --db DB   (link observed routes to frontend call sites)
  python -m cg_code_graph.cli client-flows --db DB   (client-side source-to-sink paths)
  python -m cg_code_graph.cli live-web --db DB   (observed vs linked vs unlinked routes and source-to-sink paths)
  reaches / impact / downstream / path / routes / search take --platform TARGET: only code built for that target
spec forms: table.column | connection:<name> (glob *) | env:<KEY*> | config:<a.b> | Class.method or Class::method (either
  separator, every language) | Class
  | src/app.ts#listOrders (TS / JS symbol in one file; path suffix ok)
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from .core.store import GraphStore
from . import query as Q
from .bridges import PROTOCOLS as BRIDGE_PROTOCOLS
from .cli_errors import explain_parse_error

_COMPACT_SEARCH_LIMIT = 8
_COMPACT_SNIPPET_LINES = 40
_COMPACT_CALLERS = 8
_COMPACT_ENTRIES = 5
_COMPACT_HELP = ("short agent summary (also CG_OUTPUT=compact): fewer rows, short paths, and how to expand. "
                 "Search shows 8 nodes unless --limit is set; snippet shows 40 lines unless --max-lines is set; "
                 "impact omits evidence paths. The default output is unchanged. "
                 "For a token cap, use cg explore --budget")


def _parse_repo(spec: str) -> tuple[str, str, str]:
    """`NAME=DB[:role]` with role backend, frontend or both (default both)."""
    if "=" not in spec:
        raise ValueError(f"--repo {spec!r} must be NAME=DB[:role]")
    name, rest = spec.split("=", 1)
    if not name or not rest:
        raise ValueError(f"--repo {spec!r} must be NAME=DB[:role]")
    role = "both"
    for r in ("backend", "frontend", "both"):
        if rest.endswith(":" + r):
            role, rest = r, rest[:-(len(r) + 1)]
            break
    if not rest:
        raise ValueError(f"--repo {spec!r} must be NAME=DB[:role]")
    return name, rest, role


def _add_install_parser(sub, uninstall: bool):
    from .mcp_install import HOSTS
    name = "uninstall" if uninstall else "install"
    help_ = ("remove the cg MCP server entry from a host config" if uninstall else
             "register the cg MCP server (key cg) in a host config; previews and asks first "
             "(--yes writes without asking; with no host detected it writes the Cursor project config)")
    p = sub.add_parser(name, help=help_)
    p.add_argument("--host", action="append", choices=[*HOSTS, "all"],
                   help="MCP host (repeatable). Default: hosts already present for this scope")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--project", action="store_true", help="project config (default)")
    g.add_argument("--global", dest="glob", action="store_true", help="user / global config (needs --db)")
    p.add_argument("--dir", default=".", help="project root (default: current directory)")
    p.add_argument("--db", help="graph DB. Default for --project: <dir>/out/graph.db. Required for --global")
    p.add_argument("--tools", help="tool allowlist written as --tools (CG_MCP_TOOLS grammar)")
    p.add_argument("--portable", action="store_true",
                   help="write command cg-mcp and --db out/graph.db (for a config committed to git)")
    p.add_argument("--uninstall", action="store_true", help="remove the entry instead of writing it")
    p.add_argument("--dry-run", action="store_true", help="print the exact changes and write nothing")
    p.add_argument("--yes", action="store_true", help="skip the confirmation prompt")
    p.add_argument("--no-rules", dest="rules", action="store_false",
                   help=("leave AGENTS.md and .cursor/rules/cg.mdc alone" if uninstall else
                         "do not write the 'use cg first' agent rules (AGENTS.md section, .cursor/rules/cg.mdc); "
                         "project scope only"))
    if not uninstall:
        p.add_argument("--registry", action="store_true",
                       help="global single entry: cg-mcp with no --db; graphs come from the registry")
        p.add_argument("--migrate", action="store_true",
                       help="fold per-repo cg-* host entries into the graph registry (dry run unless --apply)")
        p.add_argument("--apply", action="store_true", help="with --migrate, write the registry and the host config")
        p.add_argument("--graphs", help="registry file for --migrate (default: ~/.config/cg/graphs.toml)")


class _CgParser(argparse.ArgumentParser):
    """Parent parser whose rejected flags and unknown commands stay on one screen."""

    def parse_args(self, args=None, namespace=None):
        argv = sys.argv[1:] if args is None else list(args)
        self._cg_argv = argv
        self._cg_root = self
        for action in self._actions:
            if isinstance(action, argparse._SubParsersAction):
                for sub in action.choices.values():
                    sub._cg_argv = argv
                    sub._cg_root = self
        return super().parse_args(args, namespace)

    def error(self, message):
        text = explain_parse_error(self, message, getattr(self, "_cg_argv", None))
        if text:
            self.exit(2, text if text.endswith("\n") else text + "\n")
        super().error(message)


def _opt_given(args, flag: str) -> bool:
    return any(arg == flag or arg.startswith(flag + "=") for arg in args)


def _compact_output(parsed, args) -> bool:
    """Text-only compact profile. `--json` keeps the document shape."""
    if getattr(parsed, "json", False):
        return False
    if getattr(parsed, "compact", False):
        return True
    return os.environ.get("CG_OUTPUT", "").strip().lower() == "compact"


def _print_impact_compact(st, parsed, res) -> None:
    """First callers and entry points, no evidence paths, and how to expand."""
    callers, entries = res["callers"], res["entry_points"]
    shown_c = callers[:_COMPACT_CALLERS]
    print(f"callers (transitive): {len(callers)}  showing {len(shown_c)}")
    if res.get("column_callers") is not None:
        table_rows = (res.get("table_callers") or [])[:_COMPACT_CALLERS]
        print(f"  table-level: {len(res.get('table_callers') or [])}  showing {len(table_rows)}")
        labels = _impact_labels(table_rows, lambda c: c.get("fqn") or c["id"], lambda c: c.get("module") or c.get("kind"))
        for caller, label in zip(table_rows, labels):
            loc = f"  @ {Q.short_path(caller.get('file'))}:{caller.get('line')}" if caller.get("file") else ""
            print(f"    d={caller['depth']} [{caller['module'] or caller['kind']}] {label}{loc}{Q.caller_label(caller)}")
        print(f"  column-only: {res.get('column_only_count') or 0}")
        for col, rows in (res.get("column_callers") or {}).items():
            print(f"    {col} ({len(rows)})")
    else:
        labels = _impact_labels(shown_c, lambda c: c.get("fqn") or c["id"], lambda c: c.get("module") or c.get("kind"))
        for caller, label in zip(shown_c, labels):
            loc = f"  @ {Q.short_path(caller.get('file'))}:{caller.get('line')}" if caller.get("file") else ""
            print(f"  d={caller['depth']} [{caller['module'] or caller['kind']}] {label}{loc}{Q.caller_label(caller)}")
    if len(callers) > len(shown_c):
        print(f"{len(callers) - len(shown_c)} more callers, drop --compact for the full list")
    shown_e = entries[:_COMPACT_ENTRIES]
    print(f"entry points: {len(entries)}  showing {len(shown_e)}")
    for entry in shown_e:
        loc = f"  @ {Q.short_path(entry.get('file'))}:{entry.get('line')}" if entry.get("file") else ""
        print(f"  {entry['entry_kind']:16} {entry.get('fqn') or entry['name']}{loc}  conf={entry['path_confidence']}")
    if len(entries) > len(shown_e):
        print(f"{len(entries) - len(shown_e)} more entry points, drop --compact for the full list")
    if any(row.get("candidate") for row in shown_c + shown_e):
        print(Q.CANDIDATE_NOTE)
    if parsed.plans_dir:
        from . import plans as P
        hits = P.snapshot_clients(st, [e["id"] for e in entries if e["id"].startswith("route:")], parsed.plans_dir)
        print(f"external clients (snapshot, not indexed): {len(hits)}")
    print("expand: drop --compact or unset CG_OUTPUT. token cap: cg explore --budget")
    _note(_completeness(st, list(res["targets"]) + [c["id"] for c in callers]), False)


def _impact_labels(rows: list[dict], name_of, group_of) -> list[str]:
    """Display names for one impact listing. Same-name rows in one group gain a file suffix."""
    from collections import defaultdict
    groups = defaultdict(list)
    for i, row in enumerate(rows):
        groups[group_of(row)].append(i)
    labels = [name_of(row) for row in rows]
    for idxs in groups.values():
        named = Q.disambiguated([labels[i] for i in idxs], [rows[i].get("file") for i in idxs])
        for i, lab in zip(idxs, named):
            labels[i] = lab
    return labels


def _version_text(version: str, check_updates: bool = False) -> str:
    """`cg X.Y.Z`, plus a second line when a newer release is known. Default: cache only, never connects.
    `--check-updates` / `CG_CHECK_UPDATES=1` may fetch PyPI (cached for a day) (#98)."""
    try:
        from .update_check import check, notice
        n = notice(check(version, check_updates=check_updates, network=None if check_updates else False))
    except Exception:
        n = None
    return f"cg {version}" + (f"\n{n}" if n else "")


OVERLAY_CMDS = ("search", "snippet", "impact", "node", "writers", "readers", "reaches", "downstream", "tests")
_OVERLAY_HELP = ("answer from the graph plus a PR overlay: the files changed since the graph's commit, re-indexed "
                 "at the working tree (also CG_OVERLAY=1; see docs/diff-impact.md#overlay)")
_RUN: dict = {}


def _add_overlay(p) -> None:
    """--overlay, plus --root (the checkout to overlay) where the command has none."""
    p.add_argument("--overlay", action="store_true", help=_OVERLAY_HELP)
    if not any("--root" in x.option_strings for x in p._actions):
        p.add_argument("--root", help="with --overlay: the checkout to diff and re-index (default: the one you run in)")


def _command_of(args: list[str]) -> str | None:
    for x in args:
        if not x.startswith("-"):
            return x
    return None


def main(argv=None):
    """`cg`: the read commands in OVERLAY_CMDS get per-result `stale: re-read` marks (cg_code_graph/fresh.py)."""
    args_in = sys.argv[1:] if argv is None else list(argv)
    if _command_of(args_in) not in OVERLAY_CMDS:
        return _main(argv)
    import contextlib
    import io
    buf = io.StringIO()
    _RUN.clear()
    try:
        with contextlib.redirect_stdout(buf):
            rc = _main(argv)
    finally:
        text = buf.getvalue()
        if text:
            text = _mark_output(text)
            if not _RUN.get("json"):
                text += _miss_hint(text)
            sys.stdout.write(text)
            sys.stdout.flush()
    return rc


def _mark_output(text: str) -> str:
    from . import fresh as F
    db = _RUN.get("db")
    if not db or not os.path.isfile(db):
        return text
    try:
        st = GraphStore(db)
        stale = F.stale_set(st, _RUN.get("main_db") or db, _RUN.get("root"))
        st.db.close()
    except Exception:          # noqa: BLE001 - marks are best effort, never an error
        return text
    if not stale:
        return text
    if _RUN.get("json"):
        try:
            obj = json.loads(text)
        except ValueError:
            return F.mark_text(text, stale)
        return json.dumps(F.mark_obj(obj, stale), indent=1, default=str) + "\n"
    return F.mark_text(text, stale)


def _use_overlay(a, cmd: str) -> int | None:
    """--overlay / CG_OVERLAY=1: swap a.db for the overlay DB (warn and keep the graph when it cannot be built)."""
    _RUN.update(db=a.db, main_db=a.db, json=bool(getattr(a, "json", False)), root=getattr(a, "root", None), cmd=cmd,
                spec=getattr(a, "spec", None) or getattr(a, "name", None) if cmd in ("search", "snippet", "node", "impact",
                                                                                       "readers", "writers") else None)
    if not (getattr(a, "overlay", False) or os.environ.get("CG_OVERLAY") == "1"):
        return None
    from .overlay import OverlayError, build
    try:
        info = build(a.db, getattr(a, "root", None))
    except OverlayError as ex:
        print(f"cg {cmd}: overlay failed ({ex}); answering from the graph without it", file=sys.stderr)
        _RUN["overlay_error"] = str(ex)
        return None
    a.db = info["db"]
    _RUN["db"] = a.db
    return None


# commands that write their --db: an alias is resolved, but default_db is never filled in for them
_DB_WRITERS = ("index", "link", "refresh", "watch", "hooks", "clean", "setup", "install", "uninstall")
MISS_MARKERS = ("no matches for ", "no node matches ", "no method matches ", "no stored property, table or column ")


def _db_args(ap, args: list[str]) -> list[str]:
    """`--db ALIAS` -> the `.cg.yaml` dbs path; no `--db` -> default_db (read commands only)."""
    cmd = _command_of(args)
    sp = next((x for x in ap._actions if isinstance(x, argparse._SubParsersAction)), None)
    p = sp.choices.get(cmd) if sp and cmd else None
    if p is None or not any("--db" in x.option_strings for x in p._actions):
        return args
    from . import dbalias as DA
    root = None
    if "--root" in args[:-1]:
        root = args[args.index("--root") + 1]
    al = DA.aliases(DA.repo_root(root))
    out, seen = [], False
    i = 0
    while i < len(args):
        x = args[i]
        if x == "--db" and i + 1 < len(args):
            out += ["--db", al.get(args[i + 1], args[i + 1])]
            seen, i = True, i + 2
            continue
        if x.startswith("--db="):
            v = x.split("=", 1)[1]
            out.append("--db=" + al.get(v, v))
            seen = True
        else:
            out.append(x)
        i += 1
    if not seen and cmd not in _DB_WRITERS and not any(h in args for h in ("-h", "--help")):
        d = DA.default(DA.repo_root(root))
        if d:
            out += ["--db", d]
    return out


def _miss_hint(text: str) -> str:
    """A miss in this graph: the other `.cg.yaml` dbs aliases that have it."""
    spec, db = _RUN.get("spec"), _RUN.get("main_db") or _RUN.get("db")
    if not spec or not db or not any(m in text[:400] for m in MISS_MARKERS):
        return ""
    try:
        from . import dbalias as DA
        h = DA.hint(spec, db, DA.repo_root(_RUN.get("root")), mode="search" if _RUN.get("cmd") == "search" else "resolve")
    except Exception:  # noqa: BLE001 - a hint, never an error
        return ""
    return h + "\n" if h else ""


_AUTO_REFRESH_SKIP = frozenset({
    "index", "detect", "config", "doctor", "clean", "setup", "hooks", "refresh",
    "pack", "fetch", "watch", "status", "install", "uninstall", "rules", "agents", "how",
})


def _maybe_auto_refresh(a) -> None:
    """Refresh a stale graph before a query when --auto-refresh, CG_AUTO_REFRESH=1 or .cg.yaml asks."""
    if getattr(a, "cmd", None) in _AUTO_REFRESH_SKIP:
        return
    db = getattr(a, "db", None)
    if not db or not os.path.isfile(db):
        return
    from .freshness import auto_refresh_enabled, inspect
    root = getattr(a, "root", None)
    if not root:
        try:
            from .core.store import GraphStore
            st = GraphStore(db)
            try:
                root = (st.meta() or {}).get("root")
            finally:
                st.db.close()
        except Exception:  # noqa: BLE001
            root = None
    if not auto_refresh_enabled(getattr(a, "auto_refresh", False), root):
        return
    try:
        report = inspect(db, root)
        if report.get("status") != "stale":
            return
        from .incremental import update as incremental_update
        incremental_update(root or ".", db)
    except Exception as ex:  # noqa: BLE001 - a failed refresh must not block the query
        print(f"cg {a.cmd}: auto-refresh skipped ({ex})", file=sys.stderr)


def _main(argv=None):
    from . import __version__
    ap = _CgParser(prog="cg")
    args_in = sys.argv[1:] if argv is None else list(argv)
    if args_in[:1] == ["--version"] or (args_in[:1] == ["--check-updates"] and "--version" in args_in):
        print(_version_text(__version__, check_updates="--check-updates" in args_in))
        return 0
    ap.add_argument("--version", action="version", version=f"cg {__version__}")
    ap.add_argument("--check-updates", action="store_true",
                    help="opt-in newer-release check (PyPI, cached 24h). Also CG_CHECK_UPDATES=1. Off by default.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("index", help="detect languages / frameworks under ROOT and build the graph DB (stats JSON on stdout, coverage on stderr)"); p.add_argument("root"); p.add_argument("--db", required=True); p.add_argument("--name"); p.add_argument("--scip", action="append"); p.add_argument("--gates", help="gate scenarios JSON (e.g. examples/bookstore.gates.json)"); p.add_argument("--allow-incomplete", action="store_true", help="exit 0 even when most supported source files could not be indexed (missing PHP / Node / Dart toolchain); the WARNING / ERROR lines still print")
    p.add_argument("--profile", nargs="?", const="-", metavar="PATH",
                   help="run cProfile over the index; print stats.timings and top hotspots (write the report to PATH when given; .prof writes a binary profile)")
    p.add_argument("--jobs", type=int, metavar="N",
                   help="extraction workers for this index (overrides CG_JOBS; 1 forces sequential)")
    p.add_argument("--json", action="store_true", help="stats JSON on stdout (the default; accepted for uniformity)")
    p.add_argument("--python-root", action="append", metavar="DIR",
                   help="Python source root, relative to ROOT (repeatable); replaces detection and python.source_roots in .cg.yaml")
    p.add_argument("--no-apps", action="store_true",
                   help="index ROOT as one project although its .cg.yaml lists monorepo apps")
    p.add_argument("--include-generated", action="store_true",
                   help="also index generated, copied and vendored files (labelled attrs.generated); default: excluded and listed by `cg coverage`")
    p.add_argument("--incremental", action="store_true",
                   help="re-extract only changed, added or deleted files when DB already exists")
    p.add_argument("--ghidra", action="store_true",
                   help="opt-in Ghidra headless: import internal binary call edges and resolved dynamic imports "
                        "(needs CG_GHIDRA_HOME or analyzeHeadless on PATH; skipped with a note when absent)")
    p = sub.add_parser("status", help="whether the graph matches the working tree: git HEAD, dirty files, freshness")
    p.add_argument("--db", default="out/graph.db")
    p.add_argument("--root", help="checkout to compare (default: the root recorded in the DB)")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("detect", help="the languages and frameworks detected under ROOT, without indexing"); p.add_argument("root")
    p = sub.add_parser("config", help="project config: `show` the effective configuration and where each value comes from, "
                                      "`validate` a .cg.yaml")
    p.add_argument("action", choices=["show", "validate"]); p.add_argument("root", nargs="?", default=".", help="indexed root (or, for validate, a config file)")
    p.add_argument("--python-root", action="append", metavar="DIR", help="as for index")
    p.add_argument("--gates", help="as for index"); p.add_argument("--auth-pattern", help="as for routes")
    p.add_argument("--plans-dir", help="as for plan / serve"); p.add_argument("--presets", help="as for serve")
    p.add_argument("--no-apps", action="store_true",
                   help="index ROOT as one project although its .cg.yaml lists monorepo apps")
    p.add_argument("--include-generated", action="store_true", help="as for index")
    p.add_argument("--json", action="store_true", help="the effective configuration as JSON")
    p = sub.add_parser("starters", help="starter queries derived from the graph (unguarded write routes, most-reached tables, ...)")
    p.add_argument("--db", required=True); p.add_argument("--json", action="store_true")
    p = sub.add_parser("doctor", help="what this installation can index: tool versions, extractor dependencies, exact or "
                                      "heuristic mode per language and why, and what to install")
    p.add_argument("root", nargs="?", help="project root: also check project conditions and list only its languages")
    p.add_argument("--scip", action="append", metavar="FILE",
                   help="check a SCIP index: documents, occurrences with a usable position, definitions (repeatable)")
    p.add_argument("--ci", action="store_true",
                   help="CI / cloud-agent image profile: exact vs heuristic vs unavailable, whether heuristic is the "
                        "supported fallback, and the bootstrap command for exact mode")
    p.add_argument("--check-updates", action="store_true",
                   help="opt-in: ask PyPI whether a newer cg release exists (cached 24h). Also CG_CHECK_UPDATES=1")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("clean", help="remove cache entries: one project's (ROOT), stale ones (--stale) or all (--all); "
                                     "--db also deletes a graph DB")
    p.add_argument("root", nargs="?", help="project root: remove the cache entries of this project and of every "
                                           "project indexed below it")
    p.add_argument("--all", action="store_true", help="empty the whole cache root (keeps the extractors)")
    p.add_argument("--extractors", action="store_true", help="with --all: also remove the extractor installs")
    p.add_argument("--stale", action="store_true",
                   help="only entries of older cache versions / layouts and orphaned .tmp / .lock files")
    p.add_argument("--db", help="also delete this graph DB and its -wal / -shm files")
    p.add_argument("--dry-run", action="store_true", help="list what would be removed, delete nothing")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("setup", help="install the Node / PHP / Dart extractor dependencies (into the user cache; "
                                     "otherwise done on the first index). `java` / `kotlin` install a user-directory "
                                     "JDK and scip-java; `swift` installs swiftly; `go` installs scip-go; `csharp` "
                                     "installs scip-dotnet; `ci` prints the CI / cloud-agent Linux bootstrap recipe")
    p.add_argument("languages", nargs="*", metavar="LANG",
                   help="typescript, php, dart, java, kotlin, swift, go, csharp, ci (default: typescript, php, dart whose toolchain is installed). "
                        "`ci` may be followed by languages to limit the recipe")
    p.add_argument("--quiet", action="store_true")
    p.add_argument("--prune", action="store_true",
                   help="remove extractor installs this version does not use (left by updates that changed a lock "
                        "file) instead of installing. Directories used in the last --max-age-days are kept")
    p.add_argument("--dry-run", action="store_true", help="with --prune: list what would be removed")
    p.add_argument("--max-age-days", type=float, default=30,
                   help="with --prune: keep installs whose .last_used stamp is newer than this (default 30)")
    p.add_argument("--all", action="store_true",
                   help="with --prune: remove every non-current install, including recently used ones")
    p = sub.add_parser("coverage", help="which source files / languages the index covers: exact, heuristic, skipped (indexer missing) or unsupported")
    p.add_argument("--db", required=True); p.add_argument("--json", action="store_true")
    p.add_argument("--details", action="store_true", help="the full report: file lists (the first 5 per bucket), fix hints, "
                                                          "syntax error lines, Python source roots (default: a short summary)")
    p.add_argument("--all-files", action="store_true", help="the full report with every file per bucket, excluded files too")
    p = sub.add_parser("link", help="merge graphs and match client HTTP calls to routes (two repos, or N --repo)")
    p.add_argument("--backend", help="backend graph (with --frontend; not with --repo)")
    p.add_argument("--frontend", help="frontend graph (with --backend; not with --repo)")
    p.add_argument("--db", required=True)
    p.add_argument("--backend-name", default="backend"); p.add_argument("--frontend-name", default="frontend")
    p.add_argument("--repo", action="append", default=[], metavar="NAME=DB[:ROLE]",
                   help="repeatable. ROLE is backend, frontend or both (default both). Not with --backend/--frontend")
    p.add_argument("--report", help="write <prefix>.json/.md match report")
    p = sub.add_parser("path", help="one shortest evidence chain from SRC to DST (exit status 1 when there is none)"); p.add_argument("src"); p.add_argument("dst"); p.add_argument("--db", required=True)
    p.add_argument("--min-confidence", default="heuristic", choices=["heuristic", "resolved", "exact"])
    p.add_argument("--platform", help="only code built for this target (windows, linux, macos, ios, android, web; see docs/platforms.md)")
    p = sub.add_parser("platforms", help="platform-specific code: targets, tagged symbols per target, and divergence "
                                         "(variants missing a target, API differences, references to code missing on a target)")
    p.add_argument("action", nargs="?", default="summary", choices=["summary", "divergence"])
    p.add_argument("--db", required=True); p.add_argument("--target", help="divergence: only findings that affect this target")
    p.add_argument("--kind", choices=["variants", "api_surface", "missing_callee", "missing_callee_tests", "dead_branch"],
                   help="divergence: one finding kind (missing_callee_tests: from test code on the project-default platforms; "
                        "dead_branch: nested conditions no target meets together)")
    p.add_argument("--max-items", type=int, default=40); p.add_argument("--json", action="store_true")
    p = sub.add_parser("resolutions", help="every place a concept (e.g. timezone) is resolved, with fallback chains and divergence")
    p.add_argument("concept"); p.add_argument("--db", required=True); p.add_argument("--within", help="substring filter on the owning function fqn (e.g. Report)")
    p.add_argument("--no-client", action="store_true"); p.add_argument("--json", action="store_true")
    p = sub.add_parser("serve", help="local web UI over a graph DB")
    p.add_argument("--db", required=True); p.add_argument("--port", type=int, default=8177); p.add_argument("--host", default="127.0.0.1"); p.add_argument("--plans-dir")
    p.add_argument("--presets", help="JSON list of canned queries for the starter cards (default: viz.presets in .cg.yaml, then the sample presets that resolve, then the starter queries)")
    p = sub.add_parser("viz-export", help="self-contained HTML view of one query (opens from disk, no server)")
    p.add_argument("mode", choices=["reaches", "impact", "downstream", "path"]); p.add_argument("specs", nargs="+")
    p.add_argument("--db", required=True); p.add_argument("-o", "--out", required=True)
    p.add_argument("--sinks", help="downstream sink kinds, comma separated (e.g. table,column)")
    p.add_argument("--min-confidence", default="heuristic", choices=["heuristic", "resolved", "exact"])
    p = sub.add_parser("plan", help="planned-change layer: plans/<name>.yaml overlaid on the graph (list/load/validate/check/baseline)")
    p.add_argument("action", choices=["list", "load", "validate", "check", "baseline"]); p.add_argument("name", nargs="?")
    p.add_argument("--db"); p.add_argument("--plans-dir"); p.add_argument("--verify", action="store_true", help="after implement + re-index: planned nodes/edges must now exist")
    p.add_argument("--json", action="store_true"); p.add_argument("-o", "--out", help="also write the report to this file")
    p.add_argument("--max-items", type=int, default=60)
    p.add_argument("--summary", action="store_true", help="compact report: counts per section and check plus the top --max-items items")
    p = sub.add_parser("routes", help="routes with their middleware / guards / auth; scope by what they write or reach, filter by missing guards")
    p.add_argument("--db", required=True)
    p.add_argument("--writes", nargs="?", const="*", metavar="TABLE", help="routes reaching a DB write (any table, or TABLE)")
    p.add_argument("--reaches", nargs="+", metavar="SPEC", help="routes reaching any of these nodes (table, column, connection:, env:, Class.method)")
    p.add_argument("--missing", metavar="NAME", help="keep routes with no guard whose name contains NAME (e.g. auth:api, ApiKeyGuard)")
    p.add_argument("--unguarded", action="store_true", help="keep routes with no auth guard (framework presets, the auth name pattern, .cg.yaml auth.extra_patterns and --auth-pattern). An unconditional inline check (Laravel authorize / permission / shared secret) counts; --strict ignores it")
    p.add_argument("--strict", action="store_true", help="with --unguarded, count only route-level guards (inline checks are still listed)")
    p.add_argument("--auth-pattern", help="extra regex for guard names that count as auth")
    p.add_argument("--min-confidence", default="heuristic", choices=["heuristic", "resolved", "exact"])
    p.add_argument("--max-items", type=int, default=200); p.add_argument("--no-paths", action="store_true"); p.add_argument("--json", action="store_true")
    p.add_argument("--platform", help="only code built for this target (windows, linux, macos, ios, android, web; see docs/platforms.md)")
    p = sub.add_parser("how", help="which cg command (and MCP tool) answers a plain question, with its arguments")
    p.add_argument("question", nargs="*"); p.add_argument("--json", action="store_true")
    p = sub.add_parser("search", help="nodes by name / FQN substring, plus route middleware / guard / auth names")
    _add_overlay(p)
    p.add_argument("name"); p.add_argument("--db", required=True); p.add_argument("--kind"); p.add_argument("--limit", type=int, default=30)
    p.add_argument("--json", action="store_true"); p.add_argument("--platform", help="only code built for this target (windows, linux, macos, ios, android, web; see docs/platforms.md)")
    p.add_argument("--compact", action="store_true", help=_COMPACT_HELP)
    p.add_argument("--auto-refresh", action="store_true",
                   help="incrementally refresh stale files before answering")
    p = sub.add_parser("channels", help="broadcast channels: who can join (auth callback + checks), which events publish on it, which client code / pages listen")
    p.add_argument("pattern", nargs="?", help="channel pattern or concrete name (orders.{id}, orders.42, orders.*); omit to list all")
    p.add_argument("--db", required=True); p.add_argument("--json", action="store_true"); p.add_argument("--no-source", action="store_true")
    p = sub.add_parser("bridges", help="web / native bridge calls (Capacitor plugins, React Native / Expo modules, Flutter platform "
                                        "channels): JS / Dart senders, native receivers per platform, methods missing on a platform")
    p.add_argument("pattern", nargs="?", help="endpoint name, substring or glob (Echo#echo, Echo, samples.flutter.dev/*); omit to list all")
    p.add_argument("--db", required=True); p.add_argument("--json", action="store_true")
    p.add_argument("--protocol", choices=sorted(BRIDGE_PROTOCOLS))
    p.add_argument("--unmatched", action="store_true", help="only endpoints with a check: missing on a platform, no receiver, no sender, external")
    p = sub.add_parser("protocols", help="protocol endpoints (HTTP, Pusher channels, Nest messages, jobs, events, bridges, MQTT / "
                                          "Socket.IO ...): summary per protocol, or senders, receivers, guards, matches and checks per endpoint")
    p.add_argument("pattern", nargs="?", help="endpoint name, id, substring or glob (`orders.*`, `http:GET /api/*`); omit for the summary")
    p.add_argument("--db", required=True); p.add_argument("--json", action="store_true")
    p.add_argument("--protocol", help="one protocol (http, pusher, nest-rpc, bull, laravel-queue, socketio, mqtt, capacitor, ...)")
    p.add_argument("--side", choices=["send", "receive"]); p.add_argument("--max-items", type=int, default=60)
    p.add_argument("--unmatched", action="store_true", help="only endpoints with a check (no_receiver, no_sender, ambiguous, "
                                                            "schema_mismatch, unguarded) or an external peer")
    p.add_argument("--listeners", action="store_true", help="every listening TCP / UDP socket with its bind address, exposure "
                                                            "(all interfaces / loopback / specific) and handler")
    p.add_argument("--broker", help="only endpoints CONNECTS_TO this broker / host (`external:kafka:…`, `kafka:9092`)")
    p = sub.add_parser("external", help="external systems (databases, caches, brokers, mail, directories, file transfer, object "
                                         "stores, third-party HTTP hosts): users, entry points, address and credential sources")
    p.add_argument("pattern", nargs="?", help="external id, substring or glob (`external:postgres:*`, `redis`)")
    p.add_argument("--db", required=True); p.add_argument("--json", action="store_true")
    p.add_argument("--protocol", help="postgres, mysql, redis, smtp, smtps, imap, imaps, pop3, pop3s, mail, "
                                         "amqp, mongodb, ldap, ldaps, kerberos, radius, oidc, saml, auth, directory, "
                                         "ssh, sftp, scp, ftp, ftps, "
                                         "tftp, smb, telnet, rdp, vnc, s3, https, aws, saas, "
                                         "dns, snmp, syslog, statsd, otlp, gelf, fluentd, ntp, "
                                         "modbus, opcua, bacnet, xmpp, irc, sip, ...")
    p.add_argument("--host", help="only systems whose id, host or target contains this host name")
    p.add_argument("--source", help="address or credential source: literal, env, env-example, compose, config")
    p.add_argument("--tls-off", action="store_true", help="only systems known to be reached without TLS")
    p.add_argument("--transport", choices=["udp", "tcp", "tls", "grpc", "http"],
                   help="only systems using this transport; udp / tcp also apply the TCP / UDP split "
                        "(tls, grpc and http count as tcp)")
    p.add_argument("--check", action="store_true",
                   help="flag hard-coded credentials, plaintext protocols on non-internal hosts, and one system "
                        "used by several repos with different credentials; exit 1 when any finding remains")
    p.add_argument("--max-items", type=int, default=60)
    p = sub.add_parser("sourcemaps", aliases=["rebuild-sources"],
                       help="rebuild original sources from JS bundles and source maps; "
                            "missing maps fall back to the minified bundle (attrs.minified)")
    p.add_argument("inputs", nargs="+", help=".js bundles, .map files, or URLs (URLs need --fetch)")
    p.add_argument("-o", "--out", required=True, help="output project directory")
    p.add_argument("--include-vendor", action="store_true", help="keep node_modules sources from the maps")
    p.add_argument("--fetch", action="store_true",
                   help="download bundle / map URLs the user named (size-capped; never crawls a site)")
    p.add_argument("--max-bytes", type=int, default=20 * 1024 * 1024, help="per-file size cap (default 20 MiB)")
    p.add_argument("--map", dest="maps", action="append", default=[],
                   help="BUNDLE=MAP pairing (repeatable) when the bundle has no sourceMappingURL")
    p.add_argument("--index", action="store_true", help="index the rebuilt tree into --db")
    p.add_argument("--db", help="graph DB written when --index is set")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("import-traffic", aliases=["proxy-import"],
                       help="read-only: parse a Burp XML, ZAP HAR / API JSON, or Caido export into observed_route nodes; "
                            "never sends traffic to a target")
    p.add_argument("export", nargs="?", help="Burp XML, HAR, ZAP JSON, or Caido JSON export")
    p.add_argument("--db", required=True)
    p.add_argument("--source", choices=["burp", "zap", "caido", "har"], help="override format detection")
    p.add_argument("--caido-api", help="localhost Caido API URL only (127.0.0.1 / localhost); never a remote target")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("observed-routes",
                       help="match observed_route nodes to frontend HTTP call sites; "
                            "lists observed-but-unlinked routes and unobserved client calls")
    p.add_argument("--db", required=True); p.add_argument("--json", action="store_true")
    p.add_argument("--max-items", type=int, default=80)
    p = sub.add_parser("client-flows", aliases=["dom-flows"],
                       help="client-side source-to-sink paths (dom-xss, open-redirect, tainted-fetch), "
                            "each labelled exact / resolved / heuristic")
    p.add_argument("--db", required=True); p.add_argument("--json", action="store_true")
    p.add_argument("--category", choices=["all", "dom-xss", "open-redirect", "tainted-fetch"], default="all")
    p.add_argument("--scan", action="store_true", help="re-scan the indexed sources and record flows")
    p.add_argument("--max-items", type=int, default=60)
    p = sub.add_parser("live-web",
                       help="report: observed vs linked vs unlinked routes and client-side source-to-sink paths")
    p.add_argument("--db", required=True); p.add_argument("--json", action="store_true")
    p = sub.add_parser("dfir", aliases=["os-apis"],
                       help="DFIR: binaries and source paths that reach an OS API category, with call paths; "
                            "optional on-disk hash matching")
    p.add_argument("category", nargs="?", default="all",
                   help="process-injection, credential-access, persistence, crypto, anti-analysis, networking, or all")
    p.add_argument("--db", required=True); p.add_argument("--json", action="store_true")
    p.add_argument("--match-dir", "--samples", dest="match_dir",
                   help="directory (or file) of samples: join graph binary nodes by basename and SHA-256")
    p.add_argument("--max-items", type=int, default=60)
    p = sub.add_parser("surface", help="security views over recorded facts: inbound / outbound attack surface and findings "
                                        "(hardcoded credentials, plaintext protocols, disabled TLS / SSH verification, unverified "
                                        "webhooks, unguarded handlers, listeners on all interfaces, exposed IPC); text, JSON or "
                                        "SARIF; --fail-on for CI gates")
    p.add_argument("--db", required=True)
    p.add_argument("--inbound", action="store_true", help="list the inbound surface (routes, webhooks, sockets, consumers, IPC)")
    p.add_argument("--outbound", action="store_true", help="list the outbound surface (every external system)")
    p.add_argument("--protocol", help="only this protocol (http, ws, grpc, tcp, redis, postgres, saas, ...)")
    from .surface import finding_names
    p.add_argument("--finding", help="only this finding: " + ", ".join(finding_names()))
    p.add_argument("--min-confidence", choices=["heuristic", "resolved", "exact"], default="heuristic",
                   help="drop findings and items below this confidence (default: heuristic, keep all)")
    p.add_argument("--format", choices=["text", "json", "sarif"], default="text")
    p.add_argument("--fail-on", help="comma-separated finding types; exit 1 when any remains after ignores")
    p.add_argument("--max-items", type=int, default=200)
    p.add_argument("--strict", action="store_true", help="unguarded: count route guards only (an inline check does not protect)")
    p.add_argument("--show-ignored", action="store_true", help="also list findings accepted by .cg.yaml surface.ignore")
    p = sub.add_parser("tools", help="LLM tools and MCP tools / resources / prompts: handler, tables it reaches, agents "
                                      "offering it, callers, checks; agents, dynamic dispatch, model calls")
    p.add_argument("pattern", nargs="?", help="tool name, substring or glob")
    p.add_argument("--db", required=True); p.add_argument("--json", action="store_true")
    p.add_argument("--framework", help="mcp, openai, anthropic, langchain, openai-agents, llamaindex, custom")
    p.add_argument("--agent", help="only tools this agent offers (name or glob)")
    p.add_argument("--unmatched", action="store_true", help="only tools with a check (no_receiver, no_sender, name_collision)")
    p.add_argument("--graph", action="store_true", help="print LangGraph StateGraph nodes and edges")
    p.add_argument("--max-items", type=int, default=60)
    p = sub.add_parser("tests", help="tests covering a symbol / route / table: direct (test code calls it) and transitive (through app code)")
    p.add_argument("spec", help="Class.method or Class::method (either separator, any language), Class, route:VERB /uri, `VERB /path`, /path, table.column ...")
    p.add_argument("--db", required=True); p.add_argument("--json", action="store_true"); p.add_argument("--no-paths", action="store_true")
    p.add_argument("--min-confidence", default="heuristic", choices=["heuristic", "resolved", "exact"])
    p.add_argument("--max-depth", type=int, default=3, help="transitive tests at most N hops from the target (0: any depth)")
    p.add_argument("--unit-only", action="store_true", help="leave out UI / snapshot / screenshot tests")
    p.add_argument("--exclude-root", action="append", default=[], help="a symbol transitive paths must not run through (repeatable)")
    p.add_argument("--through-roots", action="store_true", help="keep paths through app entry points (@main, App.body, MainActivity)")
    _add_overlay(p)
    p = sub.add_parser("affected", help="tests and entry points a change reaches (whole files, or the touched lines with --base)")
    p.add_argument("files", nargs="*", help="changed files (whole file). With --base, only these paths are read from the diff")
    p.add_argument("--db", required=True)
    p.add_argument("--base", "--git-diff", dest="base", help="git revision; only the touched lines (alias --git-diff)")
    p.add_argument("--stdin", action="store_true", help="read one changed path per line from stdin")
    p.add_argument("--root", help="project root for git and relative paths (default: the indexed root, else cwd)")
    p.add_argument("--json", action="store_true")
    p.add_argument("--quiet", action="store_true", help="print test file paths only, one per line")
    p.add_argument("--min-confidence", default="heuristic", choices=["heuristic", "resolved", "exact"])
    p.add_argument("--max-depth", type=int, default=3, help="transitive tests at most N hops from the target (0: any depth)")
    p.add_argument("--unit-only", action="store_true", help="leave out UI / snapshot / screenshot tests")
    p.add_argument("--max-targets", type=int, default=200, help="walk at most N changed symbols (0: no cap)")
    p = sub.add_parser("tests-for", help="covering tests and runner-ready targets for a diff, --since SHA, --symbol or --file")
    p.add_argument("--db", required=True)
    p.add_argument("--diff", nargs="?", const="", default=None,
                   help="working tree (no value), staged, or a git range such as main..HEAD")
    p.add_argument("--since", help="git revision; working tree versus this SHA (same as --diff SHA)")
    p.add_argument("--symbol", action="append", default=[], help="a symbol spec (repeatable)")
    p.add_argument("--file", action="append", default=[], dest="files", help="a changed file, whole file (repeatable)")
    p.add_argument("--depth", type=int, default=3, help="reverse-walk hop cap (0: any depth)")
    p.add_argument("--format", dest="fmt", default="text", choices=["text", "paths", "runner", "json"],
                   help="text summary (default), paths, runner commands, or json")
    p.add_argument("--json", action="store_true", help="same as --format json")
    p.add_argument("--root", help="project root for git and relative paths (default: the indexed root, else cwd)")
    p.add_argument("--min-confidence", default="heuristic", choices=["heuristic", "resolved", "exact"])
    p.add_argument("--max-targets", type=int, default=200, help="walk at most N changed symbols (0: no cap)")
    p.add_argument("--auto-refresh", action="store_true",
                   help="incrementally refresh stale files before answering")
    p = sub.add_parser("branches", help="branch sites over an enum, sealed type or discriminated union: "
                       "explicit cases, missing cases, and default / else / _ catch-all arms")
    p.add_argument("spec", help="enum, sealed type or union name (Class, FQN, or node id)")
    p.add_argument("--db", required=True)
    p.add_argument("--format", dest="fmt", default="text", choices=["text", "json"],
                   help="text (default) or json")
    p.add_argument("--json", action="store_true", help="same as --format json")
    p.add_argument("--catch-all-only", action="store_true",
                   help="only sites that have a default / else / _ catch-all arm")
    p.add_argument("--root", help="project root for source files (default: the indexed root, else cwd)")
    p.add_argument("--auto-refresh", action="store_true",
                   help="incrementally refresh stale files before answering")
    p = sub.add_parser("diff-impact", usage="cg diff-impact <base> [<head>] --db DB [--root ROOT] [--depth N] [--limit N] "
                                            "[--json] [--clients CLIENT_DB] [--no-tests] [--phpunit] [--overlay] [--siblings] [--siblings-limit N] "
                                            "[--min-confidence {heuristic,resolved,exact}]", help="review scope of a git diff from a prebuilt graph: changed symbols, their "
                                            "callers and callees, the tests and client call sites that reach them")
    p.add_argument("base", help="git revision the change is compared with (e.g. origin/main)")
    p.add_argument("head", nargs="?", help="git revision of the change (default: the working tree)")
    p.add_argument("--db", required=True)
    p.add_argument("--root", help="project root for git and relative paths (default: the indexed root, else cwd)")
    p.add_argument("--depth", type=int, default=1, metavar="N", help="caller / callee hops (default 1; .cg.yaml diff_impact.deep_paths "
                                                         "gives matching symbols 2)")
    p.add_argument("--limit", type=int, default=50, metavar="N", help="at most N hit lines in total (default 50; 0: no cap)")
    p.add_argument("--json", action="store_true")
    p.add_argument("--new-only", action="store_true", help="show only warnings that are new in this PR (not already on the "
                   "base, compared from the merge-base of base and head)")
    p.add_argument("--clients", metavar="CLIENT_DB", help="linked DB (`cg link`): client call sites of changed route handlers")
    p.add_argument("--no-tests", action="store_true", help="leave out the tests section")
    p.add_argument("--overlay", action="store_true", help="re-index only the files changed since the graph's commit "
                   "(seconds, cached) and answer from the graph plus that overlay: PR-new symbols get callers and callees")
    p.add_argument("--phpunit", action="store_true", help="add a last `phpunit` section: one ready-to-run "
                   "`php artisan test --filter '...'` (or vendor/bin/phpunit) line for the affected PHP tests; "
                   "with --no-tests only that line is printed")
    p.add_argument("--min-confidence", default="heuristic", choices=["heuristic", "resolved", "exact"])
    p.add_argument("--siblings", action=argparse.BooleanOptionalAction, default=None,
                   help="add a `Siblings not changed` section: for each changed symbol, sibling code paths the diff did "
                   "not change (same method in sibling classes, other implementations / overrides, parallel code accessing "
                   "the same table or column). Default from .cg.yaml diff_impact.siblings; --no-siblings turns it off")
    p.add_argument("--siblings-limit", type=int, default=None, metavar="N", help="at most N siblings, strongest first "
                   "(default 10, .cg.yaml diff_impact.siblings_limit; 0: all)")
    p.add_argument("--duplicates", action=argparse.BooleanOptionalAction, default=None,
                   help="with --overlay: a `Possible duplicates` section for new components / functions / methods / classes "
                   "that look like existing code (default on; .cg.yaml diff_impact.duplicates: false turns it off)")
    p = sub.add_parser("parity", help="port gap report: types, functions, enum cases and constants of --db with no "
                                       "counterpart in --against (e.g. an iOS app and its Android port)")
    p.add_argument("--db", required=True, help="source graph"); p.add_argument("--against", required=True, help="target graph")
    p.add_argument("--map", help="JSON file {\"source name\": \"target name\"} for renames")
    p.add_argument("--no-fuzzy", action="store_true", help="no fuzzy (shortened / plural word) name matches")
    p.add_argument("--strip-prefix", action="append", default=[], help="a name prefix one side adds (`Vault` in "
                   "VaultAddEditState for AddEditState), ignored when matching (repeatable)")
    p.add_argument("--structure", action="store_true", help="also pair symbols whose names differ by what they use: "
                   "shared strings, localization keys, resources, endpoints and already-paired callees, then types by "
                   "their declared fields, plus rename rules learned from the pairs found (#93); matches carry their "
                   "evidence")
    p.add_argument("--name-only", action="store_true", help="name matching only (the default): ignore --structure so "
                   "the report stays the original name-based output")
    p.add_argument("--no-learn", action="store_true", help="with --structure: no learned rename rules")
    p.add_argument("--both-sides", action="store_true", help="also list the matched pairs and what only --against "
                   "has (target symbols no source symbol matched)")
    p.add_argument("--write-map", "--save-map", dest="write_map",
                   help="with --structure: write the inferred pairs as a --map JSON file to review")
    p.add_argument("--json", action="store_true"); p.add_argument("--max-items", type=int, default=200)
    p = sub.add_parser("lint", help="heuristic lints (#88): `lint async-state` flags stale async results, state with "
                                    "lifecycle and async writers, incomplete cache keys and unsuppressed echoes")
    p.add_argument("check", choices=["async-state"]); p.add_argument("--db", required=True)
    p.add_argument("--rules", help="comma-separated subset: stale-async-result,two-writers,incomplete-cache-key,"
                                   "echo-suppression (default: all)")
    p.add_argument("--json", action="store_true"); p.add_argument("--tests", action="store_true", help="include test code")
    p = sub.add_parser("roundtrip", help="heuristic: writes of a stored property `Type.prop` through a lossy transform, "
                                         "read back to seed UI state (#88)")
    p.add_argument("spec", nargs="?"); p.add_argument("--db", required=True); p.add_argument("--json", action="store_true")
    p.add_argument("--all", action="store_true", help="every stored property in one pass: only the round trips")
    p.add_argument("--tests", action="store_true", help="include test code's reads and writes")
    p = sub.add_parser("verify", help="does the change do what the issue planned? checks a ```cg-plan block (issue, else PR body) "
                       "against the PR overlay: done / missing / untested / violated / unclear per item, tests, scope creep, "
                       "missed siblings; --draft proposes a block from the issue text (docs/verify.md)")
    p.add_argument("--issue", help="issue number, URL (read with gh, read-only) or a file")
    p.add_argument("--pr", help="PR number, URL or a file (its body is the fallback plan)")
    p.add_argument("--db", help="graph DB (default: out/graph.db, .codegraph/graph.db or graph.db in the checkout)")
    p.add_argument("--root", help="checkout to diff (default: the one you are in)")
    p.add_argument("--base", help="git revision to diff from (default: the graph's commit)")
    p.add_argument("--md", action="store_true", help="Markdown 'Plan check' table (for a PR comment); compact: the tests "
                   "column shows a count and the top 3 (--full for all)")
    p.add_argument("--full", action="store_true", help="every test in the tests column")
    p.add_argument("--strict", action="store_true", help="exit 1 for an untested item too")
    p.add_argument("--all-changes", action="store_true", help="list every unplanned change (default: properties, "
                   "constants, tests and migrations are counted, not listed)")
    p.add_argument("--siblings-limit", type=int, default=None, metavar="N", help="at most N missed siblings, strongest "
                   "first (default 10, .cg.yaml diff_impact.siblings_limit; 0: all)")
    p.add_argument("--json", action="store_true")
    p.add_argument("--new-only", action="store_true", help="show only warnings that are new in this PR (not already on the "
                   "base, compared from the merge-base)")
    p.add_argument("--draft", action="store_true", help="propose a cg-plan block from the issue's text and the graph")
    p.add_argument("--no-overlay", action="store_true", help="check against the graph only (default: graph plus PR overlay)")
    p.add_argument("--pr-head", action="store_true", help="with --pr N: check the PR's own code, fetched into a temporary "
                   "git worktree (read-only on the remote) and removed afterwards, instead of the current checkout")
    p = sub.add_parser("stale", help="the oldest code, ranked by last real change (git blame, ignoring reformats and "
                       "bulk renames) and labelled likely stable / likely left behind / likely unused from graph signals")
    p.add_argument("--db", help="graph DB (default: out/graph.db, .codegraph/graph.db or graph.db in the checkout)")
    p.add_argument("--root", help="checkout for git blame (default: the one you are in)")
    p.add_argument("--older-than", default="6m", metavar="AGE", help="only symbols unchanged for at least AGE: 6m, 2w, 90d, 1y (default 6m)")
    p.add_argument("--kind", action="append", help="only this node kind (repeatable), e.g. method, route, component, column")
    p.add_argument("--limit", type=int, default=50, help="at most N symbols (default 50; 0: all)")
    p.add_argument("--head", default="HEAD", help="revision to blame (default HEAD)")
    p.add_argument("--md", action="store_true", help="Markdown output")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("reuse", help="existing components, composables, functions, methods and services that already do what "
                       "you are about to write: cg reuse \"employee avatar with name\" or --like FILE|Symbol (docs/reuse.md)")
    p.add_argument("text", nargs="*", help="what you are about to build, in plain words or identifiers")
    p.add_argument("--like", metavar="FILE|SYMBOL", help="code similar to an existing symbol or a (draft) file")
    p.add_argument("--db", help="graph DB (default: out/graph.db, .codegraph/graph.db or graph.db in the checkout)")
    p.add_argument("--root", help="checkout the source is read from (default: the indexed root)")
    p.add_argument("--limit", type=int, default=10, help="at most N results (default 10; 0: all)")
    p.add_argument("--kind", action="append", choices=["component", "composable", "function", "method", "class"],
                   help="only these kinds (repeatable)")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("viz-plan", help="self-contained HTML overlay of a plan on the real graph")
    p.add_argument("name"); p.add_argument("--db", required=True); p.add_argument("-o", "--out", required=True); p.add_argument("--plans-dir")
    p = sub.add_parser("snippet", help="print the source of one symbol: a path:start-end header then the numbered body")
    _add_overlay(p)
    p.add_argument("spec", help="a node id or a symbol / FQN (as `node`); an ambiguous name lists candidates and exits nonzero")
    p.add_argument("--db", required=True)
    p.add_argument("--context", type=int, default=0, help="extra lines of context around the symbol (default 0)")
    p.add_argument("--max-lines", type=int, default=200, help="cap the printed body (default 200); extra lines are noted")
    p.add_argument("--json", action="store_true")
    p.add_argument("--compact", action="store_true", help=_COMPACT_HELP)
    p.add_argument("--auto-refresh", action="store_true",
                   help="incrementally refresh stale files before answering")
    p = sub.add_parser("explore", help="question or spec → source, entry points, call paths and blast radius")
    p.add_argument("query", help="a free-text question, a source file, or a symbol spec")
    p.add_argument("--db", required=True)
    p.add_argument("--budget", type=int, default=3000,
                   help="token budget (clamped to 500..20000, default 3000). "
                        "search, snippet and impact name this flag from --help and from --compact")
    p.add_argument("--max-symbols", type=int, default=4, help="how many symbols to expand (default 4)")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("brief", help="task / issue → budgeted starting-scope pack: starting points, connections, "
                       "reuse, tests and snippets")
    p.add_argument("task", help="free-text issue, task description or keywords")
    p.add_argument("--files", action="append", default=[],
                   help="seed files or globs (repeatable, or comma-separated)")
    p.add_argument("--symbols", action="append", default=[],
                   help="seed symbol names, exact or partial (repeatable, or comma-separated)")
    p.add_argument("--max-lines", type=int, default=200,
                   help="total output line budget (default 200, clamped to 20..2000)")
    p.add_argument("--snippets", dest="snippets", action="store_true", default=True,
                   help="include source snippets (default)")
    p.add_argument("--no-snippets", dest="snippets", action="store_false",
                   help="map-only pack: omit source snippets")
    p.add_argument("--db", help="graph DB (default: out/graph.db, .codegraph/graph.db or graph.db in the checkout)")
    p.add_argument("--root", help="checkout the source is read from (default: the indexed root)")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("check", help="pre-PR pass/fail gate: overlay + diff-impact findings (new vs already on base); "
                       "--diff / --since run the structural diff gate; "
                       "exit 0 clean, 1 blocking findings, 2 missing DB / usage error")
    p.add_argument("--db", help="graph DB (default: out/graph.db, .codegraph/graph.db or graph.db in the checkout)")
    p.add_argument("--root", help="checkout to diff (default: the one you are in)")
    p.add_argument("--base", help="git revision to compare with (default: auto-detected base branch)")
    p.add_argument("--head", help="git revision of the change (default: the working tree / HEAD)")
    p.add_argument("--scope", help="glob of files to keep (linked / multi-repo graphs; comma-separated)")
    p.add_argument("--new-only", action="store_true", help="show only findings that are new in this PR "
                   "(the default gate already ignores already-on-base findings)")
    p.add_argument("--all", action="store_true", help="include already-on-base findings in the pass/fail gate")
    p.add_argument("--json", action="store_true")
    p.add_argument("--diff", nargs="?", const="", default=None,
                   help="structural diff gate: working tree (no value), staged, or a git range such as main..HEAD")
    p.add_argument("--since", help="structural diff gate: working tree versus this SHA (same as --diff SHA)")
    p.add_argument("--fail-on", dest="fail_on", default="error", choices=["error", "warning", "none"],
                   help="diff gate: exit 1 when a finding at this severity or higher remains (default: error)")
    p.add_argument("--format", dest="fmt", default=None, choices=["text", "json", "sarif"],
                   help="diff gate output: text (default), json, or SARIF 2.1.0")
    p.add_argument("--auto-refresh", action="store_true",
                   help="incrementally refresh stale files before checking")
    p = sub.add_parser("agents", help="opt-in: add cg usage guidance (and the cg MCP entry) to AGENTS.md / CLAUDE.md / Cursor rules; previews and asks first")
    p.add_argument("action", choices=["install", "update", "remove", "show"])
    p.add_argument("--dir", default=".", help="project root (default: current directory)")
    p.add_argument("--target", action="append", choices=["agents", "claude", "cursor"], help="which file(s); repeatable (default: the ones that exist)")
    p.add_argument("--all", action="store_true", help="all three guidance files")
    p.add_argument("--mcp", action="store_true", help="also add / remove the cg MCP server entry")
    p.add_argument("--mcp-file", help="MCP config path (default: <dir>/.cursor/mcp.json)")
    p.add_argument("--dry-run", action="store_true", help="print the exact changes and write nothing")
    p.add_argument("--yes", action="store_true", help="skip the confirmation prompt")
    p = sub.add_parser("rules", help="write or update a short cg snippet in AGENTS.md / CLAUDE.md / .cursor/rules/code-graph.mdc")
    p.add_argument("--dir", default=".", help="project root (default: current directory)")
    p.add_argument("--target", action="append", choices=["agents", "claude", "cursor"],
                   help="which file(s); repeatable (default: AGENTS.md)")
    p.add_argument("--all", action="store_true", help="AGENTS.md, CLAUDE.md and .cursor/rules/code-graph.mdc")
    p.add_argument("--dry-run", action="store_true", help="print the planned writes and write nothing")
    _add_install_parser(sub, uninstall=False)
    _add_install_parser(sub, uninstall=True)
    p = sub.add_parser("hooks", help="opt-in: git hooks that refresh the index in the background after commit, checkout and merge")
    p.add_argument("action", choices=["install", "uninstall", "status"])
    p.add_argument("--dir", default=".", help="project root (default: current directory)")
    p.add_argument("--db", help="graph DB (required for install); stored as an absolute path")
    p.add_argument("--dry-run", action="store_true", help="print the exact changes and write nothing")
    p.add_argument("--yes", action="store_true", help="skip the confirmation prompt")
    p.add_argument("--with-check", action="store_true",
                   help="also install an opt-in pre-push hook that runs cg check (off by default)")
    p.add_argument("--hooks", dest="hook_names",
                   help="comma-separated hooks to install (default: post-commit,post-checkout,post-merge). "
                        "Include pre-push to opt in to cg check before a push")
    p = sub.add_parser("refresh", help="re-index ROOT into DB when sources changed; coalesce concurrent runs")
    p.add_argument("root")
    p.add_argument("--db", required=True)
    p.add_argument("--name", help="project name when DB does not exist yet")
    p.add_argument("--quiet", action="store_true", help="print nothing on success, skip, or lock")
    p = sub.add_parser("pack", help="token-budgeted context pack for a symbol, file or diff; "
                       "with no target / --file / --diff, package a graph DB bundle")
    p.add_argument("target", nargs="?", help="symbol to pack (omit to bundle the graph DB)")
    p.add_argument("--file", action="append", default=[], dest="files",
                   help="pack every symbol in this file (repeatable)")
    p.add_argument("--diff", nargs="?", const="", default=None,
                   help="working tree (no value), staged, or a git range such as main..HEAD")
    p.add_argument("--since", help="git revision; working tree versus this SHA")
    p.add_argument("--budget", type=int, default=None,
                   help="token budget for a context pack (default 4000)")
    p.add_argument("--format", dest="fmt", default=None, choices=["markdown", "json"],
                   help="context pack output: markdown (default) or json")
    p.add_argument("--db", default="out/graph.db", help="graph file (default: out/graph.db)")
    p.add_argument("-o", "--out", help="bundle path (default: code-graph.tar.gz)")
    p.add_argument("--json", action="store_true")
    p.add_argument("--root", help="project root for git and relative paths (default: the indexed root)")
    p.add_argument("--auto-refresh", action="store_true",
                   help="incrementally refresh stale files before answering")
    p = sub.add_parser("onboard", help="compact graph-generated repo orientation: stack, modules, "
                       "entrypoints, hubs, tests; stays inside --budget tokens")
    p.add_argument("--db", default="out/graph.db", help="graph file (default: out/graph.db)")
    p.add_argument("--budget", type=int, default=None,
                   help="token budget (default 1200)")
    p.add_argument("--format", dest="fmt", default=None, choices=["markdown", "json"],
                   help="markdown (default) or json")
    p.add_argument("--json", action="store_true", help="same as --format json")
    p.add_argument("--output", "-o", dest="output",
                   help="write the orientation to this path (also prints to stdout)")
    p.add_argument("--root", help="project root for runner detection and freshness (default: the indexed root)")
    p.add_argument("--auto-refresh", action="store_true",
                   help="incrementally refresh stale files before answering")
    p = sub.add_parser("primitives", help="rank shared helpers, wrappers, UI components, stores and base "
                       "classes by fan-in; filter by --path, --kind, --category, --query")
    p.add_argument("--db", default="out/graph.db", help="graph file (default: out/graph.db)")
    p.add_argument("--path", help="only symbols defined under this directory or file")
    p.add_argument("--kind", action="append",
                   help="only this node kind (repeatable or comma-separated), e.g. function, class, component")
    p.add_argument("--category", help="only this inferred tag: http_api, ui_component, state_store, "
                   "db_query, auth, formatting, utility")
    p.add_argument("--query", help="substring filter over name, path, signature and category tags")
    p.add_argument("--limit", type=int, default=20, help="at most N results (default 20; 0: all)")
    p.add_argument("--min-callers", type=int, default=2,
                   help="minimum distinct calling files (default 2)")
    p.add_argument("--format", dest="fmt", default=None, choices=["text", "json"],
                   help="text (default) or json")
    p.add_argument("--json", action="store_true", help="same as --format json")
    p.add_argument("--root", help="project root (default: the indexed root)")
    p.add_argument("--auto-refresh", action="store_true",
                   help="incrementally refresh stale files before answering")
    p = sub.add_parser("overlap", help="symbol-level overlap and conflict preview across git branches")
    p.add_argument("branches", nargs="*", help="git branches or refs to compare (omit with --all / --pattern)")
    p.add_argument("--db", default="out/graph.db", help="graph file (default: out/graph.db)")
    p.add_argument("--base", help="base ref (default: auto-detected main / master)")
    p.add_argument("--all", action="store_true", help="compare every local branch except the base")
    p.add_argument("--pattern", help="glob or substring filter for --all, or to narrow named branches")
    p.add_argument("--format", dest="fmt", default=None, choices=["text", "json"],
                   help="text (default) or json")
    p.add_argument("--json", action="store_true", help="same as --format json")
    p.add_argument("--root", help="project root for git (default: the indexed root, else cwd)")
    p.add_argument("--auto-refresh", action="store_true",
                   help="incrementally refresh stale files before answering")
    p = sub.add_parser("fetch", help="restore a prebuilt graph from a path, URL, or GitHub artifact / release")
    p.add_argument("source", nargs="?", help="local file or directory, file:// path, or http(s) URL")
    p.add_argument("--db", default="out/graph.db", help="graph file to replace (default: out/graph.db)")
    p.add_argument("--from", dest="from_", help="same as SOURCE")
    p.add_argument("--auth-env", help="environment variable whose value is sent as Authorization: Bearer")
    p.add_argument("--gh-repo", help="GitHub owner/repo for an Actions artifact or release asset")
    p.add_argument("--artifact", default="code-graph", help="Actions artifact name (default: code-graph)")
    p.add_argument("--release-tag", help="GitHub Release tag; downloads that release instead of an artifact")
    p.add_argument("--release-asset", help="release asset name (default: code-graph.tar.gz)")
    p.add_argument("--refresh", action="store_true", help="run cg refresh after restore so the graph matches HEAD")
    p.add_argument("--fallback-index", action="store_true",
                   help="if no prebuilt graph is available, run cg index on --root")
    p.add_argument("--root", default=".", help="project root for --refresh and --fallback-index (default: .)")
    p.add_argument("--name", help="project name when --fallback-index builds a new database")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("watch", help="re-index ROOT into DB when files change; Ctrl-C stops")
    p.add_argument("root")
    p.add_argument("--db", required=True)
    p.add_argument("--name", help="project name when DB does not exist yet")
    p.add_argument("--debounce", type=float, default=1.0, help="seconds to wait for writes to settle (default 1)")
    p.add_argument("--interval", type=float, default=2.0, help="polling interval in seconds (default 2, minimum 0.2)")
    p.add_argument("--poll", action="store_true", help="poll with git instead of watchfiles")
    p.add_argument("--quiet", action="store_true", help="pass --quiet to each refresh")
    helps = {"reaches": "everything that depends on the targets, grouped by entry classification",
             "siblings": "code related to a symbol: class hierarchy, the same method in sibling classes, shared resources, co-callers",
             "writers": "code that writes a table, a column (`table.column`) or a stored property `Type.prop`",
             "readers": "code that reads a table, a column (`table.column`), a stored property `Type.prop` or a constant / enum case `Class::NAME`",
             "impact": "callers of a method up to their entry points (reverse walk), overrides listed apart",
             "stats": "node / edge counts of a graph DB, or MCP usage with --session",
             "node": "one node's details and its incoming / outgoing edges",
             "downstream": "forward dependencies of a symbol or page (calls, HTTP, routes, services, tables)",
             "api-calls": "client HTTP calls with call sites, request keys and the matched route"}
    for name in ("reaches", "siblings", "writers", "readers", "impact", "stats", "node", "downstream", "api-calls"):
        p = sub.add_parser(name, help=helps[name])
        if name == "reaches":
            p.add_argument("specs", nargs="+")
        elif name == "api-calls":
            p.add_argument("spec", help="all | unmatched | a substring | a * glob ('GET /v1/*/orders*', '*useOrders*')")
        elif name != "stats":
            p.add_argument("spec")
        p.add_argument("--db", required=(name != "stats"))
        p.add_argument("--json", action="store_true")
        if name == "stats":
            p.add_argument("--session", "--usage", action="store_true", dest="session",
                           help="summarize logged MCP tool usage (no graph DB)")
            p.add_argument("--since", help="only usage rows at or after this UTC timestamp (ISO 8601)")
        p.add_argument("--min-confidence", default="heuristic", choices=["heuristic", "resolved", "exact"])
        p.add_argument("--no-paths", action="store_true")
        p.add_argument("--auto-refresh", action="store_true",
                       help="incrementally refresh stale files before answering")
        if name in OVERLAY_CMDS:
            _add_overlay(p)
        p.add_argument("--max-depth", type=int, default=30)
        p.add_argument("--gate", default="auto", help="gate scenario for live/gated split (default: the one indexed; 'none' to disable)")
        if name in ("reaches", "writers", "readers"):
            p.add_argument("--connection", help="only the table / column edges that go to this database connection "
                                                "(a dynamic name by its pattern, e.g. 'legacy_{store.id}'; docs/cli.md)")
        if name in ("reaches", "impact", "downstream"):
            p.add_argument("--platform", help="only code built for this target (windows, linux, macos, ios, android, web; see docs/platforms.md)")
        if name == "impact":
            p.add_argument("--plans-dir", help="also list external clients from the snapshot files in this directory (e.g. examples/plans)")
            p.add_argument("--compact", action="store_true", help=_COMPACT_HELP)
            p.add_argument("--exclude-pk", "--no-pk", dest="exclude_pk", action="store_true",
                           help="on a table target, omit callers that only read the primary key column")
    a = ap.parse_args(_db_args(ap, args_in))
    _maybe_auto_refresh(a)
    if a.cmd in OVERLAY_CMDS:
        _use_overlay(a, a.cmd)

    if a.cmd == "how":
        from .how import how as H, render as HR
        q = " ".join(a.question).strip()
        if not q:
            print('cg how: give a question, e.g. cg how "who writes orders.status"', file=sys.stderr)
            return 2
        res = H(q)
        print(json.dumps(res, indent=1) if a.json else HR(res))
        return 0
    if a.cmd == "status":
        from .freshness import inspect, render as render_fresh
        report = inspect(a.db, a.root)
        print(json.dumps(report, indent=2, default=str) if a.json else render_fresh(report))
        if report.get("status") == "missing":
            return 2
        return 0 if report.get("status") == "fresh" else 1
    if a.cmd == "index":
        try:
            from .indexer import index_project
        except (SyntaxError, ImportError) as ex:   # a plugin this interpreter cannot load: name it, point to doctor
            from .doctor import _describe
            print(f"cg index: cannot load the indexer on Python {sys.version.split()[0]}: {_describe(ex)}\n"
                  "run `cg doctor` for details; upgrading cg (`uv tool upgrade cg-code-graph`) usually fixes it", file=sys.stderr)
            return 2
        from .config import ConfigError, load as load_config
        from .core.jobs import set_jobs
        if getattr(a, "jobs", None) is not None:
            if a.jobs < 1:
                print("cg index: --jobs must be >= 1", file=sys.stderr)
                return 2
            set_jobs(a.jobs)
        try:
            cfg = load_config(a.root) if not a.no_apps else {}
            if getattr(a, "incremental", False) and not cfg.get("apps"):
                from .incremental import IncrementalError, update as incremental_update
                try:
                    info = incremental_update(a.root, a.db, a.name)
                except IncrementalError as ex:
                    print(f"cg index: {ex}", file=sys.stderr)
                    return 2
                print(json.dumps(info, indent=2, default=str))
                return 0
            if cfg.get("apps"):        # workspace: index each app into one combined graph
                from .apps import index_apps, render as render_apps
                if getattr(a, "profile", None) is not None:
                    import cProfile
                    from .core.timing import profile_report
                    pr = cProfile.Profile()
                    pr.enable()
                    try:
                        summary = index_apps(a.root, a.db, cfg, a.scip, python_roots=a.python_root,
                                             include_generated=a.include_generated)
                    finally:
                        pr.disable()
                    report = profile_report(pr, None)
                    dest = a.profile
                    if dest and dest != "-":
                        from pathlib import Path as _P
                        if str(dest).endswith(".prof"):
                            pr.dump_stats(dest)
                        else:
                            _P(dest).write_text(report, encoding="utf-8")
                        print(f"cg index: profile written to {dest}", file=sys.stderr)
                    print(report, file=sys.stderr)
                else:
                    summary = index_apps(a.root, a.db, cfg, a.scip, python_roots=a.python_root,
                                         include_generated=a.include_generated)
                print(json.dumps({k: v for k, v in summary.items()}, indent=2, default=str))
                print(render_apps(summary), file=sys.stderr)
                from .coverage import incomplete_lines
                fatal = False
                for app in summary.get("apps") or ():
                    for ln in incomplete_lines(app.get("incomplete"), allow=a.allow_incomplete, where=f"app {app['name']}"):
                        print(ln, file=sys.stderr)
                    fatal = fatal or bool((app.get("incomplete") or {}).get("fatal"))
                return 3 if fatal and not a.allow_incomplete else None
            if getattr(a, "profile", None) is not None:
                import cProfile
                from .core.timing import profile_report
                pr = cProfile.Profile()
                pr.enable()
                try:
                    st = index_project(a.root, a.db, a.name, a.scip, gates=a.gates, python_roots=a.python_root,
                                       include_generated=a.include_generated, ghidra=getattr(a, "ghidra", False))
                finally:
                    pr.disable()
                report = profile_report(pr, st.get("timings"))
                dest = a.profile
                if dest and dest != "-":
                    from pathlib import Path as _P
                    if str(dest).endswith(".prof"):
                        pr.dump_stats(dest)
                    else:
                        _P(dest).write_text(report, encoding="utf-8")
                    print(f"cg index: profile written to {dest}", file=sys.stderr)
                print(report, file=sys.stderr)
            else:
                st = index_project(a.root, a.db, a.name, a.scip, gates=a.gates, python_roots=a.python_root,
                                   include_generated=a.include_generated, ghidra=getattr(a, "ghidra", False))
        except ConfigError as ex:
            print(f"cg index: {ex}", file=sys.stderr)
            return 2
        print(json.dumps(st, indent=2, default=str))
        from .coverage import render_summary
        print(render_summary({"": st.get("coverage")}, db=a.db), file=sys.stderr)  # stdout stays pure JSON
        from .coverage import incomplete_lines
        inc = st.get("incomplete")
        for ln in incomplete_lines(inc, allow=a.allow_incomplete):
            print(ln, file=sys.stderr)
        # a mostly-unindexed project is an error, so `rc == 0 && nodes > 0` checks do not accept it (#239)
        return 3 if inc and inc.get("fatal") and not a.allow_incomplete else None
    if a.cmd == "doctor":
        from .doctor import render, render_ci, report
        r = report(a.root, scip=a.scip, ci=a.ci, check_updates=a.check_updates)
        if a.json:
            print(json.dumps(r, indent=2))
        elif a.ci:
            print(render_ci(r))
        else:
            print(render(r))
        broken = bool((r.get("modules") or {}).get("failed"))
        return 1 if broken or any(x.get("warning") for x in r.get("scip") or ()) else 0
    if a.cmd == "clean":
        from .core import cache as C
        try:
            pl = C.plan(a.root, all_=a.all, extractors=a.extractors, stale=a.stale, db=a.db)
        except C.CacheError as ex:
            print(f"cg clean: {ex}", file=sys.stderr)
            return 2
        old = C.legacy_root()
        if old is not None:
            print(f"note: the old cache {old} still exists ({C.human(C._size(old))}); "
                  "delete it when you no longer need it", file=sys.stderr)
        errors = [] if a.dry_run else C.execute(pl)
        if a.json:
            print(json.dumps({"root": str(pl.root), "dry_run": a.dry_run, "bytes": pl.bytes, "projects": pl.projects,
                              "removed" if not a.dry_run else "would_remove":
                                  [{"path": str(e.path), "kind": e.kind, "bytes": e.size,
                                    **({"stale": e.stale} if e.stale else {})} for e in pl.remove]
                                  + [{"path": str(x), "kind": "db", "bytes": C._size(x)} for x in pl.db_files],
                              "skipped": [{"path": str(x), "reason": r} for x, r in pl.skipped],
                              "errors": [{"path": str(x), "error": r} for x, r in errors]}, indent=2))
        else:
            verb = "would remove" if a.dry_run else "removed"
            for e in pl.remove:
                print(f"  {C.human(e.size):>9}  {e.kind:<13} {e.path}" + (f"  ({e.stale})" if e.stale else ""))
            for x in pl.db_files:
                print(f"  {C.human(C._size(x)):>9}  {'db':<13} {x}")
            for x, r in pl.skipped:
                print(f"  skipped {x} ({r})")
            for x, r in errors:
                print(f"  error {x}: {r}", file=sys.stderr)
            n = len(pl.remove) + len(pl.db_files) - len(errors)
            print(f"cg clean: {verb} {n} entr{'y' if n == 1 else 'ies'}, {C.human(pl.bytes)} (cache root {pl.root})"
                  + (f"; projects: {', '.join(pl.projects)}" if pl.projects else ""))
        return 1 if errors else 0
    if a.cmd == "setup" and a.prune:
        from .core import cache as _cache, extractors as _ex
        gone = _ex.prune(dry_run=a.dry_run, max_age_days=a.max_age_days, force_all=a.all)
        verb = "would remove" if a.dry_run else "removed"
        for pth, size in gone:
            print(f"{verb} {pth} ({_cache.human(size)})")
        kept = ', '.join(_ex.cache_dir(x).name for x in _ex.SPECS)
        age = "all non-current" if a.all else f"unused for {a.max_age_days:g} day(s) or never stamped"
        print(f"cg setup --prune: {verb} {len(gone)} extractor install(s) ({age}), "
              f"{_cache.human(sum(sz for _, sz in gone))}; kept current {kept}")
        return 0
    if a.cmd == "setup":
        from .doctor import setup, setup_ci
        langs = list(a.languages or [])
        if langs and langs[0] == "ci":
            return setup_ci(langs[1:] or None, quiet=a.quiet)
        bad = [x for x in langs if x not in ("typescript", "php", "dart", "java", "kotlin", "swift", "go", "csharp", "ci")]
        if bad:
            print(f"cg setup: unknown language {bad[0]!r} (typescript, php, dart, java, kotlin, swift, go, csharp, ci)",
                  file=sys.stderr)
            return 2
        if "ci" in langs:
            print("cg setup: put `ci` first (`cg setup ci` or `cg setup ci swift php`)", file=sys.stderr)
            return 2
        return setup(langs or None, quiet=a.quiet)
    if a.cmd == "coverage":
        from .core.store import GraphStore as _GS
        from .coverage import for_graph, render, render_summary
        if not os.path.isfile(a.db) or os.path.getsize(a.db) == 0:
            print(f"no graph at {a.db}: run `cg index` first", file=sys.stderr)
            return 2
        covs = for_graph(_GS(a.db))
        if a.json:
            print(json.dumps(covs, indent=2))
        else:
            print(render(covs, all_files=a.all_files) if a.details or a.all_files else render_summary(covs))
        return
    if a.cmd == "link":
        from .link import link, link_many, write_match_report
        if a.repo and (a.backend or a.frontend):
            print("cg link: --repo cannot be combined with --backend/--frontend", file=sys.stderr)
            return 2
        try:
            if a.repo:
                if len(a.repo) < 2:
                    print("cg link: pass at least two --repo NAME=DB[:role]", file=sys.stderr)
                    return 2
                repos = [_parse_repo(s) for s in a.repo]
                res = link_many(repos, a.db)
            elif a.backend and a.frontend:
                res = link(a.backend, a.frontend, a.db, a.backend_name, a.frontend_name)
            else:
                print("cg link: pass --backend and --frontend, or repeated --repo NAME=DB[:role]", file=sys.stderr)
                return 2
        except ValueError as ex:
            print(f"cg link: {ex}", file=sys.stderr)
            return 2
        if a.report:
            write_match_report(res, a.report)
        print(json.dumps(res["stats"], indent=2))
        for row in res["stats"].get("origin_owners") or []:
            print(f"origin owner: {row['how']}  {row['client']} {row['origin']} -> {row['owner']}", file=sys.stderr)
        return
    if a.cmd == "config":
        return config_cmd(a)
    if a.cmd == "starters":
        from .starters import for_graph, render as render_starters
        rows = for_graph(GraphStore(a.db))
        print(json.dumps(rows, indent=1) if a.json else render_starters(rows))
        return
    if a.cmd == "snippet":
        context, max_lines = a.context, a.max_lines
        compact = _compact_output(a, args_in)
        if compact and not _opt_given(args_in, "--max-lines"):
            max_lines = min(max_lines, _COMPACT_SNIPPET_LINES)
        res = Q.snippet(GraphStore(a.db), a.spec, context=context, max_lines=max_lines)
        if a.json:
            print(json.dumps(res, indent=1, default=str))
        elif compact:
            print(Q.render_snippet_compact(res))
        else:
            print(Q.render_snippet(res))
        return 0 if res.get("status") == "ok" else 1
    if a.cmd == "explore":
        from . import explore as EX
        res = EX.explore(GraphStore(a.db), a.query, budget_tokens=a.budget, max_symbols=a.max_symbols)
        print(json.dumps(res, indent=1, default=str) if a.json else EX.render_explore(res))
        return 0 if res.get("symbols") else 1
    if a.cmd == "brief":
        return brief_cmd(a)
    if a.cmd == "check":
        return check_cmd(a)
    if a.cmd == "agents":
        from . import agents as AG
        return AG.run(a.action, root=a.dir, targets=a.target, all_targets=a.all, mcp=a.mcp,
                      mcp_file=a.mcp_file, dry_run=a.dry_run, assume_yes=a.yes)
    if a.cmd == "rules":
        from . import repo_rules as RR
        return RR.run(root=a.dir, targets=a.target, all_targets=a.all, dry_run=a.dry_run)
    if a.cmd == "stats" and getattr(a, "session", False):
        from . import usage as U
        if a.since and U._parse_ts(a.since) is None:
            print(f"cg stats: --since must be an ISO 8601 timestamp, got {a.since!r}", file=sys.stderr)
            return 2
        doc = U.summarize(since=a.since)
        print(json.dumps(doc, indent=1) if a.json else U.render(doc))
        return 0
    if a.cmd in ("install", "uninstall"):
        from .mcp_install import run as run_install
        registry = bool(getattr(a, "registry", False))
        migrate = bool(getattr(a, "migrate", False))
        if (registry or migrate) and not a.project:
            a.glob = True
        return run_install(a.host, scope="global" if a.glob else "project", root=a.dir, db=a.db,
                           tools=a.tools, portable=a.portable, remove=a.cmd == "uninstall" or a.uninstall,
                           dry_run=a.dry_run, assume_yes=a.yes, registry=registry, migrate=migrate,
                           apply=bool(getattr(a, "apply", False)), graphs=getattr(a, "graphs", None),
                           rules=a.rules)
    if a.cmd == "hooks":
        from . import hooks as HK
        return HK.run(a.action, root=a.dir, db=a.db, dry_run=a.dry_run, assume_yes=a.yes,
                      with_check=a.with_check, hook_names=a.hook_names)
    if a.cmd == "refresh":
        from . import hooks as HK
        return HK.refresh(a.root, a.db, name=a.name, quiet=a.quiet)
    if a.cmd == "pack":
        context = bool(a.target or a.files or a.diff is not None or a.since
                       or a.budget is not None or a.fmt or a.auto_refresh)
        if context:
            return pack_context_cmd(a)
        from .prebuilt import pack_cmd
        return pack_cmd(a.db, a.out, a.json)
    if a.cmd == "onboard":
        return onboard_cmd(a)
    if a.cmd == "primitives":
        return primitives_cmd(a)
    if a.cmd == "overlap":
        return overlap_cmd(a)
    if a.cmd == "fetch":
        from .prebuilt import fetch_cmd
        source = a.source or a.from_
        return fetch_cmd(db=a.db, source=source, gh_repo=a.gh_repo, artifact=a.artifact,
                         release_tag=a.release_tag, release_asset=a.release_asset, auth_env=a.auth_env,
                         refresh=a.refresh, fallback_index=a.fallback_index, root=a.root, name=a.name,
                         as_json=a.json)
    if a.cmd == "watch":
        from . import watch as W
        return W.watch(a.root, a.db, name=a.name, debounce=max(0.0, a.debounce), interval=max(0.2, a.interval),
                       backend="poll" if a.poll else "auto", quiet=a.quiet,
                       out=lambda m: print(m, flush=True))      # live progress when stdout is a file or pipe
    if getattr(a, "plans_dir", None) is None and a.cmd in ("plan", "serve", "viz-plan", "impact") and getattr(a, "db", None):
        from .plans import resolve_plans_dir
        a.plans_dir = resolve_plans_dir(None, a.db)     # plans.dir of the indexed project, else <root>/plans
    if a.cmd in ("sourcemaps", "rebuild-sources"):
        return sourcemaps_cmd(a)
    if a.cmd == "detect":
        from .core.detect import detect
        print(json.dumps(detect(a.root), indent=2))
        return
    if a.cmd == "viz-export":
        from .viz.server import export_html
        try:
            print(export_html(a.db, a.out, a.mode, a.specs, a.min_confidence, a.sinks.split(",") if a.sinks else None))
        except ValueError as ex:
            print(f"cg viz-export: {ex}", file=sys.stderr)
            return 2
        return
    if a.cmd == "plan":
        return plan_cmd(a)
    if a.cmd == "viz-plan":
        from .viz.server import export_plan_html
        from .plans import PlanError, plan_symbol_hint
        try:
            print(export_plan_html(a.db, a.out, a.name, plans_root=a.plans_dir))
        except PlanError as ex:
            msg = str(ex)
            hint = plan_symbol_hint(GraphStore(a.db), a.name) if a.db else None
            print(f"plan error: {msg}" + (f"; {hint}" if hint and hint not in msg else ""), file=sys.stderr)
            return 2
        return
    if a.cmd == "parity":
        from . import parity as PA
        mapping = json.loads(open(a.map, encoding="utf-8").read()) if a.map else None
        res = PA.parity(a.db, a.against, mapping=mapping, fuzzy=not a.no_fuzzy, strip_prefixes=a.strip_prefix,
                        structure=a.structure and not a.name_only, learn=not a.no_learn, both_sides=a.both_sides)
        if a.write_map:
            with open(a.write_map, "w", encoding="utf-8") as fh:
                json.dump(PA.rename_map(res), fh, indent=1, sort_keys=True)
        print(json.dumps(res, indent=1, default=str) if a.json else PA.render(res, max_items=a.max_items))
        return
    if a.cmd == "serve":
        from .viz.server import GraphDatabaseError, serve
        try:
            serve(a.db, a.host, a.port, plans=a.plans_dir, presets=a.presets)
        except GraphDatabaseError as ex:
            print(str(ex), file=sys.stderr)
            return 1
        return
    if a.cmd == "diff-impact":
        return diff_impact_cmd(a)
    if a.cmd == "stale":
        return stale_cmd(a)
    if a.cmd == "reuse":
        return reuse_cmd(a)
    if a.cmd == "verify":
        return verify_cmd(a)
    if getattr(a, "platform", None):
        from .platforms import resolve_platform
        try:
            a.platform = resolve_platform(a.platform)
        except ValueError as ex:
            print(f"cg {a.cmd}: {ex}", file=sys.stderr)
            return 2
    if a.cmd == "stats" and not a.db:
        print("cg stats: --db is required unless --session", file=sys.stderr)
        return 2
    st = GraphStore(a.db)
    if a.cmd == "platforms":
        from . import platforms as PF
        if a.action == "summary":
            s = PF.summary(st)
            print(json.dumps(s, indent=1, default=str) if a.json else PF.render_summary(s))
            return
        tgt = None
        if a.target:
            try:
                tgt = PF.resolve_platform(a.target)
            except ValueError as ex:
                print(f"cg platforms: {ex}", file=sys.stderr)
                return 2
        res = PF.divergence(st, kind=a.kind, target=tgt)
        print(json.dumps(res, indent=1, default=str) if a.json else PF.render_divergence(res, limit=a.max_items))
        return
    if a.cmd == "resolutions":
        from .concepts import resolutions, render_resolutions
        res = resolutions(st, a.concept, within=a.within, client=not a.no_client)
        print(json.dumps(res, indent=1, default=str) if a.json else render_resolutions(res))
        return
    if a.cmd == "routes":
        from . import routes as R
        res = R.routes_report(st, writes=a.writes, reaches=a.reaches, missing=a.missing, unguarded=a.unguarded,
                              strict=a.strict, auth_pattern=a.auth_pattern, min_conf=a.min_confidence, platform=a.platform)
        if a.json:
            res["completeness"] = R.route_completeness(st)
        print(json.dumps(res, indent=1, default=str) if a.json else R.render_routes(res, st, max_items=a.max_items, paths=not a.no_paths))
        return
    if a.cmd == "channels":
        from .realtime import channels, render_channels
        res = channels(st, a.pattern, with_source=not a.no_source)
        print(json.dumps(res, indent=1, default=str) if a.json else render_channels(res))
        return
    if a.cmd == "bridges":
        from .bridges import bridges, render_bridges
        res = bridges(st, a.pattern, protocol=a.protocol, unmatched=a.unmatched)
        print(json.dumps(res, indent=1, default=str) if a.json else render_bridges(res))
        return
    if a.cmd == "external":
        from .external import check_external, external, render_check, render_external
        if a.check:
            res = check_external(st, a.pattern, protocol=a.protocol)
            print(json.dumps(res, indent=1, default=str) if a.json else render_check(res))
            return 0 if res["ok"] else 1
        res = external(st, a.pattern, protocol=a.protocol, source=a.source, tls_off=a.tls_off,
                       max_items=max(a.max_items, 200) if a.json else a.max_items, host=getattr(a, "host", None),
                       transport=getattr(a, "transport", None))
        print(json.dumps(res, indent=1, default=str) if a.json else render_external(res, max_items=a.max_items))
        if not a.json:
            from .coverage import endpoint_note
            n = endpoint_note(st)
            if n:
                print(n)
        return
    if a.cmd in ("import-traffic", "proxy-import"):
        return import_traffic_cmd(a, st)
    if a.cmd == "observed-routes":
        from .live_web import observed_report, render_observed
        res = observed_report(st)
        print(json.dumps(res, indent=1, default=str) if a.json else render_observed(res, max_items=a.max_items))
        return
    if a.cmd in ("client-flows", "dom-flows"):
        return client_flows_cmd(a, st)
    if a.cmd == "live-web":
        from .live_web import graph_root, live_web_report, render_live_web
        from .client_flows import record_flows
        root = graph_root(st)
        if root:
            record_flows(a.db, root)
            st = GraphStore(a.db)
        res = live_web_report(st, scan_root=root)
        print(json.dumps(res, indent=1, default=str) if a.json else render_live_web(res))
        return
    if a.cmd in ("dfir", "os-apis"):
        from .dfir import dfir, render_dfir
        try:
            res = dfir(st, a.category, match_dir=a.match_dir, max_items=a.max_items)
        except ValueError as ex:
            print(f"cg dfir: {ex}", file=sys.stderr)
            return 2
        print(json.dumps(res, indent=1, default=str) if a.json else render_dfir(res, max_items=a.max_items))
        return
    if a.cmd == "surface":
        return surface_cmd(a, st)
    if a.cmd == "tools":
        from .aitools import render_tools, tools
        res = tools(st, a.pattern, framework=a.framework, unmatched=a.unmatched, agent=a.agent,
                    max_items=max(a.max_items, 200) if a.json else a.max_items, graph=a.graph)
        print(json.dumps(res, indent=1, default=str) if a.json else render_tools(res, max_items=a.max_items))
        return
    if a.cmd == "protocols":
        from .protocols.view import protocols, render_protocols
        res = protocols(st, a.pattern, protocol=a.protocol, side=a.side, unmatched=a.unmatched, max_items=max(a.max_items, 200) if a.json else a.max_items,
                        listeners=a.listeners, broker=a.broker)
        print(json.dumps(res, indent=1, default=str) if a.json else render_protocols(res, max_items=a.max_items))
        return
    if a.cmd == "tests":
        if _unknown_route(st, a.spec, a.json):
            return
        res = Q.tests_covering(st, a.spec, min_conf=a.min_confidence, near_depth=a.max_depth or None,
                               unit_only=a.unit_only, exclude_roots=a.exclude_root, through_roots=a.through_roots)
        res["completeness"] = _completeness(st, res.get("targets"))
        print(json.dumps(res, indent=1, default=str) if a.json else Q.render_tests_covering(res, show_paths=not a.no_paths))
        _note(res["completeness"], a.json)
        return
    if a.cmd == "affected":
        from .affected import affected, file_changes, git_changes, render_affected, render_quiet
        paths = list(a.files or [])
        if a.stdin:
            paths += [ln.strip() for ln in sys.stdin.read().splitlines() if ln.strip()]
        if not paths and not a.base:
            print("cg affected: pass FILES, --base, or --stdin", file=sys.stderr)
            return 2
        root = a.root or (st.meta() or {}).get("root") or os.getcwd()
        try:
            changes = git_changes(root, a.base, paths or None) if a.base else file_changes(paths, root)
        except ValueError as ex:
            print(f"cg affected: {ex}", file=sys.stderr)
            return 2
        res = affected(st, changes, min_conf=a.min_confidence, near_depth=a.max_depth or None,
                       unit_only=a.unit_only, max_targets=a.max_targets, base=a.base)
        if a.json:
            res["completeness"] = _completeness(st, res.get("targets"))
            print(json.dumps(res, indent=1, default=str))
        elif a.quiet:
            quiet_out = render_quiet(res)
            if quiet_out:           # no tests: print nothing, not a blank line
                print(quiet_out)
        else:
            print(render_affected(res))
            _note(_completeness(st, res.get("targets")), False)
        return
    if a.cmd == "tests-for":
        from .tests_for import collect_changes, format_result, tests_for
        if a.diff is None and not a.since and not a.symbol and not a.files:
            print("cg tests-for: pass --diff, --since, --symbol, or --file", file=sys.stderr)
            return 2
        if a.depth is not None and a.depth < 0:
            print("cg tests-for: --depth must be 0 or more", file=sys.stderr)
            return 2
        root = a.root or (st.meta() or {}).get("root") or os.getcwd()
        try:
            changes, _label = collect_changes(root, diff=a.diff, since=a.since, files=a.files or None)
        except ValueError as ex:
            print(f"cg tests-for: {ex}", file=sys.stderr)
            return 2
        res = tests_for(st, changes=changes, symbols=a.symbol, files=None, root=root,
                        depth=a.depth, min_conf=a.min_confidence, max_targets=a.max_targets)
        fmt = "json" if a.json else a.fmt
        out = format_result(res, fmt)
        if out:
            print(out)
        return
    if a.cmd == "branches":
        from .branches import branches, format_result
        root = a.root or (st.meta() or {}).get("root") or os.getcwd()
        res = branches(st, a.spec, root=root, catch_all_only=bool(a.catch_all_only))
        fmt = "json" if a.json else a.fmt
        print(format_result(res, fmt))
        return 0 if res.get("status") == "ok" else 1
    if a.cmd == "search":
        limit = a.limit
        compact = _compact_output(a, args_in)
        if compact and not _opt_given(args_in, "--limit"):
            limit = min(limit, _COMPACT_SEARCH_LIMIT)
        res = Q.search(st, a.name, kind=a.kind, limit=limit, platform=a.platform)
        if a.json:
            from .pack import confidence_summary
            ids = [n["id"] for n in res.get("nodes") or [] if n.get("id")]
            res["confidence"] = confidence_summary(st, ids, db=a.db)
            print(json.dumps(res, indent=1, default=str))
        elif compact:
            more, note = 0, None
            if a.platform:
                if len(res["nodes"]) == limit:
                    probe = Q.search(st, a.name, kind=a.kind, limit=limit + 1, platform=a.platform)
                    if len(probe["nodes"]) > limit:
                        note = "1+ more, raise --limit"
            else:
                more = max(0, Q.search_node_total(st, a.name, a.kind) - len(res["nodes"]))
            print(Q.render_search_compact(res, more=more, more_note=note))
        else:
            print(Q.render_search(res))
        if not a.json:
            ids = [n["id"] for n in res.get("nodes") or [] if n.get("id")]
            from .coverage import completeness_for
            _note(completeness_for(st, ids) if ids else completeness_for(st, whole=True), False)
        return
    if a.cmd == "reaches":
        for spec in a.specs:
            if _unknown_route(st, spec, a.json):
                return
        res = Q.reaches(st, a.specs, min_conf=a.min_confidence, max_depth=a.max_depth, gate=None if a.gate == "none" else a.gate,
                        platform=a.platform, connection=a.connection)
        res["completeness"] = _completeness(st, [x for t in res["targets"].values() for x in t] + [i["id"] for i in res["items"]])
        print(json.dumps(res, indent=1, default=str) if a.json else Q.render_reaches(res, show_paths=not a.no_paths))
        _note(res["completeness"], a.json)
    elif a.cmd == "impact":
        if _unknown_route(st, a.spec, a.json):
            return
        res = Q.impact(st, a.spec, min_conf=a.min_confidence, platform=a.platform,
                       exclude_pk=bool(getattr(a, "exclude_pk", False)))
        if a.json:
            from .pack import confidence_summary
            ids = list(res["targets"]) + [c["id"] for c in res["callers"]]
            res["completeness"] = _completeness(st, ids)
            res["confidence"] = confidence_summary(st, ids, db=a.db)
            print(json.dumps(res, indent=1, default=str)); return
        if res.get("platform"):
            from .platforms import render_filter
            print(render_filter(res["platform"]))
            dropped = res["platform"].get("targets_not_built") or []
            if dropped and res["targets"]:
                print(f"not built for {a.platform}: {', '.join(dropped[:6])}")
            if dropped and not res["targets"]:
                msg = f"{a.spec} is not built for {a.platform}: nothing calls it there"
                if Q.divergence_lists(st, a.platform, dropped):
                    msg += (f" (`cg platforms divergence --target {a.platform}` lists references to it that would not build)")
                print(msg); return
        print(f"targets: {res['targets'][:5]}")
        if not res["targets"]:
            extra = (f" (symbols new in the PR are missing: the overlay failed: {_RUN['overlay_error']})"
                     if _RUN.get("overlay_error") else "")
            print(f"no method matches {a.spec!r}; try `search` with part of the name{extra}"); return
        for d in res.get("default_arguments") or []:
            print(f"via default argument: {d['src']} @ {d['file']}:{d['line']}")
        for line in Q.override_lines(res):
            print(line)
        if res.get("connections"):
            print(Q.connections_line(res["connections"]))
        if res.get("shares_storage"):
            print("\n".join(Q.shares_storage_lines(res["shares_storage"])))
        if not res["callers"] and not res["entry_points"]:
            print(Q.explain_no_callers(st, a.spec, res["targets"], a.min_confidence)); return
        if _compact_output(a, args_in):
            _print_impact_compact(st, a, res)
            return
        nc = res.get("callers_candidate") or 0
        print(f"callers (transitive): {len(res['callers']) - nc}" + (f" (+{nc} candidate)" if nc else ""))
        if res.get("column_callers") is not None:
            table_rows = res.get("table_callers") or []
            print(f"  table-level: {len(table_rows)}")
            caller_names = _impact_labels(table_rows, lambda c: c.get("fqn") or c["id"], lambda c: c.get("module") or c.get("kind"))
            for c, nm in zip(table_rows, caller_names):
                loc = f"  @ {c['file']}:{c['line']}" if Q.NATIVE_FILE_RE.search(c.get("file") or "") else ""
                print(f"    d={c['depth']} [{c['module'] or c['kind']}] {nm}{loc}{Q.caller_label(c)}")
            col_groups = res.get("column_callers") or {}
            print(f"  column-only: {res.get('column_only_count') or 0}")
            for col, rows in col_groups.items():
                print(f"    {col} ({len(rows)})")
                names = _impact_labels(rows, lambda c: c.get("fqn") or c["id"], lambda c: c.get("module") or c.get("kind"))
                for c, nm in zip(rows, names):
                    loc = f"  @ {c['file']}:{c['line']}" if Q.NATIVE_FILE_RE.search(c.get("file") or "") else ""
                    print(f"      d={c['depth']} [{c['module'] or c['kind']}] {nm}{loc}{Q.caller_label(c)}")
        else:
            caller_names = _impact_labels(res["callers"], lambda c: c.get("fqn") or c["id"], lambda c: c.get("module") or c.get("kind"))
            for c, nm in zip(res["callers"], caller_names):
                loc = f"  @ {c['file']}:{c['line']}" if Q.NATIVE_FILE_RE.search(c.get("file") or "") else ""
                print(f"  d={c['depth']} [{c['module'] or c['kind']}] {nm}{loc}{Q.caller_label(c)}")
        print(f"entry points: {len(res['entry_points'])}")
        entry_names = _impact_labels(res["entry_points"], lambda e: e["name"], lambda e: e.get("entry_kind"))
        for e, nm0 in zip(res["entry_points"], entry_names):
            native = Q.NATIVE_FILE_RE.search(e.get("file") or "")
            nm = f"{e.get('fqn') or e['name']}  @ {e['file']}:{e['line']}" if native else nm0
            print(f"  {e['entry_kind']:16} {nm}  conf={e['path_confidence']}{Q.CANDIDATE_LABEL if e.get('candidate') else ''}"
                  f"{Q.generated_label(e)}{Q.platform_label(e)}")
            if not a.no_paths:
                print(f"        path: {Q.fmt_path(e['path'])}")
        if any(x.get("candidate") for x in res["callers"] + res["entry_points"]):
            print(Q.CANDIDATE_NOTE)
        if a.plans_dir:
            from . import plans as P
            hits = P.snapshot_clients(st, [e["id"] for e in res["entry_points"] if e["id"].startswith("route:")], a.plans_dir)
            print(f"external clients (snapshot, not indexed): {len(hits)}")
            for h in hits:
                ev = f"{h['repo']}@{h['commit']}:{h['file']}" + (f":{h['line']}" if h.get("line") else "")
                print(f"  {h['method']} {h['path']} -> {h['route'].split(':', 1)[1]}  @ {ev}"
                      + (f"  sends {', '.join(h['sends'])}" if h["sends"] else "") + f"  [{h['snapshot']}]")
        _note(_completeness(st, list(res["targets"]) + [c["id"] for c in res["callers"]]), False)
    elif a.cmd == "lint":
        from . import lint_async as LA
        res = LA.lint(st, include_tests=a.tests, rules=a.rules.split(",") if a.rules else None)
        print(json.dumps(res, indent=1) if a.json else LA.render(res))
    elif a.cmd == "roundtrip":
        from . import roundtrip as RT
        if a.all or not a.spec:
            if not a.all:
                sys.exit("cg roundtrip: give a property `Type.prop`, or --all")
            res = RT.roundtrip_all(st, include_tests=a.tests)
            print(RT.to_json(res) if a.json else RT.render_all(res))
        else:
            res = RT.roundtrip(st, a.spec, include_tests=a.tests)
            print(RT.to_json(res) if a.json else RT.render(res))
    elif a.cmd in ("writers", "readers"):
        groups = Q.access(st, a.spec, a.cmd, a.connection)
        rows = [r for g in groups for r in g["rows"]]
        if a.json:
            amb = Q.const_ambiguity(st, groups)
            print(json.dumps({"status": "ambiguous", "spec": a.spec, "candidates": amb} if amb else rows, indent=1)); return
        shares = Q.shares_storage(st, a.spec)
        if not rows:
            msg = (Q.const_notice(st, a.spec, a.cmd, groups) or Q.setting_notice(st, a.spec, a.cmd, groups)
                   or (Q.explain_no_connection(st, a.spec, a.connection, a.cmd) if a.connection else Q.explain_no_writers(st, a.spec, a.cmd)))
            print(msg)
            if shares:
                print("\n".join(Q.shares_storage_lines(shares)))
            return
        print("\n".join(Q.render_access(groups)))
        verb = "write" if a.cmd == "writers" else "read"
        nt = sum(1 for r in rows if r.get("test"))
        print(f"{len(rows)} {verb} edges, {len({r['src'] for r in rows})} {a.cmd}" + (f" ({nt} from test code)" if nt else ""))
        if shares:
            print("\n".join(Q.shares_storage_lines(shares)))
    elif a.cmd == "siblings":
        res = Q.siblings(st, a.spec)
        print(json.dumps(res, indent=1, default=str) if a.json else Q.render_siblings(st, a.spec, res))
    elif a.cmd == "node":
        if _unknown_route(st, a.spec, a.json):
            return
        ids = list(dict.fromkeys(Q.resolve_targets(st, a.spec)))[:20]
        docs = [node_doc(st, nid) for nid in ids]
        if a.json:
            print(json.dumps(docs, indent=1, default=str))
        elif not docs:
            print(f"no node matches {a.spec!r}; try `search` with part of the name")
        else:
            print("\n\n".join(render_node(d) for d in docs))
    elif a.cmd == "path":
        p = Q.path_between(st, a.src, a.dst, min_conf=a.min_confidence, platform=a.platform)
        if a.platform:
            from .platforms import filter_info, render_filter
            print(render_filter(filter_info(st, a.platform)))
        print(Q.fmt_path(p) if p else (f"on {a.platform}: " if a.platform else "") + Q.explain_no_path(st, a.src, a.dst, a.min_confidence))
        for n in Q.path_notes(st, p) if p else []:
            print(f"note: {n}")
        if not p:
            raise SystemExit(1)  # scripts can tell "no path" apart from a path
    elif a.cmd == "downstream":
        if _unknown_route(st, a.spec, a.json):
            return
        res = Q.downstream(st, a.spec, min_conf=a.min_confidence, max_depth=a.max_depth, gate=None if a.gate == "none" else a.gate,
                           platform=a.platform)
        print(json.dumps(res, indent=1, default=str) if a.json else Q.render_downstream(res, show_paths=not a.no_paths))
    elif a.cmd == "api-calls":
        if _unknown_route(st, a.spec, a.json):
            return
        rows = Q.api_calls(st, a.spec)
        print(json.dumps(rows, indent=1, default=str) if a.json else Q.render_api_calls(rows))
        if not a.json:
            from .coverage import endpoint_note
            n = endpoint_note(st)
            if n:
                print(n)
    elif a.cmd == "stats":
        doc = stats_doc(st)
        print(json.dumps(doc, indent=1, default=str) if a.json else render_stats(st, doc))
        if not a.json:
            from .coverage import completeness_for
            _note(completeness_for(st, whole=True), False)

def _unknown_route(st, spec: str, as_json: bool) -> bool:
    miss = Q.route_failure(st, spec)
    if not miss:
        note = Q.route_declared_note(st, spec)
        if note:
            print(note, file=sys.stderr)
        return False
    if as_json:
        print(json.dumps({"error": miss["error"], "spec": miss["spec"], "suggestions": miss["suggestions"]}))
    else:
        print(miss["text"])
    raise SystemExit(1)


def node_doc(st, nid: str) -> dict:
    """One node with its attrs parsed and its outgoing / incoming edges (`cg node --json`, #75)."""
    n = dict(st.node(nid))
    try:
        n["attrs"] = json.loads(n.get("attrs") or "{}")
    except ValueError:
        pass

    def edges(col, other):
        out = []
        for e in st.q(f"SELECT kind, {other}, file, line, confidence, attrs FROM edges WHERE {col}=? ORDER BY kind, line, {other}", (nid,)):
            d = {"kind": e["kind"], other: e[other], "file": e["file"], "line": e["line"], "confidence": e["confidence"]}
            if e["attrs"] and e["attrs"] != "{}":
                d["attrs"] = json.loads(e["attrs"])
            out.append(d)
        return out
    return {"node": n, "out": edges("src", "dst"), "in": edges("dst", "src")}


def _mass_note(e: dict) -> str:
    """`  via update(validated()) keys from UpdateBookRequest::rules ∩ Book::$fillable` for a mass-assignment column write (#177)."""
    at = e.get("attrs") or {}
    if e["kind"] != "WRITES_COLUMN" or not at.get("mass_assignment"):
        return ""
    return f"  via {at.get('via')}" + (f" keys from {' ∩ '.join(at['keys_from'])}" if at.get("keys_from") else "")


def render_node(d: dict) -> str:
    """`cg node` text: the node's location, kind and attrs, then its edges; the same edge from one site (one row per
    gate scenario or accessor) is listed once with a count."""
    n, at = d["node"], d["node"].get("attrs") if isinstance(d["node"].get("attrs"), dict) else {}
    span = f"{n['file']}:{n['line']}" + (f"-{n['end_line']}" if n.get("end_line") and n["end_line"] != n["line"] else "")
    out = [f"{n['id']}  ({n['kind']}{', ' + n['lang'] if n.get('lang') else ''})",
           f"  at: {span}" if n.get("file") else "  at: (no source location)"]
    if n.get("fqn") and n["fqn"] != n.get("name"):
        out.append(f"  fqn: {n['fqn']}")
    if n.get("module"):
        out.append(f"  module: {n['module']}")
    if n.get("entry_kind"):
        out.append(f"  entry: {n['entry_kind']}")
    if "platforms" in at:
        unk = at.get("platform_unknown") or []
        ps = ", ".join(p + ("?" if p in unk else "") for p in at["platforms"]) or "none of the targets"
        out.append(f"  platforms: {ps}" + (f"  ({at['platform_expr']})" if at.get("platform_expr") else ""))
    if n.get("kind") == "i18n":
        if at.get("definitions"):
            out.append("  definitions: " + ", ".join(f"{x.get('locale') or '-'} {x['file']}:{x['line']}" for x in at["definitions"]))
        if at.get("missing_locales"):
            out.append("  missing locales: " + ", ".join(at["missing_locales"]))
        if at.get("missing"):
            out.append("  missing: referenced in code, not defined in the default locale")
        if at.get("orphaned"):
            out.append("  orphaned: defined in locale files, unreferenced in code")
        at = {k: v for k, v in at.items() if k not in (
            "definitions", "defined_in", "missing_locales", "missing", "orphaned")}
    rest = {k: v for k, v in at.items() if k not in ("platforms", "platform_unknown", "platform_expr", "platform_at", "platforms_other")}
    if rest:
        out.append("  attrs: " + ", ".join(f"{k}={v if isinstance(v, str) else json.dumps(v, default=str, ensure_ascii=False)}"
                                         for k, v in rest.items()))
    if n.get("doc"):
        out.append("  doc: " + " ".join(str(n["doc"]).split())[:200])
    for key, arrow, other in (("out", "->", "dst"), ("in", "<-", "src")):
        es = d[key]
        out.append(f"  {'outgoing' if key == 'out' else 'incoming'} ({len(es)}):" if es else f"  {'outgoing' if key == 'out' else 'incoming'}: none")
        seen: dict = {}
        for e in es:
            k = (e["kind"], e[other], e["file"], e["line"], e["confidence"], _mass_note(e))
            seen[k] = seen.get(k, 0) + 1
        for (kind, o, f, line, conf, note), c in seen.items():
            out.append(f"    {arrow} {kind} {o}  @{f}:{line} {conf}{note}" + (f"  ×{c}" if c > 1 else ""))
    return "\n".join(out)


def stats_doc(st) -> dict:
    """`cg stats --json`: one document, the index stats plus node / edge counts (#75)."""
    m = st.meta()
    nodes = {r["kind"]: r["c"] for r in st.q("SELECT kind, COUNT(*) c FROM nodes GROUP BY kind ORDER BY c DESC")}
    edges: dict = {}
    for r in st.q("SELECT kind, confidence, COUNT(*) c FROM edges GROUP BY kind, confidence ORDER BY kind, confidence"):
        edges.setdefault(r["kind"], {})[r["confidence"]] = r["c"]
    return {"project": m.get("project"), "root": m.get("root"), "indexed_at": m.get("indexed_at"),
            "nodes": sum(nodes.values()), "edges": sum(sum(v.values()) for v in edges.values()),
            "nodes_by_kind": nodes, "edges_by_kind": edges, "stats": m.get("stats")}


def render_stats(st, doc: dict) -> str:
    s = doc.get("stats") or {}
    det = s.get("detected") or {}
    out = [f"project {doc.get('project') or '?'}  root {doc.get('root') or '?'}  indexed {doc.get('indexed_at') or '?'}"
           + (f" in {s['index_seconds']} s" if s.get("index_seconds") is not None else "")]
    langs = ", ".join(det.get("languages") or {}) or ", ".join((s.get("presets") or {}).get("languages") or []) or "none"
    fws = ", ".join(sorted((s.get("presets") or {}).get("frameworks") or det.get("frameworks") or {})) or "none"
    out.append(f"languages: {langs} | frameworks: {fws} | nodes {doc['nodes']} | edges {doc['edges']}")
    from .coverage import for_graph, heuristic_fallback_line, summary_line
    for repo, cov in for_graph(st).items():
        out.append(summary_line(cov, repo or None))
        line = heuristic_fallback_line(cov)
        if line:
            out.append(line)
    out.append("nodes by kind:")
    out += [f"  {k:16} {c}" for k, c in doc["nodes_by_kind"].items()]
    out.append("edges by kind / confidence:")
    out += [f"  {k:22} {conf:10} {c}" for k, v in doc["edges_by_kind"].items() for conf, c in v.items()]
    out.append("full index stats (plugins, presets, platforms, coverage): cg stats --json")
    return "\n".join(out)


def _completeness(st, ids) -> dict:
    from .coverage import completeness_for
    return completeness_for(st, ids or [])


def _note(comp: dict, as_json: bool) -> None:
    """The scoped `coverage note:` line after a partial text answer (nothing for complete answers or --json)."""
    from .coverage import answer_note
    if not as_json and not comp.get("complete"):
        n = answer_note(comp)
        if n:
            print(n)


def stale_cmd(a) -> int:
    """`cg stale`: exit 0, or 2 for a missing DB, a checkout without git history or a bad --older-than."""
    from . import stale as S
    from .verify import find_db
    db = a.db or find_db(a.root)
    if not db or not os.path.isfile(db) or os.path.getsize(db) == 0:
        print(f"cg stale: no graph at {db or 'out/graph.db'}: run `cg index` (or `cg link`) first, or give --db", file=sys.stderr)
        return 2
    st = GraphStore(db)
    from .overlay import default_root
    root = a.root or default_root((st.meta() or {}).get("root"))
    if (st.meta() or {}).get("repos") and not a.root:
        root = os.getcwd()
    try:
        res = S.stale(st, db, root, older_than=a.older_than, kinds=a.kind, limit=max(0, a.limit), head=a.head)
    except (S.StaleError, ValueError) as ex:
        print(f"cg stale: {ex}", file=sys.stderr)
        return 2
    print(S.to_json(res) if a.json else S.render(res, md=a.md))
    return 0


def check_cmd(a) -> int:
    """`cg check`: exit 0 clean, 1 blocking findings, 2 missing DB / usage error."""
    from . import check as C
    diff_mode = a.diff is not None or bool(a.since)
    if diff_mode:
        from . import check_diff as D
        if a.new_only or a.all:
            print("cg check: --new-only / --all apply to the default gate; use --fail-on with --diff / --since",
                  file=sys.stderr)
            return 2
        fmt = "json" if a.json and not a.fmt else (a.fmt or ("json" if a.json else "text"))
        try:
            res = D.run(a.db, root=a.root, diff=a.diff, since=a.since, fail_on=a.fail_on or "error",
                        auto_refresh=bool(a.auto_refresh), scope=a.scope)
        except D.DiffCheckError as ex:
            print(f"cg check: {ex}", file=sys.stderr)
            return 2
        if fmt == "json":
            print(D.to_json(res))
        elif fmt == "sarif":
            print(json.dumps(D.to_sarif(res), indent=1))
        else:
            print(D.render(res))
        return res["exit_code"]
    if a.new_only and a.all:
        print("cg check: --new-only and --all cannot be used together", file=sys.stderr)
        return 2
    try:
        res = C.run(a.db, root=a.root, base=a.base, head=a.head, scope=a.scope,
                    new_only=a.new_only, include_all=a.all)
    except C.CheckError as ex:
        print(f"cg check: {ex}", file=sys.stderr)
        return 2
    if a.fmt == "sarif":
        print("cg check: --format sarif needs --diff or --since", file=sys.stderr)
        return 2
    print(C.to_json(res) if a.json or a.fmt == "json" else C.render(res))
    return res["exit_code"]


def onboard_cmd(a) -> int:
    """`cg onboard`: compact repo orientation. Exit 0, 2 on missing DB / usage."""
    from .onboard import DEFAULT_BUDGET, format_result, onboard
    if not a.db or not os.path.isfile(a.db):
        print("cg onboard: no graph found: give --db", file=sys.stderr)
        return 2
    if a.auto_refresh:
        try:
            _maybe_auto_refresh(a)
        except Exception:  # noqa: BLE001
            pass
    st = GraphStore(a.db)
    try:
        root = a.root or (st.meta() or {}).get("root")
        try:
            res = onboard(st, budget=a.budget if a.budget is not None else DEFAULT_BUDGET,
                          root=root, db=a.db,
                          fmt="json" if a.json or a.fmt == "json" else (a.fmt or "markdown"))
        except ValueError as ex:
            print(f"cg onboard: {ex}", file=sys.stderr)
            return 2
        fmt = "json" if a.json or a.fmt == "json" else (a.fmt or "markdown")
        text = format_result(res, fmt)
        if a.output:
            from pathlib import Path
            Path(a.output).write_text(text + ("" if text.endswith("\n") else "\n"), encoding="utf-8")
        print(text)
        return 0
    finally:
        st.db.close()


def overlap_cmd(a) -> int:
    """`cg overlap`: symbol-level branch overlap. Exit 0, 2 on missing DB / usage."""
    from .overlap import format_result, overlap
    from .verify import find_db
    db = a.db or find_db(a.root)
    if not db or not os.path.isfile(db):
        print("cg overlap: no graph found: give --db", file=sys.stderr)
        return 2
    if not a.branches and not a.all and not a.pattern:
        print("cg overlap: pass branch names, --all, or --pattern", file=sys.stderr)
        return 2
    st = GraphStore(db)
    try:
        try:
            root = a.root or (st.meta() or {}).get("root") or os.getcwd()
            res = overlap(
                st, root=root, branches=list(a.branches or []), base=a.base,
                all_branches=bool(a.all), pattern=a.pattern)
        except ValueError as ex:
            print(f"cg overlap: {ex}", file=sys.stderr)
            return 2
        fmt = "json" if a.json or a.fmt == "json" else (a.fmt or "text")
        print(format_result(res, fmt))
        return 0
    finally:
        st.db.close()


def primitives_cmd(a) -> int:
    """`cg primitives`: ranked shared helpers. Exit 0, 2 on missing DB / usage."""
    from .primitives import DEFAULT_LIMIT, DEFAULT_MIN_CALLERS, discover, format_result
    from .verify import find_db
    db = a.db or find_db(a.root)
    if not db or not os.path.isfile(db):
        print("cg primitives: no graph found: give --db", file=sys.stderr)
        return 2
    if a.auto_refresh:
        try:
            _maybe_auto_refresh(a)
        except Exception:  # noqa: BLE001
            pass
    st = GraphStore(db)
    try:
        try:
            root = a.root or (st.meta() or {}).get("root")
            res = discover(
                st, path=a.path, kind=a.kind, category=a.category, query=a.query,
                limit=a.limit if a.limit is not None else DEFAULT_LIMIT,
                min_callers=a.min_callers if a.min_callers is not None else DEFAULT_MIN_CALLERS,
                root=root)
        except ValueError as ex:
            print(f"cg primitives: {ex}", file=sys.stderr)
            return 2
        fmt = "json" if a.json or a.fmt == "json" else (a.fmt or "text")
        print(format_result(res, fmt))
        return 0
    finally:
        st.db.close()


def pack_context_cmd(a) -> int:
    """`cg pack <target>` / `--file` / `--diff`: token-budgeted context. Exit 0, 1 on a miss, 2 on usage."""
    from .pack import DEFAULT_BUDGET, format_result, pack
    if not a.target and not a.files and a.diff is None and not a.since:
        print("cg pack: pass a target, --file, --diff, or --since", file=sys.stderr)
        return 2
    if not a.db or not os.path.isfile(a.db):
        print("cg pack: no graph found: give --db", file=sys.stderr)
        return 2
    if a.auto_refresh:
        a.cmd = "pack-context"          # reuse the query auto-refresh path
        try:
            _maybe_auto_refresh(a)
        finally:
            a.cmd = "pack"
    st = GraphStore(a.db)
    try:
        root = a.root or (st.meta() or {}).get("root") or os.getcwd()
        try:
            res = pack(st, target=a.target, files=a.files or None, diff=a.diff, since=a.since,
                       budget=a.budget if a.budget is not None else DEFAULT_BUDGET, root=root)
        except ValueError as ex:
            print(f"cg pack: {ex}", file=sys.stderr)
            return 2
        fmt = "json" if a.json or a.fmt == "json" else (a.fmt or "markdown")
        print(format_result(res, fmt))
        if res.get("unresolved") and not res.get("seeds"):
            return 1
        return 0
    finally:
        st.db.close()


def brief_cmd(a) -> int:
    """`cg brief`: exit 0 (also with no match), 2 for bad input."""
    from . import brief as B
    from .verify import find_db
    db = a.db or find_db(a.root)
    if not db or not os.path.isfile(db):
        print("cg brief: no graph found: give --db", file=sys.stderr)
        return 2
    task = (a.task or "").strip()
    if not task and not a.files and not a.symbols:
        print("cg brief: give a task description (cg brief \"place an order\") or --files / --symbols", file=sys.stderr)
        return 2
    st = GraphStore(db)
    try:
        res = B.brief(st, task, files=a.files, symbols=a.symbols, max_lines=a.max_lines,
                      include_snippets=a.snippets, root=a.root)
    except ValueError as ex:
        print(f"cg brief: {ex}", file=sys.stderr)
        return 2
    print(B.to_json(res) if a.json else B.render(res))
    if not a.json:
        ids = [s["id"] for s in res.get("starting_points") or [] if s.get("id")]
        from .coverage import completeness_for
        _note(completeness_for(st, ids) if ids else completeness_for(st, whole=True), False)
    return 0


def reuse_cmd(a) -> int:
    """`cg reuse`: exit 0 (also with no match), 2 for bad input."""
    from . import reuse as R
    from .verify import find_db
    db = a.db or find_db(a.root)
    if not db or not os.path.isfile(db):
        print("cg reuse: no graph found: give --db", file=sys.stderr)
        return 2
    text = " ".join(a.text or []).strip()
    if not text and not a.like:
        print("cg reuse: give the intent text (cg reuse \"date range picker\") or --like FILE|Symbol", file=sys.stderr)
        return 2
    st = GraphStore(db)
    try:
        res = (R.similar(st, a.like, limit=a.limit, root=a.root) if a.like
               else R.reuse(st, text, limit=a.limit, kinds=a.kind, root=a.root))
    except ValueError as ex:
        print(f"cg reuse: {ex}", file=sys.stderr)
        return 2
    print(json.dumps(res, indent=1, default=str) if a.json else R.render(res))
    return 0


def verify_cmd(a) -> int:
    """`cg verify`: exit 0 when every item is done (or untested / unclear) and nothing changed outside `scope:`; 1 for a
    missing / violated item or scope creep; 2 for bad input (no plan block, no graph, gh failure)."""
    from . import verify as V
    from .config import ConfigError, load as load_config
    limit = a.siblings_limit
    if limit is None:
        try:
            limit = ((load_config(a.root or os.getcwd()) or {}).get("diff_impact") or {}).get("siblings_limit")
        except ConfigError as ex:
            print(f"cg verify: {ex}", file=sys.stderr)
            return 2
    try:
        res = V.run(a.db, a.issue, a.pr, root=a.root, base=a.base, use_overlay=not a.no_overlay, draft_mode=a.draft,
                    warn=lambda m: print(f"cg verify: {m}", file=sys.stderr), strict=a.strict,
                    all_changes=a.all_changes, siblings_limit=limit, new_only=a.new_only, pr_head=a.pr_head)
    except (V.VerifyError, ValueError) as ex:
        print(f"cg verify: {ex}", file=sys.stderr)
        return 2
    if res["mode"] == "draft":
        print(json.dumps(res, indent=1) if a.json else res["block"])
        if not res["lines"]:
            print("cg verify --draft: nothing in the issue resolved to the graph. Name symbols in backticks "
                  "(`Class::method`, `ClassName`), give file refs (app/Foo.php:120-140) or column / config names, "
                  "or check that --db is the graph of this repo", file=sys.stderr)
            return 2
        return 0
    if a.json:
        print(json.dumps(res, indent=1, default=str))
    else:
        print(V.render_md(res, full=a.full) if a.md else V.render_text(res, full=a.full))
    return 0 if res["ok"] else 1


def diff_impact_cmd(a) -> int:
    """`cg diff-impact`: exit 0, or 2 for a missing DB, a bad revision or an invalid .cg.yaml."""
    from . import diff_impact as DI
    from .config import ConfigError, load as load_config
    for label, path in (("--db", a.db), ("--clients", a.clients)):
        if path and (not os.path.isfile(path) or os.path.getsize(path) == 0):
            print(f"cg diff-impact: no graph at {path} ({label}): run `cg index` (or `cg link`) first", file=sys.stderr)
            return 2
    if a.depth < 1:
        print("cg diff-impact: --depth must be 1 or more", file=sys.stderr)
        return 2
    st = GraphStore(a.db)
    from .overlay import default_root
    root = a.root or default_root((st.meta() or {}).get("root"))
    if not os.path.isdir(root):
        root = os.getcwd()
    try:
        dicfg = (load_config(root) or {}).get("diff_impact") or {}
    except ConfigError as ex:
        print(f"cg diff-impact: {ex}", file=sys.stderr)
        return 2
    deep = dicfg.get("deep_paths") or []
    siblings = a.siblings if a.siblings is not None else bool(dicfg.get("siblings"))
    sib_limit = a.siblings_limit if a.siblings_limit is not None else dicfg.get("siblings_limit")
    ov_info, query_st = None, st
    if a.overlay or os.environ.get("CG_OVERLAY") == "1":
        from .overlay import OverlayError, build
        try:
            ov_info = build(a.db, root, a.head)
            query_st = GraphStore(ov_info["db"])
        except OverlayError as ex:
            print(f"cg diff-impact: overlay failed ({ex}); showing results without it", file=sys.stderr)
            ov_info = None
    try:
        res = DI.diff_impact(query_st, a.db, root, a.base, a.head, depth=a.depth, limit=a.limit, deep_paths=deep,
                             tests=not a.no_tests, clients=GraphStore(a.clients) if a.clients else None,
                             min_conf=a.min_confidence, phpunit=a.phpunit, overlay=ov_info,
                             main_st=st if ov_info else None, siblings=siblings,
                             siblings_limit=sib_limit,
                             duplicates=a.duplicates if a.duplicates is not None else dicfg.get("duplicates", True),
                             new_only=a.new_only)
    except ValueError as ex:
        print(f"cg diff-impact: {ex}", file=sys.stderr)
        return 2
    if a.json:
        print(DI.to_json(res))
    elif a.phpunit and a.no_tests:      # the command line only, for scripts: $(cg diff-impact ... --phpunit --no-tests)
        print(res["phpunit_command"])
    else:
        print(DI.render(res))
    return 0


def sourcemaps_cmd(a) -> int:
    from .sourcemaps import SourceMapError, mark_minified_nodes, rebuild, render_rebuild
    maps = {}
    for spec in a.maps or []:
        if "=" not in spec:
            print(f"cg sourcemaps: --map {spec!r} must be BUNDLE=MAP", file=sys.stderr)
            return 2
        b, m = spec.split("=", 1)
        maps[b] = m
    try:
        manifest = rebuild(a.inputs, a.out, include_vendor=a.include_vendor, fetch=a.fetch,
                           max_bytes=a.max_bytes, maps=maps)
    except SourceMapError as ex:
        print(f"cg sourcemaps: {ex}", file=sys.stderr)
        return 2
    if a.index:
        if not a.db:
            print("cg sourcemaps: --index needs --db", file=sys.stderr)
            return 2
        from .indexer import index_project
        from .client_flows import record_flows
        index_project(a.out, a.db, os.path.basename(os.path.abspath(a.out)))
        mark_minified_nodes(a.db, manifest.get("minified") or [])
        record_flows(a.db, a.out)
    print(json.dumps(manifest, indent=1, default=str) if a.json else render_rebuild(manifest))
    return 0


def import_traffic_cmd(a, st) -> int:
    from .live_web import import_into_db, link_observed, render_observed
    from .proxy_traffic import TrafficError
    try:
        res = import_into_db(a.db, a.export, source=a.source, caido_api=a.caido_api)
        report = link_observed(GraphStore(a.db))
    except (TrafficError, ValueError) as ex:
        print(f"cg import-traffic: {ex}", file=sys.stderr)
        return 2
    if a.json:
        print(json.dumps({"import": {"source": res["source"], "requests": res["requests"],
                                     "routes": res["routes"]}, "link": report}, indent=1, default=str))
    else:
        print(f"imported {res['requests']} requests -> {len(res['routes'])} observed routes (source {res['source']})")
        print(render_observed(report))
    return 0


def client_flows_cmd(a, st) -> int:
    from .client_flows import client_flows, record_flows, render_flows
    from .live_web import graph_root
    root = graph_root(st)
    if a.scan or not st.q("SELECT 1 FROM nodes WHERE kind='client_source' LIMIT 1"):
        if root:
            record_flows(a.db, root)
            st = GraphStore(a.db)
    res = client_flows(st, category=None if a.category == "all" else a.category, scan_root=root)
    print(json.dumps(res, indent=1, default=str) if a.json else render_flows(res, max_items=a.max_items))
    return 0


def surface_cmd(a, st) -> int:
    """`cg surface`: exit 0, or 1 when a --fail-on finding remains after ignores; 2 for a bad finding name."""
    from . import surface as S
    fail_on = [x.strip() for x in a.fail_on.split(",") if x.strip()] if a.fail_on else []
    try:
        res = S.surface(st, inbound=a.inbound, outbound=a.outbound, protocol=a.protocol, finding=a.finding,
                        min_confidence=a.min_confidence, fail_on=fail_on, max_items=a.max_items, strict=a.strict,
                        show_ignored=a.show_ignored)
    except ValueError as ex:
        print(f"cg surface: {ex}", file=sys.stderr)
        return 2
    if a.format == "json":
        print(S.to_json(res))
    elif a.format == "sarif":
        print(json.dumps(S.to_sarif(res), indent=1))
    else:
        print(S.render_surface(res, max_items=a.max_items))
    return 1 if res["failed"] else 0


def config_cmd(a) -> int:
    from .config import ConfigError, effective, find, load_file, render_effective, unknown_key_warnings
    if a.action == "validate":
        path = a.root if os.path.isfile(a.root) else find(a.root)
        if path is None:
            print(f"no .cg.yaml / .cg.yml / .codegraph.toml in {a.root}: nothing to validate (the file is optional)")
            return 0
        try:
            cfg = load_file(path)
        except ConfigError as ex:
            print(f"invalid: {ex}", file=sys.stderr)
            return 2
        keys = [k for k in cfg if k not in ("file", "ignored_keys")]
        print(f"ok: {path} ({', '.join(keys) or 'no keys'})")
        for w in unknown_key_warnings(cfg):
            print(f"warning: {w}")
        return 0
    try:
        eff = effective(a.root, a.python_root, a.gates, a.auth_pattern, a.plans_dir, a.presets, a.include_generated)
    except ConfigError as ex:
        print(f"cg config: {ex}", file=sys.stderr)
        return 2
    print(json.dumps(eff, indent=1, default=str) if a.json else render_effective(eff))
    return 0


def plan_cmd(a) -> int:
    from . import plans as P
    if a.action == "list":
        rows = P.list_plans(a.plans_dir)
        if a.json:
            print(json.dumps(rows, indent=1)); return 0
        for r in rows:
            if r.get("error"):
                print(f"{r['name']}: ERROR {r['error']}"); continue
            c = r["counts"]
            print(f"{r['name']} [{r['status']}] {r['title']}  (+{c['add_nodes']} nodes, ~{c['modify']} modified, +{c['add_edges']} edges, "
                  f"{c['forbid']} forbidden, {c['require']} required; schema errors {r['schema_errors']})  {r['file']}")
        return 0
    if not a.name:
        raise SystemExit("plan name (or path) required")
    try:
        plan = P.load_plan(a.name, a.plans_dir)
    except P.PlanError as ex:
        msg = str(ex)
        hint = None
        if a.db:
            hint = P.plan_symbol_hint(GraphStore(a.db), a.name)
        print(f"plan error: {msg}" + (f"; {hint}" if hint and hint not in msg else ""), file=sys.stderr)
        return 2
    if a.action == "load":
        if a.json:
            print(json.dumps({k: v for k, v in plan.items() if not k.startswith("_") or k == "_schema_errors"}, indent=1, default=str))
        else:
            print(P.render_load(plan))
        return 0
    if not a.db:
        raise SystemExit("--db required")
    st = GraphStore(a.db)
    if a.action == "validate":
        v = P.validate(st, plan)
        print(json.dumps(v, indent=1, default=str) if a.json else P.render_validate(v))
        return 0 if v["ok"] else 1
    if a.action == "baseline":
        b = P.make_baseline(st, plan)
        P.baseline_path(plan).write_text(json.dumps(b, indent=1) + "\n")
        print(f"baseline for {len(b['targets'])} modified targets -> {P.baseline_path(plan)}")
        return 0
    res = P.check(st, plan, verify=a.verify, baseline=P.load_baseline(plan) if a.verify else None)
    if a.json:
        txt = json.dumps(res, indent=1, default=str)
    elif a.summary:
        txt = P.render_check_summary(res, max_items=a.max_items if a.max_items != 60 else 5)
    else:
        txt = P.render_check(res, max_items=a.max_items)
    print(txt)
    if a.out:
        from pathlib import Path
        Path(a.out).write_text(txt + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
