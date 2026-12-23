"""Dispatch part 4 (#232): generic substitution and chained receivers for Dart, PHP and Python,
plus Swift collection / map / flatMap / compactMap chains. Invented fixtures."""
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
from cg_code_graph.core.plugin import GraphBuilder, Project  # noqa: E402
from cg_code_graph.indexer import index_project  # noqa: E402
from cg_code_graph.plugins.dart.plugin import find_dart  # noqa: E402
from cg_code_graph.plugins.php.plugin import PhpProgram, php_args, php_head, php_templates  # noqa: E402

needs_dart = pytest.mark.skipif(find_dart() is None, reason="Dart SDK not found (set $DART or put dart on PATH)")
needs_php = pytest.mark.skipif(not shutil.which("php"), reason="php not installed")

DART = """\
class Engine {
  void run() {}
}
class TurboEngine extends Engine {
  @override
  void run() {}
}
class Box<T> {
  final T item;
  Box(this.item);
  T get() => item;
}
class Shop {
  TurboEngine engine() => TurboEngine();
}
class BaseClass {
  static void helper() {}
  void ping() {}
}
class SubClass extends BaseClass {}
class OtherClass extends BaseClass {}
class Other {
  void helper() {}
}
Shop makeShop() => Shop();

class Driver {
  final Shop shop;
  Driver(this.shop);
  void a() { Box<TurboEngine>(TurboEngine()).get().run(); }
  void b() { final e = Box<TurboEngine>(TurboEngine()).get(); e.run(); }
  void c() { shop.engine().run(); }
  void d() { final e = shop.engine(); e.run(); }
  void e() { SubClass.helper(); }
  void f() { Box(TurboEngine()).get().run(); }
  void g() { helper(); }
  void h() { SubClass.ping(); }
  void i() { OtherClass.helper(); }
  void j() { BaseClass.helper(); }
  void k() { final s = makeShop(); s.engine().run(); }
}
"""

PHP = r'''<?php
class Engine { public function run(): void {} }
class TurboEngine extends Engine { public function run(): void {} }
class Shop { public function engine(): TurboEngine { return new TurboEngine(); } }

class Fluent {
    /** @return static */
    public function selfed() { return $this; }
    /** @return $this */
    public function thised() { return $this; }
    public function ping(): void {}
}
class SubFluent extends Fluent {
    public function ping(): void {}
}

/**
 * @template T
 */
class Box {
    /** @var T */
    private $item;
    /** @param T $item */
    public function __construct($item) { $this->item = $item; }
    /** @return T */
    public function get() { return $this->item; }
}

class Maker {
    /**
     * @template T
     * @param class-string<T> $cls
     * @return T
     */
    public function make($cls) { return new $cls(); }
}

class Base {
    public static function make(): static { return new static(); }
    public static function shared() {}
    public function ping() {}
}
class Sub extends Base { public function ping() {} }
class Other extends Base {}
function makeShop(): Shop { return new Shop(); }

class Driver {
    private Shop $shop;
    private $made;
    public function __construct(Shop $shop) { $this->shop = $shop; $this->made = makeShop(); }
    public function a() { $this->shop->engine()->run(); }
    public function b() { $e = $this->shop->engine(); $e->run(); }
    public function c() { $s = new SubFluent(); $s->selfed()->ping(); }
    public function d() { $s = new SubFluent(); $s->thised()->ping(); }
    /** @var Box<TurboEngine> $box */
    public function e() { $box = new Box(new TurboEngine()); $box->get()->run(); }
    public function f() { $m = new Maker(); $m->make(TurboEngine::class)->run(); }
    public function g() { $box = new Box(new TurboEngine()); $box->get()->run(); }
    public function h() { $box = new Box($unknown); $box->get()->run(); }
    public function i() { $s = new Fluent(); $s->selfed()->ping(); }
    public function j() { Sub::make()->ping(); }
    public function k() { Sub::shared(); }
    public function l() { Other::shared(); }
    public function m() { Base::shared(); }
    public function n() { $this->made->engine()->run(); }
    public function o() { $s = makeShop(); $s->engine()->run(); }
}
'''

