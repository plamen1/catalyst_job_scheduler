# ADR-0022: Weekly recurrence gains an `interval` ("every N weeks")

- **Status:** Accepted, tool-owner-directed 2026-12-26, implemented in the
  same session. Amends [ADR-0004](0004-recurring-jobs-and-template-owned-switches.md)
  (the recurrence model/implementation this ADR extends) and
  [ADR-0019](0019-resolved-device-template-name-human-schedule-and-active-only-list.md)
  (the human-readable schedule text this ADR's `describe_recurrence`
  change gains new wording for) — their own bodies are left as the
  original record per automation-design doc 06 §6.2/§6.3's decision/
  finding split; only their Status lines point here.
- **Date:** 2026-12-26.
- **Owner:** see README.md's own Owner section (TODO once assigned).

## Context

The tool owner, directly: `Recurrence` (`schema/models.py`) only ever
supported `daily`/`weekly`/`monthly`, and `weekly` fires on every matching
weekday, every single week — there was no way to say "every 2 weeks" /
"every 3 weeks" (biweekly, triweekly, etc.). Confirmed via `AskUserQuestion`
before designing anything: this is specifically a repeat **interval** on
top of weekly's existing weekday selection — not monthly-by-weekday ("the
2nd Tuesday of the month," a different gap) and not a one-shot occurrence
(stays deferred per [ADR-0005](0005-recurring-only-v1-defer-one-shot-and-run-now.md)).

Two design questions had to be settled before writing any code, both
checked against real constraints rather than assumed:

1. **Where does the interval filter actually live** — encoded into the
   rendered systemd `OnCalendar=` string, or applied separately in this
   codebase's own Python occurrence engine?
2. **What does a naive (no-timezone) `start_date`/`end_date` mean**,
   confirmed to be a real, pre-existing three-way inconsistency once the
   interval anchor needed one consistent answer (see Decision 2 below) —
   found by `advisor`, not assumed going in.

## Decision

### 1. Interval filtering lives in Python, never in `OnCalendar=`

`scheduling/units.py::render_timer_unit` embeds a single `OnCalendar=` line
per unit. systemd's calendar grammar has no clean, verifiable way to
combine a named-weekday list (`Mon,Wed`) with an "every Nth week" step in
one expression — its ISO-week-number form (`2021-W01-1`) takes over the
whole date-spec and only accepts one numeric weekday, and whether a `/N`
step on ISO week numbers is even honored by the real deployment host's
systemd is exactly the kind of thing this codebase already refuses to
assume (see `scheduling/calendar.py`'s own long-standing open question on
whether the real host's systemd honors a non-UTC `OnCalendar=` timezone
suffix correctly — docs/ROADMAP.md).

So `render_on_calendar()` for `weekly` is **unchanged**: it always renders
"every matching weekday, every week," identical to an interval-less weekly
recurrence. systemd keeps waking the fire path every week on the chosen
weekdays, same as before. The **interval filter is applied entirely in
`scheduling/calendar.py`'s existing occurrence engine** — the module's own
docstring already describes `expected_occurrences`/`resolve_occurrence` as
the sole source of truth for "is this a legitimate occurrence," independent
of systemd's own `OnCalendar=` evaluation; `interval` is just one more rule
that engine enforces.

At fire time, a wake-up that lands on a correct weekday but an "off" week
(per the interval) is recognized by a new `scheduling.calendar.
is_off_interval_week()` and cleanly skipped in `helper/dispatch.py::
_handle_fire` — **no `missed` audit event, no alert** — reusing the exact
`{"status": "skipped", "reason": ...}` shape already used for the
"job no longer active" race. Deliberately **day-based, not time-based**:
a *late* fire attempt on an off-interval week must still read as "off
week" even outside `FIRE_TOLERANCE`'s 5-minute window, or it wrongly falls
through to the existing `ACTION_MISSED` path and alerts on a week nothing
was ever expected to happen on.

