"""Realtime follow-ups (#147): WS / SSE message names, extra clients and servers, SFC Socket.IO,
receive wrappers, noServer router forms, and in-repo / cross-repo WebSocket linking."""
import json
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cg_code_graph.indexer import index_project  # noqa: E402
from cg_code_graph.link import link  # noqa: E402

FX = ROOT / "tests" / "rt_follow_fixture"


def _require_dart():
    from cg_code_graph.plugins.dart.plugin import find_dart
    cmd = find_dart() or "dart"
    if shutil.which(cmd) is None:
        pytest.skip("dart not found")
    try:
        r = subprocess.run([cmd, "--version"], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired) as ex:
        pytest.skip(f"dart unusable: {ex}")
    if r.returncode != 0:
        pytest.skip("dart unusable")


@pytest.fixture(scope="module")
def dbs(tmp_path_factory):
    d = tmp_path_factory.mktemp("rtf")
    out = {}
    repos = {
        "ws-server": FX / "ws-pair" / "server",
        "ws-client": FX / "ws-pair" / "client",
        "py-server": FX / "py-pair" / "server",
        "py-client": FX / "py-pair" / "client",
        "rust-ws": FX / "rust-ws",
        "java-sio": FX / "java-sio",
        "sfc-web": FX / "sfc-web",
        "kt-wrap": FX / "kt-wrap",
        "swift-wrap": FX / "swift-wrap",
        "inrepo-py": FX / "inrepo-py",
        "inrepo-kt": FX / "inrepo-kt",
        "inrepo-swift": FX / "inrepo-swift",
        "inrepo-rust": FX / "inrepo-rust",
        "router-ws": FX / "router-ws",
        "map-set-ws": FX / "map-set-ws",
        "neg-ws": FX / "neg-ws",
        "dart-ws": FX / "dart-ws",
    }
    for name, path in repos.items():
        out[name + "-stats"] = index_project(path, d / f"{name}.db", name)
        out[name] = d / f"{name}.db"
    out["link-ws"] = d / "link-ws.db"
    link(str(out["ws-server"]), str(out["ws-client"]), str(out["link-ws"]),
         backend_name="ws-server", frontend_name="ws-client")
    out["link-py"] = d / "link-py.db"
    link(str(out["py-server"]), str(out["py-client"]), str(out["link-py"]),
         backend_name="py-server", frontend_name="py-client")
    out["link-rust"] = d / "link-rust.db"
    link(str(out["py-server"]), str(out["rust-ws"]), str(out["link-rust"]),
         backend_name="py-server", frontend_name="rust-ws")
    return out


def _nodes(db, kind=None):
    con = sqlite3.connect(db)
    if kind:
        return {r[0]: json.loads(r[1] or "{}") for r in con.execute("select id, attrs from nodes where kind=?", (kind,))}
    return {r[0]: json.loads(r[1] or "{}") for r in con.execute("select id, attrs from nodes")}


def _edges(db, kind):
    con = sqlite3.connect(db)
    return {(r[0], r[1]) for r in con.execute("select src, dst from edges where kind=?", (kind,))}


def _http_calls(db):
    con = sqlite3.connect(db)
    return {(r[0], r[1], json.loads(r[2] or "{}").get("client"))
            for r in con.execute("select src, dst, attrs from edges where kind='HTTP_CALLS'")}


def test_ws_and_sse_message_names(dbs):
    srv, cli = dbs["ws-server"], dbs["ws-client"]
    rb, st = _edges(srv, "RECEIVED_BY"), _edges(srv, "SENDS_TO")
    assert ("endpoint:ws:/live#join", "function:src/server.ts#onLive") in rb
    assert ("function:src/server.ts#onLive", "endpoint:ws:/live#joined") in st
    assert ("function:src/server.ts#events", "endpoint:sse:/events#tick") in st
    assert ("function:src/server.ts#honoTicks", "endpoint:sse:/hono-events#ready") in st
    crb, cst = _edges(cli, "RECEIVED_BY"), _edges(cli, "SENDS_TO")
    assert ("endpoint:ws:/live#joined", "function:src/live.ts#connectLive") in crb
    assert ("function:src/live.ts#connectLive", "endpoint:ws:/live#join") in cst
    assert ("endpoint:sse:/events#tick", "function:src/live.ts#listenTicks") in crb
    linked_st, linked_rb = _edges(dbs["link-ws"], "SENDS_TO"), _edges(dbs["link-ws"], "RECEIVED_BY")
    join = next(i for i in _nodes(dbs["link-ws"]) if i.endswith("endpoint:ws:/live#join") or i == "endpoint:ws:/live#join")
    joined = next(i for i in _nodes(dbs["link-ws"]) if i.endswith("endpoint:ws:/live#joined") or i == "endpoint:ws:/live#joined")
    tick = next(i for i in _nodes(dbs["link-ws"]) if i.endswith("endpoint:sse:/events#tick") or i == "endpoint:sse:/events#tick")
    assert any(dst == join and "connectLive" in src for src, dst in linked_st)
    assert any(src == join and "onLive" in dst for src, dst in linked_rb)
    assert any(dst == joined and "onLive" in src for src, dst in linked_st)
    assert any(src == joined and "connectLive" in dst for src, dst in linked_rb)
    assert any(dst == tick and "events" in src for src, dst in linked_st)
    assert any(src == tick and "listenTicks" in dst for src, dst in linked_rb)
    mr = _edges(dbs["link-ws"], "MATCHES_ROUTE")
    assert any("http:WS" in a and "/live" in a and "route:WS /live" in b for a, b in mr)


