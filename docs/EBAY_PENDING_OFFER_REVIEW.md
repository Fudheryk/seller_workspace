# eBay: offre temporaire à stock nul

## Statut et limites

Ce mécanisme est un palliatif à `createItemDraft`, réservé à une validation en
Sandbox avant toute activation Production. Il crée une vraie annonce Inventory
API, la publie avec une quantité disponible égale à zéro, puis l'active par une
mise à jour de quantité après validation humaine.

Deux hypothèses initiales ont dû être corrigées d'après la documentation eBay:

- avec l'option Out-of-Stock Control, une annonce à zéro reste active mais est
  masquée des résultats de recherche; il ne faut donc pas promettre qu'elle est
  publiquement indexée;
- une annonce créée par Inventory API n'est pas modifiable dans Seller Hub. Les
  corrections doivent être faites dans le brouillon interne, puis une nouvelle
  offre doit être créée. Toutes les révisions ultérieures restent sur Inventory
  API; Trading API est interdit pour ces annonces.

`publishOffer` peut déclencher des frais d'insertion même à stock nul. Le flux
n'est pas un brouillon privé et ne doit pas être généralisé sans vérification de
l'abonnement et des frais du vendeur.

Dans le flux assiste de l'extension, un `publishOffer` confirme est ensuite
raccorde de facon idempotente au modele historique:

1. la routine existante `core.product_records.insert_products` cree ou reutilise
   le produit a partir de son URL fournisseur et l'attache au catalogue du shop;
2. la ligne issue de la base est ajoutee dans **Produits**, juste apres la
   derniere URL renseignee en colonne E, sans vider l'onglet;
3. **Listing** recoit la reference en B, l'ItemID eBay en C, la marge par defaut
   en R et `Validation req.` en T;
4. la validation de donnees de T est reappliquee avant la valeur afin de
   conserver la liste deroulante.

L'operateur relit ensuite l'annonce, ajuste eventuellement la marge en R et
selectionne `Suiveur` en T pour autoriser le futur raccordement prix/stock.

L'extension propose aussi un mode **Publication immediate**. Dans ce cas,
l'Inventory Item et l'Offer non publiee sont prepares avec la valeur
`shopParameters.defaultQuantity` (strictement positive), `publishOffer` passe
directement l'audit a `PUBLISHED_LIVE`, et le raccordement DB/GSheet utilise
`Suiveur`. Le choix reste soumis a la confirmation des frais. Le mode
**Validation requise** conserve exactement le comportement historique a zero.

## Diagnostic de l'erreur 25001

eBay documente `25001` comme une erreur applicative generique HTTP 500 (« A
system error has occurred »), pas comme une erreur de validation de quantite.
La documentation de `ShipToLocationAvailability.quantity` et celle des champs
de publication indiquent au contraire explicitement que la valeur `0` produit
une annonce en rupture de stock. Le stock nul ne doit donc pas etre remplace par
une quantite positive pour contourner `25001`: cela changerait le niveau de
risque du workflow sans traiter la cause documentee.

Dans le cas observe sur le shop 1, le GET de diagnostic a retrouve le SKU avec
la quantite nulle, mais sans `condition` ni `product`: eBay avait conserve un
Inventory Item partiel apres le PUT en erreur. Ce cas est desormais journalise
comme `partial` puis repare par un unique PUT idempotent du payload complet.

## Contrat du service

Le module `projects/seller_workspace/services/ebay/listing/ebay_offer_service.py` expose:

- `create_pending_offer(listing_draft_id, ebay_account_id, marketplace_id,
  dry_run, client, repository) -> PendingOfferResult`: exige un Inventory Item
  et une Offer complets à quantité zéro, écrit l'item puis crée ou reprend
  l'Offer sans la publier;
- `publish_pending_offer(offer_id, client, repository) -> StoredPendingOffer`:
  appelle `publishOffer`, stocke le `listingId` et passe à `PENDING_REVIEW`;
- `create_unpublished_offer(...)` et `publish_unpublished_offer(...)`:
  variantes auditees utilisees par l'extension pour accepter soit zero, soit la
  quantite positive du shop et passer directement a `PUBLISHED_LIVE`;
- `activate_offer(offer_id, quantity, client, repository) -> StoredPendingOffer`:
  exige une quantité entière positive et appelle `updateOffer` avec le payload
  complet audité, car cette opération remplace l'Offer;
