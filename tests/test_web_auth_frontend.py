from pathlib import Path

ROOT = Path(__file__).resolve().parents[3] / "projects" / "seller_workspace" / "web"


def test_workspace_ui_adds_loaders_from_login_through_navigation():
    boot = (ROOT / "static" / "web_ui_boot.js").read_text(encoding="utf-8")
    boot_tag = (ROOT / "templates" / "web_ui_boot.html").read_text(encoding="utf-8")
    scripts = (ROOT / "templates" / "web_ui_scripts.html").read_text(encoding="utf-8")
    javascript = (ROOT / "static" / "web_ui.js").read_text(encoding="utf-8")
    css = (ROOT / "static" / "web_auth.css").read_text(encoding="utf-8")
    login_js = (ROOT / "static" / "web_login.js").read_text(encoding="utf-8")
    templates = [
        "web_login.html",
        "web_dashboard.html",
        "web_listings.html",
        "web_review.html",
        "web_activity.html",
        "web_aspects.html",
        "web_shop_overview.html",
        "web_health.html",
        "web_sales.html",
        "web_settings.html",
        "web_onboarding.html",
        "web_forbidden.html",
    ]

    assert "ws-nav-loading" in boot
    assert "is-app-loading" in boot
    assert "location.pathname" in boot
    assert "web_ui_boot.js" in boot_tag
    assert "<script>" not in boot_tag
    assert "pageReady" in javascript
    assert "holdPage" in javascript
    assert "web_ui.js" in scripts
    assert "WorkspaceUI" in javascript
    assert "WorkspaceSyncStatus" in javascript
    assert "/sync/status" in javascript
    assert "workspace:sync-status" in javascript
    assert "global-sync-badge" in javascript
    assert "workspace-toast" in javascript
    assert "POLL_ACTIVE_MS = 4000" in javascript
    assert "startPage" in javascript
    assert "isInternalNavigation" in javascript
    assert "logoutButton" in javascript
    assert "loginForm" in javascript
    assert "listing-tab" in javascript
    assert "shouldSkipControl" in javascript
    assert 'node.closest("[data-local-action]")' in javascript
    assert "HTMLAnchorElement" in javascript
    assert "detail-actions" in javascript
    assert 'input[type="checkbox"]' in css
    assert "[hidden]" in css
    assert ".app-spinner" in css
    assert "html.is-app-loading" in css
    assert "WorkspaceUI?.startPage" in login_js
    for name in templates:
        html = (ROOT / "templates" / name).read_text(encoding="utf-8")
        assert 'include "web_ui_boot.html"' in html
        assert 'include "web_ui_scripts.html"' in html

    html = (ROOT / "templates" / "web_login.html").read_text(encoding="utf-8")
    javascript = (ROOT / "static" / "web_login.js").read_text(encoding="utf-8")

    assert 'id="loginForm"' in html
    assert 'autocomplete="username"' in html
    assert 'autocomplete="current-password"' in html
    assert "/api/auth/login" in javascript
    assert "temporary-chat" not in html
    assert "Sign in with Google" not in html
    assert "Forgot password" not in html


def test_performance_advice_close_is_not_left_in_loading_state():
    html = (ROOT / "templates" / "web_performance.html").read_text(encoding="utf-8")

    assert 'value="close" data-local-action>Fermer</button>' in html


def test_global_health_has_detail_page_and_overview_score():
    templates = ROOT / "templates"
    overview = (templates / "web_shop_overview.html").read_text(encoding="utf-8")
    health = (templates / "web_health.html").read_text(encoding="utf-8")
    overview_js = (ROOT / "static" / "web_shop_overview.js").read_text(encoding="utf-8")
    health_js = (ROOT / "static" / "web_health.js").read_text(encoding="utf-8")

    assert 'id="systemHealthMetricCard"' in overview
    assert 'id="systemHealthMetric"' in overview
    assert 'fetch("/api/shops/system/health"' in overview_js
    assert "Santé du système" in health
    assert "Vue globale commune à tous les shops internes" in health
    assert 'id="systemHealthIssues"' in health
    assert 'fetch("/api/shops/system/health"' in health_js
    for path in templates.glob("web_*.html"):
        content = path.read_text(encoding="utf-8")
        if "alerts_page" in content and "activity_page" in content:
            assert content.index("alerts_page") < content.index("health_page") < content.index("activity_page")


