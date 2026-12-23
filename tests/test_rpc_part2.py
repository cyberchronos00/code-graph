"""RPC contracts part 2 (#132): Go / Java servers and clients, schema edges, Nest gRPC merge, tRPC lazy /
unmounted routers, JSON-RPC gaps. Fixtures are written from scratch in a temp dir."""
import json
import sqlite3
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cg_code_graph.indexer import index_project  # noqa: E402
from cg_code_graph.link import link_many  # noqa: E402

PROTO = textwrap.dedent("""\
    syntax = "proto3";
    package hello;
    service Greeter {
      rpc SayHello (HelloRequest) returns (HelloReply) {}
      rpc StreamHello (HelloRequest) returns (stream HelloReply) {}
    }
    message HelloRequest { string name = 1; }
    message HelloReply { string message = 1; }
""")
THRIFT = textwrap.dedent("""\
    struct Work {
      1: i32 num
    }
    service Calculator {
      i32 add(1: i32 a, 2: i32 b)
      Work ping(1: Work w)
    }
""")


def write(root: Path, files: dict) -> Path:
    for rel, body in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(textwrap.dedent(body).lstrip("\n") if isinstance(body, str) else body)
    return root


def edges(con, kind, ep):
    col, other = ("dst", "src") if kind == "SENDS_TO" else ("src", "dst")
    return {r[0] for r in con.execute(f"select {other} from edges where kind=? and {col}=?", (kind, ep))}


def node(con, nid):
    r = con.execute("select kind, attrs from nodes where id=?", (nid,)).fetchone()
    return (r[0], json.loads(r[1])) if r else (None, None)


def index(root, tmp, name="p"):
    db = tmp / f"{name}.db"
    st = index_project(root, db, name)
    return st, sqlite3.connect(db)


# ---------------------------------------------------------------- 1. Go & Java
def test_go_grpc_server_and_client(tmp_path):
    write(tmp_path, {
        "go.mod": "module example.com/hello\n\ngo 1.22\n",
        "protos/hello.proto": PROTO,
        "server.go": """
            package main
            import "google.golang.org/grpc"
            type server struct{ UnimplementedGreeterServer }
            func (s *server) SayHello(ctx context.Context, req *HelloRequest) (*HelloReply, error) { return nil, nil }
            func (s *server) StreamHello(req *HelloRequest, stream Greeter_StreamHelloServer) error { return nil }
            func main() {
              s := grpc.NewServer()
              pb.RegisterGreeterServer(s, &server{})
            }
        """,
        "client.go": """
            package main
            func ask(conn *grpc.ClientConn) {
              c := pb.NewGreeterClient(conn)
              c.SayHello(ctx, &HelloRequest{})
            }
        """,
        "other.go": """
            package main
            func helper() { println("RegisterGreeterServer is only mentioned") }
        """,
    })
    st, con = index(tmp_path, tmp_path, "go")
    ep = "endpoint:grpc:hello.Greeter/SayHello"
    assert "method:example.com/hello.server.SayHello" in edges(con, "RECEIVED_BY", ep)
    assert "function:example.com/hello.ask" in edges(con, "SENDS_TO", ep)
    # a mention without a registration is not a receiver
    assert "function:example.com/hello.helper" not in edges(con, "RECEIVED_BY", ep)
    assert st["rpc"]["grpc"]["client_calls"] >= 1


