"""Kotlin exact layer: compiler-resolved references from a scip-java SCIP index (SemanticDB compiler plugin).

Where the index comes from, in order:
  1. a `--scip` file whose documents include this plugin's language (`.kt` / `.kts` or `.java`);
  2. $CG_JAVA_SCIP_FILE (a missing path is an error and does not fall through);
  3. $CG_KOTLIN_SCIP_FILE;
  4. one scip-java run when $CG_JAVA_SCIP=1 or $CG_KOTLIN_SCIP=1 (opt-in: indexing runs the build,
     which executes the project's build scripts, and writes build/ output into the project). The run is cached
     once per project root, like the Rust / C indexers (cg_code_graph/plugins/native/runner.py), and both plugins
     read it.
Without an index the heuristic layer stays; `stats["scip"]` says why (no JDK, no scip-java, not opted in, the run
failed), and `cg coverage` reports it.

Mapping: SCIP definitions are matched to the tree-sitter declarations by (file, line of the name, name), so node ids
do not change. Every reference to a project method / function becomes a CALLS edge (a constructor reference
`Foo#<init>().` an INSTANTIATES edge) from the innermost declaration around it (a Ktor route handler lambda or
Compose page, else the function / method, else the class, else the file), confidence exact. A callable reference
(`recv::fn`, `::fn`, `Type::fn`, `::Foo`) is a REFERENCES_FN edge (`how: callback`) instead. The heuristic call
and callable-reference edges of the files the index covers are replaced; files it does not cover keep them. The
overlap of both layers is kept as precision / recall of the heuristic layer against the exact one
(`stats["exact_vs_heuristic"]`).

Mixed Kotlin / Java modules: the Java documents of the same index (scip-java indexes both) are imported too, since
the generic SCIP importer skips an index this layer consumed. Classes, methods, constructors and fields use the Java
plugin's node ids (`method:pkg.Foo.bar`, `constructor:pkg.Foo.<init>`, `field:pkg.Foo.x`), not a parallel
`method:pkg.Foo::bar` id. When the Java plugin already created the node, this layer only records the symbol. Kotlin ->
Java and Java -> Kotlin / Java calls and constructor calls become exact edges, the Java caller being the innermost
Java method / class around the reference (SCIP enclosing ranges). `stats["java"]` counts them.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from collections import defaultdict
from pathlib import Path

from ...core.model import EXACT, HEURISTIC
from ...core.env import get as cg_env
from ..java.exact import _accessor_kind, kotlin_property_ref
from ..native import runner, scipread

BUILD_FILES = ("build.gradle.kts", "build.gradle", "settings.gradle.kts", "settings.gradle", "pom.xml")
CALL_KINDS = ("CALLS", "INSTANTIATES")
# compiler-generated members with no declaration of their own: data class `copy` / `componentN`, enum `values` /
# `valueOf` / `entries` (`<init>` and `<anonymous object at ...>` start with "<")
SYNTHETIC = re.compile(r"copy|component\d+|values|valueOf|entries")
FACADE = re.compile(r"(?<=/)\w+Kt#(?=[^#]+\.$)")   # the JVM facade class of a Kotlin file's top-level functions
ACCESSOR = re.compile(r"[gs]et[A-Z]\w*")                # a property accessor's JVM name


_LANG_EXT = {"kotlin": (".kt", ".kts"), "java": (".java",)}
_FINGERPRINT_SKIP = {
    ".git", "build", "target", ".gradle",
    "node_modules", "out", ".idea",
}


def _has_lang_docs(path: str, lang: str) -> bool:
    try:
        idx = scipread.load(path)
    except Exception:
        return False
    return any(p.endswith(_LANG_EXT[lang]) for p in idx.docs)


def _consume(project, path: str, lang: str) -> None:
    consumed = project.options.setdefault("scip_consumed", [])
    if path not in consumed:
        consumed.append(path)
    by = project.options.setdefault("scip_consumed_by", {})
    langs = by.setdefault(path, [])
    if lang not in langs:
        langs.append(lang)


def jvm_fingerprint_files(root: Path) -> list[str]:
    """Sources and build files both plugins hash, so one project root shares one runner-cache entry."""
    out = []
    if not root.is_dir():
        return out
    for dp, dns, fns in os.walk(root):
        dns[:] = sorted(d for d in dns if d not in _FINGERPRINT_SKIP and not d.startswith("."))
        rel = os.path.relpath(dp, root).replace(os.sep, "/")
        rel = "" if rel == "." else rel
        for f in sorted(fns):
            if f.endswith((".java", ".kt", ".kts", ".xml", ".toml", ".properties", ".gradle")) or f in BUILD_FILES:
                out.append(f"{rel}/{f}" if rel else f)
    return out


def java_major(java: str) -> int | None:
    """Major version of a `java` binary (`1.8` is 8), or None when the binary does not print one."""
    try:
        r = subprocess.run([java, "-version"], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.search(r'version "(?:1\.)?(\d+)', (r.stderr or "") + (r.stdout or ""))
    return int(m.group(1)) if m else None


_BUILD_JDK = re.compile(
    r"(?:sourceCompatibility|targetCompatibility|jvmTarget|maven\.compiler\.(?:source|target|release)|"
    r"java\.version|release)\s*[=:>]\s*['\"]?(1\.8|8|11)\b")


def declared_build_jdk(root: Path) -> int | None:
    """8 or 11 when a root build file sets the compilation JDK to one scip-java does not support."""
    for f in ("pom.xml", "build.gradle", "build.gradle.kts", "gradle.properties"):
        try:
            t = (root / f).read_text(errors="replace")
        except OSError:
            continue
        m = _BUILD_JDK.search(t)
        if m:
            return 8 if m.group(1) in ("1.8", "8") else 11
    return None


def find_java() -> str | None:
    jh = os.environ.get("JAVA_HOME")
    if jh and (Path(jh) / "bin" / "java").exists():
        return str(Path(jh) / "bin" / "java")
    w = shutil.which("java")
    if w:
        return w
    from ...toolchains import find_user_java
    return find_user_java()


def find_target_indexes(project, files: list[str], lang: str = "kotlin") -> list[tuple[str | None, Path | None, dict]]:
    """Per-KMP-target SCIP indexes from `.cg.yaml` platforms.kotlin_scip, else the single shared index."""
    pc = ((project.options.get("config") or {}).get("platforms") or {})
    per = pc.get("kotlin_scip") if lang == "kotlin" else None
    if per and not project.options.get("scip"):
        from ...platforms import resolve_under
        out = []
        for target, raw in per.items():
            path = resolve_under(project.root, raw)
            if path.is_file() and _has_lang_docs(str(path), lang):
                _consume(project, str(path), lang)
                out.append((target, path, {"source": "platforms.kotlin_scip", "path": str(path), "target": target}))
            else:
                why = "does not exist" if not path.is_file() else "has no Kotlin documents"
                out.append((target, None, {"status": f"platforms.kotlin_scip {target}: {path} {why}", "target": target}))
        return out
    path, info = find_index(project, files, lang)
    return [(None, path, info)]


def find_index(project, files: list[str], lang: str = "kotlin") -> tuple[Path | None, dict]:
    """(SCIP path or None, info). info["status"] explains a missing index.

    `--scip` is chosen per language (a file with `.kt` / `.kts` documents for Kotlin, `.java` for Java).
    A prebuilt file or a scip-java run is shared: `CG_JAVA_SCIP_FILE` wins over `CG_KOTLIN_SCIP_FILE` when
    both are set; either `CG_JAVA_SCIP=1` or `CG_KOTLIN_SCIP=1` starts the one run, cached per project root.
    The second plugin reads that result instead of starting another build.
    """
    for s in project.options.get("scip") or []:
        if _has_lang_docs(s, lang):
            _consume(project, s, lang)
            return Path(s), {"source": "--scip", "path": str(s)}
    shared = project.options.get("jvm_scip_shared")
    if shared is not None:
        path, info = shared
        return path, dict(info)
    path, info = _find_shared(project, files)
    project.options["jvm_scip_shared"] = (path, dict(info))
    return path, dict(info)


def _find_shared(project, files: list[str]) -> tuple[Path | None, dict]:
    """The prebuilt index or the one scip-java run both JVM plugins share."""
    java_file = cg_env("JAVA_SCIP_FILE")
    if java_file:
        if Path(java_file).exists():
            return Path(java_file), {"source": "CG_JAVA_SCIP_FILE", "path": java_file}
        return None, {"status": f"CG_JAVA_SCIP_FILE={java_file} does not exist"}
    pre = cg_env("KOTLIN_SCIP_FILE")
    if pre:
        if Path(pre).exists():
            return Path(pre), {"source": "CG_KOTLIN_SCIP_FILE", "path": pre}
        return None, {"status": f"CG_KOTLIN_SCIP_FILE={pre} does not exist"}
    root = Path(project.root)
    build = next((b for b in BUILD_FILES if (root / b).exists()), None)
    tools = scip_java_candidates()
    java = find_java()
    if not build:
        return None, {"status": "no Gradle / Maven build file at the project root"}
    if not java:
        return None, {"status": "no JDK (java not on PATH, JAVA_HOME unset)"}
    if not tools:
        if cg_env("JAVA_SCIP") == "1" or cg_env("KOTLIN_SCIP") == "1":
            return None, {"status": "scip-java not installed; CG_JAVA_SCIP=1 / CG_KOTLIN_SCIP=1 left exact mode off "
                                    "(install.sh --with java, JDK 17, 21 or 25)"}
        return None, {"status": "scip-java not installed (docs/kotlin.md#exact-mode)"}
    if cg_env("KOTLIN_SCIP") != "1" and cg_env("JAVA_SCIP") != "1":
        return None, {"status": "scip-java found but not run: indexing runs the Gradle / Maven build (the project's "
                                "build scripts); set CG_KOTLIN_SCIP=1 or CG_JAVA_SCIP=1 or pass --scip",
                      "indexer": tools[0]}
    major = java_major(java)
    if major is not None and major < 17:
        status = f"JDK too old (found {major}; scip-java needs JDK 17, 21 or 25)"
        if major in (8, 11):
            status += "; unsupported Java 8/11 build JDK"
        return None, {"status": status, "indexer": tools[0]}
    env = dict(os.environ)          # the JDK found for the run, without changing this process's environment
    jbin = str(Path(java).parent)
    if jbin not in env.get("PATH", "").split(os.pathsep):
        env["PATH"] = jbin + os.pathsep + env.get("PATH", "")
    env.setdefault("JAVA_HOME", str(Path(java).resolve().parent.parent))
    kv = kotlin_version(root)
    andr = android_modules(root)
    gradle_tail = gradle_index_tail(root, build, bool(andr))
    if len(tools) > 1:              # several scip-java releases: the one whose compiler plugin fits the build first
        tools.sort(key=lambda t: _fit_rank(t, kv))
    srcs = jvm_fingerprint_files(root) or list(files)
    timeout = int(cg_env("INDEXER_TIMEOUT", "3600"))
    attempts = []
    for i, tool in enumerate(tools):
        extra = scip_cache_extra(tool, java, root, build) + ("|android-init" if gradle_tail else "")
        key = runner.fingerprint(root, srcs, extra)
        path, info = runner.run_cached("kotlin", key, [tool, "index"], root, "--output", timeout, out_flag_style="eq",
                                       env=env, notes=r"incompatible|^e: |^error: |Could not resolve|"
                                                      r"SDK location not found|NoSuchMethodError|AbstractMethodError|"
                                                      r"prefer settings repositories",
                                       cmd_tail=gradle_tail)
        info.update(source="scip-java", build_file=build, indexer=tool)
        if andr:
            info["android_modules"] = andr
        if kv:
            info["kotlin_version"] = ".".join(map(str, kv))
        if path is not None:
            if attempts:
                info["attempts"] = attempts
            return path, info
        tail = " ".join((info.get("notes") or []) + (info.get("stderr_tail") or []))
        mismatch = _plugin_mismatch(tail)
        attempts.append({"indexer": tool, "error": info.get("error", "?"), "plugin_mismatch": mismatch})
        if not (mismatch and i + 1 < len(tools)):
            break
    notes = sorted(info.get("notes") or [], key=_note_rank)   # the cause first
    tail = " ".join(notes + (info.get("stderr_tail") or []))
    last = (notes[0] if notes else
            next((x.strip() for x in reversed(info.get("stderr_tail") or []) if x.strip()), ""))
    last = re.sub(r"file://\S*/", "", last)
    hint = ""
    if _plugin_mismatch(tail):
        hint = "; the scip-java Kotlin compiler plugin does not load into this Kotlin version"
        if kv and kv >= (2, 2, 20):
            hint += (f" ({'.'.join(map(str, kv))}: install scip-java 0.14; 0.12 covers Kotlin <= 2.1, "
                     "0.13.1 covers 2.2.0 - 2.2.10, 0.14 covers 2.2.20+)")
        elif kv and kv >= (2, 2):
            hint += f" ({'.'.join(map(str, kv))} needs scip-java 0.13)"
        elif kv:
            hint += f" ({'.'.join(map(str, kv))} needs scip-java 0.12)"
        hint += " (docs/kotlin.md#exact-mode)"
    elif "incompatible version of Kotlin" in tail:
        hint = "; dependencies need a newer Kotlin compiler than the build uses (docs/kotlin.md#exact-mode)"
    elif "prefer settings repositories" in tail:
        hint = ("; the build's settings forbid project repositories (dependencyResolutionManagement "
                "FAIL_ON_PROJECT_REPOS) and scip-java's Gradle plugin adds one (docs/kotlin.md#exact-mode)")
    if andr:
        hint += (f"; Android modules ({', '.join(andr[:5])}) need the Android SDK (ANDROID_HOME); cg passes an "
                 "init script and the variant compile tasks (docs/kotlin.md#exact-mode)")
    bjdk = declared_build_jdk(root)
    if bjdk in (8, 11):
        hint += f"; unsupported Java {bjdk} build JDK (scip-java indexes with JDK 17, 21 or 25)"
    info["status"] = ("scip-java run failed (" + info.get("error", "?") + (f": {last[:160]}" if last else "")
                      + ")" + hint)
    if len(attempts) > 1:
        info["attempts"] = attempts
    return None, info


def scip_cache_extra(tool: str, java: str, root: Path, build: str) -> str:
    """Cache-key material besides the sources: the scip-java binary, the JDK, and the build tool.

    A different JDK or a switch between Maven and Gradle must miss the cache. The source list already
    hashes the build files themselves.
    """
    return (f"scip-java|{tool}|{_release(tool)}|{runner.tool_version(tool, ('version',))}"
            f"|jdk={java}|{java_major(java)}|build={build}|bjdk={declared_build_jdk(root)}")


def scip_java_candidates() -> list[str]:
    """scip-java launchers: $CG_SCIP_JAVA (one path, or several joined by os.pathsep), else `scip-java` on
    PATH / in the tool directories plus versioned installs beside it (`scip-java-0.13.1/scip-java`, `scip-java-0.13.1`),
    since each release's Kotlin compiler plugin loads into a narrow range of Kotlin versions."""
    v = cg_env("SCIP_JAVA")
    if v:
        return [p for p in v.split(os.pathsep) if p and (Path(p).exists() or shutil.which(p))]
    out = []
    home = Path.home()
    from ...core import cache as _cache
    dirs = [home / "tools", home / ".local" / "bin", home / ".local" / "share" / "coursier" / "bin",
            _cache.root() / "tools"]
    main = runner.find_tool("CG_SCIP_JAVA", ["scip-java"], dirs)
    if main:
        out.append(main)
    for d in dirs:
        if not d.is_dir():
            continue
        for p in (sorted(d.glob("scip-java-*/scip-java")) + sorted(d.glob("scip-java-*"))
                  + sorted(d.glob("scip-java-*.cmd"))):
            if p.suffix in {".sha256", ".part", ".jar"}:
                continue
            if p.is_file() and os.access(p, os.X_OK):
                out.append(str(p))
    seen, uniq = set(), []
    for p in out:
        r = os.path.realpath(p)
        if r not in seen:
            seen.add(r)
            uniq.append(p)
    return uniq


