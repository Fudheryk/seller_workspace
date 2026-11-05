from projects.seller_workspace.core.database import connect_database
import csv
import time
from collections import defaultdict

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.core.logging import LogLevel, console
from projects.seller_workspace.core.retry import retry_operation
from projects.seller_workspace.services.email import send_email
from projects.seller_workspace.services.ebay.discovered_listings import initialize_discovered_listings_table
from projects.seller_workspace.services.ebay.listing_protection import (
    initialize_listing_protection_table,
    isolate_missing_listings_after_discovery,
)
from projects.seller_workspace.services.ebay.initial_scrape import initialize_initial_scrape_schema
from projects.seller_workspace.services.ebay.listing_pricing import (
    ensure_listing_pricing_connection,
    listing_sale_price_sql,
    refresh_managed_listing_prices,
)
from projects.seller_workspace.services.ebay.stock_strategy import (
    MarketplaceStockSettings,
    auto_stock_should_be_available,
    initialize_marketplace_stock_settings,
)
from projects.seller_workspace.shop.billing import get_shop_plan_limit


def fetch_listing_products(cursor, shop_id):
    ensure_listing_pricing_connection(cursor.connection)
    sale_price = listing_sale_price_sql()
    tables = {
        str(row[0])
        for row in cursor.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view')").fetchall()
    }
    stock_settings = {}
    if "ebayMarketplaceStockSettings" in tables:
        stock_settings = {
            str(row[0]): MarketplaceStockSettings(shop_id, str(row[0]), int(row[1]), int(row[2]))
            for row in cursor.execute(
                """SELECT marketplaceId, shippingDelayBusinessDays, minimumAutoStockConfidence
                   FROM ebayMarketplaceStockSettings WHERE shopId=?""",
                (shop_id,),
            ).fetchall()
        }
    lut_columns = {
        str(row[1]) for row in cursor.execute("PRAGMA table_info(LastUnavailableTracking)").fetchall()
    }
    marketplace_sql = (
        "(SELECT marketplaceId FROM ebayDiscoveredListings d "
        "WHERE d.shopId=l.shopId AND d.ebayId=CAST(l.ebayId AS TEXT) LIMIT 1)"
        if "ebayDiscoveredListings" in tables else "NULL"
    )
    if "products_average_durations" in tables:
        average_sql = "(SELECT avg_unavail FROM products_average_durations pa WHERE pa.id=p.id)"
        available_index_sql = "(SELECT idx_avail FROM products_average_durations pa WHERE pa.id=p.id)"
        unavailable_index_sql = "(SELECT idx_unavail FROM products_average_durations pa WHERE pa.id=p.id)"
    else:
        average_sql = available_index_sql = unavailable_index_sql = "NULL"
    unavailable_since_sql = "lut.max_created" if "max_created" in lut_columns else "NULL"
    legacy_index_sql = "lut.idx_unavail" if "idx_unavail" in lut_columns else "NULL"
    legacy_updated_sql = "lut.max_updated" if "max_updated" in lut_columns else "NULL"
    legacy_restock_sql = "lut.restock" if "restock" in lut_columns else "NULL"
    cursor.execute(
        f"""
        SELECT
            'Revise' AS Action,
            l.ebayId,
            q.label,
            COALESCE(p.quantity, 0),
            p.title,
            sp.defaultQuantity,
            {sale_price} AS calculatedPrice,
            {marketplace_sql} AS marketplaceId,
            {average_sql} AS avgUnavailable,
            {available_index_sql} AS idxAvailable,
            {unavailable_index_sql} AS idxUnavailable,
            {unavailable_since_sql} AS unavailableSince,
            {legacy_index_sql} AS legacyUnavailableIndex,
            {legacy_updated_sql} AS legacyUpdated,
            {legacy_restock_sql} AS legacyRestock
        FROM
            listings l
        JOIN
            products p ON l.productId = p.id
        JOIN
            shopParameters sp ON l.shopId = sp.shopId
        LEFT JOIN quantities q ON q.id=l.quantityId
        LEFT JOIN
            LastUnavailableTracking lut ON lut.productId = p.id
        WHERE
            l.shopId = ?
            AND IFNULL(q.label, 'Suiveur') <> 'Validation req.'
            AND l.ebayId IS NOT NULL
            AND TRIM(CAST(l.ebayId AS TEXT)) <> ''
            AND CAST(l.ebayId AS TEXT) NOT GLOB '*[^0-9]*'
            AND CAST(l.ebayId AS TEXT) NOT LIKE '999%'
            AND NOT EXISTS (
                SELECT 1 FROM ebayListingProtections protection
                WHERE protection.shopId=l.shopId
                  AND protection.ebayId=CAST(l.ebayId AS TEXT)
            )
            AND NOT EXISTS (
                SELECT 1 FROM ebayDiscoveredListings discovered
                WHERE discovered.shopId=l.shopId
                  AND discovered.ebayId=CAST(l.ebayId AS TEXT)
                  AND (
                      discovered.remoteState <> 'active'
                      OR discovered.linkStatus IN ('conflict', 'ignored')
                  )
            )
            AND NOT EXISTS (
                SELECT 1 FROM ebayInitialScrapeRequests initialScrape
                WHERE initialScrape.shopId=l.shopId
                  AND initialScrape.productId=l.productId
                  AND initialScrape.status <> 'completed'
            );
    """,
        (shop_id,),
    )
    now = int(time.time())
    results = []
    for row in cursor.fetchall():
        (
            action, ebay_id, mode, supplier_quantity, title, default_quantity,
            calculated_price, marketplace_id, average_unavailable, idx_available,
            idx_unavailable, unavailable_since, legacy_index, legacy_updated,
            legacy_restock,
        ) = row
        mode = str(mode or "Suiveur")
        supplier_quantity = max(0, int(supplier_quantity or 0))
        default_quantity = max(0, int(default_quantity or 0))
        if mode == "Toujours":
            quantity = default_quantity
        elif mode == "Auto":
            if supplier_quantity > 0:
                quantity = supplier_quantity
            else:
                settings = stock_settings.get(
                    str(marketplace_id or ""),
                    MarketplaceStockSettings(shop_id, str(marketplace_id or "")),
                )
                confidence = sum(
                    int(value) for value in (idx_available, idx_unavailable) if value is not None
                ) or None
                predicted = auto_stock_should_be_available(
                    unavailable_since=unavailable_since,
                    average_unavailable_days=average_unavailable,
                    confidence_index=confidence,
                    settings=settings,
                    now=now,
                )
                if unavailable_since is None and legacy_restock is not None:
                    predicted = bool(
                        legacy_index is not None
                        and int(legacy_index) * 2 >= settings.minimum_auto_stock_confidence
                        and legacy_updated is not None
                        and int(legacy_updated) + 86400 > now
                        and float(legacy_restock) + settings.shipping_delay_business_days >= 0
                    )
                quantity = 1 if predicted and str(title or "") != "AMAZON_CAPTCHA" else 0
        else:  # Suiveur is the default and mirrors the supplier quantity exactly.
            quantity = supplier_quantity
        price = float(calculated_price) if quantity > 0 and calculated_price is not None else 9.99
        results.append((action, ebay_id, quantity, price))
    return results


