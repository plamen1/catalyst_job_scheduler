# ADR-0018: Real-human `who` attribution + widened, config-driven Webex scope

- **Status:** Accepted, tool-owner-directed 2026-12-24, implemented in the
  same session. Supersedes [ADR-0015](0015-missed-job-sweep-and-webex-only-notifier.md)
  Decision items 4 and 7 (doc 06 §6.2 — ADR-0015's own body stays the
  original record; this ADR is the resolution, not an edit). Builds on
  [ADR-0006](0006-authentication-architecture-master-credential-and-helper-mediated-access.md)
  item 7 (`requester`'s own sudo-verified, never-caller-supplied trust
  model — `who` is a deliberately *different*, weaker guarantee, not a
  replacement for it), [ADR-0008](0008-vault-backed-credentials-and-privilege-split-execution.md)
  (the `netauto_bridge` root-mediation split this ADR's capture point
  sits inside), and [ADR-0016](0016-webex-room-id-and-syslog-destination-split-to-plain-config.md)
  (the plain-config precedent `notify_actions` reuses).
- **Date:** 2026-12-24.
- **Owner:** see README.md's own Owner section (TODO once assigned).

## Context

The tool owner, directly, after `v0.1.14` shipped the arm/stop timer
fixes:

> "When creating the arm and stop job make sure when outputing the
> job_id to also add the user_id from the local machine that created
> it. Make sure that's also a piece of information that gets reported
> via SYSLOG and WEBEX. We need to make sure we update webex chat on
> arm/fire/stop/expire. Anything else we should report on?"

Two separate problems hid behind "add the user_id":

