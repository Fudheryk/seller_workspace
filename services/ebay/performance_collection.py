"""Dated listing series on top of the existing Seller Workspace database.

Supplier availability stays in ``trackings``. This module stores the series
that the current tables do not keep: daily traffic and sales, sale-price
snapshots, and field changes for price, content and supplier cost.
A missing observation is stored as missing. It is never written as zero.
"""

from __future__ import annotations

import csv
import gzip
import io
import json
import re
import time
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, sqlite3

IMPRESSIONS = "impressions"
VIEWS = "views"
UNITS_SOLD = "units_sold"
SALES_AMOUNT = "sales_amount"
AD_SPEND = "ad_spend"
SALE_PRICE = "sale_price"
OBSERVED = "observed"
MISSING = "missing"
NOT_APPLICABLE = "not_applicable"
QUALITIES = frozenset({OBSERVED, MISSING, NOT_APPLICABLE})
TRAFFIC_METRICS = {
    "LISTING_IMPRESSION_TOTAL": IMPRESSIONS,
    "LISTING_VIEWS_TOTAL": VIEWS,
}
LISTING_FIELDS = frozenset(
    {
        "sale_price",
        "title",
        "category_id",
        "category_name",
        "aspects",
        "ad_rate",
    }
)
SUPPLIER_FIELDS = frozenset({"supplier_price", "supplier_shipping"})
TRAFFIC_BATCH = 200
AD_REPORT_BATCH = 500
PERFORMANCE_RETRY_DELAYS_SECONDS = (5 * 60, 10 * 60, 15 * 60, 30 * 60)

SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayListingMetricDays (
    shopId INTEGER NOT NULL,
    ebayId TEXT NOT NULL,
    day TEXT NOT NULL,
    metric TEXT NOT NULL,
    value TEXT,
    quality TEXT NOT NULL CHECK(quality IN ('observed', 'missing', 'not_applicable')),
    source TEXT NOT NULL,
    updated INTEGER NOT NULL,
    PRIMARY KEY (shopId, ebayId, day, metric)
);
CREATE TABLE IF NOT EXISTS ebayListingFieldChanges (
    shopId INTEGER NOT NULL,
    ebayId TEXT NOT NULL,
    field TEXT NOT NULL,
    value TEXT NOT NULL,
    observedAt INTEGER NOT NULL,
    source TEXT NOT NULL,
    PRIMARY KEY (shopId, ebayId, field, observedAt)
);
CREATE TABLE IF NOT EXISTS supplierOfferChanges (
    productId INTEGER NOT NULL,
    field TEXT NOT NULL,
    value TEXT NOT NULL,
    observedAt INTEGER NOT NULL,
    source TEXT NOT NULL,
    PRIMARY KEY (productId, field, observedAt)
);
CREATE TABLE IF NOT EXISTS ebayListingPerformanceRetries (
    shopId INTEGER NOT NULL,
    day TEXT NOT NULL,
    marketplaceId TEXT NOT NULL,
    attemptIndex INTEGER NOT NULL,
    callCount INTEGER NOT NULL DEFAULT 0,
    nextRetryAt INTEGER,
    status TEXT NOT NULL,
    lastError TEXT NOT NULL DEFAULT '',
    updated INTEGER NOT NULL,
    PRIMARY KEY (shopId, day)
);
CREATE TABLE IF NOT EXISTS ebayListingAdReportTasks (
    shopId INTEGER NOT NULL,
    day TEXT NOT NULL,
    marketplaceId TEXT NOT NULL,
    batchKey TEXT NOT NULL,
    reportTaskId TEXT NOT NULL DEFAULT '',
    listingIdsJson TEXT NOT NULL DEFAULT '[]',
    attemptIndex INTEGER NOT NULL DEFAULT 0,
    nextRetryAt INTEGER,
    status TEXT NOT NULL,
    lastError TEXT NOT NULL DEFAULT '',
    updated INTEGER NOT NULL,
    PRIMARY KEY (shopId, day, marketplaceId, batchKey)
);
CREATE TABLE IF NOT EXISTS ebayComparableOffers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shopId INTEGER NOT NULL,
    ebayId TEXT NOT NULL,
    price TEXT NOT NULL,
    currency TEXT NOT NULL DEFAULT '',
    observedAt INTEGER NOT NULL,
    source TEXT NOT NULL
);
"""


class PerformanceCollectionError(ValueError):
    pass


def initialize_performance_collection(database: str | Path = DATABASE) -> None:
    with sqlite3.connect(database) as conn:
        conn.executescript(SCHEMA)
        columns = {row[1] for row in conn.execute("PRAGMA table_info(ebayListingPerformanceRetries)")}
        if "callCount" not in columns:
            conn.execute("ALTER TABLE ebayListingPerformanceRetries ADD COLUMN callCount INTEGER NOT NULL DEFAULT 0")


def day_from_timestamp(timestamp: int) -> str:
    return datetime.fromtimestamp(int(timestamp), timezone.utc).date().isoformat()


def record_listing_observation(
    shop_id: int,
    ebay_id: str,
    fields: dict,
    *,
    observed_at: int,
    source: str,
    database: str | Path = DATABASE,
) -> dict:
    """Store changed listing fields and the daily sale price when one is seen."""

    initialize_performance_collection(database)
    item_id = str(ebay_id).strip()
    if int(shop_id) <= 0 or not item_id:
        raise PerformanceCollectionError("shop and eBay item are required")
    changed = []
    with sqlite3.connect(database) as conn:
        for field, raw_value in fields.items():
            if field not in LISTING_FIELDS or raw_value is None:
                continue
            value = str(raw_value).strip()
            if not value:
                continue
            if _changed(conn, shop_id, item_id, field, value):
                conn.execute(
                    """
                    INSERT INTO ebayListingFieldChanges
                        (shopId, ebayId, field, value, observedAt, source)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(shopId, ebayId, field, observedAt) DO NOTHING
                    """,
                    (int(shop_id), item_id, field, value, int(observed_at), source),
                )
                changed.append(field)
        price = fields.get("sale_price")
        if price is not None and str(price).strip():
            _upsert_metric(
                conn,
                int(shop_id),
                item_id,
                day_from_timestamp(observed_at),
                SALE_PRICE,
                str(price).strip(),
                OBSERVED,
                source,
                int(observed_at),
            )
    return {"changed": changed}


def record_supplier_offer(
    product_id: int,
    *,
    price: object = None,
    shipping: object = None,
    observed_at: int,
    source: str,
    database: str | Path = DATABASE,
) -> list[str]:
    """Keep supplier cost and shipping when they change. Availability stays in trackings."""

    initialize_performance_collection(database)
    if int(product_id) <= 0:
        raise PerformanceCollectionError("product is required")
    fields = {"supplier_price": price, "supplier_shipping": shipping}
    changed = []
    with sqlite3.connect(database) as conn:
        for field, raw_value in fields.items():
            if raw_value is None or not str(raw_value).strip():
                continue
            value = str(raw_value).strip()
            previous = conn.execute(
                """
                SELECT value FROM supplierOfferChanges
                WHERE productId=? AND field=?
                ORDER BY observedAt DESC LIMIT 1
                """,
                (int(product_id), field),
            ).fetchone()
            if previous is not None and previous[0] == value:
                continue
            conn.execute(
                """
                INSERT INTO supplierOfferChanges
                    (productId, field, value, observedAt, source)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(productId, field, observedAt) DO NOTHING
                """,
                (int(product_id), field, value, int(observed_at), source),
            )
            changed.append(field)
    return changed


def record_comparable_offer(
    shop_id: int,
    ebay_id: str,
    price: object,
    *,
    currency: str = "",
    observed_at: int,
    source: str,
    database: str | Path = DATABASE,
) -> None:
    initialize_performance_collection(database)
    value = str(price).strip()
    if int(shop_id) <= 0 or not str(ebay_id).strip() or not value:
        raise PerformanceCollectionError("shop, listing and price are required")
    with sqlite3.connect(database) as conn:
        conn.execute(
            """
            INSERT INTO ebayComparableOffers
                (shopId, ebayId, price, currency, observedAt, source)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (int(shop_id), str(ebay_id).strip(), value, currency, int(observed_at), source),
        )


