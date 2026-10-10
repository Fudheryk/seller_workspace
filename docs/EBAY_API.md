# Synchronisation eBay par API

Le catalogue central des commandes, arguments, effets et exemples se trouve
dans [PYTHON_CLI.md](PYTHON_CLI.md).

## Architecture

Le crawler met a jour les prix et stocks fournisseurs dans `products`. Les
regles de listing (marge, stock automatique, quantite par defaut, deduplication
par ItemID et limite du forfait) sont calculees une seule fois par
`shop.export.get_shop_update_rows`.

Ces lignes peuvent ensuite etre transmises soit au CSV historique, soit a la
Trading API eBay par `projects/seller_workspace/services/ebay`. L'appel `ReviseInventoryStatus` est utilise
car les listings existants sont identifies par `listings.ebayId` et seules la
quantite et le prix doivent etre modifies. eBay accepte quatre listings au plus
par appel; le client decoupe donc automatiquement les lots.

## Configuration OAuth Production

```dotenv
EBAY_ENVIRONMENT=production
EBAY_CLIENT_ID=...
EBAY_CLIENT_SECRET=...
EBAY_RUNAME=...
EBAY_OAUTH_PUBLIC_BASE_URL=https://w3line.pro
EBAY_OAUTH_CALLBACK_URL=https://w3line.pro/ebay/oauth/callback
EBAY_OAUTH_SCOPES=https://api.ebay.com/oauth/api_scope https://api.ebay.com/oauth/api_scope/sell.inventory https://api.ebay.com/oauth/api_scope/sell.account https://api.ebay.com/oauth/api_scope/sell.listing https://api.ebay.com/oauth/api_scope/sell.listing.read https://api.ebay.com/oauth/api_scope/sell.marketing
EBAY_TOKEN_ENCRYPTION_KEY=...
```

`EBAY_CLIENT_ID`, `EBAY_CLIENT_SECRET` et `EBAY_RUNAME` appartiennent a
l'application eBay Production. Le parametre OAuth `redirect_uri` envoye a eBay
est le RuName, pas l'URL HTTP du callback. Le RuName doit etre configure dans le
portail eBay avec l'URL de callback exacte ci-dessus.

L'ancien contrat `createItemDraft` indiquait `sell.item.draft`, mais ce scope
n'est pas attribue a l'application. Le test Production utilise donc le scope
ecrit moderne disponible `sell.listing`, avec `sell.listing.read` pour les
lectures/notifications. Cette compatibilite reste experimentale jusqu'a la
premiere reponse eBay: un HTTP 201 la valide, tandis qu'un HTTP 403 ou
`insufficient_scope` impose une demande d'acces eBay. Toute extension de scopes
impose un nouveau consentement OAuth du shop. `sell.marketing` est requis pour
inscrire une annonce publiee dans une campagne generale Promoted Listings
Standard; sans ce scope, la publication de l'annonce reste possible.

Generer une cle Fernet une seule fois, la copier dans `.env`, puis la conserver
avec les sauvegardes de secrets du serveur:

```bash
projects/infra/.venv/bin/python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

La perte ou le remplacement de cette cle rend les tokens stockes illisibles et
oblige a reconnecter les comptes vendeurs.

Les Access Tokens et Refresh Tokens vendeurs sont obtenus par OAuth et stockes
chiffres dans `ebayAccounts`. Ils ne doivent plus etre saisis dans `.env`, une
Google Sheet, une URL ou un journal.

## Connexion d'un compte vendeur

Le lien OAuth est un secret a usage unique valable dix minutes. Le generer
localement sur le serveur, puis ouvrir l'URL affichee dans un navigateur:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_oauth.py connect-url --shop-id 1
```

Le shop 1 est le compte de test. Les shops 11 et 12 appartiennent au meme
vendeur interne mais correspondent a deux comptes eBay distincts; ils exigent
donc deux consentements OAuth separes.

Verifier ensuite l'etat sans afficher aucun token:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_oauth.py status --shop-id 1
```

Une nouvelle connexion reste volontairement en `updateMode=csv`, avec
`enabled=0` et une limite initiale d'une mise a jour. La connexion OAuth seule
ne bascule donc jamais le workflow historique vers l'API.

Le vendeur doit uniquement ouvrir le lien et accepter l'autorisation. Apres un
test controle, l'administrateur active la publication API du shop 11:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_oauth.py activate \
  --shop-id 11 --max-updates 500 --allow-zero --confirm ENABLE-11
```

`--allow-zero` est necessaire pour pouvoir mettre un listing en rupture de
stock. Pour revenir immediatement au fonctionnement CSV sans supprimer la
connexion OAuth:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_oauth.py deactivate --shop-id 11
```

## Synchronisation automatique

## Emplacement de l'objet par marketplace

La page `Settings` affiche chaque marketplace decouverte pour le compte eBay
du shop. L'adresse saisie est stockee par `(ebayAccountId, marketplaceId)` dans
`ebayMarketplaceItemLocations`. Une cle stable et distincte, par exemple
`w3line_7_ebay_fr`, identifie l'entrepot eBay correspondant.

La sauvegarde cree l'Inventory Location avec
`POST /sell/inventory/v1/location/{merchantLocationKey}` ou met son adresse a
jour avec `POST /sell/inventory/v1/location/{merchantLocationKey}/update_location_details`.
Les offres nouvelles utilisent cette cle. Les regenerations et les
synchronisations remplacent aussi l'ancienne cle des offres Inventory; les
listings Trading recoivent `Country`, `Location` et `PostalCode` avec
`ReviseFixedPriceItem`. Cette verification est executee meme sans changement
de prix ou de stock.

Le schema est installe avec le schema principal:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/init_ebay_listing_schema.py
```

