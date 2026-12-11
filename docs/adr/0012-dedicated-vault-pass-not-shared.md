# ADR-0012: A dedicated, randomly-generated vault-pass for this tool alone — not the shared `vault-readers` password

- **Status:** Accepted, tool-owner-directed 2026-12-08. Reverses
  [ADR-0008](0008-vault-backed-credentials-and-privilege-split-execution.md)
  Decision item 3 ("`gnoc-service` joins `vault-readers`") for this
  tool's own purposes, and is the "one vault ID per secret class"
  alternative automation-design's own
  [ADR-0005](https://github.com/plamen1/automation-design/blob/main/docs/adr/0005-shared-vault-password-file.md)
  already named and explicitly deferred ("revisit if the goal ever
  shifts from 'fewer rotation steps' to 'stop one account's password
  unlocking secrets it doesn't need'") - that goal has now shifted, for
  this tool. ADR-0008's own body is left as the original record; only
  its status line points here. **2026-12-11:** this ADR's own storage
  mechanism (plaintext file, group-gated) is superseded by
  [ADR-0014](0014-sealed-vault-pass-systemd-creds-vault-openbao-fork-point.md) -
  the vault-pass is sealed via `systemd-creds` now, prompted by a real
  misapplied-permission incident; the one-key-per-tool isolation
  principle this ADR established is unchanged.
- **Date:** 2026-12-08.
- **Owner:** see README.md's own Owner section (TODO once assigned).

## Context

While walking the README's own deploy steps, the tool owner found
`/etc/automation-vault/vault-pass` doesn't exist on the real host.
Checked against this program's own record: automation-design's
ADR-0005 (2026-11-26) *designed* that shared path, with the three
existing tools' own vault-password files becoming symlinks into it -
but the real-host migration to it was explicitly flagged, at the time,
as never actually run. The host still has three separate original
copies (`netauto-svc`'s `.service-home/.vault.secret`,
`netbox-automation-svc`'s and `aws-prefix-svc`'s own `vault-pass`
files). `catalyst_job_scheduler` is the first tool to have actually
depended on the shared path being real, since the other three still
work fine on their own separate copies.

Given that gap, the tool owner reconsidered the shape entirely rather
than just pointing at whichever of the three existing files happens to
work: "I want to move away from symlink instead create a different
vault-pass file for each service... each file will have a different
master key that will encrypt respectively each project vault file.
Reason is if 1 file is compromised it will expose only a limited set
of creds."

## Decision

1. **This tool gets its own dedicated vault-pass file,
   `/etc/catalyst-center-automation-svc/.vault_pass`** - not a copy of
   any shared password value, a genuinely different, randomly-
   generated key that encrypts only this tool's own two secrets
   (`config/catalyst_center_credentials.yml`,
   `authentication/netbox_auth.yml`). A compromise of this one file
   now exposes only this tool's own credentials, not any other
   project's, and vice versa - stronger than ADR-0005's shared-
   password design, which only ever reduced *rotation* burden, not
   cross-account exposure (ADR-0005's own "Consequences" section says
   so directly).
2. **Generated randomly** (`openssl rand -base64 48`), never a human-
   typed password - there is no operator who needs to recall or type
   this value; a human-memorable password would only be a weaker key
   for no benefit.
3. **A new dedicated group, `catalyst-job-vault`** - not
   `vault-readers` - gates read access, with exactly the two accounts
   that need it as members: `netauto-svc` (creation-time lookups) and
   `gnoc-service` (`fire`). `scripts/provision-accounts.sh` creates the
   group, the directory (`0750`), and the file (`0640`) if they don't
   already exist, and adds both accounts to the group - it does
   nothing if the file already exists, since rotation is a deliberate,
   separate operation, not something this script does silently.
4. **`.vault_pass` as the file's own name** - tool-owner-specified
   naming convention, deliberately not matching any of the three
   existing tools' own current names (`.vault.secret`/`vault-pass`) -
   this tool adopts it now; whether the other three are renamed to
   match is a separate, fleet-wide decision, not made here (see Still
   open).
5. **`helper/cli.py`'s `CATALYST_JOB_VAULT_PASS` default** changes to
   the new path - still overridable via that same env var for tests or
   an unusual deployment, same shape as every other path default in
   that module.
6. **Doc 14 §14.3's "the directory is the real gate, not the file"
   principle still applies in full** - `0750`/`0640`, nothing looser,
   even though this is no longer the shared-password model that
   principle was originally written against.

## Alternatives considered

- **Finally run ADR-0005's migration for real** (create
  `/etc/automation-vault/vault-pass`, symlink `gnoc-service` into it,
  join `vault-readers`) - the path this tool's own ADR-0008 originally
  assumed. Rejected by the tool owner directly, in favor of per-service
  unique keys - a stronger isolation property than ADR-0005's design
  ever provided, not a smaller change kept for convenience.
- **Reach into one of the three existing accounts' own current vault-
  password file** (e.g., ACL `gnoc-service` into `netauto-svc`'s own
  `.service-home`). Rejected - automation-design doc 14 §14.2's own
  reasoning already rejects this shape specifically (sibling-file-
  disclosure risk inside `.service-home`), and it would also share a
  password value this tool no longer wants shared with anything.

## Consequences

- `scripts/provision-accounts.sh`: drops the `vault-readers` join and
  its refuse-if-missing check entirely; creates `catalyst-job-vault`,
  the new directory, and the random key instead.
- `helper/cli.py`, `helper/dispatch.py`, `helper/vault_credential.py`,
  `netauto_bridge/cli.py`, `scheduling/units.py`, `scripts/deploy.sh`,
  both `*.example.yml` files' own encrypt commands, and
  `deploy/systemd/catalyst-job-registry-refresh.service`'s comments all
  updated to reference the new path/group - grepped for
  `automation-vault`/`vault-readers` directly, not assumed complete.
- **Real, written-down limitation, not hidden**: `netauto-svc` is
  shared across every tool netauto dispatches, including this one -
  compromising `netauto-svc` itself still exposes this tool's
  credential, same as it would have under the shared-password design.
  The isolation gain this ADR buys is about a *stolen file* (this
  tool's own `.vault_pass`, if it leaks on its own, decrypts nothing
  else) and about keeping dedicated unattended accounts
  (`gnoc-service`) from being handed a skeleton key to every other
  project's secrets - not about `netauto-svc`'s own blast radius,
  which this ADR doesn't change.
- **Every already-encrypted file stays encrypted with whatever key it
  already used** - there is nothing to rekey yet for this tool
  specifically, since `config/catalyst_center_credentials.yml`/
  `authentication/netbox_auth.yml` don't exist as real, encrypted
  files on the real host yet (no real Catalyst Center instance
  provisioned). If either is ever created against the *old* assumed
  shared path before this ADR, it would need `ansible-vault rekey` to
  the new key - noted for completeness, not something this session
  needed to perform.

## Still open, deliberately not decided here

- **Whether this same per-service-unique-key model should extend to
  `netbox`/`aws_prefix_update`/`obj_fw_block`/`netauto-svc`'s other
  vault files, and to automation-design's own doc 14.** Real
  complication found while scoping this, not yet resolved: `netauto-svc`
  decrypts vault files for every Ansible tool it dispatches (aws_prefix
  sync, netbox manual sync, obj_fw_block), and doc 14 §14.4's launcher
  hardcodes a single `ANSIBLE_VAULT_PASSWORD_FILE` env var. Per-project
  keys would need `netauto-svc` to hold every project's key and the
  launcher (or `netauto`'s own dispatch) to select the right one per
  domain - `ansible-vault`'s own vault-IDs or
  `ANSIBLE_VAULT_IDENTITY_LIST` might do this, unconfirmed. This needs
  its own cross-repo mapping (which files, which accounts, which
  current path, where each path is wired) before any sibling repo's
  instructions are written - tracked as a direct follow-up, not
  guessed at here.
- Renaming the three existing tools' own vault-password files to
  `.vault_pass` for naming consistency - a real code change in those
  repos (launcher/unit `Environment=` lines), not just documentation,
  and out of scope for this ADR.
- Whether `/etc/automation-vault/vault-pass` (ADR-0005) should be
  formally retired fleet-wide, given it was never actually built and
  this tool no longer depends on it - automation-design's own call,
  not this repo's.
