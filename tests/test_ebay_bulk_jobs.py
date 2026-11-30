import sqlite3

import pytest

from projects.seller_workspace.services.ebay.listing.bulk_error_policy import (
    ErrorAction,
    ErrorDecision,
    ErrorScope,
    classify_bulk_error,
)
from projects.seller_workspace.services.ebay.listing.bulk_jobs import (
    append_bulk_job_items,
    claim_bulk_item,
    complete_bulk_item,
    create_bulk_job,
    fail_bulk_item,
    get_bulk_job,
    heartbeat_bulk_item,
    list_bulk_job_events,
    record_bulk_item_event,
    retry_bulk_item,
    retry_failed_items,
)


def test_title_campaign_has_no_batch_cap_and_can_be_refilled(tmp_path):
    database = tmp_path / "bulk.db"
    items = [{"ebayId": str(number)} for number in range(75)]
    job = create_bulk_job(
        1,
        "regenerate",
        items,
        campaign_type="title_powerup",
        campaign_started_at=100,
        campaign_criteria={"continuousRescan": True},
        initial_succeeded_keys={"0", "1"},
        now=100,
        database=database,
    )

    assert job["totalCount"] == 75
    assert job["succeededCount"] == 2
    assert job["remainingCount"] == 73
    first = claim_bulk_item(job["id"], "browser-a", now=101, database=database)
    second = claim_bulk_item(job["id"], "browser-b", now=101, database=database)
    assert first.item_key == "2"
    assert second.item_key == "3"
    assert first.id != second.id

    with sqlite3.connect(database) as conn:
        conn.execute(
            """
            UPDATE ebayBulkJobItems
            SET status='succeeded', stage='completed', leaseOwner=NULL,
                leaseExpiresAt=NULL, completedAt=102, updated=102
            WHERE jobId=?
            """,
            (job["id"],),
        )
        conn.execute(
            """
            UPDATE ebayBulkJobs
            SET status='completed', succeededCount=75, completedAt=102, updated=102
            WHERE id=?
            """,
            (job["id"],),
        )

    inserted = append_bulk_job_items(
        job["id"],
        [{"ebayId": "74"}, {"ebayId": "75"}],
        now=103,
        database=database,
    )
    refilled = get_bulk_job(job["id"], include_items=False, database=database)

    assert inserted == 1
    assert refilled["status"] == "queued"
    assert refilled["totalCount"] == 76
    assert refilled["remainingCount"] == 1
    assert "items" not in refilled


def test_title_campaign_completion_records_optimized_listing(tmp_path):
    database = tmp_path / "bulk.db"
    job = create_bulk_job(
        1,
        "regenerate",
        [{"ebayId": "123"}],
        campaign_type="title_powerup",
        database=database,
    )
    item = claim_bulk_item(job["id"], "browser-a", database=database)
    complete_bulk_item(item.id, "browser-a", item.correlation_id, database=database)

    with sqlite3.connect(database) as conn:
        optimized = conn.execute(
            "SELECT shopId, ebayId, source FROM ebayListingTitleOptimizations"
        ).fetchone()
    assert optimized == (1, "123", "bulk_title_powerup")


def test_item_failure_does_not_stop_next_item(tmp_path):
    database = tmp_path / "bulk.db"
    job = create_bulk_job(1, "regenerate", [{"ebayId": "1"}, {"ebayId": "2"}], now=100, database=database)
    first = claim_bulk_item(job["id"], "browser-a", now=101, database=database)
    result = fail_bulk_item(
        first.id, "browser-a", first.correlation_id,
        ErrorDecision("bad_product", ErrorScope.ITEM, ErrorAction.FAIL),
        message="bad source", stage="capture", now=102, database=database,
    )
    assert result["status"] == "queued"
    second = claim_bulk_item(job["id"], "browser-a", now=103, database=database)
    assert second.item_key == "2"
    complete_bulk_item(second.id, "browser-a", second.correlation_id, now=104, database=database)
    final = get_bulk_job(job["id"], database=database)
    assert final["status"] == "completed_with_errors"
    assert (final["succeededCount"], final["failedCount"]) == (1, 1)
    assert final["kpiStatus"] == "alert"


def test_retry_is_bounded_and_due_time_is_respected(tmp_path):
    database = tmp_path / "bulk.db"
    job = create_bulk_job(1, "create", [{"url": "https://amazon.test/1"}], now=100, database=database)
    decision = classify_bulk_error(message="Amazon CAPTCHA page")
    first = claim_bulk_item(job["id"], "worker", now=100, database=database)
    failed = fail_bulk_item(first.id, "worker", first.correlation_id, decision,
                            message="CAPTCHA", stage="capture", now=101, database=database)
    assert failed["itemDisposition"] == "retry_wait"
    assert failed["nextAttemptAt"] == 401
    assert claim_bulk_item(job["id"], "worker", now=400, database=database) is None
    assert claim_bulk_item(job["id"], "worker", now=401, database=database).attempt_count == 2


