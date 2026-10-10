from __future__ import annotations

import time
from pathlib import Path

from projects.seller_workspace.core.database import DATABASE, connect_database
from projects.seller_workspace.core.logging import LogLevel, console
from projects.seller_workspace.product.crawl_history import record_observations
from projects.seller_workspace.services.ebay.automatic_sync import request_product_delta_sync
from projects.seller_workspace.services.ebay.performance_collection import record_supplier_offer
from projects.seller_workspace.services.supplier_monitor.repository import initialize_schema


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
    applied: list[tuple] = []
    with connect_database(database) as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute(
            """
            SELECT observation.id, observation.jobId, observation.productId,
                   observation.provider, observation.resultState,
                   observation.price, observation.shippingPrice, observation.currency,
                   observation.quantity, observation.title, observation.observedAt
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
                (
                    int(product_id),
                    str(provider),
                    str(result_state),
                    next_price,
                    next_quantity,
                    next_title,
                    int(observed_at),
                    str(currency or ""),
                    shipping_price,
                    commerce_changed,
                )
            )

    for product_id, _provider, _state, price, _quantity, _title, observed_at, _currency, shipping, _changed in applied:
        try:
            record_supplier_offer(
                product_id,
                price=price,
                shipping=shipping,
                observed_at=observed_at,
                source="supplier_monitor",
                database=database,
            )
        except Exception as exc:
            console(
                LogLevel.ERROR,
                f"Could not record supplier offer for product {product_id}: {exc}",
            )
    if record_history:
        for product_id, provider, state, price, quantity, title, observed_at, currency, _shipping, _changed in applied:
            try:
                record_observations(
                    product_id=product_id,
                    provider=provider,
                    observations=[
                        {
                            "observed_at": observed_at,
                            "price": price,
                            "quantity": quantity,
                            "online": 1,
                            "result_code": state,
                            "title": title,
                            "availability_text": state,
                            "currency": currency,
                        }
                    ],
                    accepted_attempt=1,
                    confidence="browser_confirmed",
                    decision_reason="supplier_monitor_extension",
                )
            except Exception as exc:
                # The durable observation was already applied atomically. A
                # secondary history failure must not cause a duplicate retry.
                console(
                    LogLevel.ERROR,
                    f"Could not archive supplier monitor observation for product {product_id}: {exc}",
                )
    changed_product_ids = [row[0] for row in applied if row[-1]]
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
