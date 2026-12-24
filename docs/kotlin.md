# Kotlin

What `.kt` / `.kts` add beyond [Install](install.md), [CLI specs](cli.md#query-targets-specs), and [Graph schema](schema.md): heuristic vs scip-java, the env flags, and the ids those pages do not spell out. Toolchain fit: `cg doctor -h`. Why a file stayed heuristic: `cg coverage`.

## Modes

| mode | calls | needs |
|---|---|---|
| heuristic (default) | name resolution, labelled `heuristic` | tree-sitter (`tree-sitter`, `tree-sitter-kotlin`). No JDK or Gradle |
| exact | compiler-resolved `CALLS` / `INSTANTIATES`; declarations and framework facts stay the syntax layer | scip-java, opt-in ([Exact mode](#exact-mode)) |

`--min-confidence resolved` (or `exact`) hides the heuristic call edges. Gradle `build/` (including KSP / kapt), `.gradle`, and IDE folders are skipped. tree-sitter-kotlin 1.1.0 rewrites some sources before parse (same length, so lines and names stay). A file that still errors is split into members (`files_reparsed_by_member`, `members_dropped_by_reparse`); dropped members are in `cg coverage --details`.

| rewrite | when | stat |
|---|---|---|
| `suspend` blanked, or `;` plus spaces when it starts a statement | `val b = suspend { }`, `to suspend { }`, `suspend { }.runCatching(...)` | `suspend_lambdas_rewritten` |
| one leading space → `;` | `get` / `set` call right after a `val` / `var` (Ktor routing) | `accessor_like_calls_rewritten` |
| `dynamic` parsed as `dynamiC` | a call or function named `dynamic` | `keyword_named_calls_rewritten` |

## Exact mode

A scip-java index replaces name-based call edges. Ids stay the syntax layer's, so queries and `cg link` match both modes. Running scip-java runs the project's Gradle / Maven build, so it is opt-in.

| source | how |
|---|---|
| `cg index --scip index.scip` | Kotlin documents go to this plugin, not the generic SCIP importer |
| `CG_KOTLIN_SCIP_FILE` | a prebuilt index |
| `CG_KOTLIN_SCIP=1` | cg runs `scip-java index` (cache `~/.cache/cg/scip`; `CG_NO_CACHE=1` forces a run; `CG_INDEXER_TIMEOUT` caps it). `CG_JAVA_SCIP=1` starts the same run; one project root is indexed once and both plugins read it |
| `.cg.yaml` `platforms.kotlin_scip` | one prebuilt SCIP index per KMP target (`android`, `jvm`, …). Exact edges carry `exact_target`. `--scip` wins when passed |

| scip-java | Kotlin (Gradle builds checked) | install |
|---|---|---|
| 0.12.x | up to 2.1 | `cs install scip-java` |
| 0.13.1 | 2.2.0–2.2.10 | launcher; `CG_SCIP_JAVA` is one path or several joined by `:` |
| 0.13.2 | 2.4.x | same launcher layout; used when the build declares Kotlin 2.4 |
| 0.14.x | 2.2.20 and newer | Analysis API launcher (`scip-kotlin-analysis`); `install.sh --with kotlin` and `install.ps1 -With kotlin` |

cg reads the version the build declares (root or module `build.gradle(.kts)`, or a `gradle/libs.versions.toml` alias), tries the matching release first, then the next if the compiler plugin does not load. Official launchers print `0.0.0-SNAPSHOT` for `--version`, so cg reads the install name (`scip-java-0.14.2`) and the launcher payload. Index stats record `kotlin_version`, `indexer`, and failed `attempts`. `cg doctor <project>` names the release that fits and lists Android modules applied through convention plugins (`alias(libs.plugins.….android.application)` / `….android.library`, build-logic ids). `install.sh --with kotlin` / `cg setup kotlin` install a user-directory JDK and coursier when needed, plus 0.13.1 and 0.14.2 next to coursier 0.12. On Windows, `install.ps1 -With kotlin` uses the same setup path and writes a `java -jar` `.cmd` wrapper.

Java in that index becomes `java` nodes with the [Java plugin's ids](java.md#what-is-extracted) (`method:pkg.Foo.bar`, not `method:pkg.Foo::bar`), including fields, and exact Kotlin ↔ Java and Java → Java calls, including `AppKt.build()`, a `@file:JvmName` facade, `Foo.Companion.x()`, `@JvmStatic`, and `getX` / `isX` / `setX` on a Kotlin property. A stored property is `READS_PROP` / `WRITES_PROP`. A custom accessor (`val label get() = ...`) is `CALLS` with `property: read` or `write`. The two layers do not create a second node for the same Java symbol. Without the index, `.java` files are indexed by the [Java](java.md) plugin (heuristic), and Kotlin → Java calls resolve through imports and the same package; Java → Kotlin calls resolve `FooKt.bar()`, `Foo.Companion.x()`, `@JvmStatic`, and `getX` / `setX` / `isX` ([Java interop](java.md#kotlin-interop)). A `--scip` file with Java documents is consumed by the Java plugin. Go and other languages still use the generic importer. Spring facts for both languages are extracted by the shared JVM module `cg_code_graph/plugins/jvm/spring.py` ([Java](java.md#spring)). Stats `exact_vs_heuristic` is precision (heuristic call edges the compiler confirms) and recall (compiler edges the heuristic layer had found). Property edges stay out of that pair. In a covered Kotlin file the exact layer maps the term `C#label.` and the synthetic `getLabel().` / `setItems().` / `isReady().` that sit on the property's spelling, then drops the heuristic accessor calls. scip-java emits the getter and the setter together, so read versus write follows the source (`=`, `+=`, `++`). A declared `fun getX()` stays a call when the source spells `getX`.

| still heuristic | why |
|---|---|
| Android modules whose sources the index still omits | the SDK is missing, or a variant compile produced no SCIP shards (`android_modules` in the stats; named in the coverage reason). cg applies `scip-android.init.gradle`, switches `FAIL_ON_PROJECT_REPOS` to `PREFER_SETTINGS`, and asks Gradle for `compileDebugKotlin` / `compileReleaseKotlin` (and the matching Java tasks) |
| convention-plugin Android modules | `alias(libs.plugins.x.android.application)` and buildSrc / build-logic ids that apply the Android plugin are listed with the other Android modules |
| files the index omits | those files keep heuristic calls, counted in the reason |

## Query specs

`Class.method` and `Class::method` follow [query targets](cli.md#query-targets-specs). Kotlin-only shapes:

| spec or id | selects |
|---|---|
| `method:<Type>.<name>`, `function:<pkg>.<name>` | a member, or a top-level / extension function (`receiver` on an extension). A file with no `package` declaration uses `function:<path>#<name>` (`function:Send.kt#main`), so two default-package `fun main` functions stay distinct nodes |
| `class:<Owner>.1`, `method:<Owner>.1.f` | an anonymous `object : X { override fun f() }`. Numbering matches [Java anonymous classes](java.md#what-is-extracted): `Foo.1` on a class or property, `Foo.method.1` when the `object :` sits in a method. Calls inside that object belong to `Foo.1.f`, not to a same-named member of the enclosing class |
| `function:pkg.name@android` | one platform's `actual` (`IMPLEMENTED_BY` from `expect`). Source sets (`androidMain`, `iosMain`, `iosTest`, …) carry platform tags — `cg platforms`, `--platform` |
| `page:kotlin:orders/{id}` | Compose Navigation, typed routes, or Navigation 3 `entry`. A nested destination keeps its outer class (`page:kotlin:SettingsRoute.Standard`); a wrapper of `composable<T>` still yields a page (`attrs.wrapper`). The route string may be a constant (including one unique name in another module), a function result, or `buildString { append(...) }` |
| `field:<Type>.<name>` | a stored `val` / `var` (constructor property included): `READS_PROP` / `WRITES_PROP` for `x`, `this.x`, and `v.x` when `v`'s type is known. An extension (`fun Cart.total() = items.size`, `fun Cart.reset() { count = 0 }`, `this.items`) reads or writes the receiver type's field. `cg readers Type.prop` / `cg writers Type.prop` |
| `field:<function>.<name>` | Compose state in a local delegate (`var count by remember { mutableIntStateOf(0) }`, `by rememberSaveable { }`, `by mutableStateOf()`, `by vm.state.collectAsStateWithLifecycle()`, `by produceState`): `property: state`, `hook`, `local`. Bare reads / writes in the function and its lambdas (`onClick = { count++ }`) are `READS_PROP` / `WRITES_PROP` (`receiver: local`). `$count`, `${count}`, `${items.size}` and `${cart.total}` inside a string are reads too. `cg readers Home.count` finds the local field |
| `enum_case:<Enum>.NAME`, `constant:<Type>.NAME` | `USES_VALUE` when the spelling is certain (`Color.RED`, a companion's `K.A`). An `object`'s `val`s stay constants |
| `route:GET /a/{id}` | Ktor `routing` / `fun Route.x()`, or a Spring mapping |
| `http:METHOD path` | Retrofit (`@GET` / `@HTTP` plus `baseUrl`), Ktor client, or OkHttp. `"$base/x"` keeps `{base}` so `cg link` can match the path. A Ktor URL from a helper, a local, or a template built in the caller is resolved the same way |

A custom `get` / `set`, `by lazy`, or other delegate is a `method:` / `function:` node (`kotlin_kind: property`). Reads and writes are `CALLS` (`property: read` / `write` / `read_write`); calls inside the accessor carry `accessor`. An interface or abstract `val` / `var` with no accessor gets that node only when an `override` has one (`property: abstract`), with `IMPLEMENTED_BY` from an interface property and `OVERRIDDEN_BY` from an abstract or open property. `impact` prints a callable reference as `(ref: callback)` (`REFERENCES_FN`, `how: callback`, both modes), an accessor body as `(get)` / `(set)` / `(lazy)` / `(delegate)`, and a stored-property initializer as `(in a property)`. Two to five methods of one name are `candidate` edges (`binding: "candidate"`): flagged by `cg tests` / `impact`, left out of platform divergence. A library-typed receiver (`Headers.build { }`, `client: HttpClient`) is not bound by name. A call chain is typed through each step's declared return type (`shop.engine().run()`, `val s = makeShop(); s.engine()`, `val e = shop.engine()`); an expression body `= Engine()` counts as the return type. A generic parameter is the receiver's argument: `Garage<Engine>(…).get()` with `fun get(): T`, from a local, a parameter or a property declared `Garage<Engine>`. A companion method is visible on a subclass (`Sub.make()` reaches `Base.make`), and `val s = Base.make()` takes the declared return type.

## Framework facts

| area | what you can query |
|---|---|
| Ktor | each handler lambda is its own node; `authenticate("jwt")` is the route's guard; `get<Articles.Id>` takes the path from `@Resource` and its parent |
| Spring | same facts as Java, from `cg_code_graph/plugins/jvm/spring.py` ([Java](java.md#spring)): class `@RequestMapping` prefixes; `@PreAuthorize` / `@Secured` / `@RolesAllowed` as guards; the first `SecurityFilterChain` whose `securityMatcher` matches (by `@Order`, then source order; a chain with none matches every route; a `RequestMatcher` bean is resolved from the `@Bean` that builds `AntPathRequestMatcher` / a path literal); `@EnableMethodSecurity` keeps method annotation guards when no filter chain is declared; `@Scheduled` and `@KafkaListener` / `@RabbitListener` / `@JmsListener` / `@SqsListener` / `@EventListener` entry points |
| Tables | Spring Data calls on a repository receiver (`JpaRepository`, `CrudRepository`, coroutine / reactive / Mongo) and Exposed `selectAll` / `insert` / `update` / `deleteWhere` → `READS_TABLE` / `WRITES_TABLE`. Table name: `@Table` or Spring Boot snake_case; Exposed uses the name argument, or the object name without `Table` |
| Android | manifest activities (`ui_page`), services / receivers / providers (`listener`), deep links, `Worker` / `CoroutineWorker` / `JobService` (`queue_job`); `navigate(...)` → `NAVIGATES_TO`. `res/values*/strings.xml` keys (`<string>` and `<plurals>`) are `i18n:<name>`; `R.string.name`, `R.plurals.name`, `@string/name`, and `stringResource(R.string.name)` are `USES_I18N`. Intents, AIDL, content providers and Messenger are [protocol links](protocols.md) |
| Tests | `src/test`, `src/androidTest`, `*Test` source sets, `*Test.kt`. Framework from imports: `junit5`, `junit4`, `kotlin-test`, `testng`, `kotest`. `androidTest` counts as UI; a path through an `*Activity` is omitted unless `--through-roots` |

```bash
cg index examples/bookstore-django  --db /tmp/dj.db
cg index examples/bookstore-android --db /tmp/android.db
cg link --backend /tmp/dj.db --frontend /tmp/android.db --db /tmp/android-link.db
cg path "page:kotlin:checkout/{bookId}" "table:catalog_order" --db /tmp/android-link.db
```
