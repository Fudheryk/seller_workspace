from pathlib import Path
import json


EXTENSION = Path("projects/seller_workspace/browser_extensions/ebay_listing_capture")


def test_queue_overlay_is_site_specific_and_extensible():
    manifest = json.loads((EXTENSION / "manifest.json").read_text(encoding="utf-8"))
    overlay = (EXTENSION / "content" / "queue_overlay.js").read_text(encoding="utf-8")
    css = (EXTENSION / "content" / "queue_overlay.css").read_text(encoding="utf-8")
    vevor = (EXTENSION / "content" / "sites" / "vevor.js").read_text(encoding="utf-8")
    popup_js = (EXTENSION / "popup.js").read_text(encoding="utf-8")
    popup_html = (EXTENSION / "popup.html").read_text(encoding="utf-8")
    background = (EXTENSION / "background.js").read_text(encoding="utf-8")

    assert manifest["version"] == "0.13.172"
    scripts = manifest["content_scripts"]
    assert len(scripts) == 2
    matches = scripts[0]["matches"]
    assert "*://*.vevor.fr/*" in matches
    assert "*://*.vevor.de/*" in matches
    assert "*://*.vevor.co.uk/*" in matches
    assert "*://*.vevor.com/*" in matches
    assert scripts[0]["js"] == ["content/queue_overlay.js", "content/sites/vevor.js"]
    assert scripts[0]["css"] == ["content/queue_overlay.css"]
    assert "openPanelOnActionClick" not in json.dumps(manifest)

    assert "location.hostname.replace(/^www\\./" in vevor
    assert "const isVevor = /^vevor\\./.test(hostname);" in vevor
    assert ".compItem_topWrap" in vevor
    assert ".detailContainer, .detailsMain, .goods_details" in vevor
    assert "W3LineQueueOverlay.start().catch" in vevor
    assert ".compItem_title" in vevor
    assert ".compItem_shopPrice" in vevor
    assert ".compItem_imgWrap2" in vevor
    assert ".swiper_slide.active" in vevor
    assert "W3LineQueueOverlay.register" in vevor
    assert 'id: "vevor"' in vevor

    assert 'INJECTED_ATTR = "data-queue-injected"' in overlay
    assert "new MutationObserver" in overlay
    assert "function addToQueue" in overlay
    assert 'reason: "duplicate"' in overlay
    assert "function runtimeAsk" in overlay
    assert "OVERLAY_SYNC" in overlay
    assert "OVERLAY_ADD_TO_QUEUE" in overlay
    assert "chrome.storage" not in overlay
    assert "document.visibilityState" in overlay
    assert "visibilitychange" in overlay
    assert "deferOverlayUntilVisible" in overlay
    assert "function identityKeys" in overlay
    assert "function isQueued" in overlay
    assert "function isInShop" in overlay
    assert "function applyElsewhere" in overlay
    assert "function renderElsewhere" in overlay
    assert "function renderGuardStatus" in overlay
    assert "OVERLAY_PREFLIGHT" in overlay
    assert "destinationStatus" in overlay
    assert "Retiré manuellement" not in overlay
    assert "eBay DE" in overlay
    assert "shopKnownSourceElsewhere" in overlay
    assert "w3line-queue-elsewhere" in overlay
    assert "w3line-queue-elsewhere" in css
    assert "w3line-queue-history" in css
    assert 'data-state="blocked"' in css
    assert 'parsed.hostname.replace(/^www./, "")' in overlay or 'parsed.hostname.replace(/^www\\./, "")' in overlay
    assert '"Dans le shop"' in overlay
    assert "shopKnownSourceKeys" in overlay
    assert "isInShop(url) return \"shop\"" in overlay or 'isInShop(url)) return "shop"' in overlay
    assert "OVERLAY_ADD_TO_QUEUE" in overlay
    assert "W3LineQueueOverlay" in overlay

    assert ".w3line-queue-btn" in css
    assert "#e8572a" in css
    assert "2147483646" in css
    assert "left: 8px" in css
    assert "999px" in css
    assert 'data-state="shop"' in css
    assert "animation" not in css

    assert 'id="clearBulkCapture"' in popup_html
    assert "Vider la file" in popup_html
    assert "function clearCaptureQueue" in popup_js
    assert "function applyStoredCaptureQueue" in popup_js
    assert "function mergeCaptureQueueUrls" in popup_js
    assert "changes.captureQueue" in popup_js
    assert "function overlaySyncState" in background
    assert "function overlayPreflight" in background
    assert "OVERLAY_PREFLIGHT" in background
    assert "OVERLAY_SYNC" in background
    assert "notifyOverlayTabs" in background
    assert "/api/ebay/listing-sources/known" in background
    add_handler = background.split("async function overlayAddToQueue", 1)[1].split(
        "function parseEbayListingUrl", 1
    )[0]
    assert "await overlayPreflight([url], { force: true })" in add_handler
    assert 'reason: "policy"' in add_handler
    assert "await overlaySyncState({ refreshShop: true, forceShop: true })" in add_handler
    assert "OVERLAY_SERVER_CACHE_TTL_MS = 60 * 1000" in background
    assert "overlayKnownRefresh" in background
    assert "overlayPreflightCache" in background
    assert "marketplaceId" in background
    assert "shopKnownSourceElsewhere" in background
    assert "otherMarketplaces" in background
    assert "Marketplace de destination" in popup_html
