import sqlite3

import pytest

from projects.seller_workspace.services.ebay.restock_alerts import (
    RestockAlertError,
    get_listing_restock_alerts,
    set_listing_restock_alert,
)


def database(tmp_path):
    path = tmp_path / "restock.db"
    with sqlite3.connect(path) as conn:
        conn.executescript(
            """CREATE TABLE shops (id INTEGER PRIMARY KEY);
               CREATE TABLE products (id INTEGER PRIMARY KEY, quantity INTEGER);
               CREATE TABLE listings (
                   shopId INTEGER, productId INTEGER, ebayId TEXT, stockPending INTEGER DEFAULT 0
               );
               INSERT INTO shops VALUES (1);
               INSERT INTO products VALUES (10, 0), (11, 2);
               INSERT INTO listings VALUES (1, 10, 'OUT', 0), (1, 11, 'IN', 0);"""
        )
    return path


def test_restock_alert_can_only_be_enabled_for_unavailable_product(tmp_path):
    path = database(tmp_path)
    state = set_listing_restock_alert(1, "OUT", True, database=path)
    assert state == {"enabled": True, "eligible": True, "productId": 10}
    assert get_listing_restock_alerts(1, ["OUT", "IN"], database=path)["OUT"]["enabled"] is True

    with pytest.raises(RestockAlertError, match="only available"):
        set_listing_restock_alert(1, "IN", True, database=path)


def test_restock_alert_can_be_disabled_and_audits_real_changes(tmp_path):
    path = database(tmp_path)
    set_listing_restock_alert(1, "OUT", True, database=path)
    state = set_listing_restock_alert(1, "OUT", False, database=path)
    assert state["enabled"] is False
    with sqlite3.connect(path) as conn:
        actions = [row[0] for row in conn.execute("SELECT action FROM ebayActivityEvents ORDER BY id")]
    assert actions == ["restock_alert_enabled", "restock_alert_disabled"]
