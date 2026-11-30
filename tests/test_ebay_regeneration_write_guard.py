from types import SimpleNamespace

import pytest

from projects.seller_workspace.services.ebay.client import EbayConfigurationError
from projects.seller_workspace.services.ebay.listing import assisted_publication_service as service


def test_regeneration_protected_before_write_never_revises_ebay(monkeypatch, tmp_path):
    statuses = []

    class FakeRepository:
        def __init__(self, database):
            pass

        def get(self, draft_id):
            return SimpleNamespace(
                status="AWAITING_CONFIRMATION",
                fee_estimate={
                    "source": "listing_regeneration",
                    "publicationMode": "review",
                    "sku": "TEST-SKU",
                    "inventoryItemPayload": {},
                    "offerPayload": {},
                },
            )

        def set_status(self, draft_id, status, **kwargs):
            statuses.append(status)

    listing = SimpleNamespace(
        ebay_id="TEST-EBAY-ID",
        sku="TEST-SKU",
        offer_id="TEST-OFFER-ID",
        api_model="inventory",
        current={"aspects": []},
    )

    monkeypatch.setattr(service, "AssistedPublicationRepository", FakeRepository)
    monkeypatch.setattr(
        service,
        "resolve_listing_for_regeneration",
        lambda *args, **kwargs: listing,
    )
    context_options = []

    def fake_context(*args, **kwargs):
        context_options.append(kwargs)
        return {"token_provider": object()}

    monkeypatch.setattr(service, "_context", fake_context)
    monkeypatch.setattr(service, "EbayPendingOfferClient", lambda *args: object())

    def forbidden_revision(**kwargs):
        pytest.fail("Une ecriture eBay a ete tentee")

    monkeypatch.setattr(service, "apply_listing_content_revision", forbidden_revision)

    from projects.seller_workspace.services.ebay import listing_protection

    def blocked(*args, **kwargs):
        raise EbayConfigurationError("Annonce protegee")

    monkeypatch.setattr(listing_protection, "assert_listings_writable", blocked)

    stored = SimpleNamespace(
        draft_id=123,
        shop_id=1,
        marketplace_id="EBAY_DE",
        target_ebay_id="TEST-EBAY-ID",
    )

    with pytest.raises(EbayConfigurationError, match="Annonce protegee"):
        service.confirm_listing_regeneration(stored, database=tmp_path / "test.db")

    assert statuses == ["PUBLISHING", "FAILED"]
    assert context_options == [{"preserve_live_price": True}]
