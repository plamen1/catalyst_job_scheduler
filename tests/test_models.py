from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from schema.models import (
    MAX_MONTHLY_DAY,
    MIN_SCHEDULING_LEAD,
    JobRequest,
    Recurrence,
    RecurrenceFrequency,
    check_arm_constraints,
)


def _future(minutes: int = 10, days: int = 0) -> datetime:
    return datetime.now(timezone.utc) + timedelta(minutes=minutes, days=days)


def _daily(**overrides):
    base = dict(frequency=RecurrenceFrequency.DAILY, time="02:00", timezone="UTC")
    base.update(overrides)
    return Recurrence(**base)


def _job(**overrides):
    base = dict(
        catalyst_center="dc-east",
        template_id="vlan-prune-v3",
        recurrence=_daily(),
        justification="nightly prune",
        requester="gnoc.engineer",
    )
    base.update(overrides)
    return JobRequest(**base)


# --- Basic job shape -----------------------------------------------------


def test_recurring_valid_daily():
    req = _job()
    assert req.recurrence.frequency == RecurrenceFrequency.DAILY


def test_catalyst_center_required():
    with pytest.raises(ValidationError):
        _job(catalyst_center="")


def test_template_id_required():
    with pytest.raises(ValidationError):
        _job(template_id="")


def test_requester_required():
    with pytest.raises(ValidationError):
        _job(requester="")


def test_recurrence_required():
    with pytest.raises(ValidationError):
        JobRequest(
            catalyst_center="dc-east",
            template_id="vlan-prune-v3",
            justification="nightly prune",
            requester="gnoc.engineer",
        )


@pytest.mark.parametrize("marker", ["{{", "{%", "{#"])
def test_justification_rejects_jinja_markers(marker):
    with pytest.raises(ValidationError, match="Jinja template delimiters"):
        _job(justification=f"legit reason {marker} lookup('file','/etc/passwd') }}")


# --- who (docs/adr/0018) --------------------------------------------------


def test_who_defaults_to_none():
    # Optional so a job armed before this field existed still loads.
    assert _job().who is None


def test_who_accepts_a_bare_username():
    assert _job(who="nedplame").who == "nedplame"


@pytest.mark.parametrize(
    "value",
    [
        "has spaces",
        "has\nnewline",
        "has\ttab",
        "markdown`backtick",
        "{{ lookup('file','/etc/passwd') }}",
    ],
)
def test_who_rejects_unsafe_values(value):
    with pytest.raises(ValidationError, match="who must be a bare username"):
        _job(who=value)


# --- resolved_device / template_name (automation-design doc 17/ADR-0007) --


def test_resolved_device_and_template_name_default_to_none():
    # Optional so a job armed before these fields existed still loads.
    job = _job()
    assert job.resolved_device is None
    assert job.template_name is None


def test_resolved_device_and_template_name_accept_values():
    job = _job(resolved_device="sw1", template_name="VLAN Prune v3")
    assert job.resolved_device == "sw1"
    assert job.template_name == "VLAN Prune v3"


# --- extra="forbid" guards against stale/removed fields -------------------


def test_job_rejects_stale_run_trigger_field():
    with pytest.raises(ValidationError):
        _job(run_trigger="manual")


def test_job_rejects_stale_scheduled_time_field():
    with pytest.raises(ValidationError):
        _job(scheduled_time=_future())


def test_job_rejects_stale_switches_field():
    with pytest.raises(ValidationError):
        _job(switches=["sw-east-01"])


def test_recurrence_rejects_unknown_field():
    with pytest.raises(ValidationError):
        _daily(onCalendar="*-*-* 02:00:00")


# --- Recurrence validation -------------------------------------------------


def test_recurrence_time_format_rejected():
    with pytest.raises(ValidationError, match="HH:MM"):
        _daily(time="2:00")


def test_recurrence_unknown_timezone_rejected():
    with pytest.raises(ValidationError, match="timezone"):
        _daily(timezone="Mars/Olympus_Mons")


