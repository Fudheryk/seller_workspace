const shopId = Number(document.body.dataset.shopId);
const form = document.querySelector("#settingsForm");
const fields = {
  shopName: document.querySelector("#shopName"),
  pricingMode: document.querySelector("#defaultPricingMode"),
  margin: document.querySelector("#defaultMargin"),
  amount: document.querySelector("#defaultAmount"),
  currency: document.querySelector("#currencyCode"),
  quantity: document.querySelector("#defaultQuantity"),
};
const percentFields = document.querySelector("#percentPricingFields");
const amountFields = document.querySelector("#amountPricingFields");
const itemLocations = document.querySelector("#itemLocations");
const itemLocationTabs = document.querySelector("#itemLocationTabs");
const sellingLimitGuard = document.querySelector("#sellingLimitGuard");
const sellingLimitGuardValue = document.querySelector("#sellingLimitGuardValue");
const sellingLimitSummary = document.querySelector("#sellingLimitSummary");
const sellingLimitError = document.querySelector("#sellingLimitError");
let selectedMarketplaceId = null;

const marketplaceNames = {
  EBAY_FR: "France",
  EBAY_DE: "Germany",
  EBAY_GB: "United Kingdom",
  EBAY_US: "United States",
};

function locationSyncStatus(location, configured) {
  if (location.lastError) return "Sync error";
  if (!configured) return "To configure";
  if (!location.lastSyncedAt) return "Configured";
  return `Address synced ${new Intl.DateTimeFormat(undefined, {
    dateStyle: "short",
    timeStyle: "short",
  }).format(new Date(location.lastSyncedAt * 1000))}`;
}

function itemLocationField(label, name, value, required = false) {
  const wrapper = document.createElement("label");
  wrapper.className = `location-field location-field-${name}`;
  wrapper.textContent = label;
  const input = document.createElement("input");
  input.name = name;
  input.value = value || "";
  input.required = required;
  wrapper.append(input);
  return wrapper;
}

function profitField(label, name, value, { step = "0.1", max = null } = {}) {
  const field = itemLocationField(label, name, value, false);
  const input = field.querySelector("input");
  input.type = "number";
  input.min = "0";
  input.step = step;
  if (max !== null) input.max = String(max);
  return field;
}

function selectField(label, name, value, options) {
  const wrapper = document.createElement("label");
  wrapper.className = `location-field location-field-${name}`;
  wrapper.textContent = label;
  const select = document.createElement("select");
  select.name = name;
  for (const [optionValue, optionLabel] of options) {
    const option = document.createElement("option");
    option.value = String(optionValue);
    option.textContent = optionLabel;
    option.selected = String(optionValue) === String(value);
    select.append(option);
  }
  wrapper.append(select);
  return wrapper;
}

function settingsGroup(title, description, children) {
  const group = document.createElement("details");
  group.className = "marketplace-settings-group";
  const summary = document.createElement("summary");
  const heading = document.createElement("strong");
  heading.textContent = title;
  const hint = document.createElement("small");
  hint.textContent = description;
  summary.append(heading, hint);
  const content = document.createElement("div");
  content.className = "marketplace-settings-fields";
  content.append(...children);
  group.append(summary, content);
  return group;
}

