"""DFIR queries over OS library edges and on-disk binary matching.

A curated category registry names Windows / POSIX APIs used in triage:
process-injection, credential-access, persistence, crypto, anti-analysis, networking.

`cg dfir [CATEGORY]` lists binaries and source paths that reach an API in a
category, with the evidence path. `--match-dir` / `--samples` join graph
`binary:` nodes to files on disk by basename and SHA-256.
"""
from __future__ import annotations

import hashlib
import json
import os
from collections import defaultdict
from pathlib import Path

from . import presets

_SKIP_DIRS = presets.skip_dirs("common")

CATEGORIES: dict[str, tuple[str, ...]] = {
    "process-injection": (
        "VirtualAllocEx", "WriteProcessMemory", "ReadProcessMemory", "CreateRemoteThread",
        "CreateRemoteThreadEx", "NtCreateThreadEx", "RtlCreateUserThread", "QueueUserAPC",
        "NtQueueApcThread", "SetWindowsHookEx", "SetWindowsHookExA", "SetWindowsHookExW",
        "NtMapViewOfSection", "MapViewOfFile", "NtUnmapViewOfSection", "OpenProcess",
        "NtOpenProcess", "VirtualProtectEx", "ResumeThread", "NtResumeThread",
    ),
    "credential-access": (
        "CredEnumerate", "CredEnumerateA", "CredEnumerateW", "CredRead", "CredReadA", "CredReadW",
        "LsaEnumerateLogonSessions", "LsaGetLogonSessionData", "SamConnect", "SamOpenDomain",
        "CryptUnprotectData", "CryptUnprotectMemory", "MiniDumpWriteDump", "LogonUser",
        "LogonUserA", "LogonUserW", "NtlmAcceptSecurityContext",
    ),
    "persistence": (
        "RegSetValue", "RegSetValueA", "RegSetValueW", "RegSetValueEx", "RegSetValueExA",
        "RegSetValueExW", "RegCreateKey", "RegCreateKeyEx", "RegCreateKeyExA", "RegCreateKeyExW",
        "CreateService", "CreateServiceA", "CreateServiceW", "StartService", "StartServiceA",
        "StartServiceW", "OpenSCManager", "ChangeServiceConfig", "SchRpcRegisterTask",
    ),
    "crypto": (
        "CryptEncrypt", "CryptDecrypt", "CryptAcquireContext", "CryptAcquireContextA",
        "CryptAcquireContextW", "CryptCreateHash", "CryptHashData", "CryptDeriveKey",
        "BCryptEncrypt", "BCryptDecrypt", "BCryptGenerateSymmetricKey", "BCryptOpenAlgorithmProvider",
        "CryptGenRandom", "RtlGenRandom",
    ),
    "anti-analysis": (
        "IsDebuggerPresent", "CheckRemoteDebuggerPresent", "NtQueryInformationProcess",
        "OutputDebugString", "OutputDebugStringA", "OutputDebugStringW", "GetTickCount",
        "GetTickCount64", "QueryPerformanceCounter", "NtSetInformationThread",
        "FindWindow", "FindWindowA", "FindWindowW", "Sleep", "NtDelayExecution",
    ),
    "networking": (
        "InternetOpen", "InternetOpenA", "InternetOpenW", "InternetConnect", "InternetOpenUrl",
        "HttpSendRequest", "HttpSendRequestA", "HttpSendRequestW", "WinHttpOpen", "WinHttpConnect",
        "WinHttpSendRequest", "WSAStartup", "WSASocket", "socket", "connect", "WSAConnect",
        "getaddrinfo", "gethostbyname", "URLDownloadToFile", "URLDownloadToFileA",
    ),
}

WALK_KINDS = ("CALLS", "CALLS_LIBRARY", "LOADS_LIBRARY", "IMPORTS", "EXPORTS", "CONTAINS")
SOURCE_KINDS = {"function", "method", "script", "constructor", "ffi", "file", "module", "binary"}


def category_names() -> list[str]:
    return list(CATEGORIES)


def apis_in(category: str | None) -> dict[str, tuple[str, ...]]:
    if not category or category in {"all", "*"}:
        return dict(CATEGORIES)
    key = category.strip().lower().replace("_", "-")
    if key not in CATEGORIES:
        raise ValueError(f"unknown DFIR category {category!r}; choose one of: {', '.join(CATEGORIES)}")
    return {key: CATEGORIES[key]}


def dfir(st, category: str | None = None, match_dir: str | None = None, samples: str | None = None,
         max_items: int = 60) -> dict:
    cats = apis_in(category)
    wanted = {name.lower() for names in cats.values() for name in names}
    api_nodes = []
    for row in st.q("SELECT id, name, attrs FROM nodes WHERE kind='library'"):
        attrs = _attrs(row["attrs"] if isinstance(row, dict) or hasattr(row, "keys") else None)
        if not attrs:
            try:
                attrs = json.loads(row["attrs"] or "{}")
            except Exception:
                attrs = {}
        symbol = (attrs.get("symbol") or row["name"] or "")
        if symbol.lower() in wanted or (row["id"].split("#")[-1].lower() in wanted if "#" in row["id"] else False):
            api_nodes.append(row)

    hits = []
    for cat, names in cats.items():
        name_set = {n.lower() for n in names}
        for row in api_nodes:
            attrs = _node_attrs(row)
            symbol = (attrs.get("symbol") or row["name"] or "")
            sid = row["id"].split("#")[-1] if "#" in row["id"] else symbol
            if symbol.lower() not in name_set and sid.lower() not in name_set:
                continue
            paths = _reachers(st, row["id"])
            hits.append({
                "category": cat,
                "api": row["id"],
                "symbol": symbol or sid,
                "library": attrs.get("library"),
                "paths": paths[:max_items],
            })

    match = None
    disk = match_dir or samples
    if disk:
        match = match_on_disk(st, disk)

    return {
        "category": category or "all",
        "categories": list(cats),
        "hits": hits[:max_items] if category else hits,
        "match": match,
        "counts": {"apis": len(hits), "paths": sum(len(h["paths"]) for h in hits)},
    }


