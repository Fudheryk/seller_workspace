from types import SimpleNamespace
import sqlite3

import pytest

import projects.seller_workspace.services.ebay.listing.assisted_publication_service as assisted_service
from projects.seller_workspace.services.ebay.listing.assisted_publication_service import (
    summarize_inventory_listing_fees,
    summarize_trading_fees,
)
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing.publisher import PublicationDryRun
from projects.seller_workspace.services.ebay.listing.seller_config import SellerMarketplaceConfig
from projects.seller_workspace.services.ebay.client import EbayApiError


def test_fee_summary_uses_listing_fee_as_total_without_double_counting():
    result = summarize_trading_fees(
        (
            {"name": "InsertionFee", "value": "0.35", "currency": "EUR"},
            {"name": "SubtitleFee", "value": "0.00", "currency": "EUR"},
            {"name": "ListingFee", "value": "0.35", "currency": "EUR"},
        ),
        ("fee warning",),
    )
    assert result["total"] == {"value": "0.35", "currency": "EUR"}
    assert result["components"] == [
        {"name": "InsertionFee", "value": "0.35", "currency": "EUR"}
    ]
    assert result["warnings"] == ["fee warning"]
    assert result["accountSpecific"] is True


def test_inventory_fee_summary_uses_account_specific_unpublished_offer_fees():
    result = summarize_inventory_listing_fees(
        {
            "fees": [
                {
                    "marketplaceId": "EBAY_FR",
                    "feeSummaries": [
                        {
                            "feeType": "INSERTION_FEE",
                            "fee": {"value": "0.00", "currency": "EUR"},
                        },
                        {
                            "feeType": "BOLD_FEE",
                            "fee": {"value": "0.00", "currency": "EUR"},
                        },
                    ],
                }
            ]
        },
        "EBAY_FR",
        validation_warnings=("validation warning",),
    )

    assert result["total"] == {"value": "0.00", "currency": "EUR"}
    assert result["components"][0] == {
        "name": "INSERTION_FEE",
        "value": "0.00",
        "currency": "EUR",
    }
    assert result["warnings"] == ["validation warning"]
    assert result["source"] == "eBay Inventory API getListingFees"
    assert result["excludesSaleFees"] is True


def test_regeneration_fee_estimate_uses_value_and_currency_object():
    result = assisted_service.build_listing_regeneration_fee_estimate(
        marketplace_id="EBAY_FR",
        currency="EUR",
        publication_mode="immediate",
        publication_quantity=1,
        regenerable=SimpleNamespace(ebay_id="398339327597", api_model="trading", sku=None, offer_id=None),
        dry_run=PublicationDryRun(sku="sku", inventory_item_payload={"product": {}}, offer_payload={}),
    )

    assert result["source"] == "listing_regeneration"
    assert result["total"] == {"value": "0.00", "currency": "EUR"}
    assert result["components"][0]["name"] == "CONTENT_REVISION"
    assert result["regenerateEbayId"] == "398339327597"
    assert result["excludesSaleFees"] is True


def test_inventory_fee_summary_uses_current_schema_and_promotional_discount():
    result = summarize_inventory_listing_fees(
        {
            "feeSummaries": [
                {
                    "marketplaceId": "EBAY_FR",
                    "fees": [
                        {
                            "feeType": "ListingFee",
                            "amount": {"value": "0.35", "currency": "EUR"},
                            "promotionalDiscount": {"value": "0.35", "currency": "EUR"},
                        },
                        {
                            "feeType": "InsertionFee",
                            "amount": {"value": "0.35", "currency": "EUR"},
                            "promotionalDiscount": {"value": "0.35", "currency": "EUR"},
                        },
                        {
                            "feeType": "SubtitleFee",
                            "amount": {"value": "0.0", "currency": "EUR"},
                        },
                    ],
                    "warnings": ["eBay warning"],
                }
            ]
        },
        "EBAY_FR",
        validation_warnings=("Trading warning",),
    )

    assert result["total"] == {"value": "0.00", "currency": "EUR"}
    assert result["components"] == [
        {
            "name": "InsertionFee",
            "value": "0.00",
            "currency": "EUR",
            "grossValue": "0.35",
            "promotionalDiscount": "0.35",
        }
    ]
    assert result["warnings"] == ["Trading warning", "eBay warning"]
    assert "net" in result["disclaimer"]


