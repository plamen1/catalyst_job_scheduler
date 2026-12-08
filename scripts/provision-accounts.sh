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

# docs/adr/0012 - this tool's own DEDICATED vault-pass, a randomly-
# generated key unique to this tool alone - supersedes ADR-0008's
# "join the shared vault-readers group" design, which was never
# actually migrated to on the real host (automation-design's own
# ADR-0005 shared-password file doesn't exist here either). Moving to
# a per-service key, not just a per-service copy of one shared value,
# means a compromise of THIS file exposes only this tool's own
# credential - not every other tool's, and not vice versa. A new
# group, not vault-readers, is the gate: exactly the two accounts that
# decrypt this tool's own credential (netauto-svc for creation-time
# lookups, gnoc-service for fire), nothing shared with any other tool.
echo "==> Creating this tool's own dedicated vault-pass (docs/adr/0012)"
VAULT_DIR="/etc/catalyst-center-automation-svc"
VAULT_PASS_PATH="$VAULT_DIR/.vault_pass"

if ! getent group catalyst-job-vault >/dev/null 2>&1; then
  groupadd --system catalyst-job-vault
  echo "    created group catalyst-job-vault"
else
  echo "    group catalyst-job-vault already exists"
fi
usermod -aG catalyst-job-vault gnoc-service
usermod -aG catalyst-job-vault netauto-svc

if [ -e "$VAULT_PASS_PATH" ]; then
  echo "    $VAULT_PASS_PATH already exists - leaving it as-is (this is a"
  echo "    rotation decision, not something this script does automatically)"
else
  mkdir -p "$VAULT_DIR"
  # Randomly generated, never a human-typed password (docs/adr/0012) -
  # a restrictive umask for the brief window before chmod below sets
  # the final, explicit mode, so the key is never world/group-readable
  # even transiently.
  ( umask 077 && openssl rand -base64 48 > "$VAULT_PASS_PATH" )
  echo "    created $VAULT_PASS_PATH - a NEW, randomly-generated master key,"
  echo "    unique to this tool, shared with no other project on this host"
fi
chown root:catalyst-job-vault "$VAULT_DIR"
chmod 0750 "$VAULT_DIR"
chown root:catalyst-job-vault "$VAULT_PASS_PATH"
chmod 0640 "$VAULT_PASS_PATH"

echo "==> Done. gnoc-service exists, netauto's own accounts confirmed present,"
echo "    this tool's own vault-pass is in place."
echo "    Next: ansible-vault encrypt config/catalyst_center_credentials.yml"
echo "    and authentication/netbox_auth.yml against $VAULT_PASS_PATH"
echo "    (see README.md's Service/deploy section), then install"
echo "    deploy/sudoers.d/netauto-svc (arm/stop only, docs/adr/0008 - gnoc-service"
echo "    needs no sudoers file at all anymore)."
