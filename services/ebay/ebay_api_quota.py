"""Read the eBay application quota before a historical traffic backfill.

``getRateLimits`` uses an application token from the client-credentials flow.
It is not the shop user token that reads listing traffic. The published
default of 100 ``traffic_report`` calls per day is not stored here: only the
figure returned by eBay is a known quota. An empty response is unknown, never
unlimited.

``DAILY_ANALYTICS_CALL_RESERVE`` is our own margin for the 06:20 collection.
It is not an eBay limit.
"""

from __future__ import annotations
from projects.seller_workspace.core.database import connect_database

import fcntl
import json
import os
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import requests

from projects.seller_workspace.core.database import DATABASE, sqlite3
from projects.seller_workspace.services.ebay.client import EbayApiError

RATE_LIMIT_PATH = "/developer/analytics/v1_beta/rate_limit/"
DAILY_ANALYTICS_CALL_RESERVE = 20


def reserve_covering(measured_daily_calls: int, floor: int = DAILY_ANALYTICS_CALL_RESERVE) -> int:
    """Keep the configured margin, or more when the enabled shops need it.

    The floor is not an eBay limit. Every shop on this application shares one
    ``traffic_report`` quota, so the measured figure is their combined daily cost.
    """

    return max(int(floor), max(0, int(measured_daily_calls)))


UNKNOWN_QUOTA_PAUSE_SECONDS = 30 * 60
AUTHORIZATION_PAUSE_SECONDS = 24 * 60 * 60
RATE_LIMIT_ALERT_AFTER_SECONDS = 3 * 24 * 60 * 60
QUOTA_RESOURCE = "traffic_report"
WORKSPACE_ROOT = Path(__file__).resolve().parents[2]
QUOTA_LOG = WORKSPACE_ROOT / "runtime" / "logs" / "analytics-quota.log"
LOCK_PATH = WORKSPACE_ROOT / "runtime" / "locks" / "analytics-traffic.lock"

SCHEMA = """
CREATE TABLE IF NOT EXISTS ebayAnalyticsQuotaState (
    resource TEXT PRIMARY KEY,
    pausedUntil INTEGER,
    reason TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT 'UNKNOWN',
    quotaLimit INTEGER,
    quotaRemaining INTEGER,
    quotaUsed INTEGER,
    resetAt TEXT NOT NULL DEFAULT '',
    timeWindow INTEGER,
    callsForOneDay INTEGER,
    callsDaily INTEGER NOT NULL DEFAULT 0,
    callsBackfill INTEGER NOT NULL DEFAULT 0,
    http429Count INTEGER NOT NULL DEFAULT 0,
    firstRefusedAt INTEGER,
    alertedOn TEXT NOT NULL DEFAULT '',
    pendingDays INTEGER NOT NULL DEFAULT 0,
    updated INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS ebayAnalyticsQuotaObservations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    runId TEXT NOT NULL DEFAULT '',
    shopId INTEGER,
    phase TEXT NOT NULL DEFAULT 'point',
    trigger TEXT NOT NULL DEFAULT '',
    observedAt INTEGER NOT NULL,
    state TEXT NOT NULL,
    api TEXT NOT NULL DEFAULT '',
    resource TEXT NOT NULL DEFAULT '',
    quotaLimit INTEGER,
    quotaRemaining INTEGER,
    quotaUsed INTEGER,
    resetAt TEXT NOT NULL DEFAULT '',
    timeWindow INTEGER,
    callsForOneDay INTEGER,
    actualCalls INTEGER,
    reserve INTEGER,
    decision TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_ebayAnalyticsQuotaObservations_observed
    ON ebayAnalyticsQuotaObservations(observedAt DESC);
"""


@dataclass(frozen=True)
class RateWindow:
    limit: int
    remaining: int
    reset_at: str
    window: int

    @property
    def used(self) -> int:
        return max(0, self.limit - self.remaining)


