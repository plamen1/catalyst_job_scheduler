# Finding: `netauto-svc` can't decrypt the vault-pass on the real host

**Status: resolved (2026-12-21).** Found 2026-12-17/18 during the first completed real
deploy of `v0.1.2` (`tshoot/log_output.txt`, commits `fcdab41`,
`9af7002`, `4c75d13`, `b2d66c0`). See `docs/ROADMAP.md`'s matching
2026-12-17/18 entry for the deploy narrative — this file is the
runbook for closing the gap it found, per doc 06 §6.2/§6.3's
decision/finding split.

## Symptom, in order

Same probe command, run twice, two different failures:

1. First run (before `/etc/sudoers.d/catalyst-job-netauto-svc` was
   installed/refreshed on the host):
   ```
   sudo: a password is required
   ```
   — sudo itself rejected the call. Fixed by installing/refreshing the
   sudoers file from `deploy/sudoers.d/netauto-svc` (that step is done
   as of `b2d66c0` — the error below confirms sudo now lets the call
   through).

2. Second run (current, open):
   ```
   Failed to read encrypted credential data: No such file or directory
   ```
   — sudo now succeeds, but `systemd-creds` itself can't find
   `/etc/catalyst-center-automation-svc/vault_pass.cred`. The file
   doesn't exist on this host yet.

## Why you cannot just run `provision-accounts.sh` to fix this

`scripts/provision-accounts.sh`'s own auto-provisioning line:
```bash
openssl rand -base64 48 | systemd-creds encrypt --name="$VAULT_PASS_CRED_NAME" - "$VAULT_PASS_CRED_PATH"
```
generates a **brand-new random password** and seals *that* — it does
NOT seal the existing vault-pass value. This host already has two real,
committed-to-git credential files encrypted with the **old** plaintext
vault-pass value under ADR-0012's original path
(`config/catalyst_center_credentials.yml`,
`authentication/netbox_auth.yml`). If `vault_pass.cred` is created by
this auto-generate path instead of by sealing the existing value, those
two files become permanently undecryptable — there's no way to recover
the old key once a new random one has overwritten its only sealed copy.

## The fix — seal the existing value, don't generate a new one

Run this directly on the VM, in order, stopping at the first check that
fails:

```bash
# 1. Confirm the OLD plaintext value is still on disk before touching
#    anything. If this says NOT FOUND, STOP — do not run step 2, and
#    tell whoever's driving this before doing anything else. If the old
#    plaintext is already gone, the two already-encrypted credential
#    files may already be unrecoverable with any command run now, and
#    that needs to be confirmed (e.g. by trying to decrypt them with
#    whatever value you believe the original vault-pass to be) before
#    generating any new key.
sudo test -f /etc/catalyst-center-automation-svc/.vault_pass \
  && echo "old plaintext present - proceed" \
  || echo "NOT FOUND - stop here"

# 2. Seal the existing value into the new systemd-creds path. This does
#    NOT generate a new password - it encrypts the exact bytes already
#    in the plaintext file.
sudo systemd-creds encrypt --name=vault_pass \
  /etc/catalyst-center-automation-svc/.vault_pass \
  /etc/catalyst-center-automation-svc/vault_pass.cred

# 3. Confirm the sealed copy decrypts back to the exact same value
#    before removing the plaintext original. Compare the two outputs
#    by eye - do not proceed to step 4 if they differ.
sudo systemd-creds decrypt --name=vault_pass /etc/catalyst-center-automation-svc/vault_pass.cred -
sudo cat /etc/catalyst-center-automation-svc/.vault_pass

# 4. Only once step 3's two outputs matched: remove the plaintext
#    original so there's a single source of truth going forward.
sudo shred -u /etc/catalyst-center-automation-svc/.vault_pass

# 5. Re-run the probe that's been failing. This is the same command
#    from tshoot/log_output.txt - it should now succeed instead of
#    erroring.
sudo -u netauto-svc sudo -n /usr/bin/systemd-creds decrypt --name=vault_pass /etc/catalyst-center-automation-svc/vault_pass.cred >/dev/null \
  && echo "confirmed: netauto-svc can decrypt the vault-pass via the sudo-gated grant" \
  || echo "netauto-svc still can't - check the cred file above"

# 6. Once step 5 passes, confirm the two already-committed credential
#    files actually decrypt with this vault-pass end to end (the real
#    point of all of this - a passing step 5 only proves systemd-creds
#    works, not that the vault-pass it returns is the right one):
sudo -u netauto-svc ansible-vault view config/catalyst_center_credentials.yml \
  --vault-password-file bin/catalyst-job-vault-pass-script
sudo -u netauto-svc ansible-vault view authentication/netbox_auth.yml \
  --vault-password-file bin/catalyst-job-vault-pass-script
```

## When this is closed

Report back which step this stopped at, if any, and the result of step
6. Once step 6 confirms both files decrypt cleanly, this finding is
resolved and `docs/ROADMAP.md`'s open-task note should be updated to
say so (dated entry, not a rewrite of the existing one — same
append-only convention as the rest of that file).
