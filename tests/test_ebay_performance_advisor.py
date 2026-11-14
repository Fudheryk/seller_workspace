from datetime import date, timedelta

import projects.seller_workspace.services.ebay.performance_advisor as advisor
from projects.seller_workspace.services.ebay.performance_advisor import (
    analyze_price_effect,
    build_performance_advice,
    summarize_advice,
)


def test_performance_advisor_v1_rule_contract_is_frozen_during_feedback_period():
    assert {
        "ruleVersion": advisor.RULE_VERSION,
        "minimumAgeDays": advisor.MIN_AGE_DAYS,
        "minimumAvailability": str(advisor.MIN_AVAILABILITY),
        "minimumAvailabilityCoverage": str(advisor.MIN_AVAILABILITY_COVERAGE),
        "minimumVisibilityImpressions": str(advisor.MIN_VISIBILITY_IMPRESSIONS),
        "minimumAttractivenessViews": str(advisor.MIN_ATTRACTIVENESS_VIEWS),
        "minimumConversionViews": str(advisor.MIN_CONVERSION_VIEWS),
        "minimumCohortSize": advisor.MIN_COHORT_SIZE,
        "priceChangeRatio": str(advisor.PRICE_CHANGE_RATIO),
        "priceWindowDays": advisor.PRICE_WINDOW_DAYS,
        "priceSettlingDays": advisor.PRICE_SETTLING_DAYS,
        "minimumPriceWindowObservedDays": advisor.MIN_PRICE_WINDOW_OBSERVED_DAYS,
    } == {
        "ruleVersion": "performance-advisor-v1",
        "minimumAgeDays": 30,
        "minimumAvailability": "0.80",
        "minimumAvailabilityCoverage": "0.80",
        "minimumVisibilityImpressions": "300",
        "minimumAttractivenessViews": "10",
        "minimumConversionViews": "30",
        "minimumCohortSize": 10,
        "priceChangeRatio": "0.03",
        "priceWindowDays": 14,
        "priceSettlingDays": 2,
        "minimumPriceWindowObservedDays": 10,
    }


def _score(**overrides):
    value = {
        "state": "available",
        "cohortSize": 25,
        "components": [
            {"id": "visibility", "score": 70},
            {"id": "attractiveness", "score": 55},
            {"id": "conversion", "score": 10},
        ],
    }
    value.update(overrides)
    return value


def _record(**overrides):
    value = {
        "ebayId": "123",
        "activeDays": 120,
        "availabilityRate": 1,
        "availabilityCoverage": 1,
        "impressionsInternal": 800,
        "viewsTotal": 45,
        "transactions": 0,
        "blockingReason": "",
    }
    value.update(overrides)
    return value


def _price_timeline(*, low_volume=False):
    first = date(2026, 1, 1)
    result = []
    for offset in range(40):
        current = first + timedelta(days=offset)
        result.append({
            "day": current.isoformat(),
            "price": 100 if offset < 18 else 90,
            "impressions": 5 if low_volume else 30,
            "views": 1 if low_volume else 3,
        })
    return result


def test_price_effect_keeps_raw_counts_but_hides_fragile_percentages():
    effect = analyze_price_effect(_price_timeline(low_volume=True))

    assert effect["state"] == "available"
    assert effect["before"]["views"] == 14
    assert effect["after"]["views"] == 14
    assert "viewsChangePct" not in effect
    assert "impressionsChangePct" not in effect


def test_price_effect_marks_simultaneous_content_change_as_non_isolable():
    effect = analyze_price_effect(_price_timeline(), {"2026-01-20"})

    assert effect["state"] == "non_isolable"
    assert effect["concurrentChangeDays"] == ["2026-01-20"]


def test_new_listing_and_low_availability_never_receive_actionable_price_advice():
    recent = build_performance_advice(_record(activeDays=12), _score())
    unavailable = build_performance_advice(_record(availabilityRate=.6), _score())

    assert recent["code"] == "NEW_LISTING"
    assert recent["actionable"] is False
    assert unavailable["code"] == "STOCK_LIMITING"
    assert unavailable["actionable"] is False


def test_advisor_uses_listing_age_and_explains_window_reduction():
    advice = build_performance_advice(
        _record(
            listingAgeDays=12,
            activeDays=120,
            windowReductionReasons=[{"code": "PRICE_CHANGE", "day": "2026-11-01"}],
        ),
        _score(),
    )

    assert advice["code"] == "NEW_LISTING"
    assert advice["shortEvidence"] == "12 j depuis la publication"
    assert any("changement important de prix" in item for item in advice["caveats"])


def test_unsold_listing_routes_to_visibility_listing_or_price_by_observed_volume():
    visibility = build_performance_advice(_record(impressionsInternal=299, viewsTotal=2), _score())
    listing = build_performance_advice(_record(impressionsInternal=500, viewsTotal=8), _score())
    price = build_performance_advice(_record(impressionsInternal=500, viewsTotal=45), _score())

    assert (visibility["group"], visibility["code"]) == ("visibility", "BOOST_VISIBILITY")
    assert (listing["group"], listing["code"]) == ("listing", "IMPROVE_LISTING")
    assert (price["group"], price["code"]) == ("price", "REVIEW_PRICE")


def test_low_view_volume_is_reported_without_a_conversion_conclusion():
    advice = build_performance_advice(
        _record(impressionsInternal=700, viewsTotal=18), _score()
    )

    assert advice["code"] == "WATCH_LOW_VOLUME"
    assert advice["confidence"] == "low"
    assert advice["actionable"] is False


def test_existing_sales_are_not_turned_into_withdrawal_or_discount_advice():
    advice = build_performance_advice(_record(transactions=1), _score())

    assert advice["code"] == "KEEP_MONITORING"
    assert advice["actionable"] is False


def test_missing_ebay_view_sources_are_explained_instead_of_treated_as_zero():
    advice = build_performance_advice(
        _record(reasons=["VIEWS_SOURCE_UNKNOWN"]), _score()
    )

    assert any("sources détaillées de vues eBay" in item for item in advice["caveats"])


def test_summary_counts_actionable_groups_without_persisting_any_state():
    rows = [
        {"performanceAdvice": build_performance_advice(_record(), _score())},
        {"performanceAdvice": build_performance_advice(_record(impressionsInternal=100), _score())},
        {"performanceAdvice": build_performance_advice(_record(activeDays=4), _score())},
    ]

    summary = summarize_advice(rows)

    assert summary["actionable"] == 2
    assert summary["groups"]["price"] == 1
    assert summary["groups"]["visibility"] == 1
    assert summary["groups"]["watch"] == 1
