from datetime import datetime, timedelta, timezone

import pytest

from schema.models import Recurrence, RecurrenceFrequency
from scheduling.calendar import (
    expected_occurrences,
    next_occurrence,
    render_on_calendar,
)


def _daily(**overrides):
    base = dict(frequency=RecurrenceFrequency.DAILY, time="02:00", timezone="UTC")
    base.update(overrides)
    return Recurrence(**base)


def _weekly(**overrides):
    base = dict(
        frequency=RecurrenceFrequency.WEEKLY,
        time="09:30",
        timezone="UTC",
        weekdays=["mon", "wed", "fri"],
    )
    base.update(overrides)
    return Recurrence(**base)


def _monthly(**overrides):
    base = dict(
        frequency=RecurrenceFrequency.MONTHLY,
        time="23:00",
        timezone="UTC",
        day_of_month=15,
    )
    base.update(overrides)
    return Recurrence(**base)


# --- render_on_calendar ---------------------------------------------------


def test_render_daily():
    assert render_on_calendar(_daily()) == "*-*-* 02:00:00 UTC"


def test_render_weekly_sorts_weekdays_into_week_order():
    rec = _weekly(weekdays=["fri", "mon", "wed"])
    assert render_on_calendar(rec) == "Mon,Wed,Fri *-*-* 09:30:00 UTC"


def test_render_monthly_zero_pads_day():
    rec = _monthly(day_of_month=5)
    assert render_on_calendar(rec) == "*-*-05 23:00:00 UTC"


def test_render_includes_non_utc_timezone_suffix():
    rec = _daily(timezone="America/New_York")
    assert render_on_calendar(rec) == "*-*-* 02:00:00 America/New_York"


# --- expected_occurrences --------------------------------------------------


def test_expected_occurrences_daily_window():
    rec = _daily()
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    end = datetime(2026, 1, 4, tzinfo=timezone.utc)
    occurrences = expected_occurrences(rec, start, end)
    assert [o.date().isoformat() for o in occurrences] == [
        "2026-01-01",
        "2026-01-02",
        "2026-01-03",
    ]
    assert all(o.hour == 2 and o.minute == 0 for o in occurrences)


def test_expected_occurrences_weekly_only_matches_configured_days():
    rec = _weekly(weekdays=["mon"])
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)  # Thursday
    end = datetime(2026, 1, 15, tzinfo=timezone.utc)
    occurrences = expected_occurrences(rec, start, end)
    assert [o.date().isoformat() for o in occurrences] == ["2026-01-05", "2026-01-12"]


def test_expected_occurrences_monthly_only_matches_day_of_month():
    rec = _monthly(day_of_month=15)
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    end = datetime(2026, 3, 1, tzinfo=timezone.utc)
    occurrences = expected_occurrences(rec, start, end)
    assert [o.date().isoformat() for o in occurrences] == ["2026-01-15", "2026-02-15"]


def test_expected_occurrences_clamped_by_start_date():
    rec = _daily(start_date=datetime(2027, 1, 3, tzinfo=timezone.utc))
    start = datetime(2027, 1, 1, tzinfo=timezone.utc)
    end = datetime(2027, 1, 5, tzinfo=timezone.utc)
    occurrences = expected_occurrences(rec, start, end)
    assert [o.date().isoformat() for o in occurrences] == ["2027-01-03", "2027-01-04"]


def test_expected_occurrences_clamped_by_end_date():
    rec = _daily(end_date=datetime(2027, 1, 3, tzinfo=timezone.utc))
    start = datetime(2027, 1, 1, tzinfo=timezone.utc)
    end = datetime(2027, 1, 5, tzinfo=timezone.utc)
    occurrences = expected_occurrences(rec, start, end)
    assert [o.date().isoformat() for o in occurrences] == ["2027-01-01", "2027-01-02"]


def test_expected_occurrences_empty_window_returns_empty():
    rec = _daily(end_date=datetime(2027, 1, 1, 1, tzinfo=timezone.utc))
    start = datetime(2027, 1, 2, tzinfo=timezone.utc)
    end = datetime(2027, 1, 5, tzinfo=timezone.utc)
    assert expected_occurrences(rec, start, end) == []


def test_expected_occurrences_requires_aware_datetimes():
    rec = _daily()
    with pytest.raises(ValueError):
        expected_occurrences(
            rec, datetime(2026, 1, 1), datetime(2026, 1, 2, tzinfo=timezone.utc)
        )


# --- next_occurrence --------------------------------------------------------


def test_next_occurrence_daily():
    rec = _daily()
    after = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    nxt = next_occurrence(rec, after)
    assert nxt is not None
    assert nxt.date().isoformat() == "2026-01-02"
    assert (nxt.hour, nxt.minute) == (2, 0)


def test_next_occurrence_same_day_if_time_not_passed_yet():
    rec = _daily()
    after = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
    nxt = next_occurrence(rec, after)
    assert nxt is not None and nxt.date().isoformat() == "2026-01-01"


def test_next_occurrence_monthly_skips_to_next_month():
    rec = _monthly(day_of_month=15)
    after = datetime(2026, 1, 20, tzinfo=timezone.utc)
    nxt = next_occurrence(rec, after)
    assert nxt is not None and nxt.date().isoformat() == "2026-02-15"


def test_next_occurrence_none_once_ended():
    rec = _daily(end_date=datetime(2027, 1, 1, 1, tzinfo=timezone.utc))
    after = datetime(2027, 1, 2, tzinfo=timezone.utc)
    assert next_occurrence(rec, after) is None


def test_next_occurrence_requires_aware_datetime():
    rec = _daily()
    with pytest.raises(ValueError):
        next_occurrence(rec, datetime(2026, 1, 1))
