# Known limitations

code-graph is beta. This page is the cross-cutting ceiling: how far an answer reaches when the graph is incomplete.
Language gaps are on the language pages, linked at the end.

## Types and dispatch

- Types are flow-insensitive: one type set per variable per function.
- An unresolvable receiver falls back to a unique method name (`heuristic`, with a stoplist).
- A Builder passed as a generic `Builder` parameter loses its model.
- A trait, interface, generic, or virtual call reaches every implementation or override in the graph.
- The walk narrows to the receiver's class only where that type is known: the TypeScript checker, a Python inferred instance, or a Kotlin / Swift / Dart / PHP typed value.
- Generic substitution uses a known type argument: Dart `Box<Engine>().get()`, Python `Box[Engine]().get()`, PHP `@template T` with `@var Box<Engine>` / `class-string<T>` / a constructor `@param T`, and Swift / Kotlin `Garage<Engine>.get()`. An unbound parameter leaves the next call untyped. PHP substitution is docblock-only.
- Dart types `shop.engine().run()` and a local from that chain, and `SubClass.helper()` reaches an inherited static method. Swift types `[Engine].first?.run()` and `items.map { $0.engine() }.first?.run()` when the closure body is a simple call on `$0` or a named parameter.
- A callback passed as a JSX attribute is a reference from the JSX site. It stays unlinked from the component's prop, so a shared component does not become a hub of every call site.

## Gate scenarios

