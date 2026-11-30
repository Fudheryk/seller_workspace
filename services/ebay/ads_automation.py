"""Conservative, marketplace-scoped promoted-listing rate automation."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, connect_database
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing_economics import (
    estimate_profit,
    get_marketplace_profit_settings,
    normalize_marketplace_id,
    normalize_percentage,
)
from projects.seller_workspace.services.ebay.marketplace_calendar import last_completed_civil_day
from projects.seller_workspace.services.ebay.performance_collection import initialize_performance_collection


MIN_COVERAGE = Decimal("0.80")
MIN_IMPRESSIONS_TO_GROW = Decimal("300")
MIN_VIEWS_TO_GROW = Decimal("5")
MIN_CONVERSION_TO_GROW = Decimal("0.02")
HIGH_IMPRESSIONS_WITHOUT_SALE = Decimal("500")
HIGH_VIEWS_WITHOUT_SALE = Decimal("20")
MAX_CHANGES_PER_RUN = 10

SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayMarketplaceAdsAutomationSettings (
    shopId INTEGER NOT NULL,
    marketplaceId TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0, 1)),
    reviewWindowDays INTEGER NOT NULL DEFAULT 14,
    cooldownDays INTEGER NOT NULL DEFAULT 14,
    stepRate TEXT NOT NULL DEFAULT '1',
    updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    PRIMARY KEY (shopId, marketplaceId),
    FOREIGN KEY (shopId) REFERENCES shops(id)
);
CREATE TABLE IF NOT EXISTS ebayAdsAutomationStates (
    shopId INTEGER NOT NULL,
    marketplaceId TEXT NOT NULL,
    ebayId TEXT NOT NULL,
    evaluatedAt INTEGER NOT NULL,
    periodStart TEXT NOT NULL,
    periodEnd TEXT NOT NULL,
    decision TEXT NOT NULL,
    reason TEXT NOT NULL,
    currentRate TEXT,
    targetRate TEXT,
    metricsJson TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (shopId, ebayId)
);
CREATE TABLE IF NOT EXISTS ebayAdsAutomationChanges (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shopId INTEGER NOT NULL,
    marketplaceId TEXT NOT NULL,
    ebayId TEXT NOT NULL,
    previousRate TEXT NOT NULL,
    newRate TEXT NOT NULL,
    reason TEXT NOT NULL,
    metricsJson TEXT NOT NULL DEFAULT '{}',
    changedAt INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ebayAdsAutomationChanges_listing
ON ebayAdsAutomationChanges(shopId, ebayId, changedAt DESC);
CREATE TABLE IF NOT EXISTS ebayAdsAutomationRuns (
    shopId INTEGER NOT NULL,
    marketplaceId TEXT NOT NULL,
    day TEXT NOT NULL,
    status TEXT NOT NULL,
    evaluated INTEGER NOT NULL DEFAULT 0,
    changed INTEGER NOT NULL DEFAULT 0,
    errors INTEGER NOT NULL DEFAULT 0,
    detailsJson TEXT NOT NULL DEFAULT '{}',
    updated INTEGER NOT NULL,
    PRIMARY KEY (shopId, marketplaceId, day)
);
"""


@dataclass(frozen=True)
class AdsAutomationSettings:
    shop_id: int
    marketplace_id: str
    enabled: bool = False
    review_window_days: int = 14
    cooldown_days: int = 14
    step_rate: Decimal = Decimal("1")

    def to_dict(self) -> dict:
        return {
            "enabled": self.enabled,
            "reviewWindowDays": self.review_window_days,
            "cooldownDays": self.cooldown_days,
            "stepRate": format(self.step_rate, "f"),
        }


def ensure_ads_automation_schema(database: str | Path = DATABASE) -> None:
    with connect_database(database) as conn:
        conn.executescript(SCHEMA)


def _days(value: object, name: str) -> int:
    if isinstance(value, bool):
        raise ListingContractError(f"{name} must be an integer")
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ListingContractError(f"{name} must be an integer") from exc
    if parsed < 7 or parsed > 90:
        raise ListingContractError(f"{name} must be between 7 and 90 days")
    return parsed


