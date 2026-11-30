const shopId = Number(document.body.dataset.shopId);
const shopName = document.body.dataset.shopName?.trim();
const shopLabel = `Shop #${shopId}${shopName ? ` · ${shopName}` : ""}`;
const rows = document.querySelector("#listingRows");
const historyRows = document.querySelector("#listingHistoryRows");
const activeListingsTable = document.querySelector("#activeListingsTable");
const historyListingsTable = document.querySelector("#historyListingsTable");
const listingTableCard = document.querySelector("#listingTableCard");
const listingTableLoading = document.querySelector("#listingTableLoading");
const conflictCountBadge = document.querySelector("#conflictCountBadge");
const unmonitoredCountBadge = document.querySelector("#unmonitoredCountBadge");
const empty = document.querySelector("#listingEmpty");
const count = document.querySelector("#listingCount");
const summary = document.querySelector("#paginationSummary");
const search = document.querySelector("#listingSearch");
const identifierSearch = document.querySelector("#listingIdentifierSearch");
const searchTags = document.querySelector("#listingSearchTags");
const supplier = document.querySelector("#supplierFilter");
const marketplace = document.querySelector("#marketplaceFilter");
const availability = document.querySelector("#availabilityFilter");
const stockStrategy = document.querySelector("#stockStrategyFilter");
const showAllListings = document.querySelector("#showAllListings");
const previous = document.querySelector("#previousPage");
const next = document.querySelector("#nextPage");
const pageSizeSelect = document.querySelector("#listingPageSize");
const pageNumberSelect = document.querySelector("#listingPageNumber");
const logout = document.querySelector("#logoutButton");
const refreshListings = document.querySelector("#refreshListings");
const syncAllListings = document.querySelector("#syncAllListings");
const syncSelectedListings = document.querySelector("#syncSelectedListings");
const forceSupplierScrape = document.querySelector("#forceSupplierScrape");
const refreshListingsStatus = document.querySelector("#refreshListingsStatus");
const selectAllListings = document.querySelector("#selectAllListings");
const bulkListingActions = document.querySelector("#bulkListingActions");
const selectedListingCount = document.querySelector("#selectedListingCount");
const clearBulkSelection = document.querySelector("#clearBulkSelection");
const bulkRemovalReason = document.querySelector("#bulkRemovalReason");
const openBulkRemoval = document.querySelector("#openBulkRemoval");
const openBulkMarkup = document.querySelector("#openBulkMarkup");
const applyBulkManagedPrice = document.querySelector("#applyBulkManagedPrice");
const bulkStockMode = document.querySelector("#bulkStockMode");
const applyBulkStockMode = document.querySelector("#applyBulkStockMode");
const bulkMarkupIdle = document.querySelector("#bulkMarkupIdle");
const bulkMarkupEditor = document.querySelector("#bulkMarkupEditor");
const bulkMarkupControl = document.querySelector("#bulkMarkupControl");
const bulkMarkupPreview = document.querySelector("#bulkMarkupPreview");
const applyBulkMarkup = document.querySelector("#applyBulkMarkup");
const cancelBulkMarkup = document.querySelector("#cancelBulkMarkup");
const markupUndoBar = document.querySelector("#markupUndoBar");
const markupUndoMessage = document.querySelector("#markupUndoMessage");
const markupUndoButton = document.querySelector("#markupUndoButton");
const bulkRemovalDialog = document.querySelector("#bulkRemovalDialog");
const bulkRemovalSummary = document.querySelector("#bulkRemovalSummary");
const bulkRemovalItemIds = document.querySelector("#bulkRemovalItemIds");
const bulkRemovalSelectionReviewed = document.querySelector("#bulkRemovalSelectionReviewed");
const bulkRemovalPermanentAccepted = document.querySelector("#bulkRemovalPermanentAccepted");
const bulkRemovalExpectedPhrase = document.querySelector("#bulkRemovalExpectedPhrase");
const bulkRemovalConfirmation = document.querySelector("#bulkRemovalConfirmation");
const bulkRemovalComment = document.querySelector("#bulkRemovalComment");
const bulkRemovalFeedback = document.querySelector("#bulkRemovalFeedback");
const confirmBulkRemoval = document.querySelector("#confirmBulkRemoval");
const tabs = [...document.querySelectorAll(".listing-tab")];
const sortableHeaders = [...document.querySelectorAll(".listings-table th[data-sort-key]")];
const detail = document.querySelector("#listingDetail");
const backdrop = document.querySelector("#listingDetailBackdrop");
const closeDetail = document.querySelector("#closeListingDetail");
const associationSection = document.querySelector("#associationSection");
const linkedSourceSection = document.querySelector("#linkedSourceSection");
const candidateSearch = document.querySelector("#candidateSearch");
const candidateSelect = document.querySelector("#candidateSelect");
const confirmAssociation = document.querySelector("#confirmAssociation");
const associationFeedback = document.querySelector("#associationFeedback");
const inferredProvider = document.querySelector("#inferredProvider");
const untrackedActions = document.querySelector("#untrackedActions");
const ignoreListingButton = document.querySelector("#ignoreListingButton");
const ignoredActions = document.querySelector("#ignoredActions");
const restoreListingButton = document.querySelector("#restoreListingButton");
const changeSourceButton = document.querySelector("#changeSourceButton");
const cancelSourceChange = document.querySelector("#cancelSourceChange");
const linkedSourceUrl = document.querySelector("#linkedSourceUrl");
const saveSourceUrl = document.querySelector("#saveSourceUrl");
const sourceUrlFeedback = document.querySelector("#sourceUrlFeedback");
const pauseListingButton = document.querySelector("#pauseListingButton");
const resumeListingButton = document.querySelector("#resumeListingButton");
const warrantyDuration = document.querySelector("#warrantyDuration");
const warrantyUnit = document.querySelector("#warrantyUnit");
const saveWarranty = document.querySelector("#saveWarranty");
const warrantyManagedNote = document.querySelector("#warrantyManagedNote");
const warrantyAppliedValue = document.querySelector("#warrantyAppliedValue");
const warrantyFeedback = document.querySelector("#warrantyFeedback");
const restockAlertEnabled = document.querySelector("#restockAlertEnabled");
const restockAlertHint = document.querySelector("#restockAlertHint");
const restockAlertFeedback = document.querySelector("#restockAlertFeedback");
const detailStockMode = document.querySelector("#detailStockMode");
const saveStockMode = document.querySelector("#saveStockMode");
const stockModeFeedback = document.querySelector("#stockModeFeedback");
let pageSize = 50;
let offset = 0;
let activeFilter = "all";
let debounceTimer;
let candidateDebounce;
let selectedListing = null;
let associationMode = "create";
const selectedItems = new Set();
let bulkRemovalSelection = [];
const listingsById = new Map();
let defaultMarkup = null;
let matchingItemIds = [];
let markupUndo = null;
let activeEditor = null;
let bulkMarkupState = { mode: "percent", value: "50" };
let listingSort = { by: null, direction: "asc" };
let identifierTags = [];
let listingsLoadSequence = 0;
let listingsLoading = false;
let paginationState = { total: 0, offset: 0, hasMore: false, rowCount: 0 };
let activeTitleEditor = null;

const INLINE_TITLE_MIN_LENGTH = 60;
const INLINE_TITLE_MAX_LENGTH = 80;
const INLINE_TITLE_FORBIDDEN = /[!@*<>]/;
const INLINE_TITLE_EMOJI = /[\u2600-\u27BF]|[\u{1F000}-\u{1FAFF}]/u;

const listingHashFilters = {
  all: "all",
  active: "all",
  issues: "issues",
  unmonitored: "untracked",
  untracked: "untracked",
  "manual-ended": "manual-ended",
  restricted: "restricted",
};

