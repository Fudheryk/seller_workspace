import signal
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import projects.seller_workspace.scripts.maintenance.ebay_sync_dispatcher as dispatcher
import projects.seller_workspace.services.ebay.performance_collection as performance_collection

_REAL_DAILY_RETRY = performance_collection.run_due_daily_traffic_retry
_REAL_HISTORICAL_RETRY = performance_collection.run_due_performance_retry


@pytest.fixture(autouse=True)
def no_live_analytics(monkeypatch):
    monkeypatch.setattr(performance_collection, "run_due_daily_traffic_retry", lambda now: None)
    monkeypatch.setattr(performance_collection, "run_due_performance_retry", lambda now: None)
    monkeypatch.setattr(performance_collection, "run_due_ad_report", lambda now: None)
    monkeypatch.setattr(performance_collection, "enabled_performance_shop_ids", lambda: [1])
    monkeypatch.setattr(
        performance_collection,
        "watch_missed_daily_traffic",
        lambda _moment, shop_id: {"opened": [], "closed": []},
    )


@pytest.fixture(autouse=True)
def no_initial_scrapes(monkeypatch):
    monkeypatch.setattr(dispatcher, "claim_due_initial_scrapes", lambda now: ())
    monkeypatch.setattr(dispatcher, "finish_initial_scrapes", lambda *args, **kwargs: None)
    monkeypatch.setattr(dispatcher, "complete_retrying_initial_scrapes", lambda *args, **kwargs: None)
    monkeypatch.setattr(dispatcher, "refresh_retrying_initial_scrapes", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        dispatcher,
        "configure_marketplace_item_location_from_shared_template",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        dispatcher,
        "auto_bind_existing_shop_marketplace_resources",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        dispatcher,
        "provision_shop_marketplace_from_shared_template",
        lambda *args, **kwargs: None,
    )


def test_dispatcher_does_nothing_when_no_work_is_due(monkeypatch):
    monkeypatch.setattr(dispatcher, "fetch_due_scrape_retries", lambda now: [])
    monkeypatch.setattr(dispatcher, "get_due_active_listing_product_ids", lambda now: [])
    monkeypatch.setattr(dispatcher, "claim_due_shop_ids", lambda now: [])
    monkeypatch.setattr(dispatcher, "claim_due_shop_enrollment_discoveries", lambda now: [])
    monkeypatch.setattr(
        dispatcher,
        "scrape_selected_products",
        lambda *args: (_ for _ in ()).throw(AssertionError("scrape must not run")),
    )

    assert dispatcher.run_dispatch(now=1000) == 0


def test_due_shop_is_scraped_then_published_and_rescheduled(monkeypatch):
    calls = []
    monkeypatch.setattr(dispatcher, "fetch_due_scrape_retries", lambda now: [])
    monkeypatch.setattr(dispatcher, "get_due_active_listing_product_ids", lambda now: [42])
    monkeypatch.setattr(dispatcher, "claim_due_shop_ids", lambda now: [11])
    monkeypatch.setattr(dispatcher, "claim_due_shop_enrollment_discoveries", lambda now: [])
    monkeypatch.setattr(
        dispatcher,
        "audit_shop_seller_listings",
        lambda shop_id: calls.append(("audit", shop_id)) or SimpleNamespace(),
    )
    monkeypatch.setattr(
        dispatcher,
        "persist_seller_listing_audit",
        lambda audit, observed_at: calls.append(("persist-audit", observed_at)),
    )
    monkeypatch.setattr(
        dispatcher,
        "scrape_selected_products",
        lambda shop_ids, retries, product_ids: calls.append(("scrape", shop_ids, retries, product_ids))
        or SimpleNamespace(retry_success_product_ids=()),
    )
    monkeypatch.setattr(dispatcher, "get_shop_update_rows", lambda shop_id: [("Revise", "123", 2, 9.99)])
    monkeypatch.setattr(
        dispatcher,
        "update_changed_shop_listings",
        lambda shop_id, rows: calls.append(("publish", shop_id, rows))
        or SimpleNamespace(updated_count=1, calls=1, warnings=[]),
    )
    monkeypatch.setattr(
        dispatcher,
        "finish_automatic_sync",
        lambda shop_id, **kwargs: calls.append(("finish", shop_id, kwargs)),
    )

    assert dispatcher.run_dispatch(now=1000) == 0
    assert calls[0] == ("scrape", [], {}, [42])
    assert calls[1] == ("audit", 11)
    assert calls[2] == ("persist-audit", 1000)
    assert calls[3][0:2] == ("publish", 11)
    assert calls[4] == ("finish", 11, {"success": True, "now": 1000})


