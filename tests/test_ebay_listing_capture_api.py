import json
import sqlite3

from flask import Flask

from projects.seller_workspace.services.ebay.listing.amazon_source import sanitize_source_html
from projects.seller_workspace.services.ebay.listing.capture_api import (
    MAX_CAPTURE_HTML_BYTES,
    MAX_SOURCE_PREFLIGHT_URLS,
    init_app,
)
from projects.seller_workspace.services.ebay.listing.schema import SOURCE_CAPTURE_OWNERSHIP_SCHEMA, SOURCE_CAPTURE_SCHEMA
from projects.seller_workspace.services.ebay.listing_economics import get_product_draft_advertising_rate
from projects.seller_workspace.services.ebay.listing_history import initialize_listing_history
from projects.seller_workspace.services.ebay.listing_series import register_listing_series_member
from projects.seller_workspace.services.ebay.supplier_product_guard import activate_policy_block
from projects.seller_workspace.tests.sqlite_test_support import ensure_core_parent_tables


def _app(tmp_path):
    database = tmp_path / "capture.db"
    ensure_core_parent_tables(database, shop_ids=(1, 11))
    with sqlite3.connect(database) as conn:
        conn.executescript(
            "CREATE TABLE shopParameters (shopId INTEGER PRIMARY KEY, token TEXT NOT NULL);"
            + SOURCE_CAPTURE_SCHEMA
            + SOURCE_CAPTURE_OWNERSHIP_SCHEMA
        )
        conn.execute("INSERT INTO shopParameters VALUES (1, 'shop-one-secret')")
        conn.execute("INSERT INTO shopParameters VALUES (11, 'shop-eleven-secret')")
    app = Flask(__name__)
    app.config.update(TESTING=True, EBAY_LISTING_DATABASE=str(database))
    init_app(app)
    return app, database


def _amazon_html():
    return """
    <!doctype html><html><head>
      <style>.hidden { display: none }</style><script>window.secret = 'not persisted';</script>
    </head><body onload="track()">
      <span id="productTitle">Test floor mat</span>
      <a id="bylineInfo">Visit the Acme Store</a>
      <div id="productDescription">A durable mat.</div>
      <table id="productOverview_feature_div"><tr><th>Colour</th><td>Black</td></tr></table>
      <img id="landingImage" src="https://m.media-amazon.com/images/I/test.jpg"
           onclick="trackImage()">
    </body></html>
    """


def _post(client, *, token="shop-one-secret", shop_id=1, html=None, url=None):
    return client.post(
        "/api/ebay/listing-sources",
        json={
            "shopId": shop_id,
            "url": url or "https://www.amazon.co.uk/dp/B0FXG8GV2B",
            "html": _amazon_html() if html is None else html,
        },
        headers={"Authorization": f"Bearer {token}"},
    )


def test_capture_creates_internal_product_draft_without_fetching(tmp_path):
    app, database = _app(tmp_path)

    response = _post(app.test_client())

    assert response.status_code == 201
    payload = response.get_json()
    assert payload["ok"] is True
    assert payload["shopId"] == 1
    assert payload["productDraftId"] == 1
    assert payload["source"] == {
        "id": "B0FXG8GV2B",
        "imageCount": 1,
        "videoCount": 0,
        "provider": "amazon",
        "providerLabel": "Amazon",
        "title": "Test floor mat",
        "type": "amazon",
        "url": "https://www.amazon.co.uk/dp/B0FXG8GV2B",
    }
    assert payload["sanitization"]["removedElements"] == 2
    assert payload["sanitization"]["removedAttributes"] == 2
    assert payload["nextStep"] == "CATEGORY"
    assert response.headers["Access-Control-Allow-Origin"] == "*"
    assert response.headers["Access-Control-Expose-Headers"] == "Server-Timing"
    assert response.headers["Server-Timing"].startswith("app;dur=")

    with sqlite3.connect(database) as conn:
        raw_json = conn.execute("SELECT rawPayloadJson FROM ebaySourceCaptures").fetchone()[0]
        canonical_json = conn.execute("SELECT canonicalPayloadJson FROM ebayProductDrafts").fetchone()[0]
        owner = conn.execute("SELECT productDraftId, shopId FROM ebayProductDraftOwners").fetchone()
    raw = json.loads(raw_json)
    canonical = json.loads(canonical_json)
    assert "html" not in raw
    assert "window.secret" not in raw_json
    assert raw["cleaned_html_bytes"] < raw["html_bytes"]
    assert canonical["facts"]["Colour"] == "Black"
    assert owner == (1, 1)


