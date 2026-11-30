import sqlite3
from types import SimpleNamespace
from xml.etree import ElementTree

from flask import Flask

from projects.seller_workspace.services.ebay.client import EbayClient, EbayListingContent
from projects.seller_workspace.services.ebay.config import EbayConfig
from projects.seller_workspace.services.ebay.discovered_listings import DISCOVERED_LISTINGS_SCHEMA
from projects.seller_workspace.services.ebay.listing.capture_api import init_app as init_capture
from projects.seller_workspace.services.ebay.listing.listing_regeneration import (
    apply_listing_content_revision,
    apply_listing_description_revision,
    apply_listing_title_revision,
    migrate_attached_product_draft,
    list_oldest_regenerable_listings,
    merge_inventory_revision,
    parse_listing_identity,
    peek_listing_for_regeneration,
    record_listing_regeneration,
    RegenerableListing,
    resolve_listing_for_regeneration,
    restore_supplier_description_without_ai,
)
from projects.seller_workspace.services.ebay.listing.models import CanonicalProduct, ListingContractError
from projects.seller_workspace.services.ebay.listing.repository import StoredProductSource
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


def test_restore_supplier_description_without_ai_reuses_template_and_heater_policy(
    tmp_path, monkeypatch
):
    regenerable = RegenerableListing(
        shop_id=1,
        ebay_id="398339327597",
        marketplace_id="EBAY_DE",
        listing_title="Live heater title",
        listing_url="https://www.ebay.de/itm/398339327597",
        category_id="12345",
        category_name="Heizgeräte",
        product_id=9,
        source_url="https://www.vevor.de/heizung/p_010123456789",
        source_title="Supplier heater",
        source_reference="010123456789",
        api_model="trading",
        sku=None,
        offer_id=None,
        current={
            "title": "VEVOR Dieselheizung 8 kW für Werkstatt und Garage",
            "description": "old",
            "images": ["https://i.ebayimg.com/live.jpg"],
            "aspects": [{"name": "Marke", "value": "VEVOR"}],
            "category_id": "12345",
            "category_name": "Heizgeräte",
        },
        product_draft_id=7,
    )
    stored = StoredProductSource(
        capture_id=6,
        product_draft_id=7,
        source_type="vevor",
        source_id="010123456789",
        source_url=regenerable.source_url,
        raw_payload={"capture": True},
        canonical_payload={
            "source_type": "vevor",
            "source_id": "010123456789",
            "source_url": regenerable.source_url,
            "title": "VEVOR Dieselheizung 8 kW",
            "description": "Heizung für Werkstatt. Auch als Standheizung im Fahrzeug.",
            "facts": {"Leistung": "8 kW"},
            "images": ["https://supplier.example/image.jpg"],
            "videos": [],
            "supplier_layout": {
                "kind": "vevor_supplier_v1",
                "specs": [{"name": "Leistung", "value": "8 kW"}],
                "blocks": [
                    {"type": "paragraph", "text": "Ideal für Werkstatt und Garage."},
                    {"type": "paragraph", "text": "Geeignet für Fahrzeug und Wohnmobil."},
                ],
            },
        },
        status="CANONICALIZED",
        captured_at=1,
        created=1,
    )
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.listing.listing_regeneration.resolve_listing_for_regeneration",
        lambda *args, **kwargs: regenerable,
    )
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.listing.listing_regeneration.get_product_source",
        lambda *args, **kwargs: stored,
    )
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.listing.listing_regeneration.assert_listings_writable",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.listing.listing_regeneration.record_listing_regeneration",
        lambda *args, **kwargs: None,
    )

    class Trading:
        written = ""

        def revise_fixed_price_description(self, ebay_id, description):
            self.written = description

        def get_listing_content(self, ebay_id):
            return SimpleNamespace(description_html=self.written)

    trading = Trading()
    result = restore_supplier_description_without_ai(
        1,
        regenerable.ebay_id,
        7,
        database=tmp_path / "unused.db",
        trading_client=trading,
    )

    assert result["aiUsed"] is False
    assert result["template"] == "vevor_supplier_v1"
    assert "Werkstatt" in trading.written
    assert "Fahrzeug" not in trading.written
    assert "Wohnmobil" not in trading.written
    assert "Standheizung" not in trading.written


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
    assert resolved.product_draft_id is None
    assert resolved.current["title"] == "Live title"
    assert resolved.category_id == "259090"


def test_resolve_inventory_listing_falls_back_to_inventory_item_media(tmp_path, monkeypatch):
    database = _shop_db(tmp_path)
    route = SimpleNamespace(
        marketplace_id="EBAY_FR",
        api_model="inventory",
        sku="SKU-1",
        offer_id="OFFER-1",
    )
    monkeypatch.setattr(
        "projects.seller_workspace.services.ebay.listing.listing_regeneration.get_listing_routes",
        lambda *args, **kwargs: {"398339327597": route},
    )

    class EmptyTrading:
        def get_listing_content(self, item_id):
            return None

    class Inventory:
        def get_inventory_item(self, sku, marketplace_id):
            return {
                "product": {
                    "title": "Inventory title",
                    "description": "Inventory description",
                    "imageUrls": ["https://i.ebayimg.com/images/g/live/s-l1600.jpg"],
                    "aspects": {"Marque": ["VEVOR"]},
                }
            }

        def get_offer_document(self, offer_id, marketplace_id):
            return {"categoryId": "259090", "listingDescription": "Offer description"}

    resolved = resolve_listing_for_regeneration(
        1,
        "398339327597",
        database=database,
        trading_client=EmptyTrading(),
        inventory_client=Inventory(),
    )

    assert resolved.current["images"] == ["https://i.ebayimg.com/images/g/live/s-l1600.jpg"]
    assert resolved.current["description"] == "Offer description"
    assert resolved.current["aspects"] == [{"name": "Marque", "value": "VEVOR"}]


