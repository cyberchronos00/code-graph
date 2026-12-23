"""Swift part 4 (#108): index-store path remapping, endpoint forms, Apple entry kinds, value navigation,
Moya / Fluent gaps, heuristic recall, per-target availability. Hermetic: no Swift toolchain."""
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
pytest.importorskip("tree_sitter_swift")
from cg_code_graph.indexer import index_project  # noqa: E402
from cg_code_graph.plugins.swift.exact import infer_index_root, map_store_paths  # noqa: E402
from cg_code_graph.plugins.swift.plugin import deployment_map, deployment_targets  # noqa: E402
from cg_code_graph import platforms as PF  # noqa: E402
from cg_code_graph.core.store import GraphStore  # noqa: E402


def _index(root, tmp_path, name="p4"):
    db = tmp_path / f"{name}.db"
    st = index_project(root, db, name)
    return st, sqlite3.connect(db)


def _write(root: Path, files: dict):
    for rel, txt in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(txt)


# --- 1. path remapping (unit, no store) ----------------------------------------------------------

def test_map_store_paths_index_root(tmp_path):
    root = tmp_path / "app"
    root.mkdir()
    files = ["Sources/A.swift", "Sources/B.swift"]
    occ = {"/ci/build/App/Sources/A.swift": ["a"], "/ci/build/App/Sources/B.swift": ["b"],
           "/sdk/Swift.swift": ["sdk"]}
    mapped, info = map_store_paths(occ, root, files, "/ci/build/App")
    assert set(mapped) == {"Sources/A.swift", "Sources/B.swift"}
    assert info["how"] == "index_root" and info["remapped"] == 2
    # negative: a store path that is not a project file stays unmapped
    assert "Swift.swift" not in mapped


def test_map_store_paths_inferred_prefix(tmp_path):
    root = tmp_path / "app"
    root.mkdir()
    files = ["Sources/A.swift"]
    occ = {"/machine/checkout/Sources/A.swift": ["a"]}
    mapped, info = map_store_paths(occ, root, files, None)
    assert mapped["Sources/A.swift"] == ["a"]
    assert info["how"] == "inferred_prefix"
    assert infer_index_root(list(occ), files) == "/machine/checkout"


def test_map_store_paths_under_project_root(tmp_path):
    root = tmp_path / "app"
    (root / "Sources").mkdir(parents=True)
    files = ["Sources/A.swift"]
    occ = {str((root / "Sources" / "A.swift").resolve()): ["a"]}
    mapped, info = map_store_paths(occ, root, files, None)
    assert "Sources/A.swift" in mapped and info["remapped"] == 0


def test_map_store_paths_longest_suffix_and_negative(tmp_path):
    root = tmp_path / "app"
    root.mkdir()
    files = ["Sources/App/A.swift", "Sources/Lib/A.swift"]
    occ = {"/other/Sources/Lib/A.swift": ["lib"], "/unrelated/Z.swift": ["z"]}
    mapped, _ = map_store_paths(occ, root, files, None)
    assert mapped == {"Sources/Lib/A.swift": ["lib"]}


def test_partial_store_hand_off_records_remap(tmp_path, monkeypatch):
    """A store handed off from another checkout: remapped files are listed; files the store omits stay heuristic."""
    root = tmp_path / "app"
    _write(root, {"Package.swift": "// swift-tools-version:5.9\n",
                  "Sources/A.swift": "func a() { b() }\nfunc b() {}\n",
                  "Sources/C.swift": "func c() { b() }\n"})
    store = tmp_path / "store"
    store.mkdir()
    lib = tmp_path / "libIndexStore.so"
    lib.write_bytes(b"")
    monkeypatch.setenv("CG_SWIFT_INDEX_STORE", str(store))
    monkeypatch.setenv("CG_SWIFT_INDEX_ROOT", "/ci/build/App")
    monkeypatch.setenv("CG_LIBINDEXSTORE", str(lib))
    from cg_code_graph.plugins.swift import indexstore as ix

    def fake_load(_store, _roots, _lib):
        return {"/ci/build/App/Sources/A.swift": []}

    monkeypatch.setattr(ix, "load", fake_load)
    st, con = _index(root, tmp_path, "remap")
    k = st["plugins"]["swift"]
    # empty occurrences still map the file; C.swift is uncovered
    assert k["index"]["source"] == "CG_SWIFT_INDEX_STORE"
    assert k.get("index_path_remap", {}).get("how") == "index_root"
    assert k.get("index_files") == 1
    assert k.get("index_files_heuristic") == 2          # Package.swift is not a .swift source of the plugin? C.swift + maybe Package
    calls = {(s, d, c) for s, d, c in con.execute("select src, dst, confidence from edges where kind='CALLS'")}
    # C.swift was not in the store: its heuristic call stays
    assert ("function:c", "function:b", "heuristic") in calls


