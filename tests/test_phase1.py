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
    assert stats["wiktionary"]["entries_kept"] == 8   # l'entrée anglaise est écartée
    assert "ZYTHUM" in (out / "orphans.csv").read_text(encoding="utf-8")