_GEN: dict = {}
_REL: dict = {}


def _generation(tool: str) -> int:
    """13 for scip-java >= 0.13 (the Kotlin rewrite: `aggregate` command, SCIP shards), else 12.
    0.14 still prints `aggregate`; `_release` tells 0.13 and 0.14 apart."""
    if tool not in _GEN:
        try:
            r = subprocess.run([tool, "--help"], capture_output=True, text=True, timeout=120)
            _GEN[tool] = 13 if "aggregate" in (r.stdout + r.stderr) else 12
        except Exception:
            _GEN[tool] = 12
    return _GEN[tool]


def _release(tool: str) -> str:
    """scip-java release family: `0.12`, `0.13`, `0.13.1`, `0.13.2`, or `0.14`.

    Official launchers print `0.0.0-SNAPSHOT` for `--version`, so the file name and the bytes of the
    launcher (`scip-kotlinc` vs `scip-kotlin-analysis`) are the reliable signals. A test stand-in with
    neither falls back to `_generation` (`aggregate` → 0.13).
    """
    if tool in _REL:
        return _REL[tool]
    label = f"{Path(tool).name} {Path(tool).parent.name}"
    m = re.search(r"0\.(1[2-4])(?:\.(\d+))?", label)
    rel = None
    if m:
        rel = "0.14" if m.group(1) == "14" else (m.group(0) if m.group(1) == "13" else "0.12")
    if rel is None:
        blob = b""
        try:
            blob = Path(tool).read_bytes()[:4_000_000]
        except OSError:
            blob = b""
        if b"scip-kotlin-analysis" in blob:
            rel = "0.14"
        elif b"scip-kotlinc" in blob:
            rel = "0.13.2" if b"0.13.2" in blob else "0.13.1"
        else:
            rel = "0.13" if _generation(tool) >= 13 else "0.12"
    _REL[tool] = rel
    return rel


