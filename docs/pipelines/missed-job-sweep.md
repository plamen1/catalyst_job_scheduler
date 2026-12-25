# Pipeline: missed-job sweep (ADR-0015) — alert only

## What it does

Every 5 minutes, `catalyst-job-missed-sweep.timer` runs `_handle_sweep`
as `gnoc-service`, no `sudo`. For every job this tool knows about, it
finds any expected occurrence with **no matching audit outcome at
all** (the VM was down, the timer unit was never installed, a stale/
rotated master credential, etc.) and alerts exactly once via Webex,
then writes its own **keyed** `missed` record (`occurrence_time` set)
so the same gap is never re-alerted on a later tick.

**2026-12-25, tool-owner scoping call: this is the entire scope of
this pipeline, not a placeholder for more.** The sweep never acts
against a missed job beyond sending this one Webex message — no retry,
no auto-stop, no catch-up fire ([ADR-0002](../adr/0002-no-catchup-firing-on-missed-window.md)
unchanged). Real-host confirmation of this verb is not being pursued
as a tracked ROADMAP blocker, because there is no further remediation
behavior whose real-host mechanics would need separate verification —
only the one alert call, which the same Webex plumbing `arm`/`stop`/
`fire` already exercise.

## Execution flow

![Pipeline: missed-job sweep - watermark, per-job clamp, expected-occurrence check, alert, save](../images/sweep-pipeline-flow.png)

*Source: [`docs/diagrams/generate_diagrams.py`](../diagrams/generate_diagrams.py) (function `draw_sweep_pipeline`).*

### Watermark

`watermark.load_watermark()` — `window_start` is the last point this
tool swept up to. `window_end = now - SWEEP_GRACE_PERIOD`
(`FIRE_TOLERANCE` (5min) + a 5-minute buffer for the sweep's own
cadence to actually observe the outcome before alerting on it) — an
occurrence can legitimately still fire up to `FIRE_TOLERANCE` late, so
the sweep must wait at least that long.

### Per-job clamp

For every job, clamp the window to
`[max(window_start, armed_at), min(window_end, stopped_at/expired_at)]`
— a job can never have missed an occurrence that fell before it was
even armed, or after it was stopped/expired. One `try`/`except` per
job: a corrupt job file or an unparseable audit timestamp never takes
down any other job's own check this same tick.

### Expected-occurrence check

`scheduling.calendar.expected_occurrences()` — the same rule `fire`'s
own late-start guard uses, so the two paths can never disagree on what
"the same occurrence" means. For each expected occurrence already not
present in `audit_log.occurrence_times_with_outcome()`: alert, then
write `missed` (keyed) — **regardless of whether the alert itself
succeeded.** Dedup must hold even when Webex is down; a failed alert
surfaces in the returned `errors[]` list, never retried.

### Watermark save

`watermark.save_watermark(window_end)` — advances even on a
partial-error tick (one job's failure doesn't block every other job's
progress from being recorded).

## What this does NOT do

- No remediation action of any kind beyond the one Webex message — no
  retry, no auto-stop, no catch-up fire.
- Never re-alerts an occurrence once `missed` has been written for its
  `occurrence_key`, even if the underlying Webex post itself failed.
- Does not detect a job whose generated timer unit was never installed
  at all in the first place (a day-one `arm` bug, since fixed,
  2026-12-24) any differently than a VM outage — both show up as "no
  matching audit outcome," which is exactly the condition this sweep
  is built to catch, by design.
