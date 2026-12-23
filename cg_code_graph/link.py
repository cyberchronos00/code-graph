"""Cross-repo linking: client HTTP endpoints -> route nodes of other repos.

link(backend_db, frontend_db, out_db) is the two-repo form. link_many(repos, out_db) merges N
graphs (role backend, frontend or both):
  * nodes/edges of every graph (`file` prefixed with the repo name, attrs.repo set),
  * an id that occurs in more than one repo is stored as `<repo>:<id>` and its edges are rewritten;
    unique ids are unchanged, so a two-repo link with no shared ids keeps the same ids,
  * MATCHES_ROUTE from every repo's http endpoints to routes of every other server repo,
  * entry tagging once over the union, plus the live-under-gate closure for the first server scenario.

Matching is deterministic (no guessing):
  - the client path is the extractor's URL template with the origin (scheme://host or the
    unknown server-URL placeholder) and query string removed;
  - backend URIs are tried at the path the server serves them under: a Laravel route of routes/api.php is
    stored with its API prefix (`apiPrefix` in bootstrap/app.php, a RouteServiceProvider group, `api` by
    default) and keeps its declared path in attrs.declared_uri. When no prefix configuration was found
    (the `api` default) the declared path is tried as well, and a route from an older graph without
    declared_uri gets the `/api` + uri variant (see route_uri_variants);
  - segments match when literal == literal, client placeholder <-> route {param},
    client literal -> route {param} (resolved), or a client segment with an embedded
    placeholder fully matches a route literal (heuristic, e.g. export.{format} ~ export.csv);
  - method must match (HEAD ~ GET); a client verb `ANY` matches only when one route fits the
    path, and that match is `heuristic`. The most specific route (most literal==literal segments)
    wins; ties are kept and marked heuristic (ambiguous).

Realtime: client channel subscriptions (channel_sub:<name>, from Echo / pusher-js / useEcho) get MATCHES_CHANNEL ->
the backend channel pattern they fit (`orders.{id}` ~ `orders.{orderId}`, a literal fits a {param} segment), and
LISTENS_FOR -> the backend broadcast event named by `.listen('X')` (`App\\Events\\X` by Echo's default namespace,
`.listen('.name')` by broadcastAs()). Endpoints called only from tests (attrs.test_only) are matched too, so
`tests` can follow them to routes, but they do not count in the match statistics or the uncalled-routes list.
"""
from __future__ import annotations

import json
import re
import sqlite3
import time
from collections import Counter, defaultdict
from pathlib import Path
from types import SimpleNamespace

from .core.model import CONFIDENCE_RANK
from .core.store import GraphStore


_API_ROUTE_FILE = re.compile(r"(^|/)routes/api(\.php$|/)")


def route_uri_variants(file: str | None, attrs: dict) -> list[tuple[str, str]]:
    """(variant, uri) pairs a route answers to. `file` is the route node's file (with or without a repo prefix).

    A Laravel route stores the served path (#191): attrs.uri carries the API prefix and attrs.declared_uri the
    path as written. The declared path is also tried when the prefix is Laravel's default rather than read from
    configuration. A route without declared_uri from routes/api.php (an older graph) gets the `/api` variant."""
    uri = attrs.get("uri")
    out = [("as-declared", uri)]
    declared = attrs.get("declared_uri")
    if declared:
        out = [("served", uri)]
        if attrs.get("prefix_from") == "laravel-default" and declared != uri:
            out.append(("declared, without the default /api prefix", declared))
        return out
    if _API_ROUTE_FILE.search(file or "") and uri and not uri.startswith("/api/"):
        out.append(("api-prefixed", "/api" + uri))
    return out

PARAM = re.compile(r"^\{(\w+)(\?)?\}$")
CATCH_ALL = re.compile(r"^\{(\w+)\*(\?)?\}$")   # {rest*} one or more segments, {rest*?} zero or more (TS routers, Next.js)
PH = re.compile(r"\{[^{}]*\}")


def _segs(p: str) -> list[str]:
    return [s for s in p.split("/") if s != ""]


def match_path(client: str, route: str) -> tuple[bool, dict]:
    c, r = _segs(client), _segs(route)
    info = {"lit": 0, "param": 0, "lit_into_param": 0, "ph_into_lit": 0}
    if len(c) > len(r) and not (r and CATCH_ALL.match(r[-1])):
        return False, info
    for i, rs in enumerate(r):
        cm = CATCH_ALL.match(rs)
        if cm and i == len(r) - 1:
            rest = c[i:]
            if not rest and not cm.group(2):
                return False, info
            info["lit_into_param" if any(not PH.search(x) for x in rest) else "param"] += 1
            return True, info
        pm = PARAM.match(rs)
        if i >= len(c):
            if pm and pm.group(2):
                continue  # optional trailing param
            return False, info
        cs = c[i]
        c_is_ph = bool(PARAM.match(cs)) or cs == "{?}"
        if pm:
            if c_is_ph:
                info["param"] += 1
            else:
                info["lit_into_param"] += 1
            continue
        if cs == rs:
            info["lit"] += 1
            continue
        if PH.search(rs):  # route segment with embedded params, e.g. export.{format}
            if PH.sub("{}", cs) == PH.sub("{}", rs):
                info["param"] += 1
                continue
            rrx = "^" + "".join("[^/]+" if PH.fullmatch(part) else re.escape(part) for part in re.split(r"(\{[^{}]*\})", rs)) + "$"
            if not PH.search(cs) and re.match(rrx, cs):
                info["lit_into_param"] += 1
                continue
        if PH.search(cs):
            rx = "^" + "".join("[^/]+" if PH.fullmatch(part) else re.escape(part) for part in re.split(r"(\{[^{}]*\})", cs)) + "$"
            if re.match(rx, rs):
                info["ph_into_lit"] += 1
                continue
        return False, info
    return True, info


def _method_ok(cm: str, rm: str) -> bool:
    if (cm or "").upper() == "ANY":
        return True
    rms = set(rm.upper().replace("|", ",").split(","))
    return cm in rms or "ANY" in rms or (cm == "HEAD" and "GET" in rms)


_BASE_SEG = re.compile(r"^(api|v\d+)$", re.I)


def suffix_candidates(path: str, routes: list[dict]):
    """Align the client path with the end of a route only when the dropped prefix is a base path (`api`, `v1`)."""
    cs = _segs(path)
    out = []
    for r in routes:
        us = _segs(r["uri"])
        if len(us) <= len(cs):
            continue
        dropped = us[:len(us) - len(cs)]
        if any(not _BASE_SEG.match(seg) for seg in dropped):
            continue
        ok, info = match_path("/" + "/".join(cs), "/" + "/".join(us[len(us) - len(cs):]))
        if ok and info["lit"] > 0:
            out.append((r, "suffix", info))
    return out


