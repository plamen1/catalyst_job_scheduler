# Guardrails (ADR-0001 — no approval gate; these substitute for it)

This tool deliberately has **no approval/override gate** — see
[ADR-0001](../adr/0001-no-approval-gate-prime-parity.md). The
guardrails below are what stand in for it. **A protected-device
deny-list, a pre-change snapshot/backup, an automated rollback
mechanism, and a negative Molecule scenario are explicitly out of
scope, not deferred TODOs — see
[ADR-0021](../adr/0021-no-deny-list-snapshot-rollback-or-negative-molecule-scenario.md).**

![Guardrail summary: every guardrail, when it fires, fail-open vs. fail-closed, known gaps](../images/guardrail-table.png)

*Source: [`docs/diagrams/generate_diagrams.py`](../diagrams/generate_diagrams.py) (function `draw_guardrail_table`).*

| Guardrail | Fires when | Fail-open / closed | Known gap |
|---|---|---|---|
| Pydantic `JobRequest` validation | `arm` time, before any side effect | Closed — an invalid request never creates a job | None — the one guardrail already proven end to end |
| Catalyst Center instance must exist in registry ([ADR-0007](../adr/0007-catalyst-center-instance-registry-and-per-instance-credentials.md)) | `arm`/`list-templates`/`preview`/`status`/`fire` | Closed — unknown key, clean `HelperError` | `fire` catches this separately (`configuration_error`, not a bare abort — the instance this job was armed against may be gone by the time it fires) |
| Exactly one tag, exactly one online device ([ADR-0011](../adr/0011-template-tag-required-single-device-hardcode.md)) | `arm` time (validate) AND `fire`/`deploy` time (real) | Closed — four named guards (`no_template_tag`, `ambiguous_template_tag`, `zero_online_devices`, `multiple_target_devices`), never guesses | Hardcoded to exactly one device; re-verified against the real host 2026-12-25 — holds for every template in production today |
| Deploy confirmed via status poll, not POST alone ([ADR-0013](../adr/0013-deploy-post-and-poll-real-shape.md)) | `fire`, after `deploy()` returns | Closed — a non-`SUCCESS` terminal value, or the poll budget running out, both write `failed`, never silently `completed` | Poll budget (60s) untested against a genuinely slow or hung deploy |
| Occurrence claim mutex ([ADR-0003](../adr/0003-initial-job-account-and-ha-scoping.md)) | `fire`, before any Catalyst Center call | Closed — `O_CREAT\|O_EXCL`, atomic, never fires the same occurrence twice | None known |
| Late-start tolerance ([ADR-0002](../adr/0002-no-catchup-firing-on-missed-window.md)) | `fire`, before claiming | Closed — outside tolerance writes `missed`, never a stale catch-up run | None known |

## Why no deny-list

ADR-0011's tag-to-single-device resolution already narrows every job
to exactly one, specific, tool-owner-tagged device per template —
there is no broader candidate pool left for a deny-list to filter,
unlike `obj_fw_block`'s own canary/exclusion model (which exists
precisely because that tool's own device selection is *not* already
narrowed this tightly upstream). See
[ADR-0021](../adr/0021-no-deny-list-snapshot-rollback-or-negative-molecule-scenario.md).

## Why no negative Molecule scenario

This tool has no Ansible role at all
([ADR-0003](../adr/0003-initial-job-account-and-ha-scoping.md)/
[ADR-0006](../adr/0006-authentication-architecture-master-credential-and-helper-mediated-access.md),
`python_helper` kind) — Molecule tests a role's own task execution,
which doesn't exist here. Every guardrail above is proven instead by
`tests/test_helper_dispatch.py`/`tests/test_helper_cc_client.py`'s own
pytest coverage, the verification tier
[ADR-0017](../adr/0017-testing-against-workdir-without-touching-production.md)
already established for this tool.