def test_restore_description_endpoint_is_authenticated_and_declares_no_ai(
    tmp_path, monkeypatch
):
    app, _database = _app(tmp_path)
    observed = {}

    def restore(shop_id, listing_ref, product_draft_id, **kwargs):
        observed.update(
            shop_id=shop_id,
            listing_ref=listing_ref,
            product_draft_id=product_draft_id,
        )
        return {
            "ok": True,
            "aiUsed": False,
            "ebayId": str(listing_ref),
            "template": "vevor_supplier_v1",
        }

    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.listing.capture_api.restore_supplier_description_without_ai",
        restore,
    )
    client = app.test_client()
    unauthorized = client.post(
        "/api/ebay/listing-regeneration/restore-description",
        json={"shopId": 1, "ebayId": "398339327597", "productDraftId": 7},
    )
    assert unauthorized.status_code == 401

    response = client.post(
        "/api/ebay/listing-regeneration/restore-description",
        json={"shopId": 1, "ebayId": "398339327597", "productDraftId": 7},
        headers={"Authorization": "Bearer shop-one-secret"},
    )

    assert response.status_code == 200
    assert response.get_json()["aiUsed"] is False
    assert observed == {
        "shop_id": 1,
        "listing_ref": "398339327597",
        "product_draft_id": 7,
    }


def test_capture_captcha_alert_carries_extension_network_context(tmp_path, monkeypatch):
    app, _database = _app(tmp_path)
    app.config["CAPTCHA_ALERT_EMAIL_ENABLED"] = True
    alerts = []
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.listing.capture_api.notify_captcha_detected",
        lambda **kwargs: alerts.append(kwargs),
    )
    challenge = """
    <html><head><title>Human Verification</title></head><body>
      <div id="captcha-container"></div>
      <script>window.gokuProps = {}; CaptchaScript.renderCaptcha();</script>
      <script src="https://x.captcha.awswaf.com/captcha.js"></script>
    </body></html>
    """
    response = app.test_client().post(
        "/api/ebay/listing-sources",
        json={
            "shopId": 1,
            "workerId": "capture-worker-1",
            "url": "https://www.vevor.co.uk/category/product-p_010992801449",
            "html": challenge,
        },
        headers={
            "Authorization": "Bearer shop-one-secret",
            "Origin": "chrome-extension://capture-extension",
            "User-Agent": "Mozilla/5.0 Chrome/140.0",
            "X-Forwarded-For": "203.0.113.17",
        },
        environ_overrides={"REMOTE_ADDR": "127.0.0.1"},
    )

    assert response.status_code == 422
    assert "CAPTCHA" in response.get_json()["error"]
    assert len(alerts) == 1
    assert alerts[0]["source"] == "chrome_listing_capture"
    assert alerts[0]["worker_id"] == "capture-worker-1"
    assert alerts[0]["client_context"]["clientIp"] == "203.0.113.17"


def test_capture_ignores_non_media_https_video_urls(tmp_path):
    app, database = _app(tmp_path)
    response = app.test_client().post(
        "/api/ebay/listing-sources",
        json={
            "shopId": 1,
            "url": "https://www.amazon.de/gp/aw/d/B0F95TFMSY",
            "html": _amazon_html(),
            "videoUrls": [
                "https://www.amazon.de/gp/aw/d/B0F95TFMSY",
                "https://m.media-amazon.com/images/G/03/kindle/journeys/OH7DIM2Bk4tB2B0cXOd1798NXuQ0zsoNydMVbg8hC2gJc3D/OTM0OWI3YjEt",
                "https://m.media-amazon.com/images/S/video/main.m3u8",
                "https://m.media-amazon.com/images/I/not-a-video.jpg",
                "https://example.com/not-a-video.jpg",
            ],
        },
        headers={"Authorization": "Bearer shop-one-secret"},
    )

    assert response.status_code == 201
    payload = response.get_json()
    assert payload["source"]["id"] == "B0F95TFMSY"
    assert payload["source"]["url"] == "https://www.amazon.de/dp/B0F95TFMSY"
    assert payload["source"]["videoCount"] == 2
    with sqlite3.connect(database) as conn:
        canonical = json.loads(
            conn.execute("SELECT canonicalPayloadJson FROM ebayProductDrafts").fetchone()[0]
        )
    assert canonical["videos"] == [
        "https://m.media-amazon.com/images/G/03/kindle/journeys/OH7DIM2Bk4tB2B0cXOd1798NXuQ0zsoNydMVbg8hC2gJc3D/OTM0OWI3YjEt",
        "https://m.media-amazon.com/images/S/video/main.m3u8",
    ]


