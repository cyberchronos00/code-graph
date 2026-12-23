"""Objective-C language plugin (heuristic).

Declarations use the same ids the bridge scanner already attached to stub receivers, so a
Java / Kotlin / Swift / ObjC handler keeps one node:

    class:objc:<Class>
    method:objc:<Class>.<selector>
    file:objc:<repo-relative path>

Calls are CALLS edges labelled heuristic. `[self helper]`, `[self.store save:]` and
`[Helper run:]` bind to a method of that class when the class is in the project. A unique
selector in the project is a fallback. `downstream` from a bridge receiver then continues
into the methods the native entry calls.
"""
from __future__ import annotations

import os
import re
import time
from collections import defaultdict
from pathlib import Path

from ...core.fsutil import keep_file
from ...core.model import HEURISTIC
from ...core.paths import rules as path_rules
from ...core.plugin import GraphBuilder, LanguagePlugin, Project

EXTS = (".m", ".mm")
IMPL_RE = re.compile(r"@implementation\s+(\w+)")
IFACE_RE = re.compile(r"@interface\s+(\w+)\s*(?:\([^)]*\))?\s*(?::\s*(\w+))?")
# `- (void)foo` / `+ (instancetype)shared` / `- (void)foo:(id)x bar:(id)y`
METH_RE = re.compile(
    r"^[ \t]*([-+])\s*\([^)]*\)\s*(\w+)((?:\s*:\s*\([^)]*\)\s*\w+)*)",
    re.M,
)
# RCT_EXPORT_METHOD(createEvent:(NSString *)name ...) / RCT_REMAP_METHOD(jsName, native:(...))
RCT_METH_RE = re.compile(
    r"RCT_(?:EXPORT|REMAP)_METHOD\s*\(\s*(?:\w+\s*,\s*)?(\w+)",
)
# `[self foo]`, `[self.store save:x]`, `[Helper run:]`, `[obj doThing:a with:b]`
MSG_RE = re.compile(
    r"\[\s*(self(?:\.\w+)?|super|[A-Za-z_]\w*)\s+(\w+)(?::|\s*\])"
)
SKIP_SEL = {
    "alloc", "init", "new", "copy", "mutableCopy", "class", "self", "retain", "release",
    "autorelease", "dealloc", "description", "hash", "isEqual", "respondsToSelector",
    "performSelector", "valueForKey", "setValue", "objectForKey", "addObject",
}


def source_files(root: Path, project=None) -> list[str]:
    rules = path_rules(project, "objc")
    out = []
    for dp, dn, fn in os.walk(root):
        rd = os.path.relpath(dp, root).replace(os.sep, "/")
        rd = "" if rd == "." else rd
        dn[:] = sorted(rules.prune(rd, dn, dot=True))
        for f in sorted(fn):
            if f.endswith(EXTS):
                rel = f"{rd}/{f}" if rd else f
                if keep_file(os.path.join(dp, f)) and not rules.excluded(rel):
                    out.append(rel)
    return out


def _strip(src: str) -> str:
    """Blank comments; keep strings and newlines so line numbers stay."""
    out = []
    i, n = 0, len(src)
    while i < n:
        if src.startswith("//", i):
            j = src.find("\n", i)
            if j < 0:
                out.append(" " * (n - i))
                break
            out.append(" " * (j - i))
            i = j
            continue
        if src.startswith("/*", i):
            j = src.find("*/", i + 2)
            chunk = src[i:] if j < 0 else src[i:j + 2]
            out.append(re.sub(r"[^\n]", " ", chunk))
            i = n if j < 0 else j + 2
            continue
        if src[i] in "\"'":
            q = src[i]
            j = i + 1
            while j < n and src[j] != q:
                j += 2 if src[j] == "\\" else 1
            out.append(src[i:min(j + 1, n)])
            i = min(j + 1, n)
            continue
        out.append(src[i])
        i += 1
    return "".join(out)


def _line_of(src: str, pos: int) -> int:
    return src.count("\n", 0, pos) + 1


def _match_brace(code: str, open_pos: int) -> int:
    depth = 0
    for j in range(open_pos, len(code)):
        c = code[j]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return j
    return len(code)


