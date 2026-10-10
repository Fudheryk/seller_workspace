import os
import random
import re
import threading
import time

import requests

from projects.seller_workspace.providers.amazon import session as session_manager
from projects.seller_workspace.providers.amazon import timing
from projects.seller_workspace.providers.amazon.marketplace import _is_captcha_page, _is_not_found_page, _marketplace_suffix
from projects.seller_workspace.providers.amazon.parser import _expected_currency

AMAZON_HTML_TIMEOUT_S = 15
AMAZON_MIN_REQUEST_GAP_S = timing.AMAZON_MIN_REQUEST_GAP_S
AMAZON_CAPTCHA_BASE_BACKOFF_S = timing.AMAZON_CAPTCHA_BASE_BACKOFF_S
AMAZON_CAPTCHA_MAX_BACKOFF_S = timing.AMAZON_CAPTCHA_MAX_BACKOFF_S
AMAZON_STRICT_UK_CONTEXT = os.getenv("AMAZON_STRICT_UK_CONTEXT", "1") not in {"0", "false", "False"}
UK_POSTCODE = os.getenv("AMAZON_UK_POSTCODE", "EC1A1BB")

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 18_3) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.3 Safari/605.1.15",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:135.0) Gecko/20100101 Firefox/135.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14.7; rv:135.0) Gecko/20100101 Firefox/135.0",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36",
]

_REQUEST_GAP_LOCK = threading.Lock()
_LAST_REQUEST_TS = 0.0
_SESSION_LOCK = threading.Lock()
_CURL_CFFI_AVAILABLE = session_manager._CURL_CFFI_AVAILABLE
AMAZON_UK_PROXY_URL = session_manager.AMAZON_UK_PROXY_URL
AMAZON_UK_PROXY_HOST = session_manager.AMAZON_UK_PROXY_HOST
AMAZON_UK_PROXY_PORT = session_manager.AMAZON_UK_PROXY_PORT
AMAZON_UK_PROXY_USERNAME = session_manager.AMAZON_UK_PROXY_USERNAME
AMAZON_UK_PROXY_PASSWORD = session_manager.AMAZON_UK_PROXY_PASSWORD
AMAZON_UK_PROXY_SCHEME = session_manager.AMAZON_UK_PROXY_SCHEME
_HTTP_SESSION = None
_HTTP_SESSION_UK_PROXY = None


class SimpleResponse:
    """Minimal response object compatible avec le parseur."""

    def __init__(self, status_code: int, text: str, url: str = ""):
        self.status_code = status_code
        self.text = text
        self.url = url


def fetch_amazon_html_response(url: str):
    currency_code, _, accept_language = _expected_currency(url)
    ua = random.choice(USER_AGENTS)
    ch_headers = {}
    if "Chrome/" in ua and "Firefox" not in ua:
        chrome_major = re.search(r"Chrome/(\d+)", ua)
        v = chrome_major.group(1) if chrome_major else "134"
        platform = "Windows" if "Windows" in ua else ("macOS" if "Macintosh" in ua else "Linux")
        ch_headers = {
            "sec-ch-ua": f'"Chromium";v="{v}", "Google Chrome";v="{v}", "Not-A.Brand";v="99"',
            "sec-ch-ua-mobile": "?0",
            "sec-ch-ua-platform": f'"{platform}"',
        }

    suffix = _marketplace_suffix(url) or "co.uk"
    referers = [
        f"https://www.amazon.{suffix}/",
        f"https://www.amazon.{suffix}/s",
        "https://www.google.co.uk/",
        "https://www.google.com/",
    ]
    headers = {
        "User-Agent": ua,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": accept_language,
        "Accept-Encoding": "gzip, deflate, br",
        "Connection": "keep-alive",
        "Upgrade-Insecure-Requests": "1",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Sec-Fetch-User": "?1",
        "Cache-Control": "max-age=0",
        "Pragma": "no-cache",
        "DNT": "1",
        "Referer": random.choice(referers),
        **ch_headers,
    }
    cookies = {}
    if currency_code:
        cookies["i18n-prefs"] = currency_code
        if currency_code == "GBP":
            cookies["lc-acbuk"] = "en_GB"
            cookies["countryCode"] = "GB"
            cookies["currency"] = "GBP"
            cookies["delivery-preference"] = '{"zip":"EC1A1BB","countryCode":"GB"}'
    enforce_request_gap()
    session = get_http_session(url=url)
    return session.get(url, headers=headers, cookies=cookies, timeout=AMAZON_HTML_TIMEOUT_S)


def create_http_session():
    session_manager._CURL_CFFI_AVAILABLE = _CURL_CFFI_AVAILABLE
    return session_manager.create_http_session()


def resolved_uk_proxy_url() -> str:
    session_manager.AMAZON_UK_PROXY_URL = AMAZON_UK_PROXY_URL
    session_manager.AMAZON_UK_PROXY_HOST = AMAZON_UK_PROXY_HOST
    session_manager.AMAZON_UK_PROXY_PORT = AMAZON_UK_PROXY_PORT
    session_manager.AMAZON_UK_PROXY_USERNAME = AMAZON_UK_PROXY_USERNAME
    session_manager.AMAZON_UK_PROXY_PASSWORD = AMAZON_UK_PROXY_PASSWORD
    session_manager.AMAZON_UK_PROXY_SCHEME = AMAZON_UK_PROXY_SCHEME
    return session_manager.resolved_uk_proxy_url()


def create_http_session_uk_proxy() -> requests.Session:
    session = create_http_session()
    proxy_url = resolved_uk_proxy_url()
    if proxy_url:
        session.proxies = {"http": proxy_url, "https": proxy_url}
    return session


