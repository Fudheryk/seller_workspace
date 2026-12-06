// Pont DOM ChatGPT pour un test manuel ponctuel des prompts eBay.
// N'utilise pas le HTML brut de la page et ne "répare" pas un JSON invalide.

(function w3lineInstallChatgptPage() {
  if (typeof globalThis.w3lineStartChatgptJob === "function") return;

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function isLoginWall() {
  const href = window.location.href;
  if (/\/auth\/|\/log-in|\/login/i.test(href)) return true;
  return Boolean(
    document.querySelector(
      '[data-testid="login-button"], button[data-testid="welcome-login-button"], ' +
        'form[action="/unauth-mweb/conversation"][data-logged-out]',
    ),
  );
}

function isGenerating() {
  if (
    document.querySelector(
      '[data-testid="stop-button"], [data-testid="composer-stop-button"], ' +
        'button[aria-label="Stop generating"], button[aria-label="Stop streaming"], ' +
        'button[aria-label="Arrêter"], button[aria-label="Arrêter la génération"], ' +
        'button[aria-label="Arrêter la réponse"], [data-is-streaming="true"], ' +
        '[data-testid^="conversation-turn"][aria-busy="true"], ' +
        '[data-markdown-text-style="assistant-message"][data-markdown-animated]',
    )
  ) return true;
  // ChatGPT changes the stop-button attributes regularly. Its visible label
  // is the most durable signal during the otherwise textless thinking phase.
  return [...document.querySelectorAll("button")].some((button) => {
    if (!isVisibleNode(button)) return false;
    const labels = [
      button.getAttribute("aria-label"),
      button.getAttribute("title"),
      button.innerText,
    ].map((value) => String(value || "").trim().toLowerCase());
    return labels.some((value) => [
      "arrêter",
      "arrêter la génération",
      "arrêter la réponse",
      "stop",
      "stop generating",
      "stop response",
      "stop streaming",
    ].includes(value));
  });
}

function isEditableNode(node) {
  if (!node) return false;
  if (node.tagName === "TEXTAREA" || node.tagName === "INPUT") return true;
  const editable = String(node.getAttribute("contenteditable") || "").toLowerCase();
  return editable === "true" || editable === "plaintext-only";
}

function isVisibleNode(node) {
  if (!node || !node.isConnected) return false;
  const style = window.getComputedStyle(node);
  return style.display !== "none" && style.visibility !== "hidden" && node.getClientRects().length > 0;
}

function composerEditor() {
  const roots = [
    document.querySelector("#prompt-textarea"),
    document.querySelector('[data-testid="prompt-textarea"]'),
    document.querySelector("#mobile-composer-prompt"),
    document.querySelector('textarea[placeholder*="ChatGPT" i]'),
    document.querySelector('textarea[aria-label*="message" i]'),
    document.querySelector('textarea[aria-label*="message" i]'),
    document.querySelector("form textarea"),
    document.querySelector("textarea"),
    document.querySelector('div[contenteditable="true"][role="textbox"]'),
    document.querySelector('[contenteditable="plaintext-only"][role="textbox"]'),
    document.querySelector('[role="textbox"][contenteditable]'),
    document.querySelector("div.ProseMirror[contenteditable='true']"),
    document.querySelector('[contenteditable="plaintext-only"]'),
    document.querySelector("form [contenteditable='true']"),
    document.querySelector("form [contenteditable='plaintext-only']"),
    document.querySelector("[contenteditable]"),
  ].filter(Boolean);
  for (const root of roots) {
    if (isEditableNode(root) && isVisibleNode(root)) return root;
    const inner = [...root.querySelectorAll("textarea, [contenteditable]")].find(
      (node) => isEditableNode(node) && isVisibleNode(node),
    );
    if (inner) return inner;
  }
  return null;
}

function submitButton() {
  const candidates = [...document.querySelectorAll(
    '#composer-submit-button, button[data-testid="send-button"], ' +
      'button[data-testid*="send" i], button[data-composer-submit], ' +
      'form button[type="submit"], button[aria-label*="send" i], ' +
      'button[aria-label*="envoyer" i], button[aria-label*="soumettre" i]',
  )].filter(isVisibleNode);
  return candidates.find(isButtonEnabled) || candidates[0] || null;
}

function isButtonEnabled(button) {
  return Boolean(
    button &&
      !button.disabled &&
      button.getAttribute("aria-disabled") !== "true",
  );
}

function assistantTurns() {
  const seen = new Set();
  const list = [];
  const add = (node) => {
    if (!node || seen.has(node)) return;
    seen.add(node);
    list.push(node);
  };
  // ChatGPT's 2026 renderer places the authoritative streamed/final text in
  // this Markdown root. Prefer it over the surrounding turn, whose text can
  // also contain status labels and action buttons.
  for (const node of document.querySelectorAll(
    '[data-markdown-text-style="assistant-message"]',
  )) {
    add(node);
  }
  for (const node of document.querySelectorAll(
    'div[data-message-author-role="assistant"], article[data-turn="assistant"], ' +
      '[data-testid="assistant-message"], .agent-turn',
  )) {
    add(node);
  }
  for (const turn of document.querySelectorAll(
    '[data-testid^="conversation-turn"], [data-turn], article[data-testid*="conversation-turn"]',
  )) {
    if (
      turn.querySelector('[data-message-author-role="user"]') &&
      !turn.querySelector('[data-message-author-role="assistant"]')
    ) {
      continue;
    }
    add(
      turn.querySelector('[data-message-author-role="assistant"]') || turn,
    );
  }
  return list;
}

function lastAssistantTurn() {
  const markdown = document.querySelectorAll(
    '[data-markdown-text-style="assistant-message"]',
  );
  if (markdown.length) return markdown[markdown.length - 1];
  const direct = document.querySelectorAll(
    'div[data-message-author-role="assistant"], article[data-turn="assistant"], ' +
      '[data-testid="assistant-message"]',
  );
  if (direct.length) return direct[direct.length - 1];
  const turns = document.querySelectorAll(
    '[data-testid^="conversation-turn"], [data-turn], article[data-testid*="conversation-turn"]',
  );
  for (let index = turns.length - 1; index >= 0; index -= 1) {
    const assistant = turns[index].querySelector('[data-message-author-role="assistant"]');
    if (assistant) return assistant;
    if (!turns[index].querySelector('[data-message-author-role="user"]')) return turns[index];
  }
  return null;
}

function userTurns() {
  const seen = new Set();
  const turns = [];
  const add = (node) => {
    if (!node || seen.has(node)) return;
    seen.add(node);
    turns.push(node);
  };
  for (const node of document.querySelectorAll(
    '[data-message-author-role="user"], article[data-turn="user"], [data-testid="user-message"]',
  )) {
    add(node);
  }
  for (const turn of document.querySelectorAll('[data-testid^="conversation-turn"]')) {
    add(turn.querySelector('[data-message-author-role="user"]'));
  }
  return turns;
}

function promptAppearsInUserTurn(prompt) {
  const sample = String(prompt || "").slice(0, 120).replace(/\s+/g, " ").trim();
  if (!sample) return false;
  return [...userTurns()].some((turn) =>
    String(turn.innerText || turn.textContent || "").replace(/\s+/g, " ").includes(sample)
  );
}

function turnCandidateTexts(turn) {
  if (!turn) return [];
  const seen = new Set();
  const texts = [];
  const add = (value) => {
    const text = String(value || "").trim();
    if (!text || seen.has(text)) return;
    seen.add(text);
    texts.push(text);
  };
  if (turn.matches?.('[data-markdown-text-style="assistant-message"]')) {
    add(turn.innerText || turn.textContent);
  }
  for (const node of turn.querySelectorAll(
    '[data-markdown-text-style="assistant-message"], pre code, pre, code, ' +
      ".markdown, .whitespace-pre-wrap, [class*='markdown']",
  )) {
    add(node.innerText || node.textContent);
  }
  add(turn.innerText);
  add(turn.textContent);
  return texts;
}

function fencedBodies(text) {
  const bodies = [];
  let from = 0;
  while (from < text.length) {
    const fenceStart = text.indexOf("```", from);
    if (fenceStart < 0) break;
    let cursor = fenceStart + 3;
    if (text.slice(cursor, cursor + 4).toLowerCase() === "json") cursor += 4;
    if (text[cursor] === "\r") cursor += 1;
    if (text[cursor] === "\n") cursor += 1;
    const fenceEnd = text.indexOf("```", cursor);
    if (fenceEnd < 0) {
      bodies.push(text.slice(cursor).trim());
      break;
    }
    bodies.push(text.slice(cursor, fenceEnd).trim());
    from = fenceEnd + 3;
  }
  return bodies;
}

function sliceBalancedObject(text, start) {
  let depth = 0;
  let inString = false;
  let escape = false;
  for (let index = start; index < text.length; index += 1) {
    const char = text[index];
    if (inString) {
      if (escape) {
        escape = false;
        continue;
      }
      if (char === "\\") {
        escape = true;
        continue;
      }
      if (char === '"') inString = false;
      continue;
    }
    if (char === '"') {
      inString = true;
      continue;
    }
    if (char === "{") depth += 1;
    else if (char === "}") {
      depth -= 1;
      if (depth === 0) return text.slice(start, index + 1);
    }
  }
  return null;
}

function parseJsonObject(candidate) {
  try {
    const parsed = JSON.parse(candidate);
    if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
      return { parsed, raw: candidate };
    }
  } catch {
    // Candidat suivant.
  }
  return null;
}

function isCategoryResponse(parsed) {
  return typeof parsed?.selected_category_id === "string" && parsed.selected_category_id;
}

function isListingResponse(parsed) {
  return typeof parsed?.title === "string" && parsed.title.trim() && Array.isArray(parsed.aspects);
}

function isTitleResponse(parsed) {
  if (typeof parsed?.title !== "string" || !parsed.title.trim()) return false;
  return Object.keys(parsed).every((key) => key === "title");
}

function findJsonObjects(text) {
  const results = [];
  const raw = String(text || "");
  const bodies = [raw, ...fencedBodies(raw)];
  const braceStart = raw.indexOf("{");
  const braceEnd = raw.lastIndexOf("}");
  if (braceStart >= 0 && braceEnd > braceStart) {
    bodies.push(raw.slice(braceStart, braceEnd + 1));
  }
  for (const body of bodies) {
    const parsed = parseJsonObject(String(body || "").trim());
    if (parsed) results.push(parsed);
  }
  for (let index = 0; index < raw.length; index += 1) {
    if (raw[index] !== "{") continue;
    const slice = sliceBalancedObject(raw, index);
    if (!slice) continue;
    const parsed = parseJsonObject(slice);
    if (parsed) {
      results.push(parsed);
      index += slice.length - 1;
    }
  }
  return results;
}

function preferResponseJson(items, previousRaw, kind = "") {
  const fresh = items.filter((item) => item.raw !== previousRaw);
  const responses = fresh.filter((item) => jsonMatchesJobKind(item.parsed, kind));
  if (!responses.length) return null;
  return responses.reduce((best, item) =>
    item.raw.length >= (best.raw || "").length ? item : best,
  );
}

function jsonMatchesJobKind(parsed, kind) {
  if (kind === "listing") return isListingResponse(parsed);
  if (kind === "title") return isTitleResponse(parsed);
  if (kind === "category") return isCategoryResponse(parsed);
  if (kind === "optimization_category" || kind === "optimization_aspects") {
    const validEnvelope = Boolean(
      parsed
      && !Array.isArray(parsed)
      && Array.isArray(parsed.items)
      && parsed.items.length > 0
      && parsed.items.every((item) => (
        item
        && typeof item === "object"
        && !Array.isArray(item)
        && String(item.ebayId || "").trim()
        && item.changes
        && typeof item.changes === "object"
        && !Array.isArray(item.changes)
      )),
    );
    if (!validEnvelope) return false;
    if (kind === "optimization_aspects") {
      return parsed.items.every((item) => (
        !Object.prototype.hasOwnProperty.call(item.changes, "aspects")
        || (
          item.changes.aspects
          && typeof item.changes.aspects === "object"
          && !Array.isArray(item.changes.aspects)
        )
      ));
    }
    return true;
  }
  return isCategoryResponse(parsed) || isListingResponse(parsed) || isTitleResponse(parsed);
}

function tryParseJsonObject(text) {
  return preferResponseJson(findJsonObjects(text), "");
}

function extractAssistantJson(turn, previousRaw = "", kind = "") {
  const items = [];
  for (const text of turnCandidateTexts(turn)) {
    items.push(...findJsonObjects(text));
  }
  return preferResponseJson(items, previousRaw, kind);
}

function extractBestJson(previousRaw = "", kind = "") {
  const last = lastAssistantTurn();
  if (last) {
    const fromLast = preferResponseJson(
      turnCandidateTexts(last).flatMap((text) => findJsonObjects(text)),
      previousRaw,
      kind,
    );
    if (fromLast) return fromLast;
  }
  if (previousRaw || kind) return null;
  const turns = assistantTurns();
  const items = [];
  for (const turn of turns) {
    for (const text of turnCandidateTexts(turn)) {
      items.push(...findJsonObjects(text));
    }
  }
  return preferResponseJson(items, previousRaw, kind);
}

function getLastAssistantRaw() {
  const extracted = extractBestJson("");
  if (extracted) return extracted.raw;
  const turns = assistantTurns();
  const last = turns[turns.length - 1];
  if (!last) {
    throw new Error("Aucune réponse assistant ChatGPT.");
  }
  return turnCandidateTexts(last)[0] || last.textContent.trim();
}

function getLastAssistantJSON(rawValue) {
  const raw = rawValue == null ? getLastAssistantRaw() : rawValue;
  const extracted = preferResponseJson(findJsonObjects(raw), "", currentJobKind)
    || extractBestJson("", currentJobKind);
  if (extracted) return extracted.parsed;
  throw Object.assign(new Error("Réponse ChatGPT sans objet JSON."), { raw });
}

async function waitForComposer(timeoutMs = 15000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    if (isLoginWall()) {
      throw Object.assign(new Error("Connectez-vous à ChatGPT, puis relancez."), {
        code: "needs_login",
      });
    }
    if (composerEditor()) return;
    await sleep(250);
  }
  throw new Error("ChatGPT n'a pas affiché la zone de prompt.");
}

