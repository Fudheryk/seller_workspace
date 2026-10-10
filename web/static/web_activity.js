const shopId = Number(document.body.dataset.shopId);
const shopName = document.body.dataset.shopName?.trim();
const shopLabel = `Shop #${shopId}${shopName ? ` · ${shopName}` : ""}`;
const items = document.querySelector("#activityItems");
const empty = document.querySelector("#activityEmpty");
const count = document.querySelector("#activityCount");
const summary = document.querySelector("#paginationSummary");
const search = document.querySelector("#activitySearch");
const category = document.querySelector("#activityCategory");
const nature = document.querySelector("#activityNature");
const view = document.querySelector("#activityView");
const previous = document.querySelector("#previousPage");
const next = document.querySelector("#nextPage");
const captchaMetric = document.querySelector("#captchaMetric");
const httpErrorMetric = document.querySelector("#httpErrorMetric");
const unconfirmedMetric = document.querySelector("#unconfirmedMetric");
const syncMetric = document.querySelector("#syncMetric");
const detailDialog = document.querySelector("#activityDetailDialog");
const detailTitle = document.querySelector("#activityDetailTitle");
const detailMeta = document.querySelector("#activityDetailMeta");
const detailContent = document.querySelector("#activityDetailContent");
const pageSize = 25;
let offset = 0;
let timer;
let activeDetailPayload = null;

function marketplaceLabel(value) {
  return String(value || "").replace("EBAY_", "eBay ") || "Toutes";
}


function activityMeta(event) {
  return [marketplaceLabel(event.marketplaceId), event.subjectId, event.source, event.actor]
    .filter((value) => value && value !== "Toutes")
    .join(" · ");
}

function render(payload) {
  items.replaceChildren();
  for (const event of payload.events) {
    const article = document.createElement("article");
    article.className = `activity-event ${event.outcome}`;
    const when = document.createElement("time");
    when.dateTime = new Date(event.createdAt * 1000).toISOString();
    when.textContent = new Intl.DateTimeFormat(undefined, { dateStyle: "short", timeStyle: "short" }).format(event.createdAt * 1000);
    const identity = document.createElement("div");
    identity.className = "activity-identity";
    const outcome = document.createElement("span");
    outcome.className = `activity-outcome ${event.outcome}`;
    outcome.textContent = event.outcome === "error" ? "Erreur" : "Terminé";
    const title = document.createElement("h2");
    title.textContent = event.title;
    const meta = document.createElement("p");
    meta.textContent = activityMeta(event);
    identity.append(outcome, title, meta);
    const change = document.createElement("div");
    change.className = "activity-change";
    const eventSummary = document.createElement("p");
    eventSummary.textContent = event.summary || "Aucun changement détaillé";
    change.append(eventSummary);
    if (event.hasDetails) {
      const details = document.createElement("button");
      details.type = "button";
      details.className = "activity-detail-button";
      details.dataset.localAction = "true";
      details.textContent = "Voir le détail";
      details.addEventListener("click", () => openActivityDetail(event.eventId));
      change.append(details);
    }
    article.append(when, identity, change);
    items.append(article);
  }
  empty.hidden = payload.events.length !== 0;
  count.textContent = view.value === "important"
    ? `${payload.pagination.total} événements essentiels sur ${payload.viewCounts?.all ?? payload.pagination.total} · ${shopLabel}`
    : `${payload.pagination.total} événements · ${shopLabel}`;
  const start = payload.pagination.total ? payload.pagination.offset + 1 : 0;
  summary.textContent = `${start}–${payload.pagination.offset + payload.events.length} sur ${payload.pagination.total}`;
  previous.disabled = payload.pagination.offset === 0;
  next.disabled = !payload.pagination.hasMore;
  captchaMetric.textContent = `CAPTCHA : ${payload.natureCounts?.captcha || 0}`;
  httpErrorMetric.textContent = `Erreurs HTTP : ${payload.natureCounts?.http_error || 0}`;
  unconfirmedMetric.textContent = `Non confirmés : ${payload.natureCounts?.unconfirmed || 0}`;
  syncMetric.textContent = `Synchronisations : ${payload.natureCounts?.sync || 0}`;
  for (const option of nature.options) {
    if (!option.value) continue;
    const baseLabel = option.dataset.baseLabel || option.textContent;
    option.dataset.baseLabel = baseLabel;
    option.textContent = `${baseLabel} (${payload.natureCounts?.[option.value] || 0})`;
  }
}