const marketplaceFlags = {
  EBAY_FR: { label: "eBay FR", svg: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 3 2"><rect width="1" height="2" fill="#0055A4"/><rect x="1" width="1" height="2" fill="#fff"/><rect x="2" width="1" height="2" fill="#EF4135"/></svg>' },
  EBAY_DE: { label: "eBay DE", svg: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 5 3"><rect width="5" height="1" fill="#000"/><rect y="1" width="5" height="1" fill="#DD0000"/><rect y="2" width="5" height="1" fill="#FFCE00"/></svg>' },
  EBAY_GB: { label: "eBay UK", svg: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 60 30"><clipPath id="a"><path d="M0 0h60v30H0z"/></clipPath><g clip-path="url(#a)"><path fill="#012169" d="M0 0h60v30H0z"/><path d="M0 0l60 30M60 0L0 30" stroke="#fff" stroke-width="6"/><path d="M0 0l60 30M60 0L0 30" stroke="#C8102E" stroke-width="4"/><path d="M30 0v30M0 15h60" stroke="#fff" stroke-width="10"/><path d="M30 0v30M0 15h60" stroke="#C8102E" stroke-width="6"/></g></svg>' },
  EBAY_US: { label: "eBay US", svg: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 19 10"><rect width="19" height="10" fill="#BF0A30"/><rect y="1" width="19" height="1" fill="#fff"/><rect y="3" width="19" height="1" fill="#fff"/><rect y="5" width="19" height="1" fill="#fff"/><rect y="7" width="19" height="1" fill="#fff"/><rect y="9" width="19" height="1" fill="#fff"/><rect width="8" height="5.4" fill="#002868"/></svg>' },
  EBAY_AU: { label: "eBay AU", svg: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 60 30"><rect width="60" height="30" fill="#012169"/><g transform="scale(.5)"><path fill="#012169" d="M0 0h60v30H0z"/><path d="M0 0l60 30M60 0L0 30" stroke="#fff" stroke-width="6"/><path d="M0 0l60 30M60 0L0 30" stroke="#C8102E" stroke-width="4"/><path d="M30 0v30M0 15h60" stroke="#fff" stroke-width="10"/><path d="M30 0v30M0 15h60" stroke="#C8102E" stroke-width="6"/></g></svg>' },
};

function text(value) {
  return value === null || value === undefined || value === "" ? "—" : String(value);
}

function listingTitle(listing) {
  return listing.title || listing.source?.title || "";
}

function normalizeInlineTitle(value) {
  return String(value || "").normalize("NFC").replace(/\s+/g, " ").trim();
}

function inlineTitleError(value) {
  const title = normalizeInlineTitle(value);
  if (title.length < INLINE_TITLE_MIN_LENGTH) return `Minimum ${INLINE_TITLE_MIN_LENGTH} caractères.`;
  if (title.length > INLINE_TITLE_MAX_LENGTH) return `Maximum ${INLINE_TITLE_MAX_LENGTH} caractères.`;
  if (INLINE_TITLE_FORBIDDEN.test(title)) return "Caractères non autorisés : ! @ * < >";
  if (INLINE_TITLE_EMOJI.test(title)) return "Les emojis ne sont pas autorisés dans un titre eBay.";
  return "";
}

function renderInlineTitleControl(host, listing, row) {
  host.querySelector(".listing-title-control, .listing-title-editor")?.remove();
  const control = document.createElement("button");
  control.type = "button";
  control.className = "listing-title-control";
  control.textContent = text(listingTitle(listing));
  control.title = listing.updatesBlocked || listing.remoteState !== "active"
    ? "Ce titre ne peut pas être modifié tant que l’annonce est bloquée ou inactive."
    : "Cliquer pour modifier le titre eBay";
  control.disabled = listing.updatesBlocked || listing.remoteState !== "active";
  control.addEventListener("click", (event) => {
    event.stopPropagation();
    if (!control.disabled) startInlineTitleEdit(host, listing, row, control);
  });
  host.prepend(control);
}

function startInlineTitleEdit(host, listing, row, control) {
  if (activeTitleEditor?.cancel) activeTitleEditor.cancel();
  const editor = document.createElement("div");
  editor.className = "listing-title-editor";
  const input = document.createElement("input");
  input.type = "text";
  input.maxLength = INLINE_TITLE_MAX_LENGTH;
  input.value = listingTitle(listing);
  input.setAttribute("aria-label", `Titre eBay de l’Item ${listing.ebayId}`);
  const status = document.createElement("small");
  status.className = "listing-title-status";
  const updateStatus = () => {
    const error = inlineTitleError(input.value);
    input.classList.toggle("invalid", Boolean(error));
    status.classList.toggle("error", Boolean(error));
    status.textContent = error || `${normalizeInlineTitle(input.value).length}/${INLINE_TITLE_MAX_LENGTH} · Entrée pour valider · Échap pour annuler`;
    return error;
  };
  editor.append(input, status);
  control.replaceWith(editor);

  let cancelled = false;
  let saving = false;
  const cancel = () => {
    if (saving) return;
    cancelled = true;
    if (activeTitleEditor?.editor === editor) activeTitleEditor = null;
    renderInlineTitleControl(host, listing, row);
  };
  const save = async () => {
    if (cancelled || saving || !editor.isConnected) return;
    const error = updateStatus();
    if (error) {
      requestAnimationFrame(() => input.focus());
      return;
    }
    const title = normalizeInlineTitle(input.value);
    if (title === listingTitle(listing)) {
      cancel();
      return;
    }
    saving = true;
    input.disabled = true;
    status.classList.remove("error");
    status.textContent = "Synchronisation avec eBay…";
    try {
      const response = await fetch("/api/shops/listings/title", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ shopId, ebayId: listing.ebayId, title }),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || "Impossible de modifier le titre eBay.");
      listing.title = result.title;
      listingsById.set(listing.ebayId, listing);
      activeTitleEditor = null;
      renderInlineTitleControl(host, listing, row);
      const saved = host.querySelector(".listing-title-control");
      saved?.classList.add("saved");
      setTimeout(() => saved?.classList.remove("saved"), 1400);
    } catch (error) {
      saving = false;
      input.disabled = false;
      input.classList.add("invalid");
      status.classList.add("error");
      status.textContent = error instanceof Error ? error.message : "Impossible de modifier le titre eBay.";
      requestAnimationFrame(() => input.focus());
    }
  };
  activeTitleEditor = { editor, row, cancel, save };
  input.addEventListener("input", updateStatus);
  input.addEventListener("blur", save);
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      input.blur();
    } else if (event.key === "Escape") {
      event.preventDefault();
      cancel();
    }
  });
  updateStatus();
  input.focus();
  input.select();
}

function listingSku(listing) {
  return listing.sku || listing.source?.reference || "";
}

function listingImage(listing) {
  return listing.imageUrl || listing.source?.imageUrl || "";
}

function statusFor(listing) {
  if (listing.monitoringState === "paused") return ["Paused", "ignored"];
  if (listing.updatesBlocked) return [listing.remoteState === "ended" ? "Ended" : "Updates blocked", "issue"];
  if (listing.conflict || listing.linkStatus === "conflict") return ["Issue", "issue"];
  if (listing.linkStatus === "untracked") return ["Unmonitored", "untracked"];
  if (listing.linkStatus === "ignored") return ["Ignored", "ignored"];
  if (listing.remoteState === "ended") return ["Ended", "issue"];
  return ["Monitored", ""];
}

function ebayUrl(listing) {
  return ebayItemUrl(listing.marketplaceId, listing.ebayId);
}

function marketplaceLabel(marketplaceId) {
  return marketplaceFlags[marketplaceId]?.label || text(marketplaceId).replace("EBAY_", "eBay ");
}

function fillMarketplace(target, marketplaceId) {
  target.replaceChildren();
  const known = marketplaceFlags[marketplaceId];
  const label = marketplaceLabel(marketplaceId);
  if (!known && (label === "—" || !marketplaceId)) {
    target.textContent = "—";
    return;
  }
  const badge = document.createElement("span");
  badge.className = "marketplace-badge";
  if (known) {
    const flag = document.createElement("img");
    flag.className = "marketplace-flag";
    flag.alt = "";
    flag.width = 20;
    flag.height = 14;
    flag.src = `data:image/svg+xml;utf8,${encodeURIComponent(known.svg)}`;
    badge.append(flag);
  }
  const name = document.createElement("span");
  name.textContent = label;
  badge.append(name);
  target.append(badge);
}

function waitingValidation(listing) {
  return listing.waitingValidation === true || listing.stockMode === "Validation req.";
}

function stockDisplay(listing) {
  return waitingValidation(listing) ? "Wait" : text(listing.availableQuantity);
}

function applyStockDisplay(target, listing) {
  const waiting = waitingValidation(listing);
  target.textContent = stockDisplay(listing);
  target.classList.toggle("waiting-stock", waiting);
  target.classList.toggle("predicted-stock", listing.autoStockPredicted === true);
  if (!waiting) {
    const badge = document.createElement("small");
    badge.className = "stock-mode-label";
    badge.textContent = listing.autoStockPredicted === true
      ? "Auto · anticipé"
      : text(listing.stockMode || "Suiveur");
    target.append(document.createElement("br"), badge);
  }
  if (listing.autoStockPredicted === true) {
    target.title = "Fournisseur indisponible : le stock eBay est anticipé par la stratégie Auto.";
  } else {
    target.title = waiting
      ? "Publication awaiting review: eBay stock stays at 0 until a stock strategy is selected."
      : "";
  }
}

function usesLastKnownSupplierCost(listing) {
  return listing.supplierAvailable === false;
}

function money(value) {
  return value && value.value !== null && value.value !== undefined
    ? `${value.value} ${text(value.currency)}`
    : "—";
}

function listingFilters() {
  const payload = {
    shopId,
    search: search.value.trim(),
    marketplaceId: marketplace.value,
    availability: availability.value || "all",
    stockMode: stockStrategy.value,
    supplierHost: supplier.value,
  };
  if (identifierTags.length) {
    payload.itemIds = [...new Set(identifierTags.flatMap((tag) => tag.itemIds || []))];
  }
  if (activeFilter === "issues") payload.issuesOnly = true;
  else if (activeFilter === "untracked") payload.linkStatus = "untracked";
  if (activeFilter === "manual-ended") payload.historyState = "manual_ended";
  else if (activeFilter === "restricted") payload.historyState = "restricted";
  else payload.remoteState = "active";
  return payload;
}

function splitListingIdentifiers(value) {
  return String(value || "")
    .split(/[\s,;|]+/)
    .map((part) => part.trim())
    .filter(Boolean);
}

function renderIdentifierTags() {
  searchTags.replaceChildren();
  for (const tag of identifierTags) {
    const chip = document.createElement("span");
    chip.className = `listing-search-tag is-${tag.status}`;
    chip.title = tag.status === "found"
      ? `${tag.itemIds.length} annonce(s) trouvée(s) dans le shop #${shopId}`
      : tag.status === "missing"
        ? `Identifiant absent du shop #${shopId}`
        : tag.status === "error"
          ? "Vérification impossible ; retirez puis ajoutez de nouveau ce tag"
          : `Vérification dans le shop #${shopId}…`;
    const label = document.createElement("span");
    label.textContent = tag.value;
    const remove = document.createElement("button");
    remove.type = "button";
    remove.setAttribute("aria-label", `Retirer ${tag.value}`);
    remove.textContent = "×";
    remove.addEventListener("click", () => removeIdentifierTag(tag.key));
    chip.append(label, remove);
    searchTags.append(chip);
  }
  identifierSearch.classList.toggle("has-tags", identifierTags.length > 0);
  search.placeholder = identifierTags.length ? "Add another ID…" : "Search or paste IDs…";
}

function removeIdentifierTag(key) {
  identifierTags = identifierTags.filter((tag) => tag.key !== key);
  renderIdentifierTags();
  offset = 0;
  resetListingSelection();
  loadListings();
}

function clearIdentifierTags() {
  identifierTags = [];
  renderIdentifierTags();
}

async function addIdentifierTags(rawValues) {
  const existing = new Set(identifierTags.map((tag) => tag.key));
  const values = [];
  for (const raw of rawValues) {
    const value = String(raw || "").trim();
    const key = value.toLocaleLowerCase();
    if (!value || existing.has(key)) continue;
    existing.add(key);
    values.push(value);
    identifierTags.push({ key, value, status: "checking", itemIds: [] });
  }
  if (!values.length) return;
  search.value = "";
  renderIdentifierTags();
  const response = await fetch("/api/shops/listings/resolve-identifiers", {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ shopId, identifiers: values }),
  });
  if (response.status === 401) { window.location.replace("/login"); return; }
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    for (const value of values) {
      const tag = identifierTags.find((candidate) => candidate.key === value.toLocaleLowerCase());
      if (tag) tag.status = "error";
    }
  } else {
    const matches = new Map((result.matches || []).map((match) => [
      String(match.identifier || "").toLocaleLowerCase(),
      match,
    ]));
    for (const value of values) {
      const key = value.toLocaleLowerCase();
      const tag = identifierTags.find((candidate) => candidate.key === key);
      const match = matches.get(key);
      if (!tag) continue;
      tag.itemIds = match?.itemIds || [];
      tag.status = match?.exists ? "found" : "missing";
    }
  }
  renderIdentifierTags();
  clearListingDeepLink();
  offset = 0;
  resetListingSelection();
  await loadListings();
}

function shouldConvertPastedIdentifiers(_raw, values) {
  if (!values.length || !values.every((value) => /\d/.test(value))) return false;
  return true;
}

function updateSortHeaders() {
  for (const header of sortableHeaders) {
    const active = header.dataset.sortKey === listingSort.by;
    header.setAttribute("aria-sort", active ? (listingSort.direction === "asc" ? "ascending" : "descending") : "none");
    const indicator = header.querySelector(".listing-sort span");
    if (indicator) indicator.textContent = active ? (listingSort.direction === "asc" ? "↑" : "↓") : "";
    const button = header.querySelector(".listing-sort");
    if (button) {
      const label = button.textContent.replace(/[\u2191\u2193]/g, "").trim();
      button.setAttribute("aria-label", `${label}: sort ${active && listingSort.direction === "asc" ? "descending" : "ascending"}`);
    }
  }
}

function parseDecimal(value) {
  const normalized = String(value || "").trim().replace(",", ".").replace("%", "").replace("+", "");
  const amount = Number(normalized);
  return Number.isFinite(amount) ? amount : NaN;
}

function formatMoneyAmount(value, currency) {
  if (value === null || value === undefined || value === "") return "—";
  return `${value} ${text(currency)}`;
}

function appendEurEquivalent(container, equivalent) {
  if (!equivalent?.value || equivalent.currency !== "EUR") return;
  const conversion = document.createElement("small");
  conversion.className = "currency-conversion";
  conversion.textContent = `≈ ${equivalent.value} EUR`;
  conversion.title = equivalent.rateDate
    ? `ECB reference rate · ${equivalent.rateDate}`
    : "ECB reference rate";
  container.append(conversion);
}

function fillMoneyDisplay(container, value, currency, equivalent) {
  container.replaceChildren();
  const primary = document.createElement("span");
  primary.className = "money-primary";
  primary.textContent = formatMoneyAmount(value, currency);
  container.append(primary);
  appendEurEquivalent(container, equivalent);
}

function appendPriceComparison(container, listing, ebayPrice) {
  const supplierValue = parseDecimal(listing.sourceCost?.value);
  const ebayValue = parseDecimal(ebayPrice);
  if (!Number.isFinite(supplierValue) || supplierValue <= 0 || !Number.isFinite(ebayValue)) return;
  const detail = document.createElement("small");
  detail.className = "price-comparison";
  const difference = Math.abs(ebayValue - supplierValue).toLocaleString(
    "fr-FR", { minimumFractionDigits: 2, maximumFractionDigits: 2 },
  );
  const multiplier = (ebayValue / supplierValue).toLocaleString(
    "fr-FR", { minimumFractionDigits: 2, maximumFractionDigits: 2 },
  );
  detail.textContent = `Δ ${difference} · ×${multiplier}`;
  detail.title = listing.supplierAvailable === false
    ? "Calculé avec le dernier prix fournisseur connu"
    : "Écart entre le prix eBay et le prix fournisseur";
  container.append(detail);
}

function scaledEurEquivalent(value, originalValue, equivalent) {
  const amount = parseDecimal(value);
  const original = parseDecimal(originalValue);
  const converted = parseDecimal(equivalent?.value);
  if (!Number.isFinite(amount) || !Number.isFinite(original) || original === 0 || !Number.isFinite(converted)) return null;
  return { ...equivalent, value: (amount * converted / original).toFixed(2) };
}

function previewSalePrice(cost, mode, amount) {
  const source = parseDecimal(cost);
  if (!Number.isFinite(source) || source <= 0 || !Number.isFinite(amount)) return null;
  if (mode === "amount") return (source + amount).toFixed(2);
  if (mode === "fixed") return amount.toFixed(2);
  return (source * (1 + amount / 100)).toFixed(2);
}

