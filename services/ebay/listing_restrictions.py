from __future__ import annotations

import json
import time
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, connect_database, sqlite3
from projects.seller_workspace.services.ebay.activity import record_activity_event
from projects.seller_workspace.services.ebay.listing_history import (
    archive_listing,
    initialize_listing_history,
)
from projects.seller_workspace.services.ebay.listing_protection import (
    POLICY_VIOLATION,
    get_listing_protection,
    initialize_listing_protection_table,
    protect_listing,
)
from projects.seller_workspace.services.ebay.supplier_product_guard import (
    activate_policy_block,
    resolve_listing_source_identity,
)

RESTRICTION_ACTIVE = "EBAY_RESTRICTION_ACTIVE"
REMOVED = "removed"
CORRECTABLE = "correctable"


def restriction_substatus(*, admin_ended: bool, listing_on_hold: bool, listing_status: str) -> str:
    status = str(listing_status or "").strip().casefold()
    if admin_ended or status in {"ended", "completed"}:
        return REMOVED
    if listing_on_hold:
        return CORRECTABLE
    return CORRECTABLE


def record_restriction_detection(
    shop_id: int,
    ebay_id: str,
    *,
    substatus: str,
    marketplace_id: str = "",
    policy_id: str = "",
    policy_text: str = "",
    source: str,
    observed_at: int | None = None,
    fallback: dict | None = None,
    database: str | Path = DATABASE,
) -> bool:
    """Record one immutable detection per restriction episode and subtype."""

    if substatus not in {REMOVED, CORRECTABLE}:
        raise ValueError("restriction substatus must be removed or correctable")
    moment = int(observed_at or time.time())
    initialize_listing_protection_table(database)
    initialize_listing_history(database)
    existing = get_listing_protection(shop_id, ebay_id, database=database)
    episode = existing.blocked_at if existing and existing.reason == POLICY_VIOLATION else moment
    source_key = f"ebay_restriction_detected:{shop_id}:{ebay_id}:{episode}:{substatus}"
    with connect_database(database) as conn:
        already = conn.execute(
            "SELECT 1 FROM ebayActivityEvents WHERE shopId=? AND sourceKey=? LIMIT 1",
            (int(shop_id), source_key),
        ).fetchone() if _table_exists(conn, "ebayActivityEvents") else None
    if already:
        return False
    details = {
        **(fallback if isinstance(fallback, dict) else {}),
        "restrictionState": RESTRICTION_ACTIVE,
        "restrictionSubstatus": substatus,
        "policyId": str(policy_id or ""),
        "policyText": str(policy_text or ""),
        "marketplaceId": str(marketplace_id or "EBAY_UNKNOWN"),
        "firstDetectedAt": episode,
        "lastDetectedAt": moment,
    }
    protection = protect_listing(
        int(shop_id), str(ebay_id), POLICY_VIOLATION,
        source=source, details=details, database=database,
    )
    if existing is None or existing.reason != POLICY_VIOLATION:
        with connect_database(database) as conn:
            conn.execute(
                "UPDATE ebayListingProtections SET blockedAt=? WHERE shopId=? AND ebayId=?",
                (moment, int(shop_id), str(ebay_id)),
            )
        protection = get_listing_protection(shop_id, ebay_id, database=database)
    # Policy protections deliberately keep their original episode. Enrich the
    # projection without changing blockedAt/source or erasing prior evidence.
    merged = {**protection.details, **details, "firstDetectedAt": protection.blocked_at}
    with connect_database(database) as conn:
        conn.execute(
            "UPDATE ebayListingProtections SET detailsJson=?, updated=? WHERE shopId=? AND ebayId=?",
            (json.dumps(merged, ensure_ascii=False, sort_keys=True), moment, int(shop_id), str(ebay_id)),
        )
    with connect_database(database) as conn:
        history_exists = conn.execute(
            "SELECT 1 FROM ebayListingHistory WHERE shopId=? AND ebayId=? AND state='restricted'",
            (int(shop_id), str(ebay_id)),
        ).fetchone() is not None
    if not (history_exists and str(source).endswith("backfill")):
        archive_listing(
            int(shop_id), str(ebay_id), "restricted",
            reason_code=str(policy_id or ""),
            reason_text=str(policy_text or "Restriction eBay"),
            marketplace_id=str(marketplace_id or ""), fallback=fallback,
            occurred_at=moment, details=merged, database=database,
        )
    identity = resolve_listing_source_identity(shop_id, ebay_id, database=database)
    if identity is not None:
        source_type, source_id, display_reference = identity
        activate_policy_block(
            source_type=source_type,
            source_id=source_id,
            display_reference=display_reference,
            shop_id=int(shop_id),
            marketplace_id=str(marketplace_id or ""),
            ebay_id=str(ebay_id),
            policy_id=str(policy_id or ""),
            policy_text=str(policy_text or ""),
            substatus=substatus,
            source=source,
            evidence=merged,
            observed_at=moment,
            database=database,
        )
    else:
        record_activity_event(
            int(shop_id), "error", "policy_product_identity_unresolved",
            "Restricted listing has no deterministic supplier product identity",
            subject_type="ebay_listing", subject_id=str(ebay_id),
            marketplace_id=str(marketplace_id or ""), source=source,
            outcome="warning", details={"policyId": str(policy_id or "")},
            source_key=f"policy_product_identity_unresolved:{shop_id}:{ebay_id}:{episode}",
            created_at=moment, database=database,
        )
    record_activity_event(
        int(shop_id), "listing", "listing_policy_violation_detected",
        "eBay restriction detected",
        subject_type="ebay_listing", subject_id=str(ebay_id),
        marketplace_id=str(marketplace_id or ""), source=source,
        outcome="error", after={"state": RESTRICTION_ACTIVE, "substatus": substatus},
        details=merged, source_key=source_key, created_at=moment, database=database,
    )
    return True