def test_capture_requires_matching_shop_token(tmp_path):
    app, _ = _app(tmp_path)
    client = app.test_client()

    assert _post(client, token="wrong").status_code == 401
    assert _post(client, token="shop-eleven-secret", shop_id=1).status_code == 401
    assert _post(client, token="shop-eleven-secret", shop_id=11).status_code == 201


def test_capture_rejects_bad_payload_captcha_and_oversized_html(tmp_path):
    app, _ = _app(tmp_path)
    client = app.test_client()
    headers = {"Authorization": "Bearer shop-one-secret"}

    assert client.post("/api/ebay/listing-sources", data="bad").status_code == 400
    assert client.post("/api/ebay/listing-sources", json={"shopId": 1}, headers=headers).status_code == 400
    captcha = "<html><title>Robot Check</title>Enter the characters you see below</html>"
    assert _post(client, html=captcha).status_code == 422
    assert _post(client, html="x" * (MAX_CAPTURE_HTML_BYTES + 1)).status_code == 413


def test_capture_rejects_non_whitelisted_domain_before_adaptation(tmp_path):
    app, _ = _app(tmp_path)

    response = _post(
        app.test_client(),
        url="https://supplier.example/product/1",
        html="<h1>Apparently valid product</h1>",
    )

    assert response.status_code == 422
    assert "not allowed" in response.get_json()["error"]


def test_capture_routes_whitelisted_vevor_page_to_vevor_adapter(tmp_path):
    app, _ = _app(tmp_path)
    html = """
    <html><head>
      <meta property="og:title" content="VEVOR Workshop Cart">
      <meta property="og:description" content="A steel workshop cart.">
      <meta property="og:image" content="https://img.vevorstatic.com/cart.jpg">
    </head><body><h1>VEVOR Workshop Cart</h1></body></html>
    """

    response = _post(
        app.test_client(),
        url="https://www.vevor.co.uk/tool-carts-c_10000/workshop-cart-p_010149505779?utm_source=test",
        html=html,
    )

    assert response.status_code == 201
    source = response.get_json()["source"]
    assert source["provider"] == "vevor"
    assert source["providerLabel"] == "VEVOR"
    assert source["id"] == "010149505779"
    assert source["url"] == (
        "https://www.vevor.co.uk/tool-carts-c_10000/workshop-cart-p_010149505779"
    )


def test_supplier_product_preflight_and_capture_enforce_global_policy_block(tmp_path):
    app, database = _app(tmp_path)
    url = "https://www.vevor.co.uk/tool-carts-c_10000/workshop-cart-p_010149505779"
    activate_policy_block(
        source_type="vevor", source_id="010149505779", shop_id=1,
        marketplace_id="EBAY_DE", ebay_id="398000000001", policy_id="25097",
        policy_text="Product safety policy", source="test", database=database,
    )
    client = app.test_client()
    preflight = client.post(
        "/api/ebay/listing-sources/preflight",
        json={"shopId": 11, "marketplaceId": "EBAY_GB", "urls": [url]},
        headers={"Authorization": "Bearer shop-eleven-secret"},
    )
    assert preflight.status_code == 200
    assert preflight.get_json()["items"][0]["decision"] == "BLOCK_POLICY"
    destination = preflight.get_json()["items"][0]["destinationStatus"]
    assert destination["kind"] == "ebay_policy_violation"
    assert destination["active"] is True
    assert destination["scope"] == "all_internal_shops"
    response = _post(
        client, token="shop-eleven-secret", shop_id=11, url=url,
        html="""<html><head><meta property="og:title" content="VEVOR Cart">
        <meta property="og:image" content="https://img.vevorstatic.com/cart.jpg"></head>
        <body><h1>VEVOR Cart</h1></body></html>""",
    )
    assert response.status_code == 409
    assert response.get_json()["code"] == "supplier_product_policy_blocked"


