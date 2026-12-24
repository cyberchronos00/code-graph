"""Self-explaining MCP tools: a "Use when ..." head and one example call per tool, argument aliases agents guess
(symbol / method / name / target, file / path), light coercion (a string where a list is expected), and readable
hints instead of bare validation errors: the correct tool and arguments plus close candidates."""
from __future__ import annotations

import difflib
import re

# tool -> (when to use it and how it differs from its neighbours, one real example call)
HEADS: dict[str, tuple[str, str]] = {
    "repos": ("Use to see which repos a shared multi-repo server can query and whether their graphs are fresh "
               "(graph commit vs checkout HEAD, and age). Pass `repo` to other tools to choose one.", 'repos()'),
    "how": ("Use when you do not know which cg tool fits a question: maps a plain question to the exact tool and "
            "arguments (top 1-3).", 'how(question="who writes orders.status?")'),
    "brief": ("Use first, at the start of an unfamiliar task, before grep or reading whole files: a budgeted "
              "starting-scope pack (starting points, connections, reuse, tests, snippets). explore answers "
              "\"how does X work\"; brief is the edit-ready pack.",
              'brief(task="place an order")'),
    "onboard": ("Use first on an unfamiliar repository, before grep or prose docs: a compact architectural map "
                "(stack, modules, entrypoints, hubs, tests) inside a token budget. brief starts from a task; "
                "explore answers how something works.",
                'onboard(budget=1200)'),
    "pack": ("Use when you already know the symbol, file or diff you are about to edit: one token-budgeted "
             "context slice (definition, 1-hop signatures, tests) with coverage confidence. brief starts from "
             "a task description; snippet reads one body.",
             'pack(target="OrderService::place", budget=4000)'),
    "primitives": ("Use BEFORE writing a helper, wrapper, UI component, store or base class: ranked shared "
                   "abstractions already reused across files. reuse matches a description; primitives lists "
                   "what the repo already treats as shared. Filter with path, kind, category or query.",
                   'primitives(path="app", category="http_api")'),
    "overlap": ("Use before merging parallel branches: symbol-level collisions git will not see. Direct "
                "means the same function / class / route / type; 1-hop is a caller, callee or shared "
                "route / event / type consumer; same-file edits on unrelated symbols stay separate. "
                "diff_impact is one diff; overlap compares two or more branches.",
                'overlap(branches=["feat-a", "feat-b"], base="main")'),
    "check": ("Use last, at the end of a task and before opening a PR: one pass/fail gate of what the diff "
              "changed, what it affects, and new findings versus already on base. Pass diff or since for the "
              "structural gate (unupdated callers, dangling exports, contracts, cycles, boundaries, untested "
              "changes, new enum cases hitting a catch-all). verify checks a cg-plan; diff_impact lists review scope.",
              'check(diff="", fail_on="error")'),
    "explore": ("Use first for a broad question (\"how does X work\"): source, entry points, call paths and blast "
                "radius in one call. For one known symbol use node / impact instead.", 'explore(query="refund flow")'),
    "search": ("Use to find a symbol's id or file when you only know part of its name (instead of grep). For one "
               "symbol's details use node; for its source use snippet.", 'search(name="OrderService", kind="class")'),
    "node": ("Use to inspect one symbol without reading its file: kind, file:line, doc, edge counts. search finds "
             "candidates; snippet prints the source.", 'node(id_or_symbol="OrderService::place")'),
    "snippet": ("Use instead of opening a whole file: the source of one symbol with line numbers. node gives "
                "metadata only.", 'snippet(id_or_symbol="OrderService::place", context=2)'),
    "callers": ("Use for \"who calls X\" one level up (direct callers). impact walks all the way to entry points; "
                "reaches also covers tables, columns and env keys.", 'callers(symbol="OrderService::place")'),
    "impact": ("Use before editing a function: everything that calls it, transitively, up to routes / commands / "
               "jobs. callers is one level only; reaches starts from data (tables, columns, env).",
               'impact(method="OrderService::place", compact=true)'),
    "reaches": ("Use before changing data or config: everything that depends on a table, column, connection, env "
                "key or symbol, grouped by entry kind. impact is the same walk for one method.",
                'reaches(targets=["orders.status"])'),
    "downstream": ("Use for what X ends up calling or reading (forward: page -> routes -> tables). impact / "
                   "reaches go backwards.", 'downstream(target="page:/orders")'),
    "path": ("Use for \"how does A reach B\": the shortest forward chain between two nodes.",
             'path(source="page:/reports", target="orders.total")'),
    "siblings": ("Use when fixing one code path to find parallel ones that often need the same fix (same parent, "
                 "same method elsewhere, same columns). diff_impact lists unchanged siblings of a whole diff.",
                 'siblings(symbol="DailyReport::currency")'),
    "readers": ("Use for who reads a table, column, stored property or constant. writers is the write side.",
                'readers(prop="orders.status")'),
    "writers": ("Use for who writes a table, column or stored property. readers is the read side.",
                'writers(table="orders.status")'),
    "tests_covering": ("Use for which tests exercise a symbol, route or table (direct and transitive). affected "
                       "starts from changed files instead.", 'tests_covering(target="OrderService::place")'),
    "affected": ("Use with a list of changed files (or a git base): the tests and entry points they reach. For a "
                 "review of a whole diff with callers and siblings use diff_impact. tests_for adds runner-ready "
                 "commands and uncovered symbols.",
                 'affected(files=["app/Services/OrderService.php"])'),
    "tests_for": ("Use to pick the tests to run for a diff, a --since SHA, or named symbols / files: covering "
                  "tests, why each matched, runner-ready commands, and production symbols with no test.",
                  'tests_for(diff="main..HEAD", format="runner")'),
    "branches": ("Use before adding an enum case or union variant: every switch / when / match site, the cases "
                 "it handles explicitly, the declared cases it misses, and whether a default / else / _ catch-all "
                 "is present. check(diff=...) flags a new case that falls into those catch-alls.",
                 'branches(symbol="OrderStatus")'),
    "diff_impact": ("Use to review what a PR / diff affects: changed symbols, callers, callees, tests, siblings not "
                    "changed and possible duplicates. affected only lists tests and entry points.",
                    'diff_impact(base="origin/main", siblings=true)'),
    "verify": ("Use when a PR is ready for review: checks its issue's cg-plan block against the change. diff_impact "
               "lists scope without a plan.", 'verify(issue="123", strict=true)'),
    "stale": ("Use to find old code that may have been left behind: the oldest code, by last real change (git blame), labelled likely stable / likely left behind / "
              "likely unused. Candidates to check, not to delete.", 'stale(older_than="6m")'),
    "reuse": ("Use BEFORE writing a new component, composable, service or helper: existing code that already does "
              "it. search matches names only.", 'reuse(text="employee avatar with name")'),
    "routes": ("Use for route, auth and middleware questions: routes with guards; filters for routes that write a "
               "table or miss a guard. api_calls is the frontend side.", 'routes(unguarded=true)'),
    "api_calls": ("Use for frontend -> backend HTTP calls with their call sites and matched routes. routes lists "
                  "the backend side.", 'api_calls(filter="unmatched")'),
    "observed_routes": ("Use after importing a proxy export: observed routes linked to frontend call sites, "
                        "plus observed-but-unlinked routes and unobserved client calls. Authorized testing only.",
                        'observed_routes()'),
    "client_flows": ("Use for client-side source-to-sink paths (DOM XSS, open redirect, tainted fetch), "
                     "each labelled exact / resolved / heuristic.",
                     'client_flows(category="dom-xss")'),
    "live_web": ("Use for the live-web report: observed vs linked vs unlinked routes and source-to-sink paths. "
                 "Authorized testing only; the importer never sends traffic.",
                 'live_web()'),
    "resolutions": ("Use to list every place a concept (timezone, currency, locale) is resolved and how; spots "
                    "places that resolve it differently.", 'resolutions(concept="currency")'),
    "roundtrip": ("Use when a stored property may be lost through a transform (rounding, truncation) on the way "
                  "back.", 'roundtrip(prop="Order.total")'),
    "lint_async_state": ("Use to find stale async results written to shared state (frontend races).",
                         'lint_async_state(rules="stale-async-result")'),
    "channels": ("Use for broadcast / realtime channels and who subscribes. protocol_links covers every protocol.",
                 'channels(pattern="orders.*")'),
    "bridges": ("Use for web <-> native bridge calls (Capacitor, WebView, React Native modules).",
                'bridges(unmatched=true)'),
    "protocol_links": ("Use for every protocol endpoint in one view (HTTP, websocket, GraphQL, gRPC, queues) and "
                       "which side lacks a partner.", 'protocol_links(protocol="http", unmatched=true)'),
    "external_systems": ("Use for the outside systems the code connects to (databases, caches, brokers, mail, "
                         "DNS, SNMP, syslog, StatsD, OTLP).",
                         'external_systems(protocol="redis")'),
    "attack_surface": ("Use for security review: findings plus inbound / outbound surface.",
                       'attack_surface(inbound=true)'),
    "llm_tools": ("Use for LLM tools / MCP primitives the code offers to a model.", 'llm_tools(pattern="search")'),
    "doctor": ("Use when indexing looks incomplete: what this cg install can index and what to install.",
               'doctor()'),
    "coverage": ("Use when cg finds nothing or you need to know whether a file is indexed.",
                 'coverage(path="app/Services")'),
    "starters": ("Use when you do not know where to start: ready-made queries for this graph.", 'starters()'),
    "stats": ("Use for index metadata and node / edge counts.", 'stats()'),
    "status": ("Use to see whether the graph matches the working tree: indexed git HEAD, dirty files, freshness.",
               'status()'),
    "platforms": ("Use to list platform targets and platform-specific code.", 'platforms()'),
    "platform_divergence": ("Use when per-platform implementations may differ.",
                            'platform_divergence(kind="variants")'),
    "plan_list": ("Use to list planned-change files (plans/*.yaml).", 'plan_list()'),
    "plan_load": ("Use to show one plan's planned nodes, edges and forbidden paths.", 'plan_load(name="paging")'),
    "plan_validate": ("Use to check a plan's schema and that its nodes resolve.", 'plan_validate(name="paging")'),
    "plan_check": ("Use to check a plan against the real graph (before or after implementing). verify checks an "
                   "issue's cg-plan block instead.", 'plan_check(name="paging", verify=true)'),
    "plan_baseline": ("Use before implementing a plan: fingerprints its targets for plan_check(verify=true).",
                      'plan_baseline(name="paging")'),
    "index": ("Use after editing so later answers see the change: re-index.", 'index()'),
    "graphs": ("Use when unsure which graph a question belongs to.", 'graphs()'),
}

