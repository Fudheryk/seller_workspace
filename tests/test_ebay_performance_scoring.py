from __future__ import annotations

from decimal import Decimal
from datetime import date, datetime, timedelta, timezone
import sqlite3

import pytest

from projects.seller_workspace.services.ebay.performance_scoring import (
    daily_availability,
    effective_weights,
    score_listings,
)


def _record(index: int, **changes) -> dict:
    record = {
        "ebayId": str(1000 + index),
        "marketplaceId": "EBAY_DE",
        "categoryId": "tools",
        "availableComponents": ["visibility", "attractiveness", "conversion"],
        "visibilityRate": Decimal(10 + index),
        "impressionsInternal": Decimal(1000 + index * 20),
        "impressionsInternalForCtr": Decimal(1000),
        "viewsInternal": Decimal(100),
        "viewsTotal": Decimal(200 + index),
        "transactions": Decimal(2),
        "inStockDays": 100,
        "availabilityRate": Decimal("0.95"),
        "windowDaysUsed": 180,
        "activeDays": 200,
        "changedWithin60Days": False,
    }
    record.update(changes)
    return record


def _scores(target: dict, others: list[dict] | None = None) -> dict:
    cohort = others or [_record(index) for index in range(1, 10)]
    return score_listings([target, *cohort])


def _component(score: dict, name: str) -> dict:
    return next(item for item in score["components"] if item["id"] == name)


def _window_record(*, ebay_id: str, in_stock_days: int, observed_days: int, impressions: str = "10") -> dict:
    """Build one production aggregation input with fresh in-stock days."""

    from projects.seller_workspace.services.ebay.performance_collection import _score_window_records

    first = date(2026, 6, 1)
    days = [(first + timedelta(days=index)).isoformat() for index in range(in_stock_days)]
    observed = set(days[:observed_days])
    start = int(datetime.combine(first, datetime.min.time(), tzinfo=timezone.utc).timestamp())
    end = int(
        datetime.combine(first + timedelta(days=in_stock_days), datetime.min.time(), tzinfo=timezone.utc).timestamp()
    )
    metrics = {}
    transactions = {}
    for day in observed:
        metrics[(ebay_id, day, "impressions")] = (impressions, "observed")
        metrics[(ebay_id, day, "views")] = ("10", "observed")
        metrics[(ebay_id, day, "units_sold")] = ("1", "observed")
        transactions[(ebay_id, day)] = 1
    return _score_window_records(
        catalog={
            ebay_id: {
                "ebayId": ebay_id,
                "marketplaceId": "EBAY_DE",
                "categoryId": "tools",
                "productId": 7,
            }
        },
        score_days=days,
        eligibility={(ebay_id, day): True for day in days},
        metrics=metrics,
        availability_history={
            7: [{"available": True, "created": start, "updated": end}]
        },
        transactions=transactions,
        starts={},
        price_resets={},
        source_resets={},
        recent_changes=set(),
        traffic_readings={("EBAY_DE", day): "validated" for day in days},
        end_day=first + timedelta(days=in_stock_days - 1),
    )[0]


def test_same_click_rate_keeps_same_attractiveness_despite_different_impressions():
    first = _record(20, ebayId="a", impressionsInternalForCtr=100, viewsInternal=10)
    second = _record(21, ebayId="b", impressionsInternalForCtr=1000, viewsInternal=100)
    scores = score_listings([first, second, *[_record(index) for index in range(1, 9)]])
    assert _component(scores["a"], "attractiveness")["score"] == _component(scores["b"], "attractiveness")["score"]


def test_external_views_do_not_change_attractiveness_but_change_conversion():
    first = _record(20, ebayId="a", viewsTotal=100, transactions=1)
    second = _record(21, ebayId="b", viewsTotal=1000, transactions=1)
    scores = score_listings([first, second, *[_record(index) for index in range(1, 9)]])
    assert _component(scores["a"], "attractiveness")["score"] == _component(scores["b"], "attractiveness")["score"]
    assert _component(scores["a"], "conversion")["smoothed"] != _component(scores["b"], "conversion")["smoothed"]


def test_missing_view_sources_produces_a_labelled_partial_score_without_bottleneck():
    target = _record(20, availableComponents=["visibility", "conversion"], viewsTotal=20)
    cohort = [_record(index, availableComponents=["visibility", "conversion"], viewsTotal=20 + index) for index in range(1, 10)]
    score = _scores(target, cohort)[target["ebayId"]]
    assert score["state"] == "partial"
    assert score["partialLabel"] == "Visibilité (score partiel)"
    assert "pas un score global" in score["explanation"]
    assert score["confidence"] != "high"
    assert score["bottleneck"] is None
    assert "VIEWS_SOURCE_UNKNOWN" in score["reasons"]
    assert abs(sum(score["effectiveWeights"].values()) - 1) < 1e-9


