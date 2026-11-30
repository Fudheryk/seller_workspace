import json
import sqlite3
import time
from decimal import Decimal
from types import SimpleNamespace

import pytest
from flask import Flask

import projects.seller_workspace.services.ebay.shop_overview_api as shop_overview_api_module
from projects.seller_workspace.services.ebay.accounts import initialize_ebay_account_tables
from projects.seller_workspace.services.ebay.activity import record_activity_event
from projects.seller_workspace.services.ebay.discovered_listings import (
    DiscoveredListingObservation,
    initialize_discovered_listings_table,
    upsert_discovered_listing,
)
from projects.seller_workspace.services.ebay.exchange_rates import EurReferenceRates
from projects.seller_workspace.services.ebay.listing.schema import (
    DRAFT_REVIEW_SCHEMA,
    SOURCE_CAPTURE_OWNERSHIP_SCHEMA,
    SOURCE_CAPTURE_SCHEMA,
)
from projects.seller_workspace.services.ebay.listing.publisher import is_canonical_inventory_sku
from projects.seller_workspace.services.ebay.performance_advisor import (
    RULE_VERSION,
    performance_advice_id,
)
from projects.seller_workspace.services.ebay.shop_overview_api import init_app
from projects.seller_workspace.services.web_auth import authenticate_web_user, create_web_user


def _app(tmp_path):
    database = tmp_path / "overview.db"
    with sqlite3.connect(database) as conn:
        conn.executescript("""
            CREATE TABLE shops (id INTEGER PRIMARY KEY);
            CREATE TABLE shopParameters (shopId INTEGER PRIMARY KEY, token TEXT);
            CREATE TABLE products (
                id INTEGER PRIMARY KEY, reference TEXT, title TEXT, url TEXT,
                price REAL, quantity INTEGER, updated INTEGER
            );
            CREATE TABLE quantities (id INTEGER PRIMARY KEY, label TEXT);
            CREATE TABLE listings (
                shopId INTEGER, productId INTEGER, ebayId INTEGER,
                margin REAL, quantityId INTEGER
            );
            INSERT INTO shops VALUES (1);
            INSERT INTO shopParameters VALUES (1, 'secret');
            INSERT INTO products VALUES
                (42, 'PAA000042', 'Visible product', 'https://supplier.test/p/42', 10, 2, 1000);
            INSERT INTO quantities VALUES (2, 'Suiveur');
            INSERT INTO listings VALUES (1, 42, 123456789012, 3, 2);
        """ + SOURCE_CAPTURE_SCHEMA + SOURCE_CAPTURE_OWNERSHIP_SCHEMA)
        conn.execute(
            "INSERT INTO ebaySourceCaptures (sourceType, sourceId, sourceUrl, rawPayloadJson) VALUES (?, ?, ?, ?)",
            ("amazon", "ASIN", "https://amazon.test/dp/ASIN", "{}"),
        )
        conn.execute(
            "INSERT INTO ebayProductDrafts (sourceCaptureId, canonicalPayloadJson) VALUES (1, ?)",
            (
                json.dumps(
                    {"title": "Extension draft", "source_url": "https://amazon.test/dp/ASIN", "source_type": "amazon"}
                ),
            ),
        )
        conn.execute("INSERT INTO ebayProductDraftOwners VALUES (1, 1, 1000)")
    initialize_ebay_account_tables(str(database))
    app = Flask(__name__)
    app.config.update(TESTING=True, EBAY_LISTING_DATABASE=str(database))
    init_app(app)
    return app


def test_manual_shop_overview_exposes_products_csv_and_extension_drafts(tmp_path):
    client = _app(tmp_path).test_client()
    response = client.post(
        "/api/shops/overview",
        json={"shopId": 1},
        headers={"Authorization": "Bearer secret"},
    )

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["updateChannel"] == "manual_csv"
    assert payload["csvExportAvailable"] is True
    assert payload["enrollmentMode"] == "manual_csv"
    assert payload["productCreationChannel"] == "seller_hub_csv"
    assert payload["products"][0]["reference"] == "PAA000042"
    assert payload["products"][0]["stockMode"] == "Suiveur"
    assert payload["products"][0]["advertisingRate"] is None
    assert payload["supplierAvailability"] == [
        {
            "supplierHost": "supplier.test",
            "availableProducts": 1,
            "totalProducts": 1,
            "availabilityRate": 100.0,
        }
    ]
    assert payload["defaultAdvertisingRate"] is None
    assert payload["extensionDrafts"][0]["title"] == "Extension draft"
    assert payload["extensionDrafts"][0]["advertisingRate"] is None
    assert payload["discoveredListings"] == []
    assert payload["counts"]["discoveredListings"] == 0


def test_shop_overview_requires_matching_shop_token(tmp_path):
    client = _app(tmp_path).test_client()
    response = client.post(
        "/api/shops/overview",
        json={"shopId": 1},
        headers={"Authorization": "Bearer wrong"},
    )
    assert response.status_code == 401


def test_listing_title_endpoint_updates_only_authorized_shop(tmp_path, monkeypatch):
    app = _app(tmp_path)
    received = {}

    def update_title(shop_id, ebay_id, title, *, database):
        received.update(
            shop_id=shop_id, ebay_id=ebay_id, title=title, database=str(database)
        )
        return {
            "ebayId": str(ebay_id),
            "marketplaceId": "EBAY_FR",
            "previousTitle": "Ancien titre",
            "title": title,
            "changed": True,
            "length": len(title),
        }

    monkeypatch.setattr(shop_overview_api_module, "update_inline_listing_title", update_title)
    title = "VEVOR Compresseur hydraulique robuste 4,5 T course 320 mm pour auto"
    response = app.test_client().put(
        "/api/shops/listings/title",
        json={"shopId": 1, "ebayId": "123456789012", "title": title},
        headers={"Authorization": "Bearer secret"},
    )

    assert response.status_code == 200
    assert response.get_json()["title"] == title
    assert received["shop_id"] == 1
    assert received["ebay_id"] == "123456789012"


def test_listing_title_endpoint_rejects_wrong_shop_token(tmp_path, monkeypatch):
    app = _app(tmp_path)
    monkeypatch.setattr(
        shop_overview_api_module,
        "update_inline_listing_title",
        lambda *args, **kwargs: pytest.fail("title update must not be called"),
    )

    response = app.test_client().put(
        "/api/shops/listings/title",
        json={"shopId": 1, "ebayId": "123456789012", "title": "x" * 60},
        headers={"Authorization": "Bearer wrong"},
    )

    assert response.status_code == 401


def test_listings_read_does_not_run_catalog_wide_reconciliation(tmp_path, monkeypatch):
    app = _app(tmp_path)
    database = app.config["EBAY_LISTING_DATABASE"]
    upsert_discovered_listing(
        DiscoveredListingObservation(
            1,
            "EBAY_FR",
            "123456789012",
            "api",
            title="Visible product",
            product_id=42,
        ),
        database=database,
    )

    def unexpected(*args, **kwargs):
        raise AssertionError("a Listings read must not reconcile the full catalog")

    monkeypatch.setattr(shop_overview_api_module, "reconcile_discovered_listing_links", unexpected)
    monkeypatch.setattr(shop_overview_api_module, "isolate_missing_listings_after_discovery", unexpected)
    monkeypatch.setattr(shop_overview_api_module, "ensure_protected_listings_are_discoverable", unexpected)

    response = app.test_client().post(
        "/api/shops/listings",
        json={"shopId": 1, "search": "Visible product"},
        headers={"Authorization": "Bearer secret"},
    )

    assert response.status_code == 200
    assert [item["ebayId"] for item in response.get_json()["listings"]] == [
        "123456789012"
    ]


def test_supplier_availability_groups_storefronts_and_internal_aliexpress_urls(tmp_path):
    app = _app(tmp_path)
    database = app.config["EBAY_LISTING_DATABASE"]
    with sqlite3.connect(database) as conn:
        conn.executemany(
            "INSERT INTO products VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                (43, "PVD1", "Unavailable VEVOR", "https://www.vevor.de/p_1", 20, 0, 1001),
                (44, "PVD2", "Available VEVOR", "https://vevor.de/p_2", 20, 3, 1002),
                (45, "PAE1", "AliExpress", "https://w3line.pro:2590/productId/1/skuId/2/currency/EUR/shipTo/DE", 20, 1, 1003),
            ),
        )
        conn.executemany(
            "INSERT INTO listings VALUES (1, ?, ?, 3, 2)",
            ((43, 43), (44, 44), (45, 45)),
        )

    values = shop_overview_api_module._shop_supplier_availability(1, database)

    assert {value["supplierHost"]: value for value in values} == {
        "vevor.de": {
            "supplierHost": "vevor.de",
            "availableProducts": 1,
            "totalProducts": 2,
            "availabilityRate": 50.0,
        },
        "aliexpress.com": {
            "supplierHost": "aliexpress.com",
            "availableProducts": 1,
            "totalProducts": 1,
            "availabilityRate": 100.0,
        },
        "supplier.test": {
            "supplierHost": "supplier.test",
            "availableProducts": 1,
            "totalProducts": 1,
            "availabilityRate": 100.0,
        },
    }


def test_overview_supplier_availability_uses_only_active_linked_catalog(tmp_path):
    app = _app(tmp_path)
    database = app.config["EBAY_LISTING_DATABASE"]
    initialize_discovered_listings_table(database)
    with sqlite3.connect(database) as conn:
        conn.executemany(
            "INSERT INTO products VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                (43, "PAE1", "Current AliExpress", "https://w3line.pro:2590/productId/1/skuId/2/currency/EUR/shipTo/DE", 20, 1, 1001),
                (44, "PAE2", "Historical AliExpress", "https://w3line.pro:2590/productId/3/skuId/4/currency/EUR/shipTo/DE", 20, 1, 1002),
                (45, "PAM1", "Historical Amazon FR", "https://www.amazon.fr/dp/EXAMPLE", 20, 1, 1003),
            ),
        )
        conn.executemany(
            "INSERT INTO listings VALUES (1, ?, ?, 3, 2)",
            ((43, 10043), (44, 10044), (45, 10045)),
        )
        conn.executemany(
            """
            INSERT INTO ebayDiscoveredListings (
                shopId, ebayId, marketplaceId, title, remoteState,
                productId, linkStatus
            ) VALUES (1, ?, 'EBAY_DE', ?, ?, ?, ?)
            """,
            (
                ("123456789012", "Base active", "active", 42, "linked"),
                ("10043", "AliExpress active", "active", 43, "linked"),
                ("10044", "AliExpress ended", "ended", 44, "untracked"),
                ("10045", "Amazon FR ended", "ended", 45, "untracked"),
            ),
        )

    values = shop_overview_api_module._shop_supplier_availability(1, database)
    products = shop_overview_api_module._shop_products(1, database)

    assert {value["supplierHost"]: value["totalProducts"] for value in values} == {
        "aliexpress.com": 1,
        "supplier.test": 1,
    }
    assert {product["productId"] for product in products} == {42, 43}
    response = app.test_client().post(
        "/api/shops/overview",
        json={"shopId": 1},
        headers={"Authorization": "Bearer secret"},
    )
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["counts"]["discoveredListings"] == 2
    assert payload["counts"]["discoveredListingsUntracked"] == 0


