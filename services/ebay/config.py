import os
from dataclasses import dataclass

PRODUCTION_API_URL = "https://api.ebay.com/ws/api.dll"
SANDBOX_API_URL = "https://api.sandbox.ebay.com/ws/api.dll"
PRODUCTION_TOKEN_URL = "https://api.ebay.com/identity/v1/oauth2/token"
SANDBOX_TOKEN_URL = "https://api.sandbox.ebay.com/identity/v1/oauth2/token"
PRODUCTION_AUTH_URL = "https://auth.ebay.com/oauth2/authorize"
SANDBOX_AUTH_URL = "https://auth.sandbox.ebay.com/oauth2/authorize"
DEFAULT_OAUTH_SCOPES = ("https://api.ebay.com/oauth/api_scope",)


@dataclass(frozen=True)
class EbayConfig:
    site_id: int
    access_token: str | None = None
    refresh_token: str | None = None
    client_id: str | None = None
    client_secret: str | None = None
    api_url: str = PRODUCTION_API_URL
    token_url: str = PRODUCTION_TOKEN_URL
    compatibility_level: str = "1455"
    timeout: float = 30.0

    @property
    def can_authenticate(self) -> bool:
        return bool(self.access_token or (self.refresh_token and self.client_id and self.client_secret))


@dataclass(frozen=True)
class EbayOAuthConfig:
    environment: str
    client_id: str
    client_secret: str
    ru_name: str
    scopes: tuple[str, ...]
    authorization_url: str
    token_url: str
    timeout: float = 30.0

    def validate(self) -> None:
        missing = [
            name
            for name, value in (
                ("EBAY_CLIENT_ID", self.client_id),
                ("EBAY_CLIENT_SECRET", self.client_secret),
                ("EBAY_RUNAME", self.ru_name),
            )
            if not value
        ]
        if missing:
            raise ValueError(f"Missing eBay OAuth configuration: {', '.join(missing)}")


@dataclass(frozen=True)
class EbayApplicationConfig:
    environment: str
    client_id: str
    client_secret: str
    token_url: str
    timeout: float = 30.0

    def validate(self) -> None:
        missing = [
            name
            for name, value in (
                ("EBAY_CLIENT_ID", self.client_id),
                ("EBAY_CLIENT_SECRET", self.client_secret),
            )
            if not value
        ]
        if missing:
            raise ValueError(f"Missing eBay application configuration: {', '.join(missing)}")


def _shop_setting(name: str, shop_id: int) -> str | None:
    return os.getenv(f"{name}_SHOP_{shop_id}") or os.getenv(name)


def load_ebay_config(shop_id: int, site_id: int) -> EbayConfig:
    environment = os.getenv("EBAY_ENVIRONMENT", "production").strip().lower()
    sandbox = environment == "sandbox"
    return EbayConfig(
        site_id=site_id,
        access_token=_shop_setting("EBAY_ACCESS_TOKEN", shop_id),
        refresh_token=_shop_setting("EBAY_REFRESH_TOKEN", shop_id),
        client_id=os.getenv("EBAY_CLIENT_ID"),
        client_secret=os.getenv("EBAY_CLIENT_SECRET"),
        api_url=SANDBOX_API_URL if sandbox else PRODUCTION_API_URL,
        token_url=SANDBOX_TOKEN_URL if sandbox else PRODUCTION_TOKEN_URL,
        compatibility_level=os.getenv("EBAY_COMPATIBILITY_LEVEL", "1455"),
        timeout=float(os.getenv("EBAY_TIMEOUT_SECONDS", "30")),
    )


def load_ebay_oauth_config() -> EbayOAuthConfig:
    environment = os.getenv("EBAY_ENVIRONMENT", "production").strip().lower()
    sandbox = environment == "sandbox"
    scopes = tuple(filter(None, os.getenv("EBAY_OAUTH_SCOPES", " ".join(DEFAULT_OAUTH_SCOPES)).split()))
    config = EbayOAuthConfig(
        environment="sandbox" if sandbox else "production",
        client_id=os.getenv("EBAY_CLIENT_ID", "").strip(),
        client_secret=os.getenv("EBAY_CLIENT_SECRET", "").strip(),
        ru_name=os.getenv("EBAY_RUNAME", "").strip(),
        scopes=scopes,
        authorization_url=SANDBOX_AUTH_URL if sandbox else PRODUCTION_AUTH_URL,
        token_url=SANDBOX_TOKEN_URL if sandbox else PRODUCTION_TOKEN_URL,
        timeout=float(os.getenv("EBAY_TIMEOUT_SECONDS", "30")),
    )
    config.validate()
    return config


def load_ebay_application_config() -> EbayApplicationConfig:
    environment = os.getenv("EBAY_ENVIRONMENT", "production").strip().lower()
    sandbox = environment == "sandbox"
    config = EbayApplicationConfig(
        environment="sandbox" if sandbox else "production",
        client_id=os.getenv("EBAY_CLIENT_ID", "").strip(),
        client_secret=os.getenv("EBAY_CLIENT_SECRET", "").strip(),
        token_url=SANDBOX_TOKEN_URL if sandbox else PRODUCTION_TOKEN_URL,
        timeout=float(os.getenv("EBAY_TIMEOUT_SECONDS", "30")),
    )
    config.validate()
    return config
