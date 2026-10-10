from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit, urlunsplit

import requests

from projects.seller_workspace.services.ebay.client import EbayApiError
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing.source_videos import is_uploadable_source_video_url

MAX_LISTING_VIDEOS = 1
MAX_VIDEO_BYTES = 150 * 1024 * 1024
DEFAULT_VIDEO_TIMEOUT_SECONDS = 120.0
MP4_FTYP = b"ftyp"


@dataclass(frozen=True)
class SourceVideo:
    source_url: str
    download_url: str
    sha256: str
    byte_count: int
    content: bytes = field(repr=False)


def download_and_hash_video(
    url: str,
    http=None,
    *,
    source_url: str | None = None,
    page_url: str | None = None,
    timeout_seconds: float = DEFAULT_VIDEO_TIMEOUT_SECONDS,
) -> SourceVideo:
    """Download one HTTPS MP4 within eBay Media size limits."""

    if not is_uploadable_source_video_url(url):
        raise ListingContractError("source video URL must be an absolute HTTPS MP4")
    if timeout_seconds <= 0:
        raise ListingContractError("video timeout must be greater than zero")
    session = http or requests.Session()
    try:
        response = session.get(
            url,
            stream=True,
            allow_redirects=True,
            timeout=timeout_seconds,
            headers=_video_download_headers(url, page_url=page_url),
        )
        status_code = int(getattr(response, "status_code", 0) or 0)
        if not 200 <= status_code < 300:
            raise ListingContractError(f"video download returned HTTP {status_code}")
        final_url = str(getattr(response, "url", url) or url)
        _require_https_url(final_url)
        content_type = str(getattr(response, "headers", {}).get("Content-Type", ""))
        if content_type and content_type.casefold().startswith("image/"):
            raise ListingContractError(f"video response has unsupported Content-Type: {content_type}")
        content_length = _optional_content_length(getattr(response, "headers", {}))
        if content_length is not None and content_length > MAX_VIDEO_BYTES:
            raise ListingContractError(f"video exceeds {MAX_VIDEO_BYTES} bytes")
        content = _read_limited_content(response)
    except ListingContractError:
        raise
    except requests.RequestException as exc:
        raise ListingContractError("unable to download source video") from exc
    if not _looks_like_mp4(content):
        raise ListingContractError("downloaded content is not a valid MP4")
    return SourceVideo(
        source_url=source_url or url,
        download_url=final_url,
        sha256=hashlib.sha256(content).hexdigest(),
        byte_count=len(content),
        content=content,
    )


def get_or_upload_source_videos(
    account_id: int,
    urls: tuple[str, ...] | list[str],
    client,
    repository,
    *,
    title: str,
    rights_confirmed: bool,
    now: int | None = None,
    http=None,
    page_url: str | None = None,
    warnings: list[str] | None = None,
) -> tuple[str, ...]:
    """Upload the first usable MP4 and reuse the seller/hash cache when possible.

    HLS playlists and download/upload failures are skipped so images can still
    publish. eBay listings accept a single videoId.
    """

    if not rights_confirmed:
        raise ListingContractError("video rights must be explicitly confirmed before eBay transfer")
    current_time = int(time.time()) if now is None else int(now)
    notes = warnings if warnings is not None else []
    video_ids: list[str] = []
    for url in urls:
        if len(video_ids) >= MAX_LISTING_VIDEOS:
            break
        if not is_uploadable_source_video_url(str(url or "")):
            continue
        try:
            source = download_and_hash_video(url, http, source_url=url, page_url=page_url)
            cached = repository.get_reusable(account_id, source.sha256, now=current_time)
            if cached is not None:
                video_ids.append(cached.video_id)
                continue
            uploaded = client.create_video_from_file(source.content, title=title)
            if uploaded.status in {"BLOCKED", "PROCESSING_FAILED"}:
                notes.append(f"eBay video status {uploaded.status}")
                continue
            saved = repository.save(account_id, source.sha256, source.source_url, uploaded, now=current_time)
            video_ids.append(saved.video_id)
        except (ListingContractError, EbayApiError) as exc:
            notes.append(str(exc))
            continue
    return tuple(video_ids)


def _video_download_headers(url: str, *, page_url: str | None = None) -> dict[str, str]:
    headers = {
        "Accept": "video/mp4,video/*,*/*",
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
        ),
    }
    parsed_page = urlsplit(str(page_url or "").strip())
    if parsed_page.scheme == "https" and parsed_page.netloc:
        headers["Referer"] = urlunsplit(
            (parsed_page.scheme, parsed_page.netloc, parsed_page.path, "", "")
        )
        headers["Origin"] = f"{parsed_page.scheme}://{parsed_page.netloc}"
        return headers
    host = (urlsplit(url).hostname or "").casefold()
    if (
        host == "vevor.com"
        or host.endswith(".vevor.com")
        or host == "vevorstatic.com"
        or host.endswith(".vevorstatic.com")
    ):
        headers["Referer"] = "https://www.vevor.de/"
        headers["Origin"] = "https://www.vevor.de"
    return headers


def _require_https_url(url: str) -> None:
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ListingContractError("video URL must be absolute HTTPS")


def _optional_content_length(headers) -> int | None:
    raw_value = headers.get("Content-Length") if hasattr(headers, "get") else None
    if raw_value is None:
        return None
    try:
        value = int(raw_value)
    except (TypeError, ValueError) as exc:
        raise ListingContractError("video Content-Length is invalid") from exc
    if value < 0:
        raise ListingContractError("video Content-Length is invalid")
    return value


def _read_limited_content(response) -> bytes:
    chunks = []
    total = 0
    for chunk in response.iter_content(chunk_size=64 * 1024):
        if not chunk:
            continue
        total += len(chunk)
        if total > MAX_VIDEO_BYTES:
            raise ListingContractError(f"video exceeds {MAX_VIDEO_BYTES} bytes")
        chunks.append(chunk)
    if not chunks:
        raise ListingContractError("video response is empty")
    return b"".join(chunks)


def _looks_like_mp4(content: bytes) -> bool:
    return len(content) >= 8 and content[4:8] == MP4_FTYP
