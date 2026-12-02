# catalyst_job_scheduler

## Purpose

Triggers pre-defined Cisco Catalyst Center template-deployment jobs on a
recurring cadence (daily/weekly/monthly) until stopped. Replaces the
equivalent workflow GNOC currently runs by hand through Cisco Prime. An
operator picks a Catalyst Center instance (from a configured list) and a
template (from that Catalyst Center's own template catalog) — **not
switches**: each template already carries its own fixed, hardcoded set
of target switches inside Catalyst Center (see
[docs/adr/0004-recurring-jobs-and-template-owned-switches.md](docs/adr/0004-recurring-jobs-and-template-owned-switches.md)).
The tool installs a persistent, recurring systemd timer that keeps
firing on its own cadence until an operator runs `stop`, or (if given)
its own `recurrence.end_date` passes.

**v1 is recurring-only** — an immediate "run now" and a one-shot future
`schedule` are a deferred future feature, not built into this tool yet;
see [docs/adr/0005-recurring-only-v1-defer-one-shot-and-run-now.md](docs/adr/0005-recurring-only-v1-defer-one-shot-and-run-now.md).

## Owner

TODO — fill in once assigned. Same requirement as every other tool in
this design family (doc 06): this section must be filled in before the
tool is used outside its original author, including the on-call path
if a scheduled job fails or never fires.

## Risk tier

**High**, same as `aws_prefix_update`'s own `sync`/`rollback` — this is
a production-impacting config push against multiple devices in one run.

Unlike every other High-risk tool in this family, **this one
deliberately has no approval/override gate** — see
[docs/adr/0001-no-approval-gate-prime-parity.md](docs/adr/0001-no-approval-gate-prime-parity.md)
for why (parity with the existing Prime-based GNOC workflow, which has
none either) and what substitutes for it (account/group scoping, a hard
per-job switch-count cap, a protected-device deny-list, a dry-run/
preview step — guardrails doing the job an approval step would
otherwise do, doc 02 §D). Recurring jobs (added 2026-12-02, see
[docs/adr/0004-recurring-jobs-and-template-owned-switches.md](docs/adr/0004-recurring-jobs-and-template-owned-switches.md))
run indefinitely with no approval gate re-check per occurrence — ADR-0004
flags, but does not resolve, whether that still matches Prime's own
workflow once a push repeats rather than running once. Since v1 is
recurring-only ([ADR-0005](docs/adr/0005-recurring-only-v1-defer-one-shot-and-run-now.md)),
this is not one job shape among several — it is the only thing this
tool does. All executions also run under one shared, CC-local master
credential rather than per-operator identity — see
[ADR-0006](docs/adr/0006-authentication-architecture-master-credential-and-helper-mediated-access.md).
"Restricted to CLI templates only" is enforced by this tool's own
root-mediated helper (a fixed verb allowlist), not by Catalyst Center's
RBAC — Catalyst Center's own role system has no permission narrower
than "Device Provision: Write" that reaches template deployment at all.

## Requirements

TODO once the role is built:
- The **`cisco.catalystcenter`** Ansible collection (httpapi connection
  method, doc 01 §1.7 — this tool has no device CLI session, unlike
  `obj_fw_block`/`aws_prefix_update`'s `network_cli` roles) — not
  `cisco.dnac`, which is deprecated and being removed from Ansible 14.
  The real instance runs **Catalyst Center 3.2.3** (confirmed
  2026-12-02); as of that date, neither Cisco's versioned API docs
  (top out at 3.1.6) nor the collection's own compatibility matrix
  (tops out at Catalyst Center 3.1.3.0) confirm 3.2.3 — see
  docs/ROADMAP.md's T1 "Idempotent role" item for the full finding.
  Verify against the real instance before building on 3.1.6-era docs.
- Whatever Python package that collection's httpapi plugin needs on the
  controller (likely `catalystcentersdk` — confirm against the real
  collection version and Catalyst Center API version in use, see
  `requirements-dev.txt`'s own note; do not assume this from recall).
- Python dev/CI tooling: see `requirements-dev.txt`. Run
  `./scripts/setup-python-env.sh` to install all of it (venv,
  `requirements.yml`'s collections, and the `pre-commit` git hook) in
  one step — **this is the step that actually activates
  `.pre-commit-config.yaml`'s checks on `git commit`/`git push`**.
- Credentials: **one CC-local master service credential per configured
  Catalyst Center instance** — not AD-backed, not a per-operator
  credential. Decided 2026-12-02, see
  [docs/adr/0006-authentication-architecture-master-credential-and-helper-mediated-access.md](docs/adr/0006-authentication-architecture-master-credential-and-helper-mediated-access.md)
  for the full reasoning (Catalyst Center has no stable personal API-key
  concept; operators' real CC logins are AD-backed, which would make
  per-operator storage break on AD's own rotation schedule and risk AD
  lockouts; Catalyst Center's RBAC can't scope a role to "templates
  only" either way, so a shared credential loses no real granularity).
  Stored as a `systemd-creds`-encrypted, host-bound file — **not** the
  existing shared `vault-readers` vault-password
  (automation-design ADR-0005) — decrypted only by the root-mediated
  sudo helper (ADR-0003/ADR-0006), which is the sole code path that
  ever touches the decrypted secret, for both creation-time Catalyst
  Center lookups and fire-time deploys alike. Operators are never
  prompted for a Catalyst Center password. Not yet built.
- Two-machine split: same as every sibling tool — `ansible-core`/
  `ansible-lint` don't run natively on Windows; schema/pytest work
  happens on the Windows dev machine, Ansible/Molecule work on a
  separate Linux box.

## Running

TODO once wired into `netauto` as a domain (not yet done — see
docs/ROADMAP.md):

```
netauto catalyst_job recur --catalyst-center <name> --template <id> \
  --frequency daily|weekly|monthly --time <HH:MM> --timezone <IANA tz> \
  [--weekdays mon,wed] [--day-of-month <1-28>] [--start-date <date>] \
  [--end-date <date>] --justification "..."
netauto catalyst_job list
netauto catalyst_job stop --job-id <id>
```

`stop` cancels all future occurrences of a recurring job; if a run is
actively mid-push to Catalyst Center when `stop` is called, that run is
allowed to finish — `stop` never aborts a live deploy (tool-owner
decision, ADR-0004). An immediate "run now" and a one-shot future
`schedule` are a deferred future feature — see
[ADR-0005](docs/adr/0005-recurring-only-v1-defer-one-shot-and-run-now.md).

## Inputs

Mirrors `schema/models.py`'s `JobRequest` — see that file for the
authoritative definition (doc 04 §4.2: the schema is the single source
of truth, this table must not diverge from it). There is no `switches`
field — each template already carries its own fixed target switches in
Catalyst Center (ADR-0004). There is no `run_trigger`/`scheduled_time`
either — v1 is recurring-only, so every job has a `recurrence`
([ADR-0005](docs/adr/0005-recurring-only-v1-defer-one-shot-and-run-now.md)).
Both `JobRequest` and `Recurrence` reject any field not listed below
(`extra="forbid"`) — a stale caller passing a pre-ADR-0005 field is
rejected loudly, not silently ignored.

| Field | Type | Required? | Notes |
|---|---|---|---|
| `catalyst_center` | string | yes | Chosen from netauto's configured list; re-validated live at dispatch time |
| `template_id` | string | yes | Chosen from that Catalyst Center's own template catalog |
| `recurrence` | object | yes | See `Recurrence` below |
| `justification` | string | yes | Free text, rejected if it contains Jinja template delimiters |
| `requester` | string | yes | The GNOC engineer's identity |

### `Recurrence`

| Field | Type | Required? | Notes |
|---|---|---|---|
| `frequency` | `daily` \| `weekly` \| `monthly` | yes | |
| `time` | string | yes | 24h `HH:MM`, local to `timezone` |
| `timezone` | string | yes | IANA name (e.g. `America/New_York`) — no implicit UTC |
| `weekdays` | list of strings | required if `weekly`, forbidden otherwise | Subset of mon–sun, no duplicates |
| `day_of_month` | int | required if `monthly`, forbidden otherwise | 1–28 (capped below 29–31 — see `schema/models.py`'s comment) |
| `start_date` | datetime | no | First eligible occurrence; must be ≥2 minutes in the future (`MIN_SCHEDULING_LEAD`) if given; omit to start at the next cadence match |
| `end_date` | datetime | no | Last eligible occurrence; omit for indefinite until `stop` |

## What it changes

Pushes a pre-defined Catalyst Center template to whatever fixed set of
switches that template already targets inside Catalyst Center — this
tool never resolves or acts on a device outside the template's own
scope, and there is no fleet-wide or site-wide implicit scope beyond
what the chosen template itself does (ADR-0004). Device-level outcome
(which switches actually succeeded vs. failed within a run) is tracked
per device — see Audit log below. `MAX_SWITCHES_PER_JOB` and the
protected-device deny-list are enforced against the template's own
live-resolved device list at dispatch time, not against anything in
this schema — TODO once the executor exists, see ADR-0004's open
questions.

## Rollback procedure

TODO — not yet designed. Unlike `aws_prefix_update`'s inverse-the-delta
model, a template deployment's rollback shape depends entirely on
whether Catalyst Center's own template programmer exposes an inverse/
undo operation, or whether this needs its own separate "rollback
template" selected by the operator the same way the forward job is.
Needs a deliberate decision once the role/API integration exists — see
`obj_fw_block/docs/ROADMAP.md`'s "Model decision" entry for the
reasoning process to follow, don't default to one without writing down
why.

## Audit log

TODO once the executor exists. Planned shape (see
[docs/adr/0002-no-catchup-firing-on-missed-window.md](docs/adr/0002-no-catchup-firing-on-missed-window.md)
and its ADR-0004/0005 amendments): a structured `armed` → `fired` →
outcome (per-device pass/fail, overall success only if *all* devices
succeeded) → `missed` or `expired` event sequence, written to
`output_files/audit_log.jsonl` following doc 13's fixed schema. `armed`
is written once at job creation, and each occurrence writes its own
`fired`/`missed` keyed by `(job_id, occurrence_time)` — the recurring
job's own systemd unit stays installed between occurrences (unlike a
one-shot job's, which would be deleted after firing — not applicable in
v1, see ADR-0005), so this log remains the source of truth for "what
happened, and when."

## Syslog forwarding

TODO — see [doc 13](https://github.com/plamen1/automation-design/blob/main/docs/13-syslog-audit-forwarding.md)
for the fixed schema every project follows (RFC 5424 over UDP,
`send_syslog.py` copied as-is, one forwarding task per audit-write
site). Document the four required group_vars here (`syslog_host`,
`syslog_port`, `reporting_host`, `scripts`) once the role exists — never
commit real values.

## Repository layout

```
schema/            JobRequest (schema/models.py), schema.json export
tests/             pytest unit tests for the schema
scripts/           setup-python-env.sh, deploy.sh, rollback.sh
docs/
  adr/             Architecture Decision Records
  ROADMAP.md        maturity tracked against doc 10's T1-T5
roles/              TODO - not yet built (role skeleton, filter_plugins,
                    CONFIG_<ACTION>.yml task file)
```

## Related design documentation

- [automation-design](https://github.com/plamen1/automation-design) —
  the standard this tool is built against.
- [docs/adr/0001-no-approval-gate-prime-parity.md](docs/adr/0001-no-approval-gate-prime-parity.md)
- [docs/adr/0002-no-catchup-firing-on-missed-window.md](docs/adr/0002-no-catchup-firing-on-missed-window.md)
- [docs/adr/0003-initial-job-account-and-ha-scoping.md](docs/adr/0003-initial-job-account-and-ha-scoping.md)
- [docs/adr/0004-recurring-jobs-and-template-owned-switches.md](docs/adr/0004-recurring-jobs-and-template-owned-switches.md)
- [docs/adr/0005-recurring-only-v1-defer-one-shot-and-run-now.md](docs/adr/0005-recurring-only-v1-defer-one-shot-and-run-now.md)
- [docs/adr/0006-authentication-architecture-master-credential-and-helper-mediated-access.md](docs/adr/0006-authentication-architecture-master-credential-and-helper-mediated-access.md)
- [docs/ROADMAP.md](docs/ROADMAP.md) — maturity tracked against
  [doc 10](https://github.com/plamen1/automation-design/blob/main/docs/10-implementation-roadmap.md)'s
  T1–T5 checkboxes.
- `docs/architecture.md` + `docs/pipelines/` + `docs/demo-scenarios.md` —
  **not yet written**, mandatory per
  [doc 11 §11.3](https://github.com/plamen1/automation-design/blob/main/docs/11-project-template.md#113-the-diagrampipeline-doc-requirement-mandatory)
  before this tool reaches T2 exit. Tracked in docs/ROADMAP.md, not
  silently skipped.
