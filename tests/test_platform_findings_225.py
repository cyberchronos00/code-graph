"""Platform findings part 2 (#225): HOC-wrapped TS components, finer Swift `#available` regions, explicit
platform-file imports, C heuristic macros, BSD-only files, and build-vs-`#if` dead branches."""
import json
import sqlite3
import sys
from pathlib import Path

import pytest

from native_util import ROOT, TS_SKIP, have_tree_sitter, index

sys.path.insert(0, str(ROOT))
from cg_code_graph.indexer import index_project  # noqa: E402

needs_c = pytest.mark.skipif(not have_tree_sitter(), reason=TS_SKIP)


def write(root: Path, files: dict) -> Path:
    for rel, body in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body if isinstance(body, str) else json.dumps(body))
    return root


def rows(db, sql, *args):
    c = sqlite3.connect(str(db))
    try:
        return c.execute(sql, args).fetchall()
    finally:
        c.close()


def attrs(db, nid):
    r = rows(db, "select attrs from nodes where id=?", nid)
    assert r, nid
    return json.loads(r[0][0] or "{}")


def findings(db):
    c = sqlite3.connect(str(db))
    try:
        st = json.loads(c.execute("select value from meta where key='stats'").fetchone()[0])
    finally:
        c.close()
    return (st.get("platforms") or {}).get("divergence") or {}


RN = {
    "package.json": '{"name": "hoc", "dependencies": {"react": "18.2.0", "react-native": "0.74.0", "react-native-web": "~0.19.10"}}',
    "app.json": '{"expo": {"name": "hoc", "platforms": ["ios", "android", "web"]}}',
    "tsconfig.json": '{"compilerOptions": {"jsx": "react-jsx", "strict": true, "module": "esnext", "moduleResolution": "bundler"}, "include": ["src"]}',
}


# ------------------------------------------------------------------ 1. HOC-wrapped TS components
def test_hoc_wrapped_platform_components_are_variant_definitions(tmp_path):
    db, _ = index(write(tmp_path, {**RN,
        "src/Button.ios.tsx": 'import { memo } from "react";\nfunction Button() { return null }\nexport default memo(Button)\n',
        "src/Button.android.tsx": 'import { forwardRef } from "react";\nfunction Button() { return null }\nexport default forwardRef(Button)\n',
        "src/Button.web.tsx": 'import React from "react";\nfunction Button() { return null }\nexport default React.memo(Button)\n',
        "src/Chip.ios.tsx": 'import React from "react";\nconst Impl = () => null;\nexport const Chip = React.memo(Impl)\n',
        "src/Chip.android.tsx": "export function Chip() { return null }\n",
        "src/Chip.web.tsx": 'import { memo, forwardRef } from "react";\nfunction Impl() { return null }\nexport const Chip = memo(forwardRef(Impl))\n',
        "src/App.tsx": 'import Button from "./Button";\nimport { Chip } from "./Chip";\nexport default function App() { Button(); Chip(); return null }\n',
    }))
    assert attrs(db, "function:src/Button.ios.tsx#Button")["exported"] is True
    assert attrs(db, "function:src/Button.ios.tsx#Button")["wrapped_by"] == "memo"
    assert attrs(db, "function:src/Button.android.tsx#Button")["wrapped_by"] == "forwardRef"
    assert attrs(db, "function:src/Button.web.tsx#Button")["wrapped_by"] == "React.memo"
    assert attrs(db, "function:src/Chip.ios.tsx#Chip")["exported"] is True
    assert attrs(db, "function:src/Chip.web.tsx#Chip")["wrapped_by"] == "memo"
    d = findings(db)
    assert d["api_surface"] == [], d["api_surface"]
    assert d["missing_callee"] == [], d["missing_callee"]


def test_plain_variable_export_is_not_treated_as_a_component(tmp_path):
    db, _ = index(write(tmp_path, {**RN,
        "src/Button.ios.tsx": "export default function Button() { return null }\n",
        "src/Button.android.tsx": "const Button = { os: 'android' };\nexport default Button\n",
        "src/App.tsx": 'import Button from "./Button";\nexport default function App() { return Button() }\n',
    }))
    ids = {r[0] for r in rows(db, "select id from nodes")}
    assert "function:src/Button.android.tsx#Button" not in ids
    d = findings(db)
    assert any(x["to"] == "function:src/Button.ios.tsx#Button" and "android" in x["missing_on"]
               for x in d["missing_callee"])


