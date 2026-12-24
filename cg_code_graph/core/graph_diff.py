"""Compare two indexed graph DBs (nodes, edges, attrs). Ignores volatile timings / timestamps."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path


def _connect(db: str | Path) -> sqlite3.Connection:
    con = sqlite3.connect(f"file:{Path(db)}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    return con


def _attrs(raw) -> object:
    if raw is None or raw == "":
        return None
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return raw


def load_graph(db: str | Path) -> dict:
    """Node rows keyed by id and edge tuples keyed by identity, attrs decoded."""
    con = _connect(db)
    try:
        nodes = {}
        for r in con.execute(
            "SELECT id, kind, name, fqn, file, line, end_line, module, doc, lang, entry_kind, attrs "
            "FROM nodes ORDER BY id"
        ):
            nodes[r["id"]] = {
                "kind": r["kind"], "name": r["name"], "fqn": r["fqn"], "file": r["file"],
                "line": r["line"], "end_line": r["end_line"], "module": r["module"],
                "doc": r["doc"], "lang": r["lang"], "entry_kind": r["entry_kind"],
                "attrs": _attrs(r["attrs"]),
            }
        edges = {}
        for r in con.execute(
            "SELECT src, dst, kind, file, line, confidence, attrs, gate FROM edges "
            "ORDER BY src, dst, kind, file, line, gate"
        ):
            key = (r["src"], r["dst"], r["kind"], r["file"], r["line"], r["gate"])
            edges[key] = {"confidence": r["confidence"], "attrs": _attrs(r["attrs"])}
        return {"nodes": nodes, "edges": edges}
    finally:
        con.close()


def diff_graphs(a: str | Path, b: str | Path) -> dict:
    """Structured diff of two graph DBs. Empty lists / dicts mean the graphs match."""
    ga, gb = load_graph(a), load_graph(b)
    na, nb = ga["nodes"], gb["nodes"]
    ea, eb = ga["edges"], gb["edges"]
    node_attr = []
    for nid in sorted(set(na) & set(nb)):
        if na[nid] != nb[nid]:
            node_attr.append({"id": nid, "a": na[nid], "b": nb[nid]})
    edge_attr = []
    for key in sorted(set(ea) & set(eb), key=lambda k: tuple("" if x is None else x for x in k)):
        if ea[key] != eb[key]:
            edge_attr.append({"edge": key, "a": ea[key], "b": eb[key]})
    return {
        "nodes_only_a": sorted(set(na) - set(nb)),
        "nodes_only_b": sorted(set(nb) - set(na)),
        "node_attr_diffs": node_attr,
        "edges_only_a": [list(k) for k in sorted(set(ea) - set(eb), key=lambda k: tuple("" if x is None else x for x in k))],
        "edges_only_b": [list(k) for k in sorted(set(eb) - set(ea), key=lambda k: tuple("" if x is None else x for x in k))],
        "edge_attr_diffs": edge_attr,
    }


def graphs_equal(a: str | Path, b: str | Path) -> bool:
    d = diff_graphs(a, b)
    return not any(d[k] for k in d)


def assert_graphs_equal(a: str | Path, b: str | Path) -> None:
    d = diff_graphs(a, b)
    if any(d[k] for k in d):
        summary = {k: (len(v) if isinstance(v, list) else v) for k, v in d.items()}
        raise AssertionError(f"graphs differ: {summary}")
