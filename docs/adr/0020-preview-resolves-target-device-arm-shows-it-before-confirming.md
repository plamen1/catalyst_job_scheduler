# ADR-0020: `preview` resolves (and rejects on) the target device; `arm` shows it before confirming

- **Status:** Accepted, tool-owner-directed 2026-12-25, implemented in the
  same session. Builds on [ADR-0011](0011-template-tag-required-single-device-hardcode.md)
  (the exactly-one-device resolution this ADR exposes earlier, not
  changes) and [ADR-0019](0019-resolved-device-template-name-human-schedule-and-active-only-list.md)
  (the `ResolvedTarget`/`template_name` plumbing this reuses as-is).
- **Date:** 2026-12-25.
- **Owner:** see README.md's own Owner section (TODO once assigned).

## Context

The tool owner, directly: "I was under the impression when arming the
job the devices that were part of the tag which is applied to the
template would get resolved and displayed similarly like aws_prefix
inventory resolve before proceeding with the question to arm the
service indefinitely."

Checked against the real code before building anything, per doc 11
§11.0.1:

- `netauto`'s own `preview` Typer command's docstring already claimed
  "Preview a template's rendered CLI against its own resolved target
  device" — but `helper/dispatch.py::_handle_preview` never called
  `resolve_target_device()` at all. It only called
  `cc_client.preview()` (Catalyst Center's `cliPreview` endpoint via
  `_resolve_template_params()`), which fills in the template's 4 CLI
  variables and renders CLI content with **zero device I/O**. The
  docstring was aspirational, not a description of what the code did.
- `resolve_target_device()` (ADR-0011) was called in exactly two
  places, both after the point a confirmation would matter: once
  inside `_handle_arm` (to validate the template/tag/device resolve,
  but the job was already about to be created — the operator only ever
  saw the resolved device later, via `list-jobs`), and once inside
  `deploy()` at fire time.
- `netauto`'s own `arm` Typer command's confirmation prompt
  (`"Arm template '{template_id}' on '{catalyst_center}' to run ...,
  indefinitely until stopped?"`) never named a device at all — an
  operator confirming an indefinite recurring job had no way to see
  which device it would actually run against before answering "yes."
  `aws_prefix_update`'s own `_resolve_and_confirm_aws_prefix_target`
  already established the opposite pattern for that tool: resolve the
  real target, show it, *then* ask "Continue with this target?" — doc
  01 §1.3's "never confirm blind" convention, confirmed already in
  place for fw/aws_prefix but never built for `catalyst_job`.

## Decision

1. **`_handle_preview` now resolves the target device FIRST, same rule
   `arm` enforces, before rendering any CLI content.** It calls
   `ctx.cc_client.resolve_target_device()` (ADR-0011/ADR-0019's
   `ResolvedTarget`) before `ctx.cc_client.preview()`'s own CC-side
   `cliPreview` call — a misconfigured template/tag is now rejected
   immediately, without ever making the (documented side-effect-free,
   but still real) `cliPreview` PUT call at all.
2. **`preview`'s return shape changed** from the bare `cliPreview`
   response to `{"template_name": ..., "resolved_device": ...,
   "preview": <the same cliPreview response as before>}` — the
   template's own human name and resolved device, read off the same
   `ResolvedTarget` ADR-0019 already introduced, alongside the
   unchanged CLI rendering.
3. **`netauto`'s own `arm` command now calls `preview` via a new
   `_resolve_catalyst_job_target()` helper immediately after
   `catalyst_center`/`template_id` are known — before any schedule
   prompt, and before the confirmation itself.** Mirrors
   `_resolve_and_confirm_aws_prefix_target`'s own shape and reasoning
   as closely as this domain's `python_helper` kind allows: no separate
   throwaway "resolve" verb exists here (unlike aws_prefix's dedicated
   `resolve` tag) because `preview` already resolves the device as part
   of its own one dispatch now. Prints `"This will target device: {X}
   ({template name})"`, then folds both into the confirmation prompt's
   own text: `"Arm template '{template_name}' on device
   '{resolved_device}' ({catalyst_center}) to run {frequency} at
   {time} {timezone}, indefinitely until stopped?"`.
4. **Always runs — with or without `--yes`** — same reasoning
   `_resolve_and_confirm_aws_prefix_target` documents: a scripted/
   scheduled arm's own console output should still record which device
   it targeted, not only an interactive one. A rejection here exits
   cleanly before any schedule is ever asked about, let alone a job
   created — `arm`'s own server-side resolve (inside `_handle_arm`)
   still runs too and still enforces the real guarantee; this is a
   client-side, display-only preview of the same answer, accepted as a
   small, inherent TOCTOU gap (the device could theoretically change
   state in the seconds between this preview and the real arm
   dispatch) — identical in kind to the gap `aws_prefix_update`'s own
   resolve-then-confirm step already accepts.

## Alternatives considered

- **A new, separate "resolve"-only verb (no CLI render), mirroring
  aws_prefix's own dedicated `resolve` tag exactly** — considered, to
  spare `arm` the one extra `cliPreview` PUT call that comes along for
  free by reusing `preview` (`_handle_arm` itself never calls
  `cliPreview` — only `deploy()` does, at fire time — so this would be
  the first time anything calls it during `arm`). Rejected in favor of
  reusing `preview`: its own docstring already promised this exact
  behavior, the verb already exists and is already wired through
  `netauto`/`netauto_bridge`/`helper/cli.py`, and Cisco documents
  `cliPreview` as side-effect-free — adding a second verb purely to
  avoid one already-accepted-as-safe API call was judged not worth the
  extra surface area.
- **Only fix the `preview` docstring/behavior, leave `arm`'s
  confirmation untouched** — rejected; this was the tool owner's
  explicit, literal ask ("displayed... before proceeding with the
  question to arm"), not just a docstring-accuracy fix.
- **Show the full rendered CLI preview content inline in `arm`'s own
  confirmation step** — rejected for this round; the device/template
  name line is what was explicitly asked for, the standalone `preview`
  command remains available for anyone who wants to inspect the full
  CLI content separately, and printing a possibly-long, unbounded CC
  response on every single arm was judged noisier than useful by
  default.

## Consequences

- `helper/dispatch.py::_handle_preview`'s return shape changed —
  `template_name`/`resolved_device` added, the old CLI-render payload
  now nested under `"preview"`. Any existing caller reading the bare
  `cliPreview` fields directly off the top level breaks; the only
  caller is `netauto`'s own `preview`/`arm` commands, both updated here.
- `netauto/src/netauto/cli.py` gains `_resolve_catalyst_job_target()`;
  `arm`'s own confirmation text changed to name the resolved device.
- A misconfigured template/tag is now caught (and reported, with the
  real guard reason) before any schedule prompt is even asked, not only
  after a job is created or at the very end of request-building.
- `arm` now always makes one additional live Catalyst Center round trip
  (the resolve `GET` chain `preview` already makes) before its own
  existing server-side resolve — a deliberate, accepted doubling, same
  reasoning `_resolve_and_confirm_aws_prefix_target`'s own module
  docstring already gives for aws_prefix/fw's identical tradeoff.
- Real-host-unverified: this session's work was verified only via the
  existing test suite (netauto 405 tests, catalyst_job_scheduler 395
  tests, both green) and `black`/`mypy`/`bandit` on this repo's side —
  no real Catalyst Center call was made to confirm `preview`'s new
  resolve-then-render ordering end to end.
