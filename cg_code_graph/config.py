"""Project config file: `.cg.yaml` (or `.cg.yml`, or `.codegraph.toml`) at the indexed root, discovered automatically.

Records project-specific knowledge once, for the CLI, the MCP server and the visual view:

    version: 1
    python:
      source_roots: [lib, tools/scripts]     # replace source-root detection (paths relative to the indexed root)
    exclude: ["legacy/**", "*.generated.ts"] # paths never indexed, by any language plugin or the coverage scan
    include: [src/generated, build/api]      # directories indexed although a built-in skip (directory name, generated
                                             # files) would leave them out; exclude globs still apply inside them
    skip_dirs:
      add: [fixtures_big]                    # more directory names to skip everywhere
      keep: [static]                         # directory names skipped by default that hold project code here
    generated:
      paths: ["src/api/generated/**"]        # generated files detection misses (kept out of the graph, listed by coverage)
      vendored: ["third_party/**"]           # vendored copies of other projects
      keep: ["src/schema.gen.ts"]            # hand-maintained files detection would classify
      include: false                         # true: index them, labelled attrs.generated (cg index --include-generated)
    frameworks:
      add: [nest]                            # force a framework detection missed (plugin or preset name)
      remove: [flutter]                      # drop one that was detected
    auth:
      extra_patterns: ["requireTenantMember", "withOrgScope"]   # regexes on guard names that count as auth
    secret:
      extra_patterns: ["verifyStripeSignature"]                 # ... as a shared-secret / signature check
    protocols:
      external: ["kafka:audit.*", "http:GET /status"]   # <protocol>:<name glob> handled outside the analysed repos
                                             # (not reported as no_receiver / no_sender by cg protocols)
    jobs:
      wrappers:                              # project enqueue / handler wrappers (#135)
        - {call: JobRunner.enqueue, framework: rq, arg: 1}
    surface:
      ignore:                                # accepted risks of `cg surface` (reason is required)
        - {finding: unguarded, path: "app/Http/Controllers/HealthController.php", reason: public health probe}
        - {finding: plaintext, id: "external:redis:cache:6379", reason: compose-internal network}
        - {finding: hardcoded, fingerprint: 3f9a1c0b7d2e4a55, reason: rotated test key}
    gates: config/gates.json                 # gate scenarios file (cg index --gates)
    boundaries:                              # cg check --diff: import / layer invariants
      - {from: "app/api/**", forbid: "app/db/**", message: "API talks to services, not the DB", severity: error}
    forbidden_imports:                       # alias of boundaries (same rule shape)
      - {from: "src/ui/**", forbid: "src/internal/**"}
    diff_impact:
      deep_paths: ["src/billing/**", "Ledger"]   # cg diff-impact: symbols in these globs / with these names get 2 hops
    plans:
      dir: docs/plans                        # plans directory (--plans-dir)
      text_mention_dirs: [src, templates]    # where plan completeness scans for text mentions
    viz:
      presets:                               # canned queries in the visual view's starter cards
        - {id: orders_writes, label: what writes the orders table, mode: reaches, specs: ["table:orders"]}
    apps:                                    # workspace: `cg index <root>` indexes each app into one combined graph
      - {name: api, root: apps/api, role: backend}
      - {name: web, root: apps/web, role: frontend, links: [api]}   # links: backends it calls (default: all)
      # root may also be absolute or ../other-repo (a workspace of separate checkouts)
    entry_points:                            # extra non-route entry-point conventions (merged with framework presets)
      - {files: "jobs/*.py", class: Nightly, method: run, entry_kind: scheduled}

Command-line flags take precedence over the file. Top-level keys this version does not read are kept and reported
in the index stats (and as a warning by `cg config validate`), so a file written for a newer cg still indexes."""
from __future__ import annotations

import difflib
import os
import re
from pathlib import Path, PurePosixPath
from typing import Any

CONFIG_NAMES = (".cg.yaml", ".cg.yml", ".codegraph.toml")
SCHEMA: dict[str, set | None] = {     # top-level key -> allowed sub-keys (None: a scalar or list value)
    "version": None, "python": {"source_roots"}, "exclude": None, "skip_dirs": {"add", "keep"},
    "frameworks": {"add", "remove"}, "auth": {"extra_patterns"}, "secret": {"extra_patterns"}, "gates": None,
    "plans": {"dir", "text_mention_dirs"}, "viz": {"presets"}, "generated": {"paths", "vendored", "keep", "include"},
    "platforms": {"targets", "paths", "file_suffixes", "path_conventions", "xcode_membership", "cmake_membership",
                  "processes", "compile_commands", "jvm", "swift_index_stores", "kotlin_scip", "c_scip"},
    "include": None, "apps": None,
    "rust": {"targets"}, "go": {"scip"}, "csharp": {"scip", "project"}, "protocols": {"external", "contracts"}, "jobs": {"wrappers"}, "lossy": None, "surface": {"ignore"},
    "diff_impact": {"deep_paths", "siblings", "siblings_limit", "duplicates"},
    "dbs": None, "default_db": None, "settings": None, "http_wrappers": None, "stale": None,
    "entry_points": None, "auto_refresh": None, "boundaries": None, "forbidden_imports": None,
}
APP_KEYS = ("name", "root", "role", "links")
APP_ROLES = ("backend", "frontend")
KNOWN_KEYS = set(SCHEMA)
PYTHON_KEYS = SCHEMA["python"]
VIZ_MODES = ("reaches", "impact", "downstream", "path", "plan")
# framework plugins of cg_code_graph/indexer.py FRAMEWORK_PLUGINS (frameworks.add / remove also take preset names)
FRAMEWORK_PLUGIN_NAMES = ("laravel", "nuxt", "django", "fastapi", "flask", "flutter", "nest", "nextjs", "express", "astro", "goweb", "sveltekit", "aspnetcore")


class ConfigError(ValueError):
    """Invalid project config file; the message names the file and the key."""


def find(root: str | Path) -> Path | None:
    for n in CONFIG_NAMES:
        p = Path(root) / n
        if p.is_file():
            return p
    return None


def norm_app_root(value: Any, where: str) -> str:
    """An app directory: relative to the workspace (`apps/api`, `./src`, `.`), `../other-repo`, or absolute."""
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{where}: expected a directory path, got {value!r}")
    v = value.strip().replace("\\", "/")
    if re.match(r"^[A-Za-z]:/", v) or v.startswith("/"):
        return v.rstrip("/") or "/"
    s = str(PurePosixPath(v))
    return "" if s == "." else s


