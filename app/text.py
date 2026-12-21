# app/text.py — graphie de jeu, identique à pipeline/normalize.py
# (et à normalize_word du jeu Verbatile). Un test vérifie que les deux copies concordent.
import unicodedata
from typing import Optional

_LIGATURES = {"Œ": "OE", "Æ": "AE", "ß": "SS"}


def game_key(raw: str) -> Optional[str]:
    """« Élève » → « ELEVE ». None si la graphie ne peut pas être jouée."""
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
