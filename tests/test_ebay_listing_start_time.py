from projects.seller_workspace.services.ebay.listing_start_time import (
    paris_civil_day,
    remember_ebay_listing_start,
)


def test_paris_civil_day_crosses_midnight():
    assert paris_civil_day("2026-08-30T04:04:38.000Z") == "2026-08-30"
    assert paris_civil_day("2024-09-12T22:24:34.000Z") == "2024-09-13"


def test_confirmed_ebay_start_is_not_replaced(tmp_path):
    database = tmp_path / "start.db"
    assert remember_ebay_listing_start(
        1, "398339211249", "2026-08-30T04:04:38.000Z",
        source_api="trading", source_field="Item.ListingDetails.StartTime",
        marketplace_id="EBAY_FR", listing_status="Completed", site="France",
        database=database, retrieved_at=10,
    ) == "stored"
    assert remember_ebay_listing_start(
        1, "398339211249", "2026-09-01T00:00:00.000Z",
        source_api="trading", source_field="Item.ListingDetails.StartTime",
        database=database, retrieved_at=20,
    ) == "conflict"
    import sqlite3
    row = sqlite3.connect(database).execute(
        "SELECT startTime, civilDay, error FROM ebayListingStartTimes"
    ).fetchone()
    assert row[0] == "2026-08-30T04:04:38.000Z"
    assert row[1] == "2026-08-30"
    assert "2026-09-01" in row[2]
    assert remember_ebay_listing_start(
        1, "398339211249", "",
        source_api="local", source_field="listings.created",
        error="local clock", database=database, retrieved_at=30,
    ) == "kept"
    kept = sqlite3.connect(database).execute(
        "SELECT startTime, civilDay FROM ebayListingStartTimes"
    ).fetchone()
    assert kept == ("2026-08-30T04:04:38.000Z", "2026-08-30")