@dataclass(frozen=True)
class TrafficQuota:
    state: str
    api_context: str = ""
    api_name: str = ""
    resource: str = ""
    windows: tuple[RateWindow, ...] = ()
    reason: str = ""
    candidates: tuple[str, ...] = ()

    @property
    def primary(self) -> RateWindow | None:
        if not self.windows:
            return None
        return max(self.windows, key=lambda item: (item.window, item.limit))

    def as_dict(self) -> dict:
        primary = self.primary
        context = self.api_context
        name = self.api_name
        if context and name and (name == context or name in context):
            api = context
        elif context and name and context in name:
            api = name
        else:
            api = ".".join(part for part in (context, name) if part)
        return {
            "state": self.state,
            "api": api,
            "resource": self.resource,
            "limit": None if primary is None else primary.limit,
            "used": None if primary is None else primary.used,
            "remaining": None if primary is None else primary.remaining,
            "reset_at": "" if primary is None else primary.reset_at,
            "window": None if primary is None else primary.window,
            "reason": self.reason,
        }


def ensure_quota_state(database: str | Path = DATABASE) -> None:
    with connect_database(database) as conn:
        conn.executescript(SCHEMA)


def retry_after_seconds(headers, *, now: int | None = None) -> int | None:
    """Return a ``Retry-After`` delay in seconds, when eBay sends one."""

    if headers is None:
        return None
    try:
        raw = headers.get("Retry-After")
    except AttributeError:
        return None
    if raw is None or not str(raw).strip():
        return None
    text = str(raw).strip()
    if text.isdigit():
        return int(text)
    try:
        moment = parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    current = int(time.time()) if now is None else int(now)
    return max(0, int(moment.timestamp()) - current)


def rate_headers(headers) -> dict[str, str]:
    """Keep quota headers. Authorization and long values are dropped."""

    if headers is None:
        return {}
    kept = {}
    try:
        pairs = list(headers.items())
    except AttributeError:
        return {}
    for key, value in pairs:
        name = str(key).casefold()
        if name != "retry-after" and "rate" not in name and "quota" not in name and not name.endswith("-limit"):
            continue
        text = str(value)
        if "bearer" in text.casefold() or len(text) > 200:
            continue
        kept[str(key)] = text[:200]
    return kept


def parse_reset_epoch(reset_at: str | None) -> int | None:
    if not reset_at or not str(reset_at).strip():
        return None
    text = str(reset_at).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return int(moment.timestamp())


def _compact(value: object) -> str:
    return "".join(character for character in str(value or "").casefold() if character.isalnum())


def _resource_names(payload: dict) -> tuple[str, ...]:
    names = []
    for api in payload.get("rateLimits") or []:
        if not isinstance(api, dict):
            continue
        context = api.get("apiContext") or ""
        api_name = api.get("apiName") or ""
        for resource in api.get("resources") or []:
            if isinstance(resource, dict):
                names.append(f"{context}/{api_name}/{resource.get('name') or ''}")
    return tuple(names)


def _windows(resource: dict) -> tuple[RateWindow, ...]:
    windows = []
    for rate in resource.get("rates") or []:
        if not isinstance(rate, dict):
            continue
        try:
            limit = int(rate["limit"])
            remaining = int(rate["remaining"])
            window = int(rate["timeWindow"])
        except (KeyError, TypeError, ValueError):
            continue
        windows.append(
            RateWindow(
                limit=limit,
                remaining=remaining,
                reset_at=str(rate.get("reset") or ""),
                window=window,
            )
        )
    return tuple(windows)