def store_metric_day(
    shop_id: int,
    ebay_id: str,
    day: str,
    metric: str,
    value: object,
    *,
    quality: str,
    source: str,
    updated: int,
    database: str | Path = DATABASE,
) -> None:
    if quality not in QUALITIES:
        raise PerformanceCollectionError("unknown metric quality")
    if quality == OBSERVED and (value is None or not str(value).strip()):
        raise PerformanceCollectionError("an observed metric needs a value")
    if quality != OBSERVED:
        value = None
    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        _upsert_metric(
            conn,
            int(shop_id),
            str(ebay_id).strip(),
            day,
            metric,
            None if value is None else str(value).strip(),
            quality,
            source,
            int(updated),
        )


def store_traffic_report(
    shop_id: int,
    day: str,
    payload: dict,
    *,
    source: str = "ebay_analytics",
    updated: int,
    database: str | Path = DATABASE,
) -> int:
    rows = parse_traffic_report(payload)
    for row in rows:
        for metric in (IMPRESSIONS, VIEWS):
            quality, value = row[metric]
            store_metric_day(
                shop_id,
                row["ebay_id"],
                day,
                metric,
                value,
                quality=quality,
                source=source,
                updated=updated,
                database=database,
            )
    return len(rows)


def store_orders(
    shop_id: int,
    day: str,
    orders: list[dict],
    *,
    listing_ids: list[str] | None = None,
    source: str = "ebay_fulfillment",
    updated: int,
    database: str | Path = DATABASE,
) -> int:
    totals: dict[str, list] = {}
    for order in orders:
        for line in parse_order_lines(order):
            bucket = totals.setdefault(line["ebay_id"], [0, 0.0])
            bucket[0] += line["quantity"]
            bucket[1] += line["amount"]
    for ebay_id in listing_ids or []:
        totals.setdefault(ebay_id, [0, 0.0])
    rows = []
    for ebay_id, (quantity, amount) in totals.items():
        rows.append((int(shop_id), ebay_id, day, UNITS_SOLD, str(quantity), OBSERVED, source, int(updated)))
        rows.append((int(shop_id), ebay_id, day, SALES_AMOUNT, f"{amount:.2f}", OBSERVED, source, int(updated)))
    _store_metric_rows(rows, database)
    return len(totals)


def parse_traffic_report(payload: dict) -> list[dict]:
    header = payload.get("header") if isinstance(payload, dict) else None
    metrics = header.get("metrics") if isinstance(header, dict) else None
    keys = [str(item.get("key") or "") for item in metrics or []]
    parsed = []
    for record in payload.get("records") or []:
        dimensions = record.get("dimensionValues") or []
        ebay_id = str(dimensions[0].get("value") or "").strip() if dimensions else ""
        if not ebay_id:
            continue
        values = record.get("metricValues") or []
        row = {"ebay_id": ebay_id, IMPRESSIONS: (MISSING, None), VIEWS: (MISSING, None)}
        for key, metric in zip(keys, values):
            name = TRAFFIC_METRICS.get(key)
            if name is None or not isinstance(metric, dict):
                continue
            if metric.get("applicable") is False:
                row[name] = (MISSING, None)
            else:
                raw = metric.get("value")
                row[name] = (OBSERVED, None if raw is None else str(raw))
        parsed.append(row)
    return parsed


def parse_order_lines(order: dict) -> list[dict]:
    lines = []
    for item in order.get("lineItems") or []:
        ebay_id = str(item.get("legacyItemId") or "").strip()
        if not ebay_id:
            continue
        quantity = int(item.get("quantity") or 0)
        cost = item.get("lineItemCost") if isinstance(item.get("lineItemCost"), dict) else {}
        amount = float(cost.get("value") or 0)
        lines.append({"ebay_id": ebay_id, "quantity": quantity, "amount": amount})
    return lines


def fetch_traffic_report(client, marketplace_id: str, day: str, listing_ids: list[str] | None = None) -> dict:
    compact = day.replace("-", "")
    filters = [
        f"marketplace_ids:{{{marketplace_id}}}",
        f"date_range:[{compact}..{compact}]",
    ]
    if listing_ids:
        filters.append("listing_ids:{" + "|".join(listing_ids) + "}")
    return client.get_json(
        "/sell/analytics/v1/traffic_report",
        params={
            "dimension": "LISTING",
            "metric": "LISTING_IMPRESSION_TOTAL,LISTING_VIEWS_TOTAL",
            "filter": ",".join(filters),
        },
        marketplace_id=marketplace_id,
    )


def _traffic_groups(listings: list[tuple[str, str]]) -> dict[str, list[str]]:
    """Group a shop's listings by the marketplace stored on each listing.

    The shop account marketplace is not used. A marketplace with no current
    listing produces no call.
    """

    grouped: dict[str, list[str]] = {}
    for ebay_id, marketplace in listings:
        destination = str(marketplace or "").strip()
        if not destination:
            continue
        grouped.setdefault(destination, []).append(ebay_id)
    return grouped


