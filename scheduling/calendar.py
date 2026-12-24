"""Recurrence -> systemd `OnCalendar=` rendering, and expected-occurrence
enumeration for a `Recurrence` (schema/models.py).

Rendering: docs/adr/0004 - the helper renders `OnCalendar=` itself from
`Recurrence`'s validated fields; an operator never supplies a raw
calendar expression. The trailing IANA timezone suffix on the rendered
string is a real systemd.time(7) feature (calendar event expressions may
end in a timezone name) - *whether the real deployment host's systemd
version actually honors it correctly for a non-UTC zone is still an open
question* (docs/ROADMAP.md), not something this module can verify.

Occurrence enumeration: `expected_occurrences`/`next_occurrence` reimplement
the same daily/weekly/monthly rule in Python, independently of systemd's
own `OnCalendar=` evaluation - this is what the future missed-job sweep
(docs/adr/0002/0004, not built yet) needs to compute "what occurrences
fell inside this downtime window", and what `next_occurrence` needs for
`list`'s "next run" display. It is a second implementation of the same
rule, not a parser of the rendered string - keeping both implementations
reading directly off `Recurrence`'s own fields (never off `OnCalendar=`
text) is what keeps them from drifting apart silently.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import List, Optional, cast
from zoneinfo import ZoneInfo

from schema.models import Recurrence, RecurrenceFrequency

# Monday=0 .. Sunday=6, matching Python's own date.weekday() - index
# position here is what _matches_day/render_on_calendar key weekday
# comparisons and systemd-name lookups off of.
_WEEKDAY_ORDER = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_SYSTEMD_WEEKDAY_NAME = {
    "mon": "Mon",
    "tue": "Tue",
    "wed": "Wed",
    "thu": "Thu",
    "fri": "Fri",
    "sat": "Sat",
    "sun": "Sun",
}

# expected_occurrences walks one calendar day at a time rather than
# jumping to the next structural match - simple and obviously correct,
# and cheap enough at this scale (a bounded sweep window, not years of
# history). This cap is a defensive backstop against a caller passing an
# absurdly wide window, not a realistic path during normal use.
_MAX_DAYS_WALKED = 3660

# next_occurrence's lookahead window: large enough to always contain at
# least one match regardless of frequency - monthly's day_of_month is
# capped at 28 (schema/models.py's own MAX_MONTHLY_DAY), so the longest
# possible gap between two eligible days is one full month; 40 days is a
# safe upper bound for daily/weekly/monthly alike.
_NEXT_OCCURRENCE_LOOKAHEAD = timedelta(days=40)


def _require_set(value: Optional[object], message: str) -> None:
    # A plain `assert` here would vanish under `python -O`, silently
    # turning a schema-invariant violation into a confusing AttributeError
    # a few lines later instead of this explicit, always-on check.
    if value is None:
        raise AssertionError(message)


def render_on_calendar(recurrence: Recurrence) -> str:
    """Render this recurrence as a systemd `OnCalendar=` value (the string
    itself, no `OnCalendar=` prefix - the caller embeds it in a unit file).
    """
    hour, minute = recurrence.time.split(":")
    time_part = f"{hour}:{minute}:00"

    if recurrence.frequency == RecurrenceFrequency.WEEKLY:
        _require_set(recurrence.weekdays, "weekly recurrence missing weekdays")
        ordered = sorted(cast(List[str], recurrence.weekdays), key=_WEEKDAY_ORDER.index)
        weekday_prefix = ",".join(_SYSTEMD_WEEKDAY_NAME[d] for d in ordered) + " "
        date_field = "*-*-*"
    elif recurrence.frequency == RecurrenceFrequency.MONTHLY:
        _require_set(recurrence.day_of_month, "monthly recurrence missing day_of_month")
        weekday_prefix = ""
        date_field = f"*-*-{recurrence.day_of_month:02d}"
    else:  # DAILY
        weekday_prefix = ""
        date_field = "*-*-*"

    return f"{weekday_prefix}{date_field} {time_part} {recurrence.timezone}"


def describe_recurrence(recurrence: Recurrence) -> str:
    """Human-readable schedule for Webex/audit messages and `list-jobs`
    (automation-design doc 17/ADR-0007) - built directly from
    `Recurrence`'s own structured fields, the same way `render_on_calendar`
    above does, never by re-parsing the rendered `OnCalendar=` string
    back into words (that string's `*-*-*`/weekday-name shape is for
    systemd, not a human).
    """
    if recurrence.frequency == RecurrenceFrequency.WEEKLY:
        _require_set(recurrence.weekdays, "weekly recurrence missing weekdays")
        ordered = sorted(cast(List[str], recurrence.weekdays), key=_WEEKDAY_ORDER.index)
        days = ", ".join(_SYSTEMD_WEEKDAY_NAME[d] for d in ordered)
        when = f"weekly on {days}"
    elif recurrence.frequency == RecurrenceFrequency.MONTHLY:
        _require_set(recurrence.day_of_month, "monthly recurrence missing day_of_month")
        when = f"monthly on day {recurrence.day_of_month}"
    else:  # DAILY
        when = "daily"
    return f"{when} at {recurrence.time} {recurrence.timezone}"


def _matches_day(day: date, recurrence: Recurrence) -> bool:
    if recurrence.frequency == RecurrenceFrequency.DAILY:
        return True
    if recurrence.frequency == RecurrenceFrequency.WEEKLY:
        _require_set(recurrence.weekdays, "weekly recurrence missing weekdays")
        return _WEEKDAY_ORDER[day.weekday()] in cast(List[str], recurrence.weekdays)
    _require_set(recurrence.day_of_month, "monthly recurrence missing day_of_month")
    return day.day == recurrence.day_of_month


def _candidate_at(day: date, recurrence: Recurrence, tz: ZoneInfo) -> datetime:
    hour, minute = (int(part) for part in recurrence.time.split(":"))
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=tz)


def expected_occurrences(
    recurrence: Recurrence, window_start: datetime, window_end: datetime
) -> List[datetime]:
    """Every occurrence in `[window_start, window_end)`, clamped to
    `recurrence.start_date`/`end_date` when set. `window_start`/
    `window_end` must be timezone-aware; the result is returned in
    `recurrence`'s own IANA timezone, ascending.
    """
    if window_start.tzinfo is None or window_end.tzinfo is None:
        raise ValueError("window_start/window_end must be timezone-aware")

    tz = ZoneInfo(recurrence.timezone)
    lo = window_start.astimezone(tz)
    hi = window_end.astimezone(tz)
    if recurrence.start_date is not None:
        lo = max(lo, recurrence.start_date.astimezone(tz))
    if recurrence.end_date is not None:
        hi = min(hi, recurrence.end_date.astimezone(tz))
    if lo >= hi:
        return []

    occurrences: List[datetime] = []
    day = lo.date()
    last_day = hi.date()
    walked = 0
    while day <= last_day:
        if walked >= _MAX_DAYS_WALKED:
            # Fail loud, not silent: a caller passing a window this wide
            # gets a clear error naming the problem, not a quietly
            # truncated (and therefore WRONG) occurrence list - this
            # cap exists to catch a runaway window, not to serve as a
            # soft limit nobody notices hitting.
            raise ValueError(
                f"expected_occurrences: window spans more than "
                f"{_MAX_DAYS_WALKED} days ({window_start!r} to "
                f"{window_end!r}) - pass a narrower window"
            )
        if _matches_day(day, recurrence):
            candidate = _candidate_at(day, recurrence, tz)
            if lo <= candidate < hi:
                occurrences.append(candidate)
        day += timedelta(days=1)
        walked += 1
    return occurrences


def resolve_occurrence(
    recurrence: Recurrence, now: datetime, tolerance: timedelta
) -> Optional[datetime]:
    """ADR-0002's late-start guard: which expected occurrence (if any)
    does firing right now, at `now`, actually correspond to?

    Returns the nearest occurrence within `tolerance` of `now`, or
    `None` if nothing in `recurrence`'s schedule falls that close - the
    caller (the root-mediated helper's `fire` verb, M3) must treat
    `None` as "this is not a legitimate occurrence running a little
    late, refuse and write `missed`," never as "run anyway." `now` must
    be timezone-aware.
    """
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    window_start = now - tolerance
    window_end = now + tolerance + timedelta(seconds=1)
    candidates = expected_occurrences(recurrence, window_start, window_end)
    if not candidates:
        return None
    return min(candidates, key=lambda candidate: abs((candidate - now).total_seconds()))


def occurrence_key(occurrence: datetime) -> str:
    """Canonical string form of an occurrence instant, for the audit
    log's/claim mechanism's `(job_id, occurrence_time)` compound key
    (docs/adr/0004) - always UTC, always this exact format, so the fire
    path (via resolve_occurrence) and the future missed-job sweep (via
    expected_occurrences) always agree on the same key for the same
    instant regardless of which IANA zone `recurrence.timezone` is.
    """
    if occurrence.tzinfo is None:
        raise ValueError("occurrence must be timezone-aware")
    return occurrence.astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%SZ")


def next_occurrence(recurrence: Recurrence, after: datetime) -> Optional[datetime]:
    """The earliest occurrence strictly after `after`, or `None` if the
    recurrence has already ended (`end_date` at or before `after`).
    `after` must be timezone-aware.
    """
    if after.tzinfo is None:
        raise ValueError("after must be timezone-aware")

    tz = ZoneInfo(recurrence.timezone)
    after_tz = after.astimezone(tz)
    if recurrence.end_date is not None and after_tz >= recurrence.end_date.astimezone(
        tz
    ):
        return None

    window_start = after_tz + timedelta(seconds=1)
    window_end = after_tz + _NEXT_OCCURRENCE_LOOKAHEAD
    occurrences = expected_occurrences(recurrence, window_start, window_end)
    return occurrences[0] if occurrences else None
