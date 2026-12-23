"""Realtime follow-ups after #32 (#147): message names inside a connection, more clients and servers,
and extraction gaps (SFC Socket.IO is handled by realtime_events once component nodes count as the file).

  ws messages   endpoint:ws:<path>#<type> from `switch (msg.type)` / `if (data.type === 'x')` and
                `ws.send(JSON.stringify({ type: 'x' }))` (dispatch key `type`, also `event` when that is the field)
  sse events    endpoint:sse:<path>#<event> from `event: x`, ServerSentEvent(event=), EventSourceResponse dicts,
                Hono `writeSSE({ event })`, and `es.addEventListener('x', ..)`
  clients       Python `websockets.connect` / aiohttp `ws_connect`; Rust `connect_async` / `tungstenite::connect`
  servers       Java netty-socketio; Dart `shelf_web_socket` / `WebSocketTransformer`
  other         SignalR, Phoenix channels, Action Cable; WebRTC signalling types on those transports
"""
from __future__ import annotations

import os
import re
from collections import defaultdict

from .brokers import JS_EXT, Scan as BrokerScan, _args, _key, _strlit
from .core.model import EXACT, HEURISTIC, RESOLVED
from .protocols import protocol_receive, protocol_send

SKIP_DIRS = {"node_modules", ".git", "dist", "build", "target", "out", "coverage", ".venv", "venv",
             "__pycache__", ".svelte-kit", ".next", ".nuxt", ".output", "Pods", "vendor"}
JS_ALL = JS_EXT + (".jsx", ".vue", ".svelte")
CODE_EXT = JS_ALL + (".py", ".rs", ".java", ".kt", ".kts", ".swift", ".dart")
TYPE_FIELD = r"(?:type|event|kind|op)"
WS_HINT = re.compile(r"WebSocket|websockets|ws_connect|tungstenite|connect_async|onmessage|handleUpgrade|"
                     r"webSocket|WebSocketTransformer|shelf_web_socket")
SSE_HINT = re.compile(r"EventSource|event-stream|writeSSE|ServerSentEvent|EventSourceResponse|addEventListener")
SIG_HINT = re.compile(r"HubConnectionBuilder|signalR|@microsoft/signalr|phoenix|Socket\.channel|actioncable|"
                      r"ActionCable|subscriptions\.create|RTCPeerConnection|netty-socketio|SocketIOServer|"
                      r"shelf_web_socket|WebSocketTransformer|websockets\.connect|ws_connect|connect_async|"
                      r"tungstenite")


class _Root:
    def __init__(self, root):
        self.root = root


def _norm_path(p: str | None) -> str:
    if not p:
        return "/"
    p = p.split("?", 1)[0]
    if "://" in p:
        rest = p.split("://", 1)[1]
        p = rest[rest.find("/"):] if "/" in rest else "/"
    if not p.startswith("/"):
        p = "/" + p
    return p.rstrip("/") or "/"


def _url_path(url: str | None) -> str:
    return _norm_path(url)


