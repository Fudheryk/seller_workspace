from unittest.mock import Mock

from projects.seller_workspace.providers.amazon import client as AH


class FakeSession:
    def __init__(self):
        self.get = Mock(return_value=AH.SimpleResponse(200, "ok", "https://example.test"))
        self.post = Mock()
        self.close = Mock()
        self.mount = Mock()
        self.proxies = {}
        self.trust_env = True


def test_simple_response_stores_response_fields():
    response = AH.SimpleResponse(202, "body", "https://example.test")

    assert response.status_code == 202
    assert response.text == "body"
    assert response.url == "https://example.test"


def test_resolved_uk_proxy_url_prefers_explicit_url(monkeypatch):
    monkeypatch.setattr(AH, "AMAZON_UK_PROXY_URL", "http://proxy.test:8080")

    assert AH.resolved_uk_proxy_url() == "http://proxy.test:8080"


def test_resolved_uk_proxy_url_builds_authenticated_url(monkeypatch):
    monkeypatch.setattr(AH, "AMAZON_UK_PROXY_URL", "")
    monkeypatch.setattr(AH, "AMAZON_UK_PROXY_HOST", "proxy.test")
    monkeypatch.setattr(AH, "AMAZON_UK_PROXY_PORT", "8080")
    monkeypatch.setattr(AH, "AMAZON_UK_PROXY_USERNAME", "user@example.com")
    monkeypatch.setattr(AH, "AMAZON_UK_PROXY_PASSWORD", "p@ss word")
    monkeypatch.setattr(AH, "AMAZON_UK_PROXY_SCHEME", "http")

    assert AH.resolved_uk_proxy_url() == "http://user%40example.com:p%40ss%20word@proxy.test:8080"


def test_resolved_uk_proxy_url_returns_empty_without_host(monkeypatch):
    monkeypatch.setattr(AH, "AMAZON_UK_PROXY_URL", "")
    monkeypatch.setattr(AH, "AMAZON_UK_PROXY_HOST", "")

    assert AH.resolved_uk_proxy_url() == ""


def test_create_http_session_uses_requests_fallback(monkeypatch):
    session = FakeSession()
    monkeypatch.setattr(AH, "_CURL_CFFI_AVAILABLE", False)
    monkeypatch.setattr(AH.requests, "Session", Mock(return_value=session))

    assert AH.create_http_session() is session
    assert session.trust_env is False
    assert session.mount.call_count == 2


def test_get_http_session_reuses_and_resets_sessions(monkeypatch):
    first = FakeSession()
    second = FakeSession()
    monkeypatch.setattr(AH, "_HTTP_SESSION", None)
    monkeypatch.setattr(AH, "_HTTP_SESSION_UK_PROXY", None)
    monkeypatch.setattr(AH, "resolved_uk_proxy_url", lambda: "")
    monkeypatch.setattr(AH, "create_http_session", Mock(side_effect=[first, second]))

    assert AH.get_http_session("https://www.amazon.fr/dp/ASIN") is first
    assert AH.get_http_session("https://www.amazon.fr/dp/ASIN") is first
    assert AH.get_http_session("https://www.amazon.fr/dp/ASIN", reset=True) is second
    first.close.assert_called_once()


def test_get_http_session_uses_uk_proxy_for_uk_marketplace(monkeypatch):
    session = FakeSession()
    monkeypatch.setattr(AH, "_HTTP_SESSION_UK_PROXY", None)
    monkeypatch.setattr(AH, "resolved_uk_proxy_url", lambda: "http://proxy.test:8080")
    monkeypatch.setattr(AH, "create_http_session_uk_proxy", Mock(return_value=session))

    assert AH.get_http_session("https://www.amazon.co.uk/dp/ASIN") is session


def test_create_http_session_uk_proxy_applies_proxy(monkeypatch):
    session = FakeSession()
    monkeypatch.setattr(AH, "create_http_session", Mock(return_value=session))
    monkeypatch.setattr(AH, "resolved_uk_proxy_url", lambda: "http://proxy.test:8080")

    assert AH.create_http_session_uk_proxy() is session
    assert session.proxies == {
        "http": "http://proxy.test:8080",
        "https": "http://proxy.test:8080",
    }