def _release_range(tool: str) -> str:
    rel = _release(tool)
    return {"0.12": "0.12: Kotlin <= 2.1",
            "0.13": "0.13: Kotlin 2.2.0 - 2.2.10",
            "0.13.1": "0.13.1: Kotlin 2.2.0 - 2.2.10",
            "0.13.2": "0.13.2: Kotlin 2.4.x",
            "0.14": "0.14: Kotlin 2.2.20+"}.get(rel, rel)


def _supports(gen_or_tool, kv: tuple | None) -> bool:
    """Kotlin versions whose compiler the release loads into.

    0.12.x: Kotlin <= 2.1. 0.13.0 / 0.13.1 (and a 0.13 stand-in): 2.2.0 - 2.2.10.
    0.13.2: Kotlin 2.4.x (compiler plugin built against 2.4). 0.14 Analysis API: 2.2.20 and newer,
    and also 2.2.0 - 2.2.10 as a fallback when 0.13 is not installed.
    """
    rel = _release(gen_or_tool) if isinstance(gen_or_tool, str) else None
    gen = _generation(gen_or_tool) if isinstance(gen_or_tool, str) else int(gen_or_tool)
    if kv is None:
        return (rel or "").startswith("0.12") if rel else gen == 12
    if rel == "0.14" or gen >= 14:
        return kv >= (2, 2)
    if rel == "0.13.2":
        return (2, 4) <= kv < (2, 5)
    if (rel or "").startswith("0.13") or gen >= 13:
        return (2, 2) <= kv < (2, 2, 20)
    return kv < (2, 2)


