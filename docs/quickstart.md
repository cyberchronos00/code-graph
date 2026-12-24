# Quick start

Install cg, index a sample, ask five questions, and connect an agent.

## Before you start

- Python 3.11 or newer (`python3 --version`)
- `git`
- `uv` or `pipx` (recommended). `pip` works inside a virtual environment.

Other install options: [Install](install.md). A clean cloud or CI image: [Cloud agents](cloud-agents.md).

## 1. Install

```bash
pipx install cg-code-graph
# or: uv tool install cg-code-graph
cg --version
cg doctor
```

`cg --version` should print `cg 0.52.0` (or a newer release). `cg doctor` shows which languages index exact or heuristic on this machine. A heuristic row is not a broken install.

## 2. Index a sample

The Django sample needs nothing but Python.

```bash
git clone https://github.com/cyberchronos00/code-graph.git && cd code-graph
cg index examples/bookstore-django --name bookstore-django --db out/api.db
```

Stdout is stats JSON (nodes/edges, plus `starters`: queries that resolve in this graph). Stderr ends with coverage. `out/` is created for you. For your own repo: `cg index . --db out/graph.db`.

```text
coverage: python 32 exact
  frameworks: django, django-ninja, djangorestframework | presets: common, python, django, django-ninja, djangorestframework | config: no .cg.yaml
```

A supported language that could not be indexed (PHP without `php` / Composer / `cg setup php`, TypeScript without Node) prints `cg index: WARNING: php 1515 files not indexed: …; fix: …` and is listed under `incomplete` in the stats JSON. When those files are at least half of the supported source files, `cg index` also prints `cg index: ERROR: incomplete graph` and exits 3, so a script that checks the exit status does not accept a near-empty graph. The graph is still written. `--allow-incomplete` keeps exit status 0.

## 3. Ask questions

Each edge is labelled `exact` (syntax is certain), `resolved` (a type or name was looked up), or `heuristic` (a best-effort guess). An **entry point** is a place the outside world starts the program (an HTTP route, a job, a CLI command). A **guard** is an auth or permission check on a route. **MCP** is the protocol agents use to call cg as a tool server.

### What reaches a table

```bash
cg reaches table:store_books --db out/api.db
```

```text
targets:
  table:store_books -> 1 node(s): table:store_books
dependents: 25 nodes  (code: 7, entry points: 10, other: 8) min_confidence=heuristic

== RUNTIME (reached from http_route / websocket / scheduled / queue_job / listener / main / ffi_export / app_intent / widget / live_activity / message_handler / channel_auth / llm_tool): 6 functions/methods
  [catalog]
    catalog.api.create_book  depth=1 conf=resolved  http_route(1)
        path: function:catalog.api.create_book
          -WRITES_TABLE[resolved @ catalog/api.py:27]-> table:store_books
    catalog.signals.review_saved  depth=3 conf=resolved  listener(1)
        path: function:catalog.signals.review_saved
          -DISPATCHES[exact @ catalog/signals.py:12]-> job:catalog.tasks.recompute_rating
          -HANDLED_BY[exact @ catalog/tasks.py:13]-> function:catalog.tasks.recompute_rating
          -READS_COLUMN[resolved @ catalog/tasks.py:14]-> column:store_books.id
```

### Who writes it

```bash
cg writers store_books --db out/api.db
```

```text
[catalog] catalog.admin.BookAdmin  WRITES_TABLE table:store_books  @catalog/admin.py:6 (resolved)  entries: admin_panel
[catalog] catalog.api.create_book  WRITES_TABLE table:store_books  @catalog/api.py:27 (resolved)  entries: http_route
[catalog/management/commands] catalog.management.commands.import_books.Command.handle  WRITES_TABLE table:store_books  @catalog/management/commands/import_books.py:18 (resolved)  entries: management_command
...
7 write edges, 4 writers
```

### Unguarded routes that write

```bash
cg routes --writes --unguarded --db out/api.db
```

```text
routes reaching a write (any table): 2 of 19 routes | filter: no auth guard -> 1
POST /api/books/  @catalog/api.py:25  NO AUTH
    guards: (none)
    writes store_books via catalog.api.create_book conf=resolved  ROUTES_TO@api.py:25 → WRITES_TABLE@api.py:27~r → table:store_books
```

### Impact of a change, and its source

```bash
cg impact catalog.api.create_book --db out/api.db
cg snippet catalog.api.create_book --db out/api.db
```

```text
callers (transitive): 0
entry points: 1
  http_route       POST /api/books/  conf=exact
        path: route:POST /api/books/
          -ROUTES_TO[exact @ catalog/api.py:25]-> function:catalog.api.create_book
```

```text
catalog/api.py:26-28
26| def create_book(request, payload: BookIn):
27|     book = Book.objects.create(**payload.dict())
28|     return 201, book
```

