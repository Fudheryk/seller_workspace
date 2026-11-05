from unittest.mock import Mock, patch

import requests

import projects.seller_workspace.product.scraping as PS
from projects.seller_workspace.providers.result import ProductScrapeResult


def _response(text: str = "<html></html>", status: int = 200):
    response = Mock()
    response.status_code = status
    response.text = text
    response.content = text.encode("utf-8")
    response.raise_for_status.return_value = None
    return response


def test_vevor_helpers_and_user_agent(monkeypatch):
    assert PS.is_vevor_url("https://www.vevor.co.uk/product") is True
    assert PS.is_vevor_url("https://example.com/product") is False
    assert PS.is_vevor_waf_challenge(None) is False
    assert PS.is_vevor_waf_challenge(_response("awsWaf", status=200)) is False
    assert PS.is_vevor_waf_challenge(_response(
        '<title>Human Verification</title><div id="captcha-container"></div>'
        '<script src="https://x.captcha.awswaf.com/captcha.js"></script>',
        status=200,
    )) is True
    assert PS.is_vevor_waf_challenge(_response("awsWaf", status=202)) is True
    assert PS.is_vevor_waf_challenge(_response("gokuProps", status=202)) is True

    headers = PS.get_vevor_seo_headers()
    assert "Googlebot" in headers["User-Agent"]
    assert headers["Accept-Language"] == "en-GB,en;q=0.9"

    monkeypatch.setattr(PS.random, "choice", lambda values: values[0])
    user_agent = PS.generate_user_agent()
    assert "iPhone OS 13.0" in user_agent
    assert "Version/13.1" in user_agent


def test_detect_provider_matches_known_domains():
    assert PS.detect_provider("https://www.vevor.co.uk/product") == "vevor"
    assert PS.detect_provider("https://tbtrade.co.uk/product.html") == "tbtrade"
    assert PS.detect_provider("https://www.amazon.co.uk/dp/B01N5M0HTL") == "amazon"
    assert PS.detect_provider("https://example.com/product") is None


def test_resolve_product_response_special_cases(monkeypatch):
    ae_url = "https://w3line.pro:2590/productId/1/skuId/2/currency/GBP/shipTo/UK"
    assert PS.resolve_product_response(ae_url, 1, 0) is True

    monkeypatch.setattr(PS.AO, "isProductAosom", lambda url: True)
    monkeypatch.setattr(PS.AO, "getAosomProductPresence", lambda url: "aosom-present")
    assert PS.resolve_product_response("https://www.aosom.co.uk/item/name~SKU.html", 1, 0) == "aosom-present"

    monkeypatch.setattr(PS.AO, "isProductAosom", lambda url: False)
    monkeypatch.setattr(PS.TB, "isProductTbtrade", lambda url: True)
    monkeypatch.setattr(PS.TB, "getTbtradeProductPresence", lambda url: "tbtrade-present")
    assert PS.resolve_product_response("https://tbtrade.co.uk/product.html", 1, 0) == "tbtrade-present"


def test_format_scrape_result_handles_provider_special_cases(monkeypatch):
    monkeypatch.setattr(PS, "console", lambda *args, **kwargs: None)

    ae_result = ProductScrapeResult(0.0, 0, 0, PS.AE.LABEL_AUTH_FAILED)
    assert PS.format_scrape_result("chickenkiller", ae_result) == {
        "price": 0.0,
        "quantity": 0,
        "title": PS.AE.LABEL_AUTH_FAILED,
        "online": 0,
        "error": PS.AE.LABEL_AUTH_FAILED,
        "skip_update": True,
    }

    captcha = ProductScrapeResult(0.0, 0, 0, "AMAZON_CAPTCHA")
    assert PS.format_scrape_result("amazon", captcha) == {
        "price": 0,
        "quantity": 0,
        "title": "AMAZON_CAPTCHA",
        "online": 1,
    }

    http_error = ProductScrapeResult(0.0, 0, 0, "AMAZON_HTTP_ERROR")
    assert PS.format_scrape_result("amazon", http_error) == {
        "price": 0,
        "quantity": 0,
        "title": "AMAZON_HTTP_ERROR",
        "online": 0,
        "error": "AMAZON_HTTP_ERROR",
    }

    normal = ProductScrapeResult(9.99, 1, 1, "Product")
    assert PS.format_scrape_result("vevor", normal) == {
        "price": 9.99,
        "quantity": 1,
        "title": "Product",
        "online": 1,
    }

    unconfirmed = ProductScrapeResult(33.20, 0, 1, "VEVOR_UNCONFIRMED")
    assert PS.format_scrape_result("vevor", unconfirmed) == {
        "price": 33.20,
        "quantity": 0,
        "title": "VEVOR_UNCONFIRMED",
        "online": 1,
        "error": "VEVOR_UNCONFIRMED",
        "skip_update": True,
    }