function closeActiveEditor() {
  if (!activeEditor) return;
  const restore = activeEditor.restore;
  activeEditor = null;
  if (restore) restore();
}

function createMarkupEditor(initialMode, initialValue, { mixed = false, onPreview, hideSave = false, managed = false, managedPrice = null } = {}) {
  const state = {
    mode: managed ? "managed" : (initialMode === "amount" ? "amount" : "percent"),
    value: mixed ? "" : String(initialValue ?? ""),
  };
  const root = document.createElement("div");
  root.className = "markup-editor";
  const segmented = document.createElement("div");
  segmented.className = "markup-segmented";
  segmented.setAttribute("role", "group");
  segmented.setAttribute("aria-label", "Markup unit");
  const input = document.createElement("input");
  input.type = "text";
  input.inputMode = "decimal";
  input.setAttribute("aria-label", "Markup value");
  if (mixed) input.placeholder = "Mixed";
  else input.value = state.value;
  const save = document.createElement("button");
  save.type = "button";
  save.className = "markup-save";
  save.textContent = "✓";
  save.setAttribute("aria-label", "Apply markup");

  function sync() {
    const isManaged = state.mode === "managed";
    input.disabled = isManaged;
    input.min = state.mode === "percent" ? "0.1" : "0.01";
    if (isManaged) {
      input.value = managedPrice == null ? "" : String(managedPrice);
      input.placeholder = "Min. price";
    } else if (!mixed) {
      input.placeholder = "";
    }
    for (const button of segmented.querySelectorAll("button")) {
      button.setAttribute("aria-pressed", String(button.dataset.mode === state.mode));
    }
    if (onPreview) {
      onPreview(state.mode, isManaged ? parseDecimal(managedPrice) : parseDecimal(input.value));
    }
  }

  for (const [mode, label] of [["amount", "€"], ["percent", "%"], ["managed", "Min."]]) {
    const button = document.createElement("button");
    button.type = "button";
    button.dataset.mode = mode;
    button.textContent = label;
    button.title = mode === "managed"
      ? "Apply the shop minimum net-margin price"
      : "";
    button.addEventListener("click", (event) => {
      event.preventDefault();
      event.stopPropagation();
      state.mode = mode;
      sync();
      input.focus();
    });
    segmented.append(button);
  }
  input.addEventListener("click", (event) => event.stopPropagation());
  input.addEventListener("input", () => {
    state.value = input.value;
    if (onPreview) onPreview(state.mode, parseDecimal(input.value));
  });
  if (hideSave) root.append(segmented, input);
  else root.append(segmented, input, save);
  sync();
  return {
    root,
    input,
    save,
    getState() {
      if (state.mode === "managed") return { managed: true };
      return { mode: state.mode, value: input.value };
    },
  };
}

function fillMarkupCell(cell, listing) {
  cell.replaceChildren();
  cell.className = "markup markup-cell";
  const markup = listing.markup;
  if (!markup?.editable) {
    if (markup?.managed) {
      const managed = document.createElement("span");
      managed.className = "markup-rest is-managed read-only";
      managed.textContent = "Managed";
      managed.title = "Managed-price rule active; no current or historical supplier cost is available.";
      cell.append(managed);
    } else {
      cell.textContent = "—";
    }
    return;
  }
  const rest = document.createElement("button");
  rest.type = "button";
  rest.className = "markup-rest";
  rest.title = markup.managed
    ? "Managed minimum net-margin price. Click to keep the rule or switch to % / €."
    : "+50% means cost 100 → price 150";
  rest.textContent = markup.managed
    ? "Managed"
    : (markup.isDefault ? `Default ${markup.display}` : markup.display);
  if (markup.isDefault) rest.classList.add("is-default");
  if (markup.managed) rest.classList.add("is-managed");
  rest.addEventListener("click", (event) => {
    event.preventDefault();
    event.stopPropagation();
    openInlineMarkupEditor(cell, listing);
  });
  cell.append(rest);
}

function fillAdsCell(cell, listing) {
  cell.replaceChildren();
  cell.className = "ads-cell";
  const advertising = listing.advertising || {};
  if (!advertising.rate) {
    cell.textContent = "—";
    return;
  }
  const rest = document.createElement(advertising.editable ? "button" : "span");
  if (advertising.editable) rest.type = "button";
  rest.className = `ads-rest${advertising.managed ? "" : " is-custom"}`;
  const mode = document.createElement("strong");
  mode.textContent = advertising.mode === "automatic" ? "Auto" : (advertising.managed ? "Managed" : "Custom");
  const rate = document.createElement("span");
  rate.textContent = `${advertising.rate} %`;
  rest.append(mode, rate);
  rest.title = advertising.mode === "automatic"
    ? "Taux ajusté automatiquement dans les limites de la marketplace."
    : advertising.managed
    ? "Taux publicitaire hérité des paramètres du shop."
    : "Taux publicitaire propre à cette annonce.";
  if (advertising.editable) {
    rest.addEventListener("click", (event) => {
      event.preventDefault();
      event.stopPropagation();
      openInlineAdsEditor(cell, listing);
    });
  }
  cell.append(rest);
}

function openInlineAdsEditor(cell, listing) {
  closeActiveEditor();
  const advertising = listing.advertising || {};
  const editor = document.createElement("div");
  editor.className = "ads-editor";
  const mode = document.createElement("select");
  mode.setAttribute("aria-label", "Advertising mode");
  mode.append(new Option("Managed", "managed"), new Option("Custom", "custom"));
  mode.value = advertising.managed ? "managed" : "custom";
  const input = document.createElement("input");
  input.type = "number";
  input.min = "2";
  input.max = String(advertising.maximumRate || "4");
  input.step = "0.1";
  input.inputMode = "decimal";
  input.setAttribute("aria-label", "Advertising rate percentage");
  input.value = advertising.managed
    ? String(advertising.defaultRate || advertising.rate || "2")
    : String(advertising.rate || advertising.defaultRate || "2");
  const actions = document.createElement("div");
  actions.className = "ads-editor-actions";
  const save = document.createElement("button");
  save.type = "button";
  save.className = "ads-save";
  save.textContent = "✓";
  save.setAttribute("aria-label", "Apply advertising rate");
  const cancel = document.createElement("button");
  cancel.type = "button";
  cancel.textContent = "×";
  cancel.setAttribute("aria-label", "Cancel advertising change");
  actions.append(save, cancel);
  editor.append(mode, input, actions);

  function syncMode() {
    input.disabled = mode.value === "managed";
    if (input.disabled) input.value = String(advertising.defaultRate || advertising.rate || "2");
  }
  function restore() { fillAdsCell(cell, listing); }
  activeEditor = { restore };
  syncMode();
  mode.addEventListener("click", (event) => event.stopPropagation());
  mode.addEventListener("change", syncMode);
  input.addEventListener("click", (event) => event.stopPropagation());
  cancel.addEventListener("click", (event) => {
    event.stopPropagation();
    closeActiveEditor();
  });
  async function apply() {
    const managed = mode.value === "managed";
    const rate = parseDecimal(input.value);
    const maximumRate = parseDecimal(advertising.maximumRate || "4");
    if (!managed && (!Number.isFinite(rate) || rate < 2 || rate > maximumRate)) {
      input.setCustomValidity(`Enter a rate between 2 and ${maximumRate}%.`);
      input.reportValidity();
      return;
    }
    input.setCustomValidity("");
    save.disabled = true;
    await submitAds(listing.ebayId, { managed, advertisingRate: managed ? null : rate });
  }
  save.addEventListener("click", (event) => {
    event.stopPropagation();
    apply();
  });
  input.addEventListener("keydown", (event) => {
    event.stopPropagation();
    if (event.key === "Enter") { event.preventDefault(); apply(); }
    if (event.key === "Escape") { event.preventDefault(); closeActiveEditor(); }
  });
  cell.replaceChildren(editor);
  (input.disabled ? mode : input).focus();
  if (!input.disabled) input.select();
}

async function submitAds(ebayId, payload) {
  const response = await fetch("/api/shops/listings/ads", {
    method: "PUT",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ shopId, ebayId, ...payload }),
  });
  if (response.status === 401) { window.location.replace("/login"); return; }
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    count.textContent = result.error || "Unable to update advertising rate.";
    closeActiveEditor();
    return;
  }
  closeActiveEditor();
  await loadListings();
}

function fillPriceCell(cell, listing) {
  cell.replaceChildren();
  cell.className = "price price-cell";
  const price = listing.targetPrice ?? listing.currentPrice;
  const currency = listing.currency || listing.sourceCost?.currency || "";
  if (!listing.markup?.editable) {
    fillMoneyDisplay(cell, price, currency, listing.priceEurEquivalent);
    appendPriceComparison(cell, listing, price);
    return;
  }
  const rest = document.createElement("button");
  rest.type = "button";
  rest.className = "price-rest";
  fillMoneyDisplay(rest, price, currency, listing.priceEurEquivalent);
  appendPriceComparison(rest, listing, price);
  rest.addEventListener("click", (event) => {
    event.preventDefault();
    event.stopPropagation();
    openInlinePriceEditor(cell, listing);
  });
  cell.append(rest);
}

function openInlineMarkupEditor(cell, listing) {
  closeActiveEditor();
  const markup = listing.markup;
  const editor = createMarkupEditor(markup.editorMode || markup.mode, markup.editorValue || markup.value, {
    managed: markup.managed === true,
    managedPrice: markup.managedPrice,
    onPreview(mode, amount) {
      const preview = mode === "managed"
        ? listing.markup?.managedPrice
        : previewSalePrice(listing.sourceCost?.value, mode, amount);
      const priceCell = cell.parentElement?.querySelector(".price");
      if (priceCell && preview) {
        priceCell.dataset.preview = preview;
        const rest = priceCell.querySelector(".price-rest");
        if (rest) {
          fillMoneyDisplay(
            rest,
            preview,
            listing.currency || listing.sourceCost?.currency,
            scaledEurEquivalent(
              preview,
              listing.targetPrice ?? listing.currentPrice,
              listing.priceEurEquivalent
            )
          );
          appendPriceComparison(rest, listing, preview);
        }
      }
    },
  });
  function restore() {
    fillMarkupCell(cell, listing);
    fillPriceCell(cell.parentElement?.querySelector(".price"), listing);
  }
  activeEditor = { restore };
  editor.save.addEventListener("click", (event) => {
    event.stopPropagation();
    submitMarkup([listing.ebayId], editor.getState());
  });
  editor.input.addEventListener("keydown", (event) => {
    event.stopPropagation();
    if (event.key === "Enter") {
      event.preventDefault();
      submitMarkup([listing.ebayId], editor.getState());
    }
    if (event.key === "Escape") {
      event.preventDefault();
      closeActiveEditor();
    }
  });
  cell.replaceChildren(editor.root);
  editor.input.focus();
  editor.input.select();
}

function openInlinePriceEditor(cell, listing) {
  closeActiveEditor();
  const editor = document.createElement("div");
  editor.className = "price-editor";
  const input = document.createElement("input");
  input.type = "text";
  input.inputMode = "decimal";
  input.value = String(listing.targetPrice ?? listing.currentPrice ?? "");
  input.setAttribute("aria-label", "eBay price");
  const save = document.createElement("button");
  save.type = "button";
  save.className = "markup-save";
  save.textContent = "✓";
  editor.append(input, save);
  function restore() {
    fillPriceCell(cell, listing);
  }
  activeEditor = { restore };
  async function apply() {
    const amount = parseDecimal(input.value);
    if (!Number.isFinite(amount)) return;
    await submitMarkup([listing.ebayId], { price: amount });
  }
  save.addEventListener("click", (event) => {
    event.stopPropagation();
    apply();
  });
  input.addEventListener("click", (event) => event.stopPropagation());
  input.addEventListener("keydown", (event) => {
    event.stopPropagation();
    if (event.key === "Enter") {
      event.preventDefault();
      apply();
    }
    if (event.key === "Escape") {
      event.preventDefault();
      closeActiveEditor();
    }
  });
  input.addEventListener("input", () => {
    const markupCell = cell.parentElement?.querySelector(".markup");
    const cost = parseDecimal(listing.sourceCost?.value);
    const price = parseDecimal(input.value);
    if (!markupCell || !Number.isFinite(cost) || cost <= 0 || !Number.isFinite(price) || price <= cost) return;
    const percent = ((price / cost) - 1) * 100;
    const rest = markupCell.querySelector(".markup-rest");
    if (rest) rest.textContent = `+${percent.toFixed(1)} %`;
  });
  cell.replaceChildren(editor);
  input.focus();
  input.select();
}

