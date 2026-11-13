#!/usr/bin/env python3
"""Read-only diagnostic for one eBay listing and its price periods."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from projects.seller_workspace.core.database import DATABASE


def _decimal(value: object) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _number(value: Decimal | None, places: str = "0.01") -> float | None:
    if value is None:
        return None
    return float(value.quantize(Decimal(places)))


def _percent_change(current: Decimal | None, previous: Decimal | None) -> float | None:
    if current is None or previous in (None, Decimal("0")):
        return None
    return _number((current - previous) * Decimal("100") / previous, "0.1")


def _connect_read_only(database: str | Path) -> sqlite3.Connection:
    path = Path(database).resolve()
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _listing_row(conn: sqlite3.Connection, ebay_id: str, shop_id: int | None) -> sqlite3.Row:
    params: list[object] = [str(ebay_id)]
    shop_filter = ""
    if shop_id is not None:
        shop_filter = " AND l.shopId=?"
        params.append(int(shop_id))
    rows = conn.execute(
        f"""
        SELECT l.shopId, l.productId, CAST(l.ebayId AS TEXT) AS ebayId,
               l.pricingMode, l.pricingValue, l.pricingManaged,
               p.title, p.reference, p.url, p.price AS supplierPrice,
               p.quantity AS supplierQuantity, p.online AS supplierOnline,
               d.marketplaceId, d.currency, d.currentPrice,
               d.availableQuantity, d.remoteState
          FROM listings l
          JOIN products p ON p.id=l.productId
          LEFT JOIN ebayDiscoveredListings d
            ON d.shopId=l.shopId AND d.ebayId=CAST(l.ebayId AS TEXT)
         WHERE CAST(l.ebayId AS TEXT)=?{shop_filter}
         ORDER BY l.shopId
        """,
        params,
    ).fetchall()
    if not rows:
        raise ValueError(f"eBay listing {ebay_id} was not found")
    if len(rows) > 1 and shop_id is None:
        shops = ", ".join(str(row["shopId"]) for row in rows)
        raise ValueError(f"eBay listing {ebay_id} exists in several shops ({shops}); use --shop")
    return rows[0]


def _price_periods(rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    known_prices = [
        (str(row["day"]), _decimal(row["salePriceValue"]))
        for row in rows
        if _decimal(row["salePriceValue"]) is not None
    ]
    if not known_prices:
        return []

    boundaries: list[tuple[str, Decimal]] = []
    for day, price in known_prices:
        assert price is not None
        if not boundaries or boundaries[-1][1] != price:
            boundaries.append((day, price))

    periods: list[dict[str, Any]] = []
    for index, (start, price) in enumerate(boundaries):
        next_start = boundaries[index + 1][0] if index + 1 < len(boundaries) else None
        selected = [
            row for row in rows
            if str(row["day"]) >= start and (next_start is None or str(row["day"]) < next_start)
        ]
        traffic = [
            row for row in selected
            if row["totalImpressionsValue"] is not None or row["viewsValue"] is not None
        ]
        impression_days = sum(row["totalImpressionsValue"] is not None for row in selected)
        view_days = sum(row["viewsValue"] is not None for row in selected)
        impressions = sum(int(row["totalImpressionsValue"] or 0) for row in selected)
        search_store = sum(int(row["impressionsValue"] or 0) for row in selected)
        views = sum(int(row["viewsValue"] or 0) for row in selected)
        units = sum(int(row["unitsSoldValue"] or 0) for row in selected)
        impression_rate = Decimal(impressions) / Decimal(impression_days) if impression_days else None
        view_rate = Decimal(views) / Decimal(view_days) if view_days else None
        ctr = Decimal(views) * Decimal("100") / Decimal(impressions) if impressions else None
        period: dict[str, Any] = {
            "price": _number(price),
            "startDay": start,
            "endDay": str(selected[-1]["day"]) if selected else start,
            "days": len(selected),
            "trafficDays": len(traffic),
            "impressionDays": impression_days,
            "viewDays": view_days,
            "totalImpressions": impressions,
            "searchStoreImpressions": search_store,
            "views": views,
            "unitsSold": units,
            "impressionsPerObservedDay": _number(impression_rate),
            "viewsPerObservedDay": _number(view_rate, "0.001"),
            "viewRatePct": _number(ctr, "0.001"),
            "comparisonWithPrevious": None,
        }
        if periods:
            previous = periods[-1]
            previous_price = _decimal(previous["price"])
            period["comparisonWithPrevious"] = {
                "priceChangePct": _percent_change(price, previous_price),
                "impressionsPerDayChangePct": _percent_change(
                    impression_rate, _decimal(previous["impressionsPerObservedDay"])
                ),
                "viewsPerDayChangePct": _percent_change(
                    view_rate, _decimal(previous["viewsPerObservedDay"])
                ),
                "viewRatePointChange": _number(
                    (ctr or Decimal("0")) - _decimal(previous["viewRatePct"]), "0.001"
                ) if previous["viewRatePct"] is not None else None,
            }
        periods.append(period)
    return periods


def analyze_listing(
    ebay_id: str,
    *,
    database: str | Path = DATABASE,
    shop_id: int | None = None,
    days: int = 90,
    end_day: str | None = None,
) -> dict[str, Any]:
    if days < 1:
        raise ValueError("days must be positive")
    last = date.fromisoformat(end_day) if end_day else date.today() - timedelta(days=1)
    first = last - timedelta(days=days - 1)

    with _connect_read_only(database) as conn:
        listing = _listing_row(conn, str(ebay_id), shop_id)
        metrics = conn.execute(
            """
            SELECT day, salePriceValue, totalImpressionsValue, impressionsValue,
                   viewsValue, unitsSoldValue, salesAmountValue
              FROM ebayListingDailyMetrics
             WHERE shopId=? AND ebayId=? AND day BETWEEN ? AND ?
             ORDER BY day
            """,
            (int(listing["shopId"]), str(ebay_id), first.isoformat(), last.isoformat()),
        ).fetchall()
        settings = conn.execute(
            """
            SELECT ebayVariableFeeRate, ebayFixedFee, defaultAdvertisingRate,
                   minimumNetMargin, marginCoefficient, marginBase
              FROM ebayMarketplaceProfitSettings
             WHERE shopId=? AND marketplaceId=?
            """,
            (int(listing["shopId"]), str(listing["marketplaceId"] or "")),
        ).fetchone()
        ad_rate_row = conn.execute(
            """
            SELECT advertisingRate FROM ebayListingAdvertisingRates
             WHERE shopId=? AND ebayId=?
            """,
            (int(listing["shopId"]), str(ebay_id)),
        ).fetchone()
        tracking = conn.execute(
            """
            SELECT available, created, updated FROM trackings
             WHERE productId=? ORDER BY created DESC LIMIT 1
            """,
            (int(listing["productId"]),),
        ).fetchone()

    periods = _price_periods(metrics)
    impressions = sum(int(row["totalImpressionsValue"] or 0) for row in metrics)
    search_store = sum(int(row["impressionsValue"] or 0) for row in metrics)
    views = sum(int(row["viewsValue"] or 0) for row in metrics)
    units = sum(int(row["unitsSoldValue"] or 0) for row in metrics)
    traffic_days = sum(
        row["totalImpressionsValue"] is not None or row["viewsValue"] is not None
        for row in metrics
    )
    view_rate = Decimal(views) * Decimal("100") / Decimal(impressions) if impressions else None

    supplier_price = _decimal(listing["supplierPrice"])
    ebay_price = _decimal(listing["currentPrice"])
    economics: dict[str, Any] = {
        "supplierPrice": _number(supplier_price),
        "ebayPrice": _number(ebay_price),
        "absoluteDelta": _number(ebay_price - supplier_price) if ebay_price is not None and supplier_price is not None else None,
        "multiplier": _number(ebay_price / supplier_price, "0.001") if ebay_price is not None and supplier_price not in (None, Decimal("0")) else None,
        "estimatedNetBeforeTax": None,
        "estimatedNetPctOfSale": None,
        "managedFormulaPrice": None,
    }
    if settings and ebay_price is not None and supplier_price is not None:
        fee_rate = _decimal(settings["ebayVariableFeeRate"]) or Decimal("0")
        fixed_fee = _decimal(settings["ebayFixedFee"]) or Decimal("0")
        ad_rate = (
            _decimal(ad_rate_row["advertisingRate"])
            if ad_rate_row else _decimal(settings["defaultAdvertisingRate"])
        ) or Decimal("0")
        net = ebay_price * (Decimal("1") - fee_rate / 100 - ad_rate / 100) - fixed_fee - supplier_price
        denominator = Decimal("1") - fee_rate / 100 - ad_rate / 100
        coefficient = _decimal(settings["marginCoefficient"]) or Decimal("0")
        base = _decimal(settings["marginBase"]) or Decimal("0")
        managed = (supplier_price + coefficient * supplier_price + base + fixed_fee) / denominator
        economics.update({
            "variableFeeRatePct": _number(fee_rate),
            "advertisingRatePct": _number(ad_rate),
            "fixedFee": _number(fixed_fee),
            "minimumNetMarginPct": _number(_decimal(settings["minimumNetMargin"])),
            "estimatedNetBeforeTax": _number(net),
            "estimatedNetPctOfSale": _number(net * 100 / ebay_price, "0.1") if ebay_price else None,
            "managedFormulaPrice": _number(managed),
        })

    reasons: list[str] = []
    decision = "WATCH"
    current_available = bool(listing["supplierOnline"] and int(listing["supplierQuantity"] or 0) > 0)
    if units > 0:
        decision = "KEEP"
        reasons.append("au moins une vente a été observée")
    elif current_available and traffic_days >= 30 and impressions >= 300 and views <= 5:
        decision = "REMOVE_CANDIDATE"
        reasons.append("historique de trafic suffisant, aucune vente et cinq vues au maximum")
    else:
        reasons.append("historique encore insuffisant pour recommander un retrait")

    if len(periods) >= 2:
        latest = periods[-1]
        comparison = latest["comparisonWithPrevious"] or {}
        if latest["trafficDays"] < 7:
            reasons.append("le dernier prix a moins de sept jours de trafic observé")
        elif comparison.get("priceChangePct", 0) < 0 and latest["totalImpressions"] >= 100:
            if latest["views"] == 0:
                reasons.append("le prix inférieur a augmenté l'exposition sans générer de vue")
            elif (comparison.get("viewsPerDayChangePct") or 0) > 0:
                reasons.append("les vues quotidiennes ont progressé après la baisse de prix")

    return {
        "listing": {
            "shopId": int(listing["shopId"]),
            "ebayId": str(ebay_id),
            "marketplaceId": listing["marketplaceId"],
            "title": listing["title"],
            "reference": listing["reference"],
            "supplierUrl": listing["url"],
            "remoteState": listing["remoteState"],
            "ebayQuantity": listing["availableQuantity"],
            "supplierQuantity": listing["supplierQuantity"],
            "supplierOnline": bool(listing["supplierOnline"]),
            "pricingMode": listing["pricingMode"],
            "pricingValue": listing["pricingValue"],
            "pricingManaged": bool(listing["pricingManaged"]),
        },
        "window": {
            "startDay": first.isoformat(),
            "endDay": last.isoformat(),
            "metricRows": len(metrics),
            "trafficDays": traffic_days,
        },
        "performance": {
            "totalImpressions": impressions,
            "searchStoreImpressions": search_store,
            "views": views,
            "viewRatePct": _number(view_rate, "0.001"),
            "unitsSold": units,
            "salesAmount": _number(sum((_decimal(row["salesAmountValue"]) or Decimal("0")) for row in metrics)),
        },
        "economics": economics,
        "availability": {
            "currentlyAvailable": current_available,
            "latestTrackingAvailable": bool(tracking["available"]) if tracking else None,
            "latestTrackingSince": (
                datetime.fromtimestamp(int(tracking["created"])).astimezone().isoformat()
                if tracking else None
            ),
        },
        "pricePeriods": periods,
        "recommendation": {"decision": decision, "reasons": reasons},
    }


def _format_human(report: dict[str, Any]) -> str:
    listing = report["listing"]
    performance = report["performance"]
    economics = report["economics"]
    lines = [
        f"{listing['ebayId']} · shop {listing['shopId']} · {listing['marketplaceId']}",
        str(listing["title"]),
        (
            f"Performance: {performance['totalImpressions']} impressions · "
            f"{performance['views']} vues · {performance['unitsSold']} vente(s) · "
            f"taux de vue {performance['viewRatePct']} %"
        ),
        (
            f"Prix: fournisseur {economics['supplierPrice']} · eBay {economics['ebayPrice']} · "
            f"delta {economics['absoluteDelta']} · x{economics['multiplier']}"
        ),
    ]
    for period in report["pricePeriods"]:
        line = (
            f"- {period['startDay']} -> {period['endDay']}: {period['price']} · "
            f"{period['totalImpressions']} impr. ({period['impressionsPerObservedDay']}/j) · "
            f"{period['views']} vues ({period['viewsPerObservedDay']}/j) · "
            f"{period['unitsSold']} vente(s)"
        )
        comparison = period["comparisonWithPrevious"]
        if comparison:
            line += (
                f" · prix {comparison['priceChangePct']} % · "
                f"impr./j {comparison['impressionsPerDayChangePct']} % · "
                f"vues/j {comparison['viewsPerDayChangePct']} %"
            )
        lines.append(line)
    lines.append(
        f"Décision: {report['recommendation']['decision']} · "
        + "; ".join(report["recommendation"]["reasons"])
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Analyse en lecture seule les performances et changements de prix d'une annonce eBay."
    )
    parser.add_argument("ebay_id", help="Item ID eBay")
    parser.add_argument("--shop", type=int, help="Shop interne si l'Item ID est ambigu")
    parser.add_argument("--days", type=int, default=90, help="Fenêtre en jours (défaut: 90)")
    parser.add_argument("--end-day", help="Dernier jour inclus YYYY-MM-DD (défaut: hier)")
    parser.add_argument("--database", default=str(DATABASE), help="Base SQLite à lire")
    parser.add_argument("--json", action="store_true", help="Sortie JSON structurée")
    args = parser.parse_args(argv)
    try:
        report = analyze_listing(
            args.ebay_id,
            database=args.database,
            shop_id=args.shop,
            days=args.days,
            end_day=args.end_day,
        )
    except (ValueError, sqlite3.Error) as exc:
        parser.error(str(exc))
    print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else _format_human(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
