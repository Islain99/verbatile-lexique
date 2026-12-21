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
| `GET /v1/{langue}/anagrams?letters=&mode=` | Mots jouables avec un tirage, jusqu'à 2 jokers `?`. `mode=sub` (défaut, une partie du tirage, 10 lettres au plus) ou `exact` (toutes les lettres, 15 au plus). 500 résultats au plus. Un joker vaut 0 point ; `blanks` donne les lettres qu'il remplace. |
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
  premier appel pour une langue (environ 6 s mesurées en ligne, environ 60 Mo pour l'ODS),
  puis rechargé dans les 5 minutes qui suivent la publication d'une nouvelle
  version.
- La recherche par définition s'appuie sur l'index plein texte
  `ix_senses_definition_fts_fr` (migration `0003_search_indexes`).

## Temps de réponse

Mesurés le 21 décembre 2026 depuis un PC de développement, avec `curl`, sur le
service en ligne (`https://verbatile-lex-api.up.railway.app`, base française
complète : 411 430 formes, 86 847 lemmes). Chaque requête lancée deux fois ;
le tableau donne le second appel. Le temps comprend le trajet réseau : `/health`, qui ne fait
presque rien, prend déjà 0,11 s, donc le traitement des routes `/v1` ne
prend que quelques millisecondes à quelques dizaines de millisecondes.

| Requête | Statut | Temps |
|---|---|---|
| `/health` | 200 | 0,11 s |
| `/v1/fr/words/eleve` | 200 | 0,11 s |
| `/v1/fr/words/clefs` | 200 | 0,11 s |
| `/v1/fr/lemmas/48496` (manger) | 200 | 0,11 s |
| `/v1/fr/search?q=chat&mode=prefix` | 200 | 0,12 s |
| `/v1/fr/search?q=animal%20domestique&mode=definition` | 200 | 0,11 s |
| `/v1/fr/anagrams?letters=AERST??` | 200 | 0,16 s |
| `/v1/fr/lists/two-letters` | 200 | 0,11 s |
| `/v1/meta` | 200 | 0,11 s |

Le premier appel à `/anagrams` après un démarrage du service a pris 6,1 s :
c'est le chargement de l'index en mémoire (une fois par langue, puis à
chaque nouvelle publication). Tous les autres premiers appels ont pris entre
0,11 et 0,14 s.