def test_performance_essential_view_distinguishes_ebay_total_impressions():
    javascript = (ROOT / "static" / "web_performance.js").read_text(encoding="utf-8")
    assert "from=performance" in javascript
    assert "performanceAdvice" in javascript
    assert "Signaux observés, sans modification automatique" in javascript
    assert "priceEffectText" in javascript
    assert 'fetch("/api/shops/performance/feedback"' in javascript
    assert 'fetch("/api/shops/performance/follow-up"' in javascript
    assert "actionPlanned" in javascript
    assert "followUpEvidenceText" in javascript
    assert "effectIsolable" in javascript
    assert 'thumbnail.className = "listing-thumbnail"' in javascript
    assert "row.imageUrl" in javascript
    css = (ROOT / "static" / "web_auth.css").read_text(encoding="utf-8")

    assert '"Impr. recherche + boutique"' in javascript
    assert '"Impressions totales eBay"' in javascript
    assert 'row.totalImpressions, "TOTAL_IMPRESSION_TOTAL : total général affiché par Seller Hub."' in javascript
    assert 'meta.textContent = `${details}${history}`' in javascript
    assert "const PERFORMANCE_PAGE_SIZE = 100" in javascript
    assert "renderLoadedRows();" in javascript
    assert "loadPerformance(true);" not in javascript[javascript.index("function makeSortable"):javascript.index("function ensureDailyRateColumns")]
    assert '"Prix fournisseur"' in javascript
    assert '"Prix eBay"' in javascript
    assert '"Indisponible"' in javascript
    assert "ebayPriceUnavailable" in javascript
    assert "Math.abs(ebayValue - supplierValue)" in javascript
    assert 'button.textContent = "Exporter la période"' in javascript
    assert '"Contrôle des données principales"' in javascript
    assert '"Données manquantes"' in javascript
    assert "function metricIsPartial(metric)" in javascript
    assert 'partial.push("Score global")' in javascript
    assert '"Cellules à couverture partielle"' in javascript
    assert '"Données manquantes", "Données partielles"' in javascript

    html = (ROOT / "templates" / "web_performance.html").read_text(encoding="utf-8")
    assert 'aria-labelledby="performanceAdviceFollowUpTitle"' in html
    assert 'aria-label="Volumes avant et après"' in html
    assert 'name="performanceFollowUpOutcome"' in html
    assert 'id="performanceAdviceFollowUpStatus" class="form-feedback" role="status"' in html
    assert "confirmPartialPerformanceExport" in javascript
    assert "window.confirm" not in javascript[javascript.index("async function exportPerformancePeriod"):javascript.index("function ensurePeriodExport")]
    performance_html = (ROOT / "templates" / "web_performance.html").read_text(encoding="utf-8")
    assert 'id="performanceExportDialog"' in performance_html
    assert 'id="performanceAdviceSummary"' in performance_html
    assert 'id="performanceAdviceType"' in performance_html
    assert 'id="performanceAdviceSort"' in performance_html
    assert 'id="performanceStartMonth" type="month"' in performance_html
    assert 'id="performanceEndMonth" type="month"' in performance_html
    assert 'id="performanceSheetStartMonth" type="month"' in performance_html
    assert 'id="performanceSheetEndMonth" type="month"' in performance_html
    assert 'id="performanceSheetAdvice"' in performance_html
    assert 'id="performanceSheetAdviceOpen"' in performance_html
    assert 'id="performanceMonth"' not in performance_html
    assert 'id="performanceDay"' not in performance_html
    assert 'value="advicePriority:desc"' in performance_html
    assert 'id="performanceAdviceDialog"' in performance_html
    assert 'id="performanceAdviceFeedbackChoices"' in performance_html
    assert 'data-feedback="useful" data-local-action' in performance_html
    assert 'id="performanceAdviceFeedbackReasons"' in performance_html
    assert 'id="performanceExportTitle"' in performance_html
    assert "14/14 jours connus reste partiel" in performance_html
    assert 'sortBy: sortBy || "ebayId"' in javascript
    assert 'const PERFORMANCE_PERIOD_COOKIE = `performancePeriod_${shopId}`' in javascript
    assert "document.cookie" in javascript
    assert "shiftMonth(latestMonth, -2)" in javascript
    assert "sheetAdviceOpen.onclick = () => openAdviceDialog(adviceRow)" in javascript
    assert "for (let page = 0; page < 20" not in javascript
    assert '"Exporter la journée"' not in javascript
    assert "min-width: 2070px; table-layout: auto" in css
    assert "white-space: normal" in css
    assert '.confirmation-dialog input[type="checkbox"]' in css
    assert '.confirmation-dialog input[type="radio"]' in css
    assert 'id="performanceAdviceComment" maxlength="1500"' in performance_html
    assert "compact ? 14 : 20" in javascript
    assert "Âge ${counterValue(score?.listingAgeDays)}" in javascript
    assert "collectés ${counterValue(score?.collectedDays)}" in javascript
    assert "éligibles ${counterValue(score?.eligibleDays)}" in javascript
    assert "analysés ${counterValue(score?.analyzedDays)}" in javascript
    assert "Conseil : 180 jours maximum" in javascript
    assert "COLLECTION_NOT_VALIDATED" in javascript
    assert "SUPPLIER_AVAILABILITY_UNKNOWN" in javascript


