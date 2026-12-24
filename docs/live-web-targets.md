# Live web targets

Turn a running web application into a cg graph when its source is not on disk: rebuild sources from JavaScript bundles and source maps, import observed HTTP traffic from a proxy export, link the two, and list client-side source-to-sink flows.

**Authorized security testing only.** Use this on systems you own or have written permission to test.

The traffic importer is **strictly read-only**. It reads export files you provide, or a **localhost** Caido API you name. It never sends requests to the application under test and never opens a connection to a remote target.

When a source map is missing or has no `sourcesContent`, cg indexes the minified bundle and marks those nodes `attrs.minified = true`, so coverage stays honest.

The fixtures used in tests are hermetic. Related reference: [CLI](cli.md), [MCP](mcp.md), [schema](schema.md), [configuration](configuration.md).

## Rebuild from source maps

Already-downloaded bundles (preferred):

```bash
cg sourcemaps dist/app.js dist/vendor.js -o out/rebuilt
cg sourcemaps dist/app.js -o out/rebuilt --index --db out/web.db
```

`cg sourcemaps` (alias `cg rebuild-sources`) reads `//# sourceMappingURL=…`, including inline `data:application/json;base64,…` maps, and writes `sourcesContent` into a project tree (`package.json`, `tsconfig.json`, original paths, `manifest.json`).

- `webpack://`, `~`, and absolute `sources` paths are normalised inside the output root. `..` segments are refused.
- Identical files across chunks are written once (same SHA-256).
- `node_modules` sources are skipped unless `--include-vendor`.
- `--map bundle.js=bundle.js.map` pairs a map when the bundle has no comment.
- URLs are fetched only with `--fetch`, and only for the URLs you named, with a size cap (`--max-bytes`, default 20 MiB).

`manifest.json` records bundle, map, original path, output path, and SHA-256.

Minified fallback:

```bash
cg sourcemaps dist/app.min.js -o out/rebuilt --index --db out/web.db
# nodes from the copied bundle carry attrs.minified = true
```

## Import a proxy export

```bash
cg import-traffic burp.xml --db out/web.db
cg import-traffic zap.har --db out/web.db --source zap
cg import-traffic export.har --db out/web.db --source har
cg import-traffic caido.json --db out/web.db --source caido
cg import-traffic --caido-api http://127.0.0.1:8080/api/requests --db out/web.db
```

`cg import-traffic` (alias `cg proxy-import`) accepts:

- Burp Suite XML (`<items><item>…`, including base64 `request` / `response`)
- OWASP ZAP HAR and exported API JSON
- HAR (`--source har`)
- Caido JSON or HAR, and `--caido-api` **only** when the host is `localhost` / `127.0.0.1` / `::1`

Concrete URLs collapse to templates: numeric ids, UUIDs, and long hex tokens become `{id}`. Each `observed_route` node stores method, a representative status, query keys, body keys, `attrs.source` (`burp` | `zap` | `caido`), and the observed request count. Request and response bodies are not stored.

## Link observed routes to call sites

```bash
cg observed-routes --db out/web.db
cg observed-routes --db out/web.db --json
```

Matching reuses the same path / method rules as `cg link`. The report lists:

- linked frontend call site(s) per observed route
- **observed-but-unlinked** routes: the proxy saw them; the shipped bundle never calls them
- **unobserved** client calls: the bundle calls them; the export has no matching traffic

MCP: `observed_routes()`. CLI flags: [CLI reference](cli.md).

## Client-side source-to-sink flows

```bash
cg client-flows --db out/web.db
cg client-flows --db out/web.db --scan
cg client-flows --db out/web.db --category dom-xss --json
cg live-web --db out/web.db
```

`--scan` re-scans the indexed sources and records flows. `--category` is `all` (default), `dom-xss`, `open-redirect` or `tainted-fetch`.

Sources include `location` / `location.hash` / `.search` / `.href`, `document.referrer`, `postMessage` `event.data`, `localStorage` / `sessionStorage` reads, `document.cookie`, form `.value`, and `URLSearchParams`. Sinks include `innerHTML` / `outerHTML` / `insertAdjacentHTML`, `document.write`, `eval` / `new Function`, `setTimeout` / `setInterval` with a string, `location` assignment / `location.replace` / `window.open`, and `fetch` / XHR URLs.

Each path is `dom-xss`, `open-redirect`, or `tainted-fetch`, labelled `exact`, `resolved`, or `heuristic`, with `file:line` evidence. Assignments through `textContent` or `DOMPurify.sanitize` are not reported.

MCP tools: `observed_routes`, `client_flows`, `live_web` ([MCP server](mcp.md)). The visual view groups `observed_route` and client source / sink nodes and draws `MATCHES_OBSERVED` / `FLOWS_TO`.

## Schema

| kind | id | attrs |
|---|---|---|
| `observed_route` | `observed_route:GET /api/users/{id}` | `source`, `method`, `path`, `status`, `count`, `query_keys`, `body_keys` |
| `client_source` | `client_source:location.hash@src/app.ts:12` | `source_kind` |
| `client_sink` | `client_sink:innerHTML@src/app.ts:18` | `sink_kind`, `category` |

Edges: `MATCHES_OBSERVED` (`http` → `observed_route`), `FLOWS_TO` (`client_source` → `client_sink`).
