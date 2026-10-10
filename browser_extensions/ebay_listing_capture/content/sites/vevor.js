(() => {
  const hostname = location.hostname.replace(/^www\./, "");
  const isVevor = /^vevor\./.test(hostname);
  if (!isVevor || !window.W3LineQueueOverlay) return;

  function compactText(element) {
    return String(element?.getAttribute("title") || element?.textContent || "")
      .replace(/\s+/g, " ")
      .trim();
  }

  function absUrl(value) {
    try {
      return new URL(String(value || ""), location.href).toString();
    } catch {
      return "";
    }
  }

  window.W3LineQueueOverlay.register({
    id: "vevor",
    match(host) {
      return /^vevor\./.test(String(host || "").replace(/^www\./, ""));
    },
    listCards() {
      return [...document.querySelectorAll(".compItem_topWrap")];
    },
    productRoot() {
      return document.querySelector(".detailContainer, .detailsMain, .goods_details");
    },
    extractCard(card) {
      const titleEl = card.querySelector(".compItem_title");
      const priceEl = card.querySelector(".compItem_shopPrice");
      const imageEl = card.querySelector(
        ".swiper_slide.active img, .swiper-slide.active img, .swiper-slide-active img, img",
      );
      const linkEl = card.querySelector("a.compItem_imgWrap2, .compItem_imgWrap2[href], a[href]");
      return {
        title: compactText(titleEl),
        price: priceEl?.getAttribute("data-shop-price")
          || priceEl?.getAttribute("data-currency")
          || compactText(priceEl),
        image: imageEl?.currentSrc || imageEl?.src || imageEl?.getAttribute("data-src") || "",
        url: absUrl(linkEl?.getAttribute("href") || ""),
        source: "vevor-list",
      };
    },
    extractProduct(root) {
      const titleEl = root.querySelector("h1") || document.querySelector("h1");
      const priceEl = root.querySelector(
        "[data-shop-price], .compItem_shopPrice, [class*='shopPrice'], [class*='product-price']",
      );
      const imageEl = root.querySelector(
        ".swiper_slide.active img, .swiper-slide-active img, .imgBox img, img[src*='original_img'], img",
      );
      return {
        title: compactText(titleEl),
        price: priceEl?.getAttribute("data-shop-price")
          || priceEl?.getAttribute("data-currency")
          || compactText(priceEl),
        image: imageEl?.currentSrc || imageEl?.src || "",
        url: location.href,
        source: "vevor-product",
      };
    },
  });
  window.W3LineQueueOverlay.start().catch(() => {});
})();