def known_origin_text(attrs: dict) -> str | None:
    """Env placeholder or literal base URL, when the client recorded one."""
    kind = attrs.get("origin_kind")
    origin = attrs.get("origin") or ""
    base = attrs.get("base") or {}
    if not isinstance(base, dict):
        base = {}
    parts = [origin, base.get("placeholder") or "", base.get("value") or ""]
    text = " ".join(p for p in parts if isinstance(p, str) and p)
    if kind == "env" or (isinstance(origin, str) and origin.startswith("{env.")):
        return text or None
    if kind == "other" or "://" in text:
        return text or None
    return None


_GENERIC_ORIGIN = {"env", "base", "url", "uri", "api", "app", "http", "https", "host", "origin", "endpoint", "service",
                   "internal", "server", "backend", "public", "private", "remote", "domain", "root", "prefix", "path",
                   "address", "addr", "runtime", "config", "runtimeconfig", "process", "import", "meta", "window",
                   "location", "nuxt", "next", "vite", "react", "expo", "vue", "localhost", "www", "com"}


def repos_for_origin(text: str, servers: list[str]) -> list[str] | None:
    """Server names named by the origin.

    ``None`` when the origin is a generic API base (``API_BASE_URL``) and does not name a repo:
    matching stays as it was. ``[]`` when it names a service that is not one of ``servers``.
    """
    # camelCase splits (runtimeConfig.public.apiBase -> runtime config public api base); `-`, `_` and `.` all separate,
    # so ORDERS_API_URL names an orders-api repo
    split = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text).lower()
    norm = "-" + "-".join(re.findall(r"[a-z0-9]+", split)) + "-"
    hits = []
    for name in servers:
        token = "-".join(re.findall(r"[a-z0-9]+", re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name).lower()))
        if len(token) < 3:
            continue
        if f"-{token}-" in norm:
            hits.append(name)
    if hits:
        return hits
    tokens = [t for t in re.findall(r"[a-z][a-z0-9]+", split) if t not in _GENERIC_ORIGIN]
    if not tokens:
        return None
    return []


def origin_group_key(attrs: dict) -> str | None:
    """Origin text that groups a client's calls. Prefer the recorded origin, then the base placeholder."""
    origin = attrs.get("origin")
    if isinstance(origin, str) and origin:
        return origin
    base = attrs.get("base") or {}
    if isinstance(base, dict):
        placeholder = base.get("placeholder")
        if isinstance(placeholder, str) and placeholder:
            return placeholder
        value = base.get("value")
        if isinstance(value, str) and value:
            return value
    return known_origin_text(attrs)


def unique_path_match(res: dict) -> dict | None:
    """The single exact or resolved path match. Suffix and heuristic matches are not evidence of an owner."""
    matched = res.get("matched") or []
    if len(matched) != 1:
        return None
    hit = matched[0]
    if hit.get("confidence") not in ("exact", "resolved"):
        return None
    if "suffix" in (hit.get("uri_variant") or ""):
        return None
    return hit


def remaining_for_learned_owner(res: dict) -> bool:
    """Heuristic / suffix, ambiguous, or unmatched because the suffix (or path) was ambiguous."""
    matched = res.get("matched") or []
    if len(matched) > 1:
        return True
    if len(matched) == 1:
        hit = matched[0]
        return hit.get("confidence") == "heuristic" or "suffix" in (hit.get("uri_variant") or "")
    return "ambiguous" in (res.get("reason") or "")


def learn_generic_origin_owners(results: list[dict], route_by_id: dict, by_server: dict) -> list[dict]:
    """Second pass: a generic origin whose exact matches all land in one server is served by that server.

    Remaining heuristic / suffix, ambiguous, and unmatched-due-to-ambiguity calls of that origin are rematched
    against the learned server only. Disagreeing exact matches, or none, leave the origin untouched.
    Single-backend targets are skipped.
    """
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for res in results:
        key = res.get("_origin_key")
        if not key or res.get("_named_owner"):
            continue
        targets = res.get("_servers") or []
        if len(targets) < 2:
            continue
        if repos_for_origin(key, targets) is not None:
            continue
        groups[(res["_client"], key)].append(res)
    learned = []
    for (client, origin), rows in groups.items():
        servers = set()
        for res in rows:
            hit = unique_path_match(res)
            if not hit:
                continue
            route = route_by_id.get(hit["route"])
            if route:
                servers.add(route["server"])
        if len(servers) != 1:
            continue
        owner = next(iter(servers))
        learned.append({"client": client, "origin": origin, "owner": owner, "how": "learned"})
        for res in rows:
            res["origin_owner"] = "learned"
            res["origin_owner_repo"] = owner
            if not remaining_for_learned_owner(res):
                continue
            a = res["_http"]
            pool = [rt for rt in by_server[owner] if rt["server"] == owner]
            rematch = match_endpoint(a["method"], a["path"], pool, a.get("origin_kind", "api"), a.get("origin"),
                                     base_prefix=res.get("_bp") or None)
            rematch.update({"endpoint": res["endpoint"], "method": res["method"], "calls": res["calls"],
                            "_client": res["_client"], "_servers": res["_servers"], "_http": a, "_bp": res.get("_bp"),
                            "_origin_key": origin, "_named_owner": None, "_pool_servers": res["_pool_servers"],
                            "origin_owner": "learned", "origin_owner_repo": owner})
            res.clear()
            res.update(rematch)
    return learned