# ------------------------------------------------------------------ 2. finer Swift #available regions
AVAIL = """\
func newAPI() {}
func oldAPI() {}
func f() {
    let x = if #available(iOS 99, *) { newAPI() } else { oldAPI() }
    let y = #available(iOS 98, *) ? newAPI() : oldAPI()
    while #available(iOS 97, *) { newAPI(); break }
    let z = #unavailable(iOS 96, *) ? oldAPI() : newAPI()
    oldAPI()
}
"""


def test_swift_available_ternary_while_and_if_expression(tmp_path):
    pytest.importorskip("tree_sitter_swift")
    db, _ = index(write(tmp_path, {
        "Package.swift": 'let package = Package(name: "App", platforms: [.iOS(.v15)], targets: [.target(name: "App")])\n',
        "Sources/App/A.swift": AVAIL,
    }))
    got = {(s, d, l): json.loads(a or "{}").get("available") for s, d, l, a in
           rows(db, "select src, dst, line, attrs from edges where kind='CALLS'")}
    assert got[("function:f", "function:newAPI", 4)] == {"iOS": "99"}
    assert got[("function:f", "function:oldAPI", 4)] is None
    assert got[("function:f", "function:newAPI", 5)] == {"iOS": "98"}
    assert got[("function:f", "function:oldAPI", 5)] is None
    assert got[("function:f", "function:newAPI", 6)] == {"iOS": "97"}
    assert got[("function:f", "function:oldAPI", 7)] is None          # `#unavailable ? oldAPI()`
    assert got[("function:f", "function:newAPI", 7)] == {"iOS": "96"}
    assert got[("function:f", "function:oldAPI", 8)] is None          # after the guarded forms


def test_swift_unguarded_call_has_no_available_attr(tmp_path):
    pytest.importorskip("tree_sitter_swift")
    db, _ = index(write(tmp_path, {
        "Package.swift": 'let package = Package(name: "App", platforms: [.iOS(.v15)], targets: [.target(name: "App")])\n',
        "Sources/App/A.swift": "func newAPI() {}\nfunc f() { newAPI() }\n",
    }))
    a = json.loads(rows(db, "select attrs from edges where kind='CALLS'")[0][0] or "{}")
    assert "available" not in a


# ------------------------------------------------------------------ 3. explicit platform-file imports
def test_explicit_platform_import_is_tagged_and_not_a_group_use(tmp_path):
    db, _ = index(write(tmp_path, {**RN,
        "src/x/Cam.ios.ts": "export function snap(): string { return 'ios'; }\n",
        "src/x/Cam.android.ts": "export function snap(): string { return 'android'; }\n",
        "src/x/Cam.web.ts": "export function snap(): string { return 'web'; }\n",
        "src/useCam.ts": "import { snap } from './x/Cam.ios';\nexport function iosOnlyDebug() { return snap(); }\n",
        "src/index.ios.ts": "export function boot() { return 1 }\n",
        "src/index.android.ts": "export function boot() { return 2 }\n",
        "src/index.web.ts": "export function boot() { return 3 }\n",
        "src/release.web.test.ts": "import { boot } from './index.web';\ntest('x', () => { boot(); });\n",
    }))
    imp = json.loads(rows(db, "select attrs from edges where kind='IMPORTS' and src='module:src/useCam.ts'")[0][0] or "{}")
    assert imp["platforms"] == ["ios"] and imp["platform_expr"] == "explicit import .ios"
    call = json.loads(rows(db, "select attrs from edges where kind='CALLS' and src like '%iosOnlyDebug%'")[0][0] or "{}")
    assert call["platforms"] == ["ios"]
    d = findings(db)
    assert d["missing_callee"] == [], d["missing_callee"]
    cam = next(v for v in d["variants"] if v["name"] == "src/x/Cam")
    assert cam["used_at"] == []          # the explicit import is not a use of the unsuffixed group
    boot = next(v for v in d["variants"] if v["name"] == "src/index")
    assert boot["used_at"] == []         # a test import of `./index.web` stays off the group's used_at
    assert not d.get("missing_callee_tests")


def test_unsuffixed_import_still_counts_as_a_group_use(tmp_path):
    db, _ = index(write(tmp_path, {**RN,
        "src/x/Cam.ios.ts": "export function snap(): string { return 'ios'; }\n",
        "src/x/Cam.android.ts": "export function snap(): string { return 'android'; }\n",
        "src/x/Cam.web.ts": "export function snap(): string { return 'web'; }\n",
        "src/useCam.ts": "import { snap } from './x/Cam';\nexport function snapNow() { return snap(); }\n",
    }))
    d = findings(db)
    cam = next(v for v in d["variants"] if v["name"] == "src/x/Cam")
    assert cam["used_at"] == ["src/useCam.ts:1"]
    assert d["missing_callee"] == []


