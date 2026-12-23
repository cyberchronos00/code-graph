"""External systems (#40, epic #30): databases, caches, brokers, mail relays, directories, file-transfer hosts and
object stores the code connects to, as `external:<protocol>:<target>` nodes.

  target   `host:port` when the address is known (a literal DSN, a `.env.example` value naming a docker-compose
           service or a non-loopback host), otherwise `env:<KEY>` (the address comes from the environment; two repos
           reading the same key meet on one node in `cg link`)
  attrs    protocol, scheme, host, port, resource, tls (true / false / null), address_source (literal | env-example |
           compose | env | config) + address_at, address_default (a framework / example default that is not used as
           the target, such as 127.0.0.1), credential_source (env | config | literal | none | unknown) + credential_at,
           user (from a DSN), deployment_name / image (docker-compose), library
  edges    CONNECTS_TO (code or a logical connection -> external, propagating; attrs.op, via), CONFIGURED_BY
           (external -> env / config node of the address), CREDENTIAL_FROM (external -> env / config node of the
           password / token)

Sources, language-agnostic over the built graph:
  * env keys read by code (env nodes, READS_ENV), grouped by prefix (DB_*, DATABASE_URL, REDIS_*, MAIL_* / SMTP_*,
    MONGO*_*, RABBITMQ_* / AMQP_*, ELASTICSEARCH_*, MEMCACHED_*, LDAP_*, SFTP_* / SSH_*, FTP_*, S3_*); every reader of
    an address key connects;
  * Laravel `connection` nodes (config/database.php): the default connection, used ones and custom ones attach to
    the external of their driver and host keys (the framework's unused template connections do not);
  * `.env.example` / `.env.sample` / `.env.dist` values and `docker-compose*.yml` / `compose*.yaml` services resolve
    the target (`DB_HOST=db` + a `db` service running postgres -> external:postgres:db:5432).
Secret values (passwords, tokens, DSN passwords) are never read into the graph: only the key and its location.
Third-party HTTP origins (`http` nodes with origin_kind = other) become real `external:http(s):<host>:<port>`
nodes (`http` → port 80, `https` → 443, or the explicit port) with CONNECTS_TO from the calling function
(`via` http). Template hosts and loopback addresses stay unattached; `cg external` reads those nodes
(no query-time adapter). Remote access and file transfer (#43) add `external:ssh|sftp|scp|ftp|ftps|tftp|smb|telnet|rdp|vnc`.
Email transports (#44) add SMTP / IMAP / POP3 (`tls_mode` implicit / starttls / none; `scheme` smtps / imaps / pop3s).
Directory and authentication services (#45) add LDAP / LDAPS, Kerberos, RADIUS, OIDC and SAML.
"""
from __future__ import annotations

from . import presets
from .ssrf_input import url_input_marker

import json
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

SCHEMES = {
    "postgres": "postgres", "postgresql": "postgres", "pgsql": "postgres", "postgis": "postgres",
    "mysql": "mysql", "mariadb": "mysql", "mysql2": "mysql", "sqlsrv": "mssql", "mssql": "mssql", "sqlserver": "mssql",
    "oracle": "oracle", "mongodb": "mongodb", "mongodb+srv": "mongodb", "redis": "redis", "rediss": "redis",
    "valkey": "redis", "amqp": "amqp", "amqps": "amqp", "smtp": "smtp", "smtps": "smtp", "submission": "smtp",
    "ldap": "ldap", "ldaps": "ldap", "sftp": "sftp", "ssh": "ssh", "scp": "scp", "ftp": "ftp", "ftps": "ftps",
    "tftp": "tftp", "smb": "smb", "cifs": "smb", "telnet": "telnet", "rdp": "rdp", "vnc": "vnc",
    "s3": "s3", "memcached": "memcached", "memcache": "memcached", "elasticsearch": "elasticsearch",
    "nats": "nats", "kafka": "kafka", "mqtt": "mqtt", "mqtts": "mqtt", "imap": "imap", "imaps": "imap",
    "pop3": "pop3", "pop3s": "pop3", "clickhouse": "clickhouse", "cassandra": "cassandra",
    "http": "http", "https": "https",
}
TLS_SCHEMES = {"rediss", "amqps", "smtps", "ldaps", "ftps", "mqtts", "imaps", "pop3s", "https", "mongodb+srv", "sftp", "ssh",
               "scp", "s3"}
PLAIN_SCHEMES = {"redis", "amqp", "smtp", "ldap", "ftp", "tftp", "telnet", "mqtt", "imap", "pop3", "http"}
PORTS = {"postgres": 5432, "mysql": 3306, "mssql": 1433, "oracle": 1521, "mongodb": 27017, "redis": 6379, "amqp": 5672,
         "smtp": 587, "ldap": 389, "ssh": 22, "sftp": 22, "scp": 22, "ftp": 21, "ftps": 990, "tftp": 69, "smb": 445,
         "telnet": 23, "rdp": 3389, "vnc": 5900, "memcached": 11211, "elasticsearch": 9200, "nats": 4222,
         "kafka": 9092, "mqtt": 1883, "imap": 143, "pop3": 110, "clickhouse": 9000, "cassandra": 9042, "https": 443, "http": 80}
SCHEME_PORTS = {"amqps": 5671, "smtps": 465, "ldaps": 636, "ftps": 990, "mqtts": 8883, "imaps": 993, "pop3s": 995}
TLS_PORTS = {"smtp": {465}, "ldap": {636}, "imap": {993}, "pop3": {995}, "redis": set(), "amqp": {5671}, "mqtt": {8883},
             "ftp": {990}}
DRIVERS = {"pgsql": "postgres", "mysql": "mysql", "mariadb": "mysql", "sqlsrv": "mssql", "oracle": "oracle",
           "mongodb": "mongodb", "redis": "redis", "sqlite": None}
# env key prefix -> protocol (None: from DB_CONNECTION / the URL scheme)
PREFIXES = [("DATABASE", None), ("DB", None), ("POSTGRES", "postgres"), ("POSTGRESQL", "postgres"), ("PG", "postgres"),
            ("MYSQL", "mysql"), ("MARIADB", "mysql"), ("MSSQL", "mssql"), ("REDIS", "redis"), ("VALKEY", "redis"),
            ("MAIL", "smtp"), ("SMTP", "smtp"), ("EMAIL", "smtp"), ("MONGO", "mongodb"), ("MONGODB", "mongodb"),
            ("RABBITMQ", "amqp"), ("RABBIT", "amqp"), ("AMQP", "amqp"), ("BROKER", None), ("ELASTICSEARCH", "elasticsearch"),
            ("OPENSEARCH", "elasticsearch"), ("ELASTIC", "elasticsearch"), ("MEMCACHED", "memcached"), ("LDAP", "ldap"),
            ("SFTP", "sftp"), ("SSH", "ssh"), ("SCP", "scp"), ("FTP", "ftp"), ("FTPS", "ftps"),
            ("TFTP", "tftp"), ("SMB", "smb"), ("CIFS", "smb"), ("TELNET", "telnet"),
            ("RDP", "rdp"), ("VNC", "vnc"), ("S3", "s3"), ("MINIO", "s3"), ("NATS", "nats"),
            ("KAFKA", "kafka"), ("MQTT", "mqtt"), ("IMAP", "imap"), ("POP3", "pop3"),
            ("POP", "pop3"), ("CLICKHOUSE", "clickhouse")]
ADDRESS = ("URL", "URI", "DSN", "HOST", "HOSTNAME", "SERVER", "ENDPOINT", "ADDR", "ADDRESS", "BROKERS")
SECRET = ("PASSWORD", "PASS", "PASSWD", "SECRET", "TOKEN", "SECRET_KEY", "SECRET_ACCESS_KEY", "KEY", "AUTH")
IMAGES = [("postgis", "postgres"), ("postgres", "postgres"), ("pgvector", "postgres"), ("timescale", "postgres"),
          ("mariadb", "mysql"), ("mysql", "mysql"), ("mssql", "mssql"), ("valkey", "redis"), ("redis", "redis"),
          ("mongo", "mongodb"), ("rabbitmq", "amqp"), ("elasticsearch", "elasticsearch"), ("opensearch", "elasticsearch"),
          ("memcached", "memcached"), ("minio", "s3"), ("localstack", "s3"), ("mailhog", "smtp"), ("mailpit", "smtp"),
          ("maildev", "smtp"), ("openldap", "ldap"), ("nats", "nats"), ("mosquitto", "mqtt"),
          ("clickhouse", "clickhouse"), ("cassandra", "cassandra")]
# Exact image basenames for Kafka brokers only — never substring-match UIs/sidecars
# (kafka-ui, kafdrop, kafka-exporter, schema-registry, kafka-connect, …).
KAFKA_IMAGES = {"kafka", "cp-kafka", "cp-server", "redpanda"}
LLM_KEYS = {"openai": ("OPENAI_API_KEY",), "azure-openai": ("AZURE_OPENAI_API_KEY", "AZURE_OPENAI_KEY"),
            "anthropic": ("ANTHROPIC_API_KEY",), "ollama": (), "openai-agents": ("OPENAI_API_KEY",)}
LLM_CONFIG = {"openai": ("OPENAI_BASE_URL", "OPENAI_API_BASE"), "azure-openai": ("AZURE_OPENAI_ENDPOINT",),
              "anthropic": ("ANTHROPIC_BASE_URL",), "ollama": ("OLLAMA_HOST",), "openai-agents": ("OPENAI_BASE_URL",)}
LOOPBACK = {"localhost", "127.0.0.1", "0.0.0.0", "::1", "host.docker.internal", ""}
# compose services listed by `cg external` even when no client URL resolves to them (#158)
COMPOSE_ONLY = {"kafka", "amqp", "nats", "redis", "mqtt"}
ENV_FILES = (".env.example", ".env.sample", ".env.dist", ".env.template", ".env.defaults", "example.env", "env.example")


# ------------------------------------------------------------------ DSN / URL parsing
def parse_dsn(url: str) -> dict | None:
    """`postgres://user:pw@db:5432/app?sslmode=require`, `jdbc:mysql://h/db`, `rediss://:pw@cache:6380/0` ... ->
    {protocol, scheme, host, port, resource, user, has_password, tls}; None when it is not a known scheme or has no
    host. The password is never returned."""
    if not url or "://" not in url:
        return None
    u = url.strip()
    if u.lower().startswith("jdbc:"):
        u = u[5:]
    scheme = u.split("://", 1)[0].lower()
    base = scheme.split("+")[0] if scheme not in SCHEMES else scheme
    proto = SCHEMES.get(scheme) or SCHEMES.get(base)
    if proto is None:
        return None
    try:
        p = urlsplit(u)
        host = (p.hostname or "").lower()
        port = p.port
    except ValueError:
        return None
    if not host or "{" in host or "$" in host:
        return None
    tls = True if scheme in TLS_SCHEMES or re.search(r"ssl(mode)?=(require|verify|true|1)|tls=true", p.query or "", re.I) \
        else False if scheme in PLAIN_SCHEMES else None
    res = unquote(p.path.lstrip("/")) or None
    return {"protocol": proto, "scheme": scheme, "host": host, "port": port or SCHEME_PORTS.get(scheme) or PORTS.get(proto), "resource": res,
            "user": unquote(p.username) if p.username else None, "has_password": bool(p.password), "tls": tls}


def target_of(host: str, port) -> str:
    return f"{host}:{port}" if port else host


