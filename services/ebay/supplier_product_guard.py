from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, connect_database, sqlite3
from projects.seller_workspace.services.ebay.activity import record_activity_event
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing.url_identity import canonical_source_identity

ALLOW = "ALLOW"
WARN_READD = "WARN_READD"
BLOCK_POLICY = "BLOCK_POLICY"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS ebaySupplierProductPolicyBlocks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sourceType TEXT NOT NULL,
    sourceId TEXT NOT NULL,
    displayReference TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK(status IN ('active', 'cleared')),
    policyId TEXT NOT NULL DEFAULT '',
    policyText TEXT NOT NULL DEFAULT '',
    restrictionSubstatus TEXT NOT NULL DEFAULT 'removed',
    originShopId INTEGER,
    originMarketplaceId TEXT NOT NULL DEFAULT '',
    originEbayId TEXT NOT NULL DEFAULT '',
    detectionSource TEXT NOT NULL DEFAULT '',
    evidenceJson TEXT NOT NULL DEFAULT '{}',
    firstDetectedAt INTEGER NOT NULL,
    lastDetectedAt INTEGER NOT NULL,
    detectionCount INTEGER NOT NULL DEFAULT 1,
    clearedAt INTEGER,
    clearedBy TEXT NOT NULL DEFAULT '',
    clearanceEvidence TEXT NOT NULL DEFAULT '',
    updated INTEGER NOT NULL,
    FOREIGN KEY(originShopId) REFERENCES shops(id)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_ebaySupplierProductPolicyBlocks_active
    ON ebaySupplierProductPolicyBlocks(sourceType, sourceId) WHERE status='active';
CREATE INDEX IF NOT EXISTS idx_ebaySupplierProductPolicyBlocks_identity
    ON ebaySupplierProductPolicyBlocks(sourceType, sourceId, status, updated DESC);
"""

_LEGACY_VEVOR_SKU = re.compile(r"(?:^|-)0?(\d{11})(?:-[0-9a-f]{8,})$", re.IGNORECASE)


@dataclass(frozen=True)
class SupplierProductGuardDecision:
    decision: str
    source_type: str
    source_id: str
    revision: str
    active_block: dict | None
    previous_removals: tuple[dict, ...]

    def to_dict(self) -> dict:
        return {
            "decision": self.decision,
            "sourceKey": f"{self.source_type}:{self.source_id}",
            "revision": self.revision,
            "activePolicyBlock": self.active_block,
            "previousRemovals": list(self.previous_removals),
        }


def initialize_supplier_product_guard(database: str | Path = DATABASE) -> None:
    with connect_database(database) as conn:
        conn.executescript(_SCHEMA)


def _identity(*, source_type=None, source_id=None, source_url=None) -> tuple[str, str]:
    identity = canonical_source_identity(
        source_type=source_type, source_id=source_id, source_url=source_url
    )
    if identity is None:
        raise ListingContractError("supplier product identity is not canonicalizable")
    return identity


def activate_policy_block(
    *, source_type: object, source_id: object, source_url: object = None,
    display_reference: object = None, shop_id: int | None = None,
    marketplace_id: str = "", ebay_id: str = "", policy_id: str = "",
    policy_text: str = "", substatus: str = "removed", source: str,
    evidence: dict | None = None, observed_at: int | None = None,
    database: str | Path = DATABASE,
) -> int:
    kind, ident = _identity(source_type=source_type, source_id=source_id, source_url=source_url)
    moment = int(observed_at or time.time())
    initialize_supplier_product_guard(database)
    with connect_database(database) as conn:
        row = conn.execute(
            "SELECT id FROM ebaySupplierProductPolicyBlocks WHERE sourceType=? AND sourceId=? AND status='active'",
            (kind, ident),
        ).fetchone()
        if row:
            block_id = int(row[0])
            conn.execute(
                """UPDATE ebaySupplierProductPolicyBlocks SET
                       lastDetectedAt=MAX(lastDetectedAt, ?), detectionCount=detectionCount+1,
                       policyId=COALESCE(NULLIF(?, ''), policyId),
                       policyText=COALESCE(NULLIF(?, ''), policyText), updated=?
                   WHERE id=?""",
                (moment, str(policy_id or ""), str(policy_text or ""), moment, block_id),
            )
        else:
            cursor = conn.execute(
                """INSERT INTO ebaySupplierProductPolicyBlocks (
                       sourceType, sourceId, displayReference, status, policyId, policyText,
                       restrictionSubstatus, originShopId, originMarketplaceId, originEbayId,
                       detectionSource, evidenceJson, firstDetectedAt, lastDetectedAt, updated
                   ) VALUES (?, ?, ?, 'active', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (kind, ident, str(display_reference or source_id or ident), str(policy_id or ""),
                 str(policy_text or ""), str(substatus or "removed"), shop_id,
                 str(marketplace_id or ""), str(ebay_id or ""), str(source or "system"),
                 json.dumps(evidence or {}, ensure_ascii=False, sort_keys=True), moment, moment, moment),
            )
            block_id = int(cursor.lastrowid)
    if shop_id:
        record_activity_event(
            int(shop_id), "listing", "supplier_product_policy_blocked",
            "Supplier product blocked after eBay policy violation",
            subject_type="supplier_product", subject_id=f"{kind}:{ident}",
            marketplace_id=str(marketplace_id or ""), source=str(source or "system"),
            outcome="error", details={"blockId": block_id, "ebayId": str(ebay_id or ""),
                                      "policyId": str(policy_id or ""), "policyText": str(policy_text or "")},
            # A block is a mutable projection, whereas every distinct policy
            # detection must remain visible in the immutable activity log.
            source_key=(
                f"supplier_product_policy_blocked:{block_id}:{moment}:"
                f"{str(ebay_id or '')}"
            ),
            created_at=moment,
            database=database,
        )
    return block_id


