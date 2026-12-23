# External systems

A Postgres server, Redis, SMTP, LDAP, SFTP or S3 bucket is one node. The address usually lives
in configuration, not in the call.

```
code -CONNECTS_TO-> external:<protocol>:<target>
external -CONFIGURED_BY-> env:<KEY> | config:<key>
external -CREDENTIAL_FROM-> env:<KEY>          # where the secret is, never its value
```

`target` is `host:port` when a literal, a DSN, `.env.example` or a compose service names it;
`config:<module>.<setting>` for a settings dict aimed at the local machine; otherwise
`env:<KEY>`. After `cg link`, two repos that name the same address share the node.

| source | what becomes a node |
|---|---|
| Laravel `config/database.php` | the default connection, connections models use, custom connections. Unused framework templates are skipped |
| `READS_ENV` prefixes | `DB_*`, `DATABASE_URL`, `REDIS_*`, `MAIL_*` (only when the mailer is smtp), `MONGO*`, `AMQP_*`, `LDAP_*`, `S3_*`, `KAFKA_*`, … |
| Python `*settings*` / `*config*` | Django `DATABASES` / `CACHES`, `DATABASE_URL`, `CELERY_BROKER_URL`. sqlite and local-memory caches are not network systems. `CACHES` `LOCATION` built with an f-string, `.format`, or `REDIS.get("HOST")` / `REDIS["HOST"]` resolves through the `REDIS` dict |
| `.env.example` and compose | non-secret values; compose services with a known image (postgres, redis, kafka broker images, …). A broker no client mentions is still listed, with no CONNECTS_TO. Compose files in `../docker/` and ancestor directories inside the git / workspace bound are read when the indexed root has none of its own, or in addition to the root files |
| client constructors | Python (`psycopg`, `redis`, `pymongo`, `pika`, `boto3`, …) and Node (`pg`, `ioredis`, `mongoose`, `amqplib`, `knex`, …). A localhost default is not a system. Node options follow a function return (`const { redis } = getEnv(); new Redis(redis)`), a caller-built object (`createTransport(options)`), and a class-validator env DTO (`plainToInstance` / `validateSync`, then `dto.REDIS_HOST` in another function) |
| ORM datasources | Prisma `datasource` (including a schema in a sibling workspace package or at a `package.json` `prisma.schema` path that stays inside the git / workspace bound), TypeORM `DataSource`, Drizzle `dbCredentials`, MikroORM `defineConfig` / `MikroORM.init`, Sequelize `new Sequelize`, Mongoose `connect`, SQLAlchemy `create_engine` / `create_async_engine`, Django `DATABASES` tables, Laravel tables on `$connection`, PHP `new PDO` (literal DSN, a local variable, `env()` / `getenv()`, or `config()`), Spring `spring.datasource.url` plus `spring.data.redis` / `spring.mail` / Mongo / Kafka / Rabbit, Rails `config/database.yml`, Helm `values.yaml` host / URL keys, Terraform `aws_db_instance` / `aws_s3_bucket` (and the other resources listed below). sqlite / H2 / HSQLDB / Derby are skipped. The one SQL system in a repo is attached to ORM tables that name none (`via: sole <protocol> system`); Mongoose collections attach to the one MongoDB system |
| Redis / Elasticsearch | literal key prefixes and `KEY_PREFIX` / `ELASTICSEARCH_INDEX_PREFIX` on `attrs.key_prefixes` / `attrs.indices`. Prefixes need a Redis / cache client in the file (an import or call, not a comment). Short or generic namespaces (`id:`, `cd:`, `email:`) and bare product-name tokens are dropped. A key built in a helper (`return "cache:user:" + id`, `format`, f-string, template) still counts when the caller passes the helper result or a variable holding it. Elasticsearch index names come from `index=` / `index:`, `indices` / `aliases`, client builders, and `INDEX` / `INDEX_NAME` constants in JS/TS, Python, PHP, Go and Java |
| HTTP and SDKs | `external:http(s):<host>:<port>` for a real other-origin host from TypeScript `fetch` / axios / Node HTTP, PHP `Http` / Guzzle, Dart `http` / Dio, Kotlin Ktor / OkHttp / Retrofit, Swift URLSession / Alamofire, Python `requests` / `httpx` / `aiohttp` / `urlopen`, and Rust `reqwest`. A literal host is `origin_kind` `other`. A third-party base read from env (`PARTNER_URL`) uses the `.env.example` sample host when present, otherwise `env:<KEY>`. Own-API keys (`API_URL`, `APP_URL`, `BASE_URL`, …) stay client endpoints so `cg link` still matches the app's routes. `CONNECTS_TO` carries `op` (`GET /v1/charges`). Authorization / API-key headers become `CREDENTIAL_FROM env:<KEY>`; a key written in the code is `credential_literal` (the value is never stored). Plain `http://` is `tls=false`. SDKs: `external:s3:<bucket>`, `gcs`, `azure-blob`, `aws:<service>`, `saas:<provider>` (`stripe`, the mail / SMS APIs `sendgrid`, `mailgun`, `postmark`, `resend`, `twilio`, `vonage`, `messagebird`, `plivo`, and the push services `apns`, `webpush`, `expo-push`; SES is `aws:ses`, KMS is `aws:kms[:key]`), `gcp:<service>[:resource]` (`fcm`, `firestore[:collection]`, `firebase-rtdb`, `firebase-auth`, `secretmanager[:secret]`, `kms`), `azure:keyvault[:vault-host]`, `k8s:<api-group>`, `docker:<socket-or-host:port>`, `llm:<provider>` (from `attrs.llm_calls`; an agent `model=` is `USES_MODEL` to that node). Rust `aws-sdk-*` / `async-openai`, Kotlin AWS SDK / Firebase Android, Swift Soto / Firebase iOS, and Dart `firebase_*` use the same ids. Loopback and `${host}` stay unattached. Test-only callers are left out |
| Laravel disks / django-storages | `s3` / `gcs` / `azure` disks, and Laravel `sftp` / `ftp` / `ftps` disks from `config/filesystems.php` (`external:sftp:…`, `external:ftp:…`, `external:ftps:…`). `Storage::disk` / `Storage::` and `default_storage.save` connect to that disk |
| Remote access and file transfer | `external:ssh\|sftp\|scp\|ftp\|ftps\|tftp\|smb\|telnet\|rdp\|vnc:<target>`. Libraries and command lines below. `CONNECTS_TO` `op` is `exec`, `upload`, `download`, `list` or `mount`. SSH family attrs: `host_key_check` (`on` / `off` / `unknown`) and `auth` (`password` / `key` / `agent`). Plain FTP, Telnet, TFTP and SMBv1 are `plaintext`. A password written in the code is `credential_literal` (the value is never stored). A private-key path that lives in the repo is `key_from_repo`. **RDP / VNC are inventory only**: the client library or launcher (`noVNC` `new RFB(el, url)`, Guacamole, FreeRDP / `xfreerdp /v:host`, `libvncclient`) and the target source are recorded; session traffic is not modelled. UNC paths (`\\server\share\x`) and `/mnt/…` paths whose CIFS mount is in a repo `fstab` or compose file, used through plain file APIs, are heuristic SMB nodes |
| Email (SMTP, IMAP, POP3) | `external:smtp\|imap\|pop3:<target>`. Implicit TLS records `scheme` `smtps` / `imaps` / `pop3s` and `tls_mode` `implicit`; STARTTLS is `starttls`; a clear session is `none` (`plaintext`). `CONNECTS_TO` `op` is `send`, `fetch` or `idle`. Laravel `Mail::to()->send(new X)`, notifications `via()` `mail`, Django `send_mail`, nodemailer `sendMail`, lettre and Jakarta Mail send sites connect to the configured relay, and the mailable class does too, so `impact` on the relay lists the route, job, command and mailable. IMAP / POP3 mailbox names (`INBOX`) are `resource`. `builder_dangerous`, `ignoreTLS`, `rejectUnauthorized: false` set `tls_verify` false. A password written in the code is `credential_literal` (location only). A tenant-chosen mailer or a DSN assembled from several keys is heuristic. `cg external --protocol mail` lists SMTP / IMAP / POP3 together with API mail providers (SES, SendGrid, Mailgun, Postmark) |
| Directory and authentication | `external:ldap\|ldaps\|kerberos\|radius\|oidc\|saml:<target>`. Kerberos uses the realm (`external:kerberos:<realm or unknown>`). `CONNECTS_TO` `op` is `bind`, `search`, `modify`, `authenticate` or `token`. Login routes reach the directory / IdP node, so `reaches` / `impact` lists every entry point that depends on it. `ldap://` without StartTLS is plaintext; StartTLS is `tls_mode` `starttls`; `ldaps://` is `external:ldaps:…`. Bind DN / password and RADIUS shared-secret sources are `CREDENTIAL_FROM` (location only). Security facts for the attack surface: certificate checks disabled (`LDAP_OPT_X_TLS_REQUIRE_CERT` never, `ldap.OPT_X_TLS_NEVER`), anonymous binds, literal bind passwords and RADIUS secrets, LDAP filters built from request input without `ldap_escape` / `escape_filter_chars`, JNDI lookups with input, OIDC clients with `none` / disabled state or nonce. `cg external --protocol ldap` also lists LDAPS; `directory` is LDAP / LDAPS; `auth` lists LDAP, Kerberos, RADIUS, OIDC and SAML. An inbound LDAP listener (for example a Rust `lldap` server) is not classified as a client |
| Network, telemetry and devices | `external:dns\|snmp\|syslog\|statsd\|otlp\|gelf\|fluentd\|ntp\|modbus\|opcua\|bacnet\|xmpp\|irc\|sip:<target>`. Prometheus pushgateway is `external:http:<target>` with library `prometheus-pushgateway`. `CONNECTS_TO` carries `op` (`query`, `get`, `walk`, `set`, `emit`, `metric`, `export`, `sync`, `read`, `write`, `register`, `connect`) and `resource` (DNS type and name, SNMP OID, StatsD metric, Modbus register, OPC UA node id). Metric names built from templates stay as `{param}` and are heuristic. `transport` is `udp`, `tcp`, `tls`, `grpc` or `http` on the node and the edge. SNMP communities and v3 users are `CREDENTIAL_FROM` (location only); a community written in the code is `credential_literal`. Logging config (`logging.yaml`, `logback.xml`, `config/logging.php`) and env (`OTEL_EXPORTER_OTLP_ENDPOINT`, `STATSD_HOST`, `DD_AGENT_HOST`) are sources. A host read from env with no `.env.example` value is heuristic. Security facts for the attack surface: SNMP v1 / v2c and a literal community, syslog over UDP for audit logs, unauthenticated Modbus / OPC UA / BACnet reachable from a request handler, DNS lookups of request input. Implicit name resolution inside every other connection is out of scope. `cg external --transport udp` lists UDP systems; the text output starts with a TCP / UDP split (`tls`, `grpc` and `http` count as TCP) |
| Mail and SMS APIs | PHP `sendgrid/sendgrid`, `mailgun/mailgun-php`, `wildbit/postmark-php`, `resend/resend-php`, `twilio/sdk`, `vonage/client`, `messagebird/php-rest-api`, `plivo/plivo-php`; TS `@sendgrid/mail`, `mailgun.js`, `postmark`, `resend`, `twilio`, `@vonage/server-sdk`, `messagebird`, `plivo`; Python `sendgrid`, `twilio.rest`, `postmarker`, `resend`, `vonage`, `messagebird`, `plivo`. Laravel `config/mail.php` mailers (`mailgun`, `postmark`, `resend`, `ses`; `smtp` / `sendmail` / `log` are skipped, SMTP is its own system) read their keys from `config/services.php`; the default mailer (`.env.example` `MAIL_MAILER`, else the `env()` fallback) is used by `Mail::send` / `Mail::to()->send()` / `Mail::raw`, and `Mail::mailer('x')` names one. A notification `via()` returning `mail`, `vonage` or `twilio` connects to that provider. Django `EMAIL_BACKEND = "anymail.backends.<esp>.EmailBackend"` with the `ANYMAIL` dict is one node used by `send_mail` / `send_mass_mail` / `EmailMessage.send` |
| Push | FCM through `firebase-admin` messaging (TS `getMessaging().send`, `admin.messaging()`, Python `messaging.send`, PHP `kreait/firebase-php` `createMessaging()->send`, Laravel `laravel-notification-channels/fcm` via `via()`) is `external:gcp:fcm`; APNs (`@parse/node-apn` / `apn` `new apn.Provider`, Python `apns2` / `aioapns`, PHP `edamov/pushok`, `laravel-notification-channels/apn`) is `external:saas:apns`; Web Push (`web-push` `sendNotification`, `pywebpush`, `minishlink/web-push`) is `external:saas:webpush`; `expo-server-sdk` is `external:saas:expo-push` |
| Firebase (server SDKs) | Firestore (`getFirestore().collection('orders')`, `admin.firestore()`, `firestore.client()`, kreait `createFirestore()`, `@google-cloud/firestore`) is `external:gcp:firestore:<collection>` for a literal or env collection, `external:gcp:firestore` for transactions and other calls; Realtime Database is `external:gcp:firebase-rtdb`; Auth admin (`getAuth().verifyIdToken`, `auth.verify_id_token`, kreait `createAuth()`) is `external:gcp:firebase-auth`; Storage buckets reuse `external:gcs:<bucket>`. `cert(...)` / `credentials.Certificate(...)` / `withServiceAccount(...)` / `GOOGLE_APPLICATION_CREDENTIALS` give the credential; `applicationDefault()` is `ambient`. Browser and mobile Firebase client SDKs (`firebase/firestore`, `firebase/auth`) are not systems |
| Kubernetes | `@kubernetes/client-node` (`KubeConfig` `loadFromDefault` / `loadFromCluster` / `loadFromFile`, `makeApiClient(CoreV1Api)`), Python `kubernetes` (`config.load_incluster_config` / `load_kube_config`, `client.CoreV1Api().list_namespaced_pod`), PHP `renoki-co/php-k8s`: `external:k8s:<api-group>` (`core-v1`, `apps-v1`, `batch-v1`, ...), `op` is the API method and `namespace` on the edge is a literal one. In-cluster and default kubeconfig are `ambient`; a kubeconfig path from an env key is `CREDENTIAL_FROM`, one written in the code is `credential_source` `file` |
| Docker Engine API | `dockerode` (`new Docker()`, `{ socketPath }`, `{ host, port }`), Python `docker` (`from_env()`, `DockerClient(base_url=...)`, `containers.run`), PHP `docker-php`: `external:docker:<target>` where the target is the socket path (`/var/run/docker.sock` by default), `host:port`, or `env:DOCKER_HOST` when the address is read from it. Plain TCP without TLS is `tls=false`; a TLS client reads `ca` / `cert` / `key` as its credential |
| Key management | AWS KMS (`KMSClient` + `EncryptCommand({ KeyId })`, `boto3.client('kms')`, aws-sdk-php `KmsClient`) is `external:aws:kms[:key]` (an alias, key id or env key; an ARN is cut to the key id); GCP Secret Manager is `external:gcp:secretmanager[:secret]` and GCP KMS `external:gcp:kms`; Azure Key Vault (`SecretClient(vaultUrl)`, `KeyClient`, `CertificateClient`) is `external:azure:keyvault[:vault-host]` |

