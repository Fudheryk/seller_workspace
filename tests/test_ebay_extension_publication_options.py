from pathlib import Path


EXTENSION = Path("projects/seller_workspace/browser_extensions/ebay_listing_capture")


def test_extension_exposes_persistent_publication_options():
    html = (EXTENSION / "popup.html").read_text(encoding="utf-8")
    javascript = (EXTENSION / "popup.js").read_text(encoding="utf-8")
    background = (EXTENSION / "background.js").read_text(encoding="utf-8")

    assert 'id="publicationMode"' in html
    assert 'id="aiAssistant"' in html
    assert '<option value="chatgpt_free">' in html
    assert '<option value="chatgpt_pro">' in html
    assert '<option value="deepseek" disabled>' in html
    assert '<option value="review">' in html
    assert '<option value="immediate" selected>' in html
    assert 'id="descriptionTemplate"' in html
    assert '<option value="none">' in html
    assert '<option value="story_v1">' in html
    assert '<option value="hero_v1">' in html
    assert '<option value="mosaic_v1">' in html
    assert '<option value="showcase_v1">' in html
    assert '<option value="vevor_supplier_v1">' in html
    assert '<option value="amazon_homely_v1">' in html
    assert 'id="openAfterPublication"' in html
    assert 'id="regenerateTitle"' in html
    assert 'id="regenerateCategory"' in html
    assert 'id="refreshRegenerationSupplier"' in html
    assert 'id="reviewRegenerationBeforeApply"' in html
    assert 'id="enableGeneralCampaign"' not in html
    assert 'id="autoConfirmZeroFees"' not in html
    assert 'id="developerMode"' not in html
    assert '<input id="openAfterPublication" type="checkbox" checked>' in html
    assert '<option value="immediate" selected>' in html
    assert 'id="resetCapture"' in html
    assert 'publicationMode.addEventListener("change"' in javascript
    assert 'aiAssistant.addEventListener("change"' in javascript
    assert 'openAfterPublication.addEventListener("change"' in javascript
    assert "persistPublicationOption({ publicationMode:" in javascript
    assert 'aiAssistant: aiAssistant.value === "chatgpt_pro"' in javascript
    assert "persistPublicationOption({ descriptionTemplate:" in javascript
    assert "persistPublicationOption({ openAfterPublication:" in javascript
    assert 'querySelector("#enableGeneralCampaign")' not in javascript
    assert 'querySelector("#autoConfirmZeroFees")' not in javascript
    assert "persistPublicationOption({ marketplaceId:" in javascript
    assert "resetCaptureInputs" in javascript
    assert "developerMode.checked" not in javascript
    assert "maybeAutoConfirmZeroFees" in javascript
    assert "regenerationOptionsFromUi" in javascript
    assert "optionsAtItemStart = regenerationOptionsFromUi()" in javascript
    assert "item.regenerationOptions = { ...optionsAtItemStart }" in javascript
    assert "startRegenerationFromStoredSource" in javascript
    assert "regenerationOptions: workflow.regenerationOptions" in javascript
    assert "workflow?.regenerationOptions?.humanReview !== false" in javascript
    assert 'assistantRequest(settings, workflow, "title-prompt")' in background
    assert "isTitleOnlyRegeneration" in background
    assert "estimatedFeesAreZero" in javascript
    assert "canAutoConfirmZeroFees" in javascript
    auto_confirm_fn = javascript.split("async function maybeAutoConfirmZeroFees", 1)[1].split(
        "async function confirmPublication",
        1,
    )[0]
    assert "canAutoConfirmZeroFees(workflow.feeEstimate)" in auto_confirm_fn
    assert 'source !== "eBay Inventory API getListingFees"' not in auto_confirm_fn
    queue_reason_fn = javascript.split("function operatorInterventionReason", 1)[1].split(
        "async function pauseCaptureQueue",
        1,
    )[0]
    assert "canAutoConfirmZeroFees(workflow.feeEstimate)" in queue_reason_fn
    assert "enableGeneralCampaign:" not in javascript
    assert "descriptionTemplate: normalizedDescriptionTemplate()" in javascript
    assert 'descriptionTemplate.addEventListener("change"' in javascript
    assert '"vevor_supplier_v1"' in javascript
    assert '"amazon_homely_v1"' in javascript
    assert '"taxonomyQuery"' in javascript.split("async function resetCaptureInputs", 1)[1].split("async function", 1)[0]


