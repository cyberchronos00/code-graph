"""`cg parity --structure` (#93): pairs symbols whose names do not match by what they use, and learns per-project
rename rules from the pairs found. See docs/parity.md, "Matching by structure".

Each still-missing source symbol and each unmatched target symbol gets a feature set from its declaration span and
its outgoing edges:

  l10n:<key>   localization keys (`Localizations.creatingAccount`, `L10n.actionCancel`, `R.string.creating_account`,
               `BitwardenString.x`, `CommonStrings.x`), case and `_` folded so the two platforms' keys meet
  str:<text>   string literals of 5 to 80 characters (URL paths, analytics events, keys), leading `/` dropped
  http:<path>  HTTP endpoints the code calls (HTTP_CALLS), path parameters folded to `{}`
  sym:<target> symbols it calls / instantiates / navigates to that are already paired (the source side is
               rewritten to the target's name, so a call to a paired API on both sides is a shared feature)
  call:<name>  the names of the members it calls (two words or more)
  res:<name>   image and raw resources it uses (`Image("ic_lock")`, `UIImage(named:)`, `Asset.Images.icLock`,
               `Image(.icLock)`, `R.drawable.ic_lock`, `Res.drawable.x`), case and `_` folded; colors are design
               tokens shared by every screen and are left out
  w:<stem>     the stemmed content words of its own name

A use is specific when it appears in at most SPECIFIC_FILES files on each side (files, not symbols, since a type's span
holds its members'); a pair whose shared uses are all generic needs two shared name words, so two screens that only
share `l10n:cancel` / `l10n:yes` and one word do not pair.

Types that are still missing after that are paired by their declared fields (`fields`): stored properties, each under
its wire name when one is declared (Swift `CodingKeys` raw values, Kotlin `@SerialName` / `@SerializedName` /
`@Json(name =)`), and enum cases, kept apart from properties; case and `_` folded. A pair needs MIN_FIELDS shared
fields, an IDF-weighted overlap of at least MIN_FIELD_SCORE, a shared name word or a higher overlap, mutual best and
the margin.

UI state types (`*State`, nested `State`, names that contain the word State) use a wider shape: computed properties
count too, at COMPUTED_WEIGHT; boolean prefixes `is` / `show` / `should` / `has` / `can` fold (`isLoading` meets
`showLoading`); a trailing `Visible` drops after that fold (`isErrorVisible` meets `shouldShowError`); and one level
of nested local sub-state is flattened so inner fields contribute. A UI-state pair also needs two shared fields that
are not generic (`id`, `title`, `name`, …). Once one member of a screen's State / Action / Effect (or Event) trio is
paired, the remaining sibling roles in that family pair when each side has exactly one unmatched type of that role.

A pair is accepted when it shares a use (any feature but w:) and either two uses or two name words, its IDF-weighted
cosine is at least MIN_SCORE, both symbols are each other's best candidate, the runner-up scores below MARGIN times
the best, and category, UI-ness and architecture role agree (`compatible`). Learned rules come from the
non-exact type pairs: a word tail (`Coordinator` -> `Navigation`) or head (`BW` -> `Bitwarden`) rewrite seen at least
MIN_SUPPORT times, two thirds of the time for that source tail, is applied to the remaining missing types and
top-level symbols. Every match carries its evidence; name matches are left as they are."""
from __future__ import annotations

import json
import math
import re
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path

MIN_SCORE = 0.3
MIN_SHARED = 2
MARGIN = 0.8                 # the runner-up must score below MARGIN * best
MIN_SUPPORT = 2
MAX_DF = 40
SPECIFIC_FILES = 3           # a shared use found in more files than this on either side is generic (`l10n:cancel`)
MIN_FIELDS = 3
MIN_FIELD_SCORE = 0.5
COMPUTED_WEIGHT = 0.5          # UI-state computed properties count, stored matches still dominate
BOOL_PREFIX = {"is", "show", "should", "has", "can"}
GENERIC_FIELDS = {"id", "title", "name", "type", "value", "key", "index"}
TRIO_ROLE = {"state": "state", "action": "action", "effect": "effect", "event": "effect"}
FIELD_TYPE = re.compile(r"\b(?:var|let|val)\s+`?(\w+)`?\s*:\s*([A-Z][\w.]*)")
FIELD_INIT = re.compile(r"\b(?:var|let)\s+`?(\w+)`?\s*=\s*([A-Z][\w.]*)\s*\(")
PROP_KINDS = {"computed", "observed", "lazy", "custom", "delegated", "abstract"}
PREVIEW = re.compile(r"Preview")           # Compose @Preview functions / PreviewParameterProviders, SwiftUI previews                  # features shared by more symbols than this do not propose candidates
L10N = re.compile(r"\b(?:Localizations|L10n|R\.string|BitwardenString|CommonStrings|[A-Z]\w*Strings)\.([A-Za-z_]\w*)")
STR = re.compile(r'"((?:[^"\\\n]|\\.){5,80})"')
RES = re.compile(r"""\b(?:UI|NS)?Image\(\s*(?:named:\s*)?"([^"\n]+)"|\bAsset\.(?:Images|Assets)\.(\w+)|"""
                 r"""\bImage\(\s*\.(\w+)\s*\)|\b(?:R|Res)\.(?:drawable|mipmap|raw)\.(\w+)""")
