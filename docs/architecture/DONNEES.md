# Données SQLite actuelles

- Date du relevé : 2026-10-21
- Commit de code initialement analysé : `295dfdbfcc37f4776e0b25a12d48316abb5e87a9`.
- Commit documentaire de l'étape 1 et instantané relu : `574b44a`.
- Base inspectée en lecture seule :
  `projects/seller_workspace/data/database.db`
- Inventaire observé : **116 tables** et **5 vues**, hors tables internes
  `sqlite_*`.

## Sources et méthode

- Schéma réel : `sqlite_master`, `PRAGMA table_info`, `PRAGMA index_list`,
  `PRAGMA index_info` et `PRAGMA foreign_key_list` sur
  `data/database.db`, ouverte avec `mode=ro`.
- Connexion applicative : `core/database.py`.
- Propriétaires de schéma eBay : `services/ebay/listing/schema.py`,
  `services/ebay/sync_schema.py` et les modules cités dans les tableaux.
- Schéma d'authentification : `services/web_auth.py`.
- Schéma Supplier Monitor : `services/supplier_monitor/repository.py`.
- Schéma générique historique : le DDL d'origine n'est pas présent pour
  toutes les tables ; dans ce cas, le rôle est déduit de ses colonnes/usages ou
  marqué **non vérifié**.

Notation : `PK` = clé primaire, `UQ` = contrainte/index unique, `IX` = index
secondaire, `FK` = clé étrangère déclarée dans le DDL. Les index
`sqlite_autoindex_*` ne sont pas nommés ci-dessous : leur colonnes figurent sous
`UQ`. Une relation dite *implicite* repose sur des colonnes communes mais n'est
pas une `FOREIGN KEY` SQLite.

Le `PRAGMA foreign_keys` de la connexion de lecture valait `0` au relevé.
`core/database.py` configure `busy_timeout`, WAL et `synchronous=NORMAL`, mais
n'active pas globalement les clés étrangères. `services/web_auth.py` et
`services/shop_onboarding.py` les activent sur certaines connexions. Le niveau
d'application effectif pour toutes les autres connexions est donc **non
vérifié**. `PRAGMA foreign_key_check` trouve **14 071** violations : 14 058
`catalogProduct.productId→products.id`, 12
`trackings.productId→products.id` et 1
`productScrapeRetries.productId→products.id`. Le schéma déclare 89 groupes de
FK (`data/database.db`, relevé en lecture seule du 21 octobre 2026).

## Classification

- **eBay** : table préfixée `ebay`, table `shopEbayAccounts`, ou table
  `listings` portant `ebayId` (`sqlite_master`, tables concernées).
- **Générique** : shops, catalogue, produits, fournisseurs, suivi fournisseur,
  facturation et utilisateurs sans identifiant eBay propre
  (`sqlite_master`, tables concernées).
- **Mixte** : qualification documentaire ajoutée lorsque le nom et la donnée
  restent génériques mais que le propriétaire ou un consommateur est eBay.
  `productScrapeRetries` est créé par `services/ebay/sync_schema.py`,
  `supplierOfferChanges` par `services/ebay/performance_collection.py`, et la
  vue `products_stockPending_available` joint `listings`. Ces objets restent
  dans le tableau générique afin de ne pas falsifier leur schéma.

## Tables génériques

