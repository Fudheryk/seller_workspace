const shopId = Number(document.body.dataset.shopId);
const shopName = document.body.dataset.shopName?.trim();
const shopLabel = `Shop #${shopId}${shopName ? ` · ${shopName}` : ""}`;
const status = document.querySelector("#performancePageStatus");
let coverage = document.querySelector("#performanceCoverage");
const summary = document.querySelector("#performanceMarketplaceSummary");
const adviceSummary = document.querySelector("#performanceAdviceSummary");
const rows = document.querySelector("#performanceRows");
const empty = document.querySelector("#performanceEmpty");
const filterCount = document.querySelector("#performanceFilterCount");
const search = document.querySelector("#performanceSearch");
const startMonth = document.querySelector("#performanceStartMonth");
const endMonth = document.querySelector("#performanceEndMonth");
const marketplace = document.querySelector("#performanceMarketplace");
const adviceType = document.querySelector("#performanceAdviceType");
const adviceSort = document.querySelector("#performanceAdviceSort");
const more = document.querySelector("#performanceMore");
const refresh = document.querySelector("#refreshPerformance");
const detailToggle = document.querySelector("#performanceDetailToggle");
const viewLabel = document.querySelector("#performanceViewLabel");
const dailyTable = document.querySelector(".performance-daily-table");
const browse = document.querySelector("#performanceBrowse");
const sheet = document.querySelector("#performanceSheet");
const sheetTitle = document.querySelector("#performanceSheetTitle");
const sheetIdentity = document.querySelector("#performanceSheetIdentity");
const sheetListing = document.querySelector("#performanceSheetListing");
const sheetStartMonth = document.querySelector("#performanceSheetStartMonth");
const sheetEndMonth = document.querySelector("#performanceSheetEndMonth");
const sheetRows = document.querySelector("#performanceMonthRows");
const sheetSummary = document.querySelector("#performanceMonthSummary");
const sheetCoverage = document.querySelector("#performanceMonthCoverage");
const sheetChanges = document.querySelector("#performanceChanges");
const sheetAdvice = document.querySelector("#performanceSheetAdvice");
const sheetAdviceLabel = document.querySelector("#performanceSheetAdviceLabel");
const sheetAdviceEvidence = document.querySelector("#performanceSheetAdviceEvidence");
const sheetAdviceOpen = document.querySelector("#performanceSheetAdviceOpen");
let sheetEbayId = "";
let monthPayload = null;
let renderingMonth = false;
let offset = 0;
let loaded = 0;
let sectionMarket = "";
let currentPeriod = null;
let performanceLoading = false;
const incomingPerformance = new URLSearchParams(window.location.search);
let sortBy = incomingPerformance.get("sort") || "";
let sortDirection = incomingPerformance.get("direction") === "desc" ? "desc" : "asc";
let requestSortBy = sortBy;
let requestSortDirection = sortDirection;
let loadedRows = [];
let loadedCards = [];
let loadedSelectedDay = "";
const ADVICE_GROUPS = new Set(["", "price", "listing", "visibility", "watch", "insufficient"]);
let adviceGroup = incomingPerformance.get("advice") || "";
if (!ADVICE_GROUPS.has(adviceGroup)) adviceGroup = "";
let adviceFeedbackValue = "";
let adviceFeedbackRow = null;
const PERFORMANCE_PAGE_SIZE = 100;
const PERFORMANCE_MAX_DAYS = 180;
const PERFORMANCE_PERIOD_COOKIE = `performancePeriod_${shopId}`;
const requestedMarketplace = incomingPerformance.get("marketplace") || "";
let chosenMarketplace = requestedMarketplace === "all" ? "" : (requestedMarketplace || "EBAY_DE");
const MONTHS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"];

function civilLabel(value) {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value || "");
  if (!match) return value || "";
  return `${Number(match[3])} ${MONTHS[Number(match[2]) - 1]} ${match[1]}`;
}

function completedParisDay() {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: "Europe/Paris",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(new Date());
  const value = (type) => Number(parts.find((part) => part.type === type).value);
  return new Date(Date.UTC(value("year"), value("month") - 1, value("day") - 1)).toISOString().slice(0, 10);
}

function monthStart(value) {
  return /^\d{4}-\d{2}$/.test(value || "") ? `${value}-01` : "";
}

function monthEnd(value) {
  if (!/^\d{4}-\d{2}$/.test(value || "")) return "";
  const [year, month] = value.split("-").map(Number);
  const last = new Date(Date.UTC(year, month, 0)).toISOString().slice(0, 10);
  return last < completedParisDay() ? last : completedParisDay();
}

function selectedPeriod() {
  return { startDay: monthStart(startMonth.value), endDay: monthEnd(endMonth.value) };
}

function selectedSheetPeriod() {
  return { startDay: monthStart(sheetStartMonth.value), endDay: monthEnd(sheetEndMonth.value) };
}

function periodValidationMessage(period) {
  if (!period.startDay || !period.endDay || period.endDay < period.startDay) {
    return "La fin de période doit être postérieure ou égale au début.";
  }
  const elapsed = (Date.parse(`${period.endDay}T00:00:00Z`) - Date.parse(`${period.startDay}T00:00:00Z`)) / 86400000;
  return elapsed >= PERFORMANCE_MAX_DAYS ? "La période de performance est limitée à 180 jours." : "";
}

function readPerformancePeriod() {
  const prefix = `${PERFORMANCE_PERIOD_COOKIE}=`;
  const raw = document.cookie.split("; ").find((item) => item.startsWith(prefix));
  if (!raw) return {};
  try {
    return JSON.parse(decodeURIComponent(raw.slice(prefix.length))) || {};
  } catch {
    return {};
  }
}

function savePerformancePeriod() {
  const payload = encodeURIComponent(JSON.stringify({
    startMonth: startMonth.value,
    endMonth: endMonth.value,
  }));
  document.cookie = `${PERFORMANCE_PERIOD_COOKIE}=${payload}; Max-Age=31536000; Path=/; SameSite=Lax`;
}

function marketplaceLabel(value) {
  return String(value || "").replace("EBAY_", "eBay ") || "—";
}

const CLICK_RATIO_LABEL = "Vues / rech. + boutique";
const CLICK_RATIO_TITLE = "Ratio interne, pas le CTR eBay. Vues de la fiche divisées par les impressions recherche + boutique. Les vues comptent aussi d’autres emplacements : ce ratio peut dépasser 100 % ou être non applicable alors que les impressions totales sont positives.";

function localeLine() {
  let line = document.querySelector("#performanceLocale");
  if (!line) {
    line = document.createElement("p");
    line.id = "performanceLocale";
    line.className = "muted-copy";
    summary.before(line);
  }
  return line;
}

function cell(parent, text, state, title) {
  const item = document.createElement("td");
  const mark = document.createElement("span");
  mark.className = `performance-quality ${state || "missing"}`;
  mark.textContent = text;
  if (title) mark.title = title;
  item.append(mark);
  item.classList.add("performance-num");
  parent.append(item);
  return item;
}

function diagnosticLabel(value) {
  return {
    EXISTENCE_UNPROVEN: "Date de publication eBay non prouvée",
    COMPONENTS_INSUFFICIENT: "Moins de deux composantes calculables",
    COVERAGE_LT_50: "Couverture des mesures inférieure à 50 %",
    AVAILABILITY_UNKNOWN: "Disponibilité fournisseur insuffisamment couverte",
    NO_IN_STOCK_DAYS: "Aucun jour disponible confirmé",
    COHORT_TOO_SMALL: "Cohorte de comparaison trop petite",
    NOT_YET_PUBLISHED: "Annonce non encore publiée",
    BETWEEN_CONFIRMED_LIFECYCLES: "Entre deux cycles de publication confirmés",
    LISTING_ENDED: "Annonce terminée",
    EBAY_RESTRICTION: "Restriction eBay",
    COLLECTION_MISSING: "Collecte absente",
    COLLECTION_NOT_VALIDATED: "Collecte non validée",
    SUPPLIER_AVAILABILITY_UNKNOWN: "Disponibilité fournisseur inconnue",
    SUPPLIER_OUT_OF_STOCK: "Fournisseur indisponible",
    PRICE_CHANGE: "Fenêtre réduite après un changement de prix",
    SOURCE_CHANGE: "Fenêtre réduite après un changement de fournisseur",
    RESTRICTION_CLEARED: "Fenêtre réduite après la levée d’une restriction",
  }[value] || value;
}

function scoreCell(parent, score) {
  const item = document.createElement("td");
  item.className = "performance-num performance-score-cell";
  const mark = document.createElement("span");
  const available = ["available", "partial"].includes(score?.state);
  const scoreBand = !available ? "missing" : (score.value < 35 ? "low" : (score.value < 65 ? "medium" : "high"));
  mark.className = `performance-score score-${scoreBand}`;
  mark.textContent = score?.label || "—";
  const details = available
    ? (score.components || []).map((part) => `${part.label} ${part.score}/100 · poids ${Math.round(Number(part.weight || 0) * 100)} %`).join(" · ")
    : ([...new Set([score?.reason, ...(score?.reasons || [])].filter(Boolean))].map(diagnosticLabel).join(" · ") || "Score indisponible faute de données suffisantes.");
  mark.title = available
    ? `${score.explanation || "Indice de diagnostic relatif."} Cohorte ${score.cohort} : ${score.cohortSize}. ${details}`
    : details;
  item.append(mark);
  if (available) {
    const meta = document.createElement("small");
    const confidence = { high: "confiance élevée", medium: "confiance moyenne", low: "confiance faible" }[score.confidence] || "confiance inconnue";
    const history = score.historyPartial ? `historique partiel · ${score.windowDaysUsed || 0}/180 j` : `${score.windowDaysUsed || 180} j`;
    const bottleneckLabel = {
      LOW_VISIBILITY: "visibilité faible",
      LOW_ATTRACTIVENESS: "attractivité faible",
      LOW_CONVERSION: "conversion faible",
    }[score.bottleneck] || "";
    const bottleneck = bottleneckLabel ? ` · ${bottleneckLabel}` : "";
    meta.textContent = score.partial
      ? `${score.partialLabel} · pas un score global · ${confidence} · ${history}`
      : `${confidence}${bottleneck} · ${history}`;
    meta.title = `${confidence}${bottleneck}${score.status ? ` · ${score.status}` : ""}${score.reasons?.length ? ` · ${score.reasons.join(" · ")}` : ""}${score.warnings?.length ? ` · Prudence : ${score.warnings.join(" · ")}` : ""}`;
    item.append(meta);
  } else {
    const meta = document.createElement("small");
    const history = Number(score?.windowDaysUsed) > 0
      ? ` · fenêtre ${score.windowDaysUsed}/180 j`
      : "";
    meta.textContent = `${details}${history}`;
    meta.title = details;
    item.append(meta);
  }
  const counterValue = (value) => Number.isInteger(Number(value)) && value !== null && value !== "" ? `${Number(value)} j` : "—";
  const counters = document.createElement("small");
  counters.className = "performance-window-context";
  counters.textContent = `Âge ${counterValue(score?.listingAgeDays)} · collectés ${counterValue(score?.collectedDays)} · éligibles ${counterValue(score?.eligibleDays)} · analysés ${counterValue(score?.analyzedDays)}`;
  const reductions = (score?.windowReductionReasons || []).map((reason) => diagnosticLabel(reason.code)).join(" · ");
  const exclusions = Object.entries(score?.exclusionReasonCounts || {})
    .filter(([, count]) => Number(count) > 0)
    .map(([reason, count]) => `${diagnosticLabel(reason)} : ${count} j`)
    .join(" · ");
  const end = score?.windowEnd ? civilLabel(score.windowEnd) : "date inconnue";
  const start = score?.windowStart ? civilLabel(score.windowStart) : "début non déterminé";
  counters.title = `Période des statistiques : sélection courante. Conseil : 180 jours maximum jusqu’au ${end}; fenêtre retenue depuis ${start}; ${counterValue(score?.analyzedDays)} réellement analysés.${reductions ? ` Réduction : ${reductions}.` : ""}${exclusions ? ` Exclusions : ${exclusions}.` : ""}`;
  item.append(counters);
  parent.append(item);
  return item;
}

function confidenceLabel(value) {
  return { high: "confiance élevée", medium: "confiance moyenne", low: "confiance faible", none: "non concluant" }[value] || "non concluant";
}

function priceEffectText(effect) {
  if (!effect || effect.state === "none") return "Aucun changement de prix comparable dans la fenêtre.";
  const before = effect.before || {};
  const after = effect.after || {};
  const raw = `${effect.beforePrice} → ${effect.afterPrice} · impressions ${before.impressions ?? "—"} → ${after.impressions ?? "—"} · vues ${before.views ?? "—"} → ${after.views ?? "—"}`;
  if (effect.state === "non_isolable") return `${raw}. Effet non isolable : un autre élément de l’annonce a changé sur la période.`;
  if (effect.state === "insufficient") return `${raw}. Fenêtres encore trop incomplètes pour calculer une tendance fiable.`;
  const trends = [];
  if (Number.isFinite(effect.impressionsChangePct)) trends.push(`impressions ${effect.impressionsChangePct > 0 ? "+" : ""}${effect.impressionsChangePct} %`);
  if (Number.isFinite(effect.viewsChangePct)) trends.push(`vues ${effect.viewsChangePct > 0 ? "+" : ""}${effect.viewsChangePct} %`);
  return `${raw}${trends.length ? ` · ${trends.join(" · ")}` : ". Volumes bruts affichés ; pourcentage masqué si le volume est trop faible."}`;
}