# argument names agents guess for the same thing
SUBJECT = ("symbol", "method", "name", "target", "id", "id_or_symbol", "spec", "query", "task", "prop", "table", "column",
           "text", "concept", "question")
FILEISH = ("file", "path", "files", "paths")
# pack takes `file` as a string; do not remap it onto a list-valued `files` of another tool.


def describe(name: str, doc: str) -> str:
    """The MCP description: the head, the docstring (without a duplicate leading "Use ..." sentence), an example."""
    head = HEADS.get(name)
    doc = (doc or "").strip()
    if not head:
        return doc
    use, ex = head
    if doc.startswith("Use "):
        doc = re.sub(r"^Use [^.]*?\.\s*", "", doc, count=1, flags=re.S)
    return f"{use}\n{doc}\nExample: {ex}".strip()


def remap(params: dict, args: dict) -> tuple[dict, list[str]]:
    """Rename guessed argument names to the tool's own (e.g. symbol -> id_or_symbol, path -> files) and coerce a
    string to a list / an int / a bool where the tool expects one. params: name -> annotation text. Returns the new
    arguments and notes on what was changed."""
    args = dict(args or {})
    notes = []
    own_subject = [p for p in params if p in SUBJECT]
    own_file = [p for p in params if p in FILEISH]
    for k in list(args):
        if k in params:
            continue
        group = own_subject if k in SUBJECT else own_file if k in FILEISH else None
        if group:
            dst = next((p for p in group if p not in args), None)
            if dst:
                args[dst] = args.pop(k)
                notes.append(f"`{k}` read as `{dst}`")
    for k, v in list(args.items()):
        ann = params.get(k, "")
        if isinstance(v, str) and "list" in ann and "str" in ann.split("list", 1)[1][:8]:
            args[k] = [x.strip() for x in v.split(",") if x.strip()] if "," in v else [v]
        elif isinstance(v, str) and re.fullmatch(r"-?\d+", v.strip()) and ann.startswith("int"):
            args[k] = int(v)
        elif isinstance(v, str) and ann.startswith("bool") and v.strip().lower() in ("true", "false", "1", "0", "yes", "no"):
            args[k] = v.strip().lower() in ("true", "1", "yes")
        elif isinstance(v, list) and ann.startswith("str") and len(v) == 1 and isinstance(v[0], str):
            args[k] = v[0]
    return args, notes