| Table | Rôle observé | Clés et index | Relations FK déclarées | Source d'usage |
|---|---|---|---|---|
| `buyerCountries` | Référentiel des pays acheteurs. | PK `id`; UQ `label`. | — | `tests/test_sheets_reference_repository.py` |
| `catalogs` | Catalogue rattaché à un shop. | PK `id`; UQ `shopId`; IX/UQ `idx_catalogs_shopId`. | `shopId→shops.id` | `tests/test_sheets_shop_repository.py` |
| `catalogProduct` | Association catalogue→produit. | PK `id`; UQ `(catalogId,productId)`; IX `productId`. | `catalogId→catalogs.id`; `productId→products.id` | `tests/test_ebay_listing_association.py` |
| `countries` | Référentiel pays. | PK `id`; UQ `label`, `code`, `letter`; IX `code`. | — | `tests/test_common_utils_unit.py` |
| `country_tlds` | Association TLD→pays. | PK `id`; UQ/IX `tld`. | `countryId→countries.id` | `tests/test_common_utils_unit.py` |
| `exports` | Exports produits par shop ; rôle précis **non vérifié**. | PK `id`; IX `shopId`. | `shopId→shops.id` | `services/aliexpress_auth_alerts.py` |
| `features` | Référentiel de fonctionnalités/options shop. | PK `id`; UQ `label`, `functionName`. | — | `tests/test_ebay_listing_pricing.py` |
| `listingCounters` | Compteurs de listings utilisés par la facturation. | PK `id`; IX `shopId`. | `shopId→shops.id` | `shop/billing.py` |
| `platformCatalog` | Association plateforme→catalogue. | PK `id`; UQ `platformId`. | `platformId→platforms.id`; `catalogId→catalogs.id` | DDL `platformCatalog`; propriétaire de code **non vérifié** |
| `platformCsvColumns` | Configuration des colonnes CSV d'une plateforme. | PK `id`; IX `platformId`. | `platformId→platforms.id` | `tests/test_common_utils_unit.py` |
| `platformParameters` | Paramètres par plateforme. | PK `id`; UQ `platformId`. | `platformId→platforms.id` | `tests/test_common_utils_unit.py` |
| `platforms` | Plateformes de vente et leur fournisseur de plateforme. | PK `id`; UQ `domain`; IX `providerId`. | `providerId→providers.id` | `tests/test_shop_onboarding.py` |
| `prices` | Valeurs tarifaires associées à une fonctionnalité. | PK `id`. | `featureId→features.id` | `tests/test_sheets_reference_repository.py` |
| `productScrapeRetries` | Retry persistant de scraping produit. | PK `productId`; IX `(status,nextRetryAt)`. | `productId→products.id` | `services/ebay/sync_schema.py` |
| `products` | Produit fournisseur canonique : URL, fournisseur, pays, prix, quantité et état. | PK `id`; UQ `url`; IX `id`, `countryId`, `providerId`. | `countryId→countries.id`; `providerId→providers.id` | `core/product_records.py`, `product/persistence.py` |
| `providers` | Référentiel fournisseurs. | PK `id`; UQ `label`, `letter`. | — | `tests/test_shop_onboarding.py` |
| `quantities` | Référentiel quantité/stock lié à une fonctionnalité. | PK `id`; UQ `label`; IX `featureId`. | `featureId→features.id` | `tests/test_ebay_listing_pricing.py` |
| `sellers` | Identité vendeur générique. | PK `id`. | — | `tests/test_shop_onboarding.py` |
| `shopBillingSettings` | Paramètres de facturation du shop. | PK `shopId`. | `shopId→shops.id` | `shop/billing_dispatch.py` |
| `shopCatalog` | Association shop→catalogue. | PK `id`; IX `shopId`, `catalogId`. | `shopId→shops.id`; `catalogId→catalogs.id` | `tests/test_sheets_shop_repository.py` |
| `shopCredentials` | JSON de compte de service Google par shop, sans chiffrement applicatif visible. | PK `id`; UQ `shopId`. | `shopId→shops.id` | `services/credentials.py` |
| `shopFeatures` | Association shop→fonctionnalité. | PK `id`; IX `shopId`, `featureId`. | `shopId→shops.id`; `featureId→features.id` | `tests/test_ebay_listing_pricing.py` |
| `shopParameters` | Paramètres généraux du shop, dont timezone et identifiants historiques Sheets. | PK `id`; UQ `shopId`, `gsheetId`, `token`; IX `shopId`, `timezoneId`. | `shopId→shops.id`; `timezoneId→timezones.id` | `shop/repository.py`, `tests/test_ebay_manual_listing_import.py` |
| `shops` | Racine du workspace vendeur. | PK `id`; IX `sellerId`, `platformId`. | `sellerId→sellers.id`; `platformId→platforms.id` | `shop/repository.py` |
| `supplierMonitorEvents` | Journal technique par job du moniteur fournisseur. | PK `id`; UQ `sourceKey`; IX `(jobId,created,id)`. | `jobId→supplierMonitorJobs.id`; `productId→products.id` | `services/supplier_monitor/repository.py` |
| `supplierMonitorJobs` | File distribuée de vérification fournisseur et lease client. | PK `id`; UQ partiel `productId` actif; IX claim, rétention et alertes. | `shopId→shops.id`; `productId→products.id` | `services/supplier_monitor/repository.py` |
| `supplierMonitorMaintenance` | État de maintenance du moniteur ; sémantique exacte **non vérifiée**. | PK `id`. | — | `services/supplier_monitor/repository.py` |
| `supplierMonitorObservations` | Remontées idempotentes du client de monitoring avant application. | PK `id`; UQ `idempotencyKey`; IX `jobId`, `(applyStatus,receivedAt,id)`. | `jobId→supplierMonitorJobs.id`; `productId→products.id` | `services/supplier_monitor/repository.py` |
| `supplierOfferChanges` | Historique de changements prix/disponibilité fournisseur utilisé par la performance. | PK/UQ `(productId,field,observedAt)`. | `productId→products.id` *implicite* | `services/ebay/performance_collection.py` |
| `timezones` | Référentiel des fuseaux. | PK `id`; UQ `label`. | — | `tests/test_shop_repository.py` |
| `trackings` | Historique des états disponible/indisponible d'un produit. | PK `id`; IX `productId`, `(productId,available,created)`. | `productId→products.id` | `product/persistence.py`, `tests/test_scheduled_product_selection.py` |
| `webSessions` | Sessions web révocables. | PK `id`; UQ `tokenHash`; IX `(tokenHash,expiresAt,revokedAt)`. | `userId→webUsers.id` | `services/web_auth.py` |
| `webUserShops` | Autorisations utilisateur→shop. | PK/UQ `(userId,shopId)`. | `userId→webUsers.id`; `shopId→shops.id` | `services/web_auth.py` |
| `webUsers` | Comptes de connexion web. | PK `id`; UQ `email`. | — | `services/web_auth.py` |