async function waitUntilIdle(timeoutMs = 4000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    if (!isGenerating()) return true;
    await sleep(250);
  }
  return !isGenerating();
}

function selectEditorContents(editor) {
  try {
    const selection = window.getSelection();
    const range = document.createRange();
    range.selectNodeContents(editor);
    selection.removeAllRanges();
    selection.addRange(range);
  } catch {
    document.execCommand("selectAll", false, null);
  }
}

function pasteViaClipboardEvent(editor, text) {
  const transfer = new DataTransfer();
  transfer.setData("text/plain", text);
  const event = new Event("paste", { bubbles: true, cancelable: true });
  Object.defineProperty(event, "clipboardData", { value: transfer });
  return editor.dispatchEvent(event);
}

function requestListingImage(url) {
  return new Promise((resolve) => {
    try {
      chrome.runtime.sendMessage({ type: "FETCH_LISTING_IMAGE", url }, (response) => {
        if (chrome.runtime.lastError) {
          resolve({ ok: false });
          return;
        }
        resolve(response || { ok: false });
      });
    } catch {
      resolve({ ok: false });
    }
  });
}

function filenameFromImagePayload(url, mime, filename) {
  if (filename && /\.(jpe?g|png|webp|gif)$/i.test(filename)) return filename;
  try {
    const last = decodeURIComponent(new URL(url).pathname.split("/").pop() || "product");
    if (/\.(jpe?g|png|webp|gif)$/i.test(last)) return last.slice(0, 80);
  } catch {
    // Conservé le type MIME.
  }
  const ext = String(mime || "").includes("png")
    ? "png"
    : String(mime || "").includes("webp")
      ? "webp"
      : "jpg";
  return `product.${ext}`;
}

