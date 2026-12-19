# pipeline/phase1_coverage.py
#
# Phase 1 — prototype de couverture (aucune base, aucun serveur).
#
# Question : pour chaque forme de la liste du jeu (ODS pour le français),
# trouve-t-on dans le Wiktionnaire au moins un lemme, et ce lemme a-t-il une
# définition, une prononciation ?
#
# Entrées
#   --game-list   liste du jeu, un mot par ligne (backend/api/dictionnaire.txt)
#   --wiktionary  extraction wiktextract (kaikki.org), .jsonl ou .jsonl.gz
#   --lexique     facultatif : Lexique (TSV) pour formes et fréquences
#   --lang        code de langue gardé dans le Wiktionnaire (fr par défaut)
#   --out         dossier du rapport
#
# Sorties (dans --out)
#   report.md     rapport lisible, chiffres clés et seuils
#   stats.json    mêmes chiffres, pour comparer deux exécutions
#   orphans.csv   formes sans lemme, triées par fréquence Lexique puis longueur
#   homographs.csv formes reliées à plusieurs lemmes
#
# Le fichier du Wiktionnaire est lu ligne par ligne : la mémoire ne dépend
# que du nombre de mots français, pas des 6,4 Go du fichier.

import argparse
import csv
import gzip
import json
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Dict, Iterable, Iterator, Optional, Set, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from normalize import game_key  # noqa: E402

_LAST_WORD = re.compile(r"(?:de|d’|d'|du|of)\s+([^\s.,;:()]+)\s*\.?\s*$", re.IGNORECASE)

FLEXION_TAGS = {"form-of", "alt-of"}

# Natures qui ne se jouent pas : noms propres, symboles, caractères
EXCLUDED_POS = {"name", "symbol", "character", "proverb", "phrase"}


# ── Lecture ───────────────────────────────────────────────────────

def read_game_list(path: Path) -> Set[str]:
    words = set()
    with open(path, encoding="utf-8") as f:
        for line in f:
            key = game_key(line)
            if key:
                words.add(key)
    return words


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


def _is_flexion_page(entry: dict) -> bool:
    """Page de flexion du Wiktionnaire : « Forme de verbe », « Forme de nom commun »."""
    return (entry.get("pos_title") or "").lower().startswith("forme")


def _form_of_targets(entry: dict, sense: dict) -> Iterable[Tuple[str, str]]:
    """Lemmes visés par une sense de flexion : (lemme, méthode)."""
    found = False
    for holder in (sense, entry):
        for key in ("form_of", "alt_of"):
            for item in holder.get(key) or []:
                word = item.get("word") if isinstance(item, dict) else item
                if word:
                    found = True
                    yield word, "form_of"
    # Repli sur le texte de la glose, seulement sur une page de flexion :
    # « Troisième personne du pluriel de l’indicatif imparfait de manger. »
    if not found and _is_flexion_page(entry):
        for gloss in sense.get("glosses") or []:
            m = _LAST_WORD.search(gloss.strip())
            if m:
                yield m.group(1), "glose"


def _is_flexion_sense(entry: dict, sense: dict) -> bool:
    """Signaux structurés seulement : une définition ordinaire qui commence
    par « Deuxième… » ou « Forme d’ironie… » n'est pas une flexion."""
    if sense.get("form_of") or sense.get("alt_of"):
        return True
    if set(sense.get("tags") or []) & FLEXION_TAGS:
        return True
    return _is_flexion_page(entry)


def _ipa(entry: dict) -> Optional[str]:
    for s in entry.get("sounds") or []:
        if s.get("ipa"):
            return s["ipa"]
    return None


# ── Index du Wiktionnaire ─────────────────────────────────────────

