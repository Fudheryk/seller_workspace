const DEFAULT_SERVER_URL = "https://w3line.pro:2590";

const serverUrl = document.querySelector("#serverUrl");
const shopId = document.querySelector("#shopId");
const shopToken = document.querySelector("#shopToken");
const marketplaceId = document.querySelector("#marketplaceId");
const marketplaceStatusOutput = document.querySelector("#marketplaceStatus");
const publicationMode = document.querySelector("#publicationMode");
const aiAssistant = document.querySelector("#aiAssistant");
const publicationModeHelp = document.querySelector("#publicationModeHelp");
const descriptionTemplate = document.querySelector("#descriptionTemplate");
const descriptionTemplateHelp = document.querySelector("#descriptionTemplateHelp");
const openAfterPublication = document.querySelector("#openAfterPublication");
const taxonomyQuery = document.querySelector("#taxonomyQuery");
const resetCaptureButton = document.querySelector("#resetCapture");
const retryCaptureButton = document.querySelector("#retryCapture");
const saveButton = document.querySelector("#save");
const disconnectButton = document.querySelector("#disconnect");
const connectionPanel = document.querySelector("#connectionPanel");
const workspacePanel = document.querySelector("#workspacePanel");
const connectedShopLabel = document.querySelector("#connectedShopLabel");
const captureButton = document.querySelector("#capture");
const bulkCaptureUrls = document.querySelector("#bulkCaptureUrls");
const startBulkCaptureButton = document.querySelector("#startBulkCapture");
const pauseBulkCaptureButton = document.querySelector("#pauseBulkCapture");
const resumeBulkCaptureButton = document.querySelector("#resumeBulkCapture");
const skipBulkCaptureButton = document.querySelector("#skipBulkCapture");
const clearBulkCaptureButton = document.querySelector("#clearBulkCapture");
const bulkCaptureProgress = document.querySelector("#bulkCaptureProgress");
const bulkCaptureList = document.querySelector("#bulkCaptureList");
const supplierGuardWarning = document.querySelector("#supplierGuardWarning");
const supplierGuardReason = document.querySelector("#supplierGuardReason");
const confirmSupplierReadd = document.querySelector("#confirmSupplierReadd");
const regenerateListingUrl = document.querySelector("#regenerateListingUrl");
const regenerateListingButton = document.querySelector("#regenerateListing");
const regenerateListingProgress = document.querySelector("#regenerateListingProgress");
const regenerateTitle = document.querySelector("#regenerateTitle");
const regenerateCategory = document.querySelector("#regenerateCategory");
const regenerateDescription = document.querySelector("#regenerateDescription");
const refreshRegenerationSupplier = document.querySelector("#refreshRegenerationSupplier");
const reviewRegenerationBeforeApply = document.querySelector("#reviewRegenerationBeforeApply");
const regenerationOptionsHelp = document.querySelector("#regenerationOptionsHelp");
const bulkRegenerateCount = document.querySelector("#bulkRegenerateCount");
const previewBulkRegenerateButton = document.querySelector("#previewBulkRegenerate");
const startBulkRegenerateButton = document.querySelector("#startBulkRegenerate");
const startDomDiagnosticButton = document.querySelector("#startDomDiagnostic");
const downloadDomDiagnosticButton = document.querySelector("#downloadDomDiagnostic");
const domDiagnosticCount = document.querySelector("#domDiagnosticCount");
const pauseBulkRegenerateButton = document.querySelector("#pauseBulkRegenerate");
const resumeBulkRegenerateButton = document.querySelector("#resumeBulkRegenerate");
const bulkRegeneratePreview = document.querySelector("#bulkRegeneratePreview");
const listingRegenerationDetails = document.querySelector("#listingRegeneration");
const listingOptimizationDetailsPanel = document.querySelector("#listingOptimization");
const optimizationCategoriesPerLot = document.querySelector("#optimizationCategoriesPerLot");
const optimizationListingsPerPrompt = document.querySelector("#optimizationListingsPerPrompt");
const startListingOptimizationButton = document.querySelector("#startListingOptimization");
const refreshListingOptimizationButton = document.querySelector("#refreshListingOptimization");
const pauseListingOptimizationButton = document.querySelector("#pauseListingOptimization");
const listingOptimizationProgress = document.querySelector("#listingOptimizationProgress");
const listingOptimizationDetails = document.querySelector("#listingOptimizationDetails");
const listingOptimizationReview = document.querySelector("#listingOptimizationReview");
const loadListingOptimizationReviewButton = document.querySelector("#loadListingOptimizationReview");
const approveListingOptimizationButton = document.querySelector("#approveListingOptimization");
const rejectListingOptimizationButton = document.querySelector("#rejectListingOptimization");
const listingOptimizationProposals = document.querySelector("#listingOptimizationProposals");
const statusOutput = document.querySelector("#status");
const supportedProvidersOutput = document.querySelector("#supportedProviders");
const assistantWorkflow = document.querySelector("#assistantWorkflow");
const workflowIdentity = document.querySelector("#workflowIdentity");
const assistantAutoProgress = document.querySelector("#assistantAutoProgress");
const resumePublicationButton = document.querySelector("#resumePublication");
const assistantStepList = document.querySelector("#assistantStepList");
const retryCaptureStepButton = document.querySelector("#retryCaptureStep");
const retryCategoryStepButton = document.querySelector("#retryCategoryStep");
const categoryStepTitle = document.querySelector("#categoryStepTitle");
const categoryResponseLabel = document.querySelector("#categoryResponseLabel");
const retryListingStepButton = document.querySelector("#retryListingStep");
const listingStepTitle = document.querySelector("#listingStepTitle");
const listingResponseLabel = document.querySelector("#listingResponseLabel");
const retryDraftStepButton = document.querySelector("#retryDraftStep");
const retryMissingAspectsButton = document.querySelector("#retryMissingAspects");
const retryPublicationStepButton = document.querySelector("#retryPublicationStep");
const assistantManual = document.querySelector("#assistantManual");
const categoryPromptInput = document.querySelector("#categoryPrompt");
const openCategoryChatButton = document.querySelector("#openCategoryChat");
const categoryChatProgress = document.querySelector("#categoryChatProgress");
const categoryResponseInput = document.querySelector("#categoryResponse");
const listingPromptInput = document.querySelector("#listingPrompt");
const openListingChatButton = document.querySelector("#openListingChat");
const listingChatProgress = document.querySelector("#listingChatProgress");
const listingResponseInput = document.querySelector("#listingResponse");
const createDraftButton = document.querySelector("#createDraft");
const publicationWorkflow = document.querySelector("#publicationWorkflow");
const publicationProgress = document.querySelector("#publicationProgress");
const missingAspectsPanel = document.querySelector("#missingAspectsPanel");
const missingAspectsFields = document.querySelector("#missingAspectsFields");
const submitMissingAspectsButton = document.querySelector("#submitMissingAspects");
const feeEstimateOutput = document.querySelector("#feeEstimate");
const confirmPublicationButton = document.querySelector("#confirmPublication");
const retryPublicationButton = document.querySelector("#retryPublication");
const publishedItemLink = document.querySelector("#publishedItemLink");
const publicationSafetyText = document.querySelector("#publicationSafetyText");
const shopOverview = document.querySelector("#shopOverview");
const shopModeOutput = document.querySelector("#shopMode");
const shopProductsOutput = document.querySelector("#shopProducts");
const shopDraftsOutput = document.querySelector("#shopDrafts");
const refreshShopOverviewButton = document.querySelector("#refreshShopOverview");
const manualCsvImport = document.querySelector("#manualCsvImport");
const manualImportMarketplace = document.querySelector("#manualImportMarketplace");
const manualListingFile = document.querySelector("#manualListingFile");
const importManualListingsButton = document.querySelector("#importManualListings");
const sourceAssociation = document.querySelector("#sourceAssociation");
const existingListing = document.querySelector("#existingListing");
const previewAssociationButton = document.querySelector("#previewAssociation");
const associationPreviewOutput = document.querySelector("#associationPreview");
const confirmAssociationButton = document.querySelector("#confirmAssociation");
const associationProgress = document.querySelector("#associationProgress");
let sourceProviders = [];
let workflow = null;
let associationPreview = null;
let associationTrackingEbayId = null;
let associationStatusTimer = null;
let listingOptimizationState = null;
let preferredMarketplaceId = "EBAY_FR";
let marketplaceRequestSequence = 0;
let chatgptJob = null;
let assistantChainRunning = false;
let assistantNeedsManual = false;
let publicationStatusTimer = null;
let preparePublicationRunning = false;
let autoConfirmRunning = false;
const manuallyEditedJsonFields = new WeakSet();
const pendingManualJsonKinds = new Set();
let captureQueue = {
  items: [],
  index: 0,
  running: false,
  paused: false,
  pauseReason: "",
  kind: "capture",
  tabId: null,
  chatTabId: null,
  chatBatchCount: 0,
};
let bulkFailureInFlight = false;
let bulkRetryTimer = null;
let bulkHeartbeatTimer = null;
let bulkQueueRunInFlight = false;
let bulkQueueRunRequested = false;
let queueResumeInFlight = false;
const TAB_LOAD_TIMEOUT_MS = 45000;
const TAB_LOAD_RETRY_COUNT = 2;
const PRODUCT_MEDIA_RETRY_COUNT = 3;
const CAPTURE_AUTO_RETRY_COUNT = 3;
const STEP_AUTO_RETRY_LIMIT = 3;
const EBAY_PUBLICATION_RETRY_DELAYS_MS = [15000, 30000, 60000];
const ASSISTANT_REQUEST_TIMEOUT_MS = 240000;
const CHATGPT_BULK_BATCH_SIZE = 10;
const MAX_BULK_CAPTURE = 500;
const MAX_BULK_REGENERATE = 50;
const USER_PAUSE_REASON = "File mise en pause.";
let jsonResumeTimer = null;
let jsonResumeInFlight = false;
let lastAutoResumedCategory = "";
let lastAutoResumedListing = "";
let stepAutoRetries = {
  capture: 0,
  category: 0,
  listing: 0,
  draft: 0,
  publication: 0,
};

function resetStepAutoRetries() {
  stepAutoRetries = {
    capture: 0,
    category: 0,
    listing: 0,
    draft: 0,
    publication: 0,
  };
  lastAutoResumedCategory = "";
  lastAutoResumedListing = "";
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

const CHATGPT_JOB_LABELS = {
  opening: "Ouverture de ChatGPT…",
  preparing_next: "Préparation du second prompt…",
  waiting_composer: "Attente de la zone de prompt…",
  attaching_image: "Ajout de l'image produit…",
  submitting: "Soumission du prompt…",
  waiting: "Génération en cours…",
  retrying: "JSON invalide, nouvelle tentative…",
  step_retrying: "Relance automatique de l'étape…",
  correcting: "Auto-correction du JSON ChatGPT…",
  manual_override: "JSON opérateur appliqué, reprise automatique…",
  extracting: "Extraction du JSON…",
  done: "JSON récupéré.",
  needs_login: "Connectez-vous à ChatGPT dans l'onglet ouvert, puis relancez.",
};

function showStatus(message, kind = "info") {
  statusOutput.textContent = message;
  statusOutput.dataset.kind = kind;
}

const OPTIMIZATION_PHASE_LABELS = {
  syncing: "Synchronisation des annonces depuis eBay…",
  claiming: "Recherche du prochain paquet…",
  category: "Analyse des titres et catégories dans ChatGPT…",
  aspects: "Chargement puis analyse des champs de la catégorie retenue…",
  submitting: "Validation et enregistrement des propositions…",
  waiting_workers: "Les paquets restants sont actuellement traités par d’autres extensions.",
  paused: "Campagne mise en pause sur cette extension.",
  review: "Analyse terminée : propositions en attente de relecture.",
  error: "Traitement interrompu.",
};

function renderListingOptimization() {
  if (!listingOptimizationProgress || !listingOptimizationDetails) return;
  const state = listingOptimizationState || {};
  const campaign = state.campaign || {};
  const phase = OPTIMIZATION_PHASE_LABELS[state.phase] || "Aucune campagne chargée.";
  const progress = Number(campaign.progressPercent);
  const progressText = Number.isFinite(progress) ? ` · ${progress.toFixed(1)} %` : "";
  listingOptimizationProgress.textContent = state.error
    ? `${phase} ${state.error}`
    : `${phase}${progressText}`;
  listingOptimizationProgress.dataset.kind = state.error ? "error" : "info";
  listingOptimizationDetails.replaceChildren();
  const rows = [];
  if (campaign.id) rows.push(`Campagne #${campaign.id} · Shop #${campaign.shopId}`);
  if (campaign.totalListings != null) {
    rows.push(
      `${campaign.totalListings} annonce(s) · ${campaign.totalCategories} catégorie(s) · ` +
      `${campaign.reviewedPromptBatches || 0}/${campaign.totalPromptBatches || 0} paquet(s) relu(s)`,
    );
  }
  if (campaign.selectionStats) {
    const stats = campaign.selectionStats;
    rows.push(
      `Périmètre ${campaign.mode || "full"} : ${stats.NEW || 0} nouveau(x), ` +
      `${stats.CHANGED || 0} modifié(s), ${stats.RETRYABLE || 0} à reprendre, ` +
      `${stats.STALE || 0} périmé(s)` +
      (stats.STALE_DEFERRED ? `, ${stats.STALE_DEFERRED} différé(s)` : "") +
      (stats.BLOCKED ? `, ${stats.BLOCKED} bloqué(s)` : ""),
    );
  }
  if (state.currentBatch) {
    rows.push(
      `${state.currentBatch.marketplaceId} · catégorie ${state.currentBatch.categoryId} · ` +
      `lot ${state.currentBatch.macroLot}, paquet ${state.currentBatch.chunkOrdinal} · ` +
      `${state.currentBatch.items?.length || 0} annonce(s)`,
    );
  }
  if (state.modelName || campaign.modelName) {
    rows.push(`Agent : ${state.modelName || campaign.modelName}`);
  }
  if (campaign.auditInteractionCounts) {
    const audit = campaign.auditInteractionCounts;
    rows.push(
      `Audit GPT : ${audit.succeeded || 0} interaction(s) complète(s), ` +
      `${audit.error || 0} en erreur, ${audit.running || 0} en cours`,
    );
  }
  for (const value of rows) {
    const item = document.createElement("li");
    item.textContent = value;
    listingOptimizationDetails.append(item);
  }
  if (startListingOptimizationButton) {
    startListingOptimizationButton.disabled = Boolean(state.running);
    startListingOptimizationButton.textContent = campaign.id
      ? "Reprendre / rejoindre"
      : "Démarrer / rejoindre";
  }
  if (pauseListingOptimizationButton) {
    pauseListingOptimizationButton.hidden = !state.running;
  }
  if (listingOptimizationReview) {
    listingOptimizationReview.hidden = !campaign.id || campaign.status !== "review";
  }
}

function selectedOptimizationProposalIds() {
  return [...(listingOptimizationProposals?.querySelectorAll("input[type=checkbox]:checked") || [])]
    .map((input) => input.value);
}

function updateOptimizationReviewButtons() {
  const disabled = selectedOptimizationProposalIds().length === 0;
  if (approveListingOptimizationButton) approveListingOptimizationButton.disabled = disabled;
  if (rejectListingOptimizationButton) rejectListingOptimizationButton.disabled = disabled;
}

function renderOptimizationProposals(items) {
  if (!listingOptimizationProposals) return;
  listingOptimizationProposals.replaceChildren();
  for (const proposal of items) {
    const changes = proposal.changes || {};
    const validation = proposal.validation || {};
    const row = document.createElement("label");
    row.className = "association-card";
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.value = proposal.ebayId;
    checkbox.disabled = Array.isArray(validation.blockingErrors) && validation.blockingErrors.length > 0;
    checkbox.addEventListener("change", updateOptimizationReviewButtons);
    const text = document.createElement("span");
    const parts = [
      `${proposal.marketplaceId} · ${proposal.ebayId}`,
      changes.title ? `Titre : ${proposal.source.title} → ${changes.title}` : "Titre conservé",
      changes.categoryId
        ? `Catégorie : ${proposal.source.categoryId} → ${changes.categoryId}`
        : "Catégorie conservée",
      changes.aspects ? `${Object.keys(changes.aspects).length} champ(s) modifié(s)` : "Champs conservés",
    ];
    if (checkbox.disabled) {
      parts.push(`Bloqué : ${(validation.blockingErrors || []).join(", ")}`);
    }
    text.textContent = parts.join("\n");
    row.append(checkbox, text);
    listingOptimizationProposals.append(row);
  }
  updateOptimizationReviewButtons();
}

async function loadOptimizationProposals() {
  const credentials = marketplaceCredentials();
  const campaignId = listingOptimizationState?.campaign?.id;
  if (!credentials || !campaignId) throw new Error("Aucune campagne à relire.");
  const response = await fetch(
    `${credentials.serverUrl}/api/ebay/listing-optimization-campaigns/${campaignId}` +
      `/proposals?shopId=${credentials.shopId}&status=proposed&limit=500`,
    { headers: { Authorization: `Bearer ${credentials.shopToken}` } },
  );
  const payload = await response.json().catch(() => ({}));
  if (!response.ok || payload.ok === false) {
    throw new Error(payload.error || `Erreur serveur HTTP ${response.status}`);
  }
  renderOptimizationProposals(payload.review?.items || []);
}

async function reviewOptimizationSelection(action) {
  const credentials = marketplaceCredentials();
  const campaignId = listingOptimizationState?.campaign?.id;
  const ebayIds = selectedOptimizationProposalIds();
  if (!credentials || !campaignId || !ebayIds.length) return;
  const response = await fetch(
    `${credentials.serverUrl}/api/ebay/listing-optimization-campaigns/${campaignId}/${action}`,
    {
      method: "POST",
      headers: {
        Authorization: `Bearer ${credentials.shopToken}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ shopId: credentials.shopId, ebayIds }),
    },
  );
  const payload = await response.json().catch(() => ({}));
  if (!response.ok || payload.ok === false) {
    throw new Error(payload.error || `Erreur serveur HTTP ${response.status}`);
  }
  listingOptimizationState = {
    ...(listingOptimizationState || {}),
    campaign: payload.campaign,
  };
  await chrome.storage.local.set({ listingOptimizationState });
  await loadOptimizationProposals();
  renderListingOptimization();
}

async function loadListingOptimizationState() {
  const stored = await chrome.storage.local.get([
    "listingOptimizationState",
    "listingOptimizationSettings",
  ]);
  listingOptimizationState = stored.listingOptimizationState || null;
  const settings = stored.listingOptimizationSettings || {};
  if (optimizationCategoriesPerLot) {
    optimizationCategoriesPerLot.value = String(Number(settings.categoriesPerLot) || 10);
  }
  if (optimizationListingsPerPrompt) {
    optimizationListingsPerPrompt.value = String(Number(settings.listingsPerPrompt) || 10);
  }
  if (listingOptimizationState?.running) {
    const runtimeState = await chrome.runtime.sendMessage({
      type: "GET_LISTING_OPTIMIZATION_RUN_STATE",
    }).catch(() => null);
    if (runtimeState?.ok && !runtimeState.active) {
      listingOptimizationState = {
        ...listingOptimizationState,
        running: false,
        paused: true,
        phase: "error",
        error: "Le processus précédent a été interrompu. Vous pouvez le relancer.",
      };
      await chrome.storage.local.set({ listingOptimizationState });
    }
  }
  renderListingOptimization();
}

async function refreshListingOptimization() {
  const credentials = marketplaceCredentials();
  if (!credentials) return;
  const response = await fetch(
    `${credentials.serverUrl}/api/ebay/listing-optimization-campaign?shopId=${credentials.shopId}`,
    { headers: { Authorization: `Bearer ${credentials.shopToken}` } },
  );
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload.error || `Erreur serveur HTTP ${response.status}`);
  const runtimeState = await chrome.runtime.sendMessage({
    type: "GET_LISTING_OPTIMIZATION_RUN_STATE",
  }).catch(() => null);
  const active = Boolean(runtimeState?.ok && runtimeState.active);
  const campaign = payload.campaign || null;
  const wasRunning = Boolean(listingOptimizationState?.running);
  listingOptimizationState = {
    ...(listingOptimizationState || {}),
    campaign,
    running: active,
    ...(!active && wasRunning
      ? {
          paused: true,
          phase: "error",
          error: campaign
            ? "Le worker précédent a été interrompu. Cliquez sur Reprendre / rejoindre."
            : "Le démarrage précédent a échoué. Cliquez sur Démarrer / rejoindre.",
        }
      : {}),
  };
  await chrome.storage.local.set({ listingOptimizationState });
  renderListingOptimization();
}

async function startListingOptimization() {
  const credentials = marketplaceCredentials();
  if (!credentials) throw new Error("Connectez d’abord le shop.");
  const modelName = aiAssistant?.value === "chatgpt_pro"
    ? "ChatGPT Pro (modèle non exposé)"
    : "ChatGPT Free (modèle non exposé)";
  const categoriesPerLot = Math.max(1, Math.min(25, Number(optimizationCategoriesPerLot?.value) || 10));
  const listingsPerPrompt = Math.max(1, Math.min(20, Number(optimizationListingsPerPrompt?.value) || 10));
  await chrome.storage.local.set({
    listingOptimizationSettings: { categoriesPerLot, listingsPerPrompt },
  });
  listingOptimizationState = {
    ...(listingOptimizationState || {}),
    running: true,
    paused: false,
    phase: "syncing",
    error: null,
  };
  await chrome.storage.local.set({ listingOptimizationState });
  renderListingOptimization();
  try {
    // Keep the potentially long eBay synchronization attached to the side panel.
    // A Manifest V3 service worker may be evicted while this request is pending.
    const startResponse = await fetch(
      `${credentials.serverUrl}/api/ebay/listing-optimization-campaign/start`,
      {
        method: "POST",
        headers: {
          Authorization: `Bearer ${credentials.shopToken}`,
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          shopId: credentials.shopId,
          modelName,
          categoriesPerLot,
          listingsPerPrompt,
        }),
      },
    );
    const started = await startResponse.json().catch(() => ({}));
    if (!startResponse.ok || started.ok === false) {
      throw new Error(started.error || `Erreur serveur HTTP ${startResponse.status}`);
    }
    if (!started.campaign && (started.catalogUpToDate || started.catalogBlocked)) {
      listingOptimizationState = {
        ...(listingOptimizationState || {}),
        running: false,
        paused: false,
        phase: "review",
        error: null,
        campaign: null,
        plan: started.plan || null,
        synchronization: started.synchronization || null,
      };
      await chrome.storage.local.set({ listingOptimizationState });
      renderListingOptimization();
      showStatus(
        started.catalogUpToDate
          ? "Catalogue à jour : aucune annonce à analyser."
          : `${started.plan?.blockedCount || 0} annonce(s) bloquée(s), aucune relance utile avec cette version.`,
        started.catalogUpToDate ? "success" : "error",
      );
      return;
    }
    if (!started.campaign?.id) {
      throw new Error("Le serveur n’a retourné ni campagne ni état de catalogue à jour.");
    }
    listingOptimizationState = {
      ...(listingOptimizationState || {}),
      campaignId: started.campaign.id,
      campaign: started.campaign,
      phase: "claiming",
      synchronization: started.synchronization || null,
    };
    await chrome.storage.local.set({ listingOptimizationState });
    renderListingOptimization();
    const response = await chrome.runtime.sendMessage({
      type: "RUN_LISTING_OPTIMIZATION_CAMPAIGN",
      options: {
        categoriesPerLot,
        listingsPerPrompt,
        campaignId: started.campaign.id,
      },
    });
    if (!response?.ok) throw new Error(response?.error || "Démarrage impossible.");
  } catch (error) {
    listingOptimizationState = {
      ...(listingOptimizationState || {}),
      running: false,
      paused: true,
      phase: "error",
      error: error instanceof Error ? error.message : String(error),
    };
    await chrome.storage.local.set({ listingOptimizationState });
    renderListingOptimization();
    throw error;
  }
}

async function pauseListingOptimization() {
  const response = await chrome.runtime.sendMessage({
    type: "PAUSE_LISTING_OPTIMIZATION_CAMPAIGN",
  });
  if (!response?.ok) throw new Error(response?.error || "Pause impossible.");
}

async function persistPublicationOption(values) {
  await chrome.storage.local.set(values);
}

function estimatedFeesAreZero(feeEstimate) {
  const value = Number(feeEstimate?.total?.value);
  return Number.isFinite(value) && value === 0;
}

function regenerationOptionsFromUi() {
  const reevaluateCategory = Boolean(regenerateCategory?.checked);
  const descriptionOnly = Boolean(
    regenerateDescription?.checked
    && regenerateTitle?.checked === false
    && !reevaluateCategory
  );
  return {
    optimizeTitle: regenerateTitle?.checked !== false,
    reevaluateCategory,
    regenerateDescription: Boolean(regenerateDescription?.checked),
    refreshSupplier: Boolean(refreshRegenerationSupplier?.checked),
    humanReview: descriptionOnly
      ? false
      : reevaluateCategory || reviewRegenerationBeforeApply?.checked !== false,
  };
}

function isDescriptionOnlyRegeneration(options) {
  return Boolean(
    options?.regenerateDescription
    && !options?.optimizeTitle
    && !options?.reevaluateCategory
  );
}

async function restoreSupplierDescriptionWithoutAi({ ebayId, productDraftId }) {
  const credentials = marketplaceCredentials();
  if (!credentials) throw new Error("Connectez d'abord le shop.");
  showStatus("Reconstruction du HTML fournisseur sans IA…");
  const response = await fetch(
    `${credentials.serverUrl}/api/ebay/listing-regeneration/restore-description`,
    {
      method: "POST",
      headers: {
        Authorization: `Bearer ${credentials.shopToken}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        shopId: credentials.shopId,
        ebayId: String(ebayId || ""),
        productDraftId: Number(productDraftId),
      }),
    },
  );
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(payload.error || `Erreur serveur HTTP ${response.status}`);
  }
  if (payload.aiUsed !== false) {
    throw new Error("Le serveur n'a pas confirmé le traitement sans IA.");
  }
  return payload;
}

async function completeSupplierDescriptionRestoration(restored) {
  const bulkRunning = captureQueue.running;
  if (openAfterPublication?.checked) {
    await openPublishedEbayListing(
      restored.marketplaceId,
      restored.ebayId,
      restored.publicListingUrl,
      { active: !bulkRunning },
    );
  }
  const summary = `Description HTML fournisseur restaurée sans IA (${restored.template}).`;
  await resetCaptureInputs();
  if (bulkRunning) await advanceCaptureQueue("done", summary);
  else showStatus(summary, "success");
}

function renderRegenerationOptions() {
  if (reviewRegenerationBeforeApply) {
    const descriptionOnly = Boolean(
      regenerateDescription?.checked
      && regenerateTitle?.checked === false
      && !regenerateCategory?.checked
    );
    if (regenerateCategory?.checked) reviewRegenerationBeforeApply.checked = true;
    if (descriptionOnly) reviewRegenerationBeforeApply.checked = false;
    reviewRegenerationBeforeApply.disabled = Boolean(
      regenerateCategory?.checked || descriptionOnly
    );
  }
  if (!regenerationOptionsHelp) return;
  const options = regenerationOptionsFromUi();
  const scope = options.optimizeTitle && options.reevaluateCategory
    && options.regenerateDescription && options.refreshSupplier
    ? "Régénération complète : titre, catégorie, champs, description et photos."
    : [
      options.optimizeTitle ? "titre" : "",
      options.reevaluateCategory ? "catégorie et champs" : "",
      options.regenerateDescription ? "description fournisseur uniquement" : "",
      options.refreshSupplier ? "actualisation fournisseur" : "",
    ].filter(Boolean).join(" · ");
  regenerationOptionsHelp.textContent = scope
    ? `${scope}${isDescriptionOnlyRegeneration(options)
      ? " Sans IA, application automatique après reconstruction et validation serveur."
      : options.humanReview
        ? " Validation humaine avant application."
        : " Application automatique après validation serveur."}`
    : "Cochez au moins un élément à traiter.";
}

async function persistRegenerationOptions() {
  renderRegenerationOptions();
  await chrome.storage.local.set({ regenerationOptions: regenerationOptionsFromUi() });
}

function isListingRegeneration() {
  return Boolean(
    workflow?.regenerateEbayId
    || workflow?.purpose === "regenerate"
    || workflow?.feeEstimate?.source === "listing_regeneration"
  );
}

function isCaptureQueueRegenerate() {
  return captureQueue.kind === "regenerate"
    || Boolean(captureQueue.items[captureQueue.index]?.ebayId)
    || isListingRegeneration();
}

function captureQueueItemLabel(item) {
  if (!item) return "";
  if (item.ebayId) {
    return `${item.listingTitle || item.ebayId} · ${item.url}`;
  }
  return item.url || "";
}

function emptyCaptureQueueState(extra = {}) {
  return {
    items: extra.items || [],
    index: extra.index || 0,
    running: Boolean(extra.running),
    paused: Boolean(extra.paused),
    pauseReason: extra.pauseReason || "",
    kind: ["regenerate", "dom_diagnostic"].includes(extra.kind) ? extra.kind : "capture",
    tabId: extra.tabId ?? null,
    chatTabId: extra.chatTabId ?? null,
    chatBatchCount: Number(extra.chatBatchCount) || 0,
    jobId: Number(extra.jobId) || null,
    workerId: extra.workerId || "",
    nextRetryAt: Number(extra.nextRetryAt) || null,
    requestId: extra.requestId || "",
    campaignType: extra.campaignType || "",
    campaignSummary: extra.campaignSummary && typeof extra.campaignSummary === "object"
      ? { ...extra.campaignSummary }
      : null,
  };
}

function updateCampaignSummary(job) {
  if (!job || typeof job !== "object") return;
  if (job.campaignType) captureQueue.campaignType = job.campaignType;
  if (captureQueue.campaignType) {
    captureQueue.campaignSummary = {
      id: Number(job.id) || captureQueue.jobId,
      status: job.status || "",
      totalCount: Number(job.totalCount) || 0,
      succeededCount: Number(job.succeededCount) || 0,
      failedCount: Number(job.failedCount) || 0,
      skippedCount: Number(job.skippedCount) || 0,
      needsActionCount: Number(job.needsActionCount) || 0,
      queuedCount: Number(job.queuedCount) || 0,
      leasedCount: Number(job.leasedCount) || 0,
      retryWaitCount: Number(job.retryWaitCount) || 0,
      remainingCount: Number(job.remainingCount) || 0,
      blockerMessage: job.blockerMessage || "",
      criteria: job.campaignCriteria || captureQueue.campaignSummary?.criteria || {},
    };
  }
}

function canConfirmPreparedFees(feeEstimate) {
  return feeEstimate?.source === "eBay Inventory API getListingFees"
    || feeEstimate?.source === "listing_regeneration";
}

function canAutoConfirmZeroFees(feeEstimate) {
  // The estimate is returned only by the eBay publication endpoint. Do not
  // depend on its cosmetic source label: the numeric total is authoritative.
  return estimatedFeesAreZero(feeEstimate);
}

