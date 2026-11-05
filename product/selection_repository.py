import random
import sqlite3
import time

from projects.seller_workspace.core.database import DATABASE, connect_database
from projects.seller_workspace.core.logging import LogLevel, console
from projects.seller_workspace.core.retry import retry_operation

LAST_CHECK_HOURS_ONLINE = 0
LAST_CHECK_HOURS_OFFLINE = 0
MAX_URLS_TEST = 100
STOCK_PENDING_SCRAP = 1
LISTED_PRODUCT_MAX_AGE_SECONDS = 12 * 60 * 60
VEVOR_LISTED_PRODUCT_MAX_AGE_SECONDS = 4 * 60 * 60
VEVOR_SOURCE_HOST_MARKER = "vevor."
AMAZON_SOURCE_HOST_MARKER = "amazon."


def is_vevor_source_url(url: object) -> bool:
    """True for VEVOR storefronts: vevor.fr, vevor.co.uk, vevor.de, vevor.com, etc."""

    return VEVOR_SOURCE_HOST_MARKER in str(url or "").lower()


def is_amazon_source_url(url: object) -> bool:
    """Return whether a source belongs to an Amazon storefront.

    Amazon pages require a real browser session and are deliberately reserved
    for Supplier Monitor extensions.  The server-side scraper must never fetch
    them, regardless of storefront.
    """

    return AMAZON_SOURCE_HOST_MARKER in str(url or "").lower()


def fetch_shop_products_operation(cursor, shop_id, product_type, limit=None):
    has_discovered_listings = cursor.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ebayDiscoveredListings'"
    ).fetchone() is not None
    base_query = """
                SELECT
                    p.id,
                    p.url,
                    p.online,
                    COALESCE((strftime('%s', 'now') - lut.max_created) / 86400, 0) AS unavailableDays,
                    COALESCE((strftime('%s', 'now') - p.updated) / 3600, 0) AS lastCheckHours
                FROM products p
                INNER JOIN {}
                INNER JOIN shopFeatures sf ON sf.shopId = {}.shopId
                    AND sf.start <= strftime('%s', 'now')
                    AND sf.end >= strftime('%s', 'now')
                INNER JOIN features f ON f.id = sf.featureId AND f.functionName = 'access'
                LEFT OUTER JOIN LastUnavailableTracking lut ON lut.productId = p.id
                WHERE {}.shopId = ?
                ORDER BY p.id DESC
                """
    if product_type == "products":
        join_clause = "catalogProduct cp ON p.id = cp.productId INNER JOIN catalogs c ON c.id = cp.catalogId"
        join_table = "c"
    elif product_type == "listings":
        join_clause = "listings l ON l.productId = p.id"
        join_table = "l"
        if has_discovered_listings:
            base_query = base_query.replace(
                "WHERE {}.shopId = ?",
                """WHERE {}.shopId = ?
                AND NOT EXISTS (
                    SELECT 1 FROM ebayDiscoveredListings discovered
                    WHERE discovered.shopId=l.shopId
                      AND discovered.ebayId=CAST(l.ebayId AS TEXT)
                      AND discovered.remoteState<>'active'
                )""",
            )
    query = base_query.format(join_clause, join_table, join_table)
    if limit:
        query += f" LIMIT {limit}"
    cursor.execute(query, (shop_id,))
    rows = cursor.fetchall()
    return rows, len(rows)


def fetch_shop_products(cursor, shop_id, product_type, limit=None):
    valid_product_types = ["products", "listings"]
    if product_type not in valid_product_types:
        raise ValueError("Type de produit invalide. Les valeurs acceptées sont 'products' ou 'listings'.")
    rows = []
    try:
        rows, row_number = retry_operation(fetch_shop_products_operation, cursor, shop_id, product_type, limit)
        console(LogLevel.INFO, f"{row_number} lignes trouvées dans {product_type}", False)
    except Exception as e:
        console(LogLevel.ERROR, f"Error while fetching shop products: {e}")
    return rows