def parse_traffic_quota(payload: dict | None) -> TrafficQuota:
    """Find the Sell Analytics traffic resource. Anything else is unknown."""

    if not isinstance(payload, dict) or not payload.get("rateLimits"):
        return TrafficQuota(state="UNKNOWN", reason="empty quota response")
    candidates = _resource_names(payload)
    matches = []
    for api in payload.get("rateLimits") or []:
        if not isinstance(api, dict):
            continue
        context = _compact(api.get("apiContext"))
        api_name = _compact(api.get("apiName"))
        for resource in api.get("resources") or []:
            if not isinstance(resource, dict):
                continue
            resource_name = _compact(resource.get("name"))
            if "trafficreport" not in resource_name and "gettrafficreport" not in resource_name:
                continue
            windows = _windows(resource)
            if not windows:
                continue
            rank = int(context == "sell") + int("analytics" in api_name)
            matches.append((rank, api, resource, windows))
    if not matches:
        interesting = tuple(name for name in candidates if "traffic" in name.casefold() or "analytics" in name.casefold())
        return TrafficQuota(
            state="UNKNOWN",
            reason="traffic_report quota not found",
            candidates=interesting[:40] or candidates[:40],
        )
    _rank, api, resource, windows = max(matches, key=lambda item: item[0])
    return TrafficQuota(
        state="KNOWN",
        api_context=str(api.get("apiContext") or ""),
        api_name=str(api.get("apiName") or ""),
        resource=str(resource.get("name") or ""),
        windows=windows,
    )


def evaluate_backfill(
    quota: TrafficQuota,
    calls_needed: int,
    *,
    reserve: int = DAILY_ANALYTICS_CALL_RESERVE,
) -> dict:
    """Allow one historical day only when the remaining calls cover it and the reserve."""

    needed = max(1, int(calls_needed))
    if quota.state != "KNOWN" or quota.primary is None:
        return {"action": "suspend", "reason": quota.reason or "quota unknown", "resume_at": ""}
    required = needed + max(0, int(reserve))
    primary = quota.primary
    if primary.remaining < required:
        return {
            "action": "defer",
            "reason": "remaining calls are below one backfill day plus the daily reserve",
            "resume_at": primary.reset_at,
            "remaining": primary.remaining,
            "limit": primary.limit,
            "required": required,
        }
    for window in quota.windows:
        if window.remaining < needed:
            return {
                "action": "defer",
                "reason": "a shorter limit cannot fit one collection day",
                "resume_at": window.reset_at,
                "remaining": window.remaining,
                "limit": window.limit,
                "required": needed,
            }
    return {
        "action": "allow",
        "reason": "",
        "resume_at": primary.reset_at,
        "remaining": primary.remaining,
        "limit": primary.limit,
        "required": required,
    }


def resume_epoch(resume_at: str | None, now: int, retry_after: int | None = None) -> int:
    """Choose the next legal attempt. Unknown information waits, it does not retry at once."""

    current = int(now)
    moments = []
    if retry_after is not None:
        moments.append(current + max(0, int(retry_after)))
    reset_at = parse_reset_epoch(resume_at)
    if reset_at is not None and reset_at > current:
        moments.append(reset_at)
    if not moments:
        return current + UNKNOWN_QUOTA_PAUSE_SECONDS
    return max(moments)


def within_daily_priority_window(now: int) -> bool:
    """Keep the minutes around 06:20 local time for the daily collection."""

    local = time.localtime(int(now))
    minutes = local.tm_hour * 60 + local.tm_min
    return 5 * 60 + 50 <= minutes <= 6 * 60 + 50


def read_traffic_quota(
    *,
    session=None,
    token_provider=None,
    base_url: str | None = None,
    timeout: float = 30,
) -> TrafficQuota:
    """Call ``getRateLimits`` with the application token. The token is never returned."""

    if token_provider is None:
        from projects.seller_workspace.services.ebay.app_tokens import get_ebay_application_token

        token_provider = get_ebay_application_token
    if base_url is None:
        from projects.seller_workspace.services.ebay.rest_client import load_ebay_rest_api_url

        base_url = load_ebay_rest_api_url()
    http = session or requests.Session()
    url = base_url.rstrip("/") + RATE_LIMIT_PATH
    last_status = 0
    for params in ({"api_context": "sell.analytics"}, None):
        payload, status = _get_rate_limits(http, token_provider, url, params, timeout)
        last_status = status
        if status == 200 and payload:
            quota = parse_traffic_quota(payload)
            if quota.state == "KNOWN":
                return quota
        elif status not in {200, 204}:
            return TrafficQuota(state="UNKNOWN", reason=f"quota request failed with HTTP {status}")
    reason = "empty quota response" if last_status in {0, 200, 204} else f"quota request failed with HTTP {last_status}"
    return TrafficQuota(state="UNKNOWN", reason=reason)


