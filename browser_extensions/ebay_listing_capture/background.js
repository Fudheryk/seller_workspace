// chatgpt.com envoie X-Frame-Options: SAMEORIGIN (et COOP/COEP) : un iframe
// dans le popup, une page hôte ou un document offscreen est bloqué, et les
// cookies de session n'y seraient de toute façon pas envoyés. On ouvre donc
// un vrai onglet au premier plan. Une même fiche produit conserve sa
// conversation pendant toutes les corrections, puis l'onglet est libéré une
// fois l'item terminé.

const DEFAULT_CHAT_URL = "https://chatgpt.com/?temporary-chat=true";
const DEFAULT_SERVER_URL = "https://w3line.pro:2590";
// Vision can take longer than plain-text completion.  Do not turn its
// transient “Thinking” / “Analyzing image” status into a failed JSON job.
const RETRIEVAL_TIMEOUT_MS = 240000;
const RETRIEVAL_RETRY_COUNT = 4;
const SUBMIT_TIMEOUT_MS = 60000;
const TAB_LOAD_TIMEOUT_MS = 45000;
const STEP_AUTO_RETRY_LIMIT = 3;
const ASSISTANT_REQUEST_TIMEOUT_MS = 240000;
const STEP_RETRY_DEBUG_DELAY_MS = 5000;
const LLM_RESPONSE_ATTEMPT_LIMIT = 6;
const OPTIMIZATION_COVERAGE_RETRY_LIMIT = 4;
const TERMINAL_STATUSES = new Set(["done", "error", "needs_login"]);
const RETRIEVAL_TIMEOUT_ERROR = "JSON ChatGPT invalide.";
const RETRIEVAL_SAFETY_MS =
  RETRIEVAL_TIMEOUT_MS * (1 + RETRIEVAL_RETRY_COUNT) + 40000;

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function isLoginUrl(url) {
  return /auth\.openai\.com|\/auth\/|\/log-in|\/login/i.test(url || "");
}

function isChatgptUrl(url) {
  return /chatgpt\.com|chat\.openai\.com/.test(url || "");
}

async function setJob(patch) {
  const stored = await chrome.storage.local.get("chatgptJob");
  const current = stored.chatgptJob || {};
  const nextPatch = { ...patch };
  const sameJob = nextPatch.id == null || nextPatch.id === current.id;
  const explicitRetryTransition = ["correcting", "refining", "step_retrying"].includes(nextPatch.status);
  if (
    sameJob &&
    TERMINAL_STATUSES.has(current.status) &&
    nextPatch.status &&
    !TERMINAL_STATUSES.has(nextPatch.status) &&
    !explicitRetryTransition
  ) {
    delete nextPatch.status;
  }
  const next = { ...current, ...nextPatch };
  await chrome.storage.local.set({ chatgptJob: next });
  return next;
}

async function closeTab(tabId) {
  if (!tabId) return;
  try {
    await chrome.tabs.remove(tabId);
  } catch {
    // L'onglet a pu être fermé à la main.
  }
}

async function ownedChatgptTabs() {
  const stored = await chrome.storage.local.get("ownedChatgptTabs");
  const value = stored.ownedChatgptTabs;
  return value && typeof value === "object" && !Array.isArray(value) ? value : {};
}

async function registerOwnedChatgptTab(tabId, chatKey) {
  if (!tabId) return;
  const tabs = await ownedChatgptTabs();
  tabs[String(tabId)] = {
    chatKey: String(chatKey || ""),
    createdAt: Number(tabs[String(tabId)]?.createdAt) || Date.now(),
  };
  await chrome.storage.local.set({ ownedChatgptTabs: tabs });
}

async function closeOwnedChatgptTabs({ chatKey = "", exceptTabId = null } = {}) {
  const tabs = await ownedChatgptTabs();
  let closed = 0;
  for (const [rawTabId, metadata] of Object.entries(tabs)) {
    const tabId = Number(rawTabId);
    if (!Number.isInteger(tabId) || tabId <= 0) {
      delete tabs[rawTabId];
      continue;
    }
    if (exceptTabId && tabId === Number(exceptTabId)) continue;
    if (chatKey && String(metadata?.chatKey || "") !== String(chatKey)) continue;
    await closeTab(tabId);
    delete tabs[rawTabId];
    closed += 1;
  }
  await chrome.storage.local.set({ ownedChatgptTabs: tabs });
  return closed;
}

async function focusTab(tabId) {
  if (!tabId) return;
  try {
    const tab = await chrome.tabs.get(tabId);
    try {
      if (tab.windowId != null) {
        await chrome.windows.update(tab.windowId, { focused: true });
      }
    } catch {
      // La permission windows n'est pas toujours disponible.
    }
    await chrome.tabs.update(tabId, { active: true });
  } catch {
    // L'onglet a pu disparaître.
  }
}

async function waitForChatgptReady(tabId, timeoutMs = TAB_LOAD_TIMEOUT_MS, settleMs = 400) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const tab = await chrome.tabs.get(tabId);
    const url = tab.url || tab.pendingUrl || "";
    if (isLoginUrl(url)) return tab;
    if (tab.status === "complete" && isChatgptUrl(url)) {
      if (settleMs > 0) await sleep(settleMs);
      return chrome.tabs.get(tabId);
    }
    await sleep(200);
  }
  throw new Error("Chargement de ChatGPT trop long.");
}

async function getWorkflow() {
  const stored = await chrome.storage.local.get("listingAssistantWorkflow");
  return stored.listingAssistantWorkflow || null;
}

async function requireWorkflow(expectedChatKey, stage) {
  const workflow = await getWorkflow();
  const actualChatKey = workflowChatKey(workflow);
  if (!workflow || (expectedChatKey && actualChatKey !== expectedChatKey)) {
    const error = new Error(
      `Le workflow a été remplacé pendant l'étape ${stage || "ChatGPT"}.`,
    );
    error.code = "cancelled";
    throw error;
  }
  return workflow;
}

function workflowChatKey(workflow) {
  const productDraftId = Number(workflow?.productDraftId);
  if (!Number.isInteger(productDraftId) || productDraftId <= 0) return "";
  return [
    Number(workflow?.shopId) || 0,
    String(workflow?.marketplaceId || ""),
    productDraftId,
    String(workflow?.regenerateEbayId || ""),
  ].join(":");
}

async function patchWorkflow(patch) {
  const current = (await getWorkflow()) || {};
  const workflow = { ...current, ...patch };
  if (workflow.assistantNeedsManual && workflow.assistedChain === "running") {
    workflow.assistedChain = null;
  }
  await chrome.storage.local.set({ listingAssistantWorkflow: workflow });
  return workflow;
}

async function applyWorkflowJson(kind, parsed, raw) {
  const workflow = await getWorkflow();
  // Transient ChatGPT text (for example “Thinking” or “Analyzing image”) is
  // diagnostic output, never a category or fields response.
  if (!workflow || !parsed || typeof parsed !== "object" || Array.isArray(parsed)) return;
  const normalized = JSON.stringify(parsed, null, 2);
  if (kind === "category") {
    const responseRaw = String(raw || normalized);
    if (workflow.categoryLastResponseRaw !== responseRaw) {
      workflow.categoryResponseCount = (Number(workflow.categoryResponseCount) || 0) + 1;
      workflow.categoryLastResponseRaw = responseRaw;
    }
    workflow.categoryResponseText = normalized;
    workflow.status = "CATEGORY_RESPONSE";
  } else if (kind === "listing" || kind === "title") {
    workflow.listingResponseText = normalized;
    workflow.status = "LISTING_RESPONSE";
  }
  await chrome.storage.local.set({ listingAssistantWorkflow: workflow });
}

function assistantErrorSummary(error) {
  const issues = Array.isArray(error?.payload?.issues) ? error.payload.issues : [];
  const details = issues.slice(0, 3).map((issue) => {
    const field = String(issue?.field || "").trim();
    const message = String(issue?.message || issue?.code || "").trim();
    return field ? `${field}: ${message}` : message;
  }).filter(Boolean);
  const summary = details.join(" · ")
    || String(error?.payload?.error || error?.message || error || "Erreur inconnue").trim();
  return summary.length > 420 ? `${summary.slice(0, 417)}…` : summary;
}

function parseStoredJson(text, label) {
  const raw = String(text || "").trim();
  if (!raw) {
    throw new Error(`${label} est vide.`);
  }
  try {
    return JSON.parse(raw);
  } catch {
    const start = raw.indexOf("{");
    const end = raw.lastIndexOf("}");
    if (start < 0 || end <= start) {
      throw new Error(`${label} n'est pas un objet JSON.`);
    }
    return JSON.parse(raw.slice(start, end + 1));
  }
}

function handleChatgptJobMessage(message, finish, onProgress = null) {
  if (message?.type === "progress") {
    setJob({ status: message.status }).catch(() => {});
    if (typeof onProgress === "function") onProgress(message);
    return;
  }
  if (message?.type === "done") {
    finish(null, message);
    return;
  }
  if (message?.type === "error") {
    const error = new Error(message.error || "Extraction ChatGPT impossible.");
    error.code = message.code;
    error.raw = message.raw;
    finish(error);
  }
}

function waitForPortResult(tabId, { onDisconnect, onProgress } = {}) {
  let settled = false;
  let onConnect;
  let onRuntimeMessage;
  let finish = () => {};
  let submitTimer = null;
  let retrievalTimer = null;
  let stalledStreamTimer = null;
  let submissionRecoveryStarted = false;
  let stalledStreamRecoveryStarted = false;
  const promise = new Promise((resolve, reject) => {
    function armStalledStreamTimer() {
      if (settled || stalledStreamRecoveryStarted || stalledStreamTimer) return;
      stalledStreamTimer = setTimeout(async () => {
        stalledStreamTimer = null;
        if (settled || stalledStreamRecoveryStarted) return;
        const reloaded = await reloadStalledChatgptStream(tabId);
        if (!reloaded || settled) return;
        stalledStreamRecoveryStarted = true;
        await setJob({
          status: "waiting",
          error: "Flux ChatGPT bloqué : onglet rechargé, récupération en cours…",
        });
        armRetrievalTimer({ reset: true });
      }, SUBMIT_TIMEOUT_MS);
    }

    function armSubmissionTimer() {
      if (settled || submissionRecoveryStarted) return;
      if (submitTimer) clearTimeout(submitTimer);
      submitTimer = setTimeout(async () => {
        if (settled) return;
        submissionRecoveryStarted = true;
        const reloaded = await reloadStalledChatgptStream(tabId);
        await setJob({
          status: "waiting",
          error: reloaded
            ? "Flux ChatGPT bloqué : onglet rechargé, récupération en cours…"
            : "Réponse ChatGPT tardive : récupération en cours…",
        });
        if (!reloaded) await injectChatgptResume(tabId);
        armRetrievalTimer({ reset: true });
      }, SUBMIT_TIMEOUT_MS);
    }

    function armRetrievalTimer({ reset = false } = {}) {
      if (settled) return;
      if (retrievalTimer && !reset) return;
      clearTimeout(submitTimer);
      if (retrievalTimer) clearTimeout(retrievalTimer);
      retrievalTimer = setTimeout(() => {
        finish(new Error(RETRIEVAL_TIMEOUT_ERROR));
      }, reset ? RETRIEVAL_TIMEOUT_MS + 15000 : RETRIEVAL_SAFETY_MS);
    }

    finish = (error, payload) => {
      if (settled) return;
      settled = true;
      clearTimeout(submitTimer);
      if (retrievalTimer) clearTimeout(retrievalTimer);
      if (stalledStreamTimer) clearTimeout(stalledStreamTimer);
      if (onConnect) chrome.runtime.onConnect.removeListener(onConnect);
      if (onRuntimeMessage) chrome.runtime.onMessage.removeListener(onRuntimeMessage);
      if (error) reject(error);
      else resolve(payload);
    };

    const onJobMessage = (message) => {
      if (message?.type === "progress") {
        if (message.status === "retrying") {
          if (stalledStreamTimer) clearTimeout(stalledStreamTimer);
          stalledStreamTimer = null;
          armRetrievalTimer({ reset: true });
        } else if (message.status === "waiting" || message.status === "extracting") {
          armRetrievalTimer();
          armStalledStreamTimer();
        } else if ([
          "waiting_composer",
          "attaching_image",
          "submitting",
        ].includes(message.status)) {
          if (stalledStreamTimer) clearTimeout(stalledStreamTimer);
          stalledStreamTimer = null;
          armSubmissionTimer();
        }
      }
      handleChatgptJobMessage(message, finish, onProgress);
    };

    onConnect = (port) => {
      if (port.name !== "chatgpt-job") return;
      if (port.sender?.tab?.id !== tabId) return;
      port.onMessage.addListener(onJobMessage);
      port.onDisconnect.addListener(() => {
        void chrome.runtime.lastError;
        if (settled || typeof onDisconnect !== "function") return;
        onDisconnect();
      });
    };

    onRuntimeMessage = (message, sender) => {
      if (message?.type !== "CHATGPT_JOB_EVENT") return;
      if (sender.tab?.id !== tabId) return;
      onJobMessage(message);
    };

    chrome.runtime.onConnect.addListener(onConnect);
    chrome.runtime.onMessage.addListener(onRuntimeMessage);
    armSubmissionTimer();
  });
  promise.catch(() => {});
  return {
    promise,
    cancel(error) {
      finish(error);
    },
    isSettled() {
      return settled;
    },
  };
}