def test_python_clients_and_sse(dbs):
    py = dbs["py-client"]
    calls = _http_calls(py)
    assert any(dst.startswith("http:WS") and "/live" in dst and client == "websockets" for _s, dst, client in calls)
    assert any(dst.startswith("http:WS") and "/live" in dst and client == "aiohttp" for _s, dst, client in calls)
    sio = _nodes(py)
    assert "endpoint:socketio:/chat#order:created" in sio
    assert "endpoint:socketio:/chat#order:create" in sio
    srv = _nodes(dbs["py-server"])
    assert "endpoint:sse:/stream#tick" in srv
    assert "endpoint:sse:/stream#done" in srv
    mr = _edges(dbs["link-py"], "MATCHES_ROUTE")
    assert any("http:WS" in a and "route:WS /live" in b for a, b in mr)


def test_rust_ws_clients(dbs):
    calls = _http_calls(dbs["rust-ws"])
    clients = {c for _s, dst, c in calls if dst.startswith("http:WS")}
    assert "tokio-tungstenite" in clients
    assert "tungstenite" in clients
    mr = _edges(dbs["link-rust"], "MATCHES_ROUTE")
    assert any("http:WS" in a and "route:WS /live" in b for a, b in mr)


def test_java_netty_socketio(dbs):
    ids = _nodes(dbs["java-sio"])
    assert "endpoint:socketio:/#chat:send" in ids
    assert "endpoint:socketio:/#chat:typing" in ids
    assert "endpoint:socketio:/#chat:message" in ids


def test_sfc_socketio(dbs):
    rb, st = _edges(dbs["sfc-web"], "RECEIVED_BY"), _edges(dbs["sfc-web"], "SENDS_TO")
    assert ("endpoint:socketio:/#chat:message", "component:src/Chat.vue") in rb
    assert ("component:src/Chat.vue", "endpoint:socketio:/#chat:send") in st
    assert ("endpoint:socketio:/#chat:message", "component:src/Panel.svelte") in rb
    assert ("component:src/Panel.svelte", "endpoint:socketio:/#chat:send") in st


def test_kotlin_receive_wrapper(dbs):
    ids = _nodes(dbs["kt-wrap"])
    assert "endpoint:socketio:/#chat:message" in ids
    assert "endpoint:socketio:/#x" not in ids
    rb = _edges(dbs["kt-wrap"], "RECEIVED_BY")
    assert ("endpoint:socketio:/#chat:message", "method:chat.Wrap.start") in rb


def test_swift_receive_wrapper(dbs):
    ids = _nodes(dbs["swift-wrap"])
    assert "endpoint:socketio:/#chat:message" in ids
    assert "endpoint:socketio:/#x" not in ids


def test_dart_receive_wrapper(dbs, tmp_path):
    _require_dart()
    db = tmp_path / "dart-wrap.db"
    index_project(FX / "dart-wrap", db, "dart-wrap")
    ids = _nodes(db)
    assert "endpoint:socketio:/#chat:message" in ids
    assert "endpoint:socketio:/#x" not in ids


def test_dart_ws_servers(dbs):
    routes = _nodes(dbs["dart-ws"], "route")
    assert "route:WS /chat" in routes
    assert routes["route:WS /chat"]["framework"] == "shelf_web_socket"
    assert "route:WS /live" in routes
    assert routes["route:WS /live"]["framework"] == "dart:io"


def test_inrepo_python_ws_link(dbs):
    mr = _edges(dbs["inrepo-py"], "MATCHES_ROUTE")
    assert any(a.startswith("http:WS") and b == "route:WS /live" for a, b in mr)


def test_inrepo_kotlin_ws_link(dbs):
    mr = _edges(dbs["inrepo-kt"], "MATCHES_ROUTE")
    assert any(a.startswith("http:WS") and b == "route:WS /chat" for a, b in mr)


def test_inrepo_swift_ws_link(dbs):
    mr = _edges(dbs["inrepo-swift"], "MATCHES_ROUTE")
    assert any(a.startswith("http:WS") and b == "route:WS /echo" for a, b in mr)


def test_inrepo_rust_ws_link(dbs):
    mr = _edges(dbs["inrepo-rust"], "MATCHES_ROUTE")
    assert any(a.startswith("http:WS") and b == "route:WS /ws" for a, b in mr)


def test_noserver_router_and_map_set(dbs):
    routes = _nodes(dbs["router-ws"], "route")
    assert "route:WS /from-router" in routes
    mapped = _nodes(dbs["map-set-ws"], "route")
    assert "route:WS /from-map" in mapped


def test_signalr_phoenix_actioncable_webrtc(dbs):
    ids = _nodes(dbs["ws-client"])
    assert "endpoint:signalr:/chatHub#Receive" in ids
    assert "endpoint:signalr:/chatHub#Send" in ids
    assert "endpoint:phoenix:room:lobby#new_msg" in ids
    assert "endpoint:actioncable:ChatChannel" in ids
    assert "endpoint:ws:/live#ice" in ids
    assert "endpoint:signalr:/chatHub#ice" in ids
    st = _edges(dbs["ws-client"], "SENDS_TO")
    assert ("function:src/live.ts#webrtc", "endpoint:ws:/live#ice") in st
    assert ("function:src/live.ts#connectLive", "endpoint:ws:/live#ice") not in st


def test_negative_dispatch_and_sse(dbs):
    ids = _nodes(dbs["neg-ws"])
    assert "endpoint:ws:/neg#join" not in ids
    assert "endpoint:ws:/neg#admin" not in ids
    assert not any(i.startswith("endpoint:sse:") and i.endswith("#message") for i in ids)
    assert "endpoint:sse:/events#tick" not in ids
