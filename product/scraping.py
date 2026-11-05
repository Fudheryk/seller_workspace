import random
import threading
import time
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

from projects.seller_workspace.core.logging import DEBUG_LOG_FOLDER, LogLevel, console
from projects.seller_workspace.providers import aliexpress as AE
from projects.seller_workspace.providers import amazon as AM
from projects.seller_workspace.providers import aosom as AO
from projects.seller_workspace.providers import tbtrade as TB
from projects.seller_workspace.providers import vevor as VV
from projects.seller_workspace.providers.result import ProductScrapeResult

MAX_UNAVAIL_DAYS = 31
# Connect and read limits. Without them one supplier socket can hold the dispatcher.
SCRAPE_HTTP_TIMEOUT = (5, 20)

http_session = requests.Session()
_fetch_diagnostics = threading.local()

PROVIDERS = {
    "vevor": VV.scrape_vevor,
    "w3line.pro": AE.scrape_aliexpress,
    "chickenkiller": AE.scrape_aliexpress,
    "aosom": AO.scrape_aosom,
    "tbtrade": TB.scrape_tbtrade,
    "amazon": AM.scrape_amazon,
}

AE_PROVIDER_KEYS = {"w3line.pro", "chickenkiller"}

AE_SKIP_UPDATE_TITLES = {
    AE.LABEL_AUTH_FAILED,
    AE.LABEL_API_FAILED,
}

AMAZON_TECHNICAL_TITLES = {
    "AMAZON_CAPTCHA",
    "AMAZON_HTTP_ERROR",
    "AMAZON_UK_CONTEXT_REQUIRED",
    "AMAZON_TITLE_NOT_FOUND",
    "N/A",
}
VEVOR_TECHNICAL_TITLES = {VV.UNCONFIRMED_TITLE}
FEED_TECHNICAL_TITLES = {
    "AOSOM_FEED_FALLBACK",
    "AOSOM_FEED_PRODUCT_NOT_FOUND",
    "TBTRADE_FEED_FALLBACK",
    "TBTRADE_FEED_PRODUCT_NOT_FOUND",
}


def is_vevor_url(url):
    return "vevor." in urlparse(url).netloc.lower()


def is_vevor_waf_challenge(response):
    if response is None:
        return False
    text = str(response.text or "")
    lowered = text.casefold()
    if int(getattr(response, "status_code", 0) or 0) == 202:
        return "awswaf" in lowered or "gokuprops" in lowered
    strong_markers = (
        "<title>human verification</title>",
        'id="captcha-container"',
        "captcha.awswaf.com",
        "captchascript.rendercaptcha",
        "window.gokuprops",
        "awswafcookiedomainlist",
    )
    return sum(marker in lowered for marker in strong_markers) >= 2


def get_vevor_seo_headers():
    return {
        "User-Agent": "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-GB,en;q=0.9",
        "Connection": "keep-alive",
        "Upgrade-Insecure-Requests": "1",
    }


def generate_user_agent():
    ios_versions = ["13.0", "14.0", "15.0", "16.0", "17.0", "18.0", "19.0", "20.0", "21.0", "22.0"]
    safari_versions = ["13.1", "14.0", "14.1", "15.0", "15.1", "15.2", "15.3", "15.4", "15.5", "15.6"]
    ios_version = random.choice(ios_versions)
    safari_version = random.choice(safari_versions)
    user_agents = [
        f"Mozilla/5.0 (iPhone; CPU iPhone OS {ios_version} like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/{safari_version} Mobile/15E148 Safari/604.1"
    ]
    return random.choice(user_agents)