function fileFromBase64(base64, mime, filename) {
  const binary = atob(base64);
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) {
    bytes[index] = binary.charCodeAt(index);
  }
  return new File([bytes], filename, { type: mime || "image/jpeg" });
}

const CHATGPT_IMAGE_MAX_DIMENSION = 1600;
const CHATGPT_IMAGE_JPEG_QUALITY = 0.9;

async function compressedListingImage(file) {
  if (!file || String(file.type || "").toLowerCase() === "image/gif") return file;
  let bitmap;
  try {
    bitmap = await createImageBitmap(file);
    const longest = Math.max(bitmap.width, bitmap.height);
    const scale = longest > CHATGPT_IMAGE_MAX_DIMENSION
      ? CHATGPT_IMAGE_MAX_DIMENSION / longest
      : 1;
    const width = Math.max(1, Math.round(bitmap.width * scale));
    const height = Math.max(1, Math.round(bitmap.height * scale));
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const context = canvas.getContext("2d", { alpha: false });
    if (!context) return file;
    context.fillStyle = "#ffffff";
    context.fillRect(0, 0, width, height);
    context.imageSmoothingEnabled = true;
    context.imageSmoothingQuality = "high";
    context.drawImage(bitmap, 0, 0, width, height);
    const blob = await new Promise((resolve) => {
      canvas.toBlob(resolve, "image/jpeg", CHATGPT_IMAGE_JPEG_QUALITY);
    });
    if (!blob || blob.size >= file.size) return file;
    const filename = String(file.name || "product")
      .replace(/\.(?:jpe?g|png|webp)$/i, "")
      .slice(0, 72);
    return new File([blob], `${filename || "product"}.jpg`, {
      type: "image/jpeg",
      lastModified: file.lastModified || Date.now(),
    });
  } catch {
    return file;
  } finally {
    if (bitmap && typeof bitmap.close === "function") bitmap.close();
  }
}

function composerFileInput() {
  const inputs = [...document.querySelectorAll("form input[type='file'], input[type='file']")];
  return (
    inputs.find((input) => /image/i.test(String(input.accept || "")))
    || inputs[0]
    || null
  );
}

async function setComposerFile(file) {
  const input = composerFileInput();
  if (input) {
    const transfer = new DataTransfer();
    transfer.items.add(file);
    input.files = transfer.files;
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));
    await sleep(400);
    return true;
  }
  const editor = composerEditor();
  if (!editor) return false;
  const transfer = new DataTransfer();
  transfer.items.add(file);
  editor.focus();
  const event = new Event("paste", { bubbles: true, cancelable: true });
  Object.defineProperty(event, "clipboardData", { value: transfer });
  editor.dispatchEvent(event);
  await sleep(400);
  return true;
}

async function waitForAttachmentReady(timeoutMs = 30000) {
  const start = Date.now();
  await sleep(800);
  const changes = observeDomChanges(document.body, 400);
  while (Date.now() - start < timeoutMs) {
    const uploading = document.querySelector(
      '[data-testid*="upload"][aria-busy="true"], [role="progressbar"], ' +
        '[data-state="loading"][data-testid*="attachment"]',
    );
    if (!uploading) {
      changes.disconnect();
      return;
    }
    await changes.wait(Math.min(750, timeoutMs - (Date.now() - start)));
  }
  changes.disconnect();
  throw Object.assign(
    new Error("L'image est toujours en cours d'envoi vers ChatGPT."),
    { code: "image_upload_timeout" },
  );
}

async function attachListingImage(imageUrl) {
  const url = String(imageUrl || "").trim();
  if (!url) return;
  const payload = await requestListingImage(url);
  if (!payload?.ok || !payload.base64) return;
  const original = fileFromBase64(
    payload.base64,
    payload.mime,
    filenameFromImagePayload(url, payload.mime, payload.filename),
  );
  const file = payload.imagePrepared ? original : await compressedListingImage(original);
  await setComposerFile(file);
  await waitForAttachmentReady();
}