def test_inventory_fee_summary_rejects_missing_marketplace():
    with pytest.raises(ListingContractError, match="no fee summary"):
        summarize_inventory_listing_fees({"fees": []}, "EBAY_FR")


def test_pending_can_resume_publish_without_waiting_for_fee_status():
    publishing = SimpleNamespace(offer_id="offer-1", status="PUBLISHING")
    validating = SimpleNamespace(offer_id="offer-1", status="PREPARED")
    assert assisted_service._pending_can_resume_publish(publishing) is True
    assert assisted_service._pending_can_resume_publish(validating) is False
    assert assisted_service._pending_can_resume_publish(None) is False


def test_trading_verification_retries_with_seller_paid_return_fallback():
    class Verifier:
        def __init__(self):
            self.requests = []

        def verify(self, request):
            self.requests.append(request)
            if b"return-buyer" in request:
                raise EbayApiError("21920443: non-compliant domestic return policy")
            return SimpleNamespace(warnings=())

    verifier = Verifier()
    seller = SellerMarketplaceConfig(
        ebay_account_id=2,
        marketplace_id="EBAY_GB",
        payment_policy_id="payment",
        fulfillment_policy_id="shipping",
        return_policy_id="return-buyer",
        inventory_location_key="location",
        enabled=True,
        fallback_return_policy_id="return-seller",
    )
    preparation = SimpleNamespace(payload={
        "product": {"title": "Product", "description": "Description", "imageUrls": [], "aspects": []},
        "pricingSummary": {"price": {"currency": "GBP", "value": "10.00"}},
        "categoryId": "123",
        "condition": "NEW",
    })

    result, selected, fallback_used = assisted_service._verify_with_return_policy_fallback(
        verifier,
        sku="SKU-1",
        marketplace_id="EBAY_GB",
        preparation=preparation,
        seller_config=seller,
        location={"location": {"address": {"country": "GB", "city": "London", "postalCode": "SW1A 1AA"}}},
        quantity=1,
    )

    assert result.warnings == ()
    assert fallback_used is True
    assert selected.return_policy_id == "return-seller"
    assert len(verifier.requests) == 2
    assert b"return-buyer" in verifier.requests[0]
    assert b"return-seller" in verifier.requests[1]


def test_prepare_resumes_publish_before_setting_validating():
    import inspect

    source = inspect.getsource(assisted_service.prepare_assisted_publication)
    assert source.index("_pending_can_resume_publish") < source.index('"VALIDATING"')


def test_confirm_skips_fee_gate_when_pending_already_publishing():
    import inspect

    source = inspect.getsource(assisted_service.confirm_assisted_publication)
    gate = source.split("if not already_published and not resume_started_publish:", 1)[1]
    gate = gate.split("requested_mode", 1)[0]
    assert "fee estimation must be completed before confirmation" in gate
    assert "resume_started_publish" in source


def test_publication_does_not_refresh_google_sheets():
    import inspect

    source = inspect.getsource(assisted_service.confirm_assisted_publication)
    assert "connect_spreadsheet" not in source
    assert "add_published_listing_to_sheet" not in source
    assert "REFRESHING_SHEETS" not in source
    assert "sheetWarning" in source
    assert "PUBLISHING" in source
    assert "FAILED" in source