def _fit_rank(tool: str, kv: tuple | None) -> int:
    """Lower is a better first try. Matching narrow releases beat 0.14; a mismatch sorts last."""
    if not _supports(tool, kv):
        return 100
    rel = _release(tool)
    if kv is None:
        return 0 if rel.startswith("0.12") else 1
    if kv < (2, 2):
        return 0 if rel.startswith("0.12") else 5
    if kv < (2, 2, 20):
        if rel.startswith("0.13") and rel != "0.13.2":
            return 0
        return 2 if rel == "0.14" else 5
    if (2, 4) <= kv < (2, 5) and rel == "0.13.2":
        return 0
    if rel == "0.14":
        return 1
    return 3


def _note_rank(line: str) -> int:
    if re.search(r"JDK too old|unsupported Java (?:8|11)|is incompatible with the current|NoSuchMethodError|"
                 r"AbstractMethodError|SDK location not found|prefer settings repositories", line):
        return 0
    return 1 if "incompatible" in line and "Deprecated Gradle" not in line else 2


def _plugin_mismatch(text: str) -> bool:
    return bool(re.search(r"semanticdb_kotlinc|kotlinc\.AnalyzerRegistrar|NoSuchMethodError: '[^']*kotlin|"
                          r"AbstractMethodError: [^\n]*kotlin", text))


_KV = [re.compile(r'kotlin\(\s*"[\w-]+"\s*\)\s*version\s*"(\d+\.\d+(?:\.\d+)?)'),
       re.compile(r'id\s*\(?\s*["\']org\.jetbrains\.kotlin\.[\w.-]+["\']\s*\)?\s*version\s*["\'](\d+\.\d+(?:\.\d+)?)'),
       re.compile(r'kotlin-gradle-plugin:(\d+\.\d+(?:\.\d+)?)'),
       re.compile(r'<kotlin\.version>(\d+\.\d+(?:\.\d+)?)'),
       re.compile(r'^\s*kotlin(?:[-_]?[vV]ersion)?\s*=\s*["\']?(\d+\.\d+(?:\.\d+)?)', re.M)]
KV_FILES = ("build.gradle.kts", "build.gradle", "settings.gradle.kts", "settings.gradle", "gradle/libs.versions.toml",
            "gradle.properties", "pom.xml", "buildSrc/build.gradle.kts")


ANDROID_PLUGIN = re.compile(
    r"com\.android\.(?:application|library|dynamic-feature|test)|"
    r"plugins\.(?:[\w.]+\.)?android\.(?:application|library|dynamic[-.]feature|test)\b")
INIT_SCRIPT = Path(__file__).with_name("scip-android.init.gradle")
DEFAULT_GRADLE_TASKS = ("clean", "compileTestJava", "compileTestKotlin", "compileTestKotlinJvm")
ANDROID_GRADLE_TASKS = ("compileDebugKotlin", "compileDebugJavaWithJavac",
                        "compileReleaseKotlin", "compileReleaseJavaWithJavac")


def _android_convention_ids(root: Path) -> set[str]:
    """Plugin ids from buildSrc / build-logic whose sources apply the Android Gradle plugin."""
    ids = set()
    for base in ("buildSrc", "build-logic", "buildLogic", "convention"):
        d = root / base
        if not d.is_dir():
            continue
        for f in list(d.rglob("*.gradle.kts")) + list(d.rglob("*.gradle")) + list(d.rglob("*.kt")):
            try:
                text = f.read_text(errors="replace")
            except OSError:
                continue
            if not ANDROID_PLUGIN.search(text) and "com.android" not in text:
                continue
            stem = f.name
            for suf in (".gradle.kts", ".gradle", ".kt"):
                if stem.endswith(suf):
                    stem = stem[: -len(suf)]
                    break
            if stem.endswith("ConventionPlugin"):
                # AndroidApplicationConventionPlugin -> android.application is not the id; keep the stem and
                # also the dotted form used by `id("...")` when the file registers a plugin id.
                ids.add(stem)
            if stem and stem not in ("build", "settings"):
                ids.add(stem)
            for m in re.finditer(r"""(?:id|pluginId)\s*[=(]\s*["']([^"']+)["']""", text):
                ids.add(m.group(1))
    return ids


def _catalog(root: Path) -> dict:
    path = root / "gradle" / "libs.versions.toml"
    try:
        import tomllib
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _catalog_plugin_ids(root: Path) -> dict[str, str]:
    """`libs.plugins.<alias>` -> plugin id from gradle/libs.versions.toml."""
    plugins = _catalog(root).get("plugins") or {}
    out = {}
    if not isinstance(plugins, dict):
        return out
    for key, spec in plugins.items():
        pid = spec if isinstance(spec, str) else (spec.get("id") if isinstance(spec, dict) else None)
        if not isinstance(pid, str):
            continue
        dashed = str(key).replace(".", "-")
        dotted = str(key).replace("-", ".")
        out[str(key)] = pid
        out[dashed] = pid
        out[dotted] = pid
    return out


def _alias_plugin_id(text: str, catalog: dict[str, str]) -> list[str]:
    ids = []
    for m in re.finditer(r"libs\.plugins\.([A-Za-z0-9_.-]+)", text):
        alias = m.group(1)
        pid = catalog.get(alias) or catalog.get(alias.replace(".", "-")) or catalog.get(alias.replace("-", "."))
        if pid:
            ids.append(pid)
    return ids


def _is_android_plugin_id(pid: str) -> bool:
    return bool(re.search(r"(?:^|\.)android\.(?:application|library|dynamic-feature|test)$", pid)
                or pid.startswith("com.android."))


