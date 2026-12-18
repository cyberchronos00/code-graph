# Review scope (diff-impact)

`cg diff-impact` answers "what does this diff affect?" from a graph that was built once, for example on the main
branch. The pull request head does not need its own index: the changed line ranges of `git diff` are mapped to the
symbols of the graph, and the command lists, for each changed symbol, its callers, its callees, the test files that
reach it and, with a linked graph, the client call sites of a changed route handler. The output is one
`path:line  Symbol  (kind)` line per hit, with no source bodies, so a reviewer or an agent can read just those
places with `cg snippet`.

```console
cg diff-impact <base> [<head>] --db DB [--root ROOT] [--depth N] [--limit 50] [--json]
               [--clients CLIENT_DB] [--no-tests] [--phpunit] [--overlay] [--siblings] [--siblings-limit N]
               [--duplicates | --no-duplicates]
               [--min-confidence heuristic|resolved|exact]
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
| `graph <sha8> head <sha8> behind: N files changed since graph (marked stale; all other results current)` | N files changed between the graph's commit and the base; they are listed under `graph drift`. Hits in files changed since the graph are marked `stale: re-read`; unmarked hits are current |
| `graph <sha8> head <sha8> ok: overlay re-indexed N changed files at head (all results current)` | `--overlay` re-indexed every file changed since the graph |
| `graph <sha8> head <sha8> ahead: N changed files between base and graph` | the graph is newer than the base |
| `graph <sha8> head <sha8> unknown: the graph commit is not in this checkout` | a shallow clone or another repository |
| `graph unknown head <sha8>` | no commit was recorded at index time |

Line numbers are matched on the side of the diff the graph was built from: the old side when the graph is at the
base (the usual review case), the new side when it is at the head or unknown. An insertion inside a function
counts as a change to that function; an insertion between two functions changes neither.

## Constants

When a changed line is a constant or enum case (`const KIND_OPENING = 'opening';`), its readers are its callers: each reader of `READS_CONST` (or, in other languages, `USES_VALUE`) is listed under callers with `(reads const)` in place of its kind, at the line of the read (JSON: `edge`: `READS_CONST`, `reads_const`: true). Changing a constant's value shows every reader, including class-level ones (a property default, another constant). `--overlay` and the stale marks work as for other callers.

## Settings and feature flags

When read or write sites of a [setting or feature flag](php.md#settings-and-feature-flags-181) are on changed lines, the report lists `Changed settings / feature flags (N)` with the setting's readers, or `written, never read in indexed code`. `--json` has them under `settings`.

## Stale marks

Each caller, callee, test or client hit whose file changed between the graph's commit and the head (the working
tree when no head is given) ends with `stale: re-read` (JSON `"stale": true`): its line number or its edges may be
out of date, so read that place again. Hits without the mark are current. A changed symbol in a file that drifted
between the graph and the base is marked too. Nothing is marked when the graph's commit is unknown or not in the
checkout. The same marks appear in `search`, `snippet`, `impact`, `node`, `writers`, `readers`, `reaches` and
`downstream`, and in MCP replies ([MCP](mcp.md#staleness)).

## Overlay

The graph is usually built from the main branch, so a symbol a pull request adds has no callers or callees in it.
`--overlay` re-indexes only the files changed since the graph's commit (to `head`, or the working tree with
untracked files), and answers from the graph with those files replaced:

```console
$ cg diff-impact main~1 --db out/graph.db --overlay
cg: overlay 1 changed file(s), 2 context file(s), 0.23s
graph b370d04b head 630fb248 ok: overlay re-indexed 1 changed file at head (all results current)
changed symbols (2)
  app/calc.py:5  sub  (method)
  app/calc.py:8  double  (method)  (new in PR)
callers (2)
  app/other.py:5  other  (function)  -> app.calc.Calc.sub
  app/svc.py:6  run  (function)  -> app.calc.Calc.double
callees (1)
  app/calc.py:2  add  (method)  <- app.calc.Calc.double
