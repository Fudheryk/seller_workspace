# Architecture actuelle

- Date du relevé : 2026-10-21
- Commit de code initialement analysé : `295dfdbfcc37f4776e0b25a12d48316abb5e87a9`.
- Commit ayant ajouté l'étape 1 documentaire : `574b44a`.
- Instantané relu pour l'étape 2 : `574b44a`. Les modifications de l'étape 2
  ne peuvent pas citer leur propre commit avant leur création.

## Fichiers consultés

- `projects/seller_workspace/README.md`
- `projects/seller_workspace/docs/PROJECT_STRUCTURE.md`
- `projects/seller_workspace/docs/PYTHON_CLI.md`
- `projects/seller_workspace/ops/root_crontab.txt`
- `projects/infra/gateway/app.py`
- `projects/infra/gateway/project-flask.service`
- `projects/seller_workspace/services/web_auth_api.py`
- `projects/seller_workspace/services/ebay/oauth.py`
- `projects/seller_workspace/services/ebay/deletion.py`
- `projects/seller_workspace/services/ebay/shop_overview_api.py`
- `projects/seller_workspace/services/ebay/listing/capture_api.py`
- `projects/seller_workspace/services/ebay/listing/assisted_chat_api.py`
- `projects/seller_workspace/services/ebay/listing/bulk_api.py`
- `projects/seller_workspace/services/supplier_monitor/api.py`
- `projects/seller_workspace/services/supplier_monitor/alerts_api.py`
- `projects/seller_workspace/browser_extensions/ebay_listing_capture/manifest.json`
- `projects/seller_workspace/browser_extensions/supplier_monitor/manifest.json`

## Vue d'ensemble du dépôt

Le produit Seller Workspace est isolé sous `projects/seller_workspace`. Le
processus HTTP est toutefois partagé avec les autres produits par le gateway
Flask de `projects/infra/gateway/app.py`. Cette séparation est décrite dans
`projects/seller_workspace/docs/PROJECT_STRUCTURE.md` et matérialisée par les
imports d'initialisation dans `projects/infra/gateway/app.py`.

```text
projects/
├── infra/
│   ├── gateway/
│   │   ├── app.py                    # application Flask partagée
│   │   └── project-flask.service     # unité systemd livrée
│   ├── dev/                            # configuration et dépendances Python
│   └── .venv/                          # interpréteur utilisé par service/cron
└── seller_workspace/
    ├── browser_extensions/
    │   ├── ebay_listing_capture/          # capture et publication assistée
    │   └── supplier_monitor/               # collecte navigateur prix/disponibilité
    ├── contracts/ebay_listing/                # schémas JSON du moteur d'annonce
    ├── core/                                  # chemins, SQLite, logs, retry, utilitaires
    ├── data/                                  # base SQLite et données persistantes
    ├── docs/                                  # documentation produit
    ├── examples/                              # exemples du moteur d'annonce
    ├── iop/                                   # abstraction historique d'entrée/sortie
    ├── ops/                                   # crontab de référence
    ├── product/                               # scraping et persistance fournisseur
    ├── providers/                             # adaptateurs fournisseurs
    │   ├── aliexpress/
    │   ├── amazon/
    │   ├── aosom/
    │   ├── tbtrade/
    │   └── vevor/
    ├── scripts/
    │   ├── app_actions/                   # actions applicatives exécutables
    │   ├── checks/                        # diagnostics fournisseurs
    │   ├── diagnostics/                   # scripts de diagnostic shell
    │   ├── maintenance/                   # CLI, cron, migrations, backfills
    │   └── quality/                       # contrôles de qualité
    ├── services/
    │   ├── ebay/                          # domaine eBay
    │   │   ├── listing/                  # capture, brouillons, publication
    │   │   ├── llm/                      # fournisseurs LLM du listing
    │   │   └── taxonomy/                 # catégories et mémoire Taxonomy
    │   └── supplier_monitor/              # API/file de monitoring navigateur
    ├── sheets/                                 # accès Google Sheets historique
    ├── shop/                                   # actions et données au niveau shop
    ├── tests/                                  # tests du produit
    ├── var/                                    # fichiers générés du moteur listing
    └── web/
        ├── static/                             # JavaScript/CSS de l'interface
        └── templates/                          # pages HTML Flask
```

