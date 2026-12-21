# pipeline/wiktionary.py
#
# Lecture de l'extraction wiktextract (kaikki.org) du Wiktionnaire et
# rapprochement avec la liste du jeu. Partagé par le prototype de la phase 1
# (phase1_coverage.py) et par l'import complet (run_import.py).
#
# Règle apprise en phase 1 : une sense est une flexion seulement d'après des
# signaux structurés (form_of, tag « form-of », page « Forme de … »), jamais
# d'après le texte : « Deuxième mois de l'année » n'est pas une flexion.

import gzip
import json
import re
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Optional, Set, Tuple

from normalize import game_key

_LAST_WORD = re.compile(r"(?:de|d’|d'|du|of)\s+([^\s.,;:()]+)\s*\.?\s*$", re.IGNORECASE)

FLEXION_TAGS = {"form-of", "alt-of"}
# Abréviations et sigles : « prof » = « Abbreviation of professor ». Ce sont des sens
# à part entière du mot (PROF, CONDO, KILO ont leur fiche), pas des flexions : on ne
# les suit jamais pour relier une autre forme (sinon CATS → catamaran).
ABBREVIATION_TAGS = {"abbreviation", "acronym", "initialism"}
# Renvois jamais suivis ni gardés comme définition
NOT_A_LINK = {"misspelling"}
# Natures qui ne se jouent pas : noms propres, symboles, caractères
EXCLUDED_POS = {"name", "symbol", "character", "proverb", "phrase"}
# Traits de flexion gardés dans inflections.features
FEATURE_TAGS = {
    "singular", "plural", "masculine", "feminine",
    "indicative", "subjunctive", "conditional", "imperative", "infinitive", "participle",
    "present", "past", "future", "imperfect", "simple",
    "first-person", "second-person", "third-person",
}
GENDER_TAGS = ("masculine", "feminine")

LemmaKey = Tuple[str, str]           # (graphie avec accents, nature)

# Texte d'un lien : sans crochets, ou avec un groupe simple comme « […] »
_INNER = r"((?:[^\[\]]|\[[^\[\]]*\])*?)"
_LINK_PIPED = re.compile(r"\[\[[^\[\]|]*\|" + _INNER + r"\]\]")
_LINK = re.compile(r"\[\[([^\[\]|]*?)\]\]")
_HALF_OPEN_PIPED = re.compile(r"\[\[[^\[\]|]*\|")            # « [[cible|texte » sans fermeture
_HALF_CLOSED_PIPED = re.compile(r"\[?[^\[\]|\s][^\[\]|]*\|" + _INNER + r"\]\]")   # « [cible|texte]] »
_SINGLE_OPEN = re.compile(r"\[([^\[\]]+)\]\]")                # « [mot]] »
_TEMPLATE = re.compile(r"\{\{[^{}]*\}\}")
_HTML = re.compile(r"</?[a-zA-Z][^>]{0,40}>")
_SPACES = re.compile(r"[ \t]{2,}")


def clean_text(text: str) -> str:
    """Retire le balisage wiki resté dans le texte extrait (quelques cas sur 185 000) :
    [[cible|texte]] → texte, [[mot]] → mot, liens tronqués réparés,
    {{modèle}} et balises HTML supprimés, crochets doubles orphelins retirés."""
    if not any(c in text for c in "[]{}<"):
        return text.strip()
    t = text
    for _ in range(3):                       # liens imbriqués
        t = _LINK_PIPED.sub(r"\1", t)
        t = _LINK.sub(r"\1", t)
    t = _HALF_CLOSED_PIPED.sub(r"\1", t)
    t = _HALF_OPEN_PIPED.sub("", t)
    t = _SINGLE_OPEN.sub(r"\1", t)
    t = _TEMPLATE.sub("", t)
    t = _HTML.sub("", t)
    t = t.replace("[[", "").replace("]]", "").replace("{{", "").replace("}}", "")
    return _SPACES.sub(" ", t).strip()


def iter_jsonl(path: Path) -> Iterator[dict]:
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue


def is_flexion_page(entry: dict) -> bool:
    """Page de flexion : « Forme de verbe », « Forme de nom commun »."""
    return (entry.get("pos_title") or "").lower().startswith("forme")


def is_flexion_sense(entry: dict, sense: dict) -> bool:
    if ABBREVIATION_TAGS & set(sense.get("tags") or []):
        return False
    if sense.get("form_of") or sense.get("alt_of"):
        return True
    if set(sense.get("tags") or []) & FLEXION_TAGS:
        return True
    return is_flexion_page(entry)


