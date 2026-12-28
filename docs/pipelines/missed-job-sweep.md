# Pipeline: missed-job sweep

## Purpose

Catches any scheduled run that the fire pipeline's own per-job timer
never actually attempted at all — for example because the system was
down, or the job's own schedule was never installed — and raises
exactly one alert for it, so a run that silently never happened
doesn't go unnoticed.

## Scope

- Covers detection and a single alert only. Scoping decision
  (2026-12-25): this is the entire scope of this check, not a
  placeholder for more — it never takes any further action on a
  missed job (no retry, no automatically stopping it, no running it
  late).
- Does not duplicate [fire](fire.md)'s own "missed" record for a
  late-but-still-attempted run — it only catches a run that was never
  attempted at all.
- Never re-alerts for the same missed run twice, even if the alert
  itself failed to send the first time.

## Operation

![Pipeline: missed-job sweep - watermark, per-job clamp, expected-occurrence check, alert, save](../images/sweep-pipeline-flow.png)

*Source: [`docs/diagrams/generate_diagrams.py`](../diagrams/generate_diagrams.py) (function `draw_sweep_pipeline`).*

1. Runs on a fixed, frequent schedule (every 5 minutes), independent of
   any individual job's own timer.
2. Picks up from where it last left off, and only looks as far forward
   as a scheduled run would reasonably be expected to have already
   been attempted — allowing a little slack for a run that's only
   slightly late, since that's still normal.
3. For each job, only considers the window of time the job was
   actually turned on for — a job can never have "missed" a run from
   before it existed or after it was stopped.
4. For each run expected in that window, checks whether anything at
   all was recorded for it. If something was — success, failure, or an
   intentional skip — that run is already accounted for and is left
   alone.
5. For any run with nothing recorded at all, sends one alert and
   records that this run was missed, so it is never flagged again
   later — even if the alert itself failed to go out.
6. Moves its own "checked up to here" marker forward, even if some
   individual job's check failed along the way — one job's problem
   doesn't stop every other job from being checked this same pass.

## Execution

Runs automatically on a fixed schedule, under this tool's own
dedicated service identity — no person runs this step, and no
individual job's own schedule controls when this check runs.

## End states

| Outcome | What you'd actually see | What it means |
|---|---|---|
| Nothing (most runs) | No alert | Normal — every expected run for every job had something already recorded for it |
| Missed-run alert | One alert naming the job and the run that was never attempted | A scheduled run for that job never happened at all — the system may have been down, or the job's own schedule was never actually turned on. Needs a person to look into why; this run will not be made up automatically. |

---

### Technical references

[ADR-0015](../adr/0015-missed-job-sweep-and-webex-only-notifier.md)
(this check's own design), [ADR-0002](../adr/0002-no-catchup-firing-on-missed-window.md)
(the late-start guard it complements).