def match_endpoint(method: str, path: str, routes: list[dict], origin_kind: str = "api", origin: str | None = None,
                   base_prefix: str | None = None) -> dict:
    """base_prefix: path part of a configured base URL already folded into `path` (http node attrs.base); when the
    full path matches nothing, the path without it is tried as an unknown-origin path (heuristic)."""
    if base_prefix and path.startswith(base_prefix + "/"):
        res = match_endpoint(method, path, routes, origin_kind, origin)
        if res["matched"]:
            return res
        alt = match_endpoint(method, path[len(base_prefix):], routes, "unknown", origin)
        if alt["matched"]:
            for m in alt["matched"]:
                m["uri_variant"] = f"{m['uri_variant']}, without configured base {base_prefix}"
                m["confidence"] = "heuristic"
            alt["path"] = path
            return alt
        return res
    if "{?}" in path or path in ("", "/") or re.fullmatch(r"(/\{[^{}]*\})*", path or ""):
        return {"matched": [], "reason": "dynamic URL: path not statically resolvable", "path": path}
    if origin_kind == "other" and method != "WS":
        return {"matched": [], "reason": f"not a backend URL: other origin {origin}", "path": path}
    if origin_kind == "other" and method == "WS":
        origin_kind = "api"          # a WebSocket URL names the socket server; match the path like a backend route
    if origin_kind == "same-origin" and not path.startswith("/api/"):
        return {"matched": [], "reason": "not a backend URL: same-origin relative URL (served by the frontend itself)", "path": path}
    hits, method_miss = [], []
    for r in routes:
        for variant, uri in r["uris"]:
            ok, info = match_path(path, uri)
            if not ok or info["lit"] == 0:
                continue  # at least one literal segment must agree (no "/x" ~ "/{param}" matches)
            if _method_ok(method, r["method"]):
                hits.append((r, variant, info))
            else:
                method_miss.append(r)
            break
    if not hits and origin_kind in ("unknown", "env"):
        sx = [h for h in suffix_candidates(path, routes) if _method_ok(method, h[0]["method"])]
        if len(sx) > 1:   # prefer the most specific alignment (literal over param, param over placeholder-into-literal)
            rank = lambda h: (h[2]["lit"], h[2]["param"], -h[2]["lit_into_param"], -h[2]["ph_into_lit"])
            best = max(rank(h) for h in sx)
            if sum(1 for h in sx if rank(h) == best) == 1:
                sx = [h for h in sx if rank(h) == best]
        if len(sx) == 1:
            r, variant, info = sx[0]
            return {"matched": [{"route": r["id"], "uri_variant": "suffix (origin unknown)", "confidence": "heuristic", "segments": info}], "path": path}
        if sx:
            return {"matched": [], "path": path, "reason": f"origin unknown and suffix match ambiguous ({len(sx)} routes)", "near": [h[0]["id"] for h in sx][:3]}
    if not hits:
        if method_miss:
            return {"matched": [], "path": path, "reason": f"method mismatch: path exists only as {sorted({m['method'] for m in method_miss})}",
                    "near": [m["id"] for m in method_miss][:3]}
        first = _segs(path)[:1]
        roots = {_segs(u)[0] for r in routes for _, u in r["uris"] if _segs(u)}
        if not first or first[0] not in roots:
            return {"matched": [], "path": path, "reason": "not a backend URL (no route shares its first segment: local asset / device bridge / external)"}
        best, bl = None, -1
        cs = _segs(path)
        for r in routes:
            us = _segs(r["uri"])
            k = 0
            while k < min(len(cs), len(us)) and (cs[k] == us[k] or PARAM.match(us[k]) or PARAM.match(cs[k])):
                k += 1
            if k > bl:
                best, bl = r, k
        return {"matched": [], "path": path, "reason": "no backend route matches this path",
                "closest": best["id"] if best else None, "common_prefix_segments": bl}
    # most specific: fewest placeholder->literal fits, then most literal==literal segments
    key = lambda h: (-h[2]["ph_into_lit"], h[2]["lit"])
    top = max(key(h) for h in hits)
    best = [h for h in hits if key(h) == top]
    if method.upper() == "ANY":
        if len(best) != 1:
            return {"matched": [], "path": path, "reason": "ANY verb matches only a unique path",
                    "near": [h[0]["id"] for h in best][:3]}
        r, variant, info = best[0]
        return {"matched": [{"route": r["id"], "uri_variant": variant, "confidence": "heuristic", "segments": info}],
                "path": path}
    out = []
    for r, variant, info in best:
        conf = "exact"
        if info["lit_into_param"]:
            conf = "resolved"
        if info["ph_into_lit"]:
            conf = "heuristic"
        # several routes equally specific -> ambiguous, unless the placeholder fans out over literals (export.{format})
        if len(best) > 1 and not info["ph_into_lit"]:
            conf = "heuristic"
        if origin_kind == "unknown":
            conf = "heuristic"  # base not traced to the API client config
        elif origin_kind == "env" and conf == "exact":
            conf = "resolved"  # base is a configured server URL (env key) whose value is not in the repo
        out.append({"route": r["id"], "uri_variant": variant, "confidence": conf, "segments": info})
    return {"matched": out, "path": path}


def tag_entries_rows(nodes: list, edges: list, prop: set, skip_gate: str | None = None):
    from .indexer import tag_entries
    b = SimpleNamespace(nodes={n.id: n for n in nodes}, edges={i: e for i, e in enumerate(edges) if e.kind in prop})
    return tag_entries(b, skip_gate=skip_gate)


_ROLES = ("backend", "frontend", "both")
# These ids name one logical thing across repos (one database, one protocol endpoint). Other collisions
# (two classes, two routes, two client calls with the same id) are stored as `<repo>:<id>`.
_SHARED_ID_KINDS = ("external", "endpoint")


def _id_kind(nid: str) -> str:
    return nid.split(":", 1)[0]


def _is_server(role: str) -> bool:
    return role in ("backend", "both")


def _is_client(role: str, mode: str) -> bool:
    """`frontend` mode (the two-repo `link`) matches frontend and both.
    `all` matches every repo, so a backend can call another backend."""
    return role in ("frontend", "both") if mode == "frontend" else True


def link(backend_db: str, frontend_db: str, out_db: str, backend_name="backend", frontend_name="frontend") -> dict:
    """Two-repo shorthand. Same ids and edges as link_many when no node id is shared."""
    return link_many(
        [(backend_name, backend_db, "backend"), (frontend_name, frontend_db, "frontend")],
        out_db, clients="frontend")