class Follow(BrokerScan):
    def __init__(self, project, b, sock=None):
        super().__init__(project, b, sock)
        self.files_on_disk = None

    def disk_files(self):
        if self.files_on_disk is None:
            out = set(self.s.files)
            root = self.root
            for dp, dn, fn in os.walk(root):
                dn[:] = [d for d in dn if d not in SKIP_DIRS and not d.startswith(".")]
                for name in fn:
                    rel = os.path.relpath(os.path.join(dp, name), root).replace(os.sep, "/")
                    if rel.endswith(CODE_EXT):
                        out.add(rel)
            self.files_on_disk = out
        return self.files_on_disk

    def run(self) -> dict:
        self.python_ws_clients()
        self.rust_ws_clients()
        self.dart_ws_servers()
        self.netty_socketio()
        self.signalr()
        self.phoenix()
        self.action_cable()
        self.ws_messages()
        self.sse_events()
        self.webrtc_signalling()
        from .realtime_ws import WS
        WS(_Root(self.root), self.b, self.s).link()
        out = {k: v for k, v in self.st.items() if v}
        if out and self.samples:
            out["samples"] = dict(self.samples)
        return out

    # ------------------------------------------------------------ HTTP WS clients
    def add_ws_client(self, fn, f, line, url, client, lang, conf=EXACT):
        from .plugins.ts.plugin import normalize_client_url, ws_url
        if not url or not fn:
            return None
        raw = url if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", url) or url.startswith("{") else url
        path, info = normalize_client_url(ws_url(raw) if raw.startswith(("ws", "wss", "{")) or "://" in raw else raw)
        origin = info.get("origin")
        if origin and "://" in origin:
            okind = "other"
        elif origin:
            okind = "unknown"
        else:
            okind = "same-origin" if path.startswith("/") else "unknown"
        key = f"WS {path}" if okind in ("same-origin", "api", "unknown", "env") else f"WS {origin or ''}{path}"
        nid = self.b.add_node("http", key, key, fqn=key, lang=lang,
                              attrs={"method": "WS", "path": path, "client": client, "origin": origin, "origin_kind": okind})
        self.b.add_edge(fn, nid, "HTTP_CALLS", file=f, line=line, confidence=conf, client=client, url=url)
        self.st["ws_clients"] += 1
        return nid

    def python_ws_clients(self):
        rx = re.compile(r"\b(?:websockets\s*\.\s*(?:asyncio\s*\.\s*)?(?:client\s*\.\s*)?connect|"
                        r"(?<![.\w])connect|[\w.]+\s*\.\s*ws_connect)\s*\(")
        for f in sorted(self.disk_files()):
            if not f.endswith(".py"):
                continue
            src = self.s.text(f)
            if "websockets" not in src and "ws_connect" not in src and "aiohttp" not in src:
                continue
            imported_connect = bool(re.search(r"from\s+websockets[\w.]*\s+import\s+[^\n]*\bconnect\b", src))
            imported_ws = "websockets" in src or "aiohttp" in src
            if not imported_ws:
                continue
            for m in rx.finditer(src):
                if self.s.masked(f, m.start()):
                    continue
                call = m.group(0)
                if call.lstrip().startswith("connect") and not call.startswith("websockets") and not imported_connect:
                    continue
                if "ws_connect" in call and "aiohttp" not in src and "ws_connect" not in src:
                    continue
                a = _args(src, m.end() - 1)
                if not a:
                    continue
                url, conf = self.value(f, m.start(), a[0])
                if url is None:
                    lit = _strlit(a[0])
                    url, conf = (lit, EXACT) if lit else (None, None)
                if not url:
                    self.miss("ws_client_url_unresolved", f"{f}:{self.s.line_of(f, m.start())}")
                    continue
                fn = self.fn_at(f, m.start())
                if fn is None or self.is_test(f, fn):
                    continue
                lib = "aiohttp" if "ws_connect" in call else "websockets"
                self.add_ws_client(fn, f, self.s.line_of(f, m.start()), url, lib, "py",
                                   EXACT if conf in (EXACT, RESOLVED, None) else HEURISTIC)

    def rust_ws_clients(self):
        rx = re.compile(r"\b(?:tokio_tungstenite\s*::\s*)?connect_async\s*\(|\btungstenite\s*::\s*connect\s*\(|"
                        r"(?<![:\w])connect\s*\(")
        for f in sorted(self.disk_files()):
            if not f.endswith(".rs"):
                continue
            src = self.s.text(f)
            if "tungstenite" not in src and "connect_async" not in src:
                continue
            imported_connect = bool(re.search(r"\buse\s+tungstenite\s*::\s*(?:connect|\{[^}]*\bconnect\b)", src))
            for m in rx.finditer(src):
                if self.s.masked(f, m.start()):
                    continue
                call = m.group(0)
                if call.lstrip().startswith("connect(") and "tungstenite" not in call and not imported_connect:
                    continue
                if "connect_async" not in call and "tungstenite" not in src:
                    continue
                a = _args(src, m.end() - 1)
                if not a:
                    continue
                expr = a[0].strip()
                expr = re.sub(r"\.as_str\(\)\s*$", "", expr)
                url, conf = self.value(f, m.start(), expr)
                if url is None:
                    um = re.search(r'Url\s*::\s*parse\s*\(\s*("(?:[^"\\]|\\.)*")', expr)
                    if um:
                        url, conf = self.value(f, m.start(), um.group(1))
                if not url:
                    self.miss("ws_client_url_unresolved", f"{f}:{self.s.line_of(f, m.start())}")
                    continue
                fn = self.fn_at(f, m.start())
                if fn is None or self.is_test(f, fn):
                    continue
                lib = "tokio-tungstenite" if "connect_async" in m.group(0) else "tungstenite"
                self.add_ws_client(fn, f, self.s.line_of(f, m.start()), url, lib, "rs",
                                   EXACT if conf in (EXACT, RESOLVED, None) else HEURISTIC)

    # ------------------------------------------------------------ extra servers
    def _route_ws(self, f, pos, path, handler, framework, lang, conf=EXACT):
        from .realtime_ws import WS
        return WS(_Root(self.root), self.b, self.s).route(f, pos, "WS", path, handler, conf, framework, lang=lang)

    def dart_ws_servers(self):
        for f in sorted(self.disk_files()):
            if not f.endswith(".dart"):
                continue
            src = self.s.text(f)
            if "webSocketHandler" not in src and "WebSocketTransformer" not in src and "shelf_web_socket" not in src:
                continue
            # shelf: router.get('/ws', webSocketHandler(h)) / ..get('/chat', webSocketHandler(...))
            for m in re.finditer(r"""\.\s*(?:get|add|mount)\s*\(\s*['"](/[^'"]+)['"]\s*,\s*webSocketHandler\s*\(""", src):
                if self.s.masked(f, m.start()):
                    continue
                a = _args(src, src.index("(", m.end() - 1))
                h = a[0].strip() if a else ""
                handler = self.handler(f, m.start(), h) if h else self.fn_at(f, m.start())
                self._route_ws(f, m.start(), m.group(1), handler, "shelf_web_socket", "dart")
                self.st["ws_servers"] += 1
            # dart:io HttpServer + WebSocketTransformer.upgrade
            if "WebSocketTransformer" in src:
                path = "/"
                pm = re.search(r"""(?:requestedUri|uri)\s*\.\s*path\s*==\s*['"](/[^'"]+)['"]""", src)
                if pm:
                    path = pm.group(1)
                um = re.search(r"WebSocketTransformer\s*\.\s*upgrade\s*\(", src)
                if um and not self.s.masked(f, um.start()):
                    handler = self.fn_at(f, um.start())
                    self._route_ws(f, um.start(), path, handler, "dart:io", "dart",
                                   EXACT if pm else HEURISTIC)
                    self.st["ws_servers"] += 1

    def netty_socketio(self):
        life = {"connect", "disconnect", "connection"}
        for f in sorted(self.disk_files()):
            if not f.endswith(".java"):
                continue
            src = self.s.text(f)
            if "socketio" not in src.lower() and "SocketIOServer" not in src and "addEventListener" not in src:
                continue
            if "SocketIOServer" not in src and "com.corundumstudio.socketio" not in src:
                continue
            ns = "/"
            nm = re.search(r'\.\s*addNamespace\s*\(\s*"(/[^"]*)"', src)
            if nm:
                ns = nm.group(1)
            for m in re.finditer(r'\.\s*addEventListener\s*\(\s*"([^"]+)"\s*,', src):
                if self.s.masked(f, m.start()):
                    continue
                ev = m.group(1)
                if ev in life:
                    continue
                a = _args(src, src.index("(", m.start() + m.group(0).index("addEventListener")))
                h = a[1].strip() if a and len(a) > 1 else ""
                hid = self.handler(f, m.start(), h.split(",")[0] if h else "")
                if hid is None or self.is_test(f, hid):
                    continue
                protocol_receive(self.b, "socketio", f"{ns}#{ev}", hid, f, self.s.line_of(f, m.start()), EXACT,
                                 guards=[], library="netty-socketio", process="server",
                                 node_attrs={"namespace": ns, "event": ev})
                self.st["socketio_receivers"] += 1
            for m in re.finditer(r'@OnEvent\s*\(\s*(?:value\s*=\s*)?"([^"]+)"\s*\)', src):
                ev = m.group(1)
                if ev in life:
                    continue
                hid = self.fn_at(f, m.start())
                if hid is None or self.is_test(f, hid):
                    continue
                protocol_receive(self.b, "socketio", f"{ns}#{ev}", hid, f, self.s.line_of(f, m.start()), EXACT,
                                 guards=[], library="netty-socketio", process="server",
                                 node_attrs={"namespace": ns, "event": ev})
                self.st["socketio_receivers"] += 1
            for m in re.finditer(r'\.\s*getBroadcastOperations\s*\(\s*\)\s*\.\s*sendEvent\s*\(\s*"([^"]+)"', src):
                fn = self.fn_at(f, m.start())
                if fn is None:
                    continue
                protocol_send(self.b, "socketio", f"{ns}#{m.group(1)}", fn, f, self.s.line_of(f, m.start()), EXACT,
                              role="emit", library="netty-socketio", process="server",
                              node_attrs={"namespace": ns, "event": m.group(1)})
                self.st["socketio_sends"] += 1

    # ------------------------------------------------------------ SignalR / Phoenix / Action Cable
    def _js_files(self):
        for f in sorted(self.disk_files()):
            if f.endswith(JS_ALL) and not f.endswith(".d.ts"):
                yield f, self.s.text(f)

    def signalr(self):
        for f, src in self._js_files():
            if "HubConnectionBuilder" not in src and "signalR" not in src and "@microsoft/signalr" not in src:
                continue
            hubs = {}
            for m in re.finditer(r"(?:const|let|var)\s+(\w+)\s*=\s*(?:await\s+)?(?:new\s+)?(?:signalR\s*\.\s*)?"
                                 r"HubConnectionBuilder\s*\(\s*\)([\s\S]{0,400}?)\.\s*build\s*\(", src):
                chain = m.group(2)
                um = re.search(r"\.\s*withUrl\s*\(\s*([^)]+)\)", chain)
                url, _c = self.value(f, m.start(), um.group(1)) if um else (None, None)
                hubs[m.group(1)] = _url_path(url) if url else "/hub"
            if not hubs and "HubConnectionBuilder" in src:
                hubs["connection"] = "/hub"
            for m in re.finditer(r"\b(\w+)\s*\.\s*(on|invoke|send)\s*\(", src):
                obj, meth = m.group(1), m.group(2)
                if obj not in hubs and obj not in ("connection", "hub", "hubConnection"):
                    continue
                hub = hubs.get(obj, "/hub")
                a = _args(src, m.end() - 1)
                if not a:
                    continue
                name, conf = self.value(f, m.start(), a[0])
                if not name:
                    continue
                line = self.s.line_of(f, m.start())
                ep = f"{hub}#{name}"
                if meth == "on":
                    h = self.handler(f, m.start(), a[1] if len(a) > 1 else "")
                    if h and not self.is_test(f, h):
                        protocol_receive(self.b, "signalr", ep, h, f, line, conf or EXACT, library="signalr",
                                         process="client", node_attrs={"hub": hub, "event": name})
                        self.st["signalr_receivers"] += 1
                else:
                    fn = self.fn_at(f, m.start())
                    if fn and not self.is_test(f, fn):
                        protocol_send(self.b, "signalr", ep, fn, f, line, conf or EXACT,
                                      role="invoke" if meth == "invoke" else "send", library="signalr",
                                      process="client", node_attrs={"hub": hub, "event": name})
                        self.st["signalr_sends"] += 1
        # C#-style is out of scope; Java / Kotlin HubConnection if present
        for f in sorted(self.disk_files()):
            if not f.endswith((".java", ".kt")):
                continue
            src = self.s.text(f)
            if "HubConnectionBuilder" not in src:
                continue
            um = re.search(r'withUrl\s*\(\s*"([^"]+)"', src)
            hub = _url_path(um.group(1) if um else "/hub")
            for m in re.finditer(r'\.\s*(on|invoke|send)\s*\(\s*"([^"]+)"', src):
                meth, name = m.group(1), m.group(2)
                line = self.s.line_of(f, m.start())
                ep = f"{hub}#{name}"
                if meth == "on":
                    hid = self.fn_at(f, m.start())
                    if hid:
                        protocol_receive(self.b, "signalr", ep, hid, f, line, EXACT, library="signalr",
                                         process="client", node_attrs={"hub": hub, "event": name})
                        self.st["signalr_receivers"] += 1
                else:
                    fn = self.fn_at(f, m.start())
                    if fn:
                        protocol_send(self.b, "signalr", ep, fn, f, line, EXACT, role="invoke" if meth == "invoke" else "send",
                                      library="signalr", process="client", node_attrs={"hub": hub, "event": name})
                        self.st["signalr_sends"] += 1

    def phoenix(self):
        for f, src in self._js_files():
            if "channel(" not in src or ("phoenix" not in src.lower() and "Socket" not in src):
                continue
            chans = {}
            for m in re.finditer(r"(?:const|let|var)\s+(\w+)\s*=\s*[\w.]+\s*\.\s*channel\s*\(\s*([^,)]+)", src):
                topic, conf = self.value(f, m.start(), m.group(2))
                if topic:
                    chans[m.group(1)] = (topic, conf)
            for m in re.finditer(r"\b(\w+)\s*\.\s*(on|push)\s*\(", src):
                obj, meth = m.group(1), m.group(2)
                if obj not in chans:
                    continue
                topic, tconf = chans[obj]
                a = _args(src, m.end() - 1)
                if not a:
                    continue
                ev, econf = self.value(f, m.start(), a[0])
                if not ev:
                    continue
                line = self.s.line_of(f, m.start())
                ep = f"{topic}#{ev}"
                conf = HEURISTIC if HEURISTIC in (tconf, econf) else EXACT
                if meth == "on":
                    h = self.handler(f, m.start(), a[1] if len(a) > 1 else "")
                    if h and not self.is_test(f, h):
                        protocol_receive(self.b, "phoenix", ep, h, f, line, conf, library="phoenix",
                                         process="client", node_attrs={"topic": topic, "event": ev})
                        self.st["phoenix_receivers"] += 1
                else:
                    fn = self.fn_at(f, m.start())
                    if fn and not self.is_test(f, fn):
                        protocol_send(self.b, "phoenix", ep, fn, f, line, conf, role="push", library="phoenix",
                                      process="client", node_attrs={"topic": topic, "event": ev})
                        self.st["phoenix_sends"] += 1

    def action_cable(self):
        for f, src in self._js_files():
            if "subscriptions" not in src or ("actioncable" not in src.lower() and "ActionCable" not in src
                                              and "createConsumer" not in src):
                continue
            for m in re.finditer(r"subscriptions\s*\.\s*create\s*\(", src):
                if self.s.masked(f, m.start()):
                    continue
                a = _args(src, m.end() - 1)
                if not a:
                    continue
                first = a[0].strip()
                channel = None
                if first.startswith("{"):
                    cv = _key(first, "channel")
                    channel, _c = self.value(f, m.start(), cv) if cv else (None, None)
                else:
                    channel, _c = self.value(f, m.start(), first)
                if not channel:
                    self.miss("actioncable_channel_unresolved", f"{f}:{self.s.line_of(f, m.start())}")
                    continue
                line = self.s.line_of(f, m.start())
                body = a[1] if len(a) > 1 else ""
                hid = self.fn_at(f, m.start())
                if hid and not self.is_test(f, hid):
                    protocol_receive(self.b, "actioncable", channel, hid, f, line, EXACT, library="actioncable",
                                     process="client", node_attrs={"channel": channel})
                    self.st["actioncable_receivers"] += 1
                # received(data) { switch (data.type) } is handled as a receive of the channel
                if "perform" in body or True:
                    fn = hid
                    if fn and re.search(r"\.\s*perform\s*\(", src[m.start():m.start() + 800]):
                        for pm in re.finditer(r"\.\s*perform\s*\(\s*([^,)]+)", src[m.start():m.start() + 1200]):
                            act, _c = self.value(f, m.start(), pm.group(1))
                            if act:
                                protocol_send(self.b, "actioncable", f"{channel}#{act}", fn, f, line, EXACT,
                                              role="perform", library="actioncable", process="client",
                                              node_attrs={"channel": channel, "event": act})
                                self.st["actioncable_sends"] += 1

    # ------------------------------------------------------------ message names
    def _ws_bindings(self):
        """function / file -> (path, process) for WS handlers and clients."""
        bind = {}
        handlers = defaultdict(list)
        for e in self.b.edges.values():
            if e.kind == "ROUTES_TO":
                handlers[e.src].append(e.dst)
            if e.kind == "HTTP_CALLS":
                n = self.b.nodes.get(e.dst)
                if n and n.kind == "http" and (n.attrs or {}).get("method") == "WS":
                    bind[e.src] = (_norm_path((n.attrs or {}).get("path")), "client")
        for n in self.b.nodes.values():
            if n.kind != "route" or (n.attrs or {}).get("method") != "WS":
                continue
            path = "/{path}" if n.attrs.get("any_path") else _norm_path(n.attrs.get("uri"))
            for h in handlers.get(n.id, ()):
                bind[h] = (path, "server")
            if n.file:
                bind.setdefault(("file", n.file), (path, "server"))
        return bind

    def _path_for(self, bind, f, pos, process_hint=None):
        fn = self.fn_at(f, pos)
        if fn and fn in bind:
            return bind[fn]
        if ("file", f) in bind:
            return bind[("file", f)]
        # client file: any WS call in the same function
        if fn:
            for e in self.b.edges.values():
                if e.src == fn and e.kind == "HTTP_CALLS":
                    n = self.b.nodes.get(e.dst)
                    if n and (n.attrs or {}).get("method") == "WS":
                        return _norm_path(n.attrs.get("path")), "client"
        return None, process_hint

    def _switch_on_type(self, text, pos):
        """The `case` at `pos` belongs to a `switch` whose discriminant reads `type` / `event` / `kind` / `op`."""
        inner = None
        for m in re.finditer(r"\bswitch\s*\(", text[:pos]):
            a = _args(text, m.end() - 1)
            body = text.find("{", m.end() + (len(a[0]) if a else 0))
            if body < 0 or body > pos:
                continue
            depth = 0
            for k in range(body, pos):
                depth += {"{": 1, "}": -1}.get(text[k], 0)
            if depth > 0:
                inner = a[0] if a else ""
        if not inner:
            return False
        return bool(re.search(rf"(?:\.\s*{TYPE_FIELD}\b)|(?:\[\s*['\"]{TYPE_FIELD}['\"]\s*\])|"
                              rf"(?:\.\s*get\s*\(\s*['\"]{TYPE_FIELD}['\"])", inner))

    def _types_in(self, text):
        found = []
        for m in re.finditer(rf"""(?:\.\s*{TYPE_FIELD}\s*===?\s*['"]([^'"]+)['"])|"""
                             rf"""(?:['"]([^'"]+)['"]\s*===?\s*[\w$.]*\.\s*{TYPE_FIELD})|"""
                             rf"""(?:\[\s*['"]{TYPE_FIELD}['"]\s*\]\s*===?\s*['"]([^'"]+)['"])|"""
                             rf"""(?:\.\s*get\s*\(\s*['"]{TYPE_FIELD}['"]\s*\)\s*===?\s*['"]([^'"]+)['"])""", text):
            v = next(g for g in m.groups() if g)
            found.append((v, m.start()))
        for m in re.finditer(r"""case\s+['"]([^'"]+)['"]\s*:""", text):
            if self._switch_on_type(text, m.start()):
                found.append((m.group(1), m.start()))
        return found

    def _sent_types(self, text):
        found = []
        for m in re.finditer(rf"""(?:send|sendText|send_str)\s*\(\s*(?:JSON\.stringify\s*\(\s*)?\{{[\s\S]{{0,200}}?"""
                             rf"""['"]?{TYPE_FIELD}['"]?\s*:\s*['"]([^'"]+)['"]""", text):
            found.append((m.group(1), m.start()))
        for m in re.finditer(rf"""(?:json\.dumps|JSON\.stringify)\s*\(\s*\{{[\s\S]{{0,200}}?"""
                             rf"""['"]{TYPE_FIELD}['"]\s*:\s*['"]([^'"]+)['"]""", text):
            found.append((m.group(1), m.start()))
        return found

    def ws_messages(self):
        bind = self._ws_bindings()
        for f in sorted(self.disk_files()):
            if not f.endswith(CODE_EXT):
                continue
            src = self.s.text(f)
            if not WS_HINT.search(src) and "onmessage" not in src and ".send(" not in src:
                continue
            # receivers: type dispatch in a connection / onmessage handler
            if re.search(r"onmessage|on\s*\(\s*['\"]message['\"]|addEventListener\s*\(\s*['\"]message['\"]|"
                         r"async for |receive_text|recv\(|WebSocket", src):
                for typ, pos in self._types_in(src):
                    if self.s.masked(f, pos):
                        continue
                    path, proc = self._path_for(bind, f, pos)
                    if not path:
                        continue
                    hid = self.fn_at(f, pos)
                    if hid is None or self.is_test(f, hid):
                        continue
                    protocol_receive(self.b, "ws", f"{path}#{typ}", hid, f, self.s.line_of(f, pos), EXACT,
                                     library="websocket", process=proc or "server",
                                     node_attrs={"path": path, "event": typ, "dispatch": "type"})
                    self.st["ws_message_receivers"] += 1
            for typ, pos in self._sent_types(src):
                if self.s.masked(f, pos):
                    continue
                path, proc = self._path_for(bind, f, pos)
                if not path:
                    continue
                fn = self.fn_at(f, pos)
                if fn is None or self.is_test(f, fn):
                    continue
                protocol_send(self.b, "ws", f"{path}#{typ}", fn, f, self.s.line_of(f, pos), EXACT,
                              role="send", library="websocket", process=proc or "client",
                              node_attrs={"path": path, "event": typ, "dispatch": "type"})
                self.st["ws_message_sends"] += 1

    def _sse_bindings(self):
        bind = {}
        handlers = defaultdict(list)
        for e in self.b.edges.values():
            if e.kind == "ROUTES_TO":
                handlers[e.src].append(e.dst)
            if e.kind in ("HTTP_CALLS", "TEST_HTTP"):
                n = self.b.nodes.get(e.dst)
                if n and n.kind == "http" and (n.attrs or {}).get("stream") == "sse":
                    bind[e.src] = (_norm_path((n.attrs or {}).get("path")), "client")
        for n in self.b.nodes.values():
            if n.kind != "route" or (n.attrs or {}).get("stream") != "sse":
                continue
            path = _norm_path(n.attrs.get("uri"))
            for h in handlers.get(n.id, ()):
                bind[h] = (path, "server")
            if n.file:
                bind.setdefault(("file", n.file), (path, "server"))
        return bind

    def sse_events(self):
        bind = self._sse_bindings()
        for f in sorted(self.disk_files()):
            if not f.endswith(CODE_EXT):
                continue
            src = self.s.text(f)
            if not SSE_HINT.search(src):
                continue
            # server event names
            events = []
            for m in re.finditer(r"""(?:write|send)\s*\(\s*[`'"]event:\s*([A-Za-z0-9_.:-]+)""", src):
                events.append((m.group(1), m.start(), "server"))
            for m in re.finditer(r"""event:\s*([A-Za-z0-9_.:-]+)\\n""", src):
                events.append((m.group(1), m.start(), "server"))
            for m in re.finditer(r"""ServerSentEvent\s*\([^)]*?\bevent\s*=\s*['"]([^'"]+)['"]""", src):
                events.append((m.group(1), m.start(), "server"))
            for m in re.finditer(r"""(?:yield|return)\s+(?:\{[^}]*?['"]event['"]\s*:\s*['"]([^'"]+)['"])""", src):
                events.append((m.group(1), m.start(), "server"))
            for m in re.finditer(r"""writeSSE\s*\(\s*\{[^}]*?\bevent\s*:\s*['"]([^'"]+)['"]""", src):
                events.append((m.group(1), m.start(), "server"))
            for ev, pos, _side in events:
                if self.s.masked(f, pos):
                    continue
                path, proc = self._path_for(bind, f, pos, "server")
                if not path:
                    # fall back to any sse route in this file
                    path, proc = bind.get(("file", f), (None, "server"))
                if not path:
                    continue
                fn = self.fn_at(f, pos)
                if fn is None or self.is_test(f, fn):
                    continue
                protocol_send(self.b, "sse", f"{path}#{ev}", fn, f, self.s.line_of(f, pos), EXACT,
                              role="publish", library="sse", process="server",
                              node_attrs={"path": path, "event": ev})
                self.st["sse_event_sends"] += 1
            for m in re.finditer(r"""\.\s*addEventListener\s*\(\s*['"]([^'"]+)['"]""", src):
                ev = m.group(1)
                if ev in ("message", "open", "error"):
                    continue
                if "EventSource" not in src and "eventsource" not in src.lower() and "fetchEventSource" not in src:
                    continue
                path, proc = self._path_for(bind, f, m.start(), "client")
                if not path:
                    continue
                hid = self.fn_at(f, m.start())
                if hid is None or self.is_test(f, hid):
                    continue
                protocol_receive(self.b, "sse", f"{path}#{ev}", hid, f, self.s.line_of(f, m.start()), EXACT,
                                 library="eventsource", process="client",
                                 node_attrs={"path": path, "event": ev})
                self.st["sse_event_receivers"] += 1

    def webrtc_signalling(self):
        """WebRTC offer / answer / ice sent over an already-extracted realtime transport."""
        kinds = ("offer", "answer", "candidate", "ice", "ice-candidate")
        send_rx = re.compile(
            r"""(?:send|invoke|emit|push)\s*\(\s*(?:JSON\.stringify\s*\(\s*)?"""
            r"""(?:['"](""" + "|".join(kinds) + r""")['"]|\{[\s\S]{0,160}?['"]?(?:type|event|kind|op)['"]?\s*:\s*['"]("""
            + "|".join(kinds) + r""")['"])""")
        for f in sorted(self.disk_files()):
            src = self.s.text(f)
            if "RTCPeerConnection" not in src and "createOffer" not in src:
                continue
            transports = []
            for e in self.b.edges.values():
                if e.file != f:
                    continue
                if e.kind == "HTTP_CALLS":
                    n = self.b.nodes.get(e.dst)
                    if n and (n.attrs or {}).get("method") == "WS":
                        transports.append(("ws", _norm_path(n.attrs.get("path")), e.src, "client"))
                elif e.kind == "SENDS_TO":
                    n = self.b.nodes.get(e.dst)
                    proto = (n.attrs or {}).get("protocol") if n else None
                    if proto in ("signalr", "phoenix", "actioncable", "socketio"):
                        transports.append((proto, n.attrs.get("pattern") or n.name, e.src, e.attrs.get("process") or "client"))
            if not transports:
                continue
            for m in send_rx.finditer(src):
                if self.s.masked(f, m.start()):
                    continue
                k = m.group(1) or m.group(2)
                fn = self.fn_at(f, m.start())
                if not k or fn is None or self.is_test(f, fn):
                    continue
                proto, base, _src, proc = transports[0]
                if proto == "ws":
                    name = f"{base}#{k}"
                    attrs = {"path": base, "event": k, "webrtc": True}
                elif proto == "actioncable":
                    name = f"{base}#{k}"
                    attrs = {"channel": base, "event": k, "webrtc": True}
                else:
                    hub = (base or "").split("#", 1)[0]
                    name = f"{hub}#{k}"
                    attrs = {"event": k, "webrtc": True}
                eid = f"endpoint:{proto}:{name}"
                if any(e.src == fn and e.dst == eid and e.kind == "SENDS_TO" for e in self.b.edges.values()):
                    continue
                protocol_send(self.b, proto, name, fn, f, self.s.line_of(f, m.start()), HEURISTIC,
                              role="send", library="webrtc", process=proc, node_attrs=attrs)
                self.st["webrtc_signals"] += 1


def apply(project, builder, sock=None) -> dict:
    """Message names, extra clients / servers, SignalR / Phoenix / Action Cable (#147)."""
    return Follow(project, builder, sock).run()
