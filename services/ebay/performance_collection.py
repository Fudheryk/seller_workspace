"""Dated listing series on top of the existing Seller Workspace database.

Supplier availability stays in ``trackings``. This module stores the series
that the current tables do not keep: daily traffic and sales, sale-price
snapshots, and field changes for price, content and supplier cost.
A missing observation is stored as missing. It is never written as zero.
"""

from __future__ import annotations

import time
from datetime import date, datetime, timedelta, timezone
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
    }
)
SUPPLIER_FIELDS = frozenset({"supplier_price", "supplier_shipping"})
TRAFFIC_BATCH = 200
TRAFFIC_MARKETPLACES = ("EBAY_DE", "EBAY_FR", "EBAY_GB", "EBAY_US")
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
    nextRetryAt INTEGER,
    status TEXT NOT NULL,
    lastError TEXT NOT NULL DEFAULT '',
    updated INTEGER NOT NULL,
    PRIMARY KEY (shopId, day)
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
        listings = conn.execute("""
            SELECT shopId, ebayId, currentPrice, title, categoryId, categoryName
            FROM ebayDiscoveredListings
            WHERE remoteState='active'
            """).fetchall()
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
        for shop_id, ebay_id, price, title, category_id, category_name in listings:
            fields = {
                "sale_price": price,
                "title": title,
                "category_id": category_id,
                "category_name": category_name,
            }
            for field, raw_value in fields.items():
                if raw_value is None or not str(raw_value).strip():
                    continue
                value = str(raw_value).strip()
                key = (int(shop_id), str(ebay_id), field)
                if known_fields.get(key) == value:
                    continue
                field_rows.append((int(shop_id), str(ebay_id), field, value, moment, "local_snapshot"))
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
    """Read one day of traffic and orders for every active listing.

    A listing absent from a successful report is stored as missing. It is not
    stored as zero. A completed order read stores zero sales for the others.
    """

    result = {"traffic": 0, "sales": 0, "errors": []}
    listings = active_listing_ids(shop_id, database)
    listing_ids = [ebay_id for ebay_id, _marketplace in listings]
    grouped = {code: [] for code in TRAFFIC_MARKETPLACES}
    for ebay_id, marketplace in listings:
        destination = marketplace if marketplace in grouped else marketplace_id
        grouped.setdefault(destination, []).append(ebay_id)
    reported: dict[str, dict] = {}
    failed: set[str] = set()
    for market, market_ids in grouped.items():
        batches = [market_ids[start : start + TRAFFIC_BATCH] for start in range(0, len(market_ids), TRAFFIC_BATCH)]
        if not batches:
            batches = [[]]
        for batch in batches:
            try:
                payload = fetch_traffic_report(client, market, day, batch or None)
            except Exception as exc:
                result["errors"].append(f"traffic {market}: {exc}")
                failed.update(batch)
                continue
            for row in parse_traffic_report(payload):
                reported[row["ebay_id"]] = row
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
    """Record one daily collection and schedule the next retry after a failure.

    The delays are 5, 10, 15 and 30 minutes. A later failure is audited and
    left without a new retry. Nothing is stored as zero because a call failed.
    """

    messages = [str(item).strip() for item in errors if str(item).strip()]
    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        previous = conn.execute(
            "SELECT attemptIndex FROM ebayListingPerformanceRetries WHERE shopId=? AND day=?",
            (int(shop_id), day),
        ).fetchone()
        if messages:
            attempt = (0 if previous is None else int(previous[0])) + 1
            if attempt > len(PERFORMANCE_RETRY_DELAYS_SECONDS):
                status = "exhausted"
                next_retry_at = None
            else:
                status = "pending"
                next_retry_at = int(now) + PERFORMANCE_RETRY_DELAYS_SECONDS[attempt - 1]
            last_error = "; ".join(messages)[:500]
        else:
            attempt = 0 if previous is None else int(previous[0])
            status = "succeeded"
            next_retry_at = None
            last_error = ""
        conn.execute(
            """
            INSERT INTO ebayListingPerformanceRetries (
                shopId, day, marketplaceId, attemptIndex, nextRetryAt, status, lastError, updated
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(shopId, day) DO UPDATE SET
                marketplaceId=excluded.marketplaceId,
                attemptIndex=excluded.attemptIndex,
                nextRetryAt=excluded.nextRetryAt,
                status=excluded.status,
                lastError=excluded.lastError,
                updated=excluded.updated
            """,
            (int(shop_id), day, marketplace_id, attempt, next_retry_at, status, last_error, int(now)),
        )
    outcome = {
        "shopId": int(shop_id),
        "day": day,
        "status": status,
        "attempt": attempt,
        "nextRetryAt": next_retry_at,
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
            ORDER BY nextRetryAt, day
            LIMIT 1
            """,
            (int(now),),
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


def run_due_performance_retry(now: int | None = None, database: str | Path = DATABASE) -> dict | None:
    """Run one due daily collection. The caller keeps going if this raises."""

    current = int(time.time()) if now is None else int(now)
    claimed = claim_due_performance_retry(current, database)
    if claimed is None:
        return None
    summary = {"traffic": 0, "sales": 0, "errors": []}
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
        summary = {"traffic": 0, "sales": 0, "errors": errors}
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
    titles = {
        "succeeded": "Relevé quotidien enregistré",
        "pending": "Relevé quotidien à reprendre",
        "exhausted": "Relevé quotidien non récupéré",
    }
    record_activity_event(
        int(shop_id),
        "error" if status == "exhausted" else "sync",
        action,
        titles.get(status, "Relevé quotidien"),
        subject_type="shop_day",
        subject_id=day,
        marketplace_id=marketplace_id,
        source="listing_performance",
        outcome="success" if status == "succeeded" else "error",
        details={
            "day": day,
            "attempt": outcome["attempt"],
            "nextRetryAt": outcome["nextRetryAt"],
            "errors": errors[:8],
            "traffic": summary.get("traffic"),
            "sales": summary.get("sales"),
        },
        source_key=f"listing_performance:{shop_id}:{day}:{action}:{outcome['attempt']}:{status}:{now}",
        created_at=now,
        database=database,
    )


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
