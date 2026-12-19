"""Laravel route response shapes: `response()->json([...])` and JsonResource `toArray()`.

Each shape is `{status, keys, file, line}` on `attrs.response.shapes`, the same form Django
writes. A key records `type`, `optional`, `nullable`, `file` and `line`. JsonResource and
`::collection` wrap the `toArray()` keys under `data` unless wrapping is turned off.
Spreads and `array_merge` of unknown arrays are left out.
"""
from __future__ import annotations

RESOURCE_BASES = {
    "illuminate\\http\\resources\\json\\jsonresource",
    "illuminate\\http\\resources\\json\\resourcecollection",
    "illuminate\\http\\resources\\json\\anonymousresourcecollection",
}
COLLECTION_BASES = {
    "illuminate\\http\\resources\\json\\resourcecollection",
    "illuminate\\http\\resources\\json\\anonymousresourcecollection",
}


def attach_route_responses(lv) -> int:
    """Copy the action's returned JSON shape onto each route as attrs.response.shapes."""
    fns = {fn.id: fn for fn in lv.prog.all_funcs}
    n = 0
    routes_of: dict[str, list] = {}
    for e in lv.b.edges.values():
        if e.kind == "ROUTES_TO":
            routes_of.setdefault(e.dst, []).append(e)
    for meth_id, edges in routes_of.items():
        fn = fns.get(meth_id)
        if not fn:
            continue
        shapes = shapes_of(lv.prog, fn)
        if not shapes:
            continue
        for e in edges:
            node = lv.b.nodes.get(e.src)
            if not node or node.kind != "route":
                continue
            node.attrs["response"] = {"shapes": shapes}
            n += 1
    return n


def shapes_of(prog, fn, depth=0) -> list[dict]:
    if depth > 3 or not fn:
        return []
    out = []
    for f in fn.facts:
        if f.get("t") != "return" or f.get("ctx"):
            continue
        sh = shape_of_expr(prog, fn, f.get("expr"), f.get("line") or fn.line, depth)
        if sh:
            out.append(sh)
    return _merge_status(out)


def shape_of_expr(prog, fn, expr, line, depth=0) -> dict | None:
    expr = _unwrap(expr)
    if not isinstance(expr, dict):
        return None
    k = expr.get("k")
    if k == "arr":
        keys = keys_of_array(expr, fn.file, line)
        return {"status": 200, "keys": keys, "file": fn.file, "line": line} if keys else None
    if k == "func" and _leaf(expr.get("n")) == "response":
        return None
    if k == "mcall":
        return _shape_of_mcall(prog, fn, expr, line, depth)
    if k == "scall":
        return _shape_of_scall(prog, fn, expr, line, depth)
    if k == "new":
        return _shape_of_resource(prog, expr.get("class"), line, fn.file, many=False)
    if k == "var":
        assigned = _assigns(fn, expr.get("n"))
        if len(assigned) == 1:
            return shape_of_expr(prog, fn, assigned[0], line, depth + 1)
    return None


def _shape_of_mcall(prog, fn, expr, line, depth) -> dict | None:
    name = (expr.get("m") or "").lower()
    of = expr.get("of") or {}
    args = expr.get("args") or []
    if name == "json" and _is_response_factory(of):
        return _json_shape(prog, fn, args, line, depth)
    if name in ("setstatuscode", "setstatus") and args:
        inner = shape_of_expr(prog, fn, of, line, depth + 1)
        st = _int_arg(args[0])
        if inner and st is not None:
            inner = dict(inner, status=st)
        return inner
    if name == "response":
        return shape_of_expr(prog, fn, of, line, depth + 1)
    return None


def _shape_of_scall(prog, fn, expr, line, depth) -> dict | None:
    name = (expr.get("m") or "").lower()
    cls = expr.get("class")
    args = expr.get("args") or []
    if name == "json" and _is_response_class(cls):
        return _json_shape(prog, fn, args, line, depth)
    if name == "collection" and _is_resource(prog, cls):
        return _shape_of_resource(prog, cls, line, fn.file, many=True)
    if name == "make" and _is_resource(prog, cls):
        return _shape_of_resource(prog, cls, line, fn.file, many=False)
    return None


def _json_shape(prog, fn, args, line, depth) -> dict | None:
    if not args:
        return None
    status = _int_arg(args[1]) if len(args) > 1 else 200
    if status is None:
        status = 200
    payload = _unwrap(args[0])
    sh = shape_of_expr(prog, fn, payload, line, depth + 1)
    if sh:
        return dict(sh, status=status, file=fn.file, line=line)
    if isinstance(payload, dict) and payload.get("k") == "arr":
        keys = keys_of_array(payload, fn.file, line)
        return {"status": status, "keys": keys, "file": fn.file, "line": line} if keys else None
    return None


