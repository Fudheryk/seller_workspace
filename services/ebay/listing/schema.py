from projects.seller_workspace.core.database import connect_database
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.listing.models import ListingContractError

MIGRATION_NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")

SELLER_MARKETPLACE_CONFIG_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebaySellerMarketplaceConfigs (
    ebayAccountId INTEGER NOT NULL,
    marketplaceId TEXT NOT NULL,
    paymentPolicyId TEXT NOT NULL,
    fulfillmentPolicyId TEXT NOT NULL,
    returnPolicyId TEXT NOT NULL,
    fallbackReturnPolicyId TEXT NOT NULL DEFAULT '',
    inventoryLocationKey TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0, 1)),
    created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    PRIMARY KEY (ebayAccountId, marketplaceId),
    FOREIGN KEY (ebayAccountId) REFERENCES ebayAccounts(id)
);
"""

MARKETPLACE_ITEM_LOCATION_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayMarketplaceItemLocations (
    ebayAccountId INTEGER NOT NULL,
    marketplaceId TEXT NOT NULL,
    merchantLocationKey TEXT NOT NULL,
    name TEXT NOT NULL,
    addressLine1 TEXT NOT NULL,
    addressLine2 TEXT,
    city TEXT NOT NULL,
    stateOrProvince TEXT,
    postalCode TEXT NOT NULL,
    country TEXT NOT NULL,
    lastSyncedAt INTEGER,
    lastError TEXT,
    created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    PRIMARY KEY (ebayAccountId, marketplaceId),
    UNIQUE (ebayAccountId, merchantLocationKey),
    FOREIGN KEY (ebayAccountId) REFERENCES ebayAccounts(id)
);
"""

LISTING_COMPLIANCE_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayListingCompliance (
    shopId INTEGER NOT NULL,
    ebayId TEXT NOT NULL,
    marketplaceId TEXT NOT NULL,
    warrantyDuration INTEGER,
    warrantyUnit TEXT CHECK(warrantyUnit IN ('MONTH', 'YEAR')),
    warrantySource TEXT NOT NULL DEFAULT 'none'
        CHECK(warrantySource IN ('none', 'manual', 'vevor')),
    warrantyAspectName TEXT,
    warrantyEbayValue TEXT,
    locationAppliedAt INTEGER,
    warrantyAppliedAt INTEGER,
    complianceAppliedAt INTEGER,
    lastError TEXT,
    created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    PRIMARY KEY (shopId, ebayId)
);
CREATE INDEX IF NOT EXISTS idx_ebayListingCompliance_marketplace
    ON ebayListingCompliance(shopId, marketplaceId);
"""

DRAFT_REVIEW_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayListingDrafts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shopId INTEGER NOT NULL,
    marketplaceId TEXT NOT NULL,
    sourceId TEXT NOT NULL,
    targetEbayId TEXT,
    proposedSnapshotJson TEXT NOT NULL,
    currentSnapshotJson TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'NEEDS_REVIEW'
        CHECK(status IN ('NEEDS_REVIEW', 'NEEDS_REVALIDATION',
                         'VALIDATED_DRAFT', 'REJECTED')),
    reviewCount INTEGER NOT NULL DEFAULT 0,
    created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    FOREIGN KEY (shopId) REFERENCES shops(id)
);

CREATE INDEX IF NOT EXISTS idx_ebayListingDrafts_shop_status
    ON ebayListingDrafts(shopId, status);
CREATE INDEX IF NOT EXISTS idx_ebayListingDrafts_target_ebay
    ON ebayListingDrafts(shopId, targetEbayId);

CREATE TABLE IF NOT EXISTS ebayDraftReviewEvents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    listingDraftId INTEGER NOT NULL,
    sequence INTEGER NOT NULL,
    reviewer TEXT NOT NULL,
    decision TEXT NOT NULL CHECK(decision IN ('ACCEPT', 'CORRECT', 'REJECT')),
    resultingStatus TEXT NOT NULL
        CHECK(resultingStatus IN ('VALIDATED_DRAFT', 'NEEDS_REVALIDATION', 'REJECTED')),
    proposedSnapshotJson TEXT NOT NULL,
    finalSnapshotJson TEXT,
    correctionsJson TEXT NOT NULL,
    comment TEXT,
    created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    FOREIGN KEY (listingDraftId) REFERENCES ebayListingDrafts(id),
    UNIQUE (listingDraftId, sequence)
);

CREATE TABLE IF NOT EXISTS ebayListingDraftReviewState (
    listingDraftId INTEGER PRIMARY KEY,
    lastError TEXT,
    lastErrorCode TEXT,
    lastErrorDetailsJson TEXT NOT NULL DEFAULT '{}',
    updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    FOREIGN KEY (listingDraftId) REFERENCES ebayListingDrafts(id)
);
"""

