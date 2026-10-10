# Shop 11 — enrôlement API et fiabilité prix/stock

Date de référence: 28 septembre 2026.

Ce document est le plan d'exécution dédié au shop 11. Il complète la roadmap
produit et le mode opératoire d'enrôlement, sans remplacer leurs protections.
Le périmètre porte sur les 378 annonces annoncées pour le shop 11, actuellement
sur `EBAY_GB`.

## 1. Baseline à confirmer

| Fournisseur | Produits | Indisponibilité déclarée | Indisponibles estimés |
| --- | ---: | ---: | ---: |
| AliExpress | 40 | 18 % | environ 7 |
| AOSOM | 118 | 11 % | environ 13 |
| VEVOR | 129 | 50 % | environ 65 |
| TBTrade | 10 | 10 % | environ 1 |
| Amazon | 81 | 20 % | environ 16 |
| **Total** | **378** | **environ 27 % pondéré** | **environ 102** |

Les comptes d'indisponibles sont indicatifs, car les taux fournis sont
arrondis. Ils ne justifient ni une suppression ni une mise à zéro avant une
nouvelle observation confirmée.

## 2. Évaluation des sources

La fiabilité de la donnée source et celle de notre intégration sont deux choses
différentes.

| Fournisseur | Source | Fiabilité potentielle | État de l'intégration actuelle | Décision avant activation |
| --- | --- | --- | --- | --- |
| AliExpress | API officielle | Haute tant que le token et la variante sont valides | Le token est relu depuis le stockage; un cron le renouvelle toutes les 12 heures. L'opérateur doit recevoir un email 7 jours avant l'expiration absolue du refresh token. | Conserver après test de bout en bout du cron, de l'email J-7 et de la validation stricte du payload. |
| AOSOM | Feed TXT tabulé | Haute pour prix et stock si le feed est joignable | Le feed doit être téléchargé à chaque cycle. Le dernier fichier valide ne sert de secours que si la requête HTTP échoue. | Conserver après suppression du cache nominal et distinction entre nouvelle vérification et fallback. |
| TBTrade | Feed CSV | Moyenne à haute si le feed est joignable | Même règle qu'AOSOM; le téléchargement configuré est en HTTP. | Conserver après suppression du cache nominal, contrôle d'intégrité et fallback explicite. |
| VEVOR | HTML serveur ou navigateur | Moyenne à haute | Le serveur vérifie directement uniquement lorsque la dernière vérification date de plus de 4 heures. Le navigateur peut rafraîchir plus tôt. | Conserver sans double validation systématique. |
| Amazon | HTML navigateur uniquement | Moyenne avec intervention opérateur | Aucune vérification Amazon n'est effectuée côté serveur. Le navigateur gère le contexte, le CAPTCHA et la collecte. | Must-have via l'extension dédiée. |

Ordre de confiance cible après les corrections: API AliExpress, feed AOSOM,
feed TBTrade, VEVOR serveur/navigateur, puis Amazon navigateur. Amazon n'a pas
de canal serveur de secours.

## 3. Contrat de sécurité commun

Chaque collecte doit produire exactement l'un des états suivants:

- `CONFIRMED_AVAILABLE`: prix, devise, disponibilité et variante cohérents;
- `CONFIRMED_UNAVAILABLE`: rupture explicitement indiquée par la source;
- `UNCONFIRMED`: contenu incomplet, page inattendue, feed absent ou donnée
  contradictoire;
- `AUTH_REQUIRED`: token expiré ou autorisation fournisseur requise;
- `CAPTCHA_REQUIRED`: intervention navigateur nécessaire;
- `NOT_FOUND_CONFIRMED`: disparition confirmée selon la règle propre au
  fournisseur.

Seuls les deux états `CONFIRMED_*` peuvent modifier prix ou quantité. Une
erreur réseau, un token expiré, un CAPTCHA, un feed vide ou un SKU absent d'un
snapshot non validé ne vaut jamais `CONFIRMED_UNAVAILABLE`.

Chaque observation conserve au minimum: shop, produit, listing, fournisseur,
identifiant fournisseur, variante, prix, devise, disponibilité, date de la
source, date de capture, canal, empreinte de page/snapshot et code de qualité.
Une observation trop ancienne ou rattachée à une autre source est refusée.

## 4. Phase 0 — Bloquants avant l'enrôlement