def test_user_can_refresh_current_ebay_listings_without_a_write(tmp_path, monkeypatch):
    app = _app(tmp_path)
    calls = []
    summary = {
        "remoteActiveCount": 146,
        "counts": {"known": 120, "new": 26},
    }
    audit_result = SimpleNamespace(to_dict=lambda: summary)
    monkeypatch.setattr(
        shop_overview_api_module,
        "get_shop_connection",
        lambda *args, **kwargs: SimpleNamespace(account_id=7),
    )
    monkeypatch.setattr(
        shop_overview_api_module,
        "audit_shop_seller_listings",
        lambda shop_id, database: calls.append(("audit", shop_id)) or audit_result,
    )
    monkeypatch.setattr(
        shop_overview_api_module,
        "persist_seller_listing_audit",
        lambda audit, observed_at, database: calls.append(("persist", audit)),
    )
    monkeypatch.setattr(
        shop_overview_api_module,
        "prune_missing_untracked_listings",
        lambda audit, database: calls.append(("prune", audit)) or 1,
    )
    monkeypatch.setattr(
        shop_overview_api_module,
        "reconcile_discovered_listing_links",
        lambda shop_id, database: calls.append(("reconcile", shop_id)),
    )

    response = app.test_client().post(
        "/api/shops/listings/refresh",
        json={"shopId": 1},
        headers={"Authorization": "Bearer secret"},
    )

    assert response.status_code == 202
    queued = response.get_json()
    deadline = time.time() + 2
    payload = None
    while time.time() < deadline:
        status_response = app.test_client().get(
            "/api/shops/listings/refresh",
            query_string={"shopId": 1, "jobId": queued["jobId"]},
            headers={"Authorization": "Bearer secret"},
        )
        payload = status_response.get_json()
        if payload["status"] not in {"queued", "running"}:
            break
        time.sleep(0.01)
    assert payload["status"] == "completed"
    assert payload["activeListings"] == 146
    assert payload["removedStaleListings"] == 1
    assert payload["ebayWritePerformed"] is False
    assert [call[0] for call in calls] == ["audit", "persist", "prune", "reconcile"]


def test_listing_refresh_reuses_the_active_background_job(tmp_path, monkeypatch):
    app = _app(tmp_path)
    monkeypatch.setattr(
        shop_overview_api_module,
        "get_shop_connection",
        lambda *args, **kwargs: SimpleNamespace(account_id=7),
    )

    class DeferredThread:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        def start(self):
            return None

    monkeypatch.setattr(shop_overview_api_module.threading, "Thread", DeferredThread)
    client = app.test_client()
    headers = {"Authorization": "Bearer secret"}
    first = client.post(
        "/api/shops/listings/refresh", json={"shopId": 1}, headers=headers
    )
    second = client.post(
        "/api/shops/listings/refresh", json={"shopId": 1}, headers=headers
    )

    assert first.status_code == 202
    assert second.status_code == 202
    assert second.get_json()["jobId"] == first.get_json()["jobId"]
    assert second.get_json()["alreadyRunning"] is True
    with sqlite3.connect(app.config["EBAY_LISTING_DATABASE"]) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM ebayListingRefreshJobs"
        ).fetchone() == (1,)
    with shop_overview_api_module._ACTIVE_LISTING_REFRESH_LOCK:
        shop_overview_api_module._ACTIVE_LISTING_REFRESH_JOB_IDS.clear()


def test_listing_refresh_exposes_the_actual_background_error(tmp_path, monkeypatch):
    app = _app(tmp_path)
    monkeypatch.setattr(
        shop_overview_api_module,
        "get_shop_connection",
        lambda *args, **kwargs: SimpleNamespace(account_id=7),
    )
    monkeypatch.setattr(
        shop_overview_api_module,
        "audit_shop_seller_listings",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("eBay read timed out")),
    )
    client = app.test_client()
    headers = {"Authorization": "Bearer secret"}
    queued = client.post(
        "/api/shops/listings/refresh", json={"shopId": 1}, headers=headers
    ).get_json()
    deadline = time.time() + 2
    payload = None
    while time.time() < deadline:
        payload = client.get(
            "/api/shops/listings/refresh",
            query_string={"shopId": 1, "jobId": queued["jobId"]},
            headers=headers,
        ).get_json()
        if payload["status"] == "failed":
            break
        time.sleep(0.01)

    assert payload["status"] == "failed"
    assert payload["ok"] is False
    assert payload["error"] == "eBay read timed out"


def test_user_can_sync_price_and_stock_for_selected_listings(tmp_path, monkeypatch):
    import projects.seller_workspace.product.runner as product_runner
    import projects.seller_workspace.services.ebay.service as ebay_service
    import projects.seller_workspace.shop.export as shop_export

    app = _app(tmp_path)
    calls = []
    update_result = SimpleNamespace(
        updated_count=1,
        updated_item_ids=["123456789012"],
        warnings=[],
        calls=1,
    )
    monkeypatch.setattr(
        shop_overview_api_module,
        "get_shop_connection",
        lambda *args, **kwargs: SimpleNamespace(account_id=7),
    )
    monkeypatch.setattr(
        product_runner,
        "scrape_selected_products",
        lambda shop_ids, retries, product_ids, database: calls.append(
            ("scrape", product_ids)
        ) or SimpleNamespace(processed_product_ids=(42,)),
    )
    monkeypatch.setattr(
        shop_export,
        "get_shop_update_rows",
        lambda shop_id, database: [
            ("Revise", "123456789012", 1, 19.99),
            ("Revise", "999999999999", 1, 29.99),
        ],
    )
    monkeypatch.setattr(
        ebay_service,
        "update_changed_shop_listings",
        lambda shop_id, rows, database, progress_callback=None, audit_source=None, sync_intent=None: (
            calls.append(("update", list(rows), sync_intent)) or update_result
        ),
    )

    client = app.test_client()
    response = client.post(
        "/api/shops/listings/sync",
        json={"shopId": 1, "itemIds": ["123456789012"]},
        headers={"Authorization": "Bearer secret"},
    )

    assert response.status_code == 202
    queued = response.get_json()
    for _ in range(100):
        status = client.get(
            "/api/shops/listings/sync",
            query_string={"shopId": 1, "jobId": queued["jobId"]},
            headers={"Authorization": "Bearer secret"},
        )
        payload = status.get_json()
        if payload["status"] not in {"queued", "running"}:
            break
        time.sleep(0.01)
    assert payload["status"] == "completed"
    assert payload["scope"] == "selected"
    assert payload["requestedCount"] == 1
    assert payload["eligibleCount"] == 1
    assert payload["excludedCount"] == 0
    assert payload["scrapedProductCount"] == 1
    assert payload["updatedCount"] == 1
    status_payload = client.get(
        "/api/shops/1/sync/status",
        headers={"Authorization": "Bearer secret"},
    ).get_json()
    assert status_payload["inProgress"] is False
    assert status_payload["status"] == "completed"
    assert status_payload["type"] == "price_stock"
    assert status_payload["progress"] == {"done": 1, "total": 1}
    assert status_payload["updatedCount"] == 1
    assert status_payload["requestedCount"] == 1
    assert status_payload["eligibleCount"] == 1
    assert status_payload["excludedCount"] == 0
    assert status_payload["startedAt"].endswith("Z")
    assert status_payload["lastCompletedAt"].endswith("Z")
    assert calls[0] == ("scrape", [42])
    assert calls[-1] == (
        "update",
        [("Revise", "123456789012", 1, 19.99)],
        "manual_selected",
    )


def test_manual_sync_reuses_supplier_data_checked_less_than_one_hour_ago(tmp_path):
    app = _app(tmp_path)
    database = app.config["EBAY_LISTING_DATABASE"]
    now = int(time.time())
    with sqlite3.connect(database) as conn:
        conn.execute("UPDATE products SET updated=? WHERE id=42", (now - 3599,))

    assert shop_overview_api_module._supplier_products_requiring_refresh(
        [42], observed_at=now, database=database
    ) == []

    with sqlite3.connect(database) as conn:
        conn.execute("UPDATE products SET updated=? WHERE id=42", (now - 3601,))
    assert shop_overview_api_module._supplier_products_requiring_refresh(
        [42], observed_at=now, database=database
    ) == [42]


def test_manual_sync_can_force_a_fresh_supplier_scrape(tmp_path, monkeypatch):
    import projects.seller_workspace.product.runner as product_runner
    import projects.seller_workspace.services.ebay.service as ebay_service
    import projects.seller_workspace.shop.export as shop_export

    app = _app(tmp_path)
    database = app.config["EBAY_LISTING_DATABASE"]
    with sqlite3.connect(database) as conn:
        conn.execute("UPDATE products SET updated=? WHERE id=42", (int(time.time()),))
    scraped = []
    monkeypatch.setattr(
        shop_overview_api_module,
        "get_shop_connection",
        lambda *args, **kwargs: SimpleNamespace(account_id=7),
    )
    monkeypatch.setattr(
        product_runner,
        "scrape_selected_products",
        lambda shop_ids, retries, product_ids, database: scraped.append(list(product_ids))
        or SimpleNamespace(processed_product_ids=tuple(product_ids)),
    )
    monkeypatch.setattr(
        shop_export,
        "get_shop_update_rows",
        lambda shop_id, database: [("Revise", "123456789012", 1, 19.99)],
    )
    monkeypatch.setattr(
        ebay_service,
        "update_changed_shop_listings",
        lambda *args, **kwargs: SimpleNamespace(
            updated_count=0, updated_item_ids=[], warnings=[], errors={}, calls=0,
        ),
    )
    client = app.test_client()
    headers = {"Authorization": "Bearer secret"}

    def wait(job_id):
        payload = {}
        for _ in range(100):
            payload = client.get(
                "/api/shops/listings/sync",
                query_string={"shopId": 1, "jobId": job_id},
                headers=headers,
            ).get_json()
            if payload["status"] not in {"queued", "running"}:
                return payload
            time.sleep(0.01)
        return payload

    cached = client.post(
        "/api/shops/listings/sync",
        json={"shopId": 1, "itemIds": ["123456789012"]},
        headers=headers,
    ).get_json()
    cached_result = wait(cached["jobId"])
    assert cached_result["status"] == "completed"
    assert cached_result["scrapedProductCount"] == 0
    assert cached_result["forceScrape"] is False
    assert scraped == []

    forced = client.post(
        "/api/shops/listings/sync",
        json={"shopId": 1, "itemIds": ["123456789012"], "forceScrape": True},
        headers=headers,
    ).get_json()
    forced_result = wait(forced["jobId"])
    assert forced_result["status"] == "completed"
    assert forced_result["scrapedProductCount"] == 1
    assert forced_result["forceScrape"] is True
    assert scraped == [[42]]

    rejected = client.post(
        "/api/shops/listings/sync",
        json={"shopId": 1, "itemIds": ["123456789012"], "forceScrape": "yes"},
        headers=headers,
    )
    assert rejected.status_code == 400


