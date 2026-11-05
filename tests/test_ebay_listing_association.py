import sqlite3

import pytest
from flask import Flask

from projects.seller_workspace.services.ebay.discovered_listings import (
    DiscoveredListingObservation,
    get_discovered_listing,
    upsert_discovered_listing,
)
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing.models import CanonicalProduct
from projects.seller_workspace.services.ebay.listing.source_adapters.base import AdaptedSource
from projects.seller_workspace.services.ebay.listing.shop_pricing import upsert_shop_listing_pricing
from projects.seller_workspace.services.ebay.listing_association import (
    confirm_existing_product_association,
    initialize_confirmed_listing_associations,
    list_existing_product_candidates,
    store_confirmed_listing_association,
    update_listing_product_source_url,
)
from projects.seller_workspace.services.ebay.listing_protection import OPERATOR_HOLD, protect_listing
from projects.seller_workspace.services.ebay.shop_overview_api import init_app
from projects.seller_workspace.services.ebay.source_listing_association import confirm_source_listing_association


def _database(tmp_path):
    database = tmp_path / "association.db"
    with sqlite3.connect(database) as conn:
        conn.executescript("""
            CREATE TABLE shops (id INTEGER PRIMARY KEY);
            CREATE TABLE shopParameters (shopId INTEGER PRIMARY KEY, token TEXT);
            CREATE TABLE catalogs (id INTEGER PRIMARY KEY, shopId INTEGER UNIQUE);
            CREATE TABLE providers (id INTEGER PRIMARY KEY, label TEXT, letter TEXT);
            CREATE TABLE products (
                id INTEGER PRIMARY KEY, reference TEXT, title TEXT, url TEXT,
                providerId INTEGER, price NUMERIC, quantity INTEGER, updated INTEGER
            );
            CREATE TABLE catalogProduct (catalogId INTEGER, productId INTEGER);
            CREATE TABLE quantities (id INTEGER PRIMARY KEY, label TEXT);
            CREATE TABLE listings (
                id INTEGER PRIMARY KEY, shopId INTEGER, productId INTEGER,
                ebayId INTEGER, margin NUMERIC, stockPending INTEGER,
                quantityId INTEGER, updated INTEGER, UNIQUE(shopId, productId)
            );
            INSERT INTO shops VALUES (1), (2);
            INSERT INTO shopParameters VALUES (1, 'secret');
            INSERT INTO catalogs VALUES (10, 1), (20, 2);
            INSERT INTO providers VALUES (1, 'VEVOR', 'V'), (2, 'Amazon', 'A');
            INSERT INTO products VALUES
                (101, 'PVU000101', 'VEVOR Push Floor Sweeper', 'https://vevor.test/101', 1, 20, 2, 1000),
                (102, 'PVU000102', 'VEVOR Platform Scale', 'https://vevor.test/102', 1, 30, 3, 1000),
                (201, 'PAU000201', 'Amazon Product', 'https://amazon.test/201', 2, 10, 1, 1000);
            INSERT INTO catalogProduct VALUES (10, 101), (10, 102), (20, 201);
            INSERT INTO quantities VALUES (1, 'Suiveur'), (4, 'Validation req.');
            """)
    upsert_shop_listing_pricing(1, "3", "EUR", database=database)
    upsert_discovered_listing(
        DiscoveredListingObservation(1, "EBAY_DE", "395000000001", "api", "VEVOR Push Floor Sweeper", sku=""),
        database=database,
    )
    return database


def test_candidates_are_shop_scoped_provider_filtered_and_never_auto_linked(tmp_path):
    database = _database(tmp_path)
    provider, candidates = list_existing_product_candidates(1, "395000000001", database=database)
    assert provider == "VEVOR"
    assert [candidate.product_id for candidate in candidates] == [101, 102]
    assert get_discovered_listing(1, "395000000001", database=database).product_id is None

    provider, searched = list_existing_product_candidates(1, "395000000001", search="scale", database=database)
    assert provider == "VEVOR"
    assert [candidate.product_id for candidate in searched] == [102]