async function resetCaptureInputs() {
  stopPublicationStatusPolling();
  assistantChainRunning = false;
  assistantNeedsManual = false;
  preparePublicationRunning = false;
  autoConfirmRunning = false;
  jsonResumeInFlight = false;
  resetStepAutoRetries();
  workflow = null;
  chatgptJob = null;
  categoryResponseInput.value = "";
  listingResponseInput.value = "";
  if (categoryPromptInput) categoryPromptInput.value = "";
  if (listingPromptInput) listingPromptInput.value = "";
  if (assistantManual) {
    assistantManual.hidden = true;
    assistantManual.open = false;
  }
  taxonomyQuery.value = "";
  await chrome.storage.local.remove([
    "listingAssistantWorkflow",
    "chatgptJob",
    "chatgptPendingJob",
    "taxonomyQuery",
  ]);
  renderWorkflow();
  await prefillProductTypeFromPage();
  if (taxonomyQuery.value) {
    await chrome.storage.local.set({ taxonomyQuery: taxonomyQuery.value });
  }
}

function normalizedSettings(requireMarketplace = false) {
  const parsedShopId = Number(shopId.value);
  const endpoint = serverUrl.value.trim().replace(/\/+$/, "");
  if (!endpoint.startsWith("https://")) {
    throw new Error("Le serveur doit utiliser HTTPS.");
  }
  if (!Number.isInteger(parsedShopId) || parsedShopId <= 0) {
    throw new Error("Le Shop ID doit etre un entier positif.");
  }
  if (!shopToken.value.trim()) {
    throw new Error("Le token du shop est obligatoire.");
  }
  if (requireMarketplace && !marketplaceId.value) {
    throw new Error("Aucune marketplace eBay prête n'est sélectionnée.");
  }
  return {
    serverUrl: endpoint,
    shopId: parsedShopId,
    shopToken: shopToken.value.trim(),
    marketplaceId: marketplaceId.value,
    aiAssistant: aiAssistant.value === "chatgpt_pro" ? "chatgpt_pro" : "chatgpt_free",
    publicationMode: publicationMode.value,
    descriptionTemplate: normalizedDescriptionTemplate(),
    openAfterPublication: openAfterPublication.checked,
    taxonomyQuery: taxonomyQuery.value.trim(),
  };
}

async function loadSettings() {
  const stored = await chrome.storage.local.get([
    "serverUrl",
    "shopId",
    "shopToken",
    "marketplaceId",
    "aiAssistant",
    "publicationMode",
    "descriptionTemplate",
    "openAfterPublication",
    "taxonomyQuery",
    "regenerationOptions",
  ]);
  serverUrl.value = stored.serverUrl || DEFAULT_SERVER_URL;
  shopId.value = stored.shopId || "";
  shopToken.value = stored.shopToken || "";
  preferredMarketplaceId = stored.marketplaceId || "EBAY_FR";
  aiAssistant.value = stored.aiAssistant === "chatgpt_pro" ? "chatgpt_pro" : "chatgpt_free";
  publicationMode.value = stored.publicationMode === "review" ? "review" : "immediate";
  descriptionTemplate.value = normalizedDescriptionTemplate(stored.descriptionTemplate);
  openAfterPublication.checked = stored.openAfterPublication !== false;
  const storedRegeneration = stored.regenerationOptions && typeof stored.regenerationOptions === "object"
    ? stored.regenerationOptions
    : {};
  const legacyRegenerationOptions = !("regenerateDescription" in storedRegeneration);
  if (regenerateTitle) {
    regenerateTitle.checked = legacyRegenerationOptions
      ? false
      : storedRegeneration.optimizeTitle === true;
  }
  if (regenerateCategory) regenerateCategory.checked = storedRegeneration.reevaluateCategory === true;
  if (regenerateDescription) {
    regenerateDescription.checked = legacyRegenerationOptions
      ? true
      : storedRegeneration.regenerateDescription === true;
  }
  if (refreshRegenerationSupplier) {
    refreshRegenerationSupplier.checked = legacyRegenerationOptions
      ? true
      : storedRegeneration.refreshSupplier === true;
  }
  if (reviewRegenerationBeforeApply) {
    reviewRegenerationBeforeApply.checked = storedRegeneration.humanReview !== false;
  }
  renderRegenerationOptions();
  renderPublicationMode();
  renderDescriptionTemplate();
  taxonomyQuery.value = stored.taxonomyQuery || "";
  // Nettoie l'ancien réglage qui interrompait le flux au brouillon interne.
  await chrome.storage.local.remove([
    "developerMode",
    "autoConfirmZeroFees",
    "enableGeneralCampaign",
  ]);
  renderSession();
}

function marketplaceCredentials() {
  const parsedShopId = Number(shopId.value);
  const endpoint = (serverUrl.value || DEFAULT_SERVER_URL).trim().replace(/\/+$/, "");
  if (!endpoint.startsWith("https://")) {
    throw new Error("Le serveur doit utiliser HTTPS.");
  }
  if (!Number.isInteger(parsedShopId) || parsedShopId <= 0 || !shopToken.value.trim()) {
    return null;
  }
  return { serverUrl: endpoint, shopId: parsedShopId, shopToken: shopToken.value.trim() };
}

function isShopConnected() {
  return marketplaceCredentials() !== null;
}

function renderSession() {
  const connected = isShopConnected();
  connectionPanel.hidden = connected;
  workspacePanel.hidden = !connected;
  if (connected) {
    connectedShopLabel.textContent = `Shop #${Number(shopId.value)}`;
  }
}

async function disconnectShop() {
  shopId.value = "";
  shopToken.value = "";
  workflow = null;
  chatgptJob = null;
  await chrome.storage.local.remove([
    "shopId",
    "shopToken",
    "listingAssistantWorkflow",
    "chatgptJob",
    "chatgptPendingJob",
  ]);
  renderSession();
  resetMarketplaceSelect("Renseignez le Shop ID et son token");
  marketplaceStatusOutput.textContent =
    "Les marketplaces prêtes seront récupérées depuis le compte vendeur eBay.";
  showStatus("Shop déconnecté.");
}

function extractAmazonProductType() {
  const root = document.querySelector("#wayfinding-breadcrumbs_feature_div");
  if (!root) return "";
  const current = root.querySelector('a[aria-current="page"]');
  const currentLabel = (current?.textContent || "").replace(/\s+/g, " ").trim();
  if (currentLabel) return currentLabel;
  const links = Array.from(root.querySelectorAll("a.a-link-normal"))
    .map((node) => (node.textContent || "").replace(/\s+/g, " ").trim())
    .filter(Boolean);
  return links[links.length - 1] || "";
}

function extractProductTypeFromPage() {
  const amazonRoot = document.querySelector("#wayfinding-breadcrumbs_feature_div");
  if (amazonRoot) {
    const current = amazonRoot.querySelector('a[aria-current="page"]');
    const currentLabel = (current?.textContent || "").replace(/\s+/g, " ").trim();
    if (currentLabel) return currentLabel;
    const amazonLinks = Array.from(amazonRoot.querySelectorAll("a.a-link-normal"))
      .map((node) => (node.textContent || "").replace(/\s+/g, " ").trim())
      .filter(Boolean);
    if (amazonLinks.length) return amazonLinks[amazonLinks.length - 1];
  }
  const vevorRoot = document.querySelector(".gPath_mid");
  if (vevorRoot) {
    const vevorLinks = Array.from(vevorRoot.querySelectorAll("a.gPath_link"))
      .filter((node) => !node.classList.contains("gPath_home"))
      .map((node) => (node.getAttribute("title") || node.textContent || "").replace(/\s+/g, " ").trim())
      .filter(Boolean);
    if (vevorLinks.length) return vevorLinks[vevorLinks.length - 1];
  }
  const aliExpressRoot = document.querySelector('[class*="cross-link--breadcrumb--"]');
  const aliExpressLinks = Array.from(aliExpressRoot?.querySelectorAll("a") || [])
    .map((node) => (node.getAttribute("title") || node.textContent || "").replace(/\s+/g, " ").trim())
    .filter(Boolean);
  return aliExpressLinks[aliExpressLinks.length - 1] || "";
}

async function prefillProductTypeFromPage() {
  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab?.id) return;
    const [{ result }] = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: extractProductTypeFromPage,
    });
    if (result) taxonomyQuery.value = result;
  } catch {
    // Le fil d'Ariane fournisseur est optionnel.
  }
}

function resetMarketplaceSelect(message) {
  marketplaceId.replaceChildren(new Option(message, ""));
  marketplaceId.disabled = true;
  captureButton.disabled = true;
}

function readyMarketplaceIds() {
  return Array.from(marketplaceId.options)
    .map((option) => option.value)
    .filter(Boolean);
}

function keepReadyMarketplaceSelection(preferredId) {
  const ids = readyMarketplaceIds();
  if (!ids.length) return "";
  if (ids.includes(preferredId)) return preferredId;
  if (ids.includes(preferredMarketplaceId)) return preferredMarketplaceId;
  return ids[0];
}

async function refreshSellerMarketplaces(forceRefresh = false) {
  const sequence = ++marketplaceRequestSequence;
  const credentials = marketplaceCredentials();
  if (!credentials) {
    resetMarketplaceSelect("Renseignez le Shop ID et son token");
    marketplaceStatusOutput.textContent =
      "Les marketplaces prêtes seront récupérées depuis le compte vendeur eBay.";
    return [];
  }
  const previousValue = marketplaceId.value;
  if (!readyMarketplaceIds().length) {
    resetMarketplaceSelect("Chargement des marketplaces eBay…");
  }
  marketplaceStatusOutput.textContent = "Vérification des Business Policies eBay…";
  const response = await fetch(
    `${credentials.serverUrl}/api/ebay/listing-assistant/marketplaces`,
    {
      method: "POST",
      headers: {
        Authorization: `Bearer ${credentials.shopToken}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ shopId: credentials.shopId, refresh: forceRefresh }),
    },
  );
  const payload = await response.json().catch(() => ({}));
  if (sequence !== marketplaceRequestSequence) return [];
  if (!response.ok) {
    resetMarketplaceSelect("Marketplaces indisponibles");
    marketplaceStatusOutput.textContent =
      payload.error || `Erreur serveur HTTP ${response.status}`;
    throw new Error(marketplaceStatusOutput.textContent);
  }
  const available = Array.isArray(payload.availableMarketplaces)
    ? payload.availableMarketplaces
    : [];
  marketplaceId.replaceChildren();
  for (const marketplace of available) {
    marketplaceId.append(
      new Option(`${marketplace.label} · ${marketplace.currency}`, marketplace.marketplaceId),
    );
  }
  if (available.length === 0) {
    resetMarketplaceSelect("Aucune marketplace eBay prête");
  } else {
    marketplaceId.value = keepReadyMarketplaceSelection(previousValue);
    marketplaceId.disabled = false;
    captureButton.disabled = false;
  }
  const unavailable = (payload.marketplaces || [])
    .filter((marketplace) => !marketplace.ready)
    .map((marketplace) => marketplace.label);
  marketplaceStatusOutput.textContent =
    `${available.length} marketplace(s) prête(s)` +
    (unavailable.length ? ` · à configurer : ${unavailable.join(", ")}` : "");
  return available;
}

async function loadSourceProviders() {
  const response = await fetch(chrome.runtime.getURL("providers.json"));
  if (!response.ok) {
    throw new Error("La whitelist fournisseurs ne peut pas etre chargee.");
  }
  const payload = await response.json();
  if (!Array.isArray(payload.providers) || payload.providers.length === 0) {
    throw new Error("La whitelist fournisseurs est vide.");
  }
  sourceProviders = payload.providers;
  supportedProvidersOutput.textContent =
    `Fournisseurs autorises : ${sourceProviders.map((provider) => provider.label).join(", ")}.`;
}

function allowedProviderForUrl(rawUrl) {
  let parsed;
  try {
    parsed = new URL(rawUrl);
  } catch {
    throw new Error("L'URL de la page ouverte est invalide.");
  }
  if (parsed.protocol !== "https:") {
    throw new Error("La fiche fournisseur doit utiliser HTTPS.");
  }
  const hostname = parsed.hostname.toLowerCase().replace(/\.$/, "");
  const provider = sourceProviders.find((candidate) =>
    candidate.host_suffixes.some(
      (suffix) => hostname === suffix || hostname.endsWith(`.${suffix}`),
    ),
  );
  if (!provider) {
    throw new Error(`Fournisseur non autorise pour ${hostname}.`);
  }
  return provider;
}

function parseEbayListingUrl(rawUrl) {
  try {
    let value = String(rawUrl || "").trim();
    if (!value) return null;
    if (!/^https?:\/\//i.test(value)) value = `https://${value}`;
    const parsed = new URL(value);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return null;
    let host = parsed.hostname.toLowerCase().replace(/^www\./, "");
    if (host.startsWith("m.")) host = host.slice(2);
    const marketplaces = [
      ["ebay.com.au", "EBAY_AU"],
      ["ebay.co.uk", "EBAY_GB"],
      ["ebay.fr", "EBAY_FR"],
      ["ebay.de", "EBAY_DE"],
      ["ebay.com", "EBAY_US"],
    ];
    let marketplaceId = "";
    for (const [suffix, marketplace] of marketplaces) {
      if (host === suffix || host.endsWith(`.${suffix}`)) {
        marketplaceId = marketplace;
        break;
      }
    }
    if (!marketplaceId) return null;
    const match = parsed.pathname.match(/\/itm\/(?:[^/]+\/)?(\d{9,15})(?:\/|$)/i);
    if (!match) return null;
    return { marketplaceId, ebayId: match[1], url: `https://${host}/itm/${match[1]}` };
  } catch {
    return null;
  }
}

function publicEbayListingUrl(marketplaceId, listingId) {
  const id = String(listingId || "").trim();
  if (!/^\d{9,15}$/.test(id)) return "";
  const domain = {
    EBAY_AU: "www.ebay.com.au",
    EBAY_DE: "www.ebay.de",
    EBAY_FR: "www.ebay.fr",
    EBAY_GB: "www.ebay.co.uk",
    EBAY_US: "www.ebay.com",
  }[marketplaceId] || "www.ebay.com";
  return `https://${domain}/itm/${id}`;
}

function canonicalPublishedListingUrl(marketplaceId, listingId, candidateUrl = "") {
  const canonical = publicEbayListingUrl(marketplaceId, listingId);
  if (canonical) return canonical;
  return parseEbayListingUrl(candidateUrl)?.url || "";
}

async function openPublishedEbayListing(
  marketplaceId,
  listingId,
  candidateUrl,
  { active = true, bulkOnly = false } = {},
) {
  if (bulkOnly && !captureQueue.running) return null;
  const url = canonicalPublishedListingUrl(marketplaceId, listingId, candidateUrl);
  if (!url) return null;
  return chrome.tabs.create({ url, active });
}

function parseCaptureQueueInput(text) {
  const items = [];
  const rejected = [];
  const seen = new Set();
  for (const line of String(text || "").split(/\r?\n/)) {
    const trimmed = line.trim();
    if (!trimmed || trimmed.startsWith("#")) continue;
    const match = trimmed.match(/https:\/\/[^\s<>"']+/i);
    const raw = (match ? match[0] : trimmed).replace(/[),.;]+$/, "");
    let normalized;
    try {
      const parsed = new URL(raw);
      if (parsed.protocol !== "https:") throw new Error("https");
      parsed.search = "";
      parsed.hash = "";
      normalized = parsed.toString();
    } catch {
      rejected.push(trimmed);
      continue;
    }
    if (seen.has(normalized)) continue;
    if (parseEbayListingUrl(normalized)) {
      rejected.push(normalized);
      continue;
    }
    try {
      allowedProviderForUrl(normalized);
    } catch {
      rejected.push(normalized);
      continue;
    }
    seen.add(normalized);
    items.push(normalized);
  }
  return { items, rejected };
}

async function persistCaptureQueue() {
  await chrome.storage.local.set({ captureQueue });
}

async function ensureBulkWorkerId() {
  if (captureQueue.workerId) return captureQueue.workerId;
  const stored = await chrome.storage.local.get("ebayBulkWorkerId");
  captureQueue.workerId = stored.ebayBulkWorkerId
    || `chrome-${crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`}`;
  await chrome.storage.local.set({ ebayBulkWorkerId: captureQueue.workerId });
  return captureQueue.workerId;
}

async function bulkApiRequest(path, body = null, { method = "POST" } = {}) {
  const credentials = marketplaceCredentials();
  if (!credentials) throw new Error("Connectez d'abord le shop.");
  const response = await fetch(`${credentials.serverUrl}${path}`, {
    method,
    headers: {
      Authorization: `Bearer ${credentials.shopToken}`,
      ...(body ? { "Content-Type": "application/json" } : {}),
    },
    ...(body ? { body: JSON.stringify({ shopId: credentials.shopId, ...body }) } : {}),
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(payload.error || `Erreur serveur HTTP ${response.status}`);
    error.status = response.status;
    throw error;
  }
  return payload;
}

async function reportBulkCaptureEvent(item, eventType, stage, message, durationMs = undefined) {
  if (
    !captureQueue.jobId
    || !item?.bulkItemId
    || !item?.correlationId
    || item.bulkReported
  ) return false;
  try {
    await bulkApiRequest(`/api/ebay/bulk-job-items/${item.bulkItemId}/event`, {
      workerId: captureQueue.workerId,
      correlationId: item.correlationId,
      eventType,
      stage,
      message: String(message || "").slice(0, 1000),
      durationMs,
    });
    return true;
  } catch (error) {
    if (
      Number(error?.status) === 409
      && /lease is no longer owned by this worker/i.test(String(error?.message || ""))
    ) {
      console.debug("Ignored stale bulk audit event after lease release", {
        itemId: item.bulkItemId,
        eventType,
        stage,
      });
      return false;
    }
    console.warn("Unable to persist bulk capture audit event", error);
    return false;
  }
}

async function createDurableBulkJob() {
  const workerId = await ensureBulkWorkerId();
  const requestId = captureQueue.requestId
    || (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`);
  captureQueue.requestId = requestId;
  await persistCaptureQueue();
  const payload = await bulkApiRequest("/api/ebay/bulk-jobs", {
    kind: captureQueue.kind === "regenerate" ? "regenerate" : "create",
    requestId,
    // Regeneration queues are shared by all extension instances connected to
    // the same shop. Supplier capture remains an explicit operator-owned list.
    joinActive: captureQueue.kind === "regenerate",
    items: captureQueue.items.map((item) => ({
      itemKey: String(item.ebayId || item.url),
      url: item.url,
      ebayId: item.ebayId || undefined,
      listingUrl: item.listingUrl || undefined,
      marketplaceId: item.marketplaceId || undefined,
      listingTitle: item.listingTitle || undefined,
    })),
  });
  captureQueue.jobId = payload.job.id;
  captureQueue.workerId = workerId;
  if (captureQueue.kind === "regenerate" && Array.isArray(payload.job.items)) {
    captureQueue.items = payload.job.items.map((serverItem) => {
      const source = serverItem.payload || {};
      const local = captureQueue.items.find(
        (item) => String(item.ebayId || item.url) === String(serverItem.itemKey),
      );
      const status = serverItem.status === "succeeded"
        ? "done"
        : serverItem.status === "skipped"
          ? "skipped"
          : ["failed", "needs_action"].includes(serverItem.status)
            ? serverItem.status
            : serverItem.status === "leased"
              ? "waiting"
              : "pending";
      return {
        ...(local || {}),
        url: source.url || local?.url || "",
        ebayId: source.ebayId || local?.ebayId || serverItem.itemKey,
        listingUrl: source.listingUrl || local?.listingUrl || "",
        listingTitle: source.listingTitle || local?.listingTitle || "",
        marketplaceId: source.marketplaceId || local?.marketplaceId || "",
        purpose: "regenerate",
        status,
        detail: serverItem.status === "leased"
          ? "Traitement attribué à une autre extension."
          : (serverItem.lastErrorMessage || ""),
      };
    });
    captureQueue.index = 0;
  }
  captureQueue.nextRetryAt = null;
  await persistCaptureQueue();
}

function localQueueItemForClaim(claimed) {
  return captureQueue.items.find((item) => String(item.ebayId || item.url) === claimed.itemKey);
}

async function ensureDurableBulkClaim() {
  if (!captureQueue.jobId) return captureQueue.items[captureQueue.index] || null;
  const current = captureQueue.items[captureQueue.index];
  if (current?.bulkItemId && current?.correlationId) {
    try {
      await bulkApiRequest(`/api/ebay/bulk-job-items/${current.bulkItemId}/heartbeat`, {
        workerId: captureQueue.workerId,
        correlationId: current.correlationId,
        stage: "browser_capture",
      });
      startBulkHeartbeat(current);
      return current;
    } catch {
      delete current.bulkItemId;
      delete current.correlationId;
    }
  }
  const response = await bulkApiRequest(`/api/ebay/bulk-jobs/${captureQueue.jobId}/claim`, {
    workerId: captureQueue.workerId,
  });
  updateCampaignSummary(response.job);
  if (!response.item) {
    await handleNoDurableClaim(response.job);
    return null;
  }
  let item = localQueueItemForClaim(response.item);
  if (!item && captureQueue.campaignType) {
    const source = response.item.payload || {};
    item = {
      url: source.url || "",
      ebayId: source.ebayId || response.item.itemKey,
      listingUrl: source.listingUrl || "",
      listingTitle: source.listingTitle || "",
      marketplaceId: source.marketplaceId || "",
      purpose: "regenerate",
      regenerationOptions: source.regenerationOptions || null,
      status: "pending",
      detail: "",
    };
    captureQueue.items.push(item);
  }
  if (!item) throw new Error(`Item serveur inconnu dans la file : ${response.item.itemKey}`);
  captureQueue.index = captureQueue.items.indexOf(item);
  item.bulkItemId = response.item.id;
  item.correlationId = response.item.correlationId;
  item.attemptCount = response.item.attemptCount;
  item.bulkReported = false;
  item.startedAt = Date.now();
  item.status = "running";
  item.detail = "";
  captureQueue.nextRetryAt = null;
  await persistCaptureQueue();
  startBulkHeartbeat(item);
  return item;
}

function stopBulkHeartbeat() {
  if (bulkHeartbeatTimer) clearInterval(bulkHeartbeatTimer);
  bulkHeartbeatTimer = null;
}

function startBulkHeartbeat(item) {
  stopBulkHeartbeat();
  if (!captureQueue.jobId || !item?.bulkItemId || !item?.correlationId) return;
  bulkHeartbeatTimer = setInterval(() => {
    bulkApiRequest(`/api/ebay/bulk-job-items/${item.bulkItemId}/heartbeat`, {
      workerId: captureQueue.workerId,
      correlationId: item.correlationId,
      stage: workflow?.publicationStatus ? "ebay_publication" : "assisted_workflow",
    }).catch(() => stopBulkHeartbeat());
  }, 30000);
}

async function handleNoDurableClaim(job) {
  if (bulkRetryTimer) clearTimeout(bulkRetryTimer);
  updateCampaignSummary(job);
  const leasedCount = Number(job?.leasedCount)
    || (job?.items || []).filter((item) => item.status === "leased").length;
  if (job?.status === "running" && leasedCount) {
    captureQueue.running = true;
    captureQueue.nextRetryAt = Math.ceil((Date.now() + 5000) / 1000);
    await persistCaptureQueue();
    renderCaptureQueue();
    showStatus(
      `Aucun listing libre · ${leasedCount} en cours sur les autres extensions · nouvelle vérification dans 5 s…`,
      "info",
    );
    bulkRetryTimer = setTimeout(() => runCurrentCaptureQueueItem().catch((error) => {
      showStatus(error.message, "error");
    }), 5000);
    return;
  }
  const retryTimes = (job?.items || [])
    .filter((item) => item.status === "retry_wait" && item.nextAttemptAt)
    .map((item) => Number(item.nextAttemptAt))
    .filter(Boolean);
  if (retryTimes.length || job?.nextRetryAt) {
    captureQueue.nextRetryAt = Number(job?.nextRetryAt) || Math.min(...retryTimes);
    captureQueue.running = true;
    await persistCaptureQueue();
    renderCaptureQueue();
    const delayMs = Math.max(1000, captureQueue.nextRetryAt * 1000 - Date.now());
    showStatus(`File en attente d'une relance automatique dans ${Math.ceil(delayMs / 60000)} min.`, "info");
    bulkRetryTimer = setTimeout(() => runCurrentCaptureQueueItem().catch((error) => {
      showStatus(error.message, "error");
    }), Math.min(delayMs, 2147483647));
    return;
  }
  const selectedOptions = regenerationOptionsFromUi();
  if (
    !captureQueue.campaignType
    && captureQueue.kind === "regenerate"
    && ["completed", "completed_with_errors"].includes(job?.status)
    && selectedOptions.optimizeTitle
    && !selectedOptions.reevaluateCategory
    && !selectedOptions.regenerateDescription
    && !selectedOptions.refreshSupplier
  ) {
    captureQueue.running = false;
    captureQueue.nextRetryAt = null;
    await persistCaptureQueue();
    showStatus("Lot précédent terminé · passage automatique à la campagne globale des titres…", "info");
    await joinGlobalTitleCampaign();
    return;
  }
  captureQueue.running = false;
  captureQueue.paused = job?.status === "blocked";
  captureQueue.pauseReason = job?.blockerMessage || "";
  captureQueue.nextRetryAt = null;
  await persistCaptureQueue();
  renderCaptureQueue();
  const failed = Number(job?.failedCount || 0) + Number(job?.needsActionCount || 0);
  showStatus(
    job?.status === "blocked"
      ? `File bloquée par une erreur globale : ${job.blockerMessage || job.blockerCode}`
      : `File terminée : ${job?.succeededCount || 0}/${job?.totalCount || captureQueue.items.length} réussie(s), ${failed} à relancer.`,
    failed || job?.status === "blocked" ? "error" : "success",
  );
}

async function reportDurableCompletion(item, outcome, detail) {
  if (!captureQueue.jobId || !item?.bulkItemId || item.bulkReported) return;
  stopBulkHeartbeat();
  const response = await bulkApiRequest(`/api/ebay/bulk-job-items/${item.bulkItemId}/complete`, {
    workerId: captureQueue.workerId,
    correlationId: item.correlationId,
    status: outcome === "skipped" ? "skipped" : "succeeded",
    stage: outcome === "skipped" ? "skipped" : "completed",
    durationMs: item.startedAt ? Date.now() - item.startedAt : undefined,
    titleOptimized: item.regenerationOptions?.optimizeTitle === true,
  });
  updateCampaignSummary(response.job);
  item.bulkReported = true;
}

async function reportDurableFailure(item, error, stage = "capture") {
  if (!captureQueue.jobId || !item?.bulkItemId || item.bulkReported) return null;
  stopBulkHeartbeat();
  const message = error instanceof Error ? error.message : String(error);
  const payload = await bulkApiRequest(`/api/ebay/bulk-job-items/${item.bulkItemId}/fail`, {
    workerId: captureQueue.workerId,
    correlationId: item.correlationId,
    code: error?.code || "",
    message,
    stage,
    durationMs: item.startedAt ? Date.now() - item.startedAt : undefined,
  });
  updateCampaignSummary(payload.job);
  item.bulkReported = true;
  return payload;
}

function captureQueueCounts() {
  const counts = { done: 0, skipped: 0, failed: 0, retry_wait: 0, needs_action: 0, waiting: 0, pending: 0, running: 0 };
  for (const item of captureQueue.items) {
    counts[item.status] = (counts[item.status] || 0) + 1;
  }
  return counts;
}

function workflowMatchesQueueItem(item, value = workflow) {
  if (!item || !value) return false;
  if (item.ebayId) {
    return String(value.regenerateEbayId || "") === String(item.ebayId);
  }
  return Boolean(item.url && value.sourceUrl && String(item.url) === String(value.sourceUrl));
}

function visibleCaptureQueuePosition() {
  const total = captureQueue.items.length;
  if (!total) return 0;
  return Math.min(total, Math.max(1, Number(captureQueue.index) + 1));
}

const COMPACT_QUEUE_RADIUS_BEFORE = 1;
const COMPACT_QUEUE_RADIUS_AFTER = 3;

function visibleCaptureQueueItems() {
  const items = captureQueue.items;
  if (!captureQueue.running || items.length <= 7) {
    return { items, start: 0, end: items.length };
  }
  const current = Math.min(items.length - 1, Math.max(0, Number(captureQueue.index) || 0));
  const start = Math.max(0, current - COMPACT_QUEUE_RADIUS_BEFORE);
  const end = Math.min(items.length, current + COMPACT_QUEUE_RADIUS_AFTER + 1);
  return { items: items.slice(start, end), start, end };
}

function appendQueueOmission(count, label) {
  if (!count) return;
  const row = document.createElement("li");
  row.dataset.status = "summary";
  row.textContent = `… ${count} annonce(s) ${label}`;
  bulkCaptureList.append(row);
}

function renderCaptureQueue() {
  if (!bulkCaptureProgress || !bulkCaptureList) return;
  const total = captureQueue.items.length;
  const counts = captureQueueCounts();
  const current = captureQueue.items[captureQueue.index];
  const campaign = captureQueue.campaignType ? captureQueue.campaignSummary : null;
  if (campaign) {
    const problems = Number(campaign.failedCount || 0) + Number(campaign.needsActionCount || 0);
    bulkCaptureProgress.textContent =
      `${captureQueue.campaignType === "title_powerup" ? "Powerup titres" : "Descriptions fournisseur"} · `
      + `${campaign.succeededCount}/${campaign.totalCount} réussis · `
      + `${campaign.remainingCount} restants (${campaign.queuedCount} en attente, `
      + `${campaign.leasedCount} en cours, ${campaign.retryWaitCount} en relance)`
      + (problems ? ` · ${problems} à revoir` : "");
  } else if (!total) {
    bulkCaptureProgress.textContent = "";
  } else if (captureQueue.paused) {
    bulkCaptureProgress.textContent =
      `File en pause · URL ${visibleCaptureQueuePosition()} sur ${total} chargées (maximum ${MAX_BULK_CAPTURE}) : ${captureQueue.pauseReason || "action opérateur requise."}`;
  } else if (captureQueue.running) {
    bulkCaptureProgress.textContent = captureQueue.nextRetryAt
      ? `File active · prochaine relance ${new Date(captureQueue.nextRetryAt * 1000).toLocaleTimeString()}`
      : `File active · URL ${visibleCaptureQueuePosition()} sur ${total} chargées (maximum ${MAX_BULK_CAPTURE}) · ${captureQueueItemLabel(current)}`;
  } else {
    const issueCount = (counts.failed || 0) + (counts.needs_action || 0) + (counts.retry_wait || 0);
    const issueSummary = issueCount ? `, ${issueCount} en échec/action requise` : "";
    bulkCaptureProgress.textContent = captureQueue.kind === "dom_diagnostic"
      ? `Diagnostic : ${counts.done || 0} testée(s), ${counts.skipped || 0} ignorée(s)${issueSummary}, ${total} au total.`
      : (captureQueue.kind === "regenerate"
        ? `File : ${counts.done || 0} régénérée(s), ${counts.skipped || 0} ignorée(s)${issueSummary}, ${total} au total.`
        : `File : ${counts.done || 0} publiée(s), ${counts.skipped || 0} déjà capturée(s)${issueSummary}, ${total} au total.`);
  }
  bulkCaptureList.replaceChildren();
  const visible = visibleCaptureQueueItems();
  appendQueueOmission(visible.start, "précédente(s) masquée(s)");
  for (const item of visible.items) {
    const row = document.createElement("li");
    row.dataset.status = item.status;
    if (
      item.status === "waiting"
      && captureQueue.pauseReason
      && captureQueue.pauseReason !== USER_PAUSE_REASON
    ) {
      row.dataset.kind = "error";
    }
    const labels = {
      pending: "En attente",
      running: "En cours",
      waiting: captureQueue.pauseReason === USER_PAUSE_REASON ? "En pause" : "Pause opérateur",
      done: captureQueue.kind === "regenerate"
        ? "Régénéré"
        : (captureQueue.kind === "dom_diagnostic" ? "Testé" : "Publié"),
      skipped: "Ignoré",
      failed: "Échec relançable",
      retry_wait: "Relance planifiée",
      needs_action: "Action requise",
    };
    row.textContent = `${labels[item.status] || item.status} · ${captureQueueItemLabel(item)}`
      + (item.detail ? ` — ${item.detail}` : "");
    bulkCaptureList.append(row);
  }
  appendQueueOmission(total - visible.end, "suivante(s) masquée(s)");
  const busy = captureQueue.running && !captureQueue.paused;
  if (startBulkCaptureButton) {
    startBulkCaptureButton.disabled = busy || captureQueueCanResume() || queueResumeInFlight;
  }
  if (startBulkRegenerateButton) startBulkRegenerateButton.disabled = busy;
  if (startDomDiagnosticButton) startDomDiagnosticButton.disabled = busy;
  if (previewBulkRegenerateButton) previewBulkRegenerateButton.disabled = busy;
  if (regenerateListingButton) regenerateListingButton.disabled = busy;
  if (pauseBulkCaptureButton) {
    pauseBulkCaptureButton.hidden = !captureQueue.running || captureQueue.paused;
  }
  if (pauseBulkRegenerateButton) {
    pauseBulkRegenerateButton.hidden = !captureQueue.running || captureQueue.paused;
  }
  if (resumeBulkRegenerateButton) {
    resumeBulkRegenerateButton.hidden = !isCaptureQueueRegenerate() || !captureQueueCanResume();
    resumeBulkRegenerateButton.disabled = queueResumeInFlight;
    resumeBulkRegenerateButton.textContent = captureQueueCanRetryCurrentStep()
      ? "Relancer cette étape"
      : "Reprendre la file";
  }
  if (resumeBulkCaptureButton) {
    resumeBulkCaptureButton.hidden = !captureQueueCanResume();
    resumeBulkCaptureButton.disabled = queueResumeInFlight;
    resumeBulkCaptureButton.textContent = (
      captureQueueCanRetryCurrentStep()
        ? "Relancer cette étape"
        : captureQueue.paused && captureQueue.pauseReason === USER_PAUSE_REASON
          ? "Reprendre"
          : "Réessayer la collecte"
    );
  }
  if (skipBulkCaptureButton) skipBulkCaptureButton.hidden = !captureQueueCanSkip();
  if (
    listingRegenerationDetails
    && ["regenerate", "dom_diagnostic"].includes(captureQueue.kind)
    && captureQueue.running
  ) {
    listingRegenerationDetails.open = true;
  }
  if (
    regenerateListingProgress
    && ["regenerate", "dom_diagnostic"].includes(captureQueue.kind)
    && (total || campaign)
  ) {
    regenerateListingProgress.textContent = bulkCaptureProgress.textContent;
  }
  if (clearBulkCaptureButton) {
    clearBulkCaptureButton.hidden = !(
      total
      || (bulkCaptureUrls?.value || "").trim()
    );
  }
}

function isUsableListingWorkflow(value = workflow) {
  return Boolean(value && (value.productDraftId || value.draftId));
}

function isStaleListingWorkflow(value = workflow) {
  if (!value) return false;
  if (value.publicationStatus === "COMPLETED") return true;
  return !isUsableListingWorkflow(value);
}

async function discardStaleWorkflow() {
  if (!isStaleListingWorkflow()) return false;
  await resetCaptureInputs();
  renderCaptureQueue();
  return true;
}

function captureQueueHasUnfinishedItems() {
  if (
    captureQueue.campaignType
    && Number(captureQueue.campaignSummary?.remainingCount || 0) > 0
  ) return true;
  if (captureQueue.jobId && captureQueue.items.some((item) => (
    item.status === "failed" || item.status === "needs_action" || item.status === "retry_wait"
  ))) return true;
  return captureQueue.items.some((item, index) => (
    index >= captureQueue.index
    && item.status !== "done"
    && item.status !== "skipped"
  ));
}

function captureQueueCanRetryCurrentStep() {
  if (!captureQueue.paused || !isUsableListingWorkflow()) return false;
  const item = captureQueue.items[captureQueue.index];
  return Boolean(
    item
    && workflowMatchesQueueItem(item)
    && operatorInterventionReason()
  );
}

function captureQueueCanResume() {
  if (!captureQueue.items.length || !captureQueueHasUnfinishedItems()) return false;
  if (captureQueueCanRetryCurrentStep()) return true;
  const item = captureQueue.items[captureQueue.index];
  const loadTimeout = /Timeout chargement|Side panel rouvert/i.test(
    `${captureQueue.pauseReason || ""} ${item?.detail || ""}`,
  );
  if (!loadTimeout && isUsableListingWorkflow() && operatorInterventionReason()) return false;
  return Boolean(
    captureQueue.paused
    || item?.status === "waiting"
    || !captureQueue.running
  );
}

function captureQueueCanSkip() {
  return captureQueueCanResume() && !isUsableListingWorkflow();
}

function operatorInterventionReason() {
  if (!captureQueue.running) return "";
  // startChatgptJob can briefly publish status=error before the background
  // retry loop has consumed the failure. The workflow remains authoritative:
  // while its assisted chain is running, do not fail the durable bulk item or
  // delete the workflow that the retry is about to resume.
  if (
    workflow?.assistedChain === "running"
    && !assistantNeedsManual
    && workflow?.assistantNeedsManual !== true
  ) return "";
  if (isCaptureQueueRegenerate()) {
    if (chatgptJob?.status === "needs_login") return "Connexion ChatGPT requise.";
    if (chatgptJob?.status === "error") {
      return chatgptJob.error || "Erreur ChatGPT après épuisement des relances.";
    }
    if (workflow?.publicationStatus === "FAILED") {
      return workflow.lastError || "Régénération eBay échouée.";
    }
    if (assistantNeedsManual || workflow?.assistantNeedsManual) {
      return workflow?.lastError || "Régénération interrompue après épuisement des relances.";
    }
    if (
      workflow?.publicationStatus === "AWAITING_CONFIRMATION"
      && (
        workflow?.regenerationOptions?.humanReview !== false
        || workflow?.regenerationOptions?.reevaluateCategory === true
      )
    ) {
      return "Validation humaine de la régénération requise.";
    }
    return "";
  }
  const status = workflow?.publicationStatus;
  if (status === "AWAITING_ASPECTS") return "Champs eBay obligatoires à remplir.";
  if (status === "FAILED") {
    if (isSkippableEbayPolicyError({ message: workflow.lastError })) return "";
    return workflow.lastError || "Publication échouée.";
  }
  if (status === "AWAITING_CONFIRMATION") {
    if (canAutoConfirmZeroFees(workflow.feeEstimate)) return "";
    return "Confirmation des frais eBay requise.";
  }
  const lastError = String(workflow?.lastError || "");
  if (/eBay REST|HTTP 5\d\d|: 20500:|System error/i.test(lastError)) {
    return lastError;
  }
  const hasCategory = Boolean((categoryResponseInput?.value || workflow?.categoryResponseText || "").trim());
  const hasListing = Boolean((listingResponseInput?.value || workflow?.listingResponseText || "").trim());
  if ((assistantNeedsManual || workflow?.assistantNeedsManual) && !(hasCategory && hasListing)) {
    return "Reprise manuelle ChatGPT (timeout ou JSON invalide).";
  }
  if (chatgptJob?.status === "needs_login") return "Connexion ChatGPT requise.";
  if (chatgptJob?.status === "error" && !(hasCategory && hasListing)) {
    return chatgptJob.error || "Erreur ChatGPT.";
  }
  return "";
}

function awaitingRegenerationHumanReview() {
  return Boolean(
    isCaptureQueueRegenerate()
    && workflow?.publicationStatus === "AWAITING_CONFIRMATION"
    && (
      workflow?.regenerationOptions?.humanReview !== false
      || workflow?.regenerationOptions?.reevaluateCategory === true
    )
  );
}

async function pauseCaptureQueueManually() {
  if (!captureQueue.running || captureQueue.paused) return;
  const item = captureQueue.items[captureQueue.index];
  const holdAfterCurrent = item?.status === "running" || isUsableListingWorkflow();
  await pauseCaptureQueue(USER_PAUSE_REASON, { holdAfterCurrent });
}

async function pauseCaptureQueue(reason, { holdAfterCurrent = false } = {}) {
  if (!captureQueue.running) return;
  captureQueue.paused = true;
  captureQueue.pauseReason = reason;
  const item = captureQueue.items[captureQueue.index];
  if (!holdAfterCurrent && item && item.status !== "done" && item.status !== "skipped") {
    item.status = "waiting";
    item.detail = reason;
  }
  await persistCaptureQueue();
  renderCaptureQueue();
  showStatus(
    reason === USER_PAUSE_REASON
      ? "File mise en pause. La fiche en cours se termine, puis la file attend."
      : `File en pause : ${reason}`,
    reason === USER_PAUSE_REASON ? "info" : "error",
  );
}

async function syncCaptureQueueWithWorkflow() {
  if (!captureQueue.running) return;
  if (
    captureQueue.kind === "dom_diagnostic"
    && workflow?.status === "DOM_DIAGNOSTIC_COMPLETE"
  ) {
    const current = captureQueue.items[captureQueue.index];
    if (!current || current.status === "done") return;
    captureQueue.chatTabId = chatgptJob?.tabId || captureQueue.chatTabId || null;
    captureQueue.chatBatchCount += 1;
    await resetCaptureInputs();
    await advanceCaptureQueue(
      "done",
      "Prompts catégorie et champs terminés ; aucune écriture eBay effectuée.",
    );
    return;
  }
  const item = captureQueue.items[captureQueue.index];
  // Storage and rendering notifications are asynchronous. While the queue is
  // moving to the next product, the previous workflow can remain visible for
  // a few milliseconds. Never attribute its terminal error to the newly
  // claimed durable item.
  if (item && isUsableListingWorkflow() && !workflowMatchesQueueItem(item)) return;
  const reason = operatorInterventionReason();
  if (reason) {
    if (awaitingRegenerationHumanReview()) {
      if (!captureQueue.paused || captureQueue.pauseReason !== reason) {
        await pauseCaptureQueue(reason, { holdAfterCurrent: true });
        showStatus(
          "Titre proposé prêt à examiner. Aucune modification eBay ne sera appliquée "
            + "avant votre clic sur « Confirmer la régénération de l'annonce ».",
          "info",
        );
      }
      return;
    }
    const waitingForOperatorAfterLlm = Boolean(
      workflow?.assistantNeedsManual
      || assistantNeedsManual
      || chatgptJob?.status === "error"
      || chatgptJob?.status === "needs_login"
    );
    const durableItem = Boolean(
      captureQueue.jobId && item?.bulkItemId && item?.correlationId
    );
    if (durableItem && bulkFailureInFlight) return;
    if (waitingForOperatorAfterLlm && !durableItem) {
      await pauseCaptureQueue(reason);
      return;
    }
    if (captureQueue.jobId && item?.bulkItemId && !bulkFailureInFlight) {
      bulkFailureInFlight = true;
      try {
        const failure = new Error(reason);
        failure.code = (
          waitingForOperatorAfterLlm
          || workflow?.assistantNeedsManual
          || workflow?.publicationStatus === "AWAITING_ASPECTS"
          || workflow?.publicationStatus === "AWAITING_CONFIRMATION"
        ) ? "operator_action_required" : (chatgptJob?.status === "error" ? "post_json_failure" : "");
        const reported = await reportDurableFailure(item, failure, "assisted_workflow");
        if (reported?.decision?.scope === "global") {
          await pauseCaptureQueue(`Erreur globale : ${reason}`);
          return;
        }
        item.status = reported?.job?.itemDisposition || "failed";
        item.detail = reason;
        await closeCompletedProductChatgpt();
        captureQueue.chatTabId = null;
        captureQueue.chatBatchCount = 0;
        await resetCaptureInputs();
        captureQueue.index += 1;
        await persistCaptureQueue();
        renderCaptureQueue();
        await runCurrentCaptureQueueItem();
        return;
      } catch (reportError) {
        await pauseCaptureQueue(
          `Erreur globale de persistance de la file : ${reportError instanceof Error ? reportError.message : String(reportError)}`,
        );
        return;
      } finally {
        bulkFailureInFlight = false;
      }
    }
    if (!captureQueue.paused || captureQueue.pauseReason !== reason) {
      await pauseCaptureQueue(reason);
    }
    return;
  }
  if (captureQueue.paused && item?.status === "waiting" && workflow) {
    if (captureQueue.pauseReason === USER_PAUSE_REASON) return;
    captureQueue.paused = false;
    captureQueue.pauseReason = "";
    item.status = "running";
    item.detail = "";
    await persistCaptureQueue();
    renderCaptureQueue();
  }
}

async function continueAfterExhaustedLlmRetries(item, error) {
  if (!item || bulkFailureInFlight) return false;
  bulkFailureInFlight = true;
  try {
    const message = error instanceof Error ? error.message : String(error);
    let disposition = "failed";
    if (captureQueue.jobId && item.bulkItemId && item.correlationId) {
      const reported = await reportDurableFailure(item, error, "assisted_workflow");
      if (
        reported?.decision?.scope === "global"
        || reported?.decision?.action === "block_job"
      ) {
        await pauseCaptureQueue(`Erreur globale : ${message}`);
        return true;
      }
      disposition = reported?.job?.itemDisposition || disposition;
    }
    item.status = disposition;
    item.detail = `${message} — produit conservé pour relance.`;
    await closeCompletedProductChatgpt();
    captureQueue.chatTabId = null;
    captureQueue.chatBatchCount = 0;
    await resetCaptureInputs();
    captureQueue.paused = false;
    captureQueue.pauseReason = "";
    captureQueue.index += 1;
    await persistCaptureQueue();
    renderCaptureQueue();
    if (captureQueue.jobId) {
      await runCurrentCaptureQueueItem();
    } else if (captureQueue.index < captureQueue.items.length) {
      await runCurrentCaptureQueueItem();
    } else {
      captureQueue.running = false;
      await persistCaptureQueue();
      renderCaptureQueue();
      showStatus("File terminée avec un ou plusieurs produits à relancer.", "error");
    }
    return true;
  } catch (reportError) {
    await pauseCaptureQueue(
      `Erreur globale de persistance de la file : ${reportError instanceof Error ? reportError.message : String(reportError)}`,
    );
    return true;
  } finally {
    bulkFailureInFlight = false;
  }
}

async function clearCaptureQueue() {
  const chatTabId = captureQueue.chatTabId;
  captureQueue = emptyCaptureQueueState();
  if (chatTabId) {
    try {
      await chrome.tabs.remove(chatTabId);
    } catch {
      // L'onglet ChatGPT a déjà été fermé.
    }
  }
  if (bulkCaptureUrls) bulkCaptureUrls.value = "";
  await persistCaptureQueue();
  renderCaptureQueue();
  showStatus("File vidée.", "success");
}

function mergeCaptureQueueUrls(parsedUrls) {
  const merged = [];
  const seen = new Set();
  const storedPending = (captureQueue.items || [])
    .filter((item) => item.status === "pending" || item.status === "waiting")
    .map((item) => item.url);
  for (const url of [...parsedUrls, ...storedPending]) {
    if (!url || seen.has(url)) continue;
    seen.add(url);
    merged.push(url);
  }
  return merged;
}

function shopSourceKeysFromUrl(url) {
  const keys = [];
  try {
    const path = new URL(String(url || "")).pathname;
    const vevor = path.match(/p_(\d{6,})/i);
    if (vevor) {
      keys.push(`vevor:${vevor[1]}`);
      const stripped = vevor[1].replace(/^0+/, "");
      if (stripped && stripped !== vevor[1]) keys.push(`vevor:${stripped}`);
    }
    const amazon = path.match(/\/(?:dp|gp\/product|gp\/aw\/d)\/([a-z0-9]{10})/i);
    if (amazon) keys.push(`amazon:${amazon[1].toUpperCase()}`);
  } catch {
    return keys;
  }
  return keys;
}

async function rememberShopSourceKeysFromUrl(url) {
  const extra = shopSourceKeysFromUrl(url);
  if (!extra.length) return;
  const stored = await chrome.storage.local.get("shopKnownSourceKeys");
  const keys = new Set(stored.shopKnownSourceKeys || []);
  for (const key of extra) keys.add(key);
  await chrome.storage.local.set({ shopKnownSourceKeys: [...keys] });
}

const ALREADY_IN_SHOP_MESSAGE = "cette fiche a déjà été capturée (présente dans le shop interne)";
let knownSourcesLoadedAt = 0;
const KNOWN_SOURCES_TTL_MS = 30000;

async function refreshKnownShopSourceKeys({ force = false } = {}) {
  if (!force && Date.now() - knownSourcesLoadedAt < KNOWN_SOURCES_TTL_MS) return;
  const credentials = marketplaceCredentials();
  if (!credentials) return;
  const response = await fetch(`${credentials.serverUrl}/api/ebay/listing-sources/known`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${credentials.shopToken}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      shopId: credentials.shopId,
      marketplaceId: marketplaceId.value || preferredMarketplaceId || undefined,
    }),
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok || !Array.isArray(payload.keys)) return;
  await chrome.storage.local.set({
    shopKnownSourceKeys: payload.keys,
    shopKnownSourceElsewhere: payload.otherMarketplaces || {},
  });
  knownSourcesLoadedAt = Date.now();
}

