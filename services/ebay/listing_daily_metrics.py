"""Compact horizontal storage for daily eBay listing metrics."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation


OBSERVED = "observed"
MISSING = "missing"
DAILY_METRICS_RETENTION_DAYS = 180

SOURCE_CODES = {
    "ebay_analytics": 1,
    "ebay_fulfillment": 2,
    "api": 3,
    "ebay_listing": 4,
    "local_snapshot": 5,
    "platform_fallback": 6,
    "ebay_marketing": 7,
}
SOURCE_NAMES = {code: name for name, code in SOURCE_CODES.items()}

METRICS = {
    "units_sold": ("unitsSold", "integer"),
    "sales_amount": ("salesAmount", "real"),
    "views": ("views", "integer"),
    "impressions": ("impressions", "integer"),
    "total_impressions": ("totalImpressions", "integer"),
    "impressions_search": ("impressionsSearch", "integer"),
    "impressions_store": ("impressionsStore", "integer"),
    "views_direct": ("viewsDirect", "integer"),
    "views_off_ebay": ("viewsOffEbay", "integer"),
    "views_other_ebay": ("viewsOtherEbay", "integer"),
    "views_search": ("viewsSearch", "integer"),
    "views_store": ("viewsStore", "integer"),
    "units_net": ("unitsNet", "integer"),
    "sales_net": ("salesNet", "real"),
    "sale_price": ("salePrice", "real"),
    "ad_rate": ("adRate", "real"),
    "ad_spend": ("adSpend", "real"),
    "selling_fee": ("sellingFee", "real"),
    "units_refunded": ("unitsRefunded", "integer"),
    "refund_amount": ("refundAmount", "real"),
}

_VALUE_COLUMNS = ",\n    ".join(
    f"{prefix}Value {'INTEGER' if kind == 'integer' else 'REAL'},\n"
    f"    {prefix}State INTEGER CHECK({prefix}State IN (0, 1)),\n"
    f"    {prefix}Source INTEGER,\n"
    f"    {prefix}Updated INTEGER"
    for prefix, kind in METRICS.values()
)

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS ebayListingDailyMetrics (
    shopId INTEGER NOT NULL,
    ebayId TEXT NOT NULL,
    day TEXT NOT NULL,
    {_VALUE_COLUMNS},
    PRIMARY KEY (shopId, ebayId, day)
);
CREATE INDEX IF NOT EXISTS idx_ebayListingDailyMetrics_shop_day_ebay
ON ebayListingDailyMetrics(shopId, day, ebayId);
"""


def _vertical_select(metric: str, prefix: str) -> str:
    if metric in {
        "sales_amount", "sales_net", "sale_price", "ad_spend",
        "selling_fee", "refund_amount",
    }:
        value_expression = f"printf('%.2f', {prefix}Value)"
    elif METRICS[metric][1] == "integer":
        value_expression = f"CAST({prefix}Value AS TEXT)"
    else:
        value_expression = f"CAST({prefix}Value AS TEXT)"
    return f"""
SELECT shopId, ebayId, day, '{metric}' AS metric,
       CASE WHEN {prefix}Value IS NULL THEN NULL ELSE {value_expression} END AS value,
       CASE {prefix}State WHEN 1 THEN 'observed' WHEN 0 THEN 'missing' END AS quality,
       CASE {prefix}Source
         WHEN 1 THEN 'ebay_analytics' WHEN 2 THEN 'ebay_fulfillment'
         WHEN 3 THEN 'api' WHEN 4 THEN 'ebay_listing'
         WHEN 5 THEN 'local_snapshot' WHEN 6 THEN 'platform_fallback'
         WHEN 7 THEN 'ebay_marketing' ELSE '' END AS source,
       {prefix}Updated AS updated
FROM ebayListingDailyMetrics
WHERE {prefix}State IS NOT NULL
""".strip()


VERTICAL_VIEW = "\nUNION ALL\n".join(
    _vertical_select(metric, prefix) for metric, (prefix, _kind) in METRICS.items()
)

VERTICAL_SCHEMA = f"""
CREATE VIEW IF NOT EXISTS ebayListingDailyMetricsVertical AS
{VERTICAL_VIEW};
"""