def test_sales_page_uses_month_shop_marketplace_filters_and_persistent_preferences():
    html = (ROOT / "templates" / "web_sales.html").read_text(encoding="utf-8")
    javascript = (ROOT / "static" / "web_sales.js").read_text(encoding="utf-8")

    assert 'id="salesShop"' in html
    assert 'id="salesMarketplace"' in html
    assert 'id="salesMonth"' in html
    assert 'id="salesYear"' in html
    assert "Tous les shops" not in html
    assert "ROUTE_SHOP_ID" in javascript
    assert "window.location.assign" in javascript
    assert "Toutes les plateformes" in html
    assert 'fetch("/api/shops/sales"' in javascript
    assert 'const SALES_COOKIE = "salesFilters"' in javascript
    assert "document.cookie" in javascript
    assert "now.getMonth() + 1" in javascript
    assert "now.getFullYear()" in javascript
    assert "from=sales" in javascript


def test_dashboard_frontend_exposes_logout_and_shop_overview_navigation():
    html = (ROOT / "templates" / "web_dashboard.html").read_text(encoding="utf-8")
    javascript = (ROOT / "static" / "web_dashboard.js").read_text(encoding="utf-8")

    assert 'id="logoutButton"' in html
    assert "/api/auth/logout" in javascript
    assert 'credentials: "same-origin"' in javascript
    assert "shop_overview_page" in html
    assert 'id="addShopButton"' in html
    assert 'id="addShopDialog"' in html
    assert 'id="newShopMarketplace"' in html
    assert 'id="createdShopToken"' in html
    assert 'id="copyShopCredentials" class="secondary-button" type="button" data-local-action' in html
    assert 'fetch("/api/shops/create"' in javascript
    assert "navigator.clipboard.writeText" in javascript