def test_supplier_product_preflight_accepts_500_urls_and_rejects_501(tmp_path):
    app, _ = _app(tmp_path)
    client = app.test_client()
    headers = {"Authorization": "Bearer shop-one-secret"}
    urls = [f"https://www.amazon.de/dp/B{number:09d}" for number in range(MAX_SOURCE_PREFLIGHT_URLS)]

    accepted = client.post(
        "/api/ebay/listing-sources/preflight",
        json={"shopId": 1, "marketplaceId": "EBAY_DE", "urls": urls},
        headers=headers,
    )
    assert accepted.status_code == 200
    assert len(accepted.get_json()["items"]) == 500

    rejected = client.post(
        "/api/ebay/listing-sources/preflight",
        json={"shopId": 1, "marketplaceId": "EBAY_DE", "urls": urls + ["https://www.amazon.de/dp/B999999999"]},
        headers=headers,
    )
    assert rejected.status_code == 400
    assert "500" in rejected.get_json()["error"]


def test_capture_requires_confirmation_for_a_normal_previous_removal(tmp_path):
    app, database = _app(tmp_path)
    initialize_listing_history(database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            """INSERT INTO ebayListingHistory (
                   shopId, ebayId, state, reasonCode, reasonText, marketplaceId,
                   sourceType, sourceId, occurredAt
               ) VALUES (1, '398000000001', 'manual_ended', 'CostTooHigh',
                         'Cost too high', 'EBAY_DE', 'vevor', '10149505779', 100)"""
        )
    url = "https://www.vevor.co.uk/tool-carts-c_10000/workshop-cart-p_010149505779"
    html = """<html><head><meta property="og:title" content="VEVOR Cart">
      <meta property="og:image" content="https://img.vevorstatic.com/cart.jpg"></head>
      <body><h1>VEVOR Cart</h1></body></html>"""
    denied = _post(app.test_client(), url=url, html=html)
    assert denied.status_code == 409
    assert denied.get_json()["code"] == "supplier_product_readd_confirmation_required"
    preflight = app.test_client().post(
        "/api/ebay/listing-sources/preflight",
        json={"shopId": 1, "marketplaceId": "EBAY_DE", "urls": [url]},
        headers={"Authorization": "Bearer shop-one-secret"},
    )
    destination = preflight.get_json()["items"][0]["destinationStatus"]
    assert destination == {
        "active": False,
        "ebayId": "398000000001",
        "kind": "manual_removal",
        "label": "Retiré manuellement",
        "marketplaceId": "EBAY_DE",
        "occurredAt": 100,
        "reasonCode": "CostTooHigh",
        "reasonText": "Cost too high",
        "scope": "destination",
        "shopId": 1,
    }
    allowed = app.test_client().post(
        "/api/ebay/listing-sources",
        json={"shopId": 1, "url": url, "html": html, "readdConfirmed": True},
        headers={"Authorization": "Bearer shop-one-secret"},
    )
    assert allowed.status_code == 201


def test_republished_listing_replaces_manual_removal_badge_with_current_item_id(tmp_path):
    app, database = _app(tmp_path)
    initialize_listing_history(database)
    with sqlite3.connect(database) as conn:
        conn.execute(
            """INSERT INTO ebayListingHistory (
                   shopId, ebayId, state, reasonCode, reasonText, marketplaceId,
                   productId, sourceType, sourceId, occurredAt
               ) VALUES (1, '111', 'manual_ended', 'NotAvailable',
                         'Items are no longer available', 'EBAY_FR', 42,
                         'vevor', '10422782136', 100)"""
        )
    register_listing_series_member(
        1,
        "111",
        product_id=42,
        marketplace_id="EBAY_FR",
        ended_at=100,
        now=100,
        database=database,
    )
    register_listing_series_member(
        1,
        "222",
        product_id=42,
        marketplace_id="EBAY_FR",
        predecessor_ebay_id="111",
        now=200,
        database=database,
    )

    response = app.test_client().post(
        "/api/ebay/listing-sources/preflight",
        json={
            "shopId": 1,
            "marketplaceId": "EBAY_FR",
            "urls": [
                "https://www.vevor.fr/yourte-c_45129/"
                "vevor-tente-yourte-p_010422782136"
            ],
        },
        headers={"Authorization": "Bearer shop-one-secret"},
    )

    destination = response.get_json()["items"][0]["destinationStatus"]
    assert destination["active"] is True
    assert destination["label"] == "Dans le shop"
    assert destination["ebayId"] == "222"


