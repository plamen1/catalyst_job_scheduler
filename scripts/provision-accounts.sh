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
  # it reads automation-design's shared /etc/automation-vault/vault-pass,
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
echo "==> Adding gnoc-service to vault-readers (docs/adr/0008)"
echo "    This lets gnoc-service decrypt automation-design's shared"
echo "    /etc/automation-vault/vault-pass directly - the SAME capability"
echo "    netauto-svc/netbox-automation-svc/aws-prefix-svc already have"
echo "    (ADR-0005), extended to a fourth account, not a new category of"
echo "    access. See automation-design doc 14 §14.11."
if ! getent group vault-readers >/dev/null 2>&1; then
  echo "    MISSING group: vault-readers - run automation-design's own" >&2
  echo "    doc 14 §14.9 step 2 bootstrap first (creates /etc/automation-vault" >&2
  echo "    and this group) before re-running this script." >&2
  exit 1
fi
usermod -aG vault-readers gnoc-service

echo "==> Done. gnoc-service exists, netauto's own accounts confirmed present."
echo "    Next: create config/catalyst_centers.json + config/catalyst_center_credentials.yml"
echo "    (see README.md's Service/deploy section), then install"
echo "    deploy/sudoers.d/netauto-svc (arm/stop only, docs/adr/0008 - gnoc-service"
echo "    needs no sudoers file at all anymore)."
