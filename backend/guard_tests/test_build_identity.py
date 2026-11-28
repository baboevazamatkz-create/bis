"""Identity is package-local and never inferred from an installed checkout."""
import json
from pathlib import Path

from fastapi.testclient import TestClient

from bis.build_info import normalize, read_build


def test_unknown_and_strict_public_schema():
    assert normalize(None) == dict(sha=None, built_at=None, release=None, dirty=None)
    assert normalize({"sha": "latest", "built_at": "today", "release": "C:/secret", "dirty": "false",
                      "secret": "redacted"}) == normalize(None)
    known = normalize({"sha": "a" * 40, "built_at": "2026-11-29T12:00:00Z", "release": "trial-1",
                       "dirty": True, "secret": "hidden"})
    assert known == dict(sha="a" * 40, built_at="2026-11-29T12:00:00+00:00", release="trial-1", dirty=True)


def test_package_local_metadata_survives_cwd_and_environment(monkeypatch, tmp_path):
    import bis.build_info as module

    package = tmp_path / "package"
    package.mkdir()
    (package / "_build.json").write_text(json.dumps(dict(sha="b" * 40, built_at="2026-11-29T12:00:00Z",
                                                        release="checked", dirty=False)))
    monkeypatch.setattr(module, "files", lambda _: package)
    monkeypatch.setenv("GITHUB_SHA", "c" * 40)
    monkeypatch.chdir(tmp_path)
    assert read_build()["sha"] == "b" * 40
    (package / "_build.json").write_text("{corrupt")
    assert read_build() == normalize(None)


def test_endpoint_is_read_only_and_uncacheable(monkeypatch):
    import bis.build_info as module
    from bis.app import create_app

    monkeypatch.setenv("BIS_SECRET_KEY", "unique-local-test-secret-with-enough-characters")
    monkeypatch.delenv("BIS_AUTO_LOGIN", raising=False)
    from bis.config import get_settings

    get_settings.cache_clear()
    metadata = normalize(dict(sha="a" * 40, built_at="2026-11-29T12:00:00Z", release="test", dirty=False))
    monkeypatch.setattr(module, "read_build", lambda: metadata)
    try:
        client = TestClient(create_app())
        response = client.get("/api/version", headers={"If-None-Match": "previous"})
        assert response.status_code == 200
        assert response.json() == metadata
        assert "no-store" in response.headers["Cache-Control"]
        assert client.post("/api/version").status_code == 405
    finally:
        get_settings.cache_clear()


def test_build_origin_rejects_parent_repository(monkeypatch, tmp_path):
    import importlib.util

    spec = importlib.util.spec_from_file_location("build_metadata", Path(__file__).parents[1] / "build_metadata.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module.subprocess, "check_output", lambda *a, **kw: str(tmp_path).encode() if not kw.get("text") else str(tmp_path))
    backend = tmp_path / "other" / "backend"
    backend.mkdir(parents=True)
    assert module.metadata(backend)["sha"] is None
