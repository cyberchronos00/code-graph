# How we validate

Public-project checks, not a tutorial. Each area was indexed from a shallow clone (default
branch, October 2026) with `python -m cg_code_graph.cli index <repo>` on one 8-core Linux box. Wall
time includes a cold extractor cache, not a one-off `dart compile exe`.

A **spot check** is 20 routes (or every route when there are fewer) sampled from the graph and
compared by hand with the cited source line: method, full path (every prefix), parameters, and
handler symbol. A pass means those rows match. Gaps sit next to the table that produced them.

Full scoreboards, timings and the "other corpora unchanged" notes are in
[Validation log](validation-log.md). This page is the method plus one headline per area.

## Headlines

| area | headline | log |
|---|---|---|
| Django / Python | 7 apps; sampled routes 20/20 (saleor is GraphQL: 9 routes, resolvers are endpoints) | [Django](validation-log.md#django--python) |
| Flutter / Dart | 5 apps; flutter/samples 12/12 HTTP and 13/13 go_router routes; lichess 18/20 | [Flutter](validation-log.md#flutter--dart) |
| Laravel channels | UNIT3D, koel, invoiceninja, pixelfed, coolify: publishers matched each `ShouldBroadcast` event | [Channels](validation-log.md#laravel-broadcasting-and-tests) |
| Laravel tests | TEST_HTTP spot check 40/40 (10 per app) | same section |
| Nuxt | breeze-nuxt and elk, no `npm install`, no `.nuxt` | [Nuxt](validation-log.md#nuxt-layouts-and-clean-checkouts) |
| Presets / guards | `cg starters` and `cg routes --unguarded`, no `.cg.yaml` | [Presets](validation-log.md#presets-starter-queries-and-route-guards) |
| Monorepo | one index per app (`immich/server`, `cal.com/apps/web`, …) | [Monorepo](validation-log.md#monorepo-apps) |
| Generated files | Capacitor copies and OpenAPI / protoc output excluded; `cg coverage` lists them | [Generated](validation-log.md#generated-and-copied-files) |
| Platforms | ripgrep, alacritty, libuv, curl, dart-lang/http, localsend, social-app | [Platforms](validation-log.md#platform-specific-code) |
| Kotlin / Swift | heuristic calls, then scip-java and the Swift index store | [Kotlin](validation-log.md#kotlin), [Swift](validation-log.md#swift) |
| Spring | spring-petclinic: 17/17 heuristic routes (PetController class prefix included). Exact-mode figures are from the original run (scip-java 0.13.1, JDK 21, `--build-tool=maven`, which runs `mvn clean verify -DskipTests` and cleans build caches), not re-measured in this tree: 50/50 Java files in the index, 364 definitions matched and 4 unmatched. A sample of 20 heuristic `CALLS` edges, sorted by source then target, agrees with the exact edges on 19; the full heuristic call set the exact layer compares agrees on 324 of 328 (precision 0.988, recall 0.973) | [Java](java.md#spring) |
| C# / ASP.NET Core | Heuristic routes, guards, EF Core tables, hosted services, and tests on `examples/bookstore-aspnet` (hermetic). Exact vs heuristic precision on a public corpus such as `dotnet/eShop` is not measured here: this tree was indexed without the .NET SDK or scip-dotnet. The synthetic SCIP fixture `tests/csharp_exact_fixture` covers definition mapping and replacement of heuristic calls in covered files | [C#](csharp.md#aspnet-core) |
| Bridges | Capacitor, React Native, Flutter, Cordova, Pigeon, Electron, Tauri | [Bridges](validation-log.md#web--native-bridges) |
| Protocols | Socket.IO, WS/SSE, webhooks, IPC, sockets, gRPC, GraphQL, jobs, brokers | [Protocols](validation-log.md#protocol-links-shared-endpoint-model-31) |
| TS frameworks | immich, Nest samples, Ghost, dub, Next examples, realworld `cg link` | [TS frameworks](validation-log.md#typescript--javascript-frameworks) |
| External | Prisma / ORM datasources, third-party HTTP hosts, cloud SDKs | [External](validation-log.md#external-systems-40) |
| Attack surface (#47) | 12 corpora; recall 2 of 11 documented items on juice-shop, NodeGoat, DVWA; sampled precision per finding type; `unguarded` cut by 82% to 97.5% on netbox, outline and the cal.com web app in part 2d, with juice-shop's 4 true positives kept; 1 wrong redaction and 1 unredacted doc comment found and fixed. Hermetic fixtures in `tests/surface_proto_fixture` cover hardcoded LDAP / SMTP / SNMP / SSH credentials, plaintext LDAP / SMTP / FTP / SNMP / Modbus, TLS and SSH verification off, LDAP / DNS / HTTP input, unverified webhooks and unguarded routes across Python, TypeScript, PHP and Rust; outputs never contain the fixture secret strings | [Attack surface](validation-log.md#attack-surface-47) |
| External systems: mail, SMS, push, infra (#42 part 3) | 6 corpora, no new external nodes or edges from 3a / 3b (no matched SDK in use); index time +26% (outline) and +31% (cal.com `apps/web`) over three runs, from the 2a / 2b passes | [Mail / SMS / push / infra](validation-log.md#mail--sms--push--infra-sdks-42-parts-3a-and-3b) |
| AI tools | MCP / LLM tool endpoints on public harnesses | [AI tools](validation-log.md#ai-harnesses-llm-tools-mcp-servers-and-agents-66) |
| Parity | Bitwarden and Element X, name match and `--structure` | [how far to trust missing](parity.md#how-far-to-trust-missing) |

## How to read a gap

- A handler marked external (Django `LoginView`, allauth) was compared and left unresolved on
  purpose.
- `{?}` in a path is a setting or f-string cg did not evaluate (netbox `BASE_PATH`).
- A route count that matches the decorator count is a census, not a spot check. The spot check
  is the hand sample.
- Exact mode (Kotlin scip-java, Swift index store) is a second index of the same ids. Heuristic
  edges that the compiler does not confirm stay in the log's precision / recall note.

## More log sections

These are the same runs, split by change. Open the log for the table.

| topic | log |
|---|---|
| Overrides, inherited specs, class hierarchy | [Overrides](validation-log.md#overrides-in-tests--reaches-inherited-specs-typescript-class-hierarchy) |
| Receiver types, interfaces, container bindings | [Receivers](validation-log.md#receiver-types-on-inherited-calls-in-kotlin-swift-dart-and-php-62) |
| Swift selectors and tests | [Selectors](validation-log.md#swift-selectors-static-vs-instance-sdk-receivers-70), [Swift Testing](validation-log.md#swift-testing-xctest-and-kotlin-test-cases-71) |
| Sockets, gRPC, Thrift, tRPC, JSON-RPC | [Sockets](validation-log.md#raw-tcp--udp-sockets-and-udp-application-protocols-39), [gRPC](validation-log.md#grpc-services-from-proto-contracts-33) |
| GraphQL, job queues, brokers | [GraphQL](validation-log.md#graphql-root-fields-34-part-1), [Jobs](validation-log.md#job-queues-celery-rq-dramatiq-bull-laravel-messenger-36), [Brokers](validation-log.md#message-brokers-kafka-amqp-redis-mqtt-nats-35-part-1) |
| Webhooks and local IPC | [Receivers](validation-log.md#webhook-receivers-37-part-1), [Senders](validation-log.md#webhook-senders-37-part-2), [IPC](validation-log.md#local-ipc-in-js--ts-38-part-1) |
| Plain JavaScript, C macros | [JS](validation-log.md#plain-javascript-without-tsconfig--jsconfig-136), [C/C++](validation-log.md#cc-file-level-macro-statements-and-lock-annotations-131) |
| Datasources and HTTP hosts | [Prisma](validation-log.md#prisma-datasources-as-external-systems-41), [HTTP hosts](validation-log.md#third-party-http-hosts-as-external-nodes-42-part-1), [Cloud SDKs](validation-log.md#cloud--saas-sdks-as-external-nodes-42-part-2) |
| External connections remaining languages (#42) | Hermetic fixtures in `tests/external_fixture/http42`, `sdk42-*` and `link42-*`: third-party HTTP hosts for TS, Dart, Kotlin, Swift, Python, PHP and Rust; native S3 / SQS / Secrets Manager / GCS / FCM / OpenAI; `cg link` own-API matching; SSRF / plaintext / hardcoded-key marks. Public-corpus numbers for these languages are not re-measured here |
| External connections: remote access and file transfer (#43) | Hermetic fixture `tests/external_fixture/remote43`: SSH exec, SFTP upload, FTP and FTPS, SMB, command-line `scp` / `rsync`, disabled host-key check, literal password, UNC / fstab mount heuristic, inventory-only RDP (`xfreerdp`) and VNC (noVNC). Public-corpus numbers for ansible, fabric, paramiko, nextcloud, electerm and noVNC are not re-measured here |
| External connections: email SMTP / IMAP / POP3 (#44) | Hermetic fixture `tests/external_fixture/mail44`: Laravel SMTP mailer with mailable / route / job, Symfony `MAILER_DSN`, Django `EMAIL_HOST` + `send_mail`, nodemailer (STARTTLS, implicit TLS, `ignoreTLS` / `rejectUnauthorized: false`), smtplib, lettre (`relay`, `starttls_relay`, `builder_dangerous`), Jakarta Mail and Spring, PHPMailer, pear/net_smtp, IMAP / POP3 clients with mailbox `INBOX`. Public-corpus numbers for roundcube, nextcloud/mail, saleor, netbox, outline, documenso and lettre examples are not re-measured here |
| External connections: directory and authentication (#45) | Hermetic fixture `tests/external_fixture/dir45`: PHP `ext-ldap` bind / search (StartTLS, literal and env bind passwords, anonymous bind, disabled cert check, unescaped filter), Socialite, php-saml, dapphp/radius; Python ldap3 / python-ldap, django-auth-ldap, pyrad, requests-kerberos, authlib OIDC (including `checks: none`), python3-saml; TS ldapts, openid-client, radius; Java UnboundID, JNDI lookup with input, TinyRadius, Spring LDAP / OAuth2 client; Rust ldap3 client versus an inbound `lldap` listener. Login routes reach the directory / IdP through `reaches`. Public-corpus numbers for authentik, freeipa, nextcloud, roundcube, outline and lldap are not re-measured here |
| External connections: network, telemetry and device protocols (#46) | Hermetic fixture `tests/external_fixture/net46`: Python dnspython / pysnmp / SysLogHandler / statsd / OTLP / graypy / ntplib / pymodbus / asyncua / BAC0 / slixmpp; TS dns.promises, net-snmp, winston-syslog, hot-shots, OTLP, node-opcua, modbus-serial, JsSIP, `@xmpp/client`; PHP `dns_get_record`, ext-snmp, net-snmp CLI via `Process`, Monolog syslog / GELF, league/statsd, `config/logging.php`; Java dnsjava, SNMP4J, logback.xml, dogstatsd, OTLP, j2mod, Eclipse Milo; Rust hickory-resolver, snmp, cadence, OTLP, tokio-modbus, opcua; C c-ares / net-snmp / open62541 / libmodbus; Dart `dart_snmp` / `modbus_client`; Swift `swift-otel`; shell `snmpwalk` / `dig`; `logging.yaml` and `OTEL_EXPORTER_OTLP_ENDPOINT` / `STATSD_HOST`. SNMP v2c literal community (location only), `--transport udp` and the TCP / UDP split. Public-corpus numbers for librenms, home-assistant/core, opentelemetry-demo and statsd examples are not re-measured here |

## Re-run

```bash
cg index <repo> --db out/check.db
cg coverage --db out/check.db
cg routes --unguarded --db out/check.db
cg protocols --unmatched --db out/check.db
```

Language pages link the log section for their numbers. A census (decorator count equals route
count) is not a spot check; the spot check is the hand sample.

## Indexing speed (#123)

Cold `cg index` wall times on a 4-core Linux VM, `CG_NO_CACHE=1`. The source tree for "this repository" is a clean `main` checkout so both indexers see the same files. Graph equality compares node ids, kinds, docs, attrs, and edge tuples (`cg_code_graph.core.graph_diff`). External clones named in the issue (netbox, immich, koel, elk, nowinandroid) were not run on this VM.

`main` already records `stats.timings` and runs per-file extraction with `CG_JOBS`. This change adds `--jobs`, compact sorted attrs JSON, a path-normalization cache, and the graph-diff helper. On this VM the remaining work does not move the repo wall time: `resolve` is 86.7 s of a 117 s `CG_JOBS=1` index.

| tree | `main` `CG_JOBS=1` wall s | this change `CG_JOBS=1` wall s | this change default `CG_JOBS` wall s | graph `CG_JOBS=1` vs default | graph vs `main` |
|---|---|---|---|---|---|
| this repository (`/tmp/cg-main`) | 116.507 | 116.952 | 123.960 | identical (fixed redact salt) | identical (fixed redact salt) |
| synthetic 81-file Python tree | 0.444 | 0.446 | 0.474 | identical | identical |
| `examples/bookstore-django` | 0.518 | 0.518 | 0.555 | identical | identical |
| `examples/bookstore-web` | 1.419 | 1.415 | 1.400 | identical | identical |
| `examples/bookstore-api` | 0.656 | 0.621 | 0.602 | identical | identical |
| `examples/bookstore-android` | 0.409 | 0.418 | 0.409 | identical | identical |
| `examples/bookstore-flutter` | 0.444 | 0.456 | 0.449 | identical | identical |
| `examples/bookstore-go` | 0.419 | 0.430 | 0.425 | identical | identical |
| `examples/bookstore-spring` | 0.465 | 0.475 | 0.476 | identical | identical |

Three `CG_JOBS=4` indexes of this repository with a fixed redact salt produced identical graphs.

`stats.timings` on the `CG_JOBS=1` repo index: `discover` 0.633 s, `parse_extract` 8.552 s, `resolve` 86.729 s, `framework` 11.226 s, `db_write` 0.532 s, `completeness` 6.346 s, `starters` 0.246 s, `total` 114.407 s. Python `parse_extract` was 5.979 s. `cg index --profile` prints that breakdown and a cProfile hotspot list. `tests/test_index_speed.py` checks timings, `--profile`, graph equality (`CG_JOBS=1` vs `4`) on the bookstore examples, and determinism.