TAXONOMY_CACHE_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayTaxonomyTrees (
    marketplaceId TEXT PRIMARY KEY,
    categoryTreeId TEXT NOT NULL,
    categoryTreeVersion TEXT NOT NULL,
    checkedAt INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS ebayTaxonomyCategories (
    marketplaceId TEXT NOT NULL,
    categoryId TEXT NOT NULL,
    categoryTreeVersion TEXT NOT NULL,
    parentCategoryId TEXT,
    name TEXT NOT NULL,
    pathJson TEXT NOT NULL,
    level INTEGER NOT NULL,
    leaf INTEGER NOT NULL CHECK(leaf IN (0, 1)),
    confirmed INTEGER NOT NULL CHECK(confirmed IN (0, 1)),
    cachedAt INTEGER NOT NULL,
    PRIMARY KEY (marketplaceId, categoryId, categoryTreeVersion)
);

CREATE TABLE IF NOT EXISTS ebayTaxonomyQueries (
    marketplaceId TEXT NOT NULL,
    normalizedQuery TEXT NOT NULL,
    categoryTreeVersion TEXT NOT NULL,
    categoryIdsJson TEXT NOT NULL,
    resultCount INTEGER NOT NULL,
    fetchedAt INTEGER NOT NULL,
    PRIMARY KEY (marketplaceId, normalizedQuery, categoryTreeVersion)
);

CREATE TABLE IF NOT EXISTS ebayTaxonomyApiCalls (
    marketplaceId TEXT NOT NULL,
    operation TEXT NOT NULL,
    callCount INTEGER NOT NULL DEFAULT 0,
    lastCalledAt INTEGER NOT NULL,
    PRIMARY KEY (marketplaceId, operation)
);

CREATE TABLE IF NOT EXISTS ebayCategoryMappings (
    sourceType TEXT NOT NULL,
    sourceProductType TEXT NOT NULL,
    marketplaceId TEXT NOT NULL,
    categoryId TEXT NOT NULL,
    categoryTreeVersion TEXT NOT NULL,
    validatedCount INTEGER NOT NULL DEFAULT 1 CHECK(validatedCount > 0),
    lastValidatedAt INTEGER NOT NULL,
    PRIMARY KEY (sourceType, sourceProductType, marketplaceId)
);

CREATE INDEX IF NOT EXISTS idx_ebayCategoryMappings_category
    ON ebayCategoryMappings(marketplaceId, categoryTreeVersion, categoryId);

CREATE TABLE IF NOT EXISTS ebayTaxonomyAspectCaches (
    marketplaceId TEXT NOT NULL,
    categoryId TEXT NOT NULL,
    categoryTreeVersion TEXT NOT NULL,
    cachedAt INTEGER NOT NULL,
    PRIMARY KEY (marketplaceId, categoryId, categoryTreeVersion)
);

CREATE TABLE IF NOT EXISTS ebayTaxonomyCategoryAspects (
    marketplaceId TEXT NOT NULL,
    categoryId TEXT NOT NULL,
    categoryTreeVersion TEXT NOT NULL,
    name TEXT NOT NULL,
    required INTEGER NOT NULL CHECK(required IN (0, 1)),
    usage TEXT NOT NULL,
    dataType TEXT NOT NULL,
    mode TEXT NOT NULL,
    cardinality TEXT NOT NULL,
    maxLength INTEGER NOT NULL DEFAULT 65 CHECK(maxLength > 0),
    allowedValuesJson TEXT NOT NULL,
    variationSpecific INTEGER NOT NULL CHECK(variationSpecific IN (0, 1)),
    cachedAt INTEGER NOT NULL,
    PRIMARY KEY (marketplaceId, categoryId, categoryTreeVersion, name)
);
"""

SHOP_PUBLICATION_SETTINGS_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayListingShopSettings (
    shopId INTEGER PRIMARY KEY,
    integrationValidated INTEGER NOT NULL DEFAULT 0 CHECK(integrationValidated IN (0, 1)),
    publicationEnabled INTEGER NOT NULL DEFAULT 0 CHECK(publicationEnabled IN (0, 1)),
    automaticPublicationEnabled INTEGER NOT NULL DEFAULT 0
        CHECK(automaticPublicationEnabled IN (0, 1)),
    integrationValidatedAt INTEGER,
    created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    CHECK(publicationEnabled = 0 OR integrationValidated = 1),
    CHECK(automaticPublicationEnabled = 0 OR
          (integrationValidated = 1 AND publicationEnabled = 1)),
    FOREIGN KEY (shopId) REFERENCES shops(id)
);
"""

SHOP_PRICING_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayListingShopPricing (
    shopId INTEGER PRIMARY KEY,
    defaultMargin TEXT NOT NULL,
    currencyCode TEXT NOT NULL,
    defaultPricingMode TEXT NOT NULL DEFAULT 'percent',
    defaultAmount TEXT,
    syncedAt INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    FOREIGN KEY (shopId) REFERENCES shops(id)
);
"""

SOURCE_CAPTURE_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebaySourceCaptures (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sourceType TEXT NOT NULL,
    sourceId TEXT NOT NULL,
    sourceUrl TEXT,
    rawPayloadJson TEXT NOT NULL,
    capturedAt INTEGER NOT NULL DEFAULT (strftime('%s', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_ebaySourceCaptures_source
    ON ebaySourceCaptures(sourceType, sourceId, capturedAt);

CREATE TABLE IF NOT EXISTS ebayProductDrafts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sourceCaptureId INTEGER NOT NULL,
    canonicalPayloadJson TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'CANONICALIZED'
        CHECK(status IN ('PREPARING', 'CANONICALIZED', 'FAILED')),
    created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    FOREIGN KEY (sourceCaptureId) REFERENCES ebaySourceCaptures(id)
);

CREATE INDEX IF NOT EXISTS idx_ebayProductDrafts_capture
    ON ebayProductDrafts(sourceCaptureId);
"""

SOURCE_CAPTURE_OWNERSHIP_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayProductDraftOwners (
    productDraftId INTEGER PRIMARY KEY,
    shopId INTEGER NOT NULL,
    created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    FOREIGN KEY (productDraftId) REFERENCES ebayProductDrafts(id),
    FOREIGN KEY (shopId) REFERENCES shops(id)
);

CREATE INDEX IF NOT EXISTS idx_ebayProductDraftOwners_shop
    ON ebayProductDraftOwners(shopId, productDraftId);
"""

LISTING_PIPELINE_AUDIT_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayListingDraftSources (
    listingDraftId INTEGER PRIMARY KEY,
    productDraftId INTEGER NOT NULL,
    created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    FOREIGN KEY (listingDraftId) REFERENCES ebayListingDrafts(id),
    FOREIGN KEY (productDraftId) REFERENCES ebayProductDrafts(id)
);
CREATE INDEX IF NOT EXISTS idx_ebayListingDraftSources_product
    ON ebayListingDraftSources(productDraftId, listingDraftId);

CREATE TABLE IF NOT EXISTS ebayLlmRuns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    productDraftId INTEGER NOT NULL,
    listingDraftId INTEGER,
    step TEXT NOT NULL CHECK(step IN ('CATEGORY', 'FIELDS')),
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    mode TEXT NOT NULL CHECK(mode IN ('mock', 'api')),
    requestHash TEXT NOT NULL,
    responseJson TEXT NOT NULL,
    responseId TEXT,
    inputTokens INTEGER,
    outputTokens INTEGER,
    status TEXT NOT NULL DEFAULT 'VALIDATED' CHECK(status IN ('VALIDATED', 'REJECTED')),
    created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    FOREIGN KEY (productDraftId) REFERENCES ebayProductDrafts(id),
    FOREIGN KEY (listingDraftId) REFERENCES ebayListingDrafts(id)
);

CREATE INDEX IF NOT EXISTS idx_ebayLlmRuns_product_step
    ON ebayLlmRuns(productDraftId, step, created);
"""

IMAGE_CACHE_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayListingImageCache (
    ebayAccountId INTEGER NOT NULL,
    sourceSha256 TEXT NOT NULL,
    sourceUrl TEXT NOT NULL,
    imageId TEXT NOT NULL,
    ebayUrl TEXT NOT NULL,
    expirationDate TEXT NOT NULL,
    expiresAt INTEGER NOT NULL,
    created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    PRIMARY KEY (ebayAccountId, sourceSha256),
    FOREIGN KEY (ebayAccountId) REFERENCES ebayAccounts(id)
);

CREATE INDEX IF NOT EXISTS idx_ebayListingImageCache_expiration
    ON ebayListingImageCache(expiresAt);
"""

VIDEO_CACHE_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayListingVideoCache (
    ebayAccountId INTEGER NOT NULL,
    sourceSha256 TEXT NOT NULL,
    sourceUrl TEXT NOT NULL,
    videoId TEXT NOT NULL,
    status TEXT NOT NULL,
    expirationDate TEXT NOT NULL DEFAULT '',
    expiresAt INTEGER NOT NULL,
    created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    PRIMARY KEY (ebayAccountId, sourceSha256),
    FOREIGN KEY (ebayAccountId) REFERENCES ebayAccounts(id)
);

CREATE INDEX IF NOT EXISTS idx_ebayListingVideoCache_expiration
    ON ebayListingVideoCache(expiresAt);
"""

EBAY_DRAFT_SUBMISSION_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayListingDraftSubmissions (
    listingDraftId INTEGER PRIMARY KEY,
    ebayAccountId INTEGER NOT NULL,
    marketplaceId TEXT NOT NULL,
    sku TEXT NOT NULL,
    offerId TEXT,
    status TEXT NOT NULL DEFAULT 'PREPARED'
        CHECK(status IN ('PREPARED', 'INVENTORY_ITEM_CREATED', 'OFFER_CREATED')),
    inventoryPayloadJson TEXT NOT NULL,
    offerPayloadJson TEXT NOT NULL,
    inventoryPayloadHash TEXT NOT NULL,
    offerPayloadHash TEXT NOT NULL,
    lastError TEXT,
    created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    FOREIGN KEY (listingDraftId) REFERENCES ebayListingDrafts(id),
    FOREIGN KEY (ebayAccountId) REFERENCES ebayAccounts(id),
    UNIQUE (ebayAccountId, marketplaceId, sku)
);

CREATE INDEX IF NOT EXISTS idx_ebayListingDraftSubmissions_offer
    ON ebayListingDraftSubmissions(ebayAccountId, offerId);
"""

EBAY_ITEM_DRAFT_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebaySellerItemDrafts (
    listingDraftId INTEGER PRIMARY KEY,
    ebayAccountId INTEGER NOT NULL,
    marketplaceId TEXT NOT NULL,
    itemDraftId TEXT UNIQUE,
    sellFlowUrl TEXT,
    sellFlowNativeUri TEXT,
    status TEXT NOT NULL DEFAULT 'PREPARED' CHECK(status IN ('PREPARED', 'CREATED')),
    payloadJson TEXT NOT NULL,
    payloadHash TEXT NOT NULL,
    sourcePrice TEXT NOT NULL,
    sourceCurrency TEXT NOT NULL,
    defaultMargin TEXT NOT NULL,
    sellingPrice TEXT NOT NULL,
    sellingCurrency TEXT NOT NULL,
    lastError TEXT,
    created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    FOREIGN KEY (listingDraftId) REFERENCES ebayListingDrafts(id),
    FOREIGN KEY (ebayAccountId) REFERENCES ebayAccounts(id)
);

CREATE INDEX IF NOT EXISTS idx_ebaySellerItemDrafts_account
    ON ebaySellerItemDrafts(ebayAccountId, marketplaceId, status);
"""

EBAY_PENDING_OFFER_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayPendingReviewOffers (
    listingDraftId INTEGER PRIMARY KEY,
    ebayAccountId INTEGER NOT NULL,
    marketplaceId TEXT NOT NULL,
    sku TEXT NOT NULL,
    offerId TEXT UNIQUE,
    listingId TEXT UNIQUE,
    status TEXT NOT NULL DEFAULT 'PREPARED'
        CHECK(status IN ('PREPARED', 'INVENTORY_ITEM_CREATED', 'OFFER_CREATED',
                         'PUBLISHING', 'PENDING_REVIEW', 'ACTIVATING',
                         'PUBLISHED_LIVE', 'REJECTING', 'REJECTED')),
    inventoryPayloadJson TEXT NOT NULL,
    offerPayloadJson TEXT NOT NULL,
    inventoryPayloadHash TEXT NOT NULL,
    offerPayloadHash TEXT NOT NULL,
    liveQuantity INTEGER CHECK(liveQuantity IS NULL OR liveQuantity > 0),
    lastError TEXT,
    created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    publishedAt INTEGER,
    activatedAt INTEGER,
    rejectedAt INTEGER,
    FOREIGN KEY (listingDraftId) REFERENCES ebayListingDrafts(id),
    FOREIGN KEY (ebayAccountId) REFERENCES ebayAccounts(id),
    UNIQUE (ebayAccountId, marketplaceId, sku)
);

CREATE INDEX IF NOT EXISTS idx_ebayPendingReviewOffers_offer
    ON ebayPendingReviewOffers(ebayAccountId, offerId);

CREATE TABLE IF NOT EXISTS ebayPendingOfferEvents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    listingDraftId INTEGER NOT NULL,
    eventType TEXT NOT NULL,
    fromStatus TEXT,
    toStatus TEXT NOT NULL,
    detailsJson TEXT NOT NULL DEFAULT '{}',
    created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    FOREIGN KEY (listingDraftId) REFERENCES ebayPendingReviewOffers(listingDraftId)
);

