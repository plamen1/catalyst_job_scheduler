"""The sole credential-decrypt call site (docs/adr/0008, superseding
ADR-0006 Decision item 4's `systemd-creds` mechanism) - shells out to
`ansible-vault view` against this tool's own git-tracked, whole-file-
encrypted `config/catalyst_center_credentials.yml`, keyed by the same
instance key `helper/cc_registry.py` already resolved.

Deliberately NOT `ansible.parsing.vault`'s Python API - this tool has
been Ansible-free since M7 (ADR-0003/0006, see docs/ROADMAP.md), and
pulling in `ansible-core` just for this one call would reverse that.
Shelling out to the `ansible-vault` binary costs nothing extra: every
host this ever runs on already has it installed for every sibling
tool in this program.

Whole-file encryption, not `encrypt_string`/inline `!vault` values -
`ansible-vault view` decrypts the whole file in one call and this
module parses the result as YAML; a per-value `!vault` scheme would
need a different (heavier) decrypt path per entry.

Unlike `helper/credential.py` (removed, ADR-0008), this is no longer
root-only: whichever account is running this code (`netauto-svc` for
creation-time lookups, `gnoc-service` for `fire`) must itself be a
member of `catalyst-job-vault`, the dedicated group gating this tool's
own `vault_pass_path` (docs/adr/0012 - a randomly-generated key unique
to this tool, not automation-design's shared `vault-readers`/
`/etc/automation-vault/vault-pass`, which was never actually migrated
to on the real host and is superseded here regardless).
"""

from __future__ import annotations

import os
import subprocess  # nosec
from pathlib import Path
from typing import Tuple

import yaml


class CredentialDecryptError(Exception):
    """`ansible-vault view` itself failed (missing file, wrong vault
    password, binary not on PATH), or the decrypted file doesn't carry
    a username/password for the requested instance key - distinct from
    `cc_client.CatalystCenterAuthRejected`, which is Catalyst Center
    rejecting an already-decrypted credential, not this step failing to
    produce one at all. Never includes the decrypted plaintext in its
    own message - this is printed on failure, and may reach a log.
    """


def decrypt_instance_credential(
    vault_pass_path: Path,
    credentials_path: Path,
    instance_key: str,
    *,
    ansible_vault_bin: str = "ansible-vault",
) -> Tuple[str, str]:
    """Returns (username, password) for `instance_key`. Never logs,
    caches, or writes either value anywhere - the caller holds them
    only long enough to hand them to cc_client's real implementation
    (M4).
    """
    # Fixed argument list, no shell=True, and a scrubbed environment -
    # same mitigation shape as the removed helper/credential.py's own
    # systemd-creds call, not a gap to silence. HOME/ANSIBLE_LOCAL_TEMP
    # are passed through ONLY if the caller's own environment already
    # set them - never defaulted to a shared, world-writable path like
    # bare `/tmp` ourselves (that's exactly the symlink/race-prone
    # pattern bandit's B108 check exists to catch). `gnoc-service` has
    # no home directory (--no-create-home, docs/adr/0003) and systemd
    # gives it no HOME at all; if a real run ever needs Ansible scratch
    # space under `~/.ansible/tmp`, set `HOME`/`ANSIBLE_LOCAL_TEMP` to a
    # real, dedicated, non-shared directory in the systemd unit's own
    # `Environment=` lines - not invented here. Unverified against a
    # real host either way (this is `fire`'s first real caller of this
    # module).
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin")}
    for passthrough_var in ("HOME", "ANSIBLE_LOCAL_TEMP"):
        if passthrough_var in os.environ:
            env[passthrough_var] = os.environ[passthrough_var]
    try:
        result = subprocess.run(  # nosec
            [
                ansible_vault_bin,
                "view",
                "--vault-password-file",
                str(vault_pass_path),
                str(credentials_path),
            ],
            capture_output=True,
            check=True,
            text=True,
            env=env,
        )
    except FileNotFoundError as exc:
        raise CredentialDecryptError(
            f"{ansible_vault_bin!r} not found on PATH"
        ) from exc
    except subprocess.CalledProcessError as exc:
        raise CredentialDecryptError(
            f"ansible-vault view failed (exit {exc.returncode}): "
            f"{exc.stderr.strip() if exc.stderr else '(no stderr)'}"
        ) from exc

    try:
        data = yaml.safe_load(result.stdout)
    except yaml.YAMLError as exc:
        raise CredentialDecryptError(
            "decrypted credential file is not valid YAML"
        ) from exc
    if not isinstance(data, dict) or instance_key not in data:
        raise CredentialDecryptError(
            f"no credential entry for {instance_key!r} in the decrypted file"
        )
    entry = data[instance_key]
    if (
        not isinstance(entry, dict)
        or not isinstance(entry.get("username"), str)
        or not entry.get("username")
        or not isinstance(entry.get("password"), str)
        or not entry.get("password")
    ):
        raise CredentialDecryptError(
            f"credential entry for {instance_key!r} is missing username/password"
        )
    return entry["username"], entry["password"]
