from __future__ import annotations

from dataclasses import dataclass, replace
import os
import re
import time
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, connect_database, sqlite3
from projects.seller_workspace.services.ebay.accounts import get_shop_connection, get_valid_access_token
from projects.seller_workspace.services.ebay.client import EbayApiError, EbayClient
from projects.seller_workspace.services.ebay.config import load_ebay_config
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing_history import archive_listing
from projects.seller_workspace.services.ebay.listing_restrictions import (
    RESTRICTION_ACTIVE,
    record_restriction_detection,
    restriction_substatus,
)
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
from projects.seller_workspace.services.ebay.listing_start_time import remember_ebay_listing_start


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
    restriction_substatus: str = ""
    image_url: str = ""
    start_time: str = ""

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
            "restrictionSubstatus": self.restriction_substatus,
        }


_RISK_PATTERN = re.compile(
    r"ultraschall|ultrasonic|ultrason|air\s+jack|cric[^\n]{0,40}pneumatique|"
    r"druckluftwagenheber|pneumatischer\s+(?:wagenheber|flaschenheber)|geländer|guardrail|"
    r"garde[- ]corps|balustrade|heat\s+press|hitzepresse|heißpresse|heisspresse|"
    r"wärmepresse|waermepresse|transferpresse|sublimationsdrucker|presse\s+à\s+chaud",
    re.IGNORECASE,
)
_ADMIN_CHECK_SECONDS = 86400
_DEFAULT_ADMIN_CHECK_DAILY_LIMIT = 100


def _admin_check_daily_limit() -> int:
    try:
        configured = int(os.environ.get(
            "EBAY_LISTING_ADMIN_CHECK_DAILY_LIMIT",
            str(_DEFAULT_ADMIN_CHECK_DAILY_LIMIT),
        ))
    except ValueError:
        configured = _DEFAULT_ADMIN_CHECK_DAILY_LIMIT
    return min(max(configured, 0), 1000)