def test_confirmation_reuses_historical_mapping_and_is_idempotent(tmp_path):
    database = _database(tmp_path)
    result = confirm_existing_product_association(1, "395000000001", 101, database=database)
    assert result.to_dict() == {
        "shopId": 1,
        "ebayId": "395000000001",
        "productId": 101,
        "reference": "PVU000101",
        "stockMode": "Suiveur",
        "created": True,
    }
    discovered = get_discovered_listing(1, "395000000001", database=database)
    assert discovered.link_status == "linked"
    assert discovered.product_id == 101
    assert confirm_existing_product_association(1, "395000000001", 101, database=database).created is False
    with sqlite3.connect(database) as conn:
        assert conn.execute("SELECT COUNT(*) FROM listings").fetchone()[0] == 1
        assert conn.execute("SELECT source FROM ebayConfirmedListingAssociations").fetchone()[0] == "seller_web"


def test_confirmation_rejects_cross_shop_duplicates_and_protected_listings(tmp_path):
    database = _database(tmp_path)
    with pytest.raises(ListingContractError, match="does not belong"):
        confirm_existing_product_association(1, "395000000001", 201, database=database)
    protect_listing(1, "395000000001", OPERATOR_HOLD, source="test", database=database)
    with pytest.raises(ListingContractError, match="isolated"):
        confirm_existing_product_association(1, "395000000001", 101, database=database)


def test_confirmation_identifies_the_existing_listing_when_product_is_already_linked(tmp_path):
    database = _database(tmp_path)
    confirm_existing_product_association(1, "395000000001", 101, database=database)
    upsert_discovered_listing(
        DiscoveredListingObservation(
            1,
            "EBAY_DE",
            "395000000002",
            "api",
            "Second eBay listing",
        ),
        database=database,
    )

    with pytest.raises(ListingContractError) as raised:
        confirm_existing_product_association(1, "395000000002", 101, database=database)

    message = str(raised.value)
    assert "PVU000101" in message
    assert "395000000001" in message
    assert "EBAY_DE, active" in message
    assert "395000000002" in message


def test_confirmation_preserves_ended_listing_for_the_same_product(tmp_path):
    database = _database(tmp_path)
    confirm_existing_product_association(1, "395000000001", 101, database=database)
    upsert_discovered_listing(
        DiscoveredListingObservation(
            1,
            "EBAY_DE",
            "395000000001",
            "api",
            "VEVOR Push Floor Sweeper",
            remote_state="ended",
        ),
        database=database,
    )
    upsert_discovered_listing(
        DiscoveredListingObservation(
            1,
            "EBAY_DE",
            "395000000002",
            "api",
            "Replacement eBay listing",
        ),
        database=database,
    )

    result = confirm_existing_product_association(1, "395000000002", 101, database=database)

    assert result.ebay_id == "395000000002"
    assert result.created is True
    assert get_discovered_listing(1, "395000000002", database=database).product_id == 101
    assert get_discovered_listing(1, "395000000001", database=database).product_id == 101
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT CAST(ebayId AS TEXT) FROM listings "
            "WHERE shopId=1 AND productId=101 ORDER BY ebayId"
        ).fetchall() == [("395000000001",), ("395000000002",)]
        assert conn.execute(
            "SELECT ebayId FROM ebayConfirmedListingAssociations "
            "WHERE shopId=1 AND productId=101 ORDER BY ebayId"
        ).fetchall() == [("395000000001",), ("395000000002",)]


