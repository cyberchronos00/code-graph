"""Protocol links part 3 (#112): payload schemas, broker nodes in protocols / path, Socket.IO
direction beyond python-socketio, Bull processor guards, and a hermetic multi-protocol fixture."""
import json
import sqlite3
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cg_code_graph.core.store import GraphStore  # noqa: E402
from cg_code_graph.indexer import index_project  # noqa: E402
from cg_code_graph.link import link  # noqa: E402
from cg_code_graph.protocols.view import protocols  # noqa: E402
from cg_code_graph.query import path_between  # noqa: E402
from cg_code_graph.viz import graph as G  # noqa: E402
from sample import EXTRACTOR_DEPS  # noqa: E402

FX = ROOT / "tests" / "protocol_multi_fixture"
needs_ts = pytest.mark.skipif(not EXTRACTOR_DEPS.exists(), reason="run `npm ci` in cg_code_graph/plugins/ts/extractor")


def write(root: Path, files: dict) -> Path:
    for rel, body in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(textwrap.dedent(body).lstrip("\n") if isinstance(body, str) else body)
    return root


def index(tmp_path, files, name="app"):
    write(tmp_path, files)
    db = tmp_path / f"{name}.db"
    stats = index_project(tmp_path, db, name)
    return db, stats


def edges(db, kind):
    con = sqlite3.connect(db)
    return {(r[0], r[1]): (r[2], json.loads(r[3] or "{}")) for r in con.execute(
        "select src, dst, confidence, attrs from edges where kind=?", (kind,))}


def node_attrs(db, nid):
    r = sqlite3.connect(db).execute("select attrs from nodes where id=?", (nid,)).fetchone()
    return json.loads(r[0] or "{}") if r else None


@pytest.fixture(scope="module")
def multi(tmp_path_factory):
    d = tmp_path_factory.mktemp("multi")
    db = d / "shop.db"
    stats = index_project(FX, db, "shop")
    return {"db": db, "stats": stats}


def test_multi_protocol_registry_smoke(multi):
    """gRPC + Kafka + HTTP + Socket.IO in one hermetic graph."""
    res = protocols(GraphStore(multi["db"]))
    summary = res["summary"]
    assert {"http", "kafka", "grpc", "socketio"} <= set(summary)
    assert summary["kafka"]["endpoints"] >= 1
    assert summary["grpc"]["endpoints"] >= 1
    assert summary["socketio"]["endpoints"] >= 1
    kafka = protocols(GraphStore(multi["db"]), protocol="kafka")["endpoints"]
    assert any(e["name"] == "orders.created" and e["senders"] and e["receivers"] for e in kafka)


def test_payload_schema_and_mismatch(tmp_path):
    db, _ = index(tmp_path, {
        "requirements.txt": "confluent-kafka\npydantic\n",
        "docker-compose.yml": "services:\n  kafka:\n    image: bitnami/kafka:3\n    ports: ['9092:9092']\n",
        ".env.example": "KAFKA_URL=kafka:9092\n",
        "app/__init__.py": "",
        "app/models.py": """
            from pydantic import BaseModel
            class OrderCreated(BaseModel):
                sku: str
            class OrderShipped(BaseModel):
                sku: str
        """,
        "app/bus.py": """
            from confluent_kafka import Consumer, Producer
            from app.models import OrderCreated, OrderShipped
            producer = Producer({"bootstrap.servers": "kafka:9092"})
            def publish():
                payload: OrderCreated = OrderCreated(sku="a")
                producer.produce("orders.created", payload)
            def handle(msg: OrderShipped):
                consumer = Consumer({"bootstrap.servers": "kafka:9092", "group.id": "g"})
                consumer.subscribe(["orders.created"])
                return msg.sku
        """,
    })
    send = edges(db, "SENDS_TO")
    recv = edges(db, "RECEIVED_BY")
    sent = [a.get("schema") for (s, d), (_c, a) in send.items() if d == "endpoint:kafka:orders.created"]
    got = [a.get("schema") for (s, d), (_c, a) in recv.items() if s == "endpoint:kafka:orders.created"]
    assert "OrderCreated" in sent
    assert "OrderShipped" in got
    ep = {e["name"]: e for e in protocols(GraphStore(db), protocol="kafka")["endpoints"]}
    assert "schema_mismatch" in ep["orders.created"]["checks"]
    assert ep["orders.created"]["schemas"]["sent"] == ["OrderCreated"]
    assert ep["orders.created"]["schemas"]["received"] == ["OrderShipped"]


