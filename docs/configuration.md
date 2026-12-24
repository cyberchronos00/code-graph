# Configuration

code-graph indexes a project with zero configuration. A `.cg.yaml` (or `.cg.yml`) at the indexed root is optional. `.codegraph.toml` is read the same way when no YAML file is present; when both exist, YAML is the project file and `lossy` lists concatenate. The CLI, the MCP `index` tool and the visual view read it on every index.

## Precedence

Highest wins:

1. CLI flags (`--auto-refresh`, `--plans-dir`, `--jobs`, …)
2. `CG_*` environment variables
3. `.cg.yaml` / `.codegraph.toml`
4. Settings stored in the graph DB at index time
5. Built-in defaults

`auto_refresh` in `.cg.yaml` (`true`) turns on incremental refresh before CLI queries. `CG_AUTO_REFRESH=1` does the same and overrides the file. `--auto-refresh` on a query command overrides both. `CG_NO_AUTO_REFRESH=1` stops the MCP server from incrementally refreshing changed files; a stale graph is then marked possibly stale. CLI `--auto-refresh` and `CG_AUTO_REFRESH=1` still enable refresh even when `CG_NO_AUTO_REFRESH=1` is set.

## Project file

```yaml
version: 1
python:
  source_roots: [lib, tools/scripts]   # directories Python imports from; replaces detection ("." = the indexed root)
exclude: ["legacy/**", "*.generated.ts"]  # paths no plugin indexes and the coverage scan leaves out
include: [src/generated, build/api]   # directories indexed although a built-in skip leaves them out
skip_dirs:
  add: [fixtures_big]                  # more directory names to skip everywhere
  keep: [static]                       # directory names skipped by default that hold project code here
generated:
  paths: ["src/api/generated/**"]      # generated files detection misses (kept out of the graph, listed by coverage)
  vendored: ["third_party/**"]         # vendored copies of other projects
  keep: ["src/schema.gen.ts"]          # hand-maintained files a detection rule would classify
  include: false                       # true: index them, labelled attrs.generated
frameworks:
  add: [nest]                          # turn on a framework layer detection did not pick
  remove: [flutter]                    # turn off one that was detected
auth:
  extra_patterns: ["requireTenantMember", "withOrgScope"]   # guard names (regex) that count as auth
secret:
  extra_patterns: ["verifyStripeSignature"]                 # guard names that check a shared secret / signature
gates: config/gates.json               # gate scenarios file (cg index --gates)
auto_refresh: false                    # true: CLI queries refresh a stale graph before answering
plans:
  dir: docs/plans                      # plans directory (--plans-dir / --plans)
  text_mention_dirs: [src, templates]  # where plan checks look for text mentions of a planned name
viz:
  presets:                             # canned queries for the visual view's starter cards
    - {id: orders_writes, label: what writes the orders table, mode: reaches, specs: ["table:orders"]}
apps:                                  # workspace: one `cg index <root>` builds one combined graph
  - {name: api, root: apps/api, role: backend}
  - {name: web, root: apps/web, role: frontend, links: [api]}   # backends it calls (default: every backend)
  - {name: orders, root: ../orders-api, role: backend}          # absolute or ../other-repo is allowed
entry_points:                          # extra non-route entry-point conventions, merged with framework presets
  - {files: "jobs/*.py", class: Nightly, method: run, entry_kind: scheduled}
platforms:
  targets: [ios, android, web]         # build targets (default: detected)
  paths: {"src/win32/**": [windows]}   # files built only for some targets
  file_suffixes: true                  # React Native .ios.ts / .android.ts / .native.ts / .web.ts
  path_conventions: true               # C / C++ win/ unix/ posix/ directories and *_win.c names
  compile_commands: {linux: build-linux/compile_commands.json}  # one C / C++ database per target
  c_scip: {linux: build-linux/index.scip}  # optional prebuilt scip-clang index per target
  swift_index_stores: {ios: idx/ios}   # one Swift index store per SDK
  kotlin_scip: {android: idx/android.scip}  # one Kotlin SCIP index per KMP target
  jvm: jvm                             # plain KMP jvm(): jvm (default) or desktop
  processes: {"src/main/**": main}     # Electron / Tauri process roles (bridges.md)
rust:
  targets: off                         # extra rust-analyzer runs: auto (default), off, or [windows, macos]
protocols:
  external: ["kafka:audit.*"]          # <protocol>:<name glob> handled outside the analysed repos
  contracts: ["../idl/protos"]         # extra .proto / .thrift directories or files
jobs:
  wrappers:                            # project job-queue wrappers (#135)
    - {call: JobRunner.enqueue, framework: rq, arg: 1}
    - {decorator: OnJob, framework: bull, name: name, queue: queue}
surface:
  ignore:                              # accepted `cg surface` findings; reason is required
    - {finding: unguarded, path: "app/Http/Controllers/HealthController.php", reason: public health probe}
lossy: [squash, "toDisplay*"]          # extra lossy-transform names / globs for `cg roundtrip` (also `.codegraph.toml`)
diff_impact:
  deep_paths: ["src/billing/**", "Ledger"]   # `cg diff-impact`: matching symbols get 2 hops
  siblings: true                             # `cg diff-impact`: add the `Siblings not changed` section by default
  duplicates: true                           # `cg diff-impact --overlay` / `cg verify`: possible duplicates of new symbols
  siblings_limit: 10                         # `cg diff-impact` / `cg verify`: siblings shown, strongest first (0: all)
boundaries:                                  # `cg check --diff`: from glob must not import forbid glob
  - {from: "app/api/**", forbid: "app/db/**", message: "API talks to services, not the DB", severity: error}
forbidden_imports:                           # alias of boundaries (same rule shape)
  - {from: "src/ui/**", forbid: "src/internal/**"}
```

