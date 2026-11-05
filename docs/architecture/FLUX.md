# Flux actuels

- Date du relevé : 2026-10-21
- Commit de code initialement analysé : `295dfdbfcc37f4776e0b25a12d48316abb5e87a9`
- Instantané relu pour cette étape : `574b44a`

## Fichiers consultés

`services/ebay/listing/capture_api.py`, `assisted_chat_api.py`,
`assisted_publication_service.py`, `services/ebay/service.py`,
`automatic_sync.py`, `performance_collection.py`, `performance_scoring.py`,
`listing_audit.py`, `listing_restrictions.py`, `ebay_api_quota.py`,
`services/supplier_monitor/{api,repository,processor}.py`,
`scripts/maintenance/{ebay_sync_dispatcher,collect_listing_performance,process_supplier_monitor_observations,audit_performance_scores}.py`,
`ops/root_crontab.txt` et les tests homonymes.

Le diagramme global est dans `diagrams/flux_principaux.mmd`.

## Grab — capture d'une fiche fournisseur

1. Listing Capture lit la fiche fournisseur et appelle les routes
   `/api/ebay/listing-sources*` (`browser_extensions/ebay_listing_capture/`,
   `services/ebay/listing/capture_api.py`).
2. Le serveur authentifie le jeton du shop, normalise/déduplique la source et
   écrit `ebaySourceCaptures`, `ebayProductDrafts` et
   `ebayProductDraftOwners` (`capture_api.py`, `listing/repository.py`,
   `listing/schema.py`).
3. Les étapes ChatGPT et taxonomie écrivent le brouillon, les exécutions LLM,
   la mémoire de catégorie et les événements de workflow
   (`assisted_chat_api.py`, `ebayListingDrafts`, `ebayLlmRuns`, tables
   `ebayTaxonomy*`).

Fréquence : à la demande de l'extension, sans cron. Points de défaillance
connus : jeton/shop invalide, source non autorisée, réponse JSON LLM invalide,
catégorie/aspects non résolus et canal navigateur fermé ; ils sont couverts
par `tests/test_ebay_listing_capture_api.py`,
`tests/test_ebay_listing_assisted_chat_api.py` et les tests d'extension
`test_ebay_extension_*`.

## Publish — validation et publication

Le brouillon validé est préparé par `assisted_publication_service.py` avec les
policies et l'emplacement de `ebaySellerMarketplaceConfigs` et
`ebayMarketplaceItemLocations`. Le flux Inventory écrit l'item, l'offre et sa
publication par `inventory_client.py`/`pending_offer_client.py`; les reçus et
transitions sont conservés dans `ebayPendingReviewOffers`,
`ebayPendingOfferEvents`, `ebayListingDraftSubmissions` et
`ebayListingRoutes`. L'association locale rejoint ensuite `listings`,
`ebayDiscoveredListings`, `ebayConfirmedListingAssociations` et
`ebaySkuIdentities` (`listing/publication_linker.py`,
`listing_association.py`, `sku_identity.py`).

Fréquence : action opérateur depuis l'extension ; les jobs bulk ont leur propre
lease/retry dans `ebayBulkJobs`, `ebayBulkJobItems` et `ebayBulkJobEvents`
(`listing/bulk_jobs.py`). Points de défaillance : readiness/policies absentes,
contrat eBay invalide, frais non confirmés, erreur Inventory/Trading ou perte
du workflow navigateur (`assisted_publication_service.py`,
`tests/test_ebay_assisted_publication_service.py`,
`tests/test_ebay_extension_durable_bulk.py`).

## Monitor — prix et disponibilité fournisseur

`enqueue_due_browser_jobs` sélectionne les produits attachés à un catalogue
actif dont la source a au moins deux heures. La file accepte au maximum cinq
jobs par claim, avec un lease de trente minutes
(`services/supplier_monitor/repository.py`: `BROWSER_DUE_SECONDS`,
`MAX_BROWSER_QUEUE`, `DEFAULT_LEASE_SECONDS`). Supplier Monitor réclame le
job, charge la page/feed, transmet l'observation idempotente et les événements
client. `process_supplier_monitor_observations` applique les observations
toutes les minutes selon le crontab versionné, met à jour `products` et
`trackings`, historise `supplierOfferChanges`, puis demande une synchro delta
eBay (`repository.py`, `processor.py`, `ops/root_crontab.txt`).

Le dispatcher serveur tourne toutes les cinq minutes dans la configuration
versionnée. Il sélectionne aussi les produits VEVOR listés de plus de quatre
heures ; Amazon est explicitement exclu du scraper serveur
(`product/selection_repository.py`, `ebay_sync_dispatcher.py`). AliExpress
reste servi par son adaptateur API ; le chemin navigateur couvre Amazon UK,
VEVOR DE/FR/US/UK, AOSOM UK et TBTrade UK
(`services/supplier_monitor/repository.py`, `providers/`).

Points de défaillance : lease expiré, onglet fermé, CAPTCHA/authentification,
transport HTTP, devise/destination incohérente ou payload incomplet. Ces cas
sont journalisés dans `supplierMonitorEvents` et couverts par
`tests/test_supplier_monitor_extension.py` et
`tests/test_supplier_monitor_api.py` et
`tests/test_supplier_monitor_extension.py`.

