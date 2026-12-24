"""Client-side sources, sinks, and source-to-sink paths (#127 d).

Scans rebuilt (or minified) JS / TS / Vue for DOM XSS, open redirect, and
tainted fetch. Each path is labelled exact / resolved / heuristic with file:line
evidence. Sanitised assignments (DOMPurify, textContent) are negative cases.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

SCAN_EXT = {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts", ".vue"}
def _skip_dirs():
    from .presets import skip_dirs
    return skip_dirs("common") | skip_dirs("typescript")

# (kind, regex) — kind is stored on the node
SOURCE_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("location.hash", re.compile(r"\blocation\.hash\b")),
    ("location.search", re.compile(r"\blocation\.search\b")),
    ("location.href", re.compile(r"\blocation\.href\b")),
    ("location", re.compile(r"\b(?:window\.)?location\b(?!\s*=)")),
    ("document.referrer", re.compile(r"\bdocument\.referrer\b")),
    ("postMessage", re.compile(r"\b(?:event|e|msg|message)\.data\b")),
    ("localStorage", re.compile(r"\blocalStorage\.getItem\s*\(")),
    ("sessionStorage", re.compile(r"\bsessionStorage\.getItem\s*\(")),
    ("document.cookie", re.compile(r"\bdocument\.cookie\b")),
    ("form.value", re.compile(r"""(?:getElementById|querySelector)\([^)]*\)\.value|\.value\b""")),
    ("URLSearchParams", re.compile(r"\b(?:URLSearchParams|urlSearchParams)\b|\.get\s*\(\s*['\"][^'\"]+['\"]\s*\)")),
]

SINK_PATTERNS: list[tuple[str, str, re.Pattern]] = [
    # kind, category, regex
    ("innerHTML", "dom-xss", re.compile(r"\.innerHTML\s*=")),
    ("outerHTML", "dom-xss", re.compile(r"\.outerHTML\s*=")),
    ("insertAdjacentHTML", "dom-xss", re.compile(r"\.insertAdjacentHTML\s*\(")),
    ("document.write", "dom-xss", re.compile(r"\bdocument\.write(?:ln)?\s*\(")),
    ("eval", "dom-xss", re.compile(r"(?<![\w.])eval\s*\(")),
    ("new Function", "dom-xss", re.compile(r"\bnew\s+Function\s*\(")),
    ("setTimeout", "dom-xss", re.compile(r"\bsetTimeout\s*\(\s*[^,\n)]+")),
    ("setInterval", "dom-xss", re.compile(r"\bsetInterval\s*\(\s*[^,\n)]+")),
    ("location.assign", "open-redirect", re.compile(r"\blocation(?:\.href)?\s*=")),
    ("location.replace", "open-redirect", re.compile(r"\blocation\.replace\s*\(")),
    ("window.open", "open-redirect", re.compile(r"\bwindow\.open\s*\(")),
    ("fetch", "tainted-fetch", re.compile(r"(?<![\w.])fetch\s*\(")),
    ("xhr", "tainted-fetch", re.compile(r"\.open\s*\(\s*['\"](?:GET|POST|PUT|PATCH|DELETE|HEAD)['\"]", re.I)),
]

SANITIZER = re.compile(
    r"\b(?:DOMPurify\.sanitize|sanitizeHtml|escapeHtml|encodeURIComponent|textContent)\b")
SAFE_SINK = re.compile(r"\.textContent\s*=|\.innerText\s*=")
STRING_TIMER = re.compile(r"\bset(?:Timeout|Interval)\s*\(\s*['\"]")
LITERAL_URL = re.compile(r"""(?:fetch|open)\s*\(\s*(['"`])[^'"`]*\1\s*\)""")
LITERAL_NAV = re.compile(
    r"""(?:location(?:\.href)?\s*=\s*(['"])[^'"]*\1|location\.replace\s*\(\s*(['"])[^'"]*\2|window\.open\s*\(\s*(['"])[^'"]*\3)""")

ASSIGN = re.compile(
    r"(?:(?:const|let|var)\s+)?([A-Za-z_$][\w$]*)\s*=\s*([^;]+)")


def _line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def _iter_files(root: Path):
    root = Path(root)
    if root.is_file():
        yield root
        return
    for p in sorted(root.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in SCAN_EXT:
            continue
        skip = _skip_dirs()
        if any(part in skip for part in p.parts):
            continue
        yield p


def _rel(root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def scan_text(text: str, rel: str) -> dict:
    sources, sinks = [], []
    seen_src, seen_sink = set(), set()
    for kind, rx in SOURCE_PATTERNS:
        for m in rx.finditer(text):
            line = _line_of(text, m.start())
            key = (kind, line, m.start())
            if key in seen_src:
                continue
            # location / location.href on the left of `=` is a sink, not a source
            if kind in ("location.href", "location"):
                line_txt = text.splitlines()[_line_of(text, m.start()) - 1]
                if _LOCATION_ASSIGN.search(line_txt) and not re.search(
                        r"=\s*[^;]*\blocation\b", line_txt):
                    continue
            seen_src.add(key)
            sources.append({
                "id": f"client_source:{kind}@{rel}:{line}",
                "kind": kind, "file": rel, "line": line,
                "snippet": text.splitlines()[line - 1].strip()[:160] if line <= text.count("\n") + 1 else "",
            })
    for kind, category, rx in SINK_PATTERNS:
        for m in rx.finditer(text):
            line = _line_of(text, m.start())
            line_txt = text.splitlines()[line - 1] if line <= text.count("\n") + 1 else ""
            if SAFE_SINK.search(line_txt):
                continue
            if kind in ("setTimeout", "setInterval"):
                # only a string argument, or a variable holding one, is a sink
                if not (STRING_TIMER.search(line_txt) or _line_tainted_timer(line_txt)):
                    continue
            key = (kind, line)
            if key in seen_sink:
                continue
            seen_sink.add(key)
            sinks.append({
                "id": f"client_sink:{kind}@{rel}:{line}",
                "kind": kind, "category": category, "file": rel, "line": line,
                "snippet": line_txt.strip()[:160],
            })
    flows = find_flows(text, rel, sources, sinks)
    return {"file": rel, "sources": sources, "sinks": sinks, "flows": flows}


def _line_tainted_timer(line: str) -> bool:
    m = re.search(r"set(?:Timeout|Interval)\s*\(\s*([A-Za-z_$][\w$]*)", line)
    if not m:
        return False
    return m.group(1) not in ("function", "async")


def _assignments(text: str) -> dict[str, list[tuple[int, str]]]:
    out: dict[str, list[tuple[int, str]]] = {}
    for i, line in enumerate(text.splitlines(), 1):
        for m in ASSIGN.finditer(line):
            name, rhs = m.group(1), m.group(2)
            if name in ("if", "for", "while", "return", "function"):
                continue
            out.setdefault(name, []).append((i, rhs))
    return out


_LOCATION_ASSIGN = re.compile(r"\b(?:window\.)?location(?:\.href)?\s*=")


def _source_kinds_in(expr: str) -> list[str]:
    hits = []
    stripped = _LOCATION_ASSIGN.sub(" ", expr)
    for kind, rx in SOURCE_PATTERNS:
        target = stripped if kind in ("location", "location.href") else expr
        if rx.search(target):
            hits.append(kind)
    return hits


_FUNC = re.compile(r"\bfunction\b|=>")


def _fn_range(lines: list[str], lineno: int) -> tuple[int, int]:
    """1-based inclusive line range of the function that contains `lineno`."""
    start = lineno
    while start > 1 and not _FUNC.search(lines[start - 1]):
        start -= 1
    end = start
    for i in range(start, len(lines)):
        if i + 1 > start and _FUNC.search(lines[i]):
            break
        end = i + 1
    return start, end


def find_flows(text: str, rel: str, sources: list[dict], sinks: list[dict]) -> list[dict]:
    assigns = _assignments(text)
    tainted_vars: dict[str, tuple[str, int, str]] = {}  # name -> (source kind, line, confidence)
    for name, rows in assigns.items():
        for line, rhs in rows:
            kinds = _source_kinds_in(rhs)
            if kinds:
                tainted_vars[name] = (kinds[0], line, "exact")
            else:
                for other, (sk, sl, _) in list(tainted_vars.items()):
                    if re.search(rf"\b{re.escape(other)}\b", rhs):
                        tainted_vars[name] = (sk, sl, "resolved")
                        break
    flows = []
    lines = text.splitlines()
    src_by_line = {}
    for s in sources:
        src_by_line.setdefault(s["line"], []).append(s)
    for sink in sinks:
        line_txt = lines[sink["line"] - 1] if sink["line"] <= len(lines) else ""
        if SANITIZER.search(line_txt):
            continue
        if sink["kind"] in ("fetch", "xhr") and LITERAL_URL.search(line_txt) and not _source_kinds_in(line_txt):
            # literal URL and no source on the line: not tainted unless a tainted var is the arg
            arg_vars = re.findall(r"\b([A-Za-z_$][\w$]*)\b", line_txt)
            if not any(v in tainted_vars for v in arg_vars):
                continue
        if sink["category"] == "open-redirect" and LITERAL_NAV.search(line_txt) and not _source_kinds_in(line_txt):
            arg_vars = re.findall(r"\b([A-Za-z_$][\w$]*)\b", line_txt)
            if not any(v in tainted_vars for v in arg_vars):
                continue
        kinds = _source_kinds_in(line_txt)
        confidence = None
        source = None
        if kinds:
            confidence = "exact"
            source = next((s for s in sources if s["kind"] == kinds[0] and s["line"] == sink["line"]), None)
            if source is None:
                source = next((s for s in sources if s["kind"] == kinds[0]), sources[0] if sources else None)
        else:
            vars_on_line = re.findall(r"\b([A-Za-z_$][\w$]*)\b", line_txt)
            for v in vars_on_line:
                if v in tainted_vars:
                    sk, sl, conf = tainted_vars[v]
                    confidence = "resolved" if conf == "exact" else conf
                    source = next((s for s in sources if s["kind"] == sk), None)
                    if source is None:
                        source = {"id": f"client_source:{sk}@{rel}:{sl}", "kind": sk, "file": rel, "line": sl}
                    break
        if source is None and sources:
            # heuristic only when the sink argument is a name we could not resolve
            if sink["kind"] in ("fetch", "xhr") and LITERAL_URL.search(line_txt):
                continue
            if sink["category"] == "open-redirect" and LITERAL_NAV.search(line_txt):
                continue
            if SANITIZER.search(line_txt):
                continue
            rhs = line_txt.split("=", 1)[-1] if "=" in line_txt else line_txt
            if re.search(r"['\"`]", rhs) and not re.search(r"\b[A-Za-z_$][\w$]*\b", re.sub(r"['\"`][^'\"`]*['\"`]", "", rhs)):
                continue
            names = [v for v in re.findall(r"\b([A-Za-z_$][\w$]*)\b", rhs)
                     if v not in ("document", "window", "location", "fetch", "eval", "Function",
                                  "setTimeout", "setInterval", "getElementById", "querySelector")]
            if not names:
                continue
            # same-function only: a source in another function is not a heuristic flow
            lo, hi = _fn_range(lines, sink["line"])
            same = [s for s in sources if lo <= s["line"] <= hi]
            if not same:
                continue
            source = min(same, key=lambda s: abs(s["line"] - sink["line"]))
            confidence = "heuristic"
        if source is None or confidence is None:
            continue
        flows.append({
            "category": sink["category"],
            "confidence": confidence,
            "source": source,
            "sink": sink,
            "file": rel,
            "evidence": f"{rel}:{source['line']} -> {rel}:{sink['line']}",
        })
    return flows


def scan_tree(root: str | Path) -> dict:
    root = Path(root)
    files = []
    sources, sinks, flows = [], [], []
    base = root if root.is_dir() else root.parent
    for path in _iter_files(root):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        rel = _rel(base, path)
        row = scan_text(text, rel)
        files.append(rel)
        sources.extend(row["sources"])
        sinks.extend(row["sinks"])
        flows.extend(row["flows"])
    return {"root": str(root), "files": files, "sources": sources, "sinks": sinks, "flows": flows}


def record_flows(db_path: str | Path, root: str | Path) -> dict:
    """Write client_source / client_sink nodes and FLOWS_TO edges into an existing graph."""
    from .core.store import GraphStore
    from .live_web import ensure_schema, upsert_edge, upsert_node

    report = scan_tree(root)
    st = GraphStore(db_path)
    ensure_schema(st)
    for s in report["sources"]:
        upsert_node(st, s["id"], "client_source", s["kind"], file=s["file"], line=s["line"],
                    lang="js", attrs={"source_kind": s["kind"]})
    for s in report["sinks"]:
        upsert_node(st, s["id"], "client_sink", s["kind"], file=s["file"], line=s["line"],
                    lang="js", attrs={"sink_kind": s["kind"], "category": s["category"]})
    for fl in report["flows"]:
        upsert_edge(st, fl["source"]["id"], fl["sink"]["id"], "FLOWS_TO",
                    file=fl["file"], line=fl["sink"]["line"], confidence=fl["confidence"],
                    attrs={"category": fl["category"]})
    st.set_meta(client_flows={"sources": len(report["sources"]), "sinks": len(report["sinks"]),
                              "flows": len(report["flows"])})
    st.db.commit()
    return report


def flows_from_store(st) -> dict:
    sources = [dict(r) for r in st.q(
        "SELECT id, name, file, line, attrs FROM nodes WHERE kind='client_source' ORDER BY file, line")]
    sinks = [dict(r) for r in st.q(
        "SELECT id, name, file, line, attrs FROM nodes WHERE kind='client_sink' ORDER BY file, line")]
    flows = []
    for e in st.q("SELECT src, dst, file, line, confidence, attrs FROM edges WHERE kind='FLOWS_TO'"):
        attrs = json.loads(e["attrs"] or "{}")
        src = next((s for s in sources if s["id"] == e["src"]), {"id": e["src"]})
        dst = next((s for s in sinks if s["id"] == e["dst"]), {"id": e["dst"]})
        flows.append({
            "category": attrs.get("category"),
            "confidence": e["confidence"],
            "source": src, "sink": dst,
            "file": e["file"],
            "evidence": f"{e['file']}:{src.get('line')} -> {e['file']}:{e['line']}",
        })
    return {"sources": sources, "sinks": sinks, "flows": flows}


def client_flows(st, category: str | None = None, scan_root: str | None = None) -> dict:
    data = flows_from_store(st)
    if not data["flows"] and scan_root:
        data = scan_tree(scan_root)
    if category and category != "all":
        data = dict(data)
        data["flows"] = [f for f in data["flows"] if f.get("category") == category]
    data["counts"] = {
        "sources": len(data["sources"]), "sinks": len(data["sinks"]), "flows": len(data["flows"]),
        "dom-xss": sum(1 for f in data["flows"] if f.get("category") == "dom-xss"),
        "open-redirect": sum(1 for f in data["flows"] if f.get("category") == "open-redirect"),
        "tainted-fetch": sum(1 for f in data["flows"] if f.get("category") == "tainted-fetch"),
    }
    return data


def render_flows(data: dict, max_items: int = 60) -> str:
    c = data.get("counts") or {}
    lines = [
        f"client flows: {c.get('flows', 0)}  "
        f"(dom-xss {c.get('dom-xss', 0)}, open-redirect {c.get('open-redirect', 0)}, "
        f"tainted-fetch {c.get('tainted-fetch', 0)}; "
        f"{c.get('sources', 0)} sources, {c.get('sinks', 0)} sinks)",
    ]
    for fl in (data.get("flows") or [])[:max_items]:
        src, sink = fl.get("source") or {}, fl.get("sink") or {}
        lines.append(
            f"  [{fl.get('confidence')}] {fl.get('category')}  "
            f"{src.get('kind') or src.get('name')} @ {src.get('file')}:{src.get('line')}  ->  "
            f"{sink.get('kind') or sink.get('name')} @ {sink.get('file')}:{sink.get('line')}")
    extra = len(data.get("flows") or []) - max_items
    if extra > 0:
        lines.append(f"  … +{extra} more")
    if not data.get("flows"):
        lines.append("  (no source-to-sink path)")
    return "\n".join(lines)
