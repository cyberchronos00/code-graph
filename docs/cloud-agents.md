# Cloud agent bootstrap

A **cloud agent** is an automated coding agent that runs on a fresh remote or CI machine, with no local checkout tools already on PATH.

A clean cloud or CI machine has no `cg` on PATH and no MCP host config. Install the Python package, fix PATH, restore or build the graph, check freshness, read `cg doctor`, then register MCP without a prompt.

cg is a Python package on PyPI named `cg-code-graph`. Other install options: [Install](install.md).

## Install

Prefer an installer that puts `cg` on PATH:

```console
uv tool install cg-code-graph
```

```console
pipx install cg-code-graph
```

With only pip:

```console
python -m pip install --user cg-code-graph
```

## PATH

pip may install `cg`, `cg-mcp` and `cg-code-graph` into a user scripts directory that is not on PATH. Do not edit shell startup files from an agent. `cg doctor` prints one `export PATH="..."` line (on Windows, `set PATH=...`) when it can see that script. Until the directory is on PATH, start cg with the interpreter that installed it:

```console
python -m cg_code_graph --version
python -m cg_code_graph doctor
```

`python -m cg_code_graph` raises `ModuleNotFoundError` on a different interpreter than the one that ran pip. Use that interpreter, or the PATH line `cg doctor` printed.

## Index or restore a graph

<a id="prebuilt-graph"></a>

A fresh runner can restore a graph that CI packed on `main`, then catch up with `cg refresh`, instead of a cold `cg index`. After the graph is in place, `cg onboard --db out/graph.db --output out/onboard.md` writes a compact orientation map that agents can read without walking the tree.

On each push to `main`, pack and upload the artifact:

```yaml
name: code-graph
on:
  push:
    branches: [main]
jobs:
  pack:
    runs-on: ubuntu-latest
    permissions:
      contents: read
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - run: pip install cg-code-graph
      - run: cg index . --db out/graph.db
      - run: cg pack --db out/graph.db -o code-graph.tar.gz
      - uses: actions/upload-artifact@v4
        with:
          name: code-graph
          path: |
            code-graph.tar.gz
            code-graph.tar.gz.sha256
```

A cloud agent environment restores it in one command. `--refresh` applies `cg refresh` so the graph matches `HEAD`. `--fallback-index` runs `cg index` when no artifact is available (first run, or `gh` missing):

```console
cg fetch --gh-repo owner/repo --artifact code-graph --db out/graph.db --refresh --fallback-index --root .
```

The same restore works from a shared cache directory or an HTTPS URL. `--auth-env NAME` reads a bearer token from that environment variable:

```console
cg fetch /mnt/cache --db out/graph.db --refresh --root .
cg fetch https://example.test/code-graph.tar.gz --auth-env CG_GRAPH_TOKEN --db out/graph.db --refresh --fallback-index
```

When no prebuilt graph is available, index the checkout:

```console
cg index . --db out/graph.db
```

