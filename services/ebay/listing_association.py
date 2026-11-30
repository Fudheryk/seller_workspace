from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import time

from projects.seller_workspace.core.database import DATABASE, connect_database, sqlite3
from projects.seller_workspace.services.ebay.activity import record_activity_event
from projects.seller_workspace.services.ebay.discovered_listings import (
    get_discovered_listing,
    reconcile_discovered_listing_links,
)
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing.amazon_source import (
    canonicalize_amazon_product_url,
)
from projects.seller_workspace.services.ebay.listing.aliexpress_source import (
    canonicalize_aliexpress_product_url,
)
from projects.seller_workspace.services.ebay.listing.source_adapters.registry import (
    resolve_source_adapter,
)
from projects.seller_workspace.services.ebay.listing.vevor_source import (
    canonicalize_vevor_product_url,
)
from projects.seller_workspace.services.ebay.listing.shop_pricing import get_shop_listing_pricing
from projects.seller_workspace.services.ebay.listing_pricing import stamp_listing_with_shop_default
from projects.seller_workspace.services.ebay.listing_protection import get_listing_protection
from projects.seller_workspace.services.ebay.listing_routes import (
    EbayListingRoute,
    save_trading_listing_route,
)
from projects.seller_workspace.services.ebay.initial_scrape import (
    initialize_initial_scrape_schema,
    schedule_initial_scrape,
)
from projects.seller_workspace.services.supplier_monitor.repository import (
    initialize_schema as initialize_supplier_monitor_schema,
    target_country_for_url,
)

