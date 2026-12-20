# pipeline/lexique.py — lecture de Lexique (lexique.org), français.
#
# Colonnes reconnues : Lexique 4 (1_Mot, 4_Lemme, 5_Cgram, 10_FreqMot,
# 12_FreqLemme) et Lexique 3 (ortho, lemme, cgram, freqfilms2, freqlivres).
import csv
from collections import defaultdict
from pathlib import Path
from typing import Dict, Optional, Set, Tuple

from normalize import game_key

# Nature wiktextract → catégorie Lexique
POS_TO_CGRAM = {"noun": "NOM", "verb": "VER", "adj": "ADJ", "adv": "ADV",
                "intj": "ONO", "prep": "PRE", "conj": "CON", "pron": "PRO", "det": "ART"}


def _col(cols, *names) -> Optional[str]:
    low = {c.lower(): c for c in cols}
    return next((low[n] for n in names if n in low), None)


def _float(v: str) -> float:
    try:
        return float((v or "0").replace(",", "."))
    except ValueError:
        return 0.0


class Lexique:
    def __init__(self) -> None:
        self.forms: Dict[str, Set[str]] = defaultdict(set)      # graphie de jeu → lemmes
        self.form_freq: Dict[str, float] = {}                    # graphie de jeu → fréquence max
        self.lemma_freq: Dict[Tuple[str, str], float] = {}       # (lemme, cgram) → fréquence
        self.lemma_freq_any: Dict[str, float] = {}               # lemme → fréquence max

    @classmethod
    def load(cls, path: Path) -> "Lexique":
        lx = cls()
        with open(path, encoding="utf-8") as f:
            reader = csv.DictReader(f, delimiter="\t")
            cols = reader.fieldnames or []
            c_word = _col(cols, "1_mot", "ortho", "1_ortho", "mot", "word")
            c_lemma = _col(cols, "4_lemme", "lemme", "3_lemme", "lemma")
            c_cgram = _col(cols, "5_cgram", "cgram", "4_cgram")
            c_freq = _col(cols, "10_freqmot", "freqfilms2")
            c_lfreq = _col(cols, "12_freqlemme", "freqlemfilms2")
            if not c_word:
                raise SystemExit(f"Lexique : colonne de graphie introuvable dans {cols[:10]}")
            for row in reader:
                key = game_key(row.get(c_word) or "")
                lemma = row.get(c_lemma) if c_lemma else None
                if key and lemma:
                    lx.forms[key].add(lemma)
                if key and c_freq:
                    lx.form_freq[key] = max(lx.form_freq.get(key, 0.0), _float(row.get(c_freq)))
                if lemma and c_lfreq:
                    lf = _float(row.get(c_lfreq))
                    cg = (row.get(c_cgram) or "").split(":")[0] if c_cgram else ""
                    k = (lemma, cg)
                    lx.lemma_freq[k] = max(lx.lemma_freq.get(k, 0.0), lf)
                    lx.lemma_freq_any[lemma] = max(lx.lemma_freq_any.get(lemma, 0.0), lf)
        return lx

    def frequency(self, lemma: str, pos: str) -> Optional[float]:
        """Fréquence du lemme par million de mots (sous-titres de films)."""
        cg = POS_TO_CGRAM.get(pos)
        if cg and (lemma, cg) in self.lemma_freq:
            return self.lemma_freq[(lemma, cg)]
        return self.lemma_freq_any.get(lemma)
