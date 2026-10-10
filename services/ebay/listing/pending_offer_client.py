from __future__ import annotations

from urllib.parse import quote

from projects.seller_workspace.services.ebay.client import EbayApiError
from projects.seller_workspace.services.ebay.inventory_client import EbayInventoryClient


class EbayPendingOfferClient(EbayInventoryClient):
    """Explicit Inventory API boundary for publishing and revising real listings."""

    def get_listing_fees(self, offer_ids: list[str], marketplace_id: str) -> dict:
        if not offer_ids or any(not str(offer_id).strip() for offer_id in offer_ids):
            raise EbayApiError("getListingFees requires at least one offerId")
        return self._request(
            "post",
            "/sell/inventory/v1/offer/get_listing_fees",
            marketplace_id=marketplace_id,
            payload={"offers": [{"offerId": str(offer_id)} for offer_id in offer_ids]},
            expected=(200,),
        )

    def publish_offer(self, offer_id: str, marketplace_id: str) -> str:
        payload = self._request(
            "post",
            f"/sell/inventory/v1/offer/{quote(offer_id, safe='')}/publish",
            marketplace_id=marketplace_id,
            expected=(200,),
        )
        listing_id = str(payload.get("listingId") or "").strip()
        if not listing_id:
            raise EbayApiError("eBay Inventory publishOffer response has no listingId")
        return listing_id

    def update_offer(self, offer_id: str, payload: dict, marketplace_id: str) -> None:
        self._request(
            "put",
            f"/sell/inventory/v1/offer/{quote(offer_id, safe='')}",
            marketplace_id=marketplace_id,
            payload=payload,
            expected=(200, 204),
        )

    def withdraw_offer(self, offer_id: str, marketplace_id: str) -> None:
        self._request(
            "post",
            f"/sell/inventory/v1/offer/{quote(offer_id, safe='')}/withdraw",
            marketplace_id=marketplace_id,
            expected=(200, 204),
        )

    def delete_offer(self, offer_id: str, marketplace_id: str) -> None:
        self._request(
            "delete",
            f"/sell/inventory/v1/offer/{quote(offer_id, safe='')}",
            marketplace_id=marketplace_id,
            expected=(204,),
        )
