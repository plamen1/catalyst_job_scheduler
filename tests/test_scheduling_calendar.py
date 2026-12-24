from datetime import datetime, timedelta, timezone

import pytest

from schema.models import Recurrence, RecurrenceFrequency
from scheduling.calendar import (
    describe_recurrence,
    expected_occurrences,
    next_occurrence,
    occurrence_key,
    render_on_calendar,
    resolve_occurrence,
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


# --- describe_recurrence (automation-design doc 17/ADR-0007) --------------


def test_describe_daily():
    assert describe_recurrence(_daily()) == "daily at 02:00 UTC"


def test_describe_weekly_sorts_weekdays_into_week_order():
    rec = _weekly(weekdays=["fri", "mon", "wed"])
    assert describe_recurrence(rec) == "weekly on Mon, Wed, Fri at 09:30 UTC"


def test_describe_monthly():
    rec = _monthly(day_of_month=5)
    assert describe_recurrence(rec) == "monthly on day 5 at 23:00 UTC"


def test_describe_includes_non_utc_timezone():
    rec = _daily(timezone="America/New_York")
    assert describe_recurrence(rec) == "daily at 02:00 America/New_York"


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


# --- expected_occurrences fails loud on a runaway window -------------------


def test_expected_occurrences_raises_on_absurdly_wide_window():
    rec = _daily()
    start = datetime(2000, 1, 1, tzinfo=timezone.utc)
    end = datetime(2100, 1, 1, tzinfo=timezone.utc)
    with pytest.raises(ValueError, match="window spans more than"):
        expected_occurrences(rec, start, end)


# --- resolve_occurrence (ADR-0002's late-start guard) -----------------------


def test_resolve_occurrence_matches_within_tolerance():
    rec = _daily()
    exact = datetime(2026, 1, 1, 2, 0, tzinfo=timezone.utc)
    late = exact + timedelta(minutes=3)
    resolved = resolve_occurrence(rec, late, tolerance=timedelta(minutes=5))
    assert resolved == exact


def test_resolve_occurrence_none_outside_tolerance():
    rec = _daily()
    exact = datetime(2026, 1, 1, 2, 0, tzinfo=timezone.utc)
    too_late = exact + timedelta(minutes=30)
    assert resolve_occurrence(rec, too_late, tolerance=timedelta(minutes=5)) is None


def test_resolve_occurrence_picks_nearest_when_two_in_tolerance_window():
    # Pathological but possible with a wide enough tolerance: two
    # candidate days both fall inside the window - the nearer one wins.
    rec = _daily()
    now = datetime(2026, 1, 2, 1, 0, tzinfo=timezone.utc)
    resolved = resolve_occurrence(rec, now, tolerance=timedelta(hours=23))
    assert resolved == datetime(2026, 1, 2, 2, 0, tzinfo=timezone.utc)


def test_resolve_occurrence_requires_aware_now():
    rec = _daily()
    with pytest.raises(ValueError):
        resolve_occurrence(rec, datetime(2026, 1, 1), tolerance=timedelta(minutes=5))


# --- occurrence_key ----------------------------------------------------------


def test_occurrence_key_is_utc_and_stable():
    occurrence = datetime(2026, 1, 1, 2, 0, tzinfo=timezone.utc)
    assert occurrence_key(occurrence) == "2026-01-01T02:00:00Z"


def test_occurrence_key_converts_non_utc_to_utc():
    from zoneinfo import ZoneInfo

    occurrence = datetime(2026, 1, 1, 2, 0, tzinfo=ZoneInfo("America/New_York"))
    assert occurrence_key(occurrence) == "2026-01-01T07:00:00Z"


def test_occurrence_key_requires_aware_datetime():
    with pytest.raises(ValueError):
        occurrence_key(datetime(2026, 1, 1))


# --- DST: a daily 02:00 job in a zone that observes it ----------------------


def test_expected_occurrences_spans_dst_spring_forward_without_crashing():
    # 2027-03-14 is the US spring-forward date - local clocks jump from
    # 02:00 to 03:00, so "02:00 America/New_York" does not exist that
    # day. zoneinfo (PEP 495) does not raise for a nonexistent local
    # time; it resolves it using fold=0 semantics. This test pins down
    # that real behavior (no crash, one candidate per day including the
    # gap day) - it is NOT an assertion that this is the "correct" GNOC
    # outcome for a job whose fire time falls in a DST gap, which is
    # still an open question (see docs/ROADMAP.md).
    rec = _daily(timezone="America/New_York")
    start = datetime(2027, 3, 12, tzinfo=timezone.utc)
    end = datetime(2027, 3, 17, tzinfo=timezone.utc)
    occurrences = expected_occurrences(rec, start, end)
    assert len(occurrences) == 5
    assert [o.date().isoformat() for o in occurrences] == [
        "2027-03-12",
        "2027-03-13",
        "2027-03-14",
        "2027-03-15",
        "2027-03-16",
    ]
