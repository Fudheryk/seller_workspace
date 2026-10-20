const ebayItemDomains = {
  EBAY_AU: "ebay.com.au",
  EBAY_FR: "ebay.fr",
  EBAY_DE: "ebay.de",
  EBAY_GB: "ebay.co.uk",
  EBAY_US: "ebay.com",
};

function ebayItemUrl(marketplaceId, ebayId) {
  if (!ebayId) return null;
  const domain = ebayItemDomains[marketplaceId];
  return `https://www.${domain || "ebay.com"}/itm/${encodeURIComponent(ebayId)}`;
}
