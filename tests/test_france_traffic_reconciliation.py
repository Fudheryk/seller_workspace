import sqlite3
from datetime import datetime, timezone

from projects.seller_workspace.services.ebay.discovered_listings import (
    DiscoveredListingObservation,
    upsert_discovered_listing,
)
from projects.seller_workspace.services.ebay.performance_collection import (
    RECONCILIATION_ABSENT,
    RECONCILIATION_BOTH_ZERO,
    RECONCILIATION_DIFFERENT,
    RECONCILIATION_NEW,
    RECONCILIATION_SAME,
    archive_bounded_france_observations,
    classify_traffic_reconciliation,
    evaluate_france_traffic_validation,
    initialize_performance_collection,
    list_shop_day_performance,
    listing_month_performance,
)
from projects.seller_workspace.tests.sqlite_test_support import store_daily_metric


def _database(tmp_path):
    path = tmp_path / "reconciliation.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE shops (id INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO shops VALUES (1)")
    return path


def _listing(**overrides):
    values = dict(
        shop_id=1,
        marketplace_id="EBAY_FR",
        ebay_id="111",
        channel="api",
        title="Lampe",
        current_price="12.50",
        currency="EUR",
        category_id="15709",
        category_name="Lampes",
        image_url="https://example.invalid/a.jpg",
        raw={"aspects": {"Brand": "Acme"}},
    )
    values.update(overrides)
    return DiscoveredListingObservation(**values)


def _seed(database):
    upsert_discovered_listing(_listing(), observed_at=1, database=database)
    upsert_discovered_listing(
        _listing(ebay_id="222", marketplace_id="EBAY_DE", title="Tisch"),
        observed_at=1,
        database=database,
    )
    upsert_discovered_listing(
        _listing(ebay_id="333", marketplace_id="EBAY_US", title="Table"),
        observed_at=1,
        database=database,
    )
    initialize_performance_collection(database)
    with sqlite3.connect(database) as conn:
        for ebay_id, metric, value, quality, updated in [
                ("111", "impressions", "4", "observed", 100),
                ("111", "views", "0", "observed", 100),
                ("111", "total_impressions", None, "missing", 200),
                ("222", "impressions", "9", "observed", 100),
                ("222", "views", "3", "observed", 100),
                ("333", "impressions", "8", "observed", 100),
                ("333", "views", "1", "observed", 100),
            ]:
            store_daily_metric(
                conn, ebay_id, "2026-09-07", metric, value, quality,
                source="ebay_analytics", updated=updated,
            )
        conn.executemany(
            """INSERT INTO ebayListingTrafficDays
               (shopId, marketplaceId, day, timeZone, periodStart, periodEnd,
                reportStart, reportEnd, lastUpdated, status, updated)
               VALUES (1, ?, '2026-09-07', ?, '', '', ?, ?, ?, ?, ?)""",
            [
                (
                    "EBAY_FR", "Europe/Paris",
                    "2026-09-06T22:00:00.000Z", "2026-09-07T21:59:59.000Z",
                    "2026-10-11T10:08:35.375Z", "bounded", 200,
                ),
                (
                    "EBAY_DE", "Europe/Berlin",
                    "2026-09-06T22:00:00.000Z", "2026-09-07T21:59:59.000Z",
                    "2026-10-11T10:08:35.375Z", "validated", 200,
                ),
                (
                    "EBAY_US", "America/Los_Angeles",
                    "2026-09-07T07:00:00.000Z", "2026-09-08T06:59:59.000Z",
                    "2026-10-11T10:08:35.375Z", "validated", 200,
                ),
            ],
        )


def _snapshot(database):
    with sqlite3.connect(database) as conn:
        metrics = conn.execute(
            """SELECT ebayId, metric, value, quality, source, updated
               FROM ebayListingDailyMetricsVertical ORDER BY ebayId, metric"""
        ).fetchall()
        statuses = conn.execute(
            "SELECT marketplaceId, day, status FROM ebayListingTrafficDays ORDER BY marketplaceId"
        ).fetchall()
    return metrics, statuses


def test_archive_is_idempotent_and_keeps_observed_zeros(tmp_path):
    database = _database(tmp_path)
    _seed(database)
    before_metrics, before_statuses = _snapshot(database)
    first = archive_bounded_france_observations(1, archived_at=300, database=database)
    second = archive_bounded_france_observations(1, archived_at=400, database=database)
    after_metrics, after_statuses = _snapshot(database)
    assert first == {"candidates": 2, "inserted": 2, "alreadyArchived": 0}
    assert second == {"candidates": 2, "inserted": 0, "alreadyArchived": 2}
    assert after_metrics == before_metrics
    assert after_statuses == before_statuses
    with sqlite3.connect(database) as conn:
        rows = conn.execute(
            """SELECT marketplaceId, ebayId, metric, value, quality, source, observedAt, collectionId, archivedAt
               FROM ebayListingTrafficObservationArchive ORDER BY metric"""
        ).fetchall()
    assert rows == [
        ("EBAY_FR", "111", "impressions", "4", "observed", "ebay_analytics", 100, "", 300),
        ("EBAY_FR", "111", "views", "0", "observed", "ebay_analytics", 100, "", 300),
    ]