def fetch_response(url, online, unavailableDays):
    _fetch_diagnostics.failure = None
    console(LogLevel.INFO, f"Fetching response for URL: {url}", False)
    max_attempts = 1 if online == 0 and unavailableDays > MAX_UNAVAIL_DAYS else 10
    for attempt in range(max_attempts):
        # VEVOR's mobile page can be geo-adapted to another storefront and
        # expose contradictory JSON-LD statuses (including Discontinued for a
        # product that is InStock on its canonical marketplace).  The SEO
        # representation is stable, contains the canonical product offer and
        # is already our supported WAF fallback.
        headers = get_vevor_seo_headers() if is_vevor_url(url) else {
            "User-Agent": generate_user_agent(),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,image/apng,*/*;q=0.8",
            "Connection": "keep-alive",
            "Upgrade-Insecure-Requests": "1",
        }
        try:
            console(LogLevel.INFO, f"URL: {url} attempts remaining: {max_attempts - attempt}", False)
            response = http_session.get(url, headers=headers, timeout=SCRAPE_HTTP_TIMEOUT)
            response.raise_for_status()
            if is_vevor_url(url) and is_vevor_waf_challenge(response):
                console(LogLevel.WARN, "VEVOR AWS WAF challenge detected, retrying SEO HTML fetch", False)
                response = http_session.get(url, headers=get_vevor_seo_headers(), timeout=SCRAPE_HTTP_TIMEOUT)
                response.raise_for_status()
                if is_vevor_waf_challenge(response):
                    raise requests.RequestException("VEVOR AWS WAF challenge")
            console(LogLevel.INFO, f"Successfully fetched URL: {url}", False)
            return response
        except requests.RequestException as e:
            status = getattr(getattr(e, "response", None), "status_code", None)
            captcha = is_vevor_url(url) and "WAF challenge" in str(e)
            _fetch_diagnostics.failure = {
                "http_status": status,
                "message": str(e),
                "captcha": captcha,
            }
            log_attempt = attempt > 3
            console(
                LogLevel.INFO,
                f"Attempt {attempt + 1}/{max_attempts} - Failed to retrieve {url}: {str(e)}",
                log_attempt,
            )
            if attempt == max_attempts - 1:
                console(LogLevel.INFO, f"Failed to retrieve {url} after {max_attempts} attempts.")
        except Exception as e:
            console(LogLevel.ERROR, f"Unexpected error: {e}")
    return None


def save_status_not_found(html_content):
    try:
        file = f"{DEBUG_LOG_FOLDER}STATUS_NOT_FOUND_{time.strftime('%Y%m%d_%H%M%S')}.html"
        with open(file, "w", encoding="utf-8") as f:
            f.write(html_content)
        console(LogLevel.INFO, f"File saved: {file}")
    except Exception as e:
        console(LogLevel.INFO, f"An error occured: {e}")


def detect_provider(url):
    domain = urlparse(url).netloc.lower()
    return next((key for key in PROVIDERS if key in domain), None)


def resolve_product_response(url, online, unavailableDays):
    if AE.isProductAEGeneratedUrl(url):
        return True

    if AO.isProductAosom(url):
        return AO.getAosomProductPresence(url)

    if TB.isProductTbtrade(url):
        return TB.getTbtradeProductPresence(url)

    if AM.isProductAmazon(url):
        try:
            return AM.fetch_with_retry(url)
        except Exception:
            return fetch_response(url, online, unavailableDays)

    return fetch_response(url, online, unavailableDays)


def format_scrape_result(provider, scrape_result):
    if provider in AE_PROVIDER_KEYS and scrape_result.title in AE_SKIP_UPDATE_TITLES:
        console(
            LogLevel.WARN,
            f"Skipping AliExpress DB update after technical failure: {scrape_result.title}",
            True,
        )
        return {
            "price": scrape_result.price,
            "quantity": scrape_result.quantity,
            "title": scrape_result.title,
            "online": scrape_result.online,
            "error": scrape_result.title,
            "skip_update": True,
        }

    if provider == "amazon" and scrape_result.title == "AMAZON_CAPTCHA":
        return {"price": 0, "quantity": 0, "title": scrape_result.title, "online": 1}

    if provider == "amazon" and scrape_result.title == "AMAZON_HTTP_ERROR":
        return {
            "price": 0,
            "quantity": 0,
            "title": scrape_result.title,
            "online": 0,
            "error": scrape_result.title,
        }

    if provider == "vevor" and scrape_result.title in VEVOR_TECHNICAL_TITLES:
        return {
            "price": scrape_result.price,
            "quantity": scrape_result.quantity,
            "title": scrape_result.title,
            "online": scrape_result.online,
            "error": scrape_result.title,
            "skip_update": True,
        }

    if provider in {"aosom", "tbtrade"} and scrape_result.title in FEED_TECHNICAL_TITLES:
        return {
            "price": 0,
            "quantity": 0,
            "title": scrape_result.title,
            "online": 1,
            "error": scrape_result.title,
            "skip_update": True,
        }

    return scrape_result.as_dict()


def _amazon_diagnostics(response, scrape_result, started_at):
    html = getattr(response, "text", "") or ""
    low = html.lower()
    soup = BeautifulSoup(html, "html.parser")
    availability_node = soup.select_one("#availability")
    availability_text = availability_node.get_text(" ", strip=True) if availability_node else ""
    has_add_to_cart = soup.select_one("#add-to-cart-button") is not None
    metadata_in = any(
        signal in low
        for signal in (
            "schema.org/instock",
            '"availability":{"status":"in_stock"',
            '"canaddtocart":true',
            '"canaddtostandardcart":true',
        )
    )
    metadata_out = any(
        signal in low
        for signal in (
            "schema.org/outofstock",
            '"availability":{"status":"out_of_stock"',
            '"canaddtocart":false',
            '"canaddtostandardcart":false',
        )
    )
    captcha = AM._is_captcha_page(html)
    uk_context = AM.is_uk_delivery_context(html)
    seen_as_uk = AM._is_seen_as_uk(html)
    availability_low = availability_text.lower()
    signal_flags = 0
    signal_flags |= 1 if has_add_to_cart else 0
    signal_flags |= 2 if "in stock" in availability_low else 0
    signal_flags |= 4 if any(x in availability_low for x in ("out of stock", "currently unavailable")) else 0
    signal_flags |= 8 if metadata_in else 0
    signal_flags |= 16 if metadata_out else 0
    signal_flags |= 32 if captcha else 0
    signal_flags |= 64 if uk_context else 0
    signal_flags |= 128 if seen_as_uk else 0

    title = scrape_result.title
    if title in AMAZON_TECHNICAL_TITLES:
        result_code = title
    elif scrape_result.quantity > 0:
        result_code = "IN_STOCK"
    else:
        result_code = "OUT_OF_STOCK"
    return {
        "observed_at": int(started_at),
        "duration_ms": int((time.time() - started_at) * 1000),
        "price": scrape_result.price,
        "quantity": scrape_result.quantity,
        "online": scrape_result.online,
        "title": title,
        "result_code": result_code,
        "http_status": getattr(response, "status_code", None),
        "response_bytes": len(html.encode("utf-8", errors="ignore")),
        "captcha": captcha,
        "uk_context": uk_context,
        "seen_as_uk": seen_as_uk,
        "has_add_to_cart": has_add_to_cart,
        "availability_text": availability_text,
        "signal_flags": signal_flags,
        # Kept only in memory until the final two-attempt decision. The worker
        # archives it exclusively for AMAZON_UNCONFIRMED outcomes.
        "_source_html": html,
    }


def _generic_diagnostics(response, scrape_result, started_at):
    title = scrape_result.title
    if title in VEVOR_TECHNICAL_TITLES:
        result_code = title
    elif scrape_result.online == 0:
        result_code = title if title and title != "N/A" else "OFFLINE_OR_ERROR"
    elif scrape_result.quantity > 0:
        result_code = "IN_STOCK"
    else:
        result_code = "OUT_OF_STOCK"
    text = getattr(response, "text", "") or ""
    return {
        "observed_at": int(started_at),
        "duration_ms": int((time.time() - started_at) * 1000),
        "price": scrape_result.price,
        "quantity": scrape_result.quantity,
        "online": scrape_result.online,
        "title": title,
        "result_code": result_code,
        "http_status": getattr(response, "status_code", None),
        "response_bytes": len(text.encode("utf-8", errors="ignore")),
    }


def _scrape_product_once(url, online, unavailableDays, reset_amazon_session=False):
    provider = detect_provider(url)
    if provider == "amazon" and reset_amazon_session:
        try:
            AM.get_http_session(url=url, reset=True)
        except Exception:
            pass
    started_at = time.time()
    response = resolve_product_response(url, online, unavailableDays)

    if response is None:
        console(LogLevel.INFO, f"Error: Failed to fetch response from URL: {url}", True)
        result = {"price": 0, "quantity": 0, "title": "N/A", "online": 0, "error": "Failed to fetch response"}
        failure = getattr(_fetch_diagnostics, "failure", None) or {}
        status = failure.get("http_status")
        captcha = bool(failure.get("captcha"))
        observation = {
            "observed_at": int(started_at),
            "duration_ms": int((time.time() - started_at) * 1000),
            "price": 0,
            "quantity": 0,
            "online": 0,
            "title": "N/A",
            "result_code": "VEVOR_CAPTCHA" if captcha else (f"HTTP_{status}" if status else "FETCH_FAILED"),
            "http_status": status,
            "error": failure.get("message") or "Failed to fetch response",
            "captcha": captcha,
        }
        return provider, result, observation

    if provider:
        console(LogLevel.INFO, f"Provider found: {provider}", True)
        try:
            scrape_result = ProductScrapeResult.from_tuple(PROVIDERS[provider](response, url, unavailableDays))
            console(
                LogLevel.INFO,
                (
                    f"Retrieved price: {scrape_result.price}, "
                    f"quantity: {scrape_result.quantity}, "
                    f"online: {scrape_result.online}"
                ),
                True,
            )
            result = format_scrape_result(provider, scrape_result)
            diagnostics = (
                _amazon_diagnostics(response, scrape_result, started_at)
                if provider == "amazon"
                else _generic_diagnostics(response, scrape_result, started_at)
            )
            return provider, result, diagnostics
        except Exception as e:
            console(LogLevel.ERROR, f"Error getting price and quantity: {e}")
            result = {
                "price": 0,
                "quantity": 0,
                "title": "N/A",
                "online": 0,
                "error": "Error getting product information",
            }
            observation = {
                "observed_at": int(started_at),
                "duration_ms": int((time.time() - started_at) * 1000),
                "price": 0,
                "quantity": 0,
                "online": 0,
                "title": "N/A",
                "result_code": "PARSE_ERROR",
                "http_status": getattr(response, "status_code", None),
            }
            if provider == "amazon":
                observation["_source_html"] = getattr(response, "text", "") or ""
            return provider, result, observation

    console(LogLevel.INFO, f"No provider found for URL: {url}", True)
    result = {"price": 0, "quantity": 0, "title": "N/A", "online": 0, "error": "Provider not found"}
    observation = {
        "observed_at": int(started_at),
        "duration_ms": int((time.time() - started_at) * 1000),
        "price": 0,
        "quantity": 0,
        "online": 0,
        "title": "N/A",
        "result_code": "PROVIDER_NOT_FOUND",
    }
    return provider or "unknown", result, observation


def _amazon_is_technical(result):
    return result.get("title") in AMAZON_TECHNICAL_TITLES or bool(result.get("error"))


def _amazon_has_strong_stock_signal(result, observation):
    availability = str(observation.get("availability_text") or "").lower()
    return (
        not _amazon_is_technical(result)
        and result.get("quantity", 0) > 0
        and (bool(observation.get("has_add_to_cart")) or "in stock" in availability)
    )


def _resolve_amazon_observations(first_result, first_observation, second_result, second_observation):
    pairs = [(first_result, first_observation, 1), (second_result, second_observation, 2)]
    strong_in_stock = [pair for pair in pairs if _amazon_has_strong_stock_signal(pair[0], pair[1])]
    if strong_in_stock:
        result, _observation, attempt = strong_in_stock[-1]
        reason = "confirmed_in_stock" if attempt == 1 else "verification_in_stock"
        return result, attempt, "high", reason

    valid_in_stock = [pair for pair in pairs if not _amazon_is_technical(pair[0]) and pair[0]["quantity"] > 0]
    if len(valid_in_stock) == 2:
        result, _observation, attempt = valid_in_stock[-1]
        return result, attempt, "medium", "two_weak_in_stock_observations"

    valid_out = [pair for pair in pairs if not _amazon_is_technical(pair[0]) and pair[0]["quantity"] == 0]
    if len(valid_out) == 2:
        result, _observation, attempt = valid_out[-1]
        return result, attempt, "high", "two_valid_out_of_stock_observations"

    fallback = dict(first_result)
    fallback["skip_update"] = True
    fallback["error"] = "AMAZON_UNCONFIRMED"
    if valid_out and valid_in_stock:
        reason = "conflicting_stock_observations"
        confidence = "none"
    elif valid_out:
        reason = "single_out_of_stock_observation"
        confidence = "low"
    elif valid_in_stock:
        reason = "single_weak_in_stock_observation"
        confidence = "low"
    else:
        reason = "technical_responses_only"
        confidence = "none"
    return fallback, None, confidence, reason


def _attach_crawl_metadata(result, observations, provider, accepted_attempt, confidence, reason, enabled):
    if enabled:
        result["_crawl_observations"] = observations
        result["_crawl_confidence"] = confidence
        result["_crawl_decision_reason"] = reason
        result["_crawl_accepted_attempt"] = accepted_attempt
        result["_crawl_provider"] = provider
    return result


def scrape_product_info(url, online, unavailableDays, include_diagnostics=False):
    console(LogLevel.INFO, f"Scraping product info from URL: {url}", True)
    provider, first_result, first_observation = _scrape_product_once(url, online, unavailableDays)
    observations = [first_observation]

    if provider != "amazon":
        return _attach_crawl_metadata(
            first_result,
            observations,
            provider,
            1,
            "normal",
            "single_provider_observation",
            include_diagnostics,
        )

    if _amazon_has_strong_stock_signal(first_result, first_observation):
        return _attach_crawl_metadata(
            first_result,
            observations,
            provider,
            1,
            "high",
            "positive_stock_signal",
            include_diagnostics,
        )

    console(LogLevel.INFO, "Amazon result is negative or ambiguous; starting independent verification", True)
    _provider, second_result, second_observation = _scrape_product_once(
        url,
        online,
        unavailableDays,
        reset_amazon_session=True,
    )
    observations.append(second_observation)
    final_result, accepted_attempt, confidence, reason = _resolve_amazon_observations(
        first_result,
        first_observation,
        second_result,
        second_observation,
    )
    return _attach_crawl_metadata(
        final_result,
        observations,
        provider,
        accepted_attempt,
        confidence,
        reason,
        include_diagnostics,
    )
