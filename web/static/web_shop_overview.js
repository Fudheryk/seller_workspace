const shopId = Number(document.body.dataset.shopId);
const shopName = document.body.dataset.shopName?.trim();
const shopLabel = `Shop #${shopId}${shopName ? ` · ${shopName}` : ""}`;

function healthRow(label, value) {
  const wrapper = document.createElement("div"); const term = document.createElement("dt"); const detail = document.createElement("dd");
  term.textContent = label; detail.textContent = value; wrapper.append(term, detail); return wrapper;
}

function renderSupplierAvailability(values) {
  const container = document.querySelector("#supplierAvailability");
  container.replaceChildren();
  if (!values.length) {
    container.textContent = "No supplier product attached yet.";
    container.classList.add("empty");
    return;
  }
  container.classList.remove("empty");
  for (const supplier of values) {
    const row = document.createElement("div");
    row.className = "supplier-availability-row";
    const header = document.createElement("div");
    const host = document.createElement("strong");
    const result = document.createElement("span");
    const track = document.createElement("div");
    const fill = document.createElement("span");
    const rate = Number(supplier.availabilityRate || 0);
    host.textContent = supplier.supplierHost;
    result.textContent = `${supplier.availableProducts}/${supplier.totalProducts} · ${rate.toLocaleString(undefined, { maximumFractionDigits: 1 })}%`;
    track.className = "supplier-availability-track";
    track.setAttribute("role", "progressbar");
    track.setAttribute("aria-label", `${supplier.supplierHost} availability`);
    track.setAttribute("aria-valuemin", "0");
    track.setAttribute("aria-valuemax", "100");
    track.setAttribute("aria-valuenow", String(rate));
    fill.style.width = `${Math.max(0, Math.min(100, rate))}%`;
    header.append(host, result);
    track.append(fill);
    row.append(header, track);
    container.append(row);
  }
}

function money(value, currency) {
  if (value === null || value === undefined || value === "") return "—";
  return new Intl.NumberFormat(undefined, {
    style: "currency", currency: currency || "GBP", currencyDisplay: "narrowSymbol", minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(Number(value));
}

function limitProgress(label, used, maximum, formatter) {
  const wrapper = document.createElement("div");
  wrapper.className = "selling-limit-metric";
  const headline = document.createElement("strong");
  const detail = document.createElement("span");
  const track = document.createElement("div");
  const fill = document.createElement("span");
  const numericUsed = Number(used);
  const numericMaximum = Number(maximum);
  const rate = numericMaximum > 0 ? Math.max(0, Math.min(100, numericUsed / numericMaximum * 100)) : 0;
  headline.textContent = label;
  detail.textContent = `${formatter(used)} / ${formatter(maximum)}`;
  track.className = "selling-limit-track";
  track.setAttribute("role", "progressbar");
  track.setAttribute("aria-valuemin", "0");
  track.setAttribute("aria-valuemax", String(maximum ?? 0));
  track.setAttribute("aria-valuenow", String(used ?? 0));
  fill.style.width = `${rate}%`;
  if (rate >= 90) fill.dataset.level = "danger";
  else if (rate >= 75) fill.dataset.level = "warning";
  track.append(fill);
  wrapper.append(headline, track, detail);
  return wrapper;
}

function renderSellingLimit(limit) {
  const container = document.querySelector("#sellingLimitOverview");
  container.replaceChildren();
  if (!limit?.ebayLimit?.amount) {
    const empty = document.createElement("p");
    empty.className = "muted-copy";
    empty.textContent = limit?.ebayLimit?.lastError || "Selling limits have not been retrieved yet.";
    container.append(empty);
    return;
  }
  const currency = limit.currency || limit.ebayLimit.currency || "GBP";
  const usage = limit.usage || {};
  const quantityUsed = usage.quantityUsed;
  const quantityLimit = limit.ebayLimit.quantity;
  if (quantityUsed !== null && quantityUsed !== undefined && quantityLimit !== null && quantityLimit !== undefined) {
    const quantityRemaining = document.createElement("p");
    quantityRemaining.className = "selling-limit-remaining";
    quantityRemaining.textContent = `${Number(usage.quantityRemaining).toLocaleString()} additional items`;
    container.append(quantityRemaining, limitProgress(
      "Items listed and sold", quantityUsed, quantityLimit,
      (value) => Number(value).toLocaleString()
    ));
  }
  if (usage.amountUsed !== null && usage.amountUsed !== undefined) {
    const amountRemaining = document.createElement("p");
    amountRemaining.className = "selling-limit-remaining";
    amountRemaining.textContent = `${money(usage.amountRemaining, currency)} remaining`;
    container.append(amountRemaining, limitProgress(
      "Listed and sold", usage.amountUsed, limit.ebayLimit.amount,
      (value) => money(value, currency)
    ));
  } else {
    const pending = document.createElement("p");
    pending.className = "muted-copy";
    pending.textContent = usage.lastError || "Actual monthly usage is being retrieved from eBay.";
    container.append(pending);
  }
}

async function refreshSellingLimitOverview(force = false) {
  const button = document.querySelector("#refreshSellingLimitOverview");
  button.disabled = true;
  button.classList.add("is-loading");
  try {
    const response = await fetch("/api/shops/settings/selling-limit/refresh", {
      method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ shopId, force }),
    });
    const payload = await response.json().catch(() => ({}));
    if (response.ok) renderSellingLimit(payload.sellingLimit);
  } catch { /* The overview keeps the last persisted eBay values. */ }
  finally {
    button.disabled = false;
    button.classList.remove("is-loading");
  }
}