def norm_root(value: Any, where: str) -> str:
    """A repo-relative directory: 'lib', 'tools/scripts/', './src', '.'. Absolute paths and '..' are rejected."""
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{where}: expected a directory path relative to the indexed root, got {value!r}")
    v = value.strip().replace("\\", "/")
    p = PurePosixPath(v)
    if p.is_absolute() or ".." in p.parts:
        raise ConfigError(f"{where}: {value!r} must stay inside the indexed root (relative path, no '..')")
    s = str(p)
    return "" if s == "." else s


def known_frameworks() -> list[str]:
    from . import presets
    return sorted(set(FRAMEWORK_PLUGIN_NAMES) | set(presets.frameworks()))


def framework_name(value: Any, where: str) -> str:
    from . import presets
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{where}: expected a framework name, got {value!r}")
    v = value.strip().lower()
    v = presets.FRAMEWORK_ALIASES.get(v, v)
    if v not in known_frameworks():
        near = difflib.get_close_matches(v, known_frameworks(), n=1)
        raise ConfigError(f"{where}: unknown framework {value!r}" + (f" (did you mean {near[0]!r}?)" if near else "")
                          + f"; known: {', '.join(known_frameworks())}")
    return v


def _strings(v: Any, where: str, allow_one: bool = True) -> list[str]:
    if isinstance(v, str) and allow_one:
        v = [v]
    if not isinstance(v, list) or not v or not all(isinstance(x, str) and x.strip() for x in v):
        raise ConfigError(f"{where}: expected a non-empty list of strings")
    return list(dict.fromkeys(x.strip() for x in v))


def _section(data: dict, key: str, fname: str) -> dict | None:
    sec = data.get(key)
    if sec is None:
        return None
    if not isinstance(sec, dict):
        raise ConfigError(f"{fname}: {key}: expected a mapping (keys: {', '.join(sorted(SCHEMA[key]))})")
    unknown = sorted(set(sec) - SCHEMA[key])
    if unknown:
        raise ConfigError(f"{fname}: {key}: unknown key {unknown[0]!r} (known: {', '.join(sorted(SCHEMA[key]))})")
    return sec


def _regexes(v: Any, where: str) -> list[str]:
    out = _strings(v, where)
    for i, rx in enumerate(out):
        try:
            re.compile(rx)
        except re.error as ex:
            raise ConfigError(f"{where}[{i}]: {rx!r} is not a valid regular expression ({ex})") from None
    return out


def _viz_presets(v: Any, where: str) -> list[dict]:
    if not isinstance(v, list) or not v:
        raise ConfigError(f"{where}: expected a non-empty list of {{id, label, mode, specs}} entries")
    out, ids = [], set()
    for i, p in enumerate(v):
        w = f"{where}[{i}]"
        if not isinstance(p, dict):
            raise ConfigError(f"{w}: expected a mapping with id, label, mode, specs")
        unknown = sorted(set(p) - {"id", "label", "mode", "specs", "sinks"})
        if unknown:
            raise ConfigError(f"{w}: unknown key {unknown[0]!r} (known: id, label, mode, specs, sinks)")
        for k in ("id", "label", "mode"):
            if not isinstance(p.get(k), str) or not p[k].strip():
                raise ConfigError(f"{w}.{k}: required (a string)")
        if p["mode"] not in VIZ_MODES:
            raise ConfigError(f"{w}.mode: {p['mode']!r} is not one of {', '.join(VIZ_MODES)}")
        if p["id"] in ids:
            raise ConfigError(f"{w}.id: duplicate id {p['id']!r}")
        ids.add(p["id"])
        e = {"id": p["id"], "label": p["label"], "mode": p["mode"], "specs": _strings(p.get("specs"), f"{w}.specs")}
        if p.get("sinks") is not None:
            e["sinks"] = _strings(p["sinks"], f"{w}.sinks")
        out.append(e)
    return out


def _platform_names(v: Any, where: str, extra: tuple = ()) -> list[str]:
    from .platforms import KNOWN, norm
    out = []
    for i, n in enumerate(_strings(v, where)):
        p = n.lower() if n.lower() in extra else norm(n)
        if p is None:
            raise ConfigError(f"{where}[{i}]: unknown platform {n!r} (known: {', '.join(KNOWN + extra)})")
        out.append(p)
    return list(dict.fromkeys(out))


PROCESS_ROLES = ("main", "preload", "renderer", "webview", "core", "worker")