**Anchor:** `interval` requires `start_date` to be set — it defines which
calendar week is "week 0" for the interval's own modulo arithmetic
(`scheduling/calendar.py::_week_in_interval`). Enforced in `Recurrence`'s
own cross-field validator, the same way `weekdays`/`day_of_month` are
already tied to their own frequency.

### 2. A naive `start_date`/`end_date` means site-local wall-clock time, not UTC

A real, pre-existing inconsistency, found while designing the interval
anchor (not introduced by it, but directly load-bearing for the anchor
getting the right answer): `scheduling/calendar.py::expected_occurrences`
called `recurrence.start_date.astimezone(tz)` directly — Python's
`astimezone()` on a *naive* datetime assumes it's already in the **host
system's own local time** and converts from there, which is neither UTC
nor `recurrence.timezone`. Separately, `schema/models.py::
check_arm_constraints` treated a naive `start_date`/`end_date` as **UTC**
(`_as_utc_aware`). Three different readings of the same naive value, none
of them matching what an operator actually means: `time`/`timezone` are
already documented (and `netauto`'s own CLI help text states) as "local
time AT THE TARGET SITE" — `start_date` should mean the same thing. A
naive `2027-01-04` with `timezone: "America/New_York"` means midnight at
that site, not midnight UTC (19:00 the previous evening there) and not
midnight on the automation host's own clock (irrelevant to the operator
entirely).

Left unfixed, the interval anchor could land on the wrong ISO week for any
site west of UTC — confirmed against this program's own real timezone
shortlist (Ashburn, Las Vegas, Colombia, Windsor are all negative-offset
sites already in production) — silently firing a biweekly job on the
opposite parity from what the operator picked.

**Fix:** a naive datetime is read as wall-clock-local in `recurrence.
timezone` (`.replace(tzinfo=...)`); an aware one is converted as given
(`.astimezone(...)`), applied consistently in the three places that
interpret these two fields:

1. `scheduling/calendar.py::expected_occurrences`'s `start_date`/`end_date`
   window clamp.
2. The new interval-anchor computation (`_week_in_interval`) — same
   module, shares the same small `_as_site_local_aware` helper.
3. `schema/models.py::check_arm_constraints`'s lead-time check — the odd
   one out before this fix (`_as_utc_aware`), now converted to the
   site-local interpretation first, then to UTC for the comparison against
   `now` (which stays a plain UTC wall-clock convention, unchanged).

### 3. `next_occurrence`'s lookahead — two real bugs, fixed together

Found while designing the interval feature, not purely theoretical:

1. The fixed 40-day lookahead (`_NEXT_OCCURRENCE_LOOKAHEAD`) isn't wide
   enough once `interval` can push real occurrences further apart than a
   month — one weekday with `interval=6` means 42 days between
   occurrences, which a 40-day window can miss entirely, returning `None`
   (this function's own docstring's value for "recurrence has already
   ended" — wrong, since it hasn't). Fixed by widening the lookahead to
   `max(40 days, interval + 1 weeks)` for a weekly+interval recurrence.
2. Pre-existing, but surfaced directly by this feature's own `start_date`
   prompt pushing operators toward using it more: the lookahead window
   used to start at bare `after`, so a `start_date` set further out than
   the lookahead also silently returned `None`, even though the recurrence
   simply hasn't started yet. Fixed by clamping the window's start forward
   to `start_date` (as interpreted per Decision 2) whenever it's later
   than `after`.

### 4. `describe_recurrence` gains interval wording, anchored

`"every {interval} weeks on Mon (from 2027-01-04) at 09:30 UTC"` — the
anchor date is not decorative. Without it, "every 2 weeks" doesn't say
*which* weeks, unlike plain `daily`/`weekly`/`monthly`, which were never
ambiguous this way. Rendered with the same site-local interpretation as
everything else that reads `start_date` (Decision 2) — this is exactly the
value that would otherwise silently disagree with the real firing parity.

### 5. `netauto` gains `--interval` (operator-reachable, not schema-only)

Confirmed via `advisor` before treating this as out of scope: operators
arm jobs through `netauto`'s own Typer CLI (`src/netauto/cli.py`), which
already has explicit `--frequency`/`--weekday`/`--day-of-month`/
`--start-date` flags and interactive prompts for each. Without a matching
`--interval` there, this feature would be schema-only and unreachable by
any real operator. `netauto` gained: a `--interval` option (an explicit
`1` normalized to "omit the field," same as the schema's own floor-of-2
rule), a new interactive prompt asked only when `frequency == "weekly"`,
a new `--start-date` prompt (today's `arm` never prompted for it at all)
shown only when `interval` is set and `start_date` is still missing, and
the confirmation message updated to state the interval explicitly rather
than silently underselling what's being armed.

## Alternatives considered

- **Encode the interval into `OnCalendar=` via systemd's ISO-week `/N`
  step syntax** — rejected; see Decision 1. Unverified against this
  program's real deployment host, same reasoning the non-UTC timezone
  suffix question is already flagged for. A wrong guess here would fire a
  real production job on the wrong weeks with no local signal anything was
  off, worse than the chosen approach's worst case (a redundant weekly
  wake-up that cleanly no-ops).
- **A tolerance-based off-interval-week check, reusing `resolve_occurrence`
  directly** — rejected; a late fire attempt on an off week must still
  read as "off week" regardless of how late, not fall through to
  `ACTION_MISSED` just because it missed `FIRE_TOLERANCE`'s narrow window.
  `is_off_interval_week` is deliberately day-based, checked before
  `resolve_occurrence` is even called.
- **Interval on `daily`/`monthly` too** — not asked for; the schema
  explicitly rejects `interval` set on either, kept narrow to the actual
  request rather than speculatively generalized.
- **Leave `netauto`'s CLI untouched this round** (the way ADR-0019's
  `--all` flag genuinely was, tracked only as a ROADMAP forward-note) —
  rejected once `advisor` confirmed operators have no other path to set
  `interval` at all; unlike `--all`, this isn't a convenience flag, it's
  the only way this feature is reachable.

## Consequences

- `schema/models.py`: `Recurrence` gains `interval` (optional, weekly-only,
  2–52, requires `start_date`); `check_arm_constraints`'s naive-datetime
  interpretation fixed to match `scheduling/calendar.py`'s own convention.
  `schema/schema.json` regenerated.
- `scheduling/calendar.py`: `_matches_day` gains the interval check (so
  `expected_occurrences`/`resolve_occurrence`/`next_occurrence`/the future
  missed-job sweep all respect it automatically); new
  `is_off_interval_week`; `next_occurrence`'s lookahead/window-start fixed;
  `describe_recurrence` gains interval wording; `render_on_calendar`
  unchanged, docstring updated.
- `helper/dispatch.py::_handle_fire` gains the off-interval-week
  short-circuit, before the existing `resolve_occurrence` call.
- `netauto`: `arm`'s `--interval`/`--start-date` prompts, confirmation
  message, `docs/projects/catalyst_job.md` — tracked in that repo's own
  commit, not part of this repo's release.
- automation-design's doc 17 §17.2 field list (the "human-readable
  schedule" row) gains `interval` alongside the existing structured
  fields it already names.
- **Release ordering, explicit:** `catalyst_job_scheduler` must be tagged
  and deployed before `netauto`'s own `--interval` change reaches the
  automation VM — `netauto`'s `_validate_request` checks against the
  deployed `schema.json` (`additionalProperties: false`), so an operator
  using `--interval` against a VM still running the old schema gets a
  confusing schema-rejection rather than a clean CLI error.

## Still open, deliberately not decided here

- Whether `Persistent=false`/the missed-job sweep's own grace period need
  any adjustment for longer biweekly/triweekly gaps between real
  occurrences — not expected to, since `expected_occurrences` already
  walks day-by-day and respects `interval` via `_matches_day`, but flagged
  rather than silently assumed (same discipline this repo already applies
  to the non-UTC `OnCalendar=` timezone question).
- Whether `interval` is ever genuinely needed on `daily`/`monthly` —
  raised nowhere by the tool owner; not designed ahead of an actual
  request.
