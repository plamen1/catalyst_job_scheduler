# Pipeline: stop

## What it does

Stops a recurring job: writes the closing `stopped` audit event,
removes the job's systemd timer unit, and posts a best-effort Webex
alert. **Never calls Catalyst Center at all** — it reuses the job's
own arm-time `resolved_device`/`template_name` snapshot, the same way
`requester`/`catalyst_center`/`template_id` already work.

## The checkbox picker, no "stop ALL?" prompt (2026-12-25)

`netauto catalyst_job stop` (job id omitted) fetches the active-job
list via `list-jobs`, then shows a plain `questionary.checkbox` — **no
preceding yes/no "Stop ALL N active job(s)?" question.** Mistyping "y"
there would stop every active job; to stop several, mark them
individually in the checkbox (its own "a" select-all key still covers
a genuine stop-everything case, but it is no longer the first,
easiest-to-fat-finger prompt in the flow). An empty checkbox selection
aborts with no changes made.

## Execution flow

![Pipeline: stop - load, audit, teardown, notify, no Catalyst Center call](../images/stop-pipeline-flow.png)

*Source: [`docs/diagrams/generate_diagrams.py`](../diagrams/generate_diagrams.py) (function `draw_stop_pipeline`).*

1. **`sudo -u root helper stop <job_id> [who]`** — `who` is who issued
   THIS stop (optional, [ADR-0018](../adr/0018-who-attribution-and-widened-webex-scope.md)),
   never the job's own arm-time attribution — a different human may
   stop a job than armed it.
2. **`store.load_job(job_id)`** — a nonexistent job id fails clean
   (`error: no such job: '...'`), never a crash.
3. **Append `stopped`** — carries both `requester` (the job's own
   arm-time field) and `stopped_by` (this call), plus the arm-time
   `resolved_device`/`template_name` snapshot. This write alone makes
   the job logically final: `fire`'s own `job_status()` check refuses
   to run it regardless of what happens next.
4. **`unit_install.disable_and_remove_job_timer()`** — **real-usage
   finding (2026-12-24)**: a stopped job's unit previously lingered on
   disk forever; fixed so the timer/service pair is actually removed.
   A `SystemctlError` here still surfaces as an error to the operator
   (the job itself is already safe per step 3, but the unit cleanup
   may need a manual retry).
5. **`webex_notify.send_stopped_alert()`** (best-effort).

## What this does NOT do

- Never calls Catalyst Center — no re-resolve, no confirmation of the
  device's current state. The job is stopped purely as local
  bookkeeping + systemd unit removal.
- Never batches at the helper level — `stop`'s own verb is still one
  job per call underneath; `netauto`'s multi-select checkbox just
  loops it once per job after one shared confirmation.
