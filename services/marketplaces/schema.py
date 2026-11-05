from __future__ import annotations

from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, connect_database


MARKETPLACE_SCHEMA = """
CREATE TABLE IF NOT EXISTS marketplaceConnections (
    shopId INTEGER NOT NULL,
    marketplace TEXT NOT NULL,
    environment TEXT NOT NULL CHECK(environment IN ('test', 'live')),
    marketCode TEXT NOT NULL,
    currency TEXT NOT NULL,
    locale TEXT NOT NULL,
    legacySiteId INTEGER,
    readEnabled INTEGER NOT NULL DEFAULT 0 CHECK(readEnabled IN (0, 1)),
    writeEnabled INTEGER NOT NULL DEFAULT 0 CHECK(writeEnabled IN (0, 1)),
    liveWritesEnabled INTEGER NOT NULL DEFAULT 0 CHECK(liveWritesEnabled IN (0, 1)),
    configJson TEXT NOT NULL DEFAULT '{}',
    lastError TEXT,
    created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    PRIMARY KEY (shopId, marketplace, environment, marketCode),
    FOREIGN KEY (shopId) REFERENCES shops(id)
);

CREATE TABLE IF NOT EXISTS marketplaceDeliveryDestinations (
    shopId INTEGER NOT NULL,
    marketplace TEXT NOT NULL,
    marketCode TEXT NOT NULL,
    destinationCode TEXT NOT NULL,
    label TEXT NOT NULL,
    countryCode TEXT NOT NULL,
    regionCode TEXT,
    postalCode TEXT,
    enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0, 1)),
    created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    PRIMARY KEY (shopId, marketplace, marketCode, destinationCode),
    FOREIGN KEY (shopId) REFERENCES shops(id)
);

CREATE TABLE IF NOT EXISTS marketplaceCatalogMatches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shopId INTEGER NOT NULL,
    productId INTEGER NOT NULL,
    marketplace TEXT NOT NULL,
    marketCode TEXT NOT NULL,
    catalogProductId TEXT,
    status TEXT NOT NULL CHECK(status IN (
        'confirmed', 'ambiguous', 'not_found', 'error', 'unverified'
    )),
    matchMethod TEXT,
    confidence TEXT,
    evidenceJson TEXT NOT NULL DEFAULT '{}',
    source TEXT NOT NULL,
    checkedAt INTEGER NOT NULL,
    created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    UNIQUE (shopId, productId, marketplace, marketCode),
    FOREIGN KEY (shopId) REFERENCES shops(id),
    FOREIGN KEY (productId) REFERENCES products(id)
);
CREATE INDEX IF NOT EXISTS idx_marketplaceCatalogMatches_status
    ON marketplaceCatalogMatches(shopId, marketplace, marketCode, status, checkedAt DESC);

CREATE TABLE IF NOT EXISTS marketplaceSellerListings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shopId INTEGER NOT NULL,
    productId INTEGER NOT NULL,
    marketplace TEXT NOT NULL,
    marketCode TEXT NOT NULL,
    environment TEXT NOT NULL CHECK(environment IN ('test', 'live')),
    sellerSku TEXT NOT NULL,
    catalogProductId TEXT,
    remoteListingId TEXT,
    itemPrice TEXT,
    shippingPrice TEXT,
    currency TEXT NOT NULL,
    available INTEGER CHECK(available IS NULL OR available IN (0, 1)),
    quantity INTEGER CHECK(quantity IS NULL OR quantity >= 0),
    quantityReliable INTEGER NOT NULL DEFAULT 0 CHECK(quantityReliable IN (0, 1)),
    publicationStatus TEXT NOT NULL DEFAULT 'unknown',
    profitabilityStatus TEXT NOT NULL DEFAULT 'unknown',
    pricingJson TEXT NOT NULL DEFAULT '{}',
    lastErrorCode TEXT,
    lastErrorMessage TEXT,
    remoteUpdatedAt INTEGER,
    lastSyncedAt INTEGER,
    created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    UNIQUE (shopId, marketplace, marketCode, environment, sellerSku),
    FOREIGN KEY (shopId) REFERENCES shops(id),
    FOREIGN KEY (productId) REFERENCES products(id)
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_marketplaceSellerListings_remote
    ON marketplaceSellerListings(shopId, marketplace, marketCode, environment, remoteListingId)
    WHERE remoteListingId IS NOT NULL AND remoteListingId <> '';
CREATE INDEX IF NOT EXISTS idx_marketplaceSellerListings_product
    ON marketplaceSellerListings(shopId, productId, marketplace, marketCode);

CREATE TABLE IF NOT EXISTS marketplaceCompetitiveObservations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shopId INTEGER NOT NULL,
    listingId INTEGER NOT NULL,
    marketplace TEXT NOT NULL,
    marketCode TEXT NOT NULL,
    destinationCode TEXT NOT NULL DEFAULT '',
    ownItemPrice TEXT,
    ownShippingPrice TEXT,
    ownTotalPrice TEXT,
    leadItemPrice TEXT,
    leadShippingPrice TEXT,
    leadTotalPrice TEXT,
    currency TEXT NOT NULL,
    winning INTEGER CHECK(winning IS NULL OR winning IN (0, 1)),
    position TEXT NOT NULL CHECK(position IN ('winning', 'competitor_ahead', 'unknown')),
    evidenceState TEXT NOT NULL CHECK(evidenceState IN ('real', 'local', 'simulated', 'unavailable')),
    evidenceJson TEXT NOT NULL DEFAULT '{}',
    observedAt INTEGER NOT NULL,
    created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    UNIQUE (listingId, destinationCode, observedAt),
    FOREIGN KEY (shopId) REFERENCES shops(id),
    FOREIGN KEY (listingId) REFERENCES marketplaceSellerListings(id)
);
CREATE INDEX IF NOT EXISTS idx_marketplaceCompetition_latest
    ON marketplaceCompetitiveObservations(listingId, destinationCode, observedAt DESC);

CREATE TABLE IF NOT EXISTS marketplaceOperations (
    id TEXT PRIMARY KEY,
    shopId INTEGER NOT NULL,
    productId INTEGER,
    listingId INTEGER,
    marketplace TEXT NOT NULL,
    marketCode TEXT NOT NULL,
    environment TEXT NOT NULL CHECK(environment IN ('test', 'live')),
    sellerSku TEXT,
    operationType TEXT NOT NULL,
    lane TEXT NOT NULL CHECK(lane IN ('DISCOVERY', 'NEW_PRODUCT', 'EXISTING_PRODUCT', 'RETRY_REVIEW')),
    status TEXT NOT NULL CHECK(status IN (
        'queued', 'running', 'waiting_remote', 'retry_wait', 'needs_review',
        'succeeded', 'failed', 'uncertain', 'cancelled'
    )),
    attemptCount INTEGER NOT NULL DEFAULT 0,
    nextAttemptAt INTEGER,
    leaseOwner TEXT,
    leaseExpiresAt INTEGER,
    correlationId TEXT,
    remoteId TEXT,
    remoteQueueId TEXT,
    idempotencyKey TEXT,
    requestHash TEXT,
    lastErrorCode TEXT,
    lastErrorMessage TEXT,
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL,
    completedAt INTEGER,
    FOREIGN KEY (shopId) REFERENCES shops(id),
    FOREIGN KEY (productId) REFERENCES products(id),
    FOREIGN KEY (listingId) REFERENCES marketplaceSellerListings(id)
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_marketplaceOperations_idempotency
    ON marketplaceOperations(shopId, marketplace, marketCode, environment, idempotencyKey)
    WHERE idempotencyKey IS NOT NULL AND idempotencyKey <> '';
CREATE INDEX IF NOT EXISTS idx_marketplaceOperations_claim
    ON marketplaceOperations(marketplace, environment, status, nextAttemptAt, leaseExpiresAt, created);

CREATE TABLE IF NOT EXISTS marketplaceOperationEvents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    operationId TEXT NOT NULL,
    eventType TEXT NOT NULL,
    fromStatus TEXT,
    toStatus TEXT,
    attempt INTEGER,
    remoteRequestId TEXT,
    remoteQueueId TEXT,
    errorCode TEXT,
    message TEXT,
    detailsJson TEXT NOT NULL DEFAULT '{}',
    created INTEGER NOT NULL,
    FOREIGN KEY (operationId) REFERENCES marketplaceOperations(id)
);
CREATE INDEX IF NOT EXISTS idx_marketplaceOperationEvents_operation
    ON marketplaceOperationEvents(operationId, created, id);

CREATE TABLE IF NOT EXISTS marketplaceApiCalls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    operationId TEXT,
    shopId INTEGER NOT NULL,
    marketplace TEXT NOT NULL,
    marketCode TEXT NOT NULL,
    environment TEXT NOT NULL CHECK(environment IN ('test', 'live')),
    operation TEXT NOT NULL,
    method TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    skuCount INTEGER NOT NULL DEFAULT 0,
    skusJson TEXT NOT NULL DEFAULT '[]',
    payloadSummaryJson TEXT NOT NULL DEFAULT '{}',
    httpStatus INTEGER,
    durationMs INTEGER NOT NULL,
    attempt INTEGER NOT NULL DEFAULT 1,
    requestId TEXT,
    queueId TEXT,
    errorCodesJson TEXT NOT NULL DEFAULT '[]',
    errorMessage TEXT,
    created INTEGER NOT NULL,
    FOREIGN KEY (operationId) REFERENCES marketplaceOperations(id),
    FOREIGN KEY (shopId) REFERENCES shops(id)
);
CREATE INDEX IF NOT EXISTS idx_marketplaceApiCalls_lookup
    ON marketplaceApiCalls(shopId, marketplace, marketCode, created DESC);
"""


def initialize_marketplace_schema(database: str | Path = DATABASE) -> None:
    """Install additive marketplace tables in the main Seller Workspace database."""

    with connect_database(database) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.executescript(MARKETPLACE_SCHEMA)
        # Keep initialization additive for databases that first loaded an older
        # draft of this schema. No existing row or eBay table is rewritten.
        operation_columns = {
            str(row[1]) for row in conn.execute("PRAGMA table_info(marketplaceOperations)")
        }
        if "correlationId" not in operation_columns:
            conn.execute("ALTER TABLE marketplaceOperations ADD COLUMN correlationId TEXT")