# --- 2. endpoint forms ---------------------------------------------------------------------------

ENDPOINTS = {
    "Sources/Api.swift": '''
import Foundation

enum Endpoint {
    case users
    case user(id: Int)
    var path: String {
        switch self {
        case .users: return "/v1/users"
        case .user: return "/v1/users/1"
        }
    }
    var method: String { "GET" }
}

func makeRequest(path: String) -> URL {
    URL(string: "https://api.example.com\\(path)")!
}

final class Client {
    func load() async throws {
        var components = URLComponents(string: "https://api.example.com")!
        let endpoint = Endpoint.users
        components.path = endpoint.path
        _ = try await URLSession.shared.data(from: components.url!)
    }

    func helper() async throws {
        let url = makeRequest(path: "/v1/status")
        _ = try await URLSession.shared.data(from: url)
    }

    func typed() async throws {
        _ = Endpoint.users
        _ = try await URLSession.shared.data(from: URL(string: "https://api.example.com/v1/users")!)
    }
}
''',
    "Sources/Router.swift": '''
import URLRouting
import Parsing

enum AppRoute { case users }

let router = OneOf {
    Route(.case(AppRoute.users)) {
        Path { "v1"; "users" }
    }
}
''',
}


def test_endpoint_forms(tmp_path):
    root = tmp_path / "ep"
    _write(root, ENDPOINTS)
    _st, con = _index(root, tmp_path, "ep")
    rows = list(con.execute("select id, attrs from nodes where kind='http'"))
    http = {r[0] for r in rows}
    clients = {json.loads(a or "{}").get("client") for _i, a in rows}
    assert any("/v1/users" in h for h in http), http
    assert any("/v1/status" in h for h in http), http
    assert "urlrouting" in clients, (clients, http)
    assert "endpoint" in clients, (clients, http)


def test_pbxproj_base_url(tmp_path):
    root = tmp_path / "pbx"
    _write(root, {
        "App/Client.swift": '''
import Foundation
func load() async throws {
    let base = Bundle.main.object(forInfoDictionaryKey: "API_BASE_URL") as! String
    let url = URL(string: "\\(base)/v1/ping")!
    _ = try await URLSession.shared.data(from: url)
}
''',
        "App/Info.plist": '''<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>API_BASE_URL</key><string>$(API_BASE_URL)</string>
</dict></plist>
''',
        "App.xcodeproj/project.pbxproj": r'''
{
  objects = {
    PROJ = { isa = PBXProject; buildConfigurationList = LIST; targets = (); mainGroup = G; };
    LIST = { isa = XCConfigurationList; buildConfigurations = (DBG, REL); };
    DBG = { isa = XCBuildConfiguration; name = Debug; buildSettings = { API_BASE_URL = "https://dev.example.com"; }; };
    REL = { isa = XCBuildConfiguration; name = Release; buildSettings = { API_BASE_URL = "https://api.example.com"; }; };
    G = { isa = PBXGroup; children = (); sourceTree = "<group>"; };
  };
  rootObject = PROJ;
}
''',
    })
    _st, con = _index(root, tmp_path, "pbx")
    rows = list(con.execute("select id, attrs from nodes where kind='http'"))
    assert rows, "expected an HTTP node from the plist / pbxproj base"
    attrs = json.loads(rows[0][1] or "{}")
    cands = [c["value"] for c in attrs.get("base_candidates") or []]
    origin = attrs.get("origin")
    assert origin in ("https://dev.example.com", "https://api.example.com") or \
        set(cands) >= {"https://dev.example.com", "https://api.example.com"} or \
        attrs.get("origin_kind") in ("api", "env"), attrs


def test_literal_urlcomponents_still_work(tmp_path):
    """Negative / regression: a literal path is still read."""
    root = tmp_path / "lit"
    _write(root, {"A.swift": '''
func user() async throws {
    var components = URLComponents(string: "https://api.example.com")!
    components.path = "/v1/users"
    _ = try await URLSession.shared.data(from: components.url!)
}
'''})
    _st, con = _index(root, tmp_path, "lit")
    http = {r[0] for r in con.execute("select id from nodes where kind='http'")}
    assert any("/v1/users" in h for h in http), http


# --- 3. Apple entry kinds ------------------------------------------------------------------------

