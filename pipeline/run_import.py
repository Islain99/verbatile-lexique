# pipeline/run_import.py — import complet d'une langue (phase 3).
#
# Deux commandes, lancées hors du serveur avec DATABASE_URL pointant sur la base :
#
#   draft    lit les sources, rapproche avec la liste du jeu, calcule les données
#            de jeu, charge un BROUILLON (schéma staging), lance les contrôles
#            et écrit le rapport. Ne touche pas aux tables publiques.
#   publish  fusionne le dernier brouillon validé dans les tables publiques,
#            sans toucher au travail humain, puis marque la version publiée.
#
# Exemple :
#   python pipeline/run_import.py draft --lang fr \
#       --game-list ../scrabble_full-stack/backend/api/dictionnaire.txt \
#       --wiktionary data/fr-extract.jsonl.gz --lexique data/Lexique400.tsv \
#       --out reports/import-fr
#   python pipeline/run_import.py publish --lang fr --sample-reviewed
import argparse
import asyncio
import csv
import hashlib
import json
import os
import random
import re
import sys
import time
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path
from typing import List
from urllib.parse import quote

import asyncpg

sys.path.insert(0, str(Path(__file__).resolve().parent))
import staging  # noqa: E402
from game_data import alphagram, hooks, points  # noqa: E402
from frequency_en import WORDFREQ_META, WordFreq  # noqa: E402
from lexique import Lexique  # noqa: E402
from morph_en import make_guesser  # noqa: E402
from normalize import game_key  # noqa: E402
from wiktionary import Lexicon, collect_lemma_details, match_forms  # noqa: E402

# Seuils des contrôles (docs : « Contrôle qualité et couverture »)
MIN_LINKED_PCT = 95.0
MIN_DEFINITION_PCT = 90.0
MAX_REGRESSION_PCT = 0.5
SAMPLE_SIZE = 200
DIRTY_TEXT = re.compile(r"\{\{|\}\}|\[\[|\]\]|<[a-zA-Z/][^>]{0,40}>")

WIKI = {
    "fr": {"code": "wiktionnaire-fr", "name": "Wiktionnaire (extraction wiktextract, kaikki.org)",
           "url": "https://kaikki.org/dictionary/downloads/fr/fr-extract.jsonl.gz",
           "page": "https://fr.wiktionary.org/wiki/"},
    "en": {"code": "wiktionary-en", "name": "Wiktionary (wiktextract extraction, kaikki.org)",
           "url": "https://kaikki.org/dictionary/English/kaikki.org-dictionary-English.jsonl",
           "page": "https://en.wiktionary.org/wiki/"},
}
WIKI_LICENSE = ("CC BY-SA 4.0 / GFDL", "https://creativecommons.org/licenses/by-sa/4.0/")
LEXIQUE_META = ("lexique-4", "Lexique 4.00", "CC BY-SA 4.0",
                "https://creativecommons.org/licenses/by-sa/4.0/",
                "https://lexique.org/databases/Lexique400/Lexique400.tsv")


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def file_version(path: Path) -> str:
    return date.fromtimestamp(path.stat().st_mtime).isoformat()


def database_url() -> str:
    url = os.getenv("DATABASE_URL", "")
    if not url:
        raise SystemExit("DATABASE_URL manquant (adresse de la base lexicale).")
    return url.replace("postgresql+asyncpg://", "postgresql://", 1)


def read_game_list(path: Path) -> List[str]:
    keys = set()
    with open(path, encoding="utf-8") as f:
        for line in f:
            k = game_key(line)
            if k:
                keys.add(k)
    return sorted(keys)


def pct(n: int, d: int) -> float:
    return round(100 * n / d, 2) if d else 0.0


def english_rules(lex):
    """Règles de flexion régulière de l'anglais sur les lemmes en minuscules du Wiktionary."""
    index = {}
    for (word, pos) in lex.lemmas:
        k = game_key(word)
        if k and word == word.lower():
            index.setdefault(k, set()).add(pos)
    return make_guesser(index)


# ── draft ─────────────────────────────────────────────────────────

def build(args) -> dict:
    """Lecture des sources et calcul de tout le brouillon, en mémoire."""
    lang = args.lang
    t0 = time.time()
    print("Liste du jeu…", file=sys.stderr)
    game = read_game_list(args.game_list)
    print(f"  {len(game):,} formes", file=sys.stderr)

    print("Wiktionnaire, premier passage (index)…", file=sys.stderr)
    lex = Lexicon()
    lex.load(args.wiktionary, lang)
    if args.lexique:
        lexique = Lexique.load(args.lexique)
    elif lang == "en":
        # Pas de Lexique en anglais : fréquences wordfreq, sans table forme → lemme
        lexique = WordFreq(lang)
        lexique.index_forms(game)
    else:
        lexique = None
    links = match_forms(game, lex, lexique.forms if lexique else {},
                        rules=english_rules(lex) if lang == "en" else None)
    wanted = {lk for ls in links.values() for lk, _, _ in ls}
    print(f"  {len(wanted):,} lemmes reliés à la liste du jeu", file=sys.stderr)

    print("Wiktionnaire, second passage (contenu)…", file=sys.stderr)
    details = collect_lemma_details(args.wiktionary, lang, wanted)
    hk = hooks(game)
    return {"game": game, "lex": lex, "lexique": lexique, "links": links,
            "details": details, "hooks": hk, "seconds_read": round(time.time() - t0)}


