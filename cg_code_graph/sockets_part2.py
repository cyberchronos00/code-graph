"""Sockets part 2 (#129): extra libraries, QUIC ALPNs, game netcode, WebRTC data channels, custom framing,
NSBonjourServices, config-declared server ports, and `env:<KEY>` matching across `cg link`.

Called from `sockets.Scan.run` after the part-1 language passes. Same endpoint model:
`endpoint:<protocol>:<name>` with SENDS_TO / RECEIVED_BY.
"""
from __future__ import annotations

import os
import plistlib
import re
from collections import defaultdict
from pathlib import Path

from .core.model import HEURISTIC, RESOLVED
from .presets import skip_dirs
from .process_runs import _args_text
from .sockets import EXTS, INT, _lit, _strip, parse_addr, split_args

JS_EXT = (".ts", ".tsx", ".js", ".mjs", ".cjs", ".mts", ".cts", ".jsx")
C_EXT = (".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".c++")
CODE_EXT = tuple(EXTS)
INI_EXT = (".ini", ".conf", ".cfg")
STUN_RX = re.compile(r"^(stuns?|turns?):(?:/*)?([^:/?\s]+)(?::(\d+))?", re.I)
ALPN_RX = re.compile(
    r"""(?:alpn_protocols|alpn|NextProtos|application_protocols)\s*[=:]\s*(?:\[\]\w+)?\s*(?:\[|\{)?\s*"""
    r"""(?:b)?['"]([^'"]+)['"]""",
    re.I,
)
FRAME_KEYS = ("type", "kind", "op", "msg_type", "msgType")


def load_socket_config(root: Path) -> dict:
    """Port / bind values from `redis.conf`, `.ini` and `.conf` files. Never reads `.env`."""
    ports, binds, servers = {}, {}, []
    skip = skip_dirs("common")
    try:
        walker = os.walk(root)
    except OSError:
        return {"ports": {}, "binds": {}, "servers": [], "unique_port": None}
    for dp, dns, fns in walker:
        dns[:] = [d for d in dns if d not in skip and not d.startswith(".")]
        for fn in fns:
            low = fn.lower()
            if not (low == "redis.conf" or low.endswith(INI_EXT)):
                continue
            path = Path(dp) / fn
            rel = path.relative_to(root).as_posix()
            try:
                text = path.read_text(encoding="utf-8", errors="replace")[:200000]
            except OSError:
                continue
            file_port, file_bind = None, None
            for i, raw in enumerate(text.splitlines(), 1):
                line = raw.split("#", 1)[0].split(";", 1)[0].strip()
                if not line:
                    continue
                m = re.match(r"^(?:port|listen|listen_port|server_port|bind_port)\s*[=:]?\s*(\d{1,5})\s*$", line, re.I)
                if not m:
                    m = re.match(r"^(?:port|listen|listen_port|server_port)\s*=\s*(\d{1,5})\s*$", line, re.I)
                if m:
                    p = int(m.group(1))
                    if 0 < p < 65536:
                        key = line.split("=")[0].split()[0].strip()
                        ports.setdefault(key, p)
                        ports.setdefault("port", p)
                        file_port = p
                    continue
                bm = re.match(r"^bind\s*[=:]?\s*(\S+)", line, re.I)
                if bm:
                    host = bm.group(1).strip("'\"")
                    binds[rel] = host
                    file_bind = host
            if file_port and (low == "redis.conf" or "listen" in text.lower() or "bind" in text.lower()
                              or low.endswith(".conf")):
                servers.append({"file": rel, "port": file_port, "bind": file_bind, "line": 1,
                                "kind": "redis" if low == "redis.conf" else "config"})
    uniq = {s["port"] for s in servers} | set(ports.values())
    return {"ports": ports, "binds": binds, "servers": servers,
            "unique_port": next(iter(uniq)) if len(uniq) == 1 else None}


def env_matches_db(db) -> int:
    """`cg link`: `endpoint:tcp|udp:env:KEY` matches a numbered port whose `port_envs` lists KEY."""
    import json
    from .core.model import CONFIDENCE_RANK
    rows = list(db.execute(
        "SELECT id, json_extract(attrs,'$.protocol'), name, attrs FROM nodes WHERE kind='endpoint' "
        "AND json_extract(attrs,'$.protocol') IN ('tcp','udp')"))
    if not rows:
        return 0
    by_key = defaultdict(list)
    numbered = []
    for nid, proto, name, attrs in rows:
        a = json.loads(attrs or "{}")
        if str(name).startswith("env:"):
            by_key[(proto, name[4:])].append(nid)
        for env in a.get("port_envs") or []:
            numbered.append((proto, env, nid, name))
        if a.get("port_env"):
            numbered.append((proto, a["port_env"], nid, name))
    senders = {r[0] for r in db.execute(
        "SELECT DISTINCT dst FROM edges WHERE kind='SENDS_TO' OR (kind='TEST_CALLS' AND "
        "json_extract(attrs,'$.orig')='SENDS_TO')")}
    receivers = {r[0] for r in db.execute("SELECT DISTINCT src FROM edges WHERE kind='RECEIVED_BY'")}
    existing = {(r[0], r[1]) for r in db.execute("SELECT src, dst FROM edges WHERE kind='MATCHES_ENDPOINT'")}
    loc = {}
    for src, f, ln in db.execute("SELECT src, file, line FROM edges WHERE kind='RECEIVED_BY' ORDER BY rowid"):
        loc.setdefault(src, (f, ln))
    added = 0
    pending = []
    for proto, env, nid, name in numbered:
        for bare in by_key.get((proto, env), ()):
            if bare == nid:
                continue
            for s_, d_ in ((bare, nid), (nid, bare)):
                if s_ in senders and d_ in receivers and (s_, d_) not in existing:
                    existing.add((s_, d_))
                    pending.append((s_, d_, "MATCHES_ENDPOINT", *loc.get(d_, (None, None)), HEURISTIC,
                                    CONFIDENCE_RANK[HEURISTIC],
                                    json.dumps({"sender_name": s_.split(":", 2)[-1], "pattern": d_.split(":", 2)[-1],
                                                "via": f"env {env}"}), None))
                    added += 1
    if pending:
        db.executemany("INSERT INTO edges(src,dst,kind,file,line,confidence,conf_rank,attrs,gate) VALUES (?,?,?,?,?,?,?,?,?)",
                       pending)
        db.commit()
    return added


class Part2:
    def __init__(self, scan):
        self.s = scan
        self.b = scan.b
        self.root = scan.root
        self.st = scan.st

    def disk_files(self):
        out = set(self.s.files)
        skip = skip_dirs("common")
        for dp, dn, fn in os.walk(self.root):
            dn[:] = [d for d in dn if d not in skip and not d.startswith(".")]
            for name in fn:
                rel = os.path.relpath(os.path.join(dp, name), self.root).replace(os.sep, "/")
                if rel.endswith(CODE_EXT) or name == "Info.plist" or name.endswith("-Info.plist") \
                        or name.lower() == "redis.conf" or name.lower().endswith(INI_EXT):
                    out.add(rel)
        return out

    def ctx(self, file, pos):
        ext = "." + file.rsplit(".", 1)[-1] if "." in file else ""
        lang = EXTS.get(ext, "py")
        if file not in self.s.src:
            self.s.text(file)
        return self.s.ctx(file, lang, pos)

    def handler_or_file(self, file, pos, expr=None):
        h = self.s.handler(expr, file) if expr else None
        if h:
            return h
        c = self.ctx(file, pos)
        if c.get("fn"):
            return c["fn"]
        # PHP / JS files the language plugin did not turn into function nodes still need a handler.
        kind = "file"
        key = f"config:{file}" if not file.endswith(CODE_EXT) else file
        return self.b.add_node(kind, key, name=file, file=file, line=1)

    def recv(self, proto, name, handler, file, pos, api, conf=RESOLVED, **attrs):
        from .protocols import protocol_receive
        try:
            if file.endswith(CODE_EXT) and self.s.masked(file, pos):
                self.st["in_comment"] += 1
                return
        except Exception:
            pass
        if not handler or not name:
            self.st[f"{proto}_unresolved"] += 1
            return
        protocol_receive(self.b, proto, name, handler, file, self.s.line_of(file, pos) if file in self.s.lines else 1,
                         conf, library=api, **attrs)
        self.st[f"{proto}_receivers"] += 1

    def send(self, proto, name, file, pos, api, conf=RESOLVED, role="send", src=None, **attrs):
        from .protocols import protocol_send
        from .tests_index import is_test_node
        c = self.ctx(file, pos) if file.endswith(CODE_EXT) else {"fn": None}
        src = src or c.get("fn")
        if not src or not name:
            self.st[f"{proto}_unresolved"] += 1
            return
        n = self.b.nodes.get(src)
        protocol_send(self.b, proto, name, src, file, self.s.line_of(file, pos), conf,
                      test=bool(n and is_test_node(n)), role=role, library=api, **attrs)
        self.st[f"{proto}_senders"] += 1

    def emit_sock(self, proto, role, file, pos, addr, api, handler=None):
        c = self.ctx(file, pos)
        return self.s.emit(proto, role, file, pos, addr, api, c, handler)

    def resolve(self, expr, file, pos):
        return self.s.resolve(expr, self.ctx(file, pos))

    def port_host(self, args, file, pos, port_i=0, host_i=None):
        a = self.resolve(args[port_i], file, pos) if args and len(args) > port_i else {}
        if host_i is not None and len(args) > host_i:
            h = self.resolve(args[host_i], file, pos)
            if h.get("host") is not None:
                a["host"] = h["host"]
            elif _lit(_strip(args[host_i])):
                a["host"] = _lit(_strip(args[host_i]))
        return a

    def alpn_of(self, src: str) -> str | None:
        m = ALPN_RX.search(src)
        return m.group(1) if m else None

    def quic_name(self, alpn, port, env=None):
        tag = alpn or "*"
        if port is not None:
            return f"{tag}@{port}"
        if env:
            return f"{tag}@env:{env}"
        return None

    def run(self):
        self.config_servers()
        self.bonjour_plists()
        for file in sorted(self.disk_files()):
            if not file.endswith(CODE_EXT):
                continue
            src = self.s.text(file)
            if not src:
                continue
            try:
                self.scan_file(file, src)
            except (IndexError, KeyError, ValueError, TypeError, AttributeError) as e:
                self.s.miss("scan_errors", f"{file}: {type(e).__name__} {e}")
        self.framing()
        return self.st

    def scan_file(self, file, src):
        if file.endswith(".py"):
            self.py(file, src)
        elif file.endswith(JS_EXT):
            self.js(file, src)
        elif file.endswith(".rs"):
            self.rs(file, src)
        elif file.endswith((".java", ".kt", ".kts", ".scala")):
            self.jvm(file, src)
        elif file.endswith(C_EXT):
            self.c(file, src)
        elif file.endswith(".swift"):
            self.swift(file, src)
        elif file.endswith(".php"):
            self.php(file, src)
        elif file.endswith(".go"):
            self.go(file, src)
        self.webrtc(file, src)
        self.quic_generic(file, src)

    # ------------------------------------------------------------ config / bonjour
    def config_servers(self):
        idx = self.s.config_index()
        for srv in idx.get("servers") or []:
            f, port = srv["file"], srv["port"]
            hid = self.b.add_node("file", f"config:{f}", name=f, file=f, line=1, lang="config")
            host = srv.get("bind")
            from .protocols import protocol_receive
            nid = protocol_receive(self.b, "tcp", str(port), hid, f, srv.get("line") or 1, HEURISTIC,
                                   library=srv["kind"], bind_address=host, node_attrs={"port": port})
            n = self.b.nodes[nid]
            if host:
                n.attrs["bind_addresses"] = sorted(set(n.attrs.get("bind_addresses") or []) | {host})
                n.attrs["bind_address"] = host
            n.attrs["port"] = port
            self.st["tcp_listeners"] += 1
            self.st["config_servers"] += 1

    def bonjour_plists(self):
        from .udp_apps import norm_service
        skip = skip_dirs("common")
        for dp, dn, fn in os.walk(self.root):
            dn[:] = [d for d in dn if d not in skip and not d.startswith(".")]
            for name in fn:
                if name != "Info.plist" and not name.endswith("-Info.plist"):
                    continue
                path = Path(dp) / name
                rel = path.relative_to(self.root).as_posix()
                try:
                    with open(path, "rb") as fh:
                        data = plistlib.load(fh)
                except Exception:
                    continue
                if not isinstance(data, dict):
                    continue
                services = data.get("NSBonjourServices") or []
                if isinstance(services, str):
                    services = [services]
                hid = self.b.add_node("file", f"plist:{rel}", name=rel, file=rel, line=1, lang="plist")
                self.s.text(rel)
                for item in services:
                    t = norm_service(str(item))
                    if t:
                        self.send("mdns", t, rel, 0, "NSBonjourServices", role="browse", src=hid)
                        self.st["bonjour_plist"] += 1

    # ------------------------------------------------------------ Python
    def py(self, file, src):
        if "aioquic" not in src and "quic" not in src.lower():
            return
        alpn = self.alpn_of(src)
        for m in re.finditer(r"\b(?:serve|connect)\s*\(", src):
            args = split_args(_args_text(src, m.end() - 1))
            if not args:
                continue
            window = src[max(0, m.start() - 80):m.start()]
            if "aioquic" not in src and "quic" not in window.lower() and "Quic" not in src:
                continue
            if not re.search(r"aioquic|quic\.asyncio|QuicConfiguration", src):
                continue
            kw = {x.split("=", 1)[0].strip(): x.split("=", 1)[1] for x in args if re.match(r"\w+\s*=[^=]", x)}
            pos = [x for x in args if not re.match(r"\w+\s*=[^=]", x)]
            port_e = kw.get("port") or (pos[1] if len(pos) > 1 else None)
            host_e = kw.get("host") or (pos[0] if pos else None)
            if port_e is None:
                continue
            a = self.resolve(port_e, file, m.start())
            if host_e:
                h = self.resolve(host_e, file, m.start())
                if h.get("host"):
                    a["host"] = h["host"]
            name = self.quic_name(alpn or self.alpn_of(src[m.start():m.start() + 400]), a.get("port"), a.get("env"))
            if not name:
                continue
            role_listen = m.group(0).startswith("serve") or "serve(" in m.group(0)
            hid = self.handler_or_file(file, m.start(), kw.get("create_protocol") or (pos[2] if len(pos) > 2 else None))
            if role_listen:
                self.recv("quic", name, hid, file, m.start(), "aioquic.serve",
                          bind_address=a.get("host"), node_attrs={"alpn": alpn, "port": a.get("port")})
                if a.get("port"):
                    self.emit_sock("udp", "listen", file, m.start(), a, "aioquic.serve", hid)
            else:
                self.send("quic", name, file, m.start(), "aioquic.connect", role="connect",
                          host=a.get("host"), node_attrs={"alpn": alpn, "port": a.get("port")})
                if a.get("port"):
                    self.emit_sock("udp", "send", file, m.start(), a, "aioquic.connect")

    # ------------------------------------------------------------ JS / TS
    def js(self, file, src):
        if re.search(r"""['"]node-osc['"]""", src) or re.search(r"\bnew\s+Client\s*\(", src) and "osc" in src.lower():
            for m in re.finditer(r"\bnew\s+(?:osc\.)?Client\s*\(", src):
                args = split_args(_args_text(src, m.end() - 1))
                if len(args) >= 2:
                    a = self.port_host(args, file, m.start(), 1, 0)
                    self.emit_sock("udp", "send", file, m.start(), a, "node-osc Client")
            for m in re.finditer(r"\bnew\s+(?:osc\.)?Server\s*\(", src):
                args = split_args(_args_text(src, m.end() - 1))
                if args:
                    a = self.port_host(args, file, m.start(), 0, 1 if len(args) > 1 else None)
                    self.emit_sock("udp", "listen", file, m.start(), a, "node-osc Server")
        if re.search(r"""['"]coap['"]""", src) and "createServer" in src:
            self.js_coap_server(file, src)

    def js_coap_server(self, file, src):
        from .udp_apps import Apps
        apps = self.s.apps
        for m in re.finditer(r"\bcoap\.createServer\s*\(", src):
            args = split_args(_args_text(src, m.end() - 1))
            cb = next((a for a in args if not a.startswith("{")), None)
            hid = self.s.handler(cb, file) if cb else None
            body_fn = hid or self.handler_or_file(file, m.start())
            fn_src = src
            if hid and hid in self.b.nodes and self.b.nodes[hid].line:
                lo = self.s.off(file, self.b.nodes[hid].line)
                hi_line = self.b.nodes[hid].end_line or self.b.nodes[hid].line
                hi = self.s.off(file, hi_line + 1) if hi_line < len(self.s.lines.get(file, [0])) else len(src)
                fn_src = src[lo:hi]
            paths = set(re.findall(r"""(?:req\.url|url)\s*===?\s*['"]([^'"]+)['"]""", fn_src))
            paths |= set(re.findall(r"""['"](/[^'"]+)['"]\s*===?\s*(?:req\.)?url""", fn_src))
            if not paths:
                paths = {"/"}
            for p in paths:
                path = p.split("?", 1)[0]
                if not path.startswith("/"):
                    path = "/" + path
                if apps:
                    apps.recv("coap", path, body_fn, file, m.start(), self.ctx(file, m.start()), "coap.createServer")
                else:
                    self.recv("coap", path, body_fn, file, m.start(), "coap.createServer")
            # default CoAP UDP port when listen is implicit
            if "listen" not in src[m.start():m.start() + 200]:
                a = {"port": 5683, "host": "", "how": "literal", "default": True}
                self.emit_sock("udp", "listen", file, m.start(), a, "coap.createServer", body_fn)

    def webrtc(self, file, src):
        if "RTCPeerConnection" not in src and "createDataChannel" not in src and "iceServers" not in src:
            return
        for m in re.finditer(r"\bcreateDataChannel\s*\(", src):
            args = split_args(_args_text(src, m.end() - 1))
            label = _lit(_strip(args[0])) if args else None
            if label:
                self.send("webrtc-dc", label, file, m.start(), "createDataChannel", role="open")
        for m in re.finditer(r"\bondatachannel\b", src):
            window = src[m.start():m.start() + 500]
            labels = re.findall(r"""(?:\.label|channel\.label|ev\.channel\.label)\s*===?\s*['"]([^'"]+)['"]""", window)
            labels += re.findall(r"""['"]([^'"]+)['"]\s*===?\s*(?:\w+\.)?(?:channel\.)?label""", window)
            hid = self.handler_or_file(file, m.start())
            if labels:
                for lab in labels:
                    self.recv("webrtc-dc", lab, hid, file, m.start(), "ondatachannel")
            else:
                self.recv("webrtc-dc", "*", hid, file, m.start(), "ondatachannel", conf=HEURISTIC)
        for m in re.finditer(r"""['"]((?:stuns?|turns?):[^'"]+)['"]""", src, re.I):
            self.ice_server(file, m.start(), m.group(1), src)

    def ice_server(self, file, pos, url, src):
        mm = STUN_RX.match(url.strip())
        if not mm:
            return
        scheme, host, port = mm.group(1).lower(), mm.group(2), mm.group(3)
        proto = "stun" if scheme.startswith("stun") else "turn"
        default_port = "5349" if scheme.endswith("s") else "3478"
        target = f"{host}:{port or default_port}"
        nid = self.b.add_node("external", f"{proto}:{target}", f"{proto}:{target}", fqn=f"{proto}:{target}",
                              attrs={"protocol": proto, "target": target, "scheme": scheme, "host": host,
                                     "port": int(port or default_port), "library": "iceServers"})
        fn = self.handler_or_file(file, pos)
        self.b.add_edge(fn, nid, "CONNECTS_TO", file, self.s.line_of(file, pos) if file in self.s.lines else 1,
                        RESOLVED, via="iceServers", op="ice")
        window = src[max(0, pos - 200):pos + 200]
        um = re.search(r"""(?:username|credential)\s*:\s*(?:process\.env\.(\w+)|os\.environ(?:\.get)?\(\s*['"](\w+))""",
                       window)
        if um:
            key = um.group(1) or um.group(2)
            eid = self.b.add_node("env", key, key, attrs={"key": key})
            self.b.add_edge(nid, eid, "CREDENTIAL_FROM", file, self.s.line_of(file, pos) if file in self.s.lines else 1,
                            RESOLVED, secret_kind="password")
        self.st["ice_servers"] += 1

    # ------------------------------------------------------------ Rust
    def rs(self, file, src):
        alpn = self.alpn_of(src)
        if "quinn" in src or "Endpoint::server" in src or "Endpoint::client" in src:
            for m in re.finditer(r"\bEndpoint::(server|client)\s*\(", src):
                args = split_args(_args_text(src, m.end() - 1))
                addr_e = args[-1] if args else None
                if m.group(1) == "server" and len(args) >= 2:
                    addr_e = args[1]
                elif m.group(1) == "client" and args:
                    addr_e = args[0]
                a = self.resolve(addr_e, file, m.start()) if addr_e else {}
                name = self.quic_name(alpn, a.get("port"), a.get("env"))
                if not name:
                    self.st["quic_unresolved"] += 1
                    continue
                if m.group(1) == "server":
                    self.recv("quic", name, self.handler_or_file(file, m.start()), file, m.start(), "quinn Endpoint::server",
                              bind_address=a.get("host"), node_attrs={"alpn": alpn, "port": a.get("port")})
                    if a.get("port"):
                        self.emit_sock("udp", "listen", file, m.start(), a, "quinn Endpoint::server")
                else:
                    self.send("quic", name, file, m.start(), "quinn Endpoint::client", role="connect",
                              node_attrs={"alpn": alpn, "port": a.get("port")})
            for m in re.finditer(r"\.connect\s*\(", src):
                if "quinn" not in src and "Endpoint" not in src:
                    continue
                args = split_args(_args_text(src, m.end() - 1))
                if not args:
                    continue
                a = self.resolve(args[0], file, m.start())
                name = self.quic_name(alpn, a.get("port"), a.get("env"))
                if name and a.get("port"):
                    self.send("quic", name, file, m.start(), "quinn connect", role="connect", host=a.get("host"),
                              node_attrs={"alpn": alpn, "port": a.get("port")})
        if "renet" in src:
            self.netcode_renet(file, src)
        if "coap_lite" in src or "coap-lite" in src:
            self.rs_coap(file, src)
        if re.search(r"\brosc\b", src):
            self.rs_osc(file, src)
        if "mdns_sd" in src or "mdns-sd" in src:
            self.rs_mdns(file, src)

    def netcode_renet(self, file, src):
        port = None
        env = None
        host = None
        for m in re.finditer(r"\b(?:UdpSocket::bind|RenetServer::new|RenetClient::new|NetcodeServerTransport::new|"
                             r"NetcodeClientTransport::new)\s*\(", src):
            args = split_args(_args_text(src, m.end() - 1))
            blob = " ".join(args)
            a = {}
            for x in args:
                r = self.resolve(x, file, m.start())
                if r.get("port") is not None:
                    a = r
                    break
                lit = _lit(_strip(x))
                if lit and ":" in lit:
                    a = self.resolve(x, file, m.start())
                    break
            if a.get("port") is not None:
                port, env, host = a.get("port"), a.get("env"), a.get("host")
            listen = "Server" in m.group(0) or "bind" in m.group(0)
            if port is None and env is None:
                continue
            name = str(port) if port is not None else f"env:{env}"
            if listen:
                self.recv("renet", name, self.handler_or_file(file, m.start()), file, m.start(), "renet server",
                          conf=HEURISTIC, bind_address=host, node_attrs={"port": port})
                if port:
                    self.emit_sock("udp", "listen", file, m.start(), {"port": port, "host": host, "how": "literal"},
                                   "renet")
            else:
                self.send("renet", name, file, m.start(), "renet client", conf=HEURISTIC, role="connect",
                          node_attrs={"port": port})
        channels = set()
        for m in re.finditer(r"\.(?:send_message|broadcast_message|send_packet)\s*\(", src):
            args = split_args(_args_text(src, m.end() - 1))
            ch = None
            for x in args:
                r = self.resolve(x, file, m.start())
                if r.get("port") is not None and r["port"] < 256:
                    ch = r["port"]
                    break
                if INT.fullmatch(_strip(x) or ""):
                    ch = int(_strip(x))
                    break
            if ch is not None:
                channels.add(ch)
                base = str(port) if port is not None else (f"env:{env}" if env else "*")
                self.send("renet", f"{base}#{ch}", file, m.start(), "renet send_message", conf=HEURISTIC,
                          node_attrs={"channel": ch})
        for m in re.finditer(r"\.(?:receive_message|receive_packet)\s*\(", src):
            args = split_args(_args_text(src, m.end() - 1))
            ch = None
            for x in args:
                if INT.fullmatch(_strip(x) or ""):
                    ch = int(_strip(x))
                    break
                r = self.resolve(x, file, m.start())
                if r.get("port") is not None and r["port"] < 256:
                    ch = r["port"]
                    break
            base = str(port) if port is not None else (f"env:{env}" if env else "*")
            if ch is not None:
                self.recv("renet", f"{base}#{ch}", self.handler_or_file(file, m.start()), file, m.start(),
                          "renet receive_message", conf=HEURISTIC, node_attrs={"channel": ch})
        packets = set(re.findall(r"(?:packet(?:_id)?|PACKET_)\s*[=:]\s*(\d+)", src, re.I))
        packets |= set(re.findall(r"match\s+\w+(?:\[0\]|\.packet_id)\s*\{([^}]+)\}", src))
        for p in packets:
            if str(p).isdigit():
                base = str(port) if port is not None else "*"
                self.recv("renet", f"{base}#pkt{p}", self.handler_or_file(file, m.start()), file, m.start(),
                          "renet packet", conf=HEURISTIC, node_attrs={"packet": int(p)})

    def rs_coap(self, file, src):
        apps = self.s.apps
        for m in re.finditer(r"""(?:resource|route|insert)\s*\(\s*['"]([^'"]+)['"]""", src):
            path = m.group(1) if m.group(1).startswith("/") else "/" + m.group(1)
            if apps:
                apps.recv("coap", path, self.handler_or_file(file, m.start()), file, m.start(),
                          self.ctx(file, m.start()), "coap-lite")
        for m in re.finditer(r"""(?:get|request|send)\s*\(\s*['"](coaps?://[^'"]+)['"]""", src):
            if apps:
                apps._coap_send(m.group(1), file, m.start(), self.ctx(file, m.start()), "coap-lite")

    def rs_osc(self, file, src):
        apps = self.s.apps
        for m in re.finditer(r"""(?:OscMessage|addr|address)\s*[:(]\s*['"](/[^'"]+)['"]""", src):
            if apps:
                role_recv = "recv" in src[max(0, m.start() - 40):m.start()] or "match" in src[max(0, m.start() - 20):m.start()]
                if role_recv:
                    apps.recv("osc", m.group(1), self.handler_or_file(file, m.start()), file, m.start(),
                              self.ctx(file, m.start()), "rosc")
                else:
                    apps.send("osc", m.group(1), file, m.start(), self.ctx(file, m.start()), "rosc")
        for m in re.finditer(r"""['"](/[A-Za-z0-9_/*]+)['"]""", src):
            if m.group(1).count("/") >= 1 and apps:
                if re.search(r"send|encode", src[max(0, m.start() - 30):m.start()]):
                    apps.send("osc", m.group(1), file, m.start(), self.ctx(file, m.start()), "rosc")

    def rs_mdns(self, file, src):
        from .udp_apps import norm_service
        apps = self.s.apps
        for m in re.finditer(r"""\.(register|browse)\s*\(""", src):
            args = split_args(_args_text(src, m.end() - 1))
            t = None
            for x in args:
                lit = _lit(_strip(x))
                if lit:
                    t = norm_service(lit)
                    if t:
                        break
            if not t:
                continue
            if m.group(1) == "register":
                if apps:
                    apps.recv("mdns", t, self.handler_or_file(file, m.start()), file, m.start(),
                              self.ctx(file, m.start()), "mdns-sd register", role="advertise")
            else:
                if apps:
                    apps.send("mdns", t, file, m.start(), self.ctx(file, m.start()), "mdns-sd browse", role="browse")

    # ------------------------------------------------------------ JVM
    def jvm(self, file, src):
        if "ServerBootstrap" not in src and "Bootstrap" not in src:
            return
        for m in re.finditer(r"\b(?:ServerBootstrap\s*\([^)]*\)|ServerBootstrap\(\)|new\s+ServerBootstrap\s*\([^)]*\))"
                             r"[\s\S]{0,400}?\.bind\s*\(", src):
            args = split_args(_args_text(src, m.end() - 1))
            if not args:
                continue
            a = self.resolve(args[-1] if args else "", file, m.start())
            if len(args) >= 2:
                h = self.resolve(args[0], file, m.start())
                p = self.resolve(args[-1], file, m.start())
                if p.get("port") is not None:
                    a = p
                if h.get("host") is not None:
                    a["host"] = h["host"]
            self.emit_sock("tcp", "listen", file, m.start(), a, "ServerBootstrap.bind")
        for m in re.finditer(r"(?<!Server)\b(?:new\s+)?Bootstrap\s*\([^)]*\)[\s\S]{0,400}?\.connect\s*\(", src):
            args = split_args(_args_text(src, m.end() - 1))
            if not args:
                continue
            if len(args) >= 2:
                a = self.resolve(args[1], file, m.start())
                h = self.resolve(args[0], file, m.start())
                if h.get("host"):
                    a["host"] = h["host"]
            else:
                a = self.resolve(args[0], file, m.start())
            self.emit_sock("tcp", "connect", file, m.start(), a, "Bootstrap.connect")

    # ------------------------------------------------------------ C / C++
    def c(self, file, src):
        if re.search(r"tcp::acceptor|udp::socket|boost::asio|asio::", src):
            self.c_asio(file, src)
        if "WSAStartup" in src or "winsock" in src.lower() or "winsock2" in src.lower():
            self.c_winsock(file, src)
        if "enet_host_" in src or "enet_peer_send" in src:
            self.c_enet(file, src)
        if re.search(r"\bcoap_(?:new_|resource|register)", src):
            self.c_libcoap(file, src)
        if "UdpListeningReceiveSocket" in src or "UdpTransmitSocket" in src or "oscpack" in src:
            self.c_oscpack(file, src)

    def c_asio(self, file, src):
        for m in re.finditer(r"\b(?:tcp::acceptor|acceptor)\s+\w+\s*\(", src):
            args = split_args(_args_text(src, m.end() - 1))
            port = None
            host = None
            for x in args:
                em = re.search(r"(?:tcp::)?endpoint\s*\(", x)
                if em:
                    xs = split_args(_args_text(x, em.end() - 1))
                    if xs:
                        a = self.resolve(xs[-1], file, m.start())
                        port = a.get("port")
                        host = a.get("host")
                        break
            if port is None:
                for x in args:
                    a = self.resolve(x, file, m.start())
                    if a.get("port"):
                        port, host = a.get("port"), a.get("host")
                        break
            if port:
                self.emit_sock("tcp", "listen", file, m.start(), {"port": port, "host": host or "0.0.0.0", "how": "literal"},
                               "tcp::acceptor")
        for m in re.finditer(r"\budp::socket\s+\w+\s*\(", src):
            args = split_args(_args_text(src, m.end() - 1))
            a = {}
            for x in args:
                em = re.search(r"udp::endpoint\s*\(", x)
                if not em:
                    continue
                xs = split_args(_args_text(x, em.end() - 1))
                if xs:
                    a = self.resolve(xs[-1], file, m.start())
                    break
            if a.get("port"):
                self.emit_sock("udp", "listen", file, m.start(), a, "udp::socket")
        for m in re.finditer(r"\.(?:connect|async_connect)\s*\(", src):
            if "tcp::" not in src and "udp::" not in src:
                continue
            args = split_args(_args_text(src, m.end() - 1))
            proto, a = "tcp", {}
            for x in args:
                em = re.search(r"(tcp|udp)::endpoint\s*\(", x)
                if not em:
                    continue
                proto = em.group(1)
                xs = split_args(_args_text(x, em.end() - 1))
                if not xs:
                    continue
                a = self.resolve(xs[-1], file, m.start())
                if len(xs) >= 2:
                    h = self.resolve(xs[0], file, m.start())
                    if h.get("host"):
                        a["host"] = h["host"]
                break
            if a.get("port") or a.get("env"):
                self.emit_sock(proto, "send" if proto == "udp" else "connect", file, m.start(), a, "asio connect")

    def c_winsock(self, file, src):
        # htons + bind/connect is already handled by s_c; record WSAStartup files that set sin_port without htons
        if "htons" in src:
            return
        for m in re.finditer(r"sin_port\s*=\s*([^;]+);", src):
            a = self.resolve(m.group(1), file, m.start())
            if a.get("port") is None:
                continue
            body_role = "listen" if re.search(r"(?<![\w.>])bind\s*\(", src) else "connect"
            self.emit_sock("tcp", body_role, file, m.start(), a, "winsock")

    def c_enet(self, file, src):
        port = None
        host = None
        for m in re.finditer(r"\benet_host_(create|connect)\s*\(", src):
            window = src[max(0, m.start() - 400):m.start() + 200]
            pm = re.search(r"(?:port|\.port)\s*=\s*([^;,\n]+)", window)
            a = self.resolve(pm.group(1), file, m.start()) if pm else {}
            if a.get("port") is None:
                args = split_args(_args_text(src, m.end() - 1))
                for x in args:
                    r = self.resolve(x, file, m.start())
                    if r.get("port"):
                        a = r
                        break
            if a.get("port") is None:
                continue
            port, host = a.get("port"), a.get("host")
            name = str(port)
            if m.group(1) == "create":
                self.recv("enet", name, self.handler_or_file(file, m.start()), file, m.start(), "enet_host_create",
                          conf=HEURISTIC, bind_address=host or "0.0.0.0", node_attrs={"port": port})
                self.emit_sock("udp", "listen", file, m.start(), a, "enet_host_create")
            else:
                self.send("enet", name, file, m.start(), "enet_host_connect", conf=HEURISTIC, role="connect",
                          host=host, node_attrs={"port": port})
                self.emit_sock("udp", "send", file, m.start(), a, "enet_host_connect")
        for m in re.finditer(r"\benet_peer_send\s*\(", src):
            args = split_args(_args_text(src, m.end() - 1))
            if len(args) < 2:
                continue
            ch = self.resolve(args[1], file, m.start())
            channel = ch.get("port")
            if channel is None and INT.fullmatch(_strip(args[1]) or ""):
                channel = int(_strip(args[1]))
            if channel is None:
                continue
            base = str(port) if port is not None else "*"
            self.send("enet", f"{base}#{channel}", file, m.start(), "enet_peer_send", conf=HEURISTIC,
                      node_attrs={"channel": channel})
        for m in re.finditer(r"channelID\s*==\s*(\d+)|case\s+(\d+)\s*:", src):
            channel = int(m.group(1) or m.group(2))
            base = str(port) if port is not None else "*"
            self.recv("enet", f"{base}#{channel}", self.handler_or_file(file, m.start()), file, m.start(),
                      "enet channel", conf=HEURISTIC, node_attrs={"channel": channel})
        for m in re.finditer(r"(?:packet(?:_id)?|data\[0\])\s*==\s*(\d+)|case\s+(\d+)\s*:", src):
            pkt = int(m.group(1) or m.group(2))
            if pkt > 255:
                continue
            base = str(port) if port is not None else "*"
            # packet ids share the channel namespace only when named as packets
            if "packet" in src[max(0, m.start() - 30):m.start() + 10].lower() or "data[0]" in m.group(0):
                self.recv("enet", f"{base}#pkt{pkt}", self.handler_or_file(file, m.start()), file, m.start(),
                          "enet packet", conf=HEURISTIC, node_attrs={"packet": pkt})

    def c_libcoap(self, file, src):
        apps = self.s.apps
        for m in re.finditer(r"""coap_resource_(?:init|unknown_init)\s*\(\s*(?:coap_make_str_const\s*\(\s*)?['"]([^'"]+)['"]""", src):
            path = m.group(1) if m.group(1).startswith("/") else "/" + m.group(1)
            if apps:
                apps.recv("coap", path, self.handler_or_file(file, m.start()), file, m.start(),
                          self.ctx(file, m.start()), "libcoap")
        for m in re.finditer(r"""coap_new_(?:request|pdu).*?['"](/[^'"]+)['"]""", src, re.S):
            if apps:
                apps.send("coap", m.group(1), file, m.start(), self.ctx(file, m.start()), "libcoap")

    def _oscpack_addr(self, args, file, pos):
        for x in args:
            em = re.search(r"IpEndpointName\s*\(", x)
            if em:
                xs = split_args(_args_text(x, em.end() - 1))
                if len(xs) >= 2:
                    a = self.resolve(xs[1], file, pos)
                    h = self.resolve(xs[0], file, pos)
                    if h.get("host"):
                        a["host"] = h["host"]
                    elif _lit(_strip(xs[0])):
                        a["host"] = _lit(_strip(xs[0]))
                    return a
            a = self.resolve(x, file, pos)
            if a.get("port"):
                return a
        return None

    def c_oscpack(self, file, src):
        apps = self.s.apps
        for m in re.finditer(r"\bUdpListeningReceiveSocket\b(?:\s+\w+)?\s*\(", src):
            args = split_args(_args_text(src, m.end() - 1))
            a = self._oscpack_addr(args, file, m.start())
            if a:
                self.emit_sock("udp", "listen", file, m.start(), a, "oscpack UdpListeningReceiveSocket")
        for m in re.finditer(r"\bUdpTransmitSocket\b(?:\s+\w+)?\s*\(", src):
            args = split_args(_args_text(src, m.end() - 1))
            a = self._oscpack_addr(args, file, m.start())
            if a:
                self.emit_sock("udp", "send", file, m.start(), a, "oscpack UdpTransmitSocket")
        if apps:
            for m in re.finditer(r"""OscOutboundPacketStream[\s\S]{0,80}<<\s*['"](/[^'"]+)['"]""", src):
                apps.send("osc", m.group(1), file, m.start(), self.ctx(file, m.start()), "oscpack")
            for m in re.finditer(r"""(?:strcmp|AddressPattern)\s*\([^)]*['"](/[^'"]+)['"]""", src):
                apps.recv("osc", m.group(1), self.handler_or_file(file, m.start()), file, m.start(),
                          self.ctx(file, m.start()), "oscpack")

    # ------------------------------------------------------------ Swift / PHP / Go
    def swift(self, file, src):
        if "ServerBootstrap" not in src and "ClientBootstrap" not in src:
            return
        for m in re.finditer(r"\bServerBootstrap\s*\(", src):
            window = src[m.start():m.start() + 500]
            bm = re.search(r"\.bind\s*\(\s*host:\s*([^,]+)\s*,\s*port:\s*([^)]+)\)", window)
            if not bm:
                bm = re.search(r"\.bind\s*\(\s*to:\s*([^)]+)\)", window)
                if bm:
                    a = self.resolve(bm.group(1), file, m.start())
                    self.emit_sock("tcp", "listen", file, m.start(), a, "ServerBootstrap.bind")
                continue
            a = self.resolve(bm.group(2), file, m.start())
            h = self.resolve(bm.group(1), file, m.start())
            if h.get("host") is not None:
                a["host"] = h["host"]
            elif _lit(_strip(bm.group(1))) in ("0.0.0.0", "::"):
                a["host"] = _lit(_strip(bm.group(1)))
            self.emit_sock("tcp", "listen", file, m.start(), a, "ServerBootstrap.bind")
        for m in re.finditer(r"\bClientBootstrap\s*\(", src):
            window = src[m.start():m.start() + 500]
            bm = re.search(r"\.connect\s*\(\s*host:\s*([^,]+)\s*,\s*port:\s*([^)]+)\)", window)
            if not bm:
                continue
            a = self.resolve(bm.group(2), file, m.start())
            h = self.resolve(bm.group(1), file, m.start())
            if h.get("host"):
                a["host"] = h["host"]
            self.emit_sock("tcp", "connect", file, m.start(), a, "ClientBootstrap.connect")

    def php(self, file, src):
        if "SocketServer" in src or "Connector" in src:
            for m in re.finditer(r"\bnew\s+(?:React\\Socket\\)?SocketServer\s*\(", src):
                args = split_args(_args_text(src, m.end() - 1))
                if args:
                    self.emit_sock("tcp", "listen", file, m.start(), self.resolve(args[0], file, m.start()),
                                   "ReactPHP SocketServer")
            for m in re.finditer(r"(?:->|\b)connect\s*\(", src):
                if not re.search(r"Connector|connector|SocketServer|React\\Socket", src):
                    continue
                args = split_args(_args_text(src, m.end() - 1))
                if args and (_lit(_strip(args[0])) or ":" in args[0]):
                    self.emit_sock("tcp", "connect", file, m.start(), self.resolve(args[0], file, m.start()),
                                   "ReactPHP Connector")
        if "Swoole" in src:
            for m in re.finditer(r"\bnew\s+(?:\\)?Swoole\\(?:Coroutine\\)?Server\s*\(", src):
                args = split_args(_args_text(src, m.end() - 1))
                if len(args) >= 2:
                    a = self.resolve(args[1], file, m.start())
                    h = self.resolve(args[0], file, m.start())
                    if h.get("host") is not None:
                        a["host"] = h["host"]
                    elif _lit(_strip(args[0])):
                        a["host"] = _lit(_strip(args[0]))
                    proto = "udp" if len(args) >= 3 and "DGRAM" in args[2] else "tcp"
                    self.emit_sock(proto, "listen", file, m.start(), a, "Swoole Server")
                elif args:
                    self.emit_sock("tcp", "listen", file, m.start(), self.resolve(args[0], file, m.start()),
                                   "Swoole Server")

    def go(self, file, src):
        if "quic." not in src and "quic-go" not in src:
            return
        alpn = self.alpn_of(src)
        for m in re.finditer(r"\bquic\.(ListenAddr|DialAddr|Listen|Dial)\s*\(", src):
            args = split_args(_args_text(src, m.end() - 1))
            addr_e = None
            if m.group(1) in ("ListenAddr", "DialAddr") and args:
                addr_e = args[0] if m.group(1) == "ListenAddr" else (args[1] if len(args) > 1 else args[0])
            elif args:
                addr_e = args[1] if len(args) > 1 else args[0]
            a = self.resolve(addr_e, file, m.start()) if addr_e else {}
            if addr_e and _lit(_strip(addr_e)):
                host, port = parse_addr(_lit(_strip(addr_e)))
                if port and INT.fullmatch(port):
                    a["port"] = int(port)
                    a["host"] = host
                    a["how"] = "literal"
            name = self.quic_name(alpn, a.get("port"), a.get("env"))
            if not name:
                continue
            if m.group(1).startswith("Listen"):
                self.recv("quic", name, self.handler_or_file(file, m.start()), file, m.start(), "quic-go " + m.group(1),
                          bind_address=a.get("host"), node_attrs={"alpn": alpn, "port": a.get("port")})
                if a.get("port"):
                    self.emit_sock("udp", "listen", file, m.start(), a, "quic-go")
            else:
                self.send("quic", name, file, m.start(), "quic-go " + m.group(1), role="connect", host=a.get("host"),
                          node_attrs={"alpn": alpn, "port": a.get("port")})

    def quic_generic(self, file, src):
        # already handled per language; keep ALPN-only files from being silent when serve/connect missed
        return

    # ------------------------------------------------------------ custom framing
    def framing(self):
        """First-byte / `type` switch on a socket connection, paired with the sender's constants (heuristic)."""
        ports_of = defaultdict(set)          # fn -> {(proto, port)}
        for e in self.b.edges.values():
            if e.kind not in ("SENDS_TO", "RECEIVED_BY"):
                continue
            nid = e.dst if e.kind == "SENDS_TO" else e.src
            n = self.b.nodes.get(nid)
            if not n or n.attrs.get("protocol") not in ("tcp", "udp"):
                continue
            fn = e.src if e.kind == "SENDS_TO" else e.dst
            ports_of[fn].add((n.attrs.get("protocol"), n.name))
        recv_types = defaultdict(set)        # (proto, port) -> {(type, handler, file, line)}
        send_types = defaultdict(set)
        for fn, ports in ports_of.items():
            node = self.b.nodes.get(fn)
            if not node or not node.file:
                continue
            src = self.s.text(node.file)
            lo = self.s.off(node.file, node.line or 1)
            hi = self.s.off(node.file, (node.end_line or node.line or 1) + 1) if node.end_line else len(src)
            body = src[lo:hi]
            types_r, types_s = self._frame_types(body, node.file, lo)
            for proto, port in ports:
                if "#" in str(port):
                    continue
                for t, line in types_r:
                    recv_types[(proto, port)].add((t, fn, node.file, line))
                for t, line in types_s:
                    send_types[(proto, port)].add((t, fn, node.file, line))
        for key, recvs in recv_types.items():
            proto, port = key
            sends = send_types.get(key) or set()
            send_names = {t for t, _fn, _f, _l in sends}
            for t, handler, file, line in recvs:
                name = f"{port}#{t}"
                self.recv(proto, name, handler, file, self.s.off(file, line) if file in self.s.lines else 0,
                          "framing", conf=HEURISTIC, node_attrs={"frame_type": t, "port": port})
            for t, fn, file, line in sends:
                if t in {x[0] for x in recvs} or not recvs:
                    name = f"{port}#{t}"
                    self.send(proto, name, file, self.s.off(file, line) if file in self.s.lines else 0,
                              "framing", conf=HEURISTIC, src=fn, node_attrs={"frame_type": t, "port": port})
            if sends and recvs:
                self.st["framing_pairs"] += 1

    def _frame_types(self, body, file, lo):
        recvs, sends = [], []
        for m in re.finditer(r"switch\s*\(\s*(?:\w+(?:\[0\]|\.type|\.kind|\.op)|(?:msg|data|buf|packet)\.?(?:type|kind|op)?)\s*\)",
                             body):
            block = body[m.end():m.end() + 600]
            for cm in re.finditer(r"case\s+([^:]+):", block):
                t = self._frame_lit(cm.group(1), file, lo + m.end() + cm.start())
                if t:
                    recvs.append((t, self.s.line_of(file, lo + m.end() + cm.start())))
        for m in re.finditer(r"(?:if|elif|else if)\s*\(?\s*(?:\w+(?:\[0\]|\.type|\['type'\]|\[\"type\"\])|"
                             r"(?:msg|data|buf)\[['\"]type['\"]\])\s*===?\s*([^)\n:]+)", body):
            t = self._frame_lit(m.group(1), file, lo + m.start())
            if t:
                recvs.append((t, self.s.line_of(file, lo + m.start())))
        for m in re.finditer(r"match\s+\w+(?:\[0\]|\.type)?\s*\{", body):
            block = body[m.end():m.end() + 600]
            for cm in re.finditer(r"([A-Za-z0-9_\"']+)\s*=>", block):
                t = self._frame_lit(cm.group(1), file, lo + m.end() + cm.start())
                if t:
                    recvs.append((t, self.s.line_of(file, lo + m.end() + cm.start())))
        for m in re.finditer(r"""(?:send|write|sendall|sendto)\s*\(\s*(?:bytes\s*\(\s*)?\[?\s*(\d+|0x[0-9a-fA-F]+|[A-Z][A-Z0-9_]{1,})""",
                             body):
            t = self._frame_lit(m.group(1), file, lo + m.start())
            if t:
                sends.append((t, self.s.line_of(file, lo + m.start())))
        for m in re.finditer(r"""['"]type['"]\s*:\s*['"]?([A-Za-z0-9_]+)""", body):
            if re.search(r"send|write", body[max(0, m.start() - 40):m.start()]):
                sends.append((m.group(1), self.s.line_of(file, lo + m.start())))
        return recvs, sends

    def _frame_lit(self, expr, file, pos):
        e = _strip(expr).strip().rstrip(",")
        lit = _lit(e)
        if lit:
            return lit
        if INT.fullmatch(e):
            return e
        if re.fullmatch(r"0x[0-9a-fA-F]+", e):
            return str(int(e, 16))
        a = self.s.resolve(e, self.s.ctx(file, EXTS.get("." + file.rsplit(".", 1)[-1], "py"), pos))
        if a.get("port") is not None:
            return str(a["port"])
        if re.fullmatch(r"[A-Za-z_][\w]*", e):
            consts = self.s.const_index().get(e) or []
            vals = {v.strip() for _f, v in consts}
            if len(vals) == 1:
                v = next(iter(vals))
                lit = _lit(v)
                if lit:
                    return lit
                if INT.fullmatch(v):
                    return v
            return e
        return None


def apply_part2(scan) -> dict:
    Part2(scan).run()
    return scan.st