def test_components_insufficient_requires_fewer_than_two_components():
    target = _record(20, availableComponents=["visibility"])
    assert _scores(target)[target["ebayId"]]["reason"] == "COMPONENTS_INSUFFICIENT"


def test_incoherent_attractiveness_day_is_excluded_and_returned_as_anomaly():
    target = _record(
        20,
        attractivenessDays=[
            {"day": "2026-10-01", "impressions": 10, "views": 12},
            {"day": "2026-10-02", "impressions": 20, "views": 2},
        ],
    )
    score = _scores(target)[target["ebayId"]]
    attraction = _component(score, "attractiveness")
    assert Decimal(attraction["raw"]) == Decimal("0.1")
    assert score["anomalies"][0]["code"] == "INTERNAL_VIEWS_EXCEED_IMPRESSIONS"


def test_attractiveness_requires_half_of_in_stock_days_but_missing_is_not_zero():
    target = _record(
        20,
        availableComponents=["visibility", "conversion"],
        attractivenessDays=[
            {"day": "2026-10-01", "quality": "observed", "impressions": 20, "views": 2},
            {"day": "2026-10-02", "quality": "missing"},
            {"day": "2026-10-03", "quality": "missing"},
        ],
    )
    score = _scores(target)[target["ebayId"]]
    assert score["partial"] is True
    assert all(component["id"] != "attractiveness" for component in score["components"])
    assert score["attractivenessCoverage"] == pytest.approx(1 / 3)


def test_bayesian_conversion_is_continuous_between_299_and_300_zero_sale_views():
    first = _record(20, ebayId="a", viewsTotal=299, transactions=0)
    second = _record(21, ebayId="b", viewsTotal=300, transactions=0)
    scores = score_listings([first, second, *[_record(index) for index in range(1, 9)]])
    a = Decimal(_component(scores["a"], "conversion")["smoothed"])
    b = Decimal(_component(scores["b"], "conversion")["smoothed"])
    assert abs(a - b) < Decimal("0.0001")


def test_reference_weights_at_twenty_views():
    weights = effective_weights({"visibility", "attractiveness", "conversion"}, Decimal(20))
    assert weights["conversion"] == Decimal("0.09")
    assert abs(weights["visibility"] - Decimal("0.41363636")) < Decimal("0.000001")
    assert abs(weights["attractiveness"] - Decimal("0.49636364")) < Decimal("0.000001")
    assert sum(weights.values()) == 1


def test_availability_requires_75_percent_fresh_daily_coverage():
    day = "2026-10-01"
    start = 1790805600  # 2026-10-01 00:00 UTC
    complete = daily_availability([{"available": 1, "created": start, "updated": start + 18 * 3600}], [day])[day]
    short = daily_availability([{"available": 1, "created": start, "updated": start + 10 * 3600}], [day])[day]
    assert complete["known"] is True
    assert complete["available"] is True
    assert short["known"] is False


def test_category_then_marketplace_then_small_cohort():
    category = _scores(_record(20))[_record(20)["ebayId"]]
    assert category["cohort"] == "category"
    target = _record(20, categoryId="lonely")
    market = _scores(target)[target["ebayId"]]
    assert market["cohort"] == "marketplace"
    small = score_listings([target, *[_record(index) for index in range(1, 5)]])[target["ebayId"]]
    assert small["reason"] == "COHORT_TOO_SMALL"


def test_partial_score_never_produces_correction_or_review_status():
    target = _record(
        20,
        availableComponents=["visibility", "conversion"],
        visibilityRate=0,
        viewsTotal=1000,
        transactions=0,
    )
    cohort = [_record(index, availableComponents=["visibility", "conversion"]) for index in range(1, 10)]
    score = _scores(target, cohort)[target["ebayId"]]
    assert score["bottleneck"] is None
    assert score["status"] not in {"A_CORRIGER", "REVIEW_CANDIDATE"}


def test_observed_visibility_zero_is_zero_but_smoothed_rates_are_not_forced_zero():
    target = _record(20, visibilityRate=0, transactions=0)
    score = _scores(target)[target["ebayId"]]
    assert _component(score, "visibility")["score"] == 0
    assert Decimal(_component(score, "conversion")["smoothed"]) > 0


def test_missing_in_stock_day_changes_visibility_coverage_but_not_visibility_rate():
    complete = _window_record(ebay_id="complete", in_stock_days=1, observed_days=1)
    with_missing = _window_record(ebay_id="missing", in_stock_days=2, observed_days=1)

    assert complete["visibilityRate"] == with_missing["visibilityRate"] == Decimal("10")
    assert complete["metricCoverage"]["impressions"] == 1.0
    assert with_missing["metricCoverage"]["impressions"] == 0.5


