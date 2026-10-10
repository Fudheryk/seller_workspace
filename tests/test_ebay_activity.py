import json
import sqlite3
import time

from projects.seller_workspace.services.ebay.activity import (
    activity_aspect_resolution_metrics,
    activity_nature_counts,
    activity_view_counts,
    get_activity_event,
    initialize_activity_schema,
    list_activity_events,
    record_activity_event,
    record_product_scrape_error,
)
from projects.seller_workspace.services.ebay.listing.aspect_resolution import ASPECT_RESOLUTION_SCHEMA
from projects.seller_workspace.services.ebay.listing.schema import DRAFT_REVIEW_SCHEMA, EBAY_PENDING_OFFER_SCHEMA


def _database(tmp_path):
    database = tmp_path / "activity.db"
    with sqlite3.connect(database) as conn:
        conn.execute("CREATE TABLE shops (id INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO shops VALUES (1)")
    return database


def test_activity_records_before_after_and_filters_by_category(tmp_path):
    database = _database(tmp_path)
    now = int(time.time())
    record_activity_event(
        1,
        "price",
        "price_updated",
        "Price updated",
        subject_id="SKU-1",
        source="automatic_sync",
        before={"price": "19.90"},
        after={"price": "21.90"},
        created_at=now,
        database=database,
    )

    events, total = list_activity_events(1, category="price", database=database)

    assert total == 1
    assert events[0].before == {"price": "19.90"}
    assert events[0].after == {"price": "21.90"}


def test_aspect_metrics_include_localized_category_name_per_marketplace(tmp_path):
    database = _database(tmp_path)
    now = int(time.time())
    with sqlite3.connect(database) as conn:
        conn.executescript(ASPECT_RESOLUTION_SCHEMA)
        conn.execute(
            """CREATE TABLE ebayTaxonomyCategories (
                marketplaceId TEXT, categoryId TEXT, categoryTreeVersion TEXT,
                name TEXT, confirmed INTEGER, cachedAt INTEGER
            )"""
        )
        conn.executemany(
            "INSERT INTO ebayTaxonomyCategories VALUES (?, '123', '1', ?, 1, ?)",
            [
                ("EBAY_FR", "Pompes", now),
                ("EBAY_DE", "Pumpen", now),
            ],
        )
        conn.executemany(
            """INSERT INTO ebayAspectResolutionEvents
                   (shopId, marketplaceId, categoryId, concept, outcome, created)
               VALUES (1, ?, '123', 'brand', 'resolved', ?)""",
            [("EBAY_FR", now), ("EBAY_DE", now)],
        )

    metrics = activity_aspect_resolution_metrics(
        1, days=1, database=database
    )

    assert [(row["marketplaceId"], row["categoryName"]) for row in metrics] == [
        ("EBAY_DE", "Pumpen"),
        ("EBAY_FR", "Pompes"),
    ]


def test_important_view_hides_technical_noise_and_summaries_bound_large_payloads(tmp_path):
    database = _database(tmp_path)
    now = int(time.time())
    record_activity_event(
        1, "listing", "aspect_resolved", "Aspect resolved",
        source="listing_compliance", after={"items": list(range(500))},
        created_at=now, database=database,
    )
    record_activity_event(
        1, "error", "sync_failed", "Synchronization failed",
        source="automatic_sync", outcome="error",
        details={"failedCount": 3, "updatedItemIds": [str(value) for value in range(500)]},
        created_at=now + 1, database=database,
    )

    events, total = list_activity_events(1, view="important", database=database)

    assert total == 1
    summary = events[0].to_summary_dict()
    assert summary["hasDetails"] is True
    assert "500 item(s)" in summary["summary"]
    assert "details" not in summary
    assert activity_view_counts(1, database=database) == {"important": 1, "all": 2}
    assert get_activity_event(1, events[0].event_id, database=database).details["failedCount"] == 3