def usage(name: str, params: dict, required: list[str]) -> str:
    sig = ", ".join(f"{p}{'' if p in required else '?'}" for p in params)
    ex = HEADS.get(name, ("", ""))[1]
    return f"{name}({sig})" + (f"; example: {ex}" if ex else "")


def bad_args_hint(name: str, params: dict, required: list[str], args: dict, error: str) -> str:
    missing = [p for p in required if p not in args]
    unknown = [k for k in args if k not in params]
    lines = [f"{name}: the arguments do not fit."]
    if missing:
        lines.append("missing: " + ", ".join(f"`{p}`" for p in missing))
    for k in unknown:
        close = difflib.get_close_matches(k, list(params), n=1, cutoff=0.6)
        lines.append(f"unknown argument `{k}`" + (f" (did you mean `{close[0]}`?)" if close else ""))
    bad = re.findall(r"^(\w+)\n\s+(Input should be [^\[]+)", error, flags=re.M)
    for p, why in bad:
        lines.append(f"`{p}`: {why.strip()}")
    lines.append("call it as: " + usage(name, params, required))
    lines.append('not sure which tool? how(question="...")')
    return "\n".join(lines)


def unknown_tool_hint(name: str, tools: list[str]) -> str:
    close = difflib.get_close_matches(name, tools, n=3, cutoff=0.5)
    alias = {"diff-impact": "diff_impact", "tests": "tests_covering", "tests-for": "tests_for",
             "branches": "branches", "switch": "branches",
             "context": "pack", "orientation": "onboard", "overview": "onboard",
             "conflict": "overlap", "conflicts": "overlap", "merge": "overlap",
             "find": "search", "grep": "search",
             "who_calls": "callers", "usages": "callers", "source": "snippet", "show": "node", "api-calls": "api_calls"}
    if name in alias and alias[name] in tools:
        close = [alias[name]] + [c for c in close if c != alias[name]]
    out = f"unknown tool `{name}`."
    if close:
        out += " Did you mean: " + ", ".join(f"{c} ({usage_short(c)})" for c in close[:3]) + "?"
    return out + '\nnot sure which tool? how(question="...")'