def test_confirmation_allows_same_product_on_another_marketplace(tmp_path):
    database = _database(tmp_path)
    confirm_existing_product_association(1, "395000000001", 101, database=database)
    upsert_discovered_listing(
        DiscoveredListingObservation(
            1, "EBAY_FR", "920000000001", "api", "VEVOR Push Floor Sweeper"
        ),
        database=database,
    )

    provider, candidates = list_existing_product_candidates(
        1, "920000000001", database=database
    )
    result = confirm_existing_product_association(
        1, "920000000001", 101, database=database
    )

    assert provider == "VEVOR"
    assert 101 in [candidate.product_id for candidate in candidates]
    assert result.product_id == 101
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT CAST(ebayId AS TEXT) FROM listings "
            "WHERE shopId=1 AND productId=101 ORDER BY ebayId"
        ).fetchall() == [("395000000001",), ("920000000001",)]


def test_confirmation_is_idempotent_when_listings_already_points_at_the_item(tmp_path):
    database = _database(tmp_path)
    confirm_existing_product_association(1, "395000000001", 101, database=database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            """
            UPDATE ebayDiscoveredListings
            SET productId=NULL, linkStatus='untracked'
            WHERE shopId=1 AND ebayId='395000000001'
            """
        )

    result = confirm_existing_product_association(1, "395000000001", 101, database=database)

    assert result.created is False
    assert get_discovered_listing(1, "395000000001", database=database).product_id == 101


def test_operator_can_change_source_and_schedule_a_fresh_check(tmp_path):
    database = _database(tmp_path)
    confirm_existing_product_association(1, "395000000001", 101, database=database)
    from projects.seller_workspace.services.ebay.listing_association import change_existing_listing_source
    from projects.seller_workspace.services.ebay.initial_scrape import get_initial_scrape_request

    changed = change_existing_listing_source(1, "395000000001", 102, database=database)
    assert changed.product_id == 102
    assert get_discovered_listing(1, "395000000001", database=database).product_id == 102
    assert get_initial_scrape_request(1, 102, database=database).status == "pending"


def test_operator_can_correct_linked_product_url_and_stale_work_is_retired(tmp_path):
    from projects.seller_workspace.services.ebay.initial_scrape import get_initial_scrape_request
    from projects.seller_workspace.services.supplier_monitor.repository import initialize_schema

    database = _database(tmp_path)
    confirm_existing_product_association(1, "395000000001", 101, database=database)
    old_url = "https://www.vevor.de/tools-c_1/old-product-p_010760363725"
    new_url = "https://www.vevor.de/tools-c_1/new-product-p_010808987179?currency=EUR&lang=de"
    initialize_schema(database)
    with sqlite3.connect(database) as conn:
        conn.execute("UPDATE products SET url=? WHERE id=101", (old_url,))
        conn.execute(
            """
            INSERT INTO supplierMonitorJobs (
                productId, shopId, provider, targetCountry, sourceUrl,
                sourceUpdatedAt, status, attemptCount, lastErrorCode,
                created, updated
            ) VALUES (101, 1, 'vevor', 'DE', ?, 1000, 'needs_action', 3,
                      'UNCONFIRMED', 1000, 1000)
            """,
            (old_url,),
        )
        old_job_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]

    result = update_listing_product_source_url(
        1,
        "395000000001",
        new_url,
        now=2000,
        database=database,
    )

    assert result.changed is True
    assert result.supplier_check_queued is True
    assert result.source_url == "https://www.vevor.de/tools-c_1/new-product-p_010808987179"
    assert get_initial_scrape_request(1, 101, database=database).reason == "supplier_url_changed"
    with sqlite3.connect(database) as conn:
        assert conn.execute("SELECT url, updated FROM products WHERE id=101").fetchone() == (
            result.source_url,
            2000,
        )
        assert conn.execute(
            "SELECT status, lastErrorCode FROM supplierMonitorJobs WHERE id=?",
            (old_job_id,),
        ).fetchone() == ("failed", "SOURCE_URL_REPLACED")
        assert conn.execute(
            """
            SELECT sourceUrl, status, attemptCount FROM supplierMonitorJobs
            WHERE productId=101 ORDER BY id DESC LIMIT 1
            """
        ).fetchone() == (result.source_url, "queued", 0)
        activity = conn.execute(
            "SELECT action, beforeJson, afterJson FROM ebayActivityEvents "
            "WHERE action='supplier_url_changed'"
        ).fetchone()
    assert activity[0] == "supplier_url_changed"
    assert old_url in activity[1]
    assert result.source_url in activity[2]


