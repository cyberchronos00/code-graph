# Review scope (diff-impact)

`cg diff-impact` answers "what does this diff affect?" from a graph that was built once, for example on the main
branch. The pull request head does not need its own index: the changed line ranges of `git diff` are mapped to the
symbols of the graph, and the command lists, for each changed symbol, its callers, its callees, the test files that
reach it and, with a linked graph, the client call sites of a changed route handler. The output is one
`path:line  Symbol  (kind)` line per hit, with no source bodies, so a reviewer or an agent can read just those
places with `cg snippet`.

```console
cg diff-impact <base> [<head>] --db DB [--root ROOT] [--depth N] [--limit 50] [--json]
               [--clients CLIENT_DB] [--no-tests] [--phpunit] [--min-confidence heuristic|resolved|exact]
```

- `base`: the revision the change is compared with (`origin/main`, `HEAD~1`, a SHA).
- `head`: the revision of the change. Without it, `base` is compared with the working tree and the index, and
  untracked files count as added (the same as `cg affected --base`).

## Example

A graph built at `main~1`, and one commit on top that changes `a()`, edits a route handler, inserts a line in
`use_b()` and adds a function `c()`:

```console
$ cg diff-impact main~1 --db out/graph.db
graph b2a482ee head a6a97729 ok
changed symbols (4)
  app/svc.py:8  use_b  (function)
  app/util.py:1  a  (function)
  app/web.py:8  list_orders  (function)
  app/util.py:12  c  (new, not in graph)
callers (2)
  app/svc.py:5  use_a  (function)  -> app.util.a
  app/web.py:7  GET /orders  (route)  -> app.web.list_orders
callees (1)
  app/util.py:5  b  (function)  <- app.svc.use_b
tests (1)
  tests/test_svc.py:4  test_use_a  (transitive test)  -> app.util.a
```

A caller line is the call site in the caller (`-> X`: it calls the changed symbol `X`). A callee line is the
callee's definition, or the use site for a node with no file such as a table or an env key (`<- X`: the changed
symbol `X` uses it). Hops past the first are marked `hop 2`.

## Freshness line

Line 1 says whether the graph can be trusted for this diff. The graph's commit is the one `cg index` recorded
(the DB meta `commit`, else the `.cg-head` stamp beside the DB).

| line 1 | meaning |
|---|---|
| `graph <sha8> head <sha8> ok` | the graph was built at the base or the head, or no file differs between the graph's commit and the base |
| `graph <sha8> head <sha8> behind: N changed file(s) since graph` | N files changed between the graph's commit and the base; they are listed under `graph drift`, and changed symbols in them are marked `[stale file]` |
| `graph <sha8> head <sha8> ahead: N changed files between base and graph` | the graph is newer than the base |
| `graph <sha8> head <sha8> unknown: the graph commit is not in this checkout` | a shallow clone or another repository |
| `graph unknown head <sha8>` | no commit was recorded at index time |

Line numbers are matched on the side of the diff the graph was built from: the old side when the graph is at the
base (the usual review case), the new side when it is at the head or unknown. An insertion inside a function
counts as a change to that function; an insertion between two functions changes neither.

## New symbols

A declaration on an added line (`def`, `function`, `fn`, `func`, `class`, `interface`, `trait`, `enum`, `struct`,
or `const x = (...) =>`) whose name the graph does not have in that file is listed as `(new, not in graph)`. A new
file with no such declaration is listed once, as the whole file.

## Depth and deep paths

`--depth 1` (the default) lists direct callers and callees. `--depth 2` adds their callers and callees. To give
only some code two hops, for example money or posting code, list globs or name substrings under
`diff_impact.deep_paths` in `.cg.yaml`:

```yaml
diff_impact:
  deep_paths: ["src/billing/**", "Ledger"]
```

A glob (`*`, `?`, `[`) is matched against the symbol's file, FQN and name; any other entry is a case-insensitive
substring of them. Matching changed symbols are walked `max(--depth, 2)` hops and marked `depth 2 (deep path)`.
`cg config show` prints the effective value.

## Tests and clients

The tests section lists each test file that reaches a changed symbol once, with the first test and the count. It
uses the same walk as `cg tests` and `cg affected` (direct, then transitive within 3 application hops). A changed
test is listed as `changed test`. `--no-tests` leaves the section out.

`--clients CLIENT_DB` takes a graph made by `cg link`. For a changed route handler (or a changed route) it lists the
client call sites matched to that route: `web/src/orders.ts:2  loadOrders  (function)  GET /orders -> ...`.

## PHPUnit command

`--phpunit` adds a last section, `phpunit`, with one ready-to-run command for the affected PHP tests:

```console
phpunit
  php artisan test --filter '(^Tests\\Feature\\CalcTest::test_add\b|^Tests\\Unit\\MathTest::test_sum\b)'
```

- The runner is `php artisan test` when the project root has an `artisan` file, else `vendor/bin/phpunit`.
- The filter is one regex that OR-joins the affected test methods as `^Fully\\Qualified\\Class::method\b`
  (backslashes doubled; `\b` keeps `test_add` from also running `test_add_more`, and allows a data set suffix).
  A test file whose methods are not known adds `(^|\\)ClassName::` from its file name.
- A filter longer than about 2000 characters falls back to the test files:
  `php artisan test tests/Feature/CalcTest.php tests/Unit/MathTest.php`.
- With no affected PHP test the line is `(no PHP tests affected)`.

`--json` has the same line as `phpunit_command`. With `--phpunit --no-tests`, the text output is only that line, so a
script can run it:

```bash
cmd=$(cg diff-impact origin/main --db graph.db --phpunit --no-tests)
[ "$cmd" = "(no PHP tests affected)" ] || eval "$cmd"
```

The command uses the whole tests list, not only the rows `--limit` shows.

## Limit and JSON

At most `--limit` hit lines are printed in total (default 50, `0` for no cap). Changed symbols come first; the rest
is shared between callers, callees, tests and clients so one long list does not hide the others. A cut section ends
with `… N more (use --limit)`.

`--json` prints the same data: `freshness` (`graph`, `head`, `base`, `status`, `changed_files`, `files`), `side`,
`files`, `changed`, `callers`, `callees`, `tests`, `clients`, `counts` (before the limit) and `truncated` (rows left
out per section).

## Exit status

0 for any result, including an empty one. 2 for a missing DB, a bad revision, a root that is not a git checkout,
`--depth` below 1, or an invalid `.cg.yaml`.

## In CI and agent setups

Build the graph once per merge to the main branch and publish it (a release asset or an artifact) with its
`.cg-head` stamp. A review then downloads it and runs:

```console
cg diff-impact origin/main HEAD --db graph.db --limit 50
```

and reads only the listed places with `cg snippet`, instead of rebuilding the graph or opening whole files.
