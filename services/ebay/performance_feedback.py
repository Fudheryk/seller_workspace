"""Structured operator feedback stored in the existing activity journal."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, connect_database, sqlite3
from projects.seller_workspace.services.ebay.activity import record_activity_event
from projects.seller_workspace.services.ebay.performance_advisor import RULE_VERSION, performance_advice_id


FEEDBACK_VALUES = frozenset({"useful", "not_relevant", "incorrect"})
FEEDBACK_REASONS = frozenset({
    "insufficient_data",
    "wrong_lever",
    "poor_cohort",
    "known_external_cause",
    "seasonal_product",
    "price_not_changeable",
    "already_acted",
    "other",
})
FOLLOW_UP_SECONDS = 14 * 24 * 60 * 60
MAX_COMMENT_LENGTH = 500
_REQUEST_ID = re.compile(r"^[A-Za-z0-9_-]{12,80}$")
_ADVICE_CODES = frozenset({
    "INSUFFICIENT_DATA", "NEW_LISTING", "STOCK_LIMITING", "KEEP_MONITORING",
    "BOOST_VISIBILITY", "IMPROVE_LISTING", "WATCH_LOW_VOLUME", "REVIEW_PRICE",
})
_ADVICE_GROUPS = frozenset({"insufficient", "watch", "visibility", "listing", "price"})


class PerformanceFeedbackError(ValueError):
    pass


def _snapshot(ebay_id: str, advice: dict) -> dict:
    if str(advice.get("ruleVersion") or "") != RULE_VERSION:
        raise PerformanceFeedbackError("unsupported recommendation rule version")
    if str(advice.get("code") or "") not in _ADVICE_CODES:
        raise PerformanceFeedbackError("unsupported recommendation code")
    if str(advice.get("group") or "") not in _ADVICE_GROUPS:
        raise PerformanceFeedbackError("unsupported recommendation group")
    expected = performance_advice_id(ebay_id, advice)
    if str(advice.get("recommendationId") or "") != expected:
        raise PerformanceFeedbackError("recommendation snapshot does not match its identifier")
    price_effect = advice.get("priceEffect") or {}
    return {
        "recommendationId": expected,
        "ruleVersion": str(advice.get("ruleVersion") or ""),
        "adviceCode": str(advice.get("code") or ""),
        "group": str(advice.get("group") or ""),
        "confidence": str(advice.get("confidence") or ""),
        "shortEvidence": str(advice.get("shortEvidence") or "")[:240],
        "summary": str(advice.get("summary") or "")[:500],
        "priceEffect": {
            key: price_effect.get(key)
            for key in (
                "state", "changeDay", "beforePrice", "afterPrice",
                "priceChangePct", "impressionsChangePct", "viewsChangePct",
                "before", "after",
            )
            if key in price_effect
        },
    }


def record_performance_advice_feedback(
    shop_id: int,
    ebay_id: object,
    advice: dict,
    *,
    feedback: str,
    reasons: list[str] | tuple[str, ...] = (),
    comment: str = "",
    action_planned: bool = False,
    request_id: str,
    actor: str,
    marketplace_id: str = "",
    now: int | None = None,
    database: str | Path = DATABASE,
) -> dict:
    item_id = str(ebay_id or "").strip()
    value = str(feedback or "").strip()
    normalized_reasons = tuple(dict.fromkeys(str(reason or "").strip() for reason in reasons))
    note = str(comment or "").strip()
    if int(shop_id) <= 0 or not item_id:
        raise PerformanceFeedbackError("shopId and ebayId are required")
    if value not in FEEDBACK_VALUES:
        raise PerformanceFeedbackError("unsupported feedback value")
    if any(reason not in FEEDBACK_REASONS for reason in normalized_reasons):
        raise PerformanceFeedbackError("unsupported feedback reason")
    if len(normalized_reasons) > 5:
        raise PerformanceFeedbackError("at most five feedback reasons are allowed")
    if len(note) > MAX_COMMENT_LENGTH:
        raise PerformanceFeedbackError("feedback comment is too long")
    if not _REQUEST_ID.fullmatch(str(request_id or "")):
        raise PerformanceFeedbackError("invalid feedback requestId")
    if not isinstance(action_planned, bool):
        raise PerformanceFeedbackError("actionPlanned must be a boolean")
    if not isinstance(advice, dict):
        raise PerformanceFeedbackError("recommendation snapshot is required")

    snapshot = _snapshot(item_id, advice)
    created = int(time.time()) if now is None else int(now)
    planned = bool(action_planned and value == "useful")
    details = {
        **snapshot,
        "feedback": value,
        "reasons": list(normalized_reasons),
        "comment": note,
        "actionPlanned": planned,
        "followUpDueAt": created + FOLLOW_UP_SECONDS if planned else None,
        "followUpStatus": "pending" if planned else "not_requested",
    }
    record_activity_event(
        int(shop_id),
        "review",
        "performance_advice_feedback",
        "Performance advice feedback",
        subject_type="ebay_listing",
        subject_id=item_id,
        marketplace_id=str(marketplace_id or ""),
        source="performance_advisor",
        actor=str(actor or "operator")[:240],
        outcome="success",
        details=details,
        source_key=f"performance_advice_feedback:{int(shop_id)}:{request_id}",
        created_at=created,
        database=database,
    )
    return details


def latest_performance_feedback(
    shop_id: int,
    recommendation_ids: list[str] | tuple[str, ...],
    *,
    database: str | Path = DATABASE,
) -> dict[str, dict]:
    wanted = {str(value) for value in recommendation_ids if str(value or "")}
    if not wanted:
        return {}
    try:
        with connect_database(database) as conn:
            rows = conn.execute(
                """SELECT id, detailsJson, created FROM ebayActivityEvents
                   WHERE shopId=? AND action='performance_advice_feedback'
                   ORDER BY created DESC, id DESC""",
                (int(shop_id),),
            ).fetchall()
    except sqlite3.OperationalError:
        return {}
    found: dict[str, dict] = {}
    for event_id, raw, created in rows:
        try:
            details = json.loads(raw or "{}")
        except (TypeError, json.JSONDecodeError):
            continue
        recommendation_id = str(details.get("recommendationId") or "")
        if recommendation_id not in wanted or recommendation_id in found:
            continue
        found[recommendation_id] = {
            "eventId": int(event_id),
            "feedback": str(details.get("feedback") or ""),
            "reasons": list(details.get("reasons") or ()),
            "comment": str(details.get("comment") or ""),
            "actionPlanned": details.get("actionPlanned") is True,
            "followUpDueAt": details.get("followUpDueAt"),
            "followUpStatus": str(details.get("followUpStatus") or ""),
            "createdAt": int(created),
        }
        if len(found) == len(wanted):
            break
    return found


def performance_feedback_report(
    *,
    shop_id: int | None = None,
    since: int = 0,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> dict:
    """Aggregate the latest opinion per shop/recommendation for human review."""

    clauses = ["action='performance_advice_feedback'", "created>=?"]
    params: list[object] = [max(0, int(since))]
    if shop_id is not None:
        if int(shop_id) <= 0:
            raise PerformanceFeedbackError("shopId must be positive")
        clauses.append("shopId=?")
        params.append(int(shop_id))
    try:
        with connect_database(database) as conn:
            rows = conn.execute(
                "SELECT id, shopId, detailsJson, created FROM ebayActivityEvents WHERE "
                + " AND ".join(clauses)
                + " ORDER BY created DESC, id DESC",
                params,
            ).fetchall()
    except sqlite3.OperationalError:
        rows = []
    latest: dict[tuple[int, str], dict] = {}
    for _event_id, event_shop_id, raw, created in rows:
        try:
            details = json.loads(raw or "{}")
        except (TypeError, json.JSONDecodeError):
            continue
        recommendation_id = str(details.get("recommendationId") or "")
        key = (int(event_shop_id), recommendation_id)
        if not recommendation_id or key in latest:
            continue
        latest[key] = {**details, "shopId": int(event_shop_id), "createdAt": int(created)}

    report = {
        "responseEvents": len(rows),
        "recommendationsReviewed": len(latest),
        "byFeedback": {value: 0 for value in sorted(FEEDBACK_VALUES)},
        "byAdviceCode": {},
        "byGroup": {},
        "byReason": {},
        "actionsPlanned": 0,
        "followUpsDue": 0,
    }
    current = int(time.time()) if now is None else int(now)
    for details in latest.values():
        feedback = str(details.get("feedback") or "")
        if feedback in report["byFeedback"]:
            report["byFeedback"][feedback] += 1
        for field, bucket in (("adviceCode", "byAdviceCode"), ("group", "byGroup")):
            value = str(details.get(field) or "unknown")
            report[bucket][value] = report[bucket].get(value, 0) + 1
        for reason in details.get("reasons") or ():
            value = str(reason)
            report["byReason"][value] = report["byReason"].get(value, 0) + 1
        if details.get("actionPlanned") is True:
            report["actionsPlanned"] += 1
            due = details.get("followUpDueAt")
            if due is not None and int(due) <= current and details.get("followUpStatus") == "pending":
                report["followUpsDue"] += 1
    return report
