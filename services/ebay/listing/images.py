from __future__ import annotations

import hashlib
import io
import re
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit, urlunsplit

import requests
from PIL import Image, ImageOps, UnidentifiedImageError

from projects.seller_workspace.services.ebay.listing.models import ListingContractError

MAX_LISTING_IMAGES = 24
MAX_IMAGE_BYTES = 12 * 1024 * 1024
MAX_IMAGE_DIMENSION_SUM = 15_000
DEFAULT_IMAGE_TIMEOUT_SECONDS = 30.0
ALLOWED_IMAGE_FORMATS = frozenset({"JPEG", "PNG", "GIF", "BMP", "TIFF", "WEBP", "AVIF", "HEIC"})
_AMAZON_IMAGE_HOST = re.compile(r"(?:^|\.)(?:media-amazon\.com|ssl-images-amazon\.com)$", re.IGNORECASE)
_AMAZON_VARIANT_FILENAME = re.compile(
    r"^(?P<identifier>.+?)\._[^/]*_\.(?P<extension>jpe?g|png|gif|webp|avif)$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class SourceImage:
    source_url: str
    download_url: str
    sha256: str
    mime_type: str
    width: int
    height: int
    byte_count: int
    content: bytes = field(repr=False)

    @property
    def upload_filename(self) -> str:
        extension = "png" if self.mime_type == "image/png" else "jpg"
        return f"{self.sha256}.{extension}"


@dataclass(frozen=True)
class PreparedImageSet:
    images: tuple[SourceImage, ...]
    omitted_duplicate_urls: tuple[str, ...]


def normalize_source_image_url(url: str) -> str:
    """Remove Amazon resize transforms while preserving the media identity."""

    if not isinstance(url, str):
        return url
    value = url.strip()
    parsed = urlsplit(value)
    if parsed.scheme != "https" or not parsed.hostname or not _AMAZON_IMAGE_HOST.search(parsed.hostname):
        return value
    filename = parsed.path.rsplit("/", 1)[-1]
    match = _AMAZON_VARIANT_FILENAME.fullmatch(filename)
    if match is None:
        return value
    original_filename = f"{match.group('identifier')}.{match.group('extension').lower()}"
    original_path = parsed.path[: -len(filename)] + original_filename
    return urlunsplit((parsed.scheme, parsed.netloc, original_path, "", ""))


def download_and_hash_image(
    url: str,
    http=None,
    *,
    source_url: str | None = None,
    timeout_seconds: float = DEFAULT_IMAGE_TIMEOUT_SECONDS,
) -> SourceImage:
    """Download and inspect one approved HTTPS image within defensive limits."""

    normalized_url = normalize_source_image_url(url)
    _require_https_url(normalized_url)
    if timeout_seconds <= 0:
        raise ListingContractError("image timeout must be greater than zero")
    session = http or requests.Session()
    try:
        response = session.get(
            normalized_url,
            stream=True,
            allow_redirects=True,
            timeout=timeout_seconds,
            headers={"Accept": "image/*"},
        )
        status_code = int(getattr(response, "status_code", 0) or 0)
        if not 200 <= status_code < 300:
            raise ListingContractError(f"image download returned HTTP {status_code}")
        final_url = str(getattr(response, "url", normalized_url) or normalized_url)
        _require_https_url(final_url)
        content_type_header = str(getattr(response, "headers", {}).get("Content-Type", ""))
        if content_type_header and not content_type_header.casefold().startswith("image/"):
            raise ListingContractError(f"image response has unsupported Content-Type: {content_type_header}")
        content_length = _optional_content_length(getattr(response, "headers", {}))
        if content_length is not None and content_length > MAX_IMAGE_BYTES:
            raise ListingContractError(f"image exceeds {MAX_IMAGE_BYTES} bytes")
        content = _read_limited_content(response)
    except ListingContractError:
        raise
    except requests.RequestException as exc:
        raise ListingContractError("unable to download approved image") from exc

    image_format, _, width, height = _inspect_image(content)
    if image_format not in ALLOWED_IMAGE_FORMATS:
        raise ListingContractError(f"unsupported image format: {image_format}")
    content, mime_type, width, height = _strip_image_metadata(content)
    if width + height > MAX_IMAGE_DIMENSION_SUM:
        raise ListingContractError(f"cleaned image width + height exceeds {MAX_IMAGE_DIMENSION_SUM} pixels")
    if len(content) > MAX_IMAGE_BYTES:
        raise ListingContractError(f"cleaned image exceeds {MAX_IMAGE_BYTES} bytes")
    return SourceImage(
        source_url=source_url or url,
        download_url=final_url,
        sha256=hashlib.sha256(content).hexdigest(),
        mime_type=mime_type,
        width=width,
        height=height,
        byte_count=len(content),
        content=content,
    )


def prepare_approved_images(
    urls: tuple[str, ...] | list[str],
    http=None,
    *,
    timeout_seconds: float = DEFAULT_IMAGE_TIMEOUT_SECONDS,
) -> PreparedImageSet:
    """Download approved images once, preserving first-image ordering."""

    if not urls:
        raise ListingContractError("at least one approved image is required")
    if len(urls) > MAX_LISTING_IMAGES:
        raise ListingContractError(f"a listing supports at most {MAX_LISTING_IMAGES} approved images")
    images = []
    omitted = []
    normalized_seen: set[str] = set()
    hashes_seen: set[str] = set()
    for source_url in urls:
        normalized_url = normalize_source_image_url(source_url)
        if normalized_url in normalized_seen:
            omitted.append(source_url)
            continue
        normalized_seen.add(normalized_url)
        image = download_and_hash_image(
            normalized_url,
            http,
            source_url=source_url,
            timeout_seconds=timeout_seconds,
        )
        if image.sha256 in hashes_seen:
            omitted.append(source_url)
            continue
        hashes_seen.add(image.sha256)
        images.append(image)
    if not images:
        raise ListingContractError("approved images contain no unique usable image")
    return PreparedImageSet(tuple(images), tuple(omitted))


def get_or_upload_ebay_image(
    account_id: int,
    source_image: SourceImage,
    client,
    repository,
    *,
    rights_confirmed: bool,
    now: int | None = None,
):
    """Reuse one seller/hash cache entry or upload through the Media API."""

    if not rights_confirmed:
        raise ListingContractError("image rights must be explicitly confirmed before eBay transfer")
    current_time = int(time.time()) if now is None else int(now)
    cached = repository.get_reusable(account_id, source_image.sha256, now=current_time)
    if cached is not None:
        return cached
    uploaded = client.create_image_from_file(
        source_image.content,
        filename=source_image.upload_filename,
        mime_type=source_image.mime_type,
    )
    return repository.save(account_id, source_image.sha256, source_image.source_url, uploaded)


def get_or_upload_ebay_images(
    account_id: int,
    prepared: PreparedImageSet,
    client,
    repository,
    *,
    rights_confirmed: bool,
    now: int | None = None,
) -> tuple:
    """Resolve eBay URLs sequentially without changing approved image order."""

    return tuple(
        get_or_upload_ebay_image(
            account_id,
            source_image,
            client,
            repository,
            rights_confirmed=rights_confirmed,
            now=now,
        )
        for source_image in prepared.images
    )


def _require_https_url(url: str) -> None:
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ListingContractError("image URL must be absolute HTTPS")


def _optional_content_length(headers) -> int | None:
    raw_value = headers.get("Content-Length") if hasattr(headers, "get") else None
    if raw_value is None:
        return None
    try:
        value = int(raw_value)
    except (TypeError, ValueError) as exc:
        raise ListingContractError("image Content-Length is invalid") from exc
    if value < 0:
        raise ListingContractError("image Content-Length is invalid")
    return value


def _read_limited_content(response) -> bytes:
    chunks = []
    total = 0
    for chunk in response.iter_content(chunk_size=64 * 1024):
        if not chunk:
            continue
        total += len(chunk)
        if total > MAX_IMAGE_BYTES:
            raise ListingContractError(f"image exceeds {MAX_IMAGE_BYTES} bytes")
        chunks.append(chunk)
    if not chunks:
        raise ListingContractError("image response is empty")
    return b"".join(chunks)


def _inspect_image(content: bytes) -> tuple[str, str, int, int]:
    try:
        with Image.open(io.BytesIO(content)) as image:
            image_format = str(image.format or "").upper()
            width, height = image.size
            image.verify()
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
        raise ListingContractError("downloaded content is not a valid image") from exc
    if width <= 0 or height <= 0:
        raise ListingContractError("image dimensions must be greater than zero")
    mime_type = Image.MIME.get(image_format)
    if not mime_type:
        raise ListingContractError(f"unsupported image format: {image_format or 'unknown'}")
    return image_format, mime_type, int(width), int(height)


def _strip_image_metadata(content: bytes) -> tuple[bytes, str, int, int]:
    """Decode, bound dimensions and re-encode without private metadata."""

    try:
        with Image.open(io.BytesIO(content)) as source:
            source_format = str(source.format or "").upper()
            source.load()
            cleaned = ImageOps.exif_transpose(source)
            target_size = _bounded_image_size(*cleaned.size)
            if target_size != cleaned.size:
                cleaned = cleaned.resize(target_size, Image.Resampling.LANCZOS)
            width, height = cleaned.size
            has_alpha = cleaned.mode in {"RGBA", "LA"} or "transparency" in source.info
            output = io.BytesIO()
            if has_alpha or source_format == "PNG":
                target_mode = "RGBA" if has_alpha else "RGB"
                cleaned.convert(target_mode).save(output, format="PNG", optimize=True)
                mime_type = "image/png"
            else:
                cleaned.convert("RGB").save(
                    output,
                    format="JPEG",
                    quality=95,
                    optimize=True,
                    progressive=True,
                )
                mime_type = "image/jpeg"
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
        raise ListingContractError("unable to remove image metadata") from exc
    return output.getvalue(), mime_type, int(width), int(height)


def _bounded_image_size(
    width: int,
    height: int,
    *,
    maximum_sum: int | None = None,
) -> tuple[int, int]:
    """Return a proportional downscale satisfying eBay's dimension-sum limit."""

    width = int(width)
    height = int(height)
    limit = MAX_IMAGE_DIMENSION_SUM if maximum_sum is None else int(maximum_sum)
    if width <= 0 or height <= 0 or limit < 2:
        raise ListingContractError("image dimensions and limit must be greater than zero")
    if width + height <= limit:
        return width, height
    scale = limit / float(width + height)
    target_width = max(1, int(width * scale))
    target_height = max(1, int(height * scale))
    while target_width + target_height > limit:
        if target_width >= target_height and target_width > 1:
            target_width -= 1
        elif target_height > 1:
            target_height -= 1
        else:
            break
    return target_width, target_height
