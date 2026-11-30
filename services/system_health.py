from __future__ import annotations

import json
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from projects.seller_workspace.core.database import DATABASE
from projects.seller_workspace.services.ebay.marketplace_calendar import (
    last_completed_civil_day,
    traffic_daily_authorized,
)


HEALTH_WINDOW_SECONDS = 24 * 60 * 60
STALE_ACTIVE_JOB_SECONDS = 2 * 60 * 60
RECENT_WORKFLOW_SECONDS = 7 * 24 * 60 * 60
STORAGE_SNAPSHOT_MAX_AGE_SECONDS = 30 * 60 * 60
DAILY_TRAFFIC_GRACE_HOUR = 8
WARNING_PENALTY = 10
CRITICAL_PENALTY = 35
DEFAULT_STORAGE_HISTORY = (
    Path(__file__).resolve().parents[1]
    / "runtime"
    / "cache"
    / "sqlite-storage-health-history.json"
)


def _readonly_database(database: str | Path) -> sqlite3.Connection:
    path = Path(database).resolve()
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def _table_exists(connection: sqlite3.Connection, name: str) -> bool:
    return connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _iso(timestamp: int | None) -> str | None:
    if timestamp is None:
        return None
    return datetime.fromtimestamp(int(timestamp), timezone.utc).isoformat().replace(
        "+00:00", "Z"
    )


def _issue(
    code: str,
    severity: str,
    title: str,
    summary: str,
    *,
    resource: str,
    occurrences: int = 1,
    first_seen: int | None = None,
    last_seen: int | None = None,
    details: dict | None = None,
) -> dict:
    normalized = str(severity).lower()
    penalty = CRITICAL_PENALTY if normalized == "critical" else WARNING_PENALTY
    return {
        "code": code,
        "severity": normalized,
        "penalty": penalty,
        "title": title,
        "summary": summary,
        "resource": resource,
        "occurrences": max(1, int(occurrences)),
        "firstSeen": _iso(first_seen),
        "lastSeen": _iso(last_seen),
        "details": details or {},
    }


def _load_storage_snapshot(path: Path) -> dict | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    snapshots = payload.get("snapshots", []) if isinstance(payload, dict) else payload
    if not isinstance(snapshots, list) or not snapshots:
        return None
    values = [item for item in snapshots if isinstance(item, dict)]
    return max(values, key=lambda item: int(item.get("timestamp", 0))) if values else None


def _storage_health(path: Path, now: int) -> tuple[list[dict], dict]:
    current_path = path.with_name("sqlite-storage-health-current.json")
    daily_snapshot = _load_storage_snapshot(path)
    current_snapshot = _load_storage_snapshot(current_path)
    candidates = [
        snapshot
        for snapshot in (daily_snapshot, current_snapshot)
        if snapshot is not None
    ]
    snapshot = max(
        candidates,
        key=lambda item: int(item.get("timestamp", 0)),
        default=None,
    )
    if daily_snapshot is None:
        return [
            _issue(
                "storage_snapshot_missing",
                "critical",
                "Diagnostic SQLite indisponible",
                "Aucun snapshot de stockage exploitable n’est disponible.",
                resource="sqlite-storage-health",
            )
        ], {"snapshotAt": None, "usedPercent": None, "freeBytes": None}
    observed_at = int(snapshot.get("timestamp", 0))
    daily_observed_at = int(daily_snapshot.get("timestamp", 0))
    age = now - daily_observed_at
    issues: list[dict] = []
    if age < 0 or age > STORAGE_SNAPSHOT_MAX_AGE_SECONDS:
        issues.append(
            _issue(
                "storage_snapshot_stale",
                "critical",
                "Diagnostic SQLite périmé",
                f"Le dernier snapshot date de {max(0, age) // 3600} h.",
                resource="sqlite-storage-health",
                last_seen=daily_observed_at,
            )
        )
    for alert in snapshot.get("alerts", []):
        if not isinstance(alert, dict):
            continue
        severity = str(alert.get("severity") or "WARNING").lower()
        current = alert.get("current")
        reason = str(alert.get("reason") or "seuil dépassé")
        check = str(alert.get("check") or "storage")
        resource = str(alert.get("resource") or "sqlite")
        issues.append(
            _issue(
                f"storage_{check}_{resource}".replace("/", "_").replace(" ", "_"),
                "critical" if severity == "critical" else "warning",
                "Stockage : seuil dépassé",
                f"{check} = {current} ({reason}).",
                resource=resource,
                last_seen=observed_at,
                details={"check": check, "current": current, "reason": reason},
            )
        )
    filesystem = snapshot.get("filesystem") or {}
    return issues, {
        "snapshotAt": _iso(observed_at),
        "usedPercent": filesystem.get("usedPercent"),
        "freeBytes": filesystem.get("freeBytes"),
    }