def traffic_report_calls_for_shop(shop_id: int, database: str | Path = DATABASE) -> int:
    """Count ``getTrafficReport`` calls for marketplaces that currently have listings."""

    grouped = _traffic_groups(active_listing_ids(shop_id, database))
    return sum((len(listing_ids) + TRAFFIC_BATCH - 1) // TRAFFIC_BATCH for listing_ids in grouped.values())


def analytics_call_reserve(database: str | Path = DATABASE) -> int:
    """Reserve the daily calls of every enabled shop on the shared application quota.

    A shop without an enabled eBay account is not collected at 06:20 and adds
    nothing. The historical dispatcher and the quota report use this same figure.
    """

    from projects.seller_workspace.services.ebay.ebay_api_quota import (
        DAILY_ANALYTICS_CALL_RESERVE,
        reserve_covering,
    )

    try:
        with sqlite3.connect(database) as conn:
            rows = conn.execute(
                "SELECT shopId FROM shopEbayAccounts WHERE enabled=1 ORDER BY shopId"
            ).fetchall()
    except sqlite3.OperationalError:
        return DAILY_ANALYTICS_CALL_RESERVE
    measured = sum(traffic_report_calls_for_shop(int(row[0]), database) for row in rows)
    return reserve_covering(measured)


def active_listing_ids(shop_id: int, database: str | Path = DATABASE) -> list[tuple[str, str]]:
    """Return each active listing with its marketplace. The marketplace is empty when unknown."""

    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        try:
            rows = conn.execute(
                """
                SELECT ebayId, marketplaceId FROM ebayDiscoveredListings
                WHERE shopId=? AND remoteState='active'
                ORDER BY ebayId
                """,
                (int(shop_id),),
            ).fetchall()
            return [
                (str(ebay_id).strip(), str(marketplace or "").strip())
                for ebay_id, marketplace in rows
                if str(ebay_id or "").strip()
            ]
        except sqlite3.OperationalError:
            try:
                rows = conn.execute(
                    """
                    SELECT ebayId FROM ebayDiscoveredListings
                    WHERE shopId=? AND remoteState='active'
                    ORDER BY ebayId
                    """,
                    (int(shop_id),),
                ).fetchall()
            except sqlite3.OperationalError:
                return []
    return [(str(row[0]).strip(), "") for row in rows if str(row[0] or "").strip()]


def fetch_orders(client, day: str) -> list[dict]:
    orders = []
    offset = 0
    while True:
        payload = client.get_json(
            "/sell/fulfillment/v1/order",
            params={
                "filter": f"creationdate:[{day}T00:00:00.000Z..{day}T23:59:59.999Z]",
                "limit": 200,
                "offset": offset,
            },
        )
        page = payload.get("orders") if isinstance(payload, dict) else None
        if not isinstance(page, list) or not page:
            break
        orders.extend(page)
        total = int(payload.get("total") or 0)
        offset += len(page)
        if offset >= total or len(page) < 200:
            break
    return orders


def snapshot_known_state(*, observed_at: int, database: str | Path = DATABASE) -> dict:
    """Record the current sale price, listing content and supplier cost already stored locally."""

    initialize_performance_collection(database)
    moment = int(observed_at)
    day = day_from_timestamp(moment)
    with sqlite3.connect(database) as conn:
        try:
            listings = conn.execute("""
                SELECT shopId, ebayId, currentPrice, title, categoryId, categoryName, marketplaceId
                FROM ebayDiscoveredListings
                WHERE remoteState='active'
                """).fetchall()
        except sqlite3.OperationalError:
            listings = [(*row, "") for row in conn.execute("""
                    SELECT shopId, ebayId, currentPrice, title, categoryId, categoryName
                    FROM ebayDiscoveredListings
                    WHERE remoteState='active'
                    """)]
        listing_rates = {
            (int(shop_id), str(ebay_id)): str(rate).strip()
            for shop_id, ebay_id, rate in _rows_if_table(
                conn, "SELECT shopId, ebayId, advertisingRate FROM ebayListingAdvertisingRates"
            )
            if rate is not None and str(rate).strip()
        }
        market_rates = {
            (int(shop_id), str(marketplace).strip()): str(rate).strip()
            for shop_id, marketplace, rate in _rows_if_table(
                conn,
                "SELECT shopId, marketplaceId, defaultAdvertisingRate FROM ebayMarketplaceProfitSettings",
            )
            if rate is not None and str(rate).strip()
        }
        shop_rates = {
            int(shop_id): str(rate).strip()
            for shop_id, rate in _rows_if_table(
                conn, "SELECT shopId, defaultAdvertisingRate FROM ebayShopProfitSettings"
            )
            if rate is not None and str(rate).strip()
        }
        products = _rows_if_table(conn, "SELECT id, price FROM products")
        shipping = {
            int(product_id): value
            for product_id, value in _rows_if_table(
                conn,
                """
                SELECT productId, shippingPrice FROM supplierMonitorObservations
                WHERE shippingPrice IS NOT NULL
                ORDER BY observedAt
                """,
            )
        }
        known_fields = {
            (int(shop_id), ebay_id, field): value
            for shop_id, ebay_id, field, value in conn.execute(
                "SELECT shopId, ebayId, field, value FROM ebayListingFieldChanges ORDER BY observedAt"
            )
        }
        known_offers = {
            (int(product_id), field): value
            for product_id, field, value in conn.execute(
                "SELECT productId, field, value FROM supplierOfferChanges ORDER BY observedAt"
            )
        }
        field_rows = []
        metric_rows = []
        for shop_id, ebay_id, price, title, category_id, category_name, marketplace_id in listings:
            fields = {
                "sale_price": price,
                "title": title,
                "category_id": category_id,
                "category_name": category_name,
            }
            rate_key = (int(shop_id), str(ebay_id))
            if rate_key in listing_rates:
                fields["ad_rate"] = listing_rates[rate_key]
                rate_source = "ebay_listing"
            else:
                fields["ad_rate"] = market_rates.get(
                    (int(shop_id), str(marketplace_id or "").strip()),
                    shop_rates.get(int(shop_id)),
                )
                rate_source = "platform_fallback"
            for field, raw_value in fields.items():
                if raw_value is None or not str(raw_value).strip():
                    continue
                value = str(raw_value).strip()
                key = (int(shop_id), str(ebay_id), field)
                if known_fields.get(key) == value:
                    continue
                source = rate_source if field == "ad_rate" else "local_snapshot"
                field_rows.append((int(shop_id), str(ebay_id), field, value, moment, source))
            if price is not None and str(price).strip():
                metric_rows.append(
                    (
                        int(shop_id),
                        str(ebay_id),
                        day,
                        SALE_PRICE,
                        str(price).strip(),
                        OBSERVED,
                        "local_snapshot",
                        moment,
                    )
                )
            if fields.get("ad_rate"):
                metric_rows.append(
                    (
                        int(shop_id),
                        str(ebay_id),
                        day,
                        "ad_rate",
                        str(fields["ad_rate"]).strip(),
                        OBSERVED,
                        rate_source,
                        moment,
                    )
                )
        offer_rows = []
        for product_id, price in products:
            values = {"supplier_price": price, "supplier_shipping": shipping.get(int(product_id))}
            for field, raw_value in values.items():
                if raw_value is None or not str(raw_value).strip():
                    continue
                value = str(raw_value).strip()
                if known_offers.get((int(product_id), field)) == value:
                    continue
                offer_rows.append((int(product_id), field, value, moment, "local_snapshot"))
        conn.executemany(
            """
            INSERT INTO ebayListingFieldChanges
                (shopId, ebayId, field, value, observedAt, source)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(shopId, ebayId, field, observedAt) DO NOTHING
            """,
            field_rows,
        )
        conn.executemany(
            """
            INSERT INTO ebayListingMetricDays
                (shopId, ebayId, day, metric, value, quality, source, updated)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(shopId, ebayId, day, metric) DO UPDATE SET
                value=excluded.value, quality=excluded.quality,
                source=excluded.source, updated=excluded.updated
            """,
            metric_rows,
        )
        conn.executemany(
            """
            INSERT INTO supplierOfferChanges
                (productId, field, value, observedAt, source)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(productId, field, observedAt) DO NOTHING
            """,
            offer_rows,
        )
    return {"listings": len(listings), "products": len(products)}


def collect_shop_day(
    shop_id: int,
    day: str,
    client,
    marketplace_id: str,
    *,
    updated: int,
    database: str | Path = DATABASE,
) -> dict:
    """Read one day of traffic and orders for the shop's active listings.

    Each call uses the marketplace stored on the listings. The shop account
    marketplace is not consulted. A listing absent from a successful report is
    stored as missing. It is not stored as zero. A completed order read stores
    zero sales for the others.
    """

    result = {"traffic": 0, "sales": 0, "errors": [], "trafficCalls": 0}
    listings = active_listing_ids(shop_id, database)
    listing_ids = [ebay_id for ebay_id, _marketplace in listings]
    grouped = _traffic_groups(listings)
    reported: dict[str, dict] = {}
    failed: set[str] = set()
    rate_limited = False
    for market, market_ids in grouped.items():
        if not market_ids:
            continue
        batches = [market_ids[start : start + TRAFFIC_BATCH] for start in range(0, len(market_ids), TRAFFIC_BATCH)]
        for batch in batches:
            try:
                payload = fetch_traffic_report(client, market, day, batch or None)
            except Exception as exc:
                result["trafficCalls"] += 1
                result["errors"].append(f"traffic {market}: {exc}")
                failed.update(batch)
                if _is_rate_limit_error(str(exc)) or getattr(exc, "status_code", None) == 429:
                    result["rateLimited"] = True
                    retry_after = getattr(exc, "retry_after_seconds", None)
                    if retry_after is not None:
                        result["retryAfter"] = int(retry_after)
                    rate_limited = True
                    break
                continue
            result["trafficCalls"] += 1
            for row in parse_traffic_report(payload):
                reported[row["ebay_id"]] = row
        if rate_limited:
            break
    if reported or (listing_ids and len(failed) < len(listing_ids)):
        rows = []
        for ebay_id, row in reported.items():
            for metric in (IMPRESSIONS, VIEWS):
                quality, value = row[metric]
                rows.append((int(shop_id), ebay_id, day, metric, value, quality, "ebay_analytics", int(updated)))
        for ebay_id in listing_ids:
            if ebay_id in reported or ebay_id in failed:
                continue
            for metric in (IMPRESSIONS, VIEWS):
                rows.append((int(shop_id), ebay_id, day, metric, None, MISSING, "ebay_analytics", int(updated)))
        _store_metric_rows(rows, database)
        result["traffic"] = len({row[1] for row in rows})
    try:
        orders = fetch_orders(client, day)
        result["sales"] = store_orders(
            shop_id,
            day,
            orders,
            listing_ids=listing_ids,
            updated=updated,
            database=database,
        )
    except Exception as exc:
        result["errors"].append(f"orders: {exc}")
    return result


def collect_ad_spend(
    shop_id: int,
    day: str,
    client,
    fallback_marketplace: str,
    *,
    updated: int,
    database: str | Path = DATABASE,
) -> dict:
    """Request Promoted Listings spend for one day.

    The marketplaces are those of the shop's current listings. Only fees present
    in a completed report are stored. A listing left out of the file stays
    absent. A report that is not ready yet is polled later.
    """

    result = {"ads": 0, "pending": 0, "errors": []}
    grouped = _traffic_groups(active_listing_ids(shop_id, database))
    for market, listing_ids in grouped.items():
        for start in range(0, len(listing_ids), AD_REPORT_BATCH):
            batch = listing_ids[start : start + AD_REPORT_BATCH]
            outcome = _advance_ad_report(
                int(shop_id),
                day,
                market,
                str(start // AD_REPORT_BATCH),
                batch,
                client,
                updated=int(updated),
                database=database,
                create=True,
            )
            result["ads"] += outcome["stored"]
            result["pending"] += outcome["pending"]
            result["errors"].extend(outcome["errors"])
    return result


def run_due_ad_report(now: int | None = None, database: str | Path = DATABASE) -> dict | None:
    """Poll or recreate one due advertising report."""

    current = int(time.time()) if now is None else int(now)
    claimed = _claim_due_ad_report(current, database)
    if claimed is None:
        return None
    try:
        from projects.seller_workspace.services.ebay.accounts import get_valid_access_token
        from projects.seller_workspace.services.ebay.listing.marketing_client import EbayMarketingClient

        client = EbayMarketingClient(
            lambda force_refresh, shop_id=claimed["shopId"]: get_valid_access_token(
                shop_id,
                force_refresh=force_refresh,
                database=None if database == DATABASE else str(database),
            )
        )
        outcome = _advance_ad_report(
            claimed["shopId"],
            claimed["day"],
            claimed["marketplaceId"],
            claimed["batchKey"],
            claimed["listingIds"],
            client,
            updated=current,
            database=database,
            create=claimed["status"] != "awaiting",
        )
    except Exception as exc:
        outcome = _schedule_ad_failure(
            claimed["shopId"],
            claimed["day"],
            claimed["marketplaceId"],
            claimed["batchKey"],
            claimed["listingIds"],
            claimed["reportTaskId"],
            str(exc),
            now=current,
            database=database,
        )
    return {
        "shopId": claimed["shopId"],
        "day": claimed["day"],
        "marketplaceId": claimed["marketplaceId"],
        **outcome,
    }


def parse_ad_fee_report(text: str, day: str) -> dict[str, str]:
    """Sum ``ad_fees`` for one day. A blank fee is skipped, never stored as zero."""

    reader = csv.reader(io.StringIO(text), delimiter="\t")
    rows = list(reader)
    if not rows:
        return {}
    header = [cell.strip().casefold() for cell in rows[0]]
    listing_col = _column(header, "listing_id", "listingid")
    fee_col = _column(header, "ad_fees", "adfees")
    day_col = _column(header, "day")
    if listing_col is None or fee_col is None:
        raise PerformanceCollectionError("ad report has no listing_id or ad_fees column")
    wanted = day.replace("-", "")
    totals: dict[str, Decimal] = {}
    for cells in rows[1:]:
        if max(listing_col, fee_col) >= len(cells):
            continue
        ebay_id = cells[listing_col].strip()
        if not ebay_id:
            continue
        if day_col is not None and day_col < len(cells) and cells[day_col].strip():
            if cells[day_col].strip().replace("-", "")[:8] != wanted:
                continue
        amount = _parse_money(cells[fee_col])
        if amount is None:
            continue
        totals[ebay_id] = totals.get(ebay_id, Decimal("0")) + amount
    return {ebay_id: f"{amount:.2f}" for ebay_id, amount in totals.items()}


def _is_rate_limit_error(message: str) -> bool:
    text = message.casefold()
    return "http 429" in text or "error 2001" in text or " 429:" in text


def _is_authorization_error(message: str) -> bool:
    text = message.casefold()
    return "http 401" in text or "http 403" in text


def finish_performance_collection(
    shop_id: int,
    day: str,
    marketplace_id: str,
    errors: list[str],
    *,
    summary: dict | None = None,
    now: int,
    database: str | Path = DATABASE,
) -> dict:
    """Record one collection. A quota refusal does not spend the four technical retries.

    Technical failures still wait 5, 10, 15 and 30 minutes. A later technical
    failure is audited and left without a new retry. Nothing is stored as zero
    because a call failed.
    """

    from projects.seller_workspace.services.ebay.ebay_api_quota import (
        clear_backfill_pause,
        remember_authorization_failure,
        remember_rate_limit,
    )

    report = summary or {}
    messages = [str(item).strip() for item in errors if str(item).strip()]
    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        previous = conn.execute(
            "SELECT attemptIndex, callCount FROM ebayListingPerformanceRetries WHERE shopId=? AND day=?",
            (int(shop_id), day),
        ).fetchone()
        attempt = 0 if previous is None else int(previous[0])
        call_count = (0 if previous is None else int(previous[1] or 0)) + 1
        rate_limited = bool(report.get("rateLimited")) or any(_is_rate_limit_error(item) for item in messages)
        unauthorized = any(_is_authorization_error(item) for item in messages)
        http_status = None
        quota_status = ""
        retry_after = report.get("retryAfter")
        if rate_limited:
            retry_after = report.get("retryAfter")
            next_retry_at = remember_rate_limit(
                int(shop_id),
                now=int(now),
                retry_after=None if retry_after is None else int(retry_after),
                database=database,
            )
            status = "pending"
            kind = "rate_limited"
            last_error = "; ".join(messages)[:500]
            http_status = 429
            quota_status = "EXHAUSTED_OR_RATE_LIMITED"
        elif unauthorized:
            next_retry_at = remember_authorization_failure(int(shop_id), now=int(now), database=database)
            status = "pending"
            kind = "authorization"
            last_error = "; ".join(messages)[:500]
        elif messages:
            attempt += 1
            if attempt > len(PERFORMANCE_RETRY_DELAYS_SECONDS):
                status = "exhausted"
                next_retry_at = None
            else:
                status = "pending"
                next_retry_at = int(now) + PERFORMANCE_RETRY_DELAYS_SECONDS[attempt - 1]
            kind = status
            last_error = "; ".join(messages)[:500]
        else:
            status = "succeeded"
            next_retry_at = None
            kind = status
            last_error = ""
            clear_backfill_pause(database, now=int(now))
        conn.execute(
            """
            INSERT INTO ebayListingPerformanceRetries (
                shopId, day, marketplaceId, attemptIndex, callCount, nextRetryAt, status, lastError, updated
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(shopId, day) DO UPDATE SET
                marketplaceId=excluded.marketplaceId,
                attemptIndex=excluded.attemptIndex,
                callCount=excluded.callCount,
                nextRetryAt=excluded.nextRetryAt,
                status=excluded.status,
                lastError=excluded.lastError,
                updated=excluded.updated
            """,
            (int(shop_id), day, marketplace_id, attempt, call_count, next_retry_at, status, last_error, int(now)),
        )
    outcome = {
        "shopId": int(shop_id),
        "day": day,
        "status": status,
        "kind": kind,
        "attempt": attempt,
        "failureCount": attempt,
        "callCount": call_count,
        "nextRetryAt": next_retry_at,
        "httpStatus": http_status,
        "retryAfter": None if retry_after is None else int(retry_after),
        "quotaStatus": quota_status,
    }
    _record_performance_activity(
        shop_id,
        day,
        marketplace_id,
        outcome,
        messages,
        summary or {},
        now=int(now),
        database=database,
    )
    return outcome


def claim_due_performance_retry(now: int, database: str | Path = DATABASE) -> dict | None:
    """Claim the oldest due day. A run left running for 15 minutes is reclaimed."""

    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            """
            UPDATE ebayListingPerformanceRetries
            SET status='pending', updated=?
            WHERE status='running' AND updated < ?
            """,
            (int(now), int(now) - 15 * 60),
        )
        row = conn.execute(
            """
            SELECT shopId, day, marketplaceId, attemptIndex
            FROM ebayListingPerformanceRetries
            WHERE status='pending' AND nextRetryAt IS NOT NULL AND nextRetryAt <= ?
            ORDER BY CASE WHEN day=? THEN 0 ELSE 1 END, nextRetryAt, day
            LIMIT 1
            """,
            (int(now), _utc_yesterday(now)),
        ).fetchone()
        if row is None:
            return None
        updated = conn.execute(
            """
            UPDATE ebayListingPerformanceRetries
            SET status='running', updated=?
            WHERE shopId=? AND day=? AND status='pending'
            """,
            (int(now), row[0], row[1]),
        )
        if updated.rowcount != 1:
            return None
    return {
        "shopId": int(row[0]),
        "day": row[1],
        "marketplaceId": row[2],
        "attempt": int(row[3]),
    }


def _utc_yesterday(now: int) -> str:
    return (datetime.fromtimestamp(int(now), timezone.utc).date() - timedelta(days=1)).isoformat()


def _pending_performance_days(database: str | Path) -> int:
    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        return int(
            conn.execute(
                "SELECT COUNT(*) FROM ebayListingPerformanceRetries WHERE status='pending'"
            ).fetchone()[0]
        )


def run_due_performance_retry(now: int | None = None, database: str | Path = DATABASE) -> dict | None:
    """Run one due day when the analytics quota can afford it.

    The 06:20 collection does not use this function. A historical day waits
    when the quota is unknown, exhausted, or inside the reserve kept for that
    daily collection. HTTP 429 never starts the next day.
    """

    from projects.seller_workspace.services.ebay.ebay_api_quota import (
        TrafficQuota,
        analytics_collection_lock,
        backfill_pause,
        evaluate_backfill,
        note_traffic_calls,
        read_traffic_quota,
        resume_epoch,
        save_quota_observation,
        set_backfill_pause,
        within_daily_priority_window,
    )

    current = int(time.time()) if now is None else int(now)
    pause = backfill_pause(current, database)
    if pause is not None:
        return {
            "shopId": None,
            "day": None,
            "status": "suspended",
            "reason": pause["reason"],
            "nextRetryAt": pause["pausedUntil"],
        }
    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            """
            UPDATE ebayListingPerformanceRetries
            SET status='pending', updated=?
            WHERE status='running' AND updated < ?
            """,
            (current, current - 15 * 60),
        )
        row = conn.execute(
            """
            SELECT shopId, day
            FROM ebayListingPerformanceRetries
            WHERE status='pending' AND nextRetryAt IS NOT NULL AND nextRetryAt <= ?
            ORDER BY CASE WHEN day=? THEN 0 ELSE 1 END, nextRetryAt, day
            LIMIT 1
            """,
            (current, _utc_yesterday(current)),
        ).fetchone()
    if row is None:
        return None
    shop_id, day = int(row[0]), row[1]
    if within_daily_priority_window(current):
        return {
            "shopId": shop_id,
            "day": day,
            "status": "deferred",
            "reason": "daily collection has priority",
        }
    reserve = 0 if day == _utc_yesterday(current) else analytics_call_reserve(database)
    calls_needed = traffic_report_calls_for_shop(shop_id, database)
    with analytics_collection_lock(blocking=False) as held:
        if not held:
            return {
                "shopId": shop_id,
                "day": day,
                "status": "deferred",
                "reason": "another collection is using the analytics quota",
            }
        try:
            quota = read_traffic_quota()
        except Exception as exc:
            quota = TrafficQuota(state="UNKNOWN", reason=str(exc)[:200])
        decision = evaluate_backfill(quota, calls_needed, reserve=reserve)
        save_quota_observation(
            quota,
            decision,
            calls_for_one_day=calls_needed,
            pending_days=_pending_performance_days(database),
            now=current,
            database=database,
        )
        if decision["action"] != "allow":
            until = resume_epoch(decision.get("resume_at"), current)
            set_backfill_pause(until, str(decision["reason"]), now=current, database=database)
            return {
                "shopId": shop_id,
                "day": day,
                "status": "deferred" if decision["action"] == "defer" else "suspended",
                "reason": decision["reason"],
                "remaining": decision.get("remaining"),
                "resetAt": decision.get("resume_at") or "",
                "nextRetryAt": until,
            }
        claimed = claim_due_performance_retry(current, database)
        if claimed is None:
            return None
        summary = {"traffic": 0, "sales": 0, "errors": [], "trafficCalls": 0}
        try:
            from projects.seller_workspace.services.ebay.accounts import get_valid_access_token
            from projects.seller_workspace.services.ebay.rest_client import EbayRestClient

            client = EbayRestClient(
                lambda force_refresh, shop_id=claimed["shopId"]: get_valid_access_token(
                    shop_id,
                    force_refresh=force_refresh,
                    database=None if database == DATABASE else str(database),
                )
            )
            summary = collect_shop_day(
                claimed["shopId"],
                claimed["day"],
                client,
                claimed["marketplaceId"],
                updated=current,
                database=database,
            )
            errors = list(summary["errors"])
        except Exception as exc:
            errors = [str(exc)]
            summary = {"traffic": 0, "sales": 0, "errors": errors, "trafficCalls": 0}
        role = "daily" if claimed["day"] == _utc_yesterday(current) else "backfill"
        note_traffic_calls(role, int(summary.get("trafficCalls") or 0), now=current, database=database)
        return finish_performance_collection(
            claimed["shopId"],
            claimed["day"],
            claimed["marketplaceId"],
            errors,
            summary=summary,
            now=current,
            database=database,
        )


