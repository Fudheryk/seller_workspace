from queue import Queue
from unittest.mock import Mock, patch

import requests

import projects.seller_workspace.product.scraping as PS
import projects.seller_workspace.product.worker as PW


def _mock_response(html: str, status: int = 200):
    response = Mock()
    response.status_code = status
    response.text = html
    return response


def test_http_404_is_preserved_in_supplier_diagnostics():
    response = _mock_response("not found", 404)
    response.raise_for_status.side_effect = requests.HTTPError(
        "404 Client Error",
        response=response,
    )

    with patch.object(PS.http_session, "get", return_value=response) as fetch:
        result = PS.scrape_product_info(
            "https://www.vevor.fr/missing-product",
            online=1,
            unavailableDays=0,
            include_diagnostics=True,
        )

    observation = result["_crawl_observations"][0]
    assert observation["result_code"] == "HTTP_404"
    assert observation["http_status"] == 404
    assert observation["error"] == "404 Client Error"
    assert fetch.call_count == 10


def test_amazon_captcha_is_verified_and_does_not_overwrite_product():
    html = """
    <html><body>
      <form action="/errors/validateCaptcha">
        <button>Continue shopping</button>
      </form>
    </body></html>
    """
    response = _mock_response(html)

    with patch.object(PS.AM, "fetch_with_retry", return_value=response):
        result = PS.scrape_product_info(
            "https://www.amazon.co.uk/dp/B01N5M0HTL",
            online=1,
            unavailableDays=0,
            include_diagnostics=True,
        )

    assert result["error"] == "AMAZON_UNCONFIRMED"
    assert result["skip_update"] is True
    assert result["title"] == "AMAZON_CAPTCHA"
    assert result["price"] == 0
    assert result["quantity"] == 0
    assert result["online"] == 1
    assert len(result["_crawl_observations"]) == 2
    assert result["_crawl_observations"][0]["_source_html"] == html
    assert result["_crawl_observations"][1]["_source_html"] == html
    assert result["_crawl_confidence"] == "none"


def test_amazon_soft_404_is_confirmed_unavailable_without_captcha_retry_state():
    html = """
    <html><body>
      <h1>Looking for something?</h1>
      <p>The Web address you entered is not a functioning page on our site.</p>
      <a href="/ref=cs_404_link">Amazon home page</a>
      <script>validateCaptcha</script>
    </body></html>
    """
    response = _mock_response(html)

    with (
        patch.object(PS.AM, "fetch_with_retry", return_value=response) as fetch,
        patch.object(PS.AM, "get_http_session"),
    ):
        result = PS.scrape_product_info(
            "https://www.amazon.co.uk/dp/B0FCFZDY9Y",
            online=1,
            unavailableDays=0,
            include_diagnostics=True,
        )

    assert result["title"] == "AMAZON_NOT_FOUND"
    assert result["price"] == 0
    assert result["quantity"] == 0
    assert result["online"] == 0
    assert "error" not in result
    assert "skip_update" not in result
    assert result["_crawl_confidence"] == "high"
    assert result["_crawl_decision_reason"] == "two_valid_out_of_stock_observations"
    assert all(observation["captcha"] is False for observation in result["_crawl_observations"])
    assert fetch.call_count == 2


def test_worker_archives_unconfirmed_amazon_sources(monkeypatch):
    captured = []
    monkeypatch.setattr(
        PW,
        "archive_amazon_unconfirmed",
        lambda **kwargs: captured.append(kwargs) or "capture-path",
    )
    product_info = {
        "error": "AMAZON_UNCONFIRMED",
        "_crawl_decision_reason": "technical_responses_only",
        "_crawl_observations": [{"_source_html": "<html>one</html>"}],
    }

    PW._archive_unconfirmed_source(42, "https://www.amazon.co.uk/dp/TEST", product_info)

    assert captured == [
        {
            "product_id": 42,
            "url": "https://www.amazon.co.uk/dp/TEST",
            "observations": product_info["_crawl_observations"],
            "decision_reason": "technical_responses_only",
        }
    ]


