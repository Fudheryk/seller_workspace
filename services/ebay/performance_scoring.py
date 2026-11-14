"""Pure, explainable scoring for eBay listing performance.

The module deliberately knows nothing about SQLite, Flask or Activity.  Its
constants are the single source of truth for the diagnostic assumptions.  The
weights and Bayesian priors are starting hypotheses, not calibrated measures
of objective listing quality.
"""

from __future__ import annotations

from datetime import date, datetime, time, timezone
from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP


SCORE_WINDOW_DAYS = 180
PRICE_RESET_PCT = Decimal("0.15")
AVAILABILITY_FRESHNESS_SECONDS = 4 * 60 * 60 + 30 * 60
MIN_DAILY_AVAILABILITY_COVERAGE = Decimal("0.75")
MIN_METRIC_COVERAGE = Decimal("0.50")
PARTIAL_HISTORY_MONTH_DAYS = 30

# Initial, deliberately uncalibrated assumptions.
BASE_WEIGHTS = {"visibility": Decimal("0.25"), "attractiveness": Decimal("0.30"), "conversion": Decimal("0.45")}
K_ATTRACTIVENESS = Decimal("200")
K_CONVERSION = Decimal("100")
CONVERSION_FULL_WEIGHT_VIEWS = Decimal("100")

CATEGORY_COHORT_MIN = 5
MARKETPLACE_COHORT_MIN = 10
LOW_SCORE_THRESHOLD = 35
NON_WEAK_ATTRACTIVENESS_THRESHOLD = 35
MIN_BOTTLENECK_CONVERSION_WEIGHT = Decimal("0.15")
REVIEW_MIN_AVAILABILITY = Decimal("0.80")
REVIEW_CHANGE_FREE_DAYS = 60
NEW_LISTING_DAYS = 90

CONFIDENCE_HIGH_STOCK_DAYS = 90
CONFIDENCE_HIGH_VIEWS = Decimal("300")
CONFIDENCE_HIGH_IMPRESSIONS = Decimal("1000")
CONFIDENCE_MEDIUM_STOCK_DAYS = 30
CONFIDENCE_MEDIUM_VIEWS = Decimal("100")
CONFIDENCE_MEDIUM_IMPRESSIONS = Decimal("300")
CONFIDENCE_FORCE_LOW_STOCK_DAYS = 14

# Proposed source pairs. They are documented here but are not collected in
# this phase; changing getTrafficReport requires a separate authorization.
INTERNAL_CHANNELS = {
    "search": ("LISTING_IMPRESSION_SEARCH_RESULTS_PAGE", "LISTING_VIEWS_SOURCE_SEARCH_RESULTS_PAGE"),
    "store": ("LISTING_IMPRESSION_STORE", "LISTING_VIEWS_SOURCE_STORE"),
}


def daily_availability(intervals: list[dict], days: list[str]) -> dict[str, dict]:
    """Classify UTC days from fresh confirmed state intervals.

    Each durable tracking row covers ``created`` through ``updated`` plus the
    4 h 30 freshness tolerance, but never crosses the next state observation.
    A day is known only when the union covers at least 75 % of that day.  On a
    mixed day, the state covering the largest confirmed duration wins; an
    exact tie stays unknown.
    """

    ordered = sorted(
        (
            {
                "available": bool(item.get("available")),
                "created": int(item.get("created") or 0),
                "updated": max(int(item.get("created") or 0), int(item.get("updated") or 0)),
            }
            for item in intervals
            if int(item.get("created") or 0) > 0
        ),
        key=lambda item: item["created"],
    )
    spans = []
    for index, item in enumerate(ordered):
        end = item["updated"] + AVAILABILITY_FRESHNESS_SECONDS
        if index + 1 < len(ordered):
            end = min(end, ordered[index + 1]["created"])
        if end > item["created"]:
            spans.append((item["created"], end, item["available"]))
    result = {}
    for text in days:
        current = date.fromisoformat(text)
        day_start = int(datetime.combine(current, time.min, tzinfo=timezone.utc).timestamp())
        day_end = day_start + 86400
        boundaries = {day_start, day_end}
        for start, end, _available in spans:
            if start < day_end and end > day_start:
                boundaries.add(max(start, day_start))
                boundaries.add(min(end, day_end))
        points = sorted(boundaries)
        available_seconds = unavailable_seconds = 0
        for left, right in zip(points, points[1:]):
            matching = [span for span in spans if span[0] <= left and span[1] >= right]
            if not matching:
                continue
            state = max(matching, key=lambda span: span[0])[2]
            if state:
                available_seconds += right - left
            else:
                unavailable_seconds += right - left
        covered = available_seconds + unavailable_seconds
        coverage = Decimal(covered) / Decimal(86400)
        known = coverage >= MIN_DAILY_AVAILABILITY_COVERAGE and available_seconds != unavailable_seconds
        result[text] = {
            "known": known,
            "available": known and available_seconds > unavailable_seconds,
            "coverage": float(coverage),
            "availableSeconds": available_seconds,
            "unavailableSeconds": unavailable_seconds,
        }
    return result


