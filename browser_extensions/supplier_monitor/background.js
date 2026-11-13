"use strict";

importScripts("feed_parser.js");

const DEFAULT_SERVER_URL = "https://w3line.pro:2590";
const STATE_KEY = "supplierMonitorState";
const SETTINGS_KEY = "supplierMonitorSettings";
const MAX_QUEUE = 5;
const CLAIM_REFILL_THRESHOLD = 1;
const PUMP_ALARM = "supplier-monitor-pump";
const HEARTBEAT_ALARM = "supplier-monitor-heartbeat";
const MIN_PRODUCT_INTERVAL_MS = 5000;
const TAB_REOPEN_DELAY_MS = 5000;
const MAX_TAB_CLOSE_RETRIES = 3;
const PAGE_OPEN_TIMEOUT_MS = 60 * 1000;
const PAGE_SCRAPE_TIMEOUT_MS = 120 * 1000;
const CAPTCHA_CONFIRMATION_RELOAD_DELAY_MS = 2000;
const LEASE_REFRESH_MARGIN_SECONDS = 8 * 60;
const SERVER_QUEUE_REFRESH_INTERVAL_MS = 60000;
const PUMP_DEBOUNCE_MS = 250;
const SUPPORTED_AMAZON_COUNTRIES = Object.freeze(["GB"]);
const FEED_URLS = Object.freeze({
  aosom: "https://pop-eu-prod.s3.eu-central-1.amazonaws.com/390/200_feed/0/0/4e/056920.txt",
  tbtrade: "https://tbtrade.co.uk/feeds/product.csv",
});
const lastValidFeeds = {};
let operation = Promise.resolve();
let scheduledPumpTimer = null;
let lastServerQueueRefreshAt = 0;
let cachedServerQueue = null;
let cachedCaptchaCircuits = null;

function serialized(callback) {
  operation = operation.then(callback, callback);
  return operation;
}

function schedulePump(delayMs = PUMP_DEBOUNCE_MS) {
  if (scheduledPumpTimer !== null) return;
  scheduledPumpTimer = setTimeout(() => {
    scheduledPumpTimer = null;
    pump().catch(() => undefined);
  }, Math.max(0, Number(delayMs) || 0));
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
  if (!Array.isArray(current.captchaChallenges)) current.captchaChallenges = [];
  if (!Array.isArray(current.captchaCircuits)) current.captchaCircuits = [];
  const legacyChallenges = current.jobs.filter((job) => job.localStatus === "captcha");
  if (legacyChallenges.length) {
    for (const job of legacyChallenges) {
      const supplierHost = normalizedSupplierHost(job.sourceUrl);
      if (current.captchaChallenges.some((item) => item.supplierHost === supplierHost)) continue;
      current.captchaChallenges.push({
        id: Number(job.id),
        productId: Number(job.productId),
        provider: String(job.provider || "fournisseur"),
        sourceUrl: String(job.sourceUrl || ""),
        targetCountry: String(job.targetCountry || ""),
        supplierHost,
        tabId: job.tabId || null,
        localStatus: "captcha_detached",
        detachedAt: Date.now(),
        lastError: "CAPTCHA confirmé — job reporté côté serveur",
      });
    }
    current.jobs = current.jobs.filter((job) => job.localStatus !== "captcha");
    // Earlier versions used paused=true as the CAPTCHA state itself.
    current.paused = false;
  }
  if (!Array.isArray(current.pendingAuditEvents)) current.pendingAuditEvents = [];
  if (typeof current.paused !== "boolean") current.paused = false;
  return current;
}

function normalizedSupplierHost(sourceUrl) {
  try {
    return new URL(String(sourceUrl || "")).hostname.toLowerCase().replace(/^www\./, "");
  } catch {
    return "unknown";
  }
}

async function saveState(value) {
  value.updatedAt = Date.now();
  await chrome.storage.local.set({ [STATE_KEY]: value });
  await updateBadge(value);
}

