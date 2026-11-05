import pytest

from projects.seller_workspace.core.database import sqlite3
from projects.seller_workspace.services.ebay.inventory_client import (
    EbayInventoryItemWriteResult, EbayInventoryOffer, EbayInventoryRequestError,
)
from projects.seller_workspace.services.ebay.listing.ebay_offer_service import (
    activate_offer,
    create_pending_offer,
    create_unpublished_offer,
    publish_pending_offer,
    publish_unpublished_offer,
    reject_offer,
    revise_listing_url,
)
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing.pending_offer_repository import PendingOfferRepository
from projects.seller_workspace.services.ebay.listing.publisher import PublicationDryRun
from projects.seller_workspace.services.ebay.listing.schema import EBAY_PENDING_OFFER_SCHEMA


class Client:
    def __init__(self):
        self.calls = []
        self.offers = ()

    def create_or_replace_inventory_item(self, sku, payload, marketplace):
        self.calls.append(("item", sku, payload, marketplace))
        return EbayInventoryItemWriteResult()

    def get_offers(self, sku, marketplace):
        self.calls.append(("offers", sku, marketplace))
        return self.offers

    def create_offer(self, payload, marketplace):
        self.calls.append(("create", payload, marketplace))
        return "offer-1"

    def publish_offer(self, offer_id, marketplace):
        self.calls.append(("publish", offer_id, marketplace))
        return "listing-1"

    def update_offer(self, offer_id, payload, marketplace):
        self.calls.append(("update", offer_id, payload, marketplace))

    def withdraw_offer(self, offer_id, marketplace):
        self.calls.append(("withdraw", offer_id, marketplace))

    def delete_offer(self, offer_id, marketplace):
        self.calls.append(("delete", offer_id, marketplace))


