"""Dart isolates (#38 part 3, #154) over tests/isolate_fixture: Isolate.spawn / run / spawnUri and compute to the entry
function, the entry's SendPort.send / Isolate.exit back to the spawner's port listener (`<entry>:out`), and the parent
sending on the SendPort the entry returned (`<entry>:in`)."""
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cg_code_graph.indexer import index_project  # noqa: E402

FX = ROOT / "tests" / "isolate_fixture"
W = "lib/worker.dart"


def _require_dart() -> None:
    from cg_code_graph.plugins.dart.plugin import find_dart
    dart = find_dart()
    if not dart:
        pytest.skip("dart SDK not found")
    try:
        r = subprocess.run([dart, "--version"], capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired) as ex:
        pytest.skip(f"dart SDK unusable: {ex}")
    if r.returncode != 0:
        pytest.skip("dart SDK unusable: " + (r.stderr or r.stdout or "exit")[:200])


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    _require_dart()
    d = tmp_path_factory.mktemp("iso") / "i.db"
    st = index_project(FX, d, "isolates")
    con = sqlite3.connect(d)
    e = {}
    for k, s, t, ln, a in con.execute("select kind, src, dst, line, attrs from edges where kind in ('SENDS_TO', 'RECEIVED_BY')"):
        e[(k, s, t)] = (ln, json.loads(a or "{}"))
    return e, st


def test_spawns(db):
    e = db[0]
    ep = f"endpoint:isolate:{W}#HashWorker._entry"                    # a static method of the spawning class
    assert e[("SENDS_TO", f"method:{W}#HashWorker.start", ep)][1]["how"] == "Isolate.spawn"
    assert ("RECEIVED_BY", ep, f"method:{W}#HashWorker._entry") in e
    assert e[("SENDS_TO", f"function:{W}#parseInBackground", f"endpoint:isolate:{W}#parseAll")][1]["how"] == "compute"
    assert e[("SENDS_TO", f"function:{W}#sumInBackground", f"endpoint:isolate:{W}#sumAll")][1]["how"] == "Isolate.run"
    assert ("RECEIVED_BY", f"endpoint:isolate:{W}#sumAll", f"function:{W}#sumAll") in e      # () => sumAll(xs)
    tool = "endpoint:isolate:bin/tool.dart#main"
    assert e[("SENDS_TO", "function:lib/launcher.dart#launchTool", tool)][1]["how"] == "Isolate.spawnUri"
    assert ("RECEIVED_BY", tool, "function:bin/tool.dart#main") in e


def test_replies(db):
    e = db[0]
    out = f"endpoint:isolate:{W}#HashWorker._entry:out"
    assert ("SENDS_TO", f"method:{W}#HashWorker._entry", out) in e
    assert e[("RECEIVED_BY", out, f"method:{W}#HashWorker._onMessage")][1]["how"] == "ReceivePort.listen"
    heavy = f"endpoint:isolate:{W}#heavyTask:out"
    assert e[("SENDS_TO", f"function:{W}#heavyTask", heavy)][1]["how"] == "Isolate.exit"
    assert e[("RECEIVED_BY", heavy, f"method:{W}#HashWorker.startRaw")][1]["how"] == "RawReceivePort.handler"
    assert ("SENDS_TO", "function:bin/tool.dart#main", "endpoint:isolate:bin/tool.dart#main:out") in e
    assert e[("RECEIVED_BY", "endpoint:isolate:bin/tool.dart#main:out", "function:lib/launcher.dart#launchTool")][1]["how"] \
        == "await for"


def test_stream_queue_and_tests(db):
    e = db[0]
    out = "endpoint:isolate:lib/launcher.dart#replyService:out"
    assert ("SENDS_TO", "function:lib/launcher.dart#replyService", out) in e
    assert e[("RECEIVED_BY", out, "function:lib/launcher.dart#pullReplies")][1]["how"] == "StreamQueue(port)"
    assert not any("_square" in k[1] + k[2] for k in e)                  # a test's own compute(..)


def test_inbox(db):
    e = db[0]
    inn = "endpoint:isolate:lib/inbox.dart#inboxEntry:in"
    assert ("SENDS_TO", "function:lib/inbox.dart#startInbox", inn) in e
    assert e[("RECEIVED_BY", inn, "function:lib/inbox.dart#onJob")][1]["how"] == "ReceivePort.listen"
    assert ("SENDS_TO", "function:lib/inbox.dart#startInboxQueue", inn) in e
    assert ("SENDS_TO", "function:lib/inbox.dart#firstWithoutSend", inn) not in e
    assert not any(k[1] == "function:lib/inbox.dart#unrelatedSend" and k[2] == inn for k in e)


def test_stats(db):
    st = db[1]["dart_isolates"]
    assert st["spawns"] >= 6 and st["entries"] >= 6 and st["entry_sends"] >= 4 and st["port_listeners"] >= 4
    assert st["test_isolates"] == 1
    assert st["inbox_sends"] == 2 and st["inbox_listeners"] >= 1
