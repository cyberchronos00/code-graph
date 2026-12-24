"""Read-only import of proxy HTTP history into `observed_route` nodes (#127 b).

Parses Burp Suite XML, OWASP ZAP HAR / API JSON, and Caido JSON / HAR. An
optional Caido API URL is accepted only when it is localhost. This module never
opens a connection to the application under test.
"""
from __future__ import annotations

import base64
import json
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path

UUID = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
HEX_TOKEN = re.compile(r"^[0-9a-fA-F]{16,}$")
NUMERIC = re.compile(r"^[0-9]+$")
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "[::1]"}


class TrafficError(ValueError):
    """The export could not be parsed, or a Caido URL is not localhost."""


def collapse_segment(seg: str) -> str:
    if not seg:
        return seg
    if NUMERIC.match(seg) or UUID.match(seg) or HEX_TOKEN.match(seg):
        return "{id}"
    return seg


def collapse_path(path: str) -> str:
    path = path.split("?", 1)[0].split("#", 1)[0]
    if not path.startswith("/"):
        path = "/" + path
    parts = [collapse_segment(p) for p in path.split("/")]
    out = "/".join(parts)
    return out if out.startswith("/") else "/" + out


def _json_keys(raw: str | bytes | None) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, bytes):
        try:
            raw = raw.decode("utf-8")
        except UnicodeDecodeError:
            return []
    text = raw.strip()
    if not text:
        return []
    if text.startswith("{") or text.startswith("["):
        try:
            obj = json.loads(text)
        except json.JSONDecodeError:
            return []
        if isinstance(obj, dict):
            return sorted(str(k) for k in obj.keys())
        return []
    # form body
    if "=" in text and not text.startswith("<"):
        keys = []
        for pair in text.split("&"):
            k = pair.split("=", 1)[0]
            if k:
                keys.append(urllib.parse.unquote_plus(k))
        return sorted(set(keys))
    return []


def _query_keys(url: str, extra: list | None = None) -> list[str]:
    keys = []
    parsed = urllib.parse.urlparse(url)
    keys.extend(urllib.parse.parse_qs(parsed.query, keep_blank_values=True).keys())
    for item in extra or []:
        if isinstance(item, dict) and item.get("name"):
            keys.append(str(item["name"]))
        elif isinstance(item, str):
            keys.append(item)
    return sorted(set(keys))


def _decode_maybe_b64(text: str | None, flag: str | None) -> str:
    if not text:
        return ""
    if (flag or "").lower() == "true":
        try:
            return base64.b64decode(text).decode("utf-8", errors="replace")
        except (ValueError, TypeError):
            return text
    return text


def _parse_raw_http(raw: str) -> dict:
    """Split a raw HTTP request or response into start-line, headers, body."""
    raw = raw.replace("\r\n", "\n")
    head, _, body = raw.partition("\n\n")
    lines = head.split("\n")
    start = lines[0] if lines else ""
    headers = {}
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    return {"start": start, "headers": headers, "body": body}


def _obs(method: str, url: str, status: int | None, query_keys: list[str],
         body_keys: list[str], source: str) -> dict:
    parsed = urllib.parse.urlparse(url if "://" in url else "http://local" + (url if url.startswith("/") else "/" + url))
    path = collapse_path(parsed.path or "/")
    method = (method or "GET").upper()
    qk = query_keys or _query_keys(url)
    return {
        "method": method, "path": path, "url": url, "status": status,
        "query_keys": qk, "body_keys": body_keys, "source": source,
    }


def parse_burp_xml(data: bytes | str) -> list[dict]:
    if isinstance(data, bytes):
        text = data.decode("utf-8", errors="replace")
    else:
        text = data
    try:
        root = ET.fromstring(text)
    except ET.ParseError as ex:
        raise TrafficError(f"Burp XML: {ex}") from ex
    items = root.findall(".//item")
    if root.tag != "items" and not items:
        raise TrafficError("Burp XML: expected <items><item>…")
    out = []
    for item in items:
        url = (item.findtext("url") or "").strip()
        method = (item.findtext("method") or "GET").strip()
        status_txt = (item.findtext("status") or "").strip()
        status = int(status_txt) if status_txt.isdigit() else None
        req_el = item.find("request")
        resp_el = item.find("response")
        req_raw = _decode_maybe_b64(req_el.text if req_el is not None else "",
                                    req_el.get("base64") if req_el is not None else None)
        resp_raw = _decode_maybe_b64(resp_el.text if resp_el is not None else "",
                                     resp_el.get("base64") if resp_el is not None else None)
        req = _parse_raw_http(req_raw) if req_raw else {"start": "", "headers": {}, "body": ""}
        if not url:
            # GET /path HTTP/1.1
            bits = req["start"].split()
            if len(bits) >= 2:
                method = bits[0]
                host = req["headers"].get("host", "local")
                url = f"http://{host}{bits[1]}"
        if status is None and resp_raw:
            resp = _parse_raw_http(resp_raw)
            bits = resp["start"].split()
            if len(bits) >= 2 and bits[1].isdigit():
                status = int(bits[1])
        body_keys = _json_keys(req.get("body"))
        out.append(_obs(method, url, status, _query_keys(url), body_keys, "burp"))
    return out


