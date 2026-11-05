from __future__ import annotations

import json
import time
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, connect_database
from projects.seller_workspace.services.marketplaces.schema import initialize_marketplace_schema
from projects.seller_workspace.services.onbuy.schema import initialize_onbuy_schema
from projects.seller_workspace.services.onbuy.source import list_vevor_products_for_shop


def list_catalog(
    shop_id: int,
    *,
    market_code: str = "gb",
    search: str = "",
    status: str = "all",
    limit: int = 25,
    offset: int = 0,
    database: str | Path = DATABASE,
) -> tuple[list[dict], int]:
    initialize_onbuy_schema(database)
    products, source_total = list_vevor_products_for_shop(
        shop_id,
        search=search,
        catalog_status=status,
        market_code=market_code,
        limit=limit,
        offset=offset,
        database=database,
    )
    _enrich_catalog(shop_id, products, market_code=market_code, database=database)
    return products, source_total


def _enrich_catalog(
    shop_id: int,
    products: list[dict],
    *,
    market_code: str,
    database: str | Path,
) -> None:
    product_ids = tuple(item["productId"] for item in products)
    if not product_ids:
        return
    placeholders = ",".join("?" for _ in product_ids)
    with connect_database(database) as conn:
        conn.row_factory = __import__("sqlite3").Row
        matches = {
            int(row["productId"]): dict(row)
            for row in conn.execute(
                f"""SELECT productId, catalogProductId, status, matchMethod,
                            confidence, evidenceJson, source, checkedAt
                     FROM marketplaceCatalogMatches
                     WHERE shopId=? AND marketplace='ONBUY' AND marketCode=?
                       AND productId IN ({placeholders})""",
                (int(shop_id), market_code.lower(), *product_ids),
            ).fetchall()
        }
        listings = {
            int(row["productId"]): dict(row)
            for row in conn.execute(
                f"""SELECT listing.*
                     FROM marketplaceSellerListings listing
                     JOIN (
                         SELECT productId, MAX(id) latestId
                         FROM marketplaceSellerListings
                         WHERE shopId=? AND marketplace='ONBUY' AND marketCode=?
                           AND productId IN ({placeholders})
                         GROUP BY productId
                     ) latest ON latest.latestId=listing.id""",
                (int(shop_id), market_code.lower(), *product_ids),
            ).fetchall()
        }
        listing_ids = tuple(int(row["id"]) for row in listings.values())
        competition = {}
        if listing_ids:
            listing_placeholders = ",".join("?" for _ in listing_ids)
            competition = {
                int(row["listingId"]): dict(row)
                for row in conn.execute(
                    f"""SELECT observation.*
                         FROM marketplaceCompetitiveObservations observation
                         JOIN (
                             SELECT listingId, MAX(id) latestId
                             FROM marketplaceCompetitiveObservations
                             WHERE listingId IN ({listing_placeholders})
                             GROUP BY listingId
                         ) latest ON latest.latestId=observation.id""",
                    listing_ids,
                ).fetchall()
            }
    for item in products:
        match = matches.get(item["productId"])
        listing = listings.get(item["productId"])
        observed = competition.get(int(listing["id"])) if listing else None
        item.update(
            {
                "catalogStatus": str(match["status"]) if match else "unverified",
                "opc": str(match["catalogProductId"] or "") if match else "",
                "matchMethod": str(match["matchMethod"] or "") if match else "",
                "matchConfidence": str(match["confidence"] or "") if match else "",
                "catalogCheckedAt": int(match["checkedAt"]) if match else None,
                "sellerSku": str(listing["sellerSku"]) if listing else "",
                "listingStatus": str(listing["publicationStatus"]) if listing else "not_listed",
                "ownItemPrice": listing["itemPrice"] if listing else None,
                "ownShippingPrice": listing["shippingPrice"] if listing else None,
                "currency": str(listing["currency"]) if listing else "GBP",
                "competitionState": str(observed["position"]) if observed else "unknown",
                "competitionEvidence": str(observed["evidenceState"]) if observed else "unavailable",
                "leadItemPrice": observed["leadItemPrice"] if observed else None,
                "leadShippingPrice": observed["leadShippingPrice"] if observed else None,
                "leadTotalPrice": observed["leadTotalPrice"] if observed else None,
                "competitionCheckedAt": int(observed["observedAt"]) if observed else None,
            }
        )


