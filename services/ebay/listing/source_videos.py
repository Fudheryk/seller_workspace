from urllib.parse import urlsplit

VIDEO_SUFFIXES = (".mp4", ".m3u8")
IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png", ".gif", ".webp")
AMAZON_MEDIA_HOST_MARKERS = ("media-amazon", "ssl-images-amazon")
_REVIEW_VIDEO_MARKERS = ("/review_video/", "/review/", "/reviews/")
_STOREFRONT_HOSTS = frozenset(
    {
        "vevor.fr",
        "vevor.de",
        "vevor.co.uk",
        "vevor.com",
        "amazon.fr",
        "amazon.de",
        "amazon.co.uk",
        "amazon.com",
        "amazon.es",
        "amazon.it",
    }
)


def is_usable_source_video_url(value: str) -> bool:
    """Accept HTTPS MP4/HLS, plus Amazon CDN videos served without an extension."""

    parsed = urlsplit(value.strip())
    path = parsed.path.casefold()
    host = parsed.netloc.casefold()
    if parsed.scheme != "https" or not host:
        return False
    if _is_non_product_video(parsed):
        return False
    if path.endswith(VIDEO_SUFFIXES):
        return True
    if not any(marker in host for marker in AMAZON_MEDIA_HOST_MARKERS):
        return False
    return not path.endswith(IMAGE_SUFFIXES)


def is_uploadable_source_video_url(value: str) -> bool:
    """eBay Media accepts a binary MP4, not an HLS playlist."""

    parsed = urlsplit(value.strip())
    return parsed.scheme == "https" and bool(parsed.netloc) and parsed.path.casefold().endswith(".mp4")


def is_listing_description_video_url(value: str) -> bool:
    """Keep description players for product MP4s, not storefront or review clips."""

    if not is_uploadable_source_video_url(value):
        return False
    return not _is_non_product_video(urlsplit(value.strip()))


def _is_non_product_video(parsed) -> bool:
    path = parsed.path.casefold()
    host = (parsed.hostname or "").casefold()
    if host.startswith("www."):
        host = host[4:]
    if any(marker in path for marker in _REVIEW_VIDEO_MARKERS):
        return True
    return host in _STOREFRONT_HOSTS
