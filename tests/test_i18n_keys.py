"""Localization and resource-key tracking (#312). Hermetic fixtures, no network."""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from cg_code_graph.indexer import index_project
from cg_code_graph.l10n import _arb, _php_array_keys, _php_catalog, _yaml_catalog

ROOT = Path(__file__).resolve().parents[1]
G = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]


def _write(root: Path, files: dict) -> Path:
    for rel, body in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    return root


def _index(tmp: Path, files: dict, name: str = "i18n"):
    root = _write(tmp / name, files)
    db = tmp / f"{name}.db"
    stats = index_project(root, db, name)
    return root, db, stats


def _nodes(db) -> dict:
    con = sqlite3.connect(db)
    rows = {r[0]: (r[1], r[2], json.loads(r[3] or "{}"))
            for r in con.execute("SELECT id, file, line, attrs FROM nodes WHERE kind='i18n'")}
    con.close()
    return rows


def _edges(db) -> list:
    con = sqlite3.connect(db)
    rows = list(con.execute("SELECT src, dst, file, line, attrs FROM edges WHERE kind='USES_I18N'"))
    con.close()
    return rows


def _vias(db, key: str) -> set[str]:
    out = set()
    for _src, dst, _file, _line, attrs in _edges(db):
        if dst == f"i18n:{key}":
            out.add(json.loads(attrs or "{}").get("via"))
    return out


JSON_YAML = {
    "package.json": '{"name":"web"}\n',
    "locales/en.json": '{\n  "orders": {\n    "submit": "Submit",\n    "cancel": "Cancel"\n  },\n  "orphan.json": "Idle"\n}\n',
    "locales/es.json": '{\n  "orders": {\n    "submit": "Enviar"\n  }\n}\n',
    "i18n/en.yaml": "nav:\n  home: Home\n  away: Away\n",
    "src/app.js": (
        "export function submitLabel() {\n"
        "  return t('orders.submit');\n"
        "}\n"
        "export function cancelLabel() {\n"
        "  return $t('orders.cancel');\n"
        "}\n"
        "export function home() {\n"
        "  return i18n.t('nav.home');\n"
        "}\n"
        "export function missing() {\n"
        "  return t('orders.gone');\n"
        "}\n"
        "export function intl(fmt) {\n"
        "  return fmt.formatMessage({ id: 'nav.away' });\n"
        "}\n"
        "export function ns() {\n"
        "  return useTranslations()('orders.submit');\n"
        "}\n"
    ),
}


def test_php_array_parser_flattens_and_skips_noise():
    text = "<?php\nreturn [\n  'welcome' => 'Hi',\n  'nested' => [\n    'key' => 'V',\n  ],\n];\n"
    assert _php_array_keys(text) == [("welcome", 3), ("nested.key", 5)]
    rows = dict(_php_catalog("lang/en/messages.php", text))
    assert "messages.welcome" in rows and rows["messages.welcome"]["locale"] == "en"
    assert "messages.nested.key" in rows


def test_arb_skips_metadata():
    text = '{\n  "@@locale": "en",\n  "helloWorld": "Hello",\n  "@helloWorld": {"description": "x"}\n}\n'
    keys = [k for k, _ in _arb("lib/l10n/app_en.arb", text)]
    assert keys == ["helloWorld"]


def test_yaml_catalog_lines():
    rows = dict(_yaml_catalog("i18n/en.yaml", "nav:\n  home: Home\n"))
    assert rows["nav.home"]["line"] == 2 and rows["nav.home"]["format"] == "yaml"


