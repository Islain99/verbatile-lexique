import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))

import phase1_coverage  # noqa: E402
from normalize import game_key  # noqa: E402

FIX = ROOT / "tests" / "fixtures"


def test_game_key_matches_game_rules():
    assert game_key("Élève") == "ELEVE"
    assert game_key("cœur") == "COEUR"
    assert game_key("arc-en-ciel") is None


def test_coverage_report(tmp_path):
    out = tmp_path / "rep"
    phase1_coverage.main(["--game-list", str(FIX / "game_sample.txt"),
                          "--wiktionary", str(FIX / "wiktionary_sample.jsonl"),
                          "--out", str(out)])
    stats = json.loads((out / "stats.json").read_text(encoding="utf-8"))
    assert stats["game_forms"] == 8
    assert stats["linked_forms"] == 6            # ni ZYTHUM ni PARIS (nom propre)
    assert stats["orphans"] == 2
    assert stats["by_method"]["flexion (glose)"] == 1   # CHATS, page « Forme de nom commun »
    assert stats["homograph_forms"] == 1         # ELEVE → élève, élevé
    assert stats["wiktionary"]["entries_kept"] == 10   # l'entrée anglaise est écartée
    assert "ZYTHUM" in (out / "orphans.csv").read_text(encoding="utf-8")


def test_clean_text_removes_wiki_markup():
    from wiktionary import clean_text
    assert clean_text("[Ethnie]] bantoue") == "Ethnie bantoue"
    assert clean_text("crochets : [[Titres/Trois_points|[…]]], dans") == "crochets : […], dans"
    assert clean_text("Pluriel de chat (animal).") == "Pluriel de chat (animal)."
    assert clean_text("[nom vernaculaire|Nom vernaculaire]] de Moringa") == "Nom vernaculaire de Moringa"
    assert clean_text("plusieurs chose]]s qui") == "plusieurs choses qui"
    assert clean_text("[[armature|Armature en forme") == "Armature en forme"
    assert clean_text("un [[chat]] et {{modèle}} <b>gras</b>") == "un chat et gras"


def test_variant_chain_is_followed():
    """CLEFS → « clef » (variante, sans page de lemme) → « clé »."""
    from wiktionary import Lexicon, match_forms
    lex = Lexicon()
    lex.load(FIX / "wiktionary_variants.jsonl", "fr", progress_every=0)
    links = match_forms(["CLEFS", "CLEF"], lex, {})
    assert [l[0] for l in links["CLEFS"]] == [("clé", "noun")]
    assert [l[0] for l in links["CLEF"]] == [("clé", "noun")]


def test_english_regular_inflection_rules():
    from morph_en import make_guesser
    g = make_guesser({"CAT": {"noun"}, "BODY": {"noun"}, "BOX": {"noun", "verb"}, "BAKE": {"verb"},
                      "CARRY": {"verb"}, "BEGRIM": {"verb"}, "JUMP": {"verb"}, "SLIPE": {"verb"},
                      "SLIP": {"verb"}, "ACIDNESS": {"noun"}})
    assert g("CATS") == ("CAT", "noun", "plural")
    assert g("BODIES") == ("BODY", "noun", "plural")
    assert g("BOXES") == ("BOX", "noun", "plural")
    assert g("ACIDNESSES") == ("ACIDNESS", "noun", "plural")
    assert g("BAKED") == ("BAKE", "verb", "past")
    assert g("BAKING") == ("BAKE", "verb", "present participle")
    assert g("CARRIED") == ("CARRY", "verb", "past")
    assert g("BEGRIMMING") == ("BEGRIM", "verb", "present participle")
    assert g("JUMPED") == ("JUMP", "verb", "past")
    assert g("SLIPED") == ("SLIPE", "verb", "past")        # la règle la plus simple d'abord
    assert g("DOGS") is None                              # aucun lemme : pas de devinette
    assert g("CAT") is None