class Lexicon:
    def __init__(self) -> None:
        # lemme (graphie avec accents, nature) → informations
        self.lemmas: Dict[Tuple[str, str], dict] = {}
        # graphie de jeu → lemmes qui l'écrivent directement
        self.direct: Dict[str, Set[Tuple[str, str]]] = defaultdict(set)
        # graphie de jeu → graphies de lemmes (flexions), avec la méthode
        self.inflected: Dict[str, Set[Tuple[str, str]]] = defaultdict(set)
        self.entries_read = 0
        self.entries_kept = 0
        self.flexion_entries = 0
        self.senses = 0
        self.examples = 0
        self.definition_chars = 0

    def add_entry(self, entry: dict) -> None:
        word = entry.get("word") or ""
        pos = entry.get("pos") or "?"
        key = game_key(word)
        if pos in EXCLUDED_POS:
            return
        senses = entry.get("senses") or []
        definitions = [s for s in senses if not _is_flexion_sense(entry, s) and s.get("glosses")]
        flexions = [s for s in senses if _is_flexion_sense(entry, s)]

        if definitions:
            info = self.lemmas.setdefault((word, pos), {"senses": 0, "examples": 0, "ipa": None})
            info["senses"] += len(definitions)
            n_ex = sum(len(s.get("examples") or []) for s in definitions)
            info["examples"] += n_ex
            info["ipa"] = info["ipa"] or _ipa(entry)
            self.senses += len(definitions)
            self.examples += n_ex
            self.definition_chars += sum(len(" ".join(s.get("glosses") or [])) for s in definitions)
            if key:
                self.direct[key].add((word, pos))
            # Formes listées sur la page du lemme (pluriel, féminin…)
            for form in entry.get("forms") or []:
                fkey = game_key(form.get("form") or "")
                if fkey and fkey != key:
                    self.inflected[fkey].add((word, "forms"))

        if flexions:
            self.flexion_entries += 1
            for s in flexions:
                for target, method in _form_of_targets(entry, s):
                    if key:
                        self.inflected[key].add((target, method))

    def load(self, path: Path, lang: str, progress_every: int = 500_000) -> None:
        start = time.time()
        for entry in iter_jsonl(path):
            self.entries_read += 1
            if progress_every and self.entries_read % progress_every == 0:
                print(f"  {self.entries_read:,} entrées lues ({time.time() - start:.0f} s)", file=sys.stderr)
            if entry.get("lang_code") != lang:
                continue
            self.entries_kept += 1
            self.add_entry(entry)

    def lemmas_by_spelling(self) -> Dict[str, Set[Tuple[str, str]]]:
        out: Dict[str, Set[Tuple[str, str]]] = defaultdict(set)
        for (word, pos) in self.lemmas:
            out[word].add((word, pos))
        return out


# ── Lexique (facultatif) ──────────────────────────────────────────

def load_lexique(path: Path) -> Tuple[Dict[str, Set[str]], Dict[str, float]]:
    """Graphie de jeu → lemmes Lexique, et graphie de jeu → fréquence max."""
    forms: Dict[str, Set[str]] = defaultdict(set)
    freq: Dict[str, float] = {}
    with open(path, encoding="utf-8") as f:
        reader = csv.DictReader(f, delimiter="\t")
        cols = reader.fieldnames or []
        ortho = next((c for c in cols if c.lower() in ("ortho", "1_ortho", "1_mot", "mot", "word")), None)
        lemme = next((c for c in cols if c.lower() in ("lemme", "3_lemme", "4_lemme", "lemma")), None)
        # Lexique 3 : freqfilms2 / freqlivres ; Lexique 4 : 10_FreqMot
        freq_cols = [c for c in cols if c.lower().endswith(("freqmot", "freqfilms2", "freqlivres"))]
        if not ortho:
            raise SystemExit(f"Lexique : colonne de graphie introuvable dans {cols[:10]}")
        for row in reader:
            key = game_key(row.get(ortho) or "")
            if not key:
                continue
            if lemme and row.get(lemme):
                forms[key].add(row[lemme])
            values = []
            for c in freq_cols:
                try:
                    values.append(float((row.get(c) or "0").replace(",", ".")))
                except ValueError:
                    pass
            if values:
                freq[key] = max(freq.get(key, 0.0), max(values))
    return forms, freq


# ── Rapprochement ─────────────────────────────────────────────────

