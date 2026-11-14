import sqlite3
from datetime import datetime, timezone

import pytest

from projects.seller_workspace.services.ebay.performance_advisor import (
    RULE_VERSION,
    performance_advice_id,
)
from projects.seller_workspace.services.ebay.performance_feedback import (
    FOLLOW_UP_SECONDS,
    PerformanceFeedbackError,
    latest_performance_feedback,
    performance_follow_ups_for_listings,
    performance_feedback_report,
    record_performance_advice_feedback,
    record_performance_advice_follow_up,
)


def _database(tmp_path):
    path = tmp_path / "feedback.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE shops (id INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO shops VALUES (1)")
    return path


def _advice(ebay_id="123"):
    value = {
        "ruleVersion": RULE_VERSION,
        "code": "REVIEW_PRICE",
        "group": "price",
        "confidence": "medium",
        "shortEvidence": "45 vues · 0 vente",
        "summary": "Simuler un prix avec le plancher du shop.",
        "priceEffect": {
            "state": "available",
            "changeDay": "2026-11-01",
            "beforePrice": "120",
            "afterPrice": "110",
            "before": {"views": 20},
            "after": {"views": 25},
        },
    }
    value["recommendationId"] = performance_advice_id(ebay_id, value)
    return value


def test_feedback_uses_existing_activity_journal_and_prepares_day_14_follow_up(tmp_path):
    database = _database(tmp_path)
    saved = record_performance_advice_feedback(
        1,
        "123",
        _advice(),
        feedback="useful",
        action_planned=True,
        request_id="feedback-request-0001",
        actor="seller@example.com",
        marketplace_id="EBAY_FR",
        now=1_800_000_000,
        evidence={
            "periodStart": "2026-11-01", "periodEnd": "2026-11-14",
            "impressions": {"state": "observed", "label": "450", "observedDays": 14, "eligibleDays": 14},
            "views": {"state": "observed", "label": "45", "observedDays": 14, "eligibleDays": 14},
            "unitsSold": {"state": "observed", "label": "0", "observedDays": 14, "eligibleDays": 14},
        },
        database=database,
    )

    assert saved["followUpDueAt"] == 1_800_000_000 + FOLLOW_UP_SECONDS
    assert saved["followUpStatus"] == "pending"
    assert saved["baselineEvidence"]["views"]["label"] == "45"
    with sqlite3.connect(database) as conn:
        row = conn.execute(
            "SELECT action, actor, subjectId, detailsJson FROM ebayActivityEvents"
        ).fetchone()
        assert row[:3] == ("performance_advice_feedback", "seller@example.com", "123")
        assert conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name LIKE '%Feedback%'"
        ).fetchone()[0] == 0


def test_day_14_follow_up_records_actual_action_raw_evidence_and_concurrent_changes(tmp_path):
    database = _database(tmp_path)
    created = 1_800_000_000
    advice = _advice()
    record_performance_advice_feedback(
        1,
        "123",
        advice,
        feedback="useful",
        action_planned=True,
        evidence={
            "periodStart": "2026-12-01", "periodEnd": "2026-12-14",
            "impressions": {"state": "observed", "label": "300", "observedDays": 14, "eligibleDays": 14},
            "views": {"state": "observed", "label": "20", "observedDays": 14, "eligibleDays": 14},
            "unitsSold": {"state": "observed", "label": "0", "observedDays": 14, "eligibleDays": 14},
        },
        request_id="feedback-request-0014",
        actor="seller@example.com",
        marketplace_id="EBAY_FR",
        now=created,
        database=database,
    )
    with sqlite3.connect(database) as conn:
        initial_id = conn.execute(
            "SELECT id FROM ebayActivityEvents WHERE action='performance_advice_feedback'"
        ).fetchone()[0]
        conn.execute(
            """CREATE TABLE ebayListingFieldChanges (
                   shopId INTEGER, ebayId TEXT, field TEXT, observedAt INTEGER
               )"""
        )
        conn.execute(
            "INSERT INTO ebayListingFieldChanges VALUES (1, '123', 'title', ?)",
            (created + 100,),
        )

    before_due = performance_follow_ups_for_listings(
        1, ["123"], now=created + FOLLOW_UP_SECONDS - 1, database=database
    )["123"]
    assert before_due["status"] == "pending"
    assert before_due["due"] is False
    with pytest.raises(PerformanceFeedbackError, match="not due"):
        record_performance_advice_follow_up(
            1, "123", initial_id,
            outcome="improved", action_performed=True, action_type="price",
            action_date="2027-01-20", request_id="follow-up-request-0001",
            actor="seller@example.com", now=created + FOLLOW_UP_SECONDS - 1,
            database=database,
        )

    completed_at = created + FOLLOW_UP_SECONDS
    action_day = datetime.fromtimestamp(completed_at - 86400, timezone.utc).date().isoformat()
    saved = record_performance_advice_follow_up(
        1,
        "123",
        initial_id,
        outcome="improved",
        action_performed=True,
        action_type="price",
        action_date=action_day,
        comment="Prix ajusté comme prévu.",
        current_evidence={
            "periodStart": "2026-12-15", "periodEnd": "2026-12-28",
            "impressions": {"state": "observed", "label": "420", "observedDays": 14, "eligibleDays": 14},
            "views": {"state": "observed", "label": "35", "observedDays": 14, "eligibleDays": 14},
            "unitsSold": {"state": "observed", "label": "2", "observedDays": 14, "eligibleDays": 14},
        },
        request_id="follow-up-request-0002",
        actor="seller@example.com",
        marketplace_id="EBAY_FR",
        now=completed_at,
        database=database,
    )

    assert saved["outcome"] == "improved"
    assert saved["actionPerformed"] is True
    assert saved["actionDate"] == action_day
    assert saved["baselineEvidence"]["impressions"]["label"] == "300"
    assert saved["currentEvidence"]["impressions"]["label"] == "420"
    assert saved["effectIsolable"] is False
    assert saved["concurrentChanges"] == [
        {"kind": "listing_field", "field": "title", "day": "2027-01-15"}
    ]
    follow_up = performance_follow_ups_for_listings(
        1, ["123"], now=completed_at, database=database
    )["123"]
    assert follow_up["status"] == "completed"
    assert follow_up["result"]["outcome"] == "improved"
    report = performance_feedback_report(
        since=created - 1, now=completed_at, database=database
    )
    assert report["followUpsCompleted"] == 1
    assert report["followUpsDue"] == 0
    assert report["byFollowUpOutcome"]["improved"] == 1


