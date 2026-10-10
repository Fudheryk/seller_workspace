import json

import pytest

from projects.seller_workspace.providers import aliexpress as AE


def _sku_payload(*variants):
    return {
        "aliexpress_ds_product_get_response": {
            "result": {"ae_item_sku_info_dtos": {"ae_item_sku_info_d_t_o": list(variants)}}
        }
    }


def _variant(sku_id, *properties, stock="1", price="9.99"):
    return {
        "sku_id": str(sku_id),
        "offer_sale_price": price,
        "sku_available_stock": stock,
        "ae_sku_property_dtos": {"ae_sku_property_d_t_o": list(properties)},
    }


def _prop(name, value, definition=None):
    data = {"sku_property_name": name, "sku_property_value": value}
    if definition:
        data["property_value_definition_name"] = definition
    return data


def test_authorization_url_contains_redirect_and_client_id(monkeypatch):
    monkeypatch.setattr(AE.service, "AUTH_REDIRECT_URI", "https://example.test/callback")
    monkeypatch.setattr(AE.service, "APPKEY", "app-123")

    assert AE.get_authorization_url() == (
        "https://api-sg.aliexpress.com/oauth/authorize"
        "?response_type=code&force_auth=true&redirect_uri=https://example.test/callback"
        "&client_id=app-123"
    )


def test_token_payload_accepts_fallback_refresh_and_rejects_missing_tokens():
    payload = AE._token_payload_from_response(
        {"access_token": "access", "expires_in": 3600},
        fallback_refresh_token="refresh",
    )

    assert payload["access_token"] == "access"
    assert payload["refresh_token"] == "refresh"
    assert payload["expire"] == 3600

    with pytest.raises(ValueError):
        AE._token_payload_from_response({"access_token": "access"})


def test_load_and_current_access_token_fallbacks(tmp_path, monkeypatch):
    token_path = tmp_path / "tokens.json"
    monkeypatch.setattr(AE.service, "TOKENS_PATH", token_path)
    monkeypatch.setattr(AE.service, "ACCESS_TOKEN", "cached-access")
    monkeypatch.setattr(AE.service, "REFRESH_TOKEN", "cached-refresh")

    with pytest.raises(FileNotFoundError):
        AE.load_tokens()

    assert AE.get_current_access_token() == "cached-access"

    token_path.write_text("{bad json", encoding="utf-8")
    assert AE.get_current_access_token() == "cached-access"

    token_path.write_text(
        json.dumps({"access_token": "fresh-access", "refresh_token": "fresh-refresh"}),
        encoding="utf-8",
    )
    assert AE.get_current_access_token() == "fresh-access"
    assert AE.service.REFRESH_TOKEN == "fresh-refresh"


def test_auth_error_detection_handles_multiple_shapes():
    assert AE._is_auth_error_response(None) is False
    assert AE._is_auth_error_response({"code": "401", "msg": "token expired"}) is True
    assert AE._is_auth_error_response({"code": "0", "msg": "ok"}) is False


def test_get_product_ae_sku_id_matches_variants_and_warehouses(monkeypatch):
    monkeypatch.setattr(AE.service.parser, "console", lambda *args, **kwargs: None)
    payload = _sku_payload(
        _variant(
            "sku-blue-uk",
            _prop("Color", "Blue"),
            _prop("Size", "M", definition="Medium"),
            _prop("Ships From", "United Kingdom"),
        ),
        _variant(
            "sku-blue-cn",
            _prop("Color", "Blue"),
            _prop("Size", "M"),
            _prop("Ships From", "China"),
        ),
        _variant(
            "sku-red-uk",
            _prop("Color", "Red"),
            _prop("Ships From", "United Kingdom"),
        ),
    )

    assert (
        AE.getProductAESkuId(
            payload,
            variant1Label="Color",
            variant1Value="Blue",
            variant2Label="Size",
            variant2Value="Medium",
            shippedFrom="United Kingdom",
        )
        == "sku-blue-uk"
    )

    assert AE.getProductAESkuId(payload, variant1Label="Color", variant1Value="Blue").startswith(
        AE.LABEL_SELECT_WAREHOUSE
    )
    assert AE.getProductAESkuId(payload, variant1Label="Color", variant1Value="Green") == AE.LABEL_SKU_NOT_FOUND
    assert AE.getProductAESkuId(None) is None


def test_get_product_ae_info_handles_invalid_numbers(monkeypatch):
    monkeypatch.setattr(AE.service.parser, "console", lambda *args, **kwargs: None)
    payload = _sku_payload(_variant("123", price="not-a-price", stock="5"))

    price, quantity, online, title = AE.getProductAEInfo(payload, 123)

    assert price == 0.0
    assert quantity == 1
    assert online == 1
    assert title == "Undefined title Ali Express product"

    payload = _sku_payload(_variant("123", price="19.99", stock="bad-stock"))
    assert AE.getProductAEInfo(payload, 123)[:3] == (0.0, 0, 1)


def test_ae_generated_url_helpers():
    legacy_url = "http://michevre.chickenkiller.com:2590/productId/111/skuId/222/currency/GBP/shipTo/UK"
    url = "https://w3line.pro:2590/productId/111/skuId/222/currency/GBP/shipTo/UK"

    assert AE.getProductAEInfoFromUrl(url) == (111, 222, "GBP", "UK")
    assert AE.isProductAEGeneratedUrl(url) is True
    assert AE.getProductAEInfoFromUrl(legacy_url) == (111, 222, "GBP", "UK")
    assert AE.isProductAEGeneratedUrl(legacy_url) is True
    assert AE.getProductAEOrignalUrl(url) == "https://aliexpress.com/item/111.html"
    assert AE.getProductAEInfoFromUrl("https://example.com/nope") == (None, None, None, None)
    assert AE.isProductAEGeneratedUrl("https://example.com/nope") is False
    assert "Impossible" in AE.getProductAEOrignalUrl("https://example.com/nope")

    assert AE.getProductAEGeneratedUrl(111, 222, "GBP", "UK") == url
    assert AE.getProductAEGeneratedUrl(111, AE.LABEL_SKU_NOT_FOUND, "GBP", "UK") == AE.LABEL_SKU_NOT_FOUND
    warehouse_message = f"{AE.LABEL_SELECT_WAREHOUSE} China"
    assert AE.getProductAEGeneratedUrl(111, warehouse_message, "GBP", "UK") == warehouse_message


def test_clean_double_spaces_in_nested_payload():
    assert AE.clean_double_spaces_in_dict({"title": "A   B", "items": [" C   D ", {"name": " E  F "}], "count": 2}) == {
        "title": "A B",
        "items": ["C D", {"name": "E F"}],
        "count": 2,
    }
