"""`cg doctor <root>` Gradle convention plugins and version-catalog Kotlin versions (#98)."""
from cg_code_graph.doctor import report
from cg_code_graph.plugins.kotlin.exact import android_modules, kotlin_version


def test_kotlin_version_from_module_build_file(tmp_path):
    (tmp_path / "settings.gradle.kts").write_text('include(":app")\n')
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "build.gradle.kts").write_text(
        'plugins { id("org.jetbrains.kotlin.android") version "2.1.20" }\n')
    (tmp_path / "app" / "A.kt").write_text("fun a() {}\n")
    assert kotlin_version(tmp_path) == (2, 1, 20)
    row = [x for x in report(tmp_path)["project"] if x["language"] == "kotlin"][0]
    assert row["ok"] and "Kotlin 2.1.20" in row["what"]
    assert "not declared" not in row["what"]


def test_kotlin_version_from_catalog_alias(tmp_path):
    (tmp_path / "settings.gradle.kts").write_text('include(":app")\n')
    (tmp_path / "build.gradle.kts").write_text("plugins { alias(libs.plugins.kotlin.android) apply false }\n")
    (tmp_path / "gradle").mkdir()
    (tmp_path / "gradle" / "libs.versions.toml").write_text(
        '[versions]\nkotlin = "2.2.10"\n\n'
        '[plugins]\nkotlin-android = { id = "org.jetbrains.kotlin.android", version.ref = "kotlin" }\n')
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "build.gradle.kts").write_text("plugins { alias(libs.plugins.kotlin.android) }\n")
    (tmp_path / "app" / "A.kt").write_text("fun a() {}\n")
    assert kotlin_version(tmp_path) == (2, 2, 10)
    row = [x for x in report(tmp_path)["project"] if x["language"] == "kotlin"][0]
    assert "Kotlin 2.2.10" in row["what"]


def test_kotlin_version_from_catalog_plugin_inline_version(tmp_path):
    (tmp_path / "gradle").mkdir()
    (tmp_path / "gradle" / "libs.versions.toml").write_text(
        '[plugins]\nkotlin-jvm = { id = "org.jetbrains.kotlin.jvm", version = "2.0.21" }\n')
    (tmp_path / "build.gradle.kts").write_text("plugins { alias(libs.plugins.kotlin.jvm) }\n")
    assert kotlin_version(tmp_path) == (2, 0, 21)


def test_doctor_recognises_convention_plugin_android_modules(tmp_path):
    (tmp_path / "settings.gradle.kts").write_text('include(":app")\ninclude(":core")\n')
    (tmp_path / "gradle").mkdir()
    (tmp_path / "gradle" / "libs.versions.toml").write_text(
        '[plugins]\n'
        'android-application = { id = "com.android.application", version = "8.7.0" }\n'
        'nowinandroid-android-library = { id = "nowinandroid.android.library", version = "1.0" }\n'
        'kotlin-android = { id = "org.jetbrains.kotlin.android", version = "2.1.0" }\n')
    logic = tmp_path / "build-logic" / "convention"
    logic.mkdir(parents=True)
    (logic / "nowinandroid.android.library.gradle.kts").write_text(
        'plugins { id("com.android.library") }\n')
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "build.gradle.kts").write_text(
        "plugins {\n  alias(libs.plugins.android.application)\n  alias(libs.plugins.kotlin.android)\n}\n")
    (tmp_path / "app" / "A.kt").write_text("fun a() {}\n")
    (tmp_path / "core").mkdir()
    (tmp_path / "core" / "build.gradle.kts").write_text(
        "plugins { alias(libs.plugins.nowinandroid.android.library) }\n")
    (tmp_path / "core" / "B.kt").write_text("fun b() {}\n")
    (tmp_path / "server").mkdir()
    (tmp_path / "server" / "build.gradle.kts").write_text('plugins { kotlin("jvm") }\n')
    assert android_modules(tmp_path) == ["app", "core"]
    row = [x for x in report(tmp_path)["project"] if x["language"] == "kotlin"][0]
    assert "Android modules (convention plugins included):" in row["what"]
    assert "app" in row["what"] and "core" in row["what"]
    assert "Kotlin 2.1.0" in row["what"]
