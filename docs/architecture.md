# Architecture Overview

> See [`ROADMAP.md`](ROADMAP.md) for maturity status against
> [automation-design doc 10](https://github.com/plamen1/automation-design/blob/main/docs/10-implementation-roadmap.md) —
> every milestone (M1–M7) has real code; T1 is blocked on real-host
> confirmation of a few remaining items (see ROADMAP's T1 checklist),
> not on this document, which is now written.

## What this tool is

A `netauto`-wrapped scheduler that arms a recurring job — a Catalyst
Center CLI template, run against one tag-resolved device, on a
daily/weekly/monthly cadence — and fires it unattended via systemd,
indefinitely, until an operator stops it. There is **no Ansible role
anywhere in this tool** ([ADR-0003](adr/0003-initial-job-account-and-ha-scoping.md)/
[ADR-0006](adr/0006-authentication-architecture-master-credential-and-helper-mediated-access.md) —
`netauto`'s own `Domain(kind="python_helper")`, not the Ansible-role
kind every other tool in this family uses) — doc 11 §11.3's generic
"roles" layer doesn't apply here; this document's own structure
reflects that.

**Four independent trigger paths feed one dispatch/guardrail/device/
feedback spine, not four separate tools.** A human via `netauto`
(list/preview/arm/stop/status), the fire-time systemd timer (one per
armed job), the missed-job sweep timer (every 5 minutes), and the
registry-refresh timer (daily) all end up at the same
`helper/dispatch.py` fixed verb allowlist, through the same guardrail
chain, against the same device.

![System architecture: four independent trigger paths (human via netauto, per-job fire timer, missed-sweep timer, registry-refresh timer) feeding one dispatch/guardrail/device/feedback spine](images/architecture-overview.png)

*Source: [`docs/diagrams/generate_diagrams.py`](diagrams/generate_diagrams.py) (function `draw_architecture`) — re-run `python docs/diagrams/generate_diagrams.py` after editing it to regenerate every PNG under `docs/images/`.*

## The four trigger paths, top to bottom

1. **Human via `netauto`** — `netauto catalyst_job {list-catalyst-centers,
   list-templates,preview,arm,stop,status,list-jobs}`.
   `netauto_bridge/translate.py` (pure reshaping, no I/O) turns
   `netauto`'s uniform `<action> --env <name> --request '<json>'` call
   into this helper's own argv shape; only `arm`/`stop` re-escalate
   through `sudo` (ADR-0003's privilege boundary — writing/removing a
   systemd unit needs root). Every other verb runs directly as
   `netauto-svc`, no `sudo` in its chain at all (ADR-0008).
   `fire` is **deliberately excluded** from `netauto`'s own
   `action_tags` (README's M6 note) — reachable only through its own
   systemd unit's direct call, since offering it through `netauto`
   would offer something that can never actually succeed that way.
2. **`catalyst-job-<job_id>.timer`** — one per armed job, installed by
   `arm` itself (`scheduling/units.py`'s fixed template). Fires its own
   `.service`, which runs directly as `gnoc-service`, no `sudo` at all
   (ADR-0008 retired the one reason `fire` ever needed root).
3. **`catalyst-job-missed-sweep.timer`** — every 5 minutes, `gnoc-service`,
   no sudo. Alert-only (ADR-0015) — see
   [`docs/pipelines/missed-job-sweep.md`](pipelines/missed-job-sweep.md).
4. **`catalyst-job-registry-refresh.timer`** — daily, root, no sudo
   needed (already root). See
   [`docs/pipelines/refresh-registry.md`](pipelines/refresh-registry.md).

## The spine every path converges on

1. **`helper/cli.py`** — `parse_argv()` + `build_context()`.
   Attribution: `$SUDO_USER` for `arm`/`stop` (the two verbs that
   actually went through `sudo`), the real OS user otherwise — never
   "nobody" (ADR-0006 item 7, ADR-0008).
2. **`helper/dispatch.py`** — the fixed `ALLOWED_VERBS` allowlist
   (ADR-0006 Decision item 5): `arm | stop | fire | list-jobs |
   list-templates | preview | status | refresh-registry | sweep`. No
   generic "make an arbitrary call" passthrough exists anywhere in this
   tool.
3. **Guardrails** (own diagram/table:
   [`docs/pipelines/guardrails.md`](pipelines/guardrails.md)) — pydantic
   `JobRequest` validation, `cc_registry`'s instance-must-exist check
   ([ADR-0007](adr/0007-catalyst-center-instance-registry-and-per-instance-credentials.md)),
   and `cc_client.resolve_target_device()`'s tag-to-single-device
   resolution ([ADR-0011](adr/0011-template-tag-required-single-device-hardcode.md)) —
   run at `arm` time (validate, reject early) and again at `fire`/`deploy`
   time (the real target).
4. **`helper/cc_client.py`** — `RequestsCatalystCenterClient`, the one
   and only Catalyst Center HTTP caller in this tool (deliberately
   plain `requests`, not the `cisco.catalystcenter` Ansible collection —
   see [ADR-0006's own M4 note](adr/0010-m4-catalyst-center-http-client.md)).
   Mints a fresh bearer token per call, never caches one across
   invocations (this process is one-shot per invocation).
5. **The device** — the one, tag-resolved, `Reachable` switch
   (`targetInfo`, `forcePushTemplate=true`,
   [ADR-0013](adr/0013-deploy-post-and-poll-real-shape.md)).
6. **Feedback loop** — every verb writes to `jobstore/audit_log.py`'s
   `audit_log.jsonl` (the authoritative record), forwards the same line
   to syslog (RFC 5424/UDP, doc 13, best-effort), and — for the
   subset of actions `config/webex_notify.yml`'s `notify_actions`
   lists — posts a Webex message via `helper/webex_notify.py`, in the
   headline+bullets shape automation-design doc 17/[ADR-0007](adr/0007-catalyst-center-instance-registry-and-per-instance-credentials.md)
   standardizes. A guardrail rejection at `arm` time never reaches this
   far (no side effect at all, by design); a guardrail rejection at
   `fire` time (`TargetResolutionRejected`) does reach it, as the
   `rejected` audit action.

## Pipeline documentation

| Pipeline | Doc | Diagram |
|---|---|---|
| `arm` — create a recurring job, confirm the real resolved device first | [`docs/pipelines/arm.md`](pipelines/arm.md) | Resolve → confirm → validate → guardrail → create → enable timer → notify |
| `fire` (+ ADR-0002 late-start guard, ADR-0013 post-and-poll, ADR-0022 interval) | [`docs/pipelines/fire.md`](pipelines/fire.md) | Status check → off-interval-week check → occurrence resolve → claim → deploy → poll → outcome |
| `stop` — audit + unit teardown, no Catalyst Center call | [`docs/pipelines/stop.md`](pipelines/stop.md) | Load → audit → teardown → notify |
| `refresh-registry` (ADR-0009) | [`docs/pipelines/refresh-registry.md`](pipelines/refresh-registry.md) | Fetch → diff → overwrite |
| Missed-job sweep (ADR-0015) — alert only, no remediation action | [`docs/pipelines/missed-job-sweep.md`](pipelines/missed-job-sweep.md) | Watermark → per-job clamp → expected-occurrence check → alert → save |
| Every guardrail, in one place | [`docs/pipelines/guardrails.md`](pipelines/guardrails.md) | Summary table: what fires, when, fail-open/closed, known gaps |
| The full arm-time + fire-time API-call walkthrough | [`docs/pipelines/template-deployment.md`](pipelines/template-deployment.md) | Reuses the `arm`/`fire` diagrams above; adds the pulled/presented/applied API-call inventory |

## Modules and what they do

| Module | Role |
|---|---|
| `schema/models.py` | `JobRequest`/`Recurrence` — the one source of truth for what a valid request looks like, exported to `schema/schema.json` |
| `scheduling/calendar.py` | `Recurrence` → `OnCalendar=` rendering (interval never encoded here, ADR-0022), `describe_recurrence()` (human schedule), `expected_occurrences`/`resolve_occurrence`/`occurrence_key`/`next_occurrence`/`is_off_interval_week` |
| `scheduling/units.py` | Job-id generation/validation, the two fixed timer/service unit-file templates — no operator free text ever reaches a unit file |
| `jobstore/store.py` | One immutable job definition file per job (atomic write); status derived from the audit log, never a second mutable field |
| `jobstore/audit_log.py` | `audit_log.jsonl` — the authoritative event record, plus syslog forwarding |
| `jobstore/claims.py` | The real `(job_id, occurrence_time)` mutex — `O_CREAT\|O_EXCL`, atomic |
| `jobstore/watermark.py` | The missed-job sweep's own "swept up to" marker |
| `helper/dispatch.py` | The fixed verb allowlist and the real logic behind each verb |
| `helper/cc_client.py` | The one Catalyst Center HTTP client — auth, list-templates, preview, resolve-target-device, deploy, status |
| `helper/cc_registry.py` | The non-secret Catalyst Center instance registry (ADR-0007) |
| `helper/netbox_registry.py` | NetBox-sourced registry refresh (ADR-0009) |
| `helper/vault_credential.py` | The sole `ansible-vault` decrypt site |
| `helper/tls_policy.py` | Fixed CA-bundle/verify toggle (ADR-0008) |
| `helper/webex_notify.py` | Every Webex call this tool makes (doc 17/ADR-0007 message shape) |
| `helper/cli.py` | The argv/environment boundary — `parse_argv()`, `build_context()`, `main()` |
| `netauto_bridge/translate.py` | Pure reshaping between `netauto`'s uniform call shape and this helper's own argv |

## Testing

One tier, per
[doc 03](https://github.com/plamen1/automation-design/blob/main/docs/03-testing-and-quality.md):
**pytest**, against a fake `CatalystCenterClient` (no real device, no
`ansible-core` requirement — runs on the Windows dev machine). No
Molecule scenario exists or is planned — see
[ADR-0021](adr/0021-no-deny-list-snapshot-rollback-or-negative-molecule-scenario.md):
this tool has no Ansible role for Molecule to test. See
`docs/ROADMAP.md` for the full history of every real-host finding that
shaped this design.
