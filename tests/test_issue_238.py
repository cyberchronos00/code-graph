"""Viewer plan / path modes: project plans folder, symbol hints, path fields (#238)."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cg_code_graph import plans as P  # noqa: E402
from cg_code_graph.core.store import GraphStore  # noqa: E402
from cg_code_graph.indexer import index_project  # noqa: E402
from cg_code_graph.link import link  # noqa: E402
from cg_code_graph.viz.server import App, make_handler  # noqa: E402

APP_JS = ROOT / "cg_code_graph" / "viz" / "static" / "app.js"
INDEX = ROOT / "cg_code_graph" / "viz" / "static" / "index.html"
PKG_PLANS = Path(P.__file__).resolve().parents[1] / "plans"

PLAN_YAML = """\
plan_version: 1
name: {name}
title: {title}
status: draft
"""


def cg(*args, cwd=None):
    return subprocess.run([sys.executable, "-m", "cg_code_graph.cli", *map(str, args)],
                          cwd=cwd or ROOT, capture_output=True, text=True)


def _write_app(root: Path, class_name: str, method: str) -> None:
    root.mkdir(parents=True)
    (root / "mixer.py").write_text(
        f"class {class_name}:\n    def {method}(self):\n        return 1\n\n"
        f"def blend():\n    return {class_name}().{method}()\n"
    )


@pytest.fixture
def atelier(tmp_path):
    root = tmp_path / "palette-atelier"
    _write_app(root, "Palette", "init")
    db = tmp_path / "atelier.db"
    index_project(root, db, "palette-atelier")
    return {"root": root, "db": db, "st": GraphStore(db)}


@pytest.fixture
def combined(tmp_path):
    api = tmp_path / "palette-atelier"
    web = tmp_path / "swatch-studio"
    _write_app(api, "Palette", "init")
    _write_app(web, "Swatch", "paint")
    (web / "plans").mkdir()
    (web / "plans" / "tint.yaml").write_text(PLAN_YAML.format(name="tint", title="tint the swatch"))
    api_db, web_db, out = tmp_path / "api.db", tmp_path / "web.db", tmp_path / "combined.db"
    index_project(api, api_db, "palette-atelier")
    index_project(web, web_db, "swatch-studio")
    link(str(api_db), str(web_db), str(out), "palette-atelier", "swatch-studio")
    return {"api": api, "web": web, "db": out, "api_db": api_db, "web_db": web_db}


def test_default_plans_dir_is_project_root_never_package(atelier):
    resolved = P.resolve_plans_dir(None, str(atelier["db"]))
    assert resolved == str(atelier["root"] / "plans")
    assert Path(resolved) != PKG_PLANS
    assert "site-packages" not in resolved
    with pytest.raises(P.PlanError) as ei:
        P.find_plan("no-such-plan", resolved)
    msg = str(ei.value)
    assert str(atelier["root"] / "plans") in msg
    assert "site-packages" not in msg
    assert str(PKG_PLANS) not in msg


def test_configured_plans_dir_still_wins(tmp_path):
    root = tmp_path / "palette-atelier"
    _write_app(root, "Palette", "init")
    (root / ".cg.yaml").write_text("plans:\n  dir: docs/plans\n")
    db = tmp_path / "g.db"
    index_project(root, db, "palette-atelier")
    assert P.resolve_plans_dir(None, str(db)) == str(root / "docs" / "plans")
    assert P.resolve_plans_dir(str(tmp_path / "flag-plans"), str(db)) == str(tmp_path / "flag-plans")


def test_combined_graph_searches_each_repo_plans(combined):
    resolved = P.resolve_plans_dir(None, str(combined["db"]))
    assert isinstance(resolved, list)
    assert str(combined["api"] / "plans") in resolved
    assert str(combined["web"] / "plans") in resolved
    found = P.find_plan("tint", resolved)
    assert found == combined["web"] / "plans" / "tint.yaml"
    with pytest.raises(P.PlanError) as ei:
        P.find_plan("missing", resolved)
    msg = str(ei.value)
    assert str(combined["api"] / "plans") in msg and str(combined["web"] / "plans") in msg
    assert "site-packages" not in msg


def test_cli_plan_not_found_names_path_and_symbol_hint(atelier):
    r = cg("plan", "load", "Palette.init", "--db", atelier["db"])
    assert r.returncode == 2
    err = r.stderr
    assert "plan not found: Palette.init" in err
    assert str(atelier["root"] / "plans") in err
    assert "site-packages" not in err
    assert "`Palette.init` is a symbol, not a plan; switch mode to impact" in err
    r2 = cg("plan", "load", "no-such-plan", "--db", atelier["db"])
    assert r2.returncode == 2
    assert "plan not found: no-such-plan" in r2.stderr
    assert "switch mode to impact" not in r2.stderr
    r3 = cg("plan", "load", "missing.yaml", "--db", atelier["db"])
    assert "switch mode to impact" not in r3.stderr


def test_cli_plan_finds_file_in_project_plans(atelier):
    plans = atelier["root"] / "plans"
    plans.mkdir()
    (plans / "wash.yaml").write_text(PLAN_YAML.format(name="wash", title="wash the palette"))
    r = cg("plan", "load", "wash", "--db", atelier["db"])
    assert r.returncode == 0, r.stderr
    assert "wash" in r.stdout


def _serve(db):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(App(str(db))))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, f"http://127.0.0.1:{httpd.server_address[1]}"


def _get(base, path):
    try:
        with urllib.request.urlopen(base + path) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_viewer_api_plan_and_path_symbol_hints(atelier):
    httpd, base = _serve(atelier["db"])
    try:
        page = _get(base, "/")[1]
        assert b'id="pathfrom"' in page and b'id="pathto"' in page and b'id="addstop"' in page
        js = _get(base, "/app.js")[1]
        assert b"open in impact" in js and b"collectSpecs" in js and b"keepCommaPrefix" in js
        code, body = _get(base, "/api/graph?mode=plan&spec=Palette.init")
        assert code == 400
        err = json.loads(body)
        assert "plan not found: Palette.init" in err["error"]
        assert str(atelier["root"] / "plans") in err["error"]
        assert "site-packages" not in err["error"]
        assert err["open_in_impact"] == "Palette.init"
        assert "switch mode to impact" in err["hint"]
        code, body = _get(base, "/api/graph?mode=path&spec=Palette.init")
        assert code == 400
        err = json.loads(body)
        assert "path needs a source and a target" in err["error"]
        assert err["open_in_impact"] == "Palette.init"
        assert "path takes `src, dst`" in err["hint"]
        code, body = _get(base, "/api/graph?mode=plan&spec=no-such-plan")
        err = json.loads(body)
        assert code == 400 and "open_in_impact" not in err
        code, body = _get(base, "/api/graph?mode=impact&spec=Palette.init")
        assert code == 200
        g = json.loads(body)
        assert any("Palette.init" in (n.get("fqn") or n["id"]) or n.get("name") == "init" for n in g["nodes"])
    finally:
        httpd.shutdown()


def test_viewer_api_combined_plan_from_second_repo(combined):
    httpd, base = _serve(combined["db"])
    try:
        code, body = _get(base, "/api/graph?mode=plan&spec=tint")
        assert code == 200, body
        g = json.loads(body)
        assert g["meta"]["plan"] == "tint"
        code, body = _get(base, "/api/plans")
        names = {p.get("name") for p in json.loads(body)}
        assert "tint" in names
        code, body = _get(base, "/api/graph?mode=plan&spec=Swatch.paint")
        err = json.loads(body)
        assert code == 400
        assert str(combined["api"] / "plans") in err["error"]
        assert str(combined["web"] / "plans") in err["error"]
        assert err["open_in_impact"] == "Swatch.paint"
    finally:
        httpd.shutdown()


def test_path_mode_accepts_waypoints(atelier):
    from cg_code_graph.viz import graph as G
    g = G.build(atelier["st"], "path", ["blend", "Palette.init"])
    assert g["meta"]["specs"] == ["blend", "Palette.init"]
    with pytest.raises(ValueError) as ei:
        G.build(atelier["st"], "path", ["Palette.init"])
    assert "path takes `src, dst`" in str(ei.value)


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_viewer_js_and_html_parse():
    subprocess.run(["node", "--check", str(APP_JS)], check=True, capture_output=True, text=True)
    html = INDEX.read_text()
    assert 'id="pathfrom"' in html and 'placeholder="source"' in html
    assert 'id="pathto"' in html and 'placeholder="target"' in html
    assert 'id="addstop"' in html and "Add stop" in html
    src = APP_JS.read_text()
    assert "keepCommaPrefix" in src and "open_in_impact" in src
    assert "getAll('spec')" in src
    # combined spec: suggestion replaces only the segment after the last comma
    assert "lastIndexOf(',')" in src


CHROME = shutil.which("google-chrome") or shutil.which("google-chrome-stable") or shutil.which("chromium")


class _Cdp:
    """Tiny Chrome DevTools Protocol client (stdlib websocket) for viewer JS checks."""

    def __init__(self, chrome: str, port: int):
        import os
        import socket
        import struct
        import time
        import base64
        self._os, self._socket, self._struct, self._time = os, socket, struct, time
        self._base64 = base64
        self.proc = subprocess.Popen(
            [chrome, "--headless=new", "--disable-gpu", "--no-sandbox", f"--remote-debugging-port={port}", "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        tabs = None
        for _ in range(50):
            try:
                tabs = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=0.5).read())
                break
            except Exception:
                time.sleep(0.1)
        if not tabs:
            self.close()
            raise RuntimeError("chrome did not start")
        page = next(t for t in tabs if t.get("type") == "page")
        ws = page["webSocketDebuggerUrl"]
        hostport, path = ws[5:].split("/", 1)
        host, p = hostport.split(":")
        self.sock = socket.create_connection((host, int(p)), timeout=8)
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall(
            (f"GET /{path} HTTP/1.1\r\nHost: {hostport}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
             f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            buf += self.sock.recv(4096)
        self._id = 0

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass
        self.proc.kill()
        self.proc.wait(timeout=5)

    def _send(self, obj):
        data = json.dumps(obj).encode()
        mask = self._os.urandom(4)
        n = len(data)
        hdr = bytes([0x81, 0x80 | n]) if n < 126 else (
            bytes([0x81, 0x80 | 126]) + self._struct.pack("!H", n) if n < 65536
            else bytes([0x81, 0x80 | 127]) + self._struct.pack("!Q", n))
        self.sock.sendall(hdr + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def _recv(self):
        def recvn(n):
            b = b""
            while len(b) < n:
                c = self.sock.recv(n - len(b))
                if not c:
                    raise EOFError
                b += c
            return b
        while True:
            hdr = recvn(2)
            opcode = hdr[0] & 0x0F
            ln = hdr[1] & 0x7F
            if ln == 126:
                ln = self._struct.unpack("!H", recvn(2))[0]
            elif ln == 127:
                ln = self._struct.unpack("!Q", recvn(8))[0]
            payload = recvn(ln)
            if opcode == 0x9:  # ping
                continue
            if opcode == 0x8:
                raise EOFError
            return json.loads(payload)

    def call(self, method, **params):
        self._id += 1
        mid = self._id
        self._send({"id": mid, "method": method, "params": params})
        while True:
            msg = self._recv()
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(msg["error"])
                return msg.get("result") or {}

    def eval(self, expression):
        r = self.call("Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=True)
        return (r.get("result") or {}).get("value")

    def goto(self, url):
        self.call("Page.enable")
        self.call("Page.navigate", url=url)
        for _ in range(50):
            if self.eval("document.readyState") == "complete":
                return
            self._time.sleep(0.1)
        raise RuntimeError("page did not load")


@pytest.mark.skipif(not CHROME, reason="chrome is not installed")
def test_viewer_hash_round_trip_and_open_in_impact(atelier):
    httpd, base = _serve(atelier["db"])
    cdp = _Cdp(CHROME, 9334)
    try:
        cdp.goto(base + "/#mode=path&spec=blend&spec=Swatch.paint&spec=Palette.init")
        cdp.eval("new Promise((r) => setTimeout(r, 400))")
        state = cdp.eval("""({
          mode: document.getElementById('mode').value,
          from: document.getElementById('pathfrom').value,
          to: document.getElementById('pathto').value,
          stops: [...document.querySelectorAll('.pathstopin')].map((e) => e.value),
          hash: location.hash
        })""")
        assert state["mode"] == "path"
        assert state["from"] == "blend" and state["to"] == "Palette.init"
        assert state["stops"] == ["Swatch.paint"]
        assert "spec=blend" in state["hash"] and "spec=Swatch.paint" in state["hash"] and "spec=Palette.init" in state["hash"]

        # empty added stop is ignored when collecting
        empty = cdp.eval("""(() => {
          document.getElementById('addstop').click()
          const specs = [document.getElementById('pathfrom').value,
            ...[...document.querySelectorAll('.pathstopin')].map((e) => e.value.trim()).filter(Boolean),
            document.getElementById('pathto').value]
          return specs
        })()""")
        assert empty == ["blend", "Swatch.paint", "Palette.init"]

        cdp.goto(base + "/#mode=plan&spec=Palette.init")
        cdp.eval("new Promise((r) => setTimeout(r, 500))")
        plan = cdp.eval("""({
          status: document.getElementById('status').innerText,
          btn: !!document.querySelector('#status button.openimpact'),
          site: document.getElementById('status').innerText.includes('site-packages')
        })""")
        assert "plan not found: Palette.init" in plan["status"]
        assert "switch mode to impact" in plan["status"]
        assert plan["btn"] and not plan["site"]
        cdp.eval("document.querySelector('#status button.openimpact').click()")
        cdp.eval("new Promise((r) => setTimeout(r, 500))")
        after = cdp.eval("""({
          mode: document.getElementById('mode').value,
          spec: document.getElementById('spec').value,
          ready: document.body.dataset.ready
        })""")
        assert after["mode"] == "impact" and after["spec"] == "Palette.init"
        assert after["ready"] != "error"
        assert cdp.eval("window.__cgCy ? window.__cgCy.nodes().length : 0") > 0

        cdp.goto(base + "/#mode=plan&spec=Palette.init")
        cdp.eval("new Promise((r) => setTimeout(r, 500))")
        assert cdp.eval("window.__cgCy ? window.__cgCy.nodes().length : 0") == 0

        cdp.goto(base + "/#mode=path&spec=Palette.init")
        cdp.eval("new Promise((r) => setTimeout(r, 500))")
        path = cdp.eval("document.getElementById('status').innerText")
        assert "path takes" in path and "open in impact" in path

        # combined spec box: picking a suggestion keeps the prefix before the last comma
        cdp.eval("""(() => {
          const mode = document.getElementById('mode')
          mode.value = 'impact'
          mode.dispatchEvent(new Event('change'))
          const spec = document.getElementById('spec')
          spec.value = 'blend, Pal'
          spec.dispatchEvent(new Event('input'))
        })()""")
        cdp.eval("new Promise((r) => setTimeout(r, 400))")
        kept = cdp.eval("""(() => {
          const spec = document.getElementById('spec')
          const opt = document.querySelector('#sugg option')
          if (!opt) return 'no-suggestion'
          spec.value = opt.value
          spec.dispatchEvent(new Event('input'))
          return spec.value
        })()""")
        assert kept.startswith("blend, ") and kept != "blend, Pal" and "no-suggestion" not in kept
    finally:
        cdp.close()
        httpd.shutdown()


def test_app_js_hash_helpers_present():
    src = APP_JS.read_text()
    for frag in ("function collectSpecs", "function setSpecs", "function addStop", "function showError",
                 "pathstops", "Add stop"):
        assert frag in src or frag in INDEX.read_text()
