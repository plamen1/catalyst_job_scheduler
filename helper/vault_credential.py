"""The sole credential-decrypt call site (docs/adr/0008, superseding
ADR-0006 Decision item 4's `systemd-creds` mechanism) - shells out to
`ansible-vault view` against this tool's own git-tracked, whole-file-
encrypted credential files: `config/catalyst_center_credentials.yml`
(instance-keyed, `decrypt_instance_credential`) and, since
docs/adr/0015, `authentication/webex_notify.yml`
(`decrypt_webex_credential`) - both go through the same
`_ansible_vault_view` subprocess call below, kept as the one place
this tool ever shells out to `ansible-vault` at all, rather than two
independent copies of the same security-relevant plumbing.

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
from typing import Any, Dict, Tuple

import yaml


class CredentialDecryptError(Exception):
    """`ansible-vault view` itself failed (missing file, wrong vault
    password, binary not on PATH), or the decrypted file doesn't carry
    the field(s) a given caller needed - distinct from
    `cc_client.CatalystCenterAuthRejected`, which is Catalyst Center
    rejecting an already-decrypted credential, not this step failing to
    produce one at all. Never includes the decrypted plaintext in its
    own message - this is printed on failure, and may reach a log.
    """


def _ansible_vault_view(
    vault_pass_path: Path,
    file_path: Path,
    *,
    ansible_vault_bin: str = "ansible-vault",
) -> Dict[str, Any]:
    """Shared subprocess call behind both credential decrypts below.
    Fixed argument list, no shell=True, and a scrubbed environment -
    same mitigation shape as the removed helper/credential.py's own
    systemd-creds call, not a gap to silence. HOME/ANSIBLE_LOCAL_TEMP
    are passed through ONLY if the caller's own environment already
    set them - never defaulted to a shared, world-writable path like
    bare `/tmp` ourselves (that's exactly the symlink/race-prone
    pattern bandit's B108 check exists to catch). `gnoc-service` has
    no home directory (--no-create-home, docs/adr/0003) and systemd
    gives it no HOME at all; if a real run ever needs Ansible scratch
    space under `~/.ansible/tmp`, set `HOME`/`ANSIBLE_LOCAL_TEMP` to a
    real, dedicated, non-shared directory in the systemd unit's own
    `Environment=` lines - not invented here.
    """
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
                str(file_path),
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
        raise CredentialDecryptError(f"{file_path} is not valid YAML") from exc
    if not isinstance(data, dict):
        raise CredentialDecryptError(
            f"{file_path}'s decrypted content is not a mapping"
        )
    return data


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
    data = _ansible_vault_view(
        vault_pass_path, credentials_path, ansible_vault_bin=ansible_vault_bin
    )
    if instance_key not in data:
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


def decrypt_webex_credential(
    vault_pass_path: Path,
    webex_notify_path: Path,
    *,
    ansible_vault_bin: str = "ansible-vault",
) -> Tuple[str, str]:
    """Returns (bot_token, room_id) from `authentication/webex_notify.yml`
    (docs/adr/0015) - the same mixed vault-wrapped/plain-field shape
    `authentication/netbox_auth.yml` already uses (`webex_bot_token`
    vault-wrapped, `webex_room_id` plain; both come back decrypted
    here either way, since `ansible-vault view` decrypts the whole
    file in one call regardless of which individual fields were
    `!vault`-wrapped inside it).
    """
    data = _ansible_vault_view(
        vault_pass_path, webex_notify_path, ansible_vault_bin=ansible_vault_bin
    )
    bot_token = data.get("webex_bot_token")
    room_id = data.get("webex_room_id")
    if (
        not isinstance(bot_token, str)
        or not bot_token
        or not isinstance(room_id, str)
        or not room_id
    ):
        raise CredentialDecryptError(
            f"{webex_notify_path} is missing webex_bot_token/webex_room_id"
        )
    return bot_token, room_id
