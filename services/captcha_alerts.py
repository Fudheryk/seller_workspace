from __future__ import annotations

import fcntl
import html
import hashlib
import ipaddress
import json
import os
import socket
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from projects.seller_workspace.core.database import DATABASE, connect_database
from projects.seller_workspace.core.logging import LogLevel, console


MAX_CONTEXT_LENGTH = 512
CAPTCHA_ALERT_DEDUP_SECONDS = 60 * 60
CAPTCHA_RECAP_INTERVAL_SECONDS = 30 * 60
CAPTCHA_DELIVERY_STATE_NAME = "captcha_email_delivery"
CAPTCHA_EMAIL_LOCK_PATH = Path("/tmp/project-captcha-email.lock")
CAPTCHA_RECAP_MAX_ROWS = 50


def request_client_context(req: Any) -> dict[str, str]:
    """Return bounded client metadata, trusting XFF only from a local proxy."""

    peer = _bounded(getattr(req, "remote_addr", ""))
    forwarded = _bounded(getattr(req, "headers", {}).get("X-Forwarded-For", ""))
    client_ip = peer
    try:
        trusted_proxy = ipaddress.ip_address(peer).is_loopback
    except ValueError:
        trusted_proxy = False
    if trusted_proxy and forwarded:
        client_ip = _bounded(forwarded.split(",", 1)[0].strip())
    headers = getattr(req, "headers", {})
    return {
        "clientIp": client_ip or "unknown",
        "proxyPeerIp": peer or "unknown",
        "userAgent": _bounded(headers.get("User-Agent", "")) or "unknown",
        "origin": _bounded(headers.get("Origin", "")) or "unknown",
    }


def server_client_context(*, user_agent: str = "") -> dict[str, str]:
    hostname = _bounded(socket.gethostname()) or "unknown"
    try:
        local_ip = _bounded(socket.gethostbyname(hostname)) or "unknown"
    except OSError:
        local_ip = "unknown"
    return {
        "clientIp": local_ip,
        "proxyPeerIp": "not_applicable",
        "userAgent": _bounded(user_agent) or "unknown",
        "origin": f"server:{hostname}",
    }


def notify_captcha_detected(
    *,
    source: str,
    provider: str,
    source_url: str,
    message: str,
    observed_at: int | None = None,
    shop_id: int | None = None,
    product_id: int | None = None,
    job_id: int | None = None,
    worker_id: str = "",
    client_context: dict[str, str] | None = None,
    incident_key: str = "",
    database: str | Path = DATABASE,
    email_enabled: bool = True,
) -> dict[str, Any]:
    """Audit and email one CAPTCHA incident without affecting the scrape flow."""

    timestamp = int(time.time()) if observed_at is None else int(observed_at)
    context = {key: _bounded(value) for key, value in (client_context or {}).items()}
    shops = _affected_shop_ids(shop_id=shop_id, product_id=product_id, database=database)
    details = {
        "captcha": True,
        "provider": _bounded(provider),
        "url": _bounded(source_url, 2048),
        "message": _bounded(message),
        "detectionSource": _bounded(source),
        "productId": int(product_id) if product_id is not None else None,
        "jobId": int(job_id) if job_id is not None else None,
        "workerId": _bounded(worker_id),
        "incidentKey": _bounded(incident_key),
        **context,
    }
    dedupe_key = _dedupe_key(details, timestamp)
    new_incident, event_ids = _record_activity(shops, details, timestamp, dedupe_key, database)

    sent = False
    error = None
    delivery_kind = None
    delivery_allowed = _email_delivery_allowed()
    if email_enabled and delivery_allowed and new_incident:
        try:
            delivery = _deliver_due_email(
                database=database,
                now=int(time.time()),
                immediate_details=details,
                immediate_shops=shops,
                immediate_event_ids=event_ids,
            )
            sent = bool(delivery["sent"])
            delivery_kind = delivery["kind"]
        except Exception as exc:  # alert failure must never alter stock or queue processing
            error = str(exc)
            console(LogLevel.ERROR, f"CAPTCHA email alert failed: {exc}", False)
    return {
        "auditedShopIds": shops,
        "emailSent": sent,
        "emailError": error,
        "emailDeliveryKind": delivery_kind,
        "duplicateSuppressed": not new_incident,
        "recapQueued": bool(new_incident and email_enabled and delivery_allowed and not sent),
        "testDeliverySuppressed": bool(email_enabled and not delivery_allowed),
    }


