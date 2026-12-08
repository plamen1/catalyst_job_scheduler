"""Fetches the Catalyst Center instance list from NetBox (docs/adr/0009)
- the sole call site for `ansible-inventory` against this tool's own
`inventories/production/netbox_catalyst_centers.yml` (a real
`netbox.netbox.nb_inventory` plugin config, tool-owner-authored and
tool-owner-directed to be consumed as-is, not reimplemented as a plain
`requests` call).

This is a deliberate, scoped exception to this tool's own Ansible-free
stance (ADR-0003/0006, M7) - `ansible-core` + the `netbox.netbox`
collection are real dependencies now, but only for this one verb
(`refresh-registry`); nothing else in this tool runs Ansible. Shelling
out to the `ansible-inventory` CLI (not `ansible.inventory`'s Python
API) keeps this symmetric with every other subprocess-based decrypt/
query in `helper/` (`vault_credential.py`, `unit_install.py`) rather
than embedding Ansible's own runtime into this process.

The vault-encrypted `netbox_corp_api_read_token` is resolved the same
way `netbox`'s own `SiteScheduleRevise.yml` already resolves it on a
real host - passed as Ansible extra-vars from a flat file
(`-e "@authentication/netbox_auth.yml"`), not via group_vars/host_vars
placement relative to the inventory file. That real-host precedent is
why this module trusts `-e "@..."` rather than the untested
alternative (this module's own first draft assumed group_vars
placement might be needed - checking the sibling repo's own already-
working unit found a simpler, already-proven mechanism instead).
"""

from __future__ import annotations

import json
import os
import subprocess  # nosec
from pathlib import Path
from typing import Dict, Optional


class NetboxRefreshError(Exception):
    """`ansible-inventory` itself failed (binary/collection missing,
    bad vault password, NetBox unreachable, malformed JSON), or a
    resolved host is missing `base_url` or has a non-`https://` one -
    the latter is a hard failure, never a skip: a `catalyst_centers.json`
    entry whose `base_url` can carry Basic Auth in cleartext is worse
    than refusing to refresh at all.
    """


def fetch_registry_from_netbox(
    inventory_path: Path,
    auth_vars_path: Path,
    *,
    vault_pass_path: Optional[Path] = None,
    ansible_inventory_bin: str = "ansible-inventory",
    collections_path: Optional[Path] = None,
) -> Dict[str, str]:
    """Returns {device_name: base_url} for every host the inventory
    plugin resolves - the device name is the same stable key
    `JobRequest.catalyst_center`/`config/catalyst_centers.json` already
    use (docs/adr/0008's own "key = NetBox device name" decision).
    Never caches anything - this is one-shot, called only from the
    `refresh-registry` verb, same "no in-process cache to go stale"
    reasoning as `cc_registry.load_registry`.

    `auth_vars_path` is itself ansible-vault-encrypted
    (`authentication/netbox_auth.yml`) - `vault_pass_path` is what lets
    `-e "@..."` transparently decrypt it, same `ANSIBLE_VAULT_PASSWORD_FILE`
    mechanism `netbox`'s own `netbox-site-revise@.service` already uses
    for the identical token on a real host.
    """
    env = dict(os.environ)
    if collections_path is not None:
        env["ANSIBLE_COLLECTIONS_PATH"] = str(collections_path)
    if vault_pass_path is not None:
        env["ANSIBLE_VAULT_PASSWORD_FILE"] = str(vault_pass_path)
    try:
        result = subprocess.run(  # nosec
            [
                ansible_inventory_bin,
                "--list",
                "-i",
                str(inventory_path),
                "-e",
                f"@{auth_vars_path}",
            ],
            capture_output=True,
            check=True,
            text=True,
            env=env,
        )
    except FileNotFoundError as exc:
        raise NetboxRefreshError(
            f"{ansible_inventory_bin!r} not found on PATH - is ansible-core "
            "installed in this tool's own venv?"
        ) from exc
    except subprocess.CalledProcessError as exc:
        raise NetboxRefreshError(
            f"ansible-inventory failed (exit {exc.returncode}): "
            f"{exc.stderr.strip() if exc.stderr else '(no stderr)'}"
        ) from exc

    try:
        data = json.loads(result.stdout)
    except ValueError as exc:
        raise NetboxRefreshError("ansible-inventory did not return valid JSON") from exc

    # A real `ansible-inventory --list` run always has `_meta.hostvars`,
    # even when it resolved zero hosts (an empty dict there is a
    # legitimate "nothing matched the role filter yet" result, not an
    # error) - only a MISSING key means the output isn't really what
    # this function expects at all.
    meta = data.get("_meta")
    if not isinstance(meta, dict) or "hostvars" not in meta:
        raise NetboxRefreshError(
            "ansible-inventory output has no usable '_meta.hostvars'"
        )
    hostvars = meta["hostvars"]
    if not isinstance(hostvars, dict):
        raise NetboxRefreshError(
            "ansible-inventory output has no usable '_meta.hostvars'"
        )

    registry: Dict[str, str] = {}
    for host, facts in hostvars.items():
        if not isinstance(facts, dict) or "base_url" not in facts:
            raise NetboxRefreshError(
                f"NetBox device {host!r} (role net-catalyst-center) has no "
                "base_url custom field set - fix it in NetBox before refreshing"
            )
        base_url = facts["base_url"]
        if not isinstance(base_url, str) or not base_url.startswith("https://"):
            raise NetboxRefreshError(
                f"NetBox device {host!r}'s base_url is not an https:// URL "
                f"({base_url!r}) - refusing to refresh with a value that "
                "could send Basic Auth in cleartext"
            )
        registry[host] = base_url
    return registry
