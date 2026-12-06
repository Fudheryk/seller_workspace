from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import quote

import requests

from projects.seller_workspace.services.ebay.client import EbayApiError, EbayConfigurationError
from projects.seller_workspace.services.ebay.rest_client import load_ebay_rest_api_url

TRANSIENT_SERVER_STATUSES = frozenset({429, 500, 502, 503, 504})
TRANSIENT_ERROR_IDS = frozenset({"25604"})
IDEMPOTENT_RETRY_METHODS = frozenset({"get", "put"})
BULK_RETRY_DELAYS_SECONDS = (15.0, 30.0, 60.0)


@dataclass(frozen=True)
class EbayInventoryOffer:
    offer_id: str
    sku: str
    marketplace_id: str
    status: str | None
    listing_id: str | None = None


@dataclass(frozen=True)
class EbayInventoryItemWriteResult:
    reconciliation_state: str = "not_needed"
    retry_performed: bool = False


@dataclass(frozen=True)
class EbayInventoryBulkUpdateResult:
    successful_offer_ids: tuple[str, ...]
    warnings: tuple[str, ...] = ()
    errors: tuple[tuple[str, str], ...] = ()
    attempts: int = 1


@dataclass(frozen=True)
class EbayInventoryOfferSnapshot:
    offer_id: str
    available_quantity: int
    price: str
    currency: str


