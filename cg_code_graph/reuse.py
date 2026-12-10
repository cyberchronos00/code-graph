"""`cg reuse`: existing code that already does what you are about to write, and possible duplicates in a diff.

Deterministic (no LLM). Every candidate (Vue / Nuxt component, composable, function, method, class) gets a profile:

  - name tokens: the identifier and its file name split on camelCase / snake_case / kebab-case, lightly stemmed, with
    a few synonym groups folded together (chip / badge / tag / pill, avatar / photo / picture, staff / employee ...);
  - params: Vue props (`defineProps<{...}>()` / `defineProps({...})` / `props: {...}`) or the function's parameters,
    read from the source;
  - doc tokens: the node's docstring / PHPDoc / JSDoc (for a .vue file, its first /** */ block);
  - uses: what it calls, renders, reads or requests (out-edges of the graph).

`reuse(st, text)` scores candidates against intent text (tokens weighted by rarity: name > params > uses > doc).
`similar(st, target)` compares one profile with every candidate of a compatible kind. `duplicates(st, new_ids)` keeps
only strong matches for symbols a diff adds: at least two independent signals (name, params, uses, doc) must agree and
the weighted similarity must reach DUP_THRESHOLD, so a match is worth a reviewer's look.
"""
from __future__ import annotations

import math
import os
import re
from collections import Counter, defaultdict
from pathlib import Path

from . import query as Q

KINDS = ("component", "composable", "function", "method", "class")
FAMILY = {"component": "ui", "composable": "fn", "function": "fn", "method": "fn", "class": "class"}
USE_KINDS = ("CALLS", "RENDERS", "USES_COMPOSABLE", "INSTANTIATES", "INJECTS", "DISPATCHES", "USES_STORE")
OUT_KINDS = ("CALLS", "RENDERS", "USES_COMPOSABLE", "HTTP_CALLS", "READS_COLUMN", "WRITES_COLUMN", "READS_TABLE",
             "WRITES_TABLE", "USES_STORE", "READS_CONFIG", "DISPATCHES", "INSTANTIATES")
LIMIT = 10
DUP_LIMIT = 5
DUP_THRESHOLD = 0.55
SYNONYMS = [
    {"chip", "badge", "tag", "pill"},
    {"avatar", "photo", "picture", "pic", "portrait"},
    {"employee", "staff", "worker", "personnel", "member"},
    {"customer", "client"},
    {"modal", "dialog", "popup"},
    {"button", "btn"},
    {"remove", "delete", "destroy"},
    {"fetch", "load", "retrieve"},
    {"create", "add", "insert"},
    {"update", "edit", "modify"},
    {"list", "listing"},
    {"money", "currency", "price"},
    {"product", "item", "article"},
    {"search", "find", "lookup"},
]
CANON = {w: sorted(g)[0] for g in SYNONYMS for w in g}
STOP = {"the", "a", "an", "of", "to", "for", "and", "or", "with", "by", "is", "in", "on", "at", "from", "it", "that",
        "this", "as", "be", "get", "set", "use", "vue", "ts", "js", "tsx", "php", "component", "components", "composable",
        "composables", "app", "src", "index", "handle", "do", "new", "show", "shows", "display", "displays", "make",
        "small", "one", "its", "their", "our", "my", "we", "i", "you", "which", "what", "when", "into", "out", "up",
        "class", "function", "method", "service", "services", "lib", "utils", "util", "helper", "helpers", "page", "pages"}
_SPLIT = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|[0-9]+")


def stem(w: str) -> str:
    w = w.lower()
    if len(w) > 4 and w.endswith("ies"):
        w = w[:-3] + "y"
    elif len(w) > 5 and w.endswith("ing"):
        w = w[:-3]
    elif len(w) > 3 and w.endswith("es") and w[-3] in "sxz":
        w = w[:-2]
    elif len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        w = w[:-1]
    return CANON.get(w, w)