def test_full_manual_sync_force_refreshes_monthly_limits_after_last_batch(tmp_path, monkeypatch):
    import projects.seller_workspace.product.runner as product_runner
    import projects.seller_workspace.services.ebay.service as ebay_service
    import projects.seller_workspace.shop.export as shop_export

    app = _app(tmp_path)
    refresh_calls = []
    monkeypatch.setattr(
        shop_overview_api_module,
        "get_shop_connection",
        lambda *args, **kwargs: SimpleNamespace(account_id=7),
    )
    monkeypatch.setattr(
        product_runner,
        "scrape_selected_products",
        lambda *args, **kwargs: SimpleNamespace(processed_product_ids=(42,)),
    )
    monkeypatch.setattr(
        shop_export,
        "get_shop_update_rows",
        lambda shop_id, database: [("Revise", "123456789012", 1, 19.99)],
    )
    monkeypatch.setattr(
        ebay_service,
        "update_changed_shop_listings",
        lambda *args, **kwargs: SimpleNamespace(
            updated_count=1, updated_item_ids=["123456789012"], warnings=[],
            errors={}, calls=1,
        ),
    )
    monkeypatch.setattr(
        shop_overview_api_module,
        "refresh_ebay_selling_limit",
        lambda shop_id, database, force: refresh_calls.append((shop_id, force)) or {
            "currency": "GBP",
            "ebayLimit": {"lastError": None},
            "usage": {
                "amountUsed": "92547.11", "quantityUsed": 826,
                "fetchedAt": 1234, "lastError": None,
            },
        },
    )

    client = app.test_client()
    queued = client.post(
        "/api/shops/listings/sync",
        json={"shopId": 1, "all": True},
        headers={"Authorization": "Bearer secret"},
    ).get_json()
    for _ in range(100):
        payload = client.get(
            "/api/shops/listings/sync",
            query_string={"shopId": 1, "jobId": queued["jobId"]},
            headers={"Authorization": "Bearer secret"},
        ).get_json()
        if payload["status"] not in {"queued", "running"}:
            break
        time.sleep(0.01)

    assert payload["status"] == "completed"
    assert refresh_calls == [(1, True)]
    assert payload["sellingLimitRefresh"]["usage"]["amountUsed"] == "92547.11"
    with sqlite3.connect(app.config["EBAY_LISTING_DATABASE"]) as connection:
        event = connection.execute(
            """SELECT outcome FROM ebayActivityEvents
               WHERE action='selling_limit_refreshed_after_full_sync'"""
        ).fetchone()
    assert event == ("success",)


def test_manual_listing_sync_requires_a_selection_or_all_scope(tmp_path, monkeypatch):
    app = _app(tmp_path)
    monkeypatch.setattr(
        shop_overview_api_module,
        "get_shop_connection",
        lambda *args, **kwargs: SimpleNamespace(account_id=7),
    )

    response = app.test_client().post(
        "/api/shops/listings/sync",
        json={"shopId": 1, "itemIds": []},
        headers={"Authorization": "Bearer secret"},
    )

    assert response.status_code == 400
    assert response.get_json()["error"] == "select at least one listing"


def test_manual_listing_sync_marks_a_job_from_a_previous_process_interrupted(tmp_path):
    app = _app(tmp_path)
    database = app.config["EBAY_LISTING_DATABASE"]
    with sqlite3.connect(database) as connection:
        connection.executescript(shop_overview_api_module.MANUAL_LISTING_SYNC_SCHEMA)
        connection.execute(
            """INSERT INTO ebayManualListingSyncJobs
                   (jobId, shopId, scope, status, created, updated)
               VALUES ('orphan-job', 1, 'all', 'running', 1000, 1000)"""
        )

    response = app.test_client().get(
        "/api/shops/listings/sync",
        query_string={"shopId": 1, "jobId": "orphan-job"},
        headers={"Authorization": "Bearer secret"},
    )

    assert response.status_code == 200
    assert response.get_json()["status"] == "failed"
    assert "application restart" in response.get_json()["error"]


def test_global_sync_status_exposes_persisted_failure(tmp_path):
    app = _app(tmp_path)
    database = app.config["EBAY_LISTING_DATABASE"]
    with sqlite3.connect(database) as connection:
        connection.executescript(shop_overview_api_module.MANUAL_LISTING_SYNC_SCHEMA)
        connection.execute(
            """INSERT INTO ebayManualListingSyncJobs
                   (jobId, shopId, scope, status, resultJson, error, created, updated)
               VALUES ('failed-job', 1, 'all', 'failed',
                       '{"progress":{"done":12,"total":30}}',
                       'eBay HTTP 504', 1000, 1010)"""
        )

    response = app.test_client().get(
        "/api/shops/1/sync/status",
        headers={"Authorization": "Bearer secret"},
    )

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["inProgress"] is False
    assert payload["status"] == "failed"
    assert payload["progress"] == {"done": 12, "total": 30}
    assert payload["requestedCount"] == 30
    assert payload["excludedCount"] == 0
    assert payload["error"] == "eBay HTTP 504"


def test_global_sync_status_distinguishes_checked_eligible_and_excluded(tmp_path):
    app = _app(tmp_path)
    database = app.config["EBAY_LISTING_DATABASE"]
    with sqlite3.connect(database) as connection:
        connection.executescript(shop_overview_api_module.MANUAL_LISTING_SYNC_SCHEMA)
        connection.execute(
            """INSERT INTO ebayManualListingSyncJobs
                   (jobId, shopId, scope, status, resultJson, created, updated)
               VALUES ('completed-job', 1, 'all', 'completed', ?, 1000, 1010)""",
            ('{"progress":{"done":1005,"total":1005},'
             '"requestedCount":1005,"eligibleCount":999,"updatedCount":999}',),
        )

    payload = app.test_client().get(
        "/api/shops/1/sync/status",
        headers={"Authorization": "Bearer secret"},
    ).get_json()

    assert payload["progress"] == {"done": 1005, "total": 1005}
    assert payload["requestedCount"] == 1005
    assert payload["eligibleCount"] == 999
    assert payload["excludedCount"] == 6
    assert payload["updatedCount"] == 999


def test_global_sync_status_includes_automatic_sync_runs(tmp_path):
    app = _app(tmp_path)
    database = app.config["EBAY_LISTING_DATABASE"]
    with sqlite3.connect(database) as connection:
        connection.execute(
            """INSERT INTO ebaySyncRuns
                   (shopId, mode, status, requestedCount, updatedCount,
                    failedCount, startedAt, finishedAt)
               VALUES (1, 'api', 'completed', 50, 47, 3, 2000, 2010)"""
        )

    payload = app.test_client().get(
        "/api/shops/1/sync/status",
        headers={"Authorization": "Bearer secret"},
    ).get_json()

    assert payload["status"] == "completed"
    assert payload["jobId"].startswith("api-")
    assert payload["progress"] == {"done": 50, "total": 50}
    assert payload["updatedCount"] == 47
    assert payload["lastCompletedAt"] == "1970-01-01T00:33:30Z"


def test_bulk_listing_removal_requires_explicit_confirmation_and_returns_item_results(tmp_path, monkeypatch):
    app = _app(tmp_path)
    calls = []
    result = SimpleNamespace(
        errors={"222": "cannot end listing"},
        to_dict=lambda: {
            "endedItemIds": ["111"],
            "errors": {"222": "cannot end listing"},
            "calls": 1,
            "endedCount": 1,
        },
    )
    monkeypatch.setattr(
        shop_overview_api_module,
        "remove_shop_listings",
        lambda shop_id, item_ids, reason, operator_comment, confirmations, database: calls.append(
            (shop_id, item_ids, reason, operator_comment)
        ) or result,
    )
    client = app.test_client()
    headers = {"Authorization": "Bearer secret"}

    rejected = client.post(
        "/api/shops/listings/remove",
        json={"shopId": 1, "itemIds": ["111"], "reason": "NotAvailable"},
        headers=headers,
    )
    response = client.post(
        "/api/shops/listings/remove",
        json={
            "shopId": 1,
            "itemIds": ["111", "222"],
            "reason": "OtherListingError",
            "operatorComment": "Duplicate listing created by mistake",
            "confirmations": {
                "selectionReviewed": True,
                "permanentRemovalAccepted": True,
                "phrase": "DELETE 2",
            },
        },
        headers=headers,
    )

    assert rejected.status_code == 400
    assert response.status_code == 200
    assert response.get_json()["ok"] is False
    assert response.get_json()["endedItemIds"] == ["111"]
    assert calls == [(1, ["111", "222"], "OtherListingError", "Duplicate listing created by mistake")]


def test_bulk_listing_removal_rejects_each_missing_confirmation_step(tmp_path, monkeypatch):
    app = _app(tmp_path)
    monkeypatch.setattr(
        shop_overview_api_module,
        "remove_shop_listings",
        lambda *args, **kwargs: pytest.fail("eBay removal must not run"),
    )
    client = app.test_client()
    headers = {"Authorization": "Bearer secret"}
    base = {
        "shopId": 1,
        "itemIds": ["111", "222"],
        "reason": "NotAvailable",
    }

    first = client.post(
        "/api/shops/listings/remove",
        json={**base, "confirmations": {}},
        headers=headers,
    )
    second = client.post(
        "/api/shops/listings/remove",
        json={**base, "confirmations": {"selectionReviewed": True}},
        headers=headers,
    )
    third = client.post(
        "/api/shops/listings/remove",
        json={
            **base,
            "confirmations": {
                "selectionReviewed": True,
                "permanentRemovalAccepted": True,
                "phrase": "DELETE 1",
            },
        },
        headers=headers,
    )

    assert first.status_code == 400
    assert "1/3" in first.get_json()["error"]
    assert second.status_code == 400
    assert "2/3" in second.get_json()["error"]
    assert third.status_code == 400
    assert "DELETE 2" in third.get_json()["error"]


