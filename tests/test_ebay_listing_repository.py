import json
from dataclasses import replace

import pytest
import sqlite3

from projects.seller_workspace.services.ebay.listing.models import (
    AspectProposal,
    CategoryResolution,
    ListingContractError,
    ListingProposal,
    PreparedListingDraft,
)
from projects.seller_workspace.services.ebay.listing.repository import (
    create_listing_draft,
    get_listing_draft,
    list_draft_review_events,
    record_draft_review,
)
from projects.seller_workspace.services.ebay.listing.review import build_draft_review_feedback
from projects.seller_workspace.services.ebay.listing.schema import initialize_draft_review_schema
from projects.seller_workspace.tests.sqlite_test_support import ensure_core_parent_tables


def draft(title="Generated title") -> PreparedListingDraft:
    return PreparedListingDraft(
        marketplace_id="EBAY_FR",
        source_id="source-1",
        category=CategoryResolution("123", "Reason", "Evidence"),
        proposal=ListingProposal(
            title=title,
            description="Description",
            aspects=(AspectProposal("Brand", "Acme", "Packaging"),),
            images=("https://images.example/one.jpg",),
            primary_image="https://images.example/one.jpg",
        ),
    )


def database(tmp_path):
    path = tmp_path / "database.db"
    ensure_core_parent_tables(path, shop_ids=(1, 11))
    initialize_draft_review_schema(database=path, backup_dir=tmp_path / "backups")
    return path


def test_create_and_accept_draft_preserves_review_history(tmp_path):
    path = database(tmp_path)
    generated = draft()
    stored = create_listing_draft(1, generated, database=path)

    feedback = build_draft_review_feedback(generated, decision="ACCEPT", reviewer="Alice")
    event = record_draft_review(stored.draft_id, feedback, database=path)

    current = get_listing_draft(stored.draft_id, database=path)
    assert current is not None
    assert current.status == "VALIDATED_DRAFT"
    assert current.review_count == 1
    assert current.proposed_snapshot == current.current_snapshot
    assert event.sequence == 1
    assert event.changes == ()
    assert list_draft_review_events(stored.draft_id, database=path) == (event,)


def test_correction_keeps_original_and_final_snapshots(tmp_path):
    path = database(tmp_path)
    generated = draft()
    stored = create_listing_draft(1, generated, database=path)
    corrected = replace(generated, proposal=replace(generated.proposal, title="Human title"))
    feedback = build_draft_review_feedback(
        generated,
        decision="CORRECT",
        reviewer="Alice",
        final=corrected,
        comment="More precise",
    )

    event = record_draft_review(stored.draft_id, feedback, database=path)
    current = get_listing_draft(stored.draft_id, database=path)

    assert current is not None
    assert current.status == "NEEDS_REVALIDATION"
    assert current.proposed_snapshot["proposal"]["title"] == "Generated title"
    assert current.current_snapshot["proposal"]["title"] == "Human title"
    assert event.changes[0]["field_path"] == "proposal.title"
    assert event.comment == "More precise"


def test_review_rejects_stale_snapshot_and_terminal_second_review(tmp_path):
    path = database(tmp_path)
    generated = draft()
    stored = create_listing_draft(1, generated, database=path)
    stale = draft(title="Stale title")
    stale_feedback = build_draft_review_feedback(stale, decision="ACCEPT", reviewer="Alice")

    with pytest.raises(ListingContractError, match="stale"):
        record_draft_review(stored.draft_id, stale_feedback, database=path)

    feedback = build_draft_review_feedback(generated, decision="REJECT", reviewer="Alice")
    record_draft_review(stored.draft_id, feedback, database=path)
    with pytest.raises(ListingContractError, match="not awaiting"):
        record_draft_review(stored.draft_id, feedback, database=path)


def _store_legacy_snapshot(path, draft_id, snapshot):
    payload = json.dumps(snapshot)
    with sqlite3.connect(path) as conn:
        conn.execute(
            """
            UPDATE ebayListingDrafts
            SET proposedSnapshotJson = ?, currentSnapshotJson = ?
            WHERE id = ?
            """,
            (payload, payload, draft_id),
        )


def test_accept_allows_canonical_equivalent_snapshot_without_description_template(tmp_path):
    path = database(tmp_path)
    generated = draft()
    stored = create_listing_draft(1, generated, database=path)
    legacy = dict(generated.to_dict())
    del legacy["description_template"]
    _store_legacy_snapshot(path, stored.draft_id, legacy)

    feedback = build_draft_review_feedback(generated, decision="ACCEPT", reviewer="Alice")
    event = record_draft_review(stored.draft_id, feedback, database=path)

    current = get_listing_draft(stored.draft_id, database=path)
    assert current is not None
    assert current.status == "VALIDATED_DRAFT"
    assert event.decision == "ACCEPT"


def test_reject_succeeds_when_stored_snapshot_round_trip_differs(tmp_path):
    path = database(tmp_path)
    generated = draft()
    stored = create_listing_draft(1, generated, database=path)
    legacy = dict(generated.to_dict())
    del legacy["description_template"]
    _store_legacy_snapshot(path, stored.draft_id, legacy)

    feedback = build_draft_review_feedback(generated, decision="REJECT", reviewer="Alice")
    record_draft_review(stored.draft_id, feedback, database=path)

    current = get_listing_draft(stored.draft_id, database=path)
    assert current is not None
    assert current.status == "REJECTED"


def test_create_draft_explains_missing_schema(tmp_path):
    with pytest.raises(ListingContractError, match="init_ebay_listing_schema.py"):
        create_listing_draft(1, draft(), database=tmp_path / "empty.db")
