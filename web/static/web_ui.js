const WorkspaceUI = (() => {
  const html = document.documentElement;
  let overlay;
  let fetchCount = 0;
  let clickArmedUntil = 0;
  let loadingControl = null;
  let pageReady = false;

  function ensureOverlay() {
    if (overlay || !document.body) return overlay;
    overlay = document.createElement("div");
    overlay.className = "app-loader-overlay";
    overlay.hidden = !html.classList.contains("is-app-loading");
    const spinner = document.createElement("div");
    spinner.className = "app-spinner";
    spinner.setAttribute("role", "status");
    spinner.setAttribute("aria-live", "polite");
    spinner.setAttribute("aria-label", "Loading");
    overlay.append(spinner);
    document.body.prepend(overlay);
    return overlay;
  }

  function setOverlay(visible) {
    const node = ensureOverlay();
    if (!node) return;
    node.hidden = !visible;
  }

  function startPage() {
    sessionStorage.setItem("ws-nav-loading", "1");
    html.classList.add("is-app-loading", "is-app-busy");
    html.setAttribute("aria-busy", "true");
    setOverlay(true);
  }

  function stopPage() {
    sessionStorage.removeItem("ws-nav-loading");
    html.classList.remove("is-app-loading");
    setOverlay(false);
    if (fetchCount === 0) {
      clearControl();
      html.classList.remove("is-app-busy");
      html.removeAttribute("aria-busy");
    }
  }

  function startFetch() {
    fetchCount += 1;
    html.classList.add("is-app-busy");
    html.setAttribute("aria-busy", "true");
    if (!pageReady) {
      html.classList.add("is-app-loading");
      setOverlay(true);
    }
  }

  function stopFetch() {
    fetchCount = Math.max(0, fetchCount - 1);
    if (fetchCount !== 0) return;
    clearControl();
    if (!pageReady) {
      pageReady = true;
      stopPage();
      return;
    }
    if (!html.classList.contains("is-app-loading")) {
      html.classList.remove("is-app-busy");
      html.removeAttribute("aria-busy");
    }
  }

  function markControl(node) {
    if (!(node instanceof Element)) return;
    clearControl();
    loadingControl = node;
    node.classList.add("is-loading");
  }

  function clearControl() {
    if (!loadingControl) return;
    loadingControl.classList.remove("is-loading");
    loadingControl = null;
  }

  function isModifiedClick(event) {
    return event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0;
  }

  function isInternalNavigation(link) {
    if (!(link instanceof HTMLAnchorElement)) return false;
    if (link.target && link.target !== "_self") return false;
    if (link.hasAttribute("download")) return false;
    let url;
    try {
      url = new URL(link.href, location.href);
    } catch {
      return false;
    }
    if (url.origin !== location.origin || url.protocol === "javascript:") return false;
    if (url.pathname === location.pathname && url.search === location.search) return false;
    return true;
  }

  function shouldSkipControl(node) {
    if (!(node instanceof Element) || node.hasAttribute("disabled")) return true;
    if (node.closest("[data-local-action]")) return true;
    if (node instanceof HTMLAnchorElement) return true;
    if (node.closest("a[target='_blank'], .detail-actions, .review-actions, .review-detail-actions")) return true;
    if (node.classList.contains("password-toggle")) return true;
    if (node.classList.contains("listing-tab")) return true;
    if (node.classList.contains("detail-close")) return true;
    if (node.classList.contains("markup-rest") || node.classList.contains("price-rest")) return true;
    if (node.closest(".markup-segmented")) return true;
    if (node.closest(".markup-undo")) return true;
    if (node.closest(".listing-tabs")) return true;
    if (node.getAttribute("value") === "cancel") return true;
    return false;
  }

  function armClick() {
    clickArmedUntil = Date.now() + 1500;
  }

  function settleIfIdle() {
    ensureOverlay();
    if (pageReady || fetchCount > 0) return;
    pageReady = true;
    stopPage();
  }

  document.addEventListener("click", (event) => {
    if (isModifiedClick(event)) return;
    const link = event.target.closest("a[href]");
    if (link && isInternalNavigation(link)) {
      startPage();
      return;
    }
    const control = event.target.closest("button, .primary-button, .secondary-button, .danger-button");
    if (!control || shouldSkipControl(control)) return;
    armClick();
    markControl(control);
    if (control.id === "logoutButton" || control.id === "loginButton") startPage();
  }, true);

  document.addEventListener("submit", (event) => {
    const submitter = event.submitter || event.target.querySelector("button[type='submit'], .primary-button");
    if (submitter && !shouldSkipControl(submitter)) {
      armClick();
      markControl(submitter);
    }
    if (event.target && event.target.id === "loginForm") startPage();
  }, true);

  const originalFetch = window.fetch.bind(window);
  window.fetch = function (...args) {
    const holdPage = !pageReady;
    const fromClick = Date.now() < clickArmedUntil;
    if (holdPage || fromClick) startFetch();
    return Promise.resolve(originalFetch(...args)).finally(() => {
      if (holdPage || fromClick) stopFetch();
    });
  };

  window.addEventListener("pageshow", (event) => {
    if (event.persisted) {
      fetchCount = 0;
      clearControl();
      pageReady = true;
      stopPage();
      return;
    }
    requestAnimationFrame(() => requestAnimationFrame(settleIfIdle));
  });
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => {
      requestAnimationFrame(() => requestAnimationFrame(settleIfIdle));
    });
  } else {
    requestAnimationFrame(() => requestAnimationFrame(settleIfIdle));
  }

  return { startPage, stopPage, startFetch, stopFetch };
})();