async function injectChatgptResume(tabId) {
  try {
    const tab = await chrome.tabs.get(tabId);
    const url = tab.url || tab.pendingUrl || "";
    if (!isChatgptUrl(url) || isLoginUrl(url)) return;
    await chrome.scripting.executeScript({
      target: { tabId },
      files: ["chatgpt_page.js"],
    });
    await chrome.scripting.executeScript({
      target: { tabId },
      func: () => {
        if (typeof globalThis.w3lineResumeChatgptJob === "function") {
          void globalThis.w3lineResumeChatgptJob();
          return true;
        }
        return false;
      },
    });
  } catch {
    // L'onglet n'est plus injectable.
  }
}

async function reloadStalledChatgptStream(tabId) {
  try {
    const inspected = await chrome.scripting.executeScript({
      target: { tabId },
      func: () => {
        const pulses = [...document.querySelectorAll(
          '.result-streaming.pulse, [aria-busy="true"].result-streaming',
        )];
        const pulse = pulses.find((node) => {
          if (!node?.isConnected) return false;
          const style = window.getComputedStyle(node);
          return style.display !== "none" && style.visibility !== "hidden";
        });
        if (!pulse) return false;
        const assistantTurn = pulse.closest(
          '[data-message-author-role="assistant"], [data-turn="assistant"], '
            + '[data-testid^="conversation-turn"]',
        );
        const text = String(assistantTurn?.innerText || assistantTurn?.textContent || "")
          .replace(/ChatGPT said:/gi, "")
          .trim();
        return text.length === 0;
      },
    });
    if (!inspected?.[0]?.result) return false;
    await setJob({
      status: "waiting",
      error: "Flux ChatGPT bloqué détecté : rechargement de l'onglet…",
    });
    await chrome.tabs.reload(tabId);
    await waitForChatgptReady(tabId, TAB_LOAD_TIMEOUT_MS, 500);
    await injectChatgptResume(tabId);
    return true;
  } catch {
    return false;
  }
}

function watchAndResumeChatgptTab(tabId, isSettled) {
  let resumeTimer = null;
  function scheduleResume() {
    if (isSettled()) return;
    clearTimeout(resumeTimer);
    resumeTimer = setTimeout(() => {
      if (isSettled()) return;
      injectChatgptResume(tabId);
    }, 500);
  }
  const onUpdated = (id, info) => {
    if (id !== tabId) return;
    if (info.status === "complete" || info.url) scheduleResume();
  };
  chrome.tabs.onUpdated.addListener(onUpdated);
  const watchdog = setInterval(() => {
    if (isSettled()) return;
    chrome.storage.local.get("chatgptJob").then((stored) => {
      const status = stored.chatgptJob?.status;
      if (status && !["done", "error", "needs_login"].includes(status)) scheduleResume();
    });
  }, 6000);
  return () => {
    chrome.tabs.onUpdated.removeListener(onUpdated);
    clearInterval(watchdog);
    clearTimeout(resumeTimer);
  };
}

async function resolveChatTab(reuseTabId, chatUrl) {
  if (reuseTabId) {
    try {
      const existing = await chrome.tabs.get(reuseTabId);
      const url = existing.url || existing.pendingUrl || "";
      if (isChatgptUrl(url) && !isLoginUrl(url)) {
        await focusTab(existing.id);
        return existing;
      }
    } catch {
      // L'onglet précédent n'existe plus.
    }
  }
  const tab = await chrome.tabs.create({
    url: chatUrl || DEFAULT_CHAT_URL,
    active: true,
  });
  await focusTab(tab.id);
  return tab;
}

const MAX_LISTING_IMAGE_BYTES = 4 * 1024 * 1024;
const CHATGPT_IMAGE_MAX_DIMENSION = 1600;
const CHATGPT_IMAGE_JPEG_QUALITY = 0.9;

function listingJobImageUrl(kind, imageUrl, workflow) {
  if (kind !== "listing") return "";
  return String(imageUrl || workflow?.primaryImageUrl || "").trim();
}

function filenameFromImageUrl(parsed, mime) {
  const last = decodeURIComponent(parsed.pathname.split("/").pop() || "product");
  const cleaned = last.replace(/[^a-zA-Z0-9._-]+/g, "_").slice(0, 80);
  if (/\.(jpe?g|png|webp|gif)$/i.test(cleaned)) return cleaned;
  const ext = mime.includes("png")
    ? "png"
    : mime.includes("webp")
      ? "webp"
      : mime.includes("gif")
        ? "gif"
        : "jpg";
  return `${cleaned || "product"}.${ext}`;
}

function arrayBufferToBase64(buffer) {
  const bytes = new Uint8Array(buffer);
  const chunks = [];
  const size = 0x8000;
  for (let index = 0; index < bytes.length; index += size) {
    chunks.push(String.fromCharCode.apply(null, bytes.subarray(index, index + size)));
  }
  return btoa(chunks.join(""));
}

async function prepareListingImageInBackground(buffer, mime, filename) {
  if (
    String(mime || "").toLowerCase() === "image/gif"
    || typeof createImageBitmap !== "function"
    || typeof OffscreenCanvas !== "function"
  ) {
    return { buffer, mime, filename, prepared: false };
  }
  let bitmap;
  try {
    bitmap = await createImageBitmap(new Blob([buffer], { type: mime || "image/jpeg" }));
    const longest = Math.max(bitmap.width, bitmap.height);
    const scale = longest > CHATGPT_IMAGE_MAX_DIMENSION
      ? CHATGPT_IMAGE_MAX_DIMENSION / longest
      : 1;
    const width = Math.max(1, Math.round(bitmap.width * scale));
    const height = Math.max(1, Math.round(bitmap.height * scale));
    const canvas = new OffscreenCanvas(width, height);
    const context = canvas.getContext("2d", { alpha: false });
    if (!context) return { buffer, mime, filename, prepared: false };
    context.fillStyle = "#ffffff";
    context.fillRect(0, 0, width, height);
    context.imageSmoothingEnabled = true;
    context.imageSmoothingQuality = "high";
    context.drawImage(bitmap, 0, 0, width, height);
    const compressed = await canvas.convertToBlob({
      type: "image/jpeg",
      quality: CHATGPT_IMAGE_JPEG_QUALITY,
    });
    if (!compressed || compressed.size >= buffer.byteLength) {
      return { buffer, mime, filename, prepared: true };
    }
    const baseName = String(filename || "product")
      .replace(/\.(?:jpe?g|png|webp)$/i, "")
      .slice(0, 72);
    return {
      buffer: await compressed.arrayBuffer(),
      mime: "image/jpeg",
      filename: `${baseName || "product"}.jpg`,
      prepared: true,
    };
  } catch {
    return { buffer, mime, filename, prepared: false };
  } finally {
    if (bitmap && typeof bitmap.close === "function") bitmap.close();
  }
}

async function fetchListingImagePayload(url) {
  const parsed = new URL(String(url || ""));
  if (parsed.protocol !== "https:") {
    throw new Error("URL image non HTTPS.");
  }
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 15000);
  try {
    const response = await fetch(parsed.href, {
      method: "GET",
      credentials: "omit",
      redirect: "follow",
      signal: controller.signal,
    });
    if (!response.ok) throw new Error(`Image HTTP ${response.status}`);
    const mime = String(response.headers.get("content-type") || "")
      .split(";")[0]
      .trim()
      .toLowerCase();
    if (mime && !mime.startsWith("image/")) {
      throw new Error("Le fichier n'est pas une image.");
    }
    const buffer = await response.arrayBuffer();
    if (buffer.byteLength < 32) throw new Error("Image vide.");
    if (buffer.byteLength > MAX_LISTING_IMAGE_BYTES) {
      throw new Error("Image trop lourde.");
    }
    const filename = filenameFromImageUrl(parsed, mime);
    const prepared = await prepareListingImageInBackground(
      buffer,
      mime || "image/jpeg",
      filename,
    );
    return {
      ok: true,
      base64: arrayBufferToBase64(prepared.buffer),
      mime: prepared.mime || "image/jpeg",
      filename: prepared.filename,
      imagePrepared: prepared.prepared,
    };
  } finally {
    clearTimeout(timer);
  }
}