def test_java_grpc_thrift_and_rmi(tmp_path):
    write(tmp_path, {
        "protos/hello.proto": PROTO,
        "idl/calc.thrift": THRIFT,
        "src/main/java/demo/GreeterImpl.java": """
            package demo;
            public class GreeterImpl extends GreeterGrpc.GreeterImplBase {
              public void sayHello(HelloRequest req, io.grpc.stub.StreamObserver<HelloReply> obs) {}
            }
        """,
        "src/main/java/demo/GreeterClient.java": """
            package demo;
            public class GreeterClient {
              public void run(io.grpc.ManagedChannel ch) {
                GreeterGrpc.GreeterBlockingStub stub = GreeterGrpc.newBlockingStub(ch);
                stub.sayHello(null);
              }
            }
        """,
        "src/main/java/demo/CalcHandler.java": """
            package demo;
            public class CalcHandler implements Calculator.Iface {
              public int add(int a, int b) { return a + b; }
              public Work ping(Work w) { return w; }
            }
        """,
        "src/main/java/demo/CalcClient.java": """
            package demo;
            public class CalcClient {
              public void run(Calculator.Client client) { client.add(1, 2); }
            }
        """,
        "src/main/java/demo/Hello.java": """
            package demo;
            import java.rmi.Remote;
            import java.rmi.RemoteException;
            public interface Hello extends Remote {
              String sayHello() throws RemoteException;
            }
        """,
        "src/main/java/demo/HelloImpl.java": """
            package demo;
            import java.rmi.server.UnicastRemoteObject;
            public class HelloImpl extends UnicastRemoteObject implements Hello {
              public HelloImpl() throws Exception { super(); }
              public String sayHello() { return "hi"; }
            }
        """,
        "src/main/java/demo/HelloClient.java": """
            package demo;
            import java.rmi.Naming;
            public class HelloClient {
              public void run() throws Exception {
                Hello stub = (Hello) Naming.lookup("rmi://localhost/Hello");
                stub.sayHello();
              }
            }
        """,
        "src/main/java/demo/Unrelated.java": """
            package demo;
            public class Unrelated {
              public void sayHello() {}
            }
        """,
    })
    st, con = index(tmp_path, tmp_path, "jv")
    gep = "endpoint:grpc:hello.Greeter/SayHello"
    assert "method:demo.GreeterImpl.sayHello" in edges(con, "RECEIVED_BY", gep)
    assert "method:demo.GreeterClient.run" in edges(con, "SENDS_TO", gep)
    tep = "endpoint:thrift:calc.Calculator/add"
    assert "method:demo.CalcHandler.add" in edges(con, "RECEIVED_BY", tep)
    assert "method:demo.CalcClient.run" in edges(con, "SENDS_TO", tep)
    rep = "endpoint:rmi:demo.Hello/sayHello"
    assert node(con, rep)[0] == "endpoint"
    assert "method:demo.HelloImpl.sayHello" in edges(con, "RECEIVED_BY", rep)
    assert "method:demo.HelloClient.run" in edges(con, "SENDS_TO", rep)
    assert "method:demo.Unrelated.sayHello" not in edges(con, "RECEIVED_BY", rep)
    assert st["rpc"]["rmi"]["server_methods"] >= 1


# ---------------------------------------------------------------- 2. contracts & Nest
def test_schema_edges_and_mismatch_attrs(tmp_path):
    write(tmp_path, {"protos/hello.proto": PROTO, "idl/calc.thrift": THRIFT})
    _, con = index(tmp_path, tmp_path, "sc")
    kind, a = node(con, "endpoint:grpc:hello.Greeter/SayHello")
    assert kind == "endpoint" and a["schema"] == "hello.HelloRequest"
    assert node(con, "schema:proto:hello.HelloRequest")[0] == "schema"
    assert node(con, "schema:proto:hello.HelloReply")[0] == "schema"
    uses = {(r[0], json.loads(r[1] or "{}").get("role")) for r in con.execute(
        "select dst, attrs from edges where kind='USES_SCHEMA' and src=?",
        ("endpoint:grpc:hello.Greeter/SayHello",))}
    assert ("schema:proto:hello.HelloRequest", "request") in uses
    assert ("schema:proto:hello.HelloReply", "response") in uses
    assert con.execute("select 1 from edges where kind='DEFINES' and dst=?",
                       ("schema:proto:hello.HelloRequest",)).fetchone()
    assert node(con, "schema:thrift:calc.Work")[0] == "schema"
    assert con.execute("select 1 from edges where kind='USES_SCHEMA' and src=? and dst=?",
                       ("endpoint:thrift:calc.Calculator/ping", "schema:thrift:calc.Work")).fetchone()