PY = '''\
from typing import Generic, Self, TypeVar
import typing_extensions

T = TypeVar("T")

class Engine:
    def run(self) -> None:
        pass

class TurboEngine(Engine):
    def run(self) -> None:
        pass

class Box(Generic[T]):
    def __init__(self, item: T) -> None:
        self.item = item
    def get(self) -> T:
        return self.item

class Shop:
    def engine(self) -> TurboEngine:
        return TurboEngine()

class Fluent:
    def selfed(self) -> Self:
        return self
    def ping(self) -> None:
        pass

class SubFluent(Fluent):
    def ping(self) -> None:
        pass

class ExtFluent:
    def selfed(self) -> typing_extensions.Self:
        return self
    def ping(self) -> None:
        pass

class ExtSub(ExtFluent):
    def ping(self) -> None:
        pass

class Driver:
    def __init__(self, shop: Shop) -> None:
        self.shop = shop
    def a(self) -> None:
        Box[TurboEngine](TurboEngine()).get().run()
    def b(self) -> None:
        e = Box[TurboEngine](TurboEngine()).get()
        e.run()
    def c(self) -> None:
        self.shop.engine().run()
    def d(self) -> None:
        e = self.shop.engine()
        e.run()
    def e(self) -> None:
        SubFluent().selfed().ping()
    def f(self) -> None:
        Box(TurboEngine()).get().run()
    def g(self) -> None:
        b: Box[TurboEngine] = Box(TurboEngine())
        b.get().run()
    def h(self) -> None:
        ExtSub().selfed().ping()
    def i(self) -> None:
        Fluent().selfed().ping()
'''

SWIFT = """\
class Engine {
    func run() {}
    func engine() -> Engine { self }
}
final class TurboEngine: Engine {
    override func run() {}
    override func engine() -> Engine { self }
}
class Shop {
    var items: [Engine] { [TurboEngine()] }
    var turbos: [TurboEngine] { [TurboEngine()] }
    func engine() -> TurboEngine { TurboEngine() }
}

struct Driver {
    let shop: Shop
    func a() {
        shop.items.first?.run()
    }
    func b() {
        shop.items.map { $0.engine() }.first?.run()
    }
    func c() {
        shop.items.map { $0.run() }
    }
    func d() {
        shop.items.compactMap { $0.engine() }.first?.run()
    }
    func e() {
        shop.items.flatMap { [$0.engine()] }.first?.run()
    }
    func f() {
        let xs = shop.items
        xs.first?.run()
    }
    func g() {
        shop.items.map { e in e.run() }
    }
    func h() {
        shop.items.run()
    }
    func i() {
        shop.engine().run()
    }
    func j() {
        shop.turbos.first?.run()
    }
    func k() {
        shop.turbos.map { $0.run() }
    }
}
"""


def _index(files):
    tmp = Path(tempfile.mkdtemp(prefix="cg-dispatch4-"))
    for rel, body in files.items():
        p = tmp / "p" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)
    index_project(tmp / "p", tmp / "g.db", "p")
    return sqlite3.connect(tmp / "g.db")


def _calls(files):
    c = _index(files)
    out = {}
    for src, dst, attrs in c.execute("SELECT src, dst, attrs FROM edges WHERE kind = 'CALLS'"):
        key = src.rsplit(".", 1)[-1].rsplit("::", 1)[-1]
        out.setdefault(key, {})[dst] = attrs
    return out


def _has(calls, fn, dst):
    return dst in calls.get(fn, {})


