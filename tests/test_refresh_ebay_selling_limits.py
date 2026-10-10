import sqlite3

from projects.seller_workspace.scripts.maintenance import refresh_ebay_selling_limits as command


def test_active_api_shop_ids_only_returns_connected_authorized_api_shops(tmp_path):
    database = tmp_path / "limits.db"
    with sqlite3.connect(database) as conn:
        conn.executescript(
            """
            CREATE TABLE ebayAccounts (id INTEGER PRIMARY KEY, status TEXT);
            CREATE TABLE shopEbayAccounts (
                shopId INTEGER, ebayAccountId INTEGER, enabled INTEGER, updateMode TEXT
            );
            CREATE TABLE features (id INTEGER PRIMARY KEY, functionName TEXT);
            CREATE TABLE shopFeatures (shopId INTEGER, featureId INTEGER, start INTEGER, end INTEGER);
            INSERT INTO features VALUES (1, 'access');
            INSERT INTO ebayAccounts VALUES (10, 'connected'), (11, 'disconnected');
            INSERT INTO shopEbayAccounts VALUES
                (1, 10, 1, 'api'), (2, 10, 1, 'manual'), (3, 11, 1, 'api');
            INSERT INTO shopFeatures VALUES
                (1, 1, 1, 9999999999), (2, 1, 1, 9999999999), (3, 1, 1, 9999999999);
            """
        )

    assert command.active_api_shop_ids(database=database, now=100) == [1]


def test_command_force_refreshes_each_active_shop(monkeypatch):
    monkeypatch.setattr(command, "active_api_shop_ids", lambda: [1, 11])
    calls = []

    def refresh(shop_id, *, force):
        calls.append((shop_id, force))
        return {
            "currency": "GBP",
            "ebayLimit": {"lastError": None},
            "usage": {
                "lastError": None,
                "amountUsed": "12.34",
                "quantityRemaining": 99,
            },
        }

    monkeypatch.setattr(command, "refresh_ebay_selling_limit", refresh)
    assert command.main() == 0
    assert calls == [(1, True), (11, True)]
