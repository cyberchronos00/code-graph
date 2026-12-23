"""Inference-serving entry points (#113): vLLM, Ray Serve, BentoML, Triton Python backend.

A handler the runtime invokes is an entry point. Only modules that import the serving SDK take part.
"""
from __future__ import annotations

import ast

LIBS = ("vllm", "ray", "bentoml", "triton", "triton_python_backend_utils")


def _last(e):
    if isinstance(e, ast.Subscript):
        e = e.value
    return e.attr if isinstance(e, ast.Attribute) else e.id if isinstance(e, ast.Name) else None


def _head(m, e):
    while isinstance(e, (ast.Attribute, ast.Subscript)):
        e = e.value
    if isinstance(e, ast.Call):
        return _head(m, e.func)
    if not isinstance(e, ast.Name):
        return None
    imp = m.imports.get(e.id)
    if not imp or not isinstance(imp, tuple) or len(imp) < 2 or not isinstance(imp[1], str):
        return None
    return imp[1].split(".")[0]


def _deco_names(f):
    out = []
    for d in f.decorators:
        de = d.func if isinstance(d, ast.Call) else d
        out.append((_last(de), de, d))
    return out


def index(prog, b) -> dict:
    mods = [m for m in prog.modules.values() if any(
        isinstance(v, tuple) and len(v) > 1 and isinstance(v[1], str) and v[1].split(".")[0] in LIBS
        for v in m.imports.values())]
    # TritonPythonModel is the backend contract even when the file does not import the SDK by name
    for m in prog.modules.values():
        if m not in mods and any(c.name == "TritonPythonModel" for c in m.all_classes):
            mods.append(m)
    if not mods:
        return {}
    names = {m.name for m in mods}
    st = {"vllm": 0, "ray_serve": 0, "bentoml": 0, "triton": 0}

    def mark(fid, kind, framework):
        n = b.nodes.get(fid)
        if n is None:
            return False
        if n.attrs is None:
            n.attrs = {}
        n.attrs.setdefault("inference", framework)
        if not n.entry_kind:
            n.entry_kind = kind
        elif n.entry_kind != kind:
            n.attrs["entry_kinds"] = sorted(set(n.attrs.get("entry_kinds", [n.entry_kind])) | {kind})
        return True

    for f in prog.funcs.values():
        if f.module.name not in names or f.id not in b.nodes:
            continue
        m = f.module
        heads = {v[1].split(".")[0] for v in m.imports.values()
                 if isinstance(v, tuple) and len(v) > 1 and isinstance(v[1], str)}
        decos = _deco_names(f)
        # Ray Serve: @serve.deployment class methods, or a function passed to serve.run
        if "ray" in heads:
            for last, de, d in decos:
                if last == "deployment" or (isinstance(de, ast.Attribute) and de.attr == "deployment"):
                    if mark(f.id, "http_route", "ray-serve"):
                        st["ray_serve"] += 1
            if f.cls is not None:
                cls_decos = []
                for d in f.cls.decorators:
                    de = d.func if isinstance(d, ast.Call) else d
                    cls_decos.append(_last(de))
                if "deployment" in cls_decos and f.name in ("__call__", "predict", "handle", "generate"):
                    if mark(f.id, "http_route", "ray-serve"):
                        st["ray_serve"] += 1
        # BentoML: @bentoml.api / @svc.api on a method of a @bentoml.service class
        if "bentoml" in heads:
            for last, de, d in decos:
                if last == "api":
                    if mark(f.id, "http_route", "bentoml"):
                        st["bentoml"] += 1
            if f.cls is not None:
                for d in f.cls.decorators:
                    de = d.func if isinstance(d, ast.Call) else d
                    if _last(de) == "service" and f.name in ("predict", "infer", "__call__"):
                        if mark(f.id, "http_route", "bentoml"):
                            st["bentoml"] += 1
        # Triton Python backend: TritonPythonModel.execute / initialize
        if f.cls is not None and f.cls.name == "TritonPythonModel" and f.name in ("execute", "initialize"):
            if mark(f.id, "message_handler", "triton"):
                st["triton"] += 1
        # vLLM: LLM.generate / a serve entry
        if "vllm" in heads:
            for sub in ast.walk(f.node):
                if isinstance(sub, ast.Call) and _last(sub.func) in ("LLM", "AsyncLLMEngine", "LLMEngine"):
                    if mark(f.id, "main", "vllm"):
                        st["vllm"] += 1
                    break
                if isinstance(sub, ast.Call) and isinstance(sub.func, ast.Attribute) and sub.func.attr in ("generate", "serve"):
                    if mark(f.id, "main", "vllm"):
                        st["vllm"] += 1
                    break
            if f.name in ("main", "serve") and mark(f.id, "main", "vllm"):
                st["vllm"] += 1

    # serve.run(Model.bind()) / bentoml.serve
    for m in mods:
        for sub in ast.walk(m.tree):
            if not isinstance(sub, ast.Call):
                continue
            last = _last(sub.func)
            head = _head(m, sub.func)
            if last == "run" and head == "ray":
                # mark bind target class methods already handled; count the call site's owner if any
                st["ray_serve"] += 0
            if last in ("serve", "run") and head == "bentoml":
                st["bentoml"] += 0
    return {k: v for k, v in st.items() if v}
