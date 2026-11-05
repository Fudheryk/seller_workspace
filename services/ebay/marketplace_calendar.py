"""Marketplace civil calendar for performance days.

The weekday and the national holiday follow the calendar date already stored.
They do not move a UTC instant into another zone and they do not change the
period requested from eBay.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

MARKETPLACE_TIME_ZONES = {
    "EBAY_FR": "Europe/Paris",
    "EBAY_DE": "Europe/Berlin",
    "EBAY_GB": "Europe/London",
    "EBAY_US": "America/Los_Angeles",
}
WEEKDAY_LABELS = ("L", "M", "Me", "J", "V", "S", "D")
# Short YYYYMMDD ranges are America/Los_Angeles in the eBay traffic report.
# A global true would open every marketplace, so this flag stays false.
# Daily and backfill authorizations are separate and named by marketplace.
LOCAL_TRAFFIC_RANGE_VALIDATED = False
TRAFFIC_DAILY_AUTHORIZED = frozenset({"EBAY_FR", "EBAY_DE", "EBAY_GB"})
TRAFFIC_BACKFILL_AUTHORIZED = frozenset()
# The 29 historical retries stop on 2026-10-08. Daily continuity starts the
# next civil day. Only an authorized marketplace may collect it.
DAILY_CONTINUITY_START = date(2026, 10, 9)


def marketplace_time_zone(marketplace_id: str) -> str | None:
    return MARKETPLACE_TIME_ZONES.get(str(marketplace_id or "").strip())


def local_traffic_range_validated(marketplace_id: str = "") -> bool:
    """Return whether one marketplace may use its confirmed local range.

    No marketplace argument stays false. One authorized marketplace does not
    authorize the others, and it does not authorize historical backfill.
    """

    if not str(marketplace_id or "").strip():
        return False
    return traffic_daily_authorized(marketplace_id)


def traffic_daily_authorized(marketplace_id: str) -> bool:
    return str(marketplace_id or "").strip() in TRAFFIC_DAILY_AUTHORIZED


def traffic_backfill_authorized(marketplace_id: str) -> bool:
    return str(marketplace_id or "").strip() in TRAFFIC_BACKFILL_AUTHORIZED


def due_daily_traffic_day(
    marketplace_id: str,
    now: datetime,
    collected_days: set[str] | frozenset[str] | None = None,
) -> date | None:
    """Return only the latest finished civil day, and only when daily is authorized.

    Older missing days stay on the backfill path. A day already stored as a
    pilot or a validated reading is not due again.
    """

    if not traffic_daily_authorized(marketplace_id):
        return None
    last = last_completed_civil_day(marketplace_id, now)
    if last < DAILY_CONTINUITY_START:
        return None
    if last.isoformat() in (collected_days or set()):
        return None
    return last


def pilot_can_become_validated(marketplace_id: str, day: str, payload: dict) -> bool:
    """A controlled pilot becomes the validated daily reading without a new call.

    Daily authorization and a stored final report are both required. The
    decision does not rewrite metric rows, does not authorize backfill, and
    does not extend to another marketplace.
    """

    if not traffic_daily_authorized(marketplace_id):
        return False
    return traffic_report_is_final(payload, marketplace_id, day)


def _offset_text(moment: datetime) -> str:
    raw = moment.strftime("%z")
    return f"{raw[:3]}:{raw[3:]}"


def traffic_date_range(marketplace_id: str, day: str) -> str:
    """Build the eBay ``date_range`` value for one marketplace civil day.

    America/Los_Angeles keeps the documented short form. Every other known
    marketplace uses ISO 8601 with the offset of that local day. eBay drops
    the clock and stores 00:00:00.000 through 23:59:59.000 in the response,
    so a 23-hour or 25-hour day is expressed by the two offsets, not by a
    custom duration.
    """

    zone_name = marketplace_time_zone(marketplace_id)
    if zone_name is None:
        raise ValueError(f"no traffic timezone for {marketplace_id}")
    current = date.fromisoformat(day)
    if zone_name == "America/Los_Angeles":
        compact = current.strftime("%Y%m%d")
        return f"[{compact}..{compact}]"
    zone = ZoneInfo(zone_name)
    start = datetime(current.year, current.month, current.day, 0, 0, 0, tzinfo=zone)
    end = datetime(current.year, current.month, current.day, 23, 59, 59, tzinfo=zone)
    start_text = start.strftime("%Y-%m-%dT%H:%M:%S") + ".000" + _offset_text(start)
    end_text = end.strftime("%Y-%m-%dT%H:%M:%S") + ".000" + _offset_text(end)
    return f"[{start_text}..{end_text}]"


def last_completed_civil_day(marketplace_id: str, now: datetime) -> date:
    """Return the newest local calendar day that has fully ended.

    At 06:20 in Paris, the American day that started the previous evening is
    still open, so that marketplace stays one civil day behind.
    """

    if now.tzinfo is None:
        raise ValueError("now must include a timezone")
    zone_name = marketplace_time_zone(marketplace_id)
    if zone_name is None:
        raise ValueError(f"no traffic timezone for {marketplace_id}")
    local_today = now.astimezone(ZoneInfo(zone_name)).date()
    return local_today - timedelta(days=1)


def civil_day_is_complete(marketplace_id: str, day: date, now: datetime) -> bool:
    """A local day is complete only after its next local midnight."""

    if now.tzinfo is None:
        raise ValueError("now must include a timezone")
    return day <= last_completed_civil_day(marketplace_id, now)


def due_traffic_day(
    marketplace_id: str,
    now: datetime,
    validated_days: set[str] | frozenset[str] | None = None,
    earliest: date = DAILY_CONTINUITY_START,
) -> date | None:
    """Return the oldest finished local day that is not validated yet.

    The choice is not UTC yesterday. At 06:20 in Paris the American 10 October
    is still open, so the due day stays 9 October. If that day is still missing
    the next morning, it stays due: the newer closed day waits one run.
    """

    validated = validated_days or set()
    last = last_completed_civil_day(marketplace_id, now)
    if last < earliest:
        return None
    day = earliest
    while day <= last:
        if day.isoformat() not in validated:
            return day
        day += timedelta(days=1)
    return None


def traffic_report_is_final(payload: dict, marketplace_id: str, day: str) -> bool:
    """Return whether the payload may be stored as a closed reading.

    eBay documents ``endDate`` as UTC and drops the clock sent in the filter,
    replacing it with 00:00:00.000 and 23:59:59.000. An echoed end is therefore
    not proof that the metrics are consolidated. ``lastUpdatedDate`` is the
    last time the returned data was updated; data requested past that instant
    stops there. Both checks stay in place until a real response shows the
    values eBay actually returns. A finished civil day can still be unvalidated
    and is retried instead of being stored as definitive.
    """

    zone_name = marketplace_time_zone(marketplace_id)
    if zone_name is None or not isinstance(payload, dict):
        return False
    current = date.fromisoformat(day)
    _start, exclusive_end = local_day_bounds(current, zone_name)
    closed_at = exclusive_end - timedelta(seconds=1)
    end = _parse_instant(payload.get("endDate"))
    updated = _parse_instant(payload.get("lastUpdatedDate"))
    if end is None or updated is None:
        return False
    return end >= closed_at and updated >= exclusive_end


def traffic_report_matches_requested_day(payload: dict, marketplace_id: str, day: str) -> bool:
    """Return whether eBay echoed the civil day that was requested.

    The stored instants are the local midnight and 23:59:59 of that marketplace.
    A different window is not stored.
    """

    zone_name = marketplace_time_zone(marketplace_id)
    if zone_name is None or not isinstance(payload, dict):
        return False
    start, exclusive_end = local_day_bounds(date.fromisoformat(day), zone_name)
    reported_start = _parse_instant(payload.get("startDate"))
    reported_end = _parse_instant(payload.get("endDate"))
    if reported_start is None or reported_end is None:
        return False
    return reported_start == start and reported_end == exclusive_end - timedelta(seconds=1)


def _parse_instant(value: object) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed


def local_day_bounds(day: date, zone_name: str) -> tuple[datetime, datetime]:
    """Return the local midnight and the next local midnight.

    The end is exclusive. A daylight-saving day therefore lasts 23 or 25 hours.
    """

    zone = ZoneInfo(zone_name)
    start = datetime(day.year, day.month, day.day, tzinfo=zone)
    following = day + timedelta(days=1)
    end = datetime(following.year, following.month, following.day, tzinfo=zone)
    return start, end


def calendar_day(day: str, marketplace_id: str) -> dict:
    current = date.fromisoformat(day)
    holiday = national_holiday(current, marketplace_id)
    return {
        "label": WEEKDAY_LABELS[current.weekday()],
        "weekend": current.weekday() >= 5,
        "holiday": holiday,
    }


def national_holiday(day: date, marketplace_id: str) -> str:
    market = str(marketplace_id or "").strip()
    if market == "EBAY_FR":
        return _french_holiday(day)
    if market == "EBAY_DE":
        return _german_holiday(day)
    if market == "EBAY_GB":
        return _british_holiday(day)
    if market == "EBAY_US":
        return _united_states_holiday(day)
    return ""


def easter_sunday(year: int) -> date:
    """Gregorian Easter Sunday, Anonymous algorithm."""

    century, year_in_century = divmod(year, 100)
    century_leap, century_remainder = divmod(century, 4)
    lunar_cycle = year % 19
    skipped_leap = (century + 8) // 25
    moon_correction = (century - skipped_leap + 1) // 3
    epact = (19 * lunar_cycle + century - century_leap - moon_correction + 15) % 30
    year_leap, year_remainder = divmod(year_in_century, 4)
    weekday_offset = (32 + 2 * century_remainder + 2 * year_leap - epact - year_remainder) % 7
    correction = (lunar_cycle + 11 * epact + 22 * weekday_offset) // 451
    month, day_index = divmod(epact + weekday_offset - 7 * correction + 114, 31)
    return date(year, month, day_index + 1)


def _french_holiday(day: date) -> str:
    easter = easter_sunday(day.year)
    named = {
        date(day.year, 1, 1): "Jour de l'an",
        easter + timedelta(days=1): "Lundi de Pâques",
        date(day.year, 5, 1): "Fête du Travail",
        date(day.year, 5, 8): "Victoire 1945",
        easter + timedelta(days=39): "Ascension",
        easter + timedelta(days=50): "Lundi de Pentecôte",
        date(day.year, 7, 14): "Fête nationale",
        date(day.year, 8, 15): "Assomption",
        date(day.year, 11, 1): "Toussaint",
        date(day.year, 11, 11): "Armistice",
        date(day.year, 12, 25): "Noël",
    }
    return named.get(day, "")


def _german_holiday(day: date) -> str:
    easter = easter_sunday(day.year)
    named = {
        date(day.year, 1, 1): "Neujahr",
        easter - timedelta(days=2): "Karfreitag",
        easter + timedelta(days=1): "Ostermontag",
        date(day.year, 5, 1): "Tag der Arbeit",
        easter + timedelta(days=39): "Christi Himmelfahrt",
        easter + timedelta(days=50): "Pfingstmontag",
        date(day.year, 10, 3): "Tag der Deutschen Einheit",
        date(day.year, 12, 25): "1. Weihnachtstag",
        date(day.year, 12, 26): "2. Weihnachtstag",
    }
    return named.get(day, "")


def _nth_weekday(year: int, month: int, weekday: int, index: int) -> date:
    first = date(year, month, 1)
    shift = (weekday - first.weekday()) % 7
    return first + timedelta(days=shift + 7 * (index - 1))


def _last_weekday(year: int, month: int, weekday: int) -> date:
    if month == 12:
        cursor = date(year + 1, 1, 1) - timedelta(days=1)
    else:
        cursor = date(year, month + 1, 1) - timedelta(days=1)
    return cursor - timedelta(days=(cursor.weekday() - weekday) % 7)


def _observed_fixed(day: date, month: int, month_day: int) -> bool:
    """US federal observation: Saturday moves to Friday, Sunday to Monday."""

    holiday = date(day.year, month, month_day)
    if holiday.weekday() == 5:
        holiday -= timedelta(days=1)
    elif holiday.weekday() == 6:
        holiday += timedelta(days=1)
    return day == holiday


def _british_substitute(holiday: date) -> date:
    if holiday.weekday() == 5:
        return holiday + timedelta(days=2)
    if holiday.weekday() == 6:
        return holiday + timedelta(days=1)
    return holiday


def _british_holiday(day: date) -> str:
    """England and Wales bank holidays. Scotland and Northern Ireland differ."""

    easter = easter_sunday(day.year)
    christmas = _british_substitute(date(day.year, 12, 25))
    boxing = _british_substitute(date(day.year, 12, 26))
    if boxing == christmas:
        boxing += timedelta(days=1)
    named = {
        _british_substitute(date(day.year, 1, 1)): "New Year's Day",
        easter - timedelta(days=2): "Good Friday",
        easter + timedelta(days=1): "Easter Monday",
        _nth_weekday(day.year, 5, 0, 1): "Early May bank holiday",
        _last_weekday(day.year, 5, 0): "Spring bank holiday",
        _last_weekday(day.year, 8, 0): "Summer bank holiday",
        christmas: "Christmas Day",
        boxing: "Boxing Day",
    }
    return named.get(day, "")


def _united_states_holiday(day: date) -> str:
    next_new_year = date(day.year + 1, 1, 1)
    if next_new_year.weekday() == 5 and day == next_new_year - timedelta(days=1):
        return "New Year's Day"
    named = {
        _nth_weekday(day.year, 1, 0, 3): "Birthday of Martin Luther King, Jr.",
        _nth_weekday(day.year, 2, 0, 3): "Washington's Birthday",
        _last_weekday(day.year, 5, 0): "Memorial Day",
        _nth_weekday(day.year, 9, 0, 1): "Labor Day",
        _nth_weekday(day.year, 10, 0, 2): "Columbus Day",
        _nth_weekday(day.year, 11, 3, 4): "Thanksgiving Day",
    }
    if day in named:
        return named[day]
    if _observed_fixed(day, 1, 1):
        return "New Year's Day"
    if _observed_fixed(day, 6, 19):
        return "Juneteenth"
    if _observed_fixed(day, 7, 4):
        return "Independence Day"
    if _observed_fixed(day, 11, 11):
        return "Veterans Day"
    if _observed_fixed(day, 12, 25):
        return "Christmas Day"
    return ""