def test_listing_identifier_resolution_is_scoped_to_the_authorized_shop(tmp_path, monkeypatch):
    app = _app(tmp_path)
    calls = []
    monkeypatch.setattr(
        shop_overview_api_module,
        "resolve_shop_listing_identifiers",
        lambda shop_id, identifiers, database: calls.append((shop_id, identifiers)) or [
            {"identifier": identifiers[0], "exists": True, "itemIds": ["111"]}
        ],
    )

    response = app.test_client().post(
        "/api/shops/listings/resolve-identifiers",
        json={"shopId": 1, "identifiers": ["SKU-1"]},
        headers={"Authorization": "Bearer secret"},
    )

    assert response.status_code == 200
    assert response.get_json()["matches"][0]["itemIds"] == ["111"]
    assert calls == [(1, ["SKU-1"])]


def test_onboarding_connect_creates_a_short_lived_oauth_grant(tmp_path, monkeypatch):
    app = _app(tmp_path)
    database = app.config["EBAY_LISTING_DATABASE"]
    monkeypatch.setattr(shop_overview_api_module, "load_ebay_oauth_config", lambda: None)
    monkeypatch.setattr(shop_overview_api_module, "validate_encryption_configuration", lambda: None)

    response = app.test_client().post(
        "/api/shops/onboarding/connect",
        json={"shopId": 1},
        headers={"Authorization": "Bearer secret"},
    )

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["connected"] is False
    assert payload["connectUrl"].startswith("https://w3line.pro/ebay/connect?grant=")
    assert payload["expiresAt"] > 0
    with sqlite3.connect(database) as conn:
        grant = conn.execute(
            "SELECT grantHash, shopId, expiresAt, usedAt FROM ebayConnectGrants"
        ).fetchone()
    assert len(grant[0]) == 64
    assert grant[1] == 1
    assert grant[2] == payload["expiresAt"]
    assert grant[3] is None


def test_onboarding_status_exposes_a_single_guided_progress_contract(tmp_path, monkeypatch):
    app = _app(tmp_path)
    expected = {
        "shopId": 1,
        "completedSteps": 3,
        "totalSteps": 8,
        "complete": False,
        "canActivateApiWrites": False,
        "steps": [{"id": "oauth", "label": "Connect", "state": "complete"}],
    }
    monkeypatch.setattr(
        shop_overview_api_module,
        "_onboarding_status_payload",
        lambda shop_id, database: expected,
    )

    response = app.test_client().post(
        "/api/shops/onboarding/status",
        json={"shopId": 1},
        headers={"Authorization": "Bearer secret"},
    )

    assert response.status_code == 200
    assert response.get_json() == {"ok": True, **expected}


def test_onboarding_api_activation_stays_blocked_until_every_prerequisite_is_complete(
    tmp_path, monkeypatch
):
    app = _app(tmp_path)
    monkeypatch.setattr(
        shop_overview_api_module,
        "_onboarding_status_payload",
        lambda shop_id, database: {
            "canActivateApiWrites": False,
            "steps": [
                {"id": "settings", "label": "Complete marketplace settings", "state": "pending"},
                {"id": "activation", "label": "Validate API writes", "state": "pending"},
            ],
        },
    )

    response = app.test_client().post(
        "/api/shops/onboarding/activate-api",
        json={"shopId": 1, "confirmation": "ENABLE-API-WRITES-1"},
        headers={"Authorization": "Bearer secret"},
    )

    assert response.status_code == 400
    assert "Complete marketplace settings" in response.get_json()["error"]


def test_onboarding_final_confirmation_enables_api_and_automatic_sync_together(
    tmp_path, monkeypatch
):
    app = _app(tmp_path)
    calls = []
    statuses = iter(
        [
            {
                "canActivateApiWrites": True,
                "steps": [{"id": "activation", "label": "Validate API writes", "state": "pending"}],
            },
            {
                "canActivateApiWrites": False,
                "complete": True,
                "steps": [{"id": "activation", "label": "Validate API writes", "state": "complete"}],
            },
        ]
    )
    monkeypatch.setattr(
        shop_overview_api_module,
        "_onboarding_status_payload",
        lambda shop_id, database: next(statuses),
    )
    monkeypatch.setattr(
        shop_overview_api_module,
        "ensure_api_activation_allowed",
        lambda shop_id, database: calls.append(("guard", shop_id)),
    )
    monkeypatch.setattr(
        shop_overview_api_module,
        "configure_shop_integration_mode",
        lambda shop_id, mode, database: calls.append(("mode", shop_id, mode)),
    )
    monkeypatch.setattr(
        shop_overview_api_module,
        "configure_shop_api",
        lambda shop_id, enabled, mode, max_updates_per_run, allow_zero_quantity, database:
            calls.append(("api", shop_id, enabled, mode, max_updates_per_run, allow_zero_quantity)),
    )
    monkeypatch.setattr(
        shop_overview_api_module,
        "configure_automatic_sync",
        lambda shop_id, enabled, database: calls.append(("automatic", shop_id, enabled)),
    )
    monkeypatch.setattr(
        shop_overview_api_module,
        "save_shop_integration_settings",
        lambda settings, database: calls.append(
            ("integration", settings.shop_id, settings.integration_validated)
        ),
    )
    monkeypatch.setattr(shop_overview_api_module, "record_activity_event", lambda *args, **kwargs: None)

    response = app.test_client().post(
        "/api/shops/onboarding/activate-api",
        json={"shopId": 1, "confirmation": "ENABLE-API-WRITES-1"},
        headers={"Authorization": "Bearer secret"},
    )

    assert response.status_code == 200
    assert response.get_json()["complete"] is True
    assert calls == [
        ("guard", 1),
        ("mode", 1, "api"),
        ("api", 1, True, "api", 50, True),
        ("automatic", 1, True),
        ("integration", 1, True),
    ]


def test_onboarding_default_marketplace_must_exist_in_the_shop_repository(tmp_path):
    app = _app(tmp_path)
    database = app.config["EBAY_LISTING_DATABASE"]
    upsert_discovered_listing(
        DiscoveredListingObservation(1, "EBAY_DE", "333333333333", "seller_hub_csv"),
        database=database,
    )
    with sqlite3.connect(database) as conn:
        conn.execute(
            "UPDATE ebayDiscoveredListings SET marketplaceId='EBAY_UNKNOWN' WHERE ebayId='333333333333'"
        )
    upsert_discovered_listing(
        DiscoveredListingObservation(1, "EBAY_DE", "444444444444", "seller_hub_csv"),
        database=database,
    )
    client = app.test_client()

    rejected = client.put(
        "/api/shops/onboarding/default-marketplace",
        json={"shopId": 1, "marketplaceId": "EBAY_FR"},
        headers={"Authorization": "Bearer secret"},
    )
    saved = client.put(
        "/api/shops/onboarding/default-marketplace",
        json={"shopId": 1, "marketplaceId": "EBAY_DE"},
        headers={"Authorization": "Bearer secret"},
    )
    overview = client.post(
        "/api/shops/overview",
        json={"shopId": 1},
        headers={"Authorization": "Bearer secret"},
    )

    assert rejected.status_code == 400
    assert saved.status_code == 200
    assert saved.get_json()["defaultMarketplaceId"] == "EBAY_DE"
    assert overview.get_json()["defaultMarketplaceId"] == "EBAY_DE"
    assert overview.get_json()["availableMarketplaceIds"] == ["EBAY_DE"]


def test_shop_overview_marks_custom_label_match_as_unconfirmed_suggestion(tmp_path):
    app = _app(tmp_path)
    database = app.config["EBAY_LISTING_DATABASE"]
    with sqlite3.connect(database) as conn:
        conn.executescript("""
            CREATE TABLE catalogs (id INTEGER PRIMARY KEY, shopId INTEGER);
            CREATE TABLE catalogProduct (catalogId INTEGER, productId INTEGER);
            INSERT INTO catalogs VALUES (7, 1);
            INSERT INTO products VALUES
                (84, 'REF-CANDIDATE', 'Suggested product',
                 'https://supplier.test/p/84', 12, 1, 1000);
            INSERT INTO catalogProduct VALUES (7, 84);
            """)
    upsert_discovered_listing(
        DiscoveredListingObservation(
            1,
            "EBAY_FR",
            "222222222222",
            "api",
            title="Untracked listing",
            sku="REF-CANDIDATE",
        ),
        database=database,
    )

    response = app.test_client().post(
        "/api/shops/overview",
        json={"shopId": 1},
        headers={"Authorization": "Bearer secret"},
    )

    assert response.status_code == 200
    listing = response.get_json()["discoveredListings"][0]
    assert listing["linkStatus"] == "untracked"
    assert listing["associationSuggestion"] == {
        "kind": "custom_label_exact",
        "customLabel": "REF-CANDIDATE",
        "productId": 84,
        "reference": "REF-CANDIDATE",
        "title": "Suggested product",
        "sourceUrl": "https://supplier.test/p/84",
        "requiresConfirmation": True,
    }


def test_web_session_can_access_only_an_authorized_shop(tmp_path):
    app = _app(tmp_path)
    database = app.config["EBAY_LISTING_DATABASE"]
    create_web_user(
        "seller@example.com",
        "a-long-test-password",
        [1],
        database=database,
    )
    session = authenticate_web_user(
        "seller@example.com",
        "a-long-test-password",
        database=database,
    )
    client = app.test_client()
    client.set_cookie("w3line_web_session", session.token, domain="localhost")

    allowed = client.post("/api/shops/overview", json={"shopId": 1})
    denied = client.post("/api/shops/overview", json={"shopId": 11})

    assert allowed.status_code == 200
    assert denied.status_code == 401


