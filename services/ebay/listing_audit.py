from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.accounts import get_shop_connection, get_valid_access_token
from projects.seller_workspace.services.ebay.client import EbayApiError, EbayClient
from projects.seller_workspace.services.ebay.config import load_ebay_config
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing_history import archive_listing
from projects.seller_workspace.services.ebay.discovered_listings import (
    DiscoveredListingObservation,
    purge_ended_listing_references,
    upsert_discovered_listing,
)
from projects.seller_workspace.services.ebay.activity import record_activity_event
from projects.seller_workspace.services.ebay.listing_routes import (
    EbayListingRoute,
    get_shop_listing_routes,
    reconcile_trading_listing_route_marketplace,
)
from projects.seller_workspace.services.ebay.listing_protection import REMOTE_ENDED, shop_platform_marketplace_id
from projects.seller_workspace.services.ebay.service import get_shop_ebay_site_id


@dataclass(frozen=True)
class SellerListingAuditEntry:
    ebay_id: str
    marketplace_id: str
    sku: str
    api_model: str
    state: str
    title: str = ""
    quantity_available: int | None = None
    current_price: str | None = None
    currency: str = ""
    listing_format: str = ""
    category_id: str = ""
    category_name: str = ""
    policy_id: str = ""
    policy_text: str = ""
    administrative_checked: bool = False
    image_url: str = ""

    def to_dict(self) -> dict:
        return {
            "ebayId": self.ebay_id,
            "marketplaceId": self.marketplace_id,
            "sku": self.sku,
            "apiModel": self.api_model,
            "state": self.state,
            "title": self.title,
            "quantityAvailable": self.quantity_available,
            "currentPrice": self.current_price,
            "currency": self.currency,
            "format": self.listing_format,
            "categoryId": self.category_id,
            "categoryName": self.category_name,
            "imageUrl": self.image_url,
            "policyId": self.policy_id,
            "policyText": self.policy_text,
            "administrativeChecked": self.administrative_checked,
        }


@dataclass(frozen=True)
class SellerListingAudit:
    shop_id: int
    remote_count: int
    entries: tuple[SellerListingAuditEntry, ...]

    def to_dict(self) -> dict:
        counts = {}
        for entry in self.entries:
            counts[entry.state] = counts.get(entry.state, 0) + 1
        return {
            "shopId": self.shop_id,
            "remoteActiveCount": self.remote_count,
            "counts": counts,
            "entries": [entry.to_dict() for entry in self.entries],
        }


