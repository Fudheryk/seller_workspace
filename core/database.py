import sqlite3
from pathlib import Path

from projects.seller_workspace.core.paths import DATABASE_PATH

DATABASE = str(DATABASE_PATH)
SQLITE_BUSY_TIMEOUT_MS = 30_000


class _ClosingConnection(sqlite3.Connection):
    """Close connections used as context managers after commit or rollback.

    ``sqlite3.Connection.__exit__`` only ends the transaction; it does not
    close the underlying file descriptors.  Most application call sites use
    ``with connect_database(...)`` and expect resource ownership to end with
    that block, so make that contract explicit while preserving direct
    connection use for legacy callers that close manually.
    """

    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


def connect_database(database: str | Path = DATABASE) -> sqlite3.Connection:
    """Open an application connection with integrity and concurrency settings."""

    connection = sqlite3.connect(
        str(database),
        timeout=SQLITE_BUSY_TIMEOUT_MS / 1000,
        factory=_ClosingConnection,
    )
    connection.execute("PRAGMA foreign_keys = ON")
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
