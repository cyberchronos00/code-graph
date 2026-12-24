# TypeScript / JavaScript frameworks

What NestJS, Next.js, Astro, Angular, Svelte / SvelteKit, Express-style routers and React Router / Remix add on top of the TypeScript plugin. They share
one program with the Nuxt layer, so aliases and types go through the checker. Plain JavaScript
(CommonJS or ESM, with or without `jsconfig.json`) is indexed with `allowJs`. Samples:
`examples/bookstore-nest`, `bookstore-next`, `bookstore-express`, `bookstore-angular`, `bookstore-svelte`. Without a root tsconfig, the
program is the per-package `tsconfig.json` next to a `package.json` one or two levels down, plus
a `tsconfig.json` in `src/`, `app/`, `lib/` or `web/` without one. The extractor runs under Node.js 20+ or Bun ([Installing and updating cg](install.md#javascript-runtime)).

Several layers can run on one project. The shared post-pass (env, ORM tables, in-repo links)
runs once, after the last of them. Extractor facts are described values; the Python plugins
resolve them.

## NestJS

Detect: `@nestjs/core` or `@nestjs/common`, or `nest-cli.json`.

| feature | graph |
|---|---|
| modules | `@Module` → BINDS / REFERENCES, `attrs.nest_module`. `RouterModule.register` prefixes |
| routes | `@Controller(prefix \| {path})` + `@Get` / `@Post` / `@Put` / `@Patch` / `@Delete` / `@All` / `@Head` / `@Options` → `route:<METHOD> <uri>` (entry `http_route`) with ROUTES_TO the handler. `setGlobalPrefix(p, {exclude})`. `enableVersioning` URI (`/v1/...`, `defaultVersion`) and `@Version`. Header / media-type versioning stays in `attrs.version`, not the path |
| DTOs | `@Body() dto: CreateXDto` / `@Query() q: XQueryDto` → `attrs.body_dto` / `body_fields`, `query_dto` / `query_fields` (`?` marks optional) |
| enhancers | `@UseGuards` / interceptors / pipes / filters, `APP_GUARD`, `useGlobalGuards` → `attrs.guards` and USES_MIDDLEWARE |
| DI | constructor and `@Inject()`. Providers: class, `useClass`, `useExisting`, `useFactory` (the class it constructs), `useValue`, `ClientsModule.register`. INJECTS, CALLS `via: nest-di`, BOUND_TO from an abstract token to the provider. Library tokens (`ConfigService`, `JwtService`) are external |
| GraphQL | `@Resolver` + `@Query` / `@Mutation` / `@Subscription` → `route:GRAPHQL Query.<name>`; `@ResolveField` on `@Resolver(() => Book)` → `route:GRAPHQL Book.<name>`. `@UseGuards` is copied onto the route |
| other entries | `@Cron` / `@Interval` / `@Timeout` → `schedule:`; BullMQ `@Processor` + `WorkerHost.process`, Bull `@Process(name)` → `job:<queue>`; `@OnEvent` (string, array, or `{name}`, including a project decorator of that name) → `listener:` with `event:<name>`; `@MessagePattern` / `@EventPattern`, `@SubscribeMessage` (gateway namespace), `@GrpcMethod` → `message:<transport>:<pattern>`; nest-commander `@Command({name})` → `command:nest:<name>` (operator-only) |
| producers | `queue.add` on `@InjectQueue`, `EventEmitter2.emit`, `ClientProxy.send` / `emit` → DISPATCHES. An outgoing `message:` node when the handler lives in another service |
| data | TypeORM / MikroORM / sequelize / Mongoose → MAPS_TO_TABLE. Prisma, Drizzle, Kysely, knex → READS_TABLE / WRITES_TABLE |
| config | `process.env.X`, `ConfigService.get`, `registerAs` → `config:ns.key` |

Tokens: class types, `@Inject('TOKEN')` / `@Inject(SYMBOL)`, `@Dependencies(A, B)` in JS.
Providers are found in module arrays, spread arrays, custom-provider files and dynamic
`forRoot()`. Library providers (`ConfigService`, `JwtService`, `@InjectX()`, tokens
imported from packages) count as external. The GraphQL route's protocol twin is
[Protocol links](protocols.md).

## Next.js

Detect: `next` or `next.config.*`.

| feature | graph |
|---|---|
| app router | `page.tsx` → `page:` (`attrs.uri`). Layouts / loading / error are `ui_global` with USES_LAYOUT. `route.ts` exports `GET` / `POST`, including `withX(handler)` and re-exports |
| segments | `[id]` → `{id}`, `[...slug]` → `{slug*}`, `[[...slug]]` → `{slug*?}`, route groups `(x)` and parallel slots `@x` dropped, intercepting `(.)x` / `(..)x` resolved to the intercepted path (best effort), `_private` skipped |
| pages router | `pages/**` minus `_app`, `_document`, `_error`. `pages/api/**`: method from `req.method === 'X'` or `switch (req.method)` (also `const { method } = req`), else `ANY`. `getServerSideProps` / `getStaticProps` / `generateMetadata` are reached from the page |
| server actions | `'use server'` → `route:ACTION <file>#<fn>`. Client components CALLS them |
| middleware | `middleware.ts` / `proxy.ts` `config.matcher` → USES_MIDDLEWARE (`resolved`). A regex or no matcher links every route (`heuristic`) |
| clients | `fetch`, axios (`post` / `put` / `patch` take the body from the second argument; `get` / `delete` / `head` / `options` and `request({ method, url, data, params })` take `data` as the body and `params` as the query, module or instance), `ky` (+ `ky.create({prefixUrl})`), `ofetch` / `$fetch` (+ `.create`), `useSWR(key)`, OpenAPI `this.request({path, method})` and `__request(OpenAPI, {method, url})`, Node `http` / `https` `request` / `get` (options object, URL string or `new URL`), `undici` (`request`, `fetch`, `Client` / `Pool` `.request({path, method})`) and `got` (`got(url)`, `got.post`, `got.extend({prefixUrl})`), with a host from a literal, `process.env.X` or a const map (`HOSTS[env]`, one endpoint per value, `heuristic`). A file that imports one of those clients (or `node-fetch`, `superagent`, `needle`, `phin`, `request`), calls it and makes no endpoint is the `ts_unrecognised_http_client` blind spot Same-repo calls are MATCHES_ROUTE (`attrs.in_repo`) |
| links | `<Link href>` from `next/link` → NAVIGATES_TO (`via: link`), beside `router.push` / `replace` |
| config | static `basePath`; literal `rewrites` as `uri_variants`. `NEXT_PUBLIC_*` (and `VITE_`, `NUXT_PUBLIC_`, `REACT_APP_`, `EXPO_PUBLIC_`, `PUBLIC_`) is `attrs.public` |

## React Router and Remix

Detect: `react-router`, `react-router-dom`, `@react-router/*` or `@remix-run/*` in `package.json`, or
`react-router.config.*`, or `app/routes.ts`. Framework mode when `@react-router/dev` or `@remix-run/dev`
is present. A literal `appDirectory` in `react-router.config.*` is the app directory (default `app`).
Sample: `examples/bookstore-react-router`.

| feature | graph |
|---|---|
| code routers | `createBrowserRouter` / `createHashRouter` / `createMemoryRouter` / `useRoutes`, and `<Routes>` / `<Route>` (also `createRoutesFromElements`). Nested `children`, `index`, `path` joined with the parent. `page:react-router:<path>` (`attrs.route` in colon form, `uri`, `framework: react-router`, `router: code`, entry `ui_page`) RENDERS `element` / `Component`. `lazy: () => import(...)` resolves the module |
| file routes | `app/routes.ts` helpers `route` / `index` / `layout` / `prefix`, and `flatRoutes()` file conventions (`books.$id`, `_index`, `$` splat, `_` pathless layouts, `($param)` optional segments, `[.]` escapes, `route.tsx` folders). `page:<file>` like Next.js, `attrs.router: framework`, page line 1 |
| layouts | `root.tsx` and layout routes → `layout:` (`ui_global`). Pages USES_LAYOUT. Framework id `layout:<file>`. Code layout id `layout:react-router:<path>` |
| loaders | Framework mode: `loader` → `route:GET <uri>`, `action` → `route:POST <uri>`, ROUTES_TO the function (entry `http_route`). The same action also gets `route:PUT` / `route:PATCH` / `route:DELETE` when a form or fetcher uses that method. The page CALLS them (`via: loader` / `action`). `clientLoader` / `clientAction` stay CALLS and are not routes. A code-router loader / action is a client CALLS only |
| navigation | `<Link to>`, `<NavLink to>`, `<Navigate to>`, `navigate()` from `useNavigate()` (including an import or local alias), and `redirect()` → NAVIGATES_TO (`via` `link` / `navigate` / `redirect`). A relative `to` resolves against the route module that owns the call, including `..`. `navigate(-1)` is a history delta and is ignored. A template literal with a param becomes `{param}`. A miss stays in `nav_unresolved` (coverage). Next.js `<Link href>` uses the same JSX handling |
| forms | `<Form>`, `fetcher.Form`, `fetcher.load` / `fetcher.submit`, `useSubmit()` → `http:<METHOD> <uri>` + HTTP_CALLS. The default method is GET. An omitted action is the current route URL. A relative action resolves the same way as `to`. `<Form method="delete">` (and put / patch) matches the action route. Framework mode matches these to the loader / action route (MATCHES_ROUTE, `attrs.in_repo`). A Next.js app that only depends on `react-router` and has no routes is not reported as React Router |

## Angular

Detect: `@angular/core` in `package.json`, or `angular.json`. `cg coverage` reports `frameworks: angular` and presets `common, typescript, angular`. `.ts` files stay `typescript`. Sample: `examples/bookstore-angular`. Templates (`.html` and inline `template`) are scanned without extra npm packages.

| feature | graph |
|---|---|
| components | `@Component({ selector, templateUrl \| template, imports })` → class node with `attrs.selector`. Standalone `imports` → REFERENCES. `@NgModule` `declarations` / `imports` / `exports` / `bootstrap` → REFERENCES, `providers` → BINDS |
| shell | `bootstrapApplication(App)` or `@NgModule({ bootstrap })` marks the root component `ui_global`. Pages USES_LAYOUT it |
| router | `Routes` from `provideRouter(routes)`, `RouterModule.forRoot` / `forChild`. Nested `children`, `loadChildren: () => import(...).then(m => m.X)` (prefix applied; a feature module's `forChild` table is followed), `loadComponent`, `redirectTo`. `**` is a catch-all and is not a page when it only redirects. `:id` → `{id}`. Page id `page:angular:<path>` (`attrs.route` in colon form, `uri`, `framework: angular`, `guards`, `resolvers`, entry `ui_page`) RENDERS its component (`loadComponent` resolved) |
| guards | `canActivate` / `canMatch` / `canDeactivate` / `canActivateChild` → `attrs.guards`; `resolve` → `attrs.resolvers`. The page CALLS them |
| templates | component tags matching a `selector` → RENDERS. Event bindings `(click)="save(b)"` → CALLS the component method at the template line. `{{ }}` and `[prop]` → reads. `@for` / `*ngFor` locals stay in scope. `routerLink="/x"` and `[routerLink]="['/books', b.id]"` → NAVIGATES_TO (`via: link`) through `ts/nav.py` |
| navigation | `router.navigate([...segments])` (array joined to a path) and `router.navigateByUrl('/x')` → NAVIGATES_TO (`via: navigate`). `relativeTo` stays unresolved |
| HttpClient | `http.get<T>(url)`, `post` / `put` / `patch` / `delete`, `request(method, url)` → `http:<METHOD> <path>` + HTTP_CALLS (`client: angular-http`). Base URLs from a service field or `${environment.apiUrl}` use `environment.ts` values; `angular.json` `fileReplacements` contribute the other values. Functional `withInterceptors` and class `{ provide: HTTP_INTERCEPTORS, useClass }` interceptors are `attrs.interceptors` on the call and the endpoint. `cg link` pairs these with a backend (`MATCHES_ROUTE`) |
| DI | `@Injectable({ providedIn })`, `providers: [{ provide: X, useClass \| useExisting \| useFactory \| useValue }]`, `InjectionToken`, `inject(X)` in fields and functions, constructor types → INJECTS. BOUND_TO (`via: angular-di`) from an abstract token to the provider |
| tests | Jasmine / Karma (`karma.conf.js`, `jasmine` types), Jest (`jest-preset-angular`) and Vitest labelled by framework. `TestBed.createComponent(X)` → TEST_USES. `HttpTestingController.expectOne(url)` is recorded on the test (`http_expects`) and TEST_HTTP to the client endpoint, not a server route |

## Svelte and SvelteKit

Detect: `@sveltejs/kit` in `package.json` or `svelte.config.*` → `sveltekit`. `svelte` alone (no Kit) is plain Svelte: `.svelte` components, no file routes. `cg coverage` reports `frameworks: sveltekit` and presets `common, typescript, sveltekit`. Sample: `examples/bookstore-svelte`. `.svelte` files are counted under `typescript`.

`.svelte` files become virtual TypeScript at their real lines. Instance `<script>` and module `<script context="module">` / `<script module>` stay in place (`lang="ts"` or JS). The virtual suffix is `.svelte.cg.ts`, so a real rune module `cart.svelte.ts` stays ordinary TypeScript. Template expressions, `on:click` / Svelte 5 `onclick` handlers and component tags are stubs. References stay on the component, page or layout node.

When `.svelte-kit/` is missing, `$lib` maps to `src/lib` (or `kit.files.lib`) and `kit.alias` is read from `svelte.config.*`.

| feature | graph |
|---|---|
| pages | `src/routes/**/+page.svelte` (or `kit.files.routes`) → `page:<file>` (`attrs.route`, `uri`, `framework: sveltekit`, entry `ui_page`) |
| layouts | `+layout.svelte` → `layout:` (`ui_global`). Pages `USES_LAYOUT` every enclosing layout |
| segments | `[id]` → `{id}`, `[...rest]` → `{rest*}`, `[[opt]]` → `{opt?}`, `(group)` dropped, `[id=matcher]` → `{id}` |
| load | `+page.ts` / `+layout.ts` `load` and `+page.server.ts` / `+layout.server.ts` `load`: the page `CALLS` them (`via: load` / `server-load`). `fetch` inside `load` uses the existing client handling |
| endpoints | `+server.ts` `GET` / `POST` / `PUT` / `PATCH` / `DELETE` / `HEAD` / `OPTIONS` / `fallback` → `route:<METHOD> <uri>` `ROUTES_TO` the handler (entry `http_route`; `fallback` is `ANY`) |
| actions | `export const actions` in `+page.server.ts`: `default` → `route:POST <uri>`, a named action → `route:POST <uri>?/<name>` |
| hooks | `hooks.server.ts` `handle` and `sequence(...)` → `USES_MIDDLEWARE` on every route and page (`heuristic`). `handleFetch` is recorded on the hooks module |
| components | `<BookCard />` → `RENDERS`. Imports between `.svelte`, `.ts` and `.svelte.ts` resolve |
| navigation | `goto('/x')`, `redirect(303, '/x')` and `<a href="/books/{book.id}">` → `NAVIGATES_TO` through `ts/nav.py` |
| forms | `<form method="POST" action="?/checkout">` and `use:enhance` → `HTTP_CALLS` the action route (`MATCHES_ROUTE` in the same repo) |

Svelte 5 runes (`$state` / `$derived` / `$props` / `$effect`) read as plain calls. `+error.svelte`, `prerender` / `ssr` options and param matcher bodies are not modelled.

## Express, Koa, Fastify, Hono, Elysia

Detect: `express`, `koa`, `@koa/router`, `fastify`, `hono`, `elysia`. Router values are followed
across `import` / `require`, `module.exports` and factories. A parameter typed
`FastifyInstance` / `Router` / `Hono`, or an untyped parameter that receives a literal path,
counts. A plugin RPC registration `router.post("github.webhooks", handler)` (a dotted literal with no
leading slash, not an HTTP path) is `POST /github.webhooks` at `heuristic` with `attrs.plugin_rpc`,
including when `router` is an untyped parameter. `router.post("/orders")` and `router.post("/acme.events")`
stay HTTP routes and do not gain `plugin_rpc`. `elysia` is its own framework label and uses this router layer.

| feature | graph |
|---|---|
| routes | `.get` / `.post` / …, `.route(path).get`, `fastify.route`, `hono.on`. `:id` → `{id}`, `:p+` / `*name` → `{p*}`, `*` → `{p*?}`. `for…of`, `.forEach` and `.map` over a literal array of strings or object literals (or a `const` array in the same file) are unrolled: the loop variable is substituted into a computed method (`router[r.method]`, `app[m]`), the path (property, template, `+`), middleware and handler, including Fastify `{ method, url, handler }`. Each route carries `attrs.unrolled_from` (`file`, `line`, `binding`); `cg routes` marks it `(unrolled: r = …)`. More than 64 combinations, or a loop over data cg cannot evaluate, stays an `express_loop_routes` blind spot |
| mounting | `.use`, `lazyUse`, koa `.routes()`, `fastify.register({prefix})`, `hono.route`, `basePath`, `routes(app)` |
| handlers | functions, `controller.method`, `exports.x`, wrappers (`asyncHandler`), lazy `require()` registries |
| middleware | route middleware, `preHandler` / `onRequest`, fastify `addHook`, `.use` registered before the route in the same file, middleware passed with a mount → `attrs.middleware` + USES_MIDDLEWARE. Express / Hono middleware whose first statement returns `next()` unless `req.path` / `c.req.path` matches a simple literal filter is attached only to matching routes |
| schemas | Fastify `schema.body.properties` / `querystring.properties` → `attrs.body_fields` / `query_fields` |
| confidence | `exact` literal path and direct handler; `resolved` through a wrapper or alias; `heuristic` when the router is never mounted (`attrs.unmounted`) or the path is not a literal |

`cg link --backend api.db --frontend web.db` matches any TS frontend to a Nest, Next or Express
backend. A traced `baseURL` is exact. `process.env` and generated clients align to the end of
the route (`heuristic`); the most specific alignment wins. Method and path only: routes carry
`body_fields`, calls carry `body_keys`, and nothing compares them yet.

TypeScript clients also record `response_keys` on the `HTTP_CALLS` edge: `res.data.x` (axios `.data` is the body), `(await $fetch(...)).x`, destructuring, and the members of `T` in `$fetch<T>()` / `axios.get<T>()`. A helper that returns `$fetch(path)` is expanded one level, and the caller's reads of the result are kept. A read behind `??` or `?.` is `coalesce`. `cg api-calls` prints `response keys:` under the call site.

### Elysia

Detect: an `elysia` dependency. `cg coverage` reports `frameworks: elysia` (preset `express`).
Sample: `examples/bookstore-payments`.

| feature | graph |
|---|---|
| instances | `new Elysia({ prefix, name })`, an exported const, or a function that returns an instance |
| chains | `.model`, `.decorate`, `.state`, `.derive`, `.resolve`, `.macro`, `.onError`, `.listen`, `.use(openapi())` stay on the same instance |
| mounting | `.use(sub)` across files, including nested `new Elysia({ prefix }).use(new Elysia({ prefix }))`, a factory `function f(prefix) { return new Elysia({ prefix }) }`, the same sub-app mounted twice, and `.group('/x', app => app.get(...))`. A circular `.use()` stops. `.use(import('./x'))` is `heuristic`. A plugin with no routes is not a router |
| hooks | `.onRequest`, `.onBeforeHandle`, `.guard({ beforeHandle })`, route `{ beforeHandle }` → `attrs.middleware`. `local` affects the instance and descendants mounted after the hook. `scoped` also affects the direct parent. `global` affects ancestors and plugins mounted on them afterwards. `onRequest` is copied onto every ancestor, so it affects every route in that app, including routes registered earlier. Other hooks affect routes registered after them. A hook or Express / Hono / Fastify middleware records every status it sets or returns before the handler (`set.status = N`, `status(N)`, `error(N)`, `res.status(N)`, `throw new HttpException(N)`) as `checks.rejects` (sorted, unique). Only 401 / 403 mark the guard `[auth]`; 503 or 400 stay listed and do not. Request headers the guard reads (`request.headers.get`, `req.headers['…']`, `req.get`, `$request->header`, including a helper one call down) are `checks.headers`. `checks.scheme` is `hmac` when the guard or that helper computes `createHmac` / `hash_hmac` / `crypto.subtle.sign` and compares the result with a header. `checks.timestamp` / `checks.nonce` record a clock window or a stored nonce set. A hook that only sets headers is not auth. The label is the hook function, or the plugin `name`. `cg routes` prints `rejects 401/503; headers X-Book-Signature, X-Book-Timestamp; hmac` |
| schemas | `body` / `query` / `params: t.Object({...})` → `attrs.request.keys`, `body_fields`, `query_fields`. `{ body: 'name' }` and `t.Ref('name')` resolve `.model({...})` on that instance or a plugin it `.use()`s, including `.model(importedMap)`. A model-map value that is an identifier (`{ CreateRefundBody: refundBodySchema }`) is followed to its `const` initializer in the same module or through one import or re-export, for `body`, `query`, `params` and `t.Ref`. One hop only: a const that points to another const stays unknown. A name that does not resolve is an unknown schema, not an empty one |
| response | `response: t.Object({...})`, `response: { 200: t.Object(...), 422: ... }` and `response: 'name'` → `attrs.response.shapes` (status, keys with `type` / `optional` / `nullable`). Named models use the same `.model()` resolution as request bodies. An unresolved name is omitted, not an empty shape. `cg routes --json` includes the shape |
| paths | `:id` → `{id}`, `:id?` → `{id?}`, `*` → `{wildcard*?}`. Extra slashes in a prefix or a path are collapsed |

```ts
export const payments = new Elysia({ prefix: '/payments' })
  .use(signedRequests)
  .post('/', ({ body }) => createPayment(body), { body: t.Object({ order_id: t.Number(), amount: t.Number() }) })
```

Eden Treaty clients and `.ws()` message names are not read. Hook order across files is not known, so a hook and a route in different files both count. A hook whose first statement is an early `return` guarded by a simple path check (`pathname.startsWith('/x')`, `pathname === '/x'`, `url.includes('/x')`, a regex `.test(pathname)`, or a literal / same-file `const` array `.includes(pathname)`, negated or not) is listed only on routes whose path matches that filter. A path check that is present but not one of those forms stays on every route in scope, with `attrs.guard_scope: "unknown"`; `cg routes` marks that guard `may not apply`. Express / Hono middleware that checks `req.path` / `c.req.path` and returns `next()` uses the same rule.

## Astro

An Astro project is detected from an `astro` dependency or an `astro.config.mjs` / `.js` / `.ts` /
`.mts` / `.cjs` file. Frontmatter between the `---` fences and `<script>` blocks are indexed as
TypeScript at their real lines in the `.astro` file, and the template is read too. `.astro` files
are parsed as TSX, so a `<T>x` cast or a `<T>() =>` arrow in a `.astro` file is a syntax error.
Literal `srcDir`, `base`, `trailingSlash`, `redirects` and `i18n` (`locales`, `defaultLocale`,
`routing`, `domains`, `fallback`) are read from `astro.config.*`, and routes carry `base`.
Literal `injectRoute({ pattern, entrypoint })` calls in `astro.config.*` and in local
integration files become pages. `@astrojs/starlight` turns each `docs` collection entry into
a page.

| feature | graph |
|---|---|
| pages | `src/pages/**.astro` (or `<srcDir>/pages`) → page (`ui_page`). `index` is `/`, `[slug]` is `{slug}`, `[...rest]` is `{rest*}`. A segment starting with `_` is skipped |
| endpoints | files under the pages directory exporting `GET` / `POST` / … (`ALL` → `ANY`) become routes |
| srcDir / base / i18n | literal `srcDir`, `base`, `trailingSlash` and `i18n` from `astro.config.*`. Routes carry `base`. A locale segment sets `attrs.locale`; otherwise the default locale when `prefixDefaultLocale` is false. `i18n.domains` sets `attrs.domain` and `attrs.domain_route` (locale prefix dropped). `i18n.fallback` adds a fallback page for a missing locale route, with NAVIGATES_TO (`via: fallback`) to the source locale; `routing.fallbackType` is `redirect` (default) or `rewrite`. `routing: 'manual'` sets `attrs.i18n_routing` and leaves fallback to middleware |
| redirects | config entries become redirect pages (an external destination is only `attrs.redirect`), and `Astro.redirect` / `rewrite` / `context.redirect` are NAVIGATES_TO |
| middleware | USES_MIDDLEWARE from every page and route, in `sequence` order |
| actions | `POST /_actions/<name>` routes (nested: `shelf.clear`), plus CALLS from `actions.x()` calls and `<form action={actions.x}>` in any `.astro` file |
| components | `<Card />` → RENDERS. Imports from `.ts` and other `.astro` files resolve |
| template | `{…}` expressions, attribute values and `define:vars` are code at their real lines; `is:raw` children are text |
| islands | `client:load` / `idle` / `visible` / `media` / `only` and `server:defer` → RENDERS `attrs.client` / `client_value` / `server`; React/Preact `.tsx`, Vue `.vue`, Svelte `.svelte` (the island's calls, HTTP clients and stores stay on the `.svelte` component) |
| injectRoute | literal `injectRoute({ pattern, entrypoint })` in `astro.config.*` or a local integration → page (`ui_page`). A project entrypoint is `page:<file>` and RENDERS that file; a package entrypoint is `page:astro:inject:<route>` with `attrs.entrypoint` |
| Starlight | `@astrojs/starlight` / `starlight({ sidebar })`: each `docs` collection entry (`docsLoader()`, default `src/content/docs`) → page. Catch-all `/{slug*}` and `/404` are injected pages. Sidebar `slug` / `link` / `autogenerate` → NAVIGATES_TO. A missing locale copy falls back to the default locale |
| links | `<a href>` → NAVIGATES_TO, also inside expressions |
| props / params | `attrs.props`, `attrs.params` |
| functions | functions in a `.astro` file are nodes; the page CALLS `getStaticPaths` |
| getStaticPaths | `attrs.get_static_paths` when the frontmatter exports it; the function is not evaluated |
| is:inline | `<script is:inline>` sets `attrs.inline_scripts` to the count |
| markdown pages | `.md` / `.mdx` / `.html` under `pages/` → page. Frontmatter (`---` YAML or `+++` TOML) `layout` → RENDERS. Root-relative Markdown links → NAVIGATES_TO. MDX imports, `<X />` and calls of imported functions |
| collections | `content.config.ts` / legacy `content/config.ts` → `table` nodes with `attrs.collection`, loader, base and entries. `getCollection` / `getEntry` / `getEntries` (imported from `astro:content`) → READS_TABLE from the calling function or page; `render` → READS_TABLE when the file reads one collection. `reference()` → HAS_RELATION |

## Nuxt

Detect: `nuxt.config.{ts,js,mjs}`. Source dirs are the srcDir (literal `srcDir` in `nuxt.config`, else `app/` in the
Nuxt 4 layout, `src/`, or the project root) plus the root-level `server/` (Nitro: `api/`, `routes/`, `middleware/`,
`plugins/`, `utils/`) and `shared/` (Nuxt 4) when the srcDir is not the root. With a root srcDir (the Nuxt 3 default)
`server/` is already inside it. Files in `server/` and `shared/` are indexed as TypeScript modules with their calls.
Without `.nuxt/` (no `npx nuxi prepare`), cg generates stand-ins for the auto-imports and global components. Another
directory (a local layer, a module) is read when it is listed in `.cg.yaml` `include`.

| area | what is extracted |
|---|---|
| pages | `pages/**/*.vue` → `page` with the route path (`/shelves/:id`), entry `ui_page`; `app.vue`, layouts, global middleware and plugins are `ui_global`; `USES_LAYOUT` from `definePageMeta({ layout })` |
| navigation | `<NuxtLink to>` / `<RouterLink to>` / `<router-link to>`, `router.push` / `replace`, `this.$router.push` / `replace`, `navigateTo`, `{ name }`, a helper that returns a route location, a link-wrapper component that forwards a `name` / `to` / `route` / `path` prop into the inner link (`<AppLink name="article">`), and a helper that forwards a parameter into `router.push({ name })` (`routerPush("article")`) → `NAVIGATES_TO`. Vue 3 `createRouter({ routes })` and Vue 2 `new VueRouter({ routes })` / `new Router({ routes })` (imported `routes`, nested `children`, `component` / `components.default`, lazy `() => import()`) become `page:vue:<path>` nodes. A computed target, a missing route, or a `name` prop on a component that does not wrap a link stays unresolved or off the graph |
| Nitro routes | each file under `server/api/` → `route:<METHOD> /api/<path>`, under `server/routes/` → `route:<METHOD> /<path>` (no `/api` prefix), entry `http_route`, `framework: nuxt`. The method comes from the file suffix (`plants.get.ts` → `GET`, `plants/[id].put.ts` → `PUT /api/plants/{id}`); no suffix is `ANY`. `index` is the directory path, `[id]` is `{id}`, `[...slug]` is `{slug*}`, `(group)` directories and `.dev` / `.prod` suffixes are dropped. `ROUTES_TO` the default-export handler (`defineEventHandler`, `defineCachedEventHandler`, a plain function). In the object form `defineEventHandler({ onRequest: [auth], onBeforeResponse, handler })` the `handler` is the target and the `onRequest` / `onBeforeResponse` functions are `USES_MIDDLEWARE` targets. `serverHandlers` and `nitro.handlers` entries in `nuxt.config` (`{ route, method, handler: '~~/server/handlers/x.ts' }`) are routes too (`attrs.registered_in`). The `server/` dir of a local layer (`extends: ['./layers/admin']`, or `layers/*/`) is scanned like the root one |
| Nitro middleware / plugins | `server/middleware/*` handlers are `USES_MIDDLEWARE` targets of every Nitro route (`nitro:<name>`). One that returns early outside a path prefix (`if (!event.path.startsWith('/api/admin')) return`) is attached only to the routes below it, at `heuristic`; `server/plugins/*` handlers are entry `main`. Both have `attrs.nitro` (`middleware`, `plugin`); they are not routes |
| frontend → server | same-origin `$fetch`, `useFetch`, `useLazyFetch` and `ofetch` calls with a literal or template path (`/api/plants/${id}`) get `MATCHES_ROUTE` to the matching Nitro route, so `impact`, `reaches` and `api-calls` cross from a page or composable to the handler. The most specific route wins over a catch-all. A route whose handler calls `proxyRequest` / `sendProxy`, or that a `routeRules` entry with `proxy` covers (`attrs.proxy_rule`, `attrs.proxy_target`), has `attrs.proxy` and is not a link target. Calls with a configured base URL (`runtimeConfig.public.apiBase`) stay for `cg link` |
| i18n | `$t('key')`, `t('key')` → `i18n:<key>` with `USES_I18N` from the component or page (propagating, so `reaches` / `impact` on a key list the pages showing it). The node's `file:line` is the key in the default locale's file (`i18n.defaultLocale`, else the first locale found); `attrs.definitions` lists `{locale, file, line}` for every locale file and SFC `<i18n>` block, `attrs.missing_locales` the locales without the key, `attrs.uses` the number of uses. Locale files are `.json`, `.yaml` and `.yml` under `i18n/<langDir>`, `<srcDir>/<langDir>`, `<langDir>` (`i18n.langDir`, default `locales`) and `app/locales`; `i18n.locales[].file` names a file's locale, else its name (`pt-BR.yaml`). A file keyed by locale codes (`{"es": {...}, "pt-BR": {...}}`) defines each locale. JSON / YAML locale files outside a Nuxt app (a `locales/en.json` next to `t("key")` / `$t("key")` / `i18n.t("key")` / `formatMessage({ id })`) use the same node kind; see [Localization](schema.md#node-kinds) |

## Stored fields

`field:<file>#<Class>.<name>` (`property: stored`) for a non-static class property whose
initializer is not a function, and for a constructor parameter property. An arrow-function
property is a method. A static readonly literal is a constant.

The checker’s property access is `READS_PROP` / `WRITES_PROP` (`exact`). Writes: assignment,
`++` / `delete`, `this.cache[k] =` (`via: item`), `this.items.push` (`via: mutating`). In
`.js`, `this.x =` without a declaration is `declared: this`.

Pinia `state` keys and Vue `data()` keys use the same edges (`hook: pinia` / `data`), from
`this.x`, `useStore().x`. In an Options API template a bare `{{ count }}`, `:title="label"` or
`@click="count++"` reads or writes the `data()` key (`template: true`); a `v-for` variable of that name does
not. React `useState` / `useReducer` and Vue `ref` / `reactive` in a
component or composable are `property: state`; `setCount(...)` is `via: setter`. Passing the
setter on is not a write. A `RENDERS` or `INSTANTIATES` edge inside `if` / `switch` / `&&`
carries `branch` and `branch_line`. Two branches that render the same component on one line are two edges (`cond ? <Badge /> : <Badge />`).
A Vue template child under `v-if` / `v-else-if` / `v-else` records the same `branch` attrs on its `RENDERS` edge.

`cg readers` / `cg writers` take `Class.field`. Public numbers:
[TypeScript / JavaScript frameworks](validation-log.md#typescript--javascript-frameworks).

## HTTP wrappers (#119)

Frontend calls made through a project HTTP wrapper are linked to routes of the same project. A wrapper is a function, composable or method that forwards a URL (and a method) to `fetch`, `$fetch`, `ofetch`, `axios` or `ky`, for example `useApi('/x')`, `api.get('/x')`, `http.post('playlists', data)` or `request('POST', '/x')`. Detection follows up to two levels (`post` calls `request`, which calls the client). A `baseURL` / `prefix` / `prefixUrl` of the client instance is folded in; runtime template parts are dropped and the literal tail is kept.

Each call with a literal or template URL (`${x}` becomes `{}`) adds a client endpoint `http:<METHOD> <path>` (`attrs.client = "wrapper"`) and an `HTTP_CALLS` edge from the calling function (`attrs.via_wrapper`). The endpoint is then matched to routes in the same graph with the same matcher as `cg link`, which adds `MATCHES_ROUTE` (`attrs.same_graph = true`). This works in one repo that holds both frontend and backend, and the matches stay when that graph is linked with others. Two-graph `cg link` results are unchanged.

False positives are kept low: the URL parameter is picked by name (`url`, `path`, `endpoint`, `uri`, `route`) or by being passed as the client URL; a verb-named wrapper (`get`, `post`, …) counts only when called on an object that holds it (an instance of its class, an object literal that defines it, or the class itself); calls inside the wrapper declarations are skipped; URLs that start with a runtime value are skipped.

Overrides: `.cg.yaml` [`http_wrappers`](configuration.md#settings-accessors-and-http-wrappers) with `name`, `url_arg`, `method_arg`, `method` and `base_prefix`, and `exclude`.

## Limitations

- Paths built from config become `{param}` or are missed. Express-style routes registered in a
  loop over literal data are unrolled (see Express above); a loop cg cannot evaluate stays an
  `express_loop_routes` blind spot. Custom decorators that wrap `@Get` through `applyDecorators`
  are not routes (a blind spot in [Completeness](completeness.md)).
- Nest tokens are global. Request-scoped providers are treated as singletons. `@OnJob` and other
  `SetMetadata` systems are not entry points.
- Next `pageExtensions`, MDX-only pages, i18n `locales` and `generateStaticParams` are not
  applied. Regex middleware matchers are heuristic.
- Remix v1 nested-folder routes and `remix.config.js` `routes()` are not read. Route-module
  `meta`, `links`, `headers`, `shouldRevalidate` and `ErrorBoundary` are not nodes. Generated
  `+types` and Vite options other than a literal `appDirectory` are not read. A component that
  forwards `to` through props is not a link. TanStack Router and Expo Router are separate.
- Nitro: `defineEventHandler({ handler })` object form and handlers re-exported from another file fall back to the
  module node (`attrs.handler_unresolved`). Route rules (`routeRules`), `nitro.handlers` registered in `nuxt.config`
  and `server/api` dirs of layers are not read. i18n keys built at run time (`` $t(`status.${s}`) ``) are not nodes.
- Express middleware order is known inside one file. Dynamic `require(path)` is not followed.
- Untyped JavaScript resolves when the checker can see the object literal or the CommonJS
  export.
- Astro MDX expressions resolve by imported name (`resolved`),
  not by the type checker, and only relative or root-relative imports. Content reads need a literal
  collection name (a `reference()` value passed to `getEntry` is not followed); relative Markdown
  links, Markdoc, custom loaders' entries and MDX inside collection entries are not read. Computed
  config values and computed `injectRoute` arguments are not read.
- Angular signals / `computed` / `effect`, NgRx, Universal SSR server routes, Analog file routes,
  template pipes, `ng-template` / `ngTemplateOutlet`, dynamic components and AngularJS 1.x are not
  modelled. `router.navigate(..., { relativeTo })` stays unresolved.
