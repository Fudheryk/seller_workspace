from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import Mapping


class ContractError(ValueError):
    """Raised when marketplace-neutral data is internally inconsistent."""


class EvidenceState(StrEnum):
    REAL = "real"
    LOCAL = "local"
    SIMULATED = "simulated"
    UNAVAILABLE = "unavailable"


class CompetitionState(StrEnum):
    WINNING = "winning"
    COMPETITOR_AHEAD = "competitor_ahead"
    UNKNOWN = "unknown"


class MatchState(StrEnum):
    CONFIRMED = "confirmed"
    AMBIGUOUS = "ambiguous"
    NOT_FOUND = "not_found"
    ERROR = "error"
    UNVERIFIED = "unverified"


class RemoteOperationState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    WAITING_REMOTE = "waiting_remote"
    RETRY_WAIT = "retry_wait"
    NEEDS_REVIEW = "needs_review"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    UNCERTAIN = "uncertain"
    CANCELLED = "cancelled"


def _required(value: str, field_name: str) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        raise ContractError(f"{field_name} is required")
    return normalized


def _currency(value: str) -> str:
    normalized = _required(value, "currency").upper()
    if len(normalized) != 3 or not normalized.isalpha():
        raise ContractError("currency must be an ISO 4217 code")
    return normalized


@dataclass(frozen=True)
class Money:
    amount: Decimal
    currency: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "amount", Decimal(str(self.amount)))
        object.__setattr__(self, "currency", _currency(self.currency))

    def to_dict(self) -> dict:
        return {"amount": str(self.amount), "currency": self.currency}


@dataclass(frozen=True)
class MarketplaceRef:
    marketplace: str
    market_code: str
    currency: str
    locale: str
    legacy_site_id: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "marketplace", _required(self.marketplace, "marketplace").upper())
        object.__setattr__(self, "market_code", _required(self.market_code, "market_code").lower())
        object.__setattr__(self, "currency", _currency(self.currency))
        object.__setattr__(self, "locale", _required(self.locale, "locale"))


@dataclass(frozen=True)
class OfferPrice:
    item: Money | None
    shipping: Money | None
    total: Money | None

    def __post_init__(self) -> None:
        currencies = {
            value.currency for value in (self.item, self.shipping, self.total) if value is not None
        }
        if len(currencies) > 1:
            raise ContractError("offer price components must use one currency")

    @property
    def shipping_is_free(self) -> bool | None:
        return self.shipping.amount == 0 if self.shipping is not None else None

    def to_dict(self) -> dict:
        return {
            "item": self.item.to_dict() if self.item else None,
            "shipping": self.shipping.to_dict() if self.shipping else None,
            "total": self.total.to_dict() if self.total else None,
            "shippingIsFree": self.shipping_is_free,
        }


@dataclass(frozen=True)
class DeliveryPromise:
    destination_code: str
    service_level: str | None = None
    minimum_days: int | None = None
    maximum_days: int | None = None
    evidence: EvidenceState = EvidenceState.UNAVAILABLE

    def __post_init__(self) -> None:
        object.__setattr__(self, "destination_code", _required(self.destination_code, "destination_code"))
        if self.minimum_days is not None and self.minimum_days < 0:
            raise ContractError("minimum_days cannot be negative")
        if self.maximum_days is not None and self.maximum_days < 0:
            raise ContractError("maximum_days cannot be negative")
        if (
            self.minimum_days is not None
            and self.maximum_days is not None
            and self.minimum_days > self.maximum_days
        ):
            raise ContractError("minimum_days cannot exceed maximum_days")


@dataclass(frozen=True)
class CatalogMatch:
    product_id: int
    marketplace_ref: MarketplaceRef
    state: MatchState
    catalog_product_id: str | None = None
    method: str | None = None
    confidence: Decimal | None = None
    evidence: Mapping[str, object] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.product_id <= 0:
            raise ContractError("product_id must be positive")
        if self.confidence is not None:
            value = Decimal(str(self.confidence))
            if not Decimal("0") <= value <= Decimal("1"):
                raise ContractError("confidence must be between 0 and 1")
            object.__setattr__(self, "confidence", value)
        if self.state == MatchState.CONFIRMED and not self.catalog_product_id:
            raise ContractError("a confirmed match requires a catalog_product_id")


@dataclass(frozen=True)
class SellerListing:
    shop_id: int
    product_id: int
    marketplace_ref: MarketplaceRef
    environment: str
    seller_sku: str
    catalog_product_id: str | None = None
    remote_listing_id: str | None = None
    offer: OfferPrice | None = None
    available: bool | None = None
    quantity: int | None = None
    quantity_reliable: bool = False
    status: str = "unknown"

    def __post_init__(self) -> None:
        if self.shop_id <= 0 or self.product_id <= 0:
            raise ContractError("shop_id and product_id must be positive")
        object.__setattr__(self, "seller_sku", _required(self.seller_sku, "seller_sku"))
        environment = _required(self.environment, "environment").lower()
        if environment not in {"test", "live"}:
            raise ContractError("environment must be test or live")
        object.__setattr__(self, "environment", environment)
        if self.quantity is not None and self.quantity < 0:
            raise ContractError("quantity cannot be negative")
        if not self.quantity_reliable and self.quantity not in (None, 0):
            raise ContractError("an unreliable availability signal cannot become a sellable quantity")


@dataclass(frozen=True)
class CompetitivePosition:
    state: CompetitionState
    evidence: EvidenceState
    own_offer: OfferPrice | None = None
    lead_offer: OfferPrice | None = None
    price_gap: Money | None = None
    observed_at: int | None = None


@dataclass(frozen=True)
class PricingBreakdown:
    validated: bool
    currency: str
    supplier_price: Decimal | None = None
    supplier_discount: Decimal | None = None
    supplier_cost: Decimal | None = None
    shipping_cost: Decimal | None = None
    marketplace_fee: Decimal | None = None
    fee_tax: Decimal | None = None
    other_costs: Decimal | None = None
    sale_price: Decimal | None = None
    expected_profit: Decimal | None = None
    minimum_profit: Decimal | None = None
    reason: str | None = None
    exchange_rate: Decimal | None = None
    exchange_rate_at: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "currency", _currency(self.currency))

    def to_dict(self) -> dict:
        def number(value):
            return str(value) if value is not None else None

        return {
            "validated": self.validated,
            "currency": self.currency,
            "supplierPrice": number(self.supplier_price),
            "supplierDiscount": number(self.supplier_discount),
            "supplierCost": number(self.supplier_cost),
            "shippingCost": number(self.shipping_cost),
            "marketplaceFee": number(self.marketplace_fee),
            "feeTax": number(self.fee_tax),
            "otherCosts": number(self.other_costs),
            "salePrice": number(self.sale_price),
            "expectedProfit": number(self.expected_profit),
            "minimumProfit": number(self.minimum_profit),
            "reason": self.reason,
            "exchangeRate": number(self.exchange_rate),
            "exchangeRateAt": self.exchange_rate_at,
        }


@dataclass(frozen=True)
class RemoteOperation:
    operation_id: str
    state: RemoteOperationState
    remote_id: str | None = None
    queue_id: str | None = None
    retryable: bool = False
    uncertain: bool = False
    error_code: str | None = None
    error_message: str | None = None


@dataclass(frozen=True)
class ApiCallAudit:
    operation: str
    endpoint: str
    marketplace: str
    shop_id: int
    market_code: str
    sku_count: int
    http_status: int | None
    duration_ms: int
    attempt: int
    request_id: str | None = None
    queue_id: str | None = None
    error_codes: tuple[str, ...] = ()
    error_message: str | None = None

