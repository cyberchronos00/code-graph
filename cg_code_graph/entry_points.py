"""Entry-point conventions from framework presets and `.cg.yaml`.

A convention names a file glob plus a class and/or method (`Command.handle` in
`**/management/commands/*.py`), a decorator (`periodic_task`) or a call
(`Artisan::command`). Framework plugins read the conventions of the applied
presets; a project adds its own under `.cg.yaml` `entry_points`. The indexer
applies leftover conventions (those a framework plugin did not already emit as
command / schedule nodes) so a custom convention marks matching methods as
entry points.
"""
from __future__ import annotations

import re
from pathlib import Path

from . import presets as PR
from .core.model import ENTRY_KINDS
from .core.paths import glob_regex

ENTRY_POINT_KEYS = ("id", "files", "class", "class_base", "method", "alt_methods", "call",
                    "decorator", "entry_kind", "node_kind", "skip_underscore", "name_from",
                    "framework")


def _as_list(v) -> list:
    if v is None:
        return []
    if isinstance(v, (list, tuple)):
        return list(v)
    return [v]


def _norm(raw: dict, source: str, framework: str | None = None) -> dict | None:
    if not isinstance(raw, dict):
        return None
    files = raw.get("files")
    if isinstance(files, str):
        files = [files]
    elif files is None:
        files = []
    elif not isinstance(files, list):
        return None
    methods = []
    if raw.get("method"):
        methods.append(str(raw["method"]))
    methods += [str(m) for m in _as_list(raw.get("alt_methods")) if m]
    kind = str(raw.get("entry_kind") or "cli_command")
    return {
        "id": str(raw.get("id") or raw.get("entry_kind") or raw.get("method") or raw.get("call") or "entry"),
        "files": [str(f).replace("\\", "/") for f in files if f],
        "class": str(raw["class"]) if raw.get("class") else None,
        "class_base": str(raw["class_base"]) if raw.get("class_base") else None,
        "methods": methods,
        "call": str(raw["call"]) if raw.get("call") else None,
        "decorator": str(raw["decorator"]) if raw.get("decorator") else None,
        "entry_kind": kind if kind in ENTRY_KINDS else "cli_command",
        "node_kind": str(raw["node_kind"]) if raw.get("node_kind") else None,
        "skip_underscore": bool(raw.get("skip_underscore", True)),
        "name_from": str(raw.get("name_from") or "filename"),
        "framework": str(raw.get("framework") or framework or ""),
        "source": source,
    }


def from_presets(applied: list[str] | None) -> list[dict]:
    out = []
    for p in applied or []:
        if not PR.has(p):
            continue
        for raw in PR.values(p, "entry_points", default=[]) or []:
            c = _norm(raw, f"preset {p}", framework=p)
            if c:
                out.append(c)
    return out


def from_config(cfg: dict | None) -> list[dict]:
    cfg = cfg or {}
    fname = cfg.get("file", ".cg.yaml")
    out = []
    for raw in cfg.get("entry_points") or []:
        c = _norm(raw, f"{fname} entry_points")
        if c:
            out.append(c)
    return out


def conventions(project=None, applied: list[str] | None = None, cfg: dict | None = None) -> list[dict]:
    """Applied preset conventions, then `.cg.yaml` `entry_points`."""
    if project is not None:
        opts = getattr(project, "options", None) or {}
        applied = applied if applied is not None else opts.get("presets")
        cfg = cfg if cfg is not None else opts.get("config")
    return from_presets(applied) + from_config(cfg)


def file_matches(rel: str, patterns: list[str], skip_underscore: bool = True) -> bool:
    rel = (rel or "").replace("\\", "/")
    name = rel.rsplit("/", 1)[-1]
    if skip_underscore and name.startswith("_"):
        return False
    if not patterns:
        return True
    for pat in patterns:
        if re.match(glob_regex(pat, below=False), rel) or re.match(glob_regex(pat), rel):
            return True
        # `**/management/commands/*.py` also matches a path that starts at management/
        if pat.startswith("**/") and re.match(glob_regex(pat[3:], below=False), rel):
            return True
    return False


def method_matches(name: str, conv: dict) -> bool:
    methods = conv.get("methods") or []
    return not methods or name in methods


