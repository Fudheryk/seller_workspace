from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, connect_database
from projects.seller_workspace.services.marketplaces.schema import initialize_marketplace_schema


def _decode(value: str | None, fallback):
    try:
        return json.loads(value) if value else fallback
    except (TypeError, json.JSONDecodeError):
        return fallback


def get_connection(
    shop_id: int,
    marketplace: str,
    environment: str,
    market_code: str,
    *,
    database: str | Path = DATABASE,
) -> dict | None:
    initialize_marketplace_schema(database)
    with connect_database(database) as conn:
        conn.row_factory = __import__("sqlite3").Row
        row = conn.execute(
            """SELECT * FROM marketplaceConnections
               WHERE shopId=? AND marketplace=? AND environment=? AND marketCode=?""",
            (int(shop_id), marketplace.upper(), environment.lower(), market_code.lower()),
        ).fetchone()
    if row is None:
        return None
    result = dict(row)
    result["config"] = _decode(result.pop("configJson"), {})
    return result


def save_connection(
    shop_id: int,
    *,
    marketplace: str,
    environment: str,
    market_code: str,
    currency: str,
    locale: str,
    legacy_site_id: int | None = None,
    read_enabled: bool = False,
    write_enabled: bool = False,
    live_writes_enabled: bool = False,
    config: dict | None = None,
    database: str | Path = DATABASE,
) -> dict:
    initialize_marketplace_schema(database)
    now = int(time.time())
    with connect_database(database) as conn:
        conn.execute(
            """
            INSERT INTO marketplaceConnections (
                shopId, marketplace, environment, marketCode, currency, locale,
                legacySiteId, readEnabled, writeEnabled, liveWritesEnabled,
                configJson, created, updated
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(shopId, marketplace, environment, marketCode) DO UPDATE SET
                currency=excluded.currency, locale=excluded.locale,
                legacySiteId=excluded.legacySiteId, readEnabled=excluded.readEnabled,
                writeEnabled=excluded.writeEnabled,
                liveWritesEnabled=excluded.liveWritesEnabled,
                configJson=excluded.configJson, updated=excluded.updated
            """,
            (
                int(shop_id), marketplace.upper(), environment.lower(), market_code.lower(),
                currency.upper(), locale, legacy_site_id, int(read_enabled), int(write_enabled),
                int(live_writes_enabled), json.dumps(config or {}, separators=(",", ":")), now, now,
            ),
        )
    return get_connection(
        shop_id, marketplace, environment, market_code, database=database
    ) or {}


def list_delivery_destinations(
    shop_id: int,
    marketplace: str,
    market_code: str,
    *,
    database: str | Path = DATABASE,
) -> list[dict]:
    initialize_marketplace_schema(database)
    with connect_database(database) as conn:
        conn.row_factory = __import__("sqlite3").Row
        rows = conn.execute(
            """SELECT destinationCode, label, countryCode, regionCode, postalCode, enabled
               FROM marketplaceDeliveryDestinations
               WHERE shopId=? AND marketplace=? AND marketCode=?
               ORDER BY destinationCode""",
            (int(shop_id), marketplace.upper(), market_code.lower()),
        ).fetchall()
    return [dict(row) for row in rows]


def upsert_catalog_match(
    shop_id: int,
    product_id: int,
    *,
    marketplace: str,
    market_code: str,
    status: str,
    source: str,
    checked_at: int,
    catalog_product_id: str | None = None,
    match_method: str | None = None,
    confidence: str | None = None,
    evidence: dict | None = None,
    database: str | Path = DATABASE,
) -> None:
    initialize_marketplace_schema(database)
    with connect_database(database) as conn:
        conn.execute(
            """
            INSERT INTO marketplaceCatalogMatches (
                shopId, productId, marketplace, marketCode, catalogProductId,
                status, matchMethod, confidence, evidenceJson, source, checkedAt
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(shopId, productId, marketplace, marketCode) DO UPDATE SET
                catalogProductId=excluded.catalogProductId, status=excluded.status,
                matchMethod=excluded.matchMethod, confidence=excluded.confidence,
                evidenceJson=excluded.evidenceJson, source=excluded.source,
                checkedAt=excluded.checkedAt, updated=strftime('%s', 'now')
            """,
            (
                int(shop_id), int(product_id), marketplace.upper(), market_code.lower(),
                catalog_product_id, status, match_method, confidence,
                json.dumps(evidence or {}, separators=(",", ":")), source, int(checked_at),
            ),
        )