## Tables propres à eBay

### Comptes, connexion, shops et exécutions

| Table | Rôle observé | Clés et index | Relations FK déclarées | Source |
|---|---|---|---|---|
| `ebayAccountDeletionNotifications` | Idempotence des notifications de suppression de compte. | PK/UQ `notificationId`. | — | `services/ebay/deletion.py` |
| `ebayAccounts` | Compte vendeur eBay, environnement, identité et jetons. | PK `id`; UQ `(environment,identityHash)`; IX `eiasTokenHash`. | — | `services/ebay/accounts.py` |
| `ebayConnectGrants` | Jetons de connexion OAuth à usage unique. | PK/UQ `grantHash`. | `shopId→shops.id` | `services/ebay/accounts.py` |
| `ebayOAuthStates` | État anti-CSRF du callback OAuth. | PK/UQ `stateHash`. | `shopId→shops.id` | `services/ebay/accounts.py` |
| `shopEbayAccounts` | Association shop→compte eBay. | PK `shopId`; IX `ebayAccountId`. | `shopId→shops.id`; `ebayAccountId→ebayAccounts.id` | `services/ebay/accounts.py` |
| `ebaySellerMarketplaceConfigs` | Policies et activation par compte/marketplace. | PK/UQ `(ebayAccountId,marketplaceId)`. | `ebayAccountId→ebayAccounts.id` | `services/ebay/listing/schema.py` |
| `ebayMarketplaceItemLocations` | Inventory location par compte/marketplace. | PK/UQ `(ebayAccountId,marketplaceId)`; UQ `(ebayAccountId,merchantLocationKey)`. | `ebayAccountId→ebayAccounts.id` | `services/ebay/listing/schema.py` |
| `ebayShopEnrollmentDiscovery` | État et retry de découverte d'enrôlement. | PK `shopId`; IX `(status,nextAttemptAt)`. | `shopId→shops.id` | `services/ebay/accounts.py` |
| `ebayShopIntegrationModes` | Mode d'intégration du shop. | PK `shopId`. | `shopId→shops.id` | `services/ebay/shop_mode.py` |
| `ebayShopApiMigrations` | État de migration API du shop. | PK `shopId`. | `shopId→shops.id` | `services/ebay/api_migration.py` |
| `ebayApiCutoverPilots` | Garde-fous du pilote de bascule API. | PK `shopId`. | `shopId→shops.id` | `services/ebay/api_cutover.py` |
| `ebayAutomaticSyncSettings` | Paramètres et prochaine échéance de synchro automatique. | PK `shopId`; IX `(automaticPriceUpdateEnabled,nextDueAt)`. | `shopId→shops.id` | `services/ebay/sync_schema.py` |
| `ebaySyncRuns` | Exécutions de synchronisation eBay. | PK `id`. | `shopId→shops.id`; `ebayAccountId→ebayAccounts.id` | `services/ebay/accounts.py` |
| `ebayManualListingSyncJobs` | Progression d'une synchronisation manuelle. | PK/UQ `jobId`; IX `(shopId,status,updated)`. | `shopId` *implicite* | `services/ebay/shop_overview_api.py` |

### Catalogue eBay, associations, identités et protection