function renderItemLocations(locations) {
  const values = locations || [];
  if (!values.some((location) => location.marketplaceId === selectedMarketplaceId)) {
    selectedMarketplaceId = values[0]?.marketplaceId || null;
  }
  itemLocations.replaceChildren();
  itemLocationTabs.replaceChildren();
  for (const location of values) {
    const tab = document.createElement("button");
    tab.type = "button";
    tab.className = "marketplace-tab";
    tab.dataset.localAction = "true";
    tab.dataset.marketplaceId = location.marketplaceId;
    tab.id = `location-tab-${location.marketplaceId}`;
    tab.setAttribute("role", "tab");
    tab.setAttribute("aria-controls", `location-panel-${location.marketplaceId}`);
    tab.setAttribute("aria-selected", String(location.marketplaceId === selectedMarketplaceId));
    const configured = Boolean(location.name && location.addressLine1 && location.city && location.postalCode);
    const tabName = document.createElement("span");
    tabName.textContent = marketplaceNames[location.marketplaceId] || location.marketplaceId;
    const tabStatus = document.createElement("small");
    tabStatus.textContent = locationSyncStatus(location, configured);
    tab.append(tabName, tabStatus);
    tab.addEventListener("click", () => selectMarketplace(location.marketplaceId));
    itemLocationTabs.append(tab);

    const section = document.createElement("fieldset");
    section.className = "marketplace-location";
    section.dataset.marketplaceId = location.marketplaceId;
    section.id = `location-panel-${location.marketplaceId}`;
    section.setAttribute("role", "tabpanel");
    section.setAttribute("aria-labelledby", tab.id);
    section.hidden = location.marketplaceId !== selectedMarketplaceId;
    const title = document.createElement("legend");
    title.textContent = `${marketplaceNames[location.marketplaceId] || location.marketplaceId} · ${location.marketplaceId}`;
    const profit = location.profitCalculation || {};
    const stock = location.stockStrategy || {};
    const profitHint = document.createElement("small");
    profitHint.className = "settings-formula";
    profitHint.textContent = "Managed price = (supplier cost + coefficient × cost + base + fixed fee) / (1 − sale fee − advertising).";
    const locationGroup = settingsGroup("Shipping location", locationSyncStatus(location, configured), [
      itemLocationField("Location name", "name", location.name),
      itemLocationField("Address", "addressLine1", location.addressLine1),
      itemLocationField("Address line 2", "addressLine2", location.addressLine2),
      itemLocationField("City", "city", location.city),
      itemLocationField("State / province", "stateOrProvince", location.stateOrProvince),
      itemLocationField("Postal code", "postalCode", location.postalCode),
      itemLocationField("Country (ISO 2)", "country", location.country),
    ]);
    const profitGroup = settingsGroup("Pricing and fees", "Managed-price formula for this marketplace", [
      profitField("eBay sale fee (%)", "ebayVariableFeeRate", profit.ebayVariableFeeRate, { max: 100 }),
      profitField("Fixed fee per sale", "ebayFixedFee", profit.ebayFixedFee, { step: "0.01" }),
      profitField("Advertising rate (%)", "defaultAdvertisingRate", profit.defaultAdvertisingRate, { max: 100 }),
      profitField("Margin coefficient", "marginCoefficient", profit.marginCoefficient, { step: "0.01", max: 10 }),
      profitField("Margin base", "marginBase", profit.marginBase, { step: "0.01" }),
      profitHint,
    ]);
    const shippingDelay = profitField(
      "Shipping delay (business days)", "shippingDelayBusinessDays",
      stock.shippingDelayBusinessDays ?? 5, { step: "1", max: 30 }
    );
    shippingDelay.querySelector("input").min = "1";
    const stockGroup = settingsGroup(
      "Stock strategy",
      "Default for new listings and predictive Auto-stock settings · business days are Monday to Saturday",
      [
        selectField(
          "Default strategy for new listings",
          "defaultStockMode",
          stock.defaultStockMode || "Suiveur",
          [["Suiveur", "Suiveur · supplier quantity"], ["Toujours", "Toujours · default quantity"], ["Auto", "Auto · predicted restock"]]
        ),
        shippingDelay,
        selectField(
          "Minimum confidence",
          "minimumAutoStockConfidence",
          stock.minimumAutoStockConfidence ?? 8,
          [[2, "2 / 10"], [4, "4 / 10"], [6, "6 / 10"], [8, "8 / 10"], [10, "10 / 10"]]
        ),
      ]
    );
    section.append(title, locationGroup, profitGroup, stockGroup);
    if (location.lastError) {
      const error = document.createElement("small");
      error.className = "form-error";
      error.textContent = location.lastError;
      section.append(error);
    }
    itemLocations.append(section);
  }
  if (!values.length) {
    const empty = document.createElement("p");
    empty.className = "muted-copy";
    empty.textContent = "No eBay marketplace has been discovered for this shop yet.";
    itemLocations.append(empty);
  }
}