def test_successful_captcha_retry_only_publishes_affected_rows(monkeypatch):
    retry = SimpleNamespace(product_id=42, attempt_index=2, provider="vevor")
    calls = []
    monkeypatch.setattr(dispatcher, "fetch_due_scrape_retries", lambda now: [retry])
    monkeypatch.setattr(dispatcher, "get_due_active_listing_product_ids", lambda now: [])
    monkeypatch.setattr(dispatcher, "claim_due_shop_ids", lambda now: [])
    monkeypatch.setattr(dispatcher, "claim_due_shop_enrollment_discoveries", lambda now: [])
    monkeypatch.setattr(
        dispatcher,
        "scrape_selected_products",
        lambda shop_ids, retries, product_ids: SimpleNamespace(retry_success_product_ids=(42,)),
    )
    monkeypatch.setattr(dispatcher, "get_enabled_shop_ids_for_products", lambda ids, now: [11])
    monkeypatch.setattr(
        dispatcher,
        "get_shop_update_rows_for_products",
        lambda shop_id, ids: calls.append(("rows", shop_id, ids)) or [("Revise", "123", 2, 9.99)],
    )
    monkeypatch.setattr(
        dispatcher,
        "update_changed_shop_listings",
        lambda shop_id, rows: calls.append(("publish", shop_id))
        or SimpleNamespace(updated_count=1, calls=1, warnings=[]),
    )

    assert dispatcher.run_dispatch(now=1000) == 0
    assert calls == [("rows", 11, [42]), ("publish", 11)]


def test_amazon_captcha_retry_is_never_sent_to_server_scraper(monkeypatch):
    amazon_retry = SimpleNamespace(product_id=42, attempt_index=2, provider="amazon")
    monkeypatch.setattr(dispatcher, "fetch_due_scrape_retries", lambda now: [amazon_retry])
    monkeypatch.setattr(dispatcher, "get_due_active_listing_product_ids", lambda now: [])
    monkeypatch.setattr(dispatcher, "claim_due_shop_ids", lambda now: [])
    monkeypatch.setattr(dispatcher, "claim_due_shop_enrollment_discoveries", lambda now: [])
    monkeypatch.setattr(
        dispatcher,
        "scrape_selected_products",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("Amazon must be monitored by the extension")
        ),
    )

    assert dispatcher.run_dispatch(now=1000) == 0


def test_stale_listed_products_are_scraped_without_ebay_enrollment(monkeypatch):
    calls = []
    monkeypatch.setattr(dispatcher, "fetch_due_scrape_retries", lambda now: [])
    monkeypatch.setattr(dispatcher, "get_due_active_listing_product_ids", lambda now: [42, 43])
    monkeypatch.setattr(dispatcher, "claim_due_shop_ids", lambda now: [])
    monkeypatch.setattr(dispatcher, "claim_due_shop_enrollment_discoveries", lambda now: [])
    monkeypatch.setattr(
        dispatcher,
        "scrape_selected_products",
        lambda shop_ids, retries, product_ids: calls.append((shop_ids, retries, product_ids))
        or SimpleNamespace(retry_success_product_ids=()),
    )

    assert dispatcher.run_dispatch(now=1000) == 0
    assert calls == [([], {}, [42, 43])]


def test_publish_prints_skipped_listing_warnings(monkeypatch, capsys):
    monkeypatch.setattr(
        dispatcher,
        "get_shop_update_rows",
        lambda shop_id: [("Revise", "1", 1, 10)],
    )
    monkeypatch.setattr(
        dispatcher,
        "update_changed_shop_listings",
        lambda shop_id, rows: SimpleNamespace(
            warnings=["Skipped listing 999"], calls=0, updated_count=0
        ),
    )

    dispatcher._publish(11)

    assert "warning: Skipped listing 999" in capsys.readouterr().out