def test_extension_opens_revise_or_public_url_after_publication():
    javascript = (EXTENSION / "popup.js").read_text(encoding="utf-8")

    assert "published.reviseItemUrl" in javascript
    assert "published.publicListingUrl" in javascript
    assert "const openAfter = openAfterPublication.checked" in javascript
    assert "const openAfter = bulkPublishing ||" not in javascript
    assert 'captureQueue.kind === "regenerate"' in javascript
    assert "published.publicListingUrl," in javascript
    assert "canonicalPublishedListingUrl" in javascript
    assert "publicEbayListingUrl(marketplaceId, listingId)" in javascript
    assert "parseEbayListingUrl(candidateUrl)?.url" in javascript
    assert "openPublishedEbayListing(" in javascript
    assert "const requestedPublicationMode = workflowPublicationMode()" in javascript
    assert "published.publicationMode || requestedPublicationMode" in javascript
    assert "PUBLISH-LIVE-" in javascript
    assert "PUBLISH-OUT-OF-STOCK-" in javascript
    assert "campaignFailed" in javascript
    assert "await resetCaptureInputs()" in javascript.split("async function confirmPublication", 1)[1].split(
        "async function retryPublication", 1
    )[0]
    assert "continueAfterInternalDraft" in javascript
    assert "Brouillon eBay créé avec ses caractéristiques préremplies" in javascript
    create_fn = javascript.split("async function createInternalDraft", 1)[1].split(
        "async function pollPublicationProgress", 1
    )[0]
    assert "await continueAfterInternalDraft" in create_fn
    assert "await preparePublication" not in create_fn
    resume_fn = javascript.split("async function resumePublicationIfNeeded", 1)[1].split(
        "async function openCategoryChat", 1
    )[0]
    assert "await continueAfterInternalDraft" in resume_fn
    continue_fn = javascript.split("async function continueAfterInternalDraft", 1)[1].split(
        "async function finishInternalReviewDraft", 1
    )[0]
    assert "await createSellerItemDraft(draftId)" in continue_fn
    assert "const prepareReviewDraft" in continue_fn
    assert "await finishInternalReviewDraft" not in continue_fn
    assert "EBAY_PUBLICATION_RETRY_DELAYS_MS = [15000, 30000, 60000]" in javascript
    assert "await sleep(retryDelayMs)" in continue_fn
    assert "await sleep(800)" not in continue_fn
    assert "shop eBay integration is not validated" in javascript


def test_extension_confirms_publication_with_a_button_not_a_browser_dialog():
    html = (EXTENSION / "popup.html").read_text(encoding="utf-8")
    javascript = (EXTENSION / "popup.js").read_text(encoding="utf-8")
    confirm_fn = javascript.split("async function confirmPublication", 1)[1].split(
        "async function retryPublication",
        1,
    )[0]
    assert confirm_fn.count("workflowPublicationMode()") == 1
    assert "const effectivePublicationMode = published.publicationMode || requestedPublicationMode" in confirm_fn
    assert "const immediate = effectivePublicationMode === \"immediate\"" in confirm_fn

    assert 'id="confirmPublication"' in html
    assert "startPublicationStatusPolling" in javascript
    assert "resumePublicationIfNeeded" in javascript
    assert 'id="resumePublication"' in html
    assert "Continuer l'envoi vers Review" in html
    assert "Continuer l'estimation des frais eBay" in javascript
    assert "Valider et envoyer dans Review" in javascript
    assert "publicationNeedsResume" in javascript
    assert "resumePublicationButton" in javascript
    assert "En attente de l'estimation eBay…" in javascript
    assert "Confirmer la mise en ligne à stock nul" in javascript
    assert "Confirmer la régénération de l'annonce" in javascript
    assert "canConfirmPreparedFees" in javascript
    assert "listing_regeneration" in javascript
    assert "window.confirm" not in confirm_fn
    assert "confirm-publication" in confirm_fn
    assert "humanReviewConfirmation" in confirm_fn
    assert "humanInitiated" in confirm_fn
    assert confirm_fn.index("const regenerating = isListingRegeneration();") < confirm_fn.index(
        "...(regenerating && humanInitiated"
    )
    assert "required_aspect_missing" in javascript
    assert "missingAspects" in javascript
    assert "input.readOnly = true" in javascript
    assert "AUTO_CLOSEST_EBAY_VALUE" in javascript
    assert "correct-aspects" in javascript
    assert 'id="missingAspectsPanel"' in html
    assert "Valider les champs requis" in html
    assert "Champs remplis automatiquement par GPT" in html
    assert "requiredAspects" in javascript
    assert "currentValue" in javascript
    assert "byName.set(aspect.name" in javascript
    assert "AWAITING_ASPECTS" in javascript
    assert "assistantNeedsManual: true" in javascript
    assert "La référence fabricant (MPN) est du texte libre" in javascript
    assert "Remplissage automatique par GPT" in javascript
    assert "className = \"missing-aspect\"" in javascript
    assert "ebayVideoIds" in javascript
    assert "videoWarning" in javascript
    assert "Vidéo eBay jointe" in javascript
    assert "Reprise manuelle des prompts" in html
