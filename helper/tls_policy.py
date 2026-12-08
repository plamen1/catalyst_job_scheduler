"""The TLS policy every Catalyst Center instance shares (docs/adr/0008)
- one fixed enterprise CA bundle path, and whether verification is even
switched on yet. Unlike `base_url`/`username` (per instance,
`cc_registry.py`), this is a single constant for the whole tool: every
real Catalyst Center instance is signed by the same enterprise CA, so
there is nothing to vary per instance here.

Deliberately NOT consumed anywhere yet - M4 (the real HTTP client) is
what will actually make a `requests` call with this policy's
`ca_bundle`/`verify` values; this module just gives it a fixed place to
read them from once it exists. Loaded fresh per invocation, same as
`cc_registry.py`, for the same reason: this process is one-shot per
sudo/direct invocation, so there is no in-process cache to go stale.

`verify=False` is a deliberate, temporary, loudly-flagged state, not a
silent default forever - see `config/tls_policy.json`'s own comment and
docs/adr/0008's Decision for when and how this flips to `True`.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


class TlsPolicyError(ValueError):
    """The policy file itself is missing/malformed - the same kind of
    rejection `cc_registry.RegistryError` is for the instance registry,
    turned into a clean `HelperError` by whichever caller loads this.
    """


@dataclass(frozen=True)
class TlsPolicy:
    ca_bundle: str
    verify: bool


_REQUIRED_FIELDS = ("ca_bundle", "verify")


def load_tls_policy(path: Path) -> TlsPolicy:
    try:
        raw_text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise TlsPolicyError(
            f"TLS policy file not found: {path} - see "
            "config/tls_policy.example.json for the expected shape"
        ) from exc
    try:
        raw = json.loads(raw_text)
    except ValueError as exc:
        raise TlsPolicyError(
            f"TLS policy file is not valid JSON ({path}): {exc}"
        ) from exc
    if not isinstance(raw, dict):
        raise TlsPolicyError(f"TLS policy file must be a JSON object ({path})")
    missing = [field for field in _REQUIRED_FIELDS if field not in raw]
    if missing:
        raise TlsPolicyError(f"TLS policy file is missing: {', '.join(missing)}")
    if not isinstance(raw["verify"], bool):
        raise TlsPolicyError("TLS policy file's 'verify' must be a JSON boolean")
    if not isinstance(raw["ca_bundle"], str) or not raw["ca_bundle"]:
        raise TlsPolicyError("TLS policy file's 'ca_bundle' must be a non-empty string")
    return TlsPolicy(ca_bundle=raw["ca_bundle"], verify=raw["verify"])
