# Tests de l'API de lecture /v1 (phase 4).
# Sans base : graphie, anagrammes, limite de débit, 503.
# Avec TEST_DATABASE_URL (base migrée) : import de l'échantillon puis toutes les routes.
import asyncio
import importlib
import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))
FIX = ROOT / "tests" / "fixtures"


# ── Sans base ──────────────────────────────────────────────────────────────

def test_game_key_matches_pipeline():
    import normalize
    from app.text import game_key
    for raw in ("Élève", "cœur", "Straße", "arc-en-ciel", "", "ÇA", "naïf"):
        assert game_key(raw) == normalize.game_key(raw), raw


def test_anagram_finder():
    from app.anagrams import AnagramIndex
    idx = AnagramIndex()
    idx.by_alpha["fr"] = {
        "CEHIN": [("CHIEN", 10), ("NICHE", 10)],
        "EINS": [("NIES", 4)],
        "HI": [("HI", 5)],
        "CEHINS": [("CHIENS", 11)],
    }
    forms = lambda res: [r[0] for r in res]  # noqa: E731
    assert forms(idx.find("fr", "NICHE", 0, sub=False)) == ["CHIEN", "NICHE"]
    assert forms(idx.find("fr", "CHIEN", 0, sub=True)) == ["CHIEN", "NICHE", "HI"]
    assert idx.find("fr", "CHIEN", 1, sub=False) == [("CHIENS", 10, "S")]
    assert idx.find("fr", "CHI", 2, sub=False) == [("CHIEN", 8, "EN"), ("NICHE", 8, "EN")]
    assert "NIES" in forms(idx.find("fr", "NIE", 1, sub=True))


def test_letter_points_match_pipeline():
    import game_data
    import app.anagrams
    assert app.anagrams.LETTER_POINTS == game_data.LETTER_POINTS


def test_rate_limit_refuses_after_quota():
    from app.ratelimit import RateLimitMiddleware
    rl = RateLimitMiddleware(app=None, per_minute=60, burst=0)
    for _ in range(60):
        assert rl._take("1.2.3.4", 100.0) == 0
    assert rl._take("1.2.3.4", 100.0) > 0
    assert rl._take("5.6.7.8", 100.0) == 0
    assert rl._take("1.2.3.4", 102.0) == 0          # deux secondes : deux jetons rendus


def _client(monkeypatch, database_url: str, rate: int = 0) -> TestClient:
    """Toujours utiliser en gestionnaire de contexte (`with _client(...) as client:`) :
    sinon les connexions asyncpg passent d'une boucle d'événements à l'autre."""
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", str(rate))
    import app.config
    app.config.get_settings.cache_clear()
    import app.db
    import app.main
    importlib.reload(app.db)
    importlib.reload(app.main)
    return TestClient(app.main.app)


def test_rate_limit_answers_429_with_cors(monkeypatch):
    monkeypatch.setenv("ALLOWED_ORIGINS", "https://verbatile.example")
    headers = {"X-Forwarded-For": "9.9.9.9", "Origin": "https://verbatile.example"}
    with _client(monkeypatch, "", rate=1) as client:
        responses = [client.get("/v1/meta", headers=headers) for _ in range(25)]
        last = responses[-1]
        assert last.status_code == 429
        assert "retry-after" in last.headers
        assert last.headers.get("access-control-allow-origin") == "https://verbatile.example"
        assert client.get("/health", headers=headers).status_code == 200


def test_without_database_answers_503(monkeypatch):
    with _client(monkeypatch, "") as client:
        assert client.get("/v1/fr/words/chat").status_code == 503


# ── Avec base ──────────────────────────────────────────────────────────────

