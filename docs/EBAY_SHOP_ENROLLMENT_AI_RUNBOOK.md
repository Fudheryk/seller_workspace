# Enrolement d'un shop eBay — mode operatoire pour une IA

## 1. Mission

Ce document permet a une IA operatrice d'enroler un shop interne dans
l'integration eBay sans casser le CSV, les annonces existantes ni les autres
shops. L'IA execute les diagnostics, collecte les choix du vendeur, propose les
commandes et verifie les resultats. Elle ne donne jamais elle-meme le
consentement du vendeur et n'active aucune automatisation sans accord explicite.

Le workflow couvre:

- le choix explicite entre `api` et `manual_csv` (NO API);
- la connexion OAuth d'un compte vendeur au shop interne;
- la decouverte des marketplaces supportees et des annonces existantes;
- la reutilisation ou la creation controlee des Business Policies et de
  l'Inventory Location;
- la configuration marketplace par marketplace;
- l'activation separee des mises a jour prix/stock et de la publication;
- un rapport final exploitable par une autre IA ou un humain.

Ce workflow ne migre aucune annonce Trading vers Inventory. Cette migration
fait l'objet d'une validation et d'une commande distinctes.

## 2. Regles imperatives pour l'IA

1. Ne jamais afficher le contenu de `.env`, un access token, refresh token,
   client secret, token interne de shop ou URL OAuth deja consommee.
2. Commencer par les commandes read-only. Ne pas modifier la base pour
   "corriger" un diagnostic.
3. Ne jamais inventer une adresse, une politique de retour, un transporteur,
   un service de livraison, un cout ou un delai. Ces donnees viennent du vendeur.
4. Reutiliser les policies et locations existantes lorsqu'elles correspondent
   aux choix du vendeur. Ne pas creer de doublon pour simplifier le workflow.
5. Demander une confirmation humaine juste avant chaque commande ayant un
   `--confirm`, `--enable`, `activate`, `opt-in` ou `create-*`.
6. Ne pas relancer automatiquement un POST eBay apres un timeout ou une reponse
   ambigue. Relire d'abord l'etat avec `status`.
7. Une annonce distante inconnue reste `apiModel=unknown`. Un SKU ne permet pas
   de conclure qu'elle est Trading ou Inventory.
8. Ne jamais rattacher automatiquement toutes les annonces du compte vendeur au
   shop. Un meme compte eBay peut contenir des annonces hors perimetre.
9. Garder CSV disponible. L'activation API prix/stock, la creation de listings
   et la publication automatique sont trois decisions independantes.
10. La publication automatique reste `no` lors d'un premier enrolement.

## 3. Entrees a obtenir

L'IA doit connaitre:

- `shop_id` interne;
- mode d'enrolement: `api` ou `manual_csv` (NO API);
- environnement attendu: `production` ou `sandbox`;
- marketplaces souhaitees parmi `EBAY_FR`, `EBAY_DE`, `EBAY_GB`, `EBAY_US`;
- identite du vendeur autorise a consentir sur eBay;
- souhait pour les mises a jour prix/stock: CSV seul, API manuelle ou API auto;
- nombre maximal de mises a jour par run;
- autorisation ou non d'envoyer une quantite zero;
- souhait de creation de listings: desactivee, avec validation, ou publication
  immediate; au premier enrolement, retenir validation humaine;
- pour chaque marketplace sans ressources existantes: choix exacts de paiement,
  expedition et retour;
- si aucune location n'existe: nom, adresse, ville, code postal et pays reels de
  l'entrepot.

Etat connu du deploiement actuel, a verifier et non a supposer:

- shop `1`: compte vendeur multi-marketplace, FR/DE/GB/US envisages;
- shop `11`: EBAY_GB uniquement a ce jour et consentement OAuth propre au
  vendeur concerne.

Pour le shop 11, appliquer également les gates fournisseur et le shadow mode
définis dans `projects/seller_workspace/docs/EBAY_SHOP_11_ENROLLMENT_ROADMAP.md` avant d'activer les
écritures automatiques de prix et stock.

## 4. Sortie obligatoire de l'IA

En fin d'execution ou en cas de blocage, produire un objet de synthese de cette
forme, sans secret:

```json
{
  "shopId": 1,
  "environment": "production",
  "status": "READY_WITH_HUMAN_REVIEW",
  "oauthConnected": true,
  "sellerAccountId": 7,
  "marketplaces": {
    "EBAY_FR": {
      "ready": true,
      "configured": true,
      "enabled": true,
      "missing": []
    }
  },
  "listingAudit": {
    "known": 5,
    "newUnassigned": 142,
    "inconsistent": 0,
    "endedOrMissing": 0
  },
  "priceStockApiEnabled": false,
  "automaticPriceStockEnabled": false,
  "humanActionsPending": [],
  "commandsExecuted": [],
  "warnings": []
}
```

Valeurs de `status` recommandees:

- `BLOCKED_OAUTH`: consentement ou scopes manquants;
- `BLOCKED_SELLER_INPUT`: adresse/policies a confirmer;
- `BLOCKED_EBAY_CONFIGURATION`: ressource eBay absente ou invalide;
- `READY_CSV_ONLY`: compte connecte, API non active;
- `READY_WITH_HUMAN_REVIEW`: creation/publication avec validation humaine;
- `READY_API_UPDATES`: prix/stock API actifs;
- `READY_AUTO_UPDATES`: synchronisation prix/stock 12 heures active.

## 5. Procedure pas a pas

### Etape A — Preflight local, sans ecriture eBay

Verifier les aides des commandes et l'etat actuel. Ne jamais lire `.env` a
l'ecran.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_shop_mode.py status --shop-id SHOP_ID
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_oauth.py status --shop-id SHOP_ID
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_listing_shop.py status --shop-id SHOP_ID
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_automatic_sync.py status --shop-id SHOP_ID
```

Faire choisir le parcours par le vendeur, puis enregistrer ce choix. Pour NO
API:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_shop_mode.py configure \
  --shop-id SHOP_ID --mode manual_csv \
  --confirm SET-EBAY-MODE-SHOP_ID-MANUAL-CSV
```

Pour API:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_shop_mode.py configure \
  --shop-id SHOP_ID --mode api \
  --confirm SET-EBAY-MODE-SHOP_ID-API
```

En mode `manual_csv`, ne pas poursuivre vers OAuth. Le vendeur importe un
export d'annonces Seller Hub pour chaque marketplace. L'outil conserve les
exports CSV sortants existants pour mettre a jour prix et stock. En mode `api`,
poursuivre a l'etape B; le consentement OAuth et l'activation des mises a jour
API restent deux actions distinctes.

Si des mises à jour API sont déjà actives, la commande refuse le basculement
vers `manual_csv`. Désactiver d'abord explicitement l'API avec
`manage_ebay_oauth.py deactivate --shop-id SHOP_ID`; cela évite qu'un shop
affiché NO API continue à recevoir des écritures en arrière-plan.

Un import NO API doit porter sur exactement une marketplace. Demander au
vendeur de filtrer/exporter séparément FR, DE, GB ou US, puis de choisir la même
marketplace dans l'extension. Ne jamais corriger automatiquement une ligne dont
`Listing site` ne correspond pas. Le fichier sert à découvrir les annonces; il
ne fournit pas l'URL fournisseur. Une annonce inconnue reste donc non liée et
ne participe pas aux exports de mise à jour avant association à sa source.

Si le shop n'existe pas ou n'est pas rattache a une plateforme eBay supportee,
arreter avec `BLOCKED_EBAY_CONFIGURATION`. Ne pas choisir un autre shop.

### Etape B — Consentement OAuth vendeur

Si `status` indique `no connected eBay account`, generer un lien a usage unique:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_oauth.py \
  connect-url --shop-id SHOP_ID
```

Transmettre uniquement ce lien au vendeur concerne. L'IA se met en pause: elle
ne se connecte pas a la place du vendeur. Le lien expire apres dix minutes et ne
sert qu'une fois.

Apres confirmation du vendeur:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_oauth.py \
  status --shop-id SHOP_ID
