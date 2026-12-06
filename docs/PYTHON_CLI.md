# Commandes Python CLI

Pour les fonctions Apps Script assignees aux boutons Google Sheet, voir
[GOOGLE_SHEETS_APPS_SCRIPT.md](GOOGLE_SHEETS_APPS_SCRIPT.md).

Ce document recense les points d'entree Python executables du projet. Toutes les
commandes sont a lancer depuis `/home/frederic/project` avec l'interpreteur du
virtualenv:

```bash
cd /home/frederic/project
projects/infra/.venv/bin/python chemin/commande.py --help
```

Les commandes marquees **ecriture externe** modifient une Google Sheet, eBay,
un fournisseur, la base de production, Drive ou envoient un email. Tester leurs
arguments et l'environnement avant de les lancer manuellement.

## Points d'entree operationnels Seller Workspace

Ces commandes complementaires sont utilisees par les crons ou par des
procedures operateur ponctuelles:

- `projects/seller_workspace/scripts/maintenance/refresh_ebay_selling_limits.py`
- `projects/seller_workspace/scripts/maintenance/enqueue_supplier_monitor_campaign.py`
- `projects/seller_workspace/scripts/maintenance/process_supplier_monitor_observations.py`
- `projects/seller_workspace/scripts/maintenance/manage_ebay_sku_identity.py`
- `projects/seller_workspace/scripts/maintenance/sanitize_amazon_fixture.py`
- `projects/seller_workspace/scripts/maintenance/backfill_ebay_category_memory.py`

Utiliser `--help` avant une execution manuelle. Les commandes planifiees
emploient les chemins conserves dans `ops/root_crontab.txt`.

## Actions applicatives

### `projects/seller_workspace/scripts/app_actions/generateExportShop.py`

Commande retiree. Elle retourne le code 2 et ne contacte plus Google Sheet.

### `projects/seller_workspace/scripts/app_actions/refreshProductsSheet.py`

Commande retiree. Elle retourne le code 2 et ne contacte plus Google Sheet.

### `projects/seller_workspace/scripts/app_actions/refreshCatalogsSheet.py`

Commande retiree. Elle retourne le code 2 et ne contacte plus Google Sheet.

### `projects/seller_workspace/scripts/app_actions/generateLinksSheet.py`

Commande retiree. Elle retourne le code 2 et ne contacte plus Google Sheet.

### `projects/seller_workspace/scripts/app_actions/alertRestock.py`

Scrape les produits en attente de restock, detecte ceux redevenus disponibles,
envoie les alertes email et met a jour leur etat. Sans argument. **Ecriture
externe.**

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/app_actions/alertRestock.py
```

### `projects/seller_workspace/scripts/app_actions/crawl_website.py`

Lance le crawler de decouverte des sites fournisseurs configures et insere les
nouveaux produits trouves. Sans argument. Ce crawl est distinct du scraping
prix/stock. **Ecriture en base.**

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/app_actions/crawl_website.py
```

## Administration et synchronisation eBay

### `projects/seller_workspace/scripts/export_ebay_listing_audit.py`

Exporte en lecture seule le contenu live d'un shop dans un CSV par categorie,
avec les aspects et leurs valeurs autorisees. Les lectures eBay sont groupees
et le nombre de replis unitaires `GetItem` est borne.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/export_ebay_listing_audit.py 1
```

### `projects/seller_workspace/scripts/export_ebay_taxonomy_reference.py`

Synchronise si necessaire un arbre Taxonomy, puis produit le referentiel CSV
local de la marketplace. Les exports generes ne sont pas versionnes dans Git.

```bash
projects/infra/.venv/bin/python \
  projects/seller_workspace/scripts/export_ebay_taxonomy_reference.py EBAY_FR --sync-tree
```

### `projects/seller_workspace/scripts/sync_ebay_listing_optimization.py`

Synchronise la source live d'un shop et permet de previsualiser ou creer une
campagne d'optimisation incrementale. `--plan` n'ouvre pas ChatGPT et ne publie
rien sur eBay. Une campagne complete exige `--mode full` explicitement.

```bash
projects/infra/.venv/bin/python \
  projects/seller_workspace/scripts/sync_ebay_listing_optimization.py 1 \
  --plan --mode incremental
```

### `projects/seller_workspace/scripts/export_ebay_listing_optimization_audit.py`

Exporte en JSON les sources, propositions, validations et interactions d'une
campagne afin de permettre sa contre-relecture sans nouvel appel eBay ou LLM.

```bash
projects/infra/.venv/bin/python \
  projects/seller_workspace/scripts/export_ebay_listing_optimization_audit.py 1
```

### `projects/seller_workspace/scripts/maintenance/init_web_auth_schema.py`

Installe de manière idempotente les comptes web, les associations utilisateur
→ shops et les sessions révocables. Cette commande ne modifie ni OAuth eBay ni
le statut actif des shops.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/init_web_auth_schema.py
```

### `projects/seller_workspace/scripts/maintenance/manage_web_users.py`

Provisionne les utilisateurs de l'interface web. Le mot de passe n'est jamais
passé dans la ligne de commande: `create` et `reset-password` le lisent depuis
la variable indiquée par `--password-env`. Répéter `--shop-id` autorise
plusieurs shops pour la même personne. `show` est en lecture seule. Une
réinitialisation révoque toutes les sessions web existantes sans modifier les
shops autorisés ni OAuth eBay.

```bash
read -rsp 'Mot de passe initial: ' WEB_USER_PASSWORD && echo
export WEB_USER_PASSWORD
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_web_users.py create \
  --email vendeur@example.com --shop-id 1 --shop-id 11
unset WEB_USER_PASSWORD

projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_web_users.py show \
  --email vendeur@example.com

read -rsp 'Nouveau mot de passe: ' WEB_USER_PASSWORD && echo
export WEB_USER_PASSWORD
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_web_users.py reset-password \
  --email vendeur@example.com
unset WEB_USER_PASSWORD
```

La déconnexion depuis l'interface révoque seulement la session web. Elle ne
révoque pas le compte eBay connecté et ne désactive aucun shop.

### `projects/seller_workspace/scripts/maintenance/init_ebay_listing_schema.py`

Installe de maniere idempotente les tables du moteur de brouillons eBay, dont
le cache Media API des images par compte vendeur et SHA-256. Cree une
sauvegarde SQLite coherente avant la migration. Lors de l'ajout des limites de
longueur Taxonomy, invalide uniquement le cache derive des aspects; la
categorie choisie sera rechargee paresseusement au prochain prompt.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/init_ebay_listing_schema.py
```

### `projects/seller_workspace/scripts/maintenance/reconcile_ebay_listing_series.py`

Installe puis reconstruit l'identite durable des annonces a partir du shop, du
produit interne et de la marketplace. Les anciens et nouveaux Item ID restent
dans une meme serie; un doublon actif ambigu est signale comme conflit au lieu
d'etre choisi silencieusement.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/reconcile_ebay_listing_series.py
```

### `projects/seller_workspace/scripts/maintenance/init_ebay_automatic_sync_schema.py`