def _platforms(pf: dict, fname: str) -> dict:
    """platforms: targets (the project's build targets), paths (glob -> targets: files built only there),
    file_suffixes / path_conventions / xcode_membership / cmake_membership (React Native .ios.ts files, C/C++ win/
    unix/ directories, Xcode target membership, per-platform CMake source lists; default on)."""
    out: dict = {}
    if pf.get("targets") is not None:
        out["targets"] = _platform_names(pf["targets"], f"{fname}: platforms.targets")
        if not out["targets"]:
            raise ConfigError(f"{fname}: platforms.targets: expected at least one target")
    if pf.get("paths") is not None:
        if not isinstance(pf["paths"], dict):
            raise ConfigError(f"{fname}: platforms.paths: expected a mapping of glob -> targets "
                              f"(e.g. 'src/win/**': [windows])")
        out["paths"] = {}
        for g, ts in pf["paths"].items():
            g = str(g)
            if ".." in PurePosixPath(g.strip("/")).parts:
                raise ConfigError(f"{fname}: platforms.paths: {g!r} must stay inside the indexed root (no '..')")
            names = _platform_names(ts, f"{fname}: platforms.paths[{g!r}]", extra=("unix", "native"))
            if not names:
                raise ConfigError(f"{fname}: platforms.paths[{g!r}]: expected at least one target")
            out["paths"][g] = names
    if pf.get("processes") is not None:
        # glob -> process role of a desktop app (Electron main / preload / renderer, Tauri core / webview), #111
        if not isinstance(pf["processes"], dict):
            raise ConfigError(f"{fname}: platforms.processes: expected a mapping of glob -> role "
                              f"(e.g. 'src/main/**': main)")
        out["processes"] = {}
        for g, role in pf["processes"].items():
            g = str(g)
            if ".." in PurePosixPath(g.strip("/")).parts:
                raise ConfigError(f"{fname}: platforms.processes: {g!r} must stay inside the indexed root (no '..')")
            if role not in PROCESS_ROLES:
                raise ConfigError(f"{fname}: platforms.processes[{g!r}]: {role!r} is not a process role "
                                  f"(known: {', '.join(PROCESS_ROLES)})")
            out["processes"][g] = role
    if pf.get("compile_commands") is not None:
        # target -> compile_commands.json of that target's build (#111)
        cc = pf["compile_commands"]
        if not isinstance(cc, dict) or not cc:
            raise ConfigError(f"{fname}: platforms.compile_commands: expected a mapping of target -> compile_commands.json "
                              f"(e.g. linux: build-linux/compile_commands.json)")
        out["compile_commands"] = {_platform_names([str(k)], f"{fname}: platforms.compile_commands")[0]: str(v)
                                   for k, v in cc.items()}
    if pf.get("jvm") is not None:
        # plain KMP jvm(): `jvm` (own target, default) or `desktop` (windows+linux+macos)
        jv = str(pf["jvm"]).strip().lower()
        if jv not in ("jvm", "desktop"):
            raise ConfigError(f"{fname}: platforms.jvm: expected 'jvm' or 'desktop', got {pf['jvm']!r}")
        out["jvm"] = jv
    for key, example in (("swift_index_stores", "ios: build/ios/Index.noindex/DataStore"),
                         ("kotlin_scip", "android: build/android.scip"),
                         ("c_scip", "linux: build-linux/index.scip")):
        if pf.get(key) is not None:
            raw = pf[key]
            if not isinstance(raw, dict) or not raw:
                raise ConfigError(f"{fname}: platforms.{key}: expected a mapping of target -> path "
                                  f"(e.g. {example})")
            out[key] = {_platform_names([str(k)], f"{fname}: platforms.{key}")[0]: str(v) for k, v in raw.items()}
    for k in ("file_suffixes", "path_conventions", "xcode_membership", "cmake_membership"):
        if pf.get(k) is not None:
            if not isinstance(pf[k], bool):
                raise ConfigError(f"{fname}: platforms.{k}: expected true or false, got {pf[k]!r}")
            out[k] = pf[k]
    return out