def test_schema_mismatch_across_linked_contracts(tmp_path):
    a = write(tmp_path / "a", {
        "protos/hello.proto": PROTO,
        "server.py": """
            import grpc
            import hello_pb2_grpc
            class Greeter(hello_pb2_grpc.GreeterServicer):
                def SayHello(self, request, context):
                    return None
        """,
    })
    b = write(tmp_path / "b", {
        "protos/hello.proto": """
            syntax = "proto3";
            package hello;
            service Greeter {
              rpc SayHello (OtherRequest) returns (HelloReply) {}
            }
            message OtherRequest { string name = 1; }
            message HelloReply { string message = 1; }
        """,
        "client.py": """
            import hello_pb2_grpc
            def ask():
                stub = hello_pb2_grpc.GreeterStub(None)
                stub.SayHello(None)
        """,
    })
    index(a, tmp_path, "a")
    index(b, tmp_path, "b")
    link_many([("a", str(tmp_path / "a.db"), "backend"), ("b", str(tmp_path / "b.db"), "frontend")],
              str(tmp_path / "c.db"))
    from cg_code_graph.core.store import GraphStore
    from cg_code_graph.protocols.view import protocols
    view = protocols(GraphStore(str(tmp_path / "c.db")), protocol="grpc")
    hit = [e for e in view["endpoints"] if e["id"] == "endpoint:grpc:hello.Greeter/SayHello"]
    assert hit and "schema_mismatch" in hit[0]["checks"]


def test_out_of_root_and_configured_contracts(tmp_path):
    idl = write(tmp_path / "idl-repo", {"protos/hello.proto": PROTO})
    (idl / ".git").mkdir()
    app = write(tmp_path / "app", {
        ".cg.yaml": "protocols:\n  contracts: ['../idl-repo/protos']\n",
        "go.mod": "module example.com/app\n\ngo 1.22\n",
        "client.go": """
            package main
            func ask(conn *grpc.ClientConn) {
              c := pb.NewGreeterClient(conn)
              c.SayHello(ctx, &HelloRequest{})
            }
        """,
    })
    _, con = index(app, tmp_path, "oor")
    assert node(con, "endpoint:grpc:hello.Greeter/SayHello")[0] == "endpoint"
    assert "function:example.com/app.ask" in edges(con, "SENDS_TO", "endpoint:grpc:hello.Greeter/SayHello")
    # a sibling tree with no config and no local IDL still finds the neighbour's proto
    bare = write(tmp_path / "bare", {
        "go.mod": "module example.com/bare\n\ngo 1.22\n",
        "client.go": """
            package main
            func ask(conn *grpc.ClientConn) {
              c := pb.NewGreeterClient(conn)
              c.SayHello(ctx, &HelloRequest{})
            }
        """,
    })
    _, con2 = index(bare, tmp_path, "bare")
    assert node(con2, "endpoint:grpc:hello.Greeter/SayHello")[0] == "endpoint"
    assert idl.exists()


def test_monorepo_subproject_services(tmp_path):
    write(tmp_path, {
        "protos/hello.proto": PROTO,
        "services/js/package.json": '{"name":"svc"}',
        "services/js/server.js": """
            const grpc = require('@grpc/grpc-js');
            const protoLoader = require('@grpc/proto-loader');
            function sayHello(call, cb) { cb(null, {message: 'x'}); }
            const server = new grpc.Server();
            server.addService(pkg.Greeter.service, { sayHello });
        """,
        "services/rust/Cargo.toml": '[package]\nname="svc"\nversion="0.1.0"\nedition="2021"\n',
        "services/rust/src/lib.rs": """
            pub struct GreeterSvc;
            #[tonic::async_trait]
            impl hello::greeter_server::Greeter for GreeterSvc {
                async fn say_hello(&self, _r: ()) -> Result<(), ()> { Ok(()) }
            }
        """,
        "services/cpp/CMakeLists.txt": "cmake_minimum_required(VERSION 3.16)\nproject(svc)\nadd_library(svc server.cc)\n",
        "services/cpp/server.cc": """
            #include <grpcpp/grpcpp.h>
            class GreeterImpl final : public Greeter::Service {
             public:
              grpc::Status SayHello(grpc::ServerContext* context, const HelloRequest* req, HelloReply* reply) override {
                return grpc::Status::OK;
              }
            };
        """,
    })
    _, con = index(tmp_path, tmp_path, "mono")
    recv = edges(con, "RECEIVED_BY", "endpoint:grpc:hello.Greeter/SayHello")
    assert any("sayHello" in x for x in recv)
    assert any("say_hello" in x for x in recv)
    assert any("SayHello" in x for x in recv)