def form_of_targets(entry: dict, sense: dict) -> Iterable[Tuple[str, str]]:
    """Lemmes visés par une sense de flexion : (lemme, méthode)."""
    found = False
    for holder in (sense, entry):
        for key in ("form_of", "alt_of"):
            for item in holder.get(key) or []:
                word = item.get("word") if isinstance(item, dict) else item
                if word:
                    found = True
                    yield word, "form_of"
    # Repli sur la glose, seulement sur une page de flexion :
    # « Troisième personne du pluriel de l’indicatif imparfait de manger. »
    if not found and is_flexion_page(entry):
        for gloss in sense.get("glosses") or []:
            m = _LAST_WORD.search(gloss.strip())
            if m:
                yield m.group(1), "glose"


def features_of(*tag_lists: Iterable[str]) -> Tuple[str, ...]:
    tags = set()
    for tl in tag_lists:
        tags.update(t for t in (tl or []) if t in FEATURE_TAGS)
    return tuple(sorted(tags))


def first_ipa(entry: dict) -> Optional[str]:
    for s in entry.get("sounds") or []:
        if s.get("ipa"):
            return s["ipa"]
    return None


class Lexicon:
    """Index du Wiktionnaire pour une langue (premier passage)."""

    def __init__(self) -> None:
        self.lemmas: Dict[LemmaKey, dict] = {}
        # graphie de jeu → lemmes qui l'écrivent directement
        self.direct: Dict[str, Set[LemmaKey]] = defaultdict(set)
        # graphie de jeu → (graphie du lemme visé, méthode, traits, nature attendue)
        self.inflected: Dict[str, Set[Tuple[str, str, Tuple[str, ...], str]]] = defaultdict(set)
        self.entries_read = 0
        self.entries_kept = 0
        self.flexion_entries = 0
        self.senses = 0
        self.examples = 0
        self.definition_chars = 0

    def add_entry(self, entry: dict) -> None:
        word = entry.get("word") or ""
        pos = entry.get("pos") or "?"
        if pos in EXCLUDED_POS:
            return
        key = game_key(word)
        senses = entry.get("senses") or []
        definitions = [s for s in senses if not is_flexion_sense(entry, s) and s.get("glosses")]
        flexions = [s for s in senses if is_flexion_sense(entry, s)]

        if definitions:
            info = self.lemmas.setdefault((word, pos), {"senses": 0, "examples": 0, "ipa": None})
            info["senses"] += len(definitions)
            n_ex = sum(len(s.get("examples") or []) for s in definitions)
            info["examples"] += n_ex
            info["ipa"] = info["ipa"] or first_ipa(entry)
            self.senses += len(definitions)
            self.examples += n_ex
            self.definition_chars += sum(len(" ".join(s.get("glosses") or [])) for s in definitions)
            if key:
                self.direct[key].add((word, pos))
            for form in entry.get("forms") or []:
                fkey = game_key(form.get("form") or "")
                if fkey and fkey != key:
                    self.inflected[fkey].add((word, "forms", features_of(form.get("tags")), pos))

        if flexions:
            self.flexion_entries += 1
            for s in flexions:
                if NOT_A_LINK & set(s.get("tags") or []):
                    continue        # « Misspelling of fazed » : pas un lien à proposer
                feats = features_of(s.get("tags"), entry.get("tags"))
                for target, method in form_of_targets(entry, s):
                    if key:
                        self.inflected[key].add((target, method, feats, pos))

    def load(self, path: Path, lang: str, progress_every: int = 1_000_000) -> None:
        start = time.time()
        for entry in iter_jsonl(path):
            self.entries_read += 1
            if progress_every and self.entries_read % progress_every == 0:
                print(f"  {self.entries_read:,} entrées lues ({time.time() - start:.0f} s)", file=sys.stderr)
            if entry.get("lang_code") != lang:
                continue
            self.entries_kept += 1
            self.add_entry(entry)

    def lemmas_by_spelling(self) -> Dict[str, Set[LemmaKey]]:
        out: Dict[str, Set[LemmaKey]] = defaultdict(set)
        for (word, pos) in self.lemmas:
            out[word].add((word, pos))
        return out


# Lien d'une forme jouable vers un lemme : (lemme, méthode, traits)
Link = Tuple[LemmaKey, str, Tuple[str, ...]]


def _prefer(cands: List[LemmaKey]) -> List[LemmaKey]:
    """Parmi des lemmes de même graphie de jeu, écarte les variantes moins plausibles
    quand une meilleure existe : locutions (« se défraîchir ») puis majuscule initiale
    (« Chat » à côté de « chat »)."""
    for bad in (lambda lk: " " in lk[0], lambda lk: lk[0][:1].isupper()):
        good = [lk for lk in cands if not bad(lk)]
        if good:
            cands = good
    return cands


