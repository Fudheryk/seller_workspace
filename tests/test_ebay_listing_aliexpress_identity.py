from projects.seller_workspace.services.ebay.listing.url_identity import known_source_keys, strip_url_query_and_fragment


PRODUCT_ID = "1005008677540190"
GLOBAL_URL = f"https://www.aliexpress.com/item/{PRODUCT_ID}.html"


def test_aliexpress_country_and_tracking_urls_share_one_identity():
    assert strip_url_query_and_fragment(
        f"https://th.aliexpress.com/item/{PRODUCT_ID}.html?gatewayAdapt=glo2tha"
    ) == GLOBAL_URL
    assert strip_url_query_and_fragment(
        f"https://de.aliexpress.com/item/{PRODUCT_ID}.html?spm=tracking"
    ) == GLOBAL_URL


def test_historical_aliexpress_redirect_shares_the_global_item_identity():
    internal = (
        f"https://w3line.pro:2590/productId/{PRODUCT_ID}/skuId/12000046202032391/"
        "currency/EUR/shipTo/DE"
    )
    assert strip_url_query_and_fragment(internal) == GLOBAL_URL
    assert known_source_keys(source_url=internal) == (f"aliexpress:{PRODUCT_ID}",)
    assert known_source_keys(source_type="aliexpress", source_id=PRODUCT_ID) == (
        f"aliexpress:{PRODUCT_ID}",
    )


def test_amazon_product_url_ignores_browser_host_variant_and_tracking_path():
    expected = "https://www.amazon.de/dp/B0CL6LJDWD"

    assert strip_url_query_and_fragment(
        "https://www.amazon.de/dp/B0CL6LJDWD"
    ) == expected
    assert strip_url_query_and_fragment(
        "https://amazon.de/OULUOQI-Armband/dp/b0cl6ljdwd/ref=sr_1_1?tag=test"
    ) == expected
    assert strip_url_query_and_fragment(
        "https://m.amazon.de/gp/product/B0CL6LJDWD?psc=1"
    ) == expected