async function fillPrompt(text) {
  const editor = composerEditor();
  if (!editor) {
    throw new Error("Zone de prompt ChatGPT introuvable.");
  }
  editor.scrollIntoView({ block: "center", inline: "nearest" });
  editor.click();
  editor.focus();
  await sleep(50);
  if (editor.tagName === "TEXTAREA" || editor.tagName === "INPUT") {
    const proto = editor.tagName === "INPUT" ? HTMLInputElement.prototype : HTMLTextAreaElement.prototype;
    const descriptor = Object.getOwnPropertyDescriptor(proto, "value");
    descriptor.set.call(editor, text);
    editor.dispatchEvent(new Event("input", { bubbles: true }));
    return;
  }
  selectEditorContents(editor);
  try {
    document.execCommand("insertText", false, text);
  } catch {
    // Un prompt trop long peut faire échouer insertText d'un seul bloc.
  }
  dispatchComposerInput(editor);
  await sleep(80);
  if (promptLooksInserted(editor, text) || isButtonEnabled(submitButton())) return;

  selectEditorContents(editor);
  document.execCommand("delete", false, null);
  pasteViaClipboardEvent(editor, text);
  dispatchComposerInput(editor);
  await sleep(80);
  if (promptLooksInserted(editor, text) || isButtonEnabled(submitButton())) return;

  selectEditorContents(editor);
  const chunkSize = 1500;
  for (let index = 0; index < text.length; index += chunkSize) {
    document.execCommand("insertText", false, text.slice(index, index + chunkSize));
    if (index + chunkSize < text.length) await sleep(10);
  }
  dispatchComposerInput(editor);
  await sleep(80);
  if (promptLooksInserted(editor, text) || isButtonEnabled(submitButton())) return;
  throw new Error("Impossible d'insérer le prompt dans ChatGPT.");
}

function promptLooksInserted(editor, text) {
  const visible = String(editor.innerText || editor.textContent || "").replace(/\s+/g, " ");
  const sample = String(text || "")
    .slice(0, 48)
    .replace(/\s+/g, " ")
    .trim();
  return Boolean(sample) && visible.includes(sample);
}

function dispatchComposerInput(editor) {
  try {
    editor.dispatchEvent(
      new InputEvent("input", {
        bubbles: true,
        cancelable: true,
        inputType: "insertFromPaste",
        data: "",
      }),
    );
  } catch {
    editor.dispatchEvent(new Event("input", { bubbles: true }));
  }
}

async function submitComposer(timeoutMs = 8000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    const button = submitButton();
    if (isButtonEnabled(button)) {
      button.click();
      return;
    }
    await sleep(150);
  }
  const editor = composerEditor();
  const userCountBefore = userTurns().length;
  if (editor && isVisibleNode(editor) && !isGenerating()) {
    editor.focus();
    const eventOptions = {
      key: "Enter",
      code: "Enter",
      keyCode: 13,
      which: 13,
      bubbles: true,
      cancelable: true,
      shiftKey: false,
    };
    editor.dispatchEvent(new KeyboardEvent("keydown", eventOptions));
    editor.dispatchEvent(new KeyboardEvent("keypress", eventOptions));
    editor.dispatchEvent(new KeyboardEvent("keyup", eventOptions));
    const fallbackStart = Date.now();
    while (Date.now() - fallbackStart < 2500) {
      if (isGenerating() || userTurns().length > userCountBefore) return;
      await sleep(100);
    }
    // waitUntilPromptAccepted performs the longer, authoritative check. Do not
    // click or press Enter a second time here: that could duplicate a delayed send.
    return;
  }
  const visibleButtons = [...document.querySelectorAll("button")]
    .filter(isVisibleNode)
    .length;
  throw Object.assign(
    new Error(
      `Envoi ChatGPT impossible : bouton inactif et repli Entrée refusé ` +
        `(éditeur=${Boolean(editor)}, boutons visibles=${visibleButtons}).`,
    ),
    { code: "composer_submit_unavailable" },
  );
}

async function waitUntilPromptAccepted(userCountBefore, timeoutMs = 12000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    if (isGenerating()) return;
    if (userTurns().length > userCountBefore) return;
    await sleep(250);
  }
  throw Object.assign(new Error("ChatGPT n'a pas envoyé le prompt."), {
    code: "prompt_not_accepted",
  });
}

async function submitPromptReliably(port, webPrompt, maxAttempts = 3) {
  let lastError = null;
  for (let attempt = 1; attempt <= maxAttempts; attempt += 1) {
    const userCountBefore = userTurns().length;
    const editor = composerEditor();
    if (!editor || !promptLooksInserted(editor, webPrompt)) {
      await fillPrompt(webPrompt);
    }
    await report(port, attempt === 1 ? "submitting" : "submitting_retry", {
      attempt,
      maxAttempts,
    });
    await submitComposer();
    try {
      await waitUntilPromptAccepted(userCountBefore);
      return;
    } catch (error) {
      lastError = error;
      // ChatGPT can acknowledge a click late. Give the DOM a grace period before
      // clicking again, otherwise the same prompt could be submitted twice.
      const graceStartedAt = Date.now();
      while (Date.now() - graceStartedAt < 5000) {
        if (isGenerating() || userTurns().length > userCountBefore) return;
        await sleep(250);
      }
      if (attempt >= maxAttempts) break;
      await report(port, "prompt_submit_retry", {
        attempt,
        maxAttempts,
        error: error instanceof Error ? error.message : String(error),
      });
      if (!await waitUntilIdle(10000)) return;
    }
  }
  throw lastError || Object.assign(new Error("ChatGPT n'a pas envoyé le prompt."), {
    code: "prompt_not_accepted",
  });
}

function lastAssistantExtraction() {
  return extractBestJson("");
}

function scrollConversationToBottom() {
  const scroller =
    document.querySelector("[data-testid='conversation-panel']") ||
    document.querySelector("main") ||
    document.scrollingElement;
  if (scroller) scroller.scrollTop = scroller.scrollHeight;
}

const JSON_STABLE_MS = 400;
const JSON_STABLE_WHILE_GENERATING_MS = 5000;
const INVALID_RESPONSE_STABLE_MS = 3000;
const DOM_CHANGE_THROTTLE_MS = 600;
const DOM_DIAGNOSTIC_EVENTS_PER_PROMPT = 30;
let currentDomDiagnostic = null;

