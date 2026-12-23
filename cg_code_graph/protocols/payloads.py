"""Payload / DTO types on protocol send and receive edges (#112).

`schema_mismatch` already compares `schema` on both sides. gRPC / Thrift fill that from the
contract. This pass records a declared payload type on event, message, broker and Socket.IO
handlers and on emit / publish / dispatch sites when the type is written in the source:
a handler parameter annotation (Pydantic model, TypeScript DTO, `ArgOf<'Event'>`), or the
static type of the value passed to `emit` / `send` / `publish`. Untyped `dict` / `Any` /
`unknown` payloads stay unrecorded.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

SKIP = {
    "Any", "any", "unknown", "object", "Object", "dict", "Dict", "Mapping", "list", "List",
    "tuple", "Tuple", "str", "string", "bytes", "Bytes", "int", "float", "bool", "None",
    "undefined", "void", "never", "Message", "ConsumerRecord", "KafkaMessage", "Record",
    "Socket", "Request", "Response", "Job", "Queue", "Channel", "Client", "Server",
    "sid", "self", "cls",
}
RECV_EDGES = ("RECEIVED_BY", "LISTENED_BY", "HANDLED_BY")
SEND_EDGES = ("SENDS_TO", "DISPATCHES")
PY_ANN = re.compile(r"^\s*(?:async\s+)?def\s+\w+\s*\((.*)\)\s*(?:->.*)?:", re.S)
TS_PARAM = re.compile(
    r"(?:@\w+(?:\([^)]*\))?\s+)*([A-Za-z_]\w*)\s*\??\s*:\s*"
    r"(ArgOf\s*<[^>]+>|[A-Za-z_][\w.<>,\s|'\"\[\]]*)"
)
CTOR = re.compile(r"\b(?:new\s+)?([A-Z][A-Za-z0-9_]+)\s*\(")
IDENT = re.compile(r"^[A-Za-z_]\w*$")


def _clean(typ: str | None) -> str | None:
    if not typ:
        return None
    t = re.sub(r"\s+", " ", typ).strip().strip("'\"")
    t = t.replace(" | None", "").replace("| None", "").replace("Optional[", "").rstrip("]")
    t = t.split("=")[0].strip()
    if not t or t in SKIP or t.split("[", 1)[0].split("<", 1)[0] in SKIP:
        return None
    if t.startswith("{") or t in ("{}", "[]"):
        return None
    return t[:80]


def _read(root: Path, rel: str | None) -> str:
    if not rel:
        return ""
    p = root / rel
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _py_param_type(src: str, line: int | None) -> str | None:
    if not src:
        return None
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return None
    hits = []
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if line is None or n.lineno <= (line or 0) <= (n.end_lineno or n.lineno):
                hits.append(n)
    fn = min(hits, key=lambda n: (n.end_lineno or n.lineno) - n.lineno) if hits else None
    if fn is None:
        return None
    args = list(fn.args.posonlyargs) + list(fn.args.args) + list(fn.args.kwonlyargs)
    for a in args:
        if a.arg in ("self", "cls", "sid"):
            continue
        if a.annotation is None:
            continue
        try:
            text = ast.unparse(a.annotation)
        except Exception:  # noqa: BLE001
            text = getattr(a.annotation, "id", None)
        got = _clean(text)
        if got:
            return got
    return None


def _ts_param_type(src: str, line: int | None) -> str | None:
    if not src or not line:
        return None
    lines = src.splitlines()
    lo = max(0, line - 3)
    window = "\n".join(lines[lo:min(len(lines), line + 8)])
    # prefer the parameter list of the function nearest `line`
    m = re.search(r"\(([^)]{0,400})\)", window)
    blob = m.group(1) if m else window
    for pm in TS_PARAM.finditer(blob):
        name, typ = pm.group(1), pm.group(2)
        if name in ("self", "sid", "req", "res", "job", "socket", "client"):
            continue
        got = _clean(typ)
        if got:
            return got
    return None


def handler_schema(root: Path, file: str | None, line: int | None, lang: str | None) -> str | None:
    src = _read(root, file)
    if (lang or "").startswith("py") or (file or "").endswith(".py"):
        return _py_param_type(src, line)
    return _ts_param_type(src, line) or _py_param_type(src, line)


def _arg_type_from_call(src: str, line: int | None, lang: str | None) -> str | None:
    if not src or not line:
        return None
    lines = src.splitlines()
    if line < 1 or line > len(lines):
        return None
    text = lines[line - 1]
    # constructor / class call as the payload argument
    args = text[text.find("(") + 1:] if "(" in text else text
    parts = [p.strip() for p in args.split(",")]
    payload = parts[1] if len(parts) > 1 else (parts[0] if parts else "")
    payload = payload.rstrip(");")
    m = CTOR.search(payload)
    if m and m.group(1) not in SKIP:
        return m.group(1)
    if IDENT.match(payload):
        # local annotation of that name in the surrounding 40 lines
        window = "\n".join(lines[max(0, line - 40):line])
        if (lang or "").startswith("py") or True:
            am = re.search(rf"\b{re.escape(payload)}\s*:\s*([A-Za-z_][\w.<>,\s|'\"\[\]]*)", window)
            if am:
                return _clean(am.group(1))
            am = re.search(rf"\b(?:const|let|var)\s+{re.escape(payload)}\s*:\s*([A-Za-z_][\w.<>,\s|'\"\[\]]*)", window)
            if am:
                return _clean(am.group(1))
    return None


def send_schema(root: Path, file: str | None, line: int | None, lang: str | None) -> str | None:
    return _arg_type_from_call(_read(root, file), line, lang)


def apply(project, builder) -> dict:
    """Stamp `schema` on send / receive edges when a declared type is found. Endpoint nodes stay
    without a schema so a send / receive mismatch is still visible to `schema_mismatch`."""
    root = Path(project.root)
    st = {"payload_schemas": 0}
    proto_nodes = {nid for nid, n in builder.nodes.items()
                   if n.kind in ("endpoint", "event", "message", "job")}
    for e in builder.edges.values():
        if e.attrs.get("schema"):
            continue
        lang = None
        node = builder.nodes.get(e.src) or builder.nodes.get(e.dst)
        if node is not None:
            lang = node.lang
        schema = None
        if e.kind in RECV_EDGES and e.src in proto_nodes:
            handler = builder.nodes.get(e.dst)
            schema = handler_schema(root, (handler.file if handler else None) or e.file,
                                    (handler.line if handler else None) or e.line,
                                    (handler.lang if handler else None) or lang)
        elif e.kind in SEND_EDGES and e.dst in proto_nodes:
            srcn = builder.nodes.get(e.src)
            schema = send_schema(root, e.file or (srcn.file if srcn else None), e.line,
                                 (srcn.lang if srcn else None) or lang)
        if not schema:
            continue
        e.attrs["schema"] = schema
        st["payload_schemas"] += 1
    return st if st["payload_schemas"] else {}
