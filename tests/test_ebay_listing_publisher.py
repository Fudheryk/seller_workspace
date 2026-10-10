from dataclasses import replace
from decimal import Decimal

import pytest

from projects.seller_workspace.services.ebay.listing.models import (
    AspectProposal,
    CategoryResolution,
    ListingContractError,
    ListingProposal,
    PreparedListingDraft,
)
from projects.seller_workspace.services.ebay.listing.publisher import (
    build_publication_dry_run,
    generate_inventory_sku,
    is_canonical_inventory_sku,
)
from projects.seller_workspace.services.ebay.listing.repository import StoredListingDraft
from projects.seller_workspace.services.ebay.listing.seller_config import SellerMarketplaceConfig


def draft():
    return PreparedListingDraft(
        "EBAY_FR",
        "B0GGRD8XZ6",
        CategoryResolution("15280", "Treadmill", "treadmill"),
        ListingProposal(
            "Vannect Folding Treadmill",
            "A folding treadmill.",
            (
                AspectProposal("Marque", "vannect", "Brand: vannect"),
                AspectProposal("Numéro de pièce fabricant", "X390", "Product label"),
            ),
            ("https://images.example/main.jpg",),
            "https://images.example/main.jpg",
        ),
    )


def stored(status="VALIDATED_DRAFT"):
    current = draft().to_dict()
    return StoredListingDraft(2, 1, "EBAY_FR", "B0GGRD8XZ6", current, current, status, 1, 1, 1)


def config(enabled=True):
    return SellerMarketplaceConfig(1, "EBAY_FR", "pay", "ship", "return", "warehouse-fr", enabled)


def test_sku_is_stable_provider_neutral_and_bounded():
    first = generate_inventory_sku("draft:2")

    assert first == generate_inventory_sku("draft:2")
    assert first != generate_inventory_sku("draft:3")
    assert is_canonical_inventory_sku(first)
    assert len(generate_inventory_sku("x" * 500)) <= 50
    assert "EBAY" not in first
    assert "B0GGRD8XZ6" not in first


def test_dry_run_builds_complete_payloads_without_writes():
    result = build_publication_dry_run(
        stored(),
        draft(),
        config(),
        ["https://i.ebayimg.com/main.jpg"],
        quantity=3,
        condition="new",
        price=Decimal("199.90"),
        currency="eur",
    )

    assert result.writes_performed == 0
    assert result.inventory_item_payload["condition"] == "NEW"
    assert result.inventory_item_payload["product"]["brand"] == "vannect"
    assert result.inventory_item_payload["product"]["mpn"] == "X390"
    assert result.inventory_item_payload["product"]["imageUrls"] == ["https://i.ebayimg.com/main.jpg"]
    assert "<p>A folding treadmill.</p>" in result.inventory_item_payload["product"]["description"]
    assert "<img" not in result.inventory_item_payload["product"]["description"]
    assert len(result.inventory_item_payload["product"]["description"]) <= 4000
    assert "<p>A folding treadmill.</p>" in result.offer_payload["listingDescription"]
    assert result.offer_payload["sku"] == result.sku
    assert result.offer_payload["categoryId"] == "15280"
    assert result.offer_payload["pricingSummary"]["price"] == {"currency": "EUR", "value": "199.90"}
    assert result.offer_payload["listingPolicies"]["fulfillmentPolicyId"] == "ship"


def test_inventory_description_applies_template_with_uploaded_ebay_images():
    value = replace(
        draft(),
        description_template="story_v1",
        proposal=replace(
            draft().proposal,
            description="Un tapis qui donne envie.\n{{IMAGE:1}}",
        ),
    )
    stored_value = replace(stored(), current_snapshot=value.to_dict())

    result = build_publication_dry_run(
        stored_value,
        value,
        config(),
        ["https://i.ebayimg.com/uploaded.jpg"],
        quantity=1,
        condition="new",
        price=Decimal("19.90"),
        currency="eur",
    )
    inventory_html = result.inventory_item_payload["product"]["description"]
    listing_html = result.offer_payload["listingDescription"]

    assert 'src="https://i.ebayimg.com/uploaded.jpg"' in listing_html
    assert "images.example" not in listing_html
    assert "{{IMAGE:1}}" not in listing_html
    assert "{{IMAGE:1}}" not in inventory_html
    assert "<img" not in inventory_html
    assert "Caractéristiques" in listing_html
    assert len(inventory_html) <= 4000


