"""Built-in protocols. Adapter protocols describe node kinds cg already emitted before #31 (ids unchanged, read by
protocols/view.py); `endpoint` protocols are filled by plugins through protocol_send / protocol_receive."""
from __future__ import annotations

from . import Protocol, register
from . import matchers as M

A = "adapter"
# ---- existing kinds, adapted (no new nodes or edges)
register(Protocol("http", "tcp", "HTTP request: client endpoint http:<METHOD> <path> -> route (MATCHES_ROUTE, cg link)",
                  matcher=M.path, ports=(80, 443), schemes=("http", "https"), source=A, kinds=("http", "route"), guards=True))
register(Protocol("ws", "tcp", "WebSocket connection: client endpoint http:WS <path> (browser WebSocket, ws, Dart "
                  "web_socket_channel, Python websockets / aiohttp, Rust tungstenite) -> route:WS <path> (ws servers, "
                  "express-ws, @fastify/websocket, Hono, FastAPI / Starlette, Django Channels consumers, python "
                  "websockets, Dart shelf / WebSocketTransformer). Message names inside a connection are "
                  "endpoint:ws:<path>#<type> (dispatch key `type`)", matcher=M.path_hash, ports=(80, 443),
                  schemes=("ws", "wss"), kinds=("endpoint", "http", "route"), guards=True, directional=True))
register(Protocol("sse", "tcp", "Server-Sent Events stream: EventSource / fetchEventSource client endpoint (http:GET with "
                  "stream sse) -> a route answering text/event-stream (Nest @Sse, Hono streamSSE, EventSourceResponse). "
                  "Named events are endpoint:sse:<path>#<event>",
                  matcher=M.path_hash, ports=(80, 443), schemes=("http", "https"), kinds=("endpoint", "http", "route"),
                  guards=True, directional=True))
register(Protocol("graphql", "tcp", "GraphQL field <Type>.<field> (cg_code_graph/graphql.py): "
                  "operations (useQuery / client.query / codegen hooks / gql documents / Apollo mobile / Ferry) -> "
                  "schema resolvers (resolver maps, graphene, strawberry, ariadne, Nest, Lighthouse, async-graphql, "
                  "juniper, Spring, DGS, TypeGraphQL, Pothos)", kinds=("endpoint", "route"), guards=True))
register(Protocol("pusher", "tcp", "Pusher protocol broadcast channel (Laravel Broadcast::channel / broadcastOn -> Echo / "
                  "pusher-js subscription; MATCHES_CHANNEL; the `cg channels` view)", matcher=M.dotted, fanout=True,
                  source=A, kinds=("channel", "channel_sub")))
register(Protocol("nest-rpc", "tcp", "NestJS microservice request (ClientProxy.send -> @MessagePattern)", source=A,
                  kinds=("message",), guards=True))
register(Protocol("nest-event", "tcp", "NestJS microservice event (ClientProxy.emit -> @EventPattern)", fanout=True, source=A,
                  kinds=("message",), guards=True))
register(Protocol("nest-ws", "tcp", "NestJS WebSocket gateway message (@SubscribeMessage)", source=A, kinds=("message",),
                  guards=True))
register(Protocol("grpc", "tcp", "gRPC method <package>.<Service>/<Method> from .proto files (cg_code_graph/rpc.py): stub "
                  "call -> generated base class implementation; NestJS @GrpcMethod messages are read as grpc too",
                  kinds=("endpoint", "message"), guards=True, schemes=("grpc", "grpcs")))
register(Protocol("thrift", "tcp", "Apache Thrift method <module>.<Service>/<method> from .thrift files (cg_code_graph/rpc.py): "
                  "client call -> handler implementing the generated Iface / If", guards=True))
register(Protocol("trpc", "tcp", "tRPC procedure <path> (cg_code_graph/rpc.py): api.<path>.useQuery / .query / .mutate / "
                  "queryOptions and server-side callers -> the router's procedure resolver", guards=True))