def enqueue_incomplete_performance_days(
    shop_id: int,
    marketplace_id: str,
    start: str,
    end: str,
    *,
    now: int,
    database: str | Path = DATABASE,
) -> list[str]:
    """Queue days whose impression series does not cover every active listing.

    The first day waits 5 minutes. Each following day waits 5 minutes more,
    so the five-minute dispatcher never starts them together.
    """

    initialize_performance_collection(database)
    active = len(active_listing_ids(shop_id, database))
    if active <= 0:
        return []
    first = date.fromisoformat(start)
    last = date.fromisoformat(end)
    if last < first:
        raise PerformanceCollectionError("performance day range ends before it starts")
    queued: list[str] = []
    cursor = first
    with sqlite3.connect(database) as conn:
        while cursor <= last:
            day = cursor.isoformat()
            cursor += timedelta(days=1)
            covered = conn.execute(
                """
                SELECT COUNT(*) FROM ebayListingMetricDays
                WHERE shopId=? AND day=? AND metric=?
                """,
                (int(shop_id), day, IMPRESSIONS),
            ).fetchone()[0]
            if int(covered) >= active:
                continue
            existing = conn.execute(
                "SELECT status FROM ebayListingPerformanceRetries WHERE shopId=? AND day=?",
                (int(shop_id), day),
            ).fetchone()
            if existing is not None:
                continue
            next_retry_at = int(now) + PERFORMANCE_RETRY_DELAYS_SECONDS[0] + len(queued) * 5 * 60
            conn.execute(
                """
                INSERT INTO ebayListingPerformanceRetries (
                    shopId, day, marketplaceId, attemptIndex, nextRetryAt, status, lastError, updated
                ) VALUES (?, ?, ?, 1, ?, 'pending', ?, ?)
                """,
                (int(shop_id), day, marketplace_id, next_retry_at, "traffic incomplete", int(now)),
            )
            queued.append(day)
    for offset, day in enumerate(queued):
        _record_performance_activity(
            shop_id,
            day,
            marketplace_id,
            {
                "status": "pending",
                "attempt": 1,
                "nextRetryAt": int(now) + PERFORMANCE_RETRY_DELAYS_SECONDS[0] + offset * 5 * 60,
            },
            ["traffic incomplete"],
            {},
            now=int(now),
            action="daily_collection_scheduled",
            database=database,
        )
    return queued


