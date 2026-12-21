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

    def find(self, lang: str, letters: str, jokers: int, sub: bool) -> List[Tuple[str, int]]:
        index = self.by_alpha.get(lang, {})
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
        seen = set()
        found: Dict[str, int] = {}
        for base in bases:
            for fill in fills:
                if sub and len(base) + len(fill) < 2:
                    continue
                alpha = "".join(sorted(base + fill))
                if alpha in seen:
                    continue
                seen.add(alpha)
                for form, pts in index.get(alpha, ()):
                    found[form] = pts
        return sorted(found.items(), key=lambda fp: (-len(fp[0]), -fp[1], fp[0]))


anagram_index = AnagramIndex()
