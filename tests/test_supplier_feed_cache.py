from pathlib import Path

from projects.seller_workspace.providers.aosom import feed as aosom_feed
from projects.seller_workspace.providers.tbtrade import feed as tbtrade_feed


class Response:
    def __init__(self, text: str, error: Exception | None = None):
        self.text = text
        self.error = error

    def raise_for_status(self):
        if self.error:
            raise self.error


def test_aosom_downloads_current_feed_before_disk_fallback(tmp_path, monkeypatch):
    cache = tmp_path / "aosom.txt"
    cache.write_text("SKU\tStock\tWholeSale Price\nOLD\tIn Stock\t1 GBP\n", encoding="utf-8")
    monkeypatch.setattr(aosom_feed, "AOSOM_FEED_CACHE", str(cache))
    monkeypatch.setattr(
        aosom_feed.requests,
        "get",
        lambda *args, **kwargs: Response(
            "SKU\tStock\tWholeSale Price\nNEW\tIn Stock\t2 GBP\n"
        ),
    )
    aosom_feed._aosom_products_by_sku.clear()

    products = aosom_feed.load_aosom_feed()

    assert set(products) == {"NEW"}
    assert "NEW" in cache.read_text(encoding="utf-8")


def test_tbtrade_uses_stale_valid_file_only_after_http_failure(tmp_path, monkeypatch):
    cache = tmp_path / "tbtrade.csv"
    cache.write_text(
        "link,price,stock_level,status\nhttps://tbtrade.co.uk/item.html,3 GBP,1,enabled\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(tbtrade_feed, "TBTRADE_FEED_CACHE", str(cache))
    monkeypatch.setattr(
        tbtrade_feed.requests,
        "get",
        lambda *args, **kwargs: Response("", RuntimeError("offline")),
    )
    tbtrade_feed._tbtrade_products_by_url.clear()

    products = tbtrade_feed.load_tbtrade_feed()

    assert "https://tbtrade.co.uk/item.html" in products
    assert tbtrade_feed.tbtrade_feed_source() == "fallback"
