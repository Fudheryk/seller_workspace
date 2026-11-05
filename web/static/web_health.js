const healthShopId = Number(document.body.dataset.shopId);

function healthDate(value) {
  if (!value) return "—";
  return new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(new Date(value));
}

function healthMetric(label, value) {
  const row = document.createElement("div");
  const term = document.createElement("dt");
  const detail = document.createElement("dd");
  term.textContent = label;
  detail.textContent = value;
  row.append(term, detail);
  return row;
}

function renderIssue(issue) {
  const article = document.createElement("article");
  article.className = `system-health-issue ${issue.severity}`;
  const heading = document.createElement("div");
  const identity = document.createElement("div");
  const severity = document.createElement("span");
  const title = document.createElement("h3");
  const summary = document.createElement("p");
  const meta = document.createElement("dl");
  severity.className = "system-health-severity";
  severity.textContent = issue.severity === "critical" ? "Critique" : "Attention";
  title.textContent = issue.title;
  summary.textContent = issue.summary;
  identity.append(severity, title, summary);
  const penalty = document.createElement("strong");
  penalty.className = "system-health-penalty";
  penalty.textContent = `−${issue.penalty}`;
  penalty.title = "Impact sur le score global";
  heading.append(identity, penalty);
  meta.append(
    healthMetric("Ressource", issue.resource || "—"),
    healthMetric("Occurrences", String(issue.occurrences || 1)),
    healthMetric("Première détection", healthDate(issue.firstSeen)),
    healthMetric("Dernière détection", healthDate(issue.lastSeen)),
  );
  const details = issue.details || {};
  if (details.shopIds?.length) meta.append(healthMetric("Shops concernés", details.shopIds.join(", ")));
  if (details.ebayIds?.length) meta.append(healthMetric("Annonces eBay", details.ebayIds.join(", ")));
  if (details.sourceUrl) {
    const linkRow = healthMetric("Source", "");
    const link = document.createElement("a");
    link.href = details.sourceUrl;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.textContent = details.sourceUrl;
    linkRow.querySelector("dd").append(link);
    meta.append(linkRow);
  }
  article.append(heading, meta);
  return article;
}

function renderSystemHealth(payload) {
  const statusLabels = { healthy: "Opérationnel", warning: "Attention", critical: "Critique" };
  const status = document.querySelector("#systemHealthStatus");
  status.textContent = statusLabels[payload.status] || payload.status;
  status.dataset.level = payload.status;
  document.querySelector("#systemHealthIssueCount").textContent = String(payload.issueCount);
  document.querySelector("#systemHealthGeneratedAt").textContent = healthDate(payload.generatedAt);

  const issues = document.querySelector("#systemHealthIssues");
  issues.replaceChildren(...(payload.issues || []).map(renderIssue));
  document.querySelector("#systemHealthEmpty").hidden = Boolean(payload.issues?.length);

  const metrics = payload.metrics || {};
  const supplier = metrics.supplierMonitor || {};
  const sync = metrics.synchronization || {};
  const traffic = metrics.dailyTraffic || {};
  const storage = metrics.storage || {};
  const values = document.querySelector("#systemHealthMetrics");
  values.replaceChildren(
    healthMetric("Relevés fournisseur appliqués", `${supplier.applied24h || 0} / 24 h`),
    healthMetric("Relevés fournisseur échoués", `${supplier.failed24h || 0} / 24 h`),
    healthMetric("Jobs fournisseur actifs", String(supplier.activeJobs || 0)),
    healthMetric("Synchronisations eBay réussies", `${sync.ebayCompleted24h || 0} / 24 h`),
    healthMetric("Synchronisations eBay non reprises", String(sync.ebayFailed24h || 0)),
    healthMetric("Traitements bulk bloqués", String(sync.stalledBulkJobs || 0)),
    healthMetric("Incidents extension récupérés", `${sync.transportRecoveries24h || 0} / 24 h`),
    healthMetric("CAPTCHA détectés", `${sync.captchas24h || 0} / 24 h`),
    healthMetric("Collectes trafic validées", `${traffic.validated || 0}/${traffic.expected || 0}`),
    healthMetric("Stockage utilisé", storage.usedPercent == null ? "—" : `${Number(storage.usedPercent).toLocaleString(undefined, { maximumFractionDigits: 1 })} %`),
  );
}

async function loadSystemHealth() {
  const button = document.querySelector("#refreshSystemHealth");
  const error = document.querySelector("#systemHealthError");
  button.disabled = true;
  error.hidden = true;
  try {
    const response = await fetch("/api/shops/system/health", { credentials: "same-origin" });
    if (response.status === 401) { window.location.replace("/login"); return; }
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.error || "Impossible de calculer la santé système.");
    renderSystemHealth(payload);
  } catch (failure) {
    error.textContent = failure.message;
    error.hidden = false;
  } finally {
    button.disabled = false;
  }
}

document.querySelector("#refreshSystemHealth").addEventListener("click", loadSystemHealth);
document.querySelector("#logoutButton").addEventListener("click", async () => {
  await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" });
  window.location.replace("/login");
});
loadSystemHealth();