def parse(data: Any, fname: str = ".cg.yaml") -> dict:
    """Validated, normalized config from parsed YAML (see load())."""
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ConfigError(f"{fname}: expected a mapping of keys at the top level")
    ver = data.get("version", 1)
    if ver != 1:
        raise ConfigError(f"{fname}: version {ver!r} is not supported (this cg reads version 1)")
    out: dict = {"file": fname}
    py = _section(data, "python", fname)
    if py is not None:
        roots = py.get("source_roots")
        if roots is not None:
            if isinstance(roots, str):
                roots = [roots]
            if not isinstance(roots, list) or not roots:
                raise ConfigError(f"{fname}: python.source_roots: expected a non-empty list of directories")
            out["python"] = {"source_roots": list(dict.fromkeys(
                norm_root(r, f"{fname}: python.source_roots[{i}]") for i, r in enumerate(roots)))}
    if data.get("exclude") is not None:
        globs = _strings(data["exclude"], f"{fname}: exclude")
        for i, g in enumerate(globs):
            if ".." in PurePosixPath(g.strip("/")).parts:
                raise ConfigError(f"{fname}: exclude[{i}]: {g!r} must stay inside the indexed root (no '..')")
        out["exclude"] = globs
    if data.get("include") is not None:
        out["include"] = list(dict.fromkeys(norm_root(d, f"{fname}: include[{i}]")
                                            for i, d in enumerate(_strings(data["include"], f"{fname}: include"))))
        if "" in out["include"]:
            raise ConfigError(f"{fname}: include: '.' is the indexed root itself; name the directories to include")
    if data.get("apps") is not None:
        out["apps"] = _apps(data["apps"], fname)
    if data.get("entry_points") is not None:
        out["entry_points"] = _entry_points(data["entry_points"], fname)
    sd = _section(data, "skip_dirs", fname)
    if sd is not None:
        out["skip_dirs"] = {}
        for k in ("add", "keep"):
            if sd.get(k) is not None:
                names = _strings(sd[k], f"{fname}: skip_dirs.{k}")
                bad = [n for n in names if "/" in n or "*" in n]
                if bad:
                    raise ConfigError(f"{fname}: skip_dirs.{k}: {bad[0]!r} is not a directory name (use exclude for paths and globs)")
                out["skip_dirs"][k] = names
    gen = _section(data, "generated", fname)
    if gen is not None:
        out["generated"] = {}
        for k in ("paths", "vendored", "keep"):
            if gen.get(k) is not None:
                globs = _strings(gen[k], f"{fname}: generated.{k}")
                for i, g in enumerate(globs):
                    if ".." in PurePosixPath(g.strip("/")).parts:
                        raise ConfigError(f"{fname}: generated.{k}[{i}]: {g!r} must stay inside the indexed root (no '..')")
                out["generated"][k] = globs
        if gen.get("include") is not None:
            if not isinstance(gen["include"], bool):
                raise ConfigError(f"{fname}: generated.include: expected true or false, got {gen['include']!r}")
            out["generated"]["include"] = gen["include"]
    pf = _section(data, "platforms", fname)
    if pf is not None:
        out["platforms"] = _platforms(pf, fname)
    rs = _section(data, "rust", fname)
    if rs is not None and rs.get("targets") is not None:
        out["rust"] = {"targets": rust_targets(rs["targets"], f"{fname}: rust.targets")}
    gs = _section(data, "go", fname)
    if gs is not None and gs.get("scip") is not None:
        out["go"] = {"scip": _go_scip(gs["scip"], f"{fname}: go.scip")}
    fw = _section(data, "frameworks", fname)
    if fw is not None:
        out["frameworks"] = {}
        for k in ("add", "remove"):
            if fw.get(k) is not None:
                out["frameworks"][k] = list(dict.fromkeys(
                    framework_name(n, f"{fname}: frameworks.{k}[{i}]") for i, n in enumerate(_strings(fw[k], f"{fname}: frameworks.{k}"))))
        both = set(out["frameworks"].get("add", [])) & set(out["frameworks"].get("remove", []))
        if both:
            raise ConfigError(f"{fname}: frameworks: {sorted(both)[0]!r} is in both add and remove")
    for key in ("auth", "secret"):
        sec = _section(data, key, fname)
        if sec is not None and sec.get("extra_patterns") is not None:
            out[key] = {"extra_patterns": _regexes(sec["extra_patterns"], f"{fname}: {key}.extra_patterns")}
    pr = _section(data, "protocols", fname)
    if pr is not None:
        proto = {}
        if pr.get("external") is not None:
            ext = _strings(pr["external"], f"{fname}: protocols.external")
            bad = [x for x in ext if ":" not in x]
            if bad:
                raise ConfigError(f"{fname}: protocols.external: {bad[0]!r} is not <protocol>:<name glob> (e.g. kafka:audit.*)")
            proto["external"] = ext
        if pr.get("contracts") is not None:
            proto["contracts"] = _strings(pr["contracts"], f"{fname}: protocols.contracts")
        if proto:
            out["protocols"] = proto
    jb = _section(data, "jobs", fname)
    if jb is not None and jb.get("wrappers") is not None:
        wr = jb["wrappers"]
        if not isinstance(wr, list):
            raise ConfigError(f"{fname}: jobs.wrappers: expected a list of wrapper rules")
        cleaned = []
        for i, e in enumerate(wr):
            w = f"{fname}: jobs.wrappers[{i}]"
            if not isinstance(e, dict):
                raise ConfigError(f"{w}: expected a mapping with call or decorator")
            if not e.get("call") and not e.get("decorator"):
                raise ConfigError(f"{w}: need call or decorator")
            cleaned.append({k: e[k] for k in e if k in ("call", "decorator", "framework", "arg", "name", "queue",
                                                         "name_key", "queue_key")})
        out["jobs"] = {"wrappers": cleaned}
    sf = _section(data, "surface", fname)
    if sf is not None and sf.get("ignore") is not None:
        out["surface"] = {"ignore": _surface_ignores(sf["ignore"], f"{fname}: surface.ignore")}
    if data.get("gates") is not None:
        out["gates"] = norm_root(data["gates"], f"{fname}: gates")
    pl = _section(data, "plans", fname)
    if pl is not None:
        out["plans"] = {}
        if pl.get("dir") is not None:
            out["plans"]["dir"] = norm_root(pl["dir"], f"{fname}: plans.dir")
        if pl.get("text_mention_dirs") is not None:
            out["plans"]["text_mention_dirs"] = [norm_root(d, f"{fname}: plans.text_mention_dirs[{i}]")
                                                 for i, d in enumerate(_strings(pl["text_mention_dirs"], f"{fname}: plans.text_mention_dirs"))]
    vz = _section(data, "viz", fname)
    if vz is not None and vz.get("presets") is not None:
        out["viz"] = {"presets": _viz_presets(vz["presets"], f"{fname}: viz.presets")}
    di = _section(data, "diff_impact", fname)
    if di is not None and di.get("deep_paths") is not None:     # `cg diff-impact`: symbols that get 2 hops
        out["diff_impact"] = {"deep_paths": _strings(di["deep_paths"], f"{fname}: diff_impact.deep_paths")}
    if di is not None and di.get("siblings") is not None:       # `cg diff-impact --siblings` on by default
        if not isinstance(di["siblings"], bool):
            raise ConfigError(f"{fname}: diff_impact.siblings: expected true or false, got {di['siblings']!r}")
        out.setdefault("diff_impact", {})["siblings"] = di["siblings"]
    if di is not None and di.get("duplicates") is not None:       # `Possible duplicates` (default on)
        if not isinstance(di["duplicates"], bool):
            raise ConfigError(f"{fname}: diff_impact.duplicates: expected true or false, got {di['duplicates']!r}")
        out.setdefault("diff_impact", {})["duplicates"] = di["duplicates"]
    if di is not None and di.get("siblings_limit") is not None:
        v = di["siblings_limit"]
        if isinstance(v, bool) or not isinstance(v, int) or v < 0:
            raise ConfigError(f"{fname}: diff_impact.siblings_limit: expected a number 0 or more (0: all), got {v!r}")
        out.setdefault("diff_impact", {})["siblings_limit"] = v
    if data.get("dbs") is not None:        # graph DB aliases: `--db api`
        dbs = data["dbs"]
        if not isinstance(dbs, dict) or not all(isinstance(k, str) and re.fullmatch(r"[A-Za-z][\w.-]*", k)
                                                and isinstance(v, str) and v.strip() for k, v in dbs.items()):
            raise ConfigError(f"{fname}: dbs: expected a mapping of alias (a name) to a graph DB path, got {dbs!r}")
        out["dbs"] = {k: v.strip() for k, v in dbs.items()}
    if data.get("default_db") is not None:
        d = data["default_db"]
        if not isinstance(d, str) or d not in (out.get("dbs") or {}):
            raise ConfigError(f"{fname}: default_db: expected one of the dbs aliases "
                              f"({', '.join(out.get('dbs') or {}) or 'none defined'}), got {d!r}")
        out["default_db"] = d
    if data.get("lossy") is not None:      # #88: extra lossy-transform call names / globs for `cg roundtrip`
        out["lossy"] = _strings(data["lossy"], f"{fname}: lossy")
    for k in ("settings", "http_wrappers", "stale"):
        if data.get(k) is not None:
            out[k] = data[k]
    if data.get("auto_refresh") is not None:
        if not isinstance(data["auto_refresh"], bool):
            raise ConfigError(f"{fname}: auto_refresh: expected true or false, got {data['auto_refresh']!r}")
        out["auto_refresh"] = data["auto_refresh"]
    for key in ("boundaries", "forbidden_imports"):
        if data.get(key) is not None:
            out[key] = _boundary_rules(data[key], f"{fname}: {key}")
    ignored = sorted(str(k) for k in set(data) - KNOWN_KEYS)
    if ignored:
        out["ignored_keys"] = ignored
    return out


BOUNDARY_KEYS = ("from", "forbid", "message", "severity")
BOUNDARY_SEVERITIES = ("error", "warning", "info")