def _supplier_health(connection: sqlite3.Connection, now: int) -> tuple[list[dict], dict]:
    issues: list[dict] = []
    counters = {
        "applied24h": 0,
        "failed24h": 0,
        "ignored24h": 0,
        "activeJobs": 0,
        "needsAction": 0,
    }
    cutoff = now - HEALTH_WINDOW_SECONDS
    if not _table_exists(connection, "supplierMonitorJobs"):
        return issues, counters
    status_rows = connection.execute(
        """SELECT status, COUNT(*) AS total FROM supplierMonitorJobs
           WHERE status NOT IN ('succeeded','failed') GROUP BY status"""
    ).fetchall()
    counters["activeJobs"] = sum(int(row["total"] or 0) for row in status_rows)
    counters["needsAction"] = sum(
        int(row["total"] or 0) for row in status_rows if row["status"] == "needs_action"
    )
    if _table_exists(connection, "listings") and _table_exists(connection, "products"):
        blockers = connection.execute(
            """
            SELECT j.productId, j.provider, j.lastErrorCode, j.lastErrorMessage,
                   MIN(j.created) AS firstSeen, MAX(j.updated) AS lastSeen,
                   MAX(MAX(1, j.attemptCount)) AS occurrences,
                   GROUP_CONCAT(DISTINCT j.status) AS jobStatuses,
                   MAX(p.title) AS productTitle, MAX(p.url) AS sourceUrl,
                   GROUP_CONCAT(DISTINCT l.shopId) AS shopIds,
                   GROUP_CONCAT(DISTINCT l.ebayId) AS ebayIds
            FROM supplierMonitorJobs j
            JOIN products p ON p.id=j.productId
            JOIN listings l ON l.productId=j.productId
            WHERE j.status='needs_action'
               OR (j.status IN ('queued','leased','received')
                   AND IFNULL(j.lastErrorCode, '')!='')
            GROUP BY j.productId, j.provider, j.lastErrorCode, j.lastErrorMessage
            ORDER BY lastSeen DESC
            """
        ).fetchall()
        for row in blockers:
            code = str(row["lastErrorCode"] or "UNKNOWN")
            message = str(row["lastErrorMessage"] or code)
            issues.append(
                _issue(
                    f"supplier_needs_action_{row['productId']}",
                    "warning",
                    f"Incident fournisseur actif · {row['productId']}",
                    f"{row['provider']} · {message}",
                    resource=f"product:{row['productId']}",
                    occurrences=int(row["occurrences"] or 1),
                    first_seen=row["firstSeen"],
                    last_seen=row["lastSeen"],
                    details={
                        "productId": int(row["productId"]),
                        "productTitle": row["productTitle"],
                        "provider": row["provider"],
                        "errorCode": code,
                        "jobStatuses": [value for value in str(row["jobStatuses"] or "").split(",") if value],
                        "sourceUrl": row["sourceUrl"],
                        "shopIds": [int(value) for value in str(row["shopIds"] or "").split(",") if value],
                        "ebayIds": [value for value in str(row["ebayIds"] or "").split(",") if value],
                    },
                )
            )
        stalled = connection.execute(
            """
            SELECT status, COUNT(*) AS total, MIN(updated) AS firstSeen,
                   MAX(updated) AS lastSeen
            FROM supplierMonitorJobs
            WHERE status IN ('queued','leased','received') AND updated<?
            GROUP BY status
            """,
            (now - STALE_ACTIVE_JOB_SECONDS,),
        ).fetchall()
        for row in stalled:
            issues.append(
                _issue(
                    f"supplier_queue_stalled_{row['status']}",
                    "warning",
                    "File fournisseur bloquée",
                    f"{row['total']} job(s) restent en état {row['status']} depuis plus de 2 h.",
                    resource="supplier-monitor",
                    occurrences=row["total"],
                    first_seen=row["firstSeen"],
                    last_seen=row["lastSeen"],
                )
            )
    if _table_exists(connection, "supplierMonitorObservations"):
        rows = connection.execute(
            """SELECT applyStatus, COUNT(*) AS total
               FROM supplierMonitorObservations WHERE receivedAt>=?
               GROUP BY applyStatus""",
            (cutoff,),
        ).fetchall()
        totals = {str(row["applyStatus"]): int(row["total"] or 0) for row in rows}
        counters["applied24h"] = totals.get("applied", 0)
        counters["failed24h"] = totals.get("failed", 0)
        counters["ignored24h"] = totals.get("ignored", 0)
    return issues, counters