def test_get_http_session_resets_existing_uk_proxy_session(monkeypatch):
    first = FakeSession()
    second = FakeSession()
    monkeypatch.setattr(AH, "_HTTP_SESSION_UK_PROXY", first)
    monkeypatch.setattr(AH, "resolved_uk_proxy_url", lambda: "http://proxy.test:8080")
    monkeypatch.setattr(AH, "create_http_session_uk_proxy", Mock(return_value=second))

    assert AH.get_http_session("https://www.amazon.co.uk/dp/ASIN", reset=True) is second
    first.close.assert_called_once()


def test_enforce_request_gap_can_be_disabled(monkeypatch):
    monkeypatch.setattr(AH, "AMAZON_MIN_REQUEST_GAP_S", 0)
    monkeypatch.setattr(AH.time, "sleep", Mock())

    AH.enforce_request_gap()

    AH.time.sleep.assert_not_called()


def test_enforce_request_gap_sleeps_when_needed(monkeypatch):
    monkeypatch.setattr(AH, "AMAZON_MIN_REQUEST_GAP_S", 10)
    monkeypatch.setattr(AH, "_LAST_REQUEST_TS", 95)
    monkeypatch.setattr(AH.time, "time", Mock(side_effect=[100, 101]))
    monkeypatch.setattr(AH.random, "uniform", Mock(return_value=0.5))
    monkeypatch.setattr(AH.time, "sleep", Mock())

    AH.enforce_request_gap()

    AH.time.sleep.assert_called_once_with(5.5)


def test_captcha_backoff_is_capped(monkeypatch):
    monkeypatch.setattr(AH, "AMAZON_CAPTCHA_BASE_BACKOFF_S", 10)
    monkeypatch.setattr(AH, "AMAZON_CAPTCHA_MAX_BACKOFF_S", 15)
    monkeypatch.setattr(AH.random, "uniform", Mock(return_value=12))

    assert AH.captcha_backoff(3) == 12
    AH.random.uniform.assert_called_once_with(9.75, 15)


def test_fetch_amazon_html_response_builds_uk_headers_and_cookies(monkeypatch):
    session = FakeSession()
    monkeypatch.setattr(AH, "USER_AGENTS", ["Mozilla/5.0 Chrome/134.0.0.0 Windows"])
    monkeypatch.setattr(AH.random, "choice", lambda values: values[0])
    monkeypatch.setattr(AH, "enforce_request_gap", Mock())
    monkeypatch.setattr(AH, "get_http_session", Mock(return_value=session))

    AH.fetch_amazon_html_response("https://www.amazon.co.uk/dp/ASIN")

    _, kwargs = session.get.call_args
    assert kwargs["headers"]["Accept-Language"].startswith("en-GB")
    assert kwargs["headers"]["sec-ch-ua-platform"] == '"Windows"'
    assert kwargs["cookies"]["i18n-prefs"] == "GBP"
    assert kwargs["cookies"]["countryCode"] == "GB"


def test_warmup_amazon_home_is_best_effort(monkeypatch):
    session = FakeSession()
    session.get.side_effect = RuntimeError("boom")
    monkeypatch.setattr(AH, "get_http_session", Mock(return_value=session))
    monkeypatch.setattr(AH, "enforce_request_gap", Mock())
    monkeypatch.setattr(AH.random, "choice", lambda values: values[0])

    AH.warmup_amazon_home("https://www.amazon.co.uk/dp/ASIN")

    session.get.assert_called_once()


def test_force_uk_delivery_context_posts_to_endpoints(monkeypatch):
    session = FakeSession()
    monkeypatch.setattr(AH, "get_http_session", Mock(return_value=session))
    monkeypatch.setattr(AH, "enforce_request_gap", Mock())
    monkeypatch.setattr(AH.random, "choice", lambda values: values[0])

    AH.force_uk_delivery_context("https://www.amazon.co.uk/dp/ASIN")

    assert session.post.call_count == 2


def test_force_uk_delivery_context_ignores_post_errors(monkeypatch):
    session = FakeSession()
    session.post.side_effect = RuntimeError("boom")
    monkeypatch.setattr(AH, "get_http_session", Mock(return_value=session))
    monkeypatch.setattr(AH, "enforce_request_gap", Mock())
    monkeypatch.setattr(AH.random, "choice", lambda values: values[0])

    AH.force_uk_delivery_context("https://www.amazon.co.uk/dp/ASIN")

    assert session.post.call_count == 2