def audit_shop_seller_listings(
    shop_id: int,
    *,
    database: str | Path = DATABASE,
    client=None,
) -> SellerListingAudit:
    """Compare active seller listings with local routes without changing either side."""

    connection = get_shop_connection(shop_id, database=str(database))
    if connection is None:
        raise ListingContractError(f"shop {shop_id} eBay account is not connected")
    trading = client or EbayClient(
        load_ebay_config(shop_id, get_shop_ebay_site_id(shop_id)),
        token_provider=lambda force_refresh=False: get_valid_access_token(
            shop_id, force_refresh=force_refresh, database=str(database)
        ),
    )
    seller_hub_reader = getattr(trading, "get_my_ebay_active_listings", None)
    remote = (
        seller_hub_reader()
        if callable(seller_hub_reader)
        else trading.get_active_listings()
    )
    local = {
        route.ebay_id: route
        for route in get_shop_listing_routes(shop_id, database=database)
    }
    # Discovery-only listings must also participate in the comparison. Without
    # this, an untracked listing deleted directly in Seller Hub remains locally
    # active forever because it has no durable update route yet.
    try:
        with sqlite3.connect(database) as conn:
            discovered_rows = conn.execute(
                """
                SELECT ebayId, ebayAccountId, marketplaceId, apiModel, sku
                FROM ebayDiscoveredListings
                WHERE shopId=? AND remoteState='active'
                """,
                (shop_id,),
            ).fetchall()
    except sqlite3.OperationalError:
        discovered_rows = []
    for ebay_id, account_id, marketplace_id, api_model, sku in discovered_rows:
        local.setdefault(
            str(ebay_id),
            EbayListingRoute(
                shop_id,
                str(ebay_id),
                int(account_id) if account_id is not None else connection.account_id,
                str(marketplace_id or "EBAY_UNKNOWN"),
                str(api_model or "unknown"),
                sku=str(sku or "") or None,
            ),
        )
    try:
        with sqlite3.connect(database) as conn:
            historical = conn.execute(
                """
                SELECT DISTINCT CAST(listing.ebayId AS TEXT),
                       COALESCE(discovered.marketplaceId, 'EBAY_UNKNOWN')
                FROM listings listing
                LEFT JOIN ebayDiscoveredListings discovered
                  ON discovered.shopId=listing.shopId
                 AND discovered.ebayId=CAST(listing.ebayId AS TEXT)
                WHERE listing.shopId=? AND listing.ebayId IS NOT NULL
                  AND TRIM(CAST(listing.ebayId AS TEXT)) <> ''
                """,
                (shop_id,),
            ).fetchall()
    except sqlite3.OperationalError:
        historical = []
    for ebay_id, marketplace_id in historical:
        local.setdefault(
            str(ebay_id),
            EbayListingRoute(
                shop_id,
                str(ebay_id),
                connection.account_id,
                str(marketplace_id or "EBAY_UNKNOWN"),
                "trading",
            ),
        )
    # A policy removal can make the listing disappear from every operational
    # table before the audit has recorded the restriction.  The durable Offer
    # receipt is deliberately retained by cleanup, so use it to recover the
    # Inventory route.  Already archived terminal listings are excluded to keep
    # subsequent audits idempotent.
    try:
        with sqlite3.connect(database) as conn:
            pending_inventory = conn.execute(
                """
                SELECT draft.shopId, CAST(pending.listingId AS TEXT),
                       pending.ebayAccountId, pending.marketplaceId,
                       pending.offerId, pending.sku
                FROM ebayPendingReviewOffers pending
                JOIN ebayListingDrafts draft
                  ON draft.id=pending.listingDraftId
                WHERE draft.shopId=?
                  AND pending.status='PUBLISHED_LIVE'
                  AND pending.listingId IS NOT NULL
                  AND pending.offerId IS NOT NULL
                  AND NOT EXISTS (
                      SELECT 1
                      FROM ebayListingHistory history
                      WHERE history.shopId=draft.shopId
                        AND history.ebayId=CAST(pending.listingId AS TEXT)
                  )
                """,
                (shop_id,),
            ).fetchall()
    except sqlite3.OperationalError:
        pending_inventory = []
    for (
        route_shop_id,
        ebay_id,
        account_id,
        marketplace_id,
        offer_id,
        sku,
    ) in pending_inventory:
        local.setdefault(
            str(ebay_id),
            EbayListingRoute(
                int(route_shop_id),
                str(ebay_id),
                int(account_id) if account_id is not None else connection.account_id,
                str(marketplace_id or "EBAY_UNKNOWN"),
                "inventory",
                offer_id=str(offer_id),
                sku=str(sku),
            ),
        )
    entries = []
    remote_ids = set()
    for listing in remote:
        remote_ids.add(listing.item_id)
        route = local.get(listing.item_id)
        state = "new" if route is None else "known"
        api_model = "unknown" if route is None else route.api_model
        marketplace_id = listing.marketplace_id
        if route is not None:
            if (
                marketplace_id
                and marketplace_id != "EBAY_UNKNOWN"
                and route.marketplace_id != "EBAY_UNKNOWN"
                and route.marketplace_id != marketplace_id
            ):
                state = "inconsistent"
            if not marketplace_id or marketplace_id == "EBAY_UNKNOWN":
                marketplace_id = route.marketplace_id
        elif not marketplace_id or marketplace_id == "EBAY_UNKNOWN":
            administrative_status = getattr(
                trading, "get_listing_administrative_status", None
            )
            if callable(administrative_status):
                try:
                    resolved = administrative_status(listing.item_id)
                    marketplace_id = str(
                        getattr(resolved, "marketplace_id", "") or "EBAY_UNKNOWN"
                    )
                except EbayApiError:
                    marketplace_id = "EBAY_UNKNOWN"
        if not marketplace_id:
            marketplace_id = "EBAY_UNKNOWN"
            state = "inconsistent"
        entries.append(
            SellerListingAuditEntry(
                listing.item_id,
                marketplace_id,
                listing.sku,
                api_model,
                state,
                listing.title,
                listing.quantity_available,
                format(listing.current_price, "f") if listing.current_price is not None else None,
                listing.currency,
                listing.listing_format,
                listing.category_id,
                listing.category_name,
                image_url=listing.image_url,
            )
        )
    admin_by_id = {}
    bulk_admin = getattr(trading, "get_administratively_ended_listings", None)
    if callable(bulk_admin):
        try:
            admin_by_id = {
                status.item_id: status
                for status in bulk_admin()
                if status.item_id
            }
        except EbayApiError:
            admin_by_id = {}
    for ebay_id, route in local.items():
        if ebay_id not in remote_ids:
            # A listing can be absent from one paginated/bulk response while it
            # is still live.  Absence alone must never authorize destructive
            # cleanup: GetItem has to confirm a terminal state first.
            state = "missing_unconfirmed"
            policy_id = ""
            policy_text = ""
            administrative_checked = False
            status = admin_by_id.get(ebay_id)
            administrative_status = getattr(trading, "get_listing_administrative_status", None)
            if status is not None:
                administrative_checked = True
                if status.admin_ended or status.listing_on_hold:
                    state = "policy_violation"
                    policy_id = status.policy_id
                    policy_text = status.policy_text
                elif str(status.listing_status or "").strip().lower() in {
                    "ended", "completed"
                }:
                    state = "ended_or_missing"
                elif str(status.listing_status or "").strip().lower() == "active":
                    state = "known"
            if status is None and callable(administrative_status):
                try:
                    status = administrative_status(ebay_id)
                    administrative_checked = True
                    if status.admin_ended or status.listing_on_hold:
                        state = "policy_violation"
                        policy_id = status.policy_id
                        policy_text = status.policy_text
                    elif str(status.listing_status or "").strip().lower() in {
                        "ended", "completed"
                    }:
                        state = "ended_or_missing"
                    elif str(status.listing_status or "").strip().lower() == "active":
                        state = "known"
                except EbayApiError:
                    # A failed confirmation is inconclusive and therefore must
                    # retain every local association for the next audit.
                    administrative_checked = True
            marketplace_id = route.marketplace_id
            status_marketplace = str(getattr(status, "marketplace_id", "") or "")
            if marketplace_id in {"", "EBAY_UNKNOWN"} and status_marketplace:
                marketplace_id = status_marketplace
            entries.append(
                SellerListingAuditEntry(
                    ebay_id,
                    marketplace_id,
                    str(getattr(status, "sku", "") or route.sku or ""),
                    route.api_model,
                    state,
                    title=str(getattr(status, "title", "") or ""),
                    image_url=str(getattr(status, "image_url", "") or ""),
                    policy_id=policy_id,
                    policy_text=policy_text,
                    administrative_checked=administrative_checked,
                )
            )
    seen_ids = {entry.ebay_id for entry in entries}
    for status in admin_by_id.values():
        if status.item_id in seen_ids:
            continue
        if not (status.admin_ended or status.listing_on_hold or status.policy_text):
            continue
        marketplace_id = str(status.marketplace_id or "EBAY_UNKNOWN") or "EBAY_UNKNOWN"
        if marketplace_id == "EBAY_UNKNOWN":
            marketplace_id = shop_platform_marketplace_id(shop_id, database)
        entries.append(
            SellerListingAuditEntry(
                status.item_id,
                marketplace_id,
                status.sku or "",
                "unknown",
                "policy_violation",
                title=status.title or "",
                image_url=status.image_url or "",
                policy_id=status.policy_id,
                policy_text=status.policy_text,
                administrative_checked=True,
            )
        )
        seen_ids.add(status.item_id)
    entries.sort(key=lambda entry: (entry.state, entry.marketplace_id, entry.ebay_id))
    return SellerListingAudit(shop_id, len(remote), tuple(entries))


