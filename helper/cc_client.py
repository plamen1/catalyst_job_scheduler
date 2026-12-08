"""The Catalyst Center client - M4. Mints a fresh bearer token on every
single call (`POST /dna/system/api/v1/auth/token`, Basic Auth), never
caches or reuses one across invocations - this process is one-shot per
invocation (ADR-0006/0007), so the token's lifetime only has to outlive
one call, matching ADR-0007 Decision item 6.

Deliberately plain `requests`, not the `cisco.catalystcenter` Ansible
collection - checked directly (2026-12-08) rather than assumed: the
collection has no confirmed module for template preview or deployment-
status polling (only `configuration_template_deploy` exists, and it
doesn't support `check_mode`), and its own documentation disagrees with
itself about which Catalyst Center version it actually supports. A
hand-rolled client against Cisco's own documented REST endpoints (the
same ones ROADMAP's 2026-12-02 research already found) gives full
visibility for debugging against an unconfirmed-for-3.2.3 API, instead
of stacking a second, third-party unknown on top of the first.

Every method here takes an already-`cc_registry.resolve_instance()`-d
`CatalystCenterInstance` (just `key`/`base_url` now, ADR-0008) - this
module resolves the credential (`helper/vault_credential.py`) and the
TLS policy (`helper/tls_policy.py`) itself, lazily, inside each call -
deliberately NOT loaded once at construction time, so a verb that never
actually calls Catalyst Center (`arm`/`stop`/`refresh-registry`) never
touches the credential file or the TLS policy file at all, with no
verb-gating needed in `cli.py`'s `build_context` to keep that true.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, List, Protocol

import requests

from helper import tls_policy, vault_credential
from helper.cc_registry import CatalystCenterInstance

AUTH_PATH = "/dna/system/api/v1/auth/token"
LIST_TEMPLATES_PATH = "/dna/intent/api/v1/template-programmer/template"
PREVIEW_PATH = "/dna/intent/api/v1/template-programmer/template/preview"
DEPLOY_PATH = "/dna/intent/api/v2/template-programmer/template/deploy"
STATUS_PATH = "/dna/intent/api/v1/template-programmer/template/deploy/status"


class CatalystCenterError(Exception):
    """Base for any Catalyst Center client failure - a connection/
    timeout error, a non-2xx response, or an unparseable body all
    surface as this (or a subclass), never a bare `requests` exception
    escaping this module.
    """


class CatalystCenterAuthRejected(CatalystCenterError):
    """The master credential was rejected by Catalyst Center itself -
    docs/adr/0006 Decision item 8's example: the password was rotated on
    the CC side without the credential file being updated in lockstep.
    An operational mistake, not an AD surprise, now that the account is
    CC-local. Maps to the `credential_invalid` audit event, alerts once
    via Webex (M5, not built yet), and is never retried.
    """


class CatalystCenterClient(Protocol):
    """Every live Catalyst Center call this tool ever makes, and no
    others - docs/adr/0006 Decision item 5's fixed verb allowlist,
    mirrored here (minus `list-catalyst-centers`, see `cc_registry.py`)
    as a fixed method set. No generic "make an arbitrary CC API call"
    passthrough exists anywhere in this interface.
    """

    def list_templates(
        self, instance: CatalystCenterInstance
    ) -> List[Dict[str, Any]]: ...

    def preview(
        self, instance: CatalystCenterInstance, template_id: str
    ) -> Dict[str, Any]: ...

    def deploy(
        self, instance: CatalystCenterInstance, template_id: str
    ) -> Dict[str, Any]: ...

    def status(
        self, instance: CatalystCenterInstance, deployment_id: str
    ) -> Dict[str, Any]: ...


def _verify_param(policy: tls_policy.TlsPolicy) -> Any:
    """`requests`' own `verify=` - a CA bundle path when verification
    is on, `False` when it isn't. Warns on stderr every single time
    it's off, so a disabled check can never go unnoticed in normal
    operation - docs/adr/0008's own "loudly flagged, not silent"
    requirement for this deliberately temporary state. On stderr, not
    stdout - `cli.py` prints the verb's own JSON result on stdout, and
    that must stay the only thing on it.
    """
    if not policy.verify:
        print(
            "WARNING: TLS verification is DISABLED for this Catalyst Center "
            "call (config/tls_policy.json 'verify': false) - see docs/adr/0008",
            file=sys.stderr,
        )
        return False
    return policy.ca_bundle


class RequestsCatalystCenterClient:
    """The real M4 implementation. `vault_pass_path`/`credentials_path`/
    `tls_policy_path` are resolved once per instance method call, not
    cached across calls on this object - matching every other module in
    this tool's own "loaded fresh, no in-process cache to go stale"
    convention (`cc_registry.py`, `tls_policy.py`).
    """

    def __init__(
        self,
        *,
        vault_pass_path: Path,
        credentials_path: Path,
        tls_policy_path: Path,
        ansible_vault_bin: str = "ansible-vault",
        timeout: float = 30.0,
    ) -> None:
        self._vault_pass_path = vault_pass_path
        self._credentials_path = credentials_path
        self._tls_policy_path = tls_policy_path
        self._ansible_vault_bin = ansible_vault_bin
        self._timeout = timeout

    def _authenticated_session(
        self, instance: CatalystCenterInstance
    ) -> requests.Session:
        policy = tls_policy.load_tls_policy(self._tls_policy_path)
        username, password = vault_credential.decrypt_instance_credential(
            self._vault_pass_path,
            self._credentials_path,
            instance.key,
            ansible_vault_bin=self._ansible_vault_bin,
        )
        verify = _verify_param(policy)
        try:
            response = requests.post(
                instance.base_url.rstrip("/") + AUTH_PATH,
                auth=(username, password),
                verify=verify,
                timeout=self._timeout,
            )
        except requests.RequestException as exc:
            raise CatalystCenterError(
                f"could not reach {instance.key!r} to authenticate: {exc}"
            ) from exc
        if response.status_code in (401, 403):
            raise CatalystCenterAuthRejected(
                f"Catalyst Center rejected the configured credential "
                f"(HTTP {response.status_code})"
            )
        if not response.ok:
            raise CatalystCenterError(
                f"auth call to {instance.key!r} failed (HTTP {response.status_code})"
            )
        try:
            token = response.json()["Token"]
        except (ValueError, KeyError) as exc:
            raise CatalystCenterError(
                "auth response did not contain a 'Token' field"
            ) from exc

        session = requests.Session()
        session.headers.update(
            {"X-Auth-Token": token, "Content-Type": "application/json"}
        )
        session.verify = verify
        return session

    def _request(
        self, session: requests.Session, method: str, url: str, **kwargs: Any
    ) -> Dict[str, Any]:
        try:
            response = session.request(method, url, timeout=self._timeout, **kwargs)
        except requests.RequestException as exc:
            raise CatalystCenterError(f"{method} {url} failed: {exc}") from exc
        if not response.ok:
            raise CatalystCenterError(
                f"{method} {url} returned HTTP {response.status_code}: "
                f"{response.text[:200]}"
            )
        try:
            return response.json()
        except ValueError as exc:
            raise CatalystCenterError(f"{method} {url} did not return JSON") from exc

    def list_templates(self, instance: CatalystCenterInstance) -> List[Dict[str, Any]]:
        session = self._authenticated_session(instance)
        result = self._request(
            session, "GET", instance.base_url.rstrip("/") + LIST_TEMPLATES_PATH
        )
        return result if isinstance(result, list) else result.get("response", [])

    def preview(
        self, instance: CatalystCenterInstance, template_id: str
    ) -> Dict[str, Any]:
        # `deviceId` deliberately omitted - the docs say it's optional,
        # but whether preview actually behaves usefully with no device
        # context is unverified against a real instance (ROADMAP's own
        # T1 entry already flags this; not re-asserted as working here).
        session = self._authenticated_session(instance)
        return self._request(
            session,
            "PUT",
            instance.base_url.rstrip("/") + PREVIEW_PATH,
            json={"templateId": template_id},
        )

    def deploy(
        self, instance: CatalystCenterInstance, template_id: str
    ) -> Dict[str, Any]:
        # Deliberately not built yet - Catalyst Center's deploy v2 API
        # requires an explicit `targetInfo` device list on every call
        # (ROADMAP's 2026-12-02 research); this tool has no decided
        # source for that list (raised 2026-12-08, not yet answered).
        # Raising here, not guessing a device list, is the point -
        # `_handle_fire`'s own catch-all records this as a clean
        # `failed` audit event rather than a silent no-op or a wrong
        # push to the wrong devices.
        raise NotImplementedError(
            "deploy() needs a target-device source (targetInfo) - not yet "
            "decided, see catalyst_job_scheduler/docs/ROADMAP.md's M4 entry"
        )

    def status(
        self, instance: CatalystCenterInstance, deployment_id: str
    ) -> Dict[str, Any]:
        session = self._authenticated_session(instance)
        url = instance.base_url.rstrip("/") + f"{STATUS_PATH}/{deployment_id}"
        return self._request(session, "GET", url)
