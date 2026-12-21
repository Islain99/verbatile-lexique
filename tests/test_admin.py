# Tests des routes d'administration /v1/admin (phase 7).
# Sans base : clé de service (503 / 401). Avec TEST_DATABASE_URL (base migrée) :
# orphelines, brouillons IA (faux client), relecture, rédaction, correction, puis
# nouvel import : le travail humain doit rester intact.
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.test_api import FIX, ROOT, _client, q

sys.path.insert(0, str(ROOT / "pipeline"))

KEY = "cle-de-test"
HEADERS = {"X-Service-Key": KEY, "X-Admin-User": "relecteur@verbatile.test"}


class FakeMessages:
    """Remplace client.beta.messages : une réponse par forme, sans appel réseau."""

    def __init__(self):
        self.calls = []
        self.refuse = set()

    async def parse(self, **kwargs):
        from app.ai_drafts import DraftProposal
        self.calls.append(kwargs)
        prompt = kwargs["messages"][0]["content"]
        if any(f in prompt for f in self.refuse):
            return SimpleNamespace(stop_reason="refusal", parsed_output=None, usage=None, model=kwargs["model"])
        if "ZYTHUM" in prompt:
            proposal = DraftProposal(lemma="zythum", pos="noun", gender="masculine",
                                     definitions=["Bière d'orge de l'Égypte ancienne.", "  "],
                                     confidence="medium", notes="Mot rare.")
        else:
            proposal = DraftProposal(lemma="pari", pos="noun", gender="masculine", features=["plural"],
                                     definitions=["Engagement sur une issue incertaine."], confidence="high")
        return SimpleNamespace(stop_reason="end_turn", parsed_output=proposal,
                               usage=SimpleNamespace(input_tokens=420, output_tokens=80), model=kwargs["model"])


@pytest.fixture
def fake_ai():
    from app import ai_drafts
    fake = FakeMessages()
    ai_drafts.set_client(SimpleNamespace(beta=SimpleNamespace(messages=fake)))
    yield fake
    ai_drafts.set_client(None)


# ── Sans base ──────────────────────────────────────────────────────────────

def test_admin_closed_without_key(monkeypatch):
    monkeypatch.setenv("LEXICON_SERVICE_KEY", "")
    with _client(monkeypatch, "") as client:
        assert client.get("/v1/admin/fr/report", headers=HEADERS).status_code == 503


def test_admin_refuses_wrong_key(monkeypatch):
    monkeypatch.setenv("LEXICON_SERVICE_KEY", KEY)
    with _client(monkeypatch, "") as client:
        assert client.get("/v1/admin/fr/report", headers={"X-Service-Key": "mauvaise"}).status_code == 401
        assert client.get("/v1/admin/fr/report").status_code == 401


def test_admin_not_rate_limited(monkeypatch):
    from app.ratelimit import RateLimitMiddleware
    rl = RateLimitMiddleware(app=None, per_minute=1)
    assert rl.exempt == "/v1/admin/"


def test_draft_for_uses_structured_output_and_fallback(fake_ai):
    import asyncio
    from app import ai_drafts
    proposal, model, usage = asyncio.run(ai_drafts.draft_for("fr", "ZYTHUM", ["zygote (noun)"]))
    assert proposal.lemma == "zythum" and proposal.definitions == ["Bière d'orge de l'Égypte ancienne."]
    assert model == "claude-opus-5-5" and usage == {"input": 420, "output": 80}
    call = fake_ai.calls[-1]
    assert call["output_format"] is ai_drafts.DraftProposal
    assert call["fallbacks"] == "default" and call["output_config"] == {"effort": "medium"}
    assert "zygote (noun)" in call["messages"][0]["content"]
    fake_ai.refuse.add("ZYTHUM")
    with pytest.raises(ai_drafts.DraftError):
        asyncio.run(ai_drafts.draft_for("fr", "ZYTHUM", []))


# ── Avec base ──────────────────────────────────────────────────────────────

