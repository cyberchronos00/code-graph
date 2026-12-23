# Protocol links

cg pairs a sender with the code that receives it: HTTP, channels, Nest messages, job queues,
events, bridges, and named endpoints of messaging protocols. `impact`, `reaches`, `path` and
`downstream` cross those edges in one repo and, after `cg link`, between two. `cg protocols`
lists endpoints with senders, receivers, guards and checks.

## Model

```
sender  -SENDS_TO->  endpoint:<protocol>:<name>  -RECEIVED_BY->  handler
send-side endpoint  -MATCHES_ENDPOINT->  receive-side endpoint
```

| piece | meaning |
|---|---|
| `endpoint:<protocol>:<name>` | normalised topic / subject / event / method; `${id}`, `{{id}}`, `/:id` become `{id}`. Attrs: `protocol`, `transport`, `pattern`, `side` (send, receive, both), `guards` (`[]` = known none), `namespace`, `event`, `schema`, `test_only`. A network receiver is a `message_handler` entry. |
| `SENDS_TO` | code → endpoint. `role`: send, publish, emit, request, invoke, enqueue. From tests: `TEST_CALLS` with `orig` = SENDS_TO. |
| `RECEIVED_BY` | endpoint → handler. |
| `QUEUE_ROUTES` | queue endpoint → one task. Does not propagate: a send runs that job, not every job on the queue. |
| `MATCHES_ENDPOINT` | names differ but the matcher fits. `resolved` for a wildcard or `{param}`; `heuristic` for a template fitted to a literal, or an ambiguous tie. Identical ids need no edge. |

Matching runs at the end of `cg index` and again in `cg link`. Link stats add `protocols` only
when the graphs hold these endpoints. Names in `.cg.yaml` `protocols.external` count as
`external`, not `no_receiver` / `no_sender`.

Socket.IO is directional: one endpoint per event, and every edge records `process` (`server` /
`client`). A server `emit` reaches client handlers only, and the reverse. A side with no known
process matches either. WebSocket and SSE message names use the same model:
`endpoint:ws:<path>#<type>` and `endpoint:sse:<path>#<event>`, matched by `path_hash`.

## Registry

`cg_code_graph/protocols/` holds one `Protocol`: `name`, `transport`, `ports`, URL `schemes`, a
normaliser, a `matcher`, `fanout` (every match) or most-specific-with-ties, `entry`, `guards`, `source` (`endpoint`, `adapter`, `bridges`). Plugins call `register` and the builders:

```python
from cg_code_graph.protocols import protocol_receive, protocol_send
protocol_send(builder, "mqtt", "devices/42/state", fn_id, file, line, "exact", role="publish", library="paho-mqtt")
protocol_receive(builder, "mqtt", "devices/+/state", handler_id, file, line, "exact", guards=[])
```

| matcher | rules | protocols |
|---|---|---|
| `path` | URL segments, `{param}` / `{rest*}`, one shared literal segment | http, coap |
| `path_hash` | URL path, then `#` name exact or `{param}`; a bare path still matches as a URL | ws, sse |
| `mqtt` | `/` levels, `+` one level, `#` the rest | mqtt |
| `nats` | `.` tokens, `*` one, `>` the rest | nats |
| `amqp` | same exchange, then topic key (`.` / `*` / `#`); `queue:<name>` exact | amqp |
| `glob` | `*` / `?` / `[...]` | kafka, redis-pubsub, osc, webrtc-dc |
| `template` | whole-name `{param}` | socketio, unix, pipe |
| `dotted` | `.` segments with `{param}` | pusher |
| `exact` | same name | bridges, nest-*, jobs, events, llm_tool, grpc, thrift, trpc, jsonrpc, graphql, redis-stream, tcp, udp, quic, enet, renet |
| `mcp` | `<server>/<name>`; `*` if the client omits the server | mcp_tool, mcp_resource, mcp_prompt ([AI tools](ai-tools.md)) |

## Existing kinds

`cg protocols` reads these through adapters. Node ids stay as they are; `cg link`,
`cg channels` and `cg bridges` keep their own views.

| kind | protocol | send | receive |
|---|---|---|---|
| `http` / `route` | http, ws, sse, graphql | HTTP_CALLS / TEST_HTTP | ROUTES_TO, MATCHES_ROUTE |
| `channel` / `channel_sub` | pusher | BROADCASTS_ON | SUBSCRIBES_CHANNEL |
| `message` | nest-rpc, nest-event, nest-ws, grpc | DISPATCHES | HANDLED_BY |
| `job` | bull, laravel-queue, celery | DISPATCHES, SCHEDULES | HANDLED_BY |
| `event` | laravel-event, nest-event-emitter, django-signal | DISPATCHES | LISTENED_BY / HANDLED_BY |
| `endpoint` | capacitor, react-native, flutter, pigeon, electron, tauri | SENDS_TO | RECEIVED_BY |

