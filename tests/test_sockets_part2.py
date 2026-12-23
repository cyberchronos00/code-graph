"""Sockets part 2 (#129): extra libraries, QUIC, netcode, WebRTC, framing, Bonjour plists, config ports,
unix bind addresses, and `env:<KEY>` matching across `cg link`."""
import json
import sqlite3
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cg_code_graph.indexer import index_project  # noqa: E402
from cg_code_graph.link import link  # noqa: E402

E = "endpoint:"


def write(root: Path, files: dict) -> Path:
    for rel, body in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(body, bytes):
            p.write_bytes(body)
        else:
            p.write_text(textwrap.dedent(body).lstrip("\n") if isinstance(body, str) else body)
    return root


def index(tmp_path, files, name="app"):
    write(tmp_path, files)
    db = tmp_path / f"{name}.db"
    stats = index_project(tmp_path, db, name)
    return db, stats, sqlite3.connect(db)


def edges(con, kind, ep=None):
    if ep is None:
        return {(r[0], r[1]) for r in con.execute("select src, dst from edges where kind=?", (kind,))}
    col, other = ("dst", "src") if kind == "SENDS_TO" else ("src", "dst")
    return {r[0] for r in con.execute(f"select {other} from edges where kind=? and {col}=?", (kind, ep))}


def node(con, nid):
    r = con.execute("select attrs from nodes where id=?", (nid,)).fetchone()
    return json.loads(r[0]) if r else None


def has_node(con, nid):
    return con.execute("select 1 from nodes where id=?", (nid,)).fetchone() is not None


# ---------------------------------------------------------------- C / C++
def test_boost_asio_winsock_enet_libcoap_oscpack(tmp_path):
    db, st, con = index(tmp_path, {
        "CMakeLists.txt": "cmake_minimum_required(VERSION 3.10)\nproject(sock C CXX)\nadd_executable(s server.cpp client.cpp)\n",
        "server.cpp": '''
            #include <boost/asio.hpp>
            using boost::asio::ip::tcp;
            using boost::asio::ip::udp;
            void asio_tcp() {
              boost::asio::io_context io;
              tcp::acceptor acc(io, tcp::endpoint(tcp::v4(), 9100));
            }
            void asio_udp() {
              boost::asio::io_context io;
              udp::socket sock(io, udp::endpoint(udp::v4(), 9101));
            }
            void enet_server() {
              ENetAddress address;
              address.port = 9102;
              enet_host_create(&address, 32, 2, 0, 0);
            }
            void coap_srv() {
              coap_resource_init("obs", 0);
            }
            void osc_listen() {
              UdpListeningReceiveSocket sock(IpEndpointName("0.0.0.0", 9103), 0);
            }
        ''',
        "client.cpp": '''
            void asio_connect() {
              tcp::socket s(io);
              s.connect(tcp::endpoint(address, 9100));
            }
            void enet_client() {
              ENetAddress address;
              address.port = 9102;
              enet_host_connect(client, &address, 2, 0);
              enet_peer_send(peer, 1, packet);
            }
            void winsock_client() {
              WSADATA w;
              WSAStartup(MAKEWORD(2,2), &w);
              addr.sin_port = htons(9100);
              connect(fd, (SOCKADDR*)&addr, sizeof(addr));
            }
            void osc_send() {
              UdpTransmitSocket sock(IpEndpointName("127.0.0.1", 9103));
            }
            void coap_cli() {
              coap_new_request(session, COAP_REQUEST_GET, "obs");
            }
        ''',
        "comment.cpp": '''
            void ignored() {
              // tcp::acceptor acc(io, tcp::endpoint(tcp::v4(), 9999));
            }
        ''',
    })
    recv = edges(con, "RECEIVED_BY", E + "tcp:9100")
    send = edges(con, "SENDS_TO", E + "tcp:9100")
    assert recv, st.get("sockets")
    assert send
    assert edges(con, "RECEIVED_BY", E + "udp:9101")
    assert edges(con, "RECEIVED_BY", E + "enet:9102")
    assert edges(con, "SENDS_TO", E + "enet:9102")
    assert edges(con, "SENDS_TO", E + "enet:9102#1")
    assert has_node(con, E + "coap:/obs")
    assert edges(con, "RECEIVED_BY", E + "udp:9103")
    assert edges(con, "SENDS_TO", E + "udp:9103")
    assert not has_node(con, E + "tcp:9999")