def test_listings_frontend_uses_the_authenticated_listings_contract():
    html = (ROOT / "templates" / "web_listings.html").read_text(encoding="utf-8")
    javascript = (ROOT / "static" / "web_listings.js").read_text(encoding="utf-8")

    assert 'id="listingSearch"' in html
    assert 'data-sort-key="stock"' in html
    assert 'data-sort-key="ebay_id"' in html
    assert "payload.sortBy = listingSort.by" in javascript
    assert "payload.sortDirection = listingSort.direction" in javascript
    assert 'data-filter="issues"' in html
    assert 'data-filter="untracked"' in html
    assert 'id="conflictCountBadge"' in html
    assert 'id="unmonitoredCountBadge"' in html
    assert 'id="listingTableLoading"' in html
    assert 'id="listingPageSize"' in html
    assert 'id="listingPageNumber"' in html
    assert 'value="all"' in html
    assert "setListingsLoading(true)" in javascript
    assert "for (const tab of tabs) tab.disabled = loading" in javascript
    assert "updatePaginationDisabledState()" in javascript
    assert 'allRows: pageSize === "all"' in javascript
    assert "/api/shops/listings" in javascript
    assert "/api/shops/listings/association-candidates" in javascript
    assert "/api/shops/listings/association" in javascript
    assert 'id="linkedSourceUrl"' in html
    assert 'id="saveSourceUrl"' in html
    assert "/api/shops/listings/source-url" in javascript
    assert "No eBay update will be sent" in javascript
    assert "/api/shops/listings/action" in javascript
    assert 'credentials: "same-origin"' in javascript
    assert "innerHTML = listing" not in javascript
    assert "function appendPriceComparison" in javascript
    assert "Math.abs(ebayValue - supplierValue)" in javascript
    assert "`Δ ${difference} · ×${multiplier}`" in javascript
    assert 'detail.title = listing.supplierAvailable === false' in javascript
    assert "function hidesListingEconomics" not in javascript
    css = (ROOT / "static" / "web_auth.css").read_text(encoding="utf-8")
    assert ".price-comparison" in css
    assert 'id="listingDetail"' in html
    assert "No eBay update was sent" in javascript
    assert 'id="pauseListingButton"' in html
    assert 'id="changeSourceButton"' in html
    assert 'id="ignoreListingButton"' in html
    assert 'id="refreshListings"' in html
    assert "/api/shops/listings/refresh" in javascript
    assert 'id="syncAllListings"' in html
    assert 'id="forceSupplierScrape"' in html
    assert "Force scraping" in html
    assert 'id="syncSelectedListings"' in html
    assert "/api/shops/listings/sync" in javascript
    assert "synchronizePriceAndStock([...selectedItems])" in javascript
    assert "{ shopId, all: true }" in javascript
    assert "forceScrape" in javascript
    assert "Synchronisation en cours" in javascript
    assert "WorkspaceSyncStatus.trackStarted" in javascript
    assert "WorkspaceSyncStatus.waitForCompletion" in javascript
    assert "result.requestedCount" in javascript
    assert "result.excludedCount" in javascript
    assert "éligible(s)" in javascript
    assert "exclue(s)" in javascript
    assert "workspace:sync-status" in javascript
    assert 'payload.remoteState = "active"' in javascript
    assert 'id="availabilityFilter"' in html
    assert 'value="waiting"' not in html
    assert ">Wait<" not in html
    assert 'id="waitingStockNote"' in html
    assert 'id="restockAlertEnabled"' in html
    assert "/api/shops/listings/restock-alert" in javascript
    assert 'id="detailStockMode"' in html
    assert 'id="bulkStockMode"' in html
    assert "/api/shops/listings/stock-mode" in javascript
    assert 'id="detailSupplierCheck"' in html
    assert 'id="detailListingUpdated"' in html
    assert "Last price / quantity update" in html
    assert 'id="detailListingCreated"' in html
    assert "Listing created" in html
    assert 'id="detailListingRegenerated"' in html
    assert "Last regeneration" in html
    assert "lastListingSyncedAt" in javascript
    assert "listing.createdAt" in javascript
    assert "listing.lastRegeneratedAt" in javascript
    assert "never regenerated" in javascript
    assert "not updated yet" in javascript
    assert "stockDisplay" in javascript
    assert "waitingValidation" in javascript
    assert "Validation req." in javascript
    assert ">Dispo<" in html
    assert ">Indispo<" in html
    assert ">Model<" not in html
    assert 'class="indispo"' in javascript
    assert "listingsFilters_" in javascript
    assert "document.cookie" in javascript
    assert "unavailableDays" in javascript
    assert "unavailableAverageDays" in javascript
    assert "unavailableConfidenceLevel" in javascript
    assert "unavailableConfidenceIndex" in javascript
    assert "availableDays" in javascript
    assert "availableAverageDays" in javascript
    assert "availableConfidenceIndex" in javascript
    assert "confidence-dot" in javascript
    assert "Confiance" not in javascript
    assert "saveListingFilters" in javascript
    assert 'id="selectAllListings"' in html
    assert ">Markup<" in html
    assert 'id="openBulkMarkup"' in html
    assert 'id="applyBulkManagedPrice"' in html
    assert 'id="clearBulkSelection"' in html
    assert 'id="listingIdentifierSearch"' in html
    assert 'id="listingSearchTags"' in html
    assert "/api/shops/listings/resolve-identifiers" in javascript
    assert "splitListingIdentifiers" in javascript
    assert "addIdentifierTags" in javascript
    assert 'tag.status === "found"' in javascript
    assert 'tag.status === "missing"' in javascript
    assert "payload.itemIds" in javascript
    assert "clearListingBulkSelection" in javascript
    assert 'id="bulkMarkupEditor"' in html
    assert "bulk-end-group" in html
    assert ">End on eBay<" in html
    assert 'value="Ineffective">Ineffective product (many impressions, no views)' in html
    assert 'value="LowVisibility">Ineffective product (few impressions, no views)' in html
    assert 'value="LowAvailability">Low availability (frequently unavailable)' in html
    assert 'value="SupplierMonitoringUnsupported">Supplier monitoring is not supported for this source' in html
    assert 'value="CostTooHigh">Cost too high' in html
    assert 'value="RequireCompliance">Require compliance' in html
    assert 'id="markupUndoBar"' in html
    assert "/api/shops/listings/markup" in javascript
    assert 'idsOnly: true' in javascript
    assert "createMarkupEditor" in javascript
    assert '["managed", "Min."]' in javascript
    assert "payload.managed" in javascript
    assert "Apply to" in javascript
    assert "Markup updated for" in javascript
    assert "+50% means cost 100 → price 150" in javascript
    assert 'id="bulkRemovalDialog"' in html
    assert 'id="bulkRemovalSelectionReviewed"' in html
    assert 'id="bulkRemovalPermanentAccepted"' in html
    assert 'id="bulkRemovalExpectedPhrase"' in html
    assert 'id="bulkRemovalItemIds"' in html
    assert "/api/shops/listings/remove" in javascript
    assert "bulkRemovalSelection = [...selectedItems]" in javascript
    assert 'phrase: bulkRemovalConfirmation.value' in javascript
    assert "selectionReviewed: bulkRemovalSelectionReviewed.checked" in javascript
    assert "permanentRemovalAccepted: bulkRemovalPermanentAccepted.checked" in javascript
    assert 'class="listing-thumbnail"' in javascript
    assert 'loading="lazy"' in javascript
    assert 'id="detailImage"' in html
    assert "isSelectionMode" in javascript
    assert "toggleListingCheckbox" in javascript
    assert "fillMarketplace" in javascript
    assert "marketplace-flag" in javascript
    assert "eBay FR" in javascript
    assert "Amazon DE" not in javascript
    assert "function listingTitle" in javascript
    assert "function listingSku" in javascript
    assert "function listingImage" in javascript
    assert "listing.source?.title" in javascript
    assert "listing.source?.imageUrl" in javascript
    assert "profitEstimate" in javascript
    assert 'id="detailProfit"' in html
    assert 'id="detailPriceRule"' in html


