"""Settings and feature flags read or written through project accessors by string key (PHP and TS/JS).

An accessor is a project function or method whose string parameter is used as a key into a settings store, e.g.
`shopFlag($shop, 'x')`, `setting('x')`, `flags.isOn('x')`. Accessors are detected automatically, and `.cg.yaml`
`settings.accessors` can add or override them ({name, key_arg, kind: read|write, namespace}). Each call with a literal
key gets a READS_SETTING / WRITES_SETTING edge to a `setting:<namespace.>key` node. Literal keys written into the
backing column (`update(['options->k' => v])`, `['options' => ['k' => v]]`) and FormRequest rule keys
(`'options.k' => ...`) on code that writes that column get WRITES_SETTING edges too.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import presets
SKIP_DIRS = set(presets.skip_dirs("common", "scan_skip_dirs")) | {"storage"}
PHP_EXT = {".php"}
TS_EXT = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".vue"}

_PHP_FUNC = re.compile(r"\bfunction\s+(\w+)\s*\(([^)]*)\)[^{;]*\{", re.S)
_TS_FUNC = re.compile(
    r"(?:\bfunction\s+(\w+)\s*\(([^)]*)\)[^{]*\{)"
    r"|(?:\b(?:const|let|var)\s+(\w+)\s*=\s*(?:async\s*)?\(([^)]*)\)\s*(?::[^=]+)?=>\s*\{)"
    r"|(?:^\s*(?:(?:public|private|protected|static|async|readonly)\s+)*(\w+)\s*\(([^)]*)\)\s*(?::\s*[^{]+)?\{)",
    re.M)
_KEYISH = re.compile(r"^(key|name|flag|setting|option|slug|code|k)$|_(key|name|flag)$|(Key|Name|Flag)$")


def _files(root: Path, exts: set[str]):
    for p in root.rglob("*"):
        if p.suffix in exts and p.is_file() and SKIP_DIRS.isdisjoint(p.relative_to(root).parts):
            yield p


def _block(text: str, start: int) -> str:
    """Body from the `{` at start-1 to its matching `}` (strings ignored roughly)."""
    depth, i, n = 1, start, len(text)
    while i < n and depth:
        c = text[i]
        if c in "\"'`":
            q = c
            i += 1
            while i < n and text[i] != q:
                i += 2 if text[i] == "\\" else 1
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
        i += 1
    return text[start:i - 1]


def _params(sig: str, php: bool) -> list[str]:
    out = []
    for part in sig.split(","):
        part = part.strip()
        if not part:
            continue
        if php:
            m = re.search(r"\$(\w+)", part)
            out.append(m.group(1) if m else "")
        else:
            m = re.match(r"(?:\.\.\.)?([A-Za-z_$][\w$]*)", part)
            out.append(m.group(1) if m else "")
    return out


def _line(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def _php_key_use(body: str, p: str) -> str | None:
    v = r"\$" + re.escape(p) + r"\b"
    m = re.search(r"(\$\w+(?:->\w+)*)\s*\[\s*" + v + r"\s*\]", body)
    if m:
        return m.group(1)
    if re.search(r"\b(data_get|Arr::get|Arr::has|Arr::exists|data_set|Arr::set)\s*\([^;]*?,\s*(?:['\"][^'\"]*\.)?['\"]?\s*\.?\s*" + v, body):
        return "data_get"
    if re.search(r"->\s*(get|has|set|put|forget|active|inactive|value)\s*\(\s*" + v, body):
        return "store"
    if re.search(r"\bFeature::(active|inactive|value|for)\b", body) and re.search(v, body):
        return "feature"
    return None


def _ts_key_use(body: str, p: str) -> str | None:
    v = r"\b" + re.escape(p) + r"\b"
    if re.search(r"\[\s*" + v + r"\s*\]", body):
        return "map"
    if re.search(r"\.(get|has|set|delete)\s*\(\s*" + v, body):
        return "store"
    if re.search(r"\.(isEnabled|isOn|enabled|hasFeature|isActive|feature)\s*\(\s*" + v, body):
        return "feature"
    return None


def _config(root: Path) -> dict:
    try:
        from .config import load
        cfg = load(root) or {}
    except Exception:  # noqa: BLE001
        cfg = {}
    s = cfg.get("settings") or {}
    gates = cfg.get("gates")
    extra = []
    if isinstance(gates, str):
        gp = root / gates
        try:
            import yaml
            g = yaml.safe_load(gp.read_text()) or {}
            extra = g.get("setting_accessors") or []
        except Exception:  # noqa: BLE001
            extra = []
    return {"accessors": list(s.get("accessors") or []) + list(extra), "exclude": list(s.get("exclude") or [])}


def _split_args(s: str) -> list[str]:
    out, depth, cur, q = [], 0, "", None
    for c in s:
        if q:
            cur += c
            if c == q:
                q = None
            continue
        if c in "'\"`":
            q = c
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        if c == "," and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += c
    if cur.strip():
        out.append(cur)
    return out


_LIT = re.compile(r"""^\s*(['"])([A-Za-z0-9_.:\-]+)\1\s*$""")


def _literal(a: str) -> str | None:
    m = _LIT.match(a)
    return m.group(2) if m else None


def analyze(root: Path) -> dict:
    """{accessors: {name: {...}}, calls: [...], writes: [...]} from the sources under root."""
    cfg = _config(root)
    accessors: dict[str, dict] = {}
    texts: dict[str, tuple[str, bool]] = {}
    for p in _files(root, PHP_EXT | TS_EXT):
        try:
            t = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        rel = p.relative_to(root).as_posix()
        php = p.suffix == ".php"
        texts[rel] = (t, php)
        rx = _PHP_FUNC if php else _TS_FUNC
        for m in rx.finditer(t):
            groups = [g for g in m.groups()]
            if php:
                name, sig = groups[0], groups[1]
            else:
                pairs = [(groups[0], groups[1]), (groups[2], groups[3]), (groups[4], groups[5])]
                name, sig = next(((a, b) for a, b in pairs if a), (None, None))
            if not name or name in ("if", "for", "while", "switch", "catch", "function"):
                continue
            body = _block(t, m.end())
            params = _params(sig or "", php)
            for i, prm in enumerate(params):
                if not prm:
                    continue
                use = _php_key_use(body, prm) if php else _ts_key_use(body, prm)
                if not use:
                    continue
                if not _KEYISH.search(prm) and use not in ("feature",):
                    continue
                kind = "write" if re.search(r"(^|[a-z_])(set|save|update|write|put|store|enable|disable)", name, re.I) else "read"
                col = None
                if php and use and use.startswith("$"):
                    cm = re.search(r"->(\w+)\b", use)
                    if not cm:
                        am = re.search(re.escape(use) + r"\s*=\s*[^;]*?->(\w+)\b", body)
                        cm = am
                    if cm:
                        col = cm.group(1)
                accessors.setdefault(name, {"name": name, "key_arg": i, "kind": kind, "namespace": None,
                                           "detected": True, "store": col, "file": rel, "line": _line(t, m.start()),
                                           "lang": "php" if php else "ts"})
                break
    # presets
    for nm, kind, ns in (("getSetting", "read", None), ("setSetting", "write", None)):
        accessors.setdefault(nm, {"name": nm, "key_arg": 0, "kind": kind, "namespace": ns, "detected": False, "preset": True})
    for nm in ("Feature::active", "Feature::inactive", "Feature::value"):
        accessors.setdefault(nm, {"name": nm, "key_arg": 0, "kind": "read", "namespace": "feature", "detected": False,
                                  "preset": True})
    for a in cfg["accessors"]:
        if isinstance(a, str):
            a = {"name": a}
        if not isinstance(a, dict) or not a.get("name"):
            continue
        accessors[a["name"]] = {"name": a["name"], "key_arg": int(a.get("key_arg", 0)), "kind": a.get("kind") or "read",
                                "namespace": a.get("namespace"), "detected": False, "store": a.get("store")}
    for x in cfg["exclude"]:
        accessors.pop(str(x), None)

    calls = []
    for rel, (t, php) in texts.items():
        for aname, acc in accessors.items():
            short = aname.split("::")[-1]
            if short not in t:
                continue
            if "::" in aname:
                pat = re.escape(aname).replace("::", r"\s*::\s*") + r"\s*\("
            else:
                pat = r"(?<!function )\b" + re.escape(short) + r"\s*\("
            for m in re.finditer(pat, t):
                # skip the declaration itself
                before = t[max(0, m.start() - 12):m.start()]
                if re.search(r"function\s+$", before):
                    continue
                args = _split_args(_block_paren(t, m.end()))
                ki = acc["key_arg"]
                if ki >= len(args):
                    continue
                key = _literal(args[ki])
                if key is None:
                    calls.append({"accessor": aname, "file": rel, "line": _line(t, m.start()), "dynamic": True})
                    continue
                dflt = None
                if ki + 1 < len(args):
                    d = args[ki + 1].strip()
                    if re.fullmatch(r"true|false|null|-?\d+(\.\d+)?|'[^']*'|\"[^\"]*\"", d):
                        dflt = d.strip("'\"")
                calls.append({"accessor": aname, "key": key, "file": rel, "line": _line(t, m.start()), "default": dflt,
                              "kind": acc["kind"], "namespace": acc.get("namespace"), "php": php})
    return {"accessors": accessors, "calls": calls, "texts": texts}


def _block_paren(text: str, start: int) -> str:
    depth, i, n, q = 1, start, len(text), None
    while i < n and depth:
        c = text[i]
        if q:
            if c == q:
                q = None
        elif c in "'\"`":
            q = c
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
        i += 1
    return text[start:i - 1]


def apply(project, builder) -> dict | None:
    root = Path(project.root)
    try:
        res = analyze(root)
    except Exception as ex:  # noqa: BLE001
        return {"status": "skipped", "reason": f"{type(ex).__name__}: {ex}"}
    accessors = res["accessors"]
    if not any(c.get("key") for c in res["calls"]) and not accessors:
        return None
    # enclosing symbol for a file + line
    by_file: dict[str, list] = {}
    for n in builder.nodes.values():
        if n.file and n.line and n.kind not in ("module", "file", "setting"):
            by_file.setdefault(n.file, []).append(n)

    def owner(rel: str, line: int) -> str | None:
        best = None
        for n in by_file.get(rel, []):
            end = n.end_line or n.line
            if n.line <= line <= end and n.kind in ("method", "function", "composable", "component", "closure", "test"):
                if best is None or n.line > best.line:
                    best = n
        if best:
            return best.id
        for cand in (f"module:{rel}", f"file:{rel}"):
            if builder.has(cand):
                return cand
        mods = [n.id for n in builder.nodes.values() if n.file == rel and n.kind in ("module", "file", "component", "page")]
        return mods[0] if mods else None

    def sid_of(key: str, ns: str | None, file: str, line: int, acc: dict) -> str:
        full = f"{ns}.{key}" if ns and not key.startswith(ns + ".") else key
        sid = builder.add_node("setting", full, name=full, fqn=full, lang=acc.get("lang"), module="settings",
                               file=acc.get("file") or file, line=acc.get("line") or line)
        node = builder.nodes[sid]
        accs = node.attrs.setdefault("accessors", [])
        if acc.get("name") and acc["name"] not in accs:
            accs.append(acc["name"])
        if acc.get("store"):
            node.attrs.setdefault("source", acc["store"])
        return sid

    stats = {"reads": 0, "writes": 0, "dynamic": 0}
    for c in res["calls"]:
        if c.get("dynamic"):
            stats["dynamic"] += 1
            continue
        src = owner(c["file"], c["line"])
        if not src:
            continue
        acc = accessors.get(c["accessor"]) or {}
        # a call inside the accessor itself is not a read of a key
        if acc.get("file") == c["file"] and src.split("::")[-1].split("#")[-1] == c["accessor"].split("::")[-1]:
            continue
        sid = sid_of(c["key"], c.get("namespace"), c["file"], c["line"], acc)
        write = c["kind"] == "write"
        builder.add_edge(src, sid, "WRITES_SETTING" if write else "READS_SETTING", c["file"], c["line"], "resolved",
                         via=c["accessor"], default=c.get("default"))
        stats["writes" if write else "reads"] += 1

    # wrappers: a function that returns an accessor call with the literal key is itself a reader (already recorded at
    # its own body, since the call sits in it). Nothing extra needed.

    # literal keys written into a backing column, and FormRequest rule keys
    stores = {a.get("store") for a in accessors.values() if a.get("store")}
    ns_of_store = {}
    for a in accessors.values():
        if a.get("store"):
            ns_of_store[a["store"]] = a.get("namespace")
    if stores:
        writers_of_col: dict[str, set] = {}
        for e in builder.edges.values():
            if e.kind == "WRITES_COLUMN":
                writers_of_col.setdefault(e.dst.split(":", 1)[-1].split(".")[-1], set()).add(e.src)
        for rel, (t, php) in res["texts"].items():
            if not php:
                continue
            for col in stores:
                for m in re.finditer(r"['\"]" + re.escape(col) + r"->([A-Za-z0-9_.\-]+)['\"]\s*=>", t):
                    src = owner(rel, _line(t, m.start()))
                    if src:
                        sid = sid_of(m.group(1), ns_of_store.get(col), rel, _line(t, m.start()), {"name": f"{col}->key"})
                        builder.add_edge(src, sid, "WRITES_SETTING", rel, _line(t, m.start()), "resolved", via=f"{col}->key")
                        stats["writes"] += 1
                for m in re.finditer(r"['\"]" + re.escape(col) + r"['\"]\s*=>\s*\[([^\]]*)\]", t):
                    for km in re.finditer(r"['\"]([A-Za-z0-9_.\-]+)['\"]\s*=>", m.group(1)):
                        ln = _line(t, m.start(1) + km.start())
                        src = owner(rel, ln)
                        if src:
                            sid = sid_of(km.group(1), ns_of_store.get(col), rel, ln, {"name": col})
                            builder.add_edge(src, sid, "WRITES_SETTING", rel, ln, "resolved", via=col)
                            stats["writes"] += 1
                # validation rules 'col.k' in a request class: the controller action that type-hints it writes
                for m in re.finditer(r"['\"]" + re.escape(col) + r"\.([A-Za-z0-9_\-]+)['\"]\s*=>", t):
                    ln = _line(t, m.start())
                    req_cls = None
                    cm = re.search(r"\bclass\s+(\w+)", t)
                    if cm:
                        req_cls = cm.group(1)
                    targets = set()
                    if req_cls:
                        for e in builder.edges.values():
                            if e.kind in ("REFERENCES_TYPE", "VALIDATED_BY") and req_cls in (e.dst, e.src):
                                targets.add(e.src if req_cls in e.dst else e.dst)
                    targets = {x for x in targets if x in {n.id for n in builder.nodes.values()}
                               and builder.nodes[x].kind in ("method", "function")}
                    if not targets:
                        targets = set(writers_of_col.get(col, ()))
                    if not targets:
                        own = owner(rel, ln)
                        targets = {own} if own else set()
                    for src in targets:
                        sid = sid_of(m.group(1), ns_of_store.get(col), rel, ln, {"name": f"{col} rules"})
                        builder.add_edge(src, sid, "WRITES_SETTING", rel, ln, "resolved",
                                         via=f"{req_cls} rules {col}.{m.group(1)}")
                        stats["writes"] += 1
    stats["accessors"] = sorted(accessors)
    stats["detected"] = sorted(k for k, a in accessors.items() if a.get("detected"))
    builder.setting_accessors = stats
    return stats