def test_same_observed_traffic_at_full_and_51_percent_coverage_keeps_v_and_does_not_raise_confidence():
    full = _window_record(ebay_id="full", in_stock_days=51, observed_days=51)
    low = _window_record(ebay_id="low", in_stock_days=100, observed_days=51)
    cohort = [
        {**full, "ebayId": f"cohort-{index}", "visibilityRate": Decimal(5 + index)}
        for index in range(8)
    ]
    scores = score_listings([full, low, *cohort])
    confidence_rank = {"low": 0, "medium": 1, "high": 2}

    assert full["visibilityRate"] == low["visibilityRate"] == Decimal("10")
    assert full["metricCoverage"]["impressions"] == 1.0
    assert low["metricCoverage"]["impressions"] == 0.51
    assert confidence_rank[scores["low"]["confidence"]] <= confidence_rank[scores["full"]["confidence"]]


def test_observed_zero_impressions_remains_zero_visibility():
    record = _window_record(ebay_id="zero", in_stock_days=1, observed_days=1, impressions="0")

    assert record["metricCoverage"]["impressions"] == 1.0
    assert record["visibilityRate"] == Decimal(0)
    assert "visibility" in record["availableComponents"]


def test_score_anomaly_audit_is_explicit_and_deduplicated(tmp_path):
    from projects.seller_workspace.services.ebay.performance_collection import record_score_anomalies

    database = tmp_path / "audit.db"
    with sqlite3.connect(database) as conn:
        conn.execute("CREATE TABLE shops (id INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO shops VALUES (1)")
    scores = {
        "111": {
            "anomalies": [{"code": "INTERNAL_VIEWS_EXCEED_IMPRESSIONS", "day": "2026-10-17"}]
        }
    }
    assert record_score_anomalies(1, "2026-10-17", scores, database=database) == 1
    assert record_score_anomalies(1, "2026-10-17", scores, database=database) == 0
    with sqlite3.connect(database) as conn:
        row = conn.execute(
            "SELECT action, subjectId, sourceKey FROM ebayActivityEvents"
        ).fetchone()
    assert row == (
        "performance_score_anomaly",
        "111",
        "performance_score:1:2026-10-17:111:INTERNAL_VIEWS_EXCEED_IMPRESSIONS",
    )


def test_score_window_resets_on_price_or_supplier_product_change_and_keeps_raw_history():
    from datetime import date

    from projects.seller_workspace.services.ebay.performance_collection import _score_window_records

    days = ["2026-10-01", "2026-10-02", "2026-10-03", "2026-10-04"]
    metrics = {
        ("111", day, metric): (value, "observed")
        for day in days
        for metric, value in (("impressions", "10"), ("views", "2"), ("units_sold", "3"))
    }
    records = _score_window_records(
        catalog={
            "111": {
                "ebayId": "111", "marketplaceId": "EBAY_DE", "categoryId": "tools", "productId": 7
            }
        },
        score_days=days,
        eligibility={("111", day): True for day in days},
        metrics=metrics,
        availability_history={
            7: [{"available": True, "created": 1790805600, "updated": 1791151200}]
        },
        transactions={("111", day): 1 for day in days},
        starts={},
        price_resets={"111": date(2026, 10, 2)},
        source_resets={"111": date(2026, 10, 3)},
        recent_changes={"111"},
        traffic_readings={("EBAY_DE", day): "validated" for day in days},
        end_day=date(2026, 10, 4),
    )
    assert records[0]["windowDaysUsed"] == 2
    assert records[0]["windowStart"] == "2026-10-03"
    assert records[0]["collectedDays"] == 4
    assert records[0]["windowReductionReasons"] == [
        {
            "code": "PRICE_CHANGE",
            "day": "2026-10-02",
            "source": "ebayListingFieldChanges.sale_price",
        },
        {
            "code": "SOURCE_CHANGE",
            "day": "2026-10-03",
            "source": "ebayActivityEvents.listing_source_changed",
        },
    ]
    assert records[0]["exclusionReasonsByDay"]["2026-10-01"] == [
        "PRICE_CHANGE",
        "SOURCE_CHANGE",
    ]
    assert records[0]["exclusionReasonsByDay"]["2026-10-02"] == ["SOURCE_CHANGE"]
    assert records[0]["transactions"] == 2
    assert records[0]["transactions"] != 6  # two order lines, not six units
    assert len(metrics) == 12  # raw history remains untouched


def test_short_availability_history_forces_low_confidence_and_missing_history_blocks_score():
    short = _record(20, inStockDays=13)
    assert _scores(short)[short["ebayId"]]["confidence"] == "low"
    missing = _record(21, blockingReason="AVAILABILITY_UNKNOWN")
    result = _scores(missing)[missing["ebayId"]]
    assert result["state"] == "unavailable"
    assert result["reason"] == "AVAILABILITY_UNKNOWN"


def test_units_proxy_is_explicit_and_caps_confidence():
    target = _record(20, conversionProxyUnits=True)
    score = _scores(target)[target["ebayId"]]
    assert score["confidence"] == "medium"
    assert "CONVERSION_PROXY_UNITS" in score["reasons"]


