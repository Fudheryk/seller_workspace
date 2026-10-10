const shopId = Number(document.body.dataset.shopId);
const shopName = document.body.dataset.shopName?.trim();
const shopLabel = `Shop #${shopId}${shopName ? ` · ${shopName}` : ""}`;
const statusFilter = document.querySelector("#reviewStatus");
const tabs = [...document.querySelectorAll("[data-severity]")];
const draftSection = document.querySelector("#draftSection");
const draftItems = document.querySelector("#draftItems");
const draftCount = document.querySelector("#draftCount");
const reviewItems = document.querySelector("#reviewItems");
const reviewEmpty = document.querySelector("#reviewEmpty");
const reviewCount = document.querySelector("#reviewCount");
const findingCount = document.querySelector("#findingCount");
const paginationSummary = document.querySelector("#paginationSummary");
const previous = document.querySelector("#previousPage");
const next = document.querySelector("#nextPage");
const detail = document.querySelector("#reviewDetail");
const backdrop = document.querySelector("#reviewDetailBackdrop");
const closeDetail = document.querySelector("#closeReviewDetail");
const missingForm = document.querySelector("#reviewMissingForm");
const missingFeedback = document.querySelector("#reviewMissingFeedback");
const saveCorrections = document.querySelector("#saveReviewCorrections");
const publishButton = document.querySelector("#publishReviewDraft");
const rejectButton = document.querySelector("#rejectReviewDraft");
const pageSize = 50;
let severity = "";
let offset = 0;
let currentDraft = null;

function formatDate(timestamp) {
  return timestamp ? new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(timestamp * 1000) : "—";
}

function text(value) {
  return value == null || value === "" ? "—" : String(value);
}

function money(amount, currency) {
  if (amount == null || amount === "") return "—";
  return currency ? `${amount} ${currency}` : String(amount);
}

function appendDetails(container, details) {
  const entries = details && typeof details === "object" ? Object.entries(details).slice(0, 6) : [];
  if (!entries.length) { container.textContent = "No additional details."; return; }
  const list = document.createElement("dl");
  list.className = "review-details";
  for (const [key, value] of entries) {
    const term = document.createElement("dt");
    const description = document.createElement("dd");
    term.textContent = key;
    description.textContent = typeof value === "object" ? JSON.stringify(value) : String(value);
    list.append(term, description);
  }
  container.append(list);
}

function marketplaceLabel(id) {
  return String(id || "").replace("EBAY_", "eBay ");
}

function draftStatusLabel(draft) {
  if (draft.lastError) return draft.lastError;
  if (!draft.sourceUrl) return "Supplier link missing";
  if (!draft.readyToPublish) return "Required fields incomplete";
  return "Ready to publish";
}

function renderDrafts(drafts) {
  draftItems.replaceChildren();
  draftSection.hidden = drafts.length === 0;
  draftCount.textContent = drafts.length;
  for (const draft of drafts) {
    const card = document.createElement("article");
    card.className = `review-card draft${draft.lastError ? " failed" : draft.readyToPublish ? " ready" : " incomplete"}`;
    const identity = document.createElement("div");
    if (draft.image) {
      const image = document.createElement("img");
      image.className = "review-image";
      image.src = draft.image;
      image.alt = "";
      image.referrerPolicy = "no-referrer";
      identity.append(image);
    }
    const title = document.createElement("h3");
    title.textContent = draft.title;
    const source = document.createElement("p");
    source.textContent = draft.sourceUrl || `Source: ${draft.sourceId}`;
    identity.append(title, source);
    const destination = document.createElement("div");
    destination.className = "review-meta";
    destination.textContent = `${marketplaceLabel(draft.marketplaceId)} · Draft #${draft.listingDraftId}`;
    const state = document.createElement("div");
    state.className = "review-meta";
    const status = document.createElement("p");
    status.className = draft.lastError ? "review-error" : "";
    status.textContent = draftStatusLabel(draft);
    const updated = document.createElement("p");
    updated.textContent = formatDate(draft.updatedAt);
    state.append(status, updated);
    const actions = document.createElement("div");
    actions.className = "review-actions";
    const publish = document.createElement("button");
    publish.className = "primary-button";
    publish.type = "button";
    publish.textContent = "Publish";
    publish.disabled = !draft.readyToPublish;
    publish.addEventListener("click", (event) => {
      event.stopPropagation();
      publishDraft(draft, { fromList: true });
    });
    const relire = document.createElement("button");
    relire.className = "secondary-button";
    relire.type = "button";
    relire.textContent = "Reread";
    relire.addEventListener("click", (event) => {
      event.stopPropagation();
      openReviewDetail(draft.listingDraftId);
    });
    const reject = document.createElement("button");
    reject.className = "danger-button";
    reject.type = "button";
    reject.textContent = "Reject";
    reject.addEventListener("click", (event) => {
      event.stopPropagation();
      rejectDraft(draft.listingDraftId);
    });
    actions.append(publish, relire, reject);
    card.append(identity, destination, state, actions);
    card.addEventListener("click", () => openReviewDetail(draft.listingDraftId));
    draftItems.append(card);
  }
}

