from __future__ import annotations

import json
import time
from pathlib import Path
from urllib.parse import urlparse

from projects.seller_workspace.core.database import DATABASE, connect_database, sqlite3
from projects.seller_workspace.services.ebay.source_currency import infer_source_currency
from projects.seller_workspace.services.ebay.listing.url_identity import canonical_source_identity

HISTORY_STATES = frozenset({"manual_ended", "restricted"})

_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayListingHistory (
    shopId INTEGER NOT NULL,
    ebayId TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('manual_ended', 'restricted')),
    reasonCode TEXT NOT NULL DEFAULT '',
    reasonText TEXT NOT NULL DEFAULT '',
    marketplaceId TEXT NOT NULL DEFAULT 'EBAY_UNKNOWN',
    title TEXT NOT NULL DEFAULT '',
    sku TEXT NOT NULL DEFAULT '',
    imageUrl TEXT NOT NULL DEFAULT '',
    currentPrice TEXT,
    currency TEXT NOT NULL DEFAULT '',
    productId INTEGER,
    sourceReference TEXT NOT NULL DEFAULT '',
    sourceType TEXT NOT NULL DEFAULT '',
    sourceId TEXT NOT NULL DEFAULT '',
    sourceTitle TEXT NOT NULL DEFAULT '',
    sourceUrl TEXT NOT NULL DEFAULT '',
    supplierPrice TEXT,
    supplierCurrency TEXT NOT NULL DEFAULT '',
    detailsJson TEXT NOT NULL DEFAULT '{}',
    occurredAt INTEGER NOT NULL,
    firstDetectedAt INTEGER,
    lastDetectedAt INTEGER,
    detectionCount INTEGER NOT NULL DEFAULT 1,
    updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    PRIMARY KEY(shopId, ebayId, state),
    FOREIGN KEY(shopId) REFERENCES shops(id)
);
CREATE INDEX IF NOT EXISTS idx_ebayListingHistory_shop_state_occurred
    ON ebayListingHistory(shopId, state, occurredAt DESC);
