import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import requests

from projects.seller_workspace.services.ebay.client import EbayApiError, EbayConfigurationError

PRODUCTION_REST_API_URL = "https://api.ebay.com"
SANDBOX_REST_API_URL = "https://api.sandbox.ebay.com"
TRANSIENT_REST_STATUSES = frozenset({500, 502, 503, 504})
TRANSIENT_REST_ERROR_IDS = frozenset({"20500"})


@dataclass(frozen=True)
class EbayRestErrorDetail:
    error_id: str
    message: str


class EbayRestApiError(EbayApiError):
    def __init__(
        self,
        status_code: int,
        path: str,
        details: tuple[EbayRestErrorDetail, ...],
        *,
        headers=None,
    ):
        self.status_code = status_code
        self.path = path
        self.details = details
        from projects.seller_workspace.services.ebay.ebay_api_quota import rate_headers, retry_after_seconds

        self.retry_after_seconds = retry_after_seconds(headers)
        self.rate_headers = rate_headers(headers)
        summary = "; ".join(
            f"{detail.error_id}: {detail.message}" if detail.error_id else detail.message for detail in details
        )
        super().__init__(f"eBay REST GET {path} failed with HTTP {status_code}: {summary or 'unknown error'}")


def load_ebay_rest_api_url() -> str:
    environment = os.getenv("EBAY_ENVIRONMENT", "production").strip().lower()
    if environment not in {"production", "sandbox"}:
        raise EbayConfigurationError(f"Unsupported EBAY_ENVIRONMENT: {environment}")
    return SANDBOX_REST_API_URL if environment == "sandbox" else PRODUCTION_REST_API_URL


