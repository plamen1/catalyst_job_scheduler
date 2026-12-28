# Pipeline: fire

## Purpose

Fires a scheduled job's actual device change at the moment it's due,
confirms the change really completed before telling anyone it worked,
and records exactly what happened for every real outcome — success,
failure, or a clean reason nothing happened at all.

## Scope

- Covers only the single moment a job's own timer wakes up and this
  step decides whether to push to the device.
- Does not cover how a job gets created — see [arm](arm.md) — or
  stopped — see [stop](stop.md).
- Never retries a failed push on its own. Every failure below is final
  for that one scheduled run; the job's next scheduled occurrence runs
  independently.
- Never runs late as a "catch-up" for a time it missed. A run that
  comes in too late is recorded as missed, not carried out anyway.
- Never changes the schedule itself (which weeks/days a job runs) — it
  only decides, at each wake-up, whether *this* wake-up is a real
  occurrence.

## Operation

![Pipeline: fire - status check, late-start guard, claim, deploy, poll, outcome](../images/fire-pipeline-flow.png)

*Source: [`docs/diagrams/generate_diagrams.py`](../diagrams/generate_diagrams.py) (function `draw_fire_pipeline`).*

1. Check whether the job is still active. If it's already been stopped
   or has expired, nothing happens at all — no alert, no record —
   since nothing was actually missed.
2. For a job that only runs every 2nd, 3rd, or further week (not every
   single week): check whether this particular week is actually one of
   the scheduled ones. If it isn't, nothing happens — no alert, no
   record. This is expected, normal behavior for that kind of job, not
   a missed run.
3. Check whether this wake-up lines up with a real scheduled time,
   allowing a few minutes of normal slack. If the system was down, or
   otherwise came back too late, record this as missed and stop here —
   it is never run late as a catch-up.
4. Make sure nothing else already handled this exact scheduled run (a
   safety net against the same run being triggered twice). If
   something else already claimed it, stop here with nothing further
   recorded.
5. Record that the job has started, then re-confirm the target device
   one more time, right before pushing anything — the same check made
   when the job was first armed, repeated here as the final guarantee
   before anything is actually sent.
6. Push the configured change to the device.
7. Wait for, and read, the device's own report of what happened — a
   push being accepted is not the same as it having actually
   completed, so this step doesn't report success until the device
   confirms it.
8. Record the final outcome and send a notification for it (see End
   states below).

## Execution

Runs unattended, automatically, the moment each job's own scheduled
time arrives — no person runs this step. It executes under this
tool's own dedicated service identity, separate from any individual
operator's own login, and does not use elevated/administrator access
to do so.

## End states

| Outcome | What you'd actually see | What it means |
|---|---|---|
| Skipped — already stopped | Nothing: no alert, no record | Normal. The job was already turned off before this run was due. |
| Skipped — off-interval week | Nothing: no alert, no record | Normal for a biweekly/less-often job. This week wasn't one of the scheduled ones. |
| Missed | A "missed" record in the job's history; no alert from this step (a separate, periodic check raises the actual alert for this — see [missed-job sweep](missed-job-sweep.md)) | The system was down or came back too late to run on time. It does not run late to catch up. |
| Already claimed | Nothing further recorded | Something else already handled this exact scheduled run. This is the safety net working as intended, not an error. |
| Credential rejected | An alert and a record saying the stored login was rejected | The login this tool uses to reach the device system was rejected outright. Needs the owning team to fix the credential — a retry alone will not succeed. |
| Rejected — target device | An alert naming which check failed | The device this job targets could not be resolved to exactly one reachable device at push time. Needs a person to check the device/tag setup. |
| Failed | An alert saying the push failed | The push was attempted but did not complete successfully, or could not be confirmed within the time this step waits. Needs investigation. |
| Completed | An alert saying the push succeeded | The change was pushed and confirmed on the device. Normal, successful outcome. |

---

### Technical references

For the exact mechanics behind each check above: [ADR-0002](../adr/0002-no-catchup-firing-on-missed-window.md)
(late-start guard), [ADR-0003](../adr/0003-initial-job-account-and-ha-scoping.md)
(claim mutex, service identity), [ADR-0006](../adr/0006-authentication-architecture-master-credential-and-helper-mediated-access.md)
(credential rejection), [ADR-0008](../adr/0008-vault-backed-credentials-and-privilege-split-execution.md)
(why this step needs no elevated access), [ADR-0011](../adr/0011-template-tag-required-single-device-hardcode.md)
(target device resolution), [ADR-0013](../adr/0013-deploy-post-and-poll-real-shape.md)
(push confirmation), [ADR-0022](../adr/0022-weekly-recurrence-interval.md)
(every-N-weeks interval).
