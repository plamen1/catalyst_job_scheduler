# ADR-0008: Vault-backed credentials, NetBox-ready registry shape, and privilege-split execution

- **Status:** Accepted, tool-owner-directed 2026-12-08, pre-M4. Revises
  [ADR-0006](0006-authentication-architecture-master-credential-and-helper-mediated-access.md)
  Decision items 2 and 4, and
  [ADR-0007](0007-catalyst-center-instance-registry-and-per-instance-credentials.md)
  Decision items 1 and 3 — their bodies are left as the original record
  per automation-design doc 06 §6.2/§6.3's decision/finding split; only
  status lines point here. **Same day:** Decision item 8 (NetBox
  ingestion, deferred here pending the tool owner's own inventory file)
  built out as
  [ADR-0009](0009-netbox-sourced-instance-registry-refresh.md) once
  that file landed. **Also same day:** Decision item 3 (`gnoc-service`
  joins the shared `vault-readers` group) reversed by
  [ADR-0012](0012-dedicated-vault-pass-not-shared.md) - found, while
  deploying for real, that the shared `/etc/automation-vault/vault-pass`
  this assumed (automation-design ADR-0005) was never actually
  migrated to on the real host; resolved with a dedicated,
  randomly-generated key unique to this tool, not a shared one.
  **2026-12-11:** `systemd-creds` (Decision item 2's "fully retired")
  is back in this tool via
  [ADR-0014](0014-sealed-vault-pass-systemd-creds-vault-openbao-fork-point.md) -
  for a genuinely different purpose than this ADR removed (sealing the
  vault-pass at rest, not decrypting the device credential itself),
  and without reopening this ADR's own root-mediation decisions.
- **Date:** 2026-12-08.
- **Owner:** see README.md's own Owner section (TODO once assigned).

## Context

Two separate questions from the tool owner, discussed over several
turns:

1. **Should the Catalyst Center instance inventory come from NetBox
   instead of a hand-maintained local file?** Yes for `base_url` (a
   NetBox custom field, `cf_field_base_url_name`, on devices with role
   `net-catalyst-center`) — the tool owner is provisioning that data
   directly in NetBox; this tool will be revised to read it once that
   inventory file exists (tracked separately, not built in this ADR).
   `ca_bundle` turned out not to vary per instance at all — every real
   Catalyst Center is signed by the same enterprise CA — so it became a
   single fixed policy value instead of a per-instance NetBox field.
2. **Should the master credential move from `systemd-creds` to the same
   ansible-vault pattern every other tool in this program already
   uses?** The tool owner's own words: "I think we should stick with
   the existing design of having the device credentials behind ansible
   vault and we decrypt it via the secret and create a symlink for it."
   Then, directly: "Are we still going to need to have systemd
   encryption?" and "how are we going to authenticate when the service
   would trigger the API call for execution?"

Checking both against the existing design surfaced that they interact:
ADR-0006 Decision item 4 chose `systemd-creds` specifically because
decrypting it was believed to need root, and that belief is *why*
`fire` was ever root-mediated in the first place (ADR-0003's helper was
originally scoped only to unit creation). Once the credential moves to
ansible-vault — which needs only read access to a vault-password file,
not root — that justification for routing `fire` through root no
longer holds. Confirmed directly in the code before building anything:
`helper/dispatch.py`'s `_handle_fire` never touches a systemd unit at
all (only `arm`/`stop` do), so nothing else actually requires `fire` to
run as root.

The tool owner pushed on this directly: "I still can't understand why
we can't built in a way that would allow the network-operator to
create the service. And the service triggers and executes the API call
via credentials that are read similarly like the aws_prefix/netbox
project? ... The Service could run as a different service like in
netbox to read the master pass and decrypt the credentials." Operators
already create/schedule jobs via `netauto catalyst_job arm ...` (M6) —
that was never root-visible to them and isn't changing here. What
*was* unnecessarily root-mediated was the live-call path underneath it,
once the only reason for that mediation (systemd-creds) is gone.

## Decision

1. **The master credential moves to a single, git-tracked,
   ansible-vault-encrypted file: `config/catalyst_center_credentials.yml`.**
   Whole-file encrypted (`ansible-vault encrypt`, not
   `encrypt_string`/inline `!vault` values — `helper/vault_credential.py`
   decrypts the whole file with one `ansible-vault view` call), keyed
   by the same instance key as the registry. **Both halves of the auth
   pair — `username` and `password` — now live in this one file**,
   removing ADR-0007's own accepted username/password drift trade-off
   (its Alternatives section named this risk and mitigated it with only
   a soft warning; keeping both halves of one credential in one place
   removes it instead). `helper/cc_registry.py`'s
   `CatalystCenterInstance` drops `username` — it now carries only
   `key`/`base_url`.
2. **`systemd-creds` is fully retired from this tool.** `helper/credential.py`,
   `scripts/provision-credential.sh`, and `CatalystCenterInstance`'s
   `ca_bundle`/`credential_file` fields are all removed. This leaves
   zero `systemd-creds` consumers anywhere in this program — see
   automation-design's own vault-consolidation memory note, which
   parked that mechanism's fleet-wide adoption the same week for an
   unrelated reason (the shared vault-password file's own encryption,
   not this tool's credential); this removal doesn't reopen that
   question, it just means this tool was never a long-term consumer of
   it either.
3. **The vault password is automation-design's existing shared
   `/etc/automation-vault/vault-pass`** (ADR-0005), read directly — no
   new symlink, no new per-tool copy. This explicitly reverses ADR-0006
   Decision item 3's "stored separately from `vault-readers`" — the
   tool owner's own direction, given twice. `gnoc-service` joins
   `vault-readers` (`scripts/provision-accounts.sh`); `netauto-svc` is
   already a member (ADR-0005) and needed no change.
4. **Credential decrypt is no longer root-only.** Whichever account
   runs the code (`netauto-svc` for creation-time lookups, `gnoc-service`
   for `fire`) must itself be a `vault-readers` member able to read the
   vault-password file — `helper/vault_credential.py` shells out to
   `ansible-vault view` as whatever account is already running, no
   privilege escalation involved. Deliberately *not* `ansible.parsing.vault`'s
   Python API, to avoid reversing M7's deliberate removal of every
   `ansible-core` dependency — shelling out to the `ansible-vault`
   binary costs nothing extra, since every host this runs on already
   has it installed for every sibling tool.
5. **Privilege splits into three tiers now, not one:**
   - **root** — `arm`/`stop` only (writing/removing systemd unit files,
     ADR-0003's own privilege boundary, unrelated to credentials).
     `netauto_bridge/cli.py` still re-escalates via `sudo` for exactly
     these two verbs; `deploy/sudoers.d/netauto-svc` is narrowed to just
     them.
   - **`netauto-svc`** — `list-catalyst-centers`/`list-templates`/
     `preview`/`status`. These no longer cross into root at all;
     `netauto_bridge/cli.py` invokes `bin/catalyst-job-helper` directly.
     Same shape `aws_prefix_update`/`netbox` already use for their own
     credentialed calls.
   - **`gnoc-service`** — `fire` only. The fire-time systemd service
     unit's `ExecStart=` runs the helper directly (`scheduling/units.py`),
     with no `sudo` anywhere in its chain — `deploy/sudoers.d/gnoc-service`
     is deleted outright, since nothing needs it anymore. Because this
     unit no longer calls `sudo`, it can now set `NoNewPrivileges=true`
     (automation-design doc 14 §14.10's own documented interaction: a
     unit whose `ExecStart=` calls `sudo` cannot set this).
6. **`$SUDO_USER`-based attribution is replaced by a resolved identity**
   (`helper/cli.py`'s `_resolve_sudo_user()`): `$SUDO_USER` when a verb
   actually went through sudo (`arm`/`stop`), otherwise the real OS
   user running the process (`netauto-svc`/`gnoc-service` directly).
   This is not a weaker attribution than before — `fire`'s old
   `fired_by` was always literally the string `"gnoc-service"` anyway
   (sudoers only ever let that one account reach it), produced via
   `$SUDO_USER` only incidentally.
7. **TLS policy becomes one fixed, non-per-instance value**
   (`helper/tls_policy.py`, `config/tls_policy.json`): a single
   enterprise `ca_bundle` path and a `verify` toggle, currently `false`.
   This is a deliberate, temporary, written-down state — ADR-0007
   Decision item 7 ("`verify=False` is not an acceptable shortcut") is
   not being reversed as a permanent stance, only deferred until a real
   enterprise-signed certificate is actually installed for the
   platform. **Not consumed anywhere yet** — M4 (the real HTTP client)
   is the first thing that will read this policy; this ADR only gives
   it a fixed place to live.
8. **The instance registry (`config/catalyst_centers.json`) will move
   to a NetBox-sourced source of truth**, reading `base_url` from the
   `cf_field_base_url_name` custom field on devices with role
   `net-catalyst-center` — tracked as follow-on work once the tool
   owner's own NetBox inventory file exists, not built in this ADR.
   This still goes through a periodic, root-run refresh that writes the
   local registry file, never a live NetBox call inside `arm`/`fire` —
   NetBox write access must stay separate from whoever can redirect the
   master credential, the same write-integrity property ADR-0007
   already established for this file.

## Alternatives considered

- **Keep the credential root-only, with a root-owned (not group-shared)
  symlink to the shared vault-pass**, so `gnoc-service` never joins
  `vault-readers`. Rejected once the tool owner stated the intended
  shape directly (twice) — explicitly the `netbox-automation-svc`
  pattern, where the *service account itself* decrypts, not a
  root-mediated indirection. Keeping `fire` root-mediated for this
  reason alone would also have left the privilege split pointless: the
  only thing left needing root (unit writes) has nothing to do with
  credentials, so routing `fire` through root anyway would reintroduce
  exactly the unneeded crossing this ADR removes.
- **Pull `base_url`/`username`/`ca_bundle` all from NetBox custom
  fields.** Narrowed during discussion: `ca_bundle` turned out to be a
  fleet-wide constant, not per-instance data, so it never needed a
  NetBox field at all; `username` moved into the vault file instead
  (Decision item 1) specifically to stop it drifting from `password`
  across two independently-rotated sources — adding a *third*,
  NetBox-sourced source of truth for the same value would have made
  that worse, not better.
- **Pull `ca_bundle`/TLS verification from NetBox or an environment
  variable.** Rejected — this policy decides whether traffic carrying
  the Basic Auth credential is actually verified at all; it stays a
  fixed, root-owned, git-tracked constant for the same write-integrity
  reason the base-URL registry is git-tracked and root-owned (ADR-0007):
  whoever can write it can silently disable TLS verification.

## Consequences

- `cc_registry.CatalystCenterInstance` loses `username`/`ca_bundle`/
  `credential_file`; `config/catalyst_centers.example.json` updated to
  match. `config/catalyst_center_credentials.example.yml` (new)
  documents the vault file's shape in plaintext.
- `helper/credential.py` and `scripts/provision-credential.sh` deleted.
  `helper/vault_credential.py` (new) is the sole decrypt call site;
  `helper/tls_policy.py` (new) is the sole TLS-policy loader, unused by
  any real call site until M4.
- `deploy/sudoers.d/gnoc-service` deleted outright. `deploy/sudoers.d/netauto-svc`
  narrowed from six verbs to two (`arm`/`stop`).
- `scheduling/units.py`'s fire-time service unit template drops its
  `sudo` prefix and gains `NoNewPrivileges=true`.
- `netauto_bridge/cli.py`'s `build_sudo_command` becomes `build_command`,
  conditionally prefixing `sudo` only for `arm`/`stop`.
- `helper/cli.py` gains `_resolve_sudo_user()`; `main()` no longer
  requires `$SUDO_USER` to be set, since four of the six verbs now run
  without it.
- `scripts/deploy.sh`'s `SVC_USER` default changes from `root` to
  `gnoc-service` — `fire` is now `var/`'s most frequent unattended
  writer (`claims/`, `audit_log.jsonl`); root's own writes during
  `arm` are unaffected, since root ignores file/directory ownership
  outright. No change needed to the actual chmod/chown logic itself —
  only the account name it resolves to.
- `scripts/provision-accounts.sh` gains the `usermod -aG vault-readers
  gnoc-service` step, and refuses cleanly if the `vault-readers` group
  doesn't exist yet (automation-design's own ADR-0005 bootstrap must
  run first).
- `netauto`'s own `catalyst_job` domain entry (M6) is unaffected —
  `fire` was already excluded from its `action_tags` for an unrelated
  reason (only ever reachable through the systemd unit, never through
  `netauto-svc`), and that remains true.
- Automation-design doc 14 gained §14.11, generalizing the "no human
  owns a service account" principle this ADR's own discussion
  surfaced, so the next tool doesn't have to re-derive it.
- ADR-0006/0007 status lines gain dated pointers here; their bodies are
  left as the original record.

## Still open, deliberately not decided here

- The real NetBox inventory file (Decision item 8) — not built yet,
  waiting on the tool owner's own NetBox provisioning. Once it exists:
  confirm the device-role filter's actual query parameter name against
  the live NetBox version (`role=` per the tool owner — not yet
  verified against this program's own `netbox` repo precedent, which
  filters sites/devices by `status`/`has_primary_ip`, not `role`, in
  its one existing worked example), and decide adopt-and-notify vs.
  hold-until-accepted for a changed `base_url` on an existing key (see
  the discussion this ADR's own chat history contains — not yet
  resolved to a final choice).
- Whether the refresh step that will populate `config/catalyst_centers.json`
  from NetBox should be a new fixed verb on this helper (`refresh-registry`,
  root-run, added to ADR-0006 Decision item 5's allowlist) — proposed,
  not yet built.
- The enterprise CA's own SAN coverage: `config/tls_policy.json`'s
  `verify` can only safely flip to `true` once that CA's certificate is
  actually installed for the Catalyst Center platform AND covers
  however `base_url` identifies each instance (an IP literal needs an
  IP SAN; a hostname needs the cert to cover that hostname). Not
  verified either way yet.
- Whether `systemd-creds`'s `--name=` question (ADR-0006/0007's own
  open item) still matters at all now that this tool has no
  `systemd-creds` consumer left — likely moot, not formally closed.
- M4's real client still needs building; this ADR gives it one more
  piece of its eventual shape (decrypt via `vault_credential`, read
  `tls_policy` for `requests`' own `verify=`) without building the
  client itself.