- [ ] Déplacer les identifiants techniques AliExpress vers le gestionnaire de
  secrets, puis renouveler les secrets historiques.
- [ ] Tester en production le cron de renouvellement AliExpress et garantir un
  email unique à J-7 avant l'expiration absolue, avec rappel d'état visible et
  procédure de réautorisation; exposer
  `AUTH_REQUIRED` dans l'interface sans modification produit.
- [ ] Refuser les réponses AliExpress sans produit, variante, devise, prix et
  indicateur de disponibilité cohérents.
- [ ] Vérifier AliExpress dès que `lastVerifiedAt` dépasse 4 heures. Cette
  cadence concerne les produits; elle est distincte du refresh du token qui
  continue toutes les 12 heures.
- [x] Supprimer le cache nominal AOSOM/TBTrade: tenter le téléchargement HTTP
  du feed à chaque cycle de vérification.
- [x] Télécharger dans un fichier temporaire, vérifier en-têtes, nombre de
  lignes et date, puis remplacer atomiquement le dernier snapshot valide.
- [x] Utiliser ce snapshot uniquement lorsque le téléchargement HTTP échoue.
  Son utilisation conserve les dernières valeurs mais ne crée pas une nouvelle
  vérification et ne modifie pas `lastVerifiedAt`.
- [ ] Exiger deux snapshots frais consécutifs avant de confirmer la disparition
  d'un SKU d'un feed.
- [x] Sécuriser le transport TBTrade par HTTPS si le serveur le permet; sinon
  contrôler taille, schéma et empreinte et remonter un avertissement permanent.
- [ ] Appliquer le contrat d'états commun à tous les fournisseurs.

Critère de sortie: un incident fournisseur simulé ne peut modifier ni le prix
ni le stock d'un produit.

## 5. Phase 1 — Enrôlement eBay read-only

Suivre `projects/seller_workspace/docs/EBAY_SHOP_ENROLLMENT_AI_RUNBOOK.md` avec `shop_id=11`:

1. confirmer le propriétaire et obtenir son consentement OAuth;
2. découvrir le compte vendeur et ses marketplaces sans écriture;
3. confirmer `EBAY_GB` et signaler toute autre marketplace réellement trouvée;
4. importer/réconcilier les annonces par shop, marketplace et Item ID;
5. conserver le modèle distant Trading ou Inventory sans migration implicite;
6. laisser les mises à jour API automatiques désactivées;
7. isoler doublons, annonces terminées, violations et associations ambiguës.

Critère de sortie: le nombre d'annonces eBay actives est expliqué et chaque
écart avec les 378 produits de la baseline apparaît dans Review.

### Commandes d'enrôlement du shop 11

Toutes les commandes sont à exécuter depuis `/home/frederic/project`. Elles ne
doivent jamais être précédées d'un affichage de `.env` ou d'un token. Les
commandes de statut et de découverte sont read-only; chaque commande contenant
`configure`, `--enable` ou `activate` constitue une écriture locale ou distante
et exige la validation opérateur indiquée.

#### 1. Préflight read-only

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_shop_mode.py status --shop-id 11
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_oauth.py status --shop-id 11
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_listing_shop.py status --shop-id 11
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_automatic_sync.py status --shop-id 11
```

Le shop doit exister, être actif et ne pas utiliser un autre writer API. En cas
d'incohérence, arrêter ici sans corriger directement SQLite.

#### 2. Choisir le mode API

Après confirmation explicite de l'opérateur:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_shop_mode.py configure \
  --shop-id 11 --mode api \
  --confirm SET-EBAY-MODE-11-API
```

Cette commande sélectionne le parcours API; elle n'active pas encore les
mises à jour de prix et stock.

#### 3. Consentement OAuth

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_oauth.py \
  connect-url --shop-id 11
```

L'opérateur ouvre le lien à usage unique et consent avec le compte vendeur du
shop 11. Ne jamais effectuer ce consentement à sa place. Après le callback:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_oauth.py status --shop-id 11
```

Le statut doit confirmer le bon compte et les scopes eBay requis. Si le shop
était déjà connecté avant la découverte automatique, la planifier une fois:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_oauth.py \
  schedule-discovery --shop-id 11
