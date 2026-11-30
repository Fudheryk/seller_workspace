import sqlite3
from pathlib import Path
from types import SimpleNamespace

from flask import Flask

from projects.seller_workspace.services.web_auth import create_web_user
from projects.seller_workspace.services.web_auth_api import init_app
import projects.seller_workspace.services.web_auth_api as web_auth_api_module


def _app(tmp_path):
    database = tmp_path / "web-auth-api.db"
    with sqlite3.connect(database) as conn:
        conn.executescript("""
            CREATE TABLE shops (id INTEGER PRIMARY KEY);
            INSERT INTO shops VALUES (1), (11);
            """)
    create_web_user("seller@example.com", "a-long-test-password", [1, 11], database=database)
    project_root = (
        Path(__file__).resolve().parents[3]
        / "projects"
        / "seller_workspace"
        / "web"
    )
    app = Flask(
        __name__,
        template_folder=str(project_root / "templates"),
        static_folder=str(project_root / "static"),
    )
    app.config.update(
        TESTING=True,
        WEB_AUTH_DATABASE=str(database),
        WEB_AUTH_SECURE_COOKIE=True,
        WEB_AUTH_SESSION_TTL_SECONDS=600,
    )
    init_app(app)
    return app, database


def test_login_session_and_logout_are_cookie_based_and_revocable(tmp_path):
    app, database = _app(tmp_path)
    client = app.test_client()

    login = client.post(
        "/api/auth/login",
        json={"email": "seller@example.com", "password": "a-long-test-password"},
        base_url="https://w3line.pro",
    )

    assert login.status_code == 200
    assert login.get_json()["user"]["shopIds"] == [1, 11]
    cookie = login.headers["Set-Cookie"]
    assert "HttpOnly" in cookie
    assert "Secure" in cookie
    assert "SameSite=Lax" in cookie
    current = client.get("/api/auth/session", base_url="https://w3line.pro")
    assert current.status_code == 200
    assert current.get_json()["authenticated"] is True

    logout = client.post("/api/auth/logout", base_url="https://w3line.pro")

    assert logout.status_code == 200
    assert logout.get_json() == {"authenticated": False, "ok": True}
    assert client.get("/api/auth/session", base_url="https://w3line.pro").status_code == 401
    with sqlite3.connect(database) as conn:
        assert conn.execute("SELECT COUNT(*) FROM webSessions WHERE revokedAt IS NOT NULL").fetchone()[0] == 1


def test_authenticated_user_can_create_an_api_shop_and_receives_one_time_extension_credentials(
    tmp_path, monkeypatch
):
    app, _ = _app(tmp_path)
    client = app.test_client()
    client.post(
        "/api/auth/login",
        json={"email": "seller@example.com", "password": "a-long-test-password"},
        base_url="https://w3line.pro",
    )
    calls = []
    monkeypatch.setattr(
        web_auth_api_module,
        "provision_api_shop",
        lambda user_id, email, name, marketplace_id, database: calls.append(
            (user_id, email, name, marketplace_id)
        )
        or SimpleNamespace(
            shop_id=12,
            name="UK second shop",
            marketplace_id="EBAY_GB",
            token="one-time-token",
        ),
    )

    response = client.post(
        "/api/shops/create",
        json={"name": "UK second shop", "marketplaceId": "EBAY_GB"},
        base_url="https://w3line.pro",
    )

    assert response.status_code == 201
    assert response.get_json() == {
        "ok": True,
        "shopId": 12,
        "name": "UK second shop",
        "marketplaceId": "EBAY_GB",
        "shopToken": "one-time-token",
        "onboardingUrl": "/shops/12/onboarding",
    }
    assert calls == [(1, "seller@example.com", "UK second shop", "EBAY_GB")]


def test_shop_creation_retries_a_temporary_sqlite_lock(tmp_path, monkeypatch):
    app, _ = _app(tmp_path)
    client = app.test_client()
    client.post(
        "/api/auth/login",
        json={"email": "seller@example.com", "password": "a-long-test-password"},
        base_url="https://w3line.pro",
    )
    attempts = []

    def provision(*args, **kwargs):
        attempts.append(1)
        if len(attempts) < 3:
            raise sqlite3.OperationalError("database is locked")
        return SimpleNamespace(
            shop_id=15,
            name="French backup",
            marketplace_id="EBAY_FR",
            token="one-time-token",
        )

    monkeypatch.setattr(web_auth_api_module, "provision_api_shop", provision)
    monkeypatch.setattr(web_auth_api_module.time, "sleep", lambda _seconds: None)

    response = client.post(
        "/api/shops/create",
        json={"name": "French backup", "marketplaceId": "EBAY_FR"},
        base_url="https://w3line.pro",
    )

    assert response.status_code == 201
    assert response.get_json()["shopId"] == 15
    assert len(attempts) == 3


def test_login_uses_one_generic_error_for_bad_credentials(tmp_path):
    app, _ = _app(tmp_path)
    client = app.test_client()

    wrong_password = client.post(
        "/api/auth/login",
        json={"email": "seller@example.com", "password": "wrong"},
        base_url="https://w3line.pro",
    )
    unknown_user = client.post(
        "/api/auth/login",
        json={"email": "unknown@example.com", "password": "wrong"},
        base_url="https://w3line.pro",
    )

    assert wrong_password.status_code == unknown_user.status_code == 401
    assert wrong_password.get_json()["error"] == unknown_user.get_json()["error"]