# ---------------------------------------------------------------- Rust
def test_rust_quinn_coap_rosc_mdns_renet(tmp_path):
    pytest.importorskip("tree_sitter_rust")
    db, st, con = index(tmp_path, {
        "Cargo.toml": '[package]\nname = "q"\nversion = "0.1.0"\nedition = "2021"\n',
        "src/main.rs": '''
            fn quic_server() {
              let alpn_protocols = ["hq-29"];
              let _ = quinn::Endpoint::server(server_config, "0.0.0.0:4433".parse().unwrap());
            }
            fn quic_client() {
              let alpn_protocols = ["hq-29"];
              let ep = quinn::Endpoint::client("0.0.0.0:0".parse().unwrap()).unwrap();
              ep.connect("127.0.0.1:4433".parse().unwrap(), "localhost").unwrap();
            }
            fn coap_srv() {
              let mut srv = coap_lite::CoapServer::bind("0.0.0.0:5683");
              srv.resource("/temp");
            }
            fn coap_cli() {
              coap_lite::send("coap://127.0.0.1/temp");
            }
            fn osc_send() {
              let msg = rosc::OscMessage { addr: "/cue/go".into(), args: vec![] };
              send_osc(msg);
            }
            fn mdns_adv() {
              mdns_sd::ServiceDaemon::new().unwrap().register("_chat._udp", "a", "h", 1234);
            }
            fn mdns_browse() {
              mdns_sd::ServiceDaemon::new().unwrap().browse("_chat._udp");
            }
            fn renet_server() {
              let sock = UdpSocket::bind("0.0.0.0:5000").unwrap();
              let server = RenetServer::new(connection_config);
              server.receive_message(0);
            }
            fn renet_client() {
              let client = RenetClient::new(connection_config);
              client.send_message(0, bytes);
            }
            fn not_quic() {
              let x = 1;
            }
        ''',
    })
    assert has_node(con, E + "quic:hq-29@4433"), list(con.execute("select id from nodes where id like 'endpoint:quic%'"))
    assert edges(con, "RECEIVED_BY", E + "quic:hq-29@4433")
    assert edges(con, "SENDS_TO", E + "quic:hq-29@4433")
    assert has_node(con, E + "coap:/temp")
    assert has_node(con, E + "osc:/cue/go")
    assert has_node(con, E + "mdns:_chat._udp")
    assert has_node(con, E + "renet:5000")
    assert has_node(con, E + "renet:5000#0")
    assert not has_node(con, E + "quic:*@0")