Installe les parametres de synchronisation automatique et la file persistante
des retries CAPTCHA. Cree une sauvegarde SQLite avant la migration.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/init_ebay_automatic_sync_schema.py
```

### `projects/seller_workspace/scripts/maintenance/diagnose_ebay_taxonomy_cache.py`

Affiche les versions d'arbre, le nombre de categories et requetes du cache
Taxonomy ainsi que les compteurs persistants d'appels REST par marketplace.
La commande est en lecture seule; `--marketplace` filtre le rapport et `--json`
produit une sortie exploitable par une machine.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/diagnose_ebay_taxonomy_cache.py \
  --marketplace EBAY_FR
```

### `projects/seller_workspace/scripts/maintenance/manage_ebay_oauth.py`

Administre la connexion OAuth vendeur et le coupe-circuit API d'un shop.

- `connect-url --shop-id ID`: genere un lien de consentement a usage unique;
- `status --shop-id ID`: affiche connexion, mode et limites sans token;
- `schedule-discovery --shop-id ID`: planifie la découverte read-only pour un
  shop connecté avant l'ajout de ce mécanisme, sans changer son mode CSV/API;
- `activate --shop-id ID --max-updates N [--allow-zero] --confirm ENABLE-ID`:
  active les mises a jour API et leurs garde-fous;
- `deactivate --shop-id ID`: coupe l'API et restaure le mode CSV.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_oauth.py status --shop-id 11
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_oauth.py \
  schedule-discovery --shop-id 1
```

`activate` change le canal de mise a jour et constitue une **ecriture externe
future**; le consentement seul ne l'active jamais.

### `projects/seller_workspace/scripts/maintenance/manage_ebay_automatic_sync.py`

Administre l'interrupteur distinct de mise a jour prix/stock toutes les 12 h.

- `status --shop-id ID`: affiche l'etat et la prochaine echeance;
- `enable --shop-id ID --confirm ENABLE-AUTO-ID`: active l'ordonnancement si
  OAuth et l'API sont deja actifs;
- `disable --shop-id ID`: coupe l'automatisation sans toucher au CSV ni a OAuth.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_automatic_sync.py \
  enable --shop-id 11 --confirm ENABLE-AUTO-11
```

### `projects/seller_workspace/scripts/maintenance/ebay_sync_dispatcher.py`

Toutes les cinq minutes, selectionne les produits vieux d'au moins douze heures
dans les listings des shops actifs, les deduplique et traite les retries CAPTCHA
selon leur propre echeance. Ce scraping ne requiert ni OAuth ni activation eBay.
La publication en lot des prix et stocks ne concerne que les shops API dus.
Apres un nouveau consentement OAuth, il execute aussi une fois la decouverte
read-only des marketplaces et l'audit des annonces, sans activer le canal API.
Sinon, aucun appel reseau fournisseur/eBay n'est effectue. Normalement lance par
cron avec `flock`; il ne realise pas de crawl global. **Ecriture eBay uniquement
pour les shops dont la synchronisation API est active.**

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/ebay_sync_dispatcher.py
```

### `projects/seller_workspace/scripts/maintenance/refresh_active_shop_sheets.py`

Rafraichit sequentiellement les onglets Produits et les donnees Listing de tous
les shops ayant un acces actif, un token et un GSheet. La planification cron
l'execute toutes les trois heures avec un verrou anti-chevauchement. `--shop-id`
permet de cibler un seul shop actif. Un refresh signale les changements au
dispatcher, mais ne fait lui-meme aucun appel eBay. **Ecriture externe.**

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/refresh_active_shop_sheets.py
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/refresh_active_shop_sheets.py --shop-id 11
```

### `projects/seller_workspace/scripts/maintenance/scheduled_ebay_sync.py`

Commande historique par shop. Elle passe actuellement par l'action d'export
manuel et envoie donc le CSV sans scraping. Elle n'est plus planifiee; utiliser
le dispatcher pour la synchronisation API automatique.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/scheduled_ebay_sync.py --shop-id 11
```

### `projects/seller_workspace/scripts/maintenance/check_ebay_seller_readiness.py`

Lit sans modification les scopes, business policies et inventory locations du
vendeur. `--marketplace EBAY_FR|EBAY_DE|EBAY_GB|EBAY_US` permet de contrôler
une marketplace différente de la plateforme historique du shop. `--json`
produit un rapport exploitable par une machine.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/check_ebay_seller_readiness.py --shop-id 1 --json
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/check_ebay_seller_readiness.py \
  --shop-id 1 --marketplace EBAY_DE --json
```

### `projects/seller_workspace/scripts/maintenance/discover_ebay_seller_marketplaces.py`

Teste en lecture seule les quatre marketplaces supportées par l'application et
retourne leur état `ready`, `configured` et les ressources manquantes. Le
résultat reflète les Business Policies et l'Inventory Location disponibles; ce
n'est pas une déclaration eBay d'habilitation commerciale. Le diagnostic est
destiné à l'enrôlement et ne doit pas être appelé par le dispatcher régulier.
`--refresh` ignore uniquement le cache mémoire de quinze minutes.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/discover_ebay_seller_marketplaces.py \
  --shop-id 1
```

### `projects/seller_workspace/scripts/maintenance/configure_ebay_seller_marketplace.py`

Valide les identifiants de policies/location contre eBay puis les stocke pour
le couple vendeur/marketplace. `--enable` rend la configuration utilisable.
Arguments requis: `--shop-id`, `--payment-policy-id`,
`--fulfillment-policy-id`, `--return-policy-id`,
`--inventory-location-key`. `--marketplace` cible explicitement FR, DE, GB ou
US; sinon la plateforme historique du shop est utilisée. **Lecture eBay et
ecriture SQLite.**

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/configure_ebay_seller_marketplace.py \
  --shop-id 1 --marketplace EBAY_DE \
  --payment-policy-id ID --fulfillment-policy-id ID \
  --return-policy-id ID --inventory-location-key KEY --enable
```

### `projects/seller_workspace/scripts/maintenance/manage_ebay_listing_shop.py`

Administre la validation technique de l'intégration eBay du shop.

- `status --shop-id ID`: consultation seule;
- `configure --shop-id ID --integration-validated yes|no`: enregistre la
  validation technique de l'intégration.

Le choix review/publication immédiate est effectué uniquement dans l'extension,
pour chaque annonce.

### `projects/seller_workspace/scripts/maintenance/prepare_ebay_listing.py`

Prepare un brouillon interne sans le publier. `--input-json` fournit le payload
canonique; `--llm-mode mock|api` choisit le fournisseur. En mode mock,
`--category-response-json` et `--listing-response-json` acceptent les reponses
saisies par le developpeur. `--persist --shop-id ID` enregistre le brouillon.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/prepare_ebay_listing.py \
  --input-json input.json --llm-mode mock \
  --category-response-json category.json \
  --listing-response-json listing.json --persist --shop-id 1