def match(game: Set[str], lex: Lexicon, lexique_forms: Dict[str, Set[str]]) -> dict:
    by_spelling = lex.lemmas_by_spelling()
    result = {}
    for form in game:
        lemmas: Set[Tuple[str, str]] = set(lex.direct.get(form, ()))
        method = "direct" if lemmas else None
        if not lemmas:
            for target, how in lex.inflected.get(form, ()):
                found = by_spelling.get(target)
                if found:
                    lemmas |= found
                    method = method or f"flexion ({how})"
        if not lemmas:
            for target in lexique_forms.get(form, ()):
                found = by_spelling.get(target)
                if found:
                    lemmas |= found
                    method = method or "flexion (lexique)"
        result[form] = (method, lemmas)
    return result


# ── Rapport ───────────────────────────────────────────────────────

def pct(n: int, d: int) -> str:
    return f"{100 * n / d:.1f} %" if d else "—"


def build_report(game: Set[str], lex: Lexicon, matched: dict, freq: Dict[str, float],
                 args: argparse.Namespace, seconds: float) -> dict:
    total = len(game)
    methods = Counter(m or "orpheline" for m, _ in matched.values())
    linked = total - methods["orpheline"]
    reached = set()
    for _, lemmas in matched.values():
        reached |= lemmas
    with_def = sum(1 for l in reached if lex.lemmas[l]["senses"] > 0)
    with_ipa = sum(1 for l in reached if lex.lemmas[l]["ipa"])
    with_ex = sum(1 for l in reached if lex.lemmas[l]["examples"] > 0)
    homographs = {f: l for f, (_, l) in matched.items() if len({w for w, _ in l}) > 1}
    orphans = sorted((f for f, (m, _) in matched.items() if m is None),
                     key=lambda f: (-freq.get(f, 0.0), len(f), f))
    orphan_lengths = Counter(len(f) for f in orphans)
    # Orphelines dont une page de flexion existe, mais dont le lemme visé est
    # absent de l'extraction (page du lemme non extraite) : récupérables par
    # une autre extraction (GLÀWI) plutôt que par rédaction.
    missing_lemmas = Counter()
    orphans_missing_lemma = 0
    for f in orphans:
        targets = {t for t, _ in lex.inflected.get(f, ())}
        if targets:
            orphans_missing_lemma += 1
            missing_lemmas.update(targets)

    stats = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M"),
        "inputs": {"game_list": str(args.game_list), "wiktionary": str(args.wiktionary),
                   "lexique": str(args.lexique) if args.lexique else None, "lang": args.lang},
        "duration_s": round(seconds),
        "wiktionary": {
            "entries_read": lex.entries_read, "entries_kept": lex.entries_kept,
            "lemmas_with_definition": len(lex.lemmas), "flexion_entries": lex.flexion_entries,
            "senses": lex.senses, "examples": lex.examples,
            "definition_text_mb": round(lex.definition_chars / 1e6, 1),
        },
        "game_forms": total,
        "linked_forms": linked,
        "linked_pct": round(100 * linked / total, 2) if total else 0,
        "by_method": dict(methods),
        "lemmas_reached": len(reached),
        "lemmas_with_definition_pct": round(100 * with_def / len(reached), 2) if reached else 0,
        "lemmas_with_ipa_pct": round(100 * with_ipa / len(reached), 2) if reached else 0,
        "lemmas_with_example_pct": round(100 * with_ex / len(reached), 2) if reached else 0,
        "homograph_forms": len(homographs),
        "orphans": len(orphans),
        "orphans_by_length": dict(sorted(orphan_lengths.items())),
        "orphans_lemma_missing_from_extract": orphans_missing_lemma,
        "missing_lemmas": len(missing_lemmas),
    }

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    with open(out / "orphans.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["forme", "longueur", "frequence_lexique"])
        for o in orphans:
            w.writerow([o, len(o), freq.get(o, "")])
    with open(out / "homographs.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["forme", "lemmes"])
        for form in sorted(homographs):
            w.writerow([form, " | ".join(sorted(f"{w_} ({p})" for w_, p in homographs[form]))])

    target_forms, target_defs = 95.0, 90.0
    lines = [
        f"# Phase 1 — couverture du Wiktionnaire sur la liste du jeu ({args.lang})",
        "",
        f"Exécution du {stats['generated_at']}, durée {stats['duration_s']} s.",
        "",
        "| Mesure | Valeur | Seuil cible |",
        "| --- | --- | --- |",
        f"| Formes de la liste du jeu | {total:,} | — |",
        f"| Formes reliées à au moins un lemme | {linked:,} ({pct(linked, total)}) | {target_forms} % |",
        f"| Formes orphelines | {len(orphans):,} ({pct(len(orphans), total)}) | — |",
        f"| Lemmes atteints | {len(reached):,} | — |",
        f"| Lemmes atteints avec une définition | {pct(with_def, len(reached))} | {target_defs} % |",
        f"| Lemmes atteints avec une prononciation | {pct(with_ipa, len(reached))} | — |",
        f"| Lemmes atteints avec un exemple | {pct(with_ex, len(reached))} | — |",
        f"| Formes reliées à plusieurs lemmes (homographes) | {len(homographs):,} | — |",
        "",
        "## Orphelines dont le lemme manque dans l'extraction",
        "",
        f"{orphans_missing_lemma:,} orphelines ont une page de flexion qui renvoie à un lemme absent "
        f"de l'extraction ({len(missing_lemmas):,} lemmes distincts). Elles se récupèrent par une autre "
        "extraction du Wiktionnaire, sans rédaction. Lemmes les plus touchés :",
        "",
        ", ".join(f"{w} ({n})" for w, n in missing_lemmas.most_common(30)) or "aucun",
        "",
        "## Rapprochement par méthode",
        "",
        "| Méthode | Formes |",
        "| --- | --- |",
        *[f"| {m} | {n:,} |" for m, n in methods.most_common()],
        "",
        "## Volume du Wiktionnaire retenu",
        "",
        f"- entrées lues : {lex.entries_read:,} ; entrées de la langue {args.lang} : {lex.entries_kept:,}",
        f"- lemmes avec définition : {len(lex.lemmas):,} ; pages de flexion : {lex.flexion_entries:,}",
        f"- sens : {lex.senses:,} ; exemples : {lex.examples:,} ; texte des définitions : {stats['wiktionary']['definition_text_mb']} Mo",
        "",
        "## Orphelines par longueur",
        "",
        "| Longueur | Formes |",
        "| --- | --- |",
        *[f"| {k} | {v:,} |" for k, v in sorted(orphan_lengths.items())],
        "",
        "## 50 premières orphelines (par fréquence, puis longueur)",
        "",
        ", ".join(orphans[:50]) or "aucune",
        "",
    ]
    (out / "report.md").write_text("\n".join(lines), encoding="utf-8")
    return stats


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--game-list", type=Path, required=True)
    p.add_argument("--wiktionary", type=Path, required=True)
    p.add_argument("--lexique", type=Path)
    p.add_argument("--lang", default="fr")
    p.add_argument("--out", type=Path, default=Path("reports/phase1"))
    args = p.parse_args(argv)

    start = time.time()
    print("Liste du jeu…", file=sys.stderr)
    game = read_game_list(args.game_list)
    print(f"  {len(game):,} formes", file=sys.stderr)
    print("Wiktionnaire…", file=sys.stderr)
    lex = Lexicon()
    lex.load(args.wiktionary, args.lang)
    lexique_forms, freq = ({}, {})
    if args.lexique:
        print("Lexique…", file=sys.stderr)
        lexique_forms, freq = load_lexique(args.lexique)
    print("Rapprochement…", file=sys.stderr)
    matched = match(game, lex, lexique_forms)
    stats = build_report(game, lex, matched, freq, args, time.time() - start)
    print(f"Formes reliées : {stats['linked_pct']} % — rapport dans {args.out}/report.md", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
