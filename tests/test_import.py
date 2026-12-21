# Import complet sur l'échantillon : brouillon, publication, protection du travail humain.
# Nécessite une base migrée : TEST_DATABASE_URL (alembic upgrade head déjà lancé).
import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))
FIX = ROOT / "tests" / "fixtures"

import game_data  # noqa: E402

pytestmark = pytest.mark.skipif(not os.getenv("TEST_DATABASE_URL"), reason="TEST_DATABASE_URL non défini")


def test_game_data():
    assert game_data.points("MANGER", "fr") == 8
    assert game_data.alphagram("CHIEN") == "CEHIN"
    h = game_data.hooks({"AIME", "AIMER", "LAIME", "AIMES"})
    assert h["AIME"] == ("L", "RS")


def _run(argv):
    import run_import
    return run_import.main(argv)


async def _q(sql, *args):
    import asyncpg
    conn = await asyncpg.connect(os.environ["TEST_DATABASE_URL"])
    try:
        return await conn.fetch(sql, *args)
    finally:
        await conn.close()


def q(sql, *args):
    return asyncio.run(_q(sql, *args))


@pytest.fixture(autouse=True)
def clean_db(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", os.environ.get("TEST_DATABASE_URL", ""))
    q("TRUNCATE examples, senses, pronunciations, inflections, lemmas, game_forms, dataset_versions, "
      "sources, editorial_changes RESTART IDENTITY CASCADE")
    yield


def draft(tmp_path):
    return _run(["draft", "--lang", "fr", "--game-list", str(FIX / "game_sample.txt"),
                 "--wiktionary", str(FIX / "wiktionary_sample.jsonl"),
                 "--lexique", str(FIX / "lexique_sample.tsv"), "--out", str(tmp_path / "rep")])


def test_draft_then_publish(tmp_path):
    # 6 formes reliées sur 8 (75 %) : sous le seuil de 95 %, le brouillon est rejeté
    assert draft(tmp_path) == 1
    assert q("SELECT status FROM dataset_versions")[0]["status"] == "rejected"
    assert q("SELECT count(*) AS n FROM lemmas")[0]["n"] == 0          # rien de publié
    report = (tmp_path / "rep" / "report.md").read_text(encoding="utf-8")
    assert "REJETÉE" in report


def test_publish_and_keep_human_work(tmp_path, monkeypatch):
    import run_import
    monkeypatch.setattr(run_import, "MIN_LINKED_PCT", 50.0)
    assert draft(tmp_path) == 0
    assert _run(["publish", "--lang", "fr"]) == 1                     # première fois : relecture exigée
    assert _run(["publish", "--lang", "fr", "--sample-reviewed"]) == 0

    forms = {r["form"]: r for r in q("SELECT * FROM game_forms")}
    assert forms["MANGER"]["points"] == 8
    assert len(forms) == 8
    lem = {(r["lemma"], r["pos"]): r for r in q("SELECT * FROM lemmas")}
    assert ("manger", "verb") in lem and lem[("manger", "verb")]["frequency_per_million"] == 300.2
    assert ("Paris", "name") not in lem
    eleve = q("""SELECT l.lemma FROM inflections i JOIN game_forms g ON g.id = i.game_form_id
                 JOIN lemmas l ON l.id = i.lemma_id WHERE g.form = 'ELEVE' ORDER BY 1""")
    assert [r["lemma"] for r in eleve] == ["élevé", "élève"]
    feats = q("""SELECT i.method, i.features FROM inflections i JOIN game_forms g ON g.id = i.game_form_id
                 WHERE g.form = 'MANGEAIENT'""")[0]
    assert feats["method"] == "form_of"
    # La flexion d'un verbe renvoie au verbe seulement, pas au nom « manger »
    mange = q("""SELECT l.pos FROM inflections i JOIN game_forms g ON g.id = i.game_form_id
                 JOIN lemmas l ON l.id = i.lemma_id WHERE g.form = 'MANGEAIENT'""")
    assert [r["pos"] for r in mange] == ["verb"]
    # « Chat » (majuscule) écarté quand « chat » existe
    chats = q("""SELECT l.lemma FROM inflections i JOIN game_forms g ON g.id = i.game_form_id
                 JOIN lemmas l ON l.id = i.lemma_id WHERE g.form = 'CHATS'""")
    assert [r["lemma"] for r in chats] == ["chat"]
    ex = q("""SELECT e.text FROM examples e JOIN senses s ON s.id = e.sense_id
              JOIN lemmas l ON l.id = s.lemma_id WHERE l.lemma = 'manger'""")
    assert ex[0]["text"] == "Il mange une pomme."
    assert q("SELECT ipa FROM pronunciations p JOIN lemmas l ON l.id = p.lemma_id WHERE l.lemma = 'manger'")

    # Travail humain : un lemme corrigé et un brouillon IA sur un autre lemme
    chat = lem[("chat", "noun")]["id"]
    q("UPDATE lemmas SET status = 'corrected' WHERE id = $1", chat)
    q("UPDATE senses SET definition = 'Définition corrigée à la main.' WHERE lemma_id = $1", chat)
    fev = lem[("février", "noun")]["id"]
    q("""INSERT INTO senses (lemma_id, rank, definition, tags, topics, origin, status)
         VALUES ($1, 9, 'Brouillon IA.', '{}', '{}', 'ai_draft', 'pending_review')""", fev)
    sense_ids_before = {r["id"] for r in q("SELECT id FROM senses WHERE origin = 'import'")}

    # Nouvel import + publication : ids stables, travail humain intact
    assert draft(tmp_path) == 0
    assert _run(["publish", "--lang", "fr"]) == 0
    assert q("SELECT definition FROM senses WHERE lemma_id = $1", chat)[0]["definition"] == \
        "Définition corrigée à la main."
    assert q("SELECT status FROM senses WHERE origin = 'ai_draft'")[0]["status"] == "pending_review"
    assert {r["id"] for r in q("SELECT id FROM senses WHERE origin = 'import'")} == sense_ids_before
    versions = [(r["number"], r["status"]) for r in q("SELECT number, status FROM dataset_versions ORDER BY 1")]
    assert versions == [(1, "archived"), (2, "published")]
    stats = json.loads((tmp_path / "rep" / "stats.json").read_text(encoding="utf-8"))
    assert stats["checks"]["regression"]["ok"]


def test_english_draft_uses_wordfreq(tmp_path, monkeypatch):
    pytest.importorskip("wordfreq")
    import run_import
    monkeypatch.setattr(run_import, "MIN_LINKED_PCT", 50.0)
    assert _run(["draft", "--lang", "en", "--game-list", str(FIX / "game_en_sample.txt"),
                 "--wiktionary", str(FIX / "wiktionary_en_sample.jsonl"),
                 "--out", str(tmp_path / "rep-en")]) == 0
    assert _run(["publish", "--lang", "en", "--sample-reviewed"]) == 0

    rows = q("""SELECT g.form, l.lemma, i.method FROM inflections i
                JOIN game_forms g ON g.id = i.game_form_id JOIN lemmas l ON l.id = i.lemma_id
                WHERE g.language = 'en' ORDER BY 1, 2""")
    links = {r["form"]: r["lemma"] for r in rows}
    method = {(r["form"], r["lemma"]): r["method"] for r in rows}
    assert links["CATS"] == "cat"
    assert links["RAN"] == "run"
    assert links["COLOURS"] == "color"
    assert links["ACIDNESSES"] == "acidness"
    assert links["BAKED"] == "bake"
    assert method[("ACIDNESSES", "acidness")] == "regle"
    assert method[("CATS", "cat")] == "form_of"
    assert links["AWOL"] == "AWOL"
    assert sorted(r["lemma"] for r in rows if r["form"] == "DOGS") == ["dog", "dogs"]
    assert {r["lemma"] for r in rows if r["form"] == "CATS"} == {"cat"}
    assert links["PROF"] == "prof"
    prof = q("""SELECT s.definition FROM senses s JOIN lemmas l ON l.id = s.lemma_id
                WHERE l.language = 'en' AND l.lemma = 'prof' ORDER BY s.rank""")
    assert [r["definition"] for r in prof] == ["Abbreviation of professor."]
    assert links["PHASED"] == "phase"
    assert "XYST" not in links

    cat = q("SELECT frequency_per_million, source_url FROM lemmas WHERE language = 'en' AND lemma = 'cat'")[0]
    assert cat["frequency_per_million"] > 10
    assert cat["source_url"] == "https://en.wiktionary.org/wiki/cat"
    codes = {r["code"] for r in q("SELECT code FROM sources")}
    assert {"wiktionary-en", "wordfreq-en"} <= codes
    assert q("SELECT points FROM game_forms WHERE language = 'en' AND form = 'CAT'")[0]["points"] == 5
    assert q("SELECT count(*) AS n FROM lemmas WHERE language = 'fr'")[0]["n"] == 0
