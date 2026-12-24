# Changelog

All notable changes to code-graph are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html). While the version is 0.x, minor releases may change
commands, output and the graph schema; such changes are listed under **Changed**.

## [Unreleased]

## [0.52.1] - 2026-12-24

### Fixed
- `cg serve --db PATH` exits 1 with a plain error when `PATH` is missing, is not a file, or is not an initialized code-graph database, instead of printing a traceback or leaving a 0-byte file behind.

### Changed
- Onboarding docs match 0.52.0: Quick start uses the sample database it creates (`out/api.db`) for the serve and agent steps, shows current `reaches` output and `cg link` JSON keys, numbers its steps, and adds a short key for confidence labels and entry points. Install, cloud-agent, and visual-view pages gained verification, upgrade, and troubleshooting notes.
- Technical reference docs match 0.52.0: `schema.md` lists the `node_entry_live` and `gate_predicates` tables, the `edges.gate` column, and the newer edge and node kinds; `cli.md` documents the missing flags and adds exit codes and output formats; `configuration.md` lists the `CG_*` environment variables, the framework names, and the precedence order; `mcp.md` groups the tools by workflow and lists their parameters and defaults. Internal change notes were removed from `live-web-targets.md` and `csharp.md`. `tests/test_docs_drift.py` checks the reference pages against the CLI, MCP tools, schema, config keys, and environment variables.
- Docs site: regrouped sidebar that lists every docs page and highlights the active one, Prev/Next links that follow the sidebar order, working "Edit this page" links, in-page anchors that match generated heading ids, readable inline links, inline code that wraps on narrow screens, a wide article column, a light-mode hero scrim, a wrapping "On this page" list, search that finds the visual view for "serve", a version badge and changelog link, and `/llms.txt`, `/llms-full.txt`, and `/sitemap.xml`.

## [0.52.0] - 2026-12-24

