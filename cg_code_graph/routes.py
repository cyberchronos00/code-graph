"""Routes with their access guards, optionally restricted to routes that reach a write, a table or any sink.

`routes_report(st, writes="*")` answers "which routes reach a DB write, and what protects each of them?" in one call.
Guards are read from what the framework plugins record on route nodes, so the same query works across stacks:

  Laravel                       attrs.middleware (route and group middleware, e.g. `auth:api`)
  NestJS                        attrs.guards / interceptors / pipes (+ USES_MIDDLEWARE to canActivate/intercept)
  Express / Koa / Fastify / Hono / Elysia attrs.middleware (route and router-level, in mount order) + USES_MIDDLEWARE
  Next.js                       USES_MIDDLEWARE from `middleware.ts` matchers, attrs.wrapped_by (`withSession(handler)`)
  django-ninja                  attrs.auth (operation, router or API level `auth=`)
  Django / DRF                  attrs.access (view decorators, access mixins, permission_classes / authentication_classes)

A guard counts as *auth* when its name is a guard of a framework preset applied at index time (cg_code_graph/presets:
`login_required`, `IsAuthenticated`, `auth:sanctum`, `password.confirm` ...) or matches AUTH_PATTERN, tested on the
name's word tokens (name-based, and labelled as such in the output). Project-specific names come from .cg.yaml
`auth.extra_patterns` or `auth_pattern` (regexes tested on the raw name); preset `not_auth` names (`AllowAny`,
`csrf_protect`, `ThrottlerGuard`) never count. Each auth guard records `auth_by` (preset, name pattern, project pattern).
A route without auth whose guards verify a shared secret or signature (webhook signature checks, HMAC, Laravel `signed`
URLs; SECRET_PATTERN) is reported as SECRET-CHECKED instead of NO AUTH, and `unguarded` leaves it out (and says how
many it left out). The Laravel broadcasting auth route counts as auth: it rejects private / presence subscriptions
without an authenticated user and runs each channel's callback.
Laravel checks inside the action (`inline_guards` on the route: authorize, Gate, permission checks, a
FormRequest `authorize()`, controller middleware, a shared-secret compare) are listed on an `inline:` line.
`unguarded` hides a route with an unconditional inline check. `strict` keeps the route-level result.
"""
from __future__ import annotations

import json
import os
import re
from collections import defaultdict

from . import presets
from .core.model import PROPAGATING
from .core.store import GraphStore
from .coverage import answer_note, completeness_for, possibly_more
from . import query as Q

# name-based fallback for every stack (cg_code_graph/presets/common.yaml): matched against the guard name split into
# lower-case word tokens joined by "_" (ApiKeyGuard -> api_key_guard, auth:api -> auth_api, IsAuthenticated ->
# is_authenticated), so AuditLogInterceptor does not count as "login"
AUTH_PATTERN = presets.values("common", "auth", "token_pattern")
# shared-secret / signature verification (webhooks, signed URLs): the caller proves it knows a secret, not who it is
SECRET_PATTERN = presets.values("common", "secret", "token_pattern")
SECRET_RE = re.compile(SECRET_PATTERN)
WRITE_KINDS = ("WRITES_TABLE", "WRITES_COLUMN")
GUARD_ATTRS = (("guards", "guard"), ("interceptors", "interceptor"), ("pipes", "pipe"), ("auth", "auth"),
               ("access", "access"), ("wrapped_by", "wrapper"), ("middleware", "middleware"))
GUARD_SOURCES = ("Laravel route/group middleware, Nest guards/interceptors/pipes, Express/Koa/Fastify/Hono/Elysia route and router "
                 "middleware, Next.js middleware.ts matchers and handler wrappers, django-ninja auth=, Django view decorators / "
                 "access mixins and DRF permission_classes, FastAPI Depends()/Security() dependencies and Flask view decorators, "
                 "axum route_layer / from_fn / extractor auth, actix-web wrap / guard")


def _names(v) -> list[str]:
    if v is None or v is False or v == "" or v == []:
        return []
    if isinstance(v, (list, tuple)):
        return [x for i in v for x in _names(i)]
    if isinstance(v, dict):
        return _names(v.get("name"))
    s = str(v).strip()
    return [] if s in ("None", "null", "NOT_SET") else [s]


def tokens(name: str) -> str:
    """'ApiKeyGuard' -> 'api_key_guard', 'auth:api' -> 'auth_api', 'login_required' -> 'login_required'."""
    return "_".join(t.lower() for t in re.findall(r"[A-Z]?[a-z0-9]+|[A-Z]+(?![a-z])", name or ""))


def _meta_of(path: str | None) -> dict:
    if not path or not os.path.exists(path):
        return {}
    try:
        g = GraphStore(path)
        try:
            return g.meta()
        finally:
            g.db.close()
    except Exception:  # noqa: BLE001
        return {}


