#!/usr/bin/env bash
# One-time (or rotation-time) provisioning of the CC-local master
# credential (docs/adr/0006) as a systemd-creds-encrypted, host-bound
# file - the ONLY storage mechanism for this secret (ADR-0006 Decision
# item 4). Run on the automation VM, as root. Interactive by design -
# never pass the secret as a CLI argument or env var (both leak via
# `ps`/`/proc/<pid>/environ`); this prompts and reads it with no echo.
#
# This is the FIRST tool in this program to use `systemd-creds` at all
# (every other tool's credential is an Ansible-vault file instead) -
# genuinely untested against a real host before this script's first
# real run. In particular: `--name=` below is deliberately OMITTED on
# both encrypt and decrypt (helper/credential.py's own
# `decrypt_master_credential` call) for symmetry, trading away
# systemd-creds' own name-binding anti-swap protection for not
# introducing a mismatch neither side has been verified against yet.
# Revisit once this has actually run here - see docs/ROADMAP.md's M7
# entry.
#
# Usage: sudo ./scripts/provision-credential.sh
#   (re-run to rotate - overwrites the existing encrypted file after
#   confirming, never silently)
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  echo "provision-credential: must run as root (needs systemd-creds' own host-bound key, and to write 0600 root:root)." >&2
  echo "    sudo $0" >&2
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

OUTPUT_PATH="${CATALYST_JOB_CREDENTIAL:-/etc/credstore.encrypted/catalyst_job_master_credential}"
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

echo "Enter the Catalyst Center master service credential (input hidden, never echoed):"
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