# ---------------------------------------------------------------- JS / TS
def test_js_webrtc_node_osc_coap_server(tmp_path):
    db, st, con = index(tmp_path, {
        "package.json": '{"name":"w","dependencies":{"node-osc":"8","coap":"1"}}',
        "tsconfig.json": '{"compilerOptions":{"strict":true},"include":["src"]}',
        "src/rtc.ts": '''
            export function offer() {
              const pc = new RTCPeerConnection({ iceServers: [{ urls: "stun:stun.example:3478" }, { urls: "turn:turn.example:3478", username: process.env.TURN_USER }] });
              pc.createDataChannel("chat");
            }
            export function answer() {
              const pc = new RTCPeerConnection({});
              pc.ondatachannel = (ev) => {
                if (ev.channel.label === "chat") { ev.channel.send("hi"); }
              };
            }
            export function no_label() {
              const pc = new RTCPeerConnection({});
              pc.createDataChannel(dynamicLabel);
            }
        ''',
        "src/osc.ts": '''
            import { Client, Server } from "node-osc";
            export function sendCue() {
              const c = new Client("127.0.0.1", 9200);
              c.send("/cue/go", 1);
            }
            export function listenCue() {
              const s = new Server(9200, "0.0.0.0");
              s.on("/cue/go", () => {});
            }
        ''',
        "src/coap.ts": '''
            import coap from "coap";
            export function start() {
              coap.createServer((req, res) => {
                if (req.url === "/time") { res.end("now"); }
              }).listen();
            }
            export function ask() {
              coap.request("coap://localhost/time");
            }
        ''',
    })
    assert edges(con, "SENDS_TO", E + "webrtc-dc:chat")
    assert edges(con, "RECEIVED_BY", E + "webrtc-dc:chat")
    assert has_node(con, "external:stun:stun.example:3478")
    assert has_node(con, "external:turn:turn.example:3478")
    ice = {(s, d) for s, d in edges(con, "CONNECTS_TO") if d.startswith("external:stun:") or d.startswith("external:turn:")}
    assert ice
    assert edges(con, "SENDS_TO", E + "udp:9200")
    assert edges(con, "RECEIVED_BY", E + "udp:9200")
    assert has_node(con, E + "osc:/cue/go")
    assert has_node(con, E + "coap:/time")
    assert not has_node(con, E + "webrtc-dc:dynamicLabel")


# ---------------------------------------------------------------- Python aioquic
def test_python_aioquic(tmp_path):
    db, st, con = index(tmp_path, {
        "pyproject.toml": '[project]\nname = "q"\nversion = "0.1.0"\n',
        "app/__init__.py": "",
        "app/quic.py": '''
            from aioquic.asyncio import serve, connect
            from aioquic.quic.configuration import QuicConfiguration

            async def run_server():
                cfg = QuicConfiguration(is_client=False, alpn_protocols=["hq-29"])
                await serve("127.0.0.1", 4433, configuration=cfg)

            async def run_client():
                cfg = QuicConfiguration(is_client=True, alpn_protocols=["hq-29"])
                await connect("127.0.0.1", 4433, configuration=cfg)
        ''',
        "app/plain.py": '''
            async def serve_http():
                await serve("127.0.0.1", 8080)
        ''',
    })
    assert has_node(con, E + "quic:hq-29@4433"), st.get("sockets")
    assert edges(con, "RECEIVED_BY", E + "quic:hq-29@4433")
    assert edges(con, "SENDS_TO", E + "quic:hq-29@4433")
    assert not has_node(con, E + "quic:hq-29@8080")


# ---------------------------------------------------------------- Java / Kotlin Netty
def test_java_kotlin_netty(tmp_path):
    pytest.importorskip("tree_sitter_java")
    db, st, con = index(tmp_path, {
        "src/main/java/demo/Echo.java": '''
            package demo;
            import io.netty.bootstrap.ServerBootstrap;
            import io.netty.bootstrap.Bootstrap;
            public class Echo {
              public void listen() {
                new ServerBootstrap().bind(9300);
              }
              public void dial() {
                new Bootstrap().connect("127.0.0.1", 9300);
              }
              public void unrelated() {
                bindSomething(1);
              }
            }
        ''',
    })
    assert edges(con, "RECEIVED_BY", E + "tcp:9300"), list(con.execute("select id from nodes where id like 'endpoint:tcp%'"))
    assert edges(con, "SENDS_TO", E + "tcp:9300")


