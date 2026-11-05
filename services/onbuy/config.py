from __future__ import annotations

import os
from dataclasses import dataclass

from projects.seller_workspace.services.marketplaces.contracts import MarketplaceRef

ONBUY_UK = MarketplaceRef("ONBUY", "gb", "GBP", "en-GB", legacy_site_id=2000)


def _truthy(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _shop_env(name: str, shop_id: int) -> str:
    return (
        os.getenv(f"{name}_SHOP_{int(shop_id)}")
        or os.getenv(name)
        or ""
    ).strip()


@dataclass(frozen=True)
class OnBuyConfig:
    shop_id: int
    environment: str
    consumer_key: str
    secret_key: str
    marketplace_ref: MarketplaceRef = ONBUY_UK
    api_url: str = "https://api.onbuy.com"
    timeout_seconds: float = 30.0
    reads_enabled: bool = True
    writes_enabled: bool = False
    live_writes_enabled: bool = False

    @property
    def configured(self) -> bool:
        return bool(self.consumer_key and self.secret_key)

    @property
    def can_read(self) -> bool:
        return self.configured and self.reads_enabled

    @property
    def can_write(self) -> bool:
        if not self.configured or not self.writes_enabled:
            return False
        return self.environment == "test" or self.live_writes_enabled


def load_onbuy_config(shop_id: int, *, environment: str | None = None) -> OnBuyConfig:
    requested = (
        environment
        or _shop_env("ONBUY_ENVIRONMENT", shop_id)
        or "test"
    ).strip().lower()
    if requested not in {"test", "live"}:
        requested = "test"
    prefix = "ONBUY_TEST" if requested == "test" else "ONBUY_LIVE"
    return OnBuyConfig(
        shop_id=int(shop_id),
        environment=requested,
        consumer_key=_shop_env(f"{prefix}_CONSUMER_KEY", shop_id),
        secret_key=_shop_env(f"{prefix}_SECRET_KEY", shop_id),
        api_url=_shop_env("ONBUY_API_URL", shop_id) or "https://api.onbuy.com",
        timeout_seconds=float(_shop_env("ONBUY_TIMEOUT_SECONDS", shop_id) or "30"),
        reads_enabled=_truthy(
            _shop_env(f"{prefix}_READS_ENABLED", shop_id)
            or _shop_env("ONBUY_READS_ENABLED", shop_id),
            True,
        ),
        writes_enabled=_truthy(
            _shop_env(
                "ONBUY_LIVE_API_WRITES_ENABLED" if requested == "live"
                else "ONBUY_TEST_WRITES_ENABLED",
                shop_id,
            ),
            False,
        ),
        live_writes_enabled=_truthy(
            _shop_env("ONBUY_LIVE_WRITES_ENABLED", shop_id), False
        ),
    )
