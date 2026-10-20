import json
import sqlite3

from projects.seller_workspace.services.ebay.listing_history import archive_listing, list_listing_history


def _database(tmp_path):
    database = tmp_path / "listing-history.db"
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE shops (id INTEGER PRIMARY KEY);
            CREATE TABLE providers (id INTEGER PRIMARY KEY, label TEXT);
            CREATE TABLE products (
                id INTEGER PRIMARY KEY, reference TEXT, title TEXT, url TEXT,
                price NUMERIC, providerId INTEGER
            );
            CREATE TABLE listings (shopId INTEGER, productId INTEGER, ebayId INTEGER);
            CREATE TABLE ebayDiscoveredListings (
                shopId INTEGER, ebayId TEXT, marketplaceId TEXT, title TEXT,
                sku TEXT, imageUrl TEXT, currentPrice TEXT, currency TEXT,
                productId INTEGER, PRIMARY KEY(shopId, ebayId)
            );
            CREATE TABLE ebayActivityEvents (
                id INTEGER PRIMARY KEY, shopId INTEGER, action TEXT, subjectId TEXT,
                marketplaceId TEXT, afterJson TEXT, detailsJson TEXT, created INTEGER
            );
            CREATE TABLE ebayListingProtections (
                shopId INTEGER, ebayId TEXT, reason TEXT, detailsJson TEXT, blockedAt INTEGER
            );
            INSERT INTO shops VALUES (1);
            INSERT INTO providers VALUES (1, 'VEVOR');
            INSERT INTO products VALUES (
                7, 'P-7', 'Supplier pump', 'https://www.vevor.fr/pump-p_1', 49.9, 1
            );
            INSERT INTO listings VALUES (1, 7, 123);
            INSERT INTO ebayDiscoveredListings VALUES (
                1, '123', 'EBAY_FR', 'eBay pump', 'SKU-123', '', '89.90', 'EUR', 7
            );
            """
        )
    return database


def test_manual_end_history_keeps_source_and_reason(tmp_path):
    database = _database(tmp_path)

    archive_listing(
        1, "123", "manual_ended", reason_code="CostTooHigh",
        reason_text="Cost too high", database=database,
    )
    rows, total = list_listing_history(1, "manual_ended", database=database)

    assert total == 1
    assert rows[0]["marketplaceId"] == "EBAY_FR"
    assert rows[0]["source"]["sourceUrl"] == "https://www.vevor.fr/pump-p_1"
    assert rows[0]["sourceCost"] == {"value": "49.9", "currency": "EUR"}
    assert rows[0]["history"]["reasonText"] == "Cost too high"


def test_restriction_history_is_backfilled_with_policy_text(tmp_path):
    database = _database(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT INTO ebayListingProtections VALUES (?, ?, ?, ?, ?)",
            (1, "456", "ebay_policy_violation", json.dumps({
                "marketplaceId": "EBAY_DE", "title": "Restricted item",
                "policyId": "P-1", "policyText": "Product safety policy",
            }), 100),
        )

    rows, total = list_listing_history(1, "restricted", database=database)

    assert total == 1
    assert rows[0]["marketplaceId"] == "EBAY_DE"
    assert rows[0]["history"]["reasonCode"] == "P-1"
    assert rows[0]["history"]["reasonText"] == "Product safety policy"
    assert rows[0]["protection"]["reason"] == "ebay_policy_violation"


def test_require_compliance_manual_end_appears_in_restricted_history(tmp_path):
    database = _database(tmp_path)
    archive_listing(
        1, "123", "manual_ended", reason_code="RequireCompliance",
        reason_text="Require compliance", database=database,
    )
    archive_listing(
        1, "124", "manual_ended", reason_code="CostTooHigh",
        reason_text="Cost too high", marketplace_id="EBAY_FR", database=database,
    )

    restricted, restricted_total = list_listing_history(1, "restricted", database=database)
    manual, manual_total = list_listing_history(1, "manual_ended", database=database)

    assert restricted_total == 1
    assert restricted[0]["ebayId"] == "123"
    assert restricted[0]["history"]["state"] == "manual_ended"
    assert restricted[0]["history"]["reasonText"] == "Require compliance"
    assert restricted[0]["protection"] is None
    assert manual_total == 2
    assert {row["ebayId"] for row in manual} == {"123", "124"}