async function submitMarkup(itemIds, payload) {
  const body = { shopId, itemIds };
  if (payload.restore) body.restore = payload.restore;
  else if (payload.managed) body.managed = true;
  else if (payload.price !== undefined) body.price = String(payload.price);
  else {
    const parsed = parseDecimal(payload.value);
    if (!Number.isFinite(parsed)) {
      if (!bulkMarkupEditor.hidden) bulkMarkupPreview.textContent = "Enter a markup value.";
      return;
    }
    body.mode = payload.mode;
    body.value = String(parsed);
  }
  const response = await fetch("/api/shops/listings/markup", {
    method: "PUT",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (response.status === 401) { window.location.replace("/login"); return; }
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    count.textContent = result.error || "Unable to update markup.";
    return;
  }
  closeActiveEditor();
  hideBulkMarkupEditor();
  if (!payload.restore) showMarkupUndo(result);
  else {
    markupUndo = null;
    markupUndoBar.hidden = true;
  }
  await loadListings();
}

function showMarkupUndo(result) {
  if (!result?.previous?.length) {
    markupUndoBar.hidden = true;
    markupUndo = null;
    return;
  }
  markupUndo = result;
  markupUndoMessage.textContent = `Markup updated for ${result.updatedCount} listing${result.updatedCount === 1 ? "" : "s"}.`;
  markupUndoBar.hidden = false;
}

async function undoMarkup() {
  if (!markupUndo?.previous?.length) return;
  await submitMarkup(
    markupUndo.previous.map((item) => item.ebayId),
    { restore: markupUndo.previous }
  );
  markupUndoBar.hidden = true;
  markupUndo = null;
}

function editableSelectedIds() {
  return [...selectedItems].filter((itemId) => listingsById.get(itemId)?.markup?.editable);
}

function mixedMarkupSelection() {
  const selected = [...selectedItems].map((itemId) => listingsById.get(itemId)?.markup).filter(Boolean);
  const unknown = [...selectedItems].some((itemId) => !listingsById.has(itemId));
  if (!selected.length) return { mode: "percent", value: defaultMarkup?.value || "50", mixed: unknown, managed: false };
  const first = selected[0];
  const allManaged = selected.every((item) => item.managed);
  const mixed = unknown || selected.some((item) => item.managed !== first.managed || item.mode !== first.mode || item.value !== first.value);
  return {
    mode: mixed ? "percent" : (first.editorMode || first.mode),
    value: mixed ? "" : (first.editorValue || first.value),
    mixed,
    managed: !mixed && allManaged,
    managedPrice: first.managedPrice,
  };
}

function updateBulkMarkupPreview(mode, amount) {
  const firstId = editableSelectedIds()[0];
  const listing = listingsById.get(firstId);
  if (!listing?.sourceCost?.value) {
    bulkMarkupPreview.textContent = "";
    return;
  }
  if (mode === "managed") {
    const managed = listing.markup?.managedPrice;
    bulkMarkupPreview.textContent = managed
      ? `${listing.sourceCost.value} ${listing.sourceCost.currency} → ${managed} ${listing.sourceCost.currency}`
      : "Configure fees and minimum margin in Settings.";
    return;
  }
  if (!Number.isFinite(amount)) {
    bulkMarkupPreview.textContent = "";
    return;
  }
  const next = previewSalePrice(listing.sourceCost.value, mode, amount);
  if (!next) {
    bulkMarkupPreview.textContent = "";
    return;
  }
  bulkMarkupPreview.textContent = `${listing.sourceCost.value} ${listing.sourceCost.currency} → ${next} ${listing.sourceCost.currency}`;
}

function hideBulkMarkupEditor() {
  bulkMarkupEditor.hidden = true;
  bulkMarkupIdle.hidden = false;
  bulkMarkupControl.replaceChildren();
}

function showBulkMarkupEditor() {
  const selection = mixedMarkupSelection();
  bulkMarkupState = { mode: selection.mode, value: selection.value };
  bulkMarkupIdle.hidden = true;
  bulkMarkupEditor.hidden = false;
  applyBulkMarkup.textContent = `Apply to ${selectedItems.size} listings`;
  const editor = createMarkupEditor(selection.mode, selection.value, {
    mixed: selection.mixed,
    hideSave: true,
    managed: selection.managed,
    managedPrice: selection.managedPrice,
    onPreview(mode, amount) {
      bulkMarkupState = { mode, value: String(amount) };
      updateBulkMarkupPreview(mode, amount);
    },
  });
  bulkMarkupControl.replaceChildren(editor.root);
  applyBulkMarkup.onclick = () => {
    const state = editor.getState();
    const ids = [...selectedItems];
    if (!ids.length) return;
    submitMarkup(ids, state);
  };
  editor.input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      applyBulkMarkup.click();
    }
    if (event.key === "Escape") {
      event.preventDefault();
      hideBulkMarkupEditor();
    }
  });
  updateBulkMarkupPreview(selection.mode, parseDecimal(selection.value));
  editor.input.focus();
}

function profitUnavailableReason(estimate) {
  if (!estimate) return "Profit estimate unavailable.";
  if (estimate.reason === "supplier_unavailable") return "Supplier product unavailable; profit is not calculated.";
  if (estimate.reason === "profit_settings_missing") return "Configure eBay and advertising fees in Settings.";
  if (estimate.reason === "currency_conversion_missing") return `Currency conversion required (${estimate.sourceCurrency} → ${estimate.listingCurrency}).`;
  if (estimate.reason === "price_or_cost_missing") return "Supplier cost or eBay price is missing.";
  return "Profit estimate unavailable for this listing.";
}

function renderAvailabilityPeriod(target, { active, days, averageDays, confidenceIndex, confidenceLevel, unavailable }) {
  const current = document.createElement("strong");
  current.className = `availability-current ${unavailable ? "unavailable" : "available"}${active ? "" : " inactive"}`;
  current.textContent = active ? `${days ?? 0} j` : "—";
  const hasConfidenceIndex = confidenceIndex !== null
    && confidenceIndex !== undefined
    && confidenceIndex !== ""
    && Number.isFinite(Number(confidenceIndex));
  const meta = document.createElement("span");
  meta.className = "availability-meta";
  meta.append(document.createTextNode(`Moy. ${averageDays ?? "—"} j`));
  if (hasConfidenceIndex) {
    meta.append(document.createTextNode(` · ${confidenceIndex}/10 `));
    const dot = document.createElement("i");
    dot.className = `confidence-dot ${confidenceLevel || "unknown"}`;
    dot.title = `Indice de confiance : ${confidenceIndex}/10`;
    dot.setAttribute("aria-label", `Indice de confiance ${confidenceIndex} sur 10`);
    meta.append(dot);
  }
  target.replaceChildren(current, meta);
  target.classList.add("availability-days");
}

function renderHistory(payload) {
  activeEditor = null;
  activeTitleEditor = null;
  renderSupplierFilter(payload.supplierFilters || []);
  listingsById.clear();
  rows.replaceChildren();
  historyRows.replaceChildren();
  activeListingsTable.hidden = true;
  historyListingsTable.hidden = false;
  selectedItems.clear();
  updateBulkSelection();
  for (const listing of payload.listings) {
    listingsById.set(listing.ebayId, listing);
    const row = document.createElement("tr");
    row.tabIndex = 0;
    row.innerHTML = `
      <td class="product-cell"><div class="listing-product"><img class="listing-thumbnail" alt="" loading="lazy" hidden><div><strong></strong><span></span></div></div></td>
      <td class="marketplace"></td><td class="cost"></td><td class="history-status"></td><td class="supplier-destination"></td><td class="destination"></td>`;
    row.querySelector(".product-cell strong").textContent = text(listingTitle(listing));
    row.querySelector(".product-cell span").textContent = `SKU: ${text(listingSku(listing))} · Item: ${text(listing.ebayId)}`;
    const thumbnail = row.querySelector(".listing-thumbnail");
    const imageUrl = listingImage(listing);
    if (imageUrl) {
      thumbnail.src = imageUrl;
      thumbnail.alt = `Photo of ${text(listingTitle(listing))}`;
      thumbnail.hidden = false;
      thumbnail.addEventListener("error", () => { thumbnail.hidden = true; }, { once: true });
    }
    fillMarketplace(row.querySelector(".marketplace"), listing.marketplaceId);
    fillMoneyDisplay(
      row.querySelector(".cost"),
      listing.sourceCost?.value,
      listing.sourceCost?.currency,
      null
    );
    const status = row.querySelector(".history-status");
    const statusLabel = document.createElement("strong");
    statusLabel.className = `status-pill ${listing.history?.state === "restricted" ? "issue" : "ignored"}`;
    statusLabel.textContent = listing.history?.state === "restricted" ? "Restricted" : "Ended manually";
    const reason = document.createElement("small");
    reason.className = "history-reason";
    reason.textContent = text(listing.history?.reasonText);
    const occurred = document.createElement("small");
    occurred.className = "history-date";
    occurred.textContent = formatTimestamp(listing.history?.occurredAt, "Date unknown");
    status.append(statusLabel, reason, occurred);
    const supplierLink = listing.source?.sourceUrl;
    if (supplierLink) {
      const link = document.createElement("a");
      link.className = "listing-link";
      link.href = supplierLink;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = "Open source";
      row.querySelector(".supplier-destination").append(link);
    } else row.querySelector(".supplier-destination").textContent = "—";
    const destination = ebayUrl(listing);
    if (destination) {
      const link = document.createElement("a");
      link.className = "listing-link";
      link.href = destination;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = "Open";
      row.querySelector(".destination").append(link);
    }
    row.addEventListener("click", (event) => {
      if (!event.target.closest("a")) openListingDetail(listing);
    });
    row.addEventListener("keydown", (event) => {
      if (event.target === row && (event.key === "Enter" || event.key === " ")) {
        event.preventDefault();
        openListingDetail(listing);
      }
    });
    historyRows.append(row);
  }
  empty.hidden = payload.listings.length !== 0;
  if (!empty.hidden) {
    empty.querySelector("span").textContent = payload.historyState === "restricted"
      ? "No eBay-restricted listing is recorded."
      : "No manually ended listing is recorded.";
  }
  count.textContent = `${payload.pagination.total} listings · ${shopLabel}`;
  const start = payload.pagination.total ? payload.pagination.offset + 1 : 0;
  const end = payload.pagination.offset + payload.listings.length;
  summary.textContent = `${start}–${end} of ${payload.pagination.total}`;
  updatePagination(payload.pagination, payload.listings.length);
}

function updateAttentionBadges(attentionCounts = {}) {
  for (const [badge, rawCount, label] of [
    [conflictCountBadge, attentionCounts.conflicts, "conflict"],
    [unmonitoredCountBadge, attentionCounts.unmonitored, "unmonitored listing"],
  ]) {
    const value = Math.max(0, Number(rawCount) || 0);
    badge.hidden = value === 0;
    badge.textContent = value > 99 ? "99+" : String(value);
    badge.title = `${value} ${label}${value === 1 ? "" : "s"}`;
  }
}

