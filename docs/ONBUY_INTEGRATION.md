# Intégration OnBuy native

Date : 21 octobre 2026

Cette intégration ajoute OnBuy UK à Seller Workspace sans modifier le modèle
eBay existant. Elle utilise la base principale, les shops, l'authentification
web et `ebayActivityEvents` pour le journal métier. Elle ne constitue pas une
seconde application.

## Nommage des tables

- `marketplace*` contient uniquement les contrats réutilisables par plusieurs
  marketplaces : connexions, destinations, rapprochements catalogue, offres,
  observations concurrentielles, opérations et audit API expurgé.
- `onbuy*` contient les données propres au contrat OnBuy : import brut des
  offres et états des queues asynchrones.
- aucune table `ebay*` n'est migrée ou réécrite par l'initialisation OnBuy.

L'initialisation est additive :

```bash
cd /home/frederic/project
PYTHONPATH=/home/frederic/project projects/infra/.venv/bin/python \
  projects/seller_workspace/scripts/maintenance/init_marketplace_schema.py
```

## Accès

La page native est disponible sur :

```text
/shops/<shopId>/marketplaces/onbuy
```

Elle expose deux vues : « Catalogue et concurrence » et « Mes offres ». Les
routes API appliquent les mêmes droits par shop que Seller Workspace. Les POST
exigent une requête XHR de même origine.

## Configuration

Les secrets restent côté serveur. Une variable suffixée par `_SHOP_<id>` est
prioritaire sur la variable globale correspondante.

```text
ONBUY_ENVIRONMENT=test|live
ONBUY_TEST_CONSUMER_KEY
ONBUY_TEST_SECRET_KEY
ONBUY_LIVE_CONSUMER_KEY
ONBUY_LIVE_SECRET_KEY
ONBUY_READS_ENABLED=true|false
ONBUY_TEST_READS_ENABLED=true|false
ONBUY_LIVE_READS_ENABLED=true|false
ONBUY_TEST_WRITES_ENABLED=true|false
ONBUY_LIVE_API_WRITES_ENABLED=true|false
ONBUY_LIVE_WRITES_ENABLED=true|false
ONBUY_TIMEOUT_SECONDS=30
ONBUY_API_URL=https://api.onbuy.com
```

Les écritures Test et Live sont désactivées par défaut. En Live, les deux
verrous distincts `ONBUY_LIVE_API_WRITES_ENABLED` et
`ONBUY_LIVE_WRITES_ENABLED` doivent être explicitement activés.
L'absence de clés n'empêche ni le démarrage ni l'affichage des données locales.

## Fonctionnel sans clés

- affichage des produits VEVOR rattachés au shop ;
- extraction contrôlée des GTIN et du couple marque/MPN ;
- indication des identités ambiguës et de la revue nécessaire ;
- affichage des rapprochements, offres et observations déjà enregistrés ;
- calcul de prix fail-closed avec remise VEVOR configurable, coûts explicites
  et bénéfice net minimal de 5 GBP ;
- opérations persistantes, leases, idempotence de création et reprises ;
- génération validée du payload de mise à jour d'une offre ;
- affichage de l'état « Connexion OnBuy non configurée ».

## Nécessite des clés Test

- recherche du catalogue par GTIN/MPN ;
- import des offres existantes ;
- lecture `GET /v2/listings/check-winning` ;
- vérification des mappings sur des réponses réelles ;
- validation des queues asynchrones et des niveaux d'écriture autorisés.

## Bloqué avant toute production

- valider en Test les payloads réels de création de produit et d'offre ;
- configurer et dater les commissions, taxes, frais de livraison et taux de
  change : un coût essentiel inconnu bloque la publication ;
- confirmer que la disponibilité VEVOR 0/1 ne représente pas une quantité ;
- définir et valider les destinations England/Wales et leurs codes postaux,
  sans inventer de tarif ni de délai ;
- tester les timeouts après écriture et la réconciliation distante réelle ;
- valider la pagination, les quotas et les contrats de queue avec le compte
  vendeur Test ;
- conserver les écritures Live désactivées jusqu'à validation opérateur.

## Vérification locale

```bash
cd /home/frederic/project/projects/seller_workspace
/home/frederic/project/projects/infra/.venv/bin/python -m pytest -q \
  -o addopts='' tests/test_marketplace_contracts.py \
  tests/test_marketplace_operations.py tests/test_onbuy_mappings.py \
  tests/test_onbuy_client.py tests/test_onbuy_source.py \
  tests/test_onbuy_payloads.py tests/test_onbuy_reconciliation.py \
  tests/test_onbuy_api.py
```

Ces tests utilisent uniquement des bases temporaires et des réponses HTTP
simulées. Ils ne contactent ni OnBuy ni eBay.
