(() => {
  const HOST_ID = "w3line-listing-regen-host";
  const MARKETPLACE_LABELS = {
    EBAY_DE: "DE",
    EBAY_FR: "FR",
    EBAY_GB: "UK",
    EBAY_US: "US",
  };
  let scanTimer = 0;
  let lastHref = "";
  let currentPeek = null;
  let observer = null;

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

  function removeHost() {
    document.getElementById(HOST_ID)?.remove();
    currentPeek = null;
  }

  function renderButton(button, state, title) {
    button.dataset.state = state;
    const labels = {
      idle: "Régénérer",
      busy: "Vérification…",
      running: "Régénération…",
      error: "Réessayer",
    };
    button.textContent = labels[state] || "Régénérer";
    button.title = title || "Régénérer cette annonce depuis la source fournisseur";
  }

  function ensureHost(peek) {
    let host = document.getElementById(HOST_ID);
    if (!host) {
      host = document.createElement("div");
      host.id = HOST_ID;
      host.className = "w3line-regen-host";
      const button = document.createElement("button");
      button.type = "button";
      button.className = "w3line-regen-btn";
      button.addEventListener("click", async (event) => {
        event.preventDefault();
        event.stopPropagation();
        if (button.dataset.state === "busy" || button.dataset.state === "running") return;
        const listingUrl = currentPeek?.listingUrl || parseEbayListingUrl(location.href)?.url;
        if (!listingUrl) return;
        button.dataset.state = "running";
        renderButton(button, "running");
        const result = await runtimeAsk("OVERLAY_START_LISTING_REGENERATION", { listingUrl });
        if (!result?.ok) {
          renderButton(
            button,
            "error",
            result?.error || "Impossible de lancer la régénération. Ouvrez le side panel.",
          );
          return;
        }
        window.setTimeout(() => {
          if (button.dataset.state === "running") renderButton(button, "idle", currentPeek?.sourceTitle);
        }, 2400);
      });
      const meta = document.createElement("span");
      meta.className = "w3line-regen-meta";
      host.append(button, meta);
      (document.body || document.documentElement).append(host);
    }
    const button = host.querySelector(".w3line-regen-btn");
    const meta = host.querySelector(".w3line-regen-meta");
    const market = MARKETPLACE_LABELS[peek.marketplaceId] || peek.marketplaceId || "";
    renderButton(button, "idle", peek.sourceTitle || peek.listingTitle || "");
    meta.textContent = [market, peek.ebayId].filter(Boolean).join(" · ");
    return host;
  }

  async function refresh() {
    const parsed = parseEbayListingUrl(location.href);
    lastHref = location.href;
    if (!parsed) {
      removeHost();
      return;
    }
    const peek = await runtimeAsk("OVERLAY_PEEK_LISTING", { listingUrl: parsed.url });
    if (!peek?.ok || peek.owned !== true) {
      removeHost();
      return;
    }
    currentPeek = peek;
    ensureHost(peek);
  }

  function scheduleScan() {
    window.clearTimeout(scanTimer);
    scanTimer = window.setTimeout(() => {
      if (location.href !== lastHref) {
        refresh().catch(() => {});
        return;
      }
    }, 160);
  }

  async function start() {
    if (!parseEbayListingUrl(location.href)) return;
    await refresh();
    if (observer || !extensionContextAlive()) return;
    observer = new MutationObserver(scheduleScan);
    observer.observe(document.documentElement, { childList: true, subtree: true });
    window.addEventListener("popstate", () => refresh().catch(() => {}));
    try {
      chrome.runtime.onMessage.addListener((message) => {
        if (message?.type !== "OVERLAY_STATE_CHANGED") return;
        refresh().catch(() => {});
      });
    } catch {
      /* extension reload */
    }
  }

  start().catch(() => {});
})();
