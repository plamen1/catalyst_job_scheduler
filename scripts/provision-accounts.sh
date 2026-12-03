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
  # gnoc-service never decrypts anything or runs Ansible itself - it only
  # `sudo`s into bin/catalyst-job-helper (deploy/sudoers.d/gnoc-service),
  # which does all real work AS ROOT - so there is no HOME-dependent state
  # (no ~/.ssh, no ~/.ansible/tmp) this account needs a home directory for
  # at all, unlike netauto-svc (automation-design doc 14 §14.4's own
  # .service-home note - that reasoning doesn't apply here, there's
  # nothing to keep invisible inside a home this account never populates).
  # --shell nologin: no human ever logs in as this account.
  useradd --system --no-create-home --shell /usr/sbin/nologin gnoc-service
  echo "    created gnoc-service (system account, no home, no login shell)"
fi

# Deliberately NOT added to netauto-operators or netauto-admins - see
# docs/adr/0003: its only purpose is tagging "this ran as a GNOC job"
# in the audit trail, with a sudoers grant scoped to exactly the fire
# verb (deploy/sudoers.d/gnoc-service). Group membership here would
# grant capabilities this account has no business holding.
echo "==> Done. gnoc-service exists, netauto's own accounts confirmed present."
echo "    Next: ./scripts/provision-credential.sh, then install the two sudoers"
echo "    files under deploy/sudoers.d/ (see README.md's Running/Service section)."
