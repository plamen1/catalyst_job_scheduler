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

## Current maturity: pre-T1 — all 7 of 7 milestones built (M4 confirmed against a live deploy 2026-12-09; M7's `v0.1.2` completed and fully verified on the real host 2026-12-17/18 - 2026-12-21, first completed deploy this tool has had; M5 built 2026-12-21, see ADR-0015) - every milestone now has real code; T1 still blocked on documentation (see T1 checklist below). **2026-12-25, tool-owner scoping call**: M5's own real-host confirmation is not being pursued as a tracked blocker - the sweep's entire job is sending one Webex alert for a missed occurrence, no remediation action of any kind (no retry, no auto-stop, no catch-up fire, unchanged since ADR-0002/0015).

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
coverage; original 2026-10-28 baseline was 17).

Same day, the tool owner asked whether a `--request-approval`/
`--override`/`--request-id` gate (the `aws_prefix_update`/`fw` shape) was
needed to keep `netauto-operators` off raw sudo, and separately asserted
Catalyst Center does have a role-based API. Resolved by checking
`aws_prefix_update`'s own README: its no-sudo-for-operators guarantee
comes from `netauto`'s existing sudo-mediated re-exec into `netauto-svc`
(already true here too, unrelated to override/approval), while
`--request-approval`/`--override`/`--request-id` is a *separate*,
second-person Webex sign-off gate layered on top of that — reversing
[ADR-0001](adr/0001-no-approval-gate-prime-parity.md) would mean adding
that second thing, not the first. Tool owner's call: **defer the
approval-gate question**, build the initial recurring-only version
first, decide later. ADR-0001 is unchanged — nothing it recorded has
actually changed. The "owner" bullet in ADR-0006 item 7 was confirmed to
mean audit/Webex/syslog attribution only (the `requester` field,
surfaced in every notification), not execution identity — `gnoc-service`
remains the unit's own run-as account.

**Build started 2026-12-03** — seven milestones, each its own branch,
merged with tests and this file updated:

- [x] **M1 — pure scheduling logic** (`scheduling/calendar.py`,
      `scheduling/units.py`): `Recurrence` → `OnCalendar=` rendering,
      expected-occurrence enumeration (`expected_occurrences`/
      `next_occurrence` — what the future missed-job sweep and `list`'s
      "next run" display both need), job-id generation/validation, and
      the two fixed timer/service unit-file templates (`job_id`,
      `on_calendar`, and a fixed `helper_path` are the only
      substitutions — no operator free text ever reaches a unit file).
      Fully unit-testable with no systemd/sudo/Linux host — confirmed
      here, since this dev machine has none of those. Settles one thing
      ADR-0006 left open: the fire-time service unit runs as
      `gnoc-service` (ADR-0001/0003's execution identity), re-escalating
      to root through the same helper via its own `fire`-scoped sudoers
      line — not root directly, not `netauto-svc`. 31 new unit tests
      (60 total). `black`/`mypy`/`bandit` clean; `flake8`'s default
      79-column `E501` fails on this file the same pre-existing way it
      already does on `schema/models.py` — not a new gap, not fixed
      here (no `.flake8`/`setup.cfg` exists in this repo to adjust it).
- [x] **M2 — job store + audit log** (`jobstore/audit_log.py`,
      `jobstore/claims.py`, `jobstore/store.py`). Event vocabulary grew
      from the five already named (`armed`/`fired`/`missed`/`expired`/
      `credential_invalid`) to also include **`stopped`** (carries both
      the job's original `requester` and a separate `stopped_by` -
      "any operator can stop any job," tool-owner-confirmed 2026-12-03),
      **`completed`** (a per-device outcome after `fired` - without it,
      a crash mid-push is indistinguishable from success), and
      **`rejected`** (M4's switch-cap/deny-list guardrail rejections,
      `guard` field names which one - house `--msgid`-is-`action`
      convention, doc 13). `action`/`job_id`/`requester` are required
      by the writer itself, not left to each call site to remember.
      `claims.claim_occurrence()` is the real `(job_id, occurrence_time)`
      mutex (`os.open(O_CREAT|O_EXCL)` - atomic on Windows too, unlike
      `fcntl.flock`, so it's exercised here rather than deferred to a
      Linux host) - the audit log stays the human-readable record of
      *what* happened, the claim file only ever answers *who got there
      first*. Job definitions are one immutable file per job
      (temp-write + `os.replace`, atomic on both platforms); status
      (`active`/`stopped`/`expired`) is derived from the audit log, not
      a second mutable field.

      **Found and fixed while building this**: `Recurrence`'s own
      model_validator was re-checking `start_date`/`end_date` against
      the wall clock on *every* construction, including a job-store
      reload — meaning a stored job would fail to even deserialize once
      its start passed or its end legitimately elapsed. Split into two
      pieces: `Recurrence`'s validator keeps only the structural check
      (`end_date` after `start_date`, true regardless of when
      constructed); the two now-relative checks moved to a new
      `schema/models.py` function, `check_arm_constraints(recurrence,
      now=None)`, called only once, at arm time (`jobstore.store.
      create_job`) — never from the read path. Not a new decision, a
      correctness fix to where an already-decided policy is enforced;
      `MIN_SCHEDULING_LEAD`'s value and meaning are unchanged. 11 tests
      moved/added for this in `tests/test_models.py`.

      Also added to `scheduling/calendar.py` while building M2's claim
      logic: `resolve_occurrence(recurrence, now, tolerance)` (ADR-0002's
      late-start guard — which expected occurrence, if any, does firing
      right now actually correspond to) and `occurrence_key(occurrence)`
      (the canonical UTC string form of the compound key, shared by the
      fire path and the future sweep so they can never disagree on what
      "the same occurrence" means). `expected_occurrences`'s runaway-
      window cap now raises instead of silently truncating (fail loud,
      not silent). A DST spring-forward test pins down real `zoneinfo`
      behavior for a 02:00 America/New_York daily job on the one day
      that local time doesn't exist — documents the behavior, does not
      assert it's the *correct* GNOC outcome; still an open question.

      41 new/changed tests (100 total, up from 60). `black`/`mypy`/
      `bandit` clean.

      **Correction to my own prior message** (2026-12-03, same day): I
      told the tool owner `systemd-creds decrypt` "needs root with no
      TPM" as settled fact. That's still unverified against the real
      host — carried in M1's own notes as an open question, not
      something this session actually confirmed. Restated correctly
      here and in memory.
- [x] **M3 — root-mediated helper** (`helper/`): `dispatch.py` is the
      fixed verb allowlist (ADR-0006 item 5) and the real logic behind
      `arm`/`stop`/`fire` (fully working - the three verbs that don't
      need a live Catalyst Center call) plus argument validation and
      delegation for `list-catalyst-centers`/`list-templates`/`preview`/
      `status` (the four that do - wired through `cc_client.py`'s
      `CatalystCenterClient` interface, which `NotImplementedCatalystCenterClient`
      backs until M4 provides a real HTTP implementation, so calling
      any of them today fails loudly naming M4, never silently).
      `credential.py` is the sole `systemd-creds decrypt` call site
      (ADR-0006 item 4) - real subprocess I/O, mocked in tests the same
      way `netauto.dispatch.run()` mocks `ansible-playbook`.
      `unit_install.py` writes the rendered timer+service unit pair
      (`scheduling/units.py`'s templates) and wraps the `systemctl
      daemon-reload`/`enable --now` calls that make them live. `cli.py`
      is the argv/`$SUDO_USER` boundary - `fire`/`stop` take a bare
      positional `job_id` (matching the service unit's own
      `sudo <helper> fire <job_id>`), `arm`/`list-templates`/`preview`
      take `--request '<json>'`, `list-catalyst-centers` takes nothing.

      `fire`'s own logic is the real ADR-0002/0003 wiring end to end:
      loads the job, refuses silently (no new audit event - see known
      gap below) if its own status isn't `active`, calls
      `resolve_occurrence` (ADR-0002's late-start guard - writes
      `missed` and refuses if nothing matches within tolerance),
      `claims.claim_occurrence` (ADR-0003's "claim, then act" - a lost
      claim returns `already_claimed`, writes nothing new), writes
      `fired` (carrying both the job's original `requester` and a
      `fired_by` naming the actual sudo caller - always `gnoc-service`
      by sudoers design, mirrors `stopped`'s existing
      `requester`/`stopped_by` split), then `completed` or
      (`CatalystCenterAuthRejected` →) `credential_invalid`, per
      ADR-0006 item 8, never retried. `arm` stamps `requester` from
      `$SUDO_USER`, never the caller's own payload (ADR-0006 item 7) -
      tested directly.

      **Known gaps, not fixed here**: `stop` does not yet call
      `unit_install.disable_job_timer` - a stopped job's timer unit
      stays enabled, so it can still fire once more before this is
      wired in; `fire`'s own job-status check is today's only backstop
      against that race. Neither sudoers file (netauto-svc → creation-
      time verbs; gnoc-service → `fire` only) is written or installed
      yet - M7's job. The real `systemd-creds`/`systemctl` calls are
      unverified against a real host, same bucket as M1's open
      questions.
      **2026-12-24 real-host finding: `arm` was genuinely broken, not
      just unverified.** Tool owner directly: "tested arm which
      apparently work but did not execute against the target device."
      `systemctl status` on a freshly-armed job's own `.timer` unit
      showed `disabled`/`Trigger: n/a` - `_handle_arm` called
      `unit_install.write_job_units` but never
      `unit_install.enable_job_timer` (which already existed, and
      already does `daemon-reload` + `enable --now`) - writing the unit
      files alone never makes systemd act on them. Fixed same day - see
      [docs/findings/arm-never-enabled-the-timer.md](findings/arm-never-enabled-the-timer.md).
      **Same-day follow-up: the `stop`/`disable_job_timer` gap above is
      now also fixed** - tool owner, right after re-testing on the
      real host: "I see the job that i stoped remained as a unit...
      it should be automatically cleaned once we stop it." New
      `unit_install.disable_and_remove_job_timer` (disable --now,
      delete both unit files, daemon-reload), wired into
      `_handle_stop`. **Deliberately NOT included**: cleanup for a job
      that reaches its own `end_date` with no explicit `stop` - that
      turned out to need building expiry detection itself first
      (`ACTION_EXPIRED`/`job_status() == "expired"` exist in the
      schema, nothing ever writes the event) - scoped out as its own
      future task, see the same findings doc. 48 new tests (148 total, up from 100). `black`/`mypy`/
      `bandit` clean (first subprocess usage in this repo - two `#
      nosec` lines, justified inline: fixed argument lists, no
      `shell=True`, args built only from this tool's own validated
      job ids/unit names).

      **Same day, third follow-up: real-human `who` attribution +
      widened Webex scope** (tool owner directly: "add the user_id
      from the local machine... update webex chat on arm/fire/stop/
      expire" - see [ADR-0018](adr/0018-who-attribution-and-widened-webex-scope.md)
      for the full decision, superseding ADR-0015 items 4/7). New
      optional `who` field (`schema/models.py`), captured from
      `$SUDO_USER` inside `netauto_bridge/cli.py` (not `netauto`
      itself - no version-skew risk, no netauto-side release needed
      for this). `stop`'s own wire protocol gains an optional second
      positional for its own, separately-supplied `who`. Webex alerts
      now fire on `armed`/`stopped`/`completed`/`failed`/
      `credential_invalid`/`configuration_error`/`rejected`/`missed`
      (still only the sweep for `missed` - ADR-0015 item 4 unchanged),
      gated by a new, config-driven `notify_actions` list in
      `config/webex_notify.yml` (go-live set committed; the tool
      owner's own planned later shrink to MISSED/ARM/STOP is a config
      edit, not a release). `expired` intentionally excluded - still
      no detection mechanism at all. 35 new/changed tests (376 total).
      `black`/`mypy`/`bandit` clean. **Unverified against the real
      host**: the Webex credential-decrypt path under `arm`/`stop`'s
      own root-via-sudo context has never been exercised from that
      context before (only from `netauto-svc`'s own non-root calls) -
      flagged in the ADR, not resolved.

      **Same day, fourth follow-up: active-only `list-jobs`, resolved
      device + template name, human-readable schedule, standardized
      message format** - tool owner directly, after reviewing real
      `list-jobs`/Webex output: "The list-jobs shows active AND stopped
      jobs... we should list only the active jobs... revise the syslog
      and webex format... similarly to what AWS_prefix and Netbox
      have... attach also the template name... pull the actual devices
      based off the tag... convert the schedule from `*-*-*` into the
      equivalent daily/weekly/monthly keywords" - see
      [ADR-0019](adr/0019-resolved-device-template-name-human-schedule-and-active-only-list.md)
      for the full decision, building on automation-design's new
      [doc 17](https://github.com/plamen1/automation-design/blob/main/docs/17-notification-message-standards.md)/
      [ADR-0007](https://github.com/plamen1/automation-design/blob/main/docs/adr/0007-notification-message-content-and-format-standard.md).
      `list-jobs` now hides stopped/expired jobs unless `--all` is
      passed (full history stays in `audit_log.jsonl` regardless).
      `cc_client.py`'s `resolve_target_device()` now returns a
      `ResolvedTarget` (device + template name) instead of discarding
      the template name it already fetched; both are captured onto the
      job at `arm` time (`resolved_device`/`template_name`, new optional
      `JobRequest` fields) and shown in `list-jobs`/Webex/syslog -
      **display-only, never read back to decide which device to act
      against** (`fire` still always re-resolves live, ADR-0011
      unchanged). New `scheduling/calendar.py::describe_recurrence()`
      renders `daily`/`weekly on Mon, Wed/monthly on day N` directly
      from `Recurrence`'s own structured fields. Every
      `helper/webex_notify.py` message rewritten to doc 17's
      `**headline** / - Field: value` shape. **ADR-0011's one-device-
      per-template rule is unchanged** - the tool owner's own explicit
      scoping call: "Keep one device per template for now but we have
      to verify if there are special cases that have more than one and
      we might need to add it as a next tagged release." **Open
      verification item, not yet done**: audit the real Catalyst Center
      tags this tool's templates actually use and confirm none resolve
      to more than one `Reachable` device today - a candidate for a
      future tagged release if one ever does (see ADR-0011's own "Still
      open" section); not checked this session, no real-host access
      used. 18 new/changed tests (394 total). `black`/`mypy`/`bandit`
      clean. **Unverified against the real host**: every rendered
      Webex message was eyeballed against doc 17's worked examples in
      a local run only, never posted to the real room.

      **Correction to ADR-0006 while building this**: Decision item 5's
      verb list said "exactly" five verbs but omitted `fire`/`status`,
      which item 2 already said the same helper mediates - added a
      dated correction to the ADR itself rather than treating it as a
      new decision.

      **A real fork surfaced and resolved before writing this module**:
      `netauto`'s `dispatch.py` only knew how to shell out to
      `ansible-playbook` - this tool has no playbook at all. Raised with
      the tool owner directly; resolved by extending `netauto` itself
      (its own new `docs/adr/0001-python-helper-domain-kind.md`) with a
      second `Domain.kind="python_helper"`, rather than faking an
      Ansible role around this helper or giving this tool a separate
      CLI outside `netauto`. M6 now has a real `entry_point` contract to
      wire into once M6 itself is built - not yet done.
- [x] **M4 — Catalyst Center client — complete as of ADR-0013,
      2026-12-09.** `list_templates`/`preview`/`status`/device
      resolution (ADR-0011)/`deploy()` (ADR-0013) are all real,
      confirmed against a live deploy. `credential_invalid` on a
      rejected auth call, no retry.

      **2026-12-07, ahead of M4 itself**: the tool owner asked directly
      how the master credential's *username* gets supplied, and how the
      timed API key is actually generated - both genuinely unanswered
      by ADR-0006, not just unbuilt. Checking the code surfaced a second
      gap underneath: ADR-0006 Decision item 1 already said "one
      credential *per instance*", but only one global credential file
      was ever supported. Resolved with
      [ADR-0007](adr/0007-catalyst-center-instance-registry-and-per-instance-credentials.md):
      a new non-secret, git-tracked `config/catalyst_centers.json`
      registry (`helper/cc_registry.py`) holds each instance's
      `base_url`/`username`/`ca_bundle`/`credential_file`; the password
      alone stays in a `systemd-creds`-encrypted file, now genuinely
      one per instance (`scripts/provision-credential.sh` takes an
      `<instance-key>` argument). `JobRequest.catalyst_center` is
      unchanged (still a bare opaque string) but now resolves against
      this registry at dispatch time - `arm` rejects an unknown
      instance at creation time, `fire` writes a new
      `configuration_error` audit event if the instance it was armed
      against is gone by fire time. `cc_client.CatalystCenterClient`'s
      Protocol methods now take an already-resolved
      `CatalystCenterInstance`, never a bare string.
      **`list-catalyst-centers` is real as of this change** - it was
      never a live Catalyst Center call to begin with, just a local
      config read, so it no longer waits on M4 at all. M4 itself is
      narrowed, not shrunk: the real HTTP client still needs building,
      but now has a concrete shape to build against (resolve instance →
      decrypt that instance's password → mint a bearer token → call →
      let the token go out of scope, never cached). 16 new/changed
      tests (185 total, up from 169). `black`/`mypy`/`bandit` clean.

      **2026-12-08, ADR-0008 - vault-backed credentials and a real
      privilege split.** Two threads from the tool owner converged: (1)
      pull the Catalyst Center instance list from NetBox instead of a
      hand-maintained file (deferred - tracked below, waiting on the
      tool owner's own NetBox inventory), with `ca_bundle` turning out
      to be a fleet-wide constant, not per-instance, once discussed;
      (2) "stick with the existing design" - move the master credential
      to the same ansible-vault pattern every other tool already uses,
      decrypted via automation-design's shared `/etc/automation-vault/vault-pass`
      (ADR-0005), the same way `netbox-automation-svc` does, not kept
      separate the way ADR-0006 originally decided. Checking the code
      before building surfaced that (2) changes more than credential
      storage: `fire` was only ever root-mediated because
      `systemd-creds` decrypt was believed to need root - confirmed by
      reading `_handle_fire` directly that it never touches a systemd
      unit at all, so once the credential no longer needs root to
      decrypt, nothing else requires `fire` to run as root either.
      Resolved with [ADR-0008](adr/0008-vault-backed-credentials-and-privilege-split-execution.md):
      `config/catalyst_center_credentials.yml` (new, ansible-vault
      whole-file-encrypted, username+password together per instance -
      removes ADR-0007's own accepted username/password-drift
      trade-off instead of just mitigating it) replaces
      `helper/credential.py`/`scripts/provision-credential.sh`
      (deleted) and `systemd-creds` entirely - zero consumers of it
      left in this program. `cc_registry.CatalystCenterInstance` drops
      to just `key`/`base_url`; `ca_bundle`/TLS-verify becomes one
      fixed, non-per-instance policy (`helper/tls_policy.py`,
      `config/tls_policy.json`, `verify: false` until a real enterprise
      cert is installed - not consumed anywhere yet, M4's job).
      Privilege now splits three ways: root mediates only `arm`/`stop`
      (`deploy/sudoers.d/netauto-svc` narrowed from six verbs to two);
      `netauto-svc` runs `list-catalyst-centers`/`list-templates`/
      `preview`/`status` directly, no sudo (already a `vault-readers`
      member); `gnoc-service` runs `fire` directly, no sudo at all
      (newly joined to `vault-readers`, `deploy/sudoers.d/gnoc-service`
      deleted outright - nothing left for it to authorize).
      `scheduling/units.py`'s fire-time unit drops `sudo` from
      `ExecStart=` and gains `NoNewPrivileges=true` (automation-design
      doc 14 §14.10's own documented interaction - a unit calling
      `sudo` can't set that, and this one no longer calls it).
      `helper/cli.py` gained `_resolve_sudo_user()` (falls back to the
      real OS user when nothing went through `sudo` - `netauto-svc`/
      `gnoc-service` directly - not a weaker attribution than before,
      since `fire`'s `fired_by` was always literally `"gnoc-service"`
      regardless of how it got there). `scripts/deploy.sh`'s `SVC_USER`
      default changes from `root` to `gnoc-service` (now `var/`'s real
      unattended writer); `scripts/provision-accounts.sh` adds
      `gnoc-service` to `vault-readers`. Also added to
      automation-design itself: doc 14 §14.11, generalizing "no human
      owns a service account, only root sees what it sees" as a named
      principle (this discussion's own question about `gnoc-service`),
      so the next tool doesn't re-derive it. 16 new/changed tests (201
      total, up from 185). `black`/`mypy`/`bandit` clean.

      **2026-12-08, same day, ADR-0009 - NetBox ingestion built out.**
      The tool owner's own NetBox inventory file landed
      (`inventories/production/netbox_catalyst_centers.yml`, a real
      `netbox.netbox.nb_inventory` plugin config - devices with role
      `net-catalyst-center`, `base_url` from NetBox custom field
      `cf_field_base_url`), followed by a fix swapping its token from
      the write-capable `netbox_corp_api_token` to the dedicated
      read-only `netbox_corp_api_read_token`. Asked directly whether to
      consume the real plugin or reimplement its filters as a plain
      `requests` call (matching `netbox`'s own `netbox_site_client.py`
      precedent, which stays Ansible-free even inside an Ansible-native
      tool): tool owner's direction - "leave the plugin as is it's not
      going to hurt anybody." Resolved with
      [ADR-0009](adr/0009-netbox-sourced-instance-registry-refresh.md):
      a new `helper/netbox_registry.py` shells out to
      `ansible-inventory --list` against that exact file, passing the
      vault-encrypted `authentication/netbox_auth.yml` as extra-vars
      (`-e "@..."`) - the same mechanism `netbox`'s own
      `netbox-site-revise@.service` already proved on a real host for
      the identical token, found by checking that sibling repo directly
      rather than guessing group_vars placement would work. A new fixed
      verb, `refresh-registry` (ADR-0006 item 5's allowlist grows to
      eight), root-run via its own dedicated daily timer
      (`deploy/systemd/catalyst-job-registry-refresh.{timer,service}`),
      never through `netauto`/`sudo` - writes `config/catalyst_centers.json`
      (needs root; unrelated to credentials, same reasoning as `arm`/
      `stop`), diffs old vs. new keys, fails loud and writes nothing on
      any error (missing `base_url`, non-`https://` value, bad vault
      password, `ansible-inventory` failing outright). This is a
      deliberate, scoped exception to this tool's "no Ansible role"
      stance (ADR-0003/0006/M7) - `ansible-core`/`pynetbox`
      (`requirements.txt`) and the `netbox.netbox` collection
      (new `requirements.yml`, installed into this tool's own
      `.ansible/collections`, never netauto's shared one) are now real
      dependencies, but only for this one verb; every other verb still
      has none. 17 new/changed tests (218 total, up from 201).
      `black`/`mypy`/`bandit` clean.

      **2026-12-08, same day - the real HTTP client, `list-templates`/
      `preview`/`status` real, `deploy` still blocked.** Tool owner
      asked directly why the `cisco.catalystcenter` Ansible collection
      would be used at all instead of plain REST - checked properly
      rather than answered from the earlier caution alone: the
      collection has a `configuration_template_deploy` module but no
      confirmed preview or deployment-status module (that one only
      exists in the deprecated `cisco.dnac`), and its own docs
      contradict each other on which Catalyst Center version it
      supports. Confirmed: plain `requests`, same shape as `netbox`'s
      own `netbox_site_client.py`. Resolved with
      [ADR-0010](adr/0010-m4-catalyst-center-http-client.md):
      `helper/cc_client.py`'s `RequestsCatalystCenterClient` replaces
      `NotImplementedCatalystCenterClient` (deleted) - mints a fresh
      bearer token per call (`POST /dna/system/api/v1/auth/token`),
      real `list_templates`/`preview`/`status` against Cisco's
      documented endpoints. `deploy()` is deliberately NOT built -
      Catalyst Center's deploy v2 API requires an explicit `targetInfo`
      device array on every call (confirmed, not assumed - this tool
      has no decided source for that list, asked of the tool owner,
      not yet answered) and is asynchronous (`POST` returns a `taskId`,
      not a `deploymentId` - the real one is looked up via the task API,
      only forum-documented, unverified). `deploy()` raises
      `NotImplementedError` naming this specific gap, not a generic
      "M4 not done" message.

      **Real audit-trail gap found and fixed while building this**:
      `_handle_fire` only ever caught `CatalystCenterAuthRejected` after
      `fired` was written - a bad credential decrypt, a malformed TLS
      policy file, a connection/timeout error, or `deploy()`'s own
      `NotImplementedError` could all have escaped uncaught, leaving an
      occurrence with no closing audit event (the exact silent-miss
      shape ADR-0002 exists to prevent). Fixed with a deliberate
      `except Exception` catch-all (commented as such, nowhere else in
      this codebase) writing a new `failed` audit action. The three
      non-`fire` CC-calling verbs get the equivalent fix via a shared
      `_call_cc_client` wrapper, turning the same failure modes into a
      clean `HelperError`.

      **Two real-host risks found and fixed before ever running
      there**: (1) `ansible_vault_bin`/`ansible_inventory_bin` now
      default to this tool's own venv by absolute path, not a bare
      name resolved via `PATH` - `fire`'s own systemd unit sets no
      `PATH` at all (confirmed by re-reading it directly), which would
      have broken `vault_credential.py`'s first real caller. (2) an
      earlier draft defaulted `HOME`/`ANSIBLE_LOCAL_TEMP` to bare `/tmp`
      for `gnoc-service` (which has no home directory) - `bandit`'s
      own B108 check caught this as the shared-tmp-directory pattern it
      exists to flag, before it ever reached a commit. Fixed by never
      inventing that default at all (pass-through only); the fire-time
      unit instead gains `RuntimeDirectory=catalyst-job-scheduler`
      (systemd creates and owns `/run/catalyst-job-scheduler`
      automatically) plus matching `Environment=` lines.

      **Correction to ADR-0007 while building this**: Decision item 7
      ("TLS verification... `verify=False` is not an acceptable
      shortcut") was, in practice, already revised by ADR-0008's
      `tls_policy.json` shipping `verify: false` - ADR-0008's own
      Status line never named item 7 as something it touched. Dated
      correction added to ADR-0007 now that this build is the first
      thing to actually wire that file into a real call.

      `HelperContext.netbox_vault_pass_path` renamed to
      `vault_pass_path`, shared by `refresh-registry` and the CC
      client - it's the same shared vault-pass file either way. 15
      new/changed tests in `test_helper_cc_client.py` (full rewrite,
      real HTTP mocking), several more across `test_helper_dispatch.py`/
      `test_helper_cli.py`/`test_scheduling_units.py` (233 total, up
      from 218). `black`/`mypy`/`bandit` clean.

      **2026-12-08, same day - device resolution real, via Catalyst
      Center template tags.** The tool owner tested the real resolution
      chain against the real instance via Postman and came back with
      confirmed answers: Network Profiles (template → profile → site
      assignment) exist but can be as broad as a whole floor/site -
      too broad on their own. The real, intended mechanism is a tag
      attached directly to the template (confirmed: `GET .../template/{id}`
      returns `tags` directly; a tag can carry `dynamicRules` for
      auto-population; `GET .../tag/{id}/member?memberType=networkdevice`
      resolves its device members, each carrying a confirmed
      `reachabilityStatus` field). Tool owner's explicit decisions:
      every template MUST have exactly one tag (a guardrail, not a
      fallback); offline devices (`reachabilityStatus != "Reachable"`)
      are never eligible, full stop; a tag must resolve to exactly one
      online device, hardcoded for v1 ("intent is to perform execution
      against 1 device on a schedule basis" - expanding to multiple is
      a deliberate future decision). Resolved with
      [ADR-0011](adr/0011-template-tag-required-single-device-hardcode.md):
      `helper/cc_client.py` gains `resolve_target_device` (template →
      tags → tag membership → online filter → exactly-one check),
      raising the new `TargetResolutionRejected(guard, message)` on any
      violation (`no_template_tag`/`ambiguous_template_tag`/
      `zero_online_devices`/`multiple_target_devices`). `arm` now calls
      this too (a new, deliberate dependency - arm previously made no
      live Catalyst Center call at all) so a misconfigured template is
      rejected the moment an operator picks it, not discovered at the
      job's first scheduled occurrence. `fire` gains a third outcome
      alongside `credential_invalid`/`failed`: the `rejected` audit
      action (already-reserved vocabulary in `jobstore/audit_log.py`,
      never actually exercised until now), carrying `guard`. `deploy()`
      calls `resolve_target_device` for real now, still raising
      `NotImplementedError` only for the remaining piece (the actual
      deploy POST body and async poll, unconfirmed against a real
      deploy call). Also confirmed, independently, while discussing
      this: `forcePushTemplate` is very likely the "ignore compliance
      baseline mismatch" option described in the GUI deploy flow (plan:
      set `true` unconditionally, no human in the loop at `fire` time),
      and the "deploy for NOW" step matches the async task-monitor
      design already flagged in ADR-0010. 10 new/changed tests (243
      total, up from 233). `black`/`mypy`/`bandit` clean.

      **Decision item 5, added same day**: `list_templates` only ever
      returns templates from ONE Catalyst Center project, created
      specifically for this tool's own use - "The project will be
      specifically created for that purpose so only the select list of
      templates will be returned." Filtered client-side on each
      template's own `projectName` field (already confirmed present,
      no second "list projects" call needed). `TEMPLATE_PROJECT_NAME`
      is a literal code constant, same "hardcode it" shape as the
      tag/device-count rules above - ships as an obvious placeholder
      (`"CHANGE-ME-ONCE-PROJECT-EXISTS"`) until the real project exists
      and its exact name is confirmed. 1 new test (244 total, up from
      243).

      **2026-12-08, same day - a dedicated vault-pass, not the shared
      one.** While walking the README's own deploy steps, the tool
      owner found `/etc/automation-vault/vault-pass` doesn't exist on
      the real host - automation-design's own ADR-0005 (2026-11-26)
      designed that shared path, but its real-host migration was
      never actually run; the host still has three separate original
      per-account vault-password copies. Rather than finally running
      that migration, the tool owner reconsidered the shape entirely:
      "I want to move away from symlink instead create a different
      vault-pass file for each service... each file will have a
      different master key... if 1 file is compromised it will expose
      only a limited set of creds." Resolved with
      [ADR-0012](adr/0012-dedicated-vault-pass-not-shared.md) - this
      tool gets its own `/etc/catalyst-center-automation-svc/.vault_pass`,
      a randomly-generated key (`openssl rand`, never a human-typed
      password) unique to this tool alone, gated by a new
      `catalyst-job-vault` group (not `vault-readers`) with exactly
      `gnoc-service`/`netauto-svc` as members. This is the "one vault
      ID per secret class" alternative automation-design's own
      ADR-0005 had already named and explicitly deferred - that
      deferral's own condition ("revisit if the goal ever shifts from
      fewer rotation steps to stop one account's password unlocking
      secrets it doesn't need") is exactly what happened here.
      `scripts/provision-accounts.sh` now creates the group/directory/
      key itself instead of joining a pre-existing shared one;
      `helper/cli.py`'s `CATALYST_JOB_VAULT_PASS` default changed to
      match. README's own Service/deploy walkthrough reordered - the
      vault-pass now has to exist (step 2) before the two secret files
      can be encrypted against it (step 3), where it previously
      assumed a fleet-wide prerequisite that, in practice, was never
      actually there. 1 new test (245 total, up from 244).
      **Deliberately NOT done here**: extending this same per-service-
      key model to `netbox`/`aws_prefix_update`/`obj_fw_block`/
      `netauto-svc`'s other vault files - `netauto-svc` decrypts vault
      files for every Ansible tool it dispatches, and doc 14 §14.4's
      launcher hardcodes a single `ANSIBLE_VAULT_PASSWORD_FILE`, so
      that would need its own cross-repo design (which files, which
      accounts, `ansible-vault`'s own vault-ID support) before any
      sibling repo's instructions are touched - not guessed at here.

      **2026-12-09, same-day follow-up flagged by the tool owner: the
      README had no permission-verification or TLS-trust instructions
      yet.** Added step "2a" - functional `sudo -u <account>`
      read-probes against `/etc/catalyst-center-automation-svc/
      .vault_pass` (both accounts that should read it, and one that
      shouldn't), not just a visual `ls -ld` check, matching the
      pattern `aws_prefix_update`'s own README already uses. Added a
      new step 6 - install the real enterprise CA bundle at
      `/etc/ssl/catalyst_job/enterprise-ca.pem` (public cert material,
      world-readable, not vaulted) and flip `config/tls_policy.json`'s
      `verify` to `true`, deliberately placed LAST (after the tool is
      confirmed working with `verify: false`), tagged `v0.1.2`
      (**superseded twice since** — `v0.1.1` then `v0.1.2` were each
      cut for unrelated fixes in between before this step ever ran;
      the TLS-flip step's own tag number is `README.md`'s own current
      version, not this one, check it there rather than here). Also
      fixed a stale line claiming `tls_policy.json` was "not yet
      consumed by anything, since M4 doesn't exist yet" - M4
      (ADR-0010) has existed since the day before. Both patterns fed
      back into automation-design itself: doc 06 §6.1 and doc 15 §15.5
      now mandate functional verification probes (not a visual check)
      for any README step introducing a new credential/secret
      directory, doc 15 gained a new §15.7 (TLS/certificate trust is a
      fourth, non-secret file category, generalized from this tool's
      own ADR-0008/0010), and doc 11 gained a new, mandatory §11.0.1:
      read doc 06 §6.1 + doc 14 + doc 15 in full before drafting any
      new tool's own README/ADRs, rather than re-deriving the format
      or re-asking the tool owner per project.

      **2026-12-09, same-day second follow-up: `scripts/deploy.sh` had
      no step that actually BUILDS the checkout's own credential-file
      permissions, only §2a verified the vault-pass directory
      (tool-owner caught this directly - steps existed to verify, not
      to set, every permission outside the vault-pass path).** Real
      gap, confirmed by checking `aws_prefix_update`'s own
      `scripts/deploy.sh`: that repo already hit and fixed this exact
      issue (2026-10-20) - its own generic code-tree pass
      (`0755`/`0644`, "other" can traverse/read) runs over credential-
      bearing paths too, and nothing re-narrowed them until a
      dedicated step was added. `catalyst_job_scheduler`'s own
      `deploy.sh` had the generic pass but never got the matching
      narrowing step, so `authentication/netbox_auth.yml` and
      `config/catalyst_center_credentials.yml` would have ended up
      world-readable (ciphertext, not plaintext, but doc 15 §15.2
      treats category (b) the same regardless of encryption state)
      after every single tagged release. Fixed: a new block narrows
      `authentication/` (whole directory - every file under it is
      credential-shaped) and `config/catalyst_center_credentials.yml`
      specifically (by file, not by sweeping `config/` - that
      directory also holds genuinely non-secret `catalyst_centers.json`/
      `tls_policy.json` that shouldn't be locked down with no security
      benefit) to `root:catalyst-job-vault`, `0750`/`0640`. README
      gained a matching step "4a" with the same functional-probe
      pattern as 2a/aws_prefix_update's own README.

      **Also found while pulling the tool owner's own real-host test
      log (`tshoot/log_output.txt`, commit `0877482`): step 2a's own
      `OPERATOR` probe against the vault-pass printed the FAILURE
      branch** ("netauto-operators can still READ the vault-pass").
      Not yet root-caused - the leading hypothesis, given `netbox`'s
      own 2026-11-11 finding of the identical false-positive shape
      (an "arbitrary account" probe run as a `netauto-admins` member
      rather than a genuinely narrow operator), is that the real
      account substituted for `OPERATOR` on this host is broader than
      a plain `netauto-operators` member - not yet confirmed. Flagged
      to the tool owner directly rather than assumed either way.

      **2026-12-09, same day, third follow-up: the tool owner asked
      directly whether this project needs an ACL at all, or whether
      chown/chmod alone are enough - checking that properly surfaced a
      real, confirmed functional gap, not just a style question.**
      Every credential path (`/etc/catalyst-center-automation-svc/
      .vault_pass`, `authentication/`, `config/catalyst_center_
      credentials.yml`) only ever needs exactly ONE dedicated group
      (`catalyst-job-vault`) as its reader, so plain chown/chmod is
      genuinely sufficient there - no ACL needed, by design (ADR-0012
      deliberately chose a single shared group specifically to avoid
      needing one). `var/` is different: `status` runs directly as
      `netauto-svc` (no sudo, docs/adr/0008) and calls
      `store.load_job(ctx.jobs_dir, job_id)` - but `var/`'s directory
      mode (`2750`, owner+group only) blocks "other" traversal
      entirely, `netauto-svc` was never a member of `gnoc-service`'s
      own group, and the existing ACL only ever granted
      `netauto-operators`, never `netauto-svc`. **Confirmed: `netauto
      catalyst_job status ...` would have failed with Permission
      Denied on its very first real invocation** - not a theoretical
      gap. Fixed: `deploy.sh` now also grants `u:netauto-svc:rX` on
      `var/` via `setfacl`, alongside the existing
      `g:netauto-operators:rX` grant - this IS the one place in this
      tool that genuinely needs an ACL, not chown/chmod, because three
      independent identities (owner `gnoc-service`, `netauto-svc`,
      `netauto-operators`) each need their own distinct grant on the
      same path, and a plain Unix mode can only ever express one user
      plus one group. README gained a new step "4b" showing the
      literal commands + a functional probe, same pattern as
      everywhere else.
- [x] **M5 — missed-job sweep + notifier.** Scoped 2026-12-21, built
      2026-12-21 — see
      [ADR-0015](adr/0015-missed-job-sweep-and-webex-only-notifier.md)
      for the full design (`gnoc-service`-run sweep, watermarked,
      missed-only Webex alert, syslog forwarding shipped alongside it).
      Every Webex/syslog message includes `requester`
      (tool-owner-confirmed 2026-12-03 — now a real test assertion,
      `test_helper_webex_notify.py`/`test_helper_dispatch.py`'s own
      sweep tests). Real code, passing pytest/black/mypy/bandit — see
      README's "Service / deploy" step 7. **2026-12-25, tool-owner
      scoping call: real-host confirmation of this verb is not being
      pursued as a tracked blocker** - the sweep never acts against a
      missed job beyond sending the one Webex alert (no retry, no
      auto-stop, no catch-up fire, ADR-0002/0015 unchanged), so there is
      no remediation path whose real-host behavior would need separate
      verification beyond the alert itself. `docs/architecture.md`/
      `docs/pipelines/*.md`/diagrams now exist (below) - see
      [`docs/pipelines/missed-job-sweep.md`](pipelines/missed-job-sweep.md).
      **Amended same day** by
      [ADR-0016](adr/0016-webex-room-id-and-syslog-destination-split-to-plain-config.md) —
      `webex_room_id` and the syslog destination turned out not to be
      secrets at all (checked against `aws_prefix_update`'s own
      precedent, which agrees), so they moved to plain, committed
      `config/webex_notify.yml`/`config/syslog.json` instead of
      staying behind the vault/env-vars-only; `authentication/
      webex_notify.yml` now holds just the bot token.
- [x] **M6 — `netauto` wiring**, built out of order (ahead of M4/M5,
      which need real inputs from the tool owner this doesn't). Two
      new pieces:
      - `netauto`'s own `registry.py` gained a `catalyst_job`
        `Domain(kind="python_helper")` entry (that repo's own
        ADR-0001, resolved while building M3 - see that entry above).
        Deliberately **excludes `fire`** from `action_tags` - `fire`
        is reachable only through the fire-time systemd unit's own
        direct sudo call (`gnoc-service`'s dedicated sudoers line),
        never through netauto-svc, so offering it as a netauto command
        would offer something that can never actually succeed.
      - This repo's own new `netauto_bridge/` package - the
        unprivileged reshaping layer `netauto`'s uniform
        `<entry_point> <action> --env <name> --request '<json>'` call
        needs before it can reach `helper/cli.py`'s own verb-specific
        argv shape (bare positional `job_id` for `stop`/`status`,
        `--request` JSON for `arm`/`list-templates`/`preview`, no args
        for `list-catalyst-centers`). `translate.py` is pure and fully
        tested; `cli.py` re-escalates via its own `sudo` call into the
        root-mediated helper - ADR-0006 item 4's second hop
        ("netauto's human-invoked CLI needs this secret... an
        interactive, sudo'd call path"), not built as part of M3
        because M3 is the root-owned side of that call, not the
        netauto-svc side.

      **2026-12-21 correction - this milestone was genuinely
      incomplete, not just unverified.** Registering the domain in
      `registry.py` was assumed to be sufficient for `netauto
      catalyst_job ...` to work; it isn't - every other domain's
      actual CLI commands are hand-written Typer sub-apps in that
      repo's own `src/netauto/cli.py`, and nobody ever added one for
      `catalyst_job`. First real attempt to run it (real-host
      verification of M5/v0.1.4) found nothing under `netauto --help`
      at all. Fixed same day in `netauto` itself (`feature/catalyst-
      job-cli-commands`, merged `434f1ca`): `list-catalyst-centers`/
      `list-templates`/`preview`/`arm`/`stop`/`status` commands added,
      following the existing fw/netbox pattern - `arm`/`stop` mutate
      real state and gate behind a confirm prompt unless `--yes`, only
      `arm` is schema-validated client-side (the other five's smaller
      ad-hoc payloads have no schema of their own to validate against;
      real validation for those happens server-side in this repo's own
      `helper/dispatch.py`, same as always). 15 new tests there (375
      total in that repo). `netauto_bridge/translate.py`'s own
      reshaping logic needed no changes at all - it was already correct,
      just never actually reachable from a real CLI invocation before
      now.

      21 new tests across both repos (netauto: 348 passed, 2 skipped,
      up from 338; this repo: 169 passed, up from 148). `black`/`mypy`/
      `bandit` clean in both.

      **Still not real**: no `bin/catalyst-job-netauto-entrypoint` or
      `bin/catalyst-job-helper` is actually installed anywhere: no
      sudoers file for either hop (netauto-svc → creation-time verbs;
      gnoc-service → `fire` only) exists; `NETAUTO_CATALYST_JOB_REPO`
      has never pointed at a real checkout. All of that is M7. A human
      typing `netauto catalyst_job arm ...` on this dev machine today
      would fail at the very first hop - there is no `sudo` here at
      all - regardless of anything built in M3/M6. Real testing happens
      on the tool owner's existing automation VM, once M7 exists - not
      this dev machine, which has no `sudo`/systemd/Catalyst Center
      access of any kind.
- [x] **M7 — deploy material** (code written, nothing run on a real
      host yet): `scripts/provision-accounts.sh` (creates
      `gnoc-service`; confirms `netauto-svc` already exists - doesn't
      create netauto's own shared accounts, that's its own bootstrap),
      `scripts/provision-credential.sh` (interactive, prompts for the
      CC master credential with no echo, `systemd-creds encrypt`s it -
      this tool's own first real use of `systemd-creds` anywhere),
      `deploy/sudoers.d/{netauto-svc,gnoc-service}` (two disjoint
      grants - creation-time verbs vs. `fire` only, matching ADR-0003/
      0006's own design exactly), `bin/{catalyst-job-helper,
      catalyst-job-netauto-entrypoint}` (the two thin wrappers both
      sudoers grants and netauto's own `entry_point` actually invoke).

      `scripts/deploy.sh`/`rollback.sh` (day-one skeleton, generic
      template) had never been updated for this tool's *real* shape -
      `SHARED_PATHS` still said `output_files .service-home` (fw/
      aws_prefix's own Ansible-vault/output_files convention, which
      this tool never had) instead of the single `var/` directory
      `jobstore/` actually uses, and `SVC_USER` defaulted to
      `netauto-svc`, which never writes this tool's runtime state at
      all - the root-mediated helper does, running as root (systemd-
      creds decrypt needs root), not netauto-svc. Both fixed.
      `deploy.sh` also gained the step no sibling tool needed: creating
      this release's own `.venv` (one per project, never netauto's
      shared one - doc 11 §11.2 step 7) and installing the package
      into it, after the existing chmod/chown loop runs (not before -
      that loop's own `find` would otherwise strip the executable bit
      off everything inside a freshly-created `.venv`).

      Added `pyproject.toml`/`requirements.txt` - neither existed
      before this (a real, pre-existing gap: without them, `pip
      install .` didn't even work, regardless of M7). Removed
      `.ansible-lint` and the `ansible-core`/`ansible-lint`/
      `cisco.catalystcenter` entries `requirements-dev.txt` inherited
      from the generic template - none of it ever applied (no Ansible
      role exists or ever will, ADR-0003/0006), and
      `scripts/setup-python-env.sh`'s own `ansible-galaxy collection
      install -r requirements.yml` step would have failed outright
      (that file never existed). `.gitignore`'s stale `output_files/`/
      `.service-home/` entries replaced with `var/` for the same
      reason, plus a comment on why the credential file needs no
      gitignore entry at all (it lives outside the checkout entirely).

      **Deliberately NOT done here, and why**: no Molecule scenario -
      this tool has no Ansible role to test one against (doc 11 §11.2
      step 5's own Molecule requirement is conditioned on an Ansible
      role existing at all). `docs/findings/molecule-applicability.md`
      not written either - there's nothing to find yet, only a
      structural "doesn't apply" to note, which this entry already
      does.

      **Nothing in M7 has run on a real host.** `systemd-creds`
      support, the sudoers grants' own `visudo -cf` validation,
      whether `sudo` from inside the fire-time systemd unit needs
      `requiretty` disabled, and the two bin/ wrappers' own real
      behavior are all still exactly as unverified as M1 left them -
      writing the scripts correctly is not the same as having run
      them. Real testing happens on the tool owner's existing
      automation VM, once this is pulled there - not this dev machine.

      **2026-12-09, first real `scripts/deploy.sh v0.1.0` attempt on
      the automation VM - confirmed failure, not yet resolved.** Got
      through account creation, credential-path narrowing, and
      `var/`'s own shared-directory setup successfully, then died
      creating this release's own `.venv`:
      ```
      ==> Creating this release's own .venv and installing the package into it
      ERROR: Package 'catalyst-job-scheduler' requires
      ```
      (message cut off in the paste before showing the actual Python
      version found). `pyproject.toml`'s `requires-python = ">=3.10"`
      is almost certainly not satisfied by whatever bare `python3`
      resolves to on that host - same version-skew shape this fleet
      has hit before on other tools (doc 11 §11.4's own Python 3.9/
      `ansible-lint` finding). Because `deploy.sh` runs under
      `set -euo pipefail`, this means the script aborted right there -
      **the live symlink was never swapped, the `var/` `setfacl`
      grants never ran, `bin/` wrapper ownership never applied; nothing
      from this attempt is actually live.** Needs `python3 --version`
      (and any versioned alternative, `python3.10`/`python3.11`) on the
      real VM to confirm what's actually available before fixing
      `deploy.sh` to point at a specific interpreter instead of bare
      `python3` - not guessed here. A separate, benign-looking
      `warning: refs/tags/v0.1.0 ... is not a commit!` appeared just
      before this in the same paste; the script got past the
      tag-verification step right after it without aborting, so
      treated as stale-ref noise, not re-investigated.

**2026-12-09 — `v0.1.0` cut and pushed, the first real tag this repo
has ever had.** Covers everything through this session's own vault-
pass (ADR-0012), README permission/TLS-trust hardening, and the
`netauto-svc`/`status` ACL fix. **Correction, same day**:
`TEMPLATE_PROJECT_NAME` was NOT still the placeholder as first claimed
here - checking the actual file directly found it had already been
set to the real project's name (`"Auto-Switchport-VLAN-Change"`,
commit `0647bca`, predating this tag) - a claim made from memory
rather than re-checked, exactly the kind of thing this project's own
convention says never to do. TLS verification is still `false` (the
enterprise CA bundle isn't installed anywhere yet) - tagging doesn't
require that to be done first, just that whatever's actually on
`main` is what you want `deploy.sh v0.1.0` to pin. Cut specifically so
the tool owner can pull this onto the real automation VM and run the
provisioning/deploy walkthrough for real.

**2026-12-09, ADR-0013 built — `deploy()` is real, confirmed against a
live deploy.** The tool owner ran the actual deploy POST + status
check in Postman against a real test switch
(`inmum-rel-5fdc-test-sw01`), then added a `params` object to
`targetInfo` and confirmed it too - tool-owner-stated: these are REAL
Catalyst Center template variables (not this tool's own audit
metadata), rendered into the device's own interface description so a
network engineer reading `show run` can see which automation/user/
template/time changed it. Resolved with
[ADR-0013](https://github.com/plamen1/catalyst_job_scheduler/blob/main/docs/adr/0013-deploy-post-and-poll-real-shape.md):

- `DEPLOY_PATH` corrected to `v1` (ADR-0010's own `v2` was a guess,
  never exercised until now).
- The POST body confirmed exactly - `forcePushTemplate: true`,
  `isComposite: false` (both hardcoded), `targetInfo[0].params` with
  4 fields: `automation_vm` (`socket.gethostname()`), `template` (the
  template's own `name`, a second cheap GET rather than changing
  `resolve_target_device()`'s own return type - that method is also
  used by `arm`, which discards its return value entirely, and
  several existing tests assert its current shape directly),
  `username` (this instance's own decrypted CC credential, re-
  decrypted independently rather than changing
  `_authenticated_session()`'s signature - 4 other methods call it),
  `time` (`datetime.now().astimezone().strftime("%b %d %Y %H:%M %Z")`,
  the automation host's own local timezone, tool-owner-confirmed
  format).
- The response's own `"deploymentId"` field turned out to be a free-
  text sentence with the real UUID embedded at the end (Cisco's own
  typo, "Deployemnt", preserved verbatim), not a clean id - no
  `taskId` indirection needed after all, simpler than ADR-0010's own
  forum-sourced guess. New `_extract_deployment_id()` regexes out the
  LAST UUID in the string.
- `status()` needed no changes - its assumed shape was confirmed
  exactly against the real `"SUCCESS"` response.
- Polling to a terminal state lives in `_handle_fire`
  (`helper/dispatch.py`'s new `_poll_deployment_status()`), not inside
  `deploy()` - keeps `status()` as the one method both the fire-time
  poll and an operator's own manual `status` verb share, no
  duplicated polling logic. Only `"SUCCESS"`/`"FAILURE"` are treated
  as terminal (`"FAILURE"` is an unconfirmed, defensive guess - only
  `"SUCCESS"` was actually observed); anything else, including an
  exhausted poll budget (30 attempts × 2s = 60s, both untested against
  a genuinely slow/failing deploy), is treated as still in progress
  until the budget runs out, then fails loud via the existing `failed`
  audit action rather than a new one.

6 new/changed tests (251 total, up from 245). `black`/`mypy`/`bandit`
clean. **Real, separate, unresolved finding from the same session**:
the real-host `scripts/deploy.sh` run that prompted this testing
failed creating its own `.venv` - `pyproject.toml`'s own
`requires-python = ">=3.10"` not satisfied by whatever `python3`
resolved to on the automation VM - tracked below in M7's own entry,
not fixed here (unrelated to the Catalyst Center API work above).
**Still open**: whether `%Z`'s actual rendering on the real (Linux)
automation VM produces something sensible in the device's own
interface description - confirmed only that it's platform-dependent
(this dev machine's own Windows Python prints a full name, not an
abbreviation) - unverified on the real VM either way.

**Honest state, not "stable" despite now having a tag**: M1–M3 and M6 are
complete and unit tested, but unverified against a real systemd host, a
real sudo chain, or a real Catalyst Center 3.2.3 instance — none of
which exist yet for this tool (same two-machine split
`aws_prefix_update`/`obj_fw_block` already use for real-host
verification once there's something to run there; here it'll be the
tool owner's own existing automation VM). M3's
`list-catalyst-centers`/`list-templates`/`preview`/`fire`/`status`
verbs are real plumbing wired to a deliberately-failing client (M4 not
built). M6 wires `netauto` to call into M3, but nothing is actually
installed on any host yet (M7). Still pre-T1 until M4/M5/M7 land and
T1's exit criteria (reliable convergence against a lab Catalyst
Center/switch pair) can actually be attempted.

**2026-12-11, ADR-0014 built — the vault-pass is sealed
(`systemd-creds`), not plaintext; Vault/OpenBao recorded as a
deliberate fork point, not built.** Prompted by a real incident, not a
hypothetical: a `setfacl` meant for `$SHARED/var` instead landed on
the real system `/var` (almost certainly an unset `$SHARED` in the
shell it ran in - bash doesn't error on that by default). Surfaced the
bigger problem directly: ADR-0012's plaintext vault-pass file means
the identical class of mistake, aimed at it instead, hands out the
real master password outright. Resolved with
[ADR-0014](adr/0014-sealed-vault-pass-systemd-creds-vault-openbao-fork-point.md):

- `scripts/provision-accounts.sh` now pipes a freshly generated random
  password straight into `systemd-creds encrypt`, producing
  `/etc/catalyst-center-automation-svc/vault_pass.cred` (root:root,
  0600) - plaintext never touches disk, not even transiently.
  ADR-0012's own `.vault_pass` file no longer exists.
- `fire`/`refresh-registry` (both already systemd units) read it via
  `LoadCredentialEncrypted=` - systemd/PID1 decrypts it before
  `ExecStart=` runs; neither account needs group membership to read
  the vault-pass anymore.
- `netauto-svc`'s own direct, non-unit calls (`status`/`preview`/
  `list-templates` - no systemd unit to hang a credential on) reach
  the sealed key through a NEW, single, fixed, wildcard-free sudoers
  grant (`systemd-creds decrypt --name=vault_pass <fixed path>`,
  `deploy/sudoers.d/netauto-svc`) and a new executable,
  `bin/catalyst-job-vault-pass-script`, which `ansible-vault` itself
  runs automatically (its own documented "vault password script"
  mechanism - confirmed before relying on it, not assumed).
- `catalyst-job-vault` (the group) still exists, narrowed to gating
  the two ENCRYPTED credential files only now, not the vault-pass.
- Explicitly checked and corrected mid-discussion: root is NOT
  excluded by this change (confirmed against systemd's own docs);
  obscuring the ciphertext's name/path doesn't help either (the
  consuming unit has to name the exact path in plain text to work).
  The real gain is narrower and real: the mistake that actually
  happened, aimed at the sealed file instead, now leaks nothing.
- **Vault/OpenBao explicitly deferred, not built** - researched
  directly: a true single-node, no-cloud-KMS deployment needs either
  manual Shamir-unseal after every restart (defeats "unattended") or a
  *second* instance to auto-unseal the first, and client auth
  (AppRole) just relocates the same "a static secret unlocks
  everything" problem. Right-sized for one VM/four tools today;
  recorded as a fork point in ADR-0014's own Context/Alternatives for
  when that stops being true, not re-litigated from scratch later.
- Same pass fixed the README's own `$SHARED` unset-variable footgun
  that caused the `/var` incident - a hard `: "${SHARED:?...}"` +
  existence check now guards every mutating command in that section.
- 3 new/changed tests (`tests/test_helper_cli.py`'s three-step
  `vault_pass_path` resolution), 1 new assertion
  (`tests/test_scheduling_units.py`'s `LoadCredentialEncrypted=` line).

**Still open, not resolved here**: whether this VM actually has a
usable TPM2 (`systemd-creds has-tpm2`, unverified) - without one,
sealing falls back to a host-key file, still a real improvement over
plaintext but a different guarantee than TPM2 would give. Whether this
same sealed-vault-pass pattern should extend to `netbox`/
`aws_prefix_update`'s own vault-password files - both confirmed to
have the identical plaintext-`ANSIBLE_VAULT_PASSWORD_FILE` shape in
their own timer-driven units (`netbox-discovery@`/`netbox-site-revise@`/
`netbox-site-dispatch@`, `aws-prefix-feedwatch@`/`aws-prefix-heartbeat@`)
- a real fleet-wide follow-on, scoped to this repo alone for now.

**2026-12-17 — `v0.1.1` cut and pushed.** Covers everything since
`v0.1.0`: ADR-0012 (this tool's own dedicated, randomly-generated
vault-pass), ADR-0013 (`deploy()` confirmed for real against a live
Catalyst Center deploy), and ADR-0014 (vault-pass sealed via
`systemd-creds`; Vault/OpenBao researched and deferred as a documented
fork point). 253 tests passing, `black`/`mypy`/`bandit` clean
(2 medium-severity `bandit` B108 hits are test-fixture strings in
`tests/test_helper_cli.py`, not real runtime tmp-dir usage).

**Two real pre-deploy risks, flagged here rather than fixed silently,
since they touch live state on the real VM and the tool owner is
running this deploy themselves:**

- **The Python-version blocker from the `v0.1.0` deploy attempt is
  still unconfirmed as resolved.** That attempt died creating this
  release's own `.venv` (`pyproject.toml`'s `requires-python >=3.10`,
  bare `python3` on that host didn't satisfy it) — check
  `python3 --version` (and any versioned alternative,
  `python3.10`/`python3.11`) on the VM *before* running
  `scripts/deploy.sh v0.1.1`. If bare `python3` still doesn't satisfy
  `>=3.10`, `scripts/deploy.sh`'s `python3 -m venv` call needs pointing
  at the right interpreter first — this release doesn't fix that.
- **ADR-0014 changed where/how the vault-pass is generated, and the
  real credential files already committed to this repo
  (`config/catalyst_center_credentials.yml`,
  `authentication/netbox_auth.yml`) were encrypted against the OLD
  value.** Under `v0.1.0`, `provision-accounts.sh` wrote a *plaintext*
  key to `/etc/catalyst-center-automation-svc/.vault_pass`, and the
  two real credential files were encrypted against that exact value on
  the real VM, then committed. Under `v0.1.1`, `provision-accounts.sh`
  looks for a *sealed* credential at a different path
  (`$VAULT_DIR/vault_pass.cred`) and — because that path has never
  existed before — will generate a **brand-new random key** there if
  run as-is, which would make both already-committed files
  permanently undecryptable (not a corruption, just a mismatched key).
  `provision-accounts.sh` itself is idempotent and leaves an existing
  `vault_pass.cred` alone (see its own comments), so the fix is to
  pre-seal the *existing* plaintext value into the new path, as root,
  **before** running `provision-accounts.sh`/`deploy.sh` under this
  tag:
  ```bash
  systemd-creds encrypt --name=vault_pass \
    /etc/catalyst-center-automation-svc/.vault_pass \
    /etc/catalyst-center-automation-svc/vault_pass.cred
  # confirm it decrypts back to the same value before removing the
  # plaintext file:
  systemd-creds decrypt /etc/catalyst-center-automation-svc/vault_pass.cred -
  # only then:
  shred -u /etc/catalyst-center-automation-svc/.vault_pass
  ```
  This preserves both already-encrypted files without touching them,
  and matches ADR-0014's own intent (sealed, not plaintext, at rest) —
  the alternative (let it generate fresh, then re-decrypt with the old
  key and re-encrypt both files against the new one) is more work for
  no benefit here.

**2026-12-17, same-day follow-up — the Python-version risk above is
now actually fixed, not just flagged.** Asked directly why this tool
builds its own dedicated `.venv` at all when `aws_prefix_update`
doesn't: that tool is a pure Ansible role whose filter plugins run
*inside* `netauto`'s own already-running process, using its shared
venv — nothing of its own to isolate. This tool is deliberately NOT an
Ansible role (ADR-0003/0006) and runs as `netauto`'s own separate
subprocess exec, so it genuinely needs its own interpreter + direct
dependencies (doc 11 §11.2 step 7's "one venv per project" rule) —
reusing `netauto`'s shared venv wouldn't have fixed anything anyway,
since that venv sits on the same VM, same Python 3.9.

Checked the real cause instead: `pyproject.toml`'s `requires-python =
">=3.10"` had no actual requirement behind it. `requirements.txt`'s
own unpinned `ansible-core>=2.15,<3` ceiling resolves to the latest
2.21.x on Python >=3.10 but backs off to a real, current `2.15.13` on
3.9 (confirmed with `pip download --python-version 3.9`, not assumed)
— same "let pip resolve whatever's compatible" pattern
`aws_prefix_update`'s own `requirements-dev.txt` already uses for
`ansible-lint` against this exact VM. `pydantic`/`PyYAML`/`requests`/
`pynetbox` all resolve fine on 3.9 too. No `match`/`case` or bare
`X | Y` type hint (the two real 3.10-only language features) exists
anywhere in `helper`/`jobstore`/`scheduling`/`schema`/`netauto_bridge`.

Lowered `requires-python` to `>=3.9`, matching the VM's actual
interpreter and every other tool in this fleet. Full gate re-run
clean: 253 tests passing, `black`/`mypy`/`bandit` clean (same 2
test-fixture-only `bandit` B108 hits as before, not new). **Still
genuinely unconfirmed against the real VM** — this removes the one
blocker a real `deploy.sh` attempt is known to have hit, not a
confirmation that the next attempt will get further; the vault-pass
key-continuity risk above is still the other open one.

**2026-12-17 — `v0.1.2` cut and pushed**, same day as the fix above,
after it landed *after* `v0.1.1` was already tagged — `v0.1.1` does
**not** include the `requires-python` fix, only `v0.1.2`+ does.
Deploy `v0.1.2`, not `v0.1.1`. README's own reserved TLS-flip tag
bumped `v0.1.2` → `v0.1.3` to avoid the identical collision a second
time. The vault-pass key-continuity risk from `v0.1.1`'s own entry
above is unchanged and still applies to this tag too — seal the
existing plaintext value into the new path before running
`provision-accounts.sh`/`deploy.sh v0.1.2`, same command as before.

**2026-12-17/18 — `v0.1.2` actually deployed on the real VM, first
completed deploy this tool has ever had.** Relayed via
`tshoot/log_output.txt` (commits `fcdab41`, `9af7002`, `4c75d13`). The
`.venv` creation step that killed `v0.1.0` completed cleanly this
time — confirms the `requires-python >=3.9` fix (two entries above)
works on the real host, not just in theory. `scripts/deploy.sh` ran
to completion: code tree ownership/narrowing, `.ansible/collections`
install (`netbox.netbox:3.24.0` — the install-time "collections path
not configured" warning is cosmetic, `helper/netbox_registry.py`
lines 53/70-71 set `ANSIBLE_COLLECTIONS_PATH` explicitly at
`refresh-registry` runtime rather than relying on `ansible-galaxy`'s
default config), live symlink switch, old-release pruning. The
`refs/tags/v0.1.2 ... is not a commit!` warning reappeared, same as
`v0.1.0`'s own attempt — confirmed benign again, `deploy.sh`'s own
tag-verification step passed immediately after both times.

The vault-pass continuity risk flagged in both tag entries above was
then actually functionally probed on the host (same log), not just
assumed closed:

- `gnoc-service` cannot read the sealed `vault_pass.cred` directly —
  confirmed, expected (ADR-0014 — it only ever sees the decrypted
  value inside its own fire-time unit's `$CREDENTIALS_DIRECTORY`).
- `netauto-operators` can't read the sealed file or invoke the decrypt
  command via sudo — confirmed, expected. This also **closes the
  separate, earlier-flagged gap** in this same log
  (`tshoot/log_output.txt`, "netauto-operators can still READ the
  vault-pass") — that note predates sealing; the now-sealed file's
  `drwxr-x--- root:catalyst-job-vault` directory perms (no `other`
  bits) confirm `netauto-operators` isn't in that group.
- **`netauto-svc`'s own sudo-gated decrypt — the one ADR-0014 actually
  depends on for `status`/`preview`/`list-templates` at runtime —
  FAILED**: `sudo: a password is required`. The grant itself
  (`deploy/sudoers.d/netauto-svc` line 61,
  `netauto-svc ALL=(root) NOPASSWD: /usr/bin/systemd-creds decrypt
  --name=vault_pass /etc/catalyst-center-automation-svc/vault_pass.cred`)
  matches the probed command verbatim, so this isn't a wildcard
  sudoers-matching bug — `provision-accounts.sh` only *echoes a
  reminder* to install this file (its own lines 167-169), it never
  copies it into `/etc/sudoers.d/` itself. Most likely
  `/etc/sudoers.d/catalyst-job-netauto-svc` on this host either doesn't
  exist yet, or predates the ADR-0014 grant being added to the source
  file (only has the `arm`/`stop` lines).

  **Open task — install/refresh this sudoers file on the VM, then
  re-verify:**
  ```bash
  # from the live checkout, e.g. /opt/automation/catalyst_job_scheduler
  visudo -cf deploy/sudoers.d/netauto-svc        # validate syntax first —
                                                   # a broken file here can
                                                   # take sudo down for the
                                                   # whole host (doc 14 §14.4)
  sudo cp deploy/sudoers.d/netauto-svc /etc/sudoers.d/catalyst-job-netauto-svc
  sudo chown root:root /etc/sudoers.d/catalyst-job-netauto-svc
  sudo chmod 0440 /etc/sudoers.d/catalyst-job-netauto-svc

  # re-run the exact probe that failed (tshoot/log_output.txt) to confirm:
  sudo -u netauto-svc sudo -n /usr/bin/systemd-creds decrypt --name=vault_pass /etc/catalyst-center-automation-svc/vault_pass.cred >/dev/null \
    && echo "confirmed: netauto-svc can decrypt the vault-pass via the sudo-gated grant" \
    || echo "netauto-svc still can't - check /etc/sudoers.d/catalyst-job-netauto-svc was installed"
  ```
  Until this passes, `status`/`preview`/`list-templates` cannot
  actually retrieve the vault password on this host — `arm`/`stop`
  are unaffected (separate grant, lines 46-47 of the same file,
  already working since they predate ADR-0014).

**2026-12-21 — real Webex token/room id/syslog destination committed
(ADR-0016), surfacing two real gaps, both fixed same day:**

1. **Tag-vs.-credential ordering.** `v0.1.3` had already been cut
   (ADR-0016's own code) *before* the tool owner's follow-up commits
   added the real `authentication/webex_notify.yml`
   (`00fa9ea`)/`config/webex_notify.yml`+`config/syslog.json` real
   values (`af24d7b`) — confirmed with `git ls-tree v0.1.3`:
   `authentication/webex_notify.yml` doesn't exist in that tag at all,
   and the two `config/` files still show their `CHANGE-ME`
   placeholders there. Deploying `v0.1.3` as-is would leave the sweep
   unable to alert — not a crash (`helper/webex_notify.py`/
   `helper/vault_credential.py` both fail clean), but not working
   either. **The underlying design was already correct** — this
   repo's own `.gitignore` already documents *why* these files are
   committed straight to git rather than gitignored ("a fresh `git
   clone` per tagged release never has anything gitignored, which
   breaks the real run outright on every new release"), and
   `scripts/deploy.sh` already narrows `authentication/` as a whole
   directory, so the new file needed no deploy.sh change at all. The
   only real rule that was missing: **cut the tag *after* real
   credentials land, never before.** Fixed by cutting `v0.1.4` from
   the commit that actually has them — `v0.1.3` is left as-is (not
   re-tagged; a pushed tag is never moved) but should not be deployed.
2. **Tag-number collision with README's own reservation.** README step
   6 had already reserved `v0.1.3` for the *future* TLS-verification-
   flip tag (`config/tls_policy.json`'s `"verify": false` → `true`,
   not yet done — confirmed still `false`) — the exact same reserved-
   tag-number tracked two entries above, when `v0.1.2` → `v0.1.3` was
   bumped once already to dodge an identical collision. `v0.1.3` got
   used for ADR-0016's config split instead, without checking that
   reservation first. Fixed the same way the project's own history
   already handled this once: bumped the reservation forward again,
   `v0.1.3` → `v0.1.5` (not `v0.1.4` — that number is now item 1's real
   fix), rather than touching any already-pushed tag. README step 6
   updated to `git tag v0.1.5`.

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
- [ ] Idempotent role — **retitled by reality, not abandoned: "role"
      means `helper/cc_client.py` (M4), not an Ansible role** (none
      exists, ADR-0003/0006). Every API finding below still applies
      directly to that client's own implementation - Cisco's REST API
      doesn't care whether the caller is Ansible's httpapi connection
      plugin or a plain Python `requests` call. Tool owner confirmed
      the real instance runs **Catalyst Center 3.2.3** (2026-12-02).
      Checked against Cisco's own developer docs the same day, not
      from recall — findings, not yet acted on in code:
      - **`cisco.dnac` is deprecated and being removed from Ansible 14.**
        Use its successor, **`cisco.catalystcenter`**, instead — this
        changes the `requirements.yml` collection name this item and
        the one below both still say `cisco.dnac`.
      - **Template deploy (v2, `POST /dna/intent/api/v2/template-programmer/template/deploy`)
        requires an explicit `targetInfo` array (device UUID/hostname/
        IP/serial/MAC) and `templateId` in the request body.** Catalyst
        Center does **not** auto-resolve a template's target devices
        server-side, and no "get devices for this template" lookup
        endpoint was found. This refines, not contradicts, ADR-0004's
        "templates already carry a fixed switch set": that's true of
        the template's own *authored CLI content*, but the **role
        itself still must supply the device list explicitly** on every
        deploy call. **Answers part of ADR-0004's open question**: there
        is no live CC API to re-home `MAX_SWITCHES_PER_JOB`/the deny-list
        against — the role needs its own deterministic template→device
        resolution (a maintained mapping, most likely), not a per-call
        CC lookup. Still open: what that mapping's source of truth is.
      - **Template preview (`PUT /dna/intent/api/v1/template-programmer/template/preview`)
        exists and requires only `templateId`** (`deviceId`/`params`
        optional), returning `cliPreview` + `validationErrors`. This
        answers ADR-0001/T2's open "does the API support a preview"
        question — yes.
      - **Deployment status (`GET .../template/deploy/status/{deploymentId}`)
        returns a per-device `devices[]` array** (`deviceId`, `status`,
        `detailedStatusMessage`, ...). Confirms ADR-0003's planned
        per-device pass/fail tracking is directly supported by the real
        API, as assumed.
      Still genuinely unconfirmed: whether the real deployment host's
      systemd version renders a non-UTC `OnCalendar=` timezone
      correctly for recurring jobs.
- [x] Static analysis running for real — `black`/`mypy`/`bandit`/
      `pytest` all pass on every module built so far (M1-M3/M6/M7,
      169 tests as of M7). `ansible-lint`/`flake8` dropped from
      `requirements-dev.txt` (M7) - no YAML task file or Python file
      needing either exists, or ever will (no Ansible role, see
      below). `yamllint` kept for `.pre-commit-config.yaml` alone.
- [x] `requirements.yml` — **will never exist.** The Idempotent-role
      item above assumed an Ansible httpapi role against
      `cisco.catalystcenter`; ADR-0003/0006 built a plain root-mediated
      helper instead (`helper/`, M3), confirmed structurally compatible
      with `netauto` via that repo's own
      `docs/adr/0001-python-helper-domain-kind.md` (M6). This item is
      moot, not pending.
- [x] Molecule `default` scenario — **will never exist**, same reason:
      Molecule tests an Ansible role; this tool has none. Real
      verification is M7's own real-host checklist instead (see M7's
      entry above and `docs/ROADMAP.md`'s "Open questions" section).
- [x] Unit tests (pytest) for the schema — `tests/test_models.py`, 17
      cases, passing.
- [x] `.pre-commit-config.yaml` with `detect-secrets` — committed
      2026-10-28, **activated 2026-12-25** by actually running
      `scripts/setup-python-env.sh` (see the item immediately below) —
      hook registered at `.git/hooks/pre-commit`, `.secrets.baseline`
      generated and reviewed (2 findings, both confirmed false
      positives — a placeholder `CHANGE-ME` in
      `config/catalyst_center_credentials.example.yml` and a test
      fixture literal in `tests/test_helper_vault_credential.py`).
      Also found and fixed, same pass: the black hook's own `files:`
      regex had been stuck at `^(schema|tests|scripts)/` since
      2026-10-28 — `helper/`, `netauto_bridge/`, `jobstore/`, and
      `scheduling/` all gained real Python since, silently unchecked by
      this hook the whole time (caught manually every session via a
      standalone `black --check .`, never by the hook itself). Widened
      to cover all four.
- [x] `scripts/setup-python-env.sh` **run** (not just committed) —
      **run for real 2026-12-25**, on this tool's own dev clone.
      Surfaced two real, previously-undiscovered Windows portability
      bugs in the script itself (first time it was ever actually
      executed, on any platform): (1) it hardcoded `.venv/bin/activate`
      — Windows venvs have no `bin/`, only `Scripts/`; fixed with a
      conditional. (2) a bare `pip install --upgrade pip` fails on
      Windows (pip refuses to self-upgrade in place while invoked as
      its own `.exe`) — fixed by switching to `python -m pip` for both
      install calls, which works on every platform. Real-host (Linux)
      run still pending — not yet exercised there.

      **Same pass, also found and fixed**: this repo had no `.yamllint`
      or `.gitattributes` at all, unlike `aws_prefix_update`/
      `obj_fw_block`, which both already carry one — the first real
      repo-wide `yamllint .` run (never actually exercised before
      today) failed on a stale indentation inconsistency in
      `inventories/production/netbox_catalyst_centers.yml` (1-space vs
      2-space list items, fixed) and on `new-lines` mismatches that
      turned out to be a harmless, host-local artifact of this
      machine's own `core.autocrlf=true` convention (CLAUDE.md) — every
      flagged file's actual git-stored content was already clean LF
      (confirmed via `git show HEAD:<path>`), only the local working-
      tree checkout showed CRLF. Added `.yamllint` (mirroring the
      sibling repos' own convention, `new-lines` disabled here with the
      reason recorded) and `.gitattributes` (`* text=auto eol=lf`,
      matching `obj_fw_block`'s own documented wording) so future
      checkouts/commits don't drift. **Caught and reverted before
      committing**: `git add --renormalize .` initially re-staged the
      three real ansible-vault ciphertext files
      (`authentication/netbox_auth.yml`, `authentication/
      webex_notify.yml`, `config/catalyst_center_credentials.yml`) with
      their own local CRLF artifact baked in as real content, because
      `.gitattributes`'s `-text` override on those three paths doesn't
      stop `--renormalize` from taking the raw working-tree bytes
      verbatim — caught via a byte-level `git show HEAD:<path>` vs.
      working-tree diff before the commit, restored from `HEAD` with
      `git restore --staged --worktree`, confirmed byte-identical
      afterward. No vault file content was ever actually committed
      changed.
- [x] `.gitignore` covering vault password files and runtime-generated
      artifacts — committed 2026-10-28, before any real credential or
      runtime file exists.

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
- [ ] Dry-run/preview before committing a template deployment — the
      preview endpoint is confirmed to exist (see T1's Idempotent-role
      item).
      **2026-12-23 real-usage finding, fixed same day**: `preview()`
      was never sending the `automation_vm`/`template`/`username`/
      `time` params ADR-0013's templates require - Catalyst Center
      rendered them empty and rejected the call with three
      `DATA_MISSING` validationErrors. Fixed by sharing `deploy()`'s
      own param-building logic (`_resolve_template_params()`) - see
      [docs/findings/catalyst-center-preview-params.md](findings/catalyst-center-preview-params.md).
      Also confirms the no-`deviceId` question this bullet still has
      open above: real CLI rendered fine with none sent.
      **Confirmed fixed on the real host 2026-12-24**: same template
      previewed again right after `v0.1.10` deployed - rendered CLI
      now shows all 4 params filled in
      (`[NETAUTO:asbcolnai01 VLAN_CHANGE TMPL:TEST_VLAN_CHANGE
      BY:netauto-svc AT:Dec 24 2026 03:11 EST]`) and
      `validationErrors` is empty.
      **Same-day follow-up**: that confirming output was itself hard to
      see - urllib3's own `InsecureRequestWarning` repeats once per
      underlying HTTP call (2-3 per `preview`/`arm`), burying the one
      deliberate TLS-disabled warning and netauto's own template-summary
      line under up to 7 lines of duplicate noise. Fixed by silencing
      urllib3's copy (our own print already satisfies the loud-flagging
      requirement every call) - see
      [docs/findings/catalyst-center-tls-warning-noise.md](findings/catalyst-center-tls-warning-noise.md).
- [ ] Authentication architecture — **decided 2026-12-02, decrypt
      plumbing built 2026-12-03 (M3)**: one CC-local master credential
      per Catalyst Center instance, `systemd-creds`-encrypted, decrypted
      only by the root-mediated helper (`helper/credential.py`) for both
      creation-time CC lookups and fire-time deploys. Not yet real: no
      actual credential file exists, no real Catalyst Center instance to
      authenticate against, `systemd-creds` support itself unverified.
      See
      [ADR-0006](adr/0006-authentication-architecture-master-credential-and-helper-mediated-access.md).
      "Templates only" is enforced by the helper's own fixed verb
      allowlist, not Catalyst Center's RBAC — confirmed Catalyst Center
      3.2.x has no permission narrower than Device Provision: Write that
      reaches template deployment at all.
- [x] `armed`/`fired`/`missed`/`expired`/`credential_invalid` audit-log
      sequence + the missed-job sweep — see
      [docs/adr/0002-no-catchup-firing-on-missed-window.md](adr/0002-no-catchup-firing-on-missed-window.md)
      and its [ADR-0004](adr/0004-recurring-jobs-and-template-owned-switches.md)/
      [ADR-0006](adr/0006-authentication-architecture-master-credential-and-helper-mediated-access.md)/
      [ADR-0015](adr/0015-missed-job-sweep-and-webex-only-notifier.md)
      amendments. Built 2026-12-21 (M5) — the audit-log sequence was
      already real (M2/M3); the sweep itself (`helper/dispatch.py`'s
      `_handle_sweep`) is what's new, and it's the mechanism that makes
      a VM-down miss (or a stale/rotated master credential) visible
      instead of silent, per-occurrence, not per job id, clamped to
      each job's own armed/stop/expiry time so it never alerts on an
      occurrence that could never have fired. Still **unverified on a
      real host** - see README's "Service / deploy" step 7. A rejected
      auth call at fire time writes `credential_invalid`, alerts once,
      and must not retry (unchanged, real since M3/M4 - the sweep
      never re-checks a `credential_invalid` occurrence either, since
      it already has a recorded outcome).
- [x] Run via `netauto`, not raw `ansible-playbook` — wired 2026-12-03
      (M6, `netauto`'s own `catalyst_job` domain + this repo's
      `netauto_bridge/`). Not installed on any real host yet (M7) -
      `ansible-playbook` was never applicable to this tool to begin
      with (no Ansible role exists), so this item really tracks "goes
      through netauto's own front door," which it now does.
**2026-12-25, tool-owner scoping call — protected-device deny-list,
pre-change snapshot/backup, automated rollback, and a negative Molecule
scenario are explicitly out of scope, not deferred TODOs** — see
[ADR-0021](adr/0021-no-deny-list-snapshot-rollback-or-negative-molecule-scenario.md).
ADR-0011's own tag-to-single-device resolution plus ADR-0013's
confirmed-completion poll are judged sufficient; none of the four are
being built.

**Exit criteria:** every guardrail above has a passing compliance-as-
test. Not reachable yet.

## T3 — CLI self-service

- [x] Interactive select prompts for Catalyst Center and template (both
      resolved from live lists, never typed free text per the scoping
      decision below) — this is `netauto`'s job once this tool is wired
      in as a domain. Built 2026-12-23 in `netauto`'s own
      `src/netauto/cli.py` (`_prompt_for_catalyst_center`/
      `_prompt_for_template`, fed by a new `dispatch.run_capture()` that
      parses `list-catalyst-centers`/`list-templates`'s own JSON output
      instead of streaming it) — `--catalyst-center`/`--template-id`
      stay as flags for scripted use; omit either to pick interactively.
      (No switch-selection prompt — switches are no longer a job input,
      see [ADR-0004](adr/0004-recurring-jobs-and-template-owned-switches.md).)
- [x] Prompts for recurrence shape (frequency/time/timezone/weekdays or
      day-of-month/start-date/end-date) — every job is recurring in v1,
      so this prompt is not conditional on anything (see
      [ADR-0005](adr/0005-recurring-only-v1-defer-one-shot-and-run-now.md)).
      Built 2026-12-23 alongside the picker above (same `netauto`
      commit) — `--frequency`/`--weekday`/`--day-of-month`/`--time`/
      `--timezone` are each independently promptable when omitted;
      `--start-date`/`--end-date` stay flag-only (their *absence* is
      already meaningful per the schema - "next cadence match"/
      "indefinite" - so forcing a prompt for them would just add
      friction for the common no-value case). **Timezone is a required,
      per-job IANA name, deliberately never defaulted to the automation
      VM's own Eastern zone** (ADR-0004's existing "no silent
      naive-means-UTC" decision) - devices a template fires against can
      sit in a different timezone than the VM or Catalyst Center itself.
      The interactive prompt offers a curated shortlist of the real
      zones this org's managed sites sit in, plus an "Other" escape
      hatch validated against the real IANA database - see `netauto`'s
      own `docs/projects/catalyst_job.md` for the exact shortlist.
      **Real-usage finding, same day**: the raw `preview` response
      (`cliPreview`/`validationErrors`) has no template name,
      description, tags, or author at all - genuinely cryptic once a
      template is picked. Fixed in `netauto` by printing a
      `TemplateName:<name>|TemplateID:<id>|Description:<desc>|
      Tags:<tags>|Author:<author>` summary the moment the picker
      resolves a template, built entirely from `list-templates`' own
      response (already fetched to populate the picker) - no second
      API call. Also marked `list-templates` as mostly superseded for
      interactive use: `preview`/`arm` already show this same live
      list through their own picker, so there's no need to run it
      first before either - kept only for scripted/non-interactive
      callers that want the raw JSON with no picker UI.
- [x] `stop` command for recurring jobs — agreed as in-scope for v1
      (see [ADR-0003](adr/0003-initial-job-account-and-ha-scoping.md)),
      renamed from `cancel` to `stop` per ADR-0004. Cancels future
      occurrences and lets an in-flight run finish. Built in `netauto`'s
      own `src/netauto/cli.py` (confirm prompt unless `--yes`, same
      pattern as `fw`/`netbox`'s mutating verbs). **Confirmed end-to-end
      on the real host 2026-12-24**, same session as `arm`'s own first
      real test below: `netauto catalyst_job arm --justification
      "testing with the testing template"` through the full interactive
      picker (catalyst center -> template, with the summary line ->
      `daily` frequency -> `14:30` -> `India` timezone, correctly
      resolved to `Asia/Kolkata`, shown back in the confirmation prompt)
      returned `{"job_id": "cj-db9ab0d72fb0", "on_calendar": "*-*-*
      14:30:00 Asia/Kolkata"}`; `netauto catalyst_job stop --job-id
      cj-db9ab0d72fb0` then returned `{"job_id": "cj-db9ab0d72fb0",
      "status": "stopped"}`. A deliberate stop against a nonexistent job
      id (`cj-db9ab0d72fb1`) failed clean with `error: no such job:
      'cj-db9ab0d72fb1'`, not a crash. First real confirmation of the
      full recurring-job create/stop cycle on a real instance.
      **`list-jobs` built 2026-12-24, same day, tool-owner-requested**:
      "the status flags requries job-id and deployment-id .. where do
      we get deployment-id ? We also want to have a list of all the
      scheduled jobs... the stop flag should provide a drop down list
      to choose from... similarly to fw_object, I want to have the
      ability to stop 1 or more jobs." New `_handle_list_jobs`
      (`helper/dispatch.py`) - a pure local read, same tier as
      `list-catalyst-centers` (no live Catalyst Center call, no root) -
      returns every job's `job_id`/`status`/`catalyst_center`/
      `template_id`/`on_calendar`/`justification`/`requester`, plus
      `last_deployment_id`/`last_fired_at` from its own most recent
      `completed`/`failed` audit event - directly answering the
      deployment-id question. Required a small consistency fix in the
      same change: the `completed` event never carried a top-level
      `deployment_id` the way `failed` already did (only buried inside
      its own raw `result.deploymentId`) - now both do. `netauto`'s own
      `stop` command now accepts repeatable `--job-id` or, omitted,
      prompts interactively - ALL or a multi-select checkbox of
      still-active jobs, mirroring `fw`'s own `_prompt_for_devices`
      ALL-then-checkbox pattern (that domain's own picker fetches the
      list via `list-jobs` through `run_capture()`, since this domain
      has no Ansible inventory the way `fw` does). `stop`'s own verb is
      still one job per call underneath (never batched) - multiple
      selections just loop it once per job after one shared
      confirmation. Built entirely in `netauto`'s own
      `src/netauto/cli.py` - see that repo's own
      `docs/projects/catalyst_job.md`. Not yet confirmed against the
      real host (the arm/stop cycle above was tested just before this
      was built, on the prior, single-job-only `stop`).
      **ADR-0020, 2026-12-25, tool-owner finding**: "I was under the
      impression when arming the job the devices that were part of the
      tag which is applied to the template would get resolved and
      displayed similarly like aws_prefix inventory resolve before
      proceeding with the question to arm the service indefinitely."
      Checked first, per doc 11 §11.0.1: `netauto`'s own `preview`
      command's docstring already *claimed* exactly this, but
      `_handle_preview` never called `resolve_target_device()` at all -
      aspirational docstring, not real behavior. Fixed by making
      `_handle_preview` resolve (and reject on) the target device
      before rendering any CLI content, returning
      `{"template_name", "resolved_device", "preview"}` instead of the
      bare `cliPreview` response; `netauto`'s own `arm` command now
      calls `preview` via a new `_resolve_catalyst_job_target()` helper
      immediately after `catalyst_center`/`template_id` are known -
      before any schedule prompt, and before the confirmation itself -
      mirroring `aws_prefix_update`'s own `_resolve_and_confirm_aws_
      prefix_target` "never confirm blind" pattern (doc 01 §1.3). The
      confirmation text itself now names the real device:
      `"Arm template 'X' on device 'Y' (dc) to run daily at ...,
      indefinitely until stopped?"`. 1 new catalyst_job_scheduler test
      (395 total) + 2 new/dozen-updated netauto tests (405 total);
      `black`/`mypy`/`bandit` clean. **Confirmed against the real host,
      2026-12-25**: `preview`'s new resolve-then-render ordering, and
      `arm`'s confirmation naming the real resolved device, both
      verified end to end against production - see ADR-0020's own
      Consequences section.
- [ ] No override/approval flow to rehearse — deliberately absent, see
      ADR-0001. **Revisited, not reopened, 2026-12-03**: tool owner asked
      whether a `--request-approval`/`--override`/`--request-id` gate
      (the `aws_prefix_update`/`fw` shape) was needed; deferred until
      after the initial recurring-only version is built, decide later.
      ADR-0001 itself is unchanged.
- [ ] **Deferred future feature, not v1**: immediate "run now" and
      one-shot future `schedule` — removed from the schema by
      [ADR-0005](adr/0005-recurring-only-v1-defer-one-shot-and-run-now.md).
      Tracked here explicitly so it isn't silently lost; needs its own
      ADR when it comes back.
- [ ] Tagged release.
- [x] Full documentation — `docs/architecture.md` + `docs/pipelines/
      *.md` + diagrams (**mandatory**, doc 11 §11.3), `docs/
      demo-scenarios.md` — written 2026-12-25. One pipeline doc each
      for arm, fire (+ the late-start guard + post-and-poll), stop,
      refresh-registry, and the missed-job sweep, plus
      `docs/pipelines/guardrails.md` and a dedicated
      `docs/pipelines/template-deployment.md` for the full arm-time/
      fire-time API-call walkthrough (raised 2026-12-08). No rollback
      runbook — see [ADR-0021](adr/0021-no-deny-list-snapshot-rollback-or-negative-molecule-scenario.md):
      there is no automated rollback to document; README.md's own
      "Rollback procedure" section states the manual inverse-template
      approach instead. Owner/on-call still TODO (see README.md's own
      Owner section). **Retrofitted to automation-design doc 18's NE-
      audience standard, 2026-12-28**: all seven `docs/pipelines/*.md`
      files rewritten to the five fixed headings (Purpose, Scope,
      Operation, Execution, End states); all diagram box/diamond text
      in `generate_diagrams.py` reworded to plain English (no code
      identifiers or ADR numbers inside shapes), diagrams regenerated
      and visually inspected — this is the first project retrofitted
      under doc 18, confirmed with the tool owner before merge.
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
      role/executor existing (Requirements, Running, Audit log, Syslog
      forwarding). Rollback procedure is no longer TODO - see
      [ADR-0021](adr/0021-no-deny-list-snapshot-rollback-or-negative-molecule-scenario.md):
      there is no automated rollback, by design.
- [x] Runbook: rollback steps, who to contact, how to interpret a
      failed run — **no rollback runbook written, deliberately**: see
      [ADR-0021](adr/0021-no-deny-list-snapshot-rollback-or-negative-molecule-scenario.md),
      there is no automated rollback mechanism to document steps for.
      Who-to-contact/failed-run-interpretation stays tracked under
      README.md's own Owner section (TODO once assigned) and
      `docs/pipelines/fire.md`'s outcome table, not a separate runbook.
- [x] `docs/architecture.md` + `docs/pipelines/*.md` + diagrams
      (mandatory) — written 2026-12-25, with matplotlib-generated,
      visually-inspected diagrams under `docs/images/`
      (`docs/diagrams/generate_diagrams.py`). One doc each for arm,
      fire, stop, refresh-registry, the missed-job sweep, plus
      `guardrails.md` and `template-deployment.md` (see the item
      immediately below).
- [x] **Full API-call pipeline walkthrough, start to finish** (raised
      2026-12-08) — written 2026-12-25 as
      [`docs/pipelines/template-deployment.md`](pipelines/template-deployment.md),
      covering every real API call this tool makes across BOTH halves
      of the flow: what's **pulled**, **presented**, and **applied**,
      for both the `arm`-time path (resolve instance → resolve target
      device → create job + units, no live push yet) and the
      `fire`-time path (re-resolve both → deploy → confirm completion),
      stating explicitly that `arm`/`fire` produce two different
      outcomes (a registered job vs. an actual device push).
- [x] `docs/demo-scenarios.md` — written 2026-12-25, see that file.
- [x] ADR for every foundational/guardrail decision — see `docs/adr/`
      (twenty-two as of 2026-12-26: no approval gate, no catch-up firing,
      initial job/account/HA scoping, recurring jobs + template-owned
      switches, recurring-only v1, authentication architecture,
      Catalyst Center instance registry, vault-backed credentials +
      privilege split, NetBox-sourced registry refresh, M4's HTTP
      client, template-tag device resolution, dedicated (not shared)
      vault-pass, deploy post-and-poll, sealed vault-pass
      (`systemd-creds`), missed-job sweep + Webex-only notifier,
      Webex room/syslog split to plain config,
      [ADR-0017](adr/0017-testing-against-workdir-without-touching-production.md)
      (how `-workdir` testing stays isolated from the live release, and
      why `arm` has no safe isolated test path),
      [ADR-0018](adr/0018-who-attribution-and-widened-webex-scope.md)
      (`who` attribution + widened Webex scope),
      [ADR-0019](adr/0019-resolved-device-template-name-human-schedule-and-active-only-list.md)
      (resolved device/template name/human schedule/active-only
      `list-jobs`/doc 17 notify format), and
      [ADR-0020](adr/0020-preview-resolves-target-device-arm-shows-it-before-confirming.md)
      (`preview` resolves the target device; `arm` shows it before
      confirming), and
      [ADR-0021](adr/0021-no-deny-list-snapshot-rollback-or-negative-molecule-scenario.md)
      (no protected-device deny-list, pre-change snapshot/backup,
      automated rollback, or negative Molecule scenario), and
      [ADR-0022](adr/0022-weekly-recurrence-interval.md) (weekly
      recurrence gains `interval`, "every N weeks" — the interval filter
      lives entirely in Python, never encoded into `OnCalendar=`; also
      fixed two real bugs found while designing it: a naive
      `start_date`/`end_date` was read three different, disagreeing ways
      across `check_arm_constraints` vs. `expected_occurrences`, now
      consistently "site-local wall-clock time" everywhere; and
      `next_occurrence`'s lookahead window was too narrow/started too
      early for a wide interval or a far-future `start_date`)) — all
      written before any code that depends on them.

## Version-control tasks

- [x] `CODEOWNERS` — created 2026-12-25, mirroring
      `aws_prefix_update`'s own exact convention (automation-design doc
      14 §14.1's "codeowners" tier — `netauto-admins`, currently the
      tool owner only): `*   @plamen1`. Branch protection's own "require
      review from Code Owners" rule still needs enabling on GitHub
      itself for this to be a real gate, not just a naming convention —
      see the item immediately below.
- [ ] Branch protection on `main` — not configured yet.
- [ ] First tagged release — the official, T1-exit-gated milestone tag
      is not reachable yet. Distinct from the pragmatic, pre-T1 tags
      README's own Service/deploy walkthrough has the tool owner cut
      just so `scripts/deploy.sh` (which always clones a tag, never a
      local working-directory edit) has something to deploy for real-
      host testing - those are expected before T1 exit, not a
      contradiction of this item.
- [x] **Release ordering for ADR-0022's `interval` field, explicit**:
      this repo's own pragmatic tag (`v0.1.18`, 2026-12-26) must be
      *deployed to the automation VM* (so its `schema/schema.json`
      actually accepts `interval`, `additionalProperties: false`)
      **before** `netauto`'s own already-merged `--interval` CLI change
      reaches that same VM — `netauto`'s `_validate_request` checks
      against the deployed schema, so the wrong order means an operator
      using `--interval` hits a confusing schema-rejection instead of a
      clean CLI error. Tag cut 2026-12-26; **neither side has been
      deployed to the VM yet** — this is a real-host action for the
      tool owner, not something done from here (see "Automation VM
      access" in the standing conventions this program already
      follows).
- [ ] `.pre-commit-config.yaml` + `.secrets.baseline` committed
      (2026-10-28), hook **activated on this tool's own dev clone**
      2026-12-25 by actually running `scripts/setup-python-env.sh` (see
      the T1 item above) — **still not run on the real automation VM
      checkout**, the one clone `deploy.sh` actually pulls tags into.
      README.md's own "Service / deploy" walkthrough now has this as an
      explicit, final step 8 (2026-12-28) with the literal command:
      ```bash
      ./scripts/setup-python-env.sh
      ```
      Run it there before or alongside the next `deploy.sh` run — this
      is the one still-open action in this checklist, not a closed
      item; left unchecked until that real-host run is confirmed.
- [x] `.gitignore` for vault password files and runtime artifacts.

---

## Open questions (revisit later, don't assume an answer)

See [ADR-0003](adr/0003-initial-job-account-and-ha-scoping.md),
[ADR-0004](adr/0004-recurring-jobs-and-template-owned-switches.md),
[ADR-0005](adr/0005-recurring-only-v1-defer-one-shot-and-run-now.md), and
[ADR-0006](adr/0006-authentication-architecture-master-credential-and-helper-mediated-access.md)
for the full foundational-scoping record. Still genuinely undecided as
of 2026-12-02:

- **Headline, not a footnote** (ADR-0006): whether Catalyst Center's
  role-based Deny/Read/Write actually restricts the Intent API at all,
  or only GUI visibility — the 3.2.x admin guide defines "Deny" only in
  GUI terms. If it has no effect on API calls, scoping the master
  account's own CC-side role is cosmetic, and 100% of "templates only"
  enforcement rests on the root-mediated helper's verb allowlist alone.
  Verify on a lab instance.
- Whether Device Provision: Write can be granted while declining the
  Plug and Play: Write recommended dependency, without breaking template
  deploy (ADR-0006) — untested.
- Whether "Intent API" nests under "Extensions" in the 3.2.x permission
  hierarchy, and if so whether Extensions' site-scoping restriction
  cascades to it — checked twice against the fetched docs, genuinely
  unresolved either time. Only matters if per-region site-scoping
  (ADR-0006's rejected fallback) ever gets revisited.
- Whether Catalyst Center enforces password-expiry on CC-local accounts
  by default (ADR-0006) — not assumed either way.
- How many real Catalyst Center instances/regions exist, and whether
  "one CC-local master account per instance" alone already gives the
  region-scoping the tool owner wanted (ADR-0006) — confirm when the
  first real instance is provisioned. **Narrowed 2026-12-07** (ADR-0007):
  there is now a concrete place to put the answer -
  `config/catalyst_centers.json`, one entry per instance. **Narrowed
  further 2026-12-08** (ADR-0009): that file now refreshes from NetBox
  (devices with role `net-catalyst-center`) instead of being hand-
  maintained. **Confirmed 2026-12-23**: 2 real instances
  (`usvax-catalyst-center`, `inmum-catalyst-center`) - see
  [docs/findings/netbox-registry-refresh.md](findings/netbox-registry-refresh.md)
  for the real bug (`pytz` missing from `requirements.txt`) that first
  had to be fixed before `refresh-registry` could actually see them.
- **Moot as of 2026-12-08** (ADR-0008): whether `systemd-creds`'s
  `--name=` binding adds anything beyond the swap protection one-file-
  per-instance naming already gave informally — `systemd-creds` has no
  consumer left in this tool at all, so this no longer applies here.
  Not formally re-closed in ADR-0006/0007's own bodies, per the
  decision/finding split.
- How/when the enterprise CA bundle `config/tls_policy.json` points at
  actually gets installed onto the host, and whether its certificate
  actually covers however `base_url` identifies each instance (an IP
  literal needs an IP SAN) — `verify: false` until this is confirmed
  (ADR-0008); no script or decision for provisioning the bundle itself
  yet.
- Whether `config/catalyst_centers.json`'s refresh (once it's sourced
  from NetBox - see below) should be its own new fixed verb on this
  helper (`refresh-registry`, root-run), and whether a changed
  `base_url` for an already-known key should apply automatically with
  a Webex/audit notice, or wait for an explicit accept - raised while
  scoping ADR-0008, not yet decided.
- **Settled 2026-12-08** (ADR-0009): the real NetBox device-role filter
  is `role: 'net-catalyst-center'` in `query_filters`, per the tool
  owner's own committed `inventories/production/netbox_catalyst_centers.yml`
  - not re-derived, consumed as-is via `ansible-inventory`. **Verified
  for real 2026-12-23** - see
  [docs/findings/netbox-registry-refresh.md](findings/netbox-registry-refresh.md).
- **Settled 2026-12-21** (ADR-0015): the missed-job sweep's own cadence
  (5 minutes) and grace period (`FIRE_TOLERANCE` + 5-minute buffer,
  `helper/dispatch.py`'s `SWEEP_GRACE_PERIOD`) are derived from M4's
  own real deploy+poll timing (ADR-0013) and `fire`'s own late-start
  tolerance, not guessed independently; "expected occurrences" reuses
  `scheduling/calendar.py`'s own `expected_occurrences`, already built
  for `fire`'s late-start guard - no second, parallel implementation.
- The protected-device deny-list's real content, and its source-of-truth
  mapping of template → device list — **narrowed 2026-12-02**: Catalyst
  Center's deploy API requires the caller to pass target devices
  explicitly (`targetInfo`) and has no "get devices for this template"
  lookup, so this can't be a live per-call CC API query; it needs its
  own maintained mapping. What maintains that mapping is still open.
  **Resolved 2026-12-08** ([ADR-0011](adr/0011-template-tag-required-single-device-hardcode.md)):
  NOT the Network Profile → site-assignment path first discussed (too
  broad - a whole floor/site) - the real, decided mechanism is a tag
  attached directly to the template in Catalyst Center itself,
  confirmed via the tool owner's own Postman testing
  (`GET .../template/{id}`'s own `tags` field →
  `GET .../tag/{id}/member?memberType=networkdevice`). Built in
  `helper/cc_client.py`'s `resolve_target_device`: every template must
  have exactly one tag (enforced at `arm` time too, not just `fire`);
  that tag must resolve to exactly one device with
  `reachabilityStatus == "Reachable"` (offline devices never eligible;
  multiple online devices rejected, not allowed - hardcoded for v1).
  **Re-raised 2026-12-24** (ADR-0019, tool owner's own scoping call
  while reviewing the resolved-device/template-name feature): "Keep one
  device per template for now but we have to verify if there are
  special cases that have more than one and we might need to add it as
  a next tagged release." **Settled 2026-12-25 - checked against the
  real host**: every template's own tag resolves to exactly one
  `Reachable` device in production, none resolve to more than one.
  ADR-0011's one-device rule holds as-is, confirmed, not just assumed;
  no multi-device work is needed for a future release on this account.
- Whether Catalyst Center's template deploy v2 is genuinely
  asynchronous the way forum reports (not Cisco's official docs)
  describe it - `POST` returning a `taskId`, the real `deploymentId`
  only resolvable via `GET /dna/intent/api/v1/task/{taskId}`, then
  polling the status endpoint to a terminal state. **Tool-owner-
  confirmed the shape 2026-12-08**, independent of the forum reports -
  the GUI's own "deploy for NOW" step lands the push in Catalyst
  Center's own task monitor for immediate execution, matching the
  async design exactly; `_handle_fire` needs a poll loop with a
  timeout once `deploy()` is built. Exact response field names (the
  `taskId`→`deploymentId` extraction specifically) are still
  unverified against the real instance.
- **Explicit tool-owner requirement, 2026-12-08, not just an open
  question**: every fired occurrence needs a real confirmation of
  whether it actually completed - `_handle_fire` must never write
  `completed` off the strength of a successful `POST` alone. It has
  to poll the deploy status endpoint above to an actual terminal state
  (success or failure) before writing the closing audit event -
  `completed` only on a confirmed-successful terminal state,
  `failed`/`rejected` otherwise, never a bare "the POST returned 200."
  This is the real design constraint `deploy()`'s own poll loop (item
  above) has to satisfy; recorded here as its own requirement so it
  doesn't get lost as a mere implementation detail of that loop.
- `forcePushTemplate` (a real boolean in the deploy v2 request body,
  confirmed in Cisco's docs and the `cisco.catalystcenter` collection's
  own schema) is very likely the "ignore compliance baseline mismatch
  and deploy anyway" option the tool owner describes clicking in the
  GUI - official docs don't state its exact semantics. Plan: set it
  `true` unconditionally on every `deploy()` call, since `fire` has no
  human in the loop to decide per-occurrence (consistent with
  ADR-0001's no-approval-gate stance) - not yet built, tracked with
  `deploy()` itself.
- Whether Catalyst Center supports a template preview — **answered
  2026-12-02**: yes, `PUT .../template-programmer/template/preview`
  exists (see T1's Idempotent-role item). A template's first real
  execution is still its first scheduled occurrence, with no supervised
  dry run beforehand (ADR-0005) — v1 has no "run now".
- Whether the real deployment host's systemd version renders a non-UTC
  `OnCalendar=` timezone correctly for recurring jobs, and separately
  whether it supports `systemd-creds` for the master credential
  (ADR-0006) — same "verify against the real host" bucket, two
  different features to confirm.
- Whether Catalyst Center's template catalog itself versions templates
  (a recurring job's `template_id` could point at content that changes
  between occurrences).
- The rollback model — inverse-via-Catalyst-Center vs. a second,
  operator-chosen "undo" template. **Settled 2026-12-25**
  ([ADR-0021](adr/0021-no-deny-list-snapshot-rollback-or-negative-molecule-scenario.md)):
  no automated rollback, no dedicated "undo" template relationship
  tracked between templates — an operator who needs to undo a pushed
  change arms (or runs) the inverse CLI template through the normal
  `arm` path, same as any other job.
- Whether Prime's own workflow has an equivalent recurring mechanism —
  ADR-0001's no-approval-gate decision was justified by one-off Prime
  parity; with v1 recurring-only, indefinite no-gate execution is this
  tool's entire surface, not one mode among several, and this still
  hasn't been re-confirmed (flagged in ADR-0004/0005, not resolved).
- When one-shot `schedule`/`run-now` returns as its own future feature
  (ADR-0005), and whether it needs the dry-run/preview question above
  resolved first.