```

Si les scopes `sell.inventory` ou `sell.account` manquent, regenerer un nouveau
consentement OAuth. Ne pas reutiliser un ancien grant.

Le callback OAuth planifie automatiquement une decouverte read-only. Le
dispatcher la prend au prochain passage, sans activer les mises a jour API: le
shop reste `connected_csv` jusqu'a l'etape G2. En cas d'echec, trois tentatives
au maximum sont espacees de trente minutes.

Pour un shop connecte avant l'installation de ce mecanisme, ne pas imposer une
nouvelle autorisation OAuth. Planifier simplement le premier passage:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_oauth.py \
  schedule-discovery --shop-id SHOP_ID
```

### Etape C — Decouverte read-only

Executer une seule fois la decouverte des marketplaces supportees:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/discover_ebay_seller_marketplaces.py \
  --shop-id SHOP_ID
```

Cette commande est un diagnostic immediat ou un moyen de relire l'etat. Elle ne
doit pas etre repetee en boucle: le premier passage est deja planifie par OAuth.

`ready=true` signifie que des policies et une location utilisables existent
pour ce workflow. Cela ne prouve pas une habilitation commerciale eBay. Croiser
avec les annonces actives:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/audit_ebay_seller_listings.py \
  --shop-id SHOP_ID \
  --output-json projects/seller_workspace/var/ebay_listing_dev/shop_SHOP_ID_seller_audit.json
```

Interprétation:

- `known`: annonce deja routee par l'application;
- `new`: annonce du meme vendeur mais non rattachee; ne rien importer;
- `inconsistent`: marketplace locale et distante differentes; bloquer les
  mises a jour de cette annonce jusqu'au diagnostic;
- `ended_or_missing`: ne rien supprimer automatiquement.

Demander au vendeur les marketplaces a activer parmi celles souhaitees. Ne pas
activer les quatre seulement parce qu'elles apparaissent dans le rapport.

### Etape D — Readiness de chaque marketplace retenue

Pour chaque marketplace choisie:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/check_ebay_seller_readiness.py \
  --shop-id SHOP_ID --marketplace EBAY_XX --json
```

Si le rapport est `ready=true`, conserver les IDs existants et passer a l'etape
E. S'il manque des ressources:

1. demander d'abord au vendeur de les creer directement dans eBay;
2. relancer la commande read-only;
3. seulement si le vendeur demande une creation par l'outil, utiliser l'etape
   D-bis ci-dessous.

#### Etape D-bis — Creation controlee, optionnelle

Cette etape necessite `EBAY_LISTING_CREATION_ENABLED=1`. L'IA doit annoncer
chaque ecriture et obtenir l'accord juste avant son execution.

Business Policies, si le vendeur n'est pas deja opt-in:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_seller_onboarding.py \
  opt-in --shop-id SHOP_ID --marketplace EBAY_XX \
  --confirm OPT-IN-BUSINESS-POLICIES-SHOP_ID
```

Generer les modeles a faire remplir, sans inventer les valeurs:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_seller_onboarding.py \
  templates --marketplace EBAY_XX > seller_onboarding_EBAY_XX.json
```

Avant une policy d'expedition, lister les codes eBay reels si necessaire:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_seller_onboarding.py \
  shipping-services --shop-id SHOP_ID --marketplace EBAY_XX --carrier DHL
```

Creer une policy uniquement depuis un fichier approuve par le vendeur:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_seller_onboarding.py \
  create-policy --shop-id SHOP_ID --marketplace EBAY_XX --type fulfillment \
  --input-json fulfillment_policy.json --confirm-seller-terms \
  --confirm CREATE-FULFILLMENT-POLICY-SHOP_ID
```

Repeter avec `payment` et `return` seulement si ces policies manquent. Creer la
location uniquement depuis l'adresse reelle validee:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_seller_onboarding.py \
  create-location --shop-id SHOP_ID --marketplace EBAY_XX \
  --input-json warehouse.json \
  --confirm CREATE-INVENTORY-LOCATION-LOCATION_KEY
```

Apres chaque POST, relancer `status`/`check_ebay_seller_readiness.py` au lieu de
repeter aveuglement la commande de creation.

### Etape E — Enregistrer la configuration marketplace

Choisir les IDs retournes par la readiness. S'il existe plusieurs policies,
demander laquelle utiliser au vendeur. Puis enregistrer et activer exactement
une marketplace:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/configure_ebay_seller_marketplace.py \
  --shop-id SHOP_ID --marketplace EBAY_XX \
  --payment-policy-id PAYMENT_ID \
  --fulfillment-policy-id FULFILLMENT_ID \
  --return-policy-id RETURN_ID \
  --inventory-location-key LOCATION_KEY \
  --enable