@needs_dart
def test_dart_generic_chain_and_inherited_static():
    calls = _calls({
        "pubspec.yaml": "name: demo\nenvironment:\n  sdk: '>=3.0.0 <4.0.0'\n",
        "lib/main.dart": DART,
    })
    for fn in ("a", "b", "c", "d"):
        assert _has(calls, fn, "method:lib/main.dart#TurboEngine.run"), (fn, calls.get(fn))
        assert not _has(calls, fn, "method:lib/main.dart#Engine.run")
    assert _has(calls, "e", "method:lib/main.dart#BaseClass.helper")
    assert not _has(calls, "e", "method:lib/main.dart#Other.helper")
    assert '"recv": ["class:lib/main.dart#SubClass"]' in (calls["e"].get("method:lib/main.dart#BaseClass.helper") or "")
    assert '"recv": ["class:lib/main.dart#OtherClass"]' in (calls["i"].get("method:lib/main.dart#BaseClass.helper") or "")
    assert "recv" not in (calls["j"].get("method:lib/main.dart#BaseClass.helper") or "")
    assert _has(calls, "k", "method:lib/main.dart#TurboEngine.run")
    # no type argument: T is unknown, so get().run() does not bind
    assert not _has(calls, "f", "method:lib/main.dart#TurboEngine.run")
    assert not _has(calls, "f", "method:lib/main.dart#Engine.run")
    # bare helper() is not SubClass.helper(); ping() is an instance method
    assert not _has(calls, "g", "method:lib/main.dart#BaseClass.helper")
    assert not _has(calls, "h", "method:lib/main.dart#BaseClass.ping")


@needs_php
def test_php_static_templates_and_chains():
    calls = _calls({"composer.json": '{"name":"demo/dispatch4"}\n', "src/Main.php": PHP})
    for fn in ("a", "b"):
        assert _has(calls, fn, "method:TurboEngine::run"), (fn, calls.get(fn))
        assert not _has(calls, fn, "method:Engine::run")
    for fn in ("c", "d"):
        assert _has(calls, fn, "method:SubFluent::ping"), (fn, calls.get(fn))
        assert not _has(calls, fn, "method:Fluent::ping")
    for fn in ("e", "f", "g"):
        assert _has(calls, fn, "method:TurboEngine::run"), (fn, calls.get(fn))
        assert not _has(calls, fn, "method:Engine::run")
    # unknown constructor argument leaves T unbound
    assert not _has(calls, "h", "method:TurboEngine::run")
    assert not _has(calls, "h", "method:Engine::run")
    # `@return static` on a Fluent receiver stays Fluent
    assert _has(calls, "i", "method:Fluent::ping")
    assert not _has(calls, "i", "method:SubFluent::ping")
    assert _has(calls, "j", "method:Sub::ping")
    assert not _has(calls, "j", "method:Base::ping")
    assert '"recv": ["class:Sub"]' in (calls["j"].get("method:Base::make") or "")
    assert '"recv": ["class:Sub"]' in (calls["k"].get("method:Base::shared") or "")
    assert '"recv": ["class:Other"]' in (calls["l"].get("method:Base::shared") or "")
    assert "recv" not in (calls["m"].get("method:Base::shared") or "")
    for fn in ("n", "o"):
        assert _has(calls, fn, "method:TurboEngine::run"), (fn, calls.get(fn))
        assert not _has(calls, fn, "method:Engine::run")


