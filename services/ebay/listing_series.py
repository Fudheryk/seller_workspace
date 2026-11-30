"""Durable listing lineage across eBay Item ID replacements.

Daily facts remain keyed by the Item ID reported by eBay.  These tables only
provide an identity layer used to consolidate those immutable facts across a
withdraw/republication or an accidental deletion/recreation.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import time

from projects.seller_workspace.core.database import DATABASE, connect_database, sqlite3


LISTING_SERIES_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayListingSeries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shopId INTEGER NOT NULL,
    productId INTEGER,
    marketplaceId TEXT NOT NULL,
    currentEbayId TEXT,
    reconciliationState TEXT NOT NULL DEFAULT 'unknown'
        CHECK(reconciliationState IN ('unknown', 'active', 'historical', 'conflict')),
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ebayListingSeries_product
    ON ebayListingSeries(shopId, productId, marketplaceId, updated);
CREATE UNIQUE INDEX IF NOT EXISTS idx_ebayListingSeries_identity
    ON ebayListingSeries(shopId, productId, marketplaceId)
    WHERE productId IS NOT NULL;

CREATE TABLE IF NOT EXISTS ebayListingSeriesMembers (
    shopId INTEGER NOT NULL,
    ebayId TEXT NOT NULL,
    seriesId INTEGER NOT NULL,
    productId INTEGER,
    marketplaceId TEXT NOT NULL,
    predecessorEbayId TEXT,
    relationReason TEXT NOT NULL,
    startedAt INTEGER,
    endedAt INTEGER,
    created INTEGER NOT NULL,
    updated INTEGER NOT NULL,
    PRIMARY KEY (shopId, ebayId),
    FOREIGN KEY (seriesId) REFERENCES ebayListingSeries(id)
);
CREATE INDEX IF NOT EXISTS idx_ebayListingSeriesMembers_series
    ON ebayListingSeriesMembers(seriesId, startedAt, ebayId);
CREATE INDEX IF NOT EXISTS idx_ebayListingSeriesMembers_product
    ON ebayListingSeriesMembers(shopId, productId, marketplaceId);
CREATE UNIQUE INDEX IF NOT EXISTS idx_ebayListingSeriesMembers_successor
    ON ebayListingSeriesMembers(shopId, predecessorEbayId)
    WHERE predecessorEbayId IS NOT NULL;
"""

ADDITIVE_SERIES_METRICS = (
    "impressions",
    "total_impressions",
    "impressions_search",
    "impressions_store",
    "views",
    "views_direct",
    "views_off_ebay",
    "views_other_ebay",
    "views_search",
    "views_store",
    "units_sold",
    "units_net",
    "units_refunded",
    "sales_amount",
    "sales_net",
    "ad_spend",
    "selling_fee",
    "refund_amount",
)


@dataclass(frozen=True)
class ListingSeriesMember:
    shop_id: int
    ebay_id: str
    series_id: int
    product_id: int | None
    marketplace_id: str
    predecessor_ebay_id: str | None
    relation_reason: str
    started_at: int | None
    ended_at: int | None


def initialize_listing_series_schema(database: str | Path = DATABASE) -> None:
    with connect_database(database) as conn:
        conn.executescript(LISTING_SERIES_SCHEMA)


def _table_exists(conn, table: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone() is not None


def _table_columns(conn, table: str) -> set[str]:
    if not _table_exists(conn, table):
        return set()
    return {str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})")}


def _member_from_row(row) -> ListingSeriesMember | None:
    if row is None:
        return None
    return ListingSeriesMember(
        int(row[0]), str(row[1]), int(row[2]),
        None if row[3] is None else int(row[3]), str(row[4]),
        str(row[5]) if row[5] else None, str(row[6]),
        None if row[7] is None else int(row[7]),
        None if row[8] is None else int(row[8]),
    )