def clear_restriction_by_operator(
    shop_id: int,
    ebay_id: str,
    *,
    operator: str,
    evidence: str,
    cleared_at: int | None = None,
    database: str | Path = DATABASE,
) -> bool:
    """Clear only on an explicit operator decision; traffic is never enough."""

    if not str(operator).strip() or not str(evidence).strip():
        raise ValueError("operator and clearance evidence are required")
    protection = get_listing_protection(shop_id, ebay_id, database=database)
    if protection is None or protection.reason != POLICY_VIOLATION:
        return False
    moment = int(cleared_at or time.time())
    with connect_database(database) as conn:
        conn.execute(
            "DELETE FROM ebayListingProtections WHERE shopId=? AND ebayId=? AND reason=?",
            (int(shop_id), str(ebay_id), POLICY_VIOLATION),
        )
    record_activity_event(
        int(shop_id), "listing", "ebay_restriction_cleared", "eBay restriction cleared by operator",
        subject_type="ebay_listing", subject_id=str(ebay_id), source="operator",
        actor=str(operator), outcome="success",
        before={"state": RESTRICTION_ACTIVE}, after={"state": "cleared"},
        details={"evidence": str(evidence), "episodeStartedAt": protection.blocked_at},
        source_key=f"ebay_restriction_cleared:{shop_id}:{ebay_id}:{moment}",
        created_at=moment, database=database,
    )
    return True


def backfill_known_restrictions(
    shop_id: int,
    *,
    additional: tuple[str, ...] = (),
    now: int | None = None,
    database: str | Path = DATABASE,
) -> dict:
    """Backfill only retained local evidence; performs no eBay call."""

    initialize_listing_history(database)
    with connect_database(database) as conn:
        rows = conn.execute(
            """SELECT ebayId, marketplaceId, reasonCode, reasonText, detailsJson,
                      COALESCE(firstDetectedAt, occurredAt), title, sku, imageUrl
                 FROM ebayListingHistory WHERE shopId=? AND state='restricted'""",
            (int(shop_id),),
        ).fetchall()
    inserted = 0
    classified = []
    for ebay_id, market, code, text, raw, detected, title, sku, image in rows:
        try:
            old = json.loads(raw or "{}")
        except json.JSONDecodeError:
            old = {}
        subtype = str(old.get("restrictionSubstatus") or REMOVED)
        inserted += record_restriction_detection(
            shop_id, str(ebay_id), substatus=subtype, marketplace_id=str(market or ""),
            policy_id=str(code or ""), policy_text=str(text or ""),
            source="restriction_history_backfill", observed_at=int(detected),
            fallback={**old, "title": str(title or ""), "sku": str(sku or ""), "imageUrl": str(image or "")},
            database=database,
        )
        classified.append((str(ebay_id), subtype))
    moment = int(now or time.time())
    for ebay_id in additional:
        inserted += record_restriction_detection(
            shop_id, str(ebay_id), substatus=CORRECTABLE,
            policy_text="Seller Hub: Grundsatzverstoß",
            source="operator_report_backfill", observed_at=moment,
            fallback={"evidence": "Seller Hub violation; ActiveList contains no administrative fields"},
            database=database,
        )
        classified.append((str(ebay_id), CORRECTABLE))
    return {"inserted": inserted, "classified": classified}


def _table_exists(conn, name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None