def _import_fr():
    import run_import
    saved_url = os.environ.get("DATABASE_URL")
    saved_pct = run_import.MIN_LINKED_PCT
    os.environ["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]
    run_import.MIN_LINKED_PCT = 50.0
    try:
        assert run_import.main(["draft", "--lang", "fr", "--game-list", str(FIX / "game_sample.txt"),
                                "--wiktionary", str(FIX / "wiktionary_sample.jsonl"),
                                "--lexique", str(FIX / "lexique_sample.tsv"),
                                "--out", str(ROOT / "reports" / "test-admin")]) == 0
        assert run_import.main(["publish", "--lang", "fr", "--sample-reviewed"]) == 0
    finally:
        run_import.MIN_LINKED_PCT = saved_pct
        if saved_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = saved_url


@pytest.fixture
def admin(monkeypatch, fake_ai):
    if not os.getenv("TEST_DATABASE_URL"):
        pytest.skip("TEST_DATABASE_URL non défini")
    q("TRUNCATE definition_drafts, examples, senses, pronunciations, inflections, lemmas, game_forms, "
      "dataset_versions, sources, editorial_changes RESTART IDENTITY CASCADE")
    _import_fr()
    monkeypatch.setenv("LEXICON_SERVICE_KEY", KEY)
    with _client(monkeypatch, os.environ["TEST_DATABASE_URL"]) as client:
        yield client


def test_human_work_survives_reimport(admin, fake_ai):
    api = admin
    # Orphelines de l'échantillon
    body = api.get("/v1/admin/fr/orphans", headers=HEADERS).json()
    assert [f["form"] for f in body["forms"]] == ["PARIS", "ZYTHUM"]
    report = api.get("/v1/admin/fr/report", headers=HEADERS).json()
    assert report["orphans"] == 2 and report["game_forms"] == 8

    # Brouillon IA pour ZYTHUM : en attente, invisible du public
    body = api.post("/v1/admin/fr/drafts/generate", headers=HEADERS, json={"forms": ["zythum"]}).json()
    assert body["failed"] == [] and len(body["created"]) == 1
    draft = body["created"][0]
    assert draft["status"] == "pending" and draft["proposal"]["definitions"] == ["Bière d'orge de l'Égypte ancienne."]
    call = fake_ai.calls[-1]
    assert call["fallbacks"] == "default" and call["betas"] == ["server-side-fallback-2026-07-01"]
    assert api.get("/v1/fr/words/zythum").json()["lemmas"] == []
    # Un seul brouillon en attente par forme
    again = api.post("/v1/admin/fr/drafts/generate", headers=HEADERS, json={"forms": ["ZYTHUM"]}).json()
    assert again["created"] == [] and again["failed"] == []

    # Approbation : la fiche devient publique, reliée à la main, signée Verbatile
    ok = api.post(f"/v1/admin/drafts/{draft['id']}/approve", headers=HEADERS, json={"note": "Vérifié."}).json()
    assert ok["linked_existing"] is False and ok["lemma"]["status"] == "written"
    assert ok["lemma"]["senses"][0]["origin"] == "ai_draft"
    assert ok["lemma"]["senses"][0]["reviewed_by"] == "relecteur@verbatile.test"
    lemmas = api.get("/v1/fr/words/zythum").json()["lemmas"]
    assert [(l["lemma"], l["method"]) for l in lemmas] == [("zythum", "manual")]
    assert lemmas[0]["source"]["name"].startswith("Rédaction Verbatile")
    assert api.post(f"/v1/admin/drafts/{draft['id']}/approve", headers=HEADERS, json={}).status_code == 409

    # Refus du modèle : brouillon « failed », la forme pourra être reproposée
    fake_ai.refuse.add("PARIS")
    body = api.post("/v1/admin/fr/drafts/generate", headers=HEADERS, json={"forms": ["PARIS"]}).json()
    assert body["created"] == [] and body["failed"][0]["form"] == "PARIS"
    assert api.get("/v1/admin/fr/drafts", headers=HEADERS, params={"status": "failed"}).json()["total"] == 1

    # Nouveau brouillon, écarté par le relecteur
    fake_ai.refuse.clear()
    pending = api.post("/v1/admin/fr/drafts/generate", headers=HEADERS, json={}).json()["created"]
    assert [d["form"] for d in pending] == ["PARIS"]
    rejected = api.post(f"/v1/admin/drafts/{pending[0]['id']}/reject", headers=HEADERS,
                        json={"note": "Nom propre."}).json()
    assert rejected["status"] == "rejected"
    orphans = api.get("/v1/admin/fr/orphans", headers=HEADERS, params={"without_draft": True}).json()
    assert orphans["total"] == 0

    # Rédaction à la main : « pari », relié à PARIS
    created = api.post("/v1/admin/fr/lemmas", headers=HEADERS, json={
        "lemma": "pari", "pos": "noun", "gender": "masculine", "definitions": ["Engagement sur une issue incertaine."],
        "forms": ["paris"], "features": ["plural"], "reason": "Forme jouable sans fiche."}).json()
    assert created["status"] == "written"
    assert [l["lemma"] for l in api.get("/v1/fr/words/paris").json()["lemmas"]] == ["pari"]
    assert api.post("/v1/admin/fr/lemmas", headers=HEADERS, json={
        "lemma": "pari", "pos": "noun", "definitions": ["Doublon."]}).status_code == 409

    # Correction d'une fiche importée : « chat » passe à corrected
    chat_id = api.get("/v1/admin/fr/lemmas", headers=HEADERS, params={"q": "chat"}).json()["lemmas"][0]["id"]
    sheet = api.get(f"/v1/admin/fr/lemmas/{chat_id}", headers=HEADERS).json()
    first = sheet["senses"][0]
    fixed = api.put(f"/v1/admin/fr/lemmas/{chat_id}", headers=HEADERS, json={
        "senses": [{"id": first["id"], "definition": "Petit félin domestique (corrigé)."}],
        "reason": "Définition reformulée."}).json()
    assert fixed["status"] == "corrected"
    assert [s["definition"] for s in fixed["senses"] if s["status"] == "published"] == \
        ["Petit félin domestique (corrigé)."]
    history = api.get(f"/v1/admin/fr/lemmas/{chat_id}", headers=HEADERS).json()["history"]
    assert history[0]["author"] == "relecteur@verbatile.test"

    # Nouvel import complet : le travail humain reste en place
    _import_fr()
    chat = api.get("/v1/fr/words/chats").json()["lemmas"][0]
    assert chat["definitions"][0] == "Petit félin domestique (corrigé)."
    assert [l["lemma"] for l in api.get("/v1/fr/words/zythum").json()["lemmas"]] == ["zythum"]
    assert [l["lemma"] for l in api.get("/v1/fr/words/paris").json()["lemmas"]] == ["pari"]
    assert api.get("/v1/admin/fr/report", headers=HEADERS).json()["orphans"] == 0