def usage_short(name: str) -> str:
    return HEADS.get(name, ("", name + "()"))[1]


def close_symbols(st, spec: str, n: int = 5) -> list[str]:
    """Node ids whose short name is close to the last segment of spec (fuzzy, deterministic)."""
    if not spec:
        return []
    last = re.split(r"::|\.|\\|/|#|:", spec.strip())[-1] or spec
    if len(last) < 3:
        return []
    like = f"%{last[:4].lower()}%"
    rows = st.q("SELECT id, name, kind FROM nodes WHERE lower(name) LIKE ? AND kind NOT IN ('file','test') LIMIT 4000", (like,))
    if len(rows) < n:
        rows += st.q("SELECT id, name, kind FROM nodes WHERE kind IN ('class','method','function','component','composable',"
                     "'column','table','route','config','env') LIMIT 20000")
    scored = {}
    lo = last.lower()
    for r in rows:
        nm = (r["name"] or "").rsplit("/", 1)[-1].rsplit("::", 1)[-1].rsplit(".", 1)[0].lower()
        s = difflib.SequenceMatcher(None, lo, nm).ratio()
        if lo in nm or nm in lo:
            s = max(s, 0.75)
        if s >= 0.6:
            scored[r["id"]] = max(s, scored.get(r["id"], 0))
    return [i for i, _ in sorted(scored.items(), key=lambda kv: (-kv[1], len(kv[0]), kv[0]))[:n]]