def _decimal(value: object, default: str = "0") -> Decimal:
    try:
        return Decimal(str(value))
    except Exception:
        return Decimal(default)


def percentile(value: Decimal, cohort: list[Decimal], *, force_zero: bool = False) -> int:
    """Mid-rank percentile; only V keeps the explicit observed-zero rule."""

    if not cohort:
        raise ValueError("a percentile requires a cohort")
    if force_zero and value == 0:
        return 0
    below = sum(candidate < value for candidate in cohort)
    equal = sum(candidate == value for candidate in cohort)
    result = (Decimal(below) + Decimal(equal) / 2) * Decimal(100) / Decimal(len(cohort))
    return int(result.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def bayesian_rate(successes: Decimal, trials: Decimal, prior_rate: Decimal, strength: Decimal) -> Decimal:
    if trials < 0 or successes < 0 or strength < 0:
        raise ValueError("Bayesian inputs cannot be negative")
    denominator = trials + strength
    return Decimal(0) if denominator == 0 else (successes + strength * prior_rate) / denominator


def effective_weights(available: set[str], total_views: Decimal) -> dict[str, Decimal]:
    """Redistribute missing components, then reduce C on low view volume."""

    known = {name for name in available if name in BASE_WEIGHTS}
    if len(known) < 2:
        return {}
    base_total = sum((BASE_WEIGHTS[name] for name in known), Decimal(0))
    weights = {name: BASE_WEIGHTS[name] / base_total for name in known}
    if "conversion" in weights:
        prior = weights["conversion"]
        factor = min(Decimal(1), max(Decimal(0), total_views) / CONVERSION_FULL_WEIGHT_VIEWS)
        weights["conversion"] = prior * factor
        removed = prior - weights["conversion"]
        recipients = [name for name in known if name != "conversion"]
        recipient_total = sum((weights[name] for name in recipients), Decimal(0))
        if removed and recipient_total:
            for name in recipients:
                weights[name] += removed * weights[name] / recipient_total
    total = sum(weights.values(), Decimal(0))
    return {name: value / total for name, value in weights.items()} if total else {}


def _confidence(record: dict, *, partial: bool, proxy_units: bool) -> str:
    stock_days = int(record.get("inStockDays") or 0)
    views = _decimal(record.get("viewsTotal"))
    impressions = _decimal(record.get("impressionsInternal"))
    if stock_days < CONFIDENCE_FORCE_LOW_STOCK_DAYS:
        return "low"
    if stock_days >= CONFIDENCE_HIGH_STOCK_DAYS and (
        views >= CONFIDENCE_HIGH_VIEWS or impressions >= CONFIDENCE_HIGH_IMPRESSIONS
    ):
        level = "high"
    elif stock_days >= CONFIDENCE_MEDIUM_STOCK_DAYS and (
        views >= CONFIDENCE_MEDIUM_VIEWS or impressions >= CONFIDENCE_MEDIUM_IMPRESSIONS
    ):
        level = "medium"
    else:
        level = "low"
    if (partial or proxy_units) and level == "high":
        return "medium"
    return level


def _unavailable(record: dict, reason: str) -> dict:
    result = {
        "state": "unavailable",
        "label": "—",
        "reason": reason,
        "reasons": list(dict.fromkeys([reason, *(record.get("reasons") or [])])),
        "windowDaysUsed": int(record.get("windowDaysUsed") or 0),
        "historyPartial": int(record.get("windowDaysUsed") or 0) < SCORE_WINDOW_DAYS,
        "availabilityRate": record.get("availabilityRate"),
        "availabilityCoverage": record.get("availabilityCoverage"),
        "anomalies": list(record.get("anomalies") or []),
        **_window_context(record),
    }
    if reason == "EBAY_RESTRICTION_ACTIVE":
        result.update({
            "status": "EBAY_RESTRICTION_ACTIVE",
            "restrictionSubstatus": str(record.get("restrictionSubstatus") or "correctable"),
            "bottleneck": None,
            "bottleneckId": None,
            "reviewCandidate": False,
            "restrictionClearanceCandidate": bool(record.get("restrictionClearanceCandidate")),
        })
    return result


def _window_context(record: dict) -> dict:
    """Keep analysis-window evidence intact across the scoring boundary."""

    exclusion_counts: dict[str, int] = {}
    for reasons in (record.get("exclusionReasonsByDay") or {}).values():
        for reason in set(reasons or ()):
            code = str(reason or "")
            if code:
                exclusion_counts[code] = exclusion_counts.get(code, 0) + 1
    return {
        "listingAgeDays": record.get("listingAgeDays"),
        "collectedDays": record.get("collectedDays"),
        "eligibleDays": record.get("eligibleDays"),
        "analyzedDays": record.get("analyzedDays"),
        "windowStart": record.get("windowStart"),
        "windowEnd": record.get("windowEnd"),
        "windowReductionReasons": list(record.get("windowReductionReasons") or []),
        "exclusionReasonCounts": exclusion_counts,
    }


def _prepare_record(source: dict) -> dict:
    """Aggregate optional per-day source metrics and reject incoherent A days."""

    record = dict(source)
    days = source.get("attractivenessDays")
    if not isinstance(days, list):
        return record
    successes = trials = Decimal(0)
    anomalies = list(record.get("anomalies") or [])
    valid_days = 0
    for item in days:
        if not isinstance(item, dict) or item.get("quality", "observed") != "observed":
            continue
        impressions = _decimal(item.get("impressions"))
        views = _decimal(item.get("views"))
        if views > impressions:
            anomalies.append({
                "code": "INTERNAL_VIEWS_EXCEED_IMPRESSIONS",
                "day": str(item.get("day") or ""),
                "viewsInternal": format(views, "f"),
                "impressionsInternal": format(impressions, "f"),
            })
            continue
        successes += views
        trials += impressions
        valid_days += 1
    record["viewsInternal"] = successes
    record["impressionsInternalForCtr"] = trials
    record["anomalies"] = anomalies
    available = set(record.get("availableComponents") or ())
    coverage = Decimal(valid_days) / Decimal(len(days)) if days else Decimal(0)
    record["attractivenessCoverage"] = float(coverage)
    if valid_days and trials > 0 and coverage >= MIN_METRIC_COVERAGE:
        available.add("attractiveness")
    else:
        available.discard("attractiveness")
    record["availableComponents"] = sorted(available)
    return record


def _cohort_for(record: dict, candidates: list[dict]) -> tuple[list[dict], str]:
    market = str(record.get("marketplaceId") or "")
    category = str(record.get("categoryId") or "")
    category_rows = [
        item for item in candidates
        if category and item.get("marketplaceId") == market and str(item.get("categoryId") or "") == category
    ]
    if len(category_rows) >= CATEGORY_COHORT_MIN:
        return category_rows, "category"
    market_rows = [item for item in candidates if item.get("marketplaceId") == market]
    return (market_rows, "marketplace") if len(market_rows) >= MARKETPLACE_COHORT_MIN else ([], "")


def _component(name: str, raw: Decimal, smoothed: Decimal | None, score: int, weight: Decimal) -> dict:
    return {
        "id": name,
        "label": {"visibility": "Visibilité", "attractiveness": "Attractivité", "conversion": "Conversion"}[name],
        "score": score,
        "raw": format(raw, "f"),
        "smoothed": None if smoothed is None else format(smoothed, "f"),
        "weight": float(weight),
    }


def score_listings(records: list[dict]) -> dict[str, dict]:
    """Score already-aggregated listing records without any side effect."""

    records = [_prepare_record(record) for record in records]
    results: dict[str, dict] = {}
    candidates = []
    for record in records:
        item_id = str(record.get("ebayId") or "")
        blocking = str(record.get("blockingReason") or "")
        if blocking:
            results[item_id] = _unavailable(record, blocking)
            continue
        available = set(record.get("availableComponents") or ())
        if len(available) < 2:
            results[item_id] = _unavailable(record, "COMPONENTS_INSUFFICIENT")
            continue
        candidates.append(record)

    for record in candidates:
        item_id = str(record["ebayId"])
        cohort, cohort_kind = _cohort_for(record, candidates)
        if not cohort:
            results[item_id] = _unavailable(record, "COHORT_TOO_SMALL")
            continue
        available = set(record["availableComponents"])
        partial = available != set(BASE_WEIGHTS)
        weights = effective_weights(available, _decimal(record.get("viewsTotal")))
        components = []

        if "visibility" in available:
            raw = _decimal(record.get("visibilityRate"))
            values = [_decimal(item.get("visibilityRate")) for item in cohort if "visibility" in set(item.get("availableComponents") or ())]
            components.append(_component("visibility", raw, None, percentile(raw, values, force_zero=True), weights["visibility"]))

        if "attractiveness" in available:
            cohort_success = sum((_decimal(item.get("viewsInternal")) for item in cohort if "attractiveness" in set(item.get("availableComponents") or ())), Decimal(0))
            cohort_trials = sum((_decimal(item.get("impressionsInternalForCtr")) for item in cohort if "attractiveness" in set(item.get("availableComponents") or ())), Decimal(0))
            prior = Decimal(0) if cohort_trials == 0 else cohort_success / cohort_trials
            smoothed_values = [
                bayesian_rate(_decimal(item.get("viewsInternal")), _decimal(item.get("impressionsInternalForCtr")), prior, K_ATTRACTIVENESS)
                for item in cohort if "attractiveness" in set(item.get("availableComponents") or ())
            ]
            raw_trials = _decimal(record.get("impressionsInternalForCtr"))
            raw_success = _decimal(record.get("viewsInternal"))
            raw = Decimal(0) if raw_trials == 0 else raw_success / raw_trials
            smoothed = bayesian_rate(raw_success, raw_trials, prior, K_ATTRACTIVENESS)
            components.append(_component("attractiveness", raw, smoothed, percentile(smoothed, smoothed_values), weights["attractiveness"]))

        if "conversion" in available:
            cohort_success = sum((_decimal(item.get("transactions")) for item in cohort if "conversion" in set(item.get("availableComponents") or ())), Decimal(0))
            cohort_trials = sum((_decimal(item.get("viewsTotal")) for item in cohort if "conversion" in set(item.get("availableComponents") or ())), Decimal(0))
            prior = Decimal(0) if cohort_trials == 0 else cohort_success / cohort_trials
            smoothed_values = [
                bayesian_rate(_decimal(item.get("transactions")), _decimal(item.get("viewsTotal")), prior, K_CONVERSION)
                for item in cohort if "conversion" in set(item.get("availableComponents") or ())
            ]
            trials = _decimal(record.get("viewsTotal"))
            successes = _decimal(record.get("transactions"))
            raw = Decimal(0) if trials == 0 else successes / trials
            smoothed = bayesian_rate(successes, trials, prior, K_CONVERSION)
            components.append(_component("conversion", raw, smoothed, percentile(smoothed, smoothed_values), weights["conversion"]))
        else:
            prior = Decimal(0)

        score = int(sum(Decimal(component["score"]) * weights[component["id"]] for component in components).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        confidence = _confidence(record, partial=partial, proxy_units=bool(record.get("conversionProxyUnits")))
        bottleneck = None
        if not partial and confidence in {"medium", "high"}:
            eligible_components = [
                component for component in components
                if component["id"] != "conversion" or _decimal(component["weight"]) > MIN_BOTTLENECK_CONVERSION_WEIGHT
            ]
            if eligible_components:
                bottleneck = min(eligible_components, key=lambda item: item["score"])["id"]

        status = ""
        active_days = record.get("activeDays")
        if active_days is None:
            status = "EXISTENCE_UNPROVEN"
        elif int(active_days) < NEW_LISTING_DAYS:
            status = "NOUVEAU"
        elif record.get("profitProtected"):
            status = "PROFIT_PROTECTED"
        elif record.get("supplierRisk"):
            status = "SUPPLIER_RISK"
        elif not partial and confidence == "high" and bottleneck == "conversion":
            required_views = int((Decimal(3) / max(prior, Decimal("0.005"))).to_integral_value(rounding=ROUND_CEILING))
            attraction = next((item for item in components if item["id"] == "attractiveness"), None)
            if (
                _decimal(record.get("viewsTotal")) >= required_views
                and _decimal(record.get("transactions")) == 0
                and attraction is not None and attraction["score"] >= NON_WEAK_ATTRACTIVENESS_THRESHOLD
                and _decimal(record.get("availabilityRate")) > REVIEW_MIN_AVAILABILITY
                and active_days is not None and int(active_days) >= NEW_LISTING_DAYS
                and not record.get("changedWithin60Days")
            ):
                status = "REVIEW_CANDIDATE"
        if not status and not partial and confidence in {"medium", "high"} and bottleneck in {"visibility", "attractiveness"}:
            status = "A_CORRIGER"
        if not status and score < LOW_SCORE_THRESHOLD and confidence in {"low", "medium"}:
            status = "A_SURVEILLER"
        if not status:
            status = "SCORE_PARTIEL_INFORMATIF" if partial else "SANS_SIGNAL_FORT"

        reasons = list(record.get("reasons") or [])
        if partial and "attractiveness" not in available:
            reasons.append("VIEWS_SOURCE_UNKNOWN")
        if record.get("conversionProxyUnits"):
            reasons.append("CONVERSION_PROXY_UNITS")
        warnings = []
        if partial and weights.get("visibility", Decimal(0)) > Decimal("0.70"):
            warnings.append("PARTIAL_VISIBILITY_DOMINANT")
        results[item_id] = {
            "state": "partial" if partial else "available",
            "label": f"{score}/100",
            "value": score,
            "partial": partial,
            "partialLabel": (
                "Visibilité (score partiel)"
                if partial and available == {"visibility", "conversion"}
                else ("Score partiel" if partial else None)
            ),
            "confidence": confidence,
            "bottleneck": {
                "visibility": "LOW_VISIBILITY",
                "attractiveness": "LOW_ATTRACTIVENESS",
                "conversion": "LOW_CONVERSION",
            }.get(bottleneck),
            "bottleneckId": bottleneck,
            "status": status,
            "cohort": cohort_kind,
            "cohortSize": len(cohort),
            "components": components,
            "effectiveWeights": {name: float(value) for name, value in weights.items()},
            "windowDaysUsed": int(record.get("windowDaysUsed") or 0),
            "historyPartial": int(record.get("windowDaysUsed") or 0) < SCORE_WINDOW_DAYS,
            "availabilityRate": record.get("availabilityRate"),
            "availabilityCoverage": record.get("availabilityCoverage"),
            "attractivenessCoverage": record.get("attractivenessCoverage"),
            "externalViewsShare": record.get("externalViewsShare"),
            "reasons": list(dict.fromkeys(reasons)),
            "warnings": warnings,
            "anomalies": list(record.get("anomalies") or []),
            **_window_context(record),
            "explanation": (
                "Visibilité partielle V+C ; pas un score global. "
                "Aucune action automatique. Poids et lissages initiaux non calibrés."
                if partial else
                "Indice relatif de diagnostic, sans action automatique. Poids et lissages initiaux non calibrés."
            ),
        }
    return results
