
(function exposeVevorParser(global) {
  "use strict";

  const STOREFRONTS = Object.freeze({
    "vevor.de": { country: "DE", currency: "EUR" },
    "vevor.fr": { country: "FR", currency: "EUR" },
    "vevor.com": { country: "US", currency: "USD" },
    "vevor.co.uk": { country: "GB", currency: "GBP" },
  });

  const STATUS_RE =
    /schema\.org(?:\/|\\\/|\\u002[fF])(InStock|OutOfStock|SoldOut|Discontinued)/ig;

  const STOCK_RE =
    /(?:\\?"|')?(?:stock|stockNum|stockQuantity|availableStock|inventory)(?:\\?"|')?\s*:\s*(?:\\?"|')?(\d+)/i;

  const PRICE_RE =
    /(?:\\?"|')?(?:shopPrice|salePrice|price)(?:\\?"|')?\s*:\s*(?:\\?"|')?([0-9]+(?:[.,][0-9]+)?)/i;

  function compact(value) {
    return String(value ?? "").replace(/\s+/g, " ").trim();
  }

  function storefront(value) {
    try {
      const host = new URL(value)
        .hostname.toLowerCase()
        .replace(/^www\./, "");

      return STOREFRONTS[host]
        ? { host, ...STOREFRONTS[host] }
        : null;
    } catch {
      return null;
    }
  }

  function parseMoney(value) {
    let normalized = compact(value)
      .replace(/[^0-9,.-]/g, "");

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

    return Number.isFinite(amount) && amount > 0
      ? amount
      : null;
  }

  function statusFrom(value) {
    const normalized = compact(value)
      .toLowerCase()
      .replace(/[^a-z]/g, "");

    if (
      normalized.endsWith("instock") ||
      normalized === "available"
    ) {
      return "instock";
    }

    if (
      normalized.endsWith("outofstock") ||
      normalized.endsWith("soldout") ||
      normalized === "unavailable"
    ) {
      return "outofstock";
    }

    if (normalized.endsWith("discontinued")) {
      return "discontinued";
    }

    return null;
  }

  function* nodes(value) {
    if (Array.isArray(value)) {
      for (const child of value) {
        yield* nodes(child);
      }
    } else if (value && typeof value === "object") {
      yield value;

      for (const child of Object.values(value)) {
        yield* nodes(child);
      }
    }
  }

  function jsonLdProduct(document) {
    for (const script of document.querySelectorAll(
      "script[type='application/ld+json']"
    )) {
      let payload;

      try {
        payload = JSON.parse(script.textContent || "");
      } catch {
        continue;
      }

      for (const node of nodes(payload)) {
        const types = Array.isArray(node["@type"])
          ? node["@type"]
          : [node["@type"]];

        if (!types.some(
          value => String(value || "").toLowerCase() === "product"
        )) {
          continue;
        }

        const offers = Array.isArray(node.offers)
          ? node.offers
          : [node.offers];

        for (const offer of offers) {
          if (!offer || typeof offer !== "object") {
            continue;
          }

          const price = parseMoney(
            offer.price ?? offer.lowPrice ?? offer.highPrice
          );

          const status = statusFrom(offer.availability);

          if (price !== null || status) {
            return {
              title: compact(node.name),
              price,
              status,
              source: "json_ld"
            };
          }
        }
      }
    }

    return {};
  }

  function isVisible(element) {
    if (!element) return false;

    const view = element.ownerDocument?.defaultView;

    if (!view) return false;

    const rect = element.getBoundingClientRect();

    if (rect.width <= 0 || rect.height <= 0) {
      return false;
    }

    let node = element;

    while (node && node.nodeType === 1) {
      const style = view.getComputedStyle(node);

      if (
        style.display === "none" ||
        style.visibility === "hidden" ||
        style.visibility === "collapse" ||
        Number(style.opacity) === 0
      ) {
        return false;
      }

      node = node.parentElement;
    }

    return true;
  }

  function mainProductAvailability(document) {
    const elements = [
      ...document.querySelectorAll(".detailStatus")
    ];

    for (const element of elements) {
      if (!isVisible(element)) continue;

      const text = compact(element.textContent);
      const lower = text.toLowerCase();

      const unavailable = element.classList.contains(
        "detailStatus_discontinue"
      ) || (
        !!element.querySelector(".detailStatus_no-stock") &&
        isVisible(element.querySelector(".detailStatus_no-stock"))
      ) || /nicht auf lager|out of stock|sold out|ausverkauft|rupture de stock|épuisé|indisponible/i
        .test(lower);

      if (unavailable) {
        return {
          status: "outofstock",
          text,
          source: "product_dom"
        };
      }

      if (
        /\bauf lager\b|\bin stock\b|en stock|verfügbar|disponible/i
          .test(lower)
      ) {
        return {
          status: "instock",
          text,
          source: "product_dom"
        };
      }
    }

    return {
      status: null,
      text: "",
      source: null
    };
  }

  function domAvailability(document) {
    // Ne pas lire les blocs .detailAttr_out_of_stock :
    // ils appartiennent aux variantes du produit.

    const root = document.querySelector(
      ".detailContainer, .detailsMain, .goods_details, main"
    ) || document;

    const candidates = [
      ...root.querySelectorAll(
        "[itemprop='availability'], [class*='availability'], [class*='inventory']"
      )
    ].filter(element =>
      !element.closest(
        ".DM_gs-list, .js_colorChoose, .detailAttr_price_box"
      )
    );

    for (const element of candidates) {
      if (!isVisible(element)) continue;

      const raw =
        element.getAttribute("href") ||
        element.getAttribute("content") ||
        element.textContent;

      const text = compact(raw);
      const structured = statusFrom(text);

      if (structured) {
        return {
          status: structured,
          text
        };
      }

      if (
        /nicht auf lager|out of stock|sold out|ausverkauft|rupture de stock|épuisé|indisponible/i
          .test(text)
      ) {
        return {
          status: "outofstock",
          text
        };
      }

      if (
        /\bauf lager\b|\bin stock\b|en stock|verfügbar|disponible/i
          .test(text)
      ) {
        return {
          status: "instock",
          text
        };
      }
    }

    return {
      status: null,
      text: ""
    };
  }

  function pricePartDigits(element, attrName) {
    const fromText = compact(element.textContent).replace(/\D/g, "");

    if (fromText) return fromText;

    const fromAttr = compact(element.getAttribute(attrName) || "").replace(/\D/g, "");

    if (fromAttr && fromAttr !== "0") return fromAttr;

    return "";
  }

  function visibleProductPrice(document) {
    const root = document.querySelector(
      ".detailContainer, .detailsMain, .goods_details, main"
    ) || document;

    for (const node of root.querySelectorAll(
      "#js-DM_goodPrice, .DM_goodPrice, [itemprop='price'], [data-shop-price], .compItem_shopPrice, [class*='shopPrice'], [class*='product-price']"
    )) {
      if (!isVisible(node)) continue;

      const attributePrice =
        node.getAttribute("content") ||
        node.getAttribute("data-shop-price");

      // "11990" n'a pas de séparateur : parseMoney le laisse à 11990.
      // Ce n'est pas un prix décimal confirmé.
      if (attributePrice && /[.,]/.test(compact(attributePrice))) {
        const price = parseMoney(attributePrice);

        if (price !== null) {
          return {
            price,
            text: compact(attributePrice),
            source: "product_dom"
          };
        }
      }

      // Certains prix VEVOR séparent euros et centimes
      // dans des éléments HTML distincts. data-int="0" est un drapeau,
      // le montant est dans le texte.
      const integerPart = node.querySelector("[data-int]");
      const decimalPart = node.querySelector("[data-decimal]");

      if (integerPart && decimalPart) {
        const integerText = pricePartDigits(integerPart, "data-int");
        const decimalText = pricePartDigits(decimalPart, "data-decimal");

        if (integerText && decimalText) {
          const reconstructed = (
            integerText + "." + decimalText
          );

          const price = parseMoney(reconstructed);

          if (price !== null) {
            return {
              price,
              text: reconstructed,
              source: "product_dom"
            };
          }
        }
      }

      const raw = compact(node.textContent);
      const price = parseMoney(raw);

      // Un prix comme "11990" peut provenir d'un
      // séparateur décimal visuel absent du texte.
      // On évite de l'utiliser sans confirmation.
      if (
        price !== null &&
        /[.,]/.test(raw)
      ) {
        return {
          price,
          text: raw,
          source: "product_dom"
        };
      }
    }

    return {
      price: null,
      text: "",
      source: null
    };
  }

  function openGraphPrice(document) {
    const selectors = [
      'meta[property="og:price:amount"]',
      'meta[property="product:price:amount"]'
    ];

    for (const selector of selectors) {
      const raw = document.querySelector(selector)
        ?.getAttribute("content");

      const price = parseMoney(raw);

      if (price !== null) {
        return {
          price,
          text: compact(raw),
          source: "open_graph"
        };
      }
    }

    return {
      price: null,
      text: "",
      source: null
    };
  }

  function scriptFallback(document) {
    const html = String(
      document.documentElement?.innerHTML || ""
    );

    const statuses = new Set();

    for (const match of html.matchAll(STATUS_RE)) {
      const status = statusFrom(match[1]);

      if (status) {
        statuses.add(status);
      }
    }

    const stockMatch = html.match(STOCK_RE);
    const priceMatch = html.match(PRICE_RE);

    return {
      status: statuses.size === 1
        ? [...statuses][0]
        : null,

      mixedStatuses: statuses.size > 1,

      stock: stockMatch
        ? Number(stockMatch[1])
        : null,

      price: priceMatch
        ? parseMoney(priceMatch[1])
        : null
    };
  }

  function canonicalUrl(document, pageUrl) {
    const candidate =
      document.querySelector("link[rel='canonical']")?.href ||
      pageUrl;

    const source = storefront(pageUrl);
    const canonical = storefront(candidate);

    if (
      !source ||
      !canonical ||
      source.host !== canonical.host
    ) {
      return null;
    }

    const parsed = new URL(candidate);

    return parsed.origin + parsed.pathname;
  }

  function captchaChallenge(document) {
    const title = String(document?.title || "").toLowerCase();
    const html = String(document?.documentElement?.outerHTML || "").toLowerCase();
    const markers = [
      title.includes("human verification"),
      Boolean(document?.querySelector?.("#captcha-container")),
      html.includes("captcha.awswaf.com"),
      html.includes("captchascript.rendercaptcha"),
      html.includes("window.gokuprops"),
      html.includes("awswafcookiedomainlist"),
    ];
    return markers.filter(Boolean).length >= 2;
  }

  function extract(document, pageUrl) {
    const site = storefront(pageUrl);

    if (!site) {
      return {
        ok: false,
        reason: "UNSUPPORTED_VEVOR_STOREFRONT"
      };
    }

    if (captchaChallenge(document)) {
      return {
        ok: false,
        reason: "CAPTCHA_REQUIRED",
        site,
        title: document?.title || null,
        evidence: {
          challenge: "aws_waf",
          pageUrl,
        },
      };
    }

    const canonical = canonicalUrl(document, pageUrl);

    if (!canonical) {
      return {
        ok: false,
        reason: "CANONICAL_URL_MISMATCH"
      };
    }

    const jsonLd = jsonLdProduct(document);
    const mainStatus = mainProductAvailability(document);
    const domStock = domAvailability(document);

    const domPrice = visibleProductPrice(document);
    const ogPrice = openGraphPrice(document);
    const fallback = scriptFallback(document);

    // PRIORITÉ :
    // 1. Statut principal visible
    // 2. Statut DOM secondaire
    // 3. JSON-LD
    // 4. Données de la page
    const status =
      mainStatus.status ||
      domStock.status ||
      jsonLd.status ||
      fallback.status;

    const availabilitySource =
      mainStatus.status
        ? mainStatus.source
        : domStock.status
          ? "product_dom"
          : jsonLd.status
            ? "json_ld"
            : fallback.status
              ? "page_state"
              : null;

    // Les données structurées évitent l'erreur
    // 11990 au lieu de 119.90.
    const price =
      jsonLd.price ??
      ogPrice.price ??
      domPrice.price ??
      fallback.price;

    const priceSource =
      jsonLd.price != null
        ? "json_ld"
        : ogPrice.price != null
          ? "open_graph"
          : domPrice.price != null
            ? domPrice.source
            : fallback.price != null
              ? "page_state"
              : null;

    const title =
      jsonLd.title ||
      compact(document.querySelector("h1")?.textContent) ||
      compact(document.title);

    const stock = fallback.stock;

    const evidence = {
      canonicalUrl: canonical,

      productId:
        canonical.match(/p_(\d+)/i)?.[1] || null,

      availabilitySource,

      availabilityText: (
        mainStatus.status
          ? mainStatus.text
          : domStock.text
      ).slice(0, 500),

      priceSource,

      priceText: (
        domPrice.text ||
        ogPrice.text ||
        ""
      ).slice(0, 200),

      stockSignal:
        Number.isInteger(stock) ? stock : null,

      storefront: site.host,

      shippingModel: "VEVOR_STOREFRONT_PRICE"
    };

    if (
      fallback.mixedStatuses &&
      !mainStatus.status &&
      !domStock.status &&
      !jsonLd.status
    ) {
      return {
        ok: false,
        reason: "MIXED_AVAILABILITY_SIGNALS",
        site,
        title,
        evidence
      };
    }

    if (
      status === "outofstock" ||
      status === "discontinued" ||
      (!status && stock === 0)
    ) {
      return {
        ok: true,
        available: false,
        site,
        title,
        evidence
      };
    }

    if (
      status !== "instock" &&
      !(Number.isInteger(stock) && stock > 0)
    ) {
      return {
        ok: false,
        reason: "AVAILABILITY_NOT_CONFIRMED",
        site,
        title,
        evidence
      };
    }

    if (price === null) {
      return {
        ok: false,
        reason: "ITEM_PRICE_MISSING",
        site,
        title,
        evidence
      };
    }

    return {
      ok: true,
      available: true,
      price,

      // Stock global VEVOR : ne pas l'interpréter
      // comme une quantité livrable pour CH.
      quantity: 1,

      site,
      title,
      evidence
    };
  }

  const api = {
    captchaChallenge,
    extract,
    parseMoney,
    statusFrom,
    storefront
  };

  global.W3LineVevorParser = api;

  if (
    typeof module !== "undefined" &&
    module.exports
  ) {
    module.exports = api;
  }
})(
  typeof globalThis !== "undefined"
    ? globalThis
    : this
);