register(Protocol("jsonrpc", "tcp", "JSON-RPC 2.0 method by name (cg_code_graph/rpc.py): client.request('x') / payloads "
                  "{jsonrpc: '2.0', method: 'x'} -> jayson / json-rpc-2.0 / vscode-jsonrpc / jsonrpcserver / jsonrpsee handlers",
                  guards=True))
register(Protocol("rmi", "tcp", "Java RMI method <interface>/<method> (cg_code_graph/rpc.py): Naming.lookup / "
                  "Registry.lookup stub call -> class implementing the Remote interface",
                  guards=True, ports=(1099,)))
register(Protocol("bull", "tcp", "Bull / BullMQ job queue (Queue.add -> @Processor / @Process, WorkerHost.process)",
                  source=A, kinds=("job",)))
register(Protocol("laravel-queue", "tcp", "Laravel queued job (dispatch / Bus / schedule -> Job::handle)", source=A,
                  kinds=("job",)))
register(Protocol("celery", "tcp", "Celery / RQ / Dramatiq task (.delay / .apply_async / send_task -> task function)",
                  source=A, kinds=("job",)))
register(Protocol("job", "tcp", "Background job / task by name, endpoint:job:<framework>:<name> (cg_code_graph/jobs.py): "
                  "enqueue (Celery .delay / send_task, RQ enqueue, Dramatiq .send, Huey, arq, Bull add, graphile-worker, "
                  "Agenda, Bee-Queue, Messenger dispatch, apalis push, JMS convertAndSend) -> the "
                  "task function; the Django / Nest / Laravel plugins' job nodes are shown with their twin's senders", matcher=M.template))
register(Protocol("queue", "tcp", "Named job queue, endpoint:queue:<framework>/<queue> (cg_code_graph/jobs.py): enqueue sites "
                  "naming the queue -> the tasks routed to it; attrs.consumers: worker processes (Procfile, compose, systemd, "
                  "supervisor, scripts); no_consumer: produced, workers known, none consumes it", fanout=True, entry=False))
register(Protocol("laravel-event", "local", "Laravel application event (event() / dispatch -> listener handle())",
                  fanout=True, entry=False, source=A, kinds=("event",)))
register(Protocol("nest-event-emitter", "local", "NestJS EventEmitter2 event (emit -> @OnEvent)", fanout=True, entry=False,
                  source=A, kinds=("event",)))
register(Protocol("django-signal", "local", "Django signal (send -> @receiver)", fanout=True, entry=False, source=A,
                  kinds=("event",), framework_senders=("django.*",)))

# ---- web / native bridges and desktop process boundaries (cg_code_graph/bridges.py: endpoint nodes with their own checks)
for _n, _t, _d in (("capacitor", "local", "Capacitor plugin method"), ("react-native", "local", "React Native / Expo native module method"),
                   ("flutter", "local", "Flutter MethodChannel method"), ("flutter-event", "local", "Flutter EventChannel stream"),
                   ("pigeon", "local", "Pigeon API method"), ("electron-ipc", "ipc", "Electron IPC channel"),
                   ("electron-preload", "local", "Electron context bridge member"),
                   ("electron-port", "ipc", "Electron MessagePort"), ("tauri", "ipc", "Tauri command")):
    register(Protocol(_n, _t, _d + " (`cg bridges`)", entry=False, source="bridges"))

# ---- endpoint protocols (protocol_send / protocol_receive; matchers run at index and link time)
register(Protocol("mqtt", "tcp", "MQTT topic (publish -> subscribe, `+` / `#` wildcards)", matcher=M.mqtt, fanout=True,
                  ports=(1883, 8883), schemes=("mqtt", "mqtts")))
register(Protocol("nats", "tcp", "NATS subject (publish / request -> subscribe, `*` / `>` wildcards)", matcher=M.nats,
                  fanout=True, ports=(4222,), schemes=("nats", "tls")))
