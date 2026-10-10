from pathlib import Path


EXTENSION = Path("projects/seller_workspace/browser_extensions/ebay_listing_capture")


def test_advertising_rate_slider_uses_ebay_single_precision_bounds():
    html = (EXTENSION / "popup.html").read_text(encoding="utf-8")

    assert 'id="advertisingRate"' in html
    assert 'min="2.0"' in html
    assert 'max="100.0"' in html
    assert 'step="0.1"' in html


def test_advertising_rate_is_sent_to_the_listing_api():
    javascript = (EXTENSION / "popup.js").read_text(encoding="utf-8")

    assert "advertisingRate: settings.advertisingRate" in javascript
    assert "advertisingRate: normalizedAdvertisingRate()" in javascript
    assert 'advertisingRate.addEventListener("input"' in javascript
    assert "persistAdvertisingRate" in javascript
    assert 'assistantRequest("complete"' in javascript
    assert 'assistantRequest("prepare-publication"' in javascript
    assert "payload.defaultAdvertisingRate" in javascript