def list_offers(
    shop_id: int,
    *,
    market_code: str = "gb",
    environment: str = "test",
    search: str = "",
    status: str = "all",
    limit: int = 25,
    offset: int = 0,
    database: str | Path = DATABASE,
) -> tuple[list[dict], int, int]:
    initialize_onbuy_schema(database)
    clauses = [
        "listing.shopId=?",
        "listing.marketplace='ONBUY'",
        "listing.marketCode=?",
        "listing.environment=?",
    ]
    params: list[object] = [int(shop_id), market_code.lower(), environment.lower()]
    if search:
        clauses.append("(listing.sellerSku LIKE ? OR product.title LIKE ? OR listing.catalogProductId LIKE ?)")
        value = f"%{search.strip()}%"
        params.extend((value, value, value))
    if status != "all":
        clauses.append("listing.publicationStatus=?")
        params.append(status)
    where = " AND ".join(clauses)
    with connect_database(database) as conn:
        conn.row_factory = __import__("sqlite3").Row
        total = int(
            conn.execute(
                f"""SELECT COUNT(*) FROM marketplaceSellerListings listing
                     JOIN products product ON product.id=listing.productId WHERE {where}""",
                params,
            ).fetchone()[0]
        )
        rows = conn.execute(
            f"""
            SELECT listing.*, product.reference, product.title, product.url,
                   product.price AS supplierPrice, product.online AS supplierAvailable,
                   observation.position, observation.evidenceState,
                   observation.leadItemPrice, observation.leadShippingPrice,
                   observation.leadTotalPrice, observation.observedAt
            FROM marketplaceSellerListings listing
            JOIN products product ON product.id=listing.productId
            LEFT JOIN marketplaceCompetitiveObservations observation
              ON observation.id=(
                  SELECT MAX(latest.id) FROM marketplaceCompetitiveObservations latest
                  WHERE latest.listingId=listing.id
              )
            WHERE {where}
            ORDER BY listing.updated DESC, listing.id DESC LIMIT ? OFFSET ?
            """,
            (*params, max(1, min(int(limit), 200)), max(0, int(offset))),
        ).fetchall()
        unmatched = int(
            conn.execute(
                """SELECT COUNT(*) FROM onbuyListingImports
                   WHERE shopId=? AND environment=? AND marketCode=?
                     AND resolutionStatus IN ('unmatched', 'ambiguous')""",
                (int(shop_id), environment.lower(), market_code.lower()),
            ).fetchone()[0]
        )
    results = []
    for row in rows:
        item = dict(row)
        item["pricing"] = _decode(item.pop("pricingJson"), {})
        item["quantityReliable"] = bool(item["quantityReliable"])
        item["available"] = None if item["available"] is None else bool(item["available"])
        item["position"] = item.get("position") or "unknown"
        item["evidenceState"] = item.get("evidenceState") or "unavailable"
        results.append(item)
    return results, total, unmatched


def import_remote_listing(
    shop_id: int,
    listing: dict,
    *,
    environment: str,
    market_code: str,
    currency: str,
    imported_at: int | None = None,
    database: str | Path = DATABASE,
) -> str:
    """Stage an OnBuy offer without guessing its local product association."""

    initialize_onbuy_schema(database)
    timestamp = int(time.time()) if imported_at is None else int(imported_at)
    seller_sku = str(listing.get("sellerSku") or "").strip()
    if not seller_sku:
        raise ValueError("OnBuy imported listing requires a seller SKU")
    with connect_database(database) as conn:
        known = conn.execute(
            """SELECT productId FROM marketplaceSellerListings
               WHERE shopId=? AND marketplace='ONBUY' AND marketCode=?
                 AND environment=? AND sellerSku=?""",
            (int(shop_id), market_code.lower(), environment.lower(), seller_sku),
        ).fetchone()
        product_id = int(known[0]) if known else None
        resolution = "matched" if product_id else "unmatched"
        conn.execute(
            """
            INSERT INTO onbuyListingImports (
                shopId, environment, marketCode, sellerSku, opc, remoteListingId,
                name, itemPrice, currency, remoteStock, productUrl,
                deliveryTemplateId, handlingTime, productId, resolutionStatus,
                evidenceJson, remoteUpdatedAt, importedAt
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '{}', ?, ?)
            ON CONFLICT(shopId, environment, marketCode, sellerSku) DO UPDATE SET
                opc=excluded.opc, remoteListingId=excluded.remoteListingId,
                name=excluded.name, itemPrice=excluded.itemPrice,
                remoteStock=excluded.remoteStock, productUrl=excluded.productUrl,
                deliveryTemplateId=excluded.deliveryTemplateId,
                handlingTime=excluded.handlingTime, productId=excluded.productId,
                resolutionStatus=excluded.resolutionStatus,
                remoteUpdatedAt=excluded.remoteUpdatedAt,
                importedAt=excluded.importedAt, updated=strftime('%s', 'now')
            """,
            (
                int(shop_id), environment.lower(), market_code.lower(), seller_sku,
                listing.get("opc"), listing.get("remoteListingId"), listing.get("name") or "",
                listing.get("itemPrice"), currency.upper(), listing.get("stock"),
                listing.get("productUrl"),
                str(listing.get("deliveryTemplateId")) if listing.get("deliveryTemplateId") is not None else None,
                listing.get("handlingTime"), product_id, resolution,
                listing.get("remoteUpdatedAt"), timestamp,
            ),
        )
    return resolution


def listing_skus(
    shop_id: int,
    *,
    environment: str,
    market_code: str,
    database: str | Path = DATABASE,
) -> tuple[str, ...]:
    initialize_marketplace_schema(database)
    with connect_database(database) as conn:
        rows = conn.execute(
            """SELECT sellerSku FROM marketplaceSellerListings
               WHERE shopId=? AND marketplace='ONBUY' AND environment=? AND marketCode=?
               ORDER BY id""",
            (int(shop_id), environment.lower(), market_code.lower()),
        ).fetchall()
    return tuple(str(row[0]) for row in rows)


def get_listings_by_sku(
    shop_id: int,
    skus,
    *,
    environment: str,
    market_code: str,
    database: str | Path = DATABASE,
) -> dict[str, dict]:
    normalized = tuple(dict.fromkeys(str(value).strip() for value in skus if str(value).strip()))
    if not normalized:
        return {}
    initialize_marketplace_schema(database)
    placeholders = ",".join("?" for _ in normalized)
    with connect_database(database) as conn:
        conn.row_factory = __import__("sqlite3").Row
        rows = conn.execute(
            f"""SELECT * FROM marketplaceSellerListings
                WHERE shopId=? AND marketplace='ONBUY' AND environment=? AND marketCode=?
                  AND sellerSku IN ({placeholders})""",
            (int(shop_id), environment.lower(), market_code.lower(), *normalized),
        ).fetchall()
    return {str(row["sellerSku"]): dict(row) for row in rows}


def _decode(value: str | None, fallback):
    try:
        return json.loads(value) if value else fallback
    except (TypeError, json.JSONDecodeError):
        return fallback
