"""Structured operator feedback stored in the existing activity journal."""

from __future__ import annotations

import json
import re
import time
from datetime import date, datetime, timezone
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, connect_database, sqlite3
from projects.seller_workspace.services.ebay.activity import record_activity_event
from projects.seller_workspace.services.ebay.performance_advisor import RULE_VERSION, performance_advice_id


FEEDBACK_VALUES = frozenset({"useful", "not_relevant", "incorrect"})
FOLLOW_UP_OUTCOMES = frozenset({"improved", "neutral", "negative", "not_measurable"})
FOLLOW_UP_ACTIONS = frozenset({
    "price", "listing_content", "advertising", "supplier_stock", "other", "not_performed",
})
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
MAX_FEEDBACK_COMMENT_LENGTH = 1500
MAX_FOLLOW_UP_COMMENT_LENGTH = 500
_REQUEST_ID = re.compile(r"^[A-Za-z0-9_-]{12,80}$")
_ADVICE_CODES = frozenset({
    "INSUFFICIENT_DATA", "NEW_LISTING", "STOCK_LIMITING", "KEEP_MONITORING",
    "BOOST_VISIBILITY", "IMPROVE_LISTING", "WATCH_LOW_VOLUME", "REVIEW_PRICE",
})
_ADVICE_GROUPS = frozenset({"insufficient", "watch", "visibility", "listing", "price"})


class PerformanceFeedbackError(ValueError):
    pass


def _nonnegative_int(value: object) -> int:
    if isinstance(value, bool):
        return 0
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _evidence_snapshot(value: object) -> dict:
    """Keep a small, display-only copy of the raw values visible to the operator."""

    source = value if isinstance(value, dict) else {}
    result = {
        "periodStart": str(source.get("periodStart") or "")[:10],
        "periodEnd": str(source.get("periodEnd") or "")[:10],
    }
    for name in ("impressions", "views", "unitsSold", "availability"):
        metric = source.get(name) if isinstance(source.get(name), dict) else {}
        result[name] = {
            "state": str(metric.get("state") or "")[:32],
            "label": str(metric.get("label") or "")[:64],
            "observedDays": _nonnegative_int(metric.get("observedDays")),
            "inferredZeroDays": _nonnegative_int(metric.get("inferredZeroDays")),
            "eligibleDays": _nonnegative_int(metric.get("eligibleDays")),
        }
    score = source.get("score") if isinstance(source.get("score"), dict) else {}
    result["score"] = {
        "state": str(score.get("state") or "")[:32],
        "value": _nonnegative_int(score.get("value")) if score.get("value") is not None else None,
        "confidence": str(score.get("confidence") or "")[:32],
    }
    return result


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
    evidence: dict | None = None,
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
    if len(note) > MAX_FEEDBACK_COMMENT_LENGTH:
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
        "baselineEvidence": _evidence_snapshot(evidence),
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
            "baselineEvidence": _evidence_snapshot(details.get("baselineEvidence")),
            "createdAt": int(created),
        }
        if len(found) == len(wanted):
            break
    return found


def _follow_up_events(conn, shop_id: int, ebay_ids: set[str]) -> tuple[list[tuple], dict[int, dict]]:
    placeholders = ",".join("?" for _ in ebay_ids)
    rows = conn.execute(
        f"""SELECT id, action, subjectId, detailsJson, created
            FROM ebayActivityEvents
            WHERE shopId=? AND subjectId IN ({placeholders})
              AND action IN ('performance_advice_feedback','performance_advice_follow_up')
            ORDER BY created DESC, id DESC""",
        (int(shop_id), *sorted(ebay_ids)),
    ).fetchall()
    completed: dict[int, dict] = {}
    for event_id, action, _ebay_id, raw, created in rows:
        if action != "performance_advice_follow_up":
            continue
        try:
            details = json.loads(raw or "{}")
        except (TypeError, json.JSONDecodeError):
            continue
        initial_id = _nonnegative_int(details.get("initialFeedbackEventId"))
        if initial_id and initial_id not in completed:
            completed[initial_id] = {**details, "eventId": int(event_id), "createdAt": int(created)}
    return rows, completed


