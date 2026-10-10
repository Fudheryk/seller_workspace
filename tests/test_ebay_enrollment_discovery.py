import sqlite3

from projects.seller_workspace.services.ebay.accounts import (
    claim_due_shop_enrollment_discoveries,
    finish_shop_enrollment_discovery,
    get_shop_enrollment_discovery,
    initialize_ebay_account_tables,
    schedule_shop_enrollment_discovery,
)


def _database(tmp_path):
    path = tmp_path / "database.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE shops (id INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO shops VALUES (11)")
    initialize_ebay_account_tables(str(path))
    with sqlite3.connect(path) as conn:
        conn.execute(
            """INSERT INTO ebayAccounts
               (id, environment, identityHash, refreshTokenEncrypted, scopes, status)
               VALUES (1, 'production', 'identity', 'token', 'scopes', 'connected')"""
        )
        conn.execute(
            """INSERT INTO shopEbayAccounts
               (shopId, ebayAccountId, marketplaceId, siteId)
               VALUES (11, 1, 'EBAY_GB', 3)"""
        )
    return path


def test_enrollment_discovery_is_scheduled_claimed_and_persisted(tmp_path):
    path = _database(tmp_path)
    scheduled = schedule_shop_enrollment_discovery(11, now=1000, database=str(path))
    assert (scheduled.status, scheduled.next_attempt_at) == ("pending", 1000)
    assert claim_due_shop_enrollment_discoveries(now=999, database=str(path)) == []
    assert claim_due_shop_enrollment_discoveries(now=1000, database=str(path)) == [11]
    assert claim_due_shop_enrollment_discoveries(now=1000, database=str(path)) == []

    state = finish_shop_enrollment_discovery(
        11,
        success=True,
        marketplaces=[{"marketplaceId": "EBAY_GB", "ready": True}],
        listing_audit={"counts": {"known": 2}},
        now=1010,
        database=str(path),
    )
    assert state.status == "success"
    assert state.marketplaces[0]["marketplaceId"] == "EBAY_GB"
    assert state.listing_audit == {"counts": {"known": 2}}


def test_failed_enrollment_discovery_retries_after_thirty_minutes(tmp_path):
    path = _database(tmp_path)
    schedule_shop_enrollment_discovery(11, now=1000, database=str(path))
    claim_due_shop_enrollment_discoveries(now=1000, database=str(path))

    state = finish_shop_enrollment_discovery(
        11, success=False, error="network", now=1010, database=str(path)
    )

    assert state.status == "failed"
    assert state.last_error == "network"
    assert state.next_attempt_at == 1010 + 30 * 60