@needs_ts
def test_nest_event_argof_schema(tmp_path):
    db, _ = index(tmp_path, {
        "package.json": '{"name":"ev","dependencies":{"@nestjs/core":"10.0.0","@nestjs/common":"10.0.0","@nestjs/event-emitter":"2.0.0"}}',
        "tsconfig.json": '{"compilerOptions":{"experimentalDecorators":true,"strict":true},"include":["src"]}',
        "src/events.ts": """
            import { Injectable } from '@nestjs/common';
            import { OnEvent, EventEmitter2 } from '@nestjs/event-emitter';
            type ArgOf<T extends string> = { name: T };
            @Injectable()
            export class Bus {
              constructor(private readonly events: EventEmitter2) {}
              publish() {
                const payload: ArgOf<'stock.reserved'> = { name: 'stock.reserved' };
                this.events.emit('stock.reserved', payload);
              }
              @OnEvent('stock.reserved')
              onReserved(payload: ArgOf<'stock.reserved'>) {
                return payload.name;
              }
            }
        """,
    })
    listened = edges(db, "LISTENED_BY")
    dispatched = edges(db, "DISPATCHES")
    recv = [a.get("schema") for (s, d), (_c, a) in listened.items() if "stock.reserved" in s]
    sent = [a.get("schema") for (s, d), (_c, a) in dispatched.items() if "stock.reserved" in d]
    assert any(x and "ArgOf" in x for x in recv + sent)


def test_broker_nodes_protocols_and_path(multi):
    st = GraphStore(multi["db"])
    conn = edges(multi["db"], "CONNECTS_TO")
    brokers = [d for s, d in conn if s == "endpoint:kafka:orders.created" and d.startswith("external:")]
    assert brokers
    res = protocols(st)
    assert res["brokers"]
    grouped = protocols(st, broker=brokers[0].split(":")[-1])
    assert grouped["endpoints"]
    assert all(any(brokers[0] == b or brokers[0].split(":")[-1] in b for b in e.get("brokers") or [])
               for e in grouped["endpoints"])
    path = path_between(st, "publish_created", brokers[0])
    assert path
    assert any(h["kind"] == "CONNECTS_TO" and h["to"] == brokers[0] for h in path)
    hop = path_between(st, "publish_created", "handle_created")
    assert hop
    assert any(h["kind"] == "CONNECTS_TO" and str(h["to"]).startswith("external:") for h in hop)


def test_viz_edges_carry_protocol(multi):
    g = G.build(GraphStore(multi["db"]), "path", ["publish_created", "handle_created"])
    assert g["edges"]
    assert any(e.get("protocol") == "kafka" for e in g["edges"])
    js = (ROOT / "cg_code_graph" / "viz" / "static" / "app.js").read_text()
    html = (ROOT / "cg_code_graph" / "viz" / "static" / "index.html").read_text()
    assert "PROTO_EDGE" in js and "colourBy" in js
    assert 'id="edgecolour"' in html


def test_socketio_direction_python_and_ts(multi):
    rb = edges(multi["db"], "RECEIVED_BY")
    st = edges(multi["db"], "SENDS_TO")
    rec = [a for (s, d), (_c, a) in rb.items() if s == "endpoint:socketio:/#order:created"]
    assert rec and rec[0].get("process") == "server"
    sent = [a for (s, d), (_c, a) in st.items() if d == "endpoint:socketio:/#order:created"]
    assert sent and sent[0].get("process") == "server"


@needs_ts
def test_socketio_direction_typescript(tmp_path):
    db, _ = index(tmp_path, {
        "package.json": '{"name":"sio","dependencies":{"socket.io":"4.7.0","socket.io-client":"4.7.0"}}',
        "tsconfig.json": '{"compilerOptions":{"strict":true},"include":["src"]}',
        "src/server.ts": """
            import { Server } from 'socket.io';
            const io = new Server();
            io.on('connection', (socket) => {
              socket.on('chat', (data) => { io.emit('chat', data); });
            });
        """,
        "src/client.ts": """
            import { io } from 'socket.io-client';
            const socket = io('http://localhost');
            socket.on('chat', (data) => { console.log(data); });
            export function say(text: string) { socket.emit('chat', text); }
        """,
    })
    rb = edges(db, "RECEIVED_BY")
    st = edges(db, "SENDS_TO")
    assert any(a.get("process") == "server" for (s, d), (_c, a) in rb.items() if s.endswith("#chat"))
    assert any(a.get("process") == "client" for (s, d), (_c, a) in st.items() if d.endswith("#chat"))
    view = {e["name"]: e for e in protocols(GraphStore(db), protocol="socketio")["endpoints"]}
    assert view["/#chat"]["linked"]




@needs_ts
def test_bull_processor_guards(tmp_path):
    db, _ = index(tmp_path, {
        "package.json": '{"name":"jobs","dependencies":{"@nestjs/core":"10.0.0","@nestjs/common":"10.0.0","@nestjs/bullmq":"10.0.0","bullmq":"5.0.0"}}',
        "tsconfig.json": '{"compilerOptions":{"experimentalDecorators":true,"strict":true},"include":["src"]}',
        "src/stock.processor.ts": """
            import { Processor, WorkerHost } from '@nestjs/bullmq';
            import { UseGuards } from '@nestjs/common';
            class ApiKeyGuard {}
            @Processor('stock')
            @UseGuards(ApiKeyGuard)
            export class StockProcessor extends WorkerHost {
              async process(job: unknown) { return job; }
            }
        """,
    })
    jobs = [r[0] for r in sqlite3.connect(db).execute("select id from nodes where kind='job'")]
    assert jobs
    attrs = node_attrs(db, jobs[0])
    assert "ApiKeyGuard" in (attrs.get("guards") or [])
    view = protocols(GraphStore(db), protocol="bull")["endpoints"]
    assert view and any("ApiKeyGuard" in (e.get("guards") or []) for e in view)