def test_product_url_correction_rejects_cross_provider_change(tmp_path):
    database = _database(tmp_path)
    confirm_existing_product_association(1, "395000000001", 101, database=database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            "UPDATE products SET url='https://www.vevor.de/tools-c_1/product-p_010760363725' WHERE id=101"
        )
    with pytest.raises(ListingContractError, match="supplier cannot be changed"):
        update_listing_product_source_url(
            1,
            "395000000001",
            "https://www.amazon.de/dp/B012345678",
            database=database,
        )


def test_existing_url_reuses_product_and_reports_association_only(tmp_path):
    from projects.seller_workspace.services.supplier_monitor.repository import initialize_schema

    database = _database(tmp_path)
    old_url = "https://www.vevor.de/tools-c_1/old-p_010760363725"
    existing_url = "https://www.vevor.de/tools-c_1/existing-p_010808987179"
    with sqlite3.connect(database) as conn:
        conn.execute("UPDATE products SET url=? WHERE id=101", (old_url,))
        conn.execute("UPDATE products SET url=? WHERE id=102", (existing_url,))
    confirm_existing_product_association(1, "395000000001", 101, database=database)
    upsert_discovered_listing(
        DiscoveredListingObservation(
            1, "EBAY_DE", "395000000002", "api", "Existing target listing"
        ),
        database=database,
    )
    confirm_existing_product_association(1, "395000000002", 102, database=database)
    initialize_schema(database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            """
            INSERT INTO supplierMonitorJobs (
                productId, shopId, provider, targetCountry, sourceUrl,
                sourceUpdatedAt, status, created, updated
            ) VALUES (101, 1, 'vevor', 'DE', ?, 1000, 'needs_action', 1000, 1000)
            """,
            (old_url,),
        )
        old_job_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]

    result = update_listing_product_source_url(
        1,
        "395000000001",
        existing_url + "?currency=EUR",
        now=3000,
        database=database,
    )

    assert result.action == "association_updated"
    assert result.product_id == 102
    assert result.target_reference == "PVU000102"
    assert result.supplier_check_queued is False
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT productId FROM listings WHERE shopId=1 AND ebayId=395000000001"
        ).fetchone() == (102,)
        assert conn.execute("SELECT url FROM products WHERE id=101").fetchone() == (old_url,)
        assert conn.execute("SELECT url FROM products WHERE id=102").fetchone() == (existing_url,)
        assert conn.execute(
            "SELECT status, lastErrorCode FROM supplierMonitorJobs WHERE id=?",
            (old_job_id,),
        ).fetchone() == ("failed", "SOURCE_NO_LONGER_MONITORED")
        assert conn.execute(
            "SELECT productId FROM ebayConfirmedListingAssociations "
            "WHERE shopId=1 AND ebayId='395000000001'"
        ).fetchone() == (102,)
        assert conn.execute(
            "SELECT action FROM ebayActivityEvents "
            "WHERE action='listing_associated_to_existing_supplier_product'"
        ).fetchone() == ("listing_associated_to_existing_supplier_product",)

