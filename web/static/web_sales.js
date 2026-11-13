const salesShop = document.querySelector("#salesShop");
const salesMarketplace = document.querySelector("#salesMarketplace");
const salesMonth = document.querySelector("#salesMonth");
const salesYear = document.querySelector("#salesYear");
const salesRows = document.querySelector("#salesRows");
const salesSummary = document.querySelector("#salesSummary");
const salesStatus = document.querySelector("#salesPageStatus");
const salesMeta = document.querySelector("#salesTableMeta");
const salesEmpty = document.querySelector("#salesEmpty");
const salesError = document.querySelector("#salesError");
const salesPrevious = document.querySelector("#salesPrevious");
const salesNext = document.querySelector("#salesNext");
const salesPagination = document.querySelector("#salesPaginationSummary");
const SALES_PAGE_SIZE = 100;
const SALES_COOKIE = "salesFilters";
const ROUTE_SHOP_ID = Number(document.body.dataset.shopId);
let salesOffset = 0;
let preferredMarketplace = "";
let salesLoading = false;

const monthLabels = [
  "Janvier", "Février", "Mars", "Avril", "Mai", "Juin",
  "Juillet", "Août", "Septembre", "Octobre", "Novembre", "Décembre",
];

function marketplaceLabel(value) {
  const labels = { EBAY_DE: "eBay DE", EBAY_FR: "eBay FR", EBAY_GB: "eBay UK", EBAY_US: "eBay US" };
  return labels[value] || String(value || "").replace("EBAY_", "eBay ") || "—";
}

function ebayHost(marketplaceId) {
  return { EBAY_DE: "www.ebay.de", EBAY_FR: "www.ebay.fr", EBAY_GB: "www.ebay.co.uk", EBAY_US: "www.ebay.com" }[marketplaceId] || "www.ebay.com";
}

function money(value, currency) {
  if (value == null || currency === "—") return "—";
  const number = Number(value);
  if (!Number.isFinite(number)) return "—";
  try {
    return new Intl.NumberFormat("fr-FR", { style: "currency", currency }).format(number);
  } catch {
    return `${number.toLocaleString("fr-FR", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} ${currency}`;
  }
}

function salesDate(row) {
  const parsed = row.creationDate ? new Date(row.creationDate) : null;
  if (parsed && !Number.isNaN(parsed.getTime())) {
    return new Intl.DateTimeFormat("fr-FR", { dateStyle: "medium", timeStyle: "short", timeZone: "UTC" }).format(parsed);
  }
  const fallback = new Date(`${row.utcDay}T00:00:00Z`);
  return Number.isNaN(fallback.getTime()) ? row.utcDay : new Intl.DateTimeFormat("fr-FR", { dateStyle: "medium", timeZone: "UTC" }).format(fallback);
}

function readSalesCookie() {
  const prefix = `${SALES_COOKIE}=`;
  const raw = document.cookie.split("; ").find((row) => row.startsWith(prefix));
  if (!raw) return {};
  try {
    return JSON.parse(decodeURIComponent(raw.slice(prefix.length))) || {};
  } catch {
    return {};
  }
}

function saveSalesFilters() {
  const payload = encodeURIComponent(JSON.stringify({
    shopId: salesShop.value,
    marketplaceId: preferredMarketplace,
    month: Number(salesMonth.value),
    year: Number(salesYear.value),
  }));
  document.cookie = `${SALES_COOKIE}=${payload}; Max-Age=31536000; Path=/; SameSite=Lax`;
}

function fillYears(values, selected) {
  const years = [...new Set(values.map(Number).filter((value) => Number.isInteger(value)))].sort((a, b) => b - a);
  if (!years.includes(Number(selected))) years.push(Number(selected));
  years.sort((a, b) => b - a);
  salesYear.replaceChildren(...years.map((value) => new Option(String(value), String(value))));
  salesYear.value = String(selected);
}

function restoreSalesFilters() {
  const now = new Date();
  const saved = readSalesCookie();
  for (let month = 1; month <= 12; month += 1) salesMonth.append(new Option(monthLabels[month - 1], String(month)));
  const selectedMonth = Number(saved.month);
  salesMonth.value = String(selectedMonth >= 1 && selectedMonth <= 12 ? selectedMonth : now.getMonth() + 1);
  const selectedYear = Number(saved.year);
  const year = selectedYear >= 2000 && selectedYear <= 2100 ? selectedYear : now.getFullYear();
  fillYears([now.getFullYear(), now.getFullYear() - 1, now.getFullYear() - 2], year);
  salesShop.value = String(ROUTE_SHOP_ID);
  preferredMarketplace = typeof saved.marketplaceId === "string" ? saved.marketplaceId : "";
}