def test_review_candidate_requires_all_gates_and_profit_protection_wins():
    target = _record(
        20,
        ebayId="target",
        visibilityRate=20,
        viewsTotal=500,
        transactions=0,
        impressionsInternalForCtr=1000,
        viewsInternal=100,
    )
    cohort = [
        _record(
            index,
            visibilityRate=10 + index,
            viewsTotal=200,
            transactions=2,
            impressionsInternalForCtr=1000,
            viewsInternal=100,
        )
        for index in range(1, 10)
    ]
    score = _scores(target, cohort)["target"]
    assert score["status"] == "REVIEW_CANDIDATE"
    assert score["bottleneck"] == "LOW_CONVERSION"
    assert "REMOVE_CANDIDATE" not in str(score)

    protected = _scores({**target, "profitProtected": True}, cohort)["target"]
    assert protected["status"] == "PROFIT_PROTECTED"

    changed = _scores({**target, "changedWithin60Days": True}, cohort)["target"]
    assert changed["status"] != "REVIEW_CANDIDATE"


def test_partial_visibility_dominance_is_a_warning_not_a_blocker():
    target = _record(
        20,
        availableComponents=["visibility", "conversion"],
        viewsTotal=2,
    )
    cohort = [
        _record(index, availableComponents=["visibility", "conversion"], viewsTotal=2)
        for index in range(1, 10)
    ]
    score = _scores(target, cohort)[target["ebayId"]]
    assert score["state"] == "partial"
    assert "PARTIAL_VISIBILITY_DOMINANT" in score["warnings"]


def test_score_engine_has_no_database_or_traffic_side_effect(tmp_path):
    database = tmp_path / "untouched.db"
    sqlite3.connect(database).close()
    before = database.read_bytes()
    _scores(_record(20))
    assert database.read_bytes() == before


def test_listing_existence_uses_only_reliable_dated_evidence():
    from projects.seller_workspace.services.ebay.performance_collection import (
        EXISTENCE_UNPROVEN,
        NOT_ONLINE,
        ONLINE_PROVEN,
        listing_existence_on_day,
    )

    published = datetime(2026, 9, 1, 10, tzinfo=timezone.utc)
    ended = datetime(2026, 10, 10, 10, tzinfo=timezone.utc)
    assert listing_existence_on_day(
        "2026-10-09", "EBAY_DE", published_at=published, ended_at=ended
    ) == ONLINE_PROVEN
    assert listing_existence_on_day(
        "2026-10-11", "EBAY_DE", published_at=published, ended_at=ended
    ) == NOT_ONLINE
    assert listing_existence_on_day(
        "2026-08-31", "EBAY_DE", published_at=published, ended_at=None
    ) == NOT_ONLINE
    assert listing_existence_on_day(
        "2026-10-09", "EBAY_DE", published_at=None, ended_at=None
    ) == EXISTENCE_UNPROVEN
    assert listing_existence_on_day(
        "2026-10-09", "EBAY_DE", published_at=None, ended_at=None,
        first_observed_traffic_day="2026-10-08",
    ) == ONLINE_PROVEN


def test_listing_existence_keeps_midday_boundaries_and_ignores_unconfirmed_end():
    from projects.seller_workspace.services.ebay.performance_collection import (
        EXISTENCE_REASON_AFTER_CONFIRMED_END,
        EXISTENCE_REASON_STARTED,
        NOT_ONLINE,
        ONLINE_PROVEN,
        listing_existence_evidence_on_day,
    )

    published = datetime(2026, 10, 9, 18, tzinfo=timezone.utc)
    ended = datetime(2026, 10, 10, 10, tzinfo=timezone.utc)
    publication_day = listing_existence_evidence_on_day(
        "2026-10-09", "EBAY_DE", published_at=published, ended_at=None
    )
    end_day = listing_existence_evidence_on_day(
        "2026-10-10", "EBAY_DE", published_at=published, ended_at=ended,
        end_source="application_end",
    )
    after_end = listing_existence_evidence_on_day(
        "2026-10-11", "EBAY_DE", published_at=published, ended_at=ended,
        end_source="application_end",
    )
    local_detection_only = listing_existence_evidence_on_day(
        "2026-10-11", "EBAY_DE", published_at=published, ended_at=ended,
        end_confirmed=False, end_source="local_detection",
    )
    ended_at_local_midnight = listing_existence_evidence_on_day(
        "2026-10-11",
        "EBAY_DE",
        published_at=published,
        ended_at=datetime(2026, 10, 10, 22, tzinfo=timezone.utc),
        end_source="application_end",
    )

    assert publication_day["state"] == ONLINE_PROVEN
    assert publication_day["reason"] == EXISTENCE_REASON_STARTED
    assert end_day["state"] == ONLINE_PROVEN
    assert after_end == {
        "state": NOT_ONLINE,
        "reason": EXISTENCE_REASON_AFTER_CONFIRMED_END,
        "source": "application_end",
    }
    assert local_detection_only["state"] == ONLINE_PROVEN
    assert ended_at_local_midnight["state"] == NOT_ONLINE