def _planned_get_item_checks(
    shop_id: int,
    remote,
    *,
    missing_item_ids=(),
    now: int,
    database,
) -> set[str]:
    with connect_database(database) as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS ebayListingAdministrativeChecks (
                   shopId INTEGER NOT NULL, ebayId TEXT NOT NULL, lastCheckedAt INTEGER NOT NULL,
                   result TEXT NOT NULL DEFAULT '', PRIMARY KEY(shopId, ebayId))"""
        )
        checked = {str(row[0]): int(row[1]) for row in conn.execute(
            "SELECT ebayId, lastCheckedAt FROM ebayListingAdministrativeChecks WHERE shopId=?", (int(shop_id),)
        )}
    remote_by_id = {str(item.item_id): item for item in remote}
    missing_ids = sorted({str(item_id) for item_id in missing_item_ids} - set(remote_by_id))
    due_missing = [
        item_id
        for item_id in missing_ids
        if now - checked.get(item_id, 0) >= _ADMIN_CHECK_SECONDS
    ]
    due = [
        item
        for item in remote_by_id.values()
        if now - checked.get(str(item.item_id), 0) >= _ADMIN_CHECK_SECONDS
    ]
    checked_during_window = sum(
        1 for last_checked in checked.values()
        if now - last_checked < _ADMIN_CHECK_SECONDS
    )
    available = max(0, _admin_check_daily_limit() - checked_during_window)
    if available <= 0:
        return set()
    ordering = lambda item: (checked.get(str(item.item_id), 0), str(item.item_id))
    risky = sorted(
        (item for item in due if _RISK_PATTERN.search(str(item.title or ""))),
        key=ordering,
    )
    risky_ids = {str(item.item_id) for item in risky}
    remainder = sorted(
        (item for item in due if str(item.item_id) not in risky_ids),
        key=ordering,
    )
    # Confirm disappearances before rotating ordinary active-list checks.  A
    # missing Item ID otherwise cannot enter the active-only candidate set and
    # would remain ``missing_unconfirmed`` indefinitely.
    selected_missing = due_missing[:available]
    remaining = available - len(selected_missing)
    selected_active = [str(item.item_id) for item in (*risky, *remainder)[:remaining]]
    return set((*selected_missing, *selected_active))


def _remember_admin_check(shop_id: int, ebay_id: str, result: str, *, now: int, database) -> None:
    with connect_database(database) as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS ebayListingAdministrativeChecks (
                   shopId INTEGER NOT NULL, ebayId TEXT NOT NULL, lastCheckedAt INTEGER NOT NULL,
                   result TEXT NOT NULL DEFAULT '', PRIMARY KEY(shopId, ebayId))"""
        )
        conn.execute(
            """INSERT INTO ebayListingAdministrativeChecks(shopId, ebayId, lastCheckedAt, result)
               VALUES (?, ?, ?, ?) ON CONFLICT(shopId, ebayId) DO UPDATE SET
               lastCheckedAt=excluded.lastCheckedAt, result=excluded.result""",
            (int(shop_id), str(ebay_id), int(now), str(result)),
        )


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
    audit_now = int(time.time())
    local = {
        route.ebay_id: route
        for route in get_shop_listing_routes(shop_id, database=database)
    }
    # Discovery-only listings must also participate in the comparison. Without
    # this, an untracked listing deleted directly in Seller Hub remains locally
    # active forever because it has no durable update route yet.
    try:
        with connect_database(database) as conn:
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
        with connect_database(database) as conn:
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
        with connect_database(database) as conn:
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
    remote_ids = {listing.item_id for listing in remote}
    planned_checks = (
        _planned_get_item_checks(
            shop_id,
            remote,
            missing_item_ids=(ebay_id for ebay_id in local if ebay_id not in remote_ids),
            now=audit_now,
            database=database,
        )
        if callable(seller_hub_reader) else set()
    )
    entries = []
    for listing in remote:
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
        direct_restriction = bool(
            getattr(listing, "admin_ended", False)
            or getattr(listing, "listing_on_hold", False)
            or str(getattr(listing, "policy_id", "") or "").strip()
            or str(getattr(listing, "policy_text", "") or "").strip()
            or str(getattr(listing, "listing_status", "")).strip().casefold() in {"ended", "completed"}
        )
        if direct_restriction:
            state = RESTRICTION_ACTIVE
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
                start_time=str(getattr(listing, "start_time", "") or ""),
                policy_id=str(getattr(listing, "policy_id", "") or ""),
                policy_text=str(getattr(listing, "policy_text", "") or ""),
                administrative_checked=direct_restriction,
                restriction_substatus=(restriction_substatus(
                    admin_ended=bool(getattr(listing, "admin_ended", False)),
                    listing_on_hold=bool(getattr(listing, "listing_on_hold", False)),
                    listing_status=str(getattr(listing, "listing_status", "") or ""),
                ) if direct_restriction else ""),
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
    # Administrative evidence has priority over membership in ActiveList.
    admin_reader = getattr(trading, "get_listing_administrative_status", None)
    for index, entry in enumerate(entries):
        status = admin_by_id.get(entry.ebay_id)
        if status is None and entry.state == RESTRICTION_ACTIVE:
            continue
        if status is None and entry.ebay_id in planned_checks and callable(admin_reader):
            try:
                status = admin_reader(entry.ebay_id)
                _remember_admin_check(shop_id, entry.ebay_id, "ok", now=audit_now, database=database)
            except EbayApiError:
                _remember_admin_check(shop_id, entry.ebay_id, "error", now=audit_now, database=database)
        if status is None:
            continue
        restricted = bool(
            getattr(status, "admin_ended", False) or getattr(status, "listing_on_hold", False)
            or str(getattr(status, "listing_status", "") or "").strip().casefold() in {"ended", "completed"}
        )
        if restricted:
            entries[index] = replace(
                entry, state=RESTRICTION_ACTIVE,
                policy_id=str(getattr(status, "policy_id", "") or ""), policy_text=str(getattr(status, "policy_text", "") or ""),
                administrative_checked=True,
                restriction_substatus=restriction_substatus(
                    admin_ended=bool(getattr(status, "admin_ended", False)),
                    listing_on_hold=bool(getattr(status, "listing_on_hold", False)),
                    listing_status=str(getattr(status, "listing_status", "") or ""),
                ),
            )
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
                    state = RESTRICTION_ACTIVE
                    policy_id = status.policy_id
                    policy_text = status.policy_text
                elif str(status.listing_status or "").strip().lower() in {
                    "ended", "completed"
                }:
                    state = "ended_or_missing"
                elif str(status.listing_status or "").strip().lower() == "active":
                    state = "known"
            if status is None and callable(administrative_status) and (
                not callable(seller_hub_reader) or ebay_id in planned_checks
            ):
                try:
                    status = administrative_status(ebay_id)
                    administrative_checked = True
                    if status.admin_ended or status.listing_on_hold:
                        state = RESTRICTION_ACTIVE
                        policy_id = status.policy_id
                        policy_text = status.policy_text
                    elif str(status.listing_status or "").strip().lower() in {
                        "ended", "completed"
                    }:
                        state = "ended_or_missing"
                    elif str(status.listing_status or "").strip().lower() == "active":
                        state = "known"
                    _remember_admin_check(shop_id, ebay_id, "ok", now=audit_now, database=database)
                except EbayApiError:
                    # A failed confirmation is inconclusive and therefore must
                    # retain every local association for the next audit.
                    administrative_checked = True
                    _remember_admin_check(shop_id, ebay_id, "error", now=audit_now, database=database)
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
                    restriction_substatus=(restriction_substatus(
                        admin_ended=bool(getattr(status, "admin_ended", False)),
                        listing_on_hold=bool(getattr(status, "listing_on_hold", False)),
                        listing_status=str(getattr(status, "listing_status", "") or ""),
                    ) if state == RESTRICTION_ACTIVE else ""),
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
                RESTRICTION_ACTIVE,
                title=status.title or "",
                image_url=status.image_url or "",
                policy_id=status.policy_id,
                policy_text=status.policy_text,
                administrative_checked=True,
                restriction_substatus=restriction_substatus(
                    admin_ended=bool(status.admin_ended),
                    listing_on_hold=bool(status.listing_on_hold),
                    listing_status=str(status.listing_status or ""),
                ),
            )
        )
        seen_ids.add(status.item_id)
    entries.sort(key=lambda entry: (entry.state, entry.marketplace_id, entry.ebay_id))
    return SellerListingAudit(shop_id, len(remote), tuple(entries))