class EbayRestClient:
    """Small authenticated REST client; only GET is exposed during phase 1."""

    def __init__(
        self,
        token_provider: Callable[[bool], str],
        *,
        base_url: str | None = None,
        session=None,
        timeout: float = 30.0,
        retry_delay_seconds: float = 1.0,
        transient_retries: int = 2,
        sleeper: Callable[[float], None] = time.sleep,
    ):
        if timeout <= 0:
            raise EbayConfigurationError("eBay REST timeout must be greater than zero")
        if retry_delay_seconds < 0:
            raise EbayConfigurationError("eBay REST retry delay must not be negative")
        if transient_retries < 0:
            raise EbayConfigurationError("eBay REST transient retries must not be negative")
        self.token_provider = token_provider
        self.base_url = (base_url or load_ebay_rest_api_url()).rstrip("/")
        self.session = session or requests.Session()
        self.timeout = timeout
        self.retry_delay_seconds = retry_delay_seconds
        self.transient_retries = transient_retries
        self.sleeper = sleeper
        self.http_attempts: list[dict] = []

    def get_json(
        self,
        path: str,
        *,
        params: dict[str, object] | None = None,
        marketplace_id: str | None = None,
    ) -> dict:
        """Perform one read-only eBay REST request, with 401 refresh and transient retries."""

        if not path.startswith("/") or path.startswith("//"):
            raise EbayConfigurationError("eBay REST path must start with one '/' character")
        response = None
        force_refresh = False
        transient_attempts = 0
        while True:
            token = self.token_provider(force_refresh)
            headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
            if marketplace_id:
                headers["X-EBAY-C-MARKETPLACE-ID"] = marketplace_id
            repeat = force_refresh or transient_attempts > 0
            try:
                response = self.session.get(
                    f"{self.base_url}{path}",
                    headers=headers,
                    params=params,
                    timeout=self.timeout,
                )
            except requests.RequestException as exc:
                self.http_attempts.append({
                    "path": path,
                    "marketplaceId": marketplace_id or "",
                    "status": "exception",
                    "repeat": repeat,
                })
                if transient_attempts < self.transient_retries:
                    transient_attempts += 1
                    self.sleeper(self.retry_delay_seconds * transient_attempts)
                    continue
                raise EbayApiError(f"Unable to call eBay REST GET {path}") from exc
            self.http_attempts.append({
                "path": path,
                "marketplaceId": marketplace_id or "",
                "status": int(response.status_code),
                "repeat": repeat,
            })
            if response.status_code == 401 and not force_refresh:
                force_refresh = True
                continue
            if (
                _is_transient_rest_failure(response)
                and transient_attempts < self.transient_retries
            ):
                transient_attempts += 1
                self.sleeper(self.retry_delay_seconds * transient_attempts)
                continue
            break
        if response is None:
            raise EbayApiError(f"Unable to call eBay REST GET {path}")
        if not 200 <= response.status_code < 300:
            raise EbayRestApiError(
                response.status_code,
                path,
                _response_error_details(response),
                headers=getattr(response, "headers", None),
            )
        if response.status_code == 204 or not response.content:
            return {}
        try:
            payload = response.json()
        except (TypeError, ValueError) as exc:
            raise EbayApiError(f"eBay REST GET {path} returned invalid JSON") from exc
        if not isinstance(payload, dict):
            raise EbayApiError(f"eBay REST GET {path} returned a non-object JSON payload")
        return payload

    def get_bytes(
        self,
        path: str,
        *,
        params: dict[str, object] | None = None,
        accept: str = "application/octet-stream",
    ) -> bytes:
        """Perform one read-only binary download with token refresh and transient retries."""

        if not path.startswith("/") or path.startswith("//"):
            raise EbayConfigurationError("eBay REST path must start with one '/' character")
        response = None
        force_refresh = False
        transient_attempts = 0
        while True:
            headers = {
                "Authorization": f"Bearer {self.token_provider(force_refresh)}",
                "Accept": accept,
                "Accept-Encoding": "gzip",
            }
            repeat = force_refresh or transient_attempts > 0
            try:
                response = self.session.get(
                    f"{self.base_url}{path}", headers=headers, params=params, timeout=self.timeout
                )
            except requests.RequestException as exc:
                self.http_attempts.append({"path": path, "marketplaceId": "", "status": "exception", "repeat": repeat})
                if transient_attempts < self.transient_retries:
                    transient_attempts += 1
                    self.sleeper(self.retry_delay_seconds * transient_attempts)
                    continue
                raise EbayApiError(f"Unable to call eBay REST GET {path}") from exc
            self.http_attempts.append({
                "path": path, "marketplaceId": "", "status": int(response.status_code),
                "repeat": repeat,
            })
            if response.status_code == 401 and not force_refresh:
                force_refresh = True
                continue
            if _is_transient_rest_failure(response) and transient_attempts < self.transient_retries:
                transient_attempts += 1
                self.sleeper(self.retry_delay_seconds * transient_attempts)
                continue
            break
        if response is None:
            raise EbayApiError(f"Unable to call eBay REST GET {path}")
        if not 200 <= response.status_code < 300:
            raise EbayRestApiError(
                response.status_code, path, _response_error_details(response),
                headers=getattr(response, "headers", None),
            )
        return bytes(response.content or b"")

    def download(
        self,
        path: str,
        destination: str | Path,
        *,
        params: dict[str, object] | None = None,
        accept: str = "application/octet-stream",
        chunk_size: int = 1024 * 1024,
        read_timeout: float | None = None,
    ) -> int:
        """Stream a read-only response to disk and atomically publish it.

        A failed or interrupted transfer never replaces ``destination`` and
        never leaves a ``.part`` file behind.  This is intended for large
        eBay metadata downloads which must not be accumulated in RAM.
        """

        if not path.startswith("/") or path.startswith("//"):
            raise EbayConfigurationError("eBay REST path must start with one '/' character")
        if chunk_size <= 0:
            raise EbayConfigurationError("eBay REST download chunk size must be greater than zero")
        if read_timeout is not None and read_timeout <= 0:
            raise EbayConfigurationError("eBay REST download read timeout must be greater than zero")
        target = Path(destination)
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(f".{target.name}.part")
        partial.unlink(missing_ok=True)
        force_refresh = False
        transient_attempts = 0
        response = None
        try:
            while True:
                headers = {
                    "Authorization": f"Bearer {self.token_provider(force_refresh)}",
                    "Accept": accept,
                    "Accept-Encoding": "gzip",
                }
                repeat = force_refresh or transient_attempts > 0
                try:
                    response = self.session.get(
                        f"{self.base_url}{path}",
                        headers=headers,
                        params=params,
                        timeout=(self.timeout, read_timeout or self.timeout),
                        stream=True,
                    )
                except requests.RequestException as exc:
                    self.http_attempts.append({
                        "path": path, "marketplaceId": "", "status": "exception", "repeat": repeat,
                    })
                    if transient_attempts < self.transient_retries:
                        transient_attempts += 1
                        self.sleeper(self.retry_delay_seconds * transient_attempts)
                        continue
                    raise EbayApiError(f"Unable to call eBay REST GET {path}") from exc
                self.http_attempts.append({
                    "path": path, "marketplaceId": "", "status": int(response.status_code),
                    "repeat": repeat,
                })
                if response.status_code == 401 and not force_refresh:
                    response.close()
                    force_refresh = True
                    continue
                if _is_transient_rest_failure(response) and transient_attempts < self.transient_retries:
                    response.close()
                    transient_attempts += 1
                    self.sleeper(self.retry_delay_seconds * transient_attempts)
                    continue
                break
            if response is None:
                raise EbayApiError(f"Unable to call eBay REST GET {path}")
            if not 200 <= response.status_code < 300:
                raise EbayRestApiError(
                    response.status_code, path, _response_error_details(response),
                    headers=getattr(response, "headers", None),
                )
            written = 0
            with partial.open("wb") as handle:
                for chunk in response.iter_content(chunk_size=chunk_size):
                    if not chunk:
                        continue
                    handle.write(chunk)
                    written += len(chunk)
            if written <= 0:
                raise EbayApiError(f"eBay REST GET {path} returned an empty download")
            partial.replace(target)
            return written
        except Exception:
            partial.unlink(missing_ok=True)
            raise
        finally:
            if response is not None:
                response.close()

    def post_json(
        self,
        path: str,
        payload: dict,
        *,
        marketplace_id: str | None = None,
    ) -> dict:
        """Perform one authenticated create call; never retry an uncertain write."""

        if not path.startswith("/") or path.startswith("//"):
            raise EbayConfigurationError("eBay REST path must start with one '/' character")
        if not isinstance(payload, dict):
            raise EbayConfigurationError("eBay REST POST payload must be an object")
        response = None
        force_refresh = False
        while True:
            headers = {
                "Authorization": f"Bearer {self.token_provider(force_refresh)}",
                "Accept": "application/json",
                "Content-Type": "application/json",
            }
            if marketplace_id:
                headers["X-EBAY-C-MARKETPLACE-ID"] = marketplace_id
            try:
                response = self.session.post(
                    f"{self.base_url}{path}",
                    headers=headers,
                    json=payload,
                    timeout=self.timeout,
                )
            except requests.RequestException as exc:
                raise EbayApiError(
                    f"Unable to call eBay REST POST {path}; write outcome is unknown"
                ) from exc
            self.http_attempts.append({
                "path": path,
                "marketplaceId": marketplace_id or "",
                "status": int(response.status_code),
                "repeat": force_refresh,
                "method": "POST",
            })
            if response.status_code == 401 and not force_refresh:
                force_refresh = True
                continue
            break
        if response is None:
            raise EbayApiError(f"Unable to call eBay REST POST {path}")
        if not 200 <= response.status_code < 300:
            details = _response_error_details(response)
            summary = "; ".join(
                f"{detail.error_id}: {detail.message}" if detail.error_id else detail.message
                for detail in details
            )
            raise EbayApiError(
                f"eBay REST POST {path} failed with HTTP {response.status_code}: "
                f"{summary or 'unknown error'}"
            )
        if response.status_code == 204 or not response.content:
            return {}
        try:
            value = response.json()
        except (TypeError, ValueError) as exc:
            raise EbayApiError(f"eBay REST POST {path} returned invalid JSON") from exc
        if not isinstance(value, dict):
            raise EbayApiError(f"eBay REST POST {path} returned a non-object JSON payload")
        return value


def _response_error_details(response) -> tuple[EbayRestErrorDetail, ...]:
    try:
        payload = response.json()
    except (AttributeError, TypeError, ValueError):
        return ()
    if not isinstance(payload, dict):
        return ()
    raw_errors = payload.get("errors")
    if not isinstance(raw_errors, list):
        return ()
    details = []
    for raw_error in raw_errors:
        if not isinstance(raw_error, dict):
            continue
        error_id = str(raw_error.get("errorId") or raw_error.get("code") or "")
        message = str(raw_error.get("longMessage") or raw_error.get("message") or "eBay REST error")
        details.append(EbayRestErrorDetail(error_id=error_id, message=message))
    return tuple(details)


def _is_transient_rest_failure(response) -> bool:
    if response is None:
        return False
    if response.status_code in TRANSIENT_REST_STATUSES:
        return True
    return any(detail.error_id in TRANSIENT_REST_ERROR_IDS for detail in _response_error_details(response))