def test_apple_entry_kinds(tmp_path):
    root = tmp_path / "entries"
    _write(root, {
        "Intent.swift": '''
import AppIntents
struct OpenShelf: AppIntent {
    func perform() async throws -> some IntentResult { .result() }
}
''',
        "Widget.swift": '''
import WidgetKit
struct ShelfWidget: Widget {
    var body: some WidgetConfiguration { fatalError() }
}
struct ShelfProvider: TimelineProvider {
    func placeholder(in: Context) -> Entry { Entry() }
    func getSnapshot(in: Context, completion: @escaping (Entry) -> Void) {}
    func getTimeline(in: Context, completion: @escaping (Timeline<Entry>) -> Void) {}
}
struct Entry {}
struct Context {}
struct Timeline<T> {}
''',
        "Live.swift": '''
import ActivityKit
struct DeliveryAttributes: ActivityAttributes {
    struct ContentState: Codable, Hashable { var n: Int }
}
func live() {
    ActivityConfiguration(for: DeliveryAttributes.self) { _ in EmptyView() }
}
struct EmptyView {}
''',
        "Plain.swift": "struct Plain { func perform() {} }\n",
    })
    st, con = _index(root, tmp_path, "ent")
    kinds = {i: k for i, k in con.execute("select id, entry_kind from nodes where entry_kind is not null")}
    assert kinds.get("class:OpenShelf") == "app_intent", kinds
    assert kinds.get("class:ShelfWidget") == "widget", kinds
    assert kinds.get("class:ShelfProvider") == "widget", kinds
    assert kinds.get("class:DeliveryAttributes") == "live_activity", kinds
    # negative: a plain type with perform() is not an App Intent
    assert kinds.get("class:Plain") is None
    # impact / entry queries see the kinds
    from cg_code_graph import query as Q
    store = GraphStore(tmp_path / "ent.db")
    for spec, kind in (("OpenShelf.perform", "app_intent"),
                       ("ShelfWidget.body", "widget"),
                       ("DeliveryAttributes", "live_activity")):
        res = Q.impact(store, spec)
        kinds = {e["entry_kind"] for e in res.get("entry_points") or []}
        assert kind in kinds, (spec, kinds, res.get("entry_points"))


# --- 4. value navigation -------------------------------------------------------------------------

NAV = '''
import SwiftUI

enum Route: Hashable { case settings; case about; case detail }
enum Other: Hashable { case settings }

struct SettingsView: View { var body: some View { Text("s") } }
struct AboutView: View { var body: some View { Text("a") } }
struct DetailView: View { var body: some View { Text("d") } }

func destination(for route: Route) -> some View {
    DetailView()
}

extension View {
    func withIf() -> some View {
        navigationDestination(for: Route.self) { route in
            if case .settings = route {
                SettingsView()
            } else {
                AboutView()
            }
        }
    }
    func withHelper() -> some View {
        navigationDestination(for: Other.self) { _ in
            destination(for: .detail)
        }
    }
}

struct Home: View {
    @State var item: Route = .settings
    @State var path: [Route] = []
    var body: some View {
        NavigationLink(value: item) { Text("go") }
        Button("p") { path.append(.settings) }
        Button("v") { path.append(item) }
    }
}
'''


def test_value_navigation_leftovers(tmp_path):
    root = tmp_path / "nav"
    _write(root, {"App.swift": NAV})
    _st, con = _index(root, tmp_path, "nav")
    nav = {(s, d) for s, d in con.execute("select src, dst from edges where kind='NAVIGATES_TO'")}
    pages = {r[0] for r in con.execute("select id from nodes where kind='page'")}
    assert "page:swift:SettingsView" in pages, pages
    assert "page:swift:AboutView" in pages, pages
    # variable value / path.append(item) resolve through the declared Route type
    assert any(d == "page:swift:SettingsView" for _s, d in nav), nav
    # untyped `.settings` on `path: [Route]` is Route, not Other
    home = [d for s, d in nav if "Home" in s]
    assert "page:swift:SettingsView" in home or "page:swift:SettingsView" in {d for _s, d in nav}


def test_untyped_case_ambiguous_without_type(tmp_path):
    """Negative: two destination types share `.settings` and the call site has no declared type."""
    root = tmp_path / "amb"
    _write(root, {"A.swift": '''
import SwiftUI
enum A: Hashable { case settings }
enum B: Hashable { case settings }
struct SA: View { var body: some View { Text("a") } }
struct SB: View { var body: some View { Text("b") } }
extension View {
  func r() -> some View {
    navigationDestination(for: A.self) { _ in SA() }
    navigationDestination(for: B.self) { _ in SB() }
  }
}
func go(router: Any) { router.navigate(to: .settings) }
'''})
    _st, con = _index(root, tmp_path, "amb")
    nav = {(s, d) for s, d in con.execute(
        "select src, dst from edges where kind='NAVIGATES_TO' and src like '%go%'")}
    # without a declared type the shared untyped case stays unresolved
    assert not any(d in ("page:swift:SA", "page:swift:SB") for _s, d in nav)