CREATE INDEX IF NOT EXISTS idx_ebayPendingOfferEvents_draft
    ON ebayPendingOfferEvents(listingDraftId, created, id);
"""

ASSISTED_PUBLICATION_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayAssistedPublicationWorkflows (
    listingDraftId INTEGER PRIMARY KEY,
    status TEXT NOT NULL
        CHECK(status IN ('VALIDATING', 'ESTIMATING_FEES', 'AWAITING_CONFIRMATION',
                         'UPLOADING_MEDIA', 'CREATING_OFFER', 'PUBLISHING',
                         'LINKING_PRODUCT', 'REFRESHING_SHEETS', 'COMPLETED', 'FAILED')),
    feeEstimateJson TEXT,
    offerId TEXT,
    listingId TEXT,
    productId INTEGER,
    lastError TEXT,
    created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    FOREIGN KEY (listingDraftId) REFERENCES ebayListingDrafts(id)
);

CREATE INDEX IF NOT EXISTS idx_ebayAssistedPublicationWorkflows_status
    ON ebayAssistedPublicationWorkflows(status, updated);

-- A published stock-zero listing must never be picked up by automatic stock
-- activation. The access feature makes the status available to every active shop.
INSERT INTO quantities (label, featureId)
SELECT 'Validation req.', 4
WHERE NOT EXISTS (SELECT 1 FROM quantities WHERE label = 'Validation req.');
"""