def _boundary_rules(v: Any, where: str) -> list[dict]:
    """`boundaries` / `forbidden_imports`: [{from, forbid, message?, severity?}]."""
    if not isinstance(v, list):
        raise ConfigError(f"{where}: expected a list of {{from, forbid, message?, severity?}} rules")
    out = []
    for i, e in enumerate(v):
        w = f"{where}[{i}]"
        if not isinstance(e, dict):
            raise ConfigError(f"{w}: expected a mapping with from and forbid")
        bad = sorted(str(k) for k in set(e) - set(BOUNDARY_KEYS))
        if bad:
            raise ConfigError(f"{w}: unknown key {bad[0]!r} (allowed: {', '.join(BOUNDARY_KEYS)})")
        src, dst = e.get("from"), e.get("forbid")
        if not isinstance(src, str) or not src.strip():
            raise ConfigError(f"{w}: from is required (a path glob)")
        if not isinstance(dst, str) or not dst.strip():
            raise ConfigError(f"{w}: forbid is required (a path glob)")
        item = {"from": src.strip().replace("\\", "/"), "forbid": dst.strip().replace("\\", "/")}
        if e.get("message") is not None:
            if not isinstance(e["message"], str) or not e["message"].strip():
                raise ConfigError(f"{w}: message must be a non-empty string")
            item["message"] = e["message"].strip()
        sev = e.get("severity", "error")
        if sev not in BOUNDARY_SEVERITIES:
            raise ConfigError(f"{w}: severity {sev!r} is not one of {', '.join(BOUNDARY_SEVERITIES)}")
        item["severity"] = sev
        out.append(item)
    return out


SURFACE_IGNORE_KEYS = ("finding", "path", "id", "fingerprint", "reason")


def _surface_ignores(v: Any, where: str) -> list[dict]:
    """`surface.ignore`: [{finding, path | id | fingerprint, reason}]; the reason is required."""
    from .surface import FINDINGS
    if not isinstance(v, list):
        raise ConfigError(f"{where}: expected a list of {{finding, path | id | fingerprint, reason}} entries")
    out = []
    for i, e in enumerate(v):
        w = f"{where}[{i}]"
        if not isinstance(e, dict):
            raise ConfigError(f"{w}: expected a mapping with finding, path | id | fingerprint and reason")
        bad = sorted(str(k) for k in set(e) - set(SURFACE_IGNORE_KEYS))
        if bad:
            raise ConfigError(f"{w}: unknown key {bad[0]!r} (allowed: {', '.join(SURFACE_IGNORE_KEYS)})")
        f = e.get("finding")
        if f not in FINDINGS:
            raise ConfigError(f"{w}: finding {f!r} is not one of {', '.join(FINDINGS)}")
        reason = e.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            raise ConfigError(f"{w}: reason is required (say why the risk is accepted)")
        sel = {k: e[k] for k in ("path", "id", "fingerprint") if e.get(k) is not None}
        if not sel:
            raise ConfigError(f"{w}: give at least one of path, id or fingerprint")
        for k, x in sel.items():
            if not isinstance(x, str) or not x.strip():
                raise ConfigError(f"{w}: {k} must be a non-empty string")
        out.append({"finding": f, **{k: x.strip() for k, x in sel.items()}, "reason": reason.strip()})
    return out


ENTRY_POINT_FIELDS = ("id", "files", "class", "class_base", "method", "alt_methods", "call",
                      "decorator", "entry_kind", "node_kind", "skip_underscore", "name_from", "framework")


def _entry_points(v: Any, fname: str) -> list[dict]:
    """`.cg.yaml` `entry_points`: a list of conventions (file glob + class / method, or call / decorator)."""
    if not isinstance(v, list) or not v:
        raise ConfigError(f"{fname}: entry_points: expected a non-empty list of conventions")
    out = []
    for i, e in enumerate(v):
        where = f"{fname}: entry_points[{i}]"
        if not isinstance(e, dict):
            raise ConfigError(f"{where}: expected a mapping (keys: {', '.join(ENTRY_POINT_FIELDS)})")
        bad = sorted(set(e) - set(ENTRY_POINT_FIELDS))
        if bad:
            raise ConfigError(f"{where}: unknown key {bad[0]!r} (keys: {', '.join(ENTRY_POINT_FIELDS)})")
        if not any(e.get(k) for k in ("files", "class", "class_base", "method", "call", "decorator")):
            raise ConfigError(f"{where}: name a files glob, class, method, call or decorator")
        item = dict(e)
        if isinstance(item.get("files"), str):
            item["files"] = [item["files"]]
        if item.get("files") is not None:
            item["files"] = _strings(item["files"], f"{where}.files")
        if item.get("alt_methods") is not None:
            item["alt_methods"] = _strings(item["alt_methods"], f"{where}.alt_methods")
        if item.get("skip_underscore") is not None and not isinstance(item["skip_underscore"], bool):
            raise ConfigError(f"{where}.skip_underscore: expected true or false")
        out.append(item)
    return out


# keys a workspace root `.cg.yaml` contributes to every app (apps / dbs stay on the root)
WORKSPACE_MERGE_KEYS = ("exclude", "include", "skip_dirs", "generated", "frameworks", "auth", "secret",
                        "entry_points", "jobs", "protocols", "surface", "rust", "go", "platforms",
                        "plans", "viz", "diff_impact", "settings", "http_wrappers", "lossy",
                        "gates", "stale", "boundaries", "forbidden_imports")
_WORKSPACE_ONLY = {"apps", "dbs", "default_db", "file", "version", "ignored_keys", "python"}


def _rewrite_glob(glob: str, app_root: str) -> str:
    """A workspace-relative glob rewritten for an app root (`apps/api/legacy/**` -> `legacy/**`)."""
    g = glob.replace("\\", "/").lstrip("./")
    root = (app_root or "").replace("\\", "/").strip("/")
    if not root:
        return glob
    if g == root:
        return "**"
    if g.startswith(root + "/"):
        return g[len(root) + 1:]
    return glob


