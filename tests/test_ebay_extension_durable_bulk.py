from pathlib import Path


POPUP = Path("projects/seller_workspace/browser_extensions/ebay_listing_capture/popup.js")
MANIFEST = Path("projects/seller_workspace/browser_extensions/ebay_listing_capture/manifest.json")


def test_bulk_capture_uses_durable_server_jobs_and_continues_after_item_failure():
    javascript = POPUP.read_text(encoding="utf-8")

    assert '"/api/ebay/bulk-jobs"' in javascript
    assert "/api/ebay/bulk-job-items/${item.bulkItemId}/fail" in javascript
    assert 'decision.scope === "global"' in javascript
    assert 'item.status = disposition;' in javascript
    assert "await runCurrentCaptureQueueItem();" in javascript
    assert "startBulkHeartbeat(item)" in javascript
    assert "}, 30000);" in javascript
    assert "Date.now() - item.startedAt" in javascript
    assert "Erreur globale de persistance de la file" in javascript
    assert "captureQueue.requestId = requestId" in javascript
    assert "requestId: stored.captureQueue.requestId" in javascript
    assert "item.bulkReported = false;" in javascript
    assert "waitingForOperatorAfterLlm && !durableItem" in javascript
    assert 'failure.code = (' in javascript
    assert '"operator_action_required"' in javascript
    assert "captureQueue.chatTabId = null;" in javascript
    assert "await resetCaptureInputs();" in javascript
    assert "function workflowMatchesQueueItem" in javascript
    queue_sync = javascript.split("async function syncCaptureQueueWithWorkflow", 1)[1].split(
        "async function continueAfterExhaustedLlmRetries", 1
    )[0]
    assert "!workflowMatchesQueueItem(item)" in queue_sync
    assert queue_sync.index("!workflowMatchesQueueItem(item)") < queue_sync.index(
        "const reason = operatorInterventionReason();"
    )
    assert "function visibleCaptureQueuePosition" in javascript
    assert "if (!item)" in javascript
    assert "workflowMatchesQueueItem(item)" in javascript
    assert 'sourceUrl: submittedSourceUrl' in javascript
    assert 'joinActive: captureQueue.kind === "regenerate"' in javascript
    assert "Array.isArray(payload.job.items)" in javascript
    assert "Traitement attribué à une autre extension." in javascript
    assert 'job?.status === "running" && leasedCount' in javascript
    assert "en cours sur les autres extensions" in javascript
    assert "passage automatique à la campagne globale des titres" in javascript
    assert "await joinGlobalTitleCampaign();" in javascript


def test_failed_bulk_items_remain_operator_retriable():
    javascript = POPUP.read_text(encoding="utf-8")
    html = Path("projects/seller_workspace/browser_extensions/ebay_listing_capture/popup.html").read_text(encoding="utf-8")

    assert "/retry-failed" in javascript
    assert "/bulk-job-items/${item.bulkItemId}/retry" in javascript
    assert 'resumeBulkRegenerateButton.textContent = captureQueueCanRetryCurrentStep()' in javascript
    assert 'id="resumeBulkRegenerate"' in html
    assert "Relancer cette étape" in html
    assert "|| item.bulkReported" in javascript
    assert "Ignored stale bulk audit event after lease release" in javascript
    assert "lease is no longer owned by this worker" in javascript
    assert 'failed.status = "pending"' in javascript
    assert 'retry_wait: "Relance planifiée"' in javascript
    assert 'needs_action: "Action requise"' in javascript


def test_non_amazon_regeneration_terminal_errors_leave_the_current_item():
    javascript = POPUP.read_text(encoding="utf-8")
    reason = javascript.split("function operatorInterventionReason", 1)[1].split(
        "async function pauseCaptureQueueManually", 1
    )[0]

    assert 'chatgptJob?.status === "error"' in reason
    assert 'workflow?.publicationStatus === "FAILED"' in reason
    assert "workflow?.assistantNeedsManual" in reason
    assert 'workflow?.assistedChain === "running"' in reason
    assert 'workflow?.assistantNeedsManual !== true' in reason


def test_durable_bulk_extension_version():
    assert '"version": "0.13.173"' in MANIFEST.read_text(encoding="utf-8")


def test_new_capture_atomically_replaces_stale_chatgpt_state():
    javascript = POPUP.read_text(encoding="utf-8")
    replacement = javascript.split(
        "async function replaceWorkflowForCapturedProduct", 1
    )[1].split("function jsonResponseFieldFocused", 1)[0]

    assert "workflow = nextWorkflow;" in replacement
    assert "chatgptJob = null;" in replacement
    assert "assistantNeedsManual = false;" in replacement
    assert "listingAssistantWorkflow: workflow" in replacement
    assert "chatgptJob: null" in replacement
    assert "chatgptPendingJob: null" in replacement


def test_valid_json_survives_chatgpt_transport_timeout_without_manual_restart():
    javascript = POPUP.read_text(encoding="utf-8")
    recovery = javascript.split("if (hasBothJson)", 1)[1].split(
        "assistantNeedsManual = true", 1
    )[0]

    assert "assistantNeedsManual = false" in recovery
    assert "await createInternalDraft()" in recovery
    assert "unfoldManualPrompts()" not in recovery