async function startChatgptJobOnce({
  kind,
  prompt,
  chatUrl,
  reuseTabId = null,
  closeWhenDone = false,
  restoreTabId = null,
  imageUrl = "",
  onProgress = null,
}) {
  if (!prompt || !String(prompt).trim()) {
    throw new Error("Le prompt ChatGPT est vide.");
  }
  const workflow = await getWorkflow();
  const assistantPreference = await chrome.storage.local.get("aiAssistant");
  const aiAssistant = assistantPreference.aiAssistant === "chatgpt_pro"
    ? "chatgpt_pro"
    : "chatgpt_free";
  const chatKey = workflowChatKey(workflow);
  const captureQueue = await getCaptureQueueState();
  const diagnosticMode = captureQueue?.kind === "dom_diagnostic";
  const diagnosticItem = diagnosticMode
    ? (captureQueue.items?.[Number(captureQueue.index) || 0] || {})
    : null;
  if (!reuseTabId) {
    await closeOwnedChatgptTabs();
    const stored = await chrome.storage.local.get("chatgptJob");
    const job = stored.chatgptJob;
    if (job?.tabId) {
      await closeTab(job.tabId);
    }
  }
  const jobId = `${kind}-${Date.now()}`;
  await chrome.storage.local.set({
    chatgptPendingJob: {
      id: jobId,
      prompt,
      timeoutMs: RETRIEVAL_TIMEOUT_MS,
      consumed: false,
      kind,
      imageUrl: aiAssistant === "chatgpt_pro"
        ? listingJobImageUrl(kind, imageUrl, workflow)
        : "",
      aiAssistant,
      diagnostic: diagnosticMode,
      diagnosticContext: diagnosticMode ? {
        runId: String((await chrome.storage.local.get("chatgptDomDiagnosticReport"))
          .chatgptDomDiagnosticReport?.runId || ""),
        itemIndex: (Number(captureQueue.index) || 0) + 1,
        ebayId: String(diagnosticItem?.ebayId || ""),
        sourceUrl: String(diagnosticItem?.url || ""),
        marketplaceId: String(diagnosticItem?.marketplaceId || ""),
        listingTitle: String(diagnosticItem?.listingTitle || ""),
      } : null,
    },
  });
  await setJob({
    id: jobId,
    kind,
    status: "opening",
    startedAt: Date.now(),
    error: null,
    raw: null,
    restoreTabId: restoreTabId || null,
    chatKey,
  });
  const tab = await resolveChatTab(reuseTabId, chatUrl);
  await registerOwnedChatgptTab(tab.id, chatKey);
  await setJob({ tabId: tab.id, status: "opening" });
  const loaded = await waitForChatgptReady(tab.id, TAB_LOAD_TIMEOUT_MS, reuseTabId ? 0 : 400);
  if (isLoginUrl(loaded.url || loaded.pendingUrl || "")) {
    await focusTab(tab.id);
    await setJob({ status: "needs_login", error: "Connectez-vous à ChatGPT, puis relancez." });
    throw Object.assign(new Error("Connectez-vous à ChatGPT, puis relancez."), {
      code: "needs_login",
    });
  }
  await focusTab(tab.id);
  let portWait;
  portWait = waitForPortResult(tab.id, {
    onProgress,
    onDisconnect() {
      if (!portWait.isSettled()) injectChatgptResume(tab.id);
    },
  });
  activeChatgptWait = portWait;
  const stopResume = watchAndResumeChatgptTab(tab.id, () => portWait.isSettled());
  try {
    const already = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: () => typeof globalThis.w3lineStartChatgptJob === "function",
    });
    if (!already?.[0]?.result) {
      await chrome.scripting.executeScript({
        target: { tabId: tab.id },
        files: ["chatgpt_page.js"],
      });
    }
    const started = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: () => {
        if (typeof globalThis.w3lineStartChatgptJob !== "function") {
          throw new Error("Pont ChatGPT absent.");
        }
        void globalThis.w3lineStartChatgptJob();
        return true;
      },
    });
    if (!started?.[0]?.result) {
      throw new Error("Impossible de relancer le pont ChatGPT.");
    }
    const result = await portWait.promise;
    await applyWorkflowJson(kind, result.json, result.raw);
    await setJob({ status: "done", error: null, raw: null, tabId: tab.id });
    if (closeWhenDone) {
      await closeTab(tab.id);
      await setJob({ tabId: null });
      await focusTab(restoreTabId);
    }
    return { ok: true, tabId: tab.id, json: result.json, raw: result.raw };
  } catch (error) {
    if (!portWait.isSettled()) {
      portWait.cancel(error);
      await portWait.promise.catch(() => {});
    }
    if (error.code === "cancelled") throw error;
    const needsLogin = error.code === "needs_login";
    // Keep the conversation available for JSON repair, missing required
    // fields and refined taxonomy queries. The caller decides when the item
    // is finished and the tab may be released.
    await focusTab(tab.id);
    await setJob({
      status: needsLogin ? "needs_login" : "error",
      error: error instanceof Error ? error.message : String(error),
      raw: error.raw || null,
      tabId: tab.id,
    });
    throw error;
  } finally {
    if (activeChatgptWait === portWait) activeChatgptWait = null;
    stopResume();
  }
}

async function startChatgptJob(options) {
  try {
    return await startChatgptJobOnce(options);
  } catch (error) {
    if (error?.code !== "prompt_retry_exhausted") throw error;
    const stored = await chrome.storage.local.get("chatgptJob");
    const tabId = Number(stored.chatgptJob?.tabId || options?.reuseTabId || 0);
    if (!tabId) throw error;
    let tab;
    try {
      tab = await chrome.tabs.get(tabId);
    } catch {
      throw error;
    }
    if (!isChatgptUrl(tab.url || tab.pendingUrl || "")) throw error;
    await setJob({
      status: "waiting",
      error: "Cinq JSON mal formés : rechargement unique puis reprise de la dernière étape non validée…",
      tabId,
    });
    await chrome.tabs.reload(tabId);
    await waitForChatgptReady(tabId, TAB_LOAD_TIMEOUT_MS, 500);
    return startChatgptJobOnce({ ...options, reuseTabId: tabId });
  }
}

async function loadAssistantSettings() {
  const stored = await chrome.storage.local.get([
    "serverUrl",
    "shopId",
    "shopToken",
    "marketplaceId",
    "aiAssistant",
    "publicationMode",
    "descriptionTemplate",
    "taxonomyQuery",
  ]);
  const serverUrl = String(stored.serverUrl || DEFAULT_SERVER_URL).replace(/\/+$/, "");
  const shopId = Number(stored.shopId);
  const shopToken = String(stored.shopToken || "").trim();
  if (!serverUrl.startsWith("https:")) {
    throw new Error("Le serveur doit utiliser HTTPS.");
  }
  if (!Number.isInteger(shopId) || shopId <= 0) {
    throw new Error("Le Shop ID doit etre un entier positif.");
  }
  if (!shopToken) {
    throw new Error("Le token du shop est obligatoire.");
  }
  return {
    serverUrl,
    shopId,
    shopToken,
    marketplaceId: stored.marketplaceId || "",
    aiAssistant: stored.aiAssistant === "chatgpt_pro" ? "chatgpt_pro" : "chatgpt_free",
    publicationMode: stored.publicationMode === "review" ? "review" : "immediate",
    descriptionTemplate: ["none", "story_v1", "hero_v1", "mosaic_v1", "showcase_v1", "vevor_supplier_v1", "amazon_homely_v1", "aliexpress_homelinetool_v1"].includes(stored.descriptionTemplate)
      ? stored.descriptionTemplate
      : "none",
    taxonomyQuery: String(stored.taxonomyQuery || "").trim(),
  };
}

async function assistantRequest(settings, workflow, step, extraPayload = {}) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), ASSISTANT_REQUEST_TIMEOUT_MS);
  let response;
  try {
    response = await fetch(
      `${settings.serverUrl}/api/ebay/listing-assistant/${step}`,
      {
        method: "POST",
        headers: {
          Authorization: `Bearer ${settings.shopToken}`,
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          shopId: workflow.shopId,
          productDraftId: workflow.productDraftId,
          marketplaceId: workflow.marketplaceId,
          ...(Array.isArray(workflow.taxonomyQueryHistory) && workflow.taxonomyQueryHistory.length
            ? { taxonomyQueryHistory: workflow.taxonomyQueryHistory }
            : {}),
          ...(Array.isArray(workflow.categoryCandidateHistory) && workflow.categoryCandidateHistory.length
            ? { categoryCandidateHistory: workflow.categoryCandidateHistory }
            : {}),
          categoryResponseCount: Number(workflow.categoryResponseCount) || 0,
          ...(workflow.categoryDecisionMode
            ? { categoryDecisionMode: workflow.categoryDecisionMode }
            : {}),
          ...(workflow.taxonomyQuery || settings.taxonomyQuery
            ? { taxonomyQuery: workflow.taxonomyQuery || settings.taxonomyQuery }
            : {}),
          ...(workflow.regenerateEbayId ? { regenerateEbayId: workflow.regenerateEbayId } : {}),
          ...(workflow.regenerationOptions
            ? { regenerationOptions: workflow.regenerationOptions }
            : {}),
          ...extraPayload,
        }),
        signal: controller.signal,
      },
    );
  } catch (error) {
    if (error?.name !== "AbortError") throw error;
    throw Object.assign(new Error(`Timeout serveur après ${ASSISTANT_REQUEST_TIMEOUT_MS / 1000} s.`), {
      code: "request_timeout",
    });
  } finally {
    clearTimeout(timeout);
  }
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(payload.error || `Erreur serveur HTTP ${response.status}`);
    error.payload = payload;
    error.status = response.status;
    throw error;
  }
  return payload;
}

function localContractCorrectionPrompt(error, previousJson, kind) {
  const message = String(error?.payload?.error || error?.message || "").trim();
  if (!message) return "";
  let previous = previousJson;
  if (previous && typeof previous === "object") {
    try {
      previous = JSON.stringify(previous, null, 2);
    } catch {
      previous = String(previous);
    }
  }
  previous = String(previous || "").trim() || "{}";
  const schema = kind === "category"
    ? "Return only {selected_category_id, reason, evidence, refined_query}. Use null for refined_query when a candidate is suitable."
    : kind === "title"
      ? "Return only one JSON object containing exactly the non-empty title key."
      : "Return one complete FIELDS JSON object with exactly title and aspects. The server owns description and images. Use null, not empty strings, for unknown optional aspect values.";
  return (
    "VALIDATION FAILED. Fix the previous JSON and return one complete corrected object.\n\n" +
    `ISSUES\n${JSON.stringify([{ code: "contract_error", message }], null, 2)}\n\n` +
    `PREVIOUS JSON\n${previous}\n\n` +
    `${schema}\n` +
    "STRICT OUTPUT: Return only the JSON object: exactly one RFC 8259 JSON object on one line. " +
    "Use straight double quotes, no Markdown fences, and no commentary.\n"
  );
}

function isNonRetryableAssistantError(error) {
  const status = Number(error?.status || 0);
  const message = String(error?.payload?.error || error?.message || "");
  if (error?.payload?.retryable === false) return true;
  if (status === 401 || status >= 500) return true;
  return /eBay REST|HTTP 5\d\d|: 20500:|System error|Connectez-vous à ChatGPT|draft lineage|lineage already exists/i.test(message);
}

function isOperatorOnlyError(error) {
  const status = Number(error?.status || 0);
  const message = String(error?.payload?.error || error?.message || "");
  if (error?.payload?.retryable === false) return true;
  if (status === 401) return true;
  if (
    error?.code === "needs_login"
    || error?.code === "cancelled"
    || error?.code === "prompt_retry_exhausted"
  ) return true;
  return /21920443|Connectez-vous à ChatGPT|Aucun onglet actif|déjà été capturée|draft lineage|lineage already exists/i.test(message);
}

function isStepTimeoutError(error) {
  const message = String(error?.payload?.error || error?.message || "");
  return error?.code === "request_timeout"
    || error?.name === "AbortError"
    || message === RETRIEVAL_TIMEOUT_ERROR
    || /timeout|timed out|trop long|tardive|aborted/i.test(message);
}

