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

This tool has **no Ansible role at all** (`docs/adr/0003`, amended by
`docs/adr/0006`; netauto's own `docs/adr/0001-python-helper-domain-kind.md`
is what lets it register as a `netauto` domain regardless) — unlike
`obj_fw_block`/`aws_prefix_update`/`netbox`, there is no
`cisco.catalystcenter` collection, no `requirements.yml`, no
`ansible-lint`. All real Catalyst Center API calls are mediated through
this tool's own root-owned helper (`helper/`), not an Ansible httpapi
connection — see `docs/ROADMAP.md`'s M4 entry for that client's own
status (stubbed, M4 not built).

- **Python 3.10+**, this repo's own `pydantic` dependency
  (`requirements.txt` for the live deployment venv;
  `requirements-dev.txt` for dev/lint/test tooling, which installs the
  same pin plus `pytest`/`black`/`mypy`/`bandit`/etc. — run
  `./scripts/setup-python-env.sh` to install the latter and activate
  the `pre-commit` git hook in one step).
- **Two accounts, two sudoers grants, one credential** (see "Service /
  deploy" below for the exact provisioning sequence):
  - `gnoc-service` — this tool's own dedicated execution identity
    (`docs/adr/0003`), created by `scripts/provision-accounts.sh`. No
    login shell, no home directory.
  - `netauto-svc` — netauto's own existing shared account (bootstrapped
    once per host by that repo's own `deploy/README.md`, not by
    anything here) — confirmed present, not created, by
    `scripts/provision-accounts.sh`.
  - `deploy/sudoers.d/netauto-svc` and `deploy/sudoers.d/gnoc-service` —
    this tool's own two sudoers grants, scoped to disjoint verb sets
    (creation-time verbs for `netauto-svc`; `fire` only for
    `gnoc-service`). Neither is netauto's existing
    `netauto-operators`/`netauto-admins` rule.
- **One CC-local master service credential per configured Catalyst
  Center instance** — not AD-backed, not a per-operator credential.
  Decided 2026-12-02, see
  [docs/adr/0006-authentication-architecture-master-credential-and-helper-mediated-access.md](docs/adr/0006-authentication-architecture-master-credential-and-helper-mediated-access.md)
  for the full reasoning. The PASSWORD is stored as a `systemd-creds`-
  encrypted, host-bound file, one per instance, named
  `/etc/credstore.encrypted/catalyst_job_master_credential__<instance-key>`
  (never inside this checkout, never the existing shared `vault-readers`
  vault-password) — provisioned with
  `scripts/provision-credential.sh <instance-key>`, decrypted only by
  the root-mediated helper (`helper/credential.py`), which is the sole
  code path that ever touches the decrypted secret. The USERNAME,
  base URL, and CA bundle path for the same instance are **not**
  secret, and live separately in the git-tracked
  `config/catalyst_centers.json` registry
  (`helper/cc_registry.py`, 2026-12-07,
  [docs/adr/0007-catalyst-center-instance-registry-and-per-instance-credentials.md](docs/adr/0007-catalyst-center-instance-registry-and-per-instance-credentials.md)) —
  ships as `{}` until real instances are known (see
  `config/catalyst_centers.example.json` for the shape). `JobRequest`
  only ever carries the instance *key*; the helper resolves it against
  this registry and rejects an unknown one, so a request can never
  redirect the master credential at a URL/username of its own choosing.
  Operators are never prompted for a Catalyst Center password. **The
  real Catalyst Center client this credential authenticates against is
  not built yet (M4)** — it will mint a fresh bearer token on every
  single helper invocation (Basic Auth, the registry's `username` +
  the decrypted password) and hold it in memory only, never cached to
  disk. Every CC-dependent verb fails loudly naming M4 until it exists.
- Two-machine split, same shape as every sibling tool, different
  reason: `pytest`/schema work happens on the Windows dev machine (no
  `sudo`, no `systemd`, no real Catalyst Center there at all); real
  verification (`systemd-creds`, the sudoers grants, the actual systemd
  units, a live Catalyst Center call) happens on the existing
  automation VM, not a separate Ansible/Molecule box — this tool has no
  Molecule scenario, since it has no Ansible role to test one against.