def _get_rate_limits(session, token_provider, url: str, params: dict | None, timeout: float) -> tuple[dict | None, int]:
    force_refresh = False
    response = None
    for _attempt in range(2):
        try:
            token = token_provider(force_refresh)
        except EbayApiError as exc:
            raise EbayApiError("Unable to request an eBay application token") from exc
        try:
            response = session.get(
                url,
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                params=params,
                timeout=timeout,
            )
        except requests.RequestException as exc:
            raise EbayApiError("Unable to call eBay getRateLimits") from exc
        if response.status_code == 401 and not force_refresh:
            force_refresh = True
            continue
        break
    if response is None:
        return None, 0
    if response.status_code == 204 or not response.content:
        return None, response.status_code
    if response.status_code != 200:
        return None, response.status_code
    try:
        payload = response.json()
    except (TypeError, ValueError) as exc:
        raise EbayApiError("eBay getRateLimits returned invalid JSON") from exc
    if not isinstance(payload, dict):
        return None, response.status_code
    return payload, response.status_code


def backfill_pause(now: int, database: str | Path = DATABASE) -> dict | None:
    ensure_quota_state(database)
    with connect_database(database) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT pausedUntil, reason FROM ebayAnalyticsQuotaState WHERE resource=?",
            (QUOTA_RESOURCE,),
        ).fetchone()
    if row is None or row["pausedUntil"] is None or int(row["pausedUntil"]) <= int(now):
        return None
    return {"pausedUntil": int(row["pausedUntil"]), "reason": row["reason"]}


def set_backfill_pause(until: int, reason: str, *, now: int, database: str | Path = DATABASE) -> None:
    ensure_quota_state(database)
    with connect_database(database) as conn:
        conn.execute(
            """
            INSERT INTO ebayAnalyticsQuotaState (resource, pausedUntil, reason, updated)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(resource) DO UPDATE SET
                pausedUntil=excluded.pausedUntil,
                reason=excluded.reason,
                updated=excluded.updated
            """,
            (QUOTA_RESOURCE, int(until), reason[:300], int(now)),
        )


def clear_backfill_pause(database: str | Path = DATABASE, *, now: int) -> None:
    ensure_quota_state(database)
    with connect_database(database) as conn:
        conn.execute(
            """
            UPDATE ebayAnalyticsQuotaState
            SET pausedUntil=NULL, reason='', firstRefusedAt=NULL, updated=?
            WHERE resource=?
            """,
            (int(now), QUOTA_RESOURCE),
        )


def remember_rate_limit(
    shop_id: int,
    *,
    now: int,
    retry_after: int | None,
    database: str | Path = DATABASE,
) -> int:
    """Suspend historical retries after HTTP 429 and alert when the refusal lasts for days."""

    ensure_quota_state(database)
    with connect_database(database) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM ebayAnalyticsQuotaState WHERE resource=?", (QUOTA_RESOURCE,)).fetchone()
    reset_at = "" if row is None else str(row["resetAt"] or "")
    until = resume_epoch(reset_at, now, retry_after)
    first_refused = int(now) if row is None or row["firstRefusedAt"] is None else int(row["firstRefusedAt"])
    http_429 = 0 if row is None else int(row["http429Count"] or 0)
    with connect_database(database) as conn:
        conn.execute(
            """
            INSERT INTO ebayAnalyticsQuotaState (
                resource, pausedUntil, reason, state, firstRefusedAt, http429Count, updated
            ) VALUES (?, ?, ?, 'KNOWN', ?, ?, ?)
            ON CONFLICT(resource) DO UPDATE SET
                pausedUntil=excluded.pausedUntil,
                reason=excluded.reason,
                firstRefusedAt=COALESCE(ebayAnalyticsQuotaState.firstRefusedAt, excluded.firstRefusedAt),
                http429Count=ebayAnalyticsQuotaState.http429Count + 1,
                updated=excluded.updated
            """,
            (QUOTA_RESOURCE, until, "HTTP 429", first_refused, http_429 + 1, int(now)),
        )
    if int(now) - first_refused >= RATE_LIMIT_ALERT_AFTER_SECONDS:
        _alert_persistent_refusal(shop_id, first_refused, now, database)
    return until


