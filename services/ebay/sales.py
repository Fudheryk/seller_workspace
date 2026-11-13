from __future__ import annotations

import calendar
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, connect_database


class SalesError(ValueError):
    pass


def _decimal(value: object) -> Decimal:
    try:
        return Decimal(str(value or "0"))
    except InvalidOperation:
        return Decimal("0")


def _integer(value: object) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _money(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.01")), "f")


def _table_exists(conn, name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type IN ('table', 'view') AND name=?",
        (name,),
    ).fetchone() is not None


def _shop_names(conn, shop_ids: tuple[int, ...]) -> dict[int, str]:
    placeholders = ",".join("?" for _ in shop_ids)
    names = {shop_id: f"Shop #{shop_id}" for shop_id in shop_ids}
    if not _table_exists(conn, "shopParameters"):
        return names
    columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(shopParameters)")}
    if "name" not in columns:
        return names
    for shop_id, name in conn.execute(
        f"SELECT shopId, name FROM shopParameters WHERE shopId IN ({placeholders})",
        shop_ids,
    ):
        label = str(name or "").strip()
        if label and not label.upper().endswith("UNDEFINED"):
            names[int(shop_id)] = label
    return names


def _line_status(cancel_state: str, payment_status: str, fulfillment_status: str, refund: str) -> str:
    if "CANCEL" in cancel_state.upper():
        return "cancelled"
    if (refund.strip() and _decimal(refund) > 0) or "REFUND" in payment_status.upper():
        return "refunded"
    if fulfillment_status.upper() == "FULFILLED":
        return "fulfilled"
    if payment_status.upper() == "PAID":
        return "paid"
    return "pending"


def list_month_sales(
    authorized_shop_ids: tuple[int, ...] | list[int],
    *,
    shop_id: int,
    marketplace_id: str = "",
    year: int | None = None,
    month: int | None = None,
    limit: int = 200,
    offset: int = 0,
    now: datetime | None = None,
    database: str | Path = DATABASE,
) -> dict:
    """Return one UTC calendar month of stored order lines for authorized shops."""

    allowed = tuple(sorted({int(value) for value in authorized_shop_ids if int(value) > 0}))
    if not allowed:
        raise SalesError("no shop is available")
    if isinstance(shop_id, bool) or not isinstance(shop_id, int) or shop_id <= 0:
        raise SalesError("shop is required")
    if shop_id not in allowed:
        raise SalesError("shop is not available to this user")
    if isinstance(limit, bool) or not 1 <= int(limit) <= 500:
        raise SalesError("limit must be between 1 and 500")
    if isinstance(offset, bool) or int(offset) < 0:
        raise SalesError("offset cannot be negative")

    current = now or datetime.now(timezone.utc)
    selected_year = int(year if year is not None else current.year)
    selected_month = int(month if month is not None else current.month)
    if not 2000 <= selected_year <= 2100:
        raise SalesError("year must be between 2000 and 2100")
    if not 1 <= selected_month <= 12:
        raise SalesError("month must be between 1 and 12")
    market = str(marketplace_id or "").strip().upper()
    if market and (len(market) > 40 or not market.replace("_", "").isalnum()):
        raise SalesError("invalid marketplace")

    start_day = f"{selected_year:04d}-{selected_month:02d}-01"
    last_day = calendar.monthrange(selected_year, selected_month)[1]
    end_day = f"{selected_year:04d}-{selected_month:02d}-{last_day:02d}"
    next_year = selected_year + (1 if selected_month == 12 else 0)
    next_month = 1 if selected_month == 12 else selected_month + 1
    exclusive_end = f"{next_year:04d}-{next_month:02d}-01"
    selected_shops = (shop_id,)

    with connect_database(database) as conn:
        shop_names = _shop_names(conn, allowed)
        shops = [
            {"shopId": value, "name": shop_names[value], "label": f"Shop #{value} · {shop_names[value]}"}
            for value in allowed
        ]
        selected_placeholders = ",".join("?" for _ in selected_shops)
        marketplaces = []
        if _table_exists(conn, "ebayDiscoveredListings"):
            marketplaces = [
                {"marketplaceId": str(row[0]), "listingCount": int(row[1])}
                for row in conn.execute(
                    f"""
                    SELECT marketplaceId, COUNT(*)
                    FROM ebayDiscoveredListings
                    WHERE shopId IN ({selected_placeholders})
                      AND remoteState='active' AND marketplaceId<>''
                    GROUP BY marketplaceId ORDER BY marketplaceId
                    """,
                    selected_shops,
                )
            ]

        available_years = {current.year}
        if _table_exists(conn, "ebayOrderLines"):
            available_years.update(
                int(row[0]) for row in conn.execute(
                    """
                    SELECT DISTINCT CAST(substr(utcDay, 1, 4) AS INTEGER)
                    FROM ebayOrderLines
                    WHERE shopId=? AND length(utcDay)>=4
                    """,
                    (shop_id,),
                )
                if int(row[0] or 0) > 0
            )
        if not _table_exists(conn, "ebayOrderLines"):
            raw_rows = []
        else:
            conditions = [
                f"line.shopId IN ({selected_placeholders})",
                "line.utcDay>=?",
                "line.utcDay<?",
            ]
            params: list[object] = [*selected_shops, start_day, exclusive_end]
            if market:
                conditions.append("line.marketplaceId=?")
                params.append(market)
            joins = ""
            title = "NULL"
            image = "''"
            sku = "''"
            ad_value = "NULL"
            ad_quality = "''"
            fee_metric_value = "NULL"
            fee_metric_quality = "''"
            refund_metric_value = "NULL"
            refund_metric_quality = "''"
            if _table_exists(conn, "ebayDiscoveredListings"):
                joins += (
                    " LEFT JOIN ebayDiscoveredListings discovered"
                    " ON discovered.shopId=line.shopId AND discovered.ebayId=line.ebayId"
                )
                title = "NULLIF(discovered.title, '')"
                image = "COALESCE(discovered.imageUrl, '')"
                sku = "COALESCE(discovered.sku, '')"
            if _table_exists(conn, "listings") and _table_exists(conn, "products"):
                joins += (
                    " LEFT JOIN (SELECT shopId, CAST(ebayId AS TEXT) AS ebayId,"
                    " MAX(productId) AS productId FROM listings GROUP BY shopId, CAST(ebayId AS TEXT)) listing"
                    " ON listing.shopId=line.shopId AND listing.ebayId=line.ebayId"
                    " LEFT JOIN products product ON product.id=listing.productId"
                )
                title = f"COALESCE({title}, NULLIF(product.title, ''))"
            if _table_exists(conn, "ebayListingDailyMetricsVertical"):
                for alias, metric in (
                    ("adMetric", "ad_spend"),
                    ("feeMetric", "selling_fee"),
                    ("refundMetric", "refund_amount"),
                ):
                    joins += (
                        f" LEFT JOIN ebayListingDailyMetricsVertical {alias}"
                        f" ON {alias}.shopId=line.shopId AND {alias}.ebayId=line.ebayId"
                        f" AND {alias}.day=line.utcDay AND {alias}.metric='{metric}'"
                    )
                ad_value = "adMetric.value"
                ad_quality = "COALESCE(adMetric.quality, '')"
                fee_metric_value = "feeMetric.value"
                fee_metric_quality = "COALESCE(feeMetric.quality, '')"
                refund_metric_value = "refundMetric.value"
                refund_metric_quality = "COALESCE(refundMetric.quality, '')"
            order_columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(ebayOrderLines)")}
            discount_column = "line.discountAmount" if "discountAmount" in order_columns else "''"
            promotion_column = "line.promotionCount" if "promotionCount" in order_columns else "0"
            raw_rows = conn.execute(
                f"""
                SELECT line.shopId, line.orderId, line.lineItemId, line.ebayId,
                       line.marketplaceId, line.creationDate, line.utcDay,
                       line.quantity, line.amount, line.currency,
                       line.orderFulfillmentStatus, line.orderPaymentStatus,
                       line.cancelState, line.refundAmount, line.refundedQuantity,
                       line.marketplaceFee, line.effectiveQuantity, line.effectiveAmount,
                       line.syncedAt, {title}, {image}, {sku},
                       {discount_column}, {promotion_column},
                       {ad_value}, {ad_quality},
                       {fee_metric_value}, {fee_metric_quality},
                       {refund_metric_value}, {refund_metric_quality}
                FROM ebayOrderLines line{joins}
                WHERE {' AND '.join(conditions)}
                ORDER BY line.creationDate DESC, line.utcDay DESC,
                         line.orderId DESC, line.lineItemId ASC
                """,
                params,
            ).fetchall()

        ad_spend = None
        ad_spend_cells = 0
        ad_spend_last_day = ""
        if _table_exists(conn, "ebayListingDailyMetricsVertical"):
            metric_conditions = [
                "metric.shopId=?", "metric.day>=?", "metric.day<?",
                "metric.metric='ad_spend'", "metric.quality='observed'",
                "metric.value IS NOT NULL",
            ]
            metric_params: list[object] = [shop_id, start_day, exclusive_end]
            metric_join = ""
            if market and _table_exists(conn, "ebayDiscoveredListings"):
                metric_join = (
                    " JOIN ebayDiscoveredListings discoveredMetric"
                    " ON discoveredMetric.shopId=metric.shopId"
                    " AND discoveredMetric.ebayId=metric.ebayId"
                )
                metric_conditions.append("discoveredMetric.marketplaceId=?")
                metric_params.append(market)
            metric_row = conn.execute(
                f"""
                SELECT COUNT(*), COALESCE(SUM(CAST(metric.value AS REAL)), 0),
                       COALESCE(MAX(metric.day), '')
                FROM ebayListingDailyMetricsVertical metric{metric_join}
                WHERE {' AND '.join(metric_conditions)}
                """,
                metric_params,
            ).fetchone()
            ad_spend_cells = int(metric_row[0] or 0)
            if ad_spend_cells:
                ad_spend = Decimal(str(metric_row[1] or 0))
                ad_spend_last_day = str(metric_row[2] or "")

    currency_totals: dict[str, dict] = {}
    order_ids: set[tuple[int, str]] = set()
    rows = []
    for raw in raw_rows:
        (
            row_shop, order_id, line_id, ebay_id, row_market, creation_date, utc_day,
            quantity, amount, currency, fulfillment, payment, cancel_state,
            refund_amount, refunded_quantity, marketplace_fee, effective_quantity,
            effective_amount, synced_at, title, image_url, sku, discount_amount,
            promotion_count, ad_spend_value, ad_spend_quality,
            fee_metric_value, fee_metric_quality,
            refund_metric_value, refund_metric_quality,
        ) = raw
        resolved_fee = marketplace_fee
        fee_source = "order" if str(resolved_fee or "").strip() else ""
        if (
            not str(resolved_fee or "").strip()
            and str(fee_metric_quality or "") == "observed"
            and fee_metric_value is not None
        ):
            resolved_fee = fee_metric_value
            fee_source = "metric"
        if not str(resolved_fee or "").strip():
            resolved_fee = "0"
            fee_source = "api_absent_zero"
        resolved_refund = refund_amount
        if (
            not str(resolved_refund or "").strip()
            and str(refund_metric_quality or "") == "observed"
            and refund_metric_value is not None
        ):
            resolved_refund = refund_metric_value
        resolved_ad_spend = (
            ad_spend_value
            if str(ad_spend_quality or "") == "observed" and ad_spend_value is not None
            else None
        )
        currency_code = str(currency or "").strip().upper() or "—"
        order_ids.add((int(row_shop), str(order_id)))
        totals = currency_totals.setdefault(currency_code, {
            "currency": currency_code,
            "grossAmount": Decimal("0"),
            "netAmount": Decimal("0"),
            "refundAmount": Decimal("0"),
            "marketplaceFee": Decimal("0"),
            "discountAmount": Decimal("0"),
            "promotionOrders": set(),
            "refundKnownLines": 0,
            "feeKnownLines": 0,
            "feeObservedLines": 0,
            "feeAbsentZeroLines": 0,
            "lineCount": 0,
        })
        totals["lineCount"] += 1
        totals["grossAmount"] += _decimal(amount)
        totals["netAmount"] += _decimal(effective_amount)
        if str(resolved_refund or "").strip():
            totals["refundAmount"] += _decimal(resolved_refund)
            totals["refundKnownLines"] += 1
        if str(resolved_fee or "").strip():
            totals["marketplaceFee"] += _decimal(resolved_fee)
            totals["feeKnownLines"] += 1
            if fee_source == "api_absent_zero":
                totals["feeAbsentZeroLines"] += 1
            else:
                totals["feeObservedLines"] += 1
        if str(discount_amount or "").strip():
            totals["discountAmount"] += _decimal(discount_amount)
        if _integer(promotion_count) > 0:
            totals["promotionOrders"].add((int(row_shop), str(order_id)))
        rows.append({
            "shopId": int(row_shop),
            "shopName": shop_names.get(int(row_shop), f"Shop #{row_shop}"),
            "orderId": str(order_id),
            "lineItemId": str(line_id),
            "ebayId": str(ebay_id),
            "marketplaceId": str(row_market or ""),
            "creationDate": str(creation_date or ""),
            "utcDay": str(utc_day),
            "quantity": _integer(quantity),
            "amount": _money(_decimal(amount)),
            "currency": currency_code,
            "fulfillmentStatus": str(fulfillment or ""),
            "paymentStatus": str(payment or ""),
            "cancelState": str(cancel_state or ""),
            "refundAmount": _money(_decimal(resolved_refund)) if str(resolved_refund or "").strip() else None,
            "refundState": "observed" if str(resolved_refund or "").strip() else "missing",
            "refundedQuantity": _integer(refunded_quantity) if str(refunded_quantity or "").strip() else None,
            "marketplaceFee": _money(_decimal(resolved_fee)) if str(resolved_fee or "").strip() else None,
            "marketplaceFeeState": (
                "api_absent_zero" if fee_source == "api_absent_zero" else "observed"
            ),
            "advertisingFee": _money(_decimal(resolved_ad_spend)) if resolved_ad_spend is not None else None,
            "advertisingFeeState": "observed" if resolved_ad_spend is not None else "missing",
            "advertisingFeeScope": "listing_day" if resolved_ad_spend is not None else "",
            "discountAmount": _money(_decimal(discount_amount)) if str(discount_amount or "").strip() else None,
            "promotionCount": _integer(promotion_count),
            "effectiveQuantity": _integer(effective_quantity),
            "effectiveAmount": _money(_decimal(effective_amount)),
            "syncedAt": int(synced_at),
            "title": str(title or "").strip() or f"Annonce {ebay_id}",
            "imageUrl": str(image_url or ""),
            "sku": str(sku or ""),
            "status": _line_status(
                str(cancel_state or ""), str(payment or ""),
                str(fulfillment or ""), str(refund_amount or ""),
            ),
        })

    totals_payload = []
    for currency_code in sorted(currency_totals):
        item = currency_totals[currency_code]
        currency_ad_spend = ad_spend if len(currency_totals) == 1 else None
        fee_complete = item["feeKnownLines"] == item["lineCount"]
        net_amount = item["netAmount"] - item["marketplaceFee"] - (currency_ad_spend or Decimal("0"))
        totals_payload.append({
            "currency": currency_code,
            "grossAmount": _money(item["grossAmount"]),
            "afterRefundsAndDiscounts": _money(item["netAmount"]),
            "netAmount": _money(net_amount),
            "netComplete": fee_complete and currency_ad_spend is not None,
            "refundAmount": (
                _money(item["refundAmount"]) if item["refundKnownLines"] else None
            ),
            "marketplaceFee": (
                _money(item["marketplaceFee"]) if item["feeKnownLines"] else None
            ),
            "advertisingFee": _money(currency_ad_spend) if currency_ad_spend is not None else None,
            "advertisingFeeLastDay": ad_spend_last_day if currency_ad_spend is not None else "",
            "couponAmount": _money(item["discountAmount"]) if item["promotionOrders"] else None,
            "couponUses": len(item["promotionOrders"]),
            "refundCoverage": {"known": item["refundKnownLines"], "total": item["lineCount"]},
            "feeCoverage": {"known": item["feeKnownLines"], "total": item["lineCount"]},
            "feeObservedLines": item["feeObservedLines"],
            "feeAbsentZeroLines": item["feeAbsentZeroLines"],
        })
    total = len(rows)
    page_rows = rows[int(offset):int(offset) + int(limit)]
    return {
        "period": {
            "year": selected_year,
            "month": selected_month,
            "startDay": start_day,
            "endDay": end_day,
            "timeBasis": "UTC",
        },
        "shops": shops,
        "selectedShopId": shop_id,
        "marketplaces": marketplaces,
        "selectedMarketplaceId": market,
        "availableYears": sorted(available_years, reverse=True),
        "summary": {
            "orders": len(order_ids),
            "lines": total,
            "unitsOrdered": sum(_integer(row[7]) for row in raw_rows),
            "unitsNet": sum(_integer(row[16]) for row in raw_rows),
            "currencies": totals_payload,
        },
        "rows": page_rows,
        "pagination": {
            "limit": int(limit),
            "offset": int(offset),
            "total": total,
            "hasMore": int(offset) + len(page_rows) < total,
        },
    }
