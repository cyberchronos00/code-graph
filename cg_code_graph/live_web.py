"""Observed proxy routes linked to frontend HTTP call sites (#127 c, e).

Reuses `link.match_path` / `_method_ok`. Reports linked call sites,
observed-but-unlinked routes, and frontend calls with no observed traffic.
"""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

from .core.model import EDGE_KINDS
from .core.store import GraphStore, _attrs_json
from .link import _method_ok, match_path
from .proxy_traffic import collapse_observations, observed_node_id, parse_export, fetch_caido_localhost

LIVE_EDGE_KINDS = {
    "MATCHES_OBSERVED": (True, "client HTTP endpoint matched to an observed proxy route"),
    "FLOWS_TO": (True, "client-side source flows to a sink (DOM XSS, open redirect, tainted fetch)"),
}


def ensure_schema(st: GraphStore) -> None:
    rows = [(k, int(v[0]), v[1]) for k, v in {**EDGE_KINDS, **LIVE_EDGE_KINDS}.items()]
    st.db.executemany("INSERT OR IGNORE INTO edge_kinds VALUES (?,?,?)", rows)
    st.db.commit()


def upsert_node(st: GraphStore, nid: str, kind: str, name: str, *, fqn=None, file=None, line=None,
                end_line=None, module=None, doc=None, lang=None, entry_kind=None, attrs=None) -> None:
    st.db.execute(
        "INSERT OR REPLACE INTO nodes VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (nid, kind, name, fqn, file, line, end_line, module, doc, lang, entry_kind, _attrs_json(attrs or {})))


def upsert_edge(st: GraphStore, src: str, dst: str, kind: str, *, file=None, line=None,
                confidence="exact", attrs=None) -> None:
    from .core.model import CONFIDENCE_RANK
    # replace a previous edge of the same triple so re-import is idempotent
    st.db.execute("DELETE FROM edges WHERE src=? AND dst=? AND kind=?", (src, dst, kind))
    st.db.execute(
        "INSERT INTO edges(src,dst,kind,file,line,confidence,conf_rank,attrs,gate) VALUES (?,?,?,?,?,?,?,?,?)",
        (src, dst, kind, file, line, confidence, CONFIDENCE_RANK.get(confidence, 1),
         _attrs_json(attrs or {}), None))


def import_into_db(db_path: str | Path, export_path: str | Path | None = None, *,
                   source: str | None = None, caido_api: str | None = None) -> dict:
    st = GraphStore(db_path)
    ensure_schema(st)
    rows: list[dict] = []
    used = source
    if caido_api:
        rows.extend(fetch_caido_localhost(caido_api))
        used = "caido"
    if export_path:
        used, parsed = parse_export(export_path, source=source)
        rows.extend(parsed)
    if not rows:
        raise ValueError("import-traffic: give an export file or --caido-api http://127.0.0.1:…")
    collapsed = collapse_observations(rows)
    # drop previous observed routes from this source so a re-import replaces them
    sources = {r["source"] for r in collapsed}
    for src in sources:
        old = [r["id"] for r in st.q("SELECT id, attrs FROM nodes WHERE kind='observed_route'")
               if json.loads(r["attrs"] or "{}").get("source") == src]
        for nid in old:
            st.db.execute("DELETE FROM edges WHERE src=? OR dst=?", (nid, nid))
            st.db.execute("DELETE FROM nodes WHERE id=?", (nid,))
    for r in collapsed:
        nid = observed_node_id(r["method"], r["path"])
        # merge counts if another source already stored the same method+path
        existing = st.node(nid)
        attrs = {
            "source": r["source"], "method": r["method"], "path": r["path"],
            "status": r["status"], "count": r["count"],
            "query_keys": r["query_keys"], "body_keys": r["body_keys"],
            "sample_url": r.get("sample_url"),
        }
        if existing:
            prev = json.loads(existing["attrs"] or "{}")
            attrs["count"] = int(prev.get("count") or 0) + r["count"]
            prev_src = prev.get("source")
            if prev_src and prev_src != r["source"]:
                attrs["source"] = prev_src  # keep first; list both
                attrs["sources"] = sorted({prev_src, r["source"], *(prev.get("sources") or [])})
            attrs["query_keys"] = sorted(set(prev.get("query_keys") or []) | set(r["query_keys"]))
            attrs["body_keys"] = sorted(set(prev.get("body_keys") or []) | set(r["body_keys"]))
        upsert_node(st, nid, "observed_route", r["name"], fqn=r["name"],
                    attrs=attrs, lang=None)
    st.set_meta(observed_routes={"source": used, "routes": len(collapsed), "requests": len(rows)})
    st.db.commit()
    return {"source": used, "requests": len(rows), "routes": collapsed}


def _http_path(http_id: str, name: str | None) -> tuple[str, str]:
    label = name or (http_id.split(":", 1)[1] if ":" in http_id else http_id)
    parts = label.split(" ", 1)
    method = parts[0] if parts else "GET"
    path = parts[1] if len(parts) > 1 else "/"
    # strip origin placeholders: GET {baseUrl}/api/x -> /api/x when possible
    if path.startswith("{") and "}" in path:
        rest = path.split("}", 1)[-1]
        if rest.startswith("/"):
            path = rest
    return method, path


def link_observed(st: GraphStore) -> dict:
    """Match observed_route nodes to frontend `http` endpoints. Writes MATCHES_OBSERVED."""
    ensure_schema(st)
    observed = []
    for r in st.q("SELECT id, name, attrs FROM nodes WHERE kind='observed_route' ORDER BY id"):
        attrs = json.loads(r["attrs"] or "{}")
        observed.append({"id": r["id"], "name": r["name"], "attrs": attrs,
                         "method": attrs.get("method") or (r["name"] or "").split(" ", 1)[0],
                         "path": attrs.get("path") or ((r["name"] or "").split(" ", 1) + ["/"])[1]})
    https = []
    for r in st.q("SELECT id, name, attrs FROM nodes WHERE kind='http' ORDER BY id"):
        method, path = _http_path(r["id"], r["name"])
        https.append({"id": r["id"], "name": r["name"], "method": method, "path": path,
                      "attrs": json.loads(r["attrs"] or "{}")})
    calls = defaultdict(list)
    for e in st.q("SELECT src, dst, file, line, confidence FROM edges WHERE kind='HTTP_CALLS'"):
        calls[e["dst"]].append({"caller": e["src"], "at": f"{e['file']}:{e['line']}",
                                "confidence": e["confidence"]})

    st.db.execute("DELETE FROM edges WHERE kind='MATCHES_OBSERVED'")
    linked_obs, unlinked_obs = [], []
    matched_http = set()
    for obs in observed:
        hits = []
        for http in https:
            if not _method_ok(http["method"], obs["method"]) and not _method_ok(obs["method"], http["method"]):
                continue
            ok, info = match_path(http["path"], obs["path"])
            if not ok:
                ok, info = match_path(obs["path"], http["path"])
            if not ok:
                continue
            conf = "exact" if info.get("lit") and not info.get("lit_into_param") and not info.get("ph_into_lit") \
                else ("resolved" if info.get("lit_into_param") or info.get("param") else "heuristic")
            hits.append({"endpoint": http["id"], "confidence": conf, "calls": calls.get(http["id"], []),
                         "path": http["path"], "method": http["method"]})
            matched_http.add(http["id"])
            upsert_edge(st, http["id"], obs["id"], "MATCHES_OBSERVED", confidence=conf,
                        attrs={"observed": obs["path"], "client": http["path"]})
        row = {**obs, "links": hits, "linked": bool(hits)}
        (linked_obs if hits else unlinked_obs).append(row)

    unobserved = []
    for http in https:
        if http["id"] not in matched_http:
            unobserved.append({**http, "calls": calls.get(http["id"], [])})
    st.db.commit()
    return {
        "observed": linked_obs + unlinked_obs,
        "linked": linked_obs,
        "observed_unlinked": unlinked_obs,
        "unobserved_client": unobserved,
        "counts": {
            "observed": len(observed),
            "linked": len(linked_obs),
            "observed_unlinked": len(unlinked_obs),
            "unobserved_client": len(unobserved),
        },
    }


def observed_report(st: GraphStore) -> dict:
    return link_observed(st)


def render_observed(report: dict, max_items: int = 80) -> str:
    c = report.get("counts") or {}
    lines = [
        f"observed routes: {c.get('observed', 0)}  linked {c.get('linked', 0)}  "
        f"observed-but-unlinked {c.get('observed_unlinked', 0)}  "
        f"unobserved client calls {c.get('unobserved_client', 0)}",
        "linked:",
    ]
    for row in (report.get("linked") or [])[:max_items]:
        a = row.get("attrs") or {}
        lines.append(f"  {row['name']}  n={a.get('count')}  status={a.get('status')}  source={a.get('source')}")
        for hit in row.get("links") or []:
            sites = ", ".join(s["at"] for s in (hit.get("calls") or [])[:4]) or "?"
            lines.append(f"    => {hit['endpoint']} [{hit['confidence']}]  {sites}")
    if not report.get("linked"):
        lines.append("  (none)")
    lines.append("observed-but-unlinked (proxy saw it; the bundle never calls it):")
    for row in (report.get("observed_unlinked") or [])[:max_items]:
        a = row.get("attrs") or {}
        lines.append(f"  {row['name']}  n={a.get('count')}  status={a.get('status')}  source={a.get('source')}")
    if not report.get("observed_unlinked"):
        lines.append("  (none)")
    lines.append("unobserved client calls (in the bundle; no proxy traffic):")
    for row in (report.get("unobserved_client") or [])[:max_items]:
        sites = ", ".join(s["at"] for s in (row.get("calls") or [])[:3]) or "?"
        lines.append(f"  {row['id']}  {sites}")
    if not report.get("unobserved_client"):
        lines.append("  (none)")
    return "\n".join(lines)


def live_web_report(st: GraphStore, scan_root: str | None = None) -> dict:
    from .client_flows import client_flows
    observed = observed_report(st)
    flows = client_flows(st, scan_root=scan_root)
    minified = st.q("SELECT count(*) c FROM nodes WHERE attrs LIKE '%\"minified\":true%'")[0]["c"]
    return {
        "observed": observed,
        "flows": flows,
        "minified_nodes": minified,
        "notes": [
            "Authorized security testing only.",
            "The traffic importer is read-only and never sends requests to a target.",
            "Minified-only coverage is marked attrs.minified = true.",
        ],
    }


def render_live_web(report: dict) -> str:
    lines = [
        "live web targets  (authorized testing only; importer never sends traffic)",
        f"minified nodes: {report.get('minified_nodes', 0)}",
        "",
        render_observed(report.get("observed") or {}),
        "",
        __import__("cg_code_graph.client_flows", fromlist=["render_flows"]).render_flows(
            report.get("flows") or {}),
    ]
    return "\n".join(lines)


def graph_root(st: GraphStore) -> str | None:
    meta = st.meta() or {}
    root = meta.get("root") or (meta.get("stats") or {}).get("root") if isinstance(meta.get("stats"), dict) else meta.get("root")
    if isinstance(root, str) and Path(root).is_dir():
        return root
    return None