function diagnosticDomSnapshot(event, extra = {}) {
  const assistant = lastAssistantTurn();
  const visibleButtons = [...document.querySelectorAll("button")]
    .filter(isVisibleNode)
    .map((button) => ({
      ariaLabel: button.getAttribute("aria-label") || "",
      title: button.getAttribute("title") || "",
      text: String(button.innerText || "").trim().slice(0, 120),
      testId: button.getAttribute("data-testid") || "",
      disabled: Boolean(button.disabled || button.getAttribute("aria-disabled") === "true"),
    }))
    .filter((button) => button.ariaLabel || button.title || button.text || button.testId)
    .slice(-30);
  const statusNodes = [...document.querySelectorAll('[role="status"]')];
  const assistantText = String(assistant?.innerText || assistant?.textContent || "").trim();
  return {
    at: new Date().toISOString(),
    elapsedMs: currentDomDiagnostic
      ? Date.now() - currentDomDiagnostic.jobStartedAt
      : 0,
    event,
    kind: currentJobKind || "",
    generating: isGenerating(),
    assistantCount: assistantTurns().length,
    assistantTextLength: assistantText.length,
    assistantTextPreview: assistantText.slice(-1000),
    assistantOuterHTML: String(assistant?.outerHTML || "").slice(0, 120000),
    composerOuterHTML: String(composerEditor()?.closest("form")?.outerHTML || "").slice(0, 30000),
    status: statusNodes.map((node) => String(node.textContent || "").trim()).filter(Boolean),
    statusOuterHTML: statusNodes.map((node) => String(node.outerHTML || "").slice(0, 10000)),
    visibleButtons,
    selectors: {
      stopButton: Boolean(document.querySelector('[data-testid="stop-button"]')),
      composerStopButton: Boolean(document.querySelector('[data-testid="composer-stop-button"]')),
      sendButton: Boolean(document.querySelector('[data-testid="send-button"], #composer-submit-button')),
      busyTurn: Boolean(document.querySelector('[data-testid^="conversation-turn"][aria-busy="true"]')),
      streaming: Boolean(document.querySelector('[data-is-streaming="true"]')),
      animatedAssistant: Boolean(document.querySelector(
        '[data-markdown-text-style="assistant-message"][data-markdown-animated]',
      )),
    },
    ...extra,
  };
}

function nativeTelemetrySnapshot(event, extra = {}) {
  const assistant = lastAssistantTurn();
  const assistantText = String(assistant?.innerText || assistant?.textContent || "").trim();
  return {
    at: new Date().toISOString(),
    elapsedMs: currentDomDiagnostic
      ? Date.now() - currentDomDiagnostic.jobStartedAt
      : 0,
    event,
    jobId: currentDomDiagnostic?.jobId || "",
    kind: currentJobKind || "",
    itemIndex: currentDomDiagnostic?.itemIndex || null,
    ebayId: currentDomDiagnostic?.ebayId || "",
    sourceUrl: currentDomDiagnostic?.sourceUrl || "",
    generating: isGenerating(),
    assistantCount: assistantTurns().length,
    assistantTextLength: assistantText.length,
    assistantTextPreview: assistantText.slice(-300),
    stopButton: Boolean(document.querySelector(
      '[data-testid="stop-button"], [data-testid="composer-stop-button"]',
    )),
    sendButton: Boolean(document.querySelector(
      '[data-testid="send-button"], #composer-submit-button',
    )),
    busyTurn: Boolean(document.querySelector(
      '[data-testid^="conversation-turn"][aria-busy="true"]',
    )),
    animatedAssistant: Boolean(document.querySelector(
      '[data-markdown-text-style="assistant-message"][data-markdown-animated]',
    )),
    ...extra,
  };
}

async function recordDomDiagnostic(event, extra = {}) {
  if (!currentDomDiagnostic) return;
  try {
    const stored = await chrome.storage.local.get([
      "chatgptDomDiagnosticReport",
      "chatgptDomTelemetry",
    ]);
    const nativeEvents = Array.isArray(stored.chatgptDomTelemetry?.events)
      ? stored.chatgptDomTelemetry.events.slice(-29)
      : [];
    const failed = /failed|timeout|invalid/i.test(event);
    const nativeEvent = nativeTelemetrySnapshot(event, extra);
    if (failed) {
      const detailed = diagnosticDomSnapshot(event, extra);
      nativeEvent.failureDom = {
        assistantOuterHTML: detailed.assistantOuterHTML,
        composerOuterHTML: detailed.composerOuterHTML,
        statusOuterHTML: detailed.statusOuterHTML,
        visibleButtons: detailed.visibleButtons,
        selectors: detailed.selectors,
      };
    }
    await chrome.storage.local.set({
      chatgptDomTelemetry: {
        schemaVersion: 1,
        recorderVersion: "listing-capture-native-v1",
        updatedAt: nativeEvent.at,
        events: [...nativeEvents, nativeEvent],
      },
    });
    if (!currentDomDiagnostic.diagnostic) return;
    const report = stored.chatgptDomDiagnosticReport;
    if (!report || report.runId !== currentDomDiagnostic.runId) return;
    const allEvents = Array.isArray(report.events) ? report.events : [];
    const otherPrompts = allEvents.filter((entry) => entry.jobId !== currentDomDiagnostic.jobId);
    const thisPrompt = allEvents
      .filter((entry) => entry.jobId === currentDomDiagnostic.jobId)
      .slice(-(DOM_DIAGNOSTIC_EVENTS_PER_PROMPT - 1));
    const events = [...otherPrompts, ...thisPrompt];
    events.push({
      ...currentDomDiagnostic,
      ...diagnosticDomSnapshot(event, extra),
    });
    await chrome.storage.local.set({
      chatgptDomDiagnosticReport: { ...report, events },
    });
  } catch {
    // Le diagnostic ne doit jamais perturber la génération réelle.
  }
}
// Une soumission initiale et quatre corrections : cinq réponses LLM au total.
const RETRIEVAL_RETRY_COUNT = 4;
const JSON_REPAIR_PROMPT =
  "La réponse précédente n'est pas un objet JSON valide. " +
  "Renvoie uniquement l'objet JSON demandé, sans markdown ni texte autour. " +
  "Il doit être accepté par JSON.parse : pas de virgule finale et chaque guillemet " +
  "double à l'intérieur d'une chaîne doit utiliser la séquence d'échappement JSON appropriée. " +
  "Utilise du texte simple et évite les guillemets décoratifs, antislashs, retours à la ligne, " +
  "caractères de contrôle et symboles non indispensables dans les valeurs.";
const CATEGORY_REPAIR_PROMPT =
  "La réponse précédente n'est pas le JSON CATEGORY demandé " +
  "(selected_category_id, reason, evidence). " +
  "Ne renvoie pas title ni aspects. " +
  "Renvoie uniquement cet objet JSON strict, sans markdown ni texte autour. " +
  "Échappe les guillemets internes selon JSON et n'ajoute aucune virgule finale. " +
  "Utilise du texte simple dans reason. Évite les guillemets décoratifs, antislashs, retours " +
  "à la ligne, caractères de contrôle et symboles non indispensables. Conserve evidence " +
  "verbatim, mais échappe tout caractère sensible conformément à JSON.";
const LISTING_REPAIR_PROMPT =
  "La réponse précédente n'est pas le JSON FIELDS demandé " +
  "(uniquement title et aspects). " +
  "Ne renvoie pas selected_category_id. " +
  "Régénère l'objet complet depuis le prompt FIELDS déjà présent dans cette conversation. " +
  "Renvoie uniquement cet objet JSON strict dans un unique bloc de code balisé json, " +
  "sans texte avant ou après. " +
  "Échappe les guillemets internes selon JSON et n'ajoute aucune virgule finale. " +
  "Évite les guillemets décoratifs, antislashs, retours à la ligne bruts, caractères de contrôle " +
  "et symboles non indispensables dans les valeurs; si un caractère est requis, échappe-le selon JSON.";
