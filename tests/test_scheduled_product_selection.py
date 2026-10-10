import sqlite3

from projects.seller_workspace.product.selection_repository import (
    LISTED_PRODUCT_MAX_AGE_SECONDS,
    VEVOR_LISTED_PRODUCT_MAX_AGE_SECONDS,
    get_due_active_listing_product_ids,
    get_selected_products_trackings,
    is_amazon_source_url,
    is_vevor_source_url,
)


def database(tmp_path):
    path = tmp_path / "database.db"
    with sqlite3.connect(path) as conn:
        conn.executescript("""
            CREATE TABLE products (
                id INTEGER PRIMARY KEY, url TEXT, online INTEGER,
                updated INTEGER, created INTEGER
            );
            CREATE TABLE listings (shopId INTEGER, productId INTEGER, ebayId TEXT);
            CREATE TABLE features (id INTEGER PRIMARY KEY, functionName TEXT);
            CREATE TABLE shopFeatures (shopId INTEGER, featureId INTEGER, start INTEGER, end INTEGER);
            CREATE TABLE LastUnavailableTracking (productId INTEGER, max_created INTEGER);
            CREATE TABLE trackings (id INTEGER PRIMARY KEY, productId INTEGER, available INTEGER);
            CREATE TABLE productScrapeRetries (productId INTEGER PRIMARY KEY, status TEXT);

            INSERT INTO products VALUES
                (1, 'https://one.example', 1, 100, 100),
                (2, 'https://two.example', 1, 100, 100),
                (3, 'https://retry.example', 1, 100, 100);
            INSERT INTO listings VALUES (11, 1, '111'), (11, 2, '222'), (12, 1, '333');
            INSERT INTO features VALUES (1, 'access');
            INSERT INTO shopFeatures VALUES
                (11, 1, 0, 4102444800),
                (12, 1, 0, 4102444800);
            INSERT INTO trackings VALUES (1, 1, 1), (2, 1, 0);
        """)
    return path


def test_shop_products_are_deduplicated_and_due_retries_are_merged(tmp_path):
    products, trackings = get_selected_products_trackings(
        [11, 12],
        {1: 2, 3: 0},
        database=database(tmp_path),
    )

    assert [row[0] for row in products] == [1, 2, 3]
    assert products[0][-1] == 2
    assert len(products[1]) == 5
    assert products[2][-1] == 0
    assert trackings[1] == 0


def test_stale_products_from_active_shop_listings_are_selected_every_five_minute_check(tmp_path):
    path = database(tmp_path)
    with sqlite3.connect(path) as conn:
        conn.execute(
            "UPDATE products SET updated = ? WHERE id = 2",
            (50000 - LISTED_PRODUCT_MAX_AGE_SECONDS + 1,),
        )
        conn.execute("UPDATE shopFeatures SET end = 49999 WHERE shopId = 12")

    assert get_due_active_listing_product_ids(now=50000, database=path) == [1]


def test_vevor_listed_products_are_due_every_four_hours(tmp_path):
    path = database(tmp_path)
    now = 80_000
    assert VEVOR_LISTED_PRODUCT_MAX_AGE_SECONDS == 4 * 60 * 60
    with sqlite3.connect(path) as conn:
        conn.execute("DELETE FROM listings")
        conn.execute("DELETE FROM products")
        conn.executemany(
            "INSERT INTO products VALUES (?, ?, 1, ?, 100)",
            (
                (1, "https://www.vevor.fr/item-p_1", now - VEVOR_LISTED_PRODUCT_MAX_AGE_SECONDS),
                (2, "https://www.vevor.co.uk/item-p_2", now - VEVOR_LISTED_PRODUCT_MAX_AGE_SECONDS + 1),
                (3, "https://www.vevor.de/item-p_3", now - VEVOR_LISTED_PRODUCT_MAX_AGE_SECONDS),
                (4, "https://vevor.com/item-p_4", now - VEVOR_LISTED_PRODUCT_MAX_AGE_SECONDS),
                (5, "https://www.amazon.de/dp/X", now - VEVOR_LISTED_PRODUCT_MAX_AGE_SECONDS),
                (6, "https://www.amazon.de/dp/Y", now - LISTED_PRODUCT_MAX_AGE_SECONDS),
            ),
        )
        conn.executemany(
            "INSERT INTO listings VALUES (11, ?, ?)",
            ((1, "111"), (2, "222"), (3, "333"), (4, "444"), (5, "555"), (6, "666")),
        )

    assert is_vevor_source_url("https://shop.vevor.it/item-p_9")
    assert not is_vevor_source_url("https://www.amazon.fr/dp/Z")
    assert is_amazon_source_url("https://www.amazon.de/dp/Y")
    assert get_due_active_listing_product_ids(now=now, database=path) == [1, 3, 4]


def test_explicit_stale_product_batch_does_not_mark_products_as_captcha_retries(tmp_path):
    products, _ = get_selected_products_trackings(
        product_ids=[1, 3],
        database=database(tmp_path),
    )

    assert [row[0] for row in products] == [1, 3]
    assert all(len(row) == 5 for row in products)


def test_stale_selection_leaves_captcha_products_to_their_retry_schedule(tmp_path):
    path = database(tmp_path)
    with sqlite3.connect(path) as conn:
        conn.execute("INSERT INTO productScrapeRetries VALUES (1, 'pending')")
        conn.execute("INSERT INTO productScrapeRetries VALUES (2, 'exhausted')")

    assert get_due_active_listing_product_ids(now=50000, database=path) == []


def test_paused_listing_is_not_selected_for_supplier_scraping(tmp_path):
    path = database(tmp_path)
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TABLE ebayListingProtections (shopId INTEGER, ebayId TEXT)"
        )
        conn.execute("INSERT INTO ebayListingProtections VALUES (11, '111')")
        conn.execute("INSERT INTO ebayListingProtections VALUES (12, '333')")

    assert get_due_active_listing_product_ids(now=50000, database=path) == [2]


def test_ended_listing_is_not_selected_for_supplier_scraping(tmp_path):
    path = database(tmp_path)
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TABLE ebayDiscoveredListings (shopId INTEGER, ebayId TEXT, remoteState TEXT)"
        )
        conn.execute("INSERT INTO ebayDiscoveredListings VALUES (11, '111', 'ended')")
        conn.execute("INSERT INTO ebayDiscoveredListings VALUES (12, '333', 'ended')")

    assert get_due_active_listing_product_ids(now=50000, database=path) == [2]