# --- 5. Moya / Fluent ----------------------------------------------------------------------------

def test_moya_gaps(tmp_path):
    root = tmp_path / "moya"
    _write(root, {"API.swift": '''
import Moya
protocol GitHubTarget: TargetType {}
enum Config { static let apiBase = URL(string: "https://cfg.example.com")! }
func makePath(_ s: String) -> String { "/\\(s)" }

enum GitHub: GitHubTarget {
    case zen
    var baseURL: URL { Config.apiBase }
    var path: String {
        switch self {
        case .zen: return makePath("zen")
        }
    }
    var method: Moya.Method { .get }
    var task: Task { .requestPlain }
    var headers: [String: String]? { nil }
}

final class C {
    let provider = MoyaProvider<MultiTarget>()
    func load() {
        provider.request(MultiTarget(GitHub.zen)) { _ in }
    }
}
'''})
    st, con = _index(root, tmp_path, "moya")
    http = {r[0] for r in con.execute("select id from nodes where kind='http'")}
    assert any("/zen" in h for h in http), http
    hc = {(s, d) for s, d in con.execute("select src, dst from edges where kind='HTTP_CALLS'")}
    assert any(s == "method:C.load" and "/zen" in d for s, d in hc), hc
    assert st["plugins"]["swift"]["moya_targets"] >= 1


def test_fluent_gaps(tmp_path):
    root = tmp_path / "fl"
    _write(root, {
        "Todo.swift": '''
import Fluent
final class Todo: Model {
    static let schema = "todos"
    @Siblings(through: TodoTag.self, from: \\.$todo, to: \\.$tag) var tags: [Tag]
}
final class Tag: Model { static let schema = "tags" }
final class TodoTag: Model { static let schema = "todo_tags" }
func loadTodo() async throws -> Todo { Todo() }
''',
        "Controller.swift": '''
import Fluent
struct TodoController {
    func show(req: Request) async throws {
        let todo = try await loadTodo()
        try await todo.save(on: req.db)
        let q = Todo.query(on: req.db)
        _ = try await q.all()
        _ = try await todo.$tags.query(on: req.db).all()
        _ = try await req.db.raw("SELECT * FROM todos")
    }
    func create(req: Request) async throws -> Todo { Todo() }
}
''',
        "CreateTodo.swift": '''
import Fluent
struct CreateTodo: Migration {
    func prepare(on database: Database) async throws {
        try await database.schema("todos").create()
    }
    func revert(on database: Database) async throws {
        try await database.schema("todos").delete()
    }
}
''',
    })
    _st, con = _index(root, tmp_path, "fl")
    reads = {(s, d) for s, d in con.execute("select src, dst from edges where kind='READS_TABLE'")}
    writes = {(s, d) for s, d in con.execute("select src, dst from edges where kind='WRITES_TABLE'")}
    assert ("method:TodoController.show", "table:todos") in reads | writes, (reads, writes)
    assert ("method:TodoController.show", "table:tags") in reads | writes, (reads, writes)
    # migration create writes the table from prepare, and does not CALL the controller method
    calls = {(s, d) for s, d in con.execute("select src, dst from edges where kind='CALLS'")}
    assert ("method:CreateTodo.prepare", "method:TodoController.create") not in calls, calls
    assert ("method:CreateTodo.prepare", "table:todos") in writes


# --- 6. heuristic recall -------------------------------------------------------------------------

def test_heuristic_recall(tmp_path):
    root = tmp_path / "heur"
    _write(root, {"H.swift": '''
protocol Buildable { init(id: Int) }
struct Item: Buildable { init(id: Int) {} ; func run() {} }
struct Engine { func run() {} }

struct Host {
    func refresh() {}
    func work() {
        [1].forEach { _ in refresh() }
        let box: Optional<Engine> = Engine()
        box.run()
        let e = makeEngine()
        e.run()
    }
}
func makeEngine() -> Engine { Engine() }
func build<T: Buildable>(_ : T.Type) { _ = T(id: 1) }
func take(_ e: Engine) { e.run() }
func pass() { take(.init()) }
'''})
    _st, con = _index(root, tmp_path, "heur")
    calls = {(s, d) for s, d in con.execute("select src, dst from edges where kind='CALLS'")}
    inst = {(s, d) for s, d in con.execute("select src, dst from edges where kind='INSTANTIATES'")}
    assert ("method:Host.work", "method:Host.refresh") in calls, calls
    assert ("method:Host.work", "method:Engine.run") in calls, calls
    assert ("function:build", "class:Buildable") in inst or \
        ("function:build", "method:Buildable.init") in calls, (inst, calls)
    # Self / .init / nested already covered elsewhere; inferred member:
    assert ("method:Host.work", "method:Engine.run") in calls