def test_activity_frontend_keeps_technical_payloads_on_demand():
    html = (ROOT / "templates" / "web_activity.html").read_text(encoding="utf-8")
    javascript = (ROOT / "static" / "web_activity.js").read_text(encoding="utf-8")

    assert 'id="activityView"' in html
    assert 'value="important"' in html
    assert 'id="aspectExplorer"' not in html
    assert "Transmission des aspects eBay" not in html
    assert 'id="activityDetailDialog"' in html
    assert "/api/shops/activity/detail" in javascript
    assert "event.summary" in javascript
    assert "JSON.stringify(event.after" not in javascript


def test_aspects_frontend_has_its_own_page_and_api():
    html = (ROOT / "templates" / "web_aspects.html").read_text(encoding="utf-8")
    javascript = (ROOT / "static" / "web_aspects.js").read_text(encoding="utf-8")

    assert "Transmission des aspects eBay" in html
    assert 'id="aspectExplorer"' in html
    assert 'id="aspectMarketplaceSummary"' in html
    assert 'id="refreshAspects"' in html
    assert "/api/shops/aspects" in javascript
    assert "aspectResolutionMetrics" in javascript
    assert "categoryLabel(metric)" in javascript
    assert "metric.categoryName" in javascript
    assert "/api/shops/activity" not in javascript


