# Export d'audit du contenu des annonces eBay

Dernière modification : 4 décembre 2026.

## Objectif

Mettre à plat les annonces d'un shop interne pour permettre une relecture par catégorie eBay.
La commande est strictement en lecture seule : elle ne modifie ni eBay ni la base locale.

## Commande

Depuis `/home/frederic/project` :

```bash
projects/infra/.venv/bin/python \
  projects/seller_workspace/scripts/export_ebay_listing_audit.py 1
```

Le nombre final est l'identifiant du shop interne. Le dossier est créé sous
`projects/seller_workspace/exports/ebay-listing-audit-shop-<id>-<date>/`.

Options utiles :

- `--output-dir CHEMIN` : choisir le dossier de destination ;
- `--include-ended` : inclure les annonces terminées ;
- `--bulk-page-size 100` : régler la taille des pages eBay entre 1 et 200 ;
- `--max-getitem-fallback 25` : limiter strictement les lectures unitaires de secours ;
- `--progress-every 100` : régler la fréquence de l'affichage de progression ;
- `--no-bulk` : revenir explicitement à un `GetItem` par annonce, uniquement pour diagnostic ;
- `--delay 0.2` : augmenter la pause entre deux lectures unitaires de secours.

Par défaut, le titre, la catégorie et la description sont lus par pages avec `GetSellerList`. Les
caractéristiques sont lues par pages avec l'Inventory API puis rapprochées par marketplace et SKU.
`GetItem` n'est utilisé que lorsqu'une annonce manque dans une des deux sources ou que son document
Inventory ne contient aucun aspect. Si plus de 25 fallbacks seraient nécessaires, l'export s'arrête
avant de lancer un traitement massif.

Validation réelle du 4 décembre 2026 sur le shop 1 : 1 571 annonces et descriptions, 15 674 valeurs
de caractéristiques, 1 570 annonces fusionnées par lots et un seul `GetItem` de secours.

## Contenu

Un CSV d'annonces est produit par couple marketplace/catégorie. Il contient les données générales,
la description eBay sans balises HTML, le prix fournisseur, le prix de vente, puis tous les aspects
obligatoires et optionnels connus de la taxonomie.

Un second fichier `__valeurs-autorisees.csv` accompagne chaque catégorie. Il décrit chaque aspect :
statut obligatoire/optionnel, type, mode de saisie, cardinalité, longueur maximale, compatibilité avec
les variations et valeurs autorisées.

Les listes longues et identiques de `Pays d'origine`, `Ursprungsland` et `Country of Origin` ne sont
pas répétées par catégorie. Chaque annexe référence un unique fichier
`<marketplace>__pays-origine__valeurs-autorisees.csv` placé à la racine de l'export.

`manifest.csv` indexe les fichiers et signale les lignes incomplètes. Une erreur de lecture eBay est
visible dans `statut_audit` et `erreur_audit`; elle n'est jamais remplacée silencieusement par un ancien
brouillon. Les champs présents sur une annonce mais absents de la taxonomie courante restent exportés
avec le préfixe `OBSERVÉ HORS TAXONOMIE`.

## Règles de prix

- Une valeur fournisseur sentinelle de `9,99` n'est jamais exportée comme prix d'achat.
- Pour un produit indisponible, le dernier vrai prix fournisseur observé est utilisé.
- Le prix de vente vient du dernier état de synchronisation lorsqu'il est plus récent que la découverte,
  sinon de la dernière découverte eBay.

## Référentiel global des catégories

Le référentiel est séparé de l'audit d'un shop et versionné par marketplace :

```bash
projects/infra/.venv/bin/python \
  projects/seller_workspace/scripts/export_ebay_taxonomy_reference.py EBAY_FR --sync-tree
```

`--sync-tree` commence par lire la version eBay. Si elle est inchangée, le téléchargement complet de
l'arbre est évité. Pour tenter l'archive globale des aspects :

```bash
projects/infra/.venv/bin/python \
  projects/seller_workspace/scripts/export_ebay_taxonomy_reference.py EBAY_FR \
  --sync-tree --sync-aspects
```

Le fichier est téléchargé en flux vers un fichier temporaire, validé intégralement dans une base de
staging, puis importé en une transaction. Une réponse vide, tronquée, d'une autre version ou en erreur
ne remplace jamais le cache valide. Aucun fichier de sauvegarde ou téléchargement temporaire n'est
conservé. Sans `--force-aspects`, aucun appel global n'est effectué quand la version courante est déjà
complète. Le JSON compressé est parcouru en streaming avec `ijson`, sans charger le document complet
en mémoire.

Il produit `categories.csv`, `aspects.csv`, `aspect_values.csv` et `metadata.json` sous
`exports/ebay-taxonomy-reference/<marketplace>/`. `metadata.json` indique explicitement si la
couverture des aspects est complète. Le téléchargement global eBay `fetchItemAspects` pouvant être
très lent ou indisponible, l'export ne prétend jamais être complet lorsque seules les catégories déjà
rencontrées disposent de leurs aspects.

Les CSV ne sont réécrits que si la version de l'arbre ou le cache des aspects a changé. Un second
passage identique retourne `reused: true`. En cas d'indisponibilité de l'archive globale eBay, la
stratégie recommandée est de compléter uniquement les catégories effectivement utilisées ou une
nouvelle catégorie envisagée avec `--category-id`.

Une catégorie feuille nouvelle peut être préparée à la demande sans modifier d'annonce :

```bash
projects/infra/.venv/bin/python \
  projects/seller_workspace/scripts/export_ebay_taxonomy_reference.py EBAY_FR \
  --category-id 20613 --old-category-id 179511
```

La commande récupère et met en cache les aspects de la nouvelle catégorie, puis crée un CSV de
recatégorisation indiquant les champs communs, nouveaux, obligatoires et optionnels.