def test_performance_feedback_requires_web_session_and_records_operator_event(tmp_path):
    app = _app(tmp_path)
    database = app.config["EBAY_LISTING_DATABASE"]
    create_web_user(
        "seller@example.com",
        "a-long-test-password",
        [1],
        database=database,
    )
    session = authenticate_web_user(
        "seller@example.com",
        "a-long-test-password",
        database=database,
    )
    advice = {
        "ruleVersion": RULE_VERSION,
        "code": "IMPROVE_LISTING",
        "group": "listing",
        "confidence": "medium",
        "shortEvidence": "500 impr. · 5 vues",
        "summary": "Examiner la fiche.",
        "priceEffect": {"state": "none", "ruleVersion": RULE_VERSION},
    }
    advice["recommendationId"] = performance_advice_id("123456789012", advice)
    payload = {
        "shopId": 1,
        "ebayId": "123456789012",
        "marketplaceId": "EBAY_FR",
        "recommendation": advice,
        "feedback": "not_relevant",
        "reasons": ["known_external_cause"],
        "comment": "Campagne arrêtée volontairement.",
        "actionPlanned": False,
        "requestId": "feedback-request-0001",
    }

    assert app.test_client().post("/api/shops/performance/feedback", json=payload).status_code == 401
    client = app.test_client()
    client.set_cookie("w3line_web_session", session.token, domain="localhost")
    response = client.post("/api/shops/performance/feedback", json=payload)

    assert response.status_code == 200
    assert response.get_json()["feedback"]["feedback"] == "not_relevant"
    with sqlite3.connect(database) as conn:
        row = conn.execute(
            "SELECT actor, action, subjectId FROM ebayActivityEvents"
        ).fetchone()
    assert row == ("seller@example.com", "performance_advice_feedback", "123456789012")


def test_performance_follow_up_uses_authenticated_existing_journal_contract(tmp_path, monkeypatch):
    app = _app(tmp_path)
    database = app.config["EBAY_LISTING_DATABASE"]
    create_web_user(
        "seller@example.com", "a-long-test-password", [1], database=database
    )
    session = authenticate_web_user(
        "seller@example.com", "a-long-test-password", database=database
    )
    calls = []

    def record(shop_id, ebay_id, initial_id, **kwargs):
        calls.append((shop_id, ebay_id, initial_id, kwargs))
        return {"outcome": kwargs["outcome"], "followUpStatus": "completed"}

    monkeypatch.setattr(shop_overview_api_module, "record_performance_advice_follow_up", record)
    payload = {
        "shopId": 1,
        "ebayId": "123456789012",
        "marketplaceId": "EBAY_FR",
        "initialFeedbackEventId": 42,
        "outcome": "neutral",
        "actionPerformed": False,
        "actionType": "not_performed",
        "actionDate": "",
        "comment": "Aucune action finalement effectuée.",
        "currentEvidence": {"views": {"state": "observed", "label": "25"}},
        "requestId": "follow-up-request-0001",
    }

    assert app.test_client().post("/api/shops/performance/follow-up", json=payload).status_code == 401
    client = app.test_client()
    client.set_cookie("w3line_web_session", session.token, domain="localhost")
    response = client.post("/api/shops/performance/follow-up", json=payload)

    assert response.status_code == 200
    assert response.get_json()["followUp"]["outcome"] == "neutral"
    assert calls[0][0:3] == (1, "123456789012", 42)
    assert calls[0][3]["actor"] == "seller@example.com"
    assert calls[0][3]["action_performed"] is False


def test_system_health_api_is_authenticated_and_not_scoped_to_a_shop(tmp_path, monkeypatch):
    app = _app(tmp_path)
    database = app.config["EBAY_LISTING_DATABASE"]
    create_web_user(
        "seller@example.com",
        "a-long-test-password",
        [1],
        database=database,
    )
    session = authenticate_web_user(
        "seller@example.com",
        "a-long-test-password",
        database=database,
    )
    expected = {
        "scope": "system",
        "score": 90,
        "status": "warning",
        "issueCount": 1,
        "issues": [],
        "metrics": {},
        "scoring": {},
        "generatedAt": "2026-11-03T00:00:00Z",
    }
    monkeypatch.setattr(
        shop_overview_api_module,
        "build_system_health",
        lambda database: expected,
    )
    anonymous = app.test_client().get("/api/shops/system/health")
    client = app.test_client()
    client.set_cookie("w3line_web_session", session.token, domain="localhost")
    response = client.get("/api/shops/system/health")

    assert anonymous.status_code == 401
    assert response.status_code == 200
    assert response.get_json() == {"ok": True, **expected}


def test_review_endpoint_includes_internal_drafts_awaiting_human_review(tmp_path):
    app = _app(tmp_path)
    database = app.config["EBAY_LISTING_DATABASE"]
    snapshot = {
        "proposal": {
            "title": "Draft product",
            "images": ["https://images.example.test/product.jpg"],
        }
    }
    with sqlite3.connect(database) as conn:
        conn.executescript(DRAFT_REVIEW_SCHEMA)
        conn.execute(
            """
            INSERT INTO ebayListingDrafts (
                shopId, marketplaceId, sourceId, proposedSnapshotJson,
                currentSnapshotJson, status
            ) VALUES (1, 'EBAY_FR', 'SOURCE-1', ?, ?, 'NEEDS_REVIEW')
            """,
            (json.dumps(snapshot), json.dumps(snapshot)),
        )

    response = app.test_client().post(
        "/api/shops/review",
        json={"shopId": 1, "severity": "blocking"},
        headers={"Authorization": "Bearer secret"},
    )

    assert response.status_code == 200
    assert response.get_json()["drafts"] == [
        {
            "image": "https://images.example.test/product.jpg",
            "lastError": None,
            "lastErrorCode": None,
            "listingDraftId": 1,
            "marketplaceId": "EBAY_FR",
            "readyToPublish": False,
            "sourceId": "SOURCE-1",
            "sourceType": None,
            "sourceUrl": None,
            "status": "NEEDS_REVIEW",
            "title": "Draft product",
            "updatedAt": response.get_json()["drafts"][0]["updatedAt"],
        }
    ]


def _review_draft_snapshot():
    return {
        "marketplace_id": "EBAY_FR",
        "source_id": "SOURCE-1",
        "status": "NEEDS_REVIEW",
        "description_template": "none",
        "category": {
            "selected_category_id": "123",
            "reason": "matches title",
            "evidence": "Draft product",
        },
        "proposal": {
            "title": "Draft product",
            "description": "A captured product.",
            "aspects": [{"name": "Brand", "value": "Acme", "evidence": "Acme"}],
            "images": ["https://images.example.test/product.jpg"],
            "primary_image": "https://images.example.test/product.jpg",
        },
    }


def test_review_draft_detail_and_reject_stay_on_the_internal_queue(tmp_path):
    app = _app(tmp_path)
    database = app.config["EBAY_LISTING_DATABASE"]
    snapshot = _review_draft_snapshot()
    with sqlite3.connect(database) as conn:
        conn.executescript(DRAFT_REVIEW_SCHEMA)
        conn.execute(
            """
            INSERT INTO ebayListingDrafts (
                shopId, marketplaceId, sourceId, proposedSnapshotJson,
                currentSnapshotJson, status
            ) VALUES (1, 'EBAY_FR', 'SOURCE-1', ?, ?, 'NEEDS_REVIEW')
            """,
            (json.dumps(snapshot), json.dumps(snapshot)),
        )
    client = app.test_client()
    headers = {"Authorization": "Bearer secret"}

    detail = client.post(
        "/api/shops/review/draft",
        json={"shopId": 1, "listingDraftId": 1},
        headers=headers,
    )
    assert detail.status_code == 200
    draft = detail.get_json()["draft"]
    assert draft["title"] == "Draft product"
    assert draft["sourceUrl"] is None
    assert draft["readyToPublish"] is False
    assert draft["aspects"] == [{"name": "Brand", "value": "Acme"}]

    blocked = client.post(
        "/api/shops/review/draft/publish",
        json={"shopId": 1, "listingDraftId": 1},
        headers=headers,
    )
    assert blocked.status_code == 422
    assert blocked.get_json()["code"] == "source_url_missing"

    rejected = client.post(
        "/api/shops/review/draft/reject",
        json={"shopId": 1, "listingDraftId": 1, "comment": "Wrong product"},
        headers=headers,
    )
    assert rejected.status_code == 200
    assert rejected.get_json()["status"] == "REJECTED"

    queue = client.post(
        "/api/shops/review",
        json={"shopId": 1, "status": "open"},
        headers=headers,
    )
    assert queue.get_json()["drafts"] == []


def test_activity_endpoint_filters_normalized_events_for_authenticated_shop(tmp_path):
    app = _app(tmp_path)
    database = app.config["EBAY_LISTING_DATABASE"]
    record_activity_event(
        1,
        "stock",
        "stock_updated",
        "Stock updated",
        subject_id="PAA000042",
        source="automatic_sync",
        before={"quantity": 2},
        after={"quantity": 1},
        database=database,
    )

    response = app.test_client().post(
        "/api/shops/activity",
        json={"shopId": 1, "category": "stock"},
        headers={"Authorization": "Bearer secret"},
    )

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["pagination"]["total"] == 1
    assert payload["events"][0]["summary"] == "quantity: 1"
    assert "before" not in payload["events"][0]
    detail = app.test_client().post(
        "/api/shops/activity/detail",
        json={"shopId": 1, "eventId": payload["events"][0]["eventId"]},
        headers={"Authorization": "Bearer secret"},
    )
    assert detail.get_json()["event"]["before"] == {"quantity": 2}
    assert detail.get_json()["event"]["after"] == {"quantity": 1}
    assert payload["natureCounts"]["sync"] == 1
    assert "aspectResolutionMetrics" not in payload

    aspects = app.test_client().post(
        "/api/shops/aspects",
        json={"shopId": 1},
        headers={"Authorization": "Bearer secret"},
    )
    assert aspects.status_code == 200
    assert aspects.get_json()["aspectResolutionMetrics"] == []
    assert aspects.get_json()["periodDays"] == 30

    by_nature = app.test_client().post(
        "/api/shops/activity",
        json={"shopId": 1, "nature": "sync"},
        headers={"Authorization": "Bearer secret"},
    )
    assert by_nature.status_code == 200
    assert by_nature.get_json()["pagination"]["total"] == 1


