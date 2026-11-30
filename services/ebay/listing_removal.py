from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import time

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.accounts import get_shop_connection, get_valid_access_token
from projects.seller_workspace.services.ebay.activity import record_activity_event
from projects.seller_workspace.services.ebay.client import EbayApiError, EbayClient, EbayConfigurationError
from projects.seller_workspace.services.ebay.config import load_ebay_config
from projects.seller_workspace.services.ebay.discovered_listings import purge_ended_listing_references
from projects.seller_workspace.services.ebay.inventory_client import EbayInventoryClient
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing_history import archive_listing
from projects.seller_workspace.services.ebay.listing_routes import get_listing_routes
from projects.seller_workspace.services.ebay.listing_series import mark_listing_series_ended
from projects.seller_workspace.services.ebay.service import get_ebay_marketplace_site_id

ENDING_REASON_TO_EBAY = {
    "NotAvailable": "NotAvailable",
    "Ineffective": "OtherListingError",
    "LowVisibility": "OtherListingError",
    "LowAvailability": "NotAvailable",
    "SupplierMonitoringUnsupported": "NotAvailable",
    "CostTooHigh": "NotAvailable",
    "RequireCompliance": "OtherListingError",
    "OtherListingError": "OtherListingError",
    "Incorrect": "Incorrect",
    "LostOrBroken": "LostOrBroken",
}
ENDING_REASONS = set(ENDING_REASON_TO_EBAY)
MAX_BULK_REMOVALS = 50


@dataclass(frozen=True)
class ListingRemovalResult:
    ended_item_ids: tuple[str, ...]
    errors: dict[str, str]
    calls: int

    def to_dict(self) -> dict:
        return {
            "endedItemIds": list(self.ended_item_ids),
            "errors": self.errors,
            "calls": self.calls,
            "endedCount": len(self.ended_item_ids),
        }


def validate_bulk_removal_confirmations(item_ids, confirmations: object) -> None:
    """Require three explicit acknowledgements bound to the selected count."""

    values = list(dict.fromkeys(str(value).strip() for value in item_ids))
    steps = confirmations if isinstance(confirmations, dict) else {}
    if steps.get("selectionReviewed") is not True:
        raise ListingContractError("confirmation 1/3: review the exact eBay Item ID selection")
    if steps.get("permanentRemovalAccepted") is not True:
        raise ListingContractError("confirmation 2/3: accept that the eBay removal is permanent")
    expected_phrase = f"DELETE {len(values)}"
    if steps.get("phrase") != expected_phrase:
        raise ListingContractError(f"confirmation 3/3: type {expected_phrase} exactly")


def remove_shop_listings(
    shop_id: int,
    item_ids,
    reason: str,
    *,
    operator_comment: str = "",
    confirmations: object = None,
    database: str | Path = DATABASE,
) -> ListingRemovalResult:
    """End selected active listings through their authoritative API model."""

    values = list(dict.fromkeys(str(value).strip() for value in item_ids))
    if not values or len(values) > MAX_BULK_REMOVALS or any(not value.isdigit() for value in values):
        raise ListingContractError("select between 1 and 50 numeric eBay Item IDs")
    validate_bulk_removal_confirmations(values, confirmations)
    if reason not in ENDING_REASONS:
        raise ListingContractError("unsupported eBay listing ending reason")
    comment = str(operator_comment or "").strip()
    if reason in {"RequireCompliance", "OtherListingError"} and not comment:
        raise ListingContractError("an operator comment is required for this ending reason")
    ebay_reason = ENDING_REASON_TO_EBAY[reason]
    connection = get_shop_connection(shop_id, database=str(database))
    if connection is None:
        raise ListingContractError("this shop has no connected eBay account")

    placeholders = ",".join("?" for _ in values)
    with connect_database(database) as conn:
        rows = conn.execute(
            f"""
            SELECT ebayId, marketplaceId, apiModel, remoteState, currency
            FROM ebayDiscoveredListings
            WHERE shopId=? AND ebayId IN ({placeholders})
            """,
            (shop_id, *values),
        ).fetchall()
    discovered = {str(row[0]): row for row in rows}
    errors = {
        item_id: "listing is not an active item in this shop"
        for item_id in values
        if item_id not in discovered or str(discovered[item_id][3]) != "active"
    }
    routes = get_listing_routes(shop_id, values, database=database)
    trading: dict[str, list[str]] = {}
    inventory = []
    for item_id in values:
        if item_id in errors:
            continue
        row = discovered[item_id]
        marketplace_id = _removal_marketplace(str(row[1]), str(row[4] or ""))
        route = routes.get(item_id)
        api_model = route.api_model if route else str(row[2] or "unknown")
        if route and route.ebay_account_id not in {None, connection.account_id}:
            errors[item_id] = "listing belongs to another connected eBay account"
        elif api_model == "inventory":
            if not route or not route.offer_id:
                errors[item_id] = "Inventory listing has no removable offer ID"
            else:
                inventory.append((item_id, marketplace_id, route.offer_id))
        else:
            trading.setdefault(marketplace_id, []).append(item_id)

    def token_provider(force_refresh=False):
        return get_valid_access_token(
            shop_id, force_refresh=force_refresh, database=str(database)
        )

    ended = []
    confirmed_ends: dict[str, dict] = {}
    calls = 0
    for marketplace_id, grouped_ids in trading.items():
        try:
            client = EbayClient(
                load_ebay_config(shop_id, get_ebay_marketplace_site_id(marketplace_id)),
                token_provider=token_provider,
            )
            partial = client.end_listings(grouped_ids, ebay_reason)
        except (EbayApiError, EbayConfigurationError) as exc:
            errors.update({item_id: str(exc) for item_id in grouped_ids})
            continue
        ended.extend(partial.ended_item_ids)
        for item_id, ended_at in getattr(partial, "ended_at", {}).items():
            confirmed_ends[str(item_id)] = {
                "endTime": str(ended_at),
                "endSource": "trading.EndItems.EndTime",
            }
        errors.update(partial.errors)
        calls += partial.calls

    inventory_client = EbayInventoryClient(token_provider)
    for item_id, marketplace_id, offer_id in inventory:
        try:
            inventory_client.delete_offer(offer_id, marketplace_id)
        except (EbayApiError, EbayConfigurationError) as exc:
            errors[item_id] = str(exc)
            continue
        ended.append(item_id)
        confirmed_ends[item_id] = {
            "endAt": int(time.time()),
            "endSource": "inventory.deleteOffer.success",
        }
        calls += 1

    _record_local_removals(
        shop_id,
        ended,
        reason,
        database,
        operator_comment=comment,
        confirmed_ends=confirmed_ends,
    )
    return ListingRemovalResult(tuple(ended), errors, calls)


