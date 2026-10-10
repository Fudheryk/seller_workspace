import sqlite3
from pathlib import Path

from projects.seller_workspace.core.paths import DATABASE_PATH

DATABASE = str(DATABASE_PATH)
SQLITE_BUSY_TIMEOUT_MS = 30_000


def connect_database(database: str | Path = DATABASE) -> sqlite3.Connection:
    """Open an application connection that waits for short concurrent writes."""

    connection = sqlite3.connect(
        str(database),
        timeout=SQLITE_BUSY_TIMEOUT_MS / 1000,
    )
    connection.execute(f"PRAGMA busy_timeout={SQLITE_BUSY_TIMEOUT_MS}")
    return connection


def configure_database_concurrency(database: str | Path = DATABASE) -> None:
    """Allow web reads while a supplier synchronisation writes."""

    with connect_database(database) as connection:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=NORMAL")

__all__ = [
    "DATABASE",
    "SQLITE_BUSY_TIMEOUT_MS",
    "connect_database",
    "configure_database_concurrency",
    "sqlite3",
]