function adviceEvidence(row) {
  const period = selectedPeriod();
  const metric = (value, availability = false) => ({
    state: value?.state || "",
    label: value?.label || "—",
    observedDays: availability ? (value?.knownDays || 0) : (value?.observedDays || 0),
    inferredZeroDays: value?.inferredZeroDays || 0,
    eligibleDays: value?.eligibleDays || 0,
  });
  return {
    periodStart: currentPeriod?.startDay || period.startDay,
    periodEnd: currentPeriod?.endDay || period.endDay,
    impressions: metric(row.impressions),
    views: metric(row.views),
    unitsSold: metric(row.unitsSold),
    availability: metric(row.availabilityRate, true),
    score: {
      state: row.diagnosticScore?.state || "",
      value: row.diagnosticScore?.value ?? null,
      confidence: row.diagnosticScore?.confidence || "",
    },
  };
}

function followUpEvidenceText(value) {
  if (!value) return "—";
  const pieces = [
    `${value.impressions?.label || "—"} impr.`,
    `${value.views?.label || "—"} vues`,
    `${value.unitsSold?.label || "—"} vente(s)`,
  ];
  const period = value.periodStart && value.periodEnd
    ? ` · ${civilLabel(value.periodStart)} → ${civilLabel(value.periodEnd)}`
    : "";
  return `${pieces.join(" · ")}${period}`;
}

function utcDateLabel(seconds) {
  if (!Number(seconds)) return "date inconnue";
  return new Intl.DateTimeFormat("fr-FR", { dateStyle: "long", timeZone: "Europe/Paris" })
    .format(new Date(Number(seconds) * 1000));
}

function updateFollowUpActionFields() {
  const performed = document.querySelector("#performanceAdviceActionPerformed").checked;
  const type = document.querySelector("#performanceAdviceActionType");
  const actionDate = document.querySelector("#performanceAdviceActionDate");
  type.disabled = !performed;
  actionDate.disabled = !performed;
  if (!performed) actionDate.value = "";
}

function renderAdviceFollowUp(row) {
  const section = document.querySelector("#performanceAdviceFollowUp");
  const followUp = row.performanceFollowUp;
  section.hidden = !followUp;
  if (!followUp) return;
  document.querySelector("#performanceAdviceFollowUpBefore").textContent = followUpEvidenceText(followUp.baselineEvidence);
  document.querySelector("#performanceAdviceFollowUpNow").textContent = followUpEvidenceText(adviceEvidence(row));
  const summary = document.querySelector("#performanceAdviceFollowUpSummary");
  const form = document.querySelector("#performanceAdviceFollowUpForm");
  const statusLine = document.querySelector("#performanceAdviceFollowUpStatus");
  statusLine.className = "form-feedback";
  statusLine.textContent = "";
  form.hidden = followUp.status === "completed" || !followUp.due;
  if (followUp.status === "completed") {
    const labels = {
      improved: "Amélioration observée", neutral: "Aucun effet visible",
      negative: "Résultat négatif", not_measurable: "Résultat non mesurable",
    };
    const result = followUp.result || {};
    const caveat = result.effectIsolable === false
      ? ` · ${result.concurrentChanges?.length || 0} changement(s) concurrent(s) détecté(s)`
      : " · aucun changement concurrent détecté";
    summary.textContent = `${labels[result.outcome] || "Bilan enregistré"}${caveat}.`;
    return;
  }
  if (!followUp.due) {
    summary.textContent = `Bilan disponible à partir du ${utcDateLabel(followUp.dueAt)}.`;
    return;
  }
  summary.textContent = "Comparez les volumes bruts et indiquez ce qui a réellement été fait.";
  document.querySelector("#performanceAdviceActionPerformed").checked = false;
  document.querySelector("#performanceAdviceActionType").value = "price";
  document.querySelector("#performanceAdviceActionDate").value = "";
  document.querySelector("#performanceAdviceActionDate").max = new Date().toISOString().slice(0, 10);
  document.querySelector("#performanceAdviceFollowUpComment").value = "";
  for (const input of document.querySelectorAll('input[name="performanceFollowUpOutcome"]')) input.checked = false;
  updateFollowUpActionFields();
}

function openAdviceDialog(row) {
  const advice = row.performanceAdvice || {};
  const dialog = document.querySelector("#performanceAdviceDialog");
  document.querySelector("#performanceAdviceKind").textContent = `${advice.label || "Conseil"} · ${row.ebayId}`;
  document.querySelector("#performanceAdviceTitle").textContent = row.title || "Conseil de performance";
  document.querySelector("#performanceAdviceText").textContent = advice.summary || "Aucune recommandation disponible.";
  document.querySelector("#performanceAdviceConfidence").textContent = `${confidenceLabel(advice.confidence)} · règles ${advice.ruleVersion || "—"}`;
  const reasons = document.querySelector("#performanceAdviceReasons");
  reasons.replaceChildren(...(advice.reasons || []).map((text) => Object.assign(document.createElement("li"), { textContent: text })));
  const caveats = document.querySelector("#performanceAdviceCaveats");
  caveats.replaceChildren(...(advice.caveats || []).map((text) => Object.assign(document.createElement("li"), { textContent: text })));
  const effectSection = document.querySelector("#performanceAdvicePriceEffect");
  effectSection.hidden = !advice.priceEffect || advice.priceEffect.state === "none";
  document.querySelector("#performanceAdvicePriceEffectText").textContent = priceEffectText(advice.priceEffect);
  adviceFeedbackRow = row;
  setAdviceFeedback(advice.operatorFeedback?.feedback || "");
  const savedReasons = new Set(advice.operatorFeedback?.reasons || []);
  for (const input of document.querySelectorAll("#performanceAdviceFeedbackReasons input")) {
    input.checked = savedReasons.has(input.value);
  }
  document.querySelector("#performanceAdviceActionPlanned").checked = advice.operatorFeedback?.actionPlanned === true;
  document.querySelector("#performanceAdviceComment").value = advice.operatorFeedback?.comment || "";
  const feedbackStatus = document.querySelector("#performanceAdviceFeedbackStatus");
  feedbackStatus.className = "form-feedback";
  feedbackStatus.textContent = advice.operatorFeedback
    ? "Avis déjà enregistré. Vous pouvez le mettre à jour."
    : "";
  renderAdviceFollowUp(row);
  dialog.showModal();
}

function setAdviceFeedback(value) {
  adviceFeedbackValue = value;
  for (const button of document.querySelectorAll("#performanceAdviceFeedbackChoices button")) {
    const selected = button.dataset.feedback === value;
    button.classList.toggle("selected", selected);
    button.setAttribute("aria-pressed", selected ? "true" : "false");
  }
  document.querySelector("#performanceAdviceFeedbackReasons").hidden = !value || value === "useful";
  document.querySelector("#performanceAdviceActionWrap").hidden = value !== "useful";
  if (value !== "useful") document.querySelector("#performanceAdviceActionPlanned").checked = false;
}

async function saveAdviceFeedback() {
  const statusLine = document.querySelector("#performanceAdviceFeedbackStatus");
  const save = document.querySelector("#performanceAdviceFeedbackSave");
  if (!adviceFeedbackRow || !adviceFeedbackValue) {
    statusLine.className = "form-feedback error";
    statusLine.textContent = "Choisissez d’abord votre avis.";
    return;
  }
  const reasons = [...document.querySelectorAll("#performanceAdviceFeedbackReasons input:checked")]
    .map((input) => input.value);
  const recommendation = adviceFeedbackRow.performanceAdvice || {};
  save.disabled = true;
  statusLine.className = "form-feedback";
  statusLine.textContent = "Enregistrement…";
  let response;
  try {
    response = await fetch("/api/shops/performance/feedback", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        shopId,
        ebayId: adviceFeedbackRow.ebayId,
        marketplaceId: adviceFeedbackRow.marketplaceId,
        recommendation,
        feedback: adviceFeedbackValue,
        reasons,
        comment: document.querySelector("#performanceAdviceComment").value.trim(),
        actionPlanned: document.querySelector("#performanceAdviceActionPlanned").checked,
        evidence: adviceEvidence(adviceFeedbackRow),
        requestId: crypto.randomUUID().replaceAll("-", ""),
      }),
    });
  } catch (_error) {
    save.disabled = false;
    statusLine.className = "form-feedback error";
    statusLine.textContent = "Connexion interrompue pendant l’enregistrement.";
    return;
  }
  const payload = await response.json().catch(() => ({}));
  save.disabled = false;
  if (!response.ok) {
    statusLine.className = "form-feedback error";
    statusLine.textContent = payload.error || "Impossible d’enregistrer cet avis.";
    return;
  }
  recommendation.operatorFeedback = {
    feedback: payload.feedback.feedback,
    reasons: payload.feedback.reasons,
    comment: payload.feedback.comment,
    actionPlanned: payload.feedback.actionPlanned,
    followUpDueAt: payload.feedback.followUpDueAt,
    followUpStatus: payload.feedback.followUpStatus,
  };
  adviceFeedbackRow.performanceFollowUp = payload.performanceFollowUp || null;
  renderAdviceFollowUp(adviceFeedbackRow);
  statusLine.className = "form-feedback success";
  statusLine.textContent = payload.feedback.actionPlanned
    ? "Avis enregistré. Un bilan sera proposé dans 14 jours."
    : "Avis enregistré.";
}

async function saveAdviceFollowUp() {
  const row = adviceFeedbackRow;
  const followUp = row?.performanceFollowUp;
  const statusLine = document.querySelector("#performanceAdviceFollowUpStatus");
  const save = document.querySelector("#performanceAdviceFollowUpSave");
  const outcome = document.querySelector('input[name="performanceFollowUpOutcome"]:checked')?.value || "";
  const performed = document.querySelector("#performanceAdviceActionPerformed").checked;
  const actionDate = document.querySelector("#performanceAdviceActionDate").value;
  if (!row || !followUp?.due || !outcome) {
    statusLine.className = "form-feedback error";
    statusLine.textContent = "Choisissez le résultat observé.";
    return;
  }
  if (performed && !actionDate) {
    statusLine.className = "form-feedback error";
    statusLine.textContent = "Indiquez la date réelle de l’action.";
    return;
  }
  save.disabled = true;
  statusLine.className = "form-feedback";
  statusLine.textContent = "Enregistrement du bilan…";
  let response;
  try {
    response = await fetch("/api/shops/performance/follow-up", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        shopId,
        ebayId: row.ebayId,
        marketplaceId: row.marketplaceId,
        initialFeedbackEventId: followUp.initialFeedbackEventId,
        outcome,
        actionPerformed: performed,
        actionType: performed ? document.querySelector("#performanceAdviceActionType").value : "not_performed",
        actionDate,
        comment: document.querySelector("#performanceAdviceFollowUpComment").value.trim(),
        currentEvidence: adviceEvidence(row),
        requestId: crypto.randomUUID().replaceAll("-", ""),
      }),
    });
  } catch (_error) {
    save.disabled = false;
    statusLine.className = "form-feedback error";
    statusLine.textContent = "Connexion interrompue pendant l’enregistrement.";
    return;
  }
  const payload = await response.json().catch(() => ({}));
  save.disabled = false;
  if (!response.ok) {
    statusLine.className = "form-feedback error";
    statusLine.textContent = payload.error || "Impossible d’enregistrer ce bilan.";
    return;
  }
  followUp.status = "completed";
  followUp.result = payload.followUp;
  renderAdviceFollowUp(row);
}

function adviceCell(parent, row) {
  const advice = row.performanceAdvice || {};
  const item = document.createElement("td");
  item.className = "performance-advice-cell";
  const button = document.createElement("button");
  button.type = "button";
  button.className = `performance-advice-button tone-${advice.tone || "muted"}`;
  button.dataset.localAction = "true";
  const label = document.createElement("strong");
  label.textContent = advice.label || "Données insuffisantes";
  const evidence = document.createElement("small");
  evidence.textContent = advice.shortEvidence || "Détail indisponible";
  button.append(label, evidence);
  button.addEventListener("click", () => openAdviceDialog(row));
  item.append(button);
  parent.append(item);
}