function render(payload) {
  updateAttentionBadges(payload.attentionCounts);
  if (payload.historyState) {
    renderHistory(payload);
    return;
  }
  activeListingsTable.hidden = false;
  historyListingsTable.hidden = true;
  activeEditor = null;
  activeTitleEditor = null;
  defaultMarkup = payload.defaultMarkup || null;
  renderSupplierFilter(payload.supplierFilters || []);
  listingsById.clear();
  rows.replaceChildren();
  for (const listing of payload.listings) {
    listingsById.set(listing.ebayId, listing);
    const row = document.createElement("tr");
    const [label, kind] = statusFor(listing);
    const url = ebayUrl(listing);
    row.tabIndex = 0;
    row.innerHTML = `
      <td class="selection"></td>
      <td class="product-cell"><div class="listing-product"><img class="listing-thumbnail" alt="" loading="lazy" hidden><div><span></span></div></div></td>
      <td class="marketplace"></td><td class="cost"></td><td class="markup"></td><td class="price"></td><td class="profit"><strong></strong><span></span></td><td class="ads-cell"></td><td class="quantity"></td>
      <td class="dispo"></td><td class="indispo"></td><td><span class="status-pill ${kind}"></span></td><td class="destination"></td>`;
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.className = "listing-select";
    checkbox.dataset.itemId = listing.ebayId;
    checkbox.disabled = listing.remoteState !== "active";
    checkbox.checked = selectedItems.has(listing.ebayId);
    checkbox.setAttribute("aria-label", `Select Item ${listing.ebayId}`);
    checkbox.addEventListener("click", (event) => event.stopPropagation());
    checkbox.addEventListener("change", () => {
      if (checkbox.checked) selectedItems.add(listing.ebayId);
      else selectedItems.delete(listing.ebayId);
      hideBulkMarkupEditor();
      updateBulkSelection();
    });
    row.querySelector(".selection").append(checkbox);
    const titleHost = row.querySelector(".listing-product > div");
    renderInlineTitleControl(titleHost, listing, row);
    row.querySelector(".product-cell span").textContent = `SKU: ${text(listingSku(listing))} · Item: ${text(listing.ebayId)}`;
    const thumbnail = row.querySelector(".listing-thumbnail");
    const imageUrl = listingImage(listing);
    if (imageUrl) {
      thumbnail.src = imageUrl;
      thumbnail.alt = `Photo of ${text(listingTitle(listing))}`;
      thumbnail.hidden = false;
      thumbnail.addEventListener("error", () => { thumbnail.hidden = true; }, { once: true });
    }
    fillAdsCell(row.querySelector(".ads-cell"), listing);
    fillMarketplace(row.querySelector(".marketplace"), listing.marketplaceId);
    const costCell = row.querySelector(".cost");
    fillMoneyDisplay(
      costCell,
      listing.sourceCost?.value,
      listing.sourceCost?.currency,
      listing.sourceCost?.eurEquivalent
    );
    if (usesLastKnownSupplierCost(listing) && listing.sourceCost?.value) {
      costCell.title = "Dernier prix fournisseur connu";
    }
    fillMarkupCell(row.querySelector(".markup"), listing);
    fillPriceCell(row.querySelector(".price"), listing);
    const profit = listing.profitEstimate;
    const profitCell = row.querySelector(".profit");
    if (profit?.available) {
      profitCell.querySelector("strong").textContent = `${profit.value} ${profit.currency}`;
      profitCell.querySelector("span").textContent = `${profit.marginPercent}%`;
      appendEurEquivalent(profitCell, profit.eurEquivalent);
      profitCell.classList.toggle("negative", Number(profit.value) < 0);
      profitCell.title = `Advertising ${profit.fees.advertisingRate}% (${profit.fees.advertising} ${profit.currency}) · eBay ${profit.fees.ebayVariableFeeRate}% (${profit.fees.ebayVariableFee} ${profit.currency}) + ${profit.fees.ebayFixedFee} ${profit.currency} fixed`;
    } else {
      profitCell.querySelector("strong").textContent = "—";
      profitCell.title = profitUnavailableReason(profit);
    }
    applyStockDisplay(row.querySelector(".quantity"), listing);
    const supplierUnavailable = listing.supplierAvailable === false;
    renderAvailabilityPeriod(row.querySelector(".dispo"), {
      active: listing.supplierAvailable === true,
      days: listing.availableDays,
      averageDays: listing.availableAverageDays,
      confidenceIndex: listing.availableConfidenceIndex,
      confidenceLevel: listing.availableConfidenceLevel,
      unavailable: false,
    });
    renderAvailabilityPeriod(row.querySelector(".indispo"), {
      active: supplierUnavailable,
      days: listing.unavailableDays,
      averageDays: listing.unavailableAverageDays,
      confidenceIndex: listing.unavailableConfidenceIndex,
      confidenceLevel: listing.unavailableConfidenceLevel,
      unavailable: true,
    });
    row.querySelector(".status-pill").textContent = label;
    if (url) {
      const link = document.createElement("a");
      link.className = "listing-link";
      link.href = url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = "Open";
      row.querySelector(".destination").append(link);
    } else row.querySelector(".destination").textContent = "—";
    row.addEventListener("click", (event) => {
      if (event.target.closest("a, button, input, .markup-editor, .price-editor, .listing-title-editor") || activeTitleEditor) return;
      if (isSelectionMode()) {
        toggleListingCheckbox(checkbox);
        return;
      }
      openListingDetail(listing);
    });
    row.addEventListener("keydown", (event) => {
      if (event.target !== row) return;
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        if (isSelectionMode()) toggleListingCheckbox(checkbox);
        else openListingDetail(listing);
      }
    });
    rows.append(row);
  }
  updateBulkSelection();
  empty.hidden = payload.listings.length !== 0;
  if (!empty.hidden) {
    const message = empty.querySelector("span");
    message.textContent = activeFilter === "issues"
      ? "No listing currently needs attention."
      : activeFilter === "untracked"
        ? "No unmonitored listing remains."
        : "No listings match these filters.";
  }
  count.textContent = `${payload.pagination.total} listings · ${shopLabel}`;
  const start = payload.pagination.total ? payload.pagination.offset + 1 : 0;
  const end = payload.pagination.offset + payload.listings.length;
  summary.textContent = `${start}–${end} of ${payload.pagination.total}`;
  updatePagination(payload.pagination, payload.listings.length);
}

function numericPageSize() {
  return pageSize === "all" ? Math.max(1, paginationState.total) : Number(pageSize);
}

function updatePagination(pagination, rowCount) {
  paginationState = {
    total: Number(pagination?.total) || 0,
    offset: Number(pagination?.offset) || 0,
    hasMore: pagination?.hasMore === true,
    rowCount: Number(rowCount) || 0,
  };
  const size = numericPageSize();
  const totalPages = pageSize === "all"
    ? 1
    : Math.max(1, Math.ceil(paginationState.total / size));
  const currentPage = pageSize === "all"
    ? 1
    : Math.min(totalPages, Math.floor(paginationState.offset / size) + 1);
  pageNumberSelect.replaceChildren();
  for (let page = 1; page <= totalPages; page += 1) {
    pageNumberSelect.append(new Option(String(page), String(page)));
  }
  pageNumberSelect.value = String(currentPage);
  updatePaginationDisabledState();
}

function updatePaginationDisabledState() {
  previous.disabled = listingsLoading || pageSize === "all" || paginationState.offset === 0;
  next.disabled = listingsLoading || pageSize === "all" || !paginationState.hasMore;
  pageSizeSelect.disabled = listingsLoading;
  pageNumberSelect.disabled = listingsLoading || pageSize === "all" || pageNumberSelect.options.length <= 1;
}

function renderSupplierFilter(values) {
  const selected = supplier.value;
  supplier.replaceChildren(new Option("All suppliers", ""));
  for (const value of values) {
    supplier.append(new Option(value.supplierHost, value.supplierHost));
  }
  if ([...supplier.options].some((option) => option.value === selected)) supplier.value = selected;
}

function isSelectionMode() {
  return selectedItems.size > 0;
}

function toggleListingCheckbox(checkbox) {
  if (!checkbox || checkbox.disabled) return;
  checkbox.checked = !checkbox.checked;
  checkbox.dispatchEvent(new Event("change"));
}

function updateBulkSelection() {
  selectedListingCount.textContent = `${selectedItems.size} selected`;
  bulkListingActions.hidden = selectedItems.size === 0;
  if (clearBulkSelection) clearBulkSelection.hidden = selectedItems.size === 0;
  document.querySelector(".listings-table")?.classList.toggle("is-selecting", isSelectionMode());
  if (isSelectionMode()) hideListingDetail();
  if (selectedItems.size === 0) hideBulkMarkupEditor();
  const markupCount = selectedItems.size;
  openBulkMarkup.disabled = markupCount === 0;
  if (applyBulkManagedPrice) applyBulkManagedPrice.disabled = markupCount === 0;
  if (applyBulkStockMode) applyBulkStockMode.disabled = markupCount === 0;
  const selectable = [...rows.querySelectorAll(".selection input:not(:disabled)")];
  const allMatchingSelected = matchingItemIds.length > 0 && matchingItemIds.every((itemId) => selectedItems.has(itemId));
  selectAllListings.checked = allMatchingSelected || (selectable.length > 0 && selectable.every((input) => input.checked) && selectedItems.size === selectable.length);
  selectAllListings.indeterminate = selectedItems.size > 0 && !selectAllListings.checked;
}

function showBulkRemovalConfirmation() {
  bulkRemovalSelection = [...selectedItems];
  const expectedPhrase = `DELETE ${bulkRemovalSelection.length}`;
  bulkRemovalSummary.textContent = `${bulkRemovalSelection.length} listing(s) will be ended on eBay. This selection is now frozen for this confirmation.`;
  bulkRemovalItemIds.textContent = bulkRemovalSelection.join("\n");
  bulkRemovalExpectedPhrase.textContent = expectedPhrase;
  bulkRemovalSelectionReviewed.checked = false;
  bulkRemovalPermanentAccepted.checked = false;
  bulkRemovalConfirmation.value = "";
  bulkRemovalComment.value = "";
  bulkRemovalFeedback.textContent = "";
  bulkRemovalDialog.showModal();
  bulkRemovalConfirmation.focus();
}

async function removeSelectedListings() {
  const expectedPhrase = `DELETE ${bulkRemovalSelection.length}`;
  if (!bulkRemovalSelection.length) {
    bulkRemovalFeedback.textContent = "The frozen selection is empty. Close this dialog and select the listings again.";
    return;
  }
  if (!bulkRemovalSelectionReviewed.checked) {
    bulkRemovalFeedback.textContent = "Step 1/3: confirm that you reviewed the exact selection.";
    bulkRemovalSelectionReviewed.focus();
    return;
  }
  if (!bulkRemovalPermanentAccepted.checked) {
    bulkRemovalFeedback.textContent = "Step 2/3: acknowledge the permanent removal.";
    bulkRemovalPermanentAccepted.focus();
    return;
  }
  if (bulkRemovalConfirmation.value !== expectedPhrase) {
    bulkRemovalFeedback.textContent = `Step 3/3: type ${expectedPhrase} exactly.`;
    bulkRemovalConfirmation.focus();
    return;
  }
  if (["RequireCompliance", "OtherListingError"].includes(bulkRemovalReason.value)
      && !bulkRemovalComment.value.trim()) {
    bulkRemovalFeedback.textContent = "Add an operator note for this reason.";
    bulkRemovalComment.focus();
    return;
  }
  confirmBulkRemoval.disabled = true;
  bulkRemovalFeedback.textContent = "Permanent removal in progress…";
  try {
    const response = await fetch("/api/shops/listings/remove", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        shopId,
        itemIds: bulkRemovalSelection,
        reason: bulkRemovalReason.value,
        operatorComment: bulkRemovalComment.value.trim(),
        confirmations: {
          selectionReviewed: bulkRemovalSelectionReviewed.checked,
          permanentRemovalAccepted: bulkRemovalPermanentAccepted.checked,
          phrase: bulkRemovalConfirmation.value,
        },
      }),
    });
    if (response.status === 401) { window.location.replace("/login"); return; }
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(result.error || `eBay error HTTP ${response.status}`);
    const failures = Object.entries(result.errors || {});
    bulkRemovalFeedback.textContent = failures.length
      ? `${result.endedCount} ended; ${failures.length} failed: ${failures.map(([id, error]) => `${id}: ${error}`).join(" · ")}`
      : `${result.endedCount} listing(s) ended successfully.`;
    await loadListings();
    if (!failures.length) bulkRemovalDialog.close();
  } catch (error) {
    bulkRemovalFeedback.textContent = error.message;
  } finally {
    confirmBulkRemoval.disabled = false;
  }
}