- `reject_offer(offer_id, client, repository) -> StoredPendingOffer`: supprime
  une Offer non publiée ou retire une annonce publiée avec `withdrawOffer`.

Le journal `ebayPendingOfferEvents` conserve chaque transition, le SKU, les
identifiants eBay, la quantité et les erreurs. Les états `PUBLISHING`,
`ACTIVATING` et `REJECTING` ne sont pas rejoués automatiquement après un échec:
le résultat distant peut être ambigu et doit être réconcilié manuellement.

Le PUT `createOrReplaceInventoryItem`, identifié par un SKU stable, est la seule
écriture rejouée automatiquement après un HTTP 500/502/503/504 ou une coupure
réseau. Après une pause d'une seconde, le client relit d'abord le SKU avec GET:

- si le payload distant contient déjà tout le payload attendu, le PUT n'est pas
  rejoué;
- si le SKU est absent, partiel (objet « fantôme ») ou si le GET de diagnostic
  échoue, un unique PUT est rejoué avec le payload complet identique;
- le résultat `complete`, `partial`, `absent` ou `get_failed` est conservé dans
  `ebayPendingOfferEvents` pour le support.

Les POST `createOffer` et `publishOffer` ne sont jamais rejoués ainsi, car leur
résultat distant pourrait être ambigu. Une reprise depuis l'état
`INVENTORY_ITEM_CREATED` ne réécrit pas l'Inventory Item. Après l'échec du PUT de
reprise, l'extension affiche **Réessayer la préparation eBay**; cette action
reprend le même brouillon et le même SKU sans publier.

La reprise vérifie aussi que le SKU, les payloads, le nombre d'images, le prix et
la configuration vendeur correspondent encore au brouillon validé. Dans ce cas,
elle réutilise les médias eBay déjà chargés et ne rappelle ni les prérequis
Account, ni Trading `VerifyAddFixedPriceItem`, ni Media. En cas de divergence,
elle bloque la reprise et exige un nouveau brouillon interne afin de ne jamais
envoyer silencieusement une ancienne version.

Lors de la recherche idempotente `GET /offer?sku=...`, eBay peut signaler
l'absence normale d'une Offer par `404/25713` au lieu de retourner une liste
`offers` vide. Ce couple exact est interprete comme « aucune Offer distante » et
autorise l'appel unique `createOffer`. Les autres erreurs 404 restent bloquantes:
elles ne sont pas assimilees a une absence et ne declenchent aucun POST.

Pour une proposition ayant une marque mais aucun MPN fournisseur, le moteur
complete d'abord le brouillon interne avec le texte officiel « identifiant
indisponible » de la marketplace (`Non applicable` sur EBAY_FR, `Does not apply`
sur EBAY_GB, `Nicht zutreffend` sur EBAY_DE), puis la paire
`product.brand`/`product.mpn` et l'aspect MPN localise. ChatGPT peut laisser
l'aspect a null: `complete` accepte ce NEEDS_REVIEW, et `prepare-publication`
applique le repli avant la validation stricte. Cette normalisation n'invente pas
une reference fabricant; elle explicite son absence selon le contrat eBay. Un
ancien payload non publie peut recevoir uniquement cet ajout, sur le meme SKU
et la meme Offer, avec un evenement d'audit `PRODUCT_IDENTIFIER_FALLBACK_APPLIED`.

La reponse Production de `getListingFees` est lue sous la forme
`feeSummaries[].fees[].amount/promotionalDiscount`. Le montant affiche est le
cout net apres remise eBay. Par exemple, un `ListingFee` brut de 0,35 EUR avec
une remise promotionnelle de 0,35 EUR est affiche a 0,00 EUR, conformement au
montant annonce dans Seller Hub. L'ancien format groupe reste accepte pour la
compatibilite des integrations existantes.

## Prérequis vendeur

Avant `create`, la commande vérifie sans écriture:

- les scopes `sell.inventory` et `sell.account`;
- l'accès aux Business Policies et l'existence des politiques de paiement,
  livraison et retour;
- une Inventory Location active;
- l'existence exacte des quatre identifiants configurés localement;
- un compte OAuth dans le même environnement que `EBAY_ENVIRONMENT`;
- une intégration shop marquée validée et un `VALIDATED_DRAFT`.

