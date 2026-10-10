"use strict";

importScripts("feed_parser.js");

const DEFAULT_SERVER_URL = "https://w3line.pro:2590";
const STATE_KEY = "supplierMonitorState";
const SETTINGS_KEY = "supplierMonitorSettings";
const MAX_QUEUE = 5;
const PUMP_ALARM = "supplier-monitor-pump";
const HEARTBEAT_ALARM = "supplier-monitor-heartbeat";
const MIN_PRODUCT_INTERVAL_MS = 5000;
const TAB_REOPEN_DELAY_MS = 5000;
const MAX_TAB_CLOSE_RETRIES = 3;
const SUPPORTED_AMAZON_COUNTRIES = Object.freeze(["GB"]);
const FEED_URLS = Object.freeze({
  aosom: "https://pop-eu-prod.s3.eu-central-1.amazonaws.com/390/200_feed/0/0/4e/056920.txt",
  tbtrade: "https://tbtrade.co.uk/feeds/product.csv",
});
const lastValidFeeds = {};
let operation = Promise.resolve();

function serialized(callback) {
  operation = operation.then(callback, callback);
  return operation;
}

async function settings() {
  const stored = await chrome.storage.local.get(SETTINGS_KEY);
  const value = stored[SETTINGS_KEY] || {};
  return {
    serverUrl: String(value.serverUrl || DEFAULT_SERVER_URL).replace(/\/+$/, ""),
    amazonCountry: SUPPORTED_AMAZON_COUNTRIES.includes(value.amazonCountry)
      ? value.amazonCountry
      : "GB",
  };
}

async function state() {
  const stored = await chrome.storage.local.get(STATE_KEY);
  const current = stored[STATE_KEY] || {};
  if (!current.workerId) current.workerId = crypto.randomUUID();
  if (!Array.isArray(current.jobs)) current.jobs = [];
  if (!Array.isArray(current.pendingAuditEvents)) current.pendingAuditEvents = [];
  if (typeof current.paused !== "boolean") current.paused = false;
  return current;
}

async function saveState(value) {
  value.updatedAt = Date.now();
  await chrome.storage.local.set({ [STATE_KEY]: value });
  await updateBadge(value);
}

async function updateBadge(current) {
  const captcha = current.jobs.some((job) => job.localStatus === "captcha");
  await chrome.action.setBadgeBackgroundColor({ color: captcha ? "#b42318" : "#175cd3" });
  await chrome.action.setBadgeText({
    text: captcha ? "!" : current.jobs.length ? String(current.jobs.length) : "",
  });
  await chrome.action.setTitle({
    title: captcha
      ? "Amazon UK : CAPTCHA à résoudre"
      : current.paused
        ? "Monitoring fournisseurs en pause"
        : "Monitoring fournisseurs actif",
  });
}