def test_php_resolver_without_extractor():
    """Python-side PHP typing from synthetic extractor records; no `php` binary."""
    def meth(name, returns, facts, doc=None, params=None, templates=None, line=1):
        return {"name": name, "static": False, "abstract": False, "attributes": [], "attribute_args": [],
                "visibility": "public", "line": line, "end_line": line, "doc": doc, "params": params or [],
                "returns": returns, "returns_nullable": False, "skel": [], "templates": templates or [],
                "facts": facts}

    def cls(fqcn, methods, doc=None, templates=None, extends=None):
        return {"fqcn": fqcn, "kind": "class", "line": 1, "end_line": 20, "doc": doc, "extends": extends or [],
                "implements": [], "traits": [], "abstract": False, "props": [], "consts": [],
                "methods": methods, "cases": [], "attributes": [], "cfacts": [], "templates": templates or []}

    records = [{
        "file": "Main.php",
        "classes": [
            cls("Engine", [meth("run", [], [])]),
            cls("TurboEngine", [meth("run", [], [])], extends=["Engine"]),
            cls("Shop", [meth("engine", ["TurboEngine"],
                              [{"t": "return", "expr": {"k": "new", "class": "TurboEngine", "args": []}, "line": 2}])]),
            cls("Fluent", [
                meth("selfed", ["static"], [{"t": "return", "expr": {"k": "this"}, "line": 2}],
                     doc="/** @return static */"),
                meth("ping", [], []),
            ]),
            cls("SubFluent", [meth("ping", [], [])], extends=["Fluent"]),
            cls("Box", [
                meth("__construct", [], [], params=[{"name": "item", "types": ["T"]}],
                     doc="/** @param T $item */"),
                meth("get", ["T"], [{"t": "return", "expr": {"k": "this"}, "line": 3}],
                     doc="/** @return T */"),
            ], doc="/** @template T */", templates=["T"]),
            cls("Driver", [
                meth("a", [], [
                    {"t": "call", "kind": "method",
                     "recv": {"k": "mcall", "of": {"k": "this"}, "m": "shopEngine", "args": []},
                     "m": "run", "args": [], "line": 4},
                    {"t": "call", "kind": "method", "recv": {"k": "this"}, "m": "shopEngine", "args": [], "line": 4},
                ]),
                meth("shopEngine", ["TurboEngine"],
                     [{"t": "return", "expr": {"k": "new", "class": "TurboEngine", "args": []}, "line": 5}]),
                meth("b", [], [
                    {"t": "assign", "var": "s", "expr": {"k": "new", "class": "SubFluent", "args": []}, "line": 6},
                    {"t": "new", "class": "SubFluent", "args": [], "line": 6},
                    {"t": "call", "kind": "method",
                     "recv": {"k": "mcall", "of": {"k": "var", "n": "s"}, "m": "selfed", "args": []},
                     "m": "ping", "args": [], "line": 7},
                    {"t": "call", "kind": "method", "recv": {"k": "var", "n": "s"}, "m": "selfed", "args": [], "line": 7},
                ]),
                meth("c", [], [
                    {"t": "assign", "var": "box",
                     "expr": {"k": "new", "class": "Box",
                              "args": [{"k": "new", "class": "TurboEngine", "args": []}]}, "line": 8},
                    {"t": "new", "class": "Box",
                     "args": [{"k": "new", "class": "TurboEngine", "args": []}], "line": 8},
                    {"t": "new", "class": "TurboEngine", "args": [], "line": 8},
                    {"t": "call", "kind": "method",
                     "recv": {"k": "mcall", "of": {"k": "var", "n": "box"}, "m": "get", "args": []},
                     "m": "run", "args": [], "line": 9},
                    {"t": "call", "kind": "method", "recv": {"k": "var", "n": "box"}, "m": "get", "args": [], "line": 9},
                ]),
                meth("d", [], [
                    {"t": "assign", "var": "box", "expr": {"k": "new", "class": "Box", "args": []}, "line": 10},
                    {"t": "new", "class": "Box", "args": [], "line": 10},
                    {"t": "call", "kind": "method",
                     "recv": {"k": "mcall", "of": {"k": "var", "n": "box"}, "m": "get", "args": []},
                     "m": "run", "args": [], "line": 11},
                    {"t": "call", "kind": "method", "recv": {"k": "var", "n": "box"}, "m": "get", "args": [], "line": 11},
                ]),
            ]),
        ],
        "functions": [],
        "top": [],
    }]
    tmp = Path(tempfile.mkdtemp(prefix="cg-php-synth-"))
    prog = PhpProgram(Project(tmp, "p"), records, GraphBuilder())
    prog.run_inference()
    prog.emit_declarations()
    prog.emit_references()
    calls = {}
    for e in prog.b.edges.values():
        if e.kind == "CALLS":
            calls.setdefault(e.src.rsplit("::", 1)[-1], set()).add(e.dst)
    assert "method:TurboEngine::run" in calls["a"]
    assert "method:SubFluent::ping" in calls["b"]
    assert "method:Fluent::ping" not in calls["b"]
    assert "method:TurboEngine::run" in calls["c"]
    assert "method:TurboEngine::run" not in calls.get("d", set())
    assert "method:Engine::run" not in calls.get("d", set())