def link_many(repos: list[tuple[str, str, str]], out_db: str, *, allow: dict | None = None,
              clients: str = "all") -> dict:
    """Merge N graphs into `out_db`. `repos` is `(name, db_path, role)` with role backend, frontend or both.
    `allow` maps a client repo to the server names it may call (others call every other server).
    `clients` is `all` (every repo's http nodes) or `frontend` (frontend role only)."""
    if clients not in ("all", "frontend"):
        raise ValueError(f"clients must be 'all' or 'frontend', got {clients!r}")
    for name, _path, role in repos:
        if not name:
            raise ValueError("repo names must be unique and non-empty")
        if role not in _ROLES:
            raise ValueError(f"role {role!r} for {name} must be backend, frontend or both")
    # The same checkout linked to itself (one DB, one name, both roles) keeps a single copy of each id
    # and matches its own HTTP calls to its own routes.
    folded_self = False
    if len({n for n, _, _ in repos}) != len(repos):
        merged: dict[str, list] = {}
        order: list[str] = []
        for name, path, role in repos:
            resolved = str(Path(path).resolve())
            prev = merged.get(name)
            if prev is None:
                merged[name] = [resolved, role]
                order.append(name)
            elif prev[0] != resolved:
                raise ValueError("repo names must be unique and non-empty")
            elif prev[1] != role:
                prev[1] = "both"
                folded_self = True
        repos = [(n, merged[n][0], merged[n][1]) for n in order]
    names = [n for n, _, _ in repos]
    t0 = time.time()
    store = GraphStore.create(out_db)
    db = store.db
    server_names = [n for n, _, role in repos if _is_server(role)]
    client_names = [n for n, _, role in repos if _is_client(role, clients)]
    stats = {
        "backend": server_names[0] if len(server_names) == 1 else ",".join(server_names),
        "frontend": client_names[0] if len(client_names) == 1 else ",".join(client_names),
    }
    allow = allow or {}

    def q(sql, params=()):
        cur = db.execute(sql, params)
        rows = cur.fetchall()
        cur.close()
        return rows

    per_ids: dict[str, list] = {}
    externals: list = []
    for name, path, _role in repos:
        db.execute("ATTACH DATABASE ? AS src", (str(path),))
        try:
            per_ids[name] = [r[0] for r in q("SELECT id FROM src.nodes")]
            try:
                got = q("SELECT value FROM src.meta WHERE key='stats'")
            except sqlite3.OperationalError:
                got = []
            if got:
                externals += ((json.loads(got[0][0]).get("config") or {}).get("protocols") or {}).get("external") or []
        finally:
            db.commit()
            db.execute("DETACH DATABASE src")
    collided = {i for i, n in Counter(i for ids in per_ids.values() for i in set(ids)).items() if n > 1}
    collisions = {i for i in collided if _id_kind(i) not in _SHARED_ID_KINDS}
    db.execute("CREATE TEMP TABLE cg_id_collisions(id TEXT PRIMARY KEY)")
    if collisions:
        db.executemany("INSERT INTO cg_id_collisions VALUES (?)", [(i,) for i in collisions])

    def mid(repo: str, nid: str) -> str:
        return f"{repo}:{nid}" if nid in collisions else nid

    routes: list[dict] = []
    http_rows: list[tuple] = []          # (client, id, attrs, test_only)
    calls_by_ep: dict = defaultdict(list)
    fe_classes: dict[str, dict] = {}
    be_classes: dict[str, dict] = {}
    chans, subs, events, on = [], [], {}, defaultdict(set)
    scen: list = []
    for name, path, role in repos:
        db.execute("ATTACH DATABASE ? AS src", (str(path),))
        try:
            q("""INSERT OR IGNORE INTO nodes
                SELECT CASE WHEN id IN (SELECT id FROM cg_id_collisions) THEN ? || ':' || id ELSE id END,
                       kind, name, fqn, CASE WHEN file IS NULL THEN NULL ELSE ? || '/' || file END,
                       line, end_line, module, doc, lang, entry_kind,
                       json_set(coalesce(attrs, '{}'), '$.repo', ?)
                FROM src.nodes""", (name, name, name))
            q("""INSERT INTO edges(src,dst,kind,file,line,confidence,conf_rank,attrs,gate)
                SELECT CASE WHEN src IN (SELECT id FROM cg_id_collisions) THEN ? || ':' || src ELSE src END,
                       CASE WHEN dst IN (SELECT id FROM cg_id_collisions) THEN ? || ':' || dst ELSE dst END,
                       kind, CASE WHEN file IS NULL THEN NULL ELSE ? || '/' || file END,
                       line, confidence, conf_rank, attrs, gate
                FROM src.edges""", (name, name, name))
            stats[f"{name}_nodes"] = len(per_ids[name])
            stats[f"{name}_id_collisions"] = sum(1 for i in per_ids[name] if i in collided)
            stats[f"{name}_edges"] = q("SELECT count(*) FROM src.edges")[0][0]
            if _is_server(role):
                q("INSERT OR REPLACE INTO gate_predicates SELECT * FROM src.gate_predicates")
                scen += [r[0] for r in q("SELECT DISTINCT scenario FROM src.node_entry_live")]
                be_classes[name] = {r[0]: json.loads(r[1] or "{}") for r in q(
                    "SELECT id, attrs FROM src.nodes WHERE kind='class' AND attrs LIKE '%schema_fields%'")}
                for r in q("SELECT id, file, attrs, line FROM src.nodes WHERE kind='route'"):
                    a = json.loads(r[2] or "{}")
                    uri, method = a.get("uri"), a.get("method")
                    if not uri or not method:
                        continue
                    uris = route_uri_variants(r[1], a)
                    routes.append({"id": mid(name, r[0]), "uri": uri, "method": method, "uris": uris, "server": name,
                                   "file": f"{name}/{r[1]}" if r[1] else None, "line": r[3],
                                   "attrs": dict(a, _file=r[1], _line=r[3])})
                for r in q("SELECT id, attrs, file, line FROM src.nodes WHERE kind='channel'"):
                    chans.append((mid(name, r[0]), json.loads(r[1] or "{}"), f"{name}/{r[2]}" if r[2] else None, r[3]))
                for r in q("SELECT id, attrs FROM src.nodes WHERE kind='event'"):
                    a = json.loads(r[1] or "{}")
                    if a.get("broadcast"):
                        events[mid(name, r[0])] = a
                for r in q("SELECT src, dst FROM src.edges WHERE kind='BROADCASTS_ON'"):
                    on[mid(name, r[1])].add(mid(name, r[0]))
            if _is_client(role, clients):
                fe_classes[name] = {r[0]: json.loads(r[1] or "{}") for r in q(
                    "SELECT id, attrs FROM src.nodes WHERE kind='class' AND (attrs LIKE '%json_from%' OR attrs LIKE '%enum_values%' OR attrs LIKE '%json_to%')")}
                for r in q("SELECT id, attrs FROM src.nodes WHERE kind='http'"):
                    a = json.loads(r[1] or "{}")
                    http_rows.append((name, mid(name, r[0]), a, a.get("test_only") in (1, True)))
                for e in q("SELECT src, dst, file, line, confidence, attrs FROM src.edges WHERE kind='HTTP_CALLS'"):
                    calls_by_ep[mid(name, e[1])].append({"src": mid(name, e[0]), "at": f"{name}/{e[2]}:{e[3]}",
                                                        "confidence": e[4], **json.loads(e[5] or "{}")})
                for r in q("SELECT id, attrs FROM src.nodes WHERE kind='channel_sub'"):
                    subs.append((mid(name, r[0]), json.loads(r[1] or "{}")))
        finally:
            db.commit()
            db.execute("DETACH DATABASE src")
    db.commit()
    # ---- match each client's endpoints against every other allowed server's routes
    from .plugins.ts.baseurl import base_path
    by_server: dict[str, list] = defaultdict(list)
    for rt in routes:
        by_server[rt["server"]].append(rt)
    results = []
    matched_origins: set[tuple[str, str]] = set()
    route_by_id = {rt["id"]: rt for rt in routes}
    for client, ep_id, a, _test in http_rows:
        targets = [s for s in server_names if (s != client or folded_self) and (client not in allow or s in allow[client])]
        pool = [rt for s in targets for rt in by_server[s]]
        bp = base_path((a.get("base") or {}).get("value") or "") if a.get("base") else None
        origin_text = known_origin_text(a)
        owners = repos_for_origin(origin_text, targets) if origin_text else None
        named_owner = owners[0] if owners is not None and len(owners) == 1 else None
        if named_owner:
            pool = [rt for rt in pool if rt["server"] == named_owner]
        res = match_endpoint(a["method"], a["path"], pool, a.get("origin_kind", "api"), a.get("origin"), base_prefix=bp or None)
        if origin_text and owners == [] and not res.get("matched") and a.get("origin_kind") != "other":
            reason = res.get("reason") or ""
            if reason.startswith(("no backend route", "not a backend URL")) or "suffix" in reason:
                res["_reason_before_external"] = reason
                res["_origin_text"] = origin_text
                res["reason"] = "external (other origin)"
        elif origin_text and res.get("matched"):
            matched_origins.add((client, origin_text))
        res.update({"endpoint": ep_id, "method": a["method"], "calls": calls_by_ep.get(ep_id, []),
                    "_client": client, "_servers": targets, "_http": a, "_bp": bp,
                    "_origin_key": origin_group_key(a), "_named_owner": named_owner,
                    "_pool_servers": [s for s in targets]})
        if named_owner and len(targets) > 1:
            res["origin_owner"] = "named"
            res["origin_owner_repo"] = named_owner
        results.append(res)
    for res in results:
        # an origin whose other calls from this client matched a linked server is that backend, not an external one
        before = res.pop("_reason_before_external", None)
        origin_for_external = res.pop("_origin_text", None)
        if before is not None and (res["_client"], origin_for_external) in matched_origins:
            res["reason"] = before
    origin_owners = learn_generic_origin_owners(results, route_by_id, by_server)
    seen_owners = {(row["client"], row["origin"], row["owner"], row["how"]) for row in origin_owners}
    for res in results:
        if res.get("origin_owner") != "named":
            continue
        row = {"client": res["_client"], "origin": res.get("_origin_key"), "owner": res["origin_owner_repo"], "how": "named"}
        key = (row["client"], row["origin"], row["owner"], row["how"])
        if key not in seen_owners:
            seen_owners.add(key)
            origin_owners.append(row)
    new_edges = []
    for res in results:
        a = res["_http"]
        pool = [rt for s in res["_pool_servers"] for rt in by_server[s]]
        if res.get("origin_owner_repo"):
            pool = [rt for rt in pool if rt["server"] == res["origin_owner_repo"]]
        rmap = {r["id"]: r for r in pool}
        for m in res["matched"]:
            rr = rmap.get(m["route"]) or route_by_id[m["route"]]
            edge_attrs = {"client_path": a["path"], "uri_variant": m["uri_variant"], "segments": m["segments"]}
            if res.get("origin_owner"):
                edge_attrs["origin_owner"] = res["origin_owner"]
                edge_attrs["origin_owner_repo"] = res["origin_owner_repo"]
            new_edges.append((res["endpoint"], m["route"], "MATCHES_ROUTE", rr["file"], rr["line"], m["confidence"],
                              CONFIDENCE_RANK[m["confidence"]], json.dumps(edge_attrs), None))
        res.pop("_http", None)
        res.pop("_bp", None)
        res.pop("_origin_key", None)
        res.pop("_named_owner", None)
        res.pop("_pool_servers", None)
    db.executemany("INSERT INTO edges(src,dst,kind,file,line,confidence,conf_rank,attrs,gate) VALUES (?,?,?,?,?,?,?,?,?)", new_edges)
    db.commit()
    subscriptions = pair_subscriber_urls(db, routes, server_names, allow, folded_self)
    stats.update(link_channels(db, chans, subs, events, on))
    if externals:
        db.execute("INSERT OR REPLACE INTO meta VALUES ('stats', ?)", (json.dumps({"config": {"protocols": {"external": externals}}}),))
        db.commit()
    from .protocols import link_db as link_protocols
    if (pr := link_protocols(db)):      # only graphs with endpoints of the #31 protocols (MQTT, Socket.IO, ...)
        stats["protocols"] = pr
    test_only = {ep for _client, ep, _a, test in http_rows if test}
    test_results = [r for r in results if r["endpoint"] in test_only]
    results = [r for r in results if r["endpoint"] not in test_only]
    # ---- payload / field contract checks + routes without a client caller
    from .payload import Checker
    rmap = {r["id"]: r for r in routes}
    issues = []
    called = set()
    for res in results:
        for m in res["matched"]:
            called.add(m["route"])
        if len(res["matched"]) != 1:
            continue
        rr = rmap[res["matched"][0]["route"]]
        checker = Checker(fe_classes.get(res["_client"], {}), be_classes.get(rr["server"], {}), res["_client"], rr["server"])
        for c in res["calls"]:
            try:
                issues += checker.check(res["endpoint"], rr["id"], rr["attrs"], c)
            except Exception as ex:  # a malformed fact must not abort linking
                issues.append({"endpoint": res["endpoint"], "route": rr["id"], "kind": "checker_error", "severity": "info", "message": str(ex)[:200]})
    db.execute("""CREATE TABLE IF NOT EXISTS payload_checks (endpoint TEXT, route TEXT, kind TEXT, severity TEXT, message TEXT,
                  client_at TEXT, server_at TEXT, details TEXT)""")
    db.executemany("INSERT INTO payload_checks VALUES (?,?,?,?,?,?,?,?)",
                   [(i.get("endpoint"), i.get("route"), i["kind"], i["severity"], i["message"], i.get("client_at"), i.get("server_at"),
                     json.dumps({k: v for k, v in i.items() if k not in ("endpoint", "route", "kind", "severity", "message", "client_at", "server_at")}))
                    for i in issues])
    callbacks = external_callbacks(db, rmap)
    called_back = {c["route"] for c in callbacks}
    called |= {x["route"] for x in subscriptions if x["route"]}
    uncalled = [{"route": r["id"], "at": f"{r['file']}:{r['line']}", "framework": r["attrs"].get("framework"), "auth": r["attrs"].get("auth")}
                for r in routes if r["id"] not in called and r["id"] not in called_back and r["attrs"].get("mounted", True) is not False
                and r["attrs"].get("framework") not in ("django-admin",)]
    db.commit()
    # ---- entry tagging over the union
    prop = {r[0] for r in db.execute("SELECT kind FROM edge_kinds WHERE propagates=1")}
    nodes = [SimpleNamespace(id=r[0], entry_kind=r[1]) for r in db.execute("SELECT id, entry_kind FROM nodes")]
    edges = [SimpleNamespace(src=r[0], dst=r[1], kind=r[2], gate=r[3]) for r in db.execute("SELECT src, dst, kind, gate FROM edges")]
    db.executemany("INSERT INTO node_entry VALUES (?,?,?,?)", tag_entries_rows(nodes, edges, prop))
    for sc in scen[:1]:
        db.executemany("INSERT INTO node_entry_live VALUES (?,?,?,?,?)", [(sc, *r) for r in tag_entries_rows(nodes, edges, prop, skip_gate=sc)])
    db.commit()
    # call sites whose wrapper no entry point reaches are matched, but not live
    live_ids = {r[0] for r in db.execute("SELECT DISTINCT node_id FROM node_entry WHERE entry_kind != 'test'")}
    for r in results:
        for c in r["calls"]:
            c["live"] = c.get("src") in live_ids
        if r["matched"] and r["calls"] and not any(c.get("live") for c in r["calls"]):
            r["no_live_caller"] = True
    # ---- stats: per call site and per distinct endpoint
    n_ep = len(results)
    m_ep = sum(1 for r in results if r["matched"])
    site_match = {}
    for r in results:
        for c in r["calls"]:
            site_match[c["at"]] = site_match.get(c["at"], False) or (bool(r["matched"]) and c.get("live", True))
    sites = list(site_match)
    m_sites = sum(1 for v in site_match.values() if v)
    conf_ct = defaultdict(int)
    for r in results:
        if r["matched"]:
            conf_ct[min((m["confidence"] for m in r["matched"]), key=lambda c: CONFIDENCE_RANK[c])] += 1
    reasons = defaultdict(int)
    for r in results:
        if not r["matched"]:
            reasons[r["reason"].split(":")[0].split(" (")[0]] += 1
    stats.update({"test_endpoints": len(test_results), "test_endpoints_matched": sum(1 for r in test_results if r["matched"])})
    pair_stats = []
    for client in client_names:
        for server in server_names:
            if (server == client and not folded_self) or (client in allow and server not in allow[client]):
                continue
            eps = [r for r in results if r["_client"] == client and server in r["_servers"]]
            sm = {}
            for r in eps:
                hit = any(rmap[m["route"]]["server"] == server for m in r["matched"])
                for c in r["calls"]:
                    sm[c["at"]] = sm.get(c["at"], False) or (hit and c.get("live", True))
            pair_stats.append({"client": client, "server": server, "endpoints": len(eps),
                               "endpoints_matched": sum(1 for r in eps if any(rmap[m["route"]]["server"] == server for m in r["matched"])),
                               "call_sites": len(sm), "call_sites_matched": sum(1 for v in sm.values() if v)})
    for r in results:
        r.pop("_client", None)
        r.pop("_servers", None)
    stats.update({"endpoints": n_ep, "endpoints_matched": m_ep, "call_sites": len(sites), "call_sites_matched": m_sites,
                  "endpoint_match_confidence": dict(conf_ct), "unmatched_reasons": dict(reasons),
                  "ambiguous_endpoints": sum(1 for r in results if len(r["matched"]) > 1),
                  **({"origin_owners": origin_owners} if origin_owners else {}),
                  "payload_issues": dict(sorted({k: sum(1 for i in issues if i["severity"] == k) for k in ("high", "medium", "low", "info")}.items())),
                  "routes_without_client_call": len(uncalled), "pairs": pair_stats,
                  "webhook_subscriptions_paired": sum(1 for x in subscriptions if x["route"]),
                  "webhook_subscriptions_unpaired": sum(1 for x in subscriptions if not x["route"]),
                  "routes_called_back": len(called_back),
                  "link_seconds": round(time.time() - t0, 2)})
    from .coverage import for_graph
    cov = {}
    for name, path, _role in repos:
        got = for_graph(GraphStore(path))
        cov.update({name: next(iter(got.values()))} if len(got) == 1 else got)
    commits = {}
    for name, path, _role in repos:
        try:
            member_st = GraphStore(path)
            try:
                member = member_st.meta()
            finally:
                member_st.db.close()
        except Exception:
            member = {}
        if member.get("commit"):
            commits[name] = member["commit"]
    member_starters = []
    for name, path, _role in repos:
        try:
            member_st = GraphStore(path)
            try:
                member_starters.append((name, ((member_st.meta().get("stats") or {}).get("starters") or [])))
            finally:
                member_st.db.close()
        except Exception:
            member_starters.append((name, []))
    try:
        db.commit()
        gst = GraphStore(out_db)
        try:
            from .starters import linked as linked_starters
            stats["starters"] = linked_starters(gst, member_starters)
        finally:
            gst.db.close()
    except Exception as ex:  # noqa: BLE001  (never fails a link)
        stats["starters"], stats["starters_error"] = [], f"{type(ex).__name__}: {str(ex)[:200]}"
    store.set_meta(project="+".join(names), stats=stats, repos=names, coverage=cov,
                   sources={name: str(Path(path).resolve()) for name, path, _role in repos},
                   repo_roles={name: role for name, _path, role in repos}, link_clients=clients, link_allow=allow,
                   indexed_at=time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
                   **({"commit": commits} if commits else {}))
    db.close()
    return {"stats": stats, "results": results, "payload_issues": issues, "uncalled_routes": uncalled,
            "webhook_subscriptions": subscriptions, "external_callbacks": callbacks}


