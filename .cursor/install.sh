#!/usr/bin/env bash
# Cloud Agent install: editable cg with dev extras, tree-sitter-go, optional scip-go.
# Safe to run again. Matches pyproject.toml (Python >=3.11) and Go 1.22 sample modules.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PATH_LINE='export PATH="$HOME/go/bin:$HOME/.local/bin:$PATH"'

persist_path() {
  local file="$1"
  touch "$file"
  if ! grep -Fqx "$PATH_LINE" "$file"; then
    printf '\n# code-graph cloud agent PATH\n%s\n' "$PATH_LINE" >> "$file"
  fi
}

persist_path "$HOME/.bashrc"
persist_path "$HOME/.profile"

export PATH="$HOME/go/bin:$HOME/.local/bin:$PATH"

python3 -m pip install --upgrade pip setuptools wheel
python3 -m pip install -e ".[dev]"

if ! python3 -c "import tree_sitter_go" >/dev/null 2>&1; then
  python3 -m pip install "tree-sitter-go>=0.23"
fi

if ! python3 -c "import tree_sitter_c_sharp" >/dev/null 2>&1; then
  python3 -m pip install "tree-sitter-c-sharp>=0.23"
fi

if command -v go >/dev/null 2>&1 && ! command -v scip-go >/dev/null 2>&1; then
  go install github.com/scip-code/scip-go/cmd/scip-go@v0.2.10
fi