def repo(tmp_path):
    tmp_path.mkdir(parents=True, exist_ok=True)
    database = tmp_path / "database.db"
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE ebayAccounts (id INTEGER PRIMARY KEY);
            CREATE TABLE ebayListingDrafts (
                id INTEGER PRIMARY KEY,
                updated INTEGER NOT NULL DEFAULT (strftime('%s', 'now'))
            );
            INSERT INTO ebayAccounts VALUES (5);
            INSERT INTO ebayListingDrafts(id,updated) VALUES (2,1);
            """ + EBAY_PENDING_OFFER_SCHEMA
        )
    return PendingOfferRepository(database)


def dry_run(quantity=0):
    return PublicationDryRun(
        "sku-1",
        {"availability": {"shipToLocationAvailability": {"quantity": quantity}},
         "condition": "NEW", "product": {"title": "T", "imageUrls": ["https://img"]}},
        {"sku": "sku-1", "marketplaceId": "EBAY_FR", "format": "FIXED_PRICE",
         "availableQuantity": quantity, "categoryId": "1", "merchantLocationKey": "loc",
         "listingDuration": "GTC", "listingPolicies": {"paymentPolicyId": "p",
         "fulfillmentPolicyId": "f", "returnPolicyId": "r"},
         "pricingSummary": {"price": {"currency": "EUR", "value": "10.00"}}},
    )


def created_offer(repository, client):
    return create_pending_offer(2, 5, "EBAY_FR", dry_run(), client, repository).offer


def test_zero_stock_offer_lifecycle_and_complete_update_payload(tmp_path):
    repository, client = repo(tmp_path), Client()
    offer = created_offer(repository, client)
    assert offer.status == "OFFER_CREATED"
    assert create_pending_offer(2, 5, "EBAY_FR", dry_run(), client, repository).offer.status == "OFFER_CREATED"
    assert [call[0] for call in client.calls].count("create") == 1

    pending = publish_pending_offer("offer-1", client, repository)
    assert pending.status == "PENDING_REVIEW"
    assert pending.listing_id == "listing-1"

    live = activate_offer("offer-1", 7, client, repository)
    assert live.status == "PUBLISHED_LIVE"
    update_payload = next(call[2] for call in client.calls if call[0] == "update")
    assert update_payload["availableQuantity"] == 7
    assert update_payload["listingPolicies"]["paymentPolicyId"] == "p"
    assert update_payload["pricingSummary"]["price"]["value"] == "10.00"
    assert [event["event_type"] for event in repository.events(2)] == [
        "PREPARED", "INVENTORY_ITEM_CREATED", "OFFER_CREATED", "PUBLISH_STARTED",
        "PUBLISHED_OUT_OF_STOCK", "ACTIVATION_STARTED", "ACTIVATED",
    ]


def test_pending_offer_records_source_media_fingerprint_for_safe_resume(tmp_path):
    repository, client = repo(tmp_path), Client()

    create_pending_offer(
        2,
        5,
        "EBAY_FR",
        dry_run(),
        client,
        repository,
        source_media_fingerprint="f" * 64,
    )

    assert repository.source_media_fingerprint(2) == "f" * 64
    assert repository.events(2)[0]["details"] == {
        "sourceMediaFingerprint": "f" * 64
    }
    assert repository.draft_unchanged_since_preparation(2) is True

    with sqlite3.connect(repository.database) as conn:
        conn.execute("UPDATE ebayListingDrafts SET updated=2147483647 WHERE id=2")
    assert repository.draft_unchanged_since_preparation(2) is False


def test_reject_deletes_unpublished_and_withdraws_published(tmp_path):
    repository, client = repo(tmp_path), Client()
    created_offer(repository, client)
    rejected = reject_offer("offer-1", client, repository)
    assert rejected.status == "REJECTED"
    assert any(call[0] == "delete" for call in client.calls)

    repository2, client2 = repo(tmp_path / "second"), Client()
    created_offer(repository2, client2)
    publish_pending_offer("offer-1", client2, repository2)
    reject_offer("offer-1", client2, repository2)
    assert any(call[0] == "withdraw" for call in client2.calls)


def test_pending_offer_refuses_any_nonzero_creation_quantity(tmp_path):
    with pytest.raises(ListingContractError, match="quantity 0"):
        create_pending_offer(2, 5, "EBAY_FR", dry_run(1), Client(), repo(tmp_path))


def test_unpublished_offer_can_publish_immediately_with_audited_live_quantity(tmp_path):
    repository, client = repo(tmp_path), Client()
    created = create_unpublished_offer(
        2, 5, "EBAY_FR", dry_run(3), client, repository
    ).offer

    assert created.offer_payload["availableQuantity"] == 3
    published = publish_unpublished_offer("offer-1", client, repository)

    assert published.status == "PUBLISHED_LIVE"
    assert published.live_quantity == 3
    assert published.listing_id == "listing-1"
    assert [event["event_type"] for event in repository.events(2)][-2:] == [
        "PUBLISH_STARTED",
        "PUBLISHED_LIVE",
    ]


def test_seller_paid_return_policy_is_used_once_when_ebay_requires_it(tmp_path):
    repository = repo(tmp_path)

    class CategoryAwareClient(Client):
        def create_offer(self, payload, marketplace):
            self.calls.append(("create", payload, marketplace))
            if payload["listingPolicies"]["returnPolicyId"] == "r":
                raise EbayInventoryRequestError(
                    "seller-paid return required", status_code=400,
                    error_ids=("21920443",),
                )
            return "offer-1"

    client = CategoryAwareClient()
    candidate = dry_run()
    candidate = PublicationDryRun(
        candidate.sku, candidate.inventory_item_payload, candidate.offer_payload,
        fallback_return_policy_id="r-seller",
    )

    result = create_pending_offer(2, 5, "EBAY_FR", candidate, client, repository)

    assert result.offer.offer_payload["listingPolicies"]["returnPolicyId"] == "r-seller"
    assert [call[1]["listingPolicies"]["returnPolicyId"] for call in client.calls if call[0] == "create"] == [
        "r", "r-seller"
    ]
    assert "SELLER_PAID_RETURN_POLICY_FALLBACK_APPLIED" in {
        event["event_type"] for event in repository.events(2)
    }


def test_revise_listing_url_is_localized_for_seller_flow():
    assert revise_listing_url("EBAY_DE", "398339327597") == (
        "https://www.ebay.de/sl/list?itemId=398339327597&mode=ReviseItem"
    )


def test_publish_resumes_from_publishing_instead_of_recreating_the_offer(tmp_path):
    repository, client = repo(tmp_path), Client()
    created = created_offer(repository, client)
    repository.transition(
        created,
        {"OFFER_CREATED"},
        "PUBLISHING",
        event_type="PUBLISH_STARTED",
        details={"offerId": "offer-1"},
    )

    published = publish_unpublished_offer("offer-1", client, repository)

    assert published.status == "PENDING_REVIEW"
    assert published.listing_id == "listing-1"
    assert [call[0] for call in client.calls].count("create") == 1
    assert [call[0] for call in client.calls].count("publish") == 1
    reused = create_unpublished_offer(2, 5, "EBAY_FR", dry_run(), client, repository)
    assert reused.offer.status == "PENDING_REVIEW"
    assert [call[0] for call in client.calls].count("create") == 1


def test_publish_resumes_from_publishing_when_ebay_already_returned_a_listing(tmp_path):
    repository, client = repo(tmp_path), Client()
    created = created_offer(repository, client)
    repository.transition(
        created,
        {"OFFER_CREATED"},
        "PUBLISHING",
        event_type="PUBLISH_STARTED",
        details={"offerId": "offer-1"},
    )
    client.offers = (
        EbayInventoryOffer("offer-1", "sku-1", "EBAY_FR", "PUBLISHED", "listing-9"),
    )

    published = publish_unpublished_offer("offer-1", client, repository)

    assert published.status == "PENDING_REVIEW"
    assert published.listing_id == "listing-9"
    assert [call[0] for call in client.calls].count("publish") == 0


def test_repository_can_resume_an_existing_remote_offer(tmp_path):
    repository, client = repo(tmp_path), Client()
    client.offers = (EbayInventoryOffer("remote", "sku-1", "EBAY_FR", "UNPUBLISHED"),)
    result = create_pending_offer(2, 5, "EBAY_FR", dry_run(), client, repository)
    assert result.remote_offer_reused is True
    assert result.offer.offer_id == "remote"


def test_pending_offer_persists_inventory_reconciliation_and_skips_rewrite_on_resume(tmp_path):
    repository, client = repo(tmp_path), Client()
    client.create_or_replace_inventory_item = lambda sku, payload, marketplace: (
        client.calls.append(("item", sku, payload, marketplace))
        or EbayInventoryItemWriteResult("partial", True)
    )

    result = create_pending_offer(2, 5, "EBAY_FR", dry_run(), client, repository)

    assert result.offer.status == "OFFER_CREATED"
    assert repository.events(2)[1]["event_type"] == "INVENTORY_ITEM_RECONCILED"
    assert repository.events(2)[1]["details"] == {
        "retryPerformed": True,
        "sku": "sku-1",
        "state": "partial",
    }

    # An interrupted run already past the Inventory Item phase must not PUT it again.
    repository2, client2 = repo(tmp_path / "resume"), Client()
    prepared = repository2.prepare(2, 5, "EBAY_FR", dry_run())
    repository2.transition(
        prepared, {"PREPARED"}, "INVENTORY_ITEM_CREATED",
        event_type="INVENTORY_ITEM_CREATED",
    )
    create_pending_offer(2, 5, "EBAY_FR", dry_run(), client2, repository2)
    assert not any(call[0] == "item" for call in client2.calls)


def test_repository_audits_deterministic_inventory_payload_upgrade(tmp_path):
    repository = repo(tmp_path)
    prepared = repository.prepare(2, 5, "EBAY_FR", dry_run())
    upgraded_payload = dict(prepared.inventory_payload)
    upgraded_payload["product"] = {
        **upgraded_payload["product"],
        "mpn": "Non applicable",
    }

    upgraded = repository.upgrade_inventory_payload(
        prepared,
        upgraded_payload,
        details={"mpn": "Non applicable"},
    )

    assert upgraded.inventory_payload["product"]["mpn"] == "Non applicable"
    assert repository.events(2)[-1]["event_type"] == "PRODUCT_IDENTIFIER_FALLBACK_APPLIED"


def test_repository_rebuilds_prepared_payloads_before_ebay_write(tmp_path):
    repository = repo(tmp_path)
    prepared = repository.prepare(2, 5, "EBAY_FR", dry_run())
    inventory = dict(prepared.inventory_payload)
    inventory["product"] = {**inventory["product"], "description": "<p>Short</p>"}
    offer = {**prepared.offer_payload, "listingDescription": "<div>long html</div>"}

    upgraded = repository.upgrade_payloads(
        prepared,
        inventory,
        offer,
        event_type="PUBLICATION_PAYLOAD_REBUILT",
        details={"sku": prepared.sku},
    )

    assert upgraded.inventory_payload["product"]["description"] == "<p>Short</p>"
    assert upgraded.offer_payload["listingDescription"] == "<div>long html</div>"
    assert repository.events(2)[-1]["event_type"] == "PUBLICATION_PAYLOAD_REBUILT"
