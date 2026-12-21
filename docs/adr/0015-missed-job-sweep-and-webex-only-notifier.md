# ADR-0015: Missed-job sweep + Webex-only notifier (M5) — `gnoc-service`, watermarked, single-alert-source

- **Status:** Accepted, tool-owner-directed 2026-12-21, pre-implementation.
  Closes [ADR-0002](0002-no-catchup-firing-on-missed-window.md)'s own
  open TODOs (the sweep's cadence and grace-period length, left
  unset there "until the executor itself is built and its own typical
  deploy-duration-plus-polling time is known") — ADR-0002's body is
  left as the original record; this ADR is what actually resolves
  those two items, not an edit to it. Builds on
  [ADR-0003](0003-initial-job-account-and-ha-scoping.md) (`gnoc-service`
  scoping), [ADR-0004](0004-recurring-jobs-and-template-owned-switches.md)/
  [ADR-0005](0005-recurring-only-v1-defer-one-shot-and-run-now.md)
  (recurrence-based occurrence math), [ADR-0008](0008-vault-backed-credentials-and-privilege-split-execution.md)
  (why `gnoc-service` has no sudo rights), [ADR-0012](0012-dedicated-vault-pass-not-shared.md)/
  [ADR-0014](0014-sealed-vault-pass-systemd-creds-vault-openbao-fork-point.md)
  (the vault-pass this milestone's own new credential file reuses, not
  re-derives).
- **Date:** 2026-12-21.
- **Owner:** see README.md's own Owner section (TODO once assigned).

## Context

M5 — "missed-job sweep + notifier" — was the last of this tool's seven
milestones with nothing built at all (`docs/ROADMAP.md`). ADR-0002
already decided the *shape* two months earlier: a missed occurrence
must be visible, never silently skipped, and never fired late as a
catch-up run. It deliberately left three things open: the sweep's own
implementation, its cadence, and its grace-period length — "TODO once
the executor itself is built and its own typical deploy-duration-plus-
polling time is known, so the grace period isn't guessed ahead of
having that number." That's now true: `v0.1.2` completed and was
fully verified on the real host 2026-12-17/18 – 2026-12-21, so real
numbers exist to derive from instead of guessing (Decision item 3).

Scoping this directly with the tool owner (2026-12-21) before writing
any code (doc 11 §11.0.1's "discuss complex features before building"
gate) surfaced several points worth recording, not just the final
answer:

- **v1 is deliberately narrow.** The tool owner's explicit instruction,
  after an initial wider proposal (alerting on every non-happy-path
  outcome, or even `completed` too) was walked back: "we don't want to
  perform any action apart from alert on a missed job." No retry, no
  catch-up fire (already forbidden by ADR-0002), no Webex alert on
  `rejected`/`credential_invalid`/`configuration_error`/`failed`/
  `completed`, no "stuck executor" detection. Exactly one new Webex
  message type.
- **The sweep account was proposed wrong the first time, and corrected
  against the real code, not just doc 14's prose.** `netauto-svc` was
  the first recommendation, made before checking either doc 14 in full
  or this tool's own real permissions. Checking both: doc 14 §14.4
  states `netauto-svc` "still never executes anything without going
  through [the] sudo mechanism (that part is unchanged and
  load-bearing)" — a standalone systemd timer running directly as
  `netauto-svc` breaks that invariant outright. Separately,
  `scheduling/units.py:116` shows the fire-time units already run as
  `User=gnoc-service`, and README step 4b documents `var/` (jobs,
  claims, audit log — everything the sweep needs to read **and
  write**) as owned `gnoc-service:gnoc-service` with read+write;
  `netauto-svc` only holds a **read-only** ACL grant there. A sweep
  running as `netauto-svc` would need a brand-new write grant on a
  path it has no other reason to write to. `gnoc-service` needs
  nothing new at all.
- **Webex bot/room: reuse, not a new one.** Confirmed directly with the
  tool owner rather than assumed — this tool posts into the same
  bot/room `aws_prefix_update`/`obj_fw_block` already use, not a
  dedicated one.
- **Syslog forwarding ships in the same milestone, but is reuse, not a
  second design decision.** Doc 13 already fully specifies the wire
  format and `send_syslog.py`'s own shape; `netbox`/`aws_prefix_update`/
  `obj_fw_block` have each already vendored and wired it in. Whether to
  ship it alongside M5 was asked (vs. deferring it as its own item) —
  the tool owner chose to ship it together, since there was nothing
  left to design, only to copy.

## Decision

1. **New systemd service+timer pair**,
   `deploy/systemd/catalyst-job-missed-sweep.{service,timer}`,
   `User=gnoc-service`, `NoNewPrivileges=true` (this unit makes no sudo
   call anywhere in it, same reasoning `scheduling/units.py`'s own
   comment already documents for the fire-time units — doc 14 §14.10's
   hardening note). `OnCalendar=*:0/5` — **5-minute cadence**, closing
   ADR-0002's own open "cadence... TODO." Reads the vault-pass the
   same already-built way `fire` does:
   `LoadCredentialEncrypted=vault_pass:/etc/catalyst-center-automation-svc/vault_pass.cred`
   (ADR-0014) — not a new mechanism, needed here to decrypt item 6's
   new credential file.
2. **Detection, one tick at a time:**
   - For every job id under `var/jobs/` (`store.load_all_job_ids`),
     load its `JobRequest` (`store.load_job`) and its `job_status()`.
   - `window_end = now - grace_period`, further clamped to the job's
     own `stopped` timestamp (from `audit_log.events_for_job`) if
     `job_status() == "stopped"`. **Without this clamp, every
     occurrence after a stop would wrongly alert as missed** —
     `_handle_fire`'s own `skipped` path (already-stopped jobs) writes
     no audit event at all, and `stop` does not disable the generated
     timer unit (`dispatch.py:286`'s own known gap), so the recurrence
     math alone would keep expecting occurrences long after the job
     was actually stopped.
   - `window_start` = the watermark (item 5).
   - `scheduling.calendar.expected_occurrences(request.recurrence,
     window_start, window_end)` — the existing helper, unchanged, no
     new occurrence math.
   - For each expected occurrence, check whether any audit record for
     that `job_id` shares its `occurrence_time`. Every outcome written
     after `fired` already carries this field —
     `fired`/`completed`/`configuration_error`/`credential_invalid`/
     `rejected`/`failed` (`helper/dispatch.py` lines 331-447) — so this
     is a plain key lookup against the existing audit log, not new
     plumbing. None found at all for that occurrence → genuinely
     missed (covers both "the timer never fired because the VM was
     down," ADR-0002's original case, and any other reason `fire` was
     never invoked for that instant).
3. **Grace period: 10 minutes** — `FIRE_TOLERANCE`
   (`helper/dispatch.py:55`, already 5 minutes) plus a 5-minute buffer.
   Derived from the executor's own real, already-in-code numbers, not
   guessed — closing ADR-0002's own second open TODO.
4. **The sweep is the only thing that ever sends a Webex message —
   the existing late-start guard is left exactly as it is.**
   `_handle_fire`'s own reactive `missed` write
   (`dispatch.py:316-321`) has no `occurrence_time` field — it can't,
   `resolve_occurrence` already returned `None` by the time it runs.
   That write stays a real audit record and nothing more; it never
   triggers an alert directly. The sweep, on its own next tick,
   independently finds the same gap (no outcome event for that
   occurrence) and is what actually sends the one Webex message and
   writes its **own** keyed `missed` record (`occurrence_time`
   included this time). That keyed record is what the *next* tick's
   own lookup in item 2 already recognizes as "handled" — no second
   alert, by construction, with no separate dedup logic needed.
   Deliberately **not** adding `occurrence_time` to the guard's own
   write: doing so would make the sweep treat that occurrence as
   already resolved and skip alerting on it at all, the opposite of
   what's wanted.
5. **A persistent watermark, not a bounded lookback window.**
   `var/sweep_watermark.json` — one file, inside the already-existing,
   already-shared `var/` tree (`/opt/automation/shared/
   catalyst_job_scheduler/var/`), owned `gnoc-service` like everything
   else there, holding one ISO timestamp: "swept up to, as of the last
   successful tick." The very first run initializes this to **now**,
   not backfilled to each job's own `armed` time — backfilling would
   replay every historical gap for every job still on disk in a single
   first tick, a real alert storm for anything armed with a long
   history. Chosen over a bounded lookback window specifically because
   ADR-0002's sweep exists for the VM-down case: a bounded window is
   blind to any outage longer than the window itself, while a
   watermark has no such ceiling and costs exactly one small file.
6. **Webex credential: reuse the fleet's bot/room, this tool's own
   copy of it.** `authentication/webex_notify.yml` (+ `.example.yml`) —
   `webex_bot_token` vault-wrapped, `webex_room_id` plain, the same
   mixed-file shape `authentication/netbox_auth.yml` already uses, the
   *value* copied from the same bot/room `aws_prefix_update`/
   `obj_fw_block` already post into (never a cross-repo read — each
   tool keeps its own copy, doc 15 §15.2(b)). Added to
   `scripts/deploy.sh`'s existing "Narrowing credential-bearing paths"
   step (`root:catalyst-job-vault`, no "other" access) alongside the
   two files already there. No new group membership needed —
   `gnoc-service` is already a `catalyst-job-vault` member, confirmed
   on the real host (`tshoot/log_output.txt`'s own functional probes).
   A plain `requests.post()` against Webex's Messages API — `requests`
   is already a dependency (`cc_client.py`), and no TLS-policy wrapping
   is needed (`helper/tls_policy.py`'s CA-bundle toggle is specifically
   for Catalyst Center's internally-signed server; Webex's own API is
   public-CA-signed).
7. **Alert scope: missed-job only, v1.** Exactly one Webex message
   type: a job missed its scheduled occurrence. No Webex message on
   `completed`/`rejected`/`credential_invalid`/`configuration_error`/
   `failed` — those stay syslog-only (item 8). Wording deliberately
   departs from ADR-0002's own original "reschedule manually" text —
   that phrasing doesn't fit a *recurring* job, whose next occurrence
   fires on its own regardless of this one being missed; exact copy is
   a build-time detail, not fixed by this ADR.
8. **Syslog forwarding ships in the same milestone, as reuse.** Vendor
   `scripts/send_syslog.py` (doc 13's own RFC 5424 format, already
   built three times in this program) and wire one inline, best-effort
   call into `jobstore/audit_log.py:append_event` — the same pattern
   `netbox/scripts/audit_log.py` already uses: a subprocess call gated
   by `SYSLOG_HOST`/`SYSLOG_PORT`/`REPORTING_HOST` env vars, a silent
   no-op if any are unset. Forwards the exact serialized line
   `append_event` already returns, per that function's own docstring
   commitment (`audit_log.py:68-70`) — every audit action, not just
   `missed`. Unrelated to item 7's Webex-scope restriction; syslog
   doesn't page anyone.
9. **Explicitly out of scope, considered and deferred, not
   forgotten:**
   - A "stuck executor" check (`fired` with no closing outcome past
     the deploy-poll budget) — dropped per the tool owner's "nothing
     apart from alert on a missed job."
   - The registry-refresh "adopt-and-notify" gap (`dispatch.py:509` —
     a changed Catalyst Center `base_url` applied with no notice
     today) — unrelated to the missed-job sweep specifically, deferred
     to its own later item.

## Alternatives considered

- **`netauto-svc` running the sweep directly** — the first proposal,
  corrected mid-scoping once checked against doc 14 §14.4 and this
  tool's own real `var/` ownership (Context). Rejected: breaks the
  "`netauto-svc` only ever runs through the sudo path" invariant and
  would need a new write ACL `gnoc-service` doesn't.
- **A fourth, brand-new dedicated service account just for the
  sweep** — considered, rejected: no distinct blast-radius benefit over
  `gnoc-service`, which already has exactly this access (no sudo
  rights at all, ADR-0003/ADR-0008) and nothing more; a new account
  would be unjustified complexity for an identical access profile.
- **A new, dedicated Webex bot/room for this tool** — considered,
  rejected in favor of reusing the fleet's existing one; no stated
  reason to isolate this tool's alerts into a separate channel.
- **Timestamp-proximity matching between the guard's reactive write and
  the sweep's own detection**, to avoid a hypothetical double-alert —
  considered during scoping, dropped once the "sweep is the sole
  alerter" design (Decision item 4) made a double-alert impossible by
  construction, with no extra matching logic needed.
- **A bounded lookback window instead of a watermark** — considered,
  rejected: blind to any VM-down outage longer than the window, which
  is precisely the scenario ADR-0002's sweep exists to catch.
- **Alerting on `completed` (or the full outcome set) too** — raised
  during scoping, explicitly narrowed back to missed-only per direct
  tool-owner instruction.

## Consequences

- New files: `deploy/systemd/catalyst-job-missed-sweep.{service,timer}`,
  a new sweep module (exact location/name a build-time detail, not
  fixed here), `authentication/webex_notify.yml` + `.example.yml`,
  vendored `scripts/send_syslog.py`.
- `jobstore/audit_log.py:append_event` gains an inline, best-effort
  syslog-forward call (env-var gated, same pattern as `netbox`).
- `scripts/deploy.sh`'s credential-narrowing step gains
  `authentication/webex_notify.yml`.
- `var/` gains one new file, `sweep_watermark.json`, written only by
  the sweep, under the account that already owns that directory.
- ADR-0002's own open cadence/grace-period TODOs are closed here (5
  min / 10 min) — its body stays the original record; this ADR is the
  resolution, per doc 06 §6.2's "never edited after acceptance."
- `docs/pipelines/missed-job-sweep.md` and the `docs/architecture.md`/
  diagram updates doc 11 §11.3 requires are build-time deliverables,
  not drafted by this ADR.
- README's "Audit log"/"Syslog forwarding" sections (currently both
  say "not built, M5") need updating once the code lands — also not
  done here.
- Test coverage needed before this is considered built: watermark
  first-run/advance behavior, the stop-timestamp clamp, the grace-
  period boundary (exactly 10:00 vs. 9:59 past an expected occurrence),
  occurrence-time matching against each real outcome action, and the
  syslog best-effort no-op-when-unset path.
