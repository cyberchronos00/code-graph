"""Platforms part 3 leftovers (#111): plain KMP `jvm()` as a target, and per-target exact-build config
(C compile databases / SCIP, Swift index stores per SDK, Kotlin SCIP per KMP target)."""
import json
import shutil
import sqlite3
import sys
from pathlib import Path

import pytest

from native_util import ROOT, TS_SKIP, have_tree_sitter, index

sys.path.insert(0, str(ROOT))
from cg_code_graph.config import ConfigError, parse  # noqa: E402
from cg_code_graph.indexer import index_project  # noqa: E402
from cg_code_graph.plugins.cfamily.plugin import target_compdbs  # noqa: E402
from cg_code_graph.core.plugin import Project  # noqa: E402

needs_c = pytest.mark.skipif(not have_tree_sitter(), reason=TS_SKIP)
KT_FIX = ROOT / "tests" / "kotlin_exact_fixture"
KT_SCIP = KT_FIX / "index.scip"


def write(root: Path, files: dict) -> Path:
    for rel, body in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body if isinstance(body, str) else json.dumps(body))
    return root


def attrs(db, nid):
    con = sqlite3.connect(str(db))
    try:
        r = con.execute("select attrs from nodes where id=?", (nid,)).fetchone()
    finally:
        con.close()
    assert r, nid
    return json.loads(r[0] or "{}")


def test_config_jvm_and_per_target_exact_keys():
    cfg = parse({"platforms": {
        "jvm": "desktop",
        "compile_commands": {"linux": "build-linux/compile_commands.json"},
        "swift_index_stores": {"ios": "idx/ios", "macos": "idx/macos"},
        "kotlin_scip": {"android": "idx/android.scip", "jvm": "idx/jvm.scip"},
        "c_scip": {"linux": "idx/linux.scip"},
    }})
    pc = cfg["platforms"]
    assert pc["jvm"] == "desktop"
    assert pc["kotlin_scip"]["android"] == "idx/android.scip"
    assert pc["swift_index_stores"]["ios"] == "idx/ios"
    with pytest.raises(ConfigError, match="platforms.jvm"):
        parse({"platforms": {"jvm": "server"}})


def test_jvm_main_tagged_as_jvm_target(tmp_path):
    pytest.importorskip("tree_sitter_kotlin")
    write(tmp_path, {
        "settings.gradle.kts": 'rootProject.name = "tb"\ninclude(":shared")\n',
        "shared/build.gradle.kts": 'plugins { kotlin("multiplatform") }\nkotlin {\n    androidTarget()\n    jvm()\n}\n',
        "shared/src/commonMain/kotlin/tb/Log.kt": "package tb\nfun log() {}\n",
        "shared/src/androidMain/kotlin/tb/Log.android.kt": "package tb\nfun androidLog() { log() }\n",
        "shared/src/jvmMain/kotlin/tb/Log.jvm.kt": "package tb\nfun desktopLog() { log() }\n",
    })
    st = index_project(tmp_path, tmp_path / "g.db", "jvm")
    assert "jvm" in st["platforms"]["targets"] and "android" in st["platforms"]["targets"]
    assert attrs(tmp_path / "g.db", "function:tb.desktopLog")["platforms"] == ["jvm"]
    assert attrs(tmp_path / "g.db", "function:tb.androidLog")["platforms"] == ["android"]


def test_jvm_desktop_override_tags_jvm_main_as_desktop(tmp_path):
    pytest.importorskip("tree_sitter_kotlin")
    write(tmp_path, {
        ".cg.yaml": "platforms:\n  jvm: desktop\n",
        "settings.gradle.kts": 'rootProject.name = "tb"\ninclude(":shared")\n',
        "shared/build.gradle.kts": 'plugins { kotlin("multiplatform") }\nkotlin {\n    jvm()\n    iosArm64()\n}\n',
        "shared/src/jvmMain/kotlin/tb/Desk.kt": "package tb\nfun desk() {}\n",
        "shared/src/iosMain/kotlin/tb/Phone.kt": "package tb\nfun phone() {}\n",
    })
    st = index_project(tmp_path, tmp_path / "g.db", "desk")
    assert st["platforms"]["targets"] == ["windows", "linux", "macos", "ios"]
    assert attrs(tmp_path / "g.db", "function:tb.desk")["platforms"] == ["windows", "linux", "macos"]


