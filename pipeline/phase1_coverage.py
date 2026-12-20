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
import json
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Dict, Set, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from normalize import game_key  # noqa: E402
from lexique import Lexique  # noqa: E402
from wiktionary import Lexicon, match_forms  # noqa: E402


# ── Lecture ───────────────────────────────────────────────────────

def read_game_list(path: Path) -> Set[str]:
    words = set()
    with open(path, encoding="utf-8") as f:
        for line in f:
            key = game_key(line)
            if key:
                words.add(key)
    return words


# ── Lexique (facultatif) ──────────────────────────────────────────

def load_lexique(path: Path) -> Tuple[Dict[str, Set[str]], Dict[str, float]]:
    """Graphie de jeu → lemmes Lexique, et graphie de jeu → fréquence max."""
    lx = Lexique.load(path)
    return lx.forms, lx.form_freq


# ── Rapprochement ─────────────────────────────────────────────────

def match(game: Set[str], lex: Lexicon, lexique_forms: Dict[str, Set[str]]) -> dict:
    """forme → (méthode du premier lien ou None, ensemble des lemmes)."""
    out = {}
    for form, links in match_forms(game, lex, lexique_forms).items():
        if not links:
            out[form] = (None, set())
            continue
        methods = {m for _, m, _ in links}
        method = "direct" if "direct" in methods else f"flexion ({sorted(methods)[0]})"
        out[form] = (method, {lk for lk, _, _ in links})
    return out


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
        targets = {t for t, *_ in lex.inflected.get(f, ())}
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