def guard_setup(st: GraphStore) -> dict:
    """Presets and .cg.yaml patterns recorded at index time, for the guard classification of `st` (a combined graph:
    the union over its repos). A graph indexed before presets were recorded gets every built-in preset."""
    metas = []
    try:
        m = st.meta()
    except Exception:  # noqa: BLE001
        m = {}
    if m.get("repos"):
        for r in m["repos"]:
            src = (m.get("sources") or {}).get(r)
            metas.append(_meta_of(src))
    else:
        metas.append(m)
    applied, auth_x, secret_x = [], [], []
    for mm in metas:
        stt = mm.get("stats") or {}
        pr = (stt.get("presets") or {}).get("applied")
        applied += pr if pr else presets.available()
        cfg = stt.get("config") or {}
        auth_x += (cfg.get("auth") or {}).get("extra_patterns") or []
        secret_x += (cfg.get("secret") or {}).get("extra_patterns") or []
    return {"applied": list(dict.fromkeys(applied or presets.available())),
            "auth_patterns": list(dict.fromkeys(auth_x)), "secret_patterns": list(dict.fromkeys(secret_x))}


class AuthMatcher:
    """Classifies guard names: project patterns (.cg.yaml auth.extra_patterns, --auth-pattern; regexes on the raw
    name), then the applied presets' not_auth and guards names, then the common token pattern."""

    def __init__(self, extra: str | None = None, applied: list[str] | None = None, auth_patterns=(), secret_patterns=()):
        self.applied = list(applied or presets.available())
        self.names = presets.guard_names(self.applied, "auth")
        self.not_auth = presets.guard_names(self.applied, "auth", "not_auth")
        self.secret_names = presets.guard_names(self.applied, "secret")
        self.session_only = presets.guard_names(self.applied, "auth", "session_only")
        self.base = re.compile(AUTH_PATTERN)
        pats = [*auth_patterns, *([extra] if extra else [])]
        self.project = [re.compile(p, re.I) for p in pats]
        self.secret_project = [re.compile(p, re.I) for p in secret_patterns]
        self.extra = re.compile(extra, re.I) if extra else None
        self.pattern = AUTH_PATTERN + "".join(f" | /{p}/i" for p in pats)

    def why(self, name: str) -> str | None:
        """'project pattern', 'preset <name>', 'name pattern', or None (not auth)."""
        if any(rx.search(name or "") for rx in self.project):
            return "project pattern"
        if self.not_auth.contains(name) or self.session_only.lookup(name):
            return None
        hit = self.names.lookup(name)
        if hit:
            return f"preset {hit[1]}"
        return "name pattern" if self.base.search(tokens(name)) else None

    def __call__(self, name: str) -> bool:
        return self.why(name) is not None

    def secret(self, name: str) -> bool:
        return bool(SECRET_RE.search(tokens(name)) or self.secret_names.lookup(name)
                    or any(rx.search(name or "") for rx in self.secret_project))


