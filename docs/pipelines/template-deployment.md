# Pipeline: the full device-system call walkthrough, start to finish

## Purpose

A side-by-side summary of every real call this tool makes to the
device management system, across both halves of a job's life — the
moment it's created, and the moment it actually runs — so it's clear
exactly what's checked, what's shown to the operator, and what's
actually applied to a device at each point.

## Scope

- This is not its own pipeline — it doesn't trigger, run, or produce an
  outcome on its own. It's a reference table alongside
  [arm](arm.md) and [fire](fire.md), which own the actual step-by-step
  operation and end states.
- The one fact this page exists specifically to make unmistakable:
  **arming a job and firing a job are two different outcomes.** Arming
  only registers a job for the future — no device is touched. Firing
  is the one point a device is actually changed.

## Operation

Not a single flow — see [arm's Operation](arm.md#operation) and
[fire's Operation](fire.md#operation) for the actual order each half
follows. This page instead lays out, step by step, what's checked,
what's shown to the operator, and what's actually changed, for each of
those two halves.

### Arm-time half — registers the job, no device push yet

**Outcome: a job is registered for future execution. No device is
touched during this half.**

| Step | What happens | What's shown to the operator | What's actually applied |
|---|---|---|---|
| 1 | Previews which device this would target, and confirms the template is valid, entirely by reading current information — nothing is changed | "This will target device: X (template)," shown as part of the confirmation question | Nothing — this step only reads, never writes |
| 2 | The target device is resolved again, independently, as the real, final guarantee (the preview above is a convenience display; this is the check that actually counts) | — | Nothing yet — a rejection here still creates no job |
| 3 | The job's own record is written down | — | A new job record is created and marked as armed |
| 4 | The job's own recurring schedule is installed and switched on | — | The job now runs automatically going forward |

### Fire-time half — the real device push

**Outcome: the configured change is actually deployed to the resolved
device, and the job's own schedule stays installed for its next
occurrence.**

| Step | What happens | What's shown to the operator | What's actually applied |
|---|---|---|---|
| 1 | The target device is resolved again, fresh — not reused from when the job was armed, since the device's real state may have changed since then | — | Nothing yet — a rejection here stops the run before anything is pushed |
| 2 | The values needed for this specific push are gathered | — | Nothing yet |
| 3 | The configured change is sent to the device | — | The real push — this is the one point a device is actually changed |
| 4 | The tool waits for, and reads, the device's own report of what happened | — | Nothing — this step only confirms; only an explicit success or failure is trusted, not just the push being accepted |
| 5 | The final outcome is recorded and a notification is sent | The outcome (succeeded, failed, rejected, etc.) | — |

## Execution

Not applicable here — see [arm's Execution](arm.md#execution) and
[fire's Execution](fire.md#execution).

## End states

Not applicable here — see [arm's End states](arm.md#end-states) and
[fire's End states](fire.md#end-states) for the actual outcomes each
half can end in.

---

Conflating the two halves above is the one mistake this page exists to
prevent: an operator watching arm succeed has **not** watched anything
push to a device yet. That only happens at the job's first scheduled
occurrence, with no supervised "run now" step in between.

### Technical references

[ADR-0020](../adr/0020-preview-resolves-target-device-arm-shows-it-before-confirming.md),
[ADR-0011](../adr/0011-template-tag-required-single-device-hardcode.md),
[ADR-0013](../adr/0013-deploy-post-and-poll-real-shape.md),
[ADR-0005](../adr/0005-recurring-only-v1-defer-one-shot-and-run-now.md).
