const shopId = Number(document.body.dataset.shopId);
const shopName = document.body.dataset.shopName?.trim();
const shopLabel = `Shop #${shopId}${shopName ? ` · ${shopName}` : ""}`;
const status = document.querySelector("#aspectPageStatus");
const metricRows = document.querySelector("#aspectMetricRows");
const issueRows = document.querySelector("#aspectIssueRows");
const empty = document.querySelector("#aspectMetricEmpty");
const globalRate = document.querySelector("#aspectGlobalRate");
const marketplaceSummary = document.querySelector("#aspectMarketplaceSummary");
const issues = document.querySelector("#aspectIssues");
const issuesSummary = issues.querySelector("summary");
const explorer = document.querySelector("#aspectExplorer");
const explorerSummary = document.querySelector("#aspectExplorerSummary");
const search = document.querySelector("#aspectSearch");
const marketplace = document.querySelector("#aspectMarketplace");
const filterCount = document.querySelector("#aspectFilterCount");
const refresh = document.querySelector("#refreshAspects");
let metrics = [];

function percent(value) {
  return new Intl.NumberFormat(undefined, { style: "percent", maximumFractionDigits: 1 }).format(value || 0);
}

function marketplaceLabel(value) {
  return String(value || "").replace("EBAY_", "eBay ") || "Toutes";
}

function categoryLabel(metric) {
  const id = String(metric.categoryId || "").trim();
  const name = String(metric.categoryName || "").trim();
  return name ? `${name} (${id})` : id;
}

function appendMetricRow(parent, metric) {
  const row = document.createElement("tr");
  for (const value of [marketplaceLabel(metric.marketplaceId), categoryLabel(metric), metric.concept, `${metric.resolved}/${metric.attempts} · ${percent(metric.transmissionRate)}`]) {
    const cell = document.createElement("td");
    cell.textContent = value;
    row.append(cell);
  }
  parent.append(row);
}

function renderExplorer() {
  const term = search.value.trim().toLocaleLowerCase();
  const selectedMarketplace = marketplace.value;
  const filtered = metrics.filter((metric) => {
    if (selectedMarketplace && metric.marketplaceId !== selectedMarketplace) return false;
    return !term || `${metric.categoryName || ""} ${metric.categoryId} ${metric.concept}`.toLocaleLowerCase().includes(term);
  });
  metricRows.replaceChildren();
  for (const metric of filtered) appendMetricRow(metricRows, metric);
  filterCount.textContent = `${filtered.length} correspondance(s) affichée(s)`;
}

function render(values, periodDays) {
  metrics = values || [];
  empty.hidden = metrics.length !== 0;
  explorer.hidden = metrics.length === 0;
  marketplaceSummary.replaceChildren();
  issueRows.replaceChildren();
  marketplace.replaceChildren(new Option("Toutes les marketplaces", ""));
  const totals = new Map();
  let attempts = 0;
  let resolved = 0;
  for (const metric of metrics) {
    attempts += metric.attempts;
    resolved += metric.resolved;
    const current = totals.get(metric.marketplaceId) || { attempts: 0, resolved: 0, concepts: 0 };
    current.attempts += metric.attempts;
    current.resolved += metric.resolved;
    current.concepts += 1;
    totals.set(metric.marketplaceId, current);
  }
  globalRate.textContent = attempts ? `${percent(resolved / attempts)} transmis` : "—";
  globalRate.title = attempts ? `${resolved} transmissions réussies sur ${attempts}` : "";
  for (const [marketplaceId, total] of [...totals].sort()) {
    const card = document.createElement("button");
    card.type = "button";
    card.className = "aspect-marketplace-card";
    card.dataset.localAction = "true";
    const label = document.createElement("strong");
    label.textContent = marketplaceLabel(marketplaceId);
    const value = document.createElement("span");
    value.textContent = `${percent(total.resolved / total.attempts)} · ${total.concepts} concepts`;
    card.append(label, value);
    card.addEventListener("click", () => {
      marketplace.value = marketplaceId;
      explorer.open = true;
      renderExplorer();
    });
    marketplaceSummary.append(card);
    marketplace.append(new Option(marketplaceLabel(marketplaceId), marketplaceId));
  }
  const anomalies = metrics
    .filter((metric) => metric.resolved < metric.attempts)
    .sort((left, right) => (right.attempts - right.resolved) - (left.attempts - left.resolved));
  for (const metric of anomalies.slice(0, 10)) appendMetricRow(issueRows, metric);
  issues.hidden = anomalies.length === 0;
  issuesSummary.textContent = `À surveiller · ${anomalies.length} anomalie(s)`;
  explorerSummary.textContent = `Explorer les ${metrics.length} correspondances détaillées`;
  status.textContent = `${metrics.length} correspondance(s) · ${periodDays} derniers jours · ${shopLabel}`;
  renderExplorer();
}

async function loadAspects() {
  refresh.disabled = true;
  status.textContent = "Chargement des métriques…";
  const response = await fetch("/api/shops/aspects", {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ shopId }),
  });
  if (response.status === 401) { window.location.replace("/login"); return; }
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    status.textContent = payload.error || "Impossible de charger les aspects eBay.";
    refresh.disabled = false;
    return;
  }
  render(payload.aspectResolutionMetrics || [], payload.periodDays || 30);
  refresh.disabled = false;
}

search.addEventListener("input", renderExplorer);
marketplace.addEventListener("change", renderExplorer);
refresh.addEventListener("click", loadAspects);
document.querySelector("#logoutButton").addEventListener("click", async () => {
  await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" });
  window.location.replace("/login");
});
loadAspects();