def _attrs(raw):
    if not raw:
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(raw)
    except Exception:
        return {}


def _node_attrs(row) -> dict:
    try:
        return _attrs(row["attrs"])
    except Exception:
        return {}


def _reachers(st, api_id: str) -> list[dict]:
    """Reverse walk from a library API to binaries and source symbols."""
    incoming = defaultdict(list)
    kinds = ",".join("?" * len(WALK_KINDS))
    for e in st.q(f"SELECT src, dst, kind, file, line, confidence FROM edges WHERE kind IN ({kinds})", WALK_KINDS):
        incoming[e["dst"]].append(e)
    nodes = {r["id"]: r for r in st.q("SELECT id, kind, name, file, line FROM nodes")}
    out = []
    seen = set()
    stack = [(api_id, [])]
    while stack:
        cur, path = stack.pop()
        if cur in seen:
            continue
        seen.add(cur)
        for e in incoming.get(cur, ()):
            src = e["src"]
            step = {"id": src, "kind": e["kind"], "file": e["file"], "line": e["line"],
                    "confidence": e["confidence"]}
            n = nodes.get(src)
            new_path = path + [step]
            if n and n["kind"] in SOURCE_KINDS:
                out.append({
                    "node": src,
                    "node_kind": n["kind"],
                    "name": n["name"],
                    "file": n["file"] or e["file"],
                    "line": n["line"] or e["line"],
                    "path": new_path,
                })
            if len(new_path) < 12:
                stack.append((src, new_path))
    # stable: binaries first, then source files
    out.sort(key=lambda r: (0 if r["node_kind"] == "binary" else 1, r.get("file") or "", r.get("line") or 0, r["node"]))
    return out


def match_on_disk(st, directory: str) -> dict:
    root = Path(directory)
    files = []
    if root.is_file():
        files = [root]
        root = root.parent
    elif root.is_dir():
        for dp, dn, fn in os.walk(root):
            dn[:] = [d for d in dn if d not in _SKIP_DIRS and not d.startswith(".")]
            for name in fn:
                files.append(Path(dp) / name)
    disk = []
    by_name: dict[str, list[dict]] = defaultdict(list)
    for p in files:
        try:
            data = p.read_bytes()
        except OSError:
            continue
        rec = {"path": str(p), "name": p.name, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
        disk.append(rec)
        by_name[p.name.lower()].append(rec)

    matched, unmatched_graph, unmatched_disk = [], [], list(disk)
    used = set()
    for row in st.q("SELECT id, name, file, attrs FROM nodes WHERE kind='binary'"):
        attrs = _node_attrs(row)
        name = (attrs.get("name") or row["name"] or Path(row["file"] or "").name)
        digest = attrs.get("sha256")
        cands = by_name.get((name or "").lower()) or []
        hit = next((c for c in cands if digest and c["sha256"] == digest), None)
        if hit is None and digest:
            hit = next((c for c in disk if c["sha256"] == digest), None)
        if hit:
            matched.append({"binary": row["id"], "name": name, "sha256": digest,
                            "disk": hit["path"], "disk_sha256": hit["sha256"]})
            used.add(hit["path"])
        else:
            unmatched_graph.append({"binary": row["id"], "name": name, "sha256": digest, "file": row["file"]})
    unmatched_disk = [d for d in disk if d["path"] not in used]
    return {
        "directory": str(directory),
        "matched": matched,
        "unmatched_graph": unmatched_graph,
        "unmatched_disk": [{"path": d["path"], "name": d["name"], "sha256": d["sha256"]} for d in unmatched_disk],
    }


def render_dfir(res: dict, max_items: int = 60) -> str:
    lines = [f"dfir category: {res.get('category') or 'all'}  "
             f"({res['counts']['apis']} APIs, {res['counts']['paths']} paths)"]
    if not res.get("hits"):
        lines.append("no binary or source path reaches an API in this category")
    for hit in res.get("hits") or []:
        lines.append(f"{hit['category']}: {hit['api']}")
        if not hit["paths"]:
            lines.append("    (no callers in the graph)")
        for p in hit["paths"][:max_items]:
            loc = f"{p.get('file') or '?'}:{p.get('line') or '?'}"
            lines.append(f"    {p['node_kind']} {p['node']}  {loc}")
            for step in p.get("path") or []:
                lines.append(f"      -{step['kind']}[{step.get('confidence') or '?'} @ "
                             f"{step.get('file') or '?'}:{step.get('line') or '?'}]->")
    match = res.get("match")
    if match:
        lines.append(f"on-disk match: {match['directory']}")
        for m in match["matched"]:
            lines.append(f"    matched {m['binary']}  sha256={m['sha256']}  {m['disk']}")
        for u in match["unmatched_graph"]:
            lines.append(f"    unmatched graph {u['binary']}  sha256={u.get('sha256')}")
        for u in match["unmatched_disk"][:max_items]:
            lines.append(f"    unmatched disk {u['path']}  sha256={u['sha256']}")
    return "\n".join(lines)