function renderFindings(items) {
  reviewItems.replaceChildren();
  reviewEmpty.hidden = items.length !== 0;
  for (const item of items) {
    const card = document.createElement("article");
    card.className = `review-card ${item.severity}`;
    const identity = document.createElement("div");
    const title = document.createElement("h3");
    title.textContent = item.title;
    const kind = document.createElement("p");
    kind.textContent = item.kind.replaceAll("_", " ");
    identity.append(title, kind);
    const meta = document.createElement("div");
    meta.className = "review-meta";
    const marketplace = item.marketplaceId || "All marketplaces";
    meta.textContent = `${marketplaceLabel(marketplace)} · ${item.severity}`;
    const details = document.createElement("div");
    appendDetails(details, item.details);
    card.append(identity, meta, details);
    reviewItems.append(card);
  }
}

async function reviewRequest(path, body) {
  const response = await fetch(path, {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ shopId, ...body }),
  });
  if (response.status === 401) {
    window.location.replace("/login");
    return { ok: false, status: 401, payload: {} };
  }
  const payload = await response.json().catch(() => ({}));
  return { ok: response.ok, status: response.status, payload };
}

function collectMissingAspects() {
  const byName = new Map();
  for (const field of missingForm.querySelectorAll("[data-aspect-name]")) {
    const name = field.dataset.aspectName;
    const value = field.value.trim();
    if (!name || !value) continue;
    byName.set(name, { name, value });
  }
  return [...byName.values()];
}

function fillMissingForm(missing) {
  missingForm.replaceChildren();
  const seen = new Set();
  for (const aspect of missing || []) {
    if (!aspect?.name || seen.has(aspect.name)) continue;
    seen.add(aspect.name);
    const label = document.createElement("label");
    label.textContent = aspect.name;
    const id = `review-aspect-${seen.size}-${aspect.name.replace(/\W+/g, "-")}`;
    label.setAttribute("for", id);
    let field;
    if (aspect.mode === "SELECTION_ONLY" && Array.isArray(aspect.allowedValues) && aspect.allowedValues.length) {
      field = document.createElement("select");
      const blank = document.createElement("option");
      blank.value = "";
      blank.textContent = "Choose an eBay value";
      field.append(blank);
      for (const value of aspect.allowedValues) {
        const option = document.createElement("option");
        option.value = value;
        option.textContent = value;
        field.append(option);
      }
    } else {
      field = document.createElement("input");
      field.type = "text";
      field.maxLength = aspect.maxLength || 65;
      if (aspect.sourceHint) field.placeholder = aspect.sourceHint;
    }
    field.id = id;
    field.dataset.aspectName = aspect.name;
    if (aspect.currentValue) field.value = aspect.currentValue;
    if (aspect.operatorHint) {
      const hint = document.createElement("small");
      hint.className = "muted-copy";
      hint.textContent = aspect.operatorHint;
      missingForm.append(label, field, hint);
    } else {
      missingForm.append(label, field);
    }
  }
}