@pytest.mark.parametrize(
    ("marketplace_id", "expected"),
    [
        ("EBAY_FR", "Non applicable"),
        ("EBAY_GB", "Does not apply"),
        ("EBAY_DE", "Nicht zutreffend"),
    ],
)
def test_inventory_payload_uses_localized_unavailable_mpn(marketplace_id, expected):
    value = draft()
    value = replace(
        value,
        marketplace_id=marketplace_id,
        proposal=replace(
            value.proposal,
            aspects=(
                AspectProposal("Marque", "vannect", "Brand: vannect"),
                AspectProposal("Numéro de pièce fabricant", None, None),
            ),
        ),
    )
    stored_value = replace(stored(), marketplace_id=marketplace_id)
    stored_value = replace(stored_value, current_snapshot=value.to_dict())
    seller = replace(config(), marketplace_id=marketplace_id)

    result = build_publication_dry_run(
        stored_value,
        value,
        seller,
        ["https://i.ebayimg.com/main.jpg"],
        quantity=0,
        condition="NEW",
        price="10.00",
        currency="EUR",
    )

    assert result.inventory_item_payload["product"]["mpn"] == expected
    assert result.inventory_item_payload["product"]["aspects"][
        "Numéro de pièce fabricant"
    ] == [expected]


def test_inventory_payload_sets_mpn_identifier_when_taxonomy_omits_the_aspect():
    value = replace(
        draft(),
        marketplace_id="EBAY_DE",
        proposal=replace(
            draft().proposal,
            aspects=(AspectProposal("Marke", "Acme", "Acme"),),
        ),
    )
    stored_value = replace(stored(), marketplace_id="EBAY_DE", current_snapshot=value.to_dict())
    result = build_publication_dry_run(
        stored_value,
        value,
        replace(config(), marketplace_id="EBAY_DE"),
        ["https://i.ebayimg.com/main.jpg"],
        quantity=0,
        condition="NEW",
        price="10.00",
        currency="EUR",
    )

    assert result.inventory_item_payload["product"]["brand"] == "Acme"
    assert result.inventory_item_payload["product"]["mpn"] == "Nicht zutreffend"


def test_inventory_payload_recognizes_mpn_aspect_alias():
    value = replace(
        draft(),
        marketplace_id="EBAY_DE",
        proposal=replace(
            draft().proposal,
            aspects=(
                AspectProposal("Marke", "Acme", "Acme"),
                AspectProposal("MPN", "HX-9", "HX-9"),
            ),
        ),
    )
    stored_value = replace(stored(), marketplace_id="EBAY_DE", current_snapshot=value.to_dict())
    result = build_publication_dry_run(
        stored_value,
        value,
        replace(config(), marketplace_id="EBAY_DE"),
        ["https://i.ebayimg.com/main.jpg"],
        quantity=0,
        condition="NEW",
        price="10.00",
        currency="EUR",
    )

    assert result.inventory_item_payload["product"]["mpn"] == "HX-9"
    assert result.inventory_item_payload["product"]["aspects"]["MPN"] == ["HX-9"]


def test_inventory_payload_maps_german_marke_to_brand():
    value = replace(
        draft(),
        marketplace_id="EBAY_DE",
        proposal=replace(
            draft().proposal,
            aspects=(
                AspectProposal("Marke", "VEVOR", "VEVOR"),
                AspectProposal("Herstellernummer", "DDBBPWQBCPPPMP4K3001V2", "DDBBPWQBCPPPMP4K3001V2"),
            ),
        ),
    )
    stored_value = replace(stored(), marketplace_id="EBAY_DE", current_snapshot=value.to_dict())
    result = build_publication_dry_run(
        stored_value,
        value,
        replace(config(), marketplace_id="EBAY_DE"),
        ["https://i.ebayimg.com/main.jpg"],
        quantity=1,
        condition="NEW",
        price="10.00",
        currency="EUR",
    )

    assert result.inventory_item_payload["product"]["brand"] == "VEVOR"
    assert result.inventory_item_payload["product"]["mpn"] == "DDBBPWQBCPPPMP4K3001V2"


def test_inventory_payload_attaches_a_single_video_id():
    result = build_publication_dry_run(
        stored(),
        draft(),
        config(),
        ["https://i.ebayimg.com/main.jpg"],
        quantity=0,
        condition="NEW",
        price="10.00",
        currency="EUR",
        video_ids=[" video-1 ", "video-2"],
    )

    assert result.inventory_item_payload["product"]["videoIds"] == ["video-1"]


def test_showcase_listing_description_embeds_source_mp4_banner():
    value = replace(draft(), description_template="showcase_v1")
    stored_value = replace(stored(), current_snapshot=value.to_dict())

    result = build_publication_dry_run(
        stored_value,
        value,
        config(),
        ["https://i.ebayimg.com/uploaded.jpg"],
        quantity=1,
        condition="NEW",
        price="19.90",
        currency="EUR",
        video_urls=["https://cdn.example.test/hero.mp4"],
    )
    listing_html = result.offer_payload["listingDescription"]
    inventory_html = result.inventory_item_payload["product"]["description"]

    assert '<source src="https://cdn.example.test/hero.mp4"' in listing_html
    assert 'poster="https://i.ebayimg.com/uploaded.jpg"' in listing_html
    assert "<video" not in inventory_html


