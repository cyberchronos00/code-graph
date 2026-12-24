# MCP server

code-graph ships a stdio [Model Context Protocol](https://modelcontextprotocol.io) server. An agent gets callers, entry points and `file:line` evidence from the graph. It needs the `mcp` Python SDK (2.x). Use the installed `cg-mcp` command from [Install](install.md).

## Use as an MCP server

1. Build the graph first, from the repo root: `cg index . --db out/graph.db`. The server only reads a graph; it does not index on start.
2. Add the server to your client. `cg install --host cursor` (or `claude`, `codex`, `vscode`, …) writes the entry for you. To add it by hand, without installing cg first:

```json
{
  "mcpServers": {
    "code-graph": {
      "command": "uvx",
      "args": ["--from", "cg-code-graph", "cg-mcp", "--db", "out/graph.db", "--tools", "core"]
    }
  }
}
```

`--tools core` lists a small set of tools; drop it to list all of them. A relative `--db` resolves from the client's working directory, usually the project root. The same entry ships as `.mcp.json` in the repo, and the server is listed in the MCP Registry as `io.github.cyberchronos00/cg-code-graph`.

## Run

```bash
cg-mcp --db out/graph.db --gates examples/bookstore.gates.json --plans examples/plans
```

`--db` defaults to `out/graph.db`. `--root` is the project root for a single-repo DB (the `index` tool). `--plans` defaults to `plans.dir` in `.cg.yaml`, else `<repo>/plans`. Flags: `cg-mcp -h`.

One `cg-mcp` process can serve many graphs. Repeat `--db` (`NAME=PATH` or a path), pass `--db-dir` (every `*.db` in that directory), or point at a registry file. The file is `~/.config/cg/graphs.toml` unless `CG_GRAPHS` or `--graphs` sets another path. Each entry has a name, a database path and one or more repo roots, so a combined graph (`cg link`) is one entry. With no `--db` on the command line, a registry file at the default path is loaded on its own. A single `--db` stays the one-graph server: replies have no `graph` field and tools do not gain a `graph` argument.

```toml
default = "shop"

[[graphs]]
name = "shop"
db = "/abs/shop.db"
roots = ["/abs/shop"]

[[graphs]]
name = "workspace"
db = "/abs/workspace.db"
roots = ["/abs/web", "/abs/api"]
```

The `graphs` tool lists name, roots, languages, indexed commit and freshness (`fresh`, `stale` or `unknown`), and with several graphs a `select:` line: pass `graph="<name>"` to any tool. An ambiguous call returns the names with an example. It is part of `--tools core`. Every other tool takes an optional `graph` name. Tools that take `method` (`impact`) also accept `symbol`; `impact` takes `compact=true` (no paths, at most 20 rows). Omit it and the server resolves, in order: a path in the call, then MCP roots (`roots/list`) or the working directory, then the configured default. When several graphs match and one graph's roots contain the others, that graph is selected. Otherwise, if exactly one matching graph's roots are only the repo that contains the path (its own graph, not a combined graph that also includes that repo), that graph is selected. Otherwise the configured default is used when it is one of the matches. If none of those applies, the reply lists the choices and does not guess. From a shared `backend` directory, with `backend`, `appA+backend` and `appB+backend` registered, the server selects `backend`. Replies from a multi-graph server start with `graph <name>` and the structured result includes `graph`. Each call opens only the database it resolved, so registered graphs that nobody queries are not opened.

A registry entry may set `tools` (written by `cg install --migrate` from that host's `--tools` or `CG_MCP_TOOLS`). The process still lists one tool set: the server's `--tools` when it is set, otherwise the union of those allowlists. A graph with no `tools` value keeps every listed tool. A call that resolves to a graph whose allowlist omits the tool returns `tool <name> is not allowed for graph <name>` and does not run. One graph's shorter allowlist does not remove tools from the other graphs.

`cg install --global --registry` writes one `cg` entry with no `--db`, which reads that registry. `cg install --migrate` prints how existing per-repo `cg-*` entries would fold into the registry; `--apply` writes the registry and the host config and keeps a `.bak` of each file it changes.

## Tools

| tool | what it returns |
|---|---|
| `how` | which tool answers a plain question, with its arguments (top 1-3) and the CLI command: `how(question="who writes orders.status?")` |
| `diff_impact` | what a diff of the server's checkout affects: changed symbols, callers, callees, tests, siblings not changed, possible duplicates (`base`, `head`, `siblings`, `siblings_limit`, `overlay`, `duplicates`) |
| `brief` | start here for an unfamiliar task or issue, before grep: budgeted starting points, connections, reuse, tests and snippets (`files`, `symbols`, `max_lines`, `include_snippets`) |
| `onboard` | start here on an unfamiliar repository: compact architectural map (stack, modules, entrypoints, hubs, tests) inside `budget` tokens (default 1200; `format` `markdown` or `json`) |
| `pack` | token-budgeted context for a `target` symbol, `file` or `diff` / `since`: definition, 1-hop signatures, covering tests, omission counts and coverage confidence (`budget`, default 4000; `format` `markdown` or `json`) |
| `check` | end of task, before opening a PR: pass/fail gate of what the diff changed, what it affects, new findings versus already on base (`base`, `head`, `scope`, `new_only`, `all`, `json`). `diff` / `since` run the structural diff gate (`fail_on`, `format` `text`\|`json`\|`sarif`, `auto_refresh`), including new enum / union cases that hit a catch-all |
| `explore` | start here for a broad question: matching symbols' source, entry points, call paths and blast radius, within a token budget |
| `reaches` | what depends on the targets, grouped by entry classification; `connection` keeps one database connection and an edge on another one shows `conn=<name>` ([connections](cli.md#database-connections)) |
| `impact` | callers of a method up to entry points; overrides listed apart from callers; a `connections:` line when the method uses a non-default database connection |
| `callers` | direct callers; `ref@file:line` when code takes the function as a value |
| `siblings` | hierarchy, the same method on sibling classes, shared resources |
| `reuse` | existing components, composables, services and functions that already do what you describe (`text`), or code like a symbol or draft file (`like`); call it before writing a new one ([reuse](reuse.md)) |
| `primitives` | ranked shared helpers, wrappers, UI components, stores and base classes (`path`, `kind`, `category`, `query`, `limit`, `min_callers`, `format` `text`\|`json`); call it before writing a new abstraction ([CLI](cli.md#primitives)) |
| `overlap` | symbol-level overlap across git branches: direct collisions, 1-hop caller / contract overlaps, benign same-file edits, merge order (`branches`, `base`, `all`, `pattern`, `format` `text`\|`json`) ([CLI](cli.md#overlap)) |
| `stale` | the oldest code by last real change, labelled likely stable / likely left behind / likely unused; candidates to check, not to delete ([stale](stale.md)) |
| `downstream` | forward dependencies (calls, HTTP, routes, tables) |
| `path` | one shortest evidence chain between two specs |
| `node` | one node and its edges; an ambiguous name lists candidates |
| `snippet` | that symbol's source: `path:start-end`, then numbered lines |
| `search` | name / FQN substring, plus route guard and auth names |
| `routes` | routes with guards; filter by writes, reaches, missing or unguarded ([routes and guards](cli.md#routes-and-guards)) |
| `verify` | a ```` ```cg-plan ```` block from an issue / PR (number or URL through gh, a file, or `issue_text` / `pr_text`) checked against the graph plus the PR overlay: the "Plan check" Markdown table; `draft=true` proposes a block ([verify](verify.md)) |
| `writers` / `readers` | writers or readers of a table, a column (`table.column`, `column:table.column`), a stored property (`Type.prop`, `Class::$prop`) or, for `readers`, a constant / enum case (`Class::NAME`, `NAME`; several matches list the candidates); the same specs, groups and errors as `cg writers` / `cg readers` ([spec forms](cli.md#readers-and-writers-specs)); `connection` keeps one database connection |
| `roundtrip` | heuristic: a lossy write of `Type.prop` read back into UI state (`format` `text`\|`json`; findings labelled `heuristic`) |
| `lint_async_state` | heuristic async-state lints (`stale-async-result`, `two-writers`, `incomplete-cache-key`, `echo-suppression`; `format` `text`\|`json`) |
| `api_calls` | client HTTP calls, request keys and the matched route. `route:VERB /path` matches that route only (exact; `*` or `route:*` widens). An unknown route returns `no such route` and the nearest routes |
| `channels` | broadcast channels ([Channels and tests](channels-and-tests.md)) |
| `bridges` | web / native bridge endpoints ([Web / native bridges](bridges.md)) |
| `protocol_links` | protocol endpoints and their checks ([Protocol links](protocols.md)) |
| `llm_tools` | LLM and MCP tools, resources and prompts ([AI tools](ai-tools.md)) |
| `external_systems` | databases, caches, brokers, remote-access hosts (SSH / SFTP / FTP / SMB, …), mail transports (SMTP / IMAP / POP3), directory and authentication services (LDAP / LDAPS, Kerberos, RADIUS, OIDC, SAML), network / telemetry / device protocols (DNS, SNMP, syslog, StatsD, OTLP, GELF, Fluentd, NTP, Modbus, OPC UA, BACnet, XMPP, IRC, SIP) and other systems. `protocol` (`mail` lists SMTP / IMAP / POP3 and API mail providers; `ldap` also lists LDAPS; `auth` / `directory` group those services), `source`, `tls_off`, `host`, `transport` (`udp` / `tcp` / `tls` / `grpc` / `http`; `udp` / `tcp` use the TCP / UDP split) ([External systems](external.md)) |
| `attack_surface` | findings and the inbound / outbound surface; same filters as `cg surface` (`inbound`, `outbound`, `protocol`, `finding`, `min_confidence`). Findings link to `external_systems` / `protocol_links` details ([Attack surface](surface.md)) |
| `dfir` | binaries and source paths that reach an OS API category, with call paths; `match_dir` / `samples` joins graph binaries to files on disk by name and SHA-256 ([Native binaries](native-binaries.md)) |
| `observed_routes` | observed proxy routes linked to frontend call sites; observed-but-unlinked routes and unobserved client calls ([Live web targets](live-web-targets.md)) |
| `client_flows` | client-side source-to-sink paths (`category` `dom-xss` / `open-redirect` / `tainted-fetch`) labelled exact / resolved / heuristic ([Live web targets](live-web-targets.md)) |
| `live_web` | observed vs linked vs unlinked routes and source-to-sink paths; authorized testing only ([Live web targets](live-web-targets.md)) |
| `tests_covering` | tests that reach a symbol, route or table |
| `affected` | tests and entry points reached by changed files or a git diff ([CLI reference](cli.md#affected)) |
| `tests_for` | covering tests, match reasons, runner-ready commands and uncovered symbols for a diff, `since` SHA, symbols or files ([CLI reference](cli.md#tests-for)) |
| `branches` | `switch` / `when` / `match` sites over an enum, sealed type or union: explicit cases, missing cases, catch-all (`catch_all_only`, `format` `text`\|`json`) ([CLI reference](cli.md#branches)) |
| `resolutions` | where a concept's value is decided ([Value facts](value-facts.md)) |
| `plan_list` `plan_load` `plan_validate` `plan_baseline` | plan files under the plans directory |
| `plan_check` | compact plan report; `details=true` adds file:line and chains |
| `index` | re-index into temp files, then swap the DBs; `.cg.yaml` is re-read |
| `doctor` | the `cg doctor` report; no graph needed. `ci=true` is the `cg doctor --ci` profile |
| `coverage` | languages, files, blind spots ([Completeness](completeness.md)) |
| `platforms` / `platform_divergence` | build targets, and variants that leave one uncovered |
| `starters` | starter queries that resolve to nodes in this graph |
| `stats` | node and edge counts |
| `status` | whether the graph matches the working tree: indexed git HEAD, dirty files, freshness |
| `graphs` | registered graphs: name, roots, languages, indexed commit, freshness |

Argument lists match the CLI (`cg <cmd> -h`). `reaches`, `impact`, `downstream`, `path`, `routes` and `search` take `platform` (`windows`, `linux`, `macos`, `ios`, `android`, `web`, `jvm`). Rust and C / C++ specs: [Rust, C and C++ query specs](native.md#query-specs). On a combined graph, `repo:Class.method` selects one repo ([workspace linking](cli.md#workspace)). `index` with no arguments re-indexes every linked repo (two or more) and rebuilds the one combined link; `repo` or `root` narrows it. A root that matches nothing, an unknown repo, or a result with 0 nodes is refused and the current graph stays. `brief` is the edit-ready pack for a task ([CLI reference](cli.md#brief)). `onboard` is the compact repo map for an unfamiliar checkout ([CLI reference](cli.md#onboard)). `pack` is the token-budgeted slice for a known symbol, file or diff ([CLI reference](cli.md#pack-context)). `primitives` ranks shared helpers already reused across files ([CLI reference](cli.md#primitives)). `overlap` compares parallel branches at symbol level ([CLI reference](cli.md#overlap)). `check` is the pre-PR pass/fail gate ([CLI reference](cli.md#check)). `explore` ends with the fine-grained calls to make next ([CLI reference](cli.md#explore)).

Paths in replies are repo-relative. An empty result says why and suggests the next call.

Every tool description opens with when to use it and how it differs from its neighbours, and ends with one example
call (`Example: impact(method="OrderService::place", compact=true)`). `verify` also takes `strict`, `all_changes`,
`siblings_limit` and `full`.

## Graph DB aliases

With `.cg.yaml` `dbs:` ([aliases](configuration.md#graph-db-aliases)), every tool takes `db="api"` to answer from
that graph, `graphs()` lists the aliases (`exists` / `missing`, the one being served), an unknown alias lists the
known ones, and a miss checks the other aliases: `hint: 'Ledger::post' is not in front; found in api (use
db="api")`, also as the structured `hint`. Started without `--db`, the server serves `default_db`.

## Hints instead of errors

- Guessed argument names are accepted: `symbol`, `method`, `name`, `target`, `id`, `spec`, `query` for the tool's own
  subject argument, and `file` / `path` for `files`. A string is wrapped where a list is expected, `"5"` read as 5,
  `"true"` as true.
- Missing or wrong arguments return a readable reply instead of a validation error:

  ```
  path: the arguments do not fit.
  missing: `target`
  call it as: path(source, target, min_confidence?, platform?); example: path(source="page:/reports", target="orders.total")
  not sure which tool? how(question="...")
  ```
- An unknown tool lists the closest ones (`unknown tool `who_calls`. Did you mean: callers (...)`), plus `how`.
- An unknown symbol ends with up to 5 close node ids and the next call:

  ```
  no method matches 'OrderServce::place'; try search() with part of the name
  close matches: method:App\Services\OrderService::place
  next: impact(method='method:App\Services\OrderService::place') or node(id_or_symbol='method:App\Services\OrderService::place')
  ```

## Overlay

`impact`, `callers`, `search`, `node`, `snippet`, `readers`, `writers`, `tests_covering`, `reaches`, `downstream`
and `siblings` take `overlay=true` (or the server runs with `CG_OVERLAY=1`): the call is answered from the graph plus
the files changed in the server's checkout (`--root`), re-indexed and cached by content, so symbols new in the PR
resolve. The structured content has `overlay` (`used`, `files`, `uncommitted`, `cached`, or `error`) and the
`freshness` object of the main graph. The overlay also re-indexes the files that declare the types a changed file
names, so a new file's calls into unchanged code resolve. On a linked graph the member whose checkout is the root is
overlaid and linked again with the other members (see [diff-impact overlay](diff-impact.md#overlay)).

## Coverage

`coverage` (and `cg coverage`) reports parser mode, file counts and blind spots. Three consequences for other tools:

- `routes`, `impact`, `callers`, `reaches`, `tests_covering` and `plan_check` add one `coverage note:` when a blind spot could affect that answer.
- An empty reply or an unknown symbol ends with a coverage line for the whole index.
- Every reply includes a `completeness` object (`complete`, per-language counts, `blind_spots`) so the agent can fall back to search without parsing the prose.

Where the answer is not complete, use normal search and file reading for that part. Sample replies: [MCP sample outputs](mcp/sample_outputs.md).

## Staleness

Before answering, the server compares the working tree with the snapshot stored in the graph DB (`git_head` and the per-file mtime / size / hash table). When a small set of files changed and git is not in the middle of a checkout, the server incrementally refreshes those files and answers from the new graph. When a refresh is not safe — git holds `index.lock` or `HEAD.lock`, more than 24 files changed, the graph is a combined `cg link` database, or `CG_NO_AUTO_REFRESH=1` — tool replies add one `index note:` line saying the answer is possibly stale, and the structured content includes `stale: true`. Outside git the same check uses mtime and content hash. The result is cached for 5 seconds. `index`, `doctor` and `status` skip the auto-refresh. `CG_NO_STALE_CHECK=1` turns the check off ([Configuration](configuration.md#environment-variables)).

Per result: each reply line that names a file changed since the graph's commit (the checkout's HEAD, working tree
and untracked files) ends with `stale: re-read`; other lines are current. The structured content has a `freshness`
object (`graph`, `head`, `status` `ok` / `behind` / `unknown`, `changed_files`, `stale_files`, and when recorded `git_head`, `dirty`, `added`, `deleted`, `untracked`). The `status` tool prints the same freshness summary. The changed-file set
is one `git diff --name-only` plus one `git ls-files -o`, cached for `CG_STALE_TTL` seconds (default 5); a cached
call adds a few milliseconds. No marks are added when the graph's commit is unknown, the root is not a git checkout,
or the graph combines several repositories. `CG_NO_STALE_CHECK=1` turns marks off too. For the PR overlay in MCP
replies see [Overlay](#overlay).

## Install into a host

`cg install` registers this server under the key `cg`. `cg uninstall` removes that entry. Both preview a unified diff and ask before writing (`--yes` skips the prompt, `--dry-run` writes nothing). A second install with the same entry prints `no change (cg already registered)`. The edit affects only the `cg` member, and install then uninstall leaves the file byte-identical.

Two known edges: a file that was already `{}` or `{"mcpServers": {}}` is deleted or collapsed by uninstall, and a TOML file without a final newline gains one.

The command is the absolute `cg-mcp` next to the Python that is running `cg` (so a venv, pipx or uv tool wins over an older `cg-mcp` on `PATH`), and `--db` is the absolute graph path. Project scope also passes `--root`. `--portable` writes the relative entry below instead, for a config committed to git. `--global` without `--db` exits 2: a global entry serves one graph. `--global --registry` is the exception: one `cg` entry and no `--db`, for a server that reads the graph registry. `--migrate` (dry run; `--apply` writes) folds per-repo `cg-*` entries into that registry.

```json
{"mcpServers": {"cg": {
  "command": "cg-mcp",
  "args": ["--db", "out/graph.db"]}}}
```

Add `--gates` and `--plans` on the manual command when you use them. An older `code-graph` key whose command is `cg-mcp` is reported at install time; `cg uninstall` removes it. A `code-graph` entry that is not cg is left alone.

Codex reads `<root>/.codex/config.toml` only in trusted projects. `cg doctor` lists every host where `cg` (or a cg-owned `code-graph` key) is registered, and says when the command or the database is missing.

| `--host` | project (`--project`, default) | global (`--global`) | docs |
|---|---|---|---|
| `cursor` | `<root>/.cursor/mcp.json` | `~/.cursor/mcp.json` | [Cursor](https://cursor.com/docs/context/mcp) |
| `claude` | `<root>/.mcp.json` | `claude mcp add-json` (user scope; `claude` must be on `PATH`) | [Claude Code](https://code.claude.com/docs/en/mcp) |
| `claude-desktop` | global only | macOS `~/Library/Application Support/Claude/claude_desktop_config.json`; Windows `%APPDATA%\Claude\claude_desktop_config.json`; no Linux build | [Claude Desktop](https://modelcontextprotocol.io/quickstart) |
| `vscode` | `<root>/.vscode/mcp.json` (`servers`) | `$COPILOT_HOME/mcp-config.json`, else `~/.copilot/mcp-config.json` | [VS Code](https://code.visualstudio.com/docs/copilot/reference/mcp-configuration) |
| `windsurf` | global only | `$XDG_CONFIG_HOME/devin/mcp_config.json` (else `~/.config/devin/…`); Windows `%APPDATA%\devin\mcp_config.json` | [Windsurf](https://docs.windsurf.com/windsurf/cascade/mcp) |
| `codex` | `<root>/.codex/config.toml` | `~/.codex/config.toml` | [Codex](https://developers.openai.com/codex/mcp) |
| `gemini` | `<root>/.gemini/settings.json` | `~/.gemini/settings.json` | [Gemini CLI](https://geminicli.com/docs/tools/mcp-server) |
| `zed` | `<root>/.zed/settings.json` | `~/.config/zed/settings.json` (macOS and Linux) | [Zed](https://zed.dev/docs/ai/mcp) |

Without `--host`, cg acts on hosts it can see (the config file or its directory, or `claude` on `PATH` for Claude Code's user scope) and prints `detected: …`. Flags and exit codes: [install](cli.md#install).

Agent rules: project-scope `cg install` also writes a short "use cg first" rule (use `search`, `impact` and `snippet` before grep or opening whole files, `graphs` when unsure which graph) to two places: a `<!-- cg:start --> … <!-- cg:end -->` section in `AGENTS.md`, which Claude Code, Codex and other agents read, and `.cursor/rules/cg.mdc` with `alwaysApply: true`. Both appear in the preview, and the output names each file written. A re-run replaces only the marked section, so it never duplicates the rule and keeps everything else in the file. An existing `cg.mdc` without front matter gets the `alwaysApply` header added once in front. `cg uninstall` removes the section and deletes a file that held nothing else. `--no-rules` skips both files. `--global` never writes them.

`cg agents install` writes a short cg reading-rules block into `AGENTS.md`, `CLAUDE.md` or `.cursor/rules/cg.mdc`. It previews the change and asks before writing. `--mcp` edits only the `cg` entry in `.cursor/mcp.json` (or `--mcp-file`). `cg agents remove` takes it back out. See `cg agents -h`.

`cg rules` writes a shorter adoption snippet (`brief` at the start of a task, `snippet` / `affected` for targeted reads, `check` before a PR) between `<!-- code-graph:start -->` and `<!-- code-graph:end -->` in `AGENTS.md`, `CLAUDE.md` or `.cursor/rules/code-graph.mdc`. A re-run replaces only that block. See [CLI reference](cli.md#rules).

## Choosing tools

`CG_MCP_TOOLS` and `cg-mcp --tools` choose which tools are listed. Unset or empty means all of them. Items are separated by commas or spaces:

- `core` is `brief`, `onboard`, `check`, `explore`, `pack`, `search`, `node`, `snippet`, `impact`, `reaches`, `callers`, `routes`, `downstream`, `path`, `coverage`, `index`, `graphs`, `how`, `status`
- a name or an `fnmatch` glob (`plan_*`) adds tools
- a leading `-` removes them (`all,-plan_*`)

An unknown name is ignored after one warning. If the selection is empty, `cg-mcp` exits 2. Codex `enabled_tools` and Gemini `includeTools` can filter again on the host side. `cg install --tools LIST` stores the same list in the host entry. Per-graph `tools` in the registry narrows calls for that graph only; the listed set stays the union (or this server-wide list, when it is set).

## Server instructions

The `initialize` result carries short instructions (under 600 characters): start an unfamiliar task with `brief` before grep or opening files, run `check` before opening a PR, `search` to find a symbol, `impact` for what a change affects, `snippet` instead of whole files, `graphs` when unsure, and normal search only for what cg reports as not covered. Each core tool's description opens with when to use it. `brief` is the start-of-task tool; `check` is the end-of-task / pre-PR gate. The full reference (stacks, spec forms, per-feature notes) is the resource `cg://guide`.

## Usage log

Each MCP tool call appends one JSONL line to a local file: UTC timestamp, tool name, repo name when known, `duration_ms`, `result_bytes`, and `ok`. The default path is `<cache root>/usage.jsonl` (`~/.cache/cg/usage.jsonl`, `%LOCALAPPDATA%\cg\usage.jsonl` on Windows, or `$CG_CACHE/usage.jsonl`). `CG_USAGE_LOG` overrides the path. `CG_NO_USAGE_LOG=1` turns logging off. The log stays on this machine; a write failure never fails the MCP call.

`cg stats --session` (`--usage`) summarizes the log: total calls, calls per tool, calls per repo, average latency, total bytes returned, and error count. `--since` keeps rows at or after an ISO 8601 UTC timestamp. `--json` prints the same fields as one object.

## Suggested agent instructions

```text
Before changing code that affects a table, column, DB connection, config key or route, call the code-graph MCP tools:
- reaches(<target>) for every function and entry point that depends on it;
- impact(<Class::method>) before editing a method, and siblings(<Class::method>) for parallel paths;
- routes(writes="*", unguarded=true) or routes(reaches=[<target>]) for guards;
- for a planned feature, write plans/<name>.yaml, then plan_check(<name>) and resolve every MISSING FROM PLAN item.
Quote the file:line evidence. Re-run index after editing.
If coverage() or a coverage note says a language or file is not covered, use normal search for that part.
```

## Shared multi-repo server (`--registry`)

`cg-mcp --registry FILE` starts one stdio server for several repos, meant to be shared by several agents. The registry is YAML:

```yaml
default: api            # repo used when a call leaves `repo` out (default: the first repo)
repos:
  api:
    root: /srv/api
    db: /srv/graphs/api.db
  web:
    root: /srv/web
    db: /srv/graphs/web.db
    linked: /srv/graphs/web+api.db   # optional; also served as the repo "web+linked"
  fetched:
    root: /srv/fetched
    source: /srv/graphs/fetched.db   # instead of db: the graph file a fetch step provides
```

`repos` may also be a list of mappings with a `name`. Relative paths are resolved against the registry file's directory. `--default NAME` overrides the default.

- Every tool takes an optional `repo` argument (the existing `graph` argument still works). Without it, the default repo is used.
- The `repos` tool lists each repo with its root, graph database, the commit the graph was built from, the checkout HEAD, whether they match (a linked graph reports each member), and the graph's age.
- Graphs are opened per call, so a database replaced by a refresh is read on the next call without a restart.
- An unknown repo returns `unknown repo '<name>'; choices: …` with a hint to call `repos()`.
- Single-repo mode (`cg-mcp --db FILE`, or no arguments) is unchanged: no `repo` argument is added.