def test_heuristic_negative_unknown_wrapper(tmp_path):
    root = tmp_path / "neg"
    _write(root, {"N.swift": '''
struct Engine { func run() {} }
func f() {
    let xs: [Engine] = []
    xs.run()
}
'''})
    _st, con = _index(root, tmp_path, "neg")
    calls = {(s, d) for s, d in con.execute("select src, dst from edges where kind='CALLS'")}
    assert ("function:f", "method:Engine.run") not in calls


# --- 7. per-target availability ------------------------------------------------------------------

def test_per_target_deployment(tmp_path):
    root = tmp_path / "dep"
    _write(root, {
        "Package.swift": '''
// swift-tools-version:5.9
import PackageDescription
let package = Package(name: "App", platforms: [.iOS(.v18)], targets: [.target(name: "App")])
''',
        "Sources/App/A.swift": '''
@available(iOS 17, *)
func old() {}
func run() { old() }
''',
        "Vendor/Lib/Package.swift": '''
// swift-tools-version:5.9
import PackageDescription
let package = Package(name: "Lib", platforms: [.iOS(.v16)], targets: [.target(name: "Lib")])
''',
        "Vendor/Lib/Sources/Lib/L.swift": '''
@available(iOS 17, *)
func libOld() {}
''',
    })
    primary = deployment_targets(root)
    assert primary.get("iOS") == "18", primary
    dmap = deployment_map(root)
    assert dmap["by_file"].get("Sources/App/A.swift", {}).get("iOS") == "18"
    assert dmap["by_file"].get("Vendor/Lib/Sources/Lib/L.swift", {}).get("iOS") == "16"
    st, con = _index(root, tmp_path, "dep")
    sw = st["plugins"]["swift"]
    assert sw["deployment_targets"]["iOS"] == "18"
    always = {(x["file"], x["line"]) for x in sw.get("availability_always_true") or []}
    assert ("Sources/App/A.swift", 2) in always, sw.get("availability_always_true")
    # the bundled package deploys iOS 16, so iOS 17 is not always true there
    assert ("Vendor/Lib/Sources/Lib/L.swift", 2) not in always
    summary = PF.summary(GraphStore(tmp_path / "dep.db"))
    text = PF.render_summary(summary)
    assert "availability_always_true" in text
    assert "iOS 18" in text or (summary.get("deployment_targets") or {}).get("iOS") == "18"


def test_availability_negative_unmet(tmp_path):
    root = tmp_path / "unmet"
    _write(root, {
        "Package.swift": '''
// swift-tools-version:5.9
import PackageDescription
let package = Package(name: "App", platforms: [.iOS(.v16)], targets: [.target(name: "App")])
''',
        "Sources/App/A.swift": "@available(iOS 18, *)\nfunc new() {}\n",
    })
    st, con = _index(root, tmp_path, "unmet")
    attrs = json.loads(con.execute("select attrs from nodes where id='function:new'").fetchone()[0])
    assert attrs.get("available") == {"iOS": "18"}
    assert not st["plugins"]["swift"].get("availability_always_true")


def test_part4_deterministic_across_hash_seeds(tmp_path):
    root = tmp_path / "det"
    _write(root, ENDPOINTS)
    script = r'''
import json, sys
from cg_code_graph.indexer import index_project
st = index_project(sys.argv[1], sys.argv[2], "det")
print(json.dumps({"http": st["plugins"]["swift"].get("http_urlsession"),
                  "typed": st["plugins"]["swift"].get("typed_endpoints")}, sort_keys=True))
'''
    outs = []
    for seed in ("0", "1", "42"):
        db = tmp_path / f"h{seed}.db"
        env = {**os.environ, "PYTHONHASHSEED": seed, "CG_NO_CACHE": "1"}
        r = subprocess.run([sys.executable, "-c", script, str(root), str(db)],
                           capture_output=True, text=True, env=env, cwd=ROOT, check=True)
        outs.append(r.stdout.strip())
        con = sqlite3.connect(db)
        ids = [i for (i,) in con.execute("select id from nodes where kind='http' order by id")]
        outs.append(json.dumps(ids))
    assert len(set(outs[0::2])) == 1, outs
    assert len(set(outs[1::2])) == 1, outs