function scoreComponentCell(parent, score, componentId) {
  const item = document.createElement("td");
  item.className = "performance-num performance-component-cell";
  const component = ["available", "partial"].includes(score?.state)
    ? (score.components || []).find((part) => part.id === componentId)
    : null;
  if (!component) {
    item.textContent = "—";
  } else {
    const value = document.createElement("strong");
    value.textContent = `${component.score}/100`;
    const raw = document.createElement("small");
    const parsed = Number(component.raw);
    const shown = Number.isFinite(parsed)
      ? new Intl.NumberFormat("fr-FR", { maximumFractionDigits: 2 }).format(parsed)
      : component.raw;
    if (componentId === "visibility") raw.textContent = `${shown} impr./j en stock`;
    else {
      const percent = Number.isFinite(parsed) ? new Intl.NumberFormat("fr-FR", { style: "percent", maximumFractionDigits: 2 }).format(parsed) : shown;
      const smooth = Number(component.smoothed);
      const smoothText = Number.isFinite(smooth) ? new Intl.NumberFormat("fr-FR", { style: "percent", maximumFractionDigits: 2 }).format(smooth) : "—";
      const coverage = componentId === "attractiveness" && Number.isFinite(Number(score.attractivenessCoverage))
        ? ` · couverture ${new Intl.NumberFormat("fr-FR", { style: "percent", maximumFractionDigits: 0 }).format(Number(score.attractivenessCoverage))}`
        : "";
      raw.textContent = `${percent} brut · ${smoothText} lissé${coverage}`;
    }
    item.append(value, raw);
  }
  parent.append(item);
}

function availabilityRateCell(parent, availability) {
  const item = document.createElement("td");
  item.className = "performance-num performance-availability-cell";
  const observed = availability?.state === "observed" && Number.isFinite(Number(availability.value));
  const value = observed ? Number(availability.value) : null;
  const band = !observed ? "missing" : (value < 70 ? "low" : (value < 90 ? "medium" : "high"));
  const mark = document.createElement("span");
  mark.className = `performance-score score-${band}`;
  mark.textContent = availability?.label || "—";
  mark.title = availability?.title || "Taux de disponibilité indisponible.";
  const coverage = document.createElement("small");
  coverage.textContent = observed
    ? `${availability.availableDays}/${availability.knownDays} j dispo`
    : "Historique manquant";
  if (availability?.partial) coverage.textContent += ` · ${availability.knownDays}/${availability.eligibleDays} couverts`;
  if (observed && value < 90) coverage.textContent += " · interprétation prudente";
  item.append(mark, coverage);
  parent.append(item);
}