function validationCorrectionPrompt(error, originalPrompt, { reuseTab, previousJson, kind } = {}) {
  if (isNonRetryableAssistantError(error)) return "";
  let followup = String(error?.payload?.correctionPrompt || "").trim();
  if (!followup) {
    followup = localContractCorrectionPrompt(
      error,
      previousJson,
      kind || correctionJobKind(error),
    );
  }
  if (!followup) return "";
  if (error?.payload?.replaceOriginalPrompt === true) return followup;
  const context = String(originalPrompt || "").trim();
  if (reuseTab || !context) return followup;
  return `${context}\n\n---\n${followup}`;
}

function mergeCategoryCandidateHistory(current, incoming) {
  const merged = [];
  const seen = new Set();
  for (const candidate of [...(Array.isArray(current) ? current : []), ...(Array.isArray(incoming) ? incoming : [])]) {
    const categoryId = String(candidate?.category_id || "").trim();
    const name = String(candidate?.name || "").trim();
    if (!categoryId || !name || seen.has(categoryId)) continue;
    merged.push({
      category_id: categoryId,
      name,
      path: Array.isArray(candidate.path) ? candidate.path.map((value) => String(value)) : [],
    });
    seen.add(categoryId);
  }
  return merged.slice(0, 120);
}

async function persistCategoryRefinement(error, prompt, workflow) {
  if (!workflow) {
    const cancelled = new Error("Le workflow a été remplacé pendant l'affinage catégorie.");
    cancelled.code = "cancelled";
    throw cancelled;
  }
  const refinedQuery = String(error?.payload?.refinedQuery || "").trim();
  const candidateHistory = mergeCategoryCandidateHistory(
    workflow.categoryCandidateHistory,
    error?.payload?.categoryCandidates,
  );
  const categoryDecisionMode = String(error?.payload?.categoryDecisionMode || "").trim()
    || workflow.categoryDecisionMode
    || "";
  if (!refinedQuery) {
    return patchWorkflow({
      categoryPrompt: prompt,
      categoryCandidateHistory: candidateHistory,
      categoryDecisionMode,
    });
  }
  const history = Array.isArray(workflow?.taxonomyQueryHistory)
    ? workflow.taxonomyQueryHistory.map((value) => String(value || "").trim()).filter(Boolean)
    : [];
  const currentQuery = String(workflow?.taxonomyQuery || "").trim();
  if (currentQuery && !history.some((value) => value.toLocaleLowerCase() === currentQuery.toLocaleLowerCase())) {
    history.push(currentQuery);
  }
  return patchWorkflow({
    categoryPrompt: prompt,
    taxonomyQuery: refinedQuery,
    taxonomyQueryHistory: history.slice(-6),
    categoryCandidateHistory: candidateHistory,
    categoryDecisionMode,
  });
}

function listingValidationCorrectionPrompt(error, originalPrompt, options) {
  return validationCorrectionPrompt(error, originalPrompt, options);
}

function correctionJobKind(error) {
  return error?.payload?.correctionKind === "category" ? "category" : "listing";
}

function isCategoryRefinement(error) {
  return error?.payload?.code === "category_refinement_required"
    && Boolean(String(error?.payload?.refinedQuery || "").trim());
}

async function resolveReusableChatTabId(preferredId) {
  const candidates = [];
  if (preferredId) candidates.push(preferredId);
  const stored = await chrome.storage.local.get("chatgptJob");
  if (stored.chatgptJob?.tabId) candidates.push(stored.chatgptJob.tabId);
  const queue = await getCaptureQueueState();
  if (queue?.chatTabId) candidates.push(queue.chatTabId);
  const [active] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  if (active?.id) candidates.push(active.id);
  const seen = new Set();
  for (const tabId of candidates) {
    if (!tabId || seen.has(tabId)) continue;
    seen.add(tabId);
    try {
      const tab = await chrome.tabs.get(tabId);
      const url = tab.url || tab.pendingUrl || "";
      if (isChatgptUrl(url) && !isLoginUrl(url)) return tab.id;
    } catch {
      // Onglet fermé ou plus ChatGPT.
    }
  }
  return null;
}

async function resolveSameItemChatTabId(workflow, preferredId = null) {
  if (preferredId) {
    const preferred = await resolveReusableChatTabId(preferredId);
    if (preferred) return preferred;
  }
  const expectedKey = workflowChatKey(workflow);
  if (!expectedKey) return null;
  const stored = await chrome.storage.local.get("chatgptJob");
  if (stored.chatgptJob?.chatKey !== expectedKey) return null;
  return resolveReusableChatTabId(stored.chatgptJob?.tabId || null);
}

async function closeChatgptTabsForRetry(preferredId = null) {
  const stored = await chrome.storage.local.get(["chatgptJob", "captureQueue"]);
  const queue = stored.captureQueue;
  const tabIds = new Set([
    preferredId,
    stored.chatgptJob?.tabId,
    queue?.chatTabId,
  ].filter(Boolean));
  for (const tabId of tabIds) await closeTab(tabId);
  if (queue && Array.isArray(queue.items)) {
    await patchCaptureQueue({ chatTabId: null, chatBatchCount: 0 });
  }
  await chrome.storage.local.set({ chatgptPendingJob: null });
  await setJob({ tabId: null });
}

function isCategoryShapedJson(value) {
  return Boolean(value && typeof value.selected_category_id === "string" && value.selected_category_id.trim());
}

function isListingShapedJson(value) {
  return Boolean(value && typeof value.title === "string" && value.title.trim() && Array.isArray(value.aspects));
}

function isTitleOnlyRegeneration(workflow) {
  return Boolean(
    workflow?.regenerateEbayId
    && workflow?.regenerationOptions?.optimizeTitle === true
    && workflow?.regenerationOptions?.reevaluateCategory !== true
    && workflow?.regenerationOptions?.regenerateDescription !== true
  );
}

function isExpectedListingJson(value, workflow) {
  if (isTitleOnlyRegeneration(workflow)) {
    return Boolean(
      value
      && typeof value.title === "string"
      && value.title.trim()
      && Object.keys(value).length === 1
    );
  }
  return isListingShapedJson(value);
}

async function getCaptureQueueState() {
  const stored = await chrome.storage.local.get("captureQueue");
  return stored.captureQueue && Array.isArray(stored.captureQueue.items)
    ? stored.captureQueue
    : null;
}

async function patchCaptureQueue(patch) {
  const current = (await getCaptureQueueState()) || {};
  const next = { ...current, ...patch };
  await chrome.storage.local.set({ captureQueue: next });
  return next;
}

async function closeCompletedProductChatgpt(workflowIdentity = {}) {
  const expectedChatKey = workflowChatKey(workflowIdentity);
  const stored = await chrome.storage.local.get(["chatgptJob", "captureQueue"]);
  const job = stored.chatgptJob || {};
  if (expectedChatKey && job.chatKey && job.chatKey !== expectedChatKey) {
    return { closed: false, reason: "different_product" };
  }
  const tabIds = new Set([job.tabId, stored.captureQueue?.chatTabId].filter(Boolean));
  for (const tabId of tabIds) await closeTab(tabId);
  const registeredClosed = await closeOwnedChatgptTabs({ chatKey: expectedChatKey });
  if (stored.captureQueue && Array.isArray(stored.captureQueue.items)) {
    await patchCaptureQueue({ chatTabId: null, chatBatchCount: 0 });
  }
  await chrome.storage.local.set({ chatgptPendingJob: null });
  await setJob({ tabId: null, status: "done", error: null });
  return { closed: tabIds.size > 0 || registeredClosed > 0 };
}

async function completeAssistedDraftWithRetry(settings, { chatTabId, restoreTabId }) {
  const initialWorkflow = await getWorkflow();
  const expectedChatKey = workflowChatKey(initialWorkflow);
  const attemptComplete = async () => {
    const current = await requireWorkflow(expectedChatKey, "validation du brouillon");
    const categoryResponse = parseStoredJson(
      current.categoryResponseText,
      "La reponse categorie",
    );
    const listingResponse = parseStoredJson(
      current.listingResponseText,
      "La reponse des champs",
    );
    return assistantRequest(settings, current, "complete", {
      categoryResponse,
      listingResponse,
      descriptionTemplate: settings.descriptionTemplate,
    });
  };
  let currentChatTabId = chatTabId;
  for (let attempt = 0; attempt < LLM_RESPONSE_ATTEMPT_LIMIT; attempt += 1) {
    try {
      return await attemptComplete();
    } catch (error) {
      if (attempt + 1 >= LLM_RESPONSE_ATTEMPT_LIMIT) {
        error.code = error.code || "prompt_retry_exhausted";
        throw error;
      }
      let workflow = await requireWorkflow(expectedChatKey, "correction du brouillon");
      let kind = correctionJobKind(error);
      if (kind === "listing" && isTitleOnlyRegeneration(workflow)) kind = "title";
      const reuseTabId = await resolveSameItemChatTabId(workflow, currentChatTabId);
      const originalPrompt = kind === "category"
        ? workflow?.categoryPrompt
        : workflow?.listingPrompt;
      const prompt = validationCorrectionPrompt(error, originalPrompt, {
        reuseTab: Boolean(reuseTabId),
        previousJson: kind === "category"
          ? workflow?.categoryResponseText
          : workflow?.listingResponseText,
        kind,
      });
      if (!prompt) throw error;
      const categoryRefinement = kind === "category" && isCategoryRefinement(error);
      if (kind === "category") {
        workflow = await persistCategoryRefinement(error, prompt, workflow);
      }
      await setJob({
        kind,
        status: categoryRefinement ? "refining" : "correcting",
        error: categoryRefinement
          ? `Recherche eBay affinée avec « ${String(error.payload.refinedQuery).trim()} ». Enchaînement immédiat…`
          : `Correction LLM ${attempt + 2}/${LLM_RESPONSE_ATTEMPT_LIMIT} dans 5 s…`,
        tabId: reuseTabId || currentChatTabId || null,
      });
      if (!categoryRefinement) await sleep(STEP_RETRY_DEBUG_DELAY_MS);
      const corrected = await startChatgptJob({
        kind,
        prompt,
        chatUrl: workflow?.chatUrl,
        reuseTabId,
        closeWhenDone: false,
        restoreTabId,
        imageUrl: listingJobImageUrl(kind, "", workflow),
      });
      currentChatTabId = corrected.tabId || currentChatTabId;
      if (!corrected.json) {
        throw new Error("Extraction ChatGPT impossible.");
      }
    }
  }
  throw Object.assign(new Error("Cinq réponses LLM ont été rejetées."), {
    code: "prompt_retry_exhausted",
  });
}

let assistedChainInFlight = null;
let assistedChainToken = 0;
let activeChatgptWait = null;

function cancelActiveChatgptJob(reason = "Étape relancée.") {
  if (!activeChatgptWait) return;
  const error = new Error(reason);
  error.code = "cancelled";
  activeChatgptWait.cancel(error);
  activeChatgptWait = null;
}

