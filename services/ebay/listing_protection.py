from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

import json
from dataclasses import dataclass
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.client import EbayConfigurationError
from projects.seller_workspace.services.ebay.discovered_listings import (
    DiscoveredListingObservation,
    upsert_discovered_listing,
)

REMOTE_ENDED = "remote_ended_or_missing"
POLICY_VIOLATION = "ebay_policy_violation"
OPERATOR_HOLD = "operator_hold"
PROTECTION_REASONS = {REMOTE_ENDED, POLICY_VIOLATION, OPERATOR_HOLD}


@dataclass(frozen=True)
class EbayListingProtection:
    shop_id: int
    ebay_id: str
    reason: str
    source: str
    details: dict
    blocked_at: int

    def to_dict(self) -> dict:
        return {
            "shopId": self.shop_id,
            "ebayId": self.ebay_id,
            "reason": self.reason,
            "source": self.source,
            "details": self.details,
            "blockedAt": self.blocked_at,
            "updatesBlocked": True,
        }


def initialize_listing_protection_table(database: str | Path = DATABASE) -> None:
    with connect_database(database) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ebayListingProtections (
                shopId INTEGER NOT NULL,
                ebayId TEXT NOT NULL,
                reason TEXT NOT NULL CHECK(reason IN (
                    'remote_ended_or_missing', 'ebay_policy_violation', 'operator_hold'
                )),
                source TEXT NOT NULL,
                detailsJson TEXT,
                blockedAt INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
                updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
                PRIMARY KEY(shopId, ebayId),
                FOREIGN KEY(shopId) REFERENCES shops(id)
            )
            """
        )


def protect_listing(
    shop_id: int,
    ebay_id: str,
    reason: str,
    *,
    source: str,
    details: dict | None = None,
    database: str | Path = DATABASE,
) -> EbayListingProtection:
    normalized_id = str(ebay_id).strip()
    if shop_id <= 0 or not normalized_id.isdigit():
        raise ValueError("shop_id and numeric ebay_id are required")
    if reason not in PROTECTION_REASONS:
        raise ValueError("unsupported eBay listing protection reason")
    initialize_listing_protection_table(database)
    with connect_database(database) as conn:
        conn.execute(
            """
            INSERT INTO ebayListingProtections (
                shopId, ebayId, reason, source, detailsJson
            ) VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(shopId, ebayId) DO UPDATE SET
                reason=CASE
                    WHEN ebayListingProtections.reason='ebay_policy_violation'
                        THEN ebayListingProtections.reason
                    ELSE excluded.reason
                END,
                source=CASE
                    WHEN ebayListingProtections.reason='ebay_policy_violation'
                        THEN ebayListingProtections.source
                    ELSE excluded.source
                END,
                detailsJson=CASE
                    WHEN ebayListingProtections.reason='ebay_policy_violation'
                        THEN ebayListingProtections.detailsJson
                    ELSE excluded.detailsJson
                END,
                updated=strftime('%s', 'now')
            """,
            (
                shop_id,
                normalized_id,
                reason,
                str(source).strip() or "system",
                json.dumps(details or {}, ensure_ascii=False, sort_keys=True),
            ),
        )
    protection = get_listing_protection(shop_id, normalized_id, database=database)
    if protection is None:  # pragma: no cover
        raise RuntimeError("eBay listing protection was not persisted")
    return protection


def get_listing_protection(
    shop_id: int,
    ebay_id: str,
    *,
    database: str | Path = DATABASE,
) -> EbayListingProtection | None:
    initialize_listing_protection_table(database)
    with connect_database(database) as conn:
        row = conn.execute(
            """
            SELECT shopId, ebayId, reason, source, detailsJson, blockedAt
            FROM ebayListingProtections WHERE shopId=? AND ebayId=?
            """,
            (shop_id, str(ebay_id)),
        ).fetchone()
    if row is None:
        return None
    try:
        details = json.loads(row[4]) if row[4] else {}
    except json.JSONDecodeError:
        details = {}
    return EbayListingProtection(
        int(row[0]), str(row[1]), str(row[2]), str(row[3]), details, int(row[5])
    )


def get_listing_protections(
    shop_id: int,
    ebay_ids,
    *,
    database: str | Path = DATABASE,
) -> dict[str, EbayListingProtection]:
    values = sorted({str(value).strip() for value in ebay_ids if str(value).strip()})
    if not values:
        return {}
    initialize_listing_protection_table(database)
    placeholders = ",".join("?" for _ in values)
    with connect_database(database) as conn:
        rows = conn.execute(
            f"""
            SELECT shopId, ebayId, reason, source, detailsJson, blockedAt
            FROM ebayListingProtections
            WHERE shopId=? AND ebayId IN ({placeholders})
            """,
            (shop_id, *values),
        ).fetchall()
    result = {}
    for row in rows:
        try:
            details = json.loads(row[4]) if row[4] else {}
        except json.JSONDecodeError:
            details = {}
        result[str(row[1])] = EbayListingProtection(
            int(row[0]), str(row[1]), str(row[2]), str(row[3]), details, int(row[5])
        )
    return result


_SHOP_PLATFORM_MARKETPLACES = {
    "ebay.com": "EBAY_US",
    "ebay.com.au": "EBAY_AU",
    "ebay.co.uk": "EBAY_GB",
    "ebay.de": "EBAY_DE",
    "ebay.fr": "EBAY_FR",
}


def shop_platform_marketplace_id(shop_id: int, database: str | Path) -> str:
    try:
        with connect_database(database) as conn:
            row = conn.execute(
                """
                SELECT platform.domain
                FROM shops shop
                JOIN platforms platform ON platform.id = shop.platformId
                WHERE shop.id = ?
                """,
                (int(shop_id),),
            ).fetchone()
    except sqlite3.OperationalError:
        return "EBAY_UNKNOWN"
    domain = str(row[0] or "").strip().lower() if row else ""
    return _SHOP_PLATFORM_MARKETPLACES.get(domain, "EBAY_UNKNOWN")


def ensure_protected_listings_are_discoverable(
    shop_id: int,
    *,
    database: str | Path = DATABASE,
) -> int:
    """Surface policy-isolated Item IDs in Issues even if they were never active locally."""

    initialize_listing_protection_table(database)
    fallback_marketplace = shop_platform_marketplace_id(shop_id, database)
    try:
        with connect_database(database) as conn:
            rows = conn.execute(
                """
                SELECT protection.ebayId, protection.detailsJson
                FROM ebayListingProtections protection
                LEFT JOIN ebayDiscoveredListings discovered
                  ON discovered.shopId = protection.shopId
                 AND discovered.ebayId = protection.ebayId
                WHERE protection.shopId = ?
                  AND protection.reason = ?
                  AND discovered.ebayId IS NULL
                """,
                (int(shop_id), POLICY_VIOLATION),
            ).fetchall()
    except sqlite3.OperationalError:
        return 0
    created = 0
    for ebay_id, details_json in rows:
        try:
            details = json.loads(details_json) if details_json else {}
        except json.JSONDecodeError:
            details = {}
        if not isinstance(details, dict):
            details = {}
        marketplace = str(details.get("marketplaceId") or fallback_marketplace or "EBAY_UNKNOWN")
        if marketplace not in {"EBAY_AU", "EBAY_FR", "EBAY_DE", "EBAY_GB", "EBAY_US"}:
            marketplace = fallback_marketplace if fallback_marketplace != "EBAY_UNKNOWN" else "EBAY_UNKNOWN"
        upsert_discovered_listing(
            DiscoveredListingObservation(
                shop_id=int(shop_id),
                marketplace_id=marketplace,
                ebay_id=str(ebay_id),
                channel="api",
                title=str(details.get("title") or ""),
                sku=str(details.get("sku") or ""),
                image_url=str(details.get("imageUrl") or ""),
                remote_state="ended",
                raw=details,
            ),
            database=database,
        )
        created += 1
    return created


def isolate_missing_listings_after_discovery(
    shop_id: int,
    *,
    database: str | Path = DATABASE,
) -> int:
    """Block historical listings absent from the latest successful API discovery.

    This conservative state includes seller-ended and eBay-removed listings. It
    deliberately does not guess a policy violation without an explicit eBay reason.
    """

    initialize_listing_protection_table(database)
    with connect_database(database) as conn:
        try:
            discovery = conn.execute(
                """
                SELECT lastCompletedAt FROM ebayShopEnrollmentDiscovery
                WHERE shopId=? AND status='success' AND lastCompletedAt IS NOT NULL
                """,
                (shop_id,),
            ).fetchone()
        except sqlite3.OperationalError:
            return 0
        if discovery is None:
            return 0
        completed_at = int(discovery[0])
        listing_columns = {
            str(row[1]) for row in conn.execute("PRAGMA table_info(listings)").fetchall()
        }
        listing_updated = "COALESCE(listing.updated, 0)" if "updated" in listing_columns else "0"
        rows = conn.execute(
            f"""
            SELECT DISTINCT CAST(listing.ebayId AS TEXT)
            FROM listings listing
            LEFT JOIN ebayDiscoveredListings discovered
              ON discovered.shopId=listing.shopId
             AND discovered.ebayId=CAST(listing.ebayId AS TEXT)
            WHERE listing.shopId=?
              AND listing.ebayId IS NOT NULL
              AND TRIM(CAST(listing.ebayId AS TEXT)) <> ''
              AND CAST(listing.ebayId AS TEXT) NOT GLOB '*[^0-9]*'
              AND {listing_updated} <= ?
              AND (discovered.ebayId IS NULL OR discovered.remoteState <> 'active')
            """,
            (shop_id, completed_at),
        ).fetchall()
    isolated = 0
    for (ebay_id,) in rows:
        if get_listing_protection(shop_id, str(ebay_id), database=database) is not None:
            continue
        protect_listing(
            shop_id,
            str(ebay_id),
            REMOTE_ENDED,
            source="enrollment_discovery",
            details={"lastSuccessfulDiscoveryAt": completed_at},
            database=database,
        )
        isolated += 1
    return isolated


def assert_listings_writable(
    shop_id: int,
    ebay_ids,
    *,
    database: str | Path = DATABASE,
) -> None:
    blocked = get_blocked_listing_ids(shop_id, ebay_ids, database=database)
    if blocked:
        raise EbayConfigurationError(
            "eBay updates are blocked for isolated listing(s): " + ", ".join(blocked)
        )


def get_blocked_listing_ids(
    shop_id: int,
    ebay_ids,
    *,
    database: str | Path = DATABASE,
) -> list[str]:
    """Return protected, ended, conflicting or undiscovered Item IDs.

    The read-only helper lets scheduled synchronization skip unsafe rows while
    direct write entry points retain the strict all-or-nothing assertion.
    """

    values = sorted({str(value).strip() for value in ebay_ids if str(value).strip()})
    if not values:
        return []
    protections = get_listing_protections(shop_id, values, database=database)
    placeholders = ",".join("?" for _ in values)
    with connect_database(database) as conn:
        successful_discovery = None
        try:
            successful_discovery = conn.execute(
                """
                SELECT lastCompletedAt FROM ebayShopEnrollmentDiscovery
                WHERE shopId=? AND status='success' AND lastCompletedAt IS NOT NULL
                """,
                (shop_id,),
            ).fetchone()
        except sqlite3.OperationalError as exc:
            if "no such table" not in str(exc).lower():
                raise
        try:
            rows = conn.execute(
                f"""
                SELECT ebayId FROM ebayDiscoveredListings
                WHERE shopId=? AND ebayId IN ({placeholders})
                  AND (remoteState <> 'active' OR linkStatus IN ('conflict', 'ignored'))
                """,
                (shop_id, *values),
            ).fetchall()
        except sqlite3.OperationalError:
            rows = []
    blocked = sorted(set(protections) | {str(row[0]) for row in rows})
    if successful_discovery is not None:
        active = set()
        with connect_database(database) as conn:
            active = {
                str(row[0])
                for row in conn.execute(
                    f"""
                    SELECT ebayId FROM ebayDiscoveredListings
                    WHERE shopId=? AND ebayId IN ({placeholders})
                      AND remoteState='active'
                    """,
                    (shop_id, *values),
                ).fetchall()
            }
        blocked = sorted(set(blocked) | (set(values) - active))
    return blocked