def persist_seller_listing_audit(
    audit: SellerListingAudit,
    *,
    observed_at: int | None = None,
    purge_ended: bool = True,
    database: str | Path = DATABASE,
) -> tuple[dict, ...]:
    """Persist a read-only API audit locally in the shared listings repository."""

    connection = get_shop_connection(audit.shop_id, database=str(database))
    if connection is None:
        raise ListingContractError(f"shop {audit.shop_id} eBay account is not connected")
    persisted = []
    for entry in audit.entries:
        if (
            entry.start_time
            and entry.marketplace_id
            and entry.marketplace_id != "EBAY_UNKNOWN"
            and entry.state not in {"missing_unconfirmed", "ended_or_missing", "inconsistent"}
            and entry.restriction_substatus != "removed"
        ):
            remember_ebay_listing_start(
                audit.shop_id,
                entry.ebay_id,
                entry.start_time,
                source_api="GetMyeBaySelling",
                source_field="Item.ListingDetails.StartTime",
                marketplace_id=entry.marketplace_id,
                listing_status="active",
                retrieved_at=observed_at,
                database=database,
            )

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
        if entry.state == RESTRICTION_ACTIVE:
            record_restriction_detection(
                audit.shop_id, entry.ebay_id,
                substatus=entry.restriction_substatus or "correctable",
                marketplace_id=entry.marketplace_id, policy_id=entry.policy_id,
                policy_text=entry.policy_text, source="seller_listing_audit",
                observed_at=observed_at, fallback=entry.to_dict(), database=database,
            )
            listing = upsert_discovered_listing(
                DiscoveredListingObservation(
                    shop_id=audit.shop_id, marketplace_id=entry.marketplace_id or "EBAY_UNKNOWN",
                    ebay_id=entry.ebay_id, channel="api", title=entry.title, sku=entry.sku,
                    available_quantity=entry.quantity_available, listing_format=entry.listing_format,
                    currency=entry.currency, current_price=entry.current_price,
                    category_name=entry.category_name, category_id=entry.category_id,
                    image_url=entry.image_url, ebay_account_id=connection.account_id,
                    api_model=entry.api_model,
                    remote_state=("ended" if entry.restriction_substatus == "removed" else "active"),
                    raw=entry.to_dict(),
                ), observed_at=observed_at, database=database,
            )
            value = listing.to_dict()
            value.update({"remoteState": "restricted", "purged": False})
            persisted.append(value)
            continue
        if entry.state == "ended_or_missing":
            if not purge_ended:
                persisted.append(
                    {
                        "shopId": audit.shop_id,
                        "ebayId": entry.ebay_id,
                        "marketplaceId": entry.marketplace_id,
                        "remoteState": "unknown",
                        "purged": False,
                        "candidateState": entry.state,
                    }
                )
                continue
            cleanup = purge_ended_listing_references(
                audit.shop_id,
                entry.ebay_id,
                protection_reason="remote_ended_or_missing",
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
                    "ended" if entry.state == "ended_or_missing" else "active"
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
    with connect_database(database) as conn:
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