def class_matches(name: str | None, conv: dict) -> bool:
    want = conv.get("class")
    return not want or (name or "") == want


def matching(convs: list[dict], *, file: str = "", class_name: str | None = None,
             method: str | None = None, call: str | None = None, decorator: str | None = None,
             entry_kind: str | None = None, node_kind: str | None = None) -> list[dict]:
    hits = []
    for c in convs:
        if entry_kind and c["entry_kind"] != entry_kind:
            continue
        if node_kind and c.get("node_kind") != node_kind:
            continue
        if call is not None:
            if not c.get("call"):
                continue
            want = c["call"].replace(".", "::").split("::")[-1].lower()
            got = call.replace(".", "::").split("::")[-1].lower()
            if want != got and c["call"].lower() not in call.lower():
                continue
        elif c.get("call") and method is None and decorator is None:
            continue
        if decorator is not None:
            if not c.get("decorator"):
                continue
            if c["decorator"].split(".")[-1] != decorator.split(".")[-1]:
                continue
        elif c.get("decorator") and method is None and call is None:
            continue
        if file and not file_matches(file, c["files"], c["skip_underscore"]):
            continue
        if class_name is not None and not class_matches(class_name, c):
            continue
        if method is not None and not method_matches(method, c):
            continue
        hits.append(c)
    return hits


def command_name(rel: str, class_name: str | None, method: str | None, conv: dict) -> str:
    how = conv.get("name_from") or "filename"
    if how == "class" and class_name:
        return class_name
    if how == "method" and method:
        return method
    stem = Path(rel).stem
    return stem


def apply_custom(builder, project) -> dict:
    """Mark methods / functions that match a `.cg.yaml` or leftover preset convention.

    Framework plugins already emit `command:` / `schedule:` nodes for their own
    `node_kind` conventions; this pass covers custom conventions and any preset
    convention whose plugin did not run.
    """
    convs = conventions(project)
    if not convs:
        return {"matched": 0}
    handled_kinds = {n.entry_kind for n in builder.nodes.values()
                     if n.kind in ("command", "schedule") and n.entry_kind}
    n = 0
    for node in list(builder.nodes.values()):
        if node.kind not in ("method", "function") or not node.file:
            continue
        cls = None
        meth = node.name
        if node.kind == "method" and node.fqn:
            parts = re.split(r"[.:\\]+", node.fqn)
            if len(parts) >= 2:
                cls, meth = parts[-2], parts[-1]
        for c in convs:
            if c.get("call") or c.get("decorator"):
                continue
            if c.get("node_kind") in ("command", "schedule") and c["entry_kind"] in handled_kinds:
                continue
            if not file_matches(node.file, c["files"], c["skip_underscore"]):
                continue
            if not class_matches(cls, c) or not method_matches(meth or "", c):
                continue
            if node.entry_kind:
                continue
            node.entry_kind = c["entry_kind"]
            node.attrs = {**(node.attrs or {}), "entry_from": c["source"], "entry_convention": c["id"]}
            if c.get("node_kind") == "command":
                key = command_name(node.file, cls, meth, c)
                cid = builder.add_node("command", key, name=key, file=node.file, line=node.line,
                                       lang=node.lang, entry_kind=c["entry_kind"],
                                       attrs={"framework": c.get("framework") or None,
                                              "convention": c["id"], "source": c["source"]})
                builder.add_edge(cid, node.id, "HANDLED_BY", node.file, node.line, "exact")
            n += 1
            break
    return {"matched": n}


def labels(convs: list[dict]) -> list[str]:
    """Short labels for `cg config show`."""
    out = []
    for c in convs:
        bits = [c["id"]]
        if c["files"]:
            bits.append("files=" + ",".join(c["files"]))
        if c.get("class"):
            bits.append("class=" + c["class"])
        if c.get("methods"):
            bits.append("method=" + "|".join(c["methods"]))
        if c.get("call"):
            bits.append("call=" + c["call"])
        if c.get("decorator"):
            bits.append("decorator=" + c["decorator"])
        bits.append(c["entry_kind"])
        out.append(" ".join(bits))
    return out