def route_guards(attrs: dict, mw_edges: list[dict], is_auth) -> list[dict]:
    """Every guard-like fact recorded on a route, deduplicated by name, each with kind, source and an auth flag."""
    out, seen = [], set()

    def add(name, kind, source, display=None, auth=None, checks=None, secret=None, guard_scope=None):
        k = (name or "").lower()
        if not name or k in seen:
            return
        seen.add(k)
        why = (is_auth.why(name) if hasattr(is_auth, "why") else ("name pattern" if is_auth(name) else None)) \
            if auth is None else ("framework" if auth else None)
        reject_codes = {int(x) for x in (checks or {}).get("rejects") or [] if str(x).isdigit() or isinstance(x, int)}
        auth_reject = bool(reject_codes & {401, 403}) or (
            checks and checks.get("effect") == "rejects" and not reject_codes)
        if why is None and checks and (auth_reject or checks.get("rejects_via")):
            # a FastAPI dependency whose source rejects the request (HTTPException 401 / 403, a security scheme,
            # or a nested dependency that does), whatever its name. Other reject statuses (503, 400) stay listed
            # and do not by themselves mark the guard [auth] (#189).
            scheme = checks.get("scheme")
            how = f"security scheme {scheme}" if scheme and scheme not in ("hmac",) else \
                f"via {checks['rejects_via']}" if checks.get("rejects_via") and not checks.get("rejects") else \
                "raises " + "/".join(str(x) for x in checks.get("rejects", []))
            if checks.get("checked_in") and not (scheme and scheme not in ("hmac",)):
                how += f" in {checks['checked_in'][0]}"       # a helper the dependency / middleware calls (#59)
            why = f"dependency check ({how})"
        g = {"name": display or name, "kind": kind, "source": source, "auth": why is not None,
             "secret": secret if secret is not None else
             is_auth.secret(name) if hasattr(is_auth, "secret") else bool(SECRET_RE.search(tokens(name)))}
        if why:
            g["auth_by"] = why
        if checks:
            g["checks"] = checks
        if guard_scope:
            g["guard_scope"] = guard_scope
        out.append(g)
    wh = attrs.get("webhook") or {}
    if wh.get("verified"):
        # a webhook receiver whose handler verifies the provider's signature (#37, cg_code_graph/webhooks.py)
        add(f"webhook signature ({wh.get('how')})", "webhook", wh.get("check") or "attrs.webhook", auth=False, secret=True)
    if attrs.get("broadcast_auth"):
        add("channel callbacks", "broadcast-auth", "Laravel BroadcastController: authenticated user + Broadcast::channel callback",
            auth=True)
    for key, kind in GUARD_ATTRS:
        v = attrs.get(key)
        for x in (v if isinstance(v, list) else [v]):
            if isinstance(x, dict) and (x.get("checks") or x.get("guard_scope")):
                add(_names(x)[0] if _names(x) else None, kind, f"attrs.{key}", checks=x.get("checks"),
                    guard_scope=x.get("guard_scope"))
        for n in _names(v):
            add(n, kind, f"attrs.{key}")
    for c in attrs.get("conditions") or []:
        if isinstance(c, str) and c.startswith("wrapped:"):
            add(c.split(":", 1)[1], "wrapper", "urlconf wrapper")
    for e in mw_edges:
        a = json.loads(e.get("attrs") or "{}")
        nm = a.get("name") or Q.short_id(e["dst"])
        add(nm, "middleware", f"USES_MIDDLEWARE {e['dst']}", display=Q.short_id(e["dst"]) if "#" in e["dst"] else nm)
    if wh.get("verified") and wh.get("check"):
        # a webhook receiver whose own middleware computes the provider signature (#189): that check is the
        # secret check already listed as "webhook signature", not a user auth guard. A signing guard that calls
        # a verifier in another file stays [auth] when it rejects 401 / 403.
        chk = str(wh["check"]).rpartition(":")[0].replace("\\", "/")
        own = set()
        for e in mw_edges:
            dst = e["dst"]
            if "#" in dst:
                f, _, sym = dst.split("#", 1)[1].partition("#")
                if f == chk:
                    own.add(sym.rsplit(".", 1)[-1].lower())
            elif "::" in dst:
                cls = dst.split(":", 1)[1].rsplit("::", 1)[0]
                if chk.rsplit("/", 1)[-1].rsplit(".", 1)[0].lower() == cls.rsplit("\\", 1)[-1].lower():
                    own.add((json.loads(e.get("attrs") or "{}").get("alias") or "").lower())
                    own.add(cls.rsplit("\\", 1)[-1].lower())
        own.discard("")
        for g in out:
            nm = g["name"].lower()
            if g["auth"] and (g.get("checks") or {}).get("scheme") == "hmac" and any(o == nm or o in nm for o in own):
                g["auth"] = False
                g.pop("auth_by", None)
                g["secret"] = True
    return out


def _hop(p: dict) -> str:
    f, _, ln = (p.get("at") or "?").rpartition(":")
    c = "" if p["confidence"] == "exact" else f"~{p['confidence'][0]}"
    return f"{p['kind']}@{os.path.basename(f)}:{ln}{c}{Q.conn_label(p)}"


def fmt_chain(path: list[dict], limit=8) -> str:
    if not path:
        return "(direct)"
    hops = [_hop(p) for p in path[:limit]]
    more = f" …+{len(path) - limit}" if len(path) > limit else ""
    return " → ".join(hops) + more + f" → {Q.short_id(path[-1]['to'])}"


def _route_loc(n: dict, attrs: dict) -> str:
    f = n.get("file") or "?"
    repo = attrs.get("repo")
    return f"{repo}/{f}:{n.get('line')}" if repo and not f.startswith(repo + "/") else f"{f}:{n.get('line')}"


def _clients(st: GraphStore, rid: str, limit=3) -> list[str]:
    out = []
    for m in st.q("SELECT src FROM edges WHERE kind='MATCHES_ROUTE' AND dst=?", (rid,)):
        for h in st.q("SELECT src, file, line FROM edges WHERE kind='HTTP_CALLS' AND dst=?", (m["src"],)):
            out.append(f"{Q.short_id(h['src'])} @{os.path.basename(h['file'] or '?')}:{h['line']}")
    return sorted(set(out))[:limit]


def fn_label(nid: str) -> str:
    """`method:App\\Services\\PaymentsClient::createPayment` -> `PaymentsClient::createPayment`."""
    sid = Q.short_id(nid)
    return sid.rsplit("\\", 1)[-1] if "::" in sid else sid


def _callbacks(st: GraphStore, rid: str, limit=3) -> list[str]:
    """Functions that register a URL of this route with an external party (REGISTERS_CALLBACK)."""
    return sorted({fn_label(r["src"]) for r in st.q("SELECT src FROM edges WHERE kind='REGISTERS_CALLBACK' AND dst=?", (rid,))})[:limit]


