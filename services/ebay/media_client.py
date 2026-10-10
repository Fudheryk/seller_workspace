from __future__ import annotations

import os
from dataclasses import dataclass
from urllib.parse import urlsplit

import requests

from projects.seller_workspace.services.ebay.client import EbayApiError, EbayConfigurationError

PRODUCTION_MEDIA_API_URL = "https://apim.ebay.com/commerce/media/v1_beta"
SANDBOX_MEDIA_API_URL = "https://apim.sandbox.ebay.com/commerce/media/v1_beta"


@dataclass(frozen=True)
class EbayMediaImage:
    image_id: str
    image_url: str
    expiration_date: str


@dataclass(frozen=True)
class EbayMediaVideo:
    video_id: str
    status: str
    expiration_date: str = ""


def load_ebay_media_api_url() -> str:
    environment = os.getenv("EBAY_ENVIRONMENT", "production").strip().lower()
    if environment not in {"production", "sandbox"}:
        raise EbayConfigurationError(f"Unsupported EBAY_ENVIRONMENT: {environment}")
    return SANDBOX_MEDIA_API_URL if environment == "sandbox" else PRODUCTION_MEDIA_API_URL


class EbayMediaClient:
    """Minimal Media API image client with one OAuth refresh retry."""

    def __init__(self, token_provider, *, base_url: str | None = None, session=None, timeout: float = 30.0):
        if timeout <= 0:
            raise EbayConfigurationError("eBay Media timeout must be greater than zero")
        self.token_provider = token_provider
        self.base_url = (base_url or load_ebay_media_api_url()).rstrip("/")
        self.session = session or requests.Session()
        self.timeout = timeout

    def create_image_from_url(self, image_url: str) -> EbayMediaImage:
        response = None
        for force_refresh in (False, True):
            token = self.token_provider(force_refresh)
            try:
                response = self.session.post(
                    f"{self.base_url}/image/create_image_from_url",
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Accept": "application/json",
                        "Content-Type": "application/json",
                    },
                    json={"imageUrl": image_url},
                    timeout=self.timeout,
                )
            except requests.RequestException as exc:
                raise EbayApiError("Unable to call eBay Media createImageFromUrl") from exc
            if response.status_code != 401 or force_refresh:
                break
        if response is None:
            raise EbayApiError("Unable to call eBay Media createImageFromUrl")
        if response.status_code != 201:
            raise EbayApiError(
                f"eBay Media createImageFromUrl failed with HTTP {response.status_code}: " f"{_error_message(response)}"
            )
        try:
            payload = response.json()
        except (TypeError, ValueError) as exc:
            raise EbayApiError("eBay Media createImageFromUrl returned invalid JSON") from exc
        if not isinstance(payload, dict):
            raise EbayApiError("eBay Media createImageFromUrl returned a non-object payload")
        location = str(response.headers.get("Location") or "").strip()
        image_id = urlsplit(location).path.rstrip("/").rsplit("/", 1)[-1] if location else ""
        returned_url = str(payload.get("imageUrl") or "").strip()
        expiration_date = str(payload.get("expirationDate") or "").strip()
        if not image_id or not _is_https(returned_url) or not expiration_date:
            raise EbayApiError("eBay Media createImageFromUrl response is incomplete")
        return EbayMediaImage(image_id, returned_url, expiration_date)

    def create_image_from_file(
        self,
        content: bytes,
        *,
        filename: str,
        mime_type: str,
    ) -> EbayMediaImage:
        """Upload already-cleaned bytes directly to EPS using multipart/form-data."""

        if not isinstance(content, bytes) or not content:
            raise EbayConfigurationError("eBay Media image content must be non-empty bytes")
        if not filename.strip() or mime_type not in {"image/jpeg", "image/png"}:
            raise EbayConfigurationError("eBay Media image filename or MIME type is invalid")
        response = None
        for force_refresh in (False, True):
            token = self.token_provider(force_refresh)
            try:
                response = self.session.post(
                    f"{self.base_url}/image/create_image_from_file",
                    headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                    files={"image": (filename, content, mime_type)},
                    timeout=self.timeout,
                )
            except requests.RequestException as exc:
                raise EbayApiError("Unable to call eBay Media createImageFromFile") from exc
            if response.status_code != 401 or force_refresh:
                break
        return _parse_created_image(response, "createImageFromFile")

    def create_video(self, *, title: str, size: int, classification: tuple[str, ...] = ("ITEM",)) -> EbayMediaVideo:
        """Create a video resource; the binary file is uploaded separately."""

        if size <= 0:
            raise EbayConfigurationError("eBay Media video size must be greater than zero")
        response = self._request(
            "post",
            "/video",
            json={
                "title": media_video_title(title),
                "size": size,
                "classification": list(classification),
            },
            extra_headers={"Content-Type": "application/json"},
        )
        if response.status_code != 201:
            raise EbayApiError(
                f"eBay Media createVideo failed with HTTP {response.status_code}: {_error_message(response)}"
            )
        video_id = _resource_id(response, "video")
        if not video_id:
            raise EbayApiError("eBay Media createVideo response is incomplete")
        payload = _optional_json(response) or {}
        return EbayMediaVideo(
            video_id,
            str(payload.get("status") or "PENDING_UPLOAD"),
            str(payload.get("expirationDate") or ""),
        )

    def upload_video(self, video_id: str, content: bytes) -> None:
        """Upload the MP4 bytes previously declared by createVideo."""

        if not video_id.strip():
            raise EbayConfigurationError("eBay Media video_id is required")
        if not isinstance(content, bytes) or not content:
            raise EbayConfigurationError("eBay Media video content must be non-empty bytes")
        response = self._request(
            "post",
            f"/video/{video_id}/upload",
            data=content,
            extra_headers={
                "Content-Type": "application/octet-stream",
                "Content-Length": str(len(content)),
            },
            timeout=max(self.timeout, 180.0),
        )
        if response.status_code not in {200, 204}:
            raise EbayApiError(
                f"eBay Media uploadVideo failed with HTTP {response.status_code}: {_error_message(response)}"
            )

    def get_video(self, video_id: str) -> EbayMediaVideo:
        if not video_id.strip():
            raise EbayConfigurationError("eBay Media video_id is required")
        response = self._request("get", f"/video/{video_id}")
        if response.status_code != 200:
            raise EbayApiError(
                f"eBay Media getVideo failed with HTTP {response.status_code}: {_error_message(response)}"
            )
        payload = _optional_json(response)
        if not isinstance(payload, dict):
            raise EbayApiError("eBay Media getVideo returned a non-object payload")
        returned_id = str(payload.get("videoId") or video_id).strip()
        status = str(payload.get("status") or "").strip()
        if not returned_id or not status:
            raise EbayApiError("eBay Media getVideo response is incomplete")
        return EbayMediaVideo(returned_id, status, str(payload.get("expirationDate") or ""))

    def create_video_from_file(self, content: bytes, *, title: str) -> EbayMediaVideo:
        """Create, upload, then return the current Media API video status."""

        created = self.create_video(title=title, size=len(content))
        self.upload_video(created.video_id, content)
        try:
            return self.get_video(created.video_id)
        except EbayApiError:
            return EbayMediaVideo(created.video_id, "PROCESSING", created.expiration_date)

    def _request(
        self,
        method: str,
        path: str,
        *,
        json=None,
        data=None,
        extra_headers=None,
        timeout: float | None = None,
    ):
        response = None
        verb = method.lower()
        for force_refresh in (False, True):
            token = self.token_provider(force_refresh)
            headers = {
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
            }
            if extra_headers:
                headers.update(extra_headers)
            try:
                response = getattr(self.session, verb)(
                    f"{self.base_url}{path}",
                    headers=headers,
                    json=json,
                    data=data,
                    timeout=timeout or self.timeout,
                )
            except requests.RequestException as exc:
                raise EbayApiError(f"Unable to call eBay Media {verb} {path}") from exc
            if response.status_code != 401 or force_refresh:
                break
        if response is None:
            raise EbayApiError(f"Unable to call eBay Media {verb} {path}")
        return response


