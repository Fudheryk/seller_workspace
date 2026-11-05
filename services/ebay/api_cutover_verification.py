from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.accounts import get_shop_connection, get_valid_access_token
from projects.seller_workspace.services.ebay.api_cutover import (
    ApiCutoverError,
    get_api_cutover_pilot,
)
from projects.seller_workspace.services.ebay.client import EbayClient
from projects.seller_workspace.services.ebay.config import load_ebay_config
from projects.seller_workspace.services.ebay.inventory_client import EbayInventoryClient
from projects.seller_workspace.services.ebay.listing_routes import get_listing_routes
from projects.seller_workspace.services.ebay.review_queue import ReviewFinding, sync_review_findings
from projects.seller_workspace.services.ebay.service import get_ebay_marketplace_site_id

CUTOVER_VERIFICATION_SOURCE = "api_cutover"


@dataclass(frozen=True)
class ApiCutoverVerification:
    shop_id: int
    ebay_id: str
    api_model: str
    matched: bool
    expected_quantity: int
    remote_quantity: int
    expected_price: str
    remote_price: str
    api_calls: int = 1

    def to_dict(self) -> dict:
        return {
            "shopId": self.shop_id,
            "ebayId": self.ebay_id,
            "apiModel": self.api_model,
            "matched": self.matched,
            "expectedQuantity": self.expected_quantity,
            "remoteQuantity": self.remote_quantity,
            "expectedPrice": self.expected_price,
            "remotePrice": self.remote_price,
            "apiCalls": self.api_calls,
        }


def verify_api_cutover_pilot(
    shop_id: int,
    *,
    trading_client=None,
    inventory_client=None,
    database: str | Path = DATABASE,
) -> ApiCutoverVerification:
    """Read exactly one remote listing and compare its price/quantity to the pilot."""

    pilot = get_api_cutover_pilot(shop_id, database=database)
    if pilot is None:
        raise ApiCutoverError(f"shop {shop_id} has no API cutover pilot")
    if pilot.status not in {"awaiting_verification", "failed"}:
        raise ApiCutoverError(
            f"shop {shop_id} pilot cannot be verified while {pilot.status}"
        )
    if pilot.expected_quantity is None or pilot.expected_price is None:
        raise ApiCutoverError("cutover pilot has no submitted price/quantity snapshot")
    routes = get_listing_routes(shop_id, [pilot.ebay_id], database=database)
    route = routes.get(pilot.ebay_id)
    if route is None or route.api_model != pilot.api_model:
        raise ApiCutoverError("cutover pilot has no matching persisted API route")

    if pilot.api_model == "trading":
        client = trading_client or _trading_client(
            shop_id, pilot.marketplace_id, database
        )
        snapshot = client.get_listing(pilot.ebay_id)
        remote_quantity = snapshot.quantity_available
        remote_price = _price(snapshot.current_price)
    else:
        if not route.offer_id:
            raise ApiCutoverError("Inventory cutover pilot route has no offer ID")
        client = inventory_client or EbayInventoryClient(
            lambda force=False: get_valid_access_token(
                shop_id, force_refresh=force, database=str(database)
            )
        )
        snapshot = client.get_offer(route.offer_id, pilot.marketplace_id)
        remote_quantity = snapshot.available_quantity
        remote_price = _price(snapshot.price)

    expected_price = _price(pilot.expected_price)
    matched = (
        remote_quantity == pilot.expected_quantity
        and remote_price == expected_price
    )
    result = ApiCutoverVerification(
        shop_id=shop_id,
        ebay_id=pilot.ebay_id,
        api_model=pilot.api_model,
        matched=matched,
        expected_quantity=pilot.expected_quantity,
        remote_quantity=remote_quantity,
        expected_price=expected_price,
        remote_price=remote_price,
    )
    _record_verification(result, database)
    findings = [] if matched else [ReviewFinding(
        kind="pilot_verification_failed",
        subject_id=pilot.ebay_id,
        marketplace_id=pilot.marketplace_id,
        title="Le prix ou le stock du pilote diffère de la valeur attendue",
        details=result.to_dict(),
    )]
    sync_review_findings(
        shop_id,
        CUTOVER_VERIFICATION_SOURCE,
        findings,
        database=database,
    )
    return result


def _record_verification(
    result: ApiCutoverVerification, database: str | Path
) -> None:
    with connect_database(database) as conn:
        conn.execute(
            """
            UPDATE ebayApiCutoverPilots
            SET status=?, verifiedAt=CASE WHEN ? THEN strftime('%s', 'now') END,
                lastError=?, updated=strftime('%s', 'now')
            WHERE shopId=? AND ebayId=?
            """,
            (
                "verified" if result.matched else "failed",
                int(result.matched),
                None if result.matched else (
                    f"expected quantity/price {result.expected_quantity}/"
                    f"{result.expected_price}; remote "
                    f"{result.remote_quantity}/{result.remote_price}"
                ),
                result.shop_id,
                result.ebay_id,
            ),
        )


def _trading_client(shop_id: int, marketplace_id: str, database: str | Path):
    connection = get_shop_connection(shop_id, database=str(database))
    if connection is None:
        raise ApiCutoverError("seller OAuth account is not connected")

    def token_provider(force_refresh=False):
        return get_valid_access_token(
            shop_id, force_refresh=force_refresh, database=str(database)
        )

    return EbayClient(
        load_ebay_config(
            shop_id, get_ebay_marketplace_site_id(marketplace_id)
        ),
        token_provider=token_provider,
    )


def _price(value) -> str:
    try:
        return format(Decimal(str(value)).quantize(Decimal("0.01")), "f")
    except (InvalidOperation, ValueError) as exc:
        raise ApiCutoverError("remote pilot price is not numeric") from exc