WIRE = re.compile(r'@(?:SerialName|SerializedName|JsonProperty|Json\(\s*name\s*=)\s*\(?\s*(?:value\s*=\s*)?"([^"\n]+)"')
RAW_CASE = re.compile(r'\bcase\s+`?(\w+)`?\s*=\s*"([^"\n]+)"')
ARM = re.compile(r"^(\s*)case\s+(?:let\s+|var\s+)?((?:\.\w+(?:\([^)]*\))?\s*,?\s*)+)(?:where\b[^:]*)?:")
DISPATCH = {"receive", "perform", "handle", "handleaction", "onaction", "reduce", "send", "dispatch", "process"}
MIN_MEMBER_SCORE = 0.35
MIN_NAME_SCORE = 0.45
MIN_BOTH_SCORE = 0.25
EDGE_KINDS = ("CALLS", "INSTANTIATES", "NAVIGATES_TO", "HTTP_CALLS", "USES_VALUE", "REFERENCES_FN", "USES_TYPE")


UI_WORDS = {"view", "screen", "sheet", "page", "fragment", "activity", "controller", "vc", "content", "dialog", "card",
            "row", "cell", "button", "item", "items", "field", "list", "menu", "toolbar", "banner"}
# role words of an architecture: a type ending in one only pairs with a type ending in the same group
ROLES = [{"processor", "viewmodel", "vm"}, {"coordinator", "navigation", "navigator", "route", "destination", "router"},
         {"state"}, {"action"}, {"effect", "event"}, {"request", "api", "service", "client", "response", "json"},
         {"repository", "manager", "service", "store", "source"}, {"model", "json", "data", "type", "option"}]
ROLE_OF = defaultdict(set)
for _i, _g in enumerate(ROLES):
    for _w in _g:
        ROLE_OF[_w].add(_i)


def _role(fq: str) -> set:
    ws = _words(_short(fq))
    if len(ws) >= 2 and ws[-2:] == ["view", "model"]:
        return ROLE_OF["viewmodel"]
    return ROLE_OF.get(ws[-1], set()) if ws else set()


def is_ui(fq: str, sym: dict, members: dict) -> bool:
    ws = _words(_short(fq))
    return bool(sym.get("composable") or "body" in members.get(fq, {}) or (ws and ws[-1] in UI_WORDS and ws[-2:] != ["view", "model"]))


def compatible(fq, sc, tq, tc, s_ui, t_ui) -> bool:
    """Same category (a SwiftUI view type also meets a @Composable function), the same UI-ness for types and
    top-level symbols, and no clash of architecture roles (`Coordinator` vs `State`)."""
    if sc != tc and not ({sc, tc} == {"type", "func"} and s_ui and t_ui):
        return False
    if "type" in (sc, tc) and s_ui != t_ui:
        return False
    if sc == tc == "type":
        a, b = _role(fq), _role(tq)
        if a and b and not (a & b):
            return False
    return True


STOP = {"handle", "click", "clicked", "tap", "tapped", "pressed", "get", "set", "is", "on", "did", "will", "the", "to",
        "for", "with", "and", "of", "default", "impl", "internal", "receive", "result", "update", "show", "new", "bitwarden"}
STOP |= UI_WORDS | {w for g in ROLES for w in g} | {"view", "model"}


def _stem(w: str) -> str:
    for suf in ("ments", "ment", "ings", "ing", "ions", "ion", "ers", "er", "ed", "es", "s", "e"):
        if w.endswith(suf) and len(w) - len(suf) >= 4:
            w = w[: -len(suf)]
            break
    return w[:-1] if w.endswith("e") and len(w) > 4 else w


def name_words(fq: str) -> set:
    """The stemmed content words of a name (role, UI and event words left out): `DeviceManagementProcessor` and
    `ManageDevicesViewModel` share `devic` and `manag`."""
    return {"w:" + _stem(w) for w in _words(_short(fq)) if w not in STOP and len(w) > 2}


def _fold(s: str) -> str:
    return re.sub(r"[_\W]", "", s).lower()


