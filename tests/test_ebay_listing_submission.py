import sqlite3

import pytest

from projects.seller_workspace.services.ebay.inventory_client import EbayInventoryOffer
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing.publisher import PublicationDryRun
from projects.seller_workspace.services.ebay.listing.schema import EBAY_DRAFT_SUBMISSION_SCHEMA
from projects.seller_workspace.services.ebay.listing.submission import submit_unpublished_ebay_offer
from projects.seller_workspace.services.ebay.listing.submission_repository import EbayDraftSubmissionRepository


class Client:
    def __init__(self, offers=()):
        self.offers = offers
        self.calls = []

    def create_or_replace_inventory_item(self, sku, payload, marketplace):
        self.calls.append(("inventory", sku, marketplace))

    def get_offers(self, sku, marketplace):
        self.calls.append(("get_offers", sku, marketplace))
        return self.offers

    def create_offer(self, payload, marketplace):
        self.calls.append(("create_offer", payload["sku"], marketplace))
        return "new-offer"


def repository(tmp_path):
    database = tmp_path / "database.db"
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE ebayAccounts (id INTEGER PRIMARY KEY);
            CREATE TABLE ebayListingDrafts (id INTEGER PRIMARY KEY);
            INSERT INTO ebayAccounts VALUES (5);
            INSERT INTO ebayListingDrafts VALUES (2);
            """
            + EBAY_DRAFT_SUBMISSION_SCHEMA
        )
    return EbayDraftSubmissionRepository(database)


def dry_run(price="10.00"):
    return PublicationDryRun(
        "stable-sku",
        {"condition": "NEW"},
        {"sku": "stable-sku", "pricingSummary": {"price": {"value": price}}},
    )


def test_submission_creates_unpublished_offer_once_and_rerun_is_noop(tmp_path):
    repo = repository(tmp_path)
    client = Client()

    first = submit_unpublished_ebay_offer(2, 5, "EBAY_FR", dry_run(), client, repo)
    second = submit_unpublished_ebay_offer(2, 5, "EBAY_FR", dry_run(), client, repo)

    assert first.offer_created is True
    assert first.submission.offer_id == "new-offer"
    assert second.offer_reused is True
    assert second.inventory_item_written is False
    assert [call[0] for call in client.calls] == ["inventory", "get_offers", "create_offer"]


def test_submission_reuses_remote_offer_after_interrupted_run(tmp_path):
    repo = repository(tmp_path)
    repo.prepare(2, 5, "EBAY_FR", dry_run())
    existing = EbayInventoryOffer("remote-offer", "stable-sku", "EBAY_FR", "UNPUBLISHED")
    client = Client((existing,))

    result = submit_unpublished_ebay_offer(2, 5, "EBAY_FR", dry_run(), client, repo)

    assert result.offer_reused is True
    assert result.offer_created is False
    assert result.submission.offer_id == "remote-offer"
    assert [call[0] for call in client.calls] == ["inventory", "get_offers"]


def test_submission_refuses_to_mutate_payload_for_same_reviewed_draft(tmp_path):
    repo = repository(tmp_path)
    repo.prepare(2, 5, "EBAY_FR", dry_run())

    with pytest.raises(ListingContractError, match="different eBay submission payload"):
        repo.prepare(2, 5, "EBAY_FR", dry_run("11.00"))