def flush_captcha_recap(
    *,
    database: str | Path = DATABASE,
    now: int | None = None,
    email_enabled: bool = True,
) -> dict[str, Any]:
    """Send at most one due CAPTCHA recap, without inventing empty reminders."""

    current_time = int(time.time()) if now is None else int(now)
    if not email_enabled or not _email_delivery_allowed():
        return {"sent": False, "kind": None, "pending": 0, "deliverySuppressed": True}
    try:
        with _captcha_email_lock():
            state = _delivery_state(database)
            pending = _pending_incidents(database, state[0] if state else 0)
            if state is None:
                # Before this grouped workflow existed, each audited incident was
                # emailed immediately.  Adopt those rows without replaying them.
                if pending:
                    _write_delivery_state(
                        database,
                        max(item["eventId"] for item in pending),
                        current_time,
                    )
                return {"sent": False, "kind": "bootstrap", "pending": 0}
            if not pending:
                return {"sent": False, "kind": None, "pending": 0}
            if current_time - state[1] < CAPTCHA_RECAP_INTERVAL_SECONDS:
                return {"sent": False, "kind": None, "pending": len(pending)}
            _send_recap_email(pending, current_time)
            _write_delivery_state(
                database,
                max(item["eventId"] for item in pending),
                current_time,
            )
            return {"sent": True, "kind": "recap", "pending": len(pending)}
    except Exception as exc:
        console(LogLevel.ERROR, f"CAPTCHA recap email failed: {exc}", False)
        return {"sent": False, "kind": None, "pending": 0, "emailError": str(exc)}


def supplier_monitor_job_context(job_id: int, *, database: str | Path = DATABASE) -> dict[str, Any]:
    with connect_database(database) as conn:
        row = conn.execute(
            """SELECT productId,shopId,provider,sourceUrl,targetCountry,workerId
               FROM supplierMonitorJobs WHERE id=?""",
            (int(job_id),),
        ).fetchone()
    if not row:
        return {}
    return {
        "productId": int(row[0]),
        "shopId": int(row[1]),
        "provider": str(row[2]),
        "sourceUrl": str(row[3]),
        "targetCountry": str(row[4]),
        "workerId": str(row[5] or ""),
    }


def _affected_shop_ids(*, shop_id: int | None, product_id: int | None, database: str | Path) -> list[int]:
    if shop_id is not None and int(shop_id) > 0:
        return [int(shop_id)]
    if product_id is None:
        return []
    try:
        with connect_database(database) as conn:
            rows = conn.execute(
                "SELECT DISTINCT shopId FROM listings WHERE productId=? ORDER BY shopId",
                (int(product_id),),
            ).fetchall()
        return [int(row[0]) for row in rows]
    except Exception:
        return []


def _record_activity(shops, details, timestamp, dedupe_key, database) -> tuple[bool, tuple[int, ...]]:
    try:
        from projects.seller_workspace.services.ebay.activity import (
            initialize_activity_schema,
            record_activity_event,
        )

        subject_id = str(details.get("productId") or details.get("jobId") or "")
        initialize_activity_schema(database)
        audit_shops = list(shops) or _fallback_audit_shop_ids(database)
        inserted = False
        event_ids: list[int] = []
        with connect_database(database) as conn:
            conn.execute("BEGIN IMMEDIATE")
            for current_shop_id in audit_shops:
                source_key = f"supplier_captcha:{current_shop_id}:{dedupe_key}"
                before = conn.total_changes
                record_activity_event(
                    current_shop_id,
                    "error",
                    "supplier_captcha_detected",
                    f"CAPTCHA {details.get('provider') or 'supplier'} detected",
                    subject_type="product" if details.get("productId") else "supplier",
                    subject_id=subject_id,
                    source=str(details.get("detectionSource") or "supplier_scrape"),
                    outcome="error",
                    details=details,
                    source_key=source_key,
                    created_at=timestamp,
                    database=database,
                    _schema_ready=True,
                    _connection=conn,
                )
                inserted = inserted or conn.total_changes > before
                row = conn.execute(
                    "SELECT id FROM ebayActivityEvents WHERE sourceKey=?",
                    (source_key,),
                ).fetchone()
                if row:
                    event_ids.append(int(row[0]))
        return inserted, tuple(event_ids)
    except Exception as exc:
        console(LogLevel.ERROR, f"Could not audit CAPTCHA detection: {exc}", False)
        # An audit failure must not hide the incident email.
        return True, ()


def _fallback_audit_shop_ids(database: str | Path) -> list[int]:
    """Give unassigned server incidents an audit home without claiming ownership."""

    try:
        with connect_database(database) as conn:
            row = conn.execute("SELECT id FROM shops ORDER BY id LIMIT 1").fetchone()
        return [int(row[0])] if row else []
    except Exception:
        return []


