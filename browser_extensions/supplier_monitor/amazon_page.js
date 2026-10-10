(function amazonUkMonitorPage() {
  "use strict";

  const UK_POSTCODE = /\b(?:GIR\s?0AA|(?:[A-Z]{1,2}\d[A-Z\d]?|[A-Z]{2}\d{1,2})\s?\d[A-Z]{2})\b/i;
  const CAPTCHA_MARKERS = [
    "api-services-support@amazon.com",
    "enter the characters you see below",
    "sorry, we just need to make sure you're not a robot",
  ];

  function compactText(node) {
    return String(node?.textContent || "").replace(/\s+/g, " ").trim();
  }

  function firstText(selectors) {
    for (const selector of selectors) {
      const node = document.querySelector(selector);
      const text = compactText(node);
      if (text) return text;
    }
    return "";
  }

  function isAmazonUkUrl(value) {
    try {
      const host = new URL(value).hostname.toLowerCase();
      return host === "amazon.co.uk" || host.endsWith(".amazon.co.uk");
    } catch {
      return false;
    }
  }

  function isUkDestination(text) {
    const normalized = String(text || "").replace(/\u200c/g, " ").trim();
    return /\bunited kingdom\b|\bUK\b/i.test(normalized) || UK_POSTCODE.test(normalized);
  }

  function parseGbp(text) {
    const normalized = String(text || "").replace(/,/g, "");
    const match = normalized.match(/£\s*(\d+(?:\.\d{1,2})?)/);
    if (!match) return null;
    const value = Number(match[1]);
    return Number.isFinite(value) && value > 0 ? value : null;
  }

  function selectedAsin() {
    const input = document.querySelector("input#ASIN");
    const inputValue = String(input?.value || "").trim().toUpperCase();
    if (/^[A-Z0-9]{10}$/.test(inputValue)) return inputValue;
    const pathMatch = location.pathname.match(/\/dp\/([A-Z0-9]{10})(?:\/|$)/i);
    return pathMatch ? pathMatch[1].toUpperCase() : null;
  }

  function canonicalUrl() {
    const href = document.querySelector("link[rel='canonical']")?.href || location.href;
    if (!isAmazonUkUrl(href)) return null;
    try {
      const parsed = new URL(href);
      return `${parsed.origin}${parsed.pathname}`;
    } catch {
      return null;
    }
  }

  function captchaDetected() {
    const title = String(document.title || "").toLowerCase();
    const body = compactText(document.body).toLowerCase().slice(0, 20000);
    return title.includes("robot check") || CAPTCHA_MARKERS.some((marker) => body.includes(marker));
  }

  function memberOnlyDetected() {
    const text = [
      firstText(["#primeSavingsUpsellCaption_feature_div"]),
      firstText(["#primeSavingsUpsellBox"]),
      firstText(["#primeExclusivePricingMessage"]),
    ].join(" ").toLowerCase();
    return /prime member price|exclusively for prime members|join prime to buy/.test(text);
  }

  function itemPrice() {
    const candidates = document.querySelectorAll(
      "#corePrice_feature_div .a-offscreen, #apex_desktop .priceToPay .a-offscreen, " +
      "#desktop_buybox .a-price .a-offscreen, #buybox .a-price .a-offscreen"
    );
    for (const candidate of candidates) {
      const value = parseGbp(compactText(candidate));
      if (value !== null) return { value, text: compactText(candidate) };
    }
    return { value: null, text: "" };
  }

  function shippingPrice() {
    const text = firstText([
      "#deliveryBlockMessage",
      "#mir-layout-DELIVERY_BLOCK-slot-PRIMARY_DELIVERY_MESSAGE_LARGE",
      "#mir-layout-DELIVERY_BLOCK-slot-PRIMARY_DELIVERY_MESSAGE_LARGE_UPSELL",
    ]);
    if (!text) return { value: null, text: "" };
    if (/\bfree\s+delivery\b/i.test(text)) return { value: 0, text };
    const value = parseGbp(text);
    return { value, text };
  }

  function evidenceBase() {
    return {
      canonicalUrl: canonicalUrl(),
      selectedAsin: selectedAsin(),
      deliveryDestination: firstText([
        "#contextualIngressPtLabel_deliveryShortLine",
        "#glow-ingress-line2",
      ]),
      availabilityText: firstText([
        "#availability",
        "#availabilityInsideBuyBox_feature_div",
        "#outOfStock",
      ]),
      addToCart: Boolean(document.querySelector("#add-to-cart-button")),
      buyNow: Boolean(document.querySelector("#buy-now-button")),
    };
  }

  function observation(message) {
    const now = Math.floor(Date.now() / 1000);
    const evidence = evidenceBase();
    const base = {
      contractVersion: "1.0",
      idempotencyKey: crypto.randomUUID(),
      price: null,
      itemPrice: null,
      shippingPrice: null,
      currency: null,
      quantity: null,
      deliveryCountry: null,
      title: firstText(["#productTitle"]) || null,
      observedAt: now,
      evidence,
      message,
    };

    if (captchaDetected()) {
      return { ...base, resultState: "CAPTCHA_REQUIRED", message: "Amazon robot check requires operator action" };
    }
    if (!isAmazonUkUrl(location.href) || !evidence.canonicalUrl) {
      return { ...base, resultState: "UNCONFIRMED", message: "UNSUPPORTED_OR_REDIRECTED_SOURCE_URL" };
    }
    if (!isUkDestination(evidence.deliveryDestination)) {
      return { ...base, resultState: "UNCONFIRMED", message: "DELIVERY_CONTEXT_MISMATCH" };
    }
    if (memberOnlyDetected()) {
      return { ...base, resultState: "UNCONFIRMED", message: "MEMBER_ONLY_PRICE" };
    }

    const availability = evidence.availabilityText.toLowerCase();
    const explicitlyUnavailable = /currently unavailable|temporarily out of stock|unavailable/.test(availability);
    if (explicitlyUnavailable && !evidence.addToCart && !evidence.buyNow) {
      return {
        ...base,
        resultState: "CONFIRMED_UNAVAILABLE",
        quantity: 0,
        deliveryCountry: "GB",
        message: null,
      };
    }

    const available = /\bin stock\b|\bavailable now\b/.test(availability);
    if (!available || (!evidence.addToCart && !evidence.buyNow)) {
      return { ...base, resultState: "UNCONFIRMED", message: "AVAILABILITY_NOT_CONFIRMED" };
    }
    const item = itemPrice();
    const shipping = shippingPrice();
    evidence.priceText = item.text;
    evidence.shippingText = shipping.text;
    if (item.value === null) {
      return { ...base, evidence, resultState: "UNCONFIRMED", message: "ITEM_PRICE_MISSING" };
    }
    if (shipping.value === null) {
      return { ...base, evidence, resultState: "UNCONFIRMED", message: "SHIPPING_PRICE_MISSING" };
    }
    return {
      ...base,
      evidence,
      resultState: "CONFIRMED_AVAILABLE",
      itemPrice: item.value,
      shippingPrice: shipping.value,
      price: Math.round((item.value + shipping.value) * 100) / 100,
      currency: "GBP",
      quantity: 1,
      deliveryCountry: "GB",
      message: null,
    };
  }

  async function run() {
    const response = await chrome.runtime.sendMessage({ type: "SUPPLIER_PAGE_READY", url: location.href });
    if (!response?.ok || response.job?.provider !== "amazon") return;
    // The operator owns the Amazon country through this browser profile's
    // cookies. Never mutate the delivery destination from extension code.
    await new Promise((resolve) => setTimeout(resolve, 900));
    await chrome.runtime.sendMessage({
      type: "SUPPLIER_OBSERVATION",
      jobId: response.job.id,
      observation: observation(),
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
