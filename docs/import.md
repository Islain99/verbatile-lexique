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

## Anglais (phase 6)

Sources :

- **Wiktionary anglais**, extraction wiktextract de kaikki.org (fichier
  « English », environ 3,4 Go), CC BY-SA 4.0 / GFDL ;
- **wordfreq** (Robyn Speer), CC BY-SA 4.0 : fréquences par million de mots,
  installé par `requirements-dev.txt` (données figées depuis 2021, utilisées
  pour classer les homographes et les orphelines) ;
- pas de Lexique en anglais.

Commandes :

```
curl -L https://kaikki.org/dictionary/English/kaikki.org-dictionary-English.jsonl | gzip -1 > data/en-wiktionary.jsonl.gz
python pipeline/run_import.py draft --lang en \
  --game-list ../scrabble_full-stack/backend/api/dictionnaire_en.txt \
  --wiktionary data/en-wiktionary.jsonl.gz --out reports/import-en
python pipeline/run_import.py publish --lang en --sample-reviewed --notes "Import initial"
```

Règles de rattachement propres à l'anglais (elles valent aussi pour le
français quand le cas se présente) :

1. **Page propre et flexion** : une forme qui a sa page (« dogs », argot) et
   qui est aussi la flexion d'un mot courant (dog) garde les deux liens ;
   l'API les classe par fréquence. Exemple : DOGS → dog, dogs.
2. **Sigles et noms propres** : un lien direct vers une graphie à majuscule
   seulement (« CATS », sigle) ne masque pas le mot courant dont la forme est
   une flexion. Exemple : CATS → cat.
3. **Fautes et abréviations** : les renvois « Misspelling of… » sont ignorés
   (PHASED → phase, pas fazed) ; les abréviations et sigles (« Abbreviation of
   professor ») restent des sens du mot lui-même (PROF, CONDO ont leur fiche)
   mais ne sont jamais suivis pour relier une autre forme (CATS → cat, pas
   catamaran). Le saut d'une variante vers son lemme ne part que d'une
   graphie en minuscules.
4. **Flexion régulière, en dernier recours** (`pipeline/morph_en.py`) : pour
   une forme restée orpheline, les règles d'orthographe anglaises (-s, -ies,
   -es, -ed, -ing, consonne doublée) sont essayées dans un ordre fixe ; seule
   la première qui tombe sur un lemme existant de la bonne nature est gardée.
   Méthode enregistrée : `regle`. Exemple : ACIDNESSES → acidness.

Mesure locale du 21 décembre 2026 : 98,67 % des 172 823 formes ENABLE
reliées, 2 297 orphelines, 112 925 lemmes, environ
249 500 sens ; brouillon en 2 minutes environ.