def test_php_doc_helpers_keep_templates():
    assert php_head("Box<TurboEngine>") == "Box"
    assert php_args("Box<TurboEngine>") == ["TurboEngine"]
    assert php_templates("/** @template T of Engine */") == ["T"]
    assert php_templates(None, ["T", "T", "U"]) == ["T", "U"]


@needs_php
def test_php_extractor_keeps_this_and_templates():
    from cg_code_graph.core import extractors
    exdir = Path(extractors.ensure("php"))
    tmp = Path(tempfile.mkdtemp(prefix="cg-php-ex-"))
    (tmp / "Main.php").write_text(
        "<?php\n/** @template T */\nclass Box {\n"
        "  /** @return T */ public function get() { return null; }\n"
        "  /** @return $this */ public function me() { return $this; }\n"
        "  /** @return static */ public function late() { return $this; }\n"
        "}\n"
    )
    listing = tmp / "files.txt"
    listing.write_text("Main.php\n")
    res = subprocess.run(["php", str(exdir / "extract.php"), str(tmp), str(listing)],
                         capture_output=True, text=True, check=True)
    rec = json.loads(res.stdout.splitlines()[0])
    box = rec["classes"][0]
    assert box["templates"] == ["T"]
    rets = {m["name"]: m["returns"] for m in box["methods"]}
    assert rets["get"] == ["T"]
    assert rets["me"] == ["$this"]
    assert rets["late"] == ["static"]


def test_python_generic_self_and_chains():
    calls = _calls({"app.py": PY})
    for fn in ("a", "b", "c", "d", "g"):
        assert _has(calls, fn, "method:app.TurboEngine.run"), (fn, calls.get(fn))
        assert not _has(calls, fn, "method:app.Engine.run")
    assert _has(calls, "e", "method:app.SubFluent.ping")
    assert not _has(calls, "e", "method:app.Fluent.ping")
    assert _has(calls, "h", "method:app.ExtSub.ping")
    assert not _has(calls, "h", "method:app.ExtFluent.ping")
    # unparameterized Box(): T is unknown
    assert not _has(calls, "f", "method:app.TurboEngine.run")
    assert not _has(calls, "f", "method:app.Engine.run")
    # Self on the declaring class stays Fluent
    assert _has(calls, "i", "method:app.Fluent.ping")
    assert not _has(calls, "i", "method:app.SubFluent.ping")


def test_swift_collection_map_and_closures():
    pytest.importorskip("tree_sitter_swift")
    calls = _calls({"App/Main.swift": SWIFT})
    for fn in ("a", "b", "c", "d", "e", "f", "g"):
        assert _has(calls, fn, "method:Engine.run"), (fn, calls.get(fn))
    assert _has(calls, "b", "method:Engine.engine")
    assert _has(calls, "i", "method:TurboEngine.run")
    assert not _has(calls, "i", "method:Engine.run")
    # `[Engine].run()` is not Engine.run
    assert not _has(calls, "h", "method:Engine.run")
    assert not _has(calls, "h", "method:TurboEngine.run")
    assert _has(calls, "j", "method:TurboEngine.run")
    assert not _has(calls, "j", "method:Engine.run")
    assert _has(calls, "k", "method:TurboEngine.run")
    assert not _has(calls, "k", "method:Engine.run")
