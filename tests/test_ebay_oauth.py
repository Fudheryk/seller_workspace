import sqlite3
import time
from urllib.parse import parse_qs, urlparse

from cryptography.fernet import Fernet
from flask import Flask

import projects.seller_workspace.services.ebay.accounts as EA
import projects.seller_workspace.services.ebay.oauth as EO
import projects.seller_workspace.services.ebay.service as ES


def make_app(tmp_path, monkeypatch):
    database = str(tmp_path / "database.db")
    with sqlite3.connect(database) as conn:
        conn.executescript("""
            CREATE TABLE shops (id INTEGER PRIMARY KEY, platformId INTEGER);
            CREATE TABLE platforms (id INTEGER PRIMARY KEY, domain TEXT);
            CREATE TABLE shopParameters (shopId INTEGER PRIMARY KEY, token TEXT);
            INSERT INTO platforms VALUES (12, 'ebay.co.uk');
            INSERT INTO shops VALUES (11, 12);
            INSERT INTO shopParameters VALUES (11, 'shop-secret');
            """)
    monkeypatch.setattr(EA, "DATABASE", database)
    monkeypatch.setattr(ES, "DATABASE", database)
    monkeypatch.setenv("EBAY_CLIENT_ID", "production-client")
    monkeypatch.setenv("EBAY_CLIENT_SECRET", "production-secret")
    monkeypatch.setenv("EBAY_RUNAME", "Frederic-Project-Production")
    monkeypatch.setenv("EBAY_TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"))
    app = Flask(__name__)
    EO.init_app(app)
    return app, database


def connect_url(client, database):
    EA.create_connect_grant(11, "one-time-grant", int(time.time()) + 60, database)
    return client.get("/ebay/connect?grant=one-time-grant")


def test_connect_requires_one_time_grant_and_builds_ebay_url(tmp_path, monkeypatch):
    app, database = make_app(tmp_path, monkeypatch)
    client = app.test_client()

    assert client.get("/ebay/connect").status_code == 400
    assert client.get("/ebay/connect?grant=wrong").status_code == 403
    response = connect_url(client, database)

    assert response.status_code == 302
    target = urlparse(response.headers["Location"])
    query = parse_qs(target.query)
    assert target.netloc == "auth.ebay.com"
    assert query["client_id"] == ["production-client"]
    assert query["redirect_uri"] == ["Frederic-Project-Production"]
    assert query["state"][0]
    assert client.get("/ebay/connect?grant=one-time-grant").status_code == 403


def test_connect_url_requests_configured_sell_marketing_scope(tmp_path, monkeypatch):
    monkeypatch.setenv(
        "EBAY_OAUTH_SCOPES",
        "https://api.ebay.com/oauth/api_scope "
        "https://api.ebay.com/oauth/api_scope/sell.inventory "
        "https://api.ebay.com/oauth/api_scope/sell.marketing",
    )
    app, database = make_app(tmp_path, monkeypatch)
    client = app.test_client()
    response = connect_url(client, database)
    query = parse_qs(urlparse(response.headers["Location"]).query)
    assert "https://api.ebay.com/oauth/api_scope/sell.marketing" in query["scope"][0]


def test_callback_saves_disabled_connection_and_rejects_state_replay(tmp_path, monkeypatch):
    app, database = make_app(tmp_path, monkeypatch)
    client = app.test_client()
    connect = connect_url(client, database)
    state = parse_qs(urlparse(connect.headers["Location"]).query)["state"][0]
    exchanged_codes = []

    def exchange(code):
        exchanged_codes.append(code)
        return {
            "access_token": "access-token",
            "expires_in": 7200,
            "refresh_token": "refresh-token",
            "refresh_token_expires_in": 47304000,
            "scope": (
                "https://api.ebay.com/oauth/api_scope/sell.inventory "
                "https://api.ebay.com/oauth/api_scope/sell.marketing"
            ),
        }

    monkeypatch.setattr(EO, "_exchange_authorization_code", exchange)
    monkeypatch.setattr(EO, "_get_user_identity", lambda access_token, site_id: ("seller", "stable-eias"))

    response = client.get(
        "/ebay/oauth/callback",
        headers={"X-Ebay-OAuth-Code": "v%5E1.1%23encoded", "X-Ebay-OAuth-State": state},
    )

    assert response.status_code == 200
    assert exchanged_codes == ["v^1.1#encoded"]
    assert response.content_type == "text/html; charset=utf-8"
    assert "eBay account connected" in response.get_data(as_text=True)
    assert "/shops/11/onboarding?connected=1" in response.get_data(as_text=True)
    assert "access-token" not in response.get_data(as_text=True)
    assert EA.get_shop_connection(11, database).update_mode == "dry_run"
    assert "sell.marketing" in EA.get_shop_connection(11, database).scopes
    assert EA.get_shop_enrollment_discovery(11, database=database).status == "pending"
    assert client.get(f"/ebay/oauth/callback?code=code&state={state}").status_code == 400


def test_privacy_page_is_public_and_contains_no_token(tmp_path, monkeypatch):
    app, _database = make_app(tmp_path, monkeypatch)

    response = app.test_client().get("/ebay/privacy")

    assert response.status_code == 200
    assert "Politique de confidentialite" in response.get_data(as_text=True)
    assert "token=" not in response.get_data(as_text=True)
