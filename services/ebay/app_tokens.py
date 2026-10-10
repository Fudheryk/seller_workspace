import base64
import threading
import time
from dataclasses import dataclass
from typing import Callable

import requests

from projects.seller_workspace.services.ebay.client import EbayApiError
from projects.seller_workspace.services.ebay.config import EbayApplicationConfig, load_ebay_application_config

APPLICATION_SCOPE = "https://api.ebay.com/oauth/api_scope"
TOKEN_REFRESH_MARGIN_SECONDS = 120


@dataclass(frozen=True)
class CachedApplicationToken:
    value: str
    expires_at: float


class EbayApplicationTokenProvider:
    """Reuse one client-credentials token until it approaches expiration."""

    def __init__(
        self,
        config: EbayApplicationConfig,
        *,
        session=None,
        clock: Callable[[], float] = time.time,
    ):
        self.config = config
        self.session = session or requests.Session()
        self.clock = clock
        self._cached: CachedApplicationToken | None = None
        self._lock = threading.Lock()

    def get_token(self, force_refresh: bool = False) -> str:
        cached = self._cached
        if not force_refresh and cached is not None and self._is_usable(cached):
            return cached.value
        with self._lock:
            cached = self._cached
            if not force_refresh and cached is not None and self._is_usable(cached):
                return cached.value
            self._cached = self._request_token()
            return self._cached.value

    def _is_usable(self, cached: CachedApplicationToken | None) -> bool:
        return bool(cached and cached.expires_at - TOKEN_REFRESH_MARGIN_SECONDS > self.clock())

    def _request_token(self) -> CachedApplicationToken:
        credentials = base64.b64encode(f"{self.config.client_id}:{self.config.client_secret}".encode("utf-8")).decode(
            "ascii"
        )
        try:
            response = self.session.post(
                self.config.token_url,
                headers={
                    "Authorization": f"Basic {credentials}",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
                data={"grant_type": "client_credentials", "scope": APPLICATION_SCOPE},
                timeout=self.config.timeout,
            )
        except requests.RequestException as exc:
            raise EbayApiError("Unable to request an eBay application token") from exc
        if not 200 <= response.status_code < 300:
            raise EbayApiError(f"Unable to request an eBay application token (HTTP {response.status_code})")
        try:
            payload = response.json()
            token = str(payload["access_token"])
            expires_in = int(payload["expires_in"])
        except (KeyError, TypeError, ValueError) as exc:
            raise EbayApiError("eBay application token response is incomplete") from exc
        if not token or expires_in <= TOKEN_REFRESH_MARGIN_SECONDS:
            raise EbayApiError("eBay application token response has an invalid lifetime")
        return CachedApplicationToken(token, self.clock() + expires_in)


_default_provider: EbayApplicationTokenProvider | None = None
_default_provider_lock = threading.Lock()


def get_ebay_application_token(force_refresh: bool = False) -> str:
    """Return the process-wide cached application token."""

    global _default_provider
    if _default_provider is None:
        with _default_provider_lock:
            if _default_provider is None:
                _default_provider = EbayApplicationTokenProvider(load_ebay_application_config())
    return _default_provider.get_token(force_refresh)