| Table | Rôle observé | Clés et index | Relations FK déclarées | Source |
|---|---|---|---|---|
| `listings` | Liaison opérationnelle shop/produit/annonce eBay. | PK `id`; UQ `(shopId,ebayId)`. | `shopId→shops.id`; `productId→products.id`; `quantityId→quantities.id` | `services/ebay/listing_association.py`, DDL `listings` |
| `ebayDiscoveredListings` | Projection du catalogue découvert via API. | PK/UQ `(shopId,ebayId)`; IX `(shopId,marketplaceId,linkStatus,remoteState)`, `(shopId,productId)`. | `shopId→shops.id` | `services/ebay/discovered_listings.py` |
| `ebayConfirmedListingAssociations` | Confirmation explicite annonce→produit. | PK/UQ `(shopId,ebayId)`. | `shopId`, `productId` *implicites* | `services/ebay/listing_association.py` |
| `ebayListingRoutes` | Route de mise à jour Trading/Inventory par annonce. | PK/UQ `(shopId,ebayId)`; UQ `(ebayAccountId,offerId)`; IX compte/marketplace/modèle. | Identifiants *implicites* | `services/ebay/listing_routes.py` |
| `ebaySkuIdentities` | Identité SKU canonique par ligne listing. | PK/UQ `(shopId,listingRowId)`; UQ `canonicalSku`; IX `(shopId,ebayId)`. | Identifiants *implicites* | `services/ebay/sku_identity.py` |
| `ebayManualListings` | Annonces importées manuellement. | PK/UQ `(shopId,marketplaceId,ebayId)`; IX `(shopId,marketplaceId,updated)`. | `shopId→shops.id` | `services/ebay/manual_listing_import.py` |
| `ebayListingSyncState` | Dernier état local/synchronisé prix-stock. | PK/UQ `(shopId,ebayId)`. | `shopId→shops.id` | `services/ebay/sync_state.py` |
| `ebayListingCompliance` | Projection de conformité par annonce. | PK/UQ `(shopId,ebayId)`; IX `(shopId,marketplaceId)`. | Identifiants *implicites* | `services/ebay/listing/schema.py` |
| `ebayListingProtections` | Protection opérationnelle d'une annonce. | PK/UQ `(shopId,ebayId)`. | `shopId→shops.id` | `services/ebay/listing_protection.py` |
| `ebayListingHistory` | Historique/projection des états d'annonce. | PK/UQ `(shopId,ebayId,state)`; IX `(shopId,state,occurredAt)`. | `shopId→shops.id` | `services/ebay/listing_history.py` |
| `ebayListingAdministrativeChecks` | Date/résultat du dernier `GetItem` administratif. | PK/UQ `(shopId,ebayId)`. | Identifiants *implicites* | `services/ebay/listing_audit.py` |
| `ebayListingRegenerations` | Dernier état de régénération d'annonce. | PK/UQ `(shopId,ebayId)`; IX `(shopId,regeneratedAt)`. | Identifiants *implicites* | `services/ebay/listing/schema.py` |
| `ebayListingStartTimes` | Date de publication/début connue. | PK/UQ `(shopId,ebayId)`. | Identifiants *implicites* | `services/ebay/listing_start_time.py` |
| `ebayInitialScrapeRequests` | File du premier scraping d'un produit associé. | PK/UQ `(shopId,productId)`; IX `(status,nextAttemptAt)`. | Identifiants *implicites* | `services/ebay/initial_scrape.py` |

### Capture, brouillons, revue et publication

| Table | Rôle observé | Clés et index | Relations FK déclarées | Source |
|---|---|---|---|---|
| `ebaySourceCaptures` | Capture normalisée d'une source fournisseur. | PK `id`; IX `(sourceType,sourceId,capturedAt)`. | — | `services/ebay/listing/schema.py` |
| `ebayProductDrafts` | Brouillon produit issu d'une capture. | PK `id`; IX `sourceCaptureId`. | `sourceCaptureId→ebaySourceCaptures.id` | `services/ebay/listing/schema.py` |
| `ebayProductDraftOwners` | Association brouillon produit→shop. | PK `productDraftId`; IX `(shopId,productDraftId)`. | `productDraftId→ebayProductDrafts.id`; `shopId→shops.id` | `services/ebay/listing/schema.py` |
| `ebayProductDraftAdvertisingRates` | Taux publicitaire d'un brouillon produit. | PK/UQ `(shopId,productDraftId)`. | `shopId→shops.id` | `services/ebay/listing_economics.py` |
| `ebayListingDrafts` | Brouillon d'annonce eBay. | PK `id`; IX `(shopId,status)`, `(shopId,targetEbayId)`. | `shopId→shops.id` | `services/ebay/listing/schema.py` |
| `ebayListingDraftSources` | Liaison brouillon annonce→brouillon produit. | PK `listingDraftId`; UQ `productDraftId`. | deux FK vers les brouillons | `services/ebay/listing/schema.py` |
| `ebayAssistedPublicationWorkflows` | État durable du workflow de publication assistée. | PK `listingDraftId`; IX `(status,updated)`. | `listingDraftId→ebayListingDrafts.id` | `services/ebay/listing/schema.py` |
| `ebayLlmRuns` | Exécutions LLM par étape de brouillon. | PK `id`; IX `(productDraftId,step,created)`. | FK vers brouillons produit et listing | `services/ebay/listing/schema.py` |
| `ebayDraftReviewEvents` | Événements ordonnés de revue. | PK `id`; UQ `(listingDraftId,sequence)`. | `listingDraftId→ebayListingDrafts.id` | `services/ebay/listing/schema.py` |
| `ebayListingDraftReviewState` | Projection courante de revue du brouillon. | PK `listingDraftId`. | `listingDraftId→ebayListingDrafts.id` | `services/ebay/listing/schema.py` |
| `ebayListingDraftSubmissions` | Soumission/publish Inventory d'un brouillon. | PK `listingDraftId`; UQ `(ebayAccountId,marketplaceId,sku)`; IX `(ebayAccountId,offerId)`. | FK compte et brouillon | `services/ebay/listing/schema.py` |
| `ebayPendingReviewOffers` | Offre créée en attente de validation. | PK `listingDraftId`; UQ `offerId`, `listingId`, `(ebayAccountId,marketplaceId,sku)`; IX compte/offre. | FK compte et brouillon | `services/ebay/listing/schema.py` |
| `ebayPendingOfferEvents` | Historique de l'offre en attente. | PK `id`; IX `(listingDraftId,created,id)`. | `listingDraftId→ebayPendingReviewOffers.listingDraftId` | `services/ebay/listing/schema.py` |
| `ebaySellerItemDrafts` | Brouillon Seller API rattaché au brouillon interne. | PK `listingDraftId`; UQ `itemDraftId`; IX compte/marketplace/statut. | FK compte et brouillon | `services/ebay/listing/schema.py` |
| `ebayListingImageCache` | Cache Media API image par compte et SHA-256. | PK/UQ `(ebayAccountId,sourceSha256)`; IX `expiresAt`. | `ebayAccountId→ebayAccounts.id` | `services/ebay/listing/schema.py` |
| `ebayListingVideoCache` | Cache Media API vidéo par compte et SHA-256. | PK/UQ `(ebayAccountId,sourceSha256)`; IX `expiresAt`. | `ebayAccountId→ebayAccounts.id` | `services/ebay/listing/schema.py` |
| `ebayReviewItems` | File de revue du workspace. | PK `id`; UQ `(shopId,source,kind,subjectId,marketplaceId)`; IX queue. | `shopId→shops.id` | `services/ebay/review_queue.py` |