@dataclass(frozen=True)
class SchemaChangeResult:
    migration_name: str
    backup_path: Path | None


def backup_sqlite_database(database: str | Path, backup_dir: str | Path) -> Path | None:
    """Create a consistent SQLite backup, or return None for a new database."""

    source_path = Path(database)
    if not source_path.exists():
        return None
    destination_dir = Path(backup_dir)
    destination_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    destination = destination_dir / f"{source_path.name}.{timestamp}.backup"
    with sqlite3.connect(source_path) as source, sqlite3.connect(destination) as target:
        source.backup(target)
    return destination


def apply_listing_schema_change(
    migration_name: str,
    sql: str,
    *,
    database: str | Path = DATABASE,
    backup_dir: str | Path = "projects/seller_workspace/runtime/backups/ebay-listing-schema",
) -> SchemaChangeResult:
    """Back up SQLite, then apply one idempotent listing-engine schema change."""

    if not MIGRATION_NAME_PATTERN.fullmatch(migration_name):
        raise ListingContractError("migration_name must use lowercase letters, digits, '_' or '-'")
    if not sql.strip():
        raise ListingContractError("schema SQL must not be empty")
    database_path = Path(database)
    database_path.parent.mkdir(parents=True, exist_ok=True)
    backup_path = backup_sqlite_database(database_path, backup_dir)
    with connect_database(database_path) as conn:
        conn.executescript(sql)
    return SchemaChangeResult(migration_name=migration_name, backup_path=backup_path)


