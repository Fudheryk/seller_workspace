# Annonces eBay indisponibles depuis 59 à 60 jours

**État du relevé :** 2026-11-22 19:38 CET  
**Shop :** 1  
**Périmètre voulu :** uniquement les annonces eBay liées à un produit fournisseur
actuellement indisponible depuis 59 ou 60 jours révolus.

## Les deux annonces concernées

| Indisponibilité | Item ID eBay | Marketplace | Produit interne | SKU | Titre | Source fournisseur | État après l'incident |
| ---: | --- | --- | ---: | --- | --- | --- | --- |
| 60 jours | `398365017844` | `EBAY_DE` | `29451` | `w3-1-ebay-de-010641537062-89510cd3342a` | VEVOR 4er-Set Blumenhocker 20x20x90cm Blumenständer | [VEVOR 010641537062](https://www.vevor.de/pflanzenregale-c_10627/vevor-4er-set-blumenhocker-20x20x90cm-blumenstaender-eisen-beistelltisch-modern-kristallvase-gold-galvanisierung-pflanzenhocker-pflanzenstaender-metallstaender-fuer-dekoration-von-bars-hotels-caf-s-p_010641537062) | Terminée par erreur avec le lot le 2026-11-22 |
| 59 jours | `398366267288` | `EBAY_DE` | `26685` | `w3-1-ebay-de-010641405723-cb44c59accc0` | VEVOR Diamant Lochsäge 20, 35, 40, 50, 65 mm | [VEVOR 010641405723](https://www.vevor.de/lochsaegensatz-c_11426/5-in1-20-68mm-lochsaege-set-diamantbohrer-fliesenbohrer-hohlbohrer-kernbohrer-m14-p_010641405723) | Terminée par erreur avec le lot le 2026-11-22 |

## Critère vérifié

- Le dernier relevé fournisseur du produit est `available = 0`.
- Le nombre de jours correspond au nombre de jours révolus entre la date de ce
  relevé et le 2026-11-22 19:38 CET.
- Le produit possède une annonce eBay identifiée dans le périmètre de
  l'incident du 2026-11-22.

Dates de début d'indisponibilité observées :

- produit `29451` : 2026-09-23 03:48:26 CET ;
- produit `26685` : 2026-09-23 22:03:14 CET.

## Exclusions explicites

- Les **32 autres annonces terminées dans le lot de 34** ne répondaient pas au
  critère « indisponible depuis 59 à 60 jours » et doivent être restaurées.
- Les produits internes `27176` et `55068` sont aussi indisponibles depuis 59
  jours, mais aucune annonce locale active ne leur était associée au moment du
  relevé. Ils ne font pas partie des deux annonces à terminer.
- L'annonce `396924858985` / offre `290409032011` a échoué lors du lot et reste
  hors de ce périmètre. Sa suppression ne doit pas être relancée.

## Consigne de restauration

Lors du rollback, restaurer les 32 suppressions hors périmètre et ne pas
recréer les deux Item IDs listés dans ce document. Les anciens Item IDs restent
conservés comme preuve historique même si une restauration produit de nouveaux
identifiants eBay.
