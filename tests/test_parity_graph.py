"""`cg parity --structure` (#93): graph-backed pairing by HTTP method+path, `i18n:` keys, learned
Coordinator → Navigation rewrites, evidence / score, and name-only output. Invented ridge-guide app."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
pytest.importorskip("tree_sitter_swift")
pytest.importorskip("tree_sitter_kotlin")
from test_parity import ROOT, build  # noqa: E402
from cg_code_graph import parity as P  # noqa: E402

IOS = {
 "App/Net/RidgeFeedClient.swift":
     "import Foundation\nfinal class RidgeFeedClient {\n    func load() async throws {\n"
     '        var req = URLRequest(url: URL(string: "https://api.example.com/v1/ridges")!)\n'
     '        req.httpMethod = "GET"\n        _ = try await URLSession.shared.data(for: req)\n    }\n}\n',
 "App/UI/TrailBanner.swift":
     "import SwiftUI\nstruct TrailBanner: View {\n    var body: some View {\n"
     '        Text(String(localized: "ridge_trail_open"))\n'
     '        Text(String(localized: "ridge_trail_closed"))\n    }\n}\n',
 "App/Resources/en.lproj/Localizable.strings":
     '"ridge_trail_open" = "Open";\n"ridge_trail_closed" = "Closed";\n',
 "App/Login/LoginCoordinator.swift":
     "/// Android: LoginNavigation\nfinal class LoginCoordinator {\n    func start() {}\n}\n",
 "App/Settings/SettingsCoordinator.swift":
     "/// Android: SettingsNavigation\nfinal class SettingsCoordinator {\n    func start() {}\n}\n",
 "App/Profile/ProfileCoordinator.swift":
     "final class ProfileCoordinator {\n    func start() {}\n}\n",
 "App/Only/WatchFace.swift":
     'struct WatchFace {\n    func ticks() -> String { "watch-face-only" }\n}\n',
}
ANDROID = {
 "app/src/main/java/com/ridge/net/RouteCatalogApi.kt":
     "package com.ridge.net\n\ninterface RouteCatalogApi {\n"
     '    @GET("v1/ridges")\n    suspend fun list(): String\n}\n',
 "app/src/main/java/com/ridge/ui/PathStatusChip.kt":
     "package com.ridge.ui\n\nimport androidx.compose.runtime.Composable\n\n@Composable\n"
     "fun PathStatusChip() {\n    Text(stringResource(R.string.ridge_trail_open))\n"
     "    Text(stringResource(R.string.ridge_trail_closed))\n}\n",
 "app/src/main/res/values/strings.xml":
     "<resources>\n    <string name=\"ridge_trail_open\">Open</string>\n"
     "    <string name=\"ridge_trail_closed\">Closed</string>\n</resources>\n",
 "app/src/main/java/com/ridge/login/LoginNavigation.kt":
     "package com.ridge.login\n\nclass LoginNavigation {\n    fun start() {}\n}\n",
 "app/src/main/java/com/ridge/settings/SettingsNavigation.kt":
     "package com.ridge.settings\n\nclass SettingsNavigation {\n    fun start() {}\n}\n",
 "app/src/main/java/com/ridge/profile/ProfileNavigation.kt":
     "package com.ridge.profile\n\nclass ProfileNavigation {\n    fun start() {}\n}\n",
 "app/src/main/java/com/ridge/other/UnrelatedStore.kt":
     'package com.ridge.other\n\nclass UnrelatedStore {\n    fun x() = "something-else"\n}\n',
}


@pytest.fixture(scope="module")
def dbs():
    return build(IOS, "gios"), build(ANDROID, "gandroid")


def test_name_only_keeps_original_output(dbs):
    plain = P.parity(*dbs)
    named = P.parity(*dbs, structure=False)
    assert plain["summary"] == named["summary"]
    assert "inferred" not in plain and "name_matched" not in plain
    assert not [r for r in plain["matched"] if r["confidence"] in P.INFERRED]
    missing = {r["symbol"] for r in plain["missing"]}
    assert {"RidgeFeedClient", "TrailBanner", "ProfileCoordinator", "WatchFace"} <= missing


def test_http_i18n_learned_missing_and_evidence(dbs):
    res = P.parity(*dbs, structure=True)
    m = {r["symbol"]: r for r in res["matched"]}
    http = m["RidgeFeedClient"]
    assert http["target"] == "com.ridge.net.RouteCatalogApi", http
    assert http["confidence"] == "structure" and "score" in http
    assert any(e.startswith("http:GET ") and "/v1/ridges" in e for e in http["evidence"]), http
    loc = m["TrailBanner"]
    assert loc["target"].endswith("PathStatusChip"), loc
    assert loc["confidence"] == "structure" and "score" in loc
    assert "l10n:ridgetrailopen" in loc["evidence"]
    assert {"at": "tail", "from": "coordinator", "to": "navigation", "support": 2} in res["learned_rules"]
    learned = m["ProfileCoordinator"]
    assert learned["target"] == "com.ridge.profile.ProfileNavigation"
    assert learned["confidence"] == "learned" and "score" in learned
    assert any("coordinator" in e and "navigation" in e for e in learned["evidence"])
    missing = {r["symbol"] for r in res["missing"]}
    assert "WatchFace" in missing
    inferred = {r["symbol"] for r in res["inferred"]}
    assert {"RidgeFeedClient", "TrailBanner", "ProfileCoordinator"} <= inferred
    assert all(r["confidence"] not in P.INFERRED for r in res["name_matched"])
    assert "LoginCoordinator" in {r["symbol"] for r in res["name_matched"]}


def test_cli_text_json_name_only_and_write_map(dbs, tmp_path):
    text = subprocess.run([sys.executable, "-m", "cg_code_graph.cli", "parity", "--db", dbs[0],
                           "--against", dbs[1], "--structure"], capture_output=True, text=True, cwd=ROOT)
    assert text.returncode == 0, text.stderr
    assert "== INFERRED matches (not by name):" in text.stdout
    assert "RidgeFeedClient ->" in text.stdout and "http:GET" in text.stdout
    assert "[structure" in text.stdout and "[learned" in text.stdout
    js = json.loads(subprocess.run([sys.executable, "-m", "cg_code_graph.cli", "parity", "--db", dbs[0],
                                    "--against", dbs[1], "--structure", "--json"],
                                   capture_output=True, text=True, cwd=ROOT).stdout)
    row = {r["symbol"]: r for r in js["inferred"]}["RidgeFeedClient"]
    assert row["confidence"] == "structure" and row["score"] >= 0.22 and row["evidence"]
    name_only = json.loads(subprocess.run(
        [sys.executable, "-m", "cg_code_graph.cli", "parity", "--db", dbs[0], "--against", dbs[1],
         "--structure", "--name-only", "--json"], capture_output=True, text=True, cwd=ROOT).stdout)
    assert "inferred" not in name_only and "inferred" not in name_only["summary"]
    assert "RidgeFeedClient" in {r["symbol"] for r in name_only["missing"]}
    out = tmp_path / "map.json"
    saved = subprocess.run([sys.executable, "-m", "cg_code_graph.cli", "parity", "--db", dbs[0],
                            "--against", dbs[1], "--structure", "--save-map", str(out)],
                           capture_output=True, text=True, cwd=ROOT)
    assert saved.returncode == 0, saved.stderr
    mp = json.loads(out.read_text())
    assert mp["ProfileCoordinator"] == "com.ridge.profile.ProfileNavigation"
    assert mp["RidgeFeedClient"] == "com.ridge.net.RouteCatalogApi"
    fed = P.parity(*dbs, mapping=mp)
    assert {r["symbol"]: r["confidence"] for r in fed["matched"]}["ProfileCoordinator"] == "explicit"