register(Protocol("amqp", "tcp", "AMQP 0-9-1 `<exchange>/<routing key>` -> bound queues (topic `*` / `#`; fanout "
                  "`<exchange>/#`) and `queue:<name>` (default exchange)", matcher=M.amqp,
                  fanout=True, ports=(5672, 5671), schemes=("amqp", "amqps")))
register(Protocol("kafka", "tcp", "Kafka topic (produce -> consumer group subscription; regex subscriptions as globs)",
                  matcher=M.glob, fanout=True, ports=(9092,), schemes=("kafka",)))
register(Protocol("redis-pubsub", "tcp", "Redis PUBLISH -> SUBSCRIBE / PSUBSCRIBE (glob patterns)", matcher=M.glob,
                  fanout=True, ports=(6379,), schemes=("redis", "rediss")))
register(Protocol("redis-stream", "tcp", "Redis stream key: XADD -> XREAD / XREADGROUP (consumer group)", fanout=True,
                  ports=(6379,), schemes=("redis", "rediss")))
register(Protocol("sqs", "tcp", "Amazon SQS queue (SendMessage -> ReceiveMessage / @SqsListener)", fanout=True,
                  ports=(443,), schemes=("https",)))
register(Protocol("sns", "tcp", "Amazon SNS topic (Publish -> subscription / Lambda)", fanout=True,
                  ports=(443,), schemes=("https",)))
register(Protocol("eventbridge", "tcp", "Amazon EventBridge `<source>/<detail-type>` (PutEvents -> rule)", fanout=True,
                  ports=(443,), schemes=("https",)))
register(Protocol("pubsub", "tcp", "Google Pub/Sub topic (publish -> subscription)", fanout=True,
                  ports=(443,), schemes=("https",)))
register(Protocol("servicebus", "tcp", "Azure Service Bus queue or topic (sender -> receiver)", fanout=True,
                  ports=(443, 5671), schemes=("https", "amqps")))
register(Protocol("eventhub", "tcp", "Azure Event Hub (producer -> consumer)", fanout=True,
                  ports=(443, 5671), schemes=("https", "amqps")))
register(Protocol("stomp", "tcp", "STOMP destination (send / publish -> subscribe; Spring @MessageMapping)",
                  matcher=M.mqtt, fanout=True, ports=(61613,), schemes=("stomp",)))
register(Protocol("zmq", "tcp", "ZeroMQ socket endpoint (connect -> bind)", fanout=True,
                  ports=(), schemes=("tcp", "ipc", "inproc")))
register(Protocol("zmq-pubsub", "tcp", "ZeroMQ PUB/SUB topic (send -> SUBSCRIBE prefix)", matcher=M.glob, fanout=True,
                  ports=(), schemes=("tcp", "ipc")))
register(Protocol("socketio", "tcp", "Socket.IO event (<namespace>#<event>; emit -> on, both directions; python-socketio "
                  "and JS / TS socket.io servers, socket.io-client and Nest gateways, Dart / Kotlin / Swift / Rust "
                  "clients, Java netty-socketio servers)", matcher=M.template, ports=(80, 443), schemes=("ws", "wss", "http", "https"), guards=True,
                  directional=True))
register(Protocol("signalr", "tcp", "SignalR hub method (<hub>#<method>; invoke / send -> On / Hub method)",
                  matcher=M.template, ports=(80, 443), schemes=("http", "https", "ws", "wss"), directional=True))
register(Protocol("phoenix", "tcp", "Phoenix channel event (<topic>#<event>; push -> on / handle_in)",
                  matcher=M.template, ports=(80, 443), schemes=("ws", "wss", "http", "https"), directional=True))
register(Protocol("actioncable", "tcp", "Action Cable channel (<channel>; subscriptions.create -> Channel)",
                  matcher=M.template, ports=(80, 443), schemes=("ws", "wss", "http", "https"), directional=True))
register(Protocol("webhook", "tcp", "Webhook event <provider>:<event> (cg_code_graph/webhooks.py): a provider (Stripe, GitHub, "
                  "svix, Twilio, ...) posts it to a receiver route; receivers record their signature check as a guard",
                  matcher=M.webhook, fanout=True, guards=True, ports=(443,), schemes=("https",), framework_senders=("*",)))

