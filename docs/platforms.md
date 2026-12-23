# Platform-specific code

Per-platform code is tagged with the targets it is built for. `--platform ios` drops what that
target does not build. `cg platforms divergence` lists variants that leave a declared target
uncovered, and calls that are live where the callee is absent.

```text
$ cg impact open_logs --db out/app.db --platform windows
platform: windows (4 nodes and 13 references not built for it left out)
not built for windows: function:dirs_demo::open_logs

$ cg platforms divergence --db out/app.db
== VARIANTS: dirs_demo::paths::config_dir  covered: windows, linux, macos
== REFERENCED WHERE THE CALLEE IS NOT BUILT: 1
  main -CALLS-> open_logs  missing on: windows, macos  (callee: linux)
```

## Targets

Known targets: `windows`, `linux`, `macos`, `ios`, `android`, `web`, `tvos`, `watchos`,
`visionos`, `jvm`. `--platform` also takes aliases (`win32`, `darwin`, `wasm`, `xros`, `java`, …). A
project's targets come from the first source that names them:

| source | targets |
|---|---|
| `.cg.yaml` `platforms.targets` | exactly those |
| Flutter folders next to `pubspec.yaml` | one per `android/` `ios/` `web/` `macos/` `windows/` `linux/` |
| Expo `app.json` `expo.platforms` | listed (default ios, android) |
| React Native | ios, android, plus web / windows / macos when `react-native-web` / `-windows` / `-macos` is a dependency |
| Kotlin Multiplatform `kotlin { }` | `androidTarget` android, `ios*` ios, `tvos*` / `watchos*` / `macos*` / `linuxX64` / `mingwX64`, `js` / `wasmJs` web, Compose Desktop / `jvm("desktop")` windows+linux+macos, plain `jvm()` the `jvm` target (`platforms.jvm: desktop` maps it to windows+linux+macos) |
| Xcode `*.xcodeproj` | `SUPPORTED_PLATFORMS`, else `SDKROOT`; `SUPPORTS_MACCATALYST = YES` adds macos |
| SwiftPM `platforms:` | the listed ones (macCatalyst counts as macos) |
| Tauri 2 `src-tauri/gen/android` or `gen/apple` | desktop plus android / ios |
| Electron or Tauri | windows, linux, macos |
| anything else with conditions | desktop default (windows, linux, macos), plus a mobile or web target a condition names (`target_os = "android"`, `TARGET_OS_IPHONE` → ios) |

`#if os(Linux)` and a Vapor / Hummingbird dependency add linux to a SwiftPM package. An Xcode
app with no root `Package.swift` uses only the platforms its project lists. `cg platforms`
prints the targets and where each came from.

### Apple

| case | rule |
|---|---|
| visionOS / tvOS / watchOS | own targets. `os(visionOS)` is never iOS. If visionOS is not a project target, that branch is `no known target` and `!os(visionOS)` is every target |
| Mac Catalyst | `SUPPORTS_MACCATALYST` and no AppKit macOS target: on macos, `os(iOS)` and `targetEnvironment(macCatalyst)` are true, `os(macOS)` is false, `canImport(UIKit)` is true. Both AppKit and Catalyst: those conditions are unknown on macos |
| Xcode membership | a file only some targets compile (Sources build phase, Xcode 16 synchronized folders) is tagged with those platforms. `platforms.xcode_membership: false` turns this off. Local-package files are not target members |
| `extension URL` | the type node is never tagged; its members are |

`canImport(UIKit)` is ios, tvos, visionos (and macos in a Catalyst app). `canImport(AppKit)` is
macos. `targetEnvironment(simulator)` is not a platform. `@available(iOS 17, *)` is a minimum OS
version (`attrs.available`, [Swift](swift.md)), not a target filter. The deployment target used
for that check is the file's own Xcode target or nearest `Package.swift`; a nested package does
not lower the app's version. `cg platforms` prints `deployment targets` and
`availability_always_true` for checks the deployment target already meets.
`@available(iOS, unavailable)` is a platform condition.

## What is recognised

