from datetime import date, datetime
from zoneinfo import ZoneInfo

from projects.seller_workspace.services.ebay.marketplace_calendar import (
    calendar_day,
    civil_day_is_complete,
    due_traffic_day,
    easter_sunday,
    last_completed_civil_day,
    local_day_bounds,
    local_traffic_range_validated,
    national_holiday,
    traffic_date_range,
    traffic_report_is_final,
)


def test_traffic_date_range_uses_los_angeles_short_form_and_local_offsets():
    assert local_traffic_range_validated() is False
    assert traffic_date_range("EBAY_US", "2026-10-10") == "[20261010..20261010]"
    assert traffic_date_range("EBAY_FR", "2026-07-14") == (
        "[2026-07-14T00:00:00.000+02:00..2026-07-14T23:59:59.000+02:00]"
    )
    assert traffic_date_range("EBAY_FR", "2026-01-15") == (
        "[2026-01-15T00:00:00.000+01:00..2026-01-15T23:59:59.000+01:00]"
    )
    assert traffic_date_range("EBAY_DE", "2026-03-29") == (
        "[2026-03-29T00:00:00.000+01:00..2026-03-29T23:59:59.000+02:00]"
    )
    assert traffic_date_range("EBAY_FR", "2026-10-25") == (
        "[2026-10-25T00:00:00.000+02:00..2026-10-25T23:59:59.000+01:00]"
    )
    assert traffic_date_range("EBAY_GB", "2026-01-15") == (
        "[2026-01-15T00:00:00.000+00:00..2026-01-15T23:59:59.000+00:00]"
    )
    assert traffic_date_range("EBAY_GB", "2026-07-14") == (
        "[2026-07-14T00:00:00.000+01:00..2026-07-14T23:59:59.000+01:00]"
    )
    assert traffic_date_range("EBAY_FR", "2026-10-31") == (
        "[2026-10-31T00:00:00.000+01:00..2026-10-31T23:59:59.000+01:00]"
    )
    assert traffic_date_range("EBAY_FR", "2024-02-29") == (
        "[2024-02-29T00:00:00.000+01:00..2024-02-29T23:59:59.000+01:00]"
    )
    try:
        traffic_date_range("EBAY_IT", "2026-10-10")
    except ValueError as exc:
        assert "EBAY_IT" in str(exc)
    else:
        raise AssertionError("unknown marketplace must not assume a timezone")


def test_paris_morning_cron_leaves_the_american_day_open():
    moment = datetime(2026, 10, 11, 6, 20, tzinfo=ZoneInfo("Europe/Paris"))
    assert last_completed_civil_day("EBAY_FR", moment).isoformat() == "2026-10-10"
    assert last_completed_civil_day("EBAY_DE", moment).isoformat() == "2026-10-10"
    assert last_completed_civil_day("EBAY_GB", moment).isoformat() == "2026-10-10"
    assert last_completed_civil_day("EBAY_US", moment).isoformat() == "2026-10-09"
    assert civil_day_is_complete("EBAY_US", date(2026, 10, 10), moment) is False
    assert civil_day_is_complete("EBAY_FR", date(2026, 10, 10), moment) is True


def test_due_day_keeps_the_finished_american_day_when_utc_yesterday_is_still_open():
    paris_morning = datetime(2026, 10, 11, 6, 20, tzinfo=ZoneInfo("Europe/Paris"))
    assert due_traffic_day("EBAY_US", paris_morning).isoformat() == "2026-10-09"
    assert due_traffic_day("EBAY_FR", paris_morning).isoformat() == "2026-10-09"
    next_morning = datetime(2026, 10, 12, 6, 20, tzinfo=ZoneInfo("Europe/Paris"))
    assert due_traffic_day("EBAY_US", next_morning).isoformat() == "2026-10-09"
    assert due_traffic_day("EBAY_US", next_morning, {"2026-10-09"}).isoformat() == "2026-10-10"
    assert due_traffic_day("EBAY_FR", next_morning, {"2026-10-09", "2026-10-10"}).isoformat() == "2026-10-11"
    assert due_traffic_day("EBAY_US", next_morning, {"2026-10-09", "2026-10-10"}) is None
    assert due_traffic_day("EBAY_US", paris_morning, {"2026-10-09"}) is None


