# Installing and updating cg

cg is a Python package (Python 3.11+) published on PyPI as `cg-code-graph`. The commands are `cg` and `cg-mcp`. It is not a Rust crate: `cargo install cg-code-graph` does not apply. It installs as a user-level tool. No checkout and no sudo.

New here? [Quick start](quickstart.md) indexes a sample app and runs the first queries in a few minutes. A clean cloud or CI image (PATH, `.cg-head`, MCP without a prompt): [Cloud agent bootstrap](cloud-agents.md).

## Install

Install `uv` or `pipx` first if they are missing ([uv](https://docs.astral.sh/uv/getting-started/installation/), [pipx](https://pipx.pypa.io/stable/installation/)). After either installer finishes, refresh PATH (`uv tool update-shell` or `pipx ensurepath`) and open a new shell so `cg` is found.

::tabs{default-value="0"}

:::tabs-item{label="uv"}

Recommended.

```console
uv tool install cg-code-graph
```

:::

:::tabs-item{label="pipx"}

If you already use pipx.

```console
pipx install cg-code-graph
```

:::

:::tabs-item{label="macOS / Linux"}

The install script picks uv or pipx.

```console
curl -fsSL https://raw.githubusercontent.com/cyberchronos00/code-graph/main/install.sh | sh
```

:::

:::tabs-item{label="Windows"}

Run this in PowerShell.

```console
irm https://raw.githubusercontent.com/cyberchronos00/code-graph/main/install.ps1 | iex
```

:::

:::tabs-item{label="Advanced"}

Latest commit or a tag. `pipx install` takes the same git URL.

```console
uv tool install git+https://github.com/cyberchronos00/code-graph
```

```console
uv tool install git+https://github.com/cyberchronos00/code-graph@vX.Y.Z
```

```console
install.sh --version vX.Y.Z
```

:::

::

Confirm the install:

```console
cg --version
```

A successful install prints `cg 0.52.0` (or a newer release). If the shell reports `cg: command not found`, PATH is stale: run `uv tool update-shell` or `pipx ensurepath`, open a new terminal, or use `python -m cg_code_graph --version`.

### Virtual environment

Inside a venv, pip works too. The script lands on that venv's PATH.

```console
pip install cg-code-graph
```

On many Linux distributions, `pip install` outside a venv fails with `externally-managed-environment`. Use `uv`, `pipx`, or a virtual environment instead of `--break-system-packages`.

### pip install --user

On a machine without pipx or uv:

```console
python -m pip install --user cg-code-graph
```

pip may place `cg`, `cg-mcp` and `cg-code-graph` in a user scripts directory that is not on PATH (`cg: command not found`). cg does not edit shell startup files. Run `cg doctor` with the same interpreter (after the PATH export below, or via `python -m`) and copy the `export PATH=...` line it prints. Until then:

```console
python -m cg_code_graph --version
python -m cg_code_graph doctor
```

`python -m cg_code_graph` uses the interpreter that can import `cg_code_graph`. A different Python reports `ModuleNotFoundError`. `pipx install cg-code-graph` and `uv tool install cg-code-graph` put `cg` on PATH for you.

### cg doctor

```console
cg doctor
```

It lists the tools it found, whether extractor dependencies are installed, and for each language whether indexing is exact or heuristic. A `heuristic` row is the syntax layer, not a failed install. Pass a project path to check that project. When `cg` is not on PATH, the report includes the exact `export PATH=...` line and `python -m cg_code_graph`. The MCP `doctor` tool prints the same report.

On a CI or cloud-agent Linux image, `cg doctor --ci` (and `--json`) is the short profile: exact vs heuristic vs unavailable, whether heuristic is the supported fallback, and the bootstrap command for exact mode. `cg setup ci` prints the user-directory recipe for Swift, PHP, `scip-java`, `rust-analyzer` and the other exact indexers. See [Cloud agent bootstrap](cloud-agents.md#exact-toolchains-on-a-linux-image).

### One MCP server for many graphs

`cg install --yes --project` registers the project graph without a prompt. When no host config exists, `--yes` writes the Cursor project file `.cursor/mcp.json`. `cg install --host cursor` is the same registration with an explicit host. In a project it also writes a short "use cg first" rule for agents: a marked section in `AGENTS.md` and `.cursor/rules/cg.mdc` (`--no-rules` skips both; see [Install into a host](mcp.md#install-into-a-host)). When several repos would each add their own `cg-*` server, register them once and run a single `cg-mcp`:

```console
cg install --global --registry --host cursor
cg install --global --migrate --host cursor          # dry run
cg install --global --migrate --apply --host cursor  # write ~/.config/cg/graphs.toml and the host config
```

`--registry` writes one `cg` entry with no `--db`. The server reads `~/.config/cg/graphs.toml` (`CG_GRAPHS` overrides the path). `--migrate` folds existing per-repo `cg-*` entries into that file. It prints the plan and writes nothing until `--apply`, which also saves a `.bak` of each config it changes. Details: [MCP server](mcp.md).

### JavaScript runtime

TypeScript / JavaScript indexing needs Node.js 20+ or Bun (tested with Bun 1.4.2).
Lookup order: `CG_NODE`, then `node`, then `bun` on PATH.
Extractor dependencies install with `npm ci`, or `bun install` when npm is missing.
A Bun-only container (`oven/bun`) needs nothing else.
`cg doctor` names the runtime it found.

## Update and uninstall

::tabs

:::tabs-item{label="uv"}

Update.

```console
uv tool upgrade cg-code-graph
```

Uninstall.

```console
uv tool uninstall cg-code-graph
```

:::

:::tabs-item{label="pipx"}

Update.

```console
pipx upgrade cg-code-graph
```

Uninstall.

```console
pipx uninstall cg-code-graph
```

:::

:::tabs-item{label="script"}

If you installed with `curl … | sh` and do not have a local `install.sh`, re-run the same curl command to update:

```console
curl -fsSL https://raw.githubusercontent.com/cyberchronos00/code-graph/main/install.sh | sh
```

If you saved the script, update or uninstall from that file:

```console
sh install.sh --update
```

```console
install.ps1 -Update
```

Uninstall, shell then PowerShell.

```console
sh install.sh --uninstall
```

```console
install.ps1 -Uninstall
```

On Windows, re-run the PowerShell install command to update when you do not have a local `install.ps1`.

:::

::

The old package name `codegraph` (through v0.9.0) is removed by the install scripts. By hand: uninstall `codegraph`, then install `cg-code-graph`.

## Older upgrades

### Upgrading to 0.17

0.17 renames the import package to `cg_code_graph`. Two other PyPI projects (`codegraph` and `codegraph-py`) already ship a top-level `codegraph` package, and another project uses the older environment prefix, so this project no longer uses either.

- Environment variables are `CG_*` (`CG_JOBS`, `CG_CACHE`, …). The `CODEGRAPH_*` names were removed in 0.19.0: rename `CODEGRAPH_<NAME>` to `CG_<NAME>`, and rename `CODEGRAPH_CACHE` and `CODEGRAPH_CACHE_DIR` to `CG_CACHE`.
- The cache root is `~/.cache/cg` (`%LOCALAPPDATA%\cg` on Windows, or `$XDG_CACHE_HOME/cg`). The first command that uses the default root moves `~/.cache/codegraph` there and drops `swift-build/` (SwiftPM build directories embed absolute paths, so the next Swift index rebuilds). Extractor installs, SCIP output and fact caches move with it. Set `CG_CACHE` to keep a cache where it is.
- `python -m cg_code_graph.cli` replaces `python -m codegraph.cli`. `python -m cg_code_graph` works the same way. The `cg` and `cg-mcp` commands are unchanged. MCP entries that `cg install` wrote with an absolute `cg-mcp` keep working. An entry that still runs `python -m codegraph.mcp_server` is reported by `cg doctor`; re-run `cg install`.
- Git hooks that still run `python -m codegraph.cli` stop refreshing until you re-run `cg hooks install`. `cg hooks status` and `cg doctor` name an outdated hook.

## Elsewhere

- Extractors install on the first index that needs them, or with `cg setup`. Cache and prune: `cg setup -h` and [clean](cli.md#clean).
- Exact mode for Rust, C / C++, Kotlin, Swift, Go and C# needs optional indexers: [Rust, C and C++](native.md), [Kotlin](kotlin.md), [Swift](swift.md), [Go](go.md), [C#](csharp.md). `cg setup go` / `install.sh --with go` install scip-go. `cg setup csharp` / `install.sh --with csharp` install scip-dotnet when the .NET SDK is present. Java heuristic mode needs no JDK. `cg setup java` / `cg setup kotlin` / `install.sh --with java` / `--with kotlin` install a user-directory Temurin JDK when none is on PATH, download the coursier launcher when `cs` is missing, and install the checksum-verified scip-java launchers ([Java](java.md), [Kotlin](kotlin.md)). `cg setup swift` / `install.sh --with swift` install swiftly and a Swift toolchain on Linux when possible; otherwise they print the manual steps. On a CI / cloud-agent Linux image, `cg doctor --ci` and `cg setup ci` are the profile and the user-directory recipe ([Cloud agents](cloud-agents.md#exact-toolchains-on-a-linux-image)).
- A newer-release notice is opt-in (`cg doctor --check-updates`, `cg --version --check-updates`, or `CG_CHECK_UPDATES=1`). The default CLI never opens a network connection for that check.
- What the install scripts do: `install.sh --help`. Working on a checkout of cg: [Contributing](../CONTRIBUTING.md).