def media_video_title(title: str) -> str:
    """Keep a text-only createVideo title within eBay's 50-character limit."""

    cleaned = "".join(char if char.isalnum() or char in " -_." else " " for char in str(title or ""))
    return " ".join(cleaned.split()).strip()[:50] or "Product video"


def _is_https(url: str) -> bool:
    parsed = urlsplit(url)
    return parsed.scheme == "https" and bool(parsed.netloc)


def _parse_created_image(response, operation: str) -> EbayMediaImage:
    if response is None:
        raise EbayApiError(f"Unable to call eBay Media {operation}")
    if response.status_code != 201:
        raise EbayApiError(
            f"eBay Media {operation} failed with HTTP {response.status_code}: {_error_message(response)}"
        )
    try:
        payload = response.json()
    except (TypeError, ValueError) as exc:
        raise EbayApiError(f"eBay Media {operation} returned invalid JSON") from exc
    if not isinstance(payload, dict):
        raise EbayApiError(f"eBay Media {operation} returned a non-object payload")
    location = str(response.headers.get("Location") or "").strip()
    image_id = urlsplit(location).path.rstrip("/").rsplit("/", 1)[-1] if location else ""
    returned_url = str(payload.get("imageUrl") or "").strip()
    expiration_date = str(payload.get("expirationDate") or "").strip()
    if not image_id or not _is_https(returned_url) or not expiration_date:
        raise EbayApiError(f"eBay Media {operation} response is incomplete")
    return EbayMediaImage(image_id, returned_url, expiration_date)


def _optional_json(response):
    try:
        payload = response.json()
    except (TypeError, ValueError, AttributeError):
        return None
    return payload if isinstance(payload, dict) else None


def _resource_id(response, kind: str) -> str:
    location = str(response.headers.get("Location") or "").strip()
    if location:
        path = urlsplit(location).path.rstrip("/")
        marker = f"/{kind}/"
        if marker in path:
            return path.rsplit("/", 1)[-1]
    payload = _optional_json(response) or {}
    for key in (f"{kind}Id", "videoId", "imageId"):
        value = str(payload.get(key) or "").strip()
        if value:
            return value
    return ""


def _error_message(response) -> str:
    try:
        payload = response.json()
    except (AttributeError, TypeError, ValueError):
        return "unknown error"
    if not isinstance(payload, dict):
        return "unknown error"
    errors = payload.get("errors")
    if isinstance(errors, list) and errors and isinstance(errors[0], dict):
        return str(errors[0].get("longMessage") or errors[0].get("message") or "unknown error")
    return "unknown error"
