from pathlib import Path


EXTENSION = Path("projects/seller_workspace/browser_extensions/ebay_listing_capture")


def _between(source: str, start: str, end: str) -> str:
    return source.split(start, 1)[1].split(end, 1)[0]


def test_same_item_chat_history_survives_validation_and_step_retries():
    background = (EXTENSION / "background.js").read_text(encoding="utf-8")

    assert "function workflowChatKey" in background
    assert "chatKey," in background
    assert "resolveSameItemChatTabId" in background
    assert "stored.chatgptJob?.chatKey !== expectedKey" in background

    completion = _between(
        background,
        "async function completeAssistedDraftWithRetry",
        "let assistedChainInFlight",
    )
    assert "resolveSameItemChatTabId(workflow, currentChatTabId)" in completion
    assert "closeChatgptTabsForRetry" not in completion
    assert "closeWhenDone: false" in completion
    assert 'requireWorkflow(expectedChatKey, "validation du brouillon")' in completion
    assert 'requireWorkflow(expectedChatKey, "correction du brouillon")' in completion
    workflow_guard = _between(background, "async function requireWorkflow", "function workflowChatKey")
    assert 'error.code = "cancelled"' in workflow_guard

    retry_loop = _between(
        background,
        "async function runStepWithRetries",
        "async function runChatgptAssistedChain",
    )
    assert "STEP_RETRY_DEBUG_DELAY_MS" in retry_loop
    assert "closeChatgptTabsForRetry" not in retry_loop

    exhausted = _between(
        background,
        'const retriesExhausted = ["step_retry_exhausted", "prompt_retry_exhausted"]',
        "const current = await getWorkflow()",
    )
    assert "if (retriesExhausted)" in exhausted
    assert 'tabId: failedTabId' in exhausted
    assert "closeChatgptTabsForRetry" not in exhausted
    chain = _between(
        background,
        "async function runChatgptAssistedChain",
        "async function overlaySyncState",
    )
    assert "retriesExhausted || !hasBothJson" in chain
    assert "The internal draft is not the end of the item workflow" in chain
    assert "await releaseChatTab(chatTabId, restoreTabId)" not in chain


def test_late_chatgpt_response_is_recovered_before_reporting_a_timeout():
    background = (EXTENSION / "background.js").read_text(encoding="utf-8")
    wait = _between(
        background,
        "function waitForPortResult",
        "async function injectChatgptResume",
    )

    assert "submissionRecoveryStarted" in wait
    assert 'status: "waiting"' in wait
    assert "await injectChatgptResume(tabId)" in wait
    assert "armRetrievalTimer({ reset: true })" in wait
    for status in ("waiting_composer", "attaching_image", "submitting"):
        assert f'"{status}"' in wait
    assert "Timeout soumission ChatGPT." not in wait


def test_popup_correction_never_closes_current_item_conversation():
    popup = (EXTENSION / "popup.js").read_text(encoding="utf-8")
    correction = _between(
        popup,
        "async function autoCorrectChatJson",
        "async function autoCorrectListingJson",
    )

    assert "const reuseTabId = await liveChatgptTabId()" in correction
    assert "closeWhenDone: false" in correction
    assert "closeWhenDone: !reuseTabId" not in correction
