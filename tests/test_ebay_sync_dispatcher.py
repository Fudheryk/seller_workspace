from types import SimpleNamespace

import pytest

import projects.seller_workspace.scripts.maintenance.ebay_sync_dispatcher as dispatcher


@pytest.fixture(autouse=True)
def no_initial_scrapes(monkeypatch):
    monkeypatch.setattr(dispatcher, "claim_due_initial_scrapes", lambda now: ())
    monkeypatch.setattr(dispatcher, "finish_initial_scrapes", lambda *args, **kwargs: None)
    monkeypatch.setattr(dispatcher, "complete_retrying_initial_scrapes", lambda *args, **kwargs: None)
    monkeypatch.setattr(dispatcher, "refresh_retrying_initial_scrapes", lambda *args, **kwargs: None)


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
        lambda audit, observed_at: calls.append(("persist", observed_at)),
    )
    monkeypatch.setattr(
        dispatcher,
        "finish_shop_enrollment_discovery",
        lambda shop_id, **kwargs: calls.append((shop_id, kwargs)),
    )
    monkeypatch.setattr(
        dispatcher,
        "isolate_missing_listings_after_discovery",
        lambda shop_id: calls.append(("isolate", shop_id)) or 2,
    )
    monkeypatch.setattr(
        dispatcher,
        "scrape_selected_products",
        lambda *args: (_ for _ in ()).throw(AssertionError("scrape must not run")),
    )

    assert dispatcher.run_dispatch(now=1000) == 0
    assert calls[0] == ("persist", 1000)
    assert calls[1][0] == 11
    assert calls[1][1]["success"] is True
    assert calls[1][1]["listing_audit"]["remoteActiveCount"] == 3
    assert calls[2] == ("isolate", 11)