"""


def initialize_listing_history(database: str | Path = DATABASE) -> None:
    with connect_database(database) as conn:
        conn.executescript(_SCHEMA)
        columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(ebayListingHistory)")}
        for name, definition in (
            ("firstDetectedAt", "INTEGER"),
            ("lastDetectedAt", "INTEGER"),
            ("detectionCount", "INTEGER NOT NULL DEFAULT 1"),
            ("sourceType", "TEXT NOT NULL DEFAULT ''"),
            ("sourceId", "TEXT NOT NULL DEFAULT ''"),
        ):
            if name not in columns:
                conn.execute(f"ALTER TABLE ebayListingHistory ADD COLUMN {name} {definition}")
        conn.execute(
            """CREATE INDEX IF NOT EXISTS idx_ebayListingHistory_source_state_occurred
               ON ebayListingHistory(sourceType, sourceId, state, occurredAt DESC)"""
        )
        conn.execute(
            """UPDATE ebayListingHistory SET
                   firstDetectedAt=COALESCE(firstDetectedAt, occurredAt),
                   lastDetectedAt=COALESCE(lastDetectedAt, occurredAt),
                   detectionCount=COALESCE(detectionCount, 1)
               WHERE firstDetectedAt IS NULL OR lastDetectedAt IS NULL"""
        )
        for row_id, source_url, source_reference in conn.execute(
            """SELECT rowid, sourceUrl, sourceReference FROM ebayListingHistory
               WHERE sourceType='' OR sourceId=''"""
        ).fetchall():
            identity = canonical_source_identity(source_url=source_url)
            if identity is None and source_reference:
                identity = canonical_source_identity(
                    source_type="vevor", source_id=source_reference
                )
            if identity:
                conn.execute(
                    "UPDATE ebayListingHistory SET sourceType=?, sourceId=? WHERE rowid=?",
                    (identity[0], identity[1], int(row_id)),
                )


def archive_listing(
    shop_id: int,
    ebay_id: str,
    state: str,
    *,
    reason_code: str = "",
    reason_text: str = "",
    marketplace_id: str = "",
    fallback: dict | None = None,
    product_id: int | None = None,
    occurred_at: int | None = None,
    details: dict | None = None,
    database: str | Path = DATABASE,
) -> None:
    """Archive the human-readable listing/source snapshot before cleanup."""

    item_id = str(ebay_id).strip()
    if int(shop_id) <= 0 or not item_id.isdigit() or state not in HISTORY_STATES:
        raise ValueError("valid shop, eBay item and listing history state are required")
    initialize_listing_history(database)
    fallback = fallback if isinstance(fallback, dict) else {}
    with connect_database(database) as conn:
        tables = {str(row[0]) for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()}
        discovered = None
        if "ebayDiscoveredListings" in tables:
            columns = {str(row[1]) for row in conn.execute(
                "PRAGMA table_info(ebayDiscoveredListings)"
            ).fetchall()}
            selected = [
                name if name in columns else "NULL"
                for name in ("marketplaceId", "title", "sku", "imageUrl", "currentPrice", "currency", "productId")
            ]
            discovered = conn.execute(
                f"SELECT {', '.join(selected)} FROM ebayDiscoveredListings WHERE shopId=? AND ebayId=?",
                (int(shop_id), item_id),
            ).fetchone()
        if product_id is None and discovered and discovered[6] is not None:
            product_id = int(discovered[6])
        if product_id is None and "listings" in tables:
            linked = conn.execute(
                """SELECT productId FROM listings
                   WHERE shopId=? AND CAST(ebayId AS TEXT)=? LIMIT 1""",
                (int(shop_id), item_id),
            ).fetchone()
            product_id = int(linked[0]) if linked and linked[0] is not None else None
        source = None
        if product_id is not None and "products" in tables:
            try:
                source = conn.execute(
                    """SELECT product.reference, product.title, product.url, product.price,
                              COALESCE(provider.label, '')
                       FROM products product
                       LEFT JOIN providers provider ON provider.id=product.providerId
                       WHERE product.id=?""",
                    (int(product_id),),
                ).fetchone()
            except sqlite3.OperationalError:
                source = conn.execute(
                    "SELECT reference, title, url, price, '' FROM products WHERE id=?",
                    (int(product_id),),
                ).fetchone()

        source_url = str(source[2] or "") if source else ""
        source_reference = str(source[0] or "") if source else ""
        source_identity = canonical_source_identity(source_url=source_url)
        if source_identity is None and source_reference:
            source_identity = canonical_source_identity(
                source_type="vevor", source_id=source_reference
            )
        source_type, source_id = source_identity or ("", "")
        supplier_currency = infer_source_currency(source_url, "")
        resolved_marketplace = str(
            (discovered[0] if discovered else None)
            or marketplace_id
            or fallback.get("marketplaceId")
            or "EBAY_UNKNOWN"
        )
        if resolved_marketplace == "EBAY_UNKNOWN":
            resolved_marketplace = _marketplace_from_source_url(source_url)
        values = {
            "marketplace": resolved_marketplace,
            "title": str((discovered[1] if discovered else None) or fallback.get("title") or (source[1] if source else "") or ""),
            "sku": str((discovered[2] if discovered else None) or fallback.get("sku") or ""),
            "image": str((discovered[3] if discovered else None) or fallback.get("imageUrl") or ""),
            "price": (discovered[4] if discovered else None) or fallback.get("currentPrice"),
            "currency": str((discovered[5] if discovered else None) or fallback.get("currency") or ""),
        }
        conn.execute(
            """INSERT INTO ebayListingHistory (
                   shopId, ebayId, state, reasonCode, reasonText, marketplaceId,
                   title, sku, imageUrl, currentPrice, currency, productId,
                   sourceReference, sourceType, sourceId, sourceTitle, sourceUrl, supplierPrice,
                   supplierCurrency, detailsJson, occurredAt, firstDetectedAt,
                   lastDetectedAt, detectionCount
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
               ON CONFLICT(shopId, ebayId, state) DO UPDATE SET
                   reasonCode=excluded.reasonCode, reasonText=excluded.reasonText,
                   marketplaceId=CASE WHEN excluded.marketplaceId='EBAY_UNKNOWN'
                       THEN ebayListingHistory.marketplaceId ELSE excluded.marketplaceId END,
                   title=COALESCE(NULLIF(excluded.title, ''), ebayListingHistory.title),
                   sku=COALESCE(NULLIF(excluded.sku, ''), ebayListingHistory.sku),
                   imageUrl=COALESCE(NULLIF(excluded.imageUrl, ''), ebayListingHistory.imageUrl),
                   currentPrice=COALESCE(excluded.currentPrice, ebayListingHistory.currentPrice),
                   currency=COALESCE(NULLIF(excluded.currency, ''), ebayListingHistory.currency),
                   productId=COALESCE(excluded.productId, ebayListingHistory.productId),
                   sourceReference=COALESCE(NULLIF(excluded.sourceReference, ''), ebayListingHistory.sourceReference),
                   sourceType=COALESCE(NULLIF(excluded.sourceType, ''), ebayListingHistory.sourceType),
                   sourceId=COALESCE(NULLIF(excluded.sourceId, ''), ebayListingHistory.sourceId),
                   sourceTitle=COALESCE(NULLIF(excluded.sourceTitle, ''), ebayListingHistory.sourceTitle),
                   sourceUrl=COALESCE(NULLIF(excluded.sourceUrl, ''), ebayListingHistory.sourceUrl),
                   supplierPrice=COALESCE(excluded.supplierPrice, ebayListingHistory.supplierPrice),
                   supplierCurrency=COALESCE(NULLIF(excluded.supplierCurrency, ''), ebayListingHistory.supplierCurrency),
                   detailsJson=excluded.detailsJson,
                   occurredAt=ebayListingHistory.occurredAt,
                   firstDetectedAt=COALESCE(ebayListingHistory.firstDetectedAt, ebayListingHistory.occurredAt, excluded.firstDetectedAt),
                   lastDetectedAt=MAX(COALESCE(ebayListingHistory.lastDetectedAt, ebayListingHistory.occurredAt), excluded.lastDetectedAt),
                   detectionCount=ebayListingHistory.detectionCount + 1,
                   updated=strftime('%s', 'now')""",
            (
                int(shop_id), item_id, state, str(reason_code or ""), str(reason_text or ""),
                values["marketplace"], values["title"], values["sku"], values["image"],
                str(values["price"]) if values["price"] is not None else None,
                values["currency"], product_id,
                source_reference, source_type, source_id,
                str(source[1] or "") if source else "",
                source_url,
                str(source[3]) if source and source[3] is not None else None,
                supplier_currency,
                json.dumps(details or {}, ensure_ascii=False, sort_keys=True),
                int(occurred_at or time.time()),
                int(occurred_at or time.time()),
                int(occurred_at or time.time()),
            ),
        )


def backfill_listing_history(shop_id: int, *, database: str | Path = DATABASE) -> None:
    """Recover past manual endings and restrictions from retained audit data."""

    initialize_listing_history(database)
    with connect_database(database) as conn:
        manual_rows = conn.execute(
            """SELECT event.subjectId, event.marketplaceId, event.afterJson,
                      event.detailsJson, event.created
               FROM ebayActivityEvents event
               LEFT JOIN ebayListingHistory history
                 ON history.shopId=event.shopId AND history.ebayId=event.subjectId
                AND history.state='manual_ended'
               WHERE event.shopId=? AND event.action='listing_ended_by_seller'
                 AND history.ebayId IS NULL""",
            (int(shop_id),),
        ).fetchall()
        restriction_rows = conn.execute(
            """SELECT protection.ebayId, protection.detailsJson, protection.blockedAt
               FROM ebayListingProtections protection
               LEFT JOIN ebayListingHistory history
                 ON history.shopId=protection.shopId AND history.ebayId=protection.ebayId
                AND history.state='restricted'
               WHERE protection.shopId=? AND protection.reason='ebay_policy_violation'
                 AND history.ebayId IS NULL""",
            (int(shop_id),),
        ).fetchall()
    for ebay_id, marketplace, after_json, details_json, created in manual_rows:
        after = _json_object(after_json)
        details = _json_object(details_json)
        product_ids = ((details.get("cleanup") or {}).get("productIds") or [])
        archive_listing(
            shop_id, str(ebay_id), "manual_ended",
            reason_code=str(after.get("endingReason") or ""),
            reason_text=_manual_reason_label(after.get("endingReason")),
            marketplace_id=str(marketplace or ""),
            product_id=int(product_ids[0]) if product_ids else None,
            occurred_at=int(created), details=details, database=database,
        )
    for ebay_id, details_json, blocked_at in restriction_rows:
        details = _json_object(details_json)
        archive_listing(
            shop_id, str(ebay_id), "restricted",
            reason_code=str(details.get("policyId") or ""),
            reason_text=str(details.get("policyText") or "Restriction eBay"),
            marketplace_id=str(details.get("marketplaceId") or ""),
            fallback=details, occurred_at=int(blocked_at), details=details,
            database=database,
        )
    with connect_database(database) as conn:
        unknown_rows = conn.execute(
            """SELECT ebayId, state, sourceUrl FROM ebayListingHistory
               WHERE shopId=? AND marketplaceId='EBAY_UNKNOWN' AND sourceUrl<>''""",
            (int(shop_id),),
        ).fetchall()
        for ebay_id, state, source_url in unknown_rows:
            inferred = _marketplace_from_source_url(source_url)
            if inferred != "EBAY_UNKNOWN":
                conn.execute(
                    """UPDATE ebayListingHistory SET marketplaceId=?, updated=strftime('%s', 'now')
                       WHERE shopId=? AND ebayId=? AND state=?""",
                    (inferred, int(shop_id), str(ebay_id), str(state)),
                )


def list_listing_history(
    shop_id: int,
    state: str,
    *,
    marketplace_id: str = "",
    supplier_host: str = "",
    search: str = "",
    limit: int = 50,
    offset: int = 0,
    database: str | Path = DATABASE,
) -> tuple[list[dict], int]:
    if state not in HISTORY_STATES or limit < 1 or limit > 200 or offset < 0:
        raise ValueError("invalid listing history query")
    backfill_listing_history(shop_id, database=database)
    if state == "restricted":
        clauses = [
            "shopId=?",
            "(state='restricted' OR (state='manual_ended' AND reasonCode='RequireCompliance'))",
        ]
        params: list[object] = [int(shop_id)]
    else:
        clauses = ["shopId=?", "state=?"]
        params = [int(shop_id), state]
    if marketplace_id:
        clauses.append("marketplaceId=?")
        params.append(marketplace_id)
    if supplier_host:
        clauses.append("LOWER(sourceUrl) LIKE ?")
        params.append(f"%://%{supplier_host.lower()}%")
    if search.strip():
        clauses.append("(title LIKE ? OR sku LIKE ? OR ebayId LIKE ? OR sourceReference LIKE ?)")
        term = f"%{search.strip()}%"
        params.extend((term, term, term, term))
    where = " WHERE " + " AND ".join(clauses)
    with connect_database(database) as conn:
        total = int(conn.execute("SELECT COUNT(*) FROM ebayListingHistory" + where, params).fetchone()[0])
        rows = conn.execute(
            """SELECT ebayId, marketplaceId, title, sku, imageUrl, currentPrice,
                      currency, productId, sourceReference, sourceTitle, sourceUrl,
                      supplierPrice, supplierCurrency, reasonCode, reasonText,
                      occurredAt, state, detailsJson
               FROM ebayListingHistory""" + where +
            " ORDER BY occurredAt DESC, ebayId DESC LIMIT ? OFFSET ?",
            (*params, limit, offset),
        ).fetchall()
    values = []
    for row in rows:
        host = (urlparse(str(row[10] or "")).hostname or "").lower()
        values.append({
            "shopId": int(shop_id), "ebayId": str(row[0]),
            "marketplaceId": str(row[1]),
            "title": str(row[2] or f"eBay item {row[0]}"), "sku": str(row[3]),
            "imageUrl": str(row[4]), "currentPrice": row[5], "currency": str(row[6]),
            "productId": int(row[7]) if row[7] is not None else None,
            "remoteState": "ended", "linkStatus": "linked" if row[7] is not None else "untracked",
            "source": ({"productId": int(row[7]), "reference": str(row[8]),
                        "title": str(row[9]), "sourceUrl": str(row[10]),
                        "price": row[11], "providerLabel": host}
                       if row[7] is not None or row[10] else None),
            "sourceCost": ({"value": row[11], "currency": str(row[12])} if row[11] is not None else None),
            "history": {"state": str(row[16]), "reasonCode": str(row[13]),
                        "reasonText": str(row[14]), "occurredAt": int(row[15]),
                        "details": _json_object(row[17])},
            "updatesBlocked": True,
            "monitoringState": "blocked",
            "protection": ({"reason": "ebay_policy_violation", "details": {"policyId": str(row[13]), "policyText": str(row[14])}}
                           if str(row[16]) == "restricted" else None),
        })
    return values, total


def _json_object(value: object) -> dict:
    try:
        decoded = json.loads(str(value or "{}"))
    except (TypeError, json.JSONDecodeError):
        return {}
    return decoded if isinstance(decoded, dict) else {}


def _manual_reason_label(value: object) -> str:
    return {
        "NotAvailable": "Items are no longer available",
        "Ineffective": "Ineffective product (many impressions, no views)",
        "LowVisibility": "Ineffective product (few impressions, no views)",
        "LowAvailability": "Low availability (frequently unavailable)",
        "SupplierMonitoringUnsupported": "Supplier monitoring is not supported for this source",
        "CostTooHigh": "Cost too high",
        "RequireCompliance": "Require compliance",
        "OtherListingError": "Duplicate or listing error",
        "Incorrect": "Incorrect price or information",
        "LostOrBroken": "Items are lost or broken",
    }.get(str(value or ""), str(value or "Manual end"))


def _marketplace_from_source_url(value: object) -> str:
    host = (urlparse(str(value or "")).hostname or "").lower()
    if host == "vevor.com" or host.endswith(".vevor.com"):
        return "EBAY_US"
    for suffix, marketplace in (
        ("vevor.fr", "EBAY_FR"), ("amazon.fr", "EBAY_FR"),
        ("vevor.de", "EBAY_DE"), ("amazon.de", "EBAY_DE"),
        ("vevor.co.uk", "EBAY_GB"), ("amazon.co.uk", "EBAY_GB"),
    ):
        if host == suffix or host.endswith(f".{suffix}"):
            return marketplace
    return "EBAY_UNKNOWN"