def save_ads_automation_settings(
    shop_id: int,
    marketplace_id: object,
    *,
    enabled: object,
    review_window_days: object = 14,
    cooldown_days: object = 14,
    step_rate: object = "1",
    database: str | Path = DATABASE,
) -> AdsAutomationSettings:
    marketplace = normalize_marketplace_id(marketplace_id)
    if not isinstance(enabled, bool):
        raise ListingContractError("Ads automation enabled must be a boolean")
    review = _days(review_window_days, "Ads review window")
    cooldown = _days(cooldown_days, "Ads cooldown")
    step = normalize_percentage(step_rate, "Ads adjustment step", minimum=Decimal("0.1"))
    if step > Decimal("2"):
        raise ListingContractError("Ads adjustment step must not exceed 2 percentage points")
    ensure_ads_automation_schema(database)
    with connect_database(database) as conn:
        conn.execute(
            """INSERT INTO ebayMarketplaceAdsAutomationSettings
                   (shopId, marketplaceId, enabled, reviewWindowDays, cooldownDays, stepRate)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(shopId, marketplaceId) DO UPDATE SET
                   enabled=excluded.enabled,
                   reviewWindowDays=excluded.reviewWindowDays,
                   cooldownDays=excluded.cooldownDays,
                   stepRate=excluded.stepRate,
                   updated=strftime('%s','now')""",
            (shop_id, marketplace, int(enabled), review, cooldown, format(step, "f")),
        )
    return AdsAutomationSettings(shop_id, marketplace, enabled, review, cooldown, step)


def get_ads_automation_settings(
    shop_id: int, marketplace_id: object, *, database: str | Path = DATABASE
) -> AdsAutomationSettings:
    marketplace = normalize_marketplace_id(marketplace_id)
    ensure_ads_automation_schema(database)
    with connect_database(database) as conn:
        row = conn.execute(
            """SELECT enabled, reviewWindowDays, cooldownDays, stepRate
               FROM ebayMarketplaceAdsAutomationSettings
               WHERE shopId=? AND marketplaceId=?""",
            (shop_id, marketplace),
        ).fetchone()
    if row is None:
        return AdsAutomationSettings(shop_id, marketplace)
    return AdsAutomationSettings(
        shop_id, marketplace, bool(row[0]), int(row[1]), int(row[2]),
        normalize_percentage(row[3], "Ads adjustment step", minimum=Decimal("0.1")),
    )


def list_enabled_ads_automation_settings(
    *, database: str | Path = DATABASE,
) -> list[AdsAutomationSettings]:
    ensure_ads_automation_schema(database)
    with connect_database(database) as conn:
        rows = conn.execute(
            """SELECT shopId, marketplaceId, enabled, reviewWindowDays, cooldownDays, stepRate
               FROM ebayMarketplaceAdsAutomationSettings WHERE enabled=1
               ORDER BY shopId, marketplaceId"""
        ).fetchall()
    return [
        AdsAutomationSettings(
            int(row[0]), str(row[1]), bool(row[2]), int(row[3]), int(row[4]),
            normalize_percentage(row[5], "Ads adjustment step", minimum=Decimal("0.1")),
        )
        for row in rows
    ]


def _number(value: object) -> Decimal:
    try:
        return Decimal(str(value or "0"))
    except InvalidOperation:
        return Decimal(0)


def _marketplace_metrics(conn, shop_id: int, start_day: str, end_day: str) -> dict[str, dict]:
    values: dict[str, dict] = {}
    for ebay_id, metric, total, observed_days in conn.execute(
        """SELECT ebayId, metric, SUM(CAST(value AS REAL)), COUNT(DISTINCT day)
           FROM ebayListingDailyMetricsVertical
           WHERE shopId=? AND day>=? AND day<=?
             AND metric IN ('impressions','views','units_sold','ad_spend')
             AND quality IN ('observed','inferred_zero') AND value IS NOT NULL
           GROUP BY ebayId, metric""",
        (shop_id, start_day, end_day),
    ):
        item = values.setdefault(str(ebay_id), {
            "impressions": Decimal(0), "views": Decimal(0),
            "unitsSold": Decimal(0), "adSpend": Decimal(0),
            "coverageDays": {},
        })
        output_name = {"units_sold": "unitsSold", "ad_spend": "adSpend"}.get(
            str(metric), str(metric)
        )
        item[output_name] = _number(total)
        item["coverageDays"][str(metric)] = int(observed_days)
    return values