def _sync_health(connection: sqlite3.Connection, now: int) -> tuple[list[dict], dict]:
    issues: list[dict] = []
    counters = {
        "ebayCompleted24h": 0,
        "ebayFailed24h": 0,
        "transportRecoveries24h": 0,
        "captchas24h": 0,
        "stalledBulkJobs": 0,
    }
    cutoff = now - HEALTH_WINDOW_SECONDS
    if _table_exists(connection, "ebaySyncRuns"):
        rows = connection.execute(
            """SELECT status, COUNT(*) AS total FROM ebaySyncRuns
               WHERE startedAt>=? GROUP BY status""",
            (cutoff,),
        ).fetchall()
        totals = {str(row["status"]): int(row["total"] or 0) for row in rows}
        counters["ebayCompleted24h"] = totals.get("completed", 0)
        counters["ebayFailed24h"] = sum(
            total for status, total in totals.items() if status != "completed"
        )
        failed = connection.execute(
            """SELECT id, shopId, mode, errorSummary, startedAt,
                      COALESCE(finishedAt, startedAt) AS lastSeen
               FROM ebaySyncRuns r
               WHERE startedAt>=? AND status!='completed'
                 AND NOT EXISTS (
                   SELECT 1 FROM ebaySyncRuns newer
                   WHERE newer.shopId=r.shopId AND newer.id>r.id
                     AND newer.status='completed'
                 )""",
            (cutoff,),
        ).fetchall()
        for row in failed:
            issues.append(
                _issue(
                    f"ebay_sync_failed_{row['id']}",
                    "warning",
                    "Synchronisation eBay non reprise",
                    str(row["errorSummary"] or f"Synchronisation {row['mode']} échouée"),
                    resource=f"ebay-sync:{row['id']}",
                    first_seen=row["startedAt"],
                    last_seen=row["lastSeen"],
                    details={"shopId": int(row["shopId"]), "mode": row["mode"]},
                )
            )
    if _table_exists(connection, "ebayActivityEvents"):
        counters["transportRecoveries24h"] = int(
            connection.execute(
                "SELECT COUNT(*) FROM ebayActivityEvents WHERE created>=? AND action='supplier_monitor_transport_recovered'",
                (cutoff,),
            ).fetchone()[0]
        )
        counters["captchas24h"] = int(
            connection.execute(
                "SELECT COUNT(*) FROM ebayActivityEvents WHERE created>=? AND action='supplier_captcha_detected'",
                (cutoff,),
            ).fetchone()[0]
        )
    if _table_exists(connection, "ebayBulkJobs"):
        stalled = connection.execute(
            """SELECT status, COUNT(*) AS total, MIN(created) AS firstSeen,
                      MAX(updated) AS lastSeen, GROUP_CONCAT(id) AS jobIds
               FROM ebayBulkJobs
               WHERE status IN ('queued','running') AND updated<? AND created>=?
               GROUP BY status""",
            (now - STALE_ACTIVE_JOB_SECONDS, now - RECENT_WORKFLOW_SECONDS),
        ).fetchall()
        if stalled:
            total = sum(int(row["total"] or 0) for row in stalled)
            counters["stalledBulkJobs"] = total
            states = ", ".join(
                f"{row['status']}={int(row['total'] or 0)}" for row in stalled
            )
            job_ids = [
                int(value)
                for row in stalled
                for value in str(row["jobIds"] or "").split(",")
                if value
            ]
            issues.append(
                _issue(
                    "ebay_bulk_jobs_stalled",
                    "warning",
                    "Traitements bulk interrompus",
                    f"{total} traitement(s) récent(s) sont restés actifs plus de 2 h ({states}).",
                    resource="ebay-bulk-workflow",
                    occurrences=total,
                    first_seen=min(int(row["firstSeen"]) for row in stalled),
                    last_seen=max(int(row["lastSeen"]) for row in stalled),
                    details={"jobIds": job_ids, "states": states},
                )
            )
    return issues, counters