async function preflightSupplierUrls(urls) {
  const credentials = marketplaceCredentials();
  if (!credentials) throw new Error("Configurez d'abord le shop et son jeton.");
  const response = await fetch(`${credentials.serverUrl}/api/ebay/listing-sources/preflight`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${credentials.shopToken}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      shopId: credentials.shopId,
      marketplaceId: marketplaceId?.value || "",
      urls,
    }),
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok || !Array.isArray(payload.items)) {
    throw new Error(payload.error || `Précontrôle serveur impossible (HTTP ${response.status}).`);
  }
  return payload.items;
}

function guardReasonText(item) {
  const block = item?.activePolicyBlock || {};
  const removal = item?.previousRemovals?.[0] || {};
  return block.policyText || block.policyId || removal.reasonText || removal.reasonCode
    || "Un retrait antérieur existe pour cette référence fournisseur.";
}

function supplierReaddOperatorMessage(guard) {
  return "Ce produit a déjà été retiré. "
    + `Motif : ${guardReasonText(guard)} `
    + "Pour autoriser son nouvel ajout, cochez « J’ai vérifié le motif et je confirme ce nouvel ajout », "
    + "puis cliquez sur « Réessayer la collecte ». Aucune relance automatique ne sera effectuée.";
}

async function assertQueueSupplierGuard(item) {
  const [guard] = await preflightSupplierUrls([item.url]);
  if (guard?.decision === "BLOCK_POLICY") {
    const error = new Error(`Produit bloqué par une policy eBay : ${guardReasonText(guard)}`);
    error.code = "supplier_product_policy_blocked";
    throw error;
  }
  if (guard?.decision === "WARN_READD" && confirmSupplierReadd?.checked) {
    item.readdConfirmed = true;
  }
  if (guard?.decision === "WARN_READD" && !item.readdConfirmed) {
    const reason = supplierReaddOperatorMessage(guard);
    if (supplierGuardWarning) supplierGuardWarning.hidden = false;
    if (supplierGuardReason) supplierGuardReason.textContent = reason;
    const error = new Error(reason);
    error.code = "supplier_product_readd_confirmation_required";
    throw error;
  }
  return guard;
}

function urlMatchesKnownShopKeys(url, keys) {
  const wanted = shopSourceKeysFromUrl(url);
  if (!wanted.length || !keys || typeof keys.has !== "function") return false;
  return wanted.some((key) => keys.has(key));
}

async function urlIsAlreadyInShop(url) {
  await refreshKnownShopSourceKeys({ force: true });
  const refreshed = await chrome.storage.local.get("shopKnownSourceKeys");
  return urlMatchesKnownShopKeys(url, new Set(refreshed.shopKnownSourceKeys || []));
}

async function rejectIfAlreadyInShop(url) {
  if (await urlIsAlreadyInShop(url)) {
    await rememberShopSourceKeysFromUrl(url);
    throw new Error(ALREADY_IN_SHOP_MESSAGE);
  }
}

async function closeCompletedProductChatgpt() {
  if (!workflow?.productDraftId) return;
  try {
    const result = await chrome.runtime.sendMessage({
      type: "CLOSE_COMPLETED_PRODUCT_CHATGPT",
      workflow: {
        productDraftId: workflow.productDraftId,
        shopId: workflow.shopId,
        marketplaceId: workflow.marketplaceId,
        regenerateEbayId: workflow.regenerateEbayId || "",
      },
    });
    if (result?.ok && result.closed) {
      captureQueue.chatTabId = null;
      captureQueue.chatBatchCount = 0;
    }
  } catch (error) {
    console.warn("Unable to close completed product ChatGPT tab", error);
  }
}

async function advanceCaptureQueue(outcome, detail) {
  if (!captureQueue.running) {
    await closeCompletedProductChatgpt();
    return;
  }
  const hold = captureQueue.pauseReason === USER_PAUSE_REASON;
  const item = captureQueue.items[captureQueue.index];
  if (!item) {
    captureQueue.index = Math.max(0, captureQueue.items.length - 1);
    await persistCaptureQueue();
    renderCaptureQueue();
    if (captureQueue.jobId) await runCurrentCaptureQueueItem();
    return;
  }
  await reportDurableCompletion(item, outcome, detail);
  if (captureQueue.kind !== "dom_diagnostic") {
    await closeCompletedProductChatgpt();
  }
  if (item) {
    item.status = outcome;
    item.detail = detail || "";
  }
  if (!hold) {
    captureQueue.paused = false;
    captureQueue.pauseReason = "";
  }
  captureQueue.index += 1;
  await persistCaptureQueue();
  renderCaptureQueue();
  if (captureQueue.index >= captureQueue.items.length) {
    if (captureQueue.jobId) {
      await runCurrentCaptureQueueItem();
      return;
    }
    captureQueue.running = false;
    captureQueue.paused = false;
    captureQueue.pauseReason = "";
    if (captureQueue.kind === "dom_diagnostic") {
      const stored = await chrome.storage.local.get("chatgptDomDiagnosticReport");
      const report = stored.chatgptDomDiagnosticReport || {};
      await chrome.storage.local.set({
        chatgptDomDiagnosticReport: {
          ...report,
          completedAt: new Date().toISOString(),
          completedProducts: captureQueue.items.filter((entry) => entry.status === "done").length,
          queue: captureQueue.items.map((entry) => ({
            ebayId: entry.ebayId || "",
            sourceUrl: entry.url || "",
            marketplaceId: entry.marketplaceId || "",
            status: entry.status,
            detail: entry.detail || "",
          })),
        },
      });
      if (downloadDomDiagnosticButton) downloadDomDiagnosticButton.hidden = false;
      await downloadDomDiagnosticReport();
      if (captureQueue.chatTabId) {
        try {
          await chrome.tabs.remove(captureQueue.chatTabId);
        } catch {
          // L'opérateur a déjà fermé l'onglet de diagnostic.
        }
        captureQueue.chatTabId = null;
      }
      await persistCaptureQueue();
      showStatus(
        `Diagnostic DOM terminé : ${captureQueue.items.length} produit(s), rapport téléchargé.`,
        "success",
      );
      return;
    }
    await persistCaptureQueue();
    renderCaptureQueue();
    const counts = captureQueueCounts();
    const doneLabel = captureQueue.kind === "regenerate" ? "régénérée(s)" : "publiée(s)";
    showStatus(
      `File terminée : ${counts.done || 0} ${doneLabel}, ${counts.skipped || 0} ignorée(s).`,
      "success",
    );
    return;
  }
  if (hold) {
    const next = captureQueue.items[captureQueue.index];
    if (next && next.status !== "done" && next.status !== "skipped") {
      next.status = "waiting";
      next.detail = USER_PAUSE_REASON;
    }
    await persistCaptureQueue();
    renderCaptureQueue();
    showStatus("File en pause. Reprendre pour continuer.", "info");
    return;
  }
  await runCurrentCaptureQueueItem();
}

function captureTargetMatches(actualUrl, expectedUrl) {
  try {
    const actual = new URL(actualUrl);
    const expected = new URL(expectedUrl);
    if (actual.protocol !== "https:") return false;
    const internalAliExpressId = expected.pathname.match(/\/productId\/(\d{8,})(?:\/|$)/i)?.[1];
    const actualAliExpressId = actual.pathname.match(/\/item\/(\d{8,})\.html(?:\/|$)/i)?.[1];
    if (internalAliExpressId || actualAliExpressId) {
      const actualHost = String(actual.hostname || "").toLowerCase().replace(/^www\./, "");
      return Boolean(
        internalAliExpressId
        && actualAliExpressId
        && internalAliExpressId === actualAliExpressId
        && (actualHost === "aliexpress.com" || actualHost.endsWith(".aliexpress.com"))
      );
    }
    const hostOf = (hostname) => String(hostname || "").toLowerCase().replace(/^www\./, "");
    if (hostOf(actual.hostname) !== hostOf(expected.hostname)) return false;
    const amazonAsin = (pathname) => (
      String(pathname || "").match(/\/(?:dp|gp\/product|gp\/aw\/d)\/([A-Z0-9]{10})(?:\/|$)/i)?.[1]
      || ""
    ).toUpperCase();
    const expectedAmazonAsin = amazonAsin(expected.pathname);
    const actualAmazonAsin = amazonAsin(actual.pathname);
    if (expectedAmazonAsin || actualAmazonAsin) {
      return Boolean(expectedAmazonAsin && actualAmazonAsin && expectedAmazonAsin === actualAmazonAsin);
    }
    const token = (
      expected.pathname.match(/p_\d{6,}|\/(?:dp|gp\/product)\/[A-Z0-9]{10}/i)
      || [expected.pathname.replace(/\/+$/, "")]
    )[0];
    return actual.pathname.toLowerCase().includes(String(token).toLowerCase().replace(/\/+$/, ""));
  } catch {
    return false;
  }
}

function pageHasProductMedia() {
  const host = String(location.hostname || "").toLowerCase();
  function vevorList() {
    const value = window.AGGIMAGEANDVIDEOLIST;
    if (Array.isArray(value)) return value;
    if (typeof value === "string") {
      try {
        const parsed = JSON.parse(value);
        return Array.isArray(parsed) ? parsed : [];
      } catch {
        return [];
      }
    }
    return [];
  }
  if (host.includes("vevor.")) {
    const list = vevorList();
    if (list.some((item) => item && (item.origin || item.video || item.src))) return true;
    if (/original_img/i.test(document.documentElement.innerHTML || "")) return true;
    const image = document.querySelector(
      "img[src*='original_img'], img[data-src*='original_img'], .swiper-slide img, .imgBox img, #imgBox img",
    );
    const src = image?.currentSrc || image?.src || image?.getAttribute("data-src") || "";
    if (/^https?:\/\//i.test(src)) return true;
    const og = document.querySelector('meta[property="og:image"]');
    return Boolean(og?.content);
  }
  if (host.includes("amazon.")) {
    const image = document.querySelector(
      "#landingImage, #imgBlkFront, #main-image, #ivLargeImage img, #imgTagWrapperId img",
    );
    const src = image?.currentSrc || image?.src || image?.getAttribute("data-old-hires") || "";
    if (/^https?:\/\//i.test(src)) return true;
    const og = document.querySelector('meta[property="og:image"]');
    return Boolean(og?.content);
  }
  if (host === "aliexpress.com" || host.endsWith(".aliexpress.com")) {
    const html = document.documentElement.innerHTML || "";
    if (/"imagePathList"\s*:\s*\[[^\]]+\]/.test(html)) return true;
    const image = document.querySelector(
      "img[src*='aliexpress-media.com'], img[src*='alicdn.com'], img[data-src*='aliexpress-media.com'], img[data-src*='alicdn.com']",
    );
    const src = image?.currentSrc || image?.src || image?.getAttribute("data-src") || "";
    return /^https?:\/\//i.test(src);
  }
  return document.readyState === "complete";
}

async function pageHasProductMediaInTab(tabId) {
  for (const world of ["MAIN", "ISOLATED"]) {
    try {
      const [{ result }] = await chrome.scripting.executeScript({
        target: { tabId },
        world,
        func: pageHasProductMedia,
      });
      if (result) return true;
    } catch {
      // Isolated world still sees the HTML if MAIN injection is blocked.
    }
  }
  return false;
}

function prepareVevorRichDescription() {
  if (!String(location.hostname || "").toLowerCase().includes("vevor.")) return false;
  const root = document.querySelector("#js-DM_at-goodDescRich, .tepmplate-body, #js-DM_at-goodDescInner");
  if (root && typeof root.scrollIntoView === "function") {
    root.scrollIntoView({ block: "center", inline: "nearest" });
  }
  const scope = root || document;
  for (const img of scope.querySelectorAll("img")) {
    const url = img.getAttribute("data-lazy")
      || img.getAttribute("data-src")
      || img.getAttribute("data-original")
      || "";
    if (/^https?:\/\//i.test(url)) img.setAttribute("src", url);
  }
  return Boolean(root && root.querySelector("img, video, .vevoraplusPC, .vevor-pc-swiperbox"));
}

async function prepareVevorRichDescriptionInTab(tabId, expectedUrl) {
  let host = "";
  try {
    host = new URL(expectedUrl).hostname.toLowerCase();
  } catch {
    host = "";
  }
  if (!host.includes("vevor.")) return;
  try {
    await chrome.scripting.executeScript({
      target: { tabId },
      world: "MAIN",
      func: prepareVevorRichDescription,
    });
  } catch {
    // The description block is optional; gallery capture still proceeds.
  }
  await sleep(1200);
}

async function waitForTabReady(tabId, expectedUrl, timeoutMs = TAB_LOAD_TIMEOUT_MS) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const tab = await chrome.tabs.get(tabId);
    const url = tab.url || tab.pendingUrl || "";
    if (captureTargetMatches(url, expectedUrl) && await pageHasProductMediaInTab(tabId)) {
      await prepareVevorRichDescriptionInTab(tabId, expectedUrl);
      await sleep(400);
      return;
    }
    await sleep(250);
  }
  throw new Error(
    "Timeout chargement de la fiche (images produit). Vérifiez un captcha ou la page, puis Réessayer.",
  );
}