```

## AliExpress

### `projects/seller_workspace/scripts/maintenance/aliexpress_token_cli.py`

Affiche l'URL d'autorisation (`--auth-url`) ou echange un code/une URL de retour
vendeur (`--code`) contre de nouveaux tokens, puis les sauvegarde. **Ecriture
externe et locale.**

```bash
projects/infra/.venv/bin/python -m projects.seller_workspace.scripts.maintenance.aliexpress_token_cli --auth-url
projects/infra/.venv/bin/python -m projects.seller_workspace.scripts.maintenance.aliexpress_token_cli --code 'CODE_OU_URL'
```

### `projects/seller_workspace/scripts/maintenance/refresh_aliexpress_token.py`

Renouvelle le token AliExpress lorsqu'il arrive a echeance et gere les alertes.
Options: `--tokens-path`, `--alert-path`, `--email-state-path`. Normalement lance
par cron. **Ecriture externe et locale.**

```bash
projects/infra/.venv/bin/python -m projects.seller_workspace.scripts.maintenance.refresh_aliexpress_token
```

### `projects/seller_workspace/scripts/checks/ae_scrap_manual.py`

Diagnostic reel d'un produit AliExpress avec les tokens courants. Prend une URL
produit positionnelle et ne modifie pas le catalogue.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/checks/ae_scrap_manual.py 'https://www.aliexpress.com/item/ID.html'
```

## Scraping, maintenance et supervision

### `projects/seller_workspace/scripts/maintenance/check_sqlite_storage_health.py`

Mesure en lecture seule la taille SQLite, le WAL, le filesystem, les pages,
les tables, leur croissance sur sept jours et le respect des rétentions
existantes. L'historique JSON est borné à 35 jours et 64 snapshots. La commande
ne purge aucune table métier et n'exécute ni checkpoint ni VACUUM. `--json`
fournit la sortie d'automatisation. Codes : 0 OK, 1 warning, 2 critical,
3 erreur technique. Le résultat est projeté dans le journal d'activité existant.
Le Health global horaire vérifie la fraîcheur du snapshot quotidien puis
recollecte l'état courant en lecture seule : warning conserve le Health OK,
critical ou erreur technique le rend KO et utilise l'email Health existant. La
vue courante est publiée séparément pour la page Santé sans réduire la fenêtre
de l'historique quotidien.

```bash
projects/infra/.venv/bin/python -m projects.seller_workspace.scripts.maintenance.check_sqlite_storage_health
projects/infra/.venv/bin/python -m projects.seller_workspace.scripts.maintenance.check_sqlite_storage_health --json
```

### `projects/seller_workspace/scripts/maintenance/prune_supplier_monitor_history.py`

Applique la rétention bornée Supplier Monitor indépendamment des réclamations
de jobs par l'extension. La commande peut être appelée chaque heure ; le
garde-fou du repository n'effectue une purge réelle que toutes les six heures.

```bash
projects/infra/.venv/bin/python -m projects.seller_workspace.scripts.maintenance.prune_supplier_monitor_history
```

### `projects/seller_workspace/scripts/maintenance/migrate_internal_product_urls.py`

Recherche les anciennes URL internes et l'ancien domaine logique de plateforme,
puis les convertit vers `https://w3line.pro:2590/` et `w3line.pro`. Sans
`--apply`, la commande affiche uniquement les nombres de lignes. Avec `--apply`,
elle refuse les collisions, sauvegarde SQLite puis effectue la migration.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/migrate_internal_product_urls.py
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/migrate_internal_product_urls.py --apply
```

### `projects/seller_workspace/scripts/maintenance/scrap_all_products.py`

Lance le scraping global historique. Il est volontairement retire du cron mais
reste disponible manuellement. `--test` limite le volume, `--product_type`
selectionne un type et `-v/--verbose` ajuste les logs. **Ecriture en base.**

```bash
projects/infra/.venv/bin/python -m projects.seller_workspace.scripts.maintenance.scrap_all_products --test
```

### `projects/seller_workspace/scripts/maintenance/backup_project.py`

Capture le crontab courant, cree une archive du projet, conserve les quatorze
dernieres sauvegardes Drive et y envoie la nouvelle archive. Sans argument.
**Ecriture externe et locale.**

```bash
projects/infra/.venv/bin/python -m projects.seller_workspace.scripts.maintenance.backup_project
```

### `projects/seller_workspace/scripts/maintenance/collect_listing_performance.py`

Lit les impressions, les vues, les ventes et la dépense publicitaire renvoyée
par eBay pour chaque boutique active. Une annonce absente du rapport
publicitaire ne reçoit pas un zéro. Le taux publicitaire retenu est celui de
l'annonce, ou le taux de la plateforme s'il manque. Les prix concurrents ne sont pas collectés.
Sans date, la journee collectee est la veille. `--from` et `--to` reprennent
une periode. Une valeur absente n'est pas enregistree comme zero. Un echec
technique est audite puis repris a +5, +10, +15 et +30 minutes. Un HTTP 429
ne consomme pas ces essais : le rattrapage attend le quota. La réserve est le plus élevé entre 20 appels et le coût quotidien de toutes les boutiques actives sur la même application. `--show-quota`
affiche le quota `traffic_report` et ajoute une ligne au journal de quota,
sans relever les annonces. Le prix de
vente, le titre, la categorie et le cout fournisseur sont enregistres
par les flux existants quand ils changent. **Ecriture en base.**

```bash
projects/infra/.venv/bin/python -m projects.seller_workspace.scripts.maintenance.collect_listing_performance
projects/infra/.venv/bin/python -m projects.seller_workspace.scripts.maintenance.collect_listing_performance --show-quota
```

### `projects/seller_workspace/scripts/maintenance/backfill_traffic_sources.py`

Rattrape au plus une journée-marketplace de ventilation des impressions et
vues eBay. La commande privilégie les jours récents, partage le verrou
Analytics et s'arrête avant la réserve de quota de la collecte quotidienne.
Une fois les 180 jours conservés complets, elle devient une opération sans appel
eBay.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/backfill_traffic_sources.py
```

### `projects/seller_workspace/scripts/maintenance/generate_db_storage_map.py`

Génère les cartes documentaires de stockage et de dépendances SQLite à partir
d'une ouverture en lecture seule de la base. `--check` ne réécrit pas les
documents et échoue s'ils ne sont plus à jour ; `--db-only` et `--code-only`
limitent la carte produite.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/generate_db_storage_map.py --check
```

### `projects/seller_workspace/scripts/maintenance/update_quantity.py`

Force `quantity=0` pour tous les produits actuellement `online=0`. Sans
argument. **Modification directe de la base de production.**

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/update_quantity.py
```

### `projects/seller_workspace/scripts/maintenance/hourly_healthcheck.py`