def _record_performance_activity(
    shop_id: int,
    day: str,
    marketplace_id: str,
    outcome: dict,
    errors: list[str],
    summary: dict,
    *,
    now: int,
    action: str = "daily_collection",
    database: str | Path,
) -> None:
    from projects.seller_workspace.services.ebay.activity import record_activity_event

    status = str(outcome["status"])
    kind = str(outcome.get("kind") or status)
    titles = {
        "succeeded": "Relevé quotidien enregistré",
        "pending": "Relevé quotidien à reprendre",
        "exhausted": "Relevé quotidien non récupéré",
        "rate_limited": "Relevé suspendu : quota eBay",
        "authorization": "Relevé suspendu : autorisation eBay",
    }
    record_activity_event(
        int(shop_id),
        "error" if kind in {"exhausted", "authorization"} else "sync",
        action,
        titles.get(kind, "Relevé quotidien"),
        subject_type="shop_day",
        subject_id=day,
        marketplace_id=marketplace_id,
        source="listing_performance",
        outcome="success" if status == "succeeded" else "error",
        details={
            "day": day,
            "attempt": outcome["attempt"],
            "callCount": outcome.get("callCount"),
            "kind": kind,
            "nextRetryAt": outcome["nextRetryAt"],
            "httpStatus": outcome.get("httpStatus"),
            "retryAfter": outcome.get("retryAfter"),
            "quotaStatus": outcome.get("quotaStatus") or "",
            "nextAttemptAt": outcome["nextRetryAt"],
            "errors": errors[:8],
            "traffic": summary.get("traffic"),
            "sales": summary.get("sales"),
        },
        source_key=(
            f"listing_performance:{shop_id}:{day}:{action}:"
            f"{outcome.get('callCount')}:{outcome['attempt']}:{kind}:{now}"
        ),
        created_at=now,
        database=database,
    )