async function updateBadge(current) {
  const captcha = current.captchaChallenges.length > 0;
  await chrome.action.setBadgeBackgroundColor({ color: captcha ? "#b42318" : "#175cd3" });
  await chrome.action.setBadgeText({
    text: captcha ? "!" : current.jobs.length ? String(current.jobs.length) : "",
  });
  await chrome.action.setTitle({
    title: captcha
      ? "CAPTCHA fournisseur à résoudre — monitoring toujours actif"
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
  // Keep a small local buffer and refill it in one request. Refilling after
  // every completed product turns a batch-capable endpoint into one request
  // per product without improving throughput.
  if (current.jobs.length > CLAIM_REFILL_THRESHOLD) return current;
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
  current.captchaCircuits = payload.captchaCircuits || [];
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
    [
      "opening",
      "settling_payload",
      "applying_destination",
      "scraping",
      "submitting",
      "submission_error",
      "retry_wait",
    ].includes(job.localStatus)
  );
}

function startTimedStage(job, localStatus, now = Date.now()) {
  job.localStatus = localStatus;
  const timeoutMs = localStatus === "opening"
    ? PAGE_OPEN_TIMEOUT_MS
    : localStatus === "scraping"
      ? PAGE_SCRAPE_TIMEOUT_MS
      : null;
  if (timeoutMs) {
    job.stageStartedAt = now;
    // Exact in-memory wake-up, with the minute alarm kept as a durable fallback
    // when Chrome suspends the Manifest V3 service worker.
    setTimeout(() => pump(), timeoutMs);
  } else {
    job.stageStartedAt = null;
  }
}

function timedStageFailure(job, now = Date.now()) {
  const timeoutMs = job.localStatus === "opening"
    ? PAGE_OPEN_TIMEOUT_MS
    : job.localStatus === "scraping"
      ? PAGE_SCRAPE_TIMEOUT_MS
      : null;
  const startedAt = Number(job.stageStartedAt || 0);
  if (!timeoutMs || !startedAt || now - startedAt < timeoutMs) return null;
  if (job.localStatus === "opening") {
    return {
      eventType: "page_timeout",
      errorCode: "PAGE_OPEN_TIMEOUT",
      message: "La page fournisseur n'a pas signalé son chargement dans les 60 secondes.",
    };
  }
  return {
    eventType: "page_timeout",
    errorCode: "PAGE_SCRAPE_TIMEOUT",
    message: "La collecte fournisseur n'a pas répondu dans les 120 secondes.",
  };
}

async function recoverStalledJob(current) {
  const job = current.jobs.find((item) => ["opening", "scraping"].includes(item.localStatus));
  if (!job) return current;

  if (!job.stageStartedAt) {
    startTimedStage(job, job.localStatus);
    await saveState(current);
  }

  let failure = timedStageFailure(job);
  if (job.tabId) {
    try {
      await chrome.tabs.get(Number(job.tabId));
    } catch (error) {
      failure = {
        eventType: "page_error",
        errorCode: "SUPPLIER_TAB_MISSING",
        message: "L'onglet fournisseur attendu n'existe plus.",
      };
    }
  } else {
    failure = {
      eventType: "page_error",
      errorCode: "SUPPLIER_TAB_MISSING",
      message: "L'onglet fournisseur attendu n'a pas été créé.",
    };
  }
  if (!failure) return current;

  const staleTabId = job.tabId;
  job.tabId = null;
  job.stageStartedAt = null;
  // Persist before closing so tabs.onRemoved cannot schedule a second retry.
  await saveState(current);
  if (staleTabId) await chrome.tabs.remove(Number(staleTabId)).catch(() => undefined);
  return handleTabFailure(
    current,
    job,
    failure.eventType,
    failure.errorCode,
    failure.message,
  );
}

async function handleTabFailure(current, job, eventType, errorCode, message) {
  job.tabId = null;
  job.stageStartedAt = null;
  if (job.captchaFirstDetectedAt) {
    job.lastError = "La recharge unique de confirmation CAPTCHA a échoué";
    queueAudit(
      current,
      job,
      "retry_exhausted",
      "CAPTCHA_CONFIRMATION_RELOAD_FAILED",
      job.lastError,
    );
    job.pendingObservation = unconfirmedObservation(
      job,
      "CAPTCHA_CONFIRMATION_RELOAD_FAILED",
      job.lastError,
    );
    job.localStatus = "submission_error";
    current = await flushAuditEvents(current);
    ({ current } = await submitJob(current, job));
    return current;
  }
  job.tabRetryCount = Number(job.tabRetryCount || 0) + 1;
  job.lastError = String(message || errorCode);
  queueAudit(current, job, eventType, errorCode, job.lastError);
  if (job.tabRetryCount <= MAX_TAB_CLOSE_RETRIES) {
    startTimedStage(job, "retry_wait");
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
    if (retrying.captchaFirstDetectedAt && retrying.tabId) {
      startTimedStage(retrying, "opening");
      retrying.retryOpenAt = null;
      await saveState(current);
      try {
        await chrome.tabs.reload(Number(retrying.tabId));
      } catch (error) {
        current = await handleTabFailure(
          current,
          retrying,
          "page_error",
          "CAPTCHA_CONFIRMATION_RELOAD_FAILED",
          String(error?.message || error),
        );
      }
      return current;
    }
    startTimedStage(retrying, "queued");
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
  startTimedStage(job, "opening");
  await saveState(current);
  if (["aosom", "tbtrade"].includes(job.provider)) {
    startTimedStage(job, "scraping");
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
    startTimedStage(job, "opening");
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
  startTimedStage(job, "submitting");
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
      const supplierHost = normalizedSupplierHost(job.sourceUrl);
      const existingChallenge = current.captchaChallenges.find(
        (item) => item.supplierHost === supplierHost
      );
      const challenge = {
        id: Number(job.id),
        productId: Number(job.productId),
        provider: String(job.provider || "fournisseur"),
        sourceUrl: String(job.sourceUrl || ""),
        targetCountry: String(job.targetCountry || ""),
        supplierHost,
        tabId: job.tabId || null,
        localStatus: "captcha_detached",
        detachedAt: Date.now(),
        lastError: "CAPTCHA confirmé — job reporté côté serveur",
      };
      if (!existingChallenge) current.captchaChallenges.push(challenge);
      current.jobs = current.jobs.filter((item) => Number(item.id) !== Number(job.id));
      for (const blocked of current.jobs) {
        if (normalizedSupplierHost(blocked.sourceUrl) !== supplierHost) continue;
        blocked.localStatus = "circuit_blocked";
        blocked.lastError = `Domaine ${supplierHost} temporairement bloqué`;
      }
      current.nextOpenAt = Date.now() + MIN_PRODUCT_INTERVAL_MS;
      current.lastError = `CAPTCHA ${challenge.provider.toUpperCase()} détaché ; passage au produit suivant.`;
      // The server has parked the job in needs_action and released its lease.
      // Keep the challenge tab for the operator, but never heartbeat it or let
      // it participate in activeJob()/MAX_QUEUE accounting.
      await saveState(current);
      current = await releaseCircuitBlockedJobs(current);
      await saveState(current);
      if (existingChallenge && job.tabId) {
        await chrome.tabs.remove(job.tabId).catch(() => undefined);
      }
      setTimeout(() => pump(), MIN_PRODUCT_INTERVAL_MS);
      return { current, completed: true };
    }
    current.nextOpenAt = Date.now() + MIN_PRODUCT_INTERVAL_MS;
    const tabId = job.tabId;
    const supplierHost = normalizedSupplierHost(job.sourceUrl);
    const resolvedChallenges = current.captchaChallenges.filter(
      (challenge) => challenge.supplierHost === supplierHost
    );
    if (resolvedChallenges.length) {
      current.captchaChallenges = current.captchaChallenges.filter(
        (challenge) => challenge.supplierHost !== supplierHost
      );
      current.captchaCircuits = current.captchaCircuits.filter(
        (circuit) => circuit.supplierHost !== supplierHost
      );
    }
    current.jobs = current.jobs.filter((item) => Number(item.id) !== Number(job.id));
    // Persist removal before closing the tab: tabs.onRemoved must never revive
    // a job that has already been accepted by the server.
    await saveState(current);
    if (tabId) await chrome.tabs.remove(tabId).catch(() => undefined);
    for (const challenge of resolvedChallenges) {
      if (challenge.tabId) await chrome.tabs.remove(challenge.tabId).catch(() => undefined);
    }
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

async function releaseCircuitBlockedJobs(current) {
  const released = [];
  for (const job of current.jobs.filter((item) => item.localStatus === "circuit_blocked")) {
    try {
      await api(`/api/supplier-monitor/jobs/${job.id}/release`, {
        method: "POST",
        body: JSON.stringify({ ticket: job.ticket }),
      });
      released.push(job);
    } catch (error) {
      if (Number(error?.status) === 409) released.push(job);
      else job.lastError = `Libération du domaine différée : ${String(error?.message || error)}`;
    }
  }
  if (!released.length) return current;
  const releasedIds = new Set(released.map((job) => Number(job.id)));
  current.jobs = current.jobs.filter((job) => !releasedIds.has(Number(job.id)));
  for (const job of released) {
    if (job.tabId) await chrome.tabs.remove(job.tabId).catch(() => undefined);
  }
  return current;
}

async function acceptObservation(current, job, observation) {
  if (observation?.resultState === "CAPTCHA_REQUIRED" && !job.captchaFirstDetectedAt) {
    job.captchaFirstDetectedAt = Date.now();
    startTimedStage(job, "retry_wait");
    job.retryOpenAt = Date.now() + CAPTCHA_CONFIRMATION_RELOAD_DELAY_MS;
    job.lastError = "CAPTCHA détecté une première fois · confirmation en cours";
    queueAudit(
      current,
      job,
      "captcha_first_detected",
      "CAPTCHA_SUSPECTED",
      "Première lecture CAPTCHA ; une seule recharge de confirmation est planifiée",
      "warning",
    );
    await saveState(current);
    setTimeout(() => pump(), CAPTCHA_CONFIRMATION_RELOAD_DELAY_MS);
    return { current, completed: false };
  }
  if (observation?.resultState === "CAPTCHA_REQUIRED") {
    observation.evidence = {
      ...(observation.evidence || {}),
      captchaConfirmations: 2,
      firstCaptchaDetectedAt: job.captchaFirstDetectedAt,
    };
    queueAudit(
      current,
      job,
      "captcha_confirmed",
      "CAPTCHA_REQUIRED",
      "CAPTCHA confirmé par deux lectures DOM séparées",
      "warning",
    );
    current = await flushAuditEvents(current);
  } else {
    job.captchaFirstDetectedAt = null;
  }
  job.pendingObservation = observation;
  return submitJob(current, job);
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
  const refreshBefore = Math.floor(Date.now() / 1000) + LEASE_REFRESH_MARGIN_SECONDS;
  for (const job of [...current.jobs]) {
    if (Number(job.leaseExpiresAt || 0) > refreshBefore) continue;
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

async function refreshServerQueue(current, force = false) {
  const now = Date.now();
  if (!force && now - lastServerQueueRefreshAt < SERVER_QUEUE_REFRESH_INTERVAL_MS) {
    if (cachedServerQueue) current.serverQueue = cachedServerQueue;
    if (cachedCaptchaCircuits) current.captchaCircuits = cachedCaptchaCircuits;
    return current;
  }
  try {
    const [queuePayload, circuitPayload] = await Promise.all([
      api("/api/supplier-monitor/queue"),
      api(`/api/supplier-monitor/captcha-circuits?workerId=${encodeURIComponent(current.workerId)}`),
    ]);
    cachedServerQueue = queuePayload.queue || null;
    cachedCaptchaCircuits = circuitPayload.captchaCircuits || [];
    lastServerQueueRefreshAt = now;
    current.serverQueue = cachedServerQueue;
    current.captchaCircuits = cachedCaptchaCircuits;
    current.lastQueueError = null;
  } catch (error) {
    if (cachedServerQueue) current.serverQueue = cachedServerQueue;
    if (cachedCaptchaCircuits) current.captchaCircuits = cachedCaptchaCircuits;
    current.lastQueueError = String(error?.message || error);
  }
  return current;
}

async function resumeCaptchaDomain(supplierHost) {
  return serialized(async () => {
    const current = await state();
    await api("/api/supplier-monitor/captcha-circuits/resume", {
      method: "POST",
      body: JSON.stringify({ workerId: current.workerId, supplierHost }),
    });
    current.captchaCircuits = current.captchaCircuits.filter(
      (circuit) => circuit.supplierHost !== supplierHost
    );
    const challenges = current.captchaChallenges.filter(
      (challenge) => challenge.supplierHost === supplierHost
    );
    current.captchaChallenges = current.captchaChallenges.filter(
      (challenge) => challenge.supplierHost !== supplierHost
    );
    current.lastError = `Reprise demandée pour ${supplierHost}.`;
    await saveState(current);
    for (const challenge of challenges) {
      if (challenge.tabId) await chrome.tabs.remove(challenge.tabId).catch(() => undefined);
    }
    schedulePump();
    return current;
  });
}

async function pump({ forceQueue = false } = {}) {
  return serialized(async () => {
    let current = await state();
    current = await refreshLeases(current);
    current = await recoverStalledJob(current);
    current = await releaseCircuitBlockedJobs(current);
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
    // Queue statistics are presentation data: do not poll them while the
    // popup is closed. MONITOR_GET_STATE refreshes them for the UI, and a
    // manual pump can still force an immediate refresh.
    if (forceQueue) current = await refreshServerQueue(current, true);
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
        schedulePump();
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
    schedulePump();
    return current;
  });
}

function diagnoseVevorCountry(snapshot) {
  const source = snapshot && typeof snapshot === "object" ? snapshot : {};
  const optionValues = Array.isArray(source.optionValues) ? source.optionValues.filter(Boolean) : [];
  const expected = String(source.expectedCountryCode || "").trim().toUpperCase();
  const hasExpected = Boolean(expected) && optionValues.includes(expected);
  const optionCount = optionValues.length;
  if (source.formVisible && hasExpected && !source.loading && optionCount > 0) {
    return { ready: true, optionCount };
  }
  if (source.loading) {
    return {
      ready: false,
      code: "COUNTRY_LOADING_TIMEOUT",
      message: "Le sélecteur du pays reste en chargement.",
      optionCount,
    };
  }
  if (source.formVisible && optionCount === 0) {
    return {
      ready: false,
      code: "COUNTRY_OPTIONS_EMPTY",
      message: "Le formulaire est visible mais aucune option de pays n'est disponible.",
      optionCount,
    };
  }
  return {
    ready: false,
    code: "COUNTRY_NOT_READY",
    message: "Le sélecteur du pays n'est pas opérationnel.",
    optionCount,
  };
}

async function pollUntilReady(options) {
  const read = options.read;
  const now = options.now;
  const pause = options.pause;
  const timeoutMs = options.timeoutMs;
  const started = now();
  let last = {
    ready: false,
    code: "COUNTRY_NOT_READY",
    message: "Le sélecteur du pays n'est pas opérationnel.",
    optionCount: 0,
  };
  for (;;) {
    last = read() || last;
    const waitedMs = now() - started;
    if (last.ready) return { ...last, ready: true, waitedMs };
    if (waitedMs >= timeoutMs) return { ...last, ready: false, waitedMs };
    await pause(Math.min(100, timeoutMs - waitedMs));
  }
}

function ensureShippingRecovery(job, operation) {
  if (!job.shippingRecovery || typeof job.shippingRecovery !== "object" || Array.isArray(job.shippingRecovery)) {
    job.shippingRecovery = {};
  }
  if (!job.shippingRecovery[operation] || typeof job.shippingRecovery[operation] !== "object") {
    job.shippingRecovery[operation] = { reloadCount: 0, maxReloads: 2, lastFailure: null };
  }
  return job.shippingRecovery[operation];
}

function decideShippingRecovery(bucket, reason) {
  bucket.lastFailure = reason;
  if (bucket.reloadCount >= bucket.maxReloads) {
    return { action: "fail", status: "UNCONFIRMED", reason };
  }
  bucket.reloadCount += 1;
  return { action: "reload", attempt: bucket.reloadCount };
}

function destinationAllowsExtraction(shipToApplied, selectedCountry, requestedCountry) {
  return shipToApplied === true && Boolean(requestedCountry) && selectedCountry === requestedCountry;
}

/* Une navigation VEVOR tient lieu de rechargement. Sinon un seul rechargement après confirmation du pays. */
function vevorReloadAfterSubmit(navigated, headerConfirmed) {
  if (navigated) return "wait";
  if (!headerConfirmed) return "unconfirmed";
  return "reload";
}

function separateRestoreFailure(observation, restoreError) {
  const error = observation && Object.prototype.hasOwnProperty.call(observation, "error") ? observation.error : null;
  return {
    observation,
    error,
    restoration: { confirmed: false, error: restoreError },
  };
}

function applyVevorShipTo(destination) {
  const COUNTRY_READY_MS = 5000;
  const DEPENDENT_READY_MS = 8000;
  const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const countryCode = String(destination?.countryCode || "").trim().toUpperCase();

  function diagnoseVevorCountry(snapshot) {
    const source = snapshot && typeof snapshot === "object" ? snapshot : {};
    const optionValues = Array.isArray(source.optionValues) ? source.optionValues.filter(Boolean) : [];
    const expected = String(source.expectedCountryCode || "").trim().toUpperCase();
    const hasExpected = Boolean(expected) && optionValues.includes(expected);
    const optionCount = optionValues.length;
    if (source.formVisible && hasExpected && !source.loading && optionCount > 0) {
      return { ready: true, optionCount };
    }
    if (source.loading) {
      return {
        ready: false,
        code: "COUNTRY_LOADING_TIMEOUT",
        message: "Le sélecteur du pays reste en chargement.",
        optionCount,
      };
    }
    if (source.formVisible && optionCount === 0) {
      return {
        ready: false,
        code: "COUNTRY_OPTIONS_EMPTY",
        message: "Le formulaire est visible mais aucune option de pays n'est disponible.",
        optionCount,
      };
    }
    return {
      ready: false,
      code: "COUNTRY_NOT_READY",
      message: "Le sélecteur du pays n'est pas opérationnel.",
      optionCount,
    };
  }

  async function pollUntilReady({ read, now, pause: wait, timeoutMs }) {
    const started = now();
    let last = {
      ready: false,
      code: "COUNTRY_NOT_READY",
      message: "Le sélecteur du pays n'est pas opérationnel.",
      optionCount: 0,
    };
    for (;;) {
      last = read() || last;
      const waitedMs = now() - started;
      if (last.ready) return { ...last, ready: true, waitedMs };
      if (waitedMs >= timeoutMs) return { ...last, ready: false, waitedMs };
      await wait(Math.min(100, timeoutMs - waitedMs));
    }
  }

  function isUsable(element) {
    if (!element || element.getClientRects().length === 0) return false;
    if (element.disabled || element.getAttribute("aria-disabled") === "true") return false;
    const style = window.getComputedStyle(element);
    return style.display !== "none" && style.visibility !== "hidden" && Number(style.opacity) !== 0;
  }

  async function waitForUsable(selector, timeoutMs) {
    const started = Date.now();
    while (Date.now() - started < timeoutMs) {
      const element = document.querySelector(selector);
      if (isUsable(element)) return element;
      await pause(100);
    }
    throw new Error(`Élément inutilisable : ${selector}`);
  }

  function countrySnapshot(form) {
    const formVisible = Boolean(form && form.getClientRects().length > 0);
    const country = form ? form.querySelector(".shipping-country") : null;
    const optionValues = [];
    if (country) {
      for (const option of country.querySelectorAll(".select_option[data-value]")) {
        const value = option.getAttribute("data-value");
        if (!value || option.matches("[disabled], [aria-disabled='true']")) continue;
        optionValues.push(value);
      }
    }
    const loading = Boolean(country && (
      country.getAttribute("aria-busy") === "true"
      || country.querySelector(".loading, .spinner, .js-loading, [aria-busy='true']")
    ));
    return { formVisible, loading, optionValues, expectedCountryCode: countryCode };
  }

  function textValue(value) {
    return String(value || "").trim();
  }

  async function whenReady(read, timeoutMs) {
    const started = Date.now();
    let value = read();
    while (!value && Date.now() - started < timeoutMs) {
      await pause(100);
      value = read();
    }
    return value || null;
  }

  async function selectWhenPresent(form, selector, openSelector, timeoutMs) {
    const started = Date.now();
    let opened = false;
    while (Date.now() - started < timeoutMs) {
      const option = form.querySelector(selector);
      if (option) {
        option.click();
        return option;
      }
      if (!opened && openSelector && Date.now() - started >= 300) {
        const opener = form.querySelector(openSelector);
        if (opener) opener.click();
        opened = true;
      }
      await pause(100);
    }
    return null;
  }

  if (!/^[A-Z]{2}$/.test(countryCode)) throw new Error("Pays de destination invalide.");

  return (async () => {
    const button = await waitForUsable(".js-btnHeadShipTo", 10000);
    let form = document.querySelector("#js-popFormShipTo");
    if (!isUsable(form)) {
      button.click();
      form = await waitForUsable("#js-popFormShipTo", 10000);
    }
    let menuOpened = false;
    const formOpenedAt = Date.now();
    const ready = await pollUntilReady({
      read: () => {
        const before = countrySnapshot(form);
        if (
          !menuOpened
          && before.formVisible
          && !before.loading
          && before.optionValues.length === 0
          && Date.now() - formOpenedAt >= 300
        ) {
          const country = form.querySelector(".shipping-country");
          if (country) country.click();
          menuOpened = true;
        }
        return diagnoseVevorCountry(before.optionValues.length === 0 && menuOpened
          ? countrySnapshot(form)
          : before);
      },
      now: () => Date.now(),
      pause,
      timeoutMs: COUNTRY_READY_MS,
    });
    if (!ready.ready) {
      return {
        ready: false,
        code: ready.code,
        message: ready.message,
        optionCount: ready.optionCount,
        waitedMs: ready.waitedMs,
      };
    }
    const option = form.querySelector(`.shipping-country .select_option[data-value="${CSS.escape(countryCode)}"]`);
    if (!option) {
      return {
        ready: false,
        code: "COUNTRY_OPTIONS_EMPTY",
        message: "Le formulaire est visible mais aucune option de pays n'est disponible.",
        optionCount: ready.optionCount || 0,
        waitedMs: ready.waitedMs,
      };
    }
    option.click();
    const confirmedCountry = await whenReady(() => {
      const value = String(form.querySelector('[name="countryCode"]')?.value || "").trim().toUpperCase();
      return value === countryCode ? value : "";
    }, DEPENDENT_READY_MS);
    if (!confirmedCountry) throw new Error("Pays incorrect : validation annulée.");

    const postalCode = textValue(destination.postalCode);
    if (postalCode) {
      const postal = await whenReady(() => {
        const input = form.querySelector('input[name="zipcode"]');
        return input && !input.disabled ? input : null;
      }, DEPENDENT_READY_MS);
      if (!postal) throw new Error("Code postal requis mais indisponible.");
      postal.value = postalCode;
      postal.dispatchEvent(new Event("input", { bubbles: true }));
      postal.dispatchEvent(new Event("change", { bubbles: true }));
      const confirmedPostal = await whenReady(() => (postal.value === postalCode ? postal.value : ""), DEPENDENT_READY_MS);
      if (!confirmedPostal) throw new Error("Code postal non confirmé.");
    }

    const provinceCode = textValue(destination.provinceCode);
    if (provinceCode) {
      const province = await selectWhenPresent(
        form,
        `#js-shipPopProvince .select_option[data-value="${CSS.escape(provinceCode)}"], .shipping-province .select_option[data-value="${CSS.escape(provinceCode)}"]`,
        "#js-shipPopProvince, .shipping-province",
        DEPENDENT_READY_MS,
      );
      if (!province) throw new Error("Province indisponible.");
      const confirmedProvince = await whenReady(() => {
        const input = String(form.querySelector('[name="provinceCode"]')?.value || "").trim();
        const selected = String(
          form.querySelector("#js-shipPopProvince .select_option.selected, .shipping-province .select_option.selected")?.getAttribute("data-value") || ""
        ).trim();
        return input === provinceCode || selected === provinceCode ? provinceCode : "";
      }, DEPENDENT_READY_MS);
      if (!confirmedProvince) throw new Error("Province non confirmée.");
    }

    const cityName = textValue(destination.cityName);
    if (cityName) {
      const started = Date.now();
      let opened = false;
      let city = null;
      while (!city && Date.now() - started < DEPENDENT_READY_MS) {
        const citySelect = form.querySelector("#js-shipPopCity");
        const scope = citySelect?.closest(".form_group") || form;
        city = scope.querySelector(`.select_option[data-value="${CSS.escape(cityName)}"]`);
        if (city) break;
        if (!opened && citySelect && Date.now() - started >= 300) {
          citySelect.click();
          opened = true;
        }
        await pause(100);
      }
      if (!city) throw new Error("Ville indisponible.");
      city.click();
      const confirmedCity = await whenReady(() => {
        const input = String(form.querySelector('[name="cityName"]')?.value || "").trim();
        const selected = String(form.querySelector("#js-shipPopCity .select_option.selected")?.getAttribute("data-value") || "").trim();
        return input === cityName || selected === cityName ? cityName : "";
      }, DEPENDENT_READY_MS);
      if (!confirmedCity) throw new Error("Ville non confirmée.");
    }

    const submit = form.querySelector('button[type="submit"]');
    if (!submit || submit.disabled) throw new Error("Bouton de validation introuvable");
    submit.click();
    return {
      submitted: true,
      ready: true,
      countryCode,
      optionCount: ready.optionCount,
      waitedMs: ready.waitedMs,
    };
  })();
}

function publicJob(job) {
  return {
    id: job.id,
    provider: job.provider,
    targetCountry: job.targetCountry,
    shipToCountry: job.executionPayload?.countryCode || null,
  };
}

/* Le pays lu dans l'en-tête. Le domaine de la boutique n'est pas une destination. */
function readVevorHeaderCountry() {
  const text = (document.querySelector(".js-btnHeadShipTo .headerQuick_v1")?.textContent || "").trim().toLowerCase();
  if (/schweiz|suisse|switzerland/.test(text)) return "CH";
  if (/deutschland|allemagne|germany/.test(text)) return "DE";
  if (/frankreich|france/.test(text)) return "FR";
  return null;
}

async function readVevorSelectedDestination(tabId) {
  const results = await chrome.scripting.executeScript({
    target: { tabId },
    func: readVevorHeaderCountry,
  });
  return results[0]?.result || null;
}

function scheduleVevorRestore(tabId, shipTo) {
  const observed = vevorObservedShipTo(typeof shipTo === "string" ? { countryCode: shipTo } : shipTo);
  if (!tabId || !observed) return;
  setTimeout(() => {
    state().then(async (current) => {
      const job = current.jobs.find((item) => Number(item.tabId) === Number(tabId));
      if (job) {
        job.restoring = true;
        job.restoreInProgress = true;
        await saveState(current);
      }
      return restoreVevorInitialDestination(tabId, observed);
    }).catch((error) => {
      console.error("[VEVOR] Restauration non confirmée", error);
    });
  }, 0);
}

async function vevorTabHost(tabId) {
  try {
    return new URL((await chrome.tabs.get(tabId)).url || "").hostname;
  } catch (error) {
    return "";
  }
}

async function recoverVevorShipping(current, job, tabId, operation, failure) {
  const bucket = ensureShippingRecovery(job, operation);
  const reason = failure?.code || "COUNTRY_NOT_READY";
  const decision = decideShippingRecovery(bucket, reason);
  console.warn("[VEVOR]", {
    host: await vevorTabHost(tabId),
    countryCode: operation === "restore"
      ? (job.initialShipTo?.countryCode || null)
      : (job.executionPayload?.countryCode || null),
    step: operation,
    waitedMs: failure?.waitedMs ?? null,
    optionCount: failure?.optionCount ?? null,
    reloadCount: bucket.reloadCount,
    code: reason,
  });
  if (decision.action === "reload") {
    startTimedStage(job, "opening");
    job.shipToPendingConfirm = false;
    job.lastError = failure?.message || reason;
    job.shippingReloadPending = true;
    if (operation === "restore") {
      job.restoring = true;
      job.restoreInProgress = false;
    } else {
      job.shipToApplied = false;
      job.restoring = false;
      job.restoreInProgress = false;
    }
    await saveState(current);
    chrome.tabs.reload(tabId).catch(() => undefined);
    return { ok: true, waitForReload: true, job: publicJob(job) };
  }
  job.shipToPendingConfirm = false;
  job.restoring = false;
  job.restoreInProgress = false;
  job.shippingReloadPending = false;
  job.lastError = failure?.message || reason;
  if (operation === "restore") {
    console.error("[VEVOR] Restauration non confirmée", failure?.message || reason);
    await saveState(current);
    return { ok: false, restored: false, error: failure?.message || reason };
  }
  scheduleVevorRestore(tabId, job.initialShipTo);
  job.shipToApplied = true;
  job.pendingObservation = unconfirmedObservation(job, reason, failure?.message || reason);
  let failed = current;
  ({ current: failed } = await submitJob(failed, job));
  await saveState(failed);
  return { ok: false, error: failure?.message || reason };
}

async function rememberInitialShipTo(job, tabId) {
  if (job.initialShipTo) return;
  let captured = null;
  try {
    captured = await executeVevorAction(tabId, "capture");
  } catch (error) {
    captured = null;
  }
  if (captured?.ready === false) {
    try {
      const headerCountry = vevorRestorationCountry(await readVevorSelectedDestination(tabId));
      if (headerCountry) job.initialShipTo = { countryCode: headerCountry };
    } catch (error) {
      job.initialShipTo = null;
    }
    job.captureFailure = job.initialShipTo ? null : captured;
    return;
  }
  job.initialShipTo = vevorObservedShipTo(captured);
  if (!job.initialShipTo) {
    try {
      const headerCountry = vevorRestorationCountry(await readVevorSelectedDestination(tabId));
      if (headerCountry) job.initialShipTo = { countryCode: headerCountry };
    } catch (error) {
      job.initialShipTo = null;
    }
  }
}

async function runShipToPayload(current, job, tabId) {
  current = await state();
  job = current.jobs.find((item) => Number(item.tabId) === Number(tabId)) || job;
  if (!job?.executionPayload || job.shipToApplied) return { ok: true, job: job ? publicJob(job) : null };
  startTimedStage(job, "applying_destination");
  job.lastError = null;
  job.shipToPendingConfirm = true;
  await saveState(current);
  if (!job.initialShipTo) {
    await rememberInitialShipTo(job, tabId);
    if (!job.initialShipTo && job.captureFailure) {
      return recoverVevorShipping(current, job, tabId, "apply", job.captureFailure);
    }
    job.initialDeliveryCountry = job.initialShipTo?.countryCode || null;
    await saveState(current);
  }
  const requested = String(job.executionPayload.countryCode || "").trim().toUpperCase();
  let navigated = false;
  const onUpdated = (updatedId, info) => {
    if (updatedId === tabId && info.status === "loading") navigated = true;
  };
  chrome.tabs.onUpdated.addListener(onUpdated);
  try {
    const results = await chrome.scripting.executeScript({
      target: { tabId },
      world: "ISOLATED",
      func: applyVevorShipTo,
      args: [job.executionPayload],
    });
    const outcome = results?.[0]?.result || null;
    if (outcome?.ready === false) return recoverVevorShipping(current, job, tabId, "apply", outcome);
    let headerConfirmed = false;
    if (!navigated) {
      try {
        const snapshot = await confirmVevorDeliveryCountry(tabId, requested, 8000);
        headerConfirmed = snapshot?.country === requested;
      } catch (error) {
        if (!vevorNavigationInterrupted(error)) throw error;
        navigated = true;
      }
    }
    const action = vevorReloadAfterSubmit(navigated, headerConfirmed);
    if (action === "unconfirmed") {
      scheduleVevorRestore(tabId, job.initialShipTo);
      job.shipToPendingConfirm = false;
      job.shipToApplied = true;
      job.pendingObservation = unconfirmedObservation(
        job,
        "DELIVERY_DESTINATION_UNCONFIRMED",
        "La destination demandée n'est pas confirmée.",
      );
      let failed = current;
      ({ current: failed } = await submitJob(failed, job));
      await saveState(failed);
      return { ok: false, error: "La destination demandée n'est pas confirmée." };
    }
    job.shipToApplied = true;
    job.shipToPendingConfirm = false;
    startTimedStage(job, "opening");
    await saveState(current);
    console.info("[VEVOR]", {
      host: await vevorTabHost(tabId),
      countryCode: requested,
      step: "apply",
      waitedMs: outcome?.waitedMs ?? null,
      optionCount: outcome?.optionCount ?? null,
      reloadCount: job.shippingRecovery?.apply?.reloadCount || 0,
      code: null,
    });
    if (action === "reload") chrome.tabs.reload(tabId).catch(() => undefined);
    return { ok: true, waitForReload: true, job: publicJob(job) };
  } catch (error) {
    const messageText = String(error?.message || error);
    if (navigated || vevorNavigationInterrupted(error)) {
      job.shipToApplied = true;
      job.shipToPendingConfirm = false;
      startTimedStage(job, "opening");
      await saveState(current);
      return { ok: true, waitForReload: true, job: publicJob(job) };
    }
    scheduleVevorRestore(tabId, job.initialShipTo);
    job.shipToPendingConfirm = false;
    job.shipToApplied = true;
    job.pendingObservation = unconfirmedObservation(job, "SHIP_TO_FAILED", messageText);
    let failed = current;
    ({ current: failed } = await submitJob(failed, job));
    await saveState(failed);
    return { ok: false, error: messageText };
  } finally {
    chrome.tabs.onUpdated.removeListener(onUpdated);
  }
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  const execute = async () => {
    if (message?.type === "SUPPLIER_PAGE_READY") {
      const current = await state();
      const job = current.jobs.find((item) => Number(item.tabId) === Number(sender.tab?.id));
      if (!job) return { ok: false };
      if (job.provider === "vevor" && job.shippingReloadPending) {
        if (message.ticket) return { ok: true, waitForReload: true, job: publicJob(job) };
        job.shippingReloadPending = false;
        await saveState(current);
      }
      if (job.provider === "vevor" && job.restoring) {
        if (!job.restoreInProgress) {
          job.restoreInProgress = true;
          await saveState(current);
          const tabId = sender.tab?.id;
          const shipTo = job.initialShipTo;
          setTimeout(() => {
            restoreVevorInitialDestination(tabId, shipTo).catch((error) => {
              console.error("[VEVOR] Restauration non confirmée", error);
            });
          }, 0);
        }
        return { ok: true, waitForReload: true, job: publicJob(job) };
      }
      if (job.executionPayload && !job.shipToApplied) {
        if (job.shipToPendingConfirm || job.localStatus === "applying_destination") {
          if (!job.pageTicket) {
            job.pageTicket = crypto.randomUUID();
            await saveState(current);
          }
          return {
            ok: true,
            waitForReload: true,
            retryWhenReady: true,
            ticket: job.pageTicket,
            job: publicJob(job),
          };
        }
        startTimedStage(job, "settling_payload");
        job.lastError = null;
        await saveState(current);
        return { ok: true, settleBeforePayload: true, job: publicJob(job) };
      }
      startTimedStage(job, "scraping");
      job.lastError = null;
      await saveState(current);
      return {
        ok: true,
        preferVisibleStock: Boolean(job.executionPayload && job.shipToApplied),
        job: publicJob(job),
      };
    }
    if (message?.type === "SUPPLIER_PAYLOAD_READY") {
      const tabId = sender.tab?.id;
      const current = await state();
      const job = current.jobs.find((item) => Number(item.tabId) === Number(tabId));
      if (!job?.executionPayload || job.shipToApplied) return { ok: true, job: job ? publicJob(job) : null };
      if (job.localStatus === "applying_destination") {
        return { ok: true, waitForReload: true, job: publicJob(job) };
      }
      startTimedStage(job, "applying_destination");
      job.lastError = null;
      await saveState(current);
      setTimeout(() => {
        runShipToPayload(current, job, tabId).catch(() => undefined);
      }, 0);
      return { ok: true, waitForReload: true, job: publicJob(job) };
    }
    if (message?.type === "SUPPLIER_RESTORE_STOREFRONT") {
      const tabId = sender.tab?.id;
      const current = await state();
      const job = current.jobs.find((item) => Number(item.tabId) === Number(tabId));
      const observed = vevorObservedShipTo(job?.initialShipTo);
      if (!observed) {
        console.error("[VEVOR] Destination initiale inconnue : restauration non tentée.");
        return { ok: false, restored: false };
      }
      scheduleVevorRestore(tabId, observed);
      return { ok: true, restored: false, requestedCountry: observed.countryCode };
    }
    if (message?.type === "SUPPLIER_OBSERVATION") {
      await serialized(async () => {
        let current = await state();
        const job = current.jobs.find(
          (item) => Number(item.id) === Number(message.jobId) && Number(item.tabId) === Number(sender.tab?.id)
        );
        if (!job) return;
        ({ current } = await acceptObservation(current, job, message.observation));
        await saveState(current);
      });
      schedulePump();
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
      schedulePump();
      return { ok: true };
    }
    if (message?.type === "MONITOR_GET_STATE") {
      const current = await state();
      await refreshServerQueue(current, false);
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
            startTimedStage(job, "queued");
            job.lastError = null;
          }
        }
        if (!current.paused) current.lastError = null;
        await saveState(current);
        for (const tabId of tabsToClose) {
          await chrome.tabs.remove(tabId).catch(() => undefined);
        }
        if (!current.paused) schedulePump();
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
      schedulePump();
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
      schedulePump();
      return { ok: true };
    }
    if (message?.type === "MONITOR_RELEASE_JOB") {
      return { ok: true, state: await releaseJob(message.jobId) };
    }
    if (message?.type === "MONITOR_DISMISS_CAPTCHA") {
      return serialized(async () => {
        const current = await state();
        const challenge = current.captchaChallenges.find(
          (item) => Number(item.id) === Number(message.jobId)
        );
        if (!challenge) return { ok: true, state: current };
        current.captchaChallenges = current.captchaChallenges.filter(
          (item) => Number(item.id) !== Number(message.jobId)
        );
        await saveState(current);
        if (challenge.tabId) await chrome.tabs.remove(challenge.tabId).catch(() => undefined);
        return { ok: true, state: current };
      });
    }
    if (message?.type === "MONITOR_RESUME_CAPTCHA_DOMAIN") {
      return { ok: true, state: await resumeCaptchaDomain(String(message.supplierHost || "")) };
    }
    if (message?.type === "MONITOR_PUMP") return { ok: true, state: await pump({ forceQueue: true }) };
    return { ok: false };
  };
  execute().then(sendResponse).catch((error) => sendResponse({ ok: false, error: String(error?.message || error) }));
  return true;
});

chrome.tabs.onRemoved.addListener((tabId) => {
  serialized(async () => {
    let current = await state();
    const detached = current.captchaChallenges.find((item) => Number(item.tabId) === Number(tabId));
    if (detached) {
      current.captchaChallenges = current.captchaChallenges.filter(
        (item) => Number(item.tabId) !== Number(tabId)
      );
      await saveState(current);
      return;
    }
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
  }).then(() => schedulePump());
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

const VEVOR_TEST_URL = "https://www.vevor.de/vakuumpumpe-c_11109/vevor-vakuumpumpe-mit-manometer-4-5-cfm-127-l-min-250-w-1-stufige-drehschieber-unterdruckpumpe-manometer-set-fuer-r134a-r22-r410a-r1234yf-r32-mit-tragetasche-fuer-kfz-klimaanlagen-p_010514984858";
const VEVOR_TEST_PAYLOAD_KEY = "vevorTestPayload";
const SWISS_TEST_ADDRESS = Object.freeze({
  countryCode: "CH",
  postalCode: "8774",
  provinceCode: "GL",
  cityName: "Leuggelbach",
});
let vevorManualTestRunning = false;

function vevorPause(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function vevorStorefrontCountry(url) {
  const host = new URL(url).hostname.toLowerCase().replace(/^www\./, "");
  if (host === "vevor.de") return "DE";
  if (host === "vevor.fr") return "FR";
  if (host === "vevor.com") return "US";
  if (host === "vevor.co.uk") return "GB";
  return null;
}

/* Code réellement lu. Le pays du domaine n'est pas une valeur de repli. */
function vevorRestorationCountry(initialDeliveryCountry) {
  const code = String(initialDeliveryCountry || "").trim().toUpperCase();
  return /^[A-Z]{2}$/.test(code) ? code : null;
}

/* Conserve uniquement les champs du formulaire qui étaient déjà renseignés. */
function vevorObservedShipTo(snapshot) {
  const source = snapshot && typeof snapshot === "object" ? snapshot : {};
  const countryCode = vevorRestorationCountry(source.countryCode);
  if (!countryCode) return null;
  const observed = { countryCode };
  for (const key of ["postalCode", "provinceCode", "cityName"]) {
    const value = String(source[key] || "").trim();
    if (value) observed[key] = value;
  }
  return observed;
}

function vevorNavigationInterrupted(error) {
  return /removed|invalidated|closed|frame|context|navigat/i.test(String(error?.message || error));
}

/* Action exécutée dans la page. Elle ne ferme sur aucune variable du service worker. */
async function vevorShippingPageAction(action, countryCode, address) {
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  function displayedCountry() {
    const text = (document.querySelector(".js-btnHeadShipTo .headerQuick_v1")?.textContent || "").trim().toLowerCase();
    if (/schweiz|suisse|switzerland/.test(text)) return "CH";
    if (/deutschland|allemagne|germany/.test(text)) return "DE";
    if (/frankreich|france/.test(text)) return "FR";
    return null;
  }

  function observedShipTo(form) {
    const inputValue = (name) => String(form.querySelector(`[name="${name}"]`)?.value || "").trim();
    const selectedValue = (selector) => String(form.querySelector(selector)?.getAttribute("data-value") || "").trim();
    const snapshot = {};
    const observedCountry = inputValue("countryCode") || selectedValue(".shipping-country .select_option.selected");
    const postalCode = inputValue("zipcode");
    const provinceCode = inputValue("provinceCode")
      || selectedValue("#js-shipPopProvince .select_option.selected, .shipping-province .select_option.selected");
    const cityName = inputValue("cityName") || selectedValue("#js-shipPopCity .select_option.selected");
    if (observedCountry) snapshot.countryCode = observedCountry;
    if (postalCode) snapshot.postalCode = postalCode;
    if (provinceCode) snapshot.provinceCode = provinceCode;
    if (cityName) snapshot.cityName = cityName;
    return snapshot;
  }

  if (action === "state") {
    return { readyState: document.readyState, country: displayedCountry(), url: location.href };
  }

  function isUsable(element) {
    if (!element || element.getClientRects().length === 0) return false;
    if (element.disabled || element.getAttribute("aria-disabled") === "true") return false;
    const style = window.getComputedStyle(element);
    return style.display !== "none" && style.visibility !== "hidden" && Number(style.opacity) !== 0;
  }

  async function waitForUsable(selector, timeout = 10000) {
    const started = Date.now();
    while (Date.now() - started < timeout) {
      const element = document.querySelector(selector);
      if (isUsable(element)) return element;
      await sleep(100);
    }
    throw new Error(`Élément inutilisable : ${selector}`);
  }

  if (action === "capture") {
    const button = await waitForUsable(".js-btnHeadShipTo");
    let form = document.querySelector("#js-popFormShipTo");
    if (!isUsable(form)) {
      button.click();
      form = await waitForUsable("#js-popFormShipTo");
    }
    const started = Date.now();
    let snapshot = observedShipTo(form);
    while (!snapshot.countryCode && Date.now() - started < 5000) {
      await sleep(100);
      snapshot = observedShipTo(form);
    }
    if (isUsable(document.querySelector("#js-popFormShipTo"))) button.click();
    if (!snapshot.countryCode) {
      return {
        ready: false,
        code: "COUNTRY_NOT_READY",
        message: "Le sélecteur du pays n'est pas opérationnel.",
        optionCount: 0,
        waitedMs: Date.now() - started,
      };
    }
    return snapshot;
  }

  if (action === "switch") {
    throw new Error("Le changement de destination passe par applyVevorShipTo.");
  }

  if (action === "extract") {
    const parser = window.W3LineVevorParser;
    if (!parser?.extract) throw new Error("Parseur VEVOR indisponible");
    const result = parser.extract(document, location.href);
    return {
      deliveryCountry: displayedCountry(),
      result,
      displayedPrice: typeof result?.price === "number"
        ? result.price
        : ((/[.,]/.test(String(result?.evidence?.priceText || "")) && parser.parseMoney)
          ? parser.parseMoney(result.evidence.priceText)
          : null),
      offerScope: vevorJsonLdOfferScope(),
      observedAt: new Date().toISOString(),
    };
  }

  /* Le JSON-LD VEVOR ne porte pas le pays de livraison. On note seulement s'il le cite. */
  function vevorJsonLdOfferScope() {
    const offers = [];
    const walk = (value) => {
      if (Array.isArray(value)) {
        value.forEach(walk);
        return;
      }
      if (!value || typeof value !== "object") return;
      const types = Array.isArray(value["@type"]) ? value["@type"] : [value["@type"]];
      if (types.some((item) => String(item || "").toLowerCase() === "product")) {
        const list = Array.isArray(value.offers) ? value.offers : [value.offers];
        for (const offer of list) {
          if (!offer || typeof offer !== "object") continue;
          const region = JSON.stringify({
            eligibleRegion: offer.eligibleRegion || null,
            areaServed: offer.areaServed || null,
            availableAtOrFrom: offer.availableAtOrFrom || null,
            shippingDetails: offer.shippingDetails || null,
          });
          offers.push({
            sku: value.sku || offer.sku || null,
            url: value.url || offer.url || null,
            availability: offer.availability || null,
            price: offer.price ?? null,
            namesDeliveryCountry: /switzerland|schweiz|suisse|"CH"/i.test(region),
          });
        }
      }
      Object.values(value).forEach(walk);
    };
    for (const script of document.querySelectorAll("script[type='application/ld+json']")) {
      try { walk(JSON.parse(script.textContent || "")); } catch { /* script illisible */ }
    }
    return {
      offerCount: offers.length,
      first: offers[0] || null,
      namesDeliveryCountry: offers.some((offer) => offer.namesDeliveryCountry),
    };
  }

  throw new Error(`Action inconnue : ${action}`);
}

/* Injecte une action dans l'onglet. Le code injecté ne reçoit que ses arguments. */
async function executeVevorAction(tabId, action, countryCode = null, address = null) {
  const results = await chrome.scripting.executeScript({
    target: { tabId },
    world: "ISOLATED",
    func: vevorShippingPageAction,
    args: [action, countryCode, address],
  });
  return results[0]?.result;
}

/* Attend le statut complete de l'onglet. Ce statut n'est pas le pays de livraison. */
function waitForVevorTabComplete(tabId, timeout = 30000) {
  return new Promise((resolve, reject) => {
    let settled = false;
    const finish = (error) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      chrome.tabs.onUpdated.removeListener(onUpdated);
      if (error) reject(error);
      else resolve();
    };
    const timer = setTimeout(() => finish(new Error("Délai dépassé en attendant le chargement de l'onglet")), timeout);
    const onUpdated = (updatedId, info) => {
      if (updatedId === tabId && info.status === "complete") finish();
    };
    chrome.tabs.onUpdated.addListener(onUpdated);
    chrome.tabs.get(tabId).then((tab) => {
      if (tab.status === "complete") finish();
    }).catch((error) => finish(error));
  });
}

/* Relit le pays affiché pendant une navigation, sans nouveau clic de validation. */
async function readVevorDeliveryState(tabId, timeout = 20000) {
  const started = Date.now();
  let lastError = null;
  while (Date.now() - started < timeout) {
    try {
      const tab = await chrome.tabs.get(tabId);
      if (tab.status !== "complete") {
        await vevorPause(400);
        continue;
      }
      const snapshot = await executeVevorAction(tabId, "state");
      if (snapshot) return snapshot;
    } catch (error) {
      lastError = error;
      if (!vevorNavigationInterrupted(error)) throw error;
    }
    await vevorPause(400);
  }
  throw lastError || new Error("Lecture du pays de livraison impossible");
}

/* Confirme le pays dans l'en-tête. Une injection interrompue par la navigation n'est pas une réussite. */
async function confirmVevorDeliveryCountry(tabId, countryCode, timeout = 20000) {
  await waitForVevorTabComplete(tabId).catch(() => undefined);
  const started = Date.now();
  let lastCountry = null;
  while (Date.now() - started < timeout) {
    try {
      const snapshot = await readVevorDeliveryState(tabId, 5000);
      lastCountry = snapshot.country;
      if (snapshot.country === countryCode) return snapshot;
    } catch (error) {
      if (!vevorNavigationInterrupted(error)) throw error;
    }
    await vevorPause(500);
  }
  throw new Error(`Pays ${countryCode} non confirmé dans l'en-tête (affiché : ${lastCountry || "inconnu"})`);
}

/* Une validation. L'adresse complète n'est passée que pour l'essai suisse de secours. */
async function switchVevorDeliveryCountry(tabId, countryCode, address = null) {
  const destination = { countryCode };
  if (address && typeof address === "object") {
    for (const key of ["postalCode", "provinceCode", "cityName"]) {
      if (address[key]) destination[key] = address[key];
    }
  }
  let outcome = null;
  try {
    const results = await chrome.scripting.executeScript({
      target: { tabId },
      world: "ISOLATED",
      func: applyVevorShipTo,
      args: [destination],
    });
    outcome = results?.[0]?.result || null;
  } catch (error) {
    if (!vevorNavigationInterrupted(error)) throw error;
    outcome = { submitted: true, navigated: true };
  }
  if (outcome?.ready === false) {
    const failure = new Error(outcome.message || "Le sélecteur du pays n'est pas opérationnel.");
    failure.shipping = outcome;
    throw failure;
  }
  return confirmVevorDeliveryCountry(tabId, countryCode);
}

async function clearVevorRestoreFlag(tabId) {
  const current = await state();
  const job = current.jobs.find((item) => Number(item.tabId) === Number(tabId));
  if (!job || (!job.restoring && !job.restoreInProgress)) return;
  job.restoring = false;
  job.restoreInProgress = false;
  await saveState(current);
}

/* Confirme le pays de l'en-tête. Le code postal et la ville ne sont pas relus dans cet en-tête. */
async function restoreVevorInitialDestination(tabId, shipTo, recoveryBucket = null) {
  const observed = vevorObservedShipTo(typeof shipTo === "string" ? { countryCode: shipTo } : shipTo);
  if (!observed) throw new Error("Destination initiale non lue.");
  let shown = null;
  try {
    shown = await readVevorSelectedDestination(tabId);
  } catch (error) {
    if (!vevorNavigationInterrupted(error)) throw error;
  }
  if (shown === observed.countryCode) {
    await clearVevorRestoreFlag(tabId);
    return { confirmed: true, requestedCountry: observed.countryCode, shipTo: observed, headerConfirmed: "country" };
  }
  try {
    await switchVevorDeliveryCountry(tabId, observed.countryCode, observed);
    await clearVevorRestoreFlag(tabId);
    return { confirmed: true, requestedCountry: observed.countryCode, shipTo: observed, headerConfirmed: "country" };
  } catch (error) {
    if (!error?.shipping || error.shipping.ready !== false) throw error;
    if (recoveryBucket) {
      const decision = decideShippingRecovery(recoveryBucket, error.shipping.code || "COUNTRY_NOT_READY");
      console.warn("[VEVOR]", {
        countryCode: observed.countryCode,
        step: "restore",
        waitedMs: error.shipping.waitedMs ?? null,
        optionCount: error.shipping.optionCount ?? null,
        reloadCount: recoveryBucket.reloadCount,
        code: error.shipping.code || "COUNTRY_NOT_READY",
      });
      if (decision.action !== "reload") throw error;
      await chrome.tabs.reload(tabId);
      await waitForVevorTabComplete(tabId);
      return restoreVevorInitialDestination(tabId, observed, recoveryBucket);
    }
    const current = await state();
    const job = current.jobs.find((item) => Number(item.tabId) === Number(tabId));
    if (!job) throw error;
    await recoverVevorShipping(current, job, tabId, "restore", error.shipping);
    return { confirmed: false, pendingReload: true, requestedCountry: observed.countryCode, shipTo: observed };
  }
}

async function switchVevorCountryWithRecovery(tabId, countryCode, address, bucket) {
  for (;;) {
    try {
      return await switchVevorDeliveryCountry(tabId, countryCode, address);
    } catch (error) {
      if (!error?.shipping || error.shipping.ready !== false) throw error;
      const decision = decideShippingRecovery(bucket, error.shipping.code || "COUNTRY_NOT_READY");
      console.warn("[VEVOR]", {
        countryCode,
        step: "switch",
        waitedMs: error.shipping.waitedMs ?? null,
        optionCount: error.shipping.optionCount ?? null,
        reloadCount: bucket.reloadCount,
        code: error.shipping.code || "COUNTRY_NOT_READY",
      });
      if (decision.action !== "reload") throw error;
      await chrome.tabs.reload(tabId);
      await waitForVevorTabComplete(tabId);
    }
  }
}

/* « nicht auf lager » contient « auf lager » : on retire la rupture avant de chercher un stock. */
function vevorVisibleStock(text) {
  const lower = String(text || "").toLowerCase();
  const seesOut = /nicht auf lager|out of stock|sold out|unavailable|ausverkauft|rupture de stock|épuisé|epuise|indisponible/.test(lower);
  const remainder = lower
    .replace(/nicht auf lager/g, " ")
    .replace(/nicht verfügbar/g, " ")
    .replace(/out of stock/g, " ")
    .replace(/sold out/g, " ")
    .replace(/ausverkauft/g, " ")
    .replace(/rupture de stock/g, " ")
    .replace(/épuisé|epuise/g, " ")
    .replace(/indisponible/g, " ")
    .replace(/unavailable/g, " ");
  const seesIn = /\bin stock\b|auf lager|en stock|available now|verfügbar|(?<!in)disponible/.test(remainder);
  return { seesOut, seesIn };
}

function vevorPriceSnapshot(extracted) {
  const evidence = extracted?.result?.evidence || {};
  const visible = Number.isFinite(evidence.visiblePrice)
    ? evidence.visiblePrice
    : (Number.isFinite(extracted?.displayedPrice) ? extracted.displayedPrice : null);
  return {
    visible,
    openGraph: Number.isFinite(evidence.openGraphPrice) ? evidence.openGraphPrice : null,
    jsonLd: Number.isFinite(evidence.jsonLdPrice) ? evidence.jsonLdPrice : null,
    openGraphCurrency: evidence.openGraphCurrency || null,
    priceSourcesAgree: evidence.priceSourcesAgree ?? null,
  };
}

function vevorSameAmount(left, right) {
  return typeof left === "number" && typeof right === "number" && Math.abs(left - right) <= 0.01;
}

function vevorProductFromExtract(extracted, priceBeforeSwitch = null) {
  const result = extracted?.result || {};
  const evidence = { ...(result.evidence || {}) };
  const { seesOut, seesIn } = vevorVisibleStock(evidence.availabilityText);
  const deliveryConfirmed = extracted?.deliveryCountry === "CH";
  const displayedPrice = Number.isFinite(extracted?.displayedPrice) ? extracted.displayedPrice : null;
  const before = priceBeforeSwitch && typeof priceBeforeSwitch === "object"
    ? priceBeforeSwitch
    : { visible: Number.isFinite(priceBeforeSwitch) ? priceBeforeSwitch : null, openGraph: null, jsonLd: null };
  const after = vevorPriceSnapshot(extracted);
  const jsonLdScopedToDelivery = extracted?.offerScope?.namesDeliveryCountry === true;
  const jsonLdSaysAvailable = evidence.availabilitySource === "json_ld" && result.available === true;
  let resultState = "UNCONFIRMED";
  let available = null;
  let quantity = null;
  evidence.visibleOutOfStock = seesOut;
  evidence.visibleInStock = seesIn;
  evidence.jsonLdScopedToDelivery = jsonLdScopedToDelivery;
  evidence.stockSignalIgnoredBecause = "inventaire du HTML, sans lien avec la destination";
  evidence.priceBeforeDestinationChange = before;
  evidence.priceAfterDestinationChange = after;
  const visibleChanged = !vevorSameAmount(before.visible, after.visible)
    && before.visible != null && after.visible != null;
  const metadataUnchanged = (vevorSameAmount(before.openGraph, after.openGraph) && before.openGraph != null)
    || (vevorSameAmount(before.jsonLd, after.jsonLd) && before.jsonLd != null);
  if (displayedPrice !== null) {
    evidence.priceSourceUsed = "product_dom";
    evidence.priceRereadAfterDeliveryChange = true;
    evidence.priceUnchangedFromInitial = vevorSameAmount(before.visible, displayedPrice);
  } else if (result.price != null) {
    evidence.priceSourceUsed = null;
    evidence.priceRejected = "prix JSON-LD non relu dans la page après le changement de pays";
  }
  if (evidence.priceSourcesAgree === false || (visibleChanged && metadataUnchanged)) {
    evidence.priceAmbiguous = true;
    if (visibleChanged && metadataUnchanged) {
      evidence.metadataUnchangedAfterDestinationChange = true;
    }
  }
  if (!deliveryConfirmed || result.ok !== true) {
    resultState = "UNCONFIRMED";
  } else if (result.available === false) {
    resultState = "CONFIRMED_UNAVAILABLE";
    available = false;
    quantity = 0;
    evidence.availabilityDecision = "parser";
  } else if (result.available === true && displayedPrice !== null) {
    resultState = "CONFIRMED_AVAILABLE";
    available = true;
    quantity = 1;
    evidence.availabilityDecision = "parser";
  } else {
    resultState = "UNCONFIRMED";
  }
  return {
    title: result.title || null,
    price: displayedPrice,
    currency: result.site?.currency || (displayedPrice !== null ? "EUR" : null),
    available,
    quantity,
    resultState,
    evidence,
  };
}

/* Test manuel, hors file et sans appel au serveur. Le monitoring doit être en pause. */
async function testVevorShipping(url = VEVOR_TEST_URL) {
  if (vevorManualTestRunning) throw new Error("Un test de livraison VEVOR est déjà en cours.");
  const current = await state();
  if (!current.paused) throw new Error("Mets le monitoring en pause avant testVevorShipping().");
  const targetUrl = String(url || VEVOR_TEST_URL);
  const storefrontCountry = vevorStorefrontCountry(targetUrl);
  if (!storefrontCountry) throw new Error("Le test accepte seulement une URL vevor.de ou vevor.fr.");
  vevorManualTestRunning = true;
  let tabId = null;
  let switchAttempted = false;
  let deliveryCountryConfirmed = false;
  let initialDeliveryCountry = null;
  let initialShipTo = null;
  let product = {
    title: null,
    price: null,
    currency: "EUR",
    available: null,
    quantity: null,
    resultState: "UNCONFIRMED",
    evidence: {},
  };
  let testError = null;
  const restoration = { requestedCountry: null, confirmed: false, error: null };
  const applyRecovery = { reloadCount: 0, maxReloads: 2, lastFailure: null };
  const restoreRecovery = { reloadCount: 0, maxReloads: 2, lastFailure: null };
  try {
    const tab = await chrome.tabs.create({ url: targetUrl, active: true });
    tabId = tab.id;
    await waitForVevorTabComplete(tabId);
    const initial = await readVevorDeliveryState(tabId);
    initialDeliveryCountry = initial.country;
    try {
      initialShipTo = vevorObservedShipTo(await executeVevorAction(tabId, "capture"));
    } catch (error) {
      console.warn("[VEVOR TEST] Adresse initiale non lue.", error);
    }
    if (initialShipTo?.countryCode) initialDeliveryCountry = initialShipTo.countryCode;
    else if (vevorRestorationCountry(initialDeliveryCountry)) {
      initialShipTo = { countryCode: vevorRestorationCountry(initialDeliveryCountry) };
    }
    restoration.requestedCountry = initialShipTo?.countryCode || null;
    restoration.shipTo = initialShipTo;
    let priceBeforeSwitch = null;
    try {
      priceBeforeSwitch = vevorPriceSnapshot(await executeVevorAction(tabId, "extract"));
    } catch (error) {
      console.warn("[VEVOR TEST] Prix initial non lu.", error);
    }
    switchAttempted = true;
    try {
      await switchVevorCountryWithRecovery(tabId, "CH", null, applyRecovery);
    } catch (simpleError) {
      if (simpleError?.shipping?.ready === false) throw simpleError;
      console.warn("[VEVOR TEST] Pays seul non confirmé, essai avec l'adresse suisse de test.", simpleError);
      await switchVevorCountryWithRecovery(tabId, "CH", SWISS_TEST_ADDRESS, applyRecovery);
    }
    deliveryCountryConfirmed = true;
    const extracted = await executeVevorAction(tabId, "extract");
    if (extracted?.deliveryCountry !== "CH") {
      deliveryCountryConfirmed = false;
      throw new Error("La mesure a été lue sans confirmation du pays de livraison CH.");
    }
    product = vevorProductFromExtract(extracted, priceBeforeSwitch);
  } catch (error) {
    testError = String(error?.message || error);
    console.error("[VEVOR TEST]", error);
  } finally {
    if (switchAttempted && tabId !== null) {
      if (!restoration.requestedCountry) {
        restoration.confirmed = false;
        restoration.error = "Destination initiale non lue : restauration non tentée.";
      } else {
        try {
          await chrome.tabs.get(tabId);
          const restored = await restoreVevorInitialDestination(tabId, initialShipTo, restoreRecovery);
          restoration.confirmed = restored.confirmed === true;
          if (restored.pendingReload) restoration.confirmed = false;
        } catch (error) {
          const separated = separateRestoreFailure(product, String(error?.message || error));
          restoration.confirmed = separated.restoration.confirmed;
          restoration.error = separated.restoration.error;
          console.error("[VEVOR TEST] Restauration non confirmée", error);
        }
      }
    }
    vevorManualTestRunning = false;
  }
  const payload = {
    source: "vevor",
    mode: "manual_shipping_test",
    url: targetUrl,
    storefrontCountry,
    testedDeliveryCountry: "CH",
    initialDeliveryCountry,
    initialShipTo,
    deliveryCountryConfirmed,
    product,
    restoration,
    error: testError,
    observedAt: new Date().toISOString(),
  };
  await chrome.storage.local.set({ [VEVOR_TEST_PAYLOAD_KEY]: payload });
  console.log("[VEVOR TEST] PAYLOAD FINAL");
  console.log(JSON.stringify(payload, null, 2));
  return payload;
}

globalThis.testVevorShipping = testVevorShipping;
