# Fiabilité des créations et régénérations eBay en masse

## Résultat attendu

Une erreur propre à un produit n'arrête jamais le lot. Elle est persistée avec
son étape, sa tentative et son `correlationId`, puis le navigateur passe au
produit suivant. Seules les erreurs classées `global` bloquent le job entier.

La file locale Chrome reste une vue et un exécuteur. La source de vérité est la
file SQLite `ebayBulkJobs` / `ebayBulkJobItems`. Aucun nouvel appel eBay n'est
effectué par ce mécanisme.

## États

- Job : `queued`, `running`, `completed`, `completed_with_errors`, `blocked`,
  `cancelled`.
- Item : `queued`, `leased`, `retry_wait`, `succeeded`, `failed`,
  `needs_action`, `skipped`.
- Un item `leased` possède un worker, un `correlationId` et une expiration. Un
  autre worker ne peut pas le terminer. Après expiration, il redevient
  réclamable, ce qui couvre un redémarrage du navigateur ou du serveur.
- `(jobId, itemKey)` est unique. `requestId` rend également la création du job
  idempotente.

## Politique d'erreurs

| Erreur | Portée | Traitement |
|---|---|---|
| CAPTCHA / Robot Check fournisseur | produit | 5, 10, 15, 30 puis 60 minutes |
| Timeout fournisseur, HTTP 502/503/504 | produit | 30 s, 2 min, 10 min |
| Réponse LLM JSON invalide | produit | 2 relances espacées de 5 s |
| Validation eBay / action opérateur | produit | `needs_action`, relançable |
| Source HTTP 404 | produit | échec terminal, relançable explicitement |
| eBay HTTP 429 | produit | `Retry-After` au minimum, sinon 1/5/15 min |
| eBay HTTP 5xx / 25001 | produit | 30 s, 2 min, 10 min |
| OAuth révoqué, base indisponible, login ChatGPT | global | job `blocked` + message visible |

Les retries automatiques sont bornés. Une fois épuisés, l'item passe en
`failed`; le bouton de reprise réarme seulement les items en échec ou en action
requise, sans dupliquer ceux déjà réussis.

## API interne de la file

Toutes les routes utilisent le `Shop ID` et le token du shop :

- `POST /api/ebay/bulk-jobs` : créer un job `create` ou `regenerate` ;
- `POST /api/ebay/bulk-jobs/<id>/claim` : réclamer atomiquement le prochain item ;
- `POST /api/ebay/bulk-job-items/<id>/heartbeat` : prolonger la lease ;
- `POST /api/ebay/bulk-job-items/<id>/event` : journaliser une étape intermédiaire ;
- `POST /api/ebay/bulk-job-items/<id>/complete` : terminer avec succès/ignoré ;
- `POST /api/ebay/bulk-job-items/<id>/fail` : classifier et persister l'erreur ;
- `POST /api/ebay/bulk-jobs/<id>/retry-failed` : relancer les échecs ;
- `GET /api/ebay/bulk-jobs/<id>?shopId=<shop>` : état, détails et KPI.
- `GET /api/ebay/bulk-jobs/<id>/events?shopId=<shop>` : chronologie d'audit.

Le schéma est créé automatiquement au premier appel. Il n'y a donc aucune
commande de migration obligatoire avant le redémarrage du service.

## Observabilité et KPI

`ebayBulkJobEvents` journalise sans payload sensible : job, item,
`correlationId`, événement, étape, durée, code et portée de l'erreur.
La collecte navigateur ajoute une ligne ordonnée pour le début de tentative,
la page prête, l'échec ou le succès. Une demande concurrente sur le même item
est fusionnée et produit un événement `capture_run_coalesced` au lieu de lancer
une deuxième boucle de retry.

Les réponses structurées refusées sont également conservées dans
`ebayLlmRuns` avec l'étape réelle (`CATEGORY` ou `FIELDS`) et les codes de
validation. Après épuisement des corrections ChatGPT, l'item durable passe en
`needs_action`, l'onglet de conversation reste ouvert pour le diagnostic et la
file poursuit avec le produit suivant. Une nouvelle réclamation réinitialise le
marqueur d'acquittement de l'item afin que son prochain résultat soit bien
persisté.

Le taux de succès exposé par le job est :

`succeededCount / totalCount * 100`

- cible : `>= 97 %` ;
- alerte : `< 93 %` ;
- les `failed` et `needs_action` restent dénombrés et relançables.

Le champ API `kpiStatus` vaut `pending` pendant le traitement, puis `target`,
`below_target` ou `alert` une fois le job terminé.

Exemple d'acceptation sur 100 produits : 97 succès et 3 erreurs donnent un job
`completed_with_errors`, un taux de 97 %, les 3 erreurs étant relançables sans
rejouer les 97 succès.

## Mise en service

```bash
sudo systemctl restart project-flask.service
```

Rechargez ensuite l'extension `0.13.150` dans `chrome://extensions`. Une file
ancienne, créée avant cette version, conserve le mode local historique. Toute
nouvelle création/régénération en masse utilise automatiquement la file
persistante.

L'action **Régénérer les plus anciennes** démarre toujours un nouveau job à
partir de la sélection fraîche du serveur. Une ancienne file locale en pause ou
un workflow eBay déjà en échec est abandonné ; son historique durable reste
consultable. L'action **Reprendre** reste dédiée à la reprise explicite d'une
file interrompue.

Avant son ajout au prompt ChatGPT, l'image principale est réencodée localement
en JPEG haute qualité, limitée à 1 600 pixels sur son plus grand côté et
débarrassée de ses métadonnées. Le fichier original est conservé lorsque le
réencodage ne réduit pas sa taille.
