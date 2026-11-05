from __future__ import annotations

from decimal import Decimal


class OnBuyPayloadError(ValueError):
    pass


def listing_update_payload(
    *,
    country_code: str,
    seller_sku: str,
    price: Decimal,
    quantity: int | None,
    quantity_reliable: bool,
) -> dict:
    """Build only the documented stock/price update contract.

    Supplier availability (0/1) is not accepted as an exact sellable quantity.
    """

    sku = str(seller_sku or "").strip()
    if not sku:
        raise OnBuyPayloadError("seller SKU is required")
    amount = Decimal(str(price))
    if amount <= 0:
        raise OnBuyPayloadError("validated positive price is required")
    if not quantity_reliable or quantity is None:
        raise OnBuyPayloadError("reliable numeric quantity is required")
    if int(quantity) < 0:
        raise OnBuyPayloadError("quantity cannot be negative")
    return {
        "country_code": str(country_code).lower(),
        "listings": [
            {"sku": sku, "price": float(amount.quantize(Decimal("0.01"))), "stock": int(quantity)}
        ],
    }


def product_create_payload(*_args, **_kwargs):
    raise OnBuyPayloadError(
        "OnBuy product creation payload is not enabled until category requirements "
        "and a real Test response have been validated"
    )