Details: [CLI pack and fetch](cli.md#pack-and-fetch).

## Freshness

Indexing records the git commit in the database and in `out/.cg-head`:

```text
graph.db <full sha>
```

The same sha is written to `out/graph.db.cg-head`. Compare it with `git rev-parse HEAD`. The same value means the graph matches HEAD. A different value means the graph is stale.

`cg refresh` builds the replacement database at `<db>.refresh.tmp` and renames it onto `<db>` (`os.replace`: an atomic swap on the same filesystem). `.cg-head` is written the same way: a sibling file whose name ends in `.tmp` is renamed into place. A reader sees the previous file or the new file.

The MCP `graphs` tool reports that commit and a freshness word:

| Word | Meaning |
|---|---|
| `fresh` | Recorded commit equals git HEAD |
| `stale` | Recorded commit differs from HEAD |
| `missing` | No `.cg-head` line for this database and no commit stored in it |
| `unknown` | The stamp, the database, or git could not be read |

`unknown` is a read failure. An absent stamp is `missing`, not `unknown`.

## Doctor

`cg doctor` prints one row per language present in the project:

```text
  swift       heuristic   no Package.swift or .xcodeproj found (heuristic mode; ...)
```

`heuristic` means the tree-sitter layer indexed the files. `exact` means a compiler index ran. A heuristic Swift, Kotlin, Java, Rust or C/C++ row is expected when the toolchain or the build file is absent. The `fix:` line under that row is how to get exact mode. It does not mean the cg package failed to install. `cg doctor` also prints `Not a Rust crate` so the install stays on pip, pipx or uv.

On a CI or cloud-agent image, run the profile instead of reading every tool row:

```console
cg doctor --ci
cg doctor --ci --json
cg setup ci
```

`cg doctor --ci` classifies each language as exact, heuristic, or unavailable, says whether heuristic is the supported fallback on that image, and prints the bootstrap command for exact mode. Queries on a heuristic graph print a `coverage note:` (`Swift heuristic only`, and the same for Kotlin, Java, Rust, C / C++, Go and C#). An empty `cg search` on that graph is not proof of absence.

### Exact toolchains on a Linux image

A typical Ubuntu / Debian cloud image has Python and often Node. Swift, PHP, `scip-java`, and a working `rust-analyzer` are usually missing, so doctor stays on the heuristic (or unavailable) layer. Heuristic Swift, Kotlin, Java, Rust, C / C++, Go and C# is the supported fallback on that image. PHP, TypeScript and Dart have no heuristic layer: without the runtime those files are not indexed.

Bootstrap into user directories (no sudo for the toolchains themselves). `install.sh --with` is the same recipe when the install script is at hand.

```console
# PHP 8.2+ and Composer, then the extractor
# apt on the image, or a user-prefix PHP; Composer can live in ~/.local/bin
cg setup php

# Swift: swiftly into the user directory, then opt in
cg setup swift                          # or: install.sh --with swift
export PATH="$HOME/.local/share/swiftly/bin:$PATH"
export CG_SWIFT_INDEX=1                 # SwiftPM root Package.swift
# or: export CG_SWIFT_INDEX_STORE=/path/to/Index.noindex/DataStore

# Kotlin / Java: user-directory JDK 17+ and scip-java (coursier or the checksum-verified launchers)
cg setup kotlin                         # same path as cg setup java / install.sh --with kotlin
export CG_KOTLIN_SCIP=1                 # or CG_JAVA_SCIP=1; one scip-java run serves both

# Rust exact mode
rustup component add rust-analyzer      # or install.sh --with rust

# Go exact mode (on by default once go and scip-go are installed)
cg setup go                             # or: install.sh --with go
```

`cg setup ci` prints this recipe and the current `cg doctor --ci` classification. It does not download toolchains. `cg setup ci swift php` limits the recipe to those languages. After a bootstrap, re-run `cg doctor --ci` and re-index.

## Register MCP

**Warning:** `cg install` writes `.cursor/mcp.json` and agent rules (`AGENTS.md`, `.cursor/rules/cg.mdc`) into the repo. Preview the edit first:

```console
cg install --dry-run --project
```

Then register without a prompt:

```console
cg install --yes --project
```

`--yes` skips the confirmation prompt. When no MCP host config is present, it writes the Cursor project entry at `.cursor/mcp.json` and the agent rules. `--no-rules` skips the rules. `--dry-run` prints the edit and writes nothing. Pass `--host` for another host (`claude`, `codex`, `vscode`, and the others `cg install --help` lists).

The CLI works without `cg install`. Query with `cg` and `--db` when the MCP server is not registered.

## Query

```console
cg search Name --db out/graph.db --kind function --limit 20
cg snippet Name --db out/graph.db --context 5 --max-lines 80
cg impact Name --db out/graph.db --max-depth 5 --no-paths
cg node Name --db out/graph.db --no-paths
cg readers table:ledger --db out/graph.db --no-paths
cg writers Ledger.total --db out/graph.db --no-paths
cg explore "who writes the ledger" --db out/graph.db --budget 1500 --max-symbols 3
```

Open a source file after `search` finds nothing for a computed property, a resource key, or a closure assignment. Those often have no symbol of their own.

An empty `cg detect` is not proof the tree has no sources. Check `cg coverage` and `cg doctor` before treating the repository as empty.

More install options: [Install](install.md). First queries: [Quick start](quickstart.md). Pack and restore flags: [CLI](cli.md#pack-and-fetch).