function renderFilledAspects(aspects) {
  const list = document.querySelector("#reviewFilledAspectList");
  const section = document.querySelector("#reviewFilledAspects");
  list.replaceChildren();
  const filled = Array.isArray(aspects) ? aspects.filter((item) => item.value) : [];
  section.hidden = filled.length === 0;
  for (const aspect of filled) {
    const term = document.createElement("dt");
    const description = document.createElement("dd");
    term.textContent = aspect.name;
    description.textContent = aspect.value;
    list.append(term, description);
  }
}

function renderGallery(images) {
  const gallery = document.querySelector("#reviewGallery");
  gallery.replaceChildren();
  for (const url of images || []) {
    if (typeof url !== "string" || !url) continue;
    const image = document.createElement("img");
    image.src = url;
    image.alt = "";
    image.referrerPolicy = "no-referrer";
    gallery.append(image);
  }
}

function showDetail(draft) {
  currentDraft = draft;
  document.querySelector("#reviewDetailTitle").textContent = text(draft.title);
  document.querySelector("#reviewDetailMarketplace").textContent = marketplaceLabel(draft.marketplaceId);
  document.querySelector("#reviewDetailSource").textContent = text(draft.sourceTitle || draft.sourceId);
  document.querySelector("#reviewDetailCost").textContent = money(draft.sourceCost, draft.sourceCurrency);
  document.querySelector("#reviewDetailPrice").textContent = money(draft.sellingPrice, draft.sellingCurrency);
  document.querySelector("#reviewDetailDescription").textContent = draft.description || "";
  const error = document.querySelector("#reviewDetailError");
  error.hidden = !draft.lastError;
  error.textContent = draft.lastError || "";
  const sourceMissing = document.querySelector("#reviewSourceMissing");
  sourceMissing.hidden = Boolean(draft.sourceUrl);
  const sourceLink = document.querySelector("#reviewSourceLink");
  sourceLink.hidden = !draft.sourceUrl;
  if (draft.sourceUrl) sourceLink.href = draft.sourceUrl;
  renderGallery(draft.images);
  renderFilledAspects(draft.aspects);
  const missing = draft.missingRequiredAspects || [];
  document.querySelector("#reviewMissingAspects").hidden = missing.length === 0;
  fillMissingForm(missing);
  missingFeedback.textContent = "";
  publishButton.disabled = !draft.readyToPublish;
  backdrop.hidden = false;
  detail.setAttribute("aria-hidden", "false");
  document.body.classList.add("detail-open");
  closeDetail.focus();
}

function closeReviewDetail() {
  currentDraft = null;
  backdrop.hidden = true;
  detail.setAttribute("aria-hidden", "true");
  document.body.classList.remove("detail-open");
}

async function openReviewDetail(listingDraftId, payload) {
  if (!payload) {
    const result = await reviewRequest("/api/shops/review/draft", { listingDraftId });
    if (!result.ok) {
      reviewCount.textContent = result.payload.error || "Unable to load this draft.";
      return;
    }
    payload = result.payload.draft;
  }
  showDetail(payload);
}

async function saveReviewCorrections() {
  if (!currentDraft) return;
  const aspects = collectMissingAspects();
  if (!aspects.length) {
    missingFeedback.className = "form-feedback";
    missingFeedback.textContent = "Fill at least one required field.";
    return;
  }
  saveCorrections.disabled = true;
  const result = await reviewRequest("/api/shops/review/draft/correct", {
    listingDraftId: currentDraft.listingDraftId,
    aspects,
  });
  saveCorrections.disabled = false;
  if (!result.ok) {
    missingFeedback.className = "form-feedback";
    missingFeedback.textContent = result.payload.error || "Unable to save corrections.";
    return;
  }
  missingFeedback.className = "form-feedback success";
  missingFeedback.textContent = "Corrections saved.";
  showDetail(result.payload.draft);
  loadReview();
}

