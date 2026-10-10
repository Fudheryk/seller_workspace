import re
from urllib.parse import urlparse


def isProductAmazon(url: str) -> bool:
    try:
        return bool(re.search(r"https?://([a-z0-9-]+\.)*amazon\.[a-z.]+/", url, re.IGNORECASE))
    except Exception:
        return False


def _marketplace_suffix(url: str) -> str:
    hostname = (urlparse(url).hostname or "").lower()
    if "amazon." in hostname:
        return hostname.split("amazon.", 1)[1]
    return ""


def _expected_currency(url: str):
    suffix = _marketplace_suffix(url)
    if suffix == "co.uk":
        return "GBP", ("GBP", "£"), "en-GB,en;q=0.9"
    if suffix in {"fr", "de", "it", "es", "nl", "se", "pl"}:
        return "EUR", ("EUR", "€"), "en-GB,en;q=0.9"
    if suffix == "com":
        return "USD", ("USD", "$"), "en-US,en;q=0.9"
    return None, tuple(), "en-US,en;q=0.9"


def _is_seen_as_uk(html: str) -> bool:
    low = html.lower()
    uk_signals = [
        "deliver to united kingdom",
        "delivering to united kingdom",
        "deliver to uk",
        "change delivery country",
        "dispatches from amazon.co.uk",
        "sold by amazon.co.uk",
        "amazon.co.uk: low prices",
        "add to basket",
        "add to trolley",
    ]
    uk_score = sum(1 for signal in uk_signals if signal in low)
    non_uk_signals = [
        "this item cannot be delivered to your selected location",
        "this item does not ship to",
        "unavailable for your location",
        "not available in your country",
        "item not available in your region",
        "we don't deliver to your selected location",
    ]
    non_uk_score = sum(1 for signal in non_uk_signals if signal in low)

    if non_uk_score > 0 and uk_score < 2:
        return False
    if uk_score >= 2:
        return True
    return True


def _is_captcha_page(html: str) -> bool:
    low = html.lower()
    # Amazon soft-404 pages can embed the validateCaptcha route in shared
    # navigation code. Their explicit not-found content takes precedence.
    if _is_not_found_page(html):
        return False
    # Normal Amazon product pages can contain dormant CAPTCHA JavaScript,
    # CSS or asset names.  A bare "captcha" (and the generic navigation
    # label "continue shopping") is therefore not evidence that the page
    # itself is a challenge.  Only classify explicit challenge-page markers.
    challenge_signals = [
        "amazon captcha",
        "robot check",
        "automated access",
        "validatecaptcha",
        "opfcaptcha",
        "enter the characters you see below",
        "api-services-support@amazon.com",
    ]
    return any(signal in low for signal in challenge_signals)


def _is_not_found_page(html: str) -> bool:
    """Return True for Amazon's explicit missing/non-functioning page."""

    low = (html or "").lower()
    strong_signals = (
        "the web address you entered is not a functioning page on our site",
        "cs_404_link",
    )
    if any(signal in low for signal in strong_signals):
        return True
    return "looking for something?" in low and "amazon home page" in low