def initialize_seller_marketplace_config_schema(
    *,
    database: str | Path = DATABASE,
    backup_dir: str | Path = "projects/seller_workspace/runtime/backups/ebay-listing-schema",
) -> SchemaChangeResult:
    """Install the seller/marketplace configuration table after a SQLite backup."""

    return apply_listing_schema_change(
        "001-seller-marketplace-config",
        SELLER_MARKETPLACE_CONFIG_SCHEMA,
        database=database,
        backup_dir=backup_dir,
    )


def initialize_marketplace_item_location_schema(
    *,
    database: str | Path = DATABASE,
    backup_dir: str | Path = "projects/seller_workspace/runtime/backups/ebay-listing-schema",
) -> SchemaChangeResult:
    """Install item-origin addresses stored per seller account and marketplace."""

    database_path = Path(database)
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with connect_database(database_path) as conn:
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' "
            "AND name='ebayMarketplaceItemLocations'"
        ).fetchone()
    if exists:
        return SchemaChangeResult("020-marketplace-item-location", None)
    return apply_listing_schema_change(
        "020-marketplace-item-location",
        MARKETPLACE_ITEM_LOCATION_SCHEMA,
        database=database_path,
        backup_dir=backup_dir,
    )


def initialize_listing_compliance_schema(
    *, database: str | Path = DATABASE
) -> None:
    """Create per-item compliance and manufacturer-warranty state."""

    database_path = Path(database)
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with connect_database(database_path) as conn:
        conn.executescript(LISTING_COMPLIANCE_SCHEMA)