# ------------------------------------------------------------------ project files
def read_env_example(root: Path) -> dict:
    """Non-secret values of the example env files at the root: {KEY: (value, file:line)}; secret keys keep only
    their location (value None); a DSN password becomes `***`."""
    out = {}
    for name in ENV_FILES:
        f = root / name
        if not f.is_file():
            continue
        try:
            lines = f.read_text(errors="replace").splitlines()
        except OSError:
            continue
        for i, ln in enumerate(lines, 1):
            m = re.match(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$", ln)
            if not m or m.group(1) in out:
                continue
            k, v = m.group(1), m.group(2).strip()
            if v[:1] in "\"'" and v[-1:] == v[:1]:
                v = v[1:-1]
            elif " #" in v:
                v = v.split(" #", 1)[0].strip()
            if "://" in v:                                   # DSN password -> placeholder (presence kept, value dropped)
                v = re.sub(r"(://[^:/@\s]*):[^@/\s]+@", r"\1:***@", v)
            out[k] = (None if _secret(k) else v, f"{name}:{i}")
    return out


def _repo_bound(root: Path) -> Path:
    """Highest directory compose / sibling config discovery may walk: the git root, else two parents."""
    cur = root.resolve()
    for p in (cur, *cur.parents):
        if (p / ".git").exists():
            return p
    bound = cur
    for i, p in enumerate(cur.parents):
        bound = p
        if i >= 1:
            break
    return bound


def _compose_candidates(root: Path) -> list[Path]:
    """Compose files in the indexed root, then `docker/` and compose files in ancestor dirs up to the git bound."""
    root = Path(root)
    pats = ("docker-compose*.yml", "docker-compose*.yaml", "compose*.yml", "compose*.yaml",
            "docker/docker-compose*.yml", "docker/docker-compose*.yaml")
    found: list[Path] = []
    seen: set[Path] = set()

    def add_from(d: Path) -> None:
        for pat in pats:
            for p in sorted(d.glob(pat)):
                rp = p.resolve()
                if rp not in seen and p.is_file():
                    seen.add(rp)
                    found.append(p)

    add_from(root)
    bound = _repo_bound(root)
    cur = root.resolve()
    for anc in cur.parents:
        try:
            anc.relative_to(bound)
        except ValueError:
            break
        add_from(anc)
        if anc == bound:
            break
    return found


def _rel_to(path: Path, root: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except ValueError:
        import os
        return os.path.relpath(path.resolve(), root.resolve())


def read_compose(root: Path) -> dict:
    """docker-compose services with a known image: {service: {protocol, image, port, file}}.

    Files in the indexed root are read first. When the app lives in a subdirectory, compose files in
    `../docker/` and other ancestor directories inside the git / workspace bound are read too.
    """
    out = {}
    files = _compose_candidates(root)
    if not files:
        return out
    try:
        import yaml
    except ImportError:
        return out
    for f in files:
        try:
            d = yaml.safe_load(f.read_text(errors="replace")) or {}
        except Exception:  # noqa: BLE001
            continue
        for svc, spec in ((d.get("services") or {}) if isinstance(d, dict) else {}).items():
            if not isinstance(spec, dict):
                continue
            img = str(spec.get("image") or "")
            name = img.rsplit("/", 1)[-1].split(":", 1)[0].lower() or str(svc).lower()
            # Kafka: exact basename only (bitnami/kafka, apache/kafka, wurstmeister/kafka,
            # confluentinc/cp-kafka|cp-server, redpandadata|vectorized/redpanda).
            if name in KAFKA_IMAGES:
                proto = "kafka"
            else:
                proto = next((p for k, p in IMAGES if k in name), None)
            if proto is None:
                continue
            out.setdefault(str(svc), {"protocol": proto, "image": img or None, "port": PORTS.get(proto),
                                     "file": _rel_to(f, root)})
            for alias in ((spec.get("container_name"),) if spec.get("container_name") else ()):
                out.setdefault(str(alias), out[str(svc)])
    return out


def _secret(key: str) -> bool:
    k = key.upper()
    return any(k.endswith("_" + s) or k == s for s in SECRET) and not k.endswith(("_KEY_ID", "_PUBLIC_KEY"))


def _split(key: str):
    """DB_HOST -> ('DB', 'HOST'); DATABASE_URL -> ('DATABASE', 'URL'); REDIS_CACHE_HOST -> ('REDIS_CACHE', 'HOST')."""
    k = key.upper()
    for pre, proto in sorted(PREFIXES, key=lambda x: -len(x[0])):
        if k == pre or k.startswith(pre + "_"):
            rest = k[len(pre) + 1:]
            parts = rest.split("_") if rest else []
            if not parts:
                return None
            role = "_".join(parts[-2:]) if "_".join(parts[-2:]) in SECRET else parts[-1]
            group = "_".join([pre, *parts[:-len(role.split("_"))]])
            return pre, proto, group, role
    return None


SQL_DEPS = {"pg": "postgres", "postgres": "postgres", "pg-promise": "postgres", "@neondatabase/serverless": "postgres",
            "mysql": "mysql", "mysql2": "mysql", "mariadb": "mysql", "mssql": "mssql", "tedious": "mssql",
            "oracledb": "oracle", "psycopg": "postgres", "psycopg2": "postgres", "psycopg2-binary": "postgres",
            "asyncpg": "postgres", "mysqlclient": "mysql", "pymysql": "mysql", "aiomysql": "mysql", "pyodbc": "mssql",
            "cx_oracle": "oracle"}


def dep_sql_protocol(root: Path, compose: dict | None = None) -> str | None:
    """The one SQL protocol a project's dependencies (package.json, requirements*.txt, pyproject.toml) or compose
    services point to, for `DB_*` / `DATABASE_URL` keys without a driver or URL scheme; None when none or several."""
    found = set()
    pj = root / "package.json"
    if pj.is_file():
        try:
            d = json.loads(pj.read_text(errors="replace"))
            for sec in ("dependencies", "devDependencies", "optionalDependencies"):
                found |= {SQL_DEPS[k.lower()] for k in (d.get(sec) or {}) if k.lower() in SQL_DEPS}
        except (OSError, ValueError, AttributeError):
            pass
    for f in [*root.glob("requirements*.txt"), root / "pyproject.toml"]:
        if f.is_file():
            try:
                txt = f.read_text(errors="replace").lower()
            except OSError:
                continue
            found |= {v for k, v in SQL_DEPS.items() if re.search(rf"(^|[\s\"'\[])({re.escape(k)})\s*([<>=~!\[;\"',]|$)", txt, re.M)}
    if not found and compose:
        found = {c["protocol"] for c in compose.values() if c.get("protocol") in ("postgres", "mysql", "mssql", "oracle")}
    return found.pop() if len(found) == 1 else None


# ------------------------------------------------------------------ index-time pass
SPRING_SKIP = {"h2", "hsqldb", "derby", "sqlite"}
_SKIP = presets.skip_dirs("common")


def read_spring_datasources(root: Path) -> list:
    """`spring.datasource.url` in application*.properties / *.yml (#41 step 3). Embedded H2/HSQLDB/Derby/SQLite skipped."""
    out, files = [], []
    for pat in ("**/application*.properties", "**/application*.yml", "**/application*.yaml"):
        files += [p for p in root.glob(pat) if _SKIP.isdisjoint(p.parts)]
    for f in list(dict.fromkeys(files))[:20]:
        try:
            txt = f.read_text()
        except Exception:
            continue
        rel = str(f.relative_to(root))
        props = {}
        if f.suffix == ".properties":
            for m in re.finditer(r"^(spring\.datasource\.\S+?)\s*=\s*(.+)$", txt, re.M):
                props[m.group(1).strip()] = m.group(2).strip()
        else:
            for m in re.finditer(r"^spring\.datasource\.(\S+?)\s*:\s*(.+)$", txt, re.M):
                props[f"spring.datasource.{m.group(1)}"] = m.group(2).strip().strip("\"'")
            block = re.search(r"(?m)^spring:\s*$\n((?:[ \t]+.*\n)*)", txt)
            if block:
                ds = re.search(r"(?m)^[ \t]+datasource:\s*$\n((?:[ \t]+.*\n)*)", block.group(1))
                if ds:
                    for m in re.finditer(r"(?m)^[ \t]+(url|username|password|driver-class-name)\s*:\s*(.+)$", ds.group(1)):
                        props[f"spring.datasource.{m.group(1)}"] = m.group(2).strip().strip("\"'")
        url = props.get("spring.datasource.url")
        if not url:
            continue
        em = re.fullmatch(r"\$\{(\w+)(?::([^}]*))?\}", url)
        line = next((i for i, L in enumerate(txt.splitlines(), 1)
                     if "datasource.url" in L or re.match(r"\s+url\s*:", L)), 1)
        fact = {"datasource": "spring", "protocol": None, "file": rel, "line": line,
                "var": "spring.datasource", "module": rel, "library": "spring", "tables": []}
        if em:
            fact["url"] = ("env", em.group(1), em.group(2))
            d = parse_dsn(em.group(2) or "") if em.group(2) else None
            fact["protocol"] = (d["protocol"] if d else None) or "sql"
        else:
            d = parse_dsn(url)
            if not d:
                continue
            if d["protocol"] in SPRING_SKIP:
                continue
            fact["url"] = ("lit", url)
            fact["protocol"] = d["protocol"]
        if fact["protocol"] in SPRING_SKIP or fact["protocol"] is None:
            continue
        pw = props.get("spring.datasource.password")
        if pw and not pw.startswith("${"):
            fact["password"] = ("lit", f"{rel}:{line}")
        elif pw and (pm := re.fullmatch(r"\$\{(\w+)(?::([^}]*))?\}", pw)):
            fact["password"] = ("env", pm.group(1), None)
        out.append(fact)
    return out


def _flatten_map(obj, prefix="") -> dict:
    out = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            key = f"{prefix}.{k}" if prefix else str(k)
            if isinstance(v, dict):
                out.update(_flatten_map(v, key))
            elif v is not None and not isinstance(v, (list, bool)):
                out[key] = str(v)
    return out


def _spring_files(root: Path) -> list[Path]:
    files = []
    for pat in ("**/application*.properties", "**/application*.yml", "**/application*.yaml"):
        files += [p for p in root.glob(pat) if _SKIP.isdisjoint(p.parts)]
    return list(dict.fromkeys(files))[:20]


def _spring_props(path: Path) -> dict:
    try:
        txt = path.read_text(errors="replace")
    except OSError:
        return {}
    props = {}
    if path.suffix == ".properties":
        for m in re.finditer(r"^([A-Za-z0-9_.-]+)\s*=\s*(.+)$", txt, re.M):
            props[m.group(1).strip()] = m.group(2).strip().strip("\"'")
        return props
    try:
        import yaml
        data = yaml.safe_load(txt)
        if isinstance(data, dict):
            return _flatten_map(data)
    except Exception:  # noqa: BLE001
        pass
    return props


_SPRING_URL = (
    ("spring.data.redis.url", "redis"), ("spring.redis.url", "redis"),
    ("spring.data.mongodb.uri", "mongodb"), ("spring.data.mongodb.uri", "mongodb"),
    ("spring.elasticsearch.uris", "elasticsearch"), ("spring.kafka.bootstrap-servers", "kafka"),
    ("spring.rabbitmq.addresses", "amqp"),
)
_SPRING_HOST = (
    ("spring.data.redis.host", "spring.data.redis.port", "redis"),
    ("spring.redis.host", "spring.redis.port", "redis"),
    ("spring.mail.host", "spring.mail.port", "smtp"),
    ("spring.rabbitmq.host", "spring.rabbitmq.port", "amqp"),
    ("spring.data.mongodb.host", "spring.data.mongodb.port", "mongodb"),
)


def _spring_val(raw: str):
    if not raw:
        return None
    em = re.fullmatch(r"\$\{(\w+)(?::([^}]*))?\}", raw.strip())
    if em:
        return ("env", em.group(1), em.group(2))
    return ("lit", raw.strip().strip("\"'"))


def read_spring_services(root: Path) -> list:
    """Spring redis / mail / mongo / kafka / rabbit / elasticsearch besides `spring.datasource.url`."""
    out = []
    for f in _spring_files(root):
        props = _spring_props(f)
        rel = _rel_to(f, root)
        for key, proto in _SPRING_URL:
            raw = props.get(key)
            if not raw:
                continue
            first = raw.split(",")[0].strip()
            val = _spring_val(first)
            if not val:
                continue
            fact = {"config_file": True, "protocol": proto, "file": rel, "line": 1, "var": key,
                    "module": rel, "library": "spring", "src": f"file:{rel}"}
            if val[0] == "lit" and "://" not in val[1] and proto == "kafka":
                host, _, port = val[1].partition(":")
                fact["host"] = ("lit", host)
                fact["port"] = ("lit", port) if port.isdigit() else None
            elif val[0] == "lit" and "://" not in val[1]:
                fact["host"] = val
            else:
                fact["url"] = val if val[0] == "env" or "://" in str(val[1]) else None
                if fact.get("url") is None and val[0] == "lit":
                    fact["host"] = val
            if fact.get("url") or fact.get("host"):
                out.append(fact)
        for host_k, port_k, proto in _SPRING_HOST:
            raw = props.get(host_k)
            if not raw:
                continue
            fact = {"config_file": True, "protocol": proto, "file": rel, "line": 1, "var": host_k,
                    "module": rel, "library": "spring", "src": f"file:{rel}",
                    "host": _spring_val(raw), "port": _spring_val(props[port_k]) if props.get(port_k) else None}
            pw = props.get(host_k.rsplit(".", 1)[0] + ".password")
            if pw and not str(pw).startswith("${"):
                fact["password"] = ("lit", f"{rel}:1")
            elif pw and (pm := re.fullmatch(r"\$\{(\w+)(?::([^}]*))?\}", str(pw))):
                fact["password"] = ("env", pm.group(1), None)
            out.append(fact)
    return out


_RAILS_ADAPTER = {"postgresql": "postgres", "postgres": "postgres", "postgis": "postgres",
                  "mysql2": "mysql", "mysql": "mysql", "trilogy": "mysql",
                  "sqlserver": "mssql", "oracle_enhanced": "oracle"}
_ERB_ENV = re.compile(r"ENV(?:\.fetch)?\s*[\[(]\s*['\"]([A-Z][A-Z0-9_]*)['\"]")


def _rails_val(v):
    if v is None:
        return None
    s = str(v).strip()
    m = _ERB_ENV.search(s)
    if m:
        return ("env", m.group(1), None)
    if "<%" in s:
        return None
    return ("lit", s) if s else None


def read_rails_database(root: Path) -> list:
    """Rails `config/database.yml` adapters / hosts (sqlite skipped)."""
    path = root / "config" / "database.yml"
    if not path.is_file():
        found = list(root.glob("**/config/database.yml"))
        path = found[0] if found else None
    if path is None or not path.is_file():
        return []
    try:
        import yaml
        data = yaml.safe_load(path.read_text(errors="replace")) or {}
    except Exception:  # noqa: BLE001
        return []
    if not isinstance(data, dict):
        return []
    rel = _rel_to(path, root)
    order = [k for k in ("production", "default", "development") if k in data] + [k for k in data if k not in ("production", "default", "development", "test")]
    out, seen = [], set()
    for name in order:
        spec = data.get(name)
        if not isinstance(spec, dict):
            continue
        adapter = str(spec.get("adapter") or "").lower()
        proto = _RAILS_ADAPTER.get(adapter)
        if not proto:
            continue
        fact = {"config_file": True, "protocol": proto, "file": rel, "line": 1,
                "var": f"database.yml:{name}", "module": rel, "library": "rails", "src": f"file:{rel}",
                "resource": spec.get("database") if isinstance(spec.get("database"), str) else None}
        if spec.get("url"):
            fact["url"] = _rails_val(spec.get("url"))
        else:
            fact["host"] = _rails_val(spec.get("host"))
            fact["port"] = _rails_val(spec.get("port")) if spec.get("port") is not None else None
        if not fact.get("url") and not fact.get("host"):
            continue
        key = (proto, str(fact.get("url") or fact.get("host")))
        if key in seen:
            continue
        seen.add(key)
        pw = spec.get("password")
        if isinstance(pw, str) and "<%" not in pw and pw:
            fact["password"] = ("lit", f"{rel}:1")
        elif isinstance(pw, str) and (m := _ERB_ENV.search(pw)):
            fact["password"] = ("env", m.group(1), None)
        out.append(fact)
    return out


_HELM_PROTO = (
    ("postgres", "postgres"), ("postgresql", "postgres"), ("mysql", "mysql"), ("mariadb", "mysql"),
    ("redis", "redis"), ("mongodb", "mongodb"), ("mongo", "mongodb"), ("smtp", "smtp"), ("mail", "smtp"),
    ("kafka", "kafka"), ("rabbitmq", "amqp"), ("amqp", "amqp"), ("elasticsearch", "elasticsearch"),
    ("opensearch", "elasticsearch"), ("memcached", "memcached"),
)
_ADDR_TAIL = ("host", "hostname", "url", "uri", "endpoint", "address", "addr")


def _helm_files(root: Path) -> list[Path]:
    files = []
    for pat in ("**/values.yaml", "**/values.yml", "**/charts/**/values.yaml"):
        files += [p for p in root.glob(pat) if _SKIP.isdisjoint(p.parts)]
    return list(dict.fromkeys(files))[:20]


def read_helm_values(root: Path) -> list:
    """Database / cache / mail addresses from Helm `values.yaml`."""
    out = []
    try:
        import yaml
    except ImportError:
        return out
    for f in _helm_files(root):
        try:
            data = yaml.safe_load(f.read_text(errors="replace")) or {}
        except Exception:  # noqa: BLE001
            continue
        flat = _flatten_map(data)
        rel = _rel_to(f, root)
        for key, raw in flat.items():
            low = key.lower()
            tail = low.rsplit(".", 1)[-1]
            if tail not in _ADDR_TAIL and not tail.endswith("host") and "url" not in tail:
                continue
            proto = next((p for tok, p in _HELM_PROTO if tok in low), None)
            if not proto:
                continue
            val = _spring_val(raw)
            if not val:
                continue
            fact = {"config_file": True, "protocol": proto, "file": rel, "line": 1, "var": key,
                    "module": rel, "library": "helm", "src": f"file:{rel}"}
            if (val[0] == "lit" and "://" in val[1]) or (val[0] == "env" and tail in ("url", "uri", "endpoint")):
                fact["url"] = val
            else:
                fact["host"] = val
            out.append(fact)
    return out


def read_k8s_env(root: Path) -> dict:
    """Non-secret container env values from Kubernetes manifests: {KEY: (value, file:line)}."""
    out = {}
    try:
        import yaml
    except ImportError:
        return out
    files = []
    for pat in ("**/*.yaml", "**/*.yml"):
        for p in root.glob(pat):
            if not _SKIP.isdisjoint(p.parts):
                continue
            name = p.name.lower()
            if name in ("values.yaml", "values.yml") or "chart" in p.parts:
                continue
            files.append(p)
            if len(files) >= 40:
                break
    for f in files:
        try:
            docs = list(yaml.safe_load_all(f.read_text(errors="replace")))
        except Exception:  # noqa: BLE001
            continue
        rel = _rel_to(f, root)
        for doc in docs:
            if not isinstance(doc, dict) or doc.get("kind") not in (
                    "Deployment", "StatefulSet", "DaemonSet", "Job", "CronJob", "Pod", "ReplicaSet"):
                continue
            spec = doc.get("spec") or {}
            tmpl = ((spec.get("template") or {}).get("spec") if isinstance(spec.get("template"), dict) else spec) or {}
            if doc.get("kind") == "CronJob":
                tmpl = ((((spec.get("jobTemplate") or {}).get("spec") or {}).get("template") or {}).get("spec")) or {}
            for c in (tmpl.get("containers") or []) if isinstance(tmpl, dict) else []:
                if not isinstance(c, dict):
                    continue
                for env in c.get("env") or []:
                    if not isinstance(env, dict) or not env.get("name") or "value" not in env:
                        continue
                    k, v = str(env["name"]), str(env.get("value") or "")
                    if not v or _secret(k) or k in out:
                        continue
                    if "://" in v:
                        v = re.sub(r"(://[^:/@\s]*):[^@/\s]+@", r"\1:***@", v)
                    out[k] = (v, f"{rel}:1")
    return out


_TF_ENGINE = {"postgres": "postgres", "postgresql": "postgres", "mysql": "mysql", "mariadb": "mysql",
              "aurora-postgresql": "postgres", "aurora-mysql": "mysql", "sqlserver-ee": "mssql"}
_TF_RES = {
    "aws_db_instance": None, "aws_rds_cluster": None, "google_sql_database_instance": "postgres",
    "azurerm_postgresql_flexible_server": "postgres", "azurerm_mysql_flexible_server": "mysql",
    "aws_elasticache_cluster": "redis", "aws_elasticache_replication_group": "redis",
    "aws_s3_bucket": "s3", "google_storage_bucket": "s3", "aws_mq_broker": "amqp",
    "aws_msk_cluster": "kafka", "aws_elasticsearch_domain": "elasticsearch",
    "aws_opensearch_domain": "elasticsearch",
}
_TF_BLOCK = re.compile(r'resource\s+"([^"]+)"\s+"([^"]+)"\s*\{', re.M)
_TF_ATTR = re.compile(r'^\s*([A-Za-z0-9_]+)\s*=\s*"([^"]*)"', re.M)


def read_terraform(root: Path) -> list:
    """Terraform resources that name a database, cache, broker or bucket."""
    out = []
    files = [p for p in root.glob("**/*.tf") if _SKIP.isdisjoint(p.parts)][:40]
    for f in files:
        try:
            txt = f.read_text(errors="replace")
        except OSError:
            continue
        rel = _rel_to(f, root)
        for m in _TF_BLOCK.finditer(txt):
            kind, name = m.group(1), m.group(2)
            if kind not in _TF_RES:
                continue
            start = m.end()
            depth, i = 1, start
            while i < len(txt) and depth:
                if txt[i] == "{":
                    depth += 1
                elif txt[i] == "}":
                    depth -= 1
                i += 1
            body = txt[start:i]
            attrs = {a.group(1): a.group(2) for a in _TF_ATTR.finditer(body)}
            proto = _TF_RES[kind]
            if proto is None:
                proto = _TF_ENGINE.get((attrs.get("engine") or attrs.get("engine_type") or "postgres").lower(), "postgres")
            host = attrs.get("address") or attrs.get("endpoint") or attrs.get("host") or attrs.get("bucket") \
                or attrs.get("cluster_endpoint") or attrs.get("fqdn")
            line = txt[:m.start()].count("\n") + 1
            fact = {"config_file": True, "protocol": proto, "file": rel, "line": line,
                    "var": f"{kind}.{name}", "module": rel, "library": "terraform", "src": f"file:{rel}",
                    "resource": attrs.get("bucket") or attrs.get("name") or attrs.get("identifier") or name}
            if host:
                if "://" in host:
                    fact["url"] = ("lit", host)
                else:
                    # endpoint is often host:port
                    h, _, p = host.partition(":")
                    fact["host"] = ("lit", h)
                    if p.isdigit():
                        fact["port"] = ("lit", p)
            else:
                fact["host"] = ("lit", f"{kind}.{name}")
                fact["address_as_config"] = True
            if attrs.get("password"):
                fact["password"] = ("lit", f"{rel}:{line}")
            out.append(fact)
    return out


def read_config_formats(root: Path) -> list:
    """Spring services, Rails database.yml, Helm values and Terraform resources as external facts."""
    return [*read_spring_services(root), *read_rails_database(root), *read_helm_values(root), *read_terraform(root)]


CONNECTION_EDGE_KINDS = ("READS_TABLE", "WRITES_TABLE", "READS_COLUMN", "WRITES_COLUMN", "MENTIONS_COLUMN")


def table_connections(builder) -> int:
    """`attrs.connections` of a table node: `{connection: edge count}` over its table / column edges that carry
    `attrs.connection` (most used first). One table name used on several connections stays one node. Not tied to an ORM:
    a plugin only has to set `attrs.connection` on its table / column edges."""
    counts: dict[str, dict[str, int]] = {}
    for e in builder.edges.values():
        conn = (e.attrs or {}).get("connection")
        if e.kind not in CONNECTION_EDGE_KINDS or not conn:
            continue
        key = e.dst.split(":", 1)[1]
        tid = f"table:{key}" if e.dst.startswith("table:") else f"table:{key.rsplit('.', 1)[0]}"
        counts.setdefault(tid, {})
        counts[tid][conn] = counts[tid].get(conn, 0) + 1
    n = 0
    for tid, c in counts.items():
        node = builder.nodes.get(tid)
        if node is not None:
            node.attrs["connections"] = dict(sorted(c.items(), key=lambda kv: (-kv[1], kv[0])))
            n += 1
    return n


def attach(builder, root: Path) -> dict:
    root = Path(root)
    builder.root = root
    table_connections(builder)
    envs = {n.id[len("env:"):]: n for n in builder.nodes.values() if n.kind == "env"}
    conns = [n for n in builder.nodes.values() if n.kind == "connection"]
    # Spring datasources before the empty-check so a repo with only application*.properties still indexes (#41)
    if (spring := read_spring_datasources(root)):
        jpa_orm = sorted({n.name for n in builder.nodes.values()
                          if n.kind == "table" and (
                              (n.attrs or {}).get("orm") in ("Entity", "Table")
                              or (n.attrs or {}).get("via") in ("spring-data", "exposed"))})
        for f in spring:
            f["tables"] = jpa_orm
        builder.external_facts = getattr(builder, "external_facts", []) + spring
    if (more := read_config_formats(root)):
        builder.external_facts = getattr(builder, "external_facts", []) + more
    facts = getattr(builder, "external_facts", None) or []
    # model calls made from test code are fixtures, not systems the application talks to (as for third-party HTTP)
    llm = [n for n in builder.nodes.values() if (n.attrs or {}).get("llm_calls") and not n.attrs.get("test")]
    # Cloud SDK calls (boto3, S3Client, Storage::disk, …) can be the only signal — do not return
    # before attach_sdk. http_other / compose-only brokers still run through the loops below.
    ex = read_env_example(root)
    for k, v in read_k8s_env(root).items():
        ex.setdefault(k, v)
    compose = read_compose(root)
    readers: dict = {}
    for e in builder.edges.values():
        if e.kind == "READS_ENV":
            readers.setdefault(e.dst, []).append(e)
    st = {"systems": 0, "connects": 0, "from_connections": 0, "compose_services": len(compose)}

    def val(key):
        v = ex.get(key)
        return v[0] if v else None

    def resolve(proto, host_key=None, port_key=None, url_key=None, host_val=None, port_val=None, src_hint=None):
        """(target, attrs, confidence) for an address."""
        a = {}
        if url_key:
            d = parse_dsn(val(url_key) or "")
            if d:
                proto = d["protocol"] if (not proto or proto == "sql") else proto
                a.update({k: d[k] for k in ("scheme", "resource", "user", "tls") if d.get(k) is not None})
                a["credential_in_url"] = d["has_password"] or None
                host, port = d["host"], d["port"]
                src = ("env-example", ex[url_key][1])
            else:
                host, port, src = None, None, None
        else:
            host = (host_val if host_val is not None else val(host_key) if host_key else None)
            pv = port_val if port_val is not None else val(port_key) if port_key else None
            port = int(pv) if pv and str(pv).isdigit() else None
            src = ("env-example", ex[host_key][1]) if host_key and val(host_key) else (src_hint if host_val else None)
        if proto is None:
            return None
        if host and host.lower() in compose:
            c = compose[host.lower()]
            a.update({"deployment_name": host.lower(), "image": c["image"], "compose_file": c["file"]})
            port = port or c["port"]
            return target_of(host.lower(), port or PORTS.get(proto)), {**a, "address_source": "compose",
                                                                       "address_at": src[1] if src else c["file"]}, "resolved", proto
        if host and host.lower() not in LOOPBACK and re.match(r"^[A-Za-z0-9.\-]+$", host):
            return target_of(host.lower(), port or PORTS.get(proto)), {**a, "address_source": src[0] if src else "literal",
                                                                       "address_at": src[1] if src else None}, \
                "resolved" if src and src[0] == "env-example" else "exact", proto
        key = url_key or host_key
        if key is None:
            return None
        if host:
            a["address_default"] = target_of(host.lower(), port or PORTS.get(proto))
        return f"env:{key}", {**a, "address_source": "env"}, "heuristic", proto

    def node(proto, target, attrs, conf):
        nid = builder.add_node("external", f"{proto}:{target}", f"{proto}:{target}", fqn=f"{proto}:{target}",
                               attrs={"protocol": proto, "target": target, "confidence": conf})
        n = builder.nodes[nid]
        for k, v in attrs.items():
            if v not in (None, "", []):
                n.attrs.setdefault(k, v)
        if ":" in target and not target.startswith(("env:", "config:")):
            h, _, p = target.rpartition(":")
            # host:port only. `aws` targets such as `sqs:env:QUEUE` and `secretsmanager:prod/db` are not addresses.
            if p.isdigit():
                n.attrs.setdefault("host", h)
                n.attrs.setdefault("port", int(p))
                if n.attrs.get("tls") is None and int(p) in TLS_PORTS.get(proto, set()):
                    n.attrs["tls"] = True
        if nid not in seen:
            seen.add(nid)
            st["systems"] += 1
        return nid

    seen: set = set()
    used_keys: set = set()

    def cred(nid, keys):
        for k in keys:
            eid = f"env:{k}"
            if eid in builder.nodes:
                builder.add_edge(nid, eid, "CREDENTIAL_FROM", None, None, "resolved", secret_kind=_cred_kind(k))
                builder.nodes[nid].attrs.setdefault("credential_source", "env")
                builder.nodes[nid].attrs.setdefault("credential_at", f"env:{k}")

    # ---- Laravel connections (config/database.php) -> external of their driver and host
    cfg = {n.id[len("config:"):]: n for n in builder.nodes.values() if n.kind == "config"}
    default = None
    dn = cfg.get("database.default")
    if dn is not None:
        da = dn.attrs or {}
        envk = (da.get("env") or [None])[0]
        default = (val(envk) if envk else None) or (da.get("env_default") or [None])[0] or da.get("value")
    used = {e.dst for e in builder.edges.values() if e.kind == "USES_CONNECTION"}
    templates = {"sqlite", "mysql", "mariadb", "pgsql", "sqlsrv"}
    for c in conns:
        name = c.id.split(":", 1)[1]
        if name in templates and name != default and c.id not in used:
            continue
        base = f"database.connections.{name}"

        def leaf(k):
            n = cfg.get(f"{base}.{k}")
            a = (n.attrs or {}) if n else {}
            ek = (a.get("env") or [None])[0]
            return ek, (val(ek) if ek and val(ek) else None) or (a.get("value") if "value" in a else None) or \
                ((a.get("env_default") or [None])[0]), n
        drv = (leaf("driver")[1]) or name
        proto = DRIVERS.get(str(drv).lower(), SCHEMES.get(str(drv).lower()))
        if proto is None:
            continue
        hk, hv, hn = leaf("host")
        pk, pv, _ = leaf("port")
        uk, uv, _ = leaf("url")
        r = None
        if uk and val(uk):
            r = resolve(proto, url_key=uk)
        if r is None:
            if hk:
                r = resolve(proto, host_key=hk, port_key=pk) or None
                if r and r[0].startswith("env:") and hv:
                    pass
            elif hv:
                r = resolve(proto, host_val=str(hv), port_val=pv, src_hint=("config", f"config:{base}.host"))
        if r is None:
            continue
        target, attrs, conf, proto = r
        nid = node(proto, target, {**attrs, "library": "laravel", "connection": name}, conf)
        builder.add_edge(c.id, nid, "CONNECTS_TO", c.file, c.line, conf, op="query", via=f"connection {name}")
        if hn is not None:
            builder.add_edge(nid, hn.id, "CONFIGURED_BY", None, None, conf)
        if hk:
            used_keys.add(hk)
            if f"env:{hk}" in builder.nodes:
                builder.add_edge(nid, f"env:{hk}", "CONFIGURED_BY", None, None, conf)
        for k in ("password", "username"):
            ck, _cv, cn = leaf(k)
            if k == "password" and ck:
                cred(nid, [ck])
                used_keys.add(ck)
            elif k == "password" and cn is not None and (cn.attrs or {}).get("value"):
                builder.nodes[nid].attrs["credential_source"] = "literal"
                builder.nodes[nid].attrs["credential_at"] = cn.id
        st["from_connections"] += 1

    # ---- facts from language plugins (Python settings dicts / URLs)
    defaults_at: set = set()

    def code_default(key, default, f):
        """`os.environ.get("K", "db")`: the in-code default stands in for a missing .env.example value."""
        if default and key not in ex and not _secret(key):
            at = f"{f['file']}:{f['line']}"
            ex[key] = (default, at)
            defaults_at.add(at)

    for f in facts:
        u = f.get("url")
        r = None
        if u is not None:
            if u[0] == "lit":
                d = parse_dsn(u[1])
                if d and f.get("client") and (d["host"] or "").lower() in LOOPBACK:
                    continue                                   # redis.from_url("redis://localhost"): no system
                if d:
                    # an HTTP endpoint of a client that speaks another protocol over it (boto3 S3 endpoint_url)
                    pr = f["protocol"] if f.get("client") and d["protocol"] in ("http", "https") and f["protocol"] else d["protocol"]
                    host, port = d["host"], d["port"]
                    a = {"address_source": "literal", "address_at": f"{f['file']}:{f['line']}",
                         **{k: d[k] for k in ("scheme", "resource", "user", "tls") if d.get(k) is not None}}
                    if host and host.lower() in compose:
                        c = compose[host.lower()]
                        a.update({"deployment_name": host.lower(), "image": c["image"], "compose_file": c["file"],
                                  "address_source": "compose"})
                        port = port or c["port"]
                    r = (target_of(host, port), a, "exact", pr)
                    if d["has_password"]:
                        r[1].update(credential_source="literal", credential_at=f"{f['file']}:{f['line']}")
                elif f.get("host_only") and f["protocol"]:
                    r = resolve(f["protocol"], host_val=u[1], src_hint=("literal", f"{f['file']}:{f['line']}"))
            elif u[0] == "config":
                cn = builder.nodes.get(f"config:{u[1]}")
                ca = (cn.attrs or {}) if cn else {}
                ek = (ca.get("env") or [None])[0]
                lit = ca.get("value") if isinstance(ca.get("value"), str) else None
                if ek:
                    r = resolve(f["protocol"] or "sql", url_key=ek)
                    if r is None:
                        r = (f"env:{ek}", {"address_source": "env", "address_at": f"config:{u[1]}"}, "heuristic",
                             f["protocol"] or "sql")
                elif lit:
                    d = parse_dsn(lit)
                    if d and not (f.get("client") and (d["host"] or "").lower() in LOOPBACK):
                        r = (target_of(d["host"], d["port"]),
                             {"address_source": "config", "address_at": f"config:{u[1]}",
                              **{k: d[k] for k in ("scheme", "resource", "user", "tls") if d.get(k) is not None}},
                             "resolved", d["protocol"])
                        if d.get("has_password"):
                            r[1].update(credential_source="literal", credential_at=f"config:{u[1]}")
            else:
                code_default(u[1], u[2], f)
                r = resolve(f["protocol"], url_key=u[1]) if not f.get("host_only") else resolve(f["protocol"], host_key=u[1])
                if r is None and f["protocol"]:
                    r = (f"env:{u[1]}", {"address_source": "env"}, "heuristic", f["protocol"])
        else:
            h, p = f.get("host"), f.get("port")
            pv = p[1] if p and p[0] == "lit" else (p[2] if p and p[0] == "env" else None)
            proto = f["protocol"] or (dep_sql_protocol(root, compose) if f["var"].startswith("DATABASE") else None) or "sql"
            if h[0] == "lit":
                r = resolve(proto, host_val=h[1], port_val=pv, src_hint=("literal", f"{f['file']}:{f['line']}"))
                if f.get("client") and (r is None or r[0].startswith("env:")):
                    continue                                   # a client pointed at the local machine: no system
                if r is None or r[0].startswith("env:"):
                    r = (f"config:{f['module']}.{f['var']}", {"address_source": "config", "address_at": f"{f['file']}:{f['line']}",
                                                "address_default": target_of(h[1] or "localhost", pv or PORTS.get(proto))}, "heuristic", proto)
            elif h[0] == "env":
                code_default(h[1], h[2], f)
                r = resolve(proto, host_key=h[1], port_val=pv)
            elif h[0] == "config":
                cn = builder.nodes.get(f"config:{h[1]}")
                ca = (cn.attrs or {}) if cn else {}
                ek = (ca.get("env") or [None])[0]
                lit = ca.get("value") if isinstance(ca.get("value"), str) else None
                if ek:
                    r = resolve(proto, host_key=ek, port_val=pv)
                elif lit:
                    r = resolve(proto, host_val=lit, port_val=pv, src_hint=("config", f"config:{h[1]}"))
        if r is None and not f.get("address_as_config"):
            continue
        if r is not None:
            target, attrs, conf, proto = r
        else:
            target, attrs, conf, proto = f"config:{f['var']}", {}, "heuristic", f["protocol"]
        if attrs.get("address_source") == "env-example" and attrs.get("address_at") in defaults_at:
            attrs = {**attrs, "address_source": "code-default"}
        if f.get("datasource"):    # an ORM datasource (Prisma): the tables of its models live in the system (#41)
            nid = node(proto, target, {**attrs, "library": f["library"], "datasource": f["datasource"],
                                       "declared_at": f"{f['file']}:{f['line']}"}, conf)
            for t in f["tables"]:
                tid = f"table:{t}"
                if tid in builder.nodes:
                    builder.nodes[tid].attrs.setdefault("system", nid)
                    builder.add_edge(tid, nid, "CONNECTS_TO", f["file"], f["line"], conf, op="table",
                                     via=f"{f['library']} datasource {f['datasource']}")
                    st["tables"] = st.get("tables", 0) + 1
            if u is not None and u[0] == "env" and attrs.get("credential_in_url"):
                builder.nodes[nid].attrs.setdefault("credential_source", "env")
                builder.nodes[nid].attrs.setdefault("credential_at", f"env:{u[1]}")
                if f"env:{u[1]}" in builder.nodes:
                    builder.add_edge(nid, f"env:{u[1]}", "CREDENTIAL_FROM", None, None, "resolved", secret_kind="url password")
        elif f.get("config_file"):   # Spring / Rails / Helm / Terraform (#114)
            if f.get("address_as_config"):
                proto = f["protocol"]
                target = f"config:{f['var']}"
                attrs = {"address_source": "config", "address_at": f"{f['file']}:{f['line']}",
                         "resource": f.get("resource")}
                conf = "heuristic"
            else:
                if r is None:
                    continue
                target, attrs, conf, proto = r
            nid = node(proto, target, {**attrs, "setting": f["var"], "library": f.get("library"),
                                       "resource": f.get("resource")}, conf)
            src = f.get("src")
            if src and src in builder.nodes:
                builder.add_edge(src, nid, "CONNECTS_TO", f["file"], f["line"], conf, op="configure",
                                 via=f"{f.get('library') or 'config'} {f['var']}")
        elif f.get("client"):        # a client constructor in code (#77)
            src = f["src"]
            src_n = builder.nodes.get(src)
            # same rule as #42 HTTP: test-only callers do not attach systems (attach runs before tests_index)
            if str(src).startswith("test:") or (src_n is not None and (
                    src_n.kind == "test" or (src_n.attrs or {}).get("test"))):
                continue
            nid = node(proto, target, {**attrs, "client": f["var"], "library": f["client"], "resource": f.get("resource")}, conf)
            builder.add_edge(src, nid, "CONNECTS_TO", f["file"], f["line"], conf, op="connect", via=f"client {f['var']}")
        else:
            nid = node(proto, target, {**attrs, "setting": f["var"], "resource": f.get("resource")}, conf)
            builder.add_edge(f["src"], nid, "CONNECTS_TO", f["file"], f["line"], conf, op="configure", via=f"setting {f['var']}")
        st["connects"] += 1
        for kk in ([u[1]] if u is not None and u[0] == "env" else []) + ([f["host"][1]] if f.get("host") and f["host"][0] == "env" else []):
            if f"env:{kk}" in builder.nodes:
                builder.add_edge(nid, f"env:{kk}", "CONFIGURED_BY", None, None, conf)
            if not f.get("datasource"):      # the code reading a datasource's key still connects through it
                used_keys.add(kk)
        pw = f.get("password")
        if pw and pw[0] == "env":
            cred(nid, [pw[1]])
            builder.nodes[nid].attrs.setdefault("credential_source", "env")
            builder.nodes[nid].attrs.setdefault("credential_at", f"env:{pw[1]}")
            used_keys.add(pw[1])
        elif pw and pw[0] == "config":
            cn = builder.nodes.get(f"config:{pw[1]}")
            ca = (cn.attrs or {}) if cn else {}
            ek = (ca.get("env") or [None])[0]
            if ek:
                cred(nid, [ek])
                builder.nodes[nid].attrs.setdefault("credential_source", "env")
                builder.nodes[nid].attrs.setdefault("credential_at", f"env:{ek}")
            elif ca.get("value"):
                builder.nodes[nid].attrs.update(credential_source="literal", credential_at=f"config:{pw[1]}")
        elif pw:
            builder.nodes[nid].attrs.update(credential_source="literal", credential_at=pw[1])

    # ---- model calls (#66 attrs.llm_calls) -> external:llm:<provider>, the API-key env var as the credential (#77)
    for n in llm:
        for c in n.attrs["llm_calls"]:
            prov = c.get("provider")
            if not prov:
                continue
            base = parse_dsn(c["base_url"]) if c.get("base_url") else None
            host = base["host"] if base else None
            if host and host.lower() not in LOOPBACK:
                target, a = target_of(host.lower(), base["port"]), {"address_source": "literal", "tls": base.get("tls")}
            else:
                target, a = prov, {"address_source": "provider", **({"address_default": target_of(host, base["port"])} if host else {})}
            nid = node("llm", target, {**a, "provider": prov, "address_at": f"{n.file}:{c.get('line')}"}, "exact" if host else "resolved")
            models = builder.nodes[nid].attrs.setdefault("models", [])
            if c.get("model") and c["model"] not in models:
                models.append(c["model"])
            builder.add_edge(n.id, nid, "CONNECTS_TO", n.file, c.get("line"), "resolved", op=c.get("op") or "model call",
                             via=f"model {c['model']}" if c.get("model") else f"{prov} client")
            st["connects"] += 1
            cred(nid, [k for k in LLM_KEYS.get(prov, ()) if k in envs])
            used_keys.update(k for k in LLM_KEYS.get(prov, ()) if k in envs)
            for k in LLM_CONFIG.get(prov, ()):
                if k in envs or k in ex:
                    eid = f"env:{k}"
                    if eid not in builder.nodes:
                        builder.add_node("env", k, k, attrs={"source": "llm"})
                    builder.add_edge(nid, eid, "CONFIGURED_BY", None, None, "resolved")
                    used_keys.add(k)
    # agents name a model: USES_MODEL -> the provider's external:llm node (#113)
    agents = [n for n in builder.nodes.values() if n.kind == "agent" and not (n.attrs or {}).get("test")]
    llm_nodes = {n.id: n for n in builder.nodes.values() if n.kind == "external" and n.id.startswith("external:llm:")}
    for ag in agents:
        model = (ag.attrs or {}).get("model")
        fw = (ag.attrs or {}).get("framework") or ""
        prov = None
        if isinstance(model, str):
            low = model.lower()
            if low.startswith(("gpt", "o1", "o3", "o4")):
                prov = "openai"
            elif "claude" in low:
                prov = "anthropic"
            elif "llama" in low or "mistral" in low:
                prov = "ollama"
        if prov is None and fw in ("openai", "openai-agents"):
            prov = "openai"
        if prov is None and fw == "anthropic":
            prov = "anthropic"
        nid = f"external:llm:{prov}" if prov else None
        if nid and nid not in llm_nodes:
            nid = node("llm", prov, {"provider": prov, "address_source": "provider"}, "resolved")
            llm_nodes[nid] = builder.nodes[nid]
        if nid:
            builder.add_edge(ag.id, nid, "USES_MODEL", ag.file, ag.line, "resolved",
                             model=model, via=fw or "agent")
            if model:
                models = builder.nodes[nid].attrs.setdefault("models", [])
                if model not in models:
                    models.append(model)

    # ---- env keys read by code, grouped by prefix
    groups: dict = {}
    for key in set(envs) | {k for k in ex if _split(k)}:
        sp = _split(key)
        if sp:
            pre, proto, group, role = sp
            groups.setdefault(group, {"proto": proto, "pre": pre, "keys": {}})["keys"][role] = key
    for group, g in sorted(groups.items()):
        ks = g["keys"]
        addr = [ks[r] for r in ("URL", "URI", "DSN") if r in ks] or [ks[r] for r in ADDRESS[3:] if r in ks]
        addr = [k for k in addr if k not in used_keys]
        if not addr:
            continue
        akey = addr[0]
        if f"env:{akey}" not in builder.nodes:        # nothing reads it: an example file entry only
            continue
        proto = g["proto"]
        if g["pre"] in ("DB", "DATABASE") and proto is None:
            conn = val("DB_CONNECTION") or val("DATABASE_CONNECTION")
            proto = DRIVERS.get((conn or "").lower(), SCHEMES.get((conn or "").lower()))
            if proto is None and not conn:
                proto = dep_sql_protocol(root, compose)
                g["dep"] = proto is not None
        if g["pre"] == "MAIL" and (val("MAIL_MAILER") or val("MAIL_DRIVER") or "smtp").lower() != "smtp":
            continue
        is_url = akey.endswith(("_URL", "_URI", "_DSN"))
        r = resolve(proto, url_key=akey) if is_url else resolve(proto, host_key=akey, port_key=ks.get("PORT"))
        if r is None and is_url and proto:
            r = (f"env:{akey}", {"address_source": "env"}, "heuristic", proto)
        if r is None:
            continue
        target, attrs, conf, proto = r
        if g.get("dep"):
            attrs = {**attrs, "protocol_source": "dependencies"}
        nid = node(proto, target, attrs, conf)
        builder.add_edge(nid, f"env:{akey}", "CONFIGURED_BY", None, None, conf)
        if attrs.get("credential_in_url"):
            builder.add_edge(nid, f"env:{akey}", "CREDENTIAL_FROM", None, None, "resolved", secret_kind="url password")
            builder.nodes[nid].attrs.setdefault("credential_source", "env")
            builder.nodes[nid].attrs.setdefault("credential_at", f"env:{akey}")
        cred(nid, [ks[r] for r in ks if r in SECRET or r.endswith(tuple(SECRET))])
        for e in readers.get(f"env:{akey}", []):
            src = builder.nodes.get(e.src)
            if src is None or src.kind in ("config", "env"):
                continue
            builder.add_edge(e.src, nid, "CONNECTS_TO", e.file, e.line, "heuristic" if conf == "heuristic" else "resolved",
                             op="connect", via=f"env {akey}")
            st["connects"] += 1

    # ---- Laravel Eloquent / migration tables -> the connection's external (#41 step 3)
    conn_ext = {e.src: e.dst for e in builder.edges.values()
                if e.kind == "CONNECTS_TO" and e.src.startswith("connection:") and e.dst.startswith("external:")}
    default_ext = conn_ext.get(f"connection:{default}") if default else None
    maps = [(e.src, e.dst) for e in builder.edges.values() if e.kind == "MAPS_TO_TABLE"]
    uses = {e.src: e.dst for e in builder.edges.values()
            if e.kind == "USES_CONNECTION" and e.src.startswith("class:") and e.dst.startswith("connection:")}
    model_ext = {tid: conn_ext[cid] for cls, tid in maps
                 if (cid := uses.get(cls)) and cid in conn_ext}
    php_tables = {tid for cls, tid in maps
                  if (src := builder.nodes.get(cls)) and (src.lang == "php" or (src.file or "").endswith(".php"))}
    for n in list(builder.nodes.values()):
        if n.kind != "table" or (n.attrs or {}).get("system"):
            continue
        if n.id not in model_ext and n.id not in php_tables and not (n.module or "").startswith("database/migrations"):
            continue
        nid = model_ext.get(n.id) or default_ext
        if not nid:
            continue
        n.attrs.setdefault("system", nid)
        n.attrs.setdefault("orm", (n.attrs or {}).get("orm") or "eloquent")
        builder.add_edge(n.id, nid, "CONNECTS_TO", n.file, n.line,
                         (builder.nodes[nid].attrs or {}).get("confidence") or "resolved",
                         op="table", via="laravel connection")
        st["tables"] = st.get("tables", 0) + 1
    # a table used on several connections: one CONNECTS_TO per connection that maps to a system, not only the first
    for n in builder.nodes.values():
        if n.kind != "table":
            continue
        for cname in (n.attrs or {}).get("connections") or {}:
            nid = conn_ext.get(f"connection:{cname}")
            if nid:
                builder.add_edge(n.id, nid, "CONNECTS_TO", n.file, n.line,
                                 (builder.nodes[nid].attrs or {}).get("confidence") or "resolved",
                                 op="table", via=f"connection {cname}")

    # ---- ORM tables without a datasource block: attach to the sole SQL system of the project (#41 step 2)
    # Immich (Kysely + DB_URL), Nest TypeORM (@Entity + DATABASE_URL) when no DataSource fact named them.
    SQL = {"postgres", "mysql", "mssql", "oracle", "sqlite"}
    ORM = {"Entity", "ViewEntity", "Table", "kysely", "drizzle", "knex", "prisma", "typeorm",
           "django", "sqlalchemy", "mikroorm", "sequelize"}
    COLLECTIONS = {"Schema", "mongoose"}
    by_proto: dict = {}
    mongo_ids = []
    for n in builder.nodes.values():
        if n.kind != "external":
            continue
        pr = (n.attrs or {}).get("protocol")
        if pr in SQL:
            by_proto.setdefault(pr, []).append(n.id)
        elif pr == "mongodb":
            mongo_ids.append(n.id)
    # Only tables an ORM declared (not bare Laravel migration tables / raw SQL names)
    pending = [n for n in builder.nodes.values()
               if n.kind == "table" and not (n.attrs or {}).get("system")
               and (n.attrs or {}).get("orm") in ORM]
    pending_col = [n for n in builder.nodes.values()
                   if n.kind == "table" and not (n.attrs or {}).get("system")
                   and ((n.attrs or {}).get("orm") in COLLECTIONS or (n.attrs or {}).get("collection"))]
    if pending and sum(1 for ids in by_proto.values() if len(ids) == 1) >= 1:
        # one SQL system total across protocols, or one per protocol with all tables going to the only SQL proto
        sole = [ids[0] for ids in by_proto.values() if len(ids) == 1]
        if len(sole) == 1 or (len(by_proto) == 1 and len(sole) == 1):
            nid = sole[0]
            # If multiple sole protocols (postgres + redis), only attach to the SQL one (redis not in SQL... redis not in SQL set)
            # sole may be [postgres] only since redis is not in SQL. Good.
            if len([i for i in sole if builder.nodes[i].attrs.get("protocol") in SQL]) == 1:
                nid = next(i for i in sole if builder.nodes[i].attrs.get("protocol") in SQL)
                for n in pending:
                    n.attrs.setdefault("system", nid)
                    builder.add_edge(n.id, nid, "CONNECTS_TO", n.file, n.line, "heuristic",
                                     op="table", via=f"sole {(builder.nodes[nid].attrs or {}).get('protocol')} system")
                    st["tables"] = st.get("tables", 0) + 1
                    st["sole_attach"] = st.get("sole_attach", 0) + 1
    if pending_col and len(mongo_ids) == 1:
        nid = mongo_ids[0]
        for n in pending_col:
            if (n.attrs or {}).get("system"):
                continue
            n.attrs.setdefault("system", nid)
            builder.add_edge(n.id, nid, "CONNECTS_TO", n.file, n.line, "heuristic",
                             op="table", via="sole mongodb system")
            st["tables"] = st.get("tables", 0) + 1
            st["sole_attach"] = st.get("sole_attach", 0) + 1

    attach_redis_es_resources(builder, root, st)
    _attach_http_hosts(builder, node, st)
    from .sdk_systems import attach_sdk
    attach_sdk(builder, root, node, cred, st)
    from .laravel_clients import attach_laravel_clients
    attach_laravel_clients(builder, root, st)
    from .remote_access import attach_remote
    attach_remote(builder, root, node, cred, st)
    from .mail_systems import attach_mail
    attach_mail(builder, root, node, cred, st)
    from .directory_systems import attach_directory
    attach_directory(builder, root, node, cred, st)
    from .net_systems import attach_net, stamp_transport
    attach_net(builder, root, node, cred, st)
    stamp_transport(builder)

    # Brokers declared only in compose: a node with no CONNECTS_TO (#158). Skip a service a client fact
    # already turned into the same protocol + host / deployment name.
    seen_compose: set = set()
    for svc, c in compose.items():
        if id(c) in seen_compose:
            continue
        seen_compose.add(id(c))
        proto = c.get("protocol")
        if proto not in COMPOSE_ONLY:
            continue
        sl = str(svc).lower()
        if any((a := (n.attrs or {})).get("protocol") == proto and (
                str(a.get("host") or "").lower() == sl or str(a.get("deployment_name") or "").lower() == sl
                or str(a.get("target") or "") == sl or str(a.get("target") or "").startswith(sl + ":"))
               for n in builder.nodes.values() if n.kind == "external"):
            continue
        port = c.get("port") or PORTS.get(proto)
        node(proto, target_of(sl, port), {"source": "compose", "address_source": "compose",
                         "address_at": c.get("file"), "deployment_name": sl, "image": c.get("image"),
                         "compose_file": c.get("file"), "host": sl, "port": port}, "resolved")

    return {k: v for k, v in st.items() if v} if st["systems"] else {}


def _worst_conf(confs) -> str:
    """The weakest label among the client calls a host node is built from (a const-map host stays heuristic)."""
    from .core.model import CONFIDENCE_RANK
    cs = [c for c in confs if c in CONFIDENCE_RANK]
    return min(cs, key=lambda c: CONFIDENCE_RANK[c]) if cs else "exact"


_OWN_API_ENV = re.compile(
    r"(?:^|_)(?:APP_URL|API_URL|API_BASE(?:_URL)?|BASE_URL|SERVER_URL|BACKEND_URL|API_ORIGIN|"
    r"PUBLIC_API(?:_URL)?|NEXT_PUBLIC_API_URL|VITE_API_URL)$",
    re.I,
)
_ENV_PH = re.compile(r"\{(?:env[.:]|config\.)?([A-Za-z_][A-Za-z0-9_]*)\}")
_AUTH_ENV = re.compile(
    r"""(?:Authorization|X-Api-Key|X-API-KEY|Api-Key|api[_-]?key).{0,80}?"""
    r"""(?:process\.env\.|os\.environ(?:\.get)?\(?\[?['\"]?|os\.getenv\(['\"]|env\(['\"]|getenv\(['\"]|"""
    r"""std::env::var\(['\"]|System\.getenv\(['\"]|Platform\.environment\[['\"])([A-Z][A-Z0-9_]*)""",
    re.I | re.S,
)
_AUTH_LIT = re.compile(
    r"""(?:Authorization|X-Api-Key|Api-Key)\s*[:=]\s*['\"]?(?:Bearer\s+)?[A-Za-z0-9_\-\.]{12,}""",
    re.I,
)


def _http_env_key(a: dict) -> str | None:
    base = a.get("base") if isinstance(a.get("base"), dict) else {}
    for text in (base.get("placeholder"), a.get("origin"), a.get("base") if isinstance(a.get("base"), str) else None):
        if not text:
            continue
        m = _ENV_PH.search(str(text))
        if m:
            return m.group(1)
        m = re.search(r"env[.:]([A-Za-z_][A-Za-z0-9_]*)", str(text))
        if m:
            return m.group(1)
    return None


def _http_sample_url(a: dict) -> str | None:
    base = a.get("base") if isinstance(a.get("base"), dict) else {}
    val = (base or {}).get("value") or ""
    if isinstance(val, str) and "://" in val:
        return val
    origin = a.get("origin") or ""
    if "://" in origin:
        return origin
    return None


def _http_calls_of(builder, incoming, n) -> list:
    calls = []
    for e in incoming.get(n.id, ()):
        if str(e.kind).startswith("TEST_"):
            continue
        src_n = builder.nodes.get(e.src)
        if e.src.startswith("test:") or (src_n is not None and (
                src_n.kind == "test" or (src_n.attrs or {}).get("test"))):
            continue
        calls.append(e)
    return calls


def _http_cred_from_calls(builder, calls) -> tuple[list[str], bool]:
    """Env keys named by Authorization / API-key headers, and whether a key is written in the code."""
    keys, literal = [], False
    for e in calls:
        headers = (e.attrs or {}).get("headers") or []
        if isinstance(headers, list):
            for h in headers:
                if not isinstance(h, dict):
                    continue
                name = (h.get("name") or "").lower()
                if name not in ("authorization", "x-api-key", "api-key", "x-api-token"):
                    continue
                if h.get("env"):
                    keys.append(h["env"])
                if h.get("literal"):
                    literal = True
        src_n = builder.nodes.get(e.src)
        rel = (e.file or (src_n.file if src_n else "") or "").replace("\\", "/")
        if not rel:
            continue
        # Source scan is best-effort: the graph never stores the secret value.
        root = getattr(builder, "root", None)
        text = None
        if root:
            try:
                text = (Path(root) / rel).read_text(encoding="utf-8", errors="replace")
            except OSError:
                text = None
        if not text:
            continue
        lines = text.splitlines()
        # Stay inside the calling function so a neighbour's hardcoded key is not attributed here.
        if src_n and src_n.line:
            lo = max(1, src_n.line)
            hi = src_n.end_line or min(len(lines), lo + 24)
            chunk = "\n".join(lines[lo - 1 : min(len(lines), hi)])
        else:
            line = e.line or 1
            chunk = "\n".join(lines[max(0, line - 1) : min(len(lines), line + 8)])
        for m in _AUTH_ENV.finditer(chunk):
            keys.append(m.group(1))
        if _AUTH_LIT.search(chunk):
            literal = True
    # unique, stable
    seen, out = set(), []
    for k in keys:
        if k not in seen:
            seen.add(k)
            out.append(k)
    return out, literal


def _attach_http_hosts(builder, node, st) -> None:
    """Group third-party HTTP client calls under `external:http(s):<host>:<port>`.

    Scheme selects the protocol and default port (`http` → 80, `https` → 443; an explicit port wins).
    `origin_kind` `other` with a literal host is the common case. `origin_kind` `env` (and unresolved
    `{env.KEY}` placeholders) become the sample host from `.env.example` when it is a third-party URL,
    otherwise `env:<KEY>` — own-API keys (`API_URL`, `APP_URL`, …) stay client endpoints so `cg link`
    matching is unchanged. CONNECTS_TO runs from the calling function to the host (`via` http,
    `op` = method + path). Several call sites from one function are one edge with `count`.
    Loopback is skipped. Calls only from tests are left out. These nodes are not routes:
    `match_endpoint` already ignores `origin_kind` other, and nothing here writes MATCHES_ROUTE.
    Authorization / API-key headers become CREDENTIAL_FROM; a key written in the code is
    `credential_literal` (the value is never stored). Plain `http://` is `tls=false`.
    """
    incoming: dict = {}
    for e in builder.edges.values():
        incoming.setdefault(e.dst, []).append(e)
    groups: dict = {}
    for n in builder.nodes.values():
        if n.kind != "http":
            continue
        a = n.attrs or {}
        okind = a.get("origin_kind")
        if a.get("test_only") or okind not in ("other", "env"):
            continue
        env_key = _http_env_key(a)
        if okind == "env" and env_key and _OWN_API_ENV.search(env_key):
            continue
        sample = _http_sample_url(a)
        d = None
        proto = key = None
        address_source = "literal"
        heuristic = False
        if sample:
            origin = sample if "://" in sample else (a.get("origin") or "")
            # parse_dsn wants a URL; a host:port origin from urlsplit is `https://host`
            d = parse_dsn(origin if "://" in origin else "")
            if not d or d["protocol"] not in ("http", "https") or (d.get("host") or "").lower() in LOOPBACK:
                d = None
            else:
                proto = d["protocol"]
                key = target_of(d["host"], d["port"])
                if okind == "env":
                    address_source = "env-example" if (isinstance(a.get("base"), dict) and a["base"].get("value")) else "env"
        if d is None and env_key and not (env_key and _OWN_API_ENV.search(env_key)):
            proto, key = "https", f"env:{env_key}"
            address_source = "env"
            heuristic = True
            d = {"protocol": "https", "tls": True, "scheme": "https", "host": None, "port": 443}
        if d is None or not proto or not key:
            continue
        calls = _http_calls_of(builder, incoming, n)
        if not calls:
            continue
        g = groups.setdefault((proto, key), {
            "tls": d["tls"], "scheme": d["scheme"], "paths": set(), "by_src": {}, "confs": [],
            "address_source": address_source, "env_key": env_key, "host": d.get("host"), "port": d.get("port"),
            "heuristic": heuristic, "http_nodes": [],
        })
        g["confs"].extend(e.confidence for e in calls)
        g["http_nodes"].append(n)
        if a.get("path") and a["path"] not in ("", "/"):
            g["paths"].add(a["path"])
        if heuristic:
            g["heuristic"] = True
        if address_source != "literal" and g["address_source"] == "literal":
            g["address_source"] = address_source
        for e in calls:
            g["by_src"].setdefault(e.src, []).append((e, a))
    for (proto, key), g in groups.items():
        attrs = {
            "scheme": g["scheme"], "tls": g["tls"], "address_source": g["address_source"],
            "paths": sorted(g["paths"]) or None,
        }
        if g.get("host"):
            attrs["host"] = g["host"]
        if g.get("port"):
            attrs["port"] = g["port"]
        if proto == "http":
            attrs["plaintext"] = True
        conf = "heuristic" if g.get("heuristic") else _worst_conf(g["confs"])
        nid = node(proto, key, attrs, conf)
        if g.get("env_key"):
            eid = f"env:{g['env_key']}"
            if eid not in builder.nodes:
                builder.add_node("env", g["env_key"], lang="env")
            builder.add_edge(nid, eid, "CONFIGURED_BY", None, None, conf)
        cred_keys, cred_lit = [], False
        for src, pairs in g["by_src"].items():
            es = [p[0] for p in pairs]
            es.sort(key=lambda e: ((e.file or ""), e.line or 0))
            e0 = es[0]
            http_a = pairs[0][1]
            method = http_a.get("method") or "GET"
            path = http_a.get("path") or "/"
            extra = {"via": "http", "op": f"{method} {path}", "method": method, "path": path}
            if len(es) > 1:
                extra["count"] = len(es)
            keys, lit = _http_cred_from_calls(builder, es)
            cred_keys.extend(keys)
            cred_lit = cred_lit or lit
            if lit:
                extra["literal_credential"] = True
            builder.add_edge(src, nid, "CONNECTS_TO", e0.file, e0.line, _worst_conf([e.confidence for e in es]), **extra)
            st["connects"] += 1
        n = builder.nodes[nid]
        if cred_keys:
            n.attrs["credential_source"] = "env"
            n.attrs["auth"] = "explicit"
            for k in cred_keys:
                eid = f"env:{k}"
                if eid not in builder.nodes:
                    builder.add_node("env", k, lang="env")
                builder.add_edge(nid, eid, "CREDENTIAL_FROM", None, None, "resolved", secret_kind=_cred_kind(k))
        if cred_lit:
            n.attrs["credential_literal"] = True
            n.attrs["auth"] = "explicit"
            if not cred_keys:
                n.attrs["credential_source"] = "literal"
        if g.get("heuristic"):
            n.attrs["heuristic_host"] = True


def _cred_kind(key: str) -> str:
    k = key.upper()
    return "token" if "TOKEN" in k else "key" if k.endswith("KEY") else "password"


# ------------------------------------------------------------------ query: cg external / MCP external_systems
MAIL_SAAS = {"sendgrid", "mailgun", "postmark", "resend"}
MAIL_FAMILY = {"smtp": "smtp", "smtps": "smtp", "imap": "imap", "imaps": "imap",
               "pop3": "pop3", "pop3s": "pop3"}
IMPLICIT_TLS_PORT = {"smtp": 465, "imap": 993, "pop3": 995}


def _protocol_match(s: dict, protocol: str) -> bool:
    """`--protocol mail` is SMTP / IMAP / POP3 plus API mail providers. `smtps` / `imaps` / `pop3s`
    keep implicit-TLS transports of that family; `smtp` / `imap` / `pop3` keep the whole family."""
    p = (protocol or "").lower()
    proto = (s.get("protocol") or "").lower()
    a = s.get("attrs") or {}
    nid = s.get("id") or ""
    scheme = str(a.get("scheme") or proto).lower()
    if p == "mail":
        if proto in ("smtp", "imap", "pop3"):
            return True
        if proto == "saas" and (a.get("target") in MAIL_SAAS or nid.rsplit(":", 1)[-1] in MAIL_SAAS):
            return True
        if nid.startswith("external:aws:ses"):
            return True
        return False
    if p in ("smtps", "imaps", "pop3s"):
        family = MAIL_FAMILY[p]
        if proto != family and scheme != p:
            return False
        mode = a.get("tls_mode")
        port = a.get("port")
        return (mode == "implicit" or scheme == p or proto == p
                or (a.get("tls") is True and port == IMPLICIT_TLS_PORT.get(family)))
    if p in ("smtp", "imap", "pop3"):
        return proto == p or scheme in (p, p + "s") or proto == p + "s"
    if p == "ldap":
        return proto in ("ldap", "ldaps") or scheme in ("ldap", "ldaps")
    if p == "ldaps":
        if proto == "ldaps" or scheme == "ldaps":
            return True
        if proto != "ldap":
            return False
        mode = a.get("tls_mode")
        port = a.get("port")
        return mode == "implicit" or (a.get("tls") is True and port == 636)
    if p == "directory":
        return proto in ("ldap", "ldaps")
    if p == "auth":
        return proto in ("ldap", "ldaps", "kerberos", "radius", "oidc", "saml")
    return proto == p


def external(st, pattern: str | None = None, protocol: str | None = None, source: str | None = None,
             tls_off: bool = False, max_items: int = 200, host: str | None = None,
             transport: str | None = None) -> dict:
    import fnmatch
    from .net_systems import infer_transport, transport_bucket
    rows = list(st.q("SELECT id, name, attrs FROM nodes WHERE kind='external'"))
    systems = []
    for r in rows:
        a = json.loads(r["attrs"] or "{}")
        systems.append({"id": r["id"], "protocol": a.get("protocol"), "target": a.get("target"), "attrs": a})
    out = []
    want_tr = (transport or "").lower() or None
    for s in sorted(systems, key=lambda x: x["id"]):
        a = s["attrs"]
        if protocol and not _protocol_match(s, protocol):
            continue
        if source and a.get("address_source") != source and a.get("credential_source") != source:
            continue
        if tls_off and a.get("tls") is not False:
            continue
        tr = infer_transport(s.get("protocol"), a)
        a.setdefault("transport", tr)
        if want_tr:
            if want_tr in ("udp", "tcp"):
                if transport_bucket(tr) != want_tr:
                    continue
            elif tr != want_tr:
                continue
        if host:
            h = host.lower()
            hay = " ".join(str(x) for x in (s["id"], a.get("host"), a.get("target"), a.get("resource")) if x).lower()
            if h not in hay:
                continue
        if pattern and not (fnmatch.fnmatchcase(s["id"], pattern) or pattern.lower() in s["id"].lower()):
            continue
        users = []
        ids = []
        for x in st.q("SELECT src, attrs, file, line, confidence FROM edges WHERE dst=? AND kind IN ('CONNECTS_TO','TEST_USES')", (s["id"],)):
            ua = json.loads(x["attrs"] or "{}")
            users.append({"id": x["src"], "op": ua.get("op"), "via": ua.get("via"), "count": ua.get("count"),
                          "tls_verify": ua.get("tls_verify"), "url_from_input": ua.get("url_from_input"),
                          "at": f"{x['file']}:{x['line']}" if x["file"] else None, "confidence": x["confidence"]})
            ids.append(x["src"])
        tables = sorted(u["id"] for u in users if u["id"].startswith("table:"))
        users = [u for u in users if not u["id"].startswith("table:")]
        callers = set(ids) - set(tables)
        for x in list(ids):
            if x.startswith("connection:"):
                callers |= {y["src"] for y in st.q("SELECT src FROM edges WHERE dst=? AND kind='USES_CONNECTION'", (x,))}
            elif x.startswith("table:"):       # the tables of an ORM datasource (#41): their readers / writers use the system
                callers |= {y["src"] for y in st.q("SELECT src FROM edges WHERE dst=? AND kind IN "
                                                   "('READS_TABLE','WRITES_TABLE','MAPS_TO_TABLE')", (x,))}
        entries = {}
        for c in callers:
            for e in st.q("SELECT entry_kind, entry_count FROM node_entry WHERE node_id=?", (c,)):
                entries[e["entry_kind"]] = entries.get(e["entry_kind"], 0) + e["entry_count"]
        conf = [(x["dst"], x["kind"]) for x in st.q("SELECT dst, kind FROM edges WHERE src=? AND kind IN ('CONFIGURED_BY','CREDENTIAL_FROM')", (s["id"],))]
        out.append({**s, "users": users, "tables": tables, "callers": len(callers), "entry_kinds": entries,
                     "configured_by": sorted({k for k, v in conf if v == "CONFIGURED_BY"}),
                     "credential_from": sorted({k for k, v in conf if v == "CREDENTIAL_FROM"}),
                     "transport": tr})
    summ: dict = {}
    split = {"tcp": 0, "udp": 0}
    for s in out:
        summ[s["protocol"]] = summ.get(s["protocol"], 0) + 1
        split[transport_bucket(s.get("transport") or "tcp")] += 1
    return {"summary": dict(sorted(summ.items())), "systems": out[:max_items], "selected": len(out),
            "transport": split,
            "filters": {"pattern": pattern, "protocol": protocol, "source": source, "tls_off": tls_off,
                        "host": host, "transport": transport}}


def render_external(res: dict, max_items: int = 60) -> str:
    if not res["systems"]:
        return "no external systems found (see docs/external.md for what is recognised)"
    L = [f"external systems: {res['selected']} (" + ", ".join(f"{k} {v}" for k, v in res["summary"].items()) + ")"]
    split = res.get("transport") or {}
    if split:
        L.append("transport: " + ", ".join(f"{k} {v}" for k, v in (("tcp", split.get("tcp", 0)),
                                                                  ("udp", split.get("udp", 0)))))
    L.append("")
    for s in res["systems"][:max_items]:
        a = s["attrs"]
        bits = [f"address {a.get('address_source')}" + (f" @ {a['address_at']}" if a.get("address_at") else "")]
        if a.get("address_default"):
            bits.append(f"default {a['address_default']}")
        if a.get("deployment_name"):
            bits.append(f"compose service {a['deployment_name']}" + (f" ({a['image']})" if a.get("image") else ""))
        if a.get("credential_source"):
            bits.append(f"credentials {a['credential_source']}" + (f" @ {a['credential_at']}" if a.get("credential_at") else ""))
        elif a.get("auth"):
            bits.append(f"auth {a['auth']}")
        if a.get("transport"):
            bits.append(f"transport {a['transport']}")
        if a.get("tls") is not None:
            bits.append("tls" if a["tls"] else "plaintext")
        if a.get("tls_verify") is False:
            bits.append("tls verify off")
        if a.get("tls_mode") and a.get("tls_mode") != "unknown":
            bits.append(f"tls {a['tls_mode']}")
        if a.get("builder_dangerous"):
            bits.append("builder_dangerous")
        if a.get("ignore_tls"):
            bits.append("ignoreTLS")
        if a.get("anonymous_bind"):
            bits.append("anonymous bind")
        if a.get("unescaped_filter") or a.get("filter_from_input"):
            bits.append("unescaped filter")
        if a.get("jndi_from_input"):
            bits.append("jndi from input")
        if a.get("oidc_checks_disabled") or a.get("oidc_state") is False or a.get("oidc_nonce") is False:
            bits.append("oidc checks off")
        if a.get("snmp_v1_v2c") or a.get("snmp_community_literal"):
            bits.append("snmp v1/v2c")
        if a.get("snmp_community_literal"):
            bits.append("literal community")
        if a.get("dns_from_input"):
            bits.append("dns from input")
        if a.get("syslog_udp_audit"):
            bits.append("syslog udp audit")
        if a.get("unauthenticated_industrial"):
            bits.append("unauthenticated industrial")
        if a.get("industrial_from_handler"):
            bits.append("industrial from handler")
        if a.get("metric_template"):
            bits.append("metric template")
        if a.get("host_key_check"):
            bits.append(f"host key {a['host_key_check']}")
        if a.get("inventory_only"):
            bits.append("inventory only")
        if a.get("heuristic"):
            bits.append("heuristic")
        if a.get("key_from_repo"):
            bits.append("key from repo")
        if a.get("smbv1"):
            bits.append("SMBv1")
        if a.get("resource"):
            bits.append(f"resource {a['resource']}")
        if a.get("key_prefixes"):
            bits.append("key prefixes " + ", ".join(a["key_prefixes"][:6])
                        + (" ..." if len(a["key_prefixes"]) > 6 else ""))
        if a.get("indices"):
            bits.append("indices " + ", ".join(a["indices"][:6])
                        + (" ..." if len(a["indices"]) > 6 else ""))
        if a.get("paths"):
            bits.append("paths " + ", ".join(a["paths"][:6]) + (" ..." if len(a["paths"]) > 6 else ""))
        L.append(f"{s['id']}  [{a.get('confidence') or 'exact'}]")
        L.append("    " + "; ".join(bits))
        if s["entry_kinds"]:
            L.append("    reached from " + ", ".join(f"{k}({v})" for k, v in sorted(s["entry_kinds"].items())))
        for u in s["users"][:8]:
            L.append(f"    <- {u['id']}" + (f" @ {u['at']}" if u.get("at") else "") + (f"  ({u['via']})" if u.get("via") else "")
                     + (f" x{u['count']}" if u.get("count") else "")
                     + ("  [tls verify off]" if u.get("tls_verify") is False else "")
                     + (f"  [{url_input_marker(u['url_from_input'])}]" if u.get("url_from_input") else ""))
        if len(s["users"]) > 8:
            L.append(f"    ... {len(s['users']) - 8} more users")
        if s.get("tables"):
            L.append(f"    {len(s['tables'])} tables ({a.get('library') or 'orm'} datasource {a.get('datasource') or ''}".rstrip()
                     + "): " + ", ".join(t[len("table:"):] for t in s["tables"][:8]) + (" ..." if len(s["tables"]) > 8 else "")
                     + (f"; used by {s['callers']} functions" if s["callers"] else ""))
        if s["configured_by"]:
            L.append("    configured by " + ", ".join(s["configured_by"][:6]))
    if res["selected"] > max_items:
        L.append(f"... {res['selected'] - max_items} more")
    return "\n".join(L)


# ------------------------------------------------------------------ Redis key prefixes / Elasticsearch indices (#41 step 4, #159)
_REDIS_CALL = re.compile(
    r"""(?:redis|cache|client|r|conn|store)\s*\.\s*(?:async_)?(?:get|set|setex|setnx|add|delete|del|exists|expire|hget|hset|hdel|hgetall|incr|decr|lpush|rpush|sadd|zadd|keys|mget|mset|getdel|unlink|get_or_set|set_many|delete_many|has_key|touch|fetch|getex)\s*\(\s*""",
    re.I,
)
_ES_INDEX_KW = re.compile(
    r"""\.(?:index|search|delete_by_query|update_by_query|indices\.create|indices\.delete|indices\.exists|indices\.putAlias|indices\.updateAliases)\s*\(\s*""",
    re.I,
)
_FSTR_PREFIX = re.compile(r"""^[fF]?["']([^"'{}$]*:)(?:\{|\$\{)""")  # f"cache:user:{id}" / f'a:{x}'
_TPL_PREFIX = re.compile(r"""^`([^`${]*:)(?:\$\{)""")                 # `website:${id}`
_LIT_KEY = re.compile(r"""^["']([\w.:\-]+/?)["']""")                  # "cache:user:1" or 'posts'
_CONCAT_PREFIX = re.compile(r"""^["']([^"']+:)["']\s*\+""")           # "cache:user:" + id
_FORMAT_PREFIX = re.compile(                                        # "cache:user:{}".format(id) / "...%s" % id
    r"""^["']([^"'{}%]*:)(?:\{\}|\{[^}]*\}|%[sd])["']\s*(?:\.format\s*\(|%)"""
)
# Word-boundary so API_KEY_PREFIX / DISPLAY_KEY_PREFIX do not match KEY_PREFIX.
_KEY_PREFIX_ASSIGN = re.compile(
    r"""["']?\b(?:KEY_PREFIX|key_prefix|keyPrefix|INDEX_PREFIX|index_prefix|indexPrefix)\b["']?\s*[=:]\s*["']([^"']+)["']""",
)
_ENV_DEFAULT_PREFIX = re.compile(
    r"""(?:getenv|env|os\.environ\.get|os\.Getenv)\s*\(\s*["'](\w*(?:INDEX_PREFIX|KEY_PREFIX)\w*)["']\s*,\s*["']([^"']+)["']""",
    re.I,
)
# Helper-returned / assigned key templates (saleor: `return f"login:fail:ip:{ip}"`).
_KEY_EXPR_BIND = re.compile(
    r"""(?:return\s+|=\s*)([fF]["'][^"']*["']|`[^`]*`|["'][^"']+:["']\s*\+\s*[^;\n]+|["'][^"']+["']\s*\.\s*format\s*\([^)]*\))""",
)
_REDIS_CLIENT = re.compile(
    r"""(?:(?:from|import)\s+(?:redis|aioredis|django_redis)\b"""
    r"""|require\s*\(\s*['"](?:ioredis|redis|@redis/client)['"]"""
    r"""|from\s+['"](?:ioredis|redis|@redis/client)['"]"""
    r"""|\bredis\.(?:Redis|StrictRedis|from_url|asyncio)\b"""
    r"""|\bnew\s+Redis\s*\("""
    r"""|django\.core\.cache"""
    r"""|django_redis"""
    r"""|\bRedis::"""
    r"""|\bCache::(?:store|get|put|forever)"""
    r"""|\bpredis\b"""
    r"""|\\Redis\b"""
    r"""|\bKEY_PREFIX\b|\bkeyPrefix\b|\bkey_prefix\b)""",
    re.I,
)
_ES_CLIENT = re.compile(
    r"""(?:elasticsearch|Elasticsearch|OpenSearch|opensearch|@elastic/elasticsearch"""
    r"""|elasticsearch-php|olivere/elastic|RestHighLevelClient|ElasticsearchClient"""
    r"""|INDEX_PREFIX|index_prefix|indexPrefix)""",
)
_GENERIC_REDIS_NS = {
    "id", "cd", "email", "name", "type", "key", "value", "data", "url", "path", "file",
    "date", "time", "status", "code", "text", "html", "json", "xml", "http", "https",
    "uuid", "token", "user", "item", "row", "col", "idx", "num", "str",
}
_SCAN_EXTS = ("**/*.py", "**/*.ts", "**/*.tsx", "**/*.js", "**/*.jsx", "**/*.php",
              "**/*.go", "**/*.java", "**/*.kt")
_HELPER_DEF = re.compile(
    r"""(?:(?:async\s+)?(?:def|function)\s+(\w+)\s*\(|(?:const|let|var|export(?:\s+async)?(?:\s+function)?)\s+(\w+)\s*=\s*(?:async\s*)?(?:\([^)]*\)|\w+)\s*=>)"""
)
_ASSIGN_CALL = re.compile(r"""\b(\w+)\s*=\s*(?:await\s+)?(\w+)\s*\(""")
_ES_INDEX_PROP = re.compile(
    r"""\b(?:index|indices|alias|aliases|indexName|index_name)\s*[:=]\s*(?:\[\s*)?["']([^"']+)["']"""
)
_ES_INDEX_LIST = re.compile(r"""\b(?:indices|aliases|Index)\s*[:=]\s*\[([^\]]{0,400})\]""")
_ES_CONST = re.compile(
    r"""\b(?:INDEX(?:_NAME|_ALIAS)?|ES_INDEX|ELASTIC(?:SEARCH)?_INDEX|SEARCH_INDEX|indexName)\b\s*[:=]\s*["']([^"']+)["']"""
)
_ES_CALL_LIT = re.compile(
    r"""\.(?:index|search|indices|WithIndex|Index)\s*\(\s*["']([^"']+)["']"""
)


def _strip_noise(txt: str) -> str:
    """Drop comments and docstrings so a loose 'redis' mention is not treated as a client."""
    txt = re.sub(r"/\*.*?\*/", "", txt, flags=re.S)
    txt = re.sub(r"(?m)//.*?$", "", txt)
    txt = re.sub(r"(?m)#.*?$", "", txt)
    txt = re.sub(r'(?s)"""(?:\\.|[^"\\])*"""', "", txt)
    txt = re.sub(r"(?s)'''(?:\\.|[^'\\])*'''", "", txt)
    return txt


def _prefix_of(expr: str) -> str | None:
    """Static prefix of a redis/cache key expression (`cache:user:{id}` -> `cache:user:`)."""
    e = (expr or "").strip()
    for rx in (_FSTR_PREFIX, _TPL_PREFIX, _CONCAT_PREFIX, _FORMAT_PREFIX):
        m = rx.match(e)
        if m and len(m.group(1)) >= 2:
            return m.group(1)
    m = _LIT_KEY.match(e)
    if m and ":" in m.group(1):
        # literal key: keep through the last colon (namespace), drop the final segment if it looks like an id
        parts = m.group(1).rsplit(":", 1)
        if len(parts) == 2 and parts[0]:
            return parts[0] + ":"
    # `"cache:user:%s" % uid` without going through _FORMAT_PREFIX (already covered) or format()
    m = re.match(r"""^["']([^"']+:)["']\s*%""", e)
    if m:
        return m.group(1)
    return None


def _arg0(src: str, call_end: int) -> str | None:
    """First argument text of a call whose '(' ends at call_end-1... actually call_end is past '('."""
    i = call_end
    depth, in_str, q, beg = 0, False, "", i
    while i < len(src) and i < call_end + 400:
        c = src[i]
        if in_str:
            if c == "\\" and i + 1 < len(src):
                i += 2
                continue
            if c == q:
                in_str = False
            i += 1
            continue
        if c in "'\"`":
            in_str, q = True, c
            i += 1
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            if depth == 0 and c == ")":
                return src[beg:i].strip()
            depth -= 1
        elif c == "," and depth == 0:
            return src[beg:i].strip()
        i += 1
    return None


def _ok_redis_prefix(p: str, *, bare: bool = False) -> bool:
    if not p or len(p) < 2 or len(p) > 80 or " " in p or "\n" in p:
        return False
    body = p.rstrip(":")
    if not body or body.isdigit() or body in ("True", "False", "None", "null", "undefined"):
        return False
    if re.match(r"(?i)(https?|mailto|xmlns|mcp|ftp|file|data|sha256|x-api-key):", p):
        return False
    if not re.search(r"[A-Za-z]", body):
        return False
    # Prefer namespace-shaped tokens (colon or trailing underscore, or Django KEY_PREFIX bare word)
    if ":" in p:
        if not re.match(r"^[A-Za-z_][\w.\-/]*:$", p) and not re.match(r"^[A-Za-z_][\w.\-/]*(?:[\w.\-/]*:)+$", p):
            # multi-segment prefixes like login:fail:ip:
            if not re.match(r"^[A-Za-z_][\w.\-/]*(?:\:[\w.\-/]+)*:$", p):
                return False
        head = p.split(":", 1)[0]
        # Short / generic namespaces (`id:`, `cd:`, `email:`) are field labels more often than cache keys.
        if len(head) < 3 or head.lower() in _GENERIC_REDIS_NS:
            return False
    elif not bare or not re.match(r"^[A-Za-z_][\w.\-]*_?$", p):
        # Bare product-name tokens only count when they come from KEY_PREFIX / keyPrefix.
        return False
    return True


def _ok_es_index(name: str) -> bool:
    if not name or len(name) < 2 or len(name) > 120 or " " in name:
        return False
    if name.isdigit() or name.upper() in ("HNSW", "COSINE", "EUCLIDEAN", "DOT", "IP", "L2", "TRUE", "FALSE"):
        return False
    if not re.fullmatch(r"[A-Za-z][\w.\-]*", name):
        return False
    # Bare words like "data"/"docs" are usually unrelated kwargs; prefer namespaced indices.
    if "_" not in name and "-" not in name and "." not in name and len(name) < 8:
        return False
    return True


def _helper_prefixes(txt: str) -> dict:
    """Function / arrow name -> redis key prefix built in that helper (one file)."""
    out = {}
    for m in _HELPER_DEF.finditer(txt):
        name = m.group(1) or m.group(2)
        if not name:
            continue
        window = txt[m.end(): m.end() + 500]
        for bm in _KEY_EXPR_BIND.finditer(window):
            pfx = _prefix_of(bm.group(1))
            if pfx and _ok_redis_prefix(pfx):
                out[name] = pfx
                break
        else:
            rm = re.search(r"""return\s+([^;\n]+)""", window)
            if rm:
                pfx = _prefix_of(rm.group(1).strip())
                if pfx and _ok_redis_prefix(pfx):
                    out[name] = pfx
    return out


def _resolve_redis_arg(a0: str, helpers: dict, assigns: dict) -> str | None:
    """Prefix of a redis call argument: literal / template, helper call, or a variable bound to either."""
    e = (a0 or "").strip()
    pfx = _prefix_of(e)
    if pfx:
        return pfx
    cm = re.match(r"""(?:await\s+)?(\w+)\s*\(""", e)
    if cm and cm.group(1) in helpers:
        return helpers[cm.group(1)]
    if re.fullmatch(r"[A-Za-z_]\w*", e) and e in assigns:
        return assigns[e]
    return None


def scan_redis_es_resources(root: Path) -> dict:
    """Literal redis key prefixes and Elasticsearch index names in the project (#41 step 4, #159)."""
    prefixes, indices = set(), set()
    files = []
    helper_files = []
    for pat in _SCAN_EXTS:
        for pth in root.glob(pat):
            if not _SKIP.isdisjoint(pth.parts):
                continue
            name = pth.name
            if name.endswith((".test.ts", ".test.tsx", ".test.js", ".spec.ts", ".spec.tsx", ".spec.js",
                              "_test.go", "Test.java")):
                continue
            if "/generated/" in str(pth).replace("\\", "/") or pth.parts[-2:] == ("generated", name):
                continue
            try:
                txt = pth.read_text(errors="ignore")
            except Exception:
                continue
            clean = _strip_noise(txt)
            if _REDIS_CLIENT.search(clean) or _ES_CLIENT.search(clean) or _KEY_PREFIX_ASSIGN.search(clean):
                files.append((pth, txt, clean))
            elif _HELPER_DEF.search(clean) and (":" in clean):
                helper_files.append(clean)
            if len(files) >= 400:
                break
        if len(files) >= 400:
            break

    helpers: dict = {}
    for clean in helper_files:
        helpers.update(_helper_prefixes(clean))
    for _f, _txt, clean in files:
        helpers.update(_helper_prefixes(clean))

    for f, txt, clean in files:
        is_redis_file = bool(_REDIS_CLIENT.search(clean))
        is_es_file = bool(_ES_CLIENT.search(clean))
        for m in _KEY_PREFIX_ASSIGN.finditer(clean):
            v = m.group(1)
            if "index" in m.group(0).lower():
                if _ok_es_index(v):
                    indices.add(v)
            elif _ok_redis_prefix(v, bare=True):
                prefixes.add(v)
        for m in _ENV_DEFAULT_PREFIX.finditer(clean):
            key, default = m.group(1), m.group(2)
            if "INDEX" in key.upper():
                if _ok_es_index(default):
                    indices.add(default)
            elif _ok_redis_prefix(default, bare=True):
                prefixes.add(default)
        if is_redis_file:
            assigns = {}
            for am in _ASSIGN_CALL.finditer(clean):
                var, fn = am.group(1), am.group(2)
                if fn in helpers:
                    assigns[var] = helpers[fn]
            for am in re.finditer(r"""\b(\w+)\s*=\s*([fF]?["'`][^;\n]+)""", clean):
                pfx = _prefix_of(am.group(2).strip())
                if pfx and _ok_redis_prefix(pfx):
                    assigns[am.group(1)] = pfx
            for m in _REDIS_CALL.finditer(clean):
                a0 = _arg0(clean, m.end())
                if not a0:
                    continue
                if re.match(r"^\w+\s*=", a0) and not a0.lstrip().startswith(("key", "name", "path")):
                    km = re.search(r"""(?:key|name|path)\s*=\s*(.+)""", a0)
                    a0 = km.group(1).strip() if km else a0
                pfx = _resolve_redis_arg(a0, helpers, assigns)
                if pfx and _ok_redis_prefix(pfx):
                    prefixes.add(pfx)
        if is_es_file:
            for m in re.finditer(r"""\bindex\s*=\s*([fF]?["'`][^"'`]*["'`]|f["'][^"']*\{)""", clean):
                expr = m.group(1)
                pfx = _prefix_of(expr) if ("{" in expr or "$" in expr) else None
                lit = re.match(r"""[fF]?["']([^"'{}$]+)["']""", expr.rstrip("{"))
                if pfx and _ok_es_index(pfx.rstrip(":")):
                    indices.add(pfx.rstrip(":"))
                elif lit and _ok_es_index(lit.group(1)):
                    indices.add(lit.group(1))
            for m in _ES_INDEX_KW.finditer(clean):
                a0 = _arg0(clean, m.end())
                if not a0 or a0.lstrip().startswith("index"):
                    continue
                lit = re.match(r"""[fF]?["']([^"'{}$]+)["']""", a0)
                if lit and _ok_es_index(lit.group(1)):
                    indices.add(lit.group(1))
            for m in _ES_INDEX_PROP.finditer(clean):
                if _ok_es_index(m.group(1)):
                    indices.add(m.group(1))
            for m in _ES_INDEX_LIST.finditer(clean):
                for lit in re.findall(r"""["']([^"']+)["']""", m.group(1)):
                    if _ok_es_index(lit):
                        indices.add(lit)
            for m in _ES_CONST.finditer(clean):
                if _ok_es_index(m.group(1)):
                    indices.add(m.group(1))
            for m in _ES_CALL_LIT.finditer(clean):
                if _ok_es_index(m.group(1)):
                    indices.add(m.group(1))
    return {"key_prefixes": sorted(prefixes), "indices": sorted(indices)}



def attach_redis_es_resources(builder, root: Path, st: dict) -> None:
    """Attach scanned redis key prefixes / ES index names onto the matching external nodes."""
    found = scan_redis_es_resources(root)
    if not found["key_prefixes"] and not found["indices"]:
        return
    redis_nodes = [n for n in builder.nodes.values()
                   if n.kind == "external" and (n.attrs or {}).get("protocol") == "redis"]
    es_nodes = [n for n in builder.nodes.values()
                if n.kind == "external" and (n.attrs or {}).get("protocol") == "elasticsearch"]
    if found["key_prefixes"] and redis_nodes:
        # prefer a single redis node; otherwise attach to all (same prefixes used cluster-wide)
        for n in redis_nodes:
            cur = list(n.attrs.get("key_prefixes") or [])
            for p in found["key_prefixes"]:
                if p not in cur:
                    cur.append(p)
            n.attrs["key_prefixes"] = cur
            # resource: the first literal prefix when nothing else is set (DSN db number stays)
            if not n.attrs.get("resource") and len(cur) == 1:
                n.attrs["resource"] = cur[0]
        st["redis_prefixes"] = len(found["key_prefixes"])
    if found["indices"] and es_nodes:
        for n in es_nodes:
            cur = list(n.attrs.get("indices") or [])
            for i in found["indices"]:
                if i not in cur:
                    cur.append(i)
            n.attrs["indices"] = cur
            if not n.attrs.get("resource") and len(cur) == 1:
                n.attrs["resource"] = cur[0]
        st["es_indices"] = len(found["indices"])


# ------------------------------------------------------------------ cg external --check (#114)
# Plaintext is flagged on a non-internal host. Internal means:
#   loopback: localhost, 127.0.0.1, ::1, and names ending in .localhost
#   *.local
#   a docker-compose service name recorded on the node (attrs.deployment_name), or a
#   single-label hostname with no dot (typical compose / cluster DNS: `db`, `redis`)
CHECK_LOOPBACK = {"localhost", "127.0.0.1", "::1", "[::1]", "ip6-localhost"}
PLAINTEXT_PROTOCOLS = {"http", "ftp", "tftp", "telnet", "ldap", "smtp", "redis", "amqp", "ws", "mysql", "postgres",
                       "mongodb", "memcached", "mqtt", "imap", "pop3", "nats", "kafka"}
TLS_OK_PROTOCOLS = {"https", "ssh", "sftp", "scp", "ftps", "s3", "gcs", "azure-blob", "saas", "aws", "gcp", "azure",
                    "k8s", "llm"}


def is_internal_host(host: str | None, attrs: dict | None = None) -> bool:
    """True when a plaintext connection is treated as local / in-cluster, not a remote hop."""
    if not host:
        return True
    h = host.lower().rstrip(".")
    if h in CHECK_LOOPBACK or h.startswith("127.") or h.endswith(".localhost") or h.endswith(".local"):
        return True
    dep = ((attrs or {}).get("deployment_name") or "").lower()
    if dep and h == dep:
        return True
    if "." not in h and h not in ("",):
        return True
    return False


def _host_of_external(nid: str, attrs: dict) -> str | None:
    if attrs.get("host"):
        return str(attrs["host"]).lower()
    target = str(attrs.get("target") or "")
    if target.startswith(("env:", "config:")) or not target:
        return None
    return target.rsplit(":", 1)[0].lower() if ":" in target else target.lower()


def _cred_fingerprint(attrs: dict, cred_keys: list[str]) -> tuple:
    src = attrs.get("credential_source") or ""
    at = attrs.get("credential_at") or ""
    keys = tuple(sorted(cred_keys))
    return (src, at, keys, bool(attrs.get("credential_in_url")), bool(attrs.get("credential_literal")))


def check_external(st, pattern: str | None = None, protocol: str | None = None) -> dict:
    """Flag hard-coded credentials, plaintext protocols on non-internal hosts, and one system
    used by several repos with different credentials. Never reports a secret value."""
    listed = external(st, pattern, protocol=protocol, max_items=10_000)
    findings = []
    meta = st.meta() or {}
    sources = meta.get("sources") or {}
    repos = list(meta.get("repos") or [])

    def add(kind, system, detail, **extra):
        findings.append({"kind": kind, "system": system, "detail": detail, **extra})

    per_repo_creds: dict[str, dict[str, tuple]] = {}
    if sources:
        from .core.store import GraphStore
        for repo, path in sources.items():
            try:
                rst = GraphStore(path)
            except Exception:
                continue
            try:
                for r in rst.q("SELECT id, attrs FROM nodes WHERE kind='external'"):
                    a = json.loads(r["attrs"] or "{}")
                    keys = [x["dst"] for x in rst.q(
                        "SELECT dst FROM edges WHERE src=? AND kind='CREDENTIAL_FROM'", (r["id"],))]
                    per_repo_creds.setdefault(r["id"], {})[repo] = _cred_fingerprint(a, keys)
            finally:
                rst.db.close()

    for s in listed["systems"]:
        a, nid = s["attrs"], s["id"]
        proto = a.get("protocol") or s.get("protocol")
        host = _host_of_external(nid, a)
        cred_keys = list(s.get("credential_from") or [])

        literal = a.get("credential_source") == "literal" or a.get("credential_literal")
        if literal or a.get("credential_in_url"):
            why = "password inline in the connection URL" if a.get("credential_in_url") and not literal \
                else "hard-coded credential"
            add("hardcoded", nid, f"{why} (value not shown)",
                protocol=proto, at=a.get("credential_at") or a.get("address_at"),
                host=host)

        tls = a.get("tls")
        scheme = (a.get("scheme") or proto or "").lower()
        plaintext = tls is False or (tls is None and (proto in PLAINTEXT_PROTOCOLS or scheme in PLAINTEXT_PROTOCOLS)
                                     and proto not in TLS_OK_PROTOCOLS)
        if proto in TLS_OK_PROTOCOLS and tls is not False:
            plaintext = False
        if plaintext and host and not is_internal_host(host, a):
            add("plaintext", nid, f"{scheme or proto} without TLS on {host}",
                protocol=proto, host=host, port=a.get("port"))

        repo_map = per_repo_creds.get(nid) or {}
        if len(repo_map) >= 2:
            prints = {repo: fp for repo, fp in repo_map.items()}
            uniq = {fp for fp in prints.values()}
            if len(uniq) > 1:
                add("mixed_credentials", nid,
                    "same system used by several repos with different credentials",
                    protocol=proto, repos=sorted(prints),
                    credentials={repo: {"source": fp[0] or None, "at": fp[1] or None,
                                        "keys": list(fp[2])} for repo, fp in prints.items()})
        elif len(repos) >= 2:
            # linked graph whose source DBs are gone: several CREDENTIAL_FROM keys is the remaining signal
            keys = sorted({k for k in cred_keys})
            if len(keys) > 1:
                add("mixed_credentials", nid,
                    "same system has more than one credential key on a linked graph",
                    protocol=proto, keys=keys)

    # config literals whose key names a secret (password written in config/*.php)
    for r in st.q("SELECT id, name, file, line, attrs FROM nodes WHERE kind='config'"):
        a = json.loads(r["attrs"] or "{}")
        key = r["name"] or r["id"][len("config:"):]
        last = key.split(".")[-1].lower()
        if last in ("password", "secret", "token", "pass", "passwd") and a.get("value") not in (None, "", []):
            add("hardcoded", r["id"], f"hard-coded credential in config key {key} (value not shown)",
                protocol="config", at=f"{r['file']}:{r['line']}" if r["file"] else None)

    findings.sort(key=lambda x: (x["kind"], x["system"]))
    return {"ok": not findings, "findings": findings, "checked": listed["selected"],
            "filters": {"pattern": pattern, "protocol": protocol}}


def render_check(res: dict) -> str:
    if res["ok"]:
        return f"external check: clean ({res['checked']} systems)"
    L = [f"external check: {len(res['findings'])} findings ({res['checked']} systems)", ""]
    for f in res["findings"]:
        L.append(f"{f['kind']:20} {f['system']}")
        L.append(f"    {f['detail']}")
        if f.get("repos"):
            L.append("    repos " + ", ".join(f["repos"]))
        if f.get("at"):
            L.append(f"    at {f['at']}")
    L.append("")
    L.append("internal hosts (plaintext allowed): localhost, 127.0.0.1, ::1, *.localhost, *.local, "
             "and docker-compose / single-label service names")
    return "\n".join(L)
