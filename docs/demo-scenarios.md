# Demo Script: walking the team through catalyst_job_scheduler

A presenter's script, not a test plan. Target a lab/testing Catalyst
Center instance and template throughout — nothing here should touch a
real production device unintentionally.

**Confirmed end-to-end against the real host, 2026-12-24/25**: the
full arm → stop cycle, `list-jobs`, and `preview`'s resolved-device
confirmation have all been run for real (see `docs/ROADMAP.md`'s
dated entries). The missed-job sweep and `refresh-registry` are real
code with a passing test suite; their own real-host confirmation is
not being pursued as a tracked blocker (see
[`docs/pipelines/missed-job-sweep.md`](pipelines/missed-job-sweep.md)).

## Part 1 — Arming a job, the "never confirm blind" flow

```
netauto catalyst_job arm --justification "team walkthrough"
```

Narrate the interactive picker as it runs: Catalyst Center selection →
template selection → `_resolve_catalyst_job_target()` immediately
resolves the real device and prints **"This will target device: X
(template)"** *before* any schedule question is even asked
([ADR-0020](adr/0020-preview-resolves-target-device-arm-shows-it-before-confirming.md)) →
frequency/time/timezone prompts → the final confirmation itself names
the real device: `"Arm template 'X' on device 'Y' (dc) to run daily at
..., indefinitely until stopped?"`.

Point out: this is deliberately the same "resolve, show, then confirm"
shape `aws_prefix_update`'s own `sync`/`rollback` already use (doc 01
§1.3) — an operator confirming an indefinite recurring job should
never do so blind.

## Part 2 — `list-jobs`, active-only by default

```
netauto catalyst_job list-jobs
netauto catalyst_job list-jobs --all
```

Narrate: the first call shows only `active` jobs (tool-owner finding,
2026-12-24 — a stopped/expired job accumulating in this list forever
would only get noisier; its full history already lives in
`audit_log.jsonl` regardless). `--all` shows every job regardless of
status. Point out the resolved device, template name, and
human-readable schedule (`"daily at 14:30 America/New_York"`, not the
raw `OnCalendar=` string) on each row.

## Part 3 — Stopping jobs, no "stop ALL?" trap

```
netauto catalyst_job stop
```

Narrate the checkbox picker that appears — **deliberately no preceding
"Stop ALL N active jobs?" yes/no question** (2026-12-25 — a mistyped
"y" there would have stopped every active job). Mark one or more jobs
individually; one shared confirmation, then each selected job is
stopped in its own call underneath. Show that the stopped job's unit
is actually removed from `systemctl list-timers` afterward (2026-12-24
fix — it previously lingered).

## Part 4 — The guardrails, live

One command per guardrail, each deliberately triggering the rejection:

1. **No/ambiguous template tag** ([ADR-0011](adr/0011-template-tag-required-single-device-hardcode.md)) —
   `netauto catalyst_job arm` against a template with no tag, or more
   than one; show the clean rejection before any schedule prompt even
   appears.
2. **Zero or multiple online devices** — a template whose tag resolves
   to no `Reachable` device, or more than one; show the named guard
   (`zero_online_devices`/`multiple_target_devices`) in the error text.
3. **Invalid schedule** — an out-of-range day-of-month, or a monthly
   recurrence missing `day_of_month`; show the pydantic validation
   rejection, no job created.
4. **A deploy that never confirms** ([ADR-0013](adr/0013-deploy-post-and-poll-real-shape.md)) —
   narrate (no need to simulate live) that a `POST deploy` returning
   200 is never trusted alone; `fire` polls `status` to an explicit
   terminal value before writing `completed`.

Point at [`docs/pipelines/guardrails.md`](pipelines/guardrails.md)
alongside this part for the full summary table, and
[ADR-0021](adr/0021-no-deny-list-snapshot-rollback-or-negative-molecule-scenario.md)
for why there is no protected-device deny-list, pre-change snapshot,
or automated rollback to demo — none of the three exist, by design.

## Part 5 — Operational details worth a mention, not a full run

- `audit_log.jsonl` — the authoritative record of every `armed`/
  `fired`/`stopped`/`missed`/`completed`/`failed`/`rejected`/
  `credential_invalid`/`configuration_error` event, forwarded to syslog
  (RFC 5424/UDP, doc 13) alongside every write.
- The missed-job sweep (`catalyst-job-missed-sweep.timer`, every 5
  minutes) — mention it sends exactly one Webex alert per missed
  occurrence and takes no other action; see
  [`docs/pipelines/missed-job-sweep.md`](pipelines/missed-job-sweep.md).
- `refresh-registry` (daily, root) — refreshes
  `config/catalyst_centers.json` from NetBox; mention "adopt-and-notify",
  not "hold until accepted" — a changed instance `base_url` applies
  immediately.
- No "run now"/one-shot verb exists — v1 is recurring-only
  ([ADR-0005](adr/0005-recurring-only-v1-defer-one-shot-and-run-now.md)).
  A job's first real device push is its first scheduled occurrence,
  with no supervised dry run beforehand.