function renderDetailSection(label, value) {
  if (value === null || value === undefined || (typeof value === "object" && !Object.keys(value).length)) return;
  const section = document.createElement("section");
  const heading = document.createElement("h3");
  heading.textContent = label;
  const pre = document.createElement("pre");
  pre.textContent = JSON.stringify(value, null, 2);
  section.append(heading, pre);
  detailContent.append(section);
}

async function openActivityDetail(eventId) {
  detailContent.replaceChildren();
  detailTitle.textContent = "Chargement…";
  detailMeta.textContent = "";
  detailDialog.showModal();
  const response = await fetch("/api/shops/activity/detail", {
    method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ shopId, eventId }),
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    detailTitle.textContent = "Détail indisponible";
    detailContent.textContent = payload.error || "Impossible de charger cet événement.";
    return;
  }
  const event = payload.event;
  activeDetailPayload = event;
  detailTitle.textContent = event.title;
  detailMeta.textContent = `${new Date(event.createdAt * 1000).toLocaleString()} · ${activityMeta(event)}`;
  renderDetailSection("Avant", event.before);
  renderDetailSection("Après", event.after);
  renderDetailSection("Détails techniques", event.details);
}

async function loadActivity() {
  count.textContent = "Chargement du journal…";
  const body = { shopId, limit: pageSize, offset, search: search.value.trim(), category: category.value, nature: nature.value, view: view.value };
  const response = await fetch("/api/shops/activity", { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (response.status === 401) { window.location.replace("/login"); return; }
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) { count.textContent = payload.error || "Impossible de charger l’audit."; return; }
  render(payload);
}

function resetAndLoad() { offset = 0; loadActivity(); }
search.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(resetAndLoad, 300); });
category.addEventListener("change", resetAndLoad);
nature.addEventListener("change", resetAndLoad);
view.addEventListener("change", resetAndLoad);
previous.addEventListener("click", () => { offset = Math.max(0, offset - pageSize); loadActivity(); });
next.addEventListener("click", () => { offset += pageSize; loadActivity(); });
document.querySelector("#resetActivityFilters").addEventListener("click", () => { search.value = ""; category.value = ""; nature.value = ""; view.value = "important"; resetAndLoad(); });
document.querySelector("#refreshActivity").addEventListener("click", loadActivity);
captchaMetric.addEventListener("click", () => { nature.value = "captcha"; resetAndLoad(); });
httpErrorMetric.addEventListener("click", () => { nature.value = "http_error"; resetAndLoad(); });
unconfirmedMetric.addEventListener("click", () => { nature.value = "unconfirmed"; resetAndLoad(); });
syncMetric.addEventListener("click", () => { nature.value = "sync"; resetAndLoad(); });
document.querySelector("#closeActivityDetail").addEventListener("click", () => detailDialog.close());
document.querySelector("#doneActivityDetail").addEventListener("click", () => detailDialog.close());
document.querySelector("#copyActivityDetail").addEventListener("click", async (event) => {
  if (!activeDetailPayload) return;
  await navigator.clipboard.writeText(JSON.stringify(activeDetailPayload, null, 2));
  event.currentTarget.textContent = "Copié";
  setTimeout(() => { event.currentTarget.textContent = "Copier le JSON"; }, 1200);
});
document.querySelector("#logoutButton").addEventListener("click", async () => { await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" }); window.location.replace("/login"); });
loadActivity();