def remember_authorization_failure(shop_id: int, *, now: int, database: str | Path = DATABASE) -> int:
    until = int(now) + AUTHORIZATION_PAUSE_SECONDS
    set_backfill_pause(until, "authorization", now=now, database=database)
    _record_quota_activity(
        shop_id,
        "Relevé suspendu : autorisation eBay",
        "error",
        now,
        database,
        {"status": "authorization"},
    )
    return until


def note_traffic_calls(kind: str, calls: int, *, now: int, database: str | Path = DATABASE) -> None:
    if int(calls) <= 0 or kind not in {"daily", "backfill"}:
        return
    ensure_quota_state(database)
    column = "callsDaily" if kind == "daily" else "callsBackfill"
    with connect_database(database) as conn:
        conn.execute(
            f"""
            INSERT INTO ebayAnalyticsQuotaState (resource, {column}, updated)
            VALUES (?, ?, 0)
            ON CONFLICT(resource) DO UPDATE SET
                {column}=ebayAnalyticsQuotaState.{column} + excluded.{column}
            """,
            (QUOTA_RESOURCE, int(calls)),
        )


def save_quota_observation(
    quota: TrafficQuota,
    decision: dict,
    *,
    calls_for_one_day: int,
    pending_days: int,
    now: int,
    database: str | Path = DATABASE,
    run_id: str = "",
    shop_id: int | None = None,
    phase: str = "point",
    trigger: str = "",
    actual_calls: int | None = None,
    reserve: int | None = None,
) -> None:
    """Append one quota line and remember the latest known window."""

    ensure_quota_state(database)
    public = quota.as_dict()
    reset_at = str(public.get("reset_at") or "")
    with connect_database(database) as conn:
        previous = conn.execute(
            "SELECT resetAt, callsDaily, callsBackfill, http429Count FROM ebayAnalyticsQuotaState WHERE resource=?",
            (QUOTA_RESOURCE,),
        ).fetchone()
        same_window = previous is not None and str(previous[0] or "") == reset_at and reset_at
        calls_daily = int(previous[1] or 0) if same_window else 0
        calls_backfill = int(previous[2] or 0) if same_window else 0
        http_429 = int(previous[3] or 0) if same_window else 0
        conn.execute(
            """INSERT INTO ebayAnalyticsQuotaObservations (
                   runId, shopId, phase, trigger, observedAt, state, api, resource,
                   quotaLimit, quotaRemaining, quotaUsed, resetAt, timeWindow,
                   callsForOneDay, actualCalls, reserve, decision, reason
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (str(run_id or ""), shop_id, str(phase or "point"), str(trigger or ""), int(now),
             quota.state, str(public.get("api") or ""), str(public.get("resource") or QUOTA_RESOURCE),
             public["limit"], public["remaining"], public["used"], reset_at, public["window"],
             int(calls_for_one_day), actual_calls, reserve,
             str(decision.get("action") or ""), str(decision.get("reason") or quota.reason or "")),
        )
        if quota.state != "KNOWN" or quota.primary is None:
            previous = None
        if quota.state == "KNOWN" and quota.primary is not None:
            conn.execute(
            """
            INSERT INTO ebayAnalyticsQuotaState (
                resource, state, quotaLimit, quotaRemaining, quotaUsed, resetAt, timeWindow,
                callsForOneDay, callsDaily, callsBackfill, http429Count, pendingDays, updated
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(resource) DO UPDATE SET
                state=excluded.state,
                quotaLimit=excluded.quotaLimit,
                quotaRemaining=excluded.quotaRemaining,
                quotaUsed=excluded.quotaUsed,
                resetAt=excluded.resetAt,
                timeWindow=excluded.timeWindow,
                callsForOneDay=excluded.callsForOneDay,
                callsDaily=excluded.callsDaily,
                callsBackfill=excluded.callsBackfill,
                http429Count=excluded.http429Count,
                pendingDays=excluded.pendingDays,
                updated=excluded.updated
            """,
                (
                QUOTA_RESOURCE,
                quota.state,
                public["limit"],
                public["remaining"],
                public["used"],
                reset_at,
                public["window"],
                int(calls_for_one_day),
                calls_daily,
                calls_backfill,
                http_429,
                int(pending_days),
                int(now),
                ),
            )
    line = {
        "date": datetime.fromtimestamp(int(now), timezone.utc).date().isoformat(),
        "api": public["api"] or "sell.analytics",
        "resource": public["resource"] or QUOTA_RESOURCE,
        "state": quota.state,
        "quota_limit": public["limit"],
        "quota_remaining": public["remaining"],
        "reset_at": reset_at,
        "window": public["window"],
        "calls_for_one_day": int(calls_for_one_day),
        "calls_daily": calls_daily,
        "calls_backfill": calls_backfill,
        "http_429_count": http_429,
        "backfill_pending_days": int(pending_days),
        "decision": decision.get("action"),
        "reason": decision.get("reason") or "",
        "run_id": str(run_id or ""),
        "shop_id": shop_id,
        "phase": str(phase or "point"),
        "trigger": str(trigger or ""),
        "actual_calls": actual_calls,
        "reserve": reserve,
    }
    QUOTA_LOG.parent.mkdir(parents=True, exist_ok=True)
    with QUOTA_LOG.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(line, ensure_ascii=False) + "\n")


def _alert_persistent_refusal(shop_id: int, first_refused: int, now: int, database: str | Path) -> None:
    today = datetime.fromtimestamp(int(now), timezone.utc).date().isoformat()
    with connect_database(database) as conn:
        alerted = conn.execute(
            "SELECT alertedOn FROM ebayAnalyticsQuotaState WHERE resource=?",
            (QUOTA_RESOURCE,),
        ).fetchone()
        if alerted is not None and alerted[0] == today:
            return
        conn.execute(
            "UPDATE ebayAnalyticsQuotaState SET alertedOn=?, updated=? WHERE resource=?",
            (today, int(now), QUOTA_RESOURCE),
        )
    _record_quota_activity(
        shop_id,
        "Quota eBay : relevés suspendus depuis plusieurs jours",
        "error",
        now,
        database,
        {"firstRefusedAt": first_refused, "status": "rate_limited"},
    )


def _record_quota_activity(shop_id: int, title: str, category: str, now: int, database: str | Path, details: dict) -> None:
    if int(shop_id) <= 0:
        return
    from projects.seller_workspace.services.ebay.activity import record_activity_event

    record_activity_event(
        int(shop_id),
        category,
        "daily_collection",
        title,
        subject_type="shop",
        subject_id=str(shop_id),
        source="listing_performance",
        outcome="error",
        details=details,
        source_key=f"listing_quota:{shop_id}:{title}:{int(now)}",
        created_at=int(now),
        database=database,
    )


@contextmanager
def analytics_collection_lock(*, blocking: bool, timeout: float = 0, path: Path | None = None):
    """Share one traffic lock between the daily job and the five-minute pass.

    The file lives outside ``/tmp`` and is writable by the accounts that run
    those jobs. The caller skips the backfill when the lock is already held.
    """

    lock_path = path or LOCK_PATH
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    previous = os.umask(0)
    try:
        descriptor = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o666)
    finally:
        os.umask(previous)
    acquired = False
    try:
        try:
            os.chmod(lock_path, 0o666)
        except OSError:
            pass
        deadline = time.monotonic() + max(0, timeout)
        while True:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except BlockingIOError:
                if not blocking or time.monotonic() >= deadline:
                    break
                time.sleep(0.05)
        yield acquired
    finally:
        if acquired:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)
