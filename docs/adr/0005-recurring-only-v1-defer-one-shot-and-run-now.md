# ADR-0005: v1 is recurring-only — one-shot `schedule` and `run-now` deferred

- **Status:** Accepted, tool-owner-directed 2026-12-02, pre-implementation
  (further narrows [ADR-0004](0004-recurring-jobs-and-template-owned-switches.md);
  amends status lines on [ADR-0002](0002-no-catchup-firing-on-missed-window.md),
  [ADR-0003](0003-initial-job-account-and-ha-scoping.md), and
  [ADR-0004](0004-recurring-jobs-and-template-owned-switches.md) — their
  bodies are left as the original record per automation-design doc 06
  §6.2/§6.3's decision/finding split; only status lines point here).
- **Date:** 2026-12-02.
- **Owner:** see README.md's own Owner section (TODO once assigned).

## Context

ADR-0004 (same day) added `RunTrigger.RECURRING` alongside the two
trigger shapes this tool already had — `MANUAL` ("run now") and
`SCHEDULED` (a one-shot future fire). Immediately after that merged, the
tool owner gave a narrower, explicit instruction: **Catalyst Center
should support only recurring jobs for now.** One-shot `schedule` and
immediate `run-now` are a future feature, not v1 scope.

## Decision

1. **`RunTrigger` is removed as a field/enum entirely.** With exactly
   one supported job shape, a trigger-selector field means nothing — it
   would just be a single-choice prompt in `netauto`, which is
   information-free. `JobRequest.recurrence` becomes a **required**
   field (was `Optional[Recurrence]`), and `scheduled_time` is removed
   outright, mirroring ADR-0004's own reasoning for removing `switches`:
   "an optional-but-dead field would misstate what a job actually is."
2. **Both `JobRequest` and `Recurrence` set `model_config =
   ConfigDict(extra="forbid")`.** Pydantic v2 defaults to silently
   ignoring unknown fields; without `forbid`, a caller still passing a
   stale `run_trigger="manual"`, `scheduled_time=...`, or `switches=[...]`
   (from before this rework, or from ADR-0004's one-day-old shape) would
   be silently accepted as a recurring job instead of rejected. T2's own
   "fail loud, not silent" guardrail (doc 02 §D) requires the loud
   rejection instead.
3. **`MIN_SCHEDULING_LEAD` is kept**, now checked against
   `Recurrence.start_date` (when given) instead of the removed
   `scheduled_time`. The root-mediated sudo helper still needs a real
   window to install the generated timer+service unit pair and run
   daemon-reload before the clock catches up to it — a daily 02:00 job
   created at 01:59 would otherwise race its own first occurrence, and
   under ADR-0002's late-start guard the lost race produces a spurious
   `missed` alert rather than a clean first run.
4. **One-shot `schedule` and `run-now` are a deferred future feature,
   not abandoned.** They get their own ADR when they come back, not a
   silent re-add. ADR-0004's `(job_id, occurrence_time)` duplicate-call
   claim key already accommodates a one-shot's single occurrence without
   further change, should that feature return.

## Consequences

- **ADR-0003's "`run-now` against an already-armed job id is refused
  unless cancelled first" bullet is moot for now** — there is no
  `run-now` in v1. Still true in spirit (ADR-0004's claim key would
  still refuse a duplicate occurrence), just not exercisable until the
  deferred feature returns.
- **No supervised first run.** Previously, `run-now` offered a way to
  exercise a template once, immediately, under direct operator
  observation. With only recurring jobs, a template's *first* real
  execution is its first scheduled occurrence, unsupervised in the
  sense that no one is required to be watching. This makes the
  dry-run/preview guardrail (ADR-0001, T2, still unbuilt) more
  important than it was, not less — flagged here, not resolved.
- **ADR-0004's Prime-parity flag now covers this tool's entire
  surface, not just an added mode.** Indefinite recurring execution
  with no approval gate is no longer one job shape among several — it
  is the only thing this tool does in v1. ADR-0001's own Consequences
  section says to revisit its Prime-parity premise explicitly if it
  changes; this ADR does not resolve that, it sharpens why it matters.
- Tests: switches-era tests were already gone (ADR-0004); this ADR
  removes the 6 manual/scheduled-trigger tests and the 3 cross-trigger
  rejection tests, rewrites every remaining test to supply a `recurrence`
  object directly (no `run_trigger` field exists to set), and adds
  `extra="forbid"` coverage plus a `start_date` lead-time test. 29 tests
  passing (down from 32, which also included switches-era counts before
  that cleanup — see docs/ROADMAP.md for the running total).
- `schema.json` regenerated; `additionalProperties: false` now appears
  on both the `JobRequest` and `Recurrence` schemas, which is what
  actually enforces item 2 for netauto's own runtime validation (doc 04
  §4.2 — `schema.json`, not `models.py`, is what netauto validates
  against).

## Alternatives considered

- **Keep `RunTrigger` with only `RECURRING` defined, default to it** —
  rejected; a single-value enum/field is dead weight with no
  information content, same reasoning as not keeping `switches` around
  "just in case." Removed outright; re-added when the deferred feature
  is actually built.
- **Keep `MANUAL`/`SCHEDULED` but reject them at the validator level
  instead of removing the field** — rejected; this still leaves a field
  on the schema that exists purely to immediately error, which is worse
  than not having the field (and `extra="forbid"` already produces the
  same loud rejection for a stale caller, without a dead field to
  maintain).

## Still open, deliberately not decided here

- Everything ADR-0004 already left open (missed-job sweep cadence,
  Catalyst Center's template-to-device API support, systemd timezone
  rendering on the real host, template versioning) — unchanged by this
  narrowing.
- When one-shot `schedule`/`run-now` comes back, and whether it needs
  its own dry-run/preview answer resolved first given the "no
  supervised first run" consequence above.
