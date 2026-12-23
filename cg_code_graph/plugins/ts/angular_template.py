"""Zero-dependency scanner for Angular templates (`.html` files and inline `template` strings).

Emits facts at the template's real lines: component tags (by selector), event bindings, reads
(`{{ }}` / `[prop]`), `@for` / `*ngFor` locals, and `routerLink` navigation sites.
"""
from __future__ import annotations

import re
from pathlib import Path

_TAG = re.compile(r"<!--.*?-->|</?([A-Za-z][\w:-]*)([^>]*)/?>", re.S)
_ATTR = re.compile(
    r"""(@[\w.]+|\([\w.]+\)|\[[\w.]+\]|\[\([\w.]+\)\]|[*#]?[\w.:-]+)"""
    r"""(?:\s*=\s*(?:"([^"]*)"|'([^']*)'))?"""
)
_INTERP = re.compile(r"\{\{(.*?)\}\}", re.S)
_IDENT = re.compile(r"[A-Za-z_]\w*")
_FOR = re.compile(r"@for\s*\(\s*([A-Za-z_]\w*)\s+of\s+", re.S)
_NGFOR = re.compile(r"(?:let|as)\s+([A-Za-z_]\w*)")
_CALL = re.compile(r"([A-Za-z_]\w*)\s*\(")
_SKIP_TAGS = {
    "ng-container", "ng-template", "ng-content", "router-outlet", "svg", "path", "g",
    "div", "span", "p", "a", "button", "input", "form", "ul", "ol", "li", "h1", "h2", "h3",
    "h4", "h5", "h6", "img", "section", "header", "footer", "nav", "main", "table", "thead",
    "tbody", "tr", "td", "th", "label", "select", "option", "textarea", "small", "strong",
    "em", "i", "b", "pre", "code", "br", "hr",
}
_BUILTINS = {
    "true", "false", "null", "undefined", "this", "let", "of", "as", "track", "$index",
    "$first", "$last", "$even", "$odd", "$count",
}


def _line_at(text: str, idx: int, base: int) -> int:
    return base + text.count("\n", 0, idx)


def _locals_from_for(text: str) -> set[str]:
    names = set(_FOR.findall(text))
    for m in re.finditer(r"\*ngFor\s*=\s*['\"]([^'\"]+)['\"]", text):
        names.update(_NGFOR.findall(m.group(1)))
    for m in re.finditer(r"@for\s*\(([^)]*)\)", text):
        head = m.group(1)
        names.update(re.findall(r"\b(?:let|as)\s+([A-Za-z_]\w*)", head))
        m2 = re.match(r"\s*([A-Za-z_]\w*)\s+of\s+", head)
        if m2:
            names.add(m2.group(1))
    return names


def _expr_idents(expr: str, locals_: set[str]) -> list[str]:
    out = []
    for m in _IDENT.finditer(expr or ""):
        name = m.group(0)
        if name in _BUILTINS or name in locals_:
            continue
        out.append(name)
    return out


def _router_link_path(value: str) -> str | None:
    if value is None:
        return None
    v = value.strip()
    if not v:
        return None
    if v[0] in "'\"" and v[-1] == v[0]:
        v = v[1:-1]
        return v if v.startswith("/") else None
    # ['/books', b.id], ['/article', article().slug], ['/profile', p.username, 'favorites']
    if v.startswith("["):
        inner = v[1:-1] if v.endswith("]") else v[1:]
        parts, buf, depth, quote = [], [], 0, None
        for ch in inner:
            if quote:
                buf.append(ch)
                if ch == quote:
                    quote = None
                continue
            if ch in "'\"":
                quote = ch
                buf.append(ch)
                continue
            if ch in "([{":
                depth += 1
                buf.append(ch)
                continue
            if ch in ")]}":
                depth = max(0, depth - 1)
                buf.append(ch)
                continue
            if ch == "," and depth == 0:
                parts.append("".join(buf).strip())
                buf = []
                continue
            buf.append(ch)
        if buf:
            parts.append("".join(buf).strip())
        segs = []
        for part in parts:
            if not part:
                continue
            if part[0] in "'\"" and part[-1] == part[0]:
                lit = part[1:-1].strip("/")
                if lit:
                    segs.append(lit)
                continue
            ids = [n for n in _IDENT.findall(part) if n not in ("true", "false")]
            if ids:
                segs.append("{" + ids[-1] + "}")
        if not segs:
            return None
        return "/" + "/".join(segs)
    if v.startswith("/"):
        return v.split("?")[0]
    return None


def scan_template(text: str, file: str, base_line: int = 1) -> dict:
    """Scan one template. `base_line` is 1 for a `.html` file, or the line of the inline string."""
    locals_ = _locals_from_for(text)
    tags, events, reads, nav = [], [], [], []
    # interpolations
    for m in _INTERP.finditer(text):
        line = _line_at(text, m.start(), base_line)
        for name in _expr_idents(m.group(1), locals_):
            reads.append({"name": name, "file": file, "line": line})
    # control-flow / structural directives already consumed locals; still scan remaining markup
    for m in _TAG.finditer(text):
        if m.group(0).startswith("<!--") or m.group(0).startswith("</"):
            continue
        tag, attrs = m.group(1), m.group(2) or ""
        line = _line_at(text, m.start(), base_line)
        if tag.lower() not in _SKIP_TAGS and not tag.lower().startswith("ng"):
            tags.append({"tag": tag, "file": file, "line": line})
        for am in _ATTR.finditer(attrs):
            raw, dq, sq = am.group(1), am.group(2), am.group(3)
            val = dq if dq is not None else sq
            aline = line  # attributes share the tag's start line; refine if the attr is later
            # better line: search attr in the tag text
            at = m.group(0).find(am.group(0))
            if at >= 0:
                aline = _line_at(text, m.start() + at, base_line)
            name = raw
            if name.startswith("(") and name.endswith(")"):
                ev = name[1:-1]
                calls = _CALL.findall(val or "")
                events.append({"event": ev, "expr": val, "calls": calls, "file": file, "line": aline})
                for ident in _expr_idents(val or "", locals_):
                    if ident not in calls:
                        reads.append({"name": ident, "file": file, "line": aline})
            elif name.startswith("[") and name.endswith("]"):
                prop = name[1:-1]
                if prop == "routerLink" or prop.endswith("routerLink"):
                    path = _router_link_path(val or "")
                    if path:
                        nav.append({"path": path, "file": file, "line": aline, "via": "link"})
                for ident in _expr_idents(val or "", locals_):
                    reads.append({"name": ident, "file": file, "line": aline})
            elif name in ("routerLink",) or name.endswith("routerLink"):
                path = _router_link_path(val or "")
                if path:
                    nav.append({"path": path, "file": file, "line": aline, "via": "link"})
            elif name.startswith("*"):
                for ident in _expr_idents(val or "", locals_):
                    reads.append({"name": ident, "file": file, "line": aline})
            elif val and ("{{" in val or name.startswith("bind-")):
                for ident in _expr_idents(val, locals_):
                    reads.append({"name": ident, "file": file, "line": aline})
    return {"tags": tags, "events": events, "reads": reads, "nav": nav, "locals": sorted(locals_)}


def scan_file(path: Path, rel: str) -> dict:
    text = path.read_text(encoding="utf-8", errors="replace")
    return scan_template(text, rel, 1)