class EbayInventoryRequestError(EbayApiError):
    def __init__(
        self,
        message: str,
        *,
        status_code: int | None,
        request_id: str = "",
        error_ids: tuple[str, ...] = (),
        reconciliation_state: str | None = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.request_id = request_id
        self.error_ids = error_ids
        self.reconciliation_state = reconciliation_state
        self.attempt_count = 1

    @property
    def transient(self) -> bool:
        return (
            self.status_code is None
            or self.status_code in TRANSIENT_SERVER_STATUSES
            or bool(TRANSIENT_ERROR_IDS.intersection(self.error_ids))
        )


class EbayInventoryClient:
    """Inventory API boundary limited to Inventory Item and unpublished Offer creation.

    There is intentionally no publishOffer operation in this client.
    """

    def __init__(
        self,
        token_provider: Callable[[bool], str],
        *,
        base_url: str | None = None,
        session=None,
        timeout: float = 30.0,
        retry_delay_seconds: float = 1.0,
        sleeper: Callable[[float], None] = time.sleep,
    ):
        if timeout <= 0:
            raise EbayConfigurationError("eBay Inventory timeout must be greater than zero")
        if retry_delay_seconds < 0:
            raise EbayConfigurationError("eBay Inventory retry delay must not be negative")
        self.token_provider = token_provider
        self.base_url = (base_url or load_ebay_rest_api_url()).rstrip("/")
        self.session = session or requests.Session()
        self.timeout = timeout
        self.retry_delay_seconds = retry_delay_seconds
        self.sleeper = sleeper
        self.last_request_attempts = 0
        self.last_request_id = ""

    def create_or_replace_inventory_item(
        self, sku: str, payload: dict, marketplace_id: str
    ) -> EbayInventoryItemWriteResult:
        """Idempotently write an item and reconcile an ambiguous first response.

        A transient PUT failure can mean that eBay persisted all or part of the item.
        Read the SKU before the single replay so an already-complete item is not
        needlessly rewritten. Offer POST requests deliberately do not use this path.
        """

        path = f"/sell/inventory/v1/inventory_item/{quote(sku, safe='')}"
        try:
            self._request(
                "put", path, marketplace_id=marketplace_id, payload=payload,
                expected=(200, 204), retry_transient=False,
            )
            return EbayInventoryItemWriteResult()
        except EbayInventoryRequestError as first_error:
            if not first_error.transient:
                raise

        self.sleeper(self.retry_delay_seconds)
        reconciliation_state = "unknown"
        try:
            status, remote = self._request(
                "get", path, marketplace_id=marketplace_id, expected=(200, 404),
                retry_transient=False, return_status=True,
            )
            if status == 404:
                reconciliation_state = "absent"
            elif _contains_expected_payload(remote, payload):
                return EbayInventoryItemWriteResult("complete", False)
            else:
                reconciliation_state = "partial"
        except EbayApiError:
            # The identical PUT is safe even when the diagnostic GET is unavailable.
            reconciliation_state = "get_failed"

        try:
            self._request(
                "put", path, marketplace_id=marketplace_id, payload=payload,
                expected=(200, 204), retry_transient=False,
            )
        except EbayInventoryRequestError as retry_error:
            retry_error.reconciliation_state = reconciliation_state
            raise
        return EbayInventoryItemWriteResult(reconciliation_state, True)

    def get_offers(self, sku: str, marketplace_id: str) -> tuple[EbayInventoryOffer, ...]:
        try:
            payload = self._request(
                "get",
                "/sell/inventory/v1/offer",
                marketplace_id=marketplace_id,
                params={"sku": sku, "limit": 100},
                expected=(200,),
            )
        except EbayInventoryRequestError as exc:
            # eBay answers 404/25713 when the filtered SKU has no Offer yet.
            # In the create workflow this is the expected signal to call createOffer.
            if exc.status_code == 404 and "25713" in exc.error_ids:
                return ()
            raise
        raw_offers = payload.get("offers", [])
        if not isinstance(raw_offers, list):
            raise EbayApiError("eBay Inventory getOffers returned an invalid offers field")
        offers = []
        for raw in raw_offers:
            if not isinstance(raw, dict) or not raw.get("offerId"):
                continue
            listing = raw.get("listing") if isinstance(raw.get("listing"), dict) else {}
            listing_id = str(listing.get("listingId") or raw.get("listingId") or "").strip()
            offers.append(
                EbayInventoryOffer(
                    offer_id=str(raw["offerId"]),
                    sku=str(raw.get("sku") or sku),
                    marketplace_id=str(raw.get("marketplaceId") or marketplace_id),
                    status=str(raw["status"]) if raw.get("status") is not None else None,
                    listing_id=listing_id or None,
                )
            )
        return tuple(offers)

    def get_offer(
        self, offer_id: str, marketplace_id: str
    ) -> EbayInventoryOfferSnapshot:
        normalized_offer_id = str(offer_id).strip()
        if not normalized_offer_id:
            raise EbayConfigurationError("getOffer requires an offer ID")
        payload = self._request(
            "get",
            f"/sell/inventory/v1/offer/{quote(normalized_offer_id, safe='')}",
            marketplace_id=marketplace_id,
            expected=(200,),
        )
        pricing = payload.get("pricingSummary")
        amount = pricing.get("price") if isinstance(pricing, dict) else None
        quantity = payload.get("availableQuantity")
        if (
            isinstance(quantity, bool)
            or not isinstance(quantity, int)
            or not isinstance(amount, dict)
            or not str(amount.get("value") or "").strip()
        ):
            raise EbayApiError("getOffer returned incomplete price or quantity data")
        return EbayInventoryOfferSnapshot(
            offer_id=str(payload.get("offerId") or normalized_offer_id),
            available_quantity=quantity,
            price=str(amount["value"]),
            currency=str(amount.get("currency") or ""),
        )

    def get_offer_document(self, offer_id: str, marketplace_id: str) -> dict:
        """Return the complete Offer document for a content revision."""

        normalized_offer_id = str(offer_id).strip()
        if not normalized_offer_id:
            raise EbayConfigurationError("getOffer requires an offer ID")
        payload = self._request(
            "get",
            f"/sell/inventory/v1/offer/{quote(normalized_offer_id, safe='')}",
            marketplace_id=marketplace_id,
            expected=(200,),
        )
        if not isinstance(payload, dict):
            raise EbayApiError("getOffer returned an invalid offer document")
        return payload

    def get_inventory_item(self, sku: str, marketplace_id: str) -> dict:
        """Return the complete Inventory Item document for a content revision."""

        normalized_sku = str(sku).strip()
        if not normalized_sku:
            raise EbayConfigurationError("getInventoryItem requires a SKU")
        payload = self._request(
            "get",
            f"/sell/inventory/v1/inventory_item/{quote(normalized_sku, safe='')}",
            marketplace_id=marketplace_id,
            expected=(200,),
        )
        if not isinstance(payload, dict):
            raise EbayApiError("getInventoryItem returned an invalid item document")
        return payload

    def get_inventory_items(
        self, marketplace_id: str, *, limit: int = 100
    ) -> tuple[dict, ...]:
        """Read all Inventory Item documents with bounded pagination."""

        if limit < 1 or limit > 100:
            raise EbayConfigurationError("getInventoryItems limit must be between 1 and 100")
        offset = 0
        items = []
        while True:
            payload = self._request(
                "get",
                "/sell/inventory/v1/inventory_item",
                marketplace_id=marketplace_id,
                params={"limit": limit, "offset": offset},
                expected=(200,),
            )
            raw_items = payload.get("inventoryItems")
            if not isinstance(raw_items, list):
                raise EbayApiError("getInventoryItems returned an invalid inventoryItems field")
            for raw in raw_items:
                if isinstance(raw, dict) and str(raw.get("sku") or "").strip():
                    items.append(raw)
            total = payload.get("total")
            if isinstance(total, bool) or not isinstance(total, int) or total < 0:
                raise EbayApiError("getInventoryItems returned an invalid total")
            offset += len(raw_items)
            if not raw_items or offset >= total:
                return tuple(items)

    def create_offer(self, payload: dict, marketplace_id: str) -> str:
        response = self._request(
            "post",
            "/sell/inventory/v1/offer",
            marketplace_id=marketplace_id,
            payload=payload,
            expected=(201,),
        )
        offer_id = str(response.get("offerId") or "").strip()
        if not offer_id:
            raise EbayApiError("eBay Inventory createOffer response has no offerId")
        return offer_id

    def update_offer(self, offer_id: str, payload: dict, marketplace_id: str) -> None:
        self._request(
            "put",
            f"/sell/inventory/v1/offer/{quote(str(offer_id).strip(), safe='')}",
            marketplace_id=marketplace_id,
            payload=payload,
            expected=(200, 204),
        )

    def get_inventory_location(self, merchant_location_key: str, marketplace_id: str) -> dict | None:
        status, payload = self._request(
            "get",
            f"/sell/inventory/v1/location/{quote(str(merchant_location_key).strip(), safe='')}",
            marketplace_id=marketplace_id,
            expected=(200, 404),
            return_status=True,
        )
        return None if status == 404 else payload

    def create_inventory_location(
        self, merchant_location_key: str, payload: dict, marketplace_id: str
    ) -> None:
        self._request(
            "post",
            f"/sell/inventory/v1/location/{quote(str(merchant_location_key).strip(), safe='')}",
            marketplace_id=marketplace_id,
            payload=payload,
            expected=(204,),
        )

    def update_inventory_location(
        self, merchant_location_key: str, payload: dict, marketplace_id: str
    ) -> None:
        self._request(
            "post",
            f"/sell/inventory/v1/location/{quote(str(merchant_location_key).strip(), safe='')}/update_location_details",
            marketplace_id=marketplace_id,
            payload=payload,
            expected=(204,),
        )

    def delete_offer(self, offer_id: str, marketplace_id: str) -> None:
        """Delete an Inventory offer and end its active eBay listing."""

        normalized_offer_id = str(offer_id).strip()
        if not normalized_offer_id:
            raise EbayConfigurationError("deleteOffer requires an offer ID")
        self._request(
            "delete",
            f"/sell/inventory/v1/offer/{quote(normalized_offer_id, safe='')}",
            marketplace_id=marketplace_id,
            expected=(204,),
            retry_transient=False,
        )

    def bulk_update_price_quantity(
        self, requests_payload: list[dict], marketplace_id: str
    ) -> EbayInventoryBulkUpdateResult:
        """Update at most 25 Inventory Items and return per-Offer successes."""

        if not requests_payload or len(requests_payload) > 25:
            raise EbayConfigurationError("bulk price/quantity requires 1 to 25 requests")
        status_code, payload = self._request(
            "post", "/sell/inventory/v1/bulk_update_price_quantity",
            marketplace_id=marketplace_id, payload={"requests": requests_payload},
            # 207 is the documented per-record result for a mixed bulk call.
            # The response body remains authoritative: keep the successful
            # Offers and surface only rejected entries as warnings.
            expected=(200, 207, 400),
            return_status=True,
            transient_retry_delays=BULK_RETRY_DELAYS_SECONDS,
        )
        responses = payload.get("responses")
        if not isinstance(responses, list):
            message = _payload_error_message(payload)
            raise EbayInventoryRequestError(
                "eBay bulkUpdatePriceQuantity returned no per-item responses"
                + (f": {message}" if message != "unknown error" else ""),
                status_code=status_code,
                request_id=self.last_request_id,
                error_ids=_payload_error_ids(payload),
            )
        successful = []
        warnings = []
        failures = []
        for response in responses:
            if not isinstance(response, dict):
                continue
            offer_id = str(response.get("offerId") or "").strip()
            status = int(response.get("statusCode") or 0)
            if offer_id and 200 <= status < 300:
                successful.append(offer_id)
                continue
            # eBay emits a successful SKU-level response before the Offer-level
            # response. It has no offerId and is informational, not a warning.
            if not offer_id and 200 <= status < 300:
                continue
            errors = response.get("errors")
            identity = str(offer_id or response.get("sku") or "unknown")
            message = _payload_error_message({"errors": errors}) if errors else "unknown error"
            warning = f"{identity}: HTTP {status or 'unknown'}: {message}"
            warnings.append(warning)
            failures.append((identity, warning))
        if self.last_request_attempts > 1:
            warnings.insert(
                0,
                f"eBay bulk request succeeded after {self.last_request_attempts} attempts",
            )
        return EbayInventoryBulkUpdateResult(
            tuple(successful), tuple(warnings), tuple(failures), self.last_request_attempts
        )

    def bulk_migrate_listings(self, listing_ids: list[str], marketplace_id: str) -> dict:
        """Ask eBay to migrate one to five same-marketplace Trading listings."""

        values = [str(value).strip() for value in listing_ids]
        if not values or len(values) > 5 or any(not value for value in values):
            raise EbayConfigurationError("bulk listing migration requires 1 to 5 listing IDs")
        return self._request(
            "post", "/sell/inventory/v1/bulk_migrate_listing",
            marketplace_id=marketplace_id,
            payload={"requests": [{"listingId": value} for value in values]},
            # eBay returns 400 when every per-listing response failed and 207
            # for mixed batches. Both still carry the useful ``responses``
            # contract and must be interpreted by the migration service.
            expected=(200, 207, 400),
        )

    def _request(
        self,
        method: str,
        path: str,
        *,
        marketplace_id: str,
        payload: dict | None = None,
        params: dict | None = None,
        expected: tuple[int, ...],
        retry_transient: bool = True,
        return_status: bool = False,
        transient_retry_delays: tuple[float, ...] | None = None,
    ) -> dict | tuple[int, dict]:
        response = None
        force_refresh = False
        transient_retries = 0
        retry_delays = (
            transient_retry_delays
            if transient_retry_delays is not None
            else (self.retry_delay_seconds,)
        )
        retryable_method = method in IDEMPOTENT_RETRY_METHODS or transient_retry_delays is not None
        self.last_request_attempts = 0
        self.last_request_id = ""
        while True:
            token = self.token_provider(force_refresh)
            headers = {
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
                "Content-Type": "application/json",
                "Content-Language": _content_language(marketplace_id),
                "X-EBAY-C-MARKETPLACE-ID": marketplace_id,
            }
            try:
                self.last_request_attempts += 1
                response = getattr(self.session, method)(
                    f"{self.base_url}{path}",
                    headers=headers,
                    json=payload if method in {"put", "post"} else None,
                    params=params,
                    timeout=self.timeout,
                )
            except requests.RequestException as exc:
                if retry_transient and retryable_method and transient_retries < len(retry_delays):
                    delay = retry_delays[transient_retries]
                    transient_retries += 1
                    self.sleeper(delay)
                    continue
                error = EbayInventoryRequestError(
                    f"Unable to call eBay Inventory {method.upper()} {path}",
                    status_code=None,
                )
                error.attempt_count = self.last_request_attempts
                raise error from exc
            if response.status_code == 401 and not force_refresh:
                self.last_request_id = _request_id(response)
                force_refresh = True
                continue
            self.last_request_id = _request_id(response)
            if (
                response.status_code in TRANSIENT_SERVER_STATUSES
                and retry_transient
                and retryable_method
                and transient_retries < len(retry_delays)
            ):
                delay = retry_delays[transient_retries]
                transient_retries += 1
                self.sleeper(delay)
                continue
            if (
                retry_transient
                and retryable_method
                and transient_retries < len(retry_delays)
                and TRANSIENT_ERROR_IDS.intersection(_error_ids(response))
            ):
                delay = retry_delays[transient_retries]
                transient_retries += 1
                self.sleeper(delay)
                continue
            break
        if response is None or response.status_code not in expected:
            status = response.status_code if response is not None else "unknown"
            request_id = _request_id(response)
            suffix = f" (eBay request ID: {request_id})" if request_id else ""
            error = EbayInventoryRequestError(
                f"eBay Inventory {method.upper()} {path} failed with HTTP {status}: "
                f"{_error_message(response)}{suffix}",
                status_code=response.status_code if response is not None else None,
                request_id=request_id,
                error_ids=_error_ids(response),
            )
            error.attempt_count = self.last_request_attempts
            raise error
        if response.status_code == 204 or not getattr(response, "content", b""):
            decoded = {}
            return (response.status_code, decoded) if return_status else decoded
        try:
            decoded = response.json()
        except (TypeError, ValueError) as exc:
            raise EbayApiError(f"eBay Inventory {method.upper()} {path} returned invalid JSON") from exc
        if not isinstance(decoded, dict):
            raise EbayApiError(f"eBay Inventory {method.upper()} {path} returned non-object JSON")
        return (response.status_code, decoded) if return_status else decoded


def _contains_expected_payload(actual: Any, expected: Any) -> bool:
    """Return whether the GET representation contains the complete intended PUT state."""

    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(
            key in actual and _contains_expected_payload(actual[key], value)
            for key, value in expected.items()
        )
    if isinstance(expected, list):
        return isinstance(actual, list) and actual == expected
    return actual == expected


def _content_language(marketplace_id: str) -> str:
    return {"EBAY_FR": "fr-FR", "EBAY_GB": "en-GB", "EBAY_DE": "de-DE"}.get(marketplace_id, "en-US")


def _error_message(response) -> str:
    if response is None:
        return "unknown error"
    try:
        payload = response.json()
    except (AttributeError, TypeError, ValueError):
        return "unknown error"
    return _payload_error_message(payload)


def _payload_error_message(payload) -> str:
    errors = payload.get("errors") if isinstance(payload, dict) else None
    if isinstance(errors, list):
        messages = []
        for error in errors:
            if not isinstance(error, dict):
                continue
            message = str(error.get("longMessage") or error.get("message") or "unknown error")
            error_id = str(error.get("errorId") or error.get("code") or "").strip()
            parameters = error.get("parameters")
            if isinstance(parameters, list):
                details = [
                    f"{value.get('name')}={value.get('value')}"
                    for value in parameters if isinstance(value, dict) and value.get("name")
                ]
                if details:
                    message = f"{message} ({', '.join(details)})"
            messages.append(f"{error_id}: {message}" if error_id else message)
        if messages:
            return "; ".join(messages)
    return "unknown error"


def _payload_error_ids(payload) -> tuple[str, ...]:
    errors = payload.get("errors") if isinstance(payload, dict) else None
    if not isinstance(errors, list):
        return ()
    return tuple(
        str(error.get("errorId") or error.get("code") or "").strip()
        for error in errors
        if isinstance(error, dict) and (error.get("errorId") or error.get("code"))
    )


def _error_ids(response) -> tuple[str, ...]:
    if response is None:
        return ()
    try:
        payload = response.json()
    except (AttributeError, TypeError, ValueError):
        return ()
    errors = payload.get("errors") if isinstance(payload, dict) else None
    if not isinstance(errors, list):
        return ()
    return tuple(
        str(error.get("errorId") or error.get("code") or "").strip()
        for error in errors
        if isinstance(error, dict) and (error.get("errorId") or error.get("code"))
    )


def _request_id(response) -> str:
    headers = getattr(response, "headers", None)
    if headers is None:
        return ""
    for name in ("X-EBAY-C-REQUEST-ID", "X-EBAY-CORRELATION-ID", "X-EBAY-REQUEST-ID"):
        value = str(headers.get(name) or "").strip()
        if value:
            return value
    return ""