function channelLabel(value) {
  const labels = {
    api: "API",
    api_pending_oauth: "API pending",
    connected_csv: "API read-only",
    api_read_only: "API read-only",
    manual_csv: "Manual CSV",
  };
  return labels[value] || String(value || "Unknown").replaceAll("_", " ");
}

async function loadSystemHealthMetric() {
  const card = document.querySelector("#systemHealthMetricCard");
  const score = document.querySelector("#systemHealthMetric");
  const detail = document.querySelector("#systemHealthMetricDetail");
  try {
  const response = await fetch("/api/shops/system/health", { credentials: "same-origin" });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.error || "Health indisponible");
    score.textContent = `${payload.score}/100`;
    detail.textContent = payload.issueCount
      ? `${payload.issueCount} anomalie${payload.issueCount > 1 ? "s" : ""} active${payload.issueCount > 1 ? "s" : ""}`
      : "Aucune anomalie active";
    card.dataset.level = payload.status;
  } catch {
    score.textContent = "—";
    detail.textContent = "Health indisponible";
    card.dataset.level = "critical";
  }
}

function recentListingUrl(product) {
  const itemId = String(product.ebayId || "").trim();
  const value = itemId || String(product.reference || "").trim();
  const parameters = new URLSearchParams({ search: value, from: "overview" });
  return `/shops/${encodeURIComponent(shopId)}/listings?${parameters.toString()}`;
}

function renderRecentProducts(values) {
  const container = document.querySelector("#recentProducts");
  container.replaceChildren();
  for (const product of values.slice(0, 6)) {
    const row = document.createElement("a");
    row.className = "recent-product";
    row.href = recentListingUrl(product);

    const identity = document.createElement("span");
    identity.className = "recent-product-identity";
    const title = document.createElement("strong");
    title.textContent = product.title || product.reference || `Item ${product.ebayId}`;
    const identifiers = document.createElement("small");
    identifiers.textContent = [
      product.ebayId ? `Item ${product.ebayId}` : "",
      product.reference || "",
    ].filter(Boolean).join(" · ");
    identity.append(title, identifiers);

    const market = document.createElement("span");
    market.textContent = product.marketplaceId
      ? product.marketplaceId.replace("EBAY_", "eBay ")
      : "Marketplace pending";
    const mode = document.createElement("span");
    mode.textContent = product.stockMode || "No stock rule";
    const arrow = document.createElement("span");
    arrow.className = "recent-product-arrow";
    arrow.setAttribute("aria-hidden", "true");
    arrow.textContent = "→";
    row.setAttribute("aria-label", `View ${title.textContent} in Listings`);
    row.append(identity, market, mode, arrow);
    container.append(row);
  }
  if (!values.length) container.textContent = "No tracked product yet.";
}

async function loadOverview() {
  const response = await fetch("/api/shops/overview", { method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ shopId }) });
  if (response.status === 401) { window.location.replace("/login"); return; }
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) { const error = document.querySelector("#overviewError"); error.textContent = payload.error || "Unable to load shop."; error.hidden = false; return; }
  document.querySelector("#overviewSubtitle").textContent = shopLabel;
  document.querySelector("#channelBadge").textContent = channelLabel(payload.updateChannel);
  document.querySelector("#listingMetric").textContent = payload.counts.discoveredListings;
  document.querySelector("#reviewMetric").textContent = payload.counts.reviewOpen;
  document.querySelector("#untrackedMetric").textContent = payload.counts.discoveredListingsUntracked;
  document.querySelector("#conflictMetric").textContent = payload.counts.discoveredListingsConflicts;
  const health = document.querySelector("#shopHealth");
  health.append(
    healthRow("eBay account", payload.ebay.connected ? "Connected" : "Not connected"),
    healthRow("API updates", payload.ebay.apiEnabled ? "Enabled" : "Disabled"),
    healthRow("Automatic price/stock", payload.ebay.automaticPriceStockEnabled ? "Enabled" : "Disabled"),
    healthRow("Last sync state", payload.ebay.automaticSyncStatus.replaceAll("_", " ")),
    healthRow("Creation channel", payload.productCreationChannel.replaceAll("_", " ")),
    healthRow("CSV export", payload.csvExportAvailable ? "Available" : "Unavailable"),
  );
  renderSupplierAvailability(payload.supplierAvailability || []);
  renderSellingLimit(payload.sellingLimit);
  renderRecentProducts(payload.products || []);
  refreshSellingLimitOverview(false);
}
document.querySelector("#refreshSellingLimitOverview").addEventListener("click", () => refreshSellingLimitOverview(true));
window.setInterval(() => refreshSellingLimitOverview(false), 60 * 60 * 1000);
document.querySelector("#logoutButton").addEventListener("click", async () => { await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" }); window.location.replace("/login"); });
loadOverview();
loadSystemHealthMetric();