def evaluate_supplier_product(
    *, source_type: object = None, source_id: object = None, source_url: object = None,
    database: str | Path = DATABASE,
) -> SupplierProductGuardDecision:
    kind, ident = _identity(source_type=source_type, source_id=source_id, source_url=source_url)
    initialize_supplier_product_guard(database)
    with connect_database(database) as conn:
        row = conn.execute(
            """SELECT id, policyId, policyText, restrictionSubstatus, originShopId,
                      originMarketplaceId, originEbayId, firstDetectedAt, lastDetectedAt,
                      detectionCount, updated
               FROM ebaySupplierProductPolicyBlocks
               WHERE sourceType=? AND sourceId=? AND status='active' LIMIT 1""",
            (kind, ident),
        ).fetchone()
        removals = []
        columns = {str(item[1]) for item in conn.execute("PRAGMA table_info(ebayListingHistory)")}
        if {"sourceType", "sourceId"} <= columns:
            removals = conn.execute(
                """SELECT shopId, ebayId, marketplaceId, reasonCode, reasonText, occurredAt
                   FROM ebayListingHistory WHERE sourceType=? AND sourceId=?
                     AND state='manual_ended' ORDER BY occurredAt DESC LIMIT 20""",
                (kind, ident),
            ).fetchall()
    previous = tuple({"shopId": int(r[0]), "ebayId": str(r[1]), "marketplaceId": str(r[2]),
                      "reasonCode": str(r[3]), "reasonText": str(r[4]), "occurredAt": int(r[5])}
                     for r in removals)
    block = None
    revision_parts = [kind, ident]
    if row:
        block = {"blockId": int(row[0]), "policyId": str(row[1]), "policyText": str(row[2]),
                 "restrictionSubstatus": str(row[3]), "originShopId": row[4],
                 "originMarketplaceId": str(row[5]), "originEbayId": str(row[6]),
                 "firstDetectedAt": int(row[7]), "lastDetectedAt": int(row[8]),
                 "detectionCount": int(row[9])}
        revision_parts.append(str(row[10]))
    elif previous:
        revision_parts.append(str(previous[0]["occurredAt"]))
    return SupplierProductGuardDecision(
        BLOCK_POLICY if block else WARN_READD if previous else ALLOW,
        kind, ident, ":".join(revision_parts), block, previous,
    )


def clear_policy_block(
    *, source_type: object, source_id: object, operator: str, evidence: str,
    shop_id: int, cleared_at: int | None = None, database: str | Path = DATABASE,
) -> bool:
    """Close one global block only after an explicit, evidenced operator action."""
    if not str(operator).strip() or not str(evidence).strip():
        raise ValueError("operator and clearance evidence are required")
    kind, ident = _identity(source_type=source_type, source_id=source_id)
    moment = int(cleared_at or time.time())
    initialize_supplier_product_guard(database)
    with connect_database(database) as conn:
        row = conn.execute(
            "SELECT id FROM ebaySupplierProductPolicyBlocks WHERE sourceType=? AND sourceId=? AND status='active'",
            (kind, ident),
        ).fetchone()
        if row is None:
            return False
        block_id = int(row[0])
        conn.execute(
            """UPDATE ebaySupplierProductPolicyBlocks SET status='cleared', clearedAt=?,
                      clearedBy=?, clearanceEvidence=?, updated=? WHERE id=? AND status='active'""",
            (moment, str(operator).strip(), str(evidence).strip(), moment, block_id),
        )
    record_activity_event(
        int(shop_id), "listing", "supplier_product_policy_block_cleared",
        "Supplier product policy block cleared by operator",
        subject_type="supplier_product", subject_id=f"{kind}:{ident}", source="operator",
        actor=str(operator).strip(), outcome="success",
        details={"blockId": block_id, "evidence": str(evidence).strip()},
        source_key=f"supplier_product_policy_block_cleared:{block_id}:{moment}",
        created_at=moment, database=database,
    )
    return True