def merge_workspace_config(root_cfg: dict, app_cfg: dict, app_root: str) -> dict:
    """Root `.cg.yaml` keys merged into an app's config. Lists concatenate (root first); mappings merge with
    the app winning on a scalar conflict. `apps` / `dbs` stay on the workspace root."""
    root_cfg = root_cfg or {}
    app_cfg = dict(app_cfg or {})
    out = dict(app_cfg)
    for k in WORKSPACE_MERGE_KEYS:
        rv, av = root_cfg.get(k), app_cfg.get(k)
        if rv is None:
            continue
        if k in ("exclude", "include", "lossy", "entry_points", "boundaries", "forbidden_imports"):
            left = list(rv or [])
            if k in ("exclude", "include"):
                left = [_rewrite_glob(x, app_root) if isinstance(x, str) else x for x in left]
            right = list(av or [])
            if k in ("boundaries", "forbidden_imports"):
                seen, merged = set(), []
                for item in left + right:
                    key = json_key(item)
                    if key not in seen:
                        seen.add(key)
                        merged.append(item)
                out[k] = merged
            elif k == "entry_points":
                seen, merged = set(), []
                for item in left + right:
                    key = json_key(item)
                    if key not in seen:
                        seen.add(key)
                        merged.append(item)
                out[k] = merged
            else:
                out[k] = list(dict.fromkeys([*(x for x in left if isinstance(x, str)),
                                             *(x for x in right if isinstance(x, str))]))
        elif isinstance(rv, dict) or isinstance(av, dict):
            merged = dict(rv or {})
            for sk, sv in (av or {}).items():
                if isinstance(sv, list) and isinstance(merged.get(sk), list):
                    merged[sk] = list(dict.fromkeys([*merged[sk], *sv]))
                elif isinstance(sv, dict) and isinstance(merged.get(sk), dict):
                    merged[sk] = {**merged[sk], **sv}
                else:
                    merged[sk] = sv
            out[k] = merged
        elif av is None:
            out[k] = rv
    if root_cfg.get("file") and not out.get("file"):
        out["file"] = app_cfg.get("file") or root_cfg.get("file")
    out["_workspace_file"] = root_cfg.get("file")
    return out


def json_key(item) -> str:
    if isinstance(item, dict):
        return repr(sorted((k, json_key(v) if isinstance(v, (dict, list)) else v) for k, v in item.items()))
    if isinstance(item, list):
        return repr([json_key(x) for x in item])
    return repr(item)


def _apps(v: Any, fname: str) -> list[dict]:
    """apps as a list of {name, root, role, links} (or a mapping name -> {root, role, links}), validated: unique names,
    role backend / frontend, links naming backend apps. `root` may be relative, `../other-repo` or absolute.
    A frontend without `links` links to every backend."""
    if isinstance(v, dict):
        v = [dict(x or {}, name=k) if isinstance(x, dict) or x is None else x for k, x in v.items()]
    if not isinstance(v, list) or not v:
        raise ConfigError(f"{fname}: apps: expected a non-empty list of apps ({{name, root, role, links}})")
    apps, names = [], set()
    for i, a in enumerate(v):
        where = f"{fname}: apps[{i}]"
        if not isinstance(a, dict):
            raise ConfigError(f"{where}: expected a mapping with keys {', '.join(APP_KEYS)}")
        bad = sorted(set(a) - set(APP_KEYS))
        if bad:
            raise ConfigError(f"{where}: unknown key {bad[0]!r} (keys: {', '.join(APP_KEYS)})")
        name = a.get("name")
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][\w.-]*", name or ""):
            raise ConfigError(f"{where}.name: expected a name of letters, digits, '.', '-' or '_', got {name!r}")
        if name in names:
            raise ConfigError(f"{where}.name: {name!r} is used by two apps")
        names.add(name)
        root = norm_app_root(a.get("root") if a.get("root") is not None else name, f"{where}.root")
        role = a.get("role", "backend")
        if role not in APP_ROLES:
            raise ConfigError(f"{where}.role: expected backend or frontend, got {role!r}")
        links = _strings(a["links"], f"{where}.links") if a.get("links") is not None else None
        if links is not None and role != "frontend":
            raise ConfigError(f"{where}.links: only a frontend app links to backends")
        apps.append({"name": name, "root": root, "role": role, **({"links": links} if links is not None else {})})
    backends = {a["name"] for a in apps if a["role"] == "backend"}
    for i, a in enumerate(apps):
        for n in a.get("links") or []:
            if n not in backends:
                raise ConfigError(f"{fname}: apps[{i}].links: {n!r} is not a backend app"
                                  + (f" (backends: {', '.join(sorted(backends))})" if backends else ""))
    return apps


def app_pairs(apps: list[dict]) -> list[tuple[dict, dict]]:
    """(frontend, backend) link pairs in config order."""
    by = {a["name"]: a for a in apps}
    backends = [a for a in apps if a["role"] == "backend"]
    out = []
    for a in apps:
        if a["role"] == "frontend":
            out += [(a, by[n]) for n in a["links"]] if "links" in a else [(a, b) for b in backends]
    return out


def _go_scip(v, where: str):
    """`go.scip`: on (default) or off / false. Off keeps the tree-sitter heuristic layer."""
    if v is False or (isinstance(v, str) and v.strip().lower() in ("off", "none", "0", "false")):
        return "off"
    if v is True or (isinstance(v, str) and v.strip().lower() in ("on", "1", "true", "auto")):
        return "on"
    raise ConfigError(f"{where}: expected on or off, got {v!r}")


def rust_targets(v, where: str) -> str:
    """`rust.targets`: extra rust-analyzer runs per target (#56). `auto` (default), `off` / false, or a list of
    platforms / target triples; returned in the CG_RUST_TARGETS form."""
    if v is False or (isinstance(v, str) and v.strip().lower() in ("off", "none", "0", "false")):
        return "off"
    if isinstance(v, str) and v.strip().lower() == "auto":
        return "auto"
    items = [v] if isinstance(v, str) else v
    if not isinstance(items, list) or not items or not all(isinstance(x, str) and x.strip() for x in items):
        raise ConfigError(f"{where}: expected auto, off or a list of platforms / target triples, got {v!r}")
    return ",".join(x.strip() for x in items)


def load(root: str | Path) -> dict:
    """{"file": ".cg.yaml", "python": {...}, "exclude": [...], ..., "ignored_keys": [...]} or {} without a config
    file. Raises ConfigError for a file cg cannot use. `.cg.yaml` / `.cg.yml` win over `.codegraph.toml`; when both
    exist, `lossy` lists concatenate so `cg roundtrip` sees names from either file (#88)."""
    root = Path(root)
    p = find(root)
    cfg = load_file(p) if p is not None else {}
    toml = root / ".codegraph.toml"
    if toml.is_file() and (p is None or p.name != ".codegraph.toml"):
        extra = load_file(toml)
        names = list(dict.fromkeys((cfg.get("lossy") or []) + (extra.get("lossy") or [])))
        if names:
            if not cfg:
                cfg = extra
            else:
                cfg["lossy"] = names
        elif not cfg:
            cfg = extra
    return cfg