```

#### 4. Découverte et audit read-only

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/discover_ebay_seller_marketplaces.py \
  --shop-id 11
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/audit_ebay_seller_listings.py \
  --shop-id 11 \
  --output-json projects/seller_workspace/var/ebay_listing_dev/shop_11_seller_audit.json
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/check_ebay_seller_readiness.py \
  --shop-id 11 --marketplace EBAY_GB --json
```

`EBAY_GB` est la marketplace attendue, mais la découverte fait foi. Toute autre
marketplace trouvée est signalée et reste désactivée sans accord explicite. Ne
pas rattacher automatiquement les annonces `new`; résoudre d'abord les 378
produits par Item ID, source et variante.

#### 5. Configuration EBAY_GB

Réutiliser exclusivement les IDs réellement renvoyés par la readiness. Ne pas
copier les valeurs d'un autre shop ou d'une autre marketplace:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/configure_ebay_seller_marketplace.py \
  --shop-id 11 --marketplace EBAY_GB \
  --payment-policy-id PAYMENT_ID \
  --fulfillment-policy-id FULFILLMENT_ID \
  --return-policy-id RETURN_ID \
  --inventory-location-key LOCATION_KEY \
  --enable
```

Si une policy ou une location manque, appliquer la procédure contrôlée de
`projects/seller_workspace/docs/EBAY_SHOP_ENROLLMENT_AI_RUNBOOK.md`; ne rien inventer et obtenir l'accord
du vendeur avant chaque création eBay.

Initialiser ensuite les routes locales, opération idempotente sans écriture
eBay:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/init_ebay_listing_routes_schema.py
```

#### 6. Vérification avant toute écriture prix/stock

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_oauth.py status --shop-id 11
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/discover_ebay_seller_marketplaces.py --shop-id 11
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/audit_ebay_seller_listings.py --shop-id 11
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_listing_shop.py status --shop-id 11
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_automatic_sync.py status --shop-id 11
```

Ne pas poursuivre tant que la réconciliation, la couverture fournisseur et le
shadow mode de ce document ne satisfont pas leurs critères de sortie.

#### 7. Activation contrôlée après shadow mode

Commencer avec une seule mise à jour autorisée par run:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_oauth.py activate \
  --shop-id 11 --max-updates 1 \
  --confirm ENABLE-11
```

Ne pas ajouter `--allow-zero` lors du pilote. Vérifier manuellement le prix et
la quantité eBay après ce premier changement, puis augmenter progressivement
`max-updates`. Activer l'automatisation uniquement après validation du pilote:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_automatic_sync.py enable \
  --shop-id 11 --confirm ENABLE-AUTO-11
```

Cette dernière commande n'est autorisée qu'après implémentation et validation
de la cadence fournisseur à 4 heures, de l'exclusion serveur Amazon et des
alertes à 4 h 30.

#### 8. Retour arrière

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_automatic_sync.py disable \
  --shop-id 11
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_oauth.py deactivate \
  --shop-id 11
```

Attendre la fin du run en cours avant de reprendre un autre canal de mise à
jour. Le rollback ne révoque pas le consentement eBay et ne supprime aucune
annonce.

## 6. Phase 2 — Inventaire et décision de conservation

Construire une matrice exhaustive des listings avec:

- Item ID, SKU/Custom Label et marketplace;
- produit interne et URL fournisseur canonique;
- fournisseur et variante attendue;
- dernière disponibilité et dernier prix confirmés;
- âge de l'observation et canal de collecte;
- état de monitoring, conformité eBay et marge;
- décision `KEEP`, `REVIEW`, `END` ou `MISSING_SOURCE`, avec motif.

Conserver un produit uniquement si sa source et sa variante sont identifiables,
la collecte est reproductible, le produit reste conforme et la marge est
acceptable. Le taux de rupture élevé de VEVOR ne déclenche ni double validation
systématique ni suppression en masse: la prochaine vérification due fait foi.

Critère de sortie: 100 % des annonces sont soit monitorées, soit explicitement
en Review/ignorées; aucune annonce active ne paraît monitorée sans source
confirmée.

## 7. Phase 3 — Extension Chrome de monitoring fournisseur

Créer une extension séparée de l'extension de création afin de limiter les
permissions et les régressions. Son installation suffit: aucune connexion
utilisateur, aucun choix de shop, aucun token eBay et aucun accès direct à
SQLite ne sont demandés.