def initialize_draft_review_schema(
    *,
    database: str | Path = DATABASE,
    backup_dir: str | Path = "projects/seller_workspace/runtime/backups/ebay-listing-schema",
) -> SchemaChangeResult:
    """Install draft/review tables after creating a consistent SQLite backup."""

    return apply_listing_schema_change(
        "002-draft-review-events",
        DRAFT_REVIEW_SCHEMA,
        database=database,
        backup_dir=backup_dir,
    )


def initialize_taxonomy_cache_schema(
    *,
    database: str | Path = DATABASE,
    backup_dir: str | Path = "projects/seller_workspace/runtime/backups/ebay-listing-schema",
) -> SchemaChangeResult:
    """Install the minimal Taxonomy cache after a consistent SQLite backup."""

    return apply_listing_schema_change(
        "004-taxonomy-lazy-cache",
        TAXONOMY_CACHE_SCHEMA,
        database=database,
        backup_dir=backup_dir,
    )


def initialize_taxonomy_aspect_max_length_schema(
    *,
    database: str | Path = DATABASE,
    backup_dir: str | Path = "projects/seller_workspace/runtime/backups/ebay-listing-schema",
) -> SchemaChangeResult:
    """Persist Taxonomy aspect length limits and invalidate only stale aspect metadata."""

    database_path = Path(database)
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with connect_database(database_path) as conn:
        columns = {
            str(row[1])
            for row in conn.execute("PRAGMA table_info(ebayTaxonomyCategoryAspects)").fetchall()
        }
    if not columns:
        return apply_listing_schema_change(
            "016-taxonomy-aspect-max-length",
            TAXONOMY_CACHE_SCHEMA,
            database=database_path,
            backup_dir=backup_dir,
        )
    if "maxLength" in columns:
        return SchemaChangeResult("016-taxonomy-aspect-max-length", None)

    backup_path = backup_sqlite_database(database_path, backup_dir)
    with connect_database(database_path) as conn:
        conn.execute(
            "ALTER TABLE ebayTaxonomyCategoryAspects "
            "ADD COLUMN maxLength INTEGER NOT NULL DEFAULT 65 CHECK(maxLength > 0)"
        )
        # These rows are a derived seven-day cache. Refetching only a selected
        # category is the sole reliable way to distinguish old rows from an
        # eBay aspect whose aspectMaxLength is legitimately absent.
        conn.execute("DELETE FROM ebayTaxonomyCategoryAspects")
        conn.execute("DELETE FROM ebayTaxonomyAspectCaches")
    return SchemaChangeResult("016-taxonomy-aspect-max-length", backup_path)


def initialize_shop_publication_settings_schema(
    *,
    database: str | Path = DATABASE,
    backup_dir: str | Path = "projects/seller_workspace/runtime/backups/ebay-listing-schema",
) -> SchemaChangeResult:
    """Install shop publication switches after a consistent SQLite backup."""

    return apply_listing_schema_change(
        "006-shop-publication-settings",
        SHOP_PUBLICATION_SETTINGS_SCHEMA,
        database=database,
        backup_dir=backup_dir,
    )


def initialize_shop_pricing_schema(
    *,
    database: str | Path = DATABASE,
    backup_dir: str | Path = "projects/seller_workspace/runtime/backups/ebay-listing-schema",
) -> SchemaChangeResult:
    """Install GSheet-sourced listing pricing per shop after a backup."""

    return apply_listing_schema_change(
        "012-shop-listing-pricing",
        SHOP_PRICING_SCHEMA,
        database=database,
        backup_dir=backup_dir,
    )


