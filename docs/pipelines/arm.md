# Pipeline: arm

## What it does

Creates a new recurring job: validates the request, resolves (and
shows) the real target device **before** asking for confirmation
([ADR-0020](../adr/0020-preview-resolves-target-device-arm-shows-it-before-confirming.md)),
writes the job definition + `armed` audit event, installs and enables
the job's own systemd timer, and posts a best-effort Webex alert. This
is the only path that creates a job — there is no separate "schedule"
or "run now" verb (recurring-only v1,
[ADR-0005](../adr/0005-recurring-only-v1-defer-one-shot-and-run-now.md)).

## Execution flow

![Pipeline: arm - resolve target device, confirm, validate, guardrail, create job, enable timer, notify](../images/arm-pipeline-flow.png)

*Source: [`docs/diagrams/generate_diagrams.py`](../diagrams/generate_diagrams.py) (function `draw_arm_pipeline`).*

### Resolve and confirm (netauto, before any sudo call)

`netauto catalyst_job arm --catalyst-center ... --template-id ...`
(interactively prompted when flags are omitted). Immediately after
`catalyst_center`/`template_id` are known — before any schedule prompt,
before the confirmation itself — `_resolve_catalyst_job_target()`
(`netauto/src/netauto/cli.py`) calls this tool's own `preview` verb via
`run_capture()`. `preview` itself resolves (and rejects on) the target
device first, then renders the CLI, returning
`{"template_name", "resolved_device", "preview"}`. `netauto` prints
`"This will target device: {device} ({template name})"` and folds both
into the confirmation text: `"Arm template 'X' on device 'Y' (dc) to
run {frequency} at {time} {timezone}, indefinitely until stopped?"`.
**Always runs, with or without `--yes`** — same reasoning
`_resolve_and_confirm_aws_prefix_target` documents for `aws_prefix_update`:
a scripted/scheduled run's own log should still record which device it
targeted. A rejection here (misconfigured template/tag, or Catalyst
Center unreachable) exits cleanly before any schedule is ever asked
about, let alone a job created.

### Dispatch (`sudo -u root helper arm --request '<JobRequest JSON>'`)

Only `arm`/`stop` re-escalate through `sudo` at all (ADR-0003's
privilege boundary — writing a systemd unit needs root).

1. **`_handle_arm`** (`helper/dispatch.py`) stamps `requester` from
   `$SUDO_USER` (never taken from the caller's own payload, even if
   present) and validates the full payload as a pydantic `JobRequest`.
2. **`cc_client.resolve_target_device()`** ([ADR-0011](../adr/0011-template-tag-required-single-device-hardcode.md)) —
   the same live call `netauto`'s own pre-confirmation `preview` just
   made, run again here as the real, server-side guarantee (the
   `netauto`-side preview is a client-side, display-only convenience;
   this is the guardrail that actually counts). Rejects on no/ambiguous
   tag, or zero/multiple online devices — no job, no unit, no audit
   write yet if this rejects.
3. **`request.model_copy(update={"resolved_device", "template_name"})`** —
   captured, not discarded (doc 17/[ADR-0007](../adr/0007-catalyst-center-instance-registry-and-per-instance-credentials.md)),
   so every downstream read of this job (list-jobs, stop, the missed-job
   sweep, Webex messages) can show the real device/name without a
   second live call.
4. **`store.create_job()`** writes `var/jobs/<job_id>.json` (atomic
   temp-write + `os.replace`) and appends the `armed` audit event.
5. **`unit_install.write_job_units()` + `enable_job_timer()`** — writes
   the fixed `.timer`/`.service` pair under `/etc/systemd/system`, then
   `daemon-reload` + `enable --now`. **Real-usage-caught gap
   (2026-12-24)**: writing the unit files alone does not make systemd
   act on them — `enable_job_timer()` already existed but nothing ever
   called it, so every armed job's timer sat `disabled`/`Trigger: n/a`
   forever until this was fixed.
6. **`webex_notify.send_armed_alert()`** (best-effort, gated by
   `config/webex_notify.yml`'s `notify_actions`) — only after the timer
   is actually live, same "don't notify on a half-finished arm"
   reasoning as step 5.

## Known limitations

- **TOCTOU gap, accepted**: the device could theoretically change
  state in the seconds between `netauto`'s own pre-confirmation
  `preview` call and `_handle_arm`'s real resolve — identical in kind
  to the gap `aws_prefix_update`'s own resolve-then-confirm step
  already accepts, and `arm`'s own server-side resolve (step 2 above)
  still runs and still enforces the real guarantee either way.
- `arm` now always makes one additional live Catalyst Center round
  trip (the `preview` call from `netauto`) before its own existing
  server-side resolve — a deliberate, accepted doubling
  ([ADR-0020](../adr/0020-preview-resolves-target-device-arm-shows-it-before-confirming.md)).

## What this does NOT do

- Does not check `managementState` or anything beyond
  `reachabilityStatus == "Reachable"` when resolving the target device
  — see ADR-0011's "Still open" section.
- Does not show the full rendered CLI preview content in the
  confirmation — only the device/template name line. The standalone
  `preview` command remains available for anyone who wants the full
  content.