def test_activity_projects_pending_offer_events_idempotently(tmp_path):
    database = _database(tmp_path)
    now = int(time.time())
    with sqlite3.connect(database) as conn:
        conn.executescript(DRAFT_REVIEW_SCHEMA + EBAY_PENDING_OFFER_SCHEMA)
        snapshot = json.dumps({"proposal": {"title": "Product"}})
        conn.execute(
            "INSERT INTO ebayListingDrafts (id,shopId,marketplaceId,sourceId,proposedSnapshotJson,currentSnapshotJson) VALUES (7,1,'EBAY_FR','SRC',?,?)",
            (snapshot, snapshot),
        )
        conn.execute(
            "INSERT INTO ebayPendingReviewOffers (listingDraftId,ebayAccountId,marketplaceId,sku,inventoryPayloadJson,offerPayloadJson,inventoryPayloadHash,offerPayloadHash) VALUES (7,1,'EBAY_FR','SKU','{}','{}','a','b')"
        )
        conn.execute(
            "INSERT INTO ebayPendingOfferEvents (listingDraftId,eventType,fromStatus,toStatus,detailsJson,created) VALUES (7,'OFFER_CREATED','INVENTORY_ITEM_CREATED','OFFER_CREATED','{}',?)",
            (now - 10,),
        )
        conn.execute(
            """
            INSERT INTO ebayDraftReviewEvents (
                listingDraftId, sequence, reviewer, decision, resultingStatus,
                proposedSnapshotJson, finalSnapshotJson, correctionsJson, comment, created
            ) VALUES (7,1,'seller@example.com','ACCEPT','VALIDATED_DRAFT',?,?,'[]','Approved',?)
            """,
            (snapshot, snapshot, now),
        )

    first, first_total = list_activity_events(1, database=database)
    second, second_total = list_activity_events(1, database=database)

    assert first_total == second_total == 2
    assert {event.title for event in first} == {"eBay offer created", "Listing draft accept"}
    offer_event = next(event for event in second if event.source == "pending_offer")
    assert offer_event.before == {"status": "INVENTORY_ITEM_CREATED"}


def test_partial_completed_sync_is_a_warning_not_a_failed_run(tmp_path):
    database = _database(tmp_path)
    now = int(time.time())
    with sqlite3.connect(database) as conn:
        conn.execute(
            """CREATE TABLE ebaySyncRuns (
                   id INTEGER PRIMARY KEY, shopId INTEGER, mode TEXT, status TEXT,
                   requestedCount INTEGER, updatedCount INTEGER, failedCount INTEGER,
                   errorSummary TEXT, startedAt INTEGER, finishedAt INTEGER
               )"""
        )
        conn.execute(
            "INSERT INTO ebaySyncRuns VALUES (7,1,'api','completed',4,3,1,NULL,?,?)",
            (now - 1, now),
        )

    events, total = list_activity_events(1, database=database)

    assert total == 1
    assert events[0].category == "sync"
    assert events[0].outcome == "warning"
    assert events[0].title == "eBay synchronization partially completed"


def test_manual_sync_batch_is_not_reported_as_automatic(tmp_path):
    database = _database(tmp_path)
    now = int(time.time())
    with sqlite3.connect(database) as conn:
        conn.execute(
            """CREATE TABLE ebaySyncRuns (
                   id INTEGER PRIMARY KEY, shopId INTEGER, mode TEXT, origin TEXT,
                   status TEXT, requestedCount INTEGER, updatedCount INTEGER,
                   failedCount INTEGER, errorSummary TEXT, startedAt INTEGER,
                   finishedAt INTEGER
               )"""
        )
        conn.execute(
            "INSERT INTO ebaySyncRuns VALUES (8,1,'api','manual_sync','completed',25,24,1,NULL,?,?)",
            (now - 1, now),
        )

    events, _total = list_activity_events(1, database=database)

    assert events[0].source == "manual_sync_batch"
    assert events[0].title == "Manual synchronization batch partially completed"


def test_activity_retains_one_year_and_prunes_older_events(tmp_path):
    database = _database(tmp_path)
    now = int(time.time())
    initialize_activity_schema(database)
    with sqlite3.connect(database) as conn:
        for source_key, created in (("kept", now - 364 * 86400), ("expired", now - 366 * 86400)):
            conn.execute(
                """INSERT INTO ebayActivityEvents
                       (shopId,category,action,title,source,sourceKey,created)
                   VALUES (1,'error','test_error','Test error','test',?,?)""",
                (source_key, created),
            )

    initialize_activity_schema(database)

    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT sourceKey FROM ebayActivityEvents ORDER BY sourceKey"
        ).fetchall() == [("kept",)]