function openListingDetail(listing) {
  selectedListing = listing;
  const historical = Boolean(listing.history?.state);
  document.querySelector("#detailTitle").textContent = text(listingTitle(listing));
  document.querySelector("#detailItemId").textContent = text(listing.ebayId);
  fillMarketplace(document.querySelector("#detailMarketplace"), listing.marketplaceId);
  document.querySelector("#detailPrice").textContent = listing.currentPrice === null || listing.currentPrice === undefined
    ? "—"
    : `${listing.currentPrice} ${text(listing.currency)}${listing.currentPriceEurEquivalent?.value ? ` · ≈ ${listing.currentPriceEurEquivalent.value} EUR` : ""}`;
  const priceRule = document.querySelector("#detailPriceRule");
  if (priceRule) {
    if (listing.markup?.managed) {
      priceRule.textContent = listing.markup.managedPrice
        ? `Managed · min. ${listing.markup.managedPrice} ${text(listing.currency || listing.sourceCost?.currency)}`
        : "Managed";
    } else if (listing.markup?.editable) {
      priceRule.textContent = `Manual · ${listing.markup.display}`;
    } else {
      priceRule.textContent = "—";
    }
  }
  const detailCost = document.querySelector("#detailCost");
  detailCost.textContent = listing.sourceCost
    ? `${money(listing.sourceCost)}${listing.sourceCost.eurEquivalent?.value ? ` · ≈ ${listing.sourceCost.eurEquivalent.value} EUR` : ""}`
    : "—";
  detailCost.title = usesLastKnownSupplierCost(listing) && listing.sourceCost?.value
    ? "Dernier prix fournisseur connu"
    : "";
  const estimate = listing.profitEstimate;
  document.querySelector("#detailProfit").textContent = estimate?.available
    ? `${estimate.value} ${estimate.currency} (${estimate.marginPercent}%)${estimate.eurEquivalent?.value ? ` · ≈ ${estimate.eurEquivalent.value} EUR` : ""}`
    : profitUnavailableReason(estimate);
  document.querySelector("#detailAdvertising").textContent = estimate?.available
    ? `${estimate.fees.advertising} ${estimate.currency} (${estimate.fees.advertisingRate}%)`
    : "—";
  document.querySelector("#detailEbayFees").textContent = estimate?.available
    ? `${estimate.fees.ebayVariableFee} ${estimate.currency} (${estimate.fees.ebayVariableFeeRate}%) + ${estimate.fees.ebayFixedFee} ${estimate.currency}`
    : "—";
  applyStockDisplay(document.querySelector("#detailStock"), listing);
  document.querySelector("#detailSupplierCheck").textContent = listing.source
    ? formatTimestamp(listing.source.updatedAt)
    : "—";
  document.querySelector("#detailListingUpdated").textContent = formatTimestamp(
    listing.lastListingSyncedAt,
    "not updated yet"
  );
  const compliance = listing.compliance || {};
  document.querySelector("#detailComplianceUpdated").textContent = formatTimestamp(
    compliance.complianceAppliedAt,
    compliance.lastError ? `failed: ${compliance.lastError}` : "not applied yet"
  );
  warrantyDuration.value = compliance.warrantyDuration || "";
  warrantyUnit.value = compliance.warrantyUnit || "YEAR";
  warrantyDuration.disabled = Boolean(compliance.warrantyManaged);
  warrantyUnit.disabled = Boolean(compliance.warrantyManaged);
  saveWarranty.hidden = Boolean(compliance.warrantyManaged);
  warrantyManagedNote.hidden = !compliance.warrantyManaged;
  warrantyAppliedValue.textContent = compliance.warrantyEbayValue
    ? `Applied to eBay: ${compliance.warrantyAspectName || "Manufacturer warranty"} · ${compliance.warrantyEbayValue} · ${formatTimestamp(compliance.warrantyAppliedAt)}`
    : "No warranty value has been applied to eBay yet.";
  warrantyFeedback.textContent = "";
  warrantyFeedback.className = "form-feedback";
  const regenerated = document.querySelector("#detailListingRegenerated");
  if (regenerated) {
    regenerated.textContent = formatTimestamp(listing.lastRegeneratedAt, "never regenerated");
  }
  const created = document.querySelector("#detailListingCreated");
  if (created) {
    created.textContent = formatTimestamp(listing.createdAt, "unknown");
  }
  const waitingStockNote = document.querySelector("#waitingStockNote");
  if (waitingStockNote) waitingStockNote.hidden = !waitingValidation(listing);
  detailStockMode.value = ["Suiveur", "Toujours", "Auto"].includes(listing.stockMode)
    ? listing.stockMode
    : "Suiveur";
  stockModeFeedback.textContent = "";
  stockModeFeedback.className = "form-feedback";
  const restock = listing.restockAlert || {};
  restockAlertEnabled.disabled = !restock.eligible;
  restockAlertEnabled.checked = Boolean(restock.eligible && restock.enabled);
  restockAlertHint.textContent = restock.eligible
    ? (restock.enabled ? "Alert active. It will be removed after the email is sent." : "No alert is currently active.")
    : (listing.supplierAvailable === true ? "Supplier product is currently in stock." : "A tracked out-of-stock supplier product is required.");
  restockAlertFeedback.textContent = "";
  restockAlertFeedback.className = "form-feedback";
  const detailImage = document.querySelector("#detailImage");
  const imageUrl = listingImage(listing);
  detailImage.hidden = !imageUrl;
  if (imageUrl) {
    detailImage.src = imageUrl;
    detailImage.alt = `Photo of ${text(listingTitle(listing))}`;
  } else {
    detailImage.removeAttribute("src");
    detailImage.alt = "";
  }
  const ebayLink = document.querySelector("#detailEbayLink");
  const destination = ebayUrl(listing);
  ebayLink.hidden = !destination;
  if (destination) ebayLink.href = destination;

  const protection = document.querySelector("#listingProtection");
  protection.hidden = !listing.updatesBlocked;
  if (listing.updatesBlocked) {
    if (listing.history?.state === "manual_ended") {
      protection.textContent = `Ended manually: ${text(listing.history.reasonText)} · ${formatTimestamp(listing.history.occurredAt)}.`;
    } else if (listing.protection?.reason === "ebay_policy_violation") {
      protection.textContent = `eBay policy violation: ${text(listing.protection.details?.policyText)} This listing will never be updated automatically.`;
    } else if (listing.monitoringState === "paused") {
      protection.textContent = "Monitoring is paused by the operator. Supplier scraping and eBay updates are disabled.";
    } else if (listing.monitoringState === "ignored") {
      protection.textContent = "This listing is intentionally ignored. It is excluded from monitoring and updates.";
    } else {
      protection.textContent = "This ended, missing or conflicting listing is isolated from every automatic and CSV update.";
    }
  }

  linkedSourceSection.hidden = !listing.source;
  if (listing.source) {
    document.querySelector("#linkedSourceIdentity").textContent = `${text(listing.source.providerLabel)} · ${text(listing.source.reference)}`;
    document.querySelector("#linkedSourceTitle").textContent = text(listing.source.title);
    const sourceLink = document.querySelector("#linkedSourceLink");
    sourceLink.hidden = !listing.source.sourceUrl;
    if (listing.source.sourceUrl) sourceLink.href = listing.source.sourceUrl;
    linkedSourceUrl.value = listing.source.sourceUrl || "";
    linkedSourceUrl.disabled = Boolean(listing.updatesBlocked || historical);
    saveSourceUrl.disabled = true;
    sourceUrlFeedback.textContent = "";
    sourceUrlFeedback.className = "form-feedback";
    const check = listing.sourceCheck;
    const statusEl = document.querySelector("#sourceCheckStatus");
    const operational = Boolean(check && ["pending", "running", "retrying", "failed"].includes(check.status));
    statusEl.hidden = !operational;
    statusEl.textContent = operational ? sourceCheckText(check) : "";
  }

  const canAssociate = listing.linkStatus === "untracked" && listing.remoteState === "active" && !listing.updatesBlocked;
  associationMode = "create";
  confirmAssociation.textContent = "Confirm association";
  associationSection.hidden = !canAssociate;
  cancelSourceChange.hidden = true;
  untrackedActions.hidden = !canAssociate;
  ignoredActions.hidden = listing.monitoringState !== "ignored";
  pauseListingButton.hidden = listing.monitoringState === "paused" || listing.updatesBlocked;
  resumeListingButton.hidden = listing.monitoringState !== "paused";
  changeSourceButton.hidden = listing.linkStatus !== "linked" || (listing.updatesBlocked && listing.monitoringState !== "paused");
  document.querySelector("#stockStrategySection").hidden = historical;
  document.querySelector("#restockAlertSection").hidden = historical;
  document.querySelector("#warrantySection").hidden = historical;
  associationFeedback.textContent = "";
  associationFeedback.className = "form-feedback";
  candidateSearch.value = "";
  resetCandidateSelect();
  backdrop.hidden = false;
  detail.setAttribute("aria-hidden", "false");
  document.body.classList.add("detail-open");
  if (canAssociate) loadCandidates();
  closeDetail.focus();
}

async function saveLinkedSourceUrl() {
  if (!selectedListing?.source) return;
  const sourceUrl = linkedSourceUrl.value.trim();
  if (!sourceUrl) {
    sourceUrlFeedback.textContent = "Enter the supplier product URL.";
    sourceUrlFeedback.className = "form-feedback error";
    return;
  }
  if (sourceUrl === selectedListing.source.sourceUrl) return;
  const confirmed = window.confirm(
    "Use this supplier URL? If it already belongs to a catalog product, only the listing association will be updated. No eBay update will be sent."
  );
  if (!confirmed) return;
  saveSourceUrl.disabled = true;
  sourceUrlFeedback.textContent = "Updating the URL and scheduling a supplier check…";
  sourceUrlFeedback.className = "form-feedback";
  try {
    const response = await fetch("/api/shops/listings/source-url", {
      method: "PUT",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        shopId,
        ebayId: selectedListing.ebayId,
        sourceUrl,
        confirm: true,
      }),
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(result.error || "Unable to update the supplier URL.");
    selectedListing.source.sourceUrl = result.source.sourceUrl;
    linkedSourceUrl.value = result.source.sourceUrl;
    document.querySelector("#linkedSourceLink").href = result.source.sourceUrl;
    sourceUrlFeedback.textContent = result.source.action === "association_updated"
      ? `Association updated to existing product ${result.source.targetReference}. The product URL was not duplicated and eBay was not modified.`
      : (result.source.changed
        ? "Supplier URL updated. A fresh check is queued; eBay was not modified."
        : "This supplier URL is already current. No action was necessary.");
    sourceUrlFeedback.className = "form-feedback success";
    await loadListings();
  } catch (error) {
    sourceUrlFeedback.textContent = error.message;
    sourceUrlFeedback.className = "form-feedback error";
  } finally {
    saveSourceUrl.disabled = linkedSourceUrl.value.trim() === selectedListing?.source?.sourceUrl;
  }
}

function formatTimestamp(value, emptyLabel) {
  if (!value) return emptyLabel || "not checked yet";
  const date = new Date(Number(value) * 1000);
  if (Number.isNaN(date.getTime())) return emptyLabel || "not checked yet";
  return date.toLocaleString();
}

function sourceCheckText(check) {
  if (check.status === "pending") return `First supplier check scheduled for ${formatTimestamp(check.nextAttemptAt)}.`;
  if (check.status === "running") return "First supplier check is running.";
  if (check.status === "retrying") return `Supplier CAPTCHA detected; next retry ${formatTimestamp(check.nextAttemptAt)}.`;
  if (check.status === "failed") return `First supplier check failed: ${text(check.lastError)}`;
  return `First supplier check completed ${formatTimestamp(check.lastCompletedAt)}.`;
}

function hideListingDetail() {
  detail.setAttribute("aria-hidden", "true");
  backdrop.hidden = true;
  document.body.classList.remove("detail-open");
  selectedListing = null;
  const waitingStockNote = document.querySelector("#waitingStockNote");
  if (waitingStockNote) waitingStockNote.hidden = true;
}

async function saveRestockAlert() {
  if (!selectedListing || restockAlertEnabled.disabled) return;
  const enabled = restockAlertEnabled.checked;
  restockAlertEnabled.disabled = true;
  restockAlertFeedback.textContent = "Saving…";
  try {
    const response = await fetch("/api/shops/listings/restock-alert", {
      method: "PUT",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ shopId, ebayId: selectedListing.ebayId, enabled }),
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.error || "Unable to update the restock alert.");
    selectedListing.restockAlert = payload.restockAlert;
    listingsById.set(selectedListing.ebayId, selectedListing);
    restockAlertEnabled.checked = payload.restockAlert.enabled;
    restockAlertHint.textContent = payload.restockAlert.enabled
      ? "Alert active. It will be removed after the email is sent."
      : "No alert is currently active.";
    restockAlertFeedback.textContent = payload.restockAlert.enabled ? "Restock alert enabled." : "Restock alert disabled.";
    restockAlertFeedback.className = "form-feedback success";
  } catch (error) {
    restockAlertEnabled.checked = !enabled;
    restockAlertFeedback.textContent = error.message;
    restockAlertFeedback.className = "form-feedback error";
  } finally {
    restockAlertEnabled.disabled = !selectedListing?.restockAlert?.eligible;
  }
}