CONFIRMED_ASSOCIATION_SOURCES = ("seller_web", "extension", "publication")
CONFIRMED_ASSOCIATION_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayConfirmedListingAssociations (
    shopId INTEGER NOT NULL,
    ebayId TEXT NOT NULL,
    productId INTEGER NOT NULL,
    source TEXT NOT NULL CHECK(source IN ('seller_web', 'extension', 'publication')),
    created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    PRIMARY KEY(shopId, ebayId)
);
"""

_SHOP_PRODUCT_UNIQUE_PATTERN = re.compile(
    r"UNIQUE\s*\(\s*[\"']?shopId[\"']?\s*,\s*[\"']?productId[\"']?\s*\)(?P<comma>\s*,)?",
    re.IGNORECASE,
)


def initialize_confirmed_listing_associations(database: str | Path = DATABASE) -> None:
    _migrate_listing_links_for_multiple_marketplaces(database)
    with connect_database(database) as conn:
        names = {
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name LIKE 'ebayConfirmedListingAssociations%'"
            )
        }
        if (
            "ebayConfirmedListingAssociations_new" in names
            and "ebayConfirmedListingAssociations" not in names
        ):
            _recover_confirmed_association_table(conn)
        conn.executescript(CONFIRMED_ASSOCIATION_SCHEMA)


def _migrate_listing_links_for_multiple_marketplaces(database: str | Path) -> None:
    """Allow one supplier product to back one listing per eBay marketplace.

    The historical schema made ``(shopId, productId)`` unique. Publishing the
    same supplier product on a second marketplace consequently replaced the
    first Item ID and made that still-active listing appear unmonitored.
    """

    database_path = Path(database)
    if not database_path.exists():
        return
    with connect_database(database_path) as conn:
        table_rows = conn.execute(
            "SELECT name, sql FROM sqlite_master WHERE type='table' "
            "AND name IN ('listings', 'ebayConfirmedListingAssociations')"
        ).fetchall()
    table_sql = {str(row[0]): str(row[1] or "") for row in table_rows}
    needs_listings = bool(
        table_sql.get("listings")
        and _SHOP_PRODUCT_UNIQUE_PATTERN.search(table_sql["listings"])
    )
    needs_confirmed = bool(
        table_sql.get("ebayConfirmedListingAssociations")
        and _SHOP_PRODUCT_UNIQUE_PATTERN.search(
            table_sql["ebayConfirmedListingAssociations"]
        )
    )
    if not needs_listings and not needs_confirmed:
        return

    # Import locally to avoid coupling the legacy association module to the
    # complete listing schema at import time.
    from projects.seller_workspace.services.ebay.listing.schema import backup_sqlite_database

    if database_path.resolve() == Path(DATABASE).resolve():
        backup_sqlite_database(database_path, "projects/seller_workspace/runtime/backups/ebay-listing-schema")
    with connect_database(database_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        if needs_listings:
            dependent_views = conn.execute(
                "SELECT name, sql FROM sqlite_master WHERE type='view' "
                "AND LOWER(sql) LIKE '%listings%' ORDER BY name"
            ).fetchall()
            for view_name, _view_sql in dependent_views:
                conn.execute(f'DROP VIEW "{str(view_name).replace(chr(34), chr(34) * 2)}"')
            duplicate = conn.execute(
                "SELECT shopId, ebayId FROM listings GROUP BY shopId, ebayId "
                "HAVING COUNT(*) > 1 LIMIT 1"
            ).fetchone()
            if duplicate is not None:
                raise ListingContractError(
                    "cannot migrate listing links: duplicate shop/eBay Item ID"
                )
            original_sql = table_sql["listings"]
            migrated_sql = re.sub(
                r"CREATE\s+TABLE(?:\s+IF\s+NOT\s+EXISTS)?\s+[\"']?listings[\"']?",
                'CREATE TABLE "listings_multi_marketplace"',
                original_sql,
                count=1,
                flags=re.IGNORECASE,
            )
            migrated_sql = _SHOP_PRODUCT_UNIQUE_PATTERN.sub(
                lambda match: 'UNIQUE("shopId", "ebayId")'
                + ("," if match.group("comma") else ""),
                migrated_sql,
                count=1,
            )
            conn.execute("DROP TABLE IF EXISTS listings_multi_marketplace")
            conn.execute(migrated_sql)
            columns = [
                str(row[1]) for row in conn.execute("PRAGMA table_info(listings)")
            ]
            quoted = ", ".join(f'"{column}"' for column in columns)
            conn.execute(
                f'INSERT INTO listings_multi_marketplace ({quoted}) '
                f'SELECT {quoted} FROM listings'
            )
            conn.execute("DROP TABLE listings")
            conn.execute(
                "ALTER TABLE listings_multi_marketplace RENAME TO listings"
            )
            for _view_name, view_sql in dependent_views:
                if view_sql:
                    conn.execute(str(view_sql))
        if needs_confirmed:
            conn.execute(
                "ALTER TABLE ebayConfirmedListingAssociations "
                "RENAME TO ebayConfirmedListingAssociations_legacy_unique_product"
            )
            conn.executescript(CONFIRMED_ASSOCIATION_SCHEMA)
            conn.execute(
                """
                INSERT INTO ebayConfirmedListingAssociations
                    (shopId, ebayId, productId, source, created)
                SELECT shopId, ebayId, productId, source, created
                FROM ebayConfirmedListingAssociations_legacy_unique_product
                """
            )
            conn.execute(
                "DROP TABLE ebayConfirmedListingAssociations_legacy_unique_product"
            )


def _recover_confirmed_association_table(conn) -> None:
    try:
        conn.execute(
            "ALTER TABLE ebayConfirmedListingAssociations_new "
            "RENAME TO ebayConfirmedListingAssociations"
        )
        return
    except sqlite3.OperationalError:
        pass
    try:
        conn.execute("DROP VIEW IF EXISTS products_oos")
        conn.execute(
            "ALTER TABLE ebayConfirmedListingAssociations_new "
            "RENAME TO ebayConfirmedListingAssociations"
        )
        return
    except sqlite3.OperationalError:
        pass
    conn.executescript(CONFIRMED_ASSOCIATION_SCHEMA)
    conn.execute(
        """
        INSERT OR IGNORE INTO ebayConfirmedListingAssociations
            (shopId, ebayId, productId, source, created)
        SELECT shopId, ebayId, productId, source, created
        FROM ebayConfirmedListingAssociations_new
        """
    )
    conn.execute("DROP TABLE ebayConfirmedListingAssociations_new")


def store_confirmed_listing_association(conn, shop_id: int, ebay_id: str, product_id: int, source: str) -> None:
    """Persist a sheet-sync-proof association, falling back if CHECK is older."""

    if source not in CONFIRMED_ASSOCIATION_SOURCES:
        raise ListingContractError(f"unsupported listing association source: {source}")
    payload = (shop_id, str(ebay_id), product_id, source)
    insert_sql = """
        INSERT INTO ebayConfirmedListingAssociations (shopId, ebayId, productId, source)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(shopId, ebayId) DO UPDATE SET
            productId=excluded.productId,
            source=excluded.source
    """
    try:
        conn.execute(insert_sql, payload)
    except sqlite3.IntegrityError:
        if source != "publication":
            raise
        conn.execute(insert_sql, (shop_id, str(ebay_id), product_id, "extension"))


@dataclass(frozen=True)
class ExistingProductCandidate:
    product_id: int
    reference: str
    title: str
    source_url: str
    provider_id: int
    provider_label: str

    def to_dict(self) -> dict:
        return {
            "productId": self.product_id,
            "reference": self.reference,
            "title": self.title,
            "sourceUrl": self.source_url,
            "providerId": self.provider_id,
            "providerLabel": self.provider_label,
        }


@dataclass(frozen=True)
class ConfirmedListingAssociation:
    shop_id: int
    ebay_id: str
    product_id: int
    reference: str
    stock_mode: str
    created: bool

    def to_dict(self) -> dict:
        return {
            "shopId": self.shop_id,
            "ebayId": self.ebay_id,
            "productId": self.product_id,
            "reference": self.reference,
            "stockMode": self.stock_mode,
            "created": self.created,
        }


@dataclass(frozen=True)
class UpdatedProductSourceUrl:
    shop_id: int
    ebay_id: str
    product_id: int
    provider: str
    previous_url: str
    source_url: str
    changed: bool
    supplier_check_queued: bool
    action: str = "url_updated"
    target_reference: str | None = None

    def to_dict(self) -> dict:
        return {
            "shopId": self.shop_id,
            "ebayId": self.ebay_id,
            "productId": self.product_id,
            "provider": self.provider,
            "previousUrl": self.previous_url,
            "sourceUrl": self.source_url,
            "changed": self.changed,
            "supplierCheckQueued": self.supplier_check_queued,
            "action": self.action,
            "targetReference": self.target_reference,
            "ebayWritePerformed": False,
        }


def list_existing_product_candidates(
    shop_id: int,
    ebay_id: str,
    *,
    search: str = "",
    limit: int = 50,
    database: str | Path = DATABASE,
) -> tuple[str | None, list[ExistingProductCandidate]]:
    """List unlinked products already present in the seller's own catalog.

    Provider detection is only a display/filter hint. It never creates an
    association; the operator must explicitly select and confirm a product.
    """

    if shop_id <= 0 or not str(ebay_id).strip().isdigit():
        raise ListingContractError("shopId and numeric ebayId are required")
    if limit < 1 or limit > 100:
        raise ListingContractError("limit must be between 1 and 100")
    listing = get_discovered_listing(shop_id, str(ebay_id), database=database)
    if listing is None:
        raise ListingContractError("eBay listing was not discovered for this shop")
    inferred_provider = _infer_provider(listing.title, database)
    normalized_search = str(search).strip().casefold()
    clauses = [
        "catalog.shopId = ?",
        """NOT EXISTS (
            SELECT 1
            FROM listings linked
            JOIN ebayDiscoveredListings linkedDiscovered
              ON linkedDiscovered.shopId=linked.shopId
             AND linkedDiscovered.ebayId=CAST(linked.ebayId AS TEXT)
            WHERE linked.shopId=?
              AND linked.productId=product.id
              AND linkedDiscovered.marketplaceId=?
              AND linkedDiscovered.remoteState='active'
        )""",
    ]
    params: list[object] = [shop_id, shop_id, listing.marketplace_id]
    if inferred_provider is not None and not normalized_search:
        clauses.append("provider.id = ?")
        params.append(inferred_provider[0])
    if normalized_search:
        clauses.append(
            "(LOWER(product.reference) LIKE ? OR LOWER(product.title) LIKE ? "
            "OR LOWER(product.url) LIKE ? OR LOWER(provider.label) LIKE ?)"
        )
        pattern = f"%{normalized_search}%"
        params.extend([pattern, pattern, pattern, pattern])
    params.append(limit)
    with connect_database(database) as conn:
        rows = conn.execute(
            f"""
            SELECT DISTINCT product.id, product.reference, product.title, product.url,
                   provider.id, provider.label
            FROM products product
            JOIN catalogProduct catalogProduct ON catalogProduct.productId=product.id
            JOIN catalogs catalog ON catalog.id=catalogProduct.catalogId
            JOIN providers provider ON provider.id=product.providerId
            WHERE {' AND '.join(clauses)}
            ORDER BY provider.label, product.reference, product.id
            LIMIT ?
            """,
            params,
        ).fetchall()
    return (
        inferred_provider[1] if inferred_provider else None,
        [
            ExistingProductCandidate(
                int(row[0]),
                str(row[1]),
                str(row[2] or ""),
                str(row[3] or ""),
                int(row[4]),
                str(row[5]),
            )
            for row in rows
        ],
    )


def confirm_existing_product_association(
    shop_id: int,
    ebay_id: str,
    product_id: int,
    *,
    source: str = "seller_web",
    database: str | Path = DATABASE,
) -> ConfirmedListingAssociation:
    """Persist one human-confirmed source-to-listing association.

    This is a local database operation. It deliberately performs no eBay call
    and cannot enable eBay price/stock writes by itself.
    """

    normalized_ebay_id = str(ebay_id).strip()
    if source not in {"seller_web", "extension"}:
        raise ListingContractError("association source must be seller_web or extension")
    if shop_id <= 0 or not normalized_ebay_id.isdigit() or product_id <= 0:
        raise ListingContractError("shopId, numeric ebayId and productId are required")
    listing = get_discovered_listing(shop_id, normalized_ebay_id, database=database)
    if listing is None:
        raise ListingContractError("eBay listing was not discovered for this shop")
    if listing.remote_state != "active":
        raise ListingContractError("ended or missing eBay listings cannot be associated")
    if get_listing_protection(shop_id, normalized_ebay_id, database=database) is not None:
        raise ListingContractError("this eBay listing is isolated from updates")
    if listing.link_status in {"conflict", "ignored"}:
        raise ListingContractError("conflicting or ignored eBay listings cannot be associated")
    if listing.api_model in {"unknown", "trading"}:
        save_trading_listing_route(
            EbayListingRoute(
                shop_id,
                normalized_ebay_id,
                listing.ebay_account_id,
                listing.marketplace_id,
                "trading",
            ),
            database=database,
        )
    if listing.product_id is not None:
        if listing.product_id != product_id:
            raise ListingContractError("this eBay listing is already associated with another product")
        return _association_result(shop_id, normalized_ebay_id, product_id, False, database)

    pricing = get_shop_listing_pricing(shop_id, database=database)
    if pricing is None:
        raise ListingContractError("shop default margin is missing")
    initialize_confirmed_listing_associations(database)
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        product = conn.execute(
            """
            SELECT product.reference
            FROM products product
            JOIN catalogProduct catalogProduct ON catalogProduct.productId=product.id
            JOIN catalogs catalog ON catalog.id=catalogProduct.catalogId
            WHERE catalog.shopId=? AND product.id=?
            """,
            (shop_id, product_id),
        ).fetchone()
        if product is None:
            raise ListingContractError("product does not belong to this shop catalog")
        duplicate_item = conn.execute(
            "SELECT productId FROM listings WHERE shopId=? AND CAST(ebayId AS TEXT)=?",
            (shop_id, normalized_ebay_id),
        ).fetchone()
        if duplicate_item is not None and int(duplicate_item[0]) != product_id:
            raise ListingContractError("this eBay Item ID is already associated with another product")
        duplicate_product = conn.execute(
            """
            SELECT listing.ebayId, product.reference,
                   discovered.marketplaceId, discovered.remoteState
            FROM listings listing
            JOIN products product ON product.id=listing.productId
            LEFT JOIN ebayDiscoveredListings discovered
              ON discovered.shopId=listing.shopId
             AND discovered.ebayId=CAST(listing.ebayId AS TEXT)
            WHERE listing.shopId=? AND listing.productId=?
              AND discovered.marketplaceId=?
              AND discovered.remoteState='active'
            """,
            (shop_id, product_id, listing.marketplace_id),
        ).fetchone()
        created = True
        if duplicate_product is not None:
            existing_ebay_id = str(duplicate_product[0])
            remote_state = str(duplicate_product[3] or "").strip()
            if existing_ebay_id == normalized_ebay_id:
                created = False
            else:
                raise ListingContractError(
                    _duplicate_product_message(duplicate_product, normalized_ebay_id)
                )
        else:
            quantity = conn.execute("SELECT id FROM quantities WHERE label='Suiveur'").fetchone()
            if quantity is None:
                raise ListingContractError("Suiveur stock mode is missing")
            conn.execute(
                """
                INSERT INTO listings (shopId, productId, ebayId, margin, stockPending, quantityId)
                VALUES (?, ?, ?, ?, 0, ?)
                """,
                (
                    shop_id,
                    product_id,
                    int(normalized_ebay_id),
                    format(pricing.default_margin, "f"),
                    int(quantity[0]),
                ),
            )
        store_confirmed_listing_association(
            conn, shop_id, normalized_ebay_id, product_id, source
        )
    if created:
        stamp_listing_with_shop_default(shop_id, normalized_ebay_id, database=database)
    reconcile_discovered_listing_links(shop_id, database=database)
    result = _association_result(
        shop_id, normalized_ebay_id, product_id, created, database
    )
    record_activity_event(
        shop_id,
        "association",
        "existing_listing_associated",
        "Existing eBay listing associated with supplier product",
        subject_type="ebay_listing",
        subject_id=normalized_ebay_id,
        marketplace_id=listing.marketplace_id,
        source=source,
        actor="user",
        after={"productId": product_id, "reference": result.reference, "stockMode": "Suiveur"},
        details={"ebayWritePerformed": False},
        source_key=f"existing_association:{shop_id}:{normalized_ebay_id}:{product_id}",
        database=database,
    )
    if created:
        schedule_initial_scrape(
            shop_id,
            product_id,
            reason="existing_listing_associated",
            database=database,
        )
    return result


def change_existing_listing_source(
    shop_id: int,
    ebay_id: str,
    product_id: int,
    *,
    database: str | Path = DATABASE,
) -> ConfirmedListingAssociation:
    """Replace one linked source after explicit operator confirmation."""

    normalized_ebay_id = str(ebay_id).strip()
    if shop_id <= 0 or not normalized_ebay_id.isdigit() or product_id <= 0:
        raise ListingContractError("shopId, numeric ebayId and productId are required")
    listing = get_discovered_listing(shop_id, normalized_ebay_id, database=database)
    if listing is None or listing.product_id is None or listing.link_status != "linked":
        raise ListingContractError("this eBay listing has no source to replace")
    if listing.remote_state != "active":
        raise ListingContractError("ended or missing eBay listings cannot change source")
    protection = get_listing_protection(shop_id, normalized_ebay_id, database=database)
    if protection is not None and protection.reason != "operator_hold":
        raise ListingContractError("this isolated eBay listing cannot change source")
    if listing.product_id == product_id:
        return _association_result(shop_id, normalized_ebay_id, product_id, False, database)
    initialize_confirmed_listing_associations(database)
    initialize_initial_scrape_schema(database)
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        product = conn.execute(
            """
            SELECT product.reference FROM products product
            JOIN catalogProduct catalogProduct ON catalogProduct.productId=product.id
            JOIN catalogs catalog ON catalog.id=catalogProduct.catalogId
            WHERE catalog.shopId=? AND product.id=?
            """,
            (shop_id, product_id),
        ).fetchone()
        if product is None:
            raise ListingContractError("product does not belong to this shop catalog")
        duplicate = conn.execute(
            """
            SELECT listing.ebayId, product.reference,
                   discovered.marketplaceId, discovered.remoteState
            FROM listings listing
            JOIN products product ON product.id=listing.productId
            LEFT JOIN ebayDiscoveredListings discovered
              ON discovered.shopId=listing.shopId
             AND discovered.ebayId=CAST(listing.ebayId AS TEXT)
            WHERE listing.shopId=? AND listing.productId=?
              AND discovered.marketplaceId=?
              AND discovered.remoteState='active'
            """,
            (shop_id, product_id, listing.marketplace_id),
        ).fetchone()
        if duplicate is not None:
            raise ListingContractError(
                _duplicate_product_message(duplicate, normalized_ebay_id)
            )
        updated = conn.execute(
            """
            UPDATE listings SET productId=?, updated=strftime('%s', 'now')
            WHERE shopId=? AND CAST(ebayId AS TEXT)=? AND productId=?
            """,
            (product_id, shop_id, normalized_ebay_id, listing.product_id),
        )
        if updated.rowcount != 1:
            raise ListingContractError("listing source changed concurrently; reload and retry")
        conn.execute(
            "DELETE FROM ebayInitialScrapeRequests WHERE shopId=? AND productId=?",
            (shop_id, listing.product_id),
        )
        conn.execute(
            """
            INSERT INTO ebayConfirmedListingAssociations (shopId, ebayId, productId, source)
            VALUES (?, ?, ?, 'seller_web')
            ON CONFLICT(shopId, ebayId) DO UPDATE SET productId=excluded.productId
            """,
            (shop_id, normalized_ebay_id, product_id),
        )
    reconcile_discovered_listing_links(shop_id, database=database)
    result = _association_result(shop_id, normalized_ebay_id, product_id, True, database)
    schedule_initial_scrape(shop_id, product_id, reason="listing_source_changed", database=database)
    record_activity_event(
        shop_id,
        "association",
        "listing_source_changed",
        "Supplier source changed for existing eBay listing",
        subject_type="ebay_listing",
        subject_id=normalized_ebay_id,
        marketplace_id=listing.marketplace_id,
        source="seller_web",
        actor="user",
        before={"productId": listing.product_id},
        after={"productId": product_id, "reference": result.reference},
        details={"ebayWritePerformed": False, "initialScrapeScheduled": True},
        database=database,
    )
    return result


def update_listing_product_source_url(
    shop_id: int,
    ebay_id: str,
    source_url: str,
    *,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> UpdatedProductSourceUrl:
    """Correct the URL of the product already linked to an eBay listing.

    The operation is local: it never writes to eBay.  Stale Supplier Monitor
    work is closed before a fresh browser check is queued, so an observation
    captured from the previous URL cannot overwrite the corrected product.
    """

    normalized_ebay_id = str(ebay_id or "").strip()
    if shop_id <= 0 or not normalized_ebay_id.isdigit():
        raise ListingContractError("shopId and numeric ebayId are required")
    provider, canonical_url = _canonical_product_source_url(source_url)
    listing = get_discovered_listing(shop_id, normalized_ebay_id, database=database)
    if listing is None or listing.product_id is None or listing.link_status != "linked":
        raise ListingContractError("this eBay listing has no linked supplier product")
    if listing.remote_state != "active":
        raise ListingContractError("ended or missing eBay listings cannot change supplier URL")
    if get_listing_protection(shop_id, normalized_ebay_id, database=database) is not None:
        raise ListingContractError("this isolated eBay listing cannot change supplier URL")

    initialize_confirmed_listing_associations(database)
    initialize_supplier_monitor_schema(database)
    timestamp = int(time.time()) if now is None else int(now)
    queued = False
    with connect_database(database) as conn:
        current_product = conn.execute(
            """
            SELECT product.url
            FROM products product
            JOIN catalogProduct catalogProduct ON catalogProduct.productId=product.id
            JOIN catalogs catalog ON catalog.id=catalogProduct.catalogId
            WHERE catalog.shopId=? AND product.id=?
            """,
            (shop_id, listing.product_id),
        ).fetchone()
        duplicate_product = conn.execute(
            """
            SELECT product.id, product.reference
            FROM products product
            JOIN catalogProduct catalogProduct ON catalogProduct.productId=product.id
            JOIN catalogs catalog ON catalog.id=catalogProduct.catalogId
            WHERE catalog.shopId=? AND product.id<>? AND product.url=?
            ORDER BY product.id LIMIT 1
            """,
            (shop_id, listing.product_id, canonical_url),
        ).fetchone()
    if current_product is None:
        raise ListingContractError("linked product does not belong to this shop catalog")
    previous_url = str(current_product[0] or "").strip()
    if previous_url:
        previous_provider, _ = _canonical_product_source_url(previous_url)
        if previous_provider != provider:
            raise ListingContractError(
                "supplier cannot be changed by editing the URL; use Change source"
            )
    if duplicate_product is not None:
        return _associate_listing_to_existing_url_product(
            listing=listing,
            shop_id=shop_id,
            ebay_id=normalized_ebay_id,
            current_product_id=listing.product_id,
            target_product_id=int(duplicate_product[0]),
            target_reference=str(duplicate_product[1]),
            provider=provider,
            previous_url=previous_url,
            canonical_url=canonical_url,
            timestamp=timestamp,
            database=database,
        )

    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        product = conn.execute(
            """
            SELECT product.url
            FROM products product
            JOIN catalogProduct catalogProduct ON catalogProduct.productId=product.id
            JOIN catalogs catalog ON catalog.id=catalogProduct.catalogId
            WHERE catalog.shopId=? AND product.id=?
            """,
            (shop_id, listing.product_id),
        ).fetchone()
        if product is None:
            raise ListingContractError("linked product does not belong to this shop catalog")
        previous_url = str(product[0] or "").strip()
        if previous_url:
            previous_provider, _ = _canonical_product_source_url(previous_url)
            if previous_provider != provider:
                raise ListingContractError(
                    "supplier cannot be changed by editing the URL; use Change source"
                )
        duplicate = conn.execute(
            """
            SELECT product.reference,
                   (SELECT GROUP_CONCAT(CAST(listing.ebayId AS TEXT), ', ')
                    FROM listings listing
                    JOIN ebayDiscoveredListings discovered
                      ON discovered.shopId=listing.shopId
                     AND discovered.ebayId=CAST(listing.ebayId AS TEXT)
                    WHERE listing.productId=product.id
                      AND discovered.remoteState='active')
            FROM products product
            JOIN catalogProduct catalogProduct ON catalogProduct.productId=product.id
            JOIN catalogs catalog ON catalog.id=catalogProduct.catalogId
            WHERE catalog.shopId=? AND product.id<>? AND product.url=?
            LIMIT 1
            """,
            (shop_id, listing.product_id, canonical_url),
        ).fetchone()
        if duplicate is not None:
            active_items = f"; active eBay Item(s): {duplicate[1]}" if duplicate[1] else ""
            raise ListingContractError(
                f"this supplier URL is already used by product {duplicate[0]}{active_items}"
            )
        if previous_url == canonical_url:
            return UpdatedProductSourceUrl(
                shop_id,
                normalized_ebay_id,
                listing.product_id,
                provider,
                previous_url,
                canonical_url,
                False,
                False,
            )

        active_job_ids = [
            int(row[0])
            for row in conn.execute(
                """
                SELECT id FROM supplierMonitorJobs
                WHERE productId=? AND IFNULL(jobKind, 'catalog')='catalog'
                  AND status IN ('queued', 'leased', 'received', 'needs_action')
                """,
                (listing.product_id,),
            ).fetchall()
        ]
        if active_job_ids:
            placeholders = ",".join("?" for _ in active_job_ids)
            conn.execute(
                f"""
                UPDATE supplierMonitorObservations
                SET applyStatus='failed', appliedAt=?,
                    applyError='supplier URL replaced by operator'
                WHERE applyStatus='pending' AND jobId IN ({placeholders})
                """,
                (timestamp, *active_job_ids),
            )
            conn.execute(
                f"""
                UPDATE supplierMonitorJobs
                SET status='failed', completedAt=?, updated=?, workerId=NULL,
                    correlationId=NULL, ticketHash=NULL, leaseExpiresAt=NULL,
                    retryAt=NULL, lastErrorCode='SOURCE_URL_REPLACED',
                    lastErrorMessage='Supplier URL replaced by operator'
                WHERE id IN ({placeholders})
                """,
                (timestamp, timestamp, *active_job_ids),
            )
        updated = conn.execute(
            "UPDATE products SET url=?, updated=? WHERE id=? AND url=?",
            (canonical_url, timestamp, listing.product_id, previous_url),
        )
        if updated.rowcount != 1:
            raise ListingContractError("supplier URL changed concurrently; reload and retry")

        target_country = target_country_for_url(canonical_url)
        if provider in {"vevor", "amazon"} and target_country:
            conn.execute(
                """
                INSERT INTO supplierMonitorJobs (
                    productId, shopId, provider, targetCountry, sourceUrl,
                    sourceUpdatedAt, status, created, updated
                ) VALUES (?, ?, ?, ?, ?, ?, 'queued', ?, ?)
                """,
                (
                    listing.product_id,
                    shop_id,
                    provider,
                    target_country,
                    canonical_url,
                    timestamp,
                    timestamp,
                    timestamp,
                ),
            )
            queued = True

    schedule_initial_scrape(
        shop_id,
        listing.product_id,
        reason="supplier_url_changed",
        now=timestamp,
        database=database,
    )
    record_activity_event(
        shop_id,
        "association",
        "supplier_url_changed",
        "Supplier product URL changed",
        subject_type="ebay_listing",
        subject_id=normalized_ebay_id,
        marketplace_id=listing.marketplace_id,
        source="seller_web",
        actor="user",
        before={"productId": listing.product_id, "sourceUrl": previous_url},
        after={"productId": listing.product_id, "sourceUrl": canonical_url},
        details={
            "provider": provider,
            "supplierCheckQueued": queued,
            "ebayWritePerformed": False,
        },
        source_key=(
            f"supplier_url_changed:{shop_id}:{normalized_ebay_id}:"
            f"{listing.product_id}:{timestamp}"
        ),
        database=database,
    )
    return UpdatedProductSourceUrl(
        shop_id,
        normalized_ebay_id,
        listing.product_id,
        provider,
        previous_url,
        canonical_url,
        True,
        queued,
    )


def _associate_listing_to_existing_url_product(
    *,
    listing,
    shop_id: int,
    ebay_id: str,
    current_product_id: int,
    target_product_id: int,
    target_reference: str,
    provider: str,
    previous_url: str,
    canonical_url: str,
    timestamp: int,
    database: str | Path,
) -> UpdatedProductSourceUrl:
    """Reuse the canonical product when an edited URL already belongs to it."""

    initialize_initial_scrape_schema(database)
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        target = conn.execute(
            """
            SELECT product.reference
            FROM products product
            JOIN catalogProduct catalogProduct ON catalogProduct.productId=product.id
            JOIN catalogs catalog ON catalog.id=catalogProduct.catalogId
            WHERE catalog.shopId=? AND product.id=? AND product.url=?
            """,
            (shop_id, target_product_id, canonical_url),
        ).fetchone()
        if target is None:
            raise ListingContractError("existing supplier product changed; reload and retry")
        updated = conn.execute(
            """
            UPDATE listings SET productId=?, updated=?
            WHERE shopId=? AND CAST(ebayId AS TEXT)=? AND productId=?
            """,
            (target_product_id, timestamp, shop_id, ebay_id, current_product_id),
        )
        if updated.rowcount != 1:
            raise ListingContractError("listing association changed concurrently; reload and retry")
        store_confirmed_listing_association(
            conn, shop_id, ebay_id, target_product_id, "seller_web"
        )

        same_shop_source_remains = conn.execute(
            "SELECT 1 FROM listings WHERE shopId=? AND productId=? LIMIT 1",
            (shop_id, current_product_id),
        ).fetchone()
        if same_shop_source_remains is None:
            conn.execute(
                "DELETE FROM ebayInitialScrapeRequests WHERE shopId=? AND productId=?",
                (shop_id, current_product_id),
            )

        active_source_remains = conn.execute(
            """
            SELECT 1
            FROM listings linked
            JOIN ebayDiscoveredListings discovered
              ON discovered.shopId=linked.shopId
             AND discovered.ebayId=CAST(linked.ebayId AS TEXT)
            WHERE linked.productId=? AND discovered.remoteState='active'
              AND discovered.linkStatus='linked'
            LIMIT 1
            """,
            (current_product_id,),
        ).fetchone()
        if active_source_remains is None:
            active_job_ids = [
                int(row[0])
                for row in conn.execute(
                    """
                    SELECT id FROM supplierMonitorJobs
                    WHERE productId=? AND IFNULL(jobKind, 'catalog')='catalog'
                      AND status IN ('queued', 'leased', 'received', 'needs_action')
                    """,
                    (current_product_id,),
                ).fetchall()
            ]
            if active_job_ids:
                placeholders = ",".join("?" for _ in active_job_ids)
                conn.execute(
                    f"""
                    UPDATE supplierMonitorObservations
                    SET applyStatus='failed', appliedAt=?,
                        applyError='listing reassociated to existing supplier product'
                    WHERE applyStatus='pending' AND jobId IN ({placeholders})
                    """,
                    (timestamp, *active_job_ids),
                )
                conn.execute(
                    f"""
                    UPDATE supplierMonitorJobs
                    SET status='failed', completedAt=?, updated=?, workerId=NULL,
                        correlationId=NULL, ticketHash=NULL, leaseExpiresAt=NULL,
                        retryAt=NULL, lastErrorCode='SOURCE_NO_LONGER_MONITORED',
                        lastErrorMessage='Listing reassociated to existing supplier product'
                    WHERE id IN ({placeholders})
                    """,
                    (timestamp, timestamp, *active_job_ids),
                )

    reconcile_discovered_listing_links(shop_id, database=database)
    record_activity_event(
        shop_id,
        "association",
        "listing_associated_to_existing_supplier_product",
        "Listing associated with existing supplier product",
        subject_type="ebay_listing",
        subject_id=ebay_id,
        marketplace_id=listing.marketplace_id,
        source="seller_web",
        actor="user",
        before={"productId": current_product_id, "sourceUrl": previous_url},
        after={
            "productId": target_product_id,
            "reference": target_reference,
            "sourceUrl": canonical_url,
        },
        details={
            "provider": provider,
            "action": "association_updated",
            "supplierUrlUpdated": False,
            "ebayWritePerformed": False,
        },
        source_key=(
            f"listing_existing_source_association:{shop_id}:{ebay_id}:"
            f"{target_product_id}:{timestamp}"
        ),
        database=database,
    )
    return UpdatedProductSourceUrl(
        shop_id,
        ebay_id,
        target_product_id,
        provider,
        previous_url,
        canonical_url,
        True,
        False,
        action="association_updated",
        target_reference=target_reference,
    )


def _canonical_product_source_url(source_url: object) -> tuple[str, str]:
    value = str(source_url or "").strip()
    if not value:
        raise ListingContractError("supplier URL is required")
    allowed, _adapter = resolve_source_adapter(value)
    if allowed.provider_id == "vevor":
        _source_id, canonical = canonicalize_vevor_product_url(value)
    elif allowed.provider_id == "amazon":
        _source_id, canonical = canonicalize_amazon_product_url(value)
    elif allowed.provider_id == "aliexpress":
        _source_id, canonical = canonicalize_aliexpress_product_url(value)
    else:  # The allowlist cannot reach this branch without a matching adapter.
        raise ListingContractError("supplier URL provider is not supported")
    return allowed.provider_id, canonical


def _infer_provider(title: str, database: str | Path) -> tuple[int, str] | None:
    normalized_title = str(title).casefold()
    if not normalized_title:
        return None
    with connect_database(database) as conn:
        providers = conn.execute(
            "SELECT id, label FROM providers WHERE TRIM(label) <> '' ORDER BY LENGTH(label) DESC"
        ).fetchall()
    matches = [(int(row[0]), str(row[1])) for row in providers if str(row[1]).casefold() in normalized_title]
    return matches[0] if len(matches) == 1 else None


def _duplicate_product_message(row, requested_ebay_id: str) -> str:
    existing_ebay_id = str(row[0])
    reference = str(row[1] or "product")
    marketplace = str(row[2] or "marketplace unknown")
    remote_state = str(row[3] or "state unknown")
    return (
        f"Product {reference} is already associated with eBay Item {existing_ebay_id} "
        f"({marketplace}, {remote_state}); resolve that association before linking it "
        f"to Item {requested_ebay_id}"
    )


def _association_result(
    shop_id: int, ebay_id: str, product_id: int, created: bool, database: str | Path
) -> ConfirmedListingAssociation:
    with connect_database(database) as conn:
        row = conn.execute(
            """
            SELECT product.reference, quantity.label
            FROM listings listing
            JOIN products product ON product.id=listing.productId
            JOIN quantities quantity ON quantity.id=listing.quantityId
            WHERE listing.shopId=? AND CAST(listing.ebayId AS TEXT)=? AND listing.productId=?
            """,
            (shop_id, ebay_id, product_id),
        ).fetchone()
    if row is None:
        raise ListingContractError("listing association could not be reloaded")
    return ConfirmedListingAssociation(shop_id, ebay_id, product_id, str(row[0]), str(row[1]), created)