### Added
- Visual view polish (#82): `cg serve` opens on a search-first starter strip (`N files · M symbols` from `/api/stats`), a single-row toolbar, layered impact columns with caller clusters, a floating inspector, and keyboard / WCAG AA contrast in light and dark themes. `/api/graph`, `/api/node`, `/api/presets` and `/api/search` stay compatible. `viz-export` and `viz-plan` reuse the same `app.js` / `app.css`.
- Live web targets (#127): `cg sourcemaps` rebuilds original sources from JS bundles and source maps (`webpack://` normalisation, dedupe, skip `node_modules`, path-traversal refusal, `manifest.json`); a missing map falls back to the minified bundle with `attrs.minified = true`. `cg import-traffic` reads Burp XML, ZAP HAR / API JSON, and Caido JSON / HAR (localhost Caido API only) into `observed_route` nodes and never sends traffic to a target. `cg observed-routes` links those routes to frontend call sites and lists observed-but-unlinked routes and unobserved client calls. `cg client-flows` reports `dom-xss`, `open-redirect`, and `tainted-fetch` paths labelled exact / resolved / heuristic. `cg live-web` is the combined report. MCP: `observed_routes`, `client_flows`, `live_web`. Authorized security testing only. See [live web targets](docs/live-web-targets.md).
- Native binaries and OS libraries (#128): PE import / export tables (`binary:<path>`, `library:<dll>#<symbol>`, `export:<path>#<symbol>`) with optional `pefile` and a stdlib PE fallback; ELF / Mach-O via optional `lief`. Source edges (`CALLS_LIBRARY`, `LOADS_LIBRARY`, `IMPORTS`) from C/C++ `LoadLibrary` / `GetProcAddress` / `#pragma comment(lib)`, C# P/Invoke, Python `ctypes` / `cffi`, COM `CoCreateInstance` CLSIDs, Rust `#[link]` / `extern "C"`, and Go `cgo_import_dynamic` / `syscall`. `cg dfir` / `cg os-apis` (MCP `dfir`) query curated API categories and match graph binaries to on-disk files by name and SHA-256. Optional Ghidra headless (`--ghidra`, `CG_GHIDRA_HOME`) degrades cleanly when absent. See [native binaries](docs/native-binaries.md).

### Fixed
- Installer CI Windows steps no longer use `shell: ${{ matrix.shell }}` (rejected by GitHub Actions YAML validation); PowerShell and pwsh steps are split with literal `shell:` values.

## [0.51.0] - 2026-12-24

### Added
- State data-flow and async-race heuristics (#88): construction edges (`INSTANTIATES`, Compose `CALLS`, JSX / Vue `RENDERS`) record the enclosing `if` / `switch` / `when` / `match` / `v-if` branch; `cg impact` and `cg tests` follow them and `impact` prints the branch. Stored properties and framework state (`@State`, `@Binding`, `@Published`, `@AppStorage`, `@Observable`, Kotlin `mutableStateOf` / `StateFlow`, React `useState`, Vue `ref` / `reactive`) are `READS_PROP` / `WRITES_PROP`; `cg writers` / `cg readers` accept `Type.prop`. `cg roundtrip Type.prop` reports lossy writes (built-in clamp / min / max / round / floor / ceil / truncating casts / quantize / `fit*` names, plus `.cg.yaml` or `.codegraph.toml` `lossy` and `@cg-lossy`) that seed UI state, with a `write -> lossy -> store -> read -> seed` path and un-narrowed ranges. `cg lint async-state` runs `stale-async-result`, `incomplete-cache-key`, `two-writers` and `echo-suppression`. Findings are labelled `heuristic` in text and JSON, MCP tools are `roundtrip` and `lint_async_state` (`format=json`), and these checks add no call edges. Hermetic fixtures cover Swift, Kotlin, TypeScript/React, Vue and Python, including negative cases. Public-repo precision samples were not re-run in this change. See [CLI](docs/cli.md#heuristics) and [configuration](docs/configuration.md).
- `cg parity --structure` (#93): unmatched symbols are also scored by graph uses — HTTP / route / endpoint targets normalized by method and path, tables and config keys, `i18n:` localization keys (`USES_I18N`), shared strings (analytics events, deep-link schemes, notification channels), `CALLS` overlap of already-paired symbols, and `NAVIGATES_TO` / `RENDERS` screens. A pair needs a minimum score and mutual-best matching, so a truly missing symbol stays missing. High-confidence pairs teach suffix / prefix rewrites (`Coordinator` → `Navigation`); `--write-map` / `--save-map` exports inferred pairs in `--map` format. Inferred matches stay in their own text section and JSON `inferred` list, with evidence and a confidence score. `--name-only` (and the default without `--structure`) keeps the original name-based output. Fixture coverage is hermetic; Bitwarden / Element X false-missing rates were not re-measured in this change. See [parity.md](docs/parity.md).
- Packaging part 2 (#98): installer CI (`.github/workflows/installer-ci.yml`) runs `install.sh` on Python 3.11–3.13 slim images and macOS, and `install.ps1` on Windows PowerShell 5.1 and 7 (uv, pipx, fallback). `install.sh --with kotlin` / `cg setup kotlin|java` install a user-directory Temurin JDK, the coursier launcher, and scip-java when those tools are missing. `--with swift` / `cg setup swift` install swiftly and a Swift toolchain on Linux, with a manual fallback. The newer-release notice is opt-in (`CG_CHECK_UPDATES=1` or `--check-updates`, cached 24 h); the default CLI stays offline. `cg setup --prune` keeps extractor installs whose `.last_used` stamp is within `--max-age-days` (default 30); `--all` force-prunes every non-current install. `cg doctor <root>` recognises Gradle convention-plugin Android modules and resolves a Kotlin version from module build files or `gradle/libs.versions.toml`.
- Indexing speed (#123): `cg index --jobs N` overrides `CG_JOBS`. Node and edge attrs are written as compact JSON. `cg_code_graph.core.graph_diff` compares two graph DBs (nodes, edges, attrs) ignoring timings. `--profile FILE.prof` writes a binary cProfile dump. TypeScript stays one extractor program so cross-file HTTP helper expansion stays identical for every `CG_JOBS` value.
- C# language plugin, scip-dotnet exact mode, and ASP.NET Core preset (#165, closes #163): tree-sitter-c-sharp extracts namespaces (block and file-scoped), classes, records, structs, interfaces, enums, methods, constructors, and properties. Partial classes merge. Calls bind by receiver type, `using` / `global using`, same namespace, then name. `.sln` / `.slnx` / `.csproj` detection and `.csproj` project references are module boundaries. Exact mode is opt-in (`CG_CSHARP_SCIP=1`) because scip-dotnet runs `dotnet restore`; a `--scip` file with `.cs` documents is consumed by this plugin. ASP.NET Core controllers, minimal APIs, `MapGroup`, `[Authorize]` / `RequireAuthorization`, DI `BOUND_TO` / `INJECTS`, EF Core tables, `BackgroundService`, HttpClient / Refit, and xUnit / NUnit / MSTest `TEST_HTTP` are extracted. `cg doctor`, `cg coverage`, `cg setup csharp`, and `install.sh --with csharp` cover the new language. Sample: `examples/bookstore-aspnet`. See [C#](docs/csharp.md).
- Astro integration routes, i18n domains / fallback, and Svelte islands (#171, closes #167): literal `injectRoute({ pattern, entrypoint })` in `astro.config.*` and local integrations becomes a page; `@astrojs/starlight` docs collection entries are pages and sidebar links are navigation; `i18n.domains`, `fallback`, `fallbackType` and `routing: 'manual'` are recorded on localized routes; `.svelte` islands in `.astro` pages RENDERS the component with `client:*` attrs and keep the island’s HTTP calls and stores. See [TS frameworks](docs/ts-frameworks.md#astro).

## [0.50.0] - 2026-12-24

### Added
- Localization and resource-key reference tracking (#312): locale / resource catalogs become `i18n:<key>` nodes and literal lookups become `USES_I18N` edges. Catalogs now include JSON and YAML i18n bundles, Android `strings.xml` (`<string>` and `<plurals>`), Apple `.strings` / `.xcstrings`, Flutter `.arb`, and PHP / Laravel `lang` arrays, alongside the existing Nuxt locale files. Lookups include `t` / `$t` / `i18n.t` / `useTranslations()` / `formatMessage`, `R.string` / `R.plurals` / `stringResource`, `String(localized:)` / `NSLocalizedString` / `LocalizedStringKey`, Flutter `AppLocalizations` / `l10n` / `.tr()`, Laravel `__` / `trans` / `@lang`, and Python `gettext` (`_()` only in a file that imports a translation helper). `cg search`, `impact` / MCP `callers`, and `cg pack` list the keys. When catalogs exist, a referenced key missing from the default locale is `undefined` and a defined key with no code use is `orphaned`. `cg check --diff` reports `missing_i18n_key`, `removed_i18n_key`, and `orphaned_i18n_key`; a repo with no locale files emits none of those findings. See [schema](docs/schema.md#node-kinds) and [CLI](docs/cli.md#check).
- Symbol-level branch overlap and conflict preview (#311): `cg overlap` and MCP `overlap` compare two or more git branches (or `--all` / `--pattern` local branches) against `--base` (default auto-detected `main` / `master`). Each branch is diffed from `merge-base(base, branch)` and hunk lines map to enclosing graph symbols. The reply distinguishes direct symbol overlap, 1-hop caller / callee / contract overlap, and benign same-file edits on unrelated symbols, then suggests a deterministic merge order and flags pairs to rebase and re-test together. `--format text|json`, `--db`, `--auto-refresh`. See [CLI](docs/cli.md#overlap).
- Shared-primitive and reusable-helper discovery (#310): `cg primitives` and MCP `primitives` rank high-centrality helpers, wrappers, UI components, stores and base classes by fan-in (distinct calling files / modules and call / import / render / extends edges). Each row reports export status, a brief signature, file:line and inferred category tags (`http_api`, `ui_component`, `state_store`, `db_query`, `auth`, `formatting`, `utility`) from graph edges, node kinds and structural metadata. `--path`, `--kind`, `--category`, `--query`, `--limit`, `--min-callers`, `--format text|json`, `--auto-refresh`. `cg pack` adds a compact "existing primitives in this area" section that stays inside `--budget`. See [CLI](docs/cli.md#primitives).
- Compact graph-generated repo orientation (#309): `cg onboard` and MCP `onboard` emit a deterministic architectural map of an indexed repository inside `--budget` tokens (default 1200). Sections cover stack and freshness (languages, frameworks / presets, file and symbol counts, git SHA), top-level module roles and sizes, entrypoints / routes / pages / stores / jobs, high-fan-in hub files and shared primitives, and test roots with runners detected the same way as `cg tests-for`. `--format markdown|json`, `--output PATH`, `--db`, and `--auto-refresh`. See [CLI](docs/cli.md#onboard).
- Enum and discriminated-union branch detection (#308): `cg branches <EnumSymbol>` and MCP `branches` list every `switch` / `when` / `match` / chained-equality site over an enum, sealed type or string / discriminated union. Each site reports explicit cases, declared cases that are missing, and whether a `default` / `else` / `_` catch-all is present. `--catch-all-only` keeps those sites. Languages: TypeScript, Python, Swift, Kotlin, Dart, Rust, Go, PHP, and Java / C# enums where they appear. `cg check --diff` emits `enum_catch_all` when a newly added case is not handled explicitly and falls into a catch-all (or is missing). See [CLI](docs/cli.md#branches).
- Deterministic pre-PR diff gate (#307): `cg check --diff [REF_OR_RANGE]` and `cg check --since <sha>` report high-signal structural issues introduced by a change: unupdated callers after a signature or rename, dangling references, newly dead exports, cross-layer contract drift, new dependency cycles, `.cg.yaml` `boundaries` / `forbidden_imports` (`from` glob → `forbid` glob, optional message and severity), and modified production logic with no mapped covering test. The reply includes an affected-test summary (tests and runner commands) from `tests-for`. `--fail-on error|warning|none` and `--format text|json|sarif` (SARIF 2.1.0). `--auto-refresh` re-indexes stale files first. Existing `cg check` without `--diff` / `--since` is unchanged. MCP `check(diff=..., since=...)` runs the same gate. See [CLI](docs/cli.md#check) and [configuration](docs/configuration.md#project-file).
- Token-budgeted context packing (#306): `cg pack <target>` and MCP `pack` assemble a deterministic context slice inside `--budget` tokens (default 4000). Inputs are a symbol, `--file`, `--diff` (working tree, staged, or a range) or `--since SHA`. Priority is the target definition / body (or diff hunks and enclosing symbols), then 1-hop callers, callees, types / interfaces and route / API / schema contracts (signatures first, snippets if budget remains), then covering tests from `tests_for` and nearby high-reuse helpers. The reply reports `tokens_used`, omitted counts and `truncated_sections`. A concise `confidence` object (exact vs heuristic extraction, completeness, graph freshness) is on `pack` and on `impact` / `callers` / `search` JSON and MCP structured replies. `cg pack --db` with no target still writes a prebuilt graph bundle. See [CLI](docs/cli.md#pack-context).
- Affected-test mapping (#305): `cg tests-for` and MCP `tests_for` map `--diff` (working tree, staged, or a range such as `main..HEAD`), `--since <sha>`, `--symbol` and `--file` to covering tests. The reverse walk follows calls, imports, type / interface references, routes, views / components and test-file edges up to `--depth`. Each test records why it matched (`direct_call`, `direct_import`, `transitive_caller`, `same_module_test`, `snapshot_or_ui`) and the shortest hop distance. Production symbols with no reaching test are listed as `uncovered_symbols`. `--format paths|runner|json` (plus a text summary) emits runner-ready commands when the project names pytest, Vitest / Jest, `go test`, Cargo, PHPUnit / Artisan, Gradle, Swift / xcodebuild, or Dart / Flutter. See [CLI](docs/cli.md#tests-for).
- Native git-HEAD staleness and incremental re-indexing (#304): the graph DB stores `git_head`, `git_ref`, `indexed_at` and a per-file `files` table (path, mtime_ns, size, content hash). `cg status` reports fresh / stale, HEAD vs indexed HEAD, dirty working tree, and changed / added / deleted / untracked counts. `cg index --incremental` re-extracts only the changed files. Query commands take `--auto-refresh` (also `CG_AUTO_REFRESH=1` or `.cg.yaml` `auto_refresh: true`). `cg watch` polls non-git directories as well as git checkouts. MCP `status` and query `freshness` objects read the same snapshot. Non-git trees fall back to mtime and content hash.
- SvelteKit and Svelte (#170): `.svelte` files are TypeScript at their real lines (instance and module scripts, template expressions, handlers and component tags). This affects SvelteKit `src/routes` pages, nested layouts, `load`, `+server.ts` endpoints, form actions, `hooks.server.ts` middleware, `$lib` / `kit.alias` without `.svelte-kit/`, `goto` / `redirect` / `<a href>` navigation, and form `HTTP_CALLS`. Real `.svelte.ts` rune modules stay ordinary TypeScript. Coverage counts `.svelte` under `typescript`. Sample: `examples/bookstore-svelte`. See [TS frameworks](docs/ts-frameworks.md#svelte-and-sveltekit).
- Angular (#169): `@angular/core` or `angular.json` selects the `angular` framework and preset. This affects standalone components and `@NgModule` (selectors, templates, `BINDS` / `REFERENCES`, bootstrapped shell), router tables (`provideRouter`, `RouterModule.forRoot` / `forChild`, `loadComponent`, `loadChildren`, guards, resolvers) as `page:angular:<path>` nodes, template `RENDERS` / event `CALLS` / `routerLink` at their real lines, `HttpClient` calls that resolve `environment.ts` (and `angular.json` `fileReplacements`) and pair with backends through `cg link`, `inject()` / constructor DI, `InjectionToken` providers (`BOUND_TO`, `via: angular-di`), and Jasmine / Jest / Vitest labels with `TestBed.createComponent` and `HttpTestingController.expectOne`. Sample: `examples/bookstore-angular`. See [TS frameworks](docs/ts-frameworks.md#angular).

### Fixed
- The generated `AGENTS.md` rules text describes `cg status` and `cg index --incremental` again, matching the committed `AGENTS.md`.
- `sveltekit` is a known framework plugin name, so `.cg.yaml` `frameworks.add` / `remove` and config validation accept it.

## [0.49.0] - 2026-12-24

### Added
- Attack surface (#47, closes #30): `cg surface` and MCP `attack_surface` now read the security facts recorded on external systems from #43-#46. This affects outbound rows (`transport`, `tls_mode`, `tls_verify`, `host_key_check`), `hardcoded` RADIUS secrets and SNMP communities, `plaintext` SNMP v1 / v2c and unauthenticated Modbus / OPC UA / BACnet, `tls-off` for LDAP / mail `tls_verify` false and SSH `host_key_check` off, and `ssrf` for unescaped LDAP filters, JNDI lookups and DNS names taken from request input. Secret values stay out of every output. See [surface](docs/surface.md) and [external](docs/external.md).
- External connections (#46): DNS, SNMP, Syslog, StatsD, OTLP, GELF, Fluentd, NTP, Modbus, OPC UA, BACnet, XMPP, IRC and SIP as `external:dns|snmp|syslog|statsd|otlp|gelf|fluentd|ntp|modbus|opcua|bacnet|xmpp|irc|sip:<target>`. This affects `CONNECTS_TO` `op` and `resource` (metric names, OIDs, registers, node ids, DNS type and name), `transport` (`udp` / `tcp` / `tls` / `grpc` / `http`) on nodes and edges, SNMP community / v3-user `CREDENTIAL_FROM` (location only), logging-config sources (`logging.yaml`, `logback.xml`, `config/logging.php`), and security facts for SNMP v1 / v2c literal communities, syslog over UDP for audit logs, unauthenticated industrial protocols reachable from request handlers, and DNS lookups of user input. `cg external --protocol dns|snmp|…`, `cg external --transport udp|tcp` and the TCP / UDP split, and MCP `external_systems(..., transport=)` list them. See [external](docs/external.md).
- External connections (#45): LDAP, LDAPS, Kerberos, RADIUS, OIDC and SAML as `external:ldap|ldaps|kerberos|radius|oidc|saml:<target>`. This affects `CONNECTS_TO` `op` (`bind`, `search`, `modify`, `authenticate`, `token`), bind / client-secret / RADIUS-secret `CREDENTIAL_FROM` (location only), StartTLS and `ldaps://`, and security facts for plaintext LDAP, disabled certificate checks, anonymous binds, literal secrets, unescaped LDAP filters, JNDI lookups with input, and OIDC clients with state or nonce checks off. Login routes reach the directory / IdP through `reaches` / `impact`. `cg external --protocol ldap|ldaps|kerberos|radius|oidc|saml|auth|directory` and MCP `external_systems` list them. See [external](docs/external.md).
- External connections (#44): SMTP, IMAP and POP3 as `external:smtp|imap|pop3:<target>`. This affects `CONNECTS_TO` `op` (`send`, `fetch`, `idle`), `tls_mode` (`implicit` / `starttls` / `none`), `scheme` `smtps` / `imaps` / `pop3s`, mailbox `resource`, `builder_dangerous` / `ignoreTLS` / `rejectUnauthorized: false`, and literal passwords (location only). Mail-sending routes, jobs, commands and Laravel mailables reach the relay through `impact`. `cg external --protocol smtp|smtps|imap|imaps|pop3|pop3s|mail` and MCP `external_systems` list them; `mail` also lists SES, SendGrid, Mailgun and Postmark. See [external](docs/external.md).
- External connections (#43): remote access and file transfer as `external:ssh|sftp|scp|ftp|ftps|tftp|smb|telnet|rdp|vnc:<target>`. This affects `CONNECTS_TO` `op` (`exec`, `upload`, `download`, `list`, `mount`), `host_key_check`, `auth` (`password` / `key` / `agent`), plaintext flags, literal passwords, and private keys read from the repo. RDP / VNC are inventory only. `cg external --protocol ssh|sftp|…` and MCP `external_systems` list them; `impact` on an external node reaches the jobs that transfer files. See [external](docs/external.md).
- External connections (#42): third-party HTTP hosts from TypeScript, Dart, Kotlin, Swift, Python (`requests` / `httpx` / `aiohttp` / `urlopen`), PHP and Rust (`reqwest`) group under `external:https:<host>:<port>` / `external:http:<host>:<port>`. This affects `CONNECTS_TO` `op`, Authorization / API-key `CREDENTIAL_FROM`, and own-API `env` bases left for `cg link`. Cloud and SaaS SDKs in Rust, Kotlin, Swift and Dart (`aws-sdk-*`, Soto, Firebase, `async-openai`) reuse the `external:s3` / `aws` / `gcs` / `gcp` / `llm` shapes, including env resources and ambient vs explicit credentials. `cg external --host` and MCP `external_systems(..., host=)` filter by host. Outbound URLs built from request input, hardcoded keys, and plain `http://` stay structured metadata for `cg surface`. See [external](docs/external.md).

### Fixed
- `cg index` no longer stops with a permission error when a sibling directory next to the project, or a parent directory checked for `.git`, cannot be read. Such paths are treated as absent.
- The native cloud SDK scan reads its skipped directories from the shared presets instead of its own list.

## [0.48.0] - 2026-12-24

### Added
- AI harnesses part 3 (#113): TypeScript low-level MCP `Server.setRequestHandler` with `switch (request.params.name)`, client `callTool` / `readResource` / `getPrompt`, resource URIs built at run time (`'file://' + name` → `file://{name}`), Vercel AI SDK `tool()` with `generateText` / `streamText`, and OpenAI / Anthropic Node schema literals. Python `@server.get_prompt()` maps one `Prompt(name=)` the same way single-tool servers work. LangGraph `StateGraph` nodes and edges (`GRAPH_NEXT`, `cg tools --graph`), LlamaIndex `QueryEngineTool` and workflow `@step`, `Runner.run`, `agent.as_tool()`, `mcp_servers=[...]`, `langchain_mcp_adapters`, and FastMCP `mount` / `import_server` with prefixes. Nested `@function_tool` / `@tool` endpoints stay local to the enclosing function. An MCP client whose stdio command or URL names the server sends `<server>/<name>` instead of `*/<name>`. `attrs.llm_calls` become `external:llm:<provider>` with `USES_MODEL` from agents. vLLM, Ray Serve, BentoML and Triton handlers are entry points. The visual view colours tool endpoints by framework and clusters an agent with its tools. See [AI harnesses](docs/ai-tools.md), [CLI](docs/cli.md), [viz](docs/viz.md).
- Protocol links part 3 (#112): event, message, broker and Socket.IO edges record a declared payload type (Pydantic model, TypeScript DTO, `ArgOf<'Event'>`, emit / publish argument) so `cg protocols` can run `schema_mismatch` beyond protobuf / Thrift. Broker `external:` nodes stay `CONNECTS_TO` their endpoints; `cg protocols` groups by broker (`--broker`) and `cg path` inserts the broker hop. The visual view can colour cross-service edges by protocol (`edges: protocol`) while dash and width still show confidence. Socket.IO `process` (`server` / `client`) is recorded for JS / TS, Dart, Kotlin, Swift and Rust as well as python-socketio. Nest Bull / BullMQ processors copy `@UseGuards` onto the adapted `job` node. A hermetic fixture (`tests/protocol_multi_fixture`) covers gRPC, Kafka, HTTP and Socket.IO together. See [protocols](docs/protocols.md) and [viz](docs/viz.md).
- Platforms part 3 (#111): a plain KMP `jvm()` is the `jvm` target (`jvmMain` tagged; `platforms.jvm: desktop` maps it to windows, linux and macos). Per-target exact builds: `platforms.compile_commands` / `c_scip` for C / C++, `platforms.swift_index_stores` per SDK, `platforms.kotlin_scip` per KMP target. Process roles are configurable in `platforms.processes`. Tauri events / channels, `.svelte` script blocks, Electron `MessagePort` / `utilityProcess` / `webContents.ipc` / preload event maps, HOC-wrapped components, finer `#available` regions, explicit platform-file imports, and C heuristic `-D` / BSD guards are documented with this work. See [Platforms](docs/platforms.md), [bridges](docs/bridges.md), [configuration](docs/configuration.md).
- Bridges part 3 (#110): native UI components (`requireNativeComponent` / `codegenNativeComponent` / Expo `View` to Android `ViewManager` / `@ReactProp` and iOS `RCT_EXPORT_VIEW_PROPERTY` / Expo `Prop`) are `endpoint:react-native-view:` endpoints, with each prop as `#<prop>`. Java bridge receivers attach to Java plugin nodes; Objective-C is a language plugin (`method:objc:<Class>.<selector>`) so `downstream` continues past the native entry. Local module folders (`modules/*/src`, `libraries/@scope/pkg/src`, in-repo `@scope/*` packages) are indexed even when the tsconfig `include` list leaves them out, including constant-object and `switch` event names. Remaining event forms: codegen `emitOnX`, Swift / ObjC helpers that forward the event-name parameter, a Java callback that forwards the name, and `event.listenerEvent` narrowed by `if event == .finished`. Flutter covers `BasicMessageChannel`, Pigeon `@EventChannelApi`, and `invokeMethod` on a channel passed in from another file or a constructor. Cordova resolves service / action from variables and models `PluginResult.setKeepCallback` as `cordova-event`. See [Web / native bridges](docs/bridges.md) and [Objective-C](docs/objc.md).
- External systems part 3 (#114): Node client options follow a function return, a destructured settings object, a caller-built argument (`createTransport(options)`), and a class-validator env DTO validated in another function. Spring `application.yml` / `.properties` cover Redis, mail, Mongo, Kafka and Rabbit besides `spring.datasource.url`. Rails `config/database.yml`, Helm `values.yaml`, Kubernetes container env, and Terraform `aws_db_instance` / `aws_s3_bucket` (plus related cache / broker / bucket resources) become external nodes. Compose files in `../docker/` and ancestor directories inside the git bound resolve hosts for an app indexed from a subdirectory. Python `CACHES` built from a `REDIS` dict with an f-string or `.get()` chain resolve. The visual view groups external nodes by protocol and defaults them to `reaches`; plans may name `external:` targets. PHP constructors, Laravel facades, `cg external --check`, and table-impact column grouping shipped earlier on this issue. See [external](docs/external.md).

### Fixed
- MCP `search` reports whole-graph completeness again. Scoping it to the languages of the returned hits hid languages that a search scans but returns no hit from, so a heuristic language that missed a match could look complete.
- Nuxt client endpoints keep the `/api` prefix of a base URL held in a `let` variable (`let serverUrl = String(config.public.SERVER_API_URL || 'http://localhost:8000/api')`). Bridges part 3 (#110) had made `let` initializers resolve to concrete strings, which dropped that prefix.

## [0.47.0] - 2026-12-23

### Added
- Dispatch part 3 (#109): remaining receiver forms. Swift types a stored property from a factory initializer (`var shop = makeShop()`). PHP types an untyped property assigned from a factory (`$this->shop = makeShop()`). Dart `Sub.helper()` and PHP `Sub::shared()` record `attrs.recv` so `impact` drops a sibling subclass. Kotlin `Sub.make()` reaches a companion method on `Base`, and `val s = Base.make()` takes the declared return type. See [limitations](docs/limitations.md#types-and-dispatch), [Swift](docs/swift.md), [Kotlin](docs/kotlin.md), [PHP](docs/php.md).
- CI / cloud-agent image profile (#242): `cg doctor --ci` (and `--json`) classifies each language as exact, heuristic, or unavailable, says whether heuristic is the supported fallback on that Linux image, and prints the bootstrap command for exact mode (Swift, PHP, `scip-java`, `rust-analyzer`, and the rest). `cg setup ci` prints the user-directory Ubuntu/Debian recipe and does not download toolchains. Text `search`, `brief` and `stats` replies, and MCP `search` / `stats`, add a `coverage note:` when a language fell back to heuristic so an empty answer is not treated as a complete graph. See [Cloud agent bootstrap](docs/cloud-agents.md#exact-toolchains-on-a-linux-image).
- Kotlin exact mode part 2 (#99): scip-java 0.14.x indexes Kotlin 2.2.20 and newer (0.13.1 stays on 2.2.0–2.2.10; 0.13.2 on 2.4.x). `install.sh --with kotlin` and `install.ps1 -With kotlin` install the 0.13.1 and 0.14.2 launchers; Windows wraps them with `java -jar`. Android modules, including convention-plugin ids (`alias(libs.plugins.x.android.application)`), run through `scip-android.init.gradle` (`PREFER_SETTINGS`, variant `compileDebugKotlin` / `compileReleaseKotlin`). scip-java 0.13 definition matching accepts neighbouring lines and stored properties. Java fields are `READS_PROP` / `WRITES_PROP` and type names are `USES_TYPE`, in heuristic and exact mode; a Java-only generic SCIP import uses the same ids. Ktor client URLs resolve from a helper, a local, or a template built in the caller. Spring `RequestMatcher` beans fill `securityMatcher(...)`, and `@EnableMethodSecurity` keeps method guards. Compose routes resolve from `buildString` / a function result and from a unique constant in another module. See [Kotlin](docs/kotlin.md#exact-mode) and [Java](docs/java.md).
- Swift part 4 (#108): an Xcode / CI index store handed off through `CG_SWIFT_INDEX_STORE` remaps paths with `CG_SWIFT_INDEX_ROOT`, an inferred checkout prefix, or the longest suffix; files a partial store omits stay heuristic. URLSession reads `URLComponents` paths from a variable or `endpoint.path`, helpers such as `makeRequest(path:)`, typed endpoint enums, and `URLRouting` routers. Per-scheme base URLs come from `.pbxproj` build settings as well as constants, `Info.plist` and `.xcconfig`. App Intents, widgets and Live Activities are entry kinds `app_intent`, `widget` and `live_activity`. SwiftUI value navigation follows a variable, disambiguates a shared `.case` from the declared path type, and reads `if` / `else` and helper destinations. Moya covers `MultiTarget`, helper-built paths, configuration `baseURL`s and `TargetType` subprotocols. Fluent covers models typed from a call, `$` relations, `db.raw`, query builders split across variables, and does not bind a migration `.create()` to a same-named controller method. Heuristic calls include unqualified calls in closures, members of generic wrappers, protocol-requirement initializers, `Self` / `.init` / nested initializers, and members of inferred types. Availability uses each file's own deployment target; `cg platforms` prints `availability_always_true`. See [Swift](docs/swift.md) and [Platforms](docs/platforms.md).

## [0.46.0] - 2026-12-23

### Added
- Sockets part 2 (#129): Boost.Asio, Winsock, ENet, libcoap, oscpack, quinn, `coap-lite`, `rosc`, `mdns-sd`, renet, WebRTC data channels and `iceServers`, node-osc client ports, JS CoAP servers, aioquic, Netty / SwiftNIO bootstraps, ReactPHP, Swoole, and Go `net.Listen` / `net.Dial` / quic-go are protocol endpoints. Custom QUIC is `endpoint:quic:<alpn>@<port>`. ENet / renet channel and packet ids, and first-byte / `type` framing on a socket, are heuristic. `NSBonjourServices` is an mDNS browse. Unix-socket paths are `bind_address`. `redis.conf` and indexed `.ini` / `.conf` files supply server ports. `cg link` matches `env:<KEY>` socket endpoints across repositories. See [protocols](docs/protocols.md#raw-tcp--udp-sockets).
- Message brokers part 2 (#137): SQS / SNS / EventBridge, Google Pub/Sub, Azure Service Bus / Event Hubs, STOMP and Spring `@MessageMapping` / `SimpMessagingTemplate`, ZeroMQ `bind` / `connect` and PUB/SUB topics, and NATS JetStream `js.publish` / `subscribe` / `pull_subscribe` are protocol endpoints. Clients now include Java kafka-clients, Spring Kafka / Spring AMQP and the RabbitMQ Java client; Go sarama, kafka-go, confluent-kafka-go, amqp091-go, nats.go and paho.mqtt.golang; Rust amqprs argument builders; Dart `mqtt_client` / `dart_amqp`; Swift CocoaMQTT / NATS; C++ librdkafka, cppzmq and paho.mqtt.cpp. Topic and queue names resolve from `application.yml` / `application.properties`, Helm `values.yaml` and `.env.example`. Bindings come from `serverless.yml`, SAM, CDK, Terraform event source mappings / subscriptions and KEDA `ScaledObject` triggers. Broker `external:` nodes `CONNECTS_TO` the endpoints they carry. Repository wrappers that prefix a topic, and Nest `@MessagePattern` / `@EventPattern` over Kafka / RMQ / MQTT / NATS, follow through to the caller. Kotlin top-level functions in the default package keep the file in the node id (`function:Send.kt#main`), so two `fun main` declarations stay distinct. See [protocols](docs/protocols.md).
- RPC contracts part 2 (#132): Go gRPC `Register<Svc>Server` / `New<Svc>Client` and Java grpc-java `ImplBase`, Thrift `Iface` / `Client`, and RMI (`extends Remote`, `Naming.lookup`) attach to the Go and Java plugin nodes. Protobuf / Thrift request and response types are `schema:proto:` / `schema:thrift:` nodes with `DEFINES` / `USES_SCHEMA` edges, so `cg protocols` can run `schema_mismatch`. `.proto` / `.thrift` files outside the indexed root come from parent / `buf` / sibling paths and `.cg.yaml` `protocols.contracts`. NestJS `@GrpcMethod` / `ClientGrpc` handlers merge onto the contract `endpoint:grpc:` nodes. tRPC `lazy(() => import(...))` routers resolve; an unmounted router is not a bare root; nested client chains such as `trpc.viewer.users.delete` match. JSON-RPC covers jayson `new jayson.Method`, jsonrpsee `register_async_method` / `register_subscription`, LSP / DAP well-known methods, and PHP top-level client scripts. See [protocols](docs/protocols.md#rpc-contracts).
- Realtime follow-ups (#147): raw WebSocket message types are `endpoint:ws:<path>#<type>` from `switch (msg.type)` / `if (data.type === 'x')` and `send(JSON.stringify({ type }))`, with dispatch keys `type` / `event` / `kind` / `op`. SSE event names are `endpoint:sse:<path>#<event>` from `event:` writes, `ServerSentEvent(event=)`, EventSourceResponse dicts, Hono `writeSSE({ event })`, and `es.addEventListener`. Clients now include Python `websockets.connect` / aiohttp `ws_connect` and Rust `connect_async` / `tungstenite::connect`. Servers include Java netty-socketio and Dart `shelf_web_socket` / `WebSocketTransformer`. SignalR, Phoenix channels and Action Cable clients are protocol endpoints, and WebRTC offer / answer / ice signalling over those transports is recorded. Socket.IO in `.svelte` / `.vue` script blocks, Dart / Kotlin / Swift receive wrappers, and `ws` `noServer` router registrations are extracted. In-repo WebSocket linking matches clients and servers of every language; `cg link` matches a `ws://` client URL by path. See [protocols](docs/protocols.md).
- Entry-point conventions live on framework presets (#51): Django `management/commands/*.py` `Command.handle` and Celery periodic tasks, Laravel `Console/Commands` / `Illuminate\Console\Command`, `Artisan::command`, and `Schedule::command` / `Schedule::job`. A project adds its own under `.cg.yaml` `entry_points`. `cg config show` lists every convention with its source. See [configuration](docs/configuration.md#framework-presets).
- Guard presets for axum (`route_layer`, `from_fn` middleware, extractor auth such as `Claims` / `AuthUser`) and actix-web (`wrap`, `guard`). Detection from `Cargo.toml` applies them, and `cg routes` lists those guards. See [native](docs/native.md).
- `cg link` and a workspace `apps` index record starter queries on the combined graph: each input graph's starters, plus cross-app starters for a frontend page that reaches a backend table and for unmatched client endpoints. `cg starters` on that graph lists them. See [configuration](docs/configuration.md#viz-presets-and-starter-queries).
- Workspace `apps` merge the root `.cg.yaml` (`exclude`, `auth.extra_patterns`, `entry_points`, and the other shared keys) into every app, together with that app's own `.cg.yaml`. A frontend linked to two backends is one combined graph. See [apps and workspace](docs/configuration.md#apps-and-workspace).

### Fixed
- Rust axum / actix-web extractor guards are listed in the order they appear in the handler signature, so route `middleware` no longer depends on the Python hash seed.

## [0.45.0] - 2026-12-22

### Fixed
- CommonJS `exports.x = x` / `module.exports.x = x` no longer creates a second function node, so calls through `require()` resolve to the declared function again.
- Android IPC: class and interface names are escaped before they are used in regexes, so names containing regex characters no longer stop indexing.

### Added
- GraphQL part 2 (#134): object-type fields are `endpoint:graphql:<Type>.<field>` (`Book.author`), with resolvers from JS / TS maps, graphene / strawberry / Ariadne object types, Nest `@ResolveField`, Lighthouse, async-graphql / juniper, Spring for GraphQL / Netflix DGS, TypeGraphQL and Pothos. Nested client selections (`book { author { name } }`) send those fields when the schema maps the parent type. Each named operation is `operation:graphql:<Name>`, including operations that live only in a `.graphql` document, and `SENDS_TO` the fields it requests. Callers of a hand-written hook that wraps a codegen hook or `useQuery(DOC)` keep the operation link. Clients also include Apollo Kotlin / Apollo iOS generated operations and graphql_flutter / Ferry. Resolver guards (Nest `@UseGuards`, graphene permission decorators, strawberry `permission_classes`, Spring `@PreAuthorize` / `@Secured`, Lighthouse `@guard` / `@can`) feed the `unguarded` check. `@deprecated` SDL fields and code-first `deprecationReason` / `deprecation_reason` set `attrs.deprecated`; `cg protocols` flags `deprecated_in_use` when a client still requests that field. See [protocols](docs/protocols.md#graphql).
- Job queues part 2 (#135): Huey (`@huey.task` / `periodic_task`, calling the task, `task.schedule`), arq (`WorkerSettings.functions`, `enqueue_job("name")`), Celery canvas `group` / `chain` / `chord` with per-signature `queue=` / `.set(queue=)` / `apply_async(queue=)`, graphile-worker (`addJob` / `quickAddJob`, `taskList`), Agenda (`define` / `now` / `schedule` / `every`), Bee-Queue (`createJob().save()`, `process`), apalis (`Storage::push`, `WorkerBuilder.build_fn`, matched by payload type), and Spring JMS (`@JmsListener(destination=)`, `jmsTemplate.convertAndSend` / `send`). Project wrappers: class-level RQ/Celery enqueue (`JobRunner.enqueue`), `@OnJob` with `jobRepository.queue({ name })` (enum names), `BaseTask.schedule` dispatch by class name, Dramatiq actors held on `self.<attr>`, and `.cg.yaml` `jobs.wrappers`. Nest `@InjectQueue` producers emit `endpoint:` + `SENDS_TO` when the processor is in another repo. Laravel `Queue::push` / `pushOn`, `->onConnection`, Horizon `environments` overlaying `defaults`, and queue names from `config()` / `env()`. Messenger `#[AsMessage]`, `TransportNamesStamp`, and `services.yaml` `messenger.message_handler`. See [Protocol links](docs/protocols.md#job-queues).
- Platform findings part 2 (#225): React Native files that export `memo(Impl)` / `forwardRef(...)` / `React.memo` / `React.forwardRef` count as that variant's component. Swift `while #available`, ternary `#available` / `#unavailable`, and `if #available` expressions tag calls in the guarded branch with `attrs.available`. An import that spells `./X.ios` (or `.android` / `.web` / `.native`) is tagged with that platform; test imports of a platform file stay off the group's used-at list. C heuristic mode reads `-D` from `compile_commands.json`, CMake `add_definitions` / `target_compile_definitions`, and simple `#define`s when evaluating `#if`, recovers a function whose braces sit inside macros, and treats a CMake or compile-database membership that contradicts an `#if` (`#ifdef _WIN32` in a Linux-only file, `-DFOO=0` against `#if FOO`) as a dead branch. Calls under `#if defined(__NetBSD__)` into a BSD-only file are not reported missing on Linux or Android. See [Platforms](docs/platforms.md), [Swift](docs/swift.md), [native](docs/native.md).
- Local IPC follow-ups (#154): Node `cluster.fork()` links the same-script primary / worker split as `endpoint:process:<script>` (`worker.send` / `cluster.workers[id].send` → worker `process.on('message')`) and `<script>:out` (`process.send` → `worker.on('message')` / `cluster.on('message')`). Android `<provider android:authorities>` (`;`-separated) is `endpoint:content:<authority>`; `ContentResolver` `query` / `insert` / `update` / `delete` / `call` of a `content://` URI send there, with `exported` / `permission` / `readPermission` / `writePermission` guards. A Service whose `onBind` returns `Messenger(handler).binder` receives `Messenger(binder).send(Message.obtain(null, WHAT))` as `endpoint:messenger:<service>#<WHAT>` when `WHAT` is a literal or constant. Kotlin anonymous `object : X { override fun f() }` ids are `class:<Owner>.1` / `method:<Owner>.1.f` (or `<Owner>.<method>.1`), so calls inside the object stay off a same-named enclosing member. A Dart isolate that returns its `SendPort` on the first reply links the parent's later `send` as `isolate:<entry>:in`. See [Protocol links](docs/protocols.md), [Kotlin](docs/kotlin.md).
- State tracking leftovers (#235): Swift `@AppStorage` / `@SceneStorage` keys are read from `wrappedValue:` / `key:` / `store:` argument lists, not only from a leading string. Fields that share a wrapper and key stay linked with `SHARES_STORAGE` across structs, classes and files; `cg readers`, `cg writers`, `cg roundtrip` and `cg impact Type.prop` list the partner. Compose local state is a `readers` / `writers` target (`Home.count`). See [Swift](docs/swift.md), [Kotlin](docs/kotlin.md).

### Changed
- Kotlin `$count`, `${count}`, `${items.size}` and `${cart.total}` inside a string, including a multiline literal, record `READS_PROP`. An extension receiver binds bare and `this.` reads and writes (`fun Cart.reset() { count = 0 }`). A second `RENDERS` / `CALLS` / `INSTANTIATES` branch on the same line keeps its own edge.
- `cg lint async-state`: `incomplete-cache-key` counts Compose local state as an input. `echo-suppression` flags an async write of guarded Compose state even when the setter shares the composable as `src`. Hermetic positive and negative samples cover the three rules, including Compose. See [CLI](docs/cli.md#heuristics).

## [0.44.0] - 2026-12-22

### Added
- Subprocess test links part 2 (#126): Go tests that start the project CLI (`exec.Command` / `exec.CommandContext` of `go run ./cmd/x`, a `go build -o` binary, or `os.Args[0]` / `os.Executable()`) link to that package's `main`. Node argument lists returned by a helper, promisified or renamed starters (`util.promisify(childProcess.execFile)`), and extensionless scripts (`tests/fixtures/pm`) resolve like a direct `spawn`. Local imports of a test-run script outside the source dirs (`tools/run.js` → `tools/lib.js`, and a Python script plus its sibling helper outside configured source roots) are indexed. Rust test macros follow method calls in the expansion and macros defined in another workspace crate; `#[rstest]` / `#[test_case]` stay one node per function. A program name built at run time (`${name}-${subcommand}`) is counted as `dynamic_program`. See [tests](docs/channels-and-tests.md#tests), [Go](docs/go.md), [native](docs/native.md).
- External DBs / caches / search leftovers (#159): a Prisma schema in a sibling workspace package, or at `package.json` `prisma.schema` / `../prisma/schema.prisma`, is read when the indexed app has none and the file stays inside the git / workspace bound. Redis `attrs.key_prefixes` ignore files that only mention Redis in comments, short or generic namespaces (`id:`, `cd:`, `email:`), and bare product-name tokens; helper-built keys (concatenation, `format`, f-string, template) still count when passed as a variable or helper call. Elasticsearch `attrs.indices` also come from `index:` / `indices` / aliases, client builders, and index constants in JS/TS, Python, PHP, Go and Java. Sequelize, Mongoose, SQLAlchemy `create_engine`, Django `DATABASES` tables and MikroORM configs attach to their systems. See [external](docs/external.md).
- Electron IPC part 2 (#224): `MessageChannelMain` / `MessageChannel` ports handed over with `postMessage(channel, ..., [port])` link `port.postMessage` to the other process's `port.on('message')` / `onmessage` / `addEventListener('message')` as `endpoint:electron-port:<channel>` (recipient → creator) and `<channel>:out` (creator → recipient). `webContents.ipc.handle` / `handleOnce` / `on` / `once` receive `ipcRenderer.invoke` / `send` on the matching `electron-ipc` channel. A preload listener wrapper (`on(channel, cb)` or a const lookup table) expands a renderer `window.api.on('x', handler)` with a literal channel onto that endpoint; a non-literal channel stays dynamic. `utilityProcess.fork` children keep the existing `endpoint:process:<script>` message links and take process role `worker`. See [bridges.md](docs/bridges.md).
- Tauri channels and helper-forwarded event names (#223): `tauri::ipc::Channel<T>` command arguments link `arg.send(..)` in the core to the webview `new Channel()` / `onmessage` passed into `invoke` as `endpoint:tauri-channel:<command>#<arg>` (JS camelCase keys map onto the Rust argument). A helper that forwards its event-name parameter (`fn notify(app, name) { app.emit(name, ..) }`, `const on = (name, cb) => listen(name, cb)`) is expanded at call sites that pass a literal, which become `tauri-event` endpoints; a non-literal call site stays dynamic. `emit_to` records `EventTarget` scope (`Any`, `App`, `Window`, `Webview`, `WebviewWindow`, a label) and `emit_filter` keeps the event link with `target.kind = filter`. See [bridges.md](docs/bridges.md).
- Dispatch part 4 (#232): Dart, PHP and Python type call chains, chain-initialised locals, and generic substitution the way Swift and Kotlin already did (#109). Dart `Box<Engine>().get().run()` and `SubClass.helper()` (inherited static). PHP `@return static` / `@return $this`, `@template T`, `@param class-string<T>`, and `$this->engine()->run()`. Python `Generic[T]` / `TypeVar` and `-> Self`. Swift types `[Engine].first?.run()` and `map` / `flatMap` / `compactMap` results, including `$0` inside those closures. An unbound type argument does not bind the next call. See [Python](docs/python.md), [PHP](docs/php.md), [Swift](docs/swift.md).
- `cg parity --structure` pairs UI state types by shape when names differ (#228): computed properties count at a lower weight than stored ones; `is` / `show` / `should` / `has` / `can` prefixes fold; one nested local sub-state is flattened. Once one of a screen's State / Action / Effect (or Event) trio is paired, the remaining sibling roles pair when unambiguous. Unrelated types that only share generic fields such as `id` or `title` stay unmatched. See [parity.md](docs/parity.md).

## [0.43.0] - 2026-12-22

### Fixed
- `cg routes`: a webhook receiver whose own middleware verifies the provider's HMAC signature is SECRET-CHECKED again, not `[auth]`, even though that check rejects with 401 (#189 follow-up). A signing guard that calls a verifier in another file still counts as auth.

### Added
- Signed service-to-service calls (#189): Elysia / Express-style guards and Laravel middleware record every reject status (`checks.rejects`), the request headers they read (`checks.headers`, including a helper one call down), `checks.scheme: hmac` when they compute `createHmac` / `hash_hmac` / `crypto.subtle.sign` and compare it with a header, and `timestamp` / `nonce` replay checks. Only 401 / 403 mark `[auth]`. TypeScript `fetch` / axios and PHP `withHeaders` store literal header names on `HTTP_CALLS` as `attrs.headers`, with `signed: hmac` when a value comes from an HMAC. `cg routes` prints `rejects 401/503; headers …; hmac`; `cg api-calls` prints `headers: … (hmac)`. `cg link` reports `missing_header` (low) when a matched call omits a header the route guard requires. Canonical signing strings are not compared.
- Elysia hooks and Express / Hono middleware that skip paths themselves (`if (!pathname.startsWith('/orders')) return`, `pathname === '/health'`, `url.includes`, regex `.test`, a literal or same-file `const` array `.includes(pathname)`) guard only the routes whose path matches. A path check that cannot be evaluated statically stays on every route in scope with `attrs.guard_scope: "unknown"`; `cg routes` marks that guard `may not apply` (#186).
- Express / Fastify / Koa / Hono: routes registered in loops over literal data are unrolled: `for…of`, `.forEach` and `.map` over a literal array of strings or object literals (or a `const` array in the same file). The loop variable is substituted into a computed method (`router[r.method]`, `app[m]`), the path (property, template, `+`), middleware and handler, including Fastify `{ method, url, handler }`. Each route carries `attrs.unrolled_from` (`file`, `line`, `binding`); `cg routes` marks it `(unrolled: r = …)`. A loop over data cg can't evaluate, or with more than 64 combinations, stays an `express_loop_routes` blind spot with the reason, and unrolled loops are no longer counted there (#220).
- Vue / Nuxt navigation follows route-name props on link-wrapper components (`<AppLink name="article">`) and helper functions that forward a parameter into `router.push` / `replace` / `navigateTo` (`routerPush("article")`). Vue 2 `new VueRouter({ routes })` and `new Router({ routes })` emit the same page nodes and navigation edges as Vue 3 `createRouter`. (#150)
- `cg link`: a generic origin such as `{env.API_BASE_URL}` whose unique exact matches from one client all land in the same server is treated as served by that server. Remaining heuristic, suffix, and ambiguous calls of that origin are rematched against it only, and the result reports `origin owner: learned`. Exact matches that disagree, or a generic origin with no exact match, stay as they were. Single-backend links are unchanged (#213).

### Fixed
- Python `cg affected`: a test-client request matches only the routes of the client's app (fixture / `TestClient(app)` binding when known; otherwise routes of another test function or another application root are dropped). The same method and path on two apps are two route nodes. Resolved route decorators (`Scaffold.route` / `.get` / `.post`) no longer `REFERENCES_FN` every view they registered, so a test that registers its own route does not reach every other view. (#221)
- Default plans folder is `plans/` in the indexed project root (each repo of a combined graph), never the installed package / site-packages. Plan-not-found names the searched path(s). (#238)
- Viewer plan and path modes: a single graph symbol produces a mode hint and a one-click **open in impact** action. Path mode has From / To fields and optional stops; hash and copy-link keep every segment. (#238)

## [0.42.0] - 2026-12-19

### Fixed
- Go exact mode reads its skipped-directory list from the shared presets instead of its own list.

### Added
- Go web frameworks (#166 part 2): net/http, Gin, Echo, and Chi routes (`:id` → `{id}`, `{rest...}` catch-all, Chi `Route` / `Group` / `With` / `Mount`, `http.StripPrefix`). Middleware on `Use` / `With` / group arguments uses `presets/goweb.yaml`. Wire `wire.Build` and fx `fx.Provide` emit `BOUND_TO`. GORM models and sqlc query files emit `READS_TABLE` / `WRITES_TABLE`. Cobra commands and `cron.AddFunc` are entry points. `http.Get` / `Post` / `NewRequest` and resty are HTTP clients. `TestX`, `t.Run`, and testify suites are tests; `httptest` requests emit `TEST_HTTP`. `examples/bookstore-go` serves the bookstore-django paths. See [Go](docs/go.md).
- Go language plugin (#166 part 1): tree-sitter-go extracts packages from `go.mod` / `go.work`, structs, interfaces, methods, and heuristic calls. Implicit interfaces emit `IMPLEMENTED_BY`. `func main` and `func init` are entry points. `_linux.go` suffixes and `//go:build` feed platform conditions. Exact mode runs scip-go by default when `go` and `scip-go` are installed (`CG_GO_SCIP=0` turns it off) through the runner cache. `cg coverage`, `cg doctor`, `cg setup go`, and `install.sh --with go` cover the new language. See [Go](docs/go.md).

## [0.41.0] - 2026-12-19

### Added
- Indexing speed (#123): `stats.timings` records per-stage and per-plugin seconds; `cg index --profile [PATH]` writes a cProfile hotspot report and prints the timings breakdown. Per-file extraction uses `CG_JOBS` workers (default `min(CPU count, 8)`, `1` sequential, small trees stay sequential). Fresh graph DBs batch node and edge inserts and build secondary indexes after the bulk write.
- PHP / Laravel externals (#114): `new PDO` resolves a DSN from a literal, a local variable, `env()` / `getenv()`, or `config()`. `Mail::mailer()`, `Storage::disk()` (including sftp / ftp disks), `Redis::`, and `Cache::store()` / `Cache::` connect to the system named by `config/mail.php`, `config/filesystems.php`, `config/database.php` and `config/cache.php`. Config-script edges stay.
- `cg external --check` (`--json`) flags hard-coded credentials, plaintext protocols on non-internal hosts, and one external system used by several repos with different credentials. Exit 1 when any finding remains, 0 when clean. Internal hosts: `localhost`, `127.0.0.1`, `::1`, `*.localhost`, `*.local`, and docker-compose / single-label service names.
- `cg impact table:<name>` groups column-only callers by column in text and `--json`. `--exclude-pk` / `--no-pk` omits callers that only read the primary key.

## [0.40.0] - 2026-12-19

### Fixed
- Two MCP tests now account for the automatic refresh from #145: the overlay test turns it off, and the freshness test checks both the disabled and the default behaviour.

### Added
- Prebuilt graphs for cloud agents and CI: `cg pack` writes a gzip tar of the graph DB with commit SHA, schema version, `cg` version, optional `.cg-head`, and a SHA-256 sidecar. `cg fetch` restores from a local path or `file://` URL, an HTTP/HTTPS URL (`--auth-env` names the bearer-token variable), or a GitHub Actions artifact / Release asset via `gh`. Restore checks the checksum, schema, and a non-zero node count, then replaces `--db` atomically. `--refresh` runs incremental catch-up; `--fallback-index` runs `cg index` when no bundle is available.
- Keep indexes fresh (#145): opt-in `cg hooks` writes a marked block (`# code-graph:start` / `# code-graph:end`) into `post-commit`, `post-checkout` and `post-merge`. Those hooks identify changed files and start an incremental background refresh; they never block git and never fail a commit, checkout or merge. An explicitly opt-in `pre-push` hook (`--with-check` or `--hooks pre-push`, off by default) runs `cg check` and may fail the push. Install and uninstall chain with existing hooks and remove only the cg-owned block.
- `cg watch` incrementally re-indexes changed files, debounces save bursts, ignores `.git`, `node_modules`, `vendor` and build directories, pauses during branch switches (`index.lock` / `HEAD.lock` / HEAD transitions), and stops cleanly on SIGINT or SIGTERM.
- MCP answers compare the working tree with the index and incrementally refresh a small change set when that is safe. When a refresh cannot run (git busy, too many files, `CG_NO_AUTO_REFRESH=1`), the reply is marked possibly stale.

## [0.39.0] - 2026-12-19

### Added
- `cg rules`: write or update a short, idempotent agent snippet in `AGENTS.md` (default), `CLAUDE.md` (`--target claude`) and `.cursor/rules/code-graph.mdc` (`--target cursor`). The block sits between `<!-- code-graph:start -->` and `<!-- code-graph:end -->`; a re-run replaces only that block. The snippet tells agents to start unfamiliar tasks with `cg brief` (or MCP `brief`), use `cg snippet` / `cg affected` for targeted reads, and run `cg check` (or MCP `check`) before opening a PR. Git hooks stay opt-in (`cg hooks`).
- MCP usage log: each MCP tool call appends one JSONL line (UTC timestamp, tool, repo, duration_ms, result_bytes, ok) under the cache root (`usage.jsonl`). Override with `CG_USAGE_LOG`; turn logging off with `CG_NO_USAGE_LOG=1`. A log write failure never fails the MCP call. `cg stats --session` (`--usage`) summarizes total calls, calls per tool, calls per repo, average latency, total bytes returned and error count; `--since` and `--json` are supported.
- Response checks (#190): Elysia `response:` (inline `t.Object`, per-status map, named `.model()` refs) and Laravel `response()->json([...])` / `JsonResource::toArray()` (`::collection`, `data` wrapping) are stored on the route as `attrs.response.shapes`. PHP Http clients record `->json('a.b')`, `->json()['a']`, `->object()->a`, and a decoded helper result indexed by the caller. TypeScript clients record `res.data.x`, `(await $fetch(...)).x`, destructuring, and members of `T` in `$fetch<T>()` / `axios.get<T>()`. Reads behind `??` / `isset` / `?.` are `coalesce`. `cg api-calls` prints `response keys:`, `cg routes --json` includes the response shape, and `cg link --report` lists `response_missing_key` / `response_case_mismatch` / `response_type`.

### Changed
- MCP `instructions` and the `brief` / `check` tool descriptions name `brief` as the start of an unfamiliar task (before grep) and `check` as the pre-PR gate. `--tools core` now includes `check`.

## [0.38.0] - 2026-12-19

### Added
- `cg brief`: budgeted starting-scope pack for a task (CLI and MCP `brief`). Given an issue text, a symbol or files, it returns the files and symbols to change, sibling paths, related tests and the attached docs, within a size limit.
- `cg check`: pre-PR pass/fail gate (CLI and MCP `check`) that overlays the graph, lists what the diff changed and which symbols / routes / contracts it affects, and reports findings as new in this PR or already on base. Default gate fails only on new findings; `--all` includes pre-existing ones. Exit 0 / 1 / 2. `--json` is structured pass/fail. Registry mode takes `repo`.

### Fixed
- MCP `brief` with `json=true` and no matches returns pure JSON (no `brief: nothing matched` prefix).

## [0.37.0] - 2026-12-19

### Added
- Shared multi-repo MCP server: `cg-mcp --registry FILE` reads a YAML registry of named repos (name, root, `db` or `source`, optional `linked`, `default`). Every tool takes an optional `repo` argument and uses the default repo when it is left out. The new `repos` tool lists repos with freshness (graph commit vs checkout HEAD, per member for linked graphs) and graph age. Graphs are opened per call, so a refreshed database is picked up without a restart. An unknown repo returns a hint listing the choices. Single-repo mode is unchanged.

## [0.36.0] - 2026-12-19

### Added
- Settings and feature flags (#181): project accessors that take a setting key as a string argument (`shopFlag($shop, 'x')`, `setting('x')`) are detected in PHP and TS/JS, or listed in `.cg.yaml` `settings.accessors`. They add `setting:<ns.>key` nodes with `READS_SETTING` / `WRITES_SETTING` edges; literal writes to the backing column and FormRequest rule keys count as writers. `cg readers` / `cg writers` (CLI and MCP) accept `setting:KEY` and report settings that are written but never read, or read but never written. `cg diff-impact` lists changed settings with their readers.
- HTTP wrappers (#119): frontend calls through project wrappers (`useApi('/x')`, `api.get('/x')`, `request('POST', '/x')`) that forward to fetch, `$fetch`, ofetch, axios or ky become client endpoints, with the base prefix folded in, and are matched to routes in the same graph. `.cg.yaml` `http_wrappers` can add or override wrappers.

## [0.35.0] - 2026-12-19

### Added
- `cg verify --pr N --pr-head`: checks the PR's own code. The PR head is fetched into a temporary git worktree (read-only on the remote, never pushes), the overlay and the diff read that worktree, and it is removed afterwards.
- TS/JS: READS_CONST edges for exported `const` constants, `enum` members, `static readonly` fields and members of top-level `const` objects (`X.Y`, including `as const` objects). `cg readers` and the diff-impact `(reads const)` note work for them.

### Changed
- `cg stale`: code reachable from outside the repo (route handlers and controllers, console commands and scheduled tasks, jobs, listeners, middleware, policies, service providers, Nuxt pages, layouts, middleware, plugins and server routes, a package's public entry, `__main__` and pyproject script entry points) is labelled `entry point (old)` instead of `likely unused`.

### Fixed
- Nuxt directory-prefixed component names: `components/foo/Bar.vue` used as `<FooBar>`, `<foo-bar>` or `<LazyFooBar>` resolves to that component even when the prepared `.nuxt` component map only registers the plain file name (for example with `pathPrefix: false`). `cg verify` and `cg search` / `cg node` also find a component by its directory-prefixed name.

## [0.34.0] - 2026-12-19

### Added
- `cg stale`: ranks the oldest symbols by their last real change (`git blame -w`, skipping `.git-blame-ignore-revs` and `.cg.yaml` `stale.ignore_revs`, and blank lines added by reformats) and labels them likely stable, likely left behind or likely unused from graph signals. Grouped by module; `--older-than`, `--kind`, `--limit`, `--md`, `--json`. Works on linked graphs for the `--root` member. Blame results are cached per file blob. Also an MCP `stale` tool. The output notes that code that looks unused can still run through config, dynamic calls or cron, so results are candidates to check, not to delete.
- `cg diff-impact` and `cg verify` mark warnings as new in this PR or already on base, compared from the merge-base of base and head so changes the base got after the branch point are not blamed on the PR. A header line counts both; `--new-only` shows only the new ones. The MCP `diff_impact` and `verify` tools take `new_only`. Works on linked graphs.

## [0.33.2] - 2026-12-19

### Fixed
- `cg verify` on a linked graph: `scope:` globs are matched relative to the member whose checkout is verified (files are stored as `<member>/<path>`), and globs written with the member prefix match too, so in-scope changes are no longer reported as scope creep.
- `cg verify` on a linked graph takes its default base, and the graph commit in the freshness line, from that member's recorded commit, so committed PR changes count for `change:` items and the line no longer reads "graph unknown".


## [0.33.1] - 2026-12-11

### Fixed
- `cg verify` `test: e2e/foo.spec.ts#some_title` no longer says "no such test file at head": `test:` accepts `file#title` (the case title, or `describe > test`) and a `file#prefix*` glob. The Playwright / Vitest / Jest case nodes themselves were already indexed, also by the overlay.
- A Vue component resolves by its file name in either spelling (`StaffPanel`, `staff-panel`, `OrderDesk` for `order-desk.vue`, ) and by a `defineOptions({ name })` / `export default { name }` name, in verify `add:` / `change:` items and in `cg search` / `cg node` (CLI and MCP). Before, a new component showed in the overlay but `add: NewCard` said "not added".


## [0.33.0] - 2026-12-11

### Added
- `.cg.yaml` `dbs:` graph DB aliases (alias -> path, relative to the repo, `~` and `$VARS` expanded) and `default_db:`. `--db ALIAS` works wherever `--db` does (including `verify` and `diff-impact`); read commands without `--db` use `default_db`.
- A miss in `search`, `snippet`, `node`, `impact`, `readers` or `writers` checks the other aliases: `hint: 'X' is not in front; found in api (use --db api)`.
- MCP: every tool takes `db="ALIAS"`; `graphs` lists the aliases; a miss carries the hint (also the structured `hint`); a server started without `--db` serves `default_db`.
- `cg config show` lists each alias with `exists` / `missing`; `cg config validate` rejects a `default_db` that is no alias.

### Fixed
- The PR overlay works on a linked graph: the member whose checkout is `--root` (or the cwd; matched by recorded root, directory name or `origin` remote) is overlaid and linked again with the other members (cached), so `verify`, `diff-impact --overlay`, the `--overlay` read commands and the MCP read tools see new files, and client calls in new code reach the other members' routes. Before, the overlay failed with "a linked graph of several repositories has no single checkout to overlay".
- `diff-impact` on a linked graph maps the changed files to the member's `<member>/<path>` files.

### Not yet
- On a linked graph, the stale marks and freshness line stay off (several commits); a re-link takes a few seconds the first time per change set.


## [0.32.0] - 2026-12-11

### Added
- MCP `how` and `cg how "<question>"`: maps a plain question (who calls / writes / reads X, what tests cover X, what this PR affects, siblings, routes, config / env keys, frontend calls, does something like X exist, check the plan, …) to the exact tool and CLI command with its arguments. Deterministic keyword rules plus the subject taken from the question; top 1-3 suggestions.
- MCP `diff_impact`: the review scope of a diff of the server's checkout, with siblings, duplicates and the overlay.
- MCP `verify` takes `strict`, `all_changes`, `siblings_limit` and `full`.
- MCP read tools (`impact`, `callers`, `search`, `node`, `snippet`, `readers`, `writers`, `tests_covering`, `reaches`, `downstream`, `siblings`) take `overlay=true` (or `CG_OVERLAY=1`): symbols new in the PR resolve. The structured reply carries `overlay` and the main graph's `freshness`.
- `how` is in the `core` tool set; the server instructions point to it.

### Changed
- Every MCP tool description opens with when to use it and how it differs from neighbouring tools, and ends with one example call.
- Wrong or missing MCP arguments return a hint (what is missing or wrong, the call signature, an example, `how`) instead of a validation error; an unknown tool lists the closest names; an unknown symbol lists up to 5 close node ids and the next call.
- Guessed argument names are accepted (`symbol` / `method` / `name` / `target` / `id` / `spec` / `query` for a tool's subject, `file` / `path` for `files`), and a string is accepted where a list, number or boolean is expected.

### Fixed
- The overlay also re-indexes the files declaring the types a changed file names, so a new file's calls into unchanged code (`$service->place()` through a type hint) resolve.

### Not yet
- Six long descriptions (`routes`, `attack_surface`, `reaches`, `bridges`, `protocol_links`, `tests_covering`) keep their full reference text after the head and example.
- `how` is English keyword rules only.


## [0.31.1] - 2026-12-11

### Changed
- Siblings (`diff-impact --siblings`, `cg verify`) drop what is too common to mean anything: a base class, interface or trait outside the project (framework / vendor bases) or with more than 15 direct children makes no sibling classes or same-method siblings; a column more than 15 methods access (ids, tenant keys, timestamps) is no signal unless both write it and at most 15 methods do. A class sharing only a trait ranks with column readers. On a real 22-file PR the siblings went from 3414 to 161, led by code writing the same columns.
- The siblings header shows the shown count and the ranked total: `Siblings not changed (10 of 161)`.

### Added
- `--root DIR` on every `--overlay` read command (`impact`, `search`, `node`, `snippet`, `readers`, …): the checkout to overlay when you run outside it.

### Fixed
- `cg impact` names a failed overlay when the symbol is not found ("symbols new in the PR are missing: the overlay failed: …"), instead of a bare miss.

### Not yet
- The MCP read tools (`impact`, `search`, `node`, `snippet`) answer from the graph only; the overlay is CLI-only (and the MCP `verify` tool).


## [0.31.0] - 2026-12-11

### Added
- `cg reuse "<intent>"`: existing Vue/Nuxt components, composables, functions, methods and classes that likely already do what the text describes. Deterministic: name, path, doc, props/params and what each calls or renders, split into tokens (camel/snake/kebab), lightly stemmed and folded through synonyms (avatar/photo, badge/chip, staff/employee, list/table, fetch/load, …), weighted by rarity. Each match shows its location, one-line doc, props/params and usage count with the top 3 sites. Ranked and capped (`--limit`, 10), `--kind`, `--json`. `--like FILE_OR_SYMBOL` finds code similar to an existing symbol or a draft file.
- MCP `reuse` tool, described as the call to make before writing a new component, composable, service or helper.
- `cg diff-impact --overlay`: `Possible duplicates` — a new component, composable, function, method or class that looks like existing code ("new StaffBadge looks like EmployeeChip (…, used in 14 places): shared props/params avatar/name; renders the same UserAvatar"). Two signals must agree and the score must reach 0.55; best match per new symbol, at most 5. On by default; `--no-duplicates` or `.cg.yaml` `diff_impact.duplicates: false`. JSON `duplicates`.
- `cg verify` lists possible duplicates and marks one the plan does not `add:` as an unplanned duplicate.

### Not yet
- Duplicates need `--overlay`: without it new symbols are not indexed.
- Only one `RENDERS` edge is recorded per template line, so usage counts for components can be low.
- Method bodies are not compared token by token.


## [0.30.0] - 2026-12-11

### Changed
- `diff-impact --siblings` and `cg verify`'s siblings are ranked by reason strength (an override or other implementation of the same method, then the same method in a sibling class, writing the same column, reading it, the same table) and capped at 10 with `… N more (--siblings-limit 0 for all)`. A table more than 15 methods access no longer makes them siblings (its columns still do). `--siblings-limit N` on both commands and `.cg.yaml` `diff_impact.siblings_limit`; JSON rows carry `rank`, plus `siblings_more` and `counts.siblings`.
- `cg verify --md` is compact: an item with more than 3 tests shows the count and the top 3. `--full` shows every test.
- `cg verify` counts changed properties, constants, tests and migrations on one `not listed:` line instead of listing them as unplanned; `--all-changes` lists them. Tests and migrations are never scope creep.

### Added
- `cg verify --draft` resolves `path/File.php:362-370` and `File.php:362` references (to the enclosing method or class), bare snake_case names (columns, config and env keys), UPPER_CASE constants and enum cases, class and component names in prose, and backticked `Class::method` names by FQN suffix. Tests per mentioned symbol are ranked (a test class named after its class, then direct calls, then hop count) and capped at 3. With nothing resolved it exits 2 with a hint.
- `test: ClassName` (any test of that class) and `test: tests/path/File.php` (any test in that file).
- `cg verify --strict`: an untested item exits 1.
- `cg verify` finds the graph at `out/graph.db`, `.codegraph/graph.db` or `graph.db` when `--db` is not given.

### Fixed
- Laravel: a test calling `Artisan::call('...')`, `Artisan::queue('...')` or Pest's `artisan('...')` now reaches the command (and its `handle()` callees), like `$this->artisan(...)` already did, so `cg tests` and `cg verify` count it.

### Not yet
- When the graph is newer than the PR's base, files the PR adds can be marked `stale: re-read` rather than `(new in PR)`: the overlay does not compare against the merge-base yet.
- The MCP `verify` tool takes no `strict`, `all_changes` or `siblings_limit` (it uses the defaults).

## [0.29.0] - 2026-12-11

### Fixed
- `cg coverage`: the compiled, minified assets that Laravel apps publish into `public/` (Filament's `public/js/filament/`, `public/css/filament/`, `public/fonts/filament/`, `vendor:publish` output in `public/vendor/`, Vite's `public/build/`) were counted as unmapped TypeScript / JavaScript source, so a PHP app with two hand-written scripts reported "2 of 20 indexed, 17 unmapped". They are now classified as generated files: left out of the counts and listed under `generated:` with the reason. The graph itself is unchanged.

### Docs
- [Generated files](docs/generated.md) lists the published web asset paths. For a hand-written TypeScript file outside the source dirs (for example a contract file in a docs directory), `cg coverage` already names the fix: list the directory under `.cg.yaml` `include`.

## [0.28.0] - 2026-12-11

### Added
- `cg diff-impact --siblings`: a `Siblings not changed (N)` section that lists, for each changed symbol, the sibling code paths the diff did not change, with the changed symbol(s) and a why per row. Uses the `cg siblings` logic: same-named methods in sibling classes (shared parent class, interface or trait), other implementations or overrides of the same method, parallel methods accessing the same table or column, and sibling classes of a changed class. Printed in full, works with `--overlay` and the stale marks; `--json` adds a `siblings` array. `.cg.yaml` `diff_impact.siblings: true` turns it on by default; `--no-siblings` turns it off.

### Not yet
- The parallel-code why can be broad: a widely used table pulls in every method that accesses it.
- When a changed method's class is also marked changed on the same line, the class can appear in "sibling of".
- No MCP `diff-impact` tool.

## [0.27.0] - 2026-12-11

### Added
- `cg verify --issue <n|url|file> [--pr <n>]` and the MCP tool `verify`: checks a ```` ```cg-plan ```` block (issue, else PR body; lines `change:`, `add:`, `writes:`, `route:`, `route+auth:`, `test:`, `forbid:`, `scope:`) against the graph plus the PR overlay, built on the `cg plan` engine. Per item done / missing / untested / violated / unclear and the tests that reach it; unplanned changes and scope creep; siblings not changed; a phpunit line. `--md` ("Plan check" table), `--json`, nothing truncated. Exit 1 on a missing or violated item or scope creep. Issues and PRs are read with `gh` (read-only) or from a file.
- `cg verify --draft`: proposes a cg-plan block from the issue's free text and the graph (resolved symbols, written columns, routes, likely siblings, reaching tests; unresolved mentions as comments).
- `cg tests --overlay`.
- The overlay prints `overlay includes N uncommitted/untracked file(s)`.
- MCP: tools that take `method` also accept `symbol`; `impact` takes `compact`. With several graphs, `graphs` ends with a `select:` line and an ambiguous call names an example `graph=`.

### Fixed
- `diff-impact --overlay` (and the stale marks) diffed the checkout the graph was built from, not the one you run in, so a graph from another clone or CI showed "changed symbols (0)" for uncommitted and untracked changes. Without `--root`, the current checkout is used; the graph's own root only when it lies inside it.

### Not yet
- `--pr` reads the PR body only; it does not check out the PR.
- MCP `impact` has no `max_depth`.
- `writes:` looks one call deep from the changed symbols.

## [0.26.0] - 2026-12-11

### Added
- `READS_CONST` edges (PHP): who reads a class constant, enum case or global constant, with the line. Forms: `Foo::BAR`, `\Ns\Foo::BAR`, an imported alias, `self::` / `static::` / `parent::` (resolved to the right class, including inherited and interface constants), `Status::Paid` (also `->value`), `$typed::BAR`, and global `define()` / `const` constants (now nodes). Reads in property defaults, constant and enum case values and attribute arguments start at the class; parameter defaults and method attributes at the method. `resolved` when the class resolves, `heuristic` (unique name) when it does not. The older `USES_VALUE` edge is kept.
- `cg readers Class::CONST` (also the FQN, a subclass that inherits it, a bare `NAME`, `Status::Paid`, a global constant). A bare name that matches several constants lists the candidates with reader counts. `writers` of a constant says nothing writes it. Also in the MCP `readers` tool, with `--overlay` and the stale marks.
- `impact` of a constant lists its readers as callers; `diff-impact` shows them under callers as `(reads const)`, so changing a constant's value shows every reader.

### Changed
- `cg readers` / `writers` on an unread constant no longer fail with a traceback; they say nothing reads (or writes) it.

### Not yet
- A TypeScript-specific `READS_CONST`: `readers` serves TypeScript, Python, Kotlin and Swift constants from their existing `USES_VALUE` edges.
- Dynamic reads (`constant('X::NAME')`, `$class::NAME` with an untyped `$class`) are heuristic by name only.

## [0.25.0] - 2026-12-11

### Added

- PR overlay: `cg diff-impact --overlay` re-indexes only the files changed since the graph's commit (to the head, or the working tree with untracked files) on a sparse copy of the checkout, and answers from a copy of the graph with those files' nodes and edges replaced (deleted files removed). The main DB is never modified; the overlay is cached under `<cache>/overlay/` and reused while the changed files are the same, and stderr prints its time. Symbols the graph did not have get callers and callees and are marked `(new in PR)` (JSON `new_in_pr`). If the overlay cannot be built, the command warns and answers without it (exit 0), never a full rebuild. See [Review scope](docs/diff-impact.md#overlay).
- `--overlay` (or `CG_OVERLAY=1`) on `search`, `snippet`, `impact`, `node`, `writers`, `readers`, `reaches` and `downstream`.
- Per-result stale marks: in those commands, in `diff-impact` hits and in MCP replies, each hit whose file changed since the graph's commit ends with `stale: re-read` (JSON `"stale": true`); unmarked hits are current. MCP structured replies carry a `freshness` object. The changed-file set is cached for `CG_STALE_TTL` seconds (default 5). No marks without a recorded commit, outside a git checkout, or on a graph of several repositories.

### Changed

- The `diff-impact` freshness line reads `behind: N files changed since graph (marked stale; all other results current)`, and `ok: overlay re-indexed N changed files at head (all results current)` with `--overlay`.
- `diff-impact` ignores whitespace-only added lines when it maps a diff to symbols on the new side, so a blank line between two methods no longer lists the class around them.

### Not yet

- The MCP server does not serve the PR overlay yet (marks and freshness are served). `cg tests`, `affected`, `routes` and the other commands take no `--overlay` yet.

## [0.24.1] - 2026-12-11

### Added

- `cg diff-impact --phpunit`: a last `phpunit` section with one ready-to-run command for the affected PHP tests, `php artisan test` when the root has an `artisan` file, else `vendor/bin/phpunit`, with one `--filter` regex OR-joining `^Class::method\b` (or `(^|\\)Class::` when only the file is known). Over about 2000 characters it lists the test files instead; with none it prints `(no PHP tests affected)`. `--json` has it as `phpunit_command`; `--phpunit --no-tests` prints only that line. Test rows in `--json` also list their `cases`. See [Review scope](docs/diff-impact.md#phpunit-command).

## [0.24.0] - 2026-12-10

### Added

- `cg diff-impact <base> [<head>] --db DB`: the review scope of a git diff from a prebuilt graph, so the head does not need its own index. The changed line ranges are mapped to the graph's symbols (the old side when the graph was built at the base, the new side when it was built at the head). For each changed symbol it lists the callers and callees (`--depth`, default 1), the test files that reach it (`--no-tests` to skip), and with `--clients LINKED_DB` the client call sites of a changed route handler. Declarations added in the diff that the graph does not have are listed as `(new, not in graph)`. One `path:line  Symbol  (kind)` line per hit, at most `--limit` (default 50) in total with `… N more (use --limit)`; `--json` gives the same data with `freshness` and `truncated`. Line 1 is the freshness line: `graph <sha> head <sha> ok`, or `behind: N changed files since graph` with those files listed. Exit 2 for a missing DB or a bad revision. See [Review scope](docs/diff-impact.md).
- `.cg.yaml` key `diff_impact.deep_paths`: globs or name substrings whose changed symbols `cg diff-impact` walks 2 hops. `cg config show` prints it.

## [0.23.14] - 2026-11-12

### Added

- `python -m cg_code_graph` runs the CLI with the interpreter that installed the package. `cg doctor` prints that command and, when the `cg` script is installed off PATH, the exact `export PATH=...` line. It does not edit shell startup files (#240).
- `cg install --yes --project` writes without a prompt. When no MCP host config exists, `--yes` selects Cursor and writes `.cursor/mcp.json` (#246).
- Indexing records the git commit in `<db dir>/.cg-head` (and `<db>.cg-head`) via a temp file renamed into place. The MCP `graphs` tool uses that stamp. Freshness is `missing` when nothing was recorded and `unknown` only when a read fails (#246).
- Docs page [Cloud agent bootstrap](docs/cloud-agents.md): install, PATH, `.cg-head`, heuristic versus exact, compact flags, MCP (#247).
- `search`, `snippet` and `impact` accept `--compact` (also `CG_OUTPUT=compact`): fewer rows, short paths, and a footer that names `cg explore --budget`. Default text and `--json` are unchanged (#244).
- `cg detect` lists Swift from a nested `Package.swift`, an `.xcodeproj` / `.xcworkspace`, and `.swift` sources (using the Swift plugin's skip list), and records `modes.swift` when exact mode is unavailable. Kotlin and Java are listed from `.kt` / `.java` the same way, so the languages detect reports include the ones index runs (#241).
- Localization catalogs become `i18n` nodes and literal uses become `USES_I18N` edges: Apple `.xcstrings` and `.strings`, Android `res/values*/strings.xml` (`R.string` / `@string`), and locale JSON under `locales` / `i18n` / similar. Swift `String(localized:)`, `NSLocalizedString`, `LocalizedStringResource`, and `Text("key")` when that key is in an Apple catalog, are linked. A template or a variable is not a key. Existing Nuxt `i18n` nodes are kept (#245).

### Changed

- README, the install page and the PyPI description state that cg is a Python package (`pip install cg-code-graph`), not a Rust crate. `cargo install` does not apply (#249).
- A rejected short or grep-style flag (`-k`, `-A`, `-C`, `--depth`, `--name`) fails with a one-line hint that names the long option that already exists. The flag is not accepted as an alias (#243).
- An unknown subcommand names the closest real commands (`cg callers` suggests `cg impact`, `cg node`, or `cg readers`) instead of printing the full command list (#248).

### Fixed

- The incomplete-graph CLI test inherits the interpreter environment and sets `PYTHONNOUSERSITE=1`, so emptying `HOME` does not drop packages installed for that interpreter.

## [0.23.13] - 2026-10-20

### Changed

- `cg index` no longer exits 0 with a near-empty graph when a supported language could not be indexed (missing PHP,
  Composer / `cg setup php`, or Node). Each skipped language prints `cg index: WARNING: <lang> <n> files not indexed`
  with the fix, the stats JSON lists them under `incomplete`, and when they are at least half of the supported source
  files `cg index` prints `cg index: ERROR: incomplete graph` and exits 3. The graph is still written;
  `--allow-incomplete` keeps exit status 0. Monorepo `apps` indexing applies the same rule per app (#239).

## [0.23.12] - 2026-10-19

### Added

- Kotlin exact mode maps scip-java property terms (`Cart#label.`) and the synthetic `getLabel()` / `setItems()` /
  `isReady()` at the property's spelling: a stored property is `READS_PROP` / `WRITES_PROP`, a custom accessor is
  `CALLS` with `property: read`, `write` or `read_write` (from `=`, `+=`, `++`). Covered files drop the heuristic
  accessor calls. A declared `fun getX()` stays a call where the source spells `getX` (#105).
- Kotlin: an interface or abstract `val` / `var` with no accessor becomes a property node (`property: abstract`) when an
  override has one, with `IMPLEMENTED_BY` from an interface property and `OVERRIDDEN_BY` from an abstract or open one
  (#105).
- Java `getX` / `setX` / `isX` on a Kotlin property uses the same property nodes in heuristic and exact mode (#105).
- Swift `@AppStorage` / `@SceneStorage` fields that share a wrapper and key are linked with `SHARES_STORAGE` (#235).

### Changed

- Kotlin `$name` inside a string template and a field read through an extension receiver
  (`fun Cart.total() = items.size`) record `READS_PROP` (#235).
- A second branch on the same line keeps its own edge: the edge key includes `branch`, Kotlin / Swift construction
  branches are queued in source order, and the TypeScript extractor does the same for `RENDERS` (#235).

## [0.23.11] - 2026-10-19

### Added

- `cg roundtrip --all` (MCP `roundtrip(prop="")`): every stored property in one pass, listing only the round trips.
  About 1 s on a 5,000-field iOS app, where one call per property took minutes (#233).
- Compose state in a local delegate (`var count by remember { mutableIntStateOf(0) }`, `by rememberSaveable { }`,
  `by mutableStateOf()`, `by vm.state.collectAsStateWithLifecycle()`, `by produceState`) is a `field:<function>.<name>`
  node (`property: state`, `hook`, `local`) with READS_PROP / WRITES_PROP for bare uses in the function and its
  lambdas (#234).
- Vue Options API templates: a bare `{{ count }}`, `:title="label"` or `@click="count++"` reads / writes the `data()`
  key (`template: true`); a `v-for` variable of that name does not (#234).

### Changed

- `cg lint async-state`: a call of a project Kotlin `suspend` function (`val hits = repo.find(q)` inside `launch { }`)
  is an await point. `incomplete-cache-key` counts a Swift / Kotlin field used without `self.` / `this.` as an input,
  unless the function calls methods on it. `two-writers` treats a sentinel reset (`= AsyncData.Loading()`,
  `= UiState.Idle`) as a default (#233).

## [0.23.10] - 2026-10-19

### Added

- `cg parity --structure` pairs the missing members of a matched type inside the counterpart type: with an unmatched
  member or a top-level function that makes the same paired calls (`duplicatePlants` ↔ `copySelected`), or with a
  `case .x:` arm of a Swift `receive(_:)` / `perform(_:)` switch (`handleHelpCenterClick` ↔ `case .helpCenterTapped`,
  `case` in JSON). On Bitwarden: 19 more iOS → Android and 62 more Android → iOS pairs (#227).

### Changed

- A Swift `receive(_:)` / `perform(_:)` method with `case .x:` arms is no longer paired as a whole with one handler.

## [0.23.9] - 2026-10-19

### Added

- Swift platform files: `Foo+iOS.swift`, `Foo.macOS.swift` and files in an `iOS/` / `macOS/` / `watchOS/` / `tvOS/` /
  `visionOS/` folder are built for that platform and unknown on the other Apple platforms, when Xcode target membership
  does not say. A guess: it never makes a dead branch, and `platforms.path_conventions: false` turns it off (#230).

### Changed

- Swift and Kotlin receivers are typed through call chains (`shop.engine().run()`, `makeShop().engine()`), locals
  initialised from one (`let e = shop.engine()`), `Self` return types (`Sub.make()` on a `class func make() -> Self`) and
  generic substitution (`Garage<Engine>(…).get()` with `func get() -> T`). Kotlin expression bodies (`= Engine()`) count
  as the return type. Fewer name-bound and candidate edges (#229, part of #109).
- `#available` branches are column-precise: `if #available(…) { a() } else { b() }` on one line and `} else { b() }`
  on the closing line no longer mark `b` as guarded; conditions after the check (`, x.isOn`) are (#230, part of #225).

### Fixed

- Swift `Self(…)`, implicit `.init(…)` (from the annotation or the declared return type) and nested-type initializers
  (`Point.Delta(…)`) are `INSTANTIATES` plus `CALLS` to the `init` (#231, part of #108).
- A bare Swift `class func` / `class var` is static, so calls through a subclass resolve (#229).

## [0.23.8] - 2026-10-19

### Added

- `cg parity --structure` pairs types still missing by the fields they declare (confidence `fields`). Stored properties count under their wire names: Swift `CodingKeys` raw values, or Kotlin `@SerialName` / `@SerializedName` / `@Json(name =)`. So a Swift `Codable` model meets its renamed Kotlin `@Serializable` port. Enum cases are compared with enum cases. On Bitwarden this adds 52 and 55 inferred pairs, mostly request / response models and their `…Json` counterparts. See [parity.md](docs/parity.md) (#226, #93).
- Image and raw resources (`Image("x")`, `UIImage(named:)`, `Asset.Images.x`, `Image(.x)`, `R.drawable.x`, `Res.drawable.x`) are a structure feature (`res:`) (#226).
- `cg parity --both-sides` lists the matched pairs and what only the target has (`== ONLY IN TARGET`, `--json` `target_only`): unmatched target types and top-level symbols, plus unmatched members of matched target types (#226).

### Changed

- `cg parity --structure`: a pair whose shared uses are all generic (found in more than three files on a side, such as `l10n:cancel` or `l10n:yes`) now needs two shared name words. Numbers are in [validation-log.md](docs/validation-log.md#parity-fields-resources-generic-keys-93) (#226).

## [0.23.7] - 2026-10-19

### Added

- Dead branches: code under nested conditional compilation whose combined condition holds on no known target (`#elseif os(macOS)` inside `#if os(iOS)`, `#[cfg(windows)]` inside `#[cfg(unix)]`, `#ifdef _WIN32` inside `#ifdef __linux__`) gets `attrs.dead_branch`, and its calls, reads and writes to other code are dropped, so `readers` / `writers` / `impact` no longer list it. `cg platforms divergence --kind dead_branch` (and the MCP `platform_divergence` tool) lists each region with its lines, the conditions that contradict and the references left out. Conditions that also cover other systems (Cygwin, MinGW, BSDs) and directory-name guesses never count. See [platforms.md](docs/platforms.md) (#222).
- C / C++: per-platform CMake source lists (`if(WIN32)`, `if(APPLE)`, `if(CMAKE_SYSTEM_NAME STREQUAL "Linux")`, `elseif` / `else`, `list(APPEND ...)`, `target_sources`) decide which targets build a file, replacing the directory-name guess. Read without running CMake; `platforms.cmake_membership: false` turns it off (#111).
- `platforms.compile_commands` in `.cg.yaml`: one `compile_commands.json` per target build gives exact C / C++ membership, winning over the CMake lists. Targets without a database stay unknown (#111).
- Tauri events: `emit` / `emit_to` / `listen` in Rust and `emit` / `listen` / `once` in JS / TS are `tauri-event` bridge endpoints linked across the process boundary, with `no_receiver` / `no_sender` checks; `tauri://` built-ins and listeners with computed names are exempt. See [bridges.md](docs/bridges.md).
- Svelte components (`.svelte`) are indexed through the TypeScript extractor like Vue: `<script>` blocks plus `on*={handler}` attributes, with references on the component node.
- `platforms.processes` in `.cg.yaml` declares Electron / Tauri process roles by path glob (`main`, `preload`, `renderer`, `webview`, `core`, `worker`), overriding the inferred role.

### Changed

- A Linux-named file (`*_linux.c`, `linux/`) without a build list is unknown on Android instead of absent there.
- `__PASE__` and `__illumos__` count as other systems in C conditions.
- `.svelte` is no longer listed as unsupported by `cg completeness`.

### Fixed

- `.cg.yaml` validation rejected `platforms.xcode_membership`.

## [0.23.6] - 2026-10-17

### Added

- Default arguments in TypeScript / JavaScript, Kotlin, PHP and Python, as already done for Swift: a call inside a parameter's default value is an edge from the declaring function with `attrs.default_arg`, which `impact` lists as `via default argument` without walking it. In TypeScript / JavaScript, Kotlin and PHP (8.1 `new` in initializers), where the default runs on every call, a resolved call that leaves the argument out (or passes `undefined` in TS) also gets an edge from the caller to the default's callee with `attrs.omits_default` and `attrs.default_of`, so `impact` on that callee lists the callers that run it. Named and trailing-lambda arguments count; a call with a spread argument gets none. Python evaluates defaults once at `def` time, so only the declaration edge is marked. See [schema.md](docs/schema.md#default-arguments) (#212).
- `docs/validation-log.md` records the `cg affected` hand-check of 20 (file → test) pairs: immich `server/` 20/20 after the TypeScript fix below, flask 9/20 (the misses are filed as #221), and the Swift narrowing numbers (#199, #218).

### Changed

- Swift heuristic mode narrows selector candidates: a local assigned from a project function or static factory with a declared project return type (`let b = makeBridge()`, `let s = Store.shared()`, `-> Self`) gets that type, and a selector with only one visible declaring type binds by name instead of as a candidate. `private` / `fileprivate` members, and members of a file-private type, count only in their own file; an overload set split across files or across access levels stays visible. Candidate edges drop on most corpora (Kingfisher 206 → 197, SwiftUIX 454 → 441) with exact-mode precision and recall on Alamofire unchanged; numbers in [validation-log.md](docs/validation-log.md#swift-selector-narrowing-218) (#218).

### Fixed

- TypeScript: an instance method no longer gets `OVERRIDDEN_BY` (or `IMPLEMENTED_BY`) from a base class's `static` member of the same name, so a base service's `static create(...)` factory is not an override target of every subclass's `create`. Found by the `cg affected` hand-check (#199).


## [0.23.5] - 2026-10-17

### Changed

- Laravel API routes are stored and shown at their served path: a route in `routes/api.php` (or `routes/api/`) served at `/api/v1/orders` is `route:POST /api/v1/orders` in `cg routes`, route ids, `route:` specs and the viz, instead of `POST /v1/orders`. The prefix is read from `bootstrap/app.php` `withRouting(api:, apiPrefix:)`, from route files mounted in its `then:` closure (`Route::prefix('webhooks')->group(base_path('routes/hooks.php'))`) and from a Laravel ≤ 10 `RouteServiceProvider` group; `api` when nothing configures it. `web.php` stays unprefixed. Routes keep `attrs.declared_uri` and `attrs.prefix_from`. A `route:` spec with the declared path still resolves, with `note: declared path; served as POST /api/v1/orders`. `cg link` and `cg tests` match on the served path; the hard-coded `/api` variant is used only for the default prefix and for graphs built by older versions. **This affects saved plans, baselines and scripts that name Laravel API routes by id**: re-index, and update ids that should show the served path (#191).
- `routes --writes` drops writes a route reaches only through overrides its receivers cannot dispatch to, with the same receiver narrowing as `downstream` (#120): its direct tables now agree with `downstream` of the route. A write reached only through an override hop whose receiver type is unknown is still listed (#149).

### Added

- Laravel: routes registered in loops over literal data are unrolled: `foreach` over a literal list or `key => value` array (or a `$var = [...]` assigned before it, or a class constant), `collect([...])->each/map`, `array_map` / `array_walk` and an enum's `cases()`. The loop variables are substituted into the path, name, middleware, `->defaults()`, `->where*()` and the action, and each route carries `attrs.unrolled_from` (`file`, `line`, `binding`); `cg routes` marks it `(unrolled: $genre = 'fiction')`. A loop over data cg can't evaluate, or with more than 64 combinations, stays a `laravel_loop_routes` blind spot with the reason (`iterable not literal`), and unrolled loops are no longer counted there (#184).
- Laravel routes keep `->defaults()` as `attrs.defaults` and `->where()` / `whereNumber()` / `whereUuid()` / `whereIn()` / ... as `attrs.where` (#184).
- Nuxt Nitro: object-form handlers (`defineEventHandler({ onRequest: [...], handler })`) route to the `handler` function, with `onRequest` / `onBeforeResponse` hooks as `USES_MIDDLEWARE` targets; `nitro.handlers` / `serverHandlers` entries in `nuxt.config` become routes (`attrs.registered_in`); `routeRules` with `proxy` mark the routes they cover (`attrs.proxy`) or add a proxy route; `server/` directories of local layers in `extends` are scanned; and a `server/middleware` handler that returns early outside a path prefix applies only to routes under it (`heuristic`) (#217).

### Fixed

- `downstream` and `impact` no longer follow every override after a `$this->m()` or `parent::m()` call: `$this->` keeps the receiver the path entered the method with (so a queued job's `$this->execute()` reaches its own class's override, not every sibling's), and `parent::m()` runs exactly the parent method with no override hop (#148).

## [0.23.4] - 2026-10-17

### Changed

- `readers` / `writers` of a Swift stored property show each site's `platforms=` when the property has per-platform declarations, and `field:<Type>.<name>@<line>` names one of them (#219).

### Fixed

- Swift: a stored property declared again in another `#if` branch (inside one type, or in a per-branch variant of the type) is its own `field:<Type>.<name>@<line>` node instead of being dropped, and `READS_PROP` / `WRITES_PROP` are narrowed by platform like `CALLS` (#201): a read made under `#if os(macOS)` links only the macOS declaration, and code built everywhere links every declaration (#219).

## [0.23.3] - 2026-10-17

### Added

- Swift: a call that leaves out a defaulted argument gets its own `CALLS` edge to what the default calls, at the call site, with `attrs.omits_default` (the parameter label) and `attrs.default_of`. `impact` on the default's callee lists the callers that omit the argument (`through an omitted default argument`) and not those that pass it; `callers` labels them `(runs the default of gamut: in render)` and the declaration edge `(parameter default gamut:)` (#212, Swift part).

### Changed

- `impact` and `callers` count selector-only candidates (receiver type unknown, #83) apart from resolved callers: `transitive callers: 3 (+1 candidate)`, `direct callers: 2 (2 sites); candidate callers: 1 (1 site, ...)`, and `callers_resolved` / `callers_candidate` in the JSON. Candidates show their fan-out (`(candidate, 1 of 3 methods named refreshStatus)`, `candidate_of` in JSON) and are left out of `callers by module`. A caller without a module (a free function) is grouped as `<file> (top level)` instead of `?` (#204).
- MCP `node` prints neighbours as `<id> :<line>`, so a per-platform variant reads `refreshStatus@24 :12` instead of `refreshStatus@24@12` (#201).
- tree-sitter-swift 0.7.4 is supported (pin lifted to `<0.8`): `!Type.method()` parses with the operator around the callee and is unwrapped; members after an unknown attribute macro parse without recovery. Every Swift fixture gives the same graph on 0.7.3 and 0.7.4; corpus differences are listed in `docs/validation-log.md` (#199, part).

### Fixed

- Swift `#if` / `#else` variants: a reference made where only some targets build (a macOS-only caller or call) links only the per-platform definitions built on one of those targets, so a macOS-only call no longer reaches the `#else` stub and the stub no longer looks reached by macOS-only code. A reference whose definition is not built anywhere the site is moves to the sibling definition that is, and a `#else` type with no `init` of its own uses its implicit initializer instead of being bound to a sibling variant's `init`, so `platform_divergence` reports no false missing callee. References from code built everywhere still link every definition. `callers` counts a site linked to several variants once (#201).
- Swift exact mode keeps the `default_arg` mark on a parameter default's call, so `impact` does not walk the declaring function as an unconditional caller (#208).

## [0.23.2] - 2026-10-17

### Added

- Nuxt: Nitro server routes. Each file under `server/api/` becomes `route:<METHOD> /api/<path>` and each file under `server/routes/` becomes `route:<METHOD> /<path>` (root `server/` and Nuxt 3 `<srcDir>/server`), entry `http_route`, `framework: nuxt`. The method comes from the file suffix (`plants.get.ts` → `GET /api/plants`, `plants/[id].put.ts` → `PUT /api/plants/{id}`), no suffix is `ANY`, `index` is the directory, `[...slug]` is `{slug*}`, and `(group)` directories and `.dev` / `.prod` suffixes are dropped. The route `ROUTES_TO` its default-export handler (`defineEventHandler`, `defineCachedEventHandler`, a plain function). `server/middleware/*` handlers are `USES_MIDDLEWARE` targets of every Nitro route, and `server/plugins/*` handlers are entry `main`; both carry `attrs.nitro`. Same-origin `$fetch` / `useFetch` / `useLazyFetch` / `ofetch` calls with a literal or template path get `MATCHES_ROUTE` to the route, so `impact`, `reaches`, `routes` and `api-calls` cross from a page or composable to the server handler. The most specific route wins over a catch-all, and a route whose handler calls `proxyRequest` / `sendProxy` (`attrs.proxy`) is not a link target. The Nuxt stats have a `nitro` block (#216).
- `cg doctor` says when a newer cg release is on PyPI: one request with a 2 s timeout, cached for a day in the user cache (`update-check.json`), silent when offline. `cg --version` repeats the notice from that cache and never connects. Indexing, queries and the MCP server never check. `CG_NO_UPDATE_CHECK=1` turns it off; it is also off under CI and in tests (#98, part).

### Changed

- Nuxt i18n keys have a source location: `i18n:<key>` sits at the key's line in the default locale's file (`i18n.defaultLocale` in `nuxt.config`, else the first locale found), and `attrs.definitions` lists `{locale, file, line}` for every locale file and SFC `<i18n>` block. `attrs.missing_locales` names the locales without a key the default locale has, and `attrs.uses` counts the uses. `cg search` prints `file:line (N locales, M uses)` and `missing: …`, and `cg node` prints the definitions. Locale files are read from `i18n.langDir` (under `i18n/`, the srcDir or the root) as well as the old dirs, `.yaml` / `.yml` files are read, `i18n.locales[].file` names a file's locale, and a file keyed by locale codes such as `es` or `pt-BR` defines each locale instead of being flattened as `es.orders.cancel` (#182).
- `USES_I18N` propagates: the components and pages using a key are its dependents in `reaches` and its callers in `impact` (with entry points), and `downstream` from a page lists the keys it shows (#182).
- TypeScript test trees: a nested `playwright/` or `cypress/` directory anywhere (`help/playwright/`), and a nested `e2e/` outside the source dirs, are test roots like the top-level ones. Their specs are `test` nodes and their helper modules are test code that `search` finds, instead of being reported as unmapped or excluded (#156).
- `cg snippet` (and the MCP `snippet` tool): an ambiguous name or a miss ends with a `cg search <name>` hint; `--json` has it as `hint` (#156).

## [0.23.1] - 2026-10-16

### Changed

- `cg install` (project scope) also writes a short "use cg first" rule for agents: a `<!-- cg:start --> ... <!-- cg:end -->` section in `AGENTS.md` and `.cursor/rules/cg.mdc` with `alwaysApply: true`. The rule says to use `search`, `impact` / `reaches` and `snippet` before grep or opening whole files, and `graphs` when unsure which graph. A re-run replaces only the marked section and keeps the rest of the file. An existing `cg.mdc` without front matter gets the header added once. `cg uninstall` removes the section and deletes a file that held nothing else. `--no-rules` skips it, and `--global` never writes it (#215).
- cg-mcp's `initialize` instructions are now short and directive (under 600 characters): use cg before grep or opening files, `search` / `impact` / `reaches` / `snippet` / `explore`, `graphs` when unsure, and normal search only for what cg reports as not covered. The previous long reference text is the resource `cg://guide`. Each core tool's description opens with when to use it, and `node` lists the common spec forms.

### Fixed

- Nuxt: the root-level `server/` (Nitro `api/`, `routes/`, `middleware/`, `plugins/`, `utils/`) and `shared/` directories are source dirs next to the srcDir, so their TypeScript files are indexed instead of reported as unmapped in a Nuxt 4 `app/` layout or a Nuxt 3 project with a non-root `srcDir`. This also applies after `nuxi prepare`, whose app tsconfig leaves `server/` out. The Nuxt stats list them as `side_dirs`, and the coverage hint for an unmapped file in a Nuxt project names the dirs that were read (#214).
- `cg link` no longer reports a call as `external (other origin)` because its base name is a config path such as `{runtimeConfig.SERVER_API_URL}`, `runtimeConfig.public.apiBase` or `VITE_API_BASE_URL`: `server`, `backend`, `public`, `runtime`, `config` and framework prefixes are generic, and camelCase and `_` separate words like `-`, so `ORDERS_API_URL` names an `orders-api` repo. An origin that matched a linked server for another call from the same client is not treated as external (#185).
- Tests: the Nuxt sample's relink expects 3/6 live call sites, since `placeOrder` has no live caller (#180).

## [0.23.0] - 2026-10-16

### Changed

- MCP per-graph `tools` (written by `cg install --migrate`) apply to calls. The process lists one set: `--tools` / `CG_MCP_TOOLS` when set, otherwise the union of the graphs' allowlists. A tool omitted from the resolved graph's allowlist returns `tool <name> is not allowed for graph <name>`. A shorter allowlist on one graph does not drop tools the other graphs allow (#200).
- MCP graph resolution, when several graphs match a path or the working directory and none is a root superset of the others: if exactly one match's roots are only the repo that contains the path, that graph is selected; otherwise the configured default is used when it is one of the matches; otherwise the choice list is unchanged. A shared `backend` directory with `backend` plus `appA+backend` and `appB+backend` selects `backend` (#200).
- Tests that need the Dart extractor, Swift, or Cargo (`test_dart_isolates`, the Dart cases in `test_process_runs`, `test_coverage_reports_swift_heuristic`, `test_realtime_native`) skip with a reason when that toolchain is missing or unusable (tests).
- `route:VERB /path` is an exact route match in every command that takes a spec and in the MCP tools (verb case-insensitive; `:id`, `{id}` and `{order}` match one `{param}` segment). A `*` in the path, or `route:* /path`, is the wider form. `cg api-calls` applies a `route:` spec to the matched route only. An unknown route exits 1 with `no such route: VERB /path`, up to five nearest routes, and `--json` `{"error": "no_such_route", "spec", "suggestions"}` (#187).
- `cg link` does not suffix-match a client call onto a route in another service when the client's origin is known. An env placeholder or literal base URL that names one linked repo is matched only against that repo. An origin that names none of them is `external (other origin)`. A suffix match drops only a base prefix (`api`, `v1`), so `/status` does not match `/payments/{id}/status` (#185).
- `cg api-calls` marks a matched call site `(no live caller)` when no entry point reaches the calling function (test entries excluded), and `(no live caller found; N files not indexed)` when unindexed TypeScript or unresolved Vue navigation could hide a caller. A function exported from `package.json` `main` / `exports` is `(exported)`. The summary counts endpoints with no live caller. `dead` lists those endpoints. `--json` sets `live` on the endpoint and each call site. `cg link` reports the same matches under "Matched, no live caller" and does not count them as live call sites, so `call sites: N/M matched` in the link report (and the rate a refresh guard compares) can drop after upgrading even though the same routes match (#180).

## [0.22.0] - 2026-10-16

### Added

- MCP: one `cg-mcp` process can serve many graphs (#200). Graphs come from repeatable `--db` (`NAME=PATH` or a path), `--db-dir`, and a registry file (`~/.config/cg/graphs.toml`, or `CG_GRAPHS` / `--graphs`). Each entry has a name, a database path and repo root(s), including a combined graph. The `graphs` tool (included in `--tools core`) lists name, roots, languages, indexed commit and freshness. Other tools take an optional `graph` argument; when it is omitted the server resolves from a path in the call, then MCP roots (`roots/list`) or the working directory, then the configured default, and returns the choices when more than one graph matches. Replies name their graph. Each call opens its own connection, so unused graphs are never opened. A single `--db` is unchanged: no `graph` field and no new argument. `cg install --global --registry` writes that one entry. `cg install --migrate` folds per-repo `cg-*` host entries into the registry (dry run; `--apply` writes and keeps a `.bak`). Follow-ups: When several registered graphs match a path or the working directory and one graph's roots contain the others, that graph is selected. Otherwise the choice list is unchanged. `cg install --migrate` stores each entry's `--tools` or `CG_MCP_TOOLS` on the graph (and warns when one server allowlist cannot represent them), folds a plain `cg` entry that has its own `--db`, resolves a relative `--db` to an absolute path, and writes timestamped `.bak` files. The unused connection pool is gone; each call still opens its own store.

### Changed

- `platforms divergence --kind variants` JSON: for per-platform definitions, each `used_at` item is now an object `{"at": "file:line", "platforms": [...]}` instead of a `"file:line"` string, and only call / function-reference sites are listed (imports are not). Per-file variant groups keep strings. Scripts that read `used_at` should accept both shapes (#211).
- `impact --platform X` no longer lists targets that are not built for X in `targets`; they move to `platform.targets_not_built` (CLI, MCP and JSON), are not walked and their edges are not counted as other incoming edges. When every match is dropped, the reply says the spec is not built for that platform (#202).
- A bare name in `impact`, `callers` and `node` now matches Swift, Kotlin, Java and ObjC functions and methods of that name as well as TypeScript, Python and Dart ones, so a common method name can return more targets than before; qualify it (`Type.method`) to narrow. Swift static methods, `#if` variants and computed properties are included, and completeness follows those targets (#206).
- Swift calls made from a parameter default are `CALLS` edges with `default_arg`; `impact` lists them as "via default argument" instead of walking them as callers, and `siblings` ignores them, so callers that pass the argument no longer inflate the callee (#208).

### Fixed

- SwiftUI `NAVIGATES_TO` evidence is the line that constructs the destination (`LabelSheet(...)`, `NavigationLink(destination:)`, or the view inside `.sheet` / `navigationDestination`), including when that call sits in a modifier chain (#210).
- An empty-tuple parameter type (`coordinator: ()`) is left as written. tree-sitter-swift 0.7.3 parses it; the empty-tuple value rewrite was turning it into `0` and flagging the file (#205).
- `platforms divergence --kind variants` records each "used at" site with the platforms that build that site. With `--target`, only sites built for that target are listed (CLI, MCP and JSON) (#211).

## [0.21.2] - 2026-10-16

### Added

- Laravel: column writes through mass assignment (#177). `$book->update($request->validated())`, `Book::create($data)`, `fill` / `forceFill`, `updateOrCreate`, relation `create`, `new Model($data)` + `save()` and query-builder `->update($data)` now record `WRITES_COLUMN` (`resolved`) for the keys of the request array: FormRequest `rules()` top-level keys or the inline `validate([...])` keys, narrowed by `only` / `except`, followed through locals, parameters, `array_merge` and `[...$request->validated()]`, then filtered by the model's `$fillable` and `$guarded` (a validated key that `$fillable` drops gets no edge; `forceFill` / `forceCreate` and builder writes skip the filter). `$request->all()` / `input()` use the `$fillable` keys at `heuristic`. The edge has `attrs.via` and `attrs.keys_from`, and `cg node` prints them. `cg routes --reaches books.age_rating` and `cg writers books.age_rating` now list the PUT route that writes the column. The bookstore sample gained `age_rating` and `reviewer_note`.

- Database connection on table and column edges (#179). `READS_TABLE`, `WRITES_TABLE`, `READS_COLUMN` and `WRITES_COLUMN` edges (mass-assignment writes included) have `attrs.connection`: the query's own `Model::on(x)`, `DB::connection(x)->table()` or `setConnection(x)`, then the model's `$connection`, then `database.default`; a dynamic name keeps its pattern (`legacy_{store.id}`), an unresolvable one is `?`. `reaches`, `routes --reaches`, `writers` and `readers` show `conn=<name>` for a non-default connection, `impact` prints a `connections:` line with the evidence, and `--connection NAME` on `reaches`, `writers` and `readers` (and `connection` on the MCP tools) filters, listing the connections seen when nothing matches. A table used on several connections stays one node with `attrs.connections` (edge counts) and one `CONNECTS_TO` per connection. `reaches` on a table now also follows its columns. The bookstore sample gains `ArchiveService` and `ArchiveController`.

- MCP listing files: `server.json` for the MCP Registry (`io.github.cyberchronos00/cg-code-graph`, PyPI package, stdio, `--db` defaulting to `out/graph.db` and `--tools core`), the matching `mcp-name` marker in the README, a root `.mcp.json` / `mcp.json` that starts `cg-mcp` through `uvx`, Cursor and Grok plugin manifests (`.cursor-plugin/plugin.json`, `.grok-plugin/plugin.json`) and a square logo under `assets/`. A `cg-code-graph` command (same as `cg-mcp`) lets `uvx cg-code-graph` start the server. [MCP server](docs/mcp.md#use-as-an-mcp-server) gains a "Use as an MCP server" section: index first, then add the server.

### Changed

- `cg readers` and `cg writers` take column specs (#178): `table`, `table:X`, `table.column`, `column:table.column`, `Type.prop` and `Class::$prop` go through one resolver, and a spec that is both a property and a column lists both groups. `writers` of a column lists the column writers, then a separate "table-level writes (columns not recorded)" group (without functions that already record a column write to that table). `readers` now reads `READS_TABLE` / `READS_COLUMN` (grouped by column) and lists `MENTIONS_COLUMN` last, labelled as heuristic. Errors are language neutral (`no stored property, table or column 'X' in the graph`), list a table's columns and close matches for an unknown column (`table books has no column 'titel'; similar: title`), and show the Swift / Kotlin `field:` hint only when the graph has those languages. `--json` rows carry `target_kind` and `group`. The MCP tools `readers` and `writers` match the CLI. The bookstore sample's `docs/mcp/sample_outputs.md` is regenerated.

### Fixed

- Docs: runtime behaviour (exception status, whether a scheduler runs, environment config, data-dependent branches) is out of scope, with the nearest static substitute; `writers` / `reaches` say to check `entries:` for `scheduled` / `queue_job` (#183).

- `cg impact --platform` prints the `cg platforms divergence --target` hint only when divergence for that target has a row for one of the impact targets (#211).

- `cg path` (CLI and MCP) walks the same edge kinds `impact` uses for entry points, including `ROUTES_TO` and `NAVIGATES_TO` (#209).

- `cg coverage` prints every non-zero bucket, `excluded` included, so `indexed` plus the buckets equals `discovered`. `--details` names why each excluded file was left out (`tool config`, `test file`, `.cg.yaml exclude`). A TypeScript-plugin entry with no `.ts` / `.tsx` / `.mts` / `.cts` files is labelled `javascript` (JSON keeps `language` and adds `label`). The query coverage note drops the repo prefix on a single-repo DB (`sh 3 unsupported`) (#192).

- `node`, `impact` and `callers` accept the `Name@N` and `Name@N@line` variant id they print, with no kind prefix (#203).

- `cg impact` (CLI and MCP, with and without paths) appends the file basename, or the shortest unique suffix, when two entries in one group share a display name (#207).

- `cg install` / `config_path` no longer builds a `Path` for a Windows host on POSIX under Python 3.11 (`NotImplementedError: cannot instantiate 'WindowsPath'`).

## [0.21.1] - 2026-10-07

### Fixed

- Redaction no longer affects framework settings whose name merely contains a credential word: a key is a credential only when its last word is `password`, `secret`, `dsn` and the like or it ends in an explicit compound (`api_key`, `signing_key`, `client_secret`, `refresh_token`, ...), and `app.key` / `APP_KEY` count too. A bare `key` or `token` as last word is still redacted by default, as in 0.21.0; it keeps its value only after a known non-secret word (`primary_key`, `foreign_key`, `sort_key`, `cache.key`, `remember_token`, `idempotency_key`, ...) whatever its value looks like, so Laravel `AUTH_GUARD`, `AUTH_PASSWORD_BROKER`, `AUTH_PASSWORD_RESET_TOKEN_TABLE` and `try_it_credentials_policy` keep their values while a value of any shape under a bare `key` / `token` stays redacted (#47).

## [0.21.0] - 2026-10-07

### Added

- `cg surface` part 2d (#47), `unguarded` precision: framework defaults count as guards (Django REST framework `REST_FRAMEWORK` permission classes and an empty `permission_classes` as explicit public access, Laravel global and group middleware from `Kernel.php` / `bootstrap/app.php`, Nest `@Public()` opt-outs, Express `app.use(auth)` by order and mount path), a check at the top of a handler or of a Socket.IO connection is an inline guard, and a table of public-by-design routes (health, sign-in, static, OAuth callbacks, `.well-known`, ...) gets the guard state `public` and is not reported. A case the index cannot decide stays reported at `heuristic` confidence and low severity with the reason in the detail; `medium` is kept for no guard, nothing that looks like a check, and a write reached. `--strict` keeps route-level guards only. New module `cg_code_graph/guard_facts.py`; Express preset key `auth.session_only`. On three public validation corpora the `unguarded` count falls by 82% to 97.5% and the four juice-shop true positives stay (see the validation log).
- AWS SES v2 (`@aws-sdk/client-sesv2` commands, `boto3.client("sesv2")`) and nodemailer SES and Resend transports (`createTransport({ SES })`, `smtp.resend.com`, `nodemailer-resend`) as `external:aws:ses` / `external:saas:resend` systems (#42).
- `cg surface` part 2b (#47): finding `ssrf` for outbound URLs built from request input, closing the #42 "URLs from input" criterion. An index-time pass (`cg_code_graph/ssrf_input.py`) follows request input (Express / Nest / Next / h3 / Hono / Elysia, Laravel and `$_GET`, Django / Flask / FastAPI) through local variables, templates, `sprintf` / `.format`, `new URL` / `urljoin` and one helper level into `fetch` / axios / got / undici / node http, Laravel `Http` / Guzzle / curl / `file_get_contents`, requests / httpx / aiohttp / `urlopen`, and DNS lookups. The fact `url_from_input = {source, key, part, via, checked}` sits on the `HTTP_CALLS` / `CONNECTS_TO` edge (or an `insecure_transport` fact of kind `ssrf` / `dns-input` on the function); `cg api-calls` and `cg external` print `url from input (query.url, url)`. A host or whole-URL flow is a high finding (`resolved` direct, `heuristic` through a helper); a DNS lookup of input is medium; a path- or query-only input on a fixed host and an allow-listed host are recorded, not reported ([docs/surface.md](docs/surface.md)).
- Laravel Echo subscription wrappers (#193): when the whole channel of `echo.private(name)` / `.channel` / `.join` is a parameter of the enclosing function, it is resolved at each call site of that function (literal, template literal or concatenation, so `` privateChannel(`store.${storeId}.orders`) `` is `store.{storeId}.orders`), one `SUBSCRIBES_CHANNEL` edge per call site with `via_helper = {fn, at}`. One nested wrapper level and wrappers imported from composable modules are followed, and `.listen()` events chained on the wrapper call attach to the expanded channel. `cg channels` shows the frontend subscriber and the matched server event. A call site that passes a template built from its caller's parameter keeps that name with a `{param}` placeholder when no outer call site resolves it. A call site with a runtime-valued channel emits no `channel_sub` and is listed by `cg coverage --details` (`realtime_subscriptions_unresolved_wrapper`); deeper chains are counted as `realtime_subscriptions_wrapper_too_deep`. See [docs/channels-and-tests.md](docs/channels-and-tests.md).
- `cg surface` part 2a (#47): an index-time pass (`cg_code_graph/insecure_transport.py`) records `attrs.insecure_transport` facts on the enclosing function or file node and `tls_verify: false` on the outbound edge. New findings `tls-off` (high, outbound: disabled TLS verification in Python, TypeScript, PHP, Rust, Kotlin, Go and others, plus SSH host keys not checked) and `ipc-exposed` (medium, inbound: `postMessage` `'*'`, world-writable Unix sockets, wildcard `externally_connectable`, external listeners without a sender check, Electron `webPreferences`). Insecure gRPC channels are a second `plaintext` producer (`unix:` and loopback targets are only counted). Test files are skipped and counted, `.env` is never read, and `cg external` shows `tls verify off` ([docs/surface.md](docs/surface.md)).
- Push, Firebase, Kubernetes and Docker APIs and key management as external systems (#42 part 3b), from PHP, TypeScript and Python: FCM (`firebase-admin`, `kreait/firebase-php`, Laravel FCM channel) as `external:gcp:fcm`; APNs (`@parse/node-apn`, `apns2`, `aioapns`, `edamov/pushok`, Laravel APN channel) as `external:saas:apns`; Web Push as `external:saas:webpush`; `expo-server-sdk` as `external:saas:expo-push`; Firestore (`external:gcp:firestore[:<collection>]`), Realtime Database, Auth admin and Storage buckets (`external:gcs:<bucket>`) from the Firebase server SDKs; Kubernetes API clients as `external:k8s:<api-group>` with `namespace` on the edge; the Docker Engine API as `external:docker:<socket-or-host:port>` (plain TCP is `tls=false`); AWS KMS (`external:aws:kms[:key]`), GCP Secret Manager / KMS and Azure Key Vault (`external:azure:keyvault[:vault-host]`). MessageBird and Plivo join the SMS providers. A key path written in the code is `credential_source` `file`; a path or key read from an env key is `CREDENTIAL_FROM`; default credentials, in-cluster config and the local Docker socket are `ambient`. Browser Firebase client SDKs are not systems. Rust, Kotlin, Swift and Dart SDK libraries stay out of scope.
- `cg surface` and the MCP tool `attack_surface` (#47 part 1): security views over recorded facts. `--inbound` lists routes (guard state, verified or unverified webhooks, whether they reach a write), WebSocket / Socket.IO / SSE, gRPC / GraphQL / tRPC / JSON-RPC handlers, message consumers, TCP / UDP listeners with their bind exposure, Unix sockets and the modelled IPC handlers; `--outbound` lists every external system with address source, credential source and TLS. Findings `hardcoded` (literal credentials in SDK calls, DSNs and config; the value is never shown), `plaintext`, `unverified`, `unguarded` and `exposed-listener` share one shape (`finding`, `severity`, `confidence`, `protocol`, `node`, `file`, `line`, `entry_points`, `detail`, a line-independent `fingerprint`; `repo` on a combined graph). `--format text|json|sarif` (SARIF 2.1.0), `--fail-on` exits 1, `--protocol`, `--finding`, `--min-confidence`, `--strict`. `.cg.yaml` `surface.ignore` (finding + path / id / fingerprint + required reason) accepts risks; `--show-ignored` lists them ([docs/surface.md](docs/surface.md)). TLS-verification-off, SSRF, insecure gRPC and IPC findings follow in part 2.
- Webhooks (#152 part B): a sender that reads its event from a stored subscription sends one heuristic `endpoint:webhook:<app>:<event>` per event the repo declares (validation enum or list, config `events`, seeders / factories / fixtures / migrations), with `attrs.via = "stored subscription"` and `attrs.source`; an unresolved one stays `{event}`. Subscriber URLs in seed data, config and `.env.example` are recorded as `attrs.subscriber_urls`, and `cg link` pairs them with the other repo's routes (`MATCHES_ROUTE`, heuristic) under "Webhook subscriptions paired by URL" (unmatched URLs are listed as unpaired). A callback URL built from the app's own base (`config('app.url')`, `url()`, `route()`, `APP_URL`, `settings.BASE_URL`) and sent in a callback body key or an SDK `webhooks.create` call adds `REGISTERS_CALLBACK` to the app's route: `cg routes` shows `client: external callback (...)` and `cg link` lists it under "Routes called back by external parties". A webhook route that calls `handleWebhook()` / `processWebhookRequest()` on a run-time resolved driver takes its events, `RECEIVED_BY` and verification (`how = "driver <Class>"`) from every implementation. See [docs/protocols.md](docs/protocols.md#subscriptions-callbacks-and-drivers-152-part-b).
- TypeScript outbound HTTP through `http` / `https` / `node:http` / `node:https` (`request` / `get` with an options object, URL string or `new URL`), `undici` (`request`, `fetch`, `Client` / `Pool` `.request({ path, method })`) and `got` (`got(url)`, `got.post`, `got.extend({ prefixUrl })`) is a client endpoint. The host comes from a literal, `process.env.X` (`origin_kind` `env`) or a const map indexed by a parameter (`HOSTS[env]`, one endpoint per value, `heuristic`); third-party hosts reach `cg external` as `external:https:<host>:443`. New blind spot `ts_unrecognised_http_client` (category `endpoint`) for a file that calls an imported HTTP client (`http`, `https`, `undici`, `got`, `node-fetch`, `superagent`, `needle`, `phin`, `request`) and makes no endpoint; `cg coverage` lists it and `cg api-calls` / `cg external` end with a `coverage note:` (#188).
- Mail and SMS APIs as `external:saas:<provider>` systems (#42 part 3a): SendGrid, Mailgun, Postmark, Resend, Twilio and Vonage from PHP (`sendgrid/sendgrid`, `mailgun/mailgun-php`, `wildbit/postmark-php`, `resend/resend-php`, `twilio/sdk`, `vonage/client`), TypeScript (`@sendgrid/mail`, `mailgun.js`, `postmark`, `resend`, `twilio`, `@vonage/server-sdk`) and Python (`sendgrid`, `twilio.rest`, `postmarker`, `resend`, `vonage`); Laravel `config/mail.php` mailers with `config/services.php` keys used by `Mail::` callers and notification `via()` channels (`mail`, `vonage`, `twilio`); Django `EMAIL_BACKEND` / `ANYMAIL` (django-anymail). A key in an env var, `config()` or `settings` is `CREDENTIAL_FROM`; a key in the code is `credential_source` `literal` (`credential_literal`); no key found is `auth` `unknown`. SES stays `external:aws:ses`.

### Changed

- Redaction markers are now `redacted:hmac:<8 hex>`, an HMAC-SHA-256 keyed by a per-graph salt stored in `meta.redact_salt` (`secrets.token_hex(16)`); the salt is created with the database and kept on re-index and `cg refresh`. A common password no longer gives a known marker. Markers compare inside one graph only; `cg link` combined graphs keep the markers of their sources (#47 part 2d). Old `redacted:sha256:` values still count as redacted.
- Express `session()`, `express-session` and `cookie-session` are no longer read as an auth guard (preset key `auth.session_only`); `cg routes` and `cg surface` show routes that only have a session middleware as unguarded.
- Attack-surface validation text now gives neutral counts and the pattern class, not file paths or data names, for third-party corpora (#47 part 2d).
- `cg surface` precision pass from validation on public apps (#47 part 2c): Python `import` lines, docstrings and triple-quoted strings no longer match `tls-off`; a URL kept in a variable keeps its part (`path` / `query`) and a template that begins with the input is a whole URL; `realpath` / `basename` / numeric casts end `ssrf` taint; a `startsWith` / `startswith` / `str_starts_with` check against a literal `http(s)://` prefix counts as an allow-list; the redaction sweep covers node `doc` text and leaves `reexports` names alone. Numbers per corpus are in [docs/validation-log.md](docs/validation-log.md#attack-surface-47).
- Secret values are no longer stored in the graph. Credential-looking keys and attrs (Laravel config `value` and `env_default`, and a last pass over node and edge attrs) hold `redacted:sha256:<8 hex>`, a short non-reversible fingerprint; non-secret values are unchanged. Re-index to drop old values ([docs/surface.md](docs/surface.md#no-secret-values-in-the-index)).
- An `external:https:<host>` node and its `CONNECTS_TO` edges carry the weakest label of the client calls behind them (a const-map host is `heuristic`, not `exact`).
- `cg coverage` counts `endpoint` blind spots separately from handler registrations.
- `request_unknown_field` for a query key is `low` (was `medium`); an unknown body key stays `medium` (#195).

### Fixed

- Index time of `cg index` on TypeScript-heavy projects: the SSRF and insecure-transport passes skip files and functions that cannot contain a hit, and the SDK prefilter lowercases once. On two large TypeScript web apps the mean of three alternating runs is within 2% of the previous release's index time (it was 26% to 31% slower); the findings and the graph are identical (#47 part 2d).
- `cg index` no longer stops with `ValueError` in the SSRF pass on a helper that destructures a parameter (`const { url } = opts`) or aliases one in a container (#47 part 2c).
- axios `delete` / `get` / `head` / `options` `{ data }` and `request({ method, url, data, params })` (module and instance) record `data` as the body and `params` as the query, so a DELETE body no longer gives a false `request_body_missing` (#194).
- Laravel handler reads (`query` / `input` / `get` / `boolean` / `integer` / `float` / `string` / `date` / `enum` / `has` / `filled` / `only` / `except`, `request('x')`, `$request->prop`, one level into a private method) and `paginate()` (`page`, `cursor`, `per_page`) count as known request keys. An unknown query key is reported only when the route has explicit validation (#195).
- Elysia `.model()` map values that are identifiers resolve to their `const` `t.Object`, in the same module or through one import or re-export, for `body`, `query`, `params` and `t.Ref` (#196).
- A verifying webhook middleware (dotted, dashed or underscored alias, a resolved class, or a body with a known check such as Twilio `RequestValidator::validate`) marks the route verified, so `SECRET-CHECKED` and `WEBHOOK UNVERIFIED` no longer appear on the same route (#197).
- The coverage header and `coverage note:` on a combined graph name the repo of each "files not indexed" / "heuristic only" fragment (#198).

## [0.20.0] - 2026-10-07

### Added

- Laravel inline guards on `cg routes`: `authorize`, `Gate`, permission checks, a FormRequest `authorize()`, controller middleware, and shared-secret compares are listed as `inline:` and count for `--unguarded`. `--unguarded --strict` keeps route-level guards only. See [docs/php.md](docs/php.md#inline-guards).
- Webhook receivers (#152 part A): Laravel Cashier `handle<Event>` methods and spatie/laravel-webhook-client profiles / `ProcessWebhookJob` classes; Kotlin `when` and Rust `match` event dispatch; a signature header named by a class or module constant; spatie/laravel-route-attributes `#[Get]` / `#[Post]` (with prefix and middleware) and plugin `router.post("github.webhooks")` registrations. See [docs/protocols.md](docs/protocols.md#webhook-verification).
- Laravel routes carry `attrs.request.keys` from FormRequest `rules()`, inline `$request->validate` / `Validator::make`, and `$request->validated()` / `$request->input()` reads (reads are not required). `cg link` compares them with TypeScript, Dart, Kotlin and Swift body and query keys (`request_missing_required`, `request_unknown_field`, `request_case_mismatch`). Opaque bodies, conditional rules, and route parameters are not reported. `cg api-calls` prints `body keys:` and `query keys:` under each call site.
- PHP outbound HTTP follows `json_encode` when the encoded string is stored in a variable before `withBody` or a Guzzle `'body'` option, including through a helper parameter.
- Elysia named models: `{ body: 'name' }` and `t.Ref('name')` resolve `.model({...})` on the same instance or a plugin it `.use()`s, including an imported const map.

### Fixed

- A Laravel Echo or pusher-js client held in a Vue `ref()` / `shallowRef()`, or on a Pinia store or composable field, is a channel subscription. `echo.value.private(...).listen(...)` records the channel and the event. `.leave()` and `.disconnect()` do not. `cg coverage --details` lists `.private(...)` calls with a channel literal on a receiver that stays unknown (`realtime_subscriptions_unresolved_receiver`). See [docs/channels-and-tests.md](docs/channels-and-tests.md).

## [0.19.1] - 2026-10-07

### Fixed

- TypeScript and JavaScript indexing failed on pip installs in 0.19.0 because the extractor cache missed a module; a broken cache is rebuilt.

## [0.19.0] - 2026-10-07

### Removed

- `CODEGRAPH_*` environment names no longer affect settings. Rename `CODEGRAPH_<NAME>` to `CG_<NAME>`. `CODEGRAPH_CACHE` and `CODEGRAPH_CACHE_DIR` become `CG_CACHE`. One stderr notice per run lists the names that are set. A git hook block that still checks `CODEGRAPH_NO_HOOKS` is outdated; `cg hooks status` and `cg doctor` say so, and `cg hooks install` rewrites it to `CG_NO_HOOKS`.

### Fixed

- PHP outbound HTTP also follows a base URL stored in a config array (`$cfg['base_url']`, `config('services.payments')['base_url']`, `config()->get`, `$app->make('config')->get`, `Config::get`). `rawurlencode` / `urlencode` / `trim` / `strval` / `(string)` / `Str::of` path segments keep their variable name so `cg link` matches them. An empty `.env.example` value shows the env name only, and a relative `Http::get` path does not pick up the app URL unless `baseUrl()` was set.

### Added

- React Router v6 / v7 and Remix v2: code routers (`createBrowserRouter`, `createHashRouter`, `createMemoryRouter`, `useRoutes`, `<Routes>`) and framework mode (`app/routes.ts`, `flatRoutes()` file conventions) become pages and layouts. A framework `loader` / `action` is `route:GET` / `route:POST`; a form or fetcher that uses PUT, PATCH or DELETE adds that method on the same action. `clientLoader` / `clientAction` stay client calls. `<Link>`, `<NavLink>`, `<Navigate>`, `navigate()` and `redirect()` are NAVIGATES_TO. `<Form>`, `useFetcher` and `useSubmit` are HTTP_CALLS, matched in-repo in framework mode. Next.js `<Link href>` is NAVIGATES_TO through the same JSX handling. A Next.js app that only lists `react-router` and has no routes is not detected as React Router. See [docs/ts-frameworks.md](docs/ts-frameworks.md#react-router-and-remix). Sample: `examples/bookstore-react-router`.
- PHP outbound HTTP: Laravel `Http` / `Factory` / `PendingRequest` and Guzzle `Client` calls are `http:` client endpoints (`HTTP_CALLS`). A base URL from a container binding is followed through `config()` to `env()` and `.env.example` (`origin_kind` `env`, `attrs.base`; `.env` is not read), and `cg link` matches those calls to another backend. `Http::fake()` links a test to the client method and is not an application call. See [docs/php.md](docs/php.md#outbound-http).
- Elysia (Bun) routes on the Express layer: `new Elysia({ prefix, name })`, nested prefixes, `.use()` of a prefixed sub-app (including across files, a factory prefix argument, and the same sub-app mounted twice), chain methods (`.model`, `.decorate`, `.state`, `.derive`, and the rest), `.group()`, and `onRequest` / `onBeforeHandle` / `guard` / route `beforeHandle` as guards. Scope follows Elysia (`local`, `scoped`, `global`); `onRequest` guards every route in the mounted app. A hook that rejects with 401 or 403 counts as auth with that status, whatever its name. `t.Object` body, query and params keys are request keys. `cg coverage` reports `frameworks: elysia`. See [docs/ts-frameworks.md](docs/ts-frameworks.md#elysia).

## [0.18.0] - 2026-10-07

### Fixed

- Android bridge receivers in `.java` files are scanned again after the Java plugin indexes those files. Capacitor `@CapacitorPlugin` and React Native `@ReactMethod` handlers link to the Java method node.

### Added

- Java exact mode: one opt-in scip-java run per project root (`CG_JAVA_SCIP=1` or `CG_KOTLIN_SCIP=1`, or `CG_JAVA_SCIP_FILE` / `CG_KOTLIN_SCIP_FILE`; the Java file name wins when both are set) cached with the runner cache and read by both JVM plugins. Symbols map onto the Java plugin's ids (packages, nested classes, `constructor:…. <init>`, fields, overloads collapsed onto the shared method id). Exact `CALLS` and field `REFERENCES` replace heuristic edges in files the index covers; a file it misses stays heuristic. A `--scip` file with Java documents is imported by the Java plugin. `cg doctor` tells you to run `install.sh --with java`, then `CG_JAVA_SCIP=1`. See [docs/java.md](docs/java.md#exact-mode).
- Kotlin ↔ Java calls in heuristic mode: Kotlin → Java through imports and the same package; Java → Kotlin `FooKt.bar()` (including `@file:JvmName`), `Foo.Companion.x()`, `@JvmStatic` as `Foo.x()`, and `getX` / `setX` / `isX` on Kotlin properties. Exact mode maps the Kotlin layer's Java documents onto those same ids, so one Java symbol is one node. `examples/bookstore-spring` `OrderEvents.onPlaced` calls Java `OrderService` and shows up on `cg impact table:store_books`.
- Spring facts for Java and Kotlin from one JVM module (`cg_code_graph/plugins/jvm/spring.py`): routes (including `{id:\d+}` and `server.servlet.context-path`), method-security and `SecurityFilterChain` guards (a Java `@Bean` returning `SecurityFilterChain` guards Kotlin controllers and the other way round), `@Service` / `@Component` / `@Repository` / `@Bean` injection (`BOUND_TO` the single implementing bean, or `@Primary` / `@Qualifier`), JPA tables, Spring Data calls, and `@Query`, entry points (`@Scheduled`, listeners, `CommandLineRunner`), HTTP clients (`RestTemplate`, `RestClient`, `WebClient`, `@FeignClient`, `@HttpExchange`), and JUnit 4 / 5 / TestNG plus `MockMvc` / `WebTestClient` / `TestRestTemplate` `TEST_HTTP` edges. `spring` is detected from the Spring Boot plugin or `spring-boot-starter-*` and applies `presets/spring.yaml`. See [docs/java.md](docs/java.md#spring).
- Java heuristic plugin (`tree-sitter-java`): packages, classes, interfaces, enums, records, methods, constructors, and fields. Calls resolve by receiver type (including `this.field.method()`, call chains with a known return type, and `new Foo().bar()`), imports, the same package, then a unique name. An interface-typed receiver edges the interface method. Method references (`Foo::bar`, `this::bar`, `expr::bar`, `Foo::new`) are `REFERENCES_FN`. `cg coverage` counts `.java` as heuristic until exact mode is opted in. `cg doctor` has a java row. `cg setup java` and `install.sh --with java` install scip-java (the Kotlin path) and print the JDK 17+ hint. See [docs/java.md](docs/java.md).

### Changed

- `CODEGRAPH_*` environment names are removed in 0.19.0. The 0.17.0 note said 0.18.0; that removal moved out by one minor release.
- A Java project no longer runs `scip-java index` just because `scip-java` is on PATH. The old stub did that with no opt-in and wrote `index.scip` into the project. Heuristic indexing is the default; exact mode stays opt-in (`CG_JAVA_SCIP=1`).

## [0.17.0] - 2026-10-06

### Changed

- The import package is `cg_code_graph`. `python -m cg_code_graph` and `python -m cg_code_graph.cli` replace `python -m codegraph`. The `cg` and `cg-mcp` commands are unchanged.
- Environment variables use the `CG_*` prefix (`CG_JOBS`, `CG_CACHE`, and the rest of the former `CODEGRAPH_*` settings).
- The cache root is `~/.cache/cg` (`%LOCALAPPDATA%\cg` on Windows). An existing `codegraph` cache directory is moved automatically on first use; its `swift-build/` directory is dropped.
- Git hooks that still run `python -m codegraph.cli` are reported as outdated (`cg hooks status`, `cg doctor`). `cg hooks install` rewrites them.
- Cache stamps and temporary directories are named `cg-stamp.json` and `cg-nuxt-`.
- `cg agents --mcp` edits the `cg` entry in place instead of rewriting the file. The MCP server's `--help` says `cg-mcp`.

### Deprecated

- `CODEGRAPH_*` environment variables still work in 0.17.x, with one warning per name. They are removed in 0.18.0. `CODEGRAPH_CACHE_DIR` is read as `CG_CACHE`.

### Added

- `cg install` / `cg uninstall` register the cg MCP server (key `cg`) in Cursor, Claude Code,
  Claude Desktop, VS Code, Windsurf, Codex, Gemini CLI and Zed, project or global, with the
  absolute `cg-mcp` path. Edits affect only the `cg` entry, and install then uninstall leaves
  the file byte-identical. `--dry-run`, and `cg doctor` lists where cg is registered (#122).
- `CG_MCP_TOOLS` / `cg-mcp --tools` choose which MCP tools are listed (`core`, names, globs,
  `-name`) (#122).

## [0.16.0] - 2026-10-06

### Added

- Astro (#162): template `{…}` expressions, attribute values and `define:vars` are code at their real
  lines; islands are RENDERS with `attrs.client`; `<a href>` is navigation; functions in `.astro`
  files are nodes; file nodes carry `attrs.props` / `attrs.params`. Literal `srcDir`, `base`,
  `trailingSlash`, `redirects` and `i18n` from `astro.config.*` affect page and route names;
  middleware is USES_MIDDLEWARE from every page and route; actions are `POST /_actions/<name>`
  routes called from scripts and forms; `Astro.redirect`, `rewrite` and `context.redirect` are
  navigation. `.md` / `.mdx` / `.html` files under `pages/` are pages, with YAML or TOML
  frontmatter layouts, Markdown links and MDX imports; content collections from
  `content.config.ts` (or the legacy `content/config.ts`) are `table` nodes read through
  `getCollection` / `getEntry` / `getEntries` / `render`, with `reference()` relations.

### Fixed

- Vue: a `.vue` file with no import or export (template only, or a bare `<script setup>`) now
  resolves when imported, so the import is an IMPORTS edge.

## [0.15.0] - 2026-10-06

### Added

- Astro (#162, part 1): `.astro` frontmatter and `<script>` blocks are indexed as TypeScript
  at their real lines. Imports between `.astro` and `.ts` files resolve, and `<Card />` is a
  RENDERS edge. Files under `src/pages/` become pages (`/`, `/books/{slug}`, `/docs/{rest*}`),
  and endpoints exporting `GET` / `POST` / … become routes. Coverage counts `.astro` under
  typescript instead of unsupported.

### Fixed

- TypeScript without Node.js (#161): when `node` is not on PATH the extractor runs under `bun`, and
  `CODEGRAPH_NODE=/path/to/runtime` overrides both. `cg setup typescript` falls back to `bun install`
  when npm is missing, and `cg doctor` names the runtime it found.

## [0.14.0] - 2026-10-06

### Added

- `explore` (#122, part 1): a question or a spec resolves to a few symbols, then one answer
  returns their source, entry points, call paths and blast radius within a token budget.
  MCP tool `explore` and `cg explore`.
- Index refresh git hooks (#145, part 1): `cg hooks install`, `uninstall` and `status` add an
  opt-in block to `post-commit`, `post-checkout` and `post-merge` (nothing is installed by
  default). `cg refresh` re-indexes in the background, skips an unchanged checkout, refuses a
  0-node result, and coalesces overlapping runs with a pending flag.
- Index freshness (#145, part 2): `cg watch` re-indexes on save (debounced; `watchfiles` when
  installed, otherwise git polling) and stops on Ctrl-C. MCP tool replies add one `index note:`
  line and `stale: true` when the tree changed since the graph was built (cached for 5s).
  A database that lives inside the checkout, and its refresh sidecars, no longer keep
  `cg refresh` from reporting `up to date`.
- `cg affected` (#121, part 1): changed files, or only the touched lines (`--base`), map to the
  innermost symbol and then to the tests and entry points that reach it. `--quiet` prints test
  files for a runner. MCP tool `affected`. A file or module spec in `cg tests` covers every
  symbol defined in that file.

### Changed

- `cg agents install` (#155): the block pins the published package at the installed major.minor
  (`pip install 'cg-code-graph>=0.14'`) instead of `pip install -e .`, is much shorter (at most
  1,000 characters), and only the first selected file gets it; the others get a one-line pointer
  (`@AGENTS.md` in `CLAUDE.md`). Re-running turns an old full copy into a pointer; a re-run with
  nothing to change writes nothing.

### Fixed

- TypeScript: a `src/` (or `app/`, `lib/`, `web/`) `tsconfig.json` without its own `package.json`
  is indexed when the root has a `package.json` but no `tsconfig.json` / `jsconfig.json`; per-package
  configs one or two levels down are still taken (#153).

## [0.13.0] - 2026-10-05

### Added

- Workspace linking (#160): `cg link --repo NAME=DB[:role]` merges any number of graphs into one
  database (`role` is `backend`, `frontend` or `both`). `apps:` in `.cg.yaml` writes that one
  combined `--db` (per-app databases stay; per-pair databases do not). Every repo's HTTP calls
  match routes on every other server, so a backend can call another backend; a frontend `links:`
  list limits its targets. An id shared by two repos is stored as `repo:` plus the original id
  and its edges are rewritten (`external:` and `endpoint:` ids stay one node);
  a two-repo link with no shared ids keeps the same ids.
  `repo:Class.method` selects one repo. An app `root` may be absolute or `../other-repo`.
- Docs site (`docs-site/`): Nuxt 4, Nuxt UI and Nuxt Content read the existing `docs/` markdown
  (lime / violet / zinc, light and dark). Build with `pnpm install && pnpm run build` in
  `docs-site/`; Cloudflare Workers deploy steps are in `docs-site/README.md`.
- Cloud and SaaS SDKs (#42, part 2): `boto3`, `@aws-sdk/client-*`, aws-sdk-php, GCS, Azure Blob,
  Stripe, and OpenAI / Anthropic clients become `external:s3:<bucket-or-env>`,
  `external:gcs:…`, `external:azure-blob:…`, `external:aws:<service>[:resource]`,
  `external:saas:stripe` and `external:llm:<provider>`. Laravel `filesystems.php` disks and
  django-storages backends use the same storage ids for every `Storage::disk` / `default_storage`
  call. Explicit keys are CREDENTIAL_FROM; the default credential chain is `auth=ambient`.
  SDK endpoint URLs are not a second `external:http(s)` node. Test callers are left out.
- Third-party HTTP hosts (#42, part 1): `http` nodes with `origin_kind` other become
  `external:http:<host>:80` / `external:https:<host>:443` graph nodes (or the explicit port) with
  CONNECTS_TO from the calling function (`via` http, `count` when several call sites). Loopback and
  template hosts stay unattached. `cg external` reads those nodes; the query-time adapter is gone.
  `cg link` still ignores other-origin URLs.
- Python Kafka clients and compose-only brokers (#158): `aiokafka` / `kafka` (kafka-python) /
  `confluent_kafka` constructors with `bootstrap_servers` or `bootstrap.servers` become `external:kafka:`
  (literal `host:port`, env reads, or `settings.<field>` class defaults). Compose images `apache/kafka`,
  `bitnami/kafka`, `confluentinc/cp-kafka`, `confluentinc/cp-server`, `redpandadata/redpanda`,
  `vectorized/redpanda`, `wurstmeister/kafka` (and service-name tokens that match only those broker
  images — not kafka-ui / kafdrop / kafka-exporter / schema-registry). A compose broker (kafka, rabbitmq,
  nats, redis, mqtt) with no matching client is listed with `source=compose` and no CONNECTS_TO.

### Changed

- Docs rewritten for scanning: shorter pages (CLI reference 1124 to 177 lines, protocols hub 756 to 183),
  Kotlin as the language-page template for Swift and Native, install paths as tabs, page-titled link text,
  and a short "How we validate" page with the full corpus record moved to `docs/validation-log.md`.
  `tests/test_docs_links.py` fails on file-name link text and dead anchors.

## [0.12.0] - 2026-10-05

### Added

- Broker helper-parameter names and Kafka consumer constructor topics (#137): `routing_key=queue` inside a
  helper resolves through call-site arguments (module constants); `AIOKafkaConsumer(topic, ...)` /
  `KafkaConsumer(topic, ...)` become receives.
- Broker topic / queue names from pydantic-settings and class field defaults (#157): `settings.events_topic`
  / `config.jobs_queue` (and `self.settings.*`) resolve through annotated class field defaults and
  `Field(default=...)`, so producers and consumers share `endpoint:kafka:<topic>` / `endpoint:amqp:queue:<name>`.
- Redis key prefixes and Elasticsearch index names (#41): literal / f-string / template prefixes
  (`cache:user:{id}`) and Django `KEY_PREFIX` become `attrs.key_prefixes` on redis externals; ES `index=`
  literals and index-prefix env defaults become `attrs.indices` (shown by `cg external`).
- Laravel Eloquent / migration tables, PHP PDO / Doctrine and Spring datasources (#41): tables attach to the
  connection's external (`$connection` or default); `new PDO` / `DriverManager::getConnection` and
  `spring.datasource.url` (skipping embedded H2) become external systems with credential locations.
- TypeORM `DataSource`, Drizzle config and Kysely tables as external systems (#41): `new DataSource({type,url})`
  and `drizzle.config.ts` (`dialect` + `dbCredentials.url`) name the system; `@Entity` / `pgTable` / Kysely
  `selectFrom` tables get `attrs.system` and CONNECTS_TO it. When a project has a single SQL external (Immich
  `DB_URL`), remaining ORM tables attach with `via: sole <protocol> system`.
- Prisma `datasource` blocks as external systems (#41): the provider and `url` (env key or DSN) give
  `external:<protocol>:<target>`, the schema's tables get `attrs.system` and CONNECTS_TO it, so `impact` on a
  database reaches the code using its tables; `cg external` lists a system's tables.
- XPC and Darwin notifications (#38, part 3) in Swift: `NSXPCConnection(machServiceName:)` to the
  `NSXPCListener` delegate (`xpc:<service>`), proxy calls of an in-repo `@objc` XPC protocol to the exported
  object's methods (`xpc:<Protocol>.<method>`), and `CFNotificationCenterPostNotification` to
  `CFNotificationCenterAddObserver` (`darwin-notification:<name>`).
- Dart isolates (#38, part 3) as `isolate:<file>#<entry>` endpoints: `Isolate.spawn` / `run` / `spawnUri` and
  Flutter `compute` to the entry function, and the entry's `SendPort.send` / `Isolate.exit` back to the spawner's
  `ReceivePort` listener (`<entry>:out`).
- Child processes (#38, part 3) as `process:<program>` endpoints: application code that starts an in-repo
  program (Python `subprocess`, Node `spawn` / `fork`, Rust cargo bins, artisan, Dart, Electron `utilityProcess`)
  sends to the program's entry, and Node `fork` / `utilityProcess` messages are linked both ways
  (`child.send` -> `process.on('message')`, `process.send` -> `child.on('message')`). Node `worker_threads`
  `parentPort` messaging joins the `worker` protocol.
- Android components exported without a permission are flagged `unguarded` in `cg protocols`.
- Android intents and AIDL (#38, part 3) as `intent:<component>`, `intent-action:<action>` and
  `aidl:<package.IFace>.<method>` endpoints in `cg protocols`: explicit intents (`Intent(ctx, X::class.java)`,
  `ComponentName`) to the component's entry method with the consuming call as `via`, custom actions to manifest
  intent filters and `IntentFilter` receivers, and AIDL interface methods from their callers to the `Stub`
  implementation. Manifest components record `exported` and the guarding `permission`.
- Unix domain sockets, named pipes / FIFOs and D-Bus (#38, part 2) as `unix:<path>`, `pipe:<name>` and
  `dbus:<interface>.<Member>` endpoints in `cg protocols`: Python socket / asyncio / socketserver /
  multiprocessing / uvicorn / aiohttp / httpx, Node `net` / `http` `socketPath`, Rust std / tokio (also Windows
  named pipes), C `sun_path` + `bind` / `connect` and libuv, PHP `unix://` streams, gRPC `unix:` targets; FIFOs from mkfifo to their
  writers; zbus, dbus-next / dasbus, dbus-python, GDBus and sd-bus services, proxies and signals.
- Local IPC in JS / TS (#38, part 1): Web Workers and SharedWorkers (both directions, comlink), service workers,
  `BroadcastChannel`, `window.postMessage` between windows / iframes (by message type, with the listener's origin
  check as a guard and `target_origin: "*"` on senders), browser-extension runtime / tabs messaging and ports,
  and native messaging hosts, as `worker`, `broadcastchannel`, `postmessage`, `extension` and `native-messaging`
  endpoints in `cg protocols`.
- `ws` `noServer` upgrade handlers also take a path from `case '/x':` in a `switch` on the pathname (a variable
  from `new URL(..).pathname` / `url.parse(..).pathname`), and from a same-file object or `Map` of path keys indexed
  by that pathname before `handleUpgrade` (#147).
- Nest `@WebSocketGateway` on `@nestjs/platform-ws` (or `useWebSocketAdapter(new WsAdapter(..))`) is a `route:WS`
  (`path`, literal `ports`, `any_path` when there is no path, `handleConnection` or `handler_unresolved`), so a
  browser WebSocket client can match it. `@SubscribeMessage` nodes stay, and Socket.IO gateways get no `route:WS`; a
  project that calls `WsAdapter` gets no Socket.IO twins either (#146).
- Django model view registries become routes (#124). A `@register_model_view(Model, name, path=..., detail=...)`
  decoration and `include(get_model_urls(app_label, model_name))` expand into the same class-based routes as a
  handwritten `path()`; the call form `register_model_view(Model, 'trace')(View)` (or a dotted-path view) registers
  too, and a (verb, path) that a handwritten `path()` already routes keeps that view. The decorator and expander
  names come from the Django preset (`view_registry`), and a call whose model, view, path or app/model arguments
  cannot be evaluated (e.g. one registration per model inside a loop) is listed with the other unresolved includes
  (`cg coverage`).
- `cg agents install|update|remove|show` (#144) opts a project in to cg's reading-rules guidance: it writes a
  single marked block into `AGENTS.md`, `CLAUDE.md` or `.cursor/rules/cg.mdc` (and, with `--mcp`, a `cg` entry
  in an MCP config), previewing the exact diff and asking before writing (`--dry-run` / `show` only preview,
  `--yes` skips the prompt). Content outside the block is preserved byte-for-byte, re-runs replace the block in
  place, and `remove` restores the original. The block text is the same as `AGENTS.md`, kept in
  `codegraph/agent_rules.py` so both stay in sync.
- `cg snippet <symbol>` (CLI and the `snippet` MCP tool) prints one symbol's source from the index's line
  range: a `path:start-end` header then the body with line numbers. `--context N` adds surrounding lines,
  `--max-lines N` (default 200) caps the body with a truncation note, and an ambiguous name lists the
  candidates and exits nonzero. Added `AGENTS.md` describing how to read this codebase with cg (single
  source in `codegraph/agent_rules.py`).
- Nuxt and Vue navigation edges (#117): `<NuxtLink>` / `<RouterLink>` `to`, `router.push` / `replace`,
  `navigateTo` and an internal `<a href>` become `NAVIGATES_TO` from the enclosing component, page or function
  to the page (`attrs.via` is `link`, `push`, `replace`, `navigateTo`, `href` or `helper`). Literal paths and
  `{ name }` match the Nuxt page table (dynamic and optional segments) and `definePageMeta({ name })`. A helper
  that returns a path, a route object or `useRouter().resolve(...)` is followed one call. A plain Vue 3 app's
  `createRouter({ routes })` table (nested `children`, `() => import()` views, `path` constants, a literal
  `redirect` followed one hop) becomes `page` nodes. Only absolute paths count: a computed segment prefers a
  `[param]` page over a literal one, and a static `to` on another component (a UI-kit button) is a link while
  `<Teleport to>`, relative paths and static files (`/favicon.ico`) are not. A target that matches nothing or more
  than one page stays unresolved and is counted by `cg coverage` (`vue_unresolved_navigation`).
- Kotlin callable references (`recv::fn`, `::fn`, `Type::fn`, `::Foo`) are `REFERENCES_FN` edges (`how: callback`) (#125), so `impact` lists Compose callbacks and ViewModel wiring. The receiver type comes from a parameter, property, constructor, local, `hiltViewModel<T>()` or a `viewModel()` / `viewModels()` delegate; extensions on that type count. Overloads use the arity of a function-typed parameter when the reference is passed as an argument. scip-java maps the same occurrences when an index is present.
- Nuxt auto-imports from `imports.dirs` / `imports.imports` without a `.nuxt/` directory (#116): on a clean
  checkout the stand-in reads `nuxt.config` (and each layer's) and scans the configured directories the way
  unimport does — a path with an extension is one file, `dir` becomes `dir/*.{ts,js,…}`, a trailing slash or
  `**` the whole tree, with brace expansion — following barrel re-exports and `export default` naming. Named
  `imports.imports` entries bind under their `as` alias from the given module. `scan: false` keeps only the
  named imports, `.nuxt/` (when present) still wins, and a directory that cannot be evaluated statically is
  recorded as a `nuxt_unevaluable_import_dirs` blind spot rather than dropped silently.
- Laravel resource routes follow `ResourceRegistrar` (#118): `Route::resource` / `apiResource` and the plural
  `resources` / `apiResources` expand dotted names (`playlists.songs` → `/playlists/{playlist}/songs` and
  `.../songs/{song}`), use the singular resource parameter (`Str::singular`, then `-` → `_`, so `playlist-folders`
  → `{playlist_folder}`), and honour `parameters` / `parameter`, `shallow`, `only` / `except`, `names` / `name`
  and `scoped` (binding fields stored on the route). A slash in the name is a URI prefix; the route count and
  handler lookup are unchanged.
- Webhook senders (#37, part 2): svix `message.create`, spatie/laravel-webhook-server `WebhookCall::create()` and
  functions that POST with a signature header they compute send `endpoint:webhook:<project>:<event>` (event from the
  payload, or from the callers' literal argument when the event is a parameter); `cg link` pairs them with receivers
  of the same event (heuristic when the receiver only knows a generic HMAC / standard-webhooks signature).
- Webhook receivers (#37, part 1): routes whose handler (or a function it calls, or its middleware) verifies a
  provider signature (Stripe `constructEvent`, svix / standardwebhooks `verify`, @octokit/webhooks, Twilio, Shopify,
  HMAC with a constant-time comparison, GitLab tokens) get `attrs.webhook` with the provider and the check location;
  routes that read provider headers without a check are `verified: false` and flagged `WEBHOOK UNVERIFIED` by `cg
  routes` (verified ones count as SECRET-CHECKED). Event types compared in the receiver (`switch (event.type)`,
  `X-GitHub-Event`, PHP `match`) become `endpoint:webhook:<provider>:<event>`, received by the dispatching function
  and by the handlers of thin branches; new protocol `webhook`.
- Socket.IO and WebSocket in Dart / Kotlin / Swift / Rust (#32, part 3): `endpoint:socketio:` receivers and sends
  from socketioxide servers (`io.ns` namespaces, rooms) and rust_socketio, Dart socket_io_client,
  socket.io-client-java and socket.io-client-swift clients (string templates and constants as event names, acks as
  requests). Ktor `webSocket(path)`, Vapor `app.webSocket(path)` and axum routes whose handler takes
  `WebSocketUpgrade` are `route:WS` websocket entry points; Ktor `client.webSocket(url)`, OkHttp `newWebSocket` and
  `URLSession.webSocketTask` are `http:WS` clients.
- WebSocket connections and Server-Sent Events (#32, part 2): `ws` servers (`new WebSocketServer({ path, port })`
  with their `connection` handler), express-ws / Elysia `app.ws(path, h)`, @fastify/websocket `{ websocket: true }`,
  Hono `upgradeWebSocket` and Python `websockets.serve` are `route:WS` websocket entry points; browser `new
  WebSocket(url)` / `ReconnectingWebSocket` / `Sockette` are `http:WS` client endpoints and link to them like HTTP
  calls (`${proto}://${location.host}/x` reads as `{host}/x`). `new EventSource(url)` / `fetchEventSource` clients and
  routes answering `text/event-stream` (headers, `media_type=`, `EventSourceResponse`, Hono `streamSSE`, Nest `@Sse`)
  carry `stream: sse` and form the `sse` protocol of `cg protocols`.
- Socket.IO in JS / TS (#32, part 1): `endpoint:socketio:<namespace>#<event>` from socket.io servers (`new Server`,
  `io.of('/ns')`, connection callbacks, `X.use(mw)` guards), socket.io-client (`io(url)`, `Manager.socket`), rooms and
  broadcasts, `emitWithAck` / `timeout().emit` requests, chained listeners and emit wrappers resolved at their call
  sites, plus a Socket.IO endpoint for every Nest `@SubscribeMessage` handler on a socket.io gateway. A TS client now
  links with a Node, Nest or python-socketio server.
- Plain JavaScript projects without `tsconfig.json` / `jsconfig.json` are indexed (#136): JS module files outside
  tests, docs, examples, assets and build output make their top directories source dirs of a synthesized `allowJs`
  program (`plugins.typescript.program.synthesized`). A Python / PHP / Rust / Go root needs a `package.json`
  `main` / `bin` / `exports` entry, so JS tooling configs alone start no program.
- Message brokers, part 2 (#35): Kotlin (Spring `@KafkaListener` / `@RabbitListener` with queues and
  `QueueBinding`s, kafka-clients, `KafkaTemplate`, the RabbitMQ Java client, kourier, `RabbitTemplate`, Paho /
  HiveMQ, jnats, Jedis / Lettuce) and Rust (lapin, rdkafka, async-nats, rumqttc, redis-rs) producers and consumers.
  Names follow Kotlin string templates, `System.getenv("X") ?: "d"`, `Class.CONSTANT` of the declaring class, Rust
  `format!` and `env::var(..).unwrap_or(..)`.
- Message brokers and pub/sub as protocol endpoints (#35, part 1): `endpoint:kafka:<topic>`,
  `endpoint:amqp:<exchange>/<routing key>` and `endpoint:amqp:queue:<name>`, `endpoint:redis-pubsub:<channel>`, the
  new protocol `redis-stream`, `endpoint:mqtt:<topic>` and `endpoint:nats:<subject>`, from kafkajs / node-rdkafka /
  confluent-kafka / kafka-python / aiokafka / faust, amqplib / pika / aio-pika / php-amqplib, ioredis / node-redis /
  redis-py / Laravel `Redis::`, MQTT.js / paho-mqtt / aiomqtt / php-mqtt and nats.js / nats-py. AMQP consumers
  receive through their queue bindings (topic, direct and fanout exchanges, server-named queues), with the new
  `amqp` matcher (same exchange, topic-exchange key rules). Consumer groups and NATS queue groups are recorded as
  `group`. Calls on a repository's own wrapper class are skipped.
- Job queues as protocol endpoints (#36, part 1, Python): `endpoint:job:<celery|rq|dramatiq>:<name>`, RECEIVED_BY
  the task function and SENDS_TO from enqueue sites (Celery `.delay` / `.apply_async` / `send_task("name")`, RQ
  `enqueue(func | "dotted.path" | f-string)` and `@job`, Dramatiq `.send` / `.send_with_options` / `actor=`), plus
  `endpoint:queue:<framework>/<queue>` from `queue=`, `task_routes` / `CELERY_TASK_ROUTES` and `Queue("x")`. Worker
  processes come from Procfile, compose, systemd, supervisor and scripts (`celery worker -Q`, `rq worker a b`,
  `dramatiq mod -Q`). The new check `no_consumer` flags a queue that jobs are sent to and that no worker in the repo
  consumes. Celery outside Django is now covered. The Django plugin's `job` nodes keep their DISPATCHES and entries;
  their endpoint twins carry the task name for `cg link`, which also resolves RQ import paths to the worker repo's
  functions. `cg protocols --protocol job` lists the adapted job nodes too.
- Job queues, part 2 (#36): Bull / BullMQ outside Nest (`new Queue(name)` with enum names, queue factory
  functions, `add` / `process` / `new Worker`), endpoint twins for Nest Bull processors and Laravel jobs, Laravel
  queues (`$queue`, `->onQueue()`, `Bus::batch`) with Horizon supervisors and `queue:work --queue` workers, and
  Symfony Messenger (`#[AsMessageHandler]`, `$bus->dispatch(new X)`, `messenger.yaml` routing to transports,
  `messenger:consume` workers). A queue's link to the tasks routed to it is the new non-propagating edge kind
  `QUEUE_ROUTES`, so a send to a queue does not reach every job of that queue in `impact` / `reaches` or entry
  tagging.
- GraphQL root fields as protocol endpoints (#34, part 1): `endpoint:graphql:<Query|Mutation|Subscription>.<field>`
  from SDL files, gql templates and Python `gql("..")` strings (`extend type`, custom `schema { query: X }` roots).
  RECEIVED_BY comes from JS / TS resolver maps (spreads, references, `subscribe`), graphene root classes and their
  bases (`resolve_x`, `Mutation.Field()` -> `perform_mutation` / `mutate`), strawberry, ariadne and Nest
  `@Resolver`s (whose `route:GRAPHQL` stays the entry and is now listed under `graphql`, not `http`). SENDS_TO comes
  from Apollo / urql hooks, `client.query({query})`-style calls, graphql-request, codegen `use<Op>Query` hooks
  (attributed to their callers) and Python document constants, with `operation`, `operation_kind` and the requested
  `fields`. Declared fields count as served, so a requested field that no schema declares gets `no_receiver`.
  Plain Node GraphQL servers (apollo-server, @apollo/server, graphql-yoga, mercurius, ...) without a tsconfig are
  now indexed like the plain Node network programs of #39. On saleor 446 of the 448 schema root fields get a
  resolver; on saleor-dashboard 629 root-field requests come from the callers of 672 generated hooks.

### Fixed

- Route to tables (#120): a call on a typed receiver follows only the overrides in that
  receiver's hierarchy, so a route no longer picks up tables that only a sibling repository
  writes. Tables reached through an untyped override stay in the list, under `reached only
  through overrides`. `belongsToMany` `attach` / `detach` / `sync` / `syncWithoutDetaching` /
  `toggle` / `updateExistingPivot` write the pivot table (the explicit table argument, or
  Laravel's alphabetical singular join) and the pivot columns passed as attributes.
  `downstream` splits the tables into direct (route, handler, service), through auth / access
  checks (middleware, policy / guard / voter / authorizer classes, and check-style names such as
  `requireAccess`, `checkOwnerAccess`, `has_object_permission`, `canActivate`), and through events /
  listeners.
- JavaScript / TypeScript (#138): a variable that holds the result of a call taking a callback
  (`var server = http.createServer((req, res) => ..)`, `const schema = z.string().transform(fn)`,
  `const pieces = s.split(':').map(fn)`) is no longer a function node named after the variable, so its later uses
  are not recorded as calls of the callback. Wrappers still are (`debounce(fn)`, `useCallback(fn)`, `memo(fn)`,
  `styled('img')(fn)`, `vi.fn(fn)`, `Object.assign(Comp, {..})`, or any call whose result type has call
  signatures). Property reads and writes on a function (`Comp.displayName = ..`, `Foo.prototype.x = ..`,
  `server.url`), `return fn` and assignments to a function variable no longer count as calls of it. `fn.call` /
  `.apply` / `.bind`, a Vue `computed(..).value`, `<Menu.Item>` and expando method calls (`request.get(..)`) still do.
- python-socketio servers created under a module-level `if` / `try` (`if REDIS_URL: sio = AsyncServer(..)`) were
  not found (#32).

## [0.11.0] - 2026-10-04

Protocol links for RPC contracts and raw sockets: gRPC services from `.proto` files (#33), Thrift, tRPC router
trees and JSON-RPC 2.0 methods (#33), raw TCP / UDP sockets and mDNS / OSC / CoAP / SSDP (#39), each pairing servers
with clients across languages. Also TypeScript and low-level Python MCP servers (#102), more external-system clients
(#103), Rust macro-generated tests and subprocess-run scripts (#106), Kotlin navigation / Ktor / Spring Security gaps
(#99), and fixes for the C/C++ parse after file-level macros (#131), older rust-analyzer releases (#130) and
tree-sitter-swift 0.7.4 (pinned, #133).

### Added

- gRPC (#33): every `rpc` of a `service` in the project's `.proto` files becomes
  `endpoint:grpc:<package>.<Service>/<Method>` (request / response types, streaming kind, declaring file), RECEIVED_BY
  the implementing method and SENDS_TO from the calling function. Servers: Python servicers and
  `add_*Servicer_to_server`, grpc-js `addService` handler maps and Connect `router.service`, tonic trait impls,
  grpc-java / grpc-kotlin `ImplBase`, grpc++ `Service` classes (out-of-line definitions too), Dart `ServiceBase`,
  grpc-swift providers and PHP `*Stub` / `*Interface`. Clients: generated stubs and clients in the same languages,
  typed fields and parameters, and stubs handed to helpers. Generated code is skipped; services with the same short
  name in two packages are told apart by the qualifier. Plain Node programs using `@grpc/grpc-js` / Connect, up to
  three directories deep, are now indexed. grpc's, grpc-node's, tonic's, grpc-kotlin's, grpc-dart's, grpc-swift's and
  connect-es's examples and the OpenTelemetry demo pair clients with servers; 20 sampled edges correct.
- Thrift, tRPC and JSON-RPC (#33): `.thrift` services become `endpoint:thrift:<file>.<Service>/<method>` (inherited
  methods stay on the declaring service; `oneway`, `throws`), with Python `Processor(handler)` / `Iface`, Node
  `createServer` handler maps, C++ `SvcIf`, Rust `SyncHandler`, PHP and Dart servers and their generated clients.
  tRPC router trees (nested routers, imported mounts and procedure variables, `mergeRouters`) become
  `endpoint:trpc:<path>`, RECEIVED_BY the resolver and SENDS_TO from React Query hooks, vanilla client calls and
  server callers on a declared path; the TS extractor gives inline resolvers their own function node
  (`postRouter.create`). JSON-RPC 2.0 methods become `endpoint:jsonrpc:<method>`: jayson, `addMethod`, Python
  `@method`, jsonrpsee `#[rpc]` traits (namespaces) and `register_method` servers; `.request("x")`, jsonrpcclient and
  `{"jsonrpc": "2.0", "method": "x"}` payload clients. Top-level script code calling any RPC client is sent from the
  file's module node. Node files that mention `thrift` count as network code. The Thrift tutorial, create-t3-turbo,
  cal.com (174 procedures, 226 client calls), jayson and the jsonrpsee examples pair; 20 sampled edges correct.
- Raw TCP / UDP sockets (#39) as `endpoint:tcp:<port>` / `endpoint:udp:<port>`: listeners (RECEIVED_BY the handler or
  the listening function, with `bind_address`, `exposure` all / loopback / specific, multicast group and port env
  keys) and connects / sends (SENDS_TO) in Python, JS / TS, Rust, Kotlin, C (BSD sockets and libuv), Swift, Dart and
  PHP. Ports resolve from literals, format strings, constants, fields, parameter and CLI-option defaults and env
  reads (`env:PORT` endpoints are matched by key), and through wrapper call sites. `cg protocols --listeners` /
  `protocol_links(listeners=true)` list every listening socket. Plain Node programs using `net` / `dgram` / `tls`
  are now indexed. mini-redis, tokio's examples, statsd and libuv pair client and server; 20 sampled edges correct.
- UDP application protocols (#39): mDNS / DNS-SD service types (python-zeroconf, bonjour-service, Network.framework,
  NetService, NsdManager, JmDNS, bonsoir), OSC address patterns (python-osc, node-osc), CoAP resource paths (aiocoap,
  Californium, node-coap) and SSDP search targets (node-ssdp, ssdpy, async_upnp_client) as `endpoint:mdns|osc|coap|ssdp:
  <name>`. Calls inside comments and docstrings are skipped.
- TypeScript MCP servers (#102): `registerTool` / `tool`, `registerPrompt` / `prompt` and `registerResource` /
  `resource` (literal URIs and `ResourceTemplate`s) on an `@modelcontextprotocol/sdk` server become
  `endpoint:mcp_<kind>:<server>/<name>` RECEIVED_BY the handler; an inline handler gets its own function node, so its
  calls no longer land on the register helper. modelcontextprotocol/servers: 49 TypeScript tools, prompts and
  resources (none before), 20 sampled links correct.
- Low-level Python MCP servers (#102): branches on `Enum.X.value` (mcp-server-time) and single-tool servers that do
  not branch on the name (mcp-server-fetch, from the one `Tool(name=)` in `list_tools`). Every reference server's
  tools now have a handler: mcp-time 2 and mcp-fetch 1 (none before), all 3 correct.
- Node client constructors (#103) as external systems, like the Python ones: `pg`, `mysql2`, `ioredis` (also through a
  project subclass and its `super()`), `redis`, `nodemailer`, `mongoose`, `mongodb`, `amqplib`, `kafkajs`, `sequelize`,
  `knex`, `ldapjs`, `S3Client`, `ssh2` / `ssh2-sftp-client` / `basic-ftp`. TypeScript env reads through wrappers
  (`env.X` / `environment.X`) and through values parsed from `process.env` (zod `safeParse(process.env)`, Joi
  `validate(process.env)`). outline: Redis found (none before), 427 env reads through its `env` wrapper; immich
  server: `DB_*` / `REDIS_*` read through its zod env schema now connect to Postgres / Redis, with their passwords.
- Python clients built without an address and connected afterwards (#103): `c = paramiko.SSHClient();
  c.connect(hostname=..)`, `ftplib.FTP()` / `smtplib.SMTP()` then `.connect(host, port)`, also through `self.x` set in
  another method.
- Rust tests generated by project `macro_rules!` (#106): a macro whose rule expands to `#[test] fn $name` makes each
  invocation a test node, calling what the invocation's closure calls and what the macro body calls
  (`crate::util::setup(..)`). ripgrep: 705 more test cases (492 → 1197); `cg tests function:rg::main` finds 349
  integration tests (none before), 20 sampled new edges correct.
- Scripts outside every source dir that a test runs in a subprocess (#106): `spawnSync('node',
  [path.join(__dirname, '..', 'tools', 'gen.js')])`, `execSync('node scripts/seed.mjs')` or a name assigned the path
  make that script a TypeScript / JavaScript source file, so the test links to its module node instead of counting
  `script_without_node`. No change on commander.js, eslint, electron-fiddle, capacitor, mcp-servers or
  nestjs-boilerplate (none of their tests run such a script).
- Kotlin Compose Navigation through project wrappers (#99): `inline fun <reified T> NavGraphBuilder.composableWith..
  Transitions(..) { composable<T>(..) }` (and wrappers of those) make `composableWithPushTransitions<VaultRoute> { }`
  a typed page; `navigate(route = X, navOptions)` links to it. bitwarden-android: 10 → 111 Compose pages and 1 → 90
  navigations (plus 35 from tests).
- Kotlin Ktor client URLs built by project helpers (#99): a `HttpRequestBuilder` extension that sets
  `takeFrom(base)` / `encodedPath = path`, or a function returning `"$BASE/$path"`, called with a literal. KaMPKit:
  its one API call (`GET https://dog.ceo/api/breeds/list/all`) is found (none before).
- Spring Security with several `SecurityFilterChain` beans (#99): a route takes the rules of the first chain, by
  `@Order`, whose `securityMatcher(..)` matches it, instead of the rules of every chain.

### Changed

- Rust routes (axum, actix-web, rocket) carry `uri` and `method` attributes, with `:id` /
  `<id>` as `{id}` and `*rest` / `{*rest}` / `<rest..>` as `{rest*}`, so the HTTP matcher and `cg link` see them
  (#32). Before, a Rust route never matched a client.
- @fastify/websocket routes (`{ websocket: true }`) and Hono `upgradeWebSocket(..)` routes are `route:WS <path>`
  (entry kind `websocket`) instead of `route:GET <path>` (#32). Routes and calls with `stream: sse` move from the
  `http` protocol of `cg protocols` to `sse`.
- Kotlin typed Compose pages of nested destinations keep the outer class (#99): `page:kotlin:SettingsRoute.Standard`
  instead of one `page:kotlin:Standard` shared by every `*.Standard` route.
- Kotlin: a bare capitalised call matching only a nested class elsewhere (`AppResumeScreenData.SendScreen`) and a
  function of that name is the function call, not a constructor (#99). element-x-android: 128 composable calls are
  now CALLS instead of INSTANTIATES of an unrelated nested class.
- `cg coverage` for TypeScript / JavaScript counts files per file (#106): a `.ts` / `.js` file outside the source dirs,
  scripts and test trees the program reads is `unmapped` (not indexed) with a `.cg.yaml include` hint, instead of the
  whole language reading "exact". eslint: 1490 discovered, 780 indexed, 56 unmapped (`docs/src/`, `tools/`);
  commander.js 37 unmapped (`examples/`); elk 46 (`config/`, `docs/`). Declarations (`.d.ts`) stay excluded.
- `impact table:x` also follows READS_COLUMN / WRITES_COLUMN into code that touches only some of the table's columns,
  and `impact column:t.c` follows them too (it found no callers before) (#103). On a Laravel API with column
  edges, three busy tables go from 55 to 366, 20 to 301 and 21 to 137 callers. Every earlier caller is kept, and 20
  sampled new callers all touch a column of that table.

### Fixed

- Swift: `tree-sitter-swift` is pinned below 0.7.4. 0.7.4 came out on 2026-10-04 and parses two recovered shapes
  differently: `!Type.method(..)` call sites lose their binding, and members after an unknown attribute macro are
  not recovered into their type. A fresh install would have picked it up (#133).
- C/C++ heuristic parse (#131): a file-level macro statement such as `ABSL_FLAG(uint16_t, port, 50051, "..");` no
  longer swallows the class after it. Statements like this are blanked before parsing when the file has syntax
  errors, and the parse that loses fewer lines is kept. Clang thread-safety annotations (`ABSL_EXCLUSIVE_LOCKS_REQUIRED(mu_)`,
  `GUARDED_BY(mu_)`, `GTEST_LOCK_EXCLUDED_(..)`, `SCOPED_LOCKABLE`) are blanked too, so they no longer become a
  method `mu_` or a function `GTEST_LOCK_EXCLUDED_`. Classes and structs of separate programs (one `main()` per
  file) no longer form one variant group. A type or a unique-name member call no longer binds to a class that is
  defined only in another source file the caller does not include. On grpc's `examples/cpp`, the 17 lost gRPC
  servers are back (RECEIVED_BY 77 -> 94) and 382 USES_TYPE edges between the example programs are gone. On
  leveldb, 21 methods and 28 fields are recovered. On googletest, 57 `.str()` callers no longer bind to a test mock's
  `str`. libuv drops 702 USES_VALUE edges that mirrored `loop` globals between its `docs/code` programs.
- Sockets (#39): `asyncio.start_server(client_connected_cb=.., port=..)` with keyword arguments only no longer stops
  the index with an IndexError, and an unexpected source shape in one file is counted under `sockets.scan_errors`
  (with samples) instead of failing the scan.
- Rust exact mode: older rust-analyzer releases (1.83) give function and closure parameters global SCIP symbols
  (`put().(e)`). Such a symbol no longer becomes a synthetic function node, or a link to a function of the same name,
  so node ids no longer depend on the rust-analyzer version. With 1.83 on mini-redis, 12 spurious function nodes and
  52 spurious REFERENCES_FN edges from parameter uses are gone (20 sampled, all wrong before) (#130), and the node ids now
  match those from a current release. Current releases emit `local` symbols, so their graphs do not change.
- TypeScript `process.env.X = ...` no longer counts as reading `X` (#103).
- Kotlin exact mode: an explicit `get()` / `set(v)` accessor in a scip-java 0.13 index matches its property instead
  of counting as an unmatched declaration. The stats list up to 10 unmatched declarations
  (`scip_defs_unmatched_samples`) (#99).
- `publish.yml` skips files already on PyPI (`skip-existing`). Publishing a GitHub release for a version that a
  `workflow_dispatch` run had already uploaded failed with "400 File already exists" (v0.10.1); it now succeeds.

## [0.10.1] - 2026-10-04

First release on PyPI, as `cg-code-graph` (`pipx install cg-code-graph`, `uv tool install cg-code-graph`); the
commands stay `cg` and `cg-mcp`. Also: Swift generated code and deployment targets (#100), dispatch through object
literals, mixins, override specs and Kotlin locals / test doubles (#96), bridge event names from enums, helpers,
locals and computed properties (#95), Tauri plugin command names (#97), Nest `@OnEvent({ name })` (#101).
Cache version 3 (unchanged).

### Changed

- Nest `@OnEvent({ name: 'X', ... })` names its event (#101), including a project's own `SetMetadata`-based
  `@OnEvent` (immich). immich server: 86 listeners move from one `event:?` endpoint to 44 named events; all 35 events
  emitted through `EventRepository.emit` now have listeners (0 before). 20 sampled listener links correct.
- Tauri commands with the same name in several plugins (#97): each command takes the `generate_handler!`
  registration closest to its file instead of the first one seen. tauri examples: `get` (examples/state, invoked as
  `invoke('get')`) was `plugin:menu|get` and is now `get`; `popup` is `plugin:app-menu|popup` (was `plugin:menu|`),
  the sample plugin's `ping` is `plugin:sample|ping` (was an app command). 3 of 61 commands changed, all 3 correct.
- The Python package is now `cg-code-graph` (for PyPI; `codegraph` is taken there). The `cg` / `cg-mcp` commands
- Native event names from locals and computed properties (#95): `let event = self?.visibilityChanged` before
  `notifyListeners(event, ..)`, and `notifyListeners(event.listenerEvent, ..)` with a Swift computed
  `var listenerEvent: String { switch self { ... return "x" } }` (each returned literal). capacitor-plugins: 5 of
  6 unresolved notifyListeners calls now named (Browser `browserFinished` / `browserPageLoaded`, StatusBar
  `statusBarVisibilityChanged` / `statusBarOverlayChanged`).
- React Native native events through a Kotlin / Java helper (#95): `reactContext.emitDeviceEvent("evt", ..)` is a
  send, and a function that passes its own parameter on as the event name (`fun sendJSEvent(eventName: String, ..)`)
  makes each call of it (`RNUtilsModuleImpl.sendJSEvent(Events.SPLIT_VIEW_CHANGED.event, map)`, in any Kotlin / Java
  file) a send from the caller. mattermost-mobile: +3 Android senders (SplitViewChanged, DimensionsChanged,
  mmHardwareKeyboardEvent), all 3 correct in the source.
- Flutter channel calls with a dynamic name (#95): `channel.invokeMethod(method)` where `method` is not a
  string cg can evaluate, or a `MethodChannel(name)` / `EventChannel(name)` built from a parameter, are listed
  as `unresolved` in `cg bridges` (they were only counted before).
- Bridge event names from string enums (#95): a native event sent as `Event.keyPressed.rawValue` (Swift
  `enum Event: String`, the case name or its `= "raw"` value) or `Events.SAVED.event` (Kotlin
  `enum class Events(val event: String)`) has a name now. mattermost-mobile: the 3 hardware-keyboard
  `sendEvent(name: Event.mmHardwareKeyboardEvent.rawValue)` sends leave the unresolved list and become the
  `mmHardwareKeyboardEvent` endpoint (its JS listener lives in `libraries/@mattermost/hardware-keyboard/src`,
  outside the default sources). capacitor-plugins, flutter-samples and social-app bridges unchanged.
- Kotlin receiver types (#96): a function's locals (`val repo = OrderRepo()`, `val api: OrdersApi = ..`),
  `by lazy { OrderRepo() }` properties and test doubles (`mockk<AuthSdkSource> { .. }`, `spyk<..>`, `mock<..>()`)
  type their receivers, and an initializer is read only after its own `=` (`val same = a == Foo()` and a `= X(..)`
  inside a `mockk<T> { }` block no longer type the property). bitwarden-android: 1,729 `heuristic` name /
  candidate edges out (mostly a mocked call fanned out to every class with that method name), 201 in, `recv`
  3,407 -> 4,467; a random 20 of the edges added checked against the source, 20 correct. ktor-samples: 22 name /
  candidate edges out, 2 in (the postgres `ArticleService` and kweet `DAOFacade` calls bind through their types); KaMPKit:
  `viewModel by lazy { BreedViewModel(..) }` drops the wrong `BreedRepository.refreshBreeds` candidates;
  nowinandroid unchanged.
- Dispatch narrowing (#96): `impact` / `tests` / `reaches` on an override `Sub.method` leave out the calls into
  the base method it overrides whose receiver type is known and cannot be a `Sub`, as for an inherited spec (note
  `Sub.run overrides Base.run (its callers narrowed to Sub: ...)`, JSON `override_narrowed`). Python receivers
  through an unannotated factory whose returns are all one project class (`def make(): return B()`; `return
  None` aside, both arms of `A() if x else B()` considered) now have a type. flask / httpie unchanged; pip +3 and
  beets +4 edges through factories (checked correct); openai-agents-python +92 (test helpers such as
  `_agents_client()` returning the Vercel sandbox client) and -2 name-only `heuristic` test calls on a receiver that
  now has a type.
- Callbacks passed as JSX props stay untargeted (#96, decided): a function-typed `Props` property is a member node
  only when a class or object literal implements the interface; `docs/limitations.md` explains why.
- TypeScript mixins (#96): in `class Client extends mix(Base).with(Users, Posts)` (or `Users(Posts(Base))`) merged
  with `interface Client extends UsersMix, PostsMix`, the members of the mixin class expressions
  (`const Users = (b) => class extends b {..}`) implement the merged interface's members (`IMPLEMENTED_BY`,
  `resolved`, `via: mixin`), and those interfaces' function-typed properties become member nodes, so calls on the
  client get a target. mattermost-mobile: 317 mixin implementations (all 215 REST client members, plus the database
  operator handlers), +307 members, +419 calls, +1,258 test calls; other repos unchanged.
- TypeScript object literals as interface implementations (#96): an object literal where a project interface or
  object type alias is expected (a typed variable, a factory's return value, an argument, `satisfies`) links its
  function members to the interface's with `IMPLEMENTED_BY` (`exact`, `via: object_literal`), and the interface's
  function-typed properties become member nodes, so calls through them get a target. A class passed as a value
  where a constructor of the interface is expected (`register(Following)`) gets structural `IMPLEMENTED_BY` as for
  `new X()`. social-app IMPLEMENTED_BY 34 -> 111 (+36 members, +27 calls, +39 test calls); mattermost-mobile
  0 -> 46 (the keyboard state machine's `guard` / `action` transitions, the resume-gate strategies; +105 test
  calls); immich server 5 -> 9. No edges lost (8 REFERENCES_TYPE / 1 TEST_USES moved from interfaces to their
  members).
- Swift availability against the deployment target (#100): the lowest deployment target per OS is read from
  Xcode build settings (`.pbxproj`, `.xcconfig`, XcodeGen YAML), XcodeGen `deploymentTarget:` and `Package.swift`
  `platforms:` (index stats `deployment_targets`). An `@available` / `#available` requirement it already meets always
  holds, so the declaration or branch gets no `attrs.available` (declarations keep `available_declared`), and a check
  met on every OS it names is listed as `availability_always_true` (file, line, requirement, target).
  IceCubesApp (iOS 18): 6 `#available(iOS 17.4, *)` checks always true. element-x-ios: lowest iOS target 16.0 (a
  bundled package), nothing met.
- Generated Swift (#100): files with a Sourcery, SwiftGen, swift-openapi-generator or Mockolo banner, and R.swift's
  `R.generated.swift`, are classified as generated. element-x-ios: 9 files (6 Sourcery, 3 SwiftGen); the other
  Swift repos surveyed have none.
- Generated test code (#100), any language: a generated file under a test folder or test-target directory (`test/`,
  `tests/`, `__tests__/`, `spec/`, `androidTest/`, `*Tests/` ...) runs, so by default it stays in the graph as test
  code with `attrs.generated` (`test: true`). Only generated non-test sources leave the graph. `cg coverage` lists
  the kept files apart (`N generated test files indexed as tests`); a `.cg.yaml` `generated.paths` glob still
  excludes anything. element-x-ios: the Sourcery preview and accessibility test lists (3 files, 479 test cases) are
  back; the Sourcery mocks and SwiftGen files in the app target stay out.
- Swift previews run as tests (#100): `X_Previews._allPreviews` / `X_Previews.previews`, and in a test file a string
  naming a preview provider (`performAccessibilityAudit(named: "X_Previews")`), call `X_Previews.previews`, so
  `cg tests` reaches the views the previews build. element-x-ios: 480 edges to 249 preview providers;
  `cg tests AppLockScreen` 0 → 2 direct tests.

- `cg platforms divergence` (#91): references from test code whose platforms are only the project default are
  listed apart, as `missing_callee_tests` (FROM TEST CODE WHOSE PLATFORMS ARE THE PROJECT DEFAULT, with
  `platform_source`). The test code must have no `#if` and no test-target membership narrowing it. An unguarded
  call into code excluded on a platform means the test target isn't built there. `--kind missing_callee_tests` and
  the MCP `platform_divergence(kind=...)` select them.
  - Kingfisher: missing_callee 36 → 1, plus 35 test findings listed apart. libuv: 32 → 29, plus 3 (`test/`).
  - Non-test findings are unchanged. A test target with its own `SUPPORTED_PLATFORMS` was already narrowed by
    Xcode target membership (#74).

### Fixed

- Kotlin (#104): a file that tree-sitter-kotlin cannot parse is re-parsed member by member. Each top-level
  declaration and class / object / interface member is parsed alone inside the file's skeleton, and only a member
  that still errors is dropped (and reported as lost in `cg coverage --details`). Before, one unsupported construct
  (a parenthesized function type with a receiver, a `$$"..."` string, a context parameter) often swallowed the rest
  of the class or file. A suspend lambda that starts a statement (`suspend { ... }.runCatching(state)`) now parses
  too.
  - element-x-android: declarations lost to parse errors 193 → 67; 36 files re-parsed, 48 members dropped; nodes
    36,998 → 37,172, edges 125,864 → 126,774. Methods misread as top-level functions (`function:….present`) and
    locals misread as constants are now the class's methods or gone.
  - bitwarden-android and tauri (errors in class headers) and the clean Kotlin repos are unchanged.

- Kotlin properties (#105): `count++`, `--cart.count` and `cart.count += 1` count as a read and a write. A property
  node with a setter or delegate gets one `CALLS` edge with `property: read_write` (before: `read` for `++` / `--`,
  `write` for `+=`; `--c.n` was missed, since it parses as `(--c).n`); a stored property gets both `READS_PROP` and
  `WRITES_PROP`. A `var x by remember { }` local now shadows a property named `x`, and `{ x = 1` / `f(x)` no longer
  hide the property reads and writes they are. Property `CALLS` / `TEST_CALLS`: bitwarden-android +116 (104 reads,
  12 writes), nowinandroid +50, KaMPKit +2 and `calledCount++` read → read_write; none lost. Stored property refs:
  +6 / +3 (bitwarden-android / ktor-samples).

- Kotlin (#104): Ktor routing such as `val x = ...` followed by `get("/path") { }` no longer parses as that
  property's getter, and a call or function named `dynamic` no longer hits the Kotlin/JS type keyword. Both errors
  swallowed the enclosing function. The parsed copy is rewritten at the same length, so lines, offsets and names stay
  as written; the index stats count `accessor_like_calls_rewritten` and `keyword_named_calls_rewritten`.
  - ktor-samples: files with syntax errors 3 → 0, nodes 1,481 → 1,504 (7 more routes; `FileInfo`, `listSuspend`,
    the openapi sample's `User` and `configureRouting`). Other Kotlin corpora surveyed are unchanged.

- C / C++ heuristic mode (#92): a call binds to a `static` (usually `static inline`) function or static variable
  defined in a header the calling file includes, directly or through other headers. Before, only the calling file's
  own statics were candidates. libuv: `uv__queue_insert_tail` 0 → 35 incoming CALLS; CALLS 26,016 → 26,378.
  Three Windows calls of `uv__stream_init` now bind to the `src/win/stream-inl.h` inline instead of the Unix
  definition, and divergence missing_callee goes 35 → 32. No other edge is lost. Exact (clang) mode is unchanged.

## [0.10.0] - 2026-10-04

Stored properties as `field` nodes with `READS_PROP` / `WRITES_PROP` edges in Swift, Kotlin, Python, TypeScript /
JavaScript, React / Vue state and PHP, with `cg readers` / `cg writers Type.prop` (#88 phase 1). Two heuristic checks
built on them: `cg roundtrip` (#88 phase 2) and `cg lint async-state` (#88 phase 3). Also: Swift value navigation
and `URLComponents` endpoints (#68), Socket.IO direction and Nest guards in protocol links (#69), MCP servers built
inside functions (#76), Python external-system clients and LLM providers (#77), the Kotlin suspend-lambda parse fix
(#81), Kotlin property accessors as nodes (#89), plain JavaScript packages from `package.json` (#94), opt-in
`cg parity --structure` (#93), `cg parity` own-platform symbols (#107), and web view work (#82).

**Upgrade notes**

- New field nodes. Re-index to get them; graphs grow noticeably. Examples: IceCubesApp 2,392 Swift fields, Element X
  8,462 Kotlin fields, koel 1,218 PHP stored properties. In detail:
  - Swift, Kotlin, Python and TypeScript stored properties, plain JS `this.x` fields (`declared: this`), React
    `useState` / `useReducer` and Vue `ref` / `reactive` state (`property: state`), Pinia options state
    (`hook: pinia`) and Vue `data()` keys (`hook: data`) are `field:<Type>.<name>` nodes.
  - PHP declared and constructor-promoted properties are `property:Class::$x` nodes with `property: stored`.
  - The `field` kind already existed for other languages. Kotlin properties with a custom `get()` / `set()`,
    `by lazy` or a delegate are `method:` / `function:` nodes with `kotlin_kind: property` (#89).
- New edge kinds `READS_PROP` and `WRITES_PROP`, from the accessing function to the field. Their attributes:
  - `receiver` and `accessor` on reads and writes;
  - `via` on writes: `mutating`, `inout`, `binding`, `item`, `value`, `setter`, `copy`, `compound`, `unset`;
    `via: keypath` on a read;
  - `storage` on Swift `_x = State(...)` writes, `binding: name` on heuristic binds;
  - field attributes `wrapper` and `key` (`@AppStorage`).
  On the corpora checked for each language, the edges that existed before are unchanged.
- New or extended attributes on existing edges:
  - `INSTANTIATES` and JSX `RENDERS` carry `branch` / `branch_line` (the enclosing switch case / if / else / guard /
    ternary).
  - Kotlin calls inside property accessors come from the accessor node (`accessor: get | set | lazy | delegate`), and
    property reads / writes are `CALLS` with `property: read | write` (#89).
  - MCP endpoints built inside a function carry `nested_in` / `handler_name` (#76).
  - Python model calls go to new `external:llm:<provider>` nodes (#77).
- New commands and MCP tools:
  - `cg readers Type.prop` and `cg writers Type.prop` (MCP `readers`; `writers` also takes `Type.prop`);
  - `cg roundtrip Type.prop` (MCP `roundtrip`);
  - `cg lint async-state [--rules ...]` (MCP `lint_async_state`);
  - `cg parity --structure` / `--write-map` (#93, off by default).
  - `.cg.yaml` gains `lossy:`. Roundtrip and lint findings are labelled `heuristic`, and nothing they find is added
    to the graph.
- Output that changes for existing projects:
  - Plain JS packages index the `package.json` entry dirs and `bin` scripts (#94); eslint nodes go from 4,929 to
    8,995.
  - Socket.IO links follow the emit direction, and the per-protocol link stats count `external` (#69).
  - `cg parity` stops reporting the source app's own platform as `platform_only` (#107).
  - `impact` and `cg tests` follow functions reached only through a Kotlin property (#89).
- The cache version stays 3. The TypeScript and Dart fact caches include the extractor code, so the first index
  after the upgrade re-extracts those projects anyway.

### Added

- Python stored attributes (#88): `self.x = ...` and annotated class-level attributes (dataclass / pydantic) are
  `field:<Class>.<attr>` nodes.
  - Accesses through an inferred receiver type are READS_PROP / WRITES_PROP.
  - `self.items.append(x)` is a write with `via: mutating`; `self.cache[k] = v` is a write with `via: item`.
  - All other edges are unchanged on flask, httpie, beets, netbox and openai-agents-python.
- TypeScript stored class fields (#88): class properties and constructor parameter properties are `field:` nodes,
  with checker-resolved READS_PROP / WRITES_PROP edges. `via` is `mutating` or `item`, as for Python.
- React / Vue state (#88): `useState` / `useReducer` and Vue `ref` / `shallowRef` / `reactive` variables are
  `property: state` field nodes of their component / composable.
  - References are READS_PROP.
  - `setX(...)`, `x.value = ...` and `state.p = ...` are WRITES_PROP, with `via` = setter / value / property /
    mutating.
- Kotlin stored properties (#88): a class / enum body `val` / `var` without accessors and a constructor `val` /
  `var` are `field:<Type>.<name>` nodes.
  - `x` / `this.x` and `v.x` with a known type of `v` are READS_PROP / WRITES_PROP edges.
  - `items.add(x)` and similar calls are writes with `via: mutating`; `_state.value = x` is a write with `via: value`.
  - `cg readers` / `cg writers` and the MCP tools cover them.
  - Corpus results: nowinandroid 469 fields; Element X 8,462 fields, 8,626 reads, 311 writes; Bitwarden 9,080
    fields. All other edges are unchanged on five Kotlin corpora.
- Swift stored properties: in-place mutations are now writes (#88). These are WRITES_PROP edges with `via`:
  - `mutating`: `items.append(x)`, `flag.toggle()`, or a project `mutating func` called on the field.
  - `inout`: `&x`.
  - `binding`: `$x`.
  A key path `\Type.x` is a READS_PROP with `via: keypath`. `@AppStorage("k")` and `@SceneStorage` fields carry `key`.
  An in-place mutation of an observed property also calls its `didSet`, and on a lazy var it still calls the initializer.
  IceCubesApp: 136 mutating, 239 binding and 2 inout writes, 14 key paths, 54 storage keys.
- `cg roundtrip Type.prop` (#88 phase 2): a heuristic check for state that round-trips through a lossy transform.
  - It lists each write through a lossy call and each read that seeds UI state, and pairs them with any wider range
    drawn next to the read.
  - Lossy calls are the built-in clamp / min / max / round / truncating casts / `fit*` names, `.cg.yaml` `lossy:`
    names, and `@cg-lossy` functions. Data flow covers the statement, an earlier local, and one hop through callers.
  - Seeds are init / constructor, onAppear / .task, remember, useState(initial), mounted and State(initialValue:).
  - It has text, `--json` and MCP `roundtrip` output; findings are labelled heuristic and nothing is added to the
    graph.
  - Fixtures cover Swift, Kotlin, React and Python. On outline, Element X, Bitwarden, social-app, isowords,
    Alamofire, IceCubesApp and elk it finds 14 lossy writes and 1 round trip.
  - The hop through a caller only looks at the argument passed for the parameter, so `rooms[Int(i)] = Room(r)` no
    longer marks `Room`'s fields lossy.
  - A read is not a read-back when the writer uses what it just built a few lines later, when the property holds a
    callback, or when the property is only used as an index. With that, mattermost-mobile, koel, solidtime,
    Bitwarden iOS, elk and nowinandroid have 38 lossy writes and 0 round trips (5 false positives removed). Element X
    iOS has 6 lossy writes and 2 round trips. One is plausible: a permission level that is `max` of two power levels
    seeds an editable setting. The other is an `Int(...)` count conversion. The Element X
    round trip above (a harmless `PdfPage.renderHeight`) is gone too.
- `cg lint async-state` (#88 phase 3), four rules (`--rules` selects a subset). Rule `stale-async-result` flags an awaited result written to stored
  or UI state with no cancellation check and no token / ID / generation comparison between the await and the write.
  - The async blocks covered are Swift `Task` and async funcs, Kotlin `launch` / `async`, React `useEffect`, JS / TS
    `async` functions and `.then`, and Python `async def`.
  - It has text, `--json` and MCP `lint_async_state` output; findings are heuristic.
  - The awaited request must depend on an input (a parameter, prop, state or loop variable). A block wrapped in a
    single-flight helper (`bundleAsync`, `dedupe`, `debounce`, `throttle`, `once`) is skipped.
  - Fixtures cover Swift, Kotlin, React and Python. Hand-checked precision is 8 of 12 (67%): IceCubesApp 4 of 5,
    outline 2 of 3, social-app 2 of 4. Element X, Bitwarden and isowords have no findings.
  - Rule `two-writers`: state written with real values both by lifecycle code (init, onAppear, `.task`,
    useEffect, LaunchedEffect) and by async code after an await or a completion callback. Defaults and flag resets
    are skipped. Hand check: IceCubesApp 3 findings (1 clear true positive, plus 2 like / bookmark flags re-seeded
    on appear); social-app 2 (1 true positive); outline 1 (1 true positive). That is 3 of 7 strictly, 5 of 7
    counting the flags.
    - Tightened after a wider sample: constructor injection (`self.x = x`, `State(initialValue:)`) is not a
      lifecycle writer, and an async write with the same expression as the lifecycle one, or derived from the state
      itself, is skipped, as are `&x` / `.store(in:)`. On 14 corpora (the ones above plus nowinandroid, Element X iOS,
      mattermost-mobile, koel, Bitwarden iOS and solidtime) it has 8 findings: 4 true positives, 3 borderline and
      1 false positive (50% strictly, 88% counting borderline). Before tightening it was 4 of 20 strictly.
  - Rule `incomplete-cache-key`: a store into a cache / memo / LRU (`set`, `put`, `setObject(_:forKey:)`, `c[k] = v`)
    whose key leaves out a parameter or instance field that the cached value is computed from, following locals and
    string interpolation. Pass-through setters (`put(key, value)`) and payload parameters are skipped. It has 0
    findings on the 14 corpora, after 14 false positives were fixed during development.
  - Rule `echo-suppression`: a guard field (`isApplyingRemote`, `lastSent…`, `skipNext…`, `suppress…`) checked with
    an early return in an observer and set around writes of some state. It reports writes of that state from async
    code or a callback that do not set the guard. On the 14 corpora it found 1 guard pattern (a presence
    de-duplication) and 0 findings.
- Kotlin stored-property refs no longer treat `{ x = …` (an assignment opening a body) or `f(x)` (an argument) as a
  local `x`. Element X gains 1,149 field refs and Bitwarden 418; all other edges are unchanged.
- Kotlin `copy()` guesses (`binding: name`) are `heuristic` in the edge confidence and in the web view (dotted
  edges, legend counts); a known receiver is `resolved`. A test covers both.
- #88 phase 1, remaining items:
  - JSX `RENDERS` and `new X` `INSTANTIATES` edges carry `branch` / `branch_line` (switch case, if / else, ternary,
    `&&`). Kotlin composable calls and constructor calls do the same inside `if` / `else` / `when` entries.
  - Plain JS classes: `this.x = ...` without a declaration is a field (`declared: this`). commander.js has 88.
  - Pinia options store state (`hook: pinia`) and Vue Options API `data()` keys (`hook: data`) are field nodes.
    Reads and writes come from `this.x`, `const s = useStore(); s.x`, and `useStore().x`.
  - Kotlin data class `copy(x = v)` is a write with `via: copy`. It binds `resolved` with a known receiver type,
    otherwise to the single data class with every named field (`heuristic`, `binding: name`).
  - Swift: `items[i] = v` is a write with `via: item`, and `items[i]` is now a read. A key path with an inferred
    root (`\.items`) binds by a unique stored-property name (`heuristic`). A subscript on a computed property is
    now a CALLS edge with `property: read`, as other computed-property reads are.
  - PHP class properties: declared and constructor-promoted properties are `property: stored` nodes.
    `$this->x` (exact) and typed `$v->x` (resolved) reads and writes are READS_PROP / WRITES_PROP, with `via` =
    compound / item / unset. koel: 1,218 stored properties (852 promoted). laravel.io: 204.
- Visual view: edge confidence by dash pattern and width as well as colour (exact solid 2 px, resolved dashed,
  heuristic dotted), with every edge and border colour at least 3:1 on the canvas (checked by a unit test), and
  legend chips that hide / show resolved and heuristic edges client-side with the status counts updated (#82 item 7).
  The legend lists only the kinds (with counts), shapes and edge styles present in the view, and a click on a kind
  dims everything else (#82 item 8).
- Visual view: the URL hash is written as you select a node, open clusters or change the layout, a **copy link**
  button copies it, and each new query is a history entry so Back returns to the previous one (#82 item 11).
- Visual view (#82 items 9, 10, 12-15): the panel opens on the target with a view summary, has a sticky header
  with copy buttons (id, FQN, CLI), *open in editor*, node actions (impact / downstream / path; also a right-click
  menu), grouped and collapsible evidence edges, a wrap toggle, and can be resized or collapsed. Keyboard shortcuts
  (`/`, `f`, `+` `-` `0`, arrow keys along the edges, `Enter` / `Space`, `l`, `?`). PNG (2x) and JSON export. Dark
  theme (follows the system, or the theme button). Node colours are eight colour-blind-safe families with shapes per
  kind; a list view of the subgraph; `role="img"` summary on the canvas; axe-core clean. fcose refines kept
  positions after an expand / collapse, `pixelRatio` is capped at 2, a truncated result shows a banner, and
  `shoot.mjs` records and enforces performance budgets.

- Swift stored properties and construction branches (#88, phase 1): a stored instance property is a
  `field:<Type>.<name>` node (`binding`, property `wrapper`), with `READS_PROP` / `WRITES_PROP` edges from `self.x`,
  bare `x` and `v.x` with a known type of `v` (`storage: wrapper` for `_x = State(...)`); new `cg readers Type.prop`
  and `cg writers Type.prop` (also MCP `readers` / `writers`). An `INSTANTIATES` edge inside a `switch` case / `if` /
  `else` / `guard` / ternary carries `branch` and `branch_line`, in exact mode too. IceCubesApp: 2,392 fields,
  5,506 reads, 1,373 writes, 277 of 686 constructions with a branch; call edges are identical.

- Swift value navigation (#68): the views per case of `navigationDestination(for: Route.self) { switch ... }` are
  `NAVIGATES_TO` targets of `NavigationLink(value: Route.x(...))` and of `navigate(to:)` / `push` / `append` on a
  router or navigation path (`routerPath.navigate(to: .x)`). IceCubesApp: pages 21 → 36, NAVIGATES_TO 21 → 92.
- Swift URLSession calls whose URL is built with `URLComponents` (`URLComponents(string:)` + `.path`, or `.scheme` /
  `.host` / `.path` set one by one) are HTTP_CALLS to that URL (#68).

- MCP servers built inside a function (#76): nested `@mcp.tool()` / `resource` / `prompt` handlers in a factory
  function or a test body are endpoints received by the enclosing function (`nested_in`, `handler_name`), and
  low-level `@server.call_tool()` handlers resolve enum-member branches (`case GitTools.STATUS:`) and servers built
  inside `async def serve()`. python-sdk: MCP endpoints 584 → 955, handled tools 124 → 162, unmatched client calls
  (`no_receiver`) 30 → 10; modelcontextprotocol/servers (Python): 0 → 12 git tools.

- External systems (#77): Python client constructors with an address in their arguments (`psycopg2.connect(host=)`,
  `redis.Redis(host=)` / `from_url`, `smtplib.SMTP_SSL`, `pymongo.MongoClient`, `ldap3.Server`, `boto3` S3
  `endpoint_url` ...) are CONNECTS_TO from the calling function; model calls become `external:llm:<provider>` nodes
  with their models and API-key env var; `impact external:...` / `impact table:...` list the code using the system
  instead of "no recorded callers".

- Kotlin properties that run code are nodes (#89): custom `get()` / `set(value)`, `by lazy { }` and delegated
  properties become `method:<Type>.<name>` / `function:<package>.<name>` (`kotlin_kind: property`); calls inside
  them come from that node (`accessor: get | set | lazy | delegate`), and reads / writes are `CALLS` edges with
  `property: read | write` on the method-call receiver rules. `impact` and `cg tests` follow a function reached only
  through a property.

- Plain JavaScript packages without `src/` / `app/` or a config file list (#94): the `package.json` `main` /
  `module` / `bin` / `exports` / `files` entries name the source dirs, and a `bin` script outside the source dirs is
  a source file, so tests that run the CLI in a subprocess link to it. eslint: `lib/` and `bin/` were not indexed
  at all (nodes 4,929 → 8,995, no existing node or edge lost); 60 tests now reach `lib/cli.js` `execute` through
  `bin/eslint.js` (`script_without_node` 1 → 0). node-express-boilerplate: its `bin/createNodejsApp.js` beside `src/` gains a node (+5 nodes, nothing
  lost); capacitor unchanged. A root `jsconfig.json` alone enables the TypeScript plugin.

- `cg parity --structure` (#93): symbols still missing after the name rules are paired by shared localization keys,
  string literals, endpoints, called member names and already-paired callees (IDF-weighted, mutual best, role and UI
  checks), and word tail / head rename rules learned from the non-exact pairs are applied to the rest. Inferred matches
  carry `score` / `evidence` or the rule and are listed apart; `--write-map` writes them as a `--map` file. Off by
  default, so the existing output is unchanged. Bitwarden: 101 / 124 inferred matches per direction, Element X
  Android → iOS 91. The false "missing" rate in random samples is not lower yet (see docs/parity.md).

### Fixed

- Web view: the first fit shows every node. Before, a wide drawing was zoomed to the target and its neighbours,
  which cut the leftmost column off (IceCubesApp `impact MastodonClient.get`). With no cluster open, the layer gaps
  now narrow (down to 170 px) to fit the canvas. When labels would still be under 11 px they hide, and a
  "readable zoom" button zooms to the target. An opened or folded cluster stays where it was on screen.
  `shoot.mjs` fails when a node is outside the canvas on first load (#82).
- Visual view: a deep impact view no longer grows past 30 top-level items. The layers share one budget, and the
  widest fold further (IceCubesApp `impact MastodonClient.get`: 44 → 28 items, `post` 32 → 29; #82 item 6 / 15).
- `cg parity` (#107): symbols tagged with the source app's own platform (one that tags at least half of the compared
  symbols) are no longer `platform_only` when the target graph does not build it. Element X iOS → Android:
  platform-only 3,551 → 0, missing 209 → 3,760 of 4,184. Bitwarden output unchanged in both directions.

- Kotlin (#81): a suspend lambda used as an expression (`val b = suspend { 1 }`, `X to suspend { ... }`) no longer
  breaks the parse and drops the enclosing class's functions; ktor-samples: 34 more `@Test` functions (162 → 196),
  files with syntax errors 6 → 3. No change on nowinandroid, KaMPKit, spring-petclinic-kotlin.
- Protocol links (#69): Socket.IO matching follows the direction (a client `emit` reaches server handlers, a server
  `emit` client handlers), so a client handler no longer counts as the receiver of a client emit; the index and
  `cg link` per-protocol stats apply `.cg.yaml` `protocols.external` (new `external` count) as `cg protocols` does.
- Nest microservice / gateway / gRPC handlers record their guards (`@UseGuards` on the handler or class, `APP_GUARD`
  providers), and `cg protocols` checks `unguarded` for `nest-rpc`, `nest-event`, `nest-ws` and `grpc` (#69).

## [0.9.0] - 2026-10-03

Enum cases and constants as nodes with `USES_VALUE` references (#84), `cg parity` port gap reports (#85), scoped
`cg tests` (#87), Swift `#if` type variants and SwiftPM module visibility (#86, #90), Apple platforms from the Xcode
project (#74), CLI output cleanup (#75), Python host-aware routes (#59), tests that run programs in a subprocess
(#60), more bridges (#61), receiver-aware dispatch in Kotlin / Swift / Dart / PHP (#62), fewer platform divergence
false positives (#63), packaging housekeeping (#65) and Kotlin navigation constants (#67).

**Upgrade notes**

- The cache version goes from 2 to 3 (#84): the first index after the upgrade re-runs every indexer instead of
  reusing cached results. `cg clean --stale` removes the version-2 entries.
- CLI output changed (see **Changed**): `cg coverage` prints a summary by default (`--details` for the full
  report); `cg stats` and `cg node` print text, with one JSON document under `--json`; `cg search` paths are
  root-relative; `cg tests` scopes and sections its list; `cg platforms divergence` adds a "not listed" line and
  the counts JSON gains `missing_callee_skipped_no_target`; `cg doctor <root>` adds `project:` lines. The JSON that
  `cg index` prints and the `cg link --report` Markdown are unchanged.
- Graph ids: Python routes registered for a host or subdomain carry ` @<host>` in their id (#59); a Swift type
  defined in a second `#if` branch is `class:T@<line>` (#86).

### Added

- Enum cases and constants (#84): Swift, Kotlin, TypeScript / JavaScript, Python and PHP index enum cases as
  `enum_case` and constants as `constant` nodes (CONTAINS from their type or module), with `USES_VALUE` edges where
  the binding is certain (`Type.case`, `.case` with a known contextual type, `Type.NAME`, imports, `self::NAME`, ...).
  Rust and C / C++ keep their kind names; docs/schema.md maps them. `cg coverage --details` gains a `values:` line
  (`values` in `--json`); the web view gets enum_case / constant kind chips.
- `cg parity --db SRC --against TGT` (#85): the types, functions, enum cases and constants of one graph with no
  counterpart in another (an iOS app and its Android port), grouped by folder, with explicit / exact / normalized /
  fuzzy / moved match confidence, a `--map` rename file and `--strip-prefix`. docs/parity.md.
- Python web routes (#59): host-aware route ids for Flask `host=` / `subdomain=` and Starlette `Host` routes, `<path:p>`
  / `{p:path}` as `{p*}`, test linking narrowed by request host and by the routes a test registers,
  `app.dependency_overrides` on `TEST_HTTP` edges, `Depends(Class(...))` reading `__call__`, `app.add_middleware`,
  Flask-Classful views and registrations in loops over literal lists.

- Kotlin (#67): Compose Navigation routes held in string constants (`composable(Destinations.TASKS_ROUTE)`, constants
  inside route and `navigate("${Screens.TASKS}/$id")` strings) become pages and `NAVIGATES_TO` edges; `cg doctor
  <root>` lists the installed scip-java releases with their Kotlin ranges and the one that fits the build;
  `install.sh --with kotlin` also installs the scip-java 0.13.1 launcher (Kotlin 2.2.0 - 2.2.10); `install.ps1` says
  how to get it on Windows (WSL, or `--scip`).

- Packaging follow-up (#65):
  - `cg setup --prune [--dry-run]` removes extractor installs of an older lock file; installs into one directory take
    `<dir>/.install.lock`, so concurrent first runs do not run npm / composer / dart pub there twice.
  - `cg doctor <root>` prints `project:` checks: root or per-package tsconfigs, the Gradle / Maven build file and
    Kotlin version (Android modules named), a root `Package.swift` or the Xcode projects needing an index store.

- Tests that run the project's programs in a subprocess (#60):
  - Rust `CARGO_BIN_EXE_x` / `cargo_bin("x")`, Node `child_process` / `execa`, PHP `Process` / `exec` running
    `php artisan x`, and Dart `Process.run` / `TestProcess.start` link to the entry point (`codegraph/process_runs.py`).
    Laravel feature tests' `$this->artisan('x')` link to the command.
  - Python: argument lists built with `append` / `extend` / `insert` / `+=`, installed runners (`scripttest`,
    `pytester`, `sh`, plumbum), `-c` snippets that only import a project module, and scripts copied from a project
    file or template (`manage.py-tpl`) before they run.

- Bridges (#61): React Native native events (`RCTDeviceEventEmitter.emit` / `sendEvent` / `sendEventWithName` / Expo
  `sendEvent` to `NativeEventEmitter` / `DeviceEventEmitter` `addListener`, `endpoint:react-native-event:<event>`),
  Capacitor plugin events (`notifyListeners` to `Plugin.addListener`, `endpoint:capacitor-event:<Plugin>#<event>`),
  and Cordova plugins (`cordova.exec` to `CordovaPlugin.execute` actions / `CDVPlugin` methods, services from
  `plugin.xml` / `config.xml`, `endpoint:cordova:<Service>#<action>`). Bridge calls with a dynamic module / method /
  event name are listed by `cg bridges` as `unresolved` (`stats.bridges.dynamic`). `cg bridges --protocol` accepts
  every bridge protocol.

- Dispatch (#62): Kotlin, Swift, Dart and PHP calls that land on an inherited method record the receiver's class
  (`attrs.recv`), so `impact` / `reaches` / `tests` on `Sub.method` leave out calls on sibling subclasses as they
  already did for TypeScript and Python. `overrides:` / `overridden by:` lines show the file when two declarations
  share a name (two `FeedAPI` interfaces).

- Platforms (#63): fewer false `cg platforms divergence` findings. Explicit platform-file imports (`from './X.ios'`)
  no longer link the sibling variants; platform test files (`x.web.test.ts`) are tagged with their platform; Swift
  calls bound by name to a project initializer on an SDK type, C functions of separate programs (files with their
  own `main()`) and references to code built for no declared target are not reported as missing callees.

### Changed

- `cg tests` and the MCP `tests_covering` (#87) keep transitive tests near the target: `--max-depth` (default 3)
  hops through application code, UI / snapshot tests in their own section (`--unit-only` leaves them out), tests
  through app roots (`@main`, Kotlin `*Activity`, `--exclude-root`) left out unless `--through-roots`, and a
  "not listed:" line counting what was left out.
- CLI output (#75):
  - `cg coverage` prints a short summary by default: one line per language that isn't fully indexed, syntax error
    counts, files per platform target and blind spots. `--details` gives the full report, which is what `--all-files`
    also prints. `cg index` shows the same summary on stderr.
  - `cg stats` and `cg node` print text, and with `--json` one JSON document. Before, they mixed JSON and text on
    stdout. `node` lists an edge from the same site once, with a count.
  - `cg search` prints root-relative paths.

### Fixed

- Swift `#if` variants (#86): a type defined once per `#if` / `#elseif` / `#else` branch keeps each definition as
  its own node (`class:T@<line>`) with its own members, instead of dropping or merging the second; `#if` conditions
  with parentheses and `!( ... )` are parsed as written; a member a variant gets from a protocol requirement or from
  its SDK superclass is not reported missing. Kotlin common code binds to the `expect` class, and per-platform test
  source sets carry their platform. Divergence missing_callee: Kingfisher 148 → 37, SwiftUIX 220 → 42.
- SwiftPM module visibility (#90): code in a SwiftPM package target binds only to its own module and its dependencies
  (`plugins/swift/packages.py` reads every local `Package.swift`), not to declarations that exist only in an app,
  extension, preview or test target. Index-store precision: isowords 0.938 → 0.970, Alamofire 0.964 → 0.967.
- Specs (#75): `Class.method` and `Class::method` both work in every language, and the `cg tests` help example no
  longer suggests a form that matches nothing in Swift or Kotlin. Other fixes:
  - The coverage install hint for a tree-sitter language names only the modules that are missing.
  - `detected.languages` lists every language a plugin indexed. An Xcode app with no root `Package.swift` used to
    get `{}`.
  - `impact --min-confidence resolved` on a heuristic graph says the callers were filtered by the threshold.
  - `cg routes` on a SwiftUI (or other) app with screens and no HTTP routes points to the screens.
  - A repo whose root is not a JS project (no `package.json`), with `web/tsconfig.json`, now gets its TypeScript
    indexed.

- Apple platforms (#74): an Xcode project's targets come from its `project.pbxproj` (`SUPPORTED_PLATFORMS`,
  `SDKROOT`, `SUPPORTS_MACCATALYST`), so an Apple-only app no longer gets windows / linux as "desktop default"
  targets, and SwiftPM local packages are read when there is no root manifest. tvOS, watchOS and visionOS are their
  own targets (`os(visionOS)` no longer counts as iOS; C `TARGET_OS_IPHONE` holds on all four and still names ios in
  the desktop default; a Kotlin Multiplatform project keeps its `kotlin { }` targets over its iosApp project). `#else` and negated conditions list the project's other
  targets, not every platform cg knows. In a Mac Catalyst app, `os(iOS)` and `targetEnvironment(macCatalyst)` hold on
  macos and `os(macOS)` does not; without a Catalyst build `targetEnvironment(macCatalyst)` is no target. Files only
  some Xcode targets compile (build phases, synchronized folders and their exceptions) are tagged with those targets'
  platforms. Calls into a Swift method defined per `#if` branch reach every variant (`variant_platforms`), and the
  divergence check counts any variant. IceCubesApp: targets macos (Catalyst), ios, visionos from the project; the 4
  `missing on: macos` findings for `ToolbarItems.close` are gone.

## [0.8.2] - 2026-10-03

Swift properties as graph nodes (#72), Swift sources that did not parse (#73) with a per-file syntax error listing in
`cg coverage` for every language, and the first round of the web view polish (#82 P0).

### Added

- Swift computed properties, stored properties with `willSet` / `didSet` and `lazy var`s with an initializer are
  `method:<Type>.<name>` nodes: the calls inside them come from the property (with `accessor: get | set | willSet |
  didSet`, shown by impact as `(didSet)`) instead of the type, and reads (writes, for observers and setters) of them are
  `CALLS` edges with `property: read | write`, in the heuristic and the exact (index store) layer. `impact` and
  `cg tests` now reach code and tests that go through a computed property. A Swift / Kotlin type node that calls the
  target itself (a stored property's initializer, a Kotlin custom getter) is listed by `impact` as a caller, labelled
  `(in a property)` (#72).
- `cg coverage` lists every file that parsed with syntax errors, in every language (Swift, Kotlin, Rust, C / C++,
  TypeScript, Dart, Python, PHP), with its error line spans and the declarations lost there (`--json`:
  `syntax_errors`, `syntax_error_files`, `parsed_with_errors`, `decls_lost`). An answer that involves such a file is
  marked partial and names it (#73).

### Changed

- The visual view (`serve`, `viz-export`) opens on a landing page with graph stats, a fuzzy search and the starter
  queries as cards (the presets menu is gone), draws impact, downstream and path left to right in layers with large
  caller layers folded into counted clusters that expand in place, keeps labels at 11 px or more, fits its toolbar
  from 1024 px and loads without console errors or warnings; `shoot.mjs` checks this at 1280 and 1920 (#82).

### Fixed

- Swift: tests whose suite has a `sourceLocation: SourceLocation = #_sourceLocation` default, tests between
  `#sourceLocation(...)` directives and an `@Test` inside `#if os(...)` / `#endif` are tests of their suite again
  (the last with its platform). `()` values and patterns, `@convention(c)`, `x as? T ?? y`, `if let x = try? await f()`
  and continuation lines that start with a binary operator no longer break the parse, and members after a macro the
  grammar does not know are recovered into their type. On IceCubesApp the `EditorStore` class is whole again (31
  free functions are 50 methods). Files with syntax errors: IceCubesApp 7 → 3, isowords 18 → 5, Alamofire 8 → 1 (#73).

## [0.8.1] - 2026-10-03

Fixes only: Swift and Kotlin call binding regressions from 0.8.0 (#83), bare free-function names in every language,
Python attribute inference on self-referencing attributes (#78) and hash-seed independent Laravel fallback columns
(#79).

### Fixed

- A bare free-function name (`cg tests formatPrice`, `cg impact initConnection`) resolves in every language, as
  `cg search` finds it; it matched only TypeScript, Python and Dart names before, so Swift, Kotlin, PHP, Rust and C
  free functions needed the `function:` id.
- Python indexing finishes on projects whose attributes are re-assigned from expressions over themselves (langgraph:
  did not finish in 400 s, now 14 s): attribute types are memoised per class and attribute, a cycle back to an
  attribute being inferred is unknown, and one inference has a work budget. The stats report `inference_limits`.
- Laravel graphs no longer depend on the hash seed: a property read in a `??` chain on a receiver that can be several
  models (`Income|Expense $document`) went to the column of whichever model came first in a set; it now reads one
  column per model in one step (edges `ambiguous`, `candidates`), narrowed to the tables that declare the column.
- Swift heuristic calls (#83): a prefix operator is no longer read as part of the receiver
  (`#expect(!Preview.matches(a, b))` and `if !Chrome.shouldAutoPresent()` were dropped); `Module.function()` reaches
  a free function of that target folder; a property or local built with a generic initializer (`SlotGate<Image>()`)
  types its calls; a call on a continuation line after a binary operator keeps its edge, on its own line.
- Swift heuristic calls (#83): a receiver of a known SDK type (a local `var inside = false` / `let p = Path()`, an
  initializer call `UIGraphicsPDFRenderer(bounds:).pdfData { }`, the parameter of `Path { p in }` and similar
  builders) no longer binds by name to a project method or to an extension of another concrete SDK type; a call bound
  by its selector alone carries `binding: "name"` and is left out of platform divergence.
- Swift: a `func` and a `static func` of one name in one type are separate nodes (the one declared second gets the id
  suffix `~static` / `~instance`), so each call reaches its own overload (#83).
- Swift and Kotlin (#83): a call whose receiver type is unknown and whose name fits two to five project methods gets a
  low-confidence candidate edge to each (`binding: "candidate"`, `candidates: N`) instead of being dropped; `cg tests`,
  `impact` and the MCP `callers` mark what they reach through one `(candidate)`, platform divergence leaves them out
  and `exact_vs_heuristic` counts them separately. Kotlin receivers of a library type (`Headers.build { }`,
  `client: HttpClient`) no longer bind by name, and a constructor-call receiver (`WishController().add(x)`) binds to
  that class.

## [0.8.0] - 2026-10-03

What the graph sees beyond code calling code: AI harnesses (LLM tools, MCP servers and clients, agents) and external
systems (databases, caches, brokers, mail, directories, object stores) become nodes; Swift heuristic calls match full
selectors; `cg tests` counts Swift Testing, XCTest and Kotlin tests; `cg clean` manages the cache.

### Changed

- Cache file names: SCIP outputs and their locks, rust-analyzer configs and the TS / Dart facts caches now carry the
  project key (and the TS / Dart facts the cache version) in their names, so `cg clean` can find a project's entries.
  Each project's SCIP output and TS / Dart facts are rebuilt once on the first index after the update; the entries
  written by 0.7.1 and earlier are left behind until `cg clean --stale` removes them (#80).
- The cache root is resolved the same way everywhere: the TS / Dart caches and the SCIP runner now honour
  `$XDG_CACHE_HOME` and `%LOCALAPPDATA%` like the extractors, and `$CODEGRAPH_CACHE_DIR` everywhere (#80).
- `cg tests`: the test-case total includes test functions (Swift, Kotlin), and the empty-result hint names the actual
  reason instead of "tests/ or *.spec files were not indexed" (#71).

### Added

- AI harnesses: LLM tools and MCP primitives as protocol endpoints (`endpoint:llm_tool:<name>`,
  `endpoint:mcp_tool|mcp_resource|mcp_prompt:<server>/<name>`, entry kind `llm_tool`) from FastMCP / MCPServer /
  low-level servers, MCP client calls, OpenAI / Anthropic schema literals, Agents SDK `@function_tool` and
  `Agent(tools, handoffs)` (`agent:<name>`, OFFERS_TOOL, HANDS_OFF_TO), LangChain, LlamaIndex and hand-written agent
  loops (dict registries, `if` / `match` on the name; dynamic dispatch reported, not linked), model calls recorded
  for #40; `cg tools` / MCP `llm_tools`; cg's own MCP tools are endpoints now instead of decorator references
  ([docs/ai-tools.md](docs/ai-tools.md), [#66](https://github.com/cyberchronos00/code-graph/issues/66)).
- External systems: `external:<protocol>:<target>` nodes for databases, caches, brokers, mail relays, directories,
  file-transfer hosts and object stores from Laravel connections, env keys read by code, Python settings dicts and
  URLs, `.env.example` values, docker-compose services and DSNs (CONNECTS_TO, CONFIGURED_BY, CREDENTIAL_FROM with
  the location of the secret, never its value; TLS); one node per system across linked repos; `cg external` / MCP
  `external_systems` ([docs/external.md](docs/external.md), [#40](https://github.com/cyberchronos00/code-graph/issues/40)).
- Swift heuristic member calls match the full selector (argument labels, arity) and static vs instance; SDK
  values (SwiftUI modifier chains, `Font`, `NotificationCenter.default`, `UIApplication.shared`) reach only project
  extensions and SDK selectors on untyped receivers (`contains(_:)`, `resume(returning:)`, `.accessibilityIdentifier(_:)`)
  stay unbound, so they no longer make false hubs; a labelled selector one project method declares is kept through
  optional / force-unwrapped / untyped receivers again (`region!.contains(normalized:y:)`, dropped in 0.7.1)
  ([docs/swift.md](docs/swift.md), [#70](https://github.com/cyberchronos00/code-graph/issues/70)).
- `cg tests` counts Swift Testing `@Test` functions (parameterized `@Test(arguments:)` included, with display names,
  tags, traits and `@Suite` nesting), XCTest `test*` methods of `XCTestCase` subclasses only, and Kotlin `@Test` /
  `@ParameterizedTest` functions (JUnit 5 / 4, kotlin.test, TestNG, Kotest) as test cases per framework; files
  importing `XCTest` / `Testing` are test code, Swift 6.2 raw identifiers (`` func `sums items`() ``) parse, and an
  empty answer says whether the graph has no test code, test files without recognised cases, or cases that do not
  reach the target
  ([docs/channels-and-tests.md](docs/channels-and-tests.md), [#71](https://github.com/cyberchronos00/code-graph/issues/71)).
- `cg clean ROOT` removes a project's cache entries (and those of every project indexed below ROOT), `--stale` the
  entries no cg reads again (older cache versions and layouts, orphaned `.tmp` / `.lock` files), `--all` the whole
  cache except the extractors (`--extractors` too); `--db` deletes a graph DB with its `-wal` / `-shm`, `--dry-run`
  lists without deleting, and a cache root of `/` or `$HOME` is refused. `cg doctor` shows the cache size per kind.
  Every cache user now resolves one root (`$CODEGRAPH_CACHE`, `$CODEGRAPH_CACHE_DIR`, `$XDG_CACHE_HOME/codegraph`,
  `~/.cache/codegraph`, `%LOCALAPPDATA%\codegraph`); SCIP outputs and TS / Dart facts carry the project key and cache
  version in their names, so each re-runs once after the update
  ([docs/cli.md](docs/cli.md#clean), [#80](https://github.com/cyberchronos00/code-graph/issues/80)).

## [0.7.1] - 2026-10-03

### Fixed

- Python 3.11: `cg index` failed for every language with a `SyntaxError` on Python 3.11 (the supported minimum),
  because one line of the Kotlin plugin used an f-string form that needs Python 3.12 and the indexer loads every
  language plugin. The line is rewritten; the whole package was byte-compiled and the test suite run under Python 3.11,
  and no other 3.12+ syntax or API was found. `tests/test_python_compat.py` compiles every module for Python 3.11
  on any interpreter (`ast` feature version, a tokenizer check for the PEP 701 f-string forms) and with a Python 3.11
  when one is installed.
- `cg doctor` imports every cg module: one that does not import on the running Python is listed under `cg modules:`
  with the error and `file:line`, the languages whose plugins it breaks (all of them when the indexer cannot load) are
  marked `broken`, and doctor exits with status 1 (it reported a healthy installation before). `cg index` names the
  module and points to `cg doctor` instead of printing a traceback.
- `cg doctor` reports Rust as heuristic, with `rustup component add rust-analyzer` as the fix, when `rust-analyzer`
  on PATH does not run (an empty rustup proxy) instead of exact; tools that do not run are marked `[does not run]`.
- `cg --help` describes every command (index, detect, path, reaches, siblings, writers, impact, stats, node,
  downstream and api-calls had none).

### Added

- Protocol links: one endpoint model for every sender / receiver pair (`endpoint:<protocol>:<name>`, SENDS_TO /
  RECEIVED_BY, new MATCHES_ENDPOINT for wildcard and template matches at index and link time), a protocol registry
  with shared matchers (path, MQTT, NATS, AMQP topic, glob, template) and builder helpers for plugins, checks
  (no_receiver, no_sender, ambiguous, schema_mismatch, unguarded, `.cg.yaml` `protocols.external`), and
  `cg protocols` / MCP `protocol_links` over HTTP routes, Pusher channels, Nest messages, jobs, events and bridges
  with their ids unchanged; first new protocol: python-socketio / Flask-SocketIO events
  ([docs/protocols.md](docs/protocols.md), [#31](https://github.com/cyberchronos00/code-graph/issues/31)).

- Swift heuristic precision against the index store 0.78 -> 0.94 (Alamofire, isowords, vapor/template): SDK
  initializers on types the project only extends are no longer `INSTANTIATES` edges, initializer calls go to the
  overloads whose argument labels fit, and standard-library collection methods on unknown receivers are not matched to
  same-named project methods; exact mode keeps initializers declared in extensions of SDK types. Base URLs: `{baseURL}`
  resolves from base-like constants and from Info.plist keys with `.xcconfig` values (one value: api origin; one per
  configuration: `env` with `base_candidates`) ([docs/swift.md](docs/swift.md),
  [#58](https://github.com/cyberchronos00/code-graph/issues/58)).

- SCIP index health: `cg coverage` warns (`warnings`) when an imported index has occurrences but no readable
  positions, no definitions, or (Kotlin / Rust / C exact layers) no definition matched a declaration, instead of
  adding nothing silently; `cg doctor --scip FILE` (CLI and MCP `doctor(scip=...)`) checks index files
  ([docs/install.md](docs/install.md)).

- Kotlin exact mode on Kotlin 2.2 and mixed Kotlin / Java builds: the Java documents of the scip-java index the Kotlin
  plugin consumes become `java` nodes with exact Kotlin -> Java, Java -> Kotlin (file facades `AppKt.f()` included)
  and Java -> Java call / constructor edges, and `cg coverage` reports Java as `scip`. cg reads the build's Kotlin
  version and picks between installed scip-java releases (0.12 for Kotlin <= 2.1, 0.13 for 2.2.0 - 2.2.10; several
  side by side, the next one tried when the compiler plugin does not load); newer Kotlin versions keep the heuristic
  layer with a reason naming the version. SCIP 0.9 typed ranges (scip-java 0.13) are read, also by the generic `--scip`
  importer. Android modules (Android Gradle plugin) are listed and named in the coverage reason, as skipped modules
  when the rest of the build was indexed, and a build whose settings forbid project repositories gets that reason
  ([docs/kotlin.md](docs/kotlin.md#exact-mode), [#57](https://github.com/cyberchronos00/code-graph/issues/57)).

## [0.7.0] - 2026-10-03

### Added

- Packaging: `pyproject.toml` with the `cg` and `cg-mcp` commands (version from `codegraph.__version__`), so
  `uv tool install git+https://github.com/cyberchronos00/code-graph` / `pipx install git+...` install cg without a
  checkout and `uv tool upgrade codegraph` / `pipx upgrade codegraph` (releases) / `install.sh --update` update it. `install.sh` / `install.ps1`
  (install, `--update`, `--version`, `--with rust,c,kotlin,swift`, `--uninstall`; no sudo). The TypeScript / PHP /
  Dart extractor dependencies install into the user cache on first use or with `cg setup`. `cg doctor` (CLI and MCP):
  tool versions, extractor dependencies, exact or heuristic mode per language with the reason and the install command.
  `.cg.yaml` `rust.targets` controls the per-target rust-analyzer runs ([docs/install.md](docs/install.md),
  [#64](https://github.com/cyberchronos00/code-graph/issues/64)).
- Platform follow-ups: Rust exact mode runs rust-analyzer once more per target the `cfg` conditions name (up to 3,
  `CODEGRAPH_RUST_TARGETS`), so references under another target's `cfg` are exact edges (`attrs.exact_target`) instead
  of the name-based fallback. Swift `@available` / `#available` / `#unavailable` versions are recorded as minimum OS
  versions (`attrs.available`, labelled `[iOS 17+]`), `@available(*, unavailable)` as built on no target. Re-exports
  in variant files (TS `export {a as b} from`, `export {x}`, `export *`, `export const X = Y`; Dart `export ... show`
  and top-level tear-offs) count as definitions in API surface / missing-callee findings. C heuristic mode: functions
  generated by project macros (`DEFINE_GETTER(width)` -> `get_width`), definitions after a region tree-sitter cannot
  parse, and `#define`s it half-parses get nodes; a call to a function defined once per platform directory
  (`src/unix/x.c`, `src/win/x.c`) reaches every definition instead of none. A platform file re-exporting its sibling
  (`export * from './X.ios'`) is not a missing-callee finding. `#[path = "../x.rs"]` module files keep a normalised
  path ([#56](https://github.com/cyberchronos00/code-graph/issues/56)).
- Dispatch through TypeScript interfaces: interface members are nodes (method signatures; function-typed properties
  of implemented interfaces), so a call on an interface-typed value has a target, linked by IMPLEMENTED_BY to the
  implementing class members (`implements`, through base classes and interface `extends`, and structurally where
  `new X()` is used as the interface). `impact` / `reaches` / `tests` on an inherited `Sub.method` leave out the
  calls whose receiver cannot be a `Sub` (TypeScript checker types, Python inferred instances and collection
  elements, edge `attrs.recv`), with a shorter note that counts them. A method-to-method container binding (Nest
  `useClass`, Laravel `bind`) is a dispatch hop: the abstract method is shown under `overrides:`, not as a caller
  ([#55](https://github.com/cyberchronos00/code-graph/issues/55)).
- Bridges: Pigeon APIs (`endpoint:pigeon:<Api>#<method>`) from the `@HostApi()` / `@FlutterApi()` definitions: Dart
  calls on the host API (fields, variables, Riverpod `Provider<Api>`) to the Kotlin / Java / Swift implementation,
  including methods inherited from an `ImplBase` superclass, and native `@FlutterApi` calls to the Dart class
  implementing it. Native → Dart MethodChannel calls (`channel.invokeMethod("m")` in Kotlin / Java / Swift /
  Objective-C) link to the Dart `setMethodCallHandler` testing `call.method == 'm'` (endpoint `direction = to_app`,
  `platforms_sending`). TypeScript monorepos without a root `tsconfig.json` index their per-package tsconfigs as one
  program (capacitor, capacitor-plugins). A Kotlin primary constructor with a default value no longer hides the class
  from the bridge scanner.
- Python tests that run the project's programs in a subprocess link to the entry point (`TEST_CALLS`,
  `via: subprocess`): `python -m pkg.cli` (also `-mpkg`, `-Im`, `-X dev`), `python -c "<code>"` (what the snippet
  calls), script paths, the console scripts the packaging metadata declares (also via `shutil.which`), in
  `subprocess.*`, `asyncio.create_subprocess_*` and `os.system / popen / exec*`, with the argument list evaluated
  through local variables, helper return values and shell strings. CLI helpers whose program is a parameter are
  followed to their call sites through up to 5 calls (pytest's `runpytest_subprocess`, Django's `run_django_admin`).
  `CliRunner().invoke(app)` on a typer app references its commands. pytest: 0 -> 1,260 of 3,512 tests reach an entry
  point; pylint 0 -> 10; Django 0 -> 100.

- Python web routes: apps / routers received as a parameter (`def register_routes(app)`, bound through the call
  that passes a known app or the pytest fixture of that name), returned by a factory (`app = create_app()`,
  `app.mount("/admin", make_admin())`) or built from a Flask subclass defined in a function; fastapi-utils
  `@cbv` / `InferringRouter`, classy-fastapi `Routable`, flask-restful / flask-restx resources; Flask
  `MethodView` / `View` `methods`, endpoint-only `add_url_rule`, `@app.endpoint`, `view_functions[...]`, werkzeug
  `Rule` / `Submount`, `subdomain=` / `defaults=`, blueprints registered twice and the built-in static route;
  Starlette `Host` / `app.host()` as a `host` attribute instead of a path. FastAPI dependencies now record what
  they check (statuses raised, security schemes, nested dependencies), and one that rejects with 401 / 403 counts as
  an auth guard in `cg routes`. pallets/flask: 223 -> 305 of 331 test requests linked.

- Swift exact mode: the compiler's index store, read through the toolchain's `libIndexStore` (Linux included), replaces
  the heuristic call / constructor edges of every file it covers. cg runs `swift build --enable-index-store` into its
  cache for a SwiftPM package with `CODEGRAPH_SWIFT_INDEX=1` (reused while sources, manifests and toolchain are
  unchanged), or reads an existing store (Xcode DerivedData, CI) with `CODEGRAPH_SWIFT_INDEX_STORE`; a failed build
  keeps what compiled, inactive `#if` code keeps its heuristic edges (`via: "not-compiled"`), and `cg coverage` reports
  `exact` or the reason for heuristic mode. Moya `TargetType` enums give one endpoint per case plus
  `provider.request(.case)` call sites; Fluent models, migrations and `query` / `find` / `save` give tables with reads
  and writes. `@available(macOS, unavailable)` / `@available(iOS, unavailable)` are platform conditions, and calls to a
  function defined per `#if os(...)` branch reach every branch (`platform_variant_of`). Overloaded methods now own their bodies' calls in heuristic mode, and `cg coverage` skips SwiftPM /
  Xcode build directories (`.build`, `.swiftpm`, `DerivedData`, `Carthage`). Measured on Alamofire, isowords and the
  Vapor template in docs/validation.md.
- Kotlin exact mode: a scip-java index of the Gradle / Maven build (`--scip`, `CODEGRAPH_KOTLIN_SCIP_FILE`, or an
  opted-in `scip-java index` run with `CODEGRAPH_KOTLIN_SCIP=1` through the native runner cache) replaces the
  name-based call edges with compiler-resolved ones on the syntax layer's ids; `cg coverage` reports which mode ran
  and why (no build file, no JDK, scip-java missing, not opted in, run failed), index stats carry exact-vs-heuristic
  precision / recall. More Kotlin facts: Spring Data repositories and Exposed tables as `READS_TABLE` /
  `WRITES_TABLE`, `SecurityFilterChain` URL rules as route guards, typed `composable<Route>(...) { }` and
  Navigation 3 `entry<Key> { }` pages, Ktor type-safe resources `get<Res> { }`, Ktor client builder blocks
  (`client.get { url(...) }`, `client.request { method = ... }`), Retrofit base URLs per interface and from
  `buildConfigField`.
- Desktop process boundaries on the bridge endpoint model: Electron IPC (`endpoint:electron-ipc:<channel>`,
  `ipcRenderer.invoke` / `send`, `webContents.send` → `ipcMain.handle` / `on`, `ipcRenderer.on`; enum and `const`
  channels, wrappers named after the Electron objects, union-typed channels), the context bridge
  (`endpoint:electron-preload:<key>#<member>`, `window.<key>.<member>()` → `contextBridge.exposeInMainWorld`) and
  Tauri commands (`endpoint:tauri:<command>`, `invoke('cmd')` → `#[tauri::command]`, check `unregistered` for a
  command missing from `generate_handler!`, plugin commands `plugin:x|cmd`). Module nodes carry the process role
  (main, preload, renderer; webview, core); `cg bridges --protocol electron-ipc | electron-preload | tauri`. A Tauri
  app without a root `Cargo.toml` has its `src-tauri` crate indexed. Swift `canImport(...)` / `targetEnvironment(...)`
  are platform conditions; project targets come from `Package.swift` `platforms:` and the Kotlin Multiplatform
  `kotlin { }` block, and Tauri 2 mobile projects add android / ios
  ([#21](https://github.com/cyberchronos00/code-graph/issues/21)).

- `tests` and `reaches` follow overrides like `impact`: on a base or interface method they include the tests and the
  dependents of its overrides, marked `via override` (`via_override` in JSON and MCP). `Sub.method` for a method a
  class inherits without redefining it resolves through its ancestors to the inherited definition (`B.run ->
  inherited from Base.run`), following only the overrides below `Sub`. TypeScript classes get EXTENDS / IMPLEMENTS
  and OVERRIDDEN_BY / IMPLEMENTED_BY edges, so the override relation works for them too
  ([#53](https://github.com/cyberchronos00/code-graph/issues/53)).

- Web / native bridges: Capacitor plugin calls (`registerPlugin`, `Plugins.X`, `@capacitor/*` package exports,
  `nativePromise`), React Native / Expo native module calls (`NativeModules`, `TurboModuleRegistry`,
  `requireNativeModule`) and Flutter method / event channel calls link through a shared
  `endpoint:<protocol>:<module>#<method>` node (SENDS_TO / RECEIVED_BY, the protocol endpoint model of #31) to their
  Kotlin, Java, Swift and Objective-C receivers per platform (`@PluginMethod`, `CAPPluginMethod` / `CAP_PLUGIN`,
  `@ReactMethod`, `RCT_EXPORT_METHOD` / `RCT_EXTERN_METHOD`, Expo `Function`, `call.method` handlers). `cg bridges` /
  MCP `bridges` list methods missing on a platform, without a receiver, without a sender or implemented outside the
  repo; `impact`, `downstream`, `tests` and `--platform` cross the bridge, and Kotlin / Swift / Java `Class.method`
  specs resolve. Local `file:` / workspace packages resolve without `node_modules`, and platform regions understand
  guard clauses (`if (Platform.OS !== 'ios') return`) and JS without semicolons
  ([#20](https://github.com/cyberchronos00/code-graph/issues/20)).

### Fixed

- `cg coverage` no longer tells you to install Node.js when the TypeScript plugin did not run because the indexed
  root is not a TypeScript project (no tsconfig.json / jsconfig.json, nothing in package.json): it names that reason
  and the directories holding a tsconfig.json to index instead; a run that found no source files points at the
  tsconfig `include` / `files`. The install hint stays for a skipped plugin (Node.js or the extractor missing).

## [0.6.0] - 2026-10-03

### Added

- `.cg.yaml` `apps` for monorepos: one `cg index <root>` indexes each app (`<db>.<app>.db`) and links each frontend /
  backend pair (`<db>.<frontend>+<backend>.db`, `links` per frontend, default every backend), with the same graphs
  as indexing and linking the apps one by one; `--no-apps` indexes the root as one project. `.cg.yaml` `include`
  indexes directories a built-in skip leaves out (a skipped directory name such as `build/` or
  `node_modules/@acme/sdk`, generated files). The TypeScript and Dart extractors take their directory skip lists from
  the presets with the index config instead of built-in copies, so `skip_dirs.keep` (also for hidden directories)
  and `include` reach them. `cg config show` lists `include`, the apps and their link pairs
  ([#17](https://github.com/cyberchronos00/code-graph/issues/17)).
- FastAPI / Starlette and Flask routes: app, router and blueprint objects, `include_router` / `mount` /
  `register_blueprint` prefix chains across files (prefixes from constants and settings attributes), verb and `route`
  decorators, `add_api_route` / `add_url_rule` (incl. `MethodView.as_view()`), Starlette route lists, websockets and
  path parameters become route nodes with `ROUTES_TO` to the handler. `Depends()` / `Security()` dependencies and
  Flask view decorators are the route's access (`cg routes --unguarded`). `TestClient(app)` / `app.test_client()`
  requests link to these routes (also through `url_for()` / `url_path_for()` names and f-string settings prefixes),
  so `cg tests <handler>` lists them, and their route decorators are no longer `python_decorator_routes` blind spots
  ([#16](https://github.com/cyberchronos00/code-graph/issues/16)).

### Fixed

- Python: a module named `tests.py` that application code imports and that defines no test case is application code,
  so its calls count as callers in `impact` and its functions are no longer test code. A Django app's `tests.py` with
  test cases stays test code ([#49](https://github.com/cyberchronos00/code-graph/issues/49)).
- Python: calls on the items of a list of instances are followed through longer chains: a copy of a module-level
  list, filtered in a setup helper, returned in a dict and filtered again before the loop (`for fw in fws:
  fw.contribute()`) now gets `CALLS` (via collection) to each item's method, so `impact` and `tests` on the base
  method and its overrides find the loop ([#50](https://github.com/cyberchronos00/code-graph/issues/50)).
- Python files that use Python 3.14's unparenthesized `except A, B:` are parsed on older interpreters too (re-parsed
  with the parentheses added) instead of counting as parse failures
  ([#16](https://github.com/cyberchronos00/code-graph/issues/16)).
- Rust / C / C++: processes indexing the same project at the same time all get the exact layer. One rust-analyzer /
  scip-clang run per cache key (a per-key lock; the other processes wait and read the cached SCIP file), private
  temporary output files and an atomically written rust-analyzer config. Before, all but one concurrent run could fall
  back to the heuristic layer. `cg coverage` names the reason when an installed exact indexer fails
  ([#24](https://github.com/cyberchronos00/code-graph/issues/24)).
- Query specs accept `file#name` for TypeScript / JavaScript / Vue symbols (`src/app.ts#listOrders`,
  `app.ts#listOrders`, `src/svc.ts#OrderService.create`), with the file part matched exactly or as a path suffix, in
  every query that resolves specs (`impact`, `tests`, `reaches`, `downstream`, `path`, the MCP tools)
  ([#28](https://github.com/cyberchronos00/code-graph/issues/28)).
- `cg index` stats: `generated.files` counts every file the classifier labelled, the same number `cg coverage`
  lists, with `by_language`, `by_reason` and `by_kind`. The old count (files whose nodes the final pass removed) is
  `files_with_dropped_nodes` (`files_with_nodes` with `--include-generated`)
  ([#27](https://github.com/cyberchronos00/code-graph/issues/27)).
- `impact` keeps the override relation apart from the callers: a base method is listed as `overrides:` instead of
  as a caller of its override, and `impact` on an abstract or base method lists the code that calls its overrides
  (`via override`). The MCP structured content carries the relation as `overrides`
  ([#26](https://github.com/cyberchronos00/code-graph/issues/26)).

## [0.5.0] - 2026-10-02

### Added

- Swift support (heuristic tree-sitter layer, `pip install tree-sitter-swift`, no Xcode needed): classes, structs,
  enums, actors, protocols and extensions, functions and methods with name-based call resolution; Vapor routes with
  `grouped` / `group` prefixes, middleware guards and `RouteCollection` handlers; URLSession and Alamofire endpoints
  for `cg link`; SwiftUI (`NavigationLink`, `.navigationDestination`, `.sheet`, `TabView`, `WindowGroup`) and UIKit
  navigation as pages; `@main`, app-delegate, view-controller and background-task entry points; XCTest tests;
  `#if os(...)` blocks as platform conditions. `cg coverage` reports Swift as heuristic. New sample
  `examples/bookstore-ios` links to the Django sample
  ([#10](https://github.com/cyberchronos00/code-graph/issues/10)).
- Kotlin support (heuristic tree-sitter layer, `pip install tree-sitter-kotlin`): classes, objects, interfaces,
  top-level / extension functions and methods with name-based call resolution; Ktor (`routing` / `route` /
  `authenticate`) and Spring (`@RestController`, `@GetMapping` ..., `@PreAuthorize` / `@Secured`) routes and guards,
  `@Scheduled` and message listeners; Retrofit, Ktor client and OkHttp endpoints for `cg link`; Compose Navigation
  pages and `navigate(...)`; AndroidManifest components and deep links, WorkManager workers; KMP source sets as platform
  conditions and `expect` → `actual`. `cg coverage` reports Kotlin as heuristic. New sample `examples/bookstore-android`
  links to the Django sample.
- Framework presets and a fuller project config: each detected language and framework applies a curated preset
  (auth and secret guards for Laravel, Django, DRF, django-ninja, NestJS, Next.js, Express-style servers and Nuxt;
  shared skip lists used by every plugin and the coverage scan), recorded in the index stats; `.cg.yaml` adds
  `exclude`, `skip_dirs`, `frameworks`, `auth` / `secret` patterns, `gates`, `plans` and `viz.presets`; `cg config
  show|validate` lists every effective value with its source; `routes` names the rule behind each auth guard; starter
  queries derived from the graph (`cg starters`, MCP `starters`, the visual view's preset menu)
  ([#6](https://github.com/cyberchronos00/code-graph/issues/6)).
- Generated, copied and vendored files are detected and kept out of the graph by default: `.gitattributes`
  `linguist-generated` / `linguist-vendored`, Capacitor `webDir` copies under `android/` and `ios/` (each mapped to
  its source file), Cordova `platforms/*/www`, `.openapi-generator/FILES`, `.nuxt` / `.next` / `.svelte-kit` build
  output, Flutter plugin registrants and `ephemeral/`, `*.g.dart` / `*.pb.go` / `*_pb2.py`-style names and "generated
  by ... do not edit" header banners; `cg coverage` lists them by reason, `.cg.yaml` `generated.paths` / `vendored` /
  `keep` adjust the rules, and `--include-generated` indexes them labelled `attrs.generated` with `COPY_OF` edges from
  copies to their sources, shown as "(generated)" / "(copy of ...)" in `impact`
  ([#8](https://github.com/cyberchronos00/code-graph/issues/8)).
- Platform-specific code: symbols and references under Rust `#[cfg]` / `cfg!`, C / C++ `#if` platform macros and
  `win/` / `unix/` paths, Dart `Platform.isX` / `kIsWeb` / conditional imports and React Native `Platform.OS` /
  `Platform.select` / `.ios.ts` files carry the targets they are built for; variants are linked to each other;
  `--platform TARGET` on `reaches`, `impact`, `downstream`, `path`, `routes` and `search` (MCP `platform`, with the
  filter and the unevaluated conditions in every reply); `cg platforms [divergence]` and MCP `platforms` /
  `platform_divergence` list targets, variants that leave a target uncovered, API differences and references to
  code not built on a target; per-target coverage; `.cg.yaml` `platforms`
  ([#7](https://github.com/cyberchronos00/code-graph/issues/7)).

### Changed

- Coverage counts no longer include generated and copied files, and the `book.g.dart` nodes of `bookstore-flutter`
  are excluded by default (90 / 171 → 87 / 164 nodes / edges)
  ([#8](https://github.com/cyberchronos00/code-graph/issues/8)).
- Rust exact mode adds calls into items gated for another target (`via: cfg-inactive`), and a `#[cfg]` on a match
  arm gates the whole arm; C / C++ heuristic calls to a function defined once per `#if` branch link every definition;
  React Native imports resolve through the platform suffixes
  ([#7](https://github.com/cyberchronos00/code-graph/issues/7)).

### Fixed

- Starter queries and `cg routes --writes` stay fast on large connected graphs: the route report walks the graph
  once for all write targets (a single multi-target traversal limited to what the routes reach) instead of one
  recursive query per table, with the same output. saleor: starters 57.5 s → 0.4 s, index 124.4 s → 68.3 s. The starters
  keep to their 20 s budget: one that does not finish in time is left out and listed in `starters_skipped`
  ([#25](https://github.com/cyberchronos00/code-graph/issues/25)).
- The test suite skips the tests that index PHP code when the PHP extractor's Composer dependencies are not
  installed (as it already did for the TypeScript extractor), so a fresh checkout reports skips instead of failures
  ([#10](https://github.com/cyberchronos00/code-graph/issues/10)).
- Python calls through a collection follow copies and helper-built collections: elements of `copy.copy()` /
  `copy.deepcopy()` / `.copy()`, of the value a project function returns and of a constant key of a returned dict
  or tuple (`plan = setup(); for p in plan["plugins"]: p.index()`) keep their types, so `impact` and `tests` reach the
  callers again when a codebase makes fresh copies of a plugin list
  ([#9](https://github.com/cyberchronos00/code-graph/issues/9)).
- Routers, apps and controllers built inside TypeScript test files (`*.spec.ts`, `*.test.ts`, `test/`,
  `__tests__/`) no longer become application routes for the Express / Koa / Fastify / Hono, NestJS and Next.js
  layers; the files stay indexed as tests (immich `server/`: 295 routes, all guarded, instead of 297 with 2 test
  routes) ([#19](https://github.com/cyberchronos00/code-graph/issues/19)).
- A pytest `testpaths` entry that names the application package (`testpaths = ["app"]`, as in saleor) no longer
  turns the whole package into test code: only the files pytest collects there, `conftest.py` and `tests/`
  directories are tests, so `impact`, `reaches` and the starter queries work on such projects again
  ([#18](https://github.com/cyberchronos00/code-graph/issues/18)).
- Indexing several projects in one process (the MCP `index` tool called again, scripts) gives the same graph as a
  fresh run: every run uses its own plugin instances, so the PHP gate predicates of one project no longer land in the
  next project's graph, and the Express route-key and Rust trait-method caches are rebuilt per project
  ([#9](https://github.com/cyberchronos00/code-graph/issues/9)).

## [0.4.0] - 2026-10-02

### Added

- Completeness reporting: `cg coverage` shows discovered vs indexed files per language and why the rest were not
  indexed (`parse_failed`, `skipped_oversize`, `unmapped`, `excluded`), lists source types no plugin reads yet, and
  `--all-files` lists every file per bucket ([#11](https://github.com/cyberchronos00/code-graph/issues/11)).
- Blind-spot detectors find route and handler registrations no plugin models (NestJS `applyDecorators` wrappers,
  dynamic Django `urlpatterns`, routes registered in loops, Python registration decorators and registries), with
  `file:line` samples ([#11](https://github.com/cyberchronos00/code-graph/issues/11)).
- `routes`, `impact`, `callers`, `reaches`, `tests_covering` and `plan_check` say when an answer may be partial, and
  every MCP reply carries a structured `completeness` object, so agents know when to fall back to normal search; new
  `callers` MCP tool ([#11](https://github.com/cyberchronos00/code-graph/issues/11)).
- Python source roots detected from the project layout (src/, lib/, packaging config, several package roots,
  namespace packages, nested projects); `.cg.yaml` `python.source_roots` and `cg index --python-root`
  ([#13](https://github.com/cyberchronos00/code-graph/issues/13)).
- `cg coverage` and the MCP `coverage` tool list Python source roots with their origin and module counts, and flag
  missing configured roots and files outside every root ([#13](https://github.com/cyberchronos00/code-graph/issues/13)).
- Python entry points and function references: `__main__` blocks, `__main__.py` and packaging entry points
  (PEP 621, Poetry, flit, setup.cfg, setup.py) as `script` entry nodes; MCP tools and click / typer / Flask CLI
  commands as entry points; functions used in dispatch tables, as callbacks or through decorators get `REFERENCES_FN`
  edges, and calls through dispatch tables resolve, so `impact` reaches them
  ([#14](https://github.com/cyberchronos00/code-graph/issues/14)).
- Python tests: pytest and unittest cases (Django / DRF TestCase included) are test nodes with their framework,
  parametrize values and marks; fixtures are followed through `conftest.py` chains, autouse, `usefixtures` and
  `pytest_plugins`; Django, DRF, FastAPI and Flask test-client requests are found and Django / DRF / django-ninja ones
  link to their routes. `cg tests` lists Python tests, the header and `cg coverage` count test cases per framework,
  and test code never counts as a caller in `impact` / `callers` / `reaches`
  ([#15](https://github.com/cyberchronos00/code-graph/issues/15)).

### Changed

- Each Python file gets one canonical module name, chosen by the project's own imports; other importable names stay
  aliases ([#13](https://github.com/cyberchronos00/code-graph/issues/13)).
- Edges made by Python test code (calls, references, collection calls) are `TEST_CALLS` / `TEST_USES`, as for PHP and
  TypeScript, so Python `CALLS` counts now cover application code only
  ([#15](https://github.com/cyberchronos00/code-graph/issues/15)).

### Fixed

- Django: DRF router route names use the queryset model as default basename and `@action(url_name=...)`, and
  `include("app.urls")` takes the included module's `app_name` as namespace, so `reverse("app:name")` lookups match
  ([#15](https://github.com/cyberchronos00/code-graph/issues/15)).
- The TypeScript, Dart and SCIP (Rust, C / C++) caches are keyed by file content instead of size and mtime, so an
  edit that keeps the file size and timestamp is always re-indexed. Caches from older versions are discarded
  automatically ([#12](https://github.com/cyberchronos00/code-graph/issues/12)).

## [0.3.0] - 2026-10-01

### Added

- Laravel broadcast channels: `Broadcast::channel` callbacks as entry points, the channel auth route, `broadcastOn()`
  channel names, and Echo / pusher-js subscriptions in the frontend linked across repos; new `channels` query and
  MCP tool.
- Tests as first-class nodes: PHPUnit, Pest, Vitest, Jest, Playwright and Cypress tests are indexed with
  non-propagating `TEST_*` edges, so they show which code they cover without counting as callers; new `tests`
  query and `tests_covering` MCP tool.
- Routes behind signature or shared-secret middleware are marked `SECRET-CHECKED` in `routes`.
- Frontend base URLs from `runtimeConfig` / env are folded into endpoint paths, so more HTTP calls link to their
  backend routes.
- `api-calls` accepts `*` globs.
- Animated preview of the visual view in the README.

### Changed

- Nuxt apps are found at the repo root, in `app/` or in `src/`, and clean checkouts without a `.nuxt/` directory
  index fully.
- `coverage` works on linked (multi-repo) graphs.

### Fixed

- A dangling symlink skips only that file instead of dropping the whole language from the index.

## [0.2.0] - 2026-10-01

### Added

- Python / Django plugin (including django-ninja, DRF, Channels and Celery) and Dart / Flutter plugin, with
  cross-repo checks of request and response fields.
- NestJS, Next.js and Express / Fastify / Koa / Hono layers, and plain JavaScript.
- Rust, C and C++ through SCIP indexers (exact mode) with a tree-sitter fallback.
- `routes` query: middleware, guards and auth per route, filterable to routes that write data without auth; it also
  names routes a stricter `min_confidence` hides.
- Per-language coverage (exact / heuristic / skipped / unsupported) via `cg coverage` and the MCP `coverage` tool;
  empty replies carry a coverage note telling agents when to fall back to normal search.
- `impact` lists external snapshot clients from the plans directory.
- Flags parameters a page sends that a request helper drops.
- Demo videos (setup, terminal, visual view, a Cursor CLI agent over MCP, and the same agent without code-graph with
  a measured comparison) and Cursor CLI setup docs.

### Changed

- A missing language toolchain no longer fails the index; that language is reported by `coverage` instead.
- `search` matches middleware and guard names, and empty results explain why.
- MCP `index` on a combined graph re-indexes every repo by default, maps a root to its repo(s), and refuses unknown
  roots and empty results.
- `plan_check` returns a compact summary; MCP replies use repo-relative paths.

### Fixed

- Malformed plan items and invalid plan YAML are reported instead of crashing.

## [0.1.0] - 2026-10-01

First open-source release.

### Added

- Deterministic code graph for Laravel (PHP) and Nuxt / Vue (TypeScript): calls with type inference, routes and
  middleware, Eloquent models, tables and columns, migrations, DB connections, config / env, commands, scheduler,
  jobs, events and listeners, Filament panels, Nuxt pages, layouts, auto-imports, components and Pinia stores. Every
  edge carries `file:line` evidence and a confidence level (`exact`, `resolved`, `heuristic`).
- `link` matches frontend HTTP calls (fetch, `$fetch`, axios) to backend routes across repos.
- CLI queries: `reaches`, `impact`, `downstream`, `path`, `writers`, `siblings`, `node`, `stats`, `api-calls`,
  `resolutions`, grouping answers into runtime, operator-only and gated callers.
- Gate scenarios for feature flags, and value facts (request keys, settings, fallback chains).
- SCIP import for other languages (experimental).
- MCP server so AI agents can ask the same questions.
- Local visual view (`serve`) and static export (`viz-export`).
- Planned-change layer: describe a change in `plans/*.yaml` and check it for completeness and conflicts, with
  verify mode, baselines and a plan overlay in the visual view.
- Fictional bookstore sample apps, an example plan, `scripts/reproduce.sh`, docs, MIT license, contributing guide
  and security policy.

[Unreleased]: https://github.com/cyberchronos00/code-graph/compare/v0.27.0...HEAD
[0.27.0]: https://github.com/cyberchronos00/code-graph/compare/v0.26.0...v0.27.0
[0.26.0]: https://github.com/cyberchronos00/code-graph/compare/v0.25.0...v0.26.0
[0.25.0]: https://github.com/cyberchronos00/code-graph/compare/v0.24.1...v0.25.0
[0.24.1]: https://github.com/cyberchronos00/code-graph/compare/v0.24.0...v0.24.1
[0.24.0]: https://github.com/cyberchronos00/code-graph/compare/v0.23.14...v0.24.0
[0.23.14]: https://github.com/cyberchronos00/code-graph/compare/v0.23.13...v0.23.14
[0.23.13]: https://github.com/cyberchronos00/code-graph/compare/v0.23.12...v0.23.13
[0.23.12]: https://github.com/cyberchronos00/code-graph/compare/v0.23.11...v0.23.12
[0.23.11]: https://github.com/cyberchronos00/code-graph/compare/v0.23.10...v0.23.11
[0.23.10]: https://github.com/cyberchronos00/code-graph/compare/v0.23.9...v0.23.10
[0.23.9]: https://github.com/cyberchronos00/code-graph/compare/v0.23.8...v0.23.9
[0.23.8]: https://github.com/cyberchronos00/code-graph/compare/v0.23.7...v0.23.8
[0.23.7]: https://github.com/cyberchronos00/code-graph/compare/v0.23.6...v0.23.7
[0.23.6]: https://github.com/cyberchronos00/code-graph/compare/v0.23.5...v0.23.6
[0.23.5]: https://github.com/cyberchronos00/code-graph/compare/v0.23.4...v0.23.5
[0.23.4]: https://github.com/cyberchronos00/code-graph/compare/v0.23.3...v0.23.4
[0.23.3]: https://github.com/cyberchronos00/code-graph/compare/v0.23.2...v0.23.3
[0.23.2]: https://github.com/cyberchronos00/code-graph/compare/v0.23.1...v0.23.2
[0.23.1]: https://github.com/cyberchronos00/code-graph/compare/v0.23.0...v0.23.1
[0.23.0]: https://github.com/cyberchronos00/code-graph/compare/v0.22.0...v0.23.0
[0.22.0]: https://github.com/cyberchronos00/code-graph/compare/v0.21.2...v0.22.0
[0.21.2]: https://github.com/cyberchronos00/code-graph/compare/v0.21.1...v0.21.2
[0.21.1]: https://github.com/cyberchronos00/code-graph/compare/v0.21.0...v0.21.1
[0.21.0]: https://github.com/cyberchronos00/code-graph/compare/v0.20.0...v0.21.0
[0.20.0]: https://github.com/cyberchronos00/code-graph/compare/v0.19.1...v0.20.0
[0.19.1]: https://github.com/cyberchronos00/code-graph/compare/v0.19.0...v0.19.1
[0.19.0]: https://github.com/cyberchronos00/code-graph/compare/v0.18.0...v0.19.0
[0.18.0]: https://github.com/cyberchronos00/code-graph/compare/v0.17.0...v0.18.0
[0.17.0]: https://github.com/cyberchronos00/code-graph/compare/v0.16.0...v0.17.0
[0.16.0]: https://github.com/cyberchronos00/code-graph/compare/v0.15.0...v0.16.0
[0.15.0]: https://github.com/cyberchronos00/code-graph/compare/v0.14.0...v0.15.0
[0.14.0]: https://github.com/cyberchronos00/code-graph/compare/v0.13.0...v0.14.0
[0.13.0]: https://github.com/cyberchronos00/code-graph/compare/v0.12.0...v0.13.0
[0.12.0]: https://github.com/cyberchronos00/code-graph/compare/v0.11.0...v0.12.0
[0.11.0]: https://github.com/cyberchronos00/code-graph/compare/v0.10.1...v0.11.0
[0.10.1]: https://github.com/cyberchronos00/code-graph/compare/v0.10.0...v0.10.1
[0.10.0]: https://github.com/cyberchronos00/code-graph/compare/v0.9.0...v0.10.0
[0.9.0]: https://github.com/cyberchronos00/code-graph/compare/v0.8.2...v0.9.0
[0.8.2]: https://github.com/cyberchronos00/code-graph/compare/v0.8.1...v0.8.2
[0.8.1]: https://github.com/cyberchronos00/code-graph/compare/v0.8.0...v0.8.1
[0.8.0]: https://github.com/cyberchronos00/code-graph/compare/v0.7.1...v0.8.0
[0.7.1]: https://github.com/cyberchronos00/code-graph/compare/v0.7.0...v0.7.1
[0.7.0]: https://github.com/cyberchronos00/code-graph/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/cyberchronos00/code-graph/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/cyberchronos00/code-graph/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/cyberchronos00/code-graph/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/cyberchronos00/code-graph/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/cyberchronos00/code-graph/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/cyberchronos00/code-graph/releases/tag/v0.1.0