def test_capture_reuses_duplicate_url_ignoring_query_for_the_same_shop(tmp_path):
    app, _ = _app(tmp_path)
    client = app.test_client()

    first = _post(
        client,
        url="https://www.amazon.co.uk/dp/B0FXG8GV2B?psc=1&utm_source=ads",
    )
    duplicate = _post(client)
    other_shop = _post(client, token="shop-eleven-secret", shop_id=11)

    assert first.status_code == 201
    assert first.get_json()["source"]["url"] == "https://www.amazon.co.uk/dp/B0FXG8GV2B"
    assert duplicate.status_code == 200
    payload = duplicate.get_json()
    assert payload["ok"] is True
    assert payload["reused"] is True
    assert payload["productDraftId"] == first.get_json()["productDraftId"]
    assert payload["nextStep"] == "CATEGORY"
    assert other_shop.status_code == 201


def test_capture_extracts_vevor_mp4_from_html_without_video_urls_array(tmp_path):
    app, database = _app(tmp_path)
    html = """
    <html><head>
      <meta property="og:title" content="VEVOR Sprayer">
      <meta property="og:image" content="https://img.vevorstatic.com/sprayer.jpg">
    </head><body>
      <h1>VEVOR Sprayer</h1>
      <script>window.AGGIMAGEANDVIDEOLIST = [
        {"type":"video","video":"https://vevor-bmp-prm.vevor.com/product/BBSPPPPE416L4EAKO/small/battery-powered-sprayer-tvc2.mp4"}
      ];</script>
    </body></html>
    """

    response = _post(
        app.test_client(),
        url="https://www.vevor.de/batteriebetriebenes-spruehgeraet-c_12016/sprayer-p_010348454206",
        html=html,
    )

    assert response.status_code == 201
    assert response.get_json()["source"]["videoCount"] == 1
    with sqlite3.connect(database) as conn:
        canonical = json.loads(
            conn.execute("SELECT canonicalPayloadJson FROM ebayProductDrafts").fetchone()[0]
        )
    assert canonical["videos"] == [
        "https://vevor-bmp-prm.vevor.com/product/BBSPPPPE416L4EAKO/small/battery-powered-sprayer-tvc2.mp4"
    ]


def test_capture_preflight_allows_chrome_extension_request(tmp_path):
    app, _ = _app(tmp_path)

    response = app.test_client().options(
        "/api/ebay/listing-sources",
        headers={"Origin": "chrome-extension://example"},
    )

    assert response.status_code == 204
    assert response.headers["Access-Control-Allow-Origin"] == "*"
    assert "Authorization" in response.headers["Access-Control-Allow-Headers"]


def test_sanitizer_removes_executable_markup_and_inline_handlers():
    result = sanitize_source_html('<main style="color:red" onclick="run()"><script>run()</script><p>Product</p></main>')

    assert "script" not in result.html
    assert "onclick" not in result.html
    assert "style=" not in result.html
    assert "Product" in result.html
    assert result.removed_elements == 1
    assert result.removed_attributes == 2


def test_capture_ignores_an_extension_advertising_rate(tmp_path):
    app, database = _app(tmp_path)
    response = app.test_client().post(
        "/api/ebay/listing-sources",
        json={
            "shopId": 1,
            "url": "https://www.amazon.co.uk/dp/B0FXG8GV2B",
            "html": _amazon_html(),
            "advertisingRate": 4.5,
        },
        headers={"Authorization": "Bearer shop-one-secret"},
    )

    assert response.status_code == 201
    assert response.get_json()["advertisingRate"] is None
    assert get_product_draft_advertising_rate(
        1, response.get_json()["productDraftId"], database=database
    ) is None


