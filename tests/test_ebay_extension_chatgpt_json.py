from pathlib import Path
import json
import shutil
import subprocess

import pytest


EXTENSION = Path("projects/seller_workspace/browser_extensions/ebay_listing_capture")
CHATGPT_DOM_V5_FIXTURE = Path("projects/seller_workspace/tests/fixtures/chatgpt-dom/v5-2026-10-03")


def test_extension_automates_chatgpt_json_for_category_and_listing_fields():
    html = (EXTENSION / "popup.html").read_text(encoding="utf-8")
    popup = (EXTENSION / "popup.js").read_text(encoding="utf-8")
    manifest = (EXTENSION / "manifest.json").read_text(encoding="utf-8")
    background = (EXTENSION / "background.js").read_text(encoding="utf-8")
    page = (EXTENSION / "chatgpt_page.js").read_text(encoding="utf-8")

    assert 'id="openCategoryChat"' in html
    assert "Obtenir la réponse JSON catégorie" in html
    assert "Valider et obtenir la réponse JSON des champs" in html
    assert 'id="categoryResponse"' in html
    assert 'id="listingResponse"' in html
    assert 'id="assistantManual"' in html
    assert "<details id=\"assistantManual\"" in html
    assert 'id="categoryPrompt"' in html
    assert 'id="listingPrompt"' in html
    assert "Reprise manuelle des prompts" in html
    assert "jusqu’à 120 s" in html
    assert "advanceAssistedWorkflow" in popup
    assert "stripUrlQuery" in popup
    assert "parsed.search = \"\"" in popup
    assert "startAssistedChatgptChain" in popup
    assert "RUN_CHATGPT_ASSISTED_CHAIN" in popup
    assert "workflow.regenerateEbayId" in popup
    assert "workflow.regenerateEbayId" in background
    assert "listingPrep.categoryResponse" not in background
    regeneration_bypass = "if (workflow.regenerateEbayId) {\n        const listingPrep"
    assert regeneration_bypass not in background
    assert "persistCategoryRefinement" in background
    assert "taxonomyQuery: refinedQuery" in background
    assert "taxonomyQueryHistory: history.slice(-6)" in background
    assert "categoryResponseCount" in background
    assert "categoryCandidateHistory" in background
    assert "categoryDecisionMode" in background
    assert "function isCategoryRefinement" in background
    refinement_retry = background.split(
        'const categoryRefinement = kind === "category" && isCategoryRefinement(error);', 1
    )[1].split("const corrected = await startChatgptJob", 1)[0]
    assert "if (!categoryRefinement) await sleep(STEP_RETRY_DEBUG_DELAY_MS);" in refinement_retry
    assert 'status: categoryRefinement ? "refining" : "correcting"' in refinement_retry
    assert "Enchaînement immédiat" in refinement_retry
    popup_refinement = popup.split("async function autoCorrectChatJson", 1)[1].split(
        "async function autoCorrectListingJson", 1
    )[0]
    assert "if (categoryRefinement)" in popup_refinement
    assert "await sleep(5000);" in popup_refinement
    assert "taxonomyQueryHistory: []" in popup
    assert 'categoryResponseText: ""' not in background
    assert "await createInternalDraft()" in popup
    assert "APPLY_MANUAL_ASSISTANT_JSON" in popup
    assert "APPLY_MANUAL_ASSISTANT_JSON" in background
    assert "Réponse JSON remplacée par l’opérateur" in background
    assert "clearListing: categoryOverride && !listingOverride" in popup
    assert "if (activelyEditing) return;" in popup

    assert '"version": "0.13.186"' in manifest
    assert "awaitingRegenerationHumanReview" in popup
    assert "Aucune modification eBay ne sera appliquée" in popup
    assert '"service_worker": "background.js"' in manifest
    assert "https://chatgpt.com/*" in manifest
    assert "https://*.media-amazon.com/*" in manifest
    assert "https://*.vevorstatic.com/*" in manifest
    assert '"tabs"' in manifest

    assert "TERMINAL_STATUSES.has(current.status)" in background
    assert "assistantNeedsManual && workflow.assistedChain === \"running\"" in background
    assert "async function requireWorkflow(expectedChatKey, stage)" in background
    assert 'requireWorkflow(currentChatKey, "réponse catégorie")' in background
    assert 'requireWorkflow(currentChatKey, "correction catégorie")' in background
    assert "if (current && workflowChatKey(current) === currentChatKey)" in background
    assert "!current.draftId && !ebayError && (retriesExhausted || !hasBothJson)" in background
    assert "workflow?.draftId || ebayError" in popup
    assert "openManualChatFallback" in popup
    assert "unfoldManualPrompts" in popup
    assert "copyStoredPrompt" in popup
    assert "assistantManual.open = true" in popup
    assert "lockManual" not in popup
    assert "busy && !needsManual" in popup
    assert "assistantManual.hidden = false" in popup
    assert 'openCategoryChatButton.disabled = !String(workflow.categoryPrompt || "").trim()' in popup
    assert "parseChatJson" in popup
    assert "attaching_image" in popup
    assert "Ajout de l'image produit" in popup
    assert "primaryImageUrl" in popup

    assert "active: true" in background
    assert "reuseTabId" in background
    assert "closeWhenDone" in background
    assert "listing-prompt" in background
    assert "descriptionTemplate: settings.descriptionTemplate" in background
    assert "needsPreparePublication" in background
    assert "resumePublicationIfNeeded" in popup
    assert "prepare-publication" in popup
    assert "X-Frame-Options" in background
    assert 'files: ["chatgpt_page.js"]' in background
    assert "temporary-chat=true" in background
    assert "tabs.remove" in background
    assert 'extractBestJson("", currentJobKind)' in page
    assert "including when it is equal to the pre-reload baseline" in page
    assert "CHATGPT_RECOVERED_JSON" in page
    assert 'message?.type === "CHATGPT_RECOVERED_JSON"' in background
    assert "handledByLiveWaiter" in background
    assert "scheduleResumeFromManualJson();" in popup
    storage_listener = popup.split("chrome.storage.onChanged.addListener", 1)[1].split(
        "function capturePageDom",
        1,
    )[0]
    assert '&& !next.lastErrorCode' in storage_listener
    assert "Échec de validation : ${workflow.lastError}" in popup

    assert 'div[data-message-author-role="assistant"]' in page
    assert '[data-markdown-text-style="assistant-message"]' in page
    assert '[data-markdown-text-style="assistant-message"][data-markdown-animated]' in page
    assert "JSON.parse(candidate)" in page
    assert 'indexOf("{")' in page
    assert 'lastIndexOf("}")' in page
    assert "stop-button" in page
    assert "#prompt-textarea" in page
    assert "#mobile-composer-prompt" in page
    assert "button[data-composer-submit]" in page
    assert 'form[action="/unauth-mweb/conversation"][data-logged-out]' in page
    assert 'textarea[placeholder*="ChatGPT" i]' in page
    assert 'contenteditable="plaintext-only"' in page
    assert 'document.querySelector("textarea")' in page
    assert "#composer-submit-button" in page
    assert "w3lineStartChatgptJob" in page
    assert "{ allowExistingPrompt = false } = {}" in page
    assert "if (!allowExistingPrompt || !promptAppearsInUserTurn(webPrompt))" in page
    assert "await fillPrompt(webPrompt);" in page
    assert "{ allowExistingPrompt: true }" in page
    assert "attachListingImage" in page
    assert "function chatgptAccountPlan" not in page
    assert "function shouldSkipListingImageUpload" not in page
    assert 'aiAssistant === "chatgpt_pro"' in background
    assert 'aiAssistant: stored.aiAssistant === "chatgpt_pro"' in background
    assert "compressedListingImage" in page
    assert "prepareListingImageInBackground" in background
    assert "new OffscreenCanvas" in background
    assert "canvas.convertToBlob" in background
    assert "imagePrepared: prepared.prepared" in background
    assert "payload.imagePrepared ? original" in page
    assert "CHATGPT_IMAGE_MAX_DIMENSION = 1600" in page
    assert 'canvas.toBlob(resolve, "image/jpeg", CHATGPT_IMAGE_JPEG_QUALITY)' in page
    assert "blob.size >= file.size" in page
    assert "FETCH_LISTING_IMAGE" in page
    assert "composerFileInput" in page
    assert "attaching_image" in page
    assert "w3lineStartChatgptJob" in background
    assert "FETCH_LISTING_IMAGE" in background
    assert "listingJobImageUrl" in background
    assert "primaryImageUrl" in background
    assert "imageUrl: listingPayload.primaryImageUrl" in background
    assert "previousRaw" in page
    assert "waitUntilIdle" in page
    assert "lastAssistantExtraction" in page
    assert "JSON_STABLE_MS" in page
    assert "JSON_STABLE_WHILE_GENERATING_MS = 5000" in page
    assert "stableTarget = generating" in page
    assert 'button[aria-label="Arrêter"]' in page
    assert '"stop response"' in page
    assert "INVALID_RESPONSE_STABLE_MS = 3000" in page
    assert "sawGenerationInProgress" in page
    assert "sawGenerationInProgress &&" in page
    assert "DOM_DIAGNOSTIC_EVENTS_PER_PROMPT = 30" in page
    assert "function diagnosticDomSnapshot" in page
    assert "assistantOuterHTML" in page
    assert "composerOuterHTML" in page
    assert 'recordDomDiagnostic("response_state_changed"' in page
    assert 'recordDomDiagnostic("json_extracted"' in page
    assert "chatgptDomDiagnosticReport" in page
    assert "function nativeTelemetrySnapshot" in page
    assert '"chatgptDomTelemetry"' in page
    assert "events.slice(-29)" in page
    assert "nativeEvent.failureDom" in page
    assert "if (!currentDomDiagnostic.diagnostic) return" in page
    assert "waitUntilIdle(30000)" in page
    assert "DOM_CHANGE_THROTTLE_MS = 600" in page
    assert "function observeDomChanges" in page
    assert "new MutationObserver" in page
    assert "attributeFilter" in page
    assert "const changes = observeDomChanges" in page
    assert "function lastAssistantTurn" in page
    assert "scrollConversationToBottom();" in page
    assert "await sleep(150);" not in page.split("async function waitForCompletion", 1)[1].split(
        "async function submitJsonRepair", 1
    )[0]
    assert "preparing_next" in background
    assert "preparing_next" in popup
    assert "pre code" in page
    assert "extractAssistantJson" in page
    assert "tryParseJsonObject" in page
    assert "isListingResponse" in page
    assert "isCategoryResponse" in page
    assert "parsed.title.trim()" in page
    assert "[w3line-chatgpt]" in page
    assert "selected_category_id" in page
    assert ".innerHTML" not in page
    assert "CHATGPT_JOB_EVENT" in page
    assert "sendJobMessage" in page
    assert "function consumePortDisconnectError" in page
    assert "consumePortDisconnectError(port);" in page
    assert "void chrome.runtime.lastError;" in page
    assert "void chrome.runtime.lastError;" in background
    assert "chunkSize" in page
    assert "submitComposer" in page
    assert 'form button[type="submit"]' in page
    assert 'new KeyboardEvent("keydown"' in page
    assert 'code: "prompt_not_accepted"' in page
    assert "async function submitPromptReliably" in page
    assert 'await report(port, "prompt_submit_retry"' in page
    assert "await submitPromptReliably(port, webPrompt);" in page
    assert 'error: "campaign paused before analysis"' in background
    assert "promptLooksInserted" in page
    assert "contenteditable='true'" in page
    assert "typeof globalThis.w3lineStartChatgptJob === \"function\") return" in page
    assert "typeof globalThis.w3lineStartChatgptJob === \"function\"" in background
    assert "w3lineResumeChatgptJob" in background
    assert "injectChatgptResume" in background
    assert "watchAndResumeChatgptTab" in background
    assert "CHATGPT_JOB_EVENT" in background
    assert "RETRIEVAL_TIMEOUT_MS = 240000" in background
    assert "RETRIEVAL_RETRY_COUNT = 4" in background
    assert "RETRIEVAL_RETRY_COUNT = 4" in page
    assert "awaitJsonWithRetries" in page
    assert "JSON_REPAIR_PROMPT" in page
    assert "function chatgptWebPrompt" in page
    assert "LISTING_CODE_BLOCK_INSTRUCTION" in page
    assert "CHATGPT WEB RENDERING REQUIREMENT:" in page
    assert "invalidJsonObject" not in page
    assert "Renvoie ce JSON valide" not in page
    assert "jsonRepairPrompt(currentJobKind, invalidRaw)" not in page
    assert "await fillPrompt(jsonRepairPrompt(currentJobKind));" in page
    assert "submitJsonRepair()" in page
    assert "submitJsonRepair(baseline)" not in page
    assert "pas de virgule finale" in page
    assert "JSON.parse" in page
    assert "JSON ChatGPT invalide." in page
    assert "JSON ChatGPT invalide." in background
    assert "!parsed || typeof parsed !== \"object\" || Array.isArray(parsed)" in background
    assert "applyWorkflowJson(kind, null, error.raw)" not in background
    assert "retrying" in popup
    assert "armRetrievalTimer" in background
    assert "reloadStalledChatgptStream" in background
    assert "armStalledStreamTimer" in background
    assert "stalledStreamRecoveryStarted" in background
    assert '.result-streaming.pulse' in background
    assert "await chrome.tabs.reload(tabId)" in background
    assert "if (!reloaded) await injectChatgptResume(tabId)" in background
    assert "Flux ChatGPT bloqué" in background
    assert "Timeout génération ChatGPT." not in background
    assert "GENERATION_TIMEOUT_MS" not in background
    assert "extra.submittedAt" in page
    assert "timeoutMs || 240000" in page
    assert "Connexion à l'onglet ChatGPT interrompue." not in background
    assert "completeAssistedDraftWithRetry" in background
    assert "LLM_RESPONSE_ATTEMPT_LIMIT = 6" in background
    assert "Cinq JSON mal formés" in background
    assert "return startChatgptJobOnce({ ...options, reuseTabId: tabId });" in background
    assert "attempt < LLM_RESPONSE_ATTEMPT_LIMIT" in background
    assert "listingValidationCorrectionPrompt" in background
    assert "validationCorrectionPrompt" in background
    assert "correctionPrompt" in background
    assert "correctionKind" in background
    assert "status: \"correcting\"" in background
    assert "closeWhenDone: false" in background
    assert "autoCorrectListingJson" in popup
    assert "autoCorrectChatJson" in popup
    assert "liveChatgptTabId" in popup
    assert "Relance du second prompt" in popup
    assert "Relance du premier prompt" in popup
    assert "correcting: \"Auto-correction du JSON ChatGPT…\"" in popup
    assert "START_CHATGPT_JOB" in popup
    assert "jsonMatchesJobKind" in page
    assert 'if (kind === "title") return isTitleResponse(parsed);' in page
    assert 'kind: titleOnly ? "title" : "listing"' in background
    assert 'kind === "listing" || kind === "title"' in background
    assert "TITLE_REPAIR_PROMPT" in page
    assert "LISTING_REPAIR_PROMPT" in page
    assert "CATEGORY_REPAIR_PROMPT" in page
    assert "symboles non indispensables" in page
    assert "currentJobKind" in page
    assert "if (previousRaw || kind) return null" in page
    assert "JSON catégorie au lieu des champs" in page
    assert "kind," in background.split("chatgptPendingJob:", 1)[1].split("}", 1)[0]
    assert "resolveReusableChatTabId" in background
    assert "localContractCorrectionPrompt" in background
    assert "localContractCorrectionPrompt" in popup
    assert "lastFocusedWindow" in background
    assert "lastFocusedWindow" in popup
    assert "not empty strings" in background
    assert "isNonRetryableAssistantError" in background
    assert "isNonRetryableAssistantError" in popup
    assert "error?.status !== 422" not in background
    assert "error?.status !== 422" not in popup
    assert "CHATGPT_BULK_BATCH_SIZE" not in background
    assert "function closeCompletedProductChatgpt" in background
    assert "function registerOwnedChatgptTab" in background
    assert "function closeOwnedChatgptTabs" in background
    assert "ownedChatgptTabs" in background
    assert "await closeOwnedChatgptTabs();" in background
    assert "await registerOwnedChatgptTab(tab.id, chatKey);" in background
    assert 'message?.type === "CLOSE_COMPLETED_PRODUCT_CHATGPT"' in background
    assert "await closeCompletedProductChatgpt();" in popup
    assert "chatBatchCount" in background
    assert "chatTabId" in background
    assert "STEP_AUTO_RETRY_LIMIT = 3" in popup
    assert "STEP_AUTO_RETRY_LIMIT = 3" in background
    assert "function isStepTimeoutError" in background
    assert 'step === "draft" && !isStepTimeoutError(error)' in background
    assert "function runStepWithRetries" in background
    assert "relance automatique" in popup
    assert "relance automatique" in background
    assert "resumeFromManualJsonFields" in popup
    assert "scheduleResumeFromManualJson" in popup
    assert "function syncStoredJsonResponse" in popup
    assert "manuallyEditedJsonFields" in popup
    assert "options.syncResponses !== false && !jsonResponseFieldFocused()" not in popup
    assert "validator(storedJson) || !input.value.trim()" in popup
    assert "retryCaptureStep" in popup
    assert "retryCategoryStep" in popup
    assert "retryListingStep" in popup
    assert "retryDraftStep" in popup
    assert "retryMissingAspects" in popup
    assert 'id="retryCapture"' in html
    assert 'id="retryCaptureStep"' in html
    assert 'id="retryCategoryStep"' in html
    assert 'id="retryListingStep"' in html
    assert 'id="retryDraftStep"' in html
    assert 'id="retryPublicationStep"' in html
    assert "Réessayer la collecte" in html
    assert "Relancer la catégorie" in html
    assert "Relancer les champs" in html
    assert "Relancer le brouillon" in html
    assert "Relancer la préparation" in html
    assert "fromStep" in popup
    assert "fromStep" in background
    assert "force: message.force === true" in background
    assert "isOperatorOnlyError" in popup
    assert "isOperatorOnlyError" in background
    popup_operator_errors = popup.split("function isOperatorOnlyError", 1)[1].split(
        "function isCategoryRefinement", 1
    )[0]
    background_operator_errors = background.split("function isOperatorOnlyError", 1)[1].split(
        "function isStepTimeoutError", 1
    )[0]
    for transient_code in (
        "image_upload_timeout",
        "composer_submit_unavailable",
        "prompt_not_accepted",
    ):
        assert transient_code not in popup_operator_errors
        assert transient_code not in background_operator_errors
    assert "generation_in_progress" not in popup_operator_errors
    assert "failed && !busy" in popup
    assert "const terminalFailed = failed && !busy" in popup
    assert "failed: terminalFailed" in popup
    assert "21920443" in popup
    assert "21920443" in background
    assert "categoryResponseInput.addEventListener(\"input\"" in popup
    assert "listingResponseInput.addEventListener(\"paste\"" in popup
    assert "isStuckPublishingError" in popup
    assert "cannot be created from status PUBLISHING" in popup
    assert "fee estimation must be completed before confirmation" in popup
    assert 'status === "VALIDATING" && stuckPublish' in popup
    assert "Reprise de la publication eBay" in popup
    assert "Reprendre la publication" in popup
    assert "isSkippableEbayPolicyError" in popup
    assert "21920300" in popup
    assert "Mis de côté (politique eBay)" in popup
    assert "Un collage valide devient prioritaire" in html
    assert 'id="categoryPrompt" rows="6" spellcheck="false" readonly' in html
    assert 'id="listingPrompt" rows="8" spellcheck="false" readonly' in html
    assert "waitForAttachmentReady" in page
    assert "&& !isGenerating()" in page
    assert "5 réponses LLM ont échoué" in popup
    assert "accepted: true" in background
    assert "Préparation ChatGPT lancée en arrière-plan" in popup
    assert "listener indicated an asynchronous response" in popup