# ---- local IPC between execution contexts of a JS / TS app (#38 part 1, cg_code_graph/local_ipc.py)
register(Protocol("worker", "local", "Web Worker / SharedWorker / service worker messages: endpoint:worker:<script> "
                  "(postMessage, comlink wrap -> the script's onmessage / expose) and <script>:out back to the page",
                  entry=False))
register(Protocol("broadcastchannel", "local", "BroadcastChannel by name: postMessage -> onmessage / message listeners "
                  "of any channel of that name", fanout=True, entry=False))
register(Protocol("postmessage", "local", "window.postMessage between windows / iframes by message type (`*`: any "
                  "type; listeners record an origin check as a guard)", matcher=M.glob, fanout=True, guards=True))
register(Protocol("extension", "local", "Browser-extension runtime messaging by message type (runtime / tabs "
                  "sendMessage -> runtime.onMessage) and `port:<name>` (runtime.connect -> onConnect)",
                  matcher=M.extension, fanout=True, guards=True))
register(Protocol("native-messaging", "ipc", "Browser native messaging host: connectNative / sendNativeMessage -> the "
                  "in-repo program its host manifest names"))

# ---- Unix domain sockets, named pipes / FIFOs, D-Bus (#38 part 2, cg_code_graph/local_sockets.py)
register(Protocol("unix", "ipc", "Unix domain socket by path: connect -> the listener bound to that path (literal, "
                  "constant, env:NAME or a {dir}/x.sock template)", matcher=M.template))
register(Protocol("pipe", "ipc", "Windows named pipe (\\\\.\\pipe\\<name>) or FIFO by name: open / connect -> the "
                  "creating server", matcher=M.template))
register(Protocol("dbus", "ipc", "D-Bus member <interface>.<member>: proxy call -> service method (zbus, dbus-next, "
                  "dasbus, dbus-python, GDBus, sd-bus); signals are sent by the service", fanout=False))

# ---- Android intents and AIDL (#38 part 3, cg_code_graph/android_ipc.py)
register(Protocol("intent", "ipc", "Android explicit intent: Intent(ctx, X::class.java) / ComponentName -> the in-repo "
                  "component's entry method (onReceive / onStartCommand / onBind / onCreate); manifest components record "
                  "their permission (or `not exported`) as a guard", guards=True))
register(Protocol("intent-action", "ipc", "Android implicit intent by action: Intent(\"com.x.ACTION\") / setAction -> "
                  "manifest intent-filter or IntentFilter receivers", fanout=True, guards=True))
register(Protocol("aidl", "ipc", "Android AIDL interface method <package.IFace>.<method>: proxy call -> the IFace.Stub "
                  "implementation"))
register(Protocol("content", "ipc", "Android content provider authority: ContentResolver query / insert / update / "
                  "delete / call of content://<authority> -> the manifest <provider>; exported / permission / "
                  "readPermission / writePermission are guards", guards=True))
register(Protocol("messenger", "ipc", "Android Messenger service: Messenger(binder).send(Message.obtain(..., WHAT)) -> "
                  "the Service Handler.handleMessage branch for that WHAT", guards=True))

# ---- XPC and Darwin notifications (#38 part 3, cg_code_graph/apple_ipc.py)
register(Protocol("xpc", "ipc", "Apple XPC: NSXPCConnection(machServiceName: / serviceName:) -> NSXPCListener "
                  "(<service>), and proxy calls of an in-repo @objc protocol -> the exported object (<Protocol>.<method>)"))
register(Protocol("darwin-notification", "ipc", "Darwin notify center: CFNotificationCenterPostNotification -> "
                  "CFNotificationCenterAddObserver by name", fanout=True))

