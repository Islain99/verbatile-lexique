# pipeline/morph_en.py — flexions régulières de l'anglais, en dernier recours.
#
# La liste ENABLE contient des pluriels et des formes verbales que le Wiktionary ne
# décrit pas toujours (ACIDNESSES, TENDERIZATIONS : le nom est souvent noté
# « indénombrable », sans page de pluriel). Pour une forme restée orpheline, on
# applique les règles d'orthographe anglaises, dans un ordre fixe, et on ne garde
# que la PREMIÈRE règle qui tombe sur un lemme existant de la bonne nature. Ce n'est
# pas un rapprochement approximatif : chaque règle est une règle de grammaire.
# Méthode enregistrée : « regle ».
from typing import Callable, Dict, List, Optional, Set, Tuple

# (graphie de jeu du lemme, nature, trait)
Guess = Tuple[str, str, str]

_SIBILANT_ES = ("SES", "XES", "ZES", "CHES", "SHES", "OES")


def _plural_or_third(form: str) -> List[Tuple[str, str]]:
    """Radicaux possibles d'une forme en -S, du plus simple au plus rare."""
    out = []
    if form.endswith("S") and not form.endswith("SS"):
        out.append((form[:-1], "s"))                 # cats → cat, makes → make
    if form.endswith("IES") and len(form) > 4:
        out.append((form[:-3] + "Y", "ies"))         # bodies → body
    if form.endswith(_SIBILANT_ES):
        out.append((form[:-2], "es"))                # boxes → box, churches → church
    return out


def _past_or_ing(form: str, suffix: str) -> List[str]:
    stem = form[: -len(suffix)]
    out = []
    if suffix == "ED":
        out.append(form[:-1])                        # baked → bake
    if suffix == "ED" and stem.endswith("I"):
        out.append(stem[:-1] + "Y")                  # carried → carry
    if len(stem) > 2 and stem[-1] == stem[-2] and stem[-1] not in "AEIOUSLZ":
        out.append(stem[:-1])                        # begrimmed → begrim
    out.append(stem)                                 # jumped → jump
    if suffix == "ING":
        out.append(stem + "E")                       # baking → bake
    return out


def make_guesser(lemma_pos: Dict[str, Set[str]]) -> Callable[[str], Optional[Guess]]:
    """lemma_pos : graphie de jeu d'un lemme en minuscules → natures disponibles."""
    def has(key: str, pos: str) -> bool:
        return pos in lemma_pos.get(key, ())

    def guess(form: str) -> Optional[Guess]:
        if len(form) < 4:
            return None
        if form.endswith("S"):
            for stem, _ in _plural_or_third(form):
                if has(stem, "noun"):
                    return stem, "noun", "plural"
                if has(stem, "verb"):
                    return stem, "verb", "third-person singular present"
        for suffix, feat in (("ED", "past"), ("ING", "present participle")):
            if form.endswith(suffix):
                for stem in _past_or_ing(form, suffix):
                    if has(stem, "verb"):
                        return stem, "verb", feat
        return None

    return guess