function priceText(price) {
  const amount = Number(price?.value);
  if (!Number.isFinite(amount)) return "—";
  const shown = amount.toLocaleString("fr-FR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return `${shown} ${price.currency || ""}`.trim();
}

function listingPriceCells(parent, row) {
  const supplier = document.createElement("td");
  supplier.className = "performance-price-cell";
  supplier.textContent = priceText(row.supplierPrice);
  parent.append(supplier);

  const ebay = document.createElement("td");
  ebay.className = "performance-price-cell";
  const amount = document.createElement("strong");
  amount.textContent = row.ebayPriceUnavailable ? "Indisponible" : priceText(row.ebayPrice);
  ebay.append(amount);
  if (row.ebayPriceUnavailable) {
    const previous = document.createElement("small");
    previous.textContent = row.ebayPrice
      ? `${priceText(row.ebayPrice)} · dernier`
      : "prix antérieur inconnu";
    ebay.append(previous);
    parent.append(ebay);
    return;
  }
  const supplierValue = Number(row.supplierPrice?.value);
  const ebayValue = Number(row.ebayPrice?.value);
  const comparable = Number.isFinite(supplierValue) && supplierValue > 0 && Number.isFinite(ebayValue);
  if (comparable) {
    const detail = document.createElement("small");
    const difference = Math.abs(ebayValue - supplierValue).toLocaleString(
      "fr-FR", { minimumFractionDigits: 2, maximumFractionDigits: 2 },
    );
    const multiplier = (ebayValue / supplierValue).toLocaleString(
      "fr-FR", { minimumFractionDigits: 2, maximumFractionDigits: 2 },
    );
    detail.textContent = `Δ ${difference} · ×${multiplier}`;
    ebay.append(detail);
  }
  parent.append(ebay);
}

function appendRow(row) {
  const line = document.createElement("tr");
  const name = document.createElement("td");
  name.className = "performance-listing-cell";
  const listing = document.createElement("a");
  listing.className = "listing-product performance-listing-link";
  listing.href = `/shops/${shopId}/listings?search=${encodeURIComponent(row.ebayId)}&from=performance`;
  listing.title = "Ouvrir cette annonce dans Listings";
  const thumbnail = document.createElement("img");
  thumbnail.className = "listing-thumbnail";
  thumbnail.alt = "";
  thumbnail.loading = "lazy";
  thumbnail.hidden = !row.imageUrl;
  if (row.imageUrl) thumbnail.src = row.imageUrl;
  thumbnail.addEventListener("error", () => { thumbnail.hidden = true; });
  const identity = document.createElement("div");
  const title = document.createElement("strong");
  title.textContent = row.title || "Annonce sans titre";
  const itemId = document.createElement("span");
  itemId.textContent = `Item : ${row.ebayId}`;
  identity.append(title, itemId);
  listing.append(thumbnail, identity);
  const url = ebayItemUrl(row.marketplaceId, row.ebayId);
  const actions = document.createElement("div");
  actions.className = "performance-listing-actions";
  const open = document.createElement("button");
  open.type = "button";
  open.className = "activity-detail-button";
  open.dataset.localAction = "true";
  open.textContent = "Mois";
  open.addEventListener("click", () => openPerformanceMonth(row.ebayId));
  actions.append(open);
  if (url) {
    const link = document.createElement("a");
    link.href = url;
    link.target = "_blank";
    link.rel = "noreferrer";
    link.textContent = "eBay";
    actions.append(link);
  }
  name.append(listing, actions);
  line.append(name);
  const place = document.createElement("td");
  place.textContent = marketplaceLabel(row.marketplaceId);
  line.append(place);
  listingPriceCells(line, row);
  scoreCell(line, row.diagnosticScore);
  adviceCell(line, row);
  availabilityRateCell(line, row.availabilityRate);
  scoreComponentCell(line, row.diagnosticScore, "visibility");
  scoreComponentCell(line, row.diagnosticScore, "attractiveness");
  scoreComponentCell(line, row.diagnosticScore, "conversion");
  trafficCell(line, row.impressions);
  trafficCell(line, row.totalImpressions, "TOTAL_IMPRESSION_TOTAL : total général affiché par Seller Hub.");
  trafficCell(line, row.views);
  cell(line, row.unitsSold?.label || "—", row.unitsSold?.state, "Unités commandées, journée UTC. Un remboursement ultérieur ne retire pas cette quantité.");
  cell(line, row.unitsNet?.label || "—", row.unitsNet?.state, "Unités encore comptées après une annulation, ou après une quantité remboursée explicitement indiquée. Un remboursement uniquement monétaire ne réduit pas cette quantité. Journée UTC.").dataset.group = "detail";
  cell(line, row.sellingFee?.label || "Manquant", row.sellingFee?.state || "missing", row.sellingFee?.title || "Frais de vente eBay observés. Une absence n’est pas zéro.").dataset.group = "detail";
  cell(line, row.unitsCancelled?.label || "Manquant", row.unitsCancelled?.state || "missing", row.unitsCancelled?.title || "Annulations séparées des remboursements. Une absence n’est pas zéro.").dataset.group = "detail";
  cell(line, row.unitsRefunded?.label || "Manquant", row.unitsRefunded?.state || "missing", row.unitsRefunded?.title || "Unités remboursées manquantes tant que la collecte n’est pas validée.").dataset.group = "detail";
  cell(line, row.refundAmount?.label || "Manquant", row.refundAmount?.state || "missing", row.refundAmount?.title || "Montant remboursé manquant. Une absence n’est pas un zéro.").dataset.group = "detail";
  cell(line, row.clickRate?.label || "—", row.clickRate?.state, row.clickRate?.title || CLICK_RATIO_TITLE).dataset.group = "detail";
  cell(line, row.conversionRate?.label || "—", row.conversionRate?.state, row.conversionRate?.title || "Unités vendues / vues. Non comparable tant que les ventes sont en journée UTC et les vues sur une autre fenêtre. Une commande peut contenir plusieurs unités.").dataset.group = "detail";
  rows.append(line);
}

const performanceCollator = new Intl.Collator("fr", { numeric: true, sensitivity: "base" });

function observedNumber(metric) {
  if (!metric || metric.state !== "observed") return null;
  const value = Number(String(metric.label ?? "").replace(/\s/g, "").replace(",", ".").replace("%", ""));
  return Number.isFinite(value) ? value : null;
}

function performanceSortValue(row, key) {
  if (["title", "ebayId", "marketplaceId"].includes(key)) return String(row[key] || "");
  if (key === "diagnosticScore") {
    return ["available", "partial"].includes(row.diagnosticScore?.state)
      ? Number(row.diagnosticScore.value)
      : null;
  }
  if (["visibility", "attractiveness", "conversion"].includes(key)) {
    const component = (row.diagnosticScore?.components || []).find((item) => item.id === key);
    return component ? Number(component.score) : null;
  }
  if (key === "availabilityRate") {
    return row.availabilityRate?.state === "observed" ? Number(row.availabilityRate.value) : null;
  }
  if (["supplierPrice", "ebayPrice"].includes(key)) {
    const value = Number(row[key]?.value);
    return Number.isFinite(value) ? value : null;
  }
  if (key === "advicePriority") {
    const advice = row.performanceAdvice || {};
    const confidence = { high: 3, medium: 2, low: 1, none: 0 }[advice.confidence] || 0;
    const group = { price: 4, listing: 3, visibility: 2, watch: 1, insufficient: 0 }[advice.group] || 0;
    return (advice.actionable === true ? 100 : 0) + confidence * 10 + group;
  }
  if (key === "adviceConfidence") {
    return { high: 3, medium: 2, low: 1, none: 0 }[row.performanceAdvice?.confidence] || 0;
  }
  if (key === "adviceType") {
    return { price: 1, listing: 2, visibility: 3, watch: 4, insufficient: 5 }[row.performanceAdvice?.group] || 6;
  }
  return observedNumber(row[key]);
}

function sortedLoadedRows() {
  if (!sortBy) return [...loadedRows];
  return loadedRows.map((row, index) => ({ row, index, value: performanceSortValue(row, sortBy) }))
    .sort((left, right) => {
      const leftMissing = left.value === null || left.value === undefined || Number.isNaN(left.value);
      const rightMissing = right.value === null || right.value === undefined || Number.isNaN(right.value);
      if (leftMissing !== rightMissing) return leftMissing ? 1 : -1;
      if (leftMissing) return left.index - right.index;
      const comparison = typeof left.value === "string"
        ? performanceCollator.compare(left.value, right.value)
        : left.value - right.value;
      if (comparison) return sortDirection === "desc" ? -comparison : comparison;
      return left.index - right.index;
    })
    .map((item) => item.row);
}

function renderLoadedRows() {
  rows.replaceChildren();
  sectionMarket = "";
  for (const row of sortedLoadedRows()) {
    if (!chosenMarketplace && row.marketplaceId !== sectionMarket) {
      sectionMarket = row.marketplaceId;
      const card = loadedCards.find((item) => item.marketplaceId === row.marketplaceId);
      const section = document.createElement("tr");
      section.className = "performance-market-section";
      const heading = document.createElement("td");
      heading.colSpan = dailyTable?.classList.contains("is-compact") ? 14 : 20;
      const waiting = card?.statusLabel || (card?.status === "ready" ? "Disponible" : "En attente");
      const shownPeriod = currentPeriod?.dayCount > 1
        ? `${civilLabel(currentPeriod.startDay)} → ${civilLabel(currentPeriod.endDay)}`
        : civilLabel(loadedSelectedDay);
      heading.textContent = `${marketplaceLabel(row.marketplaceId)} · ${shownPeriod} · ${card?.timeZone || "fuseau non défini"} · ${card?.period || ""}. ${waiting}. Ventes : journée UTC.`;
      section.append(heading);
      rows.append(section);
    }
    appendRow(row);
  }
}

function reconciliationText(title, side) {
  if (!side || side.stored === false) return `${title} : non enregistré séparément.`;
  if (side.quality === "missing") return `${title} : absence. Une absence n’est pas un zéro.`;
  if (side.quality === "observed") {
    const when = side.observedAt ? ` · relevé ${side.observedAt}` : "";
    return `${title} : ${side.value} · ${side.source || "source inconnue"}${when}`;
  }
  return `${title} : indisponible.`;
}

function attachReconciliation(item, metric) {
  const detail = metric?.reconciliation;
  if (!detail) return;
  const box = document.createElement("details");
  box.className = "performance-reconciliation";
  const summary = document.createElement("summary");
  summary.textContent = detail.label || "Détail de provenance";
  const previous = document.createElement("p");
  previous.textContent = reconciliationText("Ancienne observation", detail.previous);
  const fresh = document.createElement("p");
  fresh.textContent = reconciliationText("Rapport final", detail.fresh);
  box.append(summary, previous, fresh);
  item.append(box);
}

function trafficCell(parent, metric, fallbackTitle) {
  const item = cell(parent, metric?.label || "—", metric?.state, metric?.title || fallbackTitle || "");
  if (metric?.quality === "unconfirmed") item.querySelector("span")?.classList.add("unconfirmed");
  applyWarning(item, metric);
  attachReconciliation(item, metric);
  return item;
}

function headerCell(label, title, marker, span, group) {
  const header = document.createElement("th");
  if (marker) header.dataset.rate = marker;
  if (span) header.rowSpan = span;
  if (group) header.dataset.group = group;
  header.textContent = label;
  if (title) header.title = title;
  return header;
}

function makeSortable(header, key) {
  const label = header.textContent;
  header.replaceChildren();
  const button = document.createElement("button");
  button.type = "button";
  button.className = "performance-sort-button";
  if (sortBy === key) button.classList.add("is-active");
  button.textContent = `${label}${sortBy === key ? (sortDirection === "asc" ? " ↑" : " ↓") : ""}`;
  header.setAttribute("aria-sort", sortBy === key ? (sortDirection === "asc" ? "ascending" : "descending") : "none");
  button.setAttribute("aria-label", `Trier par ${label}`);
  button.addEventListener("click", () => {
    sortDirection = sortBy === key && sortDirection === "asc" ? "desc" : "asc";
    sortBy = key;
    if (adviceSort) {
      const selected = `${sortBy}:${sortDirection}`;
      adviceSort.value = [...adviceSort.options].some((option) => option.value === selected) ? selected : "";
    }
    ensureDailyRateColumns();
    renderLoadedRows();
    rememberPerformance("day");
  });
  header.append(button);
  return header;
}

function ensureDailyRateColumns() {
  const head = rows.closest("table")?.tHead;
  if (!head) return;
  head.replaceChildren();
  const top = document.createElement("tr");
  const sub = document.createElement("tr");
  const leading = [
    ["", "Annonce", "", "", "title"],
    ["", "Marketplace", "", "", "marketplaceId"],
    ["", "Prix fournisseur", "Dernier prix fournisseur connu.", "", "supplierPrice"],
    ["", "Prix eBay", "Prix courant ; si indisponible, dernier prix commercial connu.", "", "ebayPrice"],
    ["", "Score", "Score relatif à la cohorte. Il peut être partiel V + C lorsque les sources de vues nécessaires à A ne sont pas collectées.", "", "diagnosticScore"],
    ["", "Conseil", "Recommandation prudente calculée à partir des données déjà collectées. Cliquer pour les critères et limites.", "", ""],
    ["", "Dispo période", "Jours où le fournisseur était disponible en fin de journée UTC, rapportés aux jours connus et éligibles de la période.", "", "availabilityRate"],
    ["", "Visibilité", "Percentile des impressions internes par jour fournisseur confirmé en stock.", "", "visibility"],
    ["", "Attractivité", "Taux de clic interne lissé. Indisponible tant que les sources de vues ne sont pas collectées.", "", "attractiveness"],
    ["", "Conversion", "Transactions Fulfillment non annulées / vues totales, avec lissage bayésien.", "", "conversion"],
    ["impressions", "Impr. recherche + boutique", "LISTING_IMPRESSION_TOTAL : affichages sur la page de résultats de recherche, plus affichages dans la boutique du vendeur. Cette valeur sert au score de visibilité.", "", "impressions"],
    ["total-impressions", "Impressions totales eBay", "TOTAL_IMPRESSION_TOTAL : total général affiché par Seller Hub.", "", "totalImpressions"],
    ["listing-views", "Vues", "LISTING_VIEWS_TOTAL : nombre total de vues de la page annonce, toutes origines.", "", "views"],
    ["ordered", "Unités commandées", "Quantité commandée sur la journée UTC. Elle reste visible si la commande est remboursée plus tard.", "", "unitsSold"],
    ["net", "Unités nettes", "Quantité encore comptée après une annulation, ou après une quantité remboursée explicitement indiquée. Un remboursement uniquement monétaire ne réduit pas cette quantité. Journée UTC.", "detail", "unitsNet"],
    ["fees", "Frais de vente", "Frais eBay effectivement renvoyés avec la commande. Aucun montant n’est estimé.", "detail", "sellingFee"],
    ["cancelled", "Unités annulées", "Annulations de la journée UTC de commande. Une commande annulée n’est pas comptée comme remboursée.", "detail", "unitsCancelled"],
  ];
  for (const [marker, label, title, group, sortKey] of leading) {
    const header = headerCell(label, title, marker, 2, group);
    top.append(sortKey ? makeSortable(header, sortKey) : header);
  }
  const group = headerCell("Remboursements", "Rattachés à la date de vente par défaut. Montant manquant tant que la collecte n’est pas validée. Les devises ne sont pas additionnées dans Toutes.", "", 0);
  group.dataset.group = "detail";
  group.colSpan = 2;
  top.append(group);
  top.append(makeSortable(headerCell(CLICK_RATIO_LABEL, CLICK_RATIO_TITLE, "views", 2, "detail"), "clickRate"));
  top.append(makeSortable(headerCell("Taux de conversion", "Unités commandées par vue. Non comparable tant que les ventes restent en journée UTC et les vues sur une autre fenêtre. Une commande peut contenir plusieurs unités.", "conversion", 2, "detail"), "conversionRate"));
  sub.append(makeSortable(headerCell("Unités remboursées", "Quantités remboursées connues. Un remboursement partiel en argent ne réduit pas cette quantité. Manquant si aucun montant fiable n’est collecté.", "refunded-units", 0, "detail"), "unitsRefunded"));
  sub.append(makeSortable(headerCell("Montant remboursé", "Somme des remboursements attribués aux ventes de la journée. Manquant si aucun montant fiable. Pas un zéro.", "refunded-amount", 0, "detail"), "refundAmount"));
  head.append(top, sub);
}

function refundAttachmentValue() {
  return "sale";
}

function lockRefundDateOption(control, available) {
  if (!control) return;
  let option = [...control.options].find((item) => item.value === "refund");
  if (!option) {
    option = new Option("", "refund");
    control.append(option);
  }
  option.disabled = available !== true;
  option.textContent = option.disabled
    ? "Par date de remboursement — disponible après synchronisation des remboursements"
    : "Par date de remboursement";
  if (option.disabled) control.value = "sale";
}

function ensureRefundAttachment() {
  let control = document.querySelector("#performanceRefundAttachment");
  if (!control) {
    const tools = document.querySelector(".performance-tools");
    if (!tools) return null;
    const wrap = document.createElement("div");
    wrap.className = "performance-day";
    const label = document.createElement("label");
    label.htmlFor = "performanceRefundAttachment";
    label.textContent = "Rattachement des remboursements";
    control = document.createElement("select");
    control.id = "performanceRefundAttachment";
    control.setAttribute("aria-label", "Rattachement des remboursements");
    control.append(new Option("Par date de vente", "sale"));
    wrap.append(label, control);
    tools.append(wrap);
  }
  lockRefundDateOption(control, false);
  if (!control.dataset.bound) {
    control.dataset.bound = "true";
    control.addEventListener("change", () => loadPerformance(true));
  }
  return control;
}

function ensureCoverage() {
  if (coverage) return coverage;
  coverage = document.createElement("p");
  coverage.id = "performanceCoverage";
  coverage.className = "muted-copy";
  const locale = document.querySelector("#performanceLocale");
  if (locale) locale.after(coverage);
  return coverage;
}

function renderSummary(payload) {
  const cards = payload.summary || [];
  ensureCoverage();
  const selected = payload.day || "";
  const period = payload.period || { startDay: selected, endDay: selected, dayCount: selected ? 1 : 0 };
  const aggregate = payload.aggregate;
  summary.replaceChildren();
  marketplace.replaceChildren(new Option("Toutes", ""));
  const all = document.createElement("button");
  all.type = "button";
  all.className = `aspect-marketplace-card${chosenMarketplace ? "" : " selected"}`;
  all.dataset.localAction = "true";
  const allLabel = document.createElement("strong");
  allLabel.textContent = "Toutes";
  const allValue = document.createElement("span");
  const summed = aggregate
    ? `Impr. ${aggregate.impressions ?? "—"} · vues ${aggregate.views ?? "—"} · ventes UTC ${aggregate.unitsSold ?? "—"}`
    : "Aucune marketplace";
  allValue.textContent = aggregate?.coverageLabel ? `${aggregate.coverageLabel} · ${summed}` : summed;
  all.append(allLabel, allValue);
  all.addEventListener("click", () => {
    chosenMarketplace = "";
    loadPerformance(true);
  });
  summary.append(all);
  for (const card of cards) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `aspect-marketplace-card${card.marketplaceId === chosenMarketplace ? " selected" : ""}`;
    button.dataset.localAction = "true";
    const label = document.createElement("strong");
    label.textContent = `${marketplaceLabel(card.marketplaceId)}${card.activeListings ? "" : " · historique"}`;
    const value = document.createElement("span");
    const traffic = card.statusLabel === "Divergence historique"
      ? "divergence historique, journée non validée"
      : (card.mixedProvenance
        ? "provenance mixte, journée non validée"
        : `impr. ${card.impressions ?? "—"}`);
    value.textContent = `${card.timeZone} · ${card.coverageLabel || card.statusLabel} · ${traffic} · ${card.views ?? "—"} vues · ${card.unitsSold ?? "—"} ventes`;
    button.append(label, value);
    button.addEventListener("click", () => {
      chosenMarketplace = card.marketplaceId;
      loadPerformance(true);
    });
    summary.append(button);
    marketplace.append(new Option(marketplaceLabel(card.marketplaceId), card.marketplaceId));
  }
  if ([...marketplace.options].some((option) => option.value === chosenMarketplace)) {
    marketplace.value = chosenMarketplace;
  }
  const current = cards.find((card) => card.marketplaceId === chosenMarketplace);
  const locale = localeLine();
  if (current) {
    coverage.textContent = current.statusLabel === "Divergence historique" || current.statusLabel === "Validé"
      ? current.statusLabel
      : (current.mixedProvenance
        ? "Provenance mixte"
        : (current.coveragePartial ? "Partiel" : (current.status === "ready" ? "Disponible" : "En attente")));
    coverage.classList.toggle("partial", current.status !== "ready" || Boolean(current.coveragePartial));
    locale.textContent = period.dayCount > 1
      ? `${civilLabel(period.startDay)} → ${civilLabel(period.endDay)} · ${current.timeZone} · ${current.coverageLabel || current.statusLabel}. Totaux calculés sur les jours observés uniquement.`
      : `Fuseau : ${current.timeZone}. Impressions recherche + boutique et vues : journée civile du ${civilLabel(selected)}, ${current.period}. Ventes : journée UTC, pas la même période. ${current.coverageLabel || current.statusLabel}.`;
  } else {
    coverage.textContent = aggregate?.partial ? "Partiel" : "Agrégé";
    coverage.classList.toggle("partial", Boolean(aggregate?.partial));
    const reasons = [];
    if (aggregate?.marketsPending) reasons.push("une journée locale n’est pas terminée ou son rapport n’est pas validé");
    if (aggregate?.coveragePartial) reasons.push("des annonces n’ont pas d’impression observée");
    const waiting = reasons.length ? ` Total partiel : ${reasons.join(" ; ")}.` : "";
    locale.textContent = `${aggregate?.label || ""}${waiting}`;
  }
  if (payload.refunds?.label) {
    locale.title = payload.refunds.label;
    locale.textContent = `${locale.textContent} Remboursements rattachés à la vente.`;
  }
  lockRefundDateOption(document.querySelector("#performanceRefundAttachment"), payload.refunds?.refundDateAttachment === true);
}

function renderAdviceSummary(payload) {
  if (!adviceSummary) return;
  const data = payload.adviceSummary || {};
  const counts = data.groups || {};
  const choices = [
    ["", "Tous", Number(data.total || 0)],
    ["price", "Prix", Number(counts.price || 0)],
    ["listing", "Fiche", Number(counts.listing || 0)],
    ["visibility", "Visibilité", Number(counts.visibility || 0)],
    ["watch", "À surveiller", Number(counts.watch || 0)],
  ];
  adviceSummary.replaceChildren();
  const intro = document.createElement("div");
  intro.className = "performance-advice-intro";
  const title = document.createElement("strong");
  title.textContent = `${Number(data.actionable || 0)} piste(s) à examiner`;
  const note = document.createElement("small");
  note.textContent = "Signaux observés, sans modification automatique";
  intro.append(title, note);
  adviceSummary.append(intro);
  const filters = document.createElement("div");
  filters.className = "performance-advice-filters";
  for (const [value, label, count] of choices) {
    if (value && count === 0) continue;
    const button = document.createElement("button");
    button.type = "button";
    button.dataset.localAction = "true";
    button.className = `performance-advice-filter${adviceGroup === value ? " selected" : ""}`;
    button.textContent = `${label} ${count}`;
    button.addEventListener("click", () => {
      adviceGroup = value;
      if (adviceType) adviceType.value = value;
      loadPerformance(true);
    });
    filters.append(button);
  }
  adviceSummary.append(filters);
  adviceSummary.hidden = false;
}

