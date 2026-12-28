# Pipeline: arm

## Purpose

Creates a new recurring job — checks the request is valid, confirms
with the operator which real device it will target before anything is
created, then installs and switches on the job's own schedule so it
runs unattended from then on.

## Scope

- Covers creating a new recurring job only. There is no separate "run
  once" or "schedule a single occurrence" option — every job created
  here repeats on its own schedule until it's stopped (see
  [stop](stop.md)).
- Does not push anything to a device itself. Arming a job only
  registers it and starts its schedule; the first real device push
  happens at the job's first scheduled occurrence (see
  [fire](fire.md)).
- Does not retry on its own if the request is rejected — a rejected
  request creates nothing; the operator re-runs the request after
  fixing the problem.
- A device's real state can occasionally change in the brief gap
  between the preview shown to the operator and the final check made
  right before creating the job. This is expected and accepted — the
  final check always decides, and the operator would simply see a
  rejection if that happens.

## Operation

![Pipeline: arm - resolve target device, confirm, validate, guardrail, create job, enable timer, notify](../images/arm-pipeline-flow.png)

*Source: [`docs/diagrams/generate_diagrams.py`](../diagrams/generate_diagrams.py) (function `draw_arm_pipeline`).*

1. The operator starts the arm request, either filling in all the
   details up front or being prompted for each one (device template,
   schedule, time, time zone, etc.).
2. Before asking the operator to confirm anything, the tool resolves
   which real device this will target and shows that device's name as
   part of the confirmation question — so an operator never confirms
   "blind."
3. If the operator declines, or doesn't confirm, nothing is created
   and nothing happens.
4. If confirmed, the request is handed off and checked line by line
   against the same rules used to show the preview — a stricter, final
   check, not just a repeat of the display.
5. The target device is resolved a second time, independently, as the
   real, final guarantee of which device this job will act on. If this
   fails (for example, because the device went offline in the
   meantime), nothing is created.
6. The job's own record is written down, including which device it
   targets, so anyone looking the job up later sees this without
   needing another live lookup.
7. The job's own recurring schedule is installed and switched on.
8. A notification is sent that the job has been armed — only once the
   schedule above is actually live, not before.

## Execution

Run interactively, by a network engineer, through this tool's own
command-line interface. The final steps (writing the job and starting
its schedule) run with elevated, system-level access, since turning a
schedule on is a system-level change — the engineer's own regular
account is recorded as who requested it, separately from the elevated
access used to carry it out.

## End states

| Outcome | What you'd actually see | What it means |
|---|---|---|
| Declined / not confirmed | The request exits; nothing created | Normal — the operator chose not to proceed, or confirmation was never given |
| Rejected — target device | A clean error naming which check failed, before any confirmation is asked | The template/tag/device combination doesn't resolve to exactly one reachable device; nothing created; needs a person to fix the device/tag setup |
| Rejected — invalid request | A clean error describing what's wrong with the request | The schedule/details given don't pass validation (for example, a required field missing); nothing created |
| Armed | A record is created, the job's schedule is live, and a confirmation alert is sent | Normal, successful outcome — the job now runs automatically on its own schedule until stopped |

---

### Technical references

[ADR-0020](../adr/0020-preview-resolves-target-device-arm-shows-it-before-confirming.md)
(preview-before-confirm), [ADR-0003](../adr/0003-initial-job-account-and-ha-scoping.md)
(privilege boundary), [ADR-0011](../adr/0011-template-tag-required-single-device-hardcode.md)
(target device resolution guards), [ADR-0005](../adr/0005-recurring-only-v1-defer-one-shot-and-run-now.md)
(recurring-only v1), [ADR-0007](../adr/0007-catalyst-center-instance-registry-and-per-instance-credentials.md)
(resolved device captured for later reads).
