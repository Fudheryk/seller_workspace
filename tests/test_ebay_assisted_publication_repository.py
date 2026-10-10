import sqlite3

from projects.seller_workspace.services.ebay.listing.assisted_publication_repository import (
    AssistedPublicationRepository,
    workflow_to_dict,
)
from projects.seller_workspace.services.ebay.listing.schema import ASSISTED_PUBLICATION_SCHEMA


def test_workflow_persists_fee_progress_and_remote_ids(tmp_path):
    database = tmp_path / "workflow.db"
    with sqlite3.connect(database) as conn:
        conn.executescript(
            "CREATE TABLE quantities (id INTEGER PRIMARY KEY, label TEXT UNIQUE, featureId INTEGER NOT NULL);"
            "CREATE TABLE ebayListingDrafts (id INTEGER PRIMARY KEY);"
            + ASSISTED_PUBLICATION_SCHEMA
        )
        conn.execute("INSERT INTO ebayListingDrafts VALUES (7)")

    repository = AssistedPublicationRepository(database)
    repository.set_status(7, "ESTIMATING_FEES")
    awaiting = repository.set_status(
        7,
        "AWAITING_CONFIRMATION",
        fee_estimate={"total": {"value": "0.35", "currency": "EUR"}},
    )
    completed = repository.set_status(
        7,
        "COMPLETED",
        offer_id="offer-7",
        listing_id="123456789",
        product_id=42,
    )

    assert awaiting.fee_estimate["total"]["value"] == "0.35"
    assert workflow_to_dict(completed) == {
        "draftId": 7,
        "status": "COMPLETED",
        "feeEstimate": {"total": {"currency": "EUR", "value": "0.35"}},
        "offerId": "offer-7",
        "listingId": "123456789",
        "productId": 42,
        "lastError": None,
        "updated": completed.updated,
    }
    with sqlite3.connect(database) as conn:
        assert conn.execute("SELECT label, featureId FROM quantities").fetchall() == [
            ("Validation req.", 4)
        ]


def test_validation_required_quantity_migration_is_idempotent(tmp_path):
    database = tmp_path / "workflow.db"
    with sqlite3.connect(database) as conn:
        conn.executescript(
            "CREATE TABLE quantities (id INTEGER PRIMARY KEY, label TEXT UNIQUE, featureId INTEGER NOT NULL);"
            "CREATE TABLE ebayListingDrafts (id INTEGER PRIMARY KEY);"
            + ASSISTED_PUBLICATION_SCHEMA
            + ASSISTED_PUBLICATION_SCHEMA
        )
        rows = conn.execute("SELECT label, featureId FROM quantities").fetchall()
    assert rows == [("Validation req.", 4)]