### Tables on several connections

A table name used on more than one database connection (`Book::on('warehouse')`, `DB::connection('reporting')->table('books')`, a model with `$connection`) stays one `table` node. Its `attrs.connections` lists every connection seen with the number of table / column edges (`{"mysql": 22, "warehouse": 3}`), and the table gets one `CONNECTS_TO` (`op: table`, `via: connection <name>`) to the system of each connection that maps to one; `attrs.system` stays the model's or the default connection's system. A dynamic connection (`legacy_{store.id}`) or `?` has no system. `cg reaches table:books --connection warehouse` filters the code by connection ([CLI](cli.md#database-connections)).

Confidence is `exact` for a literal host, `resolved` through `.env.example` or compose,
`heuristic` otherwise. `DB_*` without a driver takes the one SQL client in package.json /
requirements / pyproject, or the compose service. A Node env wrapper (`env.X`,
`EnvSchema.safeParse(process.env)`, Joi `validate(process.env)`, class-validator
`plainToInstance(Dto, process.env)` / `validateSync`) is READS_ENV with `via`
`env wrapper` / `env schema`. A DTO validated in one function and read in another still names the env key.
`process.env.X =` is a write, not a read.

DSNs cover postgres(ql), mysql / mariadb, mssql, oracle, mongodb(+srv), redis / rediss, amqp(s),
smtp(s), ldap(s), ssh / sftp / scp, ftp / ftps, tftp, smb / cifs, telnet, elasticsearch, nats, kafka (`bootstrap_servers`),
mqtt(s), imap(s), pop3(s), clickhouse, cassandra, http(s) and `jdbc:`. Default ports come from the scheme (
`amqps` 5671, `smtps` 465, `ldaps` 636, `imaps` 993, `pop3s` 995). TLS is true for TLS schemes, `sslmode=require` /
`ssl=true` and ports 465 / 636 / 993 / 995; false for plaintext schemes; unknown otherwise.

Python constructors include `psycopg` / `asyncpg`, `pymysql`, `sqlalchemy.create_engine` / `create_async_engine`, `redis.from_url`, `pymongo`,
`smtplib`, `ldap3`, `pika` / `kombu`, `aiokafka` / `confluent_kafka`, `elasticsearch`,
`boto3.client("s3")`, and a client built bare then `connect()` 'd (`paramiko`, `ftplib`,
`SMTP.connect` in another method). Node constructors include `pg` `Pool`, `ioredis` (including
a project subclass and `super()`), `mysql2`, `mongoose`, `amqplib`, `new Kafka({brokers})`,
`Sequelize`, `knex`, `ldapjs`, `S3Client`, `ssh2`, `ssh2-sftp-client`, `basic-ftp`. sqlite dialects are not
systems.

Remote-access libraries (#43): PHP phpseclib `SSH2` / `SFTP`, `ext-ssh2`, Flysystem SFTP / FTP, `ext-ftp` (`ftp_connect`, `ftp_ssl_connect`), `icewind/smb`, `spatie/ssh`; JS `ssh2`, `node-ssh`, `ssh2-sftp-client`, `basic-ftp`, `@marsaud/smb2`, `telnet-client`, noVNC, Guacamole; Python `paramiko`, `asyncssh`, `fabric`, `pysftp`, `ftplib`, `tftpy`, `smbprotocol` / `pysmb`, `telnetlib3`, and `subprocess` `ssh` / `scp` / `rsync` / `smbclient`; Rust `russh`, `ssh2`, `openssh`, `suppaftp`, `pavao`, `Command::new("ssh")`; Java / Kotlin JSch, sshj, MINA SSHD, Commons Net, jcifs-ng, smbj; Swift Citadel / NMSSH / AMSMB2; Dart `dartssh2` / `ftpconnect`; C++ libssh, libcurl `sftp://` / `ftp://`, libsmb2, FreeRDP, libvncclient. Command lines in scripts: `ssh user@host`, `scp file host:`, `rsync -e ssh`, `sftp -b`, `smbclient //server/share`, `mount -t cifs`, `xfreerdp /v:host`. Host-key checks off: `AutoAddPolicy`, `WarningPolicy`, `StrictHostKeyChecking=no`, `UserKnownHostsFile=/dev/null`, JSch `StrictHostKeyChecking no`, ssh2 `hostVerifier` returning true.

Mail libraries (#44): PHP Laravel Mail (`config/mail.php`, `MAIL_MAILER` / `MAIL_HOST` / `MAIL_ENCRYPTION`), Symfony Mailer (`MAILER_DSN` `smtp://` / `smtps://`), PHPMailer (`isSMTP`, `Host`, `SMTPSecure`), `pear/net_smtp`; IMAP `webklex/php-imap`, `horde/imap_client`, `ext-imap`, raw `stream_socket_client`. JS / TS `nodemailer` (`createTransport` object or URL, `sendMail`), `emailjs`; IMAP `imapflow`, `node-imap`. Python `smtplib` (`SMTP`, `SMTP_SSL`, `starttls`), `aiosmtplib`, Django `EMAIL_HOST` / `EMAIL_USE_TLS` / `EMAIL_URL` + `send_mail`, Flask-Mail; IMAP / POP3 `imaplib`, `imap-tools`, `aioimaplib`, `poplib`. Rust `lettre` (`SmtpTransport::relay`, `starttls_relay`, `builder_dangerous`); `async-imap`. Kotlin / Java Jakarta Mail (`mail.smtp.host`, `imaps` / `pop3s` stores), Spring `spring.mail.*`. Dart `mailer` (`SmtpServer`), `enough_mail`; Swift MailCore2.

Directory and authentication libraries (#45): PHP `ext-ldap` (`ldap_connect`, `ldap_bind`, `ldap_start_tls`), LdapRecord, `symfony/ldap`; Socialite (`config/services.php`), `league/oauth2-client`, `onelogin/php-saml`; `dapphp/radius`. JS / TS `ldapts`, `ldapjs`, `passport-ldapauth`; `openid-client`, passport strategies, next-auth / Auth.js providers; `radius`. Python `ldap3`, `python-ldap`, `django-auth-ldap` (`AUTH_LDAP_SERVER_URI`, `AUTH_LDAP_BIND_PASSWORD`); `gssapi`, `requests-gssapi` / `requests-kerberos`; `pyrad`; `authlib`, `social-auth` (`SOCIAL_AUTH_*`), `python3-saml`. Rust `ldap3` client (`LdapConn`), `libgssapi` / `cross-krb5`, radius crates, `openidconnect`. Kotlin / Java UnboundID, Spring LDAP (`spring.ldap.urls`), JNDI `InitialDirContext` (`PROVIDER_URL`), JAAS `Krb5LoginModule`, TinyRadius, Spring Security OAuth2 client (`spring.security.oauth2.client.*`). Swift AppAuth-iOS / `ASWebAuthenticationSession`; Dart `flutter_appauth`, `dartdap`; C OpenLDAP `libldap`, MIT `krb5`, `radcli`.

Network, telemetry and device libraries (#46): PHP `dns_get_record` / `checkdnsrr`, `ext-snmp` and net-snmp CLI via `Process`, Monolog `SyslogUdpHandler` / `GelfHandler` (`config/logging.php`), `league/statsd`. JS / TS `dns.promises` / `Resolver`, `net-snmp`, `winston-syslog`, `hot-shots`, `@opentelemetry/exporter-*`, `node-opcua`, `modbus-serial`, JsSIP / SIP.js, `@xmpp/client`. Python `dnspython`, `pysnmp` / `easysnmp`, `logging.handlers.SysLogHandler`, `statsd` / `datadog`, OpenTelemetry exporters, `graypy`, `ntplib`, `pymodbus`, `asyncua`, `BAC0`, `slixmpp`. Rust `hickory-resolver`, `snmp` / `csnmp`, `syslog`, `cadence`, `opentelemetry-otlp`, `tokio-modbus`, `opcua`. Kotlin / Java `dnsjava`, SNMP4J, logback / log4j2 syslog appenders (`logback.xml`), `java-dogstatsd-client`, `opentelemetry-java`, j2mod, Eclipse Milo. C / C++ `c-ares`, `net-snmp`, `syslog(3)`, `open62541`, `libmodbus`; Swift `swift-otel`; Dart `dart_snmp`, `modbus_client`. Command lines: `snmpget` / `snmpwalk` / `dig` / `nslookup` through `subprocess` / `Process` / shell scripts.

Node attrs: `protocol`, `host`, `port`, `tls`, `tls_verify` (`false` when a call turns certificate verification off; `cg external` prints `tls verify off`, see [surface](surface.md)), `url_from_input` on the `CONNECTS_TO` / `HTTP_CALLS` edges of a call whose URL is built from request input (`cg external` and `cg api-calls` print `url from input (query.url, url)`, see [surface](surface.md#outbound-urls-from-request-input-ssrf)), `resource` (database, bucket),
`address_source` (literal, env-example, compose, config, env), `credential_source`, `auth` (
`ambient`, `explicit` or `unknown`; remote access also uses `password`, `key`, `agent`). SSH / SFTP / SCP nodes add `host_key_check` (`on` / `off` / `unknown`). SMTP / IMAP / POP3 nodes add `tls_mode` (`implicit` / `starttls` / `none`) and `scheme` (`smtps` / `imaps` / `pop3s` when TLS is implicit). LDAP / LDAPS nodes add `tls_mode`, `anonymous_bind`, `unescaped_filter` and `tls_verify`. OIDC nodes add `oidc_checks_disabled` when state or nonce checks are off. JNDI lookups built from request input set `jndi_from_input`. Every external node carries `transport` (`udp` / `tcp` / `tls` / `grpc` / `http`). SNMP nodes add `snmp_version`, `snmp_v1_v2c` and `snmp_community_literal`. DNS lookups of request input set `dns_from_input`. Syslog over UDP used for audit logs sets `syslog_udp_audit`. Unauthenticated industrial clients set `unauthenticated_industrial`; a request handler that reaches one sets `industrial_from_handler`.

Mail and SMS providers (`external:saas:<provider>`) follow the SDK shapes above: `CONNECTS_TO` carries `via` (the
library) and `op` (`send`, `messages.create`, `notification`, ...), and a Mailgun domain is `resource` on the edge and
node (an attribute, not a second node). Credentials: an `env` / `getenv` / `process.env` / `config('services.x.key')` /
`settings.X` key is `CREDENTIAL_FROM env:<KEY>` (`credential_source` `env`); a key written in the code is
`credential_source` `literal`, `credential_literal` true on the node and `literal_credential` on the edge (it feeds the
secret checks); no key found is `auth` `unknown`. SES with no key is `ambient`. Endpoint overrides stay attributes.
`cg external --protocol saas` lists them and `cg impact external:saas:twilio` reaches the routes and jobs that send.

Push, Firebase, Kubernetes, Docker and key-management systems (#42 part 3b) use the same shapes. A service-account,
kubeconfig or APNs key path read from an env key is `CREDENTIAL_FROM env:<KEY>`; a path written in the code is
`credential_source` `file` with `credential_file` on the node and the edge (no `CREDENTIAL_FROM`, because a path is not an
env key); a key written in the code is `literal` as above. Default credentials (`applicationDefault()`,
`GOOGLE_APPLICATION_CREDENTIALS` unset, in-cluster config, the local Docker socket) are `auth` `ambient`; no key found for
a push or SaaS client is `unknown`. Plain Docker TCP is `tls` false, which `cg external --tls-off` lists.

```
$ cg external --protocol k8s --db out/graph.db
external:k8s:batch-v1  [exact]
    address sdk; credentials ambient
    <- function:src/jobs.ts#runExport @ src/jobs.ts:9  (@kubernetes/client-node)
$ cg external --protocol docker --tls-off --db out/graph.db
external:docker:10.20.0.5:2375  [exact]
    address literal; auth unknown; plaintext; resource 10.20.0.5:2375
    <- function:src/runner.ts#build @ src/runner.ts:18  (dockerode)
$ cg impact external:gcp:fcm --db out/graph.db
entry points: 1
  http_route       POST /orders/{id}/ship  conf=exact
```

**Third-party HTTP from TypeScript.** `http` / `https` (`node:` prefix or not) `request` and `get` (an options object with
`protocol`, `hostname` / `host`, `port`, `path`, `method`; a URL string; `new URL(path, base)`), `undici` `request` /
`fetch` / `new Client(origin)` / `new Pool(origin)` `.request({ path, method })`, and `got` (`got(url)`, `got.post`,
`got.extend({ prefixUrl })` instances) are client endpoints, so third-party hosts reach this list as
`external:https:<host>:443` like `fetch` and axios. The method defaults to `GET` and the scheme comes from the module. A
host read from `process.env.X` is `origin_kind` `env`; a const map indexed by a parameter (`HOSTS[env]`) gives one
endpoint per value, `heuristic`. A file that imports one of those modules (or `node-fetch`, `superagent`, `needle`,
`phin`, `request`) and calls it, with no endpoint made there, is the `ts_unrecognised_http_client` blind spot
([completeness](completeness.md)); `cg external` and `cg api-calls` end with a `coverage note:` naming it.

The graph never stores a secret. A DSN password becomes `***` before anything else sees it.
`cg external --source literal` lists hard-coded addresses or credentials.

Laravel `Redis::`, `Cache::store()` / `Cache::`, `Mail::` / `Mail::mailer()`, and `Storage::disk()` / `Storage::` connect to the system named by `config/database.php`, `config/cache.php`, `config/mail.php` and `config/filesystems.php`. The config script's own CONNECTS_TO edge stays.

```bash
cg external --db graph.db
cg external --protocol redis --tls-off --db graph.db
cg external --protocol https --host api.stripe.com --db graph.db
cg external --protocol s3 --db graph.db
cg external --protocol ssh --db graph.db
cg external --protocol sftp --db graph.db
cg external --protocol smb --db graph.db
cg external --protocol smtp --db graph.db
cg external --protocol smtps --db graph.db
cg external --protocol imap --db graph.db
cg external --protocol mail --db graph.db
cg external --protocol ldap --db graph.db
cg external --protocol ldaps --db graph.db
cg external --protocol oidc --db graph.db
cg external --protocol radius --db graph.db
cg external --protocol kerberos --db graph.db
cg external --protocol auth --db graph.db
cg external --protocol snmp --db graph.db
cg external --protocol syslog --transport udp --db graph.db
cg external --protocol otlp --db graph.db
cg external --transport udp --db graph.db
cg external 'external:postgres:*' --json --db graph.db
cg external --check --db graph.db
cg external --check --json --db graph.db
```

`cg external --check` exits 1 when it finds a hard-coded credential (URI, client option, or config value; the value is never printed), a plaintext protocol on a non-internal host, or one system used by several repos with different credentials. Internal hosts, where plaintext is allowed: `localhost`, `127.0.0.1`, `::1`, names ending in `.localhost` or `.local`, and a docker-compose service name or other single-label hostname (`db`, `redis`). `--json` prints `{ok, findings, checked}`.

`cg impact table:<name>` lists table-level callers first, then column-only callers grouped by column (`--json` adds `table_callers` and `column_callers`). `--exclude-pk` / `--no-pk` omits callers that only read the primary key (`$model->id`).

## Attack surface

`cg surface` / MCP `attack_surface` reads the same external nodes. `--outbound` lists every system with address source, credential source, TLS, transport and protocol, plus the entry points that reach it. Findings reuse the security facts above: a literal password, RADIUS secret or SNMP community is `hardcoded` (kind and `file:line` only); `ldap://` without StartTLS, plain SMTP / FTP, SNMP v1 / v2c and unauthenticated industrial protocols are `plaintext`; `tls_verify` false and SSH `host_key_check` off are `tls-off`; an unescaped LDAP filter, a JNDI lookup or a DNS name taken from request input is `ssrf`. See [Attack surface](surface.md).

Each system lists its tables, the functions that use it, CONFIGURED_BY / CREDENTIAL_FROM, and
TLS. MCP: `external_systems(pattern?, protocol?, source?, tls_off?, host?, transport?)`. `reaches` and `impact` on
`external:…`, `table:…` and `column:orders.total` walk CONNECTS_TO, USES_CONNECTION,
READS_TABLE / WRITES_TABLE and column edges. The visual view groups `external` nodes by protocol
and uses `reaches` as the default query; a plan `modify` / `covers` / `forbid` spec may name an
`external:…` id.

`impact` on a database reaches model users through the tables stored in it (ORM `CONNECTS_TO`,
`op = table`). A table's impact also covers code that reads or writes only some of its columns
(`READS_COLUMN` / `WRITES_COLUMN` on the columns it `CONTAINS`). `cg link` still skips
`origin_kind: other` when matching routes; the `external:http(s)` nodes are not routes. An SDK
endpoint URL is `attrs.endpoint` on the resource node and is not also an `external:http(s)`
node. Explicit keys are `CREDENTIAL_FROM`; a default credential chain is `auth=ambient`.
Callers that are already test nodes are left out.

Kubernetes container `env` values (non-secret) are read like `.env.example`. Terraform without a
literal address uses `external:<protocol>:config:<resource>`.

## Not covered yet

- Node clients whose address is only a template string with a run-time host.
- Broker pairing is [Protocol links](protocols.md).
- RDP / VNC session protocols beyond inventory (library or launcher plus target source).
- A Prisma schema outside the git repository (another checkout, or a path that leaves the workspace bound) is not read. Sibling packages inside the repo are found when the indexed app has no schema of its own.

Corpus notes: [external systems](validation-log.md#external-systems-40); mail, SMS, push and infrastructure SDKs on six real apps: [validation log](validation-log.md#mail--sms--push--infra-sdks-42-parts-3a-and-3b).
