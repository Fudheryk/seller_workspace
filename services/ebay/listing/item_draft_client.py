from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import requests

from projects.seller_workspace.services.ebay.client import EbayApiError, EbayConfigurationError
from projects.seller_workspace.services.ebay.rest_client import load_ebay_rest_api_url


@dataclass(frozen=True)
class CreatedItemDraft:
    item_draft_id: str
    sell_flow_url: str | None
    sell_flow_native_uri: str | None


class EbayItemDraftClient:
    """Minimal createItemDraft boundary. No publication operation is exposed."""

    def __init__(
        self,
        token_provider: Callable[[bool], str],
        *,
        base_url: str | None = None,
        session=None,
        timeout: float = 30.0,
    ):
        if timeout <= 0:
            raise EbayConfigurationError("eBay Listing timeout must be greater than zero")
        self.token_provider = token_provider
        self.base_url = (base_url or load_ebay_rest_api_url()).rstrip("/")
        self.session = session or requests.Session()
        self.timeout = timeout

    def create_item_draft(self, payload: dict, marketplace_id: str) -> CreatedItemDraft:
        path = "/sell/listing/v1_beta/item_draft"
        response = None
        for force_refresh in (False, True):
            headers = {
                "Authorization": f"Bearer {self.token_provider(force_refresh)}",
                "Accept": "application/json",
                "Content-Type": "application/json",
                "X-EBAY-C-MARKETPLACE-ID": marketplace_id,
            }
            try:
                response = self.session.post(
                    f"{self.base_url}{path}",
                    headers=headers,
                    json=payload,
                    timeout=self.timeout,
                )
            except requests.RequestException as exc:
                raise EbayApiError("Unable to call eBay Listing createItemDraft") from exc
            if response.status_code != 401 or force_refresh:
                break
        if response is None or response.status_code != 201:
            status = response.status_code if response is not None else "unknown"
            raise EbayApiError(
                f"eBay Listing createItemDraft failed with HTTP {status}: {_error_message(response)}"
            )
        try:
            decoded = response.json()
        except (TypeError, ValueError) as exc:
            raise EbayApiError("eBay Listing createItemDraft returned invalid JSON") from exc
        if not isinstance(decoded, dict):
            raise EbayApiError("eBay Listing createItemDraft returned non-object JSON")
        item_draft_id = str(decoded.get("itemDraftId") or "").strip()
        if not item_draft_id:
            raise EbayApiError("eBay Listing createItemDraft response has no itemDraftId")
        return CreatedItemDraft(
            item_draft_id=item_draft_id,
            sell_flow_url=_optional_string(decoded.get("sellFlowUrl")),
            sell_flow_native_uri=_optional_string(decoded.get("sellFlowNativeUri")),
        )


def _optional_string(value: object) -> str | None:
    normalized = str(value or "").strip()
    return normalized or None


def _error_message(response) -> str:
    if response is None:
        return "unknown error"
    try:
        payload = response.json()
    except (AttributeError, TypeError, ValueError):
        return "unknown error"
    errors = payload.get("errors") if isinstance(payload, dict) else None
    if isinstance(errors, list) and errors and isinstance(errors[0], dict):
        return str(errors[0].get("longMessage") or errors[0].get("message") or "unknown error")
    return "unknown error"