async function loadQueueTabWithRetries(url) {
  let tabId = await openQueueTab(url);
  let lastError = null;
  for (let attempt = 1; attempt <= 1 + TAB_LOAD_RETRY_COUNT; attempt += 1) {
    try {
      if (attempt > 1) {
        showStatus(
          `File ${captureQueue.index + 1}/${captureQueue.items.length} : rechargement de la fiche (${attempt - 1}/${TAB_LOAD_RETRY_COUNT})…`,
        );
        try {
          await chrome.tabs.reload(tabId);
        } catch {
          tabId = await openQueueTab(url);
        }
      }
      await waitForTabReady(tabId, url);
      return tabId;
    } catch (error) {
      lastError = error;
    }
  }
  throw lastError || new Error(
    "Timeout chargement de la fiche (images produit). Vérifiez un captcha ou la page, puis Réessayer.",
  );
}

function isMissingProductImageError(error) {
  const message = error instanceof Error ? error.message : String(error || "");
  return /no usable product image/i.test(message);
}

async function waitForTabUrl(tabId, match, timeoutMs = 8000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const tab = await chrome.tabs.get(tabId);
      const url = tab.url || tab.pendingUrl || "";
      if (tab.status === "complete" && match(url)) return tab;
    } catch {
      return null;
    }
    await sleep(150);
  }
  return null;
}

async function resetSourceTabToBlank() {
  const tabId = captureQueue.tabId;
  if (!tabId) return;
  try {
    await chrome.tabs.update(tabId, { url: "about:blank", active: true });
    await waitForTabUrl(tabId, (url) => url === "about:blank");
    await sleep(400);
  } catch {
    captureQueue.tabId = null;
  }
}

async function closeAndReopenChatgpt() {
  const ids = [...new Set([captureQueue.chatTabId, chatgptJob?.tabId].filter(Boolean))];
  for (const tabId of ids) {
    try {
      await chrome.tabs.remove(tabId);
    } catch {
      // L'onglet ChatGPT a déjà été fermé.
    }
  }
  captureQueue.chatTabId = null;
  captureQueue.chatBatchCount = 0;
  chatgptJob = null;
  await chrome.storage.local.set({ chatgptJob: null, chatgptPendingJob: null });
  const tab = await chrome.tabs.create({
    url: "https://chatgpt.com/?temporary-chat=true",
    active: true,
  });
  captureQueue.chatTabId = tab.id;
  await persistCaptureQueue();
  await sleep(400);
  return tab.id;
}

async function recoverMissingProductImages(sourceUrl) {
  showStatus("Images produit introuvables après 3 relances : page blanche, nouvel onglet ChatGPT…");
  await resetSourceTabToBlank();
  await closeAndReopenChatgpt();
  if (sourceUrl) await openQueueTab(sourceUrl);
}

async function openQueueTab(url) {
  if (captureQueue.tabId) {
    try {
      await chrome.tabs.get(captureQueue.tabId);
      await chrome.tabs.update(captureQueue.tabId, { url, active: true });
      return captureQueue.tabId;
    } catch {
      captureQueue.tabId = null;
    }
  }
  const tab = await chrome.tabs.create({ url, active: true });
  captureQueue.tabId = tab.id;
  await persistCaptureQueue();
  return tab.id;
}

async function startCaptureQueue() {
  await discardStaleWorkflow();
  if (captureQueueCanResume()) {
    await resumeCaptureQueue();
    return;
  }
  if (captureQueue.running) {
    throw new Error("Une file est déjà en cours. Arrêtez-la ou utilisez Réessayer.");
  }
  if (isUsableListingWorkflow()) {
    throw new Error("Terminez ou réinitialisez la fiche en cours avant de démarrer une file.");
  }
  const parsed = parseCaptureQueueInput(bulkCaptureUrls?.value || "");
  const merged = mergeCaptureQueueUrls(parsed.items);
  if (!merged.length) {
    throw new Error("Aucune URL Amazon/VEVOR HTTPS valide dans la liste.");
  }
  if (merged.length > MAX_BULK_CAPTURE) {
    throw new Error(`La file bulk accepte au maximum ${MAX_BULK_CAPTURE} URLs.`);
  }
  const guards = await preflightSupplierUrls(merged);
  const blocked = guards.filter((item) => item.decision === "BLOCK_POLICY");
  if (blocked.length) {
    throw new Error(`${blocked.length} produit(s) bloqué(s) par une policy eBay : ${guardReasonText(blocked[0])}`);
  }
  const warned = new Map(guards.filter((item) => item.decision === "WARN_READD").map((item) => [item.url, item]));
  if (warned.size && !confirmSupplierReadd?.checked) {
    if (supplierGuardWarning) supplierGuardWarning.hidden = false;
    if (supplierGuardReason) {
      supplierGuardReason.textContent = warned.size === 1
        ? supplierReaddOperatorMessage(warned.values().next().value)
        : `${warned.size} produits ont déjà été retirés. ${supplierReaddOperatorMessage(warned.values().next().value)}`;
    }
    throw new Error(
      "Action opérateur requise : vérifiez le motif, cochez la confirmation de nouvel ajout, puis relancez. Aucune relance automatique n’a été lancée.",
    );
  }
  captureQueue = emptyCaptureQueueState({
    items: merged.map((url) => ({ url, status: "pending", detail: "",
      readdConfirmed: warned.has(url) && Boolean(confirmSupplierReadd?.checked) })),
    running: true,
    tabId: captureQueue.tabId || null,
  });
  // The operator acknowledgement applies only to the queue being created. It
  // must never silently authorize a later, unrelated supplier product.
  if (confirmSupplierReadd) confirmSupplierReadd.checked = false;
  if (supplierGuardWarning) supplierGuardWarning.hidden = true;
  await createDurableBulkJob();
  await persistCaptureQueue();
  renderCaptureQueue();
  if (parsed.rejected.length) {
    showStatus(`${parsed.rejected.length} ligne(s) ignorée(s). Démarrage de ${merged.length} URL(s)…`);
  }
  await refreshKnownShopSourceKeys({ force: true });
  await runCurrentCaptureQueueItem();
}

async function resumeCaptureQueue() {
  await discardStaleWorkflow();
  if (await retryCurrentAssistedQueueStep()) return;
  if (captureQueue.jobId && !captureQueue.running && captureQueue.items.some((item) => (
    item.status === "failed" || item.status === "needs_action"
  ))) {
    await bulkApiRequest(`/api/ebay/bulk-jobs/${captureQueue.jobId}/retry-failed`, {});
    for (const failed of captureQueue.items) {
      if (failed.status !== "failed" && failed.status !== "needs_action") continue;
      failed.status = "pending";
      failed.detail = "Relance demandée.";
      delete failed.bulkItemId;
      delete failed.correlationId;
      delete failed.bulkReported;
    }
    captureQueue.index = 0;
  }
  if (await skipQueueItemForEbayPolicy({ message: workflow?.lastError })) return;
  if (isUsableListingWorkflow() && operatorInterventionReason()) {
    throw new Error("Terminez d'abord la fiche en cours (confirmation eBay, champs ou ChatGPT).");
  }
  if (!captureQueue.items.length || !captureQueueHasUnfinishedItems()) {
    if (!captureQueue.running && captureQueue.kind !== "regenerate") {
      await startCaptureQueue();
      return;
    }
    throw new Error("Aucune URL restante dans la file.");
  }
  captureQueue.running = true;
  captureQueue.paused = false;
  captureQueue.pauseReason = "";
  const item = captureQueue.items[captureQueue.index];
  if (isUsableListingWorkflow()) {
    if (captureQueue.jobId && !workflowMatchesQueueItem(item)) {
      await persistCaptureQueue();
      renderCaptureQueue();
      await runCurrentCaptureQueueItem();
      return;
    }
    if (item && item.status !== "done" && item.status !== "skipped") {
      item.status = "running";
      item.detail = "";
    }
    await persistCaptureQueue();
    renderCaptureQueue();
    await advanceAssistedWorkflow();
    return;
  }
  if (item && item.status !== "done" && item.status !== "skipped") {
    item.status = "pending";
    item.detail = "";
  }
  await persistCaptureQueue();
  renderCaptureQueue();
  await refreshKnownShopSourceKeys({ force: true });
  await runCurrentCaptureQueueItem();
}

async function resumeCaptureQueueFromUi() {
  if (queueResumeInFlight) return;
  queueResumeInFlight = true;
  renderCaptureQueue();
  try {
    await resumeCaptureQueue();
  } finally {
    queueResumeInFlight = false;
    renderCaptureQueue();
  }
}

async function retryCurrentAssistedQueueStep() {
  if (!captureQueueCanRetryCurrentStep()) return false;
  let item = captureQueue.items[captureQueue.index];
  if (!item) return false;

  if (captureQueue.jobId && item.bulkItemId && (
    item.bulkReported || item.status === "failed" || item.status === "needs_action"
  )) {
    await bulkApiRequest(`/api/ebay/bulk-job-items/${item.bulkItemId}/retry`, {});
    delete item.bulkItemId;
    delete item.correlationId;
    delete item.bulkReported;
    item.status = "pending";
    item.detail = "Relance de l'étape demandée.";
    await persistCaptureQueue();
    item = await ensureDurableBulkClaim();
    if (!item) throw new Error("L'étape n'a pas pu être réarmée côté serveur.");
  }

  captureQueue.running = true;
  captureQueue.paused = false;
  captureQueue.pauseReason = "";
  item.status = "running";
  item.detail = "Relance de l'étape en cours.";
  assistantNeedsManual = false;
  await persistCaptureQueue();
  await saveWorkflow({
    ...workflow,
    assistedChain: null,
    assistantNeedsManual: false,
    lastError: null,
    lastErrorCode: null,
  }, { syncResponses: false });
  renderCaptureQueue();

  if (workflow?.draftId) {
    await advanceAssistedWorkflow();
    return true;
  }
  const categoryReady = isCategoryShapedJson(currentCategoryJson());
  if (chatgptJob?.kind === "listing" && categoryReady) {
    await retryListingStep();
  } else {
    await retryCategoryStep();
  }
  return true;
}

async function skipCaptureQueueItem() {
  await discardStaleWorkflow();
  if (isUsableListingWorkflow() && operatorInterventionReason()) {
    throw new Error("Terminez la fiche en cours avant de passer à l'URL suivante.");
  }
  if (!captureQueue.items.length || !captureQueueHasUnfinishedItems()) {
    throw new Error("Aucune URL restante dans la file.");
  }
  captureQueue.running = true;
  captureQueue.paused = false;
  captureQueue.pauseReason = "";
  await persistCaptureQueue();
  await advanceCaptureQueue("skipped", "URL passée (chargement fiche).");
}

async function runCurrentCaptureQueueItem() {
  if (bulkQueueRunInFlight) {
    bulkQueueRunRequested = true;
    const current = captureQueue.items[captureQueue.index];
    reportBulkCaptureEvent(
      current,
      "capture_run_coalesced",
      "queue_dispatch",
      "duplicate run request coalesced while the current item is already running",
    );
    return;
  }
  bulkQueueRunInFlight = true;
  try {
    await runCurrentCaptureQueueItemOnce();
  } finally {
    bulkQueueRunInFlight = false;
    if (bulkQueueRunRequested) {
      bulkQueueRunRequested = false;
      setTimeout(() => {
        runCurrentCaptureQueueItem().catch((error) => showStatus(error.message, "error"));
      }, 0);
    }
  }
}

async function runCurrentCaptureQueueItemOnce() {
  if (captureQueue.paused) {
    const pausedItem = captureQueue.items[captureQueue.index];
    if (pausedItem && pausedItem.status !== "done" && pausedItem.status !== "skipped") {
      pausedItem.status = "waiting";
      pausedItem.detail = captureQueue.pauseReason || USER_PAUSE_REASON;
    }
    await persistCaptureQueue();
    renderCaptureQueue();
    return;
  }
  const item = await ensureDurableBulkClaim();
  if (!item) {
    return;
  }
  if (isUsableListingWorkflow() && workflowMatchesQueueItem(item)) {
    item.status = "running";
    item.detail = "Reprise du traitement déjà commencé.";
    captureQueue.paused = false;
    captureQueue.pauseReason = "";
    await persistCaptureQueue();
    renderCaptureQueue();
    await advanceAssistedWorkflow();
    return;
  }
  if (isUsableListingWorkflow()) {
    await resetCaptureInputs();
  } else {
    await discardStaleWorkflow();
  }
  if (captureQueue.kind === "regenerate" && item.ebayId) {
    const optionsAtItemStart = regenerationOptionsFromUi();
    if (captureQueue.campaignType === "title_powerup") {
      optionsAtItemStart.optimizeTitle = true;
      optionsAtItemStart.regenerateDescription = false;
      optionsAtItemStart.refreshSupplier = false;
    } else if (captureQueue.campaignType === "supplier_description_restore_20261130") {
      optionsAtItemStart.optimizeTitle = false;
      optionsAtItemStart.reevaluateCategory = false;
      optionsAtItemStart.regenerateDescription = true;
      optionsAtItemStart.refreshSupplier = true;
      optionsAtItemStart.humanReview = false;
    }
    if (
      !optionsAtItemStart.optimizeTitle
      && !optionsAtItemStart.reevaluateCategory
      && !optionsAtItemStart.regenerateDescription
      && !optionsAtItemStart.refreshSupplier
    ) {
      await pauseCaptureQueue("Cochez au moins un élément à traiter.");
      return;
    }
    // Snapshot the live controls once per item. Changing a checkbox while an
    // item is running applies to the next item, never halfway through this one.
    item.regenerationOptions = { ...optionsAtItemStart };
  }
  item.status = "running";
  item.detail = "";
  captureQueue.paused = false;
  captureQueue.pauseReason = "";
  await persistCaptureQueue();
  renderCaptureQueue();
  showStatus(`File ${captureQueue.index + 1}/${captureQueue.items.length} : chargement de la fiche…`);
  try {
    if (!item.ebayId) {
      await assertQueueSupplierGuard(item);
      await rejectIfAlreadyInShop(item.url);
    }
    if (item.ebayId && item.regenerationOptions && !item.regenerationOptions.refreshSupplier) {
      const resolved = await resolveListingForRegeneration(item.listingUrl || item.ebayId);
      await startRegenerationFromStoredSource(resolved, item.regenerationOptions);
      return;
    }
    let lastError = null;
    for (let attempt = 0; attempt <= STEP_AUTO_RETRY_LIMIT; attempt += 1) {
      const attemptNumber = attempt + 1;
      const attemptStartedAt = Date.now();
      let tabId = null;
      try {
        await reportBulkCaptureEvent(
          item,
          "capture_attempt_started",
          "page_open",
          `attempt=${attemptNumber}/${STEP_AUTO_RETRY_LIMIT + 1}; source=${item.url}`,
        );
        if (attempt > 0) {
          const previousError = lastError instanceof Error ? lastError.message : String(lastError || "inconnue");
          showStatus(
            `Collecte fournisseur : relance ${attempt}/${STEP_AUTO_RETRY_LIMIT} après « ${previousError} »…`,
          );
          await sleep(1000);
        }
        if (attempt === STEP_AUTO_RETRY_LIMIT && lastError && isMissingProductImageError(lastError)) {
          await recoverMissingProductImages(item.url);
        }
        tabId = await loadQueueTabWithRetries(item.url);
        const readyTab = await chrome.tabs.get(tabId);
        await reportBulkCaptureEvent(
          item,
          "capture_page_ready",
          "page_ready",
          `attempt=${attemptNumber}/${STEP_AUTO_RETRY_LIMIT + 1}; tab_id=${tabId}; observed_url=${String(readyTab?.url || readyTab?.pendingUrl || "").replace(/[?#].*$/, "")}`,
          Date.now() - attemptStartedAt,
        );
        const captureTelemetry = await captureFromTab(
          tabId,
          item.ebayId
            ? {
              regenerateEbayId: String(item.ebayId),
              expectedSourceUrl: item.url,
              regenerationOptions: item.regenerationOptions || null,
            }
            : {},
        );
        await reportBulkCaptureEvent(
          item,
          "capture_attempt_succeeded",
          "capture_complete",
          `attempt=${attemptNumber}/${STEP_AUTO_RETRY_LIMIT + 1}; tab_id=${tabId}; telemetry=${JSON.stringify(captureTelemetry)}`,
          Date.now() - attemptStartedAt,
        );
        return;
      } catch (error) {
        lastError = error;
        const message = error instanceof Error ? error.message : String(error);
        await reportBulkCaptureEvent(
          item,
          "capture_attempt_failed",
          tabId ? "dom_capture" : "page_open",
          `attempt=${attemptNumber}/${STEP_AUTO_RETRY_LIMIT + 1}; tab_id=${tabId || "none"}; error=${message}`,
          Date.now() - attemptStartedAt,
        );
        if (
          (/déjà été capturée/.test(message) && !item.ebayId)
          || isOperatorOnlyError(error)
          || error?.code === "post_json_failure"
        ) throw error;
        if (attempt >= STEP_AUTO_RETRY_LIMIT) throw error;
        if (isMissingProductImageError(error)) {
          showStatus(
            `File ${captureQueue.index + 1}/${captureQueue.items.length} : images pas encore prêtes, relance automatique ${attempt + 1}/${STEP_AUTO_RETRY_LIMIT}…`,
          );
        }
      }
    }
    if (lastError) throw lastError;
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    if (error?.code === "supplier_product_policy_blocked") {
      await advanceCaptureQueue("skipped", message);
      return;
    }
    if (error?.code === "supplier_product_readd_confirmation_required") {
      if (captureQueue.jobId) {
        let reported;
        try {
          reported = await reportDurableFailure(item, error, "supplier_guard");
        } catch (reportError) {
          await pauseCaptureQueue(
            `Erreur globale de persistance de la file : ${reportError instanceof Error ? reportError.message : String(reportError)}`,
          );
          return;
        }
        item.status = reported?.job?.itemDisposition || "needs_action";
        item.detail = `${message} — cochez la confirmation puis relancez ce produit.`;
        captureQueue.running = true;
        captureQueue.paused = false;
        captureQueue.pauseReason = "";
        captureQueue.index += 1;
        await persistCaptureQueue();
        renderCaptureQueue();
        showStatus(
          "Produit mis en attente de confirmation ; la file poursuit avec le produit suivant.",
          "info",
        );
        await runCurrentCaptureQueueItem();
        return;
      }
      await pauseCaptureQueue(message);
      return;
    }
    if (/déjà été capturée/.test(message) && !item.ebayId) {
      await rememberShopSourceKeysFromUrl(item.url);
      await advanceCaptureQueue("skipped", message);
      return;
    }
    if (
      error?.code === "prompt_retry_exhausted"
      || error?.code === "step_retry_exhausted"
    ) {
      await continueAfterExhaustedLlmRetries(item, error);
      return;
    }
    if (
      error?.code === "post_json_failure"
      || error?.code === "image_upload_timeout"
      || error?.code === "generation_in_progress"
      || error?.code === "composer_submit_unavailable"
      || error?.code === "prompt_not_accepted"
    ) {
      await pauseCaptureQueue(message);
      return;
    }
    await discardStaleWorkflow();
    if (captureQueue.jobId) {
      let reported;
      try {
        reported = await reportDurableFailure(item, error, "capture");
      } catch (reportError) {
        await pauseCaptureQueue(
          `Erreur globale de persistance de la file : ${reportError instanceof Error ? reportError.message : String(reportError)}`,
        );
        return;
      }
      const decision = reported?.decision || {};
      if (decision.scope === "global" || decision.action === "block_job") {
        await pauseCaptureQueue(`Erreur globale : ${message}`);
        return;
      }
      if (error?.code === "needs_login" || decision.code === "chatgpt_login_required") {
        item.status = reported?.job?.itemDisposition || "retry_wait";
        item.detail = `${message} — cette extension est en pause ; les autres peuvent continuer.`;
        await persistCaptureQueue();
        renderCaptureQueue();
        await pauseCaptureQueue(
          "Connexion ChatGPT requise sur cette extension. La file serveur reste disponible pour les autres extensions.",
        );
        return;
      }
      const disposition = reported?.job?.itemDisposition || "failed";
      item.status = disposition;
      item.detail = disposition === "retry_wait"
        ? `${message} — relance automatique planifiée.`
        : `${message} — produit conservé pour relance.`;
      captureQueue.index += 1;
      await persistCaptureQueue();
      renderCaptureQueue();
      await runCurrentCaptureQueueItem();
      return;
    }
    await pauseCaptureQueue(`${message} 3 relances automatiques échouées. Réessayer la collecte.`);
  }
}

async function loadCaptureQueue() {
  const stored = await chrome.storage.local.get("captureQueue");
  if (stored.captureQueue && Array.isArray(stored.captureQueue.items)) {
    captureQueue = emptyCaptureQueueState({
      items: stored.captureQueue.items,
      index: Number(stored.captureQueue.index) || 0,
      running: Boolean(stored.captureQueue.running),
      paused: Boolean(stored.captureQueue.paused),
      pauseReason: stored.captureQueue.pauseReason || "",
      kind: stored.captureQueue.kind,
      tabId: stored.captureQueue.tabId || null,
      chatTabId: stored.captureQueue.chatTabId || null,
      chatBatchCount: Number(stored.captureQueue.chatBatchCount) || 0,
      jobId: Number(stored.captureQueue.jobId) || null,
      workerId: stored.captureQueue.workerId || "",
      nextRetryAt: Number(stored.captureQueue.nextRetryAt) || null,
      requestId: stored.captureQueue.requestId || "",
      campaignType: stored.captureQueue.campaignType || "",
      campaignSummary: stored.captureQueue.campaignSummary || null,
    });
    const currentItem = captureQueue.items[captureQueue.index];
    if (
      currentItem?.status === "waiting"
      && (captureQueue.paused || captureQueue.pauseReason || currentItem.detail)
    ) {
      captureQueue.running = true;
      captureQueue.paused = true;
      captureQueue.pauseReason = captureQueue.pauseReason || currentItem.detail || "";
    }
  }
  if (bulkCaptureUrls && captureQueue.items.length && !bulkCaptureUrls.value.trim() && captureQueue.kind === "capture") {
    bulkCaptureUrls.value = captureQueue.items.map((item) => item.url).join("\n");
  }
  renderCaptureQueue();
}

function applyStoredCaptureQueue(next) {
  if (!next || !Array.isArray(next.items)) return;
  captureQueue = emptyCaptureQueueState({
    items: next.items,
    index: Number(next.index) || 0,
    running: Boolean(next.running),
    paused: Boolean(next.paused),
    pauseReason: next.pauseReason || "",
    kind: next.kind,
    tabId: next.tabId || null,
    chatTabId: next.chatTabId || null,
    chatBatchCount: Number(next.chatBatchCount) || 0,
    jobId: Number(next.jobId) || null,
    workerId: next.workerId || "",
    nextRetryAt: Number(next.nextRetryAt) || null,
    requestId: next.requestId || "",
    campaignType: next.campaignType || "",
    campaignSummary: next.campaignSummary || null,
  });
  if (bulkCaptureUrls && document.activeElement !== bulkCaptureUrls && captureQueue.kind === "capture") {
    bulkCaptureUrls.value = captureQueue.items.map((item) => item.url).join("\n");
  }
  renderCaptureQueue();
}

async function saveSettings(requireMarketplace = false) {
  const settings = normalizedSettings(requireMarketplace);
  await chrome.storage.local.set(settings);
  showStatus("Configuration enregistree dans ce navigateur.", "success");
  return settings;
}

async function refreshShopOverview() {
  const credentials = marketplaceCredentials();
  if (!credentials) {
    shopOverview.hidden = true;
    shopModeOutput.textContent = "";
    shopProductsOutput.replaceChildren();
    shopDraftsOutput.textContent = "";
    manualCsvImport.hidden = true;
    sourceAssociation.hidden = true;
    return null;
  }
  refreshShopOverviewButton.disabled = true;
  try {
    const response = await fetch(`${credentials.serverUrl}/api/shops/overview`, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${credentials.shopToken}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ shopId: credentials.shopId }),
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(payload.error || `Erreur serveur HTTP ${response.status}`);
    }
    const manualMode = payload.enrollmentMode === "manual_csv";
    shopOverview.hidden = !manualMode;
    manualCsvImport.hidden = !manualMode;
    shopModeOutput.textContent = manualMode
      ? "Mode NO API : importez les annonces depuis Seller Hub, une marketplace à la fois."
      : "";
    shopProductsOutput.replaceChildren();
    shopDraftsOutput.textContent = "";
    if (manualMode) {
      captureButton.disabled = true;
      marketplaceStatusOutput.textContent =
        "Mode NO API : importez les annonces depuis Seller Hub ci-dessous.";
    }
    const discoveredListings = payload.discoveredListings || payload.manualListings || [];
    renderSourceAssociation(discoveredListings);
    return payload;
  } finally {
    refreshShopOverviewButton.disabled = false;
  }
}

function renderSourceAssociation(discoveredListings) {
  const available = (discoveredListings || []).filter((listing) =>
    listing.linkStatus === "untracked" &&
    listing.remoteState === "active" &&
    listing.updatesBlocked !== true
  );
  sourceAssociation.hidden = available.length === 0 && !associationTrackingEbayId;
  existingListing.replaceChildren();
  for (const listing of available) {
    const title = String(listing.title || "Annonce sans titre").slice(0, 72);
    existingListing.append(
      new Option(`${listing.marketplaceId} · ${listing.ebayId} · ${title}`, listing.ebayId),
    );
  }
  if (!available.length && !associationTrackingEbayId) {
    associationPreview = null;
    associationPreviewOutput.hidden = true;
    confirmAssociationButton.hidden = true;
    associationProgress.textContent = "";
  }
}