def _get_member(conn, shop_id: int, ebay_id: str) -> ListingSeriesMember | None:
    return _member_from_row(conn.execute(
        """
        SELECT shopId, ebayId, seriesId, productId, marketplaceId,
               predecessorEbayId, relationReason, startedAt, endedAt
        FROM ebayListingSeriesMembers WHERE shopId=? AND ebayId=?
        """,
        (shop_id, ebay_id),
    ).fetchone())


def get_listing_series_member(
    shop_id: int, ebay_id: str, *, database: str | Path = DATABASE
) -> ListingSeriesMember | None:
    initialize_listing_series_schema(database)
    with connect_database(database) as conn:
        return _get_member(conn, int(shop_id), str(ebay_id).strip())


def list_listing_series_members(
    shop_id: int, ebay_id: str, *, database: str | Path = DATABASE
) -> tuple[ListingSeriesMember, ...]:
    initialize_listing_series_schema(database)
    with connect_database(database) as conn:
        member = _get_member(conn, int(shop_id), str(ebay_id).strip())
        if member is None:
            return ()
        rows = conn.execute(
            """
            SELECT shopId, ebayId, seriesId, productId, marketplaceId,
                   predecessorEbayId, relationReason, startedAt, endedAt
            FROM ebayListingSeriesMembers
            WHERE seriesId=? ORDER BY COALESCE(startedAt, created), created, ebayId
            """,
            (member.series_id,),
        ).fetchall()
    return tuple(_member_from_row(row) for row in rows)


def _listing_evidence(conn, shop_id: int, ebay_id: str) -> dict:
    evidence = {
        "productId": None,
        "marketplaceId": "EBAY_UNKNOWN",
        "startedAt": None,
        "endedAt": None,
    }
    history_columns = _table_columns(conn, "ebayListingHistory")
    if {"shopId", "ebayId"}.issubset(history_columns):
        product_sql = "productId" if "productId" in history_columns else "NULL"
        market_sql = "marketplaceId" if "marketplaceId" in history_columns else "'EBAY_UNKNOWN'"
        ended_sql = "occurredAt" if "occurredAt" in history_columns else "NULL"
        order_sql = "occurredAt DESC" if "occurredAt" in history_columns else "rowid DESC"
        row = conn.execute(
            f"""
            SELECT {product_sql}, {market_sql}, {ended_sql}
            FROM ebayListingHistory WHERE shopId=? AND ebayId=?
            ORDER BY {order_sql} LIMIT 1
            """,
            (shop_id, ebay_id),
        ).fetchone()
        if row:
            evidence.update(productId=row[0], marketplaceId=str(row[1] or "EBAY_UNKNOWN"), endedAt=row[2])
    discovered_columns = _table_columns(conn, "ebayDiscoveredListings")
    if {"shopId", "ebayId"}.issubset(discovered_columns):
        product_sql = "productId" if "productId" in discovered_columns else "NULL"
        market_sql = "marketplaceId" if "marketplaceId" in discovered_columns else "'EBAY_UNKNOWN'"
        started_sql = (
            "created" if "created" in discovered_columns else
            "updated" if "updated" in discovered_columns else "NULL"
        )
        ended_sql = (
            "CASE WHEN remoteState='ended' THEN updated ELSE NULL END"
            if {"remoteState", "updated"}.issubset(discovered_columns) else "NULL"
        )
        row = conn.execute(
            f"""
            SELECT {product_sql}, {market_sql}, {started_sql}, {ended_sql}
            FROM ebayDiscoveredListings WHERE shopId=? AND ebayId=?
            """,
            (shop_id, ebay_id),
        ).fetchone()
        if row:
            evidence.update(
                productId=row[0] if row[0] is not None else evidence["productId"],
                marketplaceId=str(row[1] or evidence["marketplaceId"]),
                startedAt=row[2],
                endedAt=row[3] if row[3] is not None else evidence["endedAt"],
            )
    start_columns = _table_columns(conn, "ebayListingStartTimes")
    if {"shopId", "ebayId", "startTime"}.issubset(start_columns):
        row = conn.execute(
            "SELECT startTime FROM ebayListingStartTimes WHERE shopId=? AND ebayId=?",
            (shop_id, ebay_id),
        ).fetchone()
        if row and row[0]:
            try:
                from datetime import datetime
                evidence["startedAt"] = int(datetime.fromisoformat(str(row[0]).replace("Z", "+00:00")).timestamp())
            except (TypeError, ValueError):
                pass
    return evidence