# ---------------------------------------------------------------- Swift / PHP
def test_swiftnio_reactphp_swoole(tmp_path):
    db, st, con = index(tmp_path, {
        "Package.swift": '// swift-tools-version:5.9\nimport PackageDescription\nlet package = Package(name: "N", targets: [.target(name: "N")])\n',
        "Sources/N/Server.swift": '''
            import NIO
            func startNio() {
              ServerBootstrap(group: group).bind(host: "0.0.0.0", port: 9400)
            }
            func dialNio() {
              ClientBootstrap(group: group).connect(host: "127.0.0.1", port: 9400)
            }
        ''',
        "server.php": '''
            <?php
            function react_listen() {
              $server = new SocketServer("127.0.0.1:9401");
            }
            function react_dial() {
              $connector->connect("127.0.0.1:9401");
            }
            function swoole_listen() {
              $server = new Swoole\\Server("0.0.0.0", 9402);
            }
            function swoole_coro() {
              $server = new Swoole\\Coroutine\\Server("127.0.0.1", 9403);
            }
        ''',
    })
    assert edges(con, "RECEIVED_BY", E + "tcp:9400"), st.get("sockets")
    assert edges(con, "SENDS_TO", E + "tcp:9400")
    assert edges(con, "RECEIVED_BY", E + "tcp:9401")
    assert edges(con, "SENDS_TO", E + "tcp:9401")
    assert edges(con, "RECEIVED_BY", E + "tcp:9402")
    assert edges(con, "RECEIVED_BY", E + "tcp:9403")


# ---------------------------------------------------------------- Go
def test_go_net_and_quic(tmp_path):
    pytest.importorskip("tree_sitter_go")
    db, st, con = index(tmp_path, {
        "go.mod": "module example.com/sock\n\ngo 1.22\n",
        "server.go": '''
            package main
            import (
              "net"
              "github.com/quic-go/quic-go"
              "crypto/tls"
            )
            func ListenTCP() {
              ln, _ := net.Listen("tcp", ":9500")
              _ = ln
            }
            func ListenUDP() {
              pc, _ := net.ListenUDP("udp", &net.UDPAddr{Port: 9501})
              _ = pc
            }
            func ListenUnix() {
              ln, _ := net.Listen("unix", "/var/run/app.sock")
              _ = ln
            }
            func ListenQuic() {
              tlsConf := &tls.Config{NextProtos: []string{"hq-29"}}
              _, _ = quic.ListenAddr(":9502", tlsConf, nil)
            }
        ''',
        "client.go": '''
            package main
            import (
              "context"
              "net"
              "github.com/quic-go/quic-go"
              "crypto/tls"
            )
            func DialTCP() {
              c, _ := net.Dial("tcp", "127.0.0.1:9500")
              _ = c
            }
            func DialUnix() {
              c, _ := net.Dial("unix", "/var/run/app.sock")
              _ = c
            }
            func DialQuic() {
              tlsConf := &tls.Config{NextProtos: []string{"hq-29"}}
              _, _ = quic.DialAddr(context.Background(), "127.0.0.1:9502", tlsConf, nil)
            }
            func DialDynamic(network, addr string) {
              net.Dial(network, addr)
            }
        ''',
    })
    assert edges(con, "RECEIVED_BY", E + "tcp:9500"), (st.get("sockets"), list(con.execute("select id from nodes where id like 'endpoint:%'")))
    assert edges(con, "SENDS_TO", E + "tcp:9500")
    assert edges(con, "RECEIVED_BY", E + "udp:9501")
    unix = node(con, E + "unix:/var/run/app.sock")
    assert unix is not None
    assert "/var/run/app.sock" in (unix.get("bind_addresses") or [unix.get("bind_address")])
    assert has_node(con, E + "quic:hq-29@9502")
    assert edges(con, "RECEIVED_BY", E + "quic:hq-29@9502")
    assert edges(con, "SENDS_TO", E + "quic:hq-29@9502")
    assert not any(d.endswith("dynamic") for _s, d in edges(con, "SENDS_TO"))