def test_logout_is_idempotent_without_an_existing_session(tmp_path):
    app, _ = _app(tmp_path)
    response = app.test_client().post("/api/auth/logout", base_url="https://w3line.pro")
    assert response.status_code == 200


def test_login_and_dashboard_pages_follow_session_state(tmp_path):
    app, _ = _app(tmp_path)
    client = app.test_client()

    assert client.get("/login", base_url="https://w3line.pro").status_code == 200
    anonymous_dashboard = client.get("/dashboard", base_url="https://w3line.pro")
    assert anonymous_dashboard.status_code == 302
    assert anonymous_dashboard.headers["Location"].endswith("/login")

    client.post(
        "/api/auth/login",
        json={"email": "seller@example.com", "password": "a-long-test-password"},
        base_url="https://w3line.pro",
    )
    dashboard = client.get("/dashboard", base_url="https://w3line.pro")

    assert dashboard.status_code == 200
    assert b"seller@example.com" in dashboard.data
    assert b"Log out" in dashboard.data
    assert b"#1" in dashboard.data
    assert b"#11" in dashboard.data

    listings = client.get("/shops/1/listings", base_url="https://w3line.pro")
    assert listings.status_code == 200
    assert b"Listings" in listings.data
    assert b'data-shop-id="1"' in listings.data
    review = client.get("/shops/1/review", base_url="https://w3line.pro")
    assert review.status_code == 200
    assert b"Needs attention" in review.data
    activity = client.get("/shops/1/activity", base_url="https://w3line.pro")
    assert activity.status_code == 200
    assert b"Every change" not in activity.data
    assert b"Audit" in activity.data
    aspects = client.get("/shops/1/aspects", base_url="https://w3line.pro")
    assert aspects.status_code == 200
    assert "Transmission des aspects eBay".encode() in aspects.data
    performance = client.get("/shops/1/performance", base_url="https://w3line.pro")
    assert performance.status_code == 200
    assert "Performance des annonces".encode() in performance.data
    sales = client.get("/shops/1/sales", base_url="https://w3line.pro")
    assert sales.status_code == 200
    assert b">Sales<" in sales.data
    assert b"Tous les shops" not in sales.data
    assert b'value="1" selected' in sales.data
    sales_categories = client.get("/shops/1/sales-categories", base_url="https://w3line.pro")
    assert sales_categories.status_code == 200
    assert "Catégories de ventes".encode() in sales_categories.data
    assert sales.data.decode().index(">Sales<") < sales.data.decode().index(">Catégories<")
    performance_html = performance.data.decode()
    assert performance_html.index(">Aspects<") < performance_html.index('aria-current="page">Performance<') < performance_html.index(">Sales<") < performance_html.index(">Alerte<") < performance_html.index(">Audit<")
    listings_html = listings.data.decode()
    assert listings_html.index(">Aspects<") < listings_html.index(">Performance<") < listings_html.index(">Sales<") < listings_html.index(">Alerte<") < listings_html.index(">Audit<")
    overview = client.get("/shops/1/overview", base_url="https://w3line.pro")
    assert overview.status_code == 200
    assert b"Connection and automation" in overview.data
    settings = client.get("/shops/1/settings", base_url="https://w3line.pro")
    assert settings.status_code == 200
    assert b"Default price multiplier" in settings.data
    onboarding = client.get("/shops/1/onboarding", base_url="https://w3line.pro")
    assert onboarding.status_code == 200
    assert b"eBay API onboarding" in onboarding.data
    assert b"Enable eBay API writes" in onboarding.data
    assert b"Log out" in onboarding.data


def test_listings_page_rejects_a_shop_outside_the_session(tmp_path):
    app, _ = _app(tmp_path)
    client = app.test_client()
    client.post(
        "/api/auth/login",
        json={"email": "seller@example.com", "password": "a-long-test-password"},
        base_url="https://w3line.pro",
    )

    response = client.get("/shops/99/listings", base_url="https://w3line.pro")
    review_response = client.get("/shops/99/review", base_url="https://w3line.pro")
    activity_response = client.get("/shops/99/activity", base_url="https://w3line.pro")
    overview_response = client.get("/shops/99/overview", base_url="https://w3line.pro")
    settings_response = client.get("/shops/99/settings", base_url="https://w3line.pro")
    onboarding_response = client.get("/shops/99/onboarding", base_url="https://w3line.pro")
    sales_response = client.get("/shops/99/sales", base_url="https://w3line.pro")
    sales_categories_response = client.get("/shops/99/sales-categories", base_url="https://w3line.pro")

    assert response.status_code == 403
    assert sales_response.status_code == 403
    assert sales_categories_response.status_code == 403
    assert b"Shop access denied" in response.data
    assert review_response.status_code == 403
    assert activity_response.status_code == 403
    assert overview_response.status_code == 403
    assert settings_response.status_code == 403
    assert onboarding_response.status_code == 403