def test_h2_traffic_qualification_is_enabled_by_default_and_versioned():
    from projects.seller_workspace.services.ebay.performance_collection import (
        IMPRESSIONS,
        OBSERVED,
        ONLINE_PROVEN,
        TRAFFIC_INFERRED_ZERO,
        TRAFFIC_QUALIFICATION_RULE_VERSION,
        TRAFFIC_UNKNOWN,
        UNITS_SOLD,
        qualify_traffic_metric,
        traffic_qualification_may_replace,
    )

    common = dict(
        value=None,
        stored_quality="missing",
        listing_present_in_report=False,
        civil_day_complete=True,
        report_final=True,
        all_batches_succeeded=True,
        omission_semantics_proven=True,
        existence_state=ONLINE_PROVEN,
    )
    inferred = qualify_traffic_metric(IMPRESSIONS, **common)
    explicitly_disabled = qualify_traffic_metric(
        IMPRESSIONS, **common, allow_inferred_zero=False
    )
    sale = qualify_traffic_metric(
        UNITS_SOLD, **common, allow_inferred_zero=True
    )
    partial_field = qualify_traffic_metric(
        IMPRESSIONS,
        **{**common, "listing_present_in_report": True},
        allow_inferred_zero=True,
    )
    observed = qualify_traffic_metric(
        IMPRESSIONS,
        **{**common, "value": 0, "stored_quality": OBSERVED},
    )

    assert inferred["quality"] == TRAFFIC_INFERRED_ZERO
    assert inferred["value"] == 0
    assert inferred["ruleVersion"] == TRAFFIC_QUALIFICATION_RULE_VERSION
    assert explicitly_disabled["quality"] == TRAFFIC_UNKNOWN
    assert explicitly_disabled["reason"] == "zero_inference_disabled"
    assert sale["quality"] == TRAFFIC_UNKNOWN
    assert sale["reason"] == "metric_not_inferable"
    assert partial_field["reason"] == "field_missing"
    assert observed["quality"] == OBSERVED
    assert observed["value"] == 0
    assert not traffic_qualification_may_replace(OBSERVED, TRAFFIC_INFERRED_ZERO)
    assert traffic_qualification_may_replace(TRAFFIC_INFERRED_ZERO, OBSERVED)


def test_h2_traffic_qualification_requires_every_proof_for_inference():
    from projects.seller_workspace.services.ebay.performance_collection import (
        IMPRESSIONS,
        ONLINE_PROVEN,
        TRAFFIC_UNKNOWN,
        qualify_traffic_metric,
    )

    result = qualify_traffic_metric(
        IMPRESSIONS,
        value=None,
        stored_quality="missing",
        listing_present_in_report=False,
        civil_day_complete=True,
        report_final=True,
        all_batches_succeeded=False,
        omission_semantics_proven=True,
        existence_state=ONLINE_PROVEN,
        allow_inferred_zero=True,
    )
    assert result["quality"] == TRAFFIC_UNKNOWN
    assert result["reason"] == "proof_incomplete"

    unproven_omission = qualify_traffic_metric(
        IMPRESSIONS,
        value=None,
        stored_quality="missing",
        listing_present_in_report=False,
        civil_day_complete=True,
        report_final=True,
        all_batches_succeeded=True,
        omission_semantics_proven=False,
        existence_state=ONLINE_PROVEN,
        allow_inferred_zero=True,
    )
    assert unproven_omission["quality"] == TRAFFIC_UNKNOWN
    assert unproven_omission["reason"] == "proof_incomplete"


def test_h2_day_classification_separates_value_unknown_and_no_collection():
    from projects.seller_workspace.services.ebay.performance_collection import (
        OBSERVED,
        TRAFFIC_DAY_COLLECTED_UNKNOWN,
        TRAFFIC_DAY_INFERRED_ZERO,
        TRAFFIC_DAY_NOT_COLLECTED,
        TRAFFIC_DAY_OBSERVED,
        TRAFFIC_INFERRED_ZERO,
        classify_traffic_day,
    )

    assert classify_traffic_day((OBSERVED, "missing"), "validated") == TRAFFIC_DAY_OBSERVED
    assert (
        classify_traffic_day((TRAFFIC_INFERRED_ZERO, "missing"), "validated")
        == TRAFFIC_DAY_INFERRED_ZERO
    )
    assert (
        classify_traffic_day(("missing", "missing"), "validated")
        == TRAFFIC_DAY_COLLECTED_UNKNOWN
    )
    assert (
        classify_traffic_day(("missing", "missing"), "partial")
        == TRAFFIC_DAY_NOT_COLLECTED
    )
    assert classify_traffic_day((), "") == TRAFFIC_DAY_NOT_COLLECTED


