# Verify a change against its plan

`cg verify` answers "does this PR do what the issue planned?" from the graph plus the PR overlay.

```bash
cg verify --issue 42 --db .codegraph/graph.db --md        # issue #42 through gh (read-only)
cg verify --issue https://github.com/o/r/issues/42 --pr 57 --db graph.db
cg verify --issue issue.md --db graph.db --json             # a file: offline
cg verify --issue 42 --db graph.db --draft                  # propose a plan block
```

`--issue` and `--pr` take a number, a URL (read with `gh issue view` / `gh pr view`, nothing is written) or a file.
Before the PR exists, `--pr plan.md` reads the plan from a file.

`--pr N --pr-head` checks the PR's own code: the PR head is fetched into a temporary git worktree (read-only on the
remote, never pushes), the overlay and the diff read that worktree, and it is removed afterwards. Without `--pr-head`,
the current checkout is checked.
`--db` defaults to the first of `out/graph.db`, `.codegraph/graph.db` and `graph.db` in `--root`, the checkout you
run in, or the current directory; give it when the graph lives elsewhere.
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

Symbols also match a Vue component's file name in either spelling (`StaffPanel`, `staff-panel`, `OrderDesk` for
`order-desk.vue`, and a Nuxt directory-prefixed name such as `FooBar` for `components/foo/Bar.vue`) and a `defineOptions({ name })` /
`export default { name }` name. `test:` takes `Class::method`, `ClassName`, a test file (`test: e2e/foo.spec.ts`), and a
Playwright / Vitest case by `file#title` (`test: e2e/foo.spec.ts#shows the list`, also `describe > test`) or a
`file#prefix*` glob.
| `writes: table.column` | a changed symbol, or code it calls, writes the column (`WRITES_COLUMN`) |
| `route: METHOD /path` | the route exists at head; `route+auth:` also needs an auth middleware (`auth`, `can`, `sanctum`, `jwt`, `role`, `permission`, `verified`) |
| `test: Class::method` | the test exists at head |
| `test: ClassName` | the test class has at least one test at head (all of them are listed) |
| `test: tests/path/File.php` | the file has at least one test at head |
| `forbid: A -> B` | no path from A to B (the `cg plan` forbid check) |
| `scope: glob` | changed files allowed without an item; anything else changed is scope creep |

The lines map onto the [`cg plan`](plans.md) engine: the same resolver, the same forbid path check and the same route
requirement check.

## Statuses and exit code

Each item is **done**, **missing**, **untested** (done, but no test reaches it), **violated** (a forbidden path
exists, a route lacks auth) or **unclear** (the spec does not resolve, or a line is not a plan line). The Tests
column lists the tests that reach each item (direct, then nearby transitive, as in `cg tests`). A test that runs an
artisan command (`$this->artisan('stock:load')`, `Artisan::call('stock:load')`, Pest's `artisan('stock:load')`)
reaches the command class whose `$signature` / `$name` matches, its `handle()` and what that calls.

Extras:

- **unplanned changes**: changed symbols no item names; with `scope:` the ones outside it are scope creep. Changed
  properties, constants, tests and migrations are counted on one line (`not listed: 2 migrations, 1 properties
  changed`), not listed; `--all-changes` lists them. Tests and migrations are never scope creep.
- **siblings not changed**: the same ranking as [`diff-impact --siblings`](diff-impact.md#siblings-not-changed):
  other implementations of the same method first, then the same method in a sibling class, code writing the same
  column, reading it, and the same table last; framework or busy base classes and columns more than 15 methods access
  are dropped. The header reads `(10 of 42)`. The 10 strongest are shown, then `… N more (--siblings-limit 0 for
  all)`; `--siblings-limit N` or `.cg.yaml` `diff_impact.siblings_limit` changes the cap.
- **possible duplicates**: new symbols that look like existing code, as in
  [`diff-impact`](reuse.md#possible-duplicates); one the plan does not `add:` is marked **(unplanned duplicate)**.
  `.cg.yaml` `diff_impact.duplicates: false` turns it off.
- a ready-to-run `php artisan test --filter ...` line for the tests found.

Exit 1 when an item is missing or violated, or something changed outside `scope:`; else 0. With `--strict` an
untested item exits 1 too. Bad input (no plan block, no graph, a `gh` failure) exits 2.

`--md` prints a compact "Plan check" table for a PR comment: an item with more than 3 tests shows the count and the
top 3 (`5: A::test_x, B::test_y, C::test_z …`). `--full` lists every test; `--json` is always the full report.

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

- symbols in backticks, `Class::method`, `Class.method`, class names and Vue / Nuxt component names that resolve:
  `change:`;
- file references, `app/Services/Foo.php:362-370` or `Foo.php:362`: the enclosing method (or class) as `change:`;
- `table.column` names, and bare snake_case names that are a column (`batch_tracking`), that something writes:
  `writes:`; a read-only column, a config or env key: `change:` for the code that reads it;
- UPPER_CASE names of constants or enum cases: `change:`;
- `METHOD /path` that match a route: `route:` (`route+auth:` when it has an auth middleware);
- likely siblings (overrides and the same method in a sibling class) and, per mentioned symbol, at most 3 tests
  that reach it: a test class named after the symbol's class first, then direct calls, then by hop count;
- `# unresolved: X` for mentions that matched nothing.

Paste the block into the issue, trim it, then run `cg verify`. When nothing in the text resolves, `--draft` exits 2
with a hint (name symbols in backticks, give file references, check that `--db` is this repo's graph).

## Not yet

- `--pr` only reads the PR body; it does not check out the PR. Run `cg verify` in a checkout of the PR branch.
- `writes:` counts writers one call deep from a changed symbol.
- The draft reads names, not intent: it proposes `change:`, never `add:` or `forbid:`.
- When the graph is newer than the PR's base, files the PR adds can be marked `stale: re-read` instead of
  `(new in PR)`; the overlay does not compare against the merge-base yet.