class ObjcPlugin(LanguagePlugin):
    name = "objc"

    def detect(self, project: Project) -> bool:
        self._files = source_files(project.root, project)
        return bool(self._files)

    def index(self, project: Project, builder: GraphBuilder, frameworks) -> dict:
        t0 = time.time()
        files = getattr(self, "_files", None)
        if files is None:
            files = source_files(project.root, project)
        methods: dict[str, list[tuple[str, str]]] = defaultdict(list)   # selector -> [(class, node id)]
        by_class: dict[str, dict[str, str]] = defaultdict(dict)         # class -> selector -> node id
        supers: dict[str, str] = {}
        bodies: list[tuple[str, str, str, int, int, str]] = []          # nid, cls, sel, lo, hi, file
        n_decl = 0
        for rel in files:
            try:
                raw = (project.root / rel).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            code = _strip(raw)
            builder.add_node("file", f"objc:{rel}", name=rel, file=rel, lang="objc")
            for m in IFACE_RE.finditer(code):
                if m.group(2):
                    supers.setdefault(m.group(1), m.group(2))
            impls = list(IMPL_RE.finditer(code))
            if not impls:
                continue
            for i, im in enumerate(impls):
                cls = im.group(1)
                lo = im.end()
                hi = impls[i + 1].start() if i + 1 < len(impls) else len(code)
                end_tok = code.find("@end", lo, hi)
                if end_tok >= 0:
                    hi = end_tok
                cid = builder.add_node("class", f"objc:{cls}", name=cls, fqn=f"objc:{cls}",
                                       file=rel, line=_line_of(code, im.start()), lang="objc",
                                       attrs={"objc_kind": "class"})
                seen_sel = set()
                decls = [(mm.start(), mm.group(2), mm.group(1) == "+", mm.end())
                         for mm in METH_RE.finditer(code, lo, hi)]
                decls += [(mm.start(), mm.group(1), False, mm.end())
                          for mm in RCT_METH_RE.finditer(code, lo, hi)]
                decls.sort()
                for start, sel, is_cls, after in decls:
                    if sel in seen_sel:
                        continue
                    brace = code.find("{", after, hi)
                    if brace < 0:
                        continue
                    seen_sel.add(sel)
                    mend = _match_brace(code, brace)
                    line = _line_of(code, start)
                    end_line = _line_of(code, mend)
                    nid = builder.add_node("method", f"objc:{cls}.{sel}", name=sel,
                                           fqn=f"objc:{cls}.{sel}", file=rel, line=line,
                                           end_line=end_line, lang="objc",
                                           attrs={"objc_kind": "class" if is_cls else "instance"})
                    builder.add_edge(cid, nid, "CONTAINS", file=rel, line=line, confidence=HEURISTIC)
                    by_class[cls][sel] = nid
                    methods[sel].append((cls, nid))
                    bodies.append((nid, cls, sel, brace, mend, rel))
                    n_decl += 1
        n_calls = 0
        for nid, cls, sel, lo, hi, rel in bodies:
            try:
                raw = (project.root / rel).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            code = _strip(raw)
            body = code[lo:hi]
            for m in MSG_RE.finditer(body):
                recv, callee = m.group(1), m.group(2)
                if callee in SKIP_SEL or callee == sel and recv in ("self", "super"):
                    continue
                dst = None
                if recv in ("self", "super") or recv.startswith("self."):
                    dst = by_class.get(cls, {}).get(callee)
                    if dst is None and recv == "super":
                        walk = supers.get(cls)
                        while walk and dst is None:
                            dst = by_class.get(walk, {}).get(callee)
                            walk = supers.get(walk)
                elif recv[:1].isupper():
                    dst = by_class.get(recv, {}).get(callee)
                if dst is None:
                    hits = methods.get(callee) or []
                    if len(hits) == 1:
                        dst = hits[0][1]
                if dst and dst != nid:
                    line = _line_of(code, lo + m.start())
                    builder.add_edge(nid, dst, "CALLS", file=rel, line=line, confidence=HEURISTIC)
                    n_calls += 1
        return {"mode": "heuristic", "files": len(files), "declarations": n_decl, "calls": n_calls,
                "seconds": round(time.time() - t0, 2)}