def test_h4_engine_record_exposes_distinct_history_counters():
    from datetime import date, datetime, timezone

    from projects.seller_workspace.services.ebay.performance_collection import (
        IMPRESSIONS,
        OBSERVED,
        _score_window_records,
    )

    days = ["2026-10-01", "2026-10-02", "2026-10-03"]
    records = _score_window_records(
        catalog={
            "111": {
                "ebayId": "111",
                "marketplaceId": "EBAY_FR",
                "categoryId": "1",
                "productId": None,
            }
        },
        score_days=days,
        eligibility={("111", day): True for day in days},
        metrics={("111", days[0], IMPRESSIONS): ("4", OBSERVED)},
        availability_history={},
        transactions={},
        starts={"111": datetime(2026, 9, 1, tzinfo=timezone.utc)},
        price_resets={},
        source_resets={},
        recent_changes=set(),
        traffic_readings={
            ("EBAY_FR", days[0]): "validated",
            ("EBAY_FR", days[1]): "validated",
        },
        end_day=date(2026, 10, 3),
    )

    record = records[0]
    assert record["listingAgeDays"] == 33
    assert record["collectedDays"] == 2
    assert record["eligibleDays"] == 3
    assert record["analyzedDays"] == 0
    assert record["trafficObservedDays"] == 1
    assert record["trafficCollectedUnknownDays"] == 1
    assert record["trafficNotCollectedDays"] == 1
    assert "COLLECTION_MISSING" in record["exclusionReasonsByDay"]["2026-10-03"]


def test_h4_window_starts_on_first_observed_or_explicitly_inferred_traffic_day():
    from datetime import date, datetime, timezone

    from projects.seller_workspace.services.ebay.performance_collection import (
        IMPRESSIONS,
        OBSERVED,
        TRAFFIC_INFERRED_ZERO,
        _score_window_records,
    )

    days = ["2026-10-01", "2026-10-02", "2026-10-03"]
    common = dict(
        catalog={
            "111": {
                "ebayId": "111",
                "marketplaceId": "EBAY_FR",
                "categoryId": "1",
                "productId": None,
            }
        },
        score_days=days,
        eligibility={("111", day): True for day in days},
        availability_history={},
        transactions={},
        starts={"111": datetime(2026, 9, 1, tzinfo=timezone.utc)},
        price_resets={},
        source_resets={},
        recent_changes=set(),
        traffic_readings={("EBAY_FR", day): "validated" for day in days},
        end_day=date(2026, 10, 3),
    )
    observed_only = _score_window_records(
        **common,
        metrics={("111", days[2], IMPRESSIONS): ("4", OBSERVED)},
    )[0]
    with_inferred = _score_window_records(
        **common,
        metrics={
            ("111", days[0], IMPRESSIONS): ("0", TRAFFIC_INFERRED_ZERO),
            ("111", days[2], IMPRESSIONS): ("4", OBSERVED),
        },
    )[0]

    assert observed_only["windowDaysUsed"] == 1
    assert with_inferred["windowDaysUsed"] == 3
    assert with_inferred["trafficInferredZeroDays"] == 1


def test_h4_score_aggregates_only_confirmed_in_stock_days_without_lowering_collection():
    from projects.seller_workspace.services.ebay.performance_collection import (
        _score_window_records,
    )

    days = ["2026-10-01", "2026-10-02"]
    day1 = int(datetime(2026, 10, 1, tzinfo=timezone.utc).timestamp())
    day2 = int(datetime(2026, 10, 2, tzinfo=timezone.utc).timestamp())
    day3 = int(datetime(2026, 10, 3, tzinfo=timezone.utc).timestamp())
    metrics = {
        ("111", days[0], "impressions"): ("10", "observed"),
        ("111", days[0], "views"): ("2", "observed"),
        ("111", days[0], "units_sold"): ("1", "observed"),
        ("111", days[1], "impressions"): ("1000", "observed"),
        ("111", days[1], "views"): ("500", "observed"),
        ("111", days[1], "units_sold"): ("20", "observed"),
    }
    record = _score_window_records(
        catalog={
            "111": {
                "ebayId": "111",
                "marketplaceId": "EBAY_DE",
                "categoryId": "tools",
                "productId": 7,
            }
        },
        score_days=days,
        eligibility={("111", day): True for day in days},
        metrics=metrics,
        availability_history={
            7: [
                {"available": True, "created": day1, "updated": day2 - 1},
                {"available": False, "created": day2, "updated": day3 - 1},
            ]
        },
        transactions={("111", days[0]): 1, ("111", days[1]): 20},
        starts={},
        price_resets={},
        source_resets={},
        recent_changes=set(),
        traffic_readings={("EBAY_DE", day): "validated" for day in days},
        end_day=date(2026, 10, 2),
    )[0]

    assert record["collectedDays"] == 2
    assert record["knownAvailabilityDays"] == 2
    assert record["inStockDays"] == 1
    assert record["impressionsInternal"] == Decimal("10")
    assert record["viewsTotal"] == Decimal("2")
    assert record["transactions"] == 1
    assert record["exclusionReasonsByDay"]["2026-10-02"] == [
        "SUPPLIER_OUT_OF_STOCK"
    ]