def _create_series(conn, shop_id: int, product_id: int | None, marketplace_id: str, now: int) -> int:
    cursor = conn.execute(
        """INSERT INTO ebayListingSeries
               (shopId, productId, marketplaceId, currentEbayId, reconciliationState, created, updated)
           VALUES (?, ?, ?, NULL, 'unknown', ?, ?)""",
        (shop_id, product_id, marketplace_id, now, now),
    )
    return int(cursor.lastrowid)


def _series_for_identity(conn, shop_id: int, product_id: int | None, marketplace_id: str):
    if product_id is None:
        return None
    return conn.execute(
        """SELECT id, currentEbayId, reconciliationState
           FROM ebayListingSeries
           WHERE shopId=? AND productId=? AND marketplaceId=?""",
        (shop_id, product_id, marketplace_id),
    ).fetchone()


def _listing_is_active(conn, shop_id: int, ebay_id: str) -> bool:
    if not _table_exists(conn, "ebayDiscoveredListings"):
        return False
    return conn.execute(
        """SELECT 1 FROM ebayDiscoveredListings
           WHERE shopId=? AND ebayId=? AND remoteState='active'""",
        (shop_id, ebay_id),
    ).fetchone() is not None


def _reconcile_current_member(
    conn,
    *,
    series_id: int,
    shop_id: int,
    ebay_id: str,
    predecessor_ebay_id: str | None,
    ended_at: int | None,
    timestamp: int,
) -> None:
    row = conn.execute(
        "SELECT currentEbayId FROM ebayListingSeries WHERE id=?", (series_id,)
    ).fetchone()
    current = str(row[0]) if row and row[0] else None
    if ended_at is not None:
        if current in {None, ebay_id}:
            conn.execute(
                """UPDATE ebayListingSeries SET currentEbayId=NULL,
                       reconciliationState='historical', updated=? WHERE id=?""",
                (timestamp, series_id),
            )
        return
    if current in {None, ebay_id}:
        conn.execute(
            """UPDATE ebayListingSeries SET currentEbayId=?,
                   reconciliationState='active', updated=? WHERE id=?""",
            (ebay_id, timestamp, series_id),
        )
        return
    current_member = _get_member(conn, shop_id, current)
    current_has_ended = bool(current_member and current_member.ended_at is not None)
    explicit_replacement = predecessor_ebay_id == current
    if explicit_replacement or current_has_ended or not _listing_is_active(conn, shop_id, current):
        if explicit_replacement and current_member and current_member.ended_at is None:
            conn.execute(
                """UPDATE ebayListingSeriesMembers SET endedAt=?, updated=?
                   WHERE shopId=? AND ebayId=?""",
                (max(0, timestamp - 1), timestamp, shop_id, current),
            )
        conn.execute(
            """UPDATE ebayListingSeries SET currentEbayId=?,
                   reconciliationState='active', updated=? WHERE id=?""",
            (ebay_id, timestamp, series_id),
        )
        return
    conn.execute(
        """UPDATE ebayListingSeries SET reconciliationState='conflict', updated=?
           WHERE id=?""",
        (timestamp, series_id),
    )


def _ensure_predecessor(conn, shop_id: int, ebay_id: str, now: int) -> ListingSeriesMember:
    existing = _get_member(conn, shop_id, ebay_id)
    if existing is not None:
        return existing
    evidence = _listing_evidence(conn, shop_id, ebay_id)
    series_id = _create_series(
        conn, shop_id, evidence["productId"], evidence["marketplaceId"], now
    )
    conn.execute(
        """
        INSERT INTO ebayListingSeriesMembers
            (shopId, ebayId, seriesId, productId, marketplaceId, predecessorEbayId,
             relationReason, startedAt, endedAt, created, updated)
        VALUES (?, ?, ?, ?, ?, NULL, 'backfill', ?, ?, ?, ?)
        """,
        (
            shop_id, ebay_id, series_id, evidence["productId"], evidence["marketplaceId"],
            evidence["startedAt"], evidence["endedAt"], now, now,
        ),
    )
    return _get_member(conn, shop_id, ebay_id)