def pair_subscriber_urls(db, routes: list[dict], server_names: list[str], allow: dict, folded_self: bool) -> list[dict]:
    """Sender webhook endpoints that record `attrs.subscriber_urls` (seed data, config, `.env.example`): the URL path
    is matched against the other repos' routes with the client-call matcher. A match adds MATCHES_ROUTE (heuristic,
    `via` = subscriber url) from the sender endpoint to the route, and MATCHES_ENDPOINT to the receiver endpoints of
    that route that carry the same event. Returns one row per (endpoint, url): the route or the reason it has none."""
    from urllib.parse import urlsplit
    rows = db.execute("SELECT id, attrs FROM nodes WHERE kind='endpoint' AND attrs LIKE '%subscriber_urls%'").fetchall()
    if not rows:
        return []
    by_server: dict[str, list] = defaultdict(list)
    for rt in routes:
        by_server[rt["server"]].append(rt)
    recv: dict[str, list] = defaultdict(list)
    for src, route in db.execute("SELECT src, json_extract(attrs,'$.route') FROM edges WHERE kind='RECEIVED_BY' "
                                 "AND src LIKE 'endpoint:webhook:%' AND json_extract(attrs,'$.route') IS NOT NULL"):
        recv[route].append(src)
    event_of = {r[0]: r[1] for r in db.execute("SELECT id, json_extract(attrs,'$.event') FROM nodes WHERE id LIKE 'endpoint:webhook:%'")}
    existing = {(r[0], r[1], r[2]) for r in db.execute("SELECT src, dst, kind FROM edges WHERE kind IN ('MATCHES_ROUTE','MATCHES_ENDPOINT')")}
    out, new = [], []
    for ep, raw in rows:
        a = json.loads(raw or "{}")
        repo = a.get("repo")
        targets = [s for s in server_names if (s != repo or folded_self) and (repo not in allow or s in allow[repo])]
        pool = [rt for s in targets for rt in by_server[s]]
        rmap = {r["id"]: r for r in pool}
        for u in a.get("subscriber_urls") or []:
            url = u.get("url") if isinstance(u, dict) else u
            at = u.get("at") if isinstance(u, dict) else None
            path = urlsplit(url or "").path
            row = {"endpoint": ep, "url": url, "at": f"{repo}/{at}" if repo and at else at, "route": None, "confidence": None}
            if not pool:
                row["reason"] = "no other backend repo to match"
            elif path in ("", "/"):
                row["reason"] = "URL has no path"
            else:
                res = match_endpoint("POST", path, pool)
                if not res["matched"]:
                    row["reason"] = res["reason"]
                for m in res["matched"]:
                    rr = rmap[m["route"]]
                    row["route"] = row["route"] or m["route"]
                    row["confidence"] = "heuristic"
                    if (ep, m["route"], "MATCHES_ROUTE") not in existing:
                        existing.add((ep, m["route"], "MATCHES_ROUTE"))
                        new.append((ep, m["route"], "MATCHES_ROUTE", rr["file"], rr["line"], "heuristic", CONFIDENCE_RANK["heuristic"],
                                    json.dumps({"via": "subscriber url", "url": url, "uri_variant": m["uri_variant"]}), None))
                    for r in recv.get(m["route"], ()):
                        if r != ep and (ep, r, "MATCHES_ENDPOINT") not in existing and event_of.get(r) and event_of.get(r) == a.get("event"):
                            existing.add((ep, r, "MATCHES_ENDPOINT"))
                            new.append((ep, r, "MATCHES_ENDPOINT", rr["file"], rr["line"], "heuristic", CONFIDENCE_RANK["heuristic"],
                                        json.dumps({"via": "subscriber url", "url": url, "route": m["route"]}), None))
            out.append(row)
    db.executemany("INSERT INTO edges(src,dst,kind,file,line,confidence,conf_rank,attrs,gate) VALUES (?,?,?,?,?,?,?,?,?)", new)
    db.commit()
    return out


