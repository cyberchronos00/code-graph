"""Laravel facades and PHP disks / mailers as external CONNECTS_TO (#114).

`Redis::`, `Cache::store()` / `Cache::`, `Mail::` / `Mail::mailer()`, and `Storage::disk()` /
`Storage::` attach to the system named by `config/database.php`, `config/cache.php`,
`config/mail.php` and `config/filesystems.php`. Existing config-script CONNECTS_TO edges stay.
SaaS mailers and s3 / gcs / azure disks stay with `sdk_systems`. SMTP mailers and sftp / ftp
disks are created here when the host is not loopback.
"""
from __future__ import annotations

import re
from pathlib import Path

from .external import LOOPBACK, PORTS, parse_dsn, read_compose, read_env_example, target_of
from .presets import skip_dirs

SKIP = skip_dirs("common") | {"vendor"}
REDIS_CALL = re.compile(
    r"""(?:\\?Illuminate\\Support\\Facades\\)?\\?Redis::(?:connection\(\s*['\"]([\w\-]+)['\"]\s*\)\s*->\s*)?(\w+)\s*\("""
)
CACHE_STORE = re.compile(
    r"""(?:\\?Illuminate\\Support\\Facades\\)?\\?Cache::store\(\s*['\"]([\w\-]+)['\"]\s*\)"""
)
CACHE_CALL = re.compile(
    r"""(?:\\?Illuminate\\Support\\Facades\\)?\\?Cache::(?!store\b)(\w+)\s*\("""
)
MAIL_CALL = re.compile(
    r"""(?:\\?Illuminate\\Support\\Facades\\)?\\?Mail::(send|raw|html|plain|queue|later|sendNow|to|cc|bcc|mailer)\s*\("""
)
STORAGE_DISK = re.compile(
    r"""(?:\\?Illuminate\\Support\\Facades\\)?\\?Storage::disk\(\s*['\"]([\w\-]+)['\"]\s*\)(?:\s*->\s*(\w+))?"""
)
STORAGE_CALL = re.compile(
    r"""(?:\\?Illuminate\\Support\\Facades\\)?\\?Storage::(?!disk\b)(put|get|exists|delete|copy|move|url|size|download|prepend|append)\s*\("""
)
SDK_DISKS = {"s3", "gcs", "google", "azure"}
SKIP_MAIL = {"sendmail", "log", "array", "failover", "roundrobin", "mailpit", "mailtrap"}
SKIP_CACHE = {"file", "array", "null", "octane", "session", "dynamodb", "apc"}
SKIP_DISK = {"local", "public", "root"}


def _php_files(root: Path):
    out = []
    for p in root.rglob("*.php"):
        rel_parts = p.relative_to(root).parts
        if SKIP.isdisjoint(rel_parts) and "tests" not in rel_parts and "Tests" not in rel_parts:
            out.append(p)
            if len(out) >= 800:
                break
    return out


def _read(path: Path) -> str:
    try:
        return path.read_text(errors="ignore")
    except OSError:
        return ""


def _line_at(text: str, pos: int) -> int:
    return text[:pos].count("\n") + 1


def _php_array(text: str, open_at: int) -> str:
    if open_at < 0 or open_at >= len(text) or text[open_at] != "[":
        return ""
    depth, i, n = 0, open_at, len(text)
    while i < n:
        c = text[i]
        if c in "'\"":
            q = c
            i += 1
            while i < n and text[i] != q:
                i += 2 if text[i] == "\\" else 1
            i += 1
            continue
        if c == "[":
            depth += 1
        elif c == "]":
            depth -= 1
            if depth == 0:
                return text[open_at:i + 1]
        i += 1
    return text[open_at:]


def _php_prop(text: str, key: str) -> str | None:
    m = re.search(rf"""['\"]{re.escape(key)}['\"]\s*=>\s*""", text)
    if not m:
        return None
    i, n, depth = m.end(), len(text), 0
    start = i
    while i < n and i < start + 400:
        c = text[i]
        if c in "'\"":
            q = c
            i += 1
            while i < n and text[i] != q:
                i += 2 if text[i] == "\\" else 1
            i += 1
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            if depth == 0:
                break
            depth -= 1
        elif c == "," and depth == 0:
            break
        i += 1
    return text[start:i].strip() or None


def _env_in(expr: str | None) -> str | None:
    if not expr:
        return None
    m = re.search(r"""(?:getenv|env)\(\s*['\"](\w+)['\"]""", expr)
    return m.group(1) if m else None


def _lit_in(expr: str | None) -> str | None:
    if not expr:
        return None
    m = re.search(r"""['\"]([^'\"]+)['\"]""", expr)
    if not m:
        return None
    v = m.group(1)
    if "{" in v or "$" in v:
        return None
    return v


