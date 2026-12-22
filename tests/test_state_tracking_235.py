"""#235 leftovers: Kotlin string-template reads, extension-receiver fields, a second branch on one line,
Swift `@AppStorage` / `@SceneStorage` key links, and `SHARES_STORAGE` in readers / writers / roundtrip / impact.

Fixtures are invented. `SHARES_STORAGE` links the same wrapper and key across types; AppStorage and SceneStorage
of one string stay apart.
"""
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cg_code_graph.indexer import index_project  # noqa: E402
from cg_code_graph.plugins.swift.plugin import storage_key  # noqa: E402

KT = """\
package app

class Cart(val items: List<Int>, var total: Int, var count: Int) {
    fun label() = "$count of $total"
    fun expr() = "${items.size} / ${cart.total}"
    fun multi() = \"\"\"
        $count of $total
        ${items.size}
    \"\"\"
    fun escaped() = "\\$count"
    val cart = Cart(listOf(1), 5, 0)
}

fun Cart.total() = items.size
fun Cart.reset() { count = 0 }
fun Cart.peek() = this.items.size
fun Cart.bump() { this.count = this.count + 1 }

annotation class Composable

@Composable
fun Home(loading: Boolean) {
    var count by remember { mutableIntStateOf(0) }
    var total by remember { mutableIntStateOf(10) }
    Text("$count of $total")
    Text("${count} of ${total}")
    if (loading) Spinner() else Spinner()
}

@Composable
fun Spinner() {}
fun remember(block: () -> Any) = Any()
fun mutableIntStateOf(n: Int) = n
fun Text(s: String) {}
"""

SWIFT_A = """\
import SwiftUI

struct ThemeA {
    @AppStorage("theme") var theme = "light"
    func show() { print(theme) }
}

class ThemeClass {
    @AppStorage(wrappedValue: "dark", "theme") var theme = "dark"
    func show() { print(theme) }
}

struct ThemeKeyLabel {
    @AppStorage(wrappedValue: "x", key: "theme") var theme = "x"
}

struct ThemeStoreFirst {
    @AppStorage(store: UserDefaults.standard, "theme") var theme = "s"
}

struct ThemeScene {
    @SceneStorage("theme") var theme = ""
}

struct ThemeSceneWrap {
    @SceneStorage(wrappedValue: "", "theme") var theme = ""
}

struct OtherKey {
    @AppStorage("locale") var locale = "en"
}

struct Screen: View {
    var body: some View {
        if true { Picker() } else { Picker() }
    }
}

struct Picker: View { var body: some View { EmptyView() } }
"""

SWIFT_B = """\
import SwiftUI

struct ThemeD {
    @AppStorage("theme") var theme = "other"
    func show() { print(theme) }
}
"""

TSX = """\
export function Badge({tone}: {tone: string}) { return <span>{tone}</span> }
export function Row({cond}: {cond: boolean}) {
  return cond ? <Badge tone="ok" /> : <Badge tone="err" />;
}
"""


def _index(files: dict[str, str], name: str):
    d = Path(tempfile.mkdtemp(prefix="cg-235-"))
    root = d / "app"
    for rel, src in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(src)
    dbp = d / "g.db"
    index_project(root, dbp, name)
    return sqlite3.connect(dbp), dbp


@pytest.fixture(scope="module")
def kt():
    pytest.importorskip("tree_sitter_kotlin")
    return _index({"src/Cart.kt": KT}, "kt235")[0]


@pytest.fixture(scope="module")
def swift():
    pytest.importorskip("tree_sitter_swift")
    conn, dbp = _index({"Sources/A.swift": SWIFT_A, "Sources/B.swift": SWIFT_B}, "sw235")
    return conn, dbp