def test_authenticated_association_endpoint_requires_explicit_confirmation(tmp_path):
    database = _database(tmp_path)
    app = Flask(__name__)
    app.config.update(TESTING=True, EBAY_LISTING_DATABASE=str(database))
    init_app(app)
    client = app.test_client()
    headers = {"Authorization": "Bearer secret"}
    candidates = client.post(
        "/api/shops/listings/association-candidates",
        json={"shopId": 1, "ebayId": "395000000001"},
        headers=headers,
    )
    assert candidates.status_code == 200
    assert candidates.get_json()["inferredProvider"] == "VEVOR"
    assert len(candidates.get_json()["candidates"]) == 2

    rejected = client.put(
        "/api/shops/listings/association",
        json={"shopId": 1, "ebayId": "395000000001", "productId": 101},
        headers=headers,
    )
    assert rejected.status_code == 400
    confirmed = client.put(
        "/api/shops/listings/association",
        json={
            "shopId": 1,
            "ebayId": "395000000001",
            "productId": 101,
            "confirm": True,
        },
        headers=headers,
    )
    assert confirmed.status_code == 200
    assert confirmed.get_json()["association"]["reference"] == "PVU000101"
    listings = client.post("/api/shops/listings", json={"shopId": 1}, headers=headers)
    source = listings.get_json()["listings"][0]["source"]
    assert source["reference"] == "PVU000101"
    assert source["providerLabel"] == "VEVOR"
    assert listings.get_json()["listings"][0]["sourceCheck"]["status"] == "pending"

    with sqlite3.connect(database) as conn:
        conn.execute(
            "UPDATE products SET url='https://www.vevor.de/tools-c_1/old-p_010760363725' WHERE id=101"
        )
    missing_confirmation = client.put(
        "/api/shops/listings/source-url",
        json={
            "shopId": 1,
            "ebayId": "395000000001",
            "sourceUrl": "https://www.vevor.de/tools-c_1/new-p_010808987179",
        },
        headers=headers,
    )
    assert missing_confirmation.status_code == 400
    changed_url = client.put(
        "/api/shops/listings/source-url",
        json={
            "shopId": 1,
            "ebayId": "395000000001",
            "sourceUrl": "https://www.vevor.de/tools-c_1/new-p_010808987179?currency=EUR",
            "confirm": True,
        },
        headers=headers,
    )
    assert changed_url.status_code == 200
    assert changed_url.get_json()["source"]["sourceUrl"].endswith("p_010808987179")
    assert changed_url.get_json()["source"]["ebayWritePerformed"] is False

    paused = client.put(
        "/api/shops/listings/action",
        json={"shopId": 1, "ebayId": "395000000001", "action": "pause"},
        headers=headers,
    )
    assert paused.status_code == 200
    refreshed = client.post("/api/shops/listings", json={"shopId": 1}, headers=headers)
    assert refreshed.get_json()["listings"][0]["monitoringState"] == "paused"


def test_listing_screen_prefers_newer_ebay_confirmed_sync_state(tmp_path):
    database = _database(tmp_path)
    confirm_existing_product_association(1, "395000000001", 101, database=database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            """
            CREATE TABLE ebayListingSyncState (
                shopId INTEGER, ebayId TEXT, quantity INTEGER, price TEXT,
                lastSyncedAt INTEGER, PRIMARY KEY (shopId, ebayId)
            )
            """
        )
        conn.execute(
            "INSERT INTO ebayListingSyncState VALUES (1, '395000000001', 1, '326.70', 2000000000)"
        )
    app = Flask(__name__)
    app.config.update(TESTING=True, EBAY_LISTING_DATABASE=str(database))
    init_app(app)

    response = app.test_client().post(
        "/api/shops/listings",
        json={"shopId": 1},
        headers={"Authorization": "Bearer secret"},
    )

    assert response.status_code == 200
    listing = response.get_json()["listings"][0]
    assert listing["availableQuantity"] == 1
    assert listing["currentPrice"] == "326.70"
    assert listing["commerceStateSource"] == "confirmed_sync"
    assert listing["commerceUpdatedAt"] == 2000000000
    assert listing["lastListingSyncedAt"] == 2000000000
    assert listing["lastRegeneratedAt"] is None