const TITLE_REPAIR_PROMPT =
  "La réponse précédente n'est pas le JSON TITLE demandé. " +
  "Renvoie uniquement un objet JSON strict contenant exactement la clé title, sans aspects, " +
  "description, images, selected_category_id, markdown ni texte autour. " +
  "Le titre doit respecter les contraintes du prompt TITLE déjà présent dans cette conversation.";
const OPTIMIZATION_ASPECTS_REPAIR_PROMPT =
  "La réponse précédente n'est pas le JSON du second passage demandé. " +
  "Renvoie uniquement un objet JSON strict contenant items. Chaque item doit conserver " +
  "exactement son ebayId et ses firstPassChanges. Ajoute un objet aspects uniquement lorsqu'un " +
  "aspect change réellement; changes peut rester vide ou contenir seulement le titre/la catégorie " +
  "du premier passage. N'omets aucun item et n'ajoute aucun texte ou Markdown.";
const LISTING_CODE_BLOCK_INSTRUCTION =
  "\n\nCHATGPT WEB RENDERING REQUIREMENT: For this FIELDS response only, put the complete " +
  "RFC 8259 JSON object inside exactly one fenced code block labelled json. Do not write " +
  "anything before or after that code block. This final rendering requirement overrides " +
  "earlier instructions that say not to use a Markdown fence; every JSON field must " +
  "remain unchanged inside the code block.";
const JSON_SAFE_STRING_INSTRUCTION =
  "\n\nJSON SAFETY: Use simple text and avoid nonessential decorative quotes, backslashes, " +
  "raw line breaks, control characters, or decorative symbols inside string values. " +
  "Preserve required verbatim evidence and URLs, but escape every JSON-sensitive character " +
  "according to RFC 8259.";

let currentJobKind = "";

function chatgptWebPrompt(prompt, kind = currentJobKind) {
  const text = String(prompt || "");
  let result = text.includes("JSON SAFETY:") ? text : text + JSON_SAFE_STRING_INSTRUCTION;
  if (kind === "listing" && !result.includes("CHATGPT WEB RENDERING REQUIREMENT:")) {
    result += LISTING_CODE_BLOCK_INSTRUCTION;
  }
  return result;
}

function jsonRepairPrompt(kind = currentJobKind) {
  if (kind === "optimization_aspects") return OPTIMIZATION_ASPECTS_REPAIR_PROMPT;
  if (kind === "listing") return LISTING_REPAIR_PROMPT;
  if (kind === "title") return TITLE_REPAIR_PROMPT;
  if (kind === "category") return CATEGORY_REPAIR_PROMPT;
  return JSON_REPAIR_PROMPT;
}

function observeDomChanges(root, throttleMs = DOM_CHANGE_THROTTLE_MS) {
  let revision = 0;
  let throttleTimer = null;
  const waiters = new Set();
  const flush = () => {
    throttleTimer = null;
    revision += 1;
    for (const wake of [...waiters]) wake();
  };
  const observer = new MutationObserver(() => {
    if (throttleTimer == null) throttleTimer = setTimeout(flush, throttleMs);
  });
  observer.observe(root || document.body, {
    subtree: true,
    childList: true,
    characterData: true,
    attributes: true,
    attributeFilter: ["aria-busy", "data-is-streaming", "data-state"],
  });
  return {
    async wait(timeoutMs) {
      const before = revision;
      if (timeoutMs <= 0) return revision;
      await new Promise((resolve) => {
        let timeoutId;
        const wake = () => {
          if (revision === before) return;
          waiters.delete(wake);
          clearTimeout(timeoutId);
          resolve();
        };
        waiters.add(wake);
        timeoutId = setTimeout(() => {
          waiters.delete(wake);
          resolve();
        }, timeoutMs);
      });
      return revision;
    },
    disconnect() {
      observer.disconnect();
      if (throttleTimer != null) clearTimeout(throttleTimer);
      throttleTimer = null;
      revision += 1;
      for (const wake of [...waiters]) wake();
      waiters.clear();
    },
  };
}

async function waitForCompletion(timeoutMs, previousRaw, port) {
  const start = Date.now();
  let lastSignature = "";
  let stableSince = Date.now();
  let lastInvalidSignature = "";
  let invalidStableSince = Date.now();
  let sawGenerationInProgress = false;
  let diagnosticSignature = "";
  let lastBeat = 0;
  scrollConversationToBottom();
  const changes = observeDomChanges(document.querySelector("main") || document.body);
  try {
    while (Date.now() - start < timeoutMs) {
    const generating = isGenerating();
    if (generating) sawGenerationInProgress = true;
    const extracted = extractBestJson(previousRaw, currentJobKind);
    if (currentDomDiagnostic) {
      const assistant = lastAssistantTurn();
      const nextDiagnosticSignature = JSON.stringify({
        generating,
        // The on-demand recorder follows text growth. Native telemetry only
        // records state transitions so token streaming never causes writes.
        textLength: currentDomDiagnostic.diagnostic
          ? String(assistant?.innerText || assistant?.textContent || "").trim().length
          : Boolean(String(assistant?.innerText || assistant?.textContent || "").trim()),
        hasJson: Boolean(extracted),
        animated: Boolean(assistant?.hasAttribute?.("data-markdown-animated")),
      });
      if (nextDiagnosticSignature !== diagnosticSignature) {
        diagnosticSignature = nextDiagnosticSignature;
        await recordDomDiagnostic("response_state_changed", {
          hasExpectedJson: Boolean(extracted),
          sawGenerationInProgress,
        });
      }
    }
    const signature = extracted ? extracted.raw : "";
    if (extracted && signature !== previousRaw) {
      if (signature === lastSignature) {
        const stableTarget = generating
          ? JSON_STABLE_WHILE_GENERATING_MS
          : JSON_STABLE_MS;
        if (Date.now() - stableSince >= stableTarget) {
          await recordDomDiagnostic("json_stable", { sawGenerationInProgress });
          return extracted.raw;
        }
      } else {
        lastSignature = signature;
        stableSince = Date.now();
      }
    } else {
      lastSignature = "";
      stableSince = Date.now();
    }
    if (!extracted && !generating) {
      const last = lastAssistantTurn();
      const raw = last ? turnCandidateTexts(last).join("\n").trim() : "";
      const isNewResponse = raw && raw !== previousRaw && !raw.includes(previousRaw);
      if (isNewResponse) {
        // A short prose preamble can be rendered before the JSON while GPT is
        // still preparing its answer. Only reject it after this tab actually
        // observed generation in progress and then observed a stable end.
        if (
          sawGenerationInProgress &&
          raw === lastInvalidSignature &&
          Date.now() - invalidStableSince >= INVALID_RESPONSE_STABLE_MS
        ) {
          await recordDomDiagnostic("invalid_response_stable", { sawGenerationInProgress });
          throw Object.assign(new Error("Réponse ChatGPT sans JSON valide."), { raw });
        }
        if (raw !== lastInvalidSignature) {
          lastInvalidSignature = raw;
          invalidStableSince = Date.now();
        }
      }
    } else {
      lastInvalidSignature = "";
      invalidStableSince = Date.now();
    }
    if (port && Date.now() - lastBeat > 2000) {
      lastBeat = Date.now();
      console.info("[w3line-chatgpt]", {
        generating,
        sawGenerationInProgress,
        hasJson: Boolean(extracted),
        kind: extracted
          ? (isTitleResponse(extracted.parsed)
            ? "title"
            : (isListingResponse(extracted.parsed) ? "listing" : "category"))
          : currentJobKind || null,
      });
      await report(port, "waiting");
    }
      const remaining = timeoutMs - (Date.now() - start);
      await changes.wait(Math.min(1000, Math.max(1, remaining)));
    }
  } finally {
    changes.disconnect();
  }
  const extracted = extractBestJson(previousRaw, currentJobKind);
  if (extracted && extracted.raw !== previousRaw && !isGenerating()) return extracted.raw;
  const last = lastAssistantTurn();
  const raw = last ? turnCandidateTexts(last).join("\n") : "";
  await recordDomDiagnostic("response_timeout", { timeoutMs, sawGenerationInProgress });
  throw Object.assign(
    new Error(`Timeout récupération ChatGPT (${Math.ceil(timeoutMs / 1000)} s).`),
    { raw },
  );
}