async function runStepWithRetries(step, task, { token, label, kind }) {
  let lastError = null;
  let retryReason = "";
  for (let attempt = 0; attempt <= STEP_AUTO_RETRY_LIMIT; attempt += 1) {
    if (token !== assistedChainToken) {
      const error = new Error("Étape relancée.");
      error.code = "cancelled";
      throw error;
    }
    try {
      if (attempt > 0) {
        await setJob({
          kind: kind || step,
          status: "step_retrying",
          error: `${label} : relance automatique ${attempt}/${STEP_AUTO_RETRY_LIMIT}. ${retryReason}`,
          retryReason,
        });
      }
      return await task(attempt);
    } catch (error) {
      if (isOperatorOnlyError(error)) throw error;
      lastError = error;
      retryReason = assistantErrorSummary(error);
      // JSON correction is already handled by completeAssistedDraftWithRetry.
      // The whole draft step is replayed only after a timeout: this supplies
      // the three requested retries without duplicating persisted validation.
      if (step === "draft" && !isStepTimeoutError(error)) throw error;
      if (attempt >= STEP_AUTO_RETRY_LIMIT) {
        error.code = "step_retry_exhausted";
        throw error;
      }
      await setJob({
        kind: kind || step,
        status: "step_retrying",
        error: `${label} rejeté : ${retryReason}. Nouvelle tentative dans 5 s…`,
        retryReason,
      });
      await sleep(STEP_RETRY_DEBUG_DELAY_MS);
      // A retry for the same product must remain in the same conversation so
      // ChatGPT receives the previous JSON and the validation feedback.
    }
  }
  throw lastError;
}

async function runChatgptAssistedChain({ force = false, fromStep = "" } = {}) {
  if (force) {
    assistedChainToken += 1;
    cancelActiveChatgptJob();
    assistedChainInFlight = null;
  } else if (assistedChainInFlight) {
    return assistedChainInFlight;
  }
  const token = assistedChainToken;
  const run = (async () => {
  const settings = await loadAssistantSettings();
  let workflow = await getWorkflow();
  if (!workflow?.productDraftId) {
    throw new Error("Aucun brouillon produit à préparer.");
  }
  workflow = await patchWorkflow({
    assistedChain: "running",
    assistantNeedsManual: false,
  });

  const [activeTab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  const restoreTabId = activeTab && !isChatgptUrl(activeTab.url || "") ? activeTab.id : null;
  const storedJob = await chrome.storage.local.get("chatgptJob");
  const captureQueue = await getCaptureQueueState();
  const diagnosticMode = captureQueue?.kind === "dom_diagnostic";
  const currentChatKey = workflowChatKey(workflow);
  const sameItemChatId = (
    currentChatKey
    && storedJob.chatgptJob?.chatKey === currentChatKey
  ) ? storedJob.chatgptJob.tabId : null;
  let chatTabId = sameItemChatId || (diagnosticMode ? captureQueue?.chatTabId : null) || null;

  try {
    const titleOnly = isTitleOnlyRegeneration(workflow);
    const categoryText = String(workflow.categoryResponseText || "").trim();
    let categoryResponse = null;
    if (categoryText) {
      try {
        categoryResponse = parseStoredJson(categoryText, "La reponse categorie");
      } catch {
        categoryResponse = null;
      }
    }
    if (!titleOnly && !isCategoryShapedJson(categoryResponse) && fromStep !== "complete") {
      const category = await runStepWithRetries("category", async () => {
        chatTabId = await resolveSameItemChatTabId(workflow, chatTabId);
        let categoryPrompt = workflow.categoryPrompt;
        let chatUrl = workflow.chatUrl;
        if (!categoryPrompt) {
          const payload = await assistantRequest(settings, workflow, "category-prompt");
          categoryPrompt = payload.prompt;
          chatUrl = payload.chatUrl;
          workflow = await patchWorkflow({
            status: "CATEGORY_PROMPT",
            categoryPrompt,
            chatUrl,
            categoryCandidateHistory: mergeCategoryCandidateHistory(
              workflow.categoryCandidateHistory,
              payload.categoryCandidates,
            ),
          });
        }
        return startChatgptJob({
          kind: "category",
          prompt: categoryPrompt,
          chatUrl,
          reuseTabId: chatTabId,
          closeWhenDone: false,
          restoreTabId,
        });
      }, { token, label: "JSON catégorie", kind: "category" });
      chatTabId = category.tabId;
      workflow = await requireWorkflow(currentChatKey, "réponse catégorie");
      categoryResponse = parseStoredJson(
        workflow.categoryResponseText,
        "La reponse categorie",
      );
    }

    const listingText = String(workflow.listingResponseText || "").trim();
    let listingResponse = null;
    if (listingText) {
      try {
        listingResponse = parseStoredJson(listingText, "La reponse des champs");
      } catch {
        listingResponse = null;
      }
    }
    if (!isExpectedListingJson(listingResponse, workflow) && fromStep !== "complete") {
      await runStepWithRetries("listing", async () => {
        await setJob({
          kind: "listing",
          status: "preparing_next",
          error: null,
          tabId: chatTabId,
        });
        if (chatTabId) await focusTab(chatTabId);
        let listingPayload;
        try {
          listingPayload = titleOnly
            ? await assistantRequest(settings, workflow, "title-prompt")
            : await assistantRequest(settings, workflow, "listing-prompt", {
              categoryResponse,
              descriptionTemplate: settings.descriptionTemplate,
            });
        } catch (error) {
          if (titleOnly) throw error;
          const reuseTabId = await resolveSameItemChatTabId(workflow, chatTabId);
          const prompt = validationCorrectionPrompt(error, workflow.categoryPrompt, {
            reuseTab: Boolean(reuseTabId),
            previousJson: workflow.categoryResponseText,
            kind: "category",
          });
          if (!prompt) throw error;
          workflow = await persistCategoryRefinement(error, prompt, workflow);
          await setJob({
            kind: "category",
            status: "correcting",
            error: null,
            tabId: reuseTabId || chatTabId,
          });
          await sleep(STEP_RETRY_DEBUG_DELAY_MS);
          const category = await startChatgptJob({
            kind: "category",
            prompt,
            chatUrl: workflow.chatUrl,
            reuseTabId,
            closeWhenDone: false,
            restoreTabId,
          });
          chatTabId = category.tabId;
          workflow = await requireWorkflow(currentChatKey, "correction catégorie");
          categoryResponse = parseStoredJson(
            workflow.categoryResponseText,
            "La reponse categorie",
          );
          listingPayload = await assistantRequest(settings, workflow, "listing-prompt", {
            categoryResponse,
            descriptionTemplate: settings.descriptionTemplate,
          });
        }
        workflow = await patchWorkflow({
          status: "LISTING_PROMPT",
          listingPrompt: listingPayload.prompt,
          requiredAspects: listingPayload.requiredAspects || [],
          primaryImageUrl: listingPayload.primaryImageUrl || null,
          chatUrl: listingPayload.chatUrl || workflow.chatUrl,
        });
        const listing = await startChatgptJob({
          kind: titleOnly ? "title" : "listing",
          prompt: listingPayload.prompt,
          chatUrl: listingPayload.chatUrl,
          reuseTabId: chatTabId,
          closeWhenDone: false,
          restoreTabId,
          imageUrl: listingPayload.primaryImageUrl || "",
        });
        chatTabId = listing.tabId;
        workflow = await getWorkflow();
        if (!listing.json || !isExpectedListingJson(listing.json, workflow)) {
          throw new Error("Extraction ChatGPT impossible.");
        }
        listingResponse = listing.json;
      }, { token, label: titleOnly ? "Titre" : "JSON champs", kind: "listing" });
    }

    if (diagnosticMode) {
      await patchCaptureQueue({
        chatTabId,
        chatBatchCount: (Number(captureQueue?.chatBatchCount) || 0) + 1,
      });
      await setJob({ tabId: chatTabId, status: "done", error: null });
      await focusTab(restoreTabId);
      await patchWorkflow({
        status: "DOM_DIAGNOSTIC_COMPLETE",
        assistedChain: null,
        assistantNeedsManual: false,
      });
      return { ok: true, diagnostic: true };
    }

    if (!workflow.draftId) {
      const completed = await runStepWithRetries("draft", async () => (
        completeAssistedDraftWithRetry(settings, {
          chatTabId,
          restoreTabId,
        })
      ), { token, label: "Brouillon interne", kind: "listing" });
      workflow = await patchWorkflow({
        status: "INTERNAL_DRAFT",
        draftId: completed.draftId,
        completedAspects: completed.completedAspects || [],
        publicationStatus: null,
        needsPreparePublication: true,
      });
    }

    // The internal draft is not the end of the item workflow: eBay may still
    // reject a required aspect during fee estimation or preparation. Keep the
    // conversation alive so that correction can use its full history. A new
    // item will close this tab when it starts its own ChatGPT job.
    await setJob({ tabId: chatTabId, status: "done", error: null });
    await focusTab(restoreTabId);
    await patchWorkflow({ assistedChain: null, assistantNeedsManual: false });
    return { ok: true };
  } catch (error) {
    if (error.code === "cancelled") {
      return { ok: false, cancelled: true };
    }
    const message = error instanceof Error ? error.message : String(error);
    const retriesExhausted = ["step_retry_exhausted", "prompt_retry_exhausted"].includes(
      error.code,
    );
    if (retriesExhausted) {
      const storedJob = await chrome.storage.local.get("chatgptJob");
      const failedTabId = storedJob.chatgptJob?.tabId || chatTabId;
      await setJob({ status: "error", error: message, tabId: failedTabId });
      await focusTab(failedTabId || restoreTabId);
    }
    const current = await getWorkflow();
    const ebayError = /eBay REST|HTTP 5\d\d|: 20500:|System error/i.test(message);
    let hasBothJson = false;
    try {
      hasBothJson = (
        (isTitleOnlyRegeneration(current)
          || isCategoryShapedJson(parseStoredJson(current?.categoryResponseText, "c")))
        && isExpectedListingJson(parseStoredJson(current?.listingResponseText, "l"), current)
      );
    } catch {
      hasBothJson = false;
    }
    if (current && workflowChatKey(current) === currentChatKey) {
      await patchWorkflow({
        assistedChain: null,
        assistantNeedsManual: !current.draftId && !ebayError && (retriesExhausted || !hasBothJson),
        lastError: message,
        lastErrorCode: error.code || null,
      });
    }
    throw error;
  }
  })();
  assistedChainInFlight = run;
  try {
    return await run;
  } finally {
    if (assistedChainInFlight === run) assistedChainInFlight = null;
  }
}

function safeSendResponse(sendResponse, payload) {
  try {
    sendResponse(payload);
  } catch {
    // Le popup s'est fermé au passage sur l'onglet ChatGPT.
  }
}

const SIDE_PANEL_MENU_ID = "open-side-panel";

function ensureSidePanelContextMenu() {
  chrome.contextMenus.removeAll(() => {
    chrome.contextMenus.create({
      id: SIDE_PANEL_MENU_ID,
      title: "Ouvrir en side panel (test)",
      contexts: ["action"],
    });
  });
}

async function openCaptureSidePanel(tab) {
  const windowId = tab?.windowId ?? (await chrome.windows.getCurrent()).id;
  // windowId (pas tabId) : le panneau reste ouvert au changement d'onglet.
  await chrome.sidePanel.open({ windowId });
}

chrome.runtime.onInstalled.addListener(ensureSidePanelContextMenu);
chrome.runtime.onStartup.addListener(ensureSidePanelContextMenu);

chrome.contextMenus.onClicked.addListener((info, tab) => {
  if (info.menuItemId !== SIDE_PANEL_MENU_ID) return;
  openCaptureSidePanel(tab).catch(() => {});
});

if (chrome.commands?.onCommand) {
  chrome.commands.onCommand.addListener((command, tab) => {
    if (command !== SIDE_PANEL_MENU_ID) return;
    openCaptureSidePanel(tab).catch(() => {});
  });
}

function overlayEmptyQueue() {
  return {
    items: [],
    index: 0,
    running: false,
    paused: false,
    pauseReason: "",
    tabId: null,
  };
}

function overlayIdentityKeys(value) {
  const raw = String(value || "").trim();
  const keys = raw ? [raw] : [];
  try {
    const parsed = new URL(raw);
    const vevor = parsed.pathname.match(/p_(\d{6,})/i);
    if (vevor) {
      keys.push(`vevor:${vevor[1]}`);
      const stripped = vevor[1].replace(/^0+/, "");
      if (stripped && stripped !== vevor[1]) keys.push(`vevor:${stripped}`);
    }
    const amazon = parsed.pathname.match(/\/(?:dp|gp\/product|gp\/aw\/d)\/([a-z0-9]{10})/i);
    if (amazon) keys.push(`amazon:${amazon[1].toUpperCase()}`);
  } catch {
    /* keep the raw URL only */
  }
  return keys;
}

const OVERLAY_SERVER_CACHE_TTL_MS = 60 * 1000;
let overlayKnownCache = null;
let overlayKnownRefresh = null;
const overlayPreflightCache = new Map();
let overlayPreflightRefresh = null;

function overlayServerContext(serverUrl, shopId, marketplaceId) {
  return `${serverUrl}|${shopId}|${marketplaceId}`;
}

async function refreshOverlayKnownSources({
  serverUrl,
  shopId,
  shopToken,
  marketplaceId,
  force = false,
}) {
  const context = overlayServerContext(serverUrl, shopId, marketplaceId);
  if (
    !force
    && overlayKnownCache?.context === context
    && Date.now() - overlayKnownCache.loadedAt < OVERLAY_SERVER_CACHE_TTL_MS
  ) {
    return overlayKnownCache;
  }
  if (overlayKnownRefresh?.context === context) return overlayKnownRefresh.promise;
  const promise = (async () => {
    const response = await fetch(`${serverUrl}/api/ebay/listing-sources/known`, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${shopToken}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        shopId,
        ...(marketplaceId ? { marketplaceId } : {}),
      }),
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok || !Array.isArray(payload.keys)) {
      throw new Error(payload.error || `HTTP ${response.status}`);
    }
    const result = {
      context,
      loadedAt: Date.now(),
      keys: payload.keys,
      elsewhere: payload.otherMarketplaces && typeof payload.otherMarketplaces === "object"
        ? payload.otherMarketplaces
        : {},
    };
    overlayKnownCache = result;
    await chrome.storage.local.set({
      shopKnownSourceKeys: result.keys,
      shopKnownSourceElsewhere: result.elsewhere,
    });
    return result;
  })();
  overlayKnownRefresh = { context, promise };
  try {
    return await promise;
  } finally {
    if (overlayKnownRefresh?.promise === promise) overlayKnownRefresh = null;
  }
}

