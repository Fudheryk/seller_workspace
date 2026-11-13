(() => {
  const INJECTED_ATTR = "data-queue-injected";
  const sites = [];
  const queuedUrls = new Set();
  const shopKeys = new Set();
  const elsewhereByKey = new Map();
  const guardByKey = new Map();
  let observer = null;
  let scanTimer = 0;
  let guardTimer = 0;
  let guardSignature = "";
  let selectedMarketplaceId = "";
  let visibilityListenerInstalled = false;
  const MARKETPLACE_FLAGS = {
    EBAY_DE: "eBay DE",
    EBAY_FR: "eBay FR",
    EBAY_GB: "eBay UK",
    EBAY_US: "eBay US",
  };

  function hostnameWithoutWww(hostname = location.hostname) {
    return String(hostname || "").replace(/^www\./, "");
  }

  function activeSite() {
    return sites.find((site) => site.match(hostnameWithoutWww())) || null;
  }

  function normalizeProductUrl(value) {
    try {
      const parsed = new URL(String(value || ""), location.href);
      if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return "";
      parsed.protocol = "https:";
      parsed.hostname = parsed.hostname.replace(/^www\./, "").toLowerCase();
      parsed.search = "";
      parsed.hash = "";
      parsed.pathname = parsed.pathname.replace(/\/+$/, "") || "/";
      return parsed.toString();
    } catch {
      return "";
    }
  }

  function identityKeys(value) {
    const normalized = normalizeProductUrl(value);
    if (!normalized) return [];
    const keys = [normalized];
    try {
      const parsed = new URL(normalized);
      const vevor = parsed.pathname.match(/p_(\d{6,})/i);
      if (vevor) {
        keys.push(`vevor:${vevor[1]}`);
        const stripped = vevor[1].replace(/^0+/, "");
        if (stripped && stripped !== vevor[1]) keys.push(`vevor:${stripped}`);
      }
      const amazon = parsed.pathname.match(/\/(?:dp|gp\/product|gp\/aw\/d)\/([a-z0-9]{10})/i);
      if (amazon) keys.push(`amazon:${amazon[1].toUpperCase()}`);
    } catch {
      /* keep the normalized URL only */
    }
    return keys;
  }

  function isQueued(value) {
    return identityKeys(value).some((key) => queuedUrls.has(key));
  }

  function isInShop(value) {
    return identityKeys(value).some((key) => shopKeys.has(key));
  }

  function rememberQueued(value) {
    for (const key of identityKeys(value)) queuedUrls.add(key);
  }

  function applyShopKeys(keys) {
    shopKeys.clear();
    if (!Array.isArray(keys)) return;
    for (const key of keys) {
      const value = String(key || "").trim();
      if (value) shopKeys.add(value);
    }
  }

  function applyElsewhere(map) {
    elsewhereByKey.clear();
    if (!map || typeof map !== "object" || Array.isArray(map)) return;
    for (const [key, list] of Object.entries(map)) {
      const identity = String(key || "").trim();
      if (!identity || !Array.isArray(list)) continue;
      const marketplaces = [...new Set(list.map((value) => String(value || "").trim()).filter(Boolean))];
      if (marketplaces.length) elsewhereByKey.set(identity, marketplaces);
    }
  }

  function elsewhereLabels(url) {
    if (isInShop(url)) return [];
    const found = new Set();
    for (const key of identityKeys(url)) {
      for (const marketplace of elsewhereByKey.get(key) || []) {
        found.add(marketplace);
      }
    }
    return [...found]
      .sort()
      .map((marketplace) => MARKETPLACE_FLAGS[marketplace] || marketplace.replace(/^EBAY_/, "eBay "));
  }

  function guardFor(url) {
    for (const key of identityKeys(url)) {
      if (guardByKey.has(key)) return guardByKey.get(key);
    }
    return null;
  }

  function applyGuardItems(items) {
    guardByKey.clear();
    for (const item of Array.isArray(items) ? items : []) {
      for (const key of identityKeys(item?.url)) guardByKey.set(key, item);
      const sourceKey = String(item?.sourceKey || "").trim();
      if (sourceKey) guardByKey.set(sourceKey, item);
    }
  }

  function rememberGuardItem(item) {
    if (!item) return;
    for (const key of identityKeys(item.url)) guardByKey.set(key, item);
    const sourceKey = String(item.sourceKey || "").trim();
    if (sourceKey) guardByKey.set(sourceKey, item);
  }

  function extensionContextAlive() {
    try {
      return Boolean(chrome?.runtime?.id);
    } catch {
      return false;
    }
  }

  async function runtimeAsk(type, payload = {}) {
    if (!extensionContextAlive()) return null;
    try {
      return await chrome.runtime.sendMessage({ type, ...payload });
    } catch {
      return null;
    }
  }

  async function syncOverlayState({ refreshShop = false } = {}) {
    const state = await runtimeAsk("OVERLAY_SYNC", { refreshShop });
    if (!state?.ok) return false;
    queuedUrls.clear();
    for (const url of state.queuedUrls || []) rememberQueued(url);
    applyShopKeys(state.shopKnownSourceKeys);
    applyElsewhere(state.shopKnownSourceElsewhere);
    const marketplace = String(state.marketplaceId || "");
    if (marketplace !== selectedMarketplaceId) {
      selectedMarketplaceId = marketplace;
      guardSignature = "";
      guardByKey.clear();
    }
    return true;
  }

  async function refreshGuardStates(urls) {
    const normalized = [...new Set(urls.map(normalizeProductUrl).filter(Boolean))].sort();
    const signature = `${selectedMarketplaceId}|${normalized.join("\n")}`;
    if (!normalized.length || signature === guardSignature) return;
    const result = await runtimeAsk("OVERLAY_PREFLIGHT", { urls: normalized });
    if (!result?.ok || !Array.isArray(result.items)) return;
    guardSignature = signature;
    selectedMarketplaceId = String(result.marketplaceId || selectedMarketplaceId);
    applyGuardItems(result.items);
    refreshButtonStates();
  }

  function scheduleGuardRefresh(urls) {
    window.clearTimeout(guardTimer);
    guardTimer = window.setTimeout(() => {
      refreshGuardStates(urls).catch(() => {});
    }, 180);
  }

  async function addToQueue(product) {
    const url = normalizeProductUrl(product.url);
    if (!url) return { added: false, reason: "invalid" };
    if (isInShop(url)) return { added: false, reason: "shop" };
    if (isQueued(url)) return { added: false, reason: "duplicate" };
    const result = await runtimeAsk("OVERLAY_ADD_TO_QUEUE", {
      url,
      title: product.title || "",
      price: product.price || "",
      image: product.image || "",
      source: product.source || "overlay",
    });
    if (!result) return { added: false, reason: "storage" };
    rememberGuardItem(result.guard);
    if (Array.isArray(result.keys)) {
      for (const key of result.keys) queuedUrls.add(key);
    }
    if (result.added) rememberQueued(url);
    return result;
  }

  function ensureRelative(element) {
    const style = window.getComputedStyle(element);
    if (style.position === "static") element.style.position = "relative";
  }

  function buttonStateFor(url) {
    if (guardFor(url)?.decision === "BLOCK_POLICY") return "blocked";
    if (isInShop(url)) return "shop";
    if (isQueued(url)) return "queued";
    return "idle";
  }

  function renderButton(button, state) {
    button.dataset.state = state;
    const icon = state === "idle" ? "+" : state === "blocked" ? "!" : "✓";
    const label = state === "blocked"
      ? "Bloqué"
      : state === "shop" ? "Dans le shop" : state === "idle" ? "File" : "Dans la file";
    button.replaceChildren();
    const mark = document.createElement("span");
    mark.className = "w3line-queue-icon";
    mark.setAttribute("aria-hidden", "true");
    mark.textContent = icon;
    const text = document.createElement("span");
    text.textContent = label;
    button.append(mark, text);
    button.title = state === "blocked"
      ? "Produit bloqué sur tous les shops internes à la suite d’une infraction eBay"
      : state === "shop"
      ? "Déjà présent dans le shop interne"
      : state === "idle"
        ? "Ajouter à la file de capture"
        : "Déjà dans la file de capture";
  }

  function renderGuardStatus(host, url) {
    if (!host) return;
    let badge = host.querySelector(".w3line-queue-history");
    const guard = guardFor(url);
    const status = guard?.destinationStatus;
    if (!status) {
      if (badge) badge.remove();
      return;
    }
    if (!badge) {
      badge = document.createElement("span");
      badge.className = "w3line-queue-history";
      host.append(badge);
    }
    const marketplace = status.scope === "all_internal_shops"
      ? "Tous les shops"
      : MARKETPLACE_FLAGS[status.marketplaceId || selectedMarketplaceId]
        || String(status.marketplaceId || selectedMarketplaceId).replace(/^EBAY_/, "eBay ");
    badge.dataset.kind = String(status.kind || "other_removal");
    badge.textContent = `${marketplace} · ${status.label}`;
    const reason = status.reasonText || status.reasonCode || "Motif non renseigné";
    const listing = status.ebayId ? ` · annonce ${status.ebayId}` : "";
    badge.title = `${reason}${listing}`;
  }

  function renderElsewhere(host, url) {
    let flag = host.querySelector(".w3line-queue-elsewhere");
    const labels = elsewhereLabels(url);
    if (!labels.length) {
      if (flag) flag.remove();
      return;
    }
    if (!flag) {
      flag = document.createElement("span");
      flag.className = "w3line-queue-elsewhere";
      host.append(flag);
    }
    flag.textContent = labels.join(" · ");
    flag.title = `Déjà présent sur ${labels.join(", ")} — ajout possible ici`;
  }

  function createButton(product) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "w3line-queue-btn";
    button.dataset.url = product.url;
    renderButton(button, buttonStateFor(product.url));
    button.addEventListener("click", async (event) => {
      event.preventDefault();
      event.stopPropagation();
      if (button.dataset.state === "busy") return;
      if (button.dataset.state === "blocked" || guardFor(product.url)?.decision === "BLOCK_POLICY") {
        renderButton(button, "blocked");
        return;
      }
      if (isInShop(product.url) || button.dataset.state === "shop") {
        renderButton(button, "shop");
        return;
      }
      if (isQueued(product.url) || button.dataset.state === "queued" || button.dataset.state === "added") {
        renderButton(button, "queued");
        return;
      }
      button.dataset.state = "busy";
      const result = await addToQueue(product).catch(() => ({ added: false, reason: "storage" }));
      if (result.reason === "policy") {
        renderButton(button, "blocked");
        renderGuardStatus(button.closest(".w3line-queue-host"), product.url);
        return;
      }
      if (result.reason === "shop") {
        renderButton(button, "shop");
        return;
      }
      if (!result.added) {
        if (result.reason === "storage") {
          renderButton(button, "idle");
          button.title = "Rechargez cette page après une mise à jour de l'extension.";
          return;
        }
        renderButton(button, "queued");
        return;
      }
      renderButton(button, "added");
      window.setTimeout(() => {
        renderButton(button, buttonStateFor(product.url));
      }, 1600);
    });
    return button;
  }

  function injectInto(element, product, variant) {
    if (!element || element.getAttribute(INJECTED_ATTR) === "true") return;
    const url = normalizeProductUrl(product?.url);
    if (!url) return;
    element.setAttribute(INJECTED_ATTR, "true");
    ensureRelative(element);
    const host = document.createElement("div");
    host.className = `w3line-queue-host w3line-queue-host--${variant}`;
    host.append(createButton({ ...product, url }));
    renderElsewhere(host, url);
    element.append(host);
  }

  function refreshButtonStates() {
    for (const host of document.querySelectorAll(".w3line-queue-host")) {
      const button = host.querySelector(".w3line-queue-btn");
      const url = button?.dataset.url;
      if (!url) continue;
      if (button.dataset.state !== "busy") {
        const next = buttonStateFor(url);
        if (
          !(button.dataset.state === "added" && next !== "shop" && next !== "blocked")
          && button.dataset.state !== next
        ) {
          renderButton(button, next);
        }
      }
      renderElsewhere(host, url);
      renderGuardStatus(host, url);
    }
  }

  function scan() {
    const site = activeSite();
    if (!site) return;
    const urls = [];
    for (const card of site.listCards()) {
      const product = site.extractCard(card);
      if (product?.url) urls.push(product.url);
      injectInto(card, product, "card");
    }
    const productRoot = site.productRoot();
    if (productRoot) {
      const product = site.extractProduct(productRoot);
      if (product?.url) urls.push(product.url);
      injectInto(productRoot, product, "product");
    }
    refreshButtonStates();
    scheduleGuardRefresh(urls);
  }

  function scheduleScan() {
    window.clearTimeout(scanTimer);
    scanTimer = window.setTimeout(scan, 120);
  }

  function deferOverlayUntilVisible() {
    if (document.visibilityState === "visible") return false;
    if (!visibilityListenerInstalled) {
      visibilityListenerInstalled = true;
      const resume = () => {
        if (document.visibilityState !== "visible") return;
        document.removeEventListener("visibilitychange", resume);
        visibilityListenerInstalled = false;
        start().catch(() => {});
      };
      document.addEventListener("visibilitychange", resume);
    }
    return true;
  }

  async function start() {
    if (!activeSite()) return;
    // Supplier Monitor opens provider pages in inactive tabs. The capture
    // overlay is useful only when an operator actually displays the page.
    if (deferOverlayUntilVisible()) return;
    try {
      await syncOverlayState({ refreshShop: true });
    } catch {
      /* page leftover after an extension reload */
    }
    scan();
    if (observer || !extensionContextAlive()) return;
    observer = new MutationObserver(scheduleScan);
    observer.observe(document.documentElement, { childList: true, subtree: true });
    try {
      chrome.runtime.onMessage.addListener((message) => {
        if (message?.type !== "OVERLAY_STATE_CHANGED") return;
        syncOverlayState().then(() => {
          guardSignature = "";
          refreshButtonStates();
          scan();
        }).catch(() => {});
      });
    } catch {
      /* extension reload invalidated this page */
    }
  }

  window.W3LineQueueOverlay = {
    register(site) {
      sites.push(site);
    },
    start,
    normalizeProductUrl,
    addToQueue,
  };
})();