def tokens(text: str | None) -> list[str]:
    """Identifier / prose tokens: split, stemmed, synonyms folded, stop words dropped."""
    out = []
    for part in re.split(r"[^A-Za-z0-9]+", text or ""):
        for w in _SPLIT.findall(part):
            t = stem(w)
            if len(t) > 1 and t not in STOP:
                out.append(t)
    return out


# ----------------------------------------------------------------------------------------------- source facts

_PROPS_T = re.compile(r"defineProps\s*<\s*\{(.*?)\}\s*>", re.S)
_PROPS_O = re.compile(r"(?:defineProps\s*\(\s*\{|\bprops\s*:\s*\{)(.*?)\}\s*\)?", re.S)
_PROPS_A = re.compile(r"defineProps\s*\(\s*\[(.*?)\]", re.S)
_KEY = re.compile(r"(?:^|[,;{\s])['\"]?([A-Za-z_$][\w$]*)['\"]?\??\s*:")
_JSDOC = re.compile(r"/\*\*(.*?)\*/", re.S)
_TAG = re.compile(r"<([A-Z][A-Za-z0-9]+|[a-z]+(?:-[a-z0-9]+)+)[\s/>]")


def _read(root, rel: str | None, cache: dict) -> str:
    if not rel:
        return ""
    if rel not in cache:
        try:
            p = Path(rel) if os.path.isabs(rel) else Path(str(root or "."), rel)
            cache[rel] = p.read_text(encoding="utf-8", errors="replace")[:200_000] if p.is_file() else ""
        except OSError:
            cache[rel] = ""
    return cache[rel]


def vue_facts(src: str) -> dict:
    """{props, doc, renders} of a .vue / component source."""
    props = []
    m = _PROPS_T.search(src)
    if m:
        props = _KEY.findall(m.group(1))
    else:
        m = _PROPS_A.search(src)
        if m:
            props = re.findall(r"['\"]([\w$]+)['\"]", m.group(1))
        else:
            m = _PROPS_O.search(src)
            if m:
                body, depth, keys = m.group(1), 0, []
                for k in _KEY.finditer(body):
                    if body[:k.start()].count("{") - body[:k.start()].count("}") == 0:
                        keys.append(k.group(1))
                props = keys
    d = _JSDOC.search(src)
    doc = re.sub(r"\s*\*\s?", " ", d.group(1)).strip() if d else ""
    tpl = src.split("<template", 1)[1] if "<template" in src else ""
    renders = sorted({"".join(x.title() for x in t.split("-")) if "-" in t else t for t in _TAG.findall(tpl)})
    return {"props": [p for p in dict.fromkeys(props) if p not in ("type", "required", "default", "validator")],
            "doc": doc, "renders": renders}


def fn_params(src: str, line: int | None, name: str | None) -> list[str]:
    """Parameter names of the function / method declared at `line` (1-based) in `src`."""
    if not src or not line:
        return []
    lines = src.splitlines()
    chunk = "\n".join(lines[max(0, line - 1):line + 6])
    i = chunk.find(name or "") if name else -1
    j = chunk.find("(", i if i >= 0 else 0)
    if j < 0:
        return []
    depth, k = 0, j
    while k < len(chunk):
        if chunk[k] in "([{<":
            depth += 1
        elif chunk[k] in ")]}>":
            depth -= 1
            if depth == 0:
                break
        k += 1
    inner = chunk[j + 1:k]
    out = []
    for part in re.split(r",(?![^<\[{(]*[>\]})])", inner):
        part = part.strip()
        if not part:
            continue
        m = re.search(r"\$([A-Za-z_]\w*)", part) or re.match(r"(?:readonly\s+|public\s+|private\s+|protected\s+)*\{?\s*([A-Za-z_$][\w$]*)", part)
        if m and m.group(1) not in ("self", "this", "cls"):
            out.append(m.group(1))
    return out


# ----------------------------------------------------------------------------------------------- profiles