Les commentaires de cet arbre proviennent de
`projects/seller_workspace/README.md`, de
`projects/seller_workspace/docs/PROJECT_STRUCTURE.md` et des fichiers présents
dans chaque répertoire. Le statut de `iop/` comme abstraction « historique »
est **non vérifié** au-delà de son nom et de `iop/base.py`.

## Modules et rôles observés

| Module | Rôle actuel constaté | Preuve |
|---|---|---|
| `core/` | Chemin de base, connexion SQLite, journalisation, verrous, retry et utilitaires communs. | `core/paths.py`, `core/database.py`, `core/logging.py`, `core/lock_watch.py`, `core/retry.py` |
| `providers/` | Adaptateurs de lecture fournisseur pour AliExpress, Amazon, AOSOM, TBTrade et VEVOR. | `providers/*/service.py`, `providers/*/parser.py`, `providers/*/feed.py` |
| `product/` | Sélection, scraping, workers, historique, persistance, retries et alertes de restock. | `product/runner.py`, `product/worker.py`, `product/persistence.py`, `product/restock_alerts.py` |
| `shop/` | Exports, facturation, factures et actions liées au shop. | `shop/export.py`, `shop/billing.py`, `shop/invoices.py`, `shop/repository.py` |
| `sheets/` | Repositories et traitements Google Sheets encore présents. | `sheets/connection.py`, `sheets/processing.py`, `sheets/product_repository.py` |
| `services/ebay/` | Comptes/OAuth, clients eBay, catalogue découvert, synchronisation, protections, activité, performance et paramètres eBay. | `services/ebay/accounts.py`, `client.py`, `service.py`, `automatic_sync.py`, `performance_collection.py` |
| `services/ebay/performance_scoring.py` | Calcule les composantes, percentiles, score complet ou partiel et confiance à partir d'enregistrements de performance. | `services/ebay/performance_scoring.py`, `tests/test_ebay_performance_scoring.py` |
| `services/ebay/listing_audit.py` | Compare les annonces du vendeur aux projections locales et relève les états administratifs. | `services/ebay/listing_audit.py`, `tests/test_ebay_listing_audit.py` |
| `services/ebay/listing_restrictions.py` | Historise la détection et la levée opérateur des restrictions eBay. | `services/ebay/listing_restrictions.py`, `tests/test_ebay_listing_restrictions.py` |
| `scripts/maintenance/audit_performance_scores.py` | CLI de diagnostic en lecture des scores et de leur distribution. | `scripts/maintenance/audit_performance_scores.py` |
| `services/ebay/listing/` | Capture des sources, brouillons produit/annonce, assistance ChatGPT, revue, médias et publication. | `services/ebay/listing/capture_api.py`, `assisted_chat_api.py`, `schema.py`, `publisher.py` |
| `services/ebay/taxonomy/` | Résolution de catégories, appels Browse/Taxonomy et mémoires de choix/rejet. | `services/ebay/taxonomy/*.py` |
| `services/supplier_monitor/` | File distribuée, leases, observations, traitement serveur et API consommée par l'extension. | `services/supplier_monitor/api.py`, `repository.py`, `processor.py` |
| `services/web_auth*.py` | Utilisateurs, sessions web et association utilisateur→shop. | `services/web_auth.py`, `services/web_auth_api.py` |
| `web/` | Interface serveur rendue et ressources statiques Seller Workspace. | `web/templates/*.html`, `web/static/*.js`, `web/static/*.css` |
| `contracts/ebay_listing/` | Contrats JSON d'entrée, de catégorie, de listing et de feedback. | `contracts/ebay_listing/*.schema.json` |
| `browser_extensions/` | Deux clients Chrome Manifest V3 : Listing Capture et Supplier Monitor. | `browser_extensions/*/manifest.json` |

## Points d'entrée HTTP

### Processus Flask

`projects/infra/gateway/project-flask.service` exécute
`python -m projects.infra.gateway.app`. L'objet Flask est construit directement
dans `projects/infra/gateway/app.py`; il n'existe pas de factory `create_app`
dans ce fichier.

Le gateway initialise les composants Seller Workspace suivants :

