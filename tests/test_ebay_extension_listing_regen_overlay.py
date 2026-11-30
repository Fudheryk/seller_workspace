from pathlib import Path
import json


EXTENSION = Path("projects/seller_workspace/browser_extensions/ebay_listing_capture")


def test_listing_regen_overlay_is_wired_on_ebay_item_pages():
    manifest = json.loads((EXTENSION / "manifest.json").read_text(encoding="utf-8"))
    overlay = (EXTENSION / "content" / "listing_regen_overlay.js").read_text(encoding="utf-8")
    css = (EXTENSION / "content" / "listing_regen_overlay.css").read_text(encoding="utf-8")
    background = (EXTENSION / "background.js").read_text(encoding="utf-8")
    popup = (EXTENSION / "popup.js").read_text(encoding="utf-8")
    html = (EXTENSION / "popup.html").read_text(encoding="utf-8")

    assert manifest["version"] == "0.13.174"
    scripts = manifest["content_scripts"]
    ebay = scripts[1]
    assert "*://*.ebay.fr/*" in ebay["matches"]
    assert "*://*.ebay.de/*" in ebay["matches"]
    assert "*://*.ebay.co.uk/*" in ebay["matches"]
    assert "*://*.ebay.com/*" in ebay["matches"]
    assert ebay["js"] == ["content/listing_regen_overlay.js"]
    assert ebay["css"] == ["content/listing_regen_overlay.css"]
    assert "https://*.ebay.de/*" in manifest["host_permissions"]
    assert "openPanelOnActionClick" not in json.dumps(manifest)

    assert "function parseEbayListingUrl" in overlay
    assert "OVERLAY_PEEK_LISTING" in overlay
    assert "OVERLAY_START_LISTING_REGENERATION" in overlay
    assert "Régénérer" in overlay
    assert "owned !== true" in overlay
    assert "chrome.storage" not in overlay
    assert "w3line-regen-host" in css
    assert "position: fixed" in css

    assert "function overlayPeekListing" in background
    assert "/api/ebay/listing-regeneration/peek" in background
    assert "pendingListingRegeneration" in background
    assert "chrome.sidePanel.open({ windowId })" in background.split(
        "OVERLAY_START_LISTING_REGENERATION", 1
    )[1]
    assert "*://*.ebay.de/*" in background
    assert "function consumePendingListingRegeneration" in popup
    assert "pendingListingRegeneration" in popup
    assert "je vois, je lance" in html
