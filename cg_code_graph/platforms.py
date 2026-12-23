"""Platform-specific code and multi-target builds: platform tags, the --platform filter and the divergence query.

One source tree often builds several targets (Windows / Linux / macOS from one Rust or C code base, iOS / Android /
web from one Flutter or React Native app). The index records which targets each piece of code exists on:

  node.attrs / edge.attrs   platforms         targets the code (or the reference) exists on; absent = every target
                            platform_expr     the source condition(s), e.g. `cfg(windows)`, `#if defined(__APPLE__)`
                            platform_at       file:line of the condition
                            platform_unknown  targets where part of the condition could not be evaluated (kept live)

Each language layer adds the conditions of its own idioms (see docs/platforms.md):

  Rust        #[cfg(...)] on items, `mod` declarations, statements and `#![cfg]`; `if cfg!(...)` branches
  C / C++     #if / #ifdef / #elif regions over the platform macros (_WIN32, __APPLE__ + TARGET_OS_*, __linux__,
              __ANDROID__, __EMSCRIPTEN__, BSDs); platform directories and file names (src/win/, unix/, foo_linux.c)
  Dart        conditional imports and exports (`import 'a.dart' if (dart.library.io) 'b.dart'`),
              Platform.isX / kIsWeb / defaultTargetPlatform branches, ternaries and switches
  TypeScript  React Native / Expo platform files (.ios.ts, .android.ts, .native.ts, .web.ts, also tsx / js / jsx),
              Platform.OS checks, Platform.select({...}), Node / Electron process.platform checks
  any         .cg.yaml platforms.paths globs

A condition is evaluated three-valued for every known target (True / False / unknown): a part cg cannot evaluate
(a feature flag, `HAVE_SOUND`, an arch check) keeps the code live on that target and is listed as unknown.

Variant implementations (one symbol defined per platform: `#[cfg(windows)] fn config_dir` + `#[cfg(unix)] fn
config_dir`, storage.ios.ts + storage.android.ts, a conditional-import stub and its io / web libraries) are grouped:
every reference to one variant also reaches the others, each tagged with its own platforms, so `impact` / `reaches`
on any target follow the implementation that target builds.
"""
from __future__ import annotations

import dataclasses
import fnmatch
import json
import os
import re
from collections import defaultdict
from pathlib import Path
from . import presets

# dependency / VCS directories every walk skips (cg_code_graph/presets/common.yaml skip_dirs)
COMMON_SKIP = presets.skip_dirs("common")

KNOWN = ("windows", "linux", "macos", "ios", "android", "web", "tvos", "watchos", "visionos", "jvm")
DESKTOP = ("windows", "linux", "macos")
APPLE = ("macos", "ios", "tvos", "watchos", "visionos")
ALIASES = {"win": "windows", "win32": "windows", "win64": "windows", "darwin": "macos", "mac": "macos", "osx": "macos",
           "macosx": "macos", "iphoneos": "ios", "iphone": "ios", "ipados": "ios", "browser": "web", "wasm": "web",
           "wasm32": "web", "js": "web", "emscripten": "web", "appletvos": "tvos", "xros": "visionos",
           "visionos": "visionos", "tvos": "tvos", "watchos": "watchos", "java": "jvm", "jdk": "jvm"}
APPLE_SRC = re.compile(r"\.(swift|c|h|cc|cpp|cxx|hh|hpp|hxx|m|mm)$")    # what an Xcode project compiles
IPHONE_FAMILY = {"ios", "tvos", "watchos", "visionos"}
UNIX = ("linux", "macos", "ios", "android", "tvos", "watchos", "visionos")
BIG = 10 ** 9


def norm(name: str | None) -> str | None:
    """'Darwin' -> 'macos', 'win32' -> 'windows', 'ios' -> 'ios'; None for a name that is not a known target."""
    if not name:
        return None
    n = str(name).strip().lower()
    n = ALIASES.get(n, n)
    return n if n in KNOWN else None


def resolve_platform(name: str) -> str:
    """A --platform value -> known target name; ValueError naming the known targets otherwise."""
    p = norm(name)
    if p is None:
        raise ValueError(f"unknown platform {name!r}: known targets are {', '.join(KNOWN)} "
                         f"(aliases: {', '.join(sorted(ALIASES))})")
    return p


# ------------------------------------------------------------------ evaluation: cfg-style trees
DART_NATIVE_LIBS = {"io", "ffi", "isolate", "cli", "developer", "nativewrappers", "mirrors"}
DART_WEB_LIBS = {"html", "js", "js_util", "js_interop", "js_interop_unsafe", "web_audio", "web_gl", "indexed_db", "svg",
                 "web_sql"}


def eval_atom(key: str, val: str | None, p: str):
    """One condition atom on target p: True / False / None (unknown)."""
    if key == "platform":                         # Platform.OS === 'ios', Platform.isIOS, kIsWeb, file suffixes
        v = ALIASES.get((val or "").lower(), (val or "").lower())
        return p == v
    if key == "never":                            # a condition no known target meets (Swift `os(macOS)` in a Catalyst-only app)
        return False
    if key == "unknown_on":                       # true or false on that target, false elsewhere (#74)
        return None if p == val else False
    if key == "native":                           # React Native `.native.ts` / Platform.select native: every non-web target
        return p != "web"
    if key == "target_platform":                  # Flutter TargetPlatform: on the web it is the browser's OS
        return None if p == "web" else p == val
    if key == "dart_library":
        if val in DART_NATIVE_LIBS:
            return p != "web"
        if val in DART_WEB_LIBS:
            return p == "web"
        return None
    if key == "unix":
        return p in UNIX
    if key == "windows":
        return p == "windows"
    if key == "target_os":
        v = ALIASES.get(val or "", val or "")
        if v in ("emscripten", "unknown", "wasi", "none"):
            return None if p == "web" else False
        return p == v
    if key == "target_family":
        if val == "unix":
            return p in UNIX
        if val == "windows":
            return p == "windows"
        if val == "wasm":
            return p == "web"
        return None
    if key == "target_vendor":
        if val == "apple":
            return p in APPLE
        return None
    if key == "target_arch":
        if val in ("wasm32", "wasm64"):
            return p == "web"
        return False if p == "web" else None
    if key == "target_env" and val == "msvc":
        return None if p == "windows" else False
    return None


def eval_tree(t, p: str):
    k = t[0]
    if k == "atom":
        return eval_atom(t[1], t[2], p)
    if k == "not":
        v = eval_tree(t[1], p)
        return None if v is None else (not v)
    vals = [eval_tree(x, p) for x in t[1]]
    if k == "all":
        if any(v is False for v in vals):
            return False
        return True if all(v is True for v in vals) else None
    if any(v is True for v in vals):
        return True
    return False if vals and all(v is False for v in vals) else None


# ------------------------------------------------------------------ evaluation: C preprocessor
# macro -> value per target ("1" / "0" defined with that value, None = may or may not be defined); every macro in
# C_MACROS that a target does not list is undefined there
C_FACTS: dict[str, dict[str, str | None]] = {
    "windows": {"_WIN32": "1", "WIN32": "1", "__WIN32__": "1", "_WINDOWS": None, "_WIN64": None, "_MSC_VER": None,
                "__MINGW32__": None, "__MINGW64__": None, "__CYGWIN__": None, "WINAPI_FAMILY": None},
    "linux": {"__linux__": "1", "__linux": "1", "linux": None, "__gnu_linux__": "1", "__unix__": "1", "__unix": "1",
              "unix": None, "__GLIBC__": None},
    "android": {"__linux__": "1", "__linux": "1", "linux": None, "__ANDROID__": "1", "ANDROID": None, "__BIONIC__": "1",
                "__unix__": "1", "__unix": "1", "unix": None, "__ANDROID_API__": None},
    "macos": {"__APPLE__": "1", "__MACH__": "1", "TARGET_OS_MAC": "1", "TARGET_OS_OSX": "1", "TARGET_OS_IPHONE": "0",
              "TARGET_OS_IOS": "0", "TARGET_OS_SIMULATOR": "0", "TARGET_IPHONE_SIMULATOR": "0", "TARGET_OS_TV": "0",
              "TARGET_OS_WATCH": "0", "TARGET_OS_VISION": "0", "TARGET_OS_MACCATALYST": "0", "__APPLE_CC__": None},
    "ios": {"__APPLE__": "1", "__MACH__": "1", "TARGET_OS_MAC": "1", "TARGET_OS_OSX": "0", "TARGET_OS_IPHONE": "1",
            "TARGET_OS_IOS": "1", "TARGET_OS_SIMULATOR": None, "TARGET_IPHONE_SIMULATOR": None, "TARGET_OS_TV": "0",
            "TARGET_OS_WATCH": "0", "TARGET_OS_VISION": "0", "TARGET_OS_MACCATALYST": None, "__APPLE_CC__": None},
    "tvos": {"__APPLE__": "1", "__MACH__": "1", "TARGET_OS_MAC": "1", "TARGET_OS_OSX": "0", "TARGET_OS_IPHONE": "1",
             "TARGET_OS_IOS": "0", "TARGET_OS_SIMULATOR": None, "TARGET_IPHONE_SIMULATOR": None, "TARGET_OS_TV": "1",
             "TARGET_OS_WATCH": "0", "TARGET_OS_VISION": "0", "TARGET_OS_MACCATALYST": "0", "__APPLE_CC__": None},
    "watchos": {"__APPLE__": "1", "__MACH__": "1", "TARGET_OS_MAC": "1", "TARGET_OS_OSX": "0", "TARGET_OS_IPHONE": "1",
                "TARGET_OS_IOS": "0", "TARGET_OS_SIMULATOR": None, "TARGET_IPHONE_SIMULATOR": None, "TARGET_OS_TV": "0",
                "TARGET_OS_WATCH": "1", "TARGET_OS_VISION": "0", "TARGET_OS_MACCATALYST": "0", "__APPLE_CC__": None},
    "visionos": {"__APPLE__": "1", "__MACH__": "1", "TARGET_OS_MAC": "1", "TARGET_OS_OSX": "0", "TARGET_OS_IPHONE": "1",
                 "TARGET_OS_IOS": "0", "TARGET_OS_SIMULATOR": None, "TARGET_IPHONE_SIMULATOR": None, "TARGET_OS_TV": "0",
                 "TARGET_OS_WATCH": "0", "TARGET_OS_VISION": "1", "TARGET_OS_MACCATALYST": "0", "__APPLE_CC__": None},
    "web": {"__EMSCRIPTEN__": "1", "EMSCRIPTEN": None, "__wasm__": "1", "__wasm32__": None, "__wasm64__": None,
            "__unix__": "1", "__unix": "1", "unix": None},
    "jvm": {},                         # a KMP JVM target is not an OS; C platform macros stay undefined
}
C_OTHER_OS = ("__FreeBSD__", "__OpenBSD__", "__NetBSD__", "__DragonFly__", "__sun", "__sun__", "_AIX", "__HAIKU__",
              "__Fuchsia__", "__QNX__", "__CYGWIN32__", "__MSYS__", "__hpux", "__GNU__", "__OS400__", "__VMS", "__MVS__",
              "__ZEPHYR__", "__redox__", "__PASE__", "__illumos__")
C_MACROS = set(C_OTHER_OS) | {m for f in C_FACTS.values() for m in f}


def eval_c(expr: str, p: str, macros: dict[str, str] | None = None):
    from .plugins.native.gates import eval_pp
    facts = C_FACTS[p]
    defines = {m: v for m, v in facts.items() if v is not None}
    undefined = {m for m in C_MACROS if m not in facts}
    if macros:
        # platform macros stay target-based: a Linux compile database's `-D_WIN32` does not rewrite the Windows view
        for m, v in macros.items():
            if m not in C_MACROS:
                defines[m] = v
                undefined.discard(m)
    return eval_pp(expr, defines, undefined)


def c_relevant(expr: str) -> bool:
    return any(m in C_MACROS for m in re.findall(r"[A-Za-z_]\w*", expr))


