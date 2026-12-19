# Go

What `.go` adds beyond [Install](install.md), [CLI specs](cli.md#query-targets-specs), and [Graph schema](schema.md): the heuristic syntax layer, scip-go exact mode, and the ids those pages do not spell out. Toolchain fit: `cg doctor`. Why a file stayed heuristic: `cg coverage`.

Web frameworks, GORM / sqlc, Go tests, and `examples/bookstore-go` land in a later change.

## Modes

| mode | calls | needs |
|---|---|---|
| heuristic | import alias, receiver type, local types, then the same package or module. Labelled `heuristic` | tree-sitter (`tree-sitter`, `tree-sitter-go`). No `go` toolchain |
| exact (default when `go` and `scip-go` are installed) | compiler-resolved `CALLS` mapped onto the syntax ids | `go` and `scip-go` ([Exact mode](#exact-mode)) |

`--min-confidence resolved` (or `exact`) hides heuristic call edges. `vendor/` is skipped.

A file that is not valid UTF-8 is read as Latin-1 and still indexed. A syntax error is recorded on `cg coverage --details` and does not drop the rest of the project.

## Packages

`go.mod` `module` plus the directory path is the package id (`package:example.com/demo/pkg`). `go.work` `use (...)` covers a multi-module workspace. With no `go.mod`, the directory path is the package name.

## What is extracted

| node | id |
|---|---|
| file | `file:go:<path>` |
| package | `package:example.com/demo/pkg` |
| struct, interface, defined type, alias | `class:example.com/demo/pkg.Type` (`attrs.go_kind`) |
| function | `function:example.com/demo/pkg.Func` |
| method (value or pointer receiver) | `method:example.com/demo/pkg.Type.Method` |
| field, including an embedded field | `field:example.com/demo/pkg.Type.Field` (`attrs.embedded`) |
| const / var | `constant:…` / `variable:…` |

`CONTAINS` links a package to its types and a type to its members. Implicit interfaces emit heuristic `IMPLEMENTS` / `IMPLEMENTED_BY` when a concrete type's method set, including methods promoted from embedded structs, covers every method of an interface in the module.

Calls (`CALLS`) bind in this order:

1. Import alias, including an aliased import (`f "example.com/demo/other"`) and a dot import.
2. Receiver type of a method call.
3. Local inference: `x := NewX()`, `x := &X{}`, `var x X`, parameter types, and field types.
4. The same package, then the module name.

`func main` in `package main` and `func init` are entry points.

Filename suffixes (`_linux.go`, `_darwin.go`, `_windows.go`, `_amd64.go`, `_arm64.go`, `_unix.go`) and `//go:build` / legacy `// +build` lines feed platform conditions, the same way Rust `#[cfg]` and C `#if` do. `cg platforms` and `--platform` use those conditions.

Per-file extraction uses `CG_JOBS` (thread pool, deterministic sorted merge). `stats.timings` records `parse_extract` and `resolve`.

## Exact mode

On by default when `go` and `scip-go` are on `PATH`. `CG_GO_SCIP=0` or `.cg.yaml` `go: {scip: off}` turns it off for a large repo. A missing toolchain, a missing `go.mod` / `go.work`, or a module that fails to compile falls back to the heuristic layer. `cg coverage` and `cg doctor` name the reason.

One scip-go run per project root is cached (`~/.cache/cg/scip`; `CG_NO_CACHE=1` forces a run; `CG_INDEXER_TIMEOUT` caps it).

| source | when it is used |
|---|---|
| `--scip FILE` | documents include `.go`. This plugin consumes the file so the generic importer skips it |
| `CG_GO_SCIP_FILE` | a prebuilt index |
| default | `scip-go index --output …` when exact mode is on and both tools are installed |

Definitions and references map onto the ids in [What is extracted](#what-is-extracted). Exact `CALLS` replace the heuristic call edges of files the index covers. A file the index misses stays heuristic.

`cg setup go` and `install.sh --with go` install a checksum-verified `scip-go` release binary (`scip-code/scip-go`, linux-amd64 / linux-arm64 / darwin-arm64) or fall back to `go install github.com/scip-code/scip-go/cmd/scip-go@latest`. `CG_SCIP_GO` and `CG_GO` override the binary paths.

## Environment variables

| name | meaning |
|---|---|
| `CG_GO_SCIP=0` | force heuristic mode |
| `CG_GO_SCIP_FILE` | a prebuilt scip-go index |
| `CG_SCIP_GO` | `scip-go` binary when it is not on `PATH` |
| `CG_GO` | `go` binary when it is not on `PATH` |