async function overlaySyncState({ refreshShop = false, forceShop = false } = {}) {
  const stored = await chrome.storage.local.get([
    "captureQueue",
    "serverUrl",
    "shopId",
    "shopToken",
    "marketplaceId",
    "shopKnownSourceKeys",
    "shopKnownSourceElsewhere",
  ]);
  let shopKeys = Array.isArray(stored.shopKnownSourceKeys) ? stored.shopKnownSourceKeys : [];
  let elsewhere = stored.shopKnownSourceElsewhere && typeof stored.shopKnownSourceElsewhere === "object"
    && !Array.isArray(stored.shopKnownSourceElsewhere)
    ? stored.shopKnownSourceElsewhere
    : {};
  if (refreshShop) {
    const serverUrl = String(stored.serverUrl || DEFAULT_SERVER_URL).replace(/\/+$/, "");
    const shopId = Number(stored.shopId);
    const shopToken = String(stored.shopToken || "").trim();
    const marketplaceId = String(stored.marketplaceId || "").trim();
    if (serverUrl.startsWith("https:") && Number.isInteger(shopId) && shopId > 0 && shopToken) {
      try {
        const refreshed = await refreshOverlayKnownSources({
          serverUrl,
          shopId,
          shopToken,
          marketplaceId,
          force: forceShop,
        });
        shopKeys = refreshed.keys;
        elsewhere = refreshed.elsewhere;
      } catch {
        /* keep cached shop keys */
      }
    }
  }
  const items = Array.isArray(stored.captureQueue?.items) ? stored.captureQueue.items : [];
  return {
    ok: true,
    shopId: Number(stored.shopId) || null,
    marketplaceId: String(stored.marketplaceId || ""),
    queuedUrls: items.map((item) => item?.url).filter(Boolean),
    shopKnownSourceKeys: shopKeys,
    shopKnownSourceElsewhere: elsewhere,
  };
}

async function overlayPreflight(urls = [], { force = false } = {}) {
  const uniqueUrls = [...new Set(
    (Array.isArray(urls) ? urls : []).map((value) => String(value || "").trim()).filter(Boolean),
  )].slice(0, 250);
  const stored = await chrome.storage.local.get([
    "serverUrl", "shopId", "shopToken", "marketplaceId",
  ]);
  const serverUrl = String(stored.serverUrl || DEFAULT_SERVER_URL).replace(/\/+$/, "");
  const shopId = Number(stored.shopId);
  const shopToken = String(stored.shopToken || "").trim();
  const marketplaceId = String(stored.marketplaceId || "").trim();
  if (!serverUrl.startsWith("https:") || !Number.isInteger(shopId) || shopId <= 0 || !shopToken) {
    return { ok: false, error: "shop_not_configured", items: [] };
  }
  const context = overlayServerContext(serverUrl, shopId, marketplaceId);
  const cacheKey = (url) => `${context}|${url}`;
  const missingUrls = () => uniqueUrls.filter((url) => {
    if (force) return true;
    const cached = overlayPreflightCache.get(cacheKey(url));
    return !cached || Date.now() - cached.loadedAt >= OVERLAY_SERVER_CACHE_TTL_MS;
  });
  let missing = missingUrls();
  if (missing.length && overlayPreflightRefresh) {
    try {
      await overlayPreflightRefresh;
    } catch {
      /* the current request below remains authoritative */
    }
    missing = missingUrls();
  }
  if (missing.length) {
    const promise = (async () => {
      const response = await fetch(`${serverUrl}/api/ebay/listing-sources/preflight`, {
        method: "POST",
        headers: {
          Authorization: `Bearer ${shopToken}`,
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ shopId, marketplaceId, urls: missing }),
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok || !Array.isArray(payload.items)) {
        throw new Error(payload.error || `HTTP ${response.status}`);
      }
      const loadedAt = Date.now();
      for (const item of payload.items) {
        const url = String(item?.url || "").trim();
        if (url) overlayPreflightCache.set(cacheKey(url), { loadedAt, item });
      }
      return payload;
    })();
    overlayPreflightRefresh = promise;
    try {
      await promise;
    } catch (error) {
      return { ok: false, error: String(error?.message || error), items: [] };
    } finally {
      if (overlayPreflightRefresh === promise) overlayPreflightRefresh = null;
    }
  }
  return {
    ok: true,
    shopId,
    marketplaceId,
    items: uniqueUrls
      .map((url) => overlayPreflightCache.get(cacheKey(url))?.item)
      .filter(Boolean),
  };
}

async function overlayAddToQueue(product = {}) {
  const url = String(product.url || "").trim();
  if (!url) return { added: false, reason: "invalid" };
  const preflight = await overlayPreflight([url], { force: true });
  const guard = preflight?.items?.[0] || null;
  if (guard?.decision === "BLOCK_POLICY") {
    return { added: false, reason: "policy", guard };
  }
  // The product grid may remain open while another tab publishes an item.
  // Refresh the selected marketplace before every Add so a stale cache cannot
  // enqueue a source which is already present there.
  const authoritative = await overlaySyncState({ refreshShop: true, forceShop: true });
  const stored = await chrome.storage.local.get("captureQueue");
  const shopKeys = new Set(
    Array.isArray(authoritative.shopKnownSourceKeys) ? authoritative.shopKnownSourceKeys : [],
  );
  const incoming = new Set(overlayIdentityKeys(url));
  if ([...incoming].some((key) => shopKeys.has(key))) {
    return { added: false, reason: "shop", keys: [...incoming], guard };
  }
  const queue = stored.captureQueue && Array.isArray(stored.captureQueue.items)
    ? stored.captureQueue
    : overlayEmptyQueue();
  if (queue.items.some((item) => overlayIdentityKeys(item.url).some((key) => incoming.has(key)))) {
    return { added: false, reason: "duplicate", keys: [...incoming], guard };
  }
  queue.items.push({
    url,
    status: "pending",
    detail: "",
    title: product.title || "",
    price: product.price || "",
    image: product.image || "",
    source: product.source || "overlay",
  });
  await chrome.storage.local.set({ captureQueue: queue });
  notifyOverlayTabs();
  return { added: true, url, keys: [...incoming], guard };
}

function parseEbayListingUrl(rawUrl) {
  try {
    let value = String(rawUrl || "").trim();
    if (!value) return null;
    if (!/^https?:\/\//i.test(value)) value = `https://${value}`;
    const parsed = new URL(value);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return null;
    let host = parsed.hostname.toLowerCase().replace(/^www\./, "");
    if (host.startsWith("m.")) host = host.slice(2);
    const marketplaces = [
      ["ebay.com.au", "EBAY_AU"],
      ["ebay.co.uk", "EBAY_GB"],
      ["ebay.fr", "EBAY_FR"],
      ["ebay.de", "EBAY_DE"],
      ["ebay.com", "EBAY_US"],
    ];
    let marketplaceId = "";
    for (const [suffix, marketplace] of marketplaces) {
      if (host === suffix || host.endsWith(`.${suffix}`)) {
        marketplaceId = marketplace;
        break;
      }
    }
    if (!marketplaceId) return null;
    const match = parsed.pathname.match(/\/itm\/(?:[^/]+\/)?(\d{9,15})(?:\/|$)/i);
    if (!match) return null;
    return { marketplaceId, ebayId: match[1], url: `https://${host}/itm/${match[1]}` };
  } catch {
    return null;
  }
}

async function overlayPeekListing(listingUrl) {
  const parsed = parseEbayListingUrl(listingUrl);
  if (!parsed) return { ok: true, owned: false };
  const stored = await chrome.storage.local.get(["serverUrl", "shopId", "shopToken"]);
  const serverUrl = String(stored.serverUrl || DEFAULT_SERVER_URL).replace(/\/+$/, "");
  const shopId = Number(stored.shopId);
  const shopToken = String(stored.shopToken || "").trim();
  if (!serverUrl.startsWith("https:") || !Number.isInteger(shopId) || shopId <= 0 || !shopToken) {
    return { ok: true, owned: false };
  }
  const response = await fetch(`${serverUrl}/api/ebay/listing-regeneration/peek`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${shopToken}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ shopId, listingUrl: parsed.url }),
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) return { ok: true, owned: false };
  return { ...payload, ok: true, owned: payload.owned === true };
}

async function queueListingRegenerationFromOverlay(listingUrl) {
  const parsed = parseEbayListingUrl(listingUrl);
  if (!parsed) return { ok: false, error: "URL d'annonce eBay invalide." };
  await chrome.storage.local.set({
    pendingListingRegeneration: {
      listingUrl: parsed.url,
      requestedAt: Date.now(),
    },
  });
  return { ok: true, listingUrl: parsed.url };
}