def _removal_marketplace(marketplace_id: str, currency: str) -> str:
    """Recover only unambiguous legacy marketplace observations.

    Older discovery runs did not recognize eBay Australia's ``Site`` value and
    persisted those listings as EBAY_UNKNOWN. AUD uniquely identifies that
    marketplace among the sites currently routed by this application.
    """

    if marketplace_id == "EBAY_UNKNOWN" and currency.strip().upper() == "AUD":
        return "EBAY_AU"
    return marketplace_id


def _record_local_removals(
    shop_id: int,
    item_ids: list[str],
    reason: str,
    database,
    *,
    operator_comment: str = "",
    confirmed_ends: dict[str, dict] | None = None,
) -> None:
    confirmed_ends = confirmed_ends or {}
    for item_id in item_ids:
        end_evidence = _confirmed_end_evidence(
            confirmed_ends.get(str(item_id)), fallback_at=int(time.time())
        )
        history_details = {
            "operatorComment": operator_comment,
            "endConfirmed": True,
            "endSource": end_evidence["endSource"],
            "endTime": end_evidence["endTime"],
        }
        archive_listing(
            shop_id,
            item_id,
            "manual_ended",
            reason_code=reason,
            reason_text={
                "NotAvailable": "Items are no longer available",
                "Ineffective": "Ineffective product (many impressions, no views)",
                "LowVisibility": "Ineffective product (few impressions, no views)",
                "LowAvailability": "Low availability (frequently unavailable)",
                "SupplierMonitoringUnsupported": "Supplier monitoring is not supported for this source",
                "CostTooHigh": "Cost too high",
                "RequireCompliance": "Require compliance",
                "OtherListingError": "Duplicate or listing error",
                "Incorrect": "Incorrect price or information",
                "LostOrBroken": "Items are lost or broken",
            }.get(reason, reason),
            occurred_at=end_evidence["endAt"],
            details=history_details,
            database=database,
        )
        mark_listing_series_ended(
            shop_id,
            item_id,
            ended_at=end_evidence["endAt"],
            database=database,
        )
        cleanup = purge_ended_listing_references(shop_id, item_id, database=database)
        history = {
            "state": "manual_ended",
            "reasonCode": reason,
        }
        record_activity_event(
            shop_id,
            "listing",
            "listing_ended_by_seller",
            "eBay listing ended by seller",
            subject_type="ebay_listing",
            subject_id=item_id,
            source="seller_web",
            actor="user",
            after={"remoteState": "ended", "endingReason": reason},
            details={
                "destructive": True,
                "cleanup": cleanup,
                "ebayEndingReason": ENDING_REASON_TO_EBAY[reason],
                "history": history,
                "operatorComment": operator_comment,
                "endConfirmed": True,
                "endSource": end_evidence["endSource"],
                "endTime": end_evidence["endTime"],
            },
            created_at=end_evidence["endAt"],
            database=database,
        )


def _confirmed_end_evidence(raw: dict | None, *, fallback_at: int) -> dict:
    """Normalize a successful end response into durable lifecycle evidence."""

    evidence = raw if isinstance(raw, dict) else {}
    source = str(evidence.get("endSource") or "successful_end_workflow")
    raw_time = str(evidence.get("endTime") or "").strip()
    end_at = evidence.get("endAt")
    if raw_time:
        try:
            parsed = datetime.fromisoformat(raw_time.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                raise ValueError("timezone is required")
            end_at = int(parsed.timestamp())
            raw_time = parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        except (TypeError, ValueError):
            raw_time = ""
    try:
        end_at = int(end_at)
    except (TypeError, ValueError):
        end_at = int(fallback_at)
    if not raw_time:
        raw_time = datetime.fromtimestamp(end_at, timezone.utc).isoformat().replace(
            "+00:00", "Z"
        )
    return {"endAt": end_at, "endTime": raw_time, "endSource": source}