def _groups_for_writes(st: GraphStore, table: str | None) -> dict[str, dict]:
    """table -> {writer node -> first write edge}."""
    if table and table not in ("*", "any", "all"):
        t = table.split(":", 1)[1] if table.startswith("table:") else table
        rows = st.q("""SELECT src, kind, dst, file, line, confidence, attrs FROM edges
                       WHERE (kind='WRITES_TABLE' AND dst=?) OR (kind='WRITES_COLUMN' AND dst LIKE ?) ORDER BY file, line""",
                    (f"table:{t}", f"column:{t}.%"))
    else:
        rows = st.q("SELECT src, kind, dst, file, line, confidence, attrs FROM edges WHERE kind IN ('WRITES_TABLE','WRITES_COLUMN') ORDER BY file, line")
    groups: dict[str, dict] = defaultdict(dict)
    for r in rows:
        t = r["dst"].split(":", 1)[1].split(".")[0]
        groups[t].setdefault(r["src"], dict(r))
    return groups


def inline_auth(attrs: dict | None) -> bool:
    """An unconditional inline check protects the route (Laravel action checks, not route middleware)."""
    if not attrs:
        return False
    return any(isinstance(g, dict) and not g.get("conditional") for g in attrs.get("inline_guards") or [])


class GuardRefiner:
    """Route facts from beyond the route's own middleware (cg_code_graph/guard_facts.py): project-wide defaults, checks
    at the top of the handler, the Nest @Public() opt-out, and public-by-design routes. Not applied under `--strict`."""

    def __init__(self, st: GraphStore, mw: dict):
        from . import guard_facts as F
        self.F = F
        self.st, self.mw = st, mw
        self.facts = getattr(st, "_guard_facts", None)
        if self.facts is None:
            self.facts = st._guard_facts = F.Facts(st)
        self.handlers: dict[str, dict] = {}
        for r in st.q("SELECT e.src, e.file ef, e.line el, n.file nf, n.line nl, n.end_line ne FROM edges e "
                      "JOIN nodes n ON n.id = e.dst WHERE e.kind='ROUTES_TO' AND e.src LIKE 'route:%'"):
            self.handlers.setdefault(r["src"], dict(r))

    def _guard_file(self, rid: str, name: str):
        for e in self.mw.get(rid, []):
            a = json.loads(e.get("attrs") or "{}")
            if (a.get("name") or "") == name or Q.short_id(e["dst"]) == name:
                nd = self.st.node(e["dst"])
                return nd["file"] if nd else None
        return None

    def route(self, rid: str, n: dict, a: dict, g: list[dict], igs: list[dict], is_auth):
        F, extra = self.F, {}
        file = n.get("file")
        g = list(g)
        have = {x["name"].lower() for x in g}
        for x in self.facts.project_guards(a, file, is_auth):
            if x["name"].lower() not in have:
                g.append(x)
        g, public_by = self.facts.nest_public(a, g, lambda nm: self._guard_file(rid, nm))
        if public_by:
            extra["public"] = public_by
        if any(x["auth"] or x.get("secret") for x in g) or any(not x.get("conditional") for x in igs):
            return g, igs, extra
        uri = a.get("uri") or str(n.get("name") or "").split(" ", 1)[-1]
        reason, hidden = (None, True) if extra.get("public") else F.public_reason(a.get("method"), uri, file)
        if reason:
            extra["public"], extra["public_hidden"] = reason, hidden
        if re.search(r"(?:^|/)graphql(?:$|[/.])", str(a.get("uri") or "").lower()):
            extra["unsure"] = "GraphQL endpoint: access is checked per field / resolver"
        h = self.handlers.get(rid)
        if h:
            hf, hl = h["nf"] or h["ef"], h["nl"] or h["el"]
            lines = self.facts.lines(hf)
            if lines and hl:
                res = F.scan_body(lines, hl, h["ne"] if h["nf"] else None, py=str(hf).endswith(".py"))
                if res["guard"]:
                    gd = res["guard"]
                    igs = [*igs, {"name": gd["name"], "kind": "inline-check", "at": f"{hf}:{gd['at']}", "conditional": False,
                                  "how": gd["how"]}]
                elif res["unsure"] and "unsure" not in extra:
                    extra["unsure"] = res["unsure"]
        unknown = [x["name"] for x in g if not x["auth"] and not x.get("secret") and x["kind"] not in ("webhook",)
                   and F.PLAUSIBLE_CHECK.search(x["name"]) and not F.BENIGN_GUARDS.match(x["name"])]
        if unknown and "unsure" not in extra:
            extra["unsure"] = f"unclassified middleware / decorator {unknown[0]}"
        if "unsure" not in extra and not a.get("webhook") and re.search(r"(?:^|/)webhooks?(?:$|[/.])", str(a.get("uri") or "").lower()):
            extra["unsure"] = "webhook receiver whose verification is not recognised"
        return g, igs, extra