def test_echoed_end_date_without_a_later_update_is_not_consolidated():
    echoed = {
        "endDate": "2026-10-09T21:59:59.000Z",
        "lastUpdatedDate": "2026-10-09T18:00:00.000Z",
    }
    assert traffic_report_is_final(echoed, "EBAY_DE", "2026-10-09") is False


def test_daylight_saving_keeps_the_transition_day_open_until_the_next_midnight():
    europe_spring = datetime(2026, 3, 29, 6, 20, tzinfo=ZoneInfo("Europe/Paris"))
    assert last_completed_civil_day("EBAY_FR", europe_spring).isoformat() == "2026-03-28"
    europe_after = datetime(2026, 3, 30, 6, 20, tzinfo=ZoneInfo("Europe/Paris"))
    assert last_completed_civil_day("EBAY_DE", europe_after).isoformat() == "2026-03-29"
    us_spring = datetime(2026, 3, 9, 6, 20, tzinfo=ZoneInfo("Europe/Paris"))
    assert last_completed_civil_day("EBAY_US", us_spring).isoformat() == "2026-03-07"
    assert civil_day_is_complete("EBAY_US", date(2026, 3, 8), us_spring) is False
    us_fall = datetime(2026, 11, 2, 6, 20, tzinfo=ZoneInfo("Europe/Paris"))
    assert last_completed_civil_day("EBAY_US", us_fall).isoformat() == "2026-10-31"
    assert civil_day_is_complete("EBAY_US", date(2026, 11, 1), us_fall) is False
    europe_fall = datetime(2026, 10, 26, 6, 20, tzinfo=ZoneInfo("Europe/Berlin"))
    assert last_completed_civil_day("EBAY_DE", europe_fall).isoformat() == "2026-10-25"


def test_open_report_is_not_a_closed_local_day():
    payload = {
        "endDate": "2026-10-10T12:00:00.000Z",
        "lastUpdatedDate": "2026-10-10T12:00:00.000Z",
    }
    assert traffic_report_is_final(payload, "EBAY_FR", "2026-10-10") is False
    closed = {
        "endDate": "2026-10-10T21:59:59.000Z",
        "lastUpdatedDate": "2026-10-10T22:00:00.000Z",
    }
    assert traffic_report_is_final(closed, "EBAY_FR", "2026-10-10") is True


def test_easter_and_weekday_letters():
    assert easter_sunday(2026) == date(2026, 4, 5)
    assert calendar_day("2026-10-01", "EBAY_GB") == {
        "label": "J",
        "weekend": False,
        "holiday": "",
    }
    assert calendar_day("2026-10-03", "EBAY_GB")["label"] == "S"
    assert calendar_day("2026-10-03", "EBAY_GB")["weekend"] is True
    assert calendar_day("2024-02-29", "EBAY_FR")["label"] == "J"


def test_national_holidays_follow_each_marketplace():
    assert national_holiday(date(2026, 5, 1), "EBAY_FR") == "Fête du Travail"
    assert national_holiday(date(2026, 4, 6), "EBAY_FR") == "Lundi de Pâques"
    assert national_holiday(date(2026, 5, 14), "EBAY_FR") == "Ascension"
    assert national_holiday(date(2026, 10, 3), "EBAY_DE") == "Tag der Deutschen Einheit"
    assert national_holiday(date(2026, 4, 3), "EBAY_DE") == "Karfreitag"
    assert national_holiday(date(2026, 5, 4), "EBAY_GB") == "Early May bank holiday"
    assert national_holiday(date(2026, 5, 25), "EBAY_GB") == "Spring bank holiday"
    assert national_holiday(date(2026, 8, 31), "EBAY_GB") == "Summer bank holiday"
    assert national_holiday(date(2026, 12, 25), "EBAY_GB") == "Christmas Day"
    assert national_holiday(date(2026, 12, 28), "EBAY_GB") == "Boxing Day"
    assert national_holiday(date(2026, 12, 26), "EBAY_GB") == ""
    assert national_holiday(date(2026, 11, 26), "EBAY_US") == "Thanksgiving Day"
    assert national_holiday(date(2026, 7, 3), "EBAY_US") == "Independence Day"
    assert national_holiday(date(2026, 7, 4), "EBAY_US") == ""
    assert national_holiday(date(2021, 12, 31), "EBAY_US") == "New Year's Day"
    assert national_holiday(date(2026, 5, 1), "EBAY_IT") == ""
    marked = calendar_day("2026-10-03", "EBAY_DE")
    assert marked["weekend"] is True
    assert marked["holiday"] == "Tag der Deutschen Einheit"


