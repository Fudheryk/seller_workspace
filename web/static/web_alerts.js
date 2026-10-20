document.documentElement.classList.remove("is-app-loading", "is-app-busy");
document.documentElement.removeAttribute("aria-busy");
sessionStorage.removeItem("ws-nav-loading");

const shopId = Number(document.body.dataset.shopId);
const form = document.querySelector("#destinationAlertForm");
const urlInput = document.querySelector("#alertUrl");
const providerInput = document.querySelector("#alertProvider");
const countryInput = document.querySelector("#alertCountry");
const submitButton = document.querySelector("#alertSubmit");
const feedback = document.querySelector("#alertFeedback");
const rows = document.querySelector("#alertRows");
const empty = document.querySelector("#alertEmpty");
const logout = document.querySelector("#logoutButton");
const allowedHosts = new Set(["vevor.de", "vevor.fr", "vevor.com", "vevor.co.uk"]);

function providerFrom(value) {
  try {
    const host = new URL(value).hostname.toLowerCase().replace(/^www\./, "");
    return allowedHosts.has(host) ? host : "";
  } catch {
    return "";
  }
}

function text(value) {
  return value === null || value === undefined || value === "" ? "—" : String(value);
}

function formatWhen(epoch) {
  if (epoch === null || epoch === undefined || epoch === "") return "—";
  return new Date(Number(epoch) * 1000).toLocaleString("fr-FR", {
    timeZone: "Europe/Paris",
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function badge(label, kind) {
  const node = document.createElement("span");
  node.className = `alert-badge ${kind}`;
  node.textContent = label;
  return node;
}

function availabilityKind(alert) {
  if (alert.resultState === "CONFIRMED_AVAILABLE") return "available";
  if (alert.resultState === "CONFIRMED_UNAVAILABLE") return "unavailable";
  return "pending";
}

function watchKind(alert) {
  if (alert.watchLabel === "Terminé") return "done";
  if (alert.watchLabel === "En pause") return "paused";
  return "running";
}

function render(alerts) {
  rows.replaceChildren();
  empty.hidden = alerts.length > 0;
  for (const alert of alerts) {
    const row = document.createElement("tr");
    const product = document.createElement("td");
    const productBox = document.createElement("div");
    productBox.className = "alert-product";
    if (alert.imageUrl) {
      const image = document.createElement("img");
      image.alt = "";
      image.src = alert.imageUrl;
      image.addEventListener("error", () => { image.hidden = true; }, { once: true });
      productBox.append(image);
    }
    const copy = document.createElement("div");
    const title = document.createElement("strong");
    title.textContent = text(alert.title || alert.sourceUrl);
    copy.append(title);
    if (alert.script) {
      const details = document.createElement("details");
      const summary = document.createElement("summary");
      summary.textContent = "Script";
      const code = document.createElement("pre");
      code.className = "alert-script";
      code.textContent = alert.script;
      details.append(summary, code);
      copy.append(details);
    }
    productBox.append(copy);
    product.append(productBox);

    const destination = document.createElement("td");
    destination.textContent = alert.countryName || alert.countryCode || "—";

    const availability = document.createElement("td");
    availability.append(badge(alert.availabilityLabel || "En attente", availabilityKind(alert)));

    const watch = document.createElement("td");
    watch.append(badge(alert.watchLabel || "En cours", watchKind(alert)));

    const lastCheck = document.createElement("td");
    lastCheck.className = "alert-when";
    lastCheck.textContent = formatWhen(alert.lastCheckedAt);

    const nextCheck = document.createElement("td");
    nextCheck.className = "alert-when";
    nextCheck.textContent = formatWhen(alert.nextCheckAt);

    const listing = document.createElement("td");
    if (alert.listingUrl && alert.ebayId) {
      const link = document.createElement("a");
      link.href = alert.listingUrl;
      link.textContent = alert.ebayId;
      listing.append(link);
    } else {
      listing.textContent = "—";
    }

    const actions = document.createElement("td");
    const actionBox = document.createElement("div");
    actionBox.className = "alert-actions";
    if (alert.phase !== "completed") {
      const pause = document.createElement("button");
      pause.type = "button";
      pause.className = "secondary-button";
      pause.dataset.localAction = "alert";
      pause.textContent = alert.phase === "paused" ? "Reprendre" : "Pause";
      pause.addEventListener("click", () => updateAlert(alert.id, alert.phase === "paused" ? "resume" : "pause", pause));
      actionBox.append(pause);
    }
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "secondary-button";
    remove.dataset.localAction = "alert";
    remove.textContent = "Supprimer";
    remove.addEventListener("click", () => deleteAlert(alert.id, remove));
    actionBox.append(remove);
    actions.append(actionBox);

    row.append(product, destination, availability, watch, lastCheck, nextCheck, listing, actions);
    rows.append(row);
  }
}

function revealPage() {
  document.documentElement.classList.remove("is-app-loading", "is-app-busy");
  document.documentElement.removeAttribute("aria-busy");
  sessionStorage.removeItem("ws-nav-loading");
}

async function loadAlerts() {
  const response = await fetch(`/api/shops/${shopId}/destination-alerts`, { credentials: "same-origin" });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload.error || "Lecture impossible");
  render(payload.alerts || []);
}

urlInput.addEventListener("input", () => {
  providerInput.value = providerFrom(urlInput.value);
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const provider = providerFrom(urlInput.value);
  providerInput.value = provider;
  feedback.textContent = "";
  if (!provider) {
    feedback.textContent = "Fournisseur non autorisé. Utiliser vevor.de, vevor.fr, vevor.com ou vevor.co.uk.";
    return;
  }
  submitButton.disabled = true;
  try {
    const response = await fetch(`/api/shops/${shopId}/destination-alerts`, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        url: urlInput.value,
        countryCode: countryInput.value,
      }),
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.error || "Mise en file impossible");
    feedback.textContent = "Alerte mise en file. Tant que le produit est indisponible, la lecture reprend toutes les 15 minutes.";
    form.reset();
    providerInput.value = "";
    await loadAlerts();
  } catch (error) {
    feedback.textContent = error.message;
  } finally {
    submitButton.disabled = false;
  }
});

async function updateAlert(alertId, action, button) {
  button.disabled = true;
  feedback.textContent = "";
  try {
    const response = await fetch(`/api/shops/${shopId}/destination-alerts/${alertId}`, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action }),
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.error || "Action impossible");
    await loadAlerts();
  } catch (error) {
    feedback.textContent = error.message;
    button.disabled = false;
  }
}

async function deleteAlert(alertId, button) {
  button.disabled = true;
  feedback.textContent = "";
  try {
    const response = await fetch(`/api/shops/${shopId}/destination-alerts/${alertId}`, {
      method: "DELETE",
      credentials: "same-origin",
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.error || "Suppression impossible");
    await loadAlerts();
  } catch (error) {
    feedback.textContent = error.message;
    button.disabled = false;
  }
}

logout.addEventListener("click", async () => {
  await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" });
  window.location.replace("/login");
});

loadAlerts().catch((error) => {
  feedback.textContent = error.message;
}).finally(revealPage);