### Orchestration

- Le serveur prépare une file navigateur pour les produits Amazon et VEVOR
  dont la dernière vérification confirmée date de plus de 2 heures.
- L'extension prend au maximum 5 travaux visibles à la fois. Un dequeue crée
  une lease et un ticket de résultat aléatoire, court et limité au travail. Ce
  ticket protège l'ingestion sans créer de compte ou de connexion opérateur.
- L'utilisateur peut mettre le worker en pause/reprendre et voir les 5 travaux,
  le travail courant, l'état CAPTCHA et le résultat de chaque collecte.
- Après chaque résultat, l'extension acquitte le travail puis demande
  immédiatement au serveur le prochain produit dû pour compléter sa file.
- Chaque résultat sans prix/stock confirmé est conservé dans l'audit et reste
  corrigeable pendant 30 minutes; passé ce délai, le serveur invalide sa lease
  et remet automatiquement le produit dans la queue.
- Amazon est prioritaire; VEVOR complète les emplacements restants.
- L'extension réutilise un nombre borné d'onglets au lieu d'en ouvrir un par
  produit et respecte une cadence configurable.
- Chrome n'est pas considéré comme un ordonnanceur fiable lorsqu'il est fermé:
  les travaux restent en attente côté serveur jusqu'au retour d'un navigateur.

### Collecte Amazon

- limiter la première version à `amazon.co.uk`; ne mettre en queue aucune URL
  Amazon FR, DE, US ou autre marketplace;
- ouvrir l'URL canonique et vérifier ASIN, variante et destination UK;
- lire séparément prix article et frais de livraison dans le DOM rendu, puis
  transmettre le coût fournisseur total `article + livraison` en GBP;
- chaque installation configure exactement un pays Amazon; la première utilise
  `GB`/`amazon.co.uk`. Le pays est envoyé au claim pour empêcher une extension
  UK de réserver un futur job Amazon DE;
- détecter CAPTCHA, page de connexion, mauvaise variante et page inattendue;
- en cas de CAPTCHA, placer le travail en `CAPTCHA_REQUIRED`, garder l'onglet
  ouvert, afficher badge et notification, puis laisser l'opérateur reprendre;
- ne jamais transformer un CAPTCHA ou un prix absent en quantité zéro.
- aucune requête serveur de scraping Amazon ne doit être planifiée, même quand
  la vérification dépasse 4 heures.

### Collecte VEVOR

- l'extension `Supplier Monitor` prend en charge `vevor.de`, `vevor.fr`,
  `vevor.com` et `vevor.co.uk` avec pays et devise strictement liés au domaine;
- reprendre les signaux fiables du contrat d'extraction existant (JSON-LD,
  DOM produit et état de page), sans transmettre le DOM complet;
- capturer un payload canonique minimal; une preuve ambiguë ou contradictoire
  reste `UNCONFIRMED` et ne modifie jamais le produit;
- chaque observation navigateur valide actualise `lastVerifiedAt`; le serveur
  ne reverra alors le produit que lorsque cette date dépassera 4 heures.

### Collecte AOSOM et TBTrade

- l'extension `Supplier Monitor` 0.3 prend en charge `aosom.co.uk` et
  `tbtrade.co.uk` depuis les flux fournisseur officiels;
- le prix AOSOM additionne `2B Product Price` et `shiping_fee`;
- chaque traitement tente le flux HTTP/HTTPS courant; le dernier flux valide
  n'est utilisé qu'après un incident HTTP;
- un fallback, une ligne absente ou un stock ambigu produit `UNCONFIRMED`, ne
  modifie ni prix ni stock et ne renouvelle pas `lastVerifiedAt`.

### Remontée serveur et SQLite

Le `update_product_queue` existant sérialise déjà des écritures pendant un run,
mais il est en mémoire et n'est pas adapté à l'ingestion réseau durable. Le
flux cible est:

```text
Extension sans connexion + ticket de travail à usage unique
→ API d'observations (transaction courte et idempotente)
→ inbox SQLite durable avec lease/retry
→ worker validateur mono-writer
→ historique de crawl + mise à jour products
→ calcul des différences
→ file de mise à jour eBay
```

Réutiliser le modèle durable déjà éprouvé par `ebayBulkJobs` (lease,
heartbeat, correlation ID, reprise après redémarrage), dans des tables dédiées
aux observations fournisseur. Activer WAL/busy timeout, imposer une clé
d'idempotence et ne jamais envoyer un payload DOM complet.

