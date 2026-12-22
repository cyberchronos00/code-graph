"""Python `cg affected` scope (#221): a test-client request stays on the client's app, and a route
registration decorator does not fan out to every other view. Fixtures use invented names in a temp dir."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from cg_code_graph import query as Q  # noqa: E402
from test_python_tests import build, edges, names  # noqa: E402


GROVE = {
    "pyproject.toml": "[project]\nname = 'grove'\ndependencies = ['flask']\n",
    "grove/__init__.py": '''
        from flask import Flask

        def create_app():
            app = Flask(__name__)
            from . import views
            app.register_blueprint(views.bp)
            return app
        ''',
    "grove/views.py": '''
        from flask import Blueprint

        bp = Blueprint("grove", __name__)

        @bp.route("/")
        def meadow():
            return "grove"
        ''',
    "examples/kiosk/pyproject.toml": "[project]\nname = 'kiosk'\ndependencies = ['flask']\n",
    "examples/kiosk/kiosk/__init__.py": '''
        from flask import Flask

        app = Flask(__name__)

        @app.route("/")
        def booth():
            return "kiosk"
        ''',
    "examples/kiosk/tests/test_booth.py": '''
        from kiosk import app

        def test_booth_home():
            app.test_client().get("/")
        ''',
    "tests/conftest.py": '''
        import pytest
        from grove import create_app

        @pytest.fixture
        def app():
            return create_app()

        @pytest.fixture
        def client(app):
            return app.test_client()
        ''',
    "tests/test_meadow.py": '''
        def test_meadow_home(client):
            client.get("/")
        ''',
    "tests/test_inline.py": '''
        from flask import Flask

        def test_inline_home():
            app = Flask(__name__)

            @app.route("/")
            def scratch():
                return "inline"

            app.test_client().get("/")
        ''',
}


BINDER = {
    "pyproject.toml": "[project]\nname = 'leaflet'\ndependencies = ['flask']\n",
    "flask/__init__.py": '''
        class Flask:
            def __init__(self, name):
                self.name = name
                self.views = {}

            def route(self, rule):
                def deco(fn):
                    self.views[rule] = fn
                    return fn
                return deco

            def get(self, rule):
                return self.route(rule)

            def register_blueprint(self, bp):
                return None

            def test_client(self):
                return Client(self)

        class Blueprint(Flask):
            pass

        class Client:
            def __init__(self, app):
                self.app = app
            def get(self, path):
                return path
        ''',
    "leaflet/__init__.py": '''
        from flask import Flask

        def create_app():
            app = Flask(__name__)
            from . import pages
            return app
        ''',
    "leaflet/pages.py": '''
        from flask import Flask
        from . import create_app

        app = Flask("leaflet")

        @app.route("/")
        def atlas():
            return "atlas"

        @app.get("/map")
        def chart():
            return "chart"
        ''',
    "tests/test_bind.py": '''
        from flask import Flask

        def test_registers_own_view():
            app = Flask("scratch")

            @app.get("/")
            def local():
                return "local"

            assert app.views["/"] is local
        ''',
}


def test_client_request_stays_on_own_app(tmp_path):
    st = build(tmp_path, "grove", GROVE)
    ids = {row["id"] for row in st.q("SELECT id FROM nodes WHERE kind='route'")}
    assert any(i == "route:GET /" or i.startswith("route:GET / @app:") for i in ids), sorted(ids)
    http = {(s.rsplit(".", 1)[-1], d) for s, d, _a in edges(st, "TEST_HTTP")}
    meadow_routes = {s for s, d, _a in edges(st, "ROUTES_TO") if d == "function:grove.views.meadow"}
    kiosk_routes = {s for s, d, _a in edges(st, "ROUTES_TO") if d == "function:kiosk.booth"}
    assert meadow_routes, edges(st, "ROUTES_TO")
    grove_get = next(iter(meadow_routes))
    kiosk_get = next(iter(kiosk_routes))
    assert grove_get != kiosk_get
    assert ("test_meadow_home", grove_get) in http
    assert ("test_meadow_home", kiosk_get) not in http
    inline_http = {d for s, d, _a in edges(st, "TEST_HTTP") if s.endswith("test_inline_home")}
    meadow_http = {d for s, d, _a in edges(st, "TEST_HTTP") if s.endswith("test_meadow_home")}
    assert meadow_http == {grove_get}
    assert inline_http and grove_get not in inline_http and kiosk_get not in inline_http
    assert ("test_inline_home", grove_get) not in http
    assert ("test_booth_home", kiosk_get) in http
    assert ("test_booth_home", grove_get) not in http
    covering = names(Q.tests_covering(st, "grove.views.meadow"), "transitive")
    assert "test_meadow_home" in covering
    assert "test_inline_home" not in covering
    assert "test_booth_home" not in covering
    kiosk_covering = names(Q.tests_covering(st, "kiosk.booth"), "transitive")
    assert "test_booth_home" in kiosk_covering
    assert "test_meadow_home" not in kiosk_covering


def test_route_decorator_does_not_fan_out(tmp_path):
    st = build(tmp_path, "bind", BINDER)
    refs = [(s, d) for s, d, a in edges(st, "REFERENCES_FN") if a.get("how") == "decorator"]
    # registering a view in a test must not make atlas / chart reachable through Flask.route / Flask.get
    covering_atlas = names(Q.tests_covering(st, "leaflet.pages.atlas"), "transitive") + \
        names(Q.tests_covering(st, "leaflet.pages.atlas"), "direct")
    covering_chart = names(Q.tests_covering(st, "leaflet.pages.chart"), "transitive") + \
        names(Q.tests_covering(st, "leaflet.pages.chart"), "direct")
    assert "test_registers_own_view" not in covering_atlas
    assert "test_registers_own_view" not in covering_chart
    # the registration method is still called from the test
    calls = {(s, d) for s, d, _a in edges(st, "TEST_CALLS")}
    assert any(d.endswith("Flask.get") or d.endswith("Flask.route") for _s, d in calls)
    # impact of a view may still list its own registration; it must not list the other view as a caller
    impact = Q.impact(st, "leaflet.pages.atlas")
    callers = {c.get("fqn") or c.get("name") for c in impact.get("callers") or []}
    assert "leaflet.pages.chart" not in callers
    _ = refs
