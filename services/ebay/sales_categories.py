from __future__ import annotations

import json
import math
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.request import Request, urlopen

from projects.seller_workspace.core.database import DATABASE, connect_database


class SalesCategoryError(ValueError):
    pass


DEFAULT_PERIOD_DAYS = 90
MIN_PERIOD_DAYS = 7
MAX_PERIOD_DAYS = 730

# Stable VEVOR top-level category URLs. The supplier's internal data-id is not
# used because it has changed independently from the public breadcrumb URL.
VEVOR_TOP_CATEGORIES = {
    "40001": "Appareils Électroménagers",
    "40002": "Auto et moto",
    "40003": "Salle de bain et robinetterie",
    "40004": "Matériaux de Construction",
    "40005": "Nettoyage",
    "40006": "Portes et Fenêtres",
    "40007": "Équipement électrique",
    "40008": "Revêtements de sol, carrelage et tapis",
    "40009": "Mobiliers",
    "40010": "Quincaillerie",
    "40011": "Santé et Bien-être",
    "40012": "Chauffage, Ventilation et Refroidissement",
    "40013": "Décorations de Vacances",
    "40014": "Décoration Intérieure",
    "40015": "Industriel et Scientifique",
    "40016": "Cuisine et ustensiles de cuisine",
    "40017": "Éclairage et ventilateurs de plafond",
    "40018": "Bois et Composites",
    "40019": "Instruments de musique",
    "40020": "Aménagement extérieur et terrasse",
    "40021": "Peinture",
    "40022": "Ensembles pour Aire de Jeux",
    "40023": "Plomberie",
    "40024": "Équipement de Sécurité",
    "40025": "Maison Intelligente",
    "40026": "Sports et Plein Air",
    "40027": "Stockage et organisation",
    "40028": "Outils",
    "40029": "Stores et habillages de fenêtres",
    "40030": "Vêtements de Travail",
    "40251": "Pelouse et jardin",
}

# Some live products still expose VEVOR's former hierarchy. These explicit
# mappings prevent a supplier redesign from silently changing past reports.
VEVOR_LEGACY_SUBCATEGORIES = {
    **{value: "Pelouse et jardin" for value in ("13305", "12715", "12670", "12458", "10969", "10962", "10942", "14300")},
    **{value: "Industriel et Scientifique" for value in ("10488", "10409", "10448", "10423", "11734", "14178", "11070")},
    **{value: "Plomberie" for value in ("11110", "11102", "11101", "11104", "11111", "11108")},
    "14211": "Vêtements de Travail",
    "11980": "Peinture",
    "45583": "Non classé",
    **{value: "Auto et moto" for value in ("13715", "10306", "11490", "11891", "12130", "11298", "10355")},
    "11462": "Salle de bain et robinetterie",
    **{value: "Matériaux de Construction" for value in ("11176", "11186", "11193", "11179", "12035", "11180")},
    "13968": "Santé et Bien-être",
    "10505": "Éclairage et ventilateurs de plafond",
    **{value: "Outils" for value in ("13551", "11030", "10825", "11017", "10120")},
    **{value: "Équipement électrique" for value in ("12139", "10760", "10734")},
    "14312": "Sports et Plein Air",
    "14113": "Décoration Intérieure",
    **{value: "Mobiliers" for value in ("14152", "13503")},
    **{value: "Chauffage, Ventilation et Refroidissement" for value in ("12390", "14212")},
    "14264": "Décoration Intérieure",
}

MAPPING_SCHEMA = """
CREATE TABLE IF NOT EXISTS supplierSalesCategoryMappings (
    providerId INTEGER NOT NULL,
    supplierCategoryId TEXT NOT NULL,
    family TEXT NOT NULL,
    topCategoryId TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL,
    sampleUrl TEXT NOT NULL DEFAULT '',
    refreshedAt INTEGER NOT NULL,
    error TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (providerId, supplierCategoryId)
);
CREATE INDEX IF NOT EXISTS idx_supplierSalesCategoryMappings_family
    ON supplierSalesCategoryMappings(providerId, family);
"""


