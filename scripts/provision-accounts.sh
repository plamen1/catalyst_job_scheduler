#!/usr/bin/env bash
# One-time account bootstrap for THIS tool specifically (docs/adr/0003).
# Run on the automation VM, as root, before the first real `netauto
# catalyst_job arm` or the first fire-time unit. netauto-svc/
# netauto-operators/netauto-admins are NOT this script's job - those
# are netauto's own shared accounts, bootstrapped once per host by
# that repo's own deploy/README.md (automation-design doc 14 §14.9);
# this script only confirms they already exist and creates the one
# account genuinely new here.
#
# Usage: sudo ./scripts/provision-accounts.sh
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  echo "provision-accounts: must run as root." >&2
  echo "    sudo $0" >&2
  exit 1
fi

echo "==> Confirming netauto's own shared accounts already exist (not created here)"
MISSING=0
for ACCOUNT in netauto-svc; do
  if ! id "$ACCOUNT" >/dev/null 2>&1; then
    echo "    MISSING: $ACCOUNT - run netauto's own deploy/README.md bootstrap first (automation-design doc 14 §14.9 step 1)." >&2
    MISSING=1
  else
    echo "    OK: $ACCOUNT exists"
  fi
done
for GROUP in netauto-operators netauto-admins; do
  if ! getent group "$GROUP" >/dev/null 2>&1; then
    echo "    MISSING group: $GROUP - same bootstrap as above." >&2
    MISSING=1
  else
    echo "    OK: group $GROUP exists"
  fi
done
if [ "$MISSING" -ne 0 ]; then
  echo "provision-accounts: refusing to continue - this tool's own sudoers grants" >&2
  echo "    (deploy/sudoers.d/netauto-svc) depend on netauto-svc already existing." >&2
  exit 1
fi

echo "==> Creating gnoc-service (docs/adr/0003's dedicated execution identity)"
if id gnoc-service >/dev/null 2>&1; then
  echo "    gnoc-service already exists, leaving as-is"
else
  # --system: no password aging, UID from the system range. --no-create-home:
  # gnoc-service decrypts its own credential directly now (docs/adr/0008 -
  # it reads this tool's own dedicated vault-pass file (docs/adr/0012),
  # and this tool's own git-tracked config/catalyst_center_credentials.yml,
  # neither of which is HOME-relative) and runs `fire` directly, with no
  # sudo/root crossing at all - only arm/stop still cross into root, and
  # only for writing/removing systemd unit files, unrelated to this
  # account. No ~/.ssh, no ~/.ansible/tmp either way, so there is still no
  # HOME-dependent state this account needs a home directory for, unlike
  # netauto-svc (automation-design doc 14 §14.4's own .service-home note -
  # that reasoning doesn't apply here).
  # --shell nologin: no human ever logs in as this account - automation-
  # design doc 14 §14.11 states this as a general rule now, not just a
  # property of this one account.
  useradd --system --no-create-home --shell /usr/sbin/nologin gnoc-service
  echo "    created gnoc-service (system account, no home, no login shell)"
fi

# Deliberately NOT added to netauto-operators or netauto-admins - see
# docs/adr/0003: its only purpose is tagging "this ran as a GNOC job"
# in the audit trail. Group membership beyond that would grant
# capabilities this account has no business holding.

# docs/adr/0014 - this tool's own dedicated vault-pass, same one-key-
# per-tool isolation ADR-0012 established, but now SEALED at rest
# instead of a plaintext file gated by group membership. ADR-0012's
# own plaintext design is what actually surfaced the problem this
# fixes: a single misapplied permission/ACL command (real-usage-
# caught, 2026-12-11 - a `setfacl` meant for $SHARED/var instead
# landed on the real /var) is enough to hand out the master key
# outright if it's ever sitting on disk as plaintext, no decryption
# step needed. `systemd-creds encrypt` means the exact same class of
# mistake, aimed at this file instead, leaks nothing - the ciphertext
# is useless without systemd's own separately-held key
# (/var/lib/systemd/credential.secret, or a real TPM2 if this host has
# one), which none of this script's own chown/chmod/setfacl calls ever
# touch. `catalyst-job-vault` STILL EXISTS as a group, but its job
# shrinks to exactly one thing now: gating read access to the
# ENCRYPTED credential files themselves (config/catalyst_center_
# credentials.yml, authentication/netbox_auth.yml - deploy.sh's own
# "Narrowing credential-bearing paths" step chowns those to
# root:catalyst-job-vault) - gnoc-service/netauto-svc both still need
# to read that ciphertext to hand it to `ansible-vault view` at all. It
# no longer gates anything that's a secret on its own (ciphertext
# without the now-sealed vault-pass decrypts nothing) - `fire`/
# `refresh-registry` get the real password from systemd itself
# (LoadCredentialEncrypted=, scheduling/units.py and deploy/systemd/
# catalyst-job-registry-refresh.service), and netauto-svc's own direct
# (non-unit) calls (`status`/`preview`/`list-templates`) go through the
# one fixed, wildcard-free sudoers grant below instead - see that
# grant's own comment for why this is safe to add as an exact command,
# unlike arm/stop's own `*`-wildcarded lines.
echo "==> Confirming catalyst-job-vault exists (gates the ENCRYPTED credential"
echo "    files only now, not the vault-pass itself - docs/adr/0014)"
if ! getent group catalyst-job-vault >/dev/null 2>&1; then
  groupadd --system catalyst-job-vault
  echo "    created group catalyst-job-vault"