def test_supplier_404_is_attached_to_the_shop_and_item(tmp_path):
    database = _database(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE products (id INTEGER PRIMARY KEY, title TEXT);
            CREATE TABLE listings (shopId INTEGER, productId INTEGER, ebayId TEXT);
            INSERT INTO products VALUES (42, 'VEVOR product');
            INSERT INTO listings VALUES (1, 42, '123456789012');
            """
        )

    count = record_product_scrape_error(
        42,
        provider="vevor",
        source_url="https://www.vevor.de/missing",
        result_code="HTTP_404",
        http_status=404,
        message="404 Client Error",
        run_id="run-1",
        attempt=1,
        observed_at=int(time.time()),
        database=database,
    )

    events, total = list_activity_events(1, category="error", database=database)
    assert count == total == 1
    assert events[0].action == "supplier_scrape_failed"
    assert events[0].details["httpStatus"] == 404
    assert events[0].details["ebayId"] == "123456789012"

    searched, searched_total = list_activity_events(1, search="vevor.de/missing", database=database)
    assert searched_total == 1
    assert searched[0].event_id == events[0].event_id
    http_events, http_total = list_activity_events(1, nature="http_error", database=database)
    assert http_total == 1
    assert http_events[0].details["resultCode"] == "HTTP_404"


def test_captcha_failures_are_measurable_and_filterable(tmp_path):
    database = _database(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE products (id INTEGER PRIMARY KEY, title TEXT);
            CREATE TABLE listings (shopId INTEGER, productId INTEGER, ebayId TEXT);
            INSERT INTO products VALUES (42, 'Amazon product');
            INSERT INTO listings VALUES (1, 42, '123456789012');
            """
        )

    record_product_scrape_error(
        42,
        provider="amazon",
        source_url="https://www.amazon.de/dp/TEST",
        result_code="AMAZON_CAPTCHA",
        http_status=200,
        message="CAPTCHA retry scheduled",
        run_id="captcha-run",
        attempt=1,
        observed_at=int(time.time()),
        captcha=True,
        database=database,
    )

    events, total = list_activity_events(1, nature="captcha", database=database)
    assert total == 1
    assert events[0].details["captcha"] is True
    assert activity_nature_counts(1, database=database)["captcha"] == 1


def test_unconfirmed_failures_are_measurable_and_filterable(tmp_path):
    database = _database(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE products (id INTEGER PRIMARY KEY, title TEXT);
            CREATE TABLE listings (shopId INTEGER, productId INTEGER, ebayId TEXT);
            INSERT INTO products VALUES (42, 'VEVOR product');
            INSERT INTO listings VALUES (1, 42, '123456789012');
            """
        )

    record_product_scrape_error(
        42,
        provider="vevor",
        source_url="https://www.vevor.de/ambiguous",
        result_code="VEVOR_UNCONFIRMED",
        http_status=200,
        message="Availability signals conflict",
        run_id="unconfirmed-run",
        attempt=1,
        observed_at=int(time.time()),
        database=database,
    )

    events, total = list_activity_events(1, nature="unconfirmed", database=database)
    assert total == 1
    assert events[0].details["resultCode"] == "VEVOR_UNCONFIRMED"
    counts = activity_nature_counts(1, database=database)
    assert counts["unconfirmed"] == 1
    assert counts["supplier_scrape"] == 1


def test_ended_listing_does_not_receive_supplier_scrape_errors(tmp_path):
    database = _database(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE products (id INTEGER PRIMARY KEY, title TEXT);
            CREATE TABLE listings (shopId INTEGER, productId INTEGER, ebayId TEXT);
            CREATE TABLE ebayDiscoveredListings (shopId INTEGER, ebayId TEXT, remoteState TEXT);
            INSERT INTO products VALUES (42, 'Ended product');
            INSERT INTO listings VALUES (1, 42, '123456789012');
            INSERT INTO ebayDiscoveredListings VALUES (1, '123456789012', 'ended');
            """
        )

    count = record_product_scrape_error(
        42,
        provider="vevor",
        source_url="https://www.vevor.de/ended",
        result_code="FETCH_FAILED",
        http_status=None,
        message="failure",
        run_id="ended-run",
        attempt=1,
        observed_at=int(time.time()),
        database=database,
    )

    assert count == 0
    assert list_activity_events(1, database=database)[1] == 0


def test_old_projected_event_cannot_bypass_one_year_retention(tmp_path):
    database = _database(tmp_path)

    record_activity_event(
        1,
        "error",
        "old_error",
        "Expired error",
        source="test",
        source_key="expired-projection",
        created_at=int(time.time()) - 366 * 86400,
        database=database,
    )

    events, total = list_activity_events(1, database=database)
    assert events == []
    assert total == 0