def test_shop_settings_endpoint_reads_and_updates_safe_defaults(tmp_path):
    app = _app(tmp_path)
    database = app.config["EBAY_LISTING_DATABASE"]
    with sqlite3.connect(database) as conn:
        conn.execute("ALTER TABLE shopParameters ADD COLUMN name TEXT DEFAULT 'Test shop'")
        conn.execute("ALTER TABLE shopParameters ADD COLUMN defaultQuantity INTEGER DEFAULT 1")
        conn.execute("ALTER TABLE shopParameters ADD COLUMN updated INTEGER DEFAULT 0")

    client = app.test_client()
    response = client.put(
        "/api/shops/settings",
        json={
            "shopId": 1,
            "name": "Berlin store",
            "defaultMargin": "2.5",
            "currencyCode": "EUR",
            "defaultQuantity": 3,
            "ebayVariableFeeRate": "12.5",
            "ebayFixedFee": "0.35",
            "defaultAdvertisingRate": "2.0",
        },
        headers={"Authorization": "Bearer secret"},
    )

    assert response.status_code == 200
    assert response.get_json()["name"] == "Berlin store"
    assert response.get_json()["defaults"]["defaultMargin"] == "2.5"
    assert response.get_json()["defaults"]["defaultPricingMode"] == "percent"
    assert response.get_json()["defaults"]["defaultAmount"] is None
    assert response.get_json()["defaults"]["defaultQuantity"] == 3
    assert response.get_json()["defaults"]["ebayVariableFeeRate"] == "12.5"
    assert response.get_json()["defaults"]["ebayFixedFee"] == "0.35"
    assert response.get_json()["defaults"]["defaultAdvertisingRate"] == "2.0"
    assert response.get_json()["defaults"]["maximumAdvertisingRate"] == "4.0"
    assert response.get_json()["defaults"]["minimumNetMargin"] == "17.00"
    assert response.get_json()["defaults"]["marginCoefficient"] == "0.50"
    assert response.get_json()["defaults"]["marginBase"] == "7.00"
    upsert_discovered_listing(
        DiscoveredListingObservation(
            1,
            "EBAY_FR",
            "123456789012",
            "api",
            current_price="30.00",
            currency="EUR",
            product_id=42,
        ),
        database=database,
    )
    listing_payload = client.post(
        "/api/shops/listings",
        json={"shopId": 1},
        headers={"Authorization": "Bearer secret"},
    ).get_json()["listings"][0]
    assert listing_payload["sourceCost"] == {"value": "10.0", "currency": "EUR"}
    assert listing_payload["profitEstimate"]["value"] == "15.30"
    assert listing_payload["profitEstimate"]["fees"]["advertisingRate"] == "2.0"
    assert listing_payload["advertising"] == {
        "mode": "managed",
        "managed": True,
        "rate": "2.0",
            "defaultRate": "2.0",
            "maximumRate": "4.0",
            "editable": True,
    }
    activity = client.post(
        "/api/shops/activity",
        json={"shopId": 1, "category": "settings"},
        headers={"Authorization": "Bearer secret"},
    ).get_json()
    assert activity["pagination"]["total"] == 1

    switched = client.put(
        "/api/shops/settings",
        json={
            "shopId": 1,
            "defaultPricingMode": "amount",
            "defaultMargin": "2.5",
            "defaultAmount": "10",
            "currencyCode": "EUR",
            "defaultQuantity": 3,
            "ebayVariableFeeRate": "12.5",
            "ebayFixedFee": "0.35",
            "defaultAdvertisingRate": "2.0",
        },
        headers={"Authorization": "Bearer secret"},
    )
    assert switched.status_code == 200
    assert switched.get_json()["defaults"]["defaultPricingMode"] == "amount"
    assert switched.get_json()["defaults"]["defaultAmount"] == "10.00"

    invalid = client.put(
        "/api/shops/settings",
        json={
            "shopId": 1,
            "defaultMargin": "2.5",
            "currencyCode": "EUR",
            "defaultQuantity": 0,
        },
        headers={"Authorization": "Bearer secret"},
    )
    assert invalid.status_code == 400


def test_listing_ads_endpoint_applies_selected_mode(tmp_path, monkeypatch):
    app = _app(tmp_path)
    calls = []

    def apply(shop_id, ebay_id, *, advertising_rate, managed, database):
        calls.append((shop_id, ebay_id, advertising_rate, managed, database))
        return {
            "ebayId": ebay_id,
            "marketplaceId": "EBAY_FR",
            "mode": "managed" if managed else "custom",
            "advertisingRate": "2.0" if managed else str(advertising_rate),
            "calls": 2,
        }

    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.service.apply_listing_advertising_rate",
        apply,
    )
    response = app.test_client().put(
        "/api/shops/listings/ads",
        json={
            "shopId": 1,
            "ebayId": "123456789012",
            "managed": False,
            "advertisingRate": 3,
        },
        headers={"Authorization": "Bearer secret"},
    )

    assert response.status_code == 200
    assert response.get_json()["mode"] == "custom"
    assert calls == [
        (1, "123456789012", 3, False, app.config["EBAY_LISTING_DATABASE"])
    ]


def test_shop_settings_store_profit_calculation_per_marketplace(tmp_path):
    app = _app(tmp_path)
    database = app.config["EBAY_LISTING_DATABASE"]
    with sqlite3.connect(database) as conn:
        conn.execute("ALTER TABLE shopParameters ADD COLUMN name TEXT DEFAULT 'Test shop'")
        conn.execute("ALTER TABLE shopParameters ADD COLUMN defaultQuantity INTEGER DEFAULT 1")
        conn.execute("ALTER TABLE shopParameters ADD COLUMN updated INTEGER DEFAULT 0")
    upsert_discovered_listing(
        DiscoveredListingObservation(
            1, "EBAY_DE", "123456789012", "api", current_price="30.00",
            currency="EUR", product_id=42,
        ),
        database=database,
    )

    response = app.test_client().put(
        "/api/shops/settings",
        json={
            "shopId": 1,
            "defaultPricingMode": "managed",
            "defaultMargin": "3",
            "currencyCode": "EUR",
            "defaultQuantity": 1,
            "marketplaceProfitSettings": [{
                "marketplaceId": "EBAY_DE",
                "ebayVariableFeeRate": "11",
                "ebayFixedFee": "0.45",
                "defaultAdvertisingRate": "3",
                "marginCoefficient": "0.7",
                "marginBase": "9",
                "adsAutomation": {
                    "enabled": True,
                    "reviewWindowDays": 21,
                    "cooldownDays": 14,
                    "stepRate": "0.5",
                },
            }],
            "marketplaceStockSettings": [{
                "marketplaceId": "EBAY_DE",
                "shippingDelayBusinessDays": 6,
                "minimumAutoStockConfidence": 10,
                "defaultStockMode": "Auto",
            }],
        },
        headers={"Authorization": "Bearer secret"},
    )

    assert response.status_code == 200
    location = response.get_json()["itemLocations"][0]
    assert location["marketplaceId"] == "EBAY_DE"
    assert location["profitCalculation"] == {
        "marketplaceId": "EBAY_DE",
        "ebayVariableFeeRate": "11.0",
        "ebayFixedFee": "0.45",
        "defaultAdvertisingRate": "3.0",
        "maximumAdvertisingRate": "4.0",
        "minimumNetMargin": "17.00",
        "marginCoefficient": "0.70",
        "marginBase": "9.00",
        "configured": True,
        "inheritedFromShop": False,
        "adsAutomation": {
            "enabled": True,
            "reviewWindowDays": 21,
            "cooldownDays": 14,
            "stepRate": "0.5",
        },
    }
    assert location["stockStrategy"] == {
        "marketplaceId": "EBAY_DE",
        "shippingDelayBusinessDays": 6,
        "minimumAutoStockConfidence": 10,
        "defaultStockMode": "Auto",
    }


def test_listing_stock_strategy_updates_one_or_many_listings(tmp_path, monkeypatch):
    app = _app(tmp_path)
    database = app.config["EBAY_LISTING_DATABASE"]
    with sqlite3.connect(database) as conn:
        conn.execute("INSERT INTO quantities VALUES (3, 'Auto')")
        conn.execute(
            """CREATE TABLE ebayListingSyncState (
                   shopId INTEGER, ebayId TEXT, quantity INTEGER, price TEXT,
                   lastSyncedAt INTEGER
               )"""
        )
        conn.execute(
            "INSERT INTO ebayListingSyncState VALUES (1, '123456789012', 2, '39.90', 1000)"
        )
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.shop_overview_api._queue_manual_listing_sync",
        lambda *args, **kwargs: (
            {"jobId": "sync-1", "status": "queued", "alreadyRunning": False}, 202
        ),
    )
    client = app.test_client()
    response = client.put(
        "/api/shops/listings/stock-mode",
        json={"shopId": 1, "itemIds": ["123456789012"], "mode": "Auto"},
        headers={"Authorization": "Bearer secret"},
    )
    assert response.status_code == 202
    assert response.get_json()["updatedCount"] == 1
    assert response.get_json()["sync"]["jobId"] == "sync-1"
    with sqlite3.connect(database) as conn:
        assert conn.execute("SELECT quantityId FROM listings").fetchone() == (3,)
        before_json, after_json = conn.execute(
            """SELECT beforeJson, afterJson FROM ebayActivityEvents
               WHERE action='stock_strategy_updated' ORDER BY id DESC LIMIT 1"""
        ).fetchone()
    assert json.loads(before_json) == {"mode": "Suiveur", "price": 39.9, "quantity": 2}
    assert json.loads(after_json) == {"mode": "Auto", "price": 39.9, "quantity": 2}

    upsert_discovered_listing(
        DiscoveredListingObservation(
            1, "EBAY_FR", "123456789012", "api", product_id=42
        ),
        database=database,
    )
    filtered = client.post(
        "/api/shops/listings",
        json={"shopId": 1, "stockMode": "Auto"},
        headers={"Authorization": "Bearer secret"},
    )
    assert filtered.status_code == 200
    assert [item["ebayId"] for item in filtered.get_json()["listings"]] == ["123456789012"]
    empty_filter = client.post(
        "/api/shops/listings",
        json={"shopId": 1, "stockMode": "Suiveur"},
        headers={"Authorization": "Bearer secret"},
    )
    assert empty_filter.status_code == 200
    assert empty_filter.get_json()["listings"] == []

    upsert_discovered_listing(
        DiscoveredListingObservation(1, "EBAY_DE", "398363078237", "api"),
        database=database,
    )
    partial = client.put(
        "/api/shops/listings/stock-mode",
        json={
            "shopId": 1,
            "itemIds": ["123456789012", "398363078237"],
            "mode": "Suiveur",
        },
        headers={"Authorization": "Bearer secret"},
    )
    assert partial.status_code == 202
    assert partial.get_json()["updatedItemIds"] == ["123456789012"]
    assert partial.get_json()["skippedItemIds"] == ["398363078237"]

    invalid = client.put(
        "/api/shops/listings/stock-mode",
        json={"shopId": 1, "itemIds": ["123456789012"], "mode": "Unknown"},
        headers={"Authorization": "Bearer secret"},
    )
    assert invalid.status_code == 400


