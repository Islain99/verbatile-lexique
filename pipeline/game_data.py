# pipeline/game_data.py — données de jeu calculées depuis la liste du jeu.
#
# Valeurs des lettres : copie de backend/api/models.py (POINTS_LETTRES,
# POINTS_LETTRES_EN) du jeu Verbatile. À garder alignées.
from collections import defaultdict
from typing import Dict, Iterable, Tuple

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


def points(form: str, language: str) -> int:
    """Valeur des pièces du mot, sans cases bonus ni joker."""
    table = LETTER_POINTS[language]
    return sum(table[ch] for ch in form)


def alphagram(form: str) -> str:
    """Lettres triées : CHIEN → CEHIN. Deux anagrammes ont le même alphagramme."""
    return "".join(sorted(form))


def hooks(game: Iterable[str]) -> Dict[str, Tuple[str, str]]:
    """Rallonges : lettres qu'on peut ajouter devant / derrière une forme
    pour obtenir une autre forme jouable. AIME → devant : L (LAIME…), derrière : R, S…"""
    words = set(game)
    front: Dict[str, set] = defaultdict(set)
    back: Dict[str, set] = defaultdict(set)
    for w in words:
        if len(w) < 2:
            continue
        if w[1:] in words:
            front[w[1:]].add(w[0])
        if w[:-1] in words:
            back[w[:-1]].add(w[-1])
    return {w: ("".join(sorted(front.get(w, ()))), "".join(sorted(back.get(w, ())))) for w in words}
