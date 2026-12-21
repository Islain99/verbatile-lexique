# app/anagrams.py — anagrammes d'un tirage, avec jokers « ? ».
#
# Index en mémoire : alphagramme (lettres triées) → formes jouables. Chargé à la
# première demande pour une langue, puis rechargé quand une nouvelle version est
# publiée. Environ 60 Mo pour l'ODS.
import time
from collections import Counter, defaultdict
from itertools import combinations_with_replacement, product
from typing import Dict, List, Tuple

from sqlalchemy import text

ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
MAX_JOKERS = 2
MAX_EXACT_LETTERS = 15
MAX_SUB_LETTERS = 10
CHECK_EVERY = 300          # secondes entre deux vérifications de la version publiée

# Valeur des lettres, identique à pipeline/game_data.py (un test vérifie la concordance).
# Un joker vaut 0 point : la lettre qu'il remplace ne compte pas.
LETTER_POINTS: Dict[str, Dict[str, int]] = {
    "fr": {
        'A': 1, 'B': 3, 'C': 3, 'D': 2, 'E': 1, 'F': 4, 'G': 2, 'H': 4,
        'I': 1, 'J': 8, 'K': 10, 'L': 1, 'M': 2, 'N': 1, 'O': 1, 'P': 3,
        'Q': 8, 'R': 1, 'S': 1, 'T': 1, 'U': 1, 'V': 4, 'W': 10, 'X': 10,
        'Y': 10, 'Z': 10,
    },
    "en": {
        'A': 1, 'B': 3, 'C': 3, 'D': 2, 'E': 1, 'F': 4, 'G': 2, 'H': 4,
        'I': 1, 'J': 8, 'K': 5, 'L': 1, 'M': 3, 'N': 1, 'O': 1, 'P': 3,
        'Q': 10, 'R': 1, 'S': 1, 'T': 1, 'U': 1, 'V': 4, 'W': 4, 'X': 8,
        'Y': 4, 'Z': 10,
    },
}


class AnagramIndex:
    def __init__(self) -> None:
        self.by_alpha: Dict[str, Dict[str, List[Tuple[str, int]]]] = {}
        self.version: Dict[str, int] = {}
        self.checked_at: Dict[str, float] = {}

    async def ensure(self, session, lang: str) -> None:
        now = time.monotonic()
        if lang in self.by_alpha and now - self.checked_at.get(lang, 0) < CHECK_EVERY:
            return
        self.checked_at[lang] = now
        version = (await session.execute(text(
            "SELECT coalesce(max(number), 0) FROM dataset_versions "
            "WHERE language = :l AND status = 'published'"), {"l": lang})).scalar_one()
        if lang in self.by_alpha and self.version.get(lang) == version:
            return
        rows = await session.execute(text(
            "SELECT alphagram, form, points FROM game_forms WHERE language = :l AND in_game_list"),
            {"l": lang})
        index: Dict[str, List[Tuple[str, int]]] = defaultdict(list)
        for alpha, form, pts in rows:
            index[alpha].append((form, pts))
        self.by_alpha[lang] = dict(index)
        self.version[lang] = version

    def find(self, lang: str, letters: str, jokers: int, sub: bool) -> List[Tuple[str, int, str]]:
        """(forme, points, lettres posées par les jokers). Les points comptent 0 pour
        un joker ; quand plusieurs choix de jokers donnent la même forme, on garde le
        plus avantageux (jokers sur les lettres les moins chères)."""
        index = self.by_alpha.get(lang, {})
        table = LETTER_POINTS.get(lang, LETTER_POINTS["fr"])
        fills = [""]
        for n in range(1, jokers + 1):
            fills += ["".join(c) for c in combinations_with_replacement(ALPHABET, n)]
        if not sub:
            fills = [f for f in fills if len(f) == jokers]
            bases = ["".join(sorted(letters))]
        else:
            counts = sorted(Counter(letters).items())
            bases = []
            for picks in product(*(range(c + 1) for _, c in counts)):
                bases.append("".join(ch * k for (ch, _), k in zip(counts, picks)))
        best: Dict[str, Tuple[int, str]] = {}          # alphagramme → (coût des jokers, lettres)
        for base in bases:
            for fill in fills:
                if sub and len(base) + len(fill) < 2:
                    continue
                alpha = "".join(sorted(base + fill))
                if alpha not in index:
                    continue
                cost = sum(table[c] for c in fill)
                if alpha not in best or cost < best[alpha][0]:
                    best[alpha] = (cost, fill)
        found = [(form, pts - cost, fill)
                 for alpha, (cost, fill) in best.items() for form, pts in index[alpha]]
        return sorted(found, key=lambda r: (-len(r[0]), -r[1], r[0]))

anagram_index = AnagramIndex()