- suppression de compte eBay : `services/ebay/deletion.py` ;
- OAuth eBay : `services/ebay/oauth.py` ;
- capture Listing : `services/ebay/listing/capture_api.py` ;
- assistant Listing : `services/ebay/listing/assisted_chat_api.py` ;
- workspace shop : `services/ebay/shop_overview_api.py` ;
- authentification web : `services/web_auth_api.py` ;
- file Supplier Monitor : `services/supplier_monitor/api.py`.

Ces enregistrements sont visibles dans `projects/infra/gateway/app.py`. Le
gateway initialise aussi Thai-English ; ce composant est seulement signalé ici
comme cohabitant du processus, sans le documenter
(`projects/infra/gateway/app.py`).

### Familles de routes Seller Workspace

| Famille | Préfixes observés | Fichier |
|---|---|---|
| Authentification web | `/api/auth/*` | `services/web_auth_api.py` |
| Connexion OAuth et confidentialité eBay | `/ebay/*` | `services/ebay/oauth.py` |
| Suppression de compte eBay | `/eb/adne` | `services/ebay/deletion.py` |
| Capture/régénération des sources | `/api/ebay/listing-sources*`, `/api/ebay/listing-regeneration/*` | `services/ebay/listing/capture_api.py` |
| Assistant de publication | `/api/ebay/listing-assistant/*` et routes de brouillon/publication associées | `services/ebay/listing/assisted_chat_api.py` |
| Jobs bulk Listing Capture | `/api/ebay/bulk-jobs*` | `services/ebay/listing/bulk_api.py`, enregistré par `capture_api.init_app` |
| Workspace shop | `/api/shops/*` | `services/ebay/shop_overview_api.py` |
| Supplier Monitor | `/api/supplier-monitor/*` | `services/supplier_monitor/api.py` |
| Alertes de destination | `/api/shops/<shop_id>/destination-alerts*` | `services/supplier_monitor/alerts_api.py`, enregistré par `shop_overview_api.init_app` |
| Pages HTML et assets | `/login`, `/dashboard`, `/shops/<shop_id>/{overview,listings,review,activity,aspects,performance,alerts,settings,onboarding}` et `web/templates`, `web/static` | `services/web_auth_api.py`, `web/` |

`services/ebay/shop_overview_api.py` sert les données JSON sous
`/api/shops/*`; il ne rend pas ces pages HTML. La mention inverse dans la
première version de ce document était erronée
(`services/web_auth_api.py`, `services/ebay/shop_overview_api.py`).

## Points d'entrée CLI

La convention d'exécution est l'interpréteur
`projects/infra/.venv/bin/python` depuis `/home/frederic/project`
(`docs/PYTHON_CLI.md`).

- `scripts/app_actions/` contient les actions applicatives ; les quatre actions
  historiques Google Sheets y retournent actuellement le code 2, tandis que
  `alertRestock.py` et `crawl_website.py` restent exécutables
  (`docs/PYTHON_CLI.md`).
- `scripts/maintenance/` contient les initialiseurs de schéma, commandes OAuth,
  onboarding, diagnostics, collectes, backfills, sauvegarde et dispatcher ; les
  fonctions `main()`/blocs `__main__` sont présents dans ces fichiers
  (`scripts/maintenance/*.py`).
- `scripts/checks/` et `scripts/diagnostics/` regroupent les diagnostics
  fournisseurs (`scripts/checks/*`, `scripts/diagnostics/*`).
- `scripts/quality/` contient le contrôle de taille des adaptateurs fournisseurs
  (`scripts/quality/check_provider_sizes.py`).
- Le catalogue documenté des commandes et de leur caractère lecture/écriture
  se trouve dans `docs/PYTHON_CLI.md`.

## Cron et dispatcher

Le fichier de référence est `ops/root_crontab.txt`. Il déclare actuellement :