### Jobs bulk

| Table | Rôle observé | Clés et index | Relations FK déclarées | Source |
|---|---|---|---|---|
| `ebayBulkJobs` | Job bulk idempotent par shop/requête. | PK `id`; UQ `(shopId,requestKey)`. | `shopId` *implicite* | `services/ebay/listing/bulk_jobs.py` |
| `ebayBulkJobItems` | Items ordonnés, lease et retry d'un job. | PK `id`; UQ `(jobId,itemKey)`, `(jobId,ordinal)`; IX claim. | `jobId→ebayBulkJobs.id` | `services/ebay/listing/bulk_jobs.py` |
| `ebayBulkJobEvents` | Journal d'événements du job/item. | PK `id`; IX `(jobId,created,id)`. | `jobId→ebayBulkJobs.id`; `itemId→ebayBulkJobItems.id` | `services/ebay/listing/bulk_jobs.py` |

### Activité, paramètres commerciaux et limites

| Table | Rôle observé | Clés et index | Relations FK déclarées | Source |
|---|---|---|---|---|
| `ebayActivityEvents` | Journal d'activité eBay immuable/idempotent. | PK `id`; UQ `sourceKey`; IX shop/date, catégorie et action. | `shopId→shops.id` | `services/ebay/activity.py` |
| `ebayActivityProjectionState` | Curseur d'une projection du journal. | PK/UQ `name`. | — | `services/ebay/activity.py` |
| `ebayListingShopSettings` | Paramètres globaux du moteur listing par shop. | PK `shopId`. | `shopId→shops.id` | `services/ebay/listing/schema.py` |
| `ebayListingShopPricing` | Paramètres de prix du moteur listing par shop. | PK `shopId`. | `shopId→shops.id` | `services/ebay/listing/schema.py` |
| `ebayShopPreferences` | Nom/préférences UI eBay du shop. | PK `shopId`. | `shopId→shops.id` | `services/ebay/shop_preferences.py` |
| `ebayShopProfitSettings` | Paramètres de profit globaux. | PK `shopId`. | `shopId→shops.id` | `services/ebay/listing_economics.py` |
| `ebayMarketplaceProfitSettings` | Paramètres de profit par marketplace. | PK/UQ `(shopId,marketplaceId)`. | `shopId→shops.id` | `services/ebay/listing_economics.py` |
| `ebayMarketplaceStockSettings` | Délai/confiance/stratégie stock par marketplace. | PK/UQ `(shopId,marketplaceId)`. | `shopId` *implicite* | `services/ebay/stock_strategy.py` |
| `ebayListingAdvertisingRates` | Taux publicitaire observé par annonce. | PK/UQ `(shopId,ebayId)`. | `shopId→shops.id` | `services/ebay/listing_economics.py` |
| `ebayShopSellingLimits` | Limites et consommation vendeur eBay par shop. | PK `shopId`. | `shopId` *implicite* | `services/ebay/selling_limit.py` |

### Performance, trafic, commandes et quota

