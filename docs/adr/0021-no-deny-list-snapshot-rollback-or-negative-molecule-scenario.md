# ADR-0021: No protected-device deny-list, pre-change snapshot/backup, automated rollback, or negative Molecule scenario

- **Status:** Accepted, tool-owner-directed 2026-12-25.
- **Date:** 2026-12-25.
- **Owner:** see README.md's own Owner section (TODO once assigned).

## Context

[ADR-0001](0001-no-approval-gate-prime-parity.md) lists a protected-device
deny-list and a dry-run/preview step as the guardrails standing in for
the approval gate this tool deliberately doesn't have. `docs/ROADMAP.md`'s
T2 section additionally tracked a pre-change snapshot/backup, an
automated rollback mechanism, and a negative Molecule scenario proving
every guardrail actually rejects what it claims to, as open TODOs.

Tool owner, directly, reviewing T2's own open-item list: none of these
four are applicable to this tool and none are being built.

## Decision

1. **No protected-device deny-list.** ADR-0011's tag-to-single-device
   resolution already narrows every job to exactly one, specific,
   tool-owner-tagged device per template — there is no broader
   candidate pool for a deny-list to filter down, unlike
   `obj_fw_block`'s own canary/exclusion model, which exists precisely
   because that tool's device selection is NOT already narrowed this
   tightly upstream.
2. **No pre-change snapshot/backup.** Not building a snapshot/restore
   mechanism around Catalyst Center's own template deploy.
3. **No automated rollback.** README.md's "Rollback procedure" TODO is
   removed, not filled in — there is no rollback model for this tool.
   An operator who needs to undo a pushed template does so by arming
   (or running) the inverse template through the normal `arm` path,
   same as any other change; this tool does not track a special
   "undo" relationship between templates.
4. **No negative Molecule scenario.** Consistent with
   [ADR-0017](0017-testing-against-workdir-without-touching-production.md):
   this tool has no Ansible role at all (ADR-0003/0006, `python_helper`
   kind) — Molecule tests a role's own task execution, which doesn't
   exist here. The guardrails that do exist (schema validation,
   registry lookup, ADR-0011's tag/device resolution, ADR-0013's
   confirmed-completion poll) are proven by `tests/test_helper_dispatch.py`
   and `tests/test_helper_cc_client.py`'s own pytest coverage instead —
   the same tier ADR-0017 already established as this tool's real
   verification layer.

## Alternatives considered

- **Build a deny-list keyed off the resolved device anyway, as a second,
  independent check** — rejected; ADR-0011's tag resolution already is
  that check, by construction (one tagged device, chosen deliberately
  by whoever tags it in Catalyst Center) — a second list would just be
  a duplicate, harder-to-maintain copy of the same constraint.
- **Keep these as open ROADMAP TODOs rather than explicitly closing
  them** — rejected, per this project's own decision/finding-split
  discipline: an item the tool owner has actually decided against
  doesn't belong on a list of things still waiting to be built.

## Consequences

- `docs/ROADMAP.md`'s T2 section no longer lists these four items at
  all (previously `[ ]` TODOs) — their removal, and the reasoning
  above, are the ROADMAP's only remaining trace of this decision,
  pointing back here.
- `docs/adr/0001-no-approval-gate-prime-parity.md`'s own Decision item
  3 (listing the deny-list and dry-run/preview as substitute
  guardrails) is unchanged in its own body — see this ADR's own
  Consequences, not a retroactive edit of 0001's historical record —
  but its deny-list bullet is superseded by this ADR: the dry-run/
  preview guardrail stays real and built; the deny-list does not exist.
- `docs/pipelines/guardrails.md` (once written, doc 11 §11.3) lists
  only the guardrails that actually exist — it does not carry a
  deny-list/snapshot/rollback row with a "not built" note, since none
  of the three are planned work.
