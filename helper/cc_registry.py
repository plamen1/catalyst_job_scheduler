"""The Catalyst Center instance registry (docs/adr/0007, reshaped by
docs/adr/0008) - a small, non-secret, git-tracked record of every
Catalyst Center instance this tool knows about: just its base URL.

`username` moved out of this file in ADR-0008, to sit alongside
`password` in the same ansible-vault-encrypted entry
(`helper/vault_credential.py`) instead of splitting an auth pair across
two independently-provisioned files - ADR-0007's own "Alternatives
considered" named that split's username/password drift risk as an
accepted trade-off; keeping both halves of one credential in one place
removes it rather than accepting it. TLS verification (the enterprise
CA bundle path, and whether verification is even on yet) is a single
fixed policy shared by every instance, not a per-instance field either
- see `helper/tls_policy.py`.

Deliberately the ONLY place a Catalyst Center base URL can come from.
`schema/models.py`'s `JobRequest.catalyst_center` carries just the
instance KEY - never a URL - so nothing an operator-shaped request
supplies can redirect the master credential at a host of the caller's
own choosing. `dispatch.py` resolves the key against this registry
once, before any live call; `cc_client.py`'s real M4 implementation
receives an already-resolved `CatalystCenterInstance`, never a bare
string it would have to look up itself. The SAME key is also what
`helper/vault_credential.py` looks up in the credential file - resolve
the registry first, then use the resolved `key` (never the raw,
caller-supplied string) for that second lookup.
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
    instance without a second lookup, and so it doubles as the key into
    `helper/vault_credential.py`'s own credential file (username AND
    password both live there now, ADR-0008).
    """

    key: str
    base_url: str


_REQUIRED_FIELDS = ("base_url",)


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