def _through_dispatch(gc, eids: list[int], start: str) -> bool:
    """Does the path (edge ids from `start`) take an OVERRIDDEN_BY / IMPLEMENTED_BY hop?"""
    node = start
    for eid in eids:
        for kind, e, dst, _r, _g in gc.fwd.get(node, ()):
            if e == eid:
                if kind in Q.DISPATCH_KINDS:
                    return True
                node = dst
                break
    return False


def unrolled_marker(u) -> str:
    """`  (unrolled: $genre = 'fiction')` for a route registered in a loop over literal data (#184, #220)."""
    if not isinstance(u, dict) or not isinstance(u.get("binding"), dict):
        return ""
    php = str(u.get("file") or "").endswith(".php")
    parts = []
    for k, v in u["binding"].items():
        key = f"${k}" if php else k
        parts.append(f"{key} = {v!r}" if isinstance(v, str) else f"{key} = {json.dumps(v)}")
    return f"  (unrolled: {', '.join(parts)})" if parts else "  (unrolled)"


def routes_report(st: GraphStore, writes: str | None = None, reaches: list[str] | None = None, missing: str | None = None,
                  unguarded: bool = False, strict: bool = False, auth_pattern: str | None = None, min_conf: str = "heuristic",
                  gate: str | None = "auto", platform: str | None = None, deadline: float | None = None) -> dict:
    """deadline: a time.time() value; past it the traversal stops with query.Deadline (starters' time budget)."""
    gs = guard_setup(st)
    is_auth = AuthMatcher(auth_pattern, gs["applied"], gs["auth_patterns"], gs["secret_patterns"])
    if gate == "auto":
        gate = Q.default_gate(st)
    routes = {r["id"]: dict(r) for r in st.q("SELECT id, name, file, line, module, attrs FROM nodes WHERE kind='route'")}
    if platform:
        from .platforms import exclusions
        xn = exclusions(st, platform)["nodes"]
        routes = {k: v for k, v in routes.items() if k not in xn}       # routes not registered on that target
    mw = defaultdict(list)
    for e in st.q("SELECT src, dst, attrs FROM edges WHERE kind='USES_MIDDLEWARE' AND src LIKE 'route:%'"):
        mw[e["src"]].append(dict(e))
    # what each route reaches: group label -> (targets, extra final hop per target)
    groups: dict[str, tuple[list[str], dict]] = {}
    mode, unresolved = "all", []
    if writes:
        mode = "writes"
        for t, ws in _groups_for_writes(st, writes).items():
            groups[f"writes {t}"] = (list(ws), ws)
    if reaches:
        mode = "reaches" if not writes else "writes+reaches"
        for spec in reaches:
            ids = Q.resolve_targets(st, spec)
            if not ids:
                unresolved.append(spec)
            groups[f"reaches {spec}"] = (ids, {})
    reached: dict[str, list[dict]] = defaultdict(list)
    labels = [k for k, (targets, _) in groups.items() if targets]
    if labels and routes:
        # one walk for all groups, restricted to what the routes reach: scales with the routes' reach, not with
        # routes x write targets (one reverse closure per table)
        gc = Q.GroupClosures(st, [groups[k][0] for k in labels], kinds=PROPAGATING, min_conf=min_conf,
                             exclude_gate=gate, platform=platform, within=list(routes), deadline=deadline)
        pairs = [(rid, i) for rid in routes for i in range(len(labels)) if gc.groups_of(rid) >> i & 1]
        pairs.sort(key=lambda x: x[1])
        pe = {pr: gc.path_edges(*pr) for pr in pairs}
        loose: set[tuple] = set()
        wl = [i for i, k in enumerate(labels) if k.startswith("writes ")]
        if wl and pairs:
            # #149: the override narrowing of `downstream` (receiver type, `$this`, `parent::`): a write reached only
            # through an override the route's receiver cannot dispatch to is dropped; one reached only through an
            # override hop with an unknown receiver is kept and marked
            wbits = sum(1 << i for i in wl)
            scope = {n for n in gc.levels if gc.groups_of(n) & wbits}
            rr = Q.ReceiverReach(st, gc.fwd, scope | set(routes))
            reach: dict[str, dict] = {}
            kept = []
            for rid, i in pairs:
                if i not in wl:
                    kept.append((rid, i))
                    continue
                if rid not in reach:
                    want = {t for j in wl for t in groups[labels[j]][0]}
                    reach[rid] = rr.walk(rid, want)
                hits = [(t, reach[rid][t]) for t in groups[labels[i]][0] if t in reach[rid]]
                if not hits:
                    continue
                sure = [h for h in hits if h[1][0]]
                if not sure:
                    loose.add((rid, i))
                if sure and _through_dispatch(gc, pe[(rid, i)], rid):
                    # the shortest path goes through an override hop; show the receiver-aware one
                    pe[(rid, i)] = min(sure, key=lambda h: len(h[1][1]))[1][1]
                kept.append((rid, i))
            pairs = kept
        hops = gc.hops([e for v in pe.values() for e in v])
        for rid, i in pairs:
            label, final = labels[i], groups[labels[i]][1]
            p = [hops[e] for e in pe[(rid, i)]]
            end = p[-1]["to"] if p else rid
            w = final.get(end)
            if w:
                p.append({"from": w["src"], "kind": w["kind"], "to": w["dst"], "at": f"{w['file']}:{w['line']}", "confidence": w["confidence"],
                          **({"connection": ci["connection"], "connection_default": ci["default"]} if (ci := Q.conn_of(w.get("attrs"))) else {})})
            reached[rid].append({"what": label, "via": Q.short_id(w["src"]) if w else None, "depth": len(pe[(rid, i)]) if i in wl else gc.depth(rid, i),
                                 "path": p, "path_confidence": Q.path_confidence(p),
                                 "gated_only": bool(gate) and not gc.reached(rid, i, live=True),
                                 **({"via_override": True} if (rid, i) in loose else {})})
    items = []
    refine = None if strict else GuardRefiner(st, mw)
    for rid, n in routes.items():
        if mode != "all" and rid not in reached:
            continue
        a = json.loads(n.get("attrs") or "{}")
        g = route_guards(a, mw.get(rid, []), is_auth)
        igs = [x for x in (a.get("inline_guards") or []) if isinstance(x, dict) and x.get("name")]
        extra = {}
        if refine:
            g, igs, extra = refine.route(rid, n, a, g, igs, is_auth)
        it = {"route": rid, "name": n["name"], "at": _route_loc(n, a), "framework": a.get("framework"), "guards": g,
              "has_auth": any(x["auth"] for x in g), "secret_checked": any(x.get("secret") for x in g),
              "inline_guards": igs, "inline_auth": any(not x.get("conditional") for x in igs), **extra,
              **({"response": a["response"]} if a.get("response") else {}),
              **({"webhook": a["webhook"]} if a.get("webhook") else {}),
              **({"unrolled_from": a["unrolled_from"]} if isinstance(a.get("unrolled_from"), dict) else {}),
              "reaches": sorted(reached.get(rid, []), key=lambda x: x["what"]),
              "clients": _clients(st, rid), "callbacks": _callbacks(st, rid)}
        items.append(it)
    total = len(items)
    flt = []
    def _guard_names(i):
        return [x["name"] for x in i["guards"]] + [x["name"] for x in i.get("inline_guards") or []]

    if missing:
        m = missing.lower()
        items = [i for i in items if not any(m in x.lower() for x in _guard_names(i))]
        flt.append(f"missing a guard matching '{missing}'")
    if unguarded:
        secret = [i for i in items if not i["has_auth"] and i["secret_checked"]]
        if strict:
            items = [i for i in items if not i["has_auth"] and not i["secret_checked"]]
            note = "no auth guard (strict: route guards only)"
        else:
            items = [i for i in items if not i["has_auth"] and not i["secret_checked"] and not i.get("inline_auth")]
            note = "no auth guard"
        flt.append(note + (f" ({len(secret)} secret-checked route(s) left out: "
                           f"{', '.join(i['name'] for i in secret[:4])}{' …' if len(secret) > 4 else ''})" if secret else ""))
    items.sort(key=lambda i: (i["has_auth"], i["secret_checked"], i["at"], i["name"]))
    below = []
    if mode != "all" and min_conf != "heuristic":
        # a stricter confidence level silently drops routes whose only chain has a resolved / heuristic hop: name them
        mine = {i["route"] for i in items}
        loose = routes_report(st, writes=writes, reaches=reaches, missing=missing, unguarded=unguarded, strict=strict,
                              auth_pattern=auth_pattern, min_conf="heuristic", gate=gate, platform=platform)
        below = [i["name"] for i in loose["items"] if i["route"] not in mine]
    return {"below_confidence": below, "mode": mode, "writes": writes, "reaches": reaches or [], "unresolved": unresolved, "filters": flt,
            "total_routes": len(routes), "matched": total, "items": items, "auth_pattern": is_auth.pattern, "gate": gate, "guard_presets": is_auth.applied,
            "write_tables": sorted({k.split(" ", 1)[1] for k in groups if k.startswith("writes ")}),
            "min_confidence": min_conf, **({"platform": _pinfo(st, platform)} if platform else {})}