def test_review_frontend_uses_drafts_and_findings_from_the_review_contract():
    html = (ROOT / "templates" / "web_review.html").read_text(encoding="utf-8")
    javascript = (ROOT / "static" / "web_review.js").read_text(encoding="utf-8")

    assert 'id="draftSection"' in html
    assert 'id="reviewDetail"' in html
    assert 'id="publishReviewDraft"' in html
    assert 'id="rejectReviewDraft"' in html
    assert 'data-severity="blocking"' in html
    assert 'data-severity="warning"' in html
    assert "/api/shops/review" in javascript
    assert "/api/shops/review/draft" in javascript
    assert "/api/shops/review/draft/publish" in javascript
    assert "/api/shops/review/draft/correct" in javascript
    assert "/api/shops/review/draft/reject" in javascript
    assert 'credentials: "same-origin"' in javascript
    assert "textContent = item.title" in javascript
    assert "Reread" in javascript
    assert "readyToPublish" in javascript
    assert "currentValue" in javascript
    assert "requiredAspects" in javascript
    assert "byName.set(name" in javascript


def test_activity_frontend_uses_normalized_events_without_html_injection():
    html = (ROOT / "templates" / "web_activity.html").read_text(encoding="utf-8")
    javascript = (ROOT / "static" / "web_activity.js").read_text(encoding="utf-8")

    assert 'id="activitySearch"' in html
    assert 'id="activityNature"' in html
    assert 'id="captchaMetric"' in html
    assert 'id="httpErrorMetric"' in html
    assert 'value="captcha"' in html
    assert 'value="http_error"' in html
    assert 'value="price"' in html and 'value="stock"' in html
    assert "Journal d’audit" in html
    assert "conservées pendant un an" in html
    assert "HTTP 404" in html
    assert 'id="activityCapabilities"' in html
    assert "/api/shops/activity" in javascript
    assert "natureCounts" in javascript
    assert "title.textContent = event.title" in javascript
    assert 'event.outcome === "pending"' in javascript
    assert '"En cours"' in javascript
    assert "textContent = item.explanation" in javascript
    assert "textContent = item.stateLabel" in javascript


def test_shop_overview_frontend_uses_real_shop_counts_and_health():
    html = (ROOT / "templates" / "web_shop_overview.html").read_text(encoding="utf-8")
    javascript = (ROOT / "static" / "web_shop_overview.js").read_text(encoding="utf-8")

    assert 'id="listingMetric"' in html
    assert 'id="reviewMetric"' in html
    assert 'id="shopHealth"' in html
    assert 'id="supplierAvailability"' in html
    assert 'id="sellingLimitOverview"' in html
    assert 'id="refreshSellingLimitOverview"' in html
    assert "payload.supplierAvailability" in javascript
    assert "renderSellingLimit(payload.sellingLimit)" in javascript
    assert "/api/shops/settings/selling-limit/refresh" in javascript
    assert "refreshSellingLimitOverview(true)" in javascript
    assert "60 * 60 * 1000" in javascript
    assert "/api/shops/overview" in javascript
    assert "payload.counts.discoveredListings" in javascript
    assert "recentListingUrl(product)" in javascript
    assert "URLSearchParams({ search: value" in javascript
    assert 'data-shop-name="{{ shop_name }}"' in html
    assert 'textContent = shopLabel' in javascript
    assert 'Shop #${shopId} · ${payload.enrollmentMode}' not in javascript
    assert "listings_page', shop_id=shop_id) }}#unmonitored" in html
    assert "listings_page', shop_id=shop_id) }}#issues" in html