def _state(
    conn, settings: AdsAutomationSettings, ebay_id: str, *, now: int, start_day: str,
    end_day: str, decision: str, reason: str, current: Decimal | None,
    target: Decimal | None, metrics: dict,
) -> None:
    serializable = {
        key: (format(value, "f") if isinstance(value, Decimal) else value)
        for key, value in metrics.items()
    }
    conn.execute(
        """INSERT INTO ebayAdsAutomationStates
               (shopId, marketplaceId, ebayId, evaluatedAt, periodStart, periodEnd,
                decision, reason, currentRate, targetRate, metricsJson)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(shopId, ebayId) DO UPDATE SET
               marketplaceId=excluded.marketplaceId, evaluatedAt=excluded.evaluatedAt,
               periodStart=excluded.periodStart, periodEnd=excluded.periodEnd,
               decision=excluded.decision, reason=excluded.reason,
               currentRate=excluded.currentRate, targetRate=excluded.targetRate,
               metricsJson=excluded.metricsJson""",
        (
            settings.shop_id, settings.marketplace_id, ebay_id, now, start_day, end_day,
            decision, reason, format(current, "f") if current is not None else None,
            format(target, "f") if target is not None else None,
            json.dumps(serializable, sort_keys=True),
        ),
    )


def run_ads_automation(
    settings: AdsAutomationSettings,
    *,
    now: datetime | None = None,
    database: str | Path = DATABASE,
    apply_rate=None,
) -> dict:
    """Evaluate one marketplace once and apply only bounded, profitable changes."""

    if not settings.enabled:
        return {"status": "disabled", "evaluated": 0, "changed": 0, "errors": 0}
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    timestamp = int(moment.timestamp())
    end = last_completed_civil_day(settings.marketplace_id, moment)
    start = end - timedelta(days=settings.review_window_days - 1)
    run_day = end.isoformat()
    ensure_ads_automation_schema(database)
    initialize_performance_collection(database)
    with connect_database(database) as conn:
        existing = conn.execute(
            """SELECT status, updated FROM ebayAdsAutomationRuns
               WHERE shopId=? AND marketplaceId=? AND day=?""",
            (settings.shop_id, settings.marketplace_id, run_day),
        ).fetchone()
        if existing and str(existing[0]) == "completed":
            return {"status": "already_completed", "evaluated": 0, "changed": 0, "errors": 0}
        if existing and str(existing[0]) in {"running", "partial"} and int(existing[1]) > timestamp - 3600:
            return {"status": "deferred", "evaluated": 0, "changed": 0, "errors": 0}
        conn.execute(
            """INSERT INTO ebayAdsAutomationRuns
                   (shopId, marketplaceId, day, status, updated)
               VALUES (?, ?, ?, 'running', ?)
               ON CONFLICT(shopId, marketplaceId, day) DO UPDATE SET
                   status='running', updated=excluded.updated""",
            (settings.shop_id, settings.marketplace_id, run_day, timestamp),
        )
        rows = conn.execute(
            """SELECT listing.ebayId, listing.currentPrice, listing.currency,
                      listing.availableQuantity, product.price, product.quantity,
                      rate.advertisingRate, rate.source, rate.updated
               FROM ebayDiscoveredListings listing
               LEFT JOIN products product ON product.id=listing.productId
               LEFT JOIN ebayListingAdvertisingRates rate
                 ON rate.shopId=listing.shopId AND rate.ebayId=listing.ebayId
               WHERE listing.shopId=? AND listing.marketplaceId=?
                 AND listing.remoteState='active'
                 AND listing.linkStatus NOT IN ('conflict','ignored')
               ORDER BY listing.ebayId""",
            (settings.shop_id, settings.marketplace_id),
        ).fetchall()
        metrics_by_listing = _marketplace_metrics(
            conn, settings.shop_id, start.isoformat(), end.isoformat()
        )
        latest_changes = {
            str(ebay_id): int(changed_at)
            for ebay_id, changed_at in conn.execute(
                """SELECT ebayId, MAX(changedAt) FROM ebayAdsAutomationChanges
                   WHERE shopId=? GROUP BY ebayId""",
                (settings.shop_id,),
            )
            if changed_at is not None
        }
    profit = get_marketplace_profit_settings(
        settings.shop_id, settings.marketplace_id, fallback_to_shop=True, database=database
    )
    if profit is None:
        raise ListingContractError("profit settings are required for Ads automation")
    if apply_rate is None:
        from projects.seller_workspace.services.ebay.service import apply_listing_advertising_rate
        apply_rate = apply_listing_advertising_rate

    evaluated = changed = errors = 0
    states = []
    change_rows = []
    minimum_coverage_days = max(1, int(settings.review_window_days * float(MIN_COVERAGE)))
    for row in rows:
        ebay_id = str(row[0])
        source = str(row[7] or "")
        if source == "listing_override":
            continue
        current = _number(row[6]) if row[6] not in {None, ""} else profit.default_advertising_rate
        target = current
        decision, reason = "hold", "no_threshold_met"
        metrics = metrics_by_listing.get(ebay_id, {
            "impressions": Decimal(0), "views": Decimal(0),
            "unitsSold": Decimal(0), "adSpend": Decimal(0),
            "coverageDays": {},
        })
        latest_change = latest_changes.get(ebay_id)
        evaluated += 1
        coverage = metrics["coverageDays"]
        if min(coverage.get("impressions", 0), coverage.get("views", 0), coverage.get("units_sold", 0)) < minimum_coverage_days:
            reason = "insufficient_coverage"
        elif latest_change and timestamp - int(latest_change) < settings.cooldown_days * 86400:
            reason = "cooldown"
        elif (
            (row[3] is not None and int(row[3]) <= 0)
            or (row[5] is not None and int(row[5]) <= 0)
        ):
            if current > profit.default_advertising_rate:
                target = max(profit.default_advertising_rate, current - settings.step_rate)
                decision, reason = "decrease", "out_of_stock"
            else:
                reason = "out_of_stock_at_baseline"
        else:
            impressions = metrics["impressions"]
            views = metrics["views"]
            sales = metrics["unitsSold"]
            if current > profit.default_advertising_rate and sales == 0 and (
                impressions >= HIGH_IMPRESSIONS_WITHOUT_SALE or views >= HIGH_VIEWS_WITHOUT_SALE
            ):
                target = max(profit.default_advertising_rate, current - settings.step_rate)
                decision, reason = "decrease", "high_exposure_without_sale"
            elif sales >= 1 and impressions >= MIN_IMPRESSIONS_TO_GROW and views >= MIN_VIEWS_TO_GROW:
                conversion = sales / views if views else Decimal(0)
                candidate = min(profit.maximum_advertising_rate, current + settings.step_rate)
                estimate = estimate_profit(row[4], row[1], str(row[2] or ""), profit, advertising_rate=candidate)
                if conversion < MIN_CONVERSION_TO_GROW:
                    reason = "conversion_below_threshold"
                elif candidate <= current:
                    reason = "maximum_rate_reached"
                elif not estimate.get("available") or not estimate.get("meetsMinimumNetMargin"):
                    reason = "profit_guardrail"
                else:
                    target = candidate
                    decision, reason = "increase", "proven_conversion_with_margin"
        if target != current and changed >= MAX_CHANGES_PER_RUN:
            decision, reason, target = "hold", "daily_change_limit", current
        if target != current:
            try:
                apply_rate(
                    settings.shop_id, ebay_id, advertising_rate=format(target, "f"),
                    automation=True, database=database,
                )
                changed += 1
                change_rows.append((
                    settings.shop_id, settings.marketplace_id, ebay_id,
                    format(current, "f"), format(target, "f"), reason,
                    json.dumps({key: format(value, "f") if isinstance(value, Decimal) else value for key, value in metrics.items()}, sort_keys=True),
                    timestamp,
                ))
            except Exception as exc:
                errors += 1
                decision, reason, target = "error", str(exc)[:500], current
        states.append((ebay_id, decision, reason, current, target, metrics))
    status = "completed" if errors == 0 else "partial"
    with connect_database(database) as conn:
        for ebay_id, decision, reason, current, target, metrics in states:
            _state(
                conn, settings, ebay_id, now=timestamp, start_day=start.isoformat(),
                end_day=end.isoformat(), decision=decision, reason=reason,
                current=current, target=target, metrics=metrics,
            )
        conn.executemany(
            """INSERT INTO ebayAdsAutomationChanges
                   (shopId, marketplaceId, ebayId, previousRate, newRate,
                    reason, metricsJson, changedAt)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            change_rows,
        )
        conn.execute(
            """UPDATE ebayAdsAutomationRuns
               SET status=?, evaluated=?, changed=?, errors=?, detailsJson=?, updated=?
               WHERE shopId=? AND marketplaceId=? AND day=?""",
            (
                status, evaluated, changed, errors,
                json.dumps({"periodStart": start.isoformat(), "periodEnd": end.isoformat()}),
                timestamp, settings.shop_id, settings.marketplace_id, run_day,
            ),
        )
    return {"status": status, "evaluated": evaluated, "changed": changed, "errors": errors}


def run_due_ads_automation(
    *, now: datetime | None = None, database: str | Path = DATABASE
) -> list[dict]:
    moment = now or datetime.now(timezone.utc)
    results = []
    for settings in list_enabled_ads_automation_settings(database=database):
        result = run_ads_automation(settings, now=moment, database=database)
        results.append({"shopId": settings.shop_id, "marketplaceId": settings.marketplace_id, **result})
    return results
