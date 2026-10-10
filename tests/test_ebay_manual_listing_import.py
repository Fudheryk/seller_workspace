import io
import sqlite3

import pytest
from flask import Flask

from projects.seller_workspace.services.ebay.manual_listing_import import (
    ManualListingImportError,
    import_seller_hub_listings,
    list_manual_shop_listings,
    parse_seller_hub_csv,
)
from projects.seller_workspace.services.ebay.discovered_listings import get_discovered_listing
from projects.seller_workspace.services.ebay.shop_mode import configure_shop_integration_mode
from projects.seller_workspace.services.ebay.shop_overview_api import init_app
from projects.seller_workspace.services.ebay.review_queue import ReviewFinding, sync_review_findings

HEADERS = (
    "Item number;Title;Variation details;Custom label (SKU);Available quantity;"
    "Format;Currency;Start price;Current price;Listing site;"
    "eBay category 1 name;eBay category 1 number\n"
)


def _csv(site="FR", variation="", item="395678371750"):
    return (
        HEADERS
        + f'"{item}";"Produit test";"{variation}";;"1";"FIXED_PRICE";'
          f'"EUR";75.0;75.0;"{site}";"Balais";"260133"\n'
    ).encode()


def _database(tmp_path):
    path = tmp_path / "manual-import.db"
    with sqlite3.connect(path) as conn:
        conn.executescript(
            """
            CREATE TABLE shops (id INTEGER PRIMARY KEY);
            CREATE TABLE shopParameters (shopId INTEGER PRIMARY KEY, token TEXT);
            CREATE TABLE listings (shopId INTEGER, productId INTEGER, ebayId TEXT);
            INSERT INTO shops VALUES (1);
            INSERT INTO shopParameters VALUES (1, 'secret');
            INSERT INTO listings VALUES (1, 42, '395678371750');
            """
        )
    return path


def test_parser_accepts_one_marketplace_and_normalizes_values():
    listing = parse_seller_hub_csv(_csv(), "EBAY_FR")[0]
    assert listing.ebay_id == "395678371750"
    assert listing.current_price == "75.0"
    assert listing.available_quantity == 1


@pytest.mark.parametrize(
    "content, marketplace, message",
    [
        (_csv(site="DE"), "EBAY_FR", "does not belong"),
        (_csv(variation="Size=XL"), "EBAY_FR", "variation listings are not supported"),
        (b"Item number;Title\n1;Test\n", "EBAY_FR", "missing Seller Hub CSV headers"),
    ],
)
def test_parser_rejects_ambiguous_or_unsupported_files(content, marketplace, message):
    with pytest.raises(ManualListingImportError, match=message):
        parse_seller_hub_csv(content, marketplace)


def test_import_is_idempotent_and_links_only_known_internal_listing(tmp_path):
    database = _database(tmp_path)
    first = import_seller_hub_listings(1, "EBAY_FR", _csv(), database=database)
    second = import_seller_hub_listings(1, "EBAY_FR", _csv(), database=database)
    assert (first.inserted, first.updated, first.linked) == (1, 0, 1)
    assert (second.inserted, second.updated, second.linked) == (0, 1, 1)
    assert list_manual_shop_listings(1, database=database)[0]["productId"] == 42
    discovered = get_discovered_listing(1, "395678371750", database=database)
    assert discovered is not None
    assert discovered.marketplace_id == "EBAY_FR"
    assert discovered.product_id == 42
    assert discovered.link_status == "linked"
    assert discovered.seen_via_csv is True


def test_import_endpoint_requires_manual_mode_and_marketplace(tmp_path):
    database = _database(tmp_path)
    configure_shop_integration_mode(1, "manual_csv", database=database)
    app = Flask(__name__)
    app.config.update(TESTING=True, EBAY_LISTING_DATABASE=str(database))
    init_app(app)
    response = app.test_client().post(
        "/api/shops/manual-listings/import",
        data={
            "shopId": "1",
            "marketplaceId": "EBAY_FR",
            "file": (io.BytesIO(_csv()), "seller-hub.csv"),
        },
        headers={"Authorization": "Bearer secret"},
    )
    assert response.status_code == 201
    assert response.get_json()["linked"] == 1

    listings = app.test_client().post(
        "/api/shops/listings",
        json={"shopId": 1, "marketplaceId": "EBAY_FR", "search": "Produit"},
        headers={"Authorization": "Bearer secret"},
    )
    assert listings.status_code == 200
    listing_payload = listings.get_json()
    assert listing_payload["pagination"] == {
        "limit": 50, "offset": 0, "total": 1, "hasMore": False
    }
    assert listing_payload["listings"][0]["ebayId"] == "395678371750"
    assert listing_payload["listings"][0]["seenViaCsv"] is True

    configure_shop_integration_mode(1, "api", database=database)
    rejected = app.test_client().post(
        "/api/shops/manual-listings/import",
        data={
            "shopId": "1",
            "marketplaceId": "EBAY_FR",
            "file": (io.BytesIO(_csv()), "seller-hub.csv"),
        },
        headers={"Authorization": "Bearer secret"},
    )
    assert rejected.status_code == 409


def test_listings_endpoint_validates_credentials_and_filters(tmp_path):
    database = _database(tmp_path)
    app = Flask(__name__)
    app.config.update(TESTING=True, EBAY_LISTING_DATABASE=str(database))
    init_app(app)
    client = app.test_client()
    unauthorized = client.post(
        "/api/shops/listings",
        json={"shopId": 1},
        headers={"Authorization": "Bearer wrong"},
    )
    assert unauthorized.status_code == 401
    invalid = client.post(
        "/api/shops/listings",
        json={"shopId": 1, "marketplaceId": "EBAY_CA"},
        headers={"Authorization": "Bearer secret"},
    )
    assert invalid.status_code == 400


def test_review_endpoint_exposes_open_items_for_authenticated_shop(tmp_path):
    database = _database(tmp_path)
    sync_review_findings(
        1,
        "api_migration",
        [ReviewFinding("missing_from_api", "123", "Annonce absente", "EBAY_FR")],
        database=database,
    )
    app = Flask(__name__)
    app.config.update(TESTING=True, EBAY_LISTING_DATABASE=str(database))
    init_app(app)

    response = app.test_client().post(
        "/api/shops/review",
        json={"shopId": 1, "source": "api_migration"},
        headers={"Authorization": "Bearer secret"},
    )

    assert response.status_code == 200
    payload = response.get_json()
    assert payload["pagination"]["total"] == 1
    assert payload["reviewItems"][0]["subjectId"] == "123"
    assert payload["reviewItems"][0]["severity"] == "blocking"