| Table | Rôle observé | Clés et index | Relations FK déclarées | Source |
|---|---|---|---|---|
| `ebayAnalyticsQuotaState` | Dernier état du quota par ressource. | PK/UQ `resource`. | — | `services/ebay/ebay_api_quota.py` |
| `ebayAnalyticsQuotaObservations` | Lectures historisées de quota. | PK `id`; IX `observedAt`. | — | `services/ebay/ebay_api_quota.py` |
| `ebayListingTrafficDays` | Statut de collecte trafic par shop/marketplace/jour. | PK/UQ `(shopId,marketplaceId,day)`; IX `(shopId,day,marketplaceId)`. | Identifiants *implicites* | `services/ebay/performance_collection.py` |
| `ebayListingMetricDays` | Métrique quotidienne par annonce. | PK/UQ `(shopId,ebayId,day,metric)`; IX `(shopId,day,metric,ebayId)`. | Identifiants *implicites* | `services/ebay/performance_collection.py` |
| `ebayListingTrafficObservationArchive` | Archive des relectures d'une métrique. | PK/UQ `(shopId,marketplaceId,ebayId,day,metric,observedAt)`. | Identifiants *implicites* | `services/ebay/performance_collection.py` |
| `ebayListingDailyTrafficRetries` | Retry journalier trafic par marketplace. | PK/UQ `(shopId,marketplaceId,day)`. | Identifiants *implicites* | `services/ebay/performance_collection.py` |
| `ebayListingPerformanceRetries` | Retry de collecte performance par shop/jour. | PK/UQ `(shopId,day)`. | `shopId` *implicite* | `services/ebay/performance_collection.py` |
| `ebayListingAdReportTasks` | Tâches de rapport publicitaire par batch. | PK/UQ `(shopId,day,marketplaceId,batchKey)`. | Identifiants *implicites* | `services/ebay/performance_collection.py` |
| `ebayListingFieldChanges` | Changements datés de champs d'annonce. | PK/UQ `(shopId,ebayId,field,observedAt)`. | Identifiants *implicites* | `services/ebay/performance_collection.py` |
| `ebayComparableOffers` | Offres comparables utilisées par le diagnostic performance. | PK `id`. | Identifiants *implicites* | `services/ebay/performance_collection.py` |
| `ebayOrderLines` | Lignes de commande eBay non annulées/collectées. | PK/UQ `(shopId,orderId,lineItemId)`. | Identifiants *implicites* | `services/ebay/performance_collection.py` |
| `ebayOrderRefunds` | Remboursements de lignes de commande. | PK/UQ `(shopId,orderId,lineItemId,refundId)`. | Identifiants *implicites* | `services/ebay/performance_collection.py` |

### Taxonomie et aspects

| Table | Rôle observé | Clés et index | Relations FK déclarées | Source |
|---|---|---|---|---|
| `ebayTaxonomyTrees` | Version d'arbre par marketplace. | PK/UQ `marketplaceId`. | — | `services/ebay/listing/schema.py` |
| `ebayTaxonomyCategories` | Cache des catégories d'un arbre. | PK/UQ `(marketplaceId,categoryId,categoryTreeVersion)`. | — | `services/ebay/listing/schema.py` |
| `ebayTaxonomyCategoryAspects` | Aspects d'une catégorie/version. | PK/UQ `(marketplaceId,categoryId,categoryTreeVersion,name)`. | — | `services/ebay/listing/schema.py` |
| `ebayTaxonomyAspectCaches` | Payload/cache d'aspects par catégorie. | PK/UQ `(marketplaceId,categoryId,categoryTreeVersion)`. | — | `services/ebay/listing/schema.py` |
| `ebayTaxonomyQueries` | Cache des réponses de recherche de catégorie. | PK/UQ `(marketplaceId,normalizedQuery,categoryTreeVersion)`. | — | `services/ebay/listing/schema.py` |
| `ebayTaxonomyApiCalls` | Compteur d'appels Taxonomy par opération. | PK/UQ `(marketplaceId,operation)`. | — | `services/ebay/listing/schema.py` |
| `ebayTaxonomyCategoryMemory` | Mémoire des catégories acceptées par famille. | PK/UQ `(marketplaceId,categoryTreeVersion,familyKey,categoryId)`; IX lookup. | — | `services/ebay/taxonomy/category_memory.py` |
| `ebayTaxonomyQueryRejections` | Requêtes rejetées par produit/source. | PK/UQ cinq colonnes; IX source et requête. | — | `services/ebay/taxonomy/rejection_memory.py` |
| `ebayBrowseCategoryDiscoveries` | Cache Browse des candidats par type de requête. | PK/UQ `(marketplaceId,queryKind,normalizedQuery)`; IX `(marketplaceId,fetchedAt)`. | — | `services/ebay/taxonomy/browse_category_discovery.py` |
| `ebayCategoryMappings` | Mapping type produit source→catégorie marketplace. | PK/UQ `(sourceType,sourceProductType,marketplaceId)`; IX catégorie/version. | — | `services/ebay/listing/schema.py` |
| `ebayAspectConceptAliases` | Alias normalisés de concepts d'aspect. | PK/UQ `(concept,marketplaceId,normalizedAlias)`. | — | `services/ebay/listing/aspect_resolution.py` |
| `ebayAspectResolutionEvents` | Mesures de résolution d'aspects. | PK `id`; IX marketplace/catégorie/concept/résultat/date. | — | `services/ebay/listing/aspect_resolution.py` |