def _env_default(expr: str | None) -> str | None:
    if not expr:
        return None
    m = re.search(r"""(?:getenv|env)\(\s*['\"][^'\"]+['\"]\s*,\s*['\"]([^'\"]*)['\"]""", expr)
    return m.group(1) if m else None


def _named_blocks(text: str, section: str) -> dict[str, str]:
    i = text.find(f"'{section}'")
    if i < 0:
        i = text.find(f'"{section}"')
    if i < 0:
        return {}
    body = _php_array(text, text.find("[", i))
    out, j, n, depth = {}, 0, len(body), 0
    while j < n:
        m = re.match(r"""\s*['\"]([\w\-]+)['\"]\s*=>\s*\[""", body[j:])
        if not m or depth != 1:
            c = body[j]
            depth += 1 if c == "[" else -1 if c == "]" else 0
            j += 1
            continue
        open_b = j + m.end() - 1
        inner = _php_array(body, open_b)
        out[m.group(1)] = inner
        j = open_b + len(inner)
    return out


def _default_name(text: str, key: str = "default") -> tuple[str | None, str | None]:
    m = re.search(rf"""['\"]{key}['\"]\s*=>\s*([^\n]+)""", text)
    if not m:
        return None, None
    expr = m.group(1)
    return _lit_in(expr) or _env_default(expr), _env_in(expr)


def _fn_index(builder):
    by_file: dict = {}
    for n in builder.nodes.values():
        if n.file and n.kind in ("function", "method") and n.line:
            by_file.setdefault(n.file, []).append(n)

    def fn_at(rel, line):
        best = None
        for n in by_file.get(rel) or []:
            if n.line <= line and (n.end_line or n.line) >= line:
                if best is None or n.line >= best.line:
                    best = n
        return best.id if best else f"script:{rel}" if f"script:{rel}" in builder.nodes else f"module:{rel}"

    return fn_at


def _systems(builder, proto: str) -> list:
    return [n for n in builder.nodes.values()
            if n.kind == "external" and (n.attrs or {}).get("protocol") == proto]


def _pick(builder, proto: str, host: str | None = None):
    hits = _systems(builder, proto)
    if host:
        for n in hits:
            a = n.attrs or {}
            if (a.get("host") or "").lower() == host.lower() or (a.get("deployment_name") or "") == host.lower():
                return n
            if host.lower() in n.id.lower():
                return n
        return None
    return hits[0] if hits else None