def persist_seller_listing_audit(
    audit: SellerListingAudit,
    *,
    observed_at: int | None = None,
    database: str | Path = DATABASE,
) -> tuple[dict, ...]:
    """Persist a read-only API audit locally in the shared listings repository."""

    connection = get_shop_connection(audit.shop_id, database=str(database))
    if connection is None:
        raise ListingContractError(f"shop {audit.shop_id} eBay account is not connected")
    persisted = []
    for entry in audit.entries:
        if entry.state == "missing_unconfirmed":
            persisted.append(
                {
                    "shopId": audit.shop_id,
                    "ebayId": entry.ebay_id,
                    "marketplaceId": entry.marketplace_id,
                    "remoteState": "unknown",
                    "purged": False,
                }
            )
            continue
        if entry.state in {"ended_or_missing", "policy_violation"}:
            if entry.state == "policy_violation":
                archive_listing(
                    audit.shop_id,
                    entry.ebay_id,
                    "restricted",
                    reason_code=entry.policy_id,
                    reason_text=entry.policy_text or "Restriction eBay",
                    marketplace_id=entry.marketplace_id,
                    fallback=entry.to_dict(),
                    occurred_at=observed_at,
                    details={
                        "policyId": entry.policy_id,
                        "policyText": entry.policy_text,
                        "listingStatus": entry.state,
                    },
                    database=database,
                )
            cleanup = purge_ended_listing_references(
                audit.shop_id,
                entry.ebay_id,
                database=database,
            )
            record_activity_event(
                audit.shop_id,
                "listing",
                "ended_listing_references_purged",
                "Ended eBay listing removed from operational tracking",
                subject_type="ebay_listing",
                subject_id=entry.ebay_id,
                marketplace_id=entry.marketplace_id,
                source="seller_listing_audit",
                outcome="success",
                after={"remoteState": "ended", "operationalReferences": 0},
                details={
                    "state": entry.state,
                    "policyId": entry.policy_id,
                    "policyText": entry.policy_text,
                    "cleanup": cleanup,
                },
                source_key=f"ended_listing_purged:{audit.shop_id}:{entry.ebay_id}",
                created_at=observed_at,
                database=database,
            )
            persisted.append(
                {
                    "shopId": audit.shop_id,
                    "ebayId": entry.ebay_id,
                    "marketplaceId": entry.marketplace_id,
                    "remoteState": "ended",
                    "purged": True,
                }
            )
            continue
        force_conflict = entry.state == "inconsistent"
        if (
            force_conflict
            and entry.api_model == "trading"
            and entry.marketplace_id not in {"", "EBAY_UNKNOWN"}
        ):
            force_conflict = not reconcile_trading_listing_route_marketplace(
                audit.shop_id,
                entry.ebay_id,
                entry.marketplace_id,
                database=database,
            )
        listing = upsert_discovered_listing(
            DiscoveredListingObservation(
                shop_id=audit.shop_id,
                marketplace_id=entry.marketplace_id or "EBAY_UNKNOWN",
                ebay_id=entry.ebay_id,
                channel="api",
                title=entry.title,
                sku=entry.sku,
                available_quantity=entry.quantity_available,
                listing_format=entry.listing_format,
                currency=entry.currency,
                current_price=entry.current_price,
                category_name=entry.category_name,
                category_id=entry.category_id,
                image_url=entry.image_url,
                ebay_account_id=connection.account_id,
                api_model=entry.api_model,
                remote_state=(
                    "ended" if entry.state in {"ended_or_missing", "policy_violation"} else "active"
                ),
                force_conflict=force_conflict,
                raw=entry.to_dict(),
            ),
            observed_at=observed_at,
            database=database,
        )
        persisted.append(listing.to_dict())
    return tuple(persisted)