async function publishDraft(draft, options = {}) {
  const listingDraftId = draft.listingDraftId;
  const aspects = options.fromList ? undefined : collectMissingAspects();
  publishButton.disabled = true;
  const result = await reviewRequest("/api/shops/review/draft/publish", {
    listingDraftId,
    ...(aspects && aspects.length ? { aspects } : {}),
  });
  publishButton.disabled = false;
  if (result.ok) {
    closeReviewDetail();
    await loadReview();
    reviewCount.textContent = `Published draft #${listingDraftId}.`;
    return;
  }
  if (result.status === 409 && result.payload.missingAspects) {
    const detailResult = await reviewRequest("/api/shops/review/draft", { listingDraftId });
    const formAspects = result.payload.requiredAspects || result.payload.missingAspects;
    const next = detailResult.ok ? detailResult.payload.draft : {
      ...draft,
      lastError: result.payload.error,
      missingRequiredAspects: formAspects,
      readyToPublish: false,
    };
    showDetail(next);
    missingFeedback.className = "form-feedback";
    missingFeedback.textContent = result.payload.error || "Required eBay fields are still missing.";
    await loadReview();
    return;
  }
  const detailResult = await reviewRequest("/api/shops/review/draft", { listingDraftId });
  if (detailResult.ok) showDetail(detailResult.payload.draft);
  else if (currentDraft) {
    document.querySelector("#reviewDetailError").hidden = false;
    document.querySelector("#reviewDetailError").textContent = result.payload.error || "Publication failed.";
  }
  await loadReview();
}

async function rejectDraft(listingDraftId) {
  if (!window.confirm("Reject this internal draft? It will leave the review queue.")) return;
  const result = await reviewRequest("/api/shops/review/draft/reject", { listingDraftId });
  if (!result.ok) {
    reviewCount.textContent = result.payload.error || "Unable to reject this draft.";
    return;
  }
  closeReviewDetail();
  await loadReview();
}

async function loadReview() {
  const body = { shopId, status: statusFilter.value, limit: pageSize, offset };
  if (severity) body.severity = severity;
  const response = await fetch("/api/shops/review", {
    method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  if (response.status === 401) { window.location.replace("/login"); return; }
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) { reviewCount.textContent = payload.error || "Unable to load Review."; return; }
  renderDrafts(payload.drafts || []);
  renderFindings(payload.reviewItems);
  const draftTotal = (payload.drafts || []).length;
  reviewCount.textContent = `${draftTotal + payload.pagination.total} items need your attention · ${shopLabel}`;
  findingCount.textContent = payload.pagination.total;
  const start = payload.pagination.total ? payload.pagination.offset + 1 : 0;
  const end = payload.pagination.offset + payload.reviewItems.length;
  paginationSummary.textContent = `${start}–${end} of ${payload.pagination.total}`;
  previous.disabled = payload.pagination.offset === 0;
  next.disabled = !payload.pagination.hasMore;
}

for (const tab of tabs) tab.addEventListener("click", () => {
  severity = tab.dataset.severity;
  offset = 0;
  for (const current of tabs) current.setAttribute("aria-selected", String(current === tab));
  loadReview();
});
statusFilter.addEventListener("change", () => { offset = 0; loadReview(); });
previous.addEventListener("click", () => { offset = Math.max(0, offset - pageSize); loadReview(); });
next.addEventListener("click", () => { offset += pageSize; loadReview(); });
closeDetail.addEventListener("click", closeReviewDetail);
backdrop.addEventListener("click", closeReviewDetail);
saveCorrections.addEventListener("click", () => { saveReviewCorrections(); });
publishButton.addEventListener("click", () => {
  if (currentDraft) publishDraft(currentDraft);
});
rejectButton.addEventListener("click", () => {
  if (currentDraft) rejectDraft(currentDraft.listingDraftId);
});
document.querySelector("#logoutButton").addEventListener("click", async () => {
  await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" });
  window.location.replace("/login");
});
loadReview();