def external_callbacks(db, rmap: dict) -> list[dict]:
    """REGISTERS_CALLBACK edges (callback URLs an app registers with an external party) onto routes of the merged graph."""
    out = []
    for src, dst, file, line, conf, raw in db.execute(
            "SELECT src, dst, file, line, confidence, attrs FROM edges WHERE kind='REGISTERS_CALLBACK'"):
        if dst in rmap:
            a = json.loads(raw or "{}")
            out.append({"route": dst, "by": src, "at": f"{file}:{line}", "confidence": conf, "body_key": a.get("body_key"),
                        "endpoint": a.get("endpoint")})
    return sorted(out, key=lambda c: (c["route"], c["by"], c["body_key"] or ""))


def _kind_key(nid: str, kind: str) -> str:
    """Key after the last `kind:` marker, so a repo-prefixed id `repo:channel:name` still yields `name`."""
    mark = kind + ":"
    i = nid.rfind(mark)
    return nid[i + len(mark):] if i >= 0 else nid


def channel_links(chans, subs, events, on):
    """Pure matching shared by cg link and single-repo indexing (backend + Echo client in one checkout).
    chans: [(id, attrs, file, line)], subs: [(id, attrs)], events: {event id: attrs}, on: {channel id: {event ids}}.
    Returns (edges [(src, dst, kind, confidence, attrs, file, line)], stats)."""
    from .plugins.php.strings import channel_match, same_shape
    rows, st = [], {"channel_subscriptions": len(subs), "channel_subscriptions_matched": 0, "listened_events": 0,
                    "listened_events_matched": 0}
    for sid, a in subs:
        name = a.get("name") or _kind_key(sid, "channel_sub")
        exact = [c for c in chans if same_shape(name, c[1].get("pattern") or _kind_key(c[0], "channel"))]
        hits = exact or [c for c in chans if channel_match(name, c[1].get("pattern") or _kind_key(c[0], "channel"))]
        conf = "exact" if exact and len(exact) == 1 else ("resolved" if len(hits) == 1 else "heuristic")
        for cid, ca, cf, cl in hits:
            ea = {"client_name": name}
            cv, sv = ca.get("visibility"), a.get("visibility")
            if cv and sv and cv != sv and not (cv == "private" and sv == "private-encrypted"):
                ea["visibility_mismatch"] = f"client subscribes as {sv}, backend channel is {cv}"
            rows.append((sid, cid, "MATCHES_CHANNEL", conf, ea, cf, cl))
        if hits:
            st["channel_subscriptions_matched"] += 1
        # events: .listen('OrderShipped') -> App\\Events\\OrderShipped; .listen('.custom') -> broadcastAs() == 'custom'
        near = set().union(*(on.get(c[0], set()) for c in hits)) if hits else set()
        for ev in a.get("events") or []:
            if ev == "*" or ev.startswith(("(", "whisper:", "client-", "pusher:")):
                continue
            st["listened_events"] += 1
            if ev.startswith("."):
                cands = [e for e, ea in events.items() if ea.get("broadcast_as") == ev[1:]]
            else:
                fq = ev.replace(".", "\\")
                cands = [e for e in events if e == f"event:{fq}" or e == f"event:App\\Events\\{fq}"]
                if not cands:
                    cands = [e for e, ea in events.items() if not ea.get("broadcast_as") and e.rsplit("\\", 1)[-1] == ev.rsplit(".", 1)[-1].rsplit("\\", 1)[-1]]
                if not cands:   # broadcastAs() names used without the leading dot (pusher-js bind / useEcho)
                    cands = [e for e, ea in events.items() if ea.get("broadcast_as") == ev]
            pref = [e for e in cands if e in near] or cands
            for e in pref:
                c = "exact" if e in near and len(pref) == 1 else "resolved" if len(pref) == 1 else "heuristic"
                rows.append((sid, e, "LISTENS_FOR", c, {"event_name": ev}, None, None))
            if pref:
                st["listened_events_matched"] += 1
    return rows, st