def test_nest_grpc_merge(tmp_path):
    write(tmp_path, {
        "package.json": '{"name":"nest","dependencies":{"@nestjs/common":"^10.0.0","@nestjs/microservices":"^10.0.0"}}',
        "tsconfig.json": '{"compilerOptions":{"experimentalDecorators":true,"strict":true},"include":["src/**/*.ts"]}',
        "nest-cli.json": "{}",
        "protos/hero.proto": """
            syntax = "proto3";
            package hero;
            service HeroesService { rpc FindOne (HeroRequest) returns (Hero) {} }
            message HeroRequest { int32 id = 1; }
            message Hero { int32 id = 1; }
        """,
        "src/hero.controller.ts": """
            import { Controller } from '@nestjs/common';
            import { GrpcMethod } from '@nestjs/microservices';
            @Controller()
            export class HeroController {
              @GrpcMethod('HeroesService', 'FindOne')
              findOne(data: {id: number}) { return {id: data.id}; }
              ping() { return 1; }
            }
        """,
        "src/hero.client.ts": """
            import { ClientGrpc } from '@nestjs/microservices';
            export class AppService {
              private hero: any;
              constructor(private client: ClientGrpc) {}
              onModuleInit() { this.hero = this.client.getService('HeroesService'); }
              find() { return this.hero.findOne({id: 1}); }
              other() { return this.hero.missing({id: 1}); }
            }
        """,
    })
    _, con = index(tmp_path, tmp_path, "nest")
    ep = "endpoint:grpc:hero.HeroesService/FindOne"
    assert node(con, "message:grpc:HeroesService.FindOne")[0] == "message"
    assert "method:src/hero.controller.ts#HeroController.findOne" in edges(con, "RECEIVED_BY", ep)
    assert "method:src/hero.client.ts#AppService.find" in edges(con, "SENDS_TO", ep)
    assert "method:src/hero.controller.ts#HeroController.ping" not in edges(con, "RECEIVED_BY", ep)
    assert "method:src/hero.client.ts#AppService.other" not in edges(con, "SENDS_TO", ep)


def test_cross_repo_link(tmp_path):
    server = write(tmp_path / "server", {
        "protos/hello.proto": PROTO,
        "go.mod": "module example.com/server\n\ngo 1.22\n",
        "server.go": """
            package main
            type server struct{}
            func (s *server) SayHello(ctx context.Context, req *HelloRequest) (*HelloReply, error) { return nil, nil }
            func main() { pb.RegisterGreeterServer(nil, &server{}) }
        """,
    })
    client = write(tmp_path / "client", {
        ".cg.yaml": "protocols:\n  contracts: ['../server/protos']\n",
        "go.mod": "module example.com/client\n\ngo 1.22\n",
        "client.go": """
            package main
            func ask(conn *grpc.ClientConn) {
              c := pb.NewGreeterClient(conn)
              c.SayHello(ctx, &HelloRequest{})
            }
        """,
    })
    index(server, tmp_path, "server")
    index(client, tmp_path, "client")
    link_many([("server", str(tmp_path / "server.db"), "backend"),
               ("client", str(tmp_path / "client.db"), "frontend")], str(tmp_path / "linked.db"))
    con = sqlite3.connect(tmp_path / "linked.db")
    ep = "endpoint:grpc:hello.Greeter/SayHello"
    sends = [r[0] for r in con.execute("select src from edges where kind='SENDS_TO' and dst=?", (ep,))]
    recvs = [r[0] for r in con.execute("select dst from edges where kind='RECEIVED_BY' and src=?", (ep,))]
    assert any("ask" in s for s in sends)
    assert any("SayHello" in s for s in recvs)