def test_new_association_requests_one_targeted_scrape(monkeypatch):
    request = SimpleNamespace(shop_id=1, product_id=77)
    calls = []
    monkeypatch.setattr(dispatcher, "fetch_due_scrape_retries", lambda now: [])
    monkeypatch.setattr(dispatcher, "get_due_active_listing_product_ids", lambda now: [])
    monkeypatch.setattr(dispatcher, "claim_due_initial_scrapes", lambda now: (request,))
    monkeypatch.setattr(dispatcher, "claim_due_shop_ids", lambda now: [])
    monkeypatch.setattr(dispatcher, "claim_due_shop_enrollment_discoveries", lambda now: [])
    monkeypatch.setattr(
        dispatcher,
        "scrape_selected_products",
        lambda shop_ids, retries, product_ids: SimpleNamespace(
            processed_product_ids=(77,), captcha_product_ids=(), retry_success_product_ids=()
        ),
    )
    monkeypatch.setattr(
        dispatcher,
        "finish_initial_scrapes",
        lambda requests, **kwargs: calls.append((requests, kwargs)),
    )

    assert dispatcher.run_dispatch(now=1000) == 0
    assert calls == [
        ((request,), {"processed_product_ids": (77,), "captcha_product_ids": (), "now": 1000})
    ]


def test_oauth_enrollment_discovery_runs_without_scraping_or_api_updates(monkeypatch):
    calls = []
    monkeypatch.setattr(dispatcher, "fetch_due_scrape_retries", lambda now: [])
    monkeypatch.setattr(dispatcher, "get_due_active_listing_product_ids", lambda now: [])
    monkeypatch.setattr(dispatcher, "claim_due_shop_ids", lambda now: [])
    monkeypatch.setattr(
        dispatcher, "claim_due_shop_enrollment_discoveries", lambda now: [11]
    )
    monkeypatch.setattr(
        dispatcher,
        "discover_shop_seller_marketplaces",
        lambda shop_id, refresh: (SimpleNamespace(to_dict=lambda: {"marketplaceId": "EBAY_GB"}),),
    )
    monkeypatch.setattr(
        dispatcher,
        "audit_shop_seller_listings",
        lambda shop_id: SimpleNamespace(
            to_dict=lambda: {"remoteActiveCount": 3, "counts": {"known": 1, "new": 2}}
        ),
    )
    monkeypatch.setattr(
        dispatcher,
        "persist_seller_listing_audit",
        lambda audit, observed_at, purge_ended: calls.append(
            ("persist", observed_at, purge_ended)
        ),
    )
    monkeypatch.setattr(
        dispatcher,
        "finish_shop_enrollment_discovery",
        lambda shop_id, **kwargs: calls.append((shop_id, kwargs)),
    )
    monkeypatch.setattr(
        dispatcher,
        "scrape_selected_products",
        lambda *args: (_ for _ in ()).throw(AssertionError("scrape must not run")),
    )

    assert dispatcher.run_dispatch(now=1000) == 0
    assert calls[0] == ("persist", 1000, False)
    assert calls[1][0] == 11
    assert calls[1][1]["success"] is True
    assert calls[1][1]["listing_audit"]["remoteActiveCount"] == 3
    assert len(calls) == 2


def test_daily_france_retry_is_considered_before_closed_historical_backfill(monkeypatch, capsys):
    order = []

    def daily(now):
        order.append("daily")
        return {
            "status": "deferred",
            "marketplaceId": "EBAY_FR",
            "day": "2026-10-11",
            "calls": 0,
            "reason": "quota reserve",
        }

    def historical(now):
        order.append(("historical", now))
        return {
            "status": "deferred",
            "shopId": 1,
            "day": "2026-09-10",
            "reason": "traffic backfill is not authorized for this marketplace",
            "nextRetryAt": now,
        }

    def advertising(now):
        order.append("advertising")
        return None

    monkeypatch.setattr(performance_collection, "run_due_daily_traffic_retry", daily)
    monkeypatch.setattr(performance_collection, "run_due_performance_retry", historical)
    monkeypatch.setattr(performance_collection, "run_due_ad_report", advertising)
    monkeypatch.setattr(dispatcher, "fetch_due_scrape_retries", lambda now: [])
    monkeypatch.setattr(dispatcher, "get_due_active_listing_product_ids", lambda now: [])
    monkeypatch.setattr(dispatcher, "claim_due_shop_ids", lambda now: [])
    monkeypatch.setattr(dispatcher, "claim_due_shop_enrollment_discoveries", lambda now: [])

    assert dispatcher.run_dispatch(now=1000) == 0
    assert order == ["daily", ("historical", 1000), "advertising"]
    output = capsys.readouterr().out
    assert "EBAY_FR" in output
    assert "2026-10-11" in output
    assert "traffic backfill is not authorized for this marketplace" in output
    assert "2026-09-10" in output