Comments in the file are the meanings. Flags and env vars that override a key:

| key | override |
|---|---|
| `python.source_roots` | `cg index --python-root DIR` (repeatable) |
| `generated.include` | `cg index --include-generated` |
| `auth.extra_patterns` | `--auth-pattern` |
| `gates` | `cg index --gates FILE` |
| `plans.dir` | `--plans-dir DIR` / `--plans DIR` |
| `viz.presets` | `cg serve --presets FILE` |
| `apps` | `cg index --no-apps` indexes the root as one project |
| `rust.targets` | `CG_RUST_TARGETS` (takes precedence; [Rust, C and C++](native.md)) |
| `diff_impact.deep_paths` | `cg diff-impact --depth N` (deep paths get at least 2; [Review scope](diff-impact.md#depth-and-deep-paths)) |

`surface.ignore` entries need a `reason` (`cg config validate` rejects one without) and are read from the file at query time ([Attack surface](surface.md#ignores)). `include` walks only the path down to those directories; `exclude` still applies inside them. `skip_dirs.keep` also lets a walk into a hidden directory such as `.storybook`. Framework plugin names (`config.FRAMEWORK_PLUGIN_NAMES`) are `laravel`, `nuxt`, `django`, `fastapi`, `flask`, `flutter`, `nest`, `nextjs`, `express`, `astro`, `goweb`, `sveltekit`, `aspnetcore`. Other preset names such as `djangorestframework`, `django-ninja` and `spring` also work, and aliases such as `nestjs`, `next`, `fastify`, `drf` are accepted. `platforms.targets` accepts `windows`, `linux`, `macos`, `ios`, `android`, `web`, `jvm`; `unix` and `native` work in `platforms.paths`. Details: [Python](python.md), [Generated files](generated.md), [Platforms](platforms.md).

The settings are stored with the graph, so `cg serve`, `cg routes`, `cg plan` and the MCP server read plans, auth patterns and presets from the DB without repeating the flags.

`cg config show [ROOT]` prints each effective value and where it comes from (flag, `.cg.yaml` / `.codegraph.toml`, preset or detection); `--json` prints the same as data. `cg config validate [ROOT]` checks the file and exits 2 when it is invalid. Unknown top-level keys are kept and listed under `stats.config.ignored_keys`; validate suggests a likely typo (`skip_dir` → `skip_dirs`).

## Graph DB aliases

A repo whose own graph covers only one side (a frontend whose `out/graph.db` has no backend code) can name the other
graphs, so agents and people do not mistake "not in this graph" for "does not exist":

```yaml
dbs:
  front: out/graph.db                    # this repo only
  api: ~/.cache/cg/api/graph.db          # a fetched backend graph ($VARS and ~ are expanded)
  linked: out/front+api.db               # `cg link` of both: pages -> routes -> tables
default_db: linked                       # what a command without --db uses
```

- Paths are relative to the repo root (the git top level of where you run, or `--root`).
- `--db ALIAS` works wherever `--db` does (`search`, `impact`, `verify`, `diff-impact`, …); a path still works.
- `default_db` is used by read commands without `--db`; commands that write their DB (`index`, `link`, `refresh`,
  `watch`, …) never fill it in.
- When `search`, `snippet`, `node`, `impact`, `readers` or `writers` find nothing, the other aliases are checked:
  `hint: 'Ledger::post' is not in front; found in api (use --db api)`.
- MCP: every tool takes `db="ALIAS"`, `graphs` lists the aliases, a miss carries the same hint (structured `hint`),
  and a server started without `--db` serves `default_db`.
- `cg config show` lists each alias with `exists` / `missing`; `cg config validate` rejects a `default_db` that is
  not an alias.

## Apps and workspace

`cg index <root> --db out/mono.db` indexes each app into `out/mono.<app>.db` and writes **one** combined `out/mono.db` for every app. Per-pair databases are not written. With a single app, `out/mono.db` is that app's graph.

Each app is indexed with the workspace root `.cg.yaml` merged into that app's own `.cg.yaml`. Lists such as `exclude`, `auth.extra_patterns` and `entry_points` concatenate (root first); mappings merge, and the app wins on a scalar conflict. Root `exclude` / `include` globs that start with the app root are rewritten relative to that app (`apps/api/legacy/**` becomes `legacy/**`). `apps` and `dbs` stay on the workspace root. The root file's `apps` decides what is indexed. `root` is relative to the workspace, or absolute, or `../other-repo`, so separate checkouts can share one config. A missing directory is rejected with the same message as a missing in-repo root. A frontend linked to two backends is one combined graph, not one graph per pair.

`role` is `backend` (publishes routes, and may call other backends) or `frontend` (calls servers, does not publish routes). `links:` on a frontend is the allow-list of backends it calls; omit it to call every backend. Client calls in every app are matched against every other backend, including backend-to-backend HTTP.

```bash
cg index . --db out/workspace.db
```

The same merge from graphs you already built is `cg link --repo` ([workspace](cli.md#workspace)). An id shared by two apps is stored as `repo:` plus the original id. `orders:Order` selects one app; `Order` matches every app that defines it.

## Framework presets

A detected language or framework brings a preset from `cg_code_graph/presets/*.yaml`:

| preset | what it adds |
|---|---|
| `common` | auth and secret name patterns, shared skip directories |
| `php`, `python`, `typescript`, `dart`, `rust`, `c_cpp`, `kotlin`, `java`, `swift` | per-language skip lists |
| `laravel` | auth and signature middleware, plan prefixes, text-mention dirs, console entry points (`Console/Commands` `handle`, `Artisan::command`, `Schedule::command` / `Schedule::job`) |
| `django`, `djangorestframework`, `django-ninja` | view access decorators, DRF permissions, ninja auth; Django management commands (`management/commands/*.py` `Command.handle`) and Celery `periodic_task` / `db_periodic_task` |
| `nest`, `nextjs`, `express`, `nuxt` | Nest guards, Next.js auth helpers, Express-family middleware, Nuxt session helpers; the Express preset also lists `session_only` middleware (`session()`, `cookie-session`), which creates a session but is never an auth guard |
| `react-router` | React Router and Remix route modules (`presets/react-router.yaml`) |
| `angular` | Angular route guards (`presets/angular.yaml`) |
| `spring` | Spring Security method annotations and `SecurityFilterChain` guard names (`presets/spring.yaml`) |
| `axum` | `route_layer` / `layer` with `from_fn` middleware, and extractor auth such as a `Claims` or `AuthUser` handler argument |
| `actix-web` | App / scope `.wrap` middleware and `.guard` route guards, plus `Identity` / `AuthUser` extractors |

A guard matches on its name, ignoring namespace and arguments (`auth:sanctum`, `AuthGuard('jwt')`). Project guards match the shared name pattern or `auth.extra_patterns`. The same `auth.extra_patterns` select inline Laravel checks (`$this->assertCanManage($order)`) when the project is indexed. Merge order: `common`, languages, frameworks, `.cg.yaml`, then flags. `cg coverage` and `cg routes` name which presets and patterns matched. `cg config show` lists every preset value with its source, including each `entry_points` convention.

Framework presets name non-route entry points as a file glob plus a class and method, a decorator, or a call. A project adds its own under `.cg.yaml` `entry_points`. A matching method becomes an entry point (`scheduled`, `cli_command`, …); a convention with `node_kind: command` also emits a `command:` node. `cg config show` lists the applied conventions and whether each came from a preset or from `.cg.yaml`.

## Settings accessors and HTTP wrappers

```yaml
settings:
  accessors:                       # #181: project accessors that read or write a setting by string key
    - {name: shopFlag, key_arg: 1, kind: read, namespace: shop, store: options}
    - {name: saveShopFlag, key_arg: 1, kind: write, namespace: shop}
  exclude: [helperName]            # detected accessors to ignore
http_wrappers:                     # #119: project HTTP wrappers; a list, or {wrappers: [...], exclude: [...]}
  wrappers:
    - {name: fetchList, url_arg: 0, method: GET, base_prefix: api}
    - {name: request, url_arg: 1, method_arg: 0}
```

`settings.accessors` entries add to the presets and detected accessors (see [settings and feature flags](php.md#settings-and-feature-flags-181)). `http_wrappers` entries name wrappers that detection misses and set the URL argument, the method argument or a fixed method, and the base prefix (see [HTTP wrappers](ts-frameworks.md#http-wrappers-119)).

## Gate scenarios

A gates file names scenarios and the settings that are true in each (`examples/bookstore.gates.json`):

```json
{"scenarios": [{
  "name": "new_inventory",
  "description": "free text",
  "setting_accessors": ["getSetting"],
  "true_settings": ["features.new_inventory.enabled"],
  "false_settings": []
}]}
```

Index with `--gates FILE`, then query with `reaches … --gate auto` (or `none`, or a scenario name). Each item reports `gate_status`: `live`, `gated_target` or `gated_entry`. Beta: one scenario per index (the first one).

Rust, C and C++ scenarios can also switch Cargo features, `cfg` atoms and macros. Atoms the scenario does not mention stay unknown, and unknown code stays live. Example: `examples/native.gates.json`.

```json
{"scenarios": [{"name": "minimal_build",
  "features_off": ["kv-core/fs"], "cfg_true": ["unix"], "cfg_false": ["windows"],
  "defines_on": ["NDEBUG"], "defines_off": ["RB_THREADSAFE"]}]}
```

## Viz presets and starter queries

Starter cards are built in this order: `serve --presets FILE` or `viz.presets`; sample presets for the bundled apps whose targets exist; then starter queries derived at index time (an unguarded write route, the most-written and most-read tables, the busiest connection and env key, the widest page, the most-called functions). `cg link` and a workspace `apps` index record those input starters (prefixed by repo) plus cross-app starters: a frontend page that reaches a backend table, and client endpoints that matched no route. `cg starters --db DB` and the MCP `starters` tool list them.

```json
[
  {"id": "warehouse_reaches", "label": "what reaches the warehouse connection", "mode": "reaches",
   "specs": ["connection:warehouse", "table:warehouse_stock"]},
  {"id": "report_page_tables", "label": "report page -> tables", "mode": "downstream",
   "specs": ["page:/reports/:id"], "sinks": ["table", "column"]},
  {"id": "plan_preorders", "label": "plan overlay: pre-orders", "mode": "plan", "specs": ["preorders"]}
]
```

`mode` is `reaches`, `impact`, `downstream`, `path` or `plan`.

## Environment variables

Every `CG_*` name this release reads:

| variable | effect |
|---|---|
| `CG_AUTO_REFRESH=1` | CLI queries incrementally refresh a stale graph before answering (same as `--auto-refresh`) |
| `CG_CACHE=DIR` | cache root (else `%LOCALAPPDATA%\cg` on Windows, `$XDG_CACHE_HOME/cg`, `~/.cache/cg`). `cg clean` empties it ([clean](cli.md#clean)) |
| `CG_CARGO` | `cargo` binary when it is not on `PATH` ([native](native.md#environment-variables)) |
| `CG_CFAMILY=0` / `1` | disable or force the C/C++ plugin ([native](native.md#environment-variables)) |
| `CG_CHECK_UPDATES=1` | opt-in newer-release check: `cg doctor` / `cg --version --check-updates` may ask PyPI (cached 24 h). Default is offline ([CLI reference](cli.md)) |
| `CG_COMPDB` | `compile_commands.json` or its directory ([native](native.md#environment-variables)) |
| `CG_CSHARP_SCIP=1` | run scip-dotnet (opt-in; it runs `dotnet restore`). [C# exact mode](csharp.md#exact-mode) |
| `CG_CSHARP_SCIP_FILE` | prebuilt scip-dotnet index |
| `CG_C_MASK_ANNOTATIONS=0` | do not blank C/C++ annotation macros (`FOO_API`) before parsing |
| `CG_C_MAX_MACRO_REFS` | references kept per C/C++ macro expansion site (default 8) |
| `CG_C_SCIP=0` | force the C/C++ heuristic layer |
| `CG_C_SCIP_FILE` | prebuilt scip-clang index |
| `CG_DOTNET` | `dotnet` binary when it is not on `PATH` ([C#](csharp.md#environment-variables)) |
| `CG_EXCLUDE_DIRS` | extra C/C++ directory names to skip (comma-separated) |
| `CG_GHIDRA=1` | opt-in Ghidra headless for native binaries (`cg index --ghidra`) |
| `CG_GHIDRA_HOME` | Ghidra install directory (`analyzeHeadless` is also taken from `GHIDRA_HOME` or `PATH`) |
| `CG_GHIDRA_TIMEOUT` | Ghidra headless timeout in seconds (default 180) |
| `CG_GO` | `go` binary when it is not on `PATH` ([Go](go.md#exact-mode)) |
| `CG_GO_SCIP=0` | force the Go heuristic layer. Exact mode is on by default when `go` and `scip-go` are installed ([Go exact mode](go.md#exact-mode)) |
| `CG_GO_SCIP_FILE` | prebuilt scip-go index |
| `CG_GRAPHS` | graph registry TOML path (else `~/.config/cg/graphs.toml`) |
| `CG_INCLUDE_DIRS` | C/C++ directory names to index even when a skip list would omit them (comma-separated) |
| `CG_INDEXER_TIMEOUT` | exact-indexer timeout in seconds (default 3600) |
| `CG_JAVA_SCIP=1` | run scip-java on the Gradle / Maven build (opt-in; it runs the build and can clean build caches). One run per project root, shared with Kotlin ([Java exact mode](java.md#exact-mode)) |
| `CG_JAVA_SCIP_FILE` | prebuilt scip-java index. Wins over `CG_KOTLIN_SCIP_FILE` when both are set |
| `CG_JOBS=N` | extraction workers for `cg index` (Python parse workers; Kotlin / Swift / Java / Go / C# parse threads; PHP / Dart file shards). Unset: `min(CPU count, 8)`. `1` forces sequential execution. Fewer than 24 files stay sequential. `--jobs N` on `cg index` overrides this for one run. TypeScript stays one program; Rust module discovery stays sequential. Also passed to scip-clang when set ([native](native.md)). The removed `CODEGRAPH_JOBS` name is ignored |
| `CG_KOTLIN_SCIP=1` | same scip-java run as `CG_JAVA_SCIP=1`. Either opt-in starts the one run ([Kotlin exact mode](kotlin.md#exact-mode)) |
| `CG_KOTLIN_SCIP_FILE` | prebuilt scip-java index for Kotlin when `CG_JAVA_SCIP_FILE` is unset |
| `CG_LIBINDEXSTORE` | `libIndexStore` path for Swift exact mode ([Swift](swift.md)) |
| `CG_MAX_FILE_BYTES` | skip larger C/C++ files (default 30 MiB) |
| `CG_MCP_TOOLS=LIST` | tools `cg-mcp` lists: `core`, names, globs, `-name`. Unset or empty means all ([Choosing tools](mcp.md#choosing-tools)) |
| `CG_NODE=PATH` | JavaScript runtime for the TypeScript extractor (Node.js or Bun; a path or a name on PATH); else `node`, then `bun` on PATH ([Installing and updating cg](install.md#javascript-runtime)) |
| `CG_NO_AUTO_REFRESH=1` | MCP answers do not incrementally refresh changed files; a stale graph is marked possibly stale instead |
| `CG_NO_CACHE=1` | disable the TS, Dart and native SCIP caches (keyed by file content) |
| `CG_NO_CARGO=1` | skip `cargo metadata` ([native](native.md#environment-variables)) |
| `CG_NO_HOOKS=1` | git hooks installed by `cg hooks` do nothing for that command ([CLI reference](cli.md#hooks)) |
| `CG_NO_STALE_CHECK=1` | MCP tool replies skip the staleness `index note:` ([MCP server](mcp.md#staleness)) |
| `CG_NO_UPDATE_CHECK=1` | hide the newer-release notice even when the check is opted in ([CLI reference](cli.md)) |
| `CG_NO_USAGE_LOG=1` | do not append MCP tool calls to the usage log |
| `CG_OUTPUT=compact` | short agent summary for `search`, `snippet` and `impact` (same as `--compact`) |
| `CG_OVERLAY=1` | answer CLI / MCP queries from the graph plus files changed in the checkout ([Review scope](diff-impact.md#overlay)) |
| `CG_OVERLAY_FAIL` | tests: force the overlay fallback path |
| `CG_RUST_ANALYZER` | `rust-analyzer` binary when it is not on `PATH` |
| `CG_RUST_BUILD_SCRIPTS=1` | let rust-analyzer run build scripts and proc-macros |
| `CG_RUST_SCIP=0` | force the Rust heuristic layer |
| `CG_RUST_SCIP_FILE` | prebuilt rust-analyzer SCIP index |
| `CG_RUST_TARGETS` | extra rust-analyzer runs: `auto` (default), `0`, or a platform / triple list. Overrides `.cg.yaml` `rust.targets` |
| `CG_SCIP_CLANG` | `scip-clang` binary when it is not on `PATH` |
| `CG_SCIP_DOTNET` | `scip-dotnet` binary when it is not on `PATH` |
| `CG_SCIP_GO` | `scip-go` binary when it is not on `PATH` |
| `CG_SCIP_JAVA` | `scip-java` launcher path (one path, or several joined by the OS path separator) |
| `CG_STALE_TTL` | seconds to cache the MCP changed-file set (default 5) |
| `CG_SWIFT` | `swift` binary when it is not on `PATH` |
| `CG_SWIFT_INDEX=1` | SwiftPM: `swift build --enable-index-store` for exact mode |
| `CG_SWIFT_INDEX_ROOT` | checkout path recorded in a handed-off Swift index store |
| `CG_SWIFT_INDEX_STORE` | existing Swift index store (Xcode DerivedData, CI) |
| `CG_USAGE_LOG=PATH` | MCP usage JSONL path (else `<cache root>/usage.jsonl`). [Usage log](mcp.md#usage-log) |

The `CODEGRAPH_*` names were removed in 0.19.0: rename `CODEGRAPH_<NAME>` to `CG_<NAME>`, and rename `CODEGRAPH_CACHE` and `CODEGRAPH_CACHE_DIR` to `CG_CACHE`.