async function associationRequest(method, page, extraPayload = {}) {
  const credentials = marketplaceCredentials();
  if (!credentials) throw new Error("Shop ID et token requis.");
  if (!existingListing.value) throw new Error("Sélectionnez une annonce eBay non suivie.");
  const response = await fetch(
    `${credentials.serverUrl}/api/shops/listings/source-association`,
    {
      method,
      headers: {
        Authorization: `Bearer ${credentials.shopToken}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        shopId: credentials.shopId,
        ebayId: existingListing.value,
        url: page.url,
        html: page.html,
        ...extraPayload,
      }),
    },
  );
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(payload.error || `Erreur serveur HTTP ${response.status}`);
  }
  return payload;
}

async function previewCurrentSourceAssociation() {
  previewAssociationButton.disabled = true;
  associationPreview = null;
  confirmAssociationButton.hidden = true;
  associationPreviewOutput.hidden = true;
  associationProgress.textContent = "Lecture et validation de la fiche fournisseur…";
  try {
    const page = await readCurrentPage();
    allowedProviderForUrl(page.url);
    const payload = await associationRequest("POST", page);
    associationPreview = payload.preview;
    associationPreviewOutput.textContent =
      `Source : ${associationPreview.sourceTitle}\n` +
      `${associationPreview.providerId} · ${associationPreview.sourceId}\n` +
      `Annonce : ${associationPreview.listingTitle}\n` +
      `${associationPreview.marketplaceId} · Item ${associationPreview.ebayId}\n` +
      (associationPreview.existingReference
        ? `Fiche fournisseur déjà présente dans le catalogue interne : ${associationPreview.existingReference}`
        : "Annonce eBay existante, mais fiche fournisseur absente du catalogue interne : elle sera créée puis associée après confirmation.");
    associationPreviewOutput.hidden = false;
    confirmAssociationButton.hidden = false;
    associationProgress.textContent =
      "Vérification terminée. Relisez les deux identités avant de confirmer.";
  } finally {
    previewAssociationButton.disabled = false;
  }
}

async function confirmCurrentSourceAssociation() {
  if (!associationPreview) return;
  const accepted = window.confirm(
    `Associer définitivement la source ${associationPreview.sourceId} ` +
    `à l'annonce eBay ${associationPreview.ebayId} ?\n\n` +
    "Cette action modifie uniquement la base locale et programme un contrôle fournisseur.",
  );
  if (!accepted) return;
  confirmAssociationButton.disabled = true;
  associationProgress.textContent = "Association locale en cours…";
  try {
    const page = await readCurrentPage();
    allowedProviderForUrl(page.url);
    const payload = await associationRequest("PUT", page, {
      confirm: true,
      expectedSourceId: associationPreview.sourceId,
      expectedSourceUrl: associationPreview.sourceUrl,
    });
    const reference = payload.association.reference;
    associationTrackingEbayId = payload.association.ebayId;
    associationPreviewOutput.hidden = true;
    confirmAssociationButton.hidden = true;
    associationProgress.textContent =
      `${reference} associé. Premier contrôle fournisseur : en attente ` +
      "(lancé automatiquement sous 5 minutes). Aucune écriture eBay effectuée.";
    showStatus(
      `Annonce ${payload.association.ebayId} associée à ${reference}. ` +
      "La synchronisation reste bloquée jusqu'au contrôle fournisseur.",
      "success",
    );
    startAssociationStatusPolling(payload.association.ebayId);
    await refreshShopOverview();
  } finally {
    confirmAssociationButton.disabled = false;
  }
}

function sourceCheckMessage(sourceCheck) {
  if (!sourceCheck) return "Contrôle fournisseur non planifié.";
  const labels = {
    pending: "en attente du dispatcher (moins de 5 minutes)",
    running: "en cours",
    retrying: "CAPTCHA détecté, nouvelle tentative planifiée",
    completed: "réussi — l'annonce peut désormais être synchronisée",
    failed: "échoué — l'annonce reste exclue des mises à jour",
  };
  return `Premier contrôle fournisseur : ${labels[sourceCheck.status] || sourceCheck.status}.`;
}

function startAssociationStatusPolling(ebayId) {
  associationTrackingEbayId = ebayId;
  if (associationStatusTimer) clearInterval(associationStatusTimer);
  let attempts = 0;
  const poll = async () => {
    attempts += 1;
    const credentials = marketplaceCredentials();
    if (!credentials) return;
    try {
      const response = await fetch(`${credentials.serverUrl}/api/shops/listings`, {
        method: "POST",
        headers: {
          Authorization: `Bearer ${credentials.shopToken}`,
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ shopId: credentials.shopId }),
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) return;
      const listing = (payload.listings || []).find((item) => item.ebayId === ebayId);
      if (!listing) return;
      associationProgress.textContent = sourceCheckMessage(listing.sourceCheck);
      if (["completed", "failed"].includes(listing.sourceCheck?.status) || attempts >= 20) {
        clearInterval(associationStatusTimer);
        associationStatusTimer = null;
      }
    } catch {
      // A temporary local/API error must not restart or duplicate the scrape.
    }
  };
  poll();
  associationStatusTimer = setInterval(poll, 15000);
}

async function importManualListings() {
  const credentials = marketplaceCredentials();
  if (!credentials) throw new Error("Shop ID et token requis.");
  const file = manualListingFile.files?.[0];
  if (!file) throw new Error("Sélectionnez un export CSV Seller Hub.");
  const form = new FormData();
  form.append("shopId", String(credentials.shopId));
  form.append("marketplaceId", manualImportMarketplace.value);
  form.append("file", file, file.name);
  importManualListingsButton.disabled = true;
  try {
    const response = await fetch(
      `${credentials.serverUrl}/api/shops/manual-listings/import`,
      {
        method: "POST",
        headers: { Authorization: `Bearer ${credentials.shopToken}` },
        body: form,
      },
    );
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(payload.error || `Erreur serveur HTTP ${response.status}`);
    }
    showStatus(
      `${payload.imported} annonce(s) importée(s) : ${payload.linked} liée(s), ` +
      `${payload.unlinked} source(s) fournisseur à associer.`,
      "success",
    );
    manualListingFile.value = "";
    await refreshShopOverview();
  } finally {
    importManualListingsButton.disabled = false;
  }
}

async function loadWorkflow() {
  const stored = await chrome.storage.local.get(["listingAssistantWorkflow", "chatgptJob"]);
  workflow = stored.listingAssistantWorkflow || null;
  chatgptJob = stored.chatgptJob || null;
  assistantNeedsManual = workflow?.assistantNeedsManual === true;
  const staleChain = workflow?.assistedChain === "running" && !chatgptJobRunning();
  if (staleChain) {
    workflow = { ...workflow, assistedChain: null };
    await chrome.storage.local.set({ listingAssistantWorkflow: workflow });
  }
  const chainDone = chatgptJob?.status === "done" &&
    !workflow?.assistedChain &&
    !chatgptJob.tabId;
  if (chainDone) {
    chatgptJob = null;
    await chrome.storage.local.set({ chatgptJob: null });
  }
  renderWorkflow();
  await discardStaleWorkflow();
}

async function saveWorkflow(nextWorkflow, options = {}) {
  workflow = nextWorkflow;
  await chrome.storage.local.set({ listingAssistantWorkflow: workflow });
  renderWorkflow(options);
}

async function replaceWorkflowForCapturedProduct(nextWorkflow) {
  // The new workflow and the cleared ChatGPT state must become visible
  // together. Otherwise rendering the new product with the preceding job's
  // error can fail it before its first prompt is submitted.
  workflow = nextWorkflow;
  chatgptJob = null;
  assistantNeedsManual = false;
  await chrome.storage.local.set({
    listingAssistantWorkflow: workflow,
    chatgptJob: null,
    chatgptPendingJob: null,
  });
  renderWorkflow();
}

function jsonResponseFieldFocused() {
  return document.activeElement === categoryResponseInput
    || document.activeElement === listingResponseInput;
}

function syncStoredJsonResponse(input, storedText, validator) {
  const stored = String(storedText || "");
  const storedJson = tryParseAssistantObject(stored);
  const activelyEditing = document.activeElement === input && manuallyEditedJsonFields.has(input);
  if (activelyEditing) return;
  if (validator(storedJson) || !input.value.trim()) input.value = stored;
}

function publicationNeedsResume() {
  if (!workflow?.draftId) return false;
  const status = workflow.publicationStatus;
  if (status === "NEEDS_REVIEW") return false;
  if (!status) return true;
  if (status === "CREATING_EBAY_DRAFT") return true;
  if (workflow.needsPreparePublication && (status === "VALIDATING" || status === "ESTIMATING_FEES")) {
    return true;
  }
  return false;
}

function chatgptJobRunning() {
  if (assistantNeedsManual || workflow?.assistantNeedsManual) return false;
  return Boolean(chatgptJob?.status) &&
    !["done", "error", "needs_login"].includes(chatgptJob.status);
}

function renderChatgptJob() {
  categoryChatProgress.textContent = "";
  listingChatProgress.textContent = "";
  if (!chatgptJob) return;
  let label = chatgptJob.status === "error"
    ? (chatgptJob.error || "Extraction ChatGPT impossible.")
    : (CHATGPT_JOB_LABELS[chatgptJob.status] || chatgptJob.error || "");
  if (
    (assistantNeedsManual || workflow?.assistantNeedsManual)
    && workflow?.lastErrorCode
    && workflow?.lastError
  ) {
    label = `Échec de validation : ${workflow.lastError}`;
  }
  if (label && chatgptJob.startedAt && chatgptJobRunning()) {
    label += ` · ${Math.max(0, Math.floor((Date.now() - chatgptJob.startedAt) / 1000))} s`;
  }
  if (chatgptJob.kind === "listing") {
    listingChatProgress.textContent = label;
  } else {
    categoryChatProgress.textContent = label;
  }
}

function renderWorkflow(options = {}) {
  const syncResponses = options.syncResponses !== false;
  assistantWorkflow.hidden = !workflow;
  if (!workflow) {
    if (!jsonResponseFieldFocused()) {
      categoryResponseInput.value = "";
      listingResponseInput.value = "";
    }
    if (categoryPromptInput) categoryPromptInput.value = "";
    if (listingPromptInput) listingPromptInput.value = "";
    categoryChatProgress.textContent = "";
    listingChatProgress.textContent = "";
    if (assistantAutoProgress) assistantAutoProgress.textContent = "";
    if (resumePublicationButton) resumePublicationButton.hidden = true;
    if (assistantManual) {
      assistantManual.hidden = true;
      assistantManual.open = false;
    }
    if (assistantStepList) assistantStepList.hidden = true;
    publicationWorkflow.hidden = true;
    return;
  }
  const titleOnly = isTitleOnlyRegeneration(workflow);
  if (categoryStepTitle) {
    categoryStepTitle.textContent = titleOnly
      ? "2. Catégorie existante conservée (sans appel IA)"
      : "2. JSON catégorie";
  }
  if (categoryResponseLabel) {
    categoryResponseLabel.textContent = titleOnly
      ? "Catégorie actuelle réutilisée"
      : "Réponse JSON catégorie";
  }
  if (retryCategoryStepButton) retryCategoryStepButton.hidden = titleOnly;
  if (listingStepTitle) listingStepTitle.textContent = titleOnly ? "3. JSON titre" : "3. JSON champs";
  if (retryListingStepButton) {
    retryListingStepButton.textContent = titleOnly ? "Relancer le titre" : "Relancer les champs";
  }
  if (listingResponseLabel) {
    listingResponseLabel.textContent = titleOnly ? "Réponse JSON du titre" : "Réponse JSON des champs";
  }
  if (listingResponseInput) {
    listingResponseInput.placeholder = titleOnly
      ? '{"title":"..."}'
      : '{"title":"...","aspects":[...]}';
  }
  workflowIdentity.textContent =
    `Produit #${workflow.productDraftId} · ${workflow.providerLabel} · ${workflow.marketplaceId}`;
  if (categoryPromptInput) categoryPromptInput.value = workflow.categoryPrompt || "";
  if (listingPromptInput) listingPromptInput.value = workflow.listingPrompt || "";
  if (syncResponses) {
    syncStoredJsonResponse(
      categoryResponseInput, workflow.categoryResponseText, isCategoryShapedJson,
    );
    syncStoredJsonResponse(
      listingResponseInput,
      workflow.listingResponseText,
      (value) => isExpectedListingJson(value, workflow),
    );
  }
  const hasDraft = Boolean(workflow.draftId);
  const failed = ["error", "needs_login"].includes(chatgptJob?.status);
  const busy = chatgptJobRunning() || assistantChainRunning || workflow.assistedChain === "running";
  // startChatgptJob publishes a short-lived error between an unsuccessful
  // attempt and runStepWithRetries. It is not an operator stop while the
  // assisted chain is still running.
  const terminalFailed = failed && !busy;
  const needsManual = terminalFailed
    || assistantNeedsManual
    || workflow.assistantNeedsManual === true;
  const autoBusy = busy || (
    Boolean(workflow.status) &&
    !hasDraft &&
    !terminalFailed &&
    !needsManual &&
    !workflow.publicationStatus
  );
  if (assistantStepList) assistantStepList.hidden = false;
  if (assistantManual) {
    assistantManual.hidden = false;
    if (needsManual) {
      assistantManual.open = true;
    }
  }
  openCategoryChatButton.disabled = !String(workflow.categoryPrompt || "").trim();
  openListingChatButton.disabled = !String(workflow.listingPrompt || "").trim()
    && !isCategoryShapedJson(currentCategoryJson());
  createDraftButton.disabled = hasDraft || (busy && !needsManual);
  if (retryCaptureStepButton) retryCaptureStepButton.disabled = false;
  if (retryCategoryStepButton) retryCategoryStepButton.disabled = hasDraft;
  if (retryListingStepButton) retryListingStepButton.disabled = hasDraft;
  if (retryDraftStepButton) retryDraftStepButton.disabled = hasDraft;
  if (retryPublicationStepButton) {
    retryPublicationStepButton.disabled = !hasDraft
      || ["COMPLETED", "NEEDS_REVIEW"].includes(workflow.publicationStatus);
  }
  renderAssistantStepStates({ hasDraft, failed: terminalFailed, needsManual, busy });
  if (assistantAutoProgress) {
    if (hasDraft && workflow.publicationStatus) {
      assistantAutoProgress.textContent = "";
    } else if (chatgptJob) {
      assistantAutoProgress.textContent =
        CHATGPT_JOB_LABELS[chatgptJob.status] || chatgptJob.error || "";
    } else if (autoBusy) {
      assistantAutoProgress.textContent = "Préparation automatique en cours…";
    } else if (publicationNeedsResume()) {
      assistantAutoProgress.textContent = workflowPublicationMode() === "immediate"
        ? `Brouillon interne #${workflow.draftId} prêt. Continuez l'estimation des frais eBay.`
        : `Brouillon interne #${workflow.draftId} prêt. Continuez la création du brouillon eBay.`;
    } else {
      assistantAutoProgress.textContent = "";
    }
  }
  if (resumePublicationButton) {
    const showResume = publicationNeedsResume() && !preparePublicationRunning && !busy;
    resumePublicationButton.hidden = !showResume;
    resumePublicationButton.disabled = !showResume;
    resumePublicationButton.textContent = workflowPublicationMode() === "immediate"
      ? "Continuer l'estimation des frais eBay"
      : "Continuer l'envoi vers Review";
  }
  createDraftButton.textContent = publicationMode.value === "immediate"
    ? "4. Valider et estimer les frais"
    : "4. Valider et envoyer dans Review";
  if (workflow.status === "DRAFT") {
    workflowIdentity.textContent += ` · brouillon interne #${workflow.draftId}`;
  }
  renderChatgptJob();
  renderPublicationWorkflow();
  syncCaptureQueueWithWorkflow();
}

function currentCategoryJson() {
  return tryParseAssistantObject(categoryResponseInput?.value || workflow?.categoryResponseText || "");
}

function currentListingJson() {
  return tryParseAssistantObject(listingResponseInput?.value || workflow?.listingResponseText || "");
}

function renderAssistantStepStates({ hasDraft, failed, needsManual, busy }) {
  if (!assistantStepList) return;
  const categoryOk = isCategoryShapedJson(currentCategoryJson());
  const listingOk = isExpectedListingJson(currentListingJson());
  const jobKind = chatgptJob?.kind;
  // A ChatGPT attempt briefly exposes status=error before the retry loop
  // starts the next attempt. Keep the step active during that interval and
  // reserve red for the terminal failure after all three retries.
  const jobFailed = failed && !busy && (!categoryOk || jobKind === "category");
  const listingFailed = failed && !busy && categoryOk && (!listingOk || jobKind === "listing");
  const steps = {
    capture: workflow?.productDraftId ? "done" : (busy ? "active" : "error"),
    category: categoryOk
      ? "done"
      : (jobFailed || needsManual && !categoryOk ? "error" : "active"),
    listing: !categoryOk
      ? ""
      : (listingOk ? "done" : (listingFailed || needsManual ? "error" : "active")),
    draft: !listingOk
      ? ""
      : (hasDraft ? "done" : (workflow?.lastError && !busy ? "error" : "active")),
    publication: !hasDraft
      ? ""
      : (["COMPLETED", "NEEDS_REVIEW"].includes(workflow?.publicationStatus)
        ? "done"
        : (workflow?.publicationStatus === "FAILED" || workflow?.publicationStatus === "AWAITING_ASPECTS"
          ? "error"
          : "active")),
  };
  for (const item of assistantStepList.querySelectorAll("[data-step]")) {
    const state = steps[item.dataset.step] || "";
    if (state) item.dataset.state = state;
    else delete item.dataset.state;
  }
}

function workflowPublicationMode() {
  return workflow?.publicationMode === "immediate" ? "immediate" : "review";
}

function renderPublicationMode() {
  publicationModeHelp.textContent = publicationMode.value === "immediate"
    ? "Publie avec la quantité par défaut du shop et le stock « Suiveur »."
    : "Envoie un brouillon interne dans Review pour relecture. Les champs obligatoires doivent être complets avant publication.";
}

const DESCRIPTION_TEMPLATES = new Set(["none", "story_v1", "hero_v1", "mosaic_v1", "showcase_v1", "vevor_supplier_v1", "amazon_homely_v1", "aliexpress_homelinetool_v1"]);
const DESCRIPTION_TEMPLATE_HELP = {
  none: "Description factuelle épurée, sans mise en page commerciale (cas actuel).",
  story_v1: "Texte d'envie d'achat intercalé avec les photos.",
  hero_v1: "Grande photo d'accroche, puis les arguments de vente.",
  mosaic_v1: "Bandeau photos, puis le texte de vente.",
  showcase_v1: "Grande bannière (vidéo si disponible), puis le texte et une grille photo.",
  vevor_supplier_v1: "Reprend la description VEVOR (bannière, vidéo, texte, photos et slides), avec un pied de page corporate.",
  amazon_homely_v1: "Reprend les puces et le module A+ Amazon, avec en-tête / pied Homely. Vidéo en tête si une URL MP4 est récupérable.",
  aliexpress_homelinetool_v1: "Textes courts générés par GPT alternant avec les photos en bannière, avec en-tête et pied Homelytool.",
};

function normalizedDescriptionTemplate(value = descriptionTemplate.value) {
  return DESCRIPTION_TEMPLATES.has(value) ? value : "none";
}

function renderDescriptionTemplate() {
  descriptionTemplateHelp.textContent = DESCRIPTION_TEMPLATE_HELP[normalizedDescriptionTemplate()] || "";
}

const PROGRESS_LABELS = {
  VALIDATING: "Validation du brouillon et du compte vendeur…",
  ESTIMATING_FEES: "Estimation eBay des frais…",
  CREATING_EBAY_DRAFT: "Création du brouillon vendeur eBay…",
  AWAITING_ASPECTS: "Relance automatique de la complétion des champs eBay…",
  AWAITING_CONFIRMATION: "Estimation terminée : confirmez avec le bouton ci-dessous.",
  UPLOADING_MEDIA: "Nettoyage et transfert des images et vidéos…",
  CREATING_OFFER: "Création de l'offre eBay…",
  PUBLISHING: "Publication de l'annonce…",
  LINKING_PRODUCT: "Rattachement du produit et du listing en base…",
  REFRESHING_SHEETS: "Mise à jour des onglets Produits et Listing…",
  COMPLETED: "Traitement eBay terminé.",
  FAILED: "Le traitement a échoué. Consultez le détail ci-dessous.",
};

const PUBLICATION_IN_PROGRESS = new Set([
  "VALIDATING",
  "ESTIMATING_FEES",
  "UPLOADING_MEDIA",
  "CREATING_OFFER",
  "PUBLISHING",
  "LINKING_PRODUCT",
  "REFRESHING_SHEETS",
]);

function stopPublicationStatusPolling() {
  if (!publicationStatusTimer) return;
  clearInterval(publicationStatusTimer);
  publicationStatusTimer = null;
}

function startPublicationStatusPolling() {
  if (publicationStatusTimer) return;
  publicationStatusTimer = setInterval(() => {
    refreshPersistedPublicationStatus().catch(() => {});
  }, 1200);
}

function renderPublicationWorkflow() {
  const publicationStatus = workflow?.publicationStatus;
  publicationWorkflow.hidden = !publicationStatus;
  if (!publicationStatus) {
    stopPublicationStatusPolling();
    missingAspectsPanel.hidden = true;
    return;
  }
  publicationProgress.textContent =
    publicationStatus === "COMPLETED" && workflow.sellFlowUrl
      ? "Brouillon eBay prêt : validez titre, photos, prix et caractéristiques dans le formulaire de vente."
      : (PROGRESS_LABELS[publicationStatus] || `Traitement : ${publicationStatus}`);
  renderMissingAspects();
  if (publicationStatus === "FAILED" && workflow.lastError) {
    publicationProgress.textContent += `\n${workflow.lastError}`;
    if (/required_aspect_missing/.test(workflow.lastError) && !workflow.missingAspects?.length) {
      publicationProgress.textContent +=
        "\nCause : des caractéristiques eBay obligatoires sont encore vides. " +
        "Complétez-les ci-dessous. La marque suit la taxonomie eBay (liste ou texte). " +
        "La référence fabricant (MPN) est du texte libre ; « Nicht zutreffend » / " +
        "« Non applicable » si le produit n'en a pas.";
    }
  }
    const fee = workflow.feeEstimate?.total;
    const feeValue = fee && typeof fee === "object" ? (fee.value || "") : (fee != null && fee !== "" ? String(fee) : "");
    const feeCurrency = fee && typeof fee === "object" ? (fee.currency || "") : "";
    feeEstimateOutput.hidden = !fee;
    if (fee) {
      const regenerating = isListingRegeneration();
      const components = (workflow.feeEstimate.components || [])
        .map((item) => {
          const discount = Number(item.promotionalDiscount || 0);
          const detail = discount > 0
            ? ` (brut ${item.grossValue} - remise eBay ${item.promotionalDiscount})`
            : "";
          return `${item.name}: ${item.value} ${item.currency}${detail}`;
        })
        .join("\n");
      const modeLine = regenerating
        ? "Régénération de l'annonce existante · prix et stock inchangés"
        : (workflowPublicationMode() === "immediate"
          ? `Mode : publication immédiate · quantité ${workflow.publicationQuantity} · Suiveur`
          : "Mode : brouillon eBay à valider");
      feeEstimateOutput.textContent =
        `Frais de mise en vente estimés par eBay : ${feeValue || "0.00"} ${feeCurrency}`.trim() +
        (components ? `\n${components}` : "") +
        `\n${modeLine}` +
        "\nLes frais de transaction après vente ne sont pas inclus ; eBay fait foi.";
      if (regenerating && workflow.feeEstimate?.regenerationChanges) {
        const changes = workflow.feeEstimate.regenerationChanges;
        const titleLine = changes.currentTitle === changes.proposedTitle
          ? `\nTitre conservé : ${changes.currentTitle || "—"}`
          : `\nTitre actuel : ${changes.currentTitle || "—"}\nTitre proposé : ${changes.proposedTitle || "—"}`;
        const categoryLine = changes.currentCategoryId === changes.proposedCategoryId
          ? `\nCatégorie conservée : ${changes.currentCategoryId || "—"}`
          : `\nCatégorie : ${changes.currentCategoryId || "—"} → ${changes.proposedCategoryId || "—"}`;
        feeEstimateOutput.textContent += titleLine + categoryLine;
      }
    }
    const awaiting = publicationStatus === "AWAITING_CONFIRMATION";
    const preparing = publicationStatus === "VALIDATING" || publicationStatus === "ESTIMATING_FEES";
    confirmPublicationButton.hidden = !(awaiting || preparing);
    confirmPublicationButton.disabled = !awaiting;
    confirmPublicationButton.textContent = preparing
      ? "En attente de l'estimation eBay…"
      : (workflow.feeEstimate?.source === "listing_regeneration"
        ? "Confirmer la régénération de l'annonce"
        : (workflow.feeEstimate?.source === "eBay Inventory API getListingFees"
          ? (workflowPublicationMode() === "immediate"
            ? "Confirmer la publication immédiate"
            : "Confirmer la mise en ligne à stock nul")
          : "Recalculer les frais avec eBay Inventory"));
  retryPublicationButton.hidden = !(
    publicationStatus
    && publicationStatus !== "COMPLETED"
    && publicationStatus !== "NEEDS_REVIEW"
  );
  retryPublicationButton.disabled = PUBLICATION_IN_PROGRESS.has(publicationStatus)
    && publicationStatus !== "VALIDATING"
    && publicationStatus !== "ESTIMATING_FEES"
    && publicationStatus !== "CREATING_EBAY_DRAFT";
  retryPublicationButton.textContent = publicationStatus === "AWAITING_CONFIRMATION"
    ? "Relancer l'estimation"
    : (publicationStatus === "AWAITING_ASPECTS"
      ? "Relancer les champs eBay"
      : (isStuckPublishingError({ message: workflow.lastError })
        ? "Reprendre la publication"
        : "Relancer la préparation"));
  if (retryPublicationStepButton) {
    retryPublicationStepButton.textContent = retryPublicationButton.textContent;
  }
  if (retryMissingAspectsButton) {
    retryMissingAspectsButton.hidden = true;
    retryMissingAspectsButton.disabled = publicationStatus !== "AWAITING_ASPECTS";
  }
  if (submitMissingAspectsButton) {
    submitMissingAspectsButton.hidden = true;
    submitMissingAspectsButton.disabled = publicationStatus !== "AWAITING_ASPECTS";
  }
  publicationSafetyText.textContent = publicationStatus === "AWAITING_ASPECTS"
    ? "La réponse GPT est relancée automatiquement avec les contraintes eBay."
    : (isListingRegeneration()
      ? "La confirmation remplace titre, description, photos et caractéristiques de l'annonce live. Prix et stock restent inchangés."
      : (workflowPublicationMode() === "immediate"
        ? "Aucune annonce n'est publiée avant le bouton de confirmation. Elle sera ensuite achetable avec le stock « Suiveur »."
        : "Le brouillon reste interne. Relisez-le dans Review, complétez les champs obligatoires, puis publiez."));
  const publishedUrl = workflowPublicationMode() === "immediate"
    ? workflow.publicListingUrl
    : (workflow.sellFlowUrl || workflow.reviseItemUrl);
  publishedItemLink.hidden = !publishedUrl;
  if (publishedUrl) {
    publishedItemLink.href = publishedUrl;
    publishedItemLink.textContent = workflowPublicationMode() === "immediate"
      ? `Ouvrir l'item public · Stock ${workflow.stockStatus || "Suiveur"}`
      : (workflow.sellFlowUrl
        ? "Ouvrir le brouillon eBay"
        : `Réviser l'item · Stock ${workflow.stockStatus || "Validation req."}`);
  }
  if (PUBLICATION_IN_PROGRESS.has(publicationStatus)) {
    startPublicationStatusPolling();
  } else {
    stopPublicationStatusPolling();
  }
}

function renderMissingAspects() {
  const completed = Array.isArray(workflow?.completedAspects) ? workflow.completedAspects : [];
  const missing = Array.isArray(workflow?.missingAspects) && workflow.missingAspects.length
    ? workflow.missingAspects
    : (workflow?.requiredAspects || []).map((field) => ({
      ...field,
      currentValue: completed.find((item) => item.name === field.name)?.value || "",
      evidence: completed.find((item) => item.name === field.name)?.evidence || "",
    }));
  const visible = Array.isArray(missing) && missing.length;
  missingAspectsPanel.hidden = !visible;
  if (!visible) {
    missingAspectsFields.replaceChildren();
    delete missingAspectsFields.dataset.aspectNames;
    return;
  }
  const unique = [];
  const seen = new Set();
  for (const aspect of missing) {
    if (!aspect?.name || seen.has(aspect.name)) continue;
    seen.add(aspect.name);
    unique.push(aspect);
  }
  const names = JSON.stringify(unique);
  if (missingAspectsFields.dataset.aspectNames === names) return;
  missingAspectsFields.dataset.aspectNames = names;
  missingAspectsFields.replaceChildren(...unique.map(renderMissingAspectField));
}

function renderMissingAspectField(aspect) {
  const wrapper = document.createElement("div");
  wrapper.className = "missing-aspect";
  const fieldId = `missing-aspect-${aspect.name.replace(/[^a-z0-9]+/gi, "-")}`;
  const label = document.createElement("label");
  label.setAttribute("for", fieldId);
  label.textContent = aspect.name;
  wrapper.append(label);
  const input = document.createElement("input");
  input.id = fieldId;
  input.type = "text";
  input.readOnly = true;
  input.dataset.aspectName = aspect.name;
  input.value = String(aspect.currentValue || "");
  input.placeholder = "Remplissage automatique par GPT…";
  if (aspect.evidence === "AUTO_CLOSEST_EBAY_VALUE") {
    input.title = "Valeur eBay la plus proche choisie par GPT";
  }
  wrapper.append(input);
  return wrapper;
}

function collectMissingAspectValues() {
  const byName = new Map();
  for (const aspect of workflow?.missingAspects || []) {
    if (!aspect?.name || byName.has(aspect.name)) continue;
    const field = missingAspectsFields.querySelector(`[data-aspect-name="${CSS.escape(aspect.name)}"]`);
    const value = field?.value?.trim() || "";
    if (!value) {
      throw new Error(`Renseignez ${aspect.name}.`);
    }
    byName.set(aspect.name, { name: aspect.name, value });
  }
  return [...byName.values()];
}

function parseChatJson(rawValue, label) {
  let value = rawValue.trim();
  const fenced = value.match(/^```(?:json)?\s*([\s\S]*?)\s*```$/i);
  if (fenced) {
    value = fenced[1];
  }
  if (!value) {
    throw new Error(`${label} est vide.`);
  }
  let parsed;
  try {
    parsed = JSON.parse(value);
  } catch {
    const start = value.indexOf("{");
    const end = value.lastIndexOf("}");
    if (start < 0 || end <= start) {
      throw new Error(
        `${label} n'est pas un JSON valide. Utilisez des guillemets droits doubles, ` +
        `échappez les guillemets dans le texte avec \\" et retirez toute virgule finale.`,
      );
    }
    try {
      parsed = JSON.parse(value.slice(start, end + 1));
    } catch {
      throw new Error(
        `${label} n'est pas un JSON valide. Utilisez des guillemets droits doubles, ` +
        `échappez les guillemets dans le texte avec \\" et retirez toute virgule finale.`,
      );
    }
  }
  if (!parsed || Array.isArray(parsed) || typeof parsed !== "object") {
    throw new Error(`${label} doit etre un objet JSON.`);
  }
  return { parsed, normalized: JSON.stringify(parsed, null, 2) };
}

function tryParseAssistantObject(raw) {
  try {
    return parseChatJson(String(raw || ""), "json").parsed;
  } catch {
    return null;
  }
}

function isCategoryShapedJson(value) {
  return Boolean(value && typeof value.selected_category_id === "string" && value.selected_category_id.trim());
}

function isListingShapedJson(value) {
  return Boolean(value && typeof value.title === "string" && value.title.trim() && Array.isArray(value.aspects));
}

function isTitleOnlyRegeneration(state = workflow) {
  return Boolean(
    state?.regenerateEbayId
    && state?.regenerationOptions?.optimizeTitle === true
    && state?.regenerationOptions?.reevaluateCategory !== true
    && state?.regenerationOptions?.regenerateDescription !== true
  );
}

function isExpectedListingJson(value, state = workflow) {
  if (isTitleOnlyRegeneration(state)) {
    return Boolean(
      value
      && typeof value.title === "string"
      && value.title.trim()
      && Object.keys(value).length === 1
    );
  }
  return isListingShapedJson(value);
}

function mergeCategoryCandidateHistory(current, incoming) {
  const merged = [];
  const seen = new Set();
  for (const candidate of [...(Array.isArray(current) ? current : []), ...(Array.isArray(incoming) ? incoming : [])]) {
    const categoryId = String(candidate?.category_id || "").trim();
    const name = String(candidate?.name || "").trim();
    if (!categoryId || !name || seen.has(categoryId)) continue;
    merged.push({
      category_id: categoryId,
      name,
      path: Array.isArray(candidate.path) ? candidate.path.map((value) => String(value)) : [],
    });
    seen.add(categoryId);
  }
  return merged.slice(0, 120);
}

async function assistantRequest(step, extraPayload = {}) {
  if (!workflow) {
    throw new Error("Capturez d'abord une fiche fournisseur.");
  }
  const settings = normalizedSettings();
  if (settings.shopId !== workflow.shopId) {
    throw new Error("Le Shop ID a change depuis la capture; recommencez la capture.");
  }
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), ASSISTANT_REQUEST_TIMEOUT_MS);
  let response;
  try {
    response = await fetch(
      `${settings.serverUrl}/api/ebay/listing-assistant/${step}`,
      {
        method: "POST",
        headers: {
          Authorization: `Bearer ${settings.shopToken}`,
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          shopId: workflow.shopId,
          productDraftId: workflow.productDraftId,
          marketplaceId: workflow.marketplaceId,
          ...(workflow.taxonomyQuery ? { taxonomyQuery: workflow.taxonomyQuery } : {}),
          ...(Array.isArray(workflow.taxonomyQueryHistory) && workflow.taxonomyQueryHistory.length
            ? { taxonomyQueryHistory: workflow.taxonomyQueryHistory }
            : {}),
          ...(Array.isArray(workflow.categoryCandidateHistory) && workflow.categoryCandidateHistory.length
            ? { categoryCandidateHistory: workflow.categoryCandidateHistory }
            : {}),
          categoryResponseCount: Number(workflow.categoryResponseCount) || 0,
          ...(workflow.categoryDecisionMode
            ? { categoryDecisionMode: workflow.categoryDecisionMode }
            : {}),
          ...(workflow.regenerateEbayId ? { regenerateEbayId: workflow.regenerateEbayId } : {}),
          ...extraPayload,
        }),
        signal: controller.signal,
      },
    );
  } catch (error) {
    if (error?.name !== "AbortError") throw error;
    throw Object.assign(new Error(`Timeout serveur après ${ASSISTANT_REQUEST_TIMEOUT_MS / 1000} s.`), {
      code: "request_timeout",
    });
  } finally {
    clearTimeout(timeout);
  }
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(payload.error || `Erreur serveur HTTP ${response.status}`);
    error.code = payload.code || "assistant_http_error";
    error.payload = payload;
    error.status = response.status;
    throw error;
  }
  return payload;
}

async function copyPromptAndOpenChat(prompt, chatUrl, { active = true } = {}) {
  try {
    await navigator.clipboard.writeText(prompt);
  } catch {
    // Le collage manuel reste possible depuis l'onglet ChatGPT si l'automation échoue.
  }
  if (active) {
    await chrome.tabs.create({ url: chatUrl || "https://chatgpt.com/?temporary-chat=true" });
  }
}

async function openManualChatFallback(prompt, chatUrl) {
  await copyPromptAndOpenChat(prompt, chatUrl, { active: false });
  const stored = await chrome.storage.local.get("chatgptJob");
  if (stored.chatgptJob?.tabId) {
    try {
      await chrome.tabs.update(stored.chatgptJob.tabId, { active: true });
      return;
    } catch {
      // L'onglet a pu être fermé.
    }
  }
  await chrome.tabs.create({ url: chatUrl || "https://chatgpt.com/?temporary-chat=true" });
}