def attach_laravel_clients(builder, root, st) -> None:
    root = Path(root)
    if not any(root.glob("config/*.php")) and not any(p.suffix == ".php" for p in root.glob("*.php")):
        # still scan app PHP when artisan/config is nested; skip only when the tree has no PHP
        if not any(root.rglob("*.php")):
            return
    ex = read_env_example(root)
    compose = read_compose(root)
    fn_at = _fn_index(builder)

    def val(key):
        v = ex.get(key)
        return v[0] if v else None

    def resolve_host(proto, host_expr, port_expr=None, password_expr=None, file="", line=0):
        host = None
        src = None
        ek = _env_in(host_expr)
        lit = _lit_in(host_expr) if not ek else None
        if ek:
            host = val(ek) or _env_default(host_expr)
            src = ("env-example", ex[ek][1]) if ek in ex and val(ek) else ("env", ek)
        elif lit:
            host, src = lit, ("literal", f"{file}:{line}" if file else None)
        if not host:
            return None
        port = None
        pek = _env_in(port_expr)
        if pek and val(pek) and str(val(pek)).isdigit():
            port = int(val(pek))
        elif _lit_in(port_expr) and str(_lit_in(port_expr)).isdigit():
            port = int(_lit_in(port_expr))
        elif _env_default(port_expr) and str(_env_default(port_expr)).isdigit():
            port = int(_env_default(port_expr))
        elif port_expr and re.fullmatch(r"\d{2,5}", port_expr.strip()):
            port = int(port_expr.strip())
        port = port or PORTS.get(proto)
        host_l = host.lower()
        if host_l in LOOPBACK:
            return None
        attrs = {"address_source": src[0] if src else "config",
                 "address_at": src[1] if src and src[0] != "env" else (f"env:{ek}" if ek else None)}
        if host_l in compose:
            c = compose[host_l]
            attrs.update({"deployment_name": host_l, "image": c["image"], "compose_file": c["file"],
                          "address_source": "compose"})
            port = port or c["port"]
            target, conf = target_of(host_l, port), "resolved"
        elif re.match(r"^[A-Za-z0-9.\-]+$", host):
            target, conf = target_of(host_l, port), "exact" if src and src[0] == "literal" else "resolved"
        elif ek:
            target, conf = f"env:{ek}", "heuristic"
            attrs["address_source"] = "env"
        else:
            return None
        nid = builder.add_node("external", f"{proto}:{target}", f"{proto}:{target}", fqn=f"{proto}:{target}",
                               attrs={"protocol": proto, "target": target, "confidence": conf})
        n = builder.nodes[nid]
        for k, v in attrs.items():
            if v not in (None, "", []):
                n.attrs.setdefault(k, v)
        if ":" in str(target) and not str(target).startswith(("env:", "config:")):
            h, _, p = str(target).rpartition(":")
            if p.isdigit():
                n.attrs.setdefault("host", h)
                n.attrs.setdefault("port", int(p))
        pw_ek = _env_in(password_expr)
        pw_lit = _lit_in(password_expr) if password_expr and not pw_ek else None
        if pw_ek:
            eid = f"env:{pw_ek}"
            if eid in builder.nodes:
                builder.add_edge(nid, eid, "CREDENTIAL_FROM", None, None, "resolved", secret_kind="password")
            n.attrs.setdefault("credential_source", "env")
            n.attrs.setdefault("credential_at", eid)
        elif pw_lit:
            n.attrs["credential_source"] = "literal"
            n.attrs["credential_at"] = f"{file}:{line}" if file else n.attrs.get("credential_at")
        if ek and f"env:{ek}" in builder.nodes:
            builder.add_edge(nid, f"env:{ek}", "CONFIGURED_BY", None, None, conf)
        st["systems"] = st.get("systems", 0) + (0 if nid in getattr(builder, "_laravel_seen", set()) else 0)
        return nid

    def connect(src, nid, file, line, op, via):
        if not nid or src not in builder.nodes:
            return
        builder.add_edge(src, nid, "CONNECTS_TO", file, line, "resolved", op=op, via=via)
        st["connects"] = st.get("connects", 0) + 1

    # ---- config
    db_php = _read(root / "config" / "database.php")
    cache_php = _read(root / "config" / "cache.php")
    mail_php = _read(root / "config" / "mail.php")
    fs_php = _read(root / "config" / "filesystems.php")

    redis_conns = _named_blocks(db_php, "redis") if db_php else {}
    redis_default = "default" if "default" in redis_conns else (next(iter(redis_conns), None))
    redis_nodes: dict[str, str] = {}
    for name, inner in redis_conns.items():
        url = _php_prop(inner, "url")
        nid = None
        if url and _lit_in(url) and "://" in (_lit_in(url) or ""):
            d = parse_dsn(_lit_in(url) or "")
            if d and (d.get("host") or "").lower() not in LOOPBACK:
                nid = _pick(builder, "redis", d.get("host"))
        if nid is None:
            existing = _pick(builder, "redis", _lit_in(_php_prop(inner, "host")) or (
                val(_env_in(_php_prop(inner, "host")) or "") if _env_in(_php_prop(inner, "host")) else None))
            if existing:
                nid = existing.id
            else:
                nid = resolve_host("redis", _php_prop(inner, "host"), _php_prop(inner, "port"),
                                   _php_prop(inner, "password"), "config/database.php", 1)
        if nid:
            redis_nodes[name] = nid

    cache_stores = _named_blocks(cache_php, "stores") if cache_php else {}
    cache_default, cache_env = _default_name(cache_php) if cache_php else (None, None)
    if cache_env and val(cache_env):
        cache_default = val(cache_env)
    cache_nodes: dict[str, str] = {}
    sql_nodes = [n.id for n in builder.nodes.values()
                 if n.kind == "external" and (n.attrs or {}).get("protocol") in ("postgres", "mysql", "mssql")]
    for name, inner in cache_stores.items():
        driver = (_lit_in(_php_prop(inner, "driver")) or name).lower()
        if driver in SKIP_CACHE:
            continue
        if driver in ("redis", "valkey"):
            conn = _lit_in(_php_prop(inner, "connection")) or redis_default
            nid = redis_nodes.get(conn) or (_pick(builder, "redis").id if _pick(builder, "redis") else None)
            if nid:
                cache_nodes[name] = nid
        elif driver == "memcached":
            servers = inner
            host_m = re.search(r"""['\"]host['\"]\s*=>\s*([^,\]]+)""", servers)
            nid = resolve_host("memcached", host_m.group(1) if host_m else None,
                               None, None, "config/cache.php", 1)
            existing = _pick(builder, "memcached")
            cache_nodes[name] = (existing.id if existing else nid)
        elif driver == "database" and sql_nodes:
            cache_nodes[name] = sql_nodes[0]

    mailers = _named_blocks(mail_php, "mailers") if mail_php else {}
    mail_default, mail_env = _default_name(mail_php) if mail_php else (None, None)
    if mail_env and val(mail_env):
        mail_default = val(mail_env)
    smtp_nodes: dict[str, str] = {}
    for name, inner in mailers.items():
        transport = (_lit_in(_php_prop(inner, "transport")) or name).lower()
        if transport != "smtp":
            continue
        existing = _pick(builder, "smtp", _lit_in(_php_prop(inner, "host")) or (
            val(_env_in(_php_prop(inner, "host")) or "") if _env_in(_php_prop(inner, "host")) else None))
        nid = existing.id if existing else resolve_host(
            "smtp", _php_prop(inner, "host"), _php_prop(inner, "port"),
            _php_prop(inner, "password"), "config/mail.php", 1)
        if nid:
            smtp_nodes[name] = nid

    disks = _named_blocks(fs_php, "disks") if fs_php else {}
    disk_default, disk_env = _default_name(fs_php) if fs_php else (None, None)
    if disk_env and val(disk_env):
        disk_default = val(disk_env)
    disk_nodes: dict[str, str] = {}
    disk_sdk: set[str] = set()
    for name, inner in disks.items():
        driver = (_lit_in(_php_prop(inner, "driver")) or "").lower()
        if driver in SDK_DISKS:
            disk_sdk.add(name)
            proto = {"s3": "s3", "gcs": "gcs", "google": "gcs", "azure": "azure-blob"}[driver]
            hit = _pick(builder, proto)
            if hit:
                disk_nodes[name] = hit.id
            continue
        if driver in SKIP_DISK or not driver:
            continue
        if driver in ("sftp", "ftp", "ftps"):
            proto = driver
            existing = _pick(builder, proto, _lit_in(_php_prop(inner, "host")) or (
                val(_env_in(_php_prop(inner, "host")) or "") if _env_in(_php_prop(inner, "host")) else None))
            nid = existing.id if existing else resolve_host(
                proto, _php_prop(inner, "host"), _php_prop(inner, "port"),
                _php_prop(inner, "password"), "config/filesystems.php", 1)
            if nid:
                disk_nodes[name] = nid

    # ---- call sites
    for path in _php_files(root):
        rel = str(path.relative_to(root)).replace("\\", "/")
        if rel.startswith("config/"):
            continue
        txt = _read(path)
        if not txt:
            continue
        if "Redis::" in txt:
            for m in REDIS_CALL.finditer(txt):
                conn = m.group(1) or redis_default
                nid = redis_nodes.get(conn) if conn else None
                if nid is None and _pick(builder, "redis"):
                    nid = _pick(builder, "redis").id
                line = _line_at(txt, m.start())
                connect(fn_at(rel, line), nid, rel, line, m.group(2), "laravel Redis")
        if "Cache::" in txt:
            for m in CACHE_STORE.finditer(txt):
                nid = cache_nodes.get(m.group(1))
                line = _line_at(txt, m.start())
                connect(fn_at(rel, line), nid, rel, line, "store", "laravel Cache")
            if cache_default and cache_default in cache_nodes:
                for m in CACHE_CALL.finditer(txt):
                    # skip when this call is the inner Cache::store(...)->get already counted? store is separate
                    line = _line_at(txt, m.start())
                    connect(fn_at(rel, line), cache_nodes[cache_default], rel, line, m.group(1), "laravel Cache")
        if "Mail::" in txt:
            for m in MAIL_CALL.finditer(txt):
                name = m.group(1)
                mailer = mail_default
                if name == "mailer":
                    lit = re.match(r"""\s*['\"]([\w\-]+)['\"]""", txt[m.end():m.end() + 80])
                    mailer = lit.group(1) if lit else mail_default
                if name in ("to", "cc", "bcc", "mailer"):
                    stmt = txt[m.end():m.end() + 500].split(";", 1)[0]
                    if not re.search(r"""->(send|queue|later|sendNow)\s*\(""", stmt):
                        continue
                if not mailer or mailer in SKIP_MAIL:
                    continue
                nid = smtp_nodes.get(mailer)
                if not nid:
                    continue
                line = _line_at(txt, m.start())
                connect(fn_at(rel, line), nid, rel, line, "send", "laravel Mail")
        if "Storage::" in txt:
            for m in STORAGE_DISK.finditer(txt):
                disk = m.group(1)
                if disk in disk_sdk:
                    continue  # sdk_systems already links s3 / gcs / azure
                nid = disk_nodes.get(disk)
                line = _line_at(txt, m.start())
                connect(fn_at(rel, line), nid, rel, line, m.group(2) or "disk", "laravel Storage")
            if disk_default and disk_default in disk_nodes:
                for m in STORAGE_CALL.finditer(txt):
                    line = _line_at(txt, m.start())
                    connect(fn_at(rel, line), disk_nodes[disk_default], rel, line, m.group(1), "laravel Storage")