def test_expired_lease_is_recovered_and_old_worker_cannot_complete(tmp_path):
    database = tmp_path / "bulk.db"
    job = create_bulk_job(1, "regenerate", [{"ebayId": "99"}], now=100, database=database)
    old = claim_bulk_item(job["id"], "worker-a", lease_seconds=30, now=100, database=database)
    assert heartbeat_bulk_item(old.id, "worker-a", old.correlation_id, now=110, lease_seconds=30, database=database)
    assert claim_bulk_item(job["id"], "worker-b", now=139, database=database) is None
    new = claim_bulk_item(job["id"], "worker-b", now=140, database=database)
    assert new.correlation_id != old.correlation_id
    with pytest.raises(PermissionError):
        complete_bulk_item(old.id, "worker-a", old.correlation_id, now=141, database=database)


def test_global_failure_blocks_queue(tmp_path):
    database = tmp_path / "bulk.db"
    job = create_bulk_job(1, "create", [{"url": "https://amazon.test/1"}, {"url": "https://amazon.test/2"}], now=1, database=database)
    item = claim_bulk_item(job["id"], "worker", now=2, database=database)
    result = fail_bulk_item(item.id, "worker", item.correlation_id,
                            classify_bulk_error(code="oauth_refresh_failed"),
                            message="token revoked", stage="publish", now=3, database=database)
    assert result["status"] == "blocked"
    assert claim_bulk_item(job["id"], "worker", now=4, database=database) is None


def test_chatgpt_login_failure_is_worker_local_and_does_not_block_other_workers(tmp_path):
    database = tmp_path / "bulk.db"
    job = create_bulk_job(
        1,
        "regenerate",
        [{"ebayId": "1"}, {"ebayId": "2"}],
        now=1,
        database=database,
    )
    item = claim_bulk_item(job["id"], "logged-out-browser", now=2, database=database)
    result = fail_bulk_item(
        item.id,
        "logged-out-browser",
        item.correlation_id,
        classify_bulk_error(code="needs_login"),
        message="Connexion ChatGPT requise.",
        stage="chatgpt",
        now=3,
        database=database,
    )

    assert result["status"] == "queued"
    assert result["itemDisposition"] == "retry_wait"
    assert claim_bulk_item(job["id"], "connected-browser", now=4, database=database).item_key == "2"


def test_failed_items_can_be_requeued_without_duplication(tmp_path):
    database = tmp_path / "bulk.db"
    job = create_bulk_job(1, "regenerate", [{"itemKey": "same", "ebayId": "1"}, {"itemKey": "same", "ebayId": "1"}], now=1, database=database)
    assert job["totalCount"] == 1
    item = claim_bulk_item(job["id"], "worker", now=2, database=database)
    fail_bulk_item(item.id, "worker", item.correlation_id,
                   ErrorDecision("bad", ErrorScope.ITEM, ErrorAction.FAIL),
                   message="bad", stage="capture", now=3, database=database)
    retried = retry_failed_items(job["id"], now=4, database=database)
    assert retried["status"] == "queued"
    assert claim_bulk_item(job["id"], "worker", now=4, database=database).attempt_count == 2


def test_one_failed_item_can_be_requeued_without_replaying_other_failures(tmp_path):
    database = tmp_path / "bulk.db"
    job = create_bulk_job(
        1,
        "regenerate",
        [{"ebayId": "1"}, {"ebayId": "2"}],
        now=1,
        database=database,
    )
    first = claim_bulk_item(job["id"], "worker", now=2, database=database)
    fail_bulk_item(
        first.id,
        "worker",
        first.correlation_id,
        ErrorDecision("bad", ErrorScope.ITEM, ErrorAction.FAIL),
        message="first failed",
        stage="chatgpt",
        now=3,
        database=database,
    )
    second = claim_bulk_item(job["id"], "worker", now=4, database=database)
    fail_bulk_item(
        second.id,
        "worker",
        second.correlation_id,
        ErrorDecision("bad", ErrorScope.ITEM, ErrorAction.FAIL),
        message="second failed",
        stage="chatgpt",
        now=5,
        database=database,
    )

    retried = retry_bulk_item(second.id, now=6, database=database)

    assert retried["status"] == "queued"
    assert retried["failedCount"] == 1
    claimed = claim_bulk_item(job["id"], "worker", now=6, database=database)
    assert claimed.id == second.id
    assert claimed.attempt_count == 2
    assert any(
        event["eventType"] == "item_requeued" and event["itemId"] == second.id
        for event in list_bulk_job_events(job["id"], database=database)
    )


def test_events_do_not_store_payload(tmp_path):
    database = tmp_path / "bulk.db"
    job = create_bulk_job(1, "create", [{"url": "https://supplier.test/secret"}], now=1, database=database)
    item = claim_bulk_item(job["id"], "worker", now=2, database=database)
    complete_bulk_item(item.id, "worker", item.correlation_id, duration_ms=42, now=3, database=database)
    with sqlite3.connect(database) as conn:
        events = conn.execute("SELECT correlationId, eventType, durationMs, message FROM ebayBulkJobEvents ORDER BY id").fetchall()
    assert events[-1][0] == item.correlation_id
    assert events[-1][1:3] == ("item_succeeded", 42)
    assert all("supplier.test" not in str(row) for row in events)