async function loadPerformance(reset, forceRefresh = false) {
  if (performanceLoading) return;
  const period = selectedPeriod();
  const periodError = periodValidationMessage(period);
  if (periodError) {
    status.textContent = periodError;
    return;
  }
  performanceLoading = true;
  if (reset) {
    requestSortBy = sortBy;
    requestSortDirection = sortDirection;
    offset = 0;
    loaded = 0;
    sectionMarket = "";
    loadedRows = [];
    loadedCards = [];
    loadedSelectedDay = "";
    rows.replaceChildren();
    const scroller = dailyTable?.closest(".table-scroll");
    if (scroller) {
      scroller.scrollLeft = 0;
      scroller.scrollTop = 0;
    }
  }
  refresh.disabled = true;
  more.disabled = true;
  more.hidden = true;
  status.textContent = "Chargement des métriques…";
  let response;
  try {
    response = await fetch("/api/shops/performance", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        shopId,
        startDay: period.startDay,
        endDay: period.endDay,
        marketplaceId: chosenMarketplace,
        search: search.value.trim(),
        refundAttachment: refundAttachmentValue(),
        sortBy: requestSortBy,
        sortDirection: requestSortDirection,
        adviceGroup,
        forceRefresh,
        limit: PERFORMANCE_PAGE_SIZE,
        offset,
      }),
    });
  } catch (_error) {
    performanceLoading = false;
    refresh.disabled = false;
    more.disabled = false;
    status.textContent = "Connexion interrompue pendant le chargement.";
    return;
  }
  if (response.status === 401) { performanceLoading = false; window.location.replace("/login"); return; }
  const payload = await response.json().catch(() => ({}));
  performanceLoading = false;
  refresh.disabled = false;
  more.disabled = false;
  if (!response.ok) {
    status.textContent = payload.error || "Impossible de charger la performance.";
    return;
  }
  const available = payload.days || [];
  const selected = payload.day || "";
  currentPeriod = payload.period || { startDay: selected, endDay: selected, dayCount: selected ? 1 : 0 };
  if (reset) ensureDailyRateColumns();
  if (currentPeriod.startDay) startMonth.value = currentPeriod.startDay.slice(0, 7);
  if (currentPeriod.endDay) endMonth.value = currentPeriod.endDay.slice(0, 7);
  if (reset) {
    renderSummary(payload);
    renderAdviceSummary(payload);
  }
  const page = payload.rows || [];
  const cards = payload.summary || [];
  loadedRows.push(...page);
  loadedCards = cards;
  loadedSelectedDay = selected;
  renderLoadedRows();
  loaded = loadedRows.length;
  const total = payload.pagination?.total || 0;
  empty.hidden = total !== 0 || available.length !== 0;
  filterCount.textContent = available.length ? `${loaded} sur ${total} annonce(s)` : "";
  more.hidden = !payload.pagination?.hasMore;
  offset = payload.pagination ? payload.pagination.offset + page.length : loaded;
  const place = chosenMarketplace ? marketplaceLabel(chosenMarketplace) : "Toutes les marketplaces";
  const statusPeriod = currentPeriod?.dayCount > 1
    ? `${civilLabel(currentPeriod.startDay)} → ${civilLabel(currentPeriod.endDay)}`
    : civilLabel(selected);
  status.textContent = selected ? `${statusPeriod} · ${place} · ${shopLabel}` : `Aucune journée enregistrée · ${shopLabel}`;
  savePerformancePeriod();
  if (!sheet.hidden) rememberPerformance("month");
  else rememberPerformance("day");
}

function shiftMonth(value, delta) {
  const [year, month] = value.split("-").map(Number);
  const cursor = new Date(Date.UTC(year, month - 1 + delta, 1));
  return `${cursor.getUTCFullYear()}-${String(cursor.getUTCMonth() + 1).padStart(2, "0")}`;
}

function weekdayCell(parent, weekday) {
  const holiday = weekday?.holiday || "";
  const kind = holiday ? "weekday holiday" : (weekday?.weekend ? "weekday weekend" : "weekday");
  cell(parent, weekday?.label || "—", kind, holiday);
}

function metricCell(parent, metric, group, currency) {
  const text = metric?.state === "observed" && currency ? `${metric.label} ${currency}` : (metric?.label || "—");
  const item = cell(parent, text, metric?.state || "missing", metric?.title || "");
  if (group) item.dataset.group = group;
  if (metric?.quality === "unconfirmed") item.querySelector("span")?.classList.add("unconfirmed");
  applyWarning(item, metric);
  attachReconciliation(item, metric);
  return item;
}

function refundHistoryCell(parent, metric) {
  const item = document.createElement("td");
  const detail = document.createElement("details");
  detail.className = "performance-refund-history";
  const summary = document.createElement("summary");
  summary.className = `performance-quality ${metric?.state || "missing"}`;
  summary.textContent = metric?.label || "Manquant";
  if (metric?.title) summary.title = metric.title;
  const note = document.createElement("p");
  note.textContent = "Historique des opérations non disponible : les événements de remboursement ne sont pas encore validés.";
  detail.append(summary, note);
  item.append(detail);
  item.classList.add("performance-num");
  item.dataset.group = "refunds";
  parent.append(item);
}

const foldedGroups = { refunds: false, product: false };

function foldButton(group) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "performance-fold";
  button.dataset.localAction = "true";
  button.textContent = foldedGroups[group] ? "Déplier" : "Replier";
  button.addEventListener("click", () => {
    foldedGroups[group] = !foldedGroups[group];
    const table = sheetRows.closest("table");
    table.classList.toggle(`hide-${group}`, foldedGroups[group]);
    const header = table.querySelector(`thead th[data-fold="${group}"]`);
    if (header) header.colSpan = foldedGroups[group] ? 1 : 3;
    button.textContent = foldedGroups[group] ? "Déplier" : "Replier";
  });
  return button;
}

function ensureMonthColumns() {
  const head = sheetRows.closest("table")?.tHead;
  if (!head) return;
  const table = head.closest("table");
  table.classList.add("performance-sheet-table");
  table.classList.toggle("hide-refunds", foldedGroups.refunds);
  table.classList.toggle("hide-product", foldedGroups.product);
  head.replaceChildren();
  const top = document.createElement("tr");
  const sub = document.createElement("tr");
  top.append(headerCell("Jour", "Date demandée et stockée. Les impressions suivent la journée civile du fuseau marketplace. Les ventes et la dépense pub restent une journée UTC.", "", 2));
  top.append(headerCell("Jour Semaine", "Jour de la semaine de la date stockée : L, M, Me, J, V, S, D. Gras le week-end. Gras et couleur un jour férié national de la marketplace.", "", 2));
  const traffic = headerCell("Trafic · journée locale", "LISTING_IMPRESSION_TOTAL, TOTAL_IMPRESSION_TOTAL et LISTING_VIEWS_TOTAL. Les deux mesures d’impressions restent séparées.", "", 0);
  traffic.colSpan = 3;
  top.append(traffic);
  const sales = headerCell("Ventes · journée UTC", "Journée UTC. Ce n’est pas la journée civile des impressions.", "", 0);
  sales.colSpan = 4;
  top.append(sales);
  const refunds = headerCell("Remboursements", "Remboursements rattachés à la date de vente. La source financière n’est pas synchronisée : ce n’est pas un zéro.", "", 0);
  refunds.dataset.fold = "refunds";
  refunds.colSpan = foldedGroups.refunds ? 1 : 3;
  refunds.append(document.createTextNode(" "), foldButton("refunds"));
  top.append(refunds);
  const price = headerCell("Prix et publicité", "", "", 0);
  price.colSpan = 4;
  top.append(price);
  const product = headerCell("Produit et fournisseur", "", "", 0);
  product.dataset.fold = "product";
  product.colSpan = foldedGroups.product ? 1 : 3;
  product.append(document.createTextNode(" "), foldButton("product"));
  top.append(product);
  const ratios = headerCell("Ratios", "Mêmes règles que le tableau du jour. Le taux de conversion reste non comparable tant que les ventes sont en journée UTC.", "", 0);
  ratios.colSpan = 2;
  top.append(ratios);
  const second = [
    ["Rech. + boutique", "LISTING_IMPRESSION_TOTAL : page de résultats de recherche et boutique du vendeur.", ""],
    ["Impr. totales", "TOTAL_IMPRESSION_TOTAL : total général du Seller Hub. Il ne remplace pas les impressions recherche + boutique.", ""],
    ["Vues", "LISTING_VIEWS_TOTAL : vues de la page annonce, toutes origines.", ""],
    ["Unités commandées", "Quantité commandée sur la journée UTC. Elle reste visible après annulation ou remboursement.", ""],
    ["Unités nettes", "Quantité encore comptée après une annulation, ou après une quantité remboursée explicitement indiquée. Un remboursement uniquement monétaire ne réduit pas cette quantité.", ""],
    ["Montant", "Chiffre d’affaires brut de la journée UTC. Il n’est pas effacé par un remboursement.", ""],
    ["Frais de vente", "Frais de vente eBay constatés. Ce n’est pas la dépense publicitaire. Non collecté tant qu’aucune source complète n’est validée.", ""],
    ["Unités remboursées", "Quantités remboursées connues. Un remboursement monétaire sans quantité retournée ne crée pas de quantité.", "refunds"],
    ["Montant remboursé", "Montant remboursé rattaché à la vente d’origine. Remboursements non synchronisés tant que la source financière n’est pas validée.", "refunds"],
    ["Dernier remboursement", "Date réelle du dernier remboursement lorsqu’elle est connue. Vide tant que les événements financiers ne sont pas validés.", "refunds"],
    ["Prix", "Prix observé, ou valeur reconstituée depuis la dernière observation fiable.", ""],
    ["Stock", "Stock observé, ou valeur reconstituée depuis la dernière observation fiable.", ""],
    ["CPS", "Taux observé sur l’annonce. Une répétition sans nouveau relevé n’est pas une observation.", ""],
    ["Dépense pub", "Dépense publicitaire d’un rapport Marketing valide, journée UTC. Non collecté, en attente ou en erreur selon la tâche réelle.", ""],
    ["Titre", "Titre eBay observé. Le détail d’une modification est dans la chronologie.", "product"],
    ["Dispo", "Disponibilité observée, ou valeur reconstituée depuis la dernière observation fiable.", "product"],
    ["Coût", "Coût fournisseur observé, ou valeur reconstituée depuis la dernière observation fiable.", "product"],
    [CLICK_RATIO_LABEL, CLICK_RATIO_TITLE, ""],
    ["Taux de conversion", "Unités commandées / vues. Non comparable tant que les ventes sont en journée UTC et les vues sur une autre fenêtre.", ""],
  ];
  for (const [label, title, group] of second) sub.append(headerCell(label, title, "", 0, group));
  head.append(top, sub);
}

function refundSyncLine() {
  let line = document.querySelector("#performanceRefundSync");
  if (!line) {
    line = document.createElement("p");
    line.id = "performanceRefundSync";
    line.className = "muted-copy";
    sheetCoverage.before(line);
  }
  return line;
}

function isFirstObservation(metric) {
  return metric?.state === "observed" && metric.change === "Première observation";
}

function historyText(metric, currency) {
  if (!metric) return "—";
  if (metric.state !== "observed") return metric.label || "—";
  const money = currency && metric.label ? `${metric.label} ${currency}` : metric.label;
  if (metric.change !== "Modifié") return money;
  const arrow = metric.direction === "down" ? " ↓" : metric.direction === "up" ? " ↑" : "";
  return `${money}${arrow} · Modifié`;
}

function historyClass(metric) {
  if (isFirstObservation(metric)) return "observed first";
  if (metric?.carried || metric?.quality === "reconstructed") return "observed reconstructed";
  if (metric?.change === "Modifié") return "observed changed";
  return metric?.state || "missing";
}

function historyTitle(metric) {
  if (isFirstObservation(metric)) return "Première observation";
  if (metric?.carried || metric?.quality === "reconstructed") return metric.title || "Historique reconstitué. Cette valeur n’est pas une observation de la journée.";
  if (metric?.change === "Modifié") return metric.previous ? `Modifié. Avant ${metric.previous}.` : "Modifié";
  if (metric?.change === "Inchangé") return "Inchangé par rapport à l’observation précédente. La valeur a été enregistrée ce jour-là.";
  return metric?.title || "";
}