def _advance_ad_report(
    shop_id: int,
    day: str,
    marketplace_id: str,
    batch_key: str,
    listing_ids: list[str],
    client,
    *,
    updated: int,
    database: str | Path,
    create: bool,
) -> dict:
    initialize_performance_collection(database)
    row = _ad_task(shop_id, day, marketplace_id, batch_key, database)
    if row is not None and row["status"] in {"succeeded", "exhausted"}:
        return {"stored": 0, "pending": 0, "errors": [], "status": row["status"]}
    if (
        row is not None
        and row["status"] in {"awaiting", "retry", "running"}
        and row["nextRetryAt"] is not None
        and int(row["nextRetryAt"]) > int(updated)
    ):
        return {
            "stored": 0,
            "pending": int(row["status"] == "awaiting"),
            "errors": [],
            "status": row["status"],
        }
    task_id = "" if row is None else str(row["reportTaskId"] or "")
    if not task_id:
        if not create:
            return _schedule_ad_failure(
                shop_id,
                day,
                marketplace_id,
                batch_key,
                listing_ids,
                "",
                "advertising report task is missing",
                now=updated,
                database=database,
            )
        try:
            task_id = str(client.create_cps_listing_report(marketplace_id, day, listing_ids))
        except Exception as exc:
            return _schedule_ad_failure(
                shop_id,
                day,
                marketplace_id,
                batch_key,
                listing_ids,
                "",
                str(exc),
                now=updated,
                database=database,
            )
        _save_ad_task(
            shop_id,
            day,
            marketplace_id,
            batch_key,
            task_id,
            listing_ids,
            attempt=0 if row is None else int(row["attemptIndex"]),
            next_retry_at=int(updated),
            status="awaiting",
            last_error="",
            updated=updated,
            database=database,
        )
        _record_ad_activity(
            shop_id,
            day,
            marketplace_id,
            "awaiting",
            "Rapport publicitaire demandé",
            batch_key,
            updated,
            database,
        )
    try:
        payload = client.get_report_task(marketplace_id, task_id)
    except Exception as exc:
        return _schedule_ad_failure(
            shop_id,
            day,
            marketplace_id,
            batch_key,
            listing_ids,
            task_id,
            str(exc),
            now=updated,
            database=database,
        )
    report_status = str(payload.get("reportTaskStatus") or "").strip().upper()
    if report_status in {"PENDING", "IN_PROCESS", "IN_PROGRESS"}:
        _save_ad_task(
            shop_id,
            day,
            marketplace_id,
            batch_key,
            task_id,
            listing_ids,
            attempt=0 if row is None else int(row["attemptIndex"]),
            next_retry_at=int(updated) + 5 * 60,
            status="awaiting",
            last_error="",
            updated=updated,
            database=database,
        )
        return {"stored": 0, "pending": 1, "errors": [], "status": "awaiting"}
    if report_status != "SUCCESS":
        message = str(payload.get("reportTaskStatusMessage") or report_status or "report failed")
        return _schedule_ad_failure(
            shop_id,
            day,
            marketplace_id,
            batch_key,
            listing_ids,
            "",
            message,
            now=updated,
            database=database,
        )
    report_id = str(payload.get("reportId") or "").strip()
    if not report_id:
        matched = re.search(r"/ad_report/([^/?#]+)", str(payload.get("reportHref") or ""))
        report_id = matched.group(1) if matched else ""
    if not report_id:
        return _schedule_ad_failure(
            shop_id,
            day,
            marketplace_id,
            batch_key,
            listing_ids,
            "",
            "completed advertising report has no reportId",
            now=updated,
            database=database,
        )
    try:
        fees = parse_ad_fee_report(_gunzip_text(client.download_ad_report(marketplace_id, report_id)), day)
    except Exception as exc:
        return _schedule_ad_failure(
            shop_id,
            day,
            marketplace_id,
            batch_key,
            listing_ids,
            task_id,
            str(exc),
            now=updated,
            database=database,
        )
    _store_metric_rows(
        [
            (int(shop_id), ebay_id, day, AD_SPEND, amount, OBSERVED, "ebay_marketing", int(updated))
            for ebay_id, amount in fees.items()
        ],
        database,
    )
    _save_ad_task(
        shop_id,
        day,
        marketplace_id,
        batch_key,
        task_id,
        listing_ids,
        attempt=0 if row is None else int(row["attemptIndex"]),
        next_retry_at=None,
        status="succeeded",
        last_error="",
        updated=updated,
        database=database,
    )
    _record_ad_activity(
        shop_id,
        day,
        marketplace_id,
        "succeeded",
        "Dépense publicitaire enregistrée",
        batch_key,
        updated,
        database,
        details={"listings": len(fees)},
    )
    return {"stored": len(fees), "pending": 0, "errors": [], "status": "succeeded"}