async function api(path, options = {}) {
  const config = await settings();
  const response = await fetch(`${config.serverUrl}${path}`, {
    ...options,
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(payload.error || `HTTP ${response.status}`);
    error.status = response.status;
    throw error;
  }
  return payload;
}

async function officialFeed(provider) {
  const url = FEED_URLS[provider];
  if (!url) throw new Error("Unsupported feed provider");
  try {
    const response = await fetch(url, { cache: "no-store", redirect: "follow" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const text = await response.text();
    if (text.length < 20) throw new Error("feed is empty");
    lastValidFeeds[provider] = { text, fetchedAt: Date.now() };
    return { text, fallback: false };
  } catch (error) {
    const fallback = lastValidFeeds[provider];
    if (!fallback) throw error;
    return { text: fallback.text, fallback: true, error: String(error?.message || error) };
  }
}

async function feedObservation(job) {
  const feed = await officialFeed(job.provider);
  const result = globalThis.W3LineFeedParser[job.provider](feed.text, job.sourceUrl);
  const base = {
    contractVersion: "1.0",
    idempotencyKey: crypto.randomUUID(),
    price: null,
    itemPrice: null,
    shippingPrice: null,
    currency: null,
    quantity: null,
    deliveryCountry: null,
    title: result.title || null,
    observedAt: Math.floor(Date.now() / 1000),
    evidence: {
      ...(result.evidence || {}),
      feedFallback: feed.fallback,
      feedError: feed.error || null,
    },
    message: null,
  };
  if (feed.fallback) {
    return {
      ...base,
      resultState: "UNCONFIRMED",
      message: `${job.provider.toUpperCase()}_FEED_FALLBACK`,
    };
  }
  if (!result.ok) {
    return { ...base, resultState: "UNCONFIRMED", message: result.reason || "FEED_UNCONFIRMED" };
  }
  if (!result.available) {
    return { ...base, resultState: "CONFIRMED_UNAVAILABLE", quantity: 0, deliveryCountry: "GB" };
  }
  return {
    ...base,
    resultState: "CONFIRMED_AVAILABLE",
    price: result.price,
    itemPrice: result.itemPrice ?? result.price,
    shippingPrice: result.shippingPrice ?? 0,
    currency: "GBP",
    quantity: 1,
    deliveryCountry: "GB",
  };
}

function queueAudit(current, job, eventType, errorCode, message, outcome = "error") {
  current.pendingAuditEvents.push({
    jobId: Number(job.id),
    ticket: job.ticket,
    eventId: crypto.randomUUID(),
    eventType,
    outcome,
    errorCode: errorCode || null,
    message: String(message || eventType).slice(0, 500),
    retryCount: Number(job.tabRetryCount || 0),
  });
  // A broken page must not grow extension storage forever while offline.
  current.pendingAuditEvents = current.pendingAuditEvents.slice(-100);
}

async function flushAuditEvents(current) {
  const remaining = [];
  for (const event of current.pendingAuditEvents) {
    try {
      await api(`/api/supplier-monitor/jobs/${event.jobId}/events`, {
        method: "POST",
        body: JSON.stringify(event),
      });
    } catch (error) {
      current.lastAuditError = String(error?.message || error);
      if (![409, 422].includes(Number(error?.status))) remaining.push(event);
    }
  }
  current.pendingAuditEvents = remaining;
  if (!remaining.length) current.lastAuditError = null;
  return current;
}

async function discardExpiredLocalJobs(current) {
  const now = Math.floor(Date.now() / 1000);
  const expired = current.jobs.filter(
    (job) => Number(job.leaseExpiresAt || 0) > 0 && Number(job.leaseExpiresAt) <= now,
  );
  if (!expired.length) return current;
  const expiredIds = new Set(expired.map((job) => Number(job.id)));
  current.jobs = current.jobs.filter((job) => !expiredIds.has(Number(job.id)));
  current.lastError = `${expired.length} job(s) local(aux) expiré(s) retiré(s).`;
  // Persist first so tabs.onRemoved cannot turn a stale job into a retry.
  await saveState(current);
  for (const job of expired) {
    if (job.tabId) await chrome.tabs.remove(job.tabId).catch(() => undefined);
  }
  return current;
}

function unconfirmedObservation(job, errorCode, message) {
  return {
    contractVersion: "1.0",
    idempotencyKey: crypto.randomUUID(),
    resultState: "UNCONFIRMED",
    price: null,
    itemPrice: null,
    shippingPrice: null,
    currency: null,
    quantity: null,
    deliveryCountry: null,
    title: null,
    observedAt: Math.floor(Date.now() / 1000),
    evidence: {
      pageUrl: String(job.sourceUrl || "").slice(0, 500),
      retryCount: Number(job.tabRetryCount || 0),
    },
    message: `${errorCode}: ${String(message || "Échec de collecte")}`.slice(0, 500),
  };
}

async function claim(current) {
  const availableSlots = Math.max(0, MAX_QUEUE - current.jobs.length);
  if (!availableSlots) return current;
  const config = await settings();
  const payload = await api("/api/supplier-monitor/jobs/claim", {
    method: "POST",
    body: JSON.stringify({
      workerId: current.workerId,
      limit: availableSlots,
      amazonCountry: config.amazonCountry,
    }),
  });
  const known = new Set(current.jobs.map((job) => Number(job.id)));
  for (const job of payload.jobs || []) {
    const amazonUk = job.provider === "amazon"
      && config.amazonCountry === "GB"
      && job.targetCountry === config.amazonCountry
      && /^https:\/\/(?:[^/]+\.)?amazon\.co\.uk\//i.test(job.sourceUrl);
    const vevor = job.provider === "vevor"
      && /^(?:GB|FR|DE|US)$/.test(job.targetCountry)
      && /^https:\/\/(?:[^/]+\.)?vevor\.(?:de|fr|com|co\.uk)\//i.test(job.sourceUrl);
    const aosom = job.provider === "aosom" && job.targetCountry === "GB"
      && /^https:\/\/(?:[^/]+\.)?aosom\.co\.uk\//i.test(job.sourceUrl);
    const tbtrade = job.provider === "tbtrade" && job.targetCountry === "GB"
      && /^https:\/\/(?:[^/]+\.)?tbtrade\.co\.uk\//i.test(job.sourceUrl);
    if (!amazonUk && !vevor && !aosom && !tbtrade) continue;
    if (!known.has(Number(job.id))) {
      current.jobs.push({ ...job, localStatus: "queued", tabId: null, lastError: null });
      known.add(Number(job.id));
    }
  }
  current.lastClaimAt = Date.now();
  current.lastError = null;
  return current;
}

function activeJob(current) {
  return current.jobs.find((job) =>
    ["opening", "scraping", "submitting", "submission_error", "captcha", "retry_wait"].includes(job.localStatus)
  );
}

async function handleTabFailure(current, job, eventType, errorCode, message) {
  job.tabId = null;
  job.tabRetryCount = Number(job.tabRetryCount || 0) + 1;
  job.lastError = String(message || errorCode);
  queueAudit(current, job, eventType, errorCode, job.lastError);
  if (job.tabRetryCount <= MAX_TAB_CLOSE_RETRIES) {
    job.localStatus = "retry_wait";
    job.retryOpenAt = Date.now() + TAB_REOPEN_DELAY_MS;
    queueAudit(
      current,
      job,
      "retry_scheduled",
      errorCode,
      `Réouverture ${job.tabRetryCount}/${MAX_TAB_CLOSE_RETRIES} planifiée dans 5 secondes`,
      "warning",
    );
    current.lastError = `${job.lastError} Réouverture ${job.tabRetryCount}/${MAX_TAB_CLOSE_RETRIES}…`;
    setTimeout(() => pump(), TAB_REOPEN_DELAY_MS);
    return current;
  }

  queueAudit(
    current,
    job,
    "retry_exhausted",
    errorCode,
    `Abandon temporaire après ${MAX_TAB_CLOSE_RETRIES} réouvertures`,
  );
  job.retryOpenAt = null;
  job.pendingObservation = unconfirmedObservation(job, errorCode, job.lastError);
  job.localStatus = "submission_error";
  current.lastError = `Produit #${job.productId} reporté de 30 minutes après ${MAX_TAB_CLOSE_RETRIES} réouvertures.`;
  current = await flushAuditEvents(current);
  ({ current } = await submitJob(current, job));
  return current;
}

async function openNext(current) {
  if (current.paused) return current;
  const retrying = current.jobs.find((job) => job.localStatus === "retry_wait");
  if (retrying) {
    const retryDelay = Number(retrying.retryOpenAt || 0) - Date.now();
    if (retryDelay > 0) {
      setTimeout(() => pump(), retryDelay);
      return current;
    }
    retrying.localStatus = "queued";
    retrying.retryOpenAt = null;
  }
  if (activeJob(current)) return current;
  const remainingDelay = Number(current.nextOpenAt || 0) - Date.now();
  if (remainingDelay > 0) {
    setTimeout(() => pump(), remainingDelay);
    return current;
  }
  const job = current.jobs.find((item) => item.localStatus === "queued");
  if (!job) return current;
  job.localStatus = "opening";
  await saveState(current);
  if (["aosom", "tbtrade"].includes(job.provider)) {
    job.localStatus = "scraping";
    await saveState(current);
    try {
      job.pendingObservation = await feedObservation(job);
    } catch (error) {
      const message = String(error?.message || error);
      queueAudit(current, job, "page_error", "FEED_FETCH_FAILED", message);
      job.pendingObservation = unconfirmedObservation(job, "FEED_FETCH_FAILED", message);
    }
    let completed = false;
    ({ current, completed } = await submitJob(current, job));
    if (completed) setTimeout(() => pump(), MIN_PRODUCT_INTERVAL_MS);
    return current;
  }
  try {
    const tab = await chrome.tabs.create({ url: job.sourceUrl, active: false });
    job.tabId = tab.id;
    job.localStatus = "opening";
    job.lastError = null;
    await saveState(current);
  } catch (error) {
    current = await handleTabFailure(
      current,
      job,
      "tab_open_failed",
      "TAB_OPEN_FAILED",
      String(error?.message || error),
    );
  }
  return current;
}

async function submitJob(current, job) {
  if (!job.pendingObservation) return { current, completed: false };
  job.localStatus = "submitting";
  await saveState(current);
  try {
    await api(`/api/supplier-monitor/jobs/${job.id}/observations`, {
      method: "POST",
      body: JSON.stringify({ ticket: job.ticket, ...job.pendingObservation }),
    });
    const stateName = job.pendingObservation.resultState;
    job.pendingObservation = null;
    job.lastError = null;
    if (stateName === "CAPTCHA_REQUIRED") {
      job.localStatus = "captcha";
      current.paused = true;
      current.lastError = "CAPTCHA Amazon à résoudre dans l’onglet conservé.";
      return { current, completed: false };
    }
    current.nextOpenAt = Date.now() + MIN_PRODUCT_INTERVAL_MS;
    const tabId = job.tabId;
    current.jobs = current.jobs.filter((item) => Number(item.id) !== Number(job.id));
    // Persist removal before closing the tab: tabs.onRemoved must never revive
    // a job that has already been accepted by the server.
    await saveState(current);
    if (tabId) await chrome.tabs.remove(tabId).catch(() => undefined);
    return { current, completed: true };
  } catch (error) {
    job.localStatus = "submission_error";
    job.lastError = String(error?.message || error);
    current.lastError = `Transmission impossible : ${job.lastError}`;
    queueAudit(
      current,
      job,
      "observation_submit_failed",
      `HTTP_${Number(error?.status) || "NETWORK"}`,
      job.lastError,
    );
    return { current, completed: false };
  }
}

async function retryPending(current) {
  for (const job of current.jobs) {
    if (!job.pendingObservation) continue;
    ({ current } = await submitJob(current, job));
  }
  return current;
}

async function refreshLeases(current) {
  current = await discardExpiredLocalJobs(current);
  const stale = [];
  for (const job of [...current.jobs]) {
    try {
      const payload = await api(`/api/supplier-monitor/jobs/${job.id}/heartbeat`, {
        method: "POST",
        body: JSON.stringify({ ticket: job.ticket }),
      });
      job.leaseExpiresAt = payload.leaseExpiresAt;
    } catch (error) {
      job.lastError = `Lease perdue : ${String(error?.message || error)}`;
      if (Number(error?.status) === 409) {
        stale.push(job);
        continue;
      }
      queueAudit(
        current,
        job,
        "heartbeat_failed",
        `HTTP_${Number(error?.status) || "NETWORK"}`,
        job.lastError,
      );
    }
  }
  if (stale.length) {
    const staleIds = new Set(stale.map((job) => Number(job.id)));
    current.jobs = current.jobs.filter((job) => !staleIds.has(Number(job.id)));
    current.lastError = `${stale.length} lease(s) obsolète(s) retirée(s) de la queue locale.`;
    await saveState(current);
    for (const job of stale) {
      if (job.tabId) await chrome.tabs.remove(job.tabId).catch(() => undefined);
    }
  }
  return current;
}

async function pump() {
  return serialized(async () => {
    let current = await state();
    current = await refreshLeases(current);
    current = await flushAuditEvents(current);
    current = await retryPending(current);
    if (!current.paused) {
      try {
        current = await claim(current);
      } catch (error) {
        current.lastError = `Queue indisponible : ${String(error?.message || error)}`;
      }
      current = await openNext(current);
    }
    try {
      current.serverQueue = (await api("/api/supplier-monitor/queue")).queue || null;
    } catch (error) {
      current.lastQueueError = String(error?.message || error);
    }
    await saveState(current);
    return current;
  });
}

async function heartbeatAll() {
  return serialized(async () => {
    let current = await state();
    current = await refreshLeases(current);
    current = await flushAuditEvents(current);
    await saveState(current);
  });
}

async function releaseJob(jobId) {
  return serialized(async () => {
    const current = await state();
    const job = current.jobs.find((item) => Number(item.id) === Number(jobId));
    if (!job) return current;
    try {
      await api(`/api/supplier-monitor/jobs/${job.id}/release`, {
        method: "POST",
        body: JSON.stringify({ ticket: job.ticket }),
      });
    } catch (error) {
      if (Number(error?.status) === 409) {
        const tabId = job.tabId;
        current.jobs = current.jobs.filter((item) => Number(item.id) !== Number(job.id));
        current.lastError = "Le lease avait expiré ; le job local obsolète a été retiré.";
        await saveState(current);
        if (tabId) await chrome.tabs.remove(tabId).catch(() => undefined);
        setTimeout(() => pump(), 0);
        return current;
      }
      current.lastError = `Libération impossible : ${String(error?.message || error)}`;
      await saveState(current);
      return current;
    }
    const tabId = job.tabId;
    current.jobs = current.jobs.filter((item) => Number(item.id) !== Number(job.id));
    await saveState(current);
    if (tabId) await chrome.tabs.remove(tabId).catch(() => undefined);
    setTimeout(() => pump(), 0);
    return current;
  });
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  const execute = async () => {
    if (message?.type === "SUPPLIER_PAGE_READY") {
      const current = await state();
      const job = current.jobs.find((item) => Number(item.tabId) === Number(sender.tab?.id));
      if (!job) return { ok: false };
      job.localStatus = "scraping";
      job.lastError = null;
      await saveState(current);
      return { ok: true, job: { id: job.id, provider: job.provider, targetCountry: job.targetCountry } };
    }
    if (message?.type === "SUPPLIER_OBSERVATION") {
      await serialized(async () => {
        let current = await state();
        const job = current.jobs.find(
          (item) => Number(item.id) === Number(message.jobId) && Number(item.tabId) === Number(sender.tab?.id)
        );
        if (!job) return;
        job.pendingObservation = message.observation;
        ({ current } = await submitJob(current, job));
        await saveState(current);
      });
      setTimeout(() => pump(), 0);
      return { ok: true };
    }
    if (message?.type === "SUPPLIER_PAGE_ERROR") {
      await serialized(async () => {
        let current = await state();
        const job = current.jobs.find((item) => Number(item.tabId) === Number(sender.tab?.id));
        if (!job) return;
        const errorMessage = String(message.message || "Erreur de collecte");
        queueAudit(current, job, "page_error", "PAGE_EXTRACTION_ERROR", errorMessage);
        current = await flushAuditEvents(current);
        job.pendingObservation = unconfirmedObservation(job, "PAGE_EXTRACTION_ERROR", errorMessage);
        job.pendingObservation.evidence.pageUrl = String(message.url || job.sourceUrl || "").slice(0, 500);
        ({ current } = await submitJob(current, job));
        await saveState(current);
      });
      setTimeout(() => pump(), 0);
      return { ok: true };
    }
    if (message?.type === "MONITOR_GET_STATE") {
      const current = await state();
      try {
        current.serverQueue = (await api("/api/supplier-monitor/queue")).queue || null;
        current.lastQueueError = null;
      } catch (error) {
        current.lastQueueError = String(error?.message || error);
      }
      return { ok: true, state: current, settings: await settings() };
    }
    if (message?.type === "MONITOR_SET_PAUSED") {
      return serialized(async () => {
        const current = await state();
        current.paused = Boolean(message.paused);
        const tabsToClose = [];
        if (current.paused) {
          for (const job of current.jobs.filter((item) => item.tabId && item.localStatus !== "captcha")) {
            tabsToClose.push(job.tabId);
            job.tabId = null;
            job.localStatus = "queued";
            job.lastError = null;
          }
        }
        if (!current.paused) {
          for (const job of current.jobs.filter((item) => item.localStatus === "captcha" && item.tabId)) {
            job.localStatus = "opening";
            chrome.tabs.reload(job.tabId).catch(() => undefined);
          }
          current.lastError = null;
        }
        await saveState(current);
        for (const tabId of tabsToClose) {
          await chrome.tabs.remove(tabId).catch(() => undefined);
        }
        if (!current.paused) setTimeout(() => pump(), 0);
        return { ok: true, state: current };
      });
    }
    if (message?.type === "MONITOR_SET_SERVER") {
      const serverUrl = String(message.serverUrl || "").trim().replace(/\/+$/, "");
      if (!/^https:\/\/w3line\.pro(?::2590)?$/i.test(serverUrl)) throw new Error("URL serveur W3Line invalide");
      const config = await settings();
      await chrome.storage.local.set({
        [SETTINGS_KEY]: { ...config, serverUrl },
      });
      setTimeout(() => pump(), 0);
      return { ok: true };
    }
    if (message?.type === "MONITOR_SET_AMAZON_COUNTRY") {
      const amazonCountry = String(message.amazonCountry || "").trim().toUpperCase();
      if (!SUPPORTED_AMAZON_COUNTRIES.includes(amazonCountry)) {
        throw new Error("Pays Amazon non pris en charge");
      }
      const config = await settings();
      await chrome.storage.local.set({
        [SETTINGS_KEY]: { ...config, amazonCountry },
      });
      setTimeout(() => pump(), 0);
      return { ok: true };
    }
    if (message?.type === "MONITOR_RELEASE_JOB") {
      return { ok: true, state: await releaseJob(message.jobId) };
    }
    if (message?.type === "MONITOR_PUMP") return { ok: true, state: await pump() };
    return { ok: false };
  };
  execute().then(sendResponse).catch((error) => sendResponse({ ok: false, error: String(error?.message || error) }));
  return true;
});

chrome.tabs.onRemoved.addListener((tabId) => {
  serialized(async () => {
    let current = await state();
    const job = current.jobs.find((item) => Number(item.tabId) === Number(tabId));
    if (!job) return;
    current = await handleTabFailure(
      current,
      job,
      "tab_closed",
      "OPERATOR_TAB_CLOSED",
      "Onglet fournisseur fermé avant la fin de la collecte.",
    );
    current = await flushAuditEvents(current);
    await saveState(current);
  }).then(() => pump());
});

chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === PUMP_ALARM) pump();
  if (alarm.name === HEARTBEAT_ALARM) heartbeatAll();
});

chrome.runtime.onInstalled.addListener(() => {
  chrome.alarms.create(PUMP_ALARM, { delayInMinutes: 0.5, periodInMinutes: 1 });
  chrome.alarms.create(HEARTBEAT_ALARM, { delayInMinutes: 1, periodInMinutes: 5 });
  pump();
});

chrome.runtime.onStartup.addListener(() => {
  chrome.alarms.create(PUMP_ALARM, { delayInMinutes: 0.5, periodInMinutes: 1 });
  chrome.alarms.create(HEARTBEAT_ALARM, { delayInMinutes: 1, periodInMinutes: 5 });
  pump();
});

pump();
