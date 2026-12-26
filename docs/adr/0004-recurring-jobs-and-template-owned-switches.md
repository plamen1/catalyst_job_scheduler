# ADR-0004: Recurring jobs, template-owned switches, and what that amends in ADR-0001/0002/0003

- **Status:** Accepted, tool-owner-directed 2026-12-02, pre-implementation
  (amends [ADR-0001](0001-no-approval-gate-prime-parity.md),
  [ADR-0002](0002-no-catchup-firing-on-missed-window.md),
  [ADR-0003](0003-initial-job-account-and-ha-scoping.md) — their bodies
  are left as the original record per automation-design doc 06
  §6.2/§6.3's decision/finding split; only their status lines point
  here). Further narrowed the same day by
  [ADR-0005](0005-recurring-only-v1-defer-one-shot-and-run-now.md) — the
  `MANUAL`/`SCHEDULED` triggers this ADR describes as "unchanged"
  alongside the new `RECURRING` one were removed a few hours later;
  v1 is recurring-only. This ADR's own body is left as the original
  record of what was true for the few hours it was. Further amended by
  [ADR-0022](0022-weekly-recurrence-interval.md) (2026-12-26) — weekly
  recurrence gains an `interval` field ("every N weeks"); this ADR's own
  Decision 2 recurrence-model description is otherwise unchanged.
- **Date:** 2026-12-02.
- **Owner:** see README.md's own Owner section (TODO once assigned).

## Context

ADR-0002/0003 scoped this tool's only job shape as a **single
point-in-time fire** — a one-shot systemd timer, deleted after firing,
explicitly contrasted against `aws_prefix_update`'s own *recurring*
feedwatch timer as the thing this tool deliberately wasn't.

The tool owner's direct request, 2026-12-02: the critical feature this
tool actually needs is a **recurring** job — pick a Catalyst Center, pick
a CLI template, pick a time/date and a repeat cadence, and be able to
**stop** that recurring job later. This is a real scope change against
an accepted ADR, not an extension that fits inside it, so it gets its own
decision record rather than a quiet edit to 0002/0003.

In the same conversation, the tool owner also corrected a standing
assumption: ADR-0003 said switches are "resolved live from that Catalyst
Center's own inventory API," chosen by the operator, separately from the
template. In fact **Catalyst Center's own CLI templates already carry a
fixed, hardcoded set of target switches** — there was never a separate
per-job switch list to pick in the first place. This isn't a new
decision so much as a correction of a premise ADR-0003 got wrong before
anyone had looked closely enough at how these templates actually work.

## Decision

1. **`RunTrigger` gains `RECURRING`**, alongside the existing `MANUAL`
   (run now) and `SCHEDULED` (one-shot future fire). A `JobRequest` with
   `run_trigger=recurring` carries a `recurrence` object and no
   `scheduled_time`; the other two triggers are unchanged.
2. **Recurrence is a structured model, never a raw calendar string** —
   `frequency` (`daily`/`weekly`/`monthly`), `time` (`HH:MM`, 24h),
   `timezone` (IANA name, required — no silent "naive means UTC"
   inheritance from the rest of this schema; DST handling depends on an
   explicit zone), `weekdays` (weekly only), `day_of_month` (monthly
   only, capped 1–28 — see `schema/models.py`'s own comment on why 29–31
   is excluded: a "day 31" job would silently not fire in every month
   shorter than 31 days, which is exactly the silent-miss class ADR-0002
   exists to prevent), and optional `start_date`/`end_date`.
   ADR-0003's root-mediated sudo helper takes "only a validated job id
   and installs a fixed template unit" — an operator-typed calendar
   expression flowing toward that root-written unit file would break
   that privilege boundary. The helper renders `OnCalendar=` itself from
   these validated fields; this schema never accepts one directly.
3. **Lifetime: indefinite by default, with an optional `end_date`** for
   temporary/project-scoped recurring jobs, per the tool owner's own
   phrasing. Past `end_date`, the executor must refuse to fire, write an
   `expired` audit event (joining the `armed`/`fired`/`missed` vocabulary
   ADR-0002 introduced), and the sudo helper must uninstall the unit —
   **TODO once the executor exists**; not built in this ADR.
4. **`switches` is removed from `JobRequest` entirely** (not just made
   optional for recurring jobs — it never belonged on any job shape).
   The schema's job is WHICH template, WHEN/how often, and WHY; the
   template itself already answers WHICH devices.