def test_resumable_dry_run_reuses_only_identical_audited_payload(monkeypatch):
    candidate = PublicationDryRun(
        "sku-1",
        {"product": {"imageUrls": ["https://i.ebayimg.com/one.jpg"]}},
        {"sku": "sku-1", "availableQuantity": 0},
    )
    monkeypatch.setattr(
        assisted_service, "build_publication_dry_run", lambda *args, **kwargs: candidate
    )
    context = {
        "draft": SimpleNamespace(proposal=SimpleNamespace(images=("https://supplier/one.jpg",))),
        "seller": object(),
        "preparation": SimpleNamespace(selling_price=10, selling_currency="EUR"),
        "pricing": SimpleNamespace(currency_code="EUR"),
    }
    pending = SimpleNamespace(
        status="PREPARED",
        sku=candidate.sku,
        inventory_payload=candidate.inventory_item_payload,
        offer_payload=candidate.offer_payload,
    )

    assert assisted_service._resumable_dry_run(object(), context, pending) == (candidate, False)

    pending.status = "OFFER_CREATED"
    pending.offer_payload = {"sku": "sku-1", "availableQuantity": 0, "changed": True}
    with pytest.raises(ListingContractError, match="changed after eBay preparation"):
        assisted_service._resumable_dry_run(object(), context, pending)


def test_resumable_dry_run_rebuilds_prepared_payload_before_ebay_write(monkeypatch):
    candidate = PublicationDryRun(
        "sku-1",
        {"product": {"imageUrls": ["https://i.ebayimg.com/one.jpg"], "description": "<p>Short</p>"}},
        {"sku": "sku-1", "availableQuantity": 0, "listingDescription": "<div class=\"w3line-listing\">long</div>"},
    )
    monkeypatch.setattr(
        assisted_service, "build_publication_dry_run", lambda *args, **kwargs: candidate
    )
    context = {
        "draft": SimpleNamespace(proposal=SimpleNamespace(images=("https://supplier/one.jpg",))),
        "seller": object(),
        "preparation": SimpleNamespace(selling_price=10, selling_currency="EUR"),
        "pricing": SimpleNamespace(currency_code="EUR"),
    }
    pending = SimpleNamespace(
        status="PREPARED",
        sku=candidate.sku,
        inventory_payload={
            "product": {
                "imageUrls": ["https://i.ebayimg.com/one.jpg"],
                "description": "<div class=\"w3line-listing\">too long</div>",
            }
        },
        offer_payload={"sku": "sku-1", "availableQuantity": 0},
    )

    assert assisted_service._resumable_dry_run(object(), context, pending) == (candidate, True)


def test_resumable_dry_run_rejects_changed_media_count():
    context = {
        "draft": SimpleNamespace(proposal=SimpleNamespace(images=("one", "two"))),
    }
    pending = SimpleNamespace(
        status="PREPARED",
        inventory_payload={"product": {"imageUrls": ["https://i.ebayimg.com/one.jpg"]}},
    )

    with pytest.raises(ListingContractError, match="media changed"):
        assisted_service._resumable_dry_run(object(), context, pending)


def test_resumable_dry_run_accepts_only_identifier_fallback_upgrade(monkeypatch):
    previous = {
        "condition": "NEW",
        "product": {
            "brand": "edihome",
            "aspects": {"Marque": ["edihome"]},
            "imageUrls": ["https://i.ebayimg.com/one.jpg"],
        },
    }
    current = {
        "condition": "NEW",
        "product": {
            "brand": "edihome",
            "mpn": "Non applicable",
            "aspects": {
                "Marque": ["edihome"],
                "Numéro de pièce fabricant": ["Non applicable"],
            },
            "imageUrls": ["https://i.ebayimg.com/one.jpg"],
        },
    }
    candidate = PublicationDryRun("sku-1", current, {"sku": "sku-1"})
    monkeypatch.setattr(
        assisted_service, "build_publication_dry_run", lambda *args, **kwargs: candidate
    )
    context = {
        "draft": SimpleNamespace(proposal=SimpleNamespace(images=("one",))),
        "seller": object(),
        "preparation": SimpleNamespace(selling_price=10, selling_currency="EUR"),
        "pricing": SimpleNamespace(currency_code="EUR"),
    }
    pending = SimpleNamespace(
        status="OFFER_CREATED",
        sku="sku-1",
        inventory_payload=previous,
        offer_payload={"sku": "sku-1"},
    )

    assert assisted_service._resumable_dry_run(object(), context, pending) == (
        candidate,
        True,
    )


