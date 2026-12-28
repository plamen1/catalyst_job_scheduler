# Pipeline: stop

## Purpose

Turns off a running job for good — records that it was stopped,
switches off its schedule, and notifies that it happened. It never
touches the device itself.

## Scope

- Covers stopping a job only. It never contacts the device system to
  re-check or change anything there — it only acts on this tool's own
  record of the job and its own schedule.
- Once a job is stopped, it is stopped for good — there's no "pause
  and resume later." A new job would need to be armed again if the
  same schedule is needed in the future (see [arm](arm.md)).
- An operator can stop more than one job in the same pass, by picking
  each one individually from a list — there's no single "stop
  everything" shortcut question asked by default, specifically to
  avoid one mistyped answer turning off every running job at once.

## Operation

![Pipeline: stop - load, audit, teardown, notify, no device-system call](../images/stop-pipeline-flow.png)

*Source: [`docs/diagrams/generate_diagrams.py`](../diagrams/generate_diagrams.py) (function `draw_stop_pipeline`).*

1. The operator picks which job(s) to stop from a list of currently
   running jobs.
2. For each one picked: if the job doesn't actually exist (already
   stopped, wrong id), this fails cleanly with a clear message — it
   never crashes.
3. Records that the job has been stopped, noting who stopped it (which
   may be a different person than who originally armed it) — this
   record alone is enough to make the job final; nothing later will
   run it again, even if a later step below somehow fails.
4. Switches off the job's own schedule, deletes its underlying systemd
   unit files from disk (not just disables them), then tells systemd
   to forget the job completely — otherwise systemd would keep
   reporting it as present-but-not-found instead of simply gone.
   Nothing is left behind for this job on the system it ran on.
5. Sends a notification that the job was stopped.

## Execution

Run interactively, by a network engineer, through this tool's own
command-line interface. Recording the stop and switching off the
schedule run with elevated, system-level access, the same boundary
[arm](arm.md#execution) uses.

## End states

| Outcome | What you'd actually see | What it means |
|---|---|---|
| Stopped | A record is created, the job's schedule is switched off, and a confirmation alert is sent | Normal, successful outcome |
| No such job | A clear error, no record created | The job id given doesn't match a currently known job (already stopped, or never existed) |
| Schedule cleanup didn't fully complete | An error shown to the operator, even though the job is already recorded as stopped | The job itself is already safely stopped and will not run again regardless — but its leftover schedule entry on the system may need a manual follow-up to fully clean up |

---

### Technical references

[ADR-0018](../adr/0018-who-attribution-and-widened-webex-scope.md)
(who-stopped-it attribution).
