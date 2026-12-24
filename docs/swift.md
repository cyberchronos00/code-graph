# Swift

What `.swift` adds beyond [Install](install.md), [CLI specs](cli.md#query-targets-specs), and [Graph schema](schema.md): heuristic vs the Swift index store, the `CG_SWIFT_*` flags, and the ids those pages do not spell out. Toolchain fit: `cg doctor -h`. Why a file stayed heuristic: `cg coverage`.

## Modes

| mode | calls | needs |
|---|---|---|
| heuristic (default) | name resolution, labelled `heuristic` | tree-sitter (`tree-sitter`, `tree-sitter-swift`). No Xcode or `swift` |
| exact | compiler-resolved `CALLS` / `INSTANTIATES`; declarations and framework facts stay the syntax layer | a Swift toolchain, opt-in ([Exact mode](#exact-mode)) |

`--min-confidence resolved` (or `exact`) hides every heuristic call edge. SwiftPM `.build` / `.swiftpm`, Xcode `DerivedData`, `Pods`, and Carthage are skipped.

tree-sitter-swift 0.7.3 and 0.7.4 (same graph on both) rewrite some sources before parse (same length, so lines and names stay). Index stats count `files_with_<rewrite>`. What still fails is in `cg coverage --details`.

| rewrite | when | stat |
|---|---|---|
| `#sourceLocation` lines blanked | directive lines | `source_location_directives` |
| `#_name` parsed as `#line` | `#_sourceLocation` and similar | `underscore_macros` |
| `#if` / `#endif` lines dropped | a block that is only attributes (`@Test` under `#if os`) | the declaration keeps that platform |
| length-preserving patches | `()` as a value, `@convention(c)`, a cast before `??`, `try` before `await` in a condition, a binary operator starting a continuation line | names stay the original source |
| members pulled back into the type | the grammar closes the type early | `declarations_recovered_into_type` |

## Exact mode

`libIndexStore` replaces heuristic call and initializer edges for each file the store covers. `swift build` runs the package manifest and its plugins, so it is opt-in. Coverage reports `Swift index store (swift build)`, or the reason the layer did not run.

| source | how |
|---|---|
| `CG_SWIFT_INDEX=1` | root `Package.swift`: `swift build --enable-index-store` into `<cache root>/swift-build/` (default `~/.cache/cg`; never the checkout). Reused while sources, manifests, and the toolchain match. `CG_NO_CACHE=1` forces a run; `CG_INDEXER_TIMEOUT` caps it |
| `CG_SWIFT_INDEX_STORE` | an existing store (Xcode `DerivedData/…/Index.noindex/DataStore`, or `Index/DataStore` before Xcode 14; CI `.build/<triple>/debug/index/store`). Paths recorded on another machine map onto this checkout: under the project root, then under `CG_SWIFT_INDEX_ROOT` (the build machine's checkout), then a unique prefix inferred from suffix matches, then the longest project-relative suffix. Stats record `index_path_remap` (`how`, `mapped`, `remapped`, `index_root`) |
| `.cg.yaml` `platforms.swift_index_stores` | one store per SDK (`ios`, `macos`, …). Exact edges carry `exact_target`. A missing store leaves that SDK heuristic. `CG_SWIFT_INDEX_STORE` wins when set |
| `CG_SWIFT_INDEX_ROOT` | the checkout path written into a handed-off store, when it differs from this project's root |
| `CG_SWIFT`, `CG_LIBINDEXSTORE` | `swift` and `libIndexStore` when they are not on `PATH` or next to `swift` |

A failed build keeps a `partial` store; the coverage reason includes the first `error:` line. A store that covers only some files (a partial Xcode build of the platform-neutral modules) replaces those files' call edges; the rest stay heuristic (`index_files_heuristic`). Stats include `exact_vs_heuristic` and `heuristic_kept_not_compiled`.

| still heuristic | why |
|---|---|
| no toolchain, not opted in, or no `Package.swift` | coverage says which; set `CG_SWIFT_INDEX_STORE` to an Xcode store |
| Apple-only targets on Linux | SwiftUI, UIKit, and tests that need Apple frameworks are not in that store |
| inactive `#if` | edges stay, `via: "not-compiled"` |
| files the store omits | those files keep heuristic calls, counted in the reason |

## Query specs

`Type.method` follows [query targets](cli.md#query-targets-specs). Swift-only shapes:

| spec or id | selects |
|---|---|
| `method:<Type>.body` | a SwiftUI `body`. A computed property, observers, or `lazy var` is also `method:<Type>.<name>` (`swift_kind`) |
| `page:swift:<View>` | `NavigationLink(destination:)`, `.navigationDestination`, `.sheet` / `.fullScreenCover` / `.popover`, `TabView`, or the `WindowGroup` root (`ROUTES_TO` `body`, `NAVIGATES_TO` from the caller). Each `case` of `navigationDestination(for:)` is the target of `NavigationLink(value:)` and of `navigate(to:)` / `push` / `append`. A value held in a variable (`NavigationLink(value: item)`, `path.append(route)`) uses that variable's declared type. Destinations written as `if` / `else` or as a helper that returns a view are read the same way as a `switch` |
| `class:<Intent>` / `class:<Widget>` | App Intents (`struct …: AppIntent`, entry kind `app_intent`), WidgetKit widgets and timeline providers (`widget`), and Live Activities (`ActivityAttributes` / `ActivityConfiguration`, `live_activity`). `cg impact` lists those kinds on the entry points that reach the symbol |
| `field:<Type>.<name>` | a stored `let` / `var`: `READS_PROP` / `WRITES_PROP` for `self.x`, a bare `x` in the type, and `v.x` when `v`'s type is known. `cg readers Type.prop` / `cg writers Type.prop`. A stored property declared again in another `#if` branch is its own `field:<Type>.<name>@<line>`; `readers` shows each site's `platforms=`, and `field:<Type>.<name>@<line>` names one declaration. `@AppStorage("k")` / `@SceneStorage("k")` fields that share a wrapper and key are `SHARES_STORAGE` (the two wrappers stay apart). The key is read from `@AppStorage("k")`, `@AppStorage(wrappedValue: v, "k")`, `@AppStorage(wrappedValue: v, key: "k")` and `@AppStorage(store: …, "k")` (same forms for `@SceneStorage`). `cg readers` / `cg writers` / `cg roundtrip` / `cg impact Type.prop` list the partner fields |
| availability | `@available(iOS 17, *)` is node `attrs.available` (shown `[iOS 17+]`; members inherit the type). `if` / `guard` / `while #available`, an `if #available` expression (`let x = if #available(...) { ... } else { ... }`), a ternary `#available(...) ? a : b`, and the `else` of `#unavailable` set it on the edge, by column: the guarded branch starts after the check (conditions after it, `if #available(iOS 26, *), x.isOn`, count) and ends at its `}`, so `} else { legacy() }` on the same line is not guarded. The deployment target is the file's own target (Xcode membership, else the nearest `Package.swift`); a bundled package's lower iOS version does not override the app. A check that target already meets is `available_declared`, not a filter (`availability_always_true`, also printed by `cg platforms`) |

`impact` shows an accessor as `(get)` / `(set)` / `(willSet)` / `(didSet)` and a candidate as `(candidate)` (`(candidate, 1 of 3 methods named refreshStatus)` when the fan-out is known). Candidates are counted apart from resolved callers (`transitive callers: 3 (+1 candidate)`, `callers_candidate` in JSON) and left out of `callers by module`; a caller with no module (a free function) is grouped as `<file> (top level)`. The second of a `func` and a `static func` with one name has id suffix `~static` or `~instance`. Before that, an unknown receiver is narrowed: a local initialised from a project function or a static factory whose declared return type is a project type (`let r = makeBridge()`, `let s = try ShelfBridge.shared()`) is a value of that type. So is a call chain: `shop.engine().run()`, `makeShop().engine()` and `let e = shop.engine()` use each step's declared return type, `Self` is the receiver's type (`Sub.make()` on a `class func make() -> Self` is a `Sub`), and a generic parameter is the receiver's argument (`Garage<Engine>(…).get()` with `func get() -> T` is an `Engine`, from a local's initializer or annotation or a property's declared type). A stored property with no annotation is typed from its initializer (`var shop = makeShop()`). `Sub.shared()` on an inherited `static func` records `attrs.recv` as `Sub`. A collection keeps its element type: `[Engine].first?.run()` and `let xs = shop.items; xs.first?.run()` call `Engine.run`, and `items.map { $0.engine() }.first?.run()` types `$0` as the element when the closure body is a simple call on `$0` or a named parameter. `[Engine].run()` does not bind `Engine.run`. A `private` / `fileprivate` member (or a member of such a type) declared in another file is not a candidate, so one remaining method binds as `name`. In heuristic mode, two to five methods of one selector are `candidate` edges (`binding: "candidate"`), flagged by `cg tests` / `impact` and left out of platform divergence. An SDK-typed receiver binds only a project extension of that type, or of a protocol / open class such as `View`. Package code binds only its module and `Package.swift` dependencies (`candidates_outside_module`). Exact mode keeps every index-store reference, including ones outside that module.

## Framework facts

| area | what you can query |
|---|---|
| SwiftUI / UIKit | pages above; `pushViewController` / `present` the same way. An untyped `.case` matches when one destination type has that case, or when the path / state / router the call is made on has a declared destination type; `default:` covers the rest. A shared `.case` with no declared type stays unresolved |
| Strings | `i18n:<key>` from `.xcstrings` and `.strings` (one node per key, `attrs.definitions` per locale). `String(localized:)`, `NSLocalizedString`, `LocalizedStringResource`, `LocalizedStringKey`, and `Text("key")` when the key is in an Apple catalog, are `USES_I18N`. A key built at run time is not a node. `cg detect` reports `swiftui` / `uikit` / `vapor` and `modes.swift` when exact calls are unavailable |
| HTTP | URLSession and Alamofire `AF.request` when the URL is built in the same function. `"\(base)/x"` keeps `{base}` so `cg link` can match. A base-like constant, an `Info.plist` key filled from `.xcconfig`, or a per-scheme base URL in `.pbxproj` build settings, sets the origin (`attrs.base`, or `attrs.base_candidates` per configuration). `URLComponents` reads a path from a literal, a variable, or `endpoint.path`. A helper such as `makeRequest(path:)` fills the path at the call site. An `enum` with `var path: String` (other than Moya) is an endpoint. `swift-parsing` / `URLRouting` `Route(.case(…)) { Path { "v1"; "users" } }` records the joined path |
| Moya | `TargetType` and a project protocol that refines it → one `http:` node per `case` (`how: "moya target"`). `provider.request(.case)` and `MoyaProvider<MultiTarget>` / `MultiTarget(GitHub.zen)` call it. A path returned from a helper and a `baseURL` read from configuration are kept |
| Fluent | `schema = "todos"` → `table:todos`. `query` / `find` read; `save` / `create` / `update` / `delete` and `database.schema(…).create()` write. A model whose type comes from a call (`let todo = try await loadTodo()`), a query builder stored in a variable, `$todo.$tags` siblings / pivots, and `db.raw("SELECT … FROM todos")` reach the same tables. A migration's `.create()` is not a call of a same-named controller method |
| Vapor | `app.get`, `routes.post`, `grouped` / `group` prefixes, `RouteCollection.boot` → `route:`. Middleware on `grouped` is the guard |
| Tests | XCTest `test*` (`xctest`) and Swift Testing `@Test` (`swift-testing`, `@Suite` on the type). `*UITests` is UI; a path through `@main` is omitted unless `--through-roots` |
| Platforms | `#if os` / `canImport` / `targetEnvironment` / `@available(..., unavailable)` (`cg platforms`, `--platform`). Targets come from the Xcode project or `Package.swift` `platforms:`. A reference made under `#if os(macOS)` links only the per-platform definitions built on macOS, stored properties (`READS_PROP` / `WRITES_PROP`) included; code built everywhere links every definition. A `#else` type that declares no `init` uses its implicit one, not a sibling variant's |
| Default arguments | a parameter default's calls are marked `default_arg` on the declaration and not walked by `impact` (`via default argument`). A call that leaves the argument out gets its own edge to the default's callee (`omits_default`, `default_of`), so `impact` lists it; a call that passes the argument does not. TypeScript / JavaScript, Kotlin and PHP do the same ([schema](schema.md#default-arguments)) |

```bash
cg index examples/bookstore-django --db /tmp/dj.db
cg index examples/bookstore-ios    --db /tmp/ios.db
cg link --backend /tmp/dj.db --frontend /tmp/ios.db --db /tmp/ios-link.db
cg path "page:swift:CheckoutView" "table:catalog_order" --db /tmp/ios-link.db
```

Initializers: `Self(x: 0)` inside a type, an implicit `.init(x: 1)` whose type is the annotation (`let p: Point = .init(...)`), the function's declared return type, or the callee's parameter type (`take(.init())`), and a nested type through its owner (`Point.Delta(dx: 1)`) are `INSTANTIATES` plus `CALLS` to the matching `init`. `T(id: 1)` on a generic parameter constrained to a protocol uses that protocol's initializer requirement. A bare `class func` / `class var` is a static member. An unqualified call inside a closure still belongs to the enclosing type. A generic wrapper (`Optional<Engine>`, `Binding<Engine>`, `State<Engine>`) unwraps to the value a member call reaches. A local whose type comes from a call (`let e = makeEngine()`) binds `e.run()`. A stored property with no annotation takes the same initializer type (`var shop = makeShop()`).