needs_db = pytest.mark.skipif(not os.getenv("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL non défini")


async def _q(sql, *args):
    import asyncpg
    conn = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
    try:
        return await conn.fetch(sql, *args)
    finally:
        await conn.close()


def q(sql, *args):
    return asyncio.run(_q(sql, *args))


@pytest.fixture(scope="module")
def loaded_db():
    if not os.getenv("TEST_DATABASE_URL"):
        pytest.skip("TEST_DATABASE_URL non défini")
    import run_import
    q("TRUNCATE examples, senses, pronunciations, inflections, lemmas, game_forms, dataset_versions, "
      "sources, editorial_changes RESTART IDENTITY CASCADE")
    saved_url = os.environ.get("DATABASE_URL")
    saved_pct = run_import.MIN_LINKED_PCT
    os.environ["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]
    run_import.MIN_LINKED_PCT = 50.0
    try:
        assert run_import.main(["draft", "--lang", "fr", "--game-list", str(FIX / "game_sample.txt"),
                                "--wiktionary", str(FIX / "wiktionary_sample.jsonl"),
                                "--lexique", str(FIX / "lexique_sample.tsv"),
                                "--out", str(ROOT / "reports" / "test-api")]) == 0
        assert run_import.main(["publish", "--lang", "fr", "--sample-reviewed"]) == 0
    finally:
        run_import.MIN_LINKED_PCT = saved_pct
        if saved_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = saved_url
    chat = q("SELECT id FROM lemmas WHERE lemma = 'chat' AND pos = 'noun'")[0]["id"]
    q("""INSERT INTO senses (lemma_id, rank, definition, tags, topics, origin, status)
         VALUES ($1, 9, 'Brouillon IA secret.', '{}', '{}', 'ai_draft', 'pending_review')""", chat)
    yield


@pytest.fixture
def api(monkeypatch, loaded_db):
    with _client(monkeypatch, os.environ["TEST_DATABASE_URL"]) as client:
        yield client


def _forms(body):
    return [f["form"] for f in body["forms"]]


@needs_db
def test_word(api):
    body = api.get("/v1/fr/words/élève").json()
    assert body["form"] == "ELEVE" and body["valid"] and body["points"] == 8
    lemmas = {(l["lemma"], l["pos"]): l for l in body["lemmas"]}
    assert set(lemmas) == {("élève", "noun"), ("élevé", "adj")}
    eleve = lemmas[("élève", "noun")]
    assert eleve["definitions"]
    assert eleve["source"]["license"].startswith("CC BY-SA")
    assert eleve["source"]["url"].startswith("https://fr.wiktionary.org/wiki/")

    body = api.get("/v1/fr/words/mangeaient").json()
    assert [(l["lemma"], l["pos"], l["method"]) for l in body["lemmas"]] == [("manger", "verb", "form_of")]
    assert api.get("/v1/fr/words/xyzzy").json()["valid"] is False
    assert api.get("/v1/fr/words/arc-en-ciel").status_code == 422
    assert api.get("/v1/de/words/chat").status_code == 422


@needs_db
def test_lemma_sheet(api):
    chat_id = api.get("/v1/fr/words/chats").json()["lemmas"][0]["id"]
    body = api.get(f"/v1/fr/lemmas/{chat_id}").json()
    assert body["lemma"] == "chat"
    assert all(s["definition"] != "Brouillon IA secret." for s in body["senses"])
    assert {f["form"] for f in body["forms"]} == {"CHATS"}
    assert api.get("/v1/fr/lemmas/999999").status_code == 404


@needs_db
def test_search(api):
    assert _forms(api.get("/v1/fr/search", params={"q": "mang", "mode": "prefix"}).json()) == ["MANGER", "MANGEAIENT"]
    assert _forms(api.get("/v1/fr/search", params={"q": "es", "mode": "suffix"}).json()) == ["ELEVES"]
    assert _forms(api.get("/v1/fr/search", params={"q": "?lev?", "mode": "pattern"}).json()) == ["ELEVE"]
    assert _forms(api.get("/v1/fr/search", params={"q": "m*t", "mode": "pattern"}).json()) == ["MANGEAIENT"]
    body = api.get("/v1/fr/search", params={"q": "félin", "mode": "definition"}).json()
    assert [l["lemma"] for l in body["lemmas"]] == ["chat"]
    body = api.get("/v1/fr/search", params={"q": "Brouillon IA secret", "mode": "definition"}).json()
    assert body["lemmas"] == []
    assert api.get("/v1/fr/search", params={"q": "ma", "page": 21}).status_code == 422


@needs_db
def test_anagrams(api):
    body = api.get("/v1/fr/anagrams", params={"letters": "REGNAM", "mode": "exact"}).json()
    assert [r["form"] for r in body["results"]] == ["MANGER"]
    body = api.get("/v1/fr/anagrams", params={"letters": "EELV?", "mode": "exact"}).json()
    assert [(r["form"], r["points"], r["blanks"]) for r in body["results"]] == [("ELEVE", 7, "E")]
    assert api.get("/v1/fr/anagrams", params={"letters": "AB???"}).status_code == 422


@needs_db
def test_lists(api):
    assert _forms(api.get("/v1/fr/lists/with-z").json()) == ["ZYTHUM"]
    assert api.get("/v1/fr/lists/everything").status_code == 404


@needs_db
def test_meta(api):
    body = api.get("/v1/meta").json()
    assert body["languages"][0]["language"] == "fr"
    assert body["languages"][0]["version"] == 1
    assert "wiktionnaire-fr" in {s["code"] for s in body["sources"]}
    assert body["data_license"]["name"] == "CC BY-SA 4.0"
