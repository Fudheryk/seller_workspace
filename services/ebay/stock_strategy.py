from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, connect_database, sqlite3
from projects.seller_workspace.services.ebay.activity import initialize_activity_schema, record_activity_event
from projects.seller_workspace.services.ebay.listing.models import ListingContractError

STOCK_MODES = ("Suiveur", "Toujours", "Auto")
DEFAULT_SHIPPING_DELAY_BUSINESS_DAYS = 5
DEFAULT_AUTO_STOCK_CONFIDENCE = 8
DEFAULT_STOCK_MODE = "Suiveur"
AUTO_STOCK_CONFIDENCE_LEVELS = (2, 4, 6, 8, 10)

MARKETPLACE_STOCK_SETTINGS_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayMarketplaceStockSettings (
    shopId INTEGER NOT NULL,
    marketplaceId TEXT NOT NULL,
    shippingDelayBusinessDays INTEGER NOT NULL DEFAULT 5,
    minimumAutoStockConfidence INTEGER NOT NULL DEFAULT 8,
    defaultStockMode TEXT NOT NULL DEFAULT 'Suiveur',
    updated INTEGER NOT NULL DEFAULT (strftime('%s','now')),
    PRIMARY KEY (shopId, marketplaceId)
);
"""


@dataclass(frozen=True)
class MarketplaceStockSettings:
    shop_id: int
    marketplace_id: str
    shipping_delay_business_days: int = DEFAULT_SHIPPING_DELAY_BUSINESS_DAYS
    minimum_auto_stock_confidence: int = DEFAULT_AUTO_STOCK_CONFIDENCE
    default_stock_mode: str = DEFAULT_STOCK_MODE

    def to_dict(self) -> dict:
        return {
            "marketplaceId": self.marketplace_id,
            "shippingDelayBusinessDays": self.shipping_delay_business_days,
            "minimumAutoStockConfidence": self.minimum_auto_stock_confidence,
            "defaultStockMode": self.default_stock_mode,
        }


def initialize_marketplace_stock_settings(database: str | Path = DATABASE) -> None:
    with connect_database(database) as conn:
        conn.executescript(MARKETPLACE_STOCK_SETTINGS_SCHEMA)
        columns = {
            str(row[1])
            for row in conn.execute("PRAGMA table_info(ebayMarketplaceStockSettings)").fetchall()
        }
        if "defaultStockMode" not in columns:
            conn.execute(
                "ALTER TABLE ebayMarketplaceStockSettings "
                "ADD COLUMN defaultStockMode TEXT NOT NULL DEFAULT 'Suiveur'"
            )


def get_marketplace_stock_settings(
    shop_id: int, marketplace_id: str, *, database: str | Path = DATABASE
) -> MarketplaceStockSettings:
    marketplace = str(marketplace_id or "").strip().upper()
    initialize_marketplace_stock_settings(database)
    with connect_database(database) as conn:
        row = conn.execute(
            """SELECT shippingDelayBusinessDays, minimumAutoStockConfidence, defaultStockMode
               FROM ebayMarketplaceStockSettings
               WHERE shopId=? AND marketplaceId=?""",
            (int(shop_id), marketplace),
        ).fetchone()
    return MarketplaceStockSettings(
        shop_id=int(shop_id),
        marketplace_id=marketplace,
        shipping_delay_business_days=int(row[0]) if row else DEFAULT_SHIPPING_DELAY_BUSINESS_DAYS,
        minimum_auto_stock_confidence=int(row[1]) if row else DEFAULT_AUTO_STOCK_CONFIDENCE,
        default_stock_mode=str(row[2]) if row and row[2] in STOCK_MODES else DEFAULT_STOCK_MODE,
    )


def list_marketplace_stock_settings(
    shop_id: int, *, database: str | Path = DATABASE
) -> dict[str, MarketplaceStockSettings]:
    initialize_marketplace_stock_settings(database)
    with connect_database(database) as conn:
        rows = conn.execute(
            """SELECT marketplaceId, shippingDelayBusinessDays, minimumAutoStockConfidence,
                      defaultStockMode
               FROM ebayMarketplaceStockSettings WHERE shopId=?""",
            (int(shop_id),),
        ).fetchall()
    return {
        str(row[0]): MarketplaceStockSettings(
            int(shop_id), str(row[0]), int(row[1]), int(row[2]),
            str(row[3]) if row[3] in STOCK_MODES else DEFAULT_STOCK_MODE,
        )
        for row in rows
    }


def save_marketplace_stock_settings(
    shop_id: int,
    marketplace_id: str,
    shipping_delay_business_days: object,
    minimum_auto_stock_confidence: object,
    default_stock_mode: object = DEFAULT_STOCK_MODE,
    *,
    database: str | Path = DATABASE,
) -> MarketplaceStockSettings:
    marketplace = str(marketplace_id or "").strip().upper()
    try:
        delay = int(shipping_delay_business_days)
        confidence = int(minimum_auto_stock_confidence)
    except (TypeError, ValueError) as exc:
        raise ListingContractError("shipping delay and confidence must be integers") from exc
    if not marketplace:
        raise ListingContractError("marketplaceId is required")
    if not 1 <= delay <= 30:
        raise ListingContractError("shipping delay must be between 1 and 30 business days")
    if confidence not in AUTO_STOCK_CONFIDENCE_LEVELS:
        raise ListingContractError("minimum Auto stock confidence must be 2, 4, 6, 8 or 10")
    stock_mode = str(default_stock_mode or "").strip()
    if stock_mode not in STOCK_MODES:
        raise ListingContractError("default stock mode must be Suiveur, Toujours or Auto")
    initialize_marketplace_stock_settings(database)
    with connect_database(database) as conn:
        conn.execute(
            """INSERT INTO ebayMarketplaceStockSettings (
                   shopId, marketplaceId, shippingDelayBusinessDays,
                   minimumAutoStockConfidence, updated, defaultStockMode
               ) VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(shopId, marketplaceId) DO UPDATE SET
                   shippingDelayBusinessDays=excluded.shippingDelayBusinessDays,
                   minimumAutoStockConfidence=excluded.minimumAutoStockConfidence,
                   defaultStockMode=excluded.defaultStockMode,
                   updated=excluded.updated""",
            (int(shop_id), marketplace, delay, confidence, int(time.time()), stock_mode),
        )
    return MarketplaceStockSettings(int(shop_id), marketplace, delay, confidence, stock_mode)


def _calculated_listing_states(
    shop_id: int, item_ids: tuple[str, ...], database: str | Path
) -> dict[str, dict]:
    """Return the quantity/price that the updater would send for selected listings."""

    try:
        with connect_database(database) as conn:
            tables = {
                str(row[0])
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type IN ('table','view')"
                ).fetchall()
            }
        rows = []
        if "LastUnavailableTracking" in tables:
            from projects.seller_workspace.shop.export import get_shop_update_rows

            rows = get_shop_update_rows(int(shop_id), database=database) or []
    except Exception:
        rows = []
    selected = set(item_ids)
    states = {
        str(row[1]): {"quantity": int(row[2]), "price": float(row[3])}
        for row in rows
        if str(row[1]) in selected
    }
    missing = selected - set(states)
    if missing:
        placeholders = ",".join("?" for _ in missing)
        try:
            with connect_database(database) as conn:
                actual = conn.execute(
                    f"""SELECT CAST(ebayId AS TEXT), quantity, price
                        FROM ebayListingSyncState
                        WHERE shopId=? AND CAST(ebayId AS TEXT) IN ({placeholders})""",
                    (int(shop_id), *sorted(missing)),
                ).fetchall()
            states.update({
                str(item_id): {"quantity": int(quantity), "price": float(price)}
                for item_id, quantity, price in actual
            })
        except sqlite3.OperationalError:
            pass
    return states


def set_listing_stock_modes(
    shop_id: int,
    ebay_ids,
    mode: str,
    *,
    database: str | Path = DATABASE,
) -> dict:
    item_ids = tuple(dict.fromkeys(str(value).strip() for value in ebay_ids if str(value).strip()))
    if mode not in STOCK_MODES:
        raise ListingContractError("stock mode must be Suiveur, Toujours or Auto")
    if not item_ids:
        raise ListingContractError("at least one eBay item is required")
    placeholders = ",".join("?" for _ in item_ids)
    before_values = _calculated_listing_states(shop_id, item_ids, database)
    with connect_database(database) as conn:
        quantity = conn.execute("SELECT id FROM quantities WHERE label=?", (mode,)).fetchone()
        if quantity is None:
            raise ListingContractError(f"{mode} stock mode is not enabled for this shop")
        rows = conn.execute(
            f"""SELECT CAST(listing.ebayId AS TEXT), COALESCE(quantity.label, 'Suiveur')
                FROM listings listing
                LEFT JOIN quantities quantity ON quantity.id=listing.quantityId
                WHERE listing.shopId=?
                  AND CAST(listing.ebayId AS TEXT) IN ({placeholders})""",
            (int(shop_id), *item_ids),
        ).fetchall()
        found = {str(row[0]): row[1] for row in rows}
        missing = sorted(set(item_ids) - set(found))
        if missing:
            missing_placeholders = ",".join("?" for _ in missing)
            try:
                discovered_rows = conn.execute(
                    f"""SELECT CAST(ebayId AS TEXT)
                        FROM ebayDiscoveredListings
                        WHERE shopId=? AND CAST(ebayId AS TEXT) IN ({missing_placeholders})""",
                    (int(shop_id), *missing),
                ).fetchall()
            except sqlite3.OperationalError:
                discovered_rows = []
            discovered_here = {str(row[0]) for row in discovered_rows}
            foreign = sorted(set(missing) - discovered_here)
            if foreign:
                raise ListingContractError(f"listing does not belong to this shop: {foreign[0]}")
        updated_item_ids = tuple(item_id for item_id in item_ids if item_id in found)
        skipped_item_ids = tuple(item_id for item_id in item_ids if item_id not in found)
        if not updated_item_ids:
            return {
                "mode": mode,
                "updatedItemIds": [],
                "updatedCount": 0,
                "skippedItemIds": list(skipped_item_ids),
                "skippedCount": len(skipped_item_ids),
            }
        updated_placeholders = ",".join("?" for _ in updated_item_ids)
        conn.execute(
            f"""UPDATE listings SET quantityId=?
                WHERE shopId=? AND CAST(ebayId AS TEXT) IN ({updated_placeholders})""",
            (int(quantity[0]), int(shop_id), *updated_item_ids),
        )
    after_values = _calculated_listing_states(shop_id, updated_item_ids, database)
    initialize_activity_schema(database)
    # A bulk change can contain hundreds of listings. Persist its audit rows in
    # one short transaction instead of opening one SQLite writer per listing.
    with connect_database(database) as audit_connection:
        for ebay_id in updated_item_ids:
            before = {"mode": found[ebay_id], **before_values.get(ebay_id, {})}
            after = {"mode": mode, **after_values.get(ebay_id, {})}
            record_activity_event(
                int(shop_id), "stock", "stock_strategy_updated", "Stock strategy updated",
                subject_type="ebay_listing", subject_id=ebay_id, source="web_listings",
                actor="user", before=before, after=after,
                database=database, _schema_ready=True, _connection=audit_connection,
            )
    return {
        "mode": mode,
        "updatedItemIds": list(updated_item_ids),
        "updatedCount": len(updated_item_ids),
        "skippedItemIds": list(skipped_item_ids),
        "skippedCount": len(skipped_item_ids),
    }


def add_business_days_monday_to_saturday(start: datetime, days: int) -> datetime:
    result = start
    added = 0
    while added < days:
        result += timedelta(days=1)
        if result.weekday() != 6:  # Sunday is the only excluded day.
            added += 1
    return result


def auto_stock_should_be_available(
    *,
    unavailable_since: int | None,
    average_unavailable_days: int | None,
    confidence_index: int | None,
    settings: MarketplaceStockSettings,
    now: int | None = None,
) -> bool:
    if unavailable_since is None or average_unavailable_days is None or confidence_index is None:
        return False
    if confidence_index < settings.minimum_auto_stock_confidence:
        return False
    current = datetime.fromtimestamp(now or int(time.time()), tz=timezone.utc)
    theoretical_return = datetime.fromtimestamp(int(unavailable_since), tz=timezone.utc) + timedelta(
        days=max(0, int(average_unavailable_days))
    )
    shipping_deadline = add_business_days_monday_to_saturday(
        current, settings.shipping_delay_business_days
    )
    return theoretical_return <= shipping_deadline