## Checks

A side is judged only when the graph has some endpoint of that protocol on the other side.

| check | meaning |
|---|---|
| `no_receiver` | sent; nothing here receives it |
| `no_sender` | received; nothing sends it (or the producer is outside the repos) |
| `test_sender_only` | received, sent from tests only |
| `ambiguous` | several receivers matched equally |
| `schema_mismatch` | both sides name a message type, and they differ. gRPC / Thrift endpoints record the request type from the `.proto` / `.thrift` contract. Event, message, broker and Socket.IO edges record a declared payload type: a handler parameter (Pydantic model, TypeScript DTO, `ArgOf<'Event'>`) or the static type of the `emit` / `publish` / `produce` argument |
| `no_consumer` | jobs are sent to a queue, workers of that framework run, none consumes it |
| `unguarded` | an outside-reachable receiver with no auth guard (HTTP / WS / GraphQL routes, server Socket.IO). Nest message handlers record `@UseGuards` and `APP_GUARD`; `app.useGlobalGuards()` is HTTP only. GraphQL resolvers record Nest `@UseGuards`, graphene permission decorators, strawberry `permission_classes`, Spring `@PreAuthorize` / `@Secured`, Lighthouse `@guard` / `@can` |
| `deprecated_in_use` | a GraphQL field marked `@deprecated` (SDL) or with a code-first `deprecationReason` / `deprecation_reason` that a client still requests |
| `external` | `.cg.yaml`, a third-party HTTP origin, a framework signal (`post_save`, …), or a bridge module outside the repo |

Bridge checks stay in [Web / native bridges](bridges.md): `missing_on`, `unregistered`, plus
`no_receiver` / `no_sender` / `external`.

```yaml
protocols:
  external: ["kafka:audit.*", "socketio:/#audit:*", "http:GET /status"]
  contracts: ["../idl/protos", "third_party/thrift"]   # .proto / .thrift outside the indexed root
```

## `cg protocols`

```bash
cg protocols --db combined.db
cg protocols --db combined.db --protocol socketio
cg protocols 'orders.*' --db combined.db
cg protocols --db combined.db --unmatched --side send
cg protocols --db g.db --listeners          # TCP/UDP listeners: port, exposure, bind, handler
cg protocols --db g.db --broker kafka:9092  # endpoints CONNECTS_TO that broker / host
```

`--json`: `summary`, `brokers` (broker id → endpoint counts), `endpoints` (id, kind, protocol, name, side, linked, checks, external,
guards, senders, receivers, matches, at, transport, brokers), `registry`. MCP:
`protocol_links(pattern?, protocol?, side?, unmatched?, listeners?, broker?)`.

The summary lists each broker `external:` node that an endpoint `CONNECTS_TO`. `cg path` from a producer to a consumer inserts that broker hop when the topic endpoint is attached to one.

```text
$ cg protocols --db combined.db --protocol socketio
socketio: 2 endpoint(s), 1 linked  (no_receiver 0, no_sender 0)
socketio:/orders#order:created  side: both
    sent by orders.create @ api/routes.py:40 [exact, client]
    received by worker.on_order @ worker/handlers.py:12 [exact, server]
```

