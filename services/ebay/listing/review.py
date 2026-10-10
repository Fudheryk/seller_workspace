from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from projects.seller_workspace.services.ebay.listing.models import ListingContractError, PreparedListingDraft

REVIEW_DECISIONS = frozenset({"ACCEPT", "CORRECT", "REJECT"})
_MISSING = object()


@dataclass(frozen=True)
class DraftReviewChange:
    field_path: str
    operation: str
    proposed_value: Any
    final_value: Any


@dataclass(frozen=True)
class DraftReviewFeedback:
    decision: str
    reviewer: str
    comment: str | None
    resulting_status: str
    proposed_snapshot: dict[str, Any]
    final_snapshot: dict[str, Any] | None
    changes: tuple[DraftReviewChange, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision,
            "reviewer": self.reviewer,
            "comment": self.comment,
            "resulting_status": self.resulting_status,
            "proposed_snapshot": self.proposed_snapshot,
            "final_snapshot": self.final_snapshot,
            "changes": [asdict(change) for change in self.changes],
        }


def build_draft_review_feedback(
    proposed: PreparedListingDraft,
    *,
    decision: str,
    reviewer: str,
    final: PreparedListingDraft | None = None,
    comment: str | None = None,
    corrected_draft_validated: bool = False,
) -> DraftReviewFeedback:
    """Build field-level feedback without publishing or persisting it."""

    normalized_decision = decision.strip().upper()
    normalized_reviewer = reviewer.strip()
    normalized_comment = comment.strip() if comment and comment.strip() else None
    if normalized_decision not in REVIEW_DECISIONS:
        raise ListingContractError(f"review decision must be one of: {', '.join(sorted(REVIEW_DECISIONS))}")
    if not normalized_reviewer:
        raise ListingContractError("reviewer must be a non-empty string")
    if proposed.status != "NEEDS_REVIEW":
        raise ListingContractError("only a NEEDS_REVIEW draft can be reviewed")
    if corrected_draft_validated and normalized_decision != "CORRECT":
        raise ListingContractError("corrected_draft_validated is only valid for CORRECT")

    proposed_snapshot = proposed.to_dict()
    if normalized_decision == "CORRECT":
        if final is None:
            raise ListingContractError("a corrected final draft is required for CORRECT")
        _require_same_draft_identity(proposed, final)
        final_snapshot = final.to_dict()
        changes = tuple(_diff_values("", proposed_snapshot, final_snapshot))
        if not changes:
            raise ListingContractError("CORRECT requires at least one changed field")
        resulting_status = "VALIDATED_DRAFT" if corrected_draft_validated else "NEEDS_REVALIDATION"
    elif normalized_decision == "ACCEPT":
        if final is not None:
            raise ListingContractError("ACCEPT uses the proposed draft without a final override")
        final_snapshot = proposed_snapshot
        changes = ()
        resulting_status = "VALIDATED_DRAFT"
    else:
        if final is not None:
            raise ListingContractError("REJECT cannot include a final draft")
        final_snapshot = None
        changes = ()
        resulting_status = "REJECTED"

    return DraftReviewFeedback(
        decision=normalized_decision,
        reviewer=normalized_reviewer,
        comment=normalized_comment,
        resulting_status=resulting_status,
        proposed_snapshot=proposed_snapshot,
        final_snapshot=final_snapshot,
        changes=changes,
    )


def _require_same_draft_identity(
    proposed: PreparedListingDraft,
    final: PreparedListingDraft,
) -> None:
    if final.status != "NEEDS_REVIEW":
        raise ListingContractError("a corrected draft must still have NEEDS_REVIEW status")
    if final.source_id != proposed.source_id:
        raise ListingContractError("a review cannot change source_id")
    if final.marketplace_id != proposed.marketplace_id:
        raise ListingContractError("a review cannot change marketplace_id")
    if final.category.selected_category_id != proposed.category.selected_category_id:
        raise ListingContractError("a field review cannot change selected_category_id")


def _diff_values(path: str, proposed: Any, final: Any) -> list[DraftReviewChange]:
    if isinstance(proposed, dict) and isinstance(final, dict):
        changes = []
        for key in sorted(set(proposed) | set(final)):
            child_path = f"{path}.{key}" if path else key
            changes.extend(
                _diff_values(
                    child_path,
                    proposed.get(key, _MISSING),
                    final.get(key, _MISSING),
                )
            )
        return changes
    if path == "proposal.aspects" and isinstance(proposed, list) and isinstance(final, list):
        return _diff_aspects(path, proposed, final)
    if proposed == final:
        return []
    operation = "ADD" if proposed is _MISSING else "REMOVE" if final is _MISSING else "REPLACE"
    return [
        DraftReviewChange(
            field_path=path,
            operation=operation,
            proposed_value=None if proposed is _MISSING else proposed,
            final_value=None if final is _MISSING else final,
        )
    ]


def _diff_aspects(path: str, proposed: list[Any], final: list[Any]) -> list[DraftReviewChange]:
    proposed_by_name = _aspects_by_name(proposed)
    final_by_name = _aspects_by_name(final)
    changes = []
    for name in sorted(set(proposed_by_name) | set(final_by_name)):
        changes.extend(
            _diff_values(
                f"{path}[{name}]",
                proposed_by_name.get(name, _MISSING),
                final_by_name.get(name, _MISSING),
            )
        )
    return changes


def _aspects_by_name(values: list[Any]) -> dict[str, Any]:
    result = {}
    for value in values:
        if not isinstance(value, dict) or not isinstance(value.get("name"), str):
            raise ListingContractError("review aspect snapshots require a string name")
        name = value["name"]
        if name in result:
            raise ListingContractError(f"review aspect snapshot contains duplicate name: {name}")
        result[name] = value
    return result