def ensure_sales_category_schema(conn) -> None:
    conn.executescript(MAPPING_SCHEMA)


def supplier_category_id(url: object) -> str:
    match = re.search(r"-c_(\d+)", str(url or ""))
    return match.group(1) if match else ""


def _decimal(value: object) -> Decimal:
    try:
        return Decimal(str(value or "0"))
    except InvalidOperation:
        return Decimal("0")


def _table_exists(conn, name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type IN ('table','view') AND name=?", (name,)
    ).fetchone() is not None


def _table_columns(conn, name: str) -> set[str]:
    return {str(row[1]) for row in conn.execute(f"PRAGMA table_info({name})")}


def _parse_utc(value: object) -> float | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _fetch_vevor_family(item: tuple[str, str], timeout: float) -> tuple[str, str, str, str]:
    category_id, url = item
    if category_id in VEVOR_LEGACY_SUBCATEGORIES:
        return category_id, VEVOR_LEGACY_SUBCATEGORIES[category_id], "", "legacy"
    try:
        request = Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urlopen(request, timeout=timeout) as response:  # noqa: S310 - supplier URL comes from our DB
            body = response.read().decode("utf-8", "ignore")
        match = re.search(r'"firstCategoryId"\s*:\s*"?(4\d{4})', body)
        if not match:
            match = re.search(
                r'"categoryList"\s*:\s*\[\s*\{.*?"categoryId"\s*:\s*"?(4\d{4})',
                body,
                re.DOTALL,
            )
        top_id = match.group(1) if match else ""
        family = VEVOR_TOP_CATEGORIES.get(top_id, "")
        if not family:
            return category_id, "Non classé", top_id, "breadcrumb-unresolved"
        return category_id, family, top_id, "breadcrumb"
    except Exception as exc:  # the routine records failures without blocking other mappings
        return category_id, "Non classé", "", f"error:{type(exc).__name__}"


def refresh_supplier_category_mappings(
    *,
    provider_id: int = 1,
    force: bool = False,
    workers: int = 12,
    timeout: float = 12,
    database: str | Path = DATABASE,
) -> dict:
    """Refresh the cached supplier-subcategory to reporting-family mapping."""

    workers = max(1, min(int(workers), 24))
    with connect_database(database) as conn:
        ensure_sales_category_schema(conn)
        if not _table_exists(conn, "products"):
            return {"total": 0, "refreshed": 0, "skipped": 0, "unresolved": 0}
        relevant_product_ids: set[int] = set()
        for table in ("ebayDiscoveredListings", "listings", "ebayListingSeriesMembers"):
            if _table_exists(conn, table) and "productId" in _table_columns(conn, table):
                relevant_product_ids.update(
                    int(row[0])
                    for row in conn.execute(
                        f"SELECT DISTINCT productId FROM {table} WHERE productId IS NOT NULL"
                    )
                )
        existing = {
            str(row[0])
            for row in conn.execute(
                """SELECT supplierCategoryId FROM supplierSalesCategoryMappings
                   WHERE providerId=? AND source IN ('breadcrumb', 'legacy')""",
                (provider_id,),
            )
        }
        all_representatives: dict[str, str] = {}
        for product_id, url in conn.execute(
            "SELECT id, url FROM products WHERE providerId=? AND url<>'' ORDER BY id DESC",
            (provider_id,),
        ):
            if relevant_product_ids and int(product_id) not in relevant_product_ids:
                continue
            category_id = supplier_category_id(url)
            if category_id:
                all_representatives.setdefault(category_id, str(url))
        representatives = {
            category_id: url
            for category_id, url in all_representatives.items()
            if force or category_id not in existing
        }

    fetched = []
    with ThreadPoolExecutor(max_workers=workers) as executor:
        fetched = list(
            executor.map(
                lambda item: _fetch_vevor_family(item, timeout), representatives.items()
            )
        )
    refreshed_at = int(time.time())
    unresolved = 0
    with connect_database(database) as conn:
        ensure_sales_category_schema(conn)
        for category_id, family, top_id, source in fetched:
            if family == "Non classé":
                unresolved += 1
            error = source[6:] if source.startswith("error:") else ""
            conn.execute(
                """
                INSERT INTO supplierSalesCategoryMappings
                    (providerId, supplierCategoryId, family, topCategoryId, source,
                     sampleUrl, refreshedAt, error)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(providerId, supplierCategoryId) DO UPDATE SET
                    family=excluded.family, topCategoryId=excluded.topCategoryId,
                    source=excluded.source, sampleUrl=excluded.sampleUrl,
                    refreshedAt=excluded.refreshedAt, error=excluded.error
                """,
                (
                    provider_id,
                    category_id,
                    family,
                    top_id,
                    source,
                    representatives[category_id],
                    refreshed_at,
                    error,
                ),
            )
    return {
        "total": len(all_representatives),
        "refreshed": len(fetched),
        "skipped": len(set(all_representatives) & existing) if not force else 0,
        "unresolved": unresolved,
        "refreshedAt": refreshed_at,
    }


