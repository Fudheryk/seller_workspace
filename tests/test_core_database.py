import sqlite3

import pytest

from projects.seller_workspace.core.database import (
    SQLITE_BUSY_TIMEOUT_MS,
    connect_database,
)


def test_connect_database_enables_integrity_and_busy_timeout(tmp_path):
    database = tmp_path / "database.db"

    conn = connect_database(database)
    try:
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == SQLITE_BUSY_TIMEOUT_MS
    finally:
        conn.close()


def test_context_managed_database_connection_is_closed(tmp_path):
    database = tmp_path / "database.db"

    with connect_database(database) as conn:
        conn.execute("CREATE TABLE example(id INTEGER PRIMARY KEY)")

    with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
        conn.execute("SELECT 1")


def test_context_managed_database_connection_rolls_back_then_closes(tmp_path):
    database = tmp_path / "database.db"
    with connect_database(database) as setup:
        setup.execute("CREATE TABLE example(id INTEGER PRIMARY KEY)")

    with pytest.raises(RuntimeError, match="rollback"):
        with connect_database(database) as conn:
            conn.execute("INSERT INTO example(id) VALUES (1)")
            raise RuntimeError("rollback")

    with connect_database(database) as verification:
        assert verification.execute("SELECT COUNT(*) FROM example").fetchone()[0] == 0
    with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
        conn.execute("SELECT 1")