def initialize_daily_metrics_schema(conn) -> None:
    """Create the horizontal table and its read-only vertical adapter."""

    conn.executescript(SCHEMA)
    columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(ebayListingDailyMetrics)")}
    upgraded = False
    for prefix, kind in METRICS.values():
        declarations = (
            (f"{prefix}Value", "INTEGER" if kind == "integer" else "REAL"),
            (f"{prefix}State", "INTEGER CHECK(%sState IN (0, 1))" % prefix),
            (f"{prefix}Source", "INTEGER"),
            (f"{prefix}Updated", "INTEGER"),
        )
        for name, declaration in declarations:
            if name not in columns:
                conn.execute(f"ALTER TABLE ebayListingDailyMetrics ADD COLUMN {name} {declaration}")
                columns.add(name)
                upgraded = True
    # The compatibility view is generated from METRICS and must follow additive
    # schema upgrades. Recreating a view does not touch stored metric rows.
    view_exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='view' AND name='ebayListingDailyMetricsVertical'"
    ).fetchone()
    if upgraded or view_exists is None:
        conn.execute("DROP VIEW IF EXISTS ebayListingDailyMetricsVertical")
        conn.executescript(VERTICAL_SCHEMA)


def quality_to_state(quality: str) -> int:
    if quality == OBSERVED:
        return 1
    if quality == MISSING:
        return 0
    raise ValueError(f"unsupported persisted metric quality: {quality}")


def source_to_code(source: str) -> int:
    return SOURCE_CODES.get(str(source or "").strip(), 0)


def source_from_code(code: object) -> str:
    try:
        return SOURCE_NAMES.get(int(code), "")
    except (TypeError, ValueError):
        return ""


def normalize_value(metric: str, value: object, quality: str):
    if quality != OBSERVED:
        return None
    if value is None or not str(value).strip():
        raise ValueError("an observed metric needs a value")
    _prefix, kind = METRICS[metric]
    try:
        number = Decimal(str(value).strip())
    except InvalidOperation as exc:
        raise ValueError(f"invalid numeric value for {metric}") from exc
    if kind == "integer":
        if number != number.to_integral_value():
            raise ValueError(f"non-integer value for {metric}")
        return int(number)
    return float(number)


def daily_metric_cell(conn, shop_id: int, ebay_id: str, day: str, metric: str):
    """Return ``(value, quality, source, updated)`` in vertical form."""

    if metric not in METRICS:
        return None
    row = conn.execute(
        """SELECT value, quality, source, updated
           FROM ebayListingDailyMetricsVertical
           WHERE shopId=? AND ebayId=? AND day=? AND metric=?""",
        (int(shop_id), str(ebay_id), str(day), metric),
    ).fetchone()
    return row


def upsert_daily_metric(
    conn,
    shop_id: int,
    ebay_id: str,
    day: str,
    metric: str,
    value: object,
    quality: str,
    source: str,
    updated: int,
    *,
    protect_observed: bool = False,
) -> bool:
    """Upsert one metric cell and return whether the horizontal row changed."""

    if metric not in METRICS:
        raise ValueError(f"unsupported daily metric: {metric}")
    prefix, _kind = METRICS[metric]
    state = quality_to_state(quality)
    normalized = normalize_value(metric, value, quality)
    clause = (
        f"WHERE ebayListingDailyMetrics.{prefix}State IS NULL "
        f"OR ebayListingDailyMetrics.{prefix}State!=1"
        if protect_observed else ""
    )
    before = conn.total_changes
    conn.execute(
        f"""
        INSERT INTO ebayListingDailyMetrics
            (shopId, ebayId, day, {prefix}Value, {prefix}State, {prefix}Source, {prefix}Updated)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(shopId, ebayId, day) DO UPDATE SET
            {prefix}Value=excluded.{prefix}Value,
            {prefix}State=excluded.{prefix}State,
            {prefix}Source=excluded.{prefix}Source,
            {prefix}Updated=excluded.{prefix}Updated
        {clause}
        """,
        (
            int(shop_id), str(ebay_id), str(day), normalized, state,
            source_to_code(source), int(updated),
        ),
    )
    return conn.total_changes > before


def upsert_daily_metrics(conn, rows, *, protect_observed: bool = False) -> int:
    changed = 0
    for shop_id, ebay_id, day, metric, value, quality, source, updated in rows:
        if metric == "title":
            continue
        changed += int(upsert_daily_metric(
            conn, shop_id, ebay_id, day, metric, value, quality, source, updated,
            protect_observed=protect_observed,
        ))
    return changed


def prune_daily_metrics(conn, *, today: str | None = None) -> int:
    """Delete horizontal days strictly older than the rolling 180-day window."""

    before = conn.total_changes
    if today is None:
        conn.execute(
            "DELETE FROM ebayListingDailyMetrics WHERE day < date('now', ?)",
            (f"-{DAILY_METRICS_RETENTION_DAYS} days",),
        )
    else:
        conn.execute(
            "DELETE FROM ebayListingDailyMetrics WHERE day < date(?, ?)",
            (str(today), f"-{DAILY_METRICS_RETENTION_DAYS} days"),
        )
    return conn.total_changes - before
