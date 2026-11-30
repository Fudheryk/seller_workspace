# Identité interne et continuité des annonces eBay

**Dernière modification :** 2026-11-22  
**Statut :** implémenté

## Règle d’unicité

L’identité durable d’une annonce est définie par :

```text
shopId + productId + marketplaceId
```

La marketplace eBay fait partie de l’unicité. Un même produit peut donc avoir
une identité `EBAY_DE` et une identité `EBAY_FR` dans le même shop, sans que
leurs statistiques soient mélangées.

`ebayListingSeries.currentEbayId` contient l’Item ID eBay courant. Les anciens
Item IDs ne sont jamais remplacés ni supprimés : ils restent dans
`ebayListingSeriesMembers` avec leurs dates et leur éventuel prédécesseur.

## Republication et réconciliation

Quand une annonce terminée est recréée pour le même shop, produit et marché :

1. la publication retrouve la série interne existante ;
2. l’ancien Item ID reste membre historique ;
3. le nouvel Item ID devient `currentEbayId` ;
4. la relation `predecessorEbayId` conserve la chaîne de remplacement ;
5. les statistiques brutes restent rattachées à l’Item ID qui les a produites.

Si deux Item IDs sont encore actifs pour la même identité, la série passe en
état `conflict`. Le système ne choisit pas silencieusement lequel supprimer.

## Statistiques

Les tables quotidiennes eBay restent indexées par `(shopId, ebayId, day)`. La
réponse de performance expose en plus `listingSeries`, qui additionne uniquement
les métriques additives : impressions, vues, unités, ventes, frais, publicité
et remboursements. Les prix et taux publicitaires ne sont pas additionnés.

## Migration

La commande suivante installe les tables et rattache les Item IDs déjà connus :

```bash
projects/infra/.venv/bin/python \
  projects/seller_workspace/scripts/maintenance/reconcile_ebay_listing_series.py
```

Le backfill est idempotent. Il n’effectue aucun appel eBay et ne modifie aucune
statistique brute.

La migration `021-listing-lineage-generations` retire également l’ancienne
contrainte qui limitait un produit capturé à un seul brouillon durant toute sa
vie. Un produit conserve désormais plusieurs générations de brouillons. Seule
la génération inachevée ou encore active occupe la destination et bloque une
nouvelle capture.

## Historique

- 2026-11-22 : création après la suppression accidentelle de 32 annonces ;
  ajout de l’unicité shop/produit/marketplace, de `currentEbayId`, de la chaîne
  de remplacement, de l’agrégation statistique par série et migration du lien
  legacy produit/brouillon de 1:1 vers 1:N.