| language | conditions | variants |
|---|---|---|
| Rust | `#[cfg]`, `if cfg!`, `target_os` / `target_family` / `unix` / `windows` / arch / env / vendor | one function per `cfg` (`config_dir` and `config_dir@9`) |
| C / C++ | `#if` on `_WIN32`, `__APPLE__` + `TARGET_OS_IPHONE`, `__linux__`, `__ANDROID__`, `__EMSCRIPTEN__`; `-D` / CMake / `#define` macros in heuristic mode; dirs `win/` `unix/` `linux/`; names `*_win.c` | one function per branch or per platform file |
| Dart | `Platform.isIOS`, `kIsWeb`, `TargetPlatform`, `switch` / `?:` | `import 'stub.dart' if (dart.library.io) 'io.dart'` |
| TS / JS | `Platform.OS`, `Platform.select`, `process.platform`, `os.platform()` | `.ios.ts` / `.android.ts` / `.native.ts` / `.web.ts` (`moduleSuffixes`) |
| Swift | `#if os(iOS)`, `canImport`, `targetEnvironment(macCatalyst)`, `@available(*, unavailable)` | one type or method per `#if` branch (`class:Toolbar`, `class:Toolbar@7`) |
| Kotlin | `iosMain`, `androidMain`, `jvmMain`, … | `expect` links to each `actual` ([Kotlin](kotlin.md)). `jvmMain` is `jvm`, or desktop when `platforms.jvm: desktop` |

C / C++ files in CMake source lists: a file that `CMakeLists.txt` (or a `.cmake` include) adds only
under platform conditions (`if(WIN32)`, `if(APPLE OR CMAKE_SYSTEM_NAME MATCHES "Android|Linux")`,
`elseif` / `else`, `NOT` / `AND` / `OR`) is built only there, from `list(APPEND ...)`, `set(...)`,
`target_sources(...)`, `add_library(...)` or `add_executable(...)`. That replaces the
directory / file-name guess for the file (`platform_expr` names the CMake condition and line). An
option or version check is unknown, a file also listed unconditionally is built everywhere, and
`function()` / `macro()` bodies are not read. Without a CMake list, a Linux-named file
(`linux.c`, `*-linux.c`, `linux/`) is built on Linux and unknown on Android, since some
projects build it there too (`__linux__` is defined on Android). `__PASE__` (IBM i) and
`__illumos__` count as other operating systems. `platforms.cmake_membership: false` turns the
CMake reading off.

Heuristic C / C++ also reads `-DNAME` / `-DNAME=VAL` from `compile_commands.json`,
`add_definitions` / `target_compile_definitions` in CMake, and simple object-like `#define`s in
the file and its included headers. Those values decide `#if` / `#ifdef` / `#ifndef` for
non-platform macros (`HAVE_TICKS`, `FOO`). Platform macros stay target-based, so a Linux
compile database does not drop the `_WIN32` branch. A missing `-DFOO` leaves `FOO` unknown.
A function whose braces sit inside macros (`BEGIN` / `END`) keeps its signature and the calls
in that span (`attrs.recovered: head`).

A BSD-only file (`src/unix/netbsd.c` listed only under `CMAKE_SYSTEM_NAME MATCHES "NetBSD"`)
is built for no known target. A call from shared code under `#if defined(__NetBSD__)` (or
FreeBSD / OpenBSD) is tagged with that empty platform set, so it is not reported missing on
Linux or Android.

Swift platform files: a file named `Foo+iOS.swift`, `Foo.macOS.swift` or `Foo_watchOS.swift`, or one in a
`iOS/` / `macOS/` / `watchOS/` / `tvOS/` / `visionOS/` folder, is built for that platform, unknown on the
other Apple platforms and absent elsewhere (`platform_expr` ends in `(platform file name)`). It is a guess, so it
never makes a dead branch. Xcode target membership or `.cg.yaml` `platforms.paths` wins over it, and
`platforms.path_conventions: false` turns it off.

One compile database per target build is the exact answer for C / C++ membership:
`platforms.compile_commands` maps a target to the `compile_commands.json` of that target's build
(`linux: build-linux/compile_commands.json`). A source file is built on the targets whose
database compiles it, not on the other listed targets, and unknown on targets without a
database (kept live). Headers are left out. It wins over the CMake lists and the path guess.
Databases for Apple or Windows targets need a build on that system; cg only reads them.
Exact mode runs scip-clang once per listed database (or reads `platforms.c_scip` prebuilt
indexes) and tags edges with `exact_target`. Heuristic `-D` macros are the union of those
databases; a flag whose value disagrees across targets stays unknown.