def test_listings_payload_includes_last_regeneration_timestamp(tmp_path):
    database = _database(tmp_path)
    confirm_existing_product_association(1, "395000000001", 101, database=database)
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE ebayListingRegenerations (
                shopId INTEGER NOT NULL,
                ebayId TEXT NOT NULL,
                regeneratedAt INTEGER NOT NULL,
                PRIMARY KEY (shopId, ebayId)
            );
            INSERT INTO ebayListingRegenerations VALUES (1, '395000000001', 1700000000);
            """
        )
    app = Flask(__name__)
    app.config.update(TESTING=True, EBAY_LISTING_DATABASE=str(database))
    init_app(app)

    response = app.test_client().post(
        "/api/shops/listings",
        json={"shopId": 1},
        headers={"Authorization": "Bearer secret"},
    )

    assert response.status_code == 200
    listing = response.get_json()["listings"][0]
    assert listing["lastRegeneratedAt"] == 1700000000


def test_extension_previews_then_confirms_current_supplier_page(tmp_path, monkeypatch):
    database = _database(tmp_path)
    app = Flask(__name__)
    app.config.update(TESTING=True, EBAY_LISTING_DATABASE=str(database))
    init_app(app)
    adapted = AdaptedSource(
        raw_payload={"source_price": "20"},
        canonical_product=CanonicalProduct(
            source_type="vevor",
            source_id="101",
            source_url="https://vevor.test/101",
            title="VEVOR Push Floor Sweeper",
            description="Product",
            facts={},
            images=("https://images.test/101.jpg",),
        ),
    )

    class Adapter:
        def adapt_response(self, response, source_url):
            assert response.status_code == 200
            assert response.text == "<html>product</html>"
            return adapted

    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.shop_overview_api.resolve_source_adapter",
        lambda source_url: (object(), Adapter()),
    )
    client = app.test_client()
    headers = {"Authorization": "Bearer secret"}
    request_payload = {
        "shopId": 1,
        "ebayId": "395000000001",
        "url": "https://vevor.test/101?tracking=ignored",
        "html": "<html>product</html>",
    }

    preview = client.post("/api/shops/listings/source-association", json=request_payload, headers=headers)
    assert preview.status_code == 200
    assert preview.get_json()["preview"]["existingReference"] == "PVU000101"
    assert preview.get_json()["preview"]["ebayWritePerformed"] is False
    with sqlite3.connect(database) as conn:
        assert conn.execute("SELECT COUNT(*) FROM listings").fetchone()[0] == 0

    missing_preview = client.put(
        "/api/shops/listings/source-association",
        json={**request_payload, "confirm": True},
        headers=headers,
    )
    assert missing_preview.status_code == 409

    confirmed = client.put(
        "/api/shops/listings/source-association",
        json={
            **request_payload,
            "confirm": True,
            "expectedSourceId": "101",
            "expectedSourceUrl": "https://vevor.test/101",
        },
        headers=headers,
    )
    assert confirmed.status_code == 200
    payload = confirmed.get_json()
    assert payload["association"]["reference"] == "PVU000101"
    assert payload["sourceCheck"]["status"] == "pending"
    assert payload["ebayWritePerformed"] is False
    with sqlite3.connect(database) as conn:
        assert conn.execute("SELECT source FROM ebayConfirmedListingAssociations").fetchone()[0] == "extension"


def test_extension_can_create_a_new_catalog_product_before_association(tmp_path):
    database = _database(tmp_path)
    adapted = AdaptedSource(
        raw_payload={"source_price": "42.50"},
        canonical_product=CanonicalProduct(
            source_type="vevor",
            source_id="999",
            source_url="https://new.vevor.test/999",
            title="New supplier product",
            description="Product",
            facts={},
            images=("https://images.test/999.jpg",),
        ),
    )

    def insert_product(pairs, database_path):
        assert pairs == [("https://new.vevor.test/999", 10)]
        with sqlite3.connect(database_path) as conn:
            conn.execute(
                """
                INSERT INTO products
                    (id, reference, title, url, providerId, price, quantity, updated)
                VALUES (999, 'PVU000999', '', ?, 1, NULL, 0, 1000)
                """,
                (pairs[0][0],),
            )

    result = confirm_source_listing_association(
        1,
        "395000000001",
        adapted,
        database=database,
        product_inserter=insert_product,
    )

    assert result["association"]["productId"] == 999
    with sqlite3.connect(database) as conn:
        assert conn.execute("SELECT title, price FROM products WHERE id=999").fetchone() == (
            "New supplier product",
            42.5,
        )
        assert conn.execute("SELECT catalogId, productId FROM catalogProduct WHERE productId=999").fetchone() == (
            10,
            999,
        )


def test_initialize_recovers_partial_confirmed_association_rename(tmp_path):
    database = tmp_path / "migrate-assoc.db"
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE ebayConfirmedListingAssociations_new (
                shopId INTEGER NOT NULL,
                ebayId TEXT NOT NULL,
                productId INTEGER NOT NULL,
                source TEXT NOT NULL CHECK(source IN ('seller_web', 'extension', 'publication')),
                created INTEGER NOT NULL DEFAULT 1,
                PRIMARY KEY(shopId, ebayId),
                UNIQUE(shopId, productId)
            );
            INSERT INTO ebayConfirmedListingAssociations_new VALUES (1, '111', 10, 'seller_web', 1);
            CREATE VIEW products_oos AS
            SELECT t2.product_id FROM trackings t2;
            """
        )

    initialize_confirmed_listing_associations(database)

    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT INTO ebayConfirmedListingAssociations (shopId, ebayId, productId, source) "
            "VALUES (1, '222', 20, 'publication')"
        )
        assert conn.execute(
            "SELECT source FROM ebayConfirmedListingAssociations WHERE ebayId='111'"
        ).fetchone() == ("seller_web",)
        assert conn.execute(
            "SELECT source FROM ebayConfirmedListingAssociations WHERE ebayId='222'"
        ).fetchone() == ("publication",)