def _infer_predecessor(
    conn, shop_id: int, product_id: int | None, marketplace_id: str, ebay_id: str
) -> str | None:
    if product_id is None:
        return None
    active = None
    if _table_exists(conn, "ebayDiscoveredListings"):
        active = conn.execute(
            """
            SELECT ebayId FROM ebayDiscoveredListings
            WHERE shopId=? AND productId=? AND marketplaceId=?
              AND remoteState='active' AND ebayId<>? LIMIT 1
            """,
            (shop_id, product_id, marketplace_id, ebay_id),
        ).fetchone()
    if active is not None:
        return None
    row = conn.execute(
        """
        SELECT member.ebayId
        FROM ebayListingSeriesMembers member
        WHERE member.shopId=? AND member.productId=? AND member.marketplaceId=?
          AND member.ebayId<>?
          AND member.endedAt IS NOT NULL
          AND NOT EXISTS (
              SELECT 1 FROM ebayListingSeriesMembers successor
              WHERE successor.shopId=member.shopId
                AND successor.predecessorEbayId=member.ebayId
          )
        ORDER BY member.endedAt DESC, member.updated DESC LIMIT 1
        """,
        (shop_id, product_id, marketplace_id, ebay_id),
    ).fetchone()
    return str(row[0]) if row else None


