# cg stale

`cg stale` ranks the oldest code by when each symbol last really changed, and labels it from graph signals.

```
cg stale [--db DB] [--root DIR] [--older-than 6m] [--kind KIND]... [--limit 50] [--md] [--json]
```

**Age.** For each method, function, class, route, component or column, the newest commit that `git blame -w` attributes
to its line range. Commits listed in `.git-blame-ignore-revs`, and in the `.cg.yaml` list `stale.ignore_revs`, are
skipped, and blank lines added by a reformat do not count, so reformatting and bulk renames do not make old code look
fresh. Blame results are cached per file blob, so re-runs are fast. Test files are left out.

**Labels.**

- `likely unused`: no caller, route, frontend API call, job, listener or binding reaches it.
- `likely left behind`: old, while its siblings (from `cg siblings`), callees or callers changed recently
  (`.cg.yaml` `stale.recent_days`, default 90).
- `likely stable`: old, reached by tests, and its callers and callees are quiet too.
- `entry point (old)`: old, and reachable from outside the repo without an edge in the graph: route handlers and
  controllers, console commands and scheduled tasks, jobs, listeners, middleware, policies, service providers, Nuxt
  pages, layouts, middleware, plugins and server routes, a package's public entry (`package.json` main / exports / bin),
  `__main__` and pyproject script entry points.
- `old`: old, reached by code, but no test reaches it.

`--older-than` takes `6m`, `2w`, `90d` or `1y` (default `6m`). Results are grouped by module. On a linked graph, the
member whose checkout is `--root` (or the current directory) is analysed, with paths relative to it.

Code that looks unused can still run through config, dynamic calls or cron: the lists are candidates to check, not to
delete.

The MCP tool `stale(older_than="6m", kind="", limit=50)` returns the same report as Markdown.

# New in this PR versus already on base

`cg diff-impact` and `cg verify` mark each warning (changed symbols that are only base drift, siblings not changed,
possible duplicates; for verify also items that are not done and unplanned changes) as `new in this PR` or
`[already on base]`. The PR's own changes are `merge-base(base, head)..head`, so changes the base got after the branch
point are not blamed on the PR. A header line counts both, and `--new-only` shows only the new ones. The MCP
`diff_impact` and `verify` tools take `new_only=true`.