def backfill_active_policy_blocks(
    *, apply: bool = False, database: str | Path = DATABASE
) -> dict:
    """Resolve existing active policy protections without guessing identities."""
    if apply:
        initialize_supplier_product_guard(database)
    with connect_database(database) as conn:
        try:
            rows = conn.execute(
                """SELECT shopId, ebayId, source, detailsJson, blockedAt
                   FROM ebayListingProtections WHERE reason='ebay_policy_violation'
                   ORDER BY shopId, ebayId"""
            ).fetchall()
        except sqlite3.OperationalError:
            rows = []
    resolved, unresolved, inserted, already_active = [], [], 0, 0
    for shop_id, ebay_id, source, details_json, blocked_at in rows:
        identity = resolve_listing_source_identity(int(shop_id), str(ebay_id), database=database)
        if identity is None:
            unresolved.append({"shopId": int(shop_id), "ebayId": str(ebay_id)})
            if apply:
                record_activity_event(
                    int(shop_id),
                    "listing",
                    "policy_product_identity_unresolved",
                    "Policy-restricted listing has no canonical supplier product identity",
                    subject_type="ebay_listing",
                    subject_id=str(ebay_id),
                    source=str(source or "restriction_backfill"),
                    outcome="warning",
                    details={
                        "protection": "exact_item_id_retained",
                        "globalSupplierBlockCreated": False,
                    },
                    source_key=(
                        f"policy_product_identity_unresolved:{int(shop_id)}:"
                        f"{str(ebay_id)}"
                    ),
                    created_at=int(blocked_at),
                    database=database,
                )
            continue
        kind, ident, display = identity
        details = {}
        try:
            details = json.loads(details_json or "{}")
        except (TypeError, json.JSONDecodeError):
            pass
        resolved.append({"shopId": int(shop_id), "ebayId": str(ebay_id),
                         "sourceKey": f"{kind}:{ident}"})
        if apply:
            if evaluate_supplier_product(
                source_type=kind, source_id=ident, database=database
            ).decision == BLOCK_POLICY:
                already_active += 1
                continue
            activate_policy_block(
                source_type=kind, source_id=ident, display_reference=display,
                shop_id=int(shop_id), marketplace_id=str(details.get("marketplaceId") or ""),
                ebay_id=str(ebay_id), policy_id=str(details.get("policyId") or ""),
                policy_text=str(details.get("policyText") or ""),
                substatus=str(details.get("restrictionSubstatus") or "removed"),
                source=str(source or "restriction_backfill"), evidence=details,
                observed_at=int(blocked_at), database=database,
            )
            inserted += 1
    return {"apply": bool(apply), "resolved": resolved, "unresolved": unresolved,
            "resolvedCount": len(resolved), "unresolvedCount": len(unresolved),
            "appliedCount": inserted, "alreadyActiveCount": already_active}


def assert_supplier_product_allowed(
    *, source_type=None, source_id=None, source_url=None,
    readd_confirmed: bool = False, database: str | Path = DATABASE,
) -> SupplierProductGuardDecision:
    decision = evaluate_supplier_product(
        source_type=source_type, source_id=source_id, source_url=source_url, database=database
    )
    if decision.decision == BLOCK_POLICY:
        error = ListingContractError("supplier product is blocked after an eBay policy violation")
        error.code = "supplier_product_policy_blocked"
        error.guard = decision.to_dict()
        raise error
    if decision.decision == WARN_READD and not readd_confirmed:
        error = ListingContractError("supplier product was previously removed; explicit confirmation is required")
        error.code = "supplier_product_readd_confirmation_required"
        error.guard = decision.to_dict()
        raise error
    return decision


def resolve_listing_source_identity(
    shop_id: int, ebay_id: str, *, database: str | Path = DATABASE
) -> tuple[str, str, str] | None:
    """Resolve a listing without guessing from its title or category."""
    with connect_database(database) as conn:
        try:
            row = conn.execute(
                """SELECT product.url, product.reference
                   FROM listings listing JOIN products product ON product.id=listing.productId
                   WHERE listing.shopId=? AND CAST(listing.ebayId AS TEXT)=? LIMIT 1""",
                (int(shop_id), str(ebay_id)),
            ).fetchone()
        except sqlite3.OperationalError:
            row = None
        history_sku = ""
        if row is None:
            try:
                row = conn.execute(
                    """SELECT sourceUrl, sourceReference, sku FROM ebayListingHistory
                       WHERE shopId=? AND ebayId=? ORDER BY updated DESC LIMIT 1""",
                    (int(shop_id), str(ebay_id)),
                ).fetchone()
            except sqlite3.OperationalError:
                row = None
    if row is None:
        return None
    if len(row) > 2:
        history_sku = str(row[2] or "")
    identity = canonical_source_identity(source_url=row[0])
    if identity is None:
        identity = canonical_source_identity(source_type="vevor", source_id=row[1])
    if identity is None and history_sku:
        legacy = _LEGACY_VEVOR_SKU.search(history_sku)
        if legacy:
            identity = canonical_source_identity(source_type="vevor", source_id=legacy.group(1))
    return (*identity, str(row[1] or identity[1])) if identity else None
