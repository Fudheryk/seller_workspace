import pytest

from projects.seller_workspace.services.ebay.listing.config import ListingEngineConfig, require_pending_offer_enabled
from projects.seller_workspace.services.ebay.listing.models import ListingContractError


def config(environment="sandbox", enabled=True, allow_production=False):
    return ListingEngineConfig(True, "mock", enabled, allow_production, environment)


def test_pending_offer_is_allowed_in_sandbox_after_one_feature_flag():
    require_pending_offer_enabled(config())


def test_pending_offer_production_requires_second_explicit_opt_in():
    with pytest.raises(ListingContractError, match="Production pending offers are blocked"):
        require_pending_offer_enabled(config("production"))
    require_pending_offer_enabled(config("production", allow_production=True))


def test_pending_offer_feature_is_disabled_by_default():
    with pytest.raises(ListingContractError, match="EBAY_PENDING_OFFER_ENABLED"):
        require_pending_offer_enabled(config(enabled=False))
