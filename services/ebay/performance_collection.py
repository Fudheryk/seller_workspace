"""Dated listing series on top of the existing Seller Workspace database.

Supplier availability stays in ``trackings``. This module stores the series
that the current tables do not keep: daily traffic and sales, sale-price
snapshots, and field changes for price, content and supplier cost.
An omitted listing in a validated, structurally complete traffic report may be
stored as a versioned inferred zero. Missing fields and unreliable reports
remain unknown.
"""

from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

import csv
import gzip
import io
import json
import re
import threading
import time
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from zoneinfo import ZoneInfo

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.marketplace_calendar import (
    calendar_day,
    civil_day_is_complete,
    TRAFFIC_BACKFILL_AUTHORIZED,
    TRAFFIC_DAILY_AUTHORIZED,
    due_daily_traffic_day,
    last_completed_civil_day,
    local_day_bounds,
    marketplace_time_zone,
    traffic_backfill_authorized,
    traffic_daily_authorized,
    traffic_date_range,
    traffic_report_is_final,
    traffic_report_matches_requested_day,
)
from projects.seller_workspace.services.ebay.performance_scoring import (
    MIN_METRIC_COVERAGE,
    PRICE_RESET_PCT,
    SCORE_WINDOW_DAYS,
    daily_availability,
    score_listings,
)
from projects.seller_workspace.services.ebay.performance_advisor import (
    analyze_price_effect,
    build_performance_advice,
    performance_advice_id,
    summarize_advice,
)
from projects.seller_workspace.services.ebay.listing_daily_metrics import (
    initialize_daily_metrics_schema,
    upsert_daily_metric,
    upsert_daily_metrics,
)
from projects.seller_workspace.services.ebay.sync_state import UNAVAILABLE_LISTING_PRICE
from projects.seller_workspace.services.ebay.source_currency import infer_source_currency

IMPRESSIONS = "impressions"
VIEWS = "views"
TOTAL_IMPRESSIONS = "total_impressions"
IMPRESSIONS_SEARCH = "impressions_search"
IMPRESSIONS_STORE = "impressions_store"
VIEWS_DIRECT = "views_direct"
VIEWS_OFF_EBAY = "views_off_ebay"
VIEWS_OTHER_EBAY = "views_other_ebay"
VIEWS_SEARCH = "views_search"
VIEWS_STORE = "views_store"
UNITS_SOLD = "units_sold"
UNITS_NET = "units_net"
SALES_AMOUNT = "sales_amount"
SALES_NET = "sales_net"
AD_SPEND = "ad_spend"
SELLING_FEE = "selling_fee"
UNITS_REFUNDED = "units_refunded"
REFUND_AMOUNT = "refund_amount"
SALE_PRICE = "sale_price"
OBSERVED = "observed"
MISSING = "missing"
NOT_APPLICABLE = "not_applicable"
QUALITIES = frozenset({OBSERVED, MISSING, NOT_APPLICABLE, "inferred_zero"})
_PERFORMANCE_PERIOD_CACHE_TTL = 300.0
_PERFORMANCE_PERIOD_CACHE_MAX = 8
_PERFORMANCE_PERIOD_CACHE: dict[tuple, tuple[float, dict]] = {}
_PERFORMANCE_PERIOD_CACHE_LOCK = threading.Lock()
# LISTING_IMPRESSION_TOTAL is search-results plus seller-store displays.
# TOTAL_IMPRESSION_TOTAL is the Seller Hub grand total, requested in the same report.
# LISTING_VIEWS_TOTAL sums every View Item source, not only search clicks.
TRAFFIC_METRICS = {
    "LISTING_IMPRESSION_TOTAL": IMPRESSIONS,
    "LISTING_VIEWS_TOTAL": VIEWS,
    "TOTAL_IMPRESSION_TOTAL": TOTAL_IMPRESSIONS,
    "LISTING_IMPRESSION_SEARCH_RESULTS_PAGE": IMPRESSIONS_SEARCH,
    "LISTING_IMPRESSION_STORE": IMPRESSIONS_STORE,
    "LISTING_VIEWS_SOURCE_DIRECT": VIEWS_DIRECT,
    "LISTING_VIEWS_SOURCE_OFF_EBAY": VIEWS_OFF_EBAY,
    "LISTING_VIEWS_SOURCE_OTHER_EBAY": VIEWS_OTHER_EBAY,
    "LISTING_VIEWS_SOURCE_SEARCH_RESULTS_PAGE": VIEWS_SEARCH,
    "LISTING_VIEWS_SOURCE_STORE": VIEWS_STORE,
}
TRAFFIC_SOURCE_METRICS = frozenset({
    IMPRESSIONS_SEARCH, IMPRESSIONS_STORE,
    VIEWS_DIRECT, VIEWS_OFF_EBAY, VIEWS_OTHER_EBAY, VIEWS_SEARCH, VIEWS_STORE,
})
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
RECONCILIATION_SAME = "same_observed"
RECONCILIATION_DIFFERENT = "different_value"
RECONCILIATION_ABSENT = "historical_absent_from_new"
RECONCILIATION_NEW = "new_observation"
RECONCILIATION_BOTH_ZERO = "both_zero"
RECONCILIATION_BOTH_MISSING = "both_missing"
RECONCILIATION_UNSTORED = "fresh_not_stored"
_RECONCILIATION_BLOCKING = frozenset({
    RECONCILIATION_DIFFERENT,
    RECONCILIATION_ABSENT,
    RECONCILIATION_UNSTORED,
    "uncompared",
})
AD_REPORT_BATCH = 500
PERFORMANCE_RETRY_DELAYS_SECONDS = (5 * 60, 10 * 60, 15 * 60, 30 * 60)
DAILY_TRAFFIC_RETRY_DELAYS_SECONDS = (60 * 60, 3 * 60 * 60, 6 * 60 * 60, 24 * 60 * 60)

SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayListingTrafficObservationArchive (
    shopId INTEGER NOT NULL,
    marketplaceId TEXT NOT NULL,
    ebayId TEXT NOT NULL,
    day TEXT NOT NULL,
    metric TEXT NOT NULL,
    value TEXT,
    quality TEXT NOT NULL,
    source TEXT NOT NULL,
    observedAt INTEGER NOT NULL,
    collectionId TEXT NOT NULL DEFAULT '',
    archivedAt INTEGER NOT NULL,
    PRIMARY KEY (shopId, marketplaceId, ebayId, day, metric, observedAt)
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
CREATE TABLE IF NOT EXISTS ebayListingTrafficDays (
    shopId INTEGER NOT NULL,
    marketplaceId TEXT NOT NULL,
    day TEXT NOT NULL,
    timeZone TEXT NOT NULL,
    periodStart TEXT NOT NULL,
    periodEnd TEXT NOT NULL,
    reportStart TEXT NOT NULL DEFAULT '',
    reportEnd TEXT NOT NULL DEFAULT '',
    lastUpdated TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    updated INTEGER NOT NULL,
    PRIMARY KEY (shopId, marketplaceId, day)
);
CREATE INDEX IF NOT EXISTS idx_ebayListingTrafficDays_shop_day_marketplace
ON ebayListingTrafficDays(shopId, day, marketplaceId);
CREATE TABLE IF NOT EXISTS ebayListingDailyTrafficRetries (
    shopId INTEGER NOT NULL,
    marketplaceId TEXT NOT NULL,
    day TEXT NOT NULL,
    attemptIndex INTEGER NOT NULL,
    nextRetryAt INTEGER,
    status TEXT NOT NULL,
    lastError TEXT NOT NULL DEFAULT '',
    updated INTEGER NOT NULL,
    PRIMARY KEY (shopId, marketplaceId, day)
);
CREATE TABLE IF NOT EXISTS ebayOrderLines (
    shopId INTEGER NOT NULL,
    orderId TEXT NOT NULL,
    lineItemId TEXT NOT NULL,
    ebayId TEXT NOT NULL,
    marketplaceId TEXT NOT NULL DEFAULT '',
    creationDate TEXT NOT NULL DEFAULT '',
    utcDay TEXT NOT NULL,
    quantity TEXT NOT NULL,
    amount TEXT NOT NULL,
    currency TEXT NOT NULL DEFAULT '',
    orderFulfillmentStatus TEXT NOT NULL DEFAULT '',
    orderPaymentStatus TEXT NOT NULL DEFAULT '',
    cancelState TEXT NOT NULL DEFAULT '',
    refundAmount TEXT NOT NULL DEFAULT '',
    refundedQuantity TEXT NOT NULL DEFAULT '',
    marketplaceFee TEXT NOT NULL DEFAULT '',
    discountAmount TEXT NOT NULL DEFAULT '',
    promotionCount INTEGER NOT NULL DEFAULT 0,
    effectiveQuantity TEXT NOT NULL,
    effectiveAmount TEXT NOT NULL,
    syncedAt INTEGER NOT NULL,
    PRIMARY KEY (shopId, orderId, lineItemId)
);
CREATE TABLE IF NOT EXISTS ebayOrderRefunds (
    shopId INTEGER NOT NULL,
    orderId TEXT NOT NULL,
    lineItemId TEXT NOT NULL,
    refundId TEXT NOT NULL,
    refundDate TEXT NOT NULL DEFAULT '',
    amount TEXT NOT NULL,
    currency TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'ebay_fulfillment',
    syncedAt INTEGER NOT NULL,
    PRIMARY KEY (shopId, orderId, lineItemId, refundId)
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
    with connect_database(database) as conn:
        conn.executescript(SCHEMA)
        initialize_daily_metrics_schema(conn)
        columns = {row[1] for row in conn.execute("PRAGMA table_info(ebayListingPerformanceRetries)")}
        if "callCount" not in columns:
            conn.execute("ALTER TABLE ebayListingPerformanceRetries ADD COLUMN callCount INTEGER NOT NULL DEFAULT 0")
        if "closureReason" not in columns:
            conn.execute("ALTER TABLE ebayListingPerformanceRetries ADD COLUMN closureReason TEXT NOT NULL DEFAULT ''")
        ad_columns = {row[1] for row in conn.execute("PRAGMA table_info(ebayListingAdReportTasks)")}
        if "periodStart" not in ad_columns:
            conn.execute("ALTER TABLE ebayListingAdReportTasks ADD COLUMN periodStart TEXT NOT NULL DEFAULT ''")
        if "periodEnd" not in ad_columns:
            conn.execute("ALTER TABLE ebayListingAdReportTasks ADD COLUMN periodEnd TEXT NOT NULL DEFAULT ''")
        traffic_columns = {row[1] for row in conn.execute("PRAGMA table_info(ebayListingTrafficDays)")}
        if "priorStatus" not in traffic_columns:
            conn.execute("ALTER TABLE ebayListingTrafficDays ADD COLUMN priorStatus TEXT NOT NULL DEFAULT ''")
        order_columns = {row[1] for row in conn.execute("PRAGMA table_info(ebayOrderLines)")}
        if "refundedQuantity" not in order_columns:
            conn.execute("ALTER TABLE ebayOrderLines ADD COLUMN refundedQuantity TEXT NOT NULL DEFAULT ''")
        if "discountAmount" not in order_columns:
            conn.execute("ALTER TABLE ebayOrderLines ADD COLUMN discountAmount TEXT NOT NULL DEFAULT ''")
        if "promotionCount" not in order_columns:
            conn.execute("ALTER TABLE ebayOrderLines ADD COLUMN promotionCount INTEGER NOT NULL DEFAULT 0")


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
    with connect_database(database) as conn:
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
    with connect_database(database) as conn:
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
    with connect_database(database) as conn:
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
    with connect_database(database) as conn:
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
    """Compatibility helper for unit fixtures; runtime collectors do not call it.

    It deliberately parses already-supplied payloads only. All API collection
    paths must pass through ``traffic_report_batch_evidence`` before storage.
    """

    rows = parse_traffic_report(payload)
    for row in rows:
        for metric in TRAFFIC_METRICS.values():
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


def _amount_value(node: object) -> Decimal | None:
    if not isinstance(node, dict):
        return None
    raw = node.get("value")
    if raw is None or str(raw).strip() == "":
        return None
    try:
        return Decimal(str(raw))
    except InvalidOperation:
        return None


def _refund_events(refunds: object) -> list[dict]:
    """One snapshot of refund operations, keyed so a reread does not add them twice.

    A repeated ``refundId`` in the same payload counts once. Without an
    identifier, the position in this snapshot is only a local key: the stored
    set for the line is replaced, not appended.
    """

    if not isinstance(refunds, list):
        return []
    events = []
    seen = set()
    for index, refund in enumerate(refunds):
        if not isinstance(refund, dict):
            continue
        amount = refund.get("amount") if isinstance(refund.get("amount"), dict) else refund.get("refundAmount")
        value = _amount_value(amount if isinstance(amount, dict) else None)
        if value is None:
            continue
        identity = str(refund.get("refundId") or refund.get("refundReferenceId") or "").strip() or f"unidentified:{index}"
        if identity in seen:
            continue
        seen.add(identity)
        currency = str(amount.get("currency") or "") if isinstance(amount, dict) else ""
        events.append({
            "refund_id": identity,
            "refund_date": str(refund.get("refundDate") or ""),
            "amount": f"{value:.2f}",
            "currency": currency,
            "status": str(refund.get("refundStatus") or ""),
        })
    return events


def _confirmed_refund_quantity(refunds: object) -> int | None:
    """Quantity actually stated on a refund. A monetary amount is not a quantity."""

    if not isinstance(refunds, list):
        return None
    total = 0
    seen = False
    for refund in refunds:
        if not isinstance(refund, dict):
            continue
        raw = refund.get("quantity")
        if raw is None:
            raw = refund.get("refundQuantity")
        if raw is None or str(raw).strip() == "":
            continue
        try:
            total += int(raw)
        except (TypeError, ValueError):
            continue
        seen = True
    return total if seen else None


def _refund_total(refunds: object) -> Decimal | None:
    events = _refund_events(refunds)
    if not events:
        return None
    return sum((Decimal(event["amount"]) for event in events), Decimal("0"))


def _utc_day(created: str, fallback: str) -> str:
    text = created.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return fallback
    if parsed.tzinfo is None:
        return fallback
    return parsed.astimezone(timezone.utc).date().isoformat()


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
    """Store each order line, then rebuild the UTC-day totals from those lines.

    ``units_sold`` keeps the quantity ordered. ``units_net`` is what remains
    after an explicit cancellation or a full refund. A later refund updates
    that same sale day. It does not create another sale. Refund operations
    replace the previous snapshot for the line, so a reread does not add the
    same refund twice. An estimate is never written into ``selling_fee``.
    A Fulfillment refund is not a financial-transaction adjustment.
    """

    initialize_performance_collection(database)
    saved = []
    for order in orders:
        saved.extend(parse_order_lines(order, fallback_day=day))
    with connect_database(database) as conn:
        conn.executemany(
            """
            INSERT INTO ebayOrderLines (
                shopId, orderId, lineItemId, ebayId, marketplaceId, creationDate, utcDay,
                quantity, amount, currency, orderFulfillmentStatus, orderPaymentStatus,
                cancelState, refundAmount, refundedQuantity, marketplaceFee,
                discountAmount, promotionCount,
                effectiveQuantity, effectiveAmount, syncedAt
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(shopId, orderId, lineItemId) DO UPDATE SET
                ebayId=excluded.ebayId,
                marketplaceId=excluded.marketplaceId,
                creationDate=excluded.creationDate,
                utcDay=excluded.utcDay,
                quantity=excluded.quantity,
                amount=excluded.amount,
                currency=excluded.currency,
                orderFulfillmentStatus=excluded.orderFulfillmentStatus,
                orderPaymentStatus=excluded.orderPaymentStatus,
                cancelState=excluded.cancelState,
                refundAmount=excluded.refundAmount,
                refundedQuantity=excluded.refundedQuantity,
                marketplaceFee=excluded.marketplaceFee,
                discountAmount=excluded.discountAmount,
                promotionCount=excluded.promotionCount,
                effectiveQuantity=excluded.effectiveQuantity,
                effectiveAmount=excluded.effectiveAmount,
                syncedAt=excluded.syncedAt
            """,
            [
                (
                    int(shop_id),
                    line["order_id"],
                    line["line_id"],
                    line["ebay_id"],
                    line["marketplace_id"],
                    line["creation_date"],
                    line["utc_day"],
                    line["gross_quantity"],
                    line["gross_amount"],
                    line["currency"],
                    line["fulfillment_status"],
                    line["payment_status"],
                    line["cancel_state"],
                    line["refund_amount"],
                    line["refunded_quantity"],
                    line["marketplace_fee"],
                    line["discount_amount"],
                    line["promotion_count"],
                    line["quantity"],
                    f"{line['amount']:.2f}",
                    int(updated),
                )
                for line in saved
            ],
        )
        for line in saved:
            conn.execute(
                """
                DELETE FROM ebayOrderRefunds
                WHERE shopId=? AND orderId=? AND lineItemId=? AND source='ebay_fulfillment'
                """,
                (int(shop_id), line["order_id"], line["line_id"]),
            )
            conn.executemany(
                """
                INSERT INTO ebayOrderRefunds (
                    shopId, orderId, lineItemId, refundId, refundDate,
                    amount, currency, status, source, syncedAt
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'ebay_fulfillment', ?)
                """,
                [
                    (
                        int(shop_id),
                        line["order_id"],
                        line["line_id"],
                        event["refund_id"],
                        event["refund_date"],
                        event["amount"],
                        event["currency"],
                        event["status"],
                        int(updated),
                    )
                    for event in line["refunds"]
                ],
            )
        stored = conn.execute(
            """
            SELECT ebayId, quantity, amount, effectiveQuantity, effectiveAmount,
                   refundAmount, refundedQuantity, marketplaceFee
            FROM ebayOrderLines
            WHERE shopId=? AND utcDay=?
            """,
            (int(shop_id), day),
        ).fetchall()
    totals: dict[str, list] = {}
    empty_totals = lambda: [
        0, Decimal("0"), 0, Decimal("0"), Decimal("0"), 0, True, Decimal("0"), True,
    ]
    for (
        ebay_id, gross_quantity, gross_amount, net_quantity, net_amount,
        refund_amount, refunded_quantity, marketplace_fee,
    ) in stored:
        bucket = totals.setdefault(str(ebay_id), empty_totals())
        bucket[0] += int(gross_quantity or 0)
        bucket[1] += Decimal(str(gross_amount or "0"))
        bucket[2] += int(net_quantity or 0)
        bucket[3] += Decimal(str(net_amount or "0"))
        refund_text = str(refund_amount or "").strip()
        refunded_text = str(refunded_quantity or "").strip()
        fee_text = str(marketplace_fee or "").strip()
        bucket[4] += Decimal(refund_text or "0")
        if refund_text and not refunded_text:
            bucket[6] = False
        elif refunded_text:
            bucket[5] += int(refunded_text)
        if not fee_text:
            bucket[8] = False
        else:
            bucket[7] += Decimal(fee_text)
    for ebay_id in listing_ids or []:
        totals.setdefault(str(ebay_id), empty_totals())
    rows = []
    for ebay_id, (
        gross_quantity, gross_amount, net_quantity, net_amount,
        refund_amount, refunded_quantity, refund_quantity_known,
        marketplace_fee, marketplace_fee_known,
    ) in totals.items():
        rows.append((int(shop_id), ebay_id, day, UNITS_SOLD, str(gross_quantity), OBSERVED, source, int(updated)))
        rows.append((int(shop_id), ebay_id, day, SALES_AMOUNT, f"{gross_amount:.2f}", OBSERVED, source, int(updated)))
        rows.append((int(shop_id), ebay_id, day, UNITS_NET, str(net_quantity), OBSERVED, source, int(updated)))
        rows.append((int(shop_id), ebay_id, day, SALES_NET, f"{net_amount:.2f}", OBSERVED, source, int(updated)))
        rows.append((int(shop_id), ebay_id, day, REFUND_AMOUNT, f"{refund_amount:.2f}", OBSERVED, source, int(updated)))
        rows.append((
            int(shop_id), ebay_id, day, UNITS_REFUNDED,
            str(refunded_quantity) if refund_quantity_known else None,
            OBSERVED if refund_quantity_known else MISSING, source, int(updated),
        ))
        rows.append((
            int(shop_id), ebay_id, day, SELLING_FEE,
            f"{marketplace_fee:.2f}" if marketplace_fee_known else None,
            OBSERVED if marketplace_fee_known else MISSING, source, int(updated),
        ))
    _store_metric_rows(rows, database)
    return len(totals)


def refresh_recent_orders(
    shop_id: int,
    client,
    through: str,
    *,
    listing_ids: list[str] | None = None,
    updated: int,
    database: str | Path = DATABASE,
    days: int = 14,
) -> dict:
    """Re-read recent creation days and older orders that can still change.

    The day passed in ``through`` is left to the caller. The sliding window is
    one Fulfillment read per day. A delivered order stays in the older reread:
    delivery is not a final financial state. Cancelled and fully refunded
    orders leave that permanent scan, which limits pagination. A later fee
    adjustment, or a refund discovered after cancellation, is therefore not
    seen here. This Fulfillment reread is an interim step, not a Sell Finances
    synchronisation. These reads are not Analytics calls.
    """

    end = date.fromisoformat(through)
    window = max(int(days), 1)
    refreshed = []
    errors = []
    oldest = end
    for offset in range(1, window):
        day = (end - timedelta(days=offset)).isoformat()
        oldest = date.fromisoformat(day)
        try:
            orders = fetch_orders(client, day)
            store_orders(
                shop_id,
                day,
                orders,
                listing_ids=listing_ids,
                updated=updated,
                database=database,
            )
            refreshed.append(day)
        except Exception as exc:
            errors.append(f"orders {day}: {exc}")
    open_days = []
    for day in _open_order_days(shop_id, oldest.isoformat(), database):
        try:
            orders = fetch_orders(client, day)
            store_orders(shop_id, day, orders, updated=updated, database=database)
            open_days.append(day)
        except Exception as exc:
            errors.append(f"orders {day}: {exc}")
    return {"days": refreshed, "openDays": open_days, "errors": errors}


def _open_order_days(shop_id: int, before: str, database: str | Path) -> list[str]:
    """Days of stored orders that are still outside a final cancel or full refund.

    ``orderFulfillmentStatus`` is ignored. A fulfilled order can be refunded
    months later and must stay visible to the next reread. Leaving a cancelled
    or fully refunded order out of this scan is only a pagination limit.
    """

    initialize_performance_collection(database)
    with connect_database(database) as conn:
        rows = conn.execute(
            """
            SELECT DISTINCT utcDay FROM ebayOrderLines
            WHERE shopId=? AND utcDay<>'' AND utcDay<?
              AND cancelState<>'CANCELED'
              AND IFNULL(orderPaymentStatus, '')<>'FULLY_REFUNDED'
            ORDER BY utcDay
            """,
            (int(shop_id), before),
        ).fetchall()
    return [str(row[0]) for row in rows]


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
        row = {"ebay_id": ebay_id, **{name: (MISSING, None) for name in TRAFFIC_METRICS.values()}}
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


def traffic_report_batch_evidence(
    payload: dict,
    marketplace_id: str,
    day: str,
    requested_ids: list[str] | tuple[str, ...],
) -> dict:
    """Validate one Analytics lot and qualify safe listing omissions.

    ``accepted`` means the payload is safe to store. ``inferenceEligible`` is
    stricter: the requested civil window must be final, identifiers coherent,
    and every expected metric structurally present. A missing field in a
    returned listing is never inferred.
    """

    requested = [str(item_id) for item_id in requested_ids]
    requested_set = set(requested)
    echoed = str(payload.get("marketplaceId") or payload.get("marketplace_id") or "")
    window_matches = traffic_report_matches_requested_day(payload, marketplace_id, day)
    final = traffic_report_is_final(payload, marketplace_id, day)
    header = payload.get("header") if isinstance(payload, dict) else None
    metric_nodes = header.get("metrics") if isinstance(header, dict) else None
    header_keys = [
        str(node.get("key") or "")
        for node in (metric_nodes or [])
        if isinstance(node, dict)
    ]
    expected_keys = set(TRAFFIC_METRICS)
    missing_metrics = sorted(expected_keys - set(header_keys))

    returned_sequence = []
    partial_fields = 0
    for record in (payload.get("records") or []) if isinstance(payload, dict) else []:
        if not isinstance(record, dict):
            continue
        dimensions = record.get("dimensionValues") or []
        item_id = (
            str(dimensions[0].get("value") or "").strip()
            if dimensions and isinstance(dimensions[0], dict)
            else ""
        )
        if not item_id:
            continue
        returned_sequence.append(item_id)
        values = record.get("metricValues") or []
        for index, key in enumerate(header_keys):
            if key not in expected_keys:
                continue
            node = values[index] if index < len(values) else None
            if not isinstance(node, dict) or (
                node.get("applicable") is not False and node.get("value") is None
            ):
                partial_fields += 1

    counts: dict[str, int] = {}
    for item_id in returned_sequence:
        counts[item_id] = counts.get(item_id, 0) + 1
    duplicates = sorted(item_id for item_id, count in counts.items() if count > 1)
    returned = set(returned_sequence)
    unexpected = sorted(returned - requested_set)
    absent = sorted(requested_set - returned)
    marketplace_matches = not echoed or echoed == marketplace_id
    accepted = bool(
        window_matches
        and final
        and marketplace_matches
        and not duplicates
        and not unexpected
    )
    if not final:
        reason = "report_open"
    elif not window_matches:
        reason = "range_mismatch"
    elif not marketplace_matches:
        reason = "marketplace_mismatch"
    elif duplicates:
        reason = "duplicate_listing"
    elif unexpected:
        reason = "unexpected_listing"
    elif missing_metrics or partial_fields:
        reason = "partial_metrics"
    elif absent:
        reason = "listing_omissions_unverified"
    else:
        reason = "structurally_complete"
    parsed_rows = parse_traffic_report(payload) if accepted else []
    unknown_cells = len(absent) * len(TRAFFIC_METRICS)
    unknown_cells += sum(
        quality != OBSERVED
        for row in parsed_rows
        for quality, _value in (row[metric] for metric in TRAFFIC_METRICS.values())
    )
    inference_eligible = bool(
        TRAFFIC_INFERRED_ZERO_ENABLED
        and accepted
        and not missing_metrics
        and partial_fields == 0
    )
    return {
        "accepted": accepted,
        "inferenceEligible": inference_eligible,
        "reason": "complete_report_omission" if inference_eligible and absent else reason,
        "requested": len(requested_set),
        "returned": len(returned),
        "absent": absent,
        "unexpected": unexpected,
        "duplicates": duplicates,
        "missingMetrics": missing_metrics,
        "partialFields": partial_fields,
        "unknownCells": unknown_cells,
        "windowMatches": window_matches,
        "final": final,
        "marketplaceMatches": marketplace_matches,
        "rows": parsed_rows,
    }


def parse_order_lines(order: dict, fallback_day: str = "") -> list[dict]:
    """Keep the sale. Money and quantity change only when the payload says so.

    A refund amount, even when it covers the whole line or the payment status
    is ``FULLY_REFUNDED``, reduces the net amount. It does not reduce the net
    quantity: a buyer can be refunded without the item being returned. The net
    quantity falls only for a cancellation, or by a quantity stated on the
    refund. A cancellation is not stored as a refund. An order-level refund is
    kept only for a single line, so it is not split across several items.
    """

    cancel = order.get("cancelStatus") if isinstance(order.get("cancelStatus"), dict) else {}
    cancel_state = str(cancel.get("cancelState") or "")
    payment = str(order.get("orderPaymentStatus") or "")
    fulfillment = str(order.get("orderFulfillmentStatus") or "")
    created = str(order.get("creationDate") or "")
    order_id = str(order.get("orderId") or "").strip()
    items = [item for item in (order.get("lineItems") or []) if isinstance(item, dict)]
    payment_summary = order.get("paymentSummary") if isinstance(order.get("paymentSummary"), dict) else {}
    order_events = _refund_events(payment_summary.get("refunds"))
    order_fee = _amount_value(order.get("totalMarketplaceFee"))
    cancelled = cancel_state == "CANCELED"
    lines = []
    for index, item in enumerate(items):
        ebay_id = str(item.get("legacyItemId") or "").strip()
        if not ebay_id:
            continue
        cost = item.get("lineItemCost") if isinstance(item.get("lineItemCost"), dict) else {}
        gross = _amount_value(cost) or Decimal("0")
        discounted_node = (
            item.get("discountedLineItemCost")
            if isinstance(item.get("discountedLineItemCost"), dict)
            else None
        )
        discounted = _amount_value(discounted_node)
        promotions = [
            promotion for promotion in (item.get("appliedPromotions") or [])
            if isinstance(promotion, dict)
        ]
        promotion_discount = sum(
            (
                _amount_value(promotion.get("discountAmount")) or Decimal("0")
                for promotion in promotions
                if isinstance(promotion.get("discountAmount"), dict)
            ),
            Decimal("0"),
        )
        discount_known = discounted is not None or bool(promotions)
        discount = (
            max(Decimal("0"), gross - discounted)
            if discounted is not None
            else min(gross, promotion_discount)
        )
        charged = discounted if discounted is not None else max(Decimal("0"), gross - discount)
        gross_quantity = int(item.get("quantity") or 0)
        events = _refund_events(item.get("refunds"))
        if not events and len(items) == 1:
            events = order_events
        confirmed_units = _confirmed_refund_quantity(item.get("refunds"))
        if confirmed_units is None and len(items) == 1:
            confirmed_units = _confirmed_refund_quantity(payment_summary.get("refunds"))
        if confirmed_units is None and item.get("refundedQuantity") not in (None, ""):
            try:
                confirmed_units = int(item.get("refundedQuantity"))
            except (TypeError, ValueError):
                confirmed_units = None
        line_refund = None if not events else sum((Decimal(event["amount"]) for event in events), Decimal("0"))
        if cancelled:
            net_quantity = 0
            effective = Decimal("0")
        else:
            net_quantity = gross_quantity if confirmed_units is None else max(0, gross_quantity - confirmed_units)
            if payment == "FULLY_REFUNDED":
                effective = Decimal("0")
            elif line_refund is not None:
                effective = max(Decimal("0"), charged - line_refund)
            else:
                effective = charged
        line_id = str(item.get("lineItemId") or "").strip() or f"{ebay_id}:{index}"
        lines.append({
            "order_id": order_id or f"unknown:{ebay_id}:{index}",
            "line_id": line_id,
            "ebay_id": ebay_id,
            "marketplace_id": str(item.get("listingMarketplaceId") or item.get("purchaseMarketplaceId") or ""),
            "creation_date": created,
            "utc_day": _utc_day(created, fallback_day),
            "gross_quantity": str(gross_quantity),
            "gross_amount": f"{gross:.2f}",
            "currency": str(cost.get("currency") or ""),
            "fulfillment_status": fulfillment,
            "payment_status": payment,
            "cancel_state": cancel_state,
            "refund_amount": "" if line_refund is None else f"{line_refund:.2f}",
            "refunded_quantity": "" if confirmed_units is None else str(confirmed_units),
            "refunds": events,
            "marketplace_fee": "" if order_fee is None or len(items) != 1 else f"{order_fee:.2f}",
            "discount_amount": "" if not discount_known else f"{discount:.2f}",
            "promotion_count": len(promotions),
            "quantity": net_quantity,
            "amount": effective,
        })
    return lines


def fetch_traffic_report(client, marketplace_id: str, day: str, listing_ids: list[str] | None = None) -> dict:
    filters = [
        f"marketplace_ids:{{{marketplace_id}}}",
        f"date_range:{traffic_date_range(marketplace_id, day)}",
    ]
    if listing_ids:
        filters.append("listing_ids:{" + "|".join(listing_ids) + "}")
    return client.get_json(
        "/sell/analytics/v1/traffic_report",
        params={
            "dimension": "LISTING",
            "metric": ",".join(TRAFFIC_METRICS),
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
        with connect_database(database) as conn:
            rows = conn.execute(
                "SELECT shopId FROM shopEbayAccounts WHERE enabled=1 ORDER BY shopId"
            ).fetchall()
    except sqlite3.OperationalError:
        return DAILY_ANALYTICS_CALL_RESERVE
    measured = sum(traffic_report_calls_for_shop(int(row[0]), database) for row in rows)
    return reserve_covering(measured)


def enabled_performance_shop_ids(database: str | Path = DATABASE) -> list[int]:
    """Return every enabled eBay shop covered by the daily collector."""

    try:
        with connect_database(database) as conn:
            rows = conn.execute(
                "SELECT shopId FROM shopEbayAccounts WHERE enabled=1 ORDER BY shopId"
            ).fetchall()
    except sqlite3.OperationalError:
        return []
    return [int(row[0]) for row in rows]


_ACTIVE_RETRY_STATUSES = frozenset({"pending", "retry", "running"})
_COLLECTED_TRAFFIC_READINGS = frozenset({"pilot", "validated", "bounded", "unconfirmed"})


def _collection_failure(error: str) -> bool:
    text = str(error or "").lower()
    return "http" in text or "failed" in text or "429" in text or "400" in text


_AD_ZERO_SYMBOL = {"EBAY_US": "$", "EBAY_GB": "£", "EBAY_AU": "A$", "EBAY_CA": "C$"}


def _collected_ad_zero_label(marketplace_id: str) -> str:
    return f"Collecté — 0 {_AD_ZERO_SYMBOL.get(marketplace_id, '€')}"


def _ad_display_failure(status: str, error: str) -> bool:
    if status == "succeeded":
        return False
    return status == "exhausted" or _collection_failure(error)


def _covers_listing(listing_ids_json: str, ebay_id: str) -> bool:
    """An empty batch applies to the marketplace day. A filled batch names its listings."""

    try:
        covered = json.loads(listing_ids_json or "[]")
    except json.JSONDecodeError:
        return True
    if not isinstance(covered, list) or not covered:
        return True
    return str(ebay_id) in {str(item) for item in covered}


def _merge_ad_status(current: tuple[str, str] | None, status: str, error: str) -> tuple[str, str]:
    incoming = (str(status or ""), str(error or ""))
    if current is None:
        return incoming
    if _ad_display_failure(*current):
        return current
    if _ad_display_failure(*incoming):
        return incoming
    if current[0] in _ACTIVE_RETRY_STATUSES or current[0] == "awaiting":
        return current
    if incoming[0] == "succeeded":
        return incoming
    return current


def _active_collection_error(status: str, error: str) -> str:
    """An error still paints a cell only while its retry is active."""

    if str(status or "") not in _ACTIVE_RETRY_STATUSES:
        return ""
    text = str(error or "")
    if not _collection_failure(text):
        return ""
    return text


def _failure_markets(error: str) -> set[str]:
    return {market for market in _CONSULTATION_MARKETS if market in str(error or "")}


def _failure_applies(error: str, marketplace_id: str) -> bool:
    named = _failure_markets(error)
    return not named or marketplace_id in named


def _status_cell(state: str, **extra) -> dict:
    """One display state. Absence of a SQLite row is not itself a state."""

    labels = {
        "pending": "En attente",
        "to_recover": "À récupérer",
        "error": "Erreur",
        "missing": "Manquant",
        "not_collected": "Non collecté",
        "not_synced": "Remboursements non synchronisés",
        "not_applicable": "Non applicable",
        "not_comparable": "Non comparable",
        "inferred_zero": "Zéro déduit",
        "suspended": "Reprise suspendue",
        "upcoming": "—",
    }
    cell = {
        "state": state,
        "label": labels.get(state, "—"),
        "source": "",
        "quality": state,
        "periodStart": "",
        "periodEnd": "",
        "timezone": "",
        "lastObservedAt": None,
        "title": "",
    }
    cell.update(extra)
    return cell


def _utc_period(day: str) -> tuple[str, str]:
    return f"{day}T00:00:00Z", f"{day}T23:59:59Z"


_BEFORE_LISTING_TITLE = (
    "L’annonce n’était pas encore créée ce jour-là. "
    "Ce n’est pas une absence de relevé, ni un zéro."
)


ONLINE_PROVEN = "ONLINE_PROVEN"
NOT_ONLINE = "NOT_ONLINE"
EXISTENCE_UNPROVEN = "EXISTENCE_UNPROVEN"

EXISTENCE_REASON_STARTED = "START_TIME_PROVES_ONLINE"
EXISTENCE_REASON_BEFORE_START = "BEFORE_START_TIME"
EXISTENCE_REASON_AFTER_CONFIRMED_END = "AFTER_CONFIRMED_END"
EXISTENCE_REASON_TRAFFIC = "TRAFFIC_PROVES_ONLINE"
EXISTENCE_REASON_NO_DATED_EVIDENCE = "NO_DATED_EXISTENCE_EVIDENCE"
EXISTENCE_REASON_BETWEEN_CYCLES = "BETWEEN_CONFIRMED_LIFECYCLES"

TRAFFIC_QUALIFICATION_RULE_VERSION = "h2-v1"
TRAFFIC_UNKNOWN = "unknown"
TRAFFIC_INFERRED_ZERO = "inferred_zero"
# Operator decision (2026-11-14): an omitted listing row is treated as zero
# only after the report and requested lot pass the strict evidence contract.
# This remains a separate, versioned quality and never applies to a missing
# field inside a returned listing.
TRAFFIC_INFERRED_ZERO_ENABLED = True
INFERABLE_TRAFFIC_METRICS = frozenset(TRAFFIC_METRICS.values())
TRAFFIC_COLLECTED_STATUSES = frozenset({"pilot", "validated", "bounded", "unconfirmed"})
TRAFFIC_DAY_OBSERVED = "observed"
TRAFFIC_DAY_INFERRED_ZERO = "inferred_zero"
TRAFFIC_DAY_COLLECTED_UNKNOWN = "collected_unknown"
TRAFFIC_DAY_NOT_COLLECTED = "not_collected"


def classify_traffic_day(metric_qualities, collection_status: str) -> str:
    """Classify collection separately from the numeric value of a day.

    A partial/open report is not promoted to a collected day. This helper is
    deliberately read-only: it never manufactures a metric.
    """

    qualities = {str(quality or "") for quality in metric_qualities}
    if OBSERVED in qualities:
        return TRAFFIC_DAY_OBSERVED
    if TRAFFIC_INFERRED_ZERO in qualities:
        return TRAFFIC_DAY_INFERRED_ZERO
    if str(collection_status or "") in TRAFFIC_COLLECTED_STATUSES:
        return TRAFFIC_DAY_COLLECTED_UNKNOWN
    return TRAFFIC_DAY_NOT_COLLECTED


def simulate_inferred_zero_candidates(
    shop_id: int,
    start_day: str,
    end_day: str,
    *,
    database: str | Path = DATABASE,
    example_limit: int = 100,
) -> dict:
    """Report historical missing traffic cells without modifying the database.

    Existing traffic-day rows do not preserve whether each missing cell came
    from an omitted listing or a partial record. Consequently every structural
    candidate remains blocked, even for a historically ``validated`` day.
    """

    _first, _last, days = _period_bounds(start_day, end_day)
    shop = int(shop_id)
    with connect_database(database) as conn:
        eligible_by_day = _listings_eligible_for_days(conn, shop, days)
        statuses = {
            (str(marketplace_id), str(day)): str(status or "")
            for marketplace_id, day, status in _optional_rows(
                conn,
                """SELECT marketplaceId, day, status
                   FROM ebayListingTrafficDays
                   WHERE shopId=? AND day>=? AND day<=?""",
                (shop, days[0], days[-1]),
            )
        }
        stored = {
            (str(ebay_id), str(day), str(metric)): str(quality or "")
            for ebay_id, day, metric, quality in _optional_rows(
                conn,
                """SELECT ebayId, day, metric, quality
                   FROM ebayListingDailyMetricsVertical
                   WHERE shopId=? AND day>=? AND day<=?
                     AND metric IN (
                       'impressions','total_impressions','views',
                       'impressions_search','impressions_store','views_direct',
                       'views_off_ebay','views_other_ebay','views_search','views_store'
                     )""",
                (shop, days[0], days[-1]),
            )
        }

    summaries: dict[tuple[str, str], dict] = {}
    listing_ids: set[str] = set()
    examples = []
    structural_cells = 0
    for day in days:
        for listing in eligible_by_day.get(day, []):
            if listing.get("existenceState") != ONLINE_PROVEN or listing.get("restrictedOnDay"):
                continue
            item_id = str(listing["ebayId"])
            marketplace_id = str(listing["marketplaceId"])
            status = statuses.get((marketplace_id, day), "")
            if status != "validated":
                continue
            for metric in sorted(INFERABLE_TRAFFIC_METRICS):
                quality = stored.get((item_id, day, metric), "")
                if quality == OBSERVED:
                    continue
                structural_cells += 1
                listing_ids.add(item_id)
                key = (marketplace_id, metric)
                summary = summaries.setdefault(key, {
                    "marketplaceId": marketplace_id,
                    "metric": metric,
                    "cells": 0,
                    "listings": set(),
                })
                summary["cells"] += 1
                summary["listings"].add(item_id)
                if len(examples) < max(0, int(example_limit)):
                    examples.append({
                        "ebayId": item_id,
                        "marketplaceId": marketplace_id,
                        "day": day,
                        "metric": metric,
                        "status": status,
                        "storedQuality": quality or "absent",
                        "path": "daily_validated_legacy",
                        "blockedBy": [
                            "omission_semantics_unproven",
                            "per_listing_omission_provenance_unavailable",
                        ],
                    })
    by_metric = []
    for summary in sorted(summaries.values(), key=lambda item: (item["marketplaceId"], item["metric"])):
        by_metric.append({
            **summary,
            "listings": len(summary["listings"]),
        })
    return {
        "shopId": shop,
        "startDay": days[0],
        "endDay": days[-1],
        "mode": "read_only_simulation",
        "gate": "NO_GO",
        "structuralCandidateCells": structural_cells,
        "structuralCandidateListings": len(listing_ids),
        "writeEligibleCells": 0,
        "reason": "eBay omission semantics and legacy per-listing omission provenance are unproven",
        "byMarketplaceMetric": by_metric,
        "examples": examples,
        "truncated": structural_cells > len(examples),
    }


def listing_existence_evidence_on_day(
    day: str,
    marketplace_id: str,
    *,
    published_at: datetime | None,
    ended_at: datetime | None,
    end_confirmed: bool = True,
    end_source: str = "",
    first_observed_traffic_day: str | None = None,
) -> dict:
    """Return a dated existence decision together with its provenance.

    ``ended_at`` only bounds the lifecycle when its source is confirmed. A
    local detection timestamp or a restriction observation is evidence about
    what we saw, not an eBay ``EndTime`` and therefore cannot manufacture an
    exact end of life.
    """

    zone_name = marketplace_time_zone(marketplace_id)
    if not zone_name:
        return {
            "state": EXISTENCE_UNPROVEN,
            "reason": EXISTENCE_REASON_NO_DATED_EVIDENCE,
            "source": "marketplace_timezone_missing",
        }
    day_start, day_end = local_day_bounds(date.fromisoformat(day), zone_name)
    if ended_at is not None and end_confirmed and ended_at <= day_start:
        return {
            "state": NOT_ONLINE,
            "reason": EXISTENCE_REASON_AFTER_CONFIRMED_END,
            "source": str(end_source or "confirmed_end"),
        }
    if published_at is not None:
        if published_at < day_end:
            return {
                "state": ONLINE_PROVEN,
                "reason": EXISTENCE_REASON_STARTED,
                "source": "start_time",
            }
        return {
            "state": NOT_ONLINE,
            "reason": EXISTENCE_REASON_BEFORE_START,
            "source": "start_time",
        }
    if first_observed_traffic_day and first_observed_traffic_day <= day:
        return {
            "state": ONLINE_PROVEN,
            "reason": EXISTENCE_REASON_TRAFFIC,
            "source": "observed_traffic",
        }
    return {
        "state": EXISTENCE_UNPROVEN,
        "reason": EXISTENCE_REASON_NO_DATED_EVIDENCE,
        "source": "",
    }


def listing_existence_on_day(
    day: str,
    marketplace_id: str,
    *,
    published_at: datetime | None,
    ended_at: datetime | None,
    end_confirmed: bool = True,
    end_source: str = "",
    first_observed_traffic_day: str | None = None,
) -> str:
    """Return the sole dated existence decision used by Performance.

    A local discovery/association timestamp is deliberately absent from this
    contract. A prior observed traffic row proves that the listing was online
    by that day, but it does not manufacture a publication date for `NOUVEAU`.
    """

    return listing_existence_evidence_on_day(
        day,
        marketplace_id,
        published_at=published_at,
        ended_at=ended_at,
        end_confirmed=end_confirmed,
        end_source=end_source,
        first_observed_traffic_day=first_observed_traffic_day,
    )["state"]


def listing_lifecycle_evidence_on_day(
    day: str,
    marketplace_id: str,
    *,
    start_events: list[dict] | tuple[dict, ...],
    end_events: list[dict] | tuple[dict, ...],
    first_observed_traffic_day: str | None = None,
) -> dict:
    """Resolve one day against all confirmed lifecycle events for a listing.

    Repeated start evidence inside an open lifecycle is corroboration, not a
    relist. A confirmed end closes the lifecycle; only a later confirmed start
    opens another one. This allows historical days to survive the current
    listing projection without inventing a cycle from local discovery.
    """

    zone_name = marketplace_time_zone(marketplace_id)
    if not zone_name:
        return listing_existence_evidence_on_day(
            day,
            marketplace_id,
            published_at=None,
            ended_at=None,
            first_observed_traffic_day=first_observed_traffic_day,
        )
    day_start, day_end = local_day_bounds(date.fromisoformat(day), zone_name)
    events = []
    for raw in start_events or ():
        moment = _utc_moment(raw.get("at")) if isinstance(raw, dict) else None
        if moment is not None:
            events.append((moment, 1, "start", str(raw.get("source") or "confirmed_start")))
    for raw in end_events or ():
        moment = _utc_moment(raw.get("at")) if isinstance(raw, dict) else None
        if moment is not None and bool(raw.get("confirmed", True)):
            events.append((moment, 0, "end", str(raw.get("source") or "confirmed_end")))
    events.sort(key=lambda item: (item[0], item[1]))

    intervals = []
    opened = None
    for moment, _order, kind, source in events:
        if kind == "start":
            if opened is None:
                opened = (moment, source)
            continue
        if opened is not None and moment >= opened[0]:
            intervals.append((opened[0], moment, opened[1], source))
            opened = None
    if opened is not None:
        intervals.append((opened[0], None, opened[1], ""))

    for started_at, ended_at, start_source, _end_source in intervals:
        if started_at < day_end and (ended_at is None or ended_at > day_start):
            return {
                "state": ONLINE_PROVEN,
                "reason": EXISTENCE_REASON_STARTED,
                "source": start_source,
            }
    starts = [item[0] for item in events if item[2] == "start"]
    confirmed_ends = [item for item in events if item[2] == "end"]
    if starts and day_end <= min(starts):
        return {
            "state": NOT_ONLINE,
            "reason": EXISTENCE_REASON_BEFORE_START,
            "source": next(item[3] for item in events if item[2] == "start" and item[0] == min(starts)),
        }
    starts_before_day = [moment for moment in starts if moment < day_start]
    ends_before_day = [item for item in confirmed_ends if item[0] < day_start]
    starts_after_last_end = []
    if ends_before_day:
        last_end = max(ends_before_day, key=lambda item: item[0])
        starts_after_last_end = [moment for moment in starts if last_end[0] < moment < day_end]
        if not starts_after_last_end:
            later_starts = [moment for moment in starts if moment >= day_end]
            return {
                "state": NOT_ONLINE,
                "reason": (
                    EXISTENCE_REASON_BETWEEN_CYCLES
                    if later_starts and starts_before_day
                    else EXISTENCE_REASON_AFTER_CONFIRMED_END
                ),
                "source": last_end[3],
            }
    if first_observed_traffic_day and first_observed_traffic_day <= day:
        return {
            "state": ONLINE_PROVEN,
            "reason": EXISTENCE_REASON_TRAFFIC,
            "source": "observed_traffic",
        }
    return {
        "state": EXISTENCE_UNPROVEN,
        "reason": EXISTENCE_REASON_NO_DATED_EVIDENCE,
        "source": "",
    }


def listing_restriction_evidence_on_day(
    day: str,
    marketplace_id: str,
    episodes: list[dict] | tuple[dict, ...],
) -> dict:
    """Return restriction evidence separately from listing existence."""

    zone_name = marketplace_time_zone(marketplace_id)
    if not zone_name:
        return {"restricted": False, "source": "", "substatus": ""}
    day_start, day_end = local_day_bounds(date.fromisoformat(day), zone_name)
    for episode in episodes or ():
        started = _utc_moment(episode.get("startedAt"))
        cleared = _utc_moment(episode.get("clearedAt"))
        if started is None:
            continue
        if started < day_end and (cleared is None or cleared > day_start):
            return {
                "restricted": True,
                "source": str(episode.get("source") or "listing_policy_violation_detected"),
                "substatus": str(episode.get("substatus") or "correctable"),
            }
    return {"restricted": False, "source": "", "substatus": ""}


def qualify_traffic_metric(
    metric: str,
    *,
    value,
    stored_quality: str,
    listing_present_in_report: bool,
    civil_day_complete: bool,
    report_final: bool,
    all_batches_succeeded: bool,
    existence_state: str,
    collection_error: bool = False,
    rate_limited: bool = False,
    omission_semantics_proven: bool = False,
    allow_inferred_zero: bool = TRAFFIC_INFERRED_ZERO_ENABLED,
) -> dict:
    """Classify one traffic value without conflating evidence levels."""

    base = {
        "source": "ebay_traffic_report",
        "ruleVersion": TRAFFIC_QUALIFICATION_RULE_VERSION,
    }
    if str(stored_quality or "") == OBSERVED and value is not None:
        return {**base, "quality": OBSERVED, "value": value, "reason": "explicit_value"}
    if metric not in INFERABLE_TRAFFIC_METRICS:
        return {**base, "quality": TRAFFIC_UNKNOWN, "value": None, "reason": "metric_not_inferable"}
    if listing_present_in_report:
        return {**base, "quality": TRAFFIC_UNKNOWN, "value": None, "reason": "field_missing"}
    if not allow_inferred_zero:
        return {**base, "quality": TRAFFIC_UNKNOWN, "value": None, "reason": "zero_inference_disabled"}
    requirements = (
        civil_day_complete,
        report_final,
        all_batches_succeeded,
        omission_semantics_proven,
        existence_state == ONLINE_PROVEN,
        not collection_error,
        not rate_limited,
    )
    if not all(requirements):
        return {**base, "quality": TRAFFIC_UNKNOWN, "value": None, "reason": "proof_incomplete"}
    return {
        **base,
        "quality": TRAFFIC_INFERRED_ZERO,
        "value": 0,
        "reason": "complete_report_omission",
    }


def traffic_qualification_may_replace(existing_quality: str, new_quality: str) -> bool:
    """Observed data is immutable with respect to weaker qualifications."""

    if str(existing_quality or "") == OBSERVED:
        return str(new_quality or "") == OBSERVED
    if str(existing_quality or "") == TRAFFIC_INFERRED_ZERO:
        return str(new_quality or "") in {OBSERVED, TRAFFIC_INFERRED_ZERO}
    return str(new_quality or "") in {OBSERVED, TRAFFIC_INFERRED_ZERO, TRAFFIC_UNKNOWN}


def _listing_presence(conn, shop_id: int, ebay_id: str, marketplace_id: str, *, active: bool):
    """Compatibility loader delegating to the single shop existence context."""

    catalog, ends, starts = _listing_eligibility_context(conn, int(shop_id))
    item = catalog.get(str(ebay_id))
    if item is None or item.get("marketplaceId") != marketplace_id:
        return None, None
    return starts.get(str(ebay_id)), None if active else ends.get(str(ebay_id))


def _stored_number_is_activity(value, quality) -> bool:
    """A non-zero observed number is evidence the listing already had a reading."""

    if str(quality or "") != "observed" or value is None:
        return False
    text = str(value).strip()
    if not text:
        return False
    try:
        return Decimal(text) != 0
    except (InvalidOperation, ValueError):
        return True


def resolve_metric(
    *,
    family: str,
    value,
    quality,
    source: str = "",
    updated: int | None = None,
    day: str,
    marketplace_id: str,
    now: datetime,
    day_complete: bool,
    utc_closed: bool,
    retry_status: str = "",
    retry_error: str = "",
    ad_status: str = "",
    ad_error: str = "",
    future: bool = False,
    traffic_reading: str = "",
    before_listing: bool = False,
) -> dict:
    """Resolve one metric for both the daily list and the monthly sheet.

    An observed zero stays observed and a qualified report omission stays a
    labelled inferred zero. A stored ``missing`` row does not decide the state
    by itself: an open day, a failed attempt and a planned retry come first.
    Selling fees and ad spend stay uncollected until a validated report exists.
    Refund amounts stay unsynchronised until financial events are validated.
    """

    if future:
        return _status_cell("upcoming")
    if before_listing:
        return _status_cell(
            "not_applicable",
            label="Pas encore créée",
            title=_BEFORE_LISTING_TITLE,
        )
    observed_text = None if value is None else str(value).strip()
    if quality in {"observed", TRAFFIC_INFERRED_ZERO} and observed_text is not None:
        metric_quality = quality
        period_start, period_end, zone, title = "", "", "", ""
        if family == "traffic":
            confirmed = traffic_reading in {"pilot", "validated"} and traffic_daily_authorized(marketplace_id)
            if confirmed:
                zone = marketplace_time_zone(marketplace_id) or ""
                if quality == TRAFFIC_INFERRED_ZERO:
                    title = (
                        "Zéro déduit : l’annonce était absente d’un rapport eBay final, "
                        "validé et structurellement complet."
                    )
                elif traffic_reading == "pilot":
                    title = "Collecte pilote contrôlée. Les valeurs restent celles du rapprochement, sans réécriture."
            elif traffic_reading == "bounded":
                metric_quality = "unconfirmed"
                title = (
                    "Provenance mixte. Les observations déjà enregistrées sont conservées. "
                    "Cette journée n’est pas une journée locale validée."
                )
            else:
                metric_quality = "unconfirmed"
                title = (
                    "Relevé enregistré avant la validation du fuseau. "
                    "Ce n’est pas la journée civile de la marketplace."
                )
        elif family == "sales":
            period_start, period_end = _utc_period(day)
            zone = "UTC"
        warning = ""
        warning_label = ""
        if family == "ad" and _collection_failure(ad_error):
            warning = (
                "Dernière tentative publicitaire en erreur sur cette même journée. "
                "La valeur affichée reste le relevé déjà enregistré."
            )
            title = f"{title} {warning}".strip()
        return {
            "state": "observed",
            "label": observed_text or "—",
            "source": source or "",
            "quality": metric_quality,
            "periodStart": period_start,
            "periodEnd": period_end,
            "timezone": zone,
            "lastObservedAt": None if not updated else int(updated),
            "title": title,
            "warning": warning,
            "warningLabel": warning_label,
        }
    if quality == "not_applicable":
        return _status_cell("not_applicable")
    if family == "fee":
        return _status_cell("not_collected", title="Aucun frais de vente eBay validé n’alimente cette journée.")
    if family == "refund":
        return _status_cell(
            "not_synced",
            title="La source financière des remboursements n’est pas synchronisée. Une absence n’est pas un zéro.",
        )
    if family == "ad":
        if ad_status == "succeeded" and not _collection_failure(ad_error):
            return _status_cell(
                "collected",
                label=_collected_ad_zero_label(marketplace_id),
                source="ebay_marketing",
                title="Rapport publicitaire téléchargé. Aucune dépense n’y figure.",
            )
        if _collection_failure(ad_error) or ad_status == "exhausted":
            return _status_cell("error", source=ad_status, title="La tâche publicitaire a échoué. CP08 reste ouvert.")
        if ad_status in {"pending", "retry", "running", "awaiting"}:
            return _status_cell("to_recover", title="Une reprise du rapport publicitaire est prévue. Aucun montant n’est encore observé.")
        return _status_cell("not_collected", title="Aucun rapport Marketing validé. Un zéro n’est pas déduit de l’absence de vente.")
    if family == "traffic":
        if not day_complete:
            return _status_cell("pending", title="La journée civile de la marketplace n’est pas terminée.")
        collected = traffic_reading in _COLLECTED_TRAFFIC_READINGS
        active_error = "" if collected else _active_collection_error(retry_status, retry_error)
        if active_error and _failure_applies(active_error, marketplace_id):
            return _status_cell("error", title="La collecte du trafic a échoué.")
        if active_error:
            return _status_cell(
                "not_collected",
                title="Cette marketplace n’a pas été collectée. L’erreur enregistrée concerne une autre marketplace.",
            )
        if not collected and retry_status in {"pending", "retry"}:
            if not traffic_daily_authorized(marketplace_id):
                return _status_cell(
                    "suspended",
                    title=(
                        "Reprise suspendue : validation du fuseau horaire du rapport eBay "
                        "nécessaire avant tout nouvel appel."
                    ),
                )
            return _status_cell(
                "to_recover",
                title="Cette journée est inscrite dans une reprise qui peut s’exécuter.",
            )
        return _status_cell("missing", title="Journée échue, sans relevé et sans reprise identifiée.")
    if not utc_closed:
        return _status_cell("pending", title="La journée UTC des ventes n’est pas terminée.", timezone="UTC")
    return _status_cell("missing", title="Journée UTC échue, sans vente enregistrée.", timezone="UTC")


def shown_metric(value, quality) -> dict:
    """Present one stored metric while preserving inferred-zero provenance."""

    if quality in {"observed", TRAFFIC_INFERRED_ZERO}:
        text = "" if value is None else str(value).strip()
        return {
            "state": "observed",
            "quality": quality,
            "label": text or "—",
            "title": "Zéro déduit d’une omission eBay qualifiée." if quality == TRAFFIC_INFERRED_ZERO else "",
        }
    if quality == "not_applicable":
        return {"state": "not_applicable", "label": "Non applicable"}
    return {"state": "missing", "label": "Manquant"}


_CONSULTATION_MARKETS = ("EBAY_DE", "EBAY_FR", "EBAY_US", "EBAY_GB")
_AGGREGATE_LABEL = (
    "Agrégation des journées locales de chaque marketplace — périodes UTC différentes."
)


def _coverage_label(observed: int, listings: int, absent: int, absence_kind: str, partial: bool) -> str:
    """Count listings, not the sum of their impressions.

    An observed value does not make the other listings covered.
    """

    noun = "observées" if observed > 1 else "observée"
    text = f"{observed} {noun} / {listings}"
    if absent > 0 and absence_kind:
        text = f"{text} · {absent} {absence_kind}"
    if partial:
        text = f"{text} · partiel"
    return text


def _sum_text(value: object) -> str | None:
    if value is None:
        return None
    return _format_observed_total(Decimal(str(value)))


def _reading_status(marketplace_id: str, day: str, now: datetime, validated: bool) -> str:
    """A local day is ready only after it has ended and its traffic report is validated.

    The calendar date is the civil date in the marketplace zone. It is not
    shifted to the server zone.
    """

    if marketplace_time_zone(marketplace_id) is None:
        return "pending"
    if not civil_day_is_complete(marketplace_id, date.fromisoformat(day), now):
        return "pending"
    if not validated:
        return "pending"
    return "ready"


def _ratio_metric(numerator: dict, denominator: dict, *, comparable: bool) -> dict:
    """A percentage needs two observed measures on the same period.

    A zero denominator stays non applicable. Different periods stay
    non comparable, even when both numbers exist.
    """

    for state, label in (
        ("error", "Erreur"),
        ("pending", "En attente"),
        ("to_recover", "À récupérer"),
        ("suspended", "Reprise suspendue"),
        ("not_collected", "Non collecté"),
        ("not_synced", "Remboursements non synchronisés"),
        ("missing", "Manquant"),
        ("not_applicable", "Non applicable"),
    ):
        if numerator.get("state") == state or denominator.get("state") == state:
            return {"state": state, "label": label}
    observed_numerator = _observed_amount(numerator)
    observed_denominator = _observed_amount(denominator)
    if observed_numerator is None or observed_denominator is None:
        return {"state": "missing", "label": "Manquant"}
    if observed_denominator == 0:
        return {"state": "not_applicable", "label": "Non applicable"}
    if not comparable:
        return {
            "state": "not_comparable",
            "label": "Non comparable",
            "title": "Les deux mesures ne couvrent pas la même période.",
        }
    rate = (observed_numerator / observed_denominator) * Decimal(100)
    quantized = rate.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    text = format(quantized, "f").rstrip("0").rstrip(".")
    return {"state": "observed", "label": f"{text} %"}


_CANCEL_TITLE = (
    "Annulations de la journée UTC de commande. Une commande annulée n’est pas comptée comme remboursée."
)


REFUND_DATE_ATTACHMENT_AVAILABLE = False


def _refund_attachment(value: str) -> str:
    """Refund-date attachment stays unavailable until financial events exist.

    A requested ``refund`` value is ignored. The sales stay on the sale day.
    """

    if REFUND_DATE_ATTACHMENT_AVAILABLE and str(value or "").strip() == "refund":
        return "refund"
    return "sale"


def _refund_notice(attachment: str, *, validated: bool = False) -> dict:
    """Describe the observed Fulfillment refund projection without mixing currencies."""

    return {
        "validated": bool(validated),
        "attachment": attachment,
        "refundDateAttachment": REFUND_DATE_ATTACHMENT_AVAILABLE,
        "amount": None,
        "label": (
            "Par date de vente — montants Fulfillment observés. Les quantités restent manquantes "
            "quand eBay ne les précise pas. Les devises ne sont jamais additionnées."
            if validated else
            "Par date de vente — aucune lecture Fulfillment exploitable sur cette sélection. "
            "Une absence reste manquante, jamais zéro."
        ),
    }


def _day_situation(day: str, marketplace_id: str, now: datetime) -> dict:
    current = date.fromisoformat(day)
    aware = now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
    zone = marketplace_time_zone(marketplace_id)
    complete = bool(zone) and civil_day_is_complete(marketplace_id, current, aware)
    closed_at = datetime(current.year, current.month, current.day, tzinfo=timezone.utc) + timedelta(days=1)
    return {"day_complete": complete, "utc_closed": aware >= closed_at}


def _cancelled_quantity(known: int | None, units_quality: object, units_value: object) -> int | None:
    """A synced day with no sale has no cancellation.

    A stored cancellation count is kept. A day whose orders were not read
    stays missing. A positive sale without a matching line is not turned
    into zero.
    """

    if known is not None:
        return known
    if str(units_quality or "") != OBSERVED:
        return None
    text = "" if units_value is None else str(units_value).strip()
    if text in {"0", "0.0", "0.00"}:
        return 0
    return None


def _cancelled_metric(quantity: int | None, sales_state: str) -> dict:
    if quantity is None:
        if sales_state == "error":
            return {"state": "error", "label": "Erreur", "title": _CANCEL_TITLE}
        if sales_state == "pending":
            return {"state": "pending", "label": "En attente", "title": _CANCEL_TITLE}
        return {
            "state": "missing",
            "label": "Manquant",
            "title": "Les lignes de cette annonce n’ont pas été synchronisées. Une absence n’est pas zéro annulation.",
        }
    return {"state": "observed", "label": str(quantity), "title": _CANCEL_TITLE}


def _day_row(
    day: str,
    ebay_id: object,
    title: object,
    marketplace: object,
    impressions: object,
    impressions_quality: object,
    views: object,
    views_quality: object,
    units: object,
    units_quality: object,
    net_units: object,
    net_quality: object,
    refunded_units: object,
    refunded_quality: object,
    refund_amount: object,
    refund_quality: object,
    selling_fee: object,
    selling_fee_quality: object,
    cancelled_units: int | None,
    now: datetime,
    retry_status: str,
    retry_error: str,
    total_impressions: object = None,
    total_quality: object = None,
    traffic_reading: str = "",
    existence_state: str = EXISTENCE_UNPROVEN,
    image_url: str = "",
    supplier_price: object = None,
    supplier_currency: str = "",
    ebay_price: object = None,
    ebay_currency: str = "",
    ebay_price_unavailable: bool = False,
) -> dict:
    place = str(marketplace or "")
    situation = _day_situation(day, place, now)
    activity = any((
        _stored_number_is_activity(impressions, impressions_quality),
        _stored_number_is_activity(total_impressions, total_quality),
        _stored_number_is_activity(views, views_quality),
        _stored_number_is_activity(units, units_quality),
        _stored_number_is_activity(net_units, net_quality),
    ))
    shared = {
        "day": day,
        "marketplace_id": place,
        "now": now,
        "day_complete": situation["day_complete"],
        "utc_closed": situation["utc_closed"],
        "retry_status": retry_status,
        "retry_error": retry_error,
        "traffic_reading": traffic_reading,
        "before_listing": existence_state == NOT_ONLINE and not activity,
    }
    impression_cell = resolve_metric(
        family="traffic", value=impressions, quality=impressions_quality, **shared
    )
    total_cell = resolve_metric(
        family="traffic", value=total_impressions, quality=total_quality, **shared
    )
    view_cell = resolve_metric(
        family="traffic", value=views, quality=views_quality, **shared
    )
    unit_cell = resolve_metric(family="sales", value=units, quality=units_quality, **shared)
    net_cell = resolve_metric(family="sales", value=net_units, quality=net_quality, **shared)
    refunded_cell = resolve_metric(
        family="refund", value=refunded_units, quality=refunded_quality, **shared
    )
    refund_amount_cell = resolve_metric(
        family="refund", value=refund_amount, quality=refund_quality, **shared
    )
    fee_cell = resolve_metric(
        family="fee", value=selling_fee, quality=selling_fee_quality, **shared
    )
    sales_state = unit_cell["state"] if unit_cell["state"] in {"pending", "error"} else "collected"
    return {
        "ebayId": str(ebay_id),
        "title": str(title or ""),
        "imageUrl": str(image_url or ""),
        "marketplaceId": place,
        "supplierPrice": _price_payload(supplier_price, supplier_currency),
        "ebayPrice": _price_payload(ebay_price, ebay_currency),
        "ebayPriceUnavailable": bool(ebay_price_unavailable),
        "existenceState": existence_state,
        "impressions": impression_cell,
        "totalImpressions": total_cell,
        "views": view_cell,
        "unitsSold": unit_cell,
        "unitsNet": net_cell,
        "unitsCancelled": _cancelled_metric(cancelled_units, sales_state),
        "sellingFee": fee_cell,
        "unitsRefunded": refunded_cell,
        "refundAmount": refund_amount_cell,
        "clickRate": _ratio_metric(
            view_cell, impression_cell, comparable=traffic_reading != "bounded",
        ),
        "conversionRate": _ratio_metric(unit_cell, view_cell, comparable=False),
    }


def _utc_moment(value: object) -> datetime | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(int(value), timezone.utc)
    text = str(value).strip()
    if not text:
        return None
    if text.isdigit():
        return datetime.fromtimestamp(int(text), timezone.utc)
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment


def _price_payload(value: object, currency: object) -> dict | None:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return {"value": format(amount, "f"), "currency": str(currency or "").upper()}


def _listing_eligibility_context(conn, shop_id: int) -> tuple[dict, dict, dict]:
    """Load the stable eligibility inputs once for one shop."""
    catalog: dict[str, dict] = {}
    for ebay_id, title, image_url, market, state, created in _optional_rows(
        conn,
        """
        SELECT ebayId, IFNULL(title, ''), IFNULL(imageUrl, ''), marketplaceId,
               IFNULL(remoteState, ''), IFNULL(created, 0)
        FROM ebayDiscoveredListings WHERE shopId=?
        """,
        (int(shop_id),),
    ):
        catalog[str(ebay_id)] = {
            "ebayId": str(ebay_id),
            "title": str(title or ""),
            "imageUrl": str(image_url or ""),
            "marketplaceId": str(market or ""),
            "discovered": int(created or 0),
            "active": str(state or "") == "active",
            "fromHistory": False,
            "supplierPrice": None,
            "supplierCurrency": "",
            "ebayPrice": None,
            "ebayCurrency": "",
            "ebayQuantity": None,
            "ebayPriceUnavailable": False,
        }
    for ebay_id, current_price, currency, product_id, quantity, last_api, last_csv in _optional_rows(
        conn,
        """
        SELECT ebayId, currentPrice, IFNULL(currency, ''), productId, availableQuantity,
               IFNULL(lastSeenApiAt, 0), IFNULL(lastSeenCsvAt, 0)
        FROM ebayDiscoveredListings WHERE shopId=?
        """,
        (int(shop_id),),
    ):
        item = catalog.get(str(ebay_id))
        if item is None:
            continue
        item.update({
            "ebayPrice": current_price,
            "ebayCurrency": str(currency or ""),
            "productId": product_id,
            "ebayQuantity": quantity,
            "lastDiscoveredAt": max(int(last_api or 0), int(last_csv or 0)),
        })
    for ebay_id, quantity, price, synced_at in _optional_rows(
        conn,
        "SELECT ebayId, quantity, price, lastSyncedAt FROM ebayListingSyncState WHERE shopId=?",
        (int(shop_id),),
    ):
        item = catalog.get(str(ebay_id))
        if item is not None and int(synced_at or 0) >= int(item.get("lastDiscoveredAt") or 0):
            item["ebayPrice"] = price
            item["ebayQuantity"] = quantity
    for ebay_id, supplier_price, source_url in _optional_rows(
        conn,
        """
        SELECT listing.ebayId, product.price, product.url
        FROM ebayDiscoveredListings AS listing
        JOIN products AS product ON product.id=listing.productId
        WHERE listing.shopId=?
        """,
        (int(shop_id),),
    ):
        item = catalog.get(str(ebay_id))
        if item is None:
            continue
        item["supplierPrice"] = supplier_price
        item["supplierCurrency"] = infer_source_currency(
            source_url, item.get("ebayCurrency") or ""
        )
    for ebay_id, historical_price in _optional_rows(
        conn,
        """
        SELECT listing.ebayId,
               (SELECT change.value
                FROM supplierOfferChanges AS change
                WHERE change.productId=listing.productId
                  AND change.field='supplier_price'
                  AND CAST(change.value AS REAL)>0
                ORDER BY change.observedAt DESC
                LIMIT 1)
        FROM ebayDiscoveredListings AS listing
        WHERE listing.shopId=?
        """,
        (int(shop_id),),
    ):
        item = catalog.get(str(ebay_id))
        if item is None:
            continue
        try:
            ebay_amount = Decimal(str(item.get("ebayPrice")))
            supplier_amount = Decimal(str(item.get("supplierPrice")))
        except (InvalidOperation, TypeError, ValueError):
            supplier_amount = Decimal("0")
            try:
                ebay_amount = Decimal(str(item.get("ebayPrice")))
            except (InvalidOperation, TypeError, ValueError):
                continue
        if ebay_amount != UNAVAILABLE_LISTING_PRICE:
            continue
        if historical_price is not None:
            item["supplierPrice"] = historical_price
        elif supplier_amount <= 0:
            item["supplierPrice"] = None
    for ebay_id, historical_price in _optional_rows(
        conn,
        """
        SELECT listing.ebayId,
               (SELECT change.value
                FROM ebayListingFieldChanges AS change
                WHERE change.shopId=listing.shopId
                  AND change.ebayId=listing.ebayId
                  AND change.field='sale_price'
                  AND CAST(change.value AS REAL)>0
                  AND CAST(change.value AS REAL)<>CAST(? AS REAL)
                ORDER BY change.observedAt DESC
                LIMIT 1)
        FROM ebayDiscoveredListings AS listing
        WHERE listing.shopId=?
        """,
        (str(UNAVAILABLE_LISTING_PRICE), int(shop_id)),
    ):
        item = catalog.get(str(ebay_id))
        if item is None:
            continue
        try:
            current_price = Decimal(str(item.get("ebayPrice")))
            current_quantity = int(item.get("ebayQuantity"))
        except (InvalidOperation, TypeError, ValueError):
            continue
        if current_price != UNAVAILABLE_LISTING_PRICE or current_quantity > 0:
            continue
        item["ebayPriceUnavailable"] = True
        # The sentinel protects an out-of-stock listing; it is not a price a
        # seller can interpret. Expose the last commercial price instead.
        item["ebayPrice"] = historical_price if historical_price is not None else None
    ends: dict[str, datetime] = {}
    lifecycle_start_events: dict[str, list[dict]] = {}
    lifecycle_end_events: dict[str, list[dict]] = {}

    def add_lifecycle_event(target: dict[str, list[dict]], item_id: str, event: dict) -> None:
        target.setdefault(item_id, []).append(event)

    for ebay_id, title, market, state, occurred in _optional_rows(
        conn,
        """
        SELECT ebayId, IFNULL(title, ''), marketplaceId, state, occurredAt
        FROM ebayListingHistory WHERE shopId=?
        """,
        (int(shop_id),),
    ):
        moment = _utc_moment(occurred)
        key = str(ebay_id)
        # A restriction is not an eBay EndTime. Only the explicit application
        # end workflow is a confirmed lifecycle bound here.
        if moment is not None and str(state or "") == "manual_ended":
            previous = ends.get(key)
            if previous is None or moment < previous:
                ends[key] = moment
            add_lifecycle_event(
                lifecycle_end_events,
                key,
                {
                    "at": moment,
                    "source": "listing_history.manual_ended",
                    "confirmed": True,
                },
            )
        if key in catalog or str(market or "") in {"", "EBAY_UNKNOWN"}:
            continue
        if str(state or "") not in {"manual_ended", "restricted"}:
            continue
        catalog[key] = {
            "ebayId": key,
            "title": str(title or ""),
            "imageUrl": "",
            "marketplaceId": str(market or ""),
            "discovered": 0,
            "active": False,
            "fromHistory": True,
            "supplierPrice": None,
            "supplierCurrency": "",
            "ebayPrice": None,
            "ebayCurrency": "",
        }
    for ebay_id, created, details_json in _optional_rows(
        conn,
        """
        SELECT subjectId, created, detailsJson FROM ebayActivityEvents
        WHERE shopId=? AND action='listing_ended_by_seller'
        """,
        (int(shop_id),),
    ):
        try:
            end_details = json.loads(details_json or "{}")
        except (TypeError, json.JSONDecodeError):
            end_details = {}
        moment = _utc_moment(end_details.get("endTime")) or _utc_moment(created)
        key = str(ebay_id or "")
        if not key or key not in catalog or moment is None:
            continue
        previous = ends.get(key)
        if previous is None or moment < previous:
            ends[key] = moment
        add_lifecycle_event(
            lifecycle_end_events,
            key,
            {
                "at": moment,
                "source": str(
                    end_details.get("endSource") or "listing_ended_by_seller"
                ),
                "confirmed": bool(end_details.get("endConfirmed", True)),
            },
        )
    starts: dict[str, datetime] = {}

    def keep_lifecycle_start(item_id: str, moment: datetime) -> None:
        """Keep the start of the lifecycle that is relevant to the projection.

        Without a known end, the earliest trustworthy start describes the
        listing. After a confirmed end, an active projection requires a new
        start strictly after that end; older publication evidence belongs to
        the completed lifecycle.
        """

        item = catalog.get(item_id)
        if item is None:
            return
        confirmed_end = ends.get(item_id)
        if item.get("active") and confirmed_end is not None and moment <= confirmed_end:
            return
        previous = starts.get(item_id)
        if previous is None or moment < previous:
            starts[item_id] = moment

    for ebay_id, start_time, marketplace_id in _optional_rows(
        conn,
        "SELECT ebayId, startTime, marketplaceId FROM ebayListingStartTimes WHERE shopId=?",
        (int(shop_id),),
    ):
        moment = _utc_moment(start_time)
        item = catalog.get(str(ebay_id))
        if moment is None or item is None or str(marketplace_id or "") != item["marketplaceId"]:
            continue
        add_lifecycle_event(
            lifecycle_start_events,
            str(ebay_id),
            {"at": moment, "source": "ebayListingStartTimes.StartTime"},
        )
        keep_lifecycle_start(str(ebay_id), moment)
    for created, marketplace_id, details in _optional_rows(
        conn,
        """
        SELECT created, marketplaceId, detailsJson FROM ebayActivityEvents
        WHERE shopId=? AND action IN ('published_live', 'published_out_of_stock')
        """,
        (int(shop_id),),
    ):
        try:
            item_id = str(json.loads(details or "{}").get("listingId") or "")
        except json.JSONDecodeError:
            continue
        item = catalog.get(item_id)
        moment = _utc_moment(created)
        if item is None or moment is None or str(marketplace_id or "") != item["marketplaceId"]:
            continue
        add_lifecycle_event(
            lifecycle_start_events,
            item_id,
            {"at": moment, "source": "activity.published"},
        )
        keep_lifecycle_start(item_id, moment)
    for ebay_id, marketplace_id, published_at in _optional_rows(
        conn,
        """
        SELECT offer.listingId, offer.marketplaceId, offer.publishedAt
        FROM ebayPendingReviewOffers AS offer
        JOIN shopEbayAccounts AS account ON account.ebayAccountId=offer.ebayAccountId
        WHERE account.shopId=? AND offer.listingId!=''
        """,
        (int(shop_id),),
    ):
        item = catalog.get(str(ebay_id))
        moment = _utc_moment(published_at)
        if item is None or moment is None or str(marketplace_id or "") != item["marketplaceId"]:
            continue
        add_lifecycle_event(
            lifecycle_start_events,
            str(ebay_id),
            {"at": moment, "source": "pending_offer.publishedAt"},
        )
        keep_lifecycle_start(str(ebay_id), moment)

    restriction_episodes: dict[str, dict[int, dict]] = {}
    for ebay_id, created, details_json in _optional_rows(
        conn,
        """SELECT subjectId, created, detailsJson FROM ebayActivityEvents
           WHERE shopId=? AND action='listing_policy_violation_detected'""",
        (int(shop_id),),
    ):
        key = str(ebay_id or "")
        if key not in catalog:
            continue
        try:
            details = json.loads(details_json or "{}")
        except (TypeError, json.JSONDecodeError):
            details = {}
        try:
            started_at = int(details.get("firstDetectedAt") or created)
        except (TypeError, ValueError):
            continue
        restriction_episodes.setdefault(key, {})[started_at] = {
            "startedAt": started_at,
            "clearedAt": None,
            "source": "listing_policy_violation_detected",
            "substatus": str(details.get("restrictionSubstatus") or "correctable"),
        }
    for ebay_id, created, details_json in _optional_rows(
        conn,
        """SELECT subjectId, created, detailsJson FROM ebayActivityEvents
           WHERE shopId=? AND action='ebay_restriction_cleared'""",
        (int(shop_id),),
    ):
        key = str(ebay_id or "")
        if key not in catalog:
            continue
        try:
            details = json.loads(details_json or "{}")
            started_at = int(details.get("episodeStartedAt") or 0)
            cleared_at = int(created)
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        if started_at <= 0:
            continue
        episode = restriction_episodes.setdefault(key, {}).setdefault(
            started_at,
            {
                "startedAt": started_at,
                "source": "restriction_history",
                "substatus": "correctable",
            },
        )
        episode["clearedAt"] = cleared_at

    for item_id, item in catalog.items():
        item["lifecycleStartEvents"] = sorted(
            lifecycle_start_events.get(item_id, []), key=lambda event: event["at"]
        )
        item["lifecycleEndEvents"] = sorted(
            lifecycle_end_events.get(item_id, []), key=lambda event: event["at"]
        )
        item["restrictionEpisodes"] = sorted(
            restriction_episodes.get(item_id, {}).values(),
            key=lambda episode: int(episode.get("startedAt") or 0),
        )
    return catalog, ends, starts


def _current_active_listing_ids(conn, shop_id: int) -> set[str]:
    """Current Performance scope follows the current remote projection.

    A prior manual end belongs to an earlier lifecycle. If eBay reports the
    same item active again, that current evidence wins and avoids excluding a
    legitimate relist forever.
    """

    active = {
        str(row[0])
        for row in _optional_rows(
            conn,
            """SELECT ebayId FROM ebayDiscoveredListings
               WHERE shopId=? AND remoteState='active'""",
            (int(shop_id),),
        )
    }
    confirmed_ends: dict[str, datetime] = {}

    def keep_latest_end(item_id: object, raw_moment: object) -> None:
        key = str(item_id or "")
        moment = _utc_moment(raw_moment)
        if not key or moment is None:
            return
        previous = confirmed_ends.get(key)
        if previous is None or moment > previous:
            confirmed_ends[key] = moment

    for item_id, raw_moment in _optional_rows(
        conn,
        """SELECT ebayId, occurredAt FROM ebayListingHistory
           WHERE shopId=? AND state='manual_ended'""",
        (int(shop_id),),
    ):
        keep_latest_end(item_id, raw_moment)
    for item_id, raw_moment in _optional_rows(
        conn,
        """SELECT subjectId, created FROM ebayActivityEvents
           WHERE shopId=? AND action='listing_ended_by_seller'""",
        (int(shop_id),),
    ):
        keep_latest_end(item_id, raw_moment)

    lifecycle_starts: dict[str, datetime] = {}

    def keep_latest_start(item_id: object, raw_moment: object) -> None:
        key = str(item_id or "")
        moment = _utc_moment(raw_moment)
        if key not in active or moment is None:
            return
        previous = lifecycle_starts.get(key)
        if previous is None or moment > previous:
            lifecycle_starts[key] = moment

    for item_id, raw_moment in _optional_rows(
        conn,
        "SELECT ebayId, startTime FROM ebayListingStartTimes WHERE shopId=?",
        (int(shop_id),),
    ):
        keep_latest_start(item_id, raw_moment)
    for raw_moment, details in _optional_rows(
        conn,
        """SELECT created, detailsJson FROM ebayActivityEvents
           WHERE shopId=? AND action IN ('published_live', 'published_out_of_stock')""",
        (int(shop_id),),
    ):
        try:
            item_id = json.loads(details or "{}").get("listingId")
        except json.JSONDecodeError:
            continue
        keep_latest_start(item_id, raw_moment)
    for item_id, raw_moment in _optional_rows(
        conn,
        """SELECT offer.listingId, offer.publishedAt
           FROM ebayPendingReviewOffers AS offer
           JOIN shopEbayAccounts AS account
             ON account.ebayAccountId=offer.ebayAccountId
           WHERE account.shopId=? AND offer.listingId!=''""",
        (int(shop_id),),
    ):
        keep_latest_start(item_id, raw_moment)

    return {
        item_id
        for item_id in active
        if item_id not in confirmed_ends
        or (
            item_id in lifecycle_starts
            and lifecycle_starts[item_id] > confirmed_ends[item_id]
        )
    }


def _listing_day_signals(conn, shop_id: int, days: list[str]) -> tuple[dict, dict, dict]:
    """Load traffic evidence for a whole period in one pass."""
    if not days:
        return {}, {}, {}
    recorded: dict[str, set[str]] = {day: set() for day in days}
    observed: dict[str, set[str]] = {day: set() for day in days}
    for ebay_id, metric_day, quality in _optional_rows(
        conn,
        """
        SELECT ebayId, day, quality FROM ebayListingDailyMetricsVertical
        WHERE shopId=? AND day>=? AND day<=?
          AND metric IN ('impressions', 'total_impressions', 'views')
        """,
        (int(shop_id), days[0], days[-1]),
    ):
        key = str(metric_day)
        if key not in recorded:
            continue
        recorded[key].add(str(ebay_id))
        if str(quality or "") == OBSERVED:
            observed[key].add(str(ebay_id))
    first_observed = {
        str(ebay_id): str(first_day)
        for ebay_id, first_day in _optional_rows(
            conn,
            """SELECT ebayId, MIN(day) FROM ebayListingDailyMetricsVertical
               WHERE shopId=? AND day<=? AND quality=?
                 AND metric IN ('impressions', 'total_impressions', 'views')
               GROUP BY ebayId""",
            (int(shop_id), days[-1], OBSERVED),
        )
    }
    return recorded, observed, first_observed


def _eligible_from_context(
    catalog: dict[str, dict],
    ends: dict[str, datetime],
    starts: dict[str, datetime],
    day: str,
    recorded: set[str],
    observed: set[str],
    first_observed: dict[str, str],
) -> list[dict]:
    chosen = []
    for item in catalog.values():
        zone_name = marketplace_time_zone(item["marketplaceId"])
        if not zone_name:
            continue
        proven = starts.get(item["ebayId"])
        if item["fromHistory"] and proven is None and item["ebayId"] not in recorded:
            continue
        ended = None if item["active"] else ends.get(item["ebayId"])
        evidence = listing_lifecycle_evidence_on_day(
            day,
            item["marketplaceId"],
            start_events=(
                item.get("lifecycleStartEvents")
                or ([{"at": proven, "source": "confirmed_start"}] if proven else [])
            ),
            end_events=(
                item.get("lifecycleEndEvents")
                or (
                    [{"at": ended, "source": "confirmed_end", "confirmed": True}]
                    if ended else []
                )
            ),
            first_observed_traffic_day=first_observed.get(item["ebayId"]),
        )
        existence = evidence["state"]
        if existence == NOT_ONLINE:
            continue
        restriction = listing_restriction_evidence_on_day(
            day, item["marketplaceId"], item.get("restrictionEpisodes") or []
        )
        chosen.append({
            **item,
            "listedAt": 0 if proven is None else int(proven.timestamp()),
            "existenceState": existence,
            "existenceReason": evidence["reason"],
            "existenceSource": evidence["source"],
            "existed": existence == ONLINE_PROVEN,
            "restrictedOnDay": restriction["restricted"],
            "restrictionSubstatusOnDay": restriction["substatus"],
        })
    chosen.sort(key=lambda item: (item["marketplaceId"], item["ebayId"]))
    return chosen


def _listings_eligible_for_days(conn, shop_id: int, days: list[str]) -> dict[str, list[dict]]:
    """Listings eligible on each day, without repeating catalog queries."""
    if not days:
        return {}
    ordered_days = sorted(dict.fromkeys(days))
    catalog, ends, starts = _listing_eligibility_context(conn, shop_id)
    recorded, observed, first_observed = _listing_day_signals(conn, shop_id, ordered_days)
    return {
        day: _eligible_from_context(
            catalog,
            ends,
            starts,
            day,
            recorded.get(day, set()),
            observed.get(day, set()),
            first_observed,
        )
        for day in ordered_days
    }


def _listings_eligible_on_day(conn, shop_id: int, day: str) -> list[dict]:
    """Listings that could be online on this civil day."""
    return _listings_eligible_for_days(conn, shop_id, [day]).get(day, [])


def list_shop_day_performance(
    shop_id: int,
    *,
    day: str | None = None,
    marketplace_id: str = "",
    search: str = "",
    limit: int = 50,
    offset: int = 0,
    database: str | Path = DATABASE,
    now: datetime | None = None,
    refund_attachment: str = "sale",
) -> dict:
    """Page one civil date. Each marketplace keeps its own local day.

    Sales stay on the UTC day stored under the same calendar label.
    """

    initialize_performance_collection(database)
    page_size = min(max(int(limit), 1), 100)
    start = max(int(offset), 0)
    shop = int(shop_id)
    attachment = _refund_attachment(refund_attachment)
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    with connect_database(database) as conn:
        days = [
            str(row[0])
            for row in conn.execute(
                "SELECT DISTINCT day FROM ebayListingDailyMetricsVertical WHERE shopId=? ORDER BY day DESC",
                (shop,),
            )
        ]
        requested = str(day or "").strip()
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", requested):
            selected = requested
        else:
            completed = last_completed_civil_day("EBAY_FR", moment).isoformat()
            selected = completed if completed in days else next(
                (item for item in days if item <= completed),
                days[0] if days else "",
            )
        if not selected:
            return {
                "day": "", "days": days, "summary": [], "rows": [], "total": 0,
                "aggregate": None, "refundAttachment": attachment, "refunds": _refund_notice(attachment),
                "limit": page_size, "offset": start,
            }
        if selected not in days:
            days = [selected, *days]
        current_active_ids = _current_active_listing_ids(conn, shop)
        eligible = [
            item for item in _listings_eligible_on_day(conn, shop, selected)
            if str(item["ebayId"]) in current_active_ids
        ]
        market_filter = str(marketplace_id or "").strip()
        term = str(search or "").strip().casefold()
        visible = [
            item for item in eligible
            if (not market_filter or item["marketplaceId"] == market_filter)
            and (
                not term
                or term in item["ebayId"].casefold()
                or term in item["title"].casefold()
            )
        ]
        total = len(visible)
        page_items = visible[start:start + page_size]
        metric_names = (
            IMPRESSIONS, TOTAL_IMPRESSIONS, VIEWS, UNITS_SOLD, UNITS_NET,
            UNITS_REFUNDED, REFUND_AMOUNT, SELLING_FEE,
        )
        stored_metrics: dict[tuple[str, str], tuple] = {}
        if eligible:
            placeholders = ",".join("?" * len(eligible))
            for ebay_id, metric, value, quality in conn.execute(
                f"""
                SELECT ebayId, metric, value, quality FROM ebayListingDailyMetricsVertical
                WHERE shopId=? AND day=? AND metric IN ({",".join("?" * len(metric_names))})
                  AND ebayId IN ({placeholders})
                """,
                (shop, selected, *metric_names, *[item["ebayId"] for item in eligible]),
            ):
                stored_metrics[(str(ebay_id), str(metric))] = (value, quality)
        summary_stats: dict[str, dict] = {}
        for item in eligible:
            bucket = summary_stats.setdefault(item["marketplaceId"], {
                "listings": 0,
                "impressionsObserved": 0,
                "impressionsMissing": 0,
                "impressions": None,
                "views": None,
                "unitsSold": None,
            })
            bucket["listings"] += 1
            impression_value, impression_quality = stored_metrics.get((item["ebayId"], "impressions"), (None, None))
            if str(impression_quality or "") == OBSERVED:
                bucket["impressionsObserved"] += 1
                amount = Decimal(str(impression_value))
                bucket["impressions"] = amount if bucket["impressions"] is None else bucket["impressions"] + amount
            else:
                bucket["impressionsMissing"] += 1
            for metric, key in (("views", "views"), ("units_sold", "unitsSold")):
                value, quality = stored_metrics.get((item["ebayId"], metric), (None, None))
                if str(quality or "") != OBSERVED or value is None:
                    continue
                amount = Decimal(str(value))
                bucket[key] = amount if bucket[key] is None else bucket[key] + amount
        fetched = []
        for item in page_items:
            impressions, impressions_quality = stored_metrics.get((item["ebayId"], "impressions"), (None, None))
            total_impressions, total_quality = stored_metrics.get((item["ebayId"], "total_impressions"), (None, None))
            views, views_quality = stored_metrics.get((item["ebayId"], "views"), (None, None))
            units, units_quality = stored_metrics.get((item["ebayId"], "units_sold"), (None, None))
            net_units, net_quality = stored_metrics.get((item["ebayId"], "units_net"), (None, None))
            refunded_units, refunded_quality = stored_metrics.get((item["ebayId"], UNITS_REFUNDED), (None, None))
            refund_amount, refund_quality = stored_metrics.get((item["ebayId"], REFUND_AMOUNT), (None, None))
            selling_fee, selling_fee_quality = stored_metrics.get((item["ebayId"], SELLING_FEE), (None, None))
            fetched.append((
                item["ebayId"], item["title"], item["marketplaceId"],
                impressions, impressions_quality, total_impressions, total_quality,
                views, views_quality, units, units_quality, net_units, net_quality,
                refunded_units, refunded_quality, refund_amount, refund_quality,
                selling_fee, selling_fee_quality,
                item.get("existenceState", EXISTENCE_UNPROVEN),
                item.get("imageUrl", ""),
                item.get("supplierPrice"), item.get("supplierCurrency", ""),
                item.get("ebayPrice"), item.get("ebayCurrency", ""),
                item.get("ebayPriceUnavailable", False),
            ))
        historical = {
            str(row[0])
            for row in conn.execute(
                """
                SELECT DISTINCT l.marketplaceId
                FROM ebayListingDailyMetricsVertical m
                JOIN ebayDiscoveredListings l
                  ON l.shopId=m.shopId AND l.ebayId=m.ebayId
                WHERE m.shopId=?
                """,
                (shop,),
            )
            if row[0]
        }
        readings = {
            str(row[0]): str(row[1])
            for row in conn.execute(
                """
                SELECT marketplaceId, status FROM ebayListingTrafficDays
                WHERE shopId=? AND day=?
                """,
                (shop, selected),
            )
        }
        france_reconciliation = (
            describe_france_traffic_reconciliation(shop, selected, database=database)
            if readings.get("EBAY_FR") == "bounded"
            else None
        )
        validated = {
            market for market, reading in readings.items() if reading in {"pilot", "validated"}
        }
        retry = conn.execute(
            """
            SELECT status, lastError FROM ebayListingPerformanceRetries
            WHERE shopId=? AND day=?
            """,
            (shop, selected),
        ).fetchone()
        cancelled_by_listing: dict[str, int] = {}
        if fetched:
            placeholders = ",".join("?" * len(fetched))
            for ebay_id, quantity in conn.execute(
                f"""
                SELECT ebayId,
                       SUM(CASE WHEN cancelState='CANCELED' THEN CAST(quantity AS INTEGER) ELSE 0 END)
                FROM ebayOrderLines
                WHERE shopId=? AND utcDay=? AND ebayId IN ({placeholders})
                GROUP BY ebayId
                """,
                (shop, selected, *[str(row[0]) for row in fetched]),
            ):
                cancelled_by_listing[str(ebay_id)] = int(quantity or 0)
    stats = {
        str(marketplace): {
            "listings": int(bucket["listings"]),
            "impressionsObserved": int(bucket["impressionsObserved"]),
            "impressionsMissing": int(bucket["impressionsMissing"]),
            "impressions": _sum_text(bucket["impressions"]),
            "views": _sum_text(bucket["views"]),
            "unitsSold": _sum_text(bucket["unitsSold"]),
        }
        for marketplace, bucket in summary_stats.items()
    }
    cards = []
    impression_total = None
    view_total = None
    unit_total = None
    pending_markets = 0
    retry_status = "" if retry is None else str(retry[0] or "")
    retry_error = "" if retry is None else str(retry[1] or "")
    active_error = _active_collection_error(retry_status, retry_error)
    for market in _CONSULTATION_MARKETS:
        item = stats.get(market)
        active = 0 if item is None else item["listings"]
        if active == 0 and market not in historical:
            continue
        status = _reading_status(market, selected, moment, market in validated)
        if status != "ready":
            pending_markets += 1
        zone_name = marketplace_time_zone(market) or ""
        mixed = readings.get(market) == "bounded"
        reconciliation = france_reconciliation if market == "EBAY_FR" and mixed else None
        if item and item["impressions"] is not None and not mixed:
            impression_total = (impression_total or Decimal(0)) + Decimal(item["impressions"])
        if item and item["views"] is not None and not mixed:
            view_total = (view_total or Decimal(0)) + Decimal(item["views"])
        if item and item["unitsSold"] is not None:
            unit_total = (unit_total or Decimal(0)) + Decimal(item["unitsSold"])
        observed_count = 0 if item is None else item["impressionsObserved"]
        absent_count = 0 if item is None else item["impressionsMissing"]
        day_complete = bool(zone_name) and civil_day_is_complete(market, date.fromisoformat(selected), moment)
        collected = readings.get(market, "") in _COLLECTED_TRAFFIC_READINGS
        market_failed = bool(active_error) and not collected and _failure_applies(active_error, market)
        day_suspended = (
            retry_status in {"pending", "retry"}
            and not market_failed
            and not collected
            and not traffic_daily_authorized(market)
        )
        coverage_partial = day_complete and active > 0 and observed_count < active
        if not day_complete:
            absence_kind = "en attente"
        elif market_failed and absent_count:
            absence_kind = "en erreur"
        elif active_error and not collected and absent_count:
            absence_kind = "non collectées"
        elif day_suspended and absent_count:
            absence_kind = "en reprise suspendue"
        else:
            absence_kind = "absentes"
        cards.append({
            "marketplaceId": market,
            "timeZone": zone_name,
            "day": selected,
            "period": f"00:00–24:00, {zone_name}" if zone_name else "",
            "activeListings": active,
            "historical": market in historical,
            "listings": active,
            "impressionsObserved": observed_count,
            "impressionsMissing": absent_count,
            "coveragePartial": coverage_partial,
            "absenceKind": absence_kind,
            "coverageLabel": _coverage_label(observed_count, active, absent_count, absence_kind, coverage_partial),
            "impressions": None if item is None else item["impressions"],
            "views": None if item is None else item["views"],
            "unitsSold": None if item is None else item["unitsSold"],
            "status": status,
            "statusLabel": _traffic_status_label(
                market, readings.get(market, ""), status, mixed, reconciliation,
            ),
            "trafficReading": readings.get(market, ""),
            "mixedProvenance": mixed,
            "reconciliationLabel": "" if reconciliation is None else reconciliation["label"],
            "historicalDivergences": 0 if reconciliation is None else reconciliation["divergenceCount"],
            "salesConvention": "utc",
        })
    absence_kinds = {card["absenceKind"] for card in cards if card["impressionsMissing"]}
    aggregate_absence = absence_kinds.pop() if len(absence_kinds) == 1 else "absentes"
    observed_listings = sum(card["impressionsObserved"] for card in cards)
    listed = sum(card["listings"] for card in cards)
    absent_listings = sum(card["impressionsMissing"] for card in cards)
    coverage_partial = any(card["coveragePartial"] for card in cards)
    refund_validated = any(
        str(row[16] or "") == OBSERVED or str(row[14] or "") == OBSERVED
        for row in fetched
    )
    return {
        "day": selected,
        "days": days,
        "summary": cards,
        "aggregate": {
            "label": _AGGREGATE_LABEL,
            "partial": pending_markets > 0 or coverage_partial,
            "coveragePartial": coverage_partial,
            "coverageLabel": _coverage_label(
                observed_listings, listed, absent_listings, aggregate_absence, coverage_partial,
            ),
            "impressions": None if impression_total is None else _format_observed_total(impression_total),
            "views": None if view_total is None else _format_observed_total(view_total),
            "unitsSold": None if unit_total is None else _format_observed_total(unit_total),
            "marketsPending": pending_markets,
            "marketsShown": len(cards),
        },
        "refundAttachment": attachment,
        "refunds": _refund_notice(attachment, validated=refund_validated),
        "rows": _with_traffic_reconciliation([
            _day_row(
                selected,
                ebay_id, title, marketplace,
                impressions, impressions_quality,
                views, views_quality,
                units, units_quality,
                net_units, net_quality,
                refunded_units, refunded_quality,
                refund_amount, refund_quality,
                selling_fee, selling_fee_quality,
                _cancelled_quantity(cancelled_by_listing.get(str(ebay_id)), units_quality, units),
                moment,
                "" if retry is None else str(retry[0] or ""),
                "" if retry is None else str(retry[1] or ""),
                total_impressions,
                total_quality,
                readings.get(str(marketplace), ""),
                existence_state,
                image_url,
                supplier_price,
                supplier_currency,
                ebay_price,
                ebay_currency,
                ebay_price_unavailable,
            )
            for (
                ebay_id, title, marketplace,
                impressions, impressions_quality,
                total_impressions, total_quality,
                views, views_quality,
                units, units_quality,
                net_units, net_quality,
                refunded_units, refunded_quality,
                refund_amount, refund_quality,
                selling_fee, selling_fee_quality,
                existence_state,
                image_url,
                supplier_price, supplier_currency,
                ebay_price, ebay_currency, ebay_price_unavailable,
            ) in fetched
        ], france_reconciliation),
        "total": total,
        "limit": page_size,
        "offset": start,
    }


def _period_bounds(start_day: str, end_day: str) -> tuple[date, date, list[str]]:
    try:
        first = date.fromisoformat(str(start_day or ""))
        last = date.fromisoformat(str(end_day or ""))
    except ValueError as exc:
        raise PerformanceCollectionError("startDay and endDay must use YYYY-MM-DD") from exc
    if last < first:
        raise PerformanceCollectionError("endDay must be on or after startDay")
    if (last - first).days >= SCORE_WINDOW_DAYS:
        raise PerformanceCollectionError(
            f"performance periods are limited to {SCORE_WINDOW_DAYS} days"
        )
    days = []
    cursor = first
    while cursor <= last:
        days.append(cursor.isoformat())
        cursor += timedelta(days=1)
    return first, last, days


def _period_metric(
    total: Decimal,
    observed: int,
    eligible: int,
    label: str,
    *,
    inferred: int = 0,
    monetary: bool = False,
) -> dict:
    usable = observed + inferred
    if usable <= 0:
        return {
            "state": "missing",
            "quality": "missing",
            "label": "Manquant",
            "title": f"{label} : aucune journée observée sur {eligible} journée(s) éligible(s).",
            "observedDays": 0,
            "inferredZeroDays": 0,
            "eligibleDays": eligible,
        }
    evidence = f"{observed} journée(s) observée(s)"
    if inferred:
        evidence += f" et {inferred} journée(s) à zéro déduit"
    return {
        "state": "observed",
        "quality": "observed" if inferred == 0 else ("inferred_zero" if observed == 0 else "mixed"),
        "label": f"{total:.2f}" if monetary else _format_observed_total(total),
        "title": f"{label} : somme de {evidence} sur {eligible} éligible(s).",
        "observedDays": observed,
        "inferredZeroDays": inferred,
        "eligibleDays": eligible,
        "partial": usable < eligible,
    }


_PERFORMANCE_SORT_FIELDS = {
    "title", "ebayId", "marketplaceId", "diagnosticScore",
    "supplierPrice", "ebayPrice",
    "visibility", "attractiveness", "conversion", "availabilityRate",
    "impressions", "totalImpressions", "views", "unitsSold", "unitsNet",
    "sellingFee", "unitsCancelled", "unitsRefunded", "refundAmount", "clickRate", "conversionRate",
    "advicePriority", "adviceConfidence", "adviceType",
}


def _natural_text_key(value: object) -> tuple:
    return tuple(
        (0, int(part)) if part.isdigit() else (1, part.casefold())
        for part in re.split(r"(\d+)", str(value or ""))
    )


def _performance_metric_decimal(cell: object) -> Decimal | None:
    if not isinstance(cell, dict) or cell.get("state") != "observed":
        return None
    try:
        return Decimal(str(cell.get("label") or "").replace("%", "").strip())
    except InvalidOperation:
        return None


def _performance_sort_value(row: dict, field: str):
    if field in {"title", "ebayId", "marketplaceId"}:
        return _natural_text_key(row.get(field))
    if field == "diagnosticScore":
        score = row.get("diagnosticScore") or {}
        return score.get("value") if score.get("state") in {"available", "partial"} else None
    if field in {"visibility", "attractiveness", "conversion"}:
        score = row.get("diagnosticScore") or {}
        component = next((item for item in score.get("components", []) if item.get("id") == field), None)
        return None if component is None else int(component.get("score", 0))
    if field == "availabilityRate":
        availability = row.get("availabilityRate") or {}
        return availability.get("value") if availability.get("state") == "observed" else None
    if field in {"supplierPrice", "ebayPrice"}:
        price = row.get(field)
        try:
            return Decimal(str(price.get("value"))) if isinstance(price, dict) else None
        except InvalidOperation:
            return None
    advice = row.get("performanceAdvice") or {}
    if field == "advicePriority":
        confidence = {"high": 3, "medium": 2, "low": 1, "none": 0}.get(advice.get("confidence"), 0)
        group = {
            "price": 4, "listing": 3, "visibility": 2, "watch": 1, "insufficient": 0,
        }.get(advice.get("group"), 0)
        return (100 if advice.get("actionable") is True else 0) + confidence * 10 + group
    if field == "adviceConfidence":
        return {"high": 3, "medium": 2, "low": 1, "none": 0}.get(advice.get("confidence"), 0)
    if field == "adviceType":
        return {"price": 1, "listing": 2, "visibility": 3, "watch": 4, "insufficient": 5}.get(advice.get("group"), 6)
    return _performance_metric_decimal(row.get(field))


def _period_availability_history(conn, shop_id: int, first: date, last: date) -> dict[int, list[dict]]:
    """Load one pre-period state and all period transitions in a single query.

    ``trackings`` is the durable supplier-state history. Loading its entire
    history for every listing would make the performance page quadratic, so
    this query keeps only the state needed for carry-forward plus transitions
    inside the requested period.
    """

    start_at = int(datetime.combine(first, datetime.min.time(), tzinfo=timezone.utc).timestamp())
    end_at = int(datetime.combine(last + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc).timestamp())
    rows = _optional_rows(
        conn,
        """
        WITH shopProducts AS (
            SELECT DISTINCT productId
            FROM ebayDiscoveredListings
            WHERE shopId=? AND productId IS NOT NULL
        ), priorMoments AS (
            SELECT tracking.productId, MAX(tracking.created) AS created
            FROM trackings AS tracking
            JOIN shopProducts AS product ON product.productId=tracking.productId
            WHERE tracking.created<?
            GROUP BY tracking.productId
        )
        SELECT tracking.productId, tracking.available, tracking.created, tracking.updated
        FROM trackings AS tracking
        JOIN shopProducts AS product ON product.productId=tracking.productId
        WHERE tracking.created>=? AND tracking.created<?
        UNION ALL
        SELECT tracking.productId, tracking.available, tracking.created, tracking.updated
        FROM trackings AS tracking
        JOIN priorMoments AS prior
          ON prior.productId=tracking.productId AND prior.created=tracking.created
        ORDER BY 1, 3
        """,
        (int(shop_id), start_at, start_at, end_at),
    )
    result: dict[int, list[dict]] = {}
    seen: set[tuple[int, int, int]] = set()
    for product_id, available, observed_at, updated_at in rows:
        moment = int(observed_at or 0)
        if product_id is None or moment <= 0 or available is None:
            continue
        key = (int(product_id), int(bool(available)), moment)
        if key in seen:
            continue
        seen.add(key)
        result.setdefault(int(product_id), []).append({
            "day": day_from_timestamp(moment),
            "available": bool(available),
            "observedAt": moment,
            "created": moment,
            "updated": max(moment, int(updated_at or 0)),
        })
    return result


def _period_availability_metric(history: list[dict], eligible_days: list[str]) -> dict:
    """Return daily supplier states only when 75 % is freshly confirmed."""

    ordered_days = sorted(dict.fromkeys(eligible_days))
    states = daily_availability(history, ordered_days)
    known_days = sum(bool(state["known"]) for state in states.values())
    available_days = sum(bool(state["known"] and state["available"]) for state in states.values())
    eligible = len(ordered_days)
    if known_days == 0:
        return {
            "state": "missing",
            "label": "—",
            "availableDays": 0,
            "knownDays": 0,
            "eligibleDays": eligible,
            "title": "Aucun état fournisseur connu sur les jours éligibles de cette période.",
        }
    rate = (Decimal(available_days) * Decimal(100) / Decimal(known_days)).quantize(
        Decimal("0.1"), rounding=ROUND_HALF_UP
    )
    label = f"{format(rate, 'f').rstrip('0').rstrip('.')} %"
    coverage = "" if known_days == eligible else f" Couverture : {known_days}/{eligible} jours éligibles."
    return {
        "state": "observed",
        "quality": "reconstructed",
        "value": float(rate),
        "label": label,
        "availableDays": available_days,
        "knownDays": known_days,
        "eligibleDays": eligible,
        "partial": known_days < eligible,
        "title": (
            f"Disponible en fin de journée UTC pendant {available_days} jour(s) "
            f"sur {known_days} jour(s) connus.{coverage}"
        ),
    }


def _sort_performance_rows(rows: list[dict], sort_by: str, sort_direction: str) -> list[dict]:
    field = str(sort_by or "").strip()
    if field not in _PERFORMANCE_SORT_FIELDS:
        return sorted(rows, key=lambda item: (item.get("marketplaceId", ""), item.get("ebayId", "")))
    present = []
    missing = []
    for row in rows:
        value = _performance_sort_value(row, field)
        (missing if value is None else present).append((value, row))
    present.sort(key=lambda item: item[0], reverse=str(sort_direction or "").lower() == "desc")
    return [row for _value, row in present] + [row for _value, row in missing]


def _period_cache_get(key: tuple) -> dict | None:
    with _PERFORMANCE_PERIOD_CACHE_LOCK:
        cached = _PERFORMANCE_PERIOD_CACHE.get(key)
        if cached is None:
            return None
        created, snapshot = cached
        if time.monotonic() - created > _PERFORMANCE_PERIOD_CACHE_TTL:
            _PERFORMANCE_PERIOD_CACHE.pop(key, None)
            return None
        return snapshot


def _period_cache_put(key: tuple, snapshot: dict) -> None:
    with _PERFORMANCE_PERIOD_CACHE_LOCK:
        _PERFORMANCE_PERIOD_CACHE[key] = (time.monotonic(), snapshot)
        if len(_PERFORMANCE_PERIOD_CACHE) > _PERFORMANCE_PERIOD_CACHE_MAX:
            oldest = min(_PERFORMANCE_PERIOD_CACHE, key=lambda item: _PERFORMANCE_PERIOD_CACHE[item][0])
            _PERFORMANCE_PERIOD_CACHE.pop(oldest, None)


def _period_page(
    snapshot: dict,
    *,
    marketplace_id: str,
    search: str,
    sort_by: str,
    sort_direction: str,
    advice_group: str = "",
    limit: int,
    offset: int,
) -> dict:
    ordered = _sort_performance_rows(snapshot["allRows"], sort_by, sort_direction)
    market_filter = str(marketplace_id or "").strip()
    term = str(search or "").strip().casefold()
    base_visible = [
        item for item in ordered
        if (not market_filter or item["marketplaceId"] == market_filter)
        and (not term or term in item["ebayId"].casefold() or term in item["title"].casefold())
    ]
    advice_filter = str(advice_group or "").strip().lower()
    visible = [
        item for item in base_visible
        if not advice_filter
        or str((item.get("performanceAdvice") or {}).get("group") or "") == advice_filter
    ]
    page_size = min(max(int(limit), 1), 100)
    start = max(int(offset), 0)
    return {
        **{key: value for key, value in snapshot.items() if key != "allRows"},
        "rows": visible[start:start + page_size],
        "total": len(visible),
        "limit": page_size,
        "offset": start,
        "adviceSummary": summarize_advice(base_visible),
        "cache": {"hit": True, "ttlSeconds": int(_PERFORMANCE_PERIOD_CACHE_TTL)},
    }


def _latest_price_resets(conn, shop_id: int, through: date) -> dict[str, date]:
    """Latest real >15 % sale-price change, excluding the out-of-stock sentinel."""

    previous: dict[str, Decimal] = {}
    resets: dict[str, date] = {}
    cutoff = int(datetime.combine(through + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc).timestamp())
    for ebay_id, value, observed_at in _optional_rows(
        conn,
        """SELECT ebayId, value, observedAt FROM ebayListingFieldChanges
           WHERE shopId=? AND field='sale_price' AND observedAt<?
           ORDER BY ebayId, observedAt""",
        (int(shop_id), cutoff),
    ):
        item_id = str(ebay_id)
        try:
            current = Decimal(str(value))
        except InvalidOperation:
            continue
        # 9.99 is an operational out-of-stock marker, not a commercial price.
        # Neither entering nor leaving that state may restart the score window.
        if current == UNAVAILABLE_LISTING_PRICE:
            continue
        old = previous.get(item_id)
        if old is not None and old > 0 and abs(current - old) / old > PRICE_RESET_PCT:
            resets[item_id] = date.fromisoformat(day_from_timestamp(int(observed_at)))
        previous[item_id] = current
    return resets


def _source_resets(conn, shop_id: int, through: date) -> dict[str, date]:
    """Return supplier-source changes only; restriction clearance is distinct."""

    cutoff = int(datetime.combine(through + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc).timestamp())
    return {
        str(ebay_id): date.fromisoformat(day_from_timestamp(int(changed_at)))
        for ebay_id, changed_at in _optional_rows(
            conn,
            """SELECT subjectId, MAX(created) FROM ebayActivityEvents
               WHERE shopId=? AND action='listing_source_changed' AND created<?
               GROUP BY subjectId""",
            (int(shop_id), cutoff),
        )
        if str(ebay_id or "") and int(changed_at or 0) > 0
    }


def _restriction_clearance_resets(conn, shop_id: int, through: date) -> dict[str, date]:
    """Return the latest proven restriction clearance as its own regime change."""

    cutoff = int(datetime.combine(through + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc).timestamp())
    return {
        str(ebay_id): date.fromisoformat(day_from_timestamp(int(changed_at)))
        for ebay_id, changed_at in _optional_rows(
            conn,
            """SELECT subjectId, MAX(created) FROM ebayActivityEvents
               WHERE shopId=? AND action='ebay_restriction_cleared' AND created<?
               GROUP BY subjectId""",
            (int(shop_id), cutoff),
        )
        if str(ebay_id or "") and int(changed_at or 0) > 0
    }


def _recent_content_changes(conn, shop_id: int, through: date) -> set[str]:
    cutoff = int(datetime.combine(through - timedelta(days=59), datetime.min.time(), tzinfo=timezone.utc).timestamp())
    end = int(datetime.combine(through + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc).timestamp())
    return {
        str(row[0]) for row in _optional_rows(
            conn,
            """SELECT DISTINCT ebayId FROM ebayListingFieldChanges
               WHERE shopId=? AND field IN ('sale_price','title')
                 AND observedAt>=? AND observedAt<?""",
            (int(shop_id), cutoff, end),
        )
    }


def _score_window_records(
    *,
    catalog: dict[str, dict],
    score_days: list[str],
    eligibility: dict[tuple[str, str], bool],
    metrics: dict[tuple[str, str, str], tuple[object, str]],
    availability_history: dict[int, list[dict]],
    transactions: dict[tuple[str, str], int],
    starts: dict[str, datetime],
    price_resets: dict[str, date],
    source_resets: dict[str, date],
    recent_changes: set[str],
    traffic_readings: dict[tuple[str, str], str],
    end_day: date,
    restrictions: dict[str, dict] | None = None,
    restriction_resets: dict[str, date] | None = None,
    lifecycle_evidence: dict[tuple[str, str], dict] | None = None,
    restricted_days: set[tuple[str, str]] | None = None,
) -> list[dict]:
    """Build pure-engine inputs, restricting every numerator to in-stock days."""

    records = []
    restrictions = restrictions or {}
    restriction_resets = restriction_resets or {}
    lifecycle_evidence = lifecycle_evidence or {}
    restricted_days = restricted_days or set()
    for entry in catalog.values():
        item_id = str(entry["ebayId"])
        eligible_days = [day for day in score_days if (item_id, day) in eligibility]
        traffic_day_states = {
            day: classify_traffic_day(
                (
                    metrics.get((item_id, day, IMPRESSIONS), (None, ""))[1],
                    metrics.get((item_id, day, TOTAL_IMPRESSIONS), (None, ""))[1],
                    metrics.get((item_id, day, VIEWS), (None, ""))[1],
                ),
                traffic_readings.get((str(entry["marketplaceId"]), day), ""),
            )
            for day in eligible_days
        }
        traffic_day_counts = {
            "trafficObservedDays": sum(
                state == TRAFFIC_DAY_OBSERVED for state in traffic_day_states.values()
            ),
            "trafficInferredZeroDays": sum(
                state == TRAFFIC_DAY_INFERRED_ZERO for state in traffic_day_states.values()
            ),
            "trafficCollectedUnknownDays": sum(
                state == TRAFFIC_DAY_COLLECTED_UNKNOWN for state in traffic_day_states.values()
            ),
            "trafficNotCollectedDays": sum(
                state == TRAFFIC_DAY_NOT_COLLECTED for state in traffic_day_states.values()
            ),
        }
        proven_start = starts.get(item_id)
        zone_name = marketplace_time_zone(str(entry["marketplaceId"]))
        publication_day = (
            proven_start.astimezone(ZoneInfo(zone_name)).date()
            if proven_start is not None and zone_name else None
        )
        end_existence = listing_existence_on_day(
            end_day.isoformat(),
            str(entry["marketplaceId"]),
            published_at=proven_start,
            ended_at=None,
        )
        listing_age_days = (
            max(0, (end_day - publication_day).days + 1)
            if publication_day is not None and end_existence == ONLINE_PROVEN
            else None
        )
        collected_days = (
            traffic_day_counts["trafficObservedDays"]
            + traffic_day_counts["trafficInferredZeroDays"]
            + traffic_day_counts["trafficCollectedUnknownDays"]
        )
        counter_base = {
            **traffic_day_counts,
            "listingAgeDays": listing_age_days,
            "collectedDays": collected_days,
            "eligibleDays": len(eligible_days),
            "windowEnd": end_day.isoformat(),
        }
        day_exclusions: dict[str, list[str]] = {day: [] for day in score_days}
        for current_day in score_days:
            current_date = date.fromisoformat(current_day)
            lifecycle = lifecycle_evidence.get((item_id, current_day), {})
            lifecycle_reason = str(lifecycle.get("reason") or "")
            if lifecycle_reason == EXISTENCE_REASON_BEFORE_START or (
                not lifecycle and publication_day is not None and current_date < publication_day
            ):
                day_exclusions[current_day].append("NOT_YET_PUBLISHED")
                continue
            if lifecycle_reason == EXISTENCE_REASON_BETWEEN_CYCLES:
                day_exclusions[current_day].append("BETWEEN_CONFIRMED_LIFECYCLES")
                continue
            if lifecycle_reason == EXISTENCE_REASON_AFTER_CONFIRMED_END:
                day_exclusions[current_day].append("LISTING_ENDED")
                continue
            if (item_id, current_day) in restricted_days:
                day_exclusions[current_day].append("EBAY_RESTRICTION")
                continue
            if current_day not in eligible_days:
                day_exclusions[current_day].append("EXISTENCE_UNPROVEN")
                continue
            traffic_state = traffic_day_states.get(current_day, TRAFFIC_DAY_NOT_COLLECTED)
            if traffic_state == TRAFFIC_DAY_NOT_COLLECTED:
                day_exclusions[current_day].append(
                    "COLLECTION_NOT_VALIDATED"
                    if traffic_readings.get((str(entry["marketplaceId"]), current_day), "")
                    else "COLLECTION_MISSING"
                )
        restriction = restrictions.get(item_id)
        if restriction is not None:
            detected_at = int(restriction.get("firstDetectedAt") or 0)
            detected_day = day_from_timestamp(detected_at) if detected_at else ""
            for current_day in eligible_days:
                if not detected_day or current_day >= detected_day:
                    day_exclusions[current_day].append("EBAY_RESTRICTION")
            clearance_candidate = any(
                day > detected_day
                and any(metrics.get((item_id, day, name), (None, ""))[1] == OBSERVED
                        for name in (IMPRESSIONS, VIEWS, UNITS_SOLD))
                for day in score_days
            )
            records.append({
                "ebayId": item_id,
                "marketplaceId": entry["marketplaceId"],
                "categoryId": entry.get("categoryId", ""),
                "blockingReason": "EBAY_RESTRICTION_ACTIVE",
                "restrictionSubstatus": str(restriction.get("restrictionSubstatus") or "correctable"),
                "restrictionClearanceCandidate": clearance_candidate,
                "windowDaysUsed": 0,
                "analyzedDays": 0,
                "exclusionReasonsByDay": {
                    day: list(dict.fromkeys(reasons))
                    for day, reasons in day_exclusions.items() if reasons
                },
                **counter_base,
            })
            continue
        qualified_traffic_days = [
            day for day, state in traffic_day_states.items()
            if state in {TRAFFIC_DAY_OBSERVED, TRAFFIC_DAY_INFERRED_ZERO}
        ]
        if not qualified_traffic_days:
            records.append({
                "ebayId": item_id,
                "marketplaceId": entry["marketplaceId"],
                "categoryId": entry.get("categoryId", ""),
                "blockingReason": "COVERAGE_LT_50",
                "windowDaysUsed": 0,
                "analyzedDays": 0,
                "exclusionReasonsByDay": {
                    day: list(dict.fromkeys(reasons))
                    for day, reasons in day_exclusions.items() if reasons
                },
                **counter_base,
            })
            continue
        window_start = max(
            date.fromisoformat(score_days[0]),
            date.fromisoformat(min(qualified_traffic_days)),
        )
        if publication_day is not None:
            window_start = max(window_start, publication_day)
        window_reductions = []
        reset_events = (
            ("PRICE_CHANGE", "ebayListingFieldChanges.sale_price", price_resets.get(item_id)),
            ("SOURCE_CHANGE", "ebayActivityEvents.listing_source_changed", source_resets.get(item_id)),
            (
                "RESTRICTION_CLEARED",
                "ebayActivityEvents.ebay_restriction_cleared",
                restriction_resets.get(item_id),
            ),
        )
        for code, source, reset_day in sorted(
            reset_events,
            key=lambda item: item[2] or date.min,
        ):
            if reset_day is None or reset_day <= window_start:
                continue
            window_start = reset_day
            window_reductions.append({
                "code": code,
                "day": reset_day.isoformat(),
                "source": source,
            })
            for current_day in eligible_days:
                if date.fromisoformat(current_day) < reset_day:
                    day_exclusions[current_day].append(code)
        window_days = [day for day in eligible_days if date.fromisoformat(day) >= window_start]
        product_id = entry.get("productId")
        states = daily_availability(
            availability_history.get(int(product_id), []) if product_id is not None else [],
            window_days,
        )
        known_days = [day for day in window_days if states.get(day, {}).get("known")]
        in_stock_days = [day for day in known_days if states[day]["available"]]
        for current_day in window_days:
            state = states.get(current_day, {})
            if not state.get("known"):
                day_exclusions[current_day].append("SUPPLIER_AVAILABILITY_UNKNOWN")
            elif not state.get("available"):
                day_exclusions[current_day].append("SUPPLIER_OUT_OF_STOCK")
        analyzed_days = sum(
            any(
                metrics.get((item_id, day, metric), (None, ""))[1]
                in {OBSERVED, TRAFFIC_INFERRED_ZERO}
                for metric in (IMPRESSIONS, VIEWS, UNITS_SOLD)
            )
            for day in in_stock_days
        )
        base = {
            "ebayId": item_id,
            "marketplaceId": entry["marketplaceId"],
            "categoryId": entry.get("categoryId", ""),
            "windowDaysUsed": len(window_days),
            "windowStart": window_start.isoformat(),
            "windowReductionReasons": window_reductions,
            "exclusionReasonsByDay": {
                day: list(dict.fromkeys(reasons))
                for day, reasons in day_exclusions.items() if reasons
            },
            "analyzedDays": analyzed_days,
            **counter_base,
            "knownAvailabilityDays": len(known_days),
            "inStockDays": len(in_stock_days),
            "availabilityRate": 0 if not known_days else len(in_stock_days) / len(known_days),
            "availabilityCoverage": 0 if not window_days else len(known_days) / len(window_days),
            "changedWithin60Days": item_id in recent_changes,
            "activeDays": listing_age_days,
            "reasons": [],
            "anomalies": [],
        }
        if (
            not window_days
            or Decimal(len(known_days)) / Decimal(len(window_days)) < MIN_METRIC_COVERAGE
        ):
            records.append({**base, "blockingReason": "AVAILABILITY_UNKNOWN"})
            continue
        if not in_stock_days:
            records.append({**base, "blockingReason": "NO_IN_STOCK_DAYS"})
            continue

        totals = {IMPRESSIONS: Decimal(0), VIEWS: Decimal(0), UNITS_SOLD: Decimal(0)}
        usable = {IMPRESSIONS: 0, VIEWS: 0, UNITS_SOLD: 0}
        transaction_total = 0
        attractiveness_days = []
        for current_day in in_stock_days:
            for name in totals:
                value, quality = metrics.get((item_id, current_day, name), (None, ""))
                if quality not in {OBSERVED, TRAFFIC_INFERRED_ZERO} or value is None:
                    continue
                try:
                    totals[name] += Decimal(str(value))
                except InvalidOperation:
                    continue
                usable[name] += 1
            if metrics.get((item_id, current_day, UNITS_SOLD), (None, ""))[1] == OBSERVED:
                transaction_total += int(transactions.get((item_id, current_day), 0))
            source_cells = [
                metrics.get((item_id, current_day, name), (None, ""))
                for name in (IMPRESSIONS_SEARCH, IMPRESSIONS_STORE, VIEWS_SEARCH, VIEWS_STORE)
            ]
            if all(quality == OBSERVED and value is not None for value, quality in source_cells):
                attractiveness_days.append({
                    "day": current_day,
                    "quality": OBSERVED,
                    "impressions": str(Decimal(str(source_cells[0][0])) + Decimal(str(source_cells[1][0]))),
                    "views": str(Decimal(str(source_cells[2][0])) + Decimal(str(source_cells[3][0]))),
                })
            else:
                attractiveness_days.append({"day": current_day, "quality": MISSING})
        coverage = {
            name: Decimal(usable[name]) / Decimal(len(in_stock_days))
            for name in totals
        }
        available_components = set()
        if usable[IMPRESSIONS] and coverage[IMPRESSIONS] >= Decimal("0.50"):
            available_components.add("visibility")
        if (
            usable[VIEWS] and usable[UNITS_SOLD]
            and coverage[VIEWS] >= Decimal("0.50")
            and coverage[UNITS_SOLD] >= Decimal("0.50")
        ):
            available_components.add("conversion")
        reasons = []
        if "visibility" in available_components:
            reasons.append("VISIBILITY_AGGREGATED_INTERNAL_CHANNELS")
        else:
            reasons.append("VISIBILITY_COVERAGE_LT_50")
        if coverage[VIEWS] < MIN_METRIC_COVERAGE:
            reasons.append("VIEWS_COVERAGE_LT_50")
        if coverage[UNITS_SOLD] < MIN_METRIC_COVERAGE:
            reasons.append("FULFILLMENT_COVERAGE_LT_50")
        attractiveness_observed = sum(item["quality"] == OBSERVED for item in attractiveness_days)
        attractiveness_coverage = Decimal(attractiveness_observed) / Decimal(len(in_stock_days))
        if attractiveness_coverage < MIN_METRIC_COVERAGE:
            reasons.append(
                "VIEWS_SOURCE_UNKNOWN" if not attractiveness_observed
                else "ATTRACTIVENESS_COVERAGE_LT_50"
            )
        if len(available_components) >= 2:
            blocking = ""
        elif proven_start is None:
            blocking = EXISTENCE_UNPROVEN
        else:
            blocking = "COMPONENTS_INSUFFICIENT"
        records.append({
            **base,
            "blockingReason": blocking,
            "availableComponents": sorted(available_components),
            "impressionsInternal": totals[IMPRESSIONS],
            # Missing Analytics rows are not observed zeroes.  Keep coverage
            # relative to all confirmed in-stock days above, but compute V
            # only from the days on which impressions were actually read.
            "visibilityRate": (
                totals[IMPRESSIONS] / Decimal(usable[IMPRESSIONS])
                if usable[IMPRESSIONS] else Decimal(0)
            ),
            "viewsTotal": totals[VIEWS],
            "transactions": transaction_total,
            "attractivenessDays": attractiveness_days,
            "attractivenessCoverage": float(attractiveness_coverage),
            "metricCoverage": {name: float(value) for name, value in coverage.items()},
            "reasons": reasons,
        })
    return records


def record_score_anomalies(
    shop_id: int,
    calculated_day: str,
    scores: dict[str, dict],
    *,
    database: str | Path = DATABASE,
) -> int:
    """Persist engine anomalies only when an explicit job calls this function.

    Expected informational states such as missing view sources, availability
    or cohorts are intentionally excluded. Rendering Performance never calls
    this writer.
    """

    from projects.seller_workspace.services.ebay.activity import (
        initialize_activity_schema,
        record_activity_event,
    )

    date.fromisoformat(str(calculated_day))
    anomalies = []
    for ebay_id, score in scores.items():
        for anomaly in score.get("anomalies") or []:
            code = str(anomaly.get("code") if isinstance(anomaly, dict) else anomaly).strip()
            if code:
                anomalies.append((str(ebay_id), code, anomaly if isinstance(anomaly, dict) else {"code": code}))
    if not anomalies:
        return 0
    initialize_activity_schema(database)
    with connect_database(database) as conn:
        before = conn.total_changes
        for ebay_id, code, details in anomalies:
            record_activity_event(
                int(shop_id),
                "error",
                "performance_score_anomaly",
                "Performance score data anomaly",
                subject_type="ebay_listing",
                subject_id=ebay_id,
                source="performance_score_audit",
                actor="system",
                outcome="error",
                details={"calculatedDay": str(calculated_day), "reason": code, **details},
                source_key=f"performance_score:{int(shop_id)}:{calculated_day}:{ebay_id}:{code}",
                database=database,
                _schema_ready=True,
                _connection=conn,
            )
        return conn.total_changes - before


def list_shop_period_performance(
    shop_id: int,
    *,
    start_day: str,
    end_day: str,
    marketplace_id: str = "",
    search: str = "",
    limit: int = 50,
    offset: int = 0,
    database: str | Path = DATABASE,
    now: datetime | None = None,
    refund_attachment: str = "sale",
    sort_by: str = "",
    sort_direction: str = "asc",
    advice_group: str = "",
    force_refresh: bool = False,
) -> dict:
    """Aggregate qualified listing metrics over an inclusive period.

    Observed values and versioned inferred zeros contribute; unknown readings
    never do. The score is relative to a sufficiently large same-category or
    same-marketplace cohort and remains a read-only diagnostic, never a
    withdrawal rule.
    """

    initialize_performance_collection(database)
    first, last, days = _period_bounds(start_day, end_day)
    score_first = last - timedelta(days=SCORE_WINDOW_DAYS - 1)
    score_days = []
    score_cursor = score_first
    while score_cursor <= last:
        score_days.append(score_cursor.isoformat())
        score_cursor += timedelta(days=1)
    with connect_database(database) as conn:
        current_active_ids = _current_active_listing_ids(conn, int(shop_id))
    active_catalog_signature = tuple(sorted(current_active_ids))
    cache_key = (
        str(Path(database).resolve()), int(shop_id), first.isoformat(), last.isoformat(),
        _refund_attachment(refund_attachment), active_catalog_signature,
    )
    if not force_refresh:
        cached = _period_cache_get(cache_key)
        if cached is not None:
            return _period_page(
                cached,
                marketplace_id=marketplace_id,
                search=search,
                sort_by=sort_by,
                sort_direction=sort_direction,
                advice_group=advice_group,
                limit=limit,
                offset=offset,
            )
    page_size = min(max(int(limit), 1), 100)
    start = max(int(offset), 0)
    shop = int(shop_id)
    attachment = _refund_attachment(refund_attachment)
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    catalog: dict[str, dict] = {}
    score_catalog: dict[str, dict] = {}
    eligibility: dict[tuple[str, str], bool] = {}
    score_eligibility: dict[tuple[str, str], bool] = {}
    score_restricted_days: set[tuple[str, str]] = set()
    with connect_database(database) as conn:
        listing_metadata = {
            str(ebay_id): (str(category_id or ""), str(category_name or ""), product_id)
            for ebay_id, category_id, category_name, product_id in _optional_rows(
                conn,
                "SELECT ebayId, categoryId, categoryName, productId FROM ebayDiscoveredListings WHERE shopId=?",
                (shop,),
            )
        }
        score_eligible_by_day = _listings_eligible_for_days(conn, shop, score_days)
        eligible_by_day = {current_day: score_eligible_by_day.get(current_day, []) for current_day in days}
        for current_day, items in score_eligible_by_day.items():
            for item in items:
                if (
                    str(item["ebayId"]) in current_active_ids
                    and item.get("existenceState") == ONLINE_PROVEN
                ):
                    item_id = str(item["ebayId"])
                    score_catalog.setdefault(item_id, {
                        **item,
                        "categoryId": listing_metadata.get(item_id, ("", "", None))[0],
                        "categoryName": listing_metadata.get(item_id, ("", "", None))[1],
                        "productId": listing_metadata.get(item_id, ("", "", None))[2],
                    })
                    if item.get("restrictedOnDay"):
                        score_restricted_days.add((item_id, current_day))
                    else:
                        score_eligibility[(item_id, current_day)] = True
        for current_day in days:
            for item in eligible_by_day.get(current_day, []):
                key = item["ebayId"]
                if str(key) not in current_active_ids:
                    continue
                entry = catalog.setdefault(key, {
                    **item,
                    "eligibleDays": 0,
                    "categoryId": listing_metadata.get(key, ("", "", None))[0],
                    "categoryName": listing_metadata.get(key, ("", "", None))[1],
                    "productId": listing_metadata.get(key, ("", "", None))[2],
                })
                if item.get("existenceState") == ONLINE_PROVEN:
                    entry["eligibleDays"] += 1
                    eligibility[(key, current_day)] = True
        readings = {
            (str(market), str(day)): str(status or "")
            for market, day, status in _optional_rows(
                conn,
                """SELECT marketplaceId, day, status FROM ebayListingTrafficDays
                   WHERE shopId=? AND day>=? AND day<=?""",
                (shop, score_first.isoformat(), last.isoformat()),
            )
        }
        metrics: dict[tuple[str, str, str], tuple[object, str]] = {}
        for ebay_id, metric, metric_day, value, quality in conn.execute(
            """SELECT ebayId, metric, day, value, quality FROM ebayListingDailyMetricsVertical
               WHERE shopId=? AND day>=? AND day<=?
                 AND metric IN (
                    'impressions','total_impressions','views','units_sold','units_net',
                    'units_refunded','refund_amount','selling_fee',
                    'impressions_search','impressions_store','views_direct','views_off_ebay',
                    'views_other_ebay','views_search','views_store','sale_price','ad_rate'
                 )""",
            (shop, score_first.isoformat(), last.isoformat()),
        ):
            metrics[(str(ebay_id), str(metric_day), str(metric))] = (value, str(quality or ""))
        available_days = [
            str(row[0]) for row in conn.execute(
                "SELECT DISTINCT day FROM ebayListingDailyMetricsVertical WHERE shopId=? ORDER BY day DESC",
                (shop,),
            )
        ]
        availability_history = _period_availability_history(conn, shop, score_first, last)
        transactions = {
            (str(ebay_id), str(utc_day)): int(count)
            for ebay_id, utc_day, count in _optional_rows(
                conn,
                """SELECT ebayId, utcDay, COUNT(*) FROM ebayOrderLines
                   WHERE shopId=? AND utcDay>=? AND utcDay<=? AND cancelState<>'CANCELED'
                   GROUP BY ebayId, utcDay""",
                (shop, score_first.isoformat(), last.isoformat()),
            )
        }
        _context_catalog, _ends, listing_starts = _listing_eligibility_context(conn, shop)
        lifecycle_evidence = {}
        for item_id in score_catalog:
            context_item = _context_catalog.get(item_id, {})
            proven_start = listing_starts.get(item_id)
            confirmed_end = _ends.get(item_id)
            for current_day in score_days:
                lifecycle_evidence[(item_id, current_day)] = listing_lifecycle_evidence_on_day(
                    current_day,
                    str(score_catalog[item_id]["marketplaceId"]),
                    start_events=(
                        context_item.get("lifecycleStartEvents")
                        or ([{"at": proven_start, "source": "confirmed_start"}] if proven_start else [])
                    ),
                    end_events=(
                        context_item.get("lifecycleEndEvents")
                        or (
                            [{"at": confirmed_end, "source": "confirmed_end", "confirmed": True}]
                            if confirmed_end else []
                        )
                    ),
                )
        price_resets = _latest_price_resets(conn, shop, last)
        source_resets = _source_resets(conn, shop, last)
        restriction_resets = _restriction_clearance_resets(conn, shop, last)
        recent_changes = _recent_content_changes(conn, shop, last)
        concurrent_changes: dict[str, set[str]] = {}
        change_start = int(datetime.combine(score_first, datetime.min.time(), tzinfo=timezone.utc).timestamp())
        change_end = int(datetime.combine(last + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc).timestamp())
        for ebay_id, observed_at in _optional_rows(
            conn,
            """SELECT ebayId, observedAt FROM ebayListingFieldChanges
               WHERE shopId=? AND field IN ('title','category_id','category_name','aspects','ad_rate')
                 AND observedAt>=? AND observedAt<?""",
            (shop, change_start, change_end),
        ):
            concurrent_changes.setdefault(str(ebay_id), set()).add(
                day_from_timestamp(int(observed_at))
            )
        restrictions = {}
        for ebay_id, details_json in _optional_rows(
            conn,
            """SELECT ebayId, detailsJson FROM ebayListingProtections
               WHERE shopId=? AND reason='ebay_policy_violation'""",
            (shop,),
        ):
            try:
                details = json.loads(details_json or "{}")
            except (TypeError, json.JSONDecodeError):
                details = {}
            restrictions[str(ebay_id)] = details
    rows = []
    metric_names = (
        IMPRESSIONS, TOTAL_IMPRESSIONS, VIEWS, UNITS_SOLD, UNITS_NET,
        UNITS_REFUNDED, REFUND_AMOUNT, SELLING_FEE,
    )
    labels = {
        IMPRESSIONS: "Impressions recherche + boutique",
        TOTAL_IMPRESSIONS: "Impressions totales",
        VIEWS: "Vues",
        UNITS_SOLD: "Unités commandées",
        UNITS_NET: "Unités nettes",
        UNITS_REFUNDED: "Unités remboursées",
        REFUND_AMOUNT: "Montant remboursé",
        SELLING_FEE: "Frais de vente eBay",
    }
    for entry in catalog.values():
        eligible = int(entry["eligibleDays"])
        listing_eligible_days = [
            current_day for current_day in days
            if (entry["ebayId"], current_day) in eligibility
        ]
        product_id = entry.get("productId")
        availability_rate = _period_availability_metric(
            availability_history.get(int(product_id), []) if product_id is not None else [],
            listing_eligible_days,
        )
        totals = {name: Decimal(0) for name in metric_names}
        observed = {name: 0 for name in metric_names}
        inferred = {name: 0 for name in metric_names}
        for current_day in days:
            key = (entry["ebayId"], current_day)
            if key not in eligibility:
                continue
            for name in metric_names:
                value, quality = metrics.get((entry["ebayId"], current_day, name), (None, ""))
                if quality in {OBSERVED, TRAFFIC_INFERRED_ZERO} and value is not None:
                    try:
                        totals[name] += Decimal(str(value))
                    except (InvalidOperation, ValueError):
                        continue
                    if quality == OBSERVED:
                        observed[name] += 1
                    else:
                        inferred[name] += 1
        cells = {
            name: _period_metric(
                totals[name], observed[name], eligible, labels[name],
                inferred=inferred[name],
                monetary=name in {REFUND_AMOUNT, SELLING_FEE},
            )
            for name in metric_names
        }
        coverage = {
            name: (
                float(Decimal(observed[name] + inferred[name]) / Decimal(eligible))
                if eligible else 0.0
            )
            for name in (IMPRESSIONS, VIEWS, UNITS_SOLD)
        }
        rows.append({
            "ebayId": entry["ebayId"],
            "title": entry["title"],
            "imageUrl": entry.get("imageUrl", ""),
            "marketplaceId": entry["marketplaceId"],
            "supplierPrice": _price_payload(
                entry.get("supplierPrice"), entry.get("supplierCurrency", "")
            ),
            "ebayPrice": _price_payload(entry.get("ebayPrice"), entry.get("ebayCurrency", "")),
            "ebayPriceUnavailable": bool(entry.get("ebayPriceUnavailable", False)),
            "categoryId": entry.get("categoryId", ""),
            "categoryName": entry.get("categoryName", ""),
            "impressions": cells[IMPRESSIONS],
            "totalImpressions": cells[TOTAL_IMPRESSIONS],
            "views": cells[VIEWS],
            "unitsSold": cells[UNITS_SOLD],
            "unitsNet": cells[UNITS_NET],
            "sellingFee": cells[SELLING_FEE],
            "unitsCancelled": {"state": "not_collected", "label": "Non collecté"},
            "unitsRefunded": cells[UNITS_REFUNDED],
            "refundAmount": cells[REFUND_AMOUNT],
            "clickRate": _ratio_metric(cells[VIEWS], cells[IMPRESSIONS], comparable=True),
            "conversionRate": _ratio_metric(cells[UNITS_SOLD], cells[VIEWS], comparable=False),
            "availabilityRate": availability_rate,
            "eligibleDays": eligible,
            "periodCoverage": coverage,
        })
    score_records = _score_window_records(
        catalog=score_catalog,
        score_days=score_days,
        eligibility=score_eligibility,
        metrics=metrics,
        availability_history=availability_history,
        transactions=transactions,
        starts=listing_starts,
        price_resets=price_resets,
        source_resets=source_resets,
        recent_changes=recent_changes,
        traffic_readings=readings,
        end_day=last,
        restrictions=restrictions,
        restriction_resets=restriction_resets,
        lifecycle_evidence=lifecycle_evidence,
        restricted_days=score_restricted_days,
    )
    scores = score_listings(score_records)
    records_by_id = {str(item["ebayId"]): item for item in score_records}
    for row in rows:
        item_id = str(row["ebayId"])
        row["diagnosticScore"] = scores.get(item_id, {
            "state": "unavailable", "label": "—", "reason": "COVERAGE_LT_50",
        })
        timeline = []
        for current_day in score_days:
            price_value, price_quality = metrics.get((item_id, current_day, SALE_PRICE), (None, ""))
            impressions_value, impressions_quality = metrics.get((item_id, current_day, IMPRESSIONS), (None, ""))
            views_value, views_quality = metrics.get((item_id, current_day, VIEWS), (None, ""))
            timeline.append({
                "day": current_day,
                "price": price_value if price_quality == OBSERVED else None,
                "impressions": impressions_value if impressions_quality == OBSERVED else None,
                "views": views_value if views_quality == OBSERVED else None,
            })
        price_effect = analyze_price_effect(timeline, concurrent_changes.get(item_id, set()))
        row["performanceAdvice"] = build_performance_advice(
            records_by_id.get(item_id, {"blockingReason": "COVERAGE_LT_50"}),
            row["diagnosticScore"],
            price_effect,
        )
        row["performanceAdvice"]["recommendationId"] = performance_advice_id(
            item_id, row["performanceAdvice"]
        )
        row.pop("categoryId", None)
        row.pop("productId", None)
    score_rows = rows
    cards = []
    for market in _CONSULTATION_MARKETS:
        market_rows = [item for item in score_rows if item["marketplaceId"] == market]
        if not market_rows:
            continue
        def observed_sum(name):
            values = [Decimal(item[name]["label"]) for item in market_rows if item[name].get("state") == "observed"]
            return None if not values else _format_observed_total(sum(values, Decimal(0)))
        observed_count = sum(item["impressions"].get("state") == "observed" for item in market_rows)
        cards.append({
            "marketplaceId": market,
            "timeZone": marketplace_time_zone(market) or "",
            "day": last.isoformat(),
            "period": f"{first.isoformat()}–{last.isoformat()}",
            "activeListings": len(market_rows),
            "historical": True,
            "listings": len(market_rows),
            "impressionsObserved": observed_count,
            "impressionsMissing": len(market_rows) - observed_count,
            "coveragePartial": observed_count < len(market_rows),
            "coverageLabel": f"{observed_count}/{len(market_rows)} annonce(s) avec trafic observé",
            "impressions": observed_sum("impressions"),
            "views": observed_sum("views"),
            "unitsSold": observed_sum("unitsSold"),
            "status": "ready" if observed_count == len(market_rows) else "partial",
            "statusLabel": "Période complète" if observed_count == len(market_rows) else "Période partielle",
            "salesConvention": "utc",
        })
    def all_markets_observed_sum(name: str) -> str | None:
        values = [
            Decimal(item[name]["label"])
            for item in score_rows
            if item[name].get("state") == "observed"
        ]
        return None if not values else _format_observed_total(sum(values, Decimal(0)))

    snapshot = {
        "day": last.isoformat(),
        "days": available_days,
        "period": {
            "startDay": first.isoformat(),
            "endDay": last.isoformat(),
            "dayCount": len(days),
            "label": f"{first.isoformat()}–{last.isoformat()}",
        },
        "summary": cards,
        "aggregate": {
            "label": f"Période du {first.isoformat()} au {last.isoformat()}",
            "partial": any(card["coveragePartial"] for card in cards),
            "coveragePartial": any(card["coveragePartial"] for card in cards),
            "coverageLabel": f"{len(score_rows)} annonce(s) éligible(s) sur la période",
            "impressions": all_markets_observed_sum("impressions"),
            "views": all_markets_observed_sum("views"),
            "unitsSold": all_markets_observed_sum("unitsSold"),
            "marketsPending": sum(card["status"] != "ready" for card in cards),
            "marketsShown": len(cards),
        },
        "refundAttachment": attachment,
        "refunds": _refund_notice(
            attachment,
            validated=any(
                row["refundAmount"].get("state") == "observed"
                or row["unitsRefunded"].get("state") == "observed"
                for row in score_rows
            ),
        ),
        "allRows": score_rows,
    }
    _period_cache_put(cache_key, snapshot)
    page = _period_page(
        snapshot,
        marketplace_id=marketplace_id,
        search=search,
        sort_by=sort_by,
        sort_direction=sort_direction,
        advice_group=advice_group,
        limit=page_size,
        offset=start,
    )
    page["cache"]["hit"] = False
    return page


def _local_count(conn, sql: str, params: tuple) -> int | None:
    try:
        row = conn.execute(sql, params).fetchone()
    except sqlite3.OperationalError:
        return None
    if row is None or row[0] is None:
        return 0
    return int(row[0])


def describe_proven_capabilities(shop_id: int, *, database: str | Path = DATABASE) -> dict:
    """Say which eBay readings are already proven for one shop.

    The page that shows this does not call eBay. An unverified capability
    is not an error, and a missing amount is not a zero.
    """

    shop = int(shop_id)
    with connect_database(database) as conn:
        conn.execute("PRAGMA query_only = ON")
        impressions = _local_count(
            conn,
            """SELECT COUNT(*) FROM ebayListingDailyMetricsVertical
               WHERE shopId=? AND metric='impressions' AND quality='observed'""",
            (shop,),
        )
        orders = _local_count(conn, "SELECT COUNT(*) FROM ebayOrderLines WHERE shopId=?", (shop,))
        refunds = _local_count(conn, "SELECT COUNT(*) FROM ebayOrderRefunds WHERE shopId=?", (shop,))
        ad_spend = _local_count(
            conn,
            """SELECT COUNT(*) FROM ebayListingDailyMetricsVertical
               WHERE shopId=? AND metric='ad_spend' AND quality='observed'""",
            (shop,),
        )
        selling_fee_cells = _local_count(
            conn,
            """SELECT COUNT(*) FROM ebayListingDailyMetricsVertical
               WHERE shopId=? AND metric='selling_fee' AND quality='observed'""",
            (shop,),
        )
        order_fee_lines = _local_count(
            conn,
            """SELECT COUNT(*) FROM ebayOrderLines
               WHERE shopId=? AND TRIM(COALESCE(marketplaceFee, ''))<>''""",
            (shop,),
        )
        try:
            quota = conn.execute(
                """SELECT state, quotaLimit, quotaRemaining, resetAt
                   FROM ebayAnalyticsQuotaState WHERE resource='traffic_report'"""
            ).fetchone()
        except sqlite3.OperationalError:
            quota = None
        try:
            account = conn.execute(
                """SELECT ea.scopes FROM shopEbayAccounts sea
                   JOIN ebayAccounts ea ON ea.id = sea.ebayAccountId
                   WHERE sea.shopId=? AND ea.status='connected'""",
                (shop,),
            ).fetchone()
            scopes = None if account is None else str(account[0] or "")
        except sqlite3.OperationalError:
            scopes = None
    daily = ", ".join(sorted(TRAFFIC_DAILY_AUTHORIZED)) or "aucune marketplace"
    if impressions:
        traffic_state = "proven"
        traffic_text = (
            "getTrafficReport, dimension LISTING, une journée. "
            f"Le quotidien ouvert est {daily}. "
            "Une case vide à l’écran est Manquant, Non applicable ou Non collecté. Ce n’est pas un zéro."
        )
    else:
        traffic_state = "unverified"
        traffic_text = "Aucun relevé d’impressions observé pour cette boutique. Ce n’est pas un zéro."
    if orders:
        order_state = "proven"
        order_text = (
            "Les commandes alimentent les unités et le chiffre d’affaires. "
            "Un jour déjà synchronisé sans commande affiche 0 annulation. Un jour non lu reste Manquant."
        )
    else:
        order_state = "unverified"
        order_text = "Aucune commande lue pour cette boutique. L’absence n’est pas zéro vente."
    refund_state = "unverified"
    if refunds is None:
        refund_text = "La série des remboursements n’est pas lisible. Ce n’est pas un zéro."
    elif refunds:
        refund_state = "proven"
        refund_text = (
            f"{refunds} opération(s) de remboursement renvoyée(s) par Fulfillment "
            "sont enregistrée(s) et projetée(s) dans Performance à la date de vente. "
            "Une quantité non fournie par eBay reste manquante."
        )
    else:
        refund_text = (
            "Fulfillment n’a pas fourni de remboursement. "
            "La colonne reste Remboursements non synchronisés. Une absence n’est pas un zéro."
        )
    if ad_spend:
        ad_state = "proven"
        ad_text = (
            "Des montants publicitaires eBay observés sont enregistrés. "
            "Un jour sans rapport reste Non collecté, pas zéro euro. CP08 est prouvé."
        )
    else:
        ad_state = "unverified"
        ad_text = "Aucun montant publicitaire observé. Ce n’est pas zéro euro. CP08 reste ouvert."
    fee_observed = bool(selling_fee_cells or order_fee_lines)
    fee_text = (
        "Les frais de vente ne sont pas collectés. L’écran dit Non collecté, pas zéro."
        if not fee_observed else
        f"Des frais de vente observés existent sur {order_fee_lines or 0} ligne(s) de commande. "
        "Ils alimentent quotidiennement selling_fee, sans estimation. La marge nette reste "
        "indisponible si toutes ses composantes ne sont pas comparables."
    )
    if quota is None:
        quota_state = "unverified"
        quota_text = "Aucune lecture de quota stockée. Cette page ne rappelle pas eBay."
    else:
        quota_state = "proven"
        quota_text = (
            f"Dernière lecture stockée : {quota[0] or 'inconnu'}, "
            f"limite {quota[1] if quota[1] is not None else '—'}, "
            f"reste {quota[2] if quota[2] is not None else '—'}, "
            f"réinitialisation {quota[3] or '—'}. Cette page ne rappelle pas eBay."
        )
    if scopes is None:
        account_state = "unverified"
        account_text = "Aucun compte eBay connecté pour cette boutique. Ce n’est pas une erreur de collecte."
    else:
        account_state = "proven"
        present = [
            name for name in ("sell.analytics", "sell.fulfillment", "sell.marketing")
            if name in scopes
        ]
        absent = [
            name for name in ("sell.analytics", "sell.fulfillment", "sell.marketing")
            if name not in scopes
        ]
        account_text = "Compte connecté."
        if present:
            account_text += " Scopes présents : " + ", ".join(present) + "."
        if absent:
            account_text += " Scopes absents : " + ", ".join(absent) + ". Un scope absent n’est pas une donnée disponible."
    items = [
        ("account", "OAuth", "Compte eBay", account_state, account_text, ""),
        ("traffic", "getTrafficReport", "Trafic par annonce et par jour", traffic_state, traffic_text, "429"),
        ("orders", "Fulfillment", "Commandes et annulations", order_state, order_text, ""),
        ("refunds", "Fulfillment", "Remboursements", refund_state, refund_text, ""),
        ("ads", "Marketing", "Dépense publicitaire", ad_state, ad_text, ""),
        ("fees", "Fulfillment / Finances", "Frais de vente", "proven" if fee_observed else "unverified", fee_text, ""),
        ("competition", "Recherche", "Prix et ventes concurrents", "deferred",
         "Reportée à CP13. Aucune matrice n’est affichée comme une donnée disponible.", ""),
        ("quota", "getRateLimits", "Quota traffic_report", quota_state, quota_text, "429"),
    ]
    return {
        "readsApi": False,
        "items": [
            {
                "id": key,
                "resource": resource,
                "label": label,
                "state": state,
                "stateLabel": {"proven": "Prouvée", "unverified": "Non vérifiée", "deferred": "Reportée"}[state],
                "explanation": text,
                "journalSearch": search,
            }
            for key, resource, label, state, text, search in items
        ],
    }


def _month_dates(month: str) -> list[date]:
    if not re.fullmatch(r"\d{4}-\d{2}", month or ""):
        raise PerformanceCollectionError("month must be YYYY-MM")
    year, month_number = int(month[:4]), int(month[5:7])
    if not 1 <= month_number <= 12:
        raise PerformanceCollectionError("month must be YYYY-MM")
    cursor = date(year, month_number, 1)
    following = date(year + 1, 1, 1) if month_number == 12 else date(year, month_number + 1, 1)
    days = []
    while cursor < following:
        days.append(cursor)
        cursor += timedelta(days=1)
    return days


def _format_observed_total(amount: Decimal) -> str:
    text = format(amount, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _observed_amount(cell: dict) -> Decimal | None:
    if cell.get("state") != "observed":
        return None
    try:
        return Decimal(str(cell.get("label")))
    except Exception:
        return None


def _history_cell(series: list[dict], day: str, *, future: bool, carry: bool = False) -> dict:
    """Compare one day's own observation with the previous one.

    For a change log, a later day keeps the last recorded value until a new
    event. That day is marked carried and is not a new observation.
    """

    if future:
        return {
            "state": "upcoming", "label": "—", "change": "À venir", "direction": "",
            "source": "", "observedAt": None, "previous": None, "carried": False,
        }
    todays = [item for item in series if item["day"] == day]
    if not todays and carry:
        earlier = [item for item in series if item["day"] < day]
        if earlier:
            known = earlier[-1]
            return {
                "state": "observed",
                "label": known["value"],
                "change": "Historique reconstitué",
                "direction": "",
                "source": known.get("source") or "",
                "observedAt": known["observedAt"],
                "previous": known["value"],
                "carried": True,
                "quality": "reconstructed",
                "basis": "extended",
                "originDay": known["day"],
                "title": (
                    f"Prolongée depuis l’observation du {known['day']}. "
                    "Ce n’est pas une observation de cette journée, "
                    "ni une valeur déduite d’un relevé plus récent."
                ),
            }
    if not todays:
        return {
            "state": "missing", "label": "—", "change": "Manquant", "direction": "",
            "source": "", "observedAt": None, "previous": None, "carried": False,
        }
    current = todays[-1]
    earlier = [item for item in series if item["observedAt"] < current["observedAt"]]
    previous = earlier[-1] if earlier else None
    if previous is None:
        change = "Première observation"
        direction = ""
    elif previous["value"] == current["value"]:
        change = "Inchangé"
        direction = ""
    else:
        change = "Modifié"
        direction = _numeric_direction(previous["value"], current["value"])
    return {
        "state": "observed",
        "label": current["value"],
        "change": change,
        "direction": direction,
        "source": current.get("source") or "",
        "observedAt": current["observedAt"],
        "previous": None if previous is None else previous["value"],
        "carried": False,
    }


def _numeric_direction(previous: str, current: str) -> str:
    try:
        left = Decimal(str(previous).replace(",", ".").rstrip("%").strip())
        right = Decimal(str(current).replace(",", ".").rstrip("%").strip())
    except InvalidOperation:
        return ""
    if right < left:
        return "down"
    if right > left:
        return "up"
    return ""


def _audit_field_observations(
    conn, shop_id: int, ebay_id: str, end_day: str, *, actions: tuple[str, ...], key: str,
) -> list[dict]:
    """Read one field from listing audit events. A day without an event stays missing."""

    placeholders = ", ".join("?" for _ in actions)
    rows = conn.execute(
        f"""
        SELECT created, afterJson, source FROM ebayActivityEvents
        WHERE shopId=? AND subjectType='ebay_listing' AND subjectId=?
              AND action IN ({placeholders})
        ORDER BY created
        """,
        (int(shop_id), ebay_id, *actions),
    ).fetchall()
    series = []
    for created, after_json, source in rows:
        moment = int(created or 0)
        if moment <= 0 or day_from_timestamp(moment) >= end_day:
            continue
        try:
            after = json.loads(after_json or "{}")
        except json.JSONDecodeError:
            continue
        if not isinstance(after, dict) or after.get(key) is None:
            continue
        value = str(after.get(key)).strip()
        if not value:
            continue
        series.append({
            "day": day_from_timestamp(moment),
            "value": value,
            "source": str(source or "audit"),
            "observedAt": moment,
        })
    return series


def _tracking_series(conn, product_id: int, end_day: str) -> list[dict]:
    columns = {
        str(row[1]) for row in conn.execute("PRAGMA table_info(trackings)").fetchall()
    }
    if "productId" not in columns or "available" not in columns:
        return []
    stamp = "created" if "created" in columns else "updated" if "updated" in columns else ""
    if not stamp:
        return []
    updated = "updated" if "updated" in columns else ""
    selected = f"{stamp}, available" + (", updated" if updated and updated != stamp else "")
    rows = conn.execute(
        f"SELECT {selected} FROM trackings WHERE productId=? ORDER BY {stamp}, rowid",
        (int(product_id),),
    ).fetchall()
    series = []
    for row in rows:
        moments = [int(row[0] or 0)]
        if updated and updated != stamp and row[2]:
            moments.append(int(row[2]))
        for moment in moments:
            if moment <= 0 or day_from_timestamp(moment) >= end_day:
                continue
            series.append({
                "day": day_from_timestamp(moment),
                "value": "Disponible" if int(row[1] or 0) else "Indisponible",
                "source": "trackings",
                "observedAt": moment,
            })
    series.sort(key=lambda item: item["observedAt"])
    return series


def listing_month_performance(
    shop_id: int,
    ebay_id: str,
    month: str,
    *,
    end_month: str | None = None,
    through_day: str | None = None,
    today: str | None = None,
    database: str | Path = DATABASE,
) -> dict | None:
    """One listing over a UTC month range, one row per calendar day.

    Totals add observed values only. A missing day stays missing. A future day
    is not called missing. A civil day before the stored creation time is not
    a gap and not a zero, unless a non-zero observation is already stored.
    Several listings of one product are not added together.
    """

    first_month = _month_dates(month)
    last_month = _month_dates(end_month or month)
    first_day = first_month[0]
    last_day = last_month[-1]
    if through_day:
        try:
            last_day = min(last_day, date.fromisoformat(str(through_day)))
        except ValueError as exc:
            raise PerformanceCollectionError("throughDay must use YYYY-MM-DD") from exc
    _first, _last, day_values = _period_bounds(first_day.isoformat(), last_day.isoformat())
    days = [date.fromisoformat(value) for value in day_values]
    current = date.fromisoformat(today) if today else datetime.now(timezone.utc).date()
    listing_id = str(ebay_id or "").strip()
    if not listing_id:
        raise PerformanceCollectionError("ebayId is required")
    initialize_performance_collection(database)
    shop = int(shop_id)
    start, end = days[0].isoformat(), (days[-1] + timedelta(days=1)).isoformat()
    with connect_database(database) as conn:
        try:
            found = conn.execute(
                """
                SELECT ebayId, IFNULL(title, ''), IFNULL(marketplaceId, ''),
                       IFNULL(currency, ''), IFNULL(remoteState, ''),
                       IFNULL(linkStatus, ''), productId, created
                FROM ebayDiscoveredListings
                WHERE shopId=? AND ebayId=?
                """,
                (shop, listing_id),
            ).fetchone()
        except sqlite3.OperationalError:
            return None
        if found is None:
            return None
        product_id = found[6]
        product_title, product_reference = "", ""
        listed_at = 0
        listed_on = None
        if product_id is not None:
            try:
                product = conn.execute(
                    "SELECT IFNULL(title, ''), IFNULL(reference, '') FROM products WHERE id=?",
                    (int(product_id),),
                ).fetchone()
            except sqlite3.OperationalError:
                product = None
            if product is not None:
                product_title, product_reference = str(product[0]), str(product[1])
        siblings = []
        if product_id is not None and str(found[5]) == "linked":
            siblings = conn.execute(
                """
                SELECT ebayId, IFNULL(title, ''), IFNULL(marketplaceId, '')
                FROM ebayDiscoveredListings
                WHERE shopId=? AND productId=? AND linkStatus='linked'
                ORDER BY marketplaceId, ebayId
                """,
                (shop, int(product_id)),
            ).fetchall()
        stored = {}
        traffic_observed_days: set[str] = set()
        metric_history: dict[str, list[dict]] = {SALE_PRICE: [], "ad_rate": [], "title": []}
        for day, metric, value, quality, source, updated in conn.execute(
            """
            SELECT day, metric, value, quality, source, updated FROM ebayListingDailyMetricsVertical
            WHERE shopId=? AND ebayId=? AND day<?
            """,
            (shop, listing_id, end),
        ):
            if start <= str(day) < end:
                stored[(str(day), str(metric))] = (value, quality, str(source or ""), int(updated or 0))
            if str(quality or "") == OBSERVED and str(metric) in {IMPRESSIONS, TOTAL_IMPRESSIONS, VIEWS}:
                traffic_observed_days.add(str(day))
            if str(metric) in metric_history and quality == OBSERVED and value is not None and str(value).strip():
                metric_history[str(metric)].append({
                    "day": str(day),
                    "value": str(value).strip(),
                    "source": str(source or ""),
                    "observedAt": int(updated or 0),
                })
        field_history: dict[str, list[dict]] = {"title": [], SALE_PRICE: [], "ad_rate": []}
        try:
            for field, value, observed_at, source in conn.execute(
                """
                SELECT field, value, observedAt, source FROM ebayListingFieldChanges
                WHERE shopId=? AND ebayId=? AND observedAt<?
                      AND field IN ('title', 'sale_price', 'ad_rate')
                ORDER BY observedAt
                """,
                (shop, listing_id, int(datetime.fromisoformat(end).replace(tzinfo=timezone.utc).timestamp())),
            ):
                if str(field) in field_history and str(value or "").strip():
                    field_history[str(field)].append({
                        "day": day_from_timestamp(int(observed_at)),
                        "value": str(value).strip(),
                        "source": str(source or ""),
                        "observedAt": int(observed_at),
                    })
        except sqlite3.OperationalError:
            field_history = {"title": [], SALE_PRICE: [], "ad_rate": []}
        supplier_history: list[dict] = []
        availability_history: list[dict] = []
        if product_id is not None:
            try:
                for value, observed_at, source in conn.execute(
                    """
                    SELECT value, observedAt, source FROM supplierOfferChanges
                    WHERE productId=? AND field='supplier_price'
                    ORDER BY observedAt
                    """,
                    (int(product_id),),
                ):
                    if day_from_timestamp(int(observed_at)) >= end or not str(value or "").strip():
                        continue
                    supplier_history.append({
                        "day": day_from_timestamp(int(observed_at)),
                        "value": str(value).strip(),
                        "source": str(source or ""),
                        "observedAt": int(observed_at),
                    })
            except sqlite3.OperationalError:
                supplier_history = []
            try:
                availability_history = _tracking_series(conn, int(product_id), end)
            except sqlite3.OperationalError:
                availability_history = []
            supplier_history.sort(key=lambda item: item["observedAt"])
            availability_history.sort(key=lambda item: item["observedAt"])
        stock_history: list[dict] = []
        try:
            metric_history[SALE_PRICE].extend(_audit_field_observations(
                conn, shop, listing_id, end,
                actions=("price_updated", "stock_strategy_updated"), key="price",
            ))
            stock_history = _audit_field_observations(
                conn, shop, listing_id, end,
                actions=("stock_updated", "stock_strategy_updated"), key="quantity",
            )
        except sqlite3.OperationalError:
            stock_history = []
        try:
            for occurred_at, price in conn.execute(
                """
                SELECT occurredAt, currentPrice FROM ebayListingHistory
                WHERE shopId=? AND ebayId=? AND currentPrice IS NOT NULL AND TRIM(currentPrice)<>''
                """,
                (shop, listing_id),
            ):
                moment = int(occurred_at or 0)
                if moment <= 0 or day_from_timestamp(moment) >= end:
                    continue
                metric_history[SALE_PRICE].append({
                    "day": day_from_timestamp(moment),
                    "value": str(price).strip(),
                    "source": "ebay_listing_history",
                    "observedAt": moment,
                })
        except sqlite3.OperationalError:
            pass
        stock_history.sort(key=lambda item: item["observedAt"])
        for name in (SALE_PRICE, "ad_rate"):
            metric_history[name].extend(field_history[name])
            metric_history[name].sort(key=lambda item: item["observedAt"])
        field_history["title"].extend(metric_history["title"])
        field_history["title"].sort(key=lambda item: item["observedAt"])
        shop_events: dict[str, list[dict]] = {}
        try:
            for event_id, day, title, action in conn.execute(
                """
                SELECT id, subjectId, title, action FROM ebayActivityEvents
                WHERE shopId=? AND source='listing_performance'
                      AND subjectType='shop_day' AND subjectId>=? AND subjectId<?
                ORDER BY id
                """,
                (shop, start, end),
            ):
                shop_events.setdefault(str(day), []).append(
                    {"eventId": int(event_id), "title": str(title), "action": str(action), "scope": "shop_day"}
                )
        except sqlite3.OperationalError:
            shop_events = {}
        try:
            synced = conn.execute(
                "SELECT MAX(syncedAt) FROM ebayOrderLines WHERE shopId=? AND ebayId=?",
                (shop, listing_id),
            ).fetchone()
        except sqlite3.OperationalError:
            synced = None
        refund_dates = {
            str(sale_day): str(last_refund or "")
            for sale_day, last_refund in _optional_rows(
                conn,
                """SELECT l.utcDay, MAX(r.refundDate)
                   FROM ebayOrderLines l
                   JOIN ebayOrderRefunds r
                     ON r.shopId=l.shopId AND r.orderId=l.orderId AND r.lineItemId=l.lineItemId
                   WHERE l.shopId=? AND l.ebayId=? AND l.utcDay>=? AND l.utcDay<?
                   GROUP BY l.utcDay""",
                (shop, listing_id, start, end),
            )
        }
        retries = {}
        try:
            for retry_day, status, error in conn.execute(
                """
                SELECT day, status, lastError FROM ebayListingPerformanceRetries
                WHERE shopId=? AND day>=? AND day<?
                """,
                (shop, start, end),
            ):
                retries[str(retry_day)] = (str(status or ""), str(error or ""))
        except sqlite3.OperationalError:
            retries = {}
        ad_tasks = {}
        try:
            for retry_day, status, error, listing_ids_json in conn.execute(
                """
                SELECT day, status, lastError, listingIdsJson FROM ebayListingAdReportTasks
                WHERE shopId=? AND marketplaceId=? AND day>=? AND day<?
                """,
                (shop, str(found[2]), start, end),
            ):
                if not _covers_listing(str(listing_ids_json or ""), str(listing_id)):
                    continue
                ad_tasks[str(retry_day)] = _merge_ad_status(
                    ad_tasks.get(str(retry_day)), str(status or ""), str(error or "")
                )
        except sqlite3.OperationalError:
            ad_tasks = {}
        proven_start, proven_end = _listing_presence(
            conn, shop, listing_id, str(found[2]), active=str(found[4]) == "active",
        )
    if proven_start is not None:
        listed_at = int(proven_start.timestamp())
        zone_name = marketplace_time_zone(str(found[2]))
        listed_on = (
            proven_start.astimezone(ZoneInfo(zone_name)).date().isoformat()
            if zone_name else proven_start.date().isoformat()
        )
    order_synced_at = None if synced is None or synced[0] is None else int(synced[0])
    moment = datetime.now(timezone.utc) if today is None else datetime.fromisoformat(today).replace(tzinfo=timezone.utc) + timedelta(hours=12)
    metric_names = (
        IMPRESSIONS, TOTAL_IMPRESSIONS, VIEWS, SALES_AMOUNT, UNITS_SOLD,
        SELLING_FEE, AD_SPEND, UNITS_REFUNDED, REFUND_AMOUNT,
    )
    rows = []
    totals = {name: Decimal("0") for name in metric_names}
    observed_counts = {name: 0 for name in (
        *metric_names, UNITS_NET, SALE_PRICE, "stock", "ad_rate", "title", "supplier_price", "availability",
    )}
    unconfirmed_counts = {name: 0 for name in observed_counts}
    families = {
        IMPRESSIONS: "traffic",
        TOTAL_IMPRESSIONS: "traffic",
        VIEWS: "traffic",
        SALES_AMOUNT: "sales",
        UNITS_SOLD: "sales",
        UNITS_NET: "sales",
        SELLING_FEE: "fee",
        AD_SPEND: "ad",
        UNITS_REFUNDED: "refund",
        REFUND_AMOUNT: "refund",
    }
    observed_days = 0
    elapsed = 0
    changes = []
    readings = {}
    first_observed_traffic_day = min(traffic_observed_days) if traffic_observed_days else None
    with connect_database(database) as conn:
        for reading_day, reading_status in conn.execute(
            """
            SELECT day, status FROM ebayListingTrafficDays
            WHERE shopId=? AND marketplaceId=? AND status IN ('pilot', 'validated', 'bounded', 'unconfirmed')
            """,
            (shop, str(found[2])),
        ):
            readings[str(reading_day)] = str(reading_status)
    for cursor in days:
        day = cursor.isoformat()
        future = cursor > current
        activity = any(
            _stored_number_is_activity(*stored.get((day, name), (None, None))[:2])
            for name in (IMPRESSIONS, TOTAL_IMPRESSIONS, VIEWS, UNITS_SOLD, UNITS_NET, SALES_AMOUNT)
        )
        existence_state = listing_existence_on_day(
            day,
            str(found[2]),
            published_at=proven_start,
            ended_at=proven_end,
            first_observed_traffic_day=first_observed_traffic_day,
        )
        before_listing = existence_state == NOT_ONLINE and not activity
        situation = _day_situation(day, str(found[2]), moment)
        retry_status, retry_error = retries.get(day, ("", ""))
        ad_status, ad_error = ad_tasks.get(day, ("", ""))
        cells = {}
        for name in (*metric_names, UNITS_NET):
            value, quality, source, updated = stored.get((day, name), (None, None, "", 0))
            cells[name] = resolve_metric(
                family=families[name],
                value=value,
                quality=quality,
                source=source,
                updated=updated,
                day=day,
                marketplace_id=str(found[2]),
                now=moment,
                day_complete=situation["day_complete"],
                utc_closed=situation["utc_closed"],
                retry_status=retry_status,
                retry_error=retry_error,
                ad_status=ad_status,
                ad_error=ad_error,
                future=future,
                traffic_reading=readings.get(day, ""),
                before_listing=before_listing,
            )
        for name in metric_names:
            if future or before_listing:
                continue
            if cells[name].get("quality") == "unconfirmed":
                unconfirmed_counts[name] += 1
            elif cells[name].get("state") == "observed":
                observed_counts[name] += 1
            amount = _observed_amount(cells[name])
            if amount is not None and cells[name].get("quality") != "unconfirmed":
                totals[name] += amount
        net_cell = cells[UNITS_NET]
        if not future and not before_listing:
            if net_cell.get("quality") == "unconfirmed":
                unconfirmed_counts[UNITS_NET] += 1
            elif net_cell.get("state") == "observed":
                observed_counts[UNITS_NET] += 1
        price = _history_cell(metric_history[SALE_PRICE], day, future=future, carry=True)
        ad_rate = _history_cell(metric_history["ad_rate"], day, future=future)
        if ad_rate["state"] == "observed" and ad_rate["source"] == "platform_fallback":
            ad_rate["kind"] = "configured"
        elif ad_rate["state"] == "observed":
            ad_rate["kind"] = "listing"
        stock = _history_cell(stock_history, day, future=future, carry=True)
        title = _history_cell(field_history["title"], day, future=future)
        supplier = _history_cell(supplier_history, day, future=future, carry=True)
        availability = _history_cell(availability_history, day, future=future, carry=True)
        for name, cell in (
            (SALE_PRICE, price), ("stock", stock), ("ad_rate", ad_rate), ("title", title),
            ("supplier_price", supplier), ("availability", availability),
        ):
            if not future and cell["state"] == "observed" and not cell.get("carried"):
                observed_counts[name] += 1
            if cell["change"] in {"Première observation", "Modifié"} and cell["state"] == "observed":
                changes.append({
                    "day": day,
                    "field": name,
                    "change": cell["change"],
                    "value": cell["label"],
                    "previous": cell["previous"],
                    "source": cell["source"],
                    "observedAt": cell["observedAt"],
                })
        click_rate = _ratio_metric(
            cells[VIEWS], cells[IMPRESSIONS], comparable=readings.get(day) != "bounded",
        )
        conversion = _ratio_metric(cells[UNITS_SOLD], cells[VIEWS], comparable=False)
        if future:
            status, status_label = "upcoming", "À venir"
        elif before_listing:
            status, status_label = "not_applicable", "Pas encore créée"
        else:
            elapsed += 1
            states = [cells[name]["state"] for name in (IMPRESSIONS, VIEWS, SALES_AMOUNT, UNITS_SOLD)]
            confirmed = [
                cells[name]["state"] == "observed" and cells[name].get("quality") != "unconfirmed"
                for name in (IMPRESSIONS, VIEWS, SALES_AMOUNT, UNITS_SOLD)
            ]
            if readings.get(day) == "bounded":
                status, status_label = "mixed", "Provenance mixte"
                if str(found[2]) == "EBAY_FR":
                    listing_reconciliation = describe_france_traffic_reconciliation(
                        shop, day, ebay_id=listing_id, database=database,
                    )
                    _apply_listing_reconciliation(cells, listing_reconciliation, listing_id)
                    if listing_reconciliation["divergenceCount"]:
                        status_label = "Divergence historique"
            elif all(confirmed):
                status, status_label = "observed", "Observé"
                observed_days += 1
            elif any(state == "observed" for state in states):
                status, status_label = "partial", "Partiel"
            elif any(state == "error" for state in states):
                status, status_label = "error", "Erreur"
            elif any(state == "pending" for state in states):
                status, status_label = "pending", "En attente"
            elif any(state == "suspended" for state in states):
                status, status_label = "suspended", "Reprise suspendue"
            elif any(state == "to_recover" for state in states):
                status, status_label = "to_recover", "À récupérer"
            elif all(state == "not_applicable" for state in states):
                status, status_label = "not_applicable", "Non applicable"
            else:
                status, status_label = "missing", "Manquant"
        rows.append({
            "day": day,
            "weekday": calendar_day(day, str(found[2])),
            "impressions": cells[IMPRESSIONS],
            "totalImpressions": cells[TOTAL_IMPRESSIONS],
            "views": cells[VIEWS],
            "salesAmount": cells[SALES_AMOUNT],
            "unitsSold": cells[UNITS_SOLD],
            "unitsNet": cells[UNITS_NET],
            "sellingFee": cells[SELLING_FEE],
            "unitsRefunded": cells[UNITS_REFUNDED],
            "refundAmount": cells[REFUND_AMOUNT],
            "lastRefund": _status_cell("upcoming") if future else (
                {"state": "observed", "label": refund_dates[day], "source": "ebay_fulfillment"}
                if refund_dates.get(day) else _status_cell("not_applicable", label="—")
            ),
            "adSpend": cells[AD_SPEND],
            "clickRate": click_rate,
            "conversionRate": conversion,
            "salePrice": price,
            "stock": stock,
            "adRate": ad_rate,
            "title": title,
            "supplierPrice": supplier,
            "availability": availability,
            "conversion": conversion,
            "status": status,
            "statusLabel": status_label,
            "shopEvents": shop_events.get(day, []),
        })
    if elapsed == 0:
        coverage, partial = "Aucune journée écoulée", True
    elif observed_days == elapsed:
        coverage, partial = f"{observed_days} jours observés / {elapsed} jours écoulés", False
    else:
        coverage = f"{observed_days} jours observés / {elapsed} jours écoulés · partiel"
        partial = True
    result = {
        "month": month,
        "period": {"startDay": days[0].isoformat(), "endDay": days[-1].isoformat()},
        "scope": "listing",
        "partial": partial,
        "coverage": coverage,
        "observedDays": observed_days,
        "elapsedDays": elapsed,
        "dayCount": len(rows),
        "bounds": {
            "publicationDay": listed_on,
            "endDay": None,
        },
        "totals": {name: _format_observed_total(amount) for name, amount in totals.items()},
        "coverageByMetric": {
            name: {
                "observed": observed_counts[name],
                "unconfirmed": unconfirmed_counts.get(name, 0),
                "elapsed": elapsed,
            }
            for name in observed_counts
        },
        "changes": changes,
        "refunds": {
            "validated": observed_counts[REFUND_AMOUNT] > 0 or observed_counts[UNITS_REFUNDED] > 0,
            "attachment": "sale",
            "syncedAt": order_synced_at,
            "label": (
                "Remboursements Fulfillment observés, rattachés à la date de vente. "
                "Une quantité reste manquante lorsque eBay ne la fournit pas."
                if observed_counts[REFUND_AMOUNT] > 0 or observed_counts[UNITS_REFUNDED] > 0 else
                "Aucune lecture Fulfillment exploitable sur cette période. Une absence n’est pas zéro."
            ),
        },
        "limits": {
            "netMargin": "indisponible",
            "reason": (
                "La marge nette n’est calculée que lorsque coût fournisseur, frais eBay, publicité "
                "et remboursement sont comparables dans la même devise."
            ),
            "listingStatusHistory": False,
        },
        "listing": {
            "ebayId": str(found[0]),
            "title": str(found[1]),
            "marketplaceId": str(found[2]),
            "timeZone": marketplace_time_zone(str(found[2])),
            "dayConvention": "unconfirmed",
            "currency": str(found[3]),
            "remoteState": str(found[4]),
            "linkStatus": str(found[5]),
            "productId": None if product_id is None else int(product_id),
            "productTitle": product_title,
            "productReference": product_reference,
            "listedOn": listed_on,
            "listedAt": listed_at if listed_at > 0 else None,
        },
        "listings": [
            {"ebayId": str(ebay), "title": str(title), "marketplaceId": str(market)}
            for ebay, title, market in siblings
        ],
        "rows": rows,
    }
    from projects.seller_workspace.services.ebay.listing_series import (
        listing_series_metric_summary,
    )
    result["listingSeries"] = listing_series_metric_summary(
        shop,
        listing_id,
        start_day=days[0].isoformat(),
        end_day=days[-1].isoformat(),
        database=database,
    )
    score_end = min(days[-1], current - timedelta(days=1))
    if score_end >= days[0]:
        scored = list_shop_period_performance(
            shop,
            start_day=days[0].isoformat(),
            end_day=score_end.isoformat(),
            marketplace_id=str(found[2]),
            search=listing_id,
            limit=100,
            offset=0,
            database=database,
        )
        scored_listing = next(
            (item for item in scored["rows"] if item["ebayId"] == listing_id),
            None,
        )
        result["diagnosticScore"] = (
            scored_listing.get("diagnosticScore") if scored_listing else
            {"state": "insufficient_data", "label": "—", "reason": "Annonce hors de la page de cohorte."}
        )
        result["performanceAdvice"] = scored_listing.get("performanceAdvice") if scored_listing else None
        result["performanceAdviceMetrics"] = {
            key: scored_listing.get(key)
            for key in ("impressions", "views", "unitsSold", "availabilityRate")
        } if scored_listing else {}
    else:
        result["diagnosticScore"] = {
            "state": "insufficient_data",
            "label": "—",
            "reason": "Aucune journée terminée dans cette période.",
        }
        result["performanceAdvice"] = None
        result["performanceAdviceMetrics"] = {}
    return result


def active_listing_ids(shop_id: int, database: str | Path = DATABASE) -> list[tuple[str, str]]:
    """Return each active listing with its marketplace. The marketplace is empty when unknown."""

    initialize_performance_collection(database)
    with connect_database(database) as conn:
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
    with connect_database(database) as conn:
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
                SELECT productId, value FROM supplierOfferChanges
                WHERE field='supplier_shipping' AND value IS NOT NULL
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
        upsert_daily_metrics(conn, metric_rows)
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


def traffic_day_is_validated(
    shop_id: int,
    marketplace_id: str,
    day: str,
    database: str | Path = DATABASE,
) -> bool:
    initialize_performance_collection(database)
    with connect_database(database) as conn:
        row = conn.execute(
            """
            SELECT status FROM ebayListingTrafficDays
            WHERE shopId=? AND marketplaceId=? AND day=?
            """,
            (int(shop_id), str(marketplace_id), day),
        ).fetchone()
    return row is not None and str(row[0]) == "validated"


def validated_traffic_days(
    shop_id: int,
    marketplace_id: str,
    database: str | Path = DATABASE,
) -> set[str]:
    initialize_performance_collection(database)
    with connect_database(database) as conn:
        rows = conn.execute(
            """
            SELECT day FROM ebayListingTrafficDays
            WHERE shopId=? AND marketplaceId=? AND status='validated'
            """,
            (int(shop_id), str(marketplace_id)),
        ).fetchall()
    return {str(row[0]) for row in rows}


def settled_traffic_days(
    shop_id: int,
    marketplace_id: str,
    database: str | Path = DATABASE,
) -> set[str]:
    """Days that already have a reading. Bounded history is not due again."""

    initialize_performance_collection(database)
    with connect_database(database) as conn:
        rows = conn.execute(
            """
            SELECT day FROM ebayListingTrafficDays
            WHERE shopId=? AND marketplaceId=? AND status IN ('pilot', 'validated', 'bounded', 'unconfirmed')
            """,
            (int(shop_id), str(marketplace_id)),
        ).fetchall()
    return {str(row[0]) for row in rows}


def _traffic_audit_key(shop_id: int, marketplace_id: str, day: str, kind: str, suffix: str = "") -> str:
    tail = f":{suffix}" if suffix else ""
    return f"daily_traffic:{int(shop_id)}:{marketplace_id}:{day}:{kind}{tail}"


def record_traffic_audit(
    shop_id: int,
    marketplace_id: str,
    day: str,
    kind: str,
    *,
    title: str,
    details: dict | None = None,
    outcome: str = "error",
    suffix: str = "",
    database: str | Path = DATABASE,
) -> None:
    """Write one daily-traffic audit event. The same key does not create a second row."""

    from projects.seller_workspace.services.ebay.activity import record_activity_event

    if kind == "missed" and day and (
        traffic_day_status(shop_id, marketplace_id, day, database) in {
            "pilot", "validated", "bounded", "unconfirmed", "partial",
        }
        or daily_traffic_retry_waiting(shop_id, marketplace_id, day, database=database)
    ):
        close_traffic_audit(shop_id, marketplace_id, day, kind, database=database)
        return
    payload = {"kind": kind, "day": day, "marketplaceId": marketplace_id, "resolved": False}
    payload.update(details or {})
    record_activity_event(
        int(shop_id),
        "error" if outcome == "error" else "sync",
        f"daily_traffic_{kind}",
        title,
        subject_type="shop_day",
        subject_id=day,
        marketplace_id=marketplace_id,
        source="listing_performance",
        outcome=outcome,
        details=payload,
        source_key=_traffic_audit_key(shop_id, marketplace_id, day, kind, suffix),
        database=database,
    )


def close_traffic_audit(
    shop_id: int,
    marketplace_id: str,
    day: str,
    kind: str,
    *,
    suffix: str = "",
    database: str | Path = DATABASE,
) -> None:
    """Mark one open traffic incident closed. A missing incident stays absent."""

    from projects.seller_workspace.services.ebay.activity import initialize_activity_schema

    initialize_activity_schema(database)
    key = _traffic_audit_key(shop_id, marketplace_id, day, kind, suffix)
    with connect_database(database) as conn:
        row = conn.execute(
            "SELECT detailsJson FROM ebayActivityEvents WHERE sourceKey=? AND outcome='error'",
            (key,),
        ).fetchone()
        if row is None:
            return
        try:
            details = json.loads(row[0] or "{}")
        except json.JSONDecodeError:
            details = {}
        if not isinstance(details, dict):
            details = {}
        details["resolved"] = True
        details["status"] = "closed"
        conn.execute(
            """
            UPDATE ebayActivityEvents
            SET outcome='success', category='sync', title=?, detailsJson=?
            WHERE sourceKey=?
            """,
            (f"Alerte close : {marketplace_id} {day} {kind}", json.dumps(details, ensure_ascii=False), key),
        )


def daily_traffic_retry_waiting(
    shop_id: int,
    marketplace_id: str,
    day: str,
    *,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> bool:
    """A later daily attempt is still ahead. The day was read and is not missed."""

    initialize_performance_collection(database)
    moment = int(time.time() if now is None else now)
    with connect_database(database) as conn:
        row = conn.execute(
            """
            SELECT 1 FROM ebayListingDailyTrafficRetries
            WHERE shopId=? AND marketplaceId=? AND day=? AND status='pending'
              AND nextRetryAt IS NOT NULL AND nextRetryAt>?
            """,
            (int(shop_id), str(marketplace_id), day, moment),
        ).fetchone()
    return row is not None


def watch_missed_daily_traffic(
    now: datetime,
    *,
    shop_id: int = 1,
    database: str | Path = DATABASE,
    deadline_minutes: int = 7 * 60 + 20,
) -> dict:
    """Detect a due authorized day that the 06:20 cron did not collect.

    The check reads local state only. A bounded, pilot, validated or unconfirmed
    day is already collected. One marketplace does not open the other's alert.
    """

    if now.tzinfo is None:
        raise ValueError("now must include a timezone")
    opened = []
    closed = []
    active_markets = {
        marketplace
        for _ebay_id, marketplace in active_listing_ids(shop_id, database)
        if marketplace
    }
    for market in sorted(TRAFFIC_DAILY_AUTHORIZED.intersection(active_markets)):
        zone_name = marketplace_time_zone(market)
        if not zone_name:
            continue
        local = now.astimezone(ZoneInfo(zone_name))
        if local.hour * 60 + local.minute < deadline_minutes:
            continue
        due = due_daily_traffic_day(market, now, settled_traffic_days(shop_id, market, database))
        if due is None:
            last = last_completed_civil_day(market, now)
            close_traffic_audit(shop_id, market, last.isoformat(), "missed", database=database)
            closed.append(last.isoformat())
            continue
        if traffic_day_status(shop_id, market, due.isoformat(), database) == "partial" or (
            daily_traffic_retry_waiting(
                shop_id, market, due.isoformat(), now=int(now.timestamp()), database=database,
            )
        ):
            close_traffic_audit(shop_id, market, due.isoformat(), "missed", database=database)
            closed.append(due.isoformat())
            continue
        record_traffic_audit(
            shop_id,
            market,
            due.isoformat(),
            "missed",
            title=f"Journée {market} non collectée",
            details={"status": "missing", "deadline": "07:20"},
            database=database,
        )
        opened.append(due.isoformat())
    return {"opened": opened, "closed": closed}


GERMANY_PILOT_DAY = "2026-10-10"
GERMANY_PILOT_LOT_SIZE = 200


def _germany_pilot_coverage(shop_id: int, day: str, listing_ids: list[str], database: str | Path) -> int:
    if not listing_ids:
        return 0
    with connect_database(database) as conn:
        covered = conn.execute(
            f"""
            SELECT COUNT(*) FROM (
                SELECT ebayId FROM ebayListingDailyMetricsVertical
                WHERE shopId=? AND day=? AND ebayId IN ({",".join("?" * len(listing_ids))})
                  AND metric IN ('impressions', 'views', 'total_impressions')
                GROUP BY ebayId
                HAVING COUNT(DISTINCT metric)=3
            )
            """,
            (int(shop_id), day, *listing_ids),
        ).fetchone()
    return int(covered[0] if covered else 0)


def select_germany_pilot_ids(shop_id: int, database: str | Path = DATABASE) -> list[str]:
    """Active Germany listings, sorted. This does not call eBay."""

    with connect_database(database) as conn:
        rows = conn.execute(
            """
            SELECT ebayId FROM ebayDiscoveredListings
            WHERE shopId=? AND marketplaceId='EBAY_DE' AND remoteState='active'
            ORDER BY ebayId
            """,
            (int(shop_id),),
        ).fetchall()
    return [str(row[0]) for row in rows]


def collect_germany_pilot_lot(
    shop_id: int,
    client,
    lot_number: int,
    *,
    updated: int,
    database: str | Path = DATABASE,
) -> dict:
    """Read one Germany pilot lot. Full coverage stays unconfirmed, not validated."""

    if lot_number not in {1, 2, 3}:
        return {"stopped": "refused", "reason": "only lots 1, 2 and 3 exist", "calls": 0}
    listing_ids = select_germany_pilot_ids(shop_id, database)
    if lot_number == 3:
        chosen = listing_ids[GERMANY_PILOT_LOT_SIZE * 2 :]
        if not chosen or len(chosen) > GERMANY_PILOT_LOT_SIZE:
            return {
                "stopped": "refused", "reason": "the Germany remainder is empty or larger than one call",
                "calls": 0, "requested": len(chosen), "population": len(listing_ids),
            }
    else:
        start = (lot_number - 1) * GERMANY_PILOT_LOT_SIZE
        chosen = listing_ids[start : start + GERMANY_PILOT_LOT_SIZE]
        if len(chosen) != GERMANY_PILOT_LOT_SIZE:
            return {
                "stopped": "refused", "reason": "the Germany lot does not contain 200 listings",
                "calls": 0, "requested": len(chosen), "population": len(listing_ids),
            }
    day = GERMANY_PILOT_DAY
    market = "EBAY_DE"
    try:
        payload = fetch_traffic_report(client, market, day, chosen)
    except Exception as exc:
        status = getattr(exc, "status_code", None)
        record_traffic_audit(
            shop_id, market, day, "http",
            title=f"Appel Traffic {market} en erreur",
            details={"status": status or "exception", "httpStatus": status, "lot": lot_number, "error": str(exc)[:200]},
            suffix=str(lot_number),
            database=database,
        )
        return {
            "stopped": "http", "reason": str(exc)[:200], "calls": 1, "httpStatus": status,
            "requested": len(chosen), "marketplace": market, "day": day,
        }
    attempts = list(getattr(client, "http_attempts", []))
    bad = [
        item for item in attempts
        if item.get("status") in {401, 403, 429, "exception"}
        or (isinstance(item.get("status"), int) and int(item["status"]) >= 500)
    ]
    if bad:
        record_traffic_audit(
            shop_id, market, day, "http",
            title=f"Appel Traffic {market} en erreur",
            details={"status": bad[-1].get("status"), "httpStatus": bad[-1].get("status"), "lot": lot_number},
            suffix=str(lot_number),
            database=database,
        )
        return {
            "stopped": "http", "calls": 1, "httpStatus": bad[-1].get("status"),
            "requested": len(chosen), "marketplace": market, "day": day,
        }
    evidence = traffic_report_batch_evidence(payload, market, day, chosen)
    if not evidence["accepted"]:
        kind = "report_open" if evidence["reason"] == "report_open" else "marketplace"
        record_traffic_audit(
            shop_id, market, day, kind,
            title=f"Rapport Traffic {market} inutilisable",
            details={
                "status": evidence["reason"],
                "lot": lot_number,
                "requested": evidence["requested"],
                "returned": evidence["returned"],
                "absent": len(evidence["absent"]),
                "unexpected": len(evidence["unexpected"]),
                "duplicates": len(evidence["duplicates"]),
                "startDate": str(payload.get("startDate") or ""),
                "endDate": str(payload.get("endDate") or ""),
                "lastUpdatedDate": str(payload.get("lastUpdatedDate") or ""),
            },
            suffix=str(lot_number),
            database=database,
        )
        return {
            "stopped": evidence["reason"],
            "calls": 1,
            "requested": len(chosen),
            "returned": evidence["returned"],
            "unexpected": len(evidence["unexpected"]),
            "duplicates": len(evidence["duplicates"]),
        }
    reported = {row["ebay_id"]: row for row in evidence["rows"]}
    rows = []
    observed_zeros = 0
    for ebay_id, row in reported.items():
        for metric in TRAFFIC_METRICS.values():
            quality, value = row[metric]
            if quality == OBSERVED and str(value) == "0":
                observed_zeros += 1
            rows.append((int(shop_id), ebay_id, day, metric, value, quality, "ebay_analytics", int(updated)))
    returned = set(reported)
    for ebay_id in chosen:
        if ebay_id in returned:
            continue
        for metric in TRAFFIC_METRICS.values():
            rows.append((int(shop_id), ebay_id, day, metric, None, MISSING, "ebay_analytics", int(updated)))
    _store_new_traffic_rows(rows, database)
    covered = _germany_pilot_coverage(shop_id, day, listing_ids, database)
    complete = covered == len(listing_ids) and len(listing_ids) > 0
    day_status = "unconfirmed" if complete else "partial"
    _mark_traffic_day(shop_id, market, day, payload, status=day_status, updated=updated, database=database)
    record_traffic_audit(
        shop_id, market, day, "collected",
        title=f"Collecte Traffic {market} enregistrée",
        details={
            "status": day_status, "lot": lot_number, "requested": len(chosen),
            "returned": len(returned), "absent": len(chosen) - len(returned),
            "httpStatus": 200, "population": len(listing_ids), "covered": covered,
            "validated": False, "sellerHubCompared": False,
            "startDate": str(payload.get("startDate") or ""),
            "endDate": str(payload.get("endDate") or ""),
            "lastUpdatedDate": str(payload.get("lastUpdatedDate") or ""),
        },
        outcome="success",
        suffix=str(lot_number),
        database=database,
    )
    return {
        "stopped": "completed",
        "calls": 1,
        "marketplace": market,
        "day": day,
        "status": day_status,
        "validated": False,
        "covered": covered,
        "requested": len(chosen),
        "returned": len(returned),
        "absent": len(chosen) - len(returned),
        "observedZeros": observed_zeros,
        "population": len(listing_ids),
        "firstId": chosen[0],
        "lastId": chosen[-1],
        "startDate": str(payload.get("startDate") or ""),
        "endDate": str(payload.get("endDate") or ""),
        "lastUpdatedDate": str(payload.get("lastUpdatedDate") or ""),
        "totals": _traffic_totals(shop_id, day, database, chosen),
    }


GERMANY_HISTORICAL_DAYS = (
    "2026-10-05", "2026-10-06", "2026-10-07", "2026-10-08", "2026-10-09", "2026-10-10",
)
GERMANY_HISTORICAL_EXTRAS = (
    "398363207046",
    "920005691167",
    "920005915532",
    "920005917976",
)
GERMANY_HISTORICAL_UNCERTAIN = "395767130095"
GERMANY_HISTORICAL_POPULATION = 581


def select_germany_historical_ids(shop_id: int, database: str | Path = DATABASE) -> dict:
    """Return the 581 Germany listings prepared for 8 and 9 October.

    The uncertain listing without a reliable date stays out. This does not
    call eBay. A changed active set refuses the selection.
    """

    active = select_germany_pilot_ids(shop_id, database)
    with connect_database(database) as conn:
        history = {
            str(row[0])
            for row in _optional_rows(
                conn,
                """
                SELECT ebayId FROM ebayListingHistory
                WHERE shopId=? AND marketplaceId='EBAY_DE'
                """,
                (int(shop_id),),
            )
        }
    missing = [ebay_id for ebay_id in GERMANY_HISTORICAL_EXTRAS if ebay_id not in history or ebay_id in set(active)]
    chosen = sorted(set(active).union(GERMANY_HISTORICAL_EXTRAS))
    if (
        len(active) != 577
        or missing
        or GERMANY_HISTORICAL_UNCERTAIN in chosen
        or len(chosen) != GERMANY_HISTORICAL_POPULATION
    ):
        return {
            "stopped": "refused",
            "reason": "the Germany historical population changed",
            "calls": 0,
            "active": len(active),
            "population": len(chosen),
            "missingExtras": missing,
        }
    return {
        "listingIds": chosen,
        "active": len(active),
        "population": len(chosen),
        "firstId": chosen[0],
        "lastId": chosen[-1],
    }


def archive_germany_day_observations(
    shop_id: int,
    day: str,
    *,
    archived_at: int,
    database: str | Path = DATABASE,
    ebay_ids: list[str] | None = None,
) -> dict:
    """Copy one Germany day's traffic rows into the immutable archive.

    Current rows are not updated. France and the United States are not read.
    A second run inserts nothing.
    """

    if day not in GERMANY_HISTORICAL_DAYS:
        raise ValueError("only the prepared Germany days can be archived")
    initialize_performance_collection(database)
    limited = ""
    params: list = [int(shop_id), day]
    if ebay_ids is not None:
        limited = f" AND m.ebayId IN ({','.join('?' * len(ebay_ids))})"
        params.extend(ebay_ids)
    with connect_database(database) as conn:
        candidates = list(conn.execute(
            f"""
            SELECT m.ebayId, m.metric, m.value, m.quality, m.source, m.updated
            FROM ebayListingDailyMetricsVertical m
            WHERE m.shopId=? AND m.day=?
              AND m.metric IN ('impressions', 'views', 'total_impressions')
              {limited}
              AND (
                EXISTS (
                    SELECT 1 FROM ebayDiscoveredListings d
                    WHERE d.shopId=m.shopId AND d.ebayId=m.ebayId AND d.marketplaceId='EBAY_DE'
                )
                OR EXISTS (
                    SELECT 1 FROM ebayListingHistory h
                    WHERE h.shopId=m.shopId AND h.ebayId=m.ebayId AND h.marketplaceId='EBAY_DE'
                )
              )
            """,
            tuple(params),
        ))
        inserted = 0
        for ebay_id, metric, value, quality, source, observed_at in candidates:
            cursor = conn.execute(
                """
                INSERT INTO ebayListingTrafficObservationArchive (
                    shopId, marketplaceId, ebayId, day, metric, value, quality,
                    source, observedAt, collectionId, archivedAt
                ) VALUES (?, 'EBAY_DE', ?, ?, ?, ?, ?, ?, ?, '', ?)
                ON CONFLICT(shopId, marketplaceId, ebayId, day, metric, observedAt) DO NOTHING
                """,
                (
                    int(shop_id), str(ebay_id), day, str(metric), value, str(quality),
                    str(source), int(observed_at), int(archived_at),
                ),
            )
            inserted += int(cursor.rowcount or 0)
    result = {
        "day": day,
        "marketplace": "EBAY_DE",
        "candidates": len(candidates),
        "inserted": inserted,
        "alreadyArchived": len(candidates) - inserted,
    }
    from projects.seller_workspace.services.ebay.activity import record_activity_event

    record_activity_event(
        int(shop_id),
        "sync",
        "germany_traffic_archive",
        "Archivage des observations Traffic Allemagne",
        subject_type="shop_day",
        subject_id=day,
        marketplace_id="EBAY_DE",
        source="listing_performance",
        outcome="success",
        details={**result, "archivedAt": int(archived_at)},
        source_key=(
            f"germany_traffic_archive:{int(shop_id)}:{day}:{int(archived_at)}:{result['inserted']}"
        ),
        database=database,
    )
    return result


BERLIN_OCTOBER9_STAMP = 1791716934
BERLIN_OCTOBER9_FINGERPRINT = "306d01b520631be48b754c603d310669969361c5eda4f426de0b9e7edc080db5"
BERLIN_OCTOBER9_COLLECTION = "current_before_berlin_2026-10-09"


def reconcile_germany_october9_to_berlin(
    shop_id: int = 1,
    *,
    database: str | Path = DATABASE,
    execute: bool = False,
) -> dict:
    """Make 9 October Germany current rows follow the stored Berlin report.

    A matching number keeps the Berlin provenance timestamp. The previous
    current row is archived first. Nothing is written when execute is false.
    """

    metrics = ("impressions", "views", "total_impressions")
    initialize_performance_collection(database)
    prepared = select_germany_historical_ids(shop_id, database)
    if prepared.get("stopped"):
        return prepared
    chosen = list(prepared["listingIds"])
    with connect_database(database) as conn:
        current, fresh = _october9_germany_maps(conn, shop_id, chosen, metrics)
        expected_keys = {(ebay_id, metric) for ebay_id in chosen for metric in metrics}
        if set(current) != expected_keys:
            return {"stopped": "incomplete", "calls": 0, "cells": len(current)}
        target = {}
        for ebay_id in chosen:
            for metric in metrics:
                if (ebay_id, metric) in fresh:
                    value, quality = fresh[(ebay_id, metric)]
                else:
                    value, quality = current[(ebay_id, metric)][:2]
                target[(ebay_id, metric)] = (value, quality, "ebay_analytics", BERLIN_OCTOBER9_STAMP)
        fingerprint = _traffic_cell_fingerprint(chosen, metrics, target)
        if fingerprint != BERLIN_OCTOBER9_FINGERPRINT:
            return {"stopped": "fingerprint", "calls": 0, "fingerprint": fingerprint}
        replaced = sum(1 for key, cell in target.items() if current[key][:2] != cell[:2])
        restamped = sum(
            1 for key, cell in target.items()
            if current[key][:2] == cell[:2] and current[key][3] != cell[3]
        )
        preview = {
            "stopped": "simulated",
            "calls": 0,
            "fingerprint": fingerprint,
            "replaced": replaced,
            "restamped": restamped,
            "added": 0,
            "toMissing": sum(1 for key, cell in target.items() if cell[1] == "missing" and current[key][1] != "missing"),
            "status": "bounded",
        }
        if not execute:
            return preview
        if all(current[key] == cell for key, cell in target.items()):
            _set_germany_october9_unconfirmed(conn, shop_id)
            conn.commit()
            return {**preview, "stopped": "already", "status": "unconfirmed", "archived": 0}
        archived = 0
        for (ebay_id, metric), (value, quality, source, observed_at) in current.items():
            cursor = conn.execute(
                """
                INSERT INTO ebayListingTrafficObservationArchive (
                    shopId, marketplaceId, ebayId, day, metric, value, quality,
                    source, observedAt, collectionId, archivedAt
                ) VALUES (?, 'EBAY_DE', ?, '2026-10-09', ?, ?, ?, ?, ?, ?, strftime('%s','now'))
                ON CONFLICT(shopId, marketplaceId, ebayId, day, metric, observedAt) DO NOTHING
                """,
                (int(shop_id), ebay_id, metric, value, quality, source, int(observed_at), BERLIN_OCTOBER9_COLLECTION),
            )
            archived += int(cursor.rowcount or 0)
        for (ebay_id, metric), (value, quality, source, observed_at) in target.items():
            if current[(ebay_id, metric)] == (value, quality, source, observed_at):
                continue
            upsert_daily_metric(
                conn, int(shop_id), ebay_id, "2026-10-09", metric,
                value, quality, source, int(observed_at),
            )
        written, _fresh = _october9_germany_maps(conn, shop_id, chosen, metrics)
        confirmed = _traffic_cell_fingerprint(chosen, metrics, {
            key: (row[0], row[1], row[2], row[3]) for key, row in written.items()
        })
        if confirmed != BERLIN_OCTOBER9_FINGERPRINT:
            conn.rollback()
            return {"stopped": "fingerprint", "calls": 0, "fingerprint": confirmed, "rolledBack": True}
        _set_germany_october9_unconfirmed(conn, shop_id)
        conn.commit()
    from projects.seller_workspace.services.ebay.activity import record_activity_event

    record_activity_event(
        int(shop_id),
        "sync",
        "germany_traffic_reconciled",
        "Rapport Traffic EBAY_DE aligné sur Europe/Berlin",
        subject_type="shop_day",
        subject_id="2026-10-09",
        marketplace_id="EBAY_DE",
        source="listing_performance",
        outcome="success",
        details={
            "day": "2026-10-09",
            "status": "unconfirmed",
            "validated": False,
            "sellerHubCompared": False,
            "fingerprint": fingerprint,
            "replaced": replaced,
            "restamped": restamped,
            "toMissing": preview["toMissing"],
            "archived": archived,
            "collectionId": BERLIN_OCTOBER9_COLLECTION,
            "startDate": "2026-10-08T22:00:00.000Z",
            "endDate": "2026-10-09T21:59:59.000Z",
            "lastUpdatedDate": "2026-10-11T11:08:57.258Z",
            "referenceUpdated": BERLIN_OCTOBER9_STAMP,
        },
        source_key=f"germany_traffic_reconciled:{int(shop_id)}:2026-10-09:{fingerprint[:16]}",
        database=database,
    )
    return {**preview, "stopped": "reconciled", "status": "unconfirmed", "archived": archived, "validated": False}


def restore_germany_october9_before_berlin_switch(
    shop_id: int = 1,
    *,
    database: str | Path = DATABASE,
    listing_ids: list[str] | None = None,
) -> dict:
    """Restore the mixed 9 October rows from the archive taken before the switch."""

    metrics = ("impressions", "views", "total_impressions")
    if listing_ids is None:
        prepared = select_germany_historical_ids(shop_id, database)
        if prepared.get("stopped"):
            return prepared
        chosen = list(prepared["listingIds"])
    else:
        chosen = list(listing_ids)
    restored = 0
    with connect_database(database) as conn:
        for ebay_id in chosen:
            for metric in metrics:
                row = conn.execute(
                    """
                    SELECT value, quality, source, observedAt
                    FROM ebayListingTrafficObservationArchive
                    WHERE shopId=? AND marketplaceId='EBAY_DE' AND ebayId=? AND day='2026-10-09'
                      AND metric=? AND collectionId=?
                    ORDER BY observedAt DESC
                    LIMIT 1
                    """,
                    (int(shop_id), ebay_id, metric, BERLIN_OCTOBER9_COLLECTION),
                ).fetchone()
                if row is None:
                    row = conn.execute(
                        """
                        SELECT value, quality, source, observedAt
                        FROM ebayListingTrafficObservationArchive
                        WHERE shopId=? AND marketplaceId='EBAY_DE' AND ebayId=? AND day='2026-10-09'
                          AND metric=? AND collectionId='' AND observedAt!=?
                        ORDER BY observedAt DESC
                        LIMIT 1
                        """,
                        (int(shop_id), ebay_id, metric, BERLIN_OCTOBER9_STAMP),
                    ).fetchone()
                if row is None:
                    continue
                upsert_daily_metric(
                    conn, int(shop_id), ebay_id, "2026-10-09", metric,
                    row[0], row[1], row[2], int(row[3]),
                )
                restored += 1
        conn.execute(
            """
            UPDATE ebayListingTrafficDays SET status='bounded'
            WHERE shopId=? AND marketplaceId='EBAY_DE' AND day='2026-10-09'
            """,
            (int(shop_id),),
        )
    return {"restored": restored, "status": "bounded"}


def _october9_germany_maps(conn, shop_id: int, chosen: list[str], metrics: tuple[str, ...]) -> tuple[dict, dict]:
    placeholders = ",".join("?" * len(chosen))
    current = {}
    for ebay_id, metric, value, quality, source, updated in conn.execute(
        f"""
        SELECT ebayId, metric, value, quality, source, updated
        FROM ebayListingDailyMetricsVertical
        WHERE shopId=? AND day='2026-10-09' AND ebayId IN ({placeholders})
          AND metric IN ('impressions', 'views', 'total_impressions')
        """,
        (int(shop_id), *chosen),
    ):
        current[(str(ebay_id), str(metric))] = (value, str(quality), str(source), int(updated))
    fresh = {}
    for ebay_id, metric, value, quality in conn.execute(
        """
        SELECT ebayId, metric, value, quality
        FROM ebayListingTrafficObservationArchive
        WHERE shopId=? AND marketplaceId='EBAY_DE' AND day='2026-10-09' AND collectionId='fresh_report'
        """,
        (int(shop_id),),
    ):
        if (str(ebay_id), str(metric))[0] in set(chosen) and str(metric) in metrics:
            fresh[(str(ebay_id), str(metric))] = (value, str(quality))
    return current, fresh


def _traffic_cell_fingerprint(chosen: list[str], metrics: tuple[str, ...], cells: dict) -> str:
    import hashlib

    digest = hashlib.sha256()
    for ebay_id in chosen:
        for metric in metrics:
            digest.update(repr((ebay_id, metric, cells[(ebay_id, metric)])).encode())
    return digest.hexdigest()


def _set_germany_october9_unconfirmed(conn, shop_id: int) -> None:
    conn.execute(
        """
        UPDATE ebayListingTrafficDays
        SET status='unconfirmed'
        WHERE shopId=? AND marketplaceId='EBAY_DE' AND day='2026-10-09' AND status='bounded'
        """,
        (int(shop_id),),
    )


def _merge_germany_historical_rows(
    shop_id: int,
    day: str,
    rows: list[tuple],
    *,
    updated: int,
    database: str | Path,
) -> dict:
    """Fill gaps. An existing observation stays current, and a different fresh value is archived."""

    initialize_performance_collection(database)
    preserved = 0
    written = 0
    divergences = []
    with connect_database(database) as conn:
        for _shop_id, ebay_id, row_day, metric, value, quality, source, row_updated in rows:
            current = conn.execute(
                """
                SELECT value, quality, source, updated
                FROM ebayListingDailyMetricsVertical
                WHERE shopId=? AND ebayId=? AND day=? AND metric=?
                """,
                (int(shop_id), ebay_id, row_day, metric),
            ).fetchone()
            if current is not None and str(current[1]) == OBSERVED:
                preserved += 1
                same = str(quality) == OBSERVED and str(current[0] if current[0] is not None else "") == str(value if value is not None else "")
                if same:
                    continue
                kind = "historical_absent_from_new" if str(quality) == MISSING else "different_value"
                conn.execute(
                    """
                    INSERT INTO ebayListingTrafficObservationArchive (
                        shopId, marketplaceId, ebayId, day, metric, value, quality,
                        source, observedAt, collectionId, archivedAt
                    ) VALUES (?, 'EBAY_DE', ?, ?, ?, ?, ?, ?, ?, 'fresh_report', ?)
                    ON CONFLICT(shopId, marketplaceId, ebayId, day, metric, observedAt) DO NOTHING
                    """,
                    (
                        int(shop_id), str(ebay_id), str(row_day), str(metric), value, str(quality),
                        str(source), int(row_updated), int(updated),
                    ),
                )
                divergences.append({
                    "ebayId": str(ebay_id),
                    "metric": str(metric),
                    "kind": kind,
                    "previous": current[0],
                    "fresh": value,
                })
                continue
            changed = upsert_daily_metric(
                conn, int(shop_id), ebay_id, row_day, metric, value, quality,
                source, row_updated, protect_observed=True,
            )
            written += int(changed)
    return {"preserved": preserved, "written": written, "divergences": divergences}


def collect_germany_historical_day(
    shop_id: int,
    client,
    day: str,
    *,
    updated: int,
    database: str | Path = DATABASE,
) -> dict:
    """Collect one prepared Germany day. It is never marked validated."""

    if day not in GERMANY_HISTORICAL_DAYS:
        return {"stopped": "refused", "reason": "only 8 and 9 October are prepared", "calls": 0}
    selection = select_germany_historical_ids(shop_id, database)
    if selection.get("stopped"):
        return selection
    chosen = list(selection["listingIds"])
    batches = [chosen[start : start + TRAFFIC_BATCH] for start in range(0, len(chosen), TRAFFIC_BATCH)]
    if len(batches) != 3:
        return {"stopped": "refused", "reason": "the Germany day is not exactly three calls", "calls": 0, "requested": len(chosen)}
    market = "EBAY_DE"
    preserved = 0
    written = 0
    divergences = []
    returned_ids: set[str] = set()
    observed_zeros = 0
    last_payload: dict = {}
    batch_evidence: list[dict] = []
    for lot_number, batch in enumerate(batches, start=1):
        try:
            payload = fetch_traffic_report(client, market, day, batch)
        except Exception as exc:
            status = getattr(exc, "status_code", None)
            record_traffic_audit(
                shop_id, market, day, "http",
                title=f"Appel Traffic {market} en erreur",
                details={"status": status or "exception", "httpStatus": status, "lot": lot_number, "error": str(exc)[:200]},
                suffix=f"{day}-{lot_number}",
                database=database,
            )
            return {
                "stopped": "http", "reason": str(exc)[:200], "calls": lot_number, "httpStatus": status,
                "requested": len(chosen), "marketplace": market, "day": day,
            }
        attempts = list(getattr(client, "http_attempts", []))
        bad = [
            item for item in attempts
            if item.get("status") in {401, 403, 429, "exception"}
            or (isinstance(item.get("status"), int) and int(item["status"]) >= 500)
        ]
        if bad:
            record_traffic_audit(
                shop_id, market, day, "http",
                title=f"Appel Traffic {market} en erreur",
                details={"status": bad[-1].get("status"), "httpStatus": bad[-1].get("status"), "lot": lot_number},
                suffix=f"{day}-{lot_number}",
                database=database,
            )
            return {
                "stopped": "http", "calls": lot_number, "httpStatus": bad[-1].get("status"),
                "requested": len(chosen), "marketplace": market, "day": day,
            }
        evidence = traffic_report_batch_evidence(payload, market, day, batch)
        if not evidence["accepted"]:
            kind = "report_open" if evidence["reason"] == "report_open" else "marketplace"
            record_traffic_audit(
                shop_id, market, day, kind,
                title=f"Rapport Traffic {market} inutilisable",
                details={
                    "status": evidence["reason"],
                    "lot": lot_number,
                    "requested": evidence["requested"],
                    "returned": evidence["returned"],
                    "absent": len(evidence["absent"]),
                    "unexpected": len(evidence["unexpected"]),
                    "duplicates": len(evidence["duplicates"]),
                    "startDate": str(payload.get("startDate") or ""),
                    "endDate": str(payload.get("endDate") or ""),
                    "lastUpdatedDate": str(payload.get("lastUpdatedDate") or ""),
                },
                suffix=f"{day}-{lot_number}",
                database=database,
            )
            return {
                "stopped": evidence["reason"],
                "calls": lot_number, "requested": len(chosen), "day": day,
                "startDate": str(payload.get("startDate") or ""),
                "endDate": str(payload.get("endDate") or ""),
            }
        batch_evidence.append({key: value for key, value in evidence.items() if key != "rows"})
        reported = {row["ebay_id"]: row for row in evidence["rows"]}
        fresh_rows = []
        returned_ids.update(reported)
        for ebay_id, row in reported.items():
            for metric in TRAFFIC_METRICS.values():
                quality, value = row[metric]
                if quality == OBSERVED and str(value) == "0":
                    observed_zeros += 1
                fresh_rows.append((int(shop_id), ebay_id, day, metric, value, quality, "ebay_analytics", int(updated)))
        for ebay_id in batch:
            if ebay_id in reported:
                continue
            for metric in TRAFFIC_METRICS.values():
                fresh_rows.append((int(shop_id), ebay_id, day, metric, None, MISSING, "ebay_analytics", int(updated)))
        merged = _merge_germany_historical_rows(shop_id, day, fresh_rows, updated=updated, database=database)
        preserved += int(merged["preserved"])
        written += int(merged["written"])
        divergences.extend(merged["divergences"])
        last_payload = payload
    covered = _germany_pilot_coverage(shop_id, day, chosen, database)
    with connect_database(database) as conn:
        placeholders = ",".join("?" * len(chosen))
        old_observed = conn.execute(
            f"""
            SELECT COUNT(*) FROM ebayListingDailyMetricsVertical
            WHERE shopId=? AND day=? AND quality='observed' AND updated!=?
              AND metric IN ('impressions', 'views', 'total_impressions')
              AND ebayId IN ({placeholders})
            """,
            (int(shop_id), day, int(updated), *chosen),
        ).fetchone()
    kept = int(old_observed[0] if old_observed else 0)
    if covered != len(chosen):
        day_status = "partial"
    elif kept:
        day_status = "bounded"
    else:
        day_status = "unconfirmed"
    _mark_traffic_day(shop_id, market, day, last_payload, status=day_status, updated=updated, database=database)
    kinds: dict[str, int] = {}
    for item in divergences:
        kinds[item["kind"]] = kinds.get(item["kind"], 0) + 1
    record_traffic_audit(
        shop_id, market, day, "collected",
        title=f"Collecte Traffic {market} enregistrée",
        details={
            "status": day_status,
            "requested": len(chosen),
            "returned": len(returned_ids),
            "absent": len(chosen) - len(returned_ids),
            "batches": len(batch_evidence),
            "unknownCells": sum(int(item["unknownCells"]) for item in batch_evidence),
            "inferredZeros": 0,
            "inferenceEligible": False,
            "httpStatus": 200,
            "divergences": len(divergences),
            "validated": False,
            "startDate": str(last_payload.get("startDate") or ""),
            "endDate": str(last_payload.get("endDate") or ""),
        },
        outcome="success",
        suffix=f"{day}-aggregate",
        database=database,
    )
    return {
        "stopped": "completed",
        "calls": len(batches),
        "marketplace": market,
        "day": day,
        "status": day_status,
        "validated": False,
        "covered": covered,
        "requested": len(chosen),
        "returned": len(returned_ids),
        "absent": len(chosen) - len(returned_ids),
        "observedZeros": observed_zeros,
        "preservedObserved": preserved,
        "freshDivergences": len(divergences),
        "divergenceKinds": kinds,
        "divergenceExamples": divergences[:20],
        "population": len(chosen),
        "firstId": chosen[0],
        "lastId": chosen[-1],
        "startDate": str(last_payload.get("startDate") or ""),
        "endDate": str(last_payload.get("endDate") or ""),
        "lastUpdatedDate": str(last_payload.get("lastUpdatedDate") or ""),
        "totals": _traffic_totals(shop_id, day, database, chosen),
        "written": written,
    }


def select_germany_day_ids(shop_id: int, day: str, database: str | Path = DATABASE) -> dict:
    """Rebuild one Germany civil day. Discovery alone does not remove a listing."""

    if day not in {"2026-10-05", "2026-10-06", "2026-10-07", "2026-10-10"}:
        return {"stopped": "refused", "reason": "this Germany day is not prepared", "calls": 0}
    prepared = select_germany_historical_ids(shop_id, database)
    if prepared.get("stopped"):
        return prepared
    start, exclusive_end = local_day_bounds(date.fromisoformat(day), "Europe/Berlin")
    with connect_database(database) as conn:
        active = {
            str(row[0]): datetime.fromtimestamp(int(row[1] or 0), timezone.utc)
            for row in conn.execute(
                """
                SELECT ebayId, created FROM ebayDiscoveredListings
                WHERE shopId=? AND marketplaceId='EBAY_DE' AND remoteState='active'
                """,
                (int(shop_id),),
            )
        }
        publish = {}
        for created, details in conn.execute(
            """
            SELECT created, detailsJson FROM ebayActivityEvents
            WHERE marketplaceId='EBAY_DE' AND action IN ('published_live', 'published_out_of_stock')
            """
        ):
            try:
                item = str(json.loads(details or "{}").get("listingId") or "")
            except json.JSONDecodeError:
                continue
            if not item:
                continue
            moment = datetime.fromtimestamp(int(created or 0), timezone.utc)
            if item not in publish or moment < publish[item]:
                publish[item] = moment
        offers = {}
        for ebay_id, published_at in _optional_rows(
            conn,
            """
            SELECT listingId, publishedAt FROM ebayPendingReviewOffers
            WHERE marketplaceId='EBAY_DE' AND listingId!=''
            """,
            (),
        ):
            if not published_at:
                continue
            moment = datetime.fromtimestamp(int(published_at), timezone.utc)
            if str(ebay_id) not in offers or moment < offers[str(ebay_id)]:
                offers[str(ebay_id)] = moment
        ends = {}
        for ebay_id, state, occurred in _optional_rows(
            conn,
            """
            SELECT ebayId, state, occurredAt FROM ebayListingHistory
            WHERE shopId=? AND marketplaceId='EBAY_DE'
            """,
            (int(shop_id),),
        ):
            moment = datetime.fromtimestamp(int(occurred or 0), timezone.utc)
            previous = ends.get(str(ebay_id))
            if previous is None or moment < previous[0]:
                ends[str(ebay_id)] = (moment, str(state))
        for ebay_id, created in _optional_rows(
            conn,
            "SELECT subjectId, MIN(created) FROM ebayActivityEvents WHERE action='listing_ended_by_seller' GROUP BY 1",
            (),
        ):
            attributed = str(ebay_id) in ends or str(ebay_id) in active or str(ebay_id) in publish or str(ebay_id) in offers
            if not attributed:
                continue
            moment = datetime.fromtimestamp(int(created or 0), timezone.utc)
            previous = ends.get(str(ebay_id))
            if previous is None or moment < previous[0]:
                ends[str(ebay_id)] = (moment, "listing_ended_by_seller")
    known = set(active) | set(publish) | set(offers) | {ebay_id for ebay_id in ends if ebay_id in set(active) | set(publish) | set(offers) or ebay_id in ends}
    chosen = []
    for ebay_id in known:
        if ebay_id == GERMANY_HISTORICAL_UNCERTAIN:
            continue
        if ebay_id in publish:
            exist, source = publish[ebay_id], "local_publish_event"
        elif ebay_id in offers:
            exist, source = offers[ebay_id], "offer_publishedAt"
        elif ebay_id in active:
            exist, source = active[ebay_id], "discovered"
        else:
            exist, source = None, ""
        ended = ends.get(ebay_id)
        if exist is not None and exist >= exclusive_end and source != "discovered":
            continue
        if ended is not None and ended[0] < start and (exist is None or exist <= ended[0] or source == "discovered"):
            continue
        if exist is None and (ended is None or ended[0] < start):
            continue
        if ebay_id not in set(active) | set(publish) | set(offers) and ebay_id not in ends:
            continue
        chosen.append(ebay_id)
    expected = set(prepared["listingIds"])
    if set(chosen) != expected or GERMANY_HISTORICAL_UNCERTAIN in chosen:
        return {
            "stopped": "refused",
            "reason": "the rebuilt Germany day does not match the prepared population",
            "calls": 0,
            "population": len(chosen),
            "expected": len(expected),
            "missing": sorted(expected - set(chosen))[:20],
            "extra": sorted(set(chosen) - expected)[:20],
        }
    listing_ids = sorted(expected)
    return {
        "listingIds": listing_ids,
        "population": len(listing_ids),
        "calls": (len(listing_ids) + TRAFFIC_BATCH - 1) // TRAFFIC_BATCH,
        "firstId": listing_ids[0],
        "lastId": listing_ids[-1],
        "day": day,
    }


def collect_germany_prepared_ids(
    shop_id: int,
    client,
    day: str,
    listing_ids: list[str],
    *,
    updated: int,
    database: str | Path = DATABASE,
    refresh_day_status: bool = True,
    allowed_days: tuple[str, ...] | None = None,
) -> dict:
    """Read one prepared Germany set. A preserved observation makes the day bounded."""

    permitted = GERMANY_HISTORICAL_DAYS if allowed_days is None else tuple(allowed_days)
    if day not in permitted:
        return {"stopped": "refused", "reason": "this Germany day is not prepared", "calls": 0}
    chosen = [str(ebay_id) for ebay_id in listing_ids]
    if not chosen or len(chosen) > TRAFFIC_BATCH * 3:
        return {"stopped": "refused", "reason": "the Germany set does not fit in three calls", "calls": 0, "requested": len(chosen)}
    batches = [chosen[start : start + TRAFFIC_BATCH] for start in range(0, len(chosen), TRAFFIC_BATCH)]
    market = "EBAY_DE"
    preserved = 0
    divergences = []
    returned_ids: set[str] = set()
    observed_zeros = 0
    last_payload: dict = {}
    batch_evidence: list[dict] = []
    for lot_number, batch in enumerate(batches, start=1):
        try:
            payload = fetch_traffic_report(client, market, day, batch)
        except Exception as exc:
            status = getattr(exc, "status_code", None)
            record_traffic_audit(
                shop_id, market, day, "http",
                title=f"Appel Traffic {market} en erreur",
                details={"status": status or "exception", "httpStatus": status, "lot": lot_number, "error": str(exc)[:200]},
                suffix=f"{day}-{lot_number}",
                database=database,
            )
            return {"stopped": "http", "reason": str(exc)[:200], "calls": lot_number, "httpStatus": status, "day": day, "requested": len(chosen)}
        attempts = list(getattr(client, "http_attempts", []))
        bad = [
            item for item in attempts
            if item.get("status") in {401, 403, 429, "exception"}
            or (isinstance(item.get("status"), int) and int(item["status"]) >= 500)
        ]
        if bad:
            record_traffic_audit(
                shop_id, market, day, "http",
                title=f"Appel Traffic {market} en erreur",
                details={"status": bad[-1].get("status"), "httpStatus": bad[-1].get("status"), "lot": lot_number},
                suffix=f"{day}-{lot_number}",
                database=database,
            )
            return {"stopped": "http", "calls": lot_number, "httpStatus": bad[-1].get("status"), "day": day, "requested": len(chosen)}
        evidence = traffic_report_batch_evidence(payload, market, day, batch)
        if not evidence["accepted"]:
            kind = "report_open" if evidence["reason"] == "report_open" else "marketplace"
            record_traffic_audit(
                shop_id, market, day, kind,
                title=f"Rapport Traffic {market} inutilisable",
                details={
                    "status": evidence["reason"],
                    "lot": lot_number,
                    "requested": evidence["requested"],
                    "returned": evidence["returned"],
                    "absent": len(evidence["absent"]),
                    "unexpected": len(evidence["unexpected"]),
                    "duplicates": len(evidence["duplicates"]),
                    "startDate": str(payload.get("startDate") or ""),
                    "endDate": str(payload.get("endDate") or ""),
                    "lastUpdatedDate": str(payload.get("lastUpdatedDate") or ""),
                },
                suffix=f"{day}-{lot_number}",
                database=database,
            )
            return {
                "stopped": evidence["reason"],
                "calls": lot_number, "day": day, "requested": len(chosen),
                "startDate": str(payload.get("startDate") or ""),
                "endDate": str(payload.get("endDate") or ""),
            }
        batch_evidence.append({key: value for key, value in evidence.items() if key != "rows"})
        reported = {row["ebay_id"]: row for row in evidence["rows"]}
        fresh_rows = []
        returned_ids.update(reported)
        for ebay_id, row in reported.items():
            for metric in TRAFFIC_METRICS.values():
                quality, value = row[metric]
                if quality == OBSERVED and str(value) == "0":
                    observed_zeros += 1
                fresh_rows.append((int(shop_id), ebay_id, day, metric, value, quality, "ebay_analytics", int(updated)))
        for ebay_id in batch:
            if ebay_id in reported:
                continue
            for metric in TRAFFIC_METRICS.values():
                fresh_rows.append((int(shop_id), ebay_id, day, metric, None, MISSING, "ebay_analytics", int(updated)))
        merged = _merge_germany_historical_rows(shop_id, day, fresh_rows, updated=updated, database=database)
        preserved += int(merged["preserved"])
        divergences.extend(merged["divergences"])
        last_payload = payload
    covered = _germany_pilot_coverage(shop_id, day, chosen, database)
    with connect_database(database) as conn:
        placeholders = ",".join("?" * len(chosen))
        old_observed = conn.execute(
            f"""
            SELECT COUNT(*) FROM ebayListingDailyMetricsVertical
            WHERE shopId=? AND day=? AND quality='observed' AND updated!=?
              AND metric IN ('impressions', 'views', 'total_impressions')
              AND ebayId IN ({placeholders})
            """,
            (int(shop_id), day, int(updated), *chosen),
        ).fetchone()
    kept = int(old_observed[0] if old_observed else 0)
    if covered != len(chosen):
        day_status = "partial"
    elif kept:
        day_status = "bounded"
    else:
        day_status = "unconfirmed"
    if refresh_day_status:
        _mark_traffic_day(shop_id, market, day, last_payload, status=day_status, updated=updated, database=database)
    kinds: dict[str, int] = {}
    for item in divergences:
        kinds[item["kind"]] = kinds.get(item["kind"], 0) + 1
    record_traffic_audit(
        shop_id, market, day, "collected",
        title=f"Collecte Traffic {market} enregistrée",
        details={
            "status": day_status,
            "requested": len(chosen),
            "returned": len(returned_ids),
            "absent": len(chosen) - len(returned_ids),
            "batches": len(batch_evidence),
            "unknownCells": sum(int(item["unknownCells"]) for item in batch_evidence),
            "inferredZeros": 0,
            "inferenceEligible": False,
            "httpStatus": 200,
            "divergences": len(divergences),
            "validated": False,
            "startDate": str(last_payload.get("startDate") or ""),
            "endDate": str(last_payload.get("endDate") or ""),
            "lastUpdatedDate": str(last_payload.get("lastUpdatedDate") or ""),
        },
        outcome="success",
        suffix=f"{day}-aggregate",
        database=database,
    )
    return {
        "stopped": "completed",
        "calls": len(batches),
        "marketplace": market,
        "day": day,
        "status": day_status,
        "validated": False,
        "covered": covered,
        "requested": len(chosen),
        "returned": len(returned_ids),
        "absent": len(chosen) - len(returned_ids),
        "observedZeros": observed_zeros,
        "preservedObserved": preserved,
        "freshDivergences": len(divergences),
        "divergenceKinds": kinds,
        "divergenceExamples": divergences[:12],
        "population": len(chosen),
        "firstId": chosen[0],
        "lastId": chosen[-1],
        "startDate": str(last_payload.get("startDate") or ""),
        "endDate": str(last_payload.get("endDate") or ""),
        "lastUpdatedDate": str(last_payload.get("lastUpdatedDate") or ""),
        "totals": _traffic_totals(shop_id, day, database, chosen),
        "dayStatusUpdated": refresh_day_status,
    }


def collected_traffic_days(
    shop_id: int,
    marketplace_id: str,
    database: str | Path = DATABASE,
) -> set[str]:
    """Days already stored as a reading. They are not fetched again."""

    initialize_performance_collection(database)
    with connect_database(database) as conn:
        rows = conn.execute(
            """
            SELECT day FROM ebayListingTrafficDays
            WHERE shopId=? AND marketplaceId=? AND status IN ('pilot', 'validated', 'bounded', 'unconfirmed')
            """,
            (int(shop_id), str(marketplace_id)),
        ).fetchall()
    return {str(row[0]) for row in rows}


def traffic_day_status(
    shop_id: int,
    marketplace_id: str,
    day: str,
    database: str | Path = DATABASE,
) -> str:
    initialize_performance_collection(database)
    with connect_database(database) as conn:
        row = conn.execute(
            """
            SELECT status FROM ebayListingTrafficDays
            WHERE shopId=? AND marketplaceId=? AND day=?
            """,
            (int(shop_id), str(marketplace_id), day),
        ).fetchone()
    return "" if row is None else str(row[0])


def plan_daily_traffic(
    shop_id: int,
    marketplace_id: str,
    now: datetime,
    *,
    quota,
    reserve: int,
    database: str | Path = DATABASE,
) -> dict:
    """Decide one daily traffic run. An unauthorized marketplace makes no call.

    The reserve is a shared pool for the day's daily runs. The current run may
    consume its own call cost from that pool; the returned ``reserveAfter`` is
    passed to the next marketplace. A short quota defers the call. HTTP 200 is
    not enough later: the report still has to be final.
    """

    from projects.seller_workspace.services.ebay.ebay_api_quota import evaluate_backfill

    market = str(marketplace_id or "").strip()
    if not traffic_daily_authorized(market):
        return {
            "action": "skip", "reason": "daily traffic is not authorized",
            "calls": 0, "day": "", "marketplace": market,
        }
    due = due_daily_traffic_day(market, now, collected_traffic_days(shop_id, market, database))
    if due is None:
        return {
            "action": "skip", "reason": "no daily traffic day is due",
            "calls": 0, "day": "", "marketplace": market,
        }
    listing_ids = [ebay for ebay, listed in active_listing_ids(shop_id, database) if listed == market]
    calls = 0 if not listing_ids else (len(listing_ids) + TRAFFIC_BATCH - 1) // TRAFFIC_BATCH
    if calls == 0:
        return {
            "action": "skip", "reason": "no active listings",
            "calls": 0, "day": due.isoformat(), "marketplace": market,
        }
    reserve_after = max(0, int(reserve) - calls)
    decision = evaluate_backfill(quota, calls, reserve=reserve_after)
    return {
        **decision,
        "calls": calls,
        "reserveAfter": reserve_after,
        "day": due.isoformat(),
        "marketplace": market,
        "dateRange": traffic_date_range(market, due.isoformat()),
        "metrics": list(TRAFFIC_METRICS),
    }


def _mark_traffic_day(
    shop_id: int,
    marketplace_id: str,
    day: str,
    payload: dict,
    *,
    updated: int,
    database: str | Path,
    status: str = "validated",
) -> None:
    zone_name = marketplace_time_zone(marketplace_id) or ""
    start, end = local_day_bounds(date.fromisoformat(day), zone_name)
    initialize_performance_collection(database)
    with connect_database(database) as conn:
        current = conn.execute(
            """
            SELECT status FROM ebayListingTrafficDays
            WHERE shopId=? AND marketplaceId=? AND day=?
            """,
            (int(shop_id), str(marketplace_id), day),
        ).fetchone()
        if current is not None and str(current[0]) in {"pilot", "validated", "bounded"}:
            return
        conn.execute(
            """
            INSERT INTO ebayListingTrafficDays (
                shopId, marketplaceId, day, timeZone, periodStart, periodEnd,
                reportStart, reportEnd, lastUpdated, status, updated
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(shopId, marketplaceId, day) DO UPDATE SET
                timeZone=excluded.timeZone,
                periodStart=excluded.periodStart,
                periodEnd=excluded.periodEnd,
                reportStart=excluded.reportStart,
                reportEnd=excluded.reportEnd,
                lastUpdated=excluded.lastUpdated,
                status=excluded.status,
                updated=excluded.updated
            """,
            (
                int(shop_id),
                str(marketplace_id),
                day,
                zone_name,
                start.isoformat(),
                end.isoformat(),
                str(payload.get("startDate") or ""),
                str(payload.get("endDate") or ""),
                str(payload.get("lastUpdatedDate") or ""),
                status,
                int(updated),
            ),
        )


def collect_shop_day(
    shop_id: int,
    day: str,
    client,
    marketplace_id: str,
    *,
    updated: int,
    database: str | Path = DATABASE,
    include_traffic: bool = True,
    include_orders: bool = True,
    collected_at: datetime | None = None,
    only_marketplace: str = "",
    force_traffic_refresh: bool = False,
) -> dict:
    """Read one day of traffic and orders for the shop's active listings.

    Each call uses the marketplace stored on the listings. The shop account
    marketplace is not consulted. A listing absent from a final, structurally
    complete report is stored as an inferred zero only when its existence is
    proven for that day. A completed order read stores zero sales for the
    others.
    """

    result = {
        "traffic": 0, "sales": 0, "errors": [], "trafficCalls": 0,
        "trafficHeld": False, "trafficOmitted": not include_traffic, "trafficDays": [],
    }
    listings = active_listing_ids(shop_id, database)
    listing_ids = [ebay_id for ebay_id, _marketplace in listings]
    with connect_database(database) as conn:
        zero_eligible_ids = {
            str(item["ebayId"])
            for item in _listings_eligible_on_day(conn, int(shop_id), day)
            if item.get("existenceState") == ONLINE_PROVEN
            and not item.get("restrictedOnDay")
        }
    grouped = {} if not include_traffic else _traffic_groups(listings)
    if only_marketplace:
        grouped = {key: value for key, value in grouped.items() if key == only_marketplace}
    moment = collected_at or datetime.now(timezone.utc)
    requested = date.fromisoformat(day)
    rate_limited = False
    for market, market_ids in grouped.items():
        if not market_ids:
            continue
        if not civil_day_is_complete(market, requested, moment):
            result["trafficDays"].append({"marketplace": market, "day": day, "status": "in_progress"})
            continue
        existing = traffic_day_status(shop_id, market, day, database)
        if not force_traffic_refresh and existing in {"pilot", "validated", "bounded", "unconfirmed"}:
            result["trafficDays"].append({"marketplace": market, "day": day, "status": existing})
            continue
        batches = [market_ids[start : start + TRAFFIC_BATCH] for start in range(0, len(market_ids), TRAFFIC_BATCH)]
        market_reported: dict[str, dict] = {}
        market_failed: set[str] = set()
        batch_evidence = []
        inferable_absent_ids: set[str] = set()
        final_payload = None
        open_report = False
        for batch in batches:
            try:
                payload = fetch_traffic_report(client, market, day, batch or None)
            except Exception as exc:
                result["trafficCalls"] += 1
                result["errors"].append(f"traffic {market}: {exc}")
                market_failed.update(batch)
                if _is_rate_limit_error(str(exc)) or getattr(exc, "status_code", None) == 429:
                    result["rateLimited"] = True
                    retry_after = getattr(exc, "retry_after_seconds", None)
                    if retry_after is not None:
                        result["retryAfter"] = int(retry_after)
                    rate_limited = True
                    break
                continue
            result["trafficCalls"] += 1
            evidence = traffic_report_batch_evidence(payload, market, day, batch)
            if not evidence["accepted"]:
                open_report = True
                _mark_traffic_day(
                    shop_id, market, day, payload, status="partial", updated=updated, database=database,
                )
                schedule_daily_traffic_retry(
                    shop_id, market, day, updated=updated, database=database,
                )
                record_traffic_audit(
                    shop_id,
                    market,
                    day,
                    "report_open" if evidence["reason"] == "report_open" else "marketplace",
                    title=f"Rapport Traffic {market} non exploitable",
                    details={
                        "status": "partial",
                        "reason": evidence["reason"],
                        "requested": evidence["requested"],
                        "returned": evidence["returned"],
                        "absent": len(evidence["absent"]),
                        "unexpected": len(evidence["unexpected"]),
                        "duplicates": len(evidence["duplicates"]),
                        "missingMetrics": evidence["missingMetrics"],
                        "startDate": str(payload.get("startDate") or ""),
                        "endDate": str(payload.get("endDate") or ""),
                        "lastUpdatedDate": str(payload.get("lastUpdatedDate") or ""),
                    },
                    database=database,
                )
                result["trafficDays"].append({
                    "marketplace": market,
                    "day": day,
                    "status": evidence["reason"],
                    "requested": evidence["requested"],
                    "returned": evidence["returned"],
                    "startDate": str(payload.get("startDate") or ""),
                    "endDate": str(payload.get("endDate") or ""),
                    "lastUpdatedDate": str(payload.get("lastUpdatedDate") or ""),
                })
                break
            final_payload = payload
            batch_evidence.append({key: value for key, value in evidence.items() if key != "rows"})
            if evidence["inferenceEligible"]:
                inferable_absent_ids.update(str(item_id) for item_id in evidence["absent"])
            for row in evidence["rows"]:
                market_reported[row["ebay_id"]] = row
        if rate_limited or open_report or market_failed:
            continue
        rows = []
        for ebay_id, row in market_reported.items():
            for metric in TRAFFIC_METRICS.values():
                quality, value = row[metric]
                rows.append((int(shop_id), ebay_id, day, metric, value, quality, "ebay_analytics", int(updated)))
        for ebay_id in market_ids:
            if ebay_id in market_reported:
                continue
            for metric in TRAFFIC_METRICS.values():
                decision = qualify_traffic_metric(
                    metric,
                    value=None,
                    stored_quality=MISSING,
                    listing_present_in_report=False,
                    civil_day_complete=True,
                    report_final=True,
                    all_batches_succeeded=True,
                    omission_semantics_proven=ebay_id in inferable_absent_ids,
                    existence_state=(
                        ONLINE_PROVEN if ebay_id in zero_eligible_ids else EXISTENCE_UNPROVEN
                    ),
                )
                inferred = decision["quality"] == TRAFFIC_INFERRED_ZERO
                rows.append((
                    int(shop_id), ebay_id, day, metric,
                    decision["value"] if inferred else None,
                    decision["quality"] if inferred else MISSING,
                    "ebay_analytics", int(updated),
                ))
        _store_new_traffic_rows(rows, database)
        _mark_traffic_day(shop_id, market, day, final_payload or {}, updated=updated, database=database)
        absent_count = len(set(market_ids) - set(market_reported))
        inferred_zero_count = len(inferable_absent_ids & zero_eligible_ids) * len(TRAFFIC_METRICS)
        incomplete_batches = sum(
            bool(
                item["missingMetrics"]
                or item["partialFields"]
                or (item["absent"] and not item["inferenceEligible"])
            )
            for item in batch_evidence
        )
        unknown_cells = max(
            0,
            sum(int(item["unknownCells"]) for item in batch_evidence) - inferred_zero_count,
        )
        result["traffic"] += len(market_ids)
        result["trafficDays"].append({
            "marketplace": market,
            "day": day,
            "status": "validated",
            "requested": len(set(market_ids)),
            "returned": len(market_reported),
            "absent": absent_count,
            "batches": len(batch_evidence),
            "incompleteBatches": incomplete_batches,
            "unknownCells": unknown_cells,
            "inferredZeros": inferred_zero_count,
            "inferenceEligible": all(item["inferenceEligible"] for item in batch_evidence),
        })
        record_traffic_audit(
            shop_id, market, day, "collected",
            title=f"Collecte Traffic {market} enregistrée",
            details={
                "status": "validated",
                "requested": len(set(market_ids)),
                "returned": len(market_reported),
                "absent": absent_count,
                "batches": len(batch_evidence),
                "incompleteBatches": incomplete_batches,
                "unknownCells": unknown_cells,
                "inferredZeros": inferred_zero_count,
                "inferenceEligible": all(item["inferenceEligible"] for item in batch_evidence),
                "inferenceReason": (
                    "validated_complete_report_omission"
                    if inferred_zero_count else "no_qualified_omission"
                ),
            },
            outcome="success",
            database=database,
        )
        if only_marketplace:
            for kind in ("missed", "quota", "report_open"):
                close_traffic_audit(shop_id, market, day, kind, database=database)
            close_traffic_audit(shop_id, market, "", "marketplace", database=database)
    if include_orders:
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


FRANCE_BOUNDED_BACKFILL_DAYS = (
    "2026-10-09",
    "2026-10-08",
    "2026-10-07",
    "2026-10-06",
    "2026-10-05",
)
BOUNDED_BACKFILL_CALL_BUDGET = 10
NEXT_FRANCE_BACKFILL_DAYS = (
    "2026-10-04",
    "2026-10-03",
    "2026-10-02",
    "2026-10-01",
)
NEXT_FRANCE_BACKFILL_CALL_BUDGET = 8
SEPTEMBER_FRANCE_BACKFILL_DAYS = (
    "2026-09-30",
    "2026-09-29",
    "2026-09-28",
    "2026-09-27",
)
SEPTEMBER_FRANCE_BACKFILL_CALL_BUDGET = 8
RESTART_FRANCE_LOT1_DAYS = (
    "2026-09-26",
    "2026-09-25",
    "2026-09-24",
    "2026-09-23",
    "2026-09-22",
    "2026-09-21",
    "2026-09-20",
    "2026-09-19",
    "2026-09-18",
    "2026-09-17",
    "2026-09-16",
    "2026-09-15",
)
RESTART_FRANCE_LOT1_CALL_BUDGET = 24
RESTART_FRANCE_LOT2_DAYS = (
    "2026-09-14",
    "2026-09-13",
    "2026-09-12",
    "2026-09-11",
    "2026-09-10",
    "2026-09-09",
    "2026-09-08",
    "2026-09-07",
    "2026-09-06",
    "2026-09-05",
    "2026-09-04",
    "2026-09-03",
)
RESTART_FRANCE_LOT2_CALL_BUDGET = 24
RESTART_FRANCE_LOT3_DAYS = (
    "2026-09-02",
    "2026-09-01",
    "2026-08-31",
    "2026-08-30",
)
RESTART_FRANCE_LOT3_CALL_BUDGET = 8
_OTHER_TRAFFIC_MARKETS = ("EBAY_DE", "EBAY_US", "EBAY_GB")
_FRANCE_CLOSURE_REASON = (
    "EBAY_FR traffic day is validated. The original error is kept. "
    "EBAY_DE, EBAY_US and EBAY_GB are not closed by this reconciliation."
)


def describe_next_france_backfill(shop_id: int, *, database: str | Path = DATABASE) -> dict:
    """Describe the October 4–1 France lot. This function does not call eBay."""

    return describe_bounded_france_lot(
        shop_id,
        NEXT_FRANCE_BACKFILL_DAYS,
        NEXT_FRANCE_BACKFILL_CALL_BUDGET,
        database=database,
    )


def describe_september_france_backfill(shop_id: int, *, database: str | Path = DATABASE) -> dict:
    """Describe the September 30–27 France lot. This function does not call eBay."""

    return describe_bounded_france_lot(
        shop_id,
        SEPTEMBER_FRANCE_BACKFILL_DAYS,
        SEPTEMBER_FRANCE_BACKFILL_CALL_BUDGET,
        database=database,
    )


def describe_bounded_france_lot(
    shop_id: int,
    days: tuple[str, ...],
    max_calls: int,
    *,
    database: str | Path = DATABASE,
) -> dict:
    """Describe one explicit France lot. This function does not call eBay."""

    from zoneinfo import ZoneInfo

    from projects.seller_workspace.services.ebay.ebay_api_quota import DAILY_ANALYTICS_CALL_RESERVE

    market = "EBAY_FR"
    requested = tuple(days)
    listing_ids = [ebay for ebay, listed in active_listing_ids(shop_id, database) if listed == market]
    day_calls = 0 if not listing_ids else (len(listing_ids) + TRAFFIC_BATCH - 1) // TRAFFIC_BATCH
    calls = day_calls * len(requested)
    reserve = DAILY_ANALYTICS_CALL_RESERVE + day_calls
    zone = ZoneInfo(marketplace_time_zone(market) or "Europe/Paris")
    stamps = _listing_creation_stamps(shop_id, listing_ids, database)
    ended = _ended_listing_count(shop_id, market, database)
    created_after = []
    for day in requested:
        civil = date.fromisoformat(day)
        next_midnight = datetime(civil.year, civil.month, civil.day, tzinfo=zone) + timedelta(days=1)
        cut = int(next_midnight.timestamp())
        created_after.append({
            "day": day,
            "activeListingsCreatedOnOrAfterNextMidnight": sum(1 for stamp in stamps.values() if stamp >= cut),
        })
    return {
        "marketplace": market,
        "days": list(requested),
        "order": "descending",
        "maxDays": len(requested),
        "activeListings": len(listing_ids),
        "endedListingsExcluded": ended,
        "batchSize": TRAFFIC_BATCH,
        "callsPerDay": day_calls,
        "calls": calls,
        "maxCalls": int(max_calls),
        "withinBudget": 0 < calls <= int(max_calls),
        "reserve": reserve,
        "reserveRule": "20 plus the next France daily call cost",
        "launched": False,
        "otherMarketplaces": [],
        "coverage": (
            "Currently active EBAY_FR listings only. Ended listings are not requested. "
            "There is no exhaustive historical inventory. "
            "The creation stamp is the local listing or discovery row, not the eBay start time."
        ),
        "createdOnOrAfterNextMidnight": created_after,
    }


def _ended_listing_count(shop_id: int, marketplace_id: str, database: str | Path) -> int:
    with connect_database(database) as conn:
        try:
            row = conn.execute(
                """
                SELECT COUNT(*) FROM ebayDiscoveredListings
                WHERE shopId=? AND marketplaceId=? AND remoteState!='active'
                """,
                (int(shop_id), marketplace_id),
            ).fetchone()
        except sqlite3.OperationalError:
            return 0
    return 0 if row is None else int(row[0])


def _listing_creation_stamps(shop_id: int, ebay_ids: list[str], database: str | Path) -> dict[str, int]:
    """Prefer the listing row creation time, then the discovery row.

    Neither stamp is the eBay listing start time.
    """

    if not ebay_ids:
        return {}
    stamps: dict[str, int] = {}
    placeholders = ",".join("?" * len(ebay_ids))
    with connect_database(database) as conn:
        try:
            rows = conn.execute(
                f"""
                SELECT ebayId, created FROM ebayDiscoveredListings
                WHERE shopId=? AND ebayId IN ({placeholders})
                """,
                (int(shop_id), *ebay_ids),
            ).fetchall()
        except sqlite3.OperationalError:
            rows = []
        for ebay_id, created in rows:
            if created is not None:
                stamps[str(ebay_id)] = int(created)
        try:
            listed = conn.execute(
                f"""
                SELECT CAST(ebayId AS TEXT), created FROM listings
                WHERE shopId=? AND CAST(ebayId AS TEXT) IN ({placeholders})
                """,
                (int(shop_id), *ebay_ids),
            ).fetchall()
        except sqlite3.OperationalError:
            listed = []
        for ebay_id, created in listed:
            if created is not None:
                stamps[str(ebay_id)] = int(created)
    return stamps


def select_france_restart_lot1_listings(shop_id: int, database: str | Path = DATABASE) -> dict:
    """Choose FR listings that could have been online from 15 to 26 September."""

    from zoneinfo import ZoneInfo

    paris = ZoneInfo("Europe/Paris")
    return _select_france_restart_listings(
        shop_id,
        datetime(2026, 9, 15, tzinfo=paris),
        datetime(2026, 9, 26, 23, 59, 59, tzinfo=paris),
        "15 to 26 September 2026",
        database,
    )


def select_france_restart_lot2_listings(shop_id: int, database: str | Path = DATABASE) -> dict:
    """Choose FR listings that could have been online from 3 to 14 September."""

    from zoneinfo import ZoneInfo

    paris = ZoneInfo("Europe/Paris")
    return _select_france_restart_listings(
        shop_id,
        datetime(2026, 9, 3, tzinfo=paris),
        datetime(2026, 9, 14, 23, 59, 59, tzinfo=paris),
        "3 to 14 September 2026",
        database,
    )


def select_france_restart_lot3_listings(shop_id: int, database: str | Path = DATABASE) -> dict:
    """Choose FR listings that could have been online from 30 August to 2 September."""

    from zoneinfo import ZoneInfo

    paris = ZoneInfo("Europe/Paris")
    return _select_france_restart_listings(
        shop_id,
        datetime(2026, 8, 30, tzinfo=paris),
        datetime(2026, 9, 2, 23, 59, 59, tzinfo=paris),
        "30 August to 2 September 2026",
        database,
    )


def _select_france_restart_listings(
    shop_id: int,
    window_start: datetime,
    window_end: datetime,
    label: str,
    database: str | Path,
) -> dict:
    """Choose known FR listings that could have been online in one window.

    A local discovery timestamp does not exclude a listing and is not an eBay
    publication date. A later publish response, or an eBay start time, can.
    Another site is excluded only when GetItem stored that site.
    """

    from zoneinfo import ZoneInfo

    paris = ZoneInfo("Europe/Paris")
    rows: dict[str, dict] = {}
    starts: dict[str, tuple] = {}
    with connect_database(database) as conn:
        for ebay_id, state, created in _optional_rows(
            conn,
            """
            SELECT ebayId, remoteState, created FROM ebayDiscoveredListings
            WHERE shopId=? AND marketplaceId='EBAY_FR'
            """,
            (int(shop_id),),
        ):
            rows[str(ebay_id)] = {"state": str(state or ""), "discovered": int(created or 0)}
        for ebay_id, published_at in _optional_rows(
            conn,
            """
            SELECT listingId, publishedAt FROM ebayPendingReviewOffers
            WHERE marketplaceId='EBAY_FR' AND listingId!=''
            """,
            (),
        ):
            rows.setdefault(str(ebay_id), {"state": "not_in_discovered", "discovered": 0})
            rows[str(ebay_id)]["publishedAt"] = int(published_at or 0)
        for ebay_id, created in _optional_rows(
            conn,
            """
            SELECT json_extract(detailsJson, '$.listingId'), MIN(created)
            FROM ebayActivityEvents
            WHERE marketplaceId='EBAY_FR'
              AND action IN ('published_live', 'published_out_of_stock')
              AND json_extract(detailsJson, '$.listingId') IS NOT NULL
            GROUP BY 1
            """,
            (),
        ):
            if not ebay_id:
                continue
            row = rows.setdefault(str(ebay_id), {"state": "activity_only", "discovered": 0})
            row["publish"] = int(created or 0)
        known = list(rows)
        if known:
            placeholders = ",".join("?" * len(known))
            for ebay_id, created in _optional_rows(
                conn,
                f"""
                SELECT subjectId, MIN(created) FROM ebayActivityEvents
                WHERE action='listing_ended_by_seller' AND subjectId IN ({placeholders})
                GROUP BY subjectId
                """,
                tuple(known),
            ):
                if ebay_id in rows and created:
                    rows[str(ebay_id)]["endedAt"] = int(created)
        for ebay_id, start_time, site, status, marketplace_id in _optional_rows(
            conn,
            """
            SELECT ebayId, startTime, site, listingStatus, marketplaceId
            FROM ebayListingStartTimes WHERE shopId=?
            """,
            (int(shop_id),),
        ):
            starts[str(ebay_id)] = (str(start_time or ""), str(site or ""), str(status or ""), str(marketplace_id or ""))
    included: dict[str, list[str]] = {
        "olderStillActive": [],
        "publishedDuringRestart": [],
        "endedOrWithdrawnDuringWindow": [],
    }
    excluded = {
        "otherSite": [],
        "completedBeforeWindow": [],
        "endedBeforeWindow": [],
        "publishedAfterWindow": [],
    }
    restart = datetime(2026, 8, 30, tzinfo=paris)
    for ebay_id, row in rows.items():
        start = starts.get(ebay_id)
        if start and (start[1] not in {"", "France"} or start[3] == "EBAY_MOTORS"):
            excluded["otherSite"].append(ebay_id)
            continue
        exist = None
        exist_source = ""
        if start and start[0]:
            exist = datetime.fromisoformat(start[0].replace("Z", "+00:00"))
            exist_source = "ebay"
        elif row.get("publish"):
            exist = datetime.fromtimestamp(int(row["publish"]), timezone.utc)
            exist_source = "publish"
        elif row.get("publishedAt"):
            exist = datetime.fromtimestamp(int(row["publishedAt"]), timezone.utc)
            exist_source = "offer"
        elif row.get("discovered"):
            exist = datetime.fromtimestamp(int(row["discovered"]), timezone.utc)
            exist_source = "discovered"
        ended = datetime.fromtimestamp(int(row["endedAt"]), timezone.utc) if row.get("endedAt") else None
        if exist is not None and exist > window_end and exist_source != "discovered":
            excluded["publishedAfterWindow"].append(ebay_id)
            continue
        if ended is not None and ended < window_start and (exist is None or exist < window_start):
            excluded["endedBeforeWindow"].append(ebay_id)
            continue
        if (
            start and start[2] == "Completed" and exist is not None and exist < window_start
            and not row.get("endedAt") and row.get("state") == "ended"
        ):
            excluded["completedBeforeWindow"].append(ebay_id)
            continue
        if exist is not None and exist < restart and row.get("state") == "active":
            included["olderStillActive"].append(ebay_id)
        elif row.get("state") == "ended" or row.get("endedAt"):
            included["endedOrWithdrawnDuringWindow"].append(ebay_id)
        else:
            included["publishedDuringRestart"].append(ebay_id)
    listing_ids = sorted(ebay_id for group in included.values() for ebay_id in group)
    return {
        "listingIds": listing_ids,
        "knownIds": len(rows),
        "included": {key: len(value) for key, value in included.items()},
        "excluded": {key: len(value) for key, value in excluded.items()},
        "coverage": (
            f"Known EBAY_FR discovery, offer and publish rows that could have been online "
            f"from {label}. A local discovery date does not exclude a listing. "
            f"Another site is excluded only from a stored eBay site. "
            f"The 2024 trading item IDs absent from this FR history are not included."
        ),
    }


def _optional_rows(conn, sql: str, params: tuple) -> list:
    try:
        return list(conn.execute(sql, params).fetchall())
    except sqlite3.OperationalError:
        return []


def collect_bounded_france_traffic(
    shop_id: int,
    client,
    *,
    updated: int,
    database: str | Path = DATABASE,
    days: tuple[str, ...] = FRANCE_BOUNDED_BACKFILL_DAYS,
    max_calls: int = BOUNDED_BACKFILL_CALL_BUDGET,
    quota_reader=None,
) -> dict:
    """Collect five finished France days without opening backfill.

    The pending historical queue is not read. Germany, the United States and
    Great Britain are refused before any request. An observed metric row keeps
    its value, quality, source and timestamp. A missing row may be filled.
    """

    from projects.seller_workspace.services.ebay.ebay_api_quota import (
        DAILY_ANALYTICS_CALL_RESERVE,
        TrafficQuota,
        evaluate_backfill,
    )

    market = "EBAY_FR"
    requested_days = tuple(days)
    allowed = {
        FRANCE_BOUNDED_BACKFILL_DAYS: BOUNDED_BACKFILL_CALL_BUDGET,
        NEXT_FRANCE_BACKFILL_DAYS: NEXT_FRANCE_BACKFILL_CALL_BUDGET,
        SEPTEMBER_FRANCE_BACKFILL_DAYS: SEPTEMBER_FRANCE_BACKFILL_CALL_BUDGET,
        RESTART_FRANCE_LOT1_DAYS: RESTART_FRANCE_LOT1_CALL_BUDGET,
        RESTART_FRANCE_LOT2_DAYS: RESTART_FRANCE_LOT2_CALL_BUDGET,
        RESTART_FRANCE_LOT3_DAYS: RESTART_FRANCE_LOT3_CALL_BUDGET,
    }
    if allowed.get(requested_days) != int(max_calls):
        return {
            "marketplace": market,
            "stopped": "refused",
            "reason": "the bounded France backfill only accepts one of its two explicit lots",
            "calls": 0,
            "days": [],
        }
    if TRAFFIC_BACKFILL_AUTHORIZED or (
        TRAFFIC_DAILY_AUTHORIZED - frozenset({"EBAY_FR", "EBAY_DE", "EBAY_GB"})
    ):
        return {
            "marketplace": market,
            "stopped": "refused",
            "reason": "authorization flags are not the bounded France backfill",
            "calls": 0,
            "days": [],
        }
    selection = None
    if requested_days == RESTART_FRANCE_LOT1_DAYS:
        selection = select_france_restart_lot1_listings(shop_id, database)
        listing_ids = list(selection["listingIds"])
    elif requested_days == RESTART_FRANCE_LOT2_DAYS:
        selection = select_france_restart_lot2_listings(shop_id, database)
        listing_ids = list(selection["listingIds"])
    elif requested_days == RESTART_FRANCE_LOT3_DAYS:
        selection = select_france_restart_lot3_listings(shop_id, database)
        listing_ids = list(selection["listingIds"])
    else:
        listing_ids = [ebay for ebay, listed in active_listing_ids(shop_id, database) if listed == market]
    active_count = sum(1 for _ebay, listed in active_listing_ids(shop_id, database) if listed == market)
    active_daily = 0 if active_count == 0 else (active_count + TRAFFIC_BATCH - 1) // TRAFFIC_BATCH
    day_calls = 0 if not listing_ids else (len(listing_ids) + TRAFFIC_BATCH - 1) // TRAFFIC_BATCH
    reserve = DAILY_ANALYTICS_CALL_RESERVE + max(day_calls, active_daily)
    outcome = {
        "marketplace": market,
        "stopped": "completed",
        "reason": "",
        "calls": 0,
        "reserve": reserve,
        "dailyCalls": day_calls,
        "requestedListings": len(listing_ids),
        "coverage": "current active listings only" if selection is None else selection["coverage"],
        "days": [],
    }
    if selection is not None:
        outcome["selection"] = {
            "knownIds": selection["knownIds"],
            "included": selection["included"],
            "excluded": selection["excluded"],
        }
    if day_calls == 0 or day_calls * len(requested_days) > int(max_calls):
        outcome["stopped"] = "budget"
        outcome["reason"] = "the active France listings do not fit the call budget"
        return outcome
    read_quota = quota_reader
    if read_quota is None:
        from projects.seller_workspace.services.ebay.ebay_api_quota import read_traffic_quota

        read_quota = read_traffic_quota
    for day in requested_days:
        if outcome["calls"] + day_calls > max_calls:
            outcome["stopped"] = "budget"
            outcome["reason"] = "the next day would pass the ten-call budget"
            break
        existing = traffic_day_status(shop_id, market, day, database)
        if existing in {"pilot", "validated", "bounded"}:
            outcome["days"].append({
                "day": day, "status": existing, "calls": 0,
                "requested": len(listing_ids), "returned": 0, "absent": 0,
            })
            continue
        try:
            quota = read_quota()
        except Exception as exc:
            quota = TrafficQuota(state="UNKNOWN", reason=str(exc)[:200])
        decision = evaluate_backfill(quota, day_calls, reserve=reserve)
        remaining = None if quota.primary is None else quota.primary.remaining
        if decision["action"] != "allow":
            outcome["stopped"] = "quota"
            outcome["reason"] = str(decision.get("reason") or "")
            outcome["days"].append({
                "day": day, "status": "not_called", "calls": 0, "remaining": remaining,
                "reason": outcome["reason"],
            })
            break
        stored = _collect_one_bounded_france_day(
            shop_id, day, client, listing_ids, updated=updated, database=database,
        )
        outcome["calls"] += int(stored["calls"])
        stored["remainingBefore"] = remaining
        try:
            after_quota = read_quota()
            stored["remaining"] = None if after_quota.primary is None else after_quota.primary.remaining
        except Exception:
            stored["remaining"] = remaining
        outcome["days"].append(stored)
        if stored["status"] in {"rate_limited", "range_mismatch", "report_open", "error"}:
            outcome["stopped"] = stored["status"]
            outcome["reason"] = stored.get("reason") or stored["status"]
            break
    return outcome


def _collect_one_bounded_france_day(
    shop_id: int,
    day: str,
    client,
    listing_ids: list[str],
    *,
    updated: int,
    database: str | Path,
) -> dict:
    market = "EBAY_FR"
    batches = [listing_ids[start : start + TRAFFIC_BATCH] for start in range(0, len(listing_ids), TRAFFIC_BATCH)]
    reported: dict[str, dict] = {}
    final_payload = None
    calls = 0
    for batch in batches:
        try:
            payload = fetch_traffic_report(client, market, day, batch)
        except Exception as exc:
            calls += 1
            if _is_rate_limit_error(str(exc)) or getattr(exc, "status_code", None) == 429:
                return {
                    "day": day, "status": "rate_limited", "calls": calls, "reason": "HTTP 429",
                    "requested": len(listing_ids), "returned": 0, "absent": 0,
                }
            return {
                "day": day, "status": "error", "calls": calls, "reason": str(exc)[:200],
                "requested": len(listing_ids), "returned": 0, "absent": 0,
            }
        calls += 1
        evidence = traffic_report_batch_evidence(payload, market, day, batch)
        if not evidence["accepted"] and evidence["reason"] == "range_mismatch":
            return {
                "day": day, "status": "range_mismatch", "calls": calls,
                "reason": "the returned window is not the Paris day",
                "requested": len(listing_ids), "returned": 0, "absent": 0,
                "startDate": str(payload.get("startDate") or ""),
                "endDate": str(payload.get("endDate") or ""),
            }
        if not evidence["accepted"] and evidence["reason"] == "report_open":
            _mark_traffic_day(
                shop_id, market, day, payload, status="partial", updated=updated, database=database,
            )
            return {
                "day": day, "status": "report_open", "calls": calls, "reason": "report not final",
                "requested": len(listing_ids), "returned": 0, "absent": 0,
                "startDate": str(payload.get("startDate") or ""),
                "endDate": str(payload.get("endDate") or ""),
                "lastUpdatedDate": str(payload.get("lastUpdatedDate") or ""),
            }
        if not evidence["accepted"]:
            return {
                "day": day,
                "status": "error",
                "calls": calls,
                "reason": evidence["reason"],
                "requested": len(listing_ids),
                "returned": evidence["returned"],
                "absent": len(evidence["absent"]),
                "unexpected": len(evidence["unexpected"]),
                "duplicates": len(evidence["duplicates"]),
            }
        final_payload = payload
        for row in evidence["rows"]:
            reported[row["ebay_id"]] = row
    rows = []
    for ebay_id, row in reported.items():
        if ebay_id not in listing_ids:
            continue
        for metric in TRAFFIC_METRICS.values():
            quality, value = row[metric]
            rows.append((int(shop_id), ebay_id, day, metric, value, quality, "ebay_analytics", int(updated)))
    returned_ids = [ebay_id for ebay_id in listing_ids if ebay_id in reported]
    absent = [ebay_id for ebay_id in listing_ids if ebay_id not in reported]
    for ebay_id in absent:
        for metric in TRAFFIC_METRICS.values():
            rows.append((int(shop_id), ebay_id, day, metric, None, MISSING, "ebay_analytics", int(updated)))
    preserved = _store_new_traffic_rows(rows, database)
    status = "bounded" if preserved else "validated"
    _mark_traffic_day(
        shop_id, market, day, final_payload or {}, status=status, updated=updated, database=database,
    )
    totals = _traffic_totals(shop_id, day, database, listing_ids)
    return {
        "day": day,
        "status": status,
        "calls": calls,
        "requested": len(listing_ids),
        "returned": len(returned_ids),
        "absent": len(absent),
        "preservedObserved": preserved,
        "coverage": f"{len(returned_ids)}/{len(listing_ids)}",
        "inferenceEligible": False,
        "inferenceReason": "ebay_listing_omission_semantics_unverified",
        "totals": totals,
        "startDate": str((final_payload or {}).get("startDate") or ""),
        "endDate": str((final_payload or {}).get("endDate") or ""),
        "lastUpdatedDate": str((final_payload or {}).get("lastUpdatedDate") or ""),
    }


def _store_new_traffic_rows(rows: list[tuple], database: str | Path) -> int:
    """Write traffic rows. An existing observed value is left untouched."""

    if not rows:
        return 0
    initialize_performance_collection(database)
    preserved = 0
    with connect_database(database) as conn:
        for shop_id, ebay_id, day, metric, value, quality, source, updated in rows:
            current = conn.execute(
                """
                SELECT value, quality, source, updated
                FROM ebayListingDailyMetricsVertical
                WHERE shopId=? AND ebayId=? AND day=? AND metric=?
                """,
                (shop_id, ebay_id, day, metric),
            ).fetchone()
            if current is not None and str(current[1]) == OBSERVED:
                preserved += 1
                continue
            upsert_daily_metric(
                conn, shop_id, ebay_id, day, metric, value, quality, source,
                updated, protect_observed=True,
            )
    return preserved


def _traffic_totals(
    shop_id: int,
    day: str,
    database: str | Path,
    ebay_ids: list[str] | None = None,
) -> dict:
    totals = {}
    limited = ""
    limited_params: tuple = ()
    if ebay_ids is not None:
        limited = f" AND ebayId IN ({','.join('?' * len(ebay_ids))})"
        limited_params = tuple(ebay_ids)
    with connect_database(database) as conn:
        for metric in TRAFFIC_METRICS.values():
            observed = conn.execute(
                f"""
                SELECT COUNT(*), COALESCE(SUM(CAST(value AS INTEGER)), 0)
                FROM ebayListingDailyMetricsVertical
                WHERE shopId=? AND day=? AND metric=? AND quality='observed' AND value IS NOT NULL
                {limited}
                """,
                (int(shop_id), day, metric, *limited_params),
            ).fetchone()
            missing = conn.execute(
                f"""
                SELECT COUNT(*) FROM ebayListingDailyMetricsVertical
                WHERE shopId=? AND day=? AND metric=? AND quality='missing'
                {limited}
                """,
                (int(shop_id), day, metric, *limited_params),
            ).fetchone()
            totals[metric] = {
                "observed": int(observed[0]),
                "sum": int(observed[1]),
                "missing": int(missing[0]),
            }
    return totals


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

    Only the marketplaces authorized for the daily reading are requested:
    EBAY_FR, EBAY_DE and EBAY_GB. EBAY_US and the other marketplaces are not
    asked.
    Only fees present in a completed report are stored. A listing left out of
    the file stays absent. A report that is not ready yet is polled later and
    is not an error.
    """

    result = {"ads": 0, "pending": 0, "errors": []}
    grouped = _traffic_groups(active_listing_ids(shop_id, database))
    for market, listing_ids in grouped.items():
        if market not in TRAFFIC_DAILY_AUTHORIZED:
            continue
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
    with connect_database(database) as conn:
        previous = conn.execute(
            "SELECT attemptIndex, callCount FROM ebayListingPerformanceRetries WHERE shopId=? AND day=?",
            (int(shop_id), day),
        ).fetchone()
        attempt = 0 if previous is None else int(previous[0])
        held = bool(report.get("trafficHeld")) and not messages
        omitted = bool(report.get("trafficOmitted")) and not messages and not held
        call_count = 0 if previous is None else int(previous[1] or 0)
        if not held and not omitted:
            call_count += 1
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
        elif held:
            status = "pending"
            kind = "held"
            last_error = "local traffic date range is not validated"
            next_retry_at = int(now)
        elif omitted:
            status = "succeeded"
            kind = "orders"
            last_error = ""
            next_retry_at = None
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


def _metric_decimal(value: object) -> Decimal | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def classify_traffic_reconciliation(previous: dict | None, fresh: dict | None) -> str:
    """Compare one preserved observation with one later report cell.

    A missing report cell is never read as zero. Two observed zeros stay a
    distinct case from any other equal observed value.
    """

    previous = previous or {}
    fresh = fresh or {}
    if fresh.get("stored") is False:
        return RECONCILIATION_UNSTORED
    previous_quality = str(previous.get("quality") or "")
    fresh_quality = str(fresh.get("quality") or "")
    if previous_quality == OBSERVED and fresh_quality == OBSERVED:
        if _metric_decimal(previous.get("value")) == _metric_decimal(fresh.get("value")):
            if _metric_decimal(previous.get("value")) == 0:
                return RECONCILIATION_BOTH_ZERO
            return RECONCILIATION_SAME
        return RECONCILIATION_DIFFERENT
    if previous_quality == OBSERVED and fresh_quality == MISSING:
        return RECONCILIATION_ABSENT
    if previous_quality == MISSING and fresh_quality == OBSERVED:
        return RECONCILIATION_NEW
    if previous_quality == MISSING and fresh_quality == MISSING:
        return RECONCILIATION_BOTH_MISSING
    return "uncompared"


def evaluate_france_traffic_validation(
    *,
    marketplace_id: str,
    report_final: bool,
    report_matches_day: bool,
    comparisons: list[dict],
    http_status: int | None = None,
) -> dict:
    """Decide whether a France day may become validated. This does not write."""

    del http_status
    reasons = []
    if str(marketplace_id) != "EBAY_FR":
        reasons.append("only EBAY_FR can be reconciled by this rule")
    if any(str(item.get("marketplaceId") or "EBAY_FR") != "EBAY_FR" for item in comparisons):
        reasons.append("EBAY_DE and EBAY_US observations stay outside the France decision")
    if not report_final or not report_matches_day:
        reasons.append("the local report is not a final match for the requested Paris day")
    kinds = [str(item.get("comparison") or "") for item in comparisons]
    if any(kind in _RECONCILIATION_BLOCKING for kind in kinds):
        reasons.append("provenance, coverage or values are not yet one confirmed local report")
    if not comparisons:
        reasons.append("no compared France observations")
    divergent = any(kind in {RECONCILIATION_DIFFERENT, RECONCILIATION_ABSENT} for kind in kinds)
    return {
        "allowed": not reasons,
        "label": "Validé" if not reasons else ("Divergence historique" if divergent else "Provenance mixte"),
        "reasons": reasons,
    }


def _france_historical_rows(conn, shop_id: int, day: str = "", ebay_id: str = "") -> list:
    clauses = [
        "m.shopId=?",
        "m.metric IN ('impressions', 'views', 'total_impressions')",
        "m.quality='observed'",
        "m.updated < t.updated",
        "t.marketplaceId='EBAY_FR'",
        "t.status='bounded'",
        "d.marketplaceId='EBAY_FR'",
    ]
    params: list = [int(shop_id)]
    if day:
        clauses.append("m.day=?")
        params.append(day)
    if ebay_id:
        clauses.append("m.ebayId=?")
        params.append(ebay_id)
    return list(conn.execute(
        f"""
        SELECT m.ebayId, m.day, m.metric, m.value, m.quality, m.source, m.updated
        FROM ebayListingDailyMetricsVertical m
        JOIN ebayDiscoveredListings d
          ON d.shopId=m.shopId AND d.ebayId=m.ebayId
        JOIN ebayListingTrafficDays t
          ON t.shopId=m.shopId AND t.day=m.day
        WHERE {' AND '.join(clauses)}
        ORDER BY m.day, m.ebayId, m.metric
        """,
        tuple(params),
    ))


def archive_bounded_france_observations(
    shop_id: int,
    *,
    archived_at: int,
    database: str | Path = DATABASE,
    collection_id: str = "",
) -> dict:
    """Copy preserved France observations into an immutable archive.

    The current metric rows and the day statuses are left unchanged.
    Running the copy again inserts nothing new.
    """

    initialize_performance_collection(database)
    collection = str(collection_id or "")
    with connect_database(database) as conn:
        candidates = _france_historical_rows(conn, int(shop_id))
        inserted = 0
        for ebay_id, day, metric, value, quality, source, observed_at in candidates:
            cursor = conn.execute(
                """
                INSERT INTO ebayListingTrafficObservationArchive (
                    shopId, marketplaceId, ebayId, day, metric, value, quality,
                    source, observedAt, collectionId, archivedAt
                ) VALUES (?, 'EBAY_FR', ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(shopId, marketplaceId, ebayId, day, metric, observedAt) DO NOTHING
                """,
                (
                    int(shop_id), str(ebay_id), str(day), str(metric), value, str(quality),
                    str(source), int(observed_at), collection, int(archived_at),
                ),
            )
            inserted += int(cursor.rowcount or 0)
    result = {
        "candidates": len(candidates),
        "inserted": inserted,
        "alreadyArchived": len(candidates) - inserted,
    }
    from projects.seller_workspace.services.ebay.activity import record_activity_event

    record_activity_event(
        int(shop_id),
        "sync",
        "france_traffic_archive",
        "Archivage des observations Traffic France",
        subject_type="shop",
        subject_id=str(int(shop_id)),
        marketplace_id="EBAY_FR",
        source="listing_performance",
        outcome="success",
        details={
            "candidates": result["candidates"],
            "inserted": result["inserted"],
            "alreadyArchived": result["alreadyArchived"],
            "collectionId": collection,
            "archivedAt": int(archived_at),
        },
        source_key=f"france_traffic_archive:{int(shop_id)}:{int(archived_at)}:{result['inserted']}",
        database=database,
    )
    return result


def describe_france_traffic_reconciliation(
    shop_id: int,
    day: str,
    *,
    ebay_id: str = "",
    database: str | Path = DATABASE,
) -> dict:
    """Compare preserved France observations with the stored final report.

    Another marketplace is ignored. A newer missing sibling means the item was
    absent from that report. A newer observed sibling means the item was
    present, but a preserved metric has no separately stored new value.
    """

    initialize_performance_collection(database)
    empty = {
        "label": "Provenance mixte",
        "items": {},
        "divergenceCount": 0,
        "historicalCount": 0,
        "comparisons": [],
    }
    with connect_database(database) as conn:
        traffic = conn.execute(
            """
            SELECT updated, status FROM ebayListingTrafficDays
            WHERE shopId=? AND marketplaceId='EBAY_FR' AND day=?
            """,
            (int(shop_id), day),
        ).fetchone()
        if traffic is None or str(traffic[1]) != "bounded":
            if traffic is not None and str(traffic[1]) == "validated":
                empty["label"] = "Validé"
            return empty
        collected_at = int(traffic[0] or 0)
        params: list = [int(shop_id), day]
        listing_clause = ""
        if ebay_id:
            listing_clause = " AND m.ebayId=?"
            params.append(ebay_id)
        stored = list(conn.execute(
            f"""
            SELECT m.ebayId, m.metric, m.value, m.quality, m.source, m.updated
            FROM ebayListingDailyMetricsVertical m
            JOIN ebayDiscoveredListings d
              ON d.shopId=m.shopId AND d.ebayId=m.ebayId AND d.marketplaceId='EBAY_FR'
            WHERE m.shopId=? AND m.day=? AND m.metric IN ('impressions', 'views', 'total_impressions')
            {listing_clause}
            """,
            tuple(params),
        ))
    grouped: dict[str, dict[str, tuple]] = {}
    for item_id, metric, value, quality, source, updated in stored:
        grouped.setdefault(str(item_id), {})[str(metric)] = (value, str(quality), str(source), int(updated))
    items: dict[str, dict] = {}
    comparisons = []
    historical = 0
    divergences = 0
    for item_id, metrics in grouped.items():
        newer = [row for row in metrics.values() if row[3] >= collected_at]
        present_in_report = any(row[1] == OBSERVED for row in newer)
        absent_from_report = not present_in_report and any(row[1] == MISSING for row in newer)
        for metric, (value, quality, source, updated) in metrics.items():
            if quality != OBSERVED or updated >= collected_at:
                continue
            historical += 1
            previous = {
                "marketplaceId": "EBAY_FR",
                "ebayId": item_id,
                "day": day,
                "metric": metric,
                "value": value,
                "quality": quality,
                "source": source,
                "observedAt": updated,
                "collectionId": "",
            }
            if absent_from_report:
                fresh = {"quality": MISSING, "value": None, "stored": True, "inferred": True}
            elif present_in_report:
                fresh = {"quality": "", "value": None, "stored": False}
            else:
                fresh = {"quality": "", "value": None, "stored": False}
            kind = classify_traffic_reconciliation(previous, fresh)
            if kind in {RECONCILIATION_ABSENT, RECONCILIATION_DIFFERENT}:
                divergences += 1
            detail = {"comparison": kind, "previous": previous, "fresh": fresh, "label": (
                "Divergence historique" if kind in {RECONCILIATION_ABSENT, RECONCILIATION_DIFFERENT} else "Provenance mixte"
            )}
            items.setdefault(item_id, {})[metric] = detail
            comparisons.append({**previous, "comparison": kind})
    return {
        "label": "Divergence historique" if divergences else "Provenance mixte",
        "items": items,
        "divergenceCount": divergences,
        "historicalCount": historical,
        "comparisons": comparisons,
    }


def _traffic_status_label(market: str, reading: str, status: str, mixed: bool, reconciliation: dict | None) -> str:
    if market == "EBAY_FR" and mixed and reconciliation is not None:
        return str(reconciliation.get("label") or "Provenance mixte")
    if mixed:
        return "Provenance mixte"
    if market == "EBAY_FR" and reading == "validated" and status == "ready":
        return "Validé"
    if status != "ready":
        return "En attente"
    return "Disponible"


def _apply_listing_reconciliation(cells: dict, reconciliation: dict, ebay_id: str) -> None:
    item = reconciliation.get("items", {}).get(str(ebay_id), {})
    for metric, cell in cells.items():
        detail = item.get(metric)
        if not detail or not isinstance(cell, dict):
            continue
        cell["reconciliation"] = detail
        if detail["comparison"] in {RECONCILIATION_ABSENT, RECONCILIATION_DIFFERENT}:
            cell["title"] = (
                "Divergence historique. L'ancienne observation est conservée. "
                "Le rapport final ne la confirme pas. Une absence n'est pas un zéro."
            )


def _with_traffic_reconciliation(rows: list[dict], reconciliation: dict | None) -> list[dict]:
    if not reconciliation:
        return rows
    for row in rows:
        if row.get("marketplaceId") != "EBAY_FR":
            continue
        _apply_listing_reconciliation(
            {
                IMPRESSIONS: row["impressions"],
                TOTAL_IMPRESSIONS: row["totalImpressions"],
                VIEWS: row["views"],
            },
            reconciliation,
            str(row.get("ebayId") or ""),
        )
    return rows


def reconcile_validated_france_retries(
    shop_id: int,
    *,
    now: int,
    database: str | Path = DATABASE,
) -> dict:
    """Close pending France retries whose France traffic day is already validated.

    The original error stays. A row that names Germany, the United States or
    Great Britain stays pending, as does a bounded day and any other marketplace.
    A second call changes nothing.
    """

    initialize_performance_collection(database)
    reconciled: list[str] = []
    pending: list[dict] = []
    with connect_database(database) as conn:
        validated_days = {
            str(row[0])
            for row in conn.execute(
                """
                SELECT day FROM ebayListingTrafficDays
                WHERE shopId=? AND marketplaceId='EBAY_FR' AND status='validated'
                """,
                (int(shop_id),),
            )
        }
        rows = conn.execute(
            """
            SELECT day, marketplaceId, lastError
            FROM ebayListingPerformanceRetries
            WHERE shopId=? AND status='pending'
            ORDER BY day
            """,
            (int(shop_id),),
        ).fetchall()
        for day, marketplace_id, last_error in rows:
            reason = _france_retry_keep_reason(
                str(marketplace_id or ""), str(day), str(last_error or ""), validated_days,
            )
            if reason:
                pending.append({
                    "day": str(day),
                    "marketplaceId": str(marketplace_id or ""),
                    "reason": reason,
                })
                continue
            updated = conn.execute(
                """
                UPDATE ebayListingPerformanceRetries
                SET status='reconciled', closureReason=?, updated=?
                WHERE shopId=? AND day=? AND marketplaceId='EBAY_FR' AND status='pending'
                """,
                (_FRANCE_CLOSURE_REASON, int(now), int(shop_id), str(day)),
            )
            if updated.rowcount == 1:
                reconciled.append(str(day))
        already = conn.execute(
            """
            SELECT COUNT(*) FROM ebayListingPerformanceRetries
            WHERE shopId=? AND marketplaceId='EBAY_FR' AND status='reconciled'
            """,
            (int(shop_id),),
        ).fetchone()
    return {
        "reconciled": reconciled,
        "alreadyReconciled": 0 if already is None else int(already[0]),
        "pending": pending,
        "calls": 0,
    }


_OBSOLETE_RETRY_REASON = (
    "The marketplaces named in the error already have a stored traffic day. "
    "The original error is kept. Observations and the activity journal are unchanged."
)


def retire_obsolete_traffic_retry_errors(
    shop_id: int,
    *,
    now: int,
    database: str | Path = DATABASE,
) -> dict:
    """Close a pending retry once every marketplace it names has a stored traffic day.

    The error text stays on the row. Metric rows and activity events are not changed.
    A retry that still names a marketplace without a stored day stays pending.
    """

    initialize_performance_collection(database)
    retired: list[str] = []
    pending: list[dict] = []
    with connect_database(database) as conn:
        collected = {
            (str(market), str(day))
            for market, day in conn.execute(
                """
                SELECT marketplaceId, day FROM ebayListingTrafficDays
                WHERE shopId=? AND status IN ('pilot', 'validated', 'bounded', 'unconfirmed')
                """,
                (int(shop_id),),
            )
        }
        rows = conn.execute(
            """
            SELECT day, lastError FROM ebayListingPerformanceRetries
            WHERE shopId=? AND status='pending'
            ORDER BY day
            """,
            (int(shop_id),),
        ).fetchall()
        for day, last_error in rows:
            error = str(last_error or "")
            if not _collection_failure(error):
                pending.append({"day": str(day), "reason": "the recorded error is not a failed collection"})
                continue
            named = _failure_markets(error)
            if not named:
                pending.append({"day": str(day), "reason": "the error does not name a marketplace"})
                continue
            missing = sorted(market for market in named if (market, str(day)) not in collected)
            if missing:
                pending.append({
                    "day": str(day),
                    "reason": "still without a stored day: " + ", ".join(missing),
                })
                continue
            updated = conn.execute(
                """
                UPDATE ebayListingPerformanceRetries
                SET status='reconciled', closureReason=?, updated=?
                WHERE shopId=? AND day=? AND status='pending'
                """,
                (_OBSOLETE_RETRY_REASON, int(now), int(shop_id), str(day)),
            )
            if updated.rowcount == 1:
                retired.append(str(day))
    return {"retired": retired, "pending": pending, "calls": 0}


def _france_retry_keep_reason(
    marketplace_id: str,
    day: str,
    last_error: str,
    validated_days: set[str],
) -> str:
    if marketplace_id != "EBAY_FR":
        return "the task marketplace is not EBAY_FR"
    if any(market in last_error for market in _OTHER_TRAFFIC_MARKETS):
        return "the recorded error names another marketplace"
    if day not in validated_days:
        return "the EBAY_FR traffic day is not validated"
    return ""


def claim_due_performance_retry(now: int, database: str | Path = DATABASE) -> dict | None:
    """Claim the oldest due day. A run left running for 15 minutes is reclaimed."""

    initialize_performance_collection(database)
    with connect_database(database) as conn:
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
    with connect_database(database) as conn:
        return int(
            conn.execute(
                "SELECT COUNT(*) FROM ebayListingPerformanceRetries WHERE status='pending'"
            ).fetchone()[0]
        )


def _daily_retry_delay(attempt: int) -> int:
    index = min(max(int(attempt), 0), len(DAILY_TRAFFIC_RETRY_DELAYS_SECONDS) - 1)
    return DAILY_TRAFFIC_RETRY_DELAYS_SECONDS[index]


def schedule_daily_traffic_retry(
    shop_id: int,
    marketplace_id: str,
    day: str,
    *,
    updated: int,
    database: str | Path,
) -> None:
    """Queue one later attempt for an unfinished daily report.

    Historical days are not queued here. A marketplace without daily
    authorization is ignored. The first wait is one hour, not five minutes.
    """

    if not traffic_daily_authorized(marketplace_id):
        return
    initialize_performance_collection(database)
    next_retry_at = int(updated) + _daily_retry_delay(0)
    with connect_database(database) as conn:
        current = conn.execute(
            """
            SELECT status FROM ebayListingDailyTrafficRetries
            WHERE shopId=? AND marketplaceId=? AND day=?
            """,
            (int(shop_id), str(marketplace_id), day),
        ).fetchone()
        if current is not None and str(current[0]) == "succeeded":
            return
        conn.execute(
            """
            INSERT INTO ebayListingDailyTrafficRetries (
                shopId, marketplaceId, day, attemptIndex, nextRetryAt, status, lastError, updated
            ) VALUES (?, ?, ?, 0, ?, 'pending', '', ?)
            ON CONFLICT(shopId, marketplaceId, day) DO UPDATE SET
                nextRetryAt=excluded.nextRetryAt,
                status='pending',
                updated=excluded.updated
            """,
            (int(shop_id), str(marketplace_id), day, next_retry_at, int(updated)),
        )


def run_due_daily_traffic_retry(now: int | None = None, database: str | Path = DATABASE) -> dict | None:
    """Retry one unfinished daily report. Historical backfill stays untouched.

    A future ``nextRetryAt`` waits. Quota below the daily reserve waits.
    HTTP 429 waits at least one hour. A final report is stored once.
    """

    from projects.seller_workspace.services.ebay.ebay_api_quota import (
        TrafficQuota,
        evaluate_backfill,
        note_traffic_calls,
        read_traffic_quota,
        save_quota_observation,
    )

    current = int(time.time()) if now is None else int(now)
    initialize_performance_collection(database)
    with connect_database(database) as conn:
        row = conn.execute(
            """
            SELECT shopId, marketplaceId, day, attemptIndex
            FROM ebayListingDailyTrafficRetries
            WHERE status='pending' AND nextRetryAt IS NOT NULL AND nextRetryAt<=?
            ORDER BY nextRetryAt, day
            LIMIT 1
            """,
            (current,),
        ).fetchone()
    if row is None:
        return None
    shop_id, market, day, attempt = int(row[0]), str(row[1]), str(row[2]), int(row[3])
    if not traffic_daily_authorized(market):
        _finish_daily_traffic_retry(
            shop_id, market, day, status="skipped", attempt=attempt, now=current, database=database,
        )
        return {
            "shopId": shop_id, "marketplaceId": market, "day": day,
            "status": "skipped", "role": "daily", "calls": 0,
            "reason": "daily traffic is not authorized",
        }
    if traffic_day_status(shop_id, market, day, database) in {"pilot", "validated"}:
        _finish_daily_traffic_retry(shop_id, market, day, status="succeeded", attempt=attempt, now=current, database=database)
        return {
            "shopId": shop_id, "marketplaceId": market, "day": day,
            "status": "succeeded", "role": "daily", "calls": 0,
        }
    listing_ids = [ebay for ebay, listed in active_listing_ids(shop_id, database) if listed == market]
    calls = 0 if not listing_ids else (len(listing_ids) + TRAFFIC_BATCH - 1) // TRAFFIC_BATCH
    try:
        quota = read_traffic_quota()
    except Exception as exc:
        quota = TrafficQuota(state="UNKNOWN", reason=str(exc)[:200])
    reserve = analytics_call_reserve(database)
    reserve_after = max(0, reserve - (calls or 1))
    decision = evaluate_backfill(quota, calls or 1, reserve=reserve_after)
    run_id = f"daily-retry:{shop_id}:{market}:{day}:{current}"
    save_quota_observation(
        quota, decision, calls_for_one_day=calls, pending_days=0, now=current,
        database=database, run_id=run_id, shop_id=shop_id, phase="before",
        trigger="automatic_retry", reserve=reserve_after,
    )
    if decision["action"] != "allow":
        _finish_daily_traffic_retry(
            shop_id, market, day, status="pending", attempt=attempt,
            now=current, database=database, delay=_daily_retry_delay(attempt),
            error=str(decision.get("reason") or ""),
        )
        return {
            "shopId": shop_id, "marketplaceId": market, "day": day,
            "status": "deferred", "role": "daily", "calls": 0,
            "reason": decision.get("reason") or "",
        }
    from projects.seller_workspace.services.ebay.accounts import get_valid_access_token
    from projects.seller_workspace.services.ebay.rest_client import EbayRestClient

    client = EbayRestClient(
        lambda force_refresh, shop_id=shop_id: get_valid_access_token(
            shop_id, force_refresh=force_refresh,
            database=None if database == DATABASE else str(database),
        ),
        transient_retries=0,
    )
    summary = collect_shop_day(
        shop_id, day, client, market, updated=current, database=database,
        include_traffic=True, include_orders=False, only_marketplace=market,
        collected_at=datetime.fromtimestamp(current, timezone.utc),
    )
    made = int(summary.get("trafficCalls") or 0)
    note_traffic_calls("daily", made, now=current, database=database)
    try:
        after_quota = read_traffic_quota()
    except Exception as exc:
        after_quota = TrafficQuota(state="UNKNOWN", reason=str(exc)[:200])
    save_quota_observation(
        after_quota, {"action": "observed", "reason": "after daily retry"},
        calls_for_one_day=calls, pending_days=0, now=current, database=database,
        run_id=run_id, shop_id=shop_id, phase="after", trigger="automatic_retry",
        actual_calls=made, reserve=reserve_after,
    )
    if summary.get("rateLimited"):
        _finish_daily_traffic_retry(
            shop_id, market, day, status="pending", attempt=attempt + 1,
            now=current, database=database, delay=max(_daily_retry_delay(attempt), 60 * 60),
            error="HTTP 429",
        )
        return {
            "shopId": shop_id, "marketplaceId": market, "day": day,
            "status": "rate_limited", "role": "daily", "calls": made,
        }
    reading = traffic_day_status(shop_id, market, day, database)
    if reading == "validated":
        _finish_daily_traffic_retry(shop_id, market, day, status="succeeded", attempt=attempt + 1, now=current, database=database)
        return {
            "shopId": shop_id, "marketplaceId": market, "day": day,
            "status": "succeeded", "role": "daily", "calls": made,
        }
    _finish_daily_traffic_retry(
        shop_id, market, day, status="pending", attempt=attempt + 1,
        now=current, database=database, delay=_daily_retry_delay(attempt + 1),
        error="report not final",
    )
    return {
        "shopId": shop_id, "marketplaceId": market, "day": day,
        "status": "rescheduled", "role": "daily", "calls": made,
        "reason": "report not final",
    }


def _finish_daily_traffic_retry(
    shop_id: int,
    marketplace_id: str,
    day: str,
    *,
    status: str,
    attempt: int,
    now: int,
    database: str | Path,
    delay: int = 0,
    error: str = "",
) -> None:
    next_retry_at = None if status == "succeeded" else int(now) + max(0, int(delay))
    with connect_database(database) as conn:
        conn.execute(
            """
            UPDATE ebayListingDailyTrafficRetries
            SET status=?, attemptIndex=?, nextRetryAt=?, lastError=?, updated=?
            WHERE shopId=? AND marketplaceId=? AND day=?
            """,
            (status, int(attempt), next_retry_at, error[:200], int(now), int(shop_id), str(marketplace_id), day),
        )


def promote_pilot_traffic_day(
    shop_id: int,
    marketplace_id: str,
    day: str,
    *,
    now: int,
    database: str | Path = DATABASE,
) -> dict:
    """Mark one pilot day validated. Metric rows stay byte for byte.

    The stored report must already be final. No eBay call is made.
    """

    from projects.seller_workspace.services.ebay.marketplace_calendar import pilot_can_become_validated

    initialize_performance_collection(database)
    with connect_database(database) as conn:
        row = conn.execute(
            """
            SELECT status, reportStart, reportEnd, lastUpdated
            FROM ebayListingTrafficDays
            WHERE shopId=? AND marketplaceId=? AND day=?
            """,
            (int(shop_id), str(marketplace_id), day),
        ).fetchone()
        if row is None or str(row[0]) != "pilot":
            return {"promoted": False, "reason": "the day is not a pilot"}
        payload = {"startDate": row[1], "endDate": row[2], "lastUpdatedDate": row[3]}
        if not pilot_can_become_validated(marketplace_id, day, payload):
            return {"promoted": False, "reason": "the stored report is not a final daily reading"}
        before = conn.execute(
            """
            SELECT ebayId, metric, value, quality, source
            FROM ebayListingDailyMetricsVertical
            WHERE shopId=? AND day=?
            ORDER BY ebayId, metric
            """,
            (int(shop_id), day),
        ).fetchall()
        changed = conn.execute(
            """
            UPDATE ebayListingTrafficDays
            SET status='validated', priorStatus='pilot', updated=?
            WHERE shopId=? AND marketplaceId=? AND day=? AND status='pilot'
            """,
            (int(now), int(shop_id), str(marketplace_id), day),
        ).rowcount
        after = conn.execute(
            """
            SELECT ebayId, metric, value, quality, source
            FROM ebayListingDailyMetricsVertical
            WHERE shopId=? AND day=?
            ORDER BY ebayId, metric
            """,
            (int(shop_id), day),
        ).fetchall()
    if changed != 1 or before != after:
        raise PerformanceCollectionError("pilot promotion changed metric rows")
    return {
        "promoted": True,
        "marketplaceId": str(marketplace_id),
        "day": day,
        "priorStatus": "pilot",
        "status": "validated",
        "metrics": len(after),
    }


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
    with connect_database(database) as conn:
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
            SELECT shopId, day, marketplaceId
            FROM ebayListingPerformanceRetries
            WHERE status='pending' AND nextRetryAt IS NOT NULL AND nextRetryAt <= ?
            ORDER BY CASE WHEN day=? THEN 0 ELSE 1 END, nextRetryAt, day
            LIMIT 1
            """,
            (current, _utc_yesterday(current)),
        ).fetchone()
    if row is None:
        return None
    shop_id, day, row_market = int(row[0]), row[1], row[2]
    if within_daily_priority_window(current):
        return {
            "shopId": shop_id,
            "day": day,
            "status": "deferred",
            "reason": "daily collection has priority",
        }
    if not traffic_backfill_authorized(str(row_market or "")):
        return {
            "shopId": shop_id,
            "day": day,
            "status": "deferred",
            "reason": "traffic backfill is not authorized for this marketplace",
            "nextRetryAt": current,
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
            run_id=f"backfill:{shop_id}:{day}:{current}", shop_id=shop_id,
            phase="before", trigger="automatic_backfill", reserve=reserve,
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
        try:
            after_quota = read_traffic_quota()
        except Exception as exc:
            after_quota = TrafficQuota(state="UNKNOWN", reason=str(exc)[:200])
        save_quota_observation(
            after_quota, {"action": "observed", "reason": "after performance retry"},
            calls_for_one_day=calls_needed, pending_days=_pending_performance_days(database),
            now=current, database=database, run_id=f"backfill:{shop_id}:{day}:{current}",
            shop_id=shop_id, phase="after", trigger="automatic_backfill",
            actual_calls=int(summary.get("trafficCalls") or 0), reserve=reserve,
        )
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
    with connect_database(database) as conn:
        while cursor <= last:
            day = cursor.isoformat()
            cursor += timedelta(days=1)
            covered = conn.execute(
                """
                SELECT COUNT(*) FROM ebayListingDailyMetricsVertical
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
        "held": "Relevé trafic en attente : fuseau non validé",
        "orders": "Commandes du jour enregistrées",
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
    if task_id and row is not None and "dimensionKey" in str(row["lastError"] or "") and "day" in str(row["lastError"] or ""):
        task_id = ""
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


def import_existing_ad_reports(
    shop_id: int,
    client,
    *,
    days: tuple[str, ...] = ("2026-10-10", "2026-10-11"),
    database: str | Path = DATABASE,
    now: int | None = None,
) -> dict:
    """Download Marketing files that already exist and store their fees.

    Exhausted tasks are reused. This never creates a report task.
    """

    initialize_performance_collection(database)
    updated = int(time.time()) if now is None else int(now)
    wanted = tuple(str(day) for day in days)
    placeholders = ", ".join("?" for _ in wanted)
    with connect_database(database) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            f"""
            SELECT day, marketplaceId, batchKey, reportTaskId, listingIdsJson, attemptIndex
            FROM ebayListingAdReportTasks
            WHERE shopId=? AND status='exhausted' AND day IN ({placeholders})
            ORDER BY day, marketplaceId, batchKey
            """,
            (int(shop_id), *wanted),
        ).fetchall()
    recovered = []
    failed = []
    for row in rows:
        day = str(row["day"])
        marketplace_id = str(row["marketplaceId"])
        batch_key = str(row["batchKey"])
        task_id = str(row["reportTaskId"] or "").strip()
        try:
            listing_ids = json.loads(row["listingIdsJson"] or "[]")
        except json.JSONDecodeError:
            listing_ids = []
        if not isinstance(listing_ids, list):
            listing_ids = []
        identity = {"day": day, "marketplaceId": marketplace_id, "batchKey": batch_key, "reportTaskId": task_id}
        if not task_id:
            failed.append({**identity, "reason": "tâche sans reportTaskId"})
            continue
        try:
            payload = client.get_report_task(marketplace_id, task_id)
            report_status = str((payload or {}).get("reportTaskStatus") or "").upper()
            report_id = str((payload or {}).get("reportId") or "").strip()
            if not report_id:
                matched = re.search(r"/ad_report/([^/?#]+)", str((payload or {}).get("reportHref") or ""))
                report_id = matched.group(1) if matched else ""
            if report_status != "SUCCESS" or not report_id:
                raise PerformanceCollectionError(
                    f"fichier indisponible ({report_status or 'statut absent'})"
                )
            fees = parse_ad_fee_report(
                _gunzip_text(client.download_ad_report(marketplace_id, report_id)),
                day,
            )
        except Exception as exc:
            reason = str(exc).replace("\n", " ")[:300]
            failed.append({**identity, "reason": reason})
            continue
        _store_metric_rows(
            [
                (int(shop_id), ebay_id, day, AD_SPEND, amount, OBSERVED, "ebay_marketing", updated)
                for ebay_id, amount in fees.items()
            ],
            database,
        )
        amount = sum((Decimal(value) for value in fees.values()), Decimal("0"))
        _save_ad_task(
            shop_id,
            day,
            marketplace_id,
            batch_key,
            task_id,
            listing_ids,
            attempt=int(row["attemptIndex"] or 0),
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
            details={"listings": len(fees), "amount": f"{amount:.2f}", "reportId": report_id},
        )
        recovered.append({
            **identity,
            "reportId": report_id,
            "listings": len(fees),
            "amount": f"{amount:.2f}",
        })
    total = sum((Decimal(item["amount"]) for item in recovered), Decimal("0"))
    return {
        "recovered": recovered,
        "failed": failed,
        "storedListings": sum(item["listings"] for item in recovered),
        "amount": f"{total:.2f}",
    }


def _claim_due_ad_report(now: int, database: str | Path) -> dict | None:
    initialize_performance_collection(database)
    with connect_database(database) as conn:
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
    with connect_database(database) as conn:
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
    period_start = f"{day}T00:00:00.000Z"
    following = date.fromisoformat(day) + timedelta(days=1)
    period_end = f"{following.isoformat()}T00:00:00.000Z"
    with connect_database(database) as conn:
        conn.execute(
            """
            INSERT INTO ebayListingAdReportTasks (
                shopId, day, marketplaceId, batchKey, reportTaskId, listingIdsJson,
                attemptIndex, nextRetryAt, status, lastError, updated, periodStart, periodEnd
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(shopId, day, marketplaceId, batchKey) DO UPDATE SET
                reportTaskId=excluded.reportTaskId,
                listingIdsJson=excluded.listingIdsJson,
                attemptIndex=excluded.attemptIndex,
                nextRetryAt=excluded.nextRetryAt,
                status=excluded.status,
                lastError=excluded.lastError,
                updated=excluded.updated,
                periodStart=excluded.periodStart,
                periodEnd=excluded.periodEnd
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
                period_start,
                period_end,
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

    if status == "succeeded":
        ad_outcome = "success"
    elif status in {"awaiting", "retry", "running", "pending"}:
        ad_outcome = "pending"
    else:
        ad_outcome = "error"
    record_activity_event(
        int(shop_id),
        "error" if ad_outcome == "error" else "sync",
        "daily_ad_spend",
        title,
        subject_type="shop_day",
        subject_id=day,
        marketplace_id=marketplace_id,
        source="listing_performance",
        outcome=ad_outcome,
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
    with connect_database(database) as conn:
        upsert_daily_metrics(conn, rows)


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
    upsert_daily_metric(
        conn, shop_id, ebay_id, day, metric, value, quality, source, updated,
    )
