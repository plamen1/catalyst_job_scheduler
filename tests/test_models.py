from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from schema.models import (
    MAX_MONTHLY_DAY,
    JobRequest,
    Recurrence,
    RecurrenceFrequency,
    RunTrigger,
)


def _future(minutes: int = 10) -> datetime:
    return datetime.now(timezone.utc) + timedelta(minutes=minutes)


def test_scheduled_valid():
    req = JobRequest(
        catalyst_center="dc-east",
        template_id="vlan-prune-v3",
        run_trigger=RunTrigger.SCHEDULED,
        scheduled_time=_future(),
        justification="maintenance window change",
        requester="gnoc.engineer",
    )
    assert req.run_trigger == RunTrigger.SCHEDULED
    assert req.recurrence is None


def test_manual_valid_without_scheduled_time():
    req = JobRequest(
        catalyst_center="dc-east",
        template_id="vlan-prune-v3",
        run_trigger=RunTrigger.MANUAL,
        justification="run now",
        requester="gnoc.engineer",
    )
    assert req.scheduled_time is None


def test_manual_with_scheduled_time_rejected():
    with pytest.raises(ValidationError, match="must not be set"):
        JobRequest(
            catalyst_center="dc-east",
            template_id="vlan-prune-v3",
            run_trigger=RunTrigger.MANUAL,
            scheduled_time=_future(),
            justification="run now",
            requester="gnoc.engineer",
        )


def test_scheduled_without_scheduled_time_rejected():
    with pytest.raises(ValidationError, match="is required"):
        JobRequest(
            catalyst_center="dc-east",
            template_id="vlan-prune-v3",
            run_trigger=RunTrigger.SCHEDULED,
            justification="maintenance window change",
            requester="gnoc.engineer",
        )


def test_scheduled_time_too_close_rejected():
    with pytest.raises(ValidationError, match="at least"):
        JobRequest(
            catalyst_center="dc-east",
            template_id="vlan-prune-v3",
            run_trigger=RunTrigger.SCHEDULED,
            scheduled_time=_future(minutes=1),
            justification="maintenance window change",
            requester="gnoc.engineer",
        )


def test_scheduled_time_in_past_rejected():
    with pytest.raises(ValidationError, match="at least"):
        JobRequest(
            catalyst_center="dc-east",
            template_id="vlan-prune-v3",
            run_trigger=RunTrigger.SCHEDULED,
            scheduled_time=datetime.now(timezone.utc) - timedelta(minutes=5),
            justification="maintenance window change",
            requester="gnoc.engineer",
        )


def test_catalyst_center_required():
    with pytest.raises(ValidationError):
        JobRequest(
            catalyst_center="",
            template_id="vlan-prune-v3",
            run_trigger=RunTrigger.MANUAL,
            justification="run now",
            requester="gnoc.engineer",
        )


def test_template_id_required():
    with pytest.raises(ValidationError):
        JobRequest(
            catalyst_center="dc-east",
            template_id="",
            run_trigger=RunTrigger.MANUAL,
            justification="run now",
            requester="gnoc.engineer",
        )


def test_requester_required():
    with pytest.raises(ValidationError):
        JobRequest(
            catalyst_center="dc-east",
            template_id="vlan-prune-v3",
            run_trigger=RunTrigger.MANUAL,
            justification="run now",
            requester="",
        )


@pytest.mark.parametrize("marker", ["{{", "{%", "{#"])
def test_justification_rejects_jinja_markers(marker):
    with pytest.raises(ValidationError, match="Jinja template delimiters"):
        JobRequest(
            catalyst_center="dc-east",
            template_id="vlan-prune-v3",
            run_trigger=RunTrigger.MANUAL,
            justification=f"legit reason {marker} lookup('file','/etc/passwd') }}",
            requester="gnoc.engineer",
        )


# --- Recurring jobs (ADR-0004) -----------------------------------------


def _daily(**overrides):
    base = dict(frequency=RecurrenceFrequency.DAILY, time="02:00", timezone="UTC")
    base.update(overrides)
    return Recurrence(**base)


def test_recurring_valid_daily():
    req = JobRequest(
        catalyst_center="dc-east",
        template_id="vlan-prune-v3",
        run_trigger=RunTrigger.RECURRING,
        recurrence=_daily(),
        justification="nightly prune",
        requester="gnoc.engineer",
    )
    assert req.run_trigger == RunTrigger.RECURRING
    assert req.scheduled_time is None


def test_recurring_requires_recurrence():
    with pytest.raises(ValidationError, match="is required"):
        JobRequest(
            catalyst_center="dc-east",
            template_id="vlan-prune-v3",
            run_trigger=RunTrigger.RECURRING,
            justification="nightly prune",
            requester="gnoc.engineer",
        )


def test_recurring_rejects_scheduled_time():
    with pytest.raises(ValidationError, match="must not be set"):
        JobRequest(
            catalyst_center="dc-east",
            template_id="vlan-prune-v3",
            run_trigger=RunTrigger.RECURRING,
            recurrence=_daily(),
            scheduled_time=_future(),
            justification="nightly prune",
            requester="gnoc.engineer",
        )


def test_scheduled_rejects_recurrence():
    with pytest.raises(ValidationError, match="must not be set"):
        JobRequest(
            catalyst_center="dc-east",
            template_id="vlan-prune-v3",
            run_trigger=RunTrigger.SCHEDULED,
            scheduled_time=_future(),
            recurrence=_daily(),
            justification="nightly prune",
            requester="gnoc.engineer",
        )


def test_manual_rejects_recurrence():
    with pytest.raises(ValidationError, match="must not be set"):
        JobRequest(
            catalyst_center="dc-east",
            template_id="vlan-prune-v3",
            run_trigger=RunTrigger.MANUAL,
            recurrence=_daily(),
            justification="run now",
            requester="gnoc.engineer",
        )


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


def test_recurrence_end_date_after_start_date_valid():
    start = _future(minutes=5)
    end = start + timedelta(days=30)
    rec = _daily(start_date=start, end_date=end)
    assert rec.end_date == end


def test_recurrence_end_date_before_start_date_rejected():
    start = _future(minutes=30)
    end = _future(minutes=5)
    with pytest.raises(ValidationError, match="end_date must be after start_date"):
        _daily(start_date=start, end_date=end)


def test_recurrence_end_date_in_past_rejected():
    with pytest.raises(ValidationError, match="end_date must be in the future"):
        _daily(end_date=datetime.now(timezone.utc) - timedelta(days=1))


def test_recurrence_indefinite_without_end_date_valid():
    rec = _daily()
    assert rec.end_date is None
