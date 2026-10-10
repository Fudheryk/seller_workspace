import sqlite3

from projects.seller_workspace.services.ebay.initial_scrape import (
    claim_due_initial_scrapes,
    complete_retrying_initial_scrapes,
    finish_initial_scrapes,
    get_initial_scrape_request,
    refresh_retrying_initial_scrapes,
    schedule_initial_scrape,
)
from projects.seller_workspace.services.ebay.discovered_listings import initialize_discovered_listings_table
from projects.seller_workspace.services.ebay.listing_protection import initialize_listing_protection_table
from projects.seller_workspace.shop.export import fetch_listing_products


def _database(tmp_path):
    database = tmp_path / "initial-scrape.db"
    with sqlite3.connect(database) as conn:
        conn.execute(
            """
            CREATE TABLE productScrapeRetries (
                productId INTEGER PRIMARY KEY, status TEXT, nextRetryAt INTEGER
            )
            """
        )
    return database


def test_initial_scrape_is_scheduled_claimed_and_completed(tmp_path):
    database = _database(tmp_path)
    scheduled = schedule_initial_scrape(
        1, 42, reason="listing_associated", now=100, database=database
    )
    assert (scheduled.status, scheduled.next_attempt_at) == ("pending", 100)

    assert claim_due_initial_scrapes(now=99, database=database) == ()
    claimed = claim_due_initial_scrapes(now=100, database=database)
    assert len(claimed) == 1
    assert claimed[0].status == "running"
    assert claimed[0].attempt_count == 1

    finish_initial_scrapes(
        claimed, processed_product_ids=[42], now=110, database=database
    )
    completed = get_initial_scrape_request(1, 42, database=database)
    assert completed.status == "completed"
    assert completed.last_completed_at == 110


def test_amazon_initial_scrape_is_delegated_to_browser_extension(tmp_path):
    database = _database(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.execute("CREATE TABLE products (id INTEGER PRIMARY KEY, url TEXT)")
        conn.execute("INSERT INTO products VALUES (42, 'https://www.amazon.co.uk/dp/ABC')")
    schedule_initial_scrape(1, 42, reason="listing_associated", now=100, database=database)

    assert claim_due_initial_scrapes(now=100, database=database) == ()
    completed = get_initial_scrape_request(1, 42, database=database)
    assert completed.status == "completed"
    assert completed.last_completed_at == 100


def test_captcha_keeps_initial_check_visible_until_retry_succeeds(tmp_path):
    database = _database(tmp_path)
    request = schedule_initial_scrape(
        1, 42, reason="listing_associated", now=100, database=database
    )
    request = claim_due_initial_scrapes(now=100, database=database)[0]
    with sqlite3.connect(database) as conn:
        conn.execute("INSERT INTO productScrapeRetries VALUES (42, 'pending', 400)")

    finish_initial_scrapes(
        [request], processed_product_ids=[42], captcha_product_ids=[42], now=110, database=database
    )
    retrying = get_initial_scrape_request(1, 42, database=database)
    assert (retrying.status, retrying.next_attempt_at) == ("retrying", 400)

    complete_retrying_initial_scrapes([42], now=450, database=database)
    assert get_initial_scrape_request(1, 42, database=database).status == "completed"


def test_exhausted_later_captcha_retry_marks_initial_check_failed(tmp_path):
    database = _database(tmp_path)
    schedule_initial_scrape(1, 42, reason="listing_associated", now=100, database=database)
    claimed = claim_due_initial_scrapes(now=100, database=database)
    with sqlite3.connect(database) as conn:
        conn.execute("INSERT INTO productScrapeRetries VALUES (42, 'pending', 400)")
    finish_initial_scrapes(claimed, processed_product_ids=[42], captcha_product_ids=[42], now=110, database=database)
    with sqlite3.connect(database) as conn:
        conn.execute("UPDATE productScrapeRetries SET status='exhausted', nextRetryAt=NULL WHERE productId=42")

    refresh_retrying_initial_scrapes([42], now=500, database=database)

    failed = get_initial_scrape_request(1, 42, database=database)
    assert failed.status == "failed"
    assert failed.last_error == "CAPTCHA retries exhausted"


def test_listing_is_not_exportable_until_initial_supplier_check_succeeds(tmp_path):
    database = tmp_path / "export-gate.db"
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE shops (id INTEGER PRIMARY KEY);
            CREATE TABLE products (id INTEGER PRIMARY KEY, quantity INTEGER, title TEXT, price REAL);
            CREATE TABLE listings (shopId INTEGER, productId INTEGER, ebayId TEXT, quantityId INTEGER, margin REAL);
            CREATE TABLE shopParameters (shopId INTEGER, defaultQuantity INTEGER, shippingDelay INTEGER);
            CREATE TABLE quantities (id INTEGER, label TEXT);
            CREATE TABLE LastUnavailableTracking (productId INTEGER, idx_unavail INTEGER, max_updated INTEGER, restock INTEGER);
            CREATE TABLE shopFeatures (shopId INTEGER, featureId INTEGER, start INTEGER, end INTEGER);
            CREATE TABLE features (id INTEGER, functionName TEXT);
            INSERT INTO shops VALUES (1);
            INSERT INTO products VALUES (42, 2, 'Product', 10.0);
            INSERT INTO listings VALUES (1, 42, '111', 1, 3.0);
            INSERT INTO shopParameters VALUES (1, 1, 2);
            INSERT INTO quantities VALUES (1, 'Suiveur');
            """
        )
    initialize_discovered_listings_table(database)
    initialize_listing_protection_table(database)
    schedule_initial_scrape(1, 42, reason="listing_associated", now=100, database=database)
    with sqlite3.connect(database) as conn:
        assert fetch_listing_products(conn.cursor(), 1) == []
        conn.execute(
            "UPDATE ebayInitialScrapeRequests SET status='completed' WHERE shopId=1 AND productId=42"
        )
        assert fetch_listing_products(conn.cursor(), 1) == [("Revise", "111", 2, 30.0)]