def c_macros_decide(expr: str, macros: dict[str, str] | None) -> bool:
    """True when a non-platform macro the build defines makes `expr` evaluable (`#if FOO` with `-DFOO=0`)."""
    if not macros:
        return False
    names = re.findall(r"[A-Za-z_]\w*", expr)
    return any(m in macros and m not in C_MACROS for m in names)


# ------------------------------------------------------------------ conditions and marks
class Cond:
    """A platform condition: kind 'tree' (cfg-style tree) or 'c' (preprocessor expression), with its source text."""
    __slots__ = ("kind", "expr", "text", "_v", "macros", "build_false")

    def __init__(self, kind: str, expr, text: str, macros: dict[str, str] | None = None):
        self.kind, self.expr, self.text = kind, expr, text
        self.macros = macros or None
        self._v = None
        self.build_false = False

    def values(self) -> dict[str, bool | None]:
        if self._v is None:
            if self.kind == "c":
                self._v = {p: eval_c(self.expr, p, self.macros) for p in KNOWN}
                if (self.macros and c_macros_decide(self.expr, self.macros)
                        and all(v is False for v in self._v.values())
                        and not C_ELSEWHERE.search(self.text or self.expr or "")):
                    self.build_false = True
            else:
                self._v = {p: eval_tree(self.expr, p) for p in KNOWN}
        return self._v

    def relevant(self) -> bool:
        """Does the condition tell targets apart (some target False, or True on some and unknown on others)?"""
        v = self.values()
        if any(x is False for x in v.values()):
            return True
        return False


def cfg_cond(pred: str, text: str | None = None) -> Cond:
    from .plugins.native.gates import parse_cfg
    return Cond("tree", parse_cfg(pred), text or f"cfg({pred})")


def mark(builder, file: str, start: int, end: int, cond: Cond, line: int | None = None, scol: int | None = None,
         ecol: int | None = None, nodes: bool = True) -> None:
    """Record that code in file[start:end] (1-based lines, inclusive; optional 0-based columns on the first / last
    line) exists only where `cond` holds. Applied to nodes defined there (nodes=True) and references made there."""
    if not cond.relevant():
        return
    builder.platform_marks.append({"file": file, "start": start, "end": end, "scol": scol, "ecol": ecol, "cond": cond,
                                   "line": line or start, "nodes": nodes})


def snapshot_confidence(builder) -> dict:
    """Edge key -> confidence, so a later exact upgrade of a heuristic edge is visible."""
    return {k: e.confidence for k, e in builder.edges.items()}


def tag_exact_target(builder, before: dict, target: str | None) -> None:
    """Tag exact / resolved edges this target's index added or upgraded. An edge a later target also
    produces lists every such target on `exact_targets`."""
    if not target:
        return
    for key, e in builder.edges.items():
        if e.confidence not in ("exact", "resolved"):
            continue
        was = before.get(key)
        if was not in ("exact", "resolved"):
            e.attrs["exact_target"] = target
            continue
        prev = e.attrs.get("exact_target")
        listed = list(e.attrs.get("exact_targets") or ([prev] if prev else []))
        if listed and target not in listed:
            listed.append(target)
            e.attrs["exact_targets"] = listed
            e.attrs.pop("exact_target", None)


def resolve_under(root: Path, path: str) -> Path:
    p = Path(path)
    return p if p.is_absolute() else (Path(root) / p)


def _combine(vals: list[dict]) -> dict:
    out = {}
    for p in KNOWN:
        xs = [v[p] for v in vals]
        out[p] = False if any(x is False for x in xs) else (True if all(x is True for x in xs) else None)
    return out


# ------------------------------------------------------------------ file conventions
RN_TEST_SUFFIX_RE = re.compile(r"^(?P<stem>.+?)\.(?P<plat>ios|android|native|web|windows|macos)[.-](?:test|spec)\.[cm]?[jt]sx?$")
RN_EXPLICIT_IMPORT_RE = re.compile(r"""(?:from|import|require\s*\()\s*['"](\.{1,2}/[^'"]*\.(?:ios|android|native|web|windows|macos))['"]""")
RN_SUFFIX_RE = re.compile(r"^(?P<stem>.+?)\.(?P<plat>ios|android|native|web|windows|macos)\.(?P<ext>[cm]?[jt]sx?)$")
RN_DEPS = ("react-native", "expo", "react-native-web", "react-native-windows", "react-native-macos")
C_EXT = re.compile(r"\.(c|h|cc|cpp|cxx|hh|hpp|hxx|ipp|inl|m|mm)$")
PATH_DIRS = {"win": "windows", "win32": "windows", "windows": "windows", "unix": "unix", "posix": "unix",
             "linux": "linux", "darwin": "macos", "macos": "macos", "osx": "macos", "mac": "macos", "ios": "ios",
             "android": "android", "emscripten": "web", "wasm": "web"}
C_SOURCE_EXT = {"c", "cc", "cpp", "cxx", "m", "mm"}
PATH_STEM = re.compile(r"(?:^|[_-])(win32|win|windows|unix|posix|linux|darwin|macos|osx|ios|android|emscripten)$", re.I)
# files named after an OS outside the known targets (src/unix/aix.c, os390.c): built for none of them
OTHER_OS_STEM = re.compile(r"(?:^|[_-])(aix|sunos|solaris|os390|zos|ibmi|freebsd|openbsd|netbsd|dragonfly|haiku|qnx|"
                           r"cygwin|hurd|illumos|pase)$", re.I)


# Swift platform files (#225): `Foo+iOS.swift`, `Foo.macOS.swift`, `Foo_watchOS.swift`, or a folder `macOS/` / `iOS/`
# of a multiplatform app. A guess: built for that platform, unknown on the other Apple platforms, absent elsewhere
SWIFT_PLAT = {"ios": "ios", "iphone": "ios", "ipados": "ios", "macos": "macos", "osx": "macos", "mac": "macos",
              "appkit": "macos", "tvos": "tvos", "watchos": "watchos", "visionos": "visionos", "xros": "visionos"}
SWIFT_STEM = re.compile(r"[+._-](iOS|iPhone|iPadOS|macOS|OSX|Mac|AppKit|tvOS|watchOS|visionOS|xrOS)$")
SWIFT_DIR = re.compile(r"^(iOS|iPadOS|macOS|OSX|tvOS|watchOS|visionOS|xrOS)$")
APPLE = ("ios", "macos", "tvos", "watchos", "visionos")


def swift_path_convention(rel: str) -> tuple[str, str] | None:
    parts = rel.split("/")
    stem = parts[-1][:-len(".swift")] if parts[-1].endswith(".swift") else None
    if stem is None:
        return None
    m = SWIFT_STEM.search(stem)
    if m:
        return SWIFT_PLAT[m.group(1).lower()], f"file name {parts[-1]}"
    for d in parts[:-1]:
        if SWIFT_DIR.match(d):
            return SWIFT_PLAT[d.lower()], f"directory {d}/"
    return None


def _plat_atom(name: str):
    if name == "other":                            # an OS outside the known targets
        return ("atom", "platform", "__other__")
    if name == "unix":
        return ("atom", "unix", None)
    if name == "native":
        return ("atom", "native", None)
    return ("atom", "platform", name)


def path_convention(rel: str) -> tuple[str, str] | None:
    """C / C++ platform directories and file names: ('windows', 'directory win/') for src/win/fs.c."""
    parts = rel.split("/")
    stem, _, ext = parts[-1].rpartition(".")
    if ext.lower() in C_SOURCE_EXT:      # a header named after a platform (macos.h) is usually included everywhere
        if OTHER_OS_STEM.search(stem):
            return "other", f"file name {parts[-1]}"
        m = PATH_STEM.search(stem)
        if m and not (m.group(1).lower() in ("unix", "posix") and any(d.lower() in PATH_DIRS for d in parts[:-1])):
            w = m.group(1).lower()       # src/unix/linux.c: the file name is narrower than its directory
            return PATH_DIRS.get(w, w), f"file name {parts[-1]}"
    for d in parts[:-1]:
        if d.lower() in PATH_DIRS:
            return PATH_DIRS[d.lower()], f"directory {d}/"
    return None


def uses_react_native(root: Path) -> bool:
    for pj in [root / "package.json", *root.glob("*/package.json"), *root.glob("*/*/package.json")]:
        if not COMMON_SKIP.isdisjoint(pj.parts) or not pj.is_file():
            continue
        try:
            d = json.loads(pj.read_text(encoding="utf-8", errors="replace"))
        except (ValueError, OSError):
            continue
        deps = {**(d.get("dependencies") or {}), **(d.get("devDependencies") or {}), **(d.get("peerDependencies") or {})}
        if any(k in deps for k in RN_DEPS):
            return True
    return False


# ------------------------------------------------------------------ targets of the project
def declared_targets(root: Path, cfg: dict, marks: list, langs: set[str]) -> tuple[list[str], dict[str, str]]:
    """Targets the project builds: .cg.yaml platforms.targets, else Flutter platform folders, the Expo / React
    Native config, Electron / Tauri (desktop), else the desktop targets plus every target a condition names on its
    own (target_os = "android", __EMSCRIPTEN__). Returns (targets, target -> where it came from)."""
    pc = (cfg or {}).get("platforms") or {}
    if pc.get("targets"):
        return list(pc["targets"]), {t: cfg.get("file", ".cg.yaml") for t in pc["targets"]}
    src: dict[str, str] = {}
    for pub in [root / "pubspec.yaml", *root.glob("*/pubspec.yaml"), *root.glob("*/*/pubspec.yaml")]:
        if not pub.is_file() or "flutter" not in pub.read_text(encoding="utf-8", errors="replace"):
            continue
        for d in ("android", "ios", "web", "macos", "windows", "linux"):
            if (pub.parent / d).is_dir():
                src.setdefault(norm(d), f"Flutter folder {(pub.parent / d).relative_to(root).as_posix()}/")
    for app in [root / "app.json", *root.glob("*/app.json"), *root.glob("*/*/app.json")]:
        if not COMMON_SKIP.isdisjoint(app.parts) or not app.is_file():
            continue
        try:
            ex = (json.loads(app.read_text(encoding="utf-8", errors="replace")) or {}).get("expo")
        except (ValueError, OSError, AttributeError):
            continue
        if isinstance(ex, dict):
            for t in ex.get("platforms") or ["ios", "android"]:
                if norm(t):
                    src.setdefault(norm(t), f"{app.relative_to(root).as_posix()} expo.platforms")
    for cap in [*root.glob("capacitor.config.*"), *root.glob("*/capacitor.config.*"), *root.glob("*/*/capacitor.config.*")]:
        if cap.suffix not in (".ts", ".js", ".json") or not COMMON_SKIP.isdisjoint(cap.parts):
            continue
        where = cap.relative_to(root).as_posix()
        for d in ("android", "ios"):
            if (cap.parent / d).is_dir():
                src.setdefault(d, f"Capacitor {d}/ project next to {where}")
        if src:
            src.setdefault("web", f"Capacitor web build ({where})")
    if not src and langs & {"ts", "typescript"} and uses_react_native(root):
        for d in ("ios", "android"):
            src.setdefault(d, "React Native")
        for dep, t in (("react-native-web", "web"), ("react-native-windows", "windows"), ("react-native-macos", "macos")):
            if _has_dep(root, dep):
                src.setdefault(t, f"{dep} dependency")
    if not src:                     # Kotlin Multiplatform first: its iosApp/ Xcode project is one consumer of it
        _kmp_targets(root, src, cfg)
    if not src:
        xcode = _swift_package_targets(root, src)
        if src and not xcode:   # SwiftPM platforms: only sets Apple minimums; it builds elsewhere too: the targets
            for m in marks or []:          # conditions name (an Xcode app builds only what its project lists)
                if _positive(m["cond"]):
                    for p, x in m["cond"].values().items():
                        if x is True and p not in src and p in ("linux", "windows", "android", "web"):
                            src[p] = f"named by {m['cond'].text} @ {m['file']}:{m['line']}"
        elif src:           # an Xcode app next to code in other languages (an android/ module): what that code names
            for m in marks or []:
                only = [p for p, x in m["cond"].values().items() if x is True]
                if (only in (["android"], ["web"]) and only[0] not in src and _positive(m["cond"])
                        and not APPLE_SRC.search(m["file"])):     # (a build script's win32 check is no app target)
                    src[only[0]] = f"named by {m['cond'].text} @ {m['file']}:{m['line']}"
    if not src:                     # Tauri 2 mobile: src-tauri/gen/android, src-tauri/gen/apple
        for d, t in (("android", "android"), ("apple", "ios")):
            if (root / "src-tauri" / "gen" / d).is_dir():
                src.setdefault(t, f"Tauri mobile project src-tauri/gen/{d}/")
        if src:
            for d in DESKTOP:
                src.setdefault(d, "Tauri desktop app")
    if not src and (_has_dep(root, "electron") or (root / "src-tauri" / "tauri.conf.json").is_file()):
        for d in DESKTOP:
            src.setdefault(d, "Electron / Tauri desktop app")
    if not src and marks and all(m.get("bridge") for m in marks):
        for m in marks:            # only native bridge modules are platform-specific: their platforms
            for p, x in m["cond"].values().items():
                if x is True:
                    src.setdefault(p, f"native bridge module {m['file']}")
    if not src and marks:
        for d in DESKTOP:
            src[d] = "desktop default (native code conditions)" if langs & {"rust", "c_cpp"} else "desktop default"
        for m in marks:
            v = m["cond"].values()
            only = [p for p, x in v.items() if x is True]
            if "ios" in only and set(only) <= IPHONE_FAMILY:
                only = ["ios"]      # TARGET_OS_IPHONE, canImport(UIKit): names iOS (tvOS / watchOS only on their own)
            if len(only) == 1 and only[0] not in src and _positive(m["cond"]):
                src[only[0]] = f"named by {m['cond'].text} @ {m['file']}:{m['line']}"
    order = [p for p in KNOWN if p in src]
    return order, {p: src[p] for p in order}


