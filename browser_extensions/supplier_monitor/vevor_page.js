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
      return { ...base, resultState: "UNCONFIRMED", message: result.reason || "VEVOR_EXTRACTION_UNCONFIRMED" };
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

  async function settledExtraction() {
    let result = window.W3LineVevorParser.extract(document, location.href);
    if (result.ok) return result;
    await new Promise((resolve) => setTimeout(resolve, 1200));
    result = window.W3LineVevorParser.extract(document, location.href);
    if (result.ok) return result;
    await new Promise((resolve) => setTimeout(resolve, 1800));
    result = window.W3LineVevorParser.extract(document, location.href);
    if (result.ok) return result;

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

  async function run() {
    const response = await chrome.runtime.sendMessage({ type: "SUPPLIER_PAGE_READY", url: location.href });
    if (!response?.ok || response.job?.provider !== "vevor") return;
    const result = await settledExtraction();
    if (result.site && result.site.country !== response.job.targetCountry) {
      result.ok = false;
      result.reason = "STOREFRONT_COUNTRY_MISMATCH";
    }
    await chrome.runtime.sendMessage({
      type: "SUPPLIER_OBSERVATION",
      jobId: response.job.id,
      observation: observation(result),
    });
  }

  run().catch((error) => {
    chrome.runtime.sendMessage({
      type: "SUPPLIER_PAGE_ERROR",
      message: String(error?.message || error),
      url: location.href,
    }).catch(() => undefined);
  });
})();