def prune_missing_untracked_listings(
    audit: SellerListingAudit,
    *,
    database: str | Path = DATABASE,
) -> int:
    """Remove stale discovery-only rows absent from the current seller shop.

    Historical linked listings and policy violations are deliberately retained
    and protected. A future active observation can recreate an untracked row.
    """

    missing_ids = sorted(
        entry.ebay_id for entry in audit.entries if entry.state == "ended_or_missing"
    )
    if not missing_ids:
        return 0
    placeholders = ",".join("?" for _ in missing_ids)
    with sqlite3.connect(database) as conn:
        stale_ids = [
            str(row[0])
            for row in conn.execute(
                f"""
                SELECT discovered.ebayId
                FROM ebayDiscoveredListings discovered
                WHERE discovered.shopId=?
                  AND discovered.ebayId IN ({placeholders})
                  AND discovered.linkStatus='untracked'
                  AND NOT EXISTS (
                      SELECT 1 FROM listings listing
                      WHERE listing.shopId=discovered.shopId
                        AND CAST(listing.ebayId AS TEXT)=discovered.ebayId
                  )
                """,
                (audit.shop_id, *missing_ids),
            ).fetchall()
        ]
        if not stale_ids:
            return 0
        stale_placeholders = ",".join("?" for _ in stale_ids)
        conn.execute(
            f"DELETE FROM ebayDiscoveredListings WHERE shopId=? AND ebayId IN ({stale_placeholders})",
            (audit.shop_id, *stale_ids),
        )
        conn.execute(
            f"""
            DELETE FROM ebayListingProtections
            WHERE shopId=? AND ebayId IN ({stale_placeholders})
              AND reason=?
            """,
            (audit.shop_id, *stale_ids, REMOTE_ENDED),
        )
    return len(stale_ids)