Le scraping cible et la publication eBay sont deux cycles distincts.

### Scraping cible des listings

Toutes les cinq minutes, le dispatcher recherche les produits presents dans le
listing d'au moins un shop dont l'acces est actif et dont la derniere mise a
jour remonte a douze heures ou plus. Les produits partages entre plusieurs
shops sont dedupliques. Cette selection ne depend ni d'une connexion OAuth eBay
ni de l'activation de la publication API: un ancien produit ajoute a un listing
est donc pris en charge dans les cinq minutes suivantes.

Le crawl global nocturne reste en pause. Les produits soumis a un CAPTCHA sont
retires de la selection normale et suivent exclusivement leur file de reprises
a 5, 10, 15, 30 puis 60 minutes.

### Publication automatique via l'API eBay

La publication des prix et stocks a deux interrupteurs independants et tous
deux doivent etre actifs:

1. le compte vendeur est connecte, `shopEbayAccounts.enabled=1`, avec le mode
   `api` ou `both`;
2. `ebayAutomaticSyncSettings.automaticPriceUpdateEnabled=1` pour ce shop.

Installer une fois les deux tables (une sauvegarde SQLite est creee avant la
migration), puis activer explicitement le shop:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/init_ebay_automatic_sync_schema.py
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_automatic_sync.py enable \
  --shop-id 11 --confirm ENABLE-AUTO-11
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_automatic_sync.py status --shop-id 11
```

Le dispatcher ne contacte un fournisseur que pour les produits dus et ne
contacte eBay que pour les shops API dus. Apres une publication reussie, le shop
ne redevient eligible que douze heures plus tard. Apres un echec global de
publication, il reessaie trente minutes plus tard.

Avant chaque publication, les valeurs calculees sont comparees au dernier prix
et stock confirmes par eBay pour le couple shop/ItemID. Les lignes identiques
sont ignorees et une execution sans changement ne genere aucun appel API. Lors
du premier passage sans historique local, les lignes sont envoyees une fois
afin d'etablir cet etat de reference.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/ebay_sync_dispatcher.py
```

Le cron recommande est versionne dans `ops/root_crontab.txt`, avec `flock` et
le journal `logs/ebay-sync-dispatcher.log`. Le crawl global de tous les produits
est en pause; la sauvegarde SQLite reste planifiee independamment.

Quand un CAPTCHA est reconnu, les valeurs courantes sont conservees et une file
SQLite programme des reprises a 5, 10, 15, 30 puis 60 minutes. Apres la cinquieme
reprise infructueuse, la sequence s'arrete. Une reprise reussie ne publie que les
ItemID affectes dans les shops automatiques concernes.

Pour faciliter l'amelioration du parseur Amazon, chaque decision
`AMAZON_UNCONFIRMED` archive les sources HTML des deux observations dans
`data/amazon_unconfirmed/`. Les fichiers HTML sont compresses, accompagnes des
signaux de diagnostic, conserves 14 jours et limites globalement a 250 Mio. Les
pages confirmees ne sont pas archivees.

Pour couper l'automatisation sans toucher a OAuth ni au CSV:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_automatic_sync.py disable --shop-id 11
```

## Export CSV manuel

Le endpoint historique de generation/envoi CSV reste operationnel. Il relit la
configuration du shop et produit le fichier depuis les dernieres donnees deja
persistees dans `products`; il ne declenche plus de scraping. Ainsi, la requete
HTTP reste courte et le scraping est entierement decouple dans le dispatcher.
Cette action envoie toujours un CSV, meme lorsque le shop est active en mode
API; elle ne declenche jamais une publication API.

## Modes de publication

Le mode historique global reste disponible via `EBAY_UPDATE_MODE`:

Modes disponibles:

- `auto`: API si des credentials sont disponibles, CSV sinon;
- `api`: API obligatoire, avec echec explicite si elle n'est pas configuree;
- `csv`: comportement historique uniquement;
- `both`: appel API puis envoi du CSV.

Pour une connexion OAuth stockee en base, l'API n'est consideree comme
configuree que si `shopEbayAccounts.enabled=1` et `updateMode` vaut `api` ou
`both`. L'activation sera faite uniquement apres un test Production controle
sur le shop 1.

`EBAY_ENVIRONMENT=sandbox` utilise les endpoints Sandbox. Les domaines eBay
actuellement geres sont `ebay.com`, `ebay.co.uk`, `ebay.fr` et `ebay.de`.

## Stockage

- `ebayAccounts`: identite stable hashee, identifiant chiffre, tokens chiffres,
  expirations, scopes et etat de la connexion;
- `shopEbayAccounts`: association shop/compte, marketplace et garde-fous;
- `ebayConnectGrants`: liens de connexion a usage unique;
- `ebayOAuthStates`: protection CSRF a usage unique;
- `ebaySyncRuns`: audit technique des executions.
- `ebayAutomaticSyncSettings`: interrupteur par shop, prochaine echeance et
  resultat du dernier cycle automatique;
- `productScrapeRetries`: file durable des reprises CAPTCHA.

Lors du callback OAuth, `GetUser` identifie le compte lie au token. Le webhook
Marketplace Account Deletion peut alors retrouver le compte par le hash de son
EIASToken et supprimer localement ses tokens et associations.

## Limites connues

`ReviseInventoryStatus` ne peut pas modifier un listing cree avec le nouveau
modele Inventory API. Une variation exige aussi son SKU, qui n'existe pas dans
le schema `listings` actuel. Ces deux cas doivent etre migres vers un mapping
SKU/offre avant activation de l'API pour les boutiques concernees.
