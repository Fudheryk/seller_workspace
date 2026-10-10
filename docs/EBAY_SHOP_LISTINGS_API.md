# Référentiel unifié des listings eBay

## Objectif

`ebayDiscoveredListings` représente les annonces observées dans un shop eBay,
qu'elles proviennent de la découverte OAuth/API ou d'un export Seller Hub en
mode NO API. Ce référentiel est local et n'effectue aucune écriture eBay.

La clé fonctionnelle est `shopId + ebayId`. Une marketplace différente pour le
même Item ID crée un conflit au lieu de déplacer silencieusement l'annonce.

Les tables historiques `listings`, `ebayListingRoutes` et
`ebayManualListings` restent opérationnelles. Le référentiel unifié est une vue
de convergence destinée aux futurs écrans Listings, Review et Activity; il ne
change pas encore le canal de synchronisation.

## États

- `linkStatus=linked`: un `productId` interne sûr existe;
- `linkStatus=untracked`: annonce connue, source fournisseur inconnue;
- `linkStatus=conflict`: marketplace ou route incohérente;
- `linkStatus=ignored`: annonce volontairement hors surveillance;
- `remoteState=active|ended|unknown`: état eBay séparé du rattachement;
- `apiModel=trading|inventory|unknown`: API à utiliser pour les futures
  écritures, sans conversion implicite.

Les champs `seenViaApi` et `seenViaCsv` permettent de vérifier la convergence
pendant une migration NO API vers API.

Les anomalies bloquantes sont matérialisées dans `ebayReviewItems`. Cette file
est séparée du rapport de migration afin de pouvoir être affichée et, à terme,
accueillir aussi les incidents de publication et les brouillons à relire.

## Alimentation

### Seller Hub CSV

`POST /api/shops/manual-listings/import` valide une marketplace unique,
conserve l'import historique puis alimente le référentiel. L'opération est
idempotente.

### Découverte API

Le dispatcher d'enrôlement exécute `GetSellerList` en lecture seule, rapproche
les routes locales puis persiste titre, SKU, quantité, prix, devise, format et
catégorie lorsqu'eBay les fournit. Une annonce absente du résultat mais connue
localement reçoit `remoteState=ended`.

Pour la quantité, la lecture groupée demande d'abord `QuantityAvailable`. Si
eBay omet ce champ sur une annonce Trading existante, le même `GetSellerList`
demande aussi `Quantity` et `SellingStatus.QuantitySold`, puis calcule
`max(0, Quantity - QuantitySold)`. Cette solution distingue correctement une
rupture (`0`) d'une quantité réellement inconnue (`null`) sans effectuer un
`GetItem` supplémentaire pour chaque annonce.

Le site Trading `eBayMotors` est normalisé vers `EBAY_US`. Les sites non
encore pris en charge, par exemple `Australia`, restent volontairement
`EBAY_UNKNOWN`: ils bloquent une migration globale au lieu d'être routés vers
la mauvaise marketplace.

## Endpoint Listings

```http
POST /api/shops/listings
Authorization: Bearer <token-shop>
Content-Type: application/json

{
  "shopId": 1,
  "marketplaceId": "EBAY_FR",
  "linkStatus": "untracked",
  "remoteState": "active",
  "search": "lampe",
  "limit": 50,
  "offset": 0
}
```

Tous les filtres sauf `shopId` sont optionnels. `limit` est compris entre 1 et
200. La réponse contient `listings` et:

```json
{
  "pagination": {
    "limit": 50,
    "offset": 0,
    "total": 123,
    "hasMore": true
  }
}
```

## Reprise des données existantes

La commande de backfill rejoue localement les imports Seller Hub déjà stockés
et le dernier audit API persistant. Elle est idempotente et n'appelle jamais
eBay:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/backfill_ebay_discovered_listings.py \
  --shop-id 1
```

Après déploiement, l'exécuter pour chaque shop déjà utilisé. Un nouvel import
CSV ou une nouvelle découverte API maintiendra ensuite le référentiel à jour.

## Endpoint Review

```http
POST /api/shops/review
Authorization: Bearer <token-shop>
Content-Type: application/json

{
  "shopId": 1,
  "source": "api_migration",
  "status": "open",
  "limit": 50,
  "offset": 0
}
```

`source` et `status` sont optionnels. La réponse paginée contient
`reviewItems`. Une réconciliation ouvre ou actualise les anomalies encore
présentes et résout automatiquement les anciennes; elle ne supprime donc pas
l'historique.

## Préparation d'une migration NO API vers API

`manage_ebay_api_migration.py` fige une baseline CSV récente, attend OAuth et
la découverte read-only, puis compare les deux jeux d'Item IDs. Les états
`api_pending_oauth`, `reconciling` et `ready_for_cutover` n'activent jamais les
écritures API. Les listes CSV-only, API-only, conflits et annonces terminées
sont conservées dans le rapport local avant toute future bascule. Les Item IDs
absents d'un côté, dupliqués entre marketplaces, terminés ou incohérents sont
également placés dans Review avec une sévérité bloquante.

La commande `manage_ebay_api_migration.py plan` produit ensuite le rapport
avant/après pour un Item ID pilote. Elle vérifie la convergence CSV/API, la
route marketplace/API, l'absence de Review bloquante et la désactivation de la
synchronisation automatique. Elle n'effectue aucune écriture locale ou eBay.

Après le premier succès d'écriture, `verify` effectue une seule lecture ciblée
(`GetItem` ou `getOffer`). L'état `apiCutoverPilot` est également exposé dans
`POST /api/shops/overview` afin que l'interface affiche `pending`,
`awaiting_verification`, `verified`, `failed` ou `rolled_back` sans lire les
logs serveur.
