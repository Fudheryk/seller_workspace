import os
from dataclasses import dataclass

from projects.seller_workspace.services.ebay.listing.models import ListingContractError

TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
FALSE_VALUES = frozenset({"0", "false", "no", "off", ""})


@dataclass(frozen=True)
class ListingEngineConfig:
    creation_enabled: bool
    llm_mode: str
    pending_offer_enabled: bool = False
    pending_offer_allow_production: bool = False
    ebay_environment: str = "production"


def _parse_boolean(value: str, name: str) -> bool:
    normalized = value.strip().lower()
    if normalized in TRUE_VALUES:
        return True
    if normalized in FALSE_VALUES:
        return False
    raise ListingContractError(f"{name} must be one of: 0, 1, false, true, no, yes, off, on")


def load_listing_engine_config() -> ListingEngineConfig:
    """Load rollout switches; listing creation is disabled when unspecified."""

    llm_mode = os.getenv("EBAY_LISTING_LLM_MODE", "mock").strip().lower()
    if llm_mode not in {"mock", "api"}:
        raise ListingContractError(f"unsupported EBAY_LISTING_LLM_MODE: {llm_mode}")
    environment = os.getenv("EBAY_ENVIRONMENT", "production").strip().lower()
    if environment not in {"sandbox", "production"}:
        raise ListingContractError(f"unsupported EBAY_ENVIRONMENT: {environment}")
    return ListingEngineConfig(
        creation_enabled=_parse_boolean(
            os.getenv("EBAY_LISTING_CREATION_ENABLED", "0"),
            "EBAY_LISTING_CREATION_ENABLED",
        ),
        llm_mode=llm_mode,
        pending_offer_enabled=_parse_boolean(
            os.getenv("EBAY_PENDING_OFFER_ENABLED", "0"),
            "EBAY_PENDING_OFFER_ENABLED",
        ),
        pending_offer_allow_production=_parse_boolean(
            os.getenv("EBAY_PENDING_OFFER_ALLOW_PRODUCTION", "0"),
            "EBAY_PENDING_OFFER_ALLOW_PRODUCTION",
        ),
        ebay_environment=environment,
    )


def require_listing_creation_enabled(config: ListingEngineConfig | None = None) -> None:
    """Fail closed before any Inventory API write operation."""

    current = config or load_listing_engine_config()
    if not current.creation_enabled:
        raise ListingContractError("eBay listing creation is disabled by EBAY_LISTING_CREATION_ENABLED")


def require_pending_offer_enabled(config: ListingEngineConfig | None = None) -> None:
    """Fail closed; Production additionally requires an explicit second opt-in."""

    current = config or load_listing_engine_config()
    require_listing_creation_enabled(current)
    if not current.pending_offer_enabled:
        raise ListingContractError("pending offers are disabled by EBAY_PENDING_OFFER_ENABLED")
    if current.ebay_environment == "production" and not current.pending_offer_allow_production:
        raise ListingContractError(
            "Production pending offers are blocked; validate in Sandbox first, then explicitly set "
            "EBAY_PENDING_OFFER_ALLOW_PRODUCTION=1"
        )