def get_http_session(url: str = "", reset: bool = False) -> requests.Session:
    global _HTTP_SESSION, _HTTP_SESSION_UK_PROXY
    use_uk_proxy = (_marketplace_suffix(url) == "co.uk") and bool(resolved_uk_proxy_url())
    with _SESSION_LOCK:
        if use_uk_proxy:
            if reset or _HTTP_SESSION_UK_PROXY is None:
                if _HTTP_SESSION_UK_PROXY is not None:
                    _HTTP_SESSION_UK_PROXY.close()
                _HTTP_SESSION_UK_PROXY = create_http_session_uk_proxy()
            return _HTTP_SESSION_UK_PROXY

        if reset or _HTTP_SESSION is None:
            if _HTTP_SESSION is not None:
                _HTTP_SESSION.close()
            _HTTP_SESSION = create_http_session()
        return _HTTP_SESSION


def enforce_request_gap():
    global _LAST_REQUEST_TS
    timing.AMAZON_MIN_REQUEST_GAP_S = AMAZON_MIN_REQUEST_GAP_S
    timing._REQUEST_GAP_LOCK = _REQUEST_GAP_LOCK
    timing._LAST_REQUEST_TS = _LAST_REQUEST_TS
    timing.enforce_request_gap()
    _LAST_REQUEST_TS = timing._LAST_REQUEST_TS


def captcha_backoff(attempt_index: int) -> float:
    timing.AMAZON_CAPTCHA_BASE_BACKOFF_S = AMAZON_CAPTCHA_BASE_BACKOFF_S
    timing.AMAZON_CAPTCHA_MAX_BACKOFF_S = AMAZON_CAPTCHA_MAX_BACKOFF_S
    return timing.captcha_backoff(attempt_index)


def warmup_amazon_home(url: str):
    suffix = _marketplace_suffix(url) or "co.uk"
    warmup_url = f"https://www.amazon.{suffix}/"
    currency_code, _, accept_language = _expected_currency(url)
    headers = {
        "User-Agent": random.choice(USER_AGENTS),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": accept_language,
        "Connection": "keep-alive",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
        "Referer": "https://www.google.com/",
    }
    cookies = {}
    if currency_code:
        cookies["i18n-prefs"] = currency_code
    enforce_request_gap()
    session = get_http_session(url=url)
    try:
        session.get(warmup_url, headers=headers, cookies=cookies, timeout=AMAZON_HTML_TIMEOUT_S)
    except Exception:
        return


def force_uk_delivery_context(url: str):
    if _marketplace_suffix(url) != "co.uk":
        return
    session = get_http_session(url=url)
    headers = {
        "User-Agent": random.choice(USER_AGENTS),
        "Accept": "application/json,text/plain,*/*",
        "Accept-Language": "en-GB,en;q=0.9",
        "Connection": "keep-alive",
        "Referer": "https://www.amazon.co.uk/",
        "Origin": "https://www.amazon.co.uk",
    }
    form_payload = {
        "locationType": "LOCATION_INPUT",
        "zipCode": UK_POSTCODE,
        "storeContext": "generic",
        "deviceType": "web",
        "pageType": "Gateway",
        "actionSource": "glow",
    }
    endpoints = [
        "https://www.amazon.co.uk/gp/delivery/ajax/address-change.html",
        "https://www.amazon.co.uk/gp/glow/get-address-selections.html",
    ]
    for endpoint in endpoints:
        enforce_request_gap()
        try:
            session.post(endpoint, headers=headers, data=form_payload, timeout=AMAZON_HTML_TIMEOUT_S)
        except Exception:
            continue


def is_uk_delivery_context(html: str) -> bool:
    low = (html or "").lower()
    non_uk_signals = [
        "this item cannot be dispatched to your selected delivery location",
        "this item cannot be delivered to your selected location",
        "deliver to thailand",
        "deliver to your location",
        "this item does not ship to",
        "unavailable for your location",
        "not available in your country",
    ]
    if any(s in low for s in non_uk_signals):
        return False
    uk_signals = [
        "deliver to united kingdom",
        "delivering to united kingdom",
        "deliver to uk",
        "dispatches from amazon.co.uk",
        "sold by amazon.co.uk",
        "change delivery country",
    ]
    return any(s in low for s in uk_signals)


def uk_context_error_response(url: str):
    marker_html = "<html><body>AMAZON_UK_CONTEXT_REQUIRED</body></html>"
    return SimpleResponse(status_code=200, text=marker_html, url=url)


def fetch_with_retry(url: str, max_retries: int = 3):
    for attempt in range(max_retries):
        if _marketplace_suffix(url) == "co.uk" and not resolved_uk_proxy_url():
            force_uk_delivery_context(url)
        response = fetch_amazon_html_response(url)
        html = getattr(response, "text", "") or ""
        if _is_not_found_page(html):
            return response
        if not _is_captcha_page(html):
            if _marketplace_suffix(url) == "co.uk" and AMAZON_STRICT_UK_CONTEXT:
                if is_uk_delivery_context(html):
                    return response
                if attempt < max_retries - 1:
                    get_http_session(url=url, reset=True)
                    warmup_amazon_home(url)
                    force_uk_delivery_context(url)
                    time.sleep(captcha_backoff(attempt))
                    continue
                return uk_context_error_response(url)
            return response
        if attempt < max_retries - 1:
            get_http_session(url=url, reset=True)
            warmup_amazon_home(url)
            force_uk_delivery_context(url)
            time.sleep(captcha_backoff(attempt))
    return response
