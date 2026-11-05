(function vevorMonitorPage() {
  "use strict";

  function observation(result) {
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
      evidence: result.evidence || { pageUrl: location.href },
      message: null,
    };
    if (!result.ok) {
      const challenge = result.reason === "CAPTCHA_REQUIRED";
      return {
        ...base,
        resultState: challenge ? "CAPTCHA_REQUIRED" : "UNCONFIRMED",
        message: challenge ? "VEVOR AWS WAF CAPTCHA requires operator action" : (result.reason || "VEVOR_EXTRACTION_UNCONFIRMED"),
      };
    }
    if (!result.available) {
      return {
        ...base,
        resultState: "CONFIRMED_UNAVAILABLE",
        quantity: 0,
        deliveryCountry: result.site.country,
      };
    }
    return {
      ...base,
      resultState: "CONFIRMED_AVAILABLE",
      itemPrice: result.price,
      shippingPrice: 0,
      price: result.price,
      currency: result.site.currency,
      quantity: 1,
      deliveryCountry: result.site.country,
    };
  }

  const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  async function waitForUsableShipButton(timeoutMs = 10000) {
    const started = Date.now();
    while (Date.now() - started < timeoutMs) {
      const button = document.querySelector(".js-btnHeadShipTo");
      const visible = button && button.getClientRects().length > 0;
      const enabled = visible && !button.disabled && button.getAttribute("aria-disabled") !== "true";
      if (enabled) return button;
      await pause(100);
    }
    throw new Error("Bouton de destination indisponible");
  }

  async function waitForDisplayedCountry(timeoutMs = 8000) {
    const started = Date.now();
    let selected = selectedDeliveryCountry();
    while (!selected && Date.now() - started < timeoutMs) {
      await pause(100);
      selected = selectedDeliveryCountry();
    }
    return selected;
  }

  async function waitForDestinationContent(timeoutMs = 15000) {
    const started = Date.now();
    while (Date.now() - started < timeoutMs) {
      const statusText = (document.querySelector(".detailStatus")?.textContent || "").trim();
      const priceText = (document.querySelector("#js-DM_goodPrice, .DM_goodPrice")?.textContent || "").trim();
      if (statusText && priceText) return;
      await pause(100);
    }
  }

  function selectedDeliveryCountry() {
    const text = (document.querySelector(".js-btnHeadShipTo .headerQuick_v1")?.textContent || "").trim().toLowerCase();
    if (/schweiz|suisse|switzerland/.test(text)) return "CH";
    if (/deutschland|allemagne|germany/.test(text)) return "DE";
    if (/frankreich|france/.test(text)) return "FR";
    return null;
  }

  async function settledExtraction(options = {}) {
    let result = window.W3LineVevorParser.extract(document, location.href);
    if (result.ok) return result;
    await new Promise((resolve) => setTimeout(resolve, 1200));
    result = window.W3LineVevorParser.extract(document, location.href);
    if (result.ok) return result;
    await new Promise((resolve) => setTimeout(resolve, 1800));
    result = window.W3LineVevorParser.extract(document, location.href);
    if (result.ok || options.liveOnly) return result;

    // VEVOR hydration can remove the initial product state before document_idle.
    // A same-origin browser fetch retains the user's storefront/session and lets
    // us parse the complete server-rendered source once, without server scraping.
    try {
      const response = await fetch(location.href, {
        credentials: "include",
        cache: "no-store",
        redirect: "follow",
      });
      if (response.ok) {
        const html = await response.text();
        const fetchedDocument = new DOMParser().parseFromString(html, "text/html");
        const fetched = window.W3LineVevorParser.extract(fetchedDocument, response.url || location.href);
        fetched.evidence = {
          ...(fetched.evidence || {}),
          captureSource: "browser_same_origin_fetch",
          responseStatus: response.status,
          responseBytes: html.length,
        };
        return fetched;
      }
      result.reason = `VEVOR_FETCH_HTTP_${response.status}`;
    } catch (error) {
      result.reason = `VEVOR_FETCH_FAILED: ${String(error?.message || error)}`;
    }
    result.evidence = {
      ...(result.evidence || {}),
      captureSource: "live_dom",
      documentReadyState: document.readyState,
      documentBytes: document.documentElement?.innerHTML?.length || 0,
    };
    return result;
  }

  function visibleOnlyOut(result) {
    const text = String(result?.evidence?.availabilityText || "").toLowerCase();
    const seesOut = /nicht auf lager|out of stock|sold out|unavailable|ausverkauft|rupture de stock|épuisé|epuise|indisponible/.test(text);
    const remainder = text.replace(/nicht auf lager|out of stock|sold out|ausverkauft|rupture de stock|épuisé|epuise|indisponible|unavailable/g, " ");
    const seesIn = /\bin stock\b|\bauf lager\b|en stock|available now|verfügbar|(?<!in)disponible/.test(remainder);
    return seesOut && !seesIn;
  }

  async function run() {
    let ticket = null;
    const started = Date.now();
    let response = await chrome.runtime.sendMessage({ type: "SUPPLIER_PAGE_READY", url: location.href, ticket });
    while (response?.retryWhenReady && Date.now() - started < 20000) {
      ticket = response.ticket || ticket;
      await pause(200);
      response = await chrome.runtime.sendMessage({ type: "SUPPLIER_PAGE_READY", url: location.href, ticket });
    }
    if (!response?.ok || response.job?.provider !== "vevor") return;
    if (response.settleBeforePayload) {
      await waitForUsableShipButton();
      try {
        await chrome.runtime.sendMessage({ type: "SUPPLIER_PAYLOAD_READY", url: location.href });
      } catch (error) {
        const text = String(error?.message || error);
        if (!/message port closed|extension context invalidated|receiving end does not exist/i.test(text)) throw error;
      }
      return;
    }
    if (response.waitForReload) return;
    let restoreAfter = false;
    try {
      let result;
      if (response.preferVisibleStock) {
        restoreAfter = true;
        const requested = response.job?.shipToCountry || null;
        const selected = await waitForDisplayedCountry();
        if (selected !== requested) {
          result = {
            ok: false,
            reason: "DELIVERY_DESTINATION_UNCONFIRMED",
            title: document.title,
            evidence: {
              pageUrl: location.href,
              selectedDeliveryCountry: selected,
              requestedDeliveryCountry: requested,
            },
          };
        } else {
          await waitForDestinationContent();
          result = await settledExtraction({ liveOnly: true });
          if (result.ok && result.available !== false && visibleOnlyOut(result)) {
            result.available = false;
            result.evidence = { ...(result.evidence || {}), availabilitySource: "product_dom" };
          }
          result.evidence = {
            ...(result.evidence || {}),
            selectedDeliveryCountry: selected,
            requestedDeliveryCountry: requested,
          };
        }
      } else {
        result = await settledExtraction();
      }
      if (result.site && result.site.country !== response.job.targetCountry) {
        result.ok = false;
        result.reason = "STOREFRONT_COUNTRY_MISMATCH";
      }
      await chrome.runtime.sendMessage({
        type: "SUPPLIER_OBSERVATION",
        jobId: response.job.id,
        observation: observation(result),
      });
    } finally {
      if (restoreAfter) {
        try {
          await chrome.runtime.sendMessage({ type: "SUPPLIER_RESTORE_STOREFRONT", url: location.href });
        } catch (error) {
          const text = String(error?.message || error);
          console.error("[VEVOR] Restauration non confirmée", text);
        }
      }
    }
  }

  run().catch((error) => {
    const text = String(error?.message || error);
    if (/message port closed|extension context invalidated|receiving end does not exist/i.test(text)) return;
    chrome.runtime.sendMessage({
      type: "SUPPLIER_PAGE_ERROR",
      message: text,
      url: location.href,
    }).catch(() => undefined);
  });
})();