| Fréquence | Entrée | Preuve |
|---|---|---|
| Toutes les minutes | Application des observations Supplier Monitor. | `ops/root_crontab.txt`, `scripts/maintenance/process_supplier_monitor_observations.py` |
| Toutes les 5 minutes | Dispatcher de synchronisation sous `flock`, limité à quatre minutes. | `ops/root_crontab.txt`, `scripts/maintenance/ebay_sync_dispatcher.py` |
| Toutes les 30 minutes | Alertes restock. | `ops/root_crontab.txt`, `scripts/app_actions/alertRestock.py` |
| Toutes les heures | Healthcheck. | `ops/root_crontab.txt`, `scripts/maintenance/hourly_healthcheck.py` |
| Toutes les heures | Déclenchement de la rétention Supplier Monitor, bornée en interne à une purge toutes les six heures. | `ops/root_crontab.txt`, `scripts/maintenance/prune_supplier_monitor_history.py` |
| À H+05 | Rafraîchissement des limites de vente eBay. | `ops/root_crontab.txt`, `scripts/maintenance/refresh_ebay_selling_limits.py` |
| Tous les jours à 06:20 | Collecte de performance Listing. | `ops/root_crontab.txt`, `scripts/maintenance/collect_listing_performance.py` |
| Toutes les 12 heures | Sauvegarde et rafraîchissement du jeton AliExpress. | `ops/root_crontab.txt`, `scripts/maintenance/backup_project.py`, `refresh_aliexpress_token.py` |
| Mensuel | Dispatch de facturation. | `ops/root_crontab.txt`, `scripts/maintenance/billing_dispatch.py` |

Le crawl global et le rafraîchissement Google Sheets sont commentés dans ce
fichier. Le 21 octobre 2026, `crontab -l` répondait « no crontab for
frederic ». La lecture du crontab root n'a pas été possible sans mot de passe
sudo. `/etc/cron.d` ne contenait que `certbot` et `e2scrub_all`. Les entrées de
`ops/root_crontab.txt` sont donc la configuration versionnée, mais leur
installation effective sous root reste **non vérifiée**.

## Extensions Chrome

### W3Line eBay Listing Capture

Extension Manifest V3, version `0.13.151`, avec service worker
`background.js`, popup/panneau latéral `popup.html`, scripts VEVOR et overlay
de régénération eBay. Les domaines autorisés sont déclarés dans
`browser_extensions/ebay_listing_capture/manifest.json`. La logique ChatGPT est
dans `chatgpt_page.js` et les overlays dans `content/`.

### W3Line Supplier Monitor

Extension Manifest V3, version `0.4.11`, avec service worker `background.js`,
collecteur Amazon UK (`amazon_page.js`) et collecteur VEVOR
(`vevor_parser.js`, `vevor_page.js`). Les permissions couvrent aussi AOSOM UK,
TBTrade UK et leur feed S3 ; aucun content script dédié AOSOM/TBTrade n'est
déclaré dans le manifeste
(`browser_extensions/supplier_monitor/manifest.json`,
`browser_extensions/supplier_monitor/feed_parser.js`).

Le dimensionnement, les mesures de référence et l'ordre de montée en charge
sont documentés dans
[SUPPLIER_MONITOR_CAPACITY_PLAN.md](../SUPPLIER_MONITOR_CAPACITY_PLAN.md).

## Intégrations observées

### eBay

- OAuth utilisateur et renouvellement des jetons :
  `services/ebay/oauth.py`, `services/ebay/accounts.py`.
- Trading API XML : découverte/audit des annonces, révision de contenu et
  états administratifs via `services/ebay/client.py`.
- REST Sell Inventory, Account, Analytics, Fulfillment, Marketing, Feed,
  Metadata et Listing : `services/ebay/inventory_client.py`,
  `rest_client.py`, `performance_collection.py`,
  `listing/marketing_client.py`, `active_inventory_report.py` et
  `listing/item_draft_client.py`.
- Buy Browse et Taxonomy :
  `services/ebay/taxonomy/browse_category_discovery.py` et les modules de
  `services/ebay/taxonomy/`.
- `getRateLimits` utilise un jeton d'application client-credentials distinct
  du jeton vendeur et son observation est enregistrée dans
  `ebayAnalyticsQuotaObservations` (`services/ebay/ebay_api_quota.py`,
  `services/ebay/app_tokens.py`).

Les appels, scopes et endpoints exacts ne sont pas centralisés dans un seul
client : les clients Trading, REST générique, Inventory, Marketing et Item
Draft sont séparés dans les fichiers cités.

### Jetons et identifiants