def fetch_listing_products_for_shops(cursor, shop_ids):
    """Return each listed product once across active shops."""

    normalized_ids = sorted({int(shop_id) for shop_id in shop_ids})
    if not normalized_ids:
        return []
    placeholders = ",".join("?" for _ in normalized_ids)
    cursor.execute(
        f"""
        SELECT DISTINCT
            p.id,
            p.url,
            p.online,
            COALESCE((strftime('%s', 'now') - lut.max_created) / 86400, 0) AS unavailableDays,
            COALESCE((strftime('%s', 'now') - p.updated) / 3600, 0) AS lastCheckHours
        FROM products p
        JOIN listings listing ON listing.productId = p.id
        JOIN shopFeatures shopFeature ON shopFeature.shopId = listing.shopId
            AND shopFeature.start <= strftime('%s', 'now')
            AND shopFeature.end >= strftime('%s', 'now')
        JOIN features feature ON feature.id = shopFeature.featureId
            AND feature.functionName = 'access'
        LEFT JOIN LastUnavailableTracking lut ON lut.productId = p.id
        WHERE listing.shopId IN ({placeholders})
        ORDER BY p.updated ASC, p.id
        """,
        normalized_ids,
    )
    return cursor.fetchall()


def fetch_products_by_ids(cursor, product_ids):
    normalized_ids = sorted({int(product_id) for product_id in product_ids})
    if not normalized_ids:
        return []
    placeholders = ",".join("?" for _ in normalized_ids)
    cursor.execute(
        f"""
        SELECT
            p.id,
            p.url,
            p.online,
            COALESCE((strftime('%s', 'now') - lut.max_created) / 86400, 0) AS unavailableDays,
            COALESCE((strftime('%s', 'now') - p.updated) / 3600, 0) AS lastCheckHours
        FROM products p
        LEFT JOIN LastUnavailableTracking lut ON lut.productId = p.id
        WHERE p.id IN ({placeholders})
        ORDER BY p.updated ASC, p.id
        """,
        normalized_ids,
    )
    return cursor.fetchall()


def get_due_active_listing_product_ids(
    *,
    now=None,
    max_age_seconds=LISTED_PRODUCT_MAX_AGE_SECONDS,
    vevor_max_age_seconds=VEVOR_LISTED_PRODUCT_MAX_AGE_SECONDS,
    database=DATABASE,
):
    """Return stale listed products from active shops, deduplicated across shops."""

    if max_age_seconds < 3600:
        raise ValueError("listed product max age must be at least one hour")
    if vevor_max_age_seconds < 3600:
        raise ValueError("VEVOR listed product max age must be at least one hour")
    current_time = int(time.time()) if now is None else int(now)
    with connect_database(database) as conn:
        protection_filter = ""
        if conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ebayListingProtections'"
        ).fetchone():
            protection_filter = """
              AND NOT EXISTS (
                  SELECT 1 FROM ebayListingProtections protection
                  WHERE protection.shopId=listing.shopId
                    AND protection.ebayId=CAST(listing.ebayId AS TEXT)
              )
            """
        discovered_filter = ""
        if conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ebayDiscoveredListings'"
        ).fetchone():
            discovered_filter = """
              AND NOT EXISTS (
                  SELECT 1 FROM ebayDiscoveredListings discovered
                  WHERE discovered.shopId=listing.shopId
                    AND discovered.ebayId=CAST(listing.ebayId AS TEXT)
                    AND discovered.remoteState<>'active'
              )
            """
        rows = conn.execute(
            f"""
            SELECT DISTINCT product.id
            FROM products product
            JOIN listings listing ON listing.productId = product.id
            JOIN shopFeatures shopFeature ON shopFeature.shopId = listing.shopId
            JOIN features feature ON feature.id = shopFeature.featureId
            WHERE feature.functionName = 'access'
              AND shopFeature.start <= ?
              AND shopFeature.end >= ?
              AND product.updated <= CASE
                  WHEN instr(LOWER(COALESCE(product.url, '')), ?) > 0 THEN ?
                  ELSE ?
              END
              AND instr(LOWER(COALESCE(product.url, '')), ?) = 0
              {protection_filter}
              {discovered_filter}
              AND NOT EXISTS (
                  SELECT 1
                  FROM productScrapeRetries scrapeRetry
                  WHERE scrapeRetry.productId = product.id
              )
            ORDER BY product.updated, product.id
            """,
            (
                current_time,
                current_time,
                VEVOR_SOURCE_HOST_MARKER,
                current_time - int(vevor_max_age_seconds),
                current_time - int(max_age_seconds),
                AMAZON_SOURCE_HOST_MARKER,
            ),
        ).fetchall()
    return [int(row[0]) for row in rows]