def load_file(p: str | Path) -> dict:
    p = Path(p)
    try:
        text = p.read_text(encoding="utf-8")
    except OSError as ex:
        raise ConfigError(f"{p}: cannot read ({ex.strerror})") from None
    if p.suffix == ".toml":
        import tomllib
        try:
            data = tomllib.loads(text)
        except tomllib.TOMLDecodeError as ex:
            raise ConfigError(f"{p.name}: not valid TOML ({ex})") from None
        return parse(data, p.name)
    import yaml
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as ex:
        raise ConfigError(f"{p.name}: not valid YAML ({str(ex).splitlines()[0]})") from None
    return parse(data, p.name)


def unknown_key_warnings(cfg: dict) -> list[str]:
    out = []
    for k in cfg.get("ignored_keys") or []:
        near = difflib.get_close_matches(k, sorted(KNOWN_KEYS), n=1)
        out.append(f"{cfg.get('file', '.cg.yaml')}: unknown top-level key {k!r} is ignored"
                   + (f" (did you mean {near[0]!r}?)" if near else f" (keys this cg reads: {', '.join(sorted(KNOWN_KEYS))})"))
    return out


def resolve_path(root: str | Path, rel: str) -> Path:
    return Path(root) / rel if rel else Path(root)


def graph_configs(st) -> list[tuple[str | None, dict, str | None]]:
    """(repo, config, root) recorded in a graph DB at index time: one entry for a single-repo graph, one per repo for a
    combined graph (read from the source DBs that still exist)."""
    try:
        m = st.meta()
    except Exception:  # noqa: BLE001
        return []
    if not m.get("repos"):
        return [(None, (m.get("stats") or {}).get("config") or {}, m.get("root"))]
    out = []
    for r in m["repos"]:
        src = (m.get("sources") or {}).get(r)
        from .routes import _meta_of
        mm = _meta_of(src)
        out.append((r, (mm.get("stats") or {}).get("config") or {}, mm.get("root")))
    return out


def configured_plans_dir(st) -> Path | None:
    """plans.dir of the .cg.yaml recorded in the graph (first repo that sets it), resolved against its root."""
    for _, cfg, root in graph_configs(st):
        d = (cfg.get("plans") or {}).get("dir")
        if d is not None and root:
            return resolve_path(root, d)
    return None


