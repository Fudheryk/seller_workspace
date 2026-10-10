"use strict";

const elements = {
  statusBadge: document.querySelector("#statusBadge"),
  queueCount: document.querySelector("#queueCount"),
  serverQueueCount: document.querySelector("#serverQueueCount"),
  message: document.querySelector("#message"),
  pauseButton: document.querySelector("#pauseButton"),
  refreshButton: document.querySelector("#refreshButton"),
  jobs: document.querySelector("#jobs"),
  emptyState: document.querySelector("#emptyState"),
  serverUrl: document.querySelector("#serverUrl"),
  amazonCountry: document.querySelector("#amazonCountry"),
  saveServer: document.querySelector("#saveServer"),
};

const labels = {
  queued: "En attente",
  opening: "Ouverture",
  scraping: "Lecture fournisseur",
  submitting: "Transmission",
  submission_error: "Transmission à réessayer",
  retry_wait: "Réouverture planifiée",
  captcha: "CAPTCHA à résoudre",
  page_error: "Erreur de page",
};

async function send(message) {
  const response = await chrome.runtime.sendMessage(message);
  if (!response?.ok) throw new Error(response?.error || "Extension indisponible");
  return response;
}

function render(current, config) {
  const jobs = current.jobs || [];
  const captcha = jobs.some((job) => job.localStatus === "captcha");
  elements.statusBadge.textContent = captcha ? "CAPTCHA" : current.paused ? "En pause" : "Actif";
  elements.statusBadge.className = `badge ${captcha ? "captcha" : current.paused ? "paused" : ""}`;
  elements.queueCount.textContent = String(jobs.length);
  elements.serverQueueCount.textContent = String(current.serverQueue?.counts?.queued || 0);
  elements.serverQueueCount.title = current.serverQueue
    ? `Loués : ${current.serverQueue.counts?.leased || 0} · Reçus : ${current.serverQueue.counts?.received || 0} · À revoir : ${current.serverQueue.counts?.needs_action || 0}`
    : "Queue serveur indisponible";
  elements.pauseButton.textContent = current.paused ? "Reprendre" : "Mettre en pause";
  elements.pauseButton.dataset.paused = String(current.paused);
  elements.message.hidden = !current.lastError;
  elements.message.textContent = current.lastError || "";
  elements.serverUrl.value = config.serverUrl;
  elements.amazonCountry.value = config.amazonCountry || "GB";
  elements.jobs.replaceChildren();
  for (const job of jobs) {
    const item = document.createElement("li");
    item.className = "job";
    const top = document.createElement("div");
    top.className = "job-top";
    const identity = document.createElement("strong");
    identity.textContent = `Produit #${job.productId}`;
    const jobState = document.createElement("span");
    jobState.className = `state ${job.localStatus === "captcha" ? "captcha" : ""}`;
    jobState.textContent = labels[job.localStatus] || job.localStatus;
    top.append(identity, jobState);
    const url = document.createElement("small");
    url.textContent = job.sourceUrl;
    item.append(top, url);
    if (job.lastError) {
      const error = document.createElement("small");
      error.className = "error";
      error.textContent = job.lastError;
      item.append(error);
    }
    const release = document.createElement("button");
    release.type = "button";
    release.className = "secondary release";
    release.textContent = "Libérer";
    release.addEventListener("click", async () => {
      release.disabled = true;
      try {
        await send({ type: "MONITOR_RELEASE_JOB", jobId: job.id });
        await load();
      } catch (error) {
        elements.message.hidden = false;
        elements.message.textContent = String(error?.message || error);
      } finally {
        release.disabled = false;
      }
    });
    item.append(release);
    elements.jobs.append(item);
  }
  elements.emptyState.hidden = jobs.length > 0;
}

async function load() {
  try {
    const response = await send({ type: "MONITOR_GET_STATE" });
    render(response.state, response.settings);
  } catch (error) {
    elements.message.hidden = false;
    elements.message.textContent = String(error?.message || error);
  }
}

elements.pauseButton.addEventListener("click", async () => {
  elements.pauseButton.disabled = true;
  try {
    await send({
      type: "MONITOR_SET_PAUSED",
      paused: elements.pauseButton.dataset.paused !== "true",
    });
    await load();
  } finally {
    elements.pauseButton.disabled = false;
  }
});

elements.refreshButton.addEventListener("click", async () => {
  elements.refreshButton.disabled = true;
  try {
    await send({ type: "MONITOR_PUMP" });
    await load();
  } finally {
    elements.refreshButton.disabled = false;
  }
});

elements.saveServer.addEventListener("click", async () => {
  elements.saveServer.disabled = true;
  try {
    await send({ type: "MONITOR_SET_SERVER", serverUrl: elements.serverUrl.value });
    await load();
  } finally {
    elements.saveServer.disabled = false;
  }
});

elements.amazonCountry.addEventListener("change", async () => {
  elements.amazonCountry.disabled = true;
  try {
    await send({
      type: "MONITOR_SET_AMAZON_COUNTRY",
      amazonCountry: elements.amazonCountry.value,
    });
    await load();
  } finally {
    elements.amazonCountry.disabled = false;
  }
});

chrome.storage.onChanged.addListener((changes, area) => {
  if (area === "local" && changes.supplierMonitorState) load();
});

load();