const MONTH_EXPORT_STATES = {
  observed: "observé",
  missing: "manquant",
  not_collected: "non collecté",
  not_synced: "non synchronisé",
  not_applicable: "non applicable",
  not_comparable: "non comparable",
  pending: "en attente",
  error: "erreur",
  collected: "collecté",
  to_recover: "à récupérer",
  suspended: "reprise suspendue",
  upcoming: "à venir",
};
const MONTH_EXPORT_QUALITIES = {
  observed: "observé",
  unconfirmed: "hors fuseau confirmé",
  missing: "manquant",
  reconstructed: "reconstitué",
};
const MONTH_EXPORT_METRICS = [
  ["impressions", "Impressions recherche + boutique", false],
  ["totalImpressions", "Impressions totales", false],
  ["views", "Vues", false],
  ["unitsSold", "Unités commandées", false],
  ["unitsNet", "Unités nettes", false],
  ["salesAmount", "Chiffre d’affaires brut", true],
  ["sellingFee", "Frais de vente", true],
  ["unitsRefunded", "Unités remboursées", false],
  ["refundAmount", "Montant remboursé", true],
  ["lastRefund", "Dernier remboursement", false],
  ["salePrice", "Prix", true],
  ["stock", "Stock", false],
  ["adRate", "CPS", false],
  ["adSpend", "Dépense pub", true],
  ["title", "Titre", false],
  ["availability", "Disponibilité", false],
  ["supplierPrice", "Coût fournisseur", true],
  ["clickRate", CLICK_RATIO_LABEL, false],
  ["conversionRate", "Taux de conversion", false],
];
const MONTH_EXPORT_HISTORY = new Set(["salePrice", "stock", "adRate", "title", "availability", "supplierPrice"]);

function csvField(value) {
  const text = value == null ? "" : String(value);
  if (/[;"\n\r]/.test(text)) return `"${text.replaceAll('"', '""')}"`;
  return text;
}

function csvLine(values) {
  return values.map(csvField).join(";");
}

function monthExportButton() {
  return document.querySelector("#performanceMonthExport");
}

function shownExportValue(metric, history, currency) {
  if (!metric) return "";
  if (history) return historyText(metric, currency);
  if (metric.state === "observed" && currency && metric.label) return `${metric.label} ${currency}`;
  return metric.label || "";
}

function exportQuality(metric, history) {
  const parts = [];
  if (history && metric?.change) parts.push(metric.change);
  if (history && metric?.carried) parts.push("reconduit");
  if (metric?.quality) parts.push(MONTH_EXPORT_QUALITIES[metric.quality] || metric.quality);
  return parts.join(" · ");
}

function exportMetricCells(metric, history, currency) {
  return [
    shownExportValue(metric, history, currency),
    MONTH_EXPORT_STATES[metric?.state] || metric?.state || "",
    exportQuality(metric, history),
    metric?.source || "",
    history ? historyTitle(metric) : (metric?.title || ""),
  ];
}

function performanceMonthCsv(payload) {
  const listing = payload?.listing || {};
  const currency = listing.currency || "";
  const zone = listing.timeZone || "";
  const rows = [
    csvLine(["Champ", "Valeur"]),
    csvLine(["Annonce", listing.title || ""]),
    csvLine(["Identifiant eBay", listing.ebayId || ""]),
    csvLine(["Marketplace", marketplaceLabel(listing.marketplaceId)]),
    csvLine(["Période", `${payload?.period?.startDay || ""} → ${payload?.period?.endDay || ""}`]),
    csvLine(["Devise", currency]),
    csvLine(["Fuseau du trafic", zone]),
    csvLine(["Fenêtre des ventes, frais et dépense pub", "UTC"]),
    csvLine(["Couverture", payload?.coverage || ""]),
    csvLine(["Note", "Une valeur Manquant, Non collecté, Non applicable ou Non comparable n’est pas un zéro. Vues / rech. + boutique est un ratio interne : vues divisées par les impressions recherche + boutique. Ce n’est pas le CTR eBay."]),
    "",
  ];
  const group = ["", "", "", ""];
  const detail = ["Jour", "Jour semaine", "Férié", "Statut journée"];
  for (const [, label] of MONTH_EXPORT_METRICS) {
    group.push(label, "", "", "", "");
    detail.push("Valeur", "État", "Qualité", "Source", "Note");
  }
  rows.push(csvLine(group), csvLine(detail));
  for (const row of payload?.rows || []) {
    const line = [
      row.day || "",
      row.weekday?.label || "",
      row.weekday?.holiday || "",
      row.statusLabel || "",
    ];
    for (const [key, , money] of MONTH_EXPORT_METRICS) {
      const metric = key === "conversionRate" ? (row.conversionRate || row.conversion) : row[key];
      line.push(...exportMetricCells(metric, MONTH_EXPORT_HISTORY.has(key), money ? currency : ""));
    }
    rows.push(csvLine(line));
  }
  rows.push("", csvLine(["Totaux observés", "Valeur"]));
  const totalNames = [
    ["impressions", "Impressions recherche + boutique"],
    ["total_impressions", "Impressions totales"],
    ["views", "Vues"],
    ["units_sold", "Unités commandées"],
    ["sales_amount", "Chiffre d’affaires brut"],
  ];
  for (const [key, label] of totalNames) {
    const item = payload?.coverageByMetric?.[key] || {};
    const amount = payload?.totals?.[key];
    rows.push(csvLine([label, item.observed ? (amount ?? "") : ""]));
  }
  rows.push("", csvLine(["Couverture", "Jours observés", "Hors fuseau confirmé", "Jours écoulés"]));
  for (const [key, label] of totalNames) {
    const item = payload?.coverageByMetric?.[key] || {};
    rows.push(csvLine([label, item.observed || 0, item.unconfirmed || 0, item.elapsed || 0]));
  }
  rows.push("", csvLine(["Chronologie", "Champ", "Changement", "Valeur", "Avant", "Source"]));
  for (const change of payload?.changes || []) {
    rows.push(csvLine([
      change.day || "", change.field || "", change.change || "",
      change.value || "", change.previous || "", change.source || "",
    ]));
  }
  if (!payload?.changes?.length) rows.push(csvLine(["Aucune modification observée sur cette période."]));
  return rows.join("\r\n");
}

function downloadCsv(name, text) {
  const file = new Blob([`\uFEFF${text}`], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(file);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  URL.revokeObjectURL(url);
}

function exportPerformanceMonth() {
  if (!monthPayload) {
    status.textContent = "La période n’est pas chargée.";
    return;
  }
  const listing = monthPayload.listing || {};
  const range = monthPayload.period || selectedSheetPeriod();
  const name = `performance-${listing.marketplaceId || "marketplace"}-${listing.ebayId || sheetEbayId}-${range.startDay}_${range.endDay}.csv`;
  downloadCsv(name, performanceMonthCsv(monthPayload));
}

const PERIOD_EXPORT_REQUIRED_METRICS = [
  ["availabilityRate", "Disponibilité sur la période"],
  ["impressions", "Impressions recherche + boutique"],
  ["totalImpressions", "Impressions totales"],
  ["views", "Vues"],
  ["unitsSold", "Unités commandées"],
  ["unitsNet", "Unités nettes"],
];
const PERIOD_EXPORT_COMPONENTS = [
  ["visibility", "Visibilité"],
  ["attractiveness", "Attractivité"],
  ["conversion", "Conversion"],
];

function scoreComponent(row, componentId) {
  return (row.diagnosticScore?.components || []).find((item) => item.id === componentId) || null;
}

function scoreComponentText(row, componentId) {
  const component = scoreComponent(row, componentId);
  return component ? `${component.score}/100` : "—";
}

function scoreText(row) {
  const score = row.diagnosticScore;
  return ["available", "partial"].includes(score?.state) ? (score.label || `${score.value}/100`) : "—";
}

function ebayPriceText(row) {
  if (!row.ebayPriceUnavailable) return priceText(row.ebayPrice);
  return row.ebayPrice ? `Indisponible · dernier ${priceText(row.ebayPrice)}` : "Indisponible";
}

function metricIsMissing(metric) {
  return !metric || [
    "missing", "not_collected", "not_synced", "pending", "error", "to_recover", "suspended",
  ].includes(metric.state);
}

function metricIsPartial(metric) {
  return Boolean(metric?.partial) && !metricIsMissing(metric);
}

function priceIsMissing(price) {
  return !price || !Number.isFinite(Number(price.value));
}

function performanceDataQuality(row) {
  const missing = [];
  const partial = [];
  if (priceIsMissing(row.supplierPrice)) missing.push("Prix fournisseur");
  if (priceIsMissing(row.ebayPrice)) missing.push(row.ebayPriceUnavailable ? "Dernier prix eBay" : "Prix eBay");
  if (!["available", "partial"].includes(row.diagnosticScore?.state)) missing.push("Score");
  if (row.diagnosticScore?.state === "partial") partial.push("Score global");
  for (const [componentId, label] of PERIOD_EXPORT_COMPONENTS) {
    if (!scoreComponent(row, componentId)) missing.push(label);
  }
  for (const [key, label] of PERIOD_EXPORT_REQUIRED_METRICS) {
    if (metricIsMissing(row[key])) missing.push(label);
    else if (metricIsPartial(row[key])) partial.push(label);
  }
  return {
    missing: [...new Set(missing)],
    partial: [...new Set(partial)],
  };
}

function confirmPartialPerformanceExport(issues, completeness, totalRows) {
  const dialog = document.querySelector("#performanceExportDialog");
  const title = document.querySelector("#performanceExportTitle");
  const summary = document.querySelector("#performanceExportSummary");
  const reasons = document.querySelector("#performanceExportReasons");
  if (!dialog || !title || !summary || !reasons || typeof dialog.showModal !== "function") {
    return Promise.resolve(false);
  }
  const counts = new Map();
  for (const issue of issues) {
    for (const field of issue.missing) {
      const key = `missing:${field}`;
      counts.set(key, (counts.get(key) || 0) + 1);
    }
    for (const field of issue.partial) {
      const key = `partial:${field}`;
      counts.set(key, (counts.get(key) || 0) + 1);
    }
  }
  title.textContent = completeness.missingCells
    ? "Exporter une période incomplète ?"
    : "Exporter avec une couverture partielle ?";
  if (completeness.missingCells && completeness.partialCells) {
    summary.textContent = `${issues.length}/${totalRows} annonce(s) présentent ${completeness.missingCells} valeur(s) absente(s) et ${completeness.partialCells} donnée(s) partielle(s).`;
  } else if (completeness.missingCells) {
    summary.textContent = `${issues.length}/${totalRows} annonce(s) présentent ${completeness.missingCells} valeur(s) principale(s) absente(s).`;
  } else {
    summary.textContent = `${issues.length}/${totalRows} annonce(s) ont ${completeness.partialCells} donnée(s) à couverture partielle, sans valeur principale absente.`;
  }
  reasons.replaceChildren();
  for (const [key, count] of [...counts.entries()].sort((left, right) => right[1] - left[1])) {
    const [kind, label] = key.split(":", 2);
    const item = document.createElement("li");
    const name = document.createElement("span");
    const value = document.createElement("strong");
    name.textContent = `${kind === "missing" ? "Valeur absente" : "Couverture partielle"} · ${label}`;
    value.textContent = `${count} annonce${count > 1 ? "s" : ""}`;
    item.append(name, value);
    reasons.append(item);
  }
  dialog.returnValue = "cancel";
  dialog.showModal();
  return new Promise((resolve) => {
    dialog.addEventListener("close", () => resolve(dialog.returnValue === "export"), { once: true });
  });
}

function performancePeriodCsv(payload, completeness) {
  const period = selectedPeriod();
  const place = chosenMarketplace ? marketplaceLabel(chosenMarketplace) : "Toutes les marketplaces";
  const filtered = (payload?.summary || []).find((card) => card.marketplaceId === chosenMarketplace);
  const filteredCoverage = chosenMarketplace ? (filtered?.coverageLabel || "") : (payload?.aggregate?.coverageLabel || "");
  const rows = [
    csvLine(["Champ", "Valeur"]),
    csvLine(["Début", payload?.period?.startDay || period.startDay || payload?.day || ""]),
    csvLine(["Fin", payload?.period?.endDay || period.endDay || payload?.day || ""]),
    csvLine(["Marketplace", place]),
    csvLine(["Recherche", search.value.trim()]),
    csvLine(["Rattachement des remboursements", "Par date de vente"]),
    csvLine(["Annonces exportées", String((payload?.rows || []).length)]),
    csvLine(["Contrôle des données principales", completeness.missingCells ? "Données manquantes" : (completeness.partialCells ? "Couverture partielle" : "Complet")]),
    csvLine(["Annonces avec données manquantes", String(completeness.missingRows)]),
    csvLine(["Cellules manquantes", String(completeness.missingCells)]),
    csvLine(["Annonces avec couverture partielle", String(completeness.partialRows)]),
    csvLine(["Cellules à couverture partielle", String(completeness.partialCells)]),
    csvLine(["Couverture de la marketplace affichée", filteredCoverage]),
    csvLine(["Couverture toutes marketplaces", payload?.aggregate?.coverageLabel || ""]),
    csvLine(["Note", "Une valeur Manquant, Non collecté, Non applicable ou Non comparable n’est pas un zéro. La couverture toutes marketplaces additionne les annonces actives de chaque marketplace, même quand les lignes sont filtrées. Vues / rech. + boutique est un ratio interne, pas le CTR eBay. Les ventes sont en journée UTC."]),
    "",
    csvLine(["Marketplace", "Fuseau", "Statut", "Annonces actives", "Impressions observées", "Impressions absentes", "Libellé", "Impressions", "Vues", "Unités commandées"]),
  ];
  for (const card of payload?.summary || []) {
    rows.push(csvLine([
      marketplaceLabel(card.marketplaceId),
      card.timeZone || "",
      card.statusLabel || "",
      card.activeListings ?? card.listings ?? "",
      card.impressionsObserved ?? "",
      card.impressionsMissing ?? "",
      card.coverageLabel || "",
      card.impressions ?? "",
      card.views ?? "",
      card.unitsSold ?? "",
    ]));
  }
  rows.push("", csvLine([
    "Identifiant eBay", "Titre", "Image", "Marketplace", "Prix fournisseur", "Prix eBay",
    "Score", "Dispo période", "Visibilité", "Attractivité", "Conversion",
    "Impressions recherche + boutique", "Impressions totales eBay", "Vues",
    "Unités commandées", "Unités nettes", "Frais de vente", "Unités annulées", "Unités remboursées",
    "Montant remboursé", CLICK_RATIO_LABEL, "Taux de conversion", "Données manquantes", "Données partielles",
  ]));
  for (const row of payload?.rows || []) {
    const quality = performanceDataQuality(row);
    rows.push(csvLine([
      row.ebayId || "", row.title || "", row.imageUrl || "", marketplaceLabel(row.marketplaceId),
      priceText(row.supplierPrice), ebayPriceText(row), scoreText(row), row.availabilityRate?.label || "—",
      scoreComponentText(row, "visibility"), scoreComponentText(row, "attractiveness"),
      scoreComponentText(row, "conversion"), row.impressions?.label || "—",
      row.totalImpressions?.label || "—", row.views?.label || "—", row.unitsSold?.label || "—",
      row.unitsNet?.label || "—", row.sellingFee?.label || "—", row.unitsCancelled?.label || "—", row.unitsRefunded?.label || "—",
      row.refundAmount?.label || "—", row.clickRate?.label || "—", row.conversionRate?.label || "—",
      quality.missing.join(" · "), quality.partial.join(" · "),
    ]));
  }
  return rows.join("\r\n");
}

async function exportPerformancePeriod() {
  const button = document.querySelector("#performancePeriodExport");
  if (button) button.disabled = true;
  status.textContent = "Préparation de l’export…";
  const period = selectedPeriod();
  try {
    const collected = [];
    let pageOffset = 0;
    let first = null;
    let total = 0;
    while (true) {
      const response = await fetch("/api/shops/performance", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          shopId,
          startDay: period.startDay,
          endDay: period.endDay,
          marketplaceId: chosenMarketplace,
          search: search.value.trim(),
          refundAttachment: refundAttachmentValue(),
          sortBy: sortBy || "ebayId",
          sortDirection,
          limit: 100,
          offset: pageOffset,
        }),
      });
      if (response.status === 401) { window.location.replace("/login"); return; }
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) {
        status.textContent = payload.error || "Impossible d’exporter la période.";
        return;
      }
      if (!first) first = payload;
      const batch = payload.rows || [];
      collected.push(...batch);
      total = payload.pagination?.total || collected.length;
      pageOffset += batch.length;
      if (!payload.pagination?.hasMore || !batch.length || pageOffset >= total) break;
      if (pageOffset >= 100000) throw new Error("export safety limit reached");
    }
    const issues = collected.map((row) => ({ row, ...performanceDataQuality(row) }))
      .filter((item) => item.missing.length || item.partial.length);
    const completeness = {
      missingRows: issues.filter((item) => item.missing.length).length,
      missingCells: issues.reduce((totalMissing, item) => totalMissing + item.missing.length, 0),
      partialRows: issues.filter((item) => item.partial.length).length,
      partialCells: issues.reduce((totalPartial, item) => totalPartial + item.partial.length, 0),
    };
    if (issues.length) {
      const proceed = await confirmPartialPerformanceExport(issues, completeness, collected.length);
      if (!proceed) {
        status.textContent = `Export annulé · ${issues.length} annonce(s) avec données absentes ou partielles.`;
        return;
      }
    }
    const place = chosenMarketplace || "toutes";
    const periodName = period.startDay === period.endDay
      ? (period.startDay || first?.day || "periode")
      : `${period.startDay}_${period.endDay}`;
    downloadCsv(
      `performance-${place}-${periodName}.csv`,
      performancePeriodCsv({ ...first, rows: collected }, completeness),
    );
    const completenessLabel = issues.length ? ` · export partiel (${issues.length} annonce(s))` : " · données complètes";
    status.textContent = `${civilLabel(period.startDay)}${period.startDay === period.endDay ? "" : ` → ${civilLabel(period.endDay)}`} · ${collected.length} annonce(s) exportée(s)${completenessLabel}`;
  } catch {
    status.textContent = "Impossible d’exporter la période.";
  } finally {
    if (button) button.disabled = false;
  }
}