def get_shop_listing_qty_price(shop_id, *, database=None):
    database = DATABASE if database is None else database
    products = None
    try:
        refresh_managed_listing_prices(shop_id, database=database)
        initialize_marketplace_stock_settings(database)
        initialize_discovered_listings_table(database)
        initialize_listing_protection_table(database)
        initialize_initial_scrape_schema(database)
        isolate_missing_listings_after_discovery(shop_id, database=database)
        with connect_database(database) as conn:
            cursor = conn.cursor()
            console(LogLevel.INFO, f"Fetching listing products for shop_id: {shop_id}")
            products = retry_operation(fetch_listing_products, cursor, shop_id)
            console(LogLevel.INFO, f"Retrieved {len(products)} products")
    except Exception as e:
        console(LogLevel.ERROR, f"Error while getting shop listing: {e}")
    return products


def filter_lowest_price_listings(products):
    ebay_listings = defaultdict(list)
    for product in products:
        ebay_listings[product[1]].append(product)

    filtered_listings = []
    for ebay_id, listings in ebay_listings.items():
        listings.sort(key=lambda x: (x[3], -x[2]))
        best_listing = next((listing for listing in listings if listing[2] > 0), listings[0])
        if best_listing[2] == 0:
            best_listing = (best_listing[0], best_listing[1], 0, best_listing[3])
        filtered_listings.append(best_listing)
    return filtered_listings


def limit_products_to_shop_plan(products, plan_limit):
    if not plan_limit:
        return products
    return products[: int(plan_limit)]


def get_shop_update_rows(shop_id, products=None, *, database=None):
    if products is None:
        products = (
            get_shop_listing_qty_price(shop_id)
            if database is None
            else get_shop_listing_qty_price(shop_id, database=database)
        )
    products = products or []
    filtered_products = filter_lowest_price_listings(products)
    return limit_products_to_shop_plan(filtered_products, get_shop_plan_limit(shop_id))


