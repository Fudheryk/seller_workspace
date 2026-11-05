from decimal import Decimal

import pytest

from projects.seller_workspace.services.ebay.client import EbayApiError
from projects.seller_workspace.services.ebay.listing.item_draft import ItemDraftPreparation
from projects.seller_workspace.services.ebay.listing.item_draft_client import CreatedItemDraft
from projects.seller_workspace.services.ebay.listing.item_draft_repository import ItemDraftSubmissionRepository
from projects.seller_workspace.services.ebay.listing.item_draft_submission import submit_item_draft
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing.schema import EBAY_ITEM_DRAFT_SCHEMA
from projects.seller_workspace.core.database import sqlite3
from projects.seller_workspace.tests.sqlite_test_support import ensure_core_parent_tables


def preparation():
    return ItemDraftPreparation(
        {"categoryId": "15280"},
        Decimal("100"),
        "GBP",
        Decimal("3"),
        Decimal("300"),
        "EUR",
    )


class Client:
    def __init__(self, error=False):
        self.calls = 0
        self.error = error

    def create_item_draft(self, payload, marketplace_id):
        self.calls += 1
        if self.error:
            raise EbayApiError("uncertain")
        return CreatedItemDraft("draft-1", "https://ebay.example/draft-1", None)


def repository(tmp_path):
    database = tmp_path / "database.db"
    ensure_core_parent_tables(database, shop_ids=(1, 11))
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE ebayAccounts (
                id INTEGER PRIMARY KEY
            );

            CREATE TABLE ebayListingDrafts (
                id INTEGER PRIMARY KEY
            );

            INSERT INTO ebayAccounts(id) VALUES (1);
            INSERT INTO ebayListingDrafts(id) VALUES (2);
            """
        )
        conn.executescript(EBAY_ITEM_DRAFT_SCHEMA)
    return ItemDraftSubmissionRepository(database)


def test_submit_is_locally_idempotent_and_never_publishes(tmp_path):
    repo = repository(tmp_path)
    client = Client()

    first = submit_item_draft(2, 1, "EBAY_FR", preparation(), client, repo)
    second = submit_item_draft(2, 1, "EBAY_FR", preparation(), client, repo)

    assert first.created is True
    assert second.reused is True
    assert client.calls == 1
    assert second.submission.item_draft_id == "draft-1"


def test_uncertain_failure_is_recorded_and_blocks_automatic_duplicate(tmp_path):
    repo = repository(tmp_path)
    with pytest.raises(EbayApiError, match="uncertain"):
        submit_item_draft(2, 1, "EBAY_FR", preparation(), Client(error=True), repo)

    with pytest.raises(ListingContractError, match="uncertain outcome"):
        submit_item_draft(2, 1, "EBAY_FR", preparation(), Client(), repo)