Controle le service Flask, les routes, les actions Python actives, le dernier
snapshot de stockage SQLite et les anomalies operationnelles recentes. Le
controle `operational_events` relit en lecture seule l'audit, les retries
Performance echus, les rapports publicitaires bloques depuis plus de six
heures, les echecs Supplier Monitor non recuperes et la presence du releve
Traffic quotidien apres 08:00 Europe/Paris. Les erreurs terminales
attendues `SOURCE_NO_LONGER_MONITORED` sont exclues. Un warning reste compatible
avec un Health global OK et apparait dans le heartbeat quotidien de 12:15 ; une
journee Traffic encore absente apres la grace rend le Health NOK. Aucun email
specifique n'est cree : le chemin SMTP existant est reutilise.
Arguments: `--base-url`, `--timeout`, `--alert-email`; `--notify-ok` envoie aussi
un email lorsque tout va bien ou un recapitulatif `[WARNING]` lorsqu'une
anomalie non bloquante est presente. **Peut envoyer un email.**

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/hourly_healthcheck.py --notify-ok
```

### `projects/seller_workspace/scripts/maintenance/billing_dispatch.py`

Commande retiree tant que la facturation n'est pas entierement native SQLite.
Elle retourne le code 2 et ne contacte plus Google Sheet.

### `projects/seller_workspace/scripts/maintenance/certificate_renewal_reminder.py`

Controle l'expiration du certificat et envoie les rappels echelonnes. Arguments:
`--domain`, `--ip`, `--port`, `--thresholds`, `--email`, `--force` et `--dry-run`.
`--dry-run` affiche l'etat sans email.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/certificate_renewal_reminder.py --dry-run
```

### `projects/seller_workspace/scripts/checks/analyze_crawl_history.py`

Produit un rapport JSON de fiabilite des observations. `--days` definit la
fenetre et `--product-id` limite l'analyse a un produit.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/checks/analyze_crawl_history.py --days 31 --product-id 42
```

### `projects/seller_workspace/scripts/checks/manage_amazon_unconfirmed_sources.py`

Liste les captures HTML compressees creees uniquement lorsque les deux
verifications aboutissent a `AMAZON_UNCONFIRMED`. Chaque capture contient
`metadata.json`, `attempt-1.html.gz` et, lorsqu'elle existe,
`attempt-2.html.gz`. `cleanup` applique immediatement la retention de 14 jours
et la limite disque de 250 Mio. Lecture locale, sauf `cleanup` qui peut supprimer
les captures expirees ou les plus anciennes.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/checks/manage_amazon_unconfirmed_sources.py list
projects/infra/.venv/bin/python projects/seller_workspace/scripts/checks/manage_amazon_unconfirmed_sources.py list --product-id 54526 --limit 5
projects/infra/.venv/bin/python projects/seller_workspace/scripts/checks/manage_amazon_unconfirmed_sources.py cleanup
gzip -dc data/amazon_unconfirmed/AAAAMMJJ/CAPTURE/attempt-1.html.gz > /tmp/amazon-attempt-1.html
```

Les reglages optionnels sont `AMAZON_UNCONFIRMED_ARCHIVE_DIR`,
`AMAZON_UNCONFIRMED_RETENTION_DAYS`, `AMAZON_UNCONFIRMED_MAX_BYTES` et
`AMAZON_UNCONFIRMED_TARGET_BYTES`.

### `projects/seller_workspace/scripts/maintenance/import_ebay_active_inventory_baseline.py`

Demande le rapport LMS de l'inventaire eBay actif, attend sa disponibilite,
puis l'importe comme base de migration en lecture seule. La commande ne modifie
aucune annonce eBay.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/import_ebay_active_inventory_baseline.py \
  --shop-id 1 --timeout-seconds 180
```

### `projects/seller_workspace/scripts/checks/check_amazon.py`

Scrape une URL Amazon et affiche prix, stock et geolocalisation. Retourne un code
non nul si prix/stock ne sont pas confirmes. Effectue une requete reelle.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/checks/check_amazon.py 'https://www.amazon.co.uk/dp/ASIN'
```

### `projects/seller_workspace/scripts/maintenance/capture_ebay_amazon_sources.py`

Transforme une ou plusieurs fiches Amazon en produits canoniques du moteur de
brouillons. Cette commande charge `.env`, puis reutilise le client Amazon
existant: proxy UK/VPN configure, rotation des User-Agents, cookies UK et
session `curl_cffi`. Les liens Markdown accidentellement colles sont ramenes a
leur URL HTTPS canonique avant le choix du proxy. Elle n'appelle ni LLM ni API
eBay. La galerie Amazon est normalisee en images originales uniques; une source
video HLS eventuelle est reportee sans tenter de charger une URL `blob:` locale.
`--persist` enregistre d'abord la preuve source puis le produit canonique
dans SQLite. `--max-retries` vaut 1 par defaut afin de ne pas multiplier les
appels; il est limite a 3. `--output-json` conserve un rapport sans HTML brut.

Initialisation unique du schema, puis validation des cinq produits de reference:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/init_ebay_listing_schema.py

projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/capture_ebay_amazon_sources.py \
  --urls-file projects/seller_workspace/examples/ebay_listing_dev/amazon_validation_urls.txt \
  --persist \
  --output-json projects/seller_workspace/var/ebay_listing_dev/amazon_validation_report.json
```

Une fiche unique peut etre testee sans ecriture en base:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/capture_ebay_amazon_sources.py \
  --url 'https://www.amazon.co.uk/dp/B0FXG8GV2B'
```

### `projects/seller_workspace/scripts/maintenance/prepare_ebay_product_draft.py`

Execute le pipeline lazy depuis un `ebayProductDrafts` deja persiste. La
commande n'ecrit jamais dans eBay. Les etapes `*-prompt` produisent un prompt
autonome utilisable dans un Chat; les etapes `*-context` restent disponibles
pour inspecter le JSON brut utilise par l'API.

Workflow developpeur sans token LLM:

1. `category-prompt` charge au maximum dix candidats Taxonomy et genere le
   prompt de choix de categorie;
2. le developpeur colle le prompt dans un Chat, puis enregistre uniquement
   l'objet JSON retourne dans `projects/seller_workspace/var/ebay_listing_dev/category_response.json`;
3. `listing-prompt` valide cet ID categorie, charge lazy les aspects de cette
   seule categorie et genere le prompt complet des champs;
4. le developpeur enregistre uniquement le second objet JSON dans
   `projects/seller_workspace/var/ebay_listing_dev/listing_response.json`;
5. `draft` revalide les deux reponses, les audite et persiste un brouillon
   interne `NEEDS_REVIEW`.

Les delimitations Markdown de bloc JSON ne doivent pas etre conservees dans les
fichiers de reponse. Chaque aspect fourni par eBay apparait dans le second
prompt avec son mode, sa cardinalite, ses valeurs autorisees et `required`.
La description retournee doit etre du texte factuel brut: le moteur de listing
applique ensuite son propre modele HTML.
Le titre est limite a 80 caracteres. Un identifiant revendeur tel qu'un ASIN
ne doit pas etre utilise comme numero de piece fabricant. Les URL d'image
doivent rester brutes; en mode mock, un lien transforme en Markdown par le Chat
est restaure uniquement s'il correspond a une image candidate capturee.

Generation du premier prompt:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/prepare_ebay_product_draft.py \
  --product-draft-id 1 --marketplace EBAY_GB \
  --stage category-prompt \
  --output-prompt projects/seller_workspace/var/ebay_listing_dev/category_prompt.txt
```

Reponse attendue dans `category_response.json`:

```json
{
  "selected_category_id": "15709",
  "reason": "raison courte",
  "evidence": "extrait exact de la source"
}
```

Generation du second prompt:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/prepare_ebay_product_draft.py \
  --product-draft-id 1 --marketplace EBAY_GB \
  --stage listing-prompt --llm-mode mock \
  --category-response-json projects/seller_workspace/var/ebay_listing_dev/category_response.json \
  --output-prompt projects/seller_workspace/var/ebay_listing_dev/listing_fields_prompt.txt
```

