"""AI harnesses part 3 (#113): LangGraph, LlamaIndex workflows, agent runners / composition, FastMCP mount.

Called from aitools.index after the #66 pass. Facts stay in the #31 endpoint / agent model:

  LangGraph     StateGraph.add_node / add_edge / add_conditional_edges (path maps, router literals),
                set_entry_point / START / END, Send / Command(goto=). The compiled graph is agent:<name>;
                GRAPH_NEXT links one node handler to the next. `cg tools --graph` prints the graphs.
  LlamaIndex    QueryEngineTool (+ ToolMetadata(name=)) is an llm_tool; workflow @step methods receive
                the event type they are annotated with.
  runners       Runner.run(agent) is the agent's entry; agent.as_tool() is an llm_tool; mcp_servers=[...]
                offers every tool of those servers; langchain_mcp_adapters load_mcp_tools / get_tools
                send to the paired server; FastMCP mount / import_server re-export tools under a prefix.
"""
from __future__ import annotations

import ast

from ...core.model import EXACT, RESOLVED
from ...protocols import protocol_receive, protocol_send

START_NAMES = {"START", "__start__"}
END_NAMES = {"END", "__end__"}
RUNNER_CALLS = {"run", "run_sync", "run_streamed"}
ADAPTER_CALLS = {"load_mcp_tools", "get_tools", "load_mcp_resources", "convert_mcp_tool_to_langchain_tool"}
MOUNT_CALLS = {"mount", "import_server"}


def _s(e):
    return e.value if isinstance(e, ast.Constant) and isinstance(e.value, str) else None


def _kw(call, *names):
    for k in call.keywords:
        if k.arg in names:
            return k.value
    return None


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


def _ann_name(e):
    if e is None:
        return None
    if isinstance(e, ast.Name):
        return e.id
    if isinstance(e, ast.Attribute):
        return e.attr
    if isinstance(e, ast.Subscript):
        return _ann_name(e.value)
    return None


def _goto_names(e):
    if e is None:
        return []
    if (s := _s(e)):
        return [s]
    if isinstance(e, ast.Name) and e.id in START_NAMES | END_NAMES:
        return [e.id]
    if isinstance(e, (ast.List, ast.Tuple, ast.Set)):
        out = []
        for x in e.elts:
            out += _goto_names(x)
        return out
    return []


def apply(prog, b, walk_body, Ctx, *, servers, server_of, tool_of_func, agent_vars, recv, st) -> None:
    """Extend the #66 graph with part-3 facts. `servers` / `server_of` / `agent_vars` are the maps aitools built."""
    ai_mods = {m.name for m in prog.modules.values() if any(
        isinstance(v, tuple) and len(v) > 1 and isinstance(v[1], str) and v[1].split(".")[0] in
        ("mcp", "fastmcp", "openai", "agents", "anthropic", "langchain", "langchain_core", "langchain_community",
         "langchain_openai", "langchain_anthropic", "langgraph", "llama_index", "langchain_mcp_adapters")
        for v in m.imports.values())}
    if not ai_mods:
        return
    graphs = _langgraph(prog, b, walk_body, Ctx, ai_mods, st)
    _llamaindex_steps(prog, b, ai_mods, recv, st)
    _runners_and_composition(prog, b, walk_body, Ctx, ai_mods, servers, server_of, tool_of_func, agent_vars, recv, st)
    _fastmcp_mount(prog, b, walk_body, servers, server_of, st)
    if graphs:
        st["graphs"] = graphs