const WorkspaceSyncStatus = (() => {
  const states = new Map();
  const timers = new Map();
  const waiters = new Map();
  const POLL_ACTIVE_MS = 4000;
  const POLL_IDLE_MS = 30000;

  function storageKey(shopId) {
    return `workspace-sync-status:${shopId}`;
  }

  function storedState(shopId) {
    try {
      const value = JSON.parse(sessionStorage.getItem(storageKey(shopId)) || "null");
      return value && typeof value === "object" ? value : null;
    } catch {
      return null;
    }
  }

  function normalize(shopId, payload) {
    const progress = payload?.progress || {};
    return {
      shopId: Number(shopId),
      jobId: payload?.jobId || null,
      inProgress: Boolean(payload?.inProgress || ["queued", "running"].includes(payload?.status)),
      status: payload?.status || "idle",
      type: payload?.type || "price_stock",
      scope: payload?.scope || null,
      startedAt: payload?.startedAt || null,
      lastCompletedAt: payload?.lastCompletedAt || null,
      progress: {
        done: Math.max(0, Number(progress.done) || 0),
        total: Math.max(0, Number(progress.total) || 0),
      },
      updatedCount: Math.max(0, Number(payload?.updatedCount) || 0),
      eligibleCount: Math.max(0, Number(payload?.eligibleCount) || 0),
      requestedCount: Math.max(
        0,
        Number(payload?.requestedCount) || Number(progress.total) || 0,
      ),
      excludedCount: Math.max(0, Number(payload?.excludedCount) || 0),
      error: payload?.error || null,
    };
  }

  function showToast(message, tone = "success") {
    const toast = document.createElement("div");
    toast.className = `workspace-toast ${tone}`;
    toast.setAttribute("role", "status");
    toast.textContent = message;
    document.body.append(toast);
    requestAnimationFrame(() => toast.classList.add("visible"));
    window.setTimeout(() => {
      toast.classList.remove("visible");
      window.setTimeout(() => toast.remove(), 250);
    }, 5000);
  }

  function ensureBadge(shopId) {
    const actions = document.querySelector(".account-actions");
    if (!actions) return null;
    let badge = actions.querySelector(".global-sync-badge");
    if (!badge) {
      badge = document.createElement("a");
      badge.className = "global-sync-badge";
      badge.hidden = true;
      badge.href = `/shops/${shopId}/listings`;
      const dot = document.createElement("span");
      dot.className = "global-sync-dot";
      dot.setAttribute("aria-hidden", "true");
      const label = document.createElement("span");
      label.className = "global-sync-label";
      badge.append(dot, label);
      actions.prepend(badge);
    }
    return badge;
  }

  function render(state) {
    const badge = ensureBadge(state.shopId);
    if (!badge) return;
    const failed = state.status === "failed";
    badge.hidden = !state.inProgress && !failed;
    badge.classList.toggle("failed", failed);
    badge.href = failed ? `/shops/${state.shopId}/activity` : `/shops/${state.shopId}/listings`;
    const progress = state.progress.total
      ? ` · ${state.progress.done}/${state.progress.total}`
      : "";
    badge.querySelector(".global-sync-label").textContent = failed
      ? `Échec de synchronisation · Shop #${state.shopId}`
      : `Shop #${state.shopId} · Synchronisation en cours${progress}`;
  }

  function publish(shopId, payload) {
    const previous = states.get(shopId) || storedState(shopId);
    const state = normalize(shopId, payload);
    states.set(shopId, state);
    sessionStorage.setItem(storageKey(shopId), JSON.stringify(state));
    render(state);
    document.dispatchEvent(new CustomEvent("workspace:sync-status", { detail: state }));
    if (previous?.inProgress && !state.inProgress && state.status === "completed" && !/\/listings\/?$/.test(location.pathname)) {
      const count = state.updatedCount || state.progress.total;
      showToast(`Synchronisation terminée · ${count} annonce(s) mise(s) à jour`);
    }
    const pending = waiters.get(shopId) || [];
    if (!state.inProgress) {
      for (const waiter of pending) {
        if (!waiter.jobId || !state.jobId || waiter.jobId === state.jobId) waiter.resolve(state);
      }
      waiters.set(shopId, pending.filter((waiter) => waiter.jobId && state.jobId && waiter.jobId !== state.jobId));
    }
    schedule(shopId, state.inProgress ? POLL_ACTIVE_MS : POLL_IDLE_MS);
    return state;
  }

  function schedule(shopId, delay) {
    window.clearTimeout(timers.get(shopId));
    timers.set(shopId, window.setTimeout(() => refresh(shopId), delay));
  }

  async function refresh(shopId) {
    try {
      const response = await fetch(`/api/shops/${shopId}/sync/status`, { credentials: "same-origin" });
      if (response.status === 401) return;
      const payload = await response.json().catch(() => ({}));
      if (response.ok) return publish(shopId, payload);
    } catch {
      // Keep the last known backend state during a transient network failure.
    }
    schedule(shopId, states.get(shopId)?.inProgress ? POLL_ACTIVE_MS : POLL_IDLE_MS);
    return states.get(shopId) || null;
  }

  function trackStarted(shopId, payload) {
    const previous = states.get(shopId) || storedState(shopId) || {};
    const state = publish(shopId, {
      ...previous,
      ...payload,
      inProgress: true,
      status: payload.status || "queued",
      progress: payload.progress || previous.progress || { done: 0, total: 0 },
    });
    schedule(shopId, 0);
    return state;
  }

  function waitForCompletion(shopId, jobId) {
    const current = states.get(shopId);
    if (current && !current.inProgress && (!jobId || current.jobId === jobId)) return Promise.resolve(current);
    return new Promise((resolve) => {
      const pending = waiters.get(shopId) || [];
      pending.push({ jobId, resolve });
      waiters.set(shopId, pending);
      schedule(shopId, 0);
    });
  }

  function start() {
    const shopId = Number(document.body?.dataset.shopId);
    if (!Number.isInteger(shopId) || shopId <= 0) return;
    const previous = storedState(shopId);
    if (previous) {
      states.set(shopId, previous);
      render(previous);
    }
    refresh(shopId);
  }

  start();
  return { get: (shopId) => states.get(shopId) || storedState(shopId), refresh, trackStarted, waitForCompletion };
})();
