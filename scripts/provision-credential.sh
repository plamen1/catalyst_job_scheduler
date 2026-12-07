#!/usr/bin/env bash
# One-time (or rotation-time) provisioning of ONE Catalyst Center
# instance's master credential - PASSWORD ONLY (docs/adr/0006/0007) -
# as a systemd-creds-encrypted, host-bound file, named for that
# instance. The username/base_url/CA bundle for the same instance live
# separately, in the non-secret, git-tracked
# config/catalyst_centers.json (ADR-0007) - that file's own
# `credential_file` field for this instance must match the path this
# script writes to, or helper/credential.py will decrypt the wrong
# (or no) file at call time. Run on the automation VM, as root.
# Interactive by design - never pass the secret as a CLI argument or
# env var (both leak via `ps`/`/proc/<pid>/environ`); this prompts and
# reads it with no echo.
#
# This is the FIRST tool in this program to use `systemd-creds` at all
# (every other tool's credential is an Ansible-vault file instead) -
# genuinely untested against a real host before this script's first
# real run. In particular: `--name=` below is deliberately OMITTED on
# both encrypt and decrypt (helper/credential.py's own
# `decrypt_master_credential` call) for symmetry, trading away
# systemd-creds' own name-binding anti-swap protection for not
# introducing a mismatch neither side has been verified against yet -
# one file per instance (this script's own <instance-key> argument)
# already gives informal swap protection by filename; check `man
# systemd-creds` on the real host for whether `--name=` would still add
# anything on top of that. Revisit once this has actually run here -
# see docs/ROADMAP.md's M7 entry.
#
# Usage: sudo ./scripts/provision-credential.sh <instance-key>
#   <instance-key> must match a key in config/catalyst_centers.json -
#   this script warns (does not block) if it can't confirm that, since
#   the registry entry and the credential file are provisioned as two
#   separate, independent steps with no fixed ordering.
#   (re-run with the same <instance-key> to rotate - overwrites the
#   existing encrypted file after confirming, never silently)
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  echo "provision-credential: must run as root (needs systemd-creds' own host-bound key, and to write 0600 root:root)." >&2
  echo "    sudo $0 <instance-key>" >&2
  exit 1
fi

if ! command -v systemd-creds >/dev/null 2>&1; then
  echo "provision-credential: systemd-creds not found on PATH." >&2
  echo "    This host's systemd version may not support it - see docs/ROADMAP.md's" >&2
  echo "    'still open' list. There is no fallback in this script; that's a real" >&2
  echo "    decision to make (an older systemd-creds-free mechanism, or a newer" >&2
  echo "    systemd), not something to route around silently here." >&2
  exit 1
fi

INSTANCE_KEY="${1:?Usage: sudo ./scripts/provision-credential.sh <instance-key>   (must match a key in config/catalyst_centers.json)}"

REGISTRY_PATH="${CATALYST_JOB_REGISTRY:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/config/catalyst_centers.json}"
if command -v python3 >/dev/null 2>&1 && [ -f "$REGISTRY_PATH" ]; then
  python3 - "$REGISTRY_PATH" "$INSTANCE_KEY" <<'PYEOF' || true
import json, sys
path, key = sys.argv[1], sys.argv[2]
try:
    with open(path, encoding="utf-8") as f:
        registry = json.load(f)
except Exception as exc:
    print(f"provision-credential: WARNING - couldn't read/parse {path} to cross-check: {exc}", file=sys.stderr)
    sys.exit(0)
if key not in registry:
    print(f"provision-credential: WARNING - {key!r} is not a key in {path} yet - add it there too, or this credential file won't be reachable from any catalyst_center value.", file=sys.stderr)
PYEOF
fi

OUTPUT_PATH="${CATALYST_JOB_CREDENTIAL_DIR:-/etc/credstore.encrypted}/catalyst_job_master_credential__${INSTANCE_KEY}"
OUTPUT_DIR="$(dirname "$OUTPUT_PATH")"

if [ -e "$OUTPUT_PATH" ]; then
  echo "provision-credential: $OUTPUT_PATH already exists."
  read -r -p "    Overwrite (rotate the credential)? [y/N] " CONFIRM
  case "$CONFIRM" in
    [yY]|[yY][eE][sS]) ;;
    *) echo "    Aborting - existing credential left untouched." ; exit 1 ;;
  esac
fi

mkdir -p "$OUTPUT_DIR"
chmod 0700 "$OUTPUT_DIR"

echo "Enter the master service credential PASSWORD for catalyst_center ${INSTANCE_KEY} (input hidden, never echoed):"
echo "    (the username for this account lives in config/catalyst_centers.json, not here - ADR-0007)"
read -r -s CC_SECRET
echo
if [ -z "$CC_SECRET" ]; then
  echo "provision-credential: empty input, refusing to encrypt an empty credential." >&2
  exit 1
fi

# Piped straight into systemd-creds via stdin - CC_SECRET never touches
# disk unencrypted, and is unset immediately after (bash can't truly
# scrub process memory, but this at least removes the only shell
# reference to it as soon as it's no longer needed).
printf '%s' "$CC_SECRET" | systemd-creds encrypt - "$OUTPUT_PATH"
unset CC_SECRET

chmod 0600 "$OUTPUT_PATH"
chown root:root "$OUTPUT_PATH"

echo "==> Encrypted credential written to $OUTPUT_PATH (0600 root:root)."
echo "==> Verify decrypt works before trusting this:"
echo "        sudo systemd-creds decrypt $OUTPUT_PATH -"
echo "    (prints the plaintext secret to your terminal - clear your scrollback after)"