function summaryCard(label, value, detail = "") {
  const card = document.createElement("article");
  const caption = document.createElement("span");
  const total = document.createElement("strong");
  const note = document.createElement("small");
  caption.textContent = label;
  total.textContent = value;
  note.textContent = detail;
  card.append(caption, total, note);
  return card;
}

function renderSummary(summary) {
  const cards = [
    summaryCard("Commandes", String(summary.orders || 0), `${summary.lines || 0} ligne(s)`),
    summaryCard("Unités", String(summary.unitsOrdered || 0), `${summary.unitsNet || 0} nette(s)`),
  ];
  for (const total of summary.currencies || []) {
    const refundCoverage = total.refundCoverage || {};
    cards.push(summaryCard(`Total brut · ${total.currency}`, money(total.grossAmount, total.currency), "Avant coupons et remboursements"));
    cards.push(summaryCard(
      `Frais eBay · ${total.currency}`,
      money(total.marketplaceFee, total.currency),
      `${total.feeObservedLines || 0} observée(s) · ${total.feeAbsentZeroLines || 0} sans frais`,
    ));
    cards.push(summaryCard(
      `Frais publicitaires · ${total.currency}`,
      money(total.advertisingFee, total.currency),
      total.advertisingFeeLastDay ? `Relevés jusqu’au ${total.advertisingFeeLastDay}` : "Non collectés",
    ));
    cards.push(summaryCard(
      `Remboursements · ${total.currency}`,
      money(total.refundAmount == null ? "0" : total.refundAmount, total.currency),
      `${refundCoverage.known || 0}/${refundCoverage.total || 0} ligne(s) avec montant explicite`,
    ));
    if ((total.couponUses || 0) > 0) {
      cards.push(summaryCard(
        `Coupons · ${total.currency}`,
        money(total.couponAmount, total.currency),
        `${total.couponUses} utilisation(s)`,
      ));
    }
    cards.push(summaryCard(
      `Total net · ${total.currency}`,
      money(total.netAmount, total.currency),
      total.netComplete ? "Après coupons, remboursements et frais" : "Partiel : certains frais ne sont pas collectés",
    ));
  }
  salesSummary.replaceChildren(...cards);
}

function productCell(row) {
  const cell = document.createElement("td");
  const link = document.createElement("a");
  link.className = "sales-product-link";
  link.href = `/shops/${row.shopId}/listings?search=${encodeURIComponent(row.ebayId)}&from=sales`;
  if (row.imageUrl) {
    const image = document.createElement("img");
    image.src = row.imageUrl;
    image.alt = "";
    image.loading = "lazy";
    link.append(image);
  }
  const identity = document.createElement("span");
  const title = document.createElement("strong");
  const item = document.createElement("small");
  title.textContent = row.title;
  item.textContent = `Item ${row.ebayId}${row.sku ? ` · ${row.sku}` : ""}`;
  identity.append(title, item);
  link.append(identity);
  cell.append(link);
  return cell;
}

function textCell(value, className = "") {
  const cell = document.createElement("td");
  cell.className = className;
  cell.textContent = value;
  return cell;
}

function metricMoneyCell(value, currency, { missing = "Manquant", note = "", title = "" } = {}) {
  const cell = document.createElement("td");
  cell.className = "sales-number";
  cell.title = title;
  const amount = document.createElement("span");
  amount.textContent = value == null ? missing : money(value, currency);
  cell.append(amount);
  if (note) {
    const detail = document.createElement("small");
    detail.textContent = note;
    cell.append(detail);
  }
  return cell;
}

function renderRows(rows) {
  salesRows.replaceChildren();
  const statusLabels = { fulfilled: "Expédiée", paid: "Payée", refunded: "Remboursée", cancelled: "Annulée", pending: "En cours" };
  for (const row of rows) {
    const line = document.createElement("tr");
    const market = document.createElement("td");
    const marketLink = document.createElement("a");
    marketLink.href = `https://${ebayHost(row.marketplaceId)}/itm/${row.ebayId}`;
    marketLink.target = "_blank";
    marketLink.rel = "noopener noreferrer";
    marketLink.textContent = marketplaceLabel(row.marketplaceId);
    market.append(marketLink);
    const order = document.createElement("td");
    const orderId = document.createElement("strong");
    const lineId = document.createElement("small");
    orderId.textContent = row.orderId;
    lineId.textContent = row.lineItemId;
    order.append(orderId, lineId);
    const state = document.createElement("td");
    const badge = document.createElement("span");
    badge.className = `sales-state ${row.status}`;
    badge.textContent = statusLabels[row.status] || row.status;
    state.append(badge);
    line.append(
      textCell(salesDate(row)),
      productCell(row),
      textCell(`Shop #${row.shopId}\n${row.shopName}`, "sales-shop-cell"),
      market,
      order,
      textCell(String(row.quantity), "sales-number"),
      textCell(money(row.amount, row.currency), "sales-number"),
      textCell(row.promotionCount ? money(row.discountAmount, row.currency) : "—", "sales-number"),
      metricMoneyCell(row.marketplaceFee, row.currency, {
        missing: "0,00",
        title: row.marketplaceFeeState === "api_absent_zero"
          ? "Aucun frais eBay indiqué pour cette vente."
          : "Frais eBay observés.",
      }),
      metricMoneyCell(row.advertisingFee, row.currency, {
        missing: "Non relevé",
        note: row.advertisingFeeScope === "listing_day" ? "annonce/jour" : "",
        title: "Dépense publicitaire observée pour cette annonce et cette journée ; eBay ne l’attribue pas à une commande précise.",
      }),
      metricMoneyCell(row.refundAmount, row.currency, {
        missing: "Non synchronisé",
      }),
      textCell(money(row.effectiveAmount, row.currency), "sales-number"),
      state,
    );
    salesRows.append(line);
  }
  salesEmpty.hidden = rows.length !== 0;
}

