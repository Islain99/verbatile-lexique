# pipeline/normalize.py
#
# Graphie de jeu : même règle que le jeu Verbatile
# (backend/api/word_check.py, normalize_word) : majuscules, accents retirés,
# ligatures développées. Toute divergence entre les deux fonctions ferait
# perdre des rapprochements : garder ce fichier aligné sur le jeu.

import unicodedata
from typing import Optional

_LIGATURES = {"Œ": "OE", "Æ": "AE", "ß": "SS"}


def game_key(raw: str) -> Optional[str]:
    """« Élève » → « ELEVE ». None si la graphie ne peut pas être jouée
    (espace, trait d'union, apostrophe, chiffre…)."""
    text = (raw or "").strip().upper()
    for lig, repl in _LIGATURES.items():
        text = text.replace(lig, repl)
    text = "".join(
        ch for ch in unicodedata.normalize("NFD", text)
        if unicodedata.category(ch) != "Mn"
    )
    if not text or not all("A" <= ch <= "Z" for ch in text):
        return None
    return text