# ------------------------------------------------------------------ 4. C heuristic macros
@needs_c
def test_c_macros_from_compile_commands_cmake_headers_and_local_define(tmp_path):
    write(tmp_path, {
        "compile_commands.json": [{
            "directory": str(tmp_path.resolve()), "file": "src/from_db.c",
            "command": "cc -DHAVE_TICKS=1 -c src/from_db.c"}],
        "src/from_db.c": "#if HAVE_TICKS\nint db_on(void) { return 1; }\n#else\nint db_off(void) { return helper(); }\n#endif\nint helper(void) { return 0; }\n",
        "CMakeLists.txt": "add_definitions(-DFROM_CMAKE=1)\nadd_library(t src/from_db.c src/from_cmake.c src/from_tgt.c)\n"
                          "target_compile_definitions(t PRIVATE FROM_TGT=0)\n",
        "src/from_cmake.c": "#if FROM_CMAKE\nint cmake_on(void) { return 1; }\n#else\nint cmake_off(void) { return helper(); }\n#endif\n",
        "src/from_tgt.c": "#if FROM_TGT\nint tgt_on(void) { return helper(); }\n#endif\nint live(void) { return helper(); }\n",
        "src/flags.h": "#define HEADER_FLAG 1\n",
        "src/from_hdr.c": '#include "flags.h"\n#if HEADER_FLAG\nint hdr_on(void) { return 1; }\n#else\nint hdr_off(void) { return helper(); }\n#endif\n',
        "src/from_local.c": "#define LOCAL_ON 1\n#if LOCAL_ON\nint loc_on(void) { return 1; }\n#else\nint loc_off(void) { return helper(); }\n#endif\n",
    })
    db, st = index(tmp_path, CG_C_SCIP="0")
    dead = {(r["file"], tuple(r["lines"])) for r in (st.get("platforms") or {}).get("divergence", {}).get("dead_branch") or []}
    assert ("src/from_db.c", (3, 4)) in dead
    assert ("src/from_cmake.c", (3, 4)) in dead
    assert ("src/from_hdr.c", (4, 5)) in dead
    assert ("src/from_local.c", (4, 5)) in dead
    assert any(f == "src/from_tgt.c" for f, _ in dead)
    calls = {(s, d) for s, d in rows(db, "select src, dst from edges where kind='CALLS'")}
    assert ("function:db_off", "function:helper") not in calls
    assert ("function:live", "function:helper") in calls


@needs_c
def test_unknown_c_macro_keeps_both_branches_live(tmp_path):
    db, st = index(write(tmp_path, {
        "src/a.c": "#if HAVE_TICKS\nint on(void) { return helper(); }\n#else\nint off(void) { return helper(); }\n#endif\nint helper(void) { return 0; }\n",
    }), CG_C_SCIP="0")
    calls = {(s, d) for s, d in rows(db, "select src, dst from edges where kind='CALLS'")}
    assert ("function:on", "function:helper") in calls
    assert ("function:off", "function:helper") in calls
    assert not ((st.get("platforms") or {}).get("divergence") or {}).get("dead_branch")


@needs_c
def test_macro_hidden_function_head_is_recovered(tmp_path):
    db, _ = index(write(tmp_path, {
        "src/a.c": "#define BEGIN {\n#define END }\nint ugly(void)\nBEGIN\n  return helper();\nEND\nint after(void) { return helper(); }\nint helper(void) { return 1; }\n",
    }), CG_C_SCIP="0")
    ids = {r[0] for r in rows(db, "select id from nodes where kind='function'")}
    assert "function:ugly" in ids and "function:after" in ids
    assert ("function:ugly", "function:helper") in {(s, d) for s, d in rows(db, "select src, dst from edges where kind='CALLS'")}
    assert attrs(db, "function:ugly").get("recovered") == "head"


@needs_c
def test_prototype_is_not_recovered_as_a_definition(tmp_path):
    db, _ = index(write(tmp_path, {
        "src/a.c": "int ugly(void);\nint after(void) { return 1; }\n",
    }), CG_C_SCIP="0")
    ids = {r[0] for r in rows(db, "select id from nodes where kind='function'")}
    assert "function:ugly" not in ids
    assert "function:after" in ids


