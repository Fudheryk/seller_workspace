import sqlite3

import pytest

from projects.seller_workspace.services.ebay.listing.config import (
    ListingEngineConfig,
    load_listing_engine_config,
    require_listing_creation_enabled,
)
from projects.seller_workspace.services.ebay.listing.models import ListingContractError
from projects.seller_workspace.services.ebay.listing.schema import apply_listing_schema_change


def test_listing_creation_is_disabled_by_default(monkeypatch):
    monkeypatch.delenv("EBAY_LISTING_CREATION_ENABLED", raising=False)
    monkeypatch.delenv("EBAY_LISTING_LLM_MODE", raising=False)
    monkeypatch.delenv("EBAY_PENDING_OFFER_ENABLED", raising=False)
    monkeypatch.delenv("EBAY_PENDING_OFFER_ALLOW_PRODUCTION", raising=False)

    config = load_listing_engine_config()

    assert config == ListingEngineConfig(creation_enabled=False, llm_mode="mock")
    with pytest.raises(ListingContractError, match="creation is disabled"):
        require_listing_creation_enabled(config)


def test_listing_creation_requires_an_explicit_valid_switch(monkeypatch):
    monkeypatch.setenv("EBAY_LISTING_CREATION_ENABLED", "yes")
    require_listing_creation_enabled(load_listing_engine_config())

    monkeypatch.setenv("EBAY_LISTING_CREATION_ENABLED", "sometimes")
    with pytest.raises(ListingContractError, match="must be one of"):
        load_listing_engine_config()


def test_schema_change_creates_a_readable_backup_before_modifying_database(tmp_path):
    database = tmp_path / "database.db"
    backup_dir = tmp_path / "backups"
    with sqlite3.connect(database) as conn:
        conn.execute("CREATE TABLE existing (value TEXT NOT NULL)")
        conn.execute("INSERT INTO existing (value) VALUES ('before-change')")

    result = apply_listing_schema_change(
        "001-add-drafts",
        "CREATE TABLE listingDrafts (id INTEGER PRIMARY KEY);",
        database=database,
        backup_dir=backup_dir,
    )

    assert result.backup_path is not None
    assert result.backup_path.exists()
    with sqlite3.connect(result.backup_path) as backup:
        assert backup.execute("SELECT value FROM existing").fetchone() == ("before-change",)
        assert backup.execute("SELECT name FROM sqlite_master WHERE name = 'listingDrafts'").fetchone() is None
    with sqlite3.connect(database) as current:
        assert current.execute("SELECT name FROM sqlite_master WHERE name = 'listingDrafts'").fetchone() == (
            "listingDrafts",
        )


def test_schema_change_rejects_empty_sql_without_creating_a_backup(tmp_path):
    database = tmp_path / "database.db"
    database.touch()

    with pytest.raises(ListingContractError, match="must not be empty"):
        apply_listing_schema_change("empty", "", database=database, backup_dir=tmp_path / "backups")

    assert not (tmp_path / "backups").exists()