def test_feedback_retry_is_idempotent_and_latest_new_opinion_wins(tmp_path):
    database = _database(tmp_path)
    advice = _advice()
    common = dict(
        shop_id=1,
        ebay_id="123",
        advice=advice,
        comment="",
        action_planned=False,
        actor="seller@example.com",
        database=database,
    )
    record_performance_advice_feedback(
        **common, feedback="useful", reasons=(), request_id="feedback-request-0001", now=1_800_000_000
    )
    record_performance_advice_feedback(
        **common, feedback="useful", reasons=(), request_id="feedback-request-0001", now=1_800_000_001
    )
    record_performance_advice_feedback(
        **common,
        feedback="not_relevant",
        reasons=["seasonal_product"],
        request_id="feedback-request-0002",
        now=1_800_000_002,
    )

    latest = latest_performance_feedback(
        1, [advice["recommendationId"]], database=database
    )[advice["recommendationId"]]
    assert latest["feedback"] == "not_relevant"
    assert latest["reasons"] == ["seasonal_product"]
    with sqlite3.connect(database) as conn:
        assert conn.execute("SELECT COUNT(*) FROM ebayActivityEvents").fetchone()[0] == 2

    report = performance_feedback_report(
        since=1_799_999_999, now=1_900_000_000, database=database
    )
    assert report["responseEvents"] == 2
    assert report["recommendationsReviewed"] == 1
    assert report["byFeedback"]["not_relevant"] == 1
    assert report["byFeedback"]["useful"] == 0
    assert report["byReason"] == {"seasonal_product": 1}


def test_latest_feedback_can_cancel_a_planned_follow_up(tmp_path):
    database = _database(tmp_path)
    advice = _advice()
    common = dict(
        shop_id=1,
        ebay_id="123",
        advice=advice,
        feedback="useful",
        actor="seller@example.com",
        database=database,
    )
    record_performance_advice_feedback(
        **common,
        action_planned=True,
        request_id="feedback-request-plan1",
        now=1_800_000_000,
    )
    record_performance_advice_feedback(
        **common,
        action_planned=False,
        request_id="feedback-request-stop1",
        now=1_800_000_001,
    )

    assert performance_follow_ups_for_listings(
        1, ["123"], now=1_900_000_000, database=database
    ) == {}


@pytest.mark.parametrize(
    "change, message",
    [
        ({"ruleVersion": "future"}, "rule version"),
        ({"code": "WITHDRAW_NOW"}, "code"),
        ({"group": "unknown"}, "group"),
        ({"recommendationId": "forged"}, "identifier"),
    ],
)
def test_feedback_rejects_unknown_or_forged_recommendations(tmp_path, change, message):
    database = _database(tmp_path)
    advice = _advice()
    advice.update(change)

    with pytest.raises(PerformanceFeedbackError, match=message):
        record_performance_advice_feedback(
            1,
            "123",
            advice,
            feedback="incorrect",
            request_id="feedback-request-0001",
            actor="seller@example.com",
            database=database,
        )


def test_feedback_note_is_limited_to_1500_characters(tmp_path):
    database = _database(tmp_path)

    with pytest.raises(PerformanceFeedbackError, match="comment is too long"):
        record_performance_advice_feedback(
            1,
            "123",
            _advice(),
            feedback="useful",
            comment="x" * 1501,
            request_id="feedback-request-limit1",
            actor="seller@example.com",
            database=database,
        )
