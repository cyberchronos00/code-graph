"""Tauri channels, helper-forwarded event names, and emit_filter / EventTarget scope (#223)."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cg_code_graph import bridges as B  # noqa: E402
from cg_code_graph.core.store import GraphStore  # noqa: E402
from cg_code_graph.indexer import index_project  # noqa: E402

HAS_TS = (ROOT / "cg_code_graph" / "plugins" / "ts" / "extractor" / "node_modules").exists()
pytestmark = pytest.mark.skipif(not HAS_TS, reason="run `npm ci` in cg_code_graph/plugins/ts/extractor")

PKG = '{"name": "dl", "dependencies": {"@tauri-apps/api": "^2.0.0"}}'
CARGO = '[package]\nname = "dl"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\ntauri = "2"\n'
TSCONFIG = '{"compilerOptions": {"strict": true}, "include": ["src"]}'


def _write(tmp_path, files):
    for rel, body in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)


def _index(tmp_path, files):
    _write(tmp_path, files)
    st = index_project(tmp_path, tmp_path / "n.db", "dl")
    return st, GraphStore(tmp_path / "n.db")


def _eps(g, protocol):
    return {e["namespace"] + (f"#{e['method']}" if e.get("method") else ""): e
            for e in B.bridges(g, protocol=protocol)["endpoints"]}


def _send_attrs(g, endpoint_id):
    rows = g.q("SELECT attrs FROM edges WHERE dst=? AND kind='SENDS_TO' ORDER BY file, line", (endpoint_id,))
    return [json.loads(r["attrs"] or "{}") for r in rows]


CHANNEL_RS = """\
use tauri::ipc::Channel;

#[tauri::command]
fn download(url: String, on_event: Channel<String>) {
    let _ = url;
    on_event.send("started".into()).unwrap();
    on_event.send("finished".into()).unwrap();
}

#[tauri::command]
fn silent(on_event: Channel<String>) {
    let _ = on_event;
}

pub fn run() {
    tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![download, silent])
        .run(tauri::generate_context!())
        .expect("run");
}
"""

CHANNEL_TS = """\
import { invoke, Channel } from '@tauri-apps/api/core'

function onProgress(message: string) { console.log(message) }

export async function start() {
  const onEvent = new Channel<string>()
  onEvent.onmessage = onProgress
  await invoke('download', { url: 'https://example.test', onEvent })
}

export async function unused() {
  await invoke('silent', { onEvent: new Channel() })
}
"""


def test_channel_links_command_send_to_webview_handler(tmp_path):
    st, g = _index(tmp_path, {
        "package.json": PKG, "tsconfig.json": TSCONFIG, "src/main.ts": CHANNEL_TS,
        "src-tauri/Cargo.toml": CARGO, "src-tauri/src/lib.rs": CHANNEL_RS,
    })
    eps = _eps(g, "tauri-channel")
    assert set(eps) == {"download#on_event"}
    ch = eps["download#on_event"]
    assert [s["fn"] for s in ch["senders"]] == ["function:dl::download"]
    assert [s["process"] for s in ch["senders"]] == ["core"]
    assert [r["handler"] for r in ch["receivers"]] == ["function:src/main.ts#onProgress"]
    assert [r["process"] for r in ch["receivers"]] == ["webview"]
    assert not ch["checks"]
    # a Channel argument that never send()s is not an endpoint; a Channel passed to a command with no send is unlinked
    assert "silent#on_event" not in eps
    cmd = {e["namespace"]: e for e in B.bridges(g, protocol="tauri")["endpoints"]}
    assert [s["fn"] for s in cmd["download"]["senders"]] == ["function:src/main.ts#start"]
    assert st["bridges"]["tauri"]["channel_sends"] == 1 and st["bridges"]["tauri"]["channel_receivers"] == 1


def test_channel_constructor_callback_and_snake_case_key(tmp_path):
    ts = """\
import { invoke, Channel } from '@tauri-apps/api/core'

export async function start() {
  await invoke('download', { url: 'x', on_event: new Channel((message: string) => { console.log(message) }) })
}
"""
    _, g = _index(tmp_path, {
        "package.json": PKG, "tsconfig.json": TSCONFIG, "src/main.ts": ts,
        "src-tauri/Cargo.toml": CARGO, "src-tauri/src/lib.rs": CHANNEL_RS,
    })
    ch = _eps(g, "tauri-channel")["download#on_event"]
    assert [s["fn"] for s in ch["senders"]] == ["function:dl::download"]
    assert [r["handler"] for r in ch["receivers"]] == ["function:src/main.ts#start"]
    assert not ch["checks"]


def test_channel_unrelated_send_is_not_linked(tmp_path):
    rs = CHANNEL_RS.replace('on_event.send("started".into()).unwrap();\n    on_event.send("finished".into()).unwrap();',
                            'let other = Channel::<String>::new(|_| Ok(()));\n    other.send("nope".into()).unwrap();')
    ts = """\
