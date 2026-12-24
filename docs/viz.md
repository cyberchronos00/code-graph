# Visual view

`cg serve` opens a local web page that draws the indexed graph so you can search a symbol, follow callers, and inspect evidence without running query commands by hand.

## Open

```bash
cg serve --db out/graph.db
```

Optional flags, only when you need them: `--port 8177`, `--host 127.0.0.1`, `--plans-dir examples/plans`, `--presets FILE`. Do not type square brackets; they are not part of the command.

This is a read-only HTTP server from the Python standard library. Cytoscape.js (the graph drawing library) and fcose (the layout that places nodes) are vendored: copies ship inside cg (MIT, versions in `VERSIONS.txt`) and are served locally, so the UI works offline. Stdlib here means no extra web framework is required. Open `http://127.0.0.1:8177/`. There is no auth; keep the host on localhost. Flags: `cg serve -h`.

Watch the [visual view demo](media/cg-view-demo.mp4).

## What you should see

The landing page is a dotted canvas with a search box, a few starter query chips, and a quiet `N files · M symbols` line. Type a name, press Enter, and the graph for that query appears. Click a node to open its file:line, a source snippet, and the evidence edges.

## Troubleshooting

- **Port in use.** Another process already holds 8177. Pass a free port: `cg serve --db out/graph.db --port 8178`, then open `http://127.0.0.1:8178/`.
- **Empty view.** The graph has no matching nodes, or `--db` points at the wrong file. Confirm `cg stats --db out/graph.db` prints node counts, then search for a name that `cg search` finds. A missing or invalid database exits with `Error: graph database not found` (or `not a valid code-graph database`) and does not start the server.
- **`cg serve` cannot find the DB.** Run `cg index . --db out/graph.db` first.

## What you can do

- **Landing.** `/` opens on the dotted canvas with a search-first starter strip: search (`/` focuses it), 3–5 preset chips from `/api/presets`, and a quiet `N files · M symbols` line from `/api/stats`. A URL with `spec=` skips the landing page. Starters come from `--presets FILE` or `viz.presets`, then sample presets whose targets are in the graph, then queries derived from the graph ([viz presets and starter queries](configuration.md#viz-presets-and-starter-queries)).
- **Query.** The toolbar is one 48 px row: **Explore** | **Impact** | **Path**, search, **Presets**, a depth stepper (1–4), **Layered** / **Cluster**, and **Filters** (min confidence, sinks, reaches / downstream / plan). Path mode has **From** and **To** fields, plus **Add stop**. The subgraph is the union of the evidence paths. If plan or path is given a single symbol, the error says so and **open in impact** switches to impact for that symbol.
- **Layout.** Impact draws depth 0 → N left to right (`Target`, `Direct (1)`, `Indirect (2)`…). Downstream and path stay layered; reaches and plan overviews use the cluster layout. A module or depth band with more than 8 callers folds into a counted cluster (`auth/ (+14 callers)`). Compound module boxes appear only when two or more visible nodes share the module. Click a cluster to open it.
- **Detail.** Click a node for a dismissible inspector card: file:line, a source snippet, evidence edges and actions that run a new query (`impact of this`, `downstream of this`, `path from here`). Copy id, FQN or the `cg impact` command.
- **Search default.** Enter on a hit runs the default query for its kind: reaches for tables, columns, config, env and external systems; downstream for pages and routes; impact otherwise. External nodes are grouped by protocol.
- **Plan overlay.** Loads a plan on top of the graph. Colours mark planned nodes, modified targets, gaps and forbidden paths ([Planned changes](plans.md)).
- **Share.** The URL hash stores mode, spec, depth, layout, theme, selection and expanded clusters. **Copy permalink** copies it.

Layered views read left to right: impact (target, then callers by depth), downstream (source, then sinks), path (the specs in order). A layer with more than 8 nodes folds into counted clusters. Click a cluster to show its next 20 members; Esc folds it. In the cluster layout, nodes sit in module boxes only when the module has two or more visible nodes. Click a folded box to open it; double-click an open box to fold it.

## Reading the graph

Colour is the node kind. Tool endpoints and agents with a known `framework` use that framework's colour (MCP, OpenAI, Anthropic, LangChain, OpenAI Agents, LlamaIndex, LangGraph, Vercel). An agent is grouped with the tools it offers. `observed_route` nodes group as observed routes; `client_source` / `client_sink` group as client sources / sinks. `MATCHES_OBSERVED` and `FLOWS_TO` draw as cross-service edges. A diamond marks an entry point (its kind is in the label), a star marks the query target, and a dashed red border means the node is gated for the indexed scenario. Edges encode confidence as well as colour: solid for exact, dashed for resolved, dotted for heuristic. **edges: confidence** / **edges: protocol** switches cross-service edges (`SENDS_TO`, `RECEIVED_BY`, `HTTP_CALLS`, `CONNECTS_TO` to a broker, …) to a protocol colour; dash and width still show confidence. The legend lists only what this view contains, including protocol colours when that mode is on; click a kind to dim the rest.

Hover or select a node to keep its 1-hop neighbourhood and dim the rest. Resting labels drop repeated module prefixes; the full path is in the tooltip and inspector. Labels hide below 10 px when zoomed out; the target, selection and hover stay visible. Zoom sits in a pill at the bottom-right of the canvas (`+`, `−`, **Fit**, **100%**). **List** (`l`) shows the same subgraph as a tree. **Theme** toggles light and dark (the first visit follows the system theme).

## Keyboard

`/` search, `Enter` run or inspect, `Esc` clear selection or close a popover, `Tab` moves toolbar → canvas → inspector, `F` fit, `+` `-` zoom, arrows step through neighbours, `E` expand / collapse, `l` list view, `?` shortcut list.

## Export

`cg viz-export MODE SPEC… --db … -o file.html` writes the same view as one HTML file (data and JS inlined) that opens from disk. `MODE` is `reaches`, `impact`, `downstream` or `path`. Optional `--sinks table,column`.

In the browser, **PNG** downloads the whole drawing at 2x on the current theme. **JSON** downloads the visible subgraph (nodes, edges of the shown confidences, the query and the URL). File names come from the mode and the spec.