def initialize_source_capture_schema(
    *,
    database: str | Path = DATABASE,
    backup_dir: str | Path = "projects/seller_workspace/runtime/backups/ebay-listing-schema",
) -> SchemaChangeResult:
    """Install immutable source captures and their canonical product drafts."""

    return apply_listing_schema_change(
        "007-source-captures",
        SOURCE_CAPTURE_SCHEMA,
        database=database,
        backup_dir=backup_dir,
    )


def initialize_source_capture_ownership_schema(
    *,
    database: str | Path = DATABASE,
    backup_dir: str | Path = "projects/seller_workspace/runtime/backups/ebay-listing-schema",
) -> SchemaChangeResult:
    """Install authenticated shop ownership for browser-captured drafts."""

    return apply_listing_schema_change(
        "011-source-capture-ownership",
        SOURCE_CAPTURE_OWNERSHIP_SCHEMA,
        database=database,
        backup_dir=backup_dir,
    )


def initialize_listing_pipeline_audit_schema(
    *,
    database: str | Path = DATABASE,
    backup_dir: str | Path = "projects/seller_workspace/runtime/backups/ebay-listing-schema",
) -> SchemaChangeResult:
    """Install lineage audit and migrate one product to multiple generations."""

    database_path = Path(database)
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with connect_database(database_path) as conn:
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ebayListingDraftSources'"
        ).fetchone()
    if not exists:
        return apply_listing_schema_change(
            "008-listing-pipeline-audit",
            LISTING_PIPELINE_AUDIT_SCHEMA,
            database=database_path,
            backup_dir=backup_dir,
        )
    with connect_database(database_path) as conn:
        product_unique = False
        for index_row in conn.execute("PRAGMA index_list(ebayListingDraftSources)"):
            if not int(index_row[2]):
                continue
            columns = [
                str(row[2])
                for row in conn.execute(f"PRAGMA index_info('{index_row[1]}')")
            ]
            if columns == ["productDraftId"]:
                product_unique = True
                break
    if not product_unique:
        with connect_database(database_path) as conn:
            conn.executescript(LISTING_PIPELINE_AUDIT_SCHEMA)
        return SchemaChangeResult("021-listing-lineage-generations", None)

    backup_path = backup_sqlite_database(database_path, backup_dir)
    with connect_database(database_path) as conn:
        # Legacy compatibility views may still reference tables removed by a
        # previous storage migration. SQLite otherwise refuses an unrelated
        # DROP/RENAME while reparsing that already-invalid view.
        conn.execute("PRAGMA legacy_alter_table = ON")
        conn.executescript(
            """
            BEGIN IMMEDIATE;
            CREATE TABLE ebayListingDraftSources_new (
                listingDraftId INTEGER PRIMARY KEY,
                productDraftId INTEGER NOT NULL,
                created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
                FOREIGN KEY (listingDraftId) REFERENCES ebayListingDrafts(id),
                FOREIGN KEY (productDraftId) REFERENCES ebayProductDrafts(id)
            );
            INSERT INTO ebayListingDraftSources_new (listingDraftId, productDraftId, created)
            SELECT listingDraftId, productDraftId, created FROM ebayListingDraftSources;
            DROP TABLE ebayListingDraftSources;
            ALTER TABLE ebayListingDraftSources_new RENAME TO ebayListingDraftSources;
            CREATE INDEX idx_ebayListingDraftSources_product
                ON ebayListingDraftSources(productDraftId, listingDraftId);
            COMMIT;
            """
        )
    return SchemaChangeResult("021-listing-lineage-generations", backup_path)


def initialize_image_cache_schema(
    *,
    database: str | Path = DATABASE,
    backup_dir: str | Path = "projects/seller_workspace/runtime/backups/ebay-listing-schema",
) -> SchemaChangeResult:
    """Install the per-seller eBay Media image cache after a backup."""

    return apply_listing_schema_change(
        "009-listing-image-cache",
        IMAGE_CACHE_SCHEMA,
        database=database,
        backup_dir=backup_dir,
    )


def initialize_video_cache_schema(
    *,
    database: str | Path = DATABASE,
    backup_dir: str | Path = "projects/seller_workspace/runtime/backups/ebay-listing-schema",
) -> SchemaChangeResult:
    """Install the per-seller eBay Media video cache after a backup."""

    return apply_listing_schema_change(
        "016-listing-video-cache",
        VIDEO_CACHE_SCHEMA,
        database=database,
        backup_dir=backup_dir,
    )