def save_listing(
    *,
    shop_id: int,
    product_id: int,
    marketplace: str,
    market_code: str,
    environment: str,
    seller_sku: str,
    currency: str,
    catalog_product_id: str | None = None,
    remote_listing_id: str | None = None,
    item_price: str | None = None,
    shipping_price: str | None = None,
    available: bool | None = None,
    quantity: int | None = None,
    quantity_reliable: bool = False,
    publication_status: str = "unknown",
    profitability_status: str = "unknown",
    pricing: dict | None = None,
    remote_updated_at: int | None = None,
    last_synced_at: int | None = None,
    database: str | Path = DATABASE,
) -> int:
    if not quantity_reliable and quantity not in (None, 0):
        raise ValueError("unreliable availability cannot be stored as sellable quantity")
    initialize_marketplace_schema(database)
    with connect_database(database) as conn:
        conn.execute(
            """
            INSERT INTO marketplaceSellerListings (
                shopId, productId, marketplace, marketCode, environment, sellerSku,
                catalogProductId, remoteListingId, itemPrice, shippingPrice, currency,
                available, quantity, quantityReliable, publicationStatus,
                profitabilityStatus, pricingJson, remoteUpdatedAt, lastSyncedAt
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(shopId, marketplace, marketCode, environment, sellerSku) DO UPDATE SET
                productId=excluded.productId, catalogProductId=excluded.catalogProductId,
                remoteListingId=excluded.remoteListingId, itemPrice=excluded.itemPrice,
                shippingPrice=excluded.shippingPrice, currency=excluded.currency,
                available=excluded.available, quantity=excluded.quantity,
                quantityReliable=excluded.quantityReliable,
                publicationStatus=excluded.publicationStatus,
                profitabilityStatus=excluded.profitabilityStatus,
                pricingJson=excluded.pricingJson, remoteUpdatedAt=excluded.remoteUpdatedAt,
                lastSyncedAt=excluded.lastSyncedAt, updated=strftime('%s', 'now')
            """,
            (
                int(shop_id), int(product_id), marketplace.upper(), market_code.lower(),
                environment.lower(), seller_sku, catalog_product_id, remote_listing_id,
                item_price, shipping_price, currency.upper(),
                None if available is None else int(available), quantity, int(quantity_reliable),
                publication_status, profitability_status,
                json.dumps(pricing or {}, separators=(",", ":")), remote_updated_at,
                last_synced_at,
            ),
        )
        row = conn.execute(
            """SELECT id FROM marketplaceSellerListings
               WHERE shopId=? AND marketplace=? AND marketCode=?
                 AND environment=? AND sellerSku=?""",
            (int(shop_id), marketplace.upper(), market_code.lower(), environment.lower(), seller_sku),
        ).fetchone()
        return int(row[0])


def save_competition(
    listing_id: int,
    *,
    shop_id: int,
    marketplace: str,
    market_code: str,
    currency: str,
    position: str,
    evidence_state: str,
    observed_at: int,
    destination_code: str = "",
    own_item_price: str | None = None,
    own_shipping_price: str | None = None,
    own_total_price: str | None = None,
    lead_item_price: str | None = None,
    lead_shipping_price: str | None = None,
    lead_total_price: str | None = None,
    winning: bool | None = None,
    evidence: dict | None = None,
    database: str | Path = DATABASE,
) -> None:
    initialize_marketplace_schema(database)
    with connect_database(database) as conn:
        conn.execute(
            """
            INSERT INTO marketplaceCompetitiveObservations (
                shopId, listingId, marketplace, marketCode, destinationCode,
                ownItemPrice, ownShippingPrice, ownTotalPrice, leadItemPrice,
                leadShippingPrice, leadTotalPrice, currency, winning, position,
                evidenceState, evidenceJson, observedAt
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(listingId, destinationCode, observedAt) DO UPDATE SET
                ownItemPrice=excluded.ownItemPrice,
                ownShippingPrice=excluded.ownShippingPrice,
                ownTotalPrice=excluded.ownTotalPrice,
                leadItemPrice=excluded.leadItemPrice,
                leadShippingPrice=excluded.leadShippingPrice,
                leadTotalPrice=excluded.leadTotalPrice,
                winning=excluded.winning, position=excluded.position,
                evidenceState=excluded.evidenceState, evidenceJson=excluded.evidenceJson
            """,
            (
                int(shop_id), int(listing_id), marketplace.upper(), market_code.lower(),
                destination_code, own_item_price, own_shipping_price, own_total_price,
                lead_item_price, lead_shipping_price, lead_total_price, currency.upper(),
                None if winning is None else int(winning), position, evidence_state,
                json.dumps(evidence or {}, separators=(",", ":")), int(observed_at),
            ),
        )


def create_operation(
    *,
    shop_id: int,
    marketplace: str,
    market_code: str,
    environment: str,
    operation_type: str,
    lane: str,
    product_id: int | None = None,
    listing_id: int | None = None,
    seller_sku: str | None = None,
    idempotency_key: str | None = None,
    request_hash: str | None = None,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> str:
    initialize_marketplace_schema(database)
    timestamp = int(time.time()) if now is None else int(now)
    operation_id = uuid.uuid4().hex
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        if idempotency_key:
            existing = conn.execute(
                """SELECT id FROM marketplaceOperations
                   WHERE shopId=? AND marketplace=? AND marketCode=?
                     AND environment=? AND idempotencyKey=?""",
                (int(shop_id), marketplace.upper(), market_code.lower(), environment.lower(), idempotency_key),
            ).fetchone()
            if existing:
                return str(existing[0])
        conn.execute(
            """INSERT INTO marketplaceOperations (
                   id, shopId, productId, listingId, marketplace, marketCode,
                   environment, sellerSku, operationType, lane, status,
                   idempotencyKey, requestHash, created, updated
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?, ?, ?)""",
            (
                operation_id, int(shop_id), product_id, listing_id, marketplace.upper(),
                market_code.lower(), environment.lower(), seller_sku, operation_type,
                lane, idempotency_key, request_hash, timestamp, timestamp,
            ),
        )
        conn.execute(
            """INSERT INTO marketplaceOperationEvents
                   (operationId, eventType, toStatus, detailsJson, created)
               VALUES (?, 'created', 'queued', '{}', ?)""",
            (operation_id, timestamp),
        )
    return operation_id


def list_operations(
    shop_id: int,
    *,
    marketplace: str,
    limit: int = 30,
    database: str | Path = DATABASE,
) -> list[dict]:
    initialize_marketplace_schema(database)
    with connect_database(database) as conn:
        conn.row_factory = __import__("sqlite3").Row
        rows = conn.execute(
            """SELECT * FROM marketplaceOperations
               WHERE shopId=? AND marketplace=? ORDER BY created DESC LIMIT ?""",
            (int(shop_id), marketplace.upper(), max(1, min(int(limit), 100))),
        ).fetchall()
    return [dict(row) for row in rows]