async function updateStockMode(itemIds, mode, feedback = null) {
  if (!itemIds.length) return;
  if (feedback) feedback.textContent = "Saving and synchronizing eBay…";
  const response = await fetch("/api/shops/listings/stock-mode", {
    method: "PUT",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ shopId, itemIds, mode }),
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload.error || "Unable to update the stock strategy.");
  for (const itemId of payload.updatedItemIds || []) {
    const listing = listingsById.get(String(itemId));
    if (listing) {
      listing.stockMode = payload.mode;
      listing.waitingValidation = false;
    }
  }
  if (payload.sync?.jobId) {
    WorkspaceSyncStatus.trackStarted(shopId, { ...payload.sync, type: "price_stock" });
    const syncResult = await WorkspaceSyncStatus.waitForCompletion(shopId, payload.sync.jobId);
    if (syncResult.status === "failed") {
      throw new Error(syncResult.error || "The strategy was saved, but eBay synchronization failed.");
    }
  }
  if (feedback) {
    const skipped = Number(payload.skippedCount || 0);
    feedback.textContent = skipped
      ? `Stock strategy saved for ${payload.updatedCount} monitored listing(s); ${skipped} unassociated listing(s) skipped.`
      : `Stock strategy saved and eBay synchronized: ${payload.mode}.`;
    feedback.className = "form-feedback success";
  }
  await loadListings();
}

async function saveDetailStockMode() {
  if (!selectedListing) return;
  saveStockMode.disabled = true;
  try {
    await updateStockMode([selectedListing.ebayId], detailStockMode.value, stockModeFeedback);
  } catch (error) {
    stockModeFeedback.textContent = error.message;
    stockModeFeedback.className = "form-feedback error";
  } finally {
    saveStockMode.disabled = false;
  }
}

function resetCandidateSelect() {
  candidateSelect.replaceChildren();
  const option = document.createElement("option");
  option.value = "";
  option.textContent = "Select a product…";
  candidateSelect.append(option);
  confirmAssociation.disabled = true;
}

async function loadCandidates() {
  if (!selectedListing) return;
  const listingId = selectedListing.ebayId;
  resetCandidateSelect();
  associationFeedback.textContent = "Loading existing shop products…";
  const response = await fetch("/api/shops/listings/association-candidates", {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ shopId, ebayId: listingId, search: candidateSearch.value.trim() }),
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    associationFeedback.textContent = result.error || "Unable to load products.";
    return;
  }
  if (!selectedListing || selectedListing.ebayId !== listingId) return;
  associationFeedback.textContent = result.candidates.length
    ? "Choose the exact product, then confirm."
    : "No available product matches this search.";
  inferredProvider.hidden = !result.inferredProvider;
  inferredProvider.textContent = result.inferredProvider
    ? `Supplier detected from title: ${result.inferredProvider}. Confirmation is still required.`
    : "";
  for (const candidate of result.candidates) {
    const option = document.createElement("option");
    option.value = String(candidate.productId);
    option.textContent = `${candidate.reference} · ${candidate.providerLabel} · ${candidate.title}`;
    candidateSelect.append(option);
  }
}

async function saveAssociation() {
  if (!selectedListing || !candidateSelect.value) return;
  confirmAssociation.disabled = true;
  associationFeedback.textContent = "Saving the local association…";
  const response = await fetch("/api/shops/listings/association", {
    method: "PUT",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      shopId,
      ebayId: selectedListing.ebayId,
      productId: Number(candidateSelect.value),
      confirm: true,
      replace: associationMode === "replace",
    }),
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    associationFeedback.textContent = result.error || "Unable to save the association.";
    confirmAssociation.disabled = false;
    return;
  }
  associationFeedback.className = "form-feedback success";
  associationFeedback.textContent = `Associated with ${result.association.reference}. No eBay update was sent.`;
  await loadListings();
  setTimeout(hideListingDetail, 700);
}

async function runListingAction(action) {
  if (!selectedListing) return;
  const response = await fetch("/api/shops/listings/action", {
    method: "PUT",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ shopId, ebayId: selectedListing.ebayId, action }),
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    associationFeedback.textContent = result.error || "Unable to update the listing state.";
    return;
  }
  await loadListings();
  hideListingDetail();
}

async function saveListingWarranty() {
  if (!selectedListing || !warrantyDuration.value) return;
  saveWarranty.disabled = true;
  warrantyFeedback.textContent = "Applying the warranty to eBay…";
  try {
    const response = await fetch("/api/shops/listings/warranty", {
      method: "PUT",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        shopId,
        ebayId: selectedListing.ebayId,
        duration: Number(warrantyDuration.value),
        unit: warrantyUnit.value,
      }),
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(result.error || "Unable to apply the warranty.");
    warrantyFeedback.className = "form-feedback success";
    warrantyFeedback.textContent = "Warranty applied to eBay.";
    await loadListings();
    const refreshed = listingsById.get(selectedListing.ebayId);
    if (refreshed) openListingDetail(refreshed);
  } catch (error) {
    warrantyFeedback.className = "form-feedback error";
    warrantyFeedback.textContent = error.message;
  } finally {
    saveWarranty.disabled = false;
  }
}

function startSourceChange() {
  associationMode = "replace";
  associationSection.hidden = false;
  untrackedActions.hidden = true;
  cancelSourceChange.hidden = false;
  confirmAssociation.textContent = "Confirm source change";
  associationFeedback.textContent = "Choose the exact replacement source. No eBay update will be sent.";
  loadCandidates();
  candidateSearch.focus();
}

function stopSourceChange() {
  associationMode = "create";
  associationSection.hidden = true;
  cancelSourceChange.hidden = true;
  confirmAssociation.textContent = "Confirm association";
}

function setListingsLoading(loading) {
  listingsLoading = loading;
  listingTableCard.classList.toggle("is-loading", loading);
  listingTableCard.setAttribute("aria-busy", String(loading));
  listingTableLoading.hidden = !loading;
  for (const tab of tabs) tab.disabled = loading;
  updatePaginationDisabledState();
}

async function loadListings() {
  const loadSequence = ++listingsLoadSequence;
  setListingsLoading(true);
  const historyMode = activeFilter === "manual-ended" || activeFilter === "restricted";
  availability.hidden = historyMode;
  stockStrategy.hidden = historyMode;
  const payload = {
    ...listingFilters(),
    limit: pageSize === "all" ? 200 : Number(pageSize),
    offset: pageSize === "all" ? 0 : offset,
    allRows: pageSize === "all",
  };
  if (listingSort.by) {
    payload.sortBy = listingSort.by;
    payload.sortDirection = listingSort.direction;
  }
  try {
    const response = await fetch("/api/shops/listings", {
      method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
    });
    if (response.status === 401) { window.location.replace("/login"); return; }
    const result = await response.json().catch(() => ({}));
    if (loadSequence !== listingsLoadSequence) return;
    if (!response.ok) { count.textContent = result.error || "Unable to load listings."; return; }
    render(result);
  } catch (error) {
    if (loadSequence === listingsLoadSequence) {
      count.textContent = error instanceof Error ? error.message : "Unable to load listings.";
    }
  } finally {
    if (loadSequence === listingsLoadSequence) setListingsLoading(false);
  }
}

async function fetchMatchingIds() {
  const response = await fetch("/api/shops/listings", {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...listingFilters(), idsOnly: true }),
  });
  if (response.status === 401) { window.location.replace("/login"); return []; }
  const result = await response.json().catch(() => ({}));
  if (!response.ok) return [];
  matchingItemIds = result.itemIds || [];
  return matchingItemIds;
}

function saveListingFilters() {
  const payload = encodeURIComponent(JSON.stringify({
    availability: availability.value || "all",
    stockStrategy: stockStrategy.value || "",
    marketplace: marketplace.value || "",
    supplier: supplier.value || "",
    tab: activeFilter,
    sortBy: listingSort.by,
    sortDirection: listingSort.direction,
    pageSize,
  }));
  document.cookie = `listingsFilters_${shopId}=${payload}; Max-Age=31536000; Path=/; SameSite=Lax`;
}

function restoreListingFilters() {
  const prefix = `listingsFilters_${shopId}=`;
  const raw = document.cookie.split("; ").find((row) => row.startsWith(prefix));
  if (!raw) return;
  try {
    const saved = JSON.parse(decodeURIComponent(raw.slice(prefix.length)));
    if (["all", "available", "unavailable"].includes(saved.availability)) availability.value = saved.availability;
    if (["", "Suiveur", "Auto", "Toujours"].includes(saved.stockStrategy)) stockStrategy.value = saved.stockStrategy;
    if (typeof saved.marketplace === "string") marketplace.value = saved.marketplace;
    if (typeof saved.supplier === "string" && saved.supplier) {
      supplier.append(new Option(saved.supplier, saved.supplier));
      supplier.value = saved.supplier;
    }
    if (["all", "issues", "untracked", "manual-ended", "restricted"].includes(saved.tab)) {
      activeFilter = saved.tab;
      for (const tab of tabs) tab.setAttribute("aria-selected", String(tab.dataset.filter === activeFilter));
    }
    if (sortableHeaders.some((header) => header.dataset.sortKey === saved.sortBy)) {
      listingSort.by = saved.sortBy;
      listingSort.direction = saved.sortDirection === "desc" ? "desc" : "asc";
    }
    if ([4, 10, 20, 50, 100, 200].includes(Number(saved.pageSize))) {
      pageSize = Number(saved.pageSize);
    } else if (saved.pageSize === "all") {
      pageSize = "all";
    }
    pageSizeSelect.value = String(pageSize);
  } catch {
    return;
  }
}

function selectListingTab(filter, { updateHash = false } = {}) {
  if (!["all", "issues", "untracked", "manual-ended", "restricted"].includes(filter)) return false;
  activeFilter = filter;
  offset = 0;
  resetListingSelection();
  for (const tab of tabs) {
    tab.setAttribute("aria-selected", String(tab.dataset.filter === activeFilter));
  }
  const historyMode = activeFilter === "manual-ended" || activeFilter === "restricted";
  availability.hidden = historyMode;
  stockStrategy.hidden = historyMode;
  if (updateHash) {
    const url = new URL(window.location.href);
    url.hash = filter === "untracked"
      ? "unmonitored"
      : (["issues", "manual-ended", "restricted"].includes(filter) ? filter : "");
    window.history.replaceState({}, "", `${url.pathname}${url.search}${url.hash}`);
  }
  return true;
}

function applyListingHash() {
  let hash;
  try {
    hash = decodeURIComponent(window.location.hash.slice(1)).trim().toLowerCase();
  } catch {
    return false;
  }
  if (!hash) return false;
  const filter = listingHashFilters[hash];
  return filter ? selectListingTab(filter) : false;
}

function applyListingDeepLink() {
  const parameters = new URLSearchParams(window.location.search);
  if (!parameters.has("search")) return;
  clearIdentifierTags();
  search.value = parameters.get("search").trim();
  supplier.value = "";
  availability.value = "all";
  stockStrategy.value = "";
  marketplace.value = "";
  activeFilter = "all";
  offset = 0;
  for (const tab of tabs) {
    tab.setAttribute("aria-selected", String(tab.dataset.filter === "all"));
  }
}

function clearListingDeepLink() {
  const url = new URL(window.location.href);
  if (!url.searchParams.has("search") && !url.searchParams.has("from")) return;
  url.searchParams.delete("search");
  url.searchParams.delete("from");
  window.history.replaceState({}, "", `${url.pathname}${url.search}${url.hash}`);
}

function resetListingSelection() {
  selectedItems.clear();
  matchingItemIds = [];
  hideBulkMarkupEditor();
}

function clearListingBulkSelection() {
  selectedItems.clear();
  matchingItemIds = [];
  for (const input of rows.querySelectorAll(".selection input")) input.checked = false;
  selectAllListings.checked = false;
  selectAllListings.indeterminate = false;
  hideBulkMarkupEditor();
  updateBulkSelection();
}

