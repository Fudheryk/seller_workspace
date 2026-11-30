const CATEGORY_ROUTE_SHOP_ID = Number(document.body.dataset.shopId);
const categoryShop = document.querySelector("#salesCategoriesShop");
const categoryMarketplace = document.querySelector("#salesCategoriesMarketplace");
const categoryDays = document.querySelector("#salesCategoriesDays");
const categoryStatus = document.querySelector("#salesCategoriesStatus");
const categorySummary = document.querySelector("#salesCategoriesSummary");
const categoryRows = document.querySelector("#salesCategoriesRows");
const categoryRecommendations = document.querySelector("#categoryRecommendations");
const categoryExploratory = document.querySelector("#categoryExploratory");
const categoryError = document.querySelector("#salesCategoriesError");
const categoryRefresh = document.querySelector("#refreshSalesCategories");
const categoryCookie = "seller_workspace_sales_categories_filters";
let categoryLoading = false;
let preferredCategoryMarketplace = "";

function categoryMarketplaceLabel(value) {
  return ({ EBAY_FR: "eBay France", EBAY_DE: "eBay Allemagne", EBAY_GB: "eBay Royaume-Uni", EBAY_US: "eBay États-Unis", EBAY_AU: "eBay Australie" })[value] || value;
}

function categoryNumber(value, digits = 0) {
  return Number(value || 0).toLocaleString("fr-FR", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

function categoryCard(label, value, detail) {
  const card = document.createElement("article");
  const caption = document.createElement("span");
  const total = document.createElement("strong");
  const note = document.createElement("small");
  caption.textContent = label;
  total.textContent = value;
  note.textContent = detail;
  card.append(caption, total, note);
  return card;
}

function renderCategorySummary(summary) {
  categorySummary.replaceChildren(
    categoryCard("Ventes retenues", categoryNumber(summary.retainedUnits), `${summary.salesLines || 0} ligne(s), hors annulations et remboursements intégraux`),
    categoryCard("Annonces exposées", categoryNumber(summary.averageExposedListings, 1), "Moyenne sur toute la période"),
    categoryCard("Annonces actives", categoryNumber(summary.activeListings), "État actuel du catalogue"),
    categoryCard("Couverture catégorie", `${categoryNumber(summary.classificationCoveragePct, 1)} %`, `${summary.classifiedActiveListings || 0}/${summary.activeListings || 0} annonces actives classées`),
  );
}

function renderCategoryNarrative(narrative) {
  document.querySelector("#categoryAnalysisHeadline").textContent = narrative.headline || "";
  document.querySelector("#categoryAnalysisIntro").textContent = narrative.intro || "";
  const highlights = document.querySelector("#categoryAnalysisHighlights");
  highlights.replaceChildren(...(narrative.highlights || []).map((value) => {
    const item = document.createElement("li");
    item.textContent = value;
    return item;
  }));
  document.querySelector("#categoryAnalysisWatch").textContent = narrative.watch || "";
  document.querySelector("#categoryAnalysisCatalog").textContent = narrative.catalog || "";
  document.querySelector("#categoryAnalysisConclusion").textContent = narrative.conclusion || "";
}

function recommendationNode(item) {
  const card = document.createElement("article");
  const rank = document.createElement("span");
  const content = document.createElement("div");
  const title = document.createElement("strong");
  const action = document.createElement("b");
  const reason = document.createElement("small");
  rank.className = "category-rank";
  rank.textContent = `#${item.rank}`;
  title.textContent = item.category;
  action.textContent = `${item.action} · indice ${categoryNumber(item.performanceIndex, 2)}× · ${categoryNumber(item.units)} vente(s)`;
  reason.textContent = item.reason;
  content.append(title, action, reason);
  card.append(rank, content);
  return card;
}

function renderRecommendations(recommendations, exploratory) {
  if (recommendations.length) {
    categoryRecommendations.replaceChildren(...recommendations.map(recommendationNode));
  } else {
    const empty = document.createElement("p");
    empty.className = "empty-state";
    empty.textContent = "Pas encore assez de ventes pour produire un top robuste.";
    categoryRecommendations.replaceChildren(empty);
  }
  if (exploratory.length) {
    const title = document.createElement("strong");
    title.textContent = "Signaux à confirmer";
    const list = document.createElement("ul");
    for (const item of exploratory) {
      const line = document.createElement("li");
      line.textContent = `${item.category} · ${categoryNumber(item.performanceIndex, 2)}× sur ${categoryNumber(item.units)} vente(s) — ${item.reason}`;
      list.append(line);
    }
    categoryExploratory.replaceChildren(title, list);
    categoryExploratory.hidden = false;
  } else {
    categoryExploratory.hidden = true;
    categoryExploratory.replaceChildren();
  }
}

function td(value, className = "") {
  const cell = document.createElement("td");
  cell.className = className;
  cell.textContent = value;
  return cell;
}

function renderCategoryRows(rows) {
  categoryRows.replaceChildren();
  for (const row of rows) {
    const line = document.createElement("tr");
    const advice = document.createElement("td");
    const label = document.createElement("strong");
    const reason = document.createElement("small");
    label.textContent = row.advice;
    reason.textContent = row.adviceReason;
    advice.append(label, reason);
    const indexClass = row.performanceIndex >= 1.15 ? "category-index positive" : row.performanceIndex < 0.85 ? "category-index negative" : "category-index neutral";
    line.append(
      td(row.category),
      td(categoryNumber(row.units), "sales-number"),
      td(`${categoryNumber(row.salesSharePct, 1)} %`, "sales-number"),
      td(categoryNumber(row.activeListings), "sales-number"),
      td(categoryNumber(row.averageExposedListings, 1), "sales-number"),
      td(`${categoryNumber(row.exposureSharePct, 1)} %`, "sales-number"),
      td(`${categoryNumber(row.performanceIndex, 2)}×`, indexClass),
      advice,
    );
    categoryRows.append(line);
  }
  document.querySelector("#salesCategoriesEmpty").hidden = rows.length !== 0;
}

function fillCategoryMarketplaces(items, requested) {
  const options = [new Option("Toutes les plateformes", "")];
  for (const item of items) options.push(new Option(`${categoryMarketplaceLabel(item.marketplaceId)} · ${item.listingCount} listing(s)`, item.marketplaceId));
  categoryMarketplace.replaceChildren(...options);
  const valid = [...categoryMarketplace.options].some((option) => option.value === requested);
  categoryMarketplace.value = valid ? requested : "";
  preferredCategoryMarketplace = categoryMarketplace.value;
  return valid || !requested;
}

function readCategoryFilters() {
  const raw = document.cookie.split("; ").find((item) => item.startsWith(`${categoryCookie}=`));
  if (!raw) return {};
  try { return JSON.parse(decodeURIComponent(raw.split("=").slice(1).join("="))) || {}; } catch { return {}; }
}

function saveCategoryFilters() {
  const value = encodeURIComponent(JSON.stringify({ days: Number(categoryDays.value), marketplaceId: preferredCategoryMarketplace }));
  document.cookie = `${categoryCookie}=${value}; Max-Age=31536000; Path=/; SameSite=Lax`;
}

async function loadSalesCategories() {
  if (categoryLoading) return;
  categoryLoading = true;
  categoryRefresh.disabled = true;
  categoryError.hidden = true;
  const requestedMarketplace = preferredCategoryMarketplace;
  try {
    const response = await fetch("/api/shops/sales-categories", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ shopId: CATEGORY_ROUTE_SHOP_ID, days: Number(categoryDays.value), marketplaceId: requestedMarketplace }),
    });
    if (response.status === 401) { window.location.replace("/login"); return; }
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.error || "Impossible de charger l’analyse.");
    if (!fillCategoryMarketplaces(payload.marketplaces || [], requestedMarketplace)) {
      saveCategoryFilters();
      categoryLoading = false;
      await loadSalesCategories();
      return;
    }
    renderCategorySummary(payload.summary || {});
    renderCategoryNarrative(payload.narrative || {});
    renderRecommendations(payload.recommendations || [], payload.exploratorySignals || []);
    renderCategoryRows(payload.categories || []);
    const period = payload.period || {};
    const platform = preferredCategoryMarketplace ? categoryMarketplaceLabel(preferredCategoryMarketplace) : "toutes les plateformes";
    categoryStatus.textContent = `${period.startDay} → ${period.endDay} · ${platform} · ${period.timeBasis}`;
    document.querySelector("#salesCategoriesMeta").textContent = `${payload.summary.retainedUnits || 0} vente(s) retenue(s) sur ${period.days || 0} jours. 1× signifie une performance proportionnelle à l’exposition.`;
    const method = payload.method || {};
    const refreshed = method.mappingRefreshedAt ? new Date(method.mappingRefreshedAt * 1000).toLocaleString("fr-FR") : "jamais";
    document.querySelector("#salesCategoriesMethodMeta").textContent = `${method.mappingCount || 0} correspondance(s) en cache · dernière mise à jour : ${refreshed} · ${method.unresolvedExposureListings || 0} ancienne(s) annonce(s) sans produit réconcilié.`;
    saveCategoryFilters();
  } catch (failure) {
    categoryError.textContent = failure.message;
    categoryError.hidden = false;
    categoryStatus.textContent = "Impossible de charger l’analyse.";
  } finally {
    categoryLoading = false;
    categoryRefresh.disabled = false;
  }
}

const savedCategoryFilters = readCategoryFilters();
if ([30, 60, 90, 180, 365].includes(Number(savedCategoryFilters.days))) categoryDays.value = String(savedCategoryFilters.days);
preferredCategoryMarketplace = typeof savedCategoryFilters.marketplaceId === "string" ? savedCategoryFilters.marketplaceId : "";
categoryShop.addEventListener("change", () => { window.location.assign(`/shops/${Number(categoryShop.value)}/sales-categories`); });
categoryMarketplace.addEventListener("change", () => { preferredCategoryMarketplace = categoryMarketplace.value; saveCategoryFilters(); loadSalesCategories(); });
categoryDays.addEventListener("change", () => { saveCategoryFilters(); loadSalesCategories(); });
categoryRefresh.addEventListener("click", loadSalesCategories);
document.querySelector("#logoutButton").addEventListener("click", async () => {
  await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" });
  window.location.replace("/login");
});
loadSalesCategories();