def test_initialize_migrates_listing_uniqueness_without_losing_rows(tmp_path):
    database = tmp_path / "multi-marketplace.db"
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE listings (
                id INTEGER PRIMARY KEY,
                shopId INTEGER NOT NULL,
                productId INTEGER NOT NULL,
                ebayId INTEGER NOT NULL,
                UNIQUE(shopId, productId)
            );
            INSERT INTO listings VALUES (1, 1, 55227, 920005596873);
            CREATE VIEW linked_items AS SELECT ebayId FROM listings;
            """
        )

    initialize_confirmed_listing_associations(database)

    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT INTO listings VALUES (2, 1, 55227, 920023997805)"
        )
        assert conn.execute(
            "SELECT productId, CAST(ebayId AS TEXT) FROM listings ORDER BY ebayId"
        ).fetchall() == [
            (55227, "920005596873"),
            (55227, "920023997805"),
        ]
        assert conn.execute("SELECT COUNT(*) FROM linked_items").fetchone() == (2,)
        assert conn.execute("PRAGMA integrity_check").fetchone() == ("ok",)


def test_store_confirmed_falls_back_when_publication_source_is_rejected(tmp_path):
    database = tmp_path / "old-check.db"
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE ebayConfirmedListingAssociations (
                shopId INTEGER NOT NULL,
                ebayId TEXT NOT NULL,
                productId INTEGER NOT NULL,
                source TEXT NOT NULL CHECK(source IN ('seller_web', 'extension')),
                created INTEGER NOT NULL DEFAULT 1,
                PRIMARY KEY(shopId, ebayId),
                UNIQUE(shopId, productId)
            );
            """
        )
        store_confirmed_listing_association(conn, 1, "123", 10, "publication")
        assert conn.execute("SELECT source FROM ebayConfirmedListingAssociations").fetchone() == ("extension",)