def _deliver_due_email(
    *,
    database: str | Path,
    now: int,
    immediate_details: dict[str, Any],
    immediate_shops: list[int],
    immediate_event_ids: tuple[int, ...],
) -> dict[str, Any]:
    """Deliver the first alert immediately, then one aggregated email per interval."""

    with _captcha_email_lock():
        state = _delivery_state(database)
        if state is None:
            _send_single_email(immediate_details, immediate_shops, now)
            through_event_id = max(immediate_event_ids, default=_latest_captcha_event_id(database))
            _write_delivery_state(database, through_event_id, now)
            return {"sent": True, "kind": "immediate"}

        pending = _pending_incidents(database, state[0])
        if now - state[1] < CAPTCHA_RECAP_INTERVAL_SECONDS:
            return {"sent": False, "kind": None}
        if not pending:
            # This can only occur when activity persistence failed. Preserve the
            # immediate incident rather than silently losing the notification.
            _send_recap_email(
                [{"eventId": state[0], "shopId": None, "created": now, **immediate_details}],
                now,
            )
            _write_delivery_state(database, state[0], now)
            return {"sent": True, "kind": "recap"}
        _send_recap_email(pending, now)
        _write_delivery_state(database, max(item["eventId"] for item in pending), now)
        return {"sent": True, "kind": "recap"}


@contextmanager
def _captcha_email_lock():
    CAPTCHA_EMAIL_LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    with CAPTCHA_EMAIL_LOCK_PATH.open("a+", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _delivery_state(database: str | Path) -> tuple[int, int] | None:
    try:
        with connect_database(database) as conn:
            row = conn.execute(
                "SELECT projectedThrough,updated FROM ebayActivityProjectionState WHERE name=?",
                (CAPTCHA_DELIVERY_STATE_NAME,),
            ).fetchone()
    except Exception:
        return None
    return (int(row[0]), int(row[1])) if row else None


def _write_delivery_state(database: str | Path, through_event_id: int, sent_at: int) -> None:
    with connect_database(database) as conn:
        conn.execute(
            """INSERT INTO ebayActivityProjectionState(name,projectedThrough,updated)
               VALUES (?,?,?)
               ON CONFLICT(name) DO UPDATE SET
                   projectedThrough=excluded.projectedThrough,
                   updated=excluded.updated""",
            (CAPTCHA_DELIVERY_STATE_NAME, max(0, int(through_event_id)), int(sent_at)),
        )


def _latest_captcha_event_id(database: str | Path) -> int:
    try:
        with connect_database(database) as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(id),0) FROM ebayActivityEvents WHERE action='supplier_captcha_detected'"
            ).fetchone()
        return int(row[0] or 0)
    except Exception:
        return 0


def _pending_incidents(database: str | Path, after_event_id: int) -> list[dict[str, Any]]:
    try:
        with connect_database(database) as conn:
            rows = conn.execute(
                """SELECT id,shopId,created,detailsJson
                   FROM ebayActivityEvents
                   WHERE action='supplier_captcha_detected' AND id>?
                   ORDER BY id""",
                (int(after_event_id),),
            ).fetchall()
    except Exception:
        return []

    incidents: list[dict[str, Any]] = []
    seen: dict[str, int] = {}
    for event_id, shop_id, created, encoded in rows:
        try:
            details = json.loads(encoded or "{}")
        except (TypeError, json.JSONDecodeError):
            details = {}
        identity = str(details.get("incidentKey") or "").strip() or "|".join(
            str(details.get(key) or "")
            for key in ("detectionSource", "provider", "productId", "url", "workerId", "clientIp")
        )
        if identity in seen:
            incidents[seen[identity]]["eventId"] = max(
                incidents[seen[identity]]["eventId"], int(event_id)
            )
            continue
        seen[identity] = len(incidents)
        incidents.append(
            {
                "eventId": int(event_id),
                "shopId": int(shop_id),
                "created": int(created),
                **details,
            }
        )
    return incidents


def _dedupe_key(details: dict[str, Any], timestamp: int) -> str:
    bucket = int(timestamp) // CAPTCHA_ALERT_DEDUP_SECONDS
    identity = "|".join(
        str(details.get(key) or "")
        for key in ("detectionSource", "provider", "productId", "url", "workerId")
    )
    return hashlib.sha256(f"{identity}|{bucket}".encode("utf-8")).hexdigest()


def _email_delivery_allowed() -> bool:
    """Never let an automated test reach the real SMTP transport."""

    if not os.getenv("PYTEST_CURRENT_TEST"):
        return True
    return os.getenv("CAPTCHA_ALERT_ALLOW_DURING_TESTS") == "1"


def _recipient() -> str:
    from projects.seller_workspace.services.email import SMTP_BCC

    return (
        os.getenv("CAPTCHA_ALERT_EMAIL")
        or os.getenv("HEALTHCHECK_ALERT_EMAIL")
        or SMTP_BCC
        or "frederic.gilgarcia@gmail.com"
    )