def test_fetch_response_success_and_short_retry_path(monkeypatch):
    monkeypatch.setattr(PS, "console", lambda *args, **kwargs: None)
    response = _response("ok")
    get = Mock(return_value=response)
    monkeypatch.setattr(PS.http_session, "get", get)

    assert PS.fetch_response("https://example.com/product", online=0, unavailableDays=99) is response
    assert get.call_count == 1
    assert get.call_args.kwargs["timeout"] == PS.SCRAPE_HTTP_TIMEOUT


def test_fetch_response_retries_vevor_waf_with_seo_headers(monkeypatch):
    monkeypatch.setattr(PS, "console", lambda *args, **kwargs: None)
    waf_response = _response("awsWaf", status=202)
    final_response = _response("real product", status=200)
    get = Mock(side_effect=[waf_response, final_response])
    monkeypatch.setattr(PS.http_session, "get", get)

    assert PS.fetch_response("https://www.vevor.co.uk/product", online=1, unavailableDays=0) is final_response
    assert get.call_count == 2
    assert "Googlebot" in get.call_args_list[0].kwargs["headers"]["User-Agent"]
    assert "Googlebot" in get.call_args_list[1].kwargs["headers"]["User-Agent"]


def test_persistent_vevor_waf_is_reported_as_captcha_without_stock_update(monkeypatch):
    monkeypatch.setattr(PS, "console", lambda *args, **kwargs: None)
    challenge = _response(
        '<title>Human Verification</title><div id="captcha-container"></div>'
        '<script>window.gokuProps={}; CaptchaScript.renderCaptcha()</script>',
        status=200,
    )
    monkeypatch.setattr(PS.http_session, "get", Mock(return_value=challenge))

    result = PS.scrape_product_info(
        "https://www.vevor.co.uk/product", 1, 0, include_diagnostics=True,
    )

    assert result["error"] == "Failed to fetch response"
    assert result["_crawl_observations"][0]["result_code"] == "VEVOR_CAPTCHA"
    assert result["_crawl_observations"][0]["captcha"] is True


def test_fetch_response_uses_canonical_seo_page_for_vevor_immediately(monkeypatch):
    monkeypatch.setattr(PS, "console", lambda *args, **kwargs: None)
    response = _response("canonical product", status=200)
    get = Mock(return_value=response)
    monkeypatch.setattr(PS.http_session, "get", get)

    assert PS.fetch_response("https://www.vevor.com/product", online=1, unavailableDays=0) is response
    assert get.call_count == 1
    assert "Googlebot" in get.call_args.kwargs["headers"]["User-Agent"]


def test_vevor_canonical_page_wins_over_contradictory_mobile_stock_and_price(monkeypatch):
    """Regression for item 398387995076 / supplier product 54991."""

    monkeypatch.setattr(PS, "console", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        "projects.seller_workspace.providers.vevor.service.console",
        lambda *args, **kwargs: None,
    )
    mobile_discontinued = """
        <html><head><title>Heated Vest</title>
        <script type="application/ld+json">
        {"@type":"Product","name":"Heated Vest","offers":{
          "@type":"Offer","price":"108.90","priceCurrency":"EUR",
          "availability":"https://schema.org/Discontinued"}}
        </script></head></html>
    """
    canonical_in_stock = """
        <html><head><title>VEVOR Heated Vest</title>
        <script type="application/ld+json">
        {"@type":"Product","name":"VEVOR Heated Vest","offers":{
          "@type":"Offer","price":"54.90","priceCurrency":"USD",
          "availability":"http://schema.org/InStock"}}
        </script></head></html>
    """

    def vevor_response(_url, *, headers, timeout):
        assert timeout == PS.SCRAPE_HTTP_TIMEOUT
        html = canonical_in_stock if "Googlebot" in headers["User-Agent"] else mobile_discontinued
        return _response(html)

    get = Mock(side_effect=vevor_response)
    monkeypatch.setattr(PS.http_session, "get", get)

    result = PS.scrape_product_info(
        "https://www.vevor.com/vests-c_14211/heated-vest-p_010866176664",
        online=0,
        unavailableDays=1,
    )

    assert get.call_count == 1
    assert "Googlebot" in get.call_args.kwargs["headers"]["User-Agent"]
    assert result == {
        "price": 54.9,
        "quantity": 1,
        "title": "VEVOR Heated Vest",
        "online": 1,
    }