else
  echo "    group catalyst-job-vault already exists"
fi
usermod -aG catalyst-job-vault gnoc-service
usermod -aG catalyst-job-vault netauto-svc

echo "==> Creating this tool's own dedicated, SEALED vault-pass (docs/adr/0014)"
VAULT_DIR="/etc/catalyst-center-automation-svc"
VAULT_PASS_CRED_PATH="$VAULT_DIR/vault_pass.cred"
# A fixed embedded name, always passed explicitly to both encrypt
# (here) and every decrypt call site (LoadCredentialEncrypted=NAME:path
# in both systemd units, and the --name flag in
# bin/catalyst-job-vault-pass-script) - never left to the encrypt-time
# default (empty), so every consumer validates against the same,
# explicit identity rather than relying on name-matching behavior that
# differs between LoadCredentialEncrypted= and a standalone `systemd-
# creds decrypt` call.
VAULT_PASS_CRED_NAME="vault_pass"

if ! command -v systemd-creds >/dev/null 2>&1; then
  echo "provision-accounts: systemd-creds not found - this host's systemd is" >&2
  echo "    too old for docs/adr/0014's sealed-vault-pass design. This is a" >&2
  echo "    hard requirement now, not an optional hardening step - there is" >&2
  echo "    no plaintext fallback path left in this script." >&2
  exit 1
fi

mkdir -p "$VAULT_DIR"
if [ -e "$VAULT_PASS_CRED_PATH" ]; then
  echo "    $VAULT_PASS_CRED_PATH already exists - leaving it as-is (this is a"
  echo "    rotation decision, not something this script does automatically)"
else
  # Randomly generated, never a human-typed password (docs/adr/0012's
  # own reasoning, unchanged by this ADR) - generated and piped
  # straight into systemd-creds, never written to disk as plaintext at
  # any point, not even transiently under a restrictive umask the way
  # ADR-0012's own version did.
  openssl rand -base64 48 | systemd-creds encrypt --name="$VAULT_PASS_CRED_NAME" - "$VAULT_PASS_CRED_PATH"
  echo "    created $VAULT_PASS_CRED_PATH - a NEW, randomly-generated master key,"
  echo "    unique to this tool, sealed at rest, shared with no other project"
  echo "    on this host"
fi
# root:root, 0600/0700, no group/ACL grant of any kind - nothing but
# root (and, through it, systemd's own LoadCredentialEncrypted=
# machinery) ever needs to touch this file or directory directly. This
# is a smaller, fixed blast radius than ADR-0012's own group-gated
# plaintext file: the one way in is this one sudoers grant, auditable
# in one line, not "every current and future member of a group."
# Applied unconditionally, not just on first creation - the same
# "don't trust a partially-provisioned prior state" reasoning
# deploy.sh's own chown/chmod passes already follow.
chown root:root "$VAULT_DIR" "$VAULT_PASS_CRED_PATH"
chmod 0700 "$VAULT_DIR"
chmod 0600 "$VAULT_PASS_CRED_PATH"

echo "==> Done. gnoc-service exists, netauto's own accounts confirmed present,"
echo "    this tool's own vault-pass is sealed at rest."
echo "    Next: ansible-vault encrypt config/catalyst_center_credentials.yml"
echo "    and authentication/netbox_auth.yml - the vault PASSWORD itself now"
echo "    only ever exists in memory, briefly, when something actually asks"
echo "    systemd to unseal it (see README.md's Service/deploy section for"
echo "    the exact ansible-vault invocation this needs)."
echo "    Then install deploy/sudoers.d/netauto-svc (arm/stop, PLUS the new"
echo "    fixed systemd-creds decrypt grant docs/adr/0014 adds for status/"
echo "    preview/list-templates - gnoc-service still needs no sudoers file"
echo "    at all, docs/adr/0008)."