function renderMarketplaces(payload, requestedMarketplace) {
  const options = [new Option("Toutes les plateformes", "")];
  for (const market of payload.marketplaces || []) {
    options.push(new Option(`${marketplaceLabel(market.marketplaceId)} · ${market.listingCount} listing(s)`, market.marketplaceId));
  }
  salesMarketplace.replaceChildren(...options);
  const valid = [...salesMarketplace.options].some((option) => option.value === requestedMarketplace);
  salesMarketplace.value = valid ? requestedMarketplace : "";
  preferredMarketplace = salesMarketplace.value;
  return valid || !requestedMarketplace;
}

async function loadSales({ preserveOffset = false } = {}) {
  if (salesLoading) return;
  salesLoading = true;
  if (!preserveOffset) salesOffset = 0;
  salesError.hidden = true;
  document.querySelector("#refreshSales").disabled = true;
  const requestedMarketplace = preferredMarketplace;
  const body = {
    shopId: ROUTE_SHOP_ID,
    marketplaceId: requestedMarketplace,
    month: Number(salesMonth.value),
    year: Number(salesYear.value),
    limit: SALES_PAGE_SIZE,
    offset: salesOffset,
  };
  try {
    const response = await fetch("/api/shops/sales", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (response.status === 401) { window.location.replace("/login"); return; }
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.error || "Impossible de charger les ventes.");
    const marketplaceStillValid = renderMarketplaces(payload, requestedMarketplace);
    fillYears(payload.availableYears || [], payload.period.year);
    if (!marketplaceStillValid) {
      saveSalesFilters();
      salesLoading = false;
      await loadSales();
      return;
    }
    renderSummary(payload.summary || {});
    renderRows(payload.rows || []);
    const pagination = payload.pagination || {};
    const start = pagination.total ? pagination.offset + 1 : 0;
    const end = pagination.offset + (payload.rows || []).length;
    salesPagination.textContent = `${start}–${end} sur ${pagination.total || 0}`;
    salesPrevious.disabled = pagination.offset === 0;
    salesNext.disabled = !pagination.hasMore;
    const scope = salesShop.options[salesShop.selectedIndex].textContent;
    const platform = preferredMarketplace ? marketplaceLabel(preferredMarketplace) : "toutes les plateformes";
    salesStatus.textContent = `${monthLabels[payload.period.month - 1]} ${payload.period.year} · ${scope} · ${platform}`;
    salesMeta.textContent = `${payload.summary.orders || 0} commande(s), ${payload.summary.lines || 0} ligne(s) · dates de vente en UTC`;
    saveSalesFilters();
  } catch (failure) {
    salesError.textContent = failure.message;
    salesError.hidden = false;
    salesStatus.textContent = "Impossible de charger les ventes.";
  } finally {
    salesLoading = false;
    document.querySelector("#refreshSales").disabled = false;
  }
}

salesShop.addEventListener("change", () => {
  preferredMarketplace = "";
  saveSalesFilters();
  window.location.assign(`/shops/${Number(salesShop.value)}/sales`);
});
salesMarketplace.addEventListener("change", () => { preferredMarketplace = salesMarketplace.value; saveSalesFilters(); loadSales(); });
salesMonth.addEventListener("change", () => { saveSalesFilters(); loadSales(); });
salesYear.addEventListener("change", () => { saveSalesFilters(); loadSales(); });
salesPrevious.addEventListener("click", () => { salesOffset = Math.max(0, salesOffset - SALES_PAGE_SIZE); loadSales({ preserveOffset: true }); });
salesNext.addEventListener("click", () => { salesOffset += SALES_PAGE_SIZE; loadSales({ preserveOffset: true }); });
document.querySelector("#refreshSales").addEventListener("click", () => loadSales({ preserveOffset: true }));
document.querySelector("#logoutButton").addEventListener("click", async () => {
  await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" });
  window.location.replace("/login");
});

restoreSalesFilters();
loadSales();