# ---------------------------------------------------------------- 3. tRPC
def test_trpc_lazy_unmounted_and_nested_clients(tmp_path):
    write(tmp_path, {
        "package.json": '{"name":"trpc","dependencies":{"@trpc/server":"^10.0.0"}}',
        "tsconfig.json": '{"compilerOptions":{"strict":true},"include":["**/*.ts"]}',
        "trpc.ts": """
            import { initTRPC } from '@trpc/server';
            const t = initTRPC.create();
            export const publicProcedure = t.procedure;
            export const createTRPCRouter = t.router;
        """,
        "users.ts": """
            import { createTRPCRouter, publicProcedure } from './trpc';
            export const usersRouter = createTRPCRouter({
              delete: publicProcedure.mutation(() => true),
              update: publicProcedure.mutation(() => true),
              list: publicProcedure.query(() => []),
            });
        """,
        "viewer.ts": """
            import { createTRPCRouter } from './trpc';
            import { usersRouter } from './users';
            export const viewerRouter = createTRPCRouter({ users: usersRouter });
        """,
        "payments.ts": """
            import { createTRPCRouter, publicProcedure } from './trpc';
            export const paymentsRouter = createTRPCRouter({
              charge: publicProcedure.mutation(() => 1),
            });
        """,
        "orphan.ts": """
            import { createTRPCRouter, publicProcedure } from './trpc';
            export const paymentsRouter = createTRPCRouter({
              refund: publicProcedure.mutation(() => 1),
            });
        """,
        "root.ts": """
            import { createTRPCRouter } from './trpc';
            import { viewerRouter } from './viewer';
            export const appRouter = createTRPCRouter({
              viewer: viewerRouter,
              payments: lazy(() => import('./payments').then(m => m.paymentsRouter)),
            });
            export type AppRouter = typeof appRouter;
        """,
        "client.ts": """
            declare const trpc: any;
            declare const client: any;
            export function a() { return trpc.viewer.users.delete.useMutation(); }
            export function b() { return trpc.viewer.users.update.useMutation(); }
            export function c() { return client.viewer.users.list.useQuery(); }
            export function d() { return trpc.payments.charge.useMutation(); }
            export function e() { return trpc.payments.refund.useMutation(); }
            export function f() { return trpc.viewer.users.missing.useQuery(); }
        """,
    })
    st, con = index(tmp_path, tmp_path, "tr")
    assert node(con, "endpoint:trpc:viewer.users.delete")[0] == "endpoint"
    assert node(con, "endpoint:trpc:viewer.users.update")[0] == "endpoint"
    assert node(con, "endpoint:trpc:payments.charge")[0] == "endpoint"
    # the unimported orphan must not become a bare root path
    assert node(con, "endpoint:trpc:refund")[0] is None
    assert node(con, "endpoint:trpc:charge")[0] is None
    assert "function:client.ts#a" in edges(con, "SENDS_TO", "endpoint:trpc:viewer.users.delete")
    assert "function:client.ts#b" in edges(con, "SENDS_TO", "endpoint:trpc:viewer.users.update")
    assert "function:client.ts#c" in edges(con, "SENDS_TO", "endpoint:trpc:viewer.users.list")
    assert "function:client.ts#d" in edges(con, "SENDS_TO", "endpoint:trpc:payments.charge")
    assert not edges(con, "SENDS_TO", "endpoint:trpc:payments.refund")
    assert node(con, "endpoint:trpc:viewer.users.missing")[0] is None
    assert not (st["rpc"]["trpc"].get("samples") or {}).get("lazy_router_unresolved")


