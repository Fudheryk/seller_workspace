from unittest.mock import Mock

import projects.seller_workspace.sheets.generate_links as SGL


def test_generate_ae_product_urls_keeps_blank_and_existing_urls(monkeypatch):
    monkeypatch.setattr(SGL, "console", lambda *args, **kwargs: None)
    existing_url = "http://michevre.chickenkiller.com:2590/productId/1/skuId/2/currency/GBP/shipTo/UK"

    assert SGL.generate_AE_product_urls(
        [
            {"url": "https://example.com/original", "product_id": ""},
            {"url": existing_url, "product_id": "1"},
        ]
    ) == [
        "https://example.com/original",
        "https://w3line.pro:2590/productId/1/skuId/2/currency/GBP/shipTo/UK",
    ]


def test_generate_ae_product_urls_generates_new_url(monkeypatch):
    monkeypatch.setattr(SGL, "console", lambda *args, **kwargs: None)
    monkeypatch.setattr(SGL.AE, "ACCESS_TOKEN", "token")
    product_infos = {"payload": "ok"}
    get_product = Mock(return_value=product_infos)
    get_sku = Mock(return_value="SKU123")
    monkeypatch.setattr(SGL.AE, "getProductAE", get_product)
    monkeypatch.setattr(SGL.AE, "getProductAESkuId", get_sku)
    monkeypatch.setattr(
        SGL.AE,
        "getProductAEGeneratedUrl",
        lambda product_id, sku_id, currency, ship_to: f"generated:{product_id}:{sku_id}:{currency}:{ship_to}",
    )

    rows = [
        {
            "url": "https://aliexpress.com/item/123.html",
            "product_id": "123",
            "variant_1_label": "Color",
            "variant_1_value": "Blue",
            "variant_2_label": "Size",
            "variant_2_value": "M",
            "shipped_from": "China",
        }
    ]

    assert SGL.generate_AE_product_urls(rows, currency="EUR", countryToShip="FR", lang="fr") == [
        "generated:123:SKU123:EUR:FR"
    ]
    get_product.assert_called_once_with("token", "123", "EUR", "FR", "fr")
    get_sku.assert_called_once_with(product_infos, "Color", "Blue", "Size", "M", "China")


def test_generate_ae_product_urls_keeps_original_when_api_fails(monkeypatch):
    monkeypatch.setattr(SGL, "console", lambda *args, **kwargs: None)
    monkeypatch.setattr(SGL.AE, "getProductAE", Mock(return_value=None))

    assert SGL.generate_AE_product_urls([{"url": "https://aliexpress.com/item/123.html", "product_id": "123"}]) == [
        "https://aliexpress.com/item/123.html"
    ]