def android_modules(root: Path) -> list[str]:
    """Gradle modules (up to two levels deep) that apply the Android Gradle plugin, including through a
    convention plugin (`alias(libs.plugins.x.android.application)` or a buildSrc id)."""
    conv = _android_convention_ids(root)
    catalog = _catalog_plugin_ids(root)
    out = []
    for pat in ("*/build.gradle.kts", "*/build.gradle", "*/*/build.gradle.kts", "*/*/build.gradle"):
        for f in sorted(root.glob(pat)):
            rel = f.parent.relative_to(root).as_posix()
            if rel.startswith(("build", ".", "buildSrc", "build-logic")) or rel in out:
                continue
            try:
                text = f.read_text(errors="replace")
            except OSError:
                continue
            aliased = _alias_plugin_id(text, catalog)
            if (ANDROID_PLUGIN.search(text) or any(cid in text for cid in conv)
                    or any(_is_android_plugin_id(pid) or pid in conv for pid in aliased)):
                out.append(rel)
    return sorted(out)


def skipped_modules(modules: list[str] | None, doc_paths) -> list[dict]:
    """Android modules none of whose sources the index contains."""
    paths = list(doc_paths)
    return [{"module": m, "reason": "Android module: sources were not in the scip-java index "
                                    "(variant compile or SDK; docs/kotlin.md#exact-mode)"}
            for m in modules or () if not any(p.startswith(m + "/") for p in paths)]


def _fail_on_project_repos(root: Path) -> bool:
    for f in ("settings.gradle.kts", "settings.gradle"):
        try:
            if "FAIL_ON_PROJECT_REPOS" in (root / f).read_text(errors="replace"):
                return True
        except OSError:
            continue
    return False


def gradle_index_tail(root: Path, build: str | None, android: bool) -> list[str] | None:
    """Gradle buildcommand that applies the cg init script. scip-java rejects `--init-script` as its own
    option, so the init script is a Gradle argument after `--output`. Maven builds keep the default command."""
    if not build or "gradle" not in build:
        return None
    if not android and not _fail_on_project_repos(root):
        return None
    gw = root / ("gradlew.bat" if os.name == "nt" else "gradlew")
    exe = str(gw) if gw.exists() else "gradle"
    tasks = list(DEFAULT_GRADLE_TASKS)
    if android:
        tasks.extend(ANDROID_GRADLE_TASKS)
    return [exe, "--init-script", str(INIT_SCRIPT), *tasks]


def _parse_kv(text: str) -> tuple | None:
    for rx in _KV:
        m = rx.search(text)
        if m:
            return tuple(int(x) for x in m.group(1).split("."))
    return None


def _catalog_kotlin_version(root: Path) -> tuple | None:
    data = _catalog(root)
    versions = data.get("versions") or {}
    plugins = data.get("plugins") or {}
    if isinstance(versions, dict):
        for key in ("kotlin", "kotlinVersion", "kotlin-version", "kotlin_version"):
            raw = versions.get(key)
            if isinstance(raw, str) and re.fullmatch(r"\d+\.\d+(?:\.\d+)?", raw):
                return tuple(int(x) for x in raw.split("."))
    if isinstance(plugins, dict):
        for spec in plugins.values():
            if isinstance(spec, str):
                continue
            if not isinstance(spec, dict):
                continue
            pid = spec.get("id") or ""
            if not str(pid).startswith("org.jetbrains.kotlin"):
                continue
            ver = spec.get("version")
            if isinstance(ver, str) and re.fullmatch(r"\d+\.\d+(?:\.\d+)?", ver):
                return tuple(int(x) for x in ver.split("."))
            ref = None
            v = spec.get("version")
            if isinstance(v, dict):
                ref = v.get("ref")
            ref = ref or spec.get("version.ref")
            if isinstance(ref, str) and isinstance(versions, dict):
                raw = versions.get(ref)
                if isinstance(raw, str) and re.fullmatch(r"\d+\.\d+(?:\.\d+)?", raw):
                    return tuple(int(x) for x in raw.split("."))
    return None


def _kv_files(root: Path) -> list[Path]:
    files = [root / f for f in KV_FILES]
    for pat in ("*/build.gradle.kts", "*/build.gradle", "*/*/build.gradle.kts", "*/*/build.gradle",
                "buildSrc/build.gradle", "build-logic/*.gradle.kts", "build-logic/*/build.gradle.kts"):
        files.extend(sorted(root.glob(pat)))
    seen, out = set(), []
    for p in files:
        if p in seen:
            continue
        seen.add(p)
        out.append(p)
    return out


def kotlin_version(root: Path) -> tuple | None:
    """The Kotlin (Gradle plugin) version the build declares: root or module build files, or a version-catalog
    alias (`gradle/libs.versions.toml`)."""
    for f in _kv_files(root):
        try:
            t = f.read_text(errors="replace")
        except OSError:
            continue
        found = _parse_kv(t)
        if found:
            return found
    return _catalog_kotlin_version(root)