def test_chatgpt_dom_v5_capture_is_supported_by_the_response_reader():
    capture = json.loads(
        (CHATGPT_DOM_V5_FIXTURE / "chatgpt-dom-v5-2026-10-03T08-17-21-895Z.json")
        .read_text(encoding="utf-8")
    )
    page = (EXTENSION / "chatgpt_page.js").read_text(encoding="utf-8")

    assert capture["version"] == "v5-thinking-aware"
    assert capture["generationCount"] == 3
    assert all(generation["jsonValid"] for generation in capture["generations"])
    for generation in capture["generations"]:
        assert json.loads(generation["finalText"])
        assert 'data-markdown-text-style="assistant-message"' in generation["finalHTML"]

    # The production reader must target the authoritative node evidenced by
    # the real capture, without parsing or repairing the surrounding HTML.
    assert page.count('[data-markdown-text-style="assistant-message"]') >= 3
    assert ".innerHTML" not in page


def test_chatgpt_json_extraction_handles_an_empty_conversation_at_startup():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required for the extension runtime regression test")
    source = (EXTENSION / "chatgpt_page.js").read_text(encoding="utf-8")
    prefix, marker, suffix = source.rpartition("})();")
    assert marker
    instrumented = (
        "globalThis.document = {querySelectorAll: () => [], querySelector: () => null};\n"
        + prefix
        + "globalThis.__emptyExtraction = extractBestJson('', '');\n"
        + marker
        + suffix
        + "\nif (globalThis.__emptyExtraction !== null) process.exit(2);\n"
    )
    result = subprocess.run(
        [node, "-e", instrumented],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_optimization_job_uses_existing_same_contract_response_as_baseline():
    page = (EXTENSION / "chatgpt_page.js").read_text(encoding="utf-8")

    assert 'const previousRaw = extractBestJson("", currentJobKind)?.raw' in page
    assert "|| lastAssistantExtraction()?.raw" in page


def test_optimization_aspects_contract_accepts_empty_or_title_only_changes():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required for the extension runtime regression test")
    source = (EXTENSION / "chatgpt_page.js").read_text(encoding="utf-8")
    prefix, marker, suffix = source.rpartition("})();")
    assert marker
    instrumented = (
        "globalThis.document = {querySelectorAll: () => [], querySelector: () => null};\n"
        + prefix
        + "const item = (id, changes) => ({ebayId:id, changes});\n"
        + "globalThis.__valid = jsonMatchesJobKind({items:["
          "item('1', {}), item('2', {title:'Titre'}), "
          "item('3', {aspects:{Produktart:['Kettenzug']}})]}, 'optimization_aspects');\n"
        + "globalThis.__invalid = jsonMatchesJobKind({items:["
          "item('1', {aspects:[]})]}, 'optimization_aspects');\n"
        + marker
        + suffix
        + "\nif (!globalThis.__valid || globalThis.__invalid) process.exit(2);\n"
    )
    result = subprocess.run(
        [node, "-e", instrumented], check=False, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr

    assert "OPTIMIZATION_ASPECTS_REPAIR_PROMPT" in source
    assert "changes peut rester vide" in source


def test_optimization_merge_preserves_first_pass_and_adds_only_second_pass_aspects():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required for the extension runtime regression test")
    background = (EXTENSION / "background.js").read_text(encoding="utf-8")
    function_source = "function mergeOptimizationPasses" + background.split(
        "function mergeOptimizationPasses", 1,
    )[1].split("function optimizationCoverageRepairPrompt", 1)[0]
    script = function_source + """
const first = {items:[
  {ebayId:'1', changes:{title:'Titre retenu', categoryId:'123'}},
  {ebayId:'2', changes:{}}
]};
const second = {items:[
  {ebayId:'1', changes:{aspects:{Produktart:['Kettenzug']}}},
  {ebayId:'2', changes:{}}
]};
const merged = mergeOptimizationPasses(first, second);
if (JSON.stringify(merged.items[0].changes) !== JSON.stringify({
  title:'Titre retenu', categoryId:'123', aspects:{Produktart:['Kettenzug']}
})) process.exit(2);
if (Object.keys(merged.items[1].changes).length !== 0) process.exit(3);
"""
    result = subprocess.run(
        [node, "-e", script], check=False, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "const mergedProposal = mergeOptimizationPasses(firstPass.json, secondPass.json);" in background
    assert "proposals: mergedProposal.items" in background


def test_chatgpt_title_job_accepts_only_the_minimal_title_contract():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is required for the extension runtime regression test")
    source = (EXTENSION / "chatgpt_page.js").read_text(encoding="utf-8")
    prefix, marker, suffix = source.rpartition("})();")
    assert marker
    instrumented = (
        "globalThis.document = {querySelectorAll: () => [], querySelector: () => null};\n"
        + prefix
        + "globalThis.__titleOk = jsonMatchesJobKind({title: 'Titre eBay'}, 'title');\n"
        + "globalThis.__titleExtraRejected = !jsonMatchesJobKind({title: 'Titre eBay', aspects: []}, 'title');\n"
        + marker
        + suffix
        + "\nif (!globalThis.__titleOk || !globalThis.__titleExtraRejected) process.exit(2);\n"
    )
    result = subprocess.run(
        [node, "-e", instrumented],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_chatgpt_image_upload_is_controlled_by_explicit_assistant_setting():
    background = (EXTENSION / "background.js").read_text(encoding="utf-8")
    page = (EXTENSION / "chatgpt_page.js").read_text(encoding="utf-8")

    start_job = background.split("async function startChatgptJob", 1)[1].split(
        "async function consumePendingChatgptJob",
        1,
    )[0]
    assert 'chrome.storage.local.get("aiAssistant")' in start_job
    assert 'aiAssistant === "chatgpt_pro"' in start_job
    assert '? listingJobImageUrl(kind, imageUrl, workflow)' in start_job
    assert 'report(port, "attaching_image")' in page
    assert "chatgptAccountPlan" not in page


def test_chatgpt_json_extraction_does_not_repair_invalid_json():
    page = (EXTENSION / "chatgpt_page.js").read_text(encoding="utf-8")
    extractor = page.split("function getLastAssistantJSON", 1)[1].split(
        "async function waitForComposer",
        1,
    )[0]

    assert "getLastAssistantJSON" in page
    assert "replace(" not in extractor
    assert ".innerHTML" not in page