def test_expiration_releases_the_claimed_shop_and_stops(monkeypatch, capsys):
    released = []
    monkeypatch.setattr(dispatcher, "fetch_due_scrape_retries", lambda now: [])
    monkeypatch.setattr(dispatcher, "get_due_active_listing_product_ids", lambda now: [42])
    monkeypatch.setattr(dispatcher, "claim_due_shop_ids", lambda now: [11])
    monkeypatch.setattr(dispatcher, "claim_due_shop_enrollment_discoveries", lambda now: [])
    monkeypatch.setattr(
        dispatcher,
        "finish_automatic_sync",
        lambda shop_id, **kwargs: released.append((shop_id, kwargs)),
    )

    def hang_then_expire(*_args, **_kwargs):
        dispatcher._on_dispatcher_term(signal.SIGTERM, None)

    monkeypatch.setattr(dispatcher, "scrape_selected_products", hang_then_expire)

    with pytest.raises(SystemExit) as caught:
        dispatcher.run_dispatch(now=1000)

    assert caught.value.code == 124
    assert released == [(11, {"success": False, "error": "dispatcher expired", "now": 1000})]
    assert "Dispatcher expired: signal" in capsys.readouterr().out
    assert dispatcher._active_work is None


def test_wall_clock_timeout_stops_the_child_process():
    completed = subprocess.run(
        [
            "timeout",
            "--signal=TERM",
            "--kill-after=1s",
            "1s",
            sys.executable,
            "-c",
            "import time; time.sleep(30)",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 124


def test_dispatcher_cron_is_bounded_and_the_daily_collector_is_unchanged():
    lines = (
        Path(__file__).resolve().parents[1] / "ops" / "root_crontab.txt"
    ).read_text(encoding="utf-8").splitlines()
    collector = next(line for line in lines if "collect_listing_performance.py" in line)
    dispatcher_line = next(line for line in lines if "ebay_sync_dispatcher.py" in line)
    assert collector.startswith("20 6 * * * ")
    assert "timeout" not in collector
    assert dispatcher_line.startswith("*/5 * * * * ")
    assert "/usr/bin/timeout --signal=TERM --kill-after=20s 4m " in dispatcher_line
    assert "python -u " in dispatcher_line
    assert "project-ebay-sync-dispatcher.lock" in dispatcher_line


def test_daily_collector_starts_outside_the_repository(tmp_path):
    """The cron has no ``cd`` and must bootstrap its own import path."""

    script = (
        Path(__file__).resolve().parents[1]
        / "scripts"
        / "maintenance"
        / "collect_listing_performance.py"
    )
    completed = subprocess.run(
        [sys.executable, str(script), "--help"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    assert "Collect listing impressions" in completed.stdout


def test_closed_marketplaces_keep_historical_retries_pending(tmp_path, monkeypatch):
    import sqlite3

    from projects.seller_workspace.services.ebay.performance_collection import (
        initialize_performance_collection,
    )

    database = tmp_path / "retries.db"
    initialize_performance_collection(database)
    noon = int(time.mktime((2026, 10, 11, 12, 0, 0, 0, 0, -1)))
    with sqlite3.connect(database) as conn:
        for offset, market in enumerate(("EBAY_FR", "EBAY_DE", "EBAY_US", "EBAY_GB")):
            conn.execute(
                """
                INSERT INTO ebayListingPerformanceRetries
                    (shopId, day, marketplaceId, attemptIndex, nextRetryAt, status, updated)
                VALUES (1, ?, ?, 0, ?, 'pending', ?)
                """,
                (f"2026-09-{10 + offset:02d}", market, noon - 10, noon),
            )
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.ebay_api_quota.read_traffic_quota",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("traffic quota must not be read")),
    )

    result = _REAL_HISTORICAL_RETRY(now=noon, database=database)
    assert result["status"] == "deferred"
    assert result["reason"] == "traffic backfill is not authorized for this marketplace"
    assert _REAL_DAILY_RETRY(now=noon, database=database) is None
    with sqlite3.connect(database) as conn:
        pending = conn.execute(
            "SELECT marketplaceId, status FROM ebayListingPerformanceRetries ORDER BY day"
        ).fetchall()
    assert pending == [
        ("EBAY_FR", "pending"),
        ("EBAY_DE", "pending"),
        ("EBAY_US", "pending"),
        ("EBAY_GB", "pending"),
    ]
