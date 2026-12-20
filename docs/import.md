# Import de la base lexicale (phase 3)

Le pipeline tourne **hors du serveur** (ordinateur de développement), avec
`DATABASE_URL` pointant sur la base Railway (adresse publique :
service Postgres → Variables → `DATABASE_PUBLIC_URL`). Il ne touche aux tables
publiques qu'à la publication.

## 1. Préparer les fichiers

```
mkdir data
curl -L -o data/fr-extract.jsonl.gz https://kaikki.org/dictionary/downloads/fr/fr-extract.jsonl.gz
curl -L -o data/Lexique400.tsv https://lexique.org/databases/Lexique400/Lexique400.tsv
```

Le fichier du Wiktionnaire (≈ 700 Mo) se lit compressé, sans décompression.
La liste du jeu reste dans le dépôt du jeu : `../scrabble_full-stack/backend/api/dictionnaire.txt`.

## 2. Brouillon

```
python pipeline/run_import.py draft --lang fr \
  --game-list ../scrabble_full-stack/backend/api/dictionnaire.txt \
  --wiktionary data/fr-extract.jsonl.gz --lexique data/Lexique400.tsv \
  --out reports/import-fr
```

Durée mesurée : environ 3 minutes. Produit dans `reports/import-fr/` :

| Fichier | Contenu |
| --- | --- |
| `report.md` | Contrôles (bloquants ou non), volumes, rapprochement par méthode |
| `stats.json` | Mêmes chiffres, aussi enregistrés dans `dataset_versions` |
| `review_sample.csv` | 200 fiches tirées au hasard, à relire |
| `orphans.csv` | Formes jouables sans lemme, par fréquence |
| `removed_lemmas.csv` | Lemmes publiés qui disparaîtraient à la publication |

Contrôles bloquants : liste du jeu complète, au moins 95 % de formes reliées,
aucun balisage wiki restant, régression sous 0,5 %. Un brouillon qui échoue est
marqué `rejected` et ne peut pas être publié. Si la régression vient d'une
amélioration voulue du pipeline, relire `removed_lemmas.csv`, puis relancer
avec `--max-regression <pct>` et l'expliquer dans `--notes` à la publication.

## 3. Relecture et publication

1. Relire `review_sample.csv` : moins de 5 % d'erreurs attendues.
2. Publier :

```
python pipeline/run_import.py publish --lang fr --sample-reviewed --notes "Import initial"
```

`--sample-reviewed` est exigé à la première publication. La publication se
fait en une transaction (≈ 20 s) : formes, lemmes et sens gardent leurs
identifiants ; les lemmes `corrected` / `written` et les sens `ai_draft` /
`human` ne sont jamais modifiés (empreinte vérifiée avant et après, sinon
annulation). La version précédente passe `archived`.

## Résultat de référence (base locale, 20 décembre 2026)

| Mesure | Valeur |
| --- | --- |
| Formes jouables | 411 430 (97,07 % reliées) |
| Lemmes | 86 788 |
| Liens forme → lemme | 443 029 |
| Sens | 179 480 |
| Exemples | 219 729 |
| Prononciations | 106 946 |
| Taille de la base | < 1 Go, brouillon compris |
