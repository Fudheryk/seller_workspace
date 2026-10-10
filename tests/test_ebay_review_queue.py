import sqlite3

from projects.seller_workspace.services.ebay.review_queue import (
    ReviewFinding,
    list_review_items,
    sync_review_findings,
)


def _database(tmp_path):
    path = tmp_path / "review.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE shops (id INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO shops VALUES (1)")
    return path


def test_sync_opens_updates_and_resolves_only_its_source(tmp_path):
    database = _database(tmp_path)
    first = ReviewFinding(
        kind="missing_from_api",
        subject_id="111",
        marketplace_id="EBAY_FR",
        title="Missing API listing",
        details={"attempt": 1},
    )

    opened = sync_review_findings(1, "api_migration", [first], observed_at=100, database=database)
    assert len(opened) == 1
    assert opened[0].status == "open"
    assert opened[0].details == {"attempt": 1}

    changed = ReviewFinding(**{**first.__dict__, "title": "Still missing", "details": {"attempt": 2}})
    reopened = sync_review_findings(1, "api_migration", [changed], observed_at=200, database=database)
    assert reopened[0].review_id == opened[0].review_id
    assert reopened[0].title == "Still missing"
    assert reopened[0].details == {"attempt": 2}

    sync_review_findings(1, "api_migration", [], observed_at=300, database=database)
    open_items, open_total = list_review_items(1, database=database)
    all_items, all_total = list_review_items(1, status=None, database=database)
    assert open_items == []
    assert open_total == 0
    assert all_total == 1
    assert all_items[0].status == "resolved"
    assert all_items[0].resolved_at == 300


def test_review_sources_are_isolated(tmp_path):
    database = _database(tmp_path)
    finding = ReviewFinding("problem", "111", "Problem")
    sync_review_findings(1, "api_migration", [finding], database=database)
    sync_review_findings(1, "publication", [finding], database=database)

    sync_review_findings(1, "api_migration", [], database=database)

    opened, total = list_review_items(1, status="open", database=database)
    assert total == 1
    assert opened[0].source == "publication"


def test_review_items_can_be_filtered_by_severity(tmp_path):
    database = _database(tmp_path)
    sync_review_findings(
        1,
        "sync",
        [
            ReviewFinding("failed", "111", "Sync failed", severity="blocking"),
            ReviewFinding("margin", "222", "Low margin", severity="warning"),
        ],
        database=database,
    )

    warnings, total = list_review_items(1, severity="warning", database=database)

    assert total == 1
    assert warnings[0].subject_id == "222"
