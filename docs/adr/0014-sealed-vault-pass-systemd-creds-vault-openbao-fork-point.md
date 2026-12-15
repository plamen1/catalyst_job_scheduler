# ADR-0014: Seal the vault-pass with `systemd-creds`; Vault/OpenBao explicitly deferred (fork point)

- **Status:** Accepted, tool-owner-directed 2026-12-11. Supersedes
  [ADR-0012](0012-dedicated-vault-pass-not-shared.md)'s own storage
  mechanism (plaintext file, group-gated) - that ADR's one-key-per-
  tool isolation principle is kept in full, only *how* the key is
  stored at rest changes. ADR-0012's body is left as the original
  record; only its status line points here.
- **Date:** 2026-12-11.
- **Owner:** see README.md's own Owner section (TODO once assigned).

## Context

Real, not hypothetical: while working through this tool's `var/`
runtime-state permissions (docs/adr/0013's own follow-on hardening), a
`setfacl` command meant for `$SHARED/var`
(`/opt/automation/shared/catalyst_job_scheduler/var`) instead landed
on the real system `/var`, almost certainly because `$SHARED` was
unset in the shell it ran in - bash does not error on an unset
variable by default, so `"$SHARED/var"` silently became `/var`. Caught
and reported by the tool owner directly ("What the hell is
/op/automation/shared/catalyst_job_scheduler ????? ... Is th ere an
issue with the /var setfacl"), not found independently.

That incident surfaced a bigger, structural problem: ADR-0012's own
vault-pass design is a **plaintext file**, gated only by Unix group
membership (`catalyst-job-vault`). Against a plaintext secret, the
exact same class of mistake - a misapplied `chown`/`chmod`/`setfacl`
aimed at the wrong path - hands out the real master password outright,
with no decryption step needed. The tool owner asked directly: "I want
us to figure out another way to secure the decryption master password
without the need to store it in plain text on the automation vm."

Two directions were discussed at length before building anything
(doc 11 §11.0.1's "discuss complex features before building" gate):

1. **`systemd-creds`** - seals a secret at rest using either a host-
   local key (`/var/lib/systemd/credential.secret`, root-only) or a
   real TPM2 chip if the host has one, decrypting it automatically
   into a private, memory-backed path (`$CREDENTIALS_DIRECTORY`) for a
   systemd unit's own lifetime, or on demand via a direct `systemd-
   creds decrypt` call. Checked directly against the real tool-owner
   questions this raised:
   - **Is this secret still readable by a sufficiently privileged
     local account?** Yes, confirmed against systemd's own
     documentation - host-key mode is decryptable by anything with
     that level of local access and host filesystem access; TPM2 mode
     doesn't change that for a live, correctly-booted host, it
     protects against the ciphertext being copied elsewhere or against
     boot-state tampering (PCR policy), not against that same level of
     access on this exact machine. This was corrected mid-discussion
     after an earlier, wrong claim that this access level would be
     excluded.
   - **Does obscuring the file's name/path help?** No - the format is
     public (ansible-core's own open-source parsing logic, same shape
     for `systemd-creds` itself), and the systemd unit that consumes
     it has to name the exact path/credential-name in plain text to
     work at all, in a unit file that's world-readable by default.
     Not pursued.
   - **How hard is the "lock" to find, once that local access level
     has the ciphertext?** Not hard at all, by design - one fixed,
     documented path (host-key mode) or the kernel's own TPM resource
     manager (TPM2 mode). This is intentional system-manager behavior,
     not a gap.
2. **HashiCorp Vault / OpenBao** (self-hosted, no cloud account on this
   fleet) - researched directly rather than assumed. For a true
   single-node deployment with no cloud KMS, the only way to avoid a
   human manually supplying Shamir unseal-key shares after every
   restart is either a *second* OpenBao instance dedicated to holding
   a Transit auto-unseal key, or an unconfirmed-shipped "static key"
   auto-unseal RFC feature - both of which either double the
   infrastructure or just relocate the identical "a static secret
   sits somewhere and unlocks everything" problem one layer up, not
   resolve it. Client authentication (AppRole) has the same shape:
   a `secret_id` is itself a secret needing protection. Real cost
   beyond that: a brand-new always-on service, its own TLS/cert
   surface, and every credential call site in every repo rewritten
   against an API instead of `ansible-vault view`/
   `--vault-password-file`.

## Decision

1. **`systemd-creds` seals this tool's own dedicated vault-pass at
   rest.** `scripts/provision-accounts.sh` now pipes a freshly
   generated random password (`openssl rand -base64 48`) straight into
   `systemd-creds encrypt --name=vault_pass - <path>`, producing
   `/etc/catalyst-center-automation-svc/vault_pass.cred` (root:root,
   0600) - the plaintext never touches disk, not even transiently.
   ADR-0012's own `.vault_pass` plaintext file no longer exists.
2. **`fire` and `refresh-registry` (both already systemd units) read
   it via `LoadCredentialEncrypted=vault_pass:/etc/catalyst-center-
   automation-svc/vault_pass.cred`** - added to
   `scheduling/units.py`'s `_SERVICE_UNIT_TEMPLATE` and
   `deploy/systemd/catalyst-job-registry-refresh.service`
   respectively. systemd/PID1 decrypts it before `ExecStart=` runs,
   exposing the plaintext only inside `$CREDENTIALS_DIRECTORY/
   vault_pass`, a private, memory-backed path scoped to that one unit
   instance, gone the moment it exits. Neither account needs group
   membership in anything to read the vault-pass anymore.
3. **`netauto-svc`'s own direct, non-unit calls (`status`/`preview`/
   `list-templates`, docs/adr/0008) have no systemd unit to hang
   `LoadCredentialEncrypted=` off of** - this is the one real
   asymmetry flagged during discussion, deliberately not resolved by
   either of the two bad options considered (re-adding a root/sudo
   hop that ADR-0008 deliberately removed, or granting `netauto-svc`
   direct access to systemd's own sealing key - a bigger privilege
   than the one being removed). Resolved instead with a THIRD option,
   found while building this: a new, single, fixed, wildcard-free
   sudoers grant -
   `netauto-svc ALL=(root) NOPASSWD: /usr/bin/systemd-creds decrypt
   --name=vault_pass /etc/catalyst-center-automation-svc/vault_pass.cred`
   (`deploy/sudoers.d/netauto-svc`) - invoked through a new executable
   file, `bin/catalyst-job-vault-pass-script`, which `ansible-vault`
   itself runs automatically whenever `--vault-password-file` points
   at an executable (ansible-core's own documented "vault password
   script" mechanism, confirmed before relying on it - not something
   built for this tool). This is strictly SAFER than the existing
   `arm`/`stop` grants in the same file: those use `*` wildcards on a
   multi-word command line (doc 14 §14.10 item 3's own documented
   fragility); this one has no wildcard at all, since the path and
   credential name are both fixed.
4. **`helper/cli.py`'s `build_context()` resolves `vault_pass_path` in
   three steps, checked in order**: (a) `CATALYST_JOB_VAULT_PASS`
   explicit override always wins (tests, unusual deployments); (b)
   `$CREDENTIALS_DIRECTORY` (systemd sets this automatically for any
   unit using `LoadCredential=`/`LoadCredentialEncrypted=`) - if set,
   `$CREDENTIALS_DIRECTORY/vault_pass` is already the decrypted value,
   use it directly; (c) neither set - this is `netauto-svc`'s own
   direct invocation, fall back to `bin/catalyst-job-vault-pass-script`
   and let `ansible-vault`'s own script mechanism (item 3) do the
   rest. `helper/vault_credential.py` itself needed ZERO changes - it
   already just passes `str(vault_pass_path)` straight through to
   `ansible-vault view --vault-password-file`, which behaves correctly
   whether that path is a plain file, a systemd-exposed ephemeral
   path, or an executable script.
5. **`catalyst-job-vault` (the group) still exists, but its job
   shrinks to exactly one thing**: gating read access to the two
   ENCRYPTED credential files themselves
   (`config/catalyst_center_credentials.yml`,
   `authentication/netbox_auth.yml` - `scripts/deploy.sh`'s existing
   "Narrowing credential-bearing paths" step, unchanged by this ADR).
   `gnoc-service`/`netauto-svc` both still need to read that
   ciphertext to hand it to `ansible-vault view` at all - this group no
   longer gates anything that's a secret on its own, since the
   ciphertext decrypts nothing without the now-sealed vault-pass.
6. **Vault/OpenBao is a deliberate, written-down fork point - not
   built, not planned for the current scale.** One automation VM, four
   tools, all static long-lived service credentials by design (nothing
   dynamically issued). Revisit if: this fleet grows past one
   automation host and needs centrally rotated/audited secrets across
   hosts, or a real cloud KMS becomes available to solve the self-
   hosted unseal problem cleanly. Not a gap to silently reinvent later
   - a future "should we use Vault" discussion starts from this ADR's
   own Context/Alternatives, not from scratch.

## Alternatives considered

- **Vault/OpenBao (self-hosted)** - see Context item 2. Rejected for
  the current scale; recorded as the explicit fork point, not
  discarded.
- **Re-add a root/sudo hop for `status`/`preview`/`list-templates`
  wrapping the WHOLE helper invocation via `systemd-run`** (passing the
  verb and `--request` JSON payload through as dynamic trailing sudo
  arguments). Rejected - sudoers argument-matching on a dynamic JSON
  blob is exactly the fragile wildcard pattern doc 14 §14.10 item 3
  warns against, with real injection/bypass risk if the glob is either
  too loose (matches more than intended) or too strict (breaks a
  legitimate payload containing an unexpected character). The fixed-
  command sudo script (Decision item 3) reaches the identical sealed
  key with zero dynamic arguments in the sudoers line at all.
- **Grant `netauto-svc` direct read access to systemd's own sealing
  key** (`/var/lib/systemd/credential.secret`). Rejected - this would
  let `netauto-svc` decrypt not just this tool's own vault-pass but
  potentially every other host-key-mode `systemd-creds` secret on the
  machine, a strictly bigger privilege than the group-gated plaintext
  file being removed.
- **Obscure the ciphertext's filename/location, or avoid naming the
  mechanism in documentation.** Rejected after checking directly - the
  consuming systemd unit has to name the exact path/credential-name in
  plain text to function, in a unit file that's world-readable by
  default; obscurity here provides no real protection and was
  specifically asked about and ruled out before any code was written.

## Consequences

- `scripts/provision-accounts.sh`: plaintext `.vault_pass` creation
  replaced with `systemd-creds encrypt`; `catalyst-job-vault` group
  creation/membership kept (item 5 above), now documented as gating
  only the encrypted credential files, not the vault-pass.
- `scheduling/units.py`'s `_SERVICE_UNIT_TEMPLATE` and
  `deploy/systemd/catalyst-job-registry-refresh.service` both gain
  `LoadCredentialEncrypted=vault_pass:/etc/catalyst-center-automation-svc/vault_pass.cred`.
- `helper/cli.py`'s `build_context()` vault_pass_path resolution
  rewritten (three-step fallback, item 4). `helper/vault_credential.py`
  unchanged.
- New file: `bin/catalyst-job-vault-pass-script` (executable,
  committed with the executable bit set in git - same `git
  update-index --chmod=+x` requirement `scripts/deploy.sh`'s own header
  comment already documents for `bin/catalyst-job-helper`/
  `bin/catalyst-job-netauto-entrypoint`). `scripts/deploy.sh`'s bin/
  wrapper chown/chmod step extended to cover it too.
- `deploy/sudoers.d/netauto-svc` gains one new, fixed, wildcard-free
  `NOPASSWD` grant (item 3).
- `README.md`'s "Service / deploy" section 2/2a/3 rewritten to match -
  no more plaintext-file `cat` probes in 2a (there's no plaintext file
  to probe); probes now confirm the real decrypt path works for the
  two legitimate accounts and fails for an arbitrary operator and for
  `gnoc-service` reading the sealed file directly (it should only ever
  see the decrypted value inside its own unit's
  `$CREDENTIALS_DIRECTORY`, never the ciphertext itself).
- Same pass also fixed the README's own `$SHARED` unset-variable
  footgun that caused the `/var` incident in the first place (a hard
  `: "${SHARED:?...}"` + existence check added before any mutating
  command in that section) - the incident that prompted this whole
  ADR, closed at its own root cause too, not just the vault-pass
  consequence of it.
- 3 new/changed tests in `tests/test_helper_cli.py` (the three-step
  vault_pass_path resolution), 1 new assertion in
  `tests/test_scheduling_units.py` (the fire unit's
  `LoadCredentialEncrypted=` line).
- **Real, written-down limitation, not hidden**: `systemd-creds` does
  not protect against a sufficiently privileged local compromise of
  this host, on this host, while correctly booted - confirmed
  directly, not assumed. It
  protects against the mistake class that actually occurred (a
  misapplied permission/ACL command exposing the secret outright) and,
  with a real TPM2, against the ciphertext being copied to and
  decrypted on a different machine. Whether this VM actually has a
  usable TPM2 (vs. falling back to host-key mode) is unverified -
  `systemd-creds has-tpm2` needs running on the real host; tracked in
  `docs/ROADMAP.md`, not assumed either way.
- **Still open, deliberately not decided here**: whether this same
  sealed-vault-pass pattern should extend to `netbox`/`aws_prefix_update`
  own vault-password files - both have their own unattended,
  timer-driven surfaces (`netbox-discovery@`/`netbox-site-revise@`/
  `netbox-site-dispatch@`, `aws-prefix-feedwatch@`/`aws-prefix-heartbeat@`)
  in the identical plaintext-`ANSIBLE_VAULT_PASSWORD_FILE` shape,
  confirmed directly by reading their real systemd units - a real,
  fleet-wide follow-on, not built here (this ADR is scoped to
  `catalyst_job_scheduler` alone, the tool actually being worked on
  when the incident occurred).