## Running

**Operator-facing, through `netauto`** (registered as a `kind=
"python_helper"` domain, netauto's own `docs/adr/0001-python-helper-domain-kind.md`
— wired 2026-12-03, M6). The real action names, matching
`netauto`'s own `registry.py` entry exactly:

```
netauto catalyst_job list-catalyst-centers
netauto catalyst_job list-templates   --request '{"catalyst_center": "<name>"}'
netauto catalyst_job preview          --request '{"catalyst_center": "<name>", "template_id": "<id>"}'
netauto catalyst_job arm              --request '{"catalyst_center": "<name>", "template_id": "<id>", "recurrence": {...}, "justification": "..."}'
netauto catalyst_job stop             --request '{"job_id": "<id>"}'
netauto catalyst_job status           --request '{"job_id": "<id>", "deployment_id": "<id>"}'
```

There is no `netauto catalyst_job fire` — `fire` is reachable only
through the fire-time systemd service unit's own direct `sudo` call
(`gnoc-service`'s dedicated sudoers grant), never through `netauto`/
`netauto-svc` — deliberately excluded from `action_tags` for exactly
this reason (see that registry entry's own comment).

`stop` cancels all future occurrences of a recurring job; if a run is
actively mid-push to Catalyst Center when `stop` is called, that run is
allowed to finish — `stop` never aborts a live deploy (tool-owner
decision, ADR-0004). **Known gap**: `stop` does not yet disable the
job's own systemd timer unit (M3's own tracked TODO,
`helper/unit_install.py`'s `disable_job_timer`, not yet wired into
`helper/dispatch.py`'s stop handler) — a race `fire`'s own job-status
check backstops but doesn't close. An immediate "run now" and a
one-shot future `schedule` are a deferred future feature — see
[ADR-0005](docs/adr/0005-recurring-only-v1-defer-one-shot-and-run-now.md).

**`list-catalyst-centers` is real today** — it's a local read of
`config/catalyst_centers.json` (ADR-0007), not a live Catalyst Center
call, so it works once that registry has real entries (empty today —
returns `[]`). **`list-templates`/`preview`/`status` still fail**,
loudly, naming M4 — the real Catalyst Center HTTP client isn't built
yet (`helper/cc_client.py`'s `NotImplementedCatalystCenterClient`).
`arm`/`stop` are fully real, and `arm` already rejects an unknown
`catalyst_center` against the registry at creation time, not only when
the job finally fires.

### Service / deploy (M7 — not yet run on any real host)

One-time, on the automation VM, as root, in this order:

```bash
./scripts/provision-accounts.sh      # creates gnoc-service; confirms netauto-svc exists
# Edit config/catalyst_centers.json first - one entry per real Catalyst
# Center instance (base_url/username/ca_bundle/credential_file), see
# config/catalyst_centers.example.json for the shape (ADR-0007).
./scripts/provision-credential.sh <instance-key>   # prompts for that instance's password only, systemd-creds-encrypts it - run once per instance-key in the registry above
visudo -cf deploy/sudoers.d/netauto-svc    # ALWAYS validate before installing
visudo -cf deploy/sudoers.d/gnoc-service
install -m 0440 -o root -g root deploy/sudoers.d/netauto-svc   /etc/sudoers.d/catalyst-job-netauto-svc
install -m 0440 -o root -g root deploy/sudoers.d/gnoc-service /etc/sudoers.d/catalyst-job-gnoc-service
sudo CATALYST_JOB_SCHEDULER_REPO_URL=<url> ./scripts/deploy.sh <tag>   # clones, builds .venv, installs bin/ wrappers
```

`scripts/deploy.sh` creates this release's own `.venv` (one per
project, never shared with `netauto`'s own — doc 11 §11.2 step 7) and
installs `bin/catalyst-job-helper`/`bin/catalyst-job-netauto-entrypoint`
(both `root:root`, `0755` — what the two sudoers grants and `netauto`'s
own `entry_point` actually invoke) at the stable
`/opt/automation/catalyst_job_scheduler` path. `scripts/rollback.sh`
repoints that path at an already-deployed tag without re-cloning.

**None of this has run on a real host yet.** `systemd-creds` support,
whether `sudo` from inside a systemd unit needs `requiretty` disabled,
and the sudoers grants themselves are all unverified — see
`docs/ROADMAP.md`'s M7 entry. Testing happens on the tool owner's
existing automation VM once this is pulled there, not this dev machine
(no `sudo`/`systemd` here at all).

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

**Built (M2/M3)**, real for `armed`/`stopped`/`fired`/`missed`/
`completed`/`credential_invalid`/`configuration_error` — see
[docs/adr/0002-no-catchup-firing-on-missed-window.md](docs/adr/0002-no-catchup-firing-on-missed-window.md)
and its ADR-0004/0005/0006/0007 amendments for the full event
vocabulary.
Written to `var/audit_log.jsonl` (`jobstore/audit_log.py`, doc 13's
fixed schema — not `output_files/`, this tool has no Ansible role or
`output_files/` convention). `armed` is written once at job creation;
each occurrence writes its own `fired`/`missed`/`completed`/
`credential_invalid` keyed by `(job_id, occurrence_time)` — the
recurring job's own systemd unit stays installed between occurrences,
so this log remains the source of truth for "what happened, and when."
Not yet forwarded anywhere (M5, syslog forwarding, not built).

## Syslog forwarding

TODO (M5, not built) — see [doc 13](https://github.com/plamen1/automation-design/blob/main/docs/13-syslog-audit-forwarding.md)
for the fixed schema every project follows (RFC 5424 over UDP,
`send_syslog.py` copied as-is). Unlike every Ansible-wrapped tool here,
this will be called directly from Python (`var/audit_log.jsonl`'s own
writer, `jobstore/audit_log.py`), not via an Ansible task — there is no
task to wire it into. Document the real `syslog_host`/`syslog_port`/
`reporting_host` values here once M5 exists — never commit real
values.

## Repository layout

```
schema/            JobRequest (schema/models.py), schema.json export
scheduling/        Recurrence -> OnCalendar= rendering, occurrence math,
                    job-id generation, the two fixed unit-file templates
jobstore/          audit_log.py, claims.py (the atomic (job_id,
                    occurrence_time) mutex), store.py
helper/            The root-mediated helper (docs/adr/0003/0006/0007) -
                    dispatch.py (fixed verb allowlist), credential.py
                    (sole systemd-creds decrypt site), cc_registry.py
                    (the non-secret instance registry), unit_install.py,
                    cc_client.py (M4 not built - stubbed), cli.py
config/            catalyst_centers.json (real, non-secret per-instance
                    registry - ships as {}), catalyst_centers.example.json
netauto_bridge/    The unprivileged netauto <-> helper reshaping layer
                    (M6) - translate.py (pure), cli.py (the real sudo
                    call into helper/)
bin/               catalyst-job-helper, catalyst-job-netauto-entrypoint -
                    the two thin wrappers both sudoers grants and
                    netauto's own entry_point actually invoke
deploy/
  sudoers.d/        netauto-svc, gnoc-service - this tool's own two
                    sudoers grants (M7, not yet installed anywhere)
tests/             pytest unit tests for every module above
scripts/           setup-python-env.sh, deploy.sh, rollback.sh,
                    provision-accounts.sh, provision-credential.sh
docs/
  adr/             Architecture Decision Records
  ROADMAP.md        maturity tracked against doc 10's T1-T5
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
- [docs/adr/0007-catalyst-center-instance-registry-and-per-instance-credentials.md](docs/adr/0007-catalyst-center-instance-registry-and-per-instance-credentials.md)
- [docs/ROADMAP.md](docs/ROADMAP.md) — maturity tracked against
  [doc 10](https://github.com/plamen1/automation-design/blob/main/docs/10-implementation-roadmap.md)'s
  T1–T5 checkboxes.
- `docs/architecture.md` + `docs/pipelines/` + `docs/demo-scenarios.md` —
  **not yet written**, mandatory per
  [doc 11 §11.3](https://github.com/plamen1/automation-design/blob/main/docs/11-project-template.md#113-the-diagrampipeline-doc-requirement-mandatory)
  before this tool reaches T2 exit. Tracked in docs/ROADMAP.md, not
  silently skipped.
