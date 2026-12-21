# API de lecture `/v1`

Routes publiques du service lexical (lecture seule, `GET`). La documentation
interactive est sur la page `/docs` du service. `{langue}` vaut `fr` ou `en`
(l'anglais arrivera avec la base anglaise, phase 6).

## Routes

| Route | Rôle |
|---|---|
| `GET /v1/{langue}/words/{forme}` | Une forme (accents acceptés : `élève` → `ELEVE`) : validité dans la liste du jeu, points, rallonges avant/arrière, lemmes reliés avec deux définitions, prononciation, traits de la flexion et source. |
| `GET /v1/{langue}/lemmas/{id}` | Fiche complète d'un lemme : sens publiés, exemples, prononciations, formes jouables (300 au plus, `forms_total` donne le nombre réel), source. |
| `GET /v1/{langue}/search?q=&mode=&length=&page=` | Recherche. `mode` : `prefix` (défaut), `suffix`, `contains`, `pattern` (`?` = une lettre, `*` = plusieurs) ou `definition` (plein texte dans les définitions, 3 caractères au moins). `length` : 2 à 15. |
| `GET /v1/{langue}/anagrams?letters=&mode=` | Mots jouables avec un tirage, jusqu'à 2 jokers `?`. `mode=sub` (défaut, une partie du tirage, 10 lettres au plus) ou `exact` (toutes les lettres, 15 au plus). 500 résultats au plus. |
| `GET /v1/{langue}/lists/{type}` | Listes utiles : `two-letters`, `three-letters`, `with-j`, `with-k`, `with-q`, `with-w`, `with-x`, `with-y`, `with-z`, `q-without-u`. Filtre `length` facultatif. |
| `GET /v1/meta` | Versions publiées par langue (avec statistiques), sources utilisées et licence des données. |

## Règles

- **Pas d'export de la liste du jeu.** Les recherches et listes renvoient
  50 résultats par page et 20 pages au plus (1 000 résultats ; `total` est
  plafonné d'autant). Une page au-delà de 20 est refusée (422).
- **Limite de débit** : 60 requêtes `/v1` par minute et par adresse IP, plus
  une réserve de 20 (`RATE_LIMIT_PER_MINUTE`, 0 = sans limite). Au-delà :
  réponse 429 avec l'en-tête `Retry-After`. `/health` et `/docs` ne sont pas
  limités. Le compteur est en mémoire : valable tant que le service tourne
  sur une seule instance (au-delà, passer par Redis).
- **CORS** : seuls les domaines de `ALLOWED_ORIGINS`, en `GET`. Un refus 429
  garde ses en-têtes CORS.
- **Seuls les sens publiés sont servis** : les brouillons IA (`pending_review`)
  restent cachés, dans les fiches comme dans la recherche par définition.
- **Attribution** : chaque lemme porte sa source, sa licence et l'URL de la
  page d'origine (dont l'historique donne les auteurs). Le site doit les
  afficher sur la page du mot (CC BY-SA 4.0).
- **Cache** : `Cache-Control: public, max-age=3600` (300 s pour `/v1/meta`).
- **Anagrammes** : l'index (alphagramme → formes) est chargé en mémoire au
  premier appel pour une langue (environ 0,8 s, environ 60 Mo pour l'ODS),
  puis rechargé dans les 5 minutes qui suivent la publication d'une nouvelle
  version.
- La recherche par définition s'appuie sur l'index plein texte
  `ix_senses_definition_fts_fr` (migration `0003_search_indexes`).

## Temps de réponse

Mesurés sur la base française complète, API lancée en local contre la base
Railway (premier appel, sans cache).

| Requête | Statut | Temps |
|---|---|---|
| `/v1/fr/words/eleve` | à mesurer | |
| `/v1/fr/words/clefs` | à mesurer | |
| `/v1/fr/lemmas/{id de manger}` | à mesurer | |
| `/v1/fr/search?q=chat&mode=prefix` | à mesurer | |
| `/v1/fr/search?q=animal%20domestique&mode=definition` | à mesurer | |
| `/v1/fr/anagrams?letters=AERST??` | à mesurer | |
| `/v1/fr/lists/two-letters` | à mesurer | |
| `/v1/meta` | à mesurer | |