Diagnostic:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/check_ebay_seller_readiness.py \
  --shop-id SANDBOX_SHOP_ID --json
```

L'enrolement complet est piloté sans valeur inventée par:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_seller_onboarding.py \
  status --shop-id SANDBOX_SHOP_ID
```

Si le consentement OAuth est incomplet, reconnecter le shop avec
`sell.inventory`, `sell.account` et `sell.listing`. Si Business Policies n'est
pas actif, la commande `opt-in` appelle `optInToProgram` avec
`SELLING_POLICY_MANAGEMENT`. Si une policy ou location manque, générer d'abord
les `templates`, faire préciser au vendeur délais, transporteurs, coûts,
destinations, retours et adresse réelle, puis seulement utiliser
`create-policy` ou `create-location`. Les policies existantes sont toujours
réutilisées en priorité.

## Déploiement Sandbox obligatoire

Ne pas réutiliser le shop 1 Production pour ce test. Configurer un shop et un
vendeur Sandbox, puis dans `.env`:

```dotenv
EBAY_ENVIRONMENT=sandbox
EBAY_LISTING_CREATION_ENABLED=1
EBAY_PENDING_OFFER_ENABLED=1
EBAY_PENDING_OFFER_ALLOW_PRODUCTION=0
```

Installer la migration, qui sauvegarde SQLite avant modification:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/init_ebay_listing_schema.py
```

Construire le payload sans écriture. Le prix est calculé automatiquement à
partir du prix fournisseur capturé et de la marge/devise du shop:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_pending_offer.py \
  dry-run --draft-id DRAFT_ID --condition NEW
```

Créer l'Inventory Item et l'Offer non publiée:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_pending_offer.py \
  create --draft-id DRAFT_ID --condition NEW \
  --confirm CREATE-PENDING-OFFER-DRAFT_ID --confirm-image-rights
```

Publier à stock nul, puis inspecter la sortie JSON et le lien public. Ce passage
peut créer des frais, même en Production à quantité zéro:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_pending_offer.py \
  publish --offer-id OFFER_ID \
  --confirm PUBLISH-OUT-OF-STOCK-OFFER_ID
```

La sortie de `publish` constitue la notification interne initiale: elle fournit
le statut, le `listingId`, l'URL publique et Seller Hub. Une notification email
pourra être branchée sur l'événement `PUBLISHED_OUT_OF_STOCK` sans modifier le
cycle de vie.

Après relecture et validation interne, rendre achetable:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_pending_offer.py \
  activate --offer-id OFFER_ID --quantity 3 \
  --confirm ACTIVATE-OFFER-OFFER_ID
```

Rejeter ou consulter l'audit:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_pending_offer.py \
  reject --offer-id OFFER_ID --confirm REJECT-OFFER-OFFER_ID

projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_pending_offer.py \
  status --offer-id OFFER_ID
```

La procédure Sandbox est validée seulement après constat des quatre points:

- publication réussie avec `availableQuantity=0`;
- annonce non achetable et comportement de visibilité observé;
- activation réussie avec une quantité positive;
- retrait réussi et journal local complet.

Production reste bloquée tant que `EBAY_PENDING_OFFER_ALLOW_PRODUCTION=0`.
Après validation Sandbox et décision explicite, les deux flags doivent être à
`1`. L'obtention de `createItemDraft` doit conduire à désactiver ce palliatif.

## Références eBay

- Inventory API overview: <https://developer.ebay.com/api-docs/sell/inventory/static/overview.html>
- `ShipToLocationAvailability.quantity`: <https://developer.ebay.com/api-docs/sell/inventory/types/slr:ShipToLocationAvailabilityWithAll>
- Product identifier unavailable text: <https://developer.ebay.com/api-docs/sell/static/inventory/product-identifier-text.html>
- `getInventoryItem` et erreur generique 25001: <https://developer.ebay.com/api-docs/sell/inventory/resources/inventory_item/methods/getInventoryItem>
- Required fields for publishing: <https://developer.ebay.com/api-docs/sell/static/inventory/publishing-offers.html>
- Managing offers: <https://developer.ebay.com/api-docs/sell/static/inventory/managing-offers.html>
- Inventory errors: <https://developer.ebay.com/api-docs/sell/static/inventory/inventory-error-details.html>
- Inventory locations: <https://developer.ebay.com/api-docs/sell/static/inventory/managing-inventory-locations.html>
