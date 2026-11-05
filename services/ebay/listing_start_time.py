"""Keep an eBay listing start time once Trading or Inventory has returned one."""

from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from projects.seller_workspace.core.database import DATABASE, sqlite3

PARIS = ZoneInfo("Europe/Paris")

START_TIME_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayListingStartTimes (
    shopId INTEGER NOT NULL,
    ebayId TEXT NOT NULL,
    marketplaceId TEXT NOT NULL DEFAULT '',
    startTime TEXT NOT NULL DEFAULT '',
    civilDay TEXT NOT NULL DEFAULT '',
    sourceApi TEXT NOT NULL DEFAULT '',
    sourceField TEXT NOT NULL DEFAULT '',
    listingStatus TEXT NOT NULL DEFAULT '',
    site TEXT NOT NULL DEFAULT '',
    retrievedAt INTEGER NOT NULL,
    error TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (shopId, ebayId)
);
"""


def initialize_listing_start_times(database: str | Path = DATABASE) -> None:
    with connect_database(database) as conn:
        conn.executescript(START_TIME_SCHEMA)


def paris_civil_day(start_time: str) -> str:
    """Return the Europe/Paris civil day of an eBay timestamp."""

    raw = str(start_time or "").strip()
    if "T" not in raw:
        raise ValueError("an eBay start time must be a timestamp")
    parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("an eBay start time must include a timezone")
    return parsed.astimezone(PARIS).date().isoformat()


def remember_ebay_listing_start(
    shop_id: int,
    ebay_id: str,
    start_time: str,
    *,
    source_api: str,
    source_field: str,
    marketplace_id: str = "",
    listing_status: str = "",
    site: str = "",
    error: str = "",
    retrieved_at: int | None = None,
    database: str | Path = DATABASE,
) -> str:
    """Store an eBay start time. A later local clock cannot replace it."""

    item_id = str(ebay_id).strip()
    if int(shop_id) <= 0 or not item_id.isdigit():
        raise ValueError("shop_id and numeric ebay_id are required")
    incoming = str(start_time or "").strip()
    if incoming:
        paris_civil_day(incoming)
    moment = int(time.time()) if retrieved_at is None else int(retrieved_at)
    initialize_listing_start_times(database)
    with connect_database(database) as conn:
        current = conn.execute(
            "SELECT startTime FROM ebayListingStartTimes WHERE shopId=? AND ebayId=?",
            (int(shop_id), item_id),
        ).fetchone()
        if current is not None and str(current[0] or "").strip():
            if not incoming or incoming == str(current[0]):
                conn.execute(
                    """UPDATE ebayListingStartTimes
                       SET listingStatus=CASE WHEN ?!='' THEN ? ELSE listingStatus END,
                           site=CASE WHEN ?!='' THEN ? ELSE site END,
                           retrievedAt=?,
                           error=CASE WHEN ?!='' THEN ? ELSE error END
                       WHERE shopId=? AND ebayId=?""",
                    (
                        listing_status, listing_status, site, site, moment,
                        str(error or ""), str(error or "")[:500], int(shop_id), item_id,
                    ),
                )
                return "kept"
            conn.execute(
                """UPDATE ebayListingStartTimes
                   SET retrievedAt=?, error=?
                   WHERE shopId=? AND ebayId=?""",
                (
                    moment,
                    f"conflicting eBay start time kept aside: {incoming}"[:500],
                    int(shop_id), item_id,
                ),
            )
            return "conflict"
        civil_day = paris_civil_day(incoming) if incoming else ""
        conn.execute(
            """INSERT INTO ebayListingStartTimes (
                   shopId, ebayId, marketplaceId, startTime, civilDay,
                   sourceApi, sourceField, listingStatus, site, retrievedAt, error
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(shopId, ebayId) DO UPDATE SET
                   startTime=excluded.startTime,
                   civilDay=excluded.civilDay,
                   marketplaceId=excluded.marketplaceId,
                   sourceApi=excluded.sourceApi,
                   sourceField=excluded.sourceField,
                   listingStatus=excluded.listingStatus,
                   site=excluded.site,
                   retrievedAt=excluded.retrievedAt,
                   error=excluded.error
               WHERE ebayListingStartTimes.startTime=''""",
            (
                int(shop_id), item_id, str(marketplace_id or ""), incoming, civil_day,
                str(source_api or ""), str(source_field or ""), str(listing_status or ""),
                str(site or ""), moment, str(error or "")[:500],
            ),
        )
    return "stored"
