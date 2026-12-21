# Administration du lexique (phase 7)

Les routes `/v1/admin` servent au tableau de bord admin du jeu. Elles ne sont
jamais appelées par un navigateur : le backend du jeu vérifie que l'utilisateur
est administrateur, puis relaie la demande au service lexical.

## Accès

| En-tête | Valeur |
| --- | --- |
| `X-Service-Key` | La valeur de `LEXICON_SERVICE_KEY`, identique sur les deux services Railway |
| `X-Admin-User` | Courriel ou nom de l'administrateur (défaut `admin`), inscrit au journal `editorial_changes` |

- `LEXICON_SERVICE_KEY` absente côté lexique : **503**, l'administration est fermée.
- Clé absente ou fausse dans la requête : **401**.
- Ces routes ne passent pas par la limite de débit publique.

## Routes

| Méthode et chemin | Effet |
| --- | --- |
| `GET /v1/admin/{lang}/report` | Formes jouables, orphelines, % relié, lemmes par statut, brouillons par statut, 5 dernières versions, 20 dernières modifications |
| `GET /v1/admin/{lang}/orphans` | Formes jouables sans lemme (50 par page), filtres `q` (début), `length`, `without_draft` ; brouillon en cours indiqué |
| `GET /v1/admin/{lang}/lemmas?q=` | Lemmes dont la graphie commence par `q` (pour relier une orpheline) |
| `GET /v1/admin/{lang}/lemmas/{id}` | Fiche complète : sens (y compris non publiés), statut, formes reliées, historique |
| `PUT /v1/admin/{lang}/lemmas/{id}` | Corrige genre, sens (liste ordonnée = nouvel ensemble publié), prononciations ; le lemme passe à `corrected` |
| `POST /v1/admin/{lang}/lemmas` | Rédige une fiche absente des sources (`written`) et la relie aux formes données |
| `POST /v1/admin/{lang}/links` | Relie une forme à un lemme existant (méthode `manual`) |
| `DELETE /v1/admin/{lang}/links?form=&lemma_id=` | Retire un lien `manual` |
| `POST /v1/admin/{lang}/drafts/generate` | Fait rédiger par Claude jusqu'à 10 brouillons (formes données, ou prochaines orphelines sans brouillon) |
| `GET /v1/admin/{lang}/drafts?status=` | Brouillons `pending` (défaut), `approved`, `rejected` ou `failed` |
| `POST /v1/admin/drafts/{id}/approve` | Publie un brouillon relu (champs corrigés possibles) : lemme créé `written` ou lemme existant, lien `manual` |
| `POST /v1/admin/drafts/{id}/reject` | Écarte un brouillon ; la forme n'est plus reproposée automatiquement |

## Travail humain protégé

Le pipeline d'import ne modifie jamais :

- les lemmes `corrected` (fiche importée puis corrigée) et `written` (fiche rédigée) ;
- les sens d'origine `human` ou `ai_draft` ;
- les liens forme → lemme de méthode `manual`.

Chaque modification est inscrite dans `editorial_changes` (avant, après,
auteur, motif). Test d'acceptation :
`tests/test_admin.py::test_human_work_survives_reimport` (corrections,
brouillon approuvé et fiche rédigée survivent à un nouvel import).

## Brouillons IA

- Modèle : `LEXICON_AI_MODEL` (défaut `claude-opus-5-5`), effort
  `LEXICON_AI_EFFORT` (défaut `medium`).
- Sortie structurée : lemme, nature, genre, traits, 1 à 3 définitions,
  confiance et notes pour le relecteur.
- Repli côté serveur activé (`fallbacks="default"`) : si le modèle décline,
  l'API relance la demande sur un autre modèle dans le même appel. Un refus
  ou une erreur donne un brouillon `failed`, qu'on peut relancer.
- `ANTHROPIC_API_KEY` est une variable Railway du service lexical, jamais
  dans le dépôt. Sans elle, la génération répond 503.
- Rien n'est public avant approbation. Une fois approuvée, la fiche porte la
  source « Rédaction Verbatile (relue par l'équipe) », CC BY-SA 4.0, et le
  nom du relecteur.
