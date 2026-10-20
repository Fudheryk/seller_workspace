import sqlite3

from projects.seller_workspace.services.ebay.listing_restrictions import (
    clear_restriction_by_operator,
    record_restriction_detection,
)
from projects.seller_workspace.services.ebay.listing_protection import get_listing_protection


def _database(tmp_path):
    path = tmp_path / "restrictions.db"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE shops(id INTEGER PRIMARY KEY)")
        conn.execute("INSERT INTO shops VALUES (1)")
    return path


def test_detection_is_immutable_per_episode_and_history_keeps_first_date(tmp_path):
    database = _database(tmp_path)
    assert record_restriction_detection(
        1, "123", substatus="correctable", policy_text="Safety",
        source="audit", observed_at=1792300100, database=database,
    ) is True
    assert record_restriction_detection(
        1, "123", substatus="correctable", policy_text="Safety",
        source="audit", observed_at=1792300200, database=database,
    ) is False
    assert record_restriction_detection(
        1, "123", substatus="removed", policy_text="Safety",
        source="audit", observed_at=1792300300, database=database,
    ) is True
    with sqlite3.connect(database) as conn:
        events = conn.execute(
            "SELECT COUNT(*) FROM ebayActivityEvents WHERE action='listing_policy_violation_detected'"
        ).fetchone()[0]
        first, last, count = conn.execute(
            "SELECT firstDetectedAt,lastDetectedAt,detectionCount FROM ebayListingHistory WHERE ebayId='123'"
        ).fetchone()
    assert events == 2
    assert (first, last, count) == (1792300100, 1792300300, 2)


def test_only_operator_evidence_can_clear_and_new_detection_creates_new_episode(tmp_path):
    database = _database(tmp_path)
    record_restriction_detection(
        1, "123", substatus="correctable", source="audit", observed_at=1792300100, database=database,
    )
    assert clear_restriction_by_operator(
        1, "123", operator="fred", evidence="Seller Hub confirmed restored",
        cleared_at=1792300200, database=database,
    ) is True
    assert get_listing_protection(1, "123", database=database) is None
    assert record_restriction_detection(
        1, "123", substatus="correctable", source="audit", observed_at=1792300300, database=database,
    ) is True
    with sqlite3.connect(database) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM ebayActivityEvents WHERE action='listing_policy_violation_detected'"
        ).fetchone()[0] == 2
        assert conn.execute(
            "SELECT COUNT(*) FROM ebayActivityEvents WHERE action='ebay_restriction_cleared'"
        ).fetchone()[0] == 1