def performance_follow_ups_for_listings(
    shop_id: int,
    ebay_ids: list[str] | tuple[str, ...],
    *,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> dict[str, dict]:
    wanted = {str(value) for value in ebay_ids if str(value or "")}
    if not wanted:
        return {}
    try:
        with connect_database(database) as conn:
            rows, completed = _follow_up_events(conn, int(shop_id), wanted)
    except sqlite3.OperationalError:
        return {}
    current = int(time.time()) if now is None else int(now)
    result: dict[str, dict] = {}
    seen_recommendations: set[tuple[str, str]] = set()
    for event_id, action, ebay_id, raw, created in rows:
        item_id = str(ebay_id or "")
        if action != "performance_advice_feedback":
            continue
        try:
            details = json.loads(raw or "{}")
        except (TypeError, json.JSONDecodeError):
            continue
        recommendation_id = str(details.get("recommendationId") or "")
        recommendation_key = (item_id, recommendation_id)
        if recommendation_key in seen_recommendations:
            continue
        seen_recommendations.add(recommendation_key)
        if item_id in result:
            continue
        if details.get("actionPlanned") is not True:
            continue
        due_at = _nonnegative_int(details.get("followUpDueAt"))
        follow_up = completed.get(int(event_id))
        result[item_id] = {
            "initialFeedbackEventId": int(event_id),
            "recommendationId": recommendation_id,
            "adviceCode": str(details.get("adviceCode") or ""),
            "createdAt": int(created),
            "dueAt": due_at,
            "due": bool(due_at and due_at <= current),
            "status": "completed" if follow_up else "pending",
            "baselineEvidence": _evidence_snapshot(details.get("baselineEvidence")),
            "result": follow_up,
        }
    return result


def _concurrent_changes(
    conn,
    shop_id: int,
    ebay_id: str,
    first: int,
    last: int,
    action_type: str,
) -> list[dict]:
    expected_fields = {
        "price": {"sale_price"},
        "listing_content": {"title", "category_id", "category_name", "aspects"},
        "advertising": {"ad_rate"},
    }.get(action_type, set())
    changes = []
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "ebayListingFieldChanges" in tables:
        for field, observed_at in conn.execute(
            """SELECT field, observedAt FROM ebayListingFieldChanges
               WHERE shopId=? AND ebayId=? AND observedAt>? AND observedAt<=?
                 AND field IN ('sale_price','title','category_id','category_name','aspects','ad_rate')
               ORDER BY observedAt, field""",
            (int(shop_id), str(ebay_id), int(first), int(last)),
        ):
            if str(field) not in expected_fields:
                changes.append({
                    "kind": "listing_field", "field": str(field),
                    "day": datetime.fromtimestamp(int(observed_at), timezone.utc).date().isoformat(),
                })
    if "ebayActivityEvents" in tables:
        for action, created in conn.execute(
            """SELECT action, created FROM ebayActivityEvents
               WHERE shopId=? AND subjectId=? AND created>? AND created<=?
                 AND action IN ('listing_source_changed','ebay_restriction_cleared')
               ORDER BY created, action""",
            (int(shop_id), str(ebay_id), int(first), int(last)),
        ):
            changes.append({
                "kind": "activity", "field": str(action),
                "day": datetime.fromtimestamp(int(created), timezone.utc).date().isoformat(),
            })
    return changes[:20]


def record_performance_advice_follow_up(
    shop_id: int,
    ebay_id: object,
    initial_feedback_event_id: object,
    *,
    outcome: str,
    action_performed: bool,
    action_type: str,
    action_date: str = "",
    comment: str = "",
    current_evidence: dict | None = None,
    request_id: str,
    actor: str,
    marketplace_id: str = "",
    now: int | None = None,
    database: str | Path = DATABASE,
) -> dict:
    item_id = str(ebay_id or "").strip()
    initial_id = _nonnegative_int(initial_feedback_event_id)
    result = str(outcome or "").strip()
    performed = action_performed
    kind = str(action_type or "").strip()
    note = str(comment or "").strip()
    if int(shop_id) <= 0 or not item_id or not initial_id:
        raise PerformanceFeedbackError("shopId, ebayId and initial feedback are required")
    if result not in FOLLOW_UP_OUTCOMES:
        raise PerformanceFeedbackError("unsupported follow-up outcome")
    if not isinstance(performed, bool):
        raise PerformanceFeedbackError("actionPerformed must be a boolean")
    if performed and kind not in FOLLOW_UP_ACTIONS - {"not_performed"}:
        raise PerformanceFeedbackError("unsupported performed action type")
    if not performed:
        kind = "not_performed"
        action_date = ""
    elif kind and not action_date:
        raise PerformanceFeedbackError("actionDate is required when an action was performed")
    if len(note) > MAX_FOLLOW_UP_COMMENT_LENGTH:
        raise PerformanceFeedbackError("follow-up comment is too long")
    if not _REQUEST_ID.fullmatch(str(request_id or "")):
        raise PerformanceFeedbackError("invalid follow-up requestId")
    if action_date:
        try:
            parsed_action_date = date.fromisoformat(str(action_date))
        except ValueError as exc:
            raise PerformanceFeedbackError("actionDate must use YYYY-MM-DD") from exc
    else:
        parsed_action_date = None
    current = int(time.time()) if now is None else int(now)
    if parsed_action_date and parsed_action_date > datetime.fromtimestamp(current, timezone.utc).date():
        raise PerformanceFeedbackError("actionDate cannot be in the future")

    with connect_database(database) as conn:
        row = conn.execute(
            """SELECT subjectId, marketplaceId, detailsJson, created
               FROM ebayActivityEvents
               WHERE id=? AND shopId=? AND action='performance_advice_feedback'""",
            (initial_id, int(shop_id)),
        ).fetchone()
        if row is None or str(row[0]) != item_id:
            raise PerformanceFeedbackError("initial feedback does not match this listing")
        try:
            initial = json.loads(row[2] or "{}")
        except (TypeError, json.JSONDecodeError) as exc:
            raise PerformanceFeedbackError("initial feedback is unreadable") from exc
        if initial.get("actionPlanned") is not True:
            raise PerformanceFeedbackError("initial feedback did not plan an action")
        due_at = _nonnegative_int(initial.get("followUpDueAt"))
        if not due_at or current < due_at:
            raise PerformanceFeedbackError("follow-up is not due yet")
        existing_rows = conn.execute(
            """SELECT detailsJson FROM ebayActivityEvents
               WHERE shopId=? AND action='performance_advice_follow_up' AND subjectId=?""",
            (int(shop_id), item_id),
        ).fetchall()
        for existing_raw, in existing_rows:
            try:
                existing = json.loads(existing_raw or "{}")
            except (TypeError, json.JSONDecodeError):
                continue
            if _nonnegative_int(existing.get("initialFeedbackEventId")) == initial_id:
                return existing
        changes = _concurrent_changes(
            conn, int(shop_id), item_id, int(row[3]), current, kind
        )
        details = {
            "initialFeedbackEventId": initial_id,
            "recommendationId": str(initial.get("recommendationId") or ""),
            "ruleVersion": str(initial.get("ruleVersion") or ""),
            "adviceCode": str(initial.get("adviceCode") or ""),
            "outcome": result,
            "actionPerformed": performed,
            "actionType": kind,
            "actionDate": parsed_action_date.isoformat() if parsed_action_date else None,
            "comment": note,
            "baselineEvidence": _evidence_snapshot(initial.get("baselineEvidence")),
            "currentEvidence": _evidence_snapshot(current_evidence),
            "concurrentChanges": changes,
            "effectIsolable": not changes,
            "followUpStatus": "completed",
        }
        record_activity_event(
            int(shop_id),
            "review",
            "performance_advice_follow_up",
            "Performance advice follow-up",
            subject_type="ebay_listing",
            subject_id=item_id,
            marketplace_id=str(marketplace_id or row[1] or ""),
            source="performance_advisor",
            actor=str(actor or "operator")[:240],
            outcome="success",
            details=details,
            source_key=f"performance_advice_follow_up:{int(shop_id)}:{request_id}",
            created_at=current,
            database=database,
            _schema_ready=True,
            _connection=conn,
        )
        return details


def performance_feedback_report(
    *,
    shop_id: int | None = None,
    since: int = 0,
    now: int | None = None,
    database: str | Path = DATABASE,
) -> dict:
    """Aggregate the latest opinion per shop/recommendation for human review."""

    clauses = ["action IN ('performance_advice_feedback','performance_advice_follow_up')", "created>=?"]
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
    follow_ups: dict[tuple[int, int], dict] = {}
    for event_id, event_shop_id, raw, created in rows:
        try:
            details = json.loads(raw or "{}")
        except (TypeError, json.JSONDecodeError):
            continue
        if details.get("initialFeedbackEventId"):
            key = (int(event_shop_id), _nonnegative_int(details.get("initialFeedbackEventId")))
            follow_ups.setdefault(key, {**details, "createdAt": int(created)})
            continue
        recommendation_id = str(details.get("recommendationId") or "")
        key = (int(event_shop_id), recommendation_id)
        if not recommendation_id or key in latest:
            continue
        latest[key] = {
            **details, "shopId": int(event_shop_id), "createdAt": int(created),
            "eventId": int(event_id),
        }

    report = {
        "responseEvents": len(rows),
        "recommendationsReviewed": len(latest),
        "byFeedback": {value: 0 for value in sorted(FEEDBACK_VALUES)},
        "byAdviceCode": {},
        "byGroup": {},
        "byReason": {},
        "actionsPlanned": 0,
        "followUpsDue": 0,
        "followUpsCompleted": len(follow_ups),
        "byFollowUpOutcome": {value: 0 for value in sorted(FOLLOW_UP_OUTCOMES)},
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
            completed = (int(details["shopId"]), int(details["eventId"])) in follow_ups
            if due is not None and int(due) <= current and not completed:
                report["followUpsDue"] += 1
    for details in follow_ups.values():
        outcome = str(details.get("outcome") or "")
        if outcome in report["byFollowUpOutcome"]:
            report["byFollowUpOutcome"][outcome] += 1
    return report