## Protect — calcul et synchronisation prix/stock

Le dispatcher réclame les shops échus dans `ebayAutomaticSyncSettings`, scrape
les produits dus, calcule les lignes exportables puis appelle
`services/ebay/service.py` (`automatic_sync.py`,
`scripts/maintenance/ebay_sync_dispatcher.py`, `shop/export.py`). Le service
compare prix/quantité calculés au dernier état de `ebayListingSyncState` et
envoie seulement les différences. Il applique les stratégies Suiveur,
Toujours/Auto, les protections `ebayListingProtections`, le plafond de limite
de vente et la fraîcheur quotidienne de conformité/localisation
(`stock_strategy.py`, `listing_protection.py`, `selling_limit.py`,
`service.py`).

Fréquence : dispatcher toutes les cinq minutes ; intervalle normal de shop 12
heures et demande delta au plus une fois par heure
(`automatic_sync.py`, `ops/root_crontab.txt`). Chaque publication de synchro
effectue également l'audit du catalogue vendeur (`ebay_sync_dispatcher.py`).
Points de défaillance : route/offer/SKU absent, limite de vente, protection,
devise/prix fournisseur absent, erreur eBay partielle ou verrou/timeout ; les
runs et détails vont dans `ebaySyncRuns` et `ebayActivityEvents`
(`service.py`, `activity.py`, `tests/test_ebay_service.py`).

## Commandes et remboursements

`refresh_recent_orders` appelle Sell Fulfillment, convertit chaque ligne et
fait un upsert dans `ebayOrderLines`; les remboursements confirmés sont
remplacés dans `ebayOrderRefunds` pour la ligne concernée
(`performance_collection.py`). Ce flux est exécuté pendant la collecte de
performance quotidienne. Les lignes annulées sont distinguées dans les
métriques et ne deviennent pas des transactions de scoring
(`performance_collection.py`, `tests/test_ebay_performance_collection.py`).

Point de défaillance : token/scope Fulfillment, pagination ou payload de
commande incomplet ; l'erreur remonte dans le résumé de collecte et le journal
d'activité (`performance_collection.py`).

## Collecte de performance et quota

Le cron versionné lance `collect_listing_performance.py` chaque jour à 06:20.
Le service appelle Analytics `traffic_report`, Fulfillment et Marketing,
écrit `ebayListingTrafficDays`, `ebayListingMetricDays`, l'archive des
relectures, les commandes, les tâches de rapport publicitaire et les retries
(`ops/root_crontab.txt`, `performance_collection.py`). Le dispatcher de cinq
minutes surveille et rejoue les collectes quotidiennes, historiques et
publicitaires dues (`ebay_sync_dispatcher.py`).

Avant et après une reprise, `getRateLimits` est lu avec un jeton application ;
les observations vont dans `ebayAnalyticsQuotaObservations` et la projection
courante dans `ebayAnalyticsQuotaState`. Le backfill réserve les appels
nécessaires à la collecte prioritaire (`ebay_api_quota.py`,
`performance_collection.py`). Points de défaillance : quota inconnu/épuisé,
HTTP 429, rapport non final, jour/marketplace incohérent, autorisation absente
ou verrou de quota occupé ; ils deviennent un report/retry plutôt qu'un zéro
de métrique (`tests/test_ebay_api_quota.py`,
`tests/test_ebay_performance_collection.py`).

## Scoring

`list_shop_period_performance` construit les enregistrements observés, leur
couverture et disponibilité puis appelle `score_listings`. Le moteur calcule
les percentiles et composantes V/A/C, un score complet ou partiel et sa
confiance ; il ne persiste pas à lui seul le rendu de page
(`performance_collection.py`, `performance_scoring.py`). La CLI
`audit_performance_scores.py` parcourt explicitement les pages et persiste les
anomalies structurées via `record_score_anomalies` ; elle n'est référencée par
aucun cron versionné (`scripts/maintenance/audit_performance_scores.py`,
`ops/root_crontab.txt`).

Points de défaillance/indisponibilité : existence non prouvée, restriction,
composantes ou couverture insuffisantes, disponibilité inconnue. Les règles
sont testées dans `tests/test_ebay_performance_scoring.py` et
`tests/test_ebay_performance_collection.py`.

## Restrictions et audit catalogue

`listing_audit.py` lit `GetMyeBaySelling`/ActiveList, les routes et découvertes
locales, puis effectue des contrôles administratifs bornés (`GetItem`) pour la
population planifiée. La persistance met à jour le catalogue découvert et
enregistre les violations via `listing_restrictions.py` dans
`ebayListingProtections`, `ebayListingHistory` et `ebayActivityEvents`. Une
restriction reste active jusqu'à une levée opérateur ; un trafic postérieur
n'est qu'un candidat (`listing_audit.py`, `listing_restrictions.py`).

Fréquence : à chaque synchronisation automatique, pendant la découverte
d'enrôlement et lors du refresh/sync manuel
(`ebay_sync_dispatcher.py`, `shop_overview_api.py`). Point de défaillance : la
liste active ne suffit pas à prouver l'absence de restriction et les appels
administratifs sont volontairement bornés ; `ebayListingAdministrativeChecks`
conserve leur dernier résultat (`tests/test_ebay_listing_audit.py`,
`tests/test_ebay_listing_restrictions.py`).