# ---------------------------------------------------------------- 4. JSON-RPC
def test_jsonrpc_jayson_method_jsonrpsee_lsp_php(tmp_path):
    write(tmp_path, {
        "package.json": '{"name":"jr","dependencies":{"jayson":"^4.0.0","vscode-languageserver":"^9.0.0"}}',
        "tsconfig.json": '{"compilerOptions":{"strict":true,"allowJs":true},"include":["**/*.ts","**/*.js"]}',
        "jayson.js": """
            const jayson = require('jayson');
            function ping(args, cb) { cb(null, 'pong'); }
            function stray(args, cb) { cb(null, args); }
            const server = new jayson.Server({
              ping: new jayson.Method({ handler: ping }),
            });
        """,
        "lsp.ts": """
            import { createConnection } from 'vscode-languageserver/node';
            const connection = createConnection();
            connection.onRequest('textDocument/hover', (params) => null);
            connection.onNotification('textDocument/didOpen', (params) => {});
            connection.onRequest(HoverRequest.type, (params) => null);
            function unused() { return 'textDocument/hover'; }
        """,
        "dap.ts": """
            import { DebugSession } from 'vscode-debugadapter';
            export class Session extends DebugSession {
              launchRequest(response: any) { this.sendResponse(response); }
            }
            declare const connection: any;
            connection.onRequest('launch', (args: any) => {});
        """,
        "Cargo.toml": '[package]\nname="jr"\nversion="0.1.0"\nedition="2021"\n[dependencies]\njsonrpsee="0.24"\n',
        "src/lib.rs": """
            use jsonrpsee::RpcModule;
            pub fn build_module(module: &mut RpcModule<()>) {
                module.register_async_method("say_hello", |_, _, _| async { "lo" }).unwrap();
                module.register_subscription("sub", "subscribe", "unsubscribe", |_, _, _, _| async { Ok(()) }).unwrap();
            }
            pub fn unused() {}
        """,
        "composer.json": '{"name":"demo/jr"}',
        "client.php": """
            <?php
            // jsonrpc client
            $client->request("ping", []);
            function inside() { $client->request("inside", []); }
        """,
    })
    st, con = index(tmp_path, tmp_path, "jr")
    assert "function:jayson.js#ping" in edges(con, "RECEIVED_BY", "endpoint:jsonrpc:ping")
    assert "function:jayson.js#stray" not in edges(con, "RECEIVED_BY", "endpoint:jsonrpc:ping")
    assert edges(con, "RECEIVED_BY", "endpoint:jsonrpc:textDocument/hover")
    assert edges(con, "RECEIVED_BY", "endpoint:jsonrpc:textDocument/didOpen")
    assert edges(con, "RECEIVED_BY", "endpoint:jsonrpc:launch")
    assert "function:jr::build_module" in edges(con, "RECEIVED_BY", "endpoint:jsonrpc:say_hello")
    assert "function:jr::build_module" in edges(con, "RECEIVED_BY", "endpoint:jsonrpc:sub")
    assert "function:jr::unused" not in edges(con, "RECEIVED_BY", "endpoint:jsonrpc:say_hello")
    php_send = edges(con, "SENDS_TO", "endpoint:jsonrpc:ping")
    assert "script:client.php" in php_send
    assert "function:inside" in edges(con, "SENDS_TO", "endpoint:jsonrpc:inside")
    assert st["rpc"]["jsonrpc"]["client_calls"] >= 2


def test_jsonrpc_negative_no_library_hint(tmp_path):
    write(tmp_path, {
        "plain.js": """
            function ping() { return 1; }
            client.request('ping');
        """,
    })
    st, con = index(tmp_path, tmp_path, "neg")
    assert node(con, "endpoint:jsonrpc:ping")[0] is None
    assert not (st.get("rpc") or {}).get("jsonrpc")