def test_amazon_captcha_does_not_prevent_retry_on_next_check():
    captcha_html = """
    <html><body>
      <form action="/errors/validateCaptcha">
        <button>Continue shopping</button>
      </form>
    </body></html>
    """
    in_stock_html = """
    <html><head><title>Product</title></head><body>
      <div id="availability">In stock</div>
      <input id="add-to-cart-button" value="Add to basket">
      <div id="corePriceDisplay_desktop_feature_div"><span class="a-offscreen">£49.99</span></div>
    </body></html>
    """
    fetch = Mock(
        side_effect=[
            _mock_response(captcha_html),
            _mock_response(captcha_html),
            _mock_response(in_stock_html),
        ]
    )

    with (
        patch.object(PS.AM, "fetch_with_retry", fetch),
        patch.object(PS.AM, "get_http_session"),
    ):
        first_check = PS.scrape_product_info(
            "https://www.amazon.co.uk/dp/B01N5M0HTL",
            online=1,
            unavailableDays=0,
            include_diagnostics=True,
        )
        next_check = PS.scrape_product_info(
            "https://www.amazon.co.uk/dp/B01N5M0HTL",
            online=1,
            unavailableDays=0,
            include_diagnostics=True,
        )

    assert first_check["skip_update"] is True
    assert first_check["error"] == "AMAZON_UNCONFIRMED"
    assert next_check["quantity"] == 1
    assert next_check["price"] == 49.99
    assert "skip_update" not in next_check
    assert next_check["_crawl_decision_reason"] == "positive_stock_signal"
    assert fetch.call_count == 3


def test_amazon_negative_then_in_stock_verification_uses_verification():
    out_html = """
    <html><head><title>Product Red</title></head><body>
      <div id="availability">Currently unavailable.</div>
    </body></html>
    """
    in_html = """
    <html><head><title>Product</title></head><body>
      <div id="availability">In stock</div>
      <input id="add-to-cart-button" value="Add to basket">
      <div id="corePriceDisplay_desktop_feature_div"><span class="a-offscreen">£129.99</span></div>
    </body></html>
    """

    with (
        patch.object(PS.AM, "fetch_with_retry", side_effect=[_mock_response(out_html), _mock_response(in_html)]),
        patch.object(PS.AM, "get_http_session"),
    ):
        result = PS.scrape_product_info(
            "https://www.amazon.co.uk/dp/B0DJCY417K",
            online=1,
            unavailableDays=0,
            include_diagnostics=True,
        )

    assert result["quantity"] == 1
    assert result["price"] == 129.99
    assert result["_crawl_accepted_attempt"] == 2
    assert result["_crawl_decision_reason"] == "verification_in_stock"


def test_amazon_out_of_stock_requires_two_valid_observations():
    first = {"price": 0, "quantity": 0, "online": 1, "title": "Product"}
    technical = {"price": 0, "quantity": 0, "online": 1, "title": "AMAZON_CAPTCHA"}
    confirmed, attempt, confidence, reason = PS._resolve_amazon_observations(first, {}, dict(first), {})
    assert confirmed["quantity"] == 0
    assert (attempt, confidence, reason) == (2, "high", "two_valid_out_of_stock_observations")

    unconfirmed, attempt, confidence, reason = PS._resolve_amazon_observations(first, {}, technical, {})
    assert unconfirmed["skip_update"] is True
    assert attempt is None
    assert (confidence, reason) == ("low", "single_out_of_stock_observation")


def test_amazon_weak_positive_requires_confirmation_and_conflicts_are_skipped():
    weak_in = {"price": 10, "quantity": 1, "online": 1, "title": "Product"}
    out = {"price": 0, "quantity": 0, "online": 1, "title": "Product"}

    confirmed, attempt, confidence, reason = PS._resolve_amazon_observations(weak_in, {}, dict(weak_in), {})
    assert confirmed["quantity"] == 1
    assert (attempt, confidence, reason) == (2, "medium", "two_weak_in_stock_observations")

    conflict, attempt, confidence, reason = PS._resolve_amazon_observations(weak_in, {}, out, {})
    assert conflict["skip_update"] is True
    assert attempt is None
    assert (confidence, reason) == ("none", "conflicting_stock_observations")


def test_aliexpress_auth_failure_requests_skip_update():
    url = "https://w3line.pro:2590/productId/123/skuId/456/currency/GBP/shipTo/UK"

    with patch.dict(
        PS.PROVIDERS,
        {"w3line.pro": Mock(return_value=(0.0, 0, 0, PS.AE.LABEL_AUTH_FAILED))},
    ):
        result = PS.scrape_product_info(url, online=1, unavailableDays=0)

    assert result["skip_update"] is True
    assert result["error"] == PS.AE.LABEL_AUTH_FAILED
    assert result["price"] == 0.0
    assert result["quantity"] == 0


def test_worker_does_not_queue_sql_updates_when_skip_update():
    product_queue = Queue()
    insert_tracking_queue = Queue()
    update_tracking_queue = Queue()
    update_product_queue = Queue()

    product_queue.put(
        (
            123,
            "https://w3line.pro:2590/productId/123/skuId/456/currency/GBP/shipTo/UK",
            1,
            0,
            0,
        )
    )
    product_queue.put(None)

    with (
        patch.object(PW.LLW, "wait_for_unlock", return_value=None),
        patch.object(
            PW,
            "scrape_product_info",
            return_value={
                "price": 0.0,
                "quantity": 0,
                "title": PS.AE.LABEL_AUTH_FAILED,
                "online": 0,
                "error": PS.AE.LABEL_AUTH_FAILED,
                "skip_update": True,
            },
        ),
    ):
        PW.worker(
            product_queue,
            {},
            insert_tracking_queue,
            update_tracking_queue,
            update_product_queue,
            lock_level=1,
        )

    assert insert_tracking_queue.empty()
    assert update_tracking_queue.empty()
    assert update_product_queue.empty()


