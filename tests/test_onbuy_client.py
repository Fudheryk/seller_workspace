import time

import pytest
import requests

from projects.seller_workspace.services.onbuy.client import OnBuyClient, OnBuyConfigurationError
from projects.seller_workspace.services.onbuy.config import OnBuyConfig
from projects.seller_workspace.services.onbuy.config import load_onbuy_config


class Response:
    def __init__(self, status, payload, headers=None):
        self.status_code = status
        self.payload = payload
        self.headers = headers or {"X-Request-ID": "request-1"}

    def json(self):
        return self.payload


class Session:
    def __init__(self, responses=()):
        self.responses = list(responses)
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return self.responses.pop(0)


class TimeoutSession(Session):
    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        if url.endswith("/v2/auth/request-token"):
            return Response(200, {"access_token": "remote-token", "expires_at": time.time() + 900})
        raise requests.Timeout("write outcome is unknown")


def config(**overrides):
    values = {
        "shop_id": 1,
        "environment": "test",
        "consumer_key": "consumer-secret-value",
        "secret_key": "private-secret-value",
    }
    values.update(overrides)
    return OnBuyConfig(**values)


def test_missing_keys_prevent_every_network_call():
    session = Session()
    client = OnBuyClient(config(consumer_key="", secret_key=""), session=session)
    with pytest.raises(OnBuyConfigurationError):
        client.search_products(field="product_code", query="4006381333931")
    assert session.calls == []


def test_check_winning_uses_documented_site_and_sanitized_audit():
    session = Session(
        [
            Response(200, {"access_token": "remote-token", "expires_at": time.time() + 900}),
            Response(200, {"success": True, "results": []}),
        ]
    )
    audit = []
    client = OnBuyClient(config(), session=session, audit=lambda **event: audit.append(event))
    client.check_winning(["SKU-1"])
    assert session.calls[-1][2]["json"] == {"site_id": 2000, "skus": ["SKU-1"]}
    assert session.calls[-1][1].endswith("/v2/listings/check-winning")
    assert "remote-token" not in repr(audit)
    assert "private-secret-value" not in repr(audit)


def test_remote_writes_are_disabled_by_default():
    session = Session()
    client = OnBuyClient(config(), session=session)
    with pytest.raises(PermissionError):
        client.update_listings_by_sku({"country_code": "gb", "listings": []})
    assert session.calls == []


def test_write_timeout_is_uncertain_and_is_never_retried_blindly():
    session = TimeoutSession()
    client = OnBuyClient(config(writes_enabled=True), session=session)
    with pytest.raises(Exception) as caught:
        client.update_listings_by_sku(
            {"country_code": "gb", "listings": [{"sku": "SKU-1", "price": 19.99, "stock": 1}]},
            skus=("SKU-1",),
        )
    assert caught.value.uncertain is True
    assert len([call for call in session.calls if call[1].endswith("/v2/listings/by-sku")]) == 1


def test_live_writes_require_two_distinct_explicit_flags(monkeypatch):
    monkeypatch.setenv("ONBUY_ENVIRONMENT", "live")
    monkeypatch.setenv("ONBUY_LIVE_CONSUMER_KEY", "consumer")
    monkeypatch.setenv("ONBUY_LIVE_SECRET_KEY", "secret")
    monkeypatch.setenv("ONBUY_LIVE_API_WRITES_ENABLED", "true")
    monkeypatch.delenv("ONBUY_LIVE_WRITES_ENABLED", raising=False)
    assert load_onbuy_config(1).can_write is False
    monkeypatch.setenv("ONBUY_LIVE_WRITES_ENABLED", "true")
    assert load_onbuy_config(1).can_write is True
