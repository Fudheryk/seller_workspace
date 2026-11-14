from __future__ import annotations

import sqlite3

import pytest

from projects.seller_workspace.services.ebay.listing_daily_metrics import (
    INFERRED_ZERO_RULE_VERSION,
    SOURCE_CODES,
    daily_metric_cell,
    initialize_daily_metrics_schema,
    prune_daily_metrics,
    upsert_daily_metric,
)


def _connection():
    conn = sqlite3.connect(":memory:")
    conn.execute("PRAGMA foreign_keys=ON")
    initialize_daily_metrics_schema(conn)
    return conn


def test_absent_missing_observed_zero_and_per_metric_updated():
    conn = _connection()
    assert daily_metric_cell(conn, 1, "10", "2026-10-20", "views") is None
    upsert_daily_metric(conn, 1, "10", "2026-10-20", "views", None, "missing", "ebay_analytics", 10)
    assert daily_metric_cell(conn, 1, "10", "2026-10-20", "views") == (None, "missing", "ebay_analytics", 10)
    upsert_daily_metric(conn, 1, "10", "2026-10-20", "views", "0", "observed", "ebay_analytics", 11)
    upsert_daily_metric(conn, 1, "10", "2026-10-20", "sale_price", "19.90", "observed", "api", 12)
    assert daily_metric_cell(conn, 1, "10", "2026-10-20", "views") == ("0", "observed", "ebay_analytics", 11)
    assert daily_metric_cell(conn, 1, "10", "2026-10-20", "sale_price") == ("19.90", "observed", "api", 12)
    row = conn.execute(
        "SELECT typeof(viewsValue), typeof(salePriceValue), viewsState, salePriceState FROM ebayListingDailyMetrics"
    ).fetchone()
    assert row == ("integer", "real", 1, 1)


def test_inferred_zero_has_versioned_provenance_and_observed_replaces_it():
    conn = _connection()
    upsert_daily_metric(
        conn, 1, "10", "2026-10-20", "views", 0,
        "inferred_zero", "ebay_analytics", 10,
    )
    assert daily_metric_cell(conn, 1, "10", "2026-10-20", "views") == (
        "0", "inferred_zero", "ebay_analytics", 10,
    )
    assert conn.execute(
        "SELECT ruleVersion FROM ebayListingDailyMetricInferences"
    ).fetchone()[0] == INFERRED_ZERO_RULE_VERSION

    upsert_daily_metric(
        conn, 1, "10", "2026-10-20", "views", 3,
        "observed", "ebay_analytics", 11,
    )
    assert daily_metric_cell(conn, 1, "10", "2026-10-20", "views") == (
        "3", "observed", "ebay_analytics", 11,
    )
    assert conn.execute("SELECT COUNT(*) FROM ebayListingDailyMetricInferences").fetchone()[0] == 0
    assert not upsert_daily_metric(
        conn, 1, "10", "2026-10-20", "views", 0,
        "inferred_zero", "ebay_analytics", 12, protect_observed=True,
    )
    assert daily_metric_cell(conn, 1, "10", "2026-10-20", "views")[1] == "observed"


def test_source_mapping_idempotence_and_observed_protection():
    conn = _connection()
    for index, source in enumerate(SOURCE_CODES, 1):
        upsert_daily_metric(conn, 1, str(index), "2026-10-20", "impressions", index, "observed", source, index)
        assert daily_metric_cell(conn, 1, str(index), "2026-10-20", "impressions")[2] == source
    upsert_daily_metric(conn, 1, "1", "2026-10-20", "impressions", 99, "observed", "api", 99)
    upsert_daily_metric(
        conn, 1, "1", "2026-10-20", "impressions", None, "missing", "ebay_analytics", 100,
        protect_observed=True,
    )
    assert daily_metric_cell(conn, 1, "1", "2026-10-20", "impressions") == ("99", "observed", "api", 99)
    upsert_daily_metric(conn, 1, "1", "2026-10-20", "impressions", 99, "observed", "api", 99)
    assert conn.execute("SELECT COUNT(*) FROM ebayListingDailyMetrics").fetchone()[0] == len(SOURCE_CODES)


def test_invalid_integer_and_title_are_not_persistable():
    conn = _connection()
    with pytest.raises(ValueError, match="non-integer"):
        upsert_daily_metric(conn, 1, "1", "2026-10-20", "views", "1.5", "observed", "api", 1)
    with pytest.raises(ValueError, match="unsupported daily metric"):
        upsert_daily_metric(conn, 1, "1", "2026-10-20", "title", "Example", "observed", "api", 1)


def test_schema_initializer_is_idempotent():
    conn = _connection()
    initialize_daily_metrics_schema(conn)
    assert conn.execute("SELECT COUNT(*) FROM ebayListingDailyMetrics").fetchone()[0] == 0
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_schema_initializer_adds_source_metrics_to_an_existing_compact_table():
    conn = sqlite3.connect(":memory:")
    conn.execute(
        """CREATE TABLE ebayListingDailyMetrics (
               shopId INTEGER NOT NULL, ebayId TEXT NOT NULL, day TEXT NOT NULL,
               viewsValue INTEGER, viewsState INTEGER, viewsSource INTEGER, viewsUpdated INTEGER,
               PRIMARY KEY (shopId, ebayId, day))"""
    )
    conn.execute(
        "INSERT INTO ebayListingDailyMetrics VALUES (1, '10', '2026-10-20', 3, 1, 1, 5)"
    )
    initialize_daily_metrics_schema(conn)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(ebayListingDailyMetrics)")}
    assert {"viewsSearchValue", "viewsStoreValue", "impressionsSearchValue"} <= columns
    assert daily_metric_cell(conn, 1, "10", "2026-10-20", "views") == (
        "3", "observed", "ebay_analytics", 5,
    )


def test_retention_is_strictly_older_than_180_days():
    conn = _connection()
    upsert_daily_metric(
        conn, 1, "2026-04-24", "2026-04-24", "views", 0,
        "inferred_zero", "ebay_analytics", 1,
    )
    for day in ("2026-04-25", "2026-10-22"):
        upsert_daily_metric(conn, 1, day, day, "views", 1, "observed", "api", 1)
    assert prune_daily_metrics(conn, today="2026-10-22") == 2
    assert [row[0] for row in conn.execute("SELECT day FROM ebayListingDailyMetrics ORDER BY day")] == [
        "2026-04-25", "2026-10-22",
    ]
    assert conn.execute("SELECT COUNT(*) FROM ebayListingDailyMetricInferences").fetchone()[0] == 0
