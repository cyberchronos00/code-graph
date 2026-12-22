"""`cg parity --structure` (#228): UI state types paired by shape when names differ — computed properties,
folded boolean prefixes (`is` / `show` / `should`), nested sub-states, and screen State / Action / Effect
(Event) trios. Invented app: a trail-camp planner in Swift and its Kotlin port."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
pytest.importorskip("tree_sitter_swift")
pytest.importorskip("tree_sitter_kotlin")
from test_parity import build  # noqa: E402
from cg_code_graph import parity as P  # noqa: E402
from cg_code_graph import parity_structure as PS  # noqa: E402

IOS = {
 "Camp/Form/CampFormState.swift":
     "struct CampFormState {\n    var campNote = \"\"\n    var isLoading = false\n    var errorMessage = \"\"\n"
     "    var isErrorVisible: Bool { !errorMessage.isEmpty }\n"
     "    var canSubmit: Bool { !campNote.isEmpty && !isLoading }\n}\n",
 "Camp/Badge/TrailBadgeState.swift":
     "struct BadgeHeaderState {\n    var badgeTitle = \"\"\n    var ridgeLabel = \"\"\n    var earnedOn = \"\"\n}\n"
     "struct TrailBadgeState {\n    var header = BadgeHeaderState()\n    var isFavorite = false\n}\n",
 "Camp/Ridge/RidgeProcessor.swift":
     "final class RidgeProcessor {\n    struct State {\n        var title = \"\"\n        var isLoading = false\n"
     "        var items: [String] = []\n        var showDelete = false\n    }\n"
     "    enum Action { case submitTapped\n        case cancelTapped }\n"
     "    enum Effect { case dismiss\n        case showToast }\n}\n",
 "Camp/Shelf/ShelfCardState.swift":
     "struct ShelfCardState {\n    var id = \"\"\n    var title = \"\"\n    var name = \"\"\n}\n",
}
ANDROID = {
 "app/src/main/java/com/camp/form/CampScreenViewStateBindings.kt":
     "package com.camp.form\n\ndata class CampScreenViewStateBindings(\n    val campNote: String,\n"
     "    val showLoading: Boolean,\n    val errorMessage: String,\n"
     "    val shouldShowError: Boolean,\n    val submitEnabled: Boolean,\n)\n",
 "app/src/main/java/com/camp/badge/PathBadgeState.kt":
     "package com.camp.badge\n\ndata class PathBadgeState(\n    val badgeTitle: String,\n    val ridgeLabel: String,\n"
     "    val earnedOn: String,\n    val showFavorite: Boolean,\n)\n",
 "app/src/main/java/com/camp/ridge/RidgeViewModel.kt":
     "package com.camp.ridge\n\nclass RidgeViewModel {\n    data class State(\n        val title: String,\n"
     "        val showLoading: Boolean,\n        val items: List<String>,\n        val shouldDelete: Boolean,\n    )\n"
     "    sealed class Action {\n        data object SubmitClick : Action()\n"
     "        data object CancelClick : Action()\n    }\n"
     "    sealed class Event {\n        data object Dismiss : Event()\n"
     "        data object ShowToast : Event()\n    }\n}\n",
 "app/src/main/java/com/camp/crate/BinCardState.kt":
     "package com.camp.crate\n\ndata class BinCardState(\n    val id: String,\n    val title: String,\n    val name: String,\n)\n",
}


@pytest.fixture(scope="module")
def dbs():
    return build(IOS, "uios"), build(ANDROID, "uandroid")


def test_ui_shape_keys_fold_booleans_and_flatten_nested(dbs):
    s = PS.Side(P.load(dbs[0]))
    form = s.ui_shape("CampFormState")
    assert "field:loading" in form and form["field:loading"] == 1.0          # stored isLoading
    assert form["field:error"] == PS.COMPUTED_WEIGHT                         # computed isErrorVisible
    assert form["field:submit"] == PS.COMPUTED_WEIGHT                        # computed canSubmit
    badge = s.ui_shape("TrailBadgeState")
    assert {"field:badgetitle", "field:ridgelabel", "field:earnedon", "field:favorite"} <= set(badge)
    t = PS.Side(P.load(dbs[1]))
    bind = t.ui_shape("com.camp.form.CampScreenViewStateBindings")
    assert "field:loading" in bind and "field:error" in bind                 # showLoading / shouldShowError


def test_mixed_computed_and_boolean_prefixes_pair(dbs):
    m = {r["symbol"]: r for r in P.parity(*dbs, structure=True)["matched"]}
    row = m["CampFormState"]
    assert row["target"] == "com.camp.form.CampScreenViewStateBindings", row
    assert row["confidence"] == "fields", row
    ev = set(row["evidence"])
    assert {"field:loading", "field:error", "field:campnote"} & ev, row
    stored = PS.Side(P.load(dbs[0])).fields("CampFormState")
    other = PS.Side(P.load(dbs[1])).fields("com.camp.form.CampScreenViewStateBindings")
    assert len(stored & other) < PS.MIN_FIELDS          # stored names alone are not enough


def test_nested_substate_fields_pair(dbs):
    m = {r["symbol"]: r for r in P.parity(*dbs, structure=True)["matched"]}
    row = m["TrailBadgeState"]
    assert row["target"] == "com.camp.badge.PathBadgeState", row
    assert row["confidence"] == "fields", row
    ev = set(row["evidence"])
    assert {"field:badgetitle", "field:ridgelabel", "field:favorite"} & ev, row
    stored = PS.Side(P.load(dbs[0])).fields("TrailBadgeState")
    other = PS.Side(P.load(dbs[1])).fields("com.camp.badge.PathBadgeState")
    assert len(stored & other) < PS.MIN_FIELDS          # nested header fields are required


def test_trio_pairs_effect_with_event(dbs):
    res = P.parity(*dbs, structure=True)
    m = {r["symbol"]: r for r in res["matched"]}
    assert m["RidgeProcessor"]["target"] == "com.camp.ridge.RidgeViewModel"
    assert m["RidgeProcessor.State"]["target"] == "com.camp.ridge.RidgeViewModel.State"
    assert m["RidgeProcessor.Action"]["target"] == "com.camp.ridge.RidgeViewModel.Action"
    effect = m["RidgeProcessor.Effect"]
    assert effect["target"] == "com.camp.ridge.RidgeViewModel.Event", effect
    assert effect["confidence"] == "fields" and "trio:effect" in effect["evidence"], effect


def test_generic_fields_do_not_pair_unrelated_types(dbs):
    res = P.parity(*dbs, structure=True)
    m = {r["symbol"]: r["target"] for r in res["matched"]}
    missing = {r["symbol"] for r in res["missing"]}
    # two UI states that only share generic id / title / name stay missing
    assert m.get("ShelfCardState") != "com.camp.crate.BinCardState"
    assert "ShelfCardState" in missing
