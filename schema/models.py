"""Input schema for catalyst_job_scheduler.

Single source of truth for what a valid job request looks like (doc 04
§4.2 of automation-design). Exported to schema.json (export_schema.py) -
that JSON file, not this Python module, is what netauto actually
validates against at runtime, matching aws_prefix_update's own split.

One request = one pre-defined Catalyst Center template, run either
immediately ("run now"), once at a single future point in time (a
one-shot systemd timer), or on a recurring cadence (a persistent systemd
timer that keeps firing until stopped or its own `end_date` passes) -
see docs/adr/0004-recurring-jobs-and-template-owned-switches.md for the
recurring decision, which amends docs/adr/0002 and 0003.

No `switches` field exists on this model. Tool-owner-confirmed
2026-12-02 (ADR-0004): Catalyst Center's own CLI templates already carry
a fixed, hardcoded set of target switches - a job never picks switches
separately from the template. This corrects ADR-0003's original
assumption ("switches resolved live from CC inventory, chosen by the
operator"), which was written before this was confirmed. Consequence:
`MAX_SWITCHES_PER_JOB` and the protected-device deny-list (ADR-0001) are
enforced at dispatch time against the template's own live-resolved
device list, not as a field on this schema - open until an executor
exists to confirm Catalyst Center's API actually exposes a
template-to-device association.

No approval/override field exists on this model either, unlike
aws_prefix_update's `override`/`request_id` pair - deliberate, see
docs/adr/0001-no-approval-gate-prime-parity.md. Permission control for
this tool lives entirely in account/group scoping (who can invoke the
CLI at all, and what the execution account itself is allowed to touch),
not in a per-request sign-off step.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import List, Optional
from zoneinfo import available_timezones

from pydantic import BaseModel, Field, field_validator, model_validator

# Dispatch-time guardrail value, not a schema-enforced field (see module
# docstring) - kept here as the single source of truth for the cap's
# magnitude until an executor exists to enforce it against a template's
# own live-resolved device list. Referenced by docs/adr/0001 and 0004.
MAX_SWITCHES_PER_JOB = 25

# Minimum lead time between "job accepted" and its scheduled fire time -
# the root-mediated sudo helper needs a real window to install the
# generated systemd timer+service unit pair and run daemon-reload before
# the clock catches up to it. Applies to a one-shot SCHEDULED job's
# `scheduled_time`; a RECURRING job's first occurrence is governed by its
# own `recurrence.start_date`/cadence instead, not this constant.
MIN_SCHEDULING_LEAD = timedelta(minutes=2)

_JINJA_MARKERS = ("{{", "{%", "{#")

_TIME_PATTERN = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")

# Deliberately capped below 29-31: a job set for "day 31" would silently
# not fire in any month shorter than 31 days - exactly the kind of silent
# miss ADR-0002 exists to prevent. A job needing month-end semantics is
# not supported yet; split it into a daily/weekly cadence instead, or
# raise this as its own deliberate decision if it's actually needed.
MIN_MONTHLY_DAY = 1
MAX_MONTHLY_DAY = 28


class RunTrigger(str, Enum):
    MANUAL = "manual"
    SCHEDULED = "scheduled"
    RECURRING = "recurring"


class RecurrenceFrequency(str, Enum):
    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"


class Recurrence(BaseModel):
    """A structured, non-free-text recurrence rule.

    Deliberately NOT a raw systemd `OnCalendar=` expression - see
    docs/adr/0004-recurring-jobs-and-template-owned-switches.md.
    ADR-0003's root-mediated sudo helper takes only a validated job id
    and installs a fixed template unit; an operator-typed calendar
    string flowing into that root-written unit file would break that
    privilege boundary. The helper renders `OnCalendar=` itself from
    these validated fields.
    """

    frequency: RecurrenceFrequency
    time: str = Field(..., description="24h local time, 'HH:MM'")
    timezone: str = Field(..., min_length=1, description="IANA tz name, e.g. 'America/New_York'")
    weekdays: Optional[List[str]] = Field(
        None, description="Required and only valid when frequency is 'weekly'"
    )
    day_of_month: Optional[int] = Field(
        None,
        ge=MIN_MONTHLY_DAY,
        le=MAX_MONTHLY_DAY,
        description="Required and only valid when frequency is 'monthly'",
    )
    start_date: Optional[datetime] = Field(
        None, description="First eligible occurrence; omit to start at the next cadence match"
    )
    end_date: Optional[datetime] = Field(
        None, description="Last eligible occurrence; omit for indefinite until stopped"
    )

    @field_validator("time")
    @classmethod
    def _time_is_24h_hh_mm(cls, value: str) -> str:
        if not _TIME_PATTERN.match(value):
            raise ValueError("time must be 24h 'HH:MM'")
        return value

    @field_validator("timezone")
    @classmethod
    def _timezone_is_known_iana_name(cls, value: str) -> str:
        if value not in available_timezones():
            raise ValueError(f"unknown IANA timezone: {value!r}")
        return value

    @field_validator("weekdays")
    @classmethod
    def _weekdays_valid_non_blank_unique(cls, value: Optional[List[str]]) -> Optional[List[str]]:
        if value is None:
            return value
        cleaned = [v.strip().lower() for v in value]
        if not cleaned:
            raise ValueError("weekdays must not be empty when provided")
        if any(v not in _WEEKDAYS for v in cleaned):
            raise ValueError(f"weekdays must be one of {_WEEKDAYS}")
        if len(set(cleaned)) != len(cleaned):
            raise ValueError("weekdays must not contain duplicates")
        return cleaned

    @model_validator(mode="after")
    def _fields_match_frequency(self) -> "Recurrence":
        if self.frequency == RecurrenceFrequency.WEEKLY:
            if not self.weekdays:
                raise ValueError("weekdays is required when frequency is 'weekly'")
            if self.day_of_month is not None:
                raise ValueError("day_of_month must not be set when frequency is 'weekly'")
        elif self.frequency == RecurrenceFrequency.MONTHLY:
            if self.day_of_month is None:
                raise ValueError("day_of_month is required when frequency is 'monthly'")
            if self.weekdays is not None:
                raise ValueError("weekdays must not be set when frequency is 'monthly'")
        else:  # DAILY
            if self.weekdays is not None:
                raise ValueError("weekdays must not be set when frequency is 'daily'")
            if self.day_of_month is not None:
                raise ValueError("day_of_month must not be set when frequency is 'daily'")

        if self.start_date is not None and self.end_date is not None:
            if self.end_date <= self.start_date:
                raise ValueError("end_date must be after start_date")
        if self.end_date is not None:
            now = datetime.now(timezone.utc)
            end = self.end_date if self.end_date.tzinfo is not None else self.end_date.replace(tzinfo=timezone.utc)
            if end <= now:
                raise ValueError("end_date must be in the future")
        return self


class JobRequest(BaseModel):
    """One Catalyst Center template-deployment job.

    `catalyst_center` and `template_id` are opaque identifiers chosen
    from lists netauto itself resolves (the configured Catalyst Center
    inventory, and that CC's own template catalog) - this schema only
    validates that something was actually chosen, not that it's a real
    id; a real id gets confirmed live against the CC's own API at
    dispatch time, the same "selected from a list, re-validated against
    the live system before acting" shape aws_prefix_update already uses
    for its target-confirmation preview.

    There is no `switches` field - the template itself already has a
    fixed set of target switches in Catalyst Center (ADR-0004). This
    schema's job is to say WHICH template runs, WHEN/how often, and WHY -
    not which devices, since the template already answers that.
    """

    catalyst_center: str = Field(..., min_length=1)
    template_id: str = Field(..., min_length=1)

    run_trigger: RunTrigger = RunTrigger.SCHEDULED
    scheduled_time: Optional[datetime] = None
    recurrence: Optional[Recurrence] = None

    justification: str = Field(..., min_length=1)
    requester: str = Field(..., min_length=1)

    @field_validator("justification")
    @classmethod
    def _justification_rejects_jinja_markers(cls, value: str) -> str:
        # automation-design doc 14 §14.6 - justification is free text,
        # logged/posted to Webex+syslog verbatim; closing this off at the
        # schema boundary regardless of whether anything downstream
        # actually templates it today. Same rule as aws_prefix_update's
        # own justification field.
        if any(marker in value for marker in _JINJA_MARKERS):
            raise ValueError("justification must not contain Jinja template delimiters")
        return value

    @model_validator(mode="after")
    def _schedule_fields_match_run_trigger(self) -> "JobRequest":
        if self.run_trigger == RunTrigger.SCHEDULED:
            if self.scheduled_time is None:
                raise ValueError(
                    "scheduled_time is required when run_trigger is 'scheduled'"
                )
            if self.recurrence is not None:
                raise ValueError(
                    "recurrence must not be set when run_trigger is 'scheduled'"
                )
            now = datetime.now(timezone.utc)
            target = self.scheduled_time
            if target.tzinfo is None:
                target = target.replace(tzinfo=timezone.utc)
            if target < now + MIN_SCHEDULING_LEAD:
                raise ValueError(
                    f"scheduled_time must be at least {MIN_SCHEDULING_LEAD} in the future"
                )
        elif self.run_trigger == RunTrigger.RECURRING:
            if self.recurrence is None:
                raise ValueError(
                    "recurrence is required when run_trigger is 'recurring'"
                )
            if self.scheduled_time is not None:
                raise ValueError(
                    "scheduled_time must not be set when run_trigger is 'recurring'"
                )
        else:  # MANUAL
            if self.scheduled_time is not None:
                raise ValueError(
                    "scheduled_time must not be set when run_trigger is 'manual'"
                )
            if self.recurrence is not None:
                raise ValueError(
                    "recurrence must not be set when run_trigger is 'manual'"
                )
        return self