function notifyOverlayTabs() {
  chrome.tabs.query({
    url: [
      "*://*.vevor.de/*",
      "*://vevor.de/*",
      "*://*.vevor.fr/*",
      "*://vevor.fr/*",
      "*://*.vevor.co.uk/*",
      "*://vevor.co.uk/*",
      "*://*.vevor.com/*",
      "*://vevor.com/*",
      "*://*.ebay.fr/*",
      "*://ebay.fr/*",
      "*://*.ebay.de/*",
      "*://ebay.de/*",
      "*://*.ebay.co.uk/*",
      "*://ebay.co.uk/*",
      "*://*.ebay.com/*",
      "*://ebay.com/*",
    ],
  }).then((tabs) => {
    for (const tab of tabs) {
      if (!tab.id) continue;
      chrome.tabs.sendMessage(tab.id, { type: "OVERLAY_STATE_CHANGED" }).catch(() => {});
    }
  }).catch(() => {});
}

chrome.storage.onChanged.addListener((changes, area) => {
  if (area !== "local") return;
  if (changes.marketplaceId || changes.shopId || changes.shopToken || changes.serverUrl) {
    overlaySyncState({ refreshShop: true, forceShop: true }).then(() => notifyOverlayTabs());
    return;
  }
  if (
    changes.captureQueue
    || changes.shopKnownSourceKeys
    || changes.shopKnownSourceElsewhere
  ) {
    notifyOverlayTabs();
  }
});

let listingOptimizationRun = null;