@pytest.fixture(scope="module")
def tsx():
    if not shutil.which("node"):
        pytest.skip("node not installed")
    d = Path(tempfile.mkdtemp(prefix="cg-235-tsx-"))
    root = d / "app"
    root.mkdir()
    (root / "package.json").write_text('{"name":"app","dependencies":{"react":"18.0.0"}}')
    (root / "tsconfig.json").write_text('{"compilerOptions":{"jsx":"react-jsx"},"include":["src"]}')
    (root / "src").mkdir()
    (root / "src/Row.tsx").write_text(TSX)
    dbp = d / "g.db"
    index_project(root, dbp, "tsx235")
    return sqlite3.connect(dbp)


def test_storage_key_forms():
    assert storage_key('@AppStorage("theme") var theme = "light"', "AppStorage") == "theme"
    assert storage_key('@AppStorage(wrappedValue: "dark", "theme") var theme = "dark"', "AppStorage") == "theme"
    assert storage_key('@AppStorage(wrappedValue: "x", key: "theme") var theme = "x"', "AppStorage") == "theme"
    assert storage_key('@AppStorage(store: UserDefaults.standard, "theme") var theme = "s"', "AppStorage") == "theme"
    assert storage_key('@AppStorage("theme", store: UserDefaults.standard) var theme = "s"', "AppStorage") == "theme"
    assert storage_key('@SceneStorage(wrappedValue: "", "theme") var theme = ""', "SceneStorage") == "theme"
    assert storage_key("@AppStorage(themeKey) var theme = \"\"", "AppStorage") is None
    assert storage_key('@SceneStorage("theme") var theme = ""', "AppStorage") is None


def test_kotlin_string_template_and_extension_receiver(kt):
    e = {(s, d, k, ln, json.loads(a or "{}").get("receiver")) for s, d, k, ln, a in kt.execute(
        "select src, dst, kind, line, attrs from edges where kind in ('READS_PROP','WRITES_PROP')")}
    assert ("method:app.Cart.label", "field:app.Cart.count", "READS_PROP", 4, "this") in e
    assert ("method:app.Cart.label", "field:app.Cart.total", "READS_PROP", 4, "this") in e
    assert ("method:app.Cart.expr", "field:app.Cart.items", "READS_PROP", 5, "this") in e
    assert ("method:app.Cart.expr", "field:app.Cart.total", "READS_PROP", 5, "cart") in e
    assert ("method:app.Cart.multi", "field:app.Cart.count", "READS_PROP", 7, "this") in e
    assert ("method:app.Cart.multi", "field:app.Cart.items", "READS_PROP", 8, "this") in e
    assert not any(s == "method:app.Cart.escaped" for s, *_ in e)
    assert ("function:app.total", "field:app.Cart.items", "READS_PROP", 14, "Cart") in e
    assert ("function:app.reset", "field:app.Cart.count", "WRITES_PROP", 15, "Cart") in e
    assert ("function:app.peek", "field:app.Cart.items", "READS_PROP", 16, "this") in e
    assert ("function:app.bump", "field:app.Cart.count", "WRITES_PROP", 17, "this") in e
    assert ("function:app.bump", "field:app.Cart.count", "READS_PROP", 17, "this") in e
    loc = {(d.rsplit(".", 1)[-1], ln) for s, d, k, ln, a in kt.execute(
        "select src, dst, kind, line, attrs from edges where kind='READS_PROP' and src='function:app.Home'")}
    assert {("count", 25), ("total", 25), ("count", 26), ("total", 26)} <= loc, loc


def test_kotlin_second_branch_same_line(kt):
    rows = [json.loads(a or "{}").get("branch") for (a,) in kt.execute(
        "select attrs from edges where kind='CALLS' and src='function:app.Home' and dst='function:app.Spinner'")]
    assert set(rows) == {"if (loading)", "else of if (loading)"}, rows