def _pinfo(st: GraphStore, platform: str) -> dict:
    from .platforms import filter_info
    return filter_info(st, platform)


def explain_empty(st: GraphStore, res: dict) -> str:
    """Why a routes query came back empty, and what to run instead."""
    if not res["total_routes"]:
        pages = st.q("SELECT lang, count(*) c FROM nodes WHERE kind='page' GROUP BY lang ORDER BY c DESC")
        if pages:       # a mobile / desktop app: screens and navigations, not HTTP routes (#75)
            nav = st.q("SELECT count(*) c FROM edges WHERE kind='NAVIGATES_TO'")[0]["c"]
            via = {"swift": "SwiftUI WindowGroup / NavigationLink / navigationDestination", "dart": "Flutter routes",
                   "kotlin": "Compose navigation", "ts": "file-based or router pages"}
            kinds = "; ".join(f"{r['c']} {via.get(r['lang'], r['lang'] or 'app')}" for r in pages)
            first = (st.q("SELECT n.id FROM nodes n WHERE n.kind='page' AND EXISTS (SELECT 1 FROM edges e WHERE e.dst=n.id AND "
                          "e.kind='NAVIGATES_TO') ORDER BY n.file, n.line LIMIT 1")
                     or st.q("SELECT id FROM nodes WHERE kind='page' ORDER BY file, line LIMIT 1"))[0]["id"]
            np = sum(r['c'] for r in pages)
            return (f"`routes` lists server-side HTTP routes, and this graph has none. It has {np} app "
                    f"screen{'s' if np != 1 else ''} ({kinds}) and {nav} navigation edge{'s' if nav != 1 else ''} to them: `search '' --kind page` "
                    f"lists the screens, `downstream {first}` follows one, `node {first}` shows what navigates to it.")
        return ("no route nodes in this graph (the indexed project has no HTTP routes, or its framework is not detected; "
                "`stats` shows the node kinds). Try `reaches` / `impact` from the entry points that do exist.")
    if res["unresolved"]:
        return f"no node matches {', '.join(map(repr, res['unresolved']))}; try `search` to find the exact name."
    if res["mode"].startswith("writes") and not res["write_tables"]:
        t = res["writes"]
        if t and t not in ("*", "any", "all"):
            base = t.split(":", 1)[-1]
            near = [r["id"][6:] for r in st.q("SELECT id FROM nodes WHERE kind='table' AND id LIKE ? ORDER BY id LIMIT 6", (f"%{base}%",))]
            if not near:
                near = [r["id"][6:] for r in st.q("SELECT id FROM nodes WHERE kind='table' ORDER BY id LIMIT 12")]
            reads = st.q("SELECT count(*) c FROM edges WHERE kind IN ('READS_TABLE','READS_COLUMN') AND (dst=? OR dst LIKE ?)",
                         (f"table:{base}", f"column:{base}.%"))[0]["c"]
            if not st.q("SELECT 1 FROM nodes WHERE id=?", (f"table:{base}",)):
                return (f"no table '{base}' in the graph" + (f"; tables: {', '.join(near)}" if near else "") +
                        ". Table names are the DB names (e.g. Django `app_model`); `search` with kind=table lists them.")
            return (f"table '{base}' has no recorded writers ({reads} read edges). Writes through raw SQL strings, bulk "
                    f"helpers or admin form saves may not be modelled; try `reaches(['table:{base}'])` to see every dependent.")
        return "no write edges (WRITES_TABLE / WRITES_COLUMN) in this graph; try `reaches` with a table or column instead."
    if res["matched"] and res["filters"]:
        return (f"{res['matched']} route(s) match before filtering, and every one of them has a guard that satisfies the filter "
                f"({'; '.join(res['filters'])}). Drop the filter to see their guards.")
    if res["mode"] != "all":
        what = ", ".join(res["write_tables"]) if res["mode"].startswith("writes") else ", ".join(res["reaches"])
        return (f"no route reaches {what}: the code involved is reached only from other entry points (commands, jobs, "
                f"listeners, pages) or not at all. `reaches` on the same target shows which entry kinds do reach it.")
    return "no routes match."