def rows_for(data: dict, lang: str):
    page = WIKI[lang]["page"]
    lexique = data["lexique"]
    game_forms = [(lang, f, len(f), points(f, lang), alphagram(f), *data["hooks"][f]) for f in data["game"]]
    lemmas, senses, examples, prons = [], [], [], []
    for (lemma, pos), rec in sorted(data["details"].items()):
        if len(lemma) > 64:          # limite de lemmas.lemma ; ne concerne que des locutions
            continue
        freq = lexique.frequency(lemma, pos) if lexique else None
        lemmas.append((lang, lemma, pos, game_key(lemma) or lemma.upper(), rec["gender"], freq,
                       page + quote(lemma.replace(" ", "_"))))
        for rank, s in enumerate(rec["senses"], start=1):
            senses.append((lang, lemma, pos, rank, s["definition"], s["tags"], s["topics"]))
            for erank, ex in enumerate(s["examples"], start=1):
                examples.append((lang, lemma, pos, rank, erank, ex["text"], ex["reference"]))
        for ipa, variant in rec["ipa"]:
            prons.append((lang, lemma, pos, ipa, variant))
    inflections = [(lang, form, lk[0], lk[1], method, staging.jsonb(list(feats)) if feats else None)
                   for form, ls in data["links"].items() for lk, method, feats in ls
                   if len(lk[0]) <= 64]
    return game_forms, lemmas, inflections, senses, examples, prons


def checks_for(data: dict, rows, regression: tuple[int, int],
               max_regression: float = MAX_REGRESSION_PCT) -> tuple[dict, dict]:
    game_forms, lemmas, inflections, senses, examples, prons = rows
    total = len(data["game"])
    linked = sum(1 for ls in data["links"].values() if ls)
    with_def = {(r[1], r[2]) for r in senses}
    with_ipa = {(r[1], r[2]) for r in prons}
    dirty = [r[4] for r in senses if DIRTY_TEXT.search(r[4])]
    missing, published = regression
    reg_pct = pct(missing, published)
    stats = {
        "game_forms": total, "linked_forms": linked, "linked_pct": pct(linked, total),
        "orphans": total - linked, "lemmas": len(lemmas), "senses": len(senses),
        "examples": len(examples), "pronunciations": len(prons), "inflections": len(inflections),
        "lemmas_with_definition_pct": pct(len(with_def), len(lemmas)),
        "lemmas_with_ipa_pct": pct(len(with_ipa), len(lemmas)),
        "homograph_forms": sum(1 for ls in data["links"].values() if len({lk[0] for lk, _, _ in ls}) > 1),
        "by_method": dict(Counter(ls[0][1] if ls else "orpheline" for ls in data["links"].values())),
        "regression_missing": missing, "regression_published": published,
        "seconds_read": data["seconds_read"],
    }
    checks = {
        "game_list_complete": {"ok": len(game_forms) == total, "blocking": True,
                               "value": f"{len(game_forms)} / {total}"},
        "forms_linked": {"ok": stats["linked_pct"] >= MIN_LINKED_PCT, "blocking": True,
                         "value": f"{stats['linked_pct']} %", "threshold": f"{MIN_LINKED_PCT} %"},
        "definitions": {"ok": stats["lemmas_with_definition_pct"] >= MIN_DEFINITION_PCT, "blocking": False,
                        "value": f"{stats['lemmas_with_definition_pct']} %", "threshold": f"{MIN_DEFINITION_PCT} %"},
        "clean_text": {"ok": not dirty, "blocking": True, "value": len(dirty),
                       "examples": dirty[:5]},
        "regression": {"ok": reg_pct < max_regression or published == 0, "blocking": True,
                       "value": f"{missing} / {published} ({reg_pct} %)", "threshold": f"< {max_regression} %"},
    }
    return stats, checks


