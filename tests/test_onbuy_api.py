import sqlite3
from pathlib import Path

from flask import Flask

from projects.seller_workspace.services.onbuy.api import init_app as init_onbuy
from projects.seller_workspace.services.web_auth import create_web_user
from projects.seller_workspace.services.web_auth_api import init_app as init_auth


def app_with_database(tmp_path):
    database = tmp_path / "workspace.sqlite3"
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE shops (id INTEGER PRIMARY KEY);
            CREATE TABLE shopParameters (shopId INTEGER PRIMARY KEY, name TEXT);
            CREATE TABLE products (
                id INTEGER PRIMARY KEY, reference TEXT, url TEXT, title TEXT, price NUMERIC,
                quantity INTEGER, online INTEGER, updated INTEGER, countryId INTEGER, providerId INTEGER
            );
            CREATE TABLE providers (id INTEGER PRIMARY KEY, label TEXT);
            CREATE TABLE countries (id INTEGER PRIMARY KEY, code TEXT, label TEXT);
            CREATE TABLE listings (shopId INTEGER, productId INTEGER);
            CREATE TABLE ebaySourceCaptures (
                id INTEGER PRIMARY KEY, sourceType TEXT, sourceId TEXT, sourceUrl TEXT,
                rawPayloadJson TEXT, capturedAt INTEGER
            );
            INSERT INTO shops VALUES (1), (2);
            INSERT INTO shopParameters VALUES (1, 'Test shop'), (2, 'Other shop');
            INSERT INTO providers VALUES (1, 'VEVOR');
            INSERT INTO countries VALUES (3, 'uk', 'United Kingdom');
            INSERT INTO products VALUES (
                10, 'V10', 'https://www.vevor.co.uk/item-p_010278195271',
                'VEVOR test product', 25, 1, 1, 100, 3, 1
            );
            INSERT INTO listings VALUES (1, 10);
            """
        )
    templates = Path(__file__).resolve().parents[1] / "web" / "templates"
    static = Path(__file__).resolve().parents[1] / "web" / "static"
    app = Flask(__name__, template_folder=str(templates), static_folder=str(static))
    app.config.update(
        TESTING=True,
        SECRET_KEY="test",
        WEB_AUTH_DATABASE=str(database),
        EBAY_LISTING_DATABASE=str(database),
        ONBUY_DATABASE=str(database),
        WEB_AUTH_SECURE_COOKIE=False,
    )
    init_onbuy(app)
    init_auth(app)
    create_web_user("user@example.test", "a-secure-password", [1], database=database)
    return app, database


def login(client):
    response = client.post(
        "/api/auth/login",
        json={"email": "user@example.test", "password": "a-secure-password"},
    )
    assert response.status_code == 200


def test_page_and_local_catalog_work_without_onbuy_keys(tmp_path, monkeypatch):
    for key in (
        "ONBUY_TEST_CONSUMER_KEY", "ONBUY_TEST_SECRET_KEY",
        "ONBUY_TEST_CONSUMER_KEY_SHOP_1", "ONBUY_TEST_SECRET_KEY_SHOP_1",
    ):
        monkeypatch.delenv(key, raising=False)
    app, _database = app_with_database(tmp_path)
    client = app.test_client()
    assert client.get("/shops/1/marketplaces/onbuy").status_code == 302
    login(client)
    page = client.get("/shops/1/marketplaces/onbuy")
    assert page.status_code == 200
    assert b"Catalogue et concurrence" in page.data
    status = client.get("/api/shops/1/marketplaces/onbuy/status")
    assert status.status_code == 200
    assert status.get_json()["configured"] is False
    catalog = client.get("/api/shops/1/marketplaces/onbuy/catalog")
    assert catalog.status_code == 200
    assert catalog.get_json()["items"][0]["productId"] == 10


def test_shop_isolation_and_remote_action_guard(tmp_path, monkeypatch):
    monkeypatch.delenv("ONBUY_TEST_CONSUMER_KEY", raising=False)
    monkeypatch.delenv("ONBUY_TEST_SECRET_KEY", raising=False)
    app, _database = app_with_database(tmp_path)
    client = app.test_client()
    login(client)
    assert client.get("/api/shops/2/marketplaces/onbuy/status").status_code == 403
    no_header = client.post(
        "/api/shops/1/marketplaces/onbuy/discover", json={"productIds": [10]}
    )
    assert no_header.status_code == 403
    no_keys = client.post(
        "/api/shops/1/marketplaces/onbuy/import-offers",
        json={"limit": 10},
        headers={"X-Requested-With": "XMLHttpRequest"},
    )
    assert no_keys.status_code == 409
    assert no_keys.get_json()["error"] == "Connexion OnBuy non configurée"