def get_selected_products_trackings(
    shop_ids=None,
    retry_attempts=None,
    product_ids=None,
    *,
    database=DATABASE,
):
    """Build one scrape batch from shop listings and/or due retry product IDs."""

    retry_attempts = {int(key): int(value) for key, value in (retry_attempts or {}).items()}
    with connect_database(database) as conn:
        cursor = conn.cursor()
        rows_by_id = {int(row[0]): tuple(row) for row in fetch_listing_products_for_shops(cursor, shop_ids or [])}
        for row in fetch_products_by_ids(cursor, product_ids or []):
            rows_by_id.setdefault(int(row[0]), tuple(row))
        for row in fetch_products_by_ids(cursor, retry_attempts):
            rows_by_id.setdefault(int(row[0]), tuple(row))
        products = [
            row + ((retry_attempts[product_id],) if product_id in retry_attempts else ())
            for product_id, row in rows_by_id.items()
        ]
        trackings = {product_id: available for product_id, available in fetch_product_trackings(cursor)}
    return products, trackings


def fetch_stock_pending_products_operation(cursor):
    cursor.execute("""
                    SELECT DISTINCT
                        p.id,
                        p.url,
                        p.online,
                        COALESCE((strftime('%s', 'now') - lut.max_created) / 86400, 0) AS unavailableDays,
                        COALESCE((strftime('%s', 'now') - p.updated) / 3600, 0) AS lastCheckHours
                    FROM products p
                    INNER JOIN listings l ON l.productId = p.id AND l.stockPending = 1
                    INNER JOIN shopFeatures sf ON sf.shopId = l.shopId
                    LEFT OUTER JOIN LastUnavailableTracking lut ON lut.productId = p.id
                    WHERE sf.shopId IN (
                        SELECT sf1.shopId
                        FROM shopFeatures sf1
                        INNER JOIN features f1 ON f1.id = sf1.featureId
                        WHERE f1.functionName = 'access'
                    ) AND sf.shopId IN (
                        SELECT sf2.shopId
                        FROM shopFeatures sf2
                        INNER JOIN features f2 ON f2.id = sf2.featureId
                        WHERE f2.functionName = 'alertRestock'
                    )
                    AND sf.start <= strftime('%s', 'now')
                    AND sf.end >= strftime('%s', 'now');
                    """)
    return cursor.fetchall()


def fetch_stock_pending_products(cursor):
    rows = []
    try:
        rows = retry_operation(fetch_stock_pending_products_operation, cursor)
        row_number = len(rows) if rows is not None else 0
        console(LogLevel.INFO, f"{row_number} produits trouvées dans stock pending products", False)
    except Exception as e:
        console(LogLevel.ERROR, f"Error while fetching stock pending products: {e}")
    return rows


