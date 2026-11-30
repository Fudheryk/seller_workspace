const shopId = Number(document.body.dataset.shopId);
const stepsNode = document.querySelector("#onboardingSteps");
const progressNode = document.querySelector("#onboardingProgress");
const summaryNode = document.querySelector("#onboardingSummary");
const badgeNode = document.querySelector("#onboardingBadge");
const errorNode = document.querySelector("#onboardingError");
const connectButton = document.querySelector("#connectEbay");
const discoveryButton = document.querySelector("#runDiscovery");
const marketplaceForm = document.querySelector("#defaultMarketplaceForm");
const marketplaceSelect = document.querySelector("#defaultMarketplace");
const marketplaceSubmit = marketplaceForm.querySelector("button");
const configForm = document.querySelector("#marketplaceConfigForm");
const confirmWrites = document.querySelector("#confirmApiWrites");
const activateButton = document.querySelector("#activateApiWrites");
const marketplaceLabels = {
  EBAY_FR: "eBay France",
  EBAY_DE: "eBay Germany",
  EBAY_GB: "eBay United Kingdom",
  EBAY_US: "eBay United States",
};
const businessPolicyUrls = {
  EBAY_FR: "https://www.ebay.fr/sh/str/business-policies",
  EBAY_DE: "https://www.ebay.de/sh/str/business-policies",
  EBAY_GB: "https://www.ebay.co.uk/sh/str/business-policies",
  EBAY_US: "https://www.ebay.com/sh/str/business-policies",
};
let onboarding = null;
let pollTimer = null;
let busy = false;
let waitingForOauth = false;

function showError(message = "") {
  errorNode.textContent = message;
  errorNode.hidden = !message;
}

function setBusy(value) {
  busy = value;
  document.querySelector("#refreshOnboarding").disabled = value;
  renderControls();
}