def register_listing_series_member(
    shop_id: int,
    ebay_id: str,
    *,
    product_id: int | None,
    marketplace_id: str,
    predecessor_ebay_id: str | None = None,
    relation_reason: str = "publication",
    started_at: int | None = None,
    ended_at: int | None = None,
    infer_replacement: bool = False,
    now: int | None = None,
    database: str | Path = DATABASE,
    _schema_initialized: bool = False,
) -> ListingSeriesMember:
    """Register one immutable Item ID and optionally link it to its predecessor."""

    shop = int(shop_id)
    item_id = str(ebay_id or "").strip()
    market = str(marketplace_id or "EBAY_UNKNOWN").strip() or "EBAY_UNKNOWN"
    predecessor = str(predecessor_ebay_id or "").strip() or None
    if shop <= 0 or not item_id.isdigit():
        raise ValueError("shop_id and a numeric ebay_id are required")
    if predecessor == item_id:
        raise ValueError("a listing cannot replace itself")
    timestamp = int(time.time() if now is None else now)
    if not _schema_initialized:
        initialize_listing_series_schema(database)
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        current = _get_member(conn, shop, item_id)
        if current is not None:
            target_identity = _series_for_identity(conn, shop, product_id, market)
            target_series_id = (
                int(target_identity[0])
                if target_identity is not None and int(target_identity[0]) != current.series_id
                else current.series_id
            )
            if target_series_id != current.series_id:
                conn.execute(
                    """UPDATE ebayListingSeriesMembers SET seriesId=?, updated=?
                       WHERE shopId=? AND ebayId=?""",
                    (target_series_id, timestamp, shop, item_id),
                )
                conn.execute(
                    """DELETE FROM ebayListingSeries WHERE id=? AND NOT EXISTS (
                           SELECT 1 FROM ebayListingSeriesMembers WHERE seriesId=?
                       )""",
                    (current.series_id, current.series_id),
                )
            conn.execute(
                """
                UPDATE ebayListingSeriesMembers
                SET productId=COALESCE(?, productId),
                    marketplaceId=CASE WHEN ?='EBAY_UNKNOWN' THEN marketplaceId ELSE ? END,
                    startedAt=COALESCE(startedAt, ?), endedAt=COALESCE(?, endedAt), updated=?
                WHERE shopId=? AND ebayId=?
                """,
                (product_id, market, market, started_at, ended_at, timestamp, shop, item_id),
            )
            conn.execute(
                """UPDATE ebayListingSeries SET productId=COALESCE(?, productId),
                       marketplaceId=CASE WHEN ?='EBAY_UNKNOWN' THEN marketplaceId ELSE ? END,
                       updated=? WHERE id=?""",
                (product_id, market, market, timestamp, target_series_id),
            )
            _reconcile_current_member(
                conn,
                series_id=target_series_id,
                shop_id=shop,
                ebay_id=item_id,
                predecessor_ebay_id=current.predecessor_ebay_id,
                ended_at=ended_at if ended_at is not None else current.ended_at,
                timestamp=timestamp,
            )
            return _get_member(conn, shop, item_id)
        if infer_replacement and predecessor is None:
            predecessor = _infer_predecessor(conn, shop, product_id, market, item_id)
        if predecessor:
            prior = _ensure_predecessor(conn, shop, predecessor, timestamp)
            series_id = prior.series_id
        else:
            identity = _series_for_identity(conn, shop, product_id, market)
            series_id = int(identity[0]) if identity else _create_series(
                conn, shop, product_id, market, timestamp
            )
        conn.execute(
            """
            INSERT INTO ebayListingSeriesMembers
                (shopId, ebayId, seriesId, productId, marketplaceId, predecessorEbayId,
                 relationReason, startedAt, endedAt, created, updated)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                shop, item_id, series_id, product_id, market, predecessor,
                str(relation_reason or "publication"), started_at or timestamp,
                ended_at, timestamp, timestamp,
            ),
        )
        conn.execute(
            "UPDATE ebayListingSeries SET productId=COALESCE(?, productId), marketplaceId=?, updated=? WHERE id=?",
            (product_id, market, timestamp, series_id),
        )
        _reconcile_current_member(
            conn,
            series_id=series_id,
            shop_id=shop,
            ebay_id=item_id,
            predecessor_ebay_id=predecessor,
            ended_at=ended_at,
            timestamp=timestamp,
        )
        return _get_member(conn, shop, item_id)


def mark_listing_series_ended(
    shop_id: int,
    ebay_id: str,
    *,
    ended_at: int,
    product_id: int | None = None,
    marketplace_id: str = "EBAY_UNKNOWN",
    database: str | Path = DATABASE,
) -> ListingSeriesMember:
    if product_id is None or marketplace_id == "EBAY_UNKNOWN":
        initialize_listing_series_schema(database)
        with connect_database(database) as conn:
            evidence = _listing_evidence(conn, int(shop_id), str(ebay_id))
        if product_id is None:
            product_id = evidence["productId"]
        if marketplace_id == "EBAY_UNKNOWN":
            marketplace_id = evidence["marketplaceId"]
    member = register_listing_series_member(
        shop_id,
        ebay_id,
        product_id=product_id,
        marketplace_id=marketplace_id,
        relation_reason="observed",
        ended_at=int(ended_at),
        database=database,
    )
    return member


def backfill_listing_series(*, database: str | Path = DATABASE, now: int | None = None) -> dict:
    """Group known Item IDs by the unique shop/product/marketplace identity."""

    timestamp = int(time.time() if now is None else now)
    initialize_listing_series_schema(database)
    with connect_database(database) as conn:
        known: set[tuple[int, str]] = set()
        if _table_exists(conn, "ebayDiscoveredListings"):
            known.update(
                (int(row[0]), str(row[1]))
                for row in conn.execute("SELECT shopId, ebayId FROM ebayDiscoveredListings")
            )
        if _table_exists(conn, "ebayListingHistory"):
            known.update(
                (int(row[0]), str(row[1]))
                for row in conn.execute("SELECT DISTINCT shopId, ebayId FROM ebayListingHistory")
            )
        existing = {
            (int(row[0]), str(row[1]))
            for row in conn.execute("SELECT shopId, ebayId FROM ebayListingSeriesMembers")
        }
    created = 0
    evidenced = []
    with connect_database(database) as conn:
        for shop_id, ebay_id in known:
            evidence = _listing_evidence(conn, shop_id, ebay_id)
            evidenced.append((shop_id, ebay_id, evidence))
    evidenced.sort(key=lambda item: (
        item[0],
        item[2]["productId"] if item[2]["productId"] is not None else 2**63,
        item[2]["marketplaceId"],
        item[2]["startedAt"] if item[2]["startedAt"] is not None else 2**63,
        item[1],
    ))
    for shop_id, ebay_id, evidence in evidenced:
        if (shop_id, ebay_id) in existing:
            continue
        register_listing_series_member(
            shop_id,
            ebay_id,
            product_id=evidence["productId"],
            marketplace_id=evidence["marketplaceId"],
            relation_reason="backfill",
            started_at=evidence["startedAt"],
            ended_at=evidence["endedAt"],
            now=timestamp,
            database=database,
            _schema_initialized=True,
        )
        created += 1
    with connect_database(database) as conn:
        conn.execute(
            """
            UPDATE ebayListingSeries
            SET reconciliationState='historical', updated=?
            WHERE currentEbayId IS NULL AND reconciliationState='unknown'
              AND EXISTS (
                  SELECT 1 FROM ebayListingSeriesMembers member
                  WHERE member.seriesId=ebayListingSeries.id
              )
              AND NOT EXISTS (
                  SELECT 1 FROM ebayListingSeriesMembers member
                  WHERE member.seriesId=ebayListingSeries.id AND member.endedAt IS NULL
              )
            """,
            (timestamp,),
        )
    return {"known": len(known), "created": created, "existing": len(known) - created}


def listing_series_metric_summary(
    shop_id: int,
    ebay_id: str,
    *,
    start_day: str,
    end_day: str,
    database: str | Path = DATABASE,
) -> dict | None:
    """Aggregate observed facts across a series while preserving member detail."""

    members = list_listing_series_members(shop_id, ebay_id, database=database)
    if not members:
        return None
    ids = [member.ebay_id for member in members]
    placeholders = ",".join("?" for _ in ids)
    metric_placeholders = ",".join("?" for _ in ADDITIVE_SERIES_METRICS)
    with connect_database(database) as conn:
        series_row = conn.execute(
            """SELECT currentEbayId, reconciliationState
               FROM ebayListingSeries WHERE id=?""",
            (members[0].series_id,),
        ).fetchone()
        if not _table_exists(conn, "ebayListingDailyMetrics"):
            rows = []
        else:
            rows = conn.execute(
                f"""
                SELECT metric, SUM(CAST(value AS REAL)), COUNT(DISTINCT ebayId), COUNT(*)
                FROM ebayListingDailyMetricsVertical
                WHERE shopId=? AND ebayId IN ({placeholders})
                  AND day>=? AND day<=? AND quality='observed' AND value IS NOT NULL
                  AND metric IN ({metric_placeholders})
                GROUP BY metric ORDER BY metric
                """,
                (int(shop_id), *ids, start_day, end_day, *ADDITIVE_SERIES_METRICS),
            ).fetchall()
    return {
        "seriesId": members[0].series_id,
        "productId": members[-1].product_id,
        "marketplaceId": members[-1].marketplace_id,
        "currentEbayId": str(series_row[0]) if series_row and series_row[0] else None,
        "reconciliationState": str(series_row[1]) if series_row else "unknown",
        "memberCount": len(members),
        "members": [
            {
                "ebayId": member.ebay_id,
                "predecessorEbayId": member.predecessor_ebay_id,
                "relationReason": member.relation_reason,
                "startedAt": member.started_at,
                "endedAt": member.ended_at,
            }
            for member in members
        ],
        "period": {"startDay": start_day, "endDay": end_day},
        "totals": {
            str(metric): {
                "value": str(total),
                "listingCount": int(listing_count),
                "observationCount": int(observation_count),
            }
            for metric, total, listing_count, observation_count in rows
        },
    }