def _short(nid: str) -> str:
    s = Q.short_id(nid)
    if nid.startswith("component:"):
        return Path(nid.split(":", 1)[1]).stem
    return s


def _name_of(row) -> str:
    if row["kind"] == "component":
        return Path(row["file"] or row["id"].split(":", 1)[1]).stem
    return row["name"] or _short(row["id"])


def _is_test(f: str | None) -> bool:
    return bool(re.search(r"(^|/)(tests?|__tests__|spec|specs|e2e)/|(Test|_test|\.test|\.spec)\.[a-z]+$", f or ""))


class Index:
    """Profiles of every candidate in one graph (built lazily; source read only for the shortlist)."""

    def __init__(self, st, root=None):
        self.st = st
        self.root = root or (st.meta() or {}).get("root")
        self.src: dict[str, str] = {}
        kq = ",".join("?" * len(KINDS))
        self.rows = {r["id"]: r for r in st.q(f"SELECT id, kind, name, fqn, file, line, doc FROM nodes WHERE kind IN ({kq})", KINDS)
                     if not _is_test(r["file"]) and not (r["name"] or "").startswith("__")}
        self.out: dict[str, set] = defaultdict(set)
        oq = ",".join("?" * len(OUT_KINDS))
        for e in st.q(f"SELECT src, dst FROM edges WHERE kind IN ({oq})", OUT_KINDS):
            if e["src"] in self.rows:
                self.out[e["src"]].add(e["dst"])
        self.used: dict[str, list] = defaultdict(list)
        uq = ",".join("?" * len(USE_KINDS))
        for e in st.q(f"SELECT src, dst, file, line FROM edges WHERE kind IN ({uq})", USE_KINDS):
            if e["dst"] in self.rows and e["src"] != e["dst"]:
                self.used[e["dst"]].append(e)
        self._prof: dict[str, dict] = {}
        df = Counter()
        self.base: dict[str, dict] = {}
        for nid, r in self.rows.items():
            nm = _name_of(r)
            b = {"name": set(tokens(nm)), "doc": set(tokens(r["doc"])),
                 "uses": {_use_key(d) for d in self.out.get(nid, ())}, "path": set(tokens(Path(r["file"] or "").stem))}
            b["words"] = b["name"] | b["doc"] | {t for u in b["uses"] for t in tokens(u)}
            self.base[nid] = b
            df.update(b["words"])
        n = max(1, len(self.rows))
        self.idf = {t: math.log(1 + n / c) for t, c in df.items()}
        self.max_idf = math.log(1 + n)

    def profile(self, nid: str) -> dict:
        """Base tokens plus params / props and (for a .vue file) doc and rendered tags read from the source."""
        if nid in self._prof:
            return self._prof[nid]
        r, b = self.rows[nid], dict(self.base[nid])
        src = _read(self.root, r["file"], self.src)
        if r["kind"] == "component" or (r["file"] or "").endswith(".vue"):
            vf = vue_facts(src)
            b["params"] = {stem(p) for p in vf["props"]}
            if not r["doc"] and vf["doc"]:
                b["doc"] = set(tokens(vf["doc"]))
                b["doc_text"] = vf["doc"]
            b["uses"] = b["uses"] | {f"c:{t}" for t in vf["renders"]}
        else:
            b["params"] = {stem(p) for p in fn_params(src, r["line"], r["name"])}
        self._prof[nid] = b
        return b

    def usage(self, nid: str, top: int = 3) -> dict:
        rows = list(self.used.get(nid, []))
        r = self.rows.get(nid)
        if r is not None and r["kind"] == "class":       # a class is used through its methods too (static calls, DI)
            pre = "method:" + nid.split(":", 1)[1] + "::"
            if not hasattr(self, "_by_class"):
                self._by_class = defaultdict(list)
                for d, es in self.used.items():
                    if d.startswith("method:") and "::" in d:
                        self._by_class[d.rsplit("::", 1)[0] + "::"].extend(es)
            rows += [e for e in self._by_class.get(pre, []) if e["file"] != r["file"]]
        rows = sorted(rows, key=lambda e: (e["file"] or "", e["line"] or 0))
        sites = list(dict.fromkeys(f"{e['file']}:{e['line']}" if e["line"] else (e["file"] or Q.short_id(e["src"]))
                                   for e in rows))
        return {"count": len(sites), "top": sites[:top]}

    def row(self, nid: str, score: float, why: list[str]) -> dict:
        r = self.rows[nid]
        p = self.profile(nid)
        doc = [ln for ln in (re.sub(r"^\s*(/\*\*?|\*/|\*|//+|#)\s?", "", x).strip().rstrip("*/").strip()
                             for x in (r["doc"] or p.get("doc_text") or "").splitlines())
               if ln and not ln.startswith("@")]
        return {"id": nid, "name": _short(nid), "kind": r["kind"], "file": r["file"], "line": r["line"],
                "doc": doc[0][:140] if doc else "", "score": round(score, 3), "why": why, "usage": self.usage(nid),
                "params": sorted(p["params"])}


