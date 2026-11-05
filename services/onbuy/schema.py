from __future__ import annotations

from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, connect_database
from projects.seller_workspace.services.marketplaces.schema import initialize_marketplace_schema


ONBUY_SCHEMA = """
CREATE TABLE IF NOT EXISTS onbuyListingImports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shopId INTEGER NOT NULL,
    environment TEXT NOT NULL CHECK(environment IN ('test', 'live')),
    marketCode TEXT NOT NULL,
    sellerSku TEXT NOT NULL,
    opc TEXT,
    remoteListingId TEXT,
    name TEXT NOT NULL DEFAULT '',
    itemPrice TEXT,
    currency TEXT NOT NULL,
    remoteStock INTEGER,
    productUrl TEXT,
    deliveryTemplateId TEXT,
    handlingTime INTEGER,
    productId INTEGER,
    resolutionStatus TEXT NOT NULL DEFAULT 'unmatched'
        CHECK(resolutionStatus IN ('unmatched', 'matched', 'ambiguous', 'ignored')),
    evidenceJson TEXT NOT NULL DEFAULT '{}',
    remoteUpdatedAt TEXT,
    importedAt INTEGER NOT NULL,
    created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    UNIQUE (shopId, environment, marketCode, sellerSku),
    FOREIGN KEY (shopId) REFERENCES shops(id),
    FOREIGN KEY (productId) REFERENCES products(id)
);
CREATE INDEX IF NOT EXISTS idx_onbuyListingImports_resolution
    ON onbuyListingImports(shopId, environment, marketCode, resolutionStatus, importedAt DESC);

CREATE TABLE IF NOT EXISTS onbuyQueueStates (
    queueId TEXT PRIMARY KEY,
    operationId TEXT NOT NULL,
    shopId INTEGER NOT NULL,
    environment TEXT NOT NULL CHECK(environment IN ('test', 'live')),
    remoteStatus TEXT NOT NULL DEFAULT 'pending',
    permittedWriteLevelsJson TEXT NOT NULL DEFAULT '{}',
    resultJson TEXT NOT NULL DEFAULT '{}',
    lastCheckedAt INTEGER,
    terminalAt INTEGER,
    created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    FOREIGN KEY (operationId) REFERENCES marketplaceOperations(id),
    FOREIGN KEY (shopId) REFERENCES shops(id)
);
"""


def initialize_onbuy_schema(database: str | Path = DATABASE) -> None:
    initialize_marketplace_schema(database)
    with connect_database(database) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.executescript(ONBUY_SCHEMA)

