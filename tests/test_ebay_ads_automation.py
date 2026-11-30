import json
import sqlite3
from datetime import date, datetime, timedelta, timezone

from projects.seller_workspace.services.ebay.ads_automation import (
    AdsAutomationSettings,
    get_ads_automation_settings,
    run_ads_automation,
    save_ads_automation_settings,
)
from projects.seller_workspace.services.ebay.discovered_listings import (
    initialize_discovered_listings_table,
)
from projects.seller_workspace.services.ebay.listing_daily_metrics import (
    upsert_daily_metric,
)
from projects.seller_workspace.services.ebay.listing_economics import (
    save_listing_advertising_rate,
    save_marketplace_profit_settings,
)
from projects.seller_workspace.services.ebay.performance_collection import (
    initialize_performance_collection,
)


def _database(tmp_path):
    database = tmp_path / "ads.db"
    with sqlite3.connect(database) as conn:
        conn.execute("CREATE TABLE shops (id INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO shops VALUES (1)")
        conn.execute(
            """CREATE TABLE products (
                   id INTEGER PRIMARY KEY, price TEXT, quantity INTEGER
               )"""
        )
        conn.executemany(
            "INSERT INTO products VALUES (?, '10', 5)", [(1,), (2,), (3,)]
        )
    initialize_discovered_listings_table(database)
    initialize_performance_collection(database)
    save_marketplace_profit_settings(
        1, "EBAY_DE", "10", "0.35", "2",
        margin_coefficient="0.5", margin_base="7",
        maximum_advertising_rate="4", database=database,
    )
    with sqlite3.connect(database) as conn:
        conn.executemany(
            """INSERT INTO ebayDiscoveredListings
                   (shopId, ebayId, marketplaceId, title, currency, currentPrice,
                    availableQuantity, remoteState, productId, linkStatus)
               VALUES (1, ?, 'EBAY_DE', ?, 'EUR', '30', 1, 'active', ?, 'linked')""",
            [("111", "Grow", 1), ("222", "Reduce", 2), ("333", "Manual", 3)],
        )
    save_listing_advertising_rate(1, "222", "3", source="ads_automation", database=database)
    save_listing_advertising_rate(1, "333", "3.5", source="listing_override", database=database)
    return database


def _metrics(database, ebay_id, *, impressions, views, units):
    end = date(2026, 11, 27)
    with sqlite3.connect(database) as conn:
        for offset in range(14):
            day = (end - timedelta(days=offset)).isoformat()
            for metric, value in (
                ("impressions", impressions if offset == 0 else 0),
                ("views", views if offset == 0 else 0),
                ("units_sold", units if offset == 0 else 0),
            ):
                upsert_daily_metric(
                    conn, 1, ebay_id, day, metric, value, "observed", "api", 1
                )


def test_settings_are_disabled_by_default_and_round_trip(tmp_path):
    database = _database(tmp_path)

    assert get_ads_automation_settings(1, "EBAY_DE", database=database).enabled is False
    saved = save_ads_automation_settings(
        1, "EBAY_DE", enabled=True, review_window_days=21,
        cooldown_days=14, step_rate="0.5", database=database,
    )

    assert get_ads_automation_settings(1, "EBAY_DE", database=database) == saved
    assert saved.to_dict() == {
        "enabled": True,
        "reviewWindowDays": 21,
        "cooldownDays": 14,
        "stepRate": "0.5",
    }


def test_automation_grows_converters_reduces_non_converters_and_skips_manual(tmp_path):
    database = _database(tmp_path)
    _metrics(database, "111", impressions=400, views=20, units=1)
    _metrics(database, "222", impressions=600, views=25, units=0)
    _metrics(database, "333", impressions=800, views=40, units=2)
    calls = []

    def apply_rate(shop_id, ebay_id, *, advertising_rate, automation, database):
        calls.append((shop_id, ebay_id, advertising_rate, automation))
        return {"ok": True}

    result = run_ads_automation(
        AdsAutomationSettings(1, "EBAY_DE", True, 14, 14),
        now=datetime(2026, 11, 28, 12, tzinfo=timezone.utc),
        database=database,
        apply_rate=apply_rate,
    )

    assert result == {"status": "completed", "evaluated": 2, "changed": 2, "errors": 0}
    assert calls == [(1, "111", "3.0", True), (1, "222", "2.0", True)]
    with sqlite3.connect(database) as conn:
        states = conn.execute(
            "SELECT ebayId, decision, reason FROM ebayAdsAutomationStates ORDER BY ebayId"
        ).fetchall()
        changes = conn.execute(
            "SELECT ebayId, previousRate, newRate FROM ebayAdsAutomationChanges ORDER BY ebayId"
        ).fetchall()
    assert states == [
        ("111", "increase", "proven_conversion_with_margin"),
        ("222", "decrease", "high_exposure_without_sale"),
    ]
    assert changes == [("111", "2.0", "3.0"), ("222", "3.0", "2.0")]


def test_automation_runs_only_once_for_a_completed_marketplace_day(tmp_path):
    database = _database(tmp_path)
    _metrics(database, "111", impressions=400, views=20, units=1)
    settings = AdsAutomationSettings(1, "EBAY_DE", True, 14, 14)
    now = datetime(2026, 11, 28, 12, tzinfo=timezone.utc)

    first = run_ads_automation(settings, now=now, database=database, apply_rate=lambda *a, **k: {})
    second = run_ads_automation(settings, now=now, database=database, apply_rate=lambda *a, **k: {})

    assert first["status"] == "completed"
    assert second == {"status": "already_completed", "evaluated": 0, "changed": 0, "errors": 0}