Swift exact mode takes one index store per SDK (`platforms.swift_index_stores`: `ios`,
`macos`, …). Kotlin exact mode takes one SCIP index per KMP target (`platforms.kotlin_scip`:
`android`, `jvm`, …). A missing store or index leaves that target heuristic. `CG_SWIFT_INDEX_STORE`
and `--scip` / `CG_KOTLIN_SCIP_FILE` still name a single index and win over the per-target map.

A guard (`if (Platform.OS !== 'ios') return`) tags the rest of the block with the negated
condition. A JS branch without braces ends at its line. Electron and Tauri process roles are
recorded by [bridges](bridges.md#electron-and-tauri). Bridge receiver files take the platform
of `android/` / `ios/` / `macos/`.

A condition that does not decide the target (`feature = "x"`, `Platform.Version > 30`) is
unknown. The code under it stays in every target's view. `cg platforms` and `cg coverage` count
unknown conditions.

## In the graph

| attr | on |
|---|---|
| `platforms` | targets the symbol or edge is built for (absent = every target). An `#else` lists the project's other targets, not every platform cg knows |
| `platforms_other` | non-target platforms where the condition also holds, for `--platform` on an undeclared target |
| `platform_expr`, `platform_at` | source condition and file:line |
| `platform_unknown` | targets the condition did not decide |
| `platform_variant_of` | sibling variants of one call (`storage.ios.ts`, a conditional-import stub, a per-`#if` Swift function) |
| `variant_platforms` | targets that definition is built for. Divergence counts any variant, so a caller with no condition of its own is not "missing" on a target another variant covers |
| `exact_target` | rust-analyzer ran for that cfg (`CG_RUST_TARGETS`, up to 3 non-host targets). What none resolves is added from syntax (`via: cfg-inactive`) |

A Swift member a variant does not define is not missing when the variant conforms to a protocol
that requires it, or when `init` comes from an SDK superclass (`attrs.external_supers`).
Kotlin common code binds to `expect`; a call from an `actual` binds to that `actual`.
`iosTest` / `androidUnitTest` are built for that platform.

Re-exports in a variant file count as its definitions (TS `export {a as b}`, Dart
`export … show`, a top-level tear-off). API-surface and missing-callee findings count them.

## Queries

`reaches`, `impact`, `downstream`, `path`, `routes` and `search` take `--platform TARGET`
(MCP: `platform`). The first line names the filter and how many conditions could not be
evaluated. A target symbol that is not built for the platform is named as such. Without
`--platform` the answer is the full graph, with labels like `[ios, android]`. An unknown name
exits 2 and lists the known targets.

| finding | meaning |
|---|---|
| VARIANTS | one symbol per platform, and which declared targets no variant covers |
| API SURFACE DIFFERS | a variant lacks a symbol its siblings define and importers use |
| REFERENCED WHERE THE CALLEE IS NOT BUILT | a live call or import on a target where the callee and every variant are absent |
| DEAD BRANCHES | code under nested conditions that no target meets together (`#elseif os(macOS)` inside `#if os(iOS)`, `#ifdef __APPLE__` inside `#ifdef __linux__`, `#[cfg(windows)]` inside `#[cfg(unix)]`) |

Dead branches are built for no target, so their references (calls, property reads and writes,
type uses, overrides) are left out of the graph: `readers`, `writers`, `callers` and `impact`
do not list them, with or without `--platform`. Symbols declared there keep their node with
`attrs.dead_branch` and `platforms: []`. Each region lists its file and lines, the conditions
that contradict (innermost first, with the targets each holds on), the symbols and the left-out
references; `cg index` counts them as `dead_branch_regions` / `dead_branch_references`.
A file's build membership (CMake list or compile database) that contradicts an `#if` inside
it is a dead branch too: a Linux-only file containing `#ifdef _WIN32`, or `-DFOO=0` against
`#if FOO`.
Not dead branches: a condition no known target meets by itself (`#ifdef __NetBSD__`, an
`aix.c` file, `targetEnvironment(macCatalyst)` without a Catalyst build), C conditions that also
select Cygwin / MSYS / MinGW or another OS, and a `win/` / `unix/` directory guess against an
`#ifdef` in the file.

Not findings: an import that spells `./Cam.ios` (tagged with that file's platform, so it is
not a use of the unsuffixed group on every target); a test file named `release.web.test.ts`
or a test that imports `./index.web`; a Swift call that uses an SDK initializer
where the project's `extension` is not built; C functions of the same name in separate `main()`
programs; a reference to code built for no declared target (`sunos.c`, counted, not listed).

React Native platform files that export `memo(Impl)`, `forwardRef(...)`, `React.memo(...)` or
`React.forwardRef(...)` count as definitions of that variant's component, including when the
call names a local function. A sibling that exports the same name is not an API-surface gap.

Test code whose platforms are only the project default (no `#if`, no Xcode membership) is
listed under FROM TEST CODE WHOSE PLATFORMS ARE THE PROJECT DEFAULT. A test narrowed by `#if` or
by its target's `SUPPORTED_PLATFORMS` stays in the main missing-callee list.

`--target ios` keeps one target.
`--kind variants|api_surface|missing_callee|missing_callee_tests|dead_branch` keeps one kind. MCP:
`platforms`, `platform_divergence(target, kind)`.

```yaml
platforms:
  targets: [ios, android, web]
  paths:
    "src/win32/**": [windows]
    "src/posix/**": [unix]     # native = every non-web target
  file_suffixes: true          # .ios.ts / .android.ts
  path_conventions: true       # win/ and *_win.c
  cmake_membership: true       # per-platform CMake source lists
  compile_commands:            # one compile database per target build
    linux: build-linux/compile_commands.json
  c_scip:                      # optional prebuilt scip-clang index per target
    linux: build-linux/index.scip
  swift_index_stores:          # one index store per SDK
    ios: idx/ios
    macos: idx/macos
  kotlin_scip:                 # one SCIP index per KMP target
    android: idx/android.scip
    jvm: idx/jvm.scip
  jvm: jvm                     # plain KMP jvm(): jvm (default) or desktop
  processes:                   # Electron / Tauri process roles (bridges.md)
    "src/main/**": main
  xcode_membership: true
```

`cg config show` lists the effective values and where each one came from. `cg index` records
`platforms` in the stats: targets, conditions, tagged symbols and references, per-target counts,
divergence findings, seconds.

```text
$ cg impact function:lib/storage/storage_web.dart#save --db out/app.db --platform ios
platform: ios (5 nodes and 11 references not built for it left out; 0 conditions could not be evaluated)
not built for ios: function:lib/storage/storage_web.dart#save
```

Rust exact mode resolves the host configuration, then runs once per other target the `cfg`
conditions name (up to 3, `CG_RUST_TARGETS`). References under another target's `cfg`
are exact (`attrs.exact_target`). What none of those runs resolves is added from the syntax
layer (`via: cfg-inactive`), so every target's callers are in the graph.

A call that resolves to one variant (`storage.ios.ts`, the stub of a conditional import, the
host `cfg` in rust-analyzer, a Swift function defined once per `#if`) is also linked to its
siblings, with `attrs.platform_variant_of`. `impact` on `storage.android.ts#save` finds callers
that import `./storage`. Re-exports in a variant file count as its definitions: TS
`export {a as b} from './m'`, `export *`, `export const X = Y` (`attrs.reexports`), Dart
`export 'src/x.dart' show f` and a top-level tear-off in a conditional-import library. A call
through the variant reaches the re-exported definition.

Parentheses in a Swift condition (`(os(iOS) && canImport(CoreTelephony)) || os(tvOS)`) are
evaluated as written. Comments and other declarations between `#if` branches do not merge the
types. A nested type follows its variant.

Kingfisher's tests are built for watchOS (`build` only, never `test`), which gives 35
project-default test findings. Spot checks on ripgrep, alacritty, libuv, curl, dart-lang/http,
localsend and bluesky social-app: [platform-specific code](validation-log.md#platform-specific-code)
.