## Vues SQLite

| Vue | Rôle calculé | Tables/vues lues | Source |
|---|---|---|---|
| `IndisponibleSequence` | Transitions indisponible→disponible commencées dans les dernières 24 h. | `trackings` | DDL de la vue dans `sqlite_master`; propriétaire **non vérifié** |
| `LastAvailableTracking` | Date du dernier tracking si le dernier état est disponible. | `trackings` | DDL de la vue dans `sqlite_master` |
| `LastUnavailableTracking` | Durée et estimation de retour pour le dernier état indisponible. | `trackings`, `products`, `products_average_durations` | DDL de la vue ; usages `shop/export.py` |
| `products_average_durations` | Moyennes de durée disponible/indisponible et indices par produit. | `products`, `trackings` | DDL de la vue ; usages `shop/export.py`, `shop_overview_api.py` |
| `products_stockPending_available` | Produits en alerte de restock dont le dernier état est disponible. | `listings`, `products`, `products_average_durations`, `LastAvailableTracking` | DDL de la vue ; `product/restock_alerts.py` |

## Relations

Les diagrammes Mermaid de cette étape sont :

- `docs/architecture/diagrams/donnees_core.mmd` : relations génériques
  déclarées ;
- `docs/architecture/diagrams/donnees_ebay.mmd` : comptes, catalogue,
  brouillons et publication eBay ;
- `docs/architecture/diagrams/donnees_monitoring.mmd` : monitoring fournisseur
  et relations implicites vers les mesures eBay.

Les arêtes annotées `[FK]` proviennent de `PRAGMA foreign_key_list`. Les
arêtes annotées `[implicit]` sont des rapprochements observés dans les noms
de colonnes et usages, sans contrainte SQLite.

Ces diagrammes sont volontairement partiels :

- `donnees_core.mmd` omet les référentiels sans relation dessinée, la
  facturation, les exports, les tables Supplier Monitor, les tables eBay et
  les cinq vues ;
- `donnees_ebay.mmd` omet notamment la taxonomie, la performance, les quotas,
  les réglages commerciaux, les routes/SKU, la synchronisation et plusieurs
  caches ;
- `donnees_monitoring.mmd` omet les statuts journaliers de collecte, les
  retries, les changements de champs, les offres comparables, les quotas et
  les vues de disponibilité.

La liste exhaustive reste celle des tableaux du présent document, et non les
diagrammes (`docs/architecture/diagrams/*.mmd`).

## Reproductibilité du DDL historique

La recherche de `CREATE TABLE` hors tests ne trouve aucun propriétaire de DDL
pour les 24 tables suivantes : `buyerCountries`, `catalogProduct`, `catalogs`,
`countries`, `country_tlds`, `exports`, `features`, `listingCounters`,
`platformCatalog`, `platformCsvColumns`, `platformParameters`, `platforms`,
`prices`, `providers`, `quantities`, `sellers`, `shopBillingSettings`,
`shopCatalog`, `shopCredentials`, `shopFeatures`, `shopParameters`, `shops`,
`timezones` et `trackings`.

Les 16 tables signalées initialement comme sourcées par un test en font
partie, mais le contrôle exhaustif de production en révèle huit autres. Les
tests créent des versions minimales de plusieurs de ces tables ; ils ne
constituent pas un bootstrap de production (`tests/test_*`, recherche du 21
octobre 2026). Les modules à initialisation locale reconstruisent les tables
récentes seulement. En l'état observé, une base vide ne peut donc pas être
reconstruite intégralement depuis une migration unique du dépôt ; la
sauvegarde de `data/database.db` est la source de restauration complète
(`scripts/maintenance/backup_project.py`, `scripts/maintenance/init_*.py`).

## Volumétrie au relevé

Comptage en lecture seule le 21 octobre 2026. La base est utilisée par le
service en parallèle : les tables de jobs/observations peuvent évoluer après
ce relevé.

