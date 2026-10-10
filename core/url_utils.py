import re
from urllib.parse import urlparse

COMPOSITE_TLDS = {
    "co.uk",
    "com.au",
    "co.jp",
    "co.nz",
    "com.br",
    "co.za",
}

INTERNAL_PRODUCT_URL_PREFIX = "https://w3line.pro:2590/"
LEGACY_INTERNAL_PRODUCT_URL_PREFIXES = (
    "http://michevre.chickenkiller.com:2590/",
    "https://michevre.chickenkiller.com:2590/",
    "http://michevre.chickenkiller.com/",
    "https://michevre.chickenkiller.com/",
)


def canonicalize_internal_product_url(url):
    value = str(url or "")
    for prefix in LEGACY_INTERNAL_PRODUCT_URL_PREFIXES:
        if value.startswith(prefix):
            return INTERNAL_PRODUCT_URL_PREFIX + value[len(prefix) :]
    return value


def extract_hostname(url):
    if "://" not in url:
        url = "//" + url
    parsed = urlparse(url)
    return parsed.hostname


def split_domain(hostname):
    if not hostname:
        return None, None, None

    parts = hostname.lower().split(".")
    if len(parts) < 2:
        return None, None, None

    possible_tld = ".".join(parts[-2:])
    if possible_tld in COMPOSITE_TLDS:
        tld = possible_tld
        if len(parts) < 3:
            return None, None, None
        root_domain = parts[-3]
        subdomain_parts = parts[:-3]
    else:
        tld = parts[-1]
        root_domain = parts[-2]
        subdomain_parts = parts[:-2]

    subdomain = ".".join(subdomain_parts) if subdomain_parts else None
    return subdomain, root_domain, tld


def get_content_after_domain(url):
    parts = url.split("/")
    return parts[3] if len(parts) >= 4 else None


def clean_url(url):
    try:
        parsed = urlparse(url.strip())
        hostname = (parsed.hostname or "").lower()
        path = parsed.path or ""

        if "amazon." in hostname:
            asin_match = re.search(r"/dp/([A-Z0-9]{10})(?:[/?]|$)", path, flags=re.IGNORECASE)
            if asin_match:
                asin = asin_match.group(1).upper()
                domain_suffix = hostname.split("amazon.", 1)[1]
                return f"https://www.amazon.{domain_suffix}/dp/{asin}"
    except Exception:
        pass

    url = re.sub(r"\?.*$", "", url)
    url = re.sub(r"[\r\n\t\s]+", "", url)
    url = re.sub(r"[^\w\-./:~]", "", url)
    return canonicalize_internal_product_url(url)