def test_resumable_dry_run_accepts_adding_brand_when_mpn_already_present(monkeypatch):
    previous = {
        "condition": "NEW",
        "product": {
            "mpn": "DDBBPWQBCPPPMP4K3001V2",
            "aspects": {
                "Hersteller": ["VEVOR"],
                "Herstellernummer": ["DDBBPWQBCPPPMP4K3001V2"],
            },
            "imageUrls": ["https://i.ebayimg.com/one.jpg"],
        },
    }
    current = {
        "condition": "NEW",
        "product": {
            "brand": "VEVOR",
            "mpn": "DDBBPWQBCPPPMP4K3001V2",
            "aspects": {
                "Hersteller": ["VEVOR"],
                "Herstellernummer": ["DDBBPWQBCPPPMP4K3001V2"],
            },
            "imageUrls": ["https://i.ebayimg.com/one.jpg"],
        },
    }
    candidate = PublicationDryRun("sku-1", current, {"sku": "sku-1"})
    monkeypatch.setattr(
        assisted_service, "build_publication_dry_run", lambda *args, **kwargs: candidate
    )
    context = {
        "draft": SimpleNamespace(proposal=SimpleNamespace(images=("one",))),
        "seller": object(),
        "preparation": SimpleNamespace(selling_price=10, selling_currency="EUR"),
        "pricing": SimpleNamespace(currency_code="EUR"),
    }
    pending = SimpleNamespace(
        status="OFFER_CREATED",
        sku="sku-1",
        inventory_payload=previous,
        offer_payload={"sku": "sku-1"},
    )

    assert assisted_service._resumable_dry_run(object(), context, pending) == (
        candidate,
        True,
    )


def test_identifier_upgrade_accepts_adding_video_ids():
    previous = {
        "condition": "NEW",
        "product": {
            "brand": "VEVOR",
            "aspects": {"Hersteller": ["VEVOR"]},
            "imageUrls": ["https://i.ebayimg.com/one.jpg"],
        },
    }
    current = {
        "condition": "NEW",
        "product": {
            "brand": "VEVOR",
            "aspects": {"Hersteller": ["VEVOR"]},
            "imageUrls": ["https://i.ebayimg.com/one.jpg"],
            "videoIds": ["vid-1"],
        },
    }

    assert assisted_service._is_identifier_fallback_upgrade(previous, current) is True
    assert assisted_service._is_identifier_fallback_upgrade(previous, previous) is False


def test_confirm_publication_wires_general_campaign_enrollment():
    import inspect

    source = inspect.getsource(assisted_service.confirm_assisted_publication)
    assert callable(assisted_service.campaign_warning_after_publish)
    assert "enable_general_campaign" in assisted_service.confirm_assisted_publication.__code__.co_varnames
    assert "sku=pending.sku" in source
    assert "available_quantity=publication_quantity" in source


def test_shop_default_quantity_is_read_from_database(tmp_path):
    database = tmp_path / "shop-quantity.db"
    with sqlite3.connect(database) as conn:
        conn.execute(
            "CREATE TABLE shopParameters (shopId INTEGER PRIMARY KEY, defaultQuantity INTEGER)"
        )
        conn.execute("INSERT INTO shopParameters VALUES (1, 3)")

    assert assisted_service.get_shop_default_quantity(1, database=database) == 3


def test_ensure_ready_skips_live_ebay_reads_when_seller_config_is_local(monkeypatch):
    calls = []
    monkeypatch.setattr(
        assisted_service,
        "check_seller_readiness",
        lambda *args, **kwargs: calls.append(kwargs) or SimpleNamespace(ready=True, missing=()),
    )
    assisted_service._ensure_ready(
        {
            "resolved_readiness": None,
            "seller": SimpleNamespace(marketplace_id="EBAY_DE"),
            "connection": SimpleNamespace(shop_id=1),
        },
        "db",
    )
    assert calls == []


def test_ensure_ready_still_blocks_when_live_report_is_not_ready():
    with pytest.raises(ListingContractError, match="fulfillment_policy"):
        assisted_service._ensure_ready(
            {
                "resolved_readiness": SimpleNamespace(ready=False, missing=("fulfillment_policy",)),
                "seller": SimpleNamespace(marketplace_id="EBAY_DE"),
                "connection": SimpleNamespace(shop_id=1),
            },
            "db",
        )