def _listing_product_map(conn, shop_id: int) -> dict[str, int]:
    result: dict[str, int] = {}
    if _table_exists(conn, "ebayListingSeriesMembers") and "productId" in _table_columns(conn, "ebayListingSeriesMembers"):
        for ebay_id, product_id in conn.execute(
            "SELECT ebayId, productId FROM ebayListingSeriesMembers WHERE shopId=? AND productId IS NOT NULL",
            (shop_id,),
        ):
            result[str(ebay_id)] = int(product_id)
    if _table_exists(conn, "listings") and "productId" in _table_columns(conn, "listings"):
        for ebay_id, product_id in conn.execute(
            "SELECT ebayId, productId FROM listings WHERE shopId=?", (shop_id,)
        ):
            result[str(ebay_id)] = int(product_id)
    if _table_exists(conn, "ebayDiscoveredListings") and "productId" in _table_columns(conn, "ebayDiscoveredListings"):
        for ebay_id, product_id in conn.execute(
            "SELECT ebayId, productId FROM ebayDiscoveredListings WHERE shopId=? AND productId IS NOT NULL",
            (shop_id,),
        ):
            result[str(ebay_id)] = int(product_id)
    return result


def _recommendation(row: dict) -> tuple[str, str]:
    units = row["units"]
    index = row["performanceIndex"]
    if units >= 5 and index >= 1.5:
        return "Renforcer", "Surperformance confirmée par au moins 5 ventes."
    if units >= 5 and index >= 1.15:
        return "Ajouter progressivement", "Demande supérieure à la part d’exposition."
    if units >= 3 and index >= 1.5:
        return "Tester davantage", "Signal fort, mais échantillon encore limité."
    if units >= 3 and 0.85 <= index <= 1.15:
        return "Maintenir", "Ventes proportionnelles à l’exposition."
    if units >= 3 and index < 0.85:
        return "Être sélectif", "La catégorie vend moins que son poids dans le catalogue."
    if units == 0 and row["exposureSharePct"] >= 1:
        return "Ne pas renforcer", "Aucune vente malgré une exposition significative."
    return "Échantillon insuffisant", "Trop peu de ventes pour conclure."