def _send_single_email(details: dict[str, Any], shops: list[int], timestamp: int) -> None:
    from projects.seller_workspace.services.email import send_email

    provider = str(details.get("provider") or "supplier")
    source = str(details.get("detectionSource") or "supplier_scrape")
    send_email(
        shops[0] if shops else 1,
        f"[ALERT] CAPTCHA {provider.upper()} · {source}",
        _email_body(details, shops, timestamp),
        recipient_override=_recipient(),
    )


def _send_recap_email(incidents: list[dict[str, Any]], timestamp: int) -> None:
    from projects.seller_workspace.services.email import send_email

    if not incidents:
        return
    providers = sorted({str(item.get("provider") or "supplier").upper() for item in incidents})
    shops = sorted({int(item["shopId"]) for item in incidents if item.get("shopId")})
    send_email(
        shops[0] if shops else 1,
        f"[ALERT] CAPTCHA · récapitulatif {len(incidents)} détection(s) · {', '.join(providers)}",
        _recap_email_body(incidents, timestamp),
        recipient_override=_recipient(),
    )


def _email_body(details: dict[str, Any], shops: list[int], timestamp: int) -> str:
    rows = [
        ("Détection", details.get("detectionSource")),
        ("Fournisseur", details.get("provider")),
        ("Date UTC", time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(timestamp))),
        ("Shop(s)", ", ".join(str(value) for value in shops) or "non résolu"),
        ("Produit interne", details.get("productId") or "non résolu"),
        ("Job Supplier Monitor", details.get("jobId") or "non applicable"),
        ("Worker Chrome", details.get("workerId") or "non communiqué"),
        ("IP cliente / serveur", details.get("clientIp") or "unknown"),
        ("IP du proxy Flask", details.get("proxyPeerIp") or "unknown"),
        ("Origin", details.get("origin") or "unknown"),
        ("User-Agent", details.get("userAgent") or "unknown"),
        ("URL fournisseur", details.get("url") or "unknown"),
        ("Message", details.get("message") or "CAPTCHA detected"),
    ]
    rendered = "".join(
        f"<tr><th style='text-align:left;padding:4px 10px 4px 0'>{html.escape(str(label))}</th>"
        f"<td style='padding:4px 0;word-break:break-word'>{html.escape(str(value))}</td></tr>"
        for label, value in rows
    )
    return (
        "<h2>CAPTCHA fournisseur détecté</h2>"
        "<p>Les valeurs courantes sont préservées. Une intervention ou une reprise sera nécessaire.</p>"
        f"<table>{rendered}</table>"
    )


def _recap_email_body(incidents: list[dict[str, Any]], timestamp: int) -> str:
    displayed = incidents[:CAPTCHA_RECAP_MAX_ROWS]
    rows = []
    for item in displayed:
        source = item.get("detectionSource") or "unknown"
        provider = item.get("provider") or "unknown"
        shop = item.get("shopId") or "non résolu"
        client = item.get("clientIp") or "unknown"
        worker = item.get("workerId") or "non communiqué"
        product = item.get("productId") or "non résolu"
        event_time = time.strftime(
            "%Y-%m-%d %H:%M:%S",
            time.gmtime(int(item.get("created") or timestamp)),
        )
        url = item.get("url") or "unknown"
        domain = (urlparse(str(url)).hostname or "unknown").removeprefix("www.")
        message = item.get("message") or "CAPTCHA detected"
        cells = (event_time, provider, domain, source, shop, product, client, worker, url, message)
        rows.append(
            "<tr>" + "".join(
                f"<td style='padding:4px 8px;vertical-align:top;word-break:break-word'>{html.escape(str(value))}</td>"
                for value in cells
            ) + "</tr>"
        )
    omitted = len(incidents) - len(displayed)
    omitted_text = f"<p>{omitted} détection(s) supplémentaire(s) restent dans l'audit.</p>" if omitted else ""
    return (
        "<h2>Récapitulatif CAPTCHA fournisseur</h2>"
        f"<p>{len(incidents)} nouvelle(s) détection(s) depuis le dernier email. "
        "Les valeurs courantes ont été préservées.</p>"
        "<table><thead><tr>"
        "<th>Date UTC</th><th>Fournisseur</th><th>Domaine</th><th>Détection</th><th>Shop</th>"
        "<th>Produit</th><th>IP</th><th>Worker</th><th>URL</th><th>Message</th>"
        "</tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table>"
        + omitted_text
    )


def _bounded(value: Any, limit: int = MAX_CONTEXT_LENGTH) -> str:
    return str(value or "").strip()[:limit]
