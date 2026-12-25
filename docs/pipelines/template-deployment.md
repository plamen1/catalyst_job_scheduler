# Pipeline: the full API-call walkthrough, start to finish

Raised 2026-12-08 as its own tracked ROADMAP item: not just an
architecture diagram, but every real Catalyst Center API call this
tool makes across **both halves** of the flow — what's **pulled**,
what's **presented**, and what's **applied** — and a clear statement
that `arm` and `fire` produce two **different** outcomes (a job being
registered for future execution vs. the CLI template actually being
pushed to a device), not one flow with a pause in the middle.

This doc is the API-call inventory; see
[`docs/pipelines/arm.md`](arm.md) and [`docs/pipelines/fire.md`](fire.md)
for the full control-flow diagrams (branches, guardrails, audit
writes) each half belongs to.

## Arm-time half — registers the job, no device push yet

**Outcome: a job is registered for future execution.** No CLI content
is ever pushed to a device during `arm`.

| Step | Call | Pulled | Presented | Applied |
|---|---|---|---|---|
| 1 | `netauto`'s `preview` (via `run_capture()`, [ADR-0020](../adr/0020-preview-resolves-target-device-arm-shows-it-before-confirming.md)) | `POST auth/token`; `GET template/{id}` (tags); `GET tag/{id}/member` (devices); `PUT template/preview` (`cliPreview`, side-effect-free per Cisco's docs) | `"This will target device: X (template)"`, folded into the confirmation prompt's own text | Nothing — this call is entirely read-only |
| 2 | `_handle_arm`'s own `resolve_target_device()` ([ADR-0011](../adr/0011-template-tag-required-single-device-hardcode.md)) | Same auth/template/tag/member GETs as step 1, run again server-side (the real guarantee; step 1 is client-side/display-only) | — | Nothing yet — a rejection here still creates no job |
| 3 | `store.create_job()` | — | — | `var/jobs/<job_id>.json` written; `armed` audit event appended (local disk only, no Catalyst Center write) |
| 4 | `unit_install.write_job_units()` + `enable_job_timer()` | — | — | `.timer`/`.service` written under `/etc/systemd/system`; `systemctl enable --now` |

## Fire-time half — the real device push

**Outcome: the CLI template is actually deployed to the resolved
device**, and the job's own timer stays installed for its next
occurrence.

| Step | Call | Pulled | Presented | Applied |
|---|---|---|---|---|
| 1 | `resolve_target_device()`, again | Same auth/template/tag/member GETs as arm time — re-resolved fresh, not reused from the job's stored snapshot (the device's real-time state may have changed since `arm`) | — | Nothing yet — a rejection writes `rejected`, never pushes |
| 2 | `_resolve_template_params()` | `GET template/{id}` (template name, reused from the same response resolve_target_device already fetched) | — | Builds the 4 real CC template variables (`automation_vm`, `template`, `username`, `time`) that render into the device's own running-config |
| 3 | `POST template/deploy` | — | — | **The real push** — `forcePushTemplate=true`, `targetInfo` keyed off the resolved device's `instanceUuid`, with the 4 params from step 2. Returns a free-text `deploymentId` string with the real UUID embedded at the end (Cisco's own typo, `"...Deployemnt Id: <uuid>"`, preserved verbatim) |
| 4 | `GET template/deploy/status/{deployment_id}`, polled | Deployment status, every 2s up to 30 attempts | — | Nothing — read-only; only an explicit `SUCCESS`/`FAILURE` terminal value is trusted ([ADR-0013](../adr/0013-deploy-post-and-poll-real-shape.md)) |
| 5 | Audit + notify | — | `completed`/`failed`/`rejected`/`credential_invalid` written to `audit_log.jsonl` + forwarded to syslog; Webex alert posted (best-effort, `notify_actions`-gated) | — |

## The two outcomes, stated explicitly

- **`arm`** → a job is registered (a `var/jobs/*.json` file + an
  installed, enabled systemd timer). No device has been touched.
- **`fire`** → the template is deployed to the one resolved device,
  confirmed to a terminal state. The job's own timer remains installed
  for its next scheduled occurrence (recurring, not one-shot —
  [ADR-0005](../adr/0005-recurring-only-v1-defer-one-shot-and-run-now.md)).

Conflating these two is the one mistake this doc exists to prevent —
an operator watching `arm` succeed has **not** watched anything push
to a device yet; that only happens at the job's first scheduled
occurrence, with no supervised dry run in between (v1 has no "run now",
[ADR-0005](../adr/0005-recurring-only-v1-defer-one-shot-and-run-now.md)).