def parse_har(data: bytes | str, source: str = "zap") -> list[dict]:
    obj = json.loads(data.decode("utf-8") if isinstance(data, bytes) else data)
    log = obj.get("log") if isinstance(obj, dict) else None
    entries = (log or obj).get("entries") if isinstance(log or obj, dict) else None
    if not isinstance(entries, list):
        raise TrafficError("HAR: missing log.entries")
    out = []
    for ent in entries:
        req = ent.get("request") or {}
        resp = ent.get("response") or {}
        url = req.get("url") or ""
        method = req.get("method") or "GET"
        status = resp.get("status")
        try:
            status = int(status) if status is not None else None
        except (TypeError, ValueError):
            status = None
        qk = _query_keys(url, req.get("queryString"))
        post = req.get("postData") or {}
        body_keys = []
        if post.get("params"):
            body_keys = sorted({p.get("name") for p in post["params"] if p.get("name")})
        elif post.get("text"):
            body_keys = _json_keys(post.get("text"))
        out.append(_obs(method, url, status, qk, body_keys, source))
    return out


def _walk_zap(obj, acc: list[dict]) -> None:
    if isinstance(obj, list):
        for x in obj:
            _walk_zap(x, acc)
        return
    if not isinstance(obj, dict):
        return
    method = obj.get("method") or obj.get("Method")
    url = obj.get("url") or obj.get("uri") or obj.get("URL")
    if method and url:
        status = obj.get("status") or obj.get("statusCode") or obj.get("code")
        try:
            status = int(status) if status is not None else None
        except (TypeError, ValueError):
            status = None
        body_keys = _json_keys(obj.get("requestBody") or obj.get("request_body") or obj.get("body"))
        acc.append(_obs(str(method), str(url), status, _query_keys(str(url)), body_keys, "zap"))
        return
    for v in obj.values():
        if isinstance(v, (dict, list)):
            _walk_zap(v, acc)


def parse_zap(data: bytes | str, filename: str = "") -> list[dict]:
    text = data.decode("utf-8") if isinstance(data, bytes) else data
    stripped = text.lstrip()
    if stripped.startswith("<"):
        # ZAP can also export XML similar to HAR-in-XML; try Burp-like items then fail over
        try:
            return parse_burp_xml(text)
        except TrafficError:
            raise TrafficError("ZAP XML export was not recognised")
    obj = json.loads(text)
    if isinstance(obj, dict) and ("log" in obj or "entries" in obj):
        return parse_har(text, source="zap")
    acc: list[dict] = []
    _walk_zap(obj, acc)
    if not acc:
        raise TrafficError("ZAP JSON: no method/url records found")
    return acc


def parse_caido_json(data: bytes | str) -> list[dict]:
    text = data.decode("utf-8") if isinstance(data, bytes) else data
    obj = json.loads(text)
    if isinstance(obj, dict) and ("log" in obj or "entries" in obj):
        return parse_har(text, source="caido")
    rows = []
    if isinstance(obj, list):
        rows = obj
    elif isinstance(obj, dict):
        for key in ("requests", "items", "messages", "data", "results"):
            if isinstance(obj.get(key), list):
                rows = obj[key]
                break
        if not rows and obj.get("method") and (obj.get("url") or obj.get("host")):
            rows = [obj]
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        method = row.get("method") or row.get("verb") or "GET"
        url = row.get("url") or row.get("uri")
        if not url:
            host = row.get("host") or "local"
            path = row.get("path") or "/"
            scheme = "https" if row.get("tls") or row.get("is_tls") else "http"
            url = f"{scheme}://{host}{path if str(path).startswith('/') else '/' + str(path)}"
        status = row.get("status") or row.get("status_code") or row.get("statusCode")
        try:
            status = int(status) if status is not None else None
        except (TypeError, ValueError):
            status = None
        body = row.get("body") or row.get("request_body") or row.get("raw")
        qk = row.get("query_keys") or _query_keys(str(url))
        if isinstance(qk, str):
            qk = [qk]
        bk = row.get("body_keys") or _json_keys(body)
        out.append(_obs(str(method), str(url), status, list(qk), list(bk) if isinstance(bk, list) else _json_keys(bk), "caido"))
    if not out:
        raise TrafficError("Caido JSON: no requests found")
    return out


