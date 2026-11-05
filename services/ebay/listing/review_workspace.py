from __future__ import annotations

import json
import re
from html import unescape
from pathlib import Path
from typing import Any

from projects.seller_workspace.core.database import DATABASE, connect_database, sqlite3
from projects.seller_workspace.services.ebay.client import EbayApiError, EbayConfigurationError
from projects.seller_workspace.services.ebay.listing.aspect_completion import (
    MissingRequiredAspectsError,
    OPERATOR_ASPECT_COMMENT,
    apply_operator_aspect_values,
    attested_aspect_names,
    missing_required_aspects,
    prepare_review_listing_draft,
    review_required_aspect_fields,
)
from projects.seller_workspace.services.ebay.listing.assisted_publication_service import (
    PUBLICATION_IMMEDIATE,
    confirm_assisted_publication,
    prepare_assisted_publication,
)
from projects.seller_workspace.services.ebay.listing.models import ListingContractError, parse_prepared_listing_draft
from projects.seller_workspace.services.ebay.listing.product_identifiers import ensure_brand_mpn_requirement
from projects.seller_workspace.services.ebay.listing.repository import (
    StoredListingDraft,
    get_listing_draft,
    get_listing_draft_product_id,
    get_product_source,
    record_draft_review,
    reopen_validated_listing_draft,
    save_listing_draft_current_snapshot,
)
from projects.seller_workspace.services.ebay.listing.review import DraftReviewFeedback, build_draft_review_feedback
from projects.seller_workspace.services.ebay.listing.schema import DRAFT_REVIEW_SCHEMA
from projects.seller_workspace.services.ebay.listing.shop_pricing import (
    calculate_shop_selling_price,
    get_shop_listing_pricing,
)
from projects.seller_workspace.services.ebay.listing.validator import (
    ListingValidationError,
    validate_human_corrected_listing_proposal,
    validate_listing_proposal,
)
from projects.seller_workspace.services.ebay.listing.workflow import build_persisted_listing_review_request

REVIEWABLE_STATUSES = frozenset({"NEEDS_REVIEW", "NEEDS_REVALIDATION"})
_TAG_RE = re.compile(r"<[^>]+>")
_BREAK_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
_PARA_RE = re.compile(r"</p>", re.IGNORECASE)


def ensure_listing_draft_review_state_schema(database: str | Path = DATABASE) -> None:
    with connect_database(database) as conn:
        conn.executescript(DRAFT_REVIEW_SCHEMA)


def list_shop_review_drafts(shop_id: int, *, database: str | Path = DATABASE) -> list[dict[str, Any]]:
    """Return internal drafts waiting for reread, completion, or another publish attempt."""

    ensure_listing_draft_review_state_schema(database)
    with connect_database(database) as conn:
        if not _table_exists(conn, "ebayListingDrafts"):
            return []
        has_sources = _table_exists(conn, "ebayListingDraftSources")
        has_state = _table_exists(conn, "ebayListingDraftReviewState")
        source_join = ""
        source_select = "NULL, NULL"
        if has_sources and _table_exists(conn, "ebayProductDrafts") and _table_exists(
            conn, "ebaySourceCaptures"
        ):
            source_select = "c.sourceUrl, c.sourceType"
            source_join = """
                LEFT JOIN ebayListingDraftSources link ON link.listingDraftId = d.id
                LEFT JOIN ebayProductDrafts p ON p.id = link.productDraftId
                LEFT JOIN ebaySourceCaptures c ON c.id = p.sourceCaptureId
            """
        state_select = "NULL, NULL"
        state_join = ""
        if has_state:
            state_select = "s.lastError, s.lastErrorCode"
            state_join = "LEFT JOIN ebayListingDraftReviewState s ON s.listingDraftId = d.id"
        rows = conn.execute(
            f"""
            SELECT d.id, d.marketplaceId, d.sourceId, d.status, d.currentSnapshotJson,
                   d.updated, {source_select}, {state_select}
            FROM ebayListingDrafts d
            {source_join}
            {state_join}
            WHERE d.shopId=? AND d.status IN ('NEEDS_REVIEW', 'NEEDS_REVALIDATION')
            ORDER BY d.updated DESC, d.id DESC
            LIMIT 50
            """,
            (shop_id,),
        ).fetchall()
    return [_serialize_review_card(row) for row in rows]