KMP_TARGET = [(re.compile(r"\b(?:androidTarget|android|androidLibrary|androidNative(?:Arm32|Arm64|X86|X64))\s*[({]"), "android"),
              (re.compile(r"\bios(?:X64|Arm64|SimulatorArm64)?\s*[({]"), "ios"),
              (re.compile(r"\btvos(?:X64|Arm64|SimulatorArm64)?\s*[({]"), "tvos"),
              (re.compile(r"\bwatchos(?:X64|Arm64|SimulatorArm64|Arm32|DeviceArm64)?\s*[({]"), "watchos"),
              (re.compile(r"\bmacos(?:X64|Arm64)\s*[({]"), "macos"),
              (re.compile(r"\blinux(?:X64|Arm64)\s*[({]"), "linux"),
              (re.compile(r"\bmingwX64\s*[({]"), "windows"),
              (re.compile(r"\b(?:js|wasmJs|wasmWasi|wasm)\s*[({]"), "web")]
# the multiplatform plugin applied: kotlin("multiplatform"), id("org.jetbrains.kotlin.multiplatform"),
# alias(libs.plugins.kotlin.multiplatform) / alias(libs.plugins.kotlinMultiplatform), apply plugin: 'kotlin-multiplatform'
_KMP_PLUGIN = re.compile(r"kotlin\s*\(\s*\"multiplatform\"|kotlin\.multiplatform\b|['\"]kotlin-multiplatform['\"]|"
                         r"plugins\.(?:kotlin\.)?(?:kotlinM|m)ultiplatform\b|plugins\.kmp\b")
_KMP_DESKTOP = re.compile(r"\bjvm\s*\(\s*\"desktop\"|compose\.desktop\b|\bcompose\s*\.\s*desktop\s*\{")
_KMP_JVM = re.compile(r"\bjvm\s*[({]")


def _swift_package_targets(root: Path, src: dict) -> bool:
    """Apple targets from the build files (#74): the platforms of the Xcode projects' targets (SDKROOT,
    SUPPORTED_PLATFORMS, SUPPORTS_MACCATALYST), else SwiftPM `platforms: [.iOS(.v15), .macOS(.v12)]` (the root
    manifest, else the local packages'). True when an Xcode project named them."""
    from .xcode import apple_build
    ab = apple_build(root)
    for p, where in ab["targets"].items():
        src.setdefault(p, where)
    for pk in [root / "Package.swift", *root.glob("*/Package.swift")]:
        if not pk.is_file() or not src:
            continue
        txt = pk.read_text(encoding="utf-8", errors="replace")
        srv = re.search(r"github\.com/(vapor/vapor|hummingbird-project/hummingbird|swift-server/[\w-]+)", txt)
        if srv:
            src.setdefault("linux", f"{pk.relative_to(root).as_posix()} server-side Swift dependency ({srv.group(1)})")
    # an Xcode app without a root manifest builds only what its project lists (a package also builds elsewhere)
    return any(" target " in w for w in ab["targets"].values()) and not (root / "Package.swift").is_file()


def jvm_platforms(cfg: dict | None) -> tuple[str, ...]:
    """Platforms a plain KMP `jvm()` / `jvmMain` maps to: `jvm` (default) or desktop OS targets."""
    mode = ((cfg or {}).get("platforms") or {}).get("jvm") or "jvm"
    return DESKTOP if mode == "desktop" else ("jvm",)


def _kmp_targets(root: Path, src: dict, cfg: dict | None = None) -> None:
    """Kotlin Multiplatform targets declared in the `kotlin { }` block of build.gradle(.kts) (root, one or two levels
    down): androidTarget(), iosArm64(), jvm(), jvm("desktop"), js(), wasmJs(), linuxX64(), mingwX64(), macosArm64()."""
    files = [p for g in ("build.gradle.kts", "build.gradle", "*/build.gradle.kts", "*/build.gradle",
                         "*/*/build.gradle.kts", "*/*/build.gradle") for p in root.glob(g)]
    jvm_plats = jvm_platforms(cfg)
    for f in sorted(set(files)):
        if not f.is_file() or not COMMON_SKIP.isdisjoint(f.relative_to(root).parts):
            continue
        txt = f.read_text(encoding="utf-8", errors="replace")
        if not _KMP_PLUGIN.search(txt):
            continue
        txt = re.sub(r"//[^\n]*|/\*.*?\*/", " ", txt, flags=re.S)
        where = f.relative_to(root).as_posix()
        for rx, plat in KMP_TARGET:
            m = rx.search(txt)
            if m:
                src.setdefault(plat, f"{where} kotlin {{ {m.group(0).rstrip('({ ')}() }}")
        if _KMP_DESKTOP.search(txt):
            for d in DESKTOP:
                src.setdefault(d, f"{where} kotlin {{ jvm(\"desktop\") }}")
        elif _KMP_JVM.search(txt):
            label = "desktop" if jvm_plats == DESKTOP else "jvm"
            for d in jvm_plats:
                src.setdefault(d, f"{where} kotlin {{ jvm() }} ({label})")


def _positive(c: "Cond") -> bool:
    """Does the condition name its target positively (`target_os = "android"`, `defined(__ANDROID__)`)? A fallback
    branch (`not(any(unix, windows))`, `#else`) is true on some exotic target without naming it."""
    if c.kind == "c":
        return "!" not in c.expr

    def walk(t):
        if not isinstance(t, tuple):
            return True
        if t[0] == "not":
            return False
        if t[0] in ("all", "any"):
            return all(walk(x) for x in t[1])
        return True
    return walk(c.expr)