Le second JSON contient `title`, une `description` en texte brut, tous les
`aspects` (valeur et preuve, ou `null`), l'ordre des `images` et
`primary_image`. Enfin:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/prepare_ebay_product_draft.py \
  --product-draft-id 1 --shop-id 1 --marketplace EBAY_GB \
  --stage draft --llm-mode mock \
  --category-response-json projects/seller_workspace/var/ebay_listing_dev/category_response.json \
  --listing-response-json projects/seller_workspace/var/ebay_listing_dev/listing_response.json
```

En mode API, retirer les deux fichiers mock et configurer `OPENAI_API_KEY`.
L'API utilise strictement les memes instructions, contexte et schemas que les
prompts Chat. Seuls deux appels LLM sont effectues: categorie, puis champs.
Un troisieme appel au maximum peut utiliser
`EBAY_LISTING_LLM_FALLBACK_MODEL` pour les champs uniquement, si le premier
retour HTTP 2xx est tronque par `max_output_tokens`, non JSON ou invalide pour
le contrat type. Il n'y a aucun fallback sur la categorie, un timeout, une
erreur reseau/HTTP/quota, un refus ou un statut operationnel. Definir la
variable a vide desactive ce fallback.
`--output-json` et `--output-prompt` sont facultatifs et `--database` permet
une base de test isolee. Pour une source dont la langue differe de la
marketplace, `--taxonomy-query` permet de fournir un type de produit localise
sans modifier le produit canonique, par exemple `--taxonomy-query 'tapis de
protection pour tapis roulant'` sur `EBAY_FR`.

### `projects/seller_workspace/scripts/maintenance/manage_ebay_category_mapping.py`

Enregistre et consulte les mappings explicites entre un fournisseur, un type
de produit localisé et une catégorie eBay. Cette commande ne crée ni brouillon
ni annonce. `validate` confirme d'abord que la catégorie est une feuille de
l'arbre Taxonomy courant, puis ajoute une validation humaine:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_category_mapping.py \
  validate \
  --source-type amazon \
  --source-product-type 'tapis de course' \
  --marketplace EBAY_FR \
  --category-id 15280
```

Le même mapping doit être confirmé sur deux produits relus avant de devenir
réutilisable. Une catégorie différente ou une nouvelle version de l'arbre
remet sa confiance à une validation. Pour consulter les compteurs:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_category_mapping.py list
```

`--database /chemin/base.db` se place avant la sous-commande. Dans l'extension,
le champ **Type de produit** fournit `source-product-type`; la correspondance
est exacte après normalisation Unicode, des espaces et des majuscules. En cas de
mapping réutilisable, les suggestions eBay ne sont pas appelées et le premier
LLM reçoit uniquement la feuille locale confirmée. Sinon, le workflow normal
avec dix suggestions maximum reste inchangé.

### `projects/seller_workspace/scripts/maintenance/manage_ebay_listing_draft.py`

Consulte et traite la revue humaine d'un brouillon interne. Cette commande ne
publie jamais sur eBay. `show` affiche l'etat et l'historique immuable;
`export` produit le snapshot JSON editable.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_listing_draft.py \
  show --draft-id 2

projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_listing_draft.py \
  export --draft-id 2 \
  --output-json projects/seller_workspace/var/ebay_listing_dev/draft_2_review.json
```

Approuver sans correction declenche d'abord le Validator strict:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_listing_draft.py \
  accept --draft-id 2 --reviewer frederic \
  --comment "Checked against the captured source"
```

Pour corriger, modifier le JSON exporte sans changer `source_id`, marketplace
ou categorie. Une preuve non presente dans la page capturee est autorisee
uniquement pour l'aspect effectivement corrige et doit etre expliquee par le
commentaire du reviewer:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_listing_draft.py \
  correct --draft-id 2 --reviewer frederic \
  --comment "MPN checked on the physical product label" \
  --input-json projects/seller_workspace/var/ebay_listing_dev/draft_2_review.json
```

Rejeter conserve egalement un evenement immuable:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_listing_draft.py \
  reject --draft-id 2 --reviewer frederic \
  --comment "Wrong product"
```

`--database /chemin/base.db` se place avant la sous-commande pour utiliser une
base isolee. Une correction valide passe directement a `VALIDATED_DRAFT`, car
la revalidation Python est executee avant l'ecriture atomique de la review.

### `projects/seller_workspace/scripts/maintenance/submit_ebay_listing_draft.py`

Flux Inventory API historique, conserve pour compatibilite. Il construit puis,
sur confirmation explicite, soumet un brouillon interne valide
a l'Inventory API. `dry-run` affiche l'Inventory Item et l'Offer avec
`writes_performed=0`. `submit` controle et transfere les images, execute
`createOrReplaceInventoryItem`, recherche une Offer existante pour le SKU, puis
execute `createOffer` uniquement si necessaire. L'Offer reste non publiee: ce
client ne fournit aucune operation `publishOffer`. **Ecriture externe** pour
`submit` uniquement.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/submit_ebay_listing_draft.py \
  dry-run --draft-id 2 --quantity 1 --condition NEW \
  --price 199.90 --currency EUR

projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/submit_ebay_listing_draft.py \
  submit --draft-id 2 --quantity 1 --condition NEW \
  --price 199.90 --currency EUR \
  --confirm CREATE-EBAY-DRAFT-2 --confirm-image-rights

projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/submit_ebay_listing_draft.py \
  status --draft-id 2
```

`submit` exige `EBAY_LISTING_CREATION_ENABLED=1`, une integration shop marquee
validee, un compte OAuth connecte, une configuration vendeur/marketplace active
et un brouillon `VALIDATED_DRAFT`. L'etat local conserve SKU, `offerId`, hashes
des deux payloads et progression afin de reprendre apres une coupure sans creer
une seconde Offer. Le mode operatoire complet est dans
`projects/seller_workspace/docs/EBAY_LISTING_DEVELOPER_OPERATOR_GUIDE.md`. `--database` se place avant la
sous-commande.

### `projects/seller_workspace/scripts/maintenance/create_ebay_item_draft.py`

Workflow recommande pour obtenir un brouillon relisible et modifiable par le
vendeur dans eBay. `dry-run` calcule automatiquement le prix fournisseur fois
la marge par defaut GSheet du shop et affiche le payload sans ecriture.
`submit` appelle uniquement Listing API `createItemDraft`; aucune operation de
publication n'existe dans ce client. **Ecriture externe** pour `submit`.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/create_ebay_item_draft.py \
  dry-run --draft-id 2 --condition NEW

projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/create_ebay_item_draft.py \
  submit --draft-id 2 --condition NEW \
  --confirm CREATE-EBAY-ITEM-DRAFT-2 --confirm-image-rights

projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/create_ebay_item_draft.py \
  status --draft-id 2
```