`cg path "route:POST /orders" table:orders` on the `tests/protocol_fixtures` link runs route →
handler → `SENDS_TO` → `RECEIVED_BY` → `WRITES_TABLE`. Corpus numbers:
[protocol links](validation-log.md#protocol-links-shared-endpoint-model-31).

## Webhook verification

A receiver is a route a third party calls. `cg_code_graph/webhooks.py` walks the handler, two levels
of calls, and its middleware.

| result | when |
|---|---|
| verified | Stripe `constructEvent`, svix `verify`, GitHub `verify`, Twilio `validateRequest`, Shopify `webhooks.validate`, or an HMAC plus a constant-time compare (or a provider signature header), or a route middleware that verifies (see below) |
| unverified | the handler reads `Stripe-Signature`, `X-Hub-Signature-256`, `svix-signature`, … and nothing above checks it |

The same HMAC detector (`createHmac`, `hash_hmac`, `crypto.subtle.sign`, …) marks a service guard `checks.scheme: hmac` when the guard, or a helper one call down, computes a signature and compares it with a request header. `cg link` then reports `missing_header` (low) when a matched client call does not send a header that guard lists. Canonical string equality is out of scope: only the scheme and the header names are compared. See [TypeScript frameworks](ts-frameworks.md#elysia).

A verifying middleware marks the route verified. `how` names the middleware and `check` points at the verifying call (the route line when only the name is known). Signs of one:

- an alias such as `verify.<provider>.signature` or `verify-<provider>-webhook` (`.` and `-` read as `_`);
- a resolved middleware class whose name matches, also when it is reached through an alias;
- a middleware body with a known verification: an HMAC plus constant-time compare, Stripe `Webhook::constructEvent`, Twilio `RequestValidator` `validate` (`->`, `::` or `.`).

A route is never labeled `SECRET-CHECKED` and `WEBHOOK UNVERIFIED` together. A provider header read with no verifying middleware or call stays `WEBHOOK UNVERIFIED`.

`cg routes` shows a verified check as a guard and flags `WEBHOOK UNVERIFIED`. Provider events
are never `no_sender`. A signed POST from this repo is a sender of
`endpoint:webhook:<this project>:<event>`.

Framework conventions (#152):

| convention | receiver |
|---|---|
| Laravel Cashier | a controller that extends `Laravel\Cashier\Http\Controllers\WebhookController`, or a subclass of one. `handleCustomerSubscriptionCreated` receives `customer.subscription.created`; `handleInvoicePaymentActionRequired` receives `invoice.payment_action_required` (`heuristic`). The route is verified because Cashier checks the signature before those methods. A class that does not extend that controller is not a Cashier receiver |
| spatie/laravel-webhook-client | `Route::webhooks('payments/hooks', 'payments')` plus the matching `name` in `config/webhook-client.php`. The job's `handle` and the profile's `shouldProcess` receive the route. Verified when `signing_secret` is set and `signature_validator` is omitted or is `DefaultSignatureValidator`. A custom validator is verified only when that class checks a signature, and the guard is labeled `custom validator`. No validator and no secret stays unverified. A config name that is not in the file is left unbound |
| spatie/laravel-route-attributes | `#[Prefix]` / `#[Middleware]` on the class combine with the same attributes on the method. `#[Get]` / `#[Post]` / `#[Put]` / `#[Patch]` / `#[Delete]` / `#[Any]` / `#[Route]` are Laravel routes and merge with `routes/*.php` when the method and path already exist. Inline guards apply. See [PHP](php.md#route-attributes) |
| plugin RPC | `router.post("github.webhooks", handler)` (a dotted literal with no leading slash) is `POST /github.webhooks`. `router.post("/path")` and `router.post("/acme.events")` stay ordinary HTTP routes. See [TypeScript frameworks](ts-frameworks.md#express-koa-fastify-hono-elysia) |
| Kotlin `when` / Rust `match` | same event literals as `switch` / PHP `match` (`"push" ->`, `"a", "b" ->`, `Some("push") =>`, `"a" \| "b" =>`) when the subject is an event header or event field (`headers["X-GitHub-Event"]`, `event["type"]`, including `.as_str()`). A `when` / `match` on another string is not an event |
| signature constant | a class or module constant whose value is a signature header counts in that class or module, or where it is imported (`self::NAME`, `\App\Billing\Notifier::NAME`, `import { NAME }`). An unresolved name is not a header |

Cashier builds the method as `handle` plus StudlyCase of the event type after `.` is replaced with `_`. The method name does not record which separator was used. Published Stripe event types are matched back, so `invoice.payment_action_required` is not read as `invoice.payment.action.required`. A `handle<Studly>` method that matches no published type is the Studly words joined with `.`, which can hide underscores.

### Subscriptions, callbacks and drivers (#152 part B)

**Stored event names.** A sender whose event name is read from a stored subscription (`$subscription->event`, `webhook.event_type`, a `sub.events` loop, a `triggerEvent` passed from a row) sends one `endpoint:webhook:<this project>:<event>` per event the repo declares for those rows, each `heuristic` with `attrs.via = "stored subscription"` and `attrs.source` naming the list. The first of these sources that names events wins:

1. a validation list: an enum or const list named like a webhook / subscription event list, or tied to the rows by a model `$casts` entry, `Rule::enum` / `Rule::in`, `z.enum`, or an `event` / `event_type` field type (PHP, TypeScript, Python);
2. a config `events` list (`config/webhooks.php`, a TS or Python settings file that mentions webhooks);
3. seeder, factory, fixture and migration data (`'event' => 'order.paid'`, `'events' => [...]`, `->enum('event', [...])`, `->default(...)`, JSON / YAML fixtures).

A sender with no declared list keeps `{event}` (heuristic). Test files are not read as a source.

**Subscriber URLs.** An absolute URL that seed data, config or `.env.example` gives as a subscriber target (`'url' => 'https://bookstore-api.test/webhooks/orders'`, `WEBHOOK_URL=...`, a TS config object) is recorded on the sender endpoints as `attrs.subscriber_urls` (`url`, `at`). `cg link` matches each URL path against the other repos' routes with the same matcher as client calls (method `POST`) and adds a `heuristic` `MATCHES_ROUTE` from the sender endpoint to the route (`attrs.via = "subscriber url"`). Receiver endpoints on that route that carry the same event get a `heuristic` `MATCHES_ENDPOINT`. The link report lists each URL under "Webhook subscriptions paired by URL", or as `unpaired` with the reason. A paired route no longer counts as "without a client call".

**Callback URLs.** A URL built from the app's own base (`config('app.url') . '/api/webhooks/payments/' . $store->slug`, `url('/...')`, `route('webhooks.payments', $store)`, `env('APP_URL')`, TypeScript `${process.env.APP_URL}/...`, Python `settings.BASE_URL + '/...'`, an f-string or `urljoin`) that resolves to one of the app's own routes and is sent out adds `REGISTERS_CALLBACK` from the building function to that route (`attrs.body_key`, and `attrs.endpoint` when the outbound call is a known HTTP endpoint). "Sent out" is a body key such as `callback_url`, `notify_url` or `webhook_url` next to an outbound HTTP call, or the `url` of an SDK registration (`client.webhooks.create(url=...)`, `->webhooks->create(['url' => ...])`, `attrs.via = "SDK webhook registration"`). A URL on another host, a path that is not one of the app's routes, and a URL built in a helper the function only calls are not callbacks. `cg routes` shows `client: external callback (PaymentsClient::createPayment)` on the route. `cg link` lists it under "Routes called back by external parties" instead of "Backend routes without a client call", when the repo is linked as a backend or both.

**Drivers resolved at run time.** A route handler that calls `handleWebhook()` / `processWebhookRequest()` (also `processWebhook`, `handleWebhookRequest`, snake_case) on an object it does not name statically (`Gateway::driver($name)`, `$this->gateways[$row->gateway]`, a container-resolved interface) gets the implementations of that method: methods of that name in classes with an interface or base class that declares it, at most 12, plus what they call two levels down. Each gets a `heuristic` `ROUTES_TO` from the route (`via = driver`), and event comparisons inside them become `RECEIVED_BY` with `via = driver` (`heuristic`). A `constructEvent` or HMAC plus constant-time check inside an implementation marks the route verified with `how = "driver <Class>"` and `attrs.webhook.via = "driver"`; `attrs.webhook.drivers` lists the implementations. With no implementation in the repo the route is unchanged. One verifying driver marks the route verified even when another implementation does not check.

## Job queues

`cg_code_graph/jobs.py` (and `jobs_part2.py`) emit `endpoint:job:<framework>:<name>` and
`endpoint:queue:<framework>/<queue>`. A send is `SENDS_TO`; the function that runs the task is
`RECEIVED_BY`; a queue's link to the tasks routed to it is the non-propagating `QUEUE_ROUTES`.
Django / Nest / Laravel `job` nodes keep their `DISPATCHES` and entries; the endpoint twin carries
the cross-repo name. `cg link` pairs producer and worker repos by those ids.

| framework | receivers | senders | queue |
|---|---|---|---|
| celery | `@app.task` / `@shared_task` (`name=`, `queue=`), Task subclasses | `.delay` / `.apply_async` / `.s` / `.si` / `send_task("name")`; `group` / `chain` / `chord` of those signatures; `queue=` on the signature, `.set(queue=)`, `apply_async(queue=)` | `queue=` / `task_routes`; default `celery` |
| rq | `@job`, enqueued function | `Queue.enqueue`, `enqueue_call`, `@job` `.delay()` | `Queue("name")`; default `default` |
| dramatiq | `@dramatiq.actor` (`actor_name=`, `queue_name=`) | `.send` / `.send_with_options`; an actor held on `self.<attr>` | `queue_name`; default `default` |
| huey | `@huey.task` / `@huey.periodic_task` | calling the task, `task.schedule(...)` | default `huey` |
| arq | `WorkerSettings.functions` | `redis.enqueue_job("name")` / `pool.enqueue_job("name")` | `_queue_name=`; default `arq:queue` |
| bull | `new Worker` / `queue.process`, Nest `@Processor` / `@Process` / `WorkerHost`, `@OnJob`, `BaseTask` subclasses | `queue.add`, Nest `@InjectQueue` `queue.add` (also when the processor is in another repo), `jobRepository.queue({ name })`, `BaseTask.schedule` | `new Queue("name")` / `@Processor` / `@InjectQueue` |
| graphile | `taskList` `{ name: handler }` | `addJob("name")` / `quickAddJob(..., "name")` | default `jobs` |
| agenda | `agenda.define("name", handler)` | `agenda.now` / `schedule` / `every` | default `agenda` |
| bee | `new Queue("name")` + `queue.process(handler)` | `queue.createJob(...).save()` | the Queue name |
| laravel | `ShouldQueue` `handle()` | `Job::dispatch`, `Queue::push` / `Queue::pushOn`, `->onQueue` / `->onConnection`; queue names from `config()` / `env()` | `$queue` / `onQueue`; Horizon `defaults` then `environments` overlay |
| messenger | `#[AsMessageHandler]`, `MessageHandlerInterface`, `services.yaml` `messenger.message_handler` | `$bus->dispatch(new Msg)`; `TransportNamesStamp`; `#[AsMessage("transport")]` | `messenger.yaml` routing / stamp / AsMessage |
| apalis | `WorkerBuilder::new(...).build_fn(handler)` | `Storage::push` / `storage.push` | worker name; matched by job payload type |
| jms | `@JmsListener(destination=)` | `jmsTemplate.convertAndSend` / `jmsTemplate.send` | the destination |

Project wrappers: common shapes above are detected from source. Extra shapes go in `.cg.yaml`:

```yaml
jobs:
  wrappers:
    - {call: JobRunner.enqueue, framework: rq, arg: 1}
    - {decorator: OnJob, framework: bull, name: name, queue: queue}
    - {call: jobRepository.queue, framework: bull, name: name, queue: queue}
```

Worker processes come from Procfile, compose, systemd, supervisor and scripts (`celery worker -Q`,
`rq worker`, `dramatiq -Q`, `queue:work`, `messenger:consume`, `huey_consumer`, `arq`,
`graphile-worker`). A custom CLI or a Kubernetes manifest outside the repo is not a consumer; see
[limitations](limitations.md).

## Protocol index

| protocol | id | matcher | example | not covered |
|---|---|---|---|---|
| socketio | `endpoint:socketio:<ns>#<event>` | template | `sio.emit('order:created')` ↔ `@sio.on` / `socket.on` (Py, JS / TS including `.svelte` / `.vue`, Nest gateway, Dart, Kotlin, Swift, Rust, Java netty-socketio) | `connect` / `disconnect`; rooms as endpoints |
| ws | `route:WS <path>`, client `http:WS <path>`, message `endpoint:ws:<path>#<type>` | path_hash | `new WebSocketServer({path})` / Ktor `webSocket` ↔ `new WebSocket(url)` / `websockets.connect` / `tungstenite`; `switch (msg.type)` ↔ `send({ type })` | a dispatch key other than `type` / `event` / `kind` / `op`; a `noServer` upgrade whose path is not a literal, a pathname check, a path table, or a router registration |
| sse | HTTP route, `stream: sse`, event `endpoint:sse:<path>#<event>` | path_hash | `text/event-stream` or `@Sse()` ↔ `new EventSource(url)`; `event: tick` ↔ `addEventListener('tick')` | the default `message` event; an event name that is not a literal |
| signalr | `endpoint:signalr:<hub>#<method>` | template | `HubConnectionBuilder().withUrl` / `connection.on` / `invoke` | C# hub classes |
| phoenix | `endpoint:phoenix:<topic>#<event>` | template | `socket.channel('room:x')`, `channel.on` / `push` | Elixir `handle_in` |
| actioncable | `endpoint:actioncable:<channel>` | template | `consumer.subscriptions.create({ channel })` | Ruby `ApplicationCable::Channel` |
| webhook | `endpoint:webhook:<provider>:<event>` | exact; hmac/svix scheme is heuristic | `event.type === 'invoice.paid'` receives; svix `eventType` or a signed POST sends | a stored event name with no list in the repo (stays `{event}`), callback URLs built in a helper, drivers that share no interface or base class |
| worker | `<script>`, `<script>:out`, `service-worker` | exact | `new Worker('./w.ts')` ↔ `self.onmessage` | worker message types, `MessageChannel` |
| broadcastchannel | `<name>` | exact | `new BroadcastChannel(name).postMessage` | |
| postmessage | `<type>` or `*` | glob | `postMessage({type})` ↔ `event.data.type ===` | `targetOrigin` is a guard when the handler reads `event.origin` |
| extension | `<type>`, `port:<name>` | glob | `chrome.runtime.sendMessage` ↔ `onMessage` | `externally_connectable` |
| native-messaging | `<host>` | exact | `connectNative('com.app.host')` ↔ host manifest `path` | |
| unix | `<path>` | template | `UnixListener::bind(p)` ↔ `connect(p)` | abstract `\0` names, systemd socket activation |
| pipe | `<name>` | template | `CreateNamedPipe` / `mkfifo` ↔ writer `open` | |
| dbus | `<iface>.<Member>` | exact | zbus `#[interface]` ↔ `#[proxy]` | D-Bus service files |
| intent | `<component FQN>` | exact | `Intent(ctx, Foo::class.java)` ↔ `onCreate` / `onStartCommand` | extras |
| intent-action | `<action>` | exact, fan-out | `Intent("com.x.ACTION")` ↔ manifest `<action>` | `android.*` / SDK actions |
| aidl | `<pkg.IFace>.<method>` | exact | `Stub.asInterface(b).m()` ↔ `IFace.Stub` | |
| content | `<authority>` | exact | `contentResolver.query(Uri.parse("content://auth/…"))` ↔ manifest `<provider android:authorities>` | URI whose authority is not a literal or same-function local |
| messenger | `<service>`, `<service>#<WHAT>` | exact | `Messenger(binder).send(Message.obtain(null, WHAT))` ↔ `Handler.handleMessage` | WHAT that is not a literal or integer constant; a send with no `bindService` to that service |
| process | `<program>`, `<program>:out` | exact | in-repo `spawn` / `subprocess` / `artisan` / `cluster.fork` ↔ `process.on('message')` | `python -c` (a call, not a program); `cluster.fork` with no `isPrimary` / `isWorker` split |
| isolate | `<file>#<entry>`, `:out`, `:in` | exact | `Isolate.spawn` / `compute` ↔ `port.listen`; parent `childSendPort.send` after the first reply ↔ the entry's inbox | a `SendPort` that did not come from that first reply |
| xpc | `<service>`, `<Protocol>.<method>` | exact | `NSXPCConnection(machServiceName:)` ↔ `shouldAcceptNewConnection` | `Info.plist` `NSXPCListener.service()`, dependency protocols |
| darwin-notification | `<name>` | exact, fan-out | `CFNotificationCenterPostNotification` ↔ `AddObserver` | |
| tcp, udp | `endpoint:tcp:<port>`, `udp:<port>`, framing `tcp:<port>#<type>` | same port; `env:KEY` is heuristic | `listen(6379)` ↔ `connect(6379)` across the languages in `cg_code_graph/sockets.py` and `sockets_part2.py` | proof they speak on that port |
| quic | `endpoint:quic:<alpn>@<port>` | exact ALPN and port | quinn `Endpoint::server` / `connect`, aioquic `serve` / `connect`, quic-go `ListenAddr` / `DialAddr` | ALPN built at run time (`*` pairs with `*`) |
| webrtc-dc | `endpoint:webrtc-dc:<label>` | glob | `createDataChannel(label)` ↔ `ondatachannel` label check | a label that is not a literal |
| enet, renet | `<port>`, `<port>#<channel>`, `<port>#pkt<id>` | exact, heuristic | ENet `enet_host_create` / `enet_peer_send`; renet server / `send_message` | channel or packet id that is not a literal or constant |
| mdns, osc, coap, ssdp | service type, OSC address, CoAP path, SSDP USN | exact / glob / path | zeroconf `ServiceInfo` ↔ `ServiceBrowser`; `dispatcher.map` ↔ `send_message`; `NSBonjourServices` | |
| grpc | `endpoint:grpc:<pkg>.<Service>/<Method>` | contract method, case-insensitive | `.proto` `rpc` ↔ servicer class / stub call, Go `Register<Svc>Server` / `New<Svc>Client`, Java `ImplBase`, Nest `@GrpcMethod` / `ClientGrpc` | a method whose generated stub is built at run time |
| thrift | `endpoint:thrift:<stem>.<Service>/<method>` | same, including `extends` | `.thrift` service ↔ `Svc.Client` / `Processor`, Java `implements Svc.Iface` / `Svc.Client` | a client held only as an untyped value |
| rmi | `endpoint:rmi:<pkg.Interface>/<method>` | exact | Java `interface X extends Remote` ↔ `implements X` / `Naming.lookup` | a lookup name that is not a literal interface type |
| trpc | `endpoint:trpc:<dotted.path>` | exact path | `createTRPCRouter` procedure ↔ `x.post.create.useQuery`, including `lazy(() => import(...))` mounts | a lazy import whose path is not a literal |
| jsonrpc | `endpoint:jsonrpc:<method>` | exact | `addMethod("x")` / `@method` / jayson `new jayson.Method` / jsonrpsee `register_*` / LSP `textDocument/...` ↔ `.request("x")` | MCP (its own endpoints) |
| graphql | `endpoint:graphql:<Type>.<field>` | exact | SDL or graphene / strawberry / ariadne / Nest / Lighthouse / async-graphql / juniper / Spring / DGS / TypeGraphQL / Pothos ↔ Apollo `useQuery`, codegen hooks, Apollo Kotlin / iOS, graphql_flutter / Ferry | federation `_entities`; a nested selection whose parent type is unknown |
| job | `endpoint:job:<fw>:<name>` | task name | Celery `send_task("billing.charge")` ↔ `@app.task(name=)`; also RQ, Dramatiq, Huey, arq, Bull, graphile-worker, Agenda, Bee-Queue, Laravel, Messenger, apalis, Spring JMS | worker CLIs and Kubernetes manifests outside the repo |
| queue | `endpoint:queue:<fw>/<name>` | queue name | enqueue ↔ `celery -Q` / `queue:work` / `messenger:consume` / `huey_consumer` / `arq` / `graphile-worker` | |
| kafka | `kafka:<topic>` | glob | `producer.send({topic})` ↔ `subscribe`; Java / Go / C++ clients | |
| amqp | `amqp:<exchange>/<key>`, `amqp:queue:<name>` | amqp | `basic_publish` ↔ queue bound with `consume`; Java, Go, amqprs | |
| redis-pubsub | `redis-pubsub:<channel>` | glob for `PSUBSCRIBE` | `publish` ↔ `subscribe` | |
| redis-stream | `redis-stream:<key>` | exact | `xadd` ↔ `xreadgroup` | |
| mqtt | `mqtt:<topic>` | mqtt | `publish(topic)` ↔ `subscribe`; Dart, Swift, C++, Go paho | |
| nats | `nats:<subject>` | nats | `publish` / `request` ↔ `subscribe`; JetStream `js.publish` / `pull_subscribe` | |
| sqs | `sqs:<queue>` | exact | `SendMessage` / `send_message` ↔ `ReceiveMessage` / `@SqsListener` | a queue URL whose last segment is not a literal or config value |
| sns | `sns:<topic>` | exact | `Publish` ↔ subscription / Lambda | |
| eventbridge | `eventbridge:<source>/<detail-type>` | exact | `PutEvents` ↔ rule / serverless event | |
| pubsub | `pubsub:<topic>` | exact | `topic.publish` ↔ `subscription` / `subscribe` | |
| servicebus | `servicebus:<name>` | exact | `createSender` ↔ `createReceiver` | |
| eventhub | `eventhub:<hub>` | exact | producer `send` ↔ consumer client | |
| stomp | `stomp:<destination>` | mqtt | STOMP `send` / `publish` ↔ `subscribe`; `@MessageMapping` / `convertAndSend` | |
| zmq | `zmq:<endpoint>` | exact | `connect` ↔ `bind` | |
| zmq-pubsub | `zmq-pubsub:<topic>` | glob | `send_string` / `send_multipart` ↔ `SUBSCRIBE` | |

Broker and job names come from literals, constants, enums, templates (`{id}` is heuristic),
`application.yml` / `application.properties`, Helm `values.yaml` and `.env.example`. Java
(kafka-clients, Spring Kafka / AMQP, RabbitMQ Java client), Go (sarama, kafka-go,
confluent-kafka-go, amqp091-go, nats.go, paho), Rust (lapin, rdkafka, async-nats, amqprs),
Kotlin, Dart, Swift and C++ use the same ids. A repository wrapper that prefixes a topic is
followed to its callers. Nest `@MessagePattern` / `@EventPattern` over Kafka / RMQ / MQTT / NATS
are the matching broker endpoints. IaC bindings (`serverless.yml`, SAM, CDK, Terraform, KEDA)
receive the same endpoints. Each endpoint `CONNECTS_TO` the matching broker `external:` node
when the graph has one. `cg link` joins them across repos.

## GraphQL

Root fields stay `endpoint:graphql:<Query|Mutation|Subscription>.<field>`. Object-type fields are
`endpoint:graphql:<Type>.<field>` (`Book.author`). Resolvers come from JS / TS maps
(`{ Book: { author } }`), graphene `resolve_<field>` on a non-root `ObjectType`, strawberry
fields on a non-root `@strawberry.type`, Ariadne `ObjectType("Book").field("author")`, Nest
`@ResolveField` on `@Resolver(() => Book)`, Lighthouse, async-graphql / juniper, Spring for
GraphQL / Netflix DGS, TypeGraphQL and Pothos.

A named operation is `operation:graphql:<Name>`. The node `SENDS_TO` every root field and
object-type field the operation requests, including nested selections (`book { author { name } }`)
when the schema maps the parent field to that type. Operations that live only in a `.graphql` /
`.gql` document still get a node. Callers of a hand-written hook that wraps a codegen hook or
`useQuery(DOC)` send the same fields as the inner hook.

Clients also include Apollo Kotlin / Apollo iOS generated operations and graphql_flutter / Ferry.
`cg protocols` flags `unguarded` when a resolver records no auth guard, and `deprecated_in_use`
when a `@deprecated` field still has a client request.

## RPC contracts

Every `rpc` / Thrift method becomes an endpoint whether or not code implements it. Request and
response types are `schema:proto:<pkg>.<Message>` and `schema:thrift:<stem>.<Struct>` nodes.
The IDL file `DEFINES` those types; the endpoint `USES_SCHEMA` them (`role`: `request` /
`response`). Send and receive edges carry the request `schema`, so `cg protocols` can flag
`schema_mismatch` when two linked repos declare different request types for the same method.

`.proto` / `.thrift` files are read from the indexed tree, parent directories up to the git
root (the directory itself and conventional folders such as `proto`, `protos`, `idl`),
`buf.yaml` module paths, `.cg.yaml` `protocols.contracts`, and a sibling git checkout when
this root has RPC sources and no local IDL.

Go servers (`pb.RegisterGreeterServer`) and clients (`pb.NewGreeterClient`) attach to the Go
plugin's `method:` / `function:` nodes ([Go](go.md)). Java grpc-java `ImplBase` overrides,
Thrift `implements Svc.Iface` / `Svc.Client`, and RMI `extends Remote` / `Naming.lookup`
attach to `method:` / `class:` / `file:java:` nodes ([Java](java.md)). NestJS `@GrpcMethod`
handlers and `ClientGrpc` `getService` calls stay `message:grpc` nodes and also
`RECEIVED_BY` / `SENDS_TO` the matching `endpoint:grpc:` contract, with `MATCHES_ENDPOINT`
between the two.

A monorepo root with no root `package.json` / `Cargo.toml` still indexes nested JS, Rust, and
C++ services so their RPC handlers attach to the shared contract.

tRPC `lazy(() => import("./x").then(m => m.fooRouter))` mounts resolve like a static import.
A router that nothing mounts or imports is counted as `unmounted_router` and does not become
a bare root path. Client chains such as `trpc.viewer.users.delete` and `client.viewer...`
match the declared dotted path.

JSON-RPC also covers jayson `new jayson.Method({ handler })`, jsonrpsee
`register_async_method` / `register_subscription`, vscode-jsonrpc LSP / DAP methods
(`textDocument/hover`, `launch`, …), and a PHP top-level `$client->request("x")` on
`script:<file>`.

## Raw TCP / UDP sockets

`cg_code_graph/sockets.py` records `endpoint:tcp:<port>` and `endpoint:udp:<port>` from listen / bind
versus connect / send. A listener `RECEIVED_BY` its handler and stores `bind_address` plus
`exposure` (`all` / `loopback` / `specific`). A unix-socket path is `bind_address` on
`endpoint:unix:<path>`. A port read from the environment without a value is `env:<KEY>`;
`cg index` matches that name to a numbered port whose `port_envs` lists the same key, and
`cg link` repeats the match across repositories.

Part 2 (`cg_code_graph/sockets_part2.py`) adds:

- C / C++: Boost.Asio `tcp::acceptor` / `udp::socket`, Winsock `WSAStartup` with `bind` /
  `connect`, ENet, libcoap, oscpack.
- Rust: quinn, `coap-lite`, `rosc`, `mdns-sd`, renet.
- JS / TS: `RTCPeerConnection` data channels, node-osc `new Client(host, port)` /
  `new Server(port)`, `coap.createServer` routing on `req.url`.
- Python: aioquic `serve` / `connect` with `alpn_protocols`.
- Java / Kotlin: Netty `ServerBootstrap.bind` / `Bootstrap.connect`.
- Swift / PHP: SwiftNIO bootstraps, ReactPHP `SocketServer` / `Connector`, Swoole servers.
- Go: `net.Listen` / `net.Dial` (`tcp` / `udp` / `unix`), `ListenUDP`, quic-go
  `ListenAddr` / `DialAddr`.

Custom QUIC is `endpoint:quic:<alpn>@<port>`. WebRTC `iceServers` `stun:` / `turn:` URLs
become `external:stun:` / `external:turn:` nodes with `CONNECTS_TO`. `NSBonjourServices` in
`Info.plist` is an mDNS browse. `redis.conf` and indexed `.ini` / `.conf` files supply
server ports (`port 6379`, `port = 8125`). Custom framing pairs a first-byte or `type`
switch with the sender's constants as `endpoint:tcp:<port>#<type>` (heuristic).

Nest `@Processor` / BullMQ `WorkerHost` jobs record `@UseGuards` on the adapted `job` node; `cg protocols --protocol bull` prints those guards.

## Not covered yet

- `schema_mismatch` needs `schema` on both sides. An untyped `dict` / `Any` / `unknown` payload is not recorded. Field-level incompatibility with the same type name is not flagged.
- Bull / BullMQ processors list recorded guards; `unguarded` is not raised for queue jobs.
- GraphQL: a nested selection is linked only when the schema maps the parent field to an object type. Federation `_entities` / `_service` stay undeclared unless the schema lists them.
- Socket framing and ENet / renet channel ids are heuristic: a type or channel that is not a
  literal or a same-project constant stays unlinked. QUIC without a readable ALPN uses `*`.
