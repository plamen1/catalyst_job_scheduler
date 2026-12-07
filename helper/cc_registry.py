"""The Catalyst Center instance registry (docs/adr/0007) - a small,
non-secret, git-tracked record of every Catalyst Center instance this
tool knows about: its base URL, the master service account's username,
a CA bundle for TLS verification, and which systemd-creds-encrypted
file holds that instance's password (helper/credential.py's own sole
decrypt call site, one file per instance now - ADR-0006 Decision item 1
always said "per instance", the code just never had a way to express
more than one file until this module existed).

Deliberately the ONLY place a Catalyst Center base URL or username can
come from. `schema/models.py`'s `JobRequest.catalyst_center` carries
just the instance KEY - never a URL, never a username - so nothing an
operator-shaped request supplies can redirect the master credential at
a host of the caller's own choosing. `dispatch.py` resolves the key
against this registry once, before any live call; `cc_client.py`'s
real M4 implementation receives an already-resolved
`CatalystCenterInstance`, never a bare string it would have to look up
itself.

Still no password here, ever - that stays the one thing in
`credential_file`, decrypted only by `helper/credential.py`.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Dict


class RegistryError(ValueError):
    """The registry file itself is missing/malformed, or a requested
    instance key isn't in it. Both are rejections dispatch.py turns into
    a clean `HelperError` (or, for `fire`, a distinct
    `configuration_error` audit event) - never a bare traceback reaching
    whoever invoked sudo.
    """


@dataclass(frozen=True)
class CatalystCenterInstance:
    """One registry entry, resolved. `key` is the same string
    `JobRequest.catalyst_center` carries - kept on the resolved object
    too so a real M4 client's error messages/logging can name the
    instance without a second lookup.
    """

    key: str
    base_url: str
    username: str
    ca_bundle: str
    credential_file: str


_REQUIRED_FIELDS = ("base_url", "username", "ca_bundle", "credential_file")


def load_registry(path: Path) -> Dict[str, CatalystCenterInstance]:
    """Reads and validates the whole registry file. Called once per
    helper invocation (cli.py's `build_context`), not cached across
    calls - this process is one-shot per sudo invocation (ADR-0007
    Decision item 6), so there is no in-process cache to go stale.
    """
    try:
        raw_text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise RegistryError(
            f"Catalyst Center registry not found: {path} - see "
            "config/catalyst_centers.example.json for the expected shape"
        ) from exc
    try:
        raw = json.loads(raw_text)
    except ValueError as exc:
        raise RegistryError(
            f"Catalyst Center registry is not valid JSON ({path}): {exc}"
        ) from exc
    if not isinstance(raw, dict):
        raise RegistryError(f"Catalyst Center registry must be a JSON object ({path})")

    registry: Dict[str, CatalystCenterInstance] = {}
    for key, entry in raw.items():
        if not isinstance(entry, dict):
            raise RegistryError(f"registry entry {key!r} must be a JSON object")
        missing = [field for field in _REQUIRED_FIELDS if field not in entry]
        if missing:
            raise RegistryError(
                f"registry entry {key!r} is missing: {', '.join(missing)}"
            )
        registry[key] = CatalystCenterInstance(
            key=key, **{field: entry[field] for field in _REQUIRED_FIELDS}
        )
    return registry


def resolve_instance(
    registry: Dict[str, CatalystCenterInstance], key: str
) -> CatalystCenterInstance:
    instance = registry.get(key)
    if instance is None:
        raise RegistryError(f"unknown catalyst_center {key!r} - not in the registry")
    return instance
