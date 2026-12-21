# verbatile-lexique

Base lexicale enrichie de Verbatile : définitions, nature, formes, prononciation,
fréquence et données de jeu pour chaque mot jouable. Hébergée à part du jeu
(projet Railway « verbatile-lexique »). La liste ODS / ENABLE du jeu reste la
référence de validité ; cette base décrit les mots.

Documentation de mise en œuvre : https://claude.ai/artifact/62ZNHkzQtVNMKZaa4G63N3

## Contenu du dépôt

| Dossier | Rôle |
| --- | --- |
| `app/` | API FastAPI du service (déployée sur Railway) |
| `alembic/` | Migrations de la base PostgreSQL |
| `docs/admin.md` | Routes d'administration, brouillons IA (phase 7) |
| `pipeline/` | Scripts d'import et de rapprochement, lancés hors serveur |
| `docs/` | Rapports de phase et guide d'exploitation (`docs/exploitation.md`) |
| `tests/` | Tests de l'API et du pipeline |

## Phase 4 — API de lecture

Routes publiques `/v1` : mot, fiche, recherche, anagrammes, listes et
métadonnées, avec limite de débit par IP et sans export de la liste du jeu.
Voir `docs/api.md` et la page `/docs` du service.

## Phase 3 — schéma et import complet

Tables : `game_forms`, `lemmas`, `inflections`, `senses`, `examples`,
`pronunciations`, `sources`, `dataset_versions`, `editorial_changes`
(`app/models.py`, migration `0002_schema`). Import en brouillon, contrôles,
relecture puis publication : voir `docs/import.md`.

## Phase 2 — service déployable

`GET /health` vérifie la base et ses extensions. Mise en place sur Railway,
sauvegardes et Sentry : voir `docs/exploitation.md`.

## Phase 1 — prototype de couverture

Mesure, sans base ni serveur, quelle part de la liste du jeu trouve un lemme et
une définition dans le Wiktionnaire. Python 3.10+, bibliothèque standard seule.

1. Télécharger l'extraction du Wiktionnaire (wiktextract) :
   https://kaikki.org/dictionary/downloads/fr/fr-extract.jsonl.gz (≈ 700 Mo,
   ne pas décompresser : le script lit le .gz en flux).
2. Facultatif : Lexique (https://lexique.org, fichier TSV) pour les formes et
   fréquences.
3. Lancer :

```
python pipeline/phase1_coverage.py \
  --game-list ../scrabble_full-stack/backend/api/dictionnaire.txt \
  --wiktionary data/fr-extract.jsonl.gz \
  --lexique data/Lexique400.tsv \
  --out reports/phase1-fr
```

Sorties : `report.md`, `stats.json`, `orphans.csv`, `homographs.csv`.

La liste ODS n'est jamais copiée dans ce dépôt : elle est sous droits de ses
éditeurs et reste dans le dépôt du jeu.

## Tests

```
pip install -r requirements-dev.txt
python -m pytest -q tests                                  # sans base
TEST_DATABASE_URL=postgresql://… python -m pytest -q tests # avec base (après alembic upgrade head)
```

## Licences des données

Les données tirées du Wiktionnaire et de Lexique sont sous CC BY-SA ; toute
redistribution de la base doit garder cette licence et les crédits.