Prerequis de `submit`: `VALIDATED_DRAFT`, integration shop validee,
`EBAY_LISTING_CREATION_ENABLED=1`, prix fournisseur capture, marge/devise
importees par `RefreshProductsSheet`, application eBay admise a la Listing API
Limited Release, scope OAuth ecrit `sell.listing`, puis reconnexion du shop. La
sortie fournit `item_draft_id` et `sell_flow_url`; le vendeur ouvre cette URL,
relit/corrige puis publie lui-meme. `--database` se place avant la sous-commande.
La commande `manage_ebay_oauth.py status --shop-id ID` affiche aussi
`Seller draft-compatible scope: yes|no` sans exposer le token. Le scope moderne
reste experimental pour `createItemDraft` jusqu'au premier HTTP 201 eBay.

### `projects/seller_workspace/scripts/maintenance/manage_ebay_pending_offer.py`

Palliatif transitoire lorsque `createItemDraft` n'est pas accessible. Il crée
une Offer Inventory à quantité zéro, la publie réellement, puis la rend
achetable seulement après validation via `activate`. Le prix vient du prix
fournisseur et de la marge/devise GSheet du shop. Sous-commandes:

- `status --draft-id ID|--offer-id ID`: état et audit, sans appel eBay;
- `dry-run --draft-id ID [--condition NEW]`: payloads complets à stock nul,
  sans écriture;
- `create`: transfère les images et crée l'item/l'Offer non publiée;
- `publish`: publie réellement l'annonce à stock nul;
- `activate --quantity N`: remplace l'Offer complète avec un stock positif;
- `reject`: supprime l'Offer non publiée ou retire l'annonce publiée.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_pending_offer.py \
  dry-run --draft-id 2

projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_pending_offer.py \
  create --draft-id 2 --confirm CREATE-PENDING-OFFER-2 \
  --confirm-image-rights

projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_pending_offer.py \
  publish --offer-id OFFER_ID \
  --confirm PUBLISH-OUT-OF-STOCK-OFFER_ID

projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_pending_offer.py \
  activate --offer-id OFFER_ID --quantity 3 \
  --confirm ACTIVATE-OFFER-OFFER_ID

projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_pending_offer.py \
  reject --offer-id OFFER_ID --confirm REJECT-OFFER-OFFER_ID
```

Écritures eBay: `create`, `publish`, `activate`, `reject`. Elles exigent
`EBAY_LISTING_CREATION_ENABLED=1` et `EBAY_PENDING_OFFER_ENABLED=1`.
Production nécessite en plus `EBAY_PENDING_OFFER_ALLOW_PRODUCTION=1`; sa valeur
par défaut reste `0`. Le vendeur ne peut pas corriger dans Seller Hub une
annonce Inventory API: la relecture/correction reste dans le brouillon interne.
Le mode opératoire Sandbox et les avertissements frais/visibilité figurent dans
`projects/seller_workspace/docs/EBAY_PENDING_OFFER_REVIEW.md`.

### `projects/seller_workspace/scripts/maintenance/manage_ebay_seller_onboarding.py`

Assistant explicite d'enrolement d'un vendeur Inventory API. Il ne fabrique
aucune adresse, aucun transporteur et aucune condition de retour. Le workflow
complet destiné à une IA opératrice est dans
`projects/seller_workspace/docs/EBAY_SHOP_ENROLLMENT_AI_RUNBOOK.md`. Sous-commandes:

- `status --shop-id ID`: vérifie le consentement OAuth aux scopes
  `sell.inventory`, `sell.account`, `sell.listing`, l'opt-in Business Policies,
  puis récupère les policies et locations existantes;
- `shipping-services --shop-id ID [--carrier DHL]`: récupère les codes
  transporteur/service actuellement autorisés par eBay pour la marketplace;
- `templates --marketplace EBAY_FR`: imprime les contrats JSON à faire remplir
  par le vendeur, sans écriture;
- `opt-in --shop-id ID`: appelle `optInToProgram` avec
  `SELLING_POLICY_MANAGEMENT` après confirmation;
- `create-policy --type payment|return|fulfillment`: crée exactement le payload
  Account API validé par le vendeur;
- `create-location`: crée une `WAREHOUSE` Inventory Location depuis l'adresse
  réelle fournie par le vendeur.

Toutes les sous-commandes liées au vendeur acceptent
`--marketplace EBAY_FR|EBAY_DE|EBAY_GB|EBAY_US`; sans cette option, elles ciblent
la plateforme historique du shop.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_seller_onboarding.py \
  status --shop-id 1

projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_seller_onboarding.py \
  templates --marketplace EBAY_FR > seller_onboarding.json

projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_seller_onboarding.py \
  opt-in --shop-id 1 --confirm OPT-IN-BUSINESS-POLICIES-1

projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_seller_onboarding.py \
  create-policy --shop-id 1 --marketplace EBAY_FR --type fulfillment \
  --input-json fulfillment_policy.json --confirm-seller-terms \
  --confirm CREATE-FULFILLMENT-POLICY-1

projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_seller_onboarding.py \
  create-location --shop-id 1 --marketplace EBAY_FR \
  --input-json warehouse.json \
  --confirm CREATE-INVENTORY-LOCATION-main_fr
```

Les commandes d'écriture exigent `EBAY_LISTING_CREATION_ENABLED=1`. Si les
policies existent déjà, `status` les retourne et elles doivent être réutilisées:
il ne faut pas en créer de doublons. Une liste de policies n'est pas une preuve
formelle d'une vente historique; elle prouve seulement que le compte vendeur
possède déjà cette configuration. Après création, relancer `status`, choisir
les IDs puis les enregistrer avec `configure_ebay_seller_marketplace.py`.

### `projects/seller_workspace/scripts/maintenance/verify_ebay_trading_draft.py`

Transforme un `VALIDATED_DRAFT` EBAY_FR en requête XML
`VerifyAddFixedPriceItem`, récupère l'adresse de l'Inventory Location et utilise
les trois Business Policy IDs configurés. L'appel Trading valide la définition
et peut retourner des frais indicatifs, mais ne crée aucune annonce: un succès
doit retourner `ItemID=0`. eBay précise que les appels Verify peuvent omettre
certaines promotions; le flux extension utilise donc Inventory
`getListingFees` sur l'offre non publiée pour l'estimation affichée au vendeur.
Il est soumis aux limites d'appels Add de Trading.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/verify_ebay_trading_draft.py \
  --draft-id 6 --quantity 1 --confirm VERIFY-TRADING-6 \
  --output-json projects/seller_workspace/var/ebay_listing_dev/draft_6_trading_verification.json
```

Ce contrôle est une validation croisée uniquement. Le payload REST Inventory
reste la source de vérité et une annonce créée par Inventory API ne doit jamais
être révisée via Trading API.

### `projects/seller_workspace/scripts/checks/debug_geolock.py`

Affiche les signaux HTML expliquant la geolocalisation et le stock Amazon.
Effectue une requete reelle, sans ecriture en base.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/checks/debug_geolock.py 'https://www.amazon.co.uk/dp/ASIN'
```

### `projects/seller_workspace/scripts/checks/check_prod_amazon_expectations.py`

