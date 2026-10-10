from types import SimpleNamespace

import pytest

from projects.seller_workspace.providers.aliexpress import client as API


class FakeRequest:
    def __init__(self, action):
        self.action = action
        self.params = {}

    def add_api_param(self, key, value):
        self.params[key] = value


class FakeClient:
    response_body = {}
    executed = []

    def __init__(self, endpoint, app_key, app_secret):
        self.endpoint = endpoint
        self.app_key = app_key
        self.app_secret = app_secret

    def execute(self, request, access_token=None):
        self.executed.append(
            (self.endpoint, self.app_key, self.app_secret, request.action, request.params, access_token)
        )
        return SimpleNamespace(body=self.response_body)


def test_create_token_saves_payload(monkeypatch):
    saved = []
    FakeClient.response_body = {"access_token": "access", "refresh_token": "refresh", "expires_in": 3600}
    FakeClient.executed = []
    monkeypatch.setattr(API.iop, "IopClient", FakeClient)
    monkeypatch.setattr(API.iop, "IopRequest", FakeRequest)
    monkeypatch.setattr(API.time, "sleep", lambda *_: None)
    monkeypatch.setattr(API, "console", lambda *args, **kwargs: None)

    result = API.create_token(
        "seller-code",
        "https://gateway/",
        "app-key",
        "secret",
        lambda body: {"access_token": body["access_token"], "refresh_token": body["refresh_token"]},
        lambda payload: saved.append(payload),
    )

    assert result == ("access", "refresh")
    assert saved == [{"access_token": "access", "refresh_token": "refresh"}]
    assert FakeClient.executed[0][3] == "/auth/token/create"
    assert FakeClient.executed[0][4] == {"code": "seller-code"}


def test_create_token_rejects_missing_seller_code():
    with pytest.raises(ValueError):
        API.create_token("", "gateway", "key", "secret", lambda body: body, lambda payload: None)


def test_create_token_returns_none_pair_when_response_has_no_tokens(monkeypatch):
    FakeClient.response_body = {"error": "missing"}
    FakeClient.executed = []
    monkeypatch.setattr(API.iop, "IopClient", FakeClient)
    monkeypatch.setattr(API.iop, "IopRequest", FakeRequest)
    monkeypatch.setattr(API.time, "sleep", lambda *_: None)
    monkeypatch.setattr(API, "console", lambda *args, **kwargs: None)

    assert API.create_token("seller", "gateway/", "key", "secret", lambda body: body, lambda payload: None) == (
        None,
        None,
    )


def test_get_product_builds_request_and_cleans_response(monkeypatch):
    FakeClient.response_body = {"title": "A   B"}
    FakeClient.executed = []
    monkeypatch.setattr(API.iop, "IopClient", FakeClient)
    monkeypatch.setattr(API.iop, "IopRequest", FakeRequest)
    monkeypatch.setattr(API, "console", lambda *args, **kwargs: None)

    result = API.get_product("access", 123, "GBP", "UK", "en", "https://gateway/", "key", "secret")

    assert result == {"title": "A B"}
    _, _, _, action, params, access_token = FakeClient.executed[0]
    assert action == "aliexpress.ds.product.get"
    assert access_token == "access"
    assert params == {
        "target_currency": "GBP",
        "product_id": 123,
        "target_language": "en",
        "ship_to_country": "UK",
        "remove_personal_benefit": "false",
    }


def test_get_product_returns_none_without_access_token(monkeypatch):
    monkeypatch.setattr(API, "console", lambda *args, **kwargs: None)

    assert API.get_product("", 123, "GBP", "UK", "en", "gateway/", "key", "secret") is None