def test_kotlin_scip_per_kmp_target(tmp_path, monkeypatch):
    pytest.importorskip("tree_sitter_kotlin")
    monkeypatch.delenv("CG_KOTLIN_SCIP_FILE", raising=False)
    monkeypatch.delenv("CG_JAVA_SCIP_FILE", raising=False)
    root = tmp_path / "kt"
    shutil.copytree(KT_FIX, root, ignore=shutil.ignore_patterns("index.scip"))
    (root / "android.scip").write_bytes(KT_SCIP.read_bytes())
    (root / "jvm.scip").write_bytes(KT_SCIP.read_bytes())
    (root / ".cg.yaml").write_text("platforms:\n  kotlin_scip:\n    android: android.scip\n    jvm: jvm.scip\n")
    st = index_project(root, tmp_path / "g.db", "kmp-scip")
    k = st["plugins"]["kotlin"]
    assert k["mode"] == "scip"
    assert k["scip"]["source"] == "platforms.kotlin_scip"
    assert {x["target"] for x in k["scip"]["per_target"]} == {"android", "jvm"}
    con = sqlite3.connect(tmp_path / "g.db")
    try:
        conf = con.execute("select confidence from edges where src=? and dst=? and kind='CALLS'",
                           ("function:demo.build", "method:demo.Registry.add")).fetchone()
        row = con.execute("select attrs from edges where src=? and dst=? and kind='CALLS'",
                          ("function:demo.build", "method:demo.Registry.add")).fetchone()
    finally:
        con.close()
    assert conf and conf[0] == "exact"
    a = json.loads(row[0] or "{}")
    # both target indexes produced the same edge
    assert set(a.get("exact_targets") or [a.get("exact_target")]) == {"android", "jvm"}


@needs_c
def test_c_per_target_compile_commands_macros_and_membership(tmp_path):
    root = tmp_path.resolve()
    write(tmp_path, {
        "build-linux/compile_commands.json": [{
            "directory": str(root), "file": "src/ticks.c",
            "command": "cc -DHAVE_TICKS=1 -c src/ticks.c"}],
        "build-win/compile_commands.json": [{
            "directory": str(root), "file": "src/win.c",
            "command": "cl -c src/win.c"}],
        ".cg.yaml": "platforms:\n  compile_commands:\n    linux: build-linux/compile_commands.json\n"
                    "    windows: build-win/compile_commands.json\n",
        "src/ticks.c": "#if HAVE_TICKS\nint db_on(void) { return 1; }\n#else\nint db_off(void) { return helper(); }\n#endif\n"
                       "int helper(void) { return 0; }\n",
        "src/win.c": "int win_only(void) { return 1; }\n",
    })
    db, st = index(tmp_path, CG_C_SCIP="0")
    plug = st["plugins"]["c_cpp"]
    assert plug["compile_databases"]["linux"].endswith("build-linux/compile_commands.json")
    dead = {(r["file"], tuple(r["lines"])) for r in (st.get("platforms") or {}).get("divergence", {}).get("dead_branch") or []}
    assert ("src/ticks.c", (3, 4)) in dead
    a = attrs(db, "function:win_only")
    assert "windows" in a["platforms"] and "linux" not in a["platforms"]
    assert a["platform_expr"] == "compile_commands (windows)"
    proj = Project(root=tmp_path, name="t")
    proj.options["config"] = {"platforms": {"compile_commands": {
        "linux": "build-linux/compile_commands.json", "windows": "build-win/compile_commands.json"}}}
    assert {t for t, _ in target_compdbs(tmp_path, proj)} == {"linux", "windows"}


@needs_c
def test_c_scip_per_target_missing_index_stays_heuristic(tmp_path):
    write(tmp_path, {
        ".cg.yaml": "platforms:\n  c_scip:\n    linux: missing-linux.scip\n",
        "src/a.c": "int helper(void) { return 0; }\nint run(void) { return helper(); }\n",
    })
    db, st = index(tmp_path, CG_C_SCIP="1")
    assert st["plugins"]["c_cpp"]["mode"] == "heuristic"
    assert st["plugins"]["c_cpp"]["scip"]["per_target"][0]["target"] == "linux"


def test_swift_index_stores_missing_keeps_heuristic(tmp_path):
    pytest.importorskip("tree_sitter_swift")
    write(tmp_path, {
        ".cg.yaml": "platforms:\n  swift_index_stores:\n    ios: idx/ios\n    macos: idx/macos\n",
        "Package.swift": '// swift-tools-version:5.9\nimport PackageDescription\n'
                         'let package = Package(name: "s", targets: [.target(name: "s")])\n',
        "Sources/s/Lib.swift": "public func greet() -> String { helper() }\nfunc helper() -> String { \"hi\" }\n",
    })
    st = index_project(tmp_path, tmp_path / "g.db", "swift-sdk")
    sw = st["plugins"]["swift"]
    assert sw["mode"] == "heuristic"
    assert {x["target"] for x in sw["index"]["per_target"]} == {"ios", "macos"}
