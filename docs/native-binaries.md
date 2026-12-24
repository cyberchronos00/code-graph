# Native binaries and OS libraries

What the index records past source: PE / DLL import and export tables, source code that loads those libraries, DFIR category queries, on-disk hash matching, and optional Ghidra headless. Stages 1–3 run without extra tools. See also [schema](schema.md), [CLI](cli.md) and [configuration](configuration.md).

## Stage 1 — import and export tables

`cg index` walks `.exe` `.dll` `.sys` `.ocx` `.scr` `.cpl` `.drv` `.efi` `.so` `.dylib` `.bundle` (and extensionless files whose magic is MZ, ELF or Mach-O).

| node | id | attrs |
|---|---|---|
| binary | `binary:<repo-relative path>` | `name`, `sha256`, `arch`, `timestamp`, `format` (`pe` / `elf` / `macho`), `parser`, `size` |
| imported symbol | `library:<dll>#<symbol>` | `library`, `symbol`, `external` |
| library | `library:<dll>` | `library`, `external` |
| exported symbol | `export:<path>#<symbol>` | `binary`, `symbol` |

Edges: `binary` → imported symbol is `IMPORTS`; `binary` → export is `EXPORTS`.

PE files parse with optional [`pefile`](https://pypi.org/project/pefile/) (`pip install cg-code-graph[binary]`). Without it a stdlib reader covers PE32 and PE32+ import, delay-import and export directories, so tests stay hermetic. ELF and Mach-O parse with optional [`lief`](https://pypi.org/project/lief/) (`pip install cg-code-graph[binary-lief]`). A binary cg cannot parse is skipped; the plugin stats list the path and the reason.

## Stage 2 — code → library edges

After the language plugins, a source pass links callers to `library:` nodes.

| language | what is recorded | confidence |
|---|---|---|
| C / C++ | `LoadLibrary` / `LoadLibraryA` / `LoadLibraryW` (and `Ex` variants) plus `GetProcAddress` with literal names; `#pragma comment(lib, "...")` | literal names `resolved`; a runtime-built name `heuristic` with `attrs.runtime_name` |
| C# | `[DllImport("advapi32.dll")]`, `[LibraryImport("...")]`, optional `EntryPoint` | `resolved` |
| Python | `ctypes.CDLL` / `WinDLL` / `OleDLL` / `PyDLL`, `ctypes.windll.<dll>.<fn>`, `ffi.dlopen("...")` | literal `resolved`; a non-literal argument `heuristic` |
| COM | `CoCreateInstance` with a literal CLSID, looked up in a curated CLSID → library / interface map | mapped CLSID `resolved`; unknown or runtime CLSID `heuristic` |
| Rust | `#[link(name = "...")]` and `extern "C" { fn ... }` | `resolved` when the link name is present |
| Go | `//go:cgo_import_dynamic`, `syscall.NewLazyDLL` / `LoadDLL` plus `NewProc` / `FindProc` | literal `resolved`; runtime proc name `heuristic` |

Edge kinds: `LOADS_LIBRARY` (load a library), `CALLS_LIBRARY` (named symbol), `IMPORTS` (static / P/Invoke / `#[link]` / cgo). Literal-name edges are `resolved`.

## Stage 3 — DFIR queries and on-disk matching

Curated categories: `process-injection`, `credential-access`, `persistence`, `crypto`, `anti-analysis`, `networking`.

```bash
cg dfir crypto --db out/graph.db
cg dfir process-injection --db out/graph.db --json
cg dfir all --db out/graph.db --match-dir ./samples
cg os-apis credential-access --db out/graph.db --samples ./samples
```

The reply lists each matching `library:` API, then the binaries and source paths that reach it, with the evidence chain. `--match-dir` / `--samples` hashes files under that directory and joins a graph `binary:` node when the basename and SHA-256 both match (hash-only match is accepted when the name differs). MCP tool: `dfir`.

Sample `cg dfir crypto` output on a tiny fixture (`sample.dll` importing `CryptEncrypt`, plus a Python `ctypes` caller):

```text
dfir category: crypto  (1 APIs, 4 paths)
crypto: library:advapi32.dll#CryptEncrypt
    binary binary:sample.dll  sample.dll:1
      -IMPORTS[exact @ sample.dll:1]->
    module module:app  app.py:1
      -CALLS_LIBRARY[resolved @ app.py:3]->
      -CONTAINS[exact @ app.py:2]->
    function function:app.encrypt  app.py:2
      -CALLS_LIBRARY[resolved @ app.py:3]->
    function function:app.encrypt  app.py:2
      -CONTAINS[resolved @ ?:?]->
      -LOADS_LIBRARY[resolved @ app.py:3]->
```

## Stage 4 — optional Ghidra headless

Opt-in: `cg index ROOT --db DB --ghidra` or `CG_GHIDRA=1`. `cg doctor` reports whether `analyzeHeadless` is available (`CG_GHIDRA_HOME`, `GHIDRA_HOME`, or `PATH`). `CG_GHIDRA_TIMEOUT` caps each headless run (default `180` seconds). When Ghidra runs, internal binary `CALLS` edges and resolved import names are added. When Ghidra is absent the pass records `status: skipped` and Stages 1–3 stay unchanged.

## Optional extras

```toml
binary = ["pefile>=2023.2.7"]
binary-lief = ["lief>=0.14"]
```

Neither extra is a runtime dependency. `pip install cg-code-graph` indexes PE files with the stdlib parser.