def test_recurrence_weekly_requires_weekdays():
    with pytest.raises(ValidationError, match="weekdays is required"):
        Recurrence(frequency=RecurrenceFrequency.WEEKLY, time="02:00", timezone="UTC")


def test_recurrence_weekly_valid():
    rec = Recurrence(
        frequency=RecurrenceFrequency.WEEKLY,
        time="02:00",
        timezone="UTC",
        weekdays=["mon", "wed"],
    )
    assert rec.weekdays == ["mon", "wed"]


def test_recurrence_weekly_rejects_unknown_weekday():
    with pytest.raises(ValidationError, match="weekdays must be one of"):
        Recurrence(
            frequency=RecurrenceFrequency.WEEKLY,
            time="02:00",
            timezone="UTC",
            weekdays=["funday"],
        )


def test_recurrence_weekly_rejects_duplicate_weekday():
    with pytest.raises(ValidationError, match="duplicates"):
        Recurrence(
            frequency=RecurrenceFrequency.WEEKLY,
            time="02:00",
            timezone="UTC",
            weekdays=["mon", "mon"],
        )


def test_recurrence_daily_rejects_weekdays():
    with pytest.raises(ValidationError, match="must not be set"):
        _daily(weekdays=["mon"])


def test_recurrence_monthly_requires_day_of_month():
    with pytest.raises(ValidationError, match="day_of_month is required"):
        Recurrence(frequency=RecurrenceFrequency.MONTHLY, time="02:00", timezone="UTC")


def test_recurrence_monthly_valid():
    rec = Recurrence(
        frequency=RecurrenceFrequency.MONTHLY,
        time="02:00",
        timezone="UTC",
        day_of_month=15,
    )
    assert rec.day_of_month == 15


def test_recurrence_monthly_day_over_ceiling_rejected():
    with pytest.raises(ValidationError):
        Recurrence(
            frequency=RecurrenceFrequency.MONTHLY,
            time="02:00",
            timezone="UTC",
            day_of_month=MAX_MONTHLY_DAY + 1,
        )


def test_recurrence_monthly_rejects_weekdays():
    with pytest.raises(ValidationError, match="must not be set"):
        Recurrence(
            frequency=RecurrenceFrequency.MONTHLY,
            time="02:00",
            timezone="UTC",
            day_of_month=1,
            weekdays=["mon"],
        )


# --- interval (docs/adr/0022, "every N weeks") -----------------------------


def test_recurrence_weekly_interval_requires_start_date():
    with pytest.raises(ValidationError, match="start_date is required"):
        Recurrence(
            frequency=RecurrenceFrequency.WEEKLY,
            time="02:00",
            timezone="UTC",
            weekdays=["mon"],
            interval=2,
        )