```

Relancer ensuite la readiness et la decouverte. Pour un compte multi-marketplace,
repeter D puis E pour chaque marketplace explicitement approuvee. Les IDs de
policies sont propres a la marketplace; ne jamais copier un ID FR vers DE/GB/US.

### Etape F — Initialiser et auditer les routes

Cette commande est idempotente, sauvegarde SQLite lors de la premiere creation
et n'appelle pas eBay:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/init_ebay_listing_routes_schema.py
```

Relancer l'audit vendeur. Ne migrer aucune annonce pendant l'enrolement. Un
eventuel pilote `bulkMigrateListing` appartient a une operation ulterieure avec
ItemID et confirmation explicites.

### Etape G — Activer chaque fonction separement

#### G1. Creation de listings avec review humaine

Premier enrolement recommande:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_listing_shop.py configure \
  --shop-id SHOP_ID \
  --integration-validated yes
```

N'utiliser `integration-validated=yes` qu'apres un test complet sur le compte.
Si aucun test n'a encore reussi, laisser les trois valeurs a `no`.

#### G2. Mise a jour prix/stock par API

Cette activation remplace le canal automatique par API mais ne supprime pas la
possibilite d'export CSV:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_oauth.py activate \
  --shop-id SHOP_ID --max-updates MAX_UPDATES \
  --confirm ENABLE-SHOP_ID
```

Ajouter `--allow-zero` uniquement si le vendeur l'autorise. Sans accord, ne pas
l'ajouter.

#### G3. Synchronisation automatique 12 heures

Ne l'activer qu'apres un cycle manuel prix/stock reussi et accord explicite:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_automatic_sync.py enable \
  --shop-id SHOP_ID --confirm ENABLE-AUTO-SHOP_ID
```

Le dispatcher controle les echeances toutes les cinq minutes mais ne doit pas
rejouer la decouverte complete du vendeur.

## 5bis. Comportement de l'interface produits

L'endpoint authentifie `POST /api/shops/overview` et l'extension affichent les
produits deja rattaches au shop ainsi que les captures/brouillons issus de
l'extension. Trois modes sont possibles:

- `manual_csv`: pas de compte API; le bouton d'export CSV reste disponible;
- `connected_csv`: OAuth et decouverte actifs, mais aucune mise a jour eBay
  automatique;
- `api`: prix/stock passent par le routeur Trading/Inventory pour les seules
  annonces internes connues; l'automatisation 12 heures reste un switch separe.

La decouverte distante n'ajoute aucun produit. Pour les nouvelles integrations,
la seule entree de creation exposee a l'utilisateur est la capture depuis
l'extension Chrome. Les imports GSheet historiques restent en place afin de ne
pas casser les shops manuels existants, mais aucune nouvelle route UI generique
de creation n'est fournie.

## 6. Verification finale

Executer:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_oauth.py status --shop-id SHOP_ID
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/discover_ebay_seller_marketplaces.py --shop-id SHOP_ID
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/audit_ebay_seller_listings.py --shop-id SHOP_ID
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/backfill_ebay_category_memory.py --shop-id SHOP_ID
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_listing_shop.py status --shop-id SHOP_ID
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_automatic_sync.py status --shop-id SHOP_ID
```

L'enrolement est valide uniquement si:

- le compte OAuth correspond au vendeur attendu et les scopes sont presents;
- chaque marketplace activee possede trois policies valides et une location
  active;
- aucun `inconsistent` ne concerne une annonce geree par le shop;
- toutes les annonces gerees ont une route API connue;
- publication automatique reste desactivee sauf decision ulterieure explicite;
- le rapport final de la section 4 est produit.

## 7. Retour arriere fonctionnel

En cas de probleme sur les mises a jour prix/stock:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_automatic_sync.py disable \
  --shop-id SHOP_ID
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_oauth.py deactivate \
  --shop-id SHOP_ID
```

Le shop revient au mode CSV. Cette action ne supprime ni le consentement OAuth,
ni les policies, ni les annonces. Ne supprimer aucune ressource eBay lors d'un
retour arriere.
