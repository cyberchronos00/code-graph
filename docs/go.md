# Go

What `.go` adds beyond [Install](install.md), [CLI specs](cli.md#query-targets-specs), and [Graph schema](schema.md): the heuristic syntax layer, scip-go exact mode, and the ids those pages do not spell out. Toolchain fit: `cg doctor`. Why a file stayed heuristic: `cg coverage`.

Web frameworks (net/http, Gin, Echo, Chi), GORM / sqlc tables, Wire / fx `BOUND_TO`, cobra / cron entry points, HTTP clients, Go tests, message-broker clients (sarama, kafka-go, confluent-kafka-go, amqp091-go, nats.go, paho.mqtt.golang), raw sockets (`net.Listen` / `net.Dial`, quic-go), and `examples/bookstore-go` are below.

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

## Web frameworks

`cg_code_graph/plugins/goweb/` reads the Go syntax trees after the language plugin. Detection from `go.mod` (project root or one directory down) names `chi`, `gin`, `echo`, or `net/http` when none of those is present. `presets/goweb.yaml` supplies the auth guard list. `cg coverage` reports the server name (`frameworks: chi`) and `presets: common, go, goweb`.

| fact | what is recorded |
|---|---|
| Routes | net/http `HandleFunc` / `Handle` on `http` or a `ServeMux`, including Go 1.22 patterns (`"GET /api/books/{id}"`, `{rest...}`) and `http.StripPrefix` mounts. Gin `GET` / `POST` / `PUT` / `PATCH` / `DELETE` / `Any` / `Handle` and `Group`. Echo the same verbs plus `Group`. Chi `Get` and the other verbs, `Route`, `Group`, `With`, `Mount`. `:id` becomes `{id}`; `*path` and `{rest...}` become catch-all `{path*}` / `{rest*}`. Handlers may be functions, method values (`h.GetBook`), closures, or `http.HandlerFunc(...)` |
| Guards | Middleware on `Use`, `With`, and group arguments. Names on the goweb auth list, or matching the auth pattern, mark the route as guarded. `cg routes` prints `NO AUTH` when none apply |
| DI | `wire.Build(...)` and `fx.Provide(...)` emit `BOUND_TO` when an interface parameter is filled by a concrete provider |
| Tables | GORM model structs: table from `TableName()`, else GORM snake_case plural. `Create` / `Save` / `Delete` / `First` / `Find` / `Updates` / `Update` / `Model(&X{})` / `Table("x")` are `READS_TABLE` / `WRITES_TABLE`. sqlc: `sqlc.yaml` plus the query files (`-- name: GetBook :one` and the SQL). Generated `*.sql.go` carries the `Code generated` banner, so table edges come from the SQL |
| Entry points | `&cobra.Command{Use: ..., RunE: ...}` / `Run:` (`cli_command`). `c.AddFunc(...)` cron jobs |
| HTTP clients | `http.Get` / `http.Post`, `http.NewRequest` / `http.NewRequestWithContext`, and resty verbs become `http:` nodes for `cg link` |
| Sockets | `net.Listen` / `net.Dial` (`tcp`, `udp`, `unix`), `ListenUDP` / `DialUDP`, and quic-go `ListenAddr` / `DialAddr` become `endpoint:tcp:` / `udp:` / `unix:` / `quic:` ([protocols](protocols.md#raw-tcp--udp-sockets)) |
| Tests | `TestX(t *testing.T)` in `*_test.go`, `t.Run("...", ...)`, testify suite methods. `httptest.NewRequest` served by a router, and calls against an `httptest.NewServer` URL, emit `TEST_HTTP` to the matching route |

`examples/bookstore-go` is a Chi service on the `bookstore-django` paths (not meant to be built). Heuristic mode (`CG_GO_SCIP=0`):

```
$ cg routes --db go.db
GET /api/books  @cmd/api/main.go  NO AUTH
GET /api/books/{id}  @cmd/api/main.go  NO AUTH
GET /api/books/{id}/availability  @cmd/api/main.go  NO AUTH
POST /api/books  @cmd/api/main.go
    guards: requireAdmin [auth]
POST /api/orders  @cmd/api/main.go
    guards: authMiddleware [auth]
GET /api/orders/{id}  @cmd/api/main.go
    guards: authMiddleware [auth]
GET /healthz  @cmd/api/main.go  NO AUTH

$ cg impact table:store_books --db go.db
callers: handlers.ListBooks / GetBook / CreateBook, orders.Place, store.Queries.ReserveStock (sqlc)
entry points: GET /api/books, ..., POST /api/orders, command sync

$ cg tests "function:example.com/bookstore/internal/pricing.LineTotal" --db go.db
DIRECT: TestLineTotal  [go test]
TRANSITIVE: TestPlaceOrder  [go test]  -TEST_HTTP-> route:POST /api/orders -> orders.Place -> pricing.LineTotal

$ cg coverage --db go.db
coverage bookstore-go: not fully covered: go 10 heuristic
  frameworks: chi | presets: common, go, goweb
```

Gin and Echo forms are covered by fixtures, not by the example.

## Limits

- Fiber, Beego, Buffalo, ent, Bun, and `database/sql` / sqlx raw SQL beyond sqlc are not extracted.
- gRPC servers (`pb.Register<Svc>Server`) and clients (`pb.New<Svc>Client`) link to `endpoint:grpc:<Service>.<Method>` from the project's `.proto` files. See [Protocol links](protocols.md#rpc-contracts).
- Subprocess tests: `exec.Command` / `exec.CommandContext` of `go run ./cmd/x`, a binary produced by `go build -o … ./cmd/x`, or `os.Args[0]` / `os.Executable()` in a `package main` test link to that package's `main` (`via: subprocess`). See [tests](channels-and-tests.md#tests).
