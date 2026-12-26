"""Input schema for catalyst_job_scheduler.

Single source of truth for what a valid job request looks like (doc 04
§4.2 of automation-design). Exported to schema.json (export_schema.py) -
that JSON file, not this Python module, is what netauto actually
validates against at runtime, matching aws_prefix_update's own split.

v1 is **recurring-only** - tool-owner-directed 2026-12-02 (see
docs/adr/0005-recurring-only-v1-defer-one-shot-and-run-now.md). Every
`JobRequest` installs a persistent, recurring systemd timer on a
daily/weekly/monthly cadence that keeps firing until an operator runs
`stop`, or (if given) its own `recurrence.end_date` passes. A one-shot
future fire ("schedule") and an immediate fire ("run now") are a
deferred future feature, not built into this schema - see ADR-0005 for
why and what it means for this tool's risk profile in the meantime.

No `switches` field exists on this model. Tool-owner-confirmed
2026-12-02 (ADR-0004): Catalyst Center's own CLI templates already carry
a fixed, hardcoded set of target switches - a job never picks switches
separately from the template. Consequence: `MAX_SWITCHES_PER_JOB` and
the protected-device deny-list (ADR-0001) are enforced at dispatch time
against the template's own live-resolved device list, not as a field on
this schema - open until an executor exists to confirm Catalyst
Center's API actually exposes a template-to-device association.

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
from zoneinfo import ZoneInfo, available_timezones

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# Dispatch-time guardrail value, not a schema-enforced field (see module
# docstring) - kept here as the single source of truth for the cap's
# magnitude until an executor exists to enforce it against a template's
# own live-resolved device list. Referenced by docs/adr/0001 and 0004.
MAX_SWITCHES_PER_JOB = 25

# Minimum lead time between "job accepted" and a recurring job's first
# eligible occurrence - the root-mediated sudo helper needs a real
# window to install the generated systemd timer+service unit pair and
# run daemon-reload before the clock catches up to it. Only checked
# against `recurrence.start_date` when one is given; with no
# `start_date`, the first occurrence is simply the next cadence match,
# which is never this close to "now" for a daily/weekly/monthly rule.
MIN_SCHEDULING_LEAD = timedelta(minutes=2)

_JINJA_MARKERS = ("{{", "{%", "{#")
_WHO_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

_TIME_PATTERN = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")

# Deliberately capped below 29-31: a job set for "day 31" would silently
# not fire in any month shorter than 31 days - exactly the kind of silent
# miss ADR-0002 exists to prevent. A job needing month-end semantics is
# not supported yet; split it into a daily/weekly cadence instead, or
# raise this as its own deliberate decision if it's actually needed.
MIN_MONTHLY_DAY = 1
MAX_MONTHLY_DAY = 28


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

    model_config = ConfigDict(extra="forbid")

    frequency: RecurrenceFrequency
    time: str = Field(..., description="24h local time, 'HH:MM'")
    timezone: str = Field(
        ..., min_length=1, description="IANA tz name, e.g. 'America/New_York'"
    )
    weekdays: Optional[List[str]] = Field(
        None, description="Required and only valid when frequency is 'weekly'"
    )
    day_of_month: Optional[int] = Field(
        None,
        ge=MIN_MONTHLY_DAY,
        le=MAX_MONTHLY_DAY,
        description="Required and only valid when frequency is 'monthly'",
    )
    # docs/adr/0022 - "every Nth week" on top of weekly's own weekday
    # selection (biweekly, every-third-week, etc.). Floor of 2: `1` would
    # be a redundant second way to say "every week" - omit the field
    # instead. Capped at 52: beyond roughly a year's cadence this tool has
    # no real use case, same defensive-cap spirit as MAX_MONTHLY_DAY above.
    # Requires start_date (enforced below) - it anchors which calendar
    # week is "week 0" for the interval's own modulo arithmetic
    # (scheduling/calendar.py's _week_in_interval).
    interval: Optional[int] = Field(
        None,
        ge=2,
        le=52,
        description=(
            "Only valid when frequency is 'weekly'; fire every Nth week "
            "instead of every week. Requires start_date to anchor week 0. "
            "Omit (never 1) for every week."
        ),
    )
    start_date: Optional[datetime] = Field(
        None,
        description="First eligible occurrence; omit to start at the next cadence match",
    )
    end_date: Optional[datetime] = Field(
        None, description="Last eligible occurrence; omit for indefinite until stopped"
    )
    # NOTE: start_date/end_date are NOT checked against "now" here - see
    # check_arm_constraints() below, called only when arming a brand-new
    # job, never when reloading a stored one.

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
    def _weekdays_valid_non_blank_unique(
        cls, value: Optional[List[str]]
    ) -> Optional[List[str]]:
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
                raise ValueError(
                    "day_of_month must not be set when frequency is 'weekly'"
                )
            if self.interval is not None and self.start_date is None:
                raise ValueError(
                    "start_date is required when interval is set - it anchors "
                    "which calendar week is 'week 0'"
                )
        elif self.frequency == RecurrenceFrequency.MONTHLY:
            if self.day_of_month is None:
                raise ValueError("day_of_month is required when frequency is 'monthly'")
            if self.weekdays is not None:
                raise ValueError("weekdays must not be set when frequency is 'monthly'")
            if self.interval is not None:
                raise ValueError("interval must not be set when frequency is 'monthly'")
        else:  # DAILY
            if self.weekdays is not None:
                raise ValueError("weekdays must not be set when frequency is 'daily'")
            if self.day_of_month is not None:
                raise ValueError(
                    "day_of_month must not be set when frequency is 'daily'"
                )
            if self.interval is not None:
                raise ValueError("interval must not be set when frequency is 'daily'")

        # Structural only - end_date after start_date holds regardless of
        # when this object is constructed. Deliberately NOT checking
        # either date against "now" here - see check_arm_constraints()
        # below for why that moved out of this validator.
        if self.start_date is not None and self.end_date is not None:
            if self.end_date <= self.start_date:
                raise ValueError("end_date must be after start_date")
        return self


def _as_utc_aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _as_site_local_aware(value: datetime, tz: ZoneInfo) -> datetime:
    """A naive `start_date`/`end_date` means wall-clock time AT THE
    RECURRENCE'S OWN SITE - the same "local time at the target site"
    convention `time`/`timezone` already carry (docs/adr/0022). An aware
    value is converted as given. Deliberately NOT `_as_utc_aware` above:
    that treats a naive value as UTC, which is a real, now-fixed
    inconsistency with how `scheduling/calendar.py`'s occurrence engine
    reads the same two fields (docs/adr/0022's "Design decision 2") - a
    naive 2027-01-04 with timezone "America/New_York" means midnight at
    that site, not midnight UTC (19:00 the previous evening there).
    """
    return value.replace(tzinfo=tz) if value.tzinfo is None else value.astimezone(tz)


def check_arm_constraints(
    recurrence: Recurrence, now: Optional[datetime] = None
) -> None:
    """Time-relative checks that only make sense when ARMING a brand-new
    job - never when reloading one already in the job store (M2).

    These used to live inside Recurrence's own model_validator, which
    meant every reload of an already-stored job re-ran "is start_date
    still >= 2 minutes in the future" and "is end_date still in the
    future" against the CURRENT wall clock - so a perfectly normal job
    (one whose first occurrence has already started, or whose end_date
    has legitimately passed and is now waiting to be marked `expired`)
    would fail to even deserialize. Moved out so the job store's read
    path can load any stored job unconditionally; only the moment a
    brand-new job is accepted (the root-mediated helper's `arm` verb,
    M3 - not built yet) calls this.

    Raises plain `ValueError`, not a pydantic `ValidationError` - this
    checks the current moment, not `Recurrence`'s own shape.
    """
    now = _as_utc_aware(now) if now is not None else datetime.now(timezone.utc)
    tz = ZoneInfo(recurrence.timezone)
    if recurrence.start_date is not None:
        start = _as_site_local_aware(recurrence.start_date, tz)
        if start < now + MIN_SCHEDULING_LEAD:
            raise ValueError(
                f"start_date must be at least {MIN_SCHEDULING_LEAD} in the future"
            )
    if recurrence.end_date is not None:
        end = _as_site_local_aware(recurrence.end_date, tz)
        if end <= now:
            raise ValueError("end_date must be in the future")


class JobRequest(BaseModel):
    """One recurring Catalyst Center template-deployment job (v1 is
    recurring-only - see ADR-0005; one-shot `schedule`/`run-now` are a
    deferred future feature, not represented here).

    `catalyst_center` and `template_id` are opaque identifiers chosen
    from lists netauto itself resolves (the configured Catalyst Center
    inventory, and that CC's own template catalog) - this schema only
    validates that something was actually chosen, not that it's a real
    id. `catalyst_center` is confirmed at dispatch time against
    `helper/cc_registry.py`'s own local instance registry (ADR-0007) -
    a real id, but for an instance this tool doesn't know about, is
    rejected there, not here. `template_id` still needs live
    confirmation against the CC's own API (M4) - the same "selected from
    a list, re-validated against the live system before acting" shape
    aws_prefix_update already uses for its target-confirmation preview.

    There is no `switches` field - the template itself already has a
    fixed set of target switches in Catalyst Center (ADR-0004). This
    schema's job is to say WHICH template runs and how often, and WHY -
    not which devices, since the template already answers that.

    `extra="forbid"` (here and on `Recurrence`) is deliberate: a caller
    passing a stale `run_trigger`/`scheduled_time`/`switches` field from
    before this model's recurring-only rework must be rejected loudly,
    not silently ignored (T2's "fail loud, not silent" guardrail, doc 02
    §D).
    """

    model_config = ConfigDict(extra="forbid")

    catalyst_center: str = Field(..., min_length=1)
    template_id: str = Field(..., min_length=1)
    recurrence: Recurrence

    justification: str = Field(..., min_length=1)
    requester: str = Field(..., min_length=1)
    who: Optional[str] = Field(
        None,
        description=(
            "The real human who ran 'arm', captured from $SUDO_USER at "
            "netauto_bridge's own sudo hop - NOT the same guarantee "
            "'requester' carries (ADR-0006 item 7's sudo-verified, "
            "never-caller-supplied identity, which the second netauto-svc"
            "->root sudo hop always reduces to 'netauto-svc' itself - see "
            "docs/adr/0018). Asserted attribution, same trust model "
            "aws_prefix_update's own 'who'/'actual_who' fact uses. "
            "Optional so an old stored job (armed before this field "
            "existed) still loads."
        ),
    )
    resolved_device: Optional[str] = Field(
        None,
        description=(
            "The target device `arm` resolved via the template's own "
            "tag (docs/adr/0011), captured at arm time rather than "
            "discarded - automation-design doc 17/ADR-0007. Display-"
            "only (never read back to decide WHICH device to fire "
            "against - that's always re-resolved live at fire time); "
            "optional so an old stored job (armed before this field "
            "existed) still loads."
        ),
    )
    template_name: Optional[str] = Field(
        None,
        description=(
            "The template's own human-readable name, read off the same "
            "template-detail lookup `arm` already makes to resolve the "
            "target device (docs/adr/0011) - automation-design doc "
            "17/ADR-0007, so messages show a name alongside the opaque "
            "`template_id`. Optional so an old stored job (armed before "
            "this field existed) still loads."
        ),
    )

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

    @field_validator("who")
    @classmethod
    def _who_is_a_safe_bare_username(cls, value: Optional[str]) -> Optional[str]:
        # Payload-asserted (docs/adr/0018), not sudo-verified like
        # `requester` - lands verbatim in Webex markdown and an RFC 5424
        # syslog line (jobstore/audit_log.py), so a username-shaped
        # allowlist (no whitespace, no newlines, no markdown/control
        # characters) closes off both message-injection and log-line
        # forging at the schema boundary, same spirit as
        # `_justification_rejects_jinja_markers` above.
        if value is not None:
            validate_who(value)
        return value


def validate_who(value: str) -> str:
    """Shared username-shape check for the `who` field, factored out so
    `helper/dispatch.py`'s own `stop` wire protocol can reuse it
    directly - stop's own `who` (who issued THIS stop, not who armed
    the job) never passes through `JobRequest`'s own validation at all,
    since it's a per-call attribution, not part of the stored job.
    """
    if not _WHO_PATTERN.match(value):
        raise ValueError(
            "who must be a bare username: letters, digits, '.', '_', '-' only"
        )
    return value