def get_shop_update_rows_for_products(shop_id, product_ids, *, database=None):
    """Return canonical update rows for eBay items affected by selected products."""

    normalized_ids = sorted({int(product_id) for product_id in product_ids})
    if not normalized_ids:
        return []
    placeholders = ",".join("?" for _ in normalized_ids)
    effective_database = DATABASE if database is None else database
    with connect_database(effective_database) as conn:
        rows = conn.execute(
            f"""
            SELECT DISTINCT CAST(ebayId AS TEXT)
            FROM listings
            WHERE shopId = ? AND productId IN ({placeholders})
              AND ebayId IS NOT NULL
            """,
            (shop_id, *normalized_ids),
        ).fetchall()
    affected_ebay_ids = {row[0] for row in rows}
    return [
        row
        for row in (
            get_shop_update_rows(shop_id)
            if database is None
            else get_shop_update_rows(shop_id, database=database)
        )
        if str(row[1]) in affected_ebay_ids
    ]


def fetch_platform_parameters(cursor, shop_id):
    cursor.execute(
        """
        SELECT s.platformId, pp.csvHeader, pp.csvDelimiter
        FROM shops s
        JOIN platformParameters pp ON s.platformId = pp.platformId
        WHERE s.id = ?
    """,
        (shop_id,),
    )
    return cursor.fetchone()


def fetch_csv_columns(cursor, platform_id):
    cursor.execute(
        """
        SELECT label
        FROM platformCsvColumns
        WHERE platformId = ?
        ORDER BY `order`
    """,
        (platform_id,),
    )
    return [row[0] for row in cursor.fetchall()]


def generate_shop_export(shop_id):
    export = f"export-{int(time.time())}.csv"
    try:
        console(LogLevel.INFO, f"Starting generate_shop_export for shop_id: {shop_id}")
        with connect_database(DATABASE) as conn:
            cursor = conn.cursor()
            console(LogLevel.INFO, f"Fetching platform parameters for shop_id: {shop_id}")
            platform_data = retry_operation(fetch_platform_parameters, cursor, shop_id)
            if not platform_data:
                error_message = f"Error while getting platform parameters, shopId: {shop_id}"
                console(LogLevel.ERROR, error_message)
                raise ValueError(error_message)

            platform_id, csv_header, csv_delimiter = platform_data
            console(
                LogLevel.INFO,
                f"Retrieved platform parameters: platform_id={platform_id}, csv_header={csv_header}, csv_delimiter={csv_delimiter}",
            )

            console(LogLevel.INFO, f"Fetching CSV columns for platform_id: {platform_id}")
            csv_columns = retry_operation(fetch_csv_columns, cursor, platform_id)
            console(LogLevel.INFO, f"Retrieved CSV columns: {csv_columns}")

            products = get_shop_listing_qty_price(shop_id) or []
            console(LogLevel.DEBUG, f"Retrieved {len(products)} products before filtering")

            filtered_products = get_shop_update_rows(shop_id, products)
            console(LogLevel.INFO, f"Retrieved {len(filtered_products)} products")

            with open(export, "w", newline="") as csvfile:
                csv_writer = csv.writer(csvfile, delimiter=csv_delimiter)
                console(LogLevel.INFO, f"Opened CSV file for writing: {export}")
                if csv_header:
                    csvfile.write(csv_header + "\n")
                    console(LogLevel.INFO, f"Wrote CSV header: {csv_header}")
                csv_writer.writerow(csv_columns)
                console(LogLevel.INFO, f"Wrote CSV columns: {csv_columns}")
                for product in filtered_products:
                    csv_writer.writerow(product)
                    console(LogLevel.INFO, f"Wrote product data: {product}")

        console(LogLevel.INFO, "CSV exported successfully")
        return export
    except Exception as e:
        console(LogLevel.ERROR, f"Error while exporting CSV: {e}")
        return None


def generate_export_body(shop_id):
    products = get_shop_listing_qty_price(shop_id)
    return f"<html>Export en PJ - {len(products)} produits</html>"


def generate_export_subject(shop_id):
    if shop_id == 11:
        return "Export - Shop #11 MALANU LTD (EBAY UK)"
    if shop_id == 12:
        return "Export - Shop #12 LEXISTIN (EBAY FR)"
    return "Export - Shop Undefined"


def send_export(shop_id, file_export):
    subject = generate_export_subject(shop_id)
    body = generate_export_body(shop_id)
    send_email(shop_id, subject, body, file_export, None, None)