Compare un export TSV Amazon de production avec un TSV d'attentes. Le second
fichier est facultatif et vaut `.tmp_validation.txt` par defaut.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/checks/check_prod_amazon_expectations.py prod.tsv validation.tsv
```

### `projects/seller_workspace/scripts/checks/update_product_real_db_manual.py`

Script de developpement a valeurs codees en dur: scrape `PRODUCT_ID`/`URL`, puis
ecrase prix, quantite, titre et etat dans la vraie base. **Dangereux: modifier le
fichier et verifier la cible avant toute execution.**

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/checks/update_product_real_db_manual.py
```

### `projects/seller_workspace/scripts/quality/check_provider_sizes.py`

Controle la taille des modules fournisseurs. `--providers-dir` choisit le
dossier et `--max-lines` la limite autorisee. Lecture seule.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/quality/check_provider_sizes.py --max-lines 300
```

## Routage et migration des annonces eBay

### `projects/seller_workspace/scripts/maintenance/audit_ebay_seller_listings.py`

Lit avec un `GetSellerList` paginé et une fenêtre de fin future les annonces
actives du vendeur OAuth, puis les compare aux routes locales. Ce choix obtient
la marketplace réelle en un appel groupé plutôt qu'un `GetItem` par annonce.
Le rapport classe chaque
ItemID en `known`, `new`, `inconsistent` ou `ended_or_missing`. Il ne modifie ni
eBay ni SQLite et ne suppose jamais qu'une annonce inconnue est Trading ou
Inventory à partir de son seul SKU.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/audit_ebay_seller_listings.py \
  --shop-id 1 \
  --output-json projects/seller_workspace/var/ebay_listing_dev/shop_1_seller_audit.json
```

`ended_or_missing` est un constat d'écart, pas une autorisation de supprimer la
route locale. L'opérateur doit vérifier le rapport avant toute migration.

### `projects/seller_workspace/scripts/maintenance/init_ebay_listing_routes_schema.py`

Crée la table de routage qui distingue les annonces historiques Trading des
annonces Inventory. La commande effectue une sauvegarde SQLite avant la
première migration, classe les trois annonces allemandes connues du shop 1,
déduit les autres annonces historiques depuis la plateforme du shop et reprend
automatiquement les `offerId`/SKU déjà créés par l'extension.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/init_ebay_listing_routes_schema.py
```

### `projects/seller_workspace/scripts/maintenance/migrate_ebay_listings_to_inventory.py`

Affiche d'abord les annonces Trading encore candidates, sans appeler eBay :

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/migrate_ebay_listings_to_inventory.py --shop-id 1
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/migrate_ebay_listings_to_inventory.py --shop-id 11
```

`--listing-id ITEM_ID` limite l'aperçu et l'exécution à une annonce. L'option
peut être répétée, mais le premier pilote doit rester unitaire. Un ItemID
inconnu, déjà Inventory ou n'appartenant pas au shop est refusé avant tout
appel eBay.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/migrate_ebay_listings_to_inventory.py \
  --shop-id 1 --listing-id 395678373177
```

La migration réelle utilise `bulkMigrateListing`, par lots de cinq annonces de
la même marketplace. eBay peut refuser une annonce sans SKU, Business Policies,
adresse ou durée/type compatible. Seules les réponses eBay réussies basculent
le routage interne vers Inventory; les échecs restent gérables par Trading.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/migrate_ebay_listings_to_inventory.py \
  --shop-id 1 --listing-id 395678373177 \
  --execute --confirm MIGRATE-INVENTORY-1
```

La commande est réservée à un vendeur déjà connecté par OAuth avec
`sell.inventory`. Elle ne constitue pas une découverte distante des annonces:
le rapport d'enrôlement et de réconciliation vendeur prévu dans la roadmap doit
précéder une migration généralisée.
# Sélection du mode d'enrôlement eBay d'un shop

Le point d'entrée est `projects/seller_workspace/scripts/maintenance/manage_ebay_shop_mode.py`.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_shop_mode.py \
  status --shop-id 1

projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_shop_mode.py \
  configure --shop-id 1 --mode manual_csv \
  --confirm SET-EBAY-MODE-1-MANUAL-CSV
```

`status` indique si le shop utilise le parcours API ou NO API/CSV, si ce choix
est explicite, et l'état OAuth/API. `configure` persiste ce choix après une
confirmation littérale. Le mode `manual_csv` utilise les imports Seller Hub
pour constituer la liste des annonces et les exports CSV existants pour les
mises à jour. Le mode `api` exige ensuite le consentement OAuth; il n'active pas
à lui seul les mises à jour automatiques.
# Backfill du référentiel unifié des listings eBay

Le point d'entrée est
`projects/seller_workspace/scripts/maintenance/backfill_ebay_discovered_listings.py`.

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/backfill_ebay_discovered_listings.py \
  --shop-id 1
```

Rejoue les imports Seller Hub déjà présents et le dernier audit API local dans
`ebayDiscoveredListings`. La commande est idempotente, ne contacte pas eBay et
ne modifie ni les annonces ni le canal CSV/API. `--database` permet de viser
une base SQLite de test.
# Préparation de la migration eBay NO API vers API

Le point d'entrée est `projects/seller_workspace/scripts/maintenance/manage_ebay_api_migration.py`.

La baseline peut être obtenue automatiquement, sans session Seller Hub, via
le rapport officiel eBay Sell Feed `LMS_ACTIVE_INVENTORY_REPORT`:

```bash
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/import_ebay_active_inventory_baseline.py \
  --shop-id 1
```

La commande crée uniquement une tâche de rapport en lecture, attend sa fin,
télécharge son ZIP/XML et rapproche les Item IDs du dernier audit API. Elle ne
modifie aucune annonce. L'import CSV Seller Hub reste disponible comme solution
de repli pour les comptes sans OAuth ou en cas d'indisponibilité de Feed API.

```bash
# Lire l'état local
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_api_migration.py \
  status --shop-id 1

# Figer la baseline CSV récente et démarrer la préparation
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_api_migration.py \
  start --shop-id 1 --confirm START-API-MIGRATION-1

# Après OAuth et la découverte API, rapprocher les observations locales
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_api_migration.py \
  evaluate --shop-id 1

# Prévisualiser la bascule sur une seule annonce, sans aucune écriture
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_api_migration.py \
  plan --shop-id 1 --pilot-ebay-id 395678373177

# Appliquer uniquement la bascule locale après validation du plan
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_api_migration.py \
  cutover --shop-id 1 --pilot-ebay-id 395678373177 \
  --confirm CUTOVER-SHOP-1-ITEM-395678373177

# Après le premier succès API, relire et vérifier exactement le pilote
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_api_migration.py \
  verify --shop-id 1

# Revenir au writer CSV si le pilote doit être abandonné
projects/infra/.venv/bin/python projects/seller_workspace/scripts/maintenance/manage_ebay_api_migration.py \
  rollback --shop-id 1 \
  --confirm ROLLBACK-SHOP-1-ITEM-395678373177
```

`start` exige un import Seller Hub datant de moins de 24 heures par défaut;
`--max-baseline-age-hours` permet d'abaisser ou relever explicitement ce seuil.
`evaluate` compare les Item IDs vus par CSV et API, ainsi que les doublons,
conflits de marketplace et annonces terminées. Chaque anomalie est placée dans
la file Review locale; une nouvelle évaluation résout automatiquement celles
qui ont disparu. Ces commandes ne contactent pas eBay, n'activent pas l'API et
ne changent pas le writer effectif du shop.

