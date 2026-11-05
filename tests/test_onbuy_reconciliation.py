import sqlite3

from projects.seller_workspace.services.marketplaces.operations import claim_operation
from projects.seller_workspace.services.marketplaces.repository import create_operation
from projects.seller_workspace.services.onbuy.reconciliation import (
    reconcile_queue_payload,
    register_remote_queue,
)
from projects.seller_workspace.services.onbuy.schema import initialize_onbuy_schema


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
    initialize_onbuy_schema(path)
    return path


def waiting_operation(path, queue_id="Q-1"):
    operation_id = create_operation(
        shop_id=1, product_id=10, marketplace="ONBUY", market_code="gb",
        environment="test", operation_type="create_product", lane="NEW_PRODUCT",
        idempotency_key="create:10:gb", now=100, database=path,
    )
    claim_operation("ONBUY", "test", "worker", now=101, database=path)
    register_remote_queue(
        operation_id, queue_id, shop_id=1, environment="test", now=102, database=path
    )
    return operation_id


def test_queue_reconciliation_persists_success(tmp_path):
    path = database(tmp_path / "db.sqlite3")
    operation_id = waiting_operation(path)
    result = reconcile_queue_payload(
        {"results": [{"queue_id": "Q-1", "status": "success", "results": [{"opc": "P1"}]}]},
        now=103,
        database=path,
    )
    assert result["succeeded"] == 1
    with sqlite3.connect(path) as conn:
        assert conn.execute(
            "SELECT status FROM marketplaceOperations WHERE id=?", (operation_id,)
        ).fetchone()[0] == "succeeded"


def test_partial_and_unknown_queue_results_never_become_success(tmp_path):
    path = database(tmp_path / "db.sqlite3")
    operation_id = waiting_operation(path)
    result = reconcile_queue_payload(
        {"results": [{"queue_id": "Q-1", "status": "success", "errors": [{"code": "BAD"}]}]},
        now=103,
        database=path,
    )
    assert result["partial"] == 1
    with sqlite3.connect(path) as conn:
        assert conn.execute(
            "SELECT status, lastErrorCode FROM marketplaceOperations WHERE id=?", (operation_id,)
        ).fetchone() == ("needs_review", "PARTIAL_SUCCESS")
