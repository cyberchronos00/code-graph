# CLI reference

`cg <command>` is `python -m cg_code_graph.cli <command>`. Query commands need `--db`. Flags not listed here: `cg <command> -h`.

## Exit codes and output formats

| code | meaning |
|---|---|
| `0` | success. `cg status`: the graph is fresh |
| `1` | the command ran and the answer is a miss or a failure: no path, `cg status` stale, `cg serve` missing or invalid DB, declined `cg install` prompt, `cg check` blocking findings, `cg doctor` import failure |
| `2` | usage error, missing DB for most query commands, invalid `.cg.yaml`, bad revision |
| `3` | `cg index` wrote a graph but most supported source files could not be indexed (`--allow-incomplete` keeps `0`) |

`--json` prints one JSON document on most commands. `--compact` (or `CG_OUTPUT=compact`) shortens text from `search`, `snippet` and `impact` for agents; `--json` stays the full document. See [Common flags](#common-flags).

## Commands at a glance

| Command | One line | Detail |
|---|---|---|
| `index ROOT --db DB` | Build the graph. Stats JSON on stdout; coverage on stderr. `--name`, `--gates`, `--scip` (repeatable), `--profile [PATH]`, `--jobs N`, `--json`, `--incremental`, `--ghidra` (opt-in Ghidra headless), `--allow-incomplete` (exit 0 even when most supported files were skipped). Missing toolchain skips that language. Invalid `.cg.yaml` exits 2. Incomplete graph exits 3. `stats.timings` records per-stage and per-plugin seconds. `CG_JOBS` / `--jobs` sets extraction workers. | [configuration](configuration.md#project-file) |
| `status --db DB` | Fresh or stale versus the working tree: indexed git HEAD, current HEAD, dirty files, changed / added / deleted / untracked counts. `--root`, `--json`. Exit 0 fresh, 1 stale, 2 missing DB. | [status](#status) |
| `detect ROOT` | Languages and frameworks under ROOT, no index. Swift includes Xcode projects and nested packages; `modes.swift` says when exact calls are unavailable. | [detect](#detect) |
| `doctor [ROOT]` | Versions, extractors, and exact / heuristic / unavailable per language. ROOT limits this to the project. `--scip FILE` checks an index (repeatable). `--ci` prints the CI / cloud-agent image profile (exact vs heuristic vs unavailable, supported fallback, bootstrap). `--json` includes a `ci` object when `--ci` is set. A module that fails to import exits 1. A newer-release notice is opt-in: `--check-updates` or `CG_CHECK_UPDATES=1` asks PyPI (2 s timeout, cached 24 h). Default `doctor` and `cg --version` never connect; `--version` repeats a cached notice. `CG_NO_UPDATE_CHECK=1` hides it. ROOT also resolves Gradle convention-plugin Android modules and a Kotlin version from module build files or `gradle/libs.versions.toml`. | [install](install.md) |
| `setup [LANG]...` | Install TypeScript / PHP / Dart extractors now (`--quiet`). Default: every language whose toolchain is present. `java` / `kotlin` install a user-directory JDK, coursier and scip-java; `swift` installs swiftly and a Swift toolchain when possible; `go` installs scip-go; `csharp` installs scip-dotnet; `ci` prints the CI / cloud-agent Linux bootstrap recipe (`cg setup ci swift php` limits it). | [install](install.md) |
| `setup --prune` | Remove extractor installs this cg does not use. Directories with a `.last_used` stamp newer than `--max-age-days` (default 30) are kept so a second installed cg version is not wiped. `--all` removes every non-current install. `--dry-run` lists them. A held lock is kept. | [clean](#clean) |
| `config show\|validate [ROOT]` | Effective config and where each value comes from, or check `.cg.yaml` (exit 2 if invalid). Same flags as `index`, `routes`, and `serve` (`--no-apps` included). | [configuration](configuration.md#project-file) |
| `coverage --db DB` | One-line summary per repo and per language that is not fully indexed. Every non-zero bucket is on that line, `excluded` included, and `indexed` plus the buckets equals `discovered`. A TypeScript-plugin entry with no `.ts` / `.tsx` / `.mts` / `.cts` files is labelled `javascript` (JSON keeps `language` and adds `label`). `--details` names each excluded file with why (`tool config`, `test file`, `.cg.yaml exclude`). `--all-files` lists every path. | [completeness](completeness.md) |
| `starters --db DB` | Starter queries, each with the matching command and MCP call. A linked or `apps` graph includes cross-app starters recorded at link time. | [viz](viz.md) |
| `link --backend DB --frontend DB --db OUT` | Merge graphs and match client HTTP calls to routes. Two repos: `--backend` / `--frontend`. `--backend-name` / `--frontend-name` label those graphs in the combined DB (defaults `backend` / `frontend`). N repos: repeat `--repo NAME=DB[:role]`. `--report PREFIX` writes `.json` and `.md`. | [workspace](#workspace) |
| `reaches SPEC...` | Dependents, grouped by entry classification. On a base method, overrides are followed. A table target also follows its columns. `--connection NAME` keeps one database connection ([connections](#database-connections)). | [specs](#query-targets-specs) |
| `impact SPEC` | Callers up to entry points. Construction (`INSTANTIATES`) and `RENDERS` count as callers, so a view that is only constructed is not "no callers". A caller whose construction sits in `if` / `switch` / `when` / `match` / `v-if` prints that branch. `--plans-dir` adds external snapshot clients. `--compact` (or `CG_OUTPUT=compact`) lists the first callers and entry points without evidence paths. A `connections:` line lists the non-default database connections the function's own table / column edges go to ([connections](#database-connections)). On a `table:` target, column-only callers are grouped by column; `--exclude-pk` / `--no-pk` omits callers that only read the primary key. | [answer shape](#answer-shape) |
| `downstream SPEC` | Forward walk: page, composables, HTTP, routes, services, tables. | [specs](#query-targets-specs) |
| `path SRC DST` | One shortest evidence chain. No path: reason on stdout, exit 1. | [answer shape](#answer-shape) |
| `routes` | Guards, what the route reaches, and frontend callers on a linked graph. | [routes and guards](#routes-and-guards) |
| `search NAME` | Nodes by name or FQN substring, plus middleware / guard / auth names. `--kind`, `--limit`. `--kind i18n` lists localization keys; a key row adds locale / use counts and `undefined` or `orphaned` when catalogs exist. `--compact` (or `CG_OUTPUT=compact`) prints at most 8 nodes with short paths unless `--limit` is set; the default listing is unchanged. Text replies add a `coverage note:` when a matched language is heuristic only. | `cg search -h` |
| `snippet SPEC` | Source from the index: `path:start-end`, then numbered lines. `--context`, `--max-lines` (default 200). `--compact` (or `CG_OUTPUT=compact`) caps the body at 40 lines unless `--max-lines` is set and shortens the path. Ambiguous name lists candidates and exits nonzero; that reply and a miss end with a `cg search <name>` hint (the MCP `snippet` tool says the same). | [specs](#query-targets-specs) |
| `explore QUERY` | Question or spec → source, entry points, call paths, blast radius in one answer. `--budget`, `--json`. | [explore](#explore) |
| `brief TASK` | Task or issue → budgeted starting-scope pack: starting points, connections, reuse, tests, snippets. `--files`, `--symbols`, `--max-lines`, `--snippets` (default), `--no-snippets`, `--json`. | [brief](#brief) |
| `pack TARGET` | Token-budgeted context for a symbol, `--file` or `--diff` / `--since`. `--budget` (default 4000), `--format markdown\|json`, `--auto-refresh`. Reports omitted counts and coverage confidence. With no target, `--db` still writes a prebuilt graph bundle. | [pack](#pack-context) |
| `onboard` | Compact architectural map of the indexed repo: stack and freshness, modules, entrypoints / routes / stores / jobs, hub files, test roots and runners. `--budget` (default 1200), `--format markdown\|json`, `--output PATH`, `--auto-refresh`. | [onboard](#onboard) |
| `primitives` | Rank shared helpers, wrappers, UI components, stores and base classes by fan-in. `--path`, `--kind`, `--category`, `--query`, `--limit`, `--min-callers`, `--format text\|json`, `--auto-refresh`. | [primitives](#primitives) |
| `overlap [BRANCH...]` | Symbol-level overlap across git branches: direct collisions, 1-hop caller / contract overlaps, benign same-file edits, merge order. `--base`, `--all`, `--pattern`, `--format text\|json`, `--auto-refresh`. | [overlap](#overlap) |
| `check` | Pre-PR pass/fail gate: overlay + diff findings. `--db`, `--base`, `--head`, `--scope`, `--new-only`, `--all`, `--json`. `--diff [REF]` / `--since SHA` run the structural diff gate (`--fail-on`, `--format text\|json\|sarif`, `--auto-refresh`). Exit 0 clean, 1 blocking findings, 2 missing DB / usage. | [check](#check) |
| `node SPEC` | Location, fqn, platforms, attrs, and edges (one site, with a count). | `cg node -h` |
| `stats` | Project, languages, coverage line, node and edge counts. `--session` (`--usage`) summarizes logged MCP tool calls: totals, per tool, per repo, average latency, bytes, errors. `--since`, `--json`. | `cg stats -h` |
| `rules` | Write or update a short cg snippet in `AGENTS.md` (default), `CLAUDE.md` or `.cursor/rules/code-graph.mdc`. `--target`, `--all`, `--dry-run`. Does not install git hooks. | [rules](#rules) |
| `writers SPEC` | Writers of a table, a column, or a stored property (`WRITES_TABLE`, `WRITES_COLUMN`, `WRITES_PROP`). `SPEC` is `table`, `table:X`, `table.column`, `column:table.column`, `Type.prop` or `Class::$prop`. A column lists its column writers, then "table-level writes (columns not recorded)". `--json` rows carry `target_kind` (`table`, `column`, `property`) and `connection`. `--connection NAME` keeps one database connection. | [spec forms](#readers-and-writers-specs) |
| `readers SPEC` | Readers of a table (`READS_TABLE`, `READS_COLUMN` grouped by column), a column (`READS_COLUMN`), a stored property (`READS_PROP`) or a constant / enum case (`READS_CONST`). Same `SPEC` forms as `writers`, plus `Class::NAME`. Heuristic string matches (`MENTIONS_COLUMN`) come last and are labelled. `--connection NAME` keeps one database connection. | [spec forms](#readers-and-writers-specs) |
| `siblings SYMBOL` | Hierarchy, the same method on siblings, shared resources, co-callers. | `cg siblings -h` |
| `roundtrip Type.prop` / `roundtrip --all` | Heuristic lossy-write / UI-seed pairs; `--all` checks every stored property in one pass and lists only the round trips. `--tests` includes test code. Nothing is written to the graph. | [heuristics](#heuristics) |
| `lint async-state` | Heuristic rules `stale-async-result`, `two-writers`, `incomplete-cache-key`, `echo-suppression`. `--rules` is a subset. `--tests` includes test code. | [heuristics](#heuristics) |
| `api-calls SPEC` | Client endpoints, call sites, request keys, response keys, matched route. SPEC is `all`, `unmatched`, a substring, or a `*` glob. | `cg api-calls -h` |
| `channels [PATTERN]` | Who can join, who publishes, who listens. `--no-source` hides source. | [channels](channels-and-tests.md#broadcast-channels) |
| `bridges [PATTERN]` | Web / native bridges and Electron / Tauri boundaries. `--protocol` (`capacitor`, `react-native`, `flutter`, `flutter-event`, `electron-ipc`, `electron-preload`, `electron-port`, `tauri`, `tauri-event`, `tauri-channel`), `--unmatched`. | [bridges](bridges.md) |
| `protocols [PATTERN]` | Summary per protocol, or one endpoint's senders, receivers, guards, and checks (`no_receiver`, `no_sender`, `ambiguous`, `schema_mismatch`, `unguarded`). `--side send\|receive`, `--listeners` (TCP / UDP binds), `--broker HOST` (endpoints `CONNECTS_TO` that broker). | [protocols](protocols.md) |
| `surface` | Security views: findings (`hardcoded`, `plaintext`, `unverified`, `unguarded`, `exposed-listener`, `tls-off`, `ipc-exposed`, `ssrf`) and the inbound / outbound surface. Outbound rows carry address source, credential source, TLS, transport and protocol. `--inbound`, `--outbound`, `--protocol`, `--finding`, `--min-confidence`, `--format text\|json\|sarif`, `--fail-on` (exit 1), `--strict`, `--show-ignored`. `.cg.yaml` `surface.ignore` accepts a finding by path, id or fingerprint with a reason. | [surface](surface.md) |
| `dfir [CATEGORY]` (`os-apis`) | Binaries and source paths that reach an OS API category (`process-injection`, `credential-access`, `persistence`, `crypto`, `anti-analysis`, `networking`, or `all`), with call paths. `--match-dir` / `--samples` joins graph `binary:` nodes to files on disk by name and SHA-256. | [native binaries](native-binaries.md) |
| `sourcemaps INPUT… -o DIR` (`rebuild-sources`) | Rebuild original sources from JS bundles and source maps. `--include-vendor`, `--fetch` (named URLs only, size-capped), `--max-bytes`, `--map BUNDLE=MAP`, `--index --db`. Missing maps copy the minified bundle. | [live web targets](live-web-targets.md) |
| `import-traffic EXPORT --db DB` (`proxy-import`) | Read-only Burp XML, ZAP HAR / API JSON, or Caido JSON / HAR → `observed_route` nodes. `--caido-api` is localhost only. Never sends traffic to a target. | [live web targets](live-web-targets.md) |
| `observed-routes --db DB` | Link observed routes to frontend call sites. Lists observed-but-unlinked routes and unobserved client calls. `--json`. | [live web targets](live-web-targets.md) |
| `client-flows --db DB` (`dom-flows`) | Client-side source-to-sink paths (`dom-xss`, `open-redirect`, `tainted-fetch`), labelled `exact` / `resolved` / `heuristic`. `--category`, `--scan` (re-scan indexed sources and record flows), `--json`. | [live web targets](live-web-targets.md) |
| `live-web --db DB` | Observed vs linked vs unlinked routes and source-to-sink paths. `--json`. | [live web targets](live-web-targets.md) |
| `tools [PATTERN]` | LLM and MCP tools. `--framework` (`mcp`, `openai`, `anthropic`, `langchain`, `openai-agents`, `llamaindex`, `vercel`, `langgraph`, `custom`), `--agent`, `--unmatched` (`no_receiver`, `no_sender`, `name_collision`), `--graph` (LangGraph nodes and edges). | [ai-tools](ai-tools.md) |
| `external [PATTERN]` | External systems, who uses them, address and credential source, TLS. `--protocol` (`postgres`, `mysql`, `redis`, `smtp`, `smtps`, `imap`, `imaps`, `pop3`, `pop3s`, `mail`, `amqp`, `mongodb`, `ldap`, `ldaps`, `kerberos`, `radius`, `oidc`, `saml`, `auth`, `directory`, `ssh`, `sftp`, `scp`, `ftp`, `ftps`, `tftp`, `smb`, `telnet`, `rdp`, `vnc`, `s3`, `https`, `saas`, `aws`, `gcp`, `azure`, `k8s`, `docker`, `dns`, `snmp`, `syslog`, `statsd`, `otlp`, `gelf`, `fluentd`, `ntp`, `modbus`, `opcua`, `bacnet`, `xmpp`, `irc`, `sip`, …). `mail` lists SMTP / IMAP / POP3 and API mail providers. `ldap` also lists LDAPS; `directory` is LDAP / LDAPS; `auth` lists directory and authentication services. `--host` keeps systems whose id, host or target contains that name (`api.stripe.com`). `--source` is `literal`, `env`, `env-example`, `compose`, or `config`. `--tls-off`. `--transport` is `udp`, `tcp`, `tls`, `grpc` or `http`; `udp` / `tcp` use the TCP / UDP split (`tls`, `grpc` and `http` count as TCP). The text output starts with that split. `--check` flags hard-coded credentials, plaintext on non-internal hosts, and mixed credentials across repos (exit 1 on findings; `--json` supported). | [external](external.md) |
| `tests SPEC` | Direct and transitive tests. `--unit-only`, `--exclude-root` (repeatable), `--through-roots`. A file or module spec covers every symbol in it. | [channels](channels-and-tests.md#tests) |
| `affected [FILES...]` | Tests and entry points a change reaches. `--base REF` uses only the touched lines; `--quiet` prints test files. | [affected](#affected) |
| `tests-for` | Covering tests and runner-ready commands for `--diff`, `--since SHA`, `--symbol` or `--file`. `--depth`, `--format text\|paths\|runner\|json`, `--auto-refresh`. Lists uncovered production symbols. | [tests-for](#tests-for) |
| `branches SPEC` | Branch sites over an enum, sealed type or union: explicit cases, missing cases, catch-all (`default` / `else` / `_`). `--catch-all-only`, `--format text\|json`, `--auto-refresh`. | [branches](#branches) |
| `diff-impact BASE [HEAD]` | Review scope of a git diff from a prebuilt graph: changed symbols, callers and callees (`--depth`, `.cg.yaml` `diff_impact.deep_paths`), tests, and client call sites (`--clients LINKED_DB`). Line 1 is the graph freshness. `--limit`, `--json`, `--no-tests`, `--phpunit` (a ready-to-run `php artisan test --filter` line; with `--no-tests` only that line), `--overlay` (re-index only the files changed since the graph; PR-new symbols get callers). `--siblings` (a `Siblings not changed` section: sibling code paths the diff did not change, from `cg siblings`; `.cg.yaml` `diff_impact.siblings: true` turns it on, `--no-siblings` off; ranked, 10 shown, `--siblings-limit N`). With `--overlay`, `Possible duplicates`: new symbols that look like existing code (`--no-duplicates`, `.cg.yaml` `diff_impact.duplicates: false`). Without `--root` the checkout you run in is diffed, even when the graph was built in another clone. | [diff-impact](diff-impact.md) |
| `verify --issue N [--pr N]` | Check a ```` ```cg-plan ```` block (issue, else PR body) against the graph plus the PR overlay: done / missing / untested / violated / unclear per item with the tests that reach it, unplanned changes and scope creep, siblings not changed, a phpunit line. `--md` (compact "Plan check" table; `--full` for every test), `--json`, `--draft` (propose a block from the issue text; exit 2 when nothing resolves), `--strict` (untested exits 1), `--all-changes`, `--siblings-limit N`, `--no-overlay`, `--pr-head` (with `--pr N`: check the PR's own code in a temporary worktree), `--root`, `--base`. `--db` defaults to `out/graph.db`, `.codegraph/graph.db` or `graph.db`. Exit 1 on a missing or violated item or scope creep. | [verify](verify.md) |
| `stale` | Oldest code by last real change, labelled likely stable / likely left behind / likely unused. `--older-than AGE` (`6m`, `2w`, `90d`, `1y`; default `6m`), `--kind`, `--limit`, `--md`, `--json`. | [stale](stale.md) |
| `reuse "TEXT"` | Existing components, composables, functions, methods and classes that likely already do what TEXT describes, with location, doc, props/params and usage sites. `--like FILE_OR_SYMBOL` (code similar to a symbol or a draft file), `--limit` (10), `--kind`, `--json`. | [reuse](reuse.md) |
| `how "QUESTION"` | Which command (and MCP tool) answers a plain question, with its arguments: top 1-3 suggestions, deterministic keyword rules. `--json`. `cg how "who writes orders.status"` → `cg writers orders.status --db DB`. | [mcp](mcp.md#tools) |
| `parity --db SRC --against TGT` | Symbols in SRC with no counterpart in TGT. `--map`, `--strip-prefix` (repeatable), `--no-fuzzy`. `--structure` also pairs by use (HTTP method+path, routes, tables, config keys, `i18n:` / `USES_I18N` keys, shared strings, navigation / render overlap, already-paired callees), by declared fields, and by UI-state shape; `--no-learn` and `--write-map` / `--save-map` apply only with it. `--name-only` keeps the original name-based output. `--both-sides` adds the matched pairs and what only TGT has. | [parity](parity.md) |
| `platforms [summary\|divergence]` | Targets and tagged symbols, or divergence findings. `--target`. `--kind` is `variants`, `api_surface`, `missing_callee`, or `missing_callee_tests`. | [platforms](platforms.md) |
| `resolutions CONCEPT` | Where a value is resolved, its fallbacks, and whether the client sends it. `--within`, `--no-client`. | [value facts](value-facts.md) |
| `plan ACTION [NAME]` | `list`, `load`, `validate`, `check`, `baseline`. `--verify`, `--summary`, `-o`. | [plans](plans.md) |
| `serve --db DB` | Local web UI. `--port`, `--host`, `--plans-dir`, `--presets`. | [viz](viz.md) |
| `viz-export MODE SPECS -o OUT` | Self-contained HTML. MODE is `reaches`, `impact`, `downstream`, or `path`. `--sinks`. | [viz](viz.md) |
| `viz-plan NAME -o OUT` | Self-contained HTML of a plan on the graph. `--plans-dir`. | [plans](plans.md) |
| `agents ACTION` | Opt-in block in agent guidance files. Previews and asks. `--mcp` also writes the `cg-mcp` server entry. | [mcp](mcp.md) |
| `install` / `uninstall` | Register or remove the cg MCP server (key `cg`) in a host config. `--host`, `--global`, `--dry-run`. | [install](#install) |
| `hooks install\|uninstall\|status` | Opt-in git hooks that refresh the index after commit, checkout and merge. `--with-check` also installs `pre-push` `cg check`. Nothing is installed by default. | [hooks](#hooks) |
| `refresh ROOT --db DB` | Re-index when sources changed. Incremental when the change set is small. `--name`, `--quiet`. Hooks run this in the background. | [hooks](#hooks) |
| `pack --db DB` | With no target: package a graph DB into `code-graph.tar.gz` with commit, schema version, `cg` version and a SHA-256 sidecar. With a target, `--file` or `--diff`: token-budgeted context pack. | [pack](#pack-context) · [bundle](#pack-and-fetch) |
| `fetch [SOURCE]` | Restore a prebuilt graph from a path, `file://` / `http(s)` URL, or GitHub artifact / release. `--refresh`, `--fallback-index`, `--release-asset` (release asset name, default `code-graph.tar.gz`). | [pack and fetch](#pack-and-fetch) |
| `watch ROOT --db DB` | Incrementally re-index on save, debounced (`watchfiles` if installed, else polling). Ctrl-C or SIGTERM stops. | [watch](#watch) |
| `clean [ROOT]` | Cache entries for one project, `--stale` ones, or `--all`. | [clean](#clean) |

## detect

`cg detect ROOT` prints JSON `{languages, frameworks}` and, when Swift sources or a Swift manifest are present, `modes.swift`. `languages.swift` lists the `Package.swift` paths, any `.xcodeproj` / `.xcworkspace`, and `*.swift` when a source file is outside the Swift plugin's skip list (`Pods`, `DerivedData`, `.build`, and the rest of that preset). `frameworks` includes `swiftui`, `uikit`, and `vapor` when an `import` or a package / Xcode framework reference says so. `modes.swift.exact` is `unavailable` when the tree has Swift but the index would stay on the heuristic layer (no `swift` on `PATH`, no root `Package.swift`, or `CG_SWIFT_INDEX` is not set). An empty `languages` object means no supported sources were found.

## Common flags

`--db` takes a path or a `.cg.yaml` `dbs:` alias (`--db api`); without `--db`, read commands use `default_db`. A miss names the other aliases that have the symbol. See [Graph DB aliases](configuration.md#graph-db-aliases).

| Flag | Where | Meaning |
|---|---|---|
| `--db DB` | every query, plus `index`, `link`, `serve`, viz | graph file |
| `--json` | most commands | one JSON document (`config show`: the effective config) |
| `--min-confidence {heuristic,resolved,exact}` | `reaches`, `impact`, `downstream`, `path`, `writers`, `readers`, `siblings`, `node`, `stats`, `api-calls`, `routes`, `tests`, `viz-export` | drop edges below this |
| `--max-depth N` | `reaches`, `impact`, `downstream`, `writers`, `readers`, `siblings`, `node`, `stats`, `api-calls`, `tests` | hop cap (`tests`: `0` is any depth) |
| `--no-paths` | the `--max-depth` commands, plus `routes` | omit evidence chains |
| `--gate GATE` | the `--max-depth` commands except `tests` | live/gated split; default the scenario that was indexed (`auto`); `none` disables |
| `--connection NAME` | `reaches`, `writers`, `readers` | only table / column edges on that database connection (`attrs.connection`; a dynamic name by its pattern, `legacy_{store.id}`). [connections](#database-connections) |
| `--platform TARGET` | `reaches`, `impact`, `downstream`, `path`, `routes`, `search` | one build: `windows`, `linux`, `macos`, `ios`, `android`, `web`, `jvm`. The first line names the filter and how many conditions could not be evaluated. [platforms](platforms.md#queries) |
| `--max-items N` | list commands (`routes`, `protocols`, `tools`, `external`, `parity`, `platforms`, `plan`, …) | cap listed rows |
| `--compact` | `search`, `snippet`, `impact` | short agent summary; also `CG_OUTPUT=compact`. Does not change the default text. `--json` stays the full document. A capped search says how many more rows `--limit` would show. The footer names `cg explore --budget` for a token cap |
| `--budget N` | `explore` | token budget (default 3000, clamped to 500..20000). `search`, `snippet` and `impact` help, and their `--compact` footer, point here |

`node --json` is a list of `{node, out, in}`. `stats --json` is `{project, root, indexed_at, nodes, edges, nodes_by_kind, edges_by_kind, stats}`. Index stats include `timings`: `discover`, `parse_extract` (alias `extract`), `resolve`, `framework`, `db_write` (alias `edge_insert`), `completeness`, `starters`, `total`, `jobs`, and `plugins` (per language and `language/framework`). Existing keys are unchanged.

## index

`cg index ROOT --db DB` writes the graph and prints the stats JSON (`--json` is accepted and does the same). `--profile` runs `cProfile` over that index, prints the `stats.timings` breakdown and the top hotspots on stderr, and keeps stdout as JSON. `--profile PATH` also writes that report to PATH. `--profile FILE.prof` writes a binary `cProfile` dump. `--jobs N` sets the extraction worker count for that run (same meaning as `CG_JOBS`).

`--incremental` updates an existing DB by re-extracting only changed, added and deleted files (git diff plus untracked / dirty files, or mtime and content hash outside git). The live DB is replaced with an atomic rename. A large change set or a failed incremental pass falls back to a full index. The graph records `git_head`, `git_ref`, `indexed_at` and a per-file snapshot in the DB.

`--allow-incomplete` keeps exit status 0 when most supported source files could not be indexed. The WARNING / ERROR lines still print, and the graph is still written.

## status

`cg status --db DB` compares the recorded snapshot with the checkout. Text output lists `status` (`fresh` / `stale` / `missing` / `unknown`), indexed `git_head`, current `head`, `ref`, `indexed_at`, `dirty`, and file counts. `--json` prints the same fields. `--root` names the checkout when it is not the indexed root. Exit 0 when fresh, 1 when stale, 2 when the DB is missing.

Query commands (`search`, `snippet`, `impact`, …) accept `--auto-refresh` to run the same incremental update before answering. `CG_AUTO_REFRESH=1` and `.cg.yaml` `auto_refresh: true` do the same.

`CG_JOBS` is the worker count for per-file extraction (Python parse in fresh interpreter workers; Kotlin / Swift / Java / Go / C# parse in a thread pool; PHP and Dart extractors on file shards). Unset: `min(CPU count, 8)`. `1` is sequential in-process work. Trees with fewer than 24 files stay sequential. The TypeScript extractor builds one program and expands HTTP helpers at call sites across files, so it stays on one worker. Rust module-tree discovery stays sequential because each file names the next modules. `--jobs N` overrides `CG_JOBS` for one `cg index`. The removed `CODEGRAPH_JOBS` name is ignored; set `CG_JOBS`. See [environment variables](configuration.md#environment-variables).

## Workspace

`--backend` and `--frontend` merge two graphs. `--backend-name` and `--frontend-name` set the repo labels stored in the combined DB (defaults `backend` and `frontend`). `--repo` (repeatable) merges any number. The two forms cannot be combined. `role` is `backend`, `frontend` or `both` (default `both`).

```bash
cg link --backend out/api.db --frontend out/web.db --db out/graph.db
```

```bash
cg link --repo orders=out/orders.db:backend \
        --repo gateway=out/gateway.db:backend \
        --repo web=out/web.db:frontend --db out/graph.db
```

Every repo's client calls are matched to routes on every other server, so a backend may call another backend. A frontend `links:` list limits which servers that app calls ([apps and workspace](configuration.md#apps-and-workspace)). When a generic origin's exact matches all land in one server, remaining calls of that origin are rematched against that server and stats / `--report` record `origin owner: learned` ([cross-repo link](architecture.md#cross-repo-link)). Channels, protocols, payload checks and entry tagging run once on the combined graph. Stats include one row per client/server pair plus totals. Link time also records starter queries: each input graph's starters, then cross-app starters for a page that reaches a backend table and for unmatched client endpoints ([starter queries](configuration.md#viz-presets-and-starter-queries)).

Webhook sections of the `--report` markdown (#152 part B):

- `## Webhook subscriptions paired by URL`: each subscriber URL a sender repo records (seed data, config, `.env.example`) whose path matches a route of another repo (`heuristic` `MATCHES_ROUTE` from the sender endpoint), or `unpaired: <url> (<reason>)`.
- `## Routes called back by external parties`: routes that a `REGISTERS_CALLBACK` edge names, with the registering function, the body key and the outbound endpoint. These routes are left out of `## Backend routes without a client call`, as are routes a subscriber URL pairs with. The registering repo needs the role `backend` or `both`, because routes of a `frontend` repo are not read.

```text
## Webhook subscriptions paired by URL

- `route:POST /webhooks/orders` <- subscriber URL https://bookstore-api.test/webhooks/orders (heuristic) from `endpoint:webhook:sender-php:order.paid`; configured at sender-php/database/seeders/WebhookSubscriptionSeeder.php:13
- unpaired: https://elsewhere.test/hooks/none (not a backend URL (no route shares its first segment: local asset / device bridge / external)) from `endpoint:webhook:sender-php:order.paid`; configured at sender-php/database/seeders/WebhookSubscriptionSeeder.php:18

## Routes called back by external parties

- `route:POST /webhooks/payments/{store}` <- callback URL registered in `PaymentsClient::createPayment` (body key `callback_url`, outbound `http:POST https://pay.provider.test/v1/payments`) at sender-php/app/Services/PaymentsClient.php:15
```

An id that exists in two repos is stored as `repo:` plus the original id (`orders:class:Order`), and edges that used it are rewritten. `external:` and `endpoint:` ids stay a single node. Every other id is unchanged, so a two-repo link with no shared ids keeps the same ids. `orders:Order` and `orders:class:Order` select that repo; a plain `Order` matches every repo that defines it ([specs](#query-targets-specs)).

`cg index` on a workspace `.cg.yaml` writes one combined `--db` for every app ([apps and workspace](configuration.md#apps-and-workspace)).

## Query targets (specs)

| Form | Selects |
|---|---|
| `table.column`, `column:table.column` | a DB column |
| `table:NAME` | a DB table |
| `connection:NAME`, `connection:tenant_*` | a connection from `config/database.php`, plus dynamic `Config::set('database.connections.…')` |
| `env:KEY`, `config:dotted.key` | an env or config key |
| `Class.method`, `Class::method`, `Class`, FQN | a symbol, suffix match |
| `repo:Class.method`, `repo:class:Order` | that symbol in one repo of a combined graph (`orders:Order.total`). A plain name matches every repo |
| `page:/reports/:id` | a Nuxt page by route |
| `app/pages/x.vue`, `app/composables/useX.ts` | a TS module or Vue SFC (repo-relative suffix) |
| `useX`, `useX.fn`, `fn` | a TS composable, store, or function |
| `src/app.ts#listOrders`, `svc.ts#OrderService.create` | a TS / JS / Vue symbol in one file (`file#name~2` is the second hit; `function:src/app.ts#listOrders` is the full id) |
| `http:GET /v1/…`, `route:GET /v1/…` | a client endpoint, or one backend route. `route:VERB /path` is exact: the verb is case-insensitive, and `:id` / `{id}` / `{order}` match the same `{param}` segment. `route:POST /payments/*` (`*` spans segments) and `route:* /payments` are the wider forms. An unknown route exits 1 with `no such route` and up to five nearest routes |
| `channel:orders.{order}`, `channel_sub:orders.{id}` | a broadcast channel or a client subscription |
| `test:tests/Feature/OrderTest.php::…` | a test case |
| `request_key:timezone`, `setting:reports.timezone` | a value fact ([value facts](value-facts.md)) |
| `i18n:orders.submit` | a localization / resource key; `impact` lists the code that looks it up |
| `crate::mod::Type::method`, `mod:path`, `feature:`, `cfg:`, `define:`, `unsafe:` | Rust / C / C++ ([native](native.md#query-specs)) |

- Either separator works. A spec that misses is retried with the other. Swift, Kotlin, Python, TS, and Dart fqns use `.`; PHP, Rust, and C++ use `::`.
- `Sub.method` for a method `Sub` inherits and does not redefine resolves to that definition (`B.run -> inherited from Base.run`; `--json` has fqns). Callers are the definition's, narrowed by receiver type (`attrs.recv`): a receiver that cannot be a `Sub` is left out and counted (`callers narrowed to B: 2 of 6 calls on other classes left out`). Unknown receivers, and ancestry the graph does not know (`extends mix(Base)`), stay. `reaches` and `tests` narrow the same way. Only overrides in `Sub` and its subclasses are followed.
- When `Sub` overrides the method, callers of the base (`via base`) drop calls whose receiver cannot be a `Sub` (`override_narrowed` in JSON).
- Several specs in one `reaches` call are unioned.

## Answer shape

- `index` leaves generated, copied, and vendored files out unless `--include-generated` (labelled `attrs.generated`; [generated](generated.md)). `--python-root` (repeatable) replaces detection and `python.source_roots`. Workspace `apps` are indexed into one combined graph unless `--no-apps` ([apps and workspace](configuration.md#apps-and-workspace)). `--scip` is repeatable. Starters that miss a 20s budget are named in `starters_skipped`.
- `impact` marks a held function `(ref: collection | callback | assignment | decorator)` and a dispatch or plugin list `(call through a collection)`. A construction or render inside `if` / `switch` / `when` / `match` / `v-if` is labelled with that branch (`(case .settings)`, `(else of if editing)`). Override lines are `overrides: Base.m` and `overridden by: A.m, B.m`. The base is not a caller of its override; a call of the base declaration is `(via base Base.m)`. `impact` on a base also lists callers of the overrides, `(via override A.m +1)`.
- `path` to `table:` with no table edge ends at the column that is read or written. A hop that passes keys the next request never sends adds `note: sent but not forwarded: …`.
- `api-calls` folds a runtime or env base URL (`(base {runtimeConfig.apiBase} = …)`). Endpoints only tests call are marked `(called from tests only)`. A call site whose function no entry point reaches is `(no live caller)` (or `(no live caller found; N files not indexed)` when TypeScript files or unresolved Vue navigation could hide a caller). A wrapper exported from `package.json` `main` / `exports` is `(exported)`. The summary adds `, N with no live caller`. `cg api-calls dead` lists matched endpoints with no live call site. `--json` has `live` on the endpoint and each call site. Each call site lists `body keys:` and `query keys:` when the extractor recorded them (a conditional key ends with `?`). A body sent as axios `data` (`delete`, `request`, ...) or `$fetch` `body` is listed too; `params` are the query keys. When the extractor recorded response reads, the call site also lists `response keys:` (a `coalesce` read ends with `?`). Literal request headers the client sends (`fetch` / axios `headers`, Laravel `withHeaders`, including a helper that returns the header array) print as `headers: X-Book-Signature (hmac), X-Book-Timestamp` when a value comes from `createHmac` / `hash_hmac` / `crypto.subtle.sign`. `--json` includes `body_keys`, `query_keys`, `response_keys` and `headers` on the call. `cg routes --json` includes the route `response` shape when one was recorded. A `route:` spec filters on the matched route only (exact, unless the spec contains `*`). An unknown route prints `no such route: VERB /path`, up to five nearest routes, and with `--json` `{"error": "no_such_route", "spec", "suggestions"}`.

## Readers and writers specs

`cg writers SPEC` and `cg readers SPEC` use one resolver. A spec that names both a stored property and a column (a Python class field and a table with the same dotted name) lists both groups, each labelled.

| `SPEC` | `writers` | `readers` |
|---|---|---|
| `books`, `table:books` | `WRITES_TABLE` and `WRITES_COLUMN` of every column | `READS_TABLE`, then `READS_COLUMN` per column, then `MENTIONS_COLUMN` |
| `books.title`, `column:books.title` | `WRITES_COLUMN` into the column, then `table-level writes of books (columns not recorded)`: `WRITES_TABLE` edges from functions that record no column write to that table | `READS_COLUMN`, then `MENTIONS_COLUMN` (heuristic string-literal matches, labelled) |
| `Cart.total`, `Cart::$total`, `field:Cart.total` | `WRITES_PROP`. Swift `@AppStorage` / `@SceneStorage` partners print as `shares storage:` | `READS_PROP`. Same `shares storage:` line for a shared persistence key |
| `setting:checkout.fast`, `setting:KEY` | `WRITES_SETTING` | `READS_SETTING` (see [settings and feature flags](php.md#settings-and-feature-flags-181)) |
| `StockBatch::KIND_OPENING`, `App\Models\StockBatch::KIND_OPENING`, `KIND_OPENING`, `Status::Paid`, `GLOBAL_LIMIT`, `constant:<id>` | nothing: a constant is never written (the answer says so) | `READS_CONST` (PHP); `USES_VALUE` for constants of other languages (`Kind.Opening`, `MAX`) |

```text
$ cg writers books.age_rating --db out/api.db
[Http/Controllers/Admin] App\Http\Controllers\Admin\BookController::update  WRITES_COLUMN column:books.age_rating  @app/Http/Controllers/Admin/BookController.php:30 (resolved)  entries: http_route
table-level writes of books (columns not recorded):
  [Console/Commands] App\Console\Commands\SyncWarehouseCommand::handle  WRITES_TABLE table:books  @app/Console/Commands/SyncWarehouseCommand.php:19 (resolved)  entries: artisan_command
2 write edges, 2 writers
```

### Constant readers

`cg readers StockBatch::KIND_OPENING` lists every read of a PHP class constant, enum case or global constant: `Foo::BAR`, `\Ns\Foo::BAR`, an imported alias, `self::` / `static::` / `parent::`, a constant inherited from a parent class or an interface, `Status::Paid` (also `->value`), `$typed::BAR`, and global `define('X', ...)` / `const X = ...` read as `X`. Reads at class level (property defaults, constant and enum case values, attribute arguments) start at the class; reads in a parameter default start at the method. Each row carries the line. `resolved` means the class (or the type of `$x` in `$x::BAR`) resolved to a project class that declares or inherits the constant; `heuristic` means the class is not in the project, or is dynamic, and exactly one project constant has that name. A short class (`StockBatch::KIND_OPENING`), the FQN, a subclass that inherits the constant (`ChildBatch::KIND_OPENING`) and the bare name (`KIND_OPENING`) all work. A bare name that matches several constants prints the candidates with their reader counts (`--json`: `{"status": "ambiguous", "candidates": [...]}`); name one as `Class::NAME` or by id. A constant nothing reads says so. `writers` of a constant says nothing writes it. `impact` of a constant lists its readers as callers, and [`diff-impact`](diff-impact.md#constants) shows them as `(reads const)`. `--overlay` and the stale marks apply as for any other result. Dynamic reads (`constant('X::NAME')`, `$class::NAME` with an untyped `$class`) are only a heuristic by name. TypeScript and the other languages are served from their `USES_VALUE` edges; a TypeScript-specific `READS_CONST` is not built yet.

The table-level group omits a function that already has a column write to that table. Entry kinds are listed per site (`entries: http_route`, `scheduled`, `queue_job`, `artisan_command`, ...). To answer "does anything write this table in the background?", check `entries:` for `scheduled` or `queue_job`. No such entry means the indexed code declares no scheduled or queued writer, not that none runs in production (whether a scheduler or worker is running is [out of scope](limitations.md#runtime-behaviour)). `--json` is the flat list of rows; each row has `target_kind` (`table`, `column` or `property`) and `group` (`table`, `column`, `table_level`, `mentions`, `property`). The MCP tools `writers` and `readers` take the same specs and print the same groups. `cg reaches` prints the same `entries:` on each writer.

## Database connections

Table and column edges record the database connection they go to (`attrs.connection`; [PHP](php.md#database-connections-on-table-edges-179), [schema](schema.md#edge-kinds)). Output shows it only when it is not the default:

- `reaches`, `routes --reaches` and `path` add `conn=<name>` to the edge step: `READS_COLUMN[resolved @ app/Services/ArchiveService.php:13 conn=legacy_{store.id}]-> column:books.store_id`, and `READS_COLUMN@ArchiveService.php:13~r conn=legacy_{store.id}` in a route line.
- `writers` and `readers` add `conn=<name>` to the row; `--json` rows carry `connection` (and `connection_default`) on every row.
- `impact` on a function prints `connections: <name> (<how>, <file>:<line>; <Model> default: <connection>)` for each non-default connection its own table and column edges use, and nothing when it uses only the default.
- `--connection NAME` on `reaches`, `writers` and `readers` filters by that name. With no match the reply names what exists:

```text
$ cg writers books --connection warehouse --db out/api.db
no writers recorded for table 'books' on connection 'warehouse' (connections seen: mysql 26 edges, legacy_{store.id} 1 edge).
```

An edge whose connection could not be resolved is `?`. The MCP tools `reaches`, `writers` and `readers` take `connection`; `reaches`, `impact`, `writers` and `readers` print the same labels.

## Empty results

`impact`, `writers`, `readers`, `siblings`, `path`, `routes`, `search`, and `resolutions` say why a miss happened and name a next query: a missing table lists similar names, an unknown column lists the table's columns and close matches (`table books has no column 'titel'; similar: title. columns: id, store_id, ...`), a spec that matches nothing says what was tried (`no stored property, table or column 'X'`; the Swift / Kotlin `field:` hint appears only when the graph has those languages), a method with no callers lists other incoming edges, a symbol with no siblings points at callees that touch data, and a missing path reports the opposite direction when one exists.

```text
$ cg siblings StockService::reserve --db out/graph.db
target: Services\StockService::reserve
no siblings found for Services\StockService::reserve: its class has no parent class, interface or trait shared with other classes; it touches no table, column, config, env key or connection directly; all 2 of its callees are in its own class, which co-caller matching skips.
try: siblings('Services\StockService::reserveLocal') (a callee that touches data); siblings('Services\StockService::reserveFromWarehouse') (a callee that touches data); impact('Services\StockService::reserve') for its callers and entry points; downstream('Services\StockService::reserve') for the tables, config and connections it reaches
```

## Partial answers

`routes`, `impact`, `reaches`, and `tests` mark a partial answer: a route or handler registration cg does not model, or a file in the answer's language that is not indexed. Totals then read as indexed totals. A `coverage note:` names where to search by hand. On a combined graph each file-count or heuristic fragment names its repo: `3 TypeScript / JavaScript files not indexed (bookstore-api), 3 TypeScript / JavaScript files not indexed (bookstore-web)`. `--json` carries the same facts in `completeness`. A complete answer keeps the usual wording. [completeness](completeness.md)

```text
$ cg routes --db out/shop.db
all routes: 1 indexed (possibly more: 1 unmodelled route registration)
coverage note: 1 route registration cg does not model (Django urlpatterns built by a function call, comprehension or loop: shop/urls.py:9). There, use your normal search and file reading (an empty cg answer is not proof of absence).
```

## Routes and guards

`routes` joins guards, what the route reaches, and who calls it. One evidence chain per route. On a combined graph, frontend callers are included.

- **Guards** come from Laravel route and group middleware, Nest `@UseGuards` / `@UseInterceptors` / `@UsePipes` (plus `APP_GUARD` and global guards / interceptors), Express / Fastify / Koa / Hono / Elysia, Next.js `middleware.ts`, django-ninja `auth=`, Django view decorators and access mixins, DRF `permission_classes` / `authentication_classes`, axum `route_layer` / `from_fn` middleware and extractor auth (`Claims`, `AuthUser`), and actix-web `.wrap` / `.guard`. An Elysia hook or Express-style middleware that rejects prints every recorded status, the headers it reads, and `hmac` when it verifies a signature: `guards: signed-requests (onRequest) [auth] rejects 401/503; headers X-Book-Signature, X-Book-Timestamp; hmac`. Only 401 / 403 mark `[auth]`.
- **Scope.** `--writes` or `--writes TABLE`, and/or `--reaches SPEC...`. No scope lists every route.
- **Auth,** in order: `--auth-pattern` / `.cg.yaml` `auth.extra_patterns`, the preset's auth guards (not `csrf_protect`, `ThrottlerGuard`, `AllowAny`, …), then the auth name pattern. Each guard records `auth_by`. Presets: [configuration](configuration.md#framework-presets).
- Laravel kernel middleware and Django `MIDDLEWARE` apply to every route and are not repeated.
- **External callbacks.** A route whose URL the app registers with an external party (`REGISTERS_CALLBACK`) shows `client: external callback (PaymentsClient::createPayment)`; `--json` carries them as `callbacks`. [Webhooks](protocols.md#subscriptions-callbacks-and-drivers-152-part-b)
- **Filters.** `--unguarded` keeps routes with no auth guard. An unconditional inline check counts, so those routes are left out. `--unguarded --strict` counts route guards only. `--missing NAME` keeps routes whose route guards and inline checks do not contain NAME.
- **Inline guards (Laravel).** Checks the handler runs before its own work are a separate line, not route middleware. `--json` adds `inline_guards`: `name`, `kind` (`policy`, `permission`, `secret`, `role`), `at`, `conditional`. `auth.extra_patterns` selects project method names when that method rejects, or when the caller aborts on its result. A conditional check stays listed and does not hide the route from `--unguarded`. See [PHP](php.md#inline-guards).
- `search` matches the same guard names, including inline checks.
- **Served paths (Laravel).** Routes of `routes/api.php` are listed under their API prefix (`/api/v1/orders`, or the `apiPrefix` from `bootstrap/app.php`); `route:` specs also accept the declared path. See [PHP](php.md#route-paths).
- **Unrolled loops.** A route registered in a loop over literal data is listed once per item and marked `(unrolled: $genre = 'fiction')` for Laravel or `(unrolled: m = 'get')` for Express / Fastify / Koa / Hono. See [PHP](php.md#routes-in-loops) and [TypeScript / JavaScript frameworks](ts-frameworks.md#express-koa-fastify-hono-elysia).
- **`--writes` and overrides.** A write is listed only when the route can dispatch to it: overrides outside the receiver's class chain (a known receiver type, `$this`, `parent::`) are not followed, as in `downstream`. A write reached only through an override hop whose receiver type is unknown is marked `via override` in `--json`.

```text
$ cg routes --db api.db
POST /api/v1/orders/{order}/refund  @routes/api.php:25
    guards: auth:sanctum [auth]
    inline: hasPermission('orders.refund') [permission] RefundController::store
POST /api/v1/warehouse/sync  @routes/api.php:26
    guards: (none)
    inline: ensureValidSecret (hash_equals config:bookstore.sync_secret) [secret] WarehouseSyncController::ensureValidSecret
```

`--unguarded` lists neither route. `--unguarded --strict` lists `POST /api/v1/warehouse/sync` (no route middleware; the secret check is inline).

```text
$ cg routes --writes books --missing auth:api --db out/graph.db
routes reaching a write to books: 3 of 9 routes | filter: missing a guard matching 'auth:api' -> 2
auth guard: 0 with, 2 without (auth = a framework preset auth guard or a name matching the auth pattern)

POST /api/v1/admin/books  @bookstore-api/routes/api.php:23  NO AUTH
    guards: (none)
    writes books via Http\Controllers\Admin\BookController::store conf=resolved  ROUTES_TO@api.php:23 → WRITES_COLUMN@BookController.php:15~r → column:books.store_id

PUT /api/v1/admin/books/{id}  @bookstore-api/routes/api.php:24  NO AUTH
    guards: (none)
    writes books via Http\Controllers\Admin\BookController::update conf=resolved  ROUTES_TO@api.php:24 → WRITES_COLUMN@BookController.php:30~r → column:books.title
```

## Heuristics

Both are labelled `heuristic` in text and in JSON (`confidence`). Neither adds edges.

- `roundtrip` pairs a write of a stored property through a lossy transform with a read that seeds UI state (path: write, lossy call, property, read, seed, each with `file:line`). Built-in lossy names include clamp, min/max, round/floor/ceil, truncating casts, quantize, and `fit*` / gamut-map names. Extra names come from `.cg.yaml` or `.codegraph.toml` `lossy` and from `@cg-lossy` doc comments. MCP tool: `roundtrip(prop)` (`format=json` for the JSON document). A Swift field that `SHARES_STORAGE` with another type includes that partner's writes and reads.
- `roundtrip --all` reads every write site once and reads only for properties with a lossy write: about 1 s on a
  5,000-field app, against minutes for one call per property. MCP: `roundtrip(prop="")`.
- `lint async-state` runs all four rules unless `--rules` lists a subset. MCP tool: `lint_async_state` (`format=json` for the JSON document). An await point
  is an `await` / `.await()` / `withContext` / `delay` marker or, in Kotlin, a call of a project `suspend` function
  (`val hits = repo.find(q)` inside `launch { }`). `incomplete-cache-key` counts a Swift / Kotlin field used without
  `self.` / `this.` as an input, unless the function calls methods on it (`client.get(…)`, a dependency). Compose
  local state (`receiver: local`) counts as an input too. `echo-suppression` treats an async write of the guarded
  state as unsuppressed even when the setter and the write share a Compose function as `src`.

## brief

`cg brief` turns a task or issue into a starting-scope pack so you can edit on the first step. The same answer is the MCP tool `brief` ([MCP server](mcp.md)). It reuses explore ranking, graph search, impact / downstream, reuse, tests and snippet reading.

Inputs: required `TASK` (free text), optional `--files` / `--symbols` seeds (comma-separated or repeatable), `--max-lines` (default 200), `--snippets` (include source snippets; the default), `--no-snippets` for a map-only pack, `--db`, `--root`, `--json`.

Sections, trimmed to the line budget:

- **Starting points** — ranked symbols, files, routes and concepts, each with `file:line`, kind and why it matched.
- **Connections & impact** — immediate callers and callees, routes, tables / columns, settings, jobs / events, and cross-repo edges on a linked graph.
- **Must reuse** — existing helpers in the same area that should be extended rather than duplicated.
- **Related tests** — tests covering the starting points or seed files.
- **Snippets** — tight excerpts for the top starting points, only when the source is readable on disk.
- **Truncation** — omitted counts and the follow-up `cg` command to expand them.

`--json` prints the same structure the Markdown is rendered from.

## check

`cg check` is the pre-PR gate: one command that overlays the graph, lists what the diff changed and which symbols / routes / contracts it affects, and reports findings (siblings not changed, possible duplicates) as new in this PR or `[already on base]`. The same answer is the MCP tool `check`. `--db` is optional (`verify.find_db`). `--base` defaults to the auto-detected base branch; `--head` defaults to the working tree. `--scope` keeps files matching a glob (linked graphs). Default gate fails only on new findings; `--all` includes already-on-base findings; `--new-only` hides those rows. `--json` prints status, counts and findings. Exit 0 clean, 1 blocking findings, 2 missing DB or usage error.

`cg check --diff` (working tree when the value is omitted, `staged`, a revision, or a range such as `main..HEAD`) and `cg check --since <sha>` run a structural diff gate instead. Findings are high-signal and scoped to the change: unupdated callers after a signature or rename, dangling references, newly dead exports, cross-layer contract drift (route / API / event / DTO), new dependency cycles, `.cg.yaml` `boundaries` / `forbidden_imports`, modified production logic with no mapped covering test, a newly added enum / sealed-type / union case that a `switch` / `when` / `match` site does not handle explicitly (it falls into `default` / `else` / `_`, or is missing), and localization keys (`missing_i18n_key` when a changed file looks up a key that is not in the default locale, `removed_i18n_key` when a catalog drops a key that code still uses, `orphaned_i18n_key` when the last code reference to a defined key is removed). Those i18n findings stay silent when the repository has no locale / resource catalogs. The reply includes an `affected_tests` summary (tests, runner commands) from `cg tests-for`. `--fail-on error|warning|none` sets the exit gate (default `error`). `--format text|json|sarif` (SARIF 2.1.0). `--auto-refresh` re-indexes stale files first.

## onboard

`cg onboard` prints a deterministic, compact orientation of the indexed repository. It reads languages, frameworks and presets from the graph metadata, git SHA and freshness from the same snapshot as `cg status`, module sizes from top-level directories, entrypoints / routes / pages / tables / stores / jobs from graph nodes, hub files by cross-file fan-in, and test roots plus runners using the same detection as `cg tests-for`.

`--budget` (default 1200) is a hard token cap (4 characters per token, rounded up, same estimator as `cg pack`). When the map would exceed the budget, later sections and list tails are dropped in a fixed order. `--format markdown` (default) or `json`. `--output PATH` writes the same bytes to a file so the map can be pre-generated at environment snapshot time. `--auto-refresh` refreshes a stale graph first. `--db` defaults to `out/graph.db`.

```bash
cg onboard --db out/graph.db
cg onboard --budget 800 --format json --db out/graph.db
cg onboard --output out/onboard.md --db out/graph.db
```

A missing graph exits 2.

## primitives

`cg primitives` ranks high-centrality helpers, wrappers, UI components, stores and base classes. Fan-in is the number of distinct calling files; each row also reports distinct calling modules and the total call / import / render / extends edges. Ranking prefers more calling files, then more edges, then exported symbols. Test files are ignored.

`--path DIR` keeps symbols defined under that directory or file. `--kind` is repeatable (or comma-separated): `function`, `method`, `class`, `component`, `composable`, `store`, and the other primitive kinds. `--min-callers` (default 2) is the minimum distinct calling files. `--limit` defaults to 20 (`0` lists every match). `--category` keeps one inferred tag: `http_api`, `ui_component`, `state_store`, `db_query`, `auth`, `formatting`, `utility` (aliases such as `http`, `modal`, `db` work). `--query` is a substring over name, path, signature and tags, so `cg primitives --query "format"` or `--category http_api --path app` answers what already wraps HTTP, dialogs, formatting, auth or DB access in that area.

Tags come from node kinds, structural edges (`HTTP_CALLS`, `READS_TABLE`, `RENDERS`, `USES_STORE`, …) and path / name tokens. `--format text` (default) or `json`. `--auto-refresh` refreshes a stale graph first. `--db` defaults to `out/graph.db`.

```bash
cg primitives --db out/graph.db
cg primitives --path lib --category http_api --min-callers 2 --db out/graph.db
cg primitives --query format --format json --db out/graph.db
```

A missing graph or an unknown `--kind` / `--category` exits 2. The same answer is the MCP tool `primitives`.

## overlap

`cg overlap` previews symbol-level collisions between git branches that a textual merge can miss. Pass two or more refs (`cg overlap feat-a feat-b --base main`) or discover local branches with `--all` and an optional `--pattern` glob or substring. `--base` defaults to auto-detected `main` / `master`. Each branch is diffed from `merge-base(base, branch)`; hunk line ranges map to the innermost graph symbols.

The report separates:

- **direct**: two branches modify the same function, method, class, route or type
- **1-hop**: one branch modifies a callee or contract and the other modifies a direct caller, callee, or shared route / event / type consumer
- **same-file (benign)**: two branches edit the same file on unrelated symbols

A deterministic merge order puts non-overlapping, smaller and more foundational branches first. Pairs with a direct or 1-hop collision are listed under `retest together`. `--format text` (default) or `json`. `--auto-refresh` refreshes a stale graph first. `--db` defaults to `out/graph.db`.

```bash
cg overlap feat-a feat-b --base main --db out/graph.db
cg overlap --all --pattern 'feat*' --format json --db out/graph.db
```

Fewer than two branches, a missing graph, or an unknown ref exits 2. Finding no overlap is still exit 0. The same answer is the MCP tool `overlap`.

## pack (context)

`cg pack <target> --budget N` packs the highest-value context for one symbol inside a token budget (default 4000). `--file PATH` packs the symbols in that file. `--diff` (working tree when the value is omitted, `staged`, or a range such as `main..HEAD`) and `--since SHA` pack the touched hunks and their enclosing symbols. `--format markdown` (default) or `json`. `--auto-refresh` refreshes a stale graph first.

Priority, in order:

1. Target definition and body, or the diff hunks plus enclosing symbols.
2. 1-hop callers, callees, implemented interfaces / types, route / API / schema contracts, and localization keys the target looks up (`USES_I18N`). Compact signatures and locations come first; snippets fill remaining budget.
3. Covering tests from `cg tests-for`, then nearby high-reuse helpers in the same module, then a compact "existing primitives in this area" list from `cg primitives` (same directory as the target).

The token estimate is deterministic (4 characters per token, rounded up). The rendered reply never exceeds the budget. JSON reports `tokens_used`, `budget`, `omitted` counts, `truncated_sections` and a `confidence` object: extraction mode per language (`exact` / `heuristic`), completeness, and graph freshness.

```bash
cg pack catalog.api.create_book --budget 4000 --db out/graph.db
cg pack --file catalog/api.py --format json --db out/graph.db
cg pack --diff --since HEAD~1 --budget 2000 --db out/graph.db
```

No target, `--file`, `--diff` or `--since` with a context flag (`--budget`, `--format`, `--auto-refresh`) exits 2. A miss exits 1. `cg pack --db DB` with none of those inputs still writes a prebuilt bundle ([pack and fetch](#pack-and-fetch)).

`impact --json` and `search --json` include the same `confidence` object.

## explore

`cg explore` answers a question in one call: matching symbols, then entry points, call paths, blast radius and source. The same answer is the MCP tool `explore` ([MCP server](mcp.md)).

Resolution, in order:

- A spec that matches 1 to `--max-symbols` nodes wins (a node id, `catalog.api.place_order`, or `POST /api/orders/`). A bare word that only names a test fixture or a module falls through to the word match.
- A token that is a source file (`catalog/api.py`) uses the symbols defined in that file.
- Otherwise the words are stemmed and matched. `module`, `file`, `field`, `column`, `constant` and test nodes (tests, and code in test files such as `conftest.py`) are left out. A word in a symbol's own name counts more than one found only in its module path; the highest scores are kept.

Sections:

- **entry points** — up to six per symbol, with kind, name and confidence (`exact`, `resolved`, `heuristic`).
- **call paths** — the path from the first entry point, then a path between resolved symbols. A hop is `-KIND[confidence @ file:line]->`.
- **blast radius** — callers, tables written and read, env keys, jobs and connections, each with a confidence label.
- **source** — numbered lines, grouped by file, inside the token budget. A cut-off body ends with a `snippet(...)` hint; symbols that did not fit are listed the same way.
- **next** — the fine-grained calls to run after this answer.

The default budget is 3000 tokens (about 4 characters each), clamped to 500..20000. Header, entry points, call paths, blast radius and next steps come first; when they alone would not fit, the lowest-ranked symbols are dropped and listed under **next** as `explore(...)` calls. Source fills what remains. The last line is `budget: used/limit tokens`. Nothing matched exits 1. `cg search --help`, `cg snippet --help` and `cg impact --help` name `--budget`, and so does the footer of those commands when `--compact` or `CG_OUTPUT=compact` is set. That profile affects only their text; the default listing is unchanged.

| flag | |
|---|---|
| `--budget N` | token budget (default 3000, clamped to 500..20000) |
| `--max-symbols N` | symbols to expand (default 4) |
| `--json` | print the result object |
| `--db DB` | graph database (required) |

## Overlay and stale marks

`search`, `snippet`, `impact`, `node`, `writers`, `readers`, `reaches`, `downstream`, `tests` and `diff-impact` mark each hit
whose file changed since the graph's commit (HEAD, the working tree and untracked files) with `stale: re-read`, or
`"stale": true` in `--json`; other hits are current. `--overlay` (or `CG_OVERLAY=1`) answers from the graph plus a
PR overlay that re-indexes only those files, so nothing is stale and new symbols (also for `impact`) are found;
`--root DIR` names the checkout when you run elsewhere, and a failed overlay is named in an `impact` miss. See
[Review scope](diff-impact.md#overlay).

## affected

`cg affected` maps a change to the symbols it touches, then to the tests and entry points that reach those symbols. A path argument is the whole file. `--base REF` (alias `--git-diff`) reads `git diff` against that revision and keeps only the touched lines. The innermost symbol wins: a changed method, not the class that contains it. A pure rename uses both the new path and the old one; a rename the index has not caught up with falls back to the old path. A deletion is resolved from the index. A changed test is listed itself (`changed`). A file with no symbols is reported as not in the index.

The same expansion is what a file or module spec does in `cg tests` (`app/util.py`, `app.util`): every symbol defined in that file. See [Broadcast channels and tests](channels-and-tests.md#tests).

`--quiet` prints the test files, one per line, so a runner can take them:

```bash
pytest $(cg affected --base main --db out/graph.db --quiet)
```

At most `--max-targets` symbols are walked (default 200, `0` for no cap). The text report says when it stopped early and JSON reports it under `truncated`. With no test found, `--quiet` prints nothing, and a bare `pytest` would then run the whole suite. No files, no `--base` and no `--stdin` exits 2. A bad revision, or `--base` outside a git checkout, exits 2. Finding no tests is still exit 0.

| flag | |
|---|---|
| `--base REF`, `--git-diff REF` | only the lines the diff touches |
| `--stdin` | one path per line on stdin |
| `--root DIR` | git root (default: the indexed root) |
| `--quiet` | test file paths only |
| `--max-depth N` | transitive tests within N application hops (`0`: any) |
| `--unit-only` | leave out UI / snapshot tests |
| `--max-targets N` | cap on symbols walked (`0`: none) |
| `--json` | the result object, plus `completeness` |
| `--min-confidence` | `heuristic` (default), `resolved`, `exact` |

## tests-for

`cg tests-for` maps a change to the tests that cover it and prints runner-ready commands. Inputs: `--diff` (working tree when the value is omitted, `staged`, or a range such as `main..HEAD`), `--since SHA` (working tree versus that revision), `--symbol SPEC` and `--file PATH` (repeatable). Touched lines resolve to the innermost symbols. The reverse walk follows calls, imports, type / interface references, routes, views / components and test-file edges up to `--depth` (default 3; `0` is any depth).

Each test records a reason (`direct_call`, `direct_import`, `transitive_caller`, `same_module_test`, `snapshot_or_ui`, `changed_test`) and the shortest hop distance. Production symbols that no test reaches are listed under `uncovered_symbols`. `--format paths` prints test files, one per line. `--format runner` prints one command per detected ecosystem:

| ecosystem | command |
|---|---|
| Python | `pytest <paths>` |
| JS / TS | `vitest run <paths>` or `jest <paths>` from `package.json` or config |
| Go | `go test <packages>` |
| Rust | `cargo test` / `cargo test --test <name>` |
| PHP | `phpunit <paths>` or `php artisan test <paths>` when `artisan` exists |
| JVM / Kotlin | `./gradlew test --tests <fqcn>` |
| Swift | `swift test --filter <TestClass>` or `xcodebuild test -only-testing:<Target>/<TestClass>` |
| Dart / Flutter | `dart test <paths>` or `flutter test <paths>` |

```bash
cg tests-for --diff --db out/graph.db
cg tests-for --diff main..HEAD --format runner --db out/graph.db
cg tests-for --since HEAD~1 --symbol app.util.b --format json --db out/graph.db
```

No `--diff`, `--since`, `--symbol` or `--file` exits 2. A bad revision exits 2. Finding no tests is still exit 0. `--auto-refresh` refreshes a stale graph first.

## branches

`cg branches <EnumSymbol>` lists every branch site over an enum, sealed class / interface, or string / discriminated union. Supported forms: TypeScript `enum` and string / `{ kind: "…" }` unions with `switch`; Python `Enum` / `StrEnum` / `Literal` with `match` or chained `if` / `elif`; Swift `enum` + `switch`; Kotlin `enum class` / `sealed class` / `sealed interface` + `when`; Dart `enum` / `sealed class` + `switch`; Rust `enum` + `match`; Go typed `const` / `iota` + `switch`; PHP `enum` + `match` / `switch`. Java and C# enums are included when present.

Each site reports file, line, enclosing symbol, explicit cases, declared cases that are missing, and `has_catch_all` (`default`, `else`, `_`, `case _`). `--catch-all-only` keeps sites that have a catch-all. `--format text|json`. `--auto-refresh` refreshes a stale graph first. A miss exits 1.

```bash
cg branches OrderStatus --db out/graph.db
cg branches Status --catch-all-only --format json --db out/graph.db
```

## rules

`cg rules` writes a 6-line snippet that tells an agent to start unfamiliar tasks with `cg brief` (or MCP `brief`) before grepping or reading whole files, to use `cg snippet` / `cg affected` for targeted reads, and to run `cg check` (or MCP `check`) before opening a PR. The block sits between `<!-- code-graph:start -->` and `<!-- code-graph:end -->`. A re-run replaces only that block; other bytes stay.

Default target is `AGENTS.md`. `--target claude` writes `CLAUDE.md`. `--target cursor` writes `.cursor/rules/code-graph.mdc` with an `alwaysApply` header. `--target` repeats. `--all` selects all three. `--dir` is the project root (default `.`). `--dry-run` prints the planned writes and writes nothing. This command does not install git hooks (`cg hooks` remains opt-in).

`cg stats --session` (alias `--usage`) reads the local MCP usage log and does not need `--db`. See [MCP usage log](mcp.md#usage-log).

## agents

`install` and `update` write one block between `<!-- BEGIN cg agent rules … -->` and `<!-- END cg agent rules -->`. Bytes outside it stay. `remove` deletes the block. `show` and `--dry-run` print the diff only. Otherwise cg prints the diff and asks `apply N change(s)? [y/N]`; `--yes` skips that. A second run replaces the block in place; when nothing would change it reports `no change (block up to date)` and writes nothing.

The first selected file in the table order (`AGENTS.md`, else `CLAUDE.md`, else the Cursor rule) gets the full block. The others get a one-line pointer inside the same markers. The block pins `pip install 'cg-code-graph>=MAJOR.MINOR'` (the published package). Re-running converts an old full copy into a pointer when that file is no longer primary.

| `--target` | file |
|---|---|
| `agents` | `AGENTS.md` |
| `claude` | `CLAUDE.md` |
| `cursor` | `.cursor/rules/cg.mdc` |

`--target` repeats. `--all` selects all three. With neither, cg acts on the files that already exist, and exits 2 when none exist unless `--mcp` was given. `--dir` is the project root (default `.`).

`--mcp` adds, or on `remove` deletes, one `cg` entry under `mcpServers`: `{"command": "cg-mcp", "args": ["--db", "out/graph.db"]}`. Default path `<dir>/.cursor/mcp.json` (`--mcp-file` overrides). The entry is edited in place; other keys stay. Invalid JSON is left untouched. [mcp](mcp.md)

## install

`cg install` registers the MCP server under the key `cg`. `cg uninstall` removes it (and a cg-owned legacy `code-graph` entry). Both preview a diff and ask `apply N change(s)? [y/N]` unless `--yes`. `--dry-run` prints the diff and writes nothing.

| flag | meaning |
|---|---|
| `--host H` | `cursor`, `claude`, `claude-desktop`, `vscode`, `windsurf`, `codex`, `gemini`, `zed`, or `all`. Repeatable. Default: hosts already detected for the scope |
| `--project` | project config (default) |
| `--global` | user config. Requires `--db` (a global entry serves one graph), unless `--registry` |
| `--dir ROOT` | project root (default `.`) |
| `--db DB` | graph file. Project default: `<dir>/out/graph.db`. Not used with `--registry` |
| `--registry` | one global `cg` entry and no `--db`; the server reads the graph registry |
| `--migrate` | fold per-repo `cg-*` entries into the registry. Dry run unless `--apply` |
| `--apply` | with `--migrate`, write the registry and the host config (a `.bak` of each) |
| `--graphs FILE` | registry path for `--migrate` (default `~/.config/cg/graphs.toml`) |
| `--tools LIST` | allowlist stored as `--tools` ([Choosing tools](mcp.md#choosing-tools)) |
| `--portable` | `command` `cg-mcp` and `--db out/graph.db`, for a file committed to git |
| `--uninstall` | remove, on `cg install` |
| `--no-rules` | skip the agent rules. By default, project scope also writes a marked `<!-- cg:start -->` section in `AGENTS.md` and an `alwaysApply` `.cursor/rules/cg.mdc` telling agents to use cg first. A re-run replaces only that section, and `cg uninstall` removes it ([Install into a host](mcp.md#install-into-a-host)) |
| `--dry-run` | print the diff and write nothing |
| `--yes` | skip the prompt |

Exit 0 on success or when nothing changes. Exit 2 on invalid JSON or TOML (the file is left untouched), a refused host, `--global` without `--db` and without `--registry`, or when no host is detected. Exit 1 when the prompt is declined. `--migrate` without `--apply` only prints the plan.

`cg uninstall` takes the same flags. See [Install into a host](mcp.md#install-into-a-host).

## hooks

`install`, `uninstall` and `status` manage one block in `post-commit`, `post-checkout` and `post-merge`. Nothing is installed by default. The block sits between `# code-graph:start` and `# code-graph:end`. An older block between `# >>> cg hooks … >>>` and `# <<< cg hooks <<<` is rewritten on the next `install` and removed on `uninstall`. cg finds that directory with `git rev-parse --git-path hooks`, so `core.hooksPath` and worktrees apply. Linked worktrees share one hooks directory, and it holds one block, so the last `install` decides which root and `--db` it refreshes. A `core.hooksPath` outside the repository (shared by other repositories) gets a note at install time. Not a git repository: exit 2.

`--with-check` (or `--hooks pre-push`) also installs an opt-in `pre-push` hook that runs `cg check`. That hook is off unless requested, so the refresh hooks never block a push. A failing `cg check` fails the push. `--hooks` takes a comma-separated list when only some hooks should be written.

A missing hook becomes `#!/bin/sh` plus the block, mode `0755`. An existing shell hook keeps every other byte; the block is inserted immediately after the shebang, so a later `exit 0` cannot skip it. A second `install` replaces that block in place. A hook with no shebang, or a non-shell shebang, is left unchanged and reported as `skipped (not a shell hook)`. `uninstall` removes only the block and restores the original bytes. A file that then contains only the `#!/bin/sh` cg wrote is deleted.

The refresh block never calls `exit`. It backgrounds the refresh, discards its output, and ends with a succeeding command, so git is not blocked and a hook failure cannot fail the git command. `post-checkout` does nothing when `$1` equals `$2` (HEAD unchanged). `CG_NO_HOOKS=1` skips the block ([Configuration](configuration.md#environment-variables)). The command is the absolute `cg` next to the Python that ran `cg hooks install`, when that file exists; otherwise `'<python>' -m cg_code_graph.cli refresh '<root>' --db '<db>' --quiet`; otherwise `cg refresh …` when `cg` is on `PATH`. If none of those exists, the block does nothing. A block that still runs `-m codegraph.cli`, that still checks the pre-0.19 hook switch, or that still uses the old markers, is outdated: `cg hooks status` and `cg doctor` say so, and `install` rewrites it. Run `install` again after moving or recreating that environment.

`cg refresh ROOT --db DB` re-indexes when the checkout changed. Every run writes `<db>.refresh.pending`, then takes `<db>.refresh.lock` (non-blocking `flock`, or `msvcrt.locking` on Windows; the OS releases either if the process dies). If another refresh holds the lock, it prints `refresh already running; marked pending` and exits 0. The holder clears the flag before each pass and runs another pass while it is set again, at most three passes per run, so a burst of checkouts collapses into a few runs and a request that arrives mid-pass is not lost. When the database exists and ROOT is a git repo, cg hashes the path, mtime and size of every file from `git ls-files -c -o --exclude-standard`; if that matches `<db>.refresh.state` (written by the last successful refresh, together with the database's mtime), it prints `up to date` and exits 0. A rename, an added or deleted file, an edit, or a database rewritten by something else (`cg index`) re-indexes. When the graph has a recorded commit and at most 80 files changed, refresh re-indexes only those files (plus a one-hop context) into `<db>.refresh.tmp`. A larger change set, a missing commit, or a failed incremental pass falls back to a full index of ROOT. Not a git repo, or a workspace app root outside ROOT: always re-index. A full index uses the root, name and recorded `--python-root` / `--include-generated` flags from the database, or the CLI arguments when the database is new. Refresh refuses a 0-node result without replacing the database, then moves the file into place with an atomic rename. A workspace `apps:` list is indexed on that temporary path as well; per-app databases derived from it are moved next to the real `--db`. A combined graph from `cg link` (no `apps:`) is refused and left unchanged. Git's own `GIT_DIR` / `GIT_INDEX_FILE` and similar variables, which git sets for hooks, are ignored, so ROOT is always the repository indexed. The last run is written to `<db>.refresh.log`. Exit 0 means refreshed, up to date, or another refresh holds the lock; a failure or refusal is nonzero, and the refresh hooks ignore it.

| Flag | Meaning |
|---|---|
| `--dir` | project root for `hooks` (default `.`) |
| `--db` | graph file; required for `install`; stored absolute. Required for `refresh` |
| `--dry-run` | print the diff and write nothing |
| `--yes` | skip `apply N change(s)? [y/N]` |
| `--with-check` | also install the opt-in `pre-push` hook that runs `cg check` |
| `--hooks LIST` | comma-separated hooks to install; include `pre-push` to opt in |
| `--quiet` | `refresh` only: no stdout |
| `--name` | `refresh` only: project name when the database is new |

The database file and its sidecars (`<db>`, `<db>.*` and `<db>-*`, including `-wal` and `.refresh.*`) are left out of the fingerprint, so a database that lives inside ROOT and is not gitignored still reports `up to date` on the next run.

## pack and fetch

`cg pack --db DB [-o BUNDLE]` with no target writes a gzip tar with `manifest.json` (commit SHA, schema version, `cg` version, node count, SHA-256 of `graph.db`), the checkpointed database, and the `.cg-head` stamp when one exists. It also writes `BUNDLE.sha256`. A 0-node database is refused. A target, `--file`, `--diff` or `--since` switches `cg pack` to the context packer ([pack](#pack-context)).

`cg fetch [SOURCE] --db DB` restores that bundle. `--db` defaults to `out/graph.db`. `SOURCE` is a local file or directory, a `file://` path, or an `http(s)` URL (`--from` is the same). `--auth-env NAME` sends `Authorization: Bearer` from that environment variable; the token is never a flag. `--gh-repo owner/repo` downloads the latest successful Actions artifact named `--artifact` (default `code-graph`) with the `gh` CLI, or a GitHub Release asset when `--release-tag` is set. `--release-asset NAME` names that asset (default `code-graph.tar.gz`). If `gh` is missing or the artifact is absent, fetch exits 2 unless `--fallback-index` is set.

Restore checks the sidecar checksum when present, the manifest checksum, schema compatibility, and a non-zero node count. The destination is replaced with an atomic rename only after those checks pass. A failed restore leaves an existing `--db` unchanged.

`--refresh` runs `cg refresh` on `--root` (default `.`) after restore so the graph matches `HEAD`. `--fallback-index` runs `cg index` on `--root` when no prebuilt bundle is available, which is the one-command setup for a cloud agent. See [Cloud agent bootstrap](cloud-agents.md#prebuilt-graph).

## watch

`cg watch ROOT --db DB` runs the same refresh as the git hooks, once at start and again when sources change. A small change set is re-indexed incrementally. Install the optional backend with `pip install "cg-code-graph[watch]"`. Without it, cg polls a file fingerprint (`--poll` forces that path): `git ls-files` in a checkout, or a directory walk of source files outside git.

In a checkout, `.gitignore` applies because a refresh runs only when the `git ls-files` fingerprint changes. Outside git, the fingerprint is the source-file walk. Both backends ignore `.git`, `node_modules`, `vendor`, `build`, `dist`, `target`, `out`, `.next`, `.nuxt` and `.dart_tool`, and the database and its sidecars. Polling waits until two checks `--debounce` seconds apart see the same fingerprint (at most 30s) and then refreshes once. Before each refresh, cg waits while `index.lock`, `HEAD.lock`, `MERGE_HEAD` or a HEAD transition is in progress, so a branch switch is one refresh rather than a rebuild storm. If files change while a refresh runs, one more refresh follows, then cg waits for the next change. The run shares `<db>.refresh.lock` with `cg hooks`. Ctrl-C or SIGTERM prints `watch stopped` and exits 0.

| Flag | Meaning |
|---|---|
| `--db` | graph file (required) |
| `--name` | project name when the database is new |
| `--debounce` | seconds to let writes settle (default 1) |
| `--interval` | polling interval in seconds (default 2, minimum 0.2) |
| `--poll` | poll the file fingerprint instead of `watchfiles` |
| `--quiet` | pass `--quiet` through to each refresh |

## clean

Cache root: `$CG_CACHE`, else `%LOCALAPPDATA%\cg`, else `$XDG_CACHE_HOME/cg`, else `~/.cache/cg`. A directory left at the previous `codegraph` name is moved on first use. [configuration](configuration.md#environment-variables)

`doctor` prints size per kind. Paths under the root: `extractors/<language>-<lock hash>/`, `scip/<name>-v<N>-<project key>-<key>.scip` (and `.lock`), `scip/ra-config-<project key>-<hash>.json`, `scip/swift-v<N>-<build key>.lock`, `swift-build/<build key>/`, `ts/<project key>-v<N>-<fingerprint>.json`, `dart/<project key>-v<N>-<fingerprint>.json`, `projects/<project key>`. `v<N>` is the cache version. The project key is the first 12 hex digits of the SHA-256 of the resolved root.

| Invocation | Removes |
|---|---|
| `clean ROOT` | entries of that project and of projects indexed below it, every kind except extractors |
| `clean --stale` | older cache versions and layouts (names with no cache version or project key), `.tmp` files older than `CG_INDEXER_TIMEOUT` + 10 min, SCIP locks with no cache entry |
| `clean --all` | the cache root, extractors kept |
| `clean --all --extractors` | the cache root, including extractor installs |
| `--db DB` | that graph plus `-wal` / `-shm` / `-journal` (alone, the cache is left as-is) |
| `--dry-run` | paths and sizes only; `--json` is the same list |

Nothing outside the cache root is deleted except an explicit `--db`. Symlinks are removed, not followed. A lock a running cg holds is skipped. A non-SQLite `--db` is refused. If the root resolves to `/`, a drive root, `$HOME`, or a directory above `$HOME`, `clean` exits 2 and deletes nothing.
