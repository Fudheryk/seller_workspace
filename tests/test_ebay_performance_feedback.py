import sqlite3

import pytest

from projects.seller_workspace.services.ebay.performance_advisor import (
    RULE_VERSION,
    performance_advice_id,
)
from projects.seller_workspace.services.ebay.performance_feedback import (
    FOLLOW_UP_SECONDS,
    PerformanceFeedbackError,
    latest_performance_feedback,
    performance_feedback_report,
    record_performance_advice_feedback,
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
        database=database,
    )

    assert saved["followUpDueAt"] == 1_800_000_000 + FOLLOW_UP_SECONDS
    assert saved["followUpStatus"] == "pending"
    with sqlite3.connect(database) as conn:
        row = conn.execute(
            "SELECT action, actor, subjectId, detailsJson FROM ebayActivityEvents"
        ).fetchone()
        assert row[:3] == ("performance_advice_feedback", "seller@example.com", "123")
        assert conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name LIKE '%Feedback%'"
        ).fetchone()[0] == 0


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
