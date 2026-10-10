from pathlib import Path


EXTENSION = Path("projects/seller_workspace/browser_extensions/ebay_listing_capture")


def test_extension_does_not_let_the_operator_set_the_advertising_rate():
    html = (EXTENSION / "popup.html").read_text(encoding="utf-8")
    popup = (EXTENSION / "popup.js").read_text(encoding="utf-8")
    background = (EXTENSION / "background.js").read_text(encoding="utf-8")

    assert 'id="advertisingRate"' not in html
    assert "paramètres du shop" in html
    assert "advertisingRate" not in popup
    assert "advertisingRate" not in background
