from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, connect_database
from projects.seller_workspace.core.logging import LogLevel, console
from projects.seller_workspace.product.crawl_history import record_observations
from projects.seller_workspace.services.ebay.automatic_sync import request_product_delta_sync
from projects.seller_workspace.services.ebay.performance_collection import record_supplier_offer
from projects.seller_workspace.services.supplier_monitor.repository import (
    compact_applied_catalog_observations,
    initialize_schema,
)


@dataclass(frozen=True)
class _AppliedObservation:
    observation_id: int
    product_id: int
    provider: str
    state: str
    price: float
    quantity: int
    title: str
    observed_at: int
    currency: str
    shipping: float | None
    commerce_changed: bool
    destination: str | None
    evidence_json: str


def process_pending_observations(
    *,
    limit: int = 100,
    now: int | None = None,
    database: str | Path = DATABASE,
    record_history: bool = True,
) -> dict:
    if isinstance(limit, bool) or not 1 <= int(limit) <= 1000:
        raise ValueError("limit must be between 1 and 1000")
    current = int(time.time()) if now is None else int(now)
    initialize_schema(database)
    applied: list[_AppliedObservation] = []
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute(
            """
            SELECT observation.id, observation.jobId, observation.productId,
                   observation.provider, observation.resultState,
                   observation.price, observation.shippingPrice, observation.currency,
                   observation.quantity, observation.title, observation.observedAt,
                   observation.deliveryCountry, observation.evidenceJson
            FROM supplierMonitorObservations observation
            WHERE observation.applyStatus='pending'
            ORDER BY observation.receivedAt, observation.id
            LIMIT ?
            """,
            (int(limit),),
        ).fetchall()
        for row in rows:
            (
                observation_id,
                job_id,
                product_id,
                provider,
                result_state,
                price,
                shipping_price,
                currency,
                quantity,
                title,
                observed_at,
                delivery_country,
                evidence_json,
            ) = row
            product = conn.execute(
                "SELECT price, quantity, title, created FROM products WHERE id=?",
                (int(product_id),),
            ).fetchone()
            if product is None:
                _fail_observation(conn, observation_id, job_id, current, "product no longer exists")
                continue
            if result_state not in {"CONFIRMED_AVAILABLE", "CONFIRMED_UNAVAILABLE"}:
                _fail_observation(conn, observation_id, job_id, current, "result is not confirmed")
                continue

            next_price = float(price) if price is not None and float(price) > 0 else float(product[0] or 0)
            # Browser monitoring tracks supplier availability, not the raw
            # inventory counter sometimes embedded in storefront projects.seller_workspace.scripts.
            next_quantity = 1 if result_state == "CONFIRMED_AVAILABLE" else 0
            next_title = str(title).strip() if title else str(product[2] or "")
            verified_at = max(int(product[3] or 0), int(observed_at), current)
            conn.execute(
                """
                UPDATE products
                SET price=?, quantity=?, online=1, title=?, updated=?
                WHERE id=?
                """,
                (next_price, next_quantity, next_title, verified_at, int(product_id)),
            )
            _update_tracking(conn, int(product_id), next_quantity > 0, verified_at)
            conn.execute(
                """
                UPDATE supplierMonitorObservations
                SET applyStatus='applied', appliedAt=?, applyError=NULL
                WHERE id=? AND applyStatus='pending'
                """,
                (current, int(observation_id)),
            )
            conn.execute(
                """
                UPDATE supplierMonitorJobs
                SET status='succeeded', completedAt=?, updated=?, lastErrorCode=NULL,
                    lastErrorMessage=NULL
                WHERE id=?
                """,
                (current, current, int(job_id)),
            )
            commerce_changed = float(product[0] or 0) != next_price or int(product[1] or 0) != next_quantity
            applied.append(
                _AppliedObservation(
                    observation_id=int(observation_id),
                    product_id=int(product_id),
                    provider=str(provider),
                    state=str(result_state),
                    price=next_price,
                    quantity=next_quantity,
                    title=next_title,
                    observed_at=int(observed_at),
                    currency=str(currency or ""),
                    shipping=shipping_price,
                    commerce_changed=commerce_changed,
                    destination=str(delivery_country) if delivery_country else None,
                    evidence_json=str(evidence_json or "{}"),
                )
            )

    for item in applied:
        try:
            record_supplier_offer(
                item.product_id,
                price=item.price,
                shipping=item.shipping,
                observed_at=item.observed_at,
                source="supplier_monitor",
                database=database,
            )
        except Exception as exc:
            console(
                LogLevel.ERROR,
                f"Could not record supplier offer for product {item.product_id}: {exc}",
            )
    archived: list[tuple[int, str, str | None, str]] = []
    if record_history:
        for item in applied:
            try:
                record_observations(
                    product_id=item.product_id,
                    provider=item.provider,
                    observations=[
                        {
                            "observed_at": item.observed_at,
                            "price": item.price,
                            "quantity": item.quantity,
                            "online": 1,
                            "result_code": item.state,
                            "title": item.title,
                            "availability_text": item.state,
                            "currency": item.currency,
                        }
                    ],
                    accepted_attempt=1,
                    confidence="browser_confirmed",
                    decision_reason="supplier_monitor_extension",
                )
                archived.append(
                    (
                        item.observation_id,
                        item.provider,
                        item.destination,
                        item.evidence_json,
                    )
                )
            except Exception as exc:
                # The durable observation was already applied atomically. A
                # secondary history failure must not cause a duplicate retry.
                console(
                    LogLevel.ERROR,
                    f"Could not archive supplier monitor observation for product {item.product_id}: {exc}",
                )
    if archived:
        try:
            compact_applied_catalog_observations(archived, database=database)
        except Exception as exc:
            # Application and technical history are already durable. Failed
            # compaction is only a storage optimization and must not retry the
            # supplier observation.
            console(LogLevel.ERROR, f"Could not compact supplier monitor observations: {exc}")
    changed_product_ids = [item.product_id for item in applied if item.commerce_changed]
    if changed_product_ids:
        try:
            request_product_delta_sync(changed_product_ids, now=current, database=database)
        except Exception as exc:
            # Supplier observations are durable and must not be retried merely
            # because the downstream eBay scheduler is temporarily unavailable.
            console(LogLevel.ERROR, f"Could not schedule eBay delta sync: {exc}")
    return {"applied": len(applied), "failed": len(rows) - len(applied), "processed": len(rows)}


def _update_tracking(conn, product_id: int, available: bool, verified_at: int) -> None:
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='trackings'").fetchone():
        return
    latest = conn.execute(
        "SELECT id, available FROM trackings WHERE productId=? ORDER BY id DESC LIMIT 1",
        (product_id,),
    ).fetchone()
    if latest is None or bool(latest[1]) != bool(available):
        conn.execute(
            "INSERT INTO trackings (productId, available, created, updated) VALUES (?, ?, ?, ?)",
            (product_id, int(available), verified_at, verified_at),
        )
    else:
        conn.execute("UPDATE trackings SET updated=? WHERE id=?", (verified_at, int(latest[0])))


def _fail_observation(conn, observation_id: int, job_id: int, now: int, message: str) -> None:
    conn.execute(
        """
        UPDATE supplierMonitorObservations
        SET applyStatus='failed', appliedAt=?, applyError=? WHERE id=?
        """,
        (now, message[:500], int(observation_id)),
    )
    conn.execute(
        """
        UPDATE supplierMonitorJobs
        SET status='failed', completedAt=?, updated=?, lastErrorCode='APPLY_FAILED',
            lastErrorMessage=? WHERE id=?
        """,
        (now, now, message[:500], int(job_id)),
    )
