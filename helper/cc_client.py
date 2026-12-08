"""The Catalyst Center client interface the helper's own verbs call
through - never the raw HTTP/auth-token details, which are M4's job,
not M3's. Keeping this a real seam (a Protocol plus one deliberately-
failing implementation) means M3's dispatch logic - argument
validation, the claim/audit/credential-rejection wiring around `fire` -
is fully testable now with a fake client, while every CC-dependent verb
still fails loudly, not silently, until M4 provides a real one.

`list_catalyst_centers` is deliberately NOT part of this interface
(docs/adr/0007) - it's a pure local read of `cc_registry.py`'s own
registry, never a live Catalyst Center call, so `dispatch.py` answers
it directly from `HelperContext.registry` without going through a
client at all (real today, not blocked on M4).

Every method here takes an already-`cc_registry.resolve_instance()`-d
`CatalystCenterInstance`, never a bare `catalyst_center` string -
`dispatch.py` is the one place that resolves (and can reject) an
unknown instance key; a real M4 implementation never needs to load the
registry itself, just use the instance's own `base_url` plus whatever
`helper/vault_credential.py`/`helper/tls_policy.py` separately supply
(username/password, and the fixed CA bundle/verify policy - docs/adr/0008).
"""

from __future__ import annotations

from typing import Any, Dict, List, Protocol

from helper.cc_registry import CatalystCenterInstance


class CatalystCenterError(Exception):
    """Base for any Catalyst Center client failure."""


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
    mirrored here (minus `list-catalyst-centers`, see module docstring)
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


class NotImplementedCatalystCenterClient:
    """The real client - M4, not built yet. Every method raises a clear,
    specific error naming the milestone, rather than an unrelated
    AttributeError or (worse) a silent no-op, so a `list-templates`/
    `preview`/`fire`/`status` call against a real deployment fails in a
    way an operator or on-call engineer can actually understand.
    """

    def _not_built(self, verb: str) -> None:
        raise NotImplementedError(
            f"Catalyst Center client not implemented yet ({verb!r} needs M4) - "
            "see catalyst_job_scheduler/docs/ROADMAP.md"
        )

    def list_templates(self, instance: CatalystCenterInstance) -> List[Dict[str, Any]]:
        self._not_built("list-templates")
        return []  # pragma: no cover

    def preview(
        self, instance: CatalystCenterInstance, template_id: str
    ) -> Dict[str, Any]:
        self._not_built("preview")
        return {}  # pragma: no cover

    def deploy(
        self, instance: CatalystCenterInstance, template_id: str
    ) -> Dict[str, Any]:
        self._not_built("fire")
        return {}  # pragma: no cover

    def status(
        self, instance: CatalystCenterInstance, deployment_id: str
    ) -> Dict[str, Any]:
        self._not_built("status")
        return {}  # pragma: no cover