| Table | Lignes | Table | Lignes | Table | Lignes |
|---|---:|---|---:|---|---:|
| `buyerCountries` | 6 | `catalogProduct` | 56 576 | `catalogs` | 13 |
| `countries` | 4 | `country_tlds` | 6 | `ebayAccountDeletionNotifications` | 102 000 |
| `ebayAccounts` | 2 | `ebayActivityEvents` | 43 632 | `ebayActivityProjectionState` | 2 |
| `ebayAnalyticsQuotaObservations` | 0 | `ebayAnalyticsQuotaState` | 1 | `ebayApiCutoverPilots` | 1 |
| `ebayAspectConceptAliases` | 7 | `ebayAspectResolutionEvents` | 21 942 | `ebayAssistedPublicationWorkflows` | 1 388 |
| `ebayAutomaticSyncSettings` | 2 | `ebayBrowseCategoryDiscoveries` | 129 | `ebayBulkJobEvents` | 4 636 |
| `ebayBulkJobItems` | 1 671 | `ebayBulkJobs` | 102 | `ebayCategoryMappings` | 0 |
| `ebayComparableOffers` | 0 | `ebayConfirmedListingAssociations` | 876 | `ebayConnectGrants` | 1 |
| `ebayDiscoveredListings` | 923 | `ebayDraftReviewEvents` | 1 447 | `ebayInitialScrapeRequests` | 11 |
| `ebayListingAdReportTasks` | 28 | `ebayListingAdministrativeChecks` | 593 | `ebayListingAdvertisingRates` | 915 |
| `ebayListingCompliance` | 914 | `ebayListingDailyTrafficRetries` | 0 | `ebayListingDraftReviewState` | 0 |
| `ebayListingDraftSources` | 1 263 | `ebayListingDraftSubmissions` | 0 | `ebayListingDrafts` | 1 444 |
| `ebayListingFieldChanges` | 4 759 | `ebayListingHistory` | 365 | `ebayListingImageCache` | 12 480 |
| `ebayListingMetricDays` | 244 258 | `ebayListingPerformanceRetries` | 39 | `ebayListingProtections` | 407 |
| `ebayListingRegenerations` | 117 | `ebayListingRoutes` | 2 087 | `ebayListingShopPricing` | 2 |
| `ebayListingShopSettings` | 2 | `ebayListingStartTimes` | 7 | `ebayListingSyncState` | 902 |
| `ebayListingTrafficDays` | 95 | `ebayListingTrafficObservationArchive` | 16 024 | `ebayListingVideoCache` | 243 |
| `ebayLlmRuns` | 3 027 | `ebayManualListingSyncJobs` | 53 | `ebayManualListings` | 0 |
| `ebayMarketplaceItemLocations` | 5 | `ebayMarketplaceProfitSettings` | 5 | `ebayMarketplaceStockSettings` | 5 |
| `ebayOAuthStates` | 2 | `ebayOrderLines` | 19 | `ebayOrderRefunds` | 0 |
| `ebayPendingOfferEvents` | 5 944 | `ebayPendingReviewOffers` | 1 188 | `ebayProductDraftAdvertisingRates` | 1 268 |
| `ebayProductDraftOwners` | 1 285 | `ebayProductDrafts` | 1 289 | `ebayReviewItems` | 4 |
| `ebaySellerItemDrafts` | 1 | `ebaySellerMarketplaceConfigs` | 4 | `ebayShopApiMigrations` | 1 |
| `ebayShopEnrollmentDiscovery` | 2 | `ebayShopIntegrationModes` | 2 | `ebayShopPreferences` | 2 |
| `ebayShopProfitSettings` | 1 | `ebayShopSellingLimits` | 2 | `ebaySkuIdentities` | 1 675 |
| `ebaySourceCaptures` | 1 535 | `ebaySyncRuns` | 353 | `ebayTaxonomyApiCalls` | 15 |
| `ebayTaxonomyAspectCaches` | 520 | `ebayTaxonomyCategories` | 7 199 | `ebayTaxonomyCategoryAspects` | 10 228 |
| `ebayTaxonomyCategoryMemory` | 1 650 | `ebayTaxonomyQueries` | 1 047 | `ebayTaxonomyQueryRejections` | 388 |
| `ebayTaxonomyTrees` | 4 | `exports` | 0 | `features` | 11 |
| `listingCounters` | 0 | `listings` | 2 088 | `platformCatalog` | 11 |
| `platformCsvColumns` | 8 | `platformParameters` | 2 | `platforms` | 18 |
| `prices` | 10 | `productScrapeRetries` | 7 | `products` | 40 610 |
| `providers` | 10 | `quantities` | 4 | `sellers` | 13 |
| `shopBillingSettings` | 1 | `shopCatalog` | 14 | `shopCredentials` | 3 |
| `shopEbayAccounts` | 2 | `shopFeatures` | 13 | `shopParameters` | 3 |
| `shops` | 14 | `supplierMonitorEvents` | 2 528 | `supplierMonitorJobs` | 193 381 |
| `supplierMonitorMaintenance` | 1 | `supplierMonitorObservations` | 196 057 | `supplierOfferChanges` | 41 987 |
| `timezones` | 4 | `trackings` | 593 082 | `webSessions` | 16 |
| `webUserShops` | 2 | `webUsers` | 1 |  |  |