def analyze_sales_categories(
    authorized_shop_ids: tuple[int, ...] | list[int],
    *,
    shop_id: int,
    days: int = DEFAULT_PERIOD_DAYS,
    marketplace_id: str = "",
    today: date | None = None,
    database: str | Path = DATABASE,
) -> dict:
    allowed = tuple(sorted({int(value) for value in authorized_shop_ids if int(value) > 0}))
    if shop_id not in allowed:
        raise SalesCategoryError("shop is not available to this user")
    if isinstance(days, bool) or not MIN_PERIOD_DAYS <= int(days) <= MAX_PERIOD_DAYS:
        raise SalesCategoryError(f"days must be between {MIN_PERIOD_DAYS} and {MAX_PERIOD_DAYS}")
    market = str(marketplace_id or "").strip().upper()
    if market and (len(market) > 40 or not market.replace("_", "").isalnum()):
        raise SalesCategoryError("invalid marketplace")

    end_day = today or datetime.now(timezone.utc).date()
    start_day = end_day - timedelta(days=int(days) - 1)
    start_ts = datetime.combine(start_day, datetime.min.time(), timezone.utc).timestamp()
    exclusive_end_ts = datetime.combine(end_day + timedelta(days=1), datetime.min.time(), timezone.utc).timestamp()
    stats: dict[str, dict] = {}

    def bucket(family: str) -> dict:
        return stats.setdefault(
            family,
            {"category": family, "units": Decimal("0"), "salesLines": 0, "activeListings": 0, "listingDays": 0.0},
        )

    with connect_database(database) as conn:
        ensure_sales_category_schema(conn)
        listing_products = _listing_product_map(conn, shop_id)
        mappings = {
            str(category_id): str(family)
            for category_id, family in conn.execute(
                "SELECT supplierCategoryId, family FROM supplierSalesCategoryMappings WHERE providerId=1"
            )
        }
        mappings.update(VEVOR_LEGACY_SUBCATEGORIES)
        products = {
            int(product_id): supplier_category_id(url)
            for product_id, url in conn.execute("SELECT id, url FROM products")
        } if _table_exists(conn, "products") and {"id", "url"} <= _table_columns(conn, "products") else {}

        def family_for(product_id: int | None) -> str:
            category_id = products.get(int(product_id)) if product_id is not None else ""
            return mappings.get(category_id, "Non classé")

        marketplaces = []
        has_discovered = _table_exists(conn, "ebayDiscoveredListings")
        discovered_has_product = has_discovered and "productId" in _table_columns(conn, "ebayDiscoveredListings")
        if has_discovered:
            marketplaces = [
                {"marketplaceId": str(row[0]), "listingCount": int(row[1])}
                for row in conn.execute(
                    """SELECT marketplaceId, COUNT(*) FROM ebayDiscoveredListings
                       WHERE shopId=? AND remoteState='active' AND marketplaceId<>''
                       GROUP BY marketplaceId ORDER BY marketplaceId""",
                    (shop_id,),
                )
            ]

        if _table_exists(conn, "ebayOrderLines"):
            conditions = ["shopId=?", "utcDay>=?", "utcDay<=?"]
            params: list[object] = [shop_id, start_day.isoformat(), end_day.isoformat()]
            if market:
                conditions.append("marketplaceId=?")
                params.append(market)
            for ebay_id, quantity, amount in conn.execute(
                f"SELECT ebayId, effectiveQuantity, effectiveAmount FROM ebayOrderLines WHERE {' AND '.join(conditions)}",
                params,
            ):
                effective_quantity = _decimal(quantity)
                if effective_quantity <= 0 or _decimal(amount) <= 0:
                    continue
                row = bucket(family_for(listing_products.get(str(ebay_id))))
                row["units"] += effective_quantity
                row["salesLines"] += 1

        if discovered_has_product:
            conditions = ["shopId=?", "remoteState='active'", "productId IS NOT NULL"]
            params = [shop_id]
            if market:
                conditions.append("marketplaceId=?")
                params.append(market)
            for product_id, in conn.execute(
                f"SELECT productId FROM ebayDiscoveredListings WHERE {' AND '.join(conditions)}", params
            ):
                bucket(family_for(product_id))["activeListings"] += 1

        ended: dict[str, int] = {}
        if _table_exists(conn, "ebayListingSeriesMembers"):
            ended = {
                str(ebay_id): int(ended_at)
                for ebay_id, ended_at in conn.execute(
                    "SELECT ebayId, endedAt FROM ebayListingSeriesMembers WHERE shopId=? AND endedAt IS NOT NULL",
                    (shop_id,),
                )
            }
        unresolved_exposure = 0
        if _table_exists(conn, "ebayListingStartTimes"):
            conditions = ["shopId=?"]
            params = [shop_id]
            if market:
                conditions.append("marketplaceId=?")
                params.append(market)
            for ebay_id, start_time in conn.execute(
                f"SELECT ebayId, startTime FROM ebayListingStartTimes WHERE {' AND '.join(conditions)}", params
            ):
                product_id = listing_products.get(str(ebay_id))
                if product_id is None:
                    unresolved_exposure += 1
                    continue
                started_at = _parse_utc(start_time)
                if started_at is None:
                    continue
                ended_at = float(ended.get(str(ebay_id), exclusive_end_ts))
                if ended_at <= started_at:  # inconsistent legacy backfill: do not invent an early end
                    ended_at = exclusive_end_ts
                lower = max(start_ts, started_at)
                upper = min(exclusive_end_ts, ended_at)
                if upper > lower:
                    bucket(family_for(product_id))["listingDays"] += (upper - lower) / 86400

        mapping_total = conn.execute(
            "SELECT COUNT(*) FROM supplierSalesCategoryMappings WHERE providerId=1"
        ).fetchone()[0]
        mapping_refreshed = conn.execute(
            "SELECT COALESCE(MAX(refreshedAt),0) FROM supplierSalesCategoryMappings WHERE providerId=1"
        ).fetchone()[0]

    total_units = sum((row["units"] for row in stats.values()), Decimal("0"))
    total_active = sum(row["activeListings"] for row in stats.values())
    total_listing_days = sum(row["listingDays"] for row in stats.values())
    average_exposed = total_listing_days / int(days) if days else 0
    rows = []
    for raw in stats.values():
        units = float(raw["units"])
        sales_share = units / float(total_units) if total_units else 0
        exposure_share = raw["listingDays"] / total_listing_days if total_listing_days else 0
        performance_index = sales_share / exposure_share if exposure_share else 0
        row = {
            "category": raw["category"],
            "units": int(units) if units.is_integer() else round(units, 2),
            "salesLines": raw["salesLines"],
            "salesSharePct": round(sales_share * 100, 2),
            "activeListings": raw["activeListings"],
            "averageExposedListings": round(raw["listingDays"] / int(days), 2),
            "exposureSharePct": round(exposure_share * 100, 2),
            "performanceIndex": round(performance_index, 2),
        }
        row["advice"], row["adviceReason"] = _recommendation(row)
        rows.append(row)
    rows.sort(key=lambda row: (-float(row["units"]), -row["averageExposedListings"], row["category"]))

    robust = [row for row in rows if float(row["units"]) >= 5 and row["performanceIndex"] >= 1.15]
    robust.sort(
        key=lambda row: -((row["performanceIndex"] - 1) * math.sqrt(float(row["units"])))
    )
    recommendations = []
    for rank, row in enumerate(robust[:5], 1):
        recommendations.append({
            "rank": rank,
            "category": row["category"],
            "action": row["advice"],
            "units": row["units"],
            "performanceIndex": row["performanceIndex"],
            "reason": (
                f"{row['salesSharePct']:.1f} % des ventes pour "
                f"{row['exposureSharePct']:.1f} % de l’exposition."
            ),
        })
    exploratory = [
        {
            "category": row["category"],
            "units": row["units"],
            "performanceIndex": row["performanceIndex"],
            "reason": "Signal fort, à confirmer avant un ajout massif.",
        }
        for row in rows
        if 3 <= float(row["units"]) < 5 and row["performanceIndex"] >= 1.25
    ]
    exploratory.sort(key=lambda row: -row["performanceIndex"])

    def fr_number(value: float, digits: int = 1) -> str:
        return f"{value:.{digits}f}".replace(".", ",")

    selling_rows = [
        row for row in rows if float(row["units"]) > 0 and row["category"] != "Non classé"
    ]
    volume_leader = max(selling_rows, key=lambda row: float(row["units"]), default=None)
    robust_leader = next(
        (row for row in rows if recommendations and row["category"] == recommendations[0]["category"]),
        None,
    )
    if robust_leader and volume_leader and robust_leader["category"] != volume_leader["category"]:
        if float(robust_leader["units"]) == float(volume_leader["units"]):
            headline = (
                f"{robust_leader['category']} se démarque par rapport à son exposition. "
                f"{volume_leader['category']} partage le premier rang en volume, mais avec davantage "
                "d’annonces présentées."
            )
        else:
            headline = (
                f"{robust_leader['category']} se démarque par rapport à son exposition. "
                f"{volume_leader['category']} arrive en tête du volume, mais ce résultat doit être "
                "comparé au nombre d’annonces présentées."
            )
    elif robust_leader:
        headline = (
            f"{robust_leader['category']} se démarque à la fois en volume et par rapport "
            "au nombre d’annonces exposées."
        )
    elif volume_leader:
        headline = (
            f"{volume_leader['category']} arrive en tête du volume, mais l’échantillon ne permet "
            "pas encore d’identifier une priorité d’ajout robuste."
        )
    else:
        headline = "Aucune vente retenue ne permet encore de comparer les catégories."

    highlights: list[str] = []
    if robust_leader:
        highlights.append(
            f"{robust_leader['category']} représente {fr_number(robust_leader['salesSharePct'])} % "
            f"des ventes pour {fr_number(robust_leader['exposureSharePct'])} % de l’exposition : "
            f"environ {fr_number(robust_leader['performanceIndex'], 2)} fois la moyenne."
        )
    efficient = max(
        (row for row in selling_rows if float(row["units"]) >= 3),
        key=lambda row: row["performanceIndex"],
        default=None,
    )
    if efficient and (not robust_leader or efficient["category"] != robust_leader["category"]):
        caveat = (
            " C’est prometteur, mais pas encore statistiquement solide."
            if float(efficient["units"]) < 5 else ""
        )
        highlights.append(
            f"{efficient['category']} affiche la meilleure efficacité, à "
            f"{fr_number(efficient['performanceIndex'], 2)}× sur {efficient['units']} vente(s).{caveat}"
        )
    for row in sorted(selling_rows, key=lambda item: -item["performanceIndex"]):
        if len(highlights) >= 5:
            break
        if row in (robust_leader, efficient) or float(row["units"]) < 3:
            continue
        if row["performanceIndex"] >= 1.15:
            highlights.append(
                f"{row['category']} est positivement orientée, avec un indice de "
                f"{fr_number(row['performanceIndex'], 2)}×."
            )
    proportional = [
        row for row in selling_rows
        if float(row["units"]) >= 3 and 0.85 <= row["performanceIndex"] <= 1.15
    ]
    if proportional and len(highlights) < 6:
        names = ", ".join(row["category"] for row in proportional[:3])
        highlights.append(f"{names} évolue à peu près proportionnellement à son exposition.")
    if not highlights and selling_rows:
        leading_units = max(float(row["units"]) for row in selling_rows)
        leading_names = [row["category"] for row in selling_rows if float(row["units"]) == leading_units]
        highlights.append(
            f"Le volume le plus élevé est de {leading_units:g} vente(s), partagé par "
            f"{', '.join(leading_names)}. L’échantillon reste trop réduit pour départager ces familles."
        )

    zero_rows = [
        row for row in rows
        if float(row["units"]) == 0 and row["exposureSharePct"] >= 1 and row["category"] != "Non classé"
    ]
    weak_rows = [
        row for row in selling_rows
        if row["performanceIndex"] < 0.85 and row["averageExposedListings"] >= 5
    ]
    watch_parts = []
    if zero_rows:
        watch_parts.append(
            "aucune vente retenue malgré une exposition significative pour "
            + ", ".join(row["category"] for row in zero_rows[:5])
        )
    if weak_rows:
        watch_parts.append(
            "performance sous la moyenne pour "
            + ", ".join(row["category"] for row in weak_rows[:4])
        )
    watch = "; ".join(watch_parts)
    if watch:
        watch = watch[0].upper() + watch[1:] + "."
    else:
        watch = "Aucun signal négatif suffisamment exposé ne ressort encore clairement."

    catalog = (
        f"Le catalogue compte actuellement {total_active} annonces actives, contre environ "
        f"{fr_number(average_exposed)} annonces exposées en moyenne sur la période. "
        "L’exposition en jours-annonces est donc utilisée comme dénominateur, plutôt que le seul stock actuel."
    )
    priority_names = [item["category"] for item in recommendations]
    test_names = [item["category"] for item in exploratory]
    conclusion_parts = []
    if priority_names:
        conclusion_parts.append("prioriser " + priority_names[0])
    if test_names:
        conclusion_parts.append("tester prudemment " + ", ".join(test_names))
    if len(priority_names) > 1:
        conclusion_parts.append("ajouter progressivement " + ", ".join(priority_names[1:]))
    if proportional:
        conclusion_parts.append("maintenir " + ", ".join(row["category"] for row in proportional[:3]))
    if weak_rows:
        conclusion_parts.append("être plus sélectif sur " + ", ".join(row["category"] for row in weak_rows[:3]))
    conclusion = (
        "Conclusion opérationnelle : " + "; ".join(conclusion_parts) + "."
        if conclusion_parts
        else "Conclusion opérationnelle : attendre davantage de ventes avant d’augmenter une famille précise."
    )

    classified_active = total_active - next(
        (row["activeListings"] for row in rows if row["category"] == "Non classé"), 0
    )
    return {
        "period": {
            "days": int(days),
            "startDay": start_day.isoformat(),
            "endDay": end_day.isoformat(),
            "timeBasis": "UTC",
        },
        "selectedShopId": shop_id,
        "selectedMarketplaceId": market,
        "marketplaces": marketplaces,
        "summary": {
            "retainedUnits": int(total_units) if total_units == total_units.to_integral() else float(total_units),
            "salesLines": sum(row["salesLines"] for row in rows),
            "activeListings": total_active,
            "averageExposedListings": round(average_exposed, 2),
            "classifiedActiveListings": classified_active,
            "classificationCoveragePct": round(classified_active / total_active * 100, 2) if total_active else 100,
        },
        "recommendations": recommendations,
        "exploratorySignals": exploratory,
        "narrative": {
            "headline": headline,
            "intro": (
                f"Analyse du {start_day.strftime('%d/%m/%Y')} au {end_day.strftime('%d/%m/%Y')}, "
                f"soit {int(days)} jours, sur {int(total_units)} vente(s) conservée(s) — commandes "
                "annulées ou intégralement remboursées exclues."
            ),
            "highlights": highlights,
            "watch": watch,
            "catalog": catalog,
            "conclusion": conclusion,
        },
        "categories": rows,
        "method": {
            "mappingCount": int(mapping_total),
            "mappingRefreshedAt": int(mapping_refreshed),
            "unresolvedExposureListings": unresolved_exposure,
            "performanceIndex": "part des ventes / part des jours-annonces exposés",
            "retainedSale": "effectiveQuantity > 0 et effectiveAmount > 0",
        },
    }


__all__ = [
    "DEFAULT_PERIOD_DAYS",
    "SalesCategoryError",
    "analyze_sales_categories",
    "ensure_sales_category_schema",
    "refresh_supplier_category_mappings",
    "supplier_category_id",
]