def test_known_sources_endpoint_lists_listings_not_incomplete_captures(tmp_path):
    app, database = _app(tmp_path)
    client = app.test_client()
    headers = {"Authorization": "Bearer shop-one-secret"}
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE catalogs (id INTEGER PRIMARY KEY, shopId INTEGER);
            CREATE TABLE products (id INTEGER PRIMARY KEY, url TEXT);
            CREATE TABLE catalogProduct (catalogId INTEGER, productId INTEGER);
            CREATE TABLE listings (shopId INTEGER, productId INTEGER);
            INSERT INTO catalogs VALUES (1, 1);
            INSERT INTO products VALUES (1, 'https://www.vevor.fr/cart-p_010149505779.html?utm=1');
            INSERT INTO catalogProduct VALUES (1, 1);
            INSERT INTO listings VALUES (1, 1);
            """
        )

    captured = _post(client)
    known = client.post(
        "/api/ebay/listing-sources/known",
        json={"shopId": 1},
        headers=headers,
    )
    other = client.post(
        "/api/ebay/listing-sources/known",
        json={"shopId": 11},
        headers={"Authorization": "Bearer shop-eleven-secret"},
    )
    denied = client.post(
        "/api/ebay/listing-sources/known",
        json={"shopId": 1},
        headers={"Authorization": "Bearer shop-eleven-secret"},
    )

    assert captured.status_code == 201
    assert known.status_code == 200
    assert set(known.get_json()["keys"]) == {
        "vevor:010149505779",
        "vevor:10149505779",
    }
    assert "amazon:B0FXG8GV2B" not in known.get_json()["keys"]
    assert other.status_code == 200
    assert other.get_json()["keys"] == []
    assert denied.status_code == 401
    preflight = client.options(
        "/api/ebay/listing-sources/known",
        headers={"Origin": "chrome-extension://example"},
    )
    assert preflight.status_code == 204
    assert preflight.headers["Access-Control-Allow-Origin"] == "*"


def test_known_sources_are_scoped_to_selected_marketplace(tmp_path):
    app, database = _app(tmp_path)
    client = app.test_client()
    headers = {"Authorization": "Bearer shop-one-secret"}
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE products (id INTEGER PRIMARY KEY, url TEXT);
            CREATE TABLE listings (shopId INTEGER, productId INTEGER, ebayId TEXT);
            CREATE TABLE ebayListingRoutes (
                shopId INTEGER NOT NULL,
                ebayId TEXT NOT NULL,
                marketplaceId TEXT NOT NULL,
                apiModel TEXT NOT NULL,
                PRIMARY KEY (shopId, ebayId)
            );
            INSERT INTO products VALUES (1, 'https://www.vevor.de/cart-p_010149505779.html');
            INSERT INTO listings VALUES (1, 1, '395000000001');
            INSERT INTO ebayListingRoutes VALUES (1, '395000000001', 'EBAY_DE', 'inventory');
            """
        )

    german = client.post(
        "/api/ebay/listing-sources/known",
        json={"shopId": 1, "marketplaceId": "EBAY_DE"},
        headers=headers,
    )
    french = client.post(
        "/api/ebay/listing-sources/known",
        json={"shopId": 1, "marketplaceId": "EBAY_FR"},
        headers=headers,
    )

    assert german.status_code == 200
    assert set(german.get_json()["keys"]) == {
        "vevor:010149505779",
        "vevor:10149505779",
    }
    assert german.get_json()["otherMarketplaces"] == {}
    assert french.status_code == 200
    assert french.get_json()["keys"] == []
    assert french.get_json()["otherMarketplaces"] == {
        "vevor:010149505779": ["EBAY_DE"],
        "vevor:10149505779": ["EBAY_DE"],
    }


def test_known_sources_include_sibling_shops_owned_by_same_web_user(tmp_path):
    app, database = _app(tmp_path)
    client = app.test_client()
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE webUserShops (
                userId INTEGER NOT NULL,
                shopId INTEGER NOT NULL,
                PRIMARY KEY (userId, shopId)
            );
            CREATE TABLE products (id INTEGER PRIMARY KEY, url TEXT);
            CREATE TABLE listings (shopId INTEGER, productId INTEGER, ebayId TEXT);
            CREATE TABLE ebayListingRoutes (
                shopId INTEGER NOT NULL,
                ebayId TEXT NOT NULL,
                marketplaceId TEXT NOT NULL,
                apiModel TEXT NOT NULL,
                PRIMARY KEY (shopId, ebayId)
            );
            INSERT INTO webUserShops VALUES (7, 1), (7, 11);
            INSERT INTO products VALUES (1, 'https://www.vevor.de/cart-p_010149505779.html');
            INSERT INTO listings VALUES (1, 1, '395000000001');
            INSERT INTO ebayListingRoutes VALUES (1, '395000000001', 'EBAY_DE', 'inventory');
            """
        )

    response = client.post(
        "/api/ebay/listing-sources/known",
        json={"shopId": 11, "marketplaceId": "EBAY_DE"},
        headers={"Authorization": "Bearer shop-eleven-secret"},
    )

    assert response.status_code == 200
    assert set(response.get_json()["keys"]) == {
        "vevor:010149505779",
        "vevor:10149505779",
    }
