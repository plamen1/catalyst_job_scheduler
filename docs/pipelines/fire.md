# Pipeline: fire (+ the late-start guard, + post-and-poll completion)

## What it does

The unattended, per-occurrence path. Each armed job installs its own
`catalyst-job-<job_id>.timer`/`.service` pair; the timer fires the
service at every `OnCalendar=` occurrence, which runs this tool's
helper directly as `gnoc-service`, **no `sudo` anywhere in this
chain** (ADR-0008 retired the one reason `fire` ever needed root).
Every outcome — `missed`, `already_claimed`, `credential_invalid`,
`rejected`, `failed`, or `completed` — writes one audit event and (for
every outcome except the two non-events) one best-effort Webex
message.

## Execution flow

![Pipeline: fire - status check, late-start guard, claim, deploy, poll, outcome](../images/fire-pipeline-flow.png)

*Source: [`docs/diagrams/generate_diagrams.py`](../diagrams/generate_diagrams.py) (function `draw_fire_pipeline`).*

### Status check

`store.job_status()` — if the job is `stopped`/`expired`, return
`skipped`, write **no** audit event at all. This race is possible
(`stop` removing the timer unit and this tick firing anyway) but
deliberately writes nothing, since nothing actually happened and
`missed` would wrongly imply a legitimate occurrence was skipped.

### Off-interval-week check ([ADR-0022](../adr/0022-weekly-recurrence-interval.md))

Checked before the late-start guard, for a `weekly` recurrence with
`interval` set ("every N weeks") only. The interval is never encoded
into `OnCalendar=` itself (systemd still wakes this path every matching
weekday, every week — ADR-0022's own Decision 1), so
`scheduling.calendar.is_off_interval_week(now)` tells a real occurrence
apart from a wake that landed on the right weekday but a week the
interval excludes. If `True`: return `skipped`/`off_interval_week`,
write **no** audit event, send **no** alert — day-based, not
tolerance-based, so a *late* wake on an off week still reads as "off
week" rather than falling through to the late-start guard below and
being wrongly recorded as a missed real occurrence.

### Late-start guard ([ADR-0002](../adr/0002-no-catchup-firing-on-missed-window.md))

`scheduling.calendar.resolve_occurrence(now, FIRE_TOLERANCE=5min)` —
which expected occurrence, if any, does firing right now actually
correspond to? If none (the host was down, systemd itself was
unhealthy, etc. — running meaningfully late), write `missed`
**unkeyed** (no `occurrence_time` — there is no occurrence to key
against) and refuse to run. **Never fires late as a catch-up run.**

### Claim ([ADR-0003](../adr/0003-initial-job-account-and-ha-scoping.md))

`claims.claim_occurrence(job_id, occurrence_key)` — the real
`(job_id, occurrence_time)` mutex, `os.open(O_CREAT|O_EXCL)`, atomic.
If something already claimed this exact occurrence, return
`already_claimed`, write nothing a second time.

### Fired, then deploy

Write `fired` (occurrence_time, `fired_by=gnoc-service`), then
`cc_client.deploy()`:

1. `resolve_target_device()` again — the real, final guarantee (same
   four guards as `arm`'s own check, [ADR-0011](../adr/0011-template-tag-required-single-device-hardcode.md)).
2. Auth (fresh bearer token, never cached), template-params GET
   (the 4 real CC template variables, [ADR-0013](../adr/0013-deploy-post-and-poll-real-shape.md)),
   `POST deploy` (`forcePushTemplate=true`, `targetInfo` keyed off
   `instanceUuid`).

### Confirm completion, never trust a 200 alone ([ADR-0013](../adr/0013-deploy-post-and-poll-real-shape.md))

`_poll_deployment_status()` — `GET status` every 2 seconds, up to 30
attempts (60s budget), until an explicit `SUCCESS`/`FAILURE` terminal
value appears. The one real deploy this was built from completed in 4
seconds; this budget is **untested against a genuinely slow or hung
deploy.**

### Outcome (one of five)

| Outcome | Cause | Audit action | Retried? |
|---|---|---|---|
| `credential_invalid` | `CatalystCenterAuthRejected` (master credential rejected) | `credential_invalid` | Never ([ADR-0006](../adr/0006-authentication-architecture-master-credential-and-helper-mediated-access.md) item 8) |
| `rejected` | `TargetResolutionRejected` (known guard, `guard` field names which) | `rejected` | Never — needs a human fix |
| `failed` (exception) | Any other exception — bad credential decrypt, malformed TLS policy, connection error, or a genuine bug | `failed` | Never |
| `failed` (non-SUCCESS terminal) | Poll reached `FAILURE`, or budget ran out before any terminal value | `failed` | Never |
| `completed` | Confirmed `SUCCESS`, `deployment_id` recorded | `completed` | n/a |

A bare `except Exception` is used **only** at the top level of this
outcome check, deliberately — `fired` has already been written by this
point; letting anything else escape unhandled would leave the audit
trail with no closing event at all, exactly what ADR-0002 exists to
prevent.

## Known limitations

- Poll budget (60s total) untested against a genuinely slow or hung
  deploy — revisit once real timing data from more than one real
  deploy exists.
- The late-start guard's own `missed` write is **not** the missed-job
  sweep's alert path — see
  [`docs/pipelines/missed-job-sweep.md`](missed-job-sweep.md); only the
  sweep's own keyed write triggers a Webex alert.

## What this does NOT do

- Never retries a failed deploy, a rejected credential, or a rejected
  target on its own — every failure outcome above is terminal for that
  occurrence; the next scheduled occurrence fires independently.
- Never fires a catch-up run for a missed occurrence ([ADR-0002](../adr/0002-no-catchup-firing-on-missed-window.md)).