Les annonces détectées sur une marketplace hors du périmètre applicatif
(`EBAY_DE`, `EBAY_FR`, `EBAY_GB`, `EBAY_US`) sont signalées dans
`unsupportedMarketplaceItemIds`, mais ne bloquent pas la réconciliation. Elles
restent exclues des mises à jour automatiques. De même, le dispatcher ignore
une annonce protégée, terminée, en conflit ou hors périmètre et journalise un
avertissement, sans empêcher la mise à jour des autres annonces sûres.
Une annonce déjà indisponible conserve son dernier prix eBay au lieu de recevoir
le prix technique de repli. Le seuil `maxPriceChangePercent` du shop bloque et
signale également toute variation de prix anormalement forte.

`plan` exige un Item ID pilote explicitement sélectionné. Il renvoie l'état
avant/après, les changements locaux qui seraient appliqués, les contrôles
bloquants et `writesPerformed: 0`. La synchronisation automatique reste
désactivée dans l'état cible jusqu'à vérification manuelle du prix et du stock
du pilote. Un exit code `2` indique que le plan contient au moins un contrôle
bloquant; aucun changement n'est appliqué dans les deux cas.

`cutover` exige que le même plan soit entièrement vert et que la confirmation
contienne le shop et l'Item ID exacts. La transaction locale active le writer
API avec `maxUpdatesPerRun=1`, conserve l'export CSV disponible, désactive la
synchronisation planifiée et enregistre l'unique pilote autorisé. Elle
n'appelle pas eBay. Elle initialise également l'état de comparaison avec les
prix et quantités du dernier audit API réconcilié: le premier cycle global ne
renvoie donc pas toutes les annonces, seulement les différences réelles.
Elle persiste aussi la route marketplace de chaque annonce Trading réconciliée;
aucune mise à jour multi-marketplace ne repose ensuite sur le site par défaut
du shop. Après le premier succès du pilote, toute nouvelle écriture
est bloquée jusqu'à la vérification distante du prix et de la quantité.

`verify` effectue exactement une lecture distante: `GetItem` pour une route
Trading ou `getOffer` pour une route Inventory. Le prix et la quantité sont
comparés au snapshot enregistré après le succès d'écriture. Une correspondance
exacte passe le pilote à `verified` et libère le verrou; un écart renvoie le
code `2`, conserve le blocage et crée une entrée Review. Une erreur réseau ne
valide pas le pilote et peut être réessayée sans nouvelle écriture eBay.

`rollback` ne contacte pas eBay. Il exige que la synchronisation automatique
soit désactivée et qu'aucun run ne soit en cours, puis restaure dans une seule
transaction `manual_csv`, `enabled=0`, `updateMode=csv` et la limite
`maxUpdatesPerRun` mémorisée avant la bascule. L'export CSV reste disponible.
Si le pilote avait déjà été envoyé, son prix/stock distant doit être contrôlé
avant tout import CSV ultérieur; le rollback ne tente pas d'annuler aveuglément
une modification eBay déjà confirmée.

## Audit manuel des anomalies du score Performance

Le calcul et l’affichage du score sont en lecture seule. L’écriture des seules
anomalies structurées dans `ebayActivityEvents` est une commande explicite :

```bash
PYTHONPATH=/home/frederic/project projects/infra/.venv/bin/python \
  projects/seller_workspace/scripts/maintenance/audit_performance_scores.py \
  --shop 1 --day 2026-10-17
```

La commande est idempotente par annonce, jour calculé et motif. Les états
attendus comme une cohorte trop petite, une disponibilité inconnue ou l’absence
de ventilation des vues ne sont pas journalisés. Aucun cron n’est installé pour
ce traitement dans cette phase.
## Outils de maintenance Performance et migration

- `projects/seller_workspace/scripts/apply_audited_title_corrections.py` : applique le CSV de corrections de titres auditées aux shops concernés, avec validation à 80 caractères et journalisation des résultats eBay.
- `projects/seller_workspace/scripts/maintenance/migrate_ebay_product_drafts.py` : initialise les brouillons produit assistant manquants pour les annonces déjà rattachées à une fiche fournisseur interne.
- `projects/seller_workspace/scripts/diagnostics/analyze_ebay_listing_performance.py` : diagnostic en lecture seule d'une annonce eBay et de ses périodes de prix et de trafic.
- `projects/seller_workspace/scripts/diagnostics/report_performance_advisor_feedback.py` : agrège en lecture seule le dernier feedback opérateur par recommandation de l’Assistant Performance. Exemple : `PYTHONPATH=/home/frederic/project projects/infra/.venv/bin/python projects/seller_workspace/scripts/diagnostics/report_performance_advisor_feedback.py --days 28` ; `--shop-id` limite facultativement le rapport à un shop.
- `projects/seller_workspace/scripts/maintenance/init_marketplace_schema.py` : initialise de façon additive les contrats marketplace communs et les tables OnBuy dans la base principale. La commande ne contacte aucune marketplace et ne publie aucune offre.
- `projects/seller_workspace/scripts/maintenance/collect_germany_earlier_traffic.py` : collecte bornée des journées allemandes antérieures autorisées.
- `projects/seller_workspace/scripts/maintenance/collect_germany_pilot_traffic.py` : collecte pilote allemande.
- `projects/seller_workspace/scripts/maintenance/collect_germany_historical_traffic.py` : collecte historique allemande contrôlée par quota.
- `projects/seller_workspace/scripts/maintenance/collect_bounded_france_traffic.py` : collecte française bornée.
- `projects/seller_workspace/scripts/maintenance/reread_bounded_france_traffic.py` : relecture française bornée sans inventer de zéros.
- `projects/seller_workspace/scripts/maintenance/audit_performance_scores.py` : audit en lecture seule des scores Performance.
- `projects/seller_workspace/scripts/maintenance/refresh_sales_category_mappings.py` : actualise le cache des catégories fournisseur utilisé par l'analyse des ventes ; les pages temporairement indisponibles restent à réessayer sans faire échouer toute la routine.
- `projects/seller_workspace/scripts/maintenance/reset_empty_ebay_shop.py` : réinitialisation contrôlée d'un shop eBay vide.
- `projects/seller_workspace/scripts/maintenance/remove_legacy_sheet_listing_links.py` : retrait définitif des liaisons listing héritées du tableur.
- `projects/seller_workspace/scripts/maintenance/backfill_supplier_product_guards.py` : simule par défaut le rattachement déterministe des restrictions eBay actives à une référence fournisseur globale. `--apply` crée uniquement les protections résolues, sans appel ni écriture eBay ; les cas non résolus restent listés séparément.
- `projects/seller_workspace/scripts/maintenance/send_captcha_recap.py` : vide, selon la fenêtre anti-spam de 30 minutes, les détections CAPTCHA déjà auditées et envoie leur récapitulatif par le mécanisme email existant. La commande n’effectue ni scrape ni reprise de job et n’envoie rien lorsqu’aucun nouvel incident n’est en attente.