def test_client_request_key_makes_job_creation_idempotent(tmp_path):
    database = tmp_path / "bulk.db"
    first = create_bulk_job(
        1, "create", [{"url": "https://supplier.test/1"}],
        request_key="browser-request-1", database=database,
    )
    second = create_bulk_job(
        1, "create", [{"url": "https://supplier.test/1"}],
        request_key="browser-request-1", database=database,
    )
    assert second["id"] == first["id"]
    with sqlite3.connect(database) as conn:
        assert conn.execute("SELECT COUNT(*) FROM ebayBulkJobs").fetchone()[0] == 1


def test_workers_join_one_active_regeneration_queue_and_claim_distinct_items(tmp_path):
    database = tmp_path / "bulk.db"
    first = create_bulk_job(
        1,
        "regenerate",
        [{"ebayId": "1"}, {"ebayId": "2"}],
        request_key="browser-a",
        join_active=True,
        now=100,
        database=database,
    )
    joined = create_bulk_job(
        1,
        "regenerate",
        [{"ebayId": "3"}],
        request_key="browser-b",
        join_active=True,
        now=101,
        database=database,
    )

    assert joined["id"] == first["id"]
    assert joined["joinedExisting"] is True
    assert [item["itemKey"] for item in joined["items"]] == ["1", "2"]
    worker_a = claim_bulk_item(first["id"], "browser-a", now=102, database=database)
    worker_b = claim_bulk_item(first["id"], "browser-b", now=102, database=database)
    assert worker_a.item_key == "1"
    assert worker_b.item_key == "2"
    assert worker_a.id != worker_b.id


def test_shared_queue_is_isolated_by_shop_and_kind(tmp_path):
    database = tmp_path / "bulk.db"
    regeneration = create_bulk_job(
        1, "regenerate", [{"ebayId": "1"}], join_active=True, database=database,
    )
    capture = create_bulk_job(
        1, "create", [{"url": "https://supplier.test/1"}], join_active=True, database=database,
    )
    other_shop = create_bulk_job(
        2, "regenerate", [{"ebayId": "2"}], join_active=True, database=database,
    )

    assert len({regeneration["id"], capture["id"], other_shop["id"]}) == 3


def test_intermediate_capture_events_keep_attempt_order_and_correlation(tmp_path):
    database = tmp_path / "bulk.db"
    job = create_bulk_job(1, "regenerate", [{"ebayId": "123"}], now=100, database=database)
    item = claim_bulk_item(job["id"], "browser-a", now=101, database=database)

    record_bulk_item_event(
        item.id, "browser-a", item.correlation_id, "capture_attempt_started",
        stage="page_open", message="attempt=1/4", now=102, database=database,
    )
    record_bulk_item_event(
        item.id, "browser-a", item.correlation_id, "capture_attempt_failed",
        stage="dom_capture", message="attempt=1/4; error=missing image", duration_ms=250,
        now=103, database=database,
    )

    events = list_bulk_job_events(job["id"], database=database)
    attempts = [event for event in events if event["eventType"].startswith("capture_attempt")]
    assert [event["eventType"] for event in attempts] == [
        "capture_attempt_started", "capture_attempt_failed",
    ]
    assert all(event["correlationId"] == item.correlation_id for event in attempts)
    assert attempts[-1]["durationMs"] == 250


def test_supplier_redirect_requires_operator_confirmation_without_retry():
    decision = classify_bulk_error(code="source_redirect_requires_confirmation")

    assert decision.scope is ErrorScope.ITEM
    assert decision.action is ErrorAction.NEEDS_ACTION
    assert decision.delay_for_attempt(1) is None


@pytest.mark.parametrize(
    ("code", "message"),
    [
        ("supplier_product_readd_confirmation_required", "explicit confirmation is required"),
        (None, "supplier product was previously removed; explicit confirmation is required"),
    ],
)
def test_previous_supplier_removal_requires_action_without_retry(code, message):
    decision = classify_bulk_error(code=code, message=message)

    assert decision.code == "supplier_product_readd_confirmation_required"
    assert decision.scope is ErrorScope.ITEM
    assert decision.action is ErrorAction.NEEDS_ACTION
    assert decision.delay_for_attempt(1) is None


def test_ebay_availability_25604_is_retried_as_a_transient_item_error():
    decision = classify_bulk_error(
        message="eBay Inventory PUT failed with HTTP 400: 25604: Availability not found"
    )

    assert decision.code == "ebay_temporary_failure"
    assert decision.scope is ErrorScope.ITEM
    assert decision.action is ErrorAction.RETRY
    assert decision.retry_delays_seconds == (30, 120, 600)


def test_exhausted_llm_retries_require_action_without_blocking_the_job():
    decision = classify_bulk_error(code="prompt_retry_exhausted")

    assert decision.code == "llm_retries_exhausted"
    assert decision.scope is ErrorScope.ITEM
    assert decision.action is ErrorAction.NEEDS_ACTION
    assert decision.retry_delays_seconds == ()