function unfoldManualPrompts() {
  assistantNeedsManual = true;
  if (assistantManual) {
    assistantManual.hidden = false;
    assistantManual.open = true;
  }
  renderWorkflow({ syncResponses: false });
}

async function copyStoredPrompt(kind) {
  if (!workflow) throw new Error("Aucun brouillon produit à préparer.");
  let prompt = kind === "listing"
    ? (listingPromptInput?.value || workflow.listingPrompt || "")
    : (categoryPromptInput?.value || workflow.categoryPrompt || "");
  if (kind === "listing" && !String(prompt).trim() && categoryResponseInput.value.trim()) {
    const category = parseChatJson(categoryResponseInput.value, "La reponse categorie");
    const payload = await assistantRequest("listing-prompt", {
      categoryResponse: category.parsed,
      descriptionTemplate: normalizedDescriptionTemplate(),
    });
    prompt = payload.prompt;
    await saveWorkflow({
      ...workflow,
      listingPrompt: prompt,
      requiredAspects: payload.requiredAspects || [],
      primaryImageUrl: payload.primaryImageUrl || workflow.primaryImageUrl || null,
      chatUrl: payload.chatUrl || workflow.chatUrl,
      categoryResponseText: category.normalized,
    });
    if (listingPromptInput) listingPromptInput.value = prompt;
  }
  if (kind === "category" && !String(prompt).trim()) {
    const payload = await assistantRequest("category-prompt");
    prompt = payload.prompt;
    await saveWorkflow({
      ...workflow,
      status: "CATEGORY_PROMPT",
      categoryPrompt: prompt,
      chatUrl: payload.chatUrl || workflow.chatUrl,
      categoryCandidateHistory: mergeCategoryCandidateHistory(
        workflow.categoryCandidateHistory,
        payload.categoryCandidates,
      ),
    });
    if (categoryPromptInput) categoryPromptInput.value = prompt;
  }
  if (!String(prompt).trim()) {
    throw new Error("Aucun prompt à copier pour cette étape.");
  }
  unfoldManualPrompts();
  await openManualChatFallback(prompt, workflow.chatUrl);
}

async function startAssistedChatgptChain({ force = false, fromStep = "" } = {}) {
  if (!workflow || workflow.draftId) return;
  if (!force && (workflow.assistedChain === "running" || assistantChainRunning)) return;
  assistantChainRunning = true;
  await saveWorkflow({ ...workflow, assistedChain: "running", assistantNeedsManual: false });
  try {
    const response = await chrome.runtime.sendMessage({
      type: "RUN_CHATGPT_ASSISTED_CHAIN",
      force,
      fromStep,
    });
    if (response?.accepted) {
      showStatus("Préparation ChatGPT lancée en arrière-plan…", "info");
      return;
    }
    await loadWorkflow();
    if (response?.cancelled) return;
    if (!response?.ok) {
      const error = new Error(response?.error || "Extraction ChatGPT impossible.");
      error.code = response?.code || "post_json_failure";
      throw error;
    }
    showStatus(
      workflow?.publicationStatus
        ? "JSON récupérés. Poursuite du traitement eBay."
        : workflow?.draftId
          ? `Brouillon interne #${workflow.draftId} créé.`
          : "Préparation ChatGPT terminée.",
      "success",
    );
    await resumePublicationIfNeeded();
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    if (
      /message port closed|message channel closed|listener indicated an asynchronous response|Extension context invalidated|Étape relancée/i
        .test(message)
    ) {
      return;
    }
    await loadWorkflow();
    const ebayError = /eBay REST|HTTP 5\d\d|: 20500:|System error/i.test(message);
    const hasBothJson = Boolean(
      isCategoryShapedJson(currentCategoryJson())
      && isExpectedListingJson(currentListingJson())
    );
    if (workflow?.draftId || ebayError) {
      assistantNeedsManual = false;
      await saveWorkflow({
        ...workflow,
        assistedChain: null,
        assistantNeedsManual: false,
        lastError: message,
        publicationStatus: workflow?.publicationStatus || (workflow?.draftId ? "FAILED" : workflow?.publicationStatus),
      });
      showStatus(message, "error");
      return;
    }
    if (hasBothJson) {
      assistantNeedsManual = false;
      await saveWorkflow({
        ...workflow,
        assistedChain: null,
        assistantNeedsManual: false,
        lastError: null,
      });
      showStatus(
        `Les deux JSON ont été récupérés malgré « ${message} ». Reprise directe de la validation Python…`,
        "info",
      );
      await createInternalDraft();
      return;
    }
    assistantNeedsManual = true;
    try {
      await saveWorkflow({
        ...workflow,
        assistedChain: null,
        assistantNeedsManual: true,
      });
      if (chatgptJob && !["done", "error", "needs_login"].includes(chatgptJob.status)) {
        chatgptJob = {
          ...chatgptJob,
          status: "error",
          error: message,
        };
        await chrome.storage.local.set({ chatgptJob });
      }
    } catch {
      // Le popup a pu être déchargé.
    }
    unfoldManualPrompts();
    const prompt = workflow?.listingPrompt || workflow?.categoryPrompt;
    if (prompt) {
      await openManualChatFallback(prompt, workflow?.chatUrl);
    }
    const suffix = error?.code === "category_refinement_exhausted"
      ? "Les recherches eBay ont été épuisées sans catégorie compatible. Cliquez sur Relancer la catégorie pour repartir avec un historique propre."
      : error?.code === "prompt_retry_exhausted"
        ? "5 réponses LLM ont échoué. Finalisez manuellement ou cliquez sur Relancer."
        : "Le traitement est en pause sur cette étape. Corrigez la réponse ou cliquez sur Relancer.";
    const paused = new Error(`${message} ${suffix}`);
    paused.code = error?.code || "post_json_failure";
    throw paused;
  } finally {
    assistantChainRunning = false;
    renderWorkflow();
  }
}

function scheduleResumeFromManualJson() {
  clearTimeout(jsonResumeTimer);
  jsonResumeTimer = setTimeout(() => {
    resumeFromManualJsonFields().catch((error) => {
      showStatus(error instanceof Error ? error.message : String(error), "error");
    });
  }, 450);
}

async function resumeFromManualJsonFields() {
  if (!workflow || workflow.draftId || jsonResumeInFlight) return;
  const categoryOverride = pendingManualJsonKinds.has("category");
  const listingOverride = pendingManualJsonKinds.has("listing");
  let categoryRaw = String(categoryResponseInput.value || "").trim();
  let listingRaw = String(listingResponseInput.value || "").trim();
  if (categoryOverride && !listingOverride) {
    listingRaw = "";
    listingResponseInput.value = "";
  }
  jsonResumeInFlight = true;
  try {
    await saveWorkflow({
      ...workflow,
      categoryResponseText: categoryResponseInput.value,
      listingResponseText: listingResponseInput.value,
    }, { syncResponses: false });
    const categoryOk = isCategoryShapedJson(tryParseAssistantObject(categoryRaw));
    const listingOk = isExpectedListingJson(tryParseAssistantObject(listingRaw));
    if (!categoryOk && !listingOk) return;
    if (
      !categoryOverride
      && !listingOverride
      && categoryRaw === lastAutoResumedCategory
      && listingRaw === lastAutoResumedListing
    ) return;
    const operatorTakesControl = (categoryOverride && categoryOk)
      || (listingOverride && listingOk && categoryOk);
    if (operatorTakesControl) {
      const response = await chrome.runtime.sendMessage({
        type: "APPLY_MANUAL_ASSISTANT_JSON",
        ...(categoryOverride && categoryOk
          ? { categoryJson: tryParseAssistantObject(categoryRaw) }
          : {}),
        ...(listingOverride && listingOk
          ? { listingJson: tryParseAssistantObject(listingRaw) }
          : {}),
        clearListing: categoryOverride && !listingOverride,
      });
      if (!response?.ok) {
        throw new Error(response?.error || "Impossible d’appliquer le JSON opérateur.");
      }
      if (response.workflow) workflow = response.workflow;
      pendingManualJsonKinds.clear();
      assistantChainRunning = false;
      showStatus("JSON opérateur prioritaire appliqué. Génération automatique interrompue…", "info");
    }
    assistantNeedsManual = false;
    await saveWorkflow({
      ...workflow,
      categoryResponseText: categoryResponseInput.value,
      listingResponseText: listingResponseInput.value,
      assistantNeedsManual: false,
      assistedChain: null,
      lastError: null,
    }, { syncResponses: false });
    if (listingOk && (categoryOk || isCategoryShapedJson(currentCategoryJson()))) {
      lastAutoResumedCategory = categoryRaw;
      lastAutoResumedListing = listingRaw;
      showStatus("JSON collé détecté. Reprise automatique du brouillon…");
      if (assistantBusy()) {
        await startAssistedChatgptChain({ force: true, fromStep: "complete" });
        return;
      }
      await createInternalDraft();
      return;
    }
    if (categoryOk && !listingOk) {
      lastAutoResumedCategory = categoryRaw;
      showStatus("JSON catégorie collé. Reprise automatique du 2e prompt…");
      await startAssistedChatgptChain({ force: true, fromStep: "listing" });
    }
  } finally {
    jsonResumeInFlight = false;
  }
}

async function retryCaptureStep() {
  showStatus("Relance de la collecte du DOM…");
  stepAutoRetries.capture = 0;
  if (captureQueue.items.length && (
    captureQueue.running || captureQueue.paused || captureQueueCanResume()
  )) {
    await resetCaptureInputs();
    await resumeCaptureQueue();
    return;
  }
  await resetCaptureInputs();
  await captureCurrentPage();
}

async function retryCategoryStep() {
  if (!workflow || workflow.draftId) return;
  lastAutoResumedCategory = "";
  lastAutoResumedListing = "";
  assistantNeedsManual = false;
  categoryResponseInput.value = "";
  listingResponseInput.value = "";
  await saveWorkflow({
    ...workflow,
    categoryResponseText: "",
    listingResponseText: "",
    listingPrompt: "",
    taxonomyQuery: taxonomyQuery.value.trim() || workflow.taxonomyQuery || "",
    taxonomyQueryHistory: [],
    categoryCandidateHistory: [],
    categoryResponseCount: 0,
    categoryLastResponseRaw: "",
    categoryDecisionMode: "",
    assistantNeedsManual: false,
    assistedChain: null,
    lastError: null,
  }, { syncResponses: false });
  showStatus("Relance du JSON catégorie…");
  await startAssistedChatgptChain({ force: true, fromStep: "category" });
}

async function retryListingStep() {
  if (!workflow || workflow.draftId) return;
  lastAutoResumedListing = "";
  assistantNeedsManual = false;
  listingResponseInput.value = "";
  await saveWorkflow({
    ...workflow,
    listingResponseText: "",
    listingPrompt: "",
    assistantNeedsManual: false,
    assistedChain: null,
    lastError: null,
  }, { syncResponses: false });
  showStatus("Relance du JSON champs…");
  await startAssistedChatgptChain({ force: true, fromStep: "listing" });
}

async function retryDraftStep() {
  if (!workflow || workflow.draftId) return;
  assistantNeedsManual = false;
  await saveWorkflow({
    ...workflow,
    assistantNeedsManual: false,
    assistedChain: null,
    lastError: null,
  }, { syncResponses: false });
  showStatus("Relance du brouillon interne…");
  await createInternalDraft();
}

async function retryMissingAspects() {
  if (!workflow?.draftId) return;
  await saveWorkflow({
    ...workflow,
    draftId: null,
    listingResponseText: "",
    listingPrompt: "",
    completedAspects: [],
    missingAspects: null,
    publicationStatus: null,
    needsPreparePublication: false,
    assistantNeedsManual: false,
    assistedChain: null,
    lastError: null,
  }, { syncResponses: false });
  showStatus("Nouvelle demande à GPT pour compléter les champs eBay…");
  await startAssistedChatgptChain({ force: true, fromStep: "listing" });
}

function applyStoredWorkflow(nextWorkflow) {
  workflow = nextWorkflow || null;
  if (isStaleListingWorkflow()) {
    workflow = null;
    assistantNeedsManual = false;
    chrome.storage.local.remove(["listingAssistantWorkflow"]);
  }
  renderWorkflow();
  renderCaptureQueue();
}

chrome.storage.onChanged.addListener((changes, area) => {
  if (area !== "local") return;
  if (changes.listingAssistantWorkflow) {
    applyStoredWorkflow(changes.listingAssistantWorkflow.newValue);
    const next = changes.listingAssistantWorkflow.newValue;
    if (
      next && !next.draftId
      && next.assistedChain !== "running"
      && !next.lastErrorCode
      && (next.assistantNeedsManual === true || assistantNeedsManual)
      && (isCategoryShapedJson(tryParseAssistantObject(next.categoryResponseText || ""))
        || isExpectedListingJson(tryParseAssistantObject(next.listingResponseText || ""), next))
    ) {
      scheduleResumeFromManualJson();
    }
    if (next?.draftId && next.needsPreparePublication) {
      resumePublicationIfNeeded().catch(() => {});
    }
  }
  if (changes.chatgptJob) {
    chatgptJob = changes.chatgptJob.newValue || null;
    renderWorkflow({ syncResponses: Boolean(changes.listingAssistantWorkflow) });
  }
  if (changes.captureQueue) {
    applyStoredCaptureQueue(changes.captureQueue.newValue);
  }
  if (changes.listingOptimizationState) {
    listingOptimizationState = changes.listingOptimizationState.newValue || null;
    renderListingOptimization();
  }
  if (changes.chatgptDomTelemetry && downloadDomDiagnosticButton) {
    downloadDomDiagnosticButton.hidden = !changes.chatgptDomTelemetry.newValue?.events?.length;
  }
  if (changes.pendingListingRegeneration?.newValue?.listingUrl) {
    consumePendingListingRegeneration().catch((error) => showStatus(error.message, "error"));
  }
});

function capturePageDom() {
  function stripUrlQuery(href) {
    try {
      const parsed = new URL(href);
      parsed.search = "";
      parsed.hash = "";
      return parsed.toString();
    } catch {
      return String(href || "").replace(/[?#].*$/, "");
    }
  }
  function isUsableVideoUrl(value) {
    if (typeof value !== "string" || !value.startsWith("https://")) return false;
    try {
      const parsed = new URL(value);
      const path = parsed.pathname.toLowerCase();
      const host = parsed.hostname.toLowerCase().replace(/^www\./, "");
      if (path.includes("/review_video/") || path.includes("/review/") || path.includes("/reviews/")) {
        return false;
      }
      if (
        host === "vevor.fr" || host === "vevor.de" || host === "vevor.co.uk" || host === "vevor.com"
        || host === "amazon.fr" || host === "amazon.de" || host === "amazon.co.uk"
        || host === "amazon.com" || host === "amazon.es" || host === "amazon.it"
      ) {
        return false;
      }
      if (path.endsWith(".mp4") || path.endsWith(".m3u8")) return true;
      if (!host.includes("media-amazon") && !host.includes("ssl-images-amazon")) return false;
      return !/\.(jpe?g|png|gif|webp)$/i.test(path);
    } catch {
      return false;
    }
  }
  function unescapeVevorUrl(value) {
    return stripUrlQuery(
      String(value || "")
        .replaceAll("\\/", "/")
        .replaceAll("\\u0026", "&")
        .replaceAll("&amp;", "&")
        .trim(),
    );
  }
  function materializeVevorDescriptionMedia() {
    const root = document.querySelector("#js-DM_at-goodDescRich, .tepmplate-body, #js-DM_at-goodDescInner");
    if (root && typeof root.scrollIntoView === "function") {
      root.scrollIntoView({ block: "center", inline: "nearest" });
    }
    const scope = root || document;
    for (const img of scope.querySelectorAll("img")) {
      const url = img.getAttribute("data-lazy")
        || img.getAttribute("data-src")
        || img.getAttribute("data-original")
        || "";
      if (/^https?:\/\//i.test(url)) img.setAttribute("src", url);
    }
  }
  function collectVevorGalleryUrls() {
    const urls = [];
    const list = asVevorMediaList(window.AGGIMAGEANDVIDEOLIST);
    if (Array.isArray(list)) {
      for (const item of list) {
        if (item && item.type === "img" && item.origin) {
          urls.push(unescapeVevorUrl(item.origin));
        }
      }
    }
    const matches = document.documentElement.innerHTML.match(/https?:[^"'\\\s]+original_img[^"'\\\s]+/g) || [];
    for (const raw of matches) {
      urls.push(unescapeVevorUrl(raw));
    }
    return [...new Set(urls.filter((url) => url.startsWith("https://")))];
  }
  function asVevorMediaList(value) {
    if (Array.isArray(value)) return value;
    if (typeof value === "string") {
      try {
        const parsed = JSON.parse(value);
        return Array.isArray(parsed) ? parsed : [];
      } catch {
        return [];
      }
    }
    return [];
  }
  function collectVevorVideoUrls() {
    const urls = [];
    const list = asVevorMediaList(window.AGGIMAGEANDVIDEOLIST);
    if (Array.isArray(list)) {
      for (const item of list) {
        if (!item) continue;
        const type = String(item.type || "").toLowerCase();
        const candidate = item.video || item.origin || item.src || "";
        if (type === "video" || type === "mp4" || String(candidate).toLowerCase().includes(".mp4")) {
          urls.push(unescapeVevorUrl(candidate));
        }
      }
    }
    const html = document.documentElement.innerHTML.replaceAll("\\/", "/");
    const matches = html.match(/https?:[^"'\\\s<>]+?\.mp4(?:\?[^"'\\\s<>]*)?/gi) || [];
    for (const raw of matches) {
      urls.push(unescapeVevorUrl(raw));
    }
    return [...new Set(urls.filter(isUsableVideoUrl))];
  }
  function collectAliExpressGalleryUrls() {
    const html = document.documentElement.innerHTML;
    const match = html.match(/"imagePathList"\s*:\s*(\[[^\]]+\])/);
    if (!match) return [];
    try {
      const values = JSON.parse(match[1]);
      if (!Array.isArray(values)) return [];
      return [...new Set(values.map((value) => stripUrlQuery(value)).filter((url) =>
        /^https:\/\//i.test(url)
      ))].slice(0, 24);
    } catch {
      return [];
    }
  }
  const sourceHost = window.location.hostname.toLowerCase().replace(/^www\./, "");
  const isAliExpress = sourceHost === "aliexpress.com" || sourceHost.endsWith(".aliexpress.com");
  const capturedVideoUrls = Array.from(document.querySelectorAll("video, video source"))
    .flatMap((node) => [
      node.getAttribute("src"),
      node.getAttribute("data-src"),
      node.currentSrc,
    ])
    .filter(isUsableVideoUrl);
  materializeVevorDescriptionMedia();
  const vevorGallery = collectVevorGalleryUrls();
  const vevorVideos = collectVevorVideoUrls();
  const aliexpressGallery = isAliExpress ? collectAliExpressGalleryUrls() : [];
  const galleryScript = vevorGallery.length
    ? `\n<script type="application/json" id="vevor-captured-gallery">${JSON.stringify(vevorGallery).replaceAll("<", "\\u003c")}</script>`
    : "";
  const videoScript = vevorVideos.length
    ? `\n<script type="application/json" id="vevor-captured-videos">${JSON.stringify(vevorVideos).replaceAll("<", "\\u003c")}</script>`
    : "";
  const aliexpressGalleryScript = aliexpressGallery.length
    ? `\n<script type="application/json" id="aliexpress-captured-gallery">${JSON.stringify(aliexpressGallery).replaceAll("<", "\\u003c")}</script>`
    : "";
  return {
    url: stripUrlQuery(window.location.href),
    html: `${document.documentElement.outerHTML}${galleryScript}${videoScript}${aliexpressGalleryScript}`,
    videoUrls: isAliExpress ? [] : [...new Set([...capturedVideoUrls, ...vevorVideos])].slice(0, 10),
    blobVideoDetected: !isAliExpress && Array.from(document.querySelectorAll("video")).some((video) =>
      String(video.currentSrc || "").startsWith("blob:"),
    ),
  };
}

async function readPageFromTab(tabId) {
  if (!tabId) {
    throw new Error("Aucun onglet actif accessible.");
  }
  const pageReadStartedAt = performance.now();
  const tab = await chrome.tabs.get(tabId);
  if (!/^https:\/\//i.test(tab.url || "")) {
    throw new Error("Ouvrez d'abord une fiche Amazon, VEVOR ou AliExpress HTTPS, puis relancez la capture.");
  }
  let productType = "";
  try {
    const [{ result }] = await chrome.scripting.executeScript({
      target: { tabId },
      func: extractProductTypeFromPage,
    });
    productType = result || "";
  } catch {
    // Le fil d'Ariane Amazon ou VEVOR est optionnel.
  }
  let injected;
  const domCaptureStartedAt = performance.now();
  try {
    const [injection] = await chrome.scripting.executeScript({
      target: { tabId },
      world: "MAIN",
      func: capturePageDom,
    });
    injected = injection?.result;
  } catch (error) {
    throw new Error(
      `La page ouverte n'a pas pu etre capturee. ${error instanceof Error ? error.message : String(error)}`,
    );
  }
  if (!injected || !injected.url || !injected.html) {
    throw new Error("La page ouverte n'a pas pu etre capturee.");
  }
  const domCaptureMs = Math.max(0, Math.round(performance.now() - domCaptureStartedAt));
  return {
    ...injected,
    productType,
    captureTelemetry: {
      domCaptureMs,
      pageReadMs: Math.max(0, Math.round(performance.now() - pageReadStartedAt)),
    },
  };
}

async function readCurrentPage() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab?.id) {
    throw new Error("Aucun onglet actif accessible.");
  }
  return readPageFromTab(tab.id);
}

async function captureFromTab(
  tabId,
  { regenerateEbayId = "", expectedSourceUrl = "", regenerationOptions = null } = {},
) {
  captureButton.disabled = true;
  if (startBulkCaptureButton) startBulkCaptureButton.disabled = true;
  try {
    const tab = await chrome.tabs.get(tabId);
    if (!regenerateEbayId) {
      if (captureQueue.running) {
        await assertQueueSupplierGuard(captureQueue.items[captureQueue.index]);
      }
      await rejectIfAlreadyInShop(tab?.url);
    }
    const page = await readPageFromTab(tabId);
    if (regenerateEbayId && expectedSourceUrl && !captureTargetMatches(page.url, expectedSourceUrl)) {
      const mismatch = new Error(
        `La fiche ouverte (${page.url}) ne correspond plus à la source attendue (${expectedSourceUrl}).`,
      );
      mismatch.code = "source_redirect_requires_confirmation";
      throw mismatch;
    }
    const submittedSourceUrl = regenerateEbayId && expectedSourceUrl
      ? expectedSourceUrl
      : page.url;
    if (page.productType) taxonomyQuery.value = page.productType;
    const provider = allowedProviderForUrl(page.url);
    if (provider.id === "aliexpress" || provider.id === "vevor") {
      descriptionTemplate.value = provider.id === "vevor"
        ? "vevor_supplier_v1"
        : "aliexpress_homelinetool_v1";
      renderDescriptionTemplate();
      await persistPublicationOption({ descriptionTemplate: descriptionTemplate.value });
    }
    const configuredSettings = regenerateEbayId
      ? normalizedSettings(false)
      : await saveSettings(true);
    // A normal single capture keeps the selected Review/immediate mode.  A
    // bulk capture is an unattended publication run: publish immediately only
    // after eBay has returned a zero-fee estimate.
    const settings = captureQueue.running && !regenerateEbayId
      ? { ...configuredSettings, publicationMode: "immediate" }
      : configuredSettings;
    const requestPayload = {
      shopId: settings.shopId,
      workerId: await ensureBulkWorkerId(),
      url: submittedSourceUrl,
      html: page.html,
      videoUrls: page.videoUrls,
      readdConfirmed: Boolean(
        confirmSupplierReadd?.checked
        || captureQueue.items[captureQueue.index]?.readdConfirmed
      ),
      ...(regenerateEbayId
        ? { purpose: "regenerate", ebayId: regenerateEbayId }
        : { marketplaceId: settings.marketplaceId }),
    };
    const requestBody = JSON.stringify(requestPayload);
    const requestBytes = new TextEncoder().encode(requestBody).byteLength;
    const htmlBytes = new TextEncoder().encode(page.html).byteLength;
    showStatus(regenerateEbayId ? "Recapture fournisseur pour régénération…" : "Capture et envoi en cours...");
    const uploadStartedAt = performance.now();
    const response = await fetch(`${settings.serverUrl}/api/ebay/listing-sources`, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${settings.shopToken}`,
        "Content-Type": "application/json",
      },
      body: requestBody,
    });
    const payload = await response.json().catch(() => ({}));
    const uploadAndResponseMs = Math.max(0, Math.round(performance.now() - uploadStartedAt));
    const serverTimingMatch = String(response.headers.get("Server-Timing") || "")
      .match(/(?:^|,)\s*app;dur=([0-9.]+)/i);
    const serverProcessingMs = serverTimingMatch
      ? Math.max(0, Math.round(Number(serverTimingMatch[1]) || 0))
      : null;
    const captureTelemetry = {
      version: 1,
      domCaptureMs: Number(page.captureTelemetry?.domCaptureMs || 0),
      pageReadMs: Number(page.captureTelemetry?.pageReadMs || 0),
      uploadAndResponseMs,
      serverProcessingMs,
      htmlBytes,
      requestBytes,
      measuredAt: new Date().toISOString(),
      sourceUrl: submittedSourceUrl.slice(0, 300),
    };
    await chrome.storage.local.set({ lastListingCaptureTelemetry: captureTelemetry });
    if (response.ok && !payload.reused) {
      await rememberShopSourceKeysFromUrl(page.url);
    }
    if (!response.ok) {
      if (payload.code === "supplier_product_readd_confirmation_required") {
        if (supplierGuardWarning) supplierGuardWarning.hidden = false;
        if (supplierGuardReason) supplierGuardReason.textContent = supplierReaddOperatorMessage(payload.guard);
      }
      const error = new Error(
        payload.code === "supplier_product_readd_confirmation_required"
          ? supplierReaddOperatorMessage(payload.guard)
          : payload.error || `Erreur serveur HTTP ${response.status}`,
      );
      error.code = payload.code || "capture_http_error";
      error.payload = payload;
      error.status = response.status;
      throw error;
    }
    // A single-capture acknowledgement is consumed by this successful
    // request, just like the per-item acknowledgement copied into a queue.
    if (confirmSupplierReadd) confirmSupplierReadd.checked = false;
    if (supplierGuardWarning) supplierGuardWarning.hidden = true;
    if (
      regenerateEbayId
      && isDescriptionOnlyRegeneration(regenerationOptions)
    ) {
      const restored = await restoreSupplierDescriptionWithoutAi({
        ebayId: regenerateEbayId,
        productDraftId: payload.productDraftId,
      });
      await completeSupplierDescriptionRestoration(restored);
      return captureTelemetry;
    }
    await replaceWorkflowForCapturedProduct({
      status: "CAPTURED",
      shopId: settings.shopId,
      marketplaceId: payload.marketplaceId || settings.marketplaceId,
      publicationMode: settings.publicationMode,
      openAfterPublication: settings.openAfterPublication,
      taxonomyQuery: settings.taxonomyQuery,
      productDraftId: payload.productDraftId,
      providerLabel: payload.source.providerLabel,
      sourceId: payload.source.id,
      sourceUrl: submittedSourceUrl,
      sourceVideoCount: payload.source.videoCount,
      blobVideoDetected: page.blobVideoDetected,
      purpose: regenerateEbayId ? "regenerate" : "create",
      regenerateEbayId: regenerateEbayId || "",
      ...(regenerateEbayId && regenerationOptions
        ? { regenerationOptions: { ...regenerationOptions } }
        : {}),
      ...(regenerateEbayId && regenerationOptions?.reevaluateCategory === false
        ? {
          categoryResponseText: JSON.stringify(regenerationOptions.currentCategoryResponse),
          categoryResponseCount: 1,
        }
        : {}),
    });
    showStatus(
      `${provider.label} : produit #${payload.productDraftId} `
        + (payload.reused ? "repris" : "cree")
        + (payload.source?.videoCount ? ` · ${payload.source.videoCount} vidéo` : "")
        + (regenerateEbayId ? ". Régénération : comparaison de l'annonce actuelle…" : ". Préparation automatique…"),
      "success",
    );
    if (
      regenerateEbayId
      && regenerationOptions
      && !regenerationOptions.optimizeTitle
      && !regenerationOptions.reevaluateCategory
      && !regenerationOptions.regenerateDescription
    ) {
      const summary = "Données fournisseur actualisées sans modification de l'annonce eBay.";
      await resetCaptureInputs();
      if (captureQueue.running) await advanceCaptureQueue("done", summary);
      else showStatus(summary, "success");
      return captureTelemetry;
    }
    await advanceAssistedWorkflow();
    return captureTelemetry;
  } finally {
    captureButton.disabled = false;
    renderCaptureQueue();
  }
}

let listingRegenFromOverlayAt = 0;

async function consumePendingListingRegeneration() {
  const stored = await chrome.storage.local.get("pendingListingRegeneration");
  const pending = stored.pendingListingRegeneration;
  if (!pending?.listingUrl) return;
  const requestedAt = Number(pending.requestedAt) || 0;
  if (requestedAt && requestedAt === listingRegenFromOverlayAt) return;
  listingRegenFromOverlayAt = requestedAt || Date.now();
  await chrome.storage.local.set({ pendingListingRegeneration: null });
  if (regenerateListingUrl) regenerateListingUrl.value = pending.listingUrl;
  if (listingRegenerationDetails) listingRegenerationDetails.open = true;
  showStatus("Régénération depuis la fiche eBay…");
  await regenerateCurrentListing();
}

async function fillRegenerateListingUrlFromTab() {
  if (!regenerateListingUrl || regenerateListingUrl.value.trim()) return;
  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    const parsed = parseEbayListingUrl(tab?.url);
    if (parsed) regenerateListingUrl.value = parsed.url;
  } catch {
    // Pas d'onglet eBay.
  }
}

async function resolveListingForRegeneration(listingUrl) {
  const credentials = marketplaceCredentials();
  if (!credentials) throw new Error("Connectez d'abord le shop.");
  const response = await fetch(`${credentials.serverUrl}/api/ebay/listing-regeneration/resolve`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${credentials.shopToken}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ shopId: credentials.shopId, listingUrl }),
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload.error || `Erreur serveur HTTP ${response.status}`);
  return payload;
}

function currentCategoryResponseForRegeneration(payload) {
  return {
    selected_category_id: String(payload.categoryId || ""),
    reason: "Conserver la catégorie eBay actuelle pour cette régénération ciblée.",
    evidence: String(payload.sourceTitle || payload.listingTitle || "Produit fournisseur"),
    refined_query: null,
  };
}

async function startRegenerationFromStoredSource(payload, selectedOptions) {
  const settings = normalizedSettings(false);
  const productDraftId = Number(payload.productDraftId);
  if (!Number.isInteger(productDraftId) || productDraftId <= 0) {
    throw new Error(
      "La source enregistrée ne possède pas encore de brouillon assistant. " +
      "Cochez « Actualiser les données depuis la fiche fournisseur » pour l'initialiser.",
    );
  }
  if (isDescriptionOnlyRegeneration(selectedOptions)) {
    const restored = await restoreSupplierDescriptionWithoutAi({
      ebayId: payload.ebayId,
      productDraftId,
    });
    await completeSupplierDescriptionRestoration(restored);
    return;
  }
  const currentCategoryResponse = currentCategoryResponseForRegeneration(payload);
  const options = { ...selectedOptions, currentCategoryResponse };
  await replaceWorkflowForCapturedProduct({
    status: "CAPTURED",
    shopId: settings.shopId,
    marketplaceId: payload.marketplaceId,
    publicationMode: settings.publicationMode,
    openAfterPublication: settings.openAfterPublication,
    taxonomyQuery: settings.taxonomyQuery,
    productDraftId,
    providerLabel: "Source fournisseur enregistrée",
    sourceId: payload.sourceReference || String(payload.productId),
    sourceUrl: payload.sourceUrl,
    purpose: "regenerate",
    regenerateEbayId: payload.ebayId,
    regenerationOptions: options,
    ...(selectedOptions.reevaluateCategory
      ? {}
      : {
        categoryResponseText: JSON.stringify(currentCategoryResponse),
        categoryResponseCount: 1,
      }),
  });
  showStatus("Préparation ciblée depuis les données fournisseur enregistrées…");
  await advanceAssistedWorkflow();
}

async function regenerateCurrentListing() {
  const credentials = marketplaceCredentials();
  if (!credentials) {
    throw new Error("Connectez d'abord le shop.");
  }
  const listingRef = (regenerateListingUrl?.value || "").trim();
  const selectedOptions = regenerationOptionsFromUi();
  if (!selectedOptions.optimizeTitle && !selectedOptions.reevaluateCategory
      && !selectedOptions.regenerateDescription && !selectedOptions.refreshSupplier) {
    throw new Error("Cochez au moins un élément à traiter.");
  }
  await persistRegenerationOptions();
  const fromInput = parseEbayListingUrl(listingRef);
  let listingUrl = fromInput?.url || listingRef;
  if (!listingUrl) {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    const parsed = parseEbayListingUrl(tab?.url);
    if (!parsed) {
      throw new Error("Collez une URL d'annonce eBay (ebay.fr, ebay.de, ebay.co.uk, ebay.com).");
    }
    listingUrl = parsed.url;
    if (regenerateListingUrl) regenerateListingUrl.value = listingUrl;
  }
  if (regenerateListingButton) regenerateListingButton.disabled = true;
  if (regenerateListingProgress) {
    regenerateListingProgress.textContent = "Recherche de la fiche fournisseur attachée…";
  }
  try {
    const payload = await resolveListingForRegeneration(listingUrl);
    if (regenerateListingProgress) {
      regenerateListingProgress.textContent = `Source : ${payload.sourceTitle || payload.sourceUrl}`;
    }
    const currentCategoryResponse = currentCategoryResponseForRegeneration(payload);
    const options = { ...selectedOptions, currentCategoryResponse };
    if (!selectedOptions.refreshSupplier) {
      await discardStaleWorkflow();
      await startRegenerationFromStoredSource(payload, selectedOptions);
      if (regenerateListingProgress) {
        regenerateListingProgress.textContent = isDescriptionOnlyRegeneration(selectedOptions)
          ? `Description HTML de ${payload.ebayId} restaurée sans IA.`
          : `Traitement ciblé de ${payload.ebayId} en cours.`;
      }
      return;
    }
    showStatus("Ouverture de la fiche fournisseur pour régénération…");
    let lastError = null;
    for (let attempt = 0; attempt <= STEP_AUTO_RETRY_LIMIT; attempt += 1) {
      try {
        if (attempt > 0) {
          showStatus(
            `Collecte du DOM : relance automatique ${attempt}/${STEP_AUTO_RETRY_LIMIT}…`,
          );
          await sleep(1000);
        }
        if (attempt === STEP_AUTO_RETRY_LIMIT && lastError && isMissingProductImageError(lastError)) {
          await recoverMissingProductImages(payload.sourceUrl);
        }
        const tabId = await loadQueueTabWithRetries(payload.sourceUrl);
        await captureFromTab(tabId, {
          regenerateEbayId: payload.ebayId,
          expectedSourceUrl: payload.sourceUrl,
          regenerationOptions: options,
        });
        lastError = null;
        break;
      } catch (error) {
        lastError = error;
        if (isOperatorOnlyError(error) || attempt >= STEP_AUTO_RETRY_LIMIT) throw error;
        if (isMissingProductImageError(error)) {
          showStatus(
            `Images pas encore prêtes, relance automatique ${attempt + 1}/${STEP_AUTO_RETRY_LIMIT}…`,
          );
        }
      }
    }
    if (regenerateListingProgress) {
      regenerateListingProgress.textContent = `Régénération de ${payload.ebayId} en cours.`;
    }
  } finally {
    if (regenerateListingButton) regenerateListingButton.disabled = false;
  }
}

function bulkRegenerateLimit() {
  const raw = Number(bulkRegenerateCount?.value || 5);
  if (!Number.isFinite(raw)) return 5;
  return Math.min(MAX_BULK_REGENERATE, Math.max(1, Math.trunc(raw)));
}

function renderBulkRegeneratePreview(listings) {
  if (!bulkRegeneratePreview) return;
  bulkRegeneratePreview.replaceChildren();
  for (const listing of listings) {
    const row = document.createElement("li");
    row.textContent = `${listing.marketplaceId || "?"} · ${listing.listingTitle || listing.ebayId} · ${listing.sourceUrl}`;
    bulkRegeneratePreview.append(row);
  }
}

async function fetchOldestRegenerableListings(limit) {
  const credentials = marketplaceCredentials();
  if (!credentials) {
    throw new Error("Connectez d'abord le shop.");
  }
  const resolved = await fetch(`${credentials.serverUrl}/api/ebay/listing-regeneration/oldest`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${credentials.shopToken}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      shopId: credentials.shopId,
      limit,
    }),
  });
  const payload = await resolved.json().catch(() => ({}));
  if (!resolved.ok) {
    throw new Error(payload.error || `Erreur serveur HTTP ${resolved.status}`);
  }
  return Array.isArray(payload.listings) ? payload.listings : [];
}