def fetch_all_products_operation(cursor, limit=None):
    console(LogLevel.INFO, "Récupération de l'ensemble des produits", False)
    query = """
        SELECT
            p.id,
            p.url,
            p.online,
            COALESCE((strftime('%s', 'now') - lut.max_created) / 86400, 0) AS unavailableDays,
            COALESCE((strftime('%s', 'now') - p.updated) / 3600, 0) AS lastCheckHours
        FROM products p
        LEFT OUTER JOIN LastUnavailableTracking lut ON lut.productId = p.id
        WHERE
        (
            ( p.online = 1 AND (strftime('%s','now') - p.updated) / 3600.0 >= ? )
            OR ( p.online = 0 AND (strftime('%s','now') - p.updated) / 3600.0 >= ? )
            OR   p.created = p.updated
            OR   p.title = 'undefined'
            OR  (p.price = 0 AND p.quantity = 0)
        )
        ORDER BY p.updated ASC
    """
    if limit:
        query += f" LIMIT {limit}"
    console(LogLevel.INFO, query, True)
    cursor.execute(query, (LAST_CHECK_HOURS_ONLINE, LAST_CHECK_HOURS_OFFLINE))
    return cursor.fetchall()


def fetch_all_products(cursor, limit=None):
    rows = []
    try:
        rows = retry_operation(fetch_all_products_operation, cursor, limit)
        row_number = len(rows) if rows is not None else 0
        console(LogLevel.INFO, f"{row_number} lignes produits dans tous les produits", False)
    except Exception as e:
        console(LogLevel.ERROR, f"Error while fetching all products: {e}")
    return rows


def fetch_product_trackings_operation(cursor):
    query = """
    SELECT p.id, COALESCE(t.available, 0) AS available
    FROM products p
    LEFT JOIN (
        SELECT productId, available
        FROM trackings
        WHERE id IN (
            SELECT MAX(id)
            FROM trackings
            GROUP BY productId
        )
    ) t ON p.id = t.productId;
    """
    cursor.execute(query)
    return cursor.fetchall()


def fetch_product_trackings(cursor):
    rows = []
    try:
        rows = retry_operation(fetch_product_trackings_operation, cursor)
        row_number = len(rows) if rows is not None else 0
        console(LogLevel.INFO, f"{row_number} trackings trouvées dans les suivis de produits", False)
    except Exception as e:
        console(LogLevel.ERROR, f"Error while fetching product trackings: {e}")
    return rows


def get_products_trackings(shop_id, type, is_test_mode):
    conn = None
    try:
        products = None
        trackings = None
        conn = connect_database(DATABASE)
        cursor = conn.cursor()
        if shop_id:
            console(LogLevel.INFO, f"Fetching products for shop ID {shop_id}", False)
            if is_test_mode:
                console(LogLevel.INFO, f"Test mode enabled, limiting to {MAX_URLS_TEST} products", False)
                products = fetch_shop_products(cursor, shop_id, type, MAX_URLS_TEST)
            else:
                products = fetch_shop_products(cursor, shop_id, type)
        elif type == STOCK_PENDING_SCRAP:
            console(LogLevel.INFO, "Fetching stock pending products", False)
            products = fetch_stock_pending_products(cursor)
        else:
            console(LogLevel.INFO, "Fetching all products", False)
            if is_test_mode:
                console(LogLevel.INFO, f"Test mode enabled, limiting to {MAX_URLS_TEST} products", False)
                products = fetch_all_products(cursor, MAX_URLS_TEST)
            else:
                products = fetch_all_products(cursor)
        if products:
            console(LogLevel.INFO, f"Products to scrap: {len(products)} products", False)
            random.shuffle(products)
            trackings = {product_id: available for product_id, available in fetch_product_trackings(cursor)}
    except Exception as e:
        console(LogLevel.ERROR, f"Error while getting products trackings: {e}")
    finally:
        if conn:
            conn.close()
    return products, trackings


def empty_tracking_table():
    conn = None
    try:
        console(LogLevel.INFO, "Vidage de la table tracking", False)
        conn = connect_database(DATABASE)
        cursor = conn.cursor()
        cursor.execute("DELETE FROM trackings;")
        cursor.execute("DELETE FROM SQLITE_SEQUENCE WHERE name='trackings';")
        conn.commit()
    except sqlite3.Error as e:
        console(LogLevel.ERROR, f"An error occurred while deleting tables: {e}")
    finally:
        if conn:
            conn.close()
