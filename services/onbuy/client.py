from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable

import requests

from projects.seller_workspace.services.onbuy.config import OnBuyConfig


class OnBuyConfigurationError(RuntimeError):
    pass


class OnBuyApiError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        retryable: bool = False,
        uncertain: bool = False,
        request_id: str | None = None,
        response_payload: object = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable
        self.uncertain = uncertain
        self.request_id = request_id
        self.response_payload = response_payload


@dataclass(frozen=True)
class OnBuyResponse:
    data: dict
    status_code: int
    request_id: str | None
    duration_ms: int


class OnBuyClient:
    """Small v2 client. Calls occur only from explicit service actions."""

    def __init__(
        self,
        config: OnBuyConfig,
        *,
        session=None,
        audit: Callable[..., None] | None = None,
        sleeper: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.config = config
        self.session = session or requests.Session()
        self.audit = audit
        self.sleeper = sleeper
        self.clock = clock
        self._access_token: str | None = None
        self._token_expires_at = 0.0

    def search_products(self, *, field: str, query: str, limit: int = 20) -> OnBuyResponse:
        if field not in {"product_code", "mpn", "name", "opc"}:
            raise ValueError("unsupported OnBuy product search field")
        if not str(query).strip():
            raise ValueError("OnBuy product search query is required")
        return self._request(
            "GET",
            "/v2/products",
            operation="product_search",
            params={
                "country_code": self.config.marketplace_ref.market_code,
                "filter[field]": field,
                "filter[query]": str(query).strip(),
                "limit": max(1, min(int(limit), 100)),
            },
            payload_summary={"country_code": self.config.marketplace_ref.market_code},
        )

    def browse_listings(self, *, skus=(), limit: int = 50, offset: int = 0) -> OnBuyResponse:
        normalized = tuple(dict.fromkeys(str(value).strip() for value in skus if str(value).strip()))
        params: list[tuple[str, object]] = [
            ("country_code", self.config.marketplace_ref.market_code),
            ("limit", max(1, min(int(limit), 100))),
            ("offset", max(0, int(offset))),
        ]
        params.extend(("filter[sku]", sku) for sku in normalized)
        return self._request(
            "GET",
            "/v2/listings",
            operation="listing_browse",
            params=params,
            skus=normalized,
            payload_summary={"country_code": self.config.marketplace_ref.market_code},
        )

    def check_winning(self, skus) -> OnBuyResponse:
        normalized = tuple(dict.fromkeys(str(value).strip() for value in skus if str(value).strip()))
        if not normalized:
            raise ValueError("at least one seller SKU is required")
        if len(normalized) > 1000:
            raise ValueError("OnBuy recommends at most 1000 SKUs per check-winning request")
        return self._request(
            "GET",
            "/v2/listings/check-winning",
            operation="check_winning",
            json_payload={
                "site_id": self.config.marketplace_ref.legacy_site_id,
                "skus": list(normalized),
            },
            skus=normalized,
            payload_summary={"listing_count": len(normalized)},
        )

    def queues(self, queue_ids) -> OnBuyResponse:
        normalized = tuple(str(value).strip() for value in queue_ids if str(value).strip())
        if not normalized:
            raise ValueError("at least one OnBuy queue ID is required")
        return self._request(
            "GET",
            "/v2/queues",
            operation="queue_status",
            params={
                "site_id": self.config.marketplace_ref.legacy_site_id,
                "filter[queue_ids]": ",".join(normalized),
            },
            payload_summary={"result_count": len(normalized)},
        )

    def create_products(self, payload: dict, *, skus=()) -> OnBuyResponse:
        return self._write("POST", "/v2/products", "product_create", payload, skus=skus)

    def create_listings(self, payload: dict, *, skus=()) -> OnBuyResponse:
        return self._write("POST", "/v2/listings", "listing_create", payload, skus=skus)

    def update_listings_by_sku(self, payload: dict, *, skus=()) -> OnBuyResponse:
        return self._write("PUT", "/v2/listings/by-sku", "listing_update", payload, skus=skus)

    def _write(self, method: str, endpoint: str, operation: str, payload: dict, *, skus=()):
        if not self.config.can_write:
            raise PermissionError("OnBuy remote writes are disabled")
        return self._request(
            method,
            endpoint,
            operation=operation,
            json_payload=payload,
            skus=skus,
            payload_summary={"listing_count": len(tuple(skus))},
            write=True,
        )

    def _authenticate(self) -> None:
        if not self.config.can_read:
            raise OnBuyConfigurationError("Connexion OnBuy non configurée")
        if self._access_token and self.clock() < self._token_expires_at - 30:
            return
        started = self.clock()
        response = self.session.request(
            "POST",
            f"{self.config.api_url.rstrip('/')}/v2/auth/request-token",
            data={"consumer_key": self.config.consumer_key, "secret_key": self.config.secret_key},
            timeout=self.config.timeout_seconds,
        )
        duration = int((self.clock() - started) * 1000)
        body = self._json(response)
        request_id = self._request_id(response)
        if self.audit:
            self.audit(
                operation="authenticate",
                method="POST",
                endpoint="/v2/auth/request-token",
                duration_ms=duration,
                http_status=int(response.status_code),
                request_id=request_id,
                payload_summary={},
            )
        if not 200 <= int(response.status_code) < 300:
            raise OnBuyApiError(
                "OnBuy authentication failed",
                status_code=int(response.status_code),
                retryable=int(response.status_code) >= 500 or int(response.status_code) == 429,
                request_id=request_id,
                response_payload=body,
            )
        token = str(body.get("access_token") or "").strip()
        if not token:
            raise OnBuyApiError("OnBuy authentication returned no access token")
        self._access_token = token
        expires_at = body.get("expires_at")
        try:
            self._token_expires_at = float(expires_at)
        except (TypeError, ValueError):
            self._token_expires_at = self.clock() + 15 * 60

    def _request(
        self,
        method: str,
        endpoint: str,
        *,
        operation: str,
        params=None,
        json_payload: dict | None = None,
        skus=(),
        payload_summary: dict | None = None,
        write: bool = False,
    ) -> OnBuyResponse:
        self._authenticate()
        attempts = 1 if write else 3
        last_error = None
        for attempt in range(1, attempts + 1):
            started = self.clock()
            try:
                response = self.session.request(
                    method,
                    f"{self.config.api_url.rstrip('/')}{endpoint}",
                    headers={"Authorization": self._access_token},
                    params=params,
                    json=json_payload,
                    timeout=self.config.timeout_seconds,
                )
            except requests.RequestException as exc:
                duration = int((self.clock() - started) * 1000)
                last_error = OnBuyApiError(
                    "OnBuy network request failed",
                    retryable=not write,
                    uncertain=write,
                )
                self._audit(
                    operation, method, endpoint, duration, skus, payload_summary,
                    attempt=attempt, error_message=str(exc),
                )
                if not write and attempt < attempts:
                    self.sleeper(float(2 ** (attempt - 1)))
                    continue
                raise last_error from exc
            duration = int((self.clock() - started) * 1000)
            body = self._json(response)
            status = int(response.status_code)
            request_id = self._request_id(response)
            self._audit(
                operation, method, endpoint, duration, skus, payload_summary,
                attempt=attempt, http_status=status, request_id=request_id,
                error_message=self._error_message(body) if status >= 400 else None,
            )
            if 200 <= status < 300:
                if not isinstance(body, dict):
                    raise OnBuyApiError("OnBuy returned a non-object response", status_code=status)
                return OnBuyResponse(body, status, request_id, duration)
            retryable = status == 429 or status >= 500
            last_error = OnBuyApiError(
                f"OnBuy {operation} failed with HTTP {status}",
                status_code=status,
                retryable=retryable,
                uncertain=write and status >= 500,
                request_id=request_id,
                response_payload=body,
            )
            if retryable and not write and attempt < attempts:
                self.sleeper(float(2 ** (attempt - 1)))
                continue
            raise last_error
        raise last_error or OnBuyApiError("OnBuy request failed")

    def _audit(self, operation, method, endpoint, duration, skus, summary, **extra):
        if self.audit:
            self.audit(
                operation=operation,
                method=method,
                endpoint=endpoint,
                duration_ms=duration,
                skus=tuple(skus),
                payload_summary=summary or {},
                **extra,
            )

    @staticmethod
    def _json(response):
        try:
            return response.json()
        except (TypeError, ValueError):
            return {}

    @staticmethod
    def _request_id(response) -> str | None:
        headers = getattr(response, "headers", {}) or {}
        return headers.get("X-Request-ID") or headers.get("x-request-id")

    @staticmethod
    def _error_message(body) -> str | None:
        if not isinstance(body, dict):
            return None
        value = body.get("message") or body.get("error") or body.get("errors")
        return str(value)[:1200] if value else None
