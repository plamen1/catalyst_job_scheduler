# Guardrails

## Purpose

Lists every automatic safety check this tool relies on instead of a
human approval step before a device change goes out — what each one
catches, and what's deliberately not covered.

## Scope

- This tool deliberately has no separate approval/override step at
  all — the checks below are what stand in for it.
- Covers the checks that exist today. Explicitly out of scope, by
  design, not a future TODO: a list of off-limits devices, a
  pre-change snapshot/backup, an automatic rollback, and a dedicated
  test proving a bad change gets stopped (see
  [ADR-0021](../adr/0021-no-deny-list-snapshot-rollback-or-negative-molecule-scenario.md)
  for why).
- This page is a cross-reference, not its own pipeline — it doesn't
  trigger or run on its own; each check fires as part of
  [arm](arm.md) or [fire](fire.md).

## Operation

![Guardrail summary: every guardrail, when it fires, what it does, known gaps](../images/guardrail-table.png)

*Source: [`docs/diagrams/generate_diagrams.py`](../diagrams/generate_diagrams.py) (function `draw_guardrail_table`).*

Not a single sequential flow — these checks run at different points
across arm and fire, summarized here side by side:

| Guardrail | Fires when | What happens if it catches something | Known gap |
|---|---|---|---|
| Request validation | Every time a job is armed, before anything is created | Closed — an invalid request never creates a job | None — the one check already proven thoroughly |
| Device-system registry check ([ADR-0007](../adr/0007-catalyst-center-instance-registry-and-per-instance-credentials.md)) | Several commands, including arming and firing a job | Closed — an unrecognized device system is rejected with a clean error | Firing a job handles this slightly differently — reported as a setup problem rather than a bare failure, since the device system a job was armed against could be retired by the time it fires |
| Exactly-one-device resolution ([ADR-0011](../adr/0011-template-tag-required-single-device-hardcode.md)) | Both when a job is armed and again, independently, when it actually fires | Closed — four distinct, named reasons for rejecting (no matching tag, more than one matching tag, no device online, more than one device online); never guesses | Hardcoded to always resolve to exactly one device; re-checked against the real environment 2026-12-25 — holds for every template in production today |
| Push-confirmed-by-status check ([ADR-0013](../adr/0013-deploy-post-and-poll-real-shape.md)) | After every push attempt | Closed — anything other than an explicit success, or running out of time waiting for one, is recorded as failed; never reported as successful without that confirmation | The time this check waits (60 seconds) hasn't been tested against a genuinely slow device response |
| One-claim-per-run mutex ([ADR-0003](../adr/0003-initial-job-account-and-ha-scoping.md)) | Every time a job fires, before anything is pushed | Closed — guarantees the same scheduled run can never be carried out twice | None known |
| Late-start tolerance ([ADR-0002](../adr/0002-no-catchup-firing-on-missed-window.md)) | Every time a job fires, before it's allowed to proceed | Closed — a run that comes in too late is recorded as missed, never carried out late as a catch-up | None known |

## Execution

These checks run automatically as part of arm and fire — see their
own Execution sections ([arm](arm.md#execution),
[fire](fire.md#execution)) for who/what runs them. There is no
separate manual approval step anywhere in this tool; these checks are
what take its place.

## End states

Not applicable in the usual sense — each guardrail's own catch is
reflected in the owning pipeline's own End states table
([arm](arm.md#end-states), [fire](fire.md#end-states)).

---

### Why the gaps above are accepted, not oversights

A list of off-limits devices doesn't apply here the way it might
elsewhere: the exactly-one-device check above already narrows every
job down to exactly one, specific, pre-tagged device — there's no
broader pool of candidate devices left for a deny-list to filter.

A dedicated test proving a bad change gets stopped doesn't exist
either, for a structural reason: this tool has no configuration-
management automation role of its own for that kind of test to run
against — every check above is instead proven directly against this
tool's own code, the same verification approach already used
throughout this tool.

### Technical references

[ADR-0001](../adr/0001-no-approval-gate-prime-parity.md) (no approval
gate), [ADR-0021](../adr/0021-no-deny-list-snapshot-rollback-or-negative-molecule-scenario.md)
(accepted gaps), [ADR-0017](../adr/0017-testing-against-workdir-without-touching-production.md)
(verification approach).