async function submitJsonRepair() {
  if (!await waitUntilIdle(30000)) {
    throw Object.assign(
      new Error("ChatGPT génère encore la réponse ; aucune relance n'a été envoyée."),
      { code: "generation_in_progress" },
    );
  }
  const before = userTurns().length;
  // Never echo a malformed rendered response back to the model. ChatGPT may
  // have interpreted the JSON image array as Markdown links, so that visible
  // text is not an authoritative representation of the original JSON.
  await fillPrompt(jsonRepairPrompt(currentJobKind));
  await submitComposer();
  await waitUntilPromptAccepted(before);
}

async function awaitJsonWithRetries(port, previousRaw, timeoutMs, startAttempt = 0) {
  let baseline = previousRaw || "";
  let lastError = null;
  for (let attempt = startAttempt; attempt <= RETRIEVAL_RETRY_COUNT; attempt++) {
    if (attempt > 0) {
      await report(port, "retrying");
      try {
        await submitJsonRepair();
      } catch (error) {
        if (error?.code === "generation_in_progress") throw error;
        // On réessaie d'extraire la réponse déjà affichée.
      }
      await persistWaitState(baseline, {
        phase: "waiting_result",
        submittedAt: Date.now(),
        retryAttempt: attempt,
      });
      await report(port, "waiting");
    }
    try {
      const raw = await waitForCompletion(timeoutMs || 25000, baseline, port);
      await finishWithJson(port, raw);
      return;
    } catch (error) {
      lastError = error;
      await report(port, "invalid_response", {
        attemptNo: attempt + 1,
        raw: String(error?.raw || ""),
        error: error instanceof Error ? error.message : String(error),
        repairPrompt: jsonRepairPrompt(currentJobKind),
      });
      if (error && error.raw) baseline = error.raw;
    }
  }
  throw Object.assign(
    new Error("JSON ChatGPT invalide."),
    {
      code: "prompt_retry_exhausted",
      raw: (lastError && lastError.raw) || baseline,
    },
  );
}

function sendJobMessage(port, message) {
  try {
    if (port) port.postMessage(message);
  } catch {
    // Le port peut être coupé si ChatGPT recharge le frame du chat temporaire.
  }
  try {
    const sent = chrome.runtime.sendMessage({ type: "CHATGPT_JOB_EVENT", ...message });
    if (sent && typeof sent.catch === "function") sent.catch(() => {});
  } catch {
    // Service worker injoignable.
  }
}

function consumePortDisconnectError(port) {
  if (!port?.onDisconnect) return;
  port.onDisconnect.addListener(() => {
    // A ChatGPT reload may move the document into the back/forward cache and
    // close the extension channel. Reading lastError prevents Chrome from
    // reporting an unchecked runtime error; the service worker resumes the job.
    void chrome.runtime.lastError;
  });
}

async function report(port, status, extra = {}) {
  sendJobMessage(port, { type: "progress", status, ...extra });
}

async function persistWaitState(previousRaw, extra = {}) {
  const stored = await chrome.storage.local.get("chatgptPendingJob");
  const job = stored.chatgptPendingJob || {};
  await chrome.storage.local.set({
    chatgptPendingJob: {
      ...job,
      previousRaw: previousRaw || "",
      phase: extra.phase || job.phase || "waiting_result",
      ...(extra.submittedAt ? { submittedAt: extra.submittedAt } : {}),
      ...(extra.retryAttempt != null ? { retryAttempt: extra.retryAttempt } : {}),
    },
  });
}

async function finishWithJson(port, raw) {
  await report(port, "extracting");
  let parsed;
  try {
    parsed = getLastAssistantJSON(raw);
  } catch (error) {
    throw Object.assign(
      new Error(error instanceof Error ? error.message : String(error)),
      { raw: (error && error.raw) || raw },
    );
  }
  if (!parsed || Array.isArray(parsed) || typeof parsed !== "object") {
    throw Object.assign(new Error("La réponse ChatGPT n'est pas un objet JSON."), {
      raw,
    });
  }
  if (!jsonMatchesJobKind(parsed, currentJobKind)) {
    throw Object.assign(
      new Error(
        currentJobKind === "listing"
          ? "Réponse ChatGPT : JSON catégorie au lieu des champs."
          : currentJobKind === "title"
            ? "Réponse ChatGPT : JSON TITLE invalide."
            : "Réponse ChatGPT : JSON champs au lieu de la catégorie.",
      ),
      { raw },
    );
  }
  await recordDomDiagnostic("json_extracted", {
    responseKind: isTitleResponse(parsed)
      ? "title"
      : (isListingResponse(parsed) ? "listing" : "category"),
    rawLength: String(raw || "").length,
  });
  sendJobMessage(port, { type: "done", json: parsed, raw });
}