function ensurePeriodExport() {
  if (document.querySelector("#performancePeriodExport")) return;
  const heading = document.querySelector(".page-heading");
  const refreshButton = document.querySelector("#refreshPerformance");
  if (!heading || !refreshButton) return;
  const actions = document.createElement("div");
  actions.className = "performance-heading-actions";
  refreshButton.before(actions);
  actions.append(refreshButton);
  const button = document.createElement("button");
  button.id = "performancePeriodExport";
  button.type = "button";
  button.className = "secondary-button";
  button.dataset.localAction = "true";
  button.textContent = "Exporter la période";
  button.addEventListener("click", exportPerformancePeriod);
  actions.append(button);
}

function ensureMonthExport() {
  if (monthExportButton()) return;
  const heading = document.querySelector("#performanceSheet .aspect-heading");
  if (!heading) return;
  let actions = heading.querySelector(".performance-sheet-actions");
  if (!actions) {
    actions = document.createElement("div");
    actions.className = "performance-sheet-actions";
    const back = document.querySelector("#performanceSheetBack");
    if (back) actions.append(back);
    heading.append(actions);
  }
  const button = document.createElement("button");
  button.id = "performanceMonthExport";
  button.type = "button";
  button.className = "secondary-button";
  button.dataset.localAction = "true";
  button.textContent = "Exporter CSV";
  button.disabled = true;
  button.addEventListener("click", exportPerformanceMonth);
  actions.append(button);
}

function applyWarning(item, metric) {
  if (!item || !metric?.warning) return;
  if (metric.state === "observed" || metric.quality === "observed") return;
  const mark = item.querySelector("span");
  if (mark) mark.classList.add("warned");
  const note = document.createElement("small");
  note.className = "performance-warning";
  const raw = String(metric.warningLabel || "");
  note.textContent = raw && !raw.includes("tentative en erreur")
    ? raw
    : (metric.state === "error" ? "Erreur" : "Non collecté");
  item.append(document.createTextNode(" "), note);
}

function historyCell(parent, metric, currency, group, day, field) {
  const item = cell(parent, historyText(metric, currency), historyClass(metric), historyTitle(metric));
  if (group) item.dataset.group = group;
  if (metric?.change === "Modifié" && day && field) {
    const mark = item.querySelector("span");
    mark.tabIndex = 0;
    mark.classList.add("performance-change-marker");
    mark.addEventListener("click", () => {
      document.getElementById(`performance-change-${day}-${field}`)?.scrollIntoView({ block: "nearest" });
    });
  }
  return item;
}

function renderMonth(payload) {
  renderingMonth = true;
  ensureMonthColumns();
  const listing = payload.listing || {};
  const choices = payload.listings?.length ? payload.listings : [listing];
  sheetTitle.textContent = listing.title || "Annonce";
  const linked = listing.productId ? `Produit ${listing.productReference || listing.productId}` : "Annonce sans produit lié";
  const status = listing.remoteState ? ` · statut courant ${listing.remoteState}, sans historique quotidien` : "";
  const zone = listing.timeZone
    ? ` · Impressions recherche + boutique et vues : journée civile ${listing.timeZone}, fuseau non confirmé sur les relevés déjà stockés. Unités commandées, chiffre d’affaires, frais de vente et dépense pub : journée UTC.`
    : " · Fuseau marketplace non défini. Unités commandées, chiffre d’affaires, frais de vente et dépense pub : journée UTC.";
  const listedAt = Number(listing.listedAt);
  const listedDate = Number.isFinite(listedAt) && listedAt > 0 ? new Date(listedAt * 1000) : null;
  const listed = listedDate && !Number.isNaN(listedDate.getTime())
    ? ` · date de listing ${listedDate.toLocaleString()}`
    : " · date de listing non enregistrée";
  sheetIdentity.textContent = `${listing.ebayId} · ${marketplaceLabel(listing.marketplaceId)} · ${linked}${listed}${zone}${status}`;
  const priceAudit = document.querySelector("#performancePriceAudit");
  if (priceAudit) {
    priceAudit.href = `/shops/${shopId}/activity?search=${encodeURIComponent(listing.ebayId || "")}`;
  }
  sheetListing.replaceChildren();
  for (const choice of choices) {
    const option = new Option(`${marketplaceLabel(choice.marketplaceId)} · ${choice.ebayId}`, choice.ebayId);
    option.selected = choice.ebayId === listing.ebayId;
    sheetListing.append(option);
  }
  sheetListing.disabled = choices.length < 2;
  sheetStartMonth.value = payload.period?.startDay?.slice(0, 7) || payload.month;
  sheetEndMonth.value = payload.period?.endDay?.slice(0, 7) || payload.month;
  const advice = payload.performanceAdvice || null;
  sheetAdvice.hidden = !advice;
  if (advice) {
    sheetAdvice.className = `performance-sheet-advice tone-${advice.tone || "muted"}`;
    sheetAdviceLabel.textContent = advice.label || "Données insuffisantes";
    sheetAdviceEvidence.textContent = advice.shortEvidence || "Détail indisponible";
    const metrics = payload.performanceAdviceMetrics || {};
    const adviceRow = {
      ebayId: listing.ebayId,
      marketplaceId: listing.marketplaceId,
      title: listing.title,
      diagnosticScore: payload.diagnosticScore,
      performanceAdvice: advice,
      performanceFollowUp: payload.performanceFollowUp || null,
      impressions: metrics.impressions,
      views: metrics.views,
      unitsSold: metrics.unitsSold,
      availabilityRate: metrics.availabilityRate,
    };
    sheetAdviceOpen.onclick = () => openAdviceDialog(adviceRow);
  } else {
    sheetAdviceOpen.onclick = null;
  }
  sheetSummary.replaceChildren();
  const coverage = payload.coverageByMetric || {};
  const currency = listing.currency || "";
  const caption = (item) => {
    const observed = item?.observed || 0;
    const elapsed = item?.elapsed || 0;
    const noun = observed > 1 ? "jours observés" : "jour observé";
    const days = elapsed > 1 ? "jours écoulés" : "jour écoulé";
    let text = `${observed} ${noun} sur ${elapsed} ${days}`;
    if (observed < elapsed) text += " · total partiel";
    if (item?.unconfirmed) text += ` · ${item.unconfirmed} relevé${item.unconfirmed > 1 ? "s" : ""} hors fuseau confirmé`;
    return text;
  };
  const cards = [
    ["Score diagnostic", "diagnostic_score", payload.diagnosticScore?.label, ""],
    ["Impressions recherche + boutique", "impressions", payload.totals?.impressions, ""],
    ["Impressions totales", "total_impressions", payload.totals?.total_impressions, ""],
    ["Vues observées", "views", payload.totals?.views, ""],
    ["Unités commandées", "units_sold", payload.totals?.units_sold, ""],
    ["Chiffre d’affaires brut", "sales_amount", payload.totals?.sales_amount, currency],
  ];
  for (const [label, key, value, money] of cards) {
    const item = key === "diagnostic_score"
      ? { observed: ["available", "partial"].includes(payload.diagnosticScore?.state) ? 1 : 0, elapsed: 1 }
      : (coverage[key] || {});
    const card = document.createElement("div");
    card.className = "aspect-marketplace-card";
    const name = document.createElement("strong");
    name.textContent = label;
    const amount = document.createElement("span");
    const shown = item.observed ? (money && value != null ? `${value} ${money}` : (value ?? "—")) : "—";
    amount.textContent = item.observed && item.observed < item.elapsed ? `${shown} · partiel` : shown;
    const note = document.createElement("small");
    note.textContent = key === "diagnostic_score"
      ? (["available", "partial"].includes(payload.diagnosticScore?.state)
        ? `${payload.diagnosticScore.partialLabel ? `${payload.diagnosticScore.partialLabel}. ` : ""}${payload.diagnosticScore.explanation} Cohorte ${payload.diagnosticScore.cohort} : ${payload.diagnosticScore.cohortSize}.`
        : (payload.diagnosticScore?.reason || "Données insuffisantes."))
      : caption(item);
    card.append(name, amount, note);
    sheetSummary.append(card);
  }
  const names = [
    ["impressions", "Impressions recherche + boutique"],
    ["total_impressions", "Impressions totales"],
    ["views", "Vues"],
    ["units_sold", "Unités commandées"],
    ["units_net", "Unités nettes"],
    ["sales_amount", "Chiffre d’affaires brut"],
    ["sale_price", "Prix"],
    ["stock", "Stock"],
    ["ad_rate", "CPS"],
    ["title", "Titre"],
    ["availability", "Disponibilité"],
    ["supplier_price", "Coût fournisseur"],
    ["selling_fee", "Frais de vente"],
    ["ad_spend", "Dépense pub"],
  ];
  sheetCoverage.textContent = "Couverture des jours écoulés";
  let grid = document.querySelector("#performanceCoverageGrid");
  if (!grid) {
    grid = document.createElement("div");
    grid.id = "performanceCoverageGrid";
    grid.className = "performance-coverage";
    sheetCoverage.after(grid);
  }
  grid.replaceChildren();
  for (const [key, label] of names) {
    const item = coverage[key] || { observed: 0, elapsed: 0 };
    const box = document.createElement("div");
    const name = document.createElement("strong");
    name.textContent = label;
    const count = document.createElement("span");
    count.textContent = `${item.observed} / ${item.elapsed}`;
    box.append(name, count);
    if (item.unconfirmed) {
      const extra = document.createElement("small");
      extra.textContent = `${item.unconfirmed} hors fuseau confirmé`;
      box.append(extra);
    }
    grid.append(box);
  }
  const syncedAt = Number(payload.refunds?.syncedAt);
  const sync = refundSyncLine();
  sync.textContent = Number.isFinite(syncedAt) && syncedAt > 0
    ? `Données de commandes actualisées au ${new Date(syncedAt * 1000).toLocaleString()}. ${payload.refunds?.label || ""}`
    : "Remboursements non synchronisés. Une journée sans synchronisation n’est pas un remboursement à zéro.";
  sheetChanges.replaceChildren();
  for (const change of payload.changes || []) {
    const item = document.createElement("li");
    item.id = `performance-change-${change.day}-${change.field}`;
    const before = change.previous ? ` (avant ${change.previous})` : "";
    item.textContent = `${change.day} · ${change.field} · ${change.change} · ${change.value}${before} · ${change.source || "source non précisée"}`;
    sheetChanges.append(item);
  }
  if (!payload.changes?.length) {
    const item = document.createElement("li");
    item.textContent = "Aucune modification observée sur cette période.";
    sheetChanges.append(item);
  }
  sheetRows.replaceChildren();
  for (const row of payload.rows || []) {
    const line = document.createElement("tr");
    if (["salePrice", "title", "adRate"].some((key) => row[key]?.change === "Modifié")) {
      line.classList.add("performance-changed");
    }
    const when = document.createElement("td");
    when.className = "performance-date";
    const [year, month, dayNumber] = row.day.split("-");
    when.textContent = `${dayNumber}/${month}/${year.slice(2)}`;
    if (row.statusLabel === "Divergence historique" || row.statusLabel === "Provenance mixte" || row.statusLabel === "Validé") {
      when.title = row.statusLabel;
    }
    line.append(when);
    weekdayCell(line, row.weekday);
    metricCell(line, row.impressions);
    metricCell(line, row.totalImpressions);
    metricCell(line, row.views);
    metricCell(line, row.unitsSold);
    metricCell(line, row.unitsNet);
    metricCell(line, row.salesAmount, "", currency);
    metricCell(line, row.sellingFee, "", currency);
    metricCell(line, row.unitsRefunded, "refunds");
    refundHistoryCell(line, row.refundAmount);
    metricCell(line, row.lastRefund, "refunds");
    historyCell(line, row.salePrice, currency, "", row.day, "sale_price");
    historyCell(line, row.stock, "");
    historyCell(line, row.adRate, "", "", row.day, "ad_rate");
    metricCell(line, row.adSpend, "", currency);
    const titleCell = document.createElement("td");
    const detail = document.createElement("details");
    const summary = document.createElement("summary");
    const titleFirst = isFirstObservation(row.title);
    summary.textContent = row.title?.state !== "observed"
      ? (row.title?.label || "—")
      : (titleFirst ? "●" : (row.title.change === "Modifié" ? "Modifié" : (row.title.carried ? "Historique" : "–")));
    if (titleFirst) {
      summary.className = "performance-quality first";
      summary.title = "Première observation";
    } else if (row.title?.change === "Modifié") {
      summary.className = "performance-quality changed";
      summary.title = "Modifié. Ouvre la chronologie.";
      summary.classList.add("performance-change-marker");
      summary.addEventListener("click", () => {
        document.getElementById(`performance-change-${row.day}-title`)?.scrollIntoView({ block: "nearest" });
      });
    } else if (row.title?.carried) {
      summary.className = "performance-quality reconstructed";
      summary.title = "Historique reconstitué. Cette valeur n’est pas une observation de la journée.";
    }
    detail.append(summary);
    if (row.title?.state === "observed") {
      const text = document.createElement("p");
      text.textContent = row.title.label;
      detail.append(text);
    }
    if (row.conversion?.state === "observed") {
      const rate = document.createElement("p");
      rate.textContent = `Vues vers quantités : ${row.conversion.label}`;
      detail.append(rate);
    }
    titleCell.dataset.group = "product";
    titleCell.append(detail);
    line.append(titleCell);
    historyCell(line, row.availability, "", "product");
    historyCell(line, row.supplierPrice, currency, "product");
    metricCell(line, row.clickRate ? { ...row.clickRate, title: row.clickRate.title || CLICK_RATIO_TITLE } : row.clickRate);
    metricCell(line, row.conversionRate || row.conversion);
    sheetRows.append(line);
  }
  renderingMonth = false;
}