One scenario per index ([gate scenarios](configuration.md#gate-scenarios)).

- The analysis is per function and context-insensitive. Parameters are TOP, except literal-argument method summaries.
- A flag passed as data, or stored on a property (`$this->x`), stays live. That is the conservative choice.
- The same canonical expression is the same atom. Bare null or empty checks assume the inputs are present.
- A branch with more than 12 atoms is assumed feasible.
- Middleware that aborts when a flag is off is not a gate.
- An edge is gated only when the gated function itself makes the reference.

## Runtime behaviour

cg describes the indexed code. It does not model what a process does at run time. An empty answer is not "this never happens".

- Exception propagation and the HTTP status an exception becomes are out of scope. The graph has no throw / catch edges. Whether an uncaught exception is a 500, a logged warning or a retry depends on the framework handler and the environment. The static substitute is the route and its guards: `cg routes` and [inline guards](php.md#inline-guards). Framework error bodies (validation 422, auth 401, 500 pages) stay absent; see [Link, payload, and guards](#link-payload-and-guards).
- Whether a scheduler, a queue worker or cron is running is out of scope. Scheduled and queued work is only what the code declares (`schedule` nodes, entry kind `scheduled` or `queue_job`). `cg writers` and `cg reaches` list `entries:` on each writer. See [Readers and writers specs](cli.md#readers-and-writers-specs).
- Job-queue worker processes are read from Procfile, compose, systemd, supervisor, Horizon and scripts in the repo (`celery worker -Q`, `rq worker`, `dramatiq -Q`, `queue:work`, `messenger:consume`, `huey_consumer`, `arq`, `graphile-worker`). A custom worker CLI (`ak worker` and similar) and Kubernetes / Helm manifests that live outside the indexed tree are not consumers, so a queue they run can show `no_consumer`.
- Environment-specific config values are out of scope. cg reads declared keys and defaults (`.env.example`, `env()` defaults), not the values a deploy injects. `cg downstream` and `config:` / `env:` specs are the static substitute ([configuration](configuration.md)).
- Data-dependent branches beyond the indexed gate scenario are out of scope. One scenario per index decides which edges are dead; a value that arrives only at run time stays live. See [Gate scenarios](#gate-scenarios).

## Index and answers

- A missing toolchain degrades that language: `skipped`, or `heuristic` when the exact indexer is absent. The rest of the index still runs. `cg detect` lists Swift from sources and Xcode / SwiftPM manifests even then; `modes.swift.exact` is `unavailable` when the index would stay heuristic.
- Localization keys are literals only. `String(localized:)`, `NSLocalizedString`, `R.string.name`, `@string/name`, and `t("key")` / `$t("key")` become `USES_I18N`. A template, a concatenated string, or a variable is not a key. `Text("key")` links only when that key is defined in an Apple catalog. Locale JSON is read under `locales`, `locale`, `i18n`, `lang`, `langs`, `translations`, or `messages`, and only when the file or its parent is a locale code.
- `cg coverage` and the MCP `coverage` tool print the mode, the reason, and an install hint ([Completeness](completeness.md)).
- Route lists, caller lists, `reaches`, `tests`, and plan checks add a `coverage note:` when a blind spot or an unindexed file in the answer's languages and directories could affect them.
- Empty replies and unknown symbols end with a coverage line. MCP replies carry a `completeness` object.
- Blind-spot detectors are the list in [blind spots](completeness.md#blind-spots).
- Code generated at build or run time, and files outside the indexed root, are absent from the graph and from that list.
- Generated or copied files need a marker from [Generated files](generated.md): gitattributes, a banner, or a known build path. A generator with none of those is source until `generated.paths` names it.
- A database connection chosen at run time from data (`Book::on($tenant->connection)`, a name read from a request or a property set in a constructor from an unknown source) is `?` on the table and column edges; `--connection ?` lists them. A name built from a parameter or a local is `?` too. Read / write replicas (`read` / `write` hosts inside one connection) are one connection.
- Dangling symlinks are skipped with a per-file warning. The TypeScript walker does not follow symlinked directories.
- References taken from a SCIP index are attributed to the nearest enclosing definition by source range.
- Go is a language plugin: heuristic by default when `go` or `scip-go` is missing, exact with scip-go when both are installed (`CG_GO_SCIP=0` turns exact mode off). net/http, Gin, Echo, and Chi routes and guards, GORM / sqlc tables, Wire / fx `BOUND_TO`, cobra / cron entry points, HTTP clients, Go tests (`httptest` `TEST_HTTP`), and subprocess tests that start the project CLI (`exec.Command`, `go run ./cmd/x`) are extracted from the syntax trees ([Go](go.md)). Fiber, Beego, Buffalo, ent, Bun, and `database/sql` / sqlx beyond sqlc are not. sqlc table edges come from the query files because generated `*.sql.go` is treated as generated. Java is a language plugin ([Java](java.md)): heuristic by default, exact with scip-java when `CG_JAVA_SCIP=1` (one run shared with Kotlin). Spring facts are extracted with Kotlin from the shared JVM module.
- A Node program name known only at run time (`${program}-${subcommand}`) is not linked; `process_runs` counts it as `dynamic_program`. `#[rstest]` and `#[test_case]` stay one test node per function.
- C heuristic `#if` evaluation uses `-D` flags, CMake compile definitions and simple `#define`s. A macro that is absent from those sources stays unknown, and a function-like or computed `#define` is not expanded. Platform macros (`_WIN32`, `__linux__`, …) stay target-based even when a host compile database defines them.
- TypeScript `memo` / `forwardRef` wrappers are followed when they name a local function or wrap another of those calls. A component built by an unknown helper stays a variable.

## Link, payload, and guards

- `cg link` matches method and path ([cross-repo link](architecture.md#cross-repo-link)). Nest DTO fields and Fastify schema fields are stored and are not compared. Laravel FormRequest and inline validation keys, Elysia body schemas, and client body or query keys are compared when the route has a request schema.
- An endpoint whose origin was not traced matches by suffix at `heuristic`.
- PHP outbound HTTP covers Laravel `Http` / `Factory` / `PendingRequest` and Guzzle. Symfony HttpClient, `curl_*` and `file_get_contents` are not client endpoints. A base URL that does not resolve is kept (`origin_kind` `unknown`, `heuristic`) and is not matched by host. The sample base comes from `.env.example` or an `env()` default; `.env` is not read. A client verb `ANY` matches only when one route fits the path (`heuristic`).
- Mail and SMS API clients (`external:saas:<provider>`) are found when the client is built and used in one file. A client created in a factory and passed in is not followed, a `send()` on an untyped receiver is not guessed, and Laravel mailers other than `mailgun` / `postmark` / `resend` / `ses` are skipped (SMTP is a separate system).
- Push, Firebase, Kubernetes, Docker and key-management clients (#42 part 3b) are found by regex on the client built and used in one file. Firebase server SDKs only: browser and mobile client SDKs are not systems. A Firebase init in another file is used only when every init in the project agrees on the credential, a collection, vault or secret name that is not a literal or env key is left off the node id, and a Kubernetes or Docker client passed in from a factory is not followed. A kubeconfig, service-account or key path written in the code is a `credential_source` of `file` with no `CREDENTIAL_FROM`. Left out: Rust, Kotlin, Swift and Dart SDK libraries (`aws-sdk-*`, `google-cloud-*`, Firebase Android / iOS, Soto, `firebase_*`), Expo push from Python and PHP, and AWS KMS or GCP Secret Manager from PHP beyond the call shapes above.
- TS Node HTTP clients: `http` / `https` options must be an object literal (or a const object) with a readable `hostname` / `host`; `undici` `Client` / `Pool` are followed when built from a variable or class field initialiser; `agent`, `socketPath` and raw `net` / `tls` sockets are not. A host that is not a literal, `process.env` value or const map is a `ts_unrecognised_http_client` blind spot.
- Payload checks run for a single route match ([payload / field check](architecture.md#payload--field-check)). Ambiguous matches are skipped. An opaque or partial body (a spread, `Object.assign`, `FormData`, a value built in another function) does not produce `request_missing_required` or `request_unknown_field`. `sometimes`, `nullable`, and conditional rules do not count as missing. A route parameter is not a body or query key. A Laravel handler's query / body reads count as known keys ([which reads](php.md#request-keys-the-handler-reads)), and an unknown query key is `low` and only reported when the route has explicit validation. An Elysia model-map value is followed through one const hop (same module or one import / re-export); a longer chain or a computed map stays unknown, and an unresolved Elysia model name is not an empty schema.
- Response checks use the same single-route match. Elysia `response:` and Laravel `response()->json([...])` / `JsonResource::toArray()` are the recorded server shapes, besides Django schemas. PHP and TypeScript clients record the response keys they read; Dart already did. A decoded body passed on unchanged (`return $res->json()` with no key read) records no keys and raises no issue. Runtime-only shapes (`array_merge` of unknown arrays, spreads) are left out. Helper expansion for a decoded PHP or TS body is one call level, the same as request-key helpers.
- Webhook receivers include Cashier `handle<Event>` methods on a `WebhookController` subclass, spatie/laravel-webhook-client jobs and profiles (a custom validator only when that class checks a signature), verifying middleware by alias, class name or body, Kotlin `when` and Rust `match` on an event header or field, signature headers named by a constant in the same class or module or an import, spatie route attributes, and dotted plugin `router.post("name.action")` paths ([Webhook verification](protocols.md#webhook-verification)). A sender that reads its event from a stored subscription sends the events the repo declares (validation enum or list, config, seed data) and keeps `{event}` when none is declared; subscriber URLs in seed data, config and `.env.example` pair with routes in `cg link`; a callback URL built from the app's own base becomes `REGISTERS_CALLBACK`; and a payment webhook dispatched through a driver resolved at run time takes its checks and events from every implementation of the method. A callback URL built in a helper the function only calls, and drivers that share no interface or base class, are not followed.
- Server shapes are the declared schema or a returned literal (`response()->json([...])`, `JsonResource::toArray()`, Elysia `response:`). Framework error bodies (validation 422, auth 401, 500 pages) are absent unless the route declares that status.
- Enum checks need `choices=` or a `Literal` / `Enum` annotation.
- A route guard is a fact the framework plugin recorded on the route: middleware, Nest guards, `Depends`, `auth=`, permission classes, axum `route_layer` / extractor auth, actix-web `wrap` / `guard`.
- GraphQL nested selections (`book { author }`) become `Book.author` only when the schema maps `book` to `Book`. A parent type that is unknown stays a root-field request only. Federation `_entities` / `_service` are endpoints only when the schema declares them.
- Laravel checks the action runs before its own work are inline guards, printed under `guards:` as `inline:`. That includes `authorize`, `Gate` with an abort, `abort_if` / `abort_unless` with a permission, a FormRequest `authorize()` that returns more than `true`, `$this->middleware(...)` / `HasMiddleware::middleware()` on the controller (`only` / `except`, including resource and invokable actions), a project check that rejects or whose result the caller aborts on, and a shared-secret `hash_equals` or `===` of `config()` / `env()` against a header or input. A discarded `can()` / `Gate::allows()` result, a check after a write, and a `===` between two request values are not guards. A check in a branch is `conditional`. See [PHP](php.md#inline-guards).
- A check inside the handler in other frameworks (`if (!req.user)`, `request.user.is_authenticated`) is not a guard.
- Project-wide defaults are not copied onto each route in `cg routes`: Laravel kernel groups, Django `MIDDLEWARE`, DRF `DEFAULT_PERMISSION_CLASSES`. (`cg surface` reads DRF, Laravel and Nest defaults itself; see [Attack surface](#attack-surface).) Controller `$this->middleware(...)` and `HasMiddleware::middleware()` are copied onto that controller's routes as inline guards.
- `cg routes --unguarded` hides a route with an unconditional inline check. `--unguarded --strict` uses route guards only. Preset lists decide which middleware names count as auth ([framework presets](configuration.md#framework-presets)).
- A project-specific guard name counts when it matches `auth.extra_patterns` or `--auth-pattern`.
- A sent-but-not-forwarded key is an object literal passed to a helper whose request keys are known, one call level deep. Spreads, runtime keys, and opaque objects are omitted, so no gap is reported for them.
- A realtime subscription wrapper (the channel is a parameter of the function that calls `echo.private(name)`) is expanded at its call sites, with one extra wrapper level. A third level, a call-site argument that is not a literal or template (a runtime value), a wrapper stored in an object or passed as a callback, and pusher-js `subscribe` wrappers stay unresolved: no `channel_sub` is emitted and `cg coverage --details` counts the call site.
- Broker wrappers are followed one call level when the wrapper forwards or prefixes a topic parameter. A topic built two helpers away, or a wrapper stored only as a callback, stays unresolved. Config resolution reads `application.yml` / `application.properties`, Helm `values.yaml` and example env files; `.env` is never read. An IaC handler that does not match a function name is attached to the IaC file node.
- Raw WebSocket message names use the dispatch keys `type`, `event`, `kind` and `op`. A `switch` on another field is ignored. SSE records named `event:` values and `addEventListener` names; the default `message` event stays on the connection. SignalR, Phoenix and Action Cable extraction covers the JS / TS client APIs listed in [protocols](protocols.md); C# hubs, Elixir channels and Ruby Action Cable servers are not read. A Socket.IO receive wrapper in Dart / Kotlin / Swift (`socket.on(event, handler)` whose event is a parameter) expands one call-site level when the event is a literal.

## Attack surface

- `cg surface` reads recorded facts plus a regex pass (`insecure_transport`) over source and config files. The pass finds disabled TLS and SSH host-key verification, plaintext gRPC channels, `postMessage` `'*'`, wildcard `externally_connectable`, and Electron `webPreferences`. It reads text, not types: a flag set through a variable, a wrapper, or a non-literal target is not seen, and a gRPC target that is not a literal is counted but not reported. Test files are skipped and counted. `.env` files are never read. Numeric validation limits are not detected yet.
- `ssrf` is a text-level taint walk per function (`cg_code_graph/ssrf_input.py`), not a type analysis. It detects request input (Express / Nest / Next / h3 / Hono / Elysia, Laravel / `$_GET`, Django / Flask / FastAPI parameters) that picks the host or the whole URL of `fetch` / axios / got / undici / node http, Laravel `Http` / Guzzle / curl / `file_get_contents`, and requests / httpx / aiohttp / `urlopen` calls, and DNS lookups of input; it follows local variables, template / concatenation / `sprintf` / `new URL` / `urljoin`, and one helper level through a `CALLS` edge. It does not follow a value through a second helper, a class field, a queue or a database, an assignment that spans several lines, or a client built elsewhere (`axios.create`, a Guzzle `base_uri`), and an SDK `endpoint` / bucket host from input is not read. A value that passes through the result of a call is still tainted when the input is only an argument of that call (an OAuth client building an authorization URL from its own settings is reported). An allow-list is recognised as a comparison with a constant or a name containing `allow` / `trusted`, or a `startsWith` / `startswith` / `str_starts_with` check against a literal `http(s)://` prefix, before the call; a regex test is not seen, so a validated call can still be reported. A value wrapped in `realpath` / `basename` / `intval` / `(int)` / `parseInt` / `Number` / `int` / `float` is not a URL. Nuxt `server/` handlers give facts but no entry points, because they are not modelled as routes.
- `hardcoded` sees the credentials the external-system and SDK extractors flag as literal, DSNs with a password, and Laravel config literals. A literal in a Python or TypeScript settings value that no extractor ties to a system is not reported, and the config check is by key name (`password`, `token`, `secret`, `*_key`). Not reported either: a `getenv('X') ?: 'literal'` default outside Laravel config, a secret in a plain JavaScript config object (`cookieSecret`), and a test account in client code. The [validation log](validation-log.md#attack-surface-47) lists what the three vulnerable demo apps document and `cg surface` misses.
- `plaintext` needs a known non-loopback host and `tls=false`. A host from an environment variable - `unguarded` and `unverified` follow the guard facts of [Link, payload, and guards](#link-payload-and-guards), refined by `cg surface` (unless `--strict`) with: a Django REST framework `REST_FRAMEWORK` default permission class, Laravel global and group middleware (`app/Http/Kernel.php`, `bootstrap/app.php`), a Nest `APP_GUARD` and `@Public()`, an Express `app.use(auth)` that comes before the route and matches its mount path, a check in the first statements of a handler or of a Socket.IO connection (a session, token, role or permission test, a `getServerSession` call, a `403` / `401` response), and a table of public-by-design routes ([Attack surface](surface.md#public-by-design-routes)). Only a check that the index recognises counts; any other middleware or a call that merely looks like a check (`checkAuth()` in a name, a GraphQL endpoint, a webhook receiver whose verification is not recognised) makes the finding `heuristic` and low severity. Express `session()` alone is not authentication. Protocols that record no guards show `unchecked` and are never reported unguarded. Not seen: a check beyond the first 14 lines of a handler or in a helper two calls away, a check in another file reached through a wrapper, a per-object permission test, a role check on a route that already has a login guard, tRPC procedure middleware, and a setting such as netbox's `LOGIN_REQUIRED` that decides at run time. On the sampled corpora the findings that remain after these rules are low severity and mostly false positives or unclear ([validation log](validation-log.md#part-2d-unguarded-precision-index-time-fingerprints)), so treat `unguarded` as a list to review, not a gate. File-per-page PHP apps have no modelled routes and show no inbound surface.ct many false positives on large apps. File-per-page PHP apps have no modelled routes and show no inbound surface.
- `tls-off` reports the code path, not whether it is reached: `verify=False` behind a user option is reported, as is a `StrictHostKeyChecking=no` in a conditional. Python text inside docstrings, triple-quoted strings and import lines is skipped. `plaintext` and `hardcoded` also read example env files (`.env.sample`, `.env.example`), so a placeholder DSN there is reported; a plain `http.createServer` is not a plaintext finding.
- The redaction marker is `redacted:hmac:<8 hex>`, an HMAC-SHA-256 of the value keyed by a per-graph salt (meta `redact_salt`). It tells two values apart within one graph, and a common password cannot be recognised from it without the salt, which is in the same database. It is not comparable across graphs: the same secret gives different markers in two graphs, and a `cg link` combined graph keeps the markers of its sources without a salt of its own, so cross-repo comparison of fingerprints is not supported. A fixed-width marker of 8 hex characters is short: it can collide, and it is a hint, not an identifier. Example DSNs in doc comments are redacted like any other URL password.
- Follow-ups that stay open: Nuxt / h3 file-based entry points; multi-line assignments in the PHP and Python regex flow of the SSRF pass; SDK endpoint and bucket-host sinks; file-per-page PHP routes; taint through the result of a call.
- On a combined graph two repos naming the same external address share one node, so a credential literal recorded on the node belongs to the first repo; literal credentials passed at a call site keep their own repo and file.

## Plans, value facts, and the visual view

- Plan completeness rules are the named set: writers, readers, callers, clients, mirrors, identity columns, text mentions, and declared precedents. Anything else needs a plan entry or a `precedents` regex ([Planned changes](plans.md)).
- `role: guard` sees a graph read of the declared column by the guard method or a direct callee. Whether that branch blocks the path is left to the reader.
- `--verify` reports changed and unchanged spans against the baseline, plus the planned edges. The free-text `intent` stays with the reviewer.
- External clients come from the snapshot file. Private repos are not indexed for that list.
- Findings come from a hand-refreshed snapshot of issue evidence lines, mapped to the innermost function span.
- Plan text mentions match exact names (identity columns, relation names) inside `plans.text_mention_dirs`.
- Mass-assignment column writes (#177) take their keys from FormRequest `rules()` and inline `validate([...])`: keys added at run time (`$data[$field] = ...` in a loop, `Arr::only($data, $allowed)` with a computed list), model mutators and `$casts` that write other columns, and `rules()` that is not a returned array literal are not followed. `$request->all()` / `input()` is `heuristic` and uses `$fillable` (there is no filter by rules). `new Model($data)` counts only when the same function calls `save()` on it. Other frameworks (Django `Model.objects.create(**form.cleaned_data)`, Rails strong params) are not covered.
- Value-fact concept match is the head word of the target, or of the first source key. `--within` is a substring filter ([Value facts](value-facts.md)).
- The "returns" form treats source order as fallback order. Locals keep their last assignment. Helper inlining stops at depth 4.
- A setting → API response → client chain is not followed. Response fields are not nodes.
- The visual view is comfortable at a few hundred nodes. Above about 1,500 it keeps the closest ones (`truncated`). The server binds to localhost and has no auth ([Visual view](viz.md)).


- Settings accessors (#181): keys built at run time are counted as dynamic, not linked; accessors that reach the store through more than one helper must be listed in `.cg.yaml`. HTTP wrappers (#119): wrapper detection is by source pattern; calls with a URL that is a variable are not recorded.

## Local IPC

- Node `cluster.fork()` links primary / worker messages only when the same file splits on `cluster.isPrimary` / `cluster.isMaster` / `cluster.isWorker`. A fork with no such split is counted as `cluster_split_unresolved` and stays unlinked.
- Android content-provider calls need a `content://<authority>` URI whose authority is a literal, `Uri.parse` / `Uri.withAppendedPath` / `ContentUris`, or a local assigned one of those in the same function. An authority built at run time is not linked.
- Android Messenger sends link only when the client `bindService`s that in-repo service. `WHAT` must be a literal or an integer constant; otherwise the send uses the service catch-all endpoint. A Java anonymous `Handler` in a field initialiser is not a node, so the receiver is the nested or named `handleMessage`.
- Dart isolate inbox links (`isolate:<entry>:in`) need the entry to send its own `SendPort` back and the parent to take that first reply (`await port.first` / `StreamQueue.next`) before `send`. A `SendPort` obtained another way is not treated as that isolate's inbox.

## State tracking

- Kotlin `$name` / `${expr}` inside a string, and a field used through an extension receiver, record `READS_PROP` / `WRITES_PROP`. A name that is not a stored property or Compose local of the enclosing declaration binds nothing.
- Swift `@AppStorage` / `@SceneStorage` keys are literal strings. A key built from a constant or a variable is not linked with `SHARES_STORAGE`.
- `cg lint async-state` findings stay heuristic. Precision samples live in `tests/async_precision_fixture` (invented). A cache key or echo guard that a helper builds in another function is not followed.

## Protocol links

- gRPC / Thrift `schema_mismatch` compares the request type names recorded from `.proto` / `.thrift` contracts. A type that lives only in generated code, or a field-level incompatibility with the same type name, is not flagged. See [Protocol links](protocols.md#rpc-contracts).
- A `.proto` / `.thrift` file outside the indexed root is read from parent / `buf` / sibling git checkouts and `.cg.yaml` `protocols.contracts`. A remote module that is not on disk is not fetched.

## Language pages

| area | page |
|---|---|
| Python roots, references, routes | [Python](python.md) |
| PHP properties | [PHP](php.md) |
| TypeScript servers | [TypeScript / JavaScript frameworks](ts-frameworks.md) |
| Rust, C, C++ | [Rust, C and C++](native.md) |
| Kotlin | [Kotlin](kotlin.md) |
| Java | [Java](java.md) |
| Swift | [Swift](swift.md) |
| Go | [Go](go.md) |
| Platforms and variants | [Platforms](platforms.md) |
| Channels and tests | [Channels and tests](channels-and-tests.md) |
| Protocols | [Protocol links](protocols.md) |
| Bridges | [Web / native bridges](bridges.md) |
