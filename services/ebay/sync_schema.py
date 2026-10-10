from pathlib import Path

from projects.seller_workspace.core.database import DATABASE
from projects.seller_workspace.services.ebay.listing.schema import SchemaChangeResult, apply_listing_schema_change


EBAY_AUTOMATIC_SYNC_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayAutomaticSyncSettings (
    shopId INTEGER PRIMARY KEY,
    automaticPriceUpdateEnabled INTEGER NOT NULL DEFAULT 0
        CHECK(automaticPriceUpdateEnabled IN (0, 1)),
    intervalSeconds INTEGER NOT NULL DEFAULT 43200 CHECK(intervalSeconds >= 3600),
    nextDueAt INTEGER,
    lastStartedAt INTEGER,
    lastCompletedAt INTEGER,
    lastStatus TEXT NOT NULL DEFAULT 'never'
        CHECK(lastStatus IN ('never', 'running', 'success', 'failed')),
    lastError TEXT,
    created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    FOREIGN KEY (shopId) REFERENCES shops(id)
);

CREATE INDEX IF NOT EXISTS idx_ebayAutomaticSyncSettings_due
    ON ebayAutomaticSyncSettings(automaticPriceUpdateEnabled, nextDueAt);

CREATE TABLE IF NOT EXISTS productScrapeRetries (
    productId INTEGER PRIMARY KEY,
    provider TEXT NOT NULL,
    reason TEXT NOT NULL,
    attemptIndex INTEGER NOT NULL DEFAULT 0 CHECK(attemptIndex BETWEEN 0 AND 4),
    nextRetryAt INTEGER,
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending', 'exhausted')),
    firstCaptchaAt INTEGER NOT NULL,
    lastCaptchaAt INTEGER NOT NULL,
    created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    FOREIGN KEY (productId) REFERENCES products(id)
);

CREATE INDEX IF NOT EXISTS idx_productScrapeRetries_due
    ON productScrapeRetries(status, nextRetryAt);

CREATE TABLE IF NOT EXISTS ebayListingSyncState (
    shopId INTEGER NOT NULL,
    ebayId TEXT NOT NULL,
    quantity INTEGER NOT NULL,
    price TEXT NOT NULL,
    lastSyncedAt INTEGER NOT NULL,
    created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    PRIMARY KEY (shopId, ebayId),
    FOREIGN KEY (shopId) REFERENCES shops(id)
);
"""


def initialize_ebay_automatic_sync_schema(
    *,
    database: str | Path = DATABASE,
    backup_dir: str | Path = "projects/seller_workspace/runtime/backups/ebay-automatic-sync-schema",
) -> SchemaChangeResult:
    """Install automatic shop synchronization and durable CAPTCHA retry state."""

    return apply_listing_schema_change(
        "007-ebay-automatic-sync",
        EBAY_AUTOMATIC_SYNC_SCHEMA,
        database=database,
        backup_dir=backup_dir,
    )