def link_channels(db, chans, subs, events, on) -> dict:
    """MATCHES_CHANNEL / LISTENS_FOR over already-copied channel rows (ids mapped, file repo-prefixed)."""
    if not subs:
        return {}
    rows, st = channel_links(chans, subs, events, on)
    db.executemany("INSERT INTO edges(src,dst,kind,file,line,confidence,conf_rank,attrs,gate) VALUES (?,?,?,?,?,?,?,?,?)",
                   [(s, d, k, f, l, c, CONFIDENCE_RANK[c], json.dumps(a), None)
                    for s, d, k, c, a, f, l in rows])
    db.commit()
    return st


def write_match_report(res: dict, out_prefix: str) -> None:
    Path(out_prefix + ".json").write_text(json.dumps(res, indent=1, default=str))
    s = res["stats"]
    pairs = s.get("pairs") or []
    head = "; ".join(f"{p['client']} -> {p['server']}" for p in pairs) if len(pairs) > 1 else f"{s['frontend']} -> {s['backend']}"
    L = [f"# API-call matching: {head}", "",
         f"- call sites: {s['call_sites_matched']}/{s['call_sites']} matched "
         f"({100 * s['call_sites_matched'] / max(1, s['call_sites']):.1f}%)",
         f"- distinct client endpoints: {s['endpoints_matched']}/{s['endpoints']} matched "
         f"({100 * s['endpoints_matched'] / max(1, s['endpoints']):.1f}%); ambiguous: {s['ambiguous_endpoints']}",
         f"- match confidence (per endpoint, weakest route): {s['endpoint_match_confidence']}",
         f"- unmatched by reason: {s['unmatched_reasons']}", ""]
    owners = s.get("origin_owners") or []
    if owners:
        L += ["## Origin owners", ""]
        for row in owners:
            L.append(f"- `{row['client']}` origin `{row['origin']}` -> `{row['owner']}` (origin owner: {row['how']})")
        L.append("")
    L += ["## Unmatched endpoints", ""]
    for r in sorted((r for r in res["results"] if not r["matched"]), key=lambda r: (r["reason"], r["endpoint"])):
        at = ", ".join(sorted({c["at"] for c in r["calls"]})[:3])
        extra = f" closest={r['closest']}" if r.get("closest") else (f" near={r['near']}" if r.get("near") else "")
        owner = f" origin owner: {r['origin_owner']}" if r.get("origin_owner") else ""
        L.append(f"- `{r['endpoint']}` - {r['reason']}{extra}{owner} - at {at}")
    dead = [r for r in res["results"] if r.get("no_live_caller")]
    if dead:
        L += ["", "## Matched, no live caller", ""]
        for r in dead:
            L.append(f"- `{r['endpoint']}` — matched, no live caller")
    L += ["", "## Ambiguous / heuristic matches", ""]
    for r in res["results"]:
        if r["matched"] and (len(r["matched"]) > 1 or any(m["confidence"] == "heuristic" for m in r["matched"])):
            owner = f" origin owner: {r['origin_owner']}" if r.get("origin_owner") else ""
            L.append(f"- `{r['endpoint']}` -> " + ", ".join(f"`{m['route']}` ({m['confidence']})" for m in r["matched"]) + owner)
    L += ["", "## Payload / contract issues", ""]
    order = {"high": 0, "medium": 1, "low": 2, "info": 3}
    for i in sorted(res.get("payload_issues") or [], key=lambda i: (order.get(i["severity"], 9), i["kind"], i.get("endpoint") or "")):
        ev = ", ".join(x for x in (i.get("client_field") or i.get("client_at"), i.get("server_field") or i.get("server_at")) if x)
        L.append(f"- **{i['severity']}** `{i['kind']}` `{i.get('endpoint')}` -> `{i.get('route')}`: {i['message']} ({ev})")
    if res.get("webhook_subscriptions"):
        L += ["", "## Webhook subscriptions paired by URL", ""]
        grouped: dict = defaultdict(list)
        for x in res["webhook_subscriptions"]:
            grouped[(x["url"], x["route"], x.get("reason"), x.get("at"))].append(x["endpoint"])
        for (url, route, reason, at), eps in sorted(grouped.items(), key=lambda kv: (kv[0][1] is None, str(kv[0]))):
            who = ", ".join(f"`{e}`" for e in sorted(eps)[:4]) + (f" +{len(eps) - 4}" if len(eps) > 4 else "")
            if route:
                L.append(f"- `{route}` <- subscriber URL {url} (heuristic) from {who}; configured at {at}")
            else:
                L.append(f"- unpaired: {url} ({reason}) from {who}; configured at {at}")
    if res.get("external_callbacks"):
        from .routes import fn_label
        L += ["", "## Routes called back by external parties", ""]
        for c in res["external_callbacks"]:
            extra = f", outbound `{c['endpoint']}`" if c.get("endpoint") else ""
            L.append(f"- `{c['route']}` <- callback URL registered in `{fn_label(c['by'])}` (body key `{c['body_key']}`{extra}) at {c['at']}")
    L += ["", "## Backend routes without a client call", ""]
    for u in res.get("uncalled_routes") or []:
        L.append(f"- `{u['route']}` ({u.get('framework')}, auth={u.get('auth')}) at {u['at']}")
    Path(out_prefix + ".md").write_text("\n".join(L) + "\n")
