from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import projects.seller_workspace.core.product_records as product_records
from projects.seller_workspace.core.database import DATABASE, connect_database, sqlite3
from projects.seller_workspace.services.ebay.activity import record_activity_event
from projects.seller_workspace.services.ebay.discovered_listings import reconcile_discovered_listing_links
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing.repository import StoredProductSource
from projects.seller_workspace.services.ebay.listing.shop_pricing import get_shop_listing_pricing
from projects.seller_workspace.services.ebay.listing_association import (
    initialize_confirmed_listing_associations,
    store_confirmed_listing_association,
)
from projects.seller_workspace.services.ebay.listing_pricing import stamp_listing_with_shop_default
from projects.seller_workspace.services.ebay.listing_routes import EbayListingRoute, save_inventory_listing_route
from projects.seller_workspace.services.ebay.listing_series import register_listing_series_member
from projects.seller_workspace.services.ebay.sku_identity import reconcile_shop_sku_identities

VALIDATION_REQUIRED_LABEL = "Validation req."
FOLLOWER_LABEL = "Suiveur"


@dataclass(frozen=True)
class LinkedPublishedListing:
    shop_id: int
    product_id: int
    listing_id: str
    reference: str
    quantity_label: str = VALIDATION_REQUIRED_LABEL


def link_published_listing(
    shop_id: int,
    listing_id: str,
    source: StoredProductSource,
    default_margin: Decimal,
    *,
    quantity_label: str = VALIDATION_REQUIRED_LABEL,
    marketplace_id: str | None = None,
    ebay_account_id: int | None = None,
    offer_id: str | None = None,
    sku: str | None = None,
    predecessor_ebay_id: str | None = None,
    database: str | Path = DATABASE,
    product_inserter=product_records.insert_products,
) -> LinkedPublishedListing:
    """Attach a confirmed eBay listing to the historical product/catalog model.

    Input: a successfully published eBay ItemID and its immutable supplier source.
    Output: the linked product identity. Review listings use ``Validation req.``
    so automation keeps them at zero; immediate listings explicitly use
    ``Suiveur``.
    """

    if shop_id <= 0 or not str(listing_id).isdigit():
        raise ListingContractError("shop_id and numeric eBay listing_id are required")
    if not source.source_url:
        raise ListingContractError("supplier source URL is required for product linkage")
    try:
        margin = Decimal(str(default_margin))
    except Exception as exc:
        raise ListingContractError("shop default margin is invalid") from exc
    if margin <= 1:
        raise ListingContractError("shop default margin must be greater than 1")

    database_path = str(database)
    with connect_database(database_path) as conn:
        catalog_row = conn.execute("SELECT id FROM catalogs WHERE shopId = ?", (shop_id,)).fetchone()
        product_row = conn.execute("SELECT id FROM products WHERE url = ?", (source.source_url,)).fetchone()
    if catalog_row is None:
        raise ListingContractError(f"shop {shop_id} has no personal catalog")
    catalog_id = int(catalog_row[0])
    if product_row is None:
        product_inserter([(source.source_url, catalog_id)], database_path=database_path)

    canonical = source.canonical_payload
    title = str(canonical.get("title") or source.raw_payload.get("title") or "").strip()
    if not title:
        raise ListingContractError("canonical supplier title is missing")
    price = source.raw_payload.get("source_price")
    try:
        normalized_price = Decimal(str(price))
    except Exception as exc:
        raise ListingContractError("supplier source price is invalid") from exc
    if normalized_price <= 0:
        raise ListingContractError("supplier source price must be greater than zero")

    initialize_confirmed_listing_associations(database_path)
    with connect_database(database_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        product_row = conn.execute(
            "SELECT id, reference FROM products WHERE url = ?", (source.source_url,)
        ).fetchone()
        if product_row is None:
            raise ListingContractError("unable to create or reload the supplier product")
        product_id, reference = int(product_row[0]), str(product_row[1])
        conn.execute(
            """
            UPDATE products
            SET title = ?, price = ?, quantity = CASE WHEN quantity > 0 THEN quantity ELSE 1 END,
                online = 1, updated = strftime('%s', 'now')
            WHERE id = ?
            """,
            (title, format(normalized_price, "f"), product_id),
        )
        conn.execute(
            """
            INSERT INTO catalogProduct (catalogId, productId)
            VALUES (?, ?)
            ON CONFLICT(catalogId, productId) DO UPDATE SET updated = strftime('%s', 'now')
            """,
            (catalog_id, product_id),
        )
        quantity_row = conn.execute(
            "SELECT id FROM quantities WHERE label = ?", (quantity_label,)
        ).fetchone()
        if quantity_row is None:
            raise ListingContractError(
                f"{quantity_label} stock mode is missing; run "
                "projects/seller_workspace/scripts/maintenance/init_ebay_listing_schema.py"
            )
        conn.execute(
            """
            INSERT INTO listings (shopId, productId, ebayId, margin, stockPending, quantityId)
            VALUES (?, ?, ?, ?, 0, ?)
            ON CONFLICT(shopId, ebayId) DO UPDATE SET
                productId = excluded.productId,
                margin = excluded.margin,
                stockPending = 0,
                quantityId = excluded.quantityId,
                updated = strftime('%s', 'now')
            """,
            (shop_id, product_id, int(listing_id), format(margin, "f"), int(quantity_row[0])),
        )
        store_confirmed_listing_association(conn, shop_id, str(listing_id), product_id, "publication")
    stamp_listing_with_shop_default(shop_id, str(listing_id), database=database_path)
    reconcile_discovered_listing_links(shop_id, database=database_path)
    if marketplace_id or offer_id or sku:
        save_inventory_listing_route(
            EbayListingRoute(
                shop_id, str(listing_id), ebay_account_id, str(marketplace_id),
                "inventory", offer_id, sku,
            ),
            database=database_path,
        )
        reconcile_shop_sku_identities(shop_id, database=database_path)
    register_listing_series_member(
        shop_id,
        str(listing_id),
        product_id=product_id,
        marketplace_id=str(marketplace_id or "EBAY_UNKNOWN"),
        predecessor_ebay_id=predecessor_ebay_id,
        relation_reason="replacement" if predecessor_ebay_id else "publication",
        infer_replacement=predecessor_ebay_id is None,
        database=database_path,
    )
    record_activity_event(
        shop_id,
        "association",
        "source_listing_linked",
        "Supplier source linked to eBay listing",
        subject_type="ebay_listing",
        subject_id=str(listing_id),
        marketplace_id=str(marketplace_id or ""),
        source="publication_linker",
        actor="system",
        after={
            "productId": product_id,
            "reference": reference,
            "stockMode": quantity_label,
        },
        details={
            "sourceType": source.source_type,
            "sourceId": source.source_id,
            "predecessorEbayId": predecessor_ebay_id,
        },
        source_key=f"publication_link:{shop_id}:{listing_id}:{product_id}",
        database=database_path,
    )
    return LinkedPublishedListing(
        shop_id, product_id, str(listing_id), reference, quantity_label
    )


def restore_missing_publication_links(*, database: str | Path = DATABASE) -> tuple[LinkedPublishedListing, ...]:
    """Reattach COMPLETED publications whose historical listings rows were removed."""

    initialize_confirmed_listing_associations(database)
    try:
        with connect_database(database) as conn:
            rows = conn.execute(
                """
                SELECT draft.shopId, workflow.listingId, workflow.productId,
                       workflow.feeEstimateJson, product.reference
                FROM ebayAssistedPublicationWorkflows workflow
                JOIN ebayListingDrafts draft ON draft.id = workflow.listingDraftId
                JOIN products product ON product.id = workflow.productId
                JOIN ebayDiscoveredListings discovered
                  ON discovered.shopId=draft.shopId
                 AND discovered.ebayId=CAST(workflow.listingId AS TEXT)
                 AND discovered.remoteState='active'
                WHERE workflow.status = 'COMPLETED'
                  AND workflow.listingId IS NOT NULL
                  AND TRIM(CAST(workflow.listingId AS TEXT)) <> ''
                  AND workflow.productId IS NOT NULL
                  AND NOT EXISTS (
                      SELECT 1 FROM listings listing
                      WHERE listing.shopId = draft.shopId
                        AND CAST(listing.ebayId AS TEXT) = CAST(workflow.listingId AS TEXT)
                  )
                """
            ).fetchall()
    except sqlite3.OperationalError:
        return ()
    if not rows:
        return ()
    margins = {}
    for shop_id, *_rest in rows:
        if int(shop_id) in margins:
            continue
        try:
            pricing = get_shop_listing_pricing(int(shop_id), database=database)
        except ListingContractError:
            pricing = None
        margins[int(shop_id)] = pricing.default_margin if pricing is not None else Decimal("3")
    restored: list[LinkedPublishedListing] = []
    shop_ids: set[int] = set()
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        for shop_id, listing_id, product_id, fee_json, reference in rows:
            quantity_label = _quantity_label_from_fee_estimate(fee_json)
            quantity_row = conn.execute(
                "SELECT id FROM quantities WHERE label = ?", (quantity_label,)
            ).fetchone()
            if quantity_row is None:
                continue
            margin = margins[int(shop_id)]
            conn.execute(
                """
                INSERT INTO listings (shopId, productId, ebayId, margin, stockPending, quantityId)
                VALUES (?, ?, ?, ?, 0, ?)
                ON CONFLICT(shopId, ebayId) DO UPDATE SET
                    productId = excluded.productId,
                    margin = excluded.margin,
                    stockPending = 0,
                    quantityId = excluded.quantityId,
                    updated = strftime('%s', 'now')
                """,
                (
                    int(shop_id),
                    int(product_id),
                    int(listing_id),
                    format(margin, "f"),
                    int(quantity_row[0]),
                ),
            )
            store_confirmed_listing_association(
                conn, int(shop_id), str(listing_id), int(product_id), "publication"
            )
            restored.append(
                LinkedPublishedListing(
                    int(shop_id),
                    int(product_id),
                    str(listing_id),
                    str(reference),
                    quantity_label,
                )
            )
            shop_ids.add(int(shop_id))
    for item in restored:
        stamp_listing_with_shop_default(item.shop_id, item.listing_id, database=database)
        try:
            with connect_database(database) as conn:
                route = conn.execute(
                    """
                    SELECT pending.ebayAccountId, pending.marketplaceId,
                           pending.offerId, pending.sku
                    FROM ebayPendingReviewOffers pending
                    JOIN ebayListingDrafts draft
                      ON draft.id=pending.listingDraftId
                    WHERE draft.shopId=?
                      AND CAST(pending.listingId AS TEXT)=?
                      AND pending.status='PUBLISHED_LIVE'
                    """,
                    (item.shop_id, item.listing_id),
                ).fetchone()
        except sqlite3.OperationalError:
            route = None
        if route is not None and route[2]:
            save_inventory_listing_route(
                EbayListingRoute(
                    item.shop_id,
                    item.listing_id,
                    int(route[0]) if route[0] is not None else None,
                    str(route[1]),
                    "inventory",
                    str(route[2]),
                    str(route[3] or "") or None,
                ),
                database=database,
            )
    for shop_id in sorted(shop_ids):
        reconcile_discovered_listing_links(shop_id, database=database)
        reconcile_shop_sku_identities(shop_id, database=database)
    return tuple(restored)


def _quantity_label_from_fee_estimate(raw: object) -> str:
    payload = raw
    if isinstance(raw, str) and raw.strip():
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = {}
    if not isinstance(payload, dict):
        return FOLLOWER_LABEL
    mode = str(payload.get("publicationMode") or "").strip().lower()
    if mode == "review":
        return VALIDATION_REQUIRED_LABEL
    return FOLLOWER_LABEL