def test_vevor_supplier_listing_description_embeds_layout_not_inventory_copy():
    value = replace(draft(), description_template="vevor_supplier_v1")
    stored_value = replace(stored(), current_snapshot=value.to_dict())
    layout = {
        "kind": "vevor_supplier_v1",
        "specs": [{"name": "Batterie", "value": "8 Ah"}],
        "blocks": [
            {"type": "banner", "url": "https://vevor-goods.vevor.net/banner.jpg"},
            {"type": "paragraph", "text": "Le pulverisateur elimine le pompage manuel."},
        ],
    }

    result = build_publication_dry_run(
        stored_value,
        value,
        config(),
        ["https://i.ebayimg.com/uploaded.jpg"],
        quantity=1,
        condition="NEW",
        price="19.90",
        currency="EUR",
        supplier_layout=layout,
    )
    listing_html = result.offer_payload["listingDescription"]
    inventory_html = result.inventory_item_payload["product"]["description"]

    assert 'src="https://vevor-goods.vevor.net/banner.jpg"' in listing_html
    assert "Le pulverisateur elimine le pompage manuel." in listing_html
    assert "8 Ah" in listing_html
    assert "VEVOR" in listing_html
    assert "banner.jpg" not in inventory_html
    assert "<img" not in inventory_html


def test_vevor_supplier_publication_keeps_source_gallery_instead_of_ebay_uploads():
    value = replace(draft(), description_template="vevor_supplier_v1")
    stored_value = replace(stored(), current_snapshot=value.to_dict())
    layout = {
        "kind": "vevor_supplier_v1",
        "specs": [{"name": "Modele", "value": "ZG-C"}],
        "blocks": [
            {"type": "heading", "text": "Airbags puissants"},
            {"type": "paragraph", "text": "Leve sans abimer."},
        ],
    }

    result = build_publication_dry_run(
        stored_value,
        value,
        config(),
        ["https://i.ebayimg.com/images/g/abc/s-l500.jpg"],
        quantity=1,
        condition="NEW",
        price="19.90",
        currency="EUR",
        supplier_layout=layout,
    )
    listing_html = result.offer_payload["listingDescription"]

    assert "https://images.example/main.jpg" in listing_html
    assert "s-l500" not in listing_html
    assert "Airbags puissants" in listing_html


def test_amazon_homely_listing_description_embeds_layout_not_inventory_copy():
    value = replace(draft(), description_template="amazon_homely_v1")
    stored_value = replace(stored(), current_snapshot=value.to_dict())
    layout = {
        "kind": "amazon_homely_v1",
        "specs": [{"name": "Marque", "value": "edihome"}],
        "blocks": [
            {"type": "heading", "text": "Conservez vos aliments de la meilleure façon"},
            {"type": "paragraph", "text": "Gardez vos aliments frais."},
        ],
    }

    result = build_publication_dry_run(
        stored_value,
        value,
        config(),
        ["https://i.ebayimg.com/uploaded.jpg"],
        quantity=1,
        condition="NEW",
        price="19.90",
        currency="EUR",
        video_urls=["https://m.media-amazon.com/images/S/al-eu/demo.mp4/productVideoOptimized.mp4"],
        supplier_layout=layout,
    )
    listing_html = result.offer_payload["listingDescription"]
    inventory_html = result.inventory_item_payload["product"]["description"]

    assert "Conservez vos aliments de la meilleure façon" in listing_html
    assert "homely" in listing_html
    assert "#3C4B57" in listing_html
    assert "productVideoOptimized.mp4" in listing_html
    assert "<video" not in inventory_html
    assert "hero.jpg" not in inventory_html


def test_unavailable_mpn_is_filled_when_brand_exists_and_source_has_none():
    from projects.seller_workspace.services.ebay.listing.product_identifiers import apply_unavailable_product_identifier

    value = replace(
        draft(),
        proposal=replace(
            draft().proposal,
            aspects=(
                AspectProposal("Marque", "Goffii", "Goffii"),
                AspectProposal("Numéro de pièce fabricant", None, None),
            ),
        ),
    )

    filled, aspect_name = apply_unavailable_product_identifier(value)

    assert aspect_name == "Numéro de pièce fabricant"
    assert filled.proposal.aspects[1].value == "Non applicable"
    assert filled.proposal.aspects[1].evidence == "Non applicable"


@pytest.mark.parametrize(
    ("stored_value", "config_value", "message"),
    [
        (stored("NEEDS_REVIEW"), config(), "VALIDATED_DRAFT"),
        (stored(), config(False), "configuration is disabled"),
    ],
)
def test_dry_run_blocks_unvalidated_or_unconfigured_publication(stored_value, config_value, message):
    with pytest.raises(ListingContractError, match=message):
        build_publication_dry_run(
            stored_value,
            draft(),
            config_value,
            ["https://i.ebayimg.com/main.jpg"],
            quantity=1,
            condition="NEW",
            price="199.90",
            currency="EUR",
        )


def test_dry_run_rejects_identity_mismatch():
    with pytest.raises(ListingContractError, match="identity"):
        build_publication_dry_run(
            replace(stored(), source_id="another"),
            draft(),
            config(),
            ["https://i.ebayimg.com/main.jpg"],
            quantity=1,
            condition="NEW",
            price="199.90",
            currency="EUR",
        )
