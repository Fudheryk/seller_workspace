import sqlite3

from projects.seller_workspace.product.scrape_retry import (
    CAPTCHA_RETRY_DELAYS_SECONDS,
    clear_scrape_retry,
    fetch_due_scrape_retries,
    schedule_captcha_retry,
)
from projects.seller_workspace.services.ebay.sync_schema import initialize_ebay_automatic_sync_schema
from projects.seller_workspace.tests.sqlite_test_support import ensure_core_parent_tables


def database(tmp_path):
    path = tmp_path / "database.db"
    initialize_ebay_automatic_sync_schema(database=path, backup_dir=tmp_path / "backups")
    ensure_core_parent_tables(path, product_ids=(42,))
    ensure_core_parent_tables(path, product_ids=(42,))
    return path


def test_captcha_retry_sequence_is_5_10_15_30_60_minutes(tmp_path):
    path = database(tmp_path)
    now = 1000
    retry_attempt = None
    for index, delay in enumerate(CAPTCHA_RETRY_DELAYS_SECONDS):
        retry = schedule_captcha_retry(
            42, "amazon", "CAPTCHA", retry_attempt=retry_attempt, now=now, database=path
        )
        assert retry.status == "pending"
        assert retry.attempt_index == index
        assert retry.next_retry_at == now + delay
        retry_attempt = retry.attempt_index

    exhausted = schedule_captcha_retry(
        42, "amazon", "CAPTCHA", retry_attempt=retry_attempt, now=now, database=path
    )
    assert exhausted.status == "exhausted"
    assert exhausted.next_retry_at is None


def test_due_retries_can_be_cleared(tmp_path):
    path = database(tmp_path)
    schedule_captcha_retry(42, "other", "captcha", now=1000, database=path)
    assert fetch_due_scrape_retries(now=1299, database=path) == []
    assert [retry.product_id for retry in fetch_due_scrape_retries(now=1300, database=path)] == [42]

    clear_scrape_retry(42, database=path)
    assert fetch_due_scrape_retries(now=9999, database=path) == []