# ---------------------------------------------------------------- detection
def test_framing_bonjour_config_env_link(tmp_path):
    db, st, con = index(tmp_path, {
        "pyproject.toml": '[project]\nname = "f"\nversion = "0.1.0"\n',
        "app/__init__.py": "",
        "app/frame.py": '''
            import socket
            MSG_HELLO = 1
            def serve():
                s = socket.socket()
                s.bind(("0.0.0.0", 9600))
                data = s.recv(16)
                if data[0] == MSG_HELLO:
                    return data
            def client():
                s = socket.socket()
                s.connect(("127.0.0.1", 9600))
                s.send(bytes([MSG_HELLO, 0]))
        ''',
        "Info.plist": '''<?xml version="1.0" encoding="UTF-8"?>
            <!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
            <plist version="1.0"><dict>
            <key>NSBonjourServices</key>
            <array><string>_http._tcp</string></array>
            </dict></plist>
        ''',
        "redis.conf": "bind 127.0.0.1\nport 6379\n",
        "app.ini": "port = 8125\n",
        "app/cfg.py": '''
            import socket, configparser
            def from_ini():
                cfg = configparser.ConfigParser()
                cfg.read("app.ini")
                s = socket.socket()
                s.bind(("127.0.0.1", cfg["port"]))
        ''',
        "app/neg.py": '''
            def looks_like_socket():
                bind = 1
                connect = 2
                return bind + connect
        ''',
    })
    assert has_node(con, E + "tcp:9600#1")
    assert edges(con, "RECEIVED_BY", E + "tcp:9600#1")
    assert edges(con, "SENDS_TO", E + "tcp:9600#1")
    assert has_node(con, E + "mdns:_http._tcp")
    assert edges(con, "SENDS_TO", E + "mdns:_http._tcp")
    redis = node(con, E + "tcp:6379")
    assert redis is not None
    assert "127.0.0.1" in (redis.get("bind_addresses") or [])
    assert has_node(con, E + "tcp:8125")
    assert edges(con, "RECEIVED_BY", E + "tcp:8125")


def test_cross_repo_env_key_link(tmp_path):
    server = tmp_path / "server"
    client = tmp_path / "client"
    write(server, {
        "pyproject.toml": '[project]\nname = "srv"\nversion = "0.1.0"\n',
        "app/__init__.py": "",
        "app/serve.py": '''
            import os, socket
            def listen():
                port = int(os.environ.get("CACHE_PORT", "6380"))
                s = socket.socket()
                s.bind(("0.0.0.0", port))
        ''',
    })
    write(client, {
        "pyproject.toml": '[project]\nname = "cli"\nversion = "0.1.0"\n',
        "app/__init__.py": "",
        "app/ask.py": '''
            import os, socket
            def ask():
                port = os.environ.get("CACHE_PORT")
                s = socket.socket()
                s.connect(("cache", port))
        ''',
    })
    sdb, cdb = tmp_path / "s.db", tmp_path / "c.db"
    index_project(server, sdb, "server")
    index_project(client, cdb, "client")
    linked = tmp_path / "link.db"
    link(str(sdb), str(cdb), str(linked), backend_name="server", frontend_name="client")
    con = sqlite3.connect(linked)
    m = con.execute(
        "select src, dst from edges where kind='MATCHES_ENDPOINT' and "
        "(src like 'endpoint:tcp:%' and dst like 'endpoint:tcp:%')").fetchall()
    ids = {r[0] for r in con.execute("select id from nodes where id like 'endpoint:tcp:%'")}
    assert any("env:CACHE_PORT" in a or "env:CACHE_PORT" in b for a, b in m) or (
        E + "tcp:env:CACHE_PORT" in ids and E + "tcp:6380" in ids and m), (ids, m)


def test_negative_unrelated_calls(tmp_path):
    db, st, con = index(tmp_path, {
        "pyproject.toml": '[project]\nname = "n"\nversion = "0.1.0"\n',
        "app/__init__.py": "",
        "app/x.py": '''
            def bind_name():
                bind = "x"
                connect = "y"
                return bind + connect
        ''',
        "src/plain.ts": '''
            export function create() {
              const pc = { createDataChannel: (x: string) => x };
              return pc;
            }
        ''',
    })
    ids = {r[0] for r in con.execute("select id from nodes where kind='endpoint'")}
    assert not any(i.startswith("endpoint:tcp:") for i in ids)
    assert not any(i.startswith("endpoint:webrtc-dc:") for i in ids)
