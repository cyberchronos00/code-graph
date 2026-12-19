# Reuse and possible duplicates

`cg reuse` answers "does this already exist?" before an agent writes a new component, composable, service method or
helper. `cg brief` includes a **Must reuse** section from the same lookup. `diff-impact` and `verify` flag a new symbol that looks like existing code. Both are deterministic: no LLM,
only the graph and the source it points at.

## cg reuse

```
cg reuse "<what you are about to build>" [--like FILE_OR_SYMBOL] [--limit 10] [--kind KIND] [--json] [--db DB] [--root DIR]
```

```
$ cg reuse employee avatar with name
reuse: employee avatar name
 1. EmployeeChip  (component)  components/EmployeeChip.vue:1  used in 2  [name: employee; params: avatar, name; doc: avatar, employee, name; uses: avatar]
      A small chip with an employee's avatar and name.
      params: avatar, name, role
      used at: pages/index.vue:1, pages/team.vue:4
 2. UserAvatar  (component)  components/UserAvatar.vue:1  used in 1  [name: avatar]
      params: src
      used at: components/EmployeeChip.vue:5
```

It searches Vue/Nuxt components, composables, functions, methods and classes (`--kind` narrows, repeatable). The
text and each candidate are split into tokens (camelCase, snake_case, kebab-case and paths), lightly stemmed and folded
through a small synonym table (avatar/photo, badge/chip/pill/tag, staff/employee/member, list/table/grid,
fetch/load/get, …). A candidate scores on:

| signal | weight |
| --- | --- |
| its name | 3 |
| its path | 1.5 |
| its doc (PHPDoc / JSDoc / the `/** */` in a `.vue` script) | 1 |
| props or parameters | 1.5 |
| what it calls, renders, uses or requests | 0.7 |

Rare tokens count more than common ones, and a candidate used in more places gets a small boost. Each match shows its
location, the first line of its doc, its props or parameters, and its usage count with the top 3 usage sites. A class
counts the callers of its methods. The 10 best are shown, then `… N more (--limit 0 for all)`.

`--like` takes an existing symbol (`EmployeeChip`, `App\Services\EmployeeService::findActive`) or a file that may not
be indexed yet, such as a draft `.vue` component; it ranks existing code by the same similarity duplicates use.

Exit status: 0, or 2 for no text, an unknown `--like` target or no graph. `--db` defaults to `out/graph.db`,
`.codegraph/graph.db` or `graph.db`.

The MCP tool is `reuse(text=..., like=..., limit=10)`; its description tells agents to call it before writing a new
component, composable, service or helper.

## Possible duplicates

With `--overlay`, `cg diff-impact` compares every symbol the diff adds (components, composables, functions, methods,
classes) with existing code of the same family (components with components; functions, methods and composables with
each other; classes with classes):

```
Possible duplicates (2)
  components/StaffBadge.vue:1  new StaffBadge looks like EmployeeChip (components/EmployeeChip.vue:1, used in 2 places): similar name (badge/employee); shared props/params avatar/name; renders the same UserAvatar
  composables/useStaffList.ts:2  new useStaffList looks like useEmployees (composables/useEmployees.ts:2, used in 1 place): similar name (employee); uses the same http:GET /api/employees; similar doc
```

Similarity is a weighted overlap of name tokens (0.35), props or parameters (0.3), what it calls/renders/requests
(0.25) and doc (0.1). A pair is listed only when the score is at least 0.55 **and** at least two of those signals agree,
so a shared name alone (`OrderList` next to `OrderTable`) or shared props alone is not enough. Each new symbol shows
its best match only, and at most 5 are listed.

Without `--overlay` new symbols are not indexed, so there is nothing to compare. Turn it off with `--no-duplicates` or:

```yaml
diff_impact:
  duplicates: false
```

JSON output carries `duplicates`: `new`, `new_name`, `like`, `like_name`, `file`, `line`, `score`, `why` and `usage`.

`cg verify` lists the same pairs under `### Possible duplicates`; one whose new symbol is not an `add:` item of the plan
is marked **(unplanned duplicate)**.

## Not yet

- Only one `RENDERS` edge is recorded per template line, so a page with several components on one line undercounts
  usage.
- Bodies are not compared token by token; two methods with the same name, parameters and calls but different logic
  can be listed (they are usually worth a look anyway).
