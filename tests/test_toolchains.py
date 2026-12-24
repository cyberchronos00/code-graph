"""User-directory JDK / scip-java / swiftly setup (#98): hermetic, downloads are stubbed."""
import json
import os
from pathlib import Path

from cg_code_graph import toolchains as T


def test_setup_kotlin_uses_stub_downloads(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    monkeypatch.setattr(T.Path, "home", staticmethod(lambda: tmp_path / "home"))
    monkeypatch.delenv("JAVA_HOME", raising=False)

    def fake_download(url, dest):
        dest.parent.mkdir(parents=True, exist_ok=True)
        if "adoptium" in url and url.endswith("hotspot") or "assets/latest" in url:
            dest.write_text(json.dumps([{
                "binary": {"package": {"link": "https://example.test/jdk.tar.gz",
                                       "checksum": "", "name": "jdk.tar.gz"}}
            }]))
            return
        dest.write_bytes(b"not-a-real-archive")

    monkeypatch.setattr(T, "download", fake_download)
    monkeypatch.setattr(T, "install_user_jdk", lambda feature=21: None)
    monkeypatch.setattr(T, "find_cs", lambda: None)
    monkeypatch.setattr(T, "install_coursier", lambda: None)
    monkeypatch.setattr(T, "install_scip_java_launcher", lambda ver: tmp_path / f"scip-java-{ver}")
    monkeypatch.setattr("cg_code_graph.plugins.kotlin.exact.find_java", lambda: None)
    monkeypatch.setattr("cg_code_graph.plugins.kotlin.exact.scip_java_candidates", lambda: [])
    rc = T.setup_kotlin(quiet=True)
    assert rc == 0


def test_setup_swift_fallback_when_swiftly_unavailable(monkeypatch, capsys):
    monkeypatch.setattr("cg_code_graph.plugins.swift.exact.find_swift", lambda: None)
    monkeypatch.setattr(T, "swiftly_swift", lambda: None)
    monkeypatch.setattr(T, "find_swiftly", lambda: None)
    monkeypatch.setattr(T, "install_swiftly", lambda: None)
    monkeypatch.setattr(T.platform, "system", lambda: "Linux")
    rc = T.setup_swift(quiet=True)
    assert rc == 1
    err = capsys.readouterr().err
    assert "swiftly is unavailable" in err and "Heuristic" in err


def test_user_jdk_home_reads_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_CACHE", str(tmp_path / "cache"))
    jdk = tmp_path / "cache" / "tools" / "jdk-21" / "bin"
    jdk.mkdir(parents=True)
    java = jdk / "java"
    java.write_text("#!/bin/sh\n")
    java.chmod(0o755)
    assert T.find_user_java() == str(java)
    assert (tmp_path / "cache" / "tools" / "jdk-21" / ".last_used").is_file()