def test_listings_frontend_exposes_supplier_filter_without_a_second_tool_row():
    html = (ROOT / "templates" / "web_listings.html").read_text(encoding="utf-8")
    javascript = (ROOT / "static" / "web_listings.js").read_text(encoding="utf-8")

    assert 'id="supplierFilter"' in html
    assert html.count('class="listing-tools"') == 1
    assert "supplierHost: supplier.value" in javascript
    assert 'id="showAllListings"' in html
    assert "applyListingDeepLink()" in javascript
    assert 'parameters.get("search")' in javascript
    assert 'unmonitored: "untracked"' in javascript
    assert 'issues: "issues"' in javascript
    assert "function applyListingHash()" in javascript
    assert 'window.addEventListener("hashchange"' in javascript


def test_settings_frontend_explains_multiplier_and_uses_persisted_api():
    html = (ROOT / "templates" / "web_settings.html").read_text(encoding="utf-8")
    javascript = (ROOT / "static" / "web_settings.js").read_text(encoding="utf-8")

    assert "This is not a percentage" in html
    assert 'id="defaultPricingMode"' in html
    assert 'id="defaultAmount"' in html
    assert "Percentage" in html
    assert "Managed" in html
    assert 'id="defaultQuantity"' in html
    assert 'id="defaultQuantity" type="number" readonly' in html
    assert 'id="shopName"' in html
    assert 'id="sellingLimitGuard"' in html
    assert "Locations and pricing" in html
    assert 'id="itemLocationTabs"' in html
    assert "/api/shops/settings" in javascript
    assert 'section.hidden = location.marketplaceId !== selectedMarketplaceId' in javascript
    assert "selectMarketplace(location.marketplaceId)" in javascript
    assert 'tab.dataset.localAction = "true"' in javascript
    assert "Address synced" in javascript
    assert "marketplace-settings-group" in javascript
    assert "defaultPricingMode" in javascript
    assert "marginCoefficient" in javascript
    assert "marginBase" in javascript
    assert "collectMarketplaceProfitSettings" in javascript
    assert "marketplaceProfitSettings" in javascript
    assert "Shipping delay (business days)" in javascript
    assert "Minimum confidence" in javascript
    assert "Default strategy for new listings" in javascript
    assert "defaultStockMode" in javascript
    assert "collectMarketplaceStockSettings" in javascript
    assert "marketplaceStockSettings" in javascript
    assert "sellingLimitGuard: sellingLimitGuard.value" in javascript
    assert "sellingLimitCurrency" in javascript
    assert "/api/shops/settings/selling-limit/refresh" in javascript


def test_onboarding_frontend_guides_api_enrollment_until_write_validation():
    html = (ROOT / "templates" / "web_onboarding.html").read_text(encoding="utf-8")
    javascript = (ROOT / "static" / "web_onboarding.js").read_text(encoding="utf-8")

    assert 'id="connectEbay"' in html
    assert "verified FR/DE inventory-location template" in html
    assert 'id="defaultMarketplace"' in html
    assert 'id="marketplaceConfigForm"' in html
    assert 'id="confirmApiWrites"' in html
    assert 'id="activateApiWrites"' in html
    assert 'id="businessPoliciesLink"' in html
    assert "https://www.ebay.fr/sh/str/business-policies" in html
    assert "Configure API inventory location" in html
    assert 'id="logoutButton"' in html
    assert 'aria-live="polite"' in html
    assert "Import CSV" not in html
    assert "/api/shops/onboarding/connect" in javascript
    assert "/api/shops/onboarding/status" in javascript
    assert "/api/shops/onboarding/recheck-resources" in javascript
    assert "/api/shops/onboarding/default-marketplace" in javascript
    assert "/api/shops/onboarding/marketplace-config" in javascript
    assert "/api/shops/onboarding/activate-api" in javascript
    assert "/api/auth/logout" in javascript
    assert "canActivateApiWrites" in javascript
    assert "ENABLE-API-WRITES-" in javascript
    assert "Waiting for eBay consent" in javascript
    assert "setTimeout(loadStatus, 3000)" in javascript
    assert "renderNextAction" in javascript
    assert "businessPolicyUrls" in javascript
    assert "resources.actionsRequired" in javascript
    assert "Configure the dispatch address in Workspace settings" in javascript
    assert 'onboarding.steps.find((step) => step.state !== "complete")' in javascript