def test_json_yaml_keys_uses_missing_and_orphaned(tmp_path):
    from cg_code_graph.core.store import GraphStore
    from cg_code_graph import query

    _root, db, stats = _index(tmp_path, JSON_YAML, "jy")
    assert stats["l10n"]["keys"] >= 4
    rows = _nodes(db)
    assert rows["i18n:orders.submit"][0] == "locales/en.json"
    assert "es" in (rows["i18n:orders.cancel"][2].get("missing_locales") or [])
    assert rows["i18n:orders.gone"][2].get("missing") is True
    assert rows["i18n:orphan.json"][2].get("orphaned") is True
    assert "t()" in _vias(db, "orders.submit")
    assert "$t()" in _vias(db, "orders.cancel")
    assert "t()" in _vias(db, "nav.home")
    assert "formatMessage" in _vias(db, "nav.away")
    assert "useTranslations()" in _vias(db, "orders.submit")

    st = GraphStore(db)
    found = query.search(st, "orders.submit")
    assert any(n["id"] == "i18n:orders.submit" for n in found["nodes"])
    gone = next(n for n in query.search(st, "orders.gone")["nodes"] if n["id"] == "i18n:orders.gone")
    assert gone["i18n"]["missing"] is True
    idle = next(n for n in query.search(st, "orphan.json")["nodes"] if n["id"] == "i18n:orphan.json")
    assert idle["i18n"]["orphaned"] is True
    impact = query.impact(st, "i18n:orders.submit")
    callers = {c["id"] for c in impact["callers"]}
    assert any("submitLabel" in c or "app.js" in c for c in callers)

    cli = subprocess.run([sys.executable, "-m", "cg_code_graph.cli", "search", "orders.gone", "--db", str(db)],
                         capture_output=True, text=True, cwd=ROOT)
    assert "undefined" in cli.stdout
    node = subprocess.run([sys.executable, "-m", "cg_code_graph.cli", "node", "i18n:orphan.json", "--db", str(db)],
                          capture_output=True, text=True, cwd=ROOT)
    assert "orphaned" in node.stdout
    missing_node = subprocess.run(
        [sys.executable, "-m", "cg_code_graph.cli", "node", "i18n:orders.gone", "--db", str(db)],
        capture_output=True, text=True, cwd=ROOT)
    assert "missing: referenced in code" in missing_node.stdout


ANDROID = {
    "settings.gradle": "rootProject.name = 'app'\n",
    "app/src/main/res/values/strings.xml": (
        "<resources>\n"
        '  <string name="order_submit">Submit</string>\n'
        '  <plurals name="order_count">\n'
        '    <item quantity="one">%d order</item>\n'
        "  </plurals>\n"
        '  <string name="unused_label">Idle</string>\n'
        "</resources>\n"
    ),
    "app/src/main/res/values-es/strings.xml": (
        "<resources>\n"
        '  <string name="order_submit">Enviar</string>\n'
        "</resources>\n"
    ),
    "app/src/main/kotlin/Labels.kt": (
        "fun submit() = R.string.order_submit\n"
        "fun count() = R.plurals.order_count\n"
        "fun compose() = stringResource(R.string.order_submit)\n"
    ),
    "app/src/main/res/layout/row.xml": '<TextView android:text="@string/order_submit" />\n',
}


def test_android_strings_and_plurals(tmp_path):
    _root, db, _stats = _index(tmp_path, ANDROID, "and")
    rows = _nodes(db)
    assert "i18n:order_submit" in rows and "i18n:order_count" in rows
    assert rows["i18n:unused_label"][2].get("orphaned") is True
    assert "es" in (rows["i18n:order_count"][2].get("missing_locales") or [])
    vias = _vias(db, "order_submit")
    assert {"R.string", "@string"} <= vias
    assert "R.plurals" in _vias(db, "order_count")


APPLE = {
    "Package.swift": "// swift-tools-version:5.9\n",
    "Resources/Localizable.xcstrings": json.dumps({
        "sourceLanguage": "en",
        "strings": {
            "orders.submit": {"localizations": {"en": {"stringUnit": {"value": "Submit"}},
                                                "es": {"stringUnit": {"value": "Enviar"}}}},
            "orders.idle": {"localizations": {"en": {"stringUnit": {"value": "Idle"}}}},
        },
    }, indent=2),
    "Resources/en.lproj/Localizable.strings": '"orders.note" = "Note";\n',
    "Sources/OrderView.swift": (
        'Text("orders.submit")\n'
        'let a = String(localized: "orders.submit")\n'
        'let b = NSLocalizedString("orders.note", comment: "")\n'
        'let c = LocalizedStringKey("orders.submit")\n'
    ),
}