def _shape_of_resource(prog, cls, line, file, many: bool) -> dict | None:
    if not cls or not _is_resource(prog, cls):
        return None
    inner = resource_keys(prog, cls)
    if inner is None:
        return None
    wrap = resource_wrap(prog, cls)
    if many:
        body = {"type": "list", "many": True, "children": inner, "file": file, "line": line}
    else:
        body = {"type": "dict", "children": inner, "file": file, "line": line}
    keys = {wrap: body} if wrap else inner
    return {"status": 200, "keys": keys, "file": file, "line": line, "resource": cls}


def resource_keys(prog, cls) -> dict | None:
    fn = prog.find_method(cls, "toArray")
    if not fn:
        return None
    merged = {}
    for f in fn.facts:
        if f.get("t") != "return" or f.get("ctx"):
            continue
        expr = _unwrap(f.get("expr"))
        if isinstance(expr, dict) and expr.get("k") == "arr":
            merged.update(keys_of_array(expr, fn.file, f.get("line") or fn.line))
    return merged or None


def resource_wrap(prog, cls) -> str | None:
    c = prog.cls(cls)
    if c:
        p = c.props.get("wrap")
        if p is not None:
            d = p.get("default")
            if d is None or d is False:
                return None
            if isinstance(d, str):
                return d or None
        if any(a.lower() in COLLECTION_BASES for a in prog.ancestors(cls)):
            return "data"
    return "data"


def keys_of_array(arr, file, line) -> dict:
    out = {}
    for it in arr.get("items") or []:
        key = it.get("key") or {}
        if key.get("k") != "str" or not key.get("v"):
            continue  # spread / unknown key
        name = key["v"]
        val = it.get("v") or {}
        info = _value_info(val, file, line)
        out[name] = info
    return out


def _value_info(val, file, line) -> dict:
    val = val or {}
    info = {"file": file, "line": line, "optional": False, "nullable": False, "children": None}
    k = val.get("k")
    if k == "str":
        info["type"] = "string"
    elif k == "int":
        info["type"] = "integer"
    elif k == "arr":
        info["type"] = "array"
        kids = keys_of_array(val, file, line)
        if kids:
            info["children"] = kids
            info["type"] = "dict"
    elif k == "cfetch" and (val.get("n") or "").lower() in ("true", "false"):
        info["type"] = "boolean"
    elif k == "cfetch" and (val.get("n") or "").lower() == "null":
        info["type"] = "null"
        info["nullable"] = True
    elif k == "alt" and val.get("op") == "coalesce":
        left = (val.get("opts") or [None])[0]
        info = _value_info(left, file, line)
        info["nullable"] = True
        info["optional"] = True
    elif k == "mcall" and (val.get("m") or "").lower() == "when":
        info["optional"] = True
        args = val.get("args") or []
        if len(args) > 1:
            inner = _value_info(args[1], file, line)
            info.update({x: inner[x] for x in ("type", "children", "nullable") if x in inner})
    else:
        info["type"] = None
    return info


def _is_response_factory(d) -> bool:
    d = _unwrap(d)
    if not isinstance(d, dict):
        return False
    if d.get("k") == "func" and _leaf(d.get("n")) == "response":
        return True
    if d.get("k") == "mcall":
        return _is_response_factory(d.get("of"))
    return False


def _is_response_class(cls: str | None) -> bool:
    if not cls:
        return False
    leaf = cls.split("\\")[-1].lower()
    return leaf in ("response", "jsonresponse") or cls.lower().endswith("\\response")


def _is_resource(prog, cls: str | None) -> bool:
    if not cls:
        return False
    if not prog.cls(cls):
        return cls.split("\\")[-1].endswith("Resource")
    return any(a.lower() in RESOURCE_BASES or a.lower().endswith("\\jsonresource") for a in prog.ancestors(cls))


def _assigns(fn, name) -> list:
    return [f.get("expr") for f in fn.facts if f.get("t") == "assign" and f.get("var") == name and not f.get("ctx")]


def _unwrap(d):
    while isinstance(d, dict) and d.get("k") == "alt" and d.get("op") in ("ternary", "elvis") and d.get("opts"):
        d = d["opts"][0]
    return d


def _int_arg(d) -> int | None:
    if isinstance(d, dict) and d.get("k") == "int":
        return int(d["v"])
    return None


def _leaf(n) -> str:
    return (n or "").split("\\")[-1].lower()


def _merge_status(shapes: list[dict]) -> list[dict]:
    by = {}
    for s in shapes:
        st = s.get("status")
        if st not in by:
            by[st] = dict(s, keys=dict(s.get("keys") or {}))
        else:
            by[st]["keys"].update(s.get("keys") or {})
    return [by[k] for k in sorted(by, key=lambda x: (x is None, x or 0))]
