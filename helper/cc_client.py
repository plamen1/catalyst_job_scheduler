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

import re
import socket
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Protocol

import requests
import urllib3

from helper import tls_policy, vault_credential
from helper.cc_registry import CatalystCenterInstance

# docs/adr/0013 - the deploy POST's own response carries a field
# LITERALLY named "deploymentId", but its value is a free-text status
# sentence with the real deployment UUID embedded at the end (Cisco's
# own typo, "Deployemnt", preserved verbatim rather than silently
# corrected - it's their API's exact text, not ours), e.g.:
#   "Deployment of  Template: <templateId>.ApplicableTargets:
#    [<deviceId>]Template Deployemnt Id: <realDeploymentId>"
# Confirmed via a real deploy, 2026-12-09 Postman testing. Extracting
# the LAST UUID in the string, not the first - templateId/deviceId
# both appear earlier in the same sentence.
_UUID_RE = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)


def _extract_deployment_id(raw: str) -> str:
    matches = _UUID_RE.findall(raw)
    if not matches:
        raise CatalystCenterError(
            f"deploy response's 'deploymentId' field had no UUID in it: {raw!r}"
        )
    return matches[-1]


AUTH_PATH = "/dna/system/api/v1/auth/token"
LIST_TEMPLATES_PATH = "/dna/intent/api/v1/template-programmer/template"
PREVIEW_PATH = "/dna/intent/api/v1/template-programmer/template/preview"
# v1, not v2 - confirmed against a real deploy (2026-12-09 Postman
# testing); v2 was ADR-0010's own best guess from Cisco's docs, never
# actually exercised until now.
DEPLOY_PATH = "/dna/intent/api/v1/template-programmer/template/deploy"
STATUS_PATH = "/dna/intent/api/v1/template-programmer/template/deploy/status"
# docs/adr/0011 - confirmed against a real instance via the tool
# owner's own Postman testing, not guessed: GET .../template/{id}
# returns the template's own `tags` field directly (flat body, no
# `response` envelope - unlike every other endpoint below).
TEMPLATE_DETAIL_PATH = "/dna/intent/api/v1/template-programmer/template"
TAG_PATH = "/dna/intent/api/v1/tag"
# docs/adr/0011 - tool-owner decision, 2026-12-08: `list_templates`
# only ever returns templates belonging to ONE Catalyst Center project,
# created specifically for this tool's own use - never every project
# in the instance. A literal code constant, not a config file,
# matching the same "hardcode it" phrasing already used for the
# exactly-one-tag/exactly-one-device rules above - update this once
# the real project exists and its exact name is confirmed (case-
# sensitive exact match against each template's own `projectName`
# field, confirmed present on every entry `list_templates` already
# gets back - no second "list projects" call needed to resolve a name
# to an id, since the template list response already carries it).
TEMPLATE_PROJECT_NAME = "Auto-Switchport-VLAN-Change"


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


class TargetResolutionRejected(CatalystCenterError):
    """docs/adr/0011 - a KNOWN, anticipated guardrail rejected this
    template/device combination (not a connection error, not a bug) -
    `guard` names which one, matching `jobstore/audit_log.py`'s own
    `rejected` action vocabulary (`guard` field, already reserved for
    exactly this: "M4's switch-count-cap/deny-list guardrail
    rejections"). Four guards, all raised by
    `RequestsCatalystCenterClient.resolve_target_device`:
      - "no_template_tag" - the template has no tag at all. Tool-owner
        decision (2026-12-08): every template MUST have exactly one
        tag; this is the enforcement of that, not an edge case to work
        around.
      - "ambiguous_template_tag" - the template has more than one tag;
        which one determines the device isn't decidable, so this
        refuses rather than guessing.
      - "zero_online_devices" - the tag resolved to zero devices with
        `reachabilityStatus == "Reachable"` (confirmed field name, same
        Postman testing) - an offline device needs a human to fix it
        manually, never retried automatically here.
      - "multiple_target_devices" - the tag resolved to more than one
        online device. Hardcoded to reject (tool-owner decision,
        2026-12-08): v1's intent is execution against exactly one
        device per template on a recurring schedule; expanding to
        multiple is a deliberate future decision, not something this
        silently allows by accident.
    """

    def __init__(self, guard: str, message: str) -> None:
        super().__init__(message)
        self.guard = guard


class ResolvedTarget(NamedTuple):
    """`resolve_target_device`'s own return shape (automation-design
    doc 17/ADR-0007, 2026-12-24) - carries the template's own human
    `name` alongside the resolved `device`, both read off the exact same
    template-detail GET this method already makes, rather than a second
    API call just to get the name. Previously this method returned the
    bare device dict and the name was never fetched at all by any
    caller of this method (only `deploy()`'s own, separate
    `_resolve_template_params()` call fetched it, for CLI rendering, not
    for display)."""

    device: Dict[str, Any]
    template_name: str