def test_apple_strings_and_xcstrings(tmp_path):
    _root, db, _stats = _index(tmp_path, APPLE, "ios")
    rows = _nodes(db)
    assert "i18n:orders.submit" in rows
    assert rows["i18n:orders.idle"][2].get("orphaned") is True
    vias = _vias(db, "orders.submit")
    assert "LocalizedStringKey" in vias
    assert "String(localized:)" in vias
    assert "NSLocalizedString" in _vias(db, "orders.note")


FLUTTER = {
    "pubspec.yaml": "name: demo\n",
    "lib/l10n/app_en.arb": '{\n  "@@locale": "en",\n  "helloWorld": "Hello",\n  "@helloWorld": {},\n  "idleKey": "Idle"\n}\n',
    "lib/l10n/app_es.arb": '{\n  "@@locale": "es",\n  "helloWorld": "Hola"\n}\n',
    "lib/main.dart": (
        "Widget build(context) {\n"
        "  final l10n = AppLocalizations.of(context)!;\n"
        "  return Text(l10n.helloWorld);\n"
        "}\n"
        "String title(context) => AppLocalizations.of(context)!.helloWorld;\n"
        "String easy() => 'helloWorld'.tr();\n"
    ),
}


def test_flutter_arb_and_lookups(tmp_path):
    _root, db, _stats = _index(tmp_path, FLUTTER, "fl")
    rows = _nodes(db)
    assert "i18n:helloWorld" in rows
    assert "i18n:@helloWorld" not in rows
    assert rows["i18n:idleKey"][2].get("orphaned") is True
    vias = _vias(db, "helloWorld")
    assert "l10n" in vias or "AppLocalizations" in vias
    assert ".tr()" in vias


PHP = {
    "composer.json": '{"name":"acme/app"}\n',
    "lang/en/messages.php": "<?php\nreturn [\n  'welcome' => 'Welcome',\n  'bye' => 'Bye',\n];\n",
    "lang/es/messages.php": "<?php\nreturn [\n  'welcome' => 'Bienvenido',\n];\n",
    "resources/views/home.blade.php": "<h1>{{ __('messages.welcome') }}</h1>\n<p>@lang('messages.welcome')</p>\n",
    "app/Http/Home.php": "<?php\nfunction title() { return trans('messages.welcome'); }\n",
}


def test_php_laravel_lang_files(tmp_path):
    _root, db, _stats = _index(tmp_path, PHP, "php")
    rows = _nodes(db)
    assert "i18n:messages.welcome" in rows
    assert rows["i18n:messages.bye"][2].get("orphaned") is True
    vias = _vias(db, "messages.welcome")
    assert "__()" in vias and "@lang()" in vias and "trans()" in vias


PY_I18N = {
    "pyproject.toml": '[project]\nname = "p"\nversion = "0"\n',
    "locales/en.json": '{"hello": "Hello", "idle": "Idle"}\n',
    "app/views.py": (
        "from django.utils.translation import gettext as _\n"
        "def title():\n"
        "    return _('hello')\n"
        "def other():\n"
        "    return gettext('hello')\n"
    ),
    "app/noise.py": "def _(x):\n    return x\n\ndef f():\n    return _('not_a_key')\n",
}


def test_python_gettext_is_conservatively_scoped(tmp_path):
    _root, db, _stats = _index(tmp_path, PY_I18N, "py")
    rows = _nodes(db)
    assert "i18n:hello" in rows
    assert "i18n:not_a_key" not in rows
    assert "i18n:idle" in rows and rows["i18n:idle"][2].get("orphaned") is True
    vias = _vias(db, "hello")
    assert "_()" in vias and "gettext()" in vias