`ebayAccounts.userIdEncrypted`, `refreshTokenEncrypted` et
`accessTokenEncrypted` sont chiffrés par Fernet avec la clé d'environnement
`EBAY_TOKEN_ENCRYPTION_KEY`. Les identifiants de rapprochement sont hachés en
SHA-256 (`services/ebay/accounts.py`). Les secrets ne sont pas reproduits ici.

`shopCredentials.credentials` est lu par `json.loads` puis transmis à
`google.oauth2.service_account.Credentials.from_service_account_info`. Aucun
chiffrement applicatif n'est visible dans ce chemin : le JSON de compte de
service Google est stocké en clair dans SQLite
(`services/credentials.py`, table `shopCredentials`).

### Fournisseurs et navigateurs

- Les adaptateurs serveur présents sont AliExpress, Amazon, AOSOM, TBTrade et
  VEVOR (`providers/`).
- La file navigateur accepte Amazon UK uniquement, VEVOR DE/FR/US/UK, AOSOM
  UK et TBTrade UK (`services/supplier_monitor/repository.py`).
- Listing Capture échange avec les routes de capture et d'assistance eBay ;
  Supplier Monitor réclame un lease, publie une observation puis laisse le
  serveur l'appliquer (`browser_extensions/*`,
  `services/supplier_monitor/api.py`, `repository.py`, `processor.py`).

## Préoccupations transversales

### Authentification et permissions

Les mots de passe web sont hachés par Werkzeug. La valeur brute d'une session
n'est retournée qu'à sa création ; SQLite conserve `tokenHash`. Le cookie est
`HttpOnly`, `SameSite=Lax` et `Secure` par défaut. Chaque page et API shop
vérifie que le shop appartient à `WebUser.shop_ids`
(`services/web_auth.py`, `services/web_auth_api.py`,
`services/ebay/shop_overview_api.py`). Les extensions utilisent pour certaines
routes le jeton du shop stocké dans `shopParameters.token`, comparé côté
serveur (`services/ebay/listing/capture_api.py`).

Le gateway conserve en plus deux routes historiques `/scrapAllProducts` et
`/crawl`, protégées par un mot de passe de query string dont la valeur de
repli est littéralement `password` si la variable d'environnement manque
(`projects/infra/gateway/app.py`).

### Journal d'activité

`ebayActivityEvents` est le journal fonctionnel eBay avec une clé
d'idempotence `sourceKey`; `ebayActivityProjectionState` conserve les curseurs
de projection (`services/ebay/activity.py`). Les événements techniques du
moniteur fournisseur sont séparés dans `supplierMonitorEvents`
(`services/supplier_monitor/repository.py`).

### Configuration et schémas

La configuration de processus vient de l'environnement et de
`projects/infra/.env`; la configuration par shop est répartie entre les tables
`shop*`, `ebayShop*` et `ebayMarketplace*` (`projects/infra/gateway/project-flask.service`,
`services/ebay/accounts.py`, `services/ebay/listing/schema.py`). Plusieurs
modules créent leur schéma à la demande et des CLI `init_*` existent dans
`scripts/maintenance/`. Il n'existe pas de migration linéaire unique capable
de reconstruire les 116 tables historiques à partir d'une base vide : voir
`DONNEES.md` et `CONSTATS.md`.

### Sauvegarde

`scripts/maintenance/backup_project.py` fabrique une archive ZIP, inclut
explicitement `data/database.db`, la configuration de référence et un
instantané systemd, l'envoie vers Google Drive et conserve 14 archives
distantes. Il tente auparavant de remplacer `ops/root_crontab.txt` par le
résultat de `crontab -l`; exécuté sous root, ce comportement vise le crontab
root. La restauration complète n'est pas automatisée dans ce fichier
(`scripts/maintenance/backup_project.py`, `services/backup.py`).

### Déploiement

L'unité versionnée exécute le gateway Flask avec l'utilisateur `frederic`, le
répertoire `/home/frederic/project`, l'environnement infra et la capacité de
lier un port privilégié. Elle redémarre uniquement en cas d'échec
(`projects/infra/gateway/project-flask.service`). La concordance exacte avec
`/etc/systemd/system/project-flask.service` est **non vérifiée** dans ce relevé.