def test_h4_valid_inferred_zero_days_satisfy_core_metric_coverage():
    from projects.seller_workspace.services.ebay.performance_collection import (
        TRAFFIC_INFERRED_ZERO,
        _score_window_records,
    )

    days = [f"2026-10-0{index}" for index in range(1, 6)]
    start = int(datetime(2026, 10, 1, tzinfo=timezone.utc).timestamp())
    end = int(datetime(2026, 10, 6, tzinfo=timezone.utc).timestamp())
    metrics = {}
    for index, day in enumerate(days):
        quality = TRAFFIC_INFERRED_ZERO if index < 3 else "observed"
        metrics[("111", day, "impressions")] = ("0" if index < 3 else "10", quality)
        metrics[("111", day, "views")] = ("0" if index < 3 else "2", quality)
        metrics[("111", day, "units_sold")] = ("0", "observed")
    record = _score_window_records(
        catalog={
            "111": {
                "ebayId": "111", "marketplaceId": "EBAY_DE",
                "categoryId": "tools", "productId": 7,
            }
        },
        score_days=days,
        eligibility={("111", day): True for day in days},
        metrics=metrics,
        availability_history={7: [{"available": True, "created": start, "updated": end}]},
        transactions={},
        starts={"111": datetime(2026, 10, 1, tzinfo=timezone.utc)},
        price_resets={},
        source_resets={},
        recent_changes=set(),
        traffic_readings={("EBAY_DE", day): "validated" for day in days},
        end_day=date(2026, 10, 5),
    )[0]

    assert record["trafficInferredZeroDays"] == 3
    assert record["metricCoverage"]["impressions"] == 1.0
    assert record["metricCoverage"]["views"] == 1.0
    assert set(record["availableComponents"]) == {"conversion", "visibility"}
    assert record["blockingReason"] == ""


def test_h4_exclusion_reasons_distinguish_lifecycle_states():
    from projects.seller_workspace.services.ebay.performance_collection import (
        EXISTENCE_REASON_AFTER_CONFIRMED_END,
        EXISTENCE_REASON_BETWEEN_CYCLES,
        EXISTENCE_REASON_STARTED,
        _score_window_records,
    )

    days = ["2026-10-01", "2026-10-02", "2026-10-03", "2026-10-04"]
    record = _score_window_records(
        catalog={
            "111": {
                "ebayId": "111", "marketplaceId": "EBAY_FR",
                "categoryId": "tools", "productId": None,
            }
        },
        score_days=days,
        eligibility={("111", days[0]): True},
        metrics={
            ("111", days[0], "impressions"): ("1", "observed"),
            ("111", days[2], "impressions"): ("1", "observed"),
        },
        availability_history={},
        transactions={},
        starts={"111": datetime(2026, 10, 1, tzinfo=timezone.utc)},
        price_resets={},
        source_resets={},
        recent_changes=set(),
        traffic_readings={("EBAY_FR", day): "validated" for day in days},
        end_day=date(2026, 10, 4),
        lifecycle_evidence={
            ("111", days[0]): {"reason": EXISTENCE_REASON_STARTED},
            ("111", days[1]): {"reason": EXISTENCE_REASON_BETWEEN_CYCLES},
            ("111", days[2]): {"reason": EXISTENCE_REASON_STARTED},
            ("111", days[3]): {"reason": EXISTENCE_REASON_AFTER_CONFIRMED_END},
        },
        restricted_days={("111", days[2])},
    )[0]

    assert record["exclusionReasonsByDay"][days[1]] == [
        "BETWEEN_CONFIRMED_LIFECYCLES"
    ]
    assert record["exclusionReasonsByDay"][days[3]] == ["LISTING_ENDED"]
    assert record["exclusionReasonsByDay"][days[2]] == ["EBAY_RESTRICTION"]


def test_listing_lifecycle_supports_a_confirmed_end_and_relist_cycle():
    from projects.seller_workspace.services.ebay.performance_collection import (
        EXISTENCE_REASON_BETWEEN_CYCLES,
        NOT_ONLINE,
        ONLINE_PROVEN,
        listing_lifecycle_evidence_on_day,
    )

    starts = [
        {"at": "2026-09-01T08:00:00Z", "source": "ebay.StartTime"},
        {"at": "2026-10-15T08:00:00Z", "source": "ebay.relist.StartTime"},
    ]
    ends = [
        {
            "at": "2026-10-10T08:00:00Z",
            "source": "trading.EndItems.EndTime",
            "confirmed": True,
        }
    ]

    first_cycle = listing_lifecycle_evidence_on_day(
        "2026-10-09", "EBAY_DE", start_events=starts, end_events=ends
    )
    between = listing_lifecycle_evidence_on_day(
        "2026-10-12", "EBAY_DE", start_events=starts, end_events=ends
    )
    second_cycle = listing_lifecycle_evidence_on_day(
        "2026-10-16", "EBAY_DE", start_events=starts, end_events=ends
    )

    assert first_cycle["state"] == ONLINE_PROVEN
    assert between["state"] == NOT_ONLINE
    assert between["reason"] == EXISTENCE_REASON_BETWEEN_CYCLES
    assert between["source"] == "trading.EndItems.EndTime"
    assert second_cycle["state"] == ONLINE_PROVEN
    assert second_cycle["source"] == "ebay.relist.StartTime"