def _has_dep(root: Path, name: str) -> bool:
    pj = root / "package.json"
    try:
        d = json.loads(pj.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return False
    return any(name in (d.get(k) or {}) for k in ("dependencies", "devDependencies"))


# ------------------------------------------------------------------ the index pass
def _local_name(n) -> str:
    nm = n.name or n.id.split(":", 1)[-1]
    for sep in ("#", "::", "."):
        nm = nm.rsplit(sep, 1)[-1]
    return nm.split("@", 1)[0]


def _inside(m: dict, line: int, name: str | None, lines_of) -> bool | None:
    """Is a reference / definition on `line` (to / named `name`) inside mark m? None when undecidable."""
    if line is None:
        return m["start"] <= 1 and m["end"] >= BIG
    if line < m["start"] or line > m["end"]:
        return False
    if m["scol"] is None or (m["start"] < line < m["end"]):
        return True
    txt = lines_of(m["file"], line)
    if txt is None or not name:
        return None
    occ = [x.start() for x in re.finditer(rf"(?<![\w$]){re.escape(name)}(?![\w$])", txt)]
    if not occ:
        return None
    ins = [(line > m["start"] or c >= m["scol"]) and (line < m["end"] or c < m["ecol"]) for c in occ]
    return True if all(ins) else (False if not any(ins) else None)


def apply(project, builder) -> dict:
    """Index pass: collect the platform conditions of every language, tag nodes and edges, link variant
    implementations, and find divergence. Returns the `platforms` index stats (empty dict: no platform-specific code)."""
    cfg = project.options.get("config") or {}
    pc = cfg.get("platforms") or {}
    root = Path(project.root)
    marks = list(builder.platform_marks)
    nodes_by_file: dict[str, list] = defaultdict(list)
    for n in builder.nodes.values():
        if n.file:
            nodes_by_file[n.file].append(n)
    langs = {lang for f, ns in nodes_by_file.items() for lang in (ns[0].lang,)}
    texts: dict[str, list[str] | None] = {}

    def lines_of(f: str, line: int):
        if f not in texts:
            try:
                texts[f] = (root / f).read_text(encoding="utf-8", errors="replace").split("\n")
            except OSError:
                texts[f] = None
        t = texts[f]
        return t[line - 1] if t is not None and 0 < line <= len(t) else None

    # source-text checks (Platform.OS, Platform.isX, kIsWeb, cfg!(...), process.platform)
    from .platform_scan import TRIGGERS, scan
    scanned = 0
    for f, ns in nodes_by_file.items():
        lang = {"ts": "ts", "dart": "dart", "rust": "rust"}.get(ns[0].lang or "")
        if not lang or f.endswith(".vue"):
            continue
        try:
            src = (root / f).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if not TRIGGERS[lang].search(src):
            continue
        texts[f] = src.split("\n")
        scanned += 1
        for sl, sc, el, ec, tree, text, at in scan(src, lang):
            mark(builder, f, sl, el, Cond("tree", tree, text), line=at, scol=sc, ecol=ec)
    marks = builder.platform_marks
    # .cg.yaml platforms.paths and the C / C++ directory / file-name conventions
    user_paths = pc.get("paths") or {}
    cmake, compdb = {}, {}
    from .cmake_sources import tree as cmake_tree
    if langs & {"c", "cpp"} and pc.get("compile_commands"):
        from .cmake_sources import compile_db_membership
        compdb = compile_db_membership(root, pc["compile_commands"],
                                       {f for f, ns in nodes_by_file.items() if ns[0].lang in ("c", "cpp")})
    if langs & {"c", "cpp"} and pc.get("cmake_membership", True):
        from .cmake_sources import membership
        cmake = membership(root, {f for f, ns in nodes_by_file.items() if ns[0].lang in ("c", "cpp") and f not in compdb})
    for f, ns in nodes_by_file.items():
        hit = next(((g, ts) for g, ts in user_paths.items() if fnmatch.fnmatch(f, g)), None)
        if hit:
            g, ts = hit
            tree = ("any", [_plat_atom(t) for t in ts]) if len(ts) > 1 else _plat_atom(ts[0])
            mark(builder, f, 1, BIG, Cond("tree", tree, f"{cfg.get('file', '.cg.yaml')} platforms.paths {g}"), line=1)
            continue
        if f in compdb:
            # one compile database per target build: the exact answer for what each listed target compiles (#111)
            mark(builder, f, 1, BIG, Cond("tree", cmake_tree(compdb[f]["values"]), compdb[f]["text"]), line=1)
            continue
        if f in cmake:
            # the build's own per-platform source lists win over the directory / file-name guess (#111)
            c = cmake[f]
            more = f", +{c['mentions'] - 1} more" if c["mentions"] > 1 else ""
            n0 = len(builder.platform_marks)
            mark(builder, f, 1, BIG, Cond("tree", cmake_tree(c["values"]), f"CMake {c['text']} ({c['at']}{more})"), line=1)
            if c["elsewhere"] and len(builder.platform_marks) > n0:
                builder.platform_marks[-1]["elsewhere"] = True     # also built for another OS: its #else is live there
            continue
        if C_EXT.search(f) and pc.get("path_conventions", True) and ns[0].lang in ("c", "cpp"):
            pcv = path_convention(f)
            if pcv:
                n0 = len(builder.platform_marks)
                tree = _plat_atom(pcv[0])
                if pcv[0] == "linux":
                    # a Linux-named file (linux.c, random-sysctl-linux.c) is built for the Linux kernel: some projects
                    # also build it for Android (__linux__ is defined there), others keep a separate _android file
                    tree = ("any", [tree, ("atom", "unknown_on", "android")])
                mark(builder, f, 1, BIG, Cond("tree", tree, pcv[1]), line=1)
                if len(builder.platform_marks) > n0:
                    builder.platform_marks[-1]["convention"] = True     # a guess from the path, not a build condition
    # React Native / Expo platform files
    groups: list[dict] = []
    if "ts" in langs and pc.get("file_suffixes", True) and uses_react_native(root):
        mods = {n.file for n in builder.nodes.values() if n.lang == "ts" and n.kind in ("module", "component") and n.file}
        fam: dict[tuple, dict[str, str]] = defaultdict(dict)
        for f in mods:
            d, _, base = f.rpartition("/")
            mm = RN_SUFFIX_RE.match(base)
            if mm:
                fam[(d, mm.group("stem"))][mm.group("plat")] = f
        for (d, stem), variants in fam.items():
            members = []
            conds = []
            for plat, f in sorted(variants.items()):
                c = Cond("tree", _plat_atom(plat), f".{plat} file")
                members.append((f, c))
                conds.append(_plat_atom(plat))
                mark(builder, f, 1, BIG, c, line=1)
            pre = f"{d}/{stem}" if d else stem
            bases = sorted(x for x in mods if re.fullmatch(re.escape(pre) + r"\.[cm]?[jt]sx?", x))
            for bf in bases[:1]:
                c = Cond("tree", ("not", ("any", conds)) if len(conds) > 1 else ("not", conds[0]),
                         f"base file next to {', '.join('.' + p for p in sorted(variants))}")
                members.append((bf, c))
                mark(builder, bf, 1, BIG, c, line=1)
            groups.append({"kind": "platform files", "name": pre, "members": members})
        # test files naming a platform before the test part (`release.web.test.ts`, `x.ios-spec.tsx`): that target's
        # tests, not a variant of anything (#63)
        for f in mods:
            mm = RN_TEST_SUFFIX_RE.match(f.rpartition("/")[2])
            if mm:
                plat = mm.group("plat")
                mark(builder, f, 1, BIG, Cond("tree", _plat_atom(plat), f".{plat} test file"), line=1)
        # `import x from './X.ios'` names one variant: Metro bundles that file wherever the importer is built (#63)
        builder.explicit_variant_imports = _explicit_variant_imports(root, builder, groups)
    # Dart conditional imports / exports
    imp_sites = [s for s in builder.platform_imports if "plain" not in s]
    if imp_sites:
        plain = defaultdict(int)
        for e in builder.edges.values():
            if e.kind == "IMPORTS" and not e.attrs.get("conditional"):
                plain[e.dst] += 1
        for s in builder.platform_imports:
            if "plain" in s:
                plain[f"module:{s['plain']}"] += 1
        per_file: dict[str, list] = defaultdict(list)
        seen_groups = {}
        for s in imp_sites:
            conds, members = [], []
            for name, val, f in s["configs"]:
                atom = _dart_atom(name, val)
                c = ("all", [("not", x) for x in conds] + [atom]) if conds else atom
                conds.append(atom)
                if f:
                    members.append((f, Cond("tree", c, f"if ({name}{'' if val in (None, 'true') else ' == ' + repr(val)})")))
            if s.get("default"):
                dc = ("all", [("not", x) for x in conds]) if len(conds) > 1 else ("not", conds[0])
                members.insert(0, (s["default"], Cond("tree", dc, "default of " + " / ".join(n for n, _, _ in s["configs"]))))
            for f, c in members:
                per_file[f].append((c, s))
            key = tuple(f for f, _ in members)
            if key not in seen_groups and len(members) > 1:
                seen_groups[key] = True
                groups.append({"kind": "conditional import", "name": s["default"] or members[0][0], "members": members,
                               "at": f"{s['file']}:{s['line']}"})
        for f, cs in per_file.items():
            if plain.get(f"module:{f}"):
                continue                                   # also imported unconditionally: available everywhere
            tree = cs[0][0].expr if len(cs) == 1 else ("any", [c.expr for c, _ in cs])
            mark(builder, f, 1, BIG, Cond("tree", tree, cs[0][0].text + f" ({cs[0][1]['file']}:{cs[0][1]['line']})"), line=1)
    # Xcode target membership: a source file only the targets of some platforms compile (a macOS-only target, a
    # widget extension without Catalyst) exists only there (#74)
    if langs & {"swift", "c", "cpp"} and pc.get("xcode_membership", True):
        from .xcode import apple_build
        ab = apple_build(root)
        every = set(ab["targets"])
        for f, m in sorted(ab["membership"].items()):
            ps = [p for p in m["platforms"] if p in KNOWN]
            if f in nodes_by_file and ps and set(ps) < every:
                tree = ("any", [_plat_atom(p) for p in ps]) if len(ps) > 1 else _plat_atom(ps[0])
                names = ", ".join(m["targets"][:3]) + (" …" if len(m["targets"]) > 3 else "")
                mark(builder, f, 1, BIG, Cond("tree", tree, f"Xcode target membership ({names})"), line=1)
    if "swift" in langs and pc.get("path_conventions", True):
        whole = {m["file"] for m in builder.platform_marks if m["start"] <= 1 and m.get("end") in (None, BIG)}
        for f, ns in nodes_by_file.items():
            if f in whole or ns[0].lang != "swift":
                continue                         # Xcode membership (or .cg.yaml paths) already says where it is built
            pcv = swift_path_convention(f)
            if pcv:
                n0 = len(builder.platform_marks)
                tree = ("any", [_plat_atom(pcv[0])] + [("atom", "unknown_on", p) for p in APPLE if p != pcv[0]])
                mark(builder, f, 1, BIG, Cond("tree", tree, f"{pcv[1]} (platform file name)"), line=1)
                if len(builder.platform_marks) > n0:
                    builder.platform_marks[-1]["convention"] = True
    marks = builder.platform_marks
    if not marks:
        return {}
    by_file = defaultdict(list)
    for m in marks:
        by_file[m["file"]].append(m)
    # 1. nodes defined under a condition
    ntag: dict[str, list] = defaultdict(list)
    for f, ms in by_file.items():
        for n in nodes_by_file.get(f, ()):
            if (n.attrs or {}).get("swift_kind") == "extension":
                continue        # `extension URL { }`: the type exists everywhere; its members carry the condition (#74)
            for m in ms:
                if m["nodes"] and _inside(m, n.line, _local_name(n), lines_of):
                    ntag[n.id].append(m)
    nvals = {nid: _combine([m["cond"].values() for m in ms]) for nid, ms in ntag.items()}
    # 2. variant implementations: references to one variant reach every variant
    mirrored = _mirror(builder, groups, nvals)
    # 3. references made under a condition
    etag: dict[tuple, list] = {}
    efile = defaultdict(list)
    for k, e in builder.edges.items():
        if e.file in by_file:
            efile[e.file].append((k, e))
    for f, es in efile.items():
        ms = by_file[f]
        for k, e in es:
            dn = builder.nodes.get(e.dst)
            name = _local_name(dn) if dn is not None else e.dst.rsplit("#", 1)[-1].rsplit("::", 1)[-1]
            hit = [m for m in ms if _inside(m, e.line, name, lines_of)]
            if hit:
                etag[k] = hit
    dead = _dead_branches(builder, ntag, etag)
    targets, tsrc = declared_targets(root, cfg, marks, set(langs) | ({"c_cpp"} if langs & {"c", "cpp"} else set()))
    _write_attrs(builder, ntag, nvals, etag, targets)
    for nid in dead["nodes"]:
        n = builder.nodes.get(nid)
        if n is not None:
            n.attrs = {**(n.attrs or {}), "dead_branch": True}
    narrowed = _narrow_variant_edges(builder, nvals, etag)
    _tag_explicit_variant_edges(builder, targets)
    _variant_platforms(builder, nvals, targets)
    unknown = [m for m in marks if any(m["cond"].values().get(p) is None for p in targets)]
    tagged_files = sorted({m["file"] for m in marks})
    st = {"targets": targets, "target_sources": tsrc, "conditions": len(marks), "files_with_conditions": len(tagged_files),
          "tagged_nodes": len(ntag), "tagged_edges": len(etag), "variant_edges": mirrored,
          "variant_edges_narrowed": narrowed, "text_scanned_files": scanned,
          "unevaluated_conditions": len(unknown),
          "unevaluated_per_target": {p: sum(1 for m in unknown if m["cond"].values().get(p) is None) for p in targets},
          "unevaluated_samples": sorted({f"{m['cond'].text} @ {m['file']}:{m['line']}" for m in unknown})[:8]}
    st["per_target"] = _per_target(builder, nodes_by_file, nvals, targets)
    st["divergence"] = divergence_findings(builder, groups, nvals, targets)
    st["divergence"]["dead_branch"] = dead["regions"][:400]
    st["divergence"]["counts"]["dead_branch"] = len(dead["regions"])
    if dead["regions"]:
        st["dead_branch_regions"] = len(dead["regions"])
        st["dead_branch_references"] = dead["dropped"]
    return st


# C conditions that also select builds outside the known targets: a POSIX layer on Windows (Cygwin, MSYS, MinGW) or
# another OS. `#ifdef __CYGWIN__` inside `#ifndef _WIN32` is live on Cygwin, so such regions are never dead branches
C_ELSEWHERE = re.compile(r"\b(?:__CYGWIN__|__CYGWIN32__|__MSYS__|__MINGW32__|__MINGW64__|"
                         + "|".join(re.escape(m) for m in C_OTHER_OS) + r")\b")


def _contradictory(ms: list) -> bool:
    """Do the conditions around a piece of code exclude every known target together, while each one alone holds on
    some target (`#elseif os(macOS)` nested in `#if os(iOS)`)? A condition that no known target meets by itself
    (`__NetBSD__`, an `aix.c` file, `os(macOS)` in a Catalyst-only app) is code for another build, not a dead branch.
    A `#if` the build flags make false (`-DFOO=0`) is a dead branch even as a single condition (#225)."""
    ms = [m for m in ms if not m.get("convention")]
    if any(m.get("elsewhere") for m in ms):
        return False
    if any(m["cond"].kind == "c" and C_ELSEWHERE.search(m["cond"].text) for m in ms):
        return False
    vals = [m["cond"].values() for m in ms]
    if any(getattr(m["cond"], "build_false", False) for m in ms):
        comb = _combine(vals)
        return all(comb[p] is False for p in KNOWN)
    if len(ms) < 2:
        return False
    if any(all(v[p] is False for p in KNOWN) for v in vals):
        return False
    comb = _combine(vals)
    return all(comb[p] is False for p in KNOWN)


def _dead_branches(builder, ntag: dict, etag: dict) -> dict:
    """Dead branches (#222): code under nested conditions that contradict each other is compiled for no target.
    Its call / read / write / type references are left out of the graph (so readers, writers, callers and impact do
    not list them), the symbols it declares are tagged `dead_branch`, and each region is a finding."""
    regions: dict[tuple, dict] = {}

    def region(ms: list) -> dict:
        one = {}
        for m in sorted(ms, key=lambda m: (m["start"], -m["end"])):
            one.setdefault((m["file"], m["line"], m["cond"].text), m)      # one condition marked twice (a `mod` and its body)
        ms = list(one.values())
        key = tuple((m["file"], m["line"], m["cond"].text) for m in ms)
        r = regions.get(key)
        if r is None:
            end = min(m["end"] for m in ms)
            r = regions[key] = {"file": ms[0]["file"], "lines": [max(m["start"] for m in ms), None if end >= BIG else end],
                                "conditions": [{"condition": m["cond"].text, "at": f"{m['file']}:{m['line']}",
                                                "platforms": [p for p, v in m["cond"].values().items() if v is not False]}
                                               for m in ms],
                                "symbols": [], "references": [], "references_left_out": 0}
        return r
    nodes = []
    for nid, ms in ntag.items():
        if _contradictory(ms):
            nodes.append(nid)
            region(ms)["symbols"].append(nid)
    drop = []
    for k, e in builder.edges.items():
        if e.kind in ("CONTAINS", "DEFINES", "GATED_BY"):
            continue
        ms = list(etag.get(k, ()))      # the conditions around the reference itself (the source node can be a
        if _contradictory(ms):          # merged variant, or sit in another file: IMPLEMENTED_BY, OVERRIDDEN_BY)
            drop.append(k)
            r = region(ms)
            r["references_left_out"] += 1
            if len(r["references"]) < 20:
                r["references"].append({"from": e.src, "to": e.dst, "kind": e.kind, "at": f"{e.file}:{e.line}"})
    for k in drop:
        builder.edges.pop(k, None)
        etag.pop(k, None)
    out = sorted(regions.values(), key=lambda r: (r["file"], r["lines"][0]))
    return {"nodes": nodes, "regions": out, "dropped": len(drop)}


def _dart_atom(name: str, val):
    mm = re.fullmatch(r"dart\.library\.(\w+)", name or "")
    if mm and val in (None, "true"):
        return ("atom", "dart_library", mm.group(1))
    if mm and val == "false":
        return ("not", ("atom", "dart_library", mm.group(1)))
    return ("atom", "?", name)


def _slot(n, f: str):
    """Position of a node inside its file, so the same symbol can be found in a sibling variant file."""
    kind, key = n.id.split(":", 1)
    if key == f:
        return (kind, "")
    if key.startswith(f + "#"):
        return (kind, key[len(f) + 1:])
    return None


def _reexported(builder, f: str, depth: int = 0) -> dict[str, str]:
    """Names a file defines by re-exporting them: module attrs.reexports (TS `export {a as b} from './m'`,
    `export {x}`; Dart `export 'src/x.dart' show f` and `const f = Impl.f` tear-offs in a variant library) and
    attrs.reexports_all (TS `export * from './m'`: the exported symbols of that module)."""
    n = builder.nodes.get(f"module:{f}")
    a = (n.attrs or {}) if n is not None else {}
    out = {k: v for k, v in (a.get("reexports") or {}).items() if v in builder.nodes}
    if depth < 3:
        for mid in a.get("reexports_all") or ():
            mf = mid.split(":", 1)[1] if ":" in mid else mid
            for x in builder.nodes.values():
                if x.file == mf and (x.attrs or {}).get("exported"):
                    sl = _slot(x, mf)
                    if sl and sl[1] and "." not in sl[1] and "#" not in sl[1]:
                        out.setdefault(sl[1], x.id)
            for k, v in _reexported(builder, mf, depth + 1).items():
                out.setdefault(k, v)
    return out


def _explicit_variant_imports(root: Path, builder, groups: list[dict]) -> set[tuple[str, str]]:
    """(importer file, member file) for imports that spell a platform file out (`from './X.ios'`) from outside its
    variant group: the importer gets exactly that file on every target it is built for."""
    members = {f for g in groups if g["kind"] == "platform files" for f, _ in g["members"]}
    if not members:
        return set()
    by_noext = {re.sub(r"\.[cm]?[jt]sx?$", "", f): f for f in members}
    importers = {e.file for e in builder.edges.values() if e.kind == "IMPORTS" and e.file
                 and e.dst.startswith("module:") and e.dst[7:] in members}
    out = set()
    for f in importers:
        try:
            src = (root / f).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        d = os.path.dirname(f)
        for m in RN_EXPLICIT_IMPORT_RE.finditer(src):
            tgt = os.path.normpath(os.path.join(d, m.group(1))).replace(os.sep, "/")
            if tgt in by_noext and by_noext[tgt] != f:
                out.add((f, by_noext[tgt]))
    return out


def _mirror(builder, groups: list[dict], nvals: dict) -> int:
    """Edges into one member of a variant group -> the same edge into the matching symbol of every other member."""
    adds = []
    slot_maps = []
    explicit = getattr(builder, "explicit_variant_imports", None) or set()
    for g in groups:
        files = [f for f, _ in g["members"]]
        fset = set(files)
        by_slot: dict[tuple, dict[str, str]] = defaultdict(dict)
        for n in builder.nodes.values():
            if n.file in fset:
                s = _slot(n, n.file)
                if s is not None:
                    by_slot[s][n.file] = n.id
        idx = {nid: (s, f) for s, fm in by_slot.items() for f, nid in fm.items()}
        # a name a member re-exports from elsewhere: its variant is the re-exported symbol (not in idx: references
        # to that symbol from outside the group do not go through the group)
        kinds = defaultdict(set)
        for kd, nm in by_slot:
            kinds[nm].add(kd)
        for f in files:
            for nm, nid in _reexported(builder, f).items():
                for kd in kinds.get(nm) or (builder.nodes[nid].kind,):    # a tear-off of a method stands for a function
                    by_slot[(kd, nm)].setdefault(f, nid)
        slot_maps.append((fset, by_slot, idx))
    # Rust / C / C++ / Swift: alternative definitions of one symbol (`key` + `key@line` / `key@file:line`) on different targets
    alts = _alt_groups(builder, nvals)
    alt_of = {}
    for base, ids in alts.items():
        if len(ids) < 2:
            continue
        sets = {tuple(sorted(p for p, v in nvals.get(i, {p: True for p in KNOWN}).items() if v is not False)) for i in ids}
        if len(sets) < 2:
            continue                       # same targets: overloads / macro repeats, not platform variants
        for i in ids:
            alt_of[i] = ids
    for k, e in list(builder.edges.items()):
        if e.kind in ("CONTAINS", "DEFINES", "GATED_BY"):
            continue
        for fset, by_slot, idx in slot_maps:
            hit = idx.get(e.dst)
            if hit is None:
                continue
            sn = builder.nodes.get(e.src)
            if sn is not None and sn.file in fset:
                continue
            s, f = hit
            if (e.file, f) in explicit:
                continue                   # the importer names this platform file: no sibling is reached
            for f2, nid in by_slot[s].items():
                if f2 != f:
                    adds.append((e, nid))
        if e.dst in alt_of and e.src not in alt_of[e.dst]:
            for nid in alt_of[e.dst]:
                if nid != e.dst:
                    adds.append((e, nid))
    n0 = len(builder.edges)
    for e, nid in adds:
        builder.add_edge(e.src, nid, e.kind, e.file, e.line, e.confidence, **{**e.attrs, "platform_variant_of": e.dst})
    return len(builder.edges) - n0


def _explicit_platforms(member: str) -> tuple[list[str], str] | None:
    mm = RN_SUFFIX_RE.match(member.rpartition("/")[2])
    if not mm:
        return None
    plat = mm.group("plat")
    if plat == "native":
        return [p for p in KNOWN if p != "web"], "native"
    if plat in KNOWN:
        return [plat], plat
    return None


def _tag_explicit_variant_edges(builder, targets=None) -> None:
    """An import that spells `./X.ios` is tagged with that file's platform (#225), so findings do not treat it as a
    use of the unsuffixed group on every target. Metro still bundles the named file; missing-callee keeps skipping it."""
    explicit = getattr(builder, "explicit_variant_imports", None) or set()
    if not explicit:
        return
    shown = [p for p in KNOWN if p in (targets or KNOWN)]
    for e in builder.edges.values():
        if not e.file:
            continue
        dn = builder.nodes.get(e.dst)
        dest = dn.file if dn is not None else (e.dst[7:] if e.dst.startswith("module:") else None)
        if not dest or (e.file, dest) not in explicit:
            continue
        got = _explicit_platforms(dest)
        if not got:
            continue
        plats, plat = got
        e.attrs = dict(e.attrs or {})
        live = [p for p in shown if p in plats]
        if "platforms" in e.attrs:
            live = [p for p in e.attrs["platforms"] if p in plats]
        e.attrs["platforms"] = live
        e.attrs["platform_expr"] = f"explicit import .{plat}"
        e.attrs["platform_at"] = f"{e.file}:{e.line}"


def _write_attrs(builder, ntag, nvals, etag, targets=None) -> None:
    """platforms / platform_unknown attrs: the project's targets the code exists on (every known target when the
    project declares none), so `#else` / `!os(iOS)` code lists the other targets, not every platform cg knows (#74)."""
    shown = [p for p in KNOWN if p in (targets or KNOWN)]

    def put(attrs: dict, ms: list, vals: dict):
        attrs["platforms"] = [p for p in shown if vals[p] is not False]
        other = [p for p in KNOWN if p not in shown and vals[p] is not False]
        if other:            # known platforms outside the targets the code would exist on: for `--platform <other>`
            attrs["platforms_other"] = other
        unk = [p for p in shown if vals[p] is None]
        if unk:
            attrs["platform_unknown"] = unk
        texts = list(dict.fromkeys(m["cond"].text for m in ms))
        attrs["platform_expr"] = " && ".join(texts)[:240]
        attrs["platform_at"] = f"{ms[0]['file']}:{ms[0]['line']}"
    for nid, ms in ntag.items():
        n = builder.nodes.get(nid)
        if n is not None:
            if n.attrs is None:
                n.attrs = {}
            put(n.attrs, ms, nvals[nid])
    for k, ms in etag.items():
        e = builder.edges.get(k)
        if e is not None:
            e.attrs = dict(e.attrs or {})
            put(e.attrs, ms, _combine([m["cond"].values() for m in ms]))


def _narrow_variant_edges(builder, nvals: dict, etag: dict) -> int:
    """A reference made where only some targets build (`#if os(macOS)` around the caller or the call) reaches only the
    per-platform definitions built on one of those targets (#201): a macOS-only call of `refreshStatus()` links the
    macOS definition, not the `#else` stub. A reference whose definition is not built anywhere the site is moves to the
    sibling definitions that are (the `#else` type's `Self()` names its own type), and a Swift `init` of a sibling
    variant type that declares no initializer of its own (the implicit one) is no reference at all. References from
    code built everywhere keep linking every definition."""
    alts = {}
    for ids in _alt_groups(builder, nvals).values():
        if len(ids) > 1 and any(i in nvals for i in ids):
            for i in ids:
                alts[i] = ids
    inits: dict[str, list] = defaultdict(list)       # Swift type -> its init nodes
    parent: dict[str, str] = {}
    for e in builder.edges.values():
        if e.kind == "CONTAINS" and e.src.startswith("class:"):
            parent[e.dst] = e.src
            dn = builder.nodes.get(e.dst)
            if dn is not None and dn.name == "init":
                inits[e.src].append(e.dst)

    def avail(i):
        return {p for p in KNOWN if _avail(nvals.get(i), p)}

    drop, adds = [], []
    for k, e in builder.edges.items():
        if e.kind in ("CONTAINS", "DEFINES", "GATED_BY"):
            continue
        vals = ([nvals[e.src]] if e.src in nvals else []) + [m["cond"].values() for m in etag.get(k, ())]
        if not vals:
            continue
        site = {p for p, v in _combine(vals).items() if v is not False}
        if not site or avail(e.dst) & site:
            continue
        ids = alts.get(e.dst)
        if ids:
            other = [i for i in ids if i != e.dst and avail(i) & site]
            if other:
                drop.append(k)
                adds += [(e, i) for i in other]
            continue
        dn = builder.nodes.get(e.dst)
        if dn is None or dn.lang != "swift" or dn.name != "init" or e.dst not in parent:
            continue
        own = parent[e.dst]
        sib = [v for v in alts.get(own) or () if v != own and avail(v) & site]
        if sib and all(not inits.get(v) for v in sib):
            drop.append(k)                       # the sibling variant type's implicit initializer
    for k in drop:
        builder.edges.pop(k, None)
    for e, nid in adds:
        key = (e.src, nid, e.kind, e.file, e.line, e.gate)
        if key not in builder.edges:
            builder.edges[key] = dataclasses.replace(e, dst=nid, attrs={**(e.attrs or {}), "platform_variant_of": e.dst})
    return len(drop)


def _variant_platforms(builder, nvals: dict, targets) -> int:
    """A reference into one of a symbol's per-platform definitions (Rust / C / C++ / Swift `#if` branches) carries
    `variant_platforms`: the targets that definition is built for. Every definition is linked (_mirror), so a caller
    with no condition of its own reaches each variant, labelled with its platforms (#74)."""
    shown = [p for p in KNOWN if p in (targets or KNOWN)]
    alt_of = {}
    for ids in _alt_groups(builder, nvals).values():
        if len(ids) > 1 and any(i in nvals for i in ids):
            for i in ids:
                alt_of[i] = ids
    n = 0
    for e in builder.edges.values():
        if e.dst in alt_of and e.kind not in ("CONTAINS", "DEFINES", "GATED_BY") and e.src not in alt_of[e.dst]:
            e.attrs = {**(e.attrs or {}), "variant_platforms": [p for p in shown if _avail(nvals.get(e.dst), p)]}
            n += 1
    return n


CODE = ("function", "method", "class", "struct", "enum", "trait", "union", "typedef", "type_alias", "component",
        "composable", "store", "macro")


def _per_target(builder, nodes_by_file, nvals, targets) -> dict:
    out = {}
    files = {f for f, ns in nodes_by_file.items() if any(n.kind in CODE for n in ns)}
    for p in targets:
        syms = sum(1 for n in builder.nodes.values() if n.kind in CODE and nvals.get(n.id, {}).get(p, True) is not False)
        only = sum(1 for nid, v in nvals.items() if v.get(p) is not False and builder.nodes.get(nid) is not None
                   and builder.nodes[nid].kind in CODE)
        fl = sum(1 for f in files if not all(nvals.get(n.id, {}).get(p, True) is False for n in nodes_by_file[f]
                                              if n.kind in CODE))
        out[p] = {"files": fl, "symbols": syms, "platform_specific_symbols": only}
    return out


def _avail(v: dict | None, p: str) -> bool:
    return v is None or v.get(p) is not False


def _vkey(nid: str, n, nvals: dict | None = None) -> str:
    """Variant key of a Rust / C / C++ definition: its id without the `@file:line` suffix. In C / C++ a function
    and a function-like macro of the same name are variants too (`#ifdef _WIN32 #define f(h) ... #else` + `void f`).
    In Rust, items of sibling modules gated per platform are variants (`#[cfg(unix)] mod unix; #[cfg(windows)] mod
    windows;` each with `fn new`, re-exported by the parent): the gated module segment is replaced by `*`."""
    b = nid.split("@", 1)[0]
    if n is None:
        return b
    if n.lang in ("c", "cpp") and n.kind in ("function", "macro") and n.name:
        # `file#name`: a static, file-local function (a non-static one defined in several files is one symbol)
        return f"c-fn:{n.file}#{n.name}" if "#" in b and (n.attrs or {}).get("static") else f"c-fn:{n.name}"
    if n.lang == "rust" and nvals and ":" in b:
        kind, path = b.split(":", 1)
        parts = path.split("::")
        for i in range(len(parts) - 1, 1, -1):
            if f"mod:{'::'.join(parts[:i])}" in nvals:
                return f"{kind}:{'::'.join(parts[:i - 1])}::*::{'::'.join(parts[i:])}"
    return b


ALT_KINDS = ("function", "method", "struct", "enum", "type_alias", "typedef", "class", "union", "macro", "const",
             "static", "global", "enum_case", "constant")


def _swift_inherited(builder, nvals: dict, alts: dict, vkey_of: dict):
    """Swift: the targets where a member exists without a definition of its own in the graph (#86). A type defined
    per `#if` branch (`class Popover: NSObject { var isShown }` / `class Popover: NSPopover { }`) has the member on
    the other branch too when that variant conforms to a protocol requiring it, and an `init` when the variant's
    SDK superclass gives it (no initializer of its own on that target)."""
    parent, conforms, names, inits = {}, defaultdict(set), defaultdict(set), defaultdict(list)
    for e in builder.edges.values():
        if e.kind == "CONTAINS" and e.src.startswith("class:"):
            sn = builder.nodes.get(e.src)
            dn = builder.nodes.get(e.dst)
            if sn is None or dn is None or sn.lang != "swift":
                continue
            parent[e.dst] = e.src
            names[e.src].add(dn.name)
            if dn.name == "init":
                inits[e.src].append(e.dst)
        elif e.kind == "IMPLEMENTS" and e.src.startswith("class:"):
            conforms[e.src].add(e.dst)
    for nid, n in builder.nodes.items():
        if n.lang == "swift" and n.kind == "class":
            names[nid] |= set((n.attrs or {}).get("property_requirements") or ())

    def avail(i):
        return {p for p in KNOWN if _avail(nvals.get(i), p)}

    def of(dst: str) -> set:
        dn = builder.nodes.get(dst)
        c = parent.get(dst)
        if dn is None or c is None:
            return set()
        have = set()
        for v in alts.get(vkey_of.get(c, c)) or [c]:
            vn = builder.nodes.get(v)
            if vn is None:
                continue
            if any(dn.name in names.get(pr, ()) for pr in conforms.get(v, ())):
                have |= avail(v)
            elif dn.name == "init" and (vn.attrs or {}).get("external_supers"):
                own = set().union(*[avail(i) for i in inits.get(v, ())]) if inits.get(v) else set()
                have |= avail(v) - own
        return have
    return of


def _alt_groups(builder, nvals: dict) -> dict[str, list[str]]:
    """Rust / C / C++ / Swift alternative definitions of one symbol (one per `cfg` / `#if` branch), keyed by _vkey."""
    alts: dict[str, list[str]] = defaultdict(list)
    for nid, n in builder.nodes.items():
        if n.lang in ("rust", "c", "cpp", "swift") and n.kind in ALT_KINDS or n.lang == "swift" and n.kind == "field":
            alts[_vkey(nid, n, nvals)].append(nid)
    # a static C function and a macro / function of the same name visible in its file are variants too
    for k in [k for k in alts if k.startswith("c-fn:") and "#" in k]:
        file, name = k[5:].rsplit("#", 1)
        g = f"c-fn:{name}"
        if g in alts and any(builder.nodes[i].file == file or builder.nodes[i].kind == "macro" for i in alts[g]):
            alts[g] += alts.pop(k)
    # same-named functions of separate programs (libuv docs/code/*/main.c `alloc_buffer`, each file with its own
    # main()) are not one symbol: members in two or more files that define main() leave the group (#63); the same
    # holds for the classes and structs of those programs (grpc's examples/cpp: a `GreeterServiceImpl` per server, #131)
    mains = {n.file for n in builder.nodes.values() if n.lang in ("c", "cpp") and n.kind == "function" and n.name == "main"}
    if mains:
        for k, ids in list(alts.items()):
            if not k.startswith("c-fn:") and not all(builder.nodes[i].lang in ("c", "cpp") for i in ids):
                continue
            prog = [i for i in ids if builder.nodes[i].file in mains]
            if len({builder.nodes[i].file for i in prog}) >= 2:
                rest = [i for i in ids if i not in prog]
                if rest:
                    alts[k] = rest
                else:
                    del alts[k]
    return alts


API_KINDS = ("function", "method", "class", "component", "composable", "store")


def _public(n, group_files: set, ext_refs: dict, users: set) -> bool:
    """Part of the API the importers of a variant group rely on: used by a file that imports the group, or, when the
    group has no importer in the graph, exported (TS) / public (Dart) / used from outside the group."""
    refs = ext_refs.get(n.id, set())
    if users:
        return bool(refs & users)
    if (n.attrs or {}).get("exported"):
        return True
    if n.lang == "dart" and not _local_name(n).startswith("_"):
        return True
    return bool(refs - group_files)


def divergence_findings(builder, groups: list[dict], nvals: dict, targets: list[str], limit: int = 400) -> dict:
    """Platform divergence for the declared targets:
      variants      a symbol / module implemented per platform (variant groups) and the targets none covers
      api_surface   symbols one variant file defines and a sibling variant does not
      missing_callee  references live on a target where the referenced code does not exist there (and no variant does)
    """
    tset = [p for p in KNOWN if p in targets]
    shown = tset or list(KNOWN)          # platforms listed per member: the project's targets (#74)
    out = {"variants": [], "api_surface": [], "missing_callee": [], "missing_callee_tests": []}
    explicit = getattr(builder, "explicit_variant_imports", None) or set()
    importers = defaultdict(set)
    call_uses = defaultdict(list)        # callee -> (file:line, caller id)
    ext_refs = defaultdict(set)          # node -> files referring to it
    for e in builder.edges.values():
        if e.kind in ("IMPORTS", "CALLS", "REFERENCES_FN") and e.file:
            importers[e.dst].add(f"{e.file}:{e.line}")
        if e.kind in ("CALLS", "REFERENCES_FN") and e.file:
            call_uses[e.dst].append((f"{e.file}:{e.line}", e.src))
        if e.kind not in ("CONTAINS", "DEFINES") and e.file:
            ext_refs[e.dst].add(e.file)

    def importers_of(g) -> set:
        return {u for f, _ in g["members"] for u in importers.get(f"module:{f}", ())}
    for g in groups:
        covered = set()
        mem = []
        for f, c in g["members"]:
            ps = [p for p, v in c.values().items() if v is not False]
            covered |= set(ps)
            mem.append({"file": f, "platforms": [p for p in ps if p in shown], "condition": c.text})
        used = sorted({u for f, _ in g["members"] for u in importers.get(f"module:{f}", ())
                       if not any(u.startswith(m + ":") for m, _ in g["members"])
                       and not _test_code(None, u.rsplit(":", 1)[0])
                       and (u.rsplit(":", 1)[0], f) not in explicit})
        missing = [p for p in tset if p not in covered]
        out["variants"].append({"kind": g["kind"], "name": g["name"], "members": mem, "covered": [p for p in KNOWN if p in covered and p in tset],
                                "missing": missing, "used_at": used[:5], **({"at": g["at"]} if g.get("at") else {})})
        # API surface: public symbols a member defines that a sibling lacks (exported TS symbols, public Dart names,
        # anything referenced from outside the group)
        files = {f for f, _ in g["members"]}
        users = {u.rsplit(":", 1)[0] for u in importers_of(g)} - files     # files that import the group
        defs, anyname = {}, {}
        for f, c in g["members"]:
            defs[f] = {(_slot(n, f) or ("?", n.id))[1]: n for n in builder.nodes.values() if n.file == f
                       and n.kind in API_KINDS and _slot(n, f)
                       and _public(n, files, ext_refs, users)}
            # every name the file defines in any form (also private / non-function symbols and re-exports): a
            # sibling lacks a symbol only when it defines nothing of that name
            anyname[f] = {sl[1] for n in builder.nodes.values() if n.file == f for sl in [_slot(n, f)] if sl and sl[1]}
            mn = builder.nodes.get(f"module:{f}")
            anyname[f] |= set(((mn.attrs or {}) if mn is not None else {}).get("reexports_external") or ())
            for nm, nid in _reexported(builder, f).items():
                anyname[f].add(nm)
                tn = builder.nodes[nid]
                if tn.kind in API_KINDS and (not users or ext_refs.get(nid, set()) & users):
                    defs[f].setdefault(nm, tn)
        allnames = set().union(*[set(d) for d in defs.values()]) if defs else set()
        for nm in sorted(allnames):
            have = [f for f in defs if nm in defs[f]]
            lack = [f for f in defs if nm not in defs[f] and nm not in anyname.get(f, ())]
            if have and lack and "#" not in nm and "." not in nm:
                lack_pl = sorted({p for f, c in g["members"] if f in lack for p, v in c.values().items() if v is not False and p in tset})
                if lack_pl:
                    out["api_surface"].append({"group": g["name"], "symbol": nm, "defined_in": have, "missing_in": lack,
                                               "missing_on": [p for p in KNOWN if p in lack_pl]})
    # id-variant groups (Rust / C): covered targets per symbol
    alts = {k: ids for k, ids in _alt_groups(builder, nvals).items() if any(i in nvals for i in ids)}
    vkey_of = {i: k for k, ids in alts.items() for i in ids}
    for base, ids in sorted(alts.items()):
        if len(ids) < 2 or not any(builder.nodes[i].kind in ("function", "method", "macro") for i in ids):
            continue
        sets = {tuple(p for p in KNOWN if _avail(nvals.get(i), p)) for i in ids}
        if len(sets) < 2:
            continue                       # same targets: overloads / repeated declarations, not platform variants
        covered = {p for i in ids for p in KNOWN if _avail(nvals.get(i), p)}
        n0 = builder.nodes[ids[0]]
        seen_use = set()
        used_rows = []
        edge_plats = {}
        for e in builder.edges.values():
            if e.kind in ("CALLS", "REFERENCES_FN") and e.file:
                edge_plats[(e.dst, f"{e.file}:{e.line}", e.src)] = (e.attrs or {}).get("platforms")
        for i in ids:
            for loc, src in call_uses.get(i, ()):
                if loc in seen_use:
                    continue
                seen_use.add(loc)
                sv = nvals.get(src)
                ep = edge_plats.get((i, loc, src))
                plats = [p for p in shown if _avail(sv, p) and (ep is None or p in ep)]
                used_rows.append({"at": loc, "platforms": plats})
        used_rows.sort(key=lambda r: r["at"])
        missing = [p for p in tset if p not in covered]
        if used_rows:
            live = {p for r in used_rows for p in r["platforms"]}
            missing = [p for p in missing if p in live]
        out["variants"].append({"kind": "per-platform definitions", "name": base.split(":", 1)[1] if "::*::" in base else (n0.fqn or n0.name),
                                "members": [{"id": i, "file": builder.nodes[i].file, "line": builder.nodes[i].line,
                                             "platforms": [p for p in shown if _avail(nvals.get(i), p)],
                                             "condition": builder.nodes[i].attrs.get("platform_expr")} for i in ids],
                                "covered": [p for p in KNOWN if p in covered and p in tset], "missing": missing,
                                "used_at": used_rows[:8]})
    # references on a target where the callee does not exist (a reference to any variant counts for the group)
    gslot = {}
    gmembers = {g["name"]: g["members"] for g in groups}
    for g in groups:
        files = {f for f, _ in g["members"]}
        for n in builder.nodes.values():
            if n.file in files:
                sl = _slot(n, n.file)
                if sl is not None:
                    gslot[n.id] = ("group", g["name"], sl)
    group_of = {f: g["name"] for g in groups for f, _ in g["members"]}
    inherited = _swift_inherited(builder, nvals, alts, vkey_of)
    sites = defaultdict(list)
    for e in builder.edges.values():
        if e.kind in ("CALLS", "REFERENCES_FN", "USES_TYPE", "USES_VALUE", "IMPORTS", "INSTANTIATES", "RENDERS",
                      "USES_COMPOSABLE", "USES_STORE") and (e.dst in nvals or e.attrs.get("platform_variant_of") in nvals):
            if e.kind == "IMPORTS" and e.file in group_of:
                dn = builder.nodes.get(e.dst)
                if dn is not None and dn.lang != "dart" and group_of.get(dn.file) == group_of[e.file]:
                    # a platform file naming its sibling explicitly (`export * from './X.ios'`): bundled as written
                    continue
            if e.kind == "CALLS" and e.attrs.get("binding") in ("name", "candidate"):
                # a call bound by its selector alone (receiver type unknown, Swift / Kotlin #83): too weak as well
                continue
            if e.kind == "USES_VALUE" and (e.confidence == "heuristic" or e.dst.startswith("macro:")):
                # a global matched by name only, or a macro tested by #ifdef: too weak to call a target broken
                continue
            base = e.attrs.get("platform_variant_of") or e.dst
            dn = builder.nodes.get(base)
            if dn is not None and (e.file, dn.file) in explicit:
                continue                   # `from './X.ios'`: that file is bundled wherever the importer is
            if dn is not None and dn.lang == "swift" and dn.name == "init" and e.confidence == "heuristic":
                cn = builder.nodes.get("class:" + (dn.fqn or "").rpartition(".")[0])
                if cn is not None and (cn.attrs or {}).get("swift_kind") == "extension":
                    # an initializer the project adds to an SDK type (`extension Image { init(systemName:) }` under
                    # `#if os(macOS)`): elsewhere the call uses the SDK's own initializer (#63)
                    continue
            if base in gslot:
                base = gslot[base]
            elif dn is not None and dn.lang in ("rust", "c", "cpp", "swift"):
                base = vkey_of.get(base, base)      # Swift: `func close()` per `#if` branch (#74)
            sites[(e.src, e.file, e.line, e.kind, base)].append(e)
    # every module one import line can resolve to (a conditional import names several on one line)
    import_alts = defaultdict(set)
    outside_default = set()           # conditional import whose default is outside the index (e.g. `dart:isolate`)
    for e in builder.edges.values():
        if e.kind == "IMPORTS":
            import_alts[(e.src, e.file, e.line)].add(e.dst)
            if e.attrs.get("conditional"):
                outside_default.add((e.src, e.file, e.line))
    for e in builder.edges.values():
        if e.kind == "IMPORTS" and e.attrs.get("conditional") and not e.attrs.get("condition"):
            outside_default.discard((e.src, e.file, e.line))
    skipped_no_target = 0
    for (src, f, line, kind, base), es in sites.items():
        sv = nvals.get(src)
        ev = es[0].attrs
        live = [p for p in tset if _avail(sv, p) and ("platforms" not in ev or p in ev["platforms"])]
        have = {p for e in es for p in KNOWN if _avail(nvals.get(e.dst), p)}
        if kind == "IMPORTS":
            have |= {p for d in import_alts.get((src, f, line), ()) for p in KNOWN if _avail(nvals.get(d), p)}
            if (src, f, line) in outside_default:
                have |= set(KNOWN)
        if isinstance(base, str) and base in alts:        # any definition of the symbol on that target will do
            have |= {p for i in alts[base] for p in KNOWN if _avail(nvals.get(i), p)}
        if not set(live) <= have:
            have |= inherited(es[0].attrs.get("platform_variant_of") or es[0].dst)
        if isinstance(base, tuple) and base[0] == "group" and base[2][1]:
            # a member that re-exports the name from a package (`export {x} from 'react-dom'`, `export const X = Y`)
            for mf, c in gmembers.get(base[1], ()):
                mn = builder.nodes.get(f"module:{mf}")
                if mn is not None and base[2][1] in ((mn.attrs or {}).get("reexports_external") or ()):
                    have |= {p for p, v in c.values().items() if v is not False}
        miss = [p for p in live if p not in have]
        if miss and not have:
            # the callee exists on no known target (sunos.c `strnlen`, aix.c helpers): the targets' builds use a system
            # or another definition the index does not see; that is no finding about them (#63)
            skipped_no_target += 1
            continue
        if miss:
            dst = es[0].attrs.get("platform_variant_of") or es[0].dst
            item = {"from": src, "to": dst, "kind": kind, "at": f"{f}:{line}", "missing_on": miss,
                    "callee_platforms": [p for p in shown if p in have],
                    "callee_condition": " | ".join(dict.fromkeys(
                        (builder.nodes[e.dst].attrs or {}).get("platform_expr") or "" for e in es
                        if e.dst in builder.nodes)) or None}
            # test code whose platforms are only the project-wide default (no #if, no target membership narrowing
            # them): an unguarded call into code excluded on a platform means that test target is not built there,
            # so it is listed apart (#91)
            if _test_code(builder.nodes.get(src), f) and not any(v is False for v in (sv or {}).values()):
                item["platform_source"] = "project default (test target)"
                out["missing_callee_tests"].append(item)
            else:
                out["missing_callee"].append(item)
    out["variants"] = [v for v in out["variants"]]
    out["counts"] = {k: len(v) for k, v in out.items()}
    if skipped_no_target:
        out["counts"]["missing_callee_skipped_no_target"] = skipped_no_target
    if not out["missing_callee_tests"]:
        del out["missing_callee_tests"], out["counts"]["missing_callee_tests"]
    for k in ("variants", "api_surface", "missing_callee", "missing_callee_tests"):
        if k in out:
            out[k] = out[k][:limit]
    return out


TEST_FILE_RE = re.compile(r"(?:^|/)(?:Tests?|tests?|__tests__|spec|androidTest|\w*Test|\w*Tests)/|"
                          r"(?:Tests?|_test|\.test|\.spec|Spec)\.\w+$")


def _test_code(n, f: str) -> bool:
    if n is not None and (n.kind == "test" or (n.attrs or {}).get("test")):
        return True
    return bool(f and TEST_FILE_RE.search(f))


# ------------------------------------------------------------------ queries
def has_platforms(st) -> bool:
    return bool((st.meta().get("stats") or {}).get("platforms"))


def summary(st) -> dict:
    s = dict((st.meta().get("stats") or {}).get("platforms") or {})
    sw = ((st.meta().get("stats") or {}).get("plugins") or {}).get("swift") or {}
    checks = sw.get("availability_always_true") or []
    if checks:
        s["availability_always_true"] = checks
        s["deployment_targets"] = sw.get("deployment_targets") or {}
        if sw.get("deployment_targets_by_target"):
            s["deployment_targets_by_target"] = sw["deployment_targets_by_target"]
    elif sw.get("deployment_targets"):
        s["deployment_targets"] = sw["deployment_targets"]
        if sw.get("deployment_targets_by_target"):
            s["deployment_targets_by_target"] = sw["deployment_targets_by_target"]
    return s


def exclusions(st, platform: str) -> dict:
    """Nodes and edges that do not exist on `platform` (their condition is false there), and how many conditions
    could not be evaluated for it (kept live). Cached per store; also fills temp.t_px with the excluded edge ids."""
    cache = getattr(st, "_platform_x", None)
    if cache is None:
        cache = st._platform_x = {}
    if platform in cache:
        return cache[platform]
    nodes, unknown_n = set(), 0
    for r in st.q("SELECT id, attrs FROM nodes WHERE attrs LIKE '%\"platforms\"%'"):
        a = json.loads(r["attrs"] or "{}")
        if "platforms" in a:
            if platform not in a["platforms"] and platform not in (a.get("platforms_other") or ()):
                nodes.add(r["id"])
            elif platform in (a.get("platform_unknown") or ()):
                unknown_n += 1
    edges, unknown_e = set(), 0
    for r in st.q("SELECT id, attrs FROM edges WHERE attrs LIKE '%\"platforms\"%'"):
        a = json.loads(r["attrs"] or "{}")
        if "platforms" in a:
            if platform not in a["platforms"] and platform not in (a.get("platforms_other") or ()):
                edges.add(r["id"])
            elif platform in (a.get("platform_unknown") or ()):
                unknown_e += 1
    if nodes:
        st.db.execute("DROP TABLE IF EXISTS temp.t_pxn")
        st.db.execute("CREATE TEMP TABLE t_pxn(id TEXT PRIMARY KEY)")
        st.db.executemany("INSERT OR IGNORE INTO t_pxn VALUES (?)", [(x,) for x in nodes])
        edges |= {r["id"] for r in st.q("SELECT e.id FROM edges e JOIN t_pxn n ON n.id = e.src")}
        edges |= {r["id"] for r in st.q("SELECT e.id FROM edges e JOIN t_pxn n ON n.id = e.dst")}
    res = {"platform": platform, "nodes": nodes, "edges": edges, "unknown": unknown_n + unknown_e}
    cache[platform] = res
    return res


def temp_table(st, platform: str) -> str:
    """Name of a temp table holding the edge ids excluded on `platform` (for SQL traversals)."""
    x = exclusions(st, platform)
    name = f"t_px_{platform}"
    if not getattr(st, "_platform_tbl", None):
        st._platform_tbl = set()
    if name not in st._platform_tbl:
        st.db.execute(f"DROP TABLE IF EXISTS temp.{name}")
        st.db.execute(f"CREATE TEMP TABLE {name}(id INTEGER PRIMARY KEY)")
        st.db.executemany(f"INSERT OR IGNORE INTO {name} VALUES (?)", [(i,) for i in x["edges"]])
        st._platform_tbl.add(name)
    return name


def filter_info(st, platform: str | None) -> dict | None:
    """What a --platform filter did, for the reply: the target, excluded nodes / edges, unevaluated conditions."""
    if not platform:
        return None
    x = exclusions(st, platform)
    s = summary(st)
    upt = s.get("unevaluated_per_target") or {}
    info = {"platform": platform, "excluded_nodes": len(x["nodes"]), "excluded_edges": len(x["edges"]),
            # conditions per declared target; for another target, the tagged code whose condition is unknown there
            "unevaluated_conditions": upt[platform] if platform in upt else x["unknown"],
            "kept_unevaluated": x["unknown"]}
    if not s:
        info["note"] = "this graph has no platform-specific code: the filter changes nothing"
    elif s.get("targets") and platform not in s["targets"]:
        info["note"] = f"{platform} is not a declared target of this project ({', '.join(s['targets'])})"
    return info


def render_filter(info: dict | None) -> str:
    if not info:
        return ""
    s = (f"platform: {info['platform']} ({info['excluded_nodes']} nodes and {info['excluded_edges']} references not built "
         f"for it left out; {info['unevaluated_conditions']} conditions could not be evaluated for it, the code under "
         f"them stays in)")
    return s + (f"; {info['note']}" if info.get("note") else "")


def node_platforms(attrs_json: str | None) -> dict:
    if not attrs_json or ('"platforms"' not in attrs_json and '"available"' not in attrs_json):
        return {}
    try:
        a = json.loads(attrs_json) or {}
    except ValueError:
        return {}
    out = {}
    if isinstance(a.get("available"), dict):
        out["available"] = a["available"]
    if "platforms" in a:
        out["platforms"] = a["platforms"]
        if a.get("platform_unknown"):
            out["platform_unknown"] = a["platform_unknown"]
        if a.get("platform_expr"):
            out["platform_expr"] = a["platform_expr"]
    return out


def label(n: dict) -> str:
    """'  [ios, android]' for platform-specific code, '' for code on every target."""
    ps = n.get("platforms")
    av = n.get("available") if isinstance(n.get("available"), dict) else None
    out = ""
    if ps is not None:
        unk = n.get("platform_unknown") or []
        out = "  [" + (", ".join(p + ("?" if p in unk else "") for p in ps) or "no known target") + "]"
    if av:                                  # Swift @available minimum OS versions
        out += "  [" + ", ".join(f"{k} {v}+" for k, v in av.items()) + "]"
    return out


def divergence(st, kind: str | None = None, target: str | None = None) -> dict:
    s = summary(st)
    d = dict(s.get("divergence") or {})
    if target:
        kept = []
        for v in d.get("variants", []):
            if target not in v.get("missing", []):
                continue
            v = dict(v)
            ua = v.get("used_at") or []
            if ua and isinstance(ua[0], dict):
                v["used_at"] = [u for u in ua if target in (u.get("platforms") or [])]
            kept.append(v)
        d["variants"] = kept
        d["api_surface"] = [v for v in d.get("api_surface", []) if target in v.get("missing_on", [])]
        d["missing_callee"] = [v for v in d.get("missing_callee", []) if target in v.get("missing_on", [])]
        if "missing_callee_tests" in d:
            d["missing_callee_tests"] = [v for v in d["missing_callee_tests"] if target in v.get("missing_on", [])]
    if kind:
        d = {k: (v if k == kind else []) for k, v in d.items() if k != "counts"} | {"counts": d.get("counts")}
    return {"targets": s.get("targets") or [], "target_sources": s.get("target_sources") or {}, **d}


def render_divergence(res: dict, limit: int = 40) -> str:
    if not res.get("targets") and not res.get("variants"):
        return "no platform-specific code in this graph (no platform conditions, platform files or conditional imports)"
    out = [f"targets: {', '.join(res['targets']) or '(none declared)'}"
           + (f"  ({'; '.join(f'{k}: {v}' for k, v in list(res.get('target_sources', {}).items())[:4])})" if res.get("target_sources") else "")]
    var = res.get("variants") or []
    gaps = [v for v in var if v.get("missing")]
    out.append(f"\n== VARIANTS (implemented per platform): {len(var)}, {len(gaps)} with a declared target no variant covers")
    for v in sorted(var, key=lambda v: (not v.get("missing"), v["name"]))[:limit]:
        miss = f"   missing: {', '.join(v['missing'])}" if v.get("missing") else ""
        out.append(f"  {v['name']}  [{v['kind']}]  covered: {', '.join(v['covered']) or '-'}{miss}")
        for m in v["members"][:6]:
            loc = m.get("file", "") + (f":{m['line']}" if m.get("line") else "")
            out.append(f"      {loc}  {', '.join(m['platforms']) or 'no known target'}  ({m.get('condition') or '-'})")
        if v.get("used_at"):
            shown_at = []
            for u in v["used_at"][:3]:
                if isinstance(u, dict):
                    plats = ", ".join(u.get("platforms") or []) or "no known target"
                    shown_at.append(f"{u.get('at')} [{plats}]")
                else:
                    shown_at.append(str(u))
            out.append(f"      used at: {', '.join(shown_at)}")
    api = res.get("api_surface") or []
    if api:
        out.append(f"\n== API SURFACE DIFFERS (a variant lacks a symbol its siblings define): {len(api)}")
        for a in api[:limit]:
            out.append(f"  {a['symbol']}  in {', '.join(a['defined_in'])}; missing in {', '.join(a['missing_in'])} "
                       f"(targets {', '.join(a['missing_on'])})")
    mc = res.get("missing_callee") or []
    if mc:
        out.append(f"\n== REFERENCED WHERE THE CALLEE IS NOT BUILT: {len(mc)}")
        for m in mc[:limit]:
            out.append(f"  {m['from']} -{m['kind']}-> {m['to']}  @ {m['at']}  missing on: {', '.join(m['missing_on'])}"
                       f"  (callee: {', '.join(m['callee_platforms']) or 'no known target'}"
                       + (f", {m['callee_condition']}" if m.get("callee_condition") else "") + ")")
    mt = res.get("missing_callee_tests") or []
    if mt:
        out.append(f"\n== FROM TEST CODE WHOSE PLATFORMS ARE THE PROJECT DEFAULT: {len(mt)} (the test target is "
                   f"probably not built there; `--kind missing_callee_tests`)")
        for m in mt[:limit]:
            out.append(f"  {m['from']} -{m['kind']}-> {m['to']}  @ {m['at']}  missing on: {', '.join(m['missing_on'])}"
                       f"  (callee: {', '.join(m['callee_platforms']) or 'no known target'}"
                       + (f", {m['callee_condition']}" if m.get("callee_condition") else "") + ")")
    db = res.get("dead_branch") or []
    if db:
        out.append(f"\n== DEAD BRANCHES (nested conditions no target meets together; their references are left out): {len(db)}")
        for r in db[:limit]:
            ln = r["lines"]
            span = f"{ln[0]}-{ln[1]}" if ln[1] else f"{ln[0]}-"
            conds = " inside ".join(f"{c['condition']} [{', '.join(c['platforms']) or '-'}] @ {c['at']}"
                                    for c in reversed(r["conditions"]))
            out.append(f"  {r['file']}:{span}  {conds}")
            if r.get("symbols"):
                out.append(f"      declares: {', '.join(r['symbols'][:6])}")
            for x in r.get("references", [])[:6]:
                out.append(f"      left out: {x['from']} -{x['kind']}-> {x['to']}  @ {x['at']}")
            more = r.get("references_left_out", 0) - min(6, len(r.get("references", [])))
            if more > 0:
                out.append(f"      ... {more} more reference(s) left out")
    c = res.get("counts") or {}
    if c.get("missing_callee_skipped_no_target"):
        out.append(f"  ({c['missing_callee_skipped_no_target']} reference(s) to code built for no declared target not listed:"
                   f" the targets use a system or unindexed definition)")
    if any(c.get(k, 0) > len(res.get(k) or []) for k in ("variants", "api_surface", "missing_callee", "dead_branch")):
        out.append(f"\n(lists capped; totals: {', '.join(f'{k} {v}' for k, v in c.items())})")
    return "\n".join(out)


def render_summary(s: dict) -> str:
    if not s:
        return "no platform-specific code in this graph"
    extra_only = "conditions" not in s
    out = [] if extra_only else [f"targets: {', '.join(s.get('targets') or []) or '(none)'}"]
    if extra_only:
        dt = s.get("deployment_targets") or {}
        if dt:
            out.append("deployment targets: " + ", ".join(f"{k} {v}" for k, v in sorted(dt.items())))
        checks = s.get("availability_always_true") or []
        if checks:
            out.append(f"availability_always_true: {len(checks)}")
            for x in checks[:20]:
                out.append(f"  {x.get('file')}:{x.get('line')} {x.get('check')} {x.get('requires')} "
                           f"(deployment {x.get('deployment')})")
        return "\n".join(out) if out else "no platform-specific code in this graph"
    for p, src in (s.get("target_sources") or {}).items():
        out.append(f"  {p}: {src}")
    out.append(f"conditions: {s['conditions']} in {s['files_with_conditions']} files; tagged {s['tagged_nodes']} symbols and "
               f"{s['tagged_edges']} references; {s.get('variant_edges', 0)} variant links")
    pt = s.get("per_target") or {}
    for p in s.get("targets") or []:
        if p in pt:
            x = pt[p]
            out.append(f"  {p:8} {x['files']} files, {x['symbols']} symbols ({x['platform_specific_symbols']} platform-specific)")
    if s.get("unevaluated_conditions"):
        out.append(f"not evaluated: {s['unevaluated_conditions']} conditions (kept live), e.g. "
                   + "; ".join(s.get("unevaluated_samples") or [])[:300])
    d = (s.get("divergence") or {}).get("counts") or {}
    if d:
        out.append(f"divergence: {d.get('variants', 0)} variant groups, {d.get('api_surface', 0)} API differences, "
                   f"{d.get('missing_callee', 0)} references to code missing on a target (cg platforms divergence)")
    dt = s.get("deployment_targets") or {}
    if dt:
        out.append("deployment targets: " + ", ".join(f"{k} {v}" for k, v in sorted(dt.items())))
    by_t = s.get("deployment_targets_by_target") or {}
    if by_t:
        bits = []
        for name, vers in list(by_t.items())[:12]:
            bits.append(name + " (" + ", ".join(f"{k} {v}" for k, v in sorted(vers.items())) + ")")
        out.append("per target: " + "; ".join(bits))
    checks = s.get("availability_always_true") or []
    if checks:
        out.append(f"availability_always_true: {len(checks)}")
        for x in checks[:20]:
            out.append(f"  {x.get('file')}:{x.get('line')} {x.get('check')} {x.get('requires')} "
                       f"(deployment {x.get('deployment')})")
    return "\n".join(out)