def _use_key(dst: str) -> str:
    """Out-edge target as a comparable key: a component by its file stem (`c:UserAvatar`), code by its last name
    segment (`f:formatMoney`), anything else (tables, columns, endpoints) by its id."""
    kind, _, rest = dst.partition(":")
    if kind == "component":
        return "c:" + Path(rest).stem
    if kind in ("method", "function", "composable"):
        return "f:" + re.split(r"::|#|\.|\\", rest)[-1]
    return dst


def _use_label(k: str) -> str:
    return k[2:] if k[:2] in ("c:", "f:") else Q.short_id(k)


# ----------------------------------------------------------------------------------------------- queries

def reuse(st, text: str, *, limit: int = LIMIT, kinds=None, root=None, index: Index | None = None) -> dict:
    """Candidates for intent text, best first: {query_tokens, results: [row], more}."""
    ix = index or Index(st, root)
    q = list(dict.fromkeys(tokens(text)))
    if not q:
        return {"query_tokens": [], "results": [], "more": 0, "total": 0}
    qs = set(q)
    total_w = sum(ix.idf.get(t, ix.max_idf) for t in qs)
    scored = []
    for nid, b in ix.base.items():
        if kinds and ix.rows[nid]["kind"] not in kinds:
            continue
        hit = qs & b["words"]
        if not hit:
            continue
        s = 0.0
        for t in hit:
            w = ix.idf.get(t, ix.max_idf)
            s += w * (3 if t in b["name"] else 1.5 if t in b["path"] else 1 if t in b["doc"] else 0.7)
        scored.append((s, nid))
    scored.sort(key=lambda x: (-x[0], x[1]))
    short = scored[:max(limit * 4, 40)]
    final = []
    for s, nid in short:
        p = ix.profile(nid)
        ph = qs & p["params"]
        s2 = s + sum(ix.idf.get(t, ix.max_idf) * 1.5 for t in ph)
        s2 *= 1 + 0.05 * math.log1p(ix.usage(nid)["count"])         # widely used code is the better reuse target
        why = []
        if qs & p["name"]:
            why.append("name: " + ", ".join(sorted(qs & p["name"])))
        if ph:
            why.append("params: " + ", ".join(sorted(ph)))
        if qs & p["doc"]:
            why.append("doc: " + ", ".join(sorted(qs & p["doc"])))
        uh = {t for u in p["uses"] for t in tokens(u)} & qs
        if uh:
            why.append("uses: " + ", ".join(sorted(uh)))
        final.append((s2 / (3 * total_w), nid, why))
    final.sort(key=lambda x: (-x[0], x[1]))
    rows = [ix.row(nid, sc, why) for sc, nid, why in final[:limit] if limit > 0] if limit else [ix.row(n, s, w) for s, n, w in final]
    return {"query_tokens": q, "results": rows, "more": max(0, len(final) - len(rows)), "total": len(final)}