Le serveur garde en parallèle son ordonnanceur fournisseur:

- sélectionner les produits des shops actifs dont `lastVerifiedAt` dépasse
  4 heures;
- exclure systématiquement Amazon de cette sélection;
- vérifier AliExpress, AOSOM, TBTrade, VEVOR et les autres fournisseurs
  compatibles côté serveur; AliExpress suit donc explicitement la cadence de
  4 heures;
- laisser une observation navigateur récente repousser naturellement la
  prochaine vérification serveur de VEVOR.

Critère de sortie: doublon, redémarrage, navigateur concurrent ou perte réseau
ne perdent aucune observation et n'appliquent aucune mise à jour deux fois.

Contrat extension/API: `projects/seller_workspace/docs/SUPPLIER_MONITOR_API.md`.

## 8. Phase 4 — Shadow mode

Pendant au moins 7 jours et jusqu'à couvrir les 378 produits:

- collecter sans écrire sur eBay;
- comparer extension/API/feed aux valeurs actuelles, sans imposer une seconde
  validation VEVOR;
- faire contrôler un échantillon de chaque fournisseur et tous les écarts;
- tester expiration AliExpress, feed vide, SKU absent, CAPTCHA, navigateur
  fermé, observation dupliquée et redémarrage worker;
- mesurer couverture, fraîcheur, latence de queue et faux changements.

Gates minimaux:

- 100 % des produits classés et monitorables ou explicitement exclus;
- 0 mise à jour issue d'un état non confirmé;
- 0 perte/duplication sur les tests de reprise;
- au moins 99 % des observations valides ingérées;
- aucun écart inexpliqué de prix, variante ou disponibilité dans l'échantillon;
- aucune observation active plus vieille que 4 h 30, sauf état opérateur
  explicite (`CAPTCHA_REQUIRED`, `AUTH_REQUIRED`, navigateur hors ligne) déjà
  présent dans l'alerte horaire.

## 9. Phase 5 — Activation progressive des écritures API

1. activer un petit lot de produits à faible risque;
2. synchroniser uniquement les différences confirmées;
3. relire prix et quantité sur eBay après écriture;
4. élargir par fournisseur, puis à 25 %, 50 % et 100 %;
5. maintenir un coupe-circuit global, par fournisseur et par marketplace;
6. exclure les violations eBay, listings terminés et produits en Review;
7. conserver avant/après, source, observation et résultat eBay dans Activity.

Une alerte ou une dégradation stoppe uniquement le fournisseur concerné, sauf
incident global d'authentification eBay ou d'intégrité des données.

## 10. Exploitation et alertes

Le tableau de santé doit afficher par fournisseur:

- couverture monitorée et âge de la dernière observation confirmée;
- taux de disponibilité, d'échec et d'états non confirmés;
- âge/version du feed AOSOM/TBTrade;
- expiration du token AliExpress;
- file, retard, navigateur en ligne et CAPTCHA Amazon;
- nombre de changements attendus, appliqués, refusés et en Review.

Une tâche horaire recherche tous les produits monitorés des shops actifs dont
`lastVerifiedAt` dépasse 4 h 30. Si la liste n'est pas vide, elle envoie à
l'adresse opérateur configurée un email de synthèse avec shop, fournisseur,
nombre de produits, âge maximal et cause connue. Tant que l'incident persiste,
un nouvel état est envoyé au maximum une fois par heure. Le retour sous le seuil
clôt l'incident.

Autres alertes obligatoires: email AliExpress à J-7, feed indisponible,
navigateur absent, CAPTCHA en attente, queue bloquée, hausse anormale des
ruptures et erreur eBay répétée. Une alerte ne doit jamais être compensée par
une valeur de stock inventée.

## 11. Ordre d'exécution recommandé

1. contrat de sécurité et corrections AliExpress/AOSOM/TBTrade;
2. enrôlement read-only et réconciliation des 378 annonces;
3. matrice de conservation et couverture de monitoring;
4. extension Supplier Monitor Amazon UK + VEVOR DE/FR/US/UK;
5. inbox durable et worker d'observations;
6. shadow mode et validation des gates;
7. activation progressive des mises à jour prix/stock.
