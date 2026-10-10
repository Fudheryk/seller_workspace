from dataclasses import replace

import pytest

from projects.seller_workspace.services.ebay.listing.models import (
    AspectProposal,
    CategoryResolution,
    ListingContractError,
    ListingProposal,
    PreparedListingDraft,
)
from projects.seller_workspace.services.ebay.listing.review import build_draft_review_feedback


def draft() -> PreparedListingDraft:
    return PreparedListingDraft(
        marketplace_id="EBAY_FR",
        source_id="source-1",
        category=CategoryResolution("123", "Initial reason", "Source title"),
        proposal=ListingProposal(
            title="Initial title",
            description="Initial description",
            aspects=(AspectProposal("Brand", "Acme", "Brand on product"),),
            images=("https://images.example/one.jpg", "https://images.example/two.jpg"),
            primary_image="https://images.example/one.jpg",
        ),
    )


def test_accept_preserves_proposal_without_changes():
    feedback = build_draft_review_feedback(draft(), decision="accept", reviewer=" Alice ")

    assert feedback.decision == "ACCEPT"
    assert feedback.reviewer == "Alice"
    assert feedback.resulting_status == "VALIDATED_DRAFT"
    assert feedback.final_snapshot == feedback.proposed_snapshot
    assert feedback.changes == ()


def test_correction_records_field_level_feedback():
    proposed = draft()
    corrected = replace(
        proposed,
        proposal=replace(
            proposed.proposal,
            title="Corrected title",
            aspects=(AspectProposal("Brand", "Better Brand", "Label photo"),),
            images=("https://images.example/two.jpg", "https://images.example/one.jpg"),
            primary_image="https://images.example/two.jpg",
        ),
    )

    feedback = build_draft_review_feedback(
        proposed,
        decision="CORRECT",
        reviewer="alice@example.test",
        final=corrected,
        comment="Verified against packaging",
    )

    changes = {change.field_path: change for change in feedback.changes}
    assert changes["proposal.title"].final_value == "Corrected title"
    assert changes["proposal.aspects[Brand].value"].final_value == "Better Brand"
    assert changes["proposal.images"].operation == "REPLACE"
    assert changes["proposal.primary_image"].final_value.endswith("two.jpg")
    assert feedback.resulting_status == "NEEDS_REVALIDATION"


def test_reject_has_no_final_snapshot_and_keeps_comment():
    feedback = build_draft_review_feedback(
        draft(),
        decision="REJECT",
        reviewer="Alice",
        comment="Wrong product",
    )

    assert feedback.resulting_status == "REJECTED"
    assert feedback.final_snapshot is None
    assert feedback.comment == "Wrong product"


@pytest.mark.parametrize(
    ("decision", "final", "message"),
    [
        ("CORRECT", None, "final draft is required"),
        ("UNKNOWN", None, "decision must be one of"),
    ],
)
def test_review_rejects_invalid_decision_contract(decision, final, message):
    with pytest.raises(ListingContractError, match=message):
        build_draft_review_feedback(draft(), decision=decision, reviewer="Alice", final=final)


def test_review_rejects_identity_changes_and_empty_correction():
    proposed = draft()
    with pytest.raises(ListingContractError, match="source_id"):
        build_draft_review_feedback(
            proposed,
            decision="CORRECT",
            reviewer="Alice",
            final=replace(proposed, source_id="another-source"),
        )
    with pytest.raises(ListingContractError, match="at least one changed field"):
        build_draft_review_feedback(
            proposed,
            decision="CORRECT",
            reviewer="Alice",
            final=proposed,
        )