def _claim_due_ad_report(now: int, database: str | Path) -> dict | None:
    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            """
            UPDATE ebayListingAdReportTasks
            SET status='awaiting', updated=?
            WHERE status='running' AND reportTaskId<>'' AND updated < ?
            """,
            (int(now), int(now) - 15 * 60),
        )
        conn.execute(
            """
            UPDATE ebayListingAdReportTasks
            SET status='retry', updated=?
            WHERE status='running' AND reportTaskId='' AND updated < ?
            """,
            (int(now), int(now) - 15 * 60),
        )
        row = conn.execute(
            """
            SELECT shopId, day, marketplaceId, batchKey, reportTaskId, listingIdsJson, status
            FROM ebayListingAdReportTasks
            WHERE status IN ('awaiting', 'retry') AND nextRetryAt IS NOT NULL AND nextRetryAt <= ?
            ORDER BY nextRetryAt, day, batchKey
            LIMIT 1
            """,
            (int(now),),
        ).fetchone()
        if row is None:
            return None
        updated = conn.execute(
            """
            UPDATE ebayListingAdReportTasks
            SET status='running', updated=?
            WHERE shopId=? AND day=? AND marketplaceId=? AND batchKey=?
              AND status IN ('awaiting', 'retry')
            """,
            (int(now), row[0], row[1], row[2], row[3]),
        )
        if updated.rowcount != 1:
            return None
    return {
        "shopId": int(row[0]),
        "day": row[1],
        "marketplaceId": row[2],
        "batchKey": row[3],
        "reportTaskId": row[4],
        "listingIds": json.loads(row[5] or "[]"),
        "status": row[6],
    }