```

- The graph DB is never modified. The overlay copies it into the cache
  (`~/.cache/cg/overlay/<graph sha8>-<head sha8>-<key>/graph.db`; `CG_CACHE` moves it) and reuses it while the changed
  files have the same content. stderr names the time and `(cached)` on reuse.
- The changed files are indexed on a sparse copy of the checkout: those files, the files the graph links to or from
  them, the files that name a declaration the change adds (`git grep -w`), and the project manifests. A changed
  file's nodes and edges replace the graph's (a deleted file's are removed); from the other files only the edges
  into the changed files' symbols are added. An unchanged file's edge into a symbol that still exists keeps
  resolving by its FQN-based id; an edge into a removed symbol is dropped.
- Symbols the graph did not have are marked `(new in PR)` (JSON `new_in_pr`) instead of `(new, not in graph)`.
- A few changed files take seconds, not a full index. If the overlay cannot be built (no recorded commit, a commit
  missing from the checkout, an extractor failure), the command warns on stderr and answers without it, exit 0.
  It never falls back to a full rebuild.
- Dependencies the sparse copy does not include (a file neither linked in the graph nor naming a new declaration)
  resolve as in a plain index of those files: an edge may be missing until the next full index.

`search`, `snippet`, `impact`, `node`, `writers`, `readers`, `reaches` and `downstream` take `--overlay` too (or
`CG_OVERLAY=1` in the environment), with the working tree as head.

### Linked graphs

On a linked graph (`cg link`, several repos), the overlay picks the member whose checkout is `--root` (or the
checkout you run in): the member's recorded root, else the member named like the checkout's directory or its
`origin` remote. That member's own graph (the `sources` the link recorded) gets the overlay, then the members are
linked again (cached), so the PR's new files are new in PR, verify finds them, and client calls in new code reach the
other members' routes. Changed files map to the member's `<member>/<path>` files. A checkout that is no member is
refused with the member list, and the command continues without the overlay; so is a missing member graph.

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

## Siblings not changed

`--siblings` adds a section `Siblings not changed (N)`: for each changed symbol, the sibling code paths the diff did
not change, so a fix in one place does not miss the parallel places. It uses the same sibling logic as `cg siblings`
and the missed-siblings list of `cg verify`:

- **same method in a sibling class**: classes that extend, implement or use the same class, interface or trait, and
  have a method with the same name (for example two report classes implementing one interface);
- **overrides**: other implementations of a method the changed method overrides or implements, and overrides of the
  changed method itself;
- **parallel code**: other methods that access the same table or column (a shared column is named with its table);
- for a changed class: sibling classes that share a parent class, interface or trait.

```console
$ cg diff-impact main --db out/graph.db --overlay --siblings
...
Siblings not changed (3)
  app/Reports/WeeklyReport.php:21  WeeklyReport::currency  (method)  sibling of DailyReport::currency: same method in a sibling class (sibling class through CurrencySource)
  app/Reports/MonthlyReport.php:9  MonthlyReport::totals  (method)  sibling of DailyReport::totals: parallel code: accesses the same column orders.total
  app/Batch/Transfer.php:10  Transfer::isOpen  (method)  sibling of Stock::isOpen: same method in a sibling class (sibling class through Batch)
```

Each line names the changed symbol(s) it is a sibling of and why. A sibling that the diff changed itself is left
out. Rows are ranked by how strong the reason is: an override or other implementation of the same method, then the
same method in a sibling class (or a sibling class of a changed class), then code that writes the same column, code
that reads it, and code that only accesses the same table. A class sharing only a trait with the changed one ranks
with column readers: a trait is a mixin, not a family.

What is too common to mean anything is dropped:

- a table that more than 15 methods access (its columns still count);
- a column that more than 15 methods access, such as an `id`, a tenant key or a timestamp: unless both write it and
  at most 15 methods write it;
- a base class, interface or trait outside the project (a framework or vendor base such as a model, command,
  migration or test case base) or with more than 15 direct children: its children are no sibling classes, and their
  same-named methods are no siblings.

The header shows the shown count and the ranked total, `Siblings not changed (10 of 42)`. The 10 strongest are
shown, then `… N more (--siblings-limit 0 for all)`;
`--siblings-limit N` (or `.cg.yaml` `diff_impact.siblings_limit`) changes the cap, `0` shows all. The section is not
cut by `--limit`, and works with `--overlay`; without the overlay, a sibling
in a file changed since the graph's commit carries the `stale: re-read` mark like the other sections. `--json` adds a
`siblings` array (`id`, `name`, `kind`, `file`, `line`, `of`, `why`, `rank`, and `stale` when marked) with
`siblings_more` and `counts.siblings`, present only when the section is on.

To turn it on for every run, set it in `.cg.yaml`; `--no-siblings` turns it off for one run:

```yaml
diff_impact:
  siblings: true
  siblings_limit: 10      # 0: all
```

## Possible duplicates

With `--overlay`, a symbol the diff adds that looks like existing code is listed under `Possible duplicates (N)`:
`new StaffBadge looks like EmployeeChip (components/EmployeeChip.vue:1, used in 14 places): shared props/params
avatar/name; renders the same UserAvatar`. High precision: two signals must agree, at most 5 are shown. On by
default; `--no-duplicates` or `.cg.yaml` `diff_impact.duplicates: false` turns it off. See [reuse](reuse.md).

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