def _jac(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def compare(pa: dict, pb: dict) -> tuple[float, list[str], int]:
    """(similarity 0..1, reasons, signals that agree) of two profiles."""
    parts, why, agree = [], [], 0
    nj = _jac(pa["name"], pb["name"])
    parts.append((0.35, nj))
    if nj >= 0.5:
        agree += 1
        why.append("similar name (" + "/".join(sorted(pa["name"] & pb["name"])) + ")")
    if pa.get("params") and pb.get("params"):
        pj = _jac(pa["params"], pb["params"])
        parts.append((0.3, pj))
        shared = pa["params"] & pb["params"]
        if len(shared) >= 2 or (pj >= 0.5 and shared):
            agree += 1
            why.append("shared props/params " + "/".join(sorted(shared)))
    if pa.get("uses") and pb.get("uses"):
        uj = _jac(pa["uses"], pb["uses"])
        parts.append((0.25, uj))
        shared = pa["uses"] & pb["uses"]
        if shared and uj >= 0.34:
            agree += 1
            names = sorted(_use_label(x) for x in shared)
            verb = "renders" if all(x.startswith("c:") for x in shared) else "uses"
            why.append(f"{verb} the same " + ", ".join(names[:3]))
    if pa.get("doc") and pb.get("doc"):
        dj = _jac(pa["doc"], pb["doc"])
        parts.append((0.1, dj))
        if dj >= 0.4:
            agree += 1
            why.append("similar doc")
    w = sum(x for x, _ in parts)
    return (sum(x * v for x, v in parts) / w if w else 0.0), why, agree


def _candidates(ix: Index, p: dict, family: str, exclude: set) -> list[str]:
    """Same-family candidates sharing a name token, a param or a use with the profile (the cheap prefilter)."""
    out = []
    for nid, b in ix.base.items():
        if nid in exclude or FAMILY.get(ix.rows[nid]["kind"]) != family:
            continue
        if (b["name"] & p["name"]) or (b["uses"] & p.get("uses", set())) or (b["doc"] & p.get("doc", set()) and len(b["doc"] & p["doc"]) >= 2):
            out.append(nid)
    return out


def similar(st, target: str, *, limit: int = LIMIT, root=None, index: Index | None = None) -> dict:
    """Code like an existing symbol or a (draft) file: {target, results, more}."""
    ix = index or Index(st, root)
    exclude: set = set()
    path = Path(target)
    if not path.is_absolute() and ix.root:
        alt = Path(str(ix.root), target)
        path = alt if alt.is_file() else path
    if path.is_file():
        src = path.read_text(encoding="utf-8", errors="replace")
        stem_ = path.stem
        if path.suffix == ".vue":
            vf = vue_facts(src)
            p = {"name": set(tokens(stem_)), "params": {stem(x) for x in vf["props"]}, "doc": set(tokens(vf["doc"])),
                 "uses": {f"c:{t}" for t in vf["renders"]}}
            family = "ui"
        else:
            d = _JSDOC.search(src) or re.search(r'"""(.*?)"""', src, re.S)
            calls = set(re.findall(r"\b([A-Za-z_]\w*)\s*\(", src)) - {"if", "for", "while", "switch", "function", "return",
                                                                         "catch", "array", "isset", "empty", "count"}
            p = {"name": set(tokens(stem_)), "params": set(), "doc": set(tokens(d.group(1) if d else "")),
                 "uses": {f"f:{c}" for c in calls if c != stem_}}
            family = "fn" if not re.search(r"^\s*(?:export\s+)?(?:abstract\s+|final\s+)?class\s", src, re.M) else "class"
        rel = os.path.relpath(str(path), str(ix.root)) if ix.root else str(path)
        exclude = {i for i, r in ix.rows.items() if r["file"] in (rel, str(path))}
        label = rel
    else:
        ids = [i for i in Q.resolve_targets(st, target) if i in ix.rows]
        if not ids:
            t = target.split("\\")[-1]
            ids = sorted(i for i, r in ix.rows.items() if _name_of(r) == t or (r["fqn"] or "").endswith(t) and "::" in t)
        if not ids:
            raise ValueError(f"--like {target!r}: no such file, and no component / function / method / class of that name")
        nid = ids[0]
        p = ix.profile(nid)
        family = FAMILY[ix.rows[nid]["kind"]]
        exclude = {nid}
        label = Q.short_id(nid)
    res = []
    for c in _candidates(ix, p, family, exclude):
        pc = ix.profile(c)
        sim, why, agree = compare(p, pc)
        if sim > 0.15:
            res.append((sim, c, why))
    res.sort(key=lambda x: (-x[0], x[1]))
    rows = [ix.row(c, s, w) for s, c, w in res[:limit]] if limit else [ix.row(c, s, w) for s, c, w in res]
    return {"target": label, "results": rows, "more": max(0, len(res) - len(rows)), "total": len(res)}


def duplicates(st, new_ids: list[str], *, root=None, limit: int = DUP_LIMIT, threshold: float = DUP_THRESHOLD,
               index: Index | None = None) -> list[dict]:
    """Strong matches between symbols a diff adds and existing code: [{new, like, score, why, usage}] best first."""
    ix = index or Index(st, root)
    new = [i for i in new_ids if i in ix.rows]
    if not new:
        return []
    newset = set(new)
    out = []
    for nid in new:
        p = ix.profile(nid)
        if not (p["params"] or p["uses"]) and len(p["name"]) < 2:
            continue                  # too little to compare: a one-word name and nothing else
        best = None
        for c in _candidates(ix, p, FAMILY[ix.rows[nid]["kind"]], newset):
            if ix.rows[c]["file"] == ix.rows[nid]["file"] and ix.rows[nid]["kind"] != "component":
                continue
            sim, why, agree = compare(p, ix.profile(c))
            if agree >= 2 and sim >= threshold and (best is None or (sim, ix.usage(c)["count"]) > (best[0], best[3])):
                best = (sim, c, why, ix.usage(c)["count"])
        if best:
            sim, c, why, n = best
            r = ix.rows[nid]
            out.append({"new": nid, "new_name": _short(nid), "file": r["file"], "line": r["line"], "like": c,
                        "like_name": _short(c), "like_at": f"{ix.rows[c]['file']}:{ix.rows[c]['line']}",
                        "score": round(sim, 3), "why": why, "usage": ix.usage(c)})
    out.sort(key=lambda d: (-d["score"], d["new"]))
    return out[:limit] if limit else out


def dup_line(d: dict) -> str:
    n = d["usage"]["count"]
    bare = lambda x: re.sub(r" \([^)]*\)$", "", x)
    return (f"new {bare(d['new_name'])} looks like {bare(d['like_name'])} ({d['like_at']}, used in {n} place{'s' if n != 1 else ''}): "
            + "; ".join(d["why"]))


# ----------------------------------------------------------------------------------------------- rendering

def render(res: dict) -> str:
    head = (f"reuse: {' '.join(res['query_tokens'])}" if "query_tokens" in res else f"like: {res['target']}")
    out = [head]
    if not res["results"]:
        out.append("  (nothing similar in the graph)")
    for i, r in enumerate(res["results"], 1):
        u = r["usage"]
        out.append(f"{i:>2}. {r['name']}  ({r['kind']})  {r['file']}:{r['line']}  used in {u['count']}"
                   + (f"  [{'; '.join(r['why'])}]" if r["why"] else ""))
        if r["doc"]:
            out.append(f"      {r['doc']}")
        if r["params"]:
            out.append(f"      params: {', '.join(r['params'])}")
        if u["top"]:
            out.append(f"      used at: {', '.join(u['top'])}")
    if res.get("more"):
        out.append(f"… {res['more']} more (--limit 0 for all)")
    return "\n".join(out)