def get_shop_review_draft(
    shop_id: int,
    draft_id: int,
    taxonomy,
    *,
    database: str | Path = DATABASE,
) -> dict[str, Any]:
    stored = _require_review_draft(shop_id, draft_id, database=database)
    prepared = _prepared_review_draft(stored, taxonomy, database=database)
    return _serialize_review_detail(stored, prepared, database=database)


def complete_shop_review_draft(
    shop_id: int,
    draft_id: int,
    taxonomy,
    aspects: object,
    *,
    database: str | Path = DATABASE,
) -> dict[str, Any]:
    stored = _require_review_draft(shop_id, draft_id, database=database)
    prepared = _prepared_review_draft(stored, taxonomy, database=database)
    if prepared["request"] is None:
        raise ListingContractError("listing draft has no canonical product lineage")
    working, request = ensure_brand_mpn_requirement(prepared["original"], prepared["request"])
    filled, _ = apply_operator_aspect_values(
        working,
        request,
        aspects,
        require_complete=False,
    )
    if filled.proposal != working.proposal:
        save_listing_draft_current_snapshot(draft_id, filled.to_dict(), database=database)
        clear_review_last_error(draft_id, database=database)
    stored = get_listing_draft(draft_id, database=database)
    if stored is None:
        raise ListingContractError(f"unable to reload listing draft {draft_id}")
    prepared = _prepared_review_draft(stored, taxonomy, database=database)
    return _serialize_review_detail(stored, prepared, database=database)


def reject_shop_review_draft(
    shop_id: int,
    draft_id: int,
    *,
    comment: str | None = None,
    database: str | Path = DATABASE,
) -> dict[str, Any]:
    stored = _require_review_draft(shop_id, draft_id, database=database)
    normalized_comment = comment.strip() if comment and comment.strip() else None
    feedback = DraftReviewFeedback(
        decision="REJECT",
        reviewer=f"workspace-shop-{shop_id}",
        comment=normalized_comment,
        resulting_status="REJECTED",
        proposed_snapshot=stored.current_snapshot,
        final_snapshot=None,
        changes=(),
    )
    record_draft_review(draft_id, feedback, database=database)
    clear_review_last_error(draft_id, database=database)
    return {"listingDraftId": draft_id, "status": "REJECTED"}


def publish_shop_review_draft(
    shop_id: int,
    draft_id: int,
    taxonomy,
    *,
    aspects: object | None = None,
    database: str | Path = DATABASE,
) -> dict[str, Any]:
    stored = _require_review_draft(shop_id, draft_id, database=database)
    if aspects:
        complete_shop_review_draft(shop_id, draft_id, taxonomy, aspects, database=database)
        stored = _require_review_draft(shop_id, draft_id, database=database)
    prepared = _prepared_review_draft(stored, taxonomy, database=database)
    if not prepared["source_url"]:
        error = ListingContractError("supplier source URL is required before publication")
        _remember_publish_failure(draft_id, error, {"code": "source_url_missing"}, database)
        raise error
    missing = prepared["missing"]
    if missing:
        error = MissingRequiredAspectsError(missing, prepared.get("form_fields") or missing)
        _remember_publish_failure(draft_id, error, error.to_api_extra(), database)
        raise error
    try:
        accepted = validate_and_accept_listing_draft(
            draft_id,
            shop_id,
            taxonomy,
            reviewer=f"workspace-shop-{shop_id}",
            accept_comment="Workspace Review: publish a complete live listing",
            database=database,
        )
        prepare_assisted_publication(
            accepted,
            publication_mode=PUBLICATION_IMMEDIATE,
            database=database,
        )
        result = confirm_assisted_publication(
            accepted,
            publication_mode=PUBLICATION_IMMEDIATE,
            database=database,
        )
        clear_review_last_error(draft_id, database=database)
        return result
    except MissingRequiredAspectsError as exc:
        _remember_publish_failure(draft_id, exc, exc.to_api_extra(), database)
        raise
    except (ListingContractError, ListingValidationError, EbayApiError, EbayConfigurationError, ValueError) as exc:
        _reopen_if_validated(draft_id, database)
        _remember_publish_failure(draft_id, exc, {"code": "publish_failed"}, database)
        raise