`--min-confidence resolved` hides guesses. See [CLI reference](cli.md) and [Query targets (specs)](cli.md#query-targets-specs).

### Tests a change affects

```bash
cg affected catalog/api.py --db out/api.db
```

```text
changed: 1 file, 12 symbols
M catalog/api.py  12 symbols

tests: 3 (3 direct, 0 transitive, 0 UI, 0 changed) in 1 file
catalog/tests/test_api.py
  test_list_books [pytest] :7  direct  via route:GET /api/books/
  test_book_endpoints [pytest] :13  direct  via route:GET /api/books/{book_id}/
  test_order_needs_token [pytest] :18  direct  via route:POST /api/orders/

entry points: 6
  http_route  GET /api/books/  (catalog/api.py:15)  via route:GET /api/books/
  http_route  GET /api/books/{book_id}/  (catalog/api.py:20)  via route:GET /api/books/{book_id}/
  http_route  GET /api/books/{book_id}/availability/  (catalog/api.py:31)  via route:GET /api/books/{book_id}/availability/
  http_route  GET /api/orders/{order_id}/  (catalog/api.py:49)  via route:GET /api/orders/{order_id}/
  http_route  POST /api/books/  (catalog/api.py:25)  via route:POST /api/books/
  http_route  POST /api/orders/  (catalog/api.py:37)  via route:POST /api/orders/
```

`--base main` keeps only the affected lines. `--quiet` prints the test files. See [CLI reference](cli.md#affected).

## 4. Link a frontend and a backend

Flutter app plus Django API. Needs the Dart SDK; `cg doctor` shows `dart exact`.

```bash
cg index examples/bookstore-flutter --name bookstore-flutter --db out/app.db
cg link --backend out/api.db --frontend out/app.db \
        --backend-name bookstore-django --frontend-name bookstore-flutter --db out/graph.db
cg routes --db out/graph.db
```

Link stats: `"backend": "bookstore-django", "frontend": "bookstore-flutter", "endpoints": 7, "endpoints_matched": 6`.

```text
GET /api/books/  @bookstore-django/catalog/api.py:15  NO AUTH
    guards: (none)
    called from: BookRepository.fetchBooks (book_repository.dart) @book_repository.dart:10
```

```bash
cg reaches table:store_books --db out/graph.db
```

now also lists Flutter UI code (for example `lib/blocs/books/books_bloc.dart#BooksBloc._onLoad ... ui_page(1)`). The Laravel API and Nuxt sample (`examples/bookstore-api`, `examples/bookstore-web`; needs PHP 8.2+, Composer, Node 20+) and the Nest, Next and Express samples link the same way. Several apps: [Workspace](cli.md#workspace).

## 5. Connect an agent (MCP)

`cg install --host cursor` (or `claude`, `codex`, `vscode`, …) registers the MCP server and writes a short "use cg first" rule to `AGENTS.md` and `.cursor/rules/cg.mdc` (`--no-rules` skips that). Point the server at the Django graph from step 2. If you ran the optional Flutter link step above, you can also use `--db out/graph.db`. The key is `cg`:

```json
{"mcpServers": {"cg": {
  "command": "cg-mcp",
  "args": ["--db", "out/api.db"]}}}
```

`cg agents install --mcp` is an alternative that previews changes first, then asks before writing. It adds rules to `AGENTS.md`, `CLAUDE.md` or `.cursor/rules` and the entry to `.cursor/mcp.json`. See [MCP server](mcp.md).

## 6. See it

```bash
cg serve --db out/api.db
```

Then open http://127.0.0.1:8177/ . If you ran the optional Flutter link step above, you can also use `--db out/graph.db`.

[![cg visual view: the graph around the warehouse connection, a selected node with its evidence paths and source, then the planned-change overlay for the preorders plan](media/cg-view-preview.gif)](media/cg-view-demo.mp4)

[Visual view](viz.md).

## If something goes wrong

- `cg: command not found`: the install directory is not on PATH. Run `python -m cg_code_graph doctor` and copy the `export PATH=...` line it prints, or run `uv tool update-shell` / `pipx ensurepath` and open a new shell. Until then, `python -m cg_code_graph --version` uses the interpreter that installed cg.
- `Error: graph database not found`: run the `cg index … --db …` command from step 2 (or step 4) before querying or serving.
- A `heuristic` row in `cg doctor` is the syntax layer, not a failed install. The `fix:` line under that row is how to get exact mode.
- Incomplete index (`exit status 3`): install the missing toolchain named in the WARNING line, then re-run `cg index`.

## Next

- [Install](install.md)
- [CLI reference](cli.md)
- [MCP server](mcp.md)
- [Cloud agents](cloud-agents.md)
- [Configuration](configuration.md)
- [Python](python.md)
- [TypeScript / JavaScript frameworks](ts-frameworks.md)
- [Kotlin](kotlin.md)
- [Java](java.md)
- [Swift](swift.md)
- [Platform-specific code](platforms.md)
- [Planned changes](plans.md)
- [Known limitations](limitations.md)