async function optimizationApi(settings, path, { method = "GET", body = null } = {}) {
  const response = await fetch(`${settings.serverUrl}${path}`, {
    method,
    headers: {
      Authorization: `Bearer ${settings.shopToken}`,
      ...(body ? { "Content-Type": "application/json" } : {}),
    },
    ...(body ? { body: JSON.stringify({ shopId: settings.shopId, ...body }) } : {}),
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok || payload.ok === false) {
    throw new Error(payload.error || `Erreur serveur HTTP ${response.status}`);
  }
  return payload;
}

async function setOptimizationState(patch) {
  const stored = await chrome.storage.local.get("listingOptimizationState");
  const next = {
    ...(stored.listingOptimizationState || {}),
    ...patch,
    updatedAt: Date.now(),
  };
  await chrome.storage.local.set({ listingOptimizationState: next });
  return next;
}

async function runAuditedOptimizationPrompt(
  settings,
  campaign,
  batch,
  workerId,
  phase,
  jobOptions,
) {
  const startedAtMs = Date.now();
  const started = await optimizationApi(
    settings,
    `/api/ebay/listing-optimization-campaigns/${campaign.id}/audit-start`,
    {
      method: "POST",
      body: {
        batchId: batch.batchId,
        leaseOwner: batch.leaseOwner,
        workerId,
        phase,
        prompt: jobOptions.prompt,
        startedAtMs,
      },
    },
  );
  const invalidAttempts = [];
  const invalidSignatures = new Set();
  let effectivePrompt = String(jobOptions.prompt || "");
  const onProgress = (event) => {
    if (event?.status === "effective_prompt" && String(event.prompt || "").trim()) {
      effectivePrompt = String(event.prompt);
      return;
    }
    if (event?.status !== "invalid_response") return;
    const attempt = {
      attemptNo: Number(event.attemptNo) || invalidAttempts.length + 1,
      raw: String(event.raw || ""),
      error: String(event.error || "JSON invalide"),
      repairPrompt: String(event.repairPrompt || ""),
      observedAtMs: Date.now(),
    };
    const signature = `${attempt.attemptNo}\u0000${attempt.raw}\u0000${attempt.error}`;
    if (invalidSignatures.has(signature)) return;
    invalidSignatures.add(signature);
    invalidAttempts.push(attempt);
  };
  try {
    const result = await startChatgptJob({ ...jobOptions, onProgress });
    await optimizationApi(
      settings,
      `/api/ebay/listing-optimization-campaigns/${campaign.id}/audit-complete`,
      {
        method: "POST",
        body: {
          interactionId: started.interactionId,
          effectivePrompt,
          responseRaw: result.raw,
          responseJson: result.json,
          invalidAttempts,
          completedAtMs: Date.now(),
        },
      },
    );
    return result;
  } catch (error) {
    await optimizationApi(
      settings,
      `/api/ebay/listing-optimization-campaigns/${campaign.id}/audit-complete`,
      {
        method: "POST",
        body: {
          interactionId: started.interactionId,
          effectivePrompt,
          responseRaw: String(error?.raw || ""),
          responseJson: null,
          invalidAttempts,
          error: error instanceof Error ? error.message : String(error),
          completedAtMs: Date.now(),
        },
      },
    ).catch(() => {});
    throw error;
  }
}

function optimizationResponseCoverage(responseJson, batch) {
  const expected = (batch?.items || []).map((item) => String(item?.ebayId || ""));
  const returnedItems = Array.isArray(responseJson?.items) ? responseJson.items : [];
  const actual = returnedItems.map((item) => String(item?.ebayId || ""));
  const counts = new Map();
  for (const ebayId of actual) counts.set(ebayId, (counts.get(ebayId) || 0) + 1);
  const expectedSet = new Set(expected);
  return {
    expected,
    missing: expected.filter((ebayId) => !counts.has(ebayId)),
    duplicates: [...counts.entries()]
      .filter(([, count]) => count > 1)
      .map(([ebayId]) => ebayId),
    unexpected: actual.filter((ebayId) => !expectedSet.has(ebayId)),
    actualCount: actual.length,
    valid: actual.length === expected.length
      && expected.every((ebayId) => counts.get(ebayId) === 1)
      && actual.every((ebayId) => expectedSet.has(ebayId)),
  };
}

function mergeOptimizationPasses(preliminary, aspectsResponse) {
  const firstItems = Array.isArray(preliminary?.items) ? preliminary.items : [];
  const secondItems = Array.isArray(aspectsResponse?.items) ? aspectsResponse.items : [];
  const firstById = new Map(
    firstItems.map((item) => [String(item?.ebayId || ""), item]),
  );
  return {
    ...aspectsResponse,
    items: secondItems.map((item) => {
      const ebayId = String(item?.ebayId || "");
      const firstChanges = firstById.get(ebayId)?.changes;
      const secondChanges = item?.changes;
      if (
        !firstChanges || typeof firstChanges !== "object" || Array.isArray(firstChanges)
        || !secondChanges || typeof secondChanges !== "object" || Array.isArray(secondChanges)
      ) {
        throw new Error(`Passages ChatGPT incohérents pour l'annonce ${ebayId || "inconnue"}.`);
      }
      const unexpected = Object.keys(secondChanges).filter(
        (key) => !["title", "categoryId", "aspects"].includes(key),
      );
      if (unexpected.length) {
        throw new Error(
          `Le second passage contient des champs interdits pour ${ebayId}: ${unexpected.join(", ")}.`,
        );
      }
      const changes = { ...firstChanges };
      if (Object.prototype.hasOwnProperty.call(secondChanges, "aspects")) {
        changes.aspects = secondChanges.aspects;
      }
      return { ...item, ebayId, changes };
    }),
  };
}

function optimizationCoverageRepairPrompt(phase, coverage) {
  const pass = phase === "category_title" ? "title/category" : "aspects";
  return [
    `Your previous ${pass} JSON response did not cover the claimed eBay batch exactly once.`,
    coverage.missing.length ? `Missing ebayId: ${coverage.missing.join(", ")}.` : "",
    coverage.duplicates.length ? `Duplicated ebayId: ${coverage.duplicates.join(", ")}.` : "",
    coverage.unexpected.length ? `Unexpected ebayId: ${coverage.unexpected.join(", ")}.` : "",
    "Return the complete corrected RFC 8259 JSON object only, without Markdown or commentary.",
    "Preserve the valid decisions from your preceding response and add or correct only what is needed.",
    "The items array must contain every following ebayId exactly once and in this exact order:",
    JSON.stringify(coverage.expected),
    phase === "category_title"
      ? "Each item may change only title and categoryId; do not return aspects."
      : "Each item may change only title, categoryId and aspects. For a changed aspect, return its complete final value array because it replaces the current value.",
  ].filter(Boolean).join("\n");
}

async function runCoveredOptimizationPrompt(
  settings,
  campaign,
  batch,
  workerId,
  phase,
  jobOptions,
) {
  let prompt = jobOptions.prompt;
  let reuseTabId = jobOptions.reuseTabId || null;
  for (let attempt = 0; attempt <= OPTIMIZATION_COVERAGE_RETRY_LIMIT; attempt += 1) {
    const result = await runAuditedOptimizationPrompt(
      settings,
      campaign,
      batch,
      workerId,
      phase,
      { ...jobOptions, prompt, reuseTabId, closeWhenDone: false },
    );
    const coverage = optimizationResponseCoverage(result.json, batch);
    if (coverage.valid) return result;
    if (attempt >= OPTIMIZATION_COVERAGE_RETRY_LIMIT) {
      throw new Error(
        `Réponse ${phase} incomplète après ${attempt + 1} tentative(s) : `
          + `${coverage.actualCount}/${coverage.expected.length} ebayId couverts.`,
      );
    }
    reuseTabId = result.tabId;
    prompt = optimizationCoverageRepairPrompt(phase, coverage);
    await setOptimizationState({
      phase: `${phase}_coverage_retry`,
      error: null,
      coverageRetry: {
        attempt: attempt + 1,
        limit: OPTIMIZATION_COVERAGE_RETRY_LIMIT,
        missing: coverage.missing,
        duplicates: coverage.duplicates,
        unexpected: coverage.unexpected,
      },
    });
  }
  throw new Error(`Réponse ${phase} incomplète.`);
}

async function runListingOptimizationCampaign(options = {}) {
  if (listingOptimizationRun) return listingOptimizationRun;
  listingOptimizationRun = (async () => {
    const settings = await loadAssistantSettings();
    const modelName = settings.aiAssistant === "chatgpt_pro"
      ? "ChatGPT Pro (modèle non exposé)"
      : "ChatGPT Free (modèle non exposé)";
    const storedState = (await chrome.storage.local.get("listingOptimizationState"))
      .listingOptimizationState || {};
    const workerId = storedState.workerId || `chrome-${crypto.randomUUID()}`;
    await setOptimizationState({
      running: true, paused: false, phase: "syncing", error: null,
      modelName, workerId,
    });
    const started = options.campaignId
      ? await optimizationApi(
          settings,
          `/api/ebay/listing-optimization-campaigns/${Number(options.campaignId)}` +
            `?shopId=${encodeURIComponent(settings.shopId)}`,
        )
      : await optimizationApi(
          settings,
          "/api/ebay/listing-optimization-campaign/start",
          {
            method: "POST",
            body: {
              modelName,
              categoriesPerLot: Number(options.categoriesPerLot) || 10,
              listingsPerPrompt: Number(options.listingsPerPrompt) || 10,
            },
          },
        );
    let campaign = started.campaign;
    await setOptimizationState({
      campaignId: campaign.id,
      campaign,
      phase: "claiming",
      synchronization: started.synchronization || storedState.synchronization || null,
    });
    while (true) {
      const current = (await chrome.storage.local.get("listingOptimizationState"))
        .listingOptimizationState || {};
      if (current.paused) {
        await setOptimizationState({ running: false, phase: "paused" });
        return;
      }
      const claimed = await optimizationApi(
        settings,
        `/api/ebay/listing-optimization-campaigns/${campaign.id}/claim-analysis`,
        {
          method: "POST",
          body: {
            workerId,
            leaseSeconds: 1800,
          },
        },
      );
      const batch = claimed.batch;
      if (!batch) {
        const status = await optimizationApi(
          settings,
          `/api/ebay/listing-optimization-campaigns/${campaign.id}?shopId=${settings.shopId}`,
        );
        campaign = status.campaign;
        await setOptimizationState({
          running: false,
          phase: campaign.remainingPromptBatches ? "waiting_workers" : "review",
          campaign,
          currentBatch: null,
        });
        return;
      }
      const afterClaim = (await chrome.storage.local.get("listingOptimizationState"))
        .listingOptimizationState || {};
      if (afterClaim.paused) {
        await optimizationApi(
          settings,
          `/api/ebay/listing-optimization-campaigns/${campaign.id}/release-analysis`,
          {
            method: "POST",
            body: {
              batchId: batch.batchId,
              leaseOwner: batch.leaseOwner,
              error: "campaign paused before analysis",
            },
          },
        );
        await setOptimizationState({
          running: false,
          phase: "paused",
          currentBatch: null,
        });
        return;
      }
      try {
        await setOptimizationState({ phase: "category", currentBatch: batch, campaign });
        const firstPass = await runCoveredOptimizationPrompt(
          settings, campaign, batch, workerId, "category_title",
          {
            kind: "optimization_category",
            prompt: batch.categoryPrompt,
            closeWhenDone: false,
          },
        );
        await setOptimizationState({ phase: "aspects", preliminary: firstPass.json });
        const aspects = await optimizationApi(
          settings,
          `/api/ebay/listing-optimization-campaigns/${campaign.id}/aspect-prompt`,
          {
            method: "POST",
            body: {
              batchId: batch.batchId,
              leaseOwner: batch.leaseOwner,
              preliminary: firstPass.json,
            },
          },
        );
        const secondPass = await runCoveredOptimizationPrompt(
          settings, campaign, batch, workerId, "aspects",
          {
            kind: "optimization_aspects",
            prompt: aspects.prompt,
            reuseTabId: firstPass.tabId,
            closeWhenDone: false,
          },
        );
        if (!Array.isArray(secondPass.json?.items)) {
          throw new Error("ChatGPT n’a pas renvoyé le tableau items attendu.");
        }
        const mergedProposal = mergeOptimizationPasses(firstPass.json, secondPass.json);
        await setOptimizationState({ phase: "submitting" });
        const submitted = await optimizationApi(
          settings,
          `/api/ebay/listing-optimization-campaigns/${campaign.id}/submit-analysis`,
          {
            method: "POST",
            body: {
              batchId: batch.batchId,
              leaseOwner: batch.leaseOwner,
              proposals: mergedProposal.items,
              modelName,
            },
          },
        );
        await closeTab(secondPass.tabId);
        await setJob({ tabId: null });
        campaign = submitted.campaign;
        await setOptimizationState({
          phase: "claiming", campaign, currentBatch: null, preliminary: null,
        });
      } catch (error) {
        await optimizationApi(
          settings,
          `/api/ebay/listing-optimization-campaigns/${campaign.id}/release-analysis`,
          {
            method: "POST",
            body: {
              batchId: batch.batchId,
              leaseOwner: batch.leaseOwner,
              error: error instanceof Error ? error.message : String(error),
            },
          },
        ).catch(() => {});
        throw error;
      }
    }
  })()
    .catch(async (error) => {
      await setOptimizationState({
        running: false,
        phase: "error",
        error: error instanceof Error ? error.message : String(error),
      });
      throw error;
    })
    .finally(() => {
      listingOptimizationRun = null;
    });
  return listingOptimizationRun;
}

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (message?.type === "GET_LISTING_OPTIMIZATION_RUN_STATE") {
    safeSendResponse(sendResponse, { ok: true, active: Boolean(listingOptimizationRun) });
    return false;
  }
  if (message?.type === "RUN_LISTING_OPTIMIZATION_CAMPAIGN") {
    safeSendResponse(sendResponse, { ok: true, accepted: true });
    runListingOptimizationCampaign(message.options || {}).catch(() => {});
    return false;
  }
  if (message?.type === "PAUSE_LISTING_OPTIMIZATION_CAMPAIGN") {
    setOptimizationState({
      paused: true,
      ...(listingOptimizationRun
        ? {}
        : { running: false, phase: "paused", error: null }),
    })
      .then(() => safeSendResponse(sendResponse, { ok: true }))
      .catch((error) => safeSendResponse(sendResponse, { ok: false, error: error.message }));
    return true;
  }
  if (message?.type === "APPLY_MANUAL_ASSISTANT_JSON") {
    (async () => {
      const categoryJson = message.categoryJson;
      const listingJson = message.listingJson;
      const hasCategory = categoryJson && typeof categoryJson === "object" && !Array.isArray(categoryJson);
      const hasListing = listingJson && typeof listingJson === "object" && !Array.isArray(listingJson);
      if (!hasCategory && !hasListing) {
        throw new Error("Aucun JSON opérateur valide à appliquer.");
      }
      assistedChainToken += 1;
      cancelActiveChatgptJob("Réponse JSON remplacée par l’opérateur.");
      assistedChainInFlight = null;
      const current = await getWorkflow();
      if (!current?.productDraftId) throw new Error("Aucun workflow produit actif.");
      const patch = {
        assistedChain: null,
        assistantNeedsManual: false,
        lastError: null,
        lastErrorCode: null,
        manualJsonOverrideAt: Date.now(),
      };
      if (hasCategory) {
        const categoryText = JSON.stringify(categoryJson, null, 2);
        patch.categoryResponseText = categoryText;
        patch.categoryResponseCount = (Number(current.categoryResponseCount) || 0) + 1;
        patch.categoryLastResponseRaw = categoryText;
        patch.status = "CATEGORY_RESPONSE";
        if (!hasListing && message.clearListing === true) {
          patch.listingResponseText = "";
          patch.listingPrompt = "";
          patch.requiredAspects = [];
          patch.primaryImageUrl = null;
        }
      }
      if (hasListing) {
        patch.listingResponseText = JSON.stringify(listingJson, null, 2);
        patch.status = "LISTING_RESPONSE";
      }
      const workflow = await patchWorkflow(patch);
      await chrome.storage.local.set({ chatgptPendingJob: null });
      await setJob({
        status: "manual_override",
        error: "JSON fourni par l’opérateur. Reprise depuis l’étape suivante…",
        raw: null,
      });
      return { ok: true, workflow };
    })()
      .then((result) => safeSendResponse(sendResponse, result))
      .catch((error) => safeSendResponse(sendResponse, {
        ok: false,
        error: error instanceof Error ? error.message : String(error),
      }));
    return true;
  }
  if (message?.type === "CHATGPT_RECOVERED_JSON") {
    (async () => {
      if (activeChatgptWait) return { ok: true, handledByLiveWaiter: true };
      const stored = await chrome.storage.local.get(["chatgptPendingJob", "chatgptJob"]);
      const pending = stored.chatgptPendingJob;
      const job = stored.chatgptJob;
      if (!pending || pending.id !== message.jobId || job?.tabId !== _sender.tab?.id) {
        return { ok: false, stale: true };
      }
      const kind = [
        "listing", "title", "category", "optimization_category", "optimization_aspects",
      ].includes(message.kind)
        ? message.kind
        : "category";
      await applyWorkflowJson(kind, message.json, message.raw || JSON.stringify(message.json));
      await setJob({ status: "done", error: null, raw: null, tabId: job.tabId });
      return { ok: true, recovered: true };
    })()
      .then((result) => safeSendResponse(sendResponse, result))
      .catch((error) => safeSendResponse(sendResponse, {
        ok: false,
        error: error instanceof Error ? error.message : String(error),
      }));
    return true;
  }
  if (message?.type === "OVERLAY_SYNC") {
    overlaySyncState({ refreshShop: message.refreshShop === true })
      .then((result) => safeSendResponse(sendResponse, result))
      .catch(() => safeSendResponse(sendResponse, { ok: false }));
    return true;
  }
  if (message?.type === "OVERLAY_PREFLIGHT") {
    overlayPreflight(message.urls)
      .then((result) => safeSendResponse(sendResponse, result))
      .catch((error) => safeSendResponse(sendResponse, {
        ok: false,
        error: error instanceof Error ? error.message : String(error),
        items: [],
      }));
    return true;
  }
  if (message?.type === "OVERLAY_ADD_TO_QUEUE") {
    overlayAddToQueue(message)
      .then((result) => safeSendResponse(sendResponse, result))
      .catch(() => safeSendResponse(sendResponse, { added: false, reason: "storage" }));
    return true;
  }
  if (message?.type === "OVERLAY_PEEK_LISTING") {
    overlayPeekListing(message.listingUrl)
      .then((result) => safeSendResponse(sendResponse, result))
      .catch(() => safeSendResponse(sendResponse, { ok: true, owned: false }));
    return true;
  }
  if (message?.type === "OVERLAY_START_LISTING_REGENERATION") {
    const windowId = _sender.tab?.windowId;
    if (windowId != null) chrome.sidePanel.open({ windowId }).catch(() => {});
    queueListingRegenerationFromOverlay(message.listingUrl)
      .then((result) => safeSendResponse(sendResponse, result))
      .catch(() => safeSendResponse(sendResponse, { ok: false, error: "Régénération impossible." }));
    return true;
  }
  if (message?.type === "FETCH_LISTING_IMAGE") {
    fetchListingImagePayload(message.url)
      .then((result) => safeSendResponse(sendResponse, result))
      .catch((error) => {
        safeSendResponse(sendResponse, {
          ok: false,
          error: error instanceof Error ? error.message : String(error),
        });
      });
    return true;
  }
  if (message?.type === "RUN_CHATGPT_ASSISTED_CHAIN") {
    // The action popup is destroyed as soon as this worker focuses ChatGPT.
    // A long-lived sendMessage response channel would then close even though
    // the durable background workflow continues successfully. Acknowledge the
    // launch immediately; progress and completion remain in chrome.storage.
    safeSendResponse(sendResponse, { ok: true, accepted: true });
    runChatgptAssistedChain({
      force: message.force === true,
      fromStep: message.fromStep || "",
    })
      .catch(() => {
        // runChatgptAssistedChain persists its terminal error for the reopened
        // popup/side panel; the launch channel is intentionally already closed.
      });
    return false;
  }
  if (message?.type === "CLOSE_COMPLETED_PRODUCT_CHATGPT") {
    closeCompletedProductChatgpt(message.workflow || {})
      .then((result) => safeSendResponse(sendResponse, { ok: true, ...result }))
      .catch((error) => safeSendResponse(sendResponse, {
        ok: false,
        error: error instanceof Error ? error.message : String(error),
      }));
    return true;
  }
  if (message?.type !== "START_CHATGPT_JOB") return;
  startChatgptJob(message)
    .then((result) => safeSendResponse(sendResponse, result))
    .catch((error) => {
      safeSendResponse(sendResponse, {
        ok: false,
        error: error instanceof Error ? error.message : String(error),
        code: error.code || null,
      });
    });
  return true;
});
