import sqlite3

from projects.seller_workspace.services.ebay.shop_mode import (
    configure_shop_integration_mode,
    get_shop_integration_mode,
)


def _database(tmp_path):
    path = tmp_path / "shop-mode.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE shops (id INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO shops VALUES (1)")
    return path


def test_unconfigured_mode_is_inferred_without_persisting(tmp_path):
    database = _database(tmp_path)
    manual = get_shop_integration_mode(1, database=database)
    api = get_shop_integration_mode(1, has_oauth_connection=True, database=database)
    assert (manual.mode, manual.explicitly_configured) == ("manual_csv", False)
    assert (api.mode, api.explicitly_configured) == ("api", False)


def test_explicit_manual_mode_wins_over_existing_oauth(tmp_path):
    database = _database(tmp_path)
    configure_shop_integration_mode(1, "manual_csv", database=database)
    mode = get_shop_integration_mode(1, has_oauth_connection=True, database=database)
    assert (mode.mode, mode.explicitly_configured) == ("manual_csv", True)


def test_configure_rejects_unknown_shop_and_mode(tmp_path):
    database = _database(tmp_path)
    for shop_id, mode in ((2, "api"), (1, "unknown")):
        try:
            configure_shop_integration_mode(shop_id, mode, database=database)
        except ValueError:
            pass
        else:
            raise AssertionError("invalid shop mode configuration was accepted")