def test_restriction_episode_is_separate_from_listing_existence():
    from projects.seller_workspace.services.ebay.performance_collection import (
        ONLINE_PROVEN,
        listing_lifecycle_evidence_on_day,
        listing_restriction_evidence_on_day,
    )

    lifecycle = listing_lifecycle_evidence_on_day(
        "2026-10-06",
        "EBAY_FR",
        start_events=[{"at": "2026-09-01T08:00:00Z", "source": "ebay.StartTime"}],
        end_events=[],
    )
    episodes = [{
        "startedAt": "2026-10-05T08:00:00Z",
        "clearedAt": "2026-10-07T08:00:00Z",
        "source": "listing_policy_violation_detected",
        "substatus": "correctable",
    }]

    assert lifecycle["state"] == ONLINE_PROVEN
    assert listing_restriction_evidence_on_day(
        "2026-10-06", "EBAY_FR", episodes
    ) == {
        "restricted": True,
        "source": "listing_policy_violation_detected",
        "substatus": "correctable",
    }
    assert not listing_restriction_evidence_on_day(
        "2026-10-08", "EBAY_FR", episodes
    )["restricted"]


def test_new_status_uses_listing_age_not_measurement_window_length():
    old_listing = _record(20, activeDays=180, windowDaysUsed=7)
    recent_listing = _record(21, activeDays=20, windowDaysUsed=20)
    unknown_age = _record(22, activeDays=None, windowDaysUsed=180)
    scores = score_listings([
        old_listing,
        recent_listing,
        unknown_age,
        *[_record(index) for index in range(1, 10)],
    ])
    assert scores[old_listing["ebayId"]]["status"] != "NOUVEAU"
    assert scores[recent_listing["ebayId"]]["status"] == "NOUVEAU"
    assert scores[unknown_age["ebayId"]]["status"] == "EXISTENCE_UNPROVEN"
    assert all(score.get("status") for score in scores.values() if score["state"] != "unavailable")


def test_active_restriction_has_no_score_cohort_or_review_signal():
    restricted = _record(99, blockingReason="EBAY_RESTRICTION_ACTIVE", restrictionSubstatus="correctable")
    scores = score_listings([restricted, *[_record(index) for index in range(1, 11)]])
    result = scores[restricted["ebayId"]]
    assert result["state"] == "unavailable"
    assert result["status"] == "EBAY_RESTRICTION_ACTIVE"
    assert result["restrictionSubstatus"] == "correctable"
    assert result["bottleneck"] is None
    assert result["reviewCandidate"] is False


def test_score_contract_preserves_window_counters_reductions_and_exclusions():
    target = _record(
        99,
        listingAgeDays=120,
        collectedDays=25,
        eligibleDays=20,
        analyzedDays=8,
        windowStart="2026-11-01",
        windowEnd="2026-11-08",
        windowReductionReasons=[{"code": "PRICE_CHANGE", "day": "2026-11-01"}],
        exclusionReasonsByDay={
            "2026-10-30": ["PRICE_CHANGE", "SUPPLIER_OUT_OF_STOCK"],
            "2026-10-31": ["PRICE_CHANGE"],
        },
    )
    result = score_listings([target, *[_record(index) for index in range(1, 11)]])["1099"]

    assert result["listingAgeDays"] == 120
    assert result["collectedDays"] == 25
    assert result["eligibleDays"] == 20
    assert result["analyzedDays"] == 8
    assert result["windowStart"] == "2026-11-01"
    assert result["windowEnd"] == "2026-11-08"
    assert result["windowReductionReasons"] == [
        {"code": "PRICE_CHANGE", "day": "2026-11-01"}
    ]
    assert result["exclusionReasonCounts"] == {
        "PRICE_CHANGE": 2,
        "SUPPLIER_OUT_OF_STOCK": 1,
    }


def test_unavailable_score_keeps_unknown_counters_unknown():
    result = score_listings([_record(
        99,
        blockingReason="COVERAGE_LT_50",
        listingAgeDays=None,
        collectedDays=None,
        eligibleDays=None,
        analyzedDays=None,
    )])["1099"]

    assert result["state"] == "unavailable"
    assert result["listingAgeDays"] is None
    assert result["collectedDays"] is None
    assert result["eligibleDays"] is None
    assert result["analyzedDays"] is None