import { invoke, Channel } from '@tauri-apps/api/core'
export async function start() {
  const progress = new Channel<string>()
  progress.onmessage = (m) => { console.log(m) }
  await invoke('download', { url: 'x', progress })
}
"""
    _, g = _index(tmp_path, {
        "package.json": PKG, "tsconfig.json": TSCONFIG, "src/main.ts": ts,
        "src-tauri/Cargo.toml": CARGO, "src-tauri/src/lib.rs": rs,
    })
    # download never sends on its Channel argument, and the JS key `progress` is not `on_event`
    assert _eps(g, "tauri-channel") == {}


HELPER_RS = """\
use tauri::{AppHandle, Emitter, Listener};

fn notify(app: &AppHandle, name: &str) {
    app.emit(name, ()).unwrap();
}

fn shout(app: &AppHandle, name: String) {
    notify(app, &name);
}

pub fn run() {
    tauri::Builder::default()
        .setup(|app| {
            let handle = app.handle().clone();
            notify(&handle, "notes-changed");
            notify(&handle, "sync-now");
            let runtime = std::env::var("EVT").unwrap_or_default();
            notify(&handle, &runtime);
            shout(&handle, "too-deep".into());
            app.listen("from-js", |_e| {});
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("run");
}
"""

HELPER_TS = """\
import { emit, listen } from '@tauri-apps/api/event'

const on = (name: string, cb: (e: unknown) => void) => listen(name, cb)
function emitEvent(name: string, payload: unknown) { emit(name, payload) }

function onChanged() {}
function onSync() {}

export async function boot(runtime: string) {
  await on('notes-changed', onChanged)
  await on('sync-now', onSync)
  await on(runtime, onChanged)
  await emitEvent('from-js', 1)
  await emitEvent(runtime, 2)
}
"""


def test_helper_forwarded_literal_names_become_endpoints(tmp_path):
    st, g = _index(tmp_path, {
        "package.json": PKG, "tsconfig.json": TSCONFIG, "src/main.ts": HELPER_TS,
        "src-tauri/Cargo.toml": CARGO, "src-tauri/src/lib.rs": HELPER_RS,
    })
    eps = {e["namespace"]: e for e in B.bridges(g, protocol="tauri-event")["endpoints"]}
    assert set(eps) == {"notes-changed", "sync-now", "from-js"}
    nc = eps["notes-changed"]
    assert [s["fn"] for s in nc["senders"]] == ["function:dl::run"]
    assert [r["handler"] for r in nc["receivers"]] == ["function:src/main.ts#onChanged"]
    assert [r["handler"] for r in eps["sync-now"]["receivers"]] == ["function:src/main.ts#onSync"]
    fj = eps["from-js"]
    assert [s["fn"] for s in fj["senders"]] == ["function:src/main.ts#boot"]
    assert [r["handler"] for r in fj["receivers"]] == ["function:dl::run"]
    # helper internals and non-literal call sites are not endpoints
    assert "name" not in eps and "runtime" not in eps and "too-deep" not in eps
    dyn = st["bridges"]["tauri"]["event_dynamic_names"]
    assert dyn["send"] >= 1 and dyn["recv"] >= 1
    # remaining dynamic call sites keep the exemption: no false no_sender / no_receiver on the literals
    assert not nc["checks"] and not fj["checks"]


def test_helper_in_another_file_expands_literal_call_sites(tmp_path):
    rs = """\
use tauri::{AppHandle, Emitter};

pub fn notify(app: &AppHandle, name: &str) {
    app.emit(name, ()).unwrap();
}
"""
    main = """\
use tauri::Listener;
mod events;

pub fn run() {
    tauri::Builder::default()
        .setup(|app| {
            events::notify(app.handle(), "ready");
            app.listen("ack", |_e| {});
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("run");
}
"""
    ts = """\
import { emit, listen } from '@tauri-apps/api/event'
export async function boot() {
  await listen('ready', () => {})
  await emit('ack')
}
"""
    _, g = _index(tmp_path, {
        "package.json": PKG, "tsconfig.json": TSCONFIG, "src/main.ts": ts,
        "src-tauri/Cargo.toml": CARGO, "src-tauri/src/lib.rs": main,
        "src-tauri/src/events.rs": rs,
    })
    eps = {e["namespace"]: e for e in B.bridges(g, protocol="tauri-event")["endpoints"]}
    assert set(eps) == {"ready", "ack"}
    assert [s["fn"] for s in eps["ready"]["senders"]] == ["function:dl::run"]
    assert [r["handler"] for r in eps["ready"]["receivers"]]


def test_helper_literal_only_does_not_mark_dynamic_names(tmp_path):
    rs = """\
use tauri::{AppHandle, Emitter, Listener};

fn notify(app: &AppHandle, name: &str) {
    app.emit(name, ()).unwrap();
}

pub fn run() {
    tauri::Builder::default()
        .setup(|app| {
            notify(app.handle(), "ready");
            app.listen("ack", |_e| {});
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("run");
}
"""
    ts = """\
import { emit, listen } from '@tauri-apps/api/event'
const on = (name: string, cb: () => void) => listen(name, cb)
function onReady() {}
export async function boot() {
  await on('ready', onReady)
  await emit('ack')
}
"""
    st, g = _index(tmp_path, {
        "package.json": PKG, "tsconfig.json": TSCONFIG, "src/main.ts": ts,
        "src-tauri/Cargo.toml": CARGO, "src-tauri/src/lib.rs": rs,
    })
    eps = {e["namespace"]: e for e in B.bridges(g, protocol="tauri-event")["endpoints"]}
    assert set(eps) == {"ready", "ack"}
    assert [s["fn"] for s in eps["ready"]["senders"]] == ["function:dl::run"]
    assert [r["handler"] for r in eps["ready"]["receivers"]] == ["function:src/main.ts#onReady"]
    assert "event_dynamic_names" not in st["bridges"]["tauri"]
    ready = g.q("SELECT attrs FROM nodes WHERE id=?", ("endpoint:tauri-event:ready",))[0]
    assert "dynamic_names" not in json.loads(ready["attrs"] or "{}")


FILTER_RS = """\
use tauri::{Emitter, EventTarget, Listener};

pub fn run() {
    tauri::Builder::default()
        .setup(|app| {
            app.emit_to(EventTarget::Any, "to-any", 1).unwrap();
            app.emit_to(EventTarget::App, "to-app", 1).unwrap();
            app.emit_to(EventTarget::Webview { label: "main".into() }, "to-webview", 1).unwrap();
            app.emit_to(EventTarget::WebviewWindow { label: "main".into() }, "to-webview-window", 1).unwrap();
            app.emit_to(EventTarget::Window { label: "main".into() }, "to-window", 1).unwrap();
            app.emit_to(EventTarget::any(), "to-any-ctor", 1).unwrap();
            app.emit_to("login", "to-label", 1).unwrap();
            app.emit_filter("open-file", "/tmp/a", |target| match target {
                EventTarget::WebviewWindow { label } => label == "main" || label == "file-viewer",
                _ => false,
            }).unwrap();
            app.listen("to-any", |_e| {});
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("run");
}
"""

FILTER_TS = """\
import { listen } from '@tauri-apps/api/event'
export async function boot() {
  await listen('to-any', () => {})
  await listen('to-app', () => {})
  await listen('to-webview', () => {})
  await listen('to-webview-window', () => {})
  await listen('to-window', () => {})
  await listen('to-any-ctor', () => {})
  await listen('to-label', () => {})
  await listen('open-file', () => {})
}
"""


def test_emit_filter_and_event_target_keep_the_link_and_record_scope(tmp_path):
    _, g = _index(tmp_path, {
        "package.json": PKG, "tsconfig.json": TSCONFIG, "src/main.ts": FILTER_TS,
        "src-tauri/Cargo.toml": CARGO, "src-tauri/src/lib.rs": FILTER_RS,
    })
    eps = {e["namespace"]: e for e in B.bridges(g, protocol="tauri-event")["endpoints"]}
    assert set(eps) == {"to-any", "to-app", "to-webview", "to-webview-window", "to-window",
                        "to-any-ctor", "to-label", "open-file"}
    for name in eps:
        assert eps[name]["senders"] and eps[name]["receivers"] and not eps[name]["checks"]
    want = {
        "to-any": {"kind": "Any"},
        "to-app": {"kind": "App"},
        "to-webview": {"kind": "Webview", "label": "main"},
        "to-webview-window": {"kind": "WebviewWindow", "label": "main"},
        "to-window": {"kind": "Window", "label": "main"},
        "to-any-ctor": {"kind": "Any"},
        "to-label": {"kind": "label", "label": "login"},
        "open-file": {"kind": "filter"},
    }
    for name, target in want.items():
        attrs = _send_attrs(g, f"endpoint:tauri-event:{name}")
        assert attrs and attrs[0].get("target") == target, (name, attrs)