- **`requester` has always read `netauto-svc`, never a real human, by
  construction.** Tracing the full call chain end-to-end (human →
  `sudo -u netauto-svc` via `netauto`'s own wrapper → `netauto-real` →
  `netauto_bridge/cli.py` → for `arm`/`stop` only, a SECOND `sudo -u
  root` hop into this repo's own helper): the real human's identity
  (`$SUDO_USER`) survives the FIRST hop (`netauto`'s own
  `netauto-launcher.sh` explicitly re-exports it) but is lost at the
  SECOND — `deploy/sudoers.d/netauto-svc` deliberately carries no
  `SETENV` ("letting the caller pass environment variables through
  sudo ... would be ... forged attribution"). `requester` is stamped
  from whichever OS identity actually invoked that second `sudo` call,
  which is always `netauto-svc` itself. This is correct, working-as-
  designed behavior for `requester`'s own purpose (ADR-0006 item 7:
  anti-impersonation of a privileged identity) — fixing it would
  require a field with a genuinely different trust model, not a
  change to `requester` itself.
- **`aws_prefix_update` already solved exactly this, fleet-wide.**
  Asked directly by the tool owner to check: `roles/common/tasks/
  main.yml` computes `actual_who: "{{ lookup('env', 'SUDO_USER') |
  default(lookup('env', 'USER'), true) }}"`, with its own comment
  explaining the identical problem ("once every netauto invocation
  re-execs via sudo as netauto-svc ... $USER is always netauto-svc").
  Automation-design doc 14 §14.5 confirms this is the **standardized,
  program-wide convention**, not tool-specific: the field is always
  named `who`, always sourced from `$SUDO_USER` with a `getpass`/`$USER`
  fallback, always asserted rather than verified.

Three checks were run against the real code before writing anything,
per doc 11 §11.0.1:

1. **Schema strictness.** `schema/models.py`'s `JobRequest` and
   `schema/schema.json` both use `extra`/`additionalProperties: false`
   — an undeclared field is rejected outright, not silently dropped.
   `who` must be a real, declared field.
2. **Version skew.** `netauto`'s own `schema_validate.py` reads this
   repo's `schema/schema.json` fresh from the live filesystem at
   `domain.repo_path` (never a vendored copy), and always runs
   *before* `netauto_bridge/cli.py` ever sees the request. Capturing
   `who` inside `netauto_bridge/cli.py` (this repo's own tag-pinned
   release) therefore carries zero cross-repo skew risk; capturing it
   inside `netauto`'s own `cli.py` instead would have required a
   coordinated `netauto` release and would have been the wrong layer
   regardless (see Alternatives).
3. **Syslog.** `jobstore/audit_log.py`'s `append_event` already
   forwards every action unconditionally via `forward_to_syslog` — no
   new plumbing needed; the only gap was *content* (every record
   simply never had a `who` key). Side finding, unrelated to this
   feature: syslog forwarding has never actually been configured on
   the real host at all (`config/syslog.json` presumably still
   placeholder) — this ADR does not change that.

A fourth risk was identified but could not be fully closed before
shipping: `helper/cli.py`'s `vault_pass_path` resolution for `arm`/
`stop` falls back to `bin/catalyst-job-vault-pass-script` (no
`CREDENTIALS_DIRECTORY`, since there's no systemd unit for these two
verbs) — this path has only ever been exercised from `netauto-svc`'s
own non-root context (`status`/`preview`/`list-templates`), never from
`arm`/`stop`'s own already-root context. Flagged here as **unverified
against the real host**, consistent with this project's practice of
shipping with explicit caveats rather than blocking on a check that
needs a real VM.

## Decision

1. **New field: `who`, not a `requester` change.** `schema/models.py`
   gains `who: Optional[str] = None` on `JobRequest`, validated by a
   shared `validate_who()` (bare-username allowlist: letters, digits,
   `.`, `_`, `-` only — closes both message-injection into Webex
   markdown and log-line forging in the RFC 5424 syslog line, same
   spirit as `justification`'s own Jinja-marker rejection, automation-
   design doc 14 §14.6). Optional so a job armed before this field
   existed still loads. **Payload-asserted, not sudo-verified** — the
   same, deliberately weaker trust model `aws_prefix_update`'s own
   `who`/`actual_who` carries, explicitly NOT the guarantee
   `requester` has (ADR-0006 item 7). This is a deliberate choice: the
   alternative (making `who` sudo-verified too) would mean either
   losing per-human attribution entirely again, or re-plumbing SETENV
   across the netauto-svc→root hop — explicitly rejected (see
   Alternatives) as reopening the exact forged-attribution risk that
   sudoers file's own comment exists to prevent.
2. **Captured in `netauto_bridge/cli.py`, not `netauto`'s own
   `cli.py`.** `build_command()` reads `os.environ.get("SUDO_USER")`
   (falling back to `getpass.getuser()` for a raw, non-sudo local-dev
   invocation) for exactly the two root-mediated verbs (`arm`/`stop`)
   and injects it into the outgoing request *before* the second sudo
   hop strips it. `netauto`'s own code changes become display-only
   (showing `who` in `list-jobs` output) — no capture logic needed
   there at all, and no netauto-side release is required for this
   repo's own fix to take effect.
3. **`stop`'s wire protocol gains an optional second positional.**
   `helper/cli.py`: `stop <job_id> [who]` (was `stop <job_id>` only,
   sharing `_POSITIONAL_JOB_ID_VERBS` with `fire` — now split out so
   `fire`'s own shape is untouched). `netauto_bridge/translate.py`
   mirrors this with its own optional-`who` branch, carved out of the
   all-required `_POSITIONAL_KEYS` mechanism rather than extending
   that mechanism to express "required except one key." `stop`'s own
   `who` is validated by hand in `_handle_stop` (reusing
   `validate_who()`) since it never passes through `JobRequest` at
   all — it's a per-call attribution (who issued *this* stop), never
   the job's own arm-time attribution, since a different human may
   stop a job than armed it.
4. **Webex scope widens from missed-only (ADR-0015 item 7) to eight
   actions, superseding items 4 and 7 of that ADR**: `armed`,
   `stopped`, `completed`, `failed`, `credential_invalid`,
   `configuration_error`, `rejected`, `missed`. Per the tool owner's
   explicit go-live framing: "in order to properly track and monitor
   the tool when it goes live it's important to receive information
   on arm/fire/stop/expire/miss... at a later point we could shrink
   the SYSLOG and WEBEX updates to only MISSED/ARM/STOP." `expired`
   is deliberately absent — there is no expiry-detection mechanism at
   all yet (deferred, its own task, confirmed again this session).
   "Fire" resolves to its **outcome**, not its claim: one Webex
   message per terminal status (`completed`/`failed`/
   `credential_invalid`/`configuration_error`/`rejected`), never for
   the intermediate `fired` claim event, and never for `missed` inside
   `_handle_fire` itself — ADR-0015 item 4's "the sweep is the only
   thing that ever sends a missed-job alert" stands **unchanged**; this
   ADR adds alert types, it does not add a second missed-alert source.
   Failure outcomes were an explicit tool-owner add ("Yes, add failure
   outcomes too") on top of the original missed/armed/stopped ask.
5. **Config-driven, not a code change, for the shrink-later plan.**
   `config/webex_notify.yml` gains a new, plain (non-secret, same
   ADR-0016 treatment as `webex_room_id`) `notify_actions` list —
   committed today with the full eight-action go-live set. `helper/
   webex_notify.py`'s new `load_notify_actions()` reads it, falling
   back to `DEFAULT_NOTIFY_ACTIONS` (the same eight) only when the key
   is absent entirely (an old file predating this ADR). The tool
   owner's own stated future step — "shrink to only MISSED/ARM/STOP"
   — is therefore a one-line config edit against the real host, never
   a code change or a release.
6. **Webex is best-effort everywhere, never allowed to block the real
   action.** A shared `_notify_webex()` helper in `helper/dispatch.py`
   checks `notify_actions`, decrypts the bot token (reusing
   `vault_credential.decrypt_webex_credential`, unchanged), sends, and
   catches `(CredentialDecryptError, WebexNotifyError)` into a
   `notify_error` string surfaced on the call's own return dict —
   never raised, matching `_handle_sweep`'s own established "never
   retried, never fails the caller" discipline. `arm`/`stop` only
   attempt a send after their own real work (unit enable/disable) has
   already succeeded, same ordering logic the real-usage timer fixes
   already established.
7. **Every audit record gains `who` where the job has one**, including
   `fired`/`missed` writes that get no new Webex alert — syslog/audit
   attribution and Webex-alert scope are two separate questions; this
   ADR widens both, but they don't have to move together, and the
   `fired`/late-start-guard `missed` writes only needed the former.
8. **Out of scope, still deferred:** expiry-detection (its own task,
   confirmed again this session), sudoers-level attribution
   verification for `who` (it stays payload-asserted, by design, per
   item 1), and real-host verification of the Webex credential-decrypt
   path under `arm`/`stop`'s own root-via-sudo context (flagged in
   Context, not resolved here).

## Alternatives considered

- **Fix `requester` itself** (e.g. add `SETENV SUDO_USER` to the
  netauto-svc→root sudoers grant) — rejected outright: that sudoers
  file's own comment already states this would be "arbitrary-code-
  execution-as-root, or forged attribution." `requester`'s existing
  guarantee (ADR-0006 item 7) is serving a correct, different purpose
  and must not be weakened to also serve this one.
- **Capture `who` inside `netauto`'s own `cli.py`** (where
  `getpass.getuser()` already sits, building the `requester` value) —
  rejected after confirming `netauto-real`'s own subprocess call
  already inherits `netauto-svc`'s full environment (including
  `$SUDO_USER`) with no action needed there; capturing it instead at
  `netauto_bridge/cli.py` keeps the whole feature inside one repo's
  own tag-pinned release, with zero netauto-side version-skew risk.
- **Naming the field `operator`** — an earlier draft of this design;
  corrected before any code was written, once `aws_prefix_update`'s
  own `who`/`actual_who` convention (and doc 14 §14.5's confirmation
  that it's fleet-wide, not tool-specific) was found. Using anything
  other than `who` would have created an unnecessary one-tool
  divergence from an already-standardized name.
- **Switching `stop` to the full `--request '<json>'` form**, matching
  `arm`, instead of a second optional positional — considered, as the
  most "consistent" option; rejected as a bigger, unnecessary wire-
  protocol change for a single optional field, when an additive
  positional keeps every existing `stop <job_id>` caller working
  unchanged.
- **Gating the missed-job sweep's own alert behind the new
  `notify_actions` config too** — considered for symmetry; rejected
  to keep ADR-0015's existing, already-shipped sweep behavior exactly
  as decided (item 4's "the sweep is the only thing that ever sends a
  Webex message" stays literally true, unconditionally), rather than
  making an already-working mechanism newly conditional on a config
  key with no stated reason to ever disable it specifically.

## Consequences

- `schema/models.py`/`schema/schema.json` gain `who` (optional,
  validated); `jobstore/store.py`'s `create_job` forwards it onto the
  `armed` audit event.
- `helper/cli.py`'s `stop` verb gains an optional second positional;
  `netauto_bridge/translate.py` and `netauto_bridge/cli.py` carry it
  through, the latter also performing the `$SUDO_USER` capture for
  both `arm` and `stop`.
- `helper/dispatch.py` gains a shared `_notify_webex()` helper and
  wires it into `_handle_arm`, `_handle_stop`, and `_handle_fire`'s
  five terminal-outcome branches; every audit write in this module now
  carries `who` where the job's own request has one.
- `helper/webex_notify.py` gains `load_notify_actions`,
  `send_armed_alert`, `send_stopped_alert`, `send_fire_outcome_alert`,
  and a shared `_post_message`/`_attribute` pair factored out of the
  original `send_missed_job_alert`; that function's own wording now
  prefers `who` over `requester`.
- `config/webex_notify.yml` gains the committed `notify_actions` list.
- `netauto`'s own `src/netauto/cli.py` needs a follow-up, display-only
  change (show `who` in `list-jobs`/arm/stop output) — not part of
  this repo's own release, tracked separately in `netauto`'s own
  ROADMAP/docs.
- README's Inputs table (doc 06 §6.1, generated from schema) and its
  Webex/syslog sections need updating to mention `who` and the widened
  alert scope — a build-time deliverable, not drafted by this ADR.
- Real-host-unverified: the Webex credential-decrypt path for
  `arm`/`stop`'s own root-via-sudo context (Context); syslog
  forwarding generally (pre-existing, unrelated to this ADR).
