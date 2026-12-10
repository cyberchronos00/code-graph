# Verify a change against its plan

`cg verify` answers "does this PR do what the issue planned?" from the graph plus the PR overlay.

```bash
cg verify --issue 42 --db .codegraph/graph.db --md        # issue #42 through gh (read-only)
cg verify --issue https://github.com/o/r/issues/42 --pr 57 --db graph.db
cg verify --issue issue.md --db graph.db --json             # a file: offline
cg verify --issue 42 --db graph.db --draft                  # propose a plan block
```

`--issue` and `--pr` take a number, a URL (read with `gh issue view` / `gh pr view`, nothing is written) or a file.
`--root` is the checkout to diff (default: the one you run in), `--base` the revision to diff from (default: the
graph's commit). MCP: the `verify` tool (`issue`, `pr`, `issue_text`, `pr_text`, `draft`, `root`, `base`, `overlay`)
returns the Markdown table.

## The plan block

A fenced `cg-plan` block in the issue body, or in the PR body when the issue has none. One item per line; `#` starts a
comment.

````markdown
```cg-plan
change: StockService::reserve
add: StockService::release
writes: books.preorder_until
route+auth: POST /api/v1/stock/reserve
test: StockServiceTest::test_reserve
forbid: StockService::reserve -> table:warehouse_stock
scope: app/Services/*
```
````

| Line | Done when |
|---|---|
| `change: Symbol` | the PR changes that symbol (any spec `cg impact` takes) |
| `add: Symbol` | the symbol exists at head and is not in the graph (or the PR changes it) |
| `writes: table.column` | a changed symbol, or code it calls, writes the column (`WRITES_COLUMN`) |
| `route: METHOD /path` | the route exists at head; `route+auth:` also needs an auth middleware (`auth`, `can`, `sanctum`, `jwt`, `role`, `permission`, `verified`) |
| `test: Class::method` | the test exists at head |
| `forbid: A -> B` | no path from A to B (the `cg plan` forbid check) |
| `scope: glob` | changed files allowed without an item; anything else changed is scope creep |

The lines map onto the [`cg plan`](plans.md) engine: the same resolver, the same forbid path check and the same route
requirement check.

## Statuses and exit code

Each item is **done**, **missing**, **untested** (done, but no test reaches it), **violated** (a forbidden path
exists, a route lacks auth) or **unclear** (the spec does not resolve, or a line is not a plan line). The Tests
column lists the tests that reach each item (direct, then nearby transitive, as in `cg tests`).

Extras: **unplanned changes** (changed symbols no item names; with `scope:` the ones outside it are scope creep),
**siblings not changed** (the same method in a sibling class, from `cg siblings`), and a ready-to-run
`php artisan test --filter ...` line for the tests found.

Exit 1 when an item is missing or violated, or something changed outside `scope:`; else 0. Bad input (no plan block,
no graph, a `gh` failure) exits 2.

Nothing is truncated. `--md` prints a "Plan check" table for a PR comment, `--json` the full report.

```text
## Plan check

`graph 57c6306a head 57c6306a ok: overlay re-indexed 2 changed files at head (all results current)`
Overlay: 2 changed file(s); overlay includes 2 uncommitted/untracked file(s).

done 1 · missing 2 · untested 2 · violated 0 · unclear 0 · scope creep 1 · **NOT OK**

| # | Item | Status | Where | Tests | Why |
|---|---|---|---|---|---|
| 1 | `change: StockBatch::isOpening` | untested | app/Models/StockBatch.php:15 | - | changed by the PR; no test reaches it |
| 2 | `add: StockBatch::isClosing` | untested | app/Models/StockBatch.php:16 | - | new in the PR; no test reaches it |
| 3 | `change: Report::fq` | missing | app/Services/Report.php:14 | - | not changed by the PR |
```

## Overlay

The check runs on the [PR overlay](diff-impact.md#overlay) by default: the files changed since the graph's commit,
working tree and untracked files included, are re-indexed, so a symbol the PR adds is found with its callers and
tests, never reported as "not in graph". stderr says how many of those files are uncommitted or untracked.
`--no-overlay` checks against the graph only. When the overlay cannot be built, cg warns and checks against the graph.

## Draft

Real issues rarely carry a plan. `--draft` proposes one from the issue's title and text plus the graph:

- symbols in backticks, `Class::method`, `Class.method` and CamelCase names that resolve: `change:`;
- `table.column` names that something writes: `writes:`;
- `METHOD /path` that match a route: `route:` (`route+auth:` when it has an auth middleware);
- likely siblings (the same method in a sibling class) and the tests that reach the mentioned symbols;
- `# unresolved: X` for mentions that matched nothing.

Paste the block into the issue, trim it, then run `cg verify`.

## Not yet

- `--pr` only reads the PR body; it does not check out the PR. Run `cg verify` in a checkout of the PR branch.
- `writes:` counts writers one call deep from a changed symbol.
- The draft reads names, not intent: it proposes `change:`, never `add:` or `forbid:`.