def _schedule_ad_failure(
    shop_id: int,
    day: str,
    marketplace_id: str,
    batch_key: str,
    listing_ids: list[str],
    report_task_id: str,
    message: str,
    *,
    now: int,
    database: str | Path,
) -> dict:
    initialize_performance_collection(database)
    previous = _ad_task(shop_id, day, marketplace_id, batch_key, database)
    attempt = (0 if previous is None else int(previous["attemptIndex"])) + 1
    if attempt > len(PERFORMANCE_RETRY_DELAYS_SECONDS):
        status = "exhausted"
        next_retry_at = None
        _record_ad_activity(
            shop_id,
            day,
            marketplace_id,
            "exhausted",
            "Rapport publicitaire non récupéré",
            batch_key,
            now,
            database,
            details={"error": message[:300]},
        )
    else:
        status = "retry"
        next_retry_at = int(now) + PERFORMANCE_RETRY_DELAYS_SECONDS[attempt - 1]
    _save_ad_task(
        shop_id,
        day,
        marketplace_id,
        batch_key,
        report_task_id,
        listing_ids,
        attempt=attempt,
        next_retry_at=next_retry_at,
        status=status,
        last_error=message[:500],
        updated=now,
        database=database,
    )
    return {
        "stored": 0,
        "pending": 0,
        "errors": [f"ads {marketplace_id}: {message}"],
        "status": status,
    }


def _ad_task(shop_id: int, day: str, marketplace_id: str, batch_key: str, database: str | Path):
    with sqlite3.connect(database) as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute(
            """
            SELECT * FROM ebayListingAdReportTasks
            WHERE shopId=? AND day=? AND marketplaceId=? AND batchKey=?
            """,
            (int(shop_id), day, marketplace_id, batch_key),
        ).fetchone()


def _save_ad_task(
    shop_id,
    day,
    marketplace_id,
    batch_key,
    report_task_id,
    listing_ids,
    *,
    attempt,
    next_retry_at,
    status,
    last_error,
    updated,
    database,
) -> None:
    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            """
            INSERT INTO ebayListingAdReportTasks (
                shopId, day, marketplaceId, batchKey, reportTaskId, listingIdsJson,
                attemptIndex, nextRetryAt, status, lastError, updated
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(shopId, day, marketplaceId, batchKey) DO UPDATE SET
                reportTaskId=excluded.reportTaskId,
                listingIdsJson=excluded.listingIdsJson,
                attemptIndex=excluded.attemptIndex,
                nextRetryAt=excluded.nextRetryAt,
                status=excluded.status,
                lastError=excluded.lastError,
                updated=excluded.updated
            """,
            (
                int(shop_id),
                day,
                marketplace_id,
                batch_key,
                report_task_id,
                json.dumps(list(listing_ids)),
                int(attempt),
                next_retry_at,
                status,
                last_error,
                int(updated),
            ),
        )


def _record_ad_activity(
    shop_id,
    day,
    marketplace_id,
    status,
    title,
    batch_key,
    now,
    database,
    details=None,
) -> None:
    from projects.seller_workspace.services.ebay.activity import record_activity_event

    record_activity_event(
        int(shop_id),
        "error" if status == "exhausted" else "sync",
        "daily_ad_spend",
        title,
        subject_type="shop_day",
        subject_id=day,
        marketplace_id=marketplace_id,
        source="listing_performance",
        outcome="success" if status == "succeeded" else "error",
        details=details or {"day": day, "batch": batch_key, "status": status},
        source_key=f"listing_ad:{shop_id}:{day}:{marketplace_id}:{batch_key}:{status}:{now}",
        created_at=int(now),
        database=database,
    )


def _column(header: list[str], *names: str) -> int | None:
    for name in names:
        if name in header:
            return header.index(name)
    return None


def _parse_money(raw: str) -> Decimal | None:
    match = re.search(r"-?\d+(?:[.,]\d+)?", str(raw or "").replace(" ", ""))
    if not match:
        return None
    return Decimal(match.group(0).replace(",", "."))


def _gunzip_text(payload: bytes) -> str:
    data = payload or b""
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    return data.decode("utf-8-sig")


def _store_metric_rows(rows: list[tuple], database: str | Path) -> None:
    if not rows:
        return
    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        conn.executemany(
            """
            INSERT INTO ebayListingMetricDays
                (shopId, ebayId, day, metric, value, quality, source, updated)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(shopId, ebayId, day, metric) DO UPDATE SET
                value=excluded.value, quality=excluded.quality,
                source=excluded.source, updated=excluded.updated
            """,
            rows,
        )


def _rows_if_table(conn, query: str) -> list:
    try:
        return conn.execute(query).fetchall()
    except sqlite3.OperationalError:
        return []


def _changed(conn, shop_id: int, ebay_id: str, field: str, value: str) -> bool:
    previous = conn.execute(
        """
        SELECT value FROM ebayListingFieldChanges
        WHERE shopId=? AND ebayId=? AND field=?
        ORDER BY observedAt DESC LIMIT 1
        """,
        (int(shop_id), ebay_id, field),
    ).fetchone()
    return previous is None or previous[0] != value


def _upsert_metric(conn, shop_id, ebay_id, day, metric, value, quality, source, updated) -> None:
    conn.execute(
        """
        INSERT INTO ebayListingMetricDays
            (shopId, ebayId, day, metric, value, quality, source, updated)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(shopId, ebayId, day, metric) DO UPDATE SET
            value=excluded.value, quality=excluded.quality,
            source=excluded.source, updated=excluded.updated
        """,
        (shop_id, ebay_id, day, metric, value, quality, source, updated),
    )
