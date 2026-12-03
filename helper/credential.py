"""The sole `systemd-creds decrypt` call site (docs/adr/0006 Decision
item 4) - whether reached servicing an interactive creation-time
request or the fire-time unit, this is the one function that ever
shells out to it. Deliberately a thin subprocess wrapper, not a
systemd-creds Python binding (none exists) - mockable in tests via
monkeypatching `subprocess.run`, the same pattern netauto.dispatch.run()
already uses for ansible-playbook.

Whether the real deployment host's systemd version even supports
`systemd-creds`, and whether decrypt genuinely needs root with no TPM,
are both still unverified against a real host (docs/ROADMAP.md) - this
module cannot settle either question from a dev machine with no
systemd at all.
"""

from __future__ import annotations

import subprocess  # nosec
from pathlib import Path


class CredentialDecryptError(Exception):
    """`systemd-creds decrypt` itself failed (missing file, unsupported
    systemd version, wrong host-bound key) - distinct from
    `cc_client.CatalystCenterAuthRejected`, which is Catalyst Center
    rejecting an already-decrypted credential, not this step failing to
    produce one at all.
    """


def decrypt_master_credential(encrypted_path: Path) -> str:
    """Returns the decrypted secret as text. Never logs, caches, or
    writes the result anywhere - the caller (cli.py) holds it only long
    enough to hand it to cc_client's real implementation (M4).
    """
    try:
        # This program's whole reason to exist is mediating the one real
        # call to systemd-creds; a fixed argument list with no
        # shell=True (and relying on PATH, not a caller-controlled
        # partial path) is the actual mitigation, not a gap to silence.
        result = subprocess.run(  # nosec
            ["systemd-creds", "decrypt", str(encrypted_path), "-"],
            capture_output=True,
            check=True,
            text=True,
        )
    except FileNotFoundError as exc:
        raise CredentialDecryptError(
            "systemd-creds not found on PATH - this host's systemd version "
            "may not support it (see docs/ROADMAP.md)"
        ) from exc
    except subprocess.CalledProcessError as exc:
        raise CredentialDecryptError(
            f"systemd-creds decrypt failed (exit {exc.returncode}): "
            f"{exc.stderr.strip() if exc.stderr else '(no stderr)'}"
        ) from exc
    return result.stdout