def write_report(out: Path, lang: str, number: int, stats: dict, checks: dict, data: dict, rows) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "stats.json").write_text(json.dumps({"version": number, "stats": stats, "checks": checks},
                                               ensure_ascii=False, indent=2), encoding="utf-8")
    lexique = data["lexique"]
    orphans = sorted((f for f, ls in data["links"].items() if not ls),
                     key=lambda f: (-(lexique.form_freq.get(f, 0.0) if lexique else 0.0), len(f), f))
    with open(out / "orphans.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["forme", "longueur", "frequence_lexique"])
        for o in orphans:
            w.writerow([o, len(o), lexique.form_freq.get(o, "") if lexique else ""])
    # Échantillon de relecture : 200 lemmes au hasard (graine fixe = même échantillon à chaque relance)
    _, lemmas, _, senses, _, _ = rows
    first_sense = {}
    for r in senses:
        first_sense.setdefault((r[1], r[2]), r[4])
    sample = random.Random(number).sample(lemmas, min(SAMPLE_SIZE, len(lemmas)))
    with open(out / "review_sample.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["lemme", "nature", "genre", "premiere_definition", "page_source", "erreur (o/n)", "commentaire"])
        for r in sample:
            w.writerow([r[1], r[2], r[4] or "", first_sense.get((r[1], r[2]), ""), r[6], "", ""])

    blocking_ok = all(c["ok"] for c in checks.values() if c["blocking"])
    lines = [
        f"# Import {lang} — version {number} ({'brouillon valide' if blocking_ok else 'REJETÉE'})",
        "",
        f"Généré le {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC.",
        "",
        "## Contrôles",
        "",
        "| Contrôle | Résultat | Seuil | Bloquant | OK |",
        "| --- | --- | --- | --- | --- |",
        *[f"| {k} | {c['value']} | {c.get('threshold', '—')} | {'oui' if c['blocking'] else 'non'} | "
          f"{'oui' if c['ok'] else 'NON'} |" for k, c in checks.items()],
        "",
        "## Volume",
        "",
        "| Mesure | Valeur |",
        "| --- | --- |",
        *[f"| {k} | {v:,} |" if isinstance(v, int) else f"| {k} | {v} |"
          for k, v in stats.items() if k != "by_method"],
        "",
        "## Rapprochement par méthode",
        "",
        "| Méthode | Formes |",
        "| --- | --- |",
        *[f"| {m} | {n:,} |" for m, n in sorted(stats["by_method"].items(), key=lambda x: -x[1])],
        "",
        "## Avant publication",
        "",
        f"- Relire `review_sample.csv` ({SAMPLE_SIZE} fiches) : moins de 5 % d'erreurs attendues.",
        f"- Puis : `python pipeline/run_import.py publish --lang {lang} --sample-reviewed`",
        "",
    ]
    (out / "report.md").write_text("\n".join(lines), encoding="utf-8")


async def draft(args) -> int:
    data = build(args)
    rows = rows_for(data, args.lang)
    conn = await asyncpg.connect(database_url())
    try:
        async with conn.transaction():
            await staging.reset_staging(conn, args.lang)
            names = ["game_forms", "lemmas", "inflections", "senses", "examples", "pronunciations"]
            cols = {
                "game_forms": ("language", "form", "length", "points", "alphagram", "front_hooks", "back_hooks"),
                "lemmas": ("language", "lemma", "pos", "lemma_key", "gender", "frequency_per_million", "source_url"),
                "inflections": ("language", "form", "lemma", "pos", "method", "features"),
                "senses": ("language", "lemma", "pos", "rank", "definition", "tags", "topics"),
                "examples": ("language", "lemma", "pos", "sense_rank", "rank", "text", "reference"),
                "pronunciations": ("language", "lemma", "pos", "ipa", "variant"),
            }
            for name, r in zip(names, rows):
                n = await staging.copy_rows(conn, name, cols[name], r)
                print(f"  staging.{name} : {n:,} lignes", file=sys.stderr)
            await staging.index_staging(conn)

            regression = await staging.regression_ratio(conn, args.lang)
            removed = await conn.fetch(
                """SELECT l.lemma, l.pos FROM lemmas l
                    WHERE l.language = $1 AND l.status IN ('imported', 'reviewed')
                      AND NOT EXISTS (SELECT 1 FROM staging.lemmas s WHERE s.language = l.language
                                      AND s.lemma = l.lemma AND s.pos = l.pos)
                    ORDER BY 1, 2""", args.lang)
            stats, checks = checks_for(data, rows, regression, args.max_regression)
            wiki = WIKI[args.lang]
            src_ids = {"wiktionary": await staging.register_source(
                conn, wiki["code"], wiki["name"], *WIKI_LICENSE,
                args.source_version or file_version(args.wiktionary), wiki["url"], sha256_of(args.wiktionary))}
            if args.lexique:
                code, name, lic, lic_url, url = LEXIQUE_META
                src_ids["lexique"] = await staging.register_source(
                    conn, code, name, lic, lic_url, file_version(args.lexique), url, sha256_of(args.lexique))
            elif isinstance(data["lexique"], WordFreq):
                code, name, lic, lic_url, url = WORDFREQ_META
                src_ids["frequency"] = await staging.register_source(
                    conn, code, name, lic, lic_url, data["lexique"].version, url, None)
            stats["source_ids"] = src_ids
            blocking_ok = all(c["ok"] for c in checks.values() if c["blocking"])
            number = (await conn.fetchval(
                "SELECT coalesce(max(number), 0) + 1 FROM dataset_versions WHERE language = $1", args.lang))
            # Un seul brouillon à la fois : les brouillons précédents sont rejetés
            await conn.execute(
                "UPDATE dataset_versions SET status = 'rejected' WHERE language = $1 AND status = 'draft'", args.lang)
            await conn.execute(
                """INSERT INTO dataset_versions (language, number, status, stats, checks, game_list_sha256)
                   VALUES ($1, $2, $3, $4::jsonb, $5::jsonb, $6)""",
                args.lang, number, "draft" if blocking_ok else "rejected",
                json.dumps(stats, ensure_ascii=False), json.dumps(checks, ensure_ascii=False),
                sha256_of(args.game_list))
    finally:
        await conn.close()
    write_report(args.out, args.lang, number, stats, checks, data, rows)
    with open(args.out / "removed_lemmas.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["lemme", "nature"])
        w.writerows((r["lemma"], r["pos"]) for r in removed)
    state = "brouillon valide" if blocking_ok else "REJETÉE (contrôle bloquant en échec)"
    print(f"Version {number} : {state}. Rapport : {args.out}/report.md", file=sys.stderr)
    return 0 if blocking_ok else 1


# ── publish ───────────────────────────────────────────────────────

async def do_publish(args) -> int:
    conn = await asyncpg.connect(database_url())
    try:
        await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
        version = await conn.fetchrow(
            """SELECT * FROM dataset_versions WHERE language = $1 AND status = 'draft'
               ORDER BY number DESC LIMIT 1""", args.lang)
        if not version:
            print("Aucun brouillon valide à publier (lancer d'abord « draft »).", file=sys.stderr)
            return 1
        first = not await conn.fetchval(
            "SELECT 1 FROM dataset_versions WHERE language = $1 AND status IN ('published', 'archived')", args.lang)
        if first and not args.sample_reviewed:
            print("Première publication : relire review_sample.csv puis relancer avec --sample-reviewed.",
                  file=sys.stderr)
            return 1
        stats = version["stats"]
        src = stats.get("source_ids", {})
        async with conn.transaction():
            before = await staging.human_work_fingerprint(conn, args.lang)
            result = await staging.publish(conn, args.lang, src.get("wiktionary"), src.get("lexique"))
            after = await staging.human_work_fingerprint(conn, args.lang)
            if before != after:
                raise SystemExit("Le travail humain aurait été modifié : publication annulée.")
            await conn.execute(
                "UPDATE dataset_versions SET status = 'archived' WHERE language = $1 AND status = 'published'",
                args.lang)
            await conn.execute(
                "UPDATE dataset_versions SET status = 'published', published_at = now(), notes = $2 WHERE id = $1",
                version["id"], args.notes)
        # Statistiques à jour tout de suite : sans elles, PostgreSQL ignore les index
        # (recherche plein texte anglaise à 3 s juste après la première publication).
        await conn.execute("ANALYZE game_forms, lemmas, inflections, senses, examples, pronunciations")
    finally:
        await conn.close()
    print(f"Version {version['number']} publiée : {json.dumps(result, ensure_ascii=False)}", file=sys.stderr)
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Import de la base lexicale Verbatile")
    sub = p.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("draft", help="charger un brouillon et produire le rapport")
    d.add_argument("--lang", choices=sorted(WIKI), default="fr")
    d.add_argument("--game-list", type=Path, required=True)
    d.add_argument("--wiktionary", type=Path, required=True)
    d.add_argument("--lexique", type=Path)
    d.add_argument("--source-version", help="date de l'export (défaut : date du fichier)")
    d.add_argument("--out", type=Path, default=Path("reports/import"))
    d.add_argument("--max-regression", type=float, default=MAX_REGRESSION_PCT,
                   help="seuil de régression en %% ; ne le relever qu'après avoir relu la liste "
                        "des lemmes retirés (removed_lemmas.csv), et le noter dans --notes à la publication")
    pb = sub.add_parser("publish", help="publier le dernier brouillon valide")
    pb.add_argument("--lang", choices=sorted(WIKI), default="fr")
    pb.add_argument("--sample-reviewed", action="store_true",
                    help="confirme la relecture de l'échantillon (obligatoire à la première publication)")
    pb.add_argument("--notes", default=None)
    args = p.parse_args(argv)
    return asyncio.run(draft(args) if args.cmd == "draft" else do_publish(args))


if __name__ == "__main__":
    raise SystemExit(main())