def test_worker_touches_only_update_date_when_amazon_is_unconfirmed(monkeypatch):
    product_queue = Queue()
    insert_tracking_queue = Queue()
    update_tracking_queue = Queue()
    update_product_queue = Queue()
    product_queue.put((456, "https://www.amazon.co.uk/dp/B01N5M0HTL", 1, 0, 0))
    product_queue.put(None)

    monkeypatch.setattr(PW.LLW, "wait_for_unlock", lambda *_: None)
    monkeypatch.setattr(PW.time, "time", lambda: 123456)
    monkeypatch.setattr(
        PW,
        "scrape_product_info",
        lambda *args, **kwargs: {
            "price": 0,
            "quantity": 0,
            "title": "AMAZON_CAPTCHA",
            "online": 1,
            "error": "AMAZON_UNCONFIRMED",
            "skip_update": True,
        },
    )

    PW.worker(
        product_queue,
        {},
        insert_tracking_queue,
        update_tracking_queue,
        update_product_queue,
        lock_level=1,
    )

    assert update_product_queue.get_nowait() == (PW.TOUCH_PRODUCT_UPDATED, 123456, 456)
    assert update_product_queue.empty()
    assert insert_tracking_queue.empty()
    assert update_tracking_queue.empty()


def test_worker_preserves_vevor_data_and_touches_check_date_when_unconfirmed(monkeypatch):
    product_queue = Queue()
    insert_tracking_queue = Queue()
    update_tracking_queue = Queue()
    update_product_queue = Queue()
    product_queue.put((789, "https://www.vevor.de/product-p_123", 1, 0, 0))
    product_queue.put(None)

    monkeypatch.setattr(PW.LLW, "wait_for_unlock", lambda *_: None)
    monkeypatch.setattr(PW.time, "time", lambda: 123456)
    monkeypatch.setattr(
        PW,
        "scrape_product_info",
        lambda *args, **kwargs: {
            "price": 0,
            "quantity": 0,
            "title": "VEVOR_UNCONFIRMED",
            "online": 1,
            "error": "VEVOR_UNCONFIRMED",
            "skip_update": True,
        },
    )

    PW.worker(
        product_queue,
        {},
        insert_tracking_queue,
        update_tracking_queue,
        update_product_queue,
        lock_level=1,
    )

    assert update_product_queue.get_nowait() == (PW.TOUCH_PRODUCT_UPDATED, 123456, 789)
    assert update_product_queue.empty()
    assert insert_tracking_queue.empty()
    assert update_tracking_queue.empty()


def test_worker_reports_server_captcha_without_emailing_from_a_test_database(tmp_path, monkeypatch):
    product_queue = Queue()
    update_product_queue = Queue()
    product_queue.put((790, "https://www.vevor.co.uk/product-p_123", 1, 0, 0))
    product_queue.put(None)
    alerts = []
    monkeypatch.setattr(PW.LLW, "wait_for_unlock", lambda *_: None)
    monkeypatch.setattr(PW, "_persist_retry_outcome", lambda *args, **kwargs: None)
    monkeypatch.setattr(PW, "_archive_unconfirmed_source", lambda *args, **kwargs: None)
    monkeypatch.setattr(PW, "_record_crawl_history", lambda *args, **kwargs: None)
    monkeypatch.setattr(PW, "notify_captcha_detected", lambda **kwargs: alerts.append(kwargs))
    monkeypatch.setattr(
        PW,
        "scrape_product_info",
        lambda *args, **kwargs: {
            "price": 0,
            "quantity": 0,
            "title": "N/A",
            "online": 0,
            "error": "Failed to fetch response",
            "_crawl_provider": "vevor",
            "_crawl_observations": [{"captcha": True}],
        },
    )

    PW.worker(
        product_queue,
        {},
        Queue(),
        Queue(),
        update_product_queue,
        lock_level=1,
        retry_database=tmp_path / "worker.db",
    )

    assert len(alerts) == 1
    assert alerts[0]["source"] == "server_scraper"
    assert alerts[0]["product_id"] == 790
    assert alerts[0]["email_enabled"] is False
    assert update_product_queue.get_nowait()[0] == PW.TOUCH_PRODUCT_UPDATED