async function refreshListingsFromEbay() {
  refreshListings.disabled = true;
  refreshListingsStatus.classList.remove("success");
  refreshListingsStatus.textContent = "Actualisation eBay mise en file d’attente…";
  try {
    const response = await fetch("/api/shops/listings/refresh", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ shopId }),
    });
    if (response.status === 401) { window.location.replace("/login"); return; }
    let result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(result.error || `Erreur eBay HTTP ${response.status}`);
    while (["queued", "running"].includes(result.status)) {
      refreshListingsStatus.textContent = result.status === "queued"
        ? "Actualisation eBay mise en file d’attente…"
        : "Actualisation eBay en cours en arrière-plan…";
      await new Promise((resolve) => window.setTimeout(resolve, 2500));
      const statusResponse = await fetch(
        `/api/shops/listings/refresh?shopId=${encodeURIComponent(shopId)}&jobId=${encodeURIComponent(result.jobId)}`,
        { credentials: "same-origin" },
      );
      if (statusResponse.status === 401) { window.location.replace("/login"); return; }
      const statusResult = await statusResponse.json().catch(() => ({}));
      if (!statusResponse.ok) {
        throw new Error(statusResult.error || `Erreur eBay HTTP ${statusResponse.status}`);
      }
      result = statusResult;
    }
    if (result.status === "failed") {
      throw new Error(result.error || "L’actualisation depuis eBay a échoué.");
    }
    offset = 0;
    await loadListings();
    refreshListingsStatus.classList.add("success");
    refreshListingsStatus.textContent =
      `${result.activeListings} annonce(s) active(s) · ${result.removedStaleListings} ancienne(s) entrée(s) retirée(s).`;
  } catch (error) {
    refreshListingsStatus.textContent = error.message;
  } finally {
    refreshListings.disabled = false;
  }
}

async function synchronizePriceAndStock(itemIds = null) {
  const selected = Array.isArray(itemIds);
  if (selected && itemIds.length === 0) return;
  syncAllListings.disabled = true;
  if (syncSelectedListings) syncSelectedListings.disabled = true;
  refreshListings.disabled = true;
  refreshListingsStatus.classList.remove("success");
  refreshListingsStatus.textContent = selected
    ? `Synchronisation de ${itemIds.length} annonce(s)…`
    : "Synchronisation de toutes les annonces suivies…";
  try {
    const body = selected ? { shopId, itemIds } : { shopId, all: true };
    if (forceSupplierScrape?.checked) body.forceScrape = true;
    const response = await fetch("/api/shops/listings/sync", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (response.status === 401) { window.location.replace("/login"); return; }
    let result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(result.error || `Erreur eBay HTTP ${response.status}`);
    WorkspaceSyncStatus.trackStarted(shopId, { ...result, type: "price_stock" });
    result = await WorkspaceSyncStatus.waitForCompletion(shopId, result.jobId);
    if (result.status === "failed") throw new Error(result.error || "La synchronisation a échoué.");
    await loadListings();
    refreshListingsStatus.classList.add("success");
    const checkedCount = Math.max(
      Number(result.requestedCount) || 0,
      Number(result.progress?.total) || 0,
      Number(result.eligibleCount) || 0,
    );
    const excludedCount = Math.max(
      0,
      Number(result.excludedCount) || checkedCount - (Number(result.eligibleCount) || 0),
    );
    const scope = excludedCount
      ? `${checkedCount} contrôlée(s) · ${result.eligibleCount} éligible(s) · ${excludedCount} exclue(s)`
      : `${checkedCount} contrôlée(s)`;
    const outcome = result.updatedCount
      ? `${result.updatedCount} annonce(s) mise(s) à jour · ${scope}.`
      : `Aucun écart de prix ou stock · ${scope}.`;
    const warningCount = Array.isArray(result.warnings) ? result.warnings.length : 0;
    refreshListingsStatus.textContent = warningCount
      ? `${outcome} ${warningCount} avertissement(s).`
      : outcome;
  } catch (error) {
    refreshListingsStatus.textContent = error.message;
  } finally {
    applyGlobalSyncStatus(WorkspaceSyncStatus.get(shopId));
  }
}

function applyGlobalSyncStatus(state) {
  const busy = Boolean(state?.inProgress);
  syncAllListings.disabled = busy;
  refreshListings.disabled = busy;
  if (forceSupplierScrape) forceSupplierScrape.disabled = busy;
  if (syncSelectedListings) syncSelectedListings.disabled = busy || selectedItems.size === 0;
  if (!busy) return;
  const progress = state.progress?.total
    ? ` · ${state.progress.done}/${state.progress.total}`
    : "";
  refreshListingsStatus.classList.remove("success");
  refreshListingsStatus.textContent = state.status === "queued"
    ? "Synchronisation mise en file d’attente…"
    : `Synchronisation en cours en arrière-plan${progress}…`;
}

for (const tab of tabs) tab.addEventListener("click", () => {
  if (listingsLoading) return;
  selectListingTab(tab.dataset.filter, { updateHash: true });
  saveListingFilters();
  loadListings();
});
window.addEventListener("hashchange", () => {
  if (!applyListingHash()) return;
  saveListingFilters();
  loadListings();
});
for (const header of sortableHeaders) {
  header.querySelector(".listing-sort")?.addEventListener("click", () => {
    const by = header.dataset.sortKey;
    listingSort = {
      by,
      direction: listingSort.by === by && listingSort.direction === "asc" ? "desc" : "asc",
    };
    offset = 0;
    updateSortHeaders();
    saveListingFilters();
    loadListings();
  });
}
search.addEventListener("input", () => { clearListingDeepLink(); clearTimeout(debounceTimer); debounceTimer = setTimeout(() => { offset = 0; resetListingSelection(); loadListings(); }, 300); });
search.addEventListener("paste", (event) => {
  const raw = event.clipboardData?.getData("text") || "";
  const values = splitListingIdentifiers(raw);
  if (!shouldConvertPastedIdentifiers(raw, values)) return;
  event.preventDefault();
  addIdentifierTags(values).catch((error) => {
    count.textContent = error instanceof Error ? error.message : String(error);
  });
});
search.addEventListener("keydown", (event) => {
  const value = search.value.trim();
  if (event.key === "Backspace" && !value && identifierTags.length) {
    event.preventDefault();
    removeIdentifierTag(identifierTags[identifierTags.length - 1].key);
    return;
  }
  if (!["Enter", ",", ";"].includes(event.key) || !value || !/\d/.test(value)) return;
  event.preventDefault();
  addIdentifierTags(splitListingIdentifiers(value)).catch((error) => {
    count.textContent = error instanceof Error ? error.message : String(error);
  });
});
marketplace.addEventListener("change", () => { offset = 0; resetListingSelection(); saveListingFilters(); loadListings(); });
supplier.addEventListener("change", () => { offset = 0; resetListingSelection(); saveListingFilters(); loadListings(); });
availability.addEventListener("change", () => { offset = 0; resetListingSelection(); saveListingFilters(); loadListings(); });
stockStrategy.addEventListener("change", () => { offset = 0; resetListingSelection(); saveListingFilters(); loadListings(); });
showAllListings.addEventListener("click", () => {
  clearListingDeepLink();
  clearIdentifierTags();
  search.value = "";
  supplier.value = "";
  availability.value = "all";
  stockStrategy.value = "";
  marketplace.value = "";
  activeFilter = "all";
  offset = 0;
  resetListingSelection();
  for (const tab of tabs) tab.setAttribute("aria-selected", String(tab.dataset.filter === "all"));
  saveListingFilters();
  loadListings();
});
previous.addEventListener("click", () => {
  if (listingsLoading || pageSize === "all") return;
  offset = Math.max(0, offset - Number(pageSize));
  loadListings();
});
next.addEventListener("click", () => {
  if (listingsLoading || pageSize === "all") return;
  offset += Number(pageSize);
  loadListings();
});
pageSizeSelect.addEventListener("change", () => {
  if (listingsLoading) return;
  pageSize = pageSizeSelect.value === "all" ? "all" : Number(pageSizeSelect.value);
  offset = 0;
  saveListingFilters();
  loadListings();
});
pageNumberSelect.addEventListener("change", () => {
  if (listingsLoading || pageSize === "all") return;
  const page = Math.max(1, Number(pageNumberSelect.value) || 1);
  offset = (page - 1) * Number(pageSize);
  loadListings();
});
refreshListings.addEventListener("click", refreshListingsFromEbay);
syncAllListings.addEventListener("click", () => synchronizePriceAndStock());
syncSelectedListings.addEventListener("click", () => synchronizePriceAndStock([...selectedItems]));
selectAllListings.addEventListener("change", async () => {
  if (!selectAllListings.checked) {
    selectedItems.clear();
    matchingItemIds = [];
    for (const input of rows.querySelectorAll(".selection input")) input.checked = false;
    hideBulkMarkupEditor();
    updateBulkSelection();
    return;
  }
  const ids = await fetchMatchingIds();
  selectedItems.clear();
  for (const itemId of ids) selectedItems.add(itemId);
  for (const input of rows.querySelectorAll(".selection input:not(:disabled)")) {
    input.checked = selectedItems.has(input.dataset.itemId);
  }
  hideBulkMarkupEditor();
  updateBulkSelection();
});
openBulkMarkup.addEventListener("click", showBulkMarkupEditor);
if (clearBulkSelection) {
  clearBulkSelection.addEventListener("click", clearListingBulkSelection);
}
if (applyBulkManagedPrice) {
  applyBulkManagedPrice.addEventListener("click", () => {
    const ids = [...selectedItems];
    if (!ids.length) return;
    submitMarkup(ids, { managed: true });
  });
}
if (applyBulkStockMode) {
  applyBulkStockMode.addEventListener("click", async () => {
    applyBulkStockMode.disabled = true;
    try {
      await updateStockMode([...selectedItems], bulkStockMode.value);
      clearListingBulkSelection();
    } catch (error) {
      window.alert(error.message);
    } finally {
      applyBulkStockMode.disabled = selectedItems.size === 0;
    }
  });
}
cancelBulkMarkup.addEventListener("click", hideBulkMarkupEditor);
markupUndoButton.addEventListener("click", undoMarkup);
openBulkRemoval.addEventListener("click", showBulkRemovalConfirmation);
confirmBulkRemoval.addEventListener("click", removeSelectedListings);
candidateSelect.addEventListener("change", () => { confirmAssociation.disabled = !candidateSelect.value; });
candidateSearch.addEventListener("input", () => {
  clearTimeout(candidateDebounce);
  candidateDebounce = setTimeout(loadCandidates, 300);
});
confirmAssociation.addEventListener("click", saveAssociation);
ignoreListingButton.addEventListener("click", () => {
  if (window.confirm("Ignore this listing? It will remain visible and receive no automatic updates.")) {
    runListingAction("ignore");
  }
});
restoreListingButton.addEventListener("click", () => runListingAction("unignore"));
pauseListingButton.addEventListener("click", () => runListingAction("pause"));
resumeListingButton.addEventListener("click", () => runListingAction("resume"));
saveWarranty.addEventListener("click", saveListingWarranty);
restockAlertEnabled.addEventListener("change", saveRestockAlert);
saveStockMode.addEventListener("click", saveDetailStockMode);
changeSourceButton.addEventListener("click", startSourceChange);
cancelSourceChange.addEventListener("click", stopSourceChange);
linkedSourceUrl.addEventListener("input", () => {
  saveSourceUrl.disabled = linkedSourceUrl.disabled || !linkedSourceUrl.value.trim()
    || linkedSourceUrl.value.trim() === selectedListing?.source?.sourceUrl;
});
saveSourceUrl.addEventListener("click", saveLinkedSourceUrl);
closeDetail.addEventListener("click", hideListingDetail);
backdrop.addEventListener("click", hideListingDetail);
document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape") return;
  if (activeEditor) {
    closeActiveEditor();
    return;
  }
  if (!bulkMarkupEditor.hidden) {
    hideBulkMarkupEditor();
    return;
  }
  if (selectedListing) hideListingDetail();
});
logout.addEventListener("click", async () => { await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" }); window.location.replace("/login"); });
document.addEventListener("workspace:sync-status", (event) => {
  if (Number(event.detail?.shopId) === shopId) applyGlobalSyncStatus(event.detail);
});
applyGlobalSyncStatus(WorkspaceSyncStatus.get(shopId));
restoreListingFilters();
applyListingDeepLink();
applyListingHash();
updateSortHeaders();
loadListings();