def test_no_catalogs_does_not_invent_missing_keys(tmp_path):
    files = {
        "package.json": '{"name":"bare"}\n',
        "src/app.js": "export function label() { return t('orders.submit'); }\n",
    }
    _root, db, stats = _index(tmp_path, files, "bare")
    assert "l10n" not in stats or stats.get("l10n", {}).get("keys", 0) == 0
    assert _nodes(db) == {}


def test_pack_includes_i18n_key(tmp_path):
    from cg_code_graph.core.store import GraphStore
    from cg_code_graph.pack import pack

    root, db, _stats = _index(tmp_path, JSON_YAML, "packi")
    st = GraphStore(str(db))
    res = pack(st, target="src/app.js#submitLabel", budget=4000, root=str(root))
    blob = res.get("markdown") or json.dumps(res)
    assert "orders.submit" in blob or "i18n:orders.submit" in blob
    packed = pack(st, target="i18n:orders.submit", budget=4000, root=str(root))
    text = packed.get("markdown") or json.dumps(packed)
    assert "orders.submit" in text
    assert "submitLabel" in text or "app.js" in text


pytestmark_git = pytest.mark.skipif(not shutil.which("git"), reason="git not installed")


def _git(repo: Path, *args):
    subprocess.run(["git", "-C", str(repo), *G, *args], check=True, capture_output=True)


def _cg(cwd, *args):
    e = {**os.environ, "PYTHONPATH": str(ROOT)}
    e.pop("CG_OVERLAY", None)
    return subprocess.run([sys.executable, "-m", "cg_code_graph.cli", *map(str, args)],
                          cwd=cwd, capture_output=True, text=True, env=e)


@pytestmark_git
def test_check_diff_missing_and_removed_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    files = {
        "package.json": '{"name":"gate"}\n',
        ".gitignore": "out/\n",
        "locales/en.json": '{\n  "keep": "Keep",\n  "drop": "Drop"\n}\n',
        "src/app.js": "export function label() {\n  return t('keep');\n}\nexport function drop() {\n  return t('drop');\n}\n",
    }
    repo = _write(tmp_path / "gate", files)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "A")
    (repo / "out").mkdir()
    index_project(repo, repo / "out/graph.db", "gate")

    (repo / "src/app.js").write_text(
        "export function label() {\n  return t('keep');\n}\n"
        "export function drop() {\n  return t('drop');\n}\n"
        "export function gone() {\n  return t('missing.key');\n}\n",
        encoding="utf-8")
    p = _cg(repo, "check", "--diff", "--fail-on", "error", "--format", "json")
    data = json.loads(p.stdout)
    rules = {f["rule"] for f in data["findings"]}
    assert "missing_i18n_key" in rules, data["findings"]
    assert p.returncode == 1

    (repo / "src/app.js").write_text(files["src/app.js"], encoding="utf-8")
    (repo / "locales/en.json").write_text('{\n  "keep": "Keep"\n}\n', encoding="utf-8")
    p2 = _cg(repo, "check", "--diff", "--fail-on", "error", "--format", "json")
    data2 = json.loads(p2.stdout)
    rules2 = {f["rule"] for f in data2["findings"]}
    assert "removed_i18n_key" in rules2 or "missing_i18n_key" in rules2, data2["findings"]
    assert p2.returncode == 1


@pytestmark_git
def test_check_diff_silent_without_catalogs(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    files = {
        "package.json": '{"name":"bare"}\n',
        ".gitignore": "out/\n",
        "src/app.js": "export function label() {\n  return t('keep');\n}\n",
    }
    repo = _write(tmp_path / "bare", files)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "A")
    (repo / "out").mkdir()
    index_project(repo, repo / "out/graph.db", "bare")
    (repo / "src/app.js").write_text(
        "export function label() {\n  return t('keep');\n}\nexport function extra() {\n  return t('nope');\n}\n",
        encoding="utf-8")
    p = _cg(repo, "check", "--diff", "--fail-on", "error", "--format", "json")
    data = json.loads(p.stdout)
    assert not any(f["rule"].endswith("i18n_key") for f in data["findings"]), data["findings"]