def _words(name: str) -> list[str]:
    return [w.lower() for w in re.findall(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z0-9]+|[A-Z]+", name or "")]


def is_ui_state(fq: str) -> bool:
    """A screen / view state type: nested `State`, `*State`, or a name that still carries the word State."""
    sh = _short(fq)
    ws = _words(sh)
    return sh == "State" or (ws and (ws[-1] == "state" or "state" in ws))


def trio_role(fq: str) -> str | None:
    """`state` / `action` / `effect` for a screen trio member (`Effect` and `Event` share a role)."""
    sh = _short(fq)
    ws = _words(sh)
    if sh in TRIO_ROLE:
        return TRIO_ROLE[sh]
    if ws and ws[-1] in TRIO_ROLE:
        return TRIO_ROLE[ws[-1]]
    if is_ui_state(fq):
        return "state"
    return None


def trio_family(fq: str, types: set) -> tuple:
    """Nested trio members share their owner; top-level ones share the stem with the role suffix dropped."""
    if "." in fq and fq.rsplit(".", 1)[0] in types:
        return ("nest", fq.rsplit(".", 1)[0])
    ws = _words(_short(fq))
    if ws and ws[-1] in TRIO_ROLE:
        ws = ws[:-1]
    while ws and ws[-1] in ("view", "screen", "ui", "bindings"):
        ws = ws[:-1]
    return ("stem", "".join(ws) or _fold(_short(fq)))


def _ui_field(name: str) -> str:
    """Fold a UI-state property: drop boolean prefixes, then a trailing Visible (`isErrorVisible` -> `error`)."""
    ws = _words(name)
    folded = False
    while ws and ws[0] in BOOL_PREFIX:
        ws = ws[1:]
        folded = True
    if folded and ws and ws[-1] == "visible":
        ws = ws[:-1]
    return _fold("".join(ws)) if ws else _fold(name)


def _generic_field(feat: str) -> bool:
    return feat.split(":", 1)[-1] in GENERIC_FIELDS


class Side:
    """One graph: its symbols' spans, outgoing edges and source lines."""

    def __init__(self, G: dict):
        self.G = G
        c = sqlite3.connect(G["db"])
        c.row_factory = sqlite3.Row
        self.root = G["root"]
        self.lines = G["lines_of"]
        self.fqn_of, self.span = {}, {}
        self.by_file = defaultdict(list)
        for r in c.execute("SELECT id, fqn, name, file, line, end_line FROM nodes WHERE file IS NOT NULL AND line IS NOT NULL"):
            self.fqn_of[r["id"]] = (r["fqn"] or r["name"] or "").replace(".Companion.", ".")
            self.by_file[r["file"]].append((r["line"], r["end_line"] or r["line"], r["id"]))
            self.span[r["id"]] = (r["file"], r["line"], r["end_line"] or r["line"])
        self.out = defaultdict(list)
        self.out_at = defaultdict(list)        # src -> [(line, dst, kind)]
        q = f"SELECT src, dst, kind, line FROM edges WHERE kind IN ({','.join('?' * len(EDGE_KINDS))})"
        for r in c.execute(q, EDGE_KINDS):
            self.out[r["src"]].append((r["dst"], r["kind"]))
            self.out_at[r["src"]].append((r["line"] or 0, r["dst"], r["kind"]))
        self.http = {r["id"]: (r["name"] or r["id"]) for r in c.execute("SELECT id, name FROM nodes WHERE kind='http'")}
        self.decl = defaultdict(list)          # owner fqn -> [(name, kind, file, line)] of stored fields / enum cases
        for r in c.execute("SELECT kind, fqn, file, line, attrs FROM nodes WHERE kind IN ('field', 'enum_case') "
                           "AND fqn IS NOT NULL AND file IS NOT NULL"):
            if ".Companion." in r["fqn"] or "." not in r["fqn"]:
                continue
            if r["kind"] == "field" and (json.loads(r["attrs"] or "{}").get("property") or "stored") != "stored":
                continue
            o, nm = r["fqn"].rsplit(".", 1)
            self.decl[o].append((nm, r["kind"], r["file"], r["line"]))
        self.props = defaultdict(list)         # owner fqn -> [(name, file, line)] of computed / custom properties
        for r in c.execute("SELECT fqn, file, line, attrs FROM nodes WHERE kind='method' AND fqn IS NOT NULL "
                           "AND file IS NOT NULL"):
            a = json.loads(r["attrs"] or "{}")
            if a.get("property") not in PROP_KINDS or "." not in r["fqn"] or ".Companion." in r["fqn"]:
                continue
            o, nm = r["fqn"].rsplit(".", 1)
            self.props[o].append((nm, r["file"], r["line"]))
        self.types, self.type_file, self.by_short = set(), {}, defaultdict(list)
        for r in c.execute("SELECT fqn, name, file FROM nodes WHERE kind IN "
                           "('class','struct','enum','protocol','interface','object','actor','trait') "
                           "AND fqn IS NOT NULL"):
            fq = (r["fqn"] or r["name"] or "").replace(".Companion.", ".")
            if not fq or fq.endswith(".Companion"):
                continue
            self.types.add(fq)
            self.type_file[fq] = r["file"]
            self.by_short[_short(fq)].append(fq)
        self._shape: dict = {}
        c.close()

    def fields(self, fq: str) -> set:
        """`field:<wire name>` for each stored property declared directly on the type: the explicit wire name
        (`@SerialName("item_title")`, a `CodingKeys` case `title = "item_title"`) or else the property name; `case:<name>`
        for each enum case, so an enum of field names does not meet the type that has those fields."""
        raw = {}
        for nm, kind, file, line in self.decl.get(fq + ".CodingKeys", ()):
            m = RAW_CASE.search(self.text(file, line, line))
            if m:
                raw[m.group(1)] = m.group(2)
        out = set()
        for nm, kind, file, line in self.decl.get(fq, ()):
            wire = raw.get(nm)
            if not wire and kind == "field":
                m = WIRE.search(self.text(file, line, line))
                if not m and line > 1:            # an annotation on its own line above
                    prev = self.text(file, line - 1, line - 1)
                    m = None if re.search(r"\b(?:val|var|let)\s", prev) else WIRE.search(prev)
                wire = m.group(1) if m else None
            k = _fold(wire or nm)
            if len(k) > 1:
                out.add(("case:" if kind == "enum_case" else "field:") + k)
        return out

    def ui_shape(self, fq: str, flatten: bool = True) -> dict:
        """UI-state shape: stored fields at weight 1, computed properties at COMPUTED_WEIGHT, boolean prefixes
        folded, and (once) the fields of a nested local sub-state type."""
        key = (fq, flatten)
        if key in self._shape:
            return self._shape[key]
        out: dict = {}

        def add(name, weight, wire=None):
            k = _ui_field(wire or name)
            if len(k) > 1:
                feat = "field:" + k
                out[feat] = max(out.get(feat, 0.0), weight)

        raw = {}
        for nm, kind, file, line in self.decl.get(fq + ".CodingKeys", ()):
            m = RAW_CASE.search(self.text(file, line, line))
            if m:
                raw[m.group(1)] = m.group(2)
        nested = []
        for nm, kind, file, line in self.decl.get(fq, ()):
            if kind == "enum_case":
                k = _fold(nm)
                if len(k) > 1:
                    out["case:" + k] = 1.0
                continue
            wire = raw.get(nm)
            if not wire:
                m = WIRE.search(self.text(file, line, line))
                if not m and line > 1:
                    prev = self.text(file, line - 1, line - 1)
                    m = None if re.search(r"\b(?:val|var|let)\s", prev) else WIRE.search(prev)
                wire = m.group(1) if m else None
            add(nm, 1.0, wire)
            if flatten:
                nested.append((nm, file, line))
        for nm, file, line in self.props.get(fq, ()):
            add(nm, COMPUTED_WEIGHT)
        if flatten:
            for nm, file, line in nested:
                sub = self._field_type(nm, file, line, fq)
                if sub and sub != fq:
                    for f, w in self.ui_shape(sub, flatten=False).items():
                        out[f] = max(out.get(f, 0.0), w)
        self._shape[key] = out
        return out

    def _field_type(self, nm: str, file: str, line: int, owner: str) -> str | None:
        """Local type of a stored field, from `: Type` or `= Type(` on the declaration line."""
        text = self.text(file, line, line)
        hit = None
        for rx in (FIELD_TYPE, FIELD_INIT):
            m = rx.search(text)
            if m and m.group(1) == nm:
                hit = m.group(2).rsplit(".", 1)[-1]
                break
        if not hit:
            return None
        cands = [t for t in self.by_short.get(hit, ()) if t != owner]
        if not cands:
            return None
        same_owner = [t for t in cands if t.rsplit(".", 1)[0] == owner]
        if len(same_owner) == 1:
            return same_owner[0]
        same_file = [t for t in cands if self.type_file.get(t) == file]
        if len(same_file) == 1:
            return same_file[0]
        return cands[0] if len(cands) == 1 else None

    def text(self, file: str, a: int, b: int) -> str:
        if file not in self.lines:
            try:
                self.lines[file] = (Path(self.root) / file).read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                self.lines[file] = []
        return "\n".join(self.lines[file][a - 1:b])

    def features(self, sym: dict, rename) -> set:
        file, a, b = self.span.get(sym["id"], (sym["file"], sym["line"], sym["line"]))
        f = set()
        if file and a:
            src = self.text(file, a, b)
            f |= {"l10n:" + _fold(m) for m in L10N.findall(src)}
            for m in RES.finditer(src):
                f.add("res:" + _fold(next(g for g in m.groups() if g)))
            src = RES.sub(" ", src)
            for m in STR.findall(src):
                s = m.strip().lstrip("/")
                if len(s) >= 5 and re.search(r"[A-Za-z]{3}", s) and not re.search(r"\\\(|\$\{|%[@sd]", s):
                    f.add("str:" + re.sub(r"\s+", " ", s.lower()))
            for la, lb, nid in self.by_file.get(file, ()):
                if a <= la <= b:
                    for dst, kind in self.out.get(nid, ()):
                        self._edge(f, dst, kind, rename)
        return f

    def _edge(self, f: set, dst: str, kind: str, rename) -> None:
        if kind == "HTTP_CALLS" or dst in self.http:
            p = re.sub(r"\{[^}]*\}|(?<=/):\w+", "{}", self.http.get(dst, dst).split(" ")[-1])
            f.add("http:" + p.lstrip("/").lower())
            return
        dq = self.fqn_of.get(dst)
        t = rename(dq)
        if t:
            f.add("sym:" + t)
        # the called member's own name (two words or more): `getDevices` on an AuthService and on
        # an AuthRepository is the same call even when the owners are not paired
        nm = _short(dq or "").split("(")[0]
        if kind == "CALLS" and len(_words(nm)) >= 2:
            f.add("call:" + re.sub(r"^(get|fetch|load)(?=[a-z])", "", _fold(nm)))

    def arms(self, sym: dict) -> list:
        """The top-level `case .x:` arms of a Swift `receive(_:)` / `perform(_:)` style switch: [(case names,
        features of what the arm calls)]."""
        file, a, b = self.span.get(sym["id"], (None, 0, 0))
        if not file or b <= a:
            return []
        rows = self.text(file, a, b).split("\n")
        hits = [(i, len(m.group(1)), m.group(2)) for i, ln in enumerate(rows) for m in [ARM.match(ln)] if m]
        if not hits:
            return []
        top = min(h[1] for h in hits)
        hits = [h for h in hits if h[1] == top]
        out = []
        for k, (i, _, names) in enumerate(hits):
            lo, hi = a + i, (a + hits[k + 1][0] - 1 if k + 1 < len(hits) else b)
            f = set()
            for ln, dst, kind in self.out_at.get(sym["id"], ()):
                if lo <= ln <= hi:
                    self._edge(f, dst, kind, lambda x: x)
            for la, lb, nid in self.by_file.get(file, ()):
                if lo <= la <= hi and nid != sym["id"]:
                    for dst, kind in self.out.get(nid, ()):
                        self._edge(f, dst, kind, lambda x: x)
            out.append((re.findall(r"\.(\w+)", names), f))
        return out


def match(S: dict, T: dict, out: dict, sym_of: dict, cat_of: dict, t_syms: dict, t_cat: dict, learn: bool = True) -> dict:
    ui_s = {fq: is_ui(fq, sym, S["members"]) for fq, sym in sym_of.items()}
    ui_t = {fq: is_ui(fq, sym, T["members"]) for fq, sym in t_syms.items()}
    S["_ui"], T["_ui"] = ui_s, ui_t
    """Adds `learned` and `structure` matches to `out` (rows moved out of `missing`). `sym_of` / `cat_of`: source fqn
    -> symbol / category for every compared source symbol; `t_syms` / `t_cat` the same for the target."""
    used = {r["target"] for r in out["matched"]}
    rules: list = []
    if learn:
        rules = _learn(out["matched"], cat_of)
        _apply_rules(rules, out, sym_of, cat_of, t_syms, t_cat, used)
    _structure(S, T, out, sym_of, cat_of, t_syms, t_cat, used)
    if learn:
        more = [r for r in _learn(out["matched"], cat_of) if r["from"] not in {x["from"] for x in rules}]
        if more:
            _apply_rules(more, out, sym_of, cat_of, t_syms, t_cat, used)
            rules += more
    return {"rules": rules}


def _short(fq: str) -> str:
    return fq.rsplit(".", 1)[-1]


def _learn(matched: list, cat_of: dict) -> list:
    """Word tail / head rewrites from the non-exact type and top-level pairs."""
    seen, total = Counter(), Counter()
    for r in matched:
        if r.get("confidence") in ("exact", "moved", None) or cat_of.get(r["symbol"]) not in ("type", "func", "const"):
            continue
        if r["symbol"].count(".") != r["target"].count(".") and "." in r["symbol"]:
            continue
        sw, tw = _words(_short(r["symbol"])), _words(_short(r["target"]))
        p = 0
        while p < min(len(sw), len(tw)) and sw[p] == tw[p]:
            p += 1
        q = 0
        while q < min(len(sw), len(tw)) - p and sw[-1 - q] == tw[-1 - q]:
            q += 1
        if p and not q and 0 < len(sw) - p <= 2 and 0 < len(tw) - p <= 2:
            k = ("tail", " ".join(sw[p:]), " ".join(tw[p:]))
        elif q and not p and 0 < len(sw) - q <= 2 and 0 < len(tw) - q <= 2:
            k = ("head", " ".join(sw[:len(sw) - q]), " ".join(tw[:len(tw) - q]))
        else:
            continue
        seen[k] += 1
        total[(k[0], k[1])] += 1
    out = []
    for (where, a, b), n in seen.most_common():
        if n >= MIN_SUPPORT and n * 3 >= total[(where, a)] * 2 and not any(x["at"] == where and x["from"] == a for x in out):
            out.append({"at": where, "from": a, "to": b, "support": n})
    return out


def _apply_rules(rules, out, sym_of, cat_of, t_syms, t_cat, used):
    if not rules:
        return
    t_ix = defaultdict(list)
    for fq in t_syms:
        if fq not in used:
            t_ix[(t_cat[fq], " ".join(_words(_short(fq))))].append(fq)
    keep = []
    for row in out["missing"]:
        fq = row["symbol"]
        sw = " ".join(_words(_short(fq)))
        hit = None
        if "owner_matched" not in row:
            for r in rules:
                if r["at"] == "tail" and sw.endswith(" " + r["from"]):
                    want = sw[: -len(r["from"])] + r["to"]
                elif r["at"] == "head" and sw.startswith(r["from"] + " "):
                    want = r["to"] + sw[len(r["from"]):]
                else:
                    continue
                c = [t for t in t_ix.get((cat_of.get(fq), want), ()) if t not in used]
                if len(c) == 1:
                    hit = (c[0], r)
                    break
        if hit:
            used.add(hit[0])
            r = hit[1]
            out["matched"].append(dict(row, target=hit[0], confidence="learned",
                                       evidence=[f"rule {r['at']} {r['from']!r} -> {r['to']!r} (seen {r['support']}x)"]))
        else:
            keep.append(row)
    out["missing"] = keep


def _shape_of(side, fq: str) -> dict:
    if is_ui_state(fq):
        return side.ui_shape(fq)
    return {f: 1.0 for f in side.fields(fq)}


def _by_fields(sS, sT, out, sym_of, cat_of, t_syms, t_cat, used, S, T):
    """Types still missing, paired by the fields they declare (`ViewItemState` / `VaultItemState`, a Swift
    `Codable` model and its Kotlin `@Serializable` port). UI states compare a wider shape (computed properties,
    folded boolean prefixes, one nested sub-state). Nested types whose owner already matched are considered only
    against unmatched nested types of the counterpart owner."""
    lock = {r["symbol"]: r["owner_matched"] for r in out["missing"] if r.get("owner_matched")}
    src = {}
    for r in out["missing"]:
        fq = r["symbol"]
        if cat_of.get(fq) != "type" or _short(fq) == "CodingKeys":
            continue
        if fq in lock and not (is_ui_state(fq) or trio_role(fq)):
            continue
        src[fq] = _shape_of(sS, fq)
    src = {k: v for k, v in src.items() if len(v) >= MIN_FIELDS}
    tgt = {fq: _shape_of(sT, fq) for fq in t_syms if t_cat.get(fq) == "type" and fq not in used
           and _short(fq) != "CodingKeys"}
    tgt = {k: v for k, v in tgt.items() if len(v) >= MIN_FIELDS}
    if not src or not tgt:
        return
    df = Counter()
    for fs in list(src.values()) + list(tgt.values()):
        df.update(fs)
    n = len(src) + len(tgt)
    w = {f: math.log(1 + n / c) for f, c in df.items()}
    inv = defaultdict(list)
    for fq, fs in tgt.items():
        for f in fs:
            inv[f].append(fq)

    def nested_under(fq, owner):
        return "." in fq and fq.rsplit(".", 1)[0] == owner

    def score(fq, t):
        a, b = src[fq], tgt[t]
        ui = is_ui_state(fq) and is_ui_state(t)
        if ui:
            sh = set(a) & set(b)
        else:
            # model types keep stored-property pairing; a UI shape is not compared with a plain model
            if is_ui_state(fq) or is_ui_state(t):
                a = {f: 1.0 for f in sS.fields(fq)}
                b = {f: 1.0 for f in sT.fields(t)}
            sh = set(a) & set(b)
        if len(sh) < MIN_FIELDS:
            return 0.0, sh
        if ui and sum(1 for f in sh if not _generic_field(f)) < 2:
            return 0.0, sh
        union = set(a) | set(b)
        num = sum(w[f] * min(a[f], b[f]) for f in sh)
        den = sum(w[f] * max(a.get(f, 0.0), b.get(f, 0.0)) for f in union)
        sc = num / den if den else 0.0
        words = name_words(fq) & name_words(t)
        if sc < MIN_FIELD_SCORE or (not words and sc < 0.75):
            return 0.0, sh
        return sc, sh | words

    best = {}
    for fq, fs in src.items():
        owner = lock.get(fq)
        cands = {t for f in fs if df[f] <= MAX_DF for t in inv[f]
                 if compatible(fq, "type", t, "type", S["_ui"].get(fq), T["_ui"].get(t))
                 and (owner is None or nested_under(t, owner))}
        scored = sorted(((score(fq, t), t) for t in cands), key=lambda x: -x[0][0])
        if scored and scored[0][0][0] > 0 and (len(scored) == 1 or scored[1][0][0] < MARGIN * scored[0][0][0]):
            best[fq] = (scored[0][1], scored[0][0][0], scored[0][0][1])
    by_t = defaultdict(list)
    for fq, (t, sc, sh) in best.items():
        by_t[t].append((sc, fq))
    keep = []
    for row in out["missing"]:
        got = best.get(row["symbol"])
        if got and max(by_t[got[0]])[1] == row["symbol"] and got[0] not in used:
            t, sc, sh = got
            used.add(t)
            ev = sorted(sh, key=lambda f: (f.startswith("w:"), -w.get(f, 0), f))[:6]
            out["matched"].append(dict(row, target=t, confidence="fields", score=round(sc, 2), evidence=ev))
        else:
            keep.append(row)
    out["missing"] = keep


def _pair_trios(sS, sT, out, cat_of, t_syms, t_cat, used):
    """Once one of a screen's State / Action / Effect (Event) is paired, pair the remaining sibling roles in that
    family when each side has exactly one unmatched type of the role."""
    src_types = {fq for fq, c in cat_of.items() if c == "type"}
    tgt_types = {fq for fq, c in t_cat.items() if c == "type"}
    nest_map, stem_map = {}, {}
    for r in out["matched"]:
        sf, tf = r["symbol"], r.get("target")
        if not tf or cat_of.get(sf) != "type" or t_cat.get(tf) != "type":
            continue
        if trio_role(sf) and trio_role(tf) and trio_role(sf) == trio_role(tf):
            fs, ft = trio_family(sf, src_types), trio_family(tf, tgt_types)
            if fs[0] == "nest" and ft[0] == "nest":
                nest_map.setdefault(fs[1], set()).add(ft[1])
            elif fs[0] == "stem" and ft[0] == "stem":
                stem_map.setdefault(fs[1], set()).add(ft[1])
        so = sf.rsplit(".", 1)[0] if "." in sf else None
        to = tf.rsplit(".", 1)[0] if "." in tf else None
        if so in src_types and to in tgt_types:
            nest_map.setdefault(so, set()).add(to)
    # owners already paired by name (Processor / ViewModel) also unlock nested siblings
    for r in out["matched"]:
        sf, tf = r["symbol"], r.get("target")
        if sf in src_types and tf in tgt_types:
            nest_map.setdefault(sf, set()).add(tf)

    def unique(xs):
        return next(iter(xs)) if xs and len(xs) == 1 else None

    missing = {r["symbol"]: r for r in out["missing"] if cat_of.get(r["symbol"]) == "type" and trio_role(r["symbol"])}
    unmatched_t = [fq for fq in tgt_types if fq not in used and trio_role(fq)]
    proposals = []
    for fq, row in missing.items():
        role = trio_role(fq)
        fam = trio_family(fq, src_types)
        want = None
        if fam[0] == "nest":
            owners = nest_map.get(fam[1]) or set()
            if row.get("owner_matched"):
                owners = {row["owner_matched"]} | owners
            owner_t = unique(owners)
            if owner_t:
                cands = [t for t in unmatched_t if trio_role(t) == role and trio_family(t, tgt_types) == ("nest", owner_t)]
                want = unique(cands)
        else:
            stems = stem_map.get(fam[1]) or set()
            stem_t = unique(stems)
            if stem_t:
                cands = [t for t in unmatched_t if trio_role(t) == role and trio_family(t, tgt_types) == ("stem", stem_t)]
                want = unique(cands)
        if want:
            proposals.append((fq, want, role, row))
    by_t = defaultdict(list)
    for fq, t, role, row in proposals:
        by_t[t].append(fq)
    taken_s, taken_t = set(), set()
    keep = []
    paired = {fq: (t, role, row) for fq, t, role, row in proposals if len(by_t[t]) == 1}
    for row in out["missing"]:
        got = paired.get(row["symbol"])
        if got and got[0] not in used and got[0] not in taken_t and row["symbol"] not in taken_s:
            t, role, _ = got
            used.add(t)
            taken_s.add(row["symbol"])
            taken_t.add(t)
            out["matched"].append(dict(row, target=t, confidence="fields", score=1.0,
                                       evidence=[f"trio:{role}"]))
        else:
            keep.append(row)
    out["missing"] = keep


def _structure(S, T, out, sym_of, cat_of, t_syms, t_cat, used):
    sS, sT = Side(S), Side(T)
    pairs = {r["symbol"]: r["target"] for r in out["matched"]}
    src_f, rows = {}, {r["symbol"]: r for r in out["missing"]}
    for row in out["missing"]:
        sym = sym_of.get(row["symbol"])
        if sym is not None:
            src_f[row["symbol"]] = sS.features(sym, lambda x: pairs.get(x)) | name_words(row["symbol"])
    tgt_f = {fq: sT.features(sym, lambda x: x) | name_words(fq) for fq, sym in t_syms.items()
             if fq not in used and not PREVIEW.search(_short(fq))
             and not (_fold(_short(fq).split("(")[0]) in DISPATCH and sT.arms(sym))}    # its arms are paired below
    src_f = {fq: f for fq, f in src_f.items() if not PREVIEW.search(_short(fq))}
    df = Counter()
    for fs in list(src_f.values()) + list(tgt_f.values()):
        df.update(fs)
    spread = [defaultdict(set), defaultdict(set)]          # feature -> files having it, per side
    for k, (fsets, syms) in enumerate(((src_f, sym_of), (tgt_f, t_syms))):
        for fq, fs in fsets.items():
            for f in fs:
                spread[k][f].add(syms[fq]["file"])
    specific = {f for f in df if len(spread[0][f]) <= SPECIFIC_FILES and len(spread[1][f]) <= SPECIFIC_FILES}
    n = max(1, len(src_f) + len(tgt_f))
    w = {f: math.log(1 + n / c) for f, c in df.items()}
    inv = defaultdict(list)
    for fq, fs in tgt_f.items():
        for f in fs:
            if df[f] <= MAX_DF:
                inv[f].append(fq)

    def score(a, b):
        sh = a & b
        nw = sum(1 for f in sh if not f.startswith("w:"))
        # what they use must carry the match: two shared uses, or one use and two shared name words
        if nw < 1 or (nw < MIN_SHARED and len(sh) - nw < 2):
            return 0.0, sh
        if len(sh) - nw < 2 and not any(f in specific for f in sh if not f.startswith("w:")):
            return 0.0, sh                      # only generic uses (`l10n:cancel`, `l10n:yes`) and one name word
        return sum(w[f] for f in sh) / math.sqrt(sum(w[f] for f in a) * sum(w[f] for f in b)), sh

    best_s = {}
    for fq, fs in src_f.items():
        member = "owner_matched" in rows[fq]
        cands = {t for f in fs if df[f] <= MAX_DF for t in inv.get(f, ())
                 if (t_cat.get(t) == cat_of.get(fq) if member else
                     compatible(fq, cat_of.get(fq), t, t_cat.get(t), S["_ui"].get(fq), T["_ui"].get(t)))}
        scored = sorted(((score(fs, tgt_f[t]), t) for t in cands), key=lambda x: -x[0][0])
        if scored and scored[0][0][0] >= MIN_SCORE and (len(scored) == 1 or scored[1][0][0] < MARGIN * scored[0][0][0]):
            best_s[fq] = (scored[0][1], scored[0][0][0], scored[0][0][1])
    # mutual best: no other source symbol scores higher for the same target
    by_t = defaultdict(list)
    for fq, (t, sc, sh) in best_s.items():
        by_t[t].append((sc, fq))
    keep = []
    for row in out["missing"]:
        fq = row["symbol"]
        got = best_s.get(fq)
        if got and max(by_t[got[0]])[1] == fq and got[0] not in used:
            t, sc, sh = got
            used.add(t)
            ev = sorted(sh, key=lambda f: -w[f])[:6]
            out["matched"].append(dict(row, target=t, confidence="structure", score=round(sc, 2), evidence=ev))
        else:
            keep.append(row)
    out["missing"] = keep
    _members(sS, sT, out, sym_of, cat_of, t_syms, t_cat, used, S, T)
    _by_fields(sS, sT, out, sym_of, cat_of, t_syms, t_cat, used, S, T)
    _pair_trios(sS, sT, out, cat_of, t_syms, t_cat, used)


def _members(sS, sT, out, sym_of, cat_of, t_syms, t_cat, used, S, T):
    """Members of matched types still missing, paired inside the counterpart type (#227): with an unmatched member,
    or a top-level function, that makes the same paired calls, or with a `case .x:` arm of its `receive(_:)` /
    `perform(_:)` switch (`handleCopyClick` on a view model, `case .copyGeneratedValue:` in the processor). Uses are
    weighed within the pair of types, so a call that is common across the project still tells two members apart."""
    pairs = {r["symbol"]: r["target"] for r in out["matched"]}
    by_owner = defaultdict(list)
    for r in out["missing"]:
        if r.get("owner_matched") and r["symbol"] in sym_of and not PREVIEW.search(_short(r["symbol"])):
            by_owner[r["owner_matched"]].append(r)
    if not by_owner:
        return
    ident = lambda x: x  # noqa: E731
    top, top_inv = None, defaultdict(list)
    taken_arms, best, cand_of = set(), {}, {}
    for o, rows in by_owner.items():
        units = []                                   # (key, target fqn, case name or None, category, features)
        for nm, sym in T["members"].get(o, {}).items():
            fq = f"{o}.{nm}"
            arms = sT.arms(sym) if _fold(nm.split("(")[0]) in DISPATCH else []
            for names, f in arms:                    # a dispatching switch stands for its arms, not as a whole
                ws = set().union(*(name_words(n) for n in names))
                units.append(((fq, names[0]), fq, names[0], "func", f | ws))
            if not arms and fq not in used and not PREVIEW.search(nm):
                units.append((fq, fq, None, t_cat.get(fq), sT.features(sym, ident) | name_words(fq)))
        src = {r["symbol"]: sS.features(sym_of[r["symbol"]], pairs.get) | name_words(r["symbol"]) for r in rows}
        if top is None:                              # top-level functions, met only through two paired uses
            top = {}
            for fq, sym in t_syms.items():
                if t_cat.get(fq) == "func" and fq not in used and "." not in fq.replace(o, "") and fq in T["top"]:
                    top[fq] = {f for f in sT.features(sym, ident) if f.startswith("sym:")} | name_words(fq)
                    for f in top[fq]:
                        if f.startswith("sym:"):
                            top_inv[f].append(fq)
        df = Counter()
        for fs in list(src.values()) + [u[4] for u in units]:
            df.update(fs)
        n = len(src) + len(units)
        for fq, fs in src.items():
            extra = {t for f in fs if f.startswith("sym:") for t in top_inv.get(f, ())}
            cands = [u for u in units if u[3] == cat_of.get(fq)] + [(t, t, None, "func", top[t]) for t in extra
                                                                    if cat_of.get(fq) == "func"]
            scored = []
            for key, t, case, cat, tf in cands:
                sh = fs & tf
                uses = sum(1 for f in sh if not f.startswith("w:"))
                words = len(sh) - uses
                if case is None and t in top and uses < 2:
                    continue
                if not (uses >= 2 or (uses and words) or words >= 2):
                    continue
                wt = lambda f: math.log(1 + n / df[f]) if df[f] else math.log(1 + n)  # noqa: E731
                sc = sum(wt(f) for f in sh) / math.sqrt(sum(wt(f) for f in fs) * sum(wt(f) for f in tf))
                if sc < (MIN_NAME_SCORE if not uses else MIN_BOTH_SCORE if words else MIN_MEMBER_SCORE):
                    continue                         # names alone must agree more; a use and a name word less
                scored.append((sc, key, t, case, sh))
            scored.sort(key=lambda x: -x[0])
            if scored and (len(scored) == 1 or scored[1][0] < MARGIN * scored[0][0]):
                best[fq] = scored[0]
    by_key = defaultdict(list)
    for fq, (sc, key, *_rest) in best.items():
        by_key[key].append((sc, fq))
    keep = []
    for row in out["missing"]:
        got = best.get(row["symbol"])
        if not got:
            keep.append(row)
            continue
        sc, key, t, case, sh = got
        if max(by_key[key])[1] != row["symbol"] or (case is None and t in used) or key in taken_arms:
            keep.append(row)
            continue
        if case is None:
            used.add(t)
        taken_arms.add(key)
        ev = sorted(sh, key=lambda f: (f.startswith("w:"), f))[:6]
        r = dict(row, target=t, confidence="structure", score=round(sc, 2), evidence=([f"case .{case}"] if case else []) + ev)
        if case:
            r["case"] = case
        out["matched"].append(r)
    out["missing"] = keep
