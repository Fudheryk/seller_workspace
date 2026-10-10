from unittest.mock import Mock

from projects.seller_workspace.providers.amazon import session as AS


class FakeSession:
    def __init__(self):
        self.close = Mock()
        self.mount = Mock()
        self.proxies = {}
        self.trust_env = True


def test_resolved_uk_proxy_url_prefers_explicit_url(monkeypatch):
    monkeypatch.setattr(AS, "AMAZON_UK_PROXY_URL", "http://proxy.test:8080")

    assert AS.resolved_uk_proxy_url() == "http://proxy.test:8080"


def test_resolved_uk_proxy_url_builds_authenticated_url(monkeypatch):
    monkeypatch.setattr(AS, "AMAZON_UK_PROXY_URL", "")
    monkeypatch.setattr(AS, "AMAZON_UK_PROXY_HOST", "proxy.test")
    monkeypatch.setattr(AS, "AMAZON_UK_PROXY_PORT", "8080")
    monkeypatch.setattr(AS, "AMAZON_UK_PROXY_USERNAME", "user@example.com")
    monkeypatch.setattr(AS, "AMAZON_UK_PROXY_PASSWORD", "p@ss word")
    monkeypatch.setattr(AS, "AMAZON_UK_PROXY_SCHEME", "http")

    assert AS.resolved_uk_proxy_url() == "http://user%40example.com:p%40ss%20word@proxy.test:8080"


def test_resolved_uk_proxy_url_returns_empty_without_host(monkeypatch):
    monkeypatch.setattr(AS, "AMAZON_UK_PROXY_URL", "")
    monkeypatch.setattr(AS, "AMAZON_UK_PROXY_HOST", "")

    assert AS.resolved_uk_proxy_url() == ""


def test_create_http_session_uses_requests_fallback(monkeypatch):
    session = FakeSession()
    monkeypatch.setattr(AS, "_CURL_CFFI_AVAILABLE", False)
    monkeypatch.setattr(AS.requests, "Session", Mock(return_value=session))

    assert AS.create_http_session() is session
    assert session.trust_env is False
    assert session.mount.call_count == 2


def test_create_http_session_uk_proxy_applies_proxy(monkeypatch):
    session = FakeSession()
    monkeypatch.setattr(AS, "create_http_session", Mock(return_value=session))
    monkeypatch.setattr(AS, "resolved_uk_proxy_url", lambda: "http://proxy.test:8080")

    assert AS.create_http_session_uk_proxy() is session
    assert session.proxies == {
        "http": "http://proxy.test:8080",
        "https": "http://proxy.test:8080",
    }


def test_get_http_session_reuses_and_resets_sessions(monkeypatch):
    first = FakeSession()
    second = FakeSession()
    monkeypatch.setattr(AS, "_HTTP_SESSION", None)
    monkeypatch.setattr(AS, "_HTTP_SESSION_UK_PROXY", None)
    monkeypatch.setattr(AS, "resolved_uk_proxy_url", lambda: "")
    monkeypatch.setattr(AS, "create_http_session", Mock(side_effect=[first, second]))

    assert AS.get_http_session("https://www.amazon.fr/dp/ASIN") is first
    assert AS.get_http_session("https://www.amazon.fr/dp/ASIN") is first
    assert AS.get_http_session("https://www.amazon.fr/dp/ASIN", reset=True) is second
    first.close.assert_called_once()


def test_get_http_session_uses_and_resets_uk_proxy_session(monkeypatch):
    first = FakeSession()
    second = FakeSession()
    monkeypatch.setattr(AS, "_HTTP_SESSION_UK_PROXY", first)
    monkeypatch.setattr(AS, "resolved_uk_proxy_url", lambda: "http://proxy.test:8080")
    monkeypatch.setattr(AS, "create_http_session_uk_proxy", Mock(return_value=second))

    assert AS.get_http_session("https://www.amazon.co.uk/dp/ASIN", reset=True) is second
    first.close.assert_called_once()