class ExactLayer:
    def __init__(self, plugin):
        self.p = plugin
        self.b = plugin.b

    def apply(self, path: Path, st: dict) -> bool:
        idx = scipread.load(path)
        self.doc_paths = list(idx.docs)
        kdocs = {p: d for p, d in idx.docs.items() if p.endswith((".kt", ".kts"))}
        st["scip_documents"] = len(kdocs)
        if not kdocs:
            return False
        decl_pos = {}
        by_file = defaultdict(list)
        for d in self._all_decls():          # overloads share a node id but keep their own Decl
            decl_pos[(d.file, d.name_line or d.line, d.name)] = d.id
            by_file[d.file].append(d)
        for n in self.b.nodes.values():      # stored properties / enum cases / constants (#99: 0.13 positions)
            if n.lang == "kotlin" and n.kind in ("field", "enum_case", "constant") and n.file and n.line:
                decl_pos.setdefault((n.file, n.line, n.name), n.id)
        # symbol -> node id
        sym = {}
        matched = unmatched = 0
        # Kotlin properties: the term `C#x.` and its synthetic `getX()` / `setX()` share the definition position
        term_pos = {(rel, o.line, o.col) for s, defs in idx.defs.items() if s.endswith(".") and not s.endswith(").")
                    for rel, o in defs}
        for s, defs in idx.defs.items():
            if s.endswith((")", "]")):       # parameters `m().(x)`, type parameters `C#[T]`
                continue
            for rel, o in defs:
                if rel not in kdocs:
                    continue
                dd = scipread.descriptors(s)
                if not dd or not dd[1]:
                    continue
                name, suf = dd[1][-1]
                nid = decl_pos.get((rel, o.line + 1, name))
                if nid is None:
                    # scip-java 0.13 often puts the definition on the keyword (`fun` / `val` / `class`) or the
                    # next line; try the neighbouring lines when the name is unique there (#99)
                    hits = [decl_pos[k] for delta in (1, -1, 2, -2)
                            if (k := (rel, o.line + 1 + delta, name)) in decl_pos]
                    if len(set(hits)) == 1:
                        nid = hits[0]
                if nid is None and suf in ("(", "#", "."):
                    # a declaration whose name sits on another line than the tree-sitter node expects
                    line = o.line + 1
                    for d in by_file.get(rel, ()):
                        if d.name == name and d.line <= line <= (d.end or d.line) and (suf == "#") == (d.kind == "class"):
                            nid = d.id
                            break
                    if nid is None and suf == ".":
                        for n in self.b.nodes.values():
                            if (n.lang == "kotlin" and n.file == rel and n.name == name
                                    and n.kind in ("field", "enum_case", "constant")
                                    and n.line and n.line <= line <= (n.end_line or n.line)):
                                nid = n.id
                                break
                            if (n.lang == "kotlin" and n.file == rel and n.name == name
                                    and n.kind in ("field", "enum_case", "constant")
                                    and n.line and abs(n.line - line) <= 2):
                                nid = n.id
                                break
                if nid is None and suf == "(" and ACCESSOR.fullmatch(name):
                    # an explicit `get()` / `set(v)` accessor: scip-java defines `getX().` at the keyword (0.13)
                    pn = name[3].lower() + name[4:]
                    for d in by_file.get(rel, ()):
                        if d.name == pn and d.id in self.p.props and d.line <= o.line + 1 <= d.end:
                            nid = d.id
                            break
                if nid is None:
                    if (suf in ("(", "#", ".") and not name.startswith("<") and not SYNTHETIC.fullmatch(name)
                            and (rel, o.line, o.col) not in term_pos):
                        unmatched += 1
                        if len(st.setdefault("scip_defs_unmatched_samples", [])) < 10:
                            st["scip_defs_unmatched_samples"].append(f"{rel}:{o.line + 1}:{o.col + 1} {name}{suf}")
                    continue
                sym[s] = nid
                matched += 1
        st["scip_defs_matched"] = matched
        st["scip_defs_unmatched"] = unmatched
        w = scipread.health_warning(Path(path).name, idx.occurrences, idx.positioned, None if not matched + unmatched
                                    else matched + unmatched, matched, "the Kotlin declarations")
        if w:
            st["scip_warning"] = w
        jdocs = {p: d for p, d in idx.docs.items() if p.endswith(".java")}
        jowners = self._java_nodes(jdocs, sym, st) if jdocs else {}
        covered = set(kdocs)
        heur = self._remove_heuristic(covered)
        exact = set()
        owners = self._owner_index(covered)
        owners.update(jowners)
        for rel, doc in list(kdocs.items()) + list(jdocs.items()):
            java = rel in jdocs
            # a property access `x.pets` is the term `C#pets.` plus synthetic `getPets().` / `setPets().` at the
            # property's spelling. That accessor symbol collides with a declared `fun getPets()`. Map the spelling
            # to the property node; a call that spells `getPets` stays a call (#105).
            prop_at = {(o.line, o.col) for o in doc.occs if not (o.roles & scipread.DEFINITION)
                       and o.symbol.endswith(".") and not o.symbol.endswith(").")}
            handled = set() if java else self._map_kotlin_properties(rel, doc, owners, st)
            prop_at |= handled
            for o in doc.occs:
                if o.roles & scipread.DEFINITION:
                    continue
                if o.symbol.endswith((")", "]")) or (o.line, o.col) in prop_at:
                    continue
                dd = scipread.descriptors(o.symbol)
                if not dd or not dd[1]:
                    continue
                name, suf = dd[1][-1]
                if suf != "(":
                    continue
                if name == "<init>":
                    cls_sym = o.symbol[:o.symbol.rfind("`<init>`")] if "`<init>`" in o.symbol else None
                    dst = sym.get(cls_sym) if cls_sym else None
                    kind = "INSTANTIATES"
                else:
                    dst = sym.get(o.symbol)
                    if dst is None and java:     # a top-level Kotlin function seen from Java: `pkg/FileKt#f().`
                        dst = sym.get(FACADE.sub("", o.symbol))
                    if dst is None and java:     # @file:JvmName("WidgetKit") does not end in `Kt`
                        dst = self._jvm_name_facade(o.symbol, sym)
                    if dst is None and java:
                        acc = self._java_accessor(o.symbol)
                        if acc is not None:
                            src = self._owner(owners, rel, o.line + 1)
                            if src is not None and src != acc[0]:
                                extra = {"binding": "kotlin-accessor"}
                                if acc[1] == "CALLS":
                                    extra["property"] = "write" if _accessor_kind(o.symbol) == "set" else "read"
                                self._mark_exact(src, acc[0], acc[1], rel, o.line + 1, **extra)
                                st["java"]["references"] += 1
                            continue
                    kind = "CALLS"
                if dst is None:
                    if java:
                        st["java"]["references_external"] += 1
                    else:
                        st["scip_refs_external"] = st.get("scip_refs_external", 0) + 1
                    continue
                src = self._owner(owners, rel, o.line + 1)
                if src is None or src == dst:
                    continue
                fnref = not java and self._is_fn_ref(rel, o)
                if fnref:
                    kind = "REFERENCES_FN"
                if kind == "REFERENCES_FN":
                    self.b.add_edge(src, dst, kind, rel, o.line + 1, EXACT, source="scip", how="callback")
                else:
                    self.b.add_edge(src, dst, kind, rel, o.line + 1, EXACT, source="scip")
                if kind == "INSTANTIATES":
                    self.b.add_edge(src, dst, "USES_TYPE", rel, o.line + 1, EXACT, how="constructor call", source="scip")
                if java:
                    st["java"]["references"] += 1
                    continue
                if kind in CALL_KINDS:
                    exact.add((src, dst, kind))
                st["scip_references"] = st.get("scip_references", 0) + 1
        agree = len(heur & exact)
        st["exact_vs_heuristic"] = {
            "heuristic_edges": len(heur), "exact_edges": len(exact), "agree": agree,
            "precision": round(agree / len(heur), 3) if heur else None,
            "recall": round(agree / len(exact), 3) if exact else None,
            # candidate edges (receiver type unknown, one per same-name method, #83) are compared on their own
            "candidate_edges": len(self.candidates), "candidate_agree": len(self.candidates & exact)}
        self._drop_heuristic_properties(covered)
        rep = getattr(self.p, "file_report", None) or {}
        seen = set(getattr(self.p, "_seen_files", None) or rep.get("seen") or covered)
        st["scip_files"] = len({f for f in covered & seen if f.endswith(".kt")})
        return True

    def _java_accessor(self, symbol: str) -> tuple[str, str] | None:
        from ..java.exact import kotlin_accessor_target
        return kotlin_accessor_target(symbol, self.b.nodes)

    def _mark_exact(self, src: str, dst: str, kind: str, file: str, line: int, **attrs) -> None:
        """Upgrade a syntax-layer property edge, or add the exact one."""
        key = (src, dst, kind, file, line, None)
        e = self.b.edges.get(key)
        if e is not None:
            e.confidence = EXACT
            e.attrs["source"] = "scip"
            e.attrs.update(attrs)
            return
        self.b.add_edge(src, dst, kind, file, line, EXACT, source="scip", **attrs)

    def _map_kotlin_properties(self, rel: str, doc, owners: dict, st: dict) -> set:
        """Property term and synthetic accessor occurrences at one spelling become exact read / write edges."""
        buckets = defaultdict(list)
        for o in doc.occs:
            if o.roles & scipread.DEFINITION:
                continue
            buckets[(o.line, o.col)].append(o)
        handled = set()
        for (line, col), occs in buckets.items():
            spell = self._spelling(rel, line, col)
            if not spell:
                continue
            ref = None
            for o in occs:
                ref = kotlin_property_ref(o.symbol, self.b.nodes, spelling=spell)
                if ref is not None:
                    break
            if ref is None:
                continue
            src = self._owner(owners, rel, line + 1)
            handled.add((line, col))
            if src is None or src == ref[0]:
                continue
            self._emit_kotlin_property(src, ref[0], rel, line, col, spell)
            st["scip_property_edges"] = st.get("scip_property_edges", 0) + 1
        return handled

    def _emit_kotlin_property(self, src: str, dst: str, rel: str, line: int, col: int, spell: str) -> None:
        node = self.b.nodes.get(dst)
        if node is None:
            return
        mode = self._mode_at(rel, line, col, spell)
        if node.kind == "field":
            kinds = {"read": ("READS_PROP",), "write": ("WRITES_PROP",),
                     "read_write": ("READS_PROP", "WRITES_PROP")}[mode]
            for kind in kinds:
                self._mark_exact(src, dst, kind, rel, line + 1)
            return
        acc = set(node.attrs.get("accessors") or [])
        if mode == "write" and not ({"set", "delegate"} & acc):
            mode = "read"
        elif mode == "read_write" and not ({"set", "delegate"} & acc):
            mode = "read"
        self._mark_exact(src, dst, "CALLS", rel, line + 1, property=mode)

    def _spelling(self, rel: str, line: int, col: int) -> str | None:
        kf = getattr(self.p, "_kf_by_rel", {}).get(rel)
        if kf is None or line < 0:
            return None
        lines = kf.src.splitlines()
        if line >= len(lines):
            return None
        raw = lines[line]
        if isinstance(raw, str):
            raw = raw.encode()
        if col < 0 or col >= len(raw):
            return None
        m = re.match(rb"[A-Za-z_][A-Za-z0-9_]*", raw[col:])
        return m.group(0).decode() if m else None

    def _mode_at(self, rel: str, line: int, col: int, spell: str) -> str:
        """`read`, `write` (`name =`), or `read_write` (`+=`, `++`, `--`). scip-java emits get and set together."""
        kf = getattr(self.p, "_kf_by_rel", {}).get(rel)
        if kf is None or line < 0:
            return "read"
        lines = kf.src.splitlines()
        if line >= len(lines):
            return "read"
        raw = lines[line]
        if isinstance(raw, str):
            raw = raw.encode()
        if col < 0 or col + len(spell) > len(raw):
            return "read"
        after = raw[col + len(spell):]
        before = raw[:col]
        if re.match(br"\s*(\+\+|--)", after) or re.search(br"(\+\+|--)\s*$", before):
            return "read_write"
        if re.match(br"\s*[-+*/%]=", after):
            return "read_write"
        if re.match(br"\s*=(?!=)", after):
            return "write"
        return "read"

    def _drop_heuristic_properties(self, covered: set) -> None:
        """Covered Kotlin files keep the exact property edges, not the heuristic accessor calls."""
        for key, e in list(self.b.edges.items()):
            if e.confidence != HEURISTIC or e.file not in covered or not e.attrs.get("property"):
                continue
            n = self.b.nodes.get(e.src)
            if n is not None and n.lang == "kotlin":
                del self.b.edges[key]

    def _jvm_name_facade(self, symbol: str, sym: dict) -> str | None:
        """`pkg/JvmName#fn().` → the top-level `pkg/fn().` when `JvmName` is a Kotlin file's JVM facade."""
        dd = scipread.descriptors(symbol)
        if not dd or not dd[1]:
            return None
        names = [n for n in dd[1] if n[1] != ")"]
        if len(names) < 2 or names[-1][1] != "(" or names[-2][1] != "#":
            return None
        facade = names[-2][0]
        if not any(n.lang == "kotlin" and n.kind == "file" and n.attrs.get("jvm_name") == facade
                   for n in self.b.nodes.values()):
            return None
        return sym.get(symbol.replace(f"/{facade}#", "/", 1))

    def _java_nodes(self, jdocs: dict, sym: dict, st: dict) -> dict:
        """Map Java symbols onto the Java plugin's node ids (added to `sym`); returns their owner ranges.

        A node the Java plugin already created is reused. One that exists only in the index (the Java plugin did
        not index that file) is added with the same id scheme, including fields.
        """
        from ..java.exact import bind_java_symbol, is_anon_id, java_ids
        js = st["java"] = {"documents": len(jdocs), "classes": 0, "methods": 0, "fields": 0, "references": 0,
                           "references_external": 0}
        owners = defaultdict(list)
        for rel, doc in jdocs.items():
            fid = f"file:java:{rel}"
            if fid not in self.b.nodes:
                self.b.add_node("file", f"java:{rel}", name=rel, file=rel, line=1, lang="java")
            for o in doc.occs:
                if not (o.roles & scipread.DEFINITION) or o.symbol.endswith((")", "]")):
                    continue
                mapped = bind_java_symbol(o.symbol, self.b.nodes, rel, o.line + 1)
                if mapped is None:
                    raw = java_ids(o.symbol)
                    if raw and is_anon_id(raw[0]):
                        continue
                    mapped = raw
                if not mapped:
                    continue
                nid, kind = mapped
                if is_anon_id(nid):
                    continue
                if kind == "package":
                    sym[o.symbol] = nid
                    continue
                if kind == "constructor":
                    sym[o.symbol] = nid
                    sl, el = (o.enclosing[0] + 1, o.enclosing[1] + 1) if o.enclosing else (o.line + 1, o.line + 1)
                    owners[rel].append((sl, el, 0, nid))
                    continue
                if kind == "enum_case":
                    sym[o.symbol] = nid
                    if nid not in self.b.nodes:
                        key = nid.split(":", 1)[1]
                        self.b.add_node("enum_case", key, name=key.rsplit(".", 1)[-1], fqn=key, file=rel,
                                        line=o.line + 1, lang="java", attrs={"scip_symbol": o.symbol, "source": "scip"})
                    continue
                if kind == "class":
                    js["classes"] += 1
                elif kind == "method":
                    js["methods"] += 1
                elif kind == "field":
                    js["fields"] += 1
                else:
                    continue
                sl, el = (o.enclosing[0] + 1, o.enclosing[1] + 1) if o.enclosing else (o.line + 1, o.line + 1)
                fresh = nid not in self.b.nodes
                key = nid.split(":", 1)[1]
                name = key.rsplit(".", 1)[-1]
                pkg = key.rsplit(".", 1)[0] if "." in key else None
                self.b.add_node(kind, key, name=name, fqn=key, file=rel, line=o.line + 1, end_line=el,
                                lang="java", module=pkg, attrs={"scip_symbol": o.symbol, "source": "scip"})
                sym[o.symbol] = nid
                if fresh:
                    parent = None
                    if kind != "class" and "." in key:
                        parent = f"class:{key.rsplit('.', 1)[0]}"
                    elif kind == "class" and key.count(".") >= 1:
                        outer = f"class:{key.rsplit('.', 1)[0]}"
                        if outer in self.b.nodes:
                            parent = outer
                    self.b.add_edge(parent or fid, nid, "CONTAINS", rel, o.line + 1, EXACT)
                if kind in ("class", "method"):
                    owners[rel].append((sl, el, 1 if kind == "class" else 0, nid))
            if rel not in owners:
                for n in self.b.nodes.values():
                    if n.lang == "java" and n.file == rel and n.kind in ("method", "constructor", "class") and n.line:
                        owners[rel].append((n.line, n.end_line or n.line, 1 if n.kind == "class" else 0, n.id))
            owners.setdefault(rel, [])
        return owners

    def _remove_heuristic(self, covered: set) -> set:
        """Drop the heuristic call edges made in covered files; returns their (src, dst, kind) set, without the
        candidate edges (self.candidates)."""
        out, cand = set(), set()
        for key, e in list(self.b.edges.items()):
            if e.confidence != HEURISTIC or e.file not in covered:
                continue
            if e.attrs.get("property"):
                continue      # compared on their own; exact property edges replace them after mapping (#105)
            if e.kind == "REFERENCES_FN" and e.attrs.get("how") == "callback":
                n = self.b.nodes.get(e.src)
                if n is not None and n.lang == "kotlin":
                    del self.b.edges[key]
                continue

            if e.kind in CALL_KINDS or (e.kind == "USES_TYPE" and e.attrs.get("how") == "constructor call"):
                n = self.b.nodes.get(e.src)
                if n is not None and n.lang == "kotlin":
                    if e.kind in CALL_KINDS:
                        (cand if e.attrs.get("binding") == "candidate" else out).add((e.src, e.dst, e.kind))
                    del self.b.edges[key]
        self.candidates = cand
        return out

    def _all_decls(self) -> list:
        seen, out = set(), []
        for d in list(self.p.decls.values()) + [d for ds in self.p.by_name.values() for d in ds]:
            if id(d) not in seen:
                seen.add(id(d))
                out.append(d)
        return out

    def _owner_index(self, covered: set) -> dict:
        """Per file, the line ranges of functions / methods / classes (each overload separately) and pages."""
        idx = defaultdict(list)
        for d in self._all_decls():
            if d.file in covered and d.line and d.id in self.b.nodes:
                idx[d.file].append((d.line, d.end or d.line, 0 if d.kind != "class" else 1, d.id))
        decl_ids = {d.id for d in self._all_decls()}
        for nid, n in self.b.nodes.items():      # pages and route-handler lambdas own the calls inside them
            if (n.lang == "kotlin" and n.kind in ("page", "function") and nid not in decl_ids and n.file in covered
                    and n.line):
                idx[n.file].append((n.line, n.end_line or n.line, 0, nid))
        return idx

    def _is_fn_ref(self, rel: str, o) -> bool:
        """True when the occurrence sits on a callable reference (`::name` / `recv::name`)."""
        kf = getattr(self.p, "_kf_by_rel", {}).get(rel)
        if kf is None:
            return False
        lines = kf.src.splitlines()
        if o.line < 0 or o.line >= len(lines):
            return False
        line = lines[o.line]
        col = o.col
        if col >= 2 and line[col - 2:col] == b"::":
            return True
        return col < len(line) and line[col:col + 2] == b"::"

    def _owner(self, owners: dict, rel: str, line: int) -> str:
        best = None
        for sl, el, cls, nid in owners.get(rel, ()):
            if sl <= line <= el:
                k = (cls, el - sl)
                if best is None or k < best[0]:
                    best = (k, nid)
        if best:
            return best[1]
        return f"file:java:{rel}" if rel.endswith(".java") else f"file:kotlin:{rel}"