async function runChatgptJob(
  port,
  prompt,
  timeoutMs,
  imageUrl,
  { allowExistingPrompt = false } = {},
) {
  const webPrompt = chatgptWebPrompt(prompt, currentJobKind);
  await report(port, "effective_prompt", { prompt: webPrompt });
  await report(port, "waiting_composer");
  await waitForComposer();
  if (!await waitUntilIdle(30000)) {
    throw Object.assign(
      new Error("ChatGPT génère encore la réponse ; aucune nouvelle soumission n'a été envoyée."),
      { code: "generation_in_progress" },
    );
  }
  // Both optimization passes intentionally share the same {items, changes}
  // envelope. Capture the previous response with the *current* contract so
  // the aspects pass cannot immediately accept the category/title response
  // already displayed in the reused conversation.
  const previousRaw = extractBestJson("", currentJobKind)?.raw
    || lastAssistantExtraction()?.raw
    || "";
  await persistWaitState(previousRaw, { phase: "submitting" });
  if (!allowExistingPrompt || !promptAppearsInUserTurn(webPrompt)) {
    if (imageUrl) {
      await report(port, "attaching_image");
      try {
        await attachListingImage(imageUrl);
      } catch {
        // Le prompt contient déjà l'URL ; on envoie sans pièce jointe.
      }
    }
    await submitPromptReliably(port, webPrompt);
  }
  await persistWaitState(previousRaw, {
    phase: "waiting_result",
    submittedAt: Date.now(),
    retryAttempt: 0,
  });
  await report(port, "waiting");
  await awaitJsonWithRetries(port, previousRaw, timeoutMs || 25000, 0);
}

async function startChatgptJobFromPage() {
  if (globalThis.w3lineChatgptJobLock) return;
  globalThis.w3lineChatgptJobLock = true;
  const port = chrome.runtime.connect({ name: "chatgpt-job" });
  consumePortDisconnectError(port);
  try {
    const stored = await chrome.storage.local.get("chatgptPendingJob");
    const job = stored.chatgptPendingJob;
    if (!job || job.consumed || !job.prompt) {
      sendJobMessage(port, { type: "error", error: "Aucun prompt ChatGPT en attente." });
      return;
    }
    currentJobKind = [
      "listing", "title", "category", "optimization_category", "optimization_aspects",
    ].includes(job.kind) ? job.kind : "";
    currentDomDiagnostic = {
      ...(job.diagnosticContext || {}),
      diagnostic: Boolean(job.diagnostic && job.diagnosticContext?.runId),
      jobId: job.id,
      jobStartedAt: Date.now(),
    };
    await recordDomDiagnostic("job_started", { timeoutMs: job.timeoutMs || 240000 });
    await chrome.storage.local.set({
      chatgptPendingJob: { ...job, consumed: true, kind: currentJobKind || job.kind },
    });
    const imageUrl = currentJobKind === "listing" ? String(job.imageUrl || "").trim() : "";
    await runChatgptJob(port, job.prompt, job.timeoutMs || 240000, imageUrl);
  } catch (error) {
    await recordDomDiagnostic("job_failed", {
      error: error instanceof Error ? error.message : String(error),
      code: error && error.code,
    });
    sendJobMessage(port, {
      type: "error",
      error: error instanceof Error ? error.message : String(error),
      code: error && error.code,
      raw: error && error.raw,
    });
  } finally {
    await recordDomDiagnostic("job_finished");
    currentDomDiagnostic = null;
    globalThis.w3lineChatgptJobLock = false;
  }
}

async function resumeChatgptJobFromPage() {
  if (globalThis.w3lineChatgptJobLock) return;
  const stored = await chrome.storage.local.get(["chatgptPendingJob", "chatgptJob"]);
  const job = stored.chatgptPendingJob;
  const status = stored.chatgptJob?.status;
  if (!job?.consumed) return;
  currentJobKind = [
    "listing", "title", "category", "optimization_category", "optimization_aspects",
  ].includes(job.kind) ? job.kind : "";
  currentDomDiagnostic = {
    ...(job.diagnosticContext || {}),
    diagnostic: Boolean(job.diagnostic && job.diagnosticContext?.runId),
    jobId: job.id,
    jobStartedAt: Date.now(),
  };
  await recordDomDiagnostic("job_resumed_after_page_load", {
    phase: job.phase || "",
    retryAttempt: Number(job.retryAttempt) || 0,
  });
  // A manual/automatic reload can finish a previously stalled ChatGPT stream
  // while the extension still holds a stale `error`, `opening` or `submitting`
  // status. The rendered answer is authoritative here: recover it before the
  // status gate, including when it is equal to the pre-reload baseline.
  const visibleResponse = extractBestJson("", currentJobKind);
  if (visibleResponse) {
    globalThis.w3lineChatgptJobLock = true;
    const recoveryPort = chrome.runtime.connect({ name: "chatgpt-job" });
    consumePortDisconnectError(recoveryPort);
    try {
      await finishWithJson(recoveryPort, visibleResponse.raw);
      try {
        const recovered = getLastAssistantJSON(visibleResponse.raw);
        await chrome.runtime.sendMessage({
          type: "CHATGPT_RECOVERED_JSON",
          jobId: job.id,
          kind: currentJobKind,
          json: recovered,
          raw: visibleResponse.raw,
        });
      } catch {
        // The live port normally owns completion. This durable message only
        // takes over when an MV3 service-worker restart lost that waiter.
      }
    } finally {
      globalThis.w3lineChatgptJobLock = false;
    }
    return;
  }
  if (!["waiting", "extracting", "submitting", "retrying", "opening"].includes(status)) return;
  globalThis.w3lineChatgptJobLock = true;
  const port = chrome.runtime.connect({ name: "chatgpt-job" });
  consumePortDisconnectError(port);
  try {
    await waitForComposer();
    if (!job.phase || job.phase === "submitting" || job.phase === "waiting_composer") {
      const imageUrl = currentJobKind === "listing" ? String(job.imageUrl || "").trim() : "";
      await runChatgptJob(
        port,
        job.prompt,
        job.timeoutMs || 240000,
        imageUrl,
        { allowExistingPrompt: true },
      );
      return;
    }
    await report(port, "waiting");
    const timeoutMs = job.timeoutMs || 240000;
    const startAttempt = Number(job.retryAttempt) || 0;
    const elapsed = Date.now() - (job.submittedAt || Date.now());
    const remaining = timeoutMs - elapsed;
    let baseline = job.previousRaw || "";
    if (remaining >= 400) {
      try {
        const raw = await waitForCompletion(remaining, baseline, port);
        await finishWithJson(port, raw);
        return;
      } catch (error) {
        if (error && error.raw) baseline = error.raw;
      }
    }
    await awaitJsonWithRetries(port, baseline, timeoutMs, startAttempt + 1);
  } catch (error) {
    await recordDomDiagnostic("resumed_job_failed", {
      error: error instanceof Error ? error.message : String(error),
      code: error && error.code,
    });
    sendJobMessage(port, {
      type: "error",
      error: error instanceof Error ? error.message : String(error),
      code: error && error.code,
      raw: error && error.raw,
    });
  } finally {
    await recordDomDiagnostic("resumed_job_finished");
    currentDomDiagnostic = null;
    globalThis.w3lineChatgptJobLock = false;
  }
}

globalThis.w3lineStartChatgptJob = startChatgptJobFromPage;
globalThis.w3lineResumeChatgptJob = resumeChatgptJobFromPage;
})();