def validate_and_accept_listing_draft(
    draft_id: int,
    shop_id: int,
    taxonomy,
    *,
    operator_aspects: object | None = None,
    reviewer: str | None = None,
    accept_comment: str | None = None,
    database: str | Path = DATABASE,
) -> StoredListingDraft:
    """Fill required aspects, then ACCEPT/CORRECT into VALIDATED_DRAFT."""

    stored = get_listing_draft(draft_id, database=database)
    if stored is None or stored.shop_id != shop_id:
        raise PermissionError("listing draft does not belong to this shop")
    reviewer = reviewer or f"extension-shop-{shop_id}"
    accept_comment = accept_comment or (
        "Explicit extension action: create an eBay seller draft for manual review"
    )
    if stored.status == "VALIDATED_DRAFT":
        prepared = _prepared_review_draft(stored, taxonomy, database)
        if operator_aspects is None and not prepared["missing"] and prepared["working"] == prepared["original"]:
            return stored
        if operator_aspects is not None and not prepared["missing"]:
            raise ListingContractError("listing draft is already validated")
        stored = reopen_validated_listing_draft(draft_id, database=database)
    if stored.status not in REVIEWABLE_STATUSES:
        raise ListingContractError(
            f"listing draft {draft_id} cannot be submitted from status {stored.status}"
        )
    _, original, review_request = build_persisted_listing_review_request(
        draft_id,
        taxonomy,
        database=database,
    )
    working, review_request = ensure_brand_mpn_requirement(original, review_request)
    filled, fact_names = prepare_review_listing_draft(working, review_request)
    corrected_names = set(fact_names)
    if operator_aspects is not None:
        filled, operator_names = apply_operator_aspect_values(
            filled, review_request, operator_aspects
        )
        corrected_names.update(operator_names)
    missing = missing_required_aspects(filled.proposal, review_request)
    if missing:
        raise MissingRequiredAspectsError(
            missing,
            review_required_aspect_fields(filled.proposal, review_request),
        )
    corrected_names.update(attested_aspect_names(filled.proposal, review_request))
    proposal_changed = filled.proposal != original.proposal
    if proposal_changed:
        if corrected_names:
            validate_human_corrected_listing_proposal(
                review_request,
                filled.proposal,
                corrected_aspect_names=corrected_names,
            )
        else:
            validate_listing_proposal(review_request, filled.proposal)
        comment = OPERATOR_ASPECT_COMMENT
        if fact_names and not operator_aspects:
            comment = "Source facts filled required eBay aspects"
        elif not corrected_names:
            comment = "Automatic required-aspect completion and source evidence repair"
        feedback = build_draft_review_feedback(
            original,
            decision="CORRECT",
            reviewer=reviewer,
            final=filled,
            comment=comment,
            corrected_draft_validated=True,
        )
    else:
        if corrected_names:
            validate_human_corrected_listing_proposal(
                review_request,
                original.proposal,
                corrected_aspect_names=corrected_names,
            )
        else:
            validate_listing_proposal(review_request, original.proposal)
        feedback = build_draft_review_feedback(
            original,
            decision="ACCEPT",
            reviewer=reviewer,
            comment=accept_comment,
        )
    record_draft_review(draft_id, feedback, database=database)
    accepted = get_listing_draft(draft_id, database=database)
    if accepted is None or accepted.status != "VALIDATED_DRAFT":
        raise ListingContractError("unable to validate the internal draft")
    return accepted


def missing_required_aspects_for_draft(
    draft_id: int,
    taxonomy,
    *,
    database: str | Path = DATABASE,
) -> list[dict]:
    _, original, review_request = build_persisted_listing_review_request(
        draft_id,
        taxonomy,
        database=database,
    )
    working, review_request = ensure_brand_mpn_requirement(original, review_request)
    filled, _ = prepare_review_listing_draft(working, review_request)
    return missing_required_aspects(filled.proposal, review_request)