async function jsonRequest(url, body) {
  const response = await fetch(url, {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (response.status === 401) {
    location.replace("/login");
    throw new Error("Authentication required");
  }
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload.error || `HTTP ${response.status}`);
  return payload;
}

function optionLabel(resource) {
  const suffix = resource.status ? ` · ${resource.status}` : "";
  return `${resource.name} · ${resource.resource_id}${suffix}`;
}

function fillResourceSelect(selector, values, selected) {
  const select = document.querySelector(selector);
  select.replaceChildren();
  if (!values.length) {
    select.append(new Option("Not available on eBay", ""));
    select.disabled = true;
    return;
  }
  for (const resource of values) {
    select.append(new Option(optionLabel(resource), resource.resource_id));
  }
  if (values.some((resource) => resource.resource_id === selected)) select.value = selected;
  select.disabled = busy;
}

function preferredReturnPolicy(values, payer) {
  return values.find((resource) =>
    String(resource.details?.returnShippingCostPayer || "").toUpperCase() === payer
  )?.resource_id || "";
}

function returnPoliciesForPayer(values, payer) {
  const hasPayerMetadata = values.some((resource) => resource.details?.returnShippingCostPayer);
  if (!hasPayerMetadata) return values;
  return values.filter((resource) =>
    String(resource.details?.returnShippingCostPayer || "").toUpperCase() === payer
  );
}

function renderSteps() {
  stepsNode.replaceChildren();
  for (const [index, step] of onboarding.steps.entries()) {
    const item = document.createElement("li");
    item.className = `onboarding-step ${step.state}`;
    item.dataset.stepId = step.id;
    const marker = document.createElement("span");
    marker.className = "onboarding-step-marker";
    marker.textContent = step.state === "complete" ? "✓" : String(index + 1);
    const copy = document.createElement("div");
    const title = document.createElement("strong");
    title.textContent = step.label;
    const detail = document.createElement("p");
    detail.textContent = step.detail;
    copy.append(title, detail);
    item.append(marker, copy);
    stepsNode.append(item);
  }
}

function renderNextAction() {
  const actionForStep = {
    access: null,
    oauth: "connectionAction",
    discovery: "connectionAction",
    marketplace: "marketplaceAction",
    resources: "resourcesAction",
    settings: "settingsAction",
    binding: "bindingAction",
    activation: "activationAction",
  };
  const cards = document.querySelectorAll(".onboarding-action-card");
  cards.forEach((card) => { card.hidden = true; });
  const next = onboarding.steps.find((step) => step.state !== "complete");
  const target = next ? actionForStep[next.id] : null;
  if (target) document.querySelector(`#${target}`).hidden = false;
  document.querySelector("#openOverview").hidden = !onboarding.complete;
}

function renderMarketplace() {
  marketplaceSelect.replaceChildren();
  const values = onboarding.availableMarketplaceIds || [];
  if (!values.length) {
    marketplaceSelect.append(new Option("Connect eBay first", ""));
    marketplaceSelect.disabled = true;
    marketplaceSubmit.disabled = true;
    return;
  }
  for (const id of values) {
    marketplaceSelect.append(new Option(`${marketplaceLabels[id] || id} · ${id}`, id));
  }
  marketplaceSelect.value = onboarding.defaultMarketplaceId || onboarding.marketplaceId || values[0];
  marketplaceSelect.disabled = busy;
  marketplaceSubmit.disabled = busy;
}

function renderResources() {
  const resources = onboarding.resources || {};
  const missing = resources.missing || [];
  const policyMissing = missing.some((value) => value.endsWith("_policy"));
  const locationMissing = missing.includes("enabled_inventory_location");
  const requiredActions = resources.actionsRequired || [];
  const guidance = [];
  if (policyMissing) {
    guidance.push(requiredActions[0]
      || `Activate Business Policies on eBay and create payment, shipping and return policies for ${onboarding.marketplaceId}.`);
  }
  if (locationMissing) {
    guidance.push("Configure the dispatch address in Workspace settings; the application will create and enable the API inventory location on eBay.");
  }
  document.querySelector("#resourcesMessage").textContent = resources.error
    ? `Unable to read eBay resources: ${resources.error}`
    : missing.length
      ? `Missing: ${missing.join(", ")}. ${guidance.join(" ")}`
      : "All required seller resources are available on eBay.";
  document.querySelector("#businessPoliciesLink").href = businessPolicyUrls[onboarding.marketplaceId]
    || businessPolicyUrls.EBAY_FR;
  const configured = onboarding.marketplaceConfig || {};
  fillResourceSelect("#paymentPolicy", resources.paymentPolicies || [], configured.payment_policy_id);
  fillResourceSelect("#fulfillmentPolicy", resources.fulfillmentPolicies || [], configured.fulfillment_policy_id);
  const returnPolicies = resources.returnPolicies || [];
  const buyerReturnPolicies = returnPoliciesForPayer(returnPolicies, "BUYER");
  const sellerReturnPolicies = returnPoliciesForPayer(returnPolicies, "SELLER");
  fillResourceSelect(
    "#returnPolicy", buyerReturnPolicies,
    configured.return_policy_id || preferredReturnPolicy(buyerReturnPolicies, "BUYER")
  );
  fillResourceSelect(
    "#fallbackReturnPolicy", sellerReturnPolicies,
    configured.fallback_return_policy_id || preferredReturnPolicy(sellerReturnPolicies, "SELLER")
  );
  fillResourceSelect(
    "#inventoryLocation",
    (resources.inventoryLocations || []).filter((value) => !value.status || value.status === "ENABLED"),
    configured.inventory_location_key,
  );
  const allAvailable = ["#paymentPolicy", "#fulfillmentPolicy", "#returnPolicy", "#fallbackReturnPolicy", "#inventoryLocation"]
    .every((selector) => document.querySelector(selector).value);
  configForm.querySelector("button").disabled = busy || !allAvailable || !onboarding.marketplaceId;
}

function renderControls() {
  if (!onboarding) return;
  const waiting = ["pending", "running"].includes(onboarding.discovery.status);
  connectButton.textContent = onboarding.connected ? "eBay connected" : "Connect eBay";
  connectButton.disabled = busy || onboarding.connected;
  discoveryButton.disabled = busy || !onboarding.connected || waiting;
  discoveryButton.textContent = waiting ? "Discovery in progress…" : "Run read-only discovery";
  document.querySelector("#discoveryMessage").textContent = onboarding.discovery.lastError
    ? `Last discovery failed: ${onboarding.discovery.lastError}`
    : `Status: ${onboarding.discovery.status.replaceAll("_", " ")}`;
  confirmWrites.disabled = busy || onboarding.apiEnabled || !onboarding.canActivateApiWrites;
  activateButton.disabled = busy || !onboarding.canActivateApiWrites || !confirmWrites.checked;
  activateButton.textContent = onboarding.apiEnabled ? "API writes enabled" : "Enable API writes";
  renderMarketplace();
  renderResources();
}

function render() {
  const complete = onboarding.complete;
  progressNode.textContent = `${onboarding.completedSteps}/${onboarding.totalSteps} steps complete`;
  summaryNode.textContent = complete
    ? "Onboarding is complete. Publications and automatic price/stock updates can use the eBay API."
    : onboarding.apiEnabled
      ? "API writes are enabled, but one operational setting still needs attention."
      : "The shop remains read-only until the final validation step.";
  badgeNode.textContent = complete ? "API ready" : onboarding.apiEnabled ? "Action required" : "Read-only";
  badgeNode.dataset.state = complete ? "success" : "warning";
  renderSteps();
  renderControls();
  renderNextAction();
  clearTimeout(pollTimer);
  if (["pending", "running"].includes(onboarding.discovery.status)) {
    pollTimer = setTimeout(loadStatus, 5000);
  }
}

async function loadStatus() {
  try {
    onboarding = await jsonRequest("/api/shops/onboarding/status", { shopId });
    if (onboarding.connected) waitingForOauth = false;
    showError();
    render();
  } catch (error) {
    showError(error.message);
  } finally {
    if (waitingForOauth && !onboarding?.connected) {
      clearTimeout(pollTimer);
      pollTimer = setTimeout(loadStatus, 3000);
    }
  }
}

async function runConnectionAction() {
  setBusy(true);
  try {
    const payload = await jsonRequest("/api/shops/onboarding/connect", { shopId });
    if (payload.connectUrl) {
      window.open(payload.connectUrl, "_blank", "noopener");
      waitingForOauth = true;
      showError();
      document.querySelector("#discoveryMessage").textContent =
        "Waiting for eBay consent… This page will update automatically.";
      clearTimeout(pollTimer);
      pollTimer = setTimeout(loadStatus, 3000);
    } else {
      showError();
      await loadStatus();
    }
  } catch (error) {
    showError(error.message);
  } finally {
    setBusy(false);
  }
}

async function recheckResources() {
  setBusy(true);
  try {
    onboarding = await jsonRequest("/api/shops/onboarding/recheck-resources", { shopId });
    const warnings = onboarding.reconciliation?.warnings || [];
    showError(warnings.length ? `Some marketplaces need attention: ${warnings.join(" · ")}` : "");
    render();
  } catch (error) {
    showError(error.message);
  } finally {
    setBusy(false);
  }
}

connectButton.addEventListener("click", runConnectionAction);
discoveryButton.addEventListener("click", runConnectionAction);
document.querySelector("#refreshOnboarding").addEventListener("click", loadStatus);
document.querySelector("#recheckResources").addEventListener("click", recheckResources);

marketplaceForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  setBusy(true);
  try {
    const response = await fetch("/api/shops/onboarding/default-marketplace", {
      method: "PUT",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ shopId, marketplaceId: marketplaceSelect.value }),
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.error || "Unable to save the marketplace");
    await loadStatus();
  } catch (error) {
    showError(error.message);
  } finally {
    setBusy(false);
  }
});

configForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  setBusy(true);
  try {
    onboarding = await jsonRequest("/api/shops/onboarding/marketplace-config", {
      shopId,
      marketplaceId: onboarding.marketplaceId,
      paymentPolicyId: document.querySelector("#paymentPolicy").value,
      fulfillmentPolicyId: document.querySelector("#fulfillmentPolicy").value,
      returnPolicyId: document.querySelector("#returnPolicy").value,
      fallbackReturnPolicyId: document.querySelector("#fallbackReturnPolicy").value,
      inventoryLocationKey: document.querySelector("#inventoryLocation").value,
    });
    showError();
    render();
  } catch (error) {
    showError(error.message);
  } finally {
    setBusy(false);
  }
});

confirmWrites.addEventListener("change", renderControls);
activateButton.addEventListener("click", async () => {
  setBusy(true);
  try {
    onboarding = await jsonRequest("/api/shops/onboarding/activate-api", {
      shopId,
      confirmation: `ENABLE-API-WRITES-${shopId}`,
    });
    confirmWrites.checked = false;
    showError();
    render();
  } catch (error) {
    showError(error.message);
  } finally {
    setBusy(false);
  }
});

document.querySelector("#logoutButton").addEventListener("click", async () => {
  await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" });
  location.replace("/login");
});

window.addEventListener("focus", () => {
  if (waitingForOauth) loadStatus();
});

loadStatus();