function selectMarketplace(marketplaceId) {
  selectedMarketplaceId = marketplaceId;
  for (const tab of itemLocationTabs.querySelectorAll(".marketplace-tab")) {
    tab.setAttribute("aria-selected", String(tab.dataset.marketplaceId === marketplaceId));
  }
  for (const section of itemLocations.querySelectorAll("fieldset[data-marketplace-id]")) {
    section.hidden = section.dataset.marketplaceId !== marketplaceId;
  }
}

function collectItemLocations() {
  return [...itemLocations.querySelectorAll("fieldset[data-marketplace-id]")].map((section) => {
    const value = (name) => section.querySelector(`[name="${name}"]`).value.trim();
    return {
      marketplaceId: section.dataset.marketplaceId,
      name: value("name"),
      addressLine1: value("addressLine1"),
      addressLine2: value("addressLine2"),
      city: value("city"),
      stateOrProvince: value("stateOrProvince"),
      postalCode: value("postalCode"),
      country: value("country").toUpperCase(),
    };
  }).filter((location) => location.name || location.addressLine1 || location.city || location.postalCode);
}

function collectMarketplaceProfitSettings() {
  return [...itemLocations.querySelectorAll("fieldset[data-marketplace-id]")].map((section) => {
    const value = (name) => section.querySelector(`[name="${name}"]`).value.trim();
    return {
      marketplaceId: section.dataset.marketplaceId,
      ebayVariableFeeRate: value("ebayVariableFeeRate"),
      ebayFixedFee: value("ebayFixedFee"),
      defaultAdvertisingRate: value("defaultAdvertisingRate"),
      marginCoefficient: value("marginCoefficient"),
      marginBase: value("marginBase"),
    };
  }).filter((settings) => (
    settings.ebayVariableFeeRate
    || settings.ebayFixedFee
    || settings.defaultAdvertisingRate
  ));
}

function collectMarketplaceStockSettings() {
  return [...itemLocations.querySelectorAll("fieldset[data-marketplace-id]")].map((section) => {
    const value = (name) => section.querySelector(`[name="${name}"]`).value.trim();
    return {
      marketplaceId: section.dataset.marketplaceId,
      shippingDelayBusinessDays: Number(value("shippingDelayBusinessDays")),
      minimumAutoStockConfidence: Number(value("minimumAutoStockConfidence")),
      defaultStockMode: value("defaultStockMode"),
    };
  });
}

function connectionRow(label, value) {
  const row = document.createElement("div");
  const dt = document.createElement("dt");
  const dd = document.createElement("dd");
  dt.textContent = label;
  dd.textContent = value;
  row.append(dt, dd);
  return row;
}

function syncPricingFields() {
  const mode = fields.pricingMode.value;
  percentFields.hidden = mode !== "percent";
  amountFields.hidden = mode !== "amount";
  fields.margin.required = mode === "percent";
  fields.amount.required = mode === "amount";
  document.querySelector("#pricingHint").textContent = {
    percent: "Supplier cost × multiplier. This is not a percentage.",
    amount: "Supplier cost + fixed markup.",
    managed: "Calculated from supplier cost, fees and the target margin below.",
  }[mode];
}

function formatMoney(value, currency = "GBP", maximumFractionDigits = 0) {
  if (value === null || value === undefined || value === "") return "—";
  return new Intl.NumberFormat(undefined, {
    style: "currency", currency, currencyDisplay: "narrowSymbol", maximumFractionDigits,
  }).format(Number(value));
}

function fillSellingLimit(limit) {
  if (!limit) return;
  const currency = limit.currency || "GBP";
  sellingLimitGuard.dataset.currency = currency;
  sellingLimitGuard.min = limit.minimumAmount || "500";
  sellingLimitGuard.max = limit.maximumAmount || "100000";
  sellingLimitGuard.value = limit.guardAmount || "95000";
  sellingLimitGuardValue.textContent = formatMoney(sellingLimitGuard.value, currency);
  const ebay = limit.ebayLimit || {};
  const usage = limit.usage || {};
  const parts = [
    usage.amountUsed !== null && usage.amountUsed !== undefined
      ? `Listed and sold: ${formatMoney(usage.amountUsed, currency, 2)}`
      : `Catalog estimate: ${formatMoney(limit.catalogExposureEstimate, currency, 2)}`,
    `Remaining on eBay: ${formatMoney(usage.amountRemaining, currency, 2)}`,
  ];
  if (ebay.amount) parts.push(`eBay limit: ${formatMoney(ebay.amount, currency, 2)}`);
  if (ebay.quantity !== null && ebay.quantity !== undefined) {
    parts.push(`${usage.quantityUsed ?? "—"}/${ebay.quantity} items used`);
  }
  sellingLimitSummary.textContent = parts.join(" · ");
  const error = ebay.lastError || usage.lastError;
  sellingLimitError.hidden = !error;
  sellingLimitError.textContent = error ? `Last eBay refresh failed: ${error}` : "";
}