# ---- Dart isolates (#38 part 3, cg_code_graph/dart_isolates.py)
register(Protocol("isolate", "local", "Dart isolate on an in-repo entry function: Isolate.spawn / run / spawnUri and "
                  "compute -> the entry; the entry's SendPort.send / Isolate.exit -> the spawner's ReceivePort "
                  "listener (<entry>:out); the parent sending on the SendPort the entry returned -> the entry's "
                  "ReceivePort listener (<entry>:in)"))

# ---- child processes (#38 part 3, cg_code_graph/process_runs.py process_endpoints and cg_code_graph/local_ipc.py)
register(Protocol("process", "ipc", "Child process running an in-repo program: endpoint:process:<program file or name>; "
                  "application code that starts it (subprocess / child_process / Command / Process.run) -> the "
                  "program's entry, and Node fork / utilityProcess / cluster.fork messages: child.send -> "
                  "process.on('message') (<program>), process.send -> child.on('message') (<program>:out)"))

# ---- raw sockets (#39, cg_code_graph/sockets.py): endpoint:tcp:<port> / endpoint:udp:<port> (env:<KEY> without a value)
register(Protocol("tcp", "tcp", "Raw TCP socket: connect -> listener on the same port (listen / bind vs connect; "
                  "bind address and exposure on the listener). Custom framing types are `endpoint:tcp:<port>#<type>`"))
register(Protocol("udp", "udp", "Raw UDP socket: send_to / connect -> socket bound on the same port", fanout=True))
register(Protocol("quic", "quic", "Custom QUIC protocol: `endpoint:quic:<alpn>@<port>` from quinn, aioquic and quic-go "
                  "(ALPN `*` when the source names no protocol)", fanout=True))
register(Protocol("webrtc-dc", "udp", "WebRTC data channel label: `createDataChannel(label)` -> `ondatachannel` label "
                  "check (`*` when the handler does not name a label)", matcher=M.glob, fanout=True))
register(Protocol("enet", "udp", "ENet host / peer: `enet_host_create` vs `enet_host_connect` by port; channel and "
                  "packet ids as `<port>#<channel>` / `<port>#pkt<id>` (heuristic)", fanout=True))
register(Protocol("renet", "udp", "renet netcode: server vs client by port; channel and packet ids as `<port>#<channel>` "
                  "/ `<port>#pkt<id>` (heuristic)", fanout=True))

# UDP application protocols with a shared name (#39, cg_code_graph/udp_apps.py)
register(Protocol("mdns", "udp", "mDNS / DNS-SD service type: browse -> advertise (zeroconf, bonjour, NWBrowser / "
                  "NetService, NsdManager, JmDNS, bonsoir)", fanout=True, ports=(5353,)))
register(Protocol("osc", "udp", "Open Sound Control address: send_message -> dispatcher map (address patterns as globs)",
                  matcher=M.glob, fanout=True))
register(Protocol("coap", "udp", "CoAP resource path: request -> resource (aiocoap, Californium, node-coap)", matcher=M.path,
                  ports=(5683, 5684), schemes=("coap", "coaps")))
register(Protocol("ssdp", "udp", "SSDP / UPnP search target: M-SEARCH -> advertised USN / device type", fanout=True,
                  ports=(1900,)))

# ---- AI harnesses (#66, cg_code_graph/plugins/python/aitools.py): tools the model or an MCP client calls by name
register(Protocol("llm_tool", "local", "LLM tool / function: schema offered to the model (OpenAI, Anthropic, LangChain, "
                  "Agents SDK, LlamaIndex) -> handler (decorated function, dict registry, agent-loop branch)",
                  entry_kind="llm_tool"))
for _n, _d in (("mcp_tool", "MCP tool"), ("mcp_resource", "MCP resource (URI template)"), ("mcp_prompt", "MCP prompt")):
    register(Protocol(_n, "tcp", f"{_d}: <server>/<name>; client call_tool / read_resource / get_prompt -> FastMCP / "
                      "MCPServer handler (`*/<name>` from a client that does not name the server)", matcher=M.mcp,
                      entry_kind="llm_tool", schemes=("stdio", "http", "https")))