# ------------------------------------------------------------------ 5. BSD-only files
@needs_c
def test_bsd_guarded_call_is_not_missing_on_linux_or_android(tmp_path):
    db, st = index(write(tmp_path, {
        "CMakeLists.txt": """\
set(srcs src/random.c)
if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
  list(APPEND srcs src/unix/linux.c)
endif()
if(CMAKE_SYSTEM_NAME MATCHES "NetBSD")
  list(APPEND srcs src/unix/netbsd.c)
endif()
add_library(uv ${srcs})
""",
        "src/random.c": """\
int uv__random_sysctl(void);
int uv_random(void) {
#if defined(__NetBSD__)
  return uv__random_sysctl();
#else
  return 0;
#endif
}
""",
        "src/unix/linux.c": "int uv__random_sysctl(void) { return 1; }\n",
        "src/unix/netbsd.c": "int uv__random_sysctl(void) { return 2; }\n",
        ".cg.yaml": "platforms:\n  targets: [linux, android, macos]\n",
    }), CG_C_SCIP="0")
    d = st["platforms"]["divergence"]
    assert d["missing_callee"] == [], d["missing_callee"]
    v = next(x for x in d["variants"] if x["name"] == "uv__random_sysctl")
    assert v["missing"] == []
    assert v["used_at"] and v["used_at"][0]["platforms"] == []
    net = attrs(db, "function:src/unix/netbsd.c#uv__random_sysctl")
    assert net["platforms"] == []


@needs_c
def test_linux_only_callee_without_a_bsd_guard_is_still_missing_on_macos(tmp_path):
    db, st = index(write(tmp_path, {
        "CMakeLists.txt": """\
if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
  add_library(uv src/unix/linux.c src/random.c)
else()
  add_library(uv src/random.c)
endif()
""",
        "src/random.c": "int linux_ticks(void);\nint uv_random(void) { return linux_ticks(); }\n",
        "src/unix/linux.c": "int linux_ticks(void) { return 1; }\n",
        ".cg.yaml": "platforms:\n  targets: [linux, macos]\n",
    }), CG_C_SCIP="0")
    miss = st["platforms"]["divergence"]["missing_callee"]
    assert any(x["to"].endswith("linux_ticks") and "macos" in x["missing_on"] for x in miss), miss


# ------------------------------------------------------------------ 6. build-vs-#if dead branches
@needs_c
def test_cmake_linux_file_with_win32_block_is_a_dead_branch(tmp_path):
    db, st = index(write(tmp_path, {
        "CMakeLists.txt": 'if(CMAKE_SYSTEM_NAME STREQUAL "Linux")\n  add_library(t src/linux.c)\nendif()\n',
        "src/linux.c": "#ifdef _WIN32\nint win_only(void) { return helper(); }\n#endif\nint helper(void) { return 1; }\n",
    }), CG_C_SCIP="0")
    regions = st["platforms"]["divergence"]["dead_branch"]
    assert regions and regions[0]["file"] == "src/linux.c"
    assert ("function:win_only", "function:helper") not in {(s, d) for s, d in rows(db, "select src, dst from edges where kind='CALLS'")}


@needs_c
def test_compile_database_define_contradicting_if_is_a_dead_branch(tmp_path):
    write(tmp_path, {
        "src/a.c": "#if FOO\nint gone(void) { return helper(); }\n#endif\nint helper(void) { return 1; }\nint live(void) { return helper(); }\n",
        "compile_commands.json": [{
            "directory": str(tmp_path.resolve()), "file": "src/a.c",
            "command": "cc -DFOO=0 -c src/a.c"}],
    })
    db, st = index(tmp_path, CG_C_SCIP="0")
    regions = st["platforms"]["divergence"]["dead_branch"]
    assert any(r["file"] == "src/a.c" and "function:gone" in r["symbols"] for r in regions)
    assert attrs(db, "function:gone")["dead_branch"] is True
    calls = {(s, d) for s, d in rows(db, "select src, dst from edges where kind='CALLS'")}
    assert ("function:gone", "function:helper") not in calls
    assert ("function:live", "function:helper") in calls


@needs_c
def test_win32_block_in_a_file_built_everywhere_is_not_dead(tmp_path):
    db, st = index(write(tmp_path, {
        "src/a.c": "#ifdef _WIN32\nint win_only(void) { return helper(); }\n#endif\nint helper(void) { return 1; }\n",
    }), CG_C_SCIP="0")
    assert not st["platforms"]["divergence"]["dead_branch"]
    assert ("function:win_only", "function:helper") in {(s, d) for s, d in rows(db, "select src, dst from edges where kind='CALLS'")}