def test_recurrence_weekly_interval_valid_with_start_date():
    rec = Recurrence(
        frequency=RecurrenceFrequency.WEEKLY,
        time="02:00",
        timezone="UTC",
        weekdays=["mon"],
        interval=2,
        start_date=_future(minutes=MIN_SCHEDULING_LEAD.seconds // 60 + 1),
    )
    assert rec.interval == 2


def test_recurrence_interval_of_one_rejected():
    with pytest.raises(ValidationError):
        Recurrence(
            frequency=RecurrenceFrequency.WEEKLY,
            time="02:00",
            timezone="UTC",
            weekdays=["mon"],
            interval=1,
            start_date=_future(),
        )


def test_recurrence_interval_above_ceiling_rejected():
    with pytest.raises(ValidationError):
        Recurrence(
            frequency=RecurrenceFrequency.WEEKLY,
            time="02:00",
            timezone="UTC",
            weekdays=["mon"],
            interval=53,
            start_date=_future(),
        )


def test_recurrence_interval_upper_bound_accepted():
    rec = Recurrence(
        frequency=RecurrenceFrequency.WEEKLY,
        time="02:00",
        timezone="UTC",
        weekdays=["mon"],
        interval=52,
        start_date=_future(),
    )
    assert rec.interval == 52


def test_recurrence_daily_rejects_interval():
    with pytest.raises(ValidationError, match="must not be set"):
        _daily(interval=2, start_date=_future())


def test_recurrence_monthly_rejects_interval():
    with pytest.raises(ValidationError, match="must not be set"):
        Recurrence(
            frequency=RecurrenceFrequency.MONTHLY,
            time="02:00",
            timezone="UTC",
            day_of_month=1,
            interval=2,
            start_date=_future(),
        )


def test_check_arm_constraints_naive_start_date_is_site_local_not_utc():
    # docs/adr/0022 Design decision 2 - a naive start_date means
    # wall-clock time AT THE RECURRENCE'S OWN SITE, not UTC. Misreading
    # it as UTC would subtract America/New_York's several-hour offset
    # from the real intended instant, pushing it into the past and
    # wrongly rejecting a start_date that is actually a safe, lead-time-
    # respecting choice.
    tz = ZoneInfo("America/New_York")
    now_site_local = datetime.now(timezone.utc).astimezone(tz)
    naive_start = (now_site_local + MIN_SCHEDULING_LEAD + timedelta(minutes=5)).replace(
        tzinfo=None
    )
    rec = _daily(timezone="America/New_York", start_date=naive_start)
    check_arm_constraints(rec)  # must not raise


def test_recurrence_end_date_after_start_date_valid():
    start = _future(minutes=MIN_SCHEDULING_LEAD.seconds // 60 + 5)
    end = start + timedelta(days=30)
    rec = _daily(start_date=start, end_date=end)
    assert rec.end_date == end


def test_recurrence_end_date_before_start_date_rejected():
    start = _future(minutes=30)
    end = _future(minutes=MIN_SCHEDULING_LEAD.seconds // 60 + 1)
    with pytest.raises(ValidationError, match="end_date must be after start_date"):
        _daily(start_date=start, end_date=end)


def test_recurrence_indefinite_without_end_date_valid():
    rec = _daily()
    assert rec.end_date is None


def test_recurrence_with_past_start_and_end_date_still_constructs():
    # Deliberately NOT rejected at construction time - see
    # check_arm_constraints() below. A job store reload (M2) must be
    # able to deserialize an already-stored job whose start_date has
    # passed or whose end_date has already elapsed; only arming a
    # brand-new one checks either date against "now".
    past_start = datetime.now(timezone.utc) - timedelta(days=30)
    past_end = past_start + timedelta(days=1)
    rec = _daily(start_date=past_start, end_date=past_end)
    assert rec.start_date == past_start
    assert rec.end_date == past_end


# --- check_arm_constraints (arm-time only, never on reload) ---------------


def test_check_arm_constraints_rejects_start_date_too_close():
    rec = _daily(start_date=_future(minutes=1))
    with pytest.raises(ValueError, match="at least"):
        check_arm_constraints(rec)


def test_check_arm_constraints_allows_start_date_at_lead_time():
    rec = _daily(start_date=_future(minutes=MIN_SCHEDULING_LEAD.seconds // 60 + 1))
    check_arm_constraints(rec)  # must not raise


def test_check_arm_constraints_rejects_end_date_in_past():
    now = datetime.now(timezone.utc)
    rec = _daily(end_date=now + timedelta(days=1))
    with pytest.raises(ValueError, match="end_date must be in the future"):
        check_arm_constraints(rec, now=now + timedelta(days=2))


def test_check_arm_constraints_allows_end_date_in_future():
    rec = _daily(end_date=_future(days=1))
    check_arm_constraints(rec)  # must not raise


def test_check_arm_constraints_accepts_naive_now_as_utc():
    # A stored/reloaded Recurrence's own dates are always tz-aware
    # (pydantic coerces datetime fields), but the "now" passed in is
    # caller-supplied - a naive now (e.g. from a test or a sloppy caller)
    # must not silently compare unaware-vs-aware and crash.
    rec = _daily(start_date=_future(minutes=10))
    naive_now = datetime.now(timezone.utc).replace(tzinfo=None)
    check_arm_constraints(rec, now=naive_now)  # must not raise