def initialize_ebay_draft_submission_schema(
    *,
    database: str | Path = DATABASE,
    backup_dir: str | Path = "projects/seller_workspace/runtime/backups/ebay-listing-schema",
) -> SchemaChangeResult:
    """Install resumable Inventory Item/unpublished Offer tracking."""

    return apply_listing_schema_change(
        "010-ebay-draft-submissions",
        EBAY_DRAFT_SUBMISSION_SCHEMA,
        database=database,
        backup_dir=backup_dir,
    )


def initialize_ebay_pending_offer_schema(
    *,
    database: str | Path = DATABASE,
    backup_dir: str | Path = "projects/seller_workspace/runtime/backups/ebay-listing-schema",
) -> SchemaChangeResult:
    """Install the out-of-stock review-offer state and immutable audit log."""

    return apply_listing_schema_change(
        "014-pending-review-offers",
        EBAY_PENDING_OFFER_SCHEMA,
        database=database,
        backup_dir=backup_dir,
    )


def initialize_assisted_publication_schema(
    *,
    database: str | Path = DATABASE,
    backup_dir: str | Path = "projects/seller_workspace/runtime/backups/ebay-listing-schema",
) -> SchemaChangeResult:
    """Install extension publication progress and the review-required stock mode."""

    return apply_listing_schema_change(
        "015-assisted-publication-workflow",
        ASSISTED_PUBLICATION_SCHEMA,
        database=database,
        backup_dir=backup_dir,
    )


def initialize_ebay_item_draft_schema(
    *,
    database: str | Path = DATABASE,
    backup_dir: str | Path = "projects/seller_workspace/runtime/backups/ebay-listing-schema",
) -> SchemaChangeResult:
    """Install createItemDraft audit and response tracking."""

    return apply_listing_schema_change(
        "013-ebay-seller-item-drafts",
        EBAY_ITEM_DRAFT_SCHEMA,
        database=database,
        backup_dir=backup_dir,
    )


def initialize_listing_regeneration_schema(
    *,
    database: str | Path = DATABASE,
    backup_dir: str | Path = "projects/seller_workspace/runtime/backups/ebay-listing-schema",
) -> SchemaChangeResult:
    """Allow listing drafts to target an existing eBay item for regeneration."""

    database_path = Path(database)
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with connect_database(database_path) as conn:
        columns = {
            str(row[1])
            for row in conn.execute("PRAGMA table_info(ebayListingDrafts)").fetchall()
        }
    if not columns:
        return apply_listing_schema_change(
            "018-listing-regeneration-target",
            DRAFT_REVIEW_SCHEMA,
            database=database_path,
            backup_dir=backup_dir,
        )
    if "targetEbayId" in columns:
        return SchemaChangeResult("018-listing-regeneration-target", None)
    backup_path = backup_sqlite_database(database_path, backup_dir)
    with connect_database(database_path) as conn:
        conn.execute("ALTER TABLE ebayListingDrafts ADD COLUMN targetEbayId TEXT")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_ebayListingDrafts_target_ebay "
            "ON ebayListingDrafts(shopId, targetEbayId)"
        )
    return SchemaChangeResult("018-listing-regeneration-target", backup_path)


LISTING_REGENERATION_LOG_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayListingRegenerations (
    shopId INTEGER NOT NULL,
    ebayId TEXT NOT NULL,
    regeneratedAt INTEGER NOT NULL,
    PRIMARY KEY (shopId, ebayId)
);
CREATE INDEX IF NOT EXISTS idx_ebayListingRegenerations_age
    ON ebayListingRegenerations(shopId, regeneratedAt);
"""


def initialize_listing_regeneration_log_schema(
    *,
    database: str | Path = DATABASE,
    backup_dir: str | Path = "projects/seller_workspace/runtime/backups/ebay-listing-schema",
) -> SchemaChangeResult:
    """Remember when a live listing was last regenerated, for oldest-first bulk."""

    database_path = Path(database)
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with connect_database(database_path) as conn:
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'ebayListingRegenerations'"
        ).fetchone()
    if exists:
        return SchemaChangeResult("019-listing-regeneration-log", None)
    return apply_listing_schema_change(
        "019-listing-regeneration-log",
        LISTING_REGENERATION_LOG_SCHEMA,
        database=database,
        backup_dir=backup_dir,
    )