5. **STOP, not cancel** — the planned CLI command is renamed to `stop`
   (the tool owner's own word in both this ADR's prompting request and
   ADR-0003's `list`/`cancel` precedent), applying uniformly to a
   one-shot or a recurring job id. If `stop` is called while a run is
   actively mid-push, **that run is allowed to finish**; `stop` only
   prevents future occurrences, it does not abort a live deploy against
   Catalyst Center. (Tool owner's explicit choice, confirmed 2026-12-02.)

## Consequences — what this breaks in ADR-0001/0002/0003, and how

- **Duplicate-call guard (ADR-0003) changes its claim key.** ADR-0003's
  "`fired` is refused if it already exists for a job id" assumed one
  fire per job id. A recurring job fires many times under one job id, so
  the claim key becomes **`(job_id, occurrence_time)`** — the second and
  every later occurrence writes its own `fired` entry under that
  compound key, not a bare job id.
- **The missed-job sweep (ADR-0002) must compute expected occurrences
  from the recurrence rule**, not look for "one `armed` with no matching
  `fired`." A recurring job is armed once; the sweep now has to know
  which occurrences *should* have happened by now from `frequency` +
  `time` + `weekdays`/`day_of_month`, and flag any of those missing a
  `fired`/`missed` entry of its own. ADR-0002's late-start guard applies
  **per occurrence**: skip the missed one, write its own `missed` entry,
  keep the recurring timer installed for the next one. `Persistent=false`
  still applies — a missed occurrence never fires late.
- **ADR-0001's substitute guardrails re-home from the schema to dispatch
  time.** `MAX_SWITCHES_PER_JOB` and the protected-device deny-list
  can't validate a `switches` field that no longer exists; they move to
  validating the template's own **live-resolved device list**, fetched
  from Catalyst Center at fire time, once an executor exists to do that
  fetch. **Open, not assumed:** whether Catalyst Center's API actually
  exposes a template-to-device association at all, and whether its
  deploy call even needs targets passed separately — don't design this
  from recall; confirm against the real API reference for the version in
  use, same discipline docs/ROADMAP.md already states for the role
  itself.
- **The switch/template overlap buffer (ADR-0003) re-keys from
  `switches` to `(catalyst_center, template_id)`**, since there's no
  per-job switch list to key the buffer on anymore. Whether two
  *different* templates can still collide on a shared underlying switch
  depends on the same template-to-device API question above — left open
  alongside it, not resolved here.
- **ADR-0001's Prime-parity premise is flagged, not re-litigated.**
  ADR-0001's own Consequences section says to revisit explicitly if its
  "parity with Prime's gate-less workflow" premise changes. An indefinite
  recurring push with no approval gate is a materially different risk
  shape than the one-off pushes Prime parity was justified against.
  Whether Prime itself has an equivalent recurring mechanism has not been
  re-confirmed. This is recorded here as an open flag for whoever is
  assigned Owner, not acted on — the tool owner directed recurring jobs
  with no approval gate in the same conversation that raised this
  question, so it is not blocking, but it must not be silently forgotten.

## Alternatives considered

- **Raw `OnCalendar=` string on the schema** — rejected: see Decision
  item 2. Full cadence flexibility isn't worth an operator-typed string
  reaching a root-mediated unit file.
- **Keep `switches` as an optional field** (for some future job shape
  that might need it) — rejected; nothing in this tool's actual template
  model ever uses a separate switch list, so an optional-but-dead field
  would misstate what a job actually is. Removed outright instead of
  deprecated.
- **Abort a live run on `stop`** — raised, not chosen; the tool owner
  picked "let it finish" explicitly. Aborting mid-deploy would also need
  a confirmed Catalyst Center abort/cancel API, which hasn't been
  checked.
- **Require an end date on every recurring job** — raised, not chosen;
  tool owner wants indefinite as the default with `end_date` as an
  opt-in for temporary jobs, not a mandatory bound.

## Still open, deliberately not decided here

- The missed-job sweep's cadence/grace-period and how it enumerates
  "expected occurrences" from a recurrence rule in code — needs the
  executor's own typical deploy+poll duration first (same caveat
  ADR-0002/0003 already carried forward, now also scoped to recurring
  math).
- Whether Catalyst Center's API exposes template→device association and
  supports a deploy call without separately-passed targets (blocks
  re-homing `MAX_SWITCHES_PER_JOB`/the deny-list for real).
- Whether the real deployment host's systemd version renders a non-UTC
  `OnCalendar=` timezone correctly — must be confirmed against the real
  host, not assumed.
- Whether Catalyst Center's template catalog itself versions templates
  (a recurring job's `template_id` could point at content that changes
  between occurrences) — not checked yet.
- The Prime-parity flag above.