async function loadPerformanceMonth() {
  const period = selectedSheetPeriod();
  const periodError = periodValidationMessage(period);
  if (periodError) {
    status.textContent = periodError;
    return;
  }
  monthPayload = null;
  const exportButton = monthExportButton();
  if (exportButton) exportButton.disabled = true;
  status.textContent = "Chargement de la période…";
  const response = await fetch("/api/shops/performance/month", {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      shopId,
      ebayId: sheetEbayId,
      startMonth: sheetStartMonth.value,
      endMonth: sheetEndMonth.value,
      endDay: period.endDay,
    }),
  });
  if (response.status === 401) { window.location.replace("/login"); return; }
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    status.textContent = payload.error || "Impossible de charger la période.";
    return;
  }
  monthPayload = payload;
  if (exportButton) exportButton.disabled = false;
  renderMonth(payload);
  startMonth.value = sheetStartMonth.value;
  endMonth.value = sheetEndMonth.value;
  savePerformancePeriod();
  status.textContent = `${civilLabel(payload.period.startDay)} → ${civilLabel(payload.period.endDay)} · ${shopLabel}`;
  rememberPerformance("month");
}

function rememberPerformance(view) {
  const params = new URLSearchParams();
  const period = selectedPeriod();
  if (period.startDay) params.set("start", period.startDay);
  if (period.endDay) params.set("end", period.endDay);
  params.set("marketplace", chosenMarketplace || "all");
  params.set("refunds", refundAttachmentValue());
  if (sortBy) {
    params.set("sort", sortBy);
    params.set("direction", sortDirection);
  }
  if (adviceGroup) params.set("advice", adviceGroup);
  if (view === "month" && sheetEbayId) {
    params.set("ebayId", sheetEbayId);
  }
  const query = params.toString();
  const next = `${window.location.pathname}${query ? `?${query}` : ""}`;
  if (`${window.location.pathname}${window.location.search}` !== next) {
    window.history.replaceState(null, "", next);
  }
}

function openPerformanceMonth(ebayId) {
  sheetEbayId = ebayId;
  sheetStartMonth.value = startMonth.value;
  sheetEndMonth.value = endMonth.value;
  browse.hidden = true;
  sheet.hidden = false;
  const periodExport = document.querySelector("#performancePeriodExport");
  if (periodExport) periodExport.hidden = true;
  rememberPerformance("month");
  loadPerformanceMonth();
}

let searchTimer = 0;
search.addEventListener("input", () => {
  window.clearTimeout(searchTimer);
  searchTimer = window.setTimeout(() => loadPerformance(true), 250);
});
function loadSelectedPeriod() {
  if (!startMonth.value || !endMonth.value) return;
  const periodError = periodValidationMessage(selectedPeriod());
  if (periodError) {
    status.textContent = periodError;
    return;
  }
  loadPerformance(true);
}
startMonth.addEventListener("change", loadSelectedPeriod);
endMonth.addEventListener("change", loadSelectedPeriod);
marketplace.addEventListener("change", () => {
  chosenMarketplace = marketplace.value;
  loadPerformance(true);
});
adviceType?.addEventListener("change", () => {
  adviceGroup = adviceType.value;
  loadPerformance(true);
});
adviceSort?.addEventListener("change", () => {
  const [field = "", direction = "asc"] = adviceSort.value.split(":");
  sortBy = field;
  sortDirection = direction === "desc" ? "desc" : "asc";
  ensureDailyRateColumns();
  loadPerformance(true);
});
more.addEventListener("click", () => loadPerformance(false));
refresh.addEventListener("click", () => loadPerformance(true, true));
detailToggle?.addEventListener("click", () => {
  const compact = dailyTable.classList.toggle("is-compact");
  detailToggle.setAttribute("aria-pressed", String(!compact));
  detailToggle.textContent = compact ? "Afficher les détails" : "Masquer les détails";
  viewLabel.textContent = compact ? "Vue essentielle" : "Toutes les métriques";
  for (const heading of rows.querySelectorAll(".performance-market-section td")) {
    heading.colSpan = compact ? 14 : 20;
  }
});
for (const button of document.querySelectorAll("#performanceAdviceFeedbackChoices button")) {
  button.addEventListener("click", () => setAdviceFeedback(button.dataset.feedback || ""));
}
document.querySelector("#performanceAdviceFeedbackSave")?.addEventListener("click", saveAdviceFeedback);
document.querySelector("#performanceAdviceActionPerformed")?.addEventListener("change", updateFollowUpActionFields);
document.querySelector("#performanceAdviceFollowUpSave")?.addEventListener("click", saveAdviceFollowUp);
document.querySelector("#performanceSheetBack").addEventListener("click", () => {
  sheet.hidden = true;
  browse.hidden = false;
  sheetEbayId = "";
  const periodExport = document.querySelector("#performancePeriodExport");
  if (periodExport) periodExport.hidden = false;
  rememberPerformance("day");
  loadPerformance(true);
});
sheetStartMonth.addEventListener("change", () => { if (!renderingMonth) loadPerformanceMonth(); });
sheetEndMonth.addEventListener("change", () => { if (!renderingMonth) loadPerformanceMonth(); });
sheetListing.addEventListener("change", () => {
  if (renderingMonth) return;
  sheetEbayId = sheetListing.value;
  loadPerformanceMonth();
});
document.querySelector("#logoutButton").addEventListener("click", async () => {
  await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" });
  window.location.replace("/login");
});
ensureRefundAttachment();
if ([...adviceType.options].some((option) => option.value === adviceGroup)) adviceType.value = adviceGroup;
const initialAdviceSort = `${sortBy}:${sortDirection}`;
if ([...adviceSort.options].some((option) => option.value === initialAdviceSort)) adviceSort.value = initialAdviceSort;
ensureMonthExport();
ensurePeriodExport();
const requestedStart = incomingPerformance.get("start") || "";
const requestedEnd = incomingPerformance.get("end") || "";
const requestedMonth = incomingPerformance.get("month") || "";
const requestedEbayId = (incomingPerformance.get("ebayId") || "").trim();
const savedPeriod = readPerformancePeriod();
const latestMonth = completedParisDay().slice(0, 7);
const openingStartMonth = /^\d{4}-\d{2}-\d{2}$/.test(requestedStart)
  ? requestedStart.slice(0, 7)
  : (/^\d{4}-\d{2}$/.test(requestedMonth)
    ? shiftMonth(requestedMonth, -2)
    : (/^\d{4}-\d{2}$/.test(savedPeriod.startMonth || "") ? savedPeriod.startMonth : shiftMonth(latestMonth, -2)));
const openingEndMonth = /^\d{4}-\d{2}-\d{2}$/.test(requestedEnd)
  ? requestedEnd.slice(0, 7)
  : (/^\d{4}-\d{2}$/.test(requestedMonth)
    ? requestedMonth
    : (/^\d{4}-\d{2}$/.test(savedPeriod.endMonth || "") ? savedPeriod.endMonth : latestMonth));
startMonth.max = latestMonth;
endMonth.max = latestMonth;
sheetStartMonth.max = latestMonth;
sheetEndMonth.max = latestMonth;
startMonth.value = openingStartMonth <= latestMonth ? openingStartMonth : shiftMonth(latestMonth, -2);
endMonth.value = openingEndMonth <= latestMonth ? openingEndMonth : latestMonth;
loadPerformance(true).then(() => {
  if (requestedEbayId) {
    openPerformanceMonth(requestedEbayId);
  }
});
