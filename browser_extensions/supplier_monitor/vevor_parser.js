(function exposeVevorParser(global) {
  "use strict";

  const STOREFRONTS = Object.freeze({
    "vevor.de": { country: "DE", currency: "EUR" },
    "vevor.fr": { country: "FR", currency: "EUR" },
    "vevor.com": { country: "US", currency: "USD" },
    "vevor.co.uk": { country: "GB", currency: "GBP" },
  });
  const STATUS_RE = /schema\.org(?:\/|\\\/|\\u002[fF])(InStock|OutOfStock|SoldOut|Discontinued)/ig;
  const STOCK_RE = /(?:\\?"|')?(?:stock|stockNum|stockQuantity|availableStock|inventory)(?:\\?"|')?\s*:\s*(?:\\?"|')?(\d+)/i;
  const PRICE_RE = /(?:\\?"|')?(?:shopPrice|salePrice|price)(?:\\?"|')?\s*:\s*(?:\\?"|')?([0-9]+(?:[.,][0-9]+)?)/i;

  function compact(value) {
    return String(value || "").replace(/\s+/g, " ").trim();
  }

  function storefront(value) {
    try {
      const host = new URL(value).hostname.toLowerCase().replace(/^www\./, "");
      return STOREFRONTS[host] ? { host, ...STOREFRONTS[host] } : null;
    } catch {
      return null;
    }
  }

  function parseMoney(value) {
    let normalized = compact(value).replace(/[^0-9,.-]/g, "");
    if (!normalized) return null;
    const comma = normalized.lastIndexOf(",");
    const dot = normalized.lastIndexOf(".");
    if (comma >= 0 && dot >= 0) {
      normalized = comma > dot
        ? normalized.replace(/\./g, "").replace(",", ".")
        : normalized.replace(/,/g, "");
    } else if (comma >= 0) {
      const decimals = normalized.length - comma - 1;
      normalized = decimals === 1 || decimals === 2
        ? normalized.replace(",", ".")
        : normalized.replace(/,/g, "");
    }
    const amount = Number(normalized);
    return Number.isFinite(amount) && amount > 0 ? amount : null;
  }

  function statusFrom(value) {
    const normalized = compact(value).toLowerCase().replace(/[^a-z]/g, "");
    if (normalized.endsWith("instock") || normalized === "available") return "instock";
    if (normalized.endsWith("outofstock") || normalized.endsWith("soldout") || normalized === "unavailable") return "outofstock";
    if (normalized.endsWith("discontinued")) return "discontinued";
    return null;
  }

  function *nodes(value) {
    if (Array.isArray(value)) {
      for (const child of value) yield *nodes(child);
    } else if (value && typeof value === "object") {
      yield value;
      for (const child of Object.values(value)) yield *nodes(child);
    }
  }

  function jsonLdProduct(document) {
    for (const script of document.querySelectorAll("script[type='application/ld+json']")) {
      let payload;
      try { payload = JSON.parse(script.textContent || ""); } catch { continue; }
      for (const node of nodes(payload)) {
        const types = Array.isArray(node["@type"]) ? node["@type"] : [node["@type"]];
        if (!types.some((value) => String(value || "").toLowerCase() === "product")) continue;
        const offers = Array.isArray(node.offers) ? node.offers : [node.offers];
        for (const offer of offers) {
          if (!offer || typeof offer !== "object") continue;
          const price = parseMoney(offer.price ?? offer.lowPrice ?? offer.highPrice);
          const status = statusFrom(offer.availability);
          if (price !== null || status) {
            return { title: compact(node.name), price, status, source: "json_ld" };
          }
        }
      }
    }
    return {};
  }

  function visibleProductPrice(document) {
    const root = document.querySelector(".detailContainer, .detailsMain, .goods_details, main") || document;
    for (const node of root.querySelectorAll(
      "[itemprop='price'], [data-shop-price], .compItem_shopPrice, [class*='shopPrice'], [class*='product-price']"
    )) {
      const raw = node.getAttribute("content") || node.getAttribute("data-shop-price") || node.textContent;
      const price = parseMoney(raw);
      if (price !== null) return { price, text: compact(raw), source: "product_dom" };
    }
    return { price: null, text: "", source: null };
  }

  function domAvailability(document) {
    const root = document.querySelector(".detailContainer, .detailsMain, .goods_details, main") || document;
    const text = compact([...root.querySelectorAll(
      "[itemprop='availability'], [class*='availability'], [class*='inventory'], [class*='stock']"
    )].slice(0, 20).map((node) => node.getAttribute("href") || node.getAttribute("content") || node.textContent).join(" "));
    const lower = text.toLowerCase();
    if (/out of stock|sold out|unavailable|nicht auf lager|ausverkauft|rupture de stock|épuisé|indisponible/.test(lower)) {
      return { status: "outofstock", text };
    }
    if (/\bin stock\b|auf lager|en stock|available now|verfügbar|disponible/.test(lower)) {
      return { status: "instock", text };
    }
    return { status: null, text };
  }

  function scriptFallback(document) {
    const html = String(document.documentElement?.innerHTML || "");
    const statuses = new Set();
    for (const match of html.matchAll(STATUS_RE)) {
      const status = statusFrom(match[1]);
      if (status) statuses.add(status);
    }
    const stockMatch = html.match(STOCK_RE);
    const priceMatch = html.match(PRICE_RE);
    return {
      status: statuses.size === 1 ? [...statuses][0] : null,
      mixedStatuses: statuses.size > 1,
      stock: stockMatch ? Number(stockMatch[1]) : null,
      price: priceMatch ? parseMoney(priceMatch[1]) : null,
    };
  }

  function canonicalUrl(document, pageUrl) {
    const candidate = document.querySelector("link[rel='canonical']")?.href || pageUrl;
    const source = storefront(pageUrl);
    const canonical = storefront(candidate);
    if (!source || !canonical || source.host !== canonical.host) return null;
    const parsed = new URL(candidate);
    return `${parsed.origin}${parsed.pathname}`;
  }

  function extract(document, pageUrl) {
    const site = storefront(pageUrl);
    if (!site) return { ok: false, reason: "UNSUPPORTED_VEVOR_STOREFRONT" };
    const canonical = canonicalUrl(document, pageUrl);
    if (!canonical) return { ok: false, reason: "CANONICAL_URL_MISMATCH" };
    const jsonLd = jsonLdProduct(document);
    const domPrice = visibleProductPrice(document);
    const domStock = domAvailability(document);
    const fallback = scriptFallback(document);
    const status = jsonLd.status || domStock.status || fallback.status;
    const price = jsonLd.price ?? domPrice.price ?? fallback.price;
    const title = jsonLd.title || compact(document.querySelector("h1")?.textContent) || compact(document.title);
    const stock = fallback.stock;
    const evidence = {
      canonicalUrl: canonical,
      productId: canonical.match(/p_(\d+)/i)?.[1] || null,
      availabilitySource: jsonLd.status ? "json_ld" : domStock.status ? "product_dom" : fallback.status ? "page_state" : null,
      availabilityText: domStock.text.slice(0, 500),
      priceSource: jsonLd.price !== null && jsonLd.price !== undefined ? "json_ld" : domPrice.source || (fallback.price ? "page_state" : null),
      priceText: domPrice.text.slice(0, 200),
      stockSignal: Number.isInteger(stock) ? stock : null,
      storefront: site.host,
      shippingModel: "VEVOR_STOREFRONT_PRICE",
    };
    if (fallback.mixedStatuses && !jsonLd.status && !domStock.status) {
      return { ok: false, reason: "MIXED_AVAILABILITY_SIGNALS", site, title, evidence };
    }
    if (status === "outofstock" || status === "discontinued" || (!status && stock === 0)) {
      return { ok: true, available: false, site, title, evidence };
    }
    if (status !== "instock" && !(Number.isInteger(stock) && stock > 0)) {
      return { ok: false, reason: "AVAILABILITY_NOT_CONFIRMED", site, title, evidence };
    }
    if (price === null) {
      return { ok: false, reason: "ITEM_PRICE_MISSING", site, title, evidence };
    }
    return {
      ok: true,
      available: true,
      price,
      quantity: Number.isInteger(stock) && stock > 0 ? stock : 1,
      site,
      title,
      evidence,
    };
  }

  const api = { extract, parseMoney, statusFrom, storefront };
  global.W3LineVevorParser = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