# ------------------------------------------------------------------------------------------- cg config show
def effective(root: str | Path, python_roots: list[str] | None = None, gates: str | None = None,
              auth_pattern: str | None = None, plans_dir: str | None = None, presets_file: str | None = None,
              include_generated: bool = False) -> dict:
    """Effective configuration of `root` without indexing it: every value with its source (`detected`, `built-in`,
    `preset <name>`, the config file name, `flag --x`). Raises ConfigError for an invalid config file."""
    from . import presets as PR
    from .core.plugin import Project
    from .indexer import setup
    root = Path(root).resolve()
    project = Project(root=root, name=root.name)
    project.options["config"] = cfg = load(root)
    fname = cfg.get("file", ".cg.yaml")
    plan = setup(project)
    rows: list[dict] = []

    def row(key, value, source):
        rows.append({"key": key, "value": value, "source": source})

    row("config file", fname if cfg else None, "found at the indexed root" if cfg else "none (optional)")
    row("languages", plan["languages"], "detected")
    for f, how in plan["frameworks"].items():
        row("frameworks", f, f"{fname} frameworks.add" if how == ".cg.yaml" else "detected")
    for f in plan["removed"]:
        row("frameworks", f"{f} (removed)", f"{fname} frameworks.remove")
    row("presets", plan["presets"], "built-in (cg_code_graph/presets), picked by detection")
    if python_roots:
        row("python.source_roots", [norm_root(r, "--python-root") for r in python_roots], "flag --python-root")
    elif (cfg.get("python") or {}).get("source_roots"):
        row("python.source_roots", cfg["python"]["source_roots"], f"{fname} python.source_roots")
    elif "python" in plan["languages"]:
        row("python.source_roots", "detected at index time (cg coverage lists them)", "detected")
    row("exclude", cfg.get("exclude") or [], f"{fname} exclude" if cfg.get("exclude") else "none")
    sd = cfg.get("skip_dirs") or {}
    for p in ["common", *[x for x in plan["presets"] if x != "common"]]:
        names = PR.values(p, "skip_dirs", default=None)
        if names:
            row("skip_dirs", sorted(n for n in names if n not in sd.get("keep", [])), f"preset {p}")
        sp = PR.values(p, "skip_paths", default=None)
        if sp:
            row("skip_paths", sorted(n for n in sp if n not in sd.get("keep", [])), f"preset {p} (root-relative)")
    if cfg.get("include"):
        row("include", cfg["include"], f"{fname} include")
    else:
        row("include", [], "none")
    row("skip_dirs (coverage scan)", sorted(PR.values("common", "scan_skip_dirs", default=[])), "preset common")
    if sd.get("add"):
        row("skip_dirs", sd["add"], f"{fname} skip_dirs.add")
    if sd.get("keep"):
        row("skip_dirs kept", sd["keep"], f"{fname} skip_dirs.keep")
    gc = cfg.get("generated") or {}
    row("generated (build dirs)", sorted(PR.values("common", "generated", "build_dirs", default={}) or {}), "preset common")
    row("generated (file names)", sorted(PR.values("common", "generated", "files", default={}) or {}), "preset common")
    row("generated (detected)", ".gitattributes linguist-generated / linguist-vendored, generator header banners, "
        "Capacitor / Cordova copy targets, .openapi-generator/FILES", "built-in")
    for k in ("paths", "vendored", "keep"):
        if gc.get(k):
            row(f"generated.{k}", gc[k], f"{fname} generated.{k}")
    if include_generated:
        row("generated.include", True, "flag --include-generated")
    else:
        row("generated.include", bool(gc.get("include")), f"{fname} generated.include" if "include" in gc else "built-in (excluded, listed by cg coverage)")
    pc = cfg.get("platforms") or {}
    if pc.get("targets"):
        row("platforms.targets", pc["targets"], f"{fname} platforms.targets")
    else:
        row("platforms.targets", "detected at index time: Flutter platform folders, Expo app.json, React Native, "
            "Electron / Tauri, else the desktop targets plus those the conditions name (cg platforms)", "built-in")
    if pc.get("compile_commands"):
        row("platforms.compile_commands", [f"{t}: {p}" for t, p in pc["compile_commands"].items()],
            f"{fname} platforms.compile_commands")
    if pc.get("jvm"):
        row("platforms.jvm", pc["jvm"], f"{fname} platforms.jvm")
    for key in ("swift_index_stores", "kotlin_scip", "c_scip"):
        if pc.get(key):
            row(f"platforms.{key}", [f"{t}: {p}" for t, p in pc[key].items()], f"{fname} platforms.{key}")
    if pc.get("processes"):
        row("platforms.processes", [f"{g}: {r}" for g, r in pc["processes"].items()], f"{fname} platforms.processes")
    if pc.get("paths"):
        row("platforms.paths", [f"{g}: {', '.join(ts)}" for g, ts in pc["paths"].items()], f"{fname} platforms.paths")
    for k, what in (("file_suffixes", "React Native .ios / .android / .native / .web files"),
                    ("path_conventions", "C / C++ win/ unix/ posix/ darwin/ directories and _win / _unix file names"),
                    ("cmake_membership", "C / C++ files CMake lists only under platform conditions")):
        row(f"platforms.{k}", pc.get(k, True), f"{fname} platforms.{k}" if k in pc else f"built-in ({what})")
    from .entry_points import conventions as entry_conventions, labels as entry_labels
    conv = entry_conventions(applied=plan["presets"], cfg=cfg)
    if conv:
        for c, lab in zip(conv, entry_labels(conv)):
            row("entry_points", lab, c["source"])
    else:
        row("entry_points", [], "none")
    row("auth.token_pattern", PR.values("common", "auth", "token_pattern"), "preset common")
    for section in ("auth", "secret"):
        for key in ("guards", "not_auth", "session_only") if section == "auth" else ("guards",):
            for p in plan["presets"]:
                g = PR.values(p, section, key, default=None)
                if g:
                    row(f"{section}.{key}", [x["name"] if isinstance(x, dict) else x for x in g], f"preset {p}")
        if (cfg.get(section) or {}).get("extra_patterns"):
            row(f"{section}.extra_patterns", cfg[section]["extra_patterns"], f"{fname} {section}.extra_patterns")
    if auth_pattern:
        row("auth.extra_patterns", [auth_pattern], "flag --auth-pattern")
    row("secret.token_pattern", PR.values("common", "secret", "token_pattern"), "preset common")
    if gates:
        row("gates", gates, "flag --gates")
    else:
        row("gates", cfg.get("gates"), f"{fname} gates" if cfg.get("gates") else "none")
    if cfg.get("lossy"):
        row("lossy", cfg["lossy"], f"{fname} lossy")
    pl = cfg.get("plans") or {}
    if plans_dir:
        row("plans.dir", plans_dir, "flag --plans-dir")
    else:
        row("plans.dir", pl.get("dir", "plans/ in the project root"), f"{fname} plans.dir" if "dir" in pl else "built-in")
    row("plans.text_mention_dirs", pl.get("text_mention_dirs") or PR.values("laravel", "plans", "text_mention_dirs"),
        f"{fname} plans.text_mention_dirs" if pl.get("text_mention_dirs") else "preset laravel")
    row("plans.short_prefixes", PR.values("laravel", "plans", "short_prefixes"), "preset laravel")
    if presets_file:
        row("viz.presets", presets_file, "flag --presets")
    elif (cfg.get("viz") or {}).get("presets"):
        row("viz.presets", [p["id"] for p in cfg["viz"]["presets"]], f"{fname} viz.presets")
    row("viz.presets (starters)", "derived from the graph at index time (cg starters)", "built-in")
    for key in ("boundaries", "forbidden_imports"):
        rules = cfg.get(key) or []
        row(key, [f"{r['from']} -> {r['forbid']}" for r in rules],
            f"{fname} {key}" if rules else "none")
    dp = (cfg.get("diff_impact") or {}).get("deep_paths")
    row("diff_impact.deep_paths", dp or [], f"{fname} diff_impact.deep_paths" if dp
        else "none (cg diff-impact walks --depth hops, default 1)")
    sb = (cfg.get("diff_impact") or {}).get("siblings")
    row("diff_impact.siblings", bool(sb), f"{fname} diff_impact.siblings" if sb is not None
        else "false (--siblings adds the section)")
    from .dbalias import aliases as _aliases
    for name, path in _aliases(root, cfg).items():
        row(f"dbs.{name}", ("default_db, " if cfg.get("default_db") == name else "")
            + f"{'exists' if os.path.isfile(path) else 'missing'}: {path}", f"{fname} dbs")
    if cfg.get("apps"):
        for a in cfg["apps"]:
            row("apps", f"{a['name']}: {a['root'] or '.'} ({a['role']})", f"{fname} apps")
        for f, b in app_pairs(cfg["apps"]):
            row("apps (link pairs)", f"{f['name']} -> {b['name']}",
                f"{fname} apps[{f['name']}].links" if "links" in f else "built-in (a frontend links to every backend)")
    else:
        row("apps", "none: the root is indexed as one project", "none")
    if cfg.get("ignored_keys"):
        row("ignored keys", cfg["ignored_keys"], f"{fname} (not read by this cg version)")
    return {"root": str(root), "config": cfg, "rows": rows, "warnings": unknown_key_warnings(cfg)}


def render_effective(eff: dict) -> str:
    out = [f"effective configuration of {Path(eff['root']).name}"]
    w = max(len(r["key"]) for r in eff["rows"])
    for r in eff["rows"]:
        v = r["value"]
        if isinstance(v, list):
            v = ", ".join(map(str, v)) if v else "(none)"
        v = "(none)" if v is None else str(v)
        if len(v) > 100:
            v = v[:97] + "..."
        out.append(f"  {r['key']:<{w}}  {v}   [{r['source']}]")
    out += [f"warning: {x}" for x in eff["warnings"]]
    return "\n".join(out)