def save_review_last_error(
    draft_id: int,
    message: str,
    extra: dict[str, Any] | None = None,
    *,
    database: str | Path = DATABASE,
) -> None:
    ensure_listing_draft_review_state_schema(database)
    extra = extra or {}
    with connect_database(database) as conn:
        conn.execute(
            """
            INSERT INTO ebayListingDraftReviewState (
                listingDraftId, lastError, lastErrorCode, lastErrorDetailsJson
            ) VALUES (?, ?, ?, ?)
            ON CONFLICT(listingDraftId) DO UPDATE SET
                lastError = excluded.lastError,
                lastErrorCode = excluded.lastErrorCode,
                lastErrorDetailsJson = excluded.lastErrorDetailsJson,
                updated = strftime('%s', 'now')
            """,
            (
                draft_id,
                message,
                str(extra.get("code") or "") or None,
                json.dumps(extra, ensure_ascii=False),
            ),
        )


def clear_review_last_error(draft_id: int, *, database: str | Path = DATABASE) -> None:
    ensure_listing_draft_review_state_schema(database)
    with connect_database(database) as conn:
        conn.execute(
            "DELETE FROM ebayListingDraftReviewState WHERE listingDraftId = ?",
            (draft_id,),
        )


def _require_review_draft(
    shop_id: int,
    draft_id: int,
    *,
    database: str | Path,
) -> StoredListingDraft:
    stored = get_listing_draft(draft_id, database=database)
    if stored is None or stored.shop_id != shop_id:
        raise PermissionError("listing draft does not belong to this shop")
    if stored.status not in REVIEWABLE_STATUSES:
        raise ListingContractError(
            f"listing draft {draft_id} cannot be reviewed from status {stored.status}"
        )
    return stored


def _prepared_review_draft(stored: StoredListingDraft, taxonomy, database: str | Path) -> dict[str, Any]:
    source_url = None
    source_type = None
    source_title = None
    try:
        product_draft_id = get_listing_draft_product_id(stored.draft_id, database=database)
        source = get_product_source(product_draft_id, database=database)
    except (ListingContractError, sqlite3.OperationalError):
        source = None
        product_draft_id = None
    if source is not None:
        source_url = source.source_url
        source_type = source.source_type
        canonical = source.canonical_payload if isinstance(source.canonical_payload, dict) else {}
        source_title = str(canonical.get("title") or "")
    original = parse_prepared_listing_draft(stored.current_snapshot)
    working = original
    review_request = None
    missing: list[dict] = []
    form_fields: list[dict] = []
    if source is not None:
        _, original, review_request = build_persisted_listing_review_request(
            stored.draft_id,
            taxonomy,
            database=database,
        )
        working, review_request = ensure_brand_mpn_requirement(original, review_request)
        working, _ = prepare_review_listing_draft(working, review_request)
        missing = missing_required_aspects(working.proposal, review_request)
        form_fields = review_required_aspect_fields(working.proposal, review_request)
    return {
        "original": original,
        "working": working,
        "request": review_request,
        "missing": missing,
        "form_fields": form_fields,
        "source_url": source_url,
        "source_type": source_type,
        "source_title": source_title,
        "product_draft_id": product_draft_id,
        "source": source,
    }


def _serialize_review_card(row) -> dict[str, Any]:
    try:
        snapshot = json.loads(row[4])
    except (TypeError, json.JSONDecodeError):
        snapshot = {}
    proposal = snapshot.get("proposal") if isinstance(snapshot, dict) else {}
    if not isinstance(proposal, dict):
        proposal = {}
    images = proposal.get("images")
    first_image = images[0] if isinstance(images, list) and images and isinstance(images[0], str) else ""
    source_url = str(row[6] or "") if len(row) > 6 and row[6] else ""
    last_error = str(row[8]) if len(row) > 8 and row[8] else None
    return {
        "listingDraftId": int(row[0]),
        "marketplaceId": str(row[1]),
        "sourceId": str(row[2]),
        "status": str(row[3]),
        "title": str(proposal.get("title") or row[2]),
        "image": first_image,
        "updatedAt": int(row[5]),
        "sourceUrl": source_url or None,
        "sourceType": str(row[7]) if len(row) > 7 and row[7] else None,
        "lastError": last_error,
        "lastErrorCode": str(row[9]) if len(row) > 9 and row[9] else None,
        "readyToPublish": bool(source_url),
    }