async function previewBulkRegeneration() {
  const selectedOptions = regenerationOptionsFromUi();
  if (
    !selectedOptions.optimizeTitle
    && !selectedOptions.reevaluateCategory
    && selectedOptions.regenerateDescription
    && selectedOptions.refreshSupplier
  ) {
    const credentials = marketplaceCredentials();
    if (!credentials) throw new Error("Connectez d'abord le shop.");
    const payload = await bulkApiRequest(
      `/api/ebay/description-restoration-campaign?shopId=${encodeURIComponent(credentials.shopId)}`,
      null,
      { method: "GET" },
    );
    const campaign = payload.campaign;
    renderBulkRegeneratePreview([]);
    if (regenerateListingProgress) {
      regenerateListingProgress.textContent = campaign
        ? `Campagne descriptions #${campaign.id} · ${campaign.succeededCount}/${campaign.totalCount} réussies · `
          + `${campaign.remainingCount} restantes.`
        : `${payload.eligibleCount || 0} description(s) fournisseur à reprendre.`;
    }
    return;
  }
  if (
    selectedOptions.optimizeTitle
    && !selectedOptions.reevaluateCategory
    && !selectedOptions.regenerateDescription
    && !selectedOptions.refreshSupplier
  ) {
    const credentials = marketplaceCredentials();
    if (!credentials) throw new Error("Connectez d'abord le shop.");
    const payload = await bulkApiRequest(
      `/api/ebay/title-optimization-campaign?shopId=${encodeURIComponent(credentials.shopId)}`,
      null,
      { method: "GET" },
    );
    const campaign = payload.campaign;
    renderBulkRegeneratePreview([]);
    if (regenerateListingProgress) {
      regenerateListingProgress.textContent = campaign
        ? `Campagne #${campaign.id} · ${campaign.succeededCount}/${campaign.totalCount} réussis · `
          + `${campaign.remainingCount} restants (${campaign.queuedCount} en attente, `
          + `${campaign.leasedCount} en cours, ${campaign.retryWaitCount} en relance) · `
          + `${campaign.failedCount + campaign.needsActionCount} à revoir.`
        : `${payload.eligibleCount || 0} annonce(s) éligible(s) à mettre en file.`;
    }
    return;
  }
  const listings = await fetchOldestRegenerableListings(bulkRegenerateLimit());
  renderBulkRegeneratePreview(listings);
  if (regenerateListingProgress) {
    regenerateListingProgress.textContent = listings.length
      ? `${listings.length} annonce(s) les plus anciennes prêtes.`
      : "Aucune annonce régénérable (source fournisseur + marketplace FR/DE/UK/US).";
  }
  if (!listings.length) {
    throw new Error("Aucune annonce régénérable pour ce shop.");
  }
}

async function joinGlobalTitleCampaign() {
  const payload = await bulkApiRequest("/api/ebay/title-optimization-campaign", {
    humanReview: regenerationOptionsFromUi().humanReview,
  });
  const campaign = payload.campaign;
  captureQueue = emptyCaptureQueueState({
    kind: "regenerate",
    running: ["queued", "running"].includes(campaign.status),
    paused: campaign.status === "blocked",
    pauseReason: campaign.blockerMessage || "",
    tabId: captureQueue.tabId || null,
    items: [],
    jobId: campaign.id,
    campaignType: "title_powerup",
    campaignSummary: campaign,
  });
  await ensureBulkWorkerId();
  await persistCaptureQueue();
  renderBulkRegeneratePreview([]);
  renderCaptureQueue();
  if (regenerateListingProgress) {
    regenerateListingProgress.textContent =
      `Campagne #${campaign.id} · ${campaign.succeededCount}/${campaign.totalCount} réussis · `
      + `${campaign.remainingCount} restants.`;
  }
  showStatus(
    campaign.joinedExisting
      ? "Campagne de titres rejointe ; récupération du prochain listing libre…"
      : `Campagne de ${campaign.totalCount} titres créée ; récupération du premier listing…`,
    "success",
  );
  if (captureQueue.running) await runCurrentCaptureQueueItem();
}

async function joinGlobalDescriptionCampaign() {
  const payload = await bulkApiRequest("/api/ebay/description-restoration-campaign", {});
  const campaign = payload.campaign;
  captureQueue = emptyCaptureQueueState({
    kind: "regenerate",
    running: ["queued", "running"].includes(campaign.status),
    paused: campaign.status === "blocked",
    pauseReason: campaign.blockerMessage || "",
    tabId: captureQueue.tabId || null,
    items: [],
    jobId: campaign.id,
    campaignType: "supplier_description_restore_20261130",
    campaignSummary: campaign,
  });
  await ensureBulkWorkerId();
  await persistCaptureQueue();
  renderBulkRegeneratePreview([]);
  renderCaptureQueue();
  showStatus(
    campaign.joinedExisting
      ? "Campagne de descriptions rejointe ; récupération du prochain listing libre…"
      : `Campagne de ${campaign.totalCount} descriptions créée ; récupération du premier listing…`,
    "success",
  );
  if (captureQueue.running) await runCurrentCaptureQueueItem();
}

async function startBulkRegeneration() {
  const selectedOptions = regenerationOptionsFromUi();
  if (!selectedOptions.optimizeTitle && !selectedOptions.reevaluateCategory
      && !selectedOptions.regenerateDescription && !selectedOptions.refreshSupplier) {
    throw new Error("Cochez au moins un élément à traiter.");
  }
  await persistRegenerationOptions();
  await discardStaleWorkflow();
  if (captureQueue.running && captureQueue.paused) {
    stopBulkHeartbeat();
    if (bulkRetryTimer) clearTimeout(bulkRetryTimer);
    bulkRetryTimer = null;
    await resetCaptureInputs();
    captureQueue = emptyCaptureQueueState({
      kind: "regenerate",
      tabId: captureQueue.tabId || null,
    });
    await persistCaptureQueue();
  }
  if (captureQueue.running) {
    throw new Error("Une file est déjà en cours. Mettez-la en pause, arrêtez-la ou utilisez Reprendre.");
  }
  if (workflow?.publicationStatus === "FAILED") {
    await resetCaptureInputs();
  }
  if (isUsableListingWorkflow()) {
    throw new Error("Terminez ou réinitialisez la fiche en cours avant de démarrer une file.");
  }
  if (
    !selectedOptions.optimizeTitle
    && !selectedOptions.reevaluateCategory
    && selectedOptions.regenerateDescription
    && selectedOptions.refreshSupplier
  ) {
    await joinGlobalDescriptionCampaign();
    return;
  }
  if (
    selectedOptions.optimizeTitle
    && !selectedOptions.reevaluateCategory
    && !selectedOptions.regenerateDescription
    && !selectedOptions.refreshSupplier
  ) {
    await joinGlobalTitleCampaign();
    return;
  }
  const listings = await fetchOldestRegenerableListings(bulkRegenerateLimit());
  renderBulkRegeneratePreview(listings);
  if (!listings.length) {
    throw new Error("Aucune annonce régénérable pour ce shop.");
  }
  captureQueue = emptyCaptureQueueState({
    kind: "regenerate",
    running: true,
    tabId: captureQueue.tabId || null,
    items: listings.map((listing) => ({
      url: listing.sourceUrl,
      ebayId: listing.ebayId,
      listingUrl: listing.listingUrl || "",
      listingTitle: listing.listingTitle || "",
      marketplaceId: listing.marketplaceId || "",
      purpose: "regenerate",
      regenerationOptions: { ...selectedOptions },
      status: "pending",
      detail: "",
    })),
  });
  await createDurableBulkJob();
  await persistCaptureQueue();
  renderCaptureQueue();
  showStatus(`Régénération des ${listings.length} annonce(s) les plus anciennes…`);
  await runCurrentCaptureQueueItem();
}

async function downloadDomDiagnosticReport() {
  const stored = await chrome.storage.local.get([
    "chatgptDomDiagnosticReport",
    "chatgptDomTelemetry",
  ]);
  const diagnostic = stored.chatgptDomDiagnosticReport;
  const telemetry = stored.chatgptDomTelemetry;
  if (!diagnostic?.events?.length && !telemetry?.events?.length) {
    throw new Error("Aucune télémétrie DOM ChatGPT n'est disponible.");
  }
  const completedAt = diagnostic?.completedAt || telemetry?.updatedAt || new Date().toISOString();
  const report = {
    exportedAt: new Date().toISOString(),
    nativeTelemetry: telemetry || null,
    onDemandDiagnostic: diagnostic || null,
  };
  const blob = new Blob([JSON.stringify(report, null, 2)], {
    type: "application/json;charset=utf-8",
  });
  const href = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = href;
  link.download = `chatgpt-dom-diagnostic-${completedAt.replace(/[:.]/g, "-")}.json`;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(href), 1000);
}

async function startDomDiagnostic() {
  await discardStaleWorkflow();
  if (captureQueue.running) {
    throw new Error("Terminez ou arrêtez la file en cours avant le diagnostic DOM.");
  }
  if (isUsableListingWorkflow()) {
    throw new Error("Terminez ou réinitialisez la fiche en cours avant le diagnostic DOM.");
  }
  const count = Number(domDiagnosticCount?.value) === 2 ? 2 : 3;
  const listings = await fetchOldestRegenerableListings(count);
  renderBulkRegeneratePreview(listings);
  if (!listings.length) throw new Error("Aucune annonce régénérable pour ce diagnostic.");
  const runId = crypto.randomUUID ? crypto.randomUUID() : `dom-${Date.now()}`;
  await chrome.storage.local.set({
    chatgptDomDiagnosticReport: {
      schemaVersion: 1,
      recorderVersion: "listing-capture-dom-v1",
      runId,
      startedAt: new Date().toISOString(),
      shopId: Number(shopId.value),
      requestedProducts: listings.length,
      events: [],
    },
  });
  captureQueue = emptyCaptureQueueState({
    kind: "dom_diagnostic",
    running: true,
    items: listings.map((listing, index) => ({
      url: listing.sourceUrl,
      ebayId: listing.ebayId,
      listingUrl: listing.listingUrl || "",
      listingTitle: listing.listingTitle || "",
      marketplaceId: listing.marketplaceId || "",
      purpose: "dom_diagnostic",
      diagnosticIndex: index + 1,
      status: "pending",
      detail: "",
    })),
  });
  await persistCaptureQueue();
  renderCaptureQueue();
  if (downloadDomDiagnosticButton) downloadDomDiagnosticButton.hidden = true;
  showStatus(`Diagnostic DOM ChatGPT : 1/${listings.length}…`);
  await runCurrentCaptureQueueItem();
}

async function captureCurrentPage() {
  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab?.id) {
      throw new Error("Aucun onglet actif accessible.");
    }
    let lastError = null;
    for (let attempt = 0; attempt <= CAPTURE_AUTO_RETRY_COUNT; attempt += 1) {
      try {
        await captureFromTab(tab.id);
        return;
      } catch (error) {
        lastError = error;
        const message = error instanceof Error ? error.message : String(error);
        if (/déjà été capturée/.test(message)) {
          showStatus("Produit déjà présent dans le shop interne. Capture ignorée.", "success");
          return;
        }
        if (attempt < CAPTURE_AUTO_RETRY_COUNT) {
          showStatus(
            `Collecte du DOM : relance automatique ${attempt + 1}/${CAPTURE_AUTO_RETRY_COUNT}…`,
          );
          await sleep(800);
        }
      }
    }
    showStatus(lastError instanceof Error ? lastError.message : String(lastError), "error");
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    if (/déjà été capturée/.test(message)) {
      showStatus("Produit déjà présent dans le shop interne. Capture ignorée.", "success");
      return;
    }
    showStatus(message, "error");
  }
}

function assistantBusy() {
  return assistantChainRunning ||
    chatgptJobRunning() ||
    workflow?.assistedChain === "running";
}

async function advanceAssistedWorkflow() {
  if (!workflow) return;
  if (workflow.draftId) {
    await resumePublicationIfNeeded();
    return;
  }
  const categoryOk = isCategoryShapedJson(currentCategoryJson());
  const listingOk = isExpectedListingJson(currentListingJson());
  if (listingOk && categoryOk) {
    if (assistantBusy()) return;
    await createInternalDraft();
    return;
  }
  if (assistantBusy()) return;
  if (["error", "needs_login"].includes(chatgptJob?.status) && !categoryOk && !listingOk) {
    if (!isListingRegeneration() || chatgptJob?.status === "needs_login") return;
  }
  if ((assistantNeedsManual || workflow.assistantNeedsManual) && !categoryOk && !listingOk) {
    if (!isListingRegeneration()) return;
  }
  await startAssistedChatgptChain();
}

async function resumePublicationIfNeeded() {
  if (!workflow?.draftId || preparePublicationRunning) return;
  const status = workflow.publicationStatus;
  if (status === "AWAITING_CONFIRMATION") {
    await maybeAutoConfirmZeroFees();
    return;
  }
  if (status === "COMPLETED") {
    const listingId = workflow.listingId || "";
    if (openAfterPublication.checked) {
      await openPublishedEbayListing(
        workflow.marketplaceId,
        listingId,
        workflow.publicListingUrl,
        { active: false, bulkOnly: true },
      );
    }
    const summary = listingId
      ? `Annonce ${listingId} déjà publiée ou publication reprise avec succès.`
      : "Publication eBay déjà terminée.";
    await resetCaptureInputs();
    if (captureQueue.running) {
      await advanceCaptureQueue("done", summary);
    } else {
      showStatus(`${summary} Prêt pour une nouvelle capture.`, "success");
    }
    return;
  }
  if (status === "NEEDS_REVIEW" || workflow.sellFlowUrl) {
    await resetCaptureInputs();
    return;
  }
  if (status === "FAILED") {
    try {
      await continueAfterInternalDraft(workflow.draftId);
    } catch (error) {
      showStatus(error instanceof Error ? error.message : String(error), "error");
    }
    return;
  }
  if (status === "AWAITING_ASPECTS") {
    if (isListingRegeneration()) {
      try {
        await continueAfterInternalDraft(workflow.draftId);
      } catch (error) {
        showStatus(error instanceof Error ? error.message : String(error), "error");
      }
    }
    return;
  }
  if (
    status &&
    PUBLICATION_IN_PROGRESS.has(status) &&
    status !== "VALIDATING" &&
    status !== "ESTIMATING_FEES"
  ) {
    startPublicationStatusPolling();
    return;
  }
  showStatus(
    workflowPublicationMode() === "immediate"
      ? "Estimation des frais eBay…"
      : "Envoi du brouillon dans Review…",
  );
  try {
    await continueAfterInternalDraft(workflow.draftId);
  } catch (error) {
    showStatus(error instanceof Error ? error.message : String(error), "error");
  }
}

async function openCategoryChat() {
  try {
    if (assistantNeedsManual || workflow?.assistantNeedsManual) {
      showStatus("Prompt catégorie copié. Collez le JSON ci-dessous.");
      await copyStoredPrompt("category");
      return;
    }
    showStatus("Préparation ChatGPT : catégorie puis champs…");
    await startAssistedChatgptChain();
  } catch (error) {
    unfoldManualPrompts();
    showStatus(error instanceof Error ? error.message : String(error), "error");
  }
}

async function openListingChat() {
  try {
    if (categoryResponseInput.value.trim()) {
      await saveWorkflow({
        ...workflow,
        categoryResponseText: categoryResponseInput.value,
      });
    }
    if (assistantNeedsManual || workflow?.assistantNeedsManual) {
      showStatus("Prompt champs copié. Collez le JSON ci-dessous.");
      await copyStoredPrompt("listing");
      return;
    }
    showStatus("Préparation ChatGPT : champs puis estimation…");
    await startAssistedChatgptChain();
  } catch (error) {
    unfoldManualPrompts();
    showStatus(error instanceof Error ? error.message : String(error), "error");
  }
}

function localContractCorrectionPrompt(error, previousJson, kind) {
  const message = String(error?.payload?.error || error?.message || "").trim();
  if (!message) return "";
  let previous = previousJson;
  if (previous && typeof previous === "object") {
    try {
      previous = JSON.stringify(previous, null, 2);
    } catch {
      previous = String(previous);
    }
  }
  previous = String(previous || "").trim() || "{}";
  const schema = kind === "category"
    ? "Return only {selected_category_id, reason, evidence, refined_query}. Use null for refined_query when a candidate is suitable."
    : "Return one complete FIELDS JSON object with exactly title and aspects. The server owns description and images. Use null, not empty strings, for unknown optional aspect values.";
  return (
    "VALIDATION FAILED. Fix the previous JSON and return one complete corrected object.\n\n" +
    `ISSUES\n${JSON.stringify([{ code: "contract_error", message }], null, 2)}\n\n` +
    `PREVIOUS JSON\n${previous}\n\n` +
    `${schema}\n` +
    "STRICT OUTPUT: Return only the JSON object: exactly one RFC 8259 JSON object on one line. " +
    "Use straight double quotes, no Markdown fences, and no commentary.\n"
  );
}

function isNonRetryableAssistantError(error) {
  const status = Number(error?.status || 0);
  const message = String(error?.payload?.error || error?.message || "");
  if (error?.payload?.retryable === false) return true;
  if (status === 401 || status >= 500) return true;
  return /eBay REST|HTTP 5\d\d|: 20500:|System error|Connectez-vous à ChatGPT|draft lineage|lineage already exists/i.test(message);
}

function isStuckPublishingError(error) {
  const message = String(error?.payload?.error || error?.message || "");
  return /cannot be created from status PUBLISHING/i.test(message)
    || /fee estimation must be completed before confirmation/i.test(message);
}

function isSkippableEbayPolicyError(error) {
  const message = String(
    error?.payload?.error || error?.message || error || workflow?.lastError || ""
  );
  return /21920300|17523|keine Offline-Zahlungen|Offline-Zahlungen ausgewählt|nicht verschickt wird/i.test(
    message,
  );
}

let skipPolicyInFlight = false;

async function skipQueueItemForEbayPolicy(error) {
  if (!captureQueue.running || skipPolicyInFlight) return false;
  if (!isSkippableEbayPolicyError(error)) return false;
  skipPolicyInFlight = true;
  try {
    const message = String(
      error?.payload?.error || error?.message || workflow?.lastError || error || ""
    ).trim();
    const detail = message
      ? `Mis de côté (politique eBay) : ${message}`
      : "Mis de côté (politique eBay).";
    await resetCaptureInputs();
    await advanceCaptureQueue("skipped", detail);
    return true;
  } finally {
    skipPolicyInFlight = false;
  }
}

function isOperatorOnlyError(error) {
  const status = Number(error?.status || 0);
  const message = String(error?.payload?.error || error?.message || "");
  if (error?.payload?.retryable === false) return true;
  if (status === 401) return true;
  if (
    error?.code === "needs_login"
    || error?.code === "cancelled"
    || error?.code === "prompt_retry_exhausted"
    || error?.code === "source_redirect_requires_confirmation"
    || error?.code === "supplier_product_policy_blocked"
    || error?.code === "supplier_product_readd_confirmation_required"
  ) return true;
  return /21920443|Connectez-vous à ChatGPT|Aucun onglet actif|déjà été capturée|draft lineage|lineage already exists|shop eBay integration is not validated|supplier product was previously removed|produit fournisseur.*déjà.*retiré|confirmation requise.*retir/i.test(message);
}

function isCategoryRefinement(error) {
  return error?.payload?.code === "category_refinement_required"
    && Boolean(String(error?.payload?.refinedQuery || "").trim());
}

function validationCorrectionPrompt(error, originalPrompt, { reuseTab, previousJson, kind } = {}) {
  if (isNonRetryableAssistantError(error)) return "";
  let followup = String(error?.payload?.correctionPrompt || "").trim();
  if (!followup) {
    followup = localContractCorrectionPrompt(error, previousJson, kind);
  }
  if (!followup) return "";
  if (error?.payload?.replaceOriginalPrompt === true) return followup;
  const context = String(originalPrompt || "").trim();
  if (reuseTab || !context) return followup;
  return `${context}\n\n---\n${followup}`;
}

function listingValidationCorrectionPrompt(error, originalPrompt, options) {
  return validationCorrectionPrompt(error, originalPrompt, options);
}

async function liveChatgptTabId() {
  const candidates = [chatgptJob?.tabId, captureQueue?.chatTabId].filter(Boolean);
  try {
    const [active] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
    if (active?.id) candidates.push(active.id);
  } catch {
    // Pas d'onglet actif lisible depuis le popup fermé.
  }
  const seen = new Set();
  for (const tabId of candidates) {
    if (!tabId || seen.has(tabId)) continue;
    seen.add(tabId);
    try {
      const tab = await chrome.tabs.get(tabId);
      const url = tab.url || tab.pendingUrl || "";
      if (/chatgpt\.com|chat\.openai\.com/.test(url)) return tabId;
    } catch {
      // L'onglet ChatGPT a pu être fermé après extraction du JSON.
    }
  }
  return null;
}

async function autoCorrectChatJson(error) {
  const kind = error?.payload?.correctionKind === "category" ? "category" : "listing";
  const categoryRefinement = kind === "category" && isCategoryRefinement(error);
  const reuseTabId = await liveChatgptTabId();
  const originalPrompt = kind === "category"
    ? (categoryPromptInput?.value || workflow?.categoryPrompt || "")
    : (listingPromptInput?.value || workflow?.listingPrompt || "");
  const prompt = validationCorrectionPrompt(error, originalPrompt, {
    reuseTab: Boolean(reuseTabId),
    previousJson: kind === "category"
      ? (categoryResponseInput?.value || workflow?.categoryResponseText)
      : (listingResponseInput?.value || workflow?.listingResponseText),
    kind,
  });
  if (!prompt) return false;
  if (kind === "category") {
    const refinedQuery = String(error?.payload?.refinedQuery || "").trim();
    const history = Array.isArray(workflow?.taxonomyQueryHistory)
      ? workflow.taxonomyQueryHistory.map((value) => String(value || "").trim()).filter(Boolean)
      : [];
    const currentQuery = String(workflow?.taxonomyQuery || "").trim();
    if (refinedQuery && currentQuery && !history.some((value) => value.toLocaleLowerCase() === currentQuery.toLocaleLowerCase())) {
      history.push(currentQuery);
    }
    await saveWorkflow({
      ...workflow,
      taxonomyQuery: refinedQuery || workflow.taxonomyQuery || "",
      taxonomyQueryHistory: history.slice(-6),
      categoryCandidateHistory: mergeCategoryCandidateHistory(
        workflow.categoryCandidateHistory,
        error?.payload?.categoryCandidates,
      ),
      categoryDecisionMode: String(error?.payload?.categoryDecisionMode || "").trim()
        || workflow.categoryDecisionMode
        || "",
      categoryPrompt: prompt,
    });
  }
  const issueSummary = Array.isArray(error?.payload?.issues)
    ? error.payload.issues.slice(0, 3).map((issue) =>
      `${issue.field || issue.code}: ${issue.message}`
    ).join(" | ")
    : "";
  const retryLabel = kind === "category"
    ? "La catégorie eBay a été rejetée. Relance du premier prompt…"
    : "Les champs eBay ont été rejetés. Relance du second prompt…";
  if (categoryRefinement) {
    showStatus(
      `Recherche eBay affinée avec « ${String(error.payload.refinedQuery).trim()} ». Enchaînement immédiat…`,
    );
  } else {
    showStatus(`${retryLabel}${issueSummary ? ` ${issueSummary}` : ""} Nouvelle tentative dans 5 s…`);
    await sleep(5000);
  }
  const response = await chrome.runtime.sendMessage({
    type: "START_CHATGPT_JOB",
    kind,
    prompt,
    chatUrl: workflow?.chatUrl,
    reuseTabId,
    // A correction belongs to the current item: keep its conversation open
    // even when Chrome had to recreate the tab before this request.
    closeWhenDone: false,
    imageUrl: kind === "listing" ? (workflow?.primaryImageUrl || "") : "",
  });
  await loadWorkflow();
  if (!response?.ok) {
    throw new Error(response?.error || error.message);
  }
  return true;
}

async function autoCorrectListingJson(error) {
  return autoCorrectChatJson(error);
}