def _traffic_health(connection: sqlite3.Connection, now: int) -> tuple[list[dict], dict]:
    issues: list[dict] = []
    counters = {"expected": 0, "validated": 0, "missing": 0}
    required = {
        "ebayDiscoveredListings",
        "shopEbayAccounts",
        "ebayListingTrafficDays",
    }
    if not all(_table_exists(connection, table) for table in required):
        return issues, counters
    paris_now = datetime.fromtimestamp(now, ZoneInfo("Europe/Paris"))
    if paris_now.hour < DAILY_TRAFFIC_GRACE_HOUR:
        return issues, counters
    pairs = connection.execute(
        """SELECT DISTINCT d.shopId, d.marketplaceId
           FROM ebayDiscoveredListings d
           JOIN shopEbayAccounts a ON a.shopId=d.shopId AND a.enabled=1
           WHERE d.remoteState='active'"""
    ).fetchall()
    moment = datetime.fromtimestamp(now, timezone.utc)
    missing: list[dict] = []
    waiting: list[dict] = []
    for row in pairs:
        marketplace = str(row["marketplaceId"] or "")
        if not traffic_daily_authorized(marketplace):
            continue
        counters["expected"] += 1
        day = last_completed_civil_day(marketplace, moment).isoformat()
        stored = connection.execute(
            """SELECT status, updated FROM ebayListingTrafficDays
               WHERE shopId=? AND marketplaceId=? AND day=?""",
            (int(row["shopId"]), marketplace, day),
        ).fetchone()
        if stored is not None and str(stored["status"]) == "validated":
            counters["validated"] += 1
            continue
        status = str(stored["status"]) if stored else "missing"
        if _table_exists(connection, "ebayListingDailyTrafficRetries") and connection.execute(
            """
            SELECT 1 FROM ebayListingDailyTrafficRetries
            WHERE shopId=? AND marketplaceId=? AND day=? AND status='pending'
              AND nextRetryAt IS NOT NULL AND nextRetryAt>?
            """,
            (int(row["shopId"]), marketplace, day, int(now)),
        ).fetchone():
            waiting.append(
                {
                    "shopId": int(row["shopId"]),
                    "marketplaceId": marketplace,
                    "day": day,
                    "status": status,
                }
            )
            continue
        counters["missing"] += 1
        missing.append(
            {
                "shopId": int(row["shopId"]),
                "marketplaceId": marketplace,
                "day": day,
                "status": status,
            }
        )
    if waiting:
        issues.append(
            _issue(
                "daily_traffic_retry_scheduled",
                "warning",
                "Reprise trafic encore prévue",
                f"{len(waiting)} journée(s) marketplace attendent une reprise déjà planifiée.",
                resource="listing-performance",
                occurrences=len(waiting),
                details={"waiting": waiting},
            )
        )
    if missing:
        issues.append(
            _issue(
                "daily_traffic_missing",
                "critical",
                "Collecte quotidienne incomplète",
                f"{len(missing)} journée(s) marketplace ne sont pas validées après l’heure limite.",
                resource="listing-performance",
                occurrences=len(missing),
                details={"missing": missing},
            )
        )
    return issues, counters


def build_system_health(
    database: str | Path = DATABASE,
    *,
    storage_history: str | Path = DEFAULT_STORAGE_HISTORY,
    now: int | None = None,
) -> dict:
    """Build one shop-independent, read-only operational health report."""

    observed_at = int(time.time() if now is None else now)
    issues, storage = _storage_health(Path(storage_history), observed_at)
    with _readonly_database(database) as connection:
        supplier_issues, supplier = _supplier_health(connection, observed_at)
        sync_issues, sync = _sync_health(connection, observed_at)
        traffic_issues, traffic = _traffic_health(connection, observed_at)
    issues.extend(supplier_issues)
    issues.extend(sync_issues)
    issues.extend(traffic_issues)
    issues.sort(
        key=lambda item: (
            0 if item["severity"] == "critical" else 1,
            item.get("lastSeen") or "",
        )
    )
    score = max(0, 100 - sum(int(item["penalty"]) for item in issues))
    if any(item["severity"] == "critical" for item in issues):
        status = "critical"
    elif issues:
        status = "warning"
    else:
        status = "healthy"
    return {
        "scope": "system",
        "generatedAt": _iso(observed_at),
        "score": score,
        "status": status,
        "issueCount": len(issues),
        "issues": issues,
        "metrics": {
            "storage": storage,
            "supplierMonitor": supplier,
            "synchronization": sync,
            "dailyTraffic": traffic,
        },
        "scoring": {
            "base": 100,
            "warningPenalty": WARNING_PENALTY,
            "criticalPenalty": CRITICAL_PENALTY,
            "repeatedOccurrencesPenalizedOnce": True,
        },
    }