class CatalystCenterClient(Protocol):
    """Every live Catalyst Center call this tool ever makes, and no
    others - docs/adr/0006 Decision item 5's fixed verb allowlist,
    mirrored here (minus `list-catalyst-centers`, see `cc_registry.py`)
    as a fixed method set. No generic "make an arbitrary CC API call"
    passthrough exists anywhere in this interface. `resolve_target_device`
    (docs/adr/0011) is the one addition that isn't itself a top-level
    CLI verb - it's used by both `arm` (validation only, result
    discarded) and `deploy` (the real device to push to).
    """

    def list_templates(
        self, instance: CatalystCenterInstance
    ) -> List[Dict[str, Any]]: ...

    def preview(
        self, instance: CatalystCenterInstance, template_id: str
    ) -> Dict[str, Any]: ...

    def resolve_target_device(
        self, instance: CatalystCenterInstance, template_id: str
    ) -> ResolvedTarget: ...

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

    Also silences `urllib3`'s own `InsecureRequestWarning` - real-usage
    finding (2026-12-24): a single `preview`/`arm` call makes 2-3 HTTP
    requests (auth, template lookup, the verb's own call), and urllib3
    raises that warning again on every one of them, burying the one
    custom line above (and netauto's own template-summary line printed
    around it) under a wall of identical noise. `disable_warnings` is
    process-wide and safe here specifically because this function's own
    print already satisfies the "loudly flagged" requirement every time
    it runs - urllib3's copy carries no information ours doesn't.
    """
    if not policy.verify:
        print(
            "WARNING: TLS verification is DISABLED for this Catalyst Center "
            "call (config/tls_policy.json 'verify': false) - see docs/adr/0008",
            file=sys.stderr,
        )
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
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
        template_project_name: str = TEMPLATE_PROJECT_NAME,
    ) -> None:
        self._vault_pass_path = vault_pass_path
        self._credentials_path = credentials_path
        self._tls_policy_path = tls_policy_path
        self._ansible_vault_bin = ansible_vault_bin
        self._timeout = timeout
        self._template_project_name = template_project_name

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
        templates = result if isinstance(result, list) else result.get("response", [])
        # docs/adr/0011 - only this one, tool-owner-created project's
        # own templates, never every project in the instance. Filtered
        # client-side on the already-confirmed `projectName` field
        # every entry carries - no separate "list projects" call
        # needed to resolve a name to an id first.
        return [
            template
            for template in templates
            if template.get("projectName") == self._template_project_name
        ]

    def _resolve_template_params(
        self,
        session: requests.Session,
        instance: CatalystCenterInstance,
        template_id: str,
    ) -> Dict[str, str]:
        """docs/adr/0013's 4 real Catalyst Center template variables
        (confirmed by the tool owner, not our own audit metadata) -
        that template's own CLI renders them into the device's running-
        config so a network engineer reading `show run` later can see
        which automation/user/template/time changed it. Shared by
        `deploy()` (which also needs a real target device) and
        `preview()` (which doesn't - real-usage-caught gap, 2026-12-23:
        `preview`'s own PUT never sent this at all, so Catalyst Center
        rendered the template with all 4 fields empty and came back
        with three `DATA_MISSING` validationErrors naming them).
        """
        template = self._request(
            session,
            "GET",
            instance.base_url.rstrip("/") + f"{TEMPLATE_DETAIL_PATH}/{template_id}",
        )
        # Falls back to the raw id only if a real template somehow has
        # no "name" field - confirmed present on every real template
        # seen so far (tshoot/log_output.txt), not expected to trigger.
        template_name = template.get("name", template_id)
        # `username` is this SAME instance's own decrypted CC credential
        # - re-decrypted here rather than threading it out of
        # `_authenticated_session` (which 4 other methods call and
        # don't need it from) to keep that method's signature untouched
        # for all of them.
        username, _password = vault_credential.decrypt_instance_credential(
            self._vault_pass_path,
            self._credentials_path,
            instance.key,
            ansible_vault_bin=self._ansible_vault_bin,
        )
        # Tool-owner-confirmed format (2026-12-09): the automation
        # host's own configured local timezone, not UTC - e.g.
        # "Dec 09 2026 15:36 EST". If the host's own TZ is misconfigured
        # (left at UTC), %Z prints "UTC" here, not a silent wrong
        # answer - visible in the rendered CLI itself if that happens.
        now_str = datetime.now().astimezone().strftime("%b %d %Y %H:%M %Z")
        return {
            "automation_vm": socket.gethostname(),
            "template": template_name,
            "username": username,
            "time": now_str,
        }

    def preview(
        self, instance: CatalystCenterInstance, template_id: str
    ) -> Dict[str, Any]:
        # `deviceId` deliberately omitted - the docs say it's optional,
        # and this is now confirmed working without one against a real
        # instance (tshoot/log_output.txt, 2026-12-23: cliPreview
        # rendered real CLI content with deviceId absent from the
        # request and null in Catalyst Center's own response) - ROADMAP's
        # T1 entry's "unverified" note is stale on this specific point.
        session = self._authenticated_session(instance)
        params = self._resolve_template_params(session, instance, template_id)
        return self._request(
            session,
            "PUT",
            instance.base_url.rstrip("/") + PREVIEW_PATH,
            json={"templateId": template_id, "params": params},
        )

    def resolve_target_device(
        self, instance: CatalystCenterInstance, template_id: str
    ) -> ResolvedTarget:
        """docs/adr/0011 - the one, hardcoded-to-exactly-one target
        device for `template_id`: its tag's own online membership.
        Used by `arm` (to reject a misconfigured template immediately,
        before a job is ever created) and by `deploy` (to get the real
        device to push to) - same method, same rules, both times.

        Also returns the template's own human `name` (automation-design
        doc 17/ADR-0007) - read off this same template-detail response,
        never a second API call just for display.
        """
        session = self._authenticated_session(instance)
        template = self._request(
            session,
            "GET",
            instance.base_url.rstrip("/") + f"{TEMPLATE_DETAIL_PATH}/{template_id}",
        )
        # Falls back to the raw id only if a real template somehow has
        # no "name" field - same fallback _resolve_template_params()
        # already uses, confirmed present on every real template seen
        # so far (tshoot/log_output.txt).
        template_name = template.get("name", template_id)
        tags = template.get("tags") or []
        if not tags:
            raise TargetResolutionRejected(
                "no_template_tag",
                f"template {template_id!r} has no tag - every template must "
                "have exactly one tag to resolve its target device (docs/adr/0011)",
            )
        if len(tags) > 1:
            raise TargetResolutionRejected(
                "ambiguous_template_tag",
                f"template {template_id!r} has {len(tags)} tags - exactly one "
                "is required to resolve its target device unambiguously",
            )
        tag = tags[0]

        members_result = self._request(
            session,
            "GET",
            instance.base_url.rstrip("/") + f"{TAG_PATH}/{tag['id']}/member",
            params={"memberType": "networkdevice"},
        )
        members = (
            members_result
            if isinstance(members_result, list)
            else members_result.get("response", [])
        )
        online = [d for d in members if d.get("reachabilityStatus") == "Reachable"]
        if not online:
            raise TargetResolutionRejected(
                "zero_online_devices",
                f"tag {tag['name']!r} (template {template_id!r}) resolved to "
                "zero online devices - an offline device needs a human fix, "
                "never retried automatically",
            )
        if len(online) > 1:
            raise TargetResolutionRejected(
                "multiple_target_devices",
                f"tag {tag['name']!r} (template {template_id!r}) resolved to "
                f"{len(online)} online devices - exactly one is required "
                "(hardcoded, docs/adr/0011 - v1's intent is one device per "
                "template)",
            )
        return ResolvedTarget(device=online[0], template_name=template_name)

    def deploy(
        self, instance: CatalystCenterInstance, template_id: str
    ) -> Dict[str, Any]:
        """Real as of docs/adr/0013, confirmed against a live deploy
        (2026-12-09). Raises `TargetResolutionRejected` (a known,
        anticipated guardrail, mapped to the `rejected` audit action)
        if the template/device setup is wrong - unchanged from before.

        Polling to a terminal state is deliberately NOT done here -
        that's `_handle_fire`'s own job (`helper/dispatch.py`), which
        calls `status()` in a loop with this method's returned
        `deployment_id`. Keeping this method a single POST, not a
        blocking POST+poll, means `status()` stays the one method both
        the fire-time flow and an operator's own manual `status` verb
        call through - no duplicated polling logic in two places.
        """
        target = self.resolve_target_device(instance, template_id)

        session = self._authenticated_session(instance)
        params = self._resolve_template_params(session, instance, template_id)
        # Reuses resolve_target_device()'s own already-fetched name
        # (same template-detail GET) rather than params["template"] -
        # both come from the identical "name" field today, but this is
        # the one ResolvedTarget.template_name actually exists to avoid
        # re-deriving from a second response.
        template_name = target.template_name

        body = {
            "forcePushTemplate": True,
            "isComposite": False,
            "templateId": template_id,
            "targetInfo": [
                {
                    "id": target.device["instanceUuid"],
                    "type": "MANAGED_DEVICE_UUID",
                    "params": params,
                }
            ],
        }
        response = self._request(
            session, "POST", instance.base_url.rstrip("/") + DEPLOY_PATH, json=body
        )
        raw_deployment_id = response.get("deploymentId")
        if not isinstance(raw_deployment_id, str):
            raise CatalystCenterError(
                "deploy response did not contain a 'deploymentId' string: "
                f"{response!r}"
            )
        return {
            "deployment_id": _extract_deployment_id(raw_deployment_id),
            "template_name": template_name,
            "device_id": target.device["instanceUuid"],
        }

    def status(
        self, instance: CatalystCenterInstance, deployment_id: str
    ) -> Dict[str, Any]:
        session = self._authenticated_session(instance)
        url = instance.base_url.rstrip("/") + f"{STATUS_PATH}/{deployment_id}"
        return self._request(session, "GET", url)
