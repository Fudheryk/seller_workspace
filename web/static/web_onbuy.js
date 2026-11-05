(() => {
  const shopId = Number(document.body.dataset.shopId);
  const connection = document.getElementById("onbuyConnection");
  const table = document.getElementById("onbuyTable");
  const tableCard = document.querySelector(".onbuy-table-card");
  const loading = document.getElementById("onbuyLoading");
  const empty = document.getElementById("onbuyEmpty");
  const feedback = document.getElementById("onbuyFeedback");
  const search = document.getElementById("onbuySearch");
  const status = document.getElementById("onbuyStatus");
  const pageSize = document.getElementById("onbuyPageSize");
  const pageSelect = document.getElementById("onbuyPage");
  const previous = document.getElementById("onbuyPrevious");
  const next = document.getElementById("onbuyNext");
  const range = document.getElementById("onbuyRange");
  const primaryAction = document.getElementById("onbuyPrimaryAction");
  const competitionAction = document.getElementById("onbuyCompetitionAction");
  const tabs = [...document.querySelectorAll(".onbuy-tabs .listing-tab")];
  const state = { view: "catalog", page: 1, total: 0, busy: false, configured: false, selected: new Set() };
  let searchTimer;

  const catalogStatuses = [
    ["all", "All statuses"], ["unverified", "Not checked"], ["confirmed", "Confirmed"],
    ["ambiguous", "Needs review"], ["not_found", "Absent from catalogue"], ["error", "Error"],
  ];
  const offerStatuses = [["all", "All statuses"], ["active", "Active"], ["inactive", "Inactive"], ["pending", "Pending"], ["error", "Error"]];

  function esc(value) {
    return String(value ?? "").replace(/[&<>'"]/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", "'": "&#39;", '"': "&quot;" }[char]));
  }
  function money(value, currency = "GBP") {
    if (value === null || value === undefined || value === "") return "—";
    const number = Number(value);
    return Number.isFinite(number) ? new Intl.NumberFormat("en-GB", { style: "currency", currency }).format(number) : "—";
  }
  function date(value) {
    if (!value) return "Never";
    return new Intl.DateTimeFormat("en-GB", { dateStyle: "medium", timeStyle: "short" }).format(new Date(Number(value) * 1000));
  }
  function total(item, shipping) {
    const left = Number(item); const right = Number(shipping);
    return Number.isFinite(left) && Number.isFinite(right) ? left + right : null;
  }
  function delivery(value, currency = "GBP") {
    if (value === null || value === undefined || value === "") return "Delivery unknown";
    return Number(value) === 0 ? "Free delivery" : `Delivery ${money(value, currency)}`;
  }
  function badge(value, tone = "neutral") { return `<span class="onbuy-status ${tone}">${esc(value)}</span>`; }
  function positionBadge(value, evidence) {
    if (evidence !== "real") return badge("Competition unknown", "neutral");
    if (value === "winning") return badge("Winning position", "success");
    if (value === "competitor_ahead") return badge("Competitor ahead", "warning");
    return badge("Competition unknown", "neutral");
  }

  async function jsonFetch(url, options = {}) {
    const response = await fetch(url, { credentials: "same-origin", ...options });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.error || `HTTP ${response.status}`);
    return payload;
  }

  async function loadConnection() {
    try {
      const payload = await jsonFetch(`/api/shops/${shopId}/marketplaces/onbuy/status`);
      state.configured = Boolean(payload.canRead);
      const tone = payload.canRead ? "success" : "warning";
      const destinations = (payload.destinations || []).map((item) => `${esc(item.label)} · ${item.postalCode ? esc(item.postalCode) : "postcode to configure"}`).join(" · ");
      connection.className = `onbuy-connection-card ${tone}`;
      connection.innerHTML = `<div><strong>${esc(payload.message)}</strong><p>${esc(payload.environment)} · ${esc(payload.marketCode.toUpperCase())} · ${esc(payload.currency)} · writes ${payload.canWrite ? "enabled" : "disabled"}</p></div><div class="onbuy-destinations"><small>Delivery destinations</small><span>${destinations}</span></div>`;
      primaryAction.disabled = !state.configured;
      competitionAction.disabled = !state.configured;
    } catch (error) {
      connection.className = "onbuy-connection-card error";
      connection.innerHTML = `<div><strong>Unable to read OnBuy status</strong><p>${esc(error.message)}</p></div>`;
    }
  }

  function setBusy(value) {
    state.busy = value;
    tableCard.setAttribute("aria-busy", String(value));
    loading.hidden = !value;
    tabs.forEach((tab) => { tab.disabled = value; });
    previous.disabled = value || state.page <= 1;
    next.disabled = value || state.page * Number(pageSize.value) >= state.total;
    pageSelect.disabled = value;
    search.disabled = value;
    status.disabled = value;
    pageSize.disabled = value;
    primaryAction.disabled = value || !state.configured || (state.view === "catalog" && !state.selected.size);
    competitionAction.disabled = value || !state.configured;
  }

  function configureStatuses() {
    const values = state.view === "catalog" ? catalogStatuses : offerStatuses;
    status.replaceChildren(...values.map(([value, label]) => {
      const option = document.createElement("option"); option.value = value; option.textContent = label; return option;
    }));
  }

  async function load() {
    if (state.busy) return;
    setBusy(true); feedback.textContent = ""; empty.hidden = true;
    const query = new URLSearchParams({
      page: String(state.page), limit: pageSize.value, search: search.value.trim(), status: status.value,
    });
    try {
      const payload = await jsonFetch(`/api/shops/${shopId}/marketplaces/onbuy/${state.view}?${query}`);
      state.total = Number(payload.total) || 0;
      render(payload.items || []);
      renderPagination();
      if (state.view === "offers" && payload.unmatchedImports) {
        feedback.textContent = `${payload.unmatchedImports} imported offer(s) await a safe product association.`;
      }
    } catch (error) {
      state.total = 0; render([]); renderPagination(); feedback.textContent = error.message;
      feedback.dataset.kind = "error";
    } finally { setBusy(false); }
  }

  function render(items) {
    if (state.view === "catalog") renderCatalog(items); else renderOffers(items);
    empty.hidden = items.length > 0;
  }

  function renderCatalog(items) {
    table.querySelector("thead").innerHTML = `<tr><th><input id="onbuySelectAll" type="checkbox" aria-label="Select all visible products"></th><th>Product</th><th>Identifiers</th><th>Supplier</th><th>OnBuy catalogue</th><th>Our total</th><th>Best known offer</th><th>Position</th><th>Last check</th></tr>`;
    table.querySelector("tbody").innerHTML = items.map((item) => {
      const ownTotal = total(item.ownItemPrice, item.ownShippingPrice);
      const ids = [item.gtin ? `GTIN ${esc(item.gtin)}` : "", item.mpn ? `MPN ${esc(item.mpn)}` : "", item.opc ? `OPC ${esc(item.opc)}` : ""].filter(Boolean).join("<br>") || "—";
      const matchTone = item.catalogStatus === "confirmed" ? "success" : item.catalogStatus === "ambiguous" ? "warning" : "neutral";
      return `<tr><td><input class="onbuy-row-select" type="checkbox" value="${item.productId}" ${state.selected.has(String(item.productId)) ? "checked" : ""}></td><td><a class="onbuy-product-link" href="${esc(item.sourceUrl)}" target="_blank" rel="noopener">${esc(item.title || item.reference)}</a><small>${esc(item.reference)} · #${item.productId}</small></td><td>${ids}<small>${esc(item.identityMethod)}</small></td><td>${money(item.supplierPrice, item.supplierCurrency || "GBP")}<small>${item.supplierAvailable ? "Available signal" : "Unavailable signal"} · quantity not exact</small></td><td>${badge(item.catalogStatus.replaceAll("_", " "), matchTone)}${item.matchMethod ? `<small>${esc(item.matchMethod)}</small>` : ""}</td><td>${money(ownTotal, item.currency)}<small>Item ${money(item.ownItemPrice, item.currency)} · ${delivery(item.ownShippingPrice, item.currency)}</small></td><td>${money(item.leadTotalPrice, item.currency)}<small>Item ${money(item.leadItemPrice, item.currency)} · ${delivery(item.leadShippingPrice, item.currency)} · type unavailable</small></td><td>${positionBadge(item.competitionState, item.competitionEvidence)}<small>Evidence: ${esc(item.competitionEvidence)}</small></td><td>${date(item.competitionCheckedAt || item.catalogCheckedAt)}</td></tr>`;
    }).join("");
    document.getElementById("onbuySelectAll")?.addEventListener("change", (event) => {
      document.querySelectorAll(".onbuy-row-select").forEach((box) => { box.checked = event.target.checked; if (box.checked) state.selected.add(box.value); else state.selected.delete(box.value); });
      setBusy(false);
    });
    document.querySelectorAll(".onbuy-row-select").forEach((box) => box.addEventListener("change", () => {
      if (box.checked) state.selected.add(box.value); else state.selected.delete(box.value); setBusy(false);
    }));
  }

  function renderOffers(items) {
    table.querySelector("thead").innerHTML = `<tr><th>Product</th><th>SKU / OPC</th><th>Price</th><th>Availability</th><th>Publication</th><th>Profitability</th><th>Competition</th><th>Last sync</th></tr>`;
    table.querySelector("tbody").innerHTML = items.map((item) => {
      const ownTotal = total(item.itemPrice, item.shippingPrice);
      const stock = item.quantityReliable ? (item.quantity ?? "—") : (item.available === null ? "Unknown" : item.available ? "Available" : "Unavailable");
      return `<tr><td><a class="onbuy-product-link" href="${esc(item.url)}" target="_blank" rel="noopener">${esc(item.title || item.reference)}</a><small>${esc(item.reference)} · #${item.productId}</small></td><td>${esc(item.sellerSku)}<small>OPC ${esc(item.catalogProductId || "—")}</small></td><td>${money(ownTotal, item.currency)}<small>Item ${money(item.itemPrice, item.currency)} · ${delivery(item.shippingPrice, item.currency)}</small></td><td>${esc(stock)}<small>${item.quantityReliable ? "Exact quantity" : "Availability only"}</small></td><td>${badge(item.publicationStatus, item.publicationStatus === "active" ? "success" : "neutral")}<small>${esc(item.lastErrorMessage || "No current error")}</small></td><td>${badge(item.profitabilityStatus, item.profitabilityStatus === "validated" ? "success" : "warning")}<small>${esc(item.pricing?.reason || "")}</small></td><td>${positionBadge(item.position, item.evidenceState)}<small>${money(item.leadTotalPrice, item.currency)}</small></td><td>${date(item.lastSyncedAt)}</td></tr>`;
    }).join("");
  }

  function renderPagination() {
    const limit = Number(pageSize.value); const pages = Math.max(1, Math.ceil(state.total / limit));
    if (state.page > pages) state.page = pages;
    pageSelect.replaceChildren(...Array.from({ length: pages }, (_, index) => {
      const option = document.createElement("option"); option.value = String(index + 1); option.textContent = `Page ${index + 1} of ${pages}`; option.selected = index + 1 === state.page; return option;
    }));
    const first = state.total ? (state.page - 1) * limit + 1 : 0; const last = Math.min(state.page * limit, state.total);
    range.textContent = `${first}–${last} of ${state.total}`;
    previous.disabled = state.busy || state.page <= 1; next.disabled = state.busy || state.page >= pages;
  }

  async function action(endpoint, body) {
    if (state.busy) return;
    let reload = false;
    setBusy(true); feedback.textContent = "";
    try {
      const payload = await jsonFetch(`/api/shops/${shopId}/marketplaces/onbuy/${endpoint}`, {
        method: "POST", headers: { "Content-Type": "application/json", "X-Requested-With": "XMLHttpRequest" }, body: JSON.stringify(body || {}),
      });
      feedback.dataset.kind = "success";
      feedback.textContent = endpoint === "discover" ? `${payload.requested} product(s) checked.` : `${payload.updated ?? payload.received ?? 0} item(s) updated.`;
      state.selected.clear(); reload = true;
    } catch (error) { feedback.dataset.kind = "error"; feedback.textContent = error.message; }
    finally { setBusy(false); }
    if (reload) await load();
  }

  tabs.forEach((tab) => tab.addEventListener("click", () => {
    if (state.busy || tab.dataset.view === state.view) return;
    state.view = tab.dataset.view; state.page = 1; state.selected.clear();
    tabs.forEach((item) => { const active = item === tab; item.classList.toggle("active", active); item.setAttribute("aria-selected", String(active)); });
    configureStatuses(); primaryAction.textContent = state.view === "catalog" ? "Discover selected" : "Import offers";
    primaryAction.disabled = !state.configured || (state.view === "catalog" && !state.selected.size); load();
  }));
  search.addEventListener("input", () => { window.clearTimeout(searchTimer); searchTimer = window.setTimeout(() => { state.page = 1; load(); }, 300); });
  status.addEventListener("change", () => { state.page = 1; load(); });
  pageSize.addEventListener("change", () => { state.page = 1; load(); });
  pageSelect.addEventListener("change", () => { state.page = Number(pageSelect.value); load(); });
  previous.addEventListener("click", () => { if (state.page > 1) { state.page -= 1; load(); } });
  next.addEventListener("click", () => { if (state.page * Number(pageSize.value) < state.total) { state.page += 1; load(); } });
  primaryAction.addEventListener("click", () => state.view === "catalog" ? action("discover", { productIds: [...state.selected].map(Number) }) : action("import-offers", { limit: 100, offset: 0 }));
  competitionAction.addEventListener("click", () => action("competition", {}));

  configureStatuses();
  Promise.all([loadConnection(), load()]);
})();
