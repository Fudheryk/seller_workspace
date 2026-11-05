from __future__ import annotations

from decimal import Decimal, InvalidOperation

from projects.seller_workspace.services.marketplaces.contracts import (
    CompetitionState,
    CompetitivePosition,
    EvidenceState,
    Money,
    OfferPrice,
)


class OnBuyResponseError(ValueError):
    pass


def _money(value, currency: str) -> Money | None:
    if value in (None, ""):
        return None
    try:
        return Money(Decimal(str(value)), currency)
    except (InvalidOperation, ValueError) as exc:
        raise OnBuyResponseError("OnBuy returned an invalid price") from exc


def _offer(item, shipping, total, currency: str) -> OfferPrice:
    return OfferPrice(
        item=_money(item, currency),
        shipping=_money(shipping, currency),
        total=_money(total, currency),
    )


def map_check_winning(payload: object, *, currency: str, observed_at: int) -> dict[str, CompetitivePosition]:
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        raise OnBuyResponseError("OnBuy check-winning response has no results array")
    mapped: dict[str, CompetitivePosition] = {}
    for raw in payload["results"]:
        if not isinstance(raw, dict):
            continue
        sku = str(raw.get("sku") or "").strip()
        if not sku:
            continue
        own = _offer(
            raw.get("item_price"), raw.get("delivery_price"), raw.get("price"), currency
        )
        lead = _offer(
            raw.get("lead_item_price"),
            raw.get("lead_delivery_price"),
            raw.get("lead_price"),
            currency,
        )
        winning_value = raw.get("winning")
        has_lead = any(value is not None for value in (lead.item, lead.shipping, lead.total))
        if winning_value is True:
            state = CompetitionState.WINNING
        elif winning_value is False and has_lead:
            state = CompetitionState.COMPETITOR_AHEAD
        else:
            state = CompetitionState.UNKNOWN
        gap = None
        if own.total is not None and lead.total is not None:
            gap = Money(own.total.amount - lead.total.amount, currency)
        mapped[sku] = CompetitivePosition(
            state=state,
            evidence=EvidenceState.REAL,
            own_offer=own,
            lead_offer=lead,
            price_gap=gap,
            observed_at=int(observed_at),
        )
    return mapped


def map_product_search(payload: object) -> tuple[dict, ...]:
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        raise OnBuyResponseError("OnBuy product search response has no results array")
    results = []
    for raw in payload["results"]:
        if not isinstance(raw, dict):
            continue
        opc = str(raw.get("opc") or "").strip()
        if not opc:
            continue
        results.append(
            {
                "opc": opc,
                "name": str(raw.get("name") or "").strip(),
                "url": str(raw.get("url") or "").strip(),
                "productCodes": tuple(
                    str(value).strip()
                    for value in (raw.get("product_codes") or [])
                    if str(value).strip()
                ),
            }
        )
    return tuple(results)


def map_listing_browse(payload: object) -> tuple[dict, ...]:
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        raise OnBuyResponseError("OnBuy listing response has no results array")
    results = []
    for raw in payload["results"]:
        if not isinstance(raw, dict):
            continue
        sku = str(raw.get("sku") or "").strip()
        if not sku:
            continue
        stock = raw.get("stock")
        try:
            stock = int(stock) if stock is not None else None
        except (TypeError, ValueError):
            stock = None
        results.append(
            {
                "sellerSku": sku,
                "name": str(raw.get("name") or "").strip(),
                "opc": str(raw.get("opc") or raw.get("product_encoded_id") or "").strip() or None,
                "remoteListingId": str(raw.get("product_listing_id") or "").strip() or None,
                "itemPrice": str(raw.get("price")) if raw.get("price") is not None else None,
                "stock": stock,
                "productUrl": str(raw.get("product_url") or "").strip() or None,
                "deliveryTemplateId": raw.get("delivery_template_id"),
                "handlingTime": raw.get("handling_time"),
                "remoteUpdatedAt": raw.get("updated_at"),
            }
        )
    return tuple(results)