async function createInternalDraft() {
  const ownsChain = !assistantChainRunning;
  if (ownsChain) assistantChainRunning = true;
  createDraftButton.disabled = true;
  try {
    let category = parseChatJson(categoryResponseInput.value, "La reponse categorie");
    let listing = parseChatJson(listingResponseInput.value, "La reponse des champs");
    showStatus("Validation Python et creation du brouillon interne...");
    let payload = null;
    for (let attempt = 0; attempt <= STEP_AUTO_RETRY_LIMIT; attempt += 1) {
      try {
        if (attempt > 0) {
          showStatus(
            `Brouillon interne : relance automatique ${attempt}/${STEP_AUTO_RETRY_LIMIT}…`,
          );
          await sleep(800);
          category = parseChatJson(categoryResponseInput.value, "La reponse categorie");
          listing = parseChatJson(listingResponseInput.value, "La reponse des champs");
        }
        try {
          payload = await assistantRequest("complete", {
            categoryResponse: category.parsed,
            listingResponse: listing.parsed,
            descriptionTemplate: normalizedDescriptionTemplate(),
          });
        } catch (error) {
          if (isOperatorOnlyError(error)) throw error;
          const corrected = await autoCorrectChatJson(error);
          if (!corrected) throw error;
          await loadWorkflow();
          category = parseChatJson(categoryResponseInput.value, "La reponse categorie");
          listing = parseChatJson(listingResponseInput.value, "La reponse des champs");
          showStatus("JSON ChatGPT corrige. Nouvelle validation...");
          payload = await assistantRequest("complete", {
            categoryResponse: category.parsed,
            listingResponse: listing.parsed,
            descriptionTemplate: normalizedDescriptionTemplate(),
          });
        }
        break;
      } catch (error) {
        if (isOperatorOnlyError(error) || attempt >= STEP_AUTO_RETRY_LIMIT) throw error;
      }
    }
    if (!payload) {
      throw new Error("Création du brouillon interne impossible après 3 relances.");
    }
    await saveWorkflow({
      ...workflow,
      status: "INTERNAL_DRAFT",
      categoryResponseText: category.normalized,
      listingResponseText: listing.normalized,
      draftId: payload.draftId,
      completedAspects: payload.completedAspects || [],
    });
    await continueAfterInternalDraft(payload.draftId);
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    const jsonError = /n'est pas un objet JSON|est vide/i.test(message) && !/eBay REST/i.test(message);
    if (jsonError && !workflow?.draftId) {
      assistantNeedsManual = true;
      await saveWorkflow({
        ...workflow,
        assistantNeedsManual: true,
        assistedChain: null,
        lastError: message,
      });
    } else {
      assistantNeedsManual = false;
      await saveWorkflow({
        ...workflow,
        assistantNeedsManual: false,
        assistedChain: null,
        publicationStatus: workflow?.draftId ? (workflow.publicationStatus || "FAILED") : workflow?.publicationStatus,
        lastError: message,
      });
    }
    if (await skipQueueItemForEbayPolicy(error)) return;
    showStatus(message, "error");
  } finally {
    if (ownsChain) assistantChainRunning = false;
    renderWorkflow();
  }
}

async function pollPublicationProgress(draftId, activeRequest) {
  let stopped = false;
  const poll = async () => {
    if (stopped) return;
    try {
      const state = await assistantRequest("publication-status", { draftId });
      await saveWorkflow({
        ...workflow,
        publicationStatus: state.status,
        feeEstimate: state.feeEstimate || workflow.feeEstimate,
        lastError: state.lastError,
      });
    } catch {
      // The workflow row may not exist during the first milliseconds.
    }
  };
  const timer = setInterval(poll, 1200);
  try {
    return await activeRequest;
  } finally {
    stopped = true;
    clearInterval(timer);
  }
}

async function continueAfterInternalDraft(draftId) {
  const prepareReviewDraft = workflowPublicationMode() !== "immediate" && !isListingRegeneration();
  let lastError = null;
  for (let attempt = 0; attempt <= EBAY_PUBLICATION_RETRY_DELAYS_MS.length; attempt += 1) {
    try {
      if (attempt > 0) {
        const retryDelayMs = EBAY_PUBLICATION_RETRY_DELAYS_MS[attempt - 1];
        showStatus(
          `Préparation eBay : relance automatique ${attempt}/${EBAY_PUBLICATION_RETRY_DELAYS_MS.length} dans ${retryDelayMs / 1000} s…`,
        );
        await sleep(retryDelayMs);
      }
      if (prepareReviewDraft) {
        // Review is an eBay Item Draft, not an internal stop. Required aspects
        // are submitted so the operator reviews an already prepared listing.
        await createSellerItemDraft(draftId);
      } else {
        await preparePublication(draftId, {
          absorbMissingAspects: attempt === EBAY_PUBLICATION_RETRY_DELAYS_MS.length,
        });
      }
      return;
    } catch (error) {
      if (isStuckPublishingError(error)) {
        showStatus("Offre déjà en publication. Reprise de publishOffer…");
        await confirmPublication();
        return;
      }
      if (isSkippableEbayPolicyError(error) || isOperatorOnlyError(error)) throw error;
      lastError = error;
      if (attempt >= EBAY_PUBLICATION_RETRY_DELAYS_MS.length) throw error;
    }
  }
  throw lastError;
}

async function finishInternalReviewDraft(draftId) {
  await saveWorkflow({
    ...workflow,
    status: "INTERNAL_DRAFT",
    draftId,
    publicationStatus: "NEEDS_REVIEW",
    needsPreparePublication: false,
    lastError: null,
  });
  const summary = `Brouillon interne #${draftId} envoyé dans Review. Relisez, complétez les champs obligatoires, puis publiez.`;
  await resetCaptureInputs();
  if (captureQueue.running) {
    await advanceCaptureQueue("done", summary);
    return;
  }
  showStatus(`${summary} Prêt pour une nouvelle capture.`, "success");
}

async function applyMissingRequiredAspects(draftId, error) {
  const apiPayload = error instanceof Error ? error.payload : null;
  if (apiPayload?.code !== "required_aspect_missing" || !Array.isArray(apiPayload.missingAspects)) {
    return false;
  }
  const required = Array.isArray(apiPayload.requiredAspects) && apiPayload.requiredAspects.length
    ? apiPayload.requiredAspects
    : apiPayload.missingAspects;
  await saveWorkflow({
    ...workflow,
    draftId,
    publicationStatus: "AWAITING_ASPECTS",
    missingAspects: required,
    lastError: apiPayload.error,
    needsPreparePublication: false,
  });
  if ((workflow.automaticAspectRetries || 0) < 1) {
    await saveWorkflow({ ...workflow, automaticAspectRetries: 1 });
    setTimeout(() => retryMissingAspects().catch((retryError) => {
      showStatus(retryError instanceof Error ? retryError.message : String(retryError), "error");
    }), 0);
  } else {
    showStatus("La complétion automatique des champs eBay a échoué après deux essais.", "error");
  }
  return true;
}

async function createSellerItemDraft(draftId) {
  if (preparePublicationRunning) return null;
  preparePublicationRunning = true;
  showStatus(`Brouillon interne #${draftId} prêt. Création du brouillon eBay…`);
  await saveWorkflow({
    ...workflow,
    draftId,
    publicationStatus: "CREATING_EBAY_DRAFT",
    needsPreparePublication: true,
  });
  try {
    const created = await assistantRequest("item-draft", {
      draftId,
      confirmImageRights: true,
    });
    const effectiveDraftId = Number(created.draftId) > 0 ? Number(created.draftId) : draftId;
    const sellFlowUrl = created.sellFlowUrl;
    await saveWorkflow({
      ...workflow,
      status: "INTERNAL_DRAFT",
      draftId: effectiveDraftId,
      itemDraftId: created.itemDraftId,
      sellFlowUrl,
      publicationStatus: "COMPLETED",
      publicationMode: "review",
      needsPreparePublication: false,
      lastError: null,
    });
    if (!captureQueue.running && sellFlowUrl) {
      await chrome.tabs.create({ url: sellFlowUrl });
    }
    const summary = created.reused
      ? "Brouillon eBay déjà existant avec ses caractéristiques préremplies. Vérifiez-le puis publiez."
      : "Brouillon eBay créé avec ses caractéristiques préremplies. Vérifiez-le puis publiez.";
    await resetCaptureInputs();
    if (captureQueue.running) {
      await advanceCaptureQueue("done", sellFlowUrl ? `${summary} ${sellFlowUrl}` : summary);
      return;
    }
    showStatus(`${summary} Prêt pour une nouvelle capture.`, "success");
  } catch (error) {
    if (await applyMissingRequiredAspects(draftId, error)) return null;
    await saveWorkflow({
      ...workflow,
      draftId,
      publicationStatus: "FAILED",
      lastError: error instanceof Error ? error.message : String(error),
      needsPreparePublication: true,
    });
    throw error;
  } finally {
    preparePublicationRunning = false;
  }
}

async function preparePublication(draftId, { absorbMissingAspects = true } = {}) {
  if (preparePublicationRunning) return null;
  preparePublicationRunning = true;
  showStatus(`Brouillon interne #${draftId} valide. Préparation de l'offre non publiée...`);
  await saveWorkflow({ ...workflow, draftId, publicationStatus: "VALIDATING" });
  let prepared;
  try {
    prepared = await pollPublicationProgress(
      draftId,
      assistantRequest("prepare-publication", {
        draftId,
        confirmImageRights: true,
        publicationMode: workflowPublicationMode(),
        ...(isListingRegeneration() && workflow?.regenerationOptions
          ? { regenerationOptions: workflow.regenerationOptions }
          : {}),
      }),
    );
  } catch (error) {
    if (error?.payload?.code === "required_aspect_missing" && !absorbMissingAspects) {
      throw error;
    }
    if (await applyMissingRequiredAspects(draftId, error)) return null;
    const persisted = await assistantRequest("publication-status", { draftId }).catch(() => null);
    await saveWorkflow({
      ...workflow,
      draftId,
      publicationStatus: persisted?.status || "FAILED",
      lastError: persisted?.lastError || (error instanceof Error ? error.message : String(error)),
      needsPreparePublication: persisted?.status === "AWAITING_CONFIRMATION" ? false : true,
    });
    throw error;
  } finally {
    preparePublicationRunning = false;
  }
  const effectiveDraftId = Number(prepared.draftId) > 0 ? Number(prepared.draftId) : draftId;
  await saveWorkflow({
    ...workflow,
    status: "INTERNAL_DRAFT",
    draftId: effectiveDraftId,
    publicationStatus: prepared.status,
    feeEstimate: prepared.feeEstimate,
    price: prepared.price,
    publicationMode: prepared.publicationMode || workflowPublicationMode(),
    publicationQuantity: prepared.publicationQuantity,
    needsPreparePublication: false,
    lastError: null,
  });
  if (prepared.status === "COMPLETED" || prepared.stage === "COMPLETED" || prepared.published === true) {
    const listingId = prepared.listingId || workflow.listingId || "";
    if (openAfterPublication.checked) {
      await openPublishedEbayListing(
        workflow.marketplaceId,
        listingId,
        prepared.publicListingUrl,
        { active: false, bulkOnly: true },
      );
    }
    const summary = listingId
      ? `Annonce ${listingId} déjà publiée ou publication reprise avec succès.`
      : "Annonce déjà publiée ou publication reprise avec succès.";
    await resetCaptureInputs();
    if (captureQueue.running) {
      await advanceCaptureQueue("done", summary);
      return;
    }
    showStatus(`${summary} Prêt pour une nouvelle capture.`, "success");
    return;
  }
  const total = prepared.feeEstimate?.total;
  const videoNote = Array.isArray(prepared.ebayVideoIds) && prepared.ebayVideoIds.length
    ? " Vidéo eBay jointe."
    : (prepared.videoWarning ? ` ${prepared.videoWarning}` : "");
  showStatus(
    `Prêt à confirmer. Frais de mise en vente estimés : ${total?.value || "?"} ${total?.currency || ""}. ` +
      (workflowPublicationMode() === "immediate"
        ? `Publication avec une quantité de ${prepared.publicationQuantity}.`
        : "Publication à stock nul après confirmation.")
      + videoNote,
    prepared.videoWarning && !(prepared.ebayVideoIds || []).length ? "info" : "success",
  );
  await maybeAutoConfirmZeroFees();
}

async function maybeAutoConfirmZeroFees() {
  if (autoConfirmRunning) return;
  if (workflow?.publicationStatus !== "AWAITING_CONFIRMATION") return;
  if (!canAutoConfirmZeroFees(workflow.feeEstimate)) return;
  if (
    isListingRegeneration()
    && (
      workflow?.regenerationOptions?.humanReview !== false
      || workflow?.regenerationOptions?.reevaluateCategory === true
    )
  ) return;
  autoConfirmRunning = true;
  try {
    showStatus("Frais à 0 : confirmation automatique…");
    await confirmPublication();
  } finally {
    autoConfirmRunning = false;
  }
}

async function confirmPublication({ humanInitiated = false } = {}) {
  if (!workflow?.draftId) return;
  const confirmedDraftId = workflow.draftId;
  const confirmedMarketplaceId = workflow.marketplaceId;
  const requestedPublicationMode = workflowPublicationMode();
  const regenerating = isListingRegeneration();
  const regenerationCategoryId = regenerating
    ? String(currentCategoryJson()?.selected_category_id || "").trim()
    : "";
  const status = workflow.publicationStatus;
  const stuckPublish = isStuckPublishingError({ message: workflow.lastError });
  if (status === "AWAITING_CONFIRMATION") {
    if (!canConfirmPreparedFees(workflow.feeEstimate)) {
      await preparePublication(workflow.draftId);
      return;
    }
  } else if (
    status !== "PUBLISHING"
    && !(status === "VALIDATING" && stuckPublish)
    && !(status === "FAILED" && stuckPublish)
  ) {
    return;
  }
  confirmPublicationButton.disabled = true;
  try {
    await saveWorkflow({ ...workflow, publicationStatus: "PUBLISHING" });
    const published = await pollPublicationProgress(
      confirmedDraftId,
      assistantRequest("confirm-publication", {
        draftId: confirmedDraftId,
        publicationMode: requestedPublicationMode,
        confirmation: requestedPublicationMode === "immediate"
          ? `PUBLISH-LIVE-${confirmedDraftId}`
          : `PUBLISH-OUT-OF-STOCK-${confirmedDraftId}`,
        confirmEstimatedFees: true,
        ...(regenerating && humanInitiated
          ? { humanReviewConfirmation: `CONFIRM-HUMAN-REGENERATION-${confirmedDraftId}` }
          : {}),
      }),
    );
    const listingId = published.listingId;
    const effectivePublicationMode = published.publicationMode || requestedPublicationMode;
    const immediate = effectivePublicationMode === "immediate";
    if (regenerating) {
      const appliedCategoryId = String(published.categoryId || "").trim();
      if (!regenerationCategoryId || appliedCategoryId !== regenerationCategoryId) {
        throw new Error(
          `Catégorie eBay non appliquée : attendue ${regenerationCategoryId || "inconnue"}, `
          + `reçue ${appliedCategoryId || "absente"}.`,
        );
      }
    }
    const targetUrl = regenerating || immediate
      ? canonicalPublishedListingUrl(
        confirmedMarketplaceId,
        listingId,
        published.publicListingUrl,
      )
      : published.reviseItemUrl;
    const bulkPublishing = captureQueue.running;
    const openAfter = openAfterPublication.checked;
    const campaignFailed = Boolean(
      published.campaignWarning && /Campagne générale non activée/.test(published.campaignWarning)
    );
    const warnings = [published.campaignWarning, published.sheetWarning].filter(Boolean);
    if (openAfter && targetUrl) {
      if (regenerating || immediate) {
        await openPublishedEbayListing(
          confirmedMarketplaceId,
          listingId,
          targetUrl,
          { active: !bulkPublishing },
        );
      } else {
        await chrome.tabs.create({ url: targetUrl, active: !bulkPublishing });
      }
    }
    const categorySummary = regenerating ? ` Catégorie ${published.categoryId} vérifiée.` : "";
    const summary = (immediate
      ? `Annonce ${listingId} publiée avec le stock Suiveur (${published.availableQuantity}).`
      : `Annonce ${listingId} publiée à stock nul avec Validation req.`) +
      categorySummary +
      (warnings.length ? ` ${warnings.join(" ")}` : "");
    await resetCaptureInputs();
    if (captureQueue.running) {
      await advanceCaptureQueue("done", summary);
      return;
    }
    showStatus(
      `${summary} Prêt pour une nouvelle capture.`,
      campaignFailed ? "error" : warnings.length ? "info" : "success",
    );
  } catch (error) {
    if (await skipQueueItemForEbayPolicy(error)) return;
    showStatus(error instanceof Error ? error.message : String(error), "error");
  } finally {
    renderPublicationWorkflow();
  }
}

async function submitMissingAspects() {
  if (!workflow?.draftId || workflow.publicationStatus !== "AWAITING_ASPECTS") return;
  submitMissingAspectsButton.disabled = true;
  try {
    const aspects = collectMissingAspectValues();
    showStatus("Enregistrement des champs eBay…");
    await assistantRequest("correct-aspects", {
      draftId: workflow.draftId,
      aspects,
    });
    await saveWorkflow({
      ...workflow,
      missingAspects: null,
      publicationStatus: "VALIDATING",
      lastError: null,
    });
    await continueAfterInternalDraft(workflow.draftId);
  } catch (error) {
    showStatus(error instanceof Error ? error.message : String(error), "error");
  } finally {
    renderPublicationWorkflow();
  }
}

async function retryPublication({ humanInitiated = false } = {}) {
  if (!workflow?.draftId) return;
  if (["COMPLETED", "NEEDS_REVIEW"].includes(workflow.publicationStatus)) return;
  retryPublicationButton.disabled = true;
  if (retryPublicationStepButton) retryPublicationStepButton.disabled = true;
  try {
    if (workflow.publicationStatus === "AWAITING_ASPECTS") {
      await retryMissingAspects();
      return;
    }
    if (
      workflow.publicationStatus === "PUBLISHING"
      || isStuckPublishingError({ message: workflow.lastError })
    ) {
      showStatus("Reprise de la publication eBay…");
      await confirmPublication({ humanInitiated });
      return;
    }
    if (workflow.publicationStatus === "AWAITING_CONFIRMATION") {
      showStatus("Relance de l'estimation des frais eBay…");
      await preparePublication(workflow.draftId);
      return;
    }
    showStatus("Relance de la préparation eBay…");
    await continueAfterInternalDraft(workflow.draftId);
  } catch (error) {
    if (await skipQueueItemForEbayPolicy(error)) return;
    showStatus(error instanceof Error ? error.message : String(error), "error");
  } finally {
    renderPublicationWorkflow();
  }
}

async function refreshPersistedPublicationStatus() {
  if (!workflow?.draftId || !workflow.publicationStatus) return;
  const persisted = await assistantRequest("publication-status", { draftId: workflow.draftId }).catch(() => null);
  if (!persisted) return;
  if (
    persisted.status === workflow.publicationStatus &&
    persisted.lastError === workflow.lastError &&
    JSON.stringify(persisted.feeEstimate || null) === JSON.stringify(workflow.feeEstimate || null)
  ) {
    return;
  }
  await saveWorkflow({
    ...workflow,
    publicationStatus: persisted.status,
    feeEstimate: persisted.feeEstimate || workflow.feeEstimate,
    offerId: persisted.offerId || workflow.offerId,
    listingId: persisted.listingId || workflow.listingId,
    lastError: persisted.lastError,
  });
}

saveButton.addEventListener("click", () => {
  saveSettings(false)
    .then(() => Promise.all([refreshSellerMarketplaces(true), refreshShopOverview()]))
    .then(async () => {
      renderSession();
      await prefillProductTypeFromPage();
      showStatus("Shop connecté.", "success");
    })
    .catch((error) => showStatus(error.message, "error"));
});
disconnectButton.addEventListener("click", () => {
  disconnectShop().catch((error) => showStatus(error.message, "error"));
});
refreshShopOverviewButton.addEventListener("click", () => {
  refreshShopOverview().catch((error) => showStatus(error.message, "error"));
});
importManualListingsButton.addEventListener("click", () => {
  importManualListings().catch((error) => showStatus(error.message, "error"));
});
previewAssociationButton.addEventListener("click", () => {
  previewCurrentSourceAssociation().catch((error) => {
    associationProgress.textContent = "";
    showStatus(error.message, "error");
  });
});
confirmAssociationButton.addEventListener("click", () => {
  confirmCurrentSourceAssociation().catch((error) => showStatus(error.message, "error"));
});
existingListing.addEventListener("change", () => {
  associationPreview = null;
  associationPreviewOutput.hidden = true;
  confirmAssociationButton.hidden = true;
  associationProgress.textContent = "";
});
captureButton.addEventListener("click", captureCurrentPage);
if (startBulkCaptureButton) {
  startBulkCaptureButton.addEventListener("click", () => {
    startCaptureQueue().catch((error) => showStatus(error.message, "error"));
  });
}
if (pauseBulkCaptureButton) {
  pauseBulkCaptureButton.addEventListener("click", () => {
    pauseCaptureQueueManually().catch((error) => showStatus(error.message, "error"));
  });
}
if (pauseBulkRegenerateButton) {
  pauseBulkRegenerateButton.addEventListener("click", () => {
    pauseCaptureQueueManually().catch((error) => showStatus(error.message, "error"));
  });
}
if (resumeBulkRegenerateButton) {
  resumeBulkRegenerateButton.addEventListener("click", () => {
    resumeCaptureQueueFromUi().catch((error) => showStatus(error.message, "error"));
  });
}
if (resumeBulkCaptureButton) {
  resumeBulkCaptureButton.addEventListener("click", () => {
    resumeCaptureQueueFromUi().catch((error) => showStatus(error.message, "error"));
  });
}
if (skipBulkCaptureButton) {
  skipBulkCaptureButton.addEventListener("click", () => {
    skipCaptureQueueItem().catch((error) => showStatus(error.message, "error"));
  });
}
if (clearBulkCaptureButton) {
  clearBulkCaptureButton.addEventListener("click", () => {
    clearCaptureQueue().catch((error) => showStatus(error.message, "error"));
  });
}
if (regenerateListingButton) {
  regenerateListingButton.addEventListener("click", () => {
    regenerateCurrentListing().catch((error) => {
      if (regenerateListingProgress) regenerateListingProgress.textContent = "";
      showStatus(error.message, "error");
    });
  });
}
if (previewBulkRegenerateButton) {
  previewBulkRegenerateButton.addEventListener("click", () => {
    previewBulkRegeneration().catch((error) => showStatus(error.message, "error"));
  });
}
if (startBulkRegenerateButton) {
  startBulkRegenerateButton.addEventListener("click", () => {
    startBulkRegeneration().catch((error) => showStatus(error.message, "error"));
  });
}
if (startListingOptimizationButton) {
  startListingOptimizationButton.addEventListener("click", () => {
    startListingOptimization().catch((error) => showStatus(error.message, "error"));
  });
}
if (refreshListingOptimizationButton) {
  refreshListingOptimizationButton.addEventListener("click", () => {
    refreshListingOptimization().catch((error) => showStatus(error.message, "error"));
  });
}
if (pauseListingOptimizationButton) {
  pauseListingOptimizationButton.addEventListener("click", () => {
    pauseListingOptimization().catch((error) => showStatus(error.message, "error"));
  });
}
if (loadListingOptimizationReviewButton) {
  loadListingOptimizationReviewButton.addEventListener("click", () => {
    loadOptimizationProposals().catch((error) => showStatus(error.message, "error"));
  });
}
if (approveListingOptimizationButton) {
  approveListingOptimizationButton.addEventListener("click", () => {
    reviewOptimizationSelection("approve").catch((error) => showStatus(error.message, "error"));
  });
}
if (rejectListingOptimizationButton) {
  rejectListingOptimizationButton.addEventListener("click", () => {
    reviewOptimizationSelection("reject").catch((error) => showStatus(error.message, "error"));
  });
}
if (startDomDiagnosticButton) {
  startDomDiagnosticButton.addEventListener("click", () => {
    startDomDiagnostic().catch((error) => showStatus(error.message, "error"));
  });
}
if (downloadDomDiagnosticButton) {
  downloadDomDiagnosticButton.addEventListener("click", () => {
    downloadDomDiagnosticReport().catch((error) => showStatus(error.message, "error"));
  });
  chrome.storage.local.get(["chatgptDomDiagnosticReport", "chatgptDomTelemetry"]).then((stored) => {
    downloadDomDiagnosticButton.hidden = !(
      stored.chatgptDomDiagnosticReport?.events?.length
      || stored.chatgptDomTelemetry?.events?.length
    );
  });
}
if (bulkCaptureUrls) {
  bulkCaptureUrls.addEventListener("input", () => {
    if (clearBulkCaptureButton) {
      clearBulkCaptureButton.hidden = !(
        captureQueue.items.length
        || bulkCaptureUrls.value.trim()
      );
    }
  });
}
resetCaptureButton.addEventListener("click", () => {
  resetCaptureInputs()
    .then(() => showStatus("Formulaire réinitialisé. Les options de publication sont conservées."))
    .catch((error) => showStatus(error.message, "error"));
});
if (retryCaptureButton) {
  retryCaptureButton.addEventListener("click", () => {
    retryCaptureStep().catch((error) => showStatus(error.message, "error"));
  });
}
if (retryCaptureStepButton) {
  retryCaptureStepButton.addEventListener("click", () => {
    retryCaptureStep().catch((error) => showStatus(error.message, "error"));
  });
}
if (retryCategoryStepButton) {
  retryCategoryStepButton.addEventListener("click", () => {
    retryCategoryStep().catch((error) => showStatus(error.message, "error"));
  });
}
if (retryListingStepButton) {
  retryListingStepButton.addEventListener("click", () => {
    retryListingStep().catch((error) => showStatus(error.message, "error"));
  });
}
if (retryDraftStepButton) {
  retryDraftStepButton.addEventListener("click", () => {
    retryDraftStep().catch((error) => showStatus(error.message, "error"));
  });
}
if (retryPublicationStepButton) {
  retryPublicationStepButton.addEventListener("click", () => {
    retryPublication({ humanInitiated: true }).catch((error) => showStatus(error.message, "error"));
  });
}
if (retryMissingAspectsButton) {
  retryMissingAspectsButton.addEventListener("click", () => {
    retryMissingAspects().catch((error) => showStatus(error.message, "error"));
  });
}
openCategoryChatButton.addEventListener("click", openCategoryChat);
openListingChatButton.addEventListener("click", openListingChat);
createDraftButton.addEventListener("click", createInternalDraft);
resumePublicationButton.addEventListener("click", () => {
  resumePublicationIfNeeded().catch((error) => {
    showStatus(error instanceof Error ? error.message : String(error), "error");
  });
});
function persistJsonFieldsAndResume() {
  if (!workflow) return;
  saveWorkflow({
    ...workflow,
    categoryResponseText: categoryResponseInput.value,
    listingResponseText: listingResponseInput.value,
  }, { syncResponses: false })
    .then(() => scheduleResumeFromManualJson())
    .catch((error) => showStatus(error.message, "error"));
}
function markJsonFieldEdited(event) {
  if (event.isTrusted) {
    manuallyEditedJsonFields.add(event.currentTarget);
    pendingManualJsonKinds.add(
      event.currentTarget === categoryResponseInput ? "category" : "listing",
    );
  }
  persistJsonFieldsAndResume();
}
function finishJsonFieldEdit(event) {
  manuallyEditedJsonFields.delete(event.currentTarget);
  renderWorkflow();
}
categoryResponseInput.addEventListener("input", markJsonFieldEdited);
categoryResponseInput.addEventListener("paste", persistJsonFieldsAndResume);
listingResponseInput.addEventListener("input", markJsonFieldEdited);
listingResponseInput.addEventListener("paste", persistJsonFieldsAndResume);
categoryResponseInput.addEventListener("change", persistJsonFieldsAndResume);
listingResponseInput.addEventListener("change", persistJsonFieldsAndResume);
categoryResponseInput.addEventListener("blur", finishJsonFieldEdit);
listingResponseInput.addEventListener("blur", finishJsonFieldEdit);
confirmPublicationButton.addEventListener("click", () => {
  confirmPublication({ humanInitiated: true }).catch((error) => showStatus(error.message, "error"));
});
retryPublicationButton.addEventListener("click", () => {
  retryPublication({ humanInitiated: true }).catch((error) => showStatus(error.message, "error"));
});
submitMissingAspectsButton.addEventListener("click", submitMissingAspects);
for (const input of [shopId, shopToken]) {
  input.addEventListener("change", () => {
    if (!isShopConnected()) return;
    refreshSellerMarketplaces(true).catch((error) => showStatus(error.message, "error"));
    refreshShopOverview().catch((error) => showStatus(error.message, "error"));
  });
}
marketplaceId.addEventListener("change", () => {
  preferredMarketplaceId = marketplaceId.value;
  persistPublicationOption({ marketplaceId: marketplaceId.value })
    .then(() => refreshKnownShopSourceKeys({ force: true }))
    .catch((error) => showStatus(error.message, "error"));
});
aiAssistant.addEventListener("change", () => {
  persistPublicationOption({
    aiAssistant: aiAssistant.value === "chatgpt_pro" ? "chatgpt_pro" : "chatgpt_free",
  }).catch((error) => showStatus(error.message, "error"));
});
taxonomyQuery.addEventListener("change", () => {
  persistPublicationOption({ taxonomyQuery: taxonomyQuery.value.trim() })
    .catch((error) => showStatus(error.message, "error"));
});
publicationMode.addEventListener("change", () => {
  renderPublicationMode();
  persistPublicationOption({ publicationMode: publicationMode.value })
    .catch((error) => showStatus(error.message, "error"));
});
descriptionTemplate.addEventListener("change", () => {
  renderDescriptionTemplate();
  persistPublicationOption({ descriptionTemplate: normalizedDescriptionTemplate() })
    .catch((error) => showStatus(error.message, "error"));
});
openAfterPublication.addEventListener("change", () => {
  persistPublicationOption({ openAfterPublication: openAfterPublication.checked })
    .catch((error) => showStatus(error.message, "error"));
});
for (const input of [
  regenerateTitle,
  regenerateCategory,
  regenerateDescription,
  refreshRegenerationSupplier,
  reviewRegenerationBeforeApply,
]) {
  if (!input) continue;
  input.addEventListener("change", () => {
    persistRegenerationOptions().catch((error) => showStatus(error.message, "error"));
  });
}
Promise.all([
  loadSettings(),
  loadSourceProviders(),
  loadWorkflow(),
  loadCaptureQueue(),
  loadListingOptimizationState(),
])
  .then(async () => {
    renderSession();
    if (!isShopConnected()) return;
    if (captureQueue.running && !captureQueue.paused && !isUsableListingWorkflow() && !captureQueue.jobId) {
      await pauseCaptureQueue("Side panel rouvert. Réessayer pour continuer la fiche en cours.");
    }
    renderCaptureQueue();
    await Promise.allSettled([
      refreshSellerMarketplaces(),
      refreshShopOverview(),
      refreshKnownShopSourceKeys({ force: true }),
      refreshListingOptimization(),
    ]);
    await refreshPersistedPublicationStatus();
    await prefillProductTypeFromPage();
    await fillRegenerateListingUrlFromTab();
    await consumePendingListingRegeneration();
    await advanceAssistedWorkflow();
    await maybeAutoConfirmZeroFees();
    await syncCaptureQueueWithWorkflow();
    if (captureQueue.running && !captureQueue.paused && captureQueue.jobId && !isUsableListingWorkflow()) {
      await runCurrentCaptureQueueItem();
    }
  })
  .catch((error) => {
    captureButton.disabled = true;
    showStatus(error.message, "error");
  });