def _hours(start, end):
    return (end.timestamp() - start.timestamp()) / 3600


def test_local_day_bounds_follow_daylight_saving_and_month_edges():
    assert _hours(*local_day_bounds(date(2026, 3, 29), "Europe/Paris")) == 23
    assert _hours(*local_day_bounds(date(2026, 10, 25), "Europe/Berlin")) == 25
    assert _hours(*local_day_bounds(date(2026, 3, 29), "Europe/London")) == 23
    assert _hours(*local_day_bounds(date(2026, 3, 8), "America/Los_Angeles")) == 23
    assert _hours(*local_day_bounds(date(2026, 11, 1), "America/Los_Angeles")) == 25
    leap_start, leap_end = local_day_bounds(date(2024, 2, 29), "Europe/Paris")
    assert leap_end.date().isoformat() == "2024-03-01"
    assert _hours(leap_start, leap_end) == 24
    month_start, month_end = local_day_bounds(date(2026, 10, 31), "Europe/Paris")
    assert month_start.isoformat().startswith("2026-10-31T00:00:00")
    assert month_end.isoformat().startswith("2026-11-01T00:00:00")


def test_daily_authorization_includes_uk_and_backfill_stays_closed():
    from projects.seller_workspace.services.ebay.marketplace_calendar import (
        due_daily_traffic_day,
        pilot_can_become_validated,
        traffic_backfill_authorized,
        traffic_daily_authorized,
    )

    assert local_traffic_range_validated() is False
    assert local_traffic_range_validated("EBAY_FR") is True
    assert traffic_daily_authorized("EBAY_FR") is True
    assert traffic_daily_authorized("EBAY_DE") is True
    assert traffic_daily_authorized("EBAY_GB") is True
    assert traffic_daily_authorized("EBAY_US") is False
    assert traffic_backfill_authorized("EBAY_FR") is False
    assert traffic_backfill_authorized("EBAY_DE") is False
    paris = ZoneInfo("Europe/Paris")
    summer = datetime(2027, 7, 15, 6, 20, tzinfo=paris)
    winter = datetime(2027, 1, 16, 6, 20, tzinfo=paris)
    change = datetime(2026, 10, 26, 6, 20, tzinfo=paris)
    assert due_daily_traffic_day("EBAY_FR", summer) == date(2027, 7, 14)
    assert due_daily_traffic_day("EBAY_FR", winter) == date(2027, 1, 15)
    assert due_daily_traffic_day("EBAY_FR", change) == date(2026, 10, 25)
    assert "+02:00" in traffic_date_range("EBAY_FR", "2027-07-14")
    assert "+01:00" in traffic_date_range("EBAY_FR", "2027-01-15")
    changed = traffic_date_range("EBAY_FR", "2026-10-25")
    assert "+02:00" in changed and "+01:00" in changed
    morning = datetime(2026, 10, 11, 6, 20, tzinfo=paris)
    assert due_daily_traffic_day("EBAY_DE", morning) == date(2026, 10, 10)
    assert due_daily_traffic_day("EBAY_GB", morning) == date(2026, 10, 10)
    assert due_daily_traffic_day("EBAY_US", morning) is None
    assert due_daily_traffic_day("EBAY_FR", morning, {"2026-10-10"}) is None
    assert due_daily_traffic_day("EBAY_FR", morning) == date(2026, 10, 10)
    final = {
        "endDate": "2026-10-10T21:59:59.000Z",
        "lastUpdatedDate": "2026-10-10T22:00:00.000Z",
    }
    assert pilot_can_become_validated("EBAY_FR", "2026-10-10", final) is True
    assert pilot_can_become_validated("EBAY_DE", "2026-10-10", final) is True
    assert pilot_can_become_validated("EBAY_FR", "2026-10-10", {"endDate": final["endDate"], "lastUpdatedDate": "2026-10-10T21:00:00.000Z"}) is False