def render_routes(res: dict, st: GraphStore | None = None, max_items: int = 60, paths: bool = True, compact: bool = False) -> str:
    what = {"all": "all routes", "writes": "routes reaching a write" + (f" to {res['writes']}" if res["writes"] not in ("*", "any", "all", None) else " (any table)"),
            "reaches": f"routes reaching {', '.join(res['reaches'])}",
            "writes+reaches": f"routes reaching a write to {res['writes']} and {', '.join(res['reaches'])}"}[res["mode"]]
    items = res["items"]
    comp = route_completeness(st) if st is not None else {"complete": True}
    res["completeness"] = comp
    more = possibly_more(comp)
    if not more:
        head = f"{what}: {res['matched']} of {res['total_routes']} routes"
    elif res["mode"] == "all":
        head = f"{what}: {res['matched']} indexed (possibly more: {more})"
    else:
        head = f"{what}: {res['matched']} of {res['total_routes']} indexed routes (possibly more: {more})"
    if res["filters"]:
        head += f" | filter: {'; '.join(res['filters'])} -> {len(items)}"
    na = sum(1 for i in items if not i["has_auth"] and not i.get("secret_checked") and not i.get("inline_auth"))
    ns = sum(1 for i in items if not i["has_auth"] and i.get("secret_checked"))
    out = [head, f"auth guard: {len(items) - na - ns} with, {na} without" + (f", {ns} secret-checked (signature / shared secret, no user auth)" if ns else "")
           + " (auth = a framework preset auth guard or a name matching the auth pattern)"]
    if res.get("platform"):
        from .platforms import render_filter
        out.insert(0, render_filter(res["platform"]))
    by = defaultdict(int)
    for i in items:
        for g in i["guards"]:
            if g.get("auth_by"):
                by[g["auth_by"]] += 1
    if any(k.startswith(("preset", "project")) for k in by):
        out.append("auth guards by source: " + ", ".join(f"{k} {v}" for k, v in sorted(by.items(), key=lambda kv: (-kv[1], kv[0]))))
    if res.get("below_confidence"):
        b = res["below_confidence"]
        out.append(f"+{len(b)} more route(s) match only through lower-confidence edges, hidden by "
                   f"min_confidence={res['min_confidence']}: {', '.join(b[:5])}{' …' if len(b) > 5 else ''}; "
                   f"min_confidence=heuristic (the default) includes them, each with its confidence label")
    if not items:
        out.append("")
        out.append(explain_empty(st, res) if st is not None else "no routes match")
        if more:
            out.append(answer_note(comp))
        return "\n".join(out)
    for i in items[:max_items]:
        from .guard_checks import format_guard_checks
        def _guard_bit(g):
            bit = f"{g['name']}{' [auth]' if g['auth'] else (' [secret]' if g.get('secret') else '')}"
            extra = format_guard_checks(g.get("checks"))
            if extra:
                bit += " " + extra
            if g.get("guard_scope") == "unknown":
                bit += " (may not apply)"
            return bit
        gs = ", ".join(_guard_bit(g) for g in i["guards"]) or "(none)"
        flag = "" if i["has_auth"] or i.get("inline_auth") else ("  SECRET-CHECKED" if i.get("secret_checked") else "  NO AUTH")
        if i.get("webhook") and not i["webhook"].get("verified"):
            if flag == "  SECRET-CHECKED":
                flag = ""   # a shared-secret guard does not verify the provider signature: the two labels contradict
            flag += f"  WEBHOOK UNVERIFIED ({i['webhook'].get('provider')})"
        out.append("")
        out.append(f"{i['name']}  @{i['at']}{unrolled_marker(i.get('unrolled_from'))}{flag}")
        out.append(f"    guards: {gs}")
        igs = i.get("inline_guards") or []
        if igs:
            parts = []
            for g in igs:
                kind = g.get("kind") or "permission"
                if g.get("conditional"):
                    kind += ", conditional"
                parts.append(f"{g['name']} [{kind}] {g.get('at') or ''}".rstrip())
            out.append(f"    inline: {', '.join(parts)}")
        if i.get("webhook"):
            w = i["webhook"]
            ev = w.get("events") or []
            out.append(f"    webhook: {w.get('provider')}, " + (f"verified at {w.get('check')}" if w.get("verified") else
                       "no signature check (reads " + ", ".join(w.get("headers") or []) + ")")
                       + (f"; events: {', '.join(ev[:8])}{' …' if len(ev) > 8 else ''}" if ev else ""))
        for r in i["reaches"][:6 if not compact else 3]:
            g = " [gated-only]" if r["gated_only"] else ""
            line = f"    {r['what']}{' via ' + r['via'] if r.get('via') else ''}{g} conf={r['path_confidence']}"
            if paths:
                line += "  " + fmt_chain(r["path"])
            out.append(line)
        if len(i["reaches"]) > (6 if not compact else 3):
            out.append(f"    … +{len(i['reaches']) - (6 if not compact else 3)} more")
        if i["clients"]:
            out.append(f"    called from: {'; '.join(i['clients'])}")
        if i.get("callbacks"):
            out.append(f"    client: external callback ({'; '.join(i['callbacks'])})")
    if len(items) > max_items:
        out.append(f"\n… +{len(items) - max_items} more routes (raise max_items)")
    out.append("")
    if compact:
        out.append("guards: route-level and global enhancers per framework; Laravel kernel middleware and Django's MIDDLEWARE setting "
                   "apply to every route and are not repeated per route.")
    else:
        out.append(f"guards come from route-level facts ({GUARD_SOURCES}); Laravel kernel middleware and Django's MIDDLEWARE "
                   f"setting apply to every route and are not repeated per route.")
    if any(i.get("inline_guards") for i in items):
        out.append("inline: access checks the handler runs before its own work (Laravel). "
                   "--unguarded hides an unconditional one; --unguarded --strict counts route guards only.")
    if more:
        out.append(answer_note(comp))
    return "\n".join(out)


def route_completeness(st: GraphStore) -> dict:
    """Completeness of a route list: route blind spots and files not indexed in every language of the index
    (unsupported languages are listed by `coverage`, not here)."""
    return completeness_for(st, categories=("route",), whole=True, unsupported=False)
