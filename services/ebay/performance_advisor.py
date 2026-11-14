"""Conservative, read-only recommendations for the listing performance page.

The advisor describes signals observed on one listing.  It deliberately does
not claim to measure market demand and never proposes or applies an exact
price.  Rules are versioned so a future recommendation journal can retain the
meaning of an old result.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation


RULE_VERSION = "performance-advisor-v1"
MIN_AGE_DAYS = 30
MIN_AVAILABILITY = Decimal("0.80")
MIN_AVAILABILITY_COVERAGE = Decimal("0.80")
MIN_VISIBILITY_IMPRESSIONS = Decimal("300")
MIN_ATTRACTIVENESS_VIEWS = Decimal("10")
MIN_CONVERSION_VIEWS = Decimal("30")
MIN_COHORT_SIZE = 10
PRICE_CHANGE_RATIO = Decimal("0.03")
PRICE_WINDOW_DAYS = 14
PRICE_SETTLING_DAYS = 2
MIN_PRICE_WINDOW_OBSERVED_DAYS = 10
UNAVAILABLE_PRICE = Decimal("9.99")


def performance_advice_id(ebay_id: object, advice: dict) -> str:
    """Stable identifier for one rule decision, not for its changing evidence."""

    effect = advice.get("priceEffect") or {}
    identity = {
        "ebayId": str(ebay_id or ""),
        "ruleVersion": str(advice.get("ruleVersion") or RULE_VERSION),
        "code": str(advice.get("code") or ""),
        "group": str(advice.get("group") or ""),
        "priceChangeDay": str(effect.get("changeDay") or ""),
    }
    encoded = json.dumps(identity, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:24]


def _number(value: object, default: Decimal = Decimal(0)) -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return default


def _component(score: dict, component_id: str) -> int | None:
    for item in score.get("components") or ():
        if item.get("id") == component_id:
            try:
                return int(item.get("score"))
            except (TypeError, ValueError):
                return None
    return None


def _sum_window(daily: list[dict], first: date, last: date) -> dict:
    selected = [item for item in daily if first <= date.fromisoformat(item["day"]) <= last]
    impressions = [item["impressions"] for item in selected if item.get("impressions") is not None]
    views = [item["views"] for item in selected if item.get("views") is not None]
    return {
        "firstDay": first.isoformat(),
        "lastDay": last.isoformat(),
        "impressions": int(sum((_number(value) for value in impressions), Decimal(0))),
        "views": int(sum((_number(value) for value in views), Decimal(0))),
        "impressionDays": len(impressions),
        "viewDays": len(views),
    }


def analyze_price_effect(daily: list[dict], concurrent_change_days: set[str] | None = None) -> dict:
    """Compare two 14-day windows around the latest meaningful price change.

    The first 48 hours after the change are excluded.  Raw counts are always
    returned; percentages are exposed only when both windows contain enough
    volume to avoid a persuasive percentage based on tiny numbers.
    """

    ordered = sorted(daily, key=lambda item: item["day"])
    previous_price: Decimal | None = None
    change: tuple[date, Decimal, Decimal] | None = None
    for item in ordered:
        if item.get("price") is None:
            continue
        current = _number(item["price"], Decimal(-1))
        if current <= 0 or current == UNAVAILABLE_PRICE:
            continue
        if previous_price is not None and previous_price > 0:
            ratio = abs(current - previous_price) / previous_price
            if ratio >= PRICE_CHANGE_RATIO:
                change = (date.fromisoformat(item["day"]), previous_price, current)
        previous_price = current
    if change is None:
        return {"state": "none", "ruleVersion": RULE_VERSION}

    change_day, before_price, after_price = change
    before_last = change_day - timedelta(days=1)
    before_first = before_last - timedelta(days=PRICE_WINDOW_DAYS - 1)
    after_first = change_day + timedelta(days=PRICE_SETTLING_DAYS)
    after_last = after_first + timedelta(days=PRICE_WINDOW_DAYS - 1)
    before = _sum_window(ordered, before_first, before_last)
    after = _sum_window(ordered, after_first, after_last)
    result = {
        "state": "available",
        "ruleVersion": RULE_VERSION,
        "changeDay": change_day.isoformat(),
        "beforePrice": format(before_price, "f"),
        "afterPrice": format(after_price, "f"),
        "priceChangePct": float((after_price / before_price - 1) * 100),
        "before": before,
        "after": after,
    }
    concurrent = sorted(
        day for day in (concurrent_change_days or set())
        if before_first.isoformat() <= day <= after_last.isoformat()
    )
    if concurrent:
        result.update({"state": "non_isolable", "concurrentChangeDays": concurrent})
        return result
    if min(before["impressionDays"], after["impressionDays"], before["viewDays"], after["viewDays"]) < MIN_PRICE_WINDOW_OBSERVED_DAYS:
        result["state"] = "insufficient"
        return result
    if before["impressions"] >= 300 and after["impressions"] >= 300:
        result["impressionsChangePct"] = (
            None if before["impressions"] == 0
            else round((after["impressions"] / before["impressions"] - 1) * 100, 1)
        )
    if before["views"] >= 20 and after["views"] >= 20:
        result["viewsChangePct"] = (
            None if before["views"] == 0
            else round((after["views"] / before["views"] - 1) * 100, 1)
        )
    return result


def _result(code: str, group: str, label: str, tone: str, confidence: str,
            evidence: str, summary: str, *, actionable: bool, reasons: list[str],
            caveats: list[str], price_effect: dict | None = None) -> dict:
    return {
        "code": code,
        "group": group,
        "label": label,
        "tone": tone,
        "confidence": confidence,
        "shortEvidence": evidence,
        "summary": summary,
        "actionable": actionable,
        "reasons": reasons,
        "caveats": caveats,
        "priceEffect": price_effect or {"state": "none", "ruleVersion": RULE_VERSION},
        "ruleVersion": RULE_VERSION,
    }


def build_performance_advice(record: dict, score: dict, price_effect: dict | None = None) -> dict:
    """Return one restrained, explainable recommendation for a listing."""

    effect = price_effect or {"state": "none", "ruleVersion": RULE_VERSION}
    age = record.get("listingAgeDays")
    if age is None:
        age = record.get("activeDays")
    availability = _number(record.get("availabilityRate"))
    availability_coverage = _number(record.get("availabilityCoverage"))
    impressions = _number(record.get("impressionsInternal"))
    views = _number(record.get("viewsTotal"))
    sales = _number(record.get("transactions"))
    cohort_size = int(score.get("cohortSize") or 0)
    common_caveats = ["Signal observé sur cette annonce, pas une mesure de la demande globale."]
    collection_gaps = {
        "VIEWS_SOURCE_UNKNOWN": "Les sources détaillées de vues eBay ne sont pas collectées sur toute la fenêtre ; l’attractivité peut rester vide.",
        "ATTRACTIVENESS_COVERAGE_LT_50": "Les sources détaillées de vues eBay couvrent moins de la moitié de la fenêtre.",
        "VIEWS_COVERAGE_LT_50": "Les vues eBay couvrent moins de la moitié de la fenêtre.",
        "VISIBILITY_COVERAGE_LT_50": "Les impressions eBay couvrent moins de la moitié de la fenêtre.",
        "FULFILLMENT_COVERAGE_LT_50": "Les ventes eBay couvrent moins de la moitié de la fenêtre.",
    }
    for reason in record.get("reasons") or ():
        message = collection_gaps.get(str(reason))
        if message and message not in common_caveats:
            common_caveats.append(message)
    reduction_messages = {
        "PRICE_CHANGE": "La fenêtre d’analyse commence au dernier changement important de prix ; les journées antérieures restent conservées.",
        "SOURCE_CHANGE": "La fenêtre d’analyse commence au dernier changement de fournisseur ; les journées antérieures restent conservées.",
        "RESTRICTION_CLEARED": "La fenêtre d’analyse commence à la levée de la dernière restriction eBay ; les journées antérieures restent conservées.",
    }
    for reduction in record.get("windowReductionReasons") or ():
        message = reduction_messages.get(str(reduction.get("code") or ""))
        if message and message not in common_caveats:
            common_caveats.append(message)

    if record.get("blockingReason") or score.get("state") not in {"available", "partial"}:
        return _result(
            "INSUFFICIENT_DATA", "insufficient", "Données insuffisantes", "muted", "none",
            "Mesures ou historique incomplets", "Aucune action n’est recommandée avec la couverture actuelle.",
            actionable=False, reasons=["Le score n’est pas calculable de façon fiable."],
            caveats=common_caveats, price_effect=effect,
        )
    if age is None:
        return _result(
            "AGE_UNKNOWN", "watch", "Ancienneté inconnue", "neutral", "low",
            "Ancienneté non déterminée",
            "La date de publication ou la présence en ligne n’est pas suffisamment établie.",
            actionable=False,
            reasons=["L’ancienneté de l’annonce n’est pas déterminée."],
            caveats=common_caveats, price_effect=effect,
        )
    if int(age) < MIN_AGE_DAYS:
        return _result(
            "NEW_LISTING", "watch", "Laisser mûrir", "neutral", "low",
            f"{int(age)} j depuis la publication", "L’annonce est trop récente pour distinguer une tendance du lancement.",
            actionable=False, reasons=[f"Ancienneté inférieure à {MIN_AGE_DAYS} jours."],
            caveats=common_caveats, price_effect=effect,
        )
    if availability_coverage < MIN_AVAILABILITY_COVERAGE or availability < MIN_AVAILABILITY:
        return _result(
            "STOCK_LIMITING", "watch", "Stock limitant", "warning", "low",
            f"{availability * 100:.0f} % disponible", "La disponibilité fournisseur limite l’interprétation des performances.",
            actionable=False, reasons=["Disponibilité ou couverture inférieure à 80 %."],
            caveats=common_caveats, price_effect=effect,
        )

    confidence = "high" if int(age) >= 90 and views >= 50 and cohort_size >= 20 else "medium"
    if int(age) < 90 or cohort_size < MIN_COHORT_SIZE:
        confidence = "low"
    if sales > 0:
        return _result(
            "KEEP_MONITORING", "watch", "À suivre", "neutral", confidence,
            f"{int(views)} vues · {int(sales)} vente(s)", "L’annonce convertit déjà ; aucun ajustement prioritaire n’est suggéré.",
            actionable=False, reasons=["Au moins une vente observée dans la fenêtre."],
            caveats=common_caveats, price_effect=effect,
        )
    if impressions < MIN_VISIBILITY_IMPRESSIONS:
        return _result(
            "BOOST_VISIBILITY", "visibility", "Gagner en visibilité", "info", confidence,
            f"{int(impressions)} impressions · 0 vente", "Le premier levier à examiner est l’exposition, pas une baisse de prix isolée.",
            actionable=True, reasons=["Moins de 300 impressions observées dans la fenêtre."],
            caveats=common_caveats, price_effect=effect,
        )
    if views < MIN_ATTRACTIVENESS_VIEWS:
        return _result(
            "IMPROVE_LISTING", "listing", "Revoir la fiche", "warning", confidence,
            f"{int(impressions)} impr. · {int(views)} vues", "L’annonce est exposée mais attire peu de visites ; examiner titre, image et positionnement.",
            actionable=True, reasons=["Exposition suffisante mais moins de 10 vues."],
            caveats=common_caveats, price_effect=effect,
        )
    if views < MIN_CONVERSION_VIEWS:
        return _result(
            "WATCH_LOW_VOLUME", "watch", "Encore trop tôt", "neutral", "low",
            f"{int(impressions)} impr. · {int(views)} vues", "Un intérêt est visible, mais le volume de vues est trop faible pour conclure sur la conversion.",
            actionable=False, reasons=["Moins de 30 vues : une variation en pourcentage serait fragile."],
            caveats=common_caveats, price_effect=effect,
        )

    reasons = [f"{int(views)} vues sans vente observée."]
    caveats = list(common_caveats)
    if effect.get("state") == "non_isolable":
        caveats.append("Un autre changement proche empêche d’isoler l’effet du prix.")
    elif effect.get("state") == "insufficient":
        caveats.append("Les fenêtres avant/après prix ne sont pas encore assez complètes.")
    elif effect.get("state") == "available":
        reasons.append("Une comparaison brute avant/après le dernier changement de prix est disponible.")
    return _result(
        "REVIEW_PRICE", "price", "Examiner le prix", "opportunity", confidence,
        f"{int(views)} vues · 0 vente", "L’annonce reçoit des visites sans convertir ; simuler un prix reste pertinent, avec le prix plancher du shop.",
        actionable=True, reasons=reasons, caveats=caveats, price_effect=effect,
    )


def summarize_advice(rows: list[dict]) -> dict:
    groups = {name: 0 for name in ("opportunity", "price", "listing", "visibility", "watch", "insufficient")}
    actionable = 0
    for row in rows:
        advice = row.get("performanceAdvice") or {}
        group = str(advice.get("group") or "insufficient")
        groups[group] = groups.get(group, 0) + 1
        actionable += int(advice.get("actionable") is True)
    return {
        "total": len(rows),
        "actionable": actionable,
        "groups": groups,
        "ruleVersion": RULE_VERSION,
    }
