from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

import projects.seller_workspace.core.product_records as product_records
from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.discovered_listings import get_discovered_listing
from projects.seller_workspace.services.ebay.initial_scrape import get_initial_scrape_request
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing.source_adapters.base import AdaptedSource
from projects.seller_workspace.services.ebay.listing_association import confirm_existing_product_association
from projects.seller_workspace.services.ebay.listing_protection import get_listing_protection


@dataclass(frozen=True)
class SourceAssociationPreview:
    shop_id: int
    ebay_id: str
    marketplace_id: str
    listing_title: str
    provider_id: str
    source_id: str
    source_url: str
    source_title: str
    existing_product_id: int | None
    existing_reference: str | None

    def to_dict(self) -> dict:
        return {
            "shopId": self.shop_id,
            "ebayId": self.ebay_id,
            "marketplaceId": self.marketplace_id,
            "listingTitle": self.listing_title,
            "providerId": self.provider_id,
            "sourceId": self.source_id,
            "sourceUrl": self.source_url,
            "sourceTitle": self.source_title,
            "existingProductId": self.existing_product_id,
            "existingReference": self.existing_reference,
            "requiresConfirmation": True,
            "ebayWritePerformed": False,
        }


def preview_source_listing_association(
    shop_id: int,
    ebay_id: str,
    adapted: AdaptedSource,
    *,
    database: str | Path = DATABASE,
) -> SourceAssociationPreview:
    """Validate a captured supplier page against one untracked seller listing.

    This preview is read-only. It canonicalizes identity through the selected
    provider adapter and reports whether that source already exists in the
    shop catalog. It never creates a product or calls eBay.
    """

    normalized_ebay_id = str(ebay_id).strip()
    if shop_id <= 0 or not normalized_ebay_id.isdigit():
        raise ListingContractError("shopId and numeric ebayId are required")
    source = adapted.canonical_product
    if not source.source_url:
        raise ListingContractError("canonical supplier URL is missing")
    listing = get_discovered_listing(shop_id, normalized_ebay_id, database=database)
    if listing is None:
        raise ListingContractError("eBay listing was not discovered for this shop")
    if listing.remote_state != "active":
        raise ListingContractError("ended or missing eBay listings cannot be associated")
    if get_listing_protection(shop_id, normalized_ebay_id, database=database) is not None:
        raise ListingContractError("this eBay listing is isolated from updates")
    if listing.link_status != "untracked":
        raise ListingContractError("only an untracked eBay listing can be associated")

    with connect_database(database) as conn:
        row = conn.execute(
            """
            SELECT product.id, product.reference
            FROM products product
            JOIN catalogProduct catalogProduct ON catalogProduct.productId=product.id
            JOIN catalogs catalog ON catalog.id=catalogProduct.catalogId
            WHERE catalog.shopId=? AND product.url=?
            LIMIT 1
            """,
            (shop_id, source.source_url),
        ).fetchone()
    return SourceAssociationPreview(
        shop_id=shop_id,
        ebay_id=normalized_ebay_id,
        marketplace_id=listing.marketplace_id,
        listing_title=listing.title,
        provider_id=source.source_type,
        source_id=source.source_id,
        source_url=source.source_url,
        source_title=source.title,
        existing_product_id=int(row[0]) if row else None,
        existing_reference=str(row[1]) if row else None,
    )


def confirm_source_listing_association(
    shop_id: int,
    ebay_id: str,
    adapted: AdaptedSource,
    *,
    database: str | Path = DATABASE,
    product_inserter=product_records.insert_products,
) -> dict:
    """Create/reuse the captured source product and explicitly link it locally.

    The function performs no eBay write. The existing association routine
    schedules a targeted initial supplier scrape; writers remain gated until
    that check completes.
    """

    preview = preview_source_listing_association(shop_id, ebay_id, adapted, database=database)
    database_path = str(database)
    with connect_database(database_path) as conn:
        catalog = conn.execute("SELECT id FROM catalogs WHERE shopId=?", (shop_id,)).fetchone()
        product = conn.execute("SELECT id FROM products WHERE url=?", (preview.source_url,)).fetchone()
    if catalog is None:
        raise ListingContractError(f"shop {shop_id} has no personal catalog")
    catalog_id = int(catalog[0])
    if product is None:
        product_inserter([(preview.source_url, catalog_id)], database_path=database_path)

    with connect_database(database_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        product = conn.execute("SELECT id FROM products WHERE url=?", (preview.source_url,)).fetchone()
        if product is None:
            raise ListingContractError("unable to create the supplier product")
        product_id = int(product[0])
        columns = {row[1] for row in conn.execute("PRAGMA table_info(catalogProduct)")}
        names = ["catalogId", "productId"]
        values: list[object] = [catalog_id, product_id]
        if "created" in columns:
            names.append("created")
            values.append(_sqlite_now(conn))
        if "updated" in columns:
            names.append("updated")
            values.append(_sqlite_now(conn))
        conn.execute(
            f"INSERT OR IGNORE INTO catalogProduct ({', '.join(names)}) " f"VALUES ({', '.join('?' for _ in names)})",
            values,
        )
        price = _positive_decimal(adapted.raw_payload.get("source_price"))
        if price is None:
            conn.execute(
                "UPDATE products SET title=?, updated=strftime('%s', 'now') WHERE id=?",
                (preview.source_title, product_id),
            )
        else:
            conn.execute(
                "UPDATE products SET title=?, price=?, updated=strftime('%s', 'now') WHERE id=?",
                (preview.source_title, format(price, "f"), product_id),
            )

    association = confirm_existing_product_association(
        shop_id,
        preview.ebay_id,
        product_id,
        source="extension",
        database=database,
    )
    source_check = get_initial_scrape_request(shop_id, product_id, database=database)
    return {
        "association": association.to_dict(),
        "source": {
            "providerId": preview.provider_id,
            "sourceId": preview.source_id,
            "sourceUrl": preview.source_url,
            "title": preview.source_title,
        },
        "sourceCheck": source_check.to_dict(),
        "ebayWritePerformed": False,
    }


def _positive_decimal(value: object) -> Decimal | None:
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _sqlite_now(conn) -> int:
    return int(conn.execute("SELECT strftime('%s', 'now')").fetchone()[0])