def _langgraph(prog, b, walk_body, Ctx, ai_mods, st) -> list:
    """StateGraph construction -> agent:<name> with GRAPH_NEXT between node handlers."""
    graphs_out = []
    # (module, var) -> {nodes: {name: handler_id}, pending edges, line, file, builder var}
    built: dict = {}

    def graph_key(m, var):
        return (m.name, var)

    def ensure(m, var, line):
        k = graph_key(m, var)
        if k not in built:
            built[k] = {"nodes": {}, "edges": [], "entry": None, "file": m.file, "line": line, "module": m.name, "var": var}
        return built[k]

    def handler_of(m, f, expr, ctx):
        if expr is None:
            return None
        t = prog.infer(expr, ctx)
        if t and t[0] in ("func", "bound") and hasattr(t[1], "id") and t[1].id in b.nodes:
            return t[1].id
        if isinstance(expr, ast.Name):
            r = prog.resolve_name(m, expr.id)
            if r and r[0] == "func" and r[1].id in b.nodes:
                return r[1].id
            # ToolNode / local callable assigned in this function
            if f is not None:
                for sub in ast.walk(f.node):
                    if isinstance(sub, ast.Assign) and any(isinstance(t, ast.Name) and t.id == expr.id for t in sub.targets):
                        return handler_of(m, f, sub.value, ctx)
        if isinstance(expr, ast.Call):
            # ToolNode([...]) / a nested factory: the enclosing function is the handler
            if f is not None and f.id in b.nodes:
                return f.id
        return f.id if f is not None and f.id in b.nodes else None

    def add_edge_rec(g, src, dst, line, how, extra=None):
        if not src or not dst or src in END_NAMES or dst in START_NAMES:
            return
        g["edges"].append({"from": src, "to": dst, "line": line, "how": how, **(extra or {})})

    scopes = []
    for f in prog.funcs.values():
        if f.module.name in ai_mods:
            scopes.append((f.module, f, list(walk_body(f.node))))
    for m in prog.modules.values():
        if m.name in ai_mods:
            scopes.append((m, None, [s for st_ in m.tree.body if not isinstance(st_, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                                     for s in ast.walk(st_)]))

    for m, f, nodes in scopes:
        ctx = Ctx(m, f, f.cls if f else None)
        assigned = {}
        for sub in nodes:
            if isinstance(sub, ast.Assign) and isinstance(sub.value, ast.Call) and len(sub.targets) == 1 \
                    and isinstance(sub.targets[0], ast.Name):
                assigned[id(sub.value)] = sub.targets[0].id
            if isinstance(sub, ast.AnnAssign) and isinstance(sub.target, ast.Name) and isinstance(sub.value, ast.Call):
                assigned[id(sub.value)] = sub.target.id
        for sub in nodes:
            if not isinstance(sub, ast.Call):
                continue
            last = _last(sub.func)
            head = _head(m, sub.func)
            var = assigned.get(id(sub))
            recv_var = sub.func.value.id if isinstance(sub.func, ast.Attribute) and isinstance(sub.func.value, ast.Name) else None
            if last == "StateGraph" and (head in (None, "langgraph") or (head or "").startswith("langgraph")):
                if var:
                    ensure(m, var, sub.lineno)
                continue
            if recv_var and (graph_key(m, recv_var) in built or last in
                    ("add_node", "add_edge", "add_conditional_edges", "set_entry_point", "set_finish_point", "compile")):
                g = ensure(m, recv_var, sub.lineno) if recv_var else None
                if g is None:
                    continue
                if last == "add_node":
                    nm = _s(sub.args[0]) if sub.args else _s(_kw(sub, "node", "name"))
                    fnx = sub.args[1] if len(sub.args) > 1 else _kw(sub, "action", "node")
                    if nm is None and isinstance(sub.args[0] if sub.args else None, ast.Name) and fnx is None:
                        # add_node(fn) : the function name is the node name
                        fnx = sub.args[0]
                        hid = handler_of(m, f, fnx, ctx)
                        nm = fnx.id if isinstance(fnx, ast.Name) else None
                    else:
                        hid = handler_of(m, f, fnx, ctx)
                    if nm:
                        g["nodes"][nm] = hid
                elif last == "add_edge":
                    a = _s(sub.args[0]) if sub.args else None
                    bnm = _s(sub.args[1]) if len(sub.args) > 1 else None
                    if a is None and sub.args and isinstance(sub.args[0], ast.Name):
                        a = sub.args[0].id
                    if bnm is None and len(sub.args) > 1 and isinstance(sub.args[1], ast.Name):
                        bnm = sub.args[1].id
                    add_edge_rec(g, a, bnm, sub.lineno, "add_edge")
                elif last == "add_conditional_edges":
                    src = _s(sub.args[0]) if sub.args else (sub.args[0].id if sub.args and isinstance(sub.args[0], ast.Name) else None)
                    router = sub.args[1] if len(sub.args) > 1 else _kw(sub, "path")
                    pmap = sub.args[2] if len(sub.args) > 2 else _kw(sub, "path_map", "conditional_edge_mapping")
                    dests = []
                    if isinstance(pmap, ast.Dict):
                        for k, v in zip(pmap.keys, pmap.values):
                            dests += _goto_names(v) or ([_s(k)] if _s(k) else [])
                    elif isinstance(pmap, (ast.List, ast.Tuple)):
                        dests += _goto_names(pmap)
                    # router returning a literal: `def route(s): return "tools"` / `return END`
                    if router is not None:
                        rh = handler_of(m, f, router, ctx)
                        rf = prog.funcs.get(rh.split(":", 1)[-1]) if rh else None
                        if rf is None and isinstance(router, ast.Name):
                            r = prog.resolve_name(m, router.id)
                            rf = r[1] if r and r[0] == "func" else None
                        if rf is not None:
                            for n in ast.walk(rf.node):
                                if isinstance(n, ast.Return) and n.value is not None:
                                    dests += _goto_names(n.value)
                    if not dests:
                        dests = list(g["nodes"])
                    for d in dict.fromkeys(dests):
                        add_edge_rec(g, src, d, sub.lineno, "conditional", {"router": True})
                elif last == "set_entry_point":
                    g["entry"] = _s(sub.args[0]) if sub.args else (sub.args[0].id if sub.args and isinstance(sub.args[0], ast.Name) else None)
                elif last == "set_finish_point":
                    fin = _s(sub.args[0]) if sub.args else None
                    if fin:
                        add_edge_rec(g, fin, "END", sub.lineno, "finish")
                elif last == "compile" and var:
                    # compiled graph keeps the builder's nodes
                    built[graph_key(m, var)] = g
            # Send("node", ...) / Command(goto="node")
            if last == "Send" and sub.args:
                dest = _s(sub.args[0]) or (sub.args[0].id if isinstance(sub.args[0], ast.Name) else None)
                owner = recv_var
                # attach to every graph in this module that has the dest node
                for k, g in built.items():
                    if k[0] == m.name and dest and dest in g["nodes"]:
                        src = next((n for n, h in g["nodes"].items() if f and h == f.id), g.get("entry") or next(iter(g["nodes"]), None))
                        add_edge_rec(g, src, dest, sub.lineno, "Send")
            if last == "Command":
                dests = _goto_names(_kw(sub, "goto"))
                for k, g in built.items():
                    if k[0] != m.name:
                        continue
                    src = next((n for n, h in g["nodes"].items() if f and h == f.id), g.get("entry"))
                    for d in dests:
                        add_edge_rec(g, src, d, sub.lineno, "Command")

    # START / END edges: START -> entry, finish -> END (END is not a handler).
    # `app = g.compile()` aliases the builder, so walk each graph object once.
    seen_g: set[int] = set()
    for k, g in list(built.items()):
        if id(g) in seen_g:
            continue
        seen_g.add(id(g))
        if g.get("entry"):
            add_edge_rec(g, "START", g["entry"], g["line"], "entry")
        aname = f"{g['module']}.{g['var']}"
        aid = b.add_node("agent", aname, g["var"], fqn=aname, file=g["file"], line=g["line"], lang="python",
                         attrs={"framework": "langgraph", "graph": True,
                                "nodes": sorted(g["nodes"]), "entry": g.get("entry"),
                                "edges": [{"from": e["from"], "to": e["to"], "how": e["how"]} for e in g["edges"]]})
        st["agents"] = st.get("agents", 0) + 1
        for nm, hid in g["nodes"].items():
            if hid and hid in b.nodes:
                b.add_edge(aid, hid, "OFFERS_TOOL", g["file"], g["line"], RESOLVED, node=nm)
        for e in g["edges"]:
            src_h = g["nodes"].get(e["from"])
            dst_h = g["nodes"].get(e["to"])
            if src_h and dst_h and src_h in b.nodes and dst_h in b.nodes:
                b.add_edge(src_h, dst_h, "GRAPH_NEXT", g["file"], e["line"], RESOLVED, how=e["how"],
                           graph=aname, src_node=e["from"], dst_node=e["to"])
        graphs_out.append({"id": aid, "name": aname, "nodes": g["nodes"], "edges": g["edges"], "entry": g.get("entry"),
                           "at": f"{g['file']}:{g['line']}"})
    st["langgraph"] = len(graphs_out)
    return graphs_out


def _llamaindex_steps(prog, b, ai_mods, recv, st) -> None:
    """Workflow `@step` methods receive the event type of their first annotated parameter."""
    for f in prog.funcs.values():
        if f.module.name not in ai_mods or f.id not in b.nodes:
            continue
        if not any((_last(d.func if isinstance(d, ast.Call) else d) == "step") for d in f.decorators):
            continue
        head_ok = False
        for d in f.decorators:
            de = d.func if isinstance(d, ast.Call) else d
            h = _head(f.module, de)
            if h in (None, "llama_index") or (h or "").startswith("llama"):
                head_ok = True
        if not head_ok and not any(
                isinstance(v, tuple) and len(v) > 1 and isinstance(v[1], str) and v[1].split(".")[0] == "llama_index"
                for v in f.module.imports.values()):
            continue
        ev = None
        args = [a for a in f.node.args.args if a.arg not in ("self", "cls")]
        if args:
            ev = _ann_name(args[0].annotation)
        nm = ev or f.name
        nid = recv("llm_tool", nm, f, f.file, f.line, EXACT, "llamaindex", schema_source="workflow step",
                   description=None, event=ev)
        if nid:
            st["llm_tools"] = st.get("llm_tools", 0) + 1
            st["llama_steps"] = st.get("llama_steps", 0) + 1


def _query_engine_name(call):
    """QueryEngineTool name from `name=` or `metadata=ToolMetadata(name=)`."""
    nm = _s(_kw(call, "name"))
    if nm:
        return nm
    md = _kw(call, "metadata")
    if isinstance(md, ast.Call) and _last(md.func) in ("ToolMetadata", "QueryEngineTool"):
        return _s(_kw(md, "name")) or (_s(md.args[0]) if md.args else None)
    return None


def _runners_and_composition(prog, b, walk_body, Ctx, ai_mods, servers, server_of, tool_of_func, agent_vars, recv, st) -> None:
    """Runner.run, as_tool, mcp_servers=, langchain_mcp_adapters."""
    # agent var -> agent id (module-level)
    agents_by_var = {k: v[0] for k, v in agent_vars.items()}

    def agent_id_of(m, expr, ctx):
        if isinstance(expr, ast.Name):
            if (m.name, expr.id) in agents_by_var:
                return agents_by_var[(m.name, expr.id)]
            r = prog.resolve_name(m, expr.id)
            if r and r[0] == "var" and (r[1].name, r[2]) in agents_by_var:
                return agents_by_var[(r[1].name, r[2])]
            # Agent(...) assigned locally
            return None
        return None

    def server_tools(srv):
        if not srv:
            return []
        return [n.id for n in b.nodes.values() if n.kind == "endpoint" and n.id.startswith("endpoint:mcp_")
                and (n.attrs or {}).get("server") == srv]

    scopes = []
    for f in prog.funcs.values():
        if f.module.name in ai_mods:
            scopes.append((f.module, f, list(walk_body(f.node))))
    for m in prog.modules.values():
        if m.name in ai_mods:
            scopes.append((m, None, [s for st_ in m.tree.body if not isinstance(st_, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                                     for s in ast.walk(st_)]))

    as_tool_of: dict = {}     # (module, var) of as_tool() result -> agent id

    for m, f, nodes in scopes:
        ctx = Ctx(m, f, f.cls if f else None)
        assigned = {}
        for sub in nodes:
            if isinstance(sub, ast.Assign) and len(sub.targets) == 1 and isinstance(sub.targets[0], ast.Name):
                assigned[id(sub.value)] = sub.targets[0].id
        for sub in nodes:
            if not isinstance(sub, ast.Call):
                continue
            last = _last(sub.func)
            head = _head(m, sub.func)
            # Runner.run(agent) / Runner.run_sync(agent)
            if last in RUNNER_CALLS and isinstance(sub.func, ast.Attribute):
                recv_n = sub.func.value
                rlast = _last(recv_n)
                if rlast == "Runner" or (head == "agents"):
                    ag = sub.args[0] if sub.args else _kw(sub, "starting_agent", "agent")
                    aid = agent_id_of(m, ag, ctx) if ag is not None else None
                    if aid and f is not None:
                        b.add_edge(f.id, aid, "CALLS", m.file, sub.lineno, RESOLVED, via="Runner.run")
                        n = b.nodes.get(f.id)
                        if n is not None and not n.entry_kind:
                            n.entry_kind = "llm_tool"
                        st["runners"] = st.get("runners", 0) + 1
            # agent.as_tool(...)
            if last == "as_tool" and isinstance(sub.func, ast.Attribute):
                aid = agent_id_of(m, sub.func.value, ctx)
                if aid:
                    aname = aid.split(":", 1)[1]
                    nm = _s(_kw(sub, "tool_name", "name")) or aname.rsplit(".", 1)[-1]
                    handler = f.id if f is not None else m.id
                    nid = recv("llm_tool", nm, handler if isinstance(handler, str) else handler, m.file, sub.lineno, RESOLVED,
                               "openai-agents", schema_source="as_tool", agent=aid)
                    if nid:
                        b.add_edge(aid, nid, "OFFERS_TOOL", m.file, sub.lineno, RESOLVED, via="as_tool")
                        var = assigned.get(id(sub))
                        if var:
                            as_tool_of[(m.name, var)] = nid
                        st["as_tool"] = st.get("as_tool", 0) + 1
            # Agent(..., mcp_servers=[...])
            if last == "Agent":
                ms = _kw(sub, "mcp_servers")
                var = assigned.get(id(sub))
                aid = agents_by_var.get((m.name, var)) if var else None
                servers_listed = []
                if isinstance(ms, (ast.List, ast.Tuple)):
                    servers_listed = list(ms.elts)
                elif isinstance(ms, ast.Name):
                    servers_listed = [ms]
                for el in servers_listed:
                    srv = None
                    if isinstance(el, ast.Name):
                        srv = server_of(m, el.id)
                    elif isinstance(el, ast.Call):
                        srv = _s(el.args[0]) if el.args else _s(_kw(el, "name"))
                    for tid in server_tools(srv):
                        src = aid or (f.id if f else m.id)
                        b.add_edge(src, tid, "OFFERS_TOOL" if aid else "SENDS_TO", m.file, sub.lineno, RESOLVED,
                                   via="mcp_servers")
                        st["offers"] = st.get("offers", 0) + 1
            # langchain_mcp_adapters: load_mcp_tools(session) / client.get_tools()
            if last in ADAPTER_CALLS and (head in (None, "langchain_mcp_adapters") or (head or "").startswith("langchain")):
                src = f.id if f is not None else m.id
                # pair to every known MCP server when the adapter does not name one; transport pairing in aitools
                # narrows client calls, adapters typically wrap a session whose server is the one in this module
                paired = None
                for (mn, _var), sn in servers.items():
                    if mn == m.name:
                        paired = sn
                        break
                names = server_tools(paired) if paired else [
                    n.id for n in b.nodes.values() if n.kind == "endpoint" and n.id.startswith("endpoint:mcp_tool:")]
                for tid in names:
                    # SENDS_TO the receive endpoint directly when the server is known
                    proto_name = tid.split(":", 2)[-1]
                    protocol_send(b, "mcp_tool", proto_name, src, m.file, sub.lineno, RESOLVED, role="invoke",
                                  framework="mcp", via=last)
                    st["mcp"]["client_calls"] = st["mcp"].get("client_calls", 0) + 1

    # tools_in cannot see as_tool vars unless we record them: expose via tool_of_func is wrong; store on builder
    b.__dict__.setdefault("as_tool_endpoints", {}).update(as_tool_of)
    # Agent(..., tools=[helper]) where helper = other.as_tool(): the first pass ran before as_tool endpoints existed
    for m, f, nodes in scopes:
        assigned = {}
        for sub in nodes:
            if isinstance(sub, ast.Assign) and len(sub.targets) == 1 and isinstance(sub.targets[0], ast.Name):
                assigned[id(sub.value)] = sub.targets[0].id
        for sub in nodes:
            if not isinstance(sub, ast.Call) or _last(sub.func) != "Agent":
                continue
            var = assigned.get(id(sub))
            aid = agents_by_var.get((m.name, var)) if var else None
            tv = _kw(sub, "tools")
            if not aid or not isinstance(tv, (ast.List, ast.Tuple)):
                continue
            for el in tv.elts:
                nid = as_tool_of.get((m.name, el.id)) if isinstance(el, ast.Name) else None
                if nid:
                    b.add_edge(aid, nid, "OFFERS_TOOL", m.file, sub.lineno, RESOLVED, via="as_tool")


def _fastmcp_mount(prog, b, walk_body, servers, server_of, st) -> None:
    """FastMCP.mount / import_server: re-export the child server's tools under `prefix_name` (and `prefix/name`)."""
    recvs = [(e.src, e.dst) for e in b.edges.values() if e.kind == "RECEIVED_BY" and e.src.startswith("endpoint:mcp_")]

    def tools_of(srv):
        out = []
        for n in b.nodes.values():
            if n.kind != "endpoint" or not n.id.startswith("endpoint:mcp_"):
                continue
            if (n.attrs or {}).get("server") == srv:
                out.append(n)
        return out

    scopes = []
    for f in prog.funcs.values():
        scopes.append((f.module, f, list(walk_body(f.node))))
    for m in prog.modules.values():
        scopes.append((m, None, [s for st_ in m.tree.body if not isinstance(st_, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                                 for s in ast.walk(st_)]))

    for m, f, nodes in scopes:
        for sub in nodes:
            if not isinstance(sub, ast.Call) or _last(sub.func) not in MOUNT_CALLS:
                continue
            if not (isinstance(sub.func, ast.Attribute) and isinstance(sub.func.value, ast.Name)):
                continue
            parent = server_of(m, sub.func.value.id)
            child = None
            if sub.args and isinstance(sub.args[0], ast.Name):
                child = server_of(m, sub.args[0].id)
            prefix = _s(_kw(sub, "prefix")) or (_s(sub.args[1]) if len(sub.args) > 1 else None)
            if not parent or not child:
                continue
            for n in tools_of(child):
                kind = n.id.split(":")[1]          # mcp_tool / mcp_resource / mcp_prompt
                rest = n.id.split(":", 2)[-1]      # server/name
                _, _, nm = rest.partition("/")
                new_nm = f"{prefix}_{nm}" if prefix else nm
                handler = next((dst for src, dst in recvs if src == n.id), None)
                if not handler:
                    continue
                protocol_receive(b, kind, f"{parent}/{new_nm}", handler, n.file, n.line, RESOLVED, framework="mcp",
                                 via=_last(sub.func),
                                 node_attrs={"framework": "mcp", "server": parent, "toolset": parent,
                                             "mounted_from": child, "prefix": prefix, "schema_source": "mount"})
                st["mcp"]["tool" if kind == "mcp_tool" else kind.replace("mcp_", "")] = \
                    st["mcp"].get("tool" if kind == "mcp_tool" else kind.replace("mcp_", ""), 0) + 1
                st["mounts"] = st.get("mounts", 0) + 1
