import sqlite3
from xml.etree import ElementTree

from flask import Flask

from projects.seller_workspace.services.ebay.client import EbayClient, EbayListingContent
from projects.seller_workspace.services.ebay.config import EbayConfig
from projects.seller_workspace.services.ebay.discovered_listings import DISCOVERED_LISTINGS_SCHEMA
from projects.seller_workspace.services.ebay.listing.capture_api import init_app as init_capture
from projects.seller_workspace.services.ebay.listing.listing_regeneration import (
    apply_listing_content_revision,
    list_oldest_regenerable_listings,
    merge_inventory_revision,
    parse_listing_identity,
    peek_listing_for_regeneration,
    record_listing_regeneration,
    resolve_listing_for_regeneration,
)
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing.publisher import PublicationDryRun
from projects.seller_workspace.services.ebay.listing.schema import SOURCE_CAPTURE_OWNERSHIP_SCHEMA, SOURCE_CAPTURE_SCHEMA
from projects.seller_workspace.services.ebay.listing.url_identity import parse_ebay_listing_url
from projects.seller_workspace.tests.sqlite_test_support import ensure_core_parent_tables

NS = "urn:ebay:apis:eBLBaseComponents"


def test_parse_ebay_listing_urls_for_supported_marketplaces():
    assert parse_ebay_listing_url("https://www.ebay.fr/itm/398339327597") == ("EBAY_FR", "398339327597")
    assert parse_ebay_listing_url("https://www.ebay.de/itm/tapis/395678373177?hash=abc") == (
        "EBAY_DE",
        "395678373177",
    )
    assert parse_ebay_listing_url("https://m.ebay.co.uk/itm/123456789012") == ("EBAY_GB", "123456789012")
    assert parse_ebay_listing_url("www.ebay.com/itm/111222333444") == ("EBAY_US", "111222333444")
    assert parse_ebay_listing_url("https://www.amazon.de/dp/B0F95TFMSY") is None
    assert parse_listing_identity("398339327597") == (None, "398339327597")


class FakeLive:
    def get_listing_content(self, item_id):
        return EbayListingContent(
            item_id=str(item_id),
            title="Live title",
            description_html="<p>Old HTML</p>",
            description_text="Old HTML",
            category_id="259090",
            category_name="Tapis",
            sku="w3-1-ebay-fr-abc",
            images=("https://i.ebayimg.com/images/g/live/s-l1600.jpg",),
            aspects=(("Marque", "VEVOR"),),
        )


