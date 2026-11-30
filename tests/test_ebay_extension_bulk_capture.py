from pathlib import Path

import json


EXTENSION = Path("projects/seller_workspace/browser_extensions/ebay_listing_capture")


def test_bulk_capture_queue_is_wired_for_the_side_panel():
    manifest = json.loads((EXTENSION / "manifest.json").read_text(encoding="utf-8"))
    html = (EXTENSION / "popup.html").read_text(encoding="utf-8")
    javascript = (EXTENSION / "popup.js").read_text(encoding="utf-8")
    background = (EXTENSION / "background.js").read_text(encoding="utf-8")
    css = (EXTENSION / "popup.css").read_text(encoding="utf-8")
    providers = json.loads((EXTENSION / "providers.json").read_text(encoding="utf-8"))

    assert manifest["version"] == "0.13.175"
    assert "continueAfterExhaustedLlmRetries" in javascript
    assert "function visibleCaptureQueueItems" in javascript
    assert 'appendQueueOmission(total - visible.end, "suivante(s) masquée(s)")' in javascript
    assert 'error?.code === "prompt_retry_exhausted"' in javascript
    assert 'error?.code === "step_retry_exhausted"' in javascript
    assert "produit conservé pour relance" in javascript
    assert "en échec/action requise" in javascript
    assert "expectedSourceUrl: item.url" in javascript
    assert "url: submittedSourceUrl" in javascript
    assert "expectedAmazonAsin === actualAmazonAsin" in javascript
    assert "capture_attempt_started" in javascript
    assert "lastListingCaptureTelemetry" in javascript
    assert "domCaptureMs" in javascript
    assert "pageReadMs" in javascript
    assert "uploadAndResponseMs" in javascript
    assert "serverProcessingMs" in javascript
    assert "requestBytes" in javascript
    assert "htmlBytes" in javascript
    assert 'response.headers.get("Server-Timing")' in javascript
    assert "telemetry=${JSON.stringify(captureTelemetry)}" in javascript
    assert "capture_attempt_failed" in javascript
    assert "capture_run_coalesced" in javascript
    assert "bulkQueueRunInFlight" in javascript
    assert 'mismatch.code = "source_redirect_requires_confirmation"' in javascript
    assert manifest["action"]["default_popup"] == "popup.html"
    assert manifest["side_panel"]["default_path"] == "popup.html"
    for provider in providers["providers"]:
        for suffix in provider["host_suffixes"]:
            assert f"https://{suffix}/*" in manifest["host_permissions"]
            assert f"https://*.{suffix}/*" in manifest["host_permissions"]

    assert 'id="bulkCaptureUrls"' in html
    assert 'id="startBulkCapture"' in html
    assert 'id="resumeBulkCapture"' in html
    assert 'id="skipBulkCapture"' in html
    assert 'id="stopBulkCapture"' not in html
    assert "File d'URLs (bulk)" in html
    assert "maximum de 500 URLs" in html
    assert "side panel" in html

    assert "function parseCaptureQueueInput" in javascript
    assert "function startCaptureQueue" in javascript
    assert "const MAX_BULK_CAPTURE = 500;" in javascript
    assert "merged.length > MAX_BULK_CAPTURE" in javascript
    assert "sur ${total} chargées (maximum ${MAX_BULK_CAPTURE})" in javascript
    assert "startBulkCaptureButton.disabled = busy || captureQueueCanResume()" in javascript
    assert "function pauseCaptureQueue" in javascript
    assert "function advanceCaptureQueue" in javascript
    assert "function runCurrentCaptureQueueItem" in javascript
    assert "function captureFromTab" in javascript
    assert "function replaceWorkflowForCapturedProduct" in javascript
    assert "await replaceWorkflowForCapturedProduct({" in javascript
    assert "function skipQueueItemForEbayPolicy" in javascript
    assert "isSkippableEbayPolicyError" in javascript
    assert "21920300" in javascript
    assert "Mis de côté (politique eBay)" in javascript
    assert "function urlIsAlreadyInShop" in javascript
    assert "await refreshKnownShopSourceKeys({ force: true })" in javascript
    assert "payload.reused ? \"repris\" : \"cree\"" in javascript
    assert "await rejectIfAlreadyInShop(item.url)" in javascript
    assert "await rejectIfAlreadyInShop(tab?.url)" in javascript
    assert "/api/ebay/listing-sources/known" in javascript
    assert "/api/ebay/listing-sources/preflight" in javascript
    assert 'id="supplierGuardWarning"' in html
    assert 'id="confirmSupplierReadd"' in html
    assert "supplier_product_policy_blocked" in javascript
    assert "supplier_product_readd_confirmation_required" in javascript
    assert 'error.code = payload.code || "assistant_http_error"' in javascript
    assert "supplier product was previously removed" in javascript
    assert 'reportDurableFailure(item, error, "supplier_guard")' in javascript
    assert "Produit mis en attente de confirmation ; la file poursuit" in javascript
    assert "Aucune relance automatique ne sera effectuée" in javascript
    assert "J’ai vérifié le motif et je confirme ce nouvel ajout" in javascript
    assert "const payload = await response.json().catch(() => ({}));" in javascript.split("async function refreshKnownShopSourceKeys", 1)[1].split("function urlMatchesKnownShopKeys", 1)[0]
    assert "Produit déjà présent dans le shop interne. Capture ignorée." in javascript
    assert "function waitForTabReady" in javascript
    assert "function prepareVevorRichDescription" in javascript
    assert "prepareVevorRichDescriptionInTab" in javascript
    assert "#js-DM_at-goodDescRich" in javascript
    assert ".tepmplate-body" in javascript
    assert 'tab.status === "complete"' not in javascript.split("async function waitForTabReady", 1)[1].split("async function loadQueueTabWithRetries", 1)[0]
    assert "function loadQueueTabWithRetries" in javascript
    assert "function pageHasProductMedia" in javascript
    assert "function discardStaleWorkflow" in javascript
    assert "function captureQueueCanResume" in javascript
    assert "function skipCaptureQueueItem" in javascript
    assert "TAB_LOAD_RETRY_COUNT = 2" in javascript
    assert "chrome.tabs.reload" in javascript
    assert '["MAIN", "ISOLATED"]' in javascript
    assert "paused && !workflow" not in javascript
    assert "AGGIMAGEANDVIDEOLIST" in javascript
    assert "no usable product image" in javascript
    assert "function recoverMissingProductImages" in javascript
    assert "function closeAndReopenChatgpt" in javascript
    assert "about:blank" in javascript
    assert "await recoverMissingProductImages(item.url)" in javascript
    assert "await recoverMissingProductImages(payload.sourceUrl)" in javascript
    assert "Timeout chargement de la fiche" in javascript
    assert "Champs eBay obligatoires à remplir." in javascript
    assert "Confirmation des frais eBay requise." in javascript
    assert "Reprise manuelle ChatGPT" in javascript
    assert "déjà été capturée" in javascript
    assert "eBay REST" in javascript
    assert "20500" in javascript
    assert "hasCategory && hasListing" in javascript
    assert "openPanelOnActionClick" not in javascript
    assert "function clearCaptureQueue" in javascript
    assert "function rememberShopSourceKeysFromUrl" in javascript
    assert "shopKnownSourceKeys" in javascript
    assert "shopKnownSourceElsewhere" in javascript
    assert "marketplaceId: marketplaceId.value" in javascript
    assert "marketplaceId: settings.marketplaceId" in javascript
    assert "refreshKnownShopSourceKeys({ force: true })" in javascript
    assert 'id="clearBulkCapture"' in html
    assert "Vider la file" in html
    assert "bulk-capture-list" in css
    assert "CHATGPT_BULK_BATCH_SIZE = 10" in javascript
    assert "chatTabId" in javascript
    assert "chatBatchCount" in javascript
    assert 'id="listingRegeneration"' in html
    assert 'id="regenerateListing"' in html
    assert "function parseEbayListingUrl" in javascript
    assert "function regenerateCurrentListing" in javascript
    assert "if (parseEbayListingUrl(normalized))" in javascript
    assert 'purpose: "regenerate"' in javascript
    assert "Les URLs d'annonces eBay sont ignorées ici" in html
    assert "Une fiche déjà dans le shop n'est pas recapturée ni régénérée" in html
    assert "/api/ebay/listing-regeneration/resolve" in javascript
    assert "/api/ebay/listing-regeneration/restore-description" in javascript
    assert "function isDescriptionOnlyRegeneration" in javascript
    assert "restoreSupplierDescriptionWithoutAi" in javascript
    assert "completeSupplierDescriptionRestoration" in javascript
    completion_fn = javascript.split(
        "async function completeSupplierDescriptionRestoration", 1
    )[1].split("function renderRegenerationOptions", 1)[0]
    assert "openAfterPublication?.checked" in completion_fn
    assert "openPublishedEbayListing" in completion_fn
    assert "Reprendre uniquement la description de la fiche fournisseur (sans IA)" in html
    assert "if (!regenerateEbayId)" in javascript
    assert "await rejectIfAlreadyInShop(tab?.url)" in javascript
    assert "workflow.regenerateEbayId" in javascript
    assert "function pauseCaptureQueueManually" in javascript
    assert "kind: \"regenerate\"" in javascript
    assert "regenerateEbayId: String(item.ebayId)" in javascript
    assert "if (!item.ebayId)" in javascript.split("async function runCurrentCaptureQueueItem", 1)[1]
    assert "USER_PAUSE_REASON" in javascript
    assert "function fetchOldestRegenerableListings" in javascript
    assert "/api/ebay/listing-regeneration/oldest" in javascript
    oldest_fn = javascript.split("async function fetchOldestRegenerableListings", 1)[1].split(
        "async function previewBulkRegeneration", 1
    )[0]
    assert "shopId: credentials.shopId" in oldest_fn
    assert "marketplaceId" not in oldest_fn
    capture_fn = javascript.split("async function captureFromTab", 1)[1].split(
        "async function fillRegenerateListingUrlFromTab", 1
    )[0]
    assert "normalizedSettings(false)" in capture_fn
    assert "await saveSettings(true)" in capture_fn
    no_ai_branch = capture_fn.split("await replaceWorkflowForCapturedProduct", 1)[0]
    assert "isDescriptionOnlyRegeneration(regenerationOptions)" in no_ai_branch
    assert "restoreSupplierDescriptionWithoutAi" in no_ai_branch
    assert "marketplaceId.value = item.marketplaceId" not in javascript.split(
        "async function runCurrentCaptureQueueItem", 1
    )[1].split("async function loadCaptureQueue", 1)[0]
    assert "marketplaceId.value = payload.marketplaceId" not in javascript.split(
        "async function regenerateCurrentListing", 1
    )[1].split("function bulkRegenerateLimit", 1)[0]
    assert "function keepReadyMarketplaceSelection" in javascript
    assert "toutes les marketplaces" in html
    assert "listing.marketplaceId" in javascript
    assert "async function startBulkRegeneration" in javascript
    start_fn = javascript.split("async function startBulkRegeneration", 1)[1].split(
        "async function captureCurrentPage", 1
    )[0]
    assert "await resumeCaptureQueue()" not in start_fn
    assert "captureQueue = emptyCaptureQueueState({" in start_fn
    assert 'kind: "regenerate"' in start_fn
    assert 'workflow?.publicationStatus === "FAILED"' in start_fn
    assert "await resetCaptureInputs()" in start_fn
    assert "isCaptureQueueRegenerate()" in javascript
    confirm_fn = javascript.split("async function confirmPublication", 1)[1].split(
        "async function submitMissingAspects", 1
    )[0]
    assert "const bulkPublishing = captureQueue.running" in confirm_fn
    assert "active: !bulkPublishing" in confirm_fn
    assert "function openPublishedEbayListing" in javascript
    assert "bulkOnly && !captureQueue.running" in javascript
    assert "publicEbayListingUrl" in javascript
    assert 'id="pauseBulkCapture"' in html
    assert 'id="stopBulkCapture"' not in html
    assert "resumeCaptureQueueFromUi" in javascript
    assert "queueResumeInFlight" in javascript
    assert "File arrêtée. La fiche en cours n'est pas annulée." not in javascript
    assert 'id="bulkRegenerateCount"' in html
    assert 'id="startBulkRegenerate"' in html
    assert 'id="startDomDiagnostic"' in html
    assert 'id="domDiagnosticCount"' in html
    assert 'id="downloadDomDiagnostic"' in html
    assert "async function startDomDiagnostic" in javascript
    assert 'kind: "dom_diagnostic"' in javascript
    assert "async function downloadDomDiagnosticReport" in javascript
    assert 'workflow?.status === "DOM_DIAGNOSTIC_COMPLETE"' in javascript
    assert 'captureQueue.kind !== "dom_diagnostic"' in javascript
    assert 'const diagnosticMode = captureQueue?.kind === "dom_diagnostic"' in background
    assert 'status: "DOM_DIAGNOSTIC_COMPLETE"' in background
    assert 'next.assistedChain !== "running"' in javascript
    assert "next.assistantNeedsManual === true || assistantNeedsManual" in javascript
    assert '"chatgptDomTelemetry"' in javascript
    assert "nativeTelemetry: telemetry || null" in javascript
    assert 'id="pauseBulkRegenerate"' in html
    assert "Mettre en pause" in html
    assert "Démarrer / rejoindre" in html
    continue_fn = javascript.split("async function continueAfterInternalDraft", 1)[1].split(
        "async function finishInternalReviewDraft", 1
    )[0]
    assert "isListingRegeneration()" in continue_fn
    reason_fn = javascript.split("function operatorInterventionReason", 1)[1].split(
        "async function pauseCaptureQueueManually", 1
    )[0]
    assert "isCaptureQueueRegenerate()" in reason_fn
    auto_confirm_fn = javascript.split("function canAutoConfirmZeroFees", 1)[1].split(
        "async function resetCaptureInputs", 1
    )[0]
    assert "return estimatedFeesAreZero(feeEstimate);" in auto_confirm_fn
    assert "canConfirmPreparedFees" not in auto_confirm_fn
    assert "Catégorie eBay non appliquée" in javascript
    assert "Catégorie ${published.categoryId} vérifiée" in javascript
    capture_fn = javascript.split("async function captureFromTab", 1)[1].split(
        "let listingRegenFromOverlayAt", 1
    )[0]
    assert 'publicationMode: "immediate"' in capture_fn
    assert "captureQueue.running && !regenerateEbayId" in capture_fn
    prepare_fn = javascript.split("async function preparePublication", 1)[1].split(
        "async function maybeAutoConfirmZeroFees", 1
    )[0]
    assert 'prepared.status === "COMPLETED"' in prepare_fn
    assert 'await advanceCaptureQueue("done", summary)' in prepare_fn
    resume_fn = javascript.split("async function resumePublicationIfNeeded", 1)[1].split(
        "async function openCategoryChat", 1
    )[0]
    assert 'if (status === "COMPLETED")' in resume_fn
    assert 'await advanceCaptureQueue("done", summary)' in resume_fn
