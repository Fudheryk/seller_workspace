(function exposeSupplierFeedParser(global) {
  "use strict";

  function rows(text, delimiter) {
    const source = String(text || "").replace(/^\uFEFF/, "");
    const output = [];
    let row = [];
    let field = "";
    let quoted = false;
    for (let index = 0; index < source.length; index += 1) {
      const character = source[index];
      if (quoted) {
        if (character === '"' && source[index + 1] === '"') {
          field += '"';
          index += 1;
        } else if (character === '"') {
          quoted = false;
        } else {
          field += character;
        }
      } else if (character === '"') {
        quoted = true;
      } else if (character === delimiter) {
        row.push(field);
        field = "";
      } else if (character === "\n") {
        row.push(field.replace(/\r$/, ""));
        if (row.some((value) => value !== "")) output.push(row);
        row = [];
        field = "";
      } else {
        field += character;
      }
    }
    row.push(field.replace(/\r$/, ""));
    if (row.some((value) => value !== "")) output.push(row);
    if (output.length < 2) return [];
    const headers = output[0].map((value) => value.trim());
    return output.slice(1).map((values) => Object.fromEntries(
      headers.map((header, index) => [header, String(values[index] || "").trim()]),
    ));
  }

  function money(value) {
    const match = String(value || "").replace(/,/g, "").match(/[0-9]+(?:\.[0-9]+)?/);
    const amount = match ? Number(match[0]) : NaN;
    return Number.isFinite(amount) && amount > 0 ? amount : null;
  }

  function aosomSku(url) {
    try {
      const path = new URL(url).pathname;
      return decodeURIComponent(path.match(/~([A-Za-z0-9-]+)\.html$/i)?.[1]
        || path.match(/-([A-Za-z0-9-]+)\.html$/i)?.[1]
        || "");
    } catch {
      return "";
    }
  }

  function normalizeUrl(value) {
    try {
      const parsed = new URL(value);
      return `https://${parsed.hostname.toLowerCase()}${parsed.pathname.replace(/\/+$/, "")}`;
    } catch {
      return "";
    }
  }

  function aosom(text, sourceUrl) {
    const sku = aosomSku(sourceUrl);
    if (!sku) return { ok: false, reason: "AOSOM_SKU_MISSING" };
    const products = rows(text, "\t");
    const product = products.find((row) =>
      [row.SKU, row.Sku, row.sku, row.Sin].some((value) => String(value || "") === sku)
    );
    if (!product) return { ok: false, reason: "AOSOM_FEED_PRODUCT_NOT_FOUND", evidence: { sku } };
    const stockText = String(product.Stock || "").trim().toLowerCase();
    const available = stockText === "in stock" || (/^\d+$/.test(stockText) && Number(stockText) > 0);
    const unavailable = /out of stock|unavailable|discontinued/.test(stockText) || stockText === "0";
    if (!available && !unavailable) {
      return { ok: false, reason: "AOSOM_FEED_STOCK_UNCONFIRMED", evidence: { sku, stockText } };
    }
    const itemPrice = money(product["2B Product Price"] ?? product["WholeSale Price"] ?? product.Price ?? product.price);
    const shippingPrice = money(product.shiping_fee) || 0;
    const price = itemPrice === null ? null : Math.round((itemPrice + shippingPrice) * 10000) / 10000;
    if (available && price === null) {
      return { ok: false, reason: "AOSOM_FEED_PRICE_MISSING", evidence: { sku, stockText } };
    }
    return {
      ok: true,
      available,
      price,
      itemPrice,
      shippingPrice,
      title: product.Title || product.title || `AOSOM ${sku}`,
      evidence: { sku, stockText, itemPrice, shippingPrice, feed: "aosom_txt" },
    };
  }

  function tbtrade(text, sourceUrl) {
    const normalized = normalizeUrl(sourceUrl);
    const products = rows(text, ",");
    const product = products.find((row) => normalizeUrl(row.link) === normalized);
    if (!product) return { ok: false, reason: "TBTRADE_FEED_PRODUCT_NOT_FOUND", evidence: { normalized } };
    const status = String(product.status || "").trim().toLowerCase();
    const stockText = String(product.stock_availaiblity || product.stock_availability || "").trim().toLowerCase();
    const stockLevel = Number(product.stock_level);
    const available = status === "enabled" && Number.isFinite(stockLevel) && stockLevel > 0
      && !stockText.includes("out of stock");
    const unavailable = status === "disabled" || stockText.includes("out of stock")
      || (Number.isFinite(stockLevel) && stockLevel <= 0);
    if (!available && !unavailable) {
      return { ok: false, reason: "TBTRADE_FEED_STOCK_UNCONFIRMED", evidence: { status, stockText } };
    }
    const price = money(product.price);
    if (available && price === null) {
      return { ok: false, reason: "TBTRADE_FEED_PRICE_MISSING", evidence: { status, stockText } };
    }
    return {
      ok: true,
      available,
      price,
      itemPrice: price,
      shippingPrice: 0,
      title: product.title || `TBTrade ${product.sku || ""}`.trim(),
      evidence: { sku: product.sku || null, status, stockText, feed: "tbtrade_csv" },
    };
  }

  const api = { rows, money, aosomSku, normalizeUrl, aosom, tbtrade };
  global.W3LineFeedParser = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