def test_fetch_response_returns_none_after_request_and_unexpected_errors(monkeypatch):
    monkeypatch.setattr(PS, "console", lambda *args, **kwargs: None)
    request_error = requests.RequestException("down")
    monkeypatch.setattr(PS.http_session, "get", Mock(side_effect=request_error))
    monkeypatch.setattr(PS, "MAX_UNAVAIL_DAYS", 0)

    assert PS.fetch_response("https://example.com/product", online=0, unavailableDays=1) is None

    monkeypatch.setattr(PS.http_session, "get", Mock(side_effect=RuntimeError("boom")))
    assert PS.fetch_response("https://example.com/product", online=0, unavailableDays=1) is None


def test_save_status_not_found_writes_debug_file(tmp_path, monkeypatch):
    monkeypatch.setattr(PS, "DEBUG_LOG_FOLDER", str(tmp_path) + "/")
    monkeypatch.setattr(PS, "console", lambda *args, **kwargs: None)
    monkeypatch.setattr(PS.time, "strftime", lambda *_: "20260102_030405")

    PS.save_status_not_found("<html>missing</html>")

    assert (tmp_path / "STATUS_NOT_FOUND_20260102_030405.html").read_text(encoding="utf-8") == ("<html>missing</html>")


def test_scrape_product_info_provider_paths(monkeypatch):
    monkeypatch.setattr(PS, "console", lambda *args, **kwargs: None)

    monkeypatch.setattr(PS.AO, "isProductAosom", lambda url: True)
    monkeypatch.setattr(PS.AO, "getAosomProductPresence", lambda url: None)
    assert PS.scrape_product_info("https://www.aosom.co.uk/item/name~SKU.html", 1, 0)["online"] == 0

    monkeypatch.setattr(PS.AO, "isProductAosom", lambda url: False)
    monkeypatch.setattr(PS.TB, "isProductTbtrade", lambda url: True)
    monkeypatch.setattr(PS.TB, "getTbtradeProductPresence", lambda url: 1)
    with patch.dict(PS.PROVIDERS, {"tbtrade": Mock(return_value=(5.0, 1, 1, "TB"))}):
        result = PS.scrape_product_info("https://tbtrade.co.uk/product.html", 1, 0)
    assert result == {"price": 5.0, "quantity": 1, "title": "TB", "online": 1}


def test_scrape_product_info_amazon_fallback_and_errors(monkeypatch):
    monkeypatch.setattr(PS, "console", lambda *args, **kwargs: None)
    monkeypatch.setattr(PS.AO, "isProductAosom", lambda url: False)
    monkeypatch.setattr(PS.TB, "isProductTbtrade", lambda url: False)
    monkeypatch.setattr(PS.AM, "isProductAmazon", lambda url: True)
    monkeypatch.setattr(PS.AM, "fetch_with_retry", Mock(side_effect=RuntimeError("network")))
    monkeypatch.setattr(PS, "fetch_response", Mock(return_value=_response("amazon")))

    with patch.dict(PS.PROVIDERS, {"amazon": Mock(return_value=(0.0, 0, 0, "AMAZON_HTTP_ERROR"))}):
        result = PS.scrape_product_info("https://www.amazon.co.uk/dp/B01N5M0HTL", 1, 0)
    assert result["price"] == 0
    assert result["quantity"] == 0
    assert result["title"] == "AMAZON_HTTP_ERROR"
    assert result["online"] == 0
    assert result["error"] == "AMAZON_UNCONFIRMED"
    assert result["skip_update"] is True

    with patch.dict(PS.PROVIDERS, {"amazon": Mock(side_effect=RuntimeError("parse"))}):
        result = PS.scrape_product_info("https://www.amazon.co.uk/dp/B01N5M0HTL", 1, 0)
    assert result["error"] == "AMAZON_UNCONFIRMED"
    assert result["skip_update"] is True


def test_scrape_product_info_returns_provider_not_found(monkeypatch):
    monkeypatch.setattr(PS, "console", lambda *args, **kwargs: None)
    monkeypatch.setattr(PS.AO, "isProductAosom", lambda url: False)
    monkeypatch.setattr(PS.TB, "isProductTbtrade", lambda url: False)
    monkeypatch.setattr(PS.AM, "isProductAmazon", lambda url: False)
    monkeypatch.setattr(PS, "fetch_response", Mock(return_value=_response("unknown")))

    result = PS.scrape_product_info("https://example.com/product", 1, 0)

    assert result == {
        "price": 0,
        "quantity": 0,
        "title": "N/A",
        "online": 0,
        "error": "Provider not found",
    }