def test_listings_api_fills_blank_issue_identity_from_source_route_and_drafts(tmp_path):
    app = _app(tmp_path)
    database = app.config["EBAY_LISTING_DATABASE"]
    with sqlite3.connect(database) as conn:
        conn.execute(
            """
            CREATE TABLE ebayShopPreferences (
                shopId INTEGER PRIMARY KEY,
                defaultMarketplaceId TEXT,
                created INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
                updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now'))
            )
            """
        )
        conn.execute(
            "INSERT INTO ebayShopPreferences (shopId, defaultMarketplaceId) VALUES (1, 'EBAY_DE')"
        )
        conn.execute(
            """
            INSERT INTO products VALUES
                (99, 'PVU000099', 'VEVOR scissor jack',
                 'https://supplier.test/p/99', 8, 1, 1000)
            """
        )
        conn.execute(
            "INSERT INTO listings VALUES (1, 42, 396641070508, 3, 2)"
        )
        conn.execute(
            "INSERT INTO listings VALUES (1, 99, 222000000001, 3, 2)"
        )
        conn.execute(
            """
            INSERT INTO ebaySourceCaptures (sourceType, sourceId, sourceUrl, rawPayloadJson)
            VALUES ('vevor', 'P99', 'https://supplier.test/p/99', ?)
            """,
            (json.dumps({"images": ["https://img.example.test/from-capture.jpg"]}),),
        )
        conn.execute(
            "INSERT INTO ebayProductDrafts (sourceCaptureId, canonicalPayloadJson) VALUES (?, ?)",
            (2, json.dumps({"images": ["https://img.example.test/from-draft.jpg"]})),
        )
        conn.executescript(
            """
            CREATE TABLE ebayListingDrafts (
                id INTEGER PRIMARY KEY,
                shopId INTEGER NOT NULL,
                currentSnapshotJson TEXT NOT NULL
            );
            CREATE TABLE ebayAssistedPublicationWorkflows (
                listingDraftId INTEGER PRIMARY KEY,
                listingId TEXT
            );
            CREATE TABLE ebayListingRoutes (
                shopId INTEGER NOT NULL,
                ebayId TEXT NOT NULL,
                ebayAccountId INTEGER,
                marketplaceId TEXT NOT NULL,
                apiModel TEXT NOT NULL,
                offerId TEXT,
                sku TEXT,
                PRIMARY KEY (shopId, ebayId)
            );
            INSERT INTO ebayListingDrafts (id, shopId, currentSnapshotJson)
            VALUES (
                9, 1,
                '{"proposal":{"images":["https://img.example.test/from-workflow.jpg"]}}'
            );
            INSERT INTO ebayAssistedPublicationWorkflows (listingDraftId, listingId)
            VALUES (9, '396641070508');
            INSERT INTO ebayListingRoutes (shopId, ebayId, marketplaceId, apiModel, sku)
            VALUES (1, '222000000001', 'EBAY_FR', 'trading', 'ROUTE-SKU');
            """
        )
    upsert_discovered_listing(
        DiscoveredListingObservation(
            1,
            "EBAY_UNKNOWN",
            "396641070508",
            "api",
            remote_state="ended",
            product_id=42,
        ),
        database=database,
    )
    upsert_discovered_listing(
        DiscoveredListingObservation(
            1,
            "EBAY_UNKNOWN",
            "222000000001",
            "api",
            remote_state="ended",
            product_id=99,
        ),
        database=database,
    )

    payload = app.test_client().post(
        "/api/shops/listings",
        json={"shopId": 1, "remoteState": "ended"},
        headers={"Authorization": "Bearer secret"},
    ).get_json()
    listings = {listing["ebayId"]: listing for listing in payload["listings"]}

    workflow_listing = listings["396641070508"]
    assert workflow_listing["title"] == "Visible product"
    assert is_canonical_inventory_sku(workflow_listing["sku"])
    assert workflow_listing["marketplaceId"] == "EBAY_DE"
    assert workflow_listing["imageUrl"] == "https://img.example.test/from-workflow.jpg"
    assert workflow_listing["source"]["title"] == "Visible product"
    assert workflow_listing["source"]["imageUrl"] == "https://img.example.test/from-workflow.jpg"

    routed_listing = listings["222000000001"]
    assert routed_listing["title"] == "VEVOR scissor jack"
    assert is_canonical_inventory_sku(routed_listing["sku"])
    assert routed_listing["sku"] != workflow_listing["sku"]
    assert routed_listing["marketplaceId"] == "EBAY_FR"
    assert routed_listing["apiModel"] == "trading"
    assert routed_listing["imageUrl"] == "https://img.example.test/from-draft.jpg"


def test_listings_markup_updates_percent_amount_and_fixed_price(tmp_path):
    app = _app(tmp_path)
    database = app.config["EBAY_LISTING_DATABASE"]
    from projects.seller_workspace.services.ebay.listing.shop_pricing import upsert_shop_listing_pricing

    upsert_shop_listing_pricing(1, "3", "EUR", database=database)
    upsert_discovered_listing(
        DiscoveredListingObservation(
            1, "EBAY_FR", "123456789012", "api", current_price="30.00",
            currency="EUR", product_id=42,
        ),
        database=database,
    )
    client = app.test_client()
    headers = {"Authorization": "Bearer secret"}
    listing = client.post("/api/shops/listings", json={"shopId": 1}, headers=headers).get_json()["listings"][0]
    assert listing["markup"]["mode"] == "percent"
    assert listing["markup"]["display"] == "+200 %"
    assert listing["targetPrice"] == "30.00"

    updated = client.put(
        "/api/shops/listings/markup",
        json={"shopId": 1, "itemIds": ["123456789012"], "mode": "percent", "value": "50"},
        headers=headers,
    )
    assert updated.status_code == 200
    payload = updated.get_json()
    assert payload["updatedCount"] == 1
    assert payload["preview"]["toPrice"] == "15.00"
    assert payload["ebayWritePerformed"] is False

    ids = client.post(
        "/api/shops/listings",
        json={"shopId": 1, "idsOnly": True},
        headers=headers,
    ).get_json()
    assert ids["itemIds"] == ["123456789012"]

    undo = client.put(
        "/api/shops/listings/markup",
        json={"shopId": 1, "itemIds": ["123456789012"], "restore": payload["previous"]},
        headers=headers,
    )
    assert undo.status_code == 200
    restored = client.post("/api/shops/listings", json={"shopId": 1}, headers=headers).get_json()["listings"][0]
    assert restored["markup"]["display"] == "+200 %"

    fixed = client.put(
        "/api/shops/listings/markup",
        json={"shopId": 1, "itemIds": ["123456789012"], "price": "22.50"},
        headers=headers,
    )
    assert fixed.status_code == 200
    listing = client.post("/api/shops/listings", json={"shopId": 1}, headers=headers).get_json()["listings"][0]
    assert listing["markup"]["mode"] == "fixed"
    assert listing["targetPrice"] == "22.50"
    too_low = client.put(
        "/api/shops/listings/markup",
        json={"shopId": 1, "itemIds": ["123456789012"], "price": "10"},
        headers=headers,
    )
    assert too_low.status_code == 400


def test_managed_listing_price_and_minimum_preview_use_shop_fees(tmp_path):
    app = _app(tmp_path)
    database = app.config["EBAY_LISTING_DATABASE"]
    from projects.seller_workspace.services.ebay.listing.shop_pricing import upsert_shop_listing_pricing
    from projects.seller_workspace.services.ebay.listing_economics import save_shop_profit_settings

    upsert_shop_listing_pricing(1, "3", "EUR", database=database)
    save_shop_profit_settings(1, "10", "0.35", "2", "17", database=database)
    upsert_discovered_listing(
        DiscoveredListingObservation(
            1, "EBAY_FR", "123456789012", "api", current_price="30.00",
            currency="EUR", product_id=42,
        ),
        database=database,
    )
    with sqlite3.connect(database) as conn:
        conn.execute("UPDATE products SET price = 20 WHERE id = 42")
    client = app.test_client()
    headers = {"Authorization": "Bearer secret"}
    preview = client.post(
        "/api/shops/pricing/minimum",
        json={"shopId": 1, "cost": "20", "price": "42.44"},
        headers=headers,
    )
    assert preview.status_code == 200
    assert preview.get_json()["minimumPrice"] == "42.44"
    assert preview.get_json()["requiredNetMargin"] == "17.00"
    assert preview.get_json()["netMargin"] == "17.00"
    assert preview.get_json()["meetsMinimum"] is True
    expensive = client.post(
        "/api/shops/pricing/minimum",
        json={"shopId": 1, "cost": "100", "price": "178.81"},
        headers=headers,
    )
    assert expensive.get_json()["minimumPrice"] == "178.81"
    assert expensive.get_json()["requiredNetMargin"] == "57.00"
    assert expensive.get_json()["meetsMinimum"] is True

    updated = client.put(
        "/api/shops/listings/markup",
        json={"shopId": 1, "itemIds": ["123456789012"], "managed": True},
        headers=headers,
    )
    assert updated.status_code == 200
    assert updated.get_json()["preview"]["toPrice"] == "42.44"
    listing = client.post("/api/shops/listings", json={"shopId": 1}, headers=headers).get_json()["listings"][0]
    assert listing["markup"]["managed"] is True
    assert listing["markup"]["managedPrice"] == "42.44"
    assert listing["targetPrice"] == "42.44"