def test_inventory_title_revision_preserves_item_without_requiring_images():
    original = {
        "availability": {"shipToLocationAvailability": {"quantity": 3}},
        "condition": "NEW",
        "product": {
            "title": "Old title",
            "description": "Existing description",
            "aspects": {"Brand": ["VEVOR"]},
        },
    }

    class Inventory:
        written = None

        def get_inventory_item(self, sku, marketplace_id):
            return original

        def create_or_replace_inventory_item(self, sku, payload, marketplace_id):
            self.written = payload

    inventory = Inventory()
    apply_listing_title_revision(
        api_model="inventory",
        ebay_id="398339327597",
        marketplace_id="EBAY_FR",
        title="VEVOR Tapis antidérapant robuste 80 x 120 cm noir extérieur",
        sku="SKU-1",
        inventory_client=inventory,
    )

    assert inventory.written["product"]["title"].startswith("VEVOR Tapis")
    assert inventory.written["product"]["description"] == "Existing description"
    assert inventory.written["product"]["aspects"] == {"Brand": ["VEVOR"]}
    assert inventory.written["availability"] == original["availability"]
    assert "imageUrls" not in inventory.written["product"]


def test_inventory_description_revision_changes_only_offer_description():
    original = {
        "offerId": "OFFER-1",
        "status": "PUBLISHED",
        "listing": {"listingId": "398339327597"},
        "sku": "SKU-1",
        "categoryId": "259090",
        "availableQuantity": 3,
        "listingPolicies": {"paymentPolicyId": "PAY-1"},
        "listingDescription": "Old description",
    }

    class Inventory:
        written = None

        def get_offer_document(self, offer_id, marketplace_id):
            return original

        def update_offer(self, offer_id, payload, marketplace_id):
            self.written = payload

    inventory = Inventory()
    apply_listing_description_revision(
        api_model="inventory",
        ebay_id="398339327597",
        marketplace_id="EBAY_FR",
        description="<section>Supplier description</section>",
        offer_id="OFFER-1",
        inventory_client=inventory,
    )

    assert inventory.written["listingDescription"] == "<section>Supplier description</section>"
    assert inventory.written["categoryId"] == "259090"
    assert inventory.written["availableQuantity"] == 3
    assert inventory.written["listingPolicies"] == {"paymentPolicyId": "PAY-1"}
    assert "offerId" not in inventory.written
    assert "status" not in inventory.written
    assert "listing" not in inventory.written


def test_trading_description_revision_uses_description_only_call():
    class Trading:
        call = None

        def revise_fixed_price_description(self, ebay_id, description):
            self.call = (ebay_id, description)

    trading = Trading()
    apply_listing_description_revision(
        api_model="trading",
        ebay_id="398339327597",
        marketplace_id="EBAY_FR",
        description="<p>Supplier description</p>",
        offer_id=None,
        trading_client=trading,
    )

    assert trading.call == ("398339327597", "<p>Supplier description</p>")


def test_attached_internal_product_can_be_migrated_to_an_owned_product_draft(tmp_path):
    database = _shop_db(tmp_path)
    resolved = resolve_listing_for_regeneration(
        1, "398339327597", database=database, trading_client=FakeLive()
    )

    initialized = migrate_attached_product_draft(resolved, database=database)

    assert initialized.product_draft_id is not None
    with sqlite3.connect(database) as conn:
        raw_payload, owner = conn.execute(
            """
            SELECT capture.rawPayloadJson, owner.shopId
            FROM ebayProductDrafts draft
            JOIN ebaySourceCaptures capture ON capture.id=draft.sourceCaptureId
            JOIN ebayProductDraftOwners owner ON owner.productDraftId=draft.id
            WHERE draft.id=?
            """,
            (initialized.product_draft_id,),
        ).fetchone()
    assert '"schema_migration":"attached_internal_product"' in raw_payload
    assert owner == 1


def test_resolve_returns_assistant_product_draft_for_stored_source(tmp_path):
    database = _shop_db(tmp_path)
    with sqlite3.connect(database) as conn:
        capture_id = conn.execute(
            """
            INSERT INTO ebaySourceCaptures (
                sourceType, sourceId, sourceUrl, rawPayloadJson, capturedAt
            ) VALUES ('amazon', 'B0FXG8GV2B', ?, '{}', 1)
            """,
            ("https://www.amazon.fr/dp/B0FXG8GV2B",),
        ).lastrowid
        product_draft_id = conn.execute(
            """
            INSERT INTO ebayProductDrafts (
                sourceCaptureId, canonicalPayloadJson, status, created, updated
            ) VALUES (?, '{}', 'CANONICALIZED', 1, 1)
            """,
            (capture_id,),
        ).lastrowid
        conn.execute(
            "INSERT INTO ebayProductDraftOwners (productDraftId, shopId) VALUES (?, 1)",
            (product_draft_id,),
        )

    resolved = resolve_listing_for_regeneration(
        1,
        "398339327597",
        database=database,
        trading_client=FakeLive(),
    )

    assert resolved.product_draft_id == product_draft_id
    assert resolved.to_dict()["productDraftId"] == product_draft_id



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
