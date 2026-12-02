# Roadmap — aligning with automation-design

Tracks the phased work to bring this tool in line with the
[automation-design](https://github.com/plamen1/automation-design)
architecture, scored against
[doc 10's tool-maturity levels](https://github.com/plamen1/automation-design/blob/main/docs/10-implementation-roadmap.md#102-tool-maturity-phases)
(T1 → T5).

**This file is a maturity dashboard, not a decision log** (doc 06
§6.2/§6.3) — every real design decision lives in `docs/adr/`, every
real-run finding will live in `docs/findings/<component>.md` once
there's a real executor to find bugs in. This file points at those
rather than narrating them.

## Current maturity: pre-T1 — scoped and scaffolded, no role/executor yet (2026-10-28, scope revised 2026-12-02)

This tool was scoped entirely through a design conversation before any
Ansible role or Catalyst Center API integration was written (doc 11
§11.0: "a process checklist, not a design generator" — the design had
to exist first). What's actually done as of this entry: the input
schema (`schema/models.py`), its unit tests, the five ADRs for this
tool's foundational scoping and deliberate deviations from the rest of
this design family (`docs/adr/`), and the day-one skeleton files
(`.gitignore`, `.ansible-lint`, `.pre-commit-config.yaml`,
`requirements-dev.txt`, `scripts/{setup-python-env,deploy,rollback}.sh`).
**Nothing below T1's "Idempotent role" item is built yet** — no
`roles/`, no filter plugins, no `netauto` wiring, no real Catalyst
Center API calls.

**2026-12-02 scope revision (two steps, same day)** — the tool owner
confirmed the critical feature is a **recurring** job (pick a Catalyst
Center, a CLI template, a time/date and a repeat cadence, with the
ability to `stop` it later), and corrected a standing assumption:
Catalyst Center's own CLI templates already carry a fixed, hardcoded
set of target switches — there was never a separate per-job switch list
to pick. See
[ADR-0004](adr/0004-recurring-jobs-and-template-owned-switches.md).
A few hours later the tool owner narrowed this further: **v1 supports
only recurring jobs** — immediate "run now" and one-shot "schedule" are
a deferred future feature, not v1 scope. See
[ADR-0005](adr/0005-recurring-only-v1-defer-one-shot-and-run-now.md),
which removes the `run_trigger`/`scheduled_time` fields ADR-0004 had
just added alongside `recurrence`, makes `recurrence` required, and adds
`extra="forbid"` on both schema models so a stale caller is rejected
loudly rather than silently accepted. `schema/models.py` and its tests,
`schema/schema.json`, and README.md are updated to match (29 unit tests
passing — peaked at 32 after ADR-0004, now 29 after ADR-0005 removed the
manual/scheduled-trigger tests and added `extra="forbid"`/lead-time
coverage; original 2026-10-28 baseline was 17). No executor exists yet,
so none of this is wired to a real Catalyst Center or `netauto` yet —
still pre-T1.

---

## T1 — Core & dry-run

- [x] Input schema (`schema/models.py`) — `JobRequest`, single source
      of truth per [doc 04 §4.2](https://github.com/plamen1/automation-design/blob/main/docs/04-validation.md#42-schema-as-single-source-of-truth).
      29 unit tests passing (2026-12-02: removed `switches`, then
      removed `run_trigger`/`scheduled_time` and made `recurrence`
      required + `extra="forbid"` on both models — see
      [ADR-0004](adr/0004-recurring-jobs-and-template-owned-switches.md)/
      [ADR-0005](adr/0005-recurring-only-v1-defer-one-shot-and-run-now.md)).
- [ ] `schema/schema.json` regenerated and kept in sync — done once
      (2026-10-28), **nothing enforces staleness automatically**;
      re-run `python -m schema.export_schema` after every
      `models.py` change, same caveat as every sibling tool.
- [ ] Idempotent role — **not started.** Depends on confirming the real
      Catalyst Center API version in use (template-deploy and
      task-status endpoints differ between v1/v2 — check the actual
      API reference for the version in use, don't design from recall)
      and the `cisco.dnac` Ansible collection's httpapi plugin shape.
      Also now depends on confirming whether that API exposes a
      template-to-device association at all (needed to re-home
      `MAX_SWITCHES_PER_JOB`/the deny-list per
      [ADR-0004](adr/0004-recurring-jobs-and-template-owned-switches.md))
      and whether its systemd version renders a non-UTC `OnCalendar=`
      timezone correctly for recurring jobs.
- [ ] Static analysis running for real — `black`/`flake8`/`mypy`/
      `bandit`/`pytest` all pass locally on `schema/`+`tests/` as of
      2026-10-28; `yamllint`/`ansible-lint` not yet run anywhere (no
      YAML task files exist yet to lint).
- [ ] `requirements.yml` — not created yet; needs the `cisco.dnac`
      collection pin once the role starts.
- [ ] Molecule `default` scenario — not started, blocked on the role
      existing at all.
- [x] Unit tests (pytest) for the schema — `tests/test_models.py`, 17
      cases, passing.
- [x] `.pre-commit-config.yaml` with `detect-secrets` — committed
      2026-10-28, **not yet activated anywhere** (see the T1 item
      below — same real gap `aws_prefix_update` hit on 2026-10-15,
      being avoided here by writing it down immediately instead of
      discovering it weeks later).
- [ ] `scripts/setup-python-env.sh` **run** (not just committed) in
      every clone that will ever commit here, including the real
      deployment host once one exists. Not yet run anywhere as of
      this entry.
- [x] `.gitignore` covering vault password files and runtime-generated
      artifacts — committed 2026-10-28, before any real credential or
      runtime file exists.

**Exit criteria:** reliably converges against a representative lab
Catalyst Center/switch pair. Not reachable yet — no lab target
confirmed.

## T2 — Guardrails hardened

This tool deliberately has **no approval/override gate** — see
[docs/adr/0001-no-approval-gate-prime-parity.md](adr/0001-no-approval-gate-prime-parity.md).
The guardrails below substitute for it; none are built yet.

- [ ] Fail loud, not silent, on invalid input — the pydantic schema
      already does this at the request-validation layer; needs
      confirming all the way through once an executor exists.
- [ ] Hard per-job switch-count cap (`MAX_SWITCHES_PER_JOB` = 25,
      `schema/models.py`) — **enforced in the schema already**, the
      executor/role still needs to exist to prove it's actually
      unbypassable end to end.
- [ ] Protected-device deny-list — not designed yet. Mirrors
      `obj_fw_block`'s own canary/exclusion model; needs the real
      inventory-resolution step to exist first. Checked against the
      template's own live-resolved device list at dispatch time, not a
      schema field, since `switches` was removed
      ([ADR-0004](adr/0004-recurring-jobs-and-template-owned-switches.md)).
- [ ] Dry-run/preview before committing a template deployment — depends
      on whether the Catalyst Center API version in use actually
      supports a template preview call. Not confirmed yet.
- [ ] Pre-change snapshot/backup — TODO, needs the real deploy API
      semantics confirmed first (what, if anything, Catalyst Center
      itself snapshots before a template push).
- [ ] Automated rollback — see README.md's own "Rollback procedure"
      TODO; genuinely undecided, needs its own deliberate "Model
      decision" entry once the deploy API shape is known.
- [ ] `armed`/`fired`/`missed`/`expired` audit-log sequence + the
      missed-job sweep — see
      [docs/adr/0002-no-catchup-firing-on-missed-window.md](adr/0002-no-catchup-firing-on-missed-window.md)
      and its [ADR-0004](adr/0004-recurring-jobs-and-template-owned-switches.md)
      amendment. Not built yet; this is the mechanism that makes a
      VM-down miss visible instead of silent. For a recurring job the
      sweep must compute expected occurrences from the recurrence rule
      and claim `fired` per `(job_id, occurrence_time)`, not per job id.
- [ ] Run via `netauto`, not raw `ansible-playbook` — not wired in yet.
- [ ] Negative Molecule scenario proving every guardrail above actually
      rejects what it claims to — blocked on the guardrails themselves
      existing first.

**Exit criteria:** every guardrail above has a passing compliance-as-
test. Not reachable yet.

## T3 — CLI self-service

- [ ] Interactive select prompts for Catalyst Center and template (both
      resolved from live lists, never typed free text per the scoping
      decision below) — this is `netauto`'s job once this tool is wired
      in as a domain. Not done yet. (No switch-selection prompt needed —
      switches are no longer a job input, see
      [ADR-0004](adr/0004-recurring-jobs-and-template-owned-switches.md).)
- [ ] Prompts for recurrence shape (frequency/time/timezone/weekdays or
      day-of-month/start-date/end-date) — every job is recurring in v1,
      so this prompt is not conditional on anything (see
      [ADR-0005](adr/0005-recurring-only-v1-defer-one-shot-and-run-now.md)).
      Not built.
- [ ] `list`/`stop` commands for recurring jobs — agreed as in-scope for
      v1 (see [ADR-0003](adr/0003-initial-job-account-and-ha-scoping.md)),
      renamed from `cancel` to `stop` per ADR-0004. Not built. `stop`
      cancels future occurrences and lets an in-flight run finish.
- [ ] No override/approval flow to rehearse — deliberately absent, see
      ADR-0001.
- [ ] **Deferred future feature, not v1**: immediate "run now" and
      one-shot future `schedule` — removed from the schema by
      [ADR-0005](adr/0005-recurring-only-v1-defer-one-shot-and-run-now.md).
      Tracked here explicitly so it isn't silently lost; needs its own
      ADR when it comes back.
- [ ] Tagged release.
- [ ] Full documentation — `docs/architecture.md` + `docs/pipelines/
      *.md` + diagrams (**mandatory**, doc 11 §11.3), `docs/
      demo-scenarios.md`, rollback runbook, owner/on-call. **None of
      these exist yet** — explicitly tracked here, not silently
      deferred, per this project's own "pipeline docs on merge"
      discipline.
- [x] Risk tier assigned — **High**, see README.md's "Risk tier"
      section and ADR-0001 for why it deviates from this family's
      default High-risk shape (no approval gate).

**Exit criteria:** N successful executor-run production uses with zero
guardrail-bypass incidents. Not reachable yet.

## T4/T5

Not reachable until infrastructure Phase 1+/5 exists. Not relevant at
this stage — left as a stub per doc 10 §10.4.

---

## Documentation tasks

- [ ] README.md — **done, but several sections are TODO** pending the
      role/executor existing (Requirements, Running, Rollback
      procedure, Audit log, Syslog forwarding).
- [ ] Runbook: rollback steps, who to contact, how to interpret a
      failed run — not started.
- [ ] `docs/architecture.md` + `docs/pipelines/*.md` + diagrams
      (mandatory) — not started.
- [ ] `docs/demo-scenarios.md` — not started.
- [x] ADR for every foundational/guardrail decision — see `docs/adr/`
      (five as of 2026-12-02: no approval gate, no catch-up firing,
      initial job/account/HA scoping, recurring jobs + template-owned
      switches, recurring-only v1) — all written before any code that
      depends on them.

## Version-control tasks

- [ ] `CODEOWNERS` — not created yet.
- [ ] Branch protection on `main` — not configured yet.
- [ ] First tagged release — not reachable until T1 exit criteria are
      met.
- [x] `.pre-commit-config.yaml` + `.secrets.baseline` committed
      (2026-10-28) — **hook not yet activated anywhere**; see the T1
      item above, this exact gap is why it's called out twice.
- [x] `.gitignore` for vault password files and runtime artifacts.

---

## Open questions (revisit later, don't assume an answer)

See [ADR-0003](adr/0003-initial-job-account-and-ha-scoping.md),
[ADR-0004](adr/0004-recurring-jobs-and-template-owned-switches.md), and
[ADR-0005](adr/0005-recurring-only-v1-defer-one-shot-and-run-now.md) for
the full foundational-scoping record. Still genuinely undecided as of
2026-12-02:

- The missed-job sweep's own cadence/grace-period length, and how it
  enumerates "expected occurrences" from a recurrence rule in code —
  needs a real executor's typical deploy+poll duration first, not a
  guess.
- The protected-device deny-list's real content, now checked against a
  template's live-resolved device list rather than a schema field.
- Whether the Catalyst Center API version in use supports a template
  preview (the dry-run guardrail depends on this) and whether it
  exposes a template-to-device association at all (the deny-list/
  switch-count-cap re-homing depends on this). This matters more now
  that v1 has no "run now" — a template's first real execution is its
  first scheduled occurrence, with no supervised dry run beforehand
  (ADR-0005).
- Whether the real deployment host's systemd version renders a non-UTC
  `OnCalendar=` timezone correctly for recurring jobs.
- Whether Catalyst Center's template catalog itself versions templates
  (a recurring job's `template_id` could point at content that changes
  between occurrences).
- The rollback model — inverse-via-Catalyst-Center vs. a second,
  operator-chosen "undo" template. Genuinely undecided, not defaulted.
- Whether Prime's own workflow has an equivalent recurring mechanism —
  ADR-0001's no-approval-gate decision was justified by one-off Prime
  parity; with v1 recurring-only, indefinite no-gate execution is this
  tool's entire surface, not one mode among several, and this still
  hasn't been re-confirmed (flagged in ADR-0004/0005, not resolved).
- When one-shot `schedule`/`run-now` returns as its own future feature
  (ADR-0005), and whether it needs the dry-run/preview question above
  resolved first.
