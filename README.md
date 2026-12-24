<div align="center">

# code-graph

**See everything a change affects before you make it: a local, deterministic dependency graph of routes, calls, tables and config, with `file:line` evidence for every hop.**

cg is a Python package on PyPI: `pip install cg-code-graph` (or `pipx install cg-code-graph`, or `uv tool install cg-code-graph`). It is not a Rust crate. `cargo install cg-code-graph` does not apply.

For you and your AI agent (CLI + MCP). No LLM in the graph.

<!-- mcp-name: io.github.cyberchronos00/cg-code-graph -->

[![PyPI](https://img.shields.io/pypi/v/cg-code-graph)](https://pypi.org/project/cg-code-graph/) [![Downloads](https://img.shields.io/pepy/dt/cg-code-graph)](https://pepy.tech/project/cg-code-graph) [![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB)](https://pypi.org/project/cg-code-graph/) [![License: MIT](https://img.shields.io/badge/license-MIT-blue)](https://github.com/cyberchronos00/code-graph/blob/main/LICENSE) [![Docs](https://img.shields.io/badge/docs-code--graph-93b600)](https://code-graph.cyberchronos00.workers.dev/)

[Docs](https://code-graph.cyberchronos00.workers.dev/) · [Quick start](https://code-graph.cyberchronos00.workers.dev/docs/quickstart) · [CLI](https://code-graph.cyberchronos00.workers.dev/docs/cli) · [MCP](https://code-graph.cyberchronos00.workers.dev/docs/mcp) · [Changelog](https://github.com/cyberchronos00/code-graph/blob/main/CHANGELOG.md)

[![cg visual view: the graph around the warehouse connection, a selected node with its evidence paths and source, then the planned-change overlay for the preorders plan](https://raw.githubusercontent.com/cyberchronos00/code-graph/main/docs/media/cg-view-preview.gif)](https://github.com/cyberchronos00/code-graph/blob/main/docs/media/cg-view-demo.mp4)

</div>

## Quick start

```bash
pipx install cg-code-graph          # Python package. Not a Rust crate (cargo install does not apply).
cg index . --db out/graph.db        # prints starter queries for your repo
cg install --yes --project          # non-interactive MCP register; --host cursor|claude|codex|vscode|…
cg rules                            # short AGENTS.md snippet: start with brief, finish with check
cg reaches table:orders --db out/graph.db   # any table, connection or config key
```

Try it on a bundled sample, link a frontend to a backend, or connect an agent over MCP: [Quick start guide](https://code-graph.cyberchronos00.workers.dev/docs/quickstart). Other install options (install.sh, Windows, exact-mode toolchains): [Install](https://code-graph.cyberchronos00.workers.dev/docs/install). A clean cloud or CI image: [Cloud agent bootstrap](https://code-graph.cyberchronos00.workers.dev/docs/cloud-agents). Restore a prebuilt graph with `cg fetch --refresh --fallback-index`.

`cg reaches table:store_books` on the bundled Django sample:

```text
dependents: 18 nodes  (code: 6, entry points: 9, other: 3)
== RUNTIME (reached from http_route / ... / queue_job / listener): 5 functions/methods
    catalog.api.create_book  depth=1 conf=resolved  http_route(1)
        path: function:catalog.api.create_book
          -WRITES_TABLE[resolved @ catalog/api.py:27]-> table:store_books
    catalog.signals.review_saved  depth=3 conf=resolved  listener(1)
        path: function:catalog.signals.review_saved
          -DISPATCHES[exact @ catalog/signals.py:12]-> job:catalog.tasks.recompute_rating
          -HANDLED_BY[exact @ catalog/tasks.py:13]-> function:catalog.tasks.recompute_rating
          -READS_TABLE[resolved @ catalog/tasks.py:14]-> table:store_books
```

[![Terminal demo: cg indexes the bundled Laravel and Nuxt sample apps, links them, then runs reaches, path, impact and plan check](https://raw.githubusercontent.com/cyberchronos00/code-graph/main/docs/media/cg-terminal-demo.gif)](https://github.com/cyberchronos00/code-graph/blob/main/docs/media/cg-terminal-demo.mp4)

## Supported languages

| Language | Frameworks and facts | Calls | Docs |
|---|---|---|---|
| ![Python](https://img.shields.io/badge/Python-3776AB?logo=python&logoColor=white) | Django (+ DRF, django-ninja), FastAPI / Starlette, Flask, Celery | exact (stdlib `ast`) | [Python](https://code-graph.cyberchronos00.workers.dev/docs/python) |
| ![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?logo=typescript&logoColor=white) ![JavaScript](https://img.shields.io/badge/JavaScript-F7DF1E?logo=javascript&logoColor=black) | Nuxt / Vue, NestJS, Next.js, Astro, Angular, Svelte / SvelteKit, Express, Fastify, Koa, Hono, Elysia, React Router / Remix | exact (TypeScript compiler API) | [TS frameworks](https://code-graph.cyberchronos00.workers.dev/docs/ts-frameworks) |
| ![PHP](https://img.shields.io/badge/PHP-777BB4?logo=php&logoColor=white) | Laravel (routes, route attributes, middleware, queues, broadcasting, outbound HTTP) | exact (nikic/php-parser; needs PHP 8.2+) | [PHP](https://code-graph.cyberchronos00.workers.dev/docs/php) |
| ![Dart](https://img.shields.io/badge/Dart-0175C2?logo=dart&logoColor=white) | Flutter | exact (Dart analyzer; needs the Dart SDK) | [Platforms](https://code-graph.cyberchronos00.workers.dev/docs/platforms) |
| ![Kotlin](https://img.shields.io/badge/Kotlin-7F52FF?logo=kotlin&logoColor=white) | Android, Kotlin Multiplatform, Spring | heuristic; exact with scip-java (opt-in) | [Kotlin](https://code-graph.cyberchronos00.workers.dev/docs/kotlin) |
| ![Java](https://img.shields.io/badge/Java-ED8B00?logo=openjdk&logoColor=white) | Spring (routes, guards, beans, tables, clients) | heuristic; exact with scip-java (opt-in) | [Java](https://code-graph.cyberchronos00.workers.dev/docs/java) |
| ![Swift](https://img.shields.io/badge/Swift-F05138?logo=swift&logoColor=white) | iOS / SwiftPM | heuristic; exact with the Swift index store (opt-in) | [Swift](https://code-graph.cyberchronos00.workers.dev/docs/swift) |
| Objective-C | iOS / macOS `.m` / `.mm` | heuristic (regex methods and calls) | [Objective-C](https://code-graph.cyberchronos00.workers.dev/docs/objc) |
| ![Rust](https://img.shields.io/badge/Rust-000000?logo=rust&logoColor=white) ![C](https://img.shields.io/badge/C-A8B9CC?logo=c&logoColor=black) ![C++](https://img.shields.io/badge/C++-00599C?logo=cplusplus&logoColor=white) | crates / modules, entry points, FFI, `#[cfg]` / `#if` gates | heuristic; exact with rust-analyzer / scip-clang | [Rust, C and C++](https://code-graph.cyberchronos00.workers.dev/docs/native) |
| ![Go](https://img.shields.io/badge/Go-00ADD8?logo=go&logoColor=white) | net/http, Gin, Echo, Chi (routes, guards, GORM / sqlc tables, cobra / cron, httptest) | heuristic; exact with scip-go | [Go](https://code-graph.cyberchronos00.workers.dev/docs/go) |
| ![C#](https://img.shields.io/badge/C%23-512BD4?logo=csharp&logoColor=white) | ASP.NET Core (controllers, minimal APIs, guards, DI, EF Core, hosted services, HttpClient / Refit, xUnit / NUnit / MSTest) | heuristic; exact with scip-dotnet (opt-in) | [C#](https://code-graph.cyberchronos00.workers.dev/docs/csharp) |
| Native binaries | PE / DLL import and export tables, source → OS library edges, DFIR category queries | PE stdlib parser (`pefile` optional); ELF / Mach-O with optional `lief` | [Native binaries](https://code-graph.cyberchronos00.workers.dev/docs/native-binaries) |

Go web facts (net/http, Gin, Echo, Chi) are in [Go](https://code-graph.cyberchronos00.workers.dev/docs/go). ASP.NET Core facts are in [C#](https://code-graph.cyberchronos00.workers.dev/docs/csharp). Other languages: import a SCIP index with `cg index --scip FILE`. Run `cg doctor` to see exact / heuristic per language on your machine.

## What you get

- `reaches`, `impact`, `path`: every caller, route, job and page that reaches a table, config key or method.
- `cg affected --base main`: the tests and entry points a change reaches (`--quiet` feeds your test runner).
- `cg tests-for --diff`: covering tests for the working tree (or `--since SHA` / `--symbol` / `--file`), with match reasons, runner-ready commands (`pytest`, Vitest / Jest, `go test`, Cargo, PHPUnit, Gradle, Swift, Flutter) and production symbols no test reaches.
- `cg pack <target> --budget 4000`: one token-budgeted context slice for a symbol, `--file` or `--diff` — definition, 1-hop signatures, covering tests, and existing primitives in the same area — with coverage confidence (exact vs heuristic, graph freshness).
- `cg onboard --budget 1200`: a compact architectural map of the indexed repo (stack, modules, entrypoints, hubs, tests) for an unfamiliar checkout or an environment snapshot (`--format markdown|json`, `--output PATH`).
- `cg primitives`: ranked shared helpers, wrappers, UI components, stores and base classes by fan-in (`--path`, `--kind`, `--category`, `--query`, `--min-callers`). Use it before writing a new abstraction.
- `cg overlap branchA branchB [--base main]`: symbol-level overlap across git branches. Reports direct collisions (same function / class / route / type), 1-hop caller / callee / contract overlaps, and benign same-file edits on unrelated symbols, plus a recommended merge order. `--all` / `--pattern` discover local branches.
- `cg verify --issue 42 --md`: checks the issue's `cg-plan` block against the PR (done / missing / untested / violated per item, tests, scope creep); `--draft` proposes a block.
- `cg branches Status`: every `switch` / `when` / `match` site over an enum, sealed type or discriminated union, with explicit cases, missing cases, and whether a `default` / `else` / `_` catch-all is present (`--catch-all-only`).
- Localization keys: JSON / YAML bundles, Android `strings.xml`, Apple `.strings` / `.xcstrings`, Flutter `.arb`, and Laravel `lang` files are `i18n:<key>` nodes. Literal lookups (`t('key')`, `R.string.key`, `NSLocalizedString`, `__('key')`, …) are `USES_I18N`. `cg search` / `impact` / `cg pack` list them; missing and orphaned keys show on the node. `cg check --diff` flags a new reference to a missing key and a removed key that code still uses.
- `cg check`: one pre-PR pass/fail gate (exit 0 / 1 / 2) over the overlay and the diff: what changed, which symbols / routes / contracts it affects, and new findings versus `[already on base]`. Default gate fails only on new findings; `--all` includes pre-existing ones. `--json` is structured pass/fail. `cg check --diff` / `--since SHA` run a structural diff gate (unupdated callers, dangling exports, contract drift, new cycles, `.cg.yaml` boundaries, untested changes, new enum cases hitting a catch-all, missing or removed i18n keys) with `--fail-on` and `--format text|json|sarif`.
- `cg rules`: write a short `AGENTS.md` / `CLAUDE.md` / `.cursor/rules/code-graph.mdc` snippet so agents start with `cg brief` and finish with `cg check`. Re-runs replace only the marked block.
- Keep the index fresh: `cg status --db out/graph.db` reports whether the graph matches git HEAD and the working tree. `cg index . --db out/graph.db --incremental` re-extracts only changed files. Query commands take `--auto-refresh`. Opt-in `cg hooks install --db out/graph.db` refreshes in the background after commit, checkout and merge; `cg hooks install --with-check` also runs `cg check` before push. `cg watch . --db out/graph.db` re-indexes on save. See [CLI](docs/cli.md#status).
- Prebuilt graphs for cloud agents and CI: `cg pack --db out/graph.db` writes a checksummed bundle; `cg fetch --refresh --fallback-index` restores it (path, URL, or GitHub artifact) and catches up to `HEAD`. See [Cloud agents](docs/cloud-agents.md#prebuilt-graph).
- `cg diff-impact origin/main HEAD`: the review scope of a diff from a prebuilt graph: changed symbols, their callers, callees and tests, one `path:line` per hit.
- `cg stale --older-than 6m`: the oldest code by last real change, labelled likely stable, likely left behind or likely unused ([stale](docs/stale.md)).
- Across repos: `cg link` matches client HTTP calls (frontends and Laravel / Guzzle backends) to server routes, and checks request keys (Laravel FormRequest, Elysia schemas, Nuxt / TypeScript bodies).
- Route guards: `cg routes --writes --unguarded` lists routes that write with no auth guard. Laravel checks inside the action count as inline guards unless `--strict`.
- Security views: `cg surface` lists the inbound / outbound attack surface and findings (hardcoded credentials, plaintext protocols, unverified webhooks, unguarded handlers, listeners on all interfaces, disabled TLS / SSH verification, plaintext gRPC, exposed IPC, outbound URLs built from request input) as text, JSON or SARIF, with `--fail-on` for CI.
- Live web targets (authorized testing only): `cg sourcemaps` rebuilds sources from JS bundles and source maps; `cg import-traffic` reads a Burp / ZAP / Caido export (never sends traffic); `cg observed-routes` links observed routes to frontend call sites; `cg client-flows` lists DOM XSS, open redirect, and tainted fetch paths. Minified-only coverage is marked `attrs.minified`. See [Live web targets](docs/live-web-targets.md).
- MCP server (`cg-mcp`) so agents query the graph instead of grepping. One server can serve many graphs (`graphs` plus an optional `graph` argument); a single `--db` stays one graph. See [MCP](https://code-graph.cyberchronos00.workers.dev/docs/mcp).
- Visual view (`cg serve`) and plan checks (`cg plan check`) for planned changes.

## Docs

[Install](https://code-graph.cyberchronos00.workers.dev/docs/install) · [Quick start](https://code-graph.cyberchronos00.workers.dev/docs/quickstart) · [CLI](https://code-graph.cyberchronos00.workers.dev/docs/cli) · [MCP](https://code-graph.cyberchronos00.workers.dev/docs/mcp) · [Configuration](https://code-graph.cyberchronos00.workers.dev/docs/configuration) · [Architecture](https://code-graph.cyberchronos00.workers.dev/docs/architecture) · [Limitations](https://code-graph.cyberchronos00.workers.dev/docs/limitations)

[Changelog](https://github.com/cyberchronos00/code-graph/blob/main/CHANGELOG.md) · [Contributing](https://github.com/cyberchronos00/code-graph/blob/main/CONTRIBUTING.md) · [Security](https://github.com/cyberchronos00/code-graph/blob/main/SECURITY.md) · MIT [License](https://github.com/cyberchronos00/code-graph/blob/main/LICENSE)

More recordings: [docs/media](https://github.com/cyberchronos00/code-graph/tree/main/docs/media).
