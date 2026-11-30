from pathlib import Path


EXTENSION = Path("projects/seller_workspace/browser_extensions/ebay_listing_capture")


def test_extension_prefills_amazon_product_type_from_last_breadcrumb():
    javascript = (EXTENSION / "popup.js").read_text(encoding="utf-8")
    html = (EXTENSION / "popup.html").read_text(encoding="utf-8")

    assert "#wayfinding-breadcrumbs_feature_div" in javascript
    assert 'a[aria-current="page"]' in javascript
    assert "extractAmazonProductType" in javascript
    assert "extractProductTypeFromPage" in javascript
    assert ".gPath_mid" in javascript
    assert "gPath_home" in javascript
    assert "AGGIMAGEANDVIDEOLIST" in javascript
    assert "original_img" in javascript
    assert "vevor-captured-gallery" in javascript
    assert "vevor-captured-videos" in javascript
    assert "collectVevorVideoUrls" in javascript
    assert "materializeVevorDescriptionMedia" in javascript
    assert "#js-DM_at-goodDescRich" in javascript
    assert "asVevorMediaList" in javascript
    assert "item.video" in javascript
    assert 'world: "MAIN"' in javascript
    assert "prefillProductTypeFromPage" in javascript
    assert "page.productType" in javascript
    assert "LED Streifen" in html or "fil d'Ariane Amazon" in html
    assert "VEVOR" in html


def test_extension_does_not_send_the_product_page_as_a_video_url():
    javascript = (EXTENSION / "popup.js").read_text(encoding="utf-8")
    capture_fn = javascript.split("function capturePageDom", 1)[1].split("async function readCurrentPage", 1)[0]

    assert "isUsableVideoUrl" in capture_fn
    assert "review_video" in capture_fn
    assert "vevor.fr" in capture_fn
    assert "vevor.de" in capture_fn
    assert "vevor.co.uk" in capture_fn
    assert "vevor.com" in capture_fn
    assert "node.src" not in capture_fn
    assert "node.getAttribute(\"src\")" in capture_fn
    assert "node.getAttribute(\"data-src\")" in capture_fn
    assert ".endsWith(\".mp4\")" in capture_fn
    assert ".endsWith(\".m3u8\")" in capture_fn
    assert "media-amazon" in capture_fn
    assert "ssl-images-amazon" in capture_fn


def test_extension_starts_with_connection_then_hides_credentials():
    html = (EXTENSION / "popup.html").read_text(encoding="utf-8")
    javascript = (EXTENSION / "popup.js").read_text(encoding="utf-8")

    assert 'id="connectionPanel"' in html
    assert 'id="workspacePanel"' in html
    assert 'id="disconnect"' in html
    assert "Connecter" in html
    assert "Déconnecter" in html
    assert 'id="serverUrl"' in html
    assert 'type="hidden"' in html
    assert "renderSession" in javascript
    assert "disconnectShop" in javascript
    assert 'connectionPanel.hidden = connected' in javascript
    assert "chrome.storage.local.remove" in javascript
    assert '<details id="captureMode" open>' in html
    assert "<summary>Capture</summary>" in html
    capture_details = html.split('<details id="captureMode" open>', 1)[1].split(
        "</details>", 1
    )[0]
    assert 'id="aiAssistant"' in capture_details
    assert 'id="marketplaceId"' in capture_details
    assert 'id="taxonomyQuery"' in capture_details
    assert 'id="bulkCapture"' not in capture_details
    assert 'id="listingRegeneration"' not in capture_details
    assert 'id="assistantWorkflow"' not in capture_details


def test_extension_auto_advances_json_until_fee_estimate():
    javascript = (EXTENSION / "popup.js").read_text(encoding="utf-8")

    assert "advanceAssistedWorkflow" in javascript
    assert "startAssistedChatgptChain" in javascript
    assert "await createInternalDraft()" in javascript
    assert "await continueAfterInternalDraft(payload.draftId)" in javascript
    assert "await preparePublication(draftId" in javascript
    assert "resumePublicationIfNeeded" in javascript
    chain = javascript.split("async function startAssistedChatgptChain", 1)[1].split(
        "function applyStoredWorkflow",
        1,
    )[0]
    assert "await resumePublicationIfNeeded()" in chain
    assert "assistantManual.hidden" in javascript
    assert "unfoldManualPrompts" in javascript
    assert "categoryPrompt" in javascript
    assert '"developerMode",' in javascript
