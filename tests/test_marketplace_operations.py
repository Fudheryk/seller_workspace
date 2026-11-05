import sqlite3

import pytest

from projects.seller_workspace.services.marketplaces.audit import record_api_call
from projects.seller_workspace.services.marketplaces.operations import (
    claim_operation,
    heartbeat,
    schedule_retry,
)
from projects.seller_workspace.services.marketplaces.repository import create_operation
from projects.seller_workspace.services.marketplaces.schema import initialize_marketplace_schema


def database(path):
    with sqlite3.connect(path) as conn:
        conn.executescript(
            """
            CREATE TABLE shops (id INTEGER PRIMARY KEY);
            CREATE TABLE products (id INTEGER PRIMARY KEY);
            INSERT INTO shops VALUES (1);
            INSERT INTO products VALUES (10);
            """
        )
    initialize_marketplace_schema(path)
    return path


def test_creation_idempotency_and_recurring_operations(tmp_path):
    path = database(tmp_path / "db.sqlite3")
    first = create_operation(
        shop_id=1, product_id=10, marketplace="ONBUY", market_code="gb",
        environment="test", operation_type="create_product", lane="NEW_PRODUCT",
        idempotency_key="create:10:gb", database=path,
    )
    duplicate = create_operation(
        shop_id=1, product_id=10, marketplace="ONBUY", market_code="gb",
        environment="test", operation_type="create_product", lane="NEW_PRODUCT",
        idempotency_key="create:10:gb", database=path,
    )
    recurring_a = create_operation(
        shop_id=1, product_id=10, marketplace="ONBUY", market_code="gb",
        environment="test", operation_type="sync", lane="EXISTING_PRODUCT", database=path,
    )
    recurring_b = create_operation(
        shop_id=1, product_id=10, marketplace="ONBUY", market_code="gb",
        environment="test", operation_type="sync", lane="EXISTING_PRODUCT", database=path,
    )
    assert first == duplicate
    assert recurring_a != recurring_b


def test_claim_heartbeat_and_retry_are_lease_safe(tmp_path):
    path = database(tmp_path / "db.sqlite3")
    operation_id = create_operation(
        shop_id=1, product_id=10, marketplace="ONBUY", market_code="gb",
        environment="test", operation_type="discovery", lane="DISCOVERY", now=100,
        database=path,
    )
    claimed = claim_operation("ONBUY", "test", "worker-1", now=101, database=path)
    assert claimed.operation_id == operation_id
    assert heartbeat(claimed, now=102, database=path)
    retry_at = schedule_retry(
        claimed, error_code="HTTP_503", error_message="temporary", now=103, database=path
    )
    assert retry_at == 118
    with sqlite3.connect(path) as conn:
        row = conn.execute(
            "SELECT status, nextAttemptAt FROM marketplaceOperations WHERE id=?", (operation_id,)
        ).fetchone()
        assert row == ("retry_wait", 118)


def test_api_audit_is_allowlisted_and_secrets_are_absent(tmp_path):
    path = database(tmp_path / "db.sqlite3")
    record_api_call(
        shop_id=1,
        marketplace="ONBUY",
        market_code="gb",
        environment="test",
        operation="search",
        method="GET",
        endpoint="https://api.onbuy.com/v2/products?secret_key=private-value",
        duration_ms=12,
        skus=["SKU-1"],
        payload_summary={
            "product_count": 1,
            "secret_key": "private-value",
            "email": "person@example.test",
            "description": "massive payload",
        },
        error_message="Authorization=Bearer abc.def consumer_key=consumer-secret",
        database=path,
    )
    with sqlite3.connect(path) as conn:
        row = conn.execute(
            "SELECT endpoint, payloadSummaryJson, errorMessage FROM marketplaceApiCalls"
        ).fetchone()
    combined = " ".join(str(value) for value in row)
    assert row[0] == "/v2/products"
    assert "product_count" in row[1]
    assert "private-value" not in combined
    assert "person@example.test" not in combined
    assert "abc.def" not in combined
    assert "consumer-secret" not in combined