function fill(payload) {
  fields.shopName.value = payload.name || "";
  fields.pricingMode.value = payload.defaults.defaultPricingMode || "percent";
  fields.margin.value = payload.defaults.defaultMargin;
  fields.amount.value = payload.defaults.defaultAmount ?? "";
  fields.currency.value = payload.defaults.currencyCode;
  fields.quantity.value = payload.defaults.defaultQuantity;
  fillSellingLimit(payload.sellingLimit);
  renderItemLocations(payload.itemLocations);
  syncPricingFields();
  const target = document.querySelector("#connectionDetails");
  target.replaceChildren(
    connectionRow("Shop", payload.name),
    connectionRow("eBay", payload.connection.connected ? "Connected" : "Not connected"),
    connectionRow("API updates", payload.connection.apiEnabled ? "Enabled" : "Disabled"),
    connectionRow("Marketplaces", payload.connection.marketplaces.join(", ") || "None enabled")
  );
  const connectionStatus = document.querySelector("#connectionStatus");
  connectionStatus.textContent = payload.connection.connected ? "Connected" : "Not connected";
  connectionStatus.dataset.state = payload.connection.connected ? "success" : "warning";
}

async function load() {
  const response = await fetch(`/api/shops/settings?shopId=${shopId}`, { credentials: "same-origin" });
  if (response.status === 401) {
    location.replace("/login");
    return;
  }
  const payload = await response.json();
  if (response.ok) {
    fill(payload);
    refreshSellingLimit(false);
  }
}

async function refreshSellingLimit(force = true) {
  const button = document.querySelector("#refreshSellingLimit");
  button.disabled = true;
  try {
    const response = await fetch("/api/shops/settings/selling-limit/refresh", {
      method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ shopId, force }),
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.error || "Unable to refresh the eBay selling limit.");
    fillSellingLimit(payload.sellingLimit);
  } catch (error) {
    sellingLimitError.textContent = error.message;
    sellingLimitError.hidden = false;
  } finally {
    button.disabled = false;
  }
}

sellingLimitGuard.addEventListener("input", () => {
  sellingLimitGuardValue.textContent = formatMoney(
    sellingLimitGuard.value, sellingLimitGuard.dataset.currency || "GBP"
  );
});
document.querySelector("#refreshSellingLimit").addEventListener("click", () => refreshSellingLimit(true));

fields.pricingMode.addEventListener("change", syncPricingFields);

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  document.querySelector("#settingsError").hidden = true;
  document.querySelector("#settingsSuccess").hidden = true;
  const response = await fetch("/api/shops/settings", {
    method: "PUT",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      shopId,
      name: fields.shopName.value.trim(),
      defaultPricingMode: fields.pricingMode.value,
      defaultMargin: fields.margin.value || "3",
      defaultAmount: fields.amount.value,
      currencyCode: fields.currency.value,
      defaultQuantity: Number(fields.quantity.value),
      sellingLimitGuard: sellingLimitGuard.value,
      sellingLimitCurrency: sellingLimitGuard.dataset.currency || "GBP",
      itemLocations: collectItemLocations(),
      marketplaceProfitSettings: collectMarketplaceProfitSettings(),
      marketplaceStockSettings: collectMarketplaceStockSettings(),
    }),
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = document.querySelector("#settingsError");
    error.textContent = payload.error || "Unable to save settings.";
    error.hidden = false;
    return;
  }
  fill(payload);
  document.querySelector("#settingsSuccess").hidden = false;
});

document.querySelector("#logoutButton").addEventListener("click", async () => {
  await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" });
  location.replace("/login");
});
load();