def match_forms(game: Iterable[str], lex: Lexicon,
                lexique_forms: Dict[str, Set[str]], rules=None) -> Dict[str, List[Link]]:
    """Pour chaque forme jouable, ses liens vers des lemmes (liste vide = orpheline).

    Ordre de priorité : graphie directe, puis flexions du Wiktionnaire, puis Lexique,
    puis, si `rules` est fourni (anglais), les règles de flexion régulière.
    Une flexion renvoie au lemme de même nature (« mangeaient », verbe → « manger »,
    verbe ; pas « manger », nom). Jamais de rapprochement approximatif.
    """
    by_spelling = lex.lemmas_by_spelling()
    by_key_lower: Dict[str, Set[LemmaKey]] = defaultdict(set)
    if rules is not None:
        for (word, pos) in lex.lemmas:
            k = game_key(word)
            if k and word == word.lower():
                by_key_lower[k].add((word, pos))
    result: Dict[str, List[Link]] = {}
    for form in game:
        links: Dict[LemmaKey, Link] = {}
        for lk in _prefer(sorted(lex.direct.get(form, ()))):
            links[lk] = (lk, "direct", ())
        # Flexions déclarées par le Wiktionary (« cats » : plural of cat).
        infl: Dict[LemmaKey, Link] = {}
        for target, how, feats, pos in sorted(lex.inflected.get(form, ())):
            cands = sorted(by_spelling.get(target, ()))
            if not cands and target == target.lower():
                # Cible elle-même variante ou flexion sans page de lemme :
                # « clefs » → « clef » (variante de « clé ») → « clé ». Un seul saut.
                hops = {t2 for t2, _h, _f, _p in lex.inflected.get(game_key(target), ())}
                cands = sorted({lk for t2 in hops for lk in by_spelling.get(t2, ())})
            same_pos = [lk for lk in cands if lk[1] == pos]
            for lk in same_pos or cands:
                infl.setdefault(lk, (lk, how, feats))
        if infl:
            kept = set(_prefer(sorted(infl)))
            infl = {lk: v for lk, v in infl.items() if lk in kept}
        if not links:
            links = infl
        elif all(lk[0][:1].isupper() for lk in links):
            # Un lien direct vers un sigle ou un nom à majuscule seulement (« CATS », « Chat »)
            # ne doit pas masquer le mot courant dont la forme est une flexion (cats → cat).
            if any(lk[0][:1].islower() for lk in infl):
                links = infl
        else:
            # La forme a sa propre page (« dogs », argot) ET est la flexion d'un mot courant
            # (dog) : on garde les deux ; l'API les classe par fréquence.
            for lk, v in infl.items():
                if v[1] == "form_of" and lk[0][:1].islower() and game_key(lk[0]):
                    links.setdefault(lk, v)
        if not links:
            for target in sorted(lexique_forms.get(form, ())):
                for lk in _prefer(sorted(by_spelling.get(target, ()))):
                    links.setdefault(lk, (lk, "lexique", ()))
        if not links and rules is not None:
            g = rules(form)
            if g:
                stem, pos, feat = g
                for lk in _prefer(sorted(lk for lk in by_key_lower.get(stem, ()) if lk[1] == pos)):
                    links.setdefault(lk, (lk, "regle", (feat,)))
        result[form] = sorted(links.values())
    return result


def collect_lemma_details(path: Path, lang: str, wanted: Set[LemmaKey],
                          max_examples: int = 2, max_ipa: int = 3) -> Dict[LemmaKey, dict]:
    """Second passage : contenu complet des lemmes retenus.

    Plusieurs pages peuvent décrire le même (lemme, nature) (« Verbe 1 », « Verbe 2 ») :
    leurs sens sont mis bout à bout, dans l'ordre du fichier.
    """
    out: Dict[LemmaKey, dict] = {}
    for entry in iter_jsonl(path):
        if entry.get("lang_code") != lang:
            continue
        lk = (entry.get("word") or "", entry.get("pos") or "?")
        if lk not in wanted:
            continue
        rec = out.setdefault(lk, {"senses": [], "ipa": [], "genders": set()})
        rec["genders"].update(t for t in (entry.get("tags") or []) if t in GENDER_TAGS)
        for s in entry.get("senses") or []:
            if is_flexion_sense(entry, s) or not s.get("glosses"):
                continue
            examples = []
            for ex in (s.get("examples") or [])[:max_examples]:
                if ex.get("text"):
                    examples.append({"text": clean_text(ex["text"]), "reference": ex.get("ref")})
            rec["senses"].append({
                # La glose la plus précise : wiktextract met la glose parente en tête
                "definition": clean_text(s["glosses"][-1]),
                "tags": sorted(set(s.get("tags") or [])),
                "topics": sorted(set((s.get("topics") or []) + (s.get("raw_tags") or []))),
                "examples": examples,
            })
        for snd in entry.get("sounds") or []:
            ipa = snd.get("ipa")
            if ipa and len(rec["ipa"]) < max_ipa and ipa not in [i for i, _ in rec["ipa"]]:
                variant = ", ".join(snd.get("raw_tags") or snd.get("tags") or []) or None
                rec["ipa"].append((ipa[:80], variant[:80] if variant else None))
    for rec in out.values():
        g = rec.pop("genders")
        rec["gender"] = "masculine-feminine" if len(g) == 2 else (next(iter(g)) if g else None)
    return out
