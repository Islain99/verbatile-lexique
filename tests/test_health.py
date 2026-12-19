# Tests du squelette d'API. Sans DATABASE_URL, la base est « disabled » ;
# avec TEST_DATABASE_URL, on vérifie la connexion réelle et les extensions.
import importlib
import os

import pytest
from fastapi.testclient import TestClient


def _client(monkeypatch, database_url: str) -> TestClient:
    monkeypatch.setenv("DATABASE_URL", database_url)
    import app.config
    app.config.get_settings.cache_clear()
    import app.db
    import app.main
    importlib.reload(app.db)
    importlib.reload(app.main)
    return TestClient(app.main.app)


def test_async_url_conversion():
    from app.config import async_database_url
    assert async_database_url("postgresql://u:p@h/db") == "postgresql+asyncpg://u:p@h/db"
    assert async_database_url("postgres://u:p@h/db") == "postgresql+asyncpg://u:p@h/db"


def test_health_without_database(monkeypatch):
    client = _client(monkeypatch, "")
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["database"] == "disabled"


@pytest.mark.skipif(not os.getenv("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL non défini")
def test_health_with_database(monkeypatch):
    client = _client(monkeypatch, os.environ["TEST_DATABASE_URL"])
    body = client.get("/health").json()
    assert body["database"] == "ok"
    assert body["extensions"] == {"pg_trgm": True, "unaccent": True}


def test_cors_allows_configured_origin_only(monkeypatch):
    monkeypatch.setenv("ALLOWED_ORIGINS", "https://verbatile.example")
    client = _client(monkeypatch, "")
    ok = client.get("/health", headers={"Origin": "https://verbatile.example"})
    ko = client.get("/health", headers={"Origin": "https://autre.example"})
    assert ok.headers.get("access-control-allow-origin") == "https://verbatile.example"
    assert "access-control-allow-origin" not in ko.headers
