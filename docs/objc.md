# Objective-C

What `.m` / `.mm` add beyond [Install](install.md), [CLI specs](cli.md#query-targets-specs), and [Graph schema](schema.md): the heuristic syntax layer and the ids those pages do not spell out. Toolchain fit: `cg doctor`. Why a file stayed heuristic: `cg coverage`. Bridge receivers attach to these nodes so `downstream` continues past a native entry method. See [Web / native bridges](bridges.md).

## Modes

| mode | calls | needs |
|---|---|---|
| heuristic (default) | `[self sel]`, `[Class sel]`, then a unique selector in the project. Labelled `heuristic` | none (regex over `.m` / `.mm`) |

`--min-confidence resolved` (or `exact`) hides those call edges. Xcode `DerivedData`, CocoaPods `Pods`, Carthage, and `xcuserdata` are skipped.

## What is extracted

| node | id |
|---|---|
| file | `file:objc:<path>` |
| class | `class:objc:<Class>` |
| method | `method:objc:<Class>.<selector>` |

`RCT_EXPORT_METHOD` / `RCT_REMAP_METHOD` selectors use the same method ids the bridge scanner already used for stub receivers, so a Calendar module export stays one node. Instance methods (`-`) and class methods (`+`) set `attrs.objc_kind`.

Calls inside a method body become `CALLS` edges. `[self helper]`, `[super helper]`, and `[Helper run:]` bind to a method of that class when the class is in the project. A selector that is unique in the project is a fallback.

## Bridges

React Native `RCT_EXPORT_METHOD`, Capacitor `CAP_PLUGIN` headers, Flutter `FlutterMethodChannel`, Cordova `CDVPlugin`, and native UI `RCT_EXPORT_VIEW_PROPERTY` attach to these method nodes. A method the plugin did not index is still a stub (`attrs.bridge_stub`).
