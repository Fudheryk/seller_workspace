#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def load_env_file(path: Path) -> None:
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_env_file(PROJECT_ROOT / "projects" / "infra" / ".env")

from projects.seller_workspace.core.database import DATABASE  # noqa: E402
from projects.seller_workspace.services.ebay.listing.models import (  # noqa: E402
    ListingContractError,
    parse_prepared_listing_draft,
)
from projects.seller_workspace.services.ebay.listing.repository import (  # noqa: E402
    get_listing_draft,
    list_draft_review_events,
    record_draft_review,
)
from projects.seller_workspace.services.ebay.listing.product_identifiers import (  # noqa: E402
    IDENTIFIER_FALLBACK_COMMENT,
    apply_unavailable_product_identifier,
)
from projects.seller_workspace.services.ebay.listing.review import build_draft_review_feedback  # noqa: E402
from projects.seller_workspace.services.ebay.listing.validator import (  # noqa: E402
    ListingValidationError,
    validate_human_corrected_listing_proposal,
    validate_listing_proposal,
)
from projects.seller_workspace.services.ebay.listing.workflow import build_persisted_listing_review_request  # noqa: E402
from projects.seller_workspace.services.ebay.taxonomy.client import EbayTaxonomyClient  # noqa: E402
from projects.seller_workspace.services.ebay.taxonomy.repository import TaxonomyRepository  # noqa: E402
from projects.seller_workspace.services.ebay.taxonomy.resolver import LazyTaxonomyResolver  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Inspect and review internal eBay listing drafts; never publishes to eBay."
    )
    parser.add_argument("--database", default=DATABASE, help="SQLite database path")
    subparsers = parser.add_subparsers(dest="command", required=True)

    for command, help_text in (
        ("show", "Display the current snapshot and immutable review history"),
        ("export", "Export the editable current review snapshot as JSON"),
    ):
        subparser = subparsers.add_parser(command, help=help_text)
        subparser.add_argument("--draft-id", type=int, required=True)
        if command == "export":
            subparser.add_argument("--output-json", type=Path, required=True)

    for command, help_text in (
        ("accept", "Strictly validate and accept the unchanged draft"),
        ("reject", "Reject the draft and record the reason"),
    ):
        subparser = subparsers.add_parser(command, help=help_text)
        subparser.add_argument("--draft-id", type=int, required=True)
        subparser.add_argument("--reviewer", required=True)
        subparser.add_argument("--comment")

    correct = subparsers.add_parser(
        "correct",
        help="Validate an edited exported snapshot and record every human correction",
    )
    correct.add_argument("--draft-id", type=int, required=True)
    correct.add_argument("--reviewer", required=True)
    correct.add_argument("--comment", required=True, help="Human evidence or correction rationale")
    correct.add_argument("--input-json", type=Path, required=True)
    return parser


def create_taxonomy(database: str | Path) -> LazyTaxonomyResolver:
    return LazyTaxonomyResolver(TaxonomyRepository(database), EbayTaxonomyClient())


def _require_stored_draft(draft_id: int, database: str | Path):
    if draft_id <= 0:
        raise ListingContractError("--draft-id must be greater than zero")
    stored = get_listing_draft(draft_id, database=database)
    if stored is None:
        raise ListingContractError(f"listing draft does not exist: {draft_id}")
    return stored


def _read_snapshot(path: Path):
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ListingContractError(f"review JSON file does not exist: {path}") from exc
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ListingContractError(f"unable to read review JSON: {path}") from exc
    return parse_prepared_listing_draft(payload)


def _corrected_aspect_names(proposed, final) -> frozenset[str]:
    proposed_by_name = {aspect.name: aspect for aspect in proposed.proposal.aspects}
    final_by_name = {aspect.name: aspect for aspect in final.proposal.aspects}
    return frozenset(
        name
        for name in set(proposed_by_name) | set(final_by_name)
        if proposed_by_name.get(name) != final_by_name.get(name)
    )


def run(args: argparse.Namespace) -> int:
    stored = _require_stored_draft(args.draft_id, args.database)
    if args.command == "show":
        history = [asdict(event) for event in list_draft_review_events(args.draft_id, database=args.database)]
        return render(
            {
                "draft_id": stored.draft_id,
                "shop_id": stored.shop_id,
                "status": stored.status,
                "review_count": stored.review_count,
                "current_snapshot": stored.current_snapshot,
                "review_history": history,
            }
        )
    if args.command == "export":
        write_json(args.output_json, stored.current_snapshot)
        return render({"draft_id": stored.draft_id, "status": stored.status, "output_json": str(args.output_json)})

    proposed = parse_prepared_listing_draft(stored.current_snapshot)
    if args.command == "reject":
        feedback = build_draft_review_feedback(
            proposed,
            decision="REJECT",
            reviewer=args.reviewer,
            comment=args.comment,
        )
    else:
        _, persisted, request = build_persisted_listing_review_request(
            args.draft_id,
            create_taxonomy(args.database),
            database=args.database,
        )
        if persisted != proposed:
            raise ListingContractError("listing draft changed while review validation was being prepared")
        if args.command == "accept":
            filled, mpn_aspect = apply_unavailable_product_identifier(proposed)
            if mpn_aspect:
                validate_human_corrected_listing_proposal(
                    request,
                    filled.proposal,
                    corrected_aspect_names={mpn_aspect},
                )
                feedback = build_draft_review_feedback(
                    proposed,
                    decision="CORRECT",
                    reviewer=args.reviewer,
                    final=filled,
                    comment=args.comment or IDENTIFIER_FALLBACK_COMMENT,
                    corrected_draft_validated=True,
                )
            else:
                validate_listing_proposal(request, proposed.proposal)
                feedback = build_draft_review_feedback(
                    proposed,
                    decision="ACCEPT",
                    reviewer=args.reviewer,
                    comment=args.comment,
                )
        elif args.command == "correct":
            final = _read_snapshot(args.input_json)
            if not args.comment.strip():
                raise ListingContractError("--comment must describe the human correction evidence")
            corrected_aspects = _corrected_aspect_names(proposed, final)
            validate_human_corrected_listing_proposal(
                request,
                final.proposal,
                corrected_aspect_names=corrected_aspects,
            )
            feedback = build_draft_review_feedback(
                proposed,
                decision="CORRECT",
                reviewer=args.reviewer,
                final=final,
                comment=args.comment,
                corrected_draft_validated=True,
            )
        else:
            raise ListingContractError(f"unsupported command: {args.command}")

    event = record_draft_review(args.draft_id, feedback, database=args.database)
    return render(
        {
            "draft_id": args.draft_id,
            "decision": event.decision,
            "status": event.resulting_status,
            "review_sequence": event.sequence,
            "changes": list(event.changes),
        }
    )


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def render(payload: dict) -> int:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def main(argv=None) -> int:
    try:
        return run(build_parser().parse_args(argv))
    except (ListingContractError, ListingValidationError, ValueError) as exc:
        print(f"Review error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"Technical error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