def _shop_db(tmp_path):
    database = tmp_path / "regen.db"
    ensure_core_parent_tables(database, shop_ids=(1, 11))
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE shopParameters (shopId INTEGER PRIMARY KEY, token TEXT NOT NULL);
            CREATE TABLE products (
                id INTEGER PRIMARY KEY, url TEXT, title TEXT, reference TEXT
            );
            CREATE TABLE listings (shopId INTEGER, productId INTEGER, ebayId TEXT);
            """
            + DISCOVERED_LISTINGS_SCHEMA
            + SOURCE_CAPTURE_SCHEMA
            + SOURCE_CAPTURE_OWNERSHIP_SCHEMA
        )
        conn.execute("INSERT INTO shopParameters VALUES (1, 'shop-one-secret')")
        conn.execute(
            "INSERT INTO products VALUES (9, 'https://www.amazon.fr/dp/B0FXG8GV2B', 'Tapis source', 'B0FXG8GV2B')"
        )
        conn.execute("INSERT INTO listings VALUES (1, 9, '398339327597')")
        conn.execute(
            """
            INSERT INTO ebayDiscoveredListings (
                shopId, ebayId, marketplaceId, title, categoryId, categoryName, linkStatus, remoteState
            ) VALUES (1, '398339327597', 'EBAY_FR', 'Tapis live', '259090', 'Tapis', 'linked', 'active')
            """
        )
    return database


def test_resolve_uses_first_attached_supplier_and_live_listing(tmp_path):
    database = _shop_db(tmp_path)

    resolved = resolve_listing_for_regeneration(
        1,
        "https://www.ebay.fr/itm/398339327597",
        database=database,
        trading_client=FakeLive(),
    )

    assert resolved.ebay_id == "398339327597"
    assert resolved.marketplace_id == "EBAY_FR"
    assert resolved.source_url == "https://www.amazon.fr/dp/B0FXG8GV2B"
    assert resolved.product_id == 9
    assert resolved.current["title"] == "Live title"
    assert resolved.category_id == "259090"



def test_regeneration_refuses_ended_or_protected_listing(tmp_path):
    database = _shop_db(tmp_path)

    with sqlite3.connect(database) as conn:
        conn.execute(
            "UPDATE ebayDiscoveredListings SET remoteState='ended' WHERE shopId=1 AND ebayId=?",
            ("398339327597",),
        )

    try:
        resolve_listing_for_regeneration(
            1, "398339327597", database=database, trading_client=FakeLive()
        )
        raise AssertionError("expected ListingContractError")
    except ListingContractError as exc:
        assert "regeneration is blocked" in str(exc)

    with sqlite3.connect(database) as conn:
        conn.execute(
            "UPDATE ebayDiscoveredListings SET remoteState='active' WHERE shopId=1 AND ebayId=?",
            ("398339327597",),
        )

    from projects.seller_workspace.services.ebay.listing_protection import (
        POLICY_VIOLATION,
        protect_listing,
    )

    protect_listing(
        1,
        "398339327597",
        POLICY_VIOLATION,
        source="test",
        details={"restrictionSubstatus": "removed", "adminEnded": True},
        database=database,
    )

    try:
        resolve_listing_for_regeneration(
            1, "398339327597", database=database, trading_client=FakeLive()
        )
        raise AssertionError("expected ListingContractError")
    except ListingContractError as exc:
        assert "regeneration is blocked" in str(exc)

def test_resolve_without_supplier_is_refused(tmp_path):
    database = _shop_db(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.execute("DELETE FROM listings")

    try:
        resolve_listing_for_regeneration(1, "398339327597", database=database, trading_client=FakeLive())
        raise AssertionError("expected ListingContractError")
    except ListingContractError as exc:
        assert "no attached supplier" in str(exc)


def test_peek_listing_is_owned_without_live_ebay_call(tmp_path):
    database = _shop_db(tmp_path)

    peeked = peek_listing_for_regeneration(
        1,
        "https://www.ebay.de/itm/398339327597",
        database=database,
    )

    assert peeked["ebayId"] == "398339327597"
    assert peeked["marketplaceId"] == "EBAY_FR"
    assert peeked["sourceUrl"] == "https://www.amazon.fr/dp/B0FXG8GV2B"
    assert peeked["listingUrl"] == "https://www.ebay.fr/itm/398339327597"


def test_peek_listing_is_not_owned_without_supplier(tmp_path):
    database = _shop_db(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.execute("DELETE FROM listings")

    assert peek_listing_for_regeneration(1, "398339327597", database=database) is None


def test_peek_listing_api_returns_owned_flag(tmp_path):
    database = _shop_db(tmp_path)
    app = Flask(__name__)
    app.config.update(TESTING=True, EBAY_LISTING_DATABASE=str(database))
    init_capture(app)
    client = app.test_client()
    headers = {"Authorization": "Bearer shop-one-secret"}

    owned = client.post(
        "/api/ebay/listing-regeneration/peek",
        json={"shopId": 1, "listingUrl": "https://www.ebay.fr/itm/398339327597"},
        headers=headers,
    )
    payload = owned.get_json()
    assert owned.status_code == 200
    assert payload["owned"] is True
    assert payload["ebayId"] == "398339327597"

    missing = client.post(
        "/api/ebay/listing-regeneration/peek",
        json={"shopId": 1, "listingUrl": "https://www.ebay.fr/itm/111111111111"},
        headers=headers,
    )
    assert missing.status_code == 200
    assert missing.get_json()["owned"] is False


def test_merge_inventory_revision_keeps_price_and_quantity():
    dry_run = PublicationDryRun(
        sku="keep-sku",
        inventory_item_payload={
            "product": {"title": "New title", "imageUrls": ["https://i.ebayimg.com/new.jpg"]},
            "condition": "NEW",
        },
        offer_payload={
            "sku": "keep-sku",
            "listingDescription": "<p>New description</p>",
            "availableQuantity": 9,
            "merchantLocationKey": "warehouse-fr",
        },
    )
    item, offer = merge_inventory_revision(
        {"availability": {"shipToLocationQuantity": 4}, "condition": "NEW"},
        {
            "offerId": "off-1",
            "availableQuantity": 4,
            "pricingSummary": {"price": {"value": "29.90", "currency": "EUR"}},
            "listing": {"listingId": "398339327597"},
        },
        dry_run,
    )

    assert item["availability"] == {"shipToLocationQuantity": 4}
    assert item["product"]["title"] == "New title"
    assert offer["availableQuantity"] == 4
    assert offer["pricingSummary"]["price"]["value"] == "29.90"
    assert offer["listingDescription"] == "<p>New description</p>"
    assert offer["merchantLocationKey"] == "warehouse-fr"
    assert "listing" not in offer
    assert offer["sku"] == "keep-sku"


def test_capture_regenerate_does_not_return_409(tmp_path):
    database = _shop_db(tmp_path)
    app = Flask(__name__)
    app.config.update(TESTING=True, EBAY_LISTING_DATABASE=str(database))
    init_capture(app)
    client = app.test_client()
    headers = {"Authorization": "Bearer shop-one-secret"}
    html = """
    <!doctype html><html><body>
      <span id="productTitle">Tapis source</span>
      <img id="landingImage" src="https://m.media-amazon.com/images/I/main.jpg">
    </body></html>
    """
    first = client.post(
        "/api/ebay/listing-sources",
        json={"shopId": 1, "url": "https://www.amazon.fr/dp/B0FXG8GV2B", "html": html, "marketplaceId": "EBAY_FR"},
        headers=headers,
    )
    assert first.status_code == 201

    blocked = client.post(
        "/api/ebay/listing-sources",
        json={"shopId": 1, "url": "https://www.amazon.fr/dp/B0FXG8GV2B", "html": html, "marketplaceId": "EBAY_FR"},
        headers=headers,
    )
    assert blocked.status_code == 409

    regenerated = client.post(
        "/api/ebay/listing-sources",
        json={
            "shopId": 1,
            "url": "https://www.amazon.fr/dp/B0FXG8GV2B",
            "html": html,
            "marketplaceId": "EBAY_FR",
            "purpose": "regenerate",
            "ebayId": "398339327597",
        },
        headers=headers,
    )
    payload = regenerated.get_json()
    assert regenerated.status_code in {200, 201}
    assert payload["purpose"] == "regenerate"
    assert payload["nextStep"] == "FIELDS"
    assert payload["regenerateEbayId"] == "398339327597"


def test_capture_regenerate_does_not_need_a_marketplace_from_the_ui(tmp_path):
    database = _shop_db(tmp_path)
    app = Flask(__name__)
    app.config.update(TESTING=True, EBAY_LISTING_DATABASE=str(database))
    init_capture(app)
    client = app.test_client()
    headers = {"Authorization": "Bearer shop-one-secret"}
    html = """
    <!doctype html><html><body>
      <span id="productTitle">Tapis source</span>
      <img id="landingImage" src="https://m.media-amazon.com/images/I/main.jpg">
    </body></html>
    """
    first = client.post(
        "/api/ebay/listing-sources",
        json={"shopId": 1, "url": "https://www.amazon.fr/dp/B0FXG8GV2B", "html": html, "marketplaceId": "EBAY_FR"},
        headers=headers,
    )
    assert first.status_code == 201

    regenerated = client.post(
        "/api/ebay/listing-sources",
        json={
            "shopId": 1,
            "url": "https://www.amazon.fr/dp/B0FXG8GV2B",
            "html": html,
            "purpose": "regenerate",
            "ebayId": "398339327597",
        },
        headers=headers,
    )
    payload = regenerated.get_json()
    assert regenerated.status_code in {200, 201}
    assert payload["marketplaceId"] == "EBAY_FR"
    assert payload["purpose"] == "regenerate"


def test_get_listing_content_reads_title_description_and_specifics():
    from projects.seller_workspace.tests.test_ebay_client import FakeResponse, FakeSession

    root = ElementTree.Element("GetItemResponse", xmlns=NS)
    ElementTree.SubElement(root, "Ack").text = "Success"
    item = ElementTree.SubElement(root, "Item")
    ElementTree.SubElement(item, "ItemID").text = "398339327597"
    ElementTree.SubElement(item, "Title").text = "Live fan"
    ElementTree.SubElement(item, "Description").text = "<p>Old copy</p>"
    ElementTree.SubElement(item, "SKU").text = "sku-1"
    details = ElementTree.SubElement(item, "ListingDetails")
    ElementTree.SubElement(details, "StartTime").text = "2026-08-30T04:04:38.000Z"
    category = ElementTree.SubElement(item, "PrimaryCategory")
    ElementTree.SubElement(category, "CategoryID").text = "259090"
    ElementTree.SubElement(category, "CategoryName").text = "Tapis"
    pictures = ElementTree.SubElement(item, "PictureDetails")
    ElementTree.SubElement(pictures, "PictureURL").text = "https://i.ebayimg.com/images/g/a/s-l1600.jpg"
    specifics = ElementTree.SubElement(item, "ItemSpecifics")
    entry = ElementTree.SubElement(specifics, "NameValueList")
    ElementTree.SubElement(entry, "Name").text = "Marque"
    ElementTree.SubElement(entry, "Value").text = "VEVOR"
    profiles = ElementTree.SubElement(item, "SellerProfiles")
    payment = ElementTree.SubElement(profiles, "SellerPaymentProfile")
    ElementTree.SubElement(payment, "PaymentProfileID").text = "pay-de"
    shipping = ElementTree.SubElement(profiles, "SellerShippingProfile")
    ElementTree.SubElement(shipping, "ShippingProfileID").text = "ship-de"
    returns = ElementTree.SubElement(profiles, "SellerReturnProfile")
    ElementTree.SubElement(returns, "ReturnProfileID").text = "return-de"
    session = FakeSession([FakeResponse(ElementTree.tostring(root, encoding="utf-8", xml_declaration=True))])
    client = EbayClient(EbayConfig(site_id=71, access_token="token"), session=session)

    content = client.get_listing_content("398339327597")

    assert content.title == "Live fan"
    assert content.start_time == "2026-08-30T04:04:38.000Z"
    assert content.description_text == "Old copy"
    assert content.category_id == "259090"
    assert content.images == ("https://i.ebayimg.com/images/g/a/s-l1600.jpg",)
    assert content.aspects == (("Marque", "VEVOR"),)
    assert content.payment_policy_id == "pay-de"
    assert content.fulfillment_policy_id == "ship-de"
    assert content.return_policy_id == "return-de"
    request = ElementTree.fromstring(session.calls[0][1]["data"])
    assert request.find(f"{{{NS}}}DetailLevel").text == "ReturnAll"


class FakeInventory:
    def __init__(self):
        self.replaced = None
        self.updated = None
        self.replaced_calls = []
        self.events = []

    def get_inventory_item(self, sku, marketplace_id):
        return {"availability": {"shipToLocationQuantity": 4}, "condition": "NEW"}

    def get_offer_document(self, offer_id, marketplace_id):
        return {
            "offerId": offer_id,
            "availableQuantity": 4,
            "pricingSummary": {"price": {"value": "29.90", "currency": "EUR"}},
            "listing": {"listingId": "398339327597"},
        }

    def create_or_replace_inventory_item(self, sku, payload, marketplace_id):
        self.replaced = (sku, payload, marketplace_id)
        self.replaced_calls.append((sku, payload, marketplace_id))
        self.events.append(("inventory_item", payload))

    def update_offer(self, offer_id, payload, marketplace_id):
        self.updated = (offer_id, payload, marketplace_id)
        self.events.append(("offer", payload))


class FakeTrading:
    def __init__(self):
        self.revised = None

    def revise_fixed_price_content(self, ebay_id, **kwargs):
        self.revised = (ebay_id, kwargs)


def test_apply_inventory_revision_keeps_price_and_quantity():
    inventory = FakeInventory()
    dry_run = PublicationDryRun(
        sku="keep-sku",
        inventory_item_payload={
            "product": {"title": "New title", "imageUrls": ["https://i.ebayimg.com/new.jpg"]},
            "condition": "NEW",
            "availability": {"shipToLocationQuantity": 9},
        },
        offer_payload={
            "sku": "keep-sku",
            "listingDescription": "<p>New description</p>",
            "availableQuantity": 9,
            "pricingSummary": {"price": {"value": "99.00", "currency": "EUR"}},
        },
    )
    apply_listing_content_revision(
        api_model="inventory",
        ebay_id="398339327597",
        marketplace_id="EBAY_FR",
        sku="keep-sku",
        offer_id="off-1",
        dry_run=dry_run,
        inventory_client=inventory,
    )
    assert inventory.replaced[1]["availability"] == {"shipToLocationQuantity": 4}
    assert inventory.replaced[1]["product"]["title"] == "New title"
    assert inventory.updated[1]["availableQuantity"] == 4
    assert inventory.updated[1]["pricingSummary"]["price"]["value"] == "29.90"
    assert inventory.updated[1]["listingDescription"] == "<p>New description</p>"
    assert "listing" not in inventory.updated[1]


def test_apply_inventory_revision_preserves_old_aspects_during_category_change():
    inventory = FakeInventory()
    inventory.get_inventory_item = lambda sku, marketplace_id: {
        "availability": {"shipToLocationQuantity": 1},
        "condition": "NEW",
        "product": {
            "title": "Old title",
            "aspects": {
                "Marke": ["LAUGIGLE"],
                "Produktart": ["Lebensmittel"],
            },
        },
    }
    inventory.get_offer_document = lambda offer_id, marketplace_id: {
        "offerId": offer_id,
        "categoryId": "79631",
        "availableQuantity": 1,
        "pricingSummary": {"price": {"value": "40.09", "currency": "EUR"}},
        "listing": {"listingId": "398361755153"},
    }
    dry_run = PublicationDryRun(
        sku="toy-food",
        inventory_item_payload={
            "product": {
                "title": "New title",
                "imageUrls": ["https://i.ebayimg.com/new.jpg"],
                "aspects": {
                    "Marke": ["LAUGIGLE"],
                    "Produktart": ["Spielzeuglebensmittel"],
                },
            },
            "condition": "NEW",
            "availability": {"shipToLocationQuantity": 9},
        },
        offer_payload={
            "sku": "toy-food",
            "categoryId": "158746",
            "listingDescription": "<p>New description</p>",
            "availableQuantity": 9,
            "pricingSummary": {"price": {"value": "99.00", "currency": "EUR"}},
        },
    )

    apply_listing_content_revision(
        api_model="inventory",
        ebay_id="398361755153",
        marketplace_id="EBAY_DE",
        sku="toy-food",
        offer_id="off-toy",
        dry_run=dry_run,
        inventory_client=inventory,
        current_listing_aspects=(
            {"name": "Marke", "value": "LAUGIGLE"},
            {"name": "Produkt", "value": "Spielfutter aus Holz"},
            {"name": "Produktart", "value": "Kuchen"},
        ),
    )

    assert [event[0] for event in inventory.events] == [
        "inventory_item",
        "offer",
        "inventory_item",
    ]
    transitional = inventory.replaced_calls[0][1]
    assert transitional["product"]["aspects"]["Produkt"] == ["Spielfutter aus Holz"]
    assert transitional["product"]["aspects"]["Produktart"] == [
        "Spielzeuglebensmittel"
    ]
    final = inventory.replaced_calls[1][1]
    assert "Produkt" not in final["product"]["aspects"]
    assert final["product"]["aspects"]["Produktart"] == [
        "Spielzeuglebensmittel"
    ]
    assert inventory.updated[1]["categoryId"] == "158746"


def test_apply_trading_revision_sends_category_and_content():
    trading = FakeTrading()
    dry_run = PublicationDryRun(
        sku="keep-sku",
        inventory_item_payload={
            "product": {
                "title": "New title",
                "imageUrls": ["https://i.ebayimg.com/new.jpg"],
                "aspects": {"Marque": ["VEVOR"]},
            },
        },
        offer_payload={
            "categoryId": "178984",
            "listingDescription": "<p>New description</p>",
        },
    )
    apply_listing_content_revision(
        api_model="trading",
        ebay_id="398339327597",
        marketplace_id="EBAY_FR",
        sku="keep-sku",
        offer_id=None,
        dry_run=dry_run,
        trading_client=trading,
    )
    assert trading.revised[0] == "398339327597"
    assert trading.revised[1]["category_id"] == "178984"
    assert trading.revised[1]["title"] == "New title"
    assert trading.revised[1]["description"] == "<p>New description</p>"
    assert trading.revised[1]["aspects"] == (("Marque", "VEVOR"),)


def test_prepare_regenerated_draft_when_product_is_already_linked(tmp_path):
    from projects.seller_workspace.services.ebay.listing.listing_regeneration import RegenerableListing
    from projects.seller_workspace.services.ebay.listing.models import AspectDefinition, CanonicalProduct, CategoryCandidate
    from projects.seller_workspace.services.ebay.listing.repository import create_product_source, get_listing_draft
    from projects.seller_workspace.services.ebay.listing.schema import (
        DRAFT_REVIEW_SCHEMA,
        LISTING_PIPELINE_AUDIT_SCHEMA,
        apply_listing_schema_change,
    )
    from projects.seller_workspace.services.ebay.listing.workflow import prepare_regenerated_listing_draft
    from projects.seller_workspace.services.ebay.llm.mock_provider import ManualChatListingLlmProvider

    database = tmp_path / "regen-draft.db"

    ensure_core_parent_tables(database, shop_ids=(1, 11))
    apply_listing_schema_change(
        "test-regen-draft",
        SOURCE_CAPTURE_SCHEMA + DRAFT_REVIEW_SCHEMA + LISTING_PIPELINE_AUDIT_SCHEMA,
        database=database,
        backup_dir=tmp_path / "backups",
    )
    product = CanonicalProduct(
        "amazon",
        "B0FXG8GV2B",
        "https://www.amazon.fr/dp/B0FXG8GV2B",
        "ACME fan",
        "Quiet USB fan",
        {"Brand": "ACME"},
        ("https://m.media-amazon.com/images/I/main.jpg",),
    )
    stored_source = create_product_source(
        {"html_sha256": "abc", "title": product.title},
        product,
        database=database,
    )

    class Taxonomy:
        def get_category_candidates(self, marketplace_id, query):
            assert marketplace_id == "EBAY_FR"
            assert query == "ventilateur USB silencieux"
            return (
                CategoryCandidate("259090", "Tapis", ("Maison", "Tapis"), True),
                CategoryCandidate("20612", "Ventilateurs", ("Maison", "Ventilateurs"), True),
            )

        def confirm_category_leaf(self, marketplace_id, category_id):
            assert category_id == "20612"
            return CategoryCandidate(category_id, "Ventilateurs", ("Maison", "Ventilateurs"), True)

        def get_or_refresh_category_aspects(self, marketplace_id, category_id):
            return (AspectDefinition("Brand", True, "FREE_TEXT", "SINGLE", ()),)

    regenerable = RegenerableListing(
        shop_id=1,
        ebay_id="398339327597",
        marketplace_id="EBAY_FR",
        listing_title="Old fan title",
        listing_url="https://www.ebay.fr/itm/398339327597",
        category_id="259090",
        category_name="Tapis",
        product_id=9,
        source_url=product.source_url,
        source_title=product.title,
        source_reference=product.source_id,
        api_model="trading",
        sku=None,
        offer_id=None,
        current={
            "title": "Old fan title",
            "description": "Short live description",
            "images": [],
            "aspects": [{"name": "Brand", "value": "ACME"}],
            "category_id": "259090",
            "category_name": "Tapis",
        },
    )
    listing_response = {
        "title": "Tapis de sol ACME antidérapant",
        "description": "Tapis durable pour un usage quotidien.",
        "aspects": [{"name": "Brand", "value": "ACME", "evidence": "ACME"}],
        "images": ["https://m.media-amazon.com/images/I/main.jpg"],
        "primary_image": "https://m.media-amazon.com/images/I/main.jpg",
    }
    corrected_category = {
        "selected_category_id": "20612",
        "reason": "The supplier product is a fan, not a floor mat.",
        "evidence": "ACME fan",
        "refined_query": None,
    }
    provider = ManualChatListingLlmProvider(corrected_category, listing_response)
    first = prepare_regenerated_listing_draft(
        stored_source.product_draft_id,
        1,
        regenerable,
        provider,
        Taxonomy(),
        taxonomy_query="ventilateur USB silencieux",
        description_template="story_v1",
        database=database,
    )
    second = prepare_regenerated_listing_draft(
        stored_source.product_draft_id,
        1,
        regenerable,
        ManualChatListingLlmProvider(corrected_category, listing_response),
        Taxonomy(),
        taxonomy_query="ventilateur USB silencieux",
        database=database,
    )

    assert first.draft_id == second.draft_id
    assert second.target_ebay_id == "398339327597"
    assert first.current_snapshot["category"]["selected_category_id"] == "20612"
    assert first.current_snapshot["category"]["selected_category_id"] != regenerable.category_id
    assert first.current_snapshot["description_template"] == "amazon_homely_v1"
    assert get_listing_draft(second.draft_id, database=database).target_ebay_id == "398339327597"
    with sqlite3.connect(database) as conn:
        modes = [row[0] for row in conn.execute("SELECT mode FROM ebayLlmRuns").fetchall()]
        links = conn.execute(
            "SELECT listingDraftId, productDraftId FROM ebayListingDraftSources"
        ).fetchall()
    assert set(modes) == {"mock"}
    assert links == [(first.draft_id, stored_source.product_draft_id)]


def _insert_regenerable_listing(
    database,
    *,
    product_id,
    ebay_id,
    url,
    created,
    marketplace="EBAY_FR",
    remote_state="active",
    link_status="linked",
):
    with sqlite3.connect(database) as conn:
        conn.execute(
            "INSERT INTO products VALUES (?, ?, ?, ?)",
            (product_id, url, f"Source {ebay_id}", ebay_id),
        )
        conn.execute("INSERT INTO listings VALUES (1, ?, ?)", (product_id, ebay_id))
        conn.execute(
            """
            INSERT INTO ebayDiscoveredListings (
                shopId, ebayId, marketplaceId, title, categoryId, categoryName,
                linkStatus, remoteState, created
            ) VALUES (1, ?, ?, ?, '259090', 'Tapis', ?, ?, ?)
            """,
            (ebay_id, marketplace, f"Live {ebay_id}", link_status, remote_state, created),
        )


def test_oldest_regenerable_listings_are_sorted_by_creation_then_regeneration(tmp_path):
    database = _shop_db(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.execute(
            "UPDATE ebayDiscoveredListings SET created = 100 WHERE ebayId = '398339327597'"
        )
    _insert_regenerable_listing(
        database,
        product_id=10,
        ebay_id="111111111111",
        url="https://www.amazon.fr/dp/B0AAAAAAA1",
        created=50,
    )
    _insert_regenerable_listing(
        database,
        product_id=11,
        ebay_id="222222222222",
        url="https://www.amazon.fr/dp/B0AAAAAAA2",
        created=75,
        remote_state="ended",
    )
    _insert_regenerable_listing(
        database,
        product_id=12,
        ebay_id="333333333333",
        url="https://www.amazon.de/dp/B0AAAAAAA3",
        created=40,
        marketplace="EBAY_DE",
    )
    record_listing_regeneration(1, "111111111111", database=database)

    oldest = list_oldest_regenerable_listings(1, limit=10, database=database)
    assert [item["ebayId"] for item in oldest] == ["333333333333", "398339327597", "111111111111"]
    assert oldest[0]["sourceUrl"] == "https://www.amazon.de/dp/B0AAAAAAA3"
    assert oldest[0]["marketplaceId"] == "EBAY_DE"

    france = list_oldest_regenerable_listings(
        1, limit=10, marketplace_id="EBAY_FR", database=database
    )
    assert [item["ebayId"] for item in france] == ["398339327597", "111111111111"]


def test_oldest_regenerable_listings_api(tmp_path):
    database = _shop_db(tmp_path)
    with sqlite3.connect(database) as conn:
        conn.execute(
            "UPDATE ebayDiscoveredListings SET created = 100 WHERE ebayId = '398339327597'"
        )
    app = Flask(__name__)
    app.config.update(TESTING=True, EBAY_LISTING_DATABASE=str(database))
    init_capture(app)
    client = app.test_client()
    headers = {"Authorization": "Bearer shop-one-secret"}

    preflight = client.options("/api/ebay/listing-regeneration/oldest")
    assert preflight.status_code == 204
    assert preflight.headers["Access-Control-Allow-Origin"] == "*"

    too_many = client.post(
        "/api/ebay/listing-regeneration/oldest",
        json={"shopId": 1, "limit": 51},
        headers=headers,
    )
    assert too_many.status_code == 400

    response = client.post(
        "/api/ebay/listing-regeneration/oldest",
        json={"shopId": 1, "limit": 3, "marketplaceId": "EBAY_FR"},
        headers=headers,
    )
    payload = response.get_json()
    assert response.status_code == 200
    assert payload["ok"] is True
    assert [item["ebayId"] for item in payload["listings"]] == ["398339327597"]
    assert payload["listings"][0]["sourceUrl"] == "https://www.amazon.fr/dp/B0FXG8GV2B"
    record_listing_regeneration(1, "398339327597", database=database)
    after = list_oldest_regenerable_listings(1, limit=1, database=database)
    assert after[0]["lastRegeneratedAt"] is not None
    assert after[0]["ageAt"] == after[0]["lastRegeneratedAt"]


def test_record_regeneration_updates_the_locally_discovered_category(tmp_path):
    database = _shop_db(tmp_path)

    record_listing_regeneration(
        1,
        "398339327597",
        category_id="178984",
        category_name="Jardin, terrasse:Pulvérisateurs de jardin",
        database=database,
    )

    with sqlite3.connect(database) as conn:
        category = conn.execute(
            "SELECT categoryId, categoryName FROM ebayDiscoveredListings WHERE shopId=1 AND ebayId=?",
            ("398339327597",),
        ).fetchone()
    assert category == (
        "178984",
        "Jardin, terrasse:Pulvérisateurs de jardin",
    )