def test_swift_shared_storage_key(swift):
    conn, _ = swift
    fields = {i: json.loads(a or "{}") for i, a in conn.execute("select id, attrs from nodes where kind='field'")}
    assert fields["field:ThemeClass.theme"]["key"] == "theme"
    assert fields["field:ThemeKeyLabel.theme"]["key"] == "theme"
    assert fields["field:ThemeStoreFirst.theme"]["key"] == "theme"
    assert fields["field:ThemeSceneWrap.theme"]["key"] == "theme"
    rows = {(s, d, json.loads(a or "{}").get("wrapper"), json.loads(a or "{}").get("key"))
            for s, d, a in conn.execute("select src, dst, attrs from edges where kind='SHARES_STORAGE'")}
    app = {("field:ThemeA.theme", "field:ThemeClass.theme"),
           ("field:ThemeA.theme", "field:ThemeKeyLabel.theme"),
           ("field:ThemeA.theme", "field:ThemeStoreFirst.theme"),
           ("field:ThemeA.theme", "field:ThemeD.theme"),
           ("field:ThemeClass.theme", "field:ThemeD.theme")}
    for a, b in app:
        assert (a, b, "AppStorage", "theme") in rows
        assert (b, a, "AppStorage", "theme") in rows
    assert ("field:ThemeScene.theme", "field:ThemeSceneWrap.theme", "SceneStorage", "theme") in rows
    assert not any(x[2] == "AppStorage" and ("ThemeScene" in x[0] or "ThemeScene" in x[1]) for x in rows)
    assert not any("OtherKey" in x[0] or "OtherKey" in x[1] for x in rows)


def test_swift_shares_storage_cli(swift):
    _, dbp = swift
    readers = subprocess.run([sys.executable, "-m", "cg_code_graph.cli", "readers", "ThemeA.theme", "--db", str(dbp)],
                             capture_output=True, text=True, check=True, cwd=ROOT).stdout
    assert "SHARES" not in readers or "shares storage" in readers
    assert 'shares storage: AppStorage "theme" -> field:ThemeD.theme' in readers
    writers = subprocess.run([sys.executable, "-m", "cg_code_graph.cli", "writers", "ThemeA.theme", "--db", str(dbp)],
                             capture_output=True, text=True, cwd=ROOT).stdout
    assert 'shares storage: AppStorage "theme"' in writers
    impact = subprocess.run([sys.executable, "-m", "cg_code_graph.cli", "impact", "ThemeA.theme", "--db", str(dbp)],
                            capture_output=True, text=True, check=True, cwd=ROOT).stdout
    assert "field:ThemeA.theme" in impact and 'shares storage: AppStorage "theme"' in impact
    assert "ThemeA.show" in impact
    rt = subprocess.run([sys.executable, "-m", "cg_code_graph.cli", "roundtrip", "ThemeA.theme", "--db", str(dbp)],
                        capture_output=True, text=True, check=True, cwd=ROOT).stdout
    assert 'shares storage: AppStorage "theme"' in rt
    scene = subprocess.run([sys.executable, "-m", "cg_code_graph.cli", "readers", "ThemeScene.theme", "--db", str(dbp)],
                           capture_output=True, text=True, cwd=ROOT).stdout
    assert 'shares storage: SceneStorage "theme" -> field:ThemeSceneWrap.theme' in scene
    assert "AppStorage" not in scene


def test_swift_second_branch_same_line(swift):
    conn, _ = swift
    rows = [json.loads(a or "{}").get("branch") for (a,) in conn.execute(
        "select attrs from edges where kind='INSTANTIATES' and dst='class:Picker'")]
    assert set(rows) == {"if true", "else of if true"}, rows


def test_tsx_second_renders_branch_same_line(tsx):
    rows = [json.loads(a or "{}").get("branch") for (a,) in tsx.execute(
        "select attrs from edges where kind='RENDERS' and src='function:src/Row.tsx#Row' "
        "and dst='function:src/Row.tsx#Badge'")]
    assert set(rows) == {"cond ?", "else of cond ?"}, rows
    assert len(rows) == 2