def test_listings_availability_filter_uses_supplier_stock_and_unavailable_days(tmp_path):
    app = _app(tmp_path)
    database = app.config["EBAY_LISTING_DATABASE"]
    import time

    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT INTO products VALUES (43, 'POOS000043', 'Out of stock', 'https://www.amazon.fr/dp/POOS000043', 8, 0, 1000)"
        )
        conn.execute("INSERT INTO listings VALUES (1, 43, 222222222222, 3, 2)")
        conn.execute(
            """
            CREATE TABLE LastUnavailableTracking (
                productId INTEGER, max_created INTEGER
            )
            """
        )
        conn.execute(
            "INSERT INTO LastUnavailableTracking VALUES (43, ?)",
            (int(time.time()) - 172800,),
        )
        conn.execute(
            "CREATE TABLE trackings (productId INTEGER, available INTEGER, created INTEGER)"
        )
        conn.executemany(
            "INSERT INTO trackings VALUES (?, ?, ?)",
            (
                (42, 1, int(time.time()) - 259200),
                (43, 0, int(time.time()) - 172800),
            ),
        )
        conn.execute(
            """CREATE TABLE products_average_durations (
                id INTEGER, avg_avail INTEGER, avg_unavail INTEGER,
                idx_avail INTEGER, idx_unavail INTEGER
            )"""
        )
        conn.executemany(
            "INSERT INTO products_average_durations VALUES (?, ?, ?, ?, ?)",
            ((42, 12, 4, 2, 2), (43, 9, 6, 3, 4)),
        )
    upsert_discovered_listing(
        DiscoveredListingObservation(1, "EBAY_FR", "123456789012", "api", product_id=42),
        database=database,
    )
    upsert_discovered_listing(
        DiscoveredListingObservation(
            1,
            "EBAY_FR",
            "222222222222",
            "api",
            current_price="9.99",
            currency="EUR",
            product_id=43,
        ),
        database=database,
    )
    from projects.seller_workspace.services.ebay.listing_economics import save_shop_profit_settings

    save_shop_profit_settings(1, "10", "0.35", "2", database=database)
    client = app.test_client()
    headers = {"Authorization": "Bearer secret"}
    available = client.post(
        "/api/shops/listings",
        json={"shopId": 1, "availability": "available"},
        headers=headers,
    ).get_json()["listings"]
    assert {item["ebayId"] for item in available} == {"123456789012"}
    assert available[0]["supplierAvailable"] is True
    assert available[0]["availableDays"] >= 3
    assert available[0]["availableAverageDays"] == 12
    assert available[0]["availableConfidenceIndex"] == 4
    assert available[0]["availableConfidenceLevel"] == "low"
    assert available[0]["unavailableDays"] is None
    assert available[0]["unavailableAverageDays"] == 4
    assert available[0]["unavailableConfidenceIndex"] == 4
    assert available[0]["unavailableConfidenceLevel"] == "low"

    unavailable = client.post(
        "/api/shops/listings",
        json={"shopId": 1, "availability": "unavailable"},
        headers=headers,
    ).get_json()["listings"]
    assert {item["ebayId"] for item in unavailable} == {"222222222222"}
    assert unavailable[0]["supplierAvailable"] is False
    assert unavailable[0]["sourceCost"]["value"] == "8.0"
    assert unavailable[0]["availableDays"] is None
    assert unavailable[0]["availableAverageDays"] == 9
    assert unavailable[0]["autoStockPredicted"] is False

    from projects.seller_workspace.services.ebay.stock_strategy import save_marketplace_stock_settings

    with sqlite3.connect(database) as conn:
        conn.execute("INSERT INTO quantities VALUES (3, 'Auto')")
        conn.execute("UPDATE listings SET quantityId=3 WHERE productId=43")
    save_marketplace_stock_settings(1, "EBAY_FR", 5, 8, "Suiveur", database=database)
    below_threshold = client.post(
        "/api/shops/listings",
        json={"shopId": 1, "availability": "unavailable"},
        headers=headers,
    ).get_json()["listings"][0]
    assert below_threshold["unavailableConfidenceIndex"] == 7
    assert below_threshold["autoStockPredicted"] is False
    assert below_threshold["targetPrice"] == "9.99"

    save_marketplace_stock_settings(1, "EBAY_FR", 5, 6, "Suiveur", database=database)
    predicted = client.post(
        "/api/shops/listings",
        json={"shopId": 1, "availability": "unavailable"},
        headers=headers,
    ).get_json()["listings"][0]
    assert predicted["autoStockPredicted"] is True
    assert predicted["autoStockPrediction"] == {
        "minimumConfidence": 6,
        "shippingDelayBusinessDays": 5,
    }
    assert predicted["targetPrice"] != "9.99"
    assert predicted["targetPrice"] != predicted["currentPrice"]
    assert predicted["sourceCost"]["value"] == "8.0"
    assert predicted["profitEstimate"]["available"] is True
    assert unavailable[0]["unavailableDays"] >= 2
    assert unavailable[0]["unavailableAverageDays"] == 6
    assert unavailable[0]["unavailableConfidenceIndex"] == 7
    assert unavailable[0]["unavailableConfidenceLevel"] == "high"
    assert unavailable[0]["targetPrice"] == "9.99"
    assert unavailable[0]["profitEstimate"] == {
        "available": False,
        "reason": "supplier_unavailable",
    }

    with sqlite3.connect(database) as conn:
        conn.execute("INSERT INTO quantities VALUES (4, 'Toujours')")
        conn.execute("UPDATE listings SET quantityId=4 WHERE productId=43")
    always_available = client.post(
        "/api/shops/listings",
        json={"shopId": 1, "availability": "unavailable"},
        headers=headers,
    ).get_json()["listings"][0]
    assert always_available["stockMode"] == "Toujours"
    assert always_available["supplierAvailable"] is False
    assert always_available["autoStockPredicted"] is False
    assert always_available["targetPrice"] != "9.99"
    assert always_available["targetPrice"] != always_available["currentPrice"]
    assert always_available["sourceCost"]["value"] == "8.0"
    assert always_available["profitEstimate"]["available"] is True

    invalid = client.post(
        "/api/shops/listings",
        json={"shopId": 1, "availability": "maybe"},
        headers=headers,
    )
    assert invalid.status_code == 400


def test_us_supplier_currency_enables_profit_for_available_us_listing(tmp_path):
    app = _app(tmp_path)
    app.config["EBAY_EUR_REFERENCE_RATES"] = EurReferenceRates(
        published_on="2026-09-24",
        rates_per_eur={"EUR": Decimal("1"), "USD": Decimal("1.25")},
    )
    database = app.config["EBAY_LISTING_DATABASE"]
    with sqlite3.connect(database) as conn:
        conn.execute(
            "UPDATE products SET url='https://www.vevor.com/tool/p_123', price=100, quantity=1 WHERE id=42"
        )
    from projects.seller_workspace.services.ebay.listing_economics import save_shop_profit_settings
    from projects.seller_workspace.services.ebay.listing_pricing import apply_listing_markups

    save_shop_profit_settings(1, "10", "0.35", "2", database=database)
    upsert_discovered_listing(
        DiscoveredListingObservation(
            1,
            "EBAY_US",
            "123456789012",
            "api",
            current_price="150.00",
            currency="USD",
            product_id=42,
            available_quantity=1,
        ),
        database=database,
    )
    apply_listing_markups(
        1, ["123456789012"], price="150", database=database
    )

    listing = app.test_client().post(
        "/api/shops/listings",
        json={"shopId": 1},
        headers={"Authorization": "Bearer secret"},
    ).get_json()["listings"][0]

    assert listing["sourceCost"] == {
        "value": "100.0",
        "currency": "USD",
        "eurEquivalent": {
            "value": "80.00",
            "currency": "EUR",
            "rateDate": "2026-09-24",
        },
    }
    assert listing["priceEurEquivalent"]["value"] == "120.00"
    assert listing["currentPriceEurEquivalent"]["value"] == "120.00"
    assert listing["profitEstimate"]["available"] is True
    assert listing["profitEstimate"]["currency"] == "USD"
    assert listing["profitEstimate"]["eurEquivalent"]["currency"] == "EUR"


def test_listings_sort_is_numeric_and_applied_before_pagination(tmp_path):
    app = _app(tmp_path)
    database = app.config["EBAY_LISTING_DATABASE"]
    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT INTO products VALUES (43, 'P000043', 'Product 111', 'https://supplier.test/p/43', 111, 111, 1000)"
        )
        conn.execute(
            "INSERT INTO products VALUES (44, 'P000044', 'Product 2', 'https://supplier.test/p/44', 2, 2, 1000)"
        )
        conn.execute("INSERT INTO listings VALUES (1, 43, 111, 3, 2)")
        conn.execute("INSERT INTO listings VALUES (1, 44, 2, 3, 2)")
    for product_id, ebay_id, title, quantity, price in (
        (42, "50", "Product 50", 50, "50"),
        (43, "111", "Product 111", 111, "111"),
        (44, "2", "Product 2", 2, "2"),
    ):
        upsert_discovered_listing(
            DiscoveredListingObservation(
                1,
                "EBAY_FR",
                ebay_id,
                "api",
                title=title,
                product_id=product_id,
                available_quantity=quantity,
                current_price=price,
            ),
            database=database,
        )

    response = app.test_client().post(
        "/api/shops/listings",
        json={
            "shopId": 1,
            "sortBy": "stock",
            "sortDirection": "asc",
            "limit": 2,
            "offset": 0,
        },
        headers={"Authorization": "Bearer secret"},
    )

    assert response.status_code == 200
    payload = response.get_json()
    assert [listing["availableQuantity"] for listing in payload["listings"]] == [2, 50]
    assert payload["pagination"] == {"limit": 2, "offset": 0, "total": 3, "hasMore": True}
    assert payload["sort"] == {"by": "stock", "direction": "asc"}

    second_page = app.test_client().post(
        "/api/shops/listings",
        json={
            "shopId": 1,
            "sortBy": "stock",
            "sortDirection": "asc",
            "limit": 2,
            "offset": 2,
        },
        headers={"Authorization": "Bearer secret"},
    ).get_json()
    assert [listing["availableQuantity"] for listing in second_page["listings"]] == [111]

    all_rows = app.test_client().post(
        "/api/shops/listings",
        json={"shopId": 1, "allRows": True, "limit": 200, "offset": 99},
        headers={"Authorization": "Bearer secret"},
    ).get_json()
    assert len(all_rows["listings"]) == 3
    assert all_rows["pagination"] == {
        "limit": 3,
        "offset": 0,
        "total": 3,
        "hasMore": False,
    }


def test_listings_waiting_filter_hides_validation_required_from_stock_counts(tmp_path):
    app = _app(tmp_path)
    database = app.config["EBAY_LISTING_DATABASE"]
    with sqlite3.connect(database) as conn:
        conn.execute("INSERT INTO quantities VALUES (4, 'Validation req.')")
        conn.execute(
            "INSERT INTO products VALUES (44, 'PWAIT000044', 'Waiting review', 'https://supplier.test/p/44', 12.6, 1, 1000)"
        )
        conn.execute("INSERT INTO listings VALUES (1, 44, 333333333333, 3, 4)")
    upsert_discovered_listing(
        DiscoveredListingObservation(1, "EBAY_FR", "123456789012", "api", product_id=42),
        database=database,
    )
    upsert_discovered_listing(
        DiscoveredListingObservation(
            1, "EBAY_FR", "333333333333", "api", product_id=44, available_quantity=0
        ),
        database=database,
    )
    client = app.test_client()
    headers = {"Authorization": "Bearer secret"}

    waiting = client.post(
        "/api/shops/listings",
        json={"shopId": 1, "availability": "waiting"},
        headers=headers,
    ).get_json()["listings"]
    assert {item["ebayId"] for item in waiting} == {"333333333333"}
    assert waiting[0]["stockMode"] == "Validation req."
    assert waiting[0]["waitingValidation"] is True
    assert waiting[0]["availableQuantity"] == 0
    assert waiting[0]["supplierAvailable"] is True

    available = client.post(
        "/api/shops/listings",
        json={"shopId": 1, "availability": "available"},
        headers=headers,
    ).get_json()["listings"]
    assert {item["ebayId"] for item in available} == {"123456789012"}
    assert available[0]["waitingValidation"] is False