def _serialize_review_detail(
    stored: StoredListingDraft,
    prepared: dict[str, Any],
    *,
    database: str | Path,
) -> dict[str, Any]:
    proposal = prepared["working"].proposal
    missing = prepared["missing"]
    form_fields = prepared.get("form_fields") or missing
    source_url = prepared["source_url"]
    last_error, last_error_code, last_error_details = _load_review_last_error(
        stored.draft_id, database=database
    )
    pricing = _draft_pricing(stored.shop_id, prepared.get("source"), database=database)
    form_names = {item["name"] for item in form_fields}
    filled_aspects = [
        {"name": aspect.name, "value": aspect.value}
        for aspect in proposal.aspects
        if aspect.value and aspect.name not in form_names
    ]
    return {
        "listingDraftId": stored.draft_id,
        "marketplaceId": stored.marketplace_id,
        "sourceId": stored.source_id,
        "status": stored.status,
        "title": proposal.title,
        "description": _plain_description(proposal.description),
        "images": list(proposal.images),
        "primaryImage": proposal.primary_image,
        "aspects": filled_aspects,
        "missingRequiredAspects": form_fields,
        "sourceUrl": source_url,
        "sourceType": prepared["source_type"],
        "sourceTitle": prepared["source_title"],
        "readyToPublish": not missing and bool(source_url),
        "lastError": last_error,
        "lastErrorCode": last_error_code,
        "lastErrorDetails": last_error_details,
        "updatedAt": stored.updated,
        **pricing,
    }


def _draft_pricing(shop_id: int, source, database: str | Path) -> dict[str, Any]:
    payload = source.raw_payload if source is not None and isinstance(source.raw_payload, dict) else {}
    cost = payload.get("source_price")
    currency = str(payload.get("source_currency") or "")
    selling = None
    selling_currency = currency
    try:
        pricing = get_shop_listing_pricing(shop_id, database=database)
        if pricing is not None and cost not in {None, ""}:
            selling = calculate_shop_selling_price(cost, pricing)
            selling_currency = pricing.currency_code
    except (ListingContractError, Exception):
        selling = None
    return {
        "sourceCost": str(cost) if cost not in {None, ""} else None,
        "sourceCurrency": currency or None,
        "sellingPrice": format(selling, "f") if selling is not None else None,
        "sellingCurrency": selling_currency or None,
    }


def _load_review_last_error(
    draft_id: int, *, database: str | Path
) -> tuple[str | None, str | None, dict[str, Any]]:
    ensure_listing_draft_review_state_schema(database)
    with connect_database(database) as conn:
        if not _table_exists(conn, "ebayListingDraftReviewState"):
            return None, None, {}
        row = conn.execute(
            """
            SELECT lastError, lastErrorCode, lastErrorDetailsJson
            FROM ebayListingDraftReviewState
            WHERE listingDraftId = ?
            """,
            (draft_id,),
        ).fetchone()
    if not row:
        return None, None, {}
    try:
        details = json.loads(row[2] or "{}")
    except (TypeError, json.JSONDecodeError):
        details = {}
    if not isinstance(details, dict):
        details = {}
    return (
        str(row[0]) if row[0] else None,
        str(row[1]) if row[1] else None,
        details,
    )


def _remember_publish_failure(
    draft_id: int,
    exc: BaseException,
    extra: dict[str, Any],
    database: str | Path,
) -> None:
    save_review_last_error(draft_id, str(exc), extra, database=database)


def _reopen_if_validated(draft_id: int, database: str | Path) -> None:
    stored = get_listing_draft(draft_id, database=database)
    if stored is not None and stored.status == "VALIDATED_DRAFT":
        reopen_validated_listing_draft(draft_id, database=database)


def _plain_description(value: str) -> str:
    text = _BREAK_RE.sub("\n", value or "")
    text = _PARA_RE.sub("\n", text)
    text = _TAG_RE.sub("", text)
    return unescape(text).strip()


def _table_exists(conn, table: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table,),
    ).fetchone() is not None