def test_missing_is_not_zero_and_an_absent_history_stays_visible(tmp_path):
    assert classify_traffic_reconciliation(
        {"quality": "observed", "value": "0"},
        {"quality": "missing", "value": None, "stored": True},
    ) == RECONCILIATION_ABSENT
    assert classify_traffic_reconciliation(
        {"quality": "observed", "value": "0"},
        {"quality": "observed", "value": "0", "stored": True},
    ) == RECONCILIATION_BOTH_ZERO
    assert classify_traffic_reconciliation(
        {"quality": "observed", "value": "4"},
        {"quality": "observed", "value": "4", "stored": True},
    ) == RECONCILIATION_SAME
    assert classify_traffic_reconciliation(
        {"quality": "observed", "value": "4"},
        {"quality": "observed", "value": "1", "stored": True},
    ) == RECONCILIATION_DIFFERENT
    assert classify_traffic_reconciliation(
        {"quality": "missing", "value": None},
        {"quality": "observed", "value": "2", "stored": True},
    ) == RECONCILIATION_NEW
    database = _database(tmp_path)
    _seed(database)
    moment = datetime(2026, 10, 12, 8, 0, tzinfo=timezone.utc)
    page = list_shop_day_performance(1, day="2026-09-07", database=database, now=moment)
    french = next(card for card in page["summary"] if card["marketplaceId"] == "EBAY_FR")
    assert french["statusLabel"] == "Divergence historique"
    assert french["mixedProvenance"] is True
    assert french["historicalDivergences"] == 2
    assert page["aggregate"]["impressions"] == "17"
    assert page["aggregate"]["views"] == "4"
    by_id = {row["ebayId"]: row for row in page["rows"]}
    assert by_id["111"]["impressions"]["label"] == "4"
    assert by_id["111"]["impressions"]["reconciliation"]["comparison"] == RECONCILIATION_ABSENT
    assert by_id["111"]["views"]["reconciliation"]["fresh"]["quality"] == "missing"
    assert by_id["222"]["impressions"]["label"] == "9"
    assert "reconciliation" not in by_id["222"]["impressions"]
    assert "reconciliation" not in by_id["333"]["impressions"]
    month = listing_month_performance(1, "111", "2026-09", today="2026-10-12", database=database)
    by_day = {row["day"]: row for row in month["rows"]}
    assert by_day["2026-09-07"]["statusLabel"] == "Divergence historique"
    assert by_day["2026-09-07"]["impressions"]["reconciliation"]["previous"]["value"] == "4"
    assert month["totals"]["impressions"] == "0"


def test_validation_refuses_a_positive_gap_and_leaves_statuses_unchanged(tmp_path):
    refused = evaluate_france_traffic_validation(
        marketplace_id="EBAY_FR",
        report_final=True,
        report_matches_day=True,
        http_status=200,
        comparisons=[{
            "marketplaceId": "EBAY_FR",
            "comparison": RECONCILIATION_ABSENT,
            "value": "4",
            "quality": "observed",
        }],
    )
    assert refused["allowed"] is False
    assert refused["label"] == "Divergence historique"
    foreign = evaluate_france_traffic_validation(
        marketplace_id="EBAY_FR",
        report_final=True,
        report_matches_day=True,
        comparisons=[{"marketplaceId": "EBAY_DE", "comparison": RECONCILIATION_SAME, "value": "9"}],
    )
    assert foreign["allowed"] is False
    assert any("EBAY_DE" in reason for reason in foreign["reasons"])
    confirmed = evaluate_france_traffic_validation(
        marketplace_id="EBAY_FR",
        report_final=True,
        report_matches_day=True,
        http_status=200,
        comparisons=[
            {"marketplaceId": "EBAY_FR", "comparison": RECONCILIATION_SAME, "value": "4"},
            {"marketplaceId": "EBAY_FR", "comparison": RECONCILIATION_BOTH_ZERO, "value": "0"},
        ],
    )
    assert confirmed["allowed"] is True
    assert confirmed["label"] == "Validé"
    database = _database(tmp_path)
    _seed(database)
    before = _snapshot(database)
    evaluate_france_traffic_validation(
        marketplace_id="EBAY_FR",
        report_final=True,
        report_matches_day=True,
        http_status=200,
        comparisons=[],
    )
    assert _snapshot(database) == before