def _assert_localhost(url: str) -> urllib.parse.ParseResult:
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or host not in LOCAL_HOSTS:
        raise TrafficError(
            f"Caido API {url!r} is not localhost; the importer never connects to a target")
    return parsed


def fetch_caido_localhost(api_url: str, timeout: float = 10.0) -> list[dict]:
    """Read request history from a user-specified localhost Caido API. Never a remote target."""
    _assert_localhost(api_url)
    req = urllib.request.Request(api_url, headers={"User-Agent": "cg-code-graph-import-traffic",
                                                   "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - localhost only
            body = resp.read(20 * 1024 * 1024)
    except urllib.error.URLError as ex:
        raise TrafficError(f"Caido localhost API: {ex}") from ex
    return parse_caido_json(body)


def detect_format(path: Path, data: bytes) -> str:
    name = path.name.lower()
    head = data.lstrip()[:200]
    if name.endswith(".xml") or head.startswith(b"<"):
        return "burp"
    if name.endswith(".har"):
        return "har"
    if name.endswith(".json"):
        try:
            obj = json.loads(data.decode("utf-8"))
        except json.JSONDecodeError as ex:
            raise TrafficError(f"{path}: {ex}") from ex
        if isinstance(obj, dict) and ("log" in obj or "entries" in obj):
            return "har"
        blob = json.dumps(obj)[:2000].lower()
        if "caido" in blob or (isinstance(obj, dict) and "requests" in obj):
            return "caido"
        return "zap"
    if head.startswith(b"{") or head.startswith(b"["):
        return "zap"
    raise TrafficError(f"cannot detect proxy export format for {path}")


def parse_export(path: str | Path, source: str | None = None) -> tuple[str, list[dict]]:
    p = Path(path)
    if not p.is_file():
        raise TrafficError(f"export not found: {path}")
    data = p.read_bytes()
    kind = (source or detect_format(p, data)).lower()
    if kind in ("burp", "burp-xml"):
        return "burp", parse_burp_xml(data)
    if kind in ("har",):
        src = source if source in ("zap", "caido") else ("caido" if "caido" in p.name.lower() else "zap")
        return src, parse_har(data, source=src)
    if kind in ("zap", "zap-har", "zap-json"):
        return "zap", parse_zap(data, p.name)
    if kind in ("caido", "caido-json"):
        return "caido", parse_caido_json(data)
    raise TrafficError(f"unknown source {kind!r} (burp, zap, caido)")


def collapse_observations(rows: list[dict]) -> list[dict]:
    groups: dict[tuple[str, str, str], dict] = {}
    for row in rows:
        key = (row["source"], row["method"], row["path"])
        g = groups.get(key)
        if g is None:
            groups[key] = {
                "source": row["source"], "method": row["method"], "path": row["path"],
                "count": 1, "statuses": Counter([row["status"]] if row.get("status") else []),
                "query_keys": set(row.get("query_keys") or []),
                "body_keys": set(row.get("body_keys") or []),
                "sample_url": row.get("url"),
            }
        else:
            g["count"] += 1
            if row.get("status"):
                g["statuses"][row["status"]] += 1
            g["query_keys"].update(row.get("query_keys") or [])
            g["body_keys"].update(row.get("body_keys") or [])
    out = []
    for g in groups.values():
        status = g["statuses"].most_common(1)[0][0] if g["statuses"] else None
        out.append({
            "source": g["source"], "method": g["method"], "path": g["path"],
            "count": g["count"], "status": status,
            "query_keys": sorted(g["query_keys"]), "body_keys": sorted(g["body_keys"]),
            "sample_url": g["sample_url"],
            "id": f"observed_route:{g['method']} {g['path']}",
            "name": f"{g['method']} {g['path']}",
        })
    return sorted(out, key=lambda r: (r["method"], r["path"], r["source"]))


def observed_node_id(method: str, path: str) -> str:
    return f"observed_route:{method.upper()} {path}"