def test_force_uk_delivery_context_ignores_non_uk_marketplaces(monkeypatch):
    get_session = Mock()
    monkeypatch.setattr(AH, "get_http_session", get_session)

    AH.force_uk_delivery_context("https://www.amazon.fr/dp/ASIN")

    get_session.assert_not_called()


def test_is_uk_delivery_context_reads_positive_and_negative_signals():
    assert AH.is_uk_delivery_context("This item cannot be delivered to your selected location") is False
    assert AH.is_uk_delivery_context("Deliver to United Kingdom") is True
    assert AH.is_uk_delivery_context("neutral page") is False


def test_uk_context_error_response_returns_marker_response():
    response = AH.uk_context_error_response("https://www.amazon.co.uk/dp/ASIN")

    assert response.status_code == 200
    assert "AMAZON_UK_CONTEXT_REQUIRED" in response.text


def test_fetch_with_retry_returns_non_captcha_response(monkeypatch):
    response = AH.SimpleResponse(200, "Deliver to United Kingdom", "url")
    monkeypatch.setattr(AH, "resolved_uk_proxy_url", lambda: "http://proxy")
    monkeypatch.setattr(AH, "fetch_amazon_html_response", Mock(return_value=response))

    assert AH.fetch_with_retry("https://www.amazon.co.uk/dp/ASIN") is response


def test_fetch_with_retry_returns_soft_404_without_context_or_captcha_retry(monkeypatch):
    response = AH.SimpleResponse(
        200,
        "Looking for something? Web address you entered is not a functioning page on our site. "
        '<a href="/ref=cs_404_link">Amazon home page</a> validateCaptcha',
        "url",
    )
    fetch = Mock(return_value=response)
    monkeypatch.setattr(AH, "resolved_uk_proxy_url", lambda: "http://proxy")
    monkeypatch.setattr(AH, "fetch_amazon_html_response", fetch)

    assert AH.fetch_with_retry("https://www.amazon.co.uk/dp/ASIN", max_retries=3) is response
    fetch.assert_called_once()


def test_fetch_with_retry_returns_context_error_after_retries(monkeypatch):
    response = AH.SimpleResponse(200, "neutral page", "url")
    monkeypatch.setattr(AH, "AMAZON_STRICT_UK_CONTEXT", True)
    monkeypatch.setattr(AH, "resolved_uk_proxy_url", lambda: "http://proxy")
    monkeypatch.setattr(AH, "fetch_amazon_html_response", Mock(return_value=response))
    monkeypatch.setattr(AH, "get_http_session", Mock())
    monkeypatch.setattr(AH, "warmup_amazon_home", Mock())
    monkeypatch.setattr(AH, "force_uk_delivery_context", Mock())
    monkeypatch.setattr(AH.time, "sleep", Mock())
    monkeypatch.setattr(AH, "captcha_backoff", Mock(return_value=0))

    result = AH.fetch_with_retry("https://www.amazon.co.uk/dp/ASIN", max_retries=2)

    assert "AMAZON_UK_CONTEXT_REQUIRED" in result.text


def test_fetch_with_retry_retries_captcha(monkeypatch):
    captcha = AH.SimpleResponse(200, "captcha robot check", "url")
    ok = AH.SimpleResponse(200, "Deliver to United Kingdom", "url")
    monkeypatch.setattr(AH, "AMAZON_STRICT_UK_CONTEXT", True)
    monkeypatch.setattr(AH, "resolved_uk_proxy_url", lambda: "http://proxy")
    monkeypatch.setattr(AH, "fetch_amazon_html_response", Mock(side_effect=[captcha, ok]))
    monkeypatch.setattr(AH, "get_http_session", Mock())
    monkeypatch.setattr(AH, "warmup_amazon_home", Mock())
    monkeypatch.setattr(AH, "force_uk_delivery_context", Mock())
    monkeypatch.setattr(AH.time, "sleep", Mock())
    monkeypatch.setattr(AH, "captcha_backoff", Mock(return_value=0))

    assert AH.fetch_with_retry("https://www.amazon.co.uk/dp/ASIN", max_retries=2) is ok
