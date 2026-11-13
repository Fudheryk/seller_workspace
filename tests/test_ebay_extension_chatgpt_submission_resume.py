from pathlib import Path


EXTENSION = Path("projects/seller_workspace/browser_extensions/ebay_listing_capture")


def test_chatgpt_bridge_uses_visible_composer_and_send_button():
    page = (EXTENSION / "chatgpt_page.js").read_text(encoding="utf-8")

    assert "function isVisibleNode" in page
    assert "].filter(isVisibleNode)" in page
    assert "isEditableNode(root) && isVisibleNode(root)" in page


def test_unconfirmed_submission_is_resubmitted_after_chatgpt_navigation():
    page = (EXTENSION / "chatgpt_page.js").read_text(encoding="utf-8")

    assert "function promptAppearsInUserTurn" in page
    assert 'if (!allowExistingPrompt || !promptAppearsInUserTurn(webPrompt))' in page
    assert "const webPrompt = chatgptWebPrompt(prompt, currentJobKind);" in page
    assert 'job.phase === "submitting"' in page
    assert "await runChatgptJob(port, job.prompt" in page


def test_step_retry_exposes_cause_and_waits_before_reopening_chatgpt():
    background = (EXTENSION / "background.js").read_text(encoding="utf-8")

    assert "const STEP_RETRY_DEBUG_DELAY_MS = 5000" in background
    assert "assistantErrorSummary(error)" in background
    assert "Nouvelle tentative dans 5 s" in background
    assert "await sleep(STEP_RETRY_DEBUG_DELAY_MS)" in background
