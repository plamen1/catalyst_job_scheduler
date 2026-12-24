from pathlib import Path

import pytest
import requests

from helper import cc_client, tls_policy, vault_credential
from helper.cc_client import (
    CatalystCenterAuthRejected,
    CatalystCenterError,
    RequestsCatalystCenterClient,
)
from helper.cc_registry import CatalystCenterInstance

INSTANCE = CatalystCenterInstance(
    key="dc-east",
    base_url="https://cc-east.example.com",
)

_POLICY_VERIFY_ON = tls_policy.TlsPolicy(ca_bundle="/etc/ssl/ca.pem", verify=True)
_POLICY_VERIFY_OFF = tls_policy.TlsPolicy(ca_bundle="/etc/ssl/ca.pem", verify=False)


class _FakeResponse:
    def __init__(self, status_code=200, json_data=None, text=""):
        self.status_code = status_code
        self._json_data = json_data if json_data is not None else {}
        self.text = text
        self.ok = 200 <= status_code < 300

    def json(self):
        return self._json_data


TEST_PROJECT = "GNOC Automation"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(
        vault_credential,
        "decrypt_instance_credential",
        lambda *a, **k: ("svc-catalyst-job", "s3cret"),
    )
    monkeypatch.setattr(tls_policy, "load_tls_policy", lambda path: _POLICY_VERIFY_ON)
    return RequestsCatalystCenterClient(
        vault_pass_path=Path("/etc/catalyst-center-automation-svc/.vault_pass"),
        credentials_path=Path("/opt/x/config/catalyst_center_credentials.yml"),
        tls_policy_path=Path("/opt/x/config/tls_policy.json"),
        template_project_name=TEST_PROJECT,
    )


def _patch_auth_ok(monkeypatch, token="abc-token"):
    monkeypatch.setattr(
        cc_client.requests,
        "post",
        lambda *a, **k: _FakeResponse(200, {"Token": token}),
    )


# --- authentication ----------------------------------------------------------


def test_authenticated_session_sends_basic_auth_and_sets_x_auth_token(
    client, monkeypatch
):
    captured = {}

    def fake_post(url, **kwargs):
        captured["url"] = url
        captured["auth"] = kwargs.get("auth")
        captured["verify"] = kwargs.get("verify")
        return _FakeResponse(200, {"Token": "the-token"})

    monkeypatch.setattr(cc_client.requests, "post", fake_post)
    session = client._authenticated_session(INSTANCE)

    assert captured["url"] == "https://cc-east.example.com/dna/system/api/v1/auth/token"
    assert captured["auth"] == ("svc-catalyst-job", "s3cret")
    assert captured["verify"] == "/etc/ssl/ca.pem"  # verify=True -> ca_bundle path
    assert session.headers["X-Auth-Token"] == "the-token"


def test_authenticated_session_warns_and_uses_false_when_verify_off(
    client, monkeypatch, capsys
):
    monkeypatch.setattr(tls_policy, "load_tls_policy", lambda path: _POLICY_VERIFY_OFF)
    captured = {}

    def fake_post(url, **kwargs):
        captured["verify"] = kwargs.get("verify")
        return _FakeResponse(200, {"Token": "t"})

    monkeypatch.setattr(cc_client.requests, "post", fake_post)
    client._authenticated_session(INSTANCE)

    assert captured["verify"] is False
    assert "WARNING" in capsys.readouterr().err


def test_verify_off_disables_urllib3s_own_insecure_request_warning(
    client, monkeypatch, capsys
):
    """Real-usage finding 2026-12-24: urllib3's own InsecureRequestWarning
    repeats once per HTTP call (2-3 per preview/arm) and buried the one
    deliberate warning above (plus netauto's own template-summary line
    printed around it) under a wall of identical noise - our own print
    already satisfies the "loudly flagged" requirement every call, so
    urllib3's copy is silenced process-wide instead."""
    monkeypatch.setattr(tls_policy, "load_tls_policy", lambda path: _POLICY_VERIFY_OFF)
    _patch_auth_ok(monkeypatch)
    calls = []
    monkeypatch.setattr(
        cc_client.urllib3,
        "disable_warnings",
        lambda category: calls.append(category),
    )

    client._authenticated_session(INSTANCE)

    assert calls == [cc_client.urllib3.exceptions.InsecureRequestWarning]


def test_verify_on_never_touches_urllib3s_warning_filter(client, monkeypatch):
    calls = []
    monkeypatch.setattr(
        cc_client.urllib3, "disable_warnings", lambda category: calls.append(category)
    )
    _patch_auth_ok(monkeypatch)

    client._authenticated_session(INSTANCE)

    assert calls == []


def test_auth_rejected_on_401(client, monkeypatch):
    monkeypatch.setattr(cc_client.requests, "post", lambda *a, **k: _FakeResponse(401))
    with pytest.raises(CatalystCenterAuthRejected):
        client._authenticated_session(INSTANCE)


def test_auth_rejected_on_403(client, monkeypatch):
    monkeypatch.setattr(cc_client.requests, "post", lambda *a, **k: _FakeResponse(403))
    with pytest.raises(CatalystCenterAuthRejected):
        client._authenticated_session(INSTANCE)


def test_auth_connection_error_raises_catalyst_center_error(client, monkeypatch):
    def fake_post(*a, **k):
        raise requests.ConnectionError("no route to host")

    monkeypatch.setattr(cc_client.requests, "post", fake_post)
    with pytest.raises(CatalystCenterError, match="could not reach"):
        client._authenticated_session(INSTANCE)


def test_auth_missing_token_field_raises(client, monkeypatch):
    monkeypatch.setattr(
        cc_client.requests, "post", lambda *a, **k: _FakeResponse(200, {})
    )
    with pytest.raises(CatalystCenterError, match="Token"):
        client._authenticated_session(INSTANCE)


def test_auth_other_failure_status_raises(client, monkeypatch):
    monkeypatch.setattr(cc_client.requests, "post", lambda *a, **k: _FakeResponse(500))
    with pytest.raises(CatalystCenterError):
        client._authenticated_session(INSTANCE)


# --- list_templates / preview / status --------------------------------------


def test_list_templates_returns_list_response(client, monkeypatch):
    _patch_auth_ok(monkeypatch)
    monkeypatch.setattr(
        requests.Session,
        "request",
        lambda self, method, url, **k: _FakeResponse(
            200, [{"id": "t1", "projectName": TEST_PROJECT}]
        ),
    )
    assert client.list_templates(INSTANCE) == [
        {"id": "t1", "projectName": TEST_PROJECT}
    ]


def test_list_templates_unwraps_response_key_when_dict(client, monkeypatch):
    _patch_auth_ok(monkeypatch)
    monkeypatch.setattr(
        requests.Session,
        "request",
        lambda self, method, url, **k: _FakeResponse(
            200, {"response": [{"id": "t2", "projectName": TEST_PROJECT}]}
        ),
    )
    assert client.list_templates(INSTANCE) == [
        {"id": "t2", "projectName": TEST_PROJECT}
    ]


def test_list_templates_filters_out_other_projects(client, monkeypatch):
    # docs/adr/0011 - only this tool's own, specifically-created
    # project's templates, never every project in the instance.
    _patch_auth_ok(monkeypatch)
    monkeypatch.setattr(
        requests.Session,
        "request",
        lambda self, method, url, **k: _FakeResponse(
            200,
            [
                {"id": "t1", "projectName": TEST_PROJECT},
                {"id": "t2", "projectName": "Onboarding Configuration"},
                {"id": "t3", "projectName": TEST_PROJECT},
            ],
        ),
    )
    result = client.list_templates(INSTANCE)
    assert [t["id"] for t in result] == ["t1", "t3"]


def test_preview_puts_template_id_and_the_real_confirmed_params_shape(
    client, monkeypatch
):
    # Real-usage-caught gap (tshoot/log_output.txt, 2026-12-23): preview's
    # own PUT never sent `params` at all, so Catalyst Center rendered the
    # template with automation_vm/template/username all empty and came
    # back with three DATA_MISSING validationErrors naming them.
    _patch_auth_ok(monkeypatch)
    captured = {}

    def fake_request(self, method, url, **kwargs):
        if url.endswith(cc_client.PREVIEW_PATH):
            captured["method"] = method
            captured["url"] = url
            captured["json"] = kwargs.get("json")
            return _FakeResponse(200, {"cliPreview": "..."})
        return _FakeResponse(200, {"name": "test-VLAN-Change_2"})

    monkeypatch.setattr(requests.Session, "request", fake_request)
    result = client.preview(INSTANCE, "vlan-prune-v3")

    assert captured["method"] == "PUT"
    assert captured["url"].endswith("/template-programmer/template/preview")
    assert captured["json"]["templateId"] == "vlan-prune-v3"
    assert captured["json"]["params"] == {
        "automation_vm": cc_client.socket.gethostname(),
        "template": "test-VLAN-Change_2",
        "username": "svc-catalyst-job",  # the `client` fixture's fake credential
        "time": captured["json"]["params"]["time"],  # asserted below
    }
    import re as _re

    assert _re.match(
        r"^[A-Za-z]{3} \d{2} \d{4} \d{2}:\d{2} .+$",
        captured["json"]["params"]["time"],
    )
    assert result == {"cliPreview": "..."}


def test_preview_does_not_require_a_resolved_target_device(client, monkeypatch):
    # preview must stay usable for a template that isn't armable yet
    # (no tag, or no online device) - it's the tool meant to catch that
    # BEFORE arming, so it can't itself depend on resolve_target_device()
    # succeeding first.
    _patch_auth_ok(monkeypatch)

    def fake_request(self, method, url, **kwargs):
        if url.endswith(cc_client.PREVIEW_PATH):
            return _FakeResponse(200, {"cliPreview": "..."})
        return _FakeResponse(200, {"name": "test-template"})  # no "tags" at all

    monkeypatch.setattr(requests.Session, "request", fake_request)
    result = client.preview(INSTANCE, "vlan-prune-v3")
    assert result == {"cliPreview": "..."}


def test_status_gets_deployment_id_in_url(client, monkeypatch):
    _patch_auth_ok(monkeypatch)
    captured = {}

    def fake_request(self, method, url, **kwargs):
        captured["method"] = method
        captured["url"] = url
        return _FakeResponse(200, {"status": "SUCCESS"})

    monkeypatch.setattr(requests.Session, "request", fake_request)
    result = client.status(INSTANCE, "dep-123")

    assert captured["method"] == "GET"
    assert captured["url"].endswith("/template/deploy/status/dep-123")
    assert result == {"status": "SUCCESS"}


def test_request_raises_catalyst_center_error_on_non_ok(client, monkeypatch):
    _patch_auth_ok(monkeypatch)
    monkeypatch.setattr(
        requests.Session,
        "request",
        lambda self, method, url, **k: _FakeResponse(500, text="boom"),
    )
    with pytest.raises(CatalystCenterError, match="500"):
        client.status(INSTANCE, "dep-123")


def test_request_raises_catalyst_center_error_on_connection_error(client, monkeypatch):
    _patch_auth_ok(monkeypatch)

    def fake_request(self, method, url, **kwargs):
        raise requests.ConnectionError("reset")

    monkeypatch.setattr(requests.Session, "request", fake_request)
    with pytest.raises(CatalystCenterError):
        client.status(INSTANCE, "dep-123")


def test_request_raises_catalyst_center_error_on_non_json_response(client, monkeypatch):
    _patch_auth_ok(monkeypatch)

    class _BadJsonResponse(_FakeResponse):
        def json(self):
            raise ValueError("not json")

    monkeypatch.setattr(
        requests.Session,
        "request",
        lambda self, method, url, **k: _BadJsonResponse(200),
    )
    with pytest.raises(CatalystCenterError, match="JSON"):
        client.status(INSTANCE, "dep-123")


# --- resolve_target_device (docs/adr/0011) ----------------------------------

_ONE_TAG = [{"id": "tag-1", "name": "VLAN-CHANGE-switchY-siteX"}]
_TWO_TAGS = [{"id": "tag-1", "name": "a"}, {"id": "tag-2", "name": "b"}]


def _device(hostname="sw1", reachable=True, instance_uuid="dev-uuid-1"):
    return {
        "hostname": hostname,
        "managementIpAddress": "10.0.0.1",
        "reachabilityStatus": "Reachable" if reachable else "Unreachable",
        "instanceUuid": instance_uuid,
    }


def _fake_cc_requests(monkeypatch, *, tags, members, template_name="test-template"):
    """Mocks the auth call plus the two GETs resolve_target_device makes -
    template detail (flat body, tags at top level) then tag/{id}/member
    (wrapped in {"response": [...]})."""
    _patch_auth_ok(monkeypatch)

    def fake_request(self, method, url, **kwargs):
        if url.endswith("/member"):
            return _FakeResponse(200, {"response": members})
        return _FakeResponse(200, {"tags": tags, "name": template_name})

    monkeypatch.setattr(requests.Session, "request", fake_request)


def test_resolve_target_device_returns_the_one_online_device(client, monkeypatch):
    _fake_cc_requests(
        monkeypatch, tags=_ONE_TAG, members=[_device()], template_name="VLAN Prune v3"
    )
    result = client.resolve_target_device(INSTANCE, "tmpl-1")
    assert result.device == _device()
    assert result.template_name == "VLAN Prune v3"


def test_resolve_target_device_filters_out_offline_devices(client, monkeypatch):
    # One online, one offline - must return just the online one, not raise
    # "multiple_target_devices".
    _fake_cc_requests(
        monkeypatch,
        tags=_ONE_TAG,
        members=[_device("sw1", reachable=True), _device("sw2", reachable=False)],
    )
    result = client.resolve_target_device(INSTANCE, "tmpl-1")
    assert result.device["hostname"] == "sw1"


def test_resolve_target_device_rejects_no_tag(client, monkeypatch):
    _fake_cc_requests(monkeypatch, tags=[], members=[])
    with pytest.raises(cc_client.TargetResolutionRejected) as exc_info:
        client.resolve_target_device(INSTANCE, "tmpl-1")
    assert exc_info.value.guard == "no_template_tag"


def test_resolve_target_device_rejects_multiple_tags(client, monkeypatch):
    _fake_cc_requests(monkeypatch, tags=_TWO_TAGS, members=[])
    with pytest.raises(cc_client.TargetResolutionRejected) as exc_info:
        client.resolve_target_device(INSTANCE, "tmpl-1")
    assert exc_info.value.guard == "ambiguous_template_tag"


def test_resolve_target_device_rejects_zero_online_devices(client, monkeypatch):
    _fake_cc_requests(monkeypatch, tags=_ONE_TAG, members=[_device(reachable=False)])
    with pytest.raises(cc_client.TargetResolutionRejected) as exc_info:
        client.resolve_target_device(INSTANCE, "tmpl-1")
    assert exc_info.value.guard == "zero_online_devices"


def test_resolve_target_device_rejects_multiple_online_devices(client, monkeypatch):
    _fake_cc_requests(
        monkeypatch, tags=_ONE_TAG, members=[_device("sw1"), _device("sw2")]
    )
    with pytest.raises(cc_client.TargetResolutionRejected) as exc_info:
        client.resolve_target_device(INSTANCE, "tmpl-1")
    assert exc_info.value.guard == "multiple_target_devices"


# --- deploy (docs/adr/0013, confirmed against a real deploy) ---------------


def _deployment_id_field(
    deployment_uuid, template_id="tmpl-1", device_uuid="dev-uuid-1"
):
    """The deploy response's real, confirmed shape (2026-12-09 Postman
    testing) - "deploymentId" is a free-text sentence, not a clean
    UUID, with the real id embedded at the end. Cisco's own exact
    wording/typo, not re-derived."""
    return (
        f"Deployment of  Template: {template_id}."
        f"ApplicableTargets: [{device_uuid}]"
        f"Template Deployemnt Id: {deployment_uuid}"
    )


def _fake_cc_requests_for_deploy(
    monkeypatch,
    *,
    tags,
    members,
    template_name="test-template",
    deployment_uuid="4019d92b-7c41-4fea-9267-d2ec9b137889",
    captured_posts=None,
):
    _patch_auth_ok(monkeypatch)

    def fake_request(self, method, url, **kwargs):
        if url.endswith("/member"):
            return _FakeResponse(200, {"response": members})
        if url.endswith(cc_client.DEPLOY_PATH):
            if captured_posts is not None:
                captured_posts.append(kwargs.get("json"))
            return _FakeResponse(
                200,
                {
                    "deploymentId": _deployment_id_field(deployment_uuid),
                    "startTime": "",
                    "endTime": "",
                    "duration": "0 seconds",
                },
            )
        return _FakeResponse(200, {"tags": tags, "name": template_name})

    monkeypatch.setattr(requests.Session, "request", fake_request)


def test_deploy_posts_the_real_confirmed_body_shape(client, monkeypatch):
    posts = []
    _fake_cc_requests_for_deploy(
        monkeypatch,
        tags=_ONE_TAG,
        members=[_device()],
        template_name="test-VLAN-Change_2",
        captured_posts=posts,
    )
    client.deploy(INSTANCE, "tmpl-1")

    assert len(posts) == 1
    body = posts[0]
    assert body["forcePushTemplate"] is True
    assert body["isComposite"] is False
    assert body["templateId"] == "tmpl-1"
    assert body["targetInfo"] == [
        {
            "id": "dev-uuid-1",
            "type": "MANAGED_DEVICE_UUID",
            "params": {
                "automation_vm": cc_client.socket.gethostname(),
                "template": "test-VLAN-Change_2",
                "username": "svc-catalyst-job",  # the `client` fixture's fake credential
                "time": body["targetInfo"][0]["params"]["time"],  # asserted below
            },
        }
    ]
    # Format only - doc'd as "Mon DD YYYY HH:MM <tz>", tool-owner-
    # confirmed. The tz name itself is deliberately NOT pinned to a
    # short abbreviation here - %Z's output is platform-dependent
    # (confirmed directly: this dev machine's own Windows %Z prints a
    # full name like "FLE Standard Time", not "EST"/"UTC" the way
    # Linux typically does) - the real automation VM is Linux, and
    # whatever it actually prints is what's correct for THAT host, not
    # what this dev machine happens to produce.
    import re as _re

    assert _re.match(
        r"^[A-Za-z]{3} \d{2} \d{4} \d{2}:\d{2} .+$",
        body["targetInfo"][0]["params"]["time"],
    )


def test_deploy_extracts_the_real_deployment_id_from_the_sentence(client, monkeypatch):
    _fake_cc_requests_for_deploy(
        monkeypatch,
        tags=_ONE_TAG,
        members=[_device()],
        deployment_uuid="4019d92b-7c41-4fea-9267-d2ec9b137889",
    )
    result = client.deploy(INSTANCE, "tmpl-1")
    assert result["deployment_id"] == "4019d92b-7c41-4fea-9267-d2ec9b137889"
    assert result["device_id"] == "dev-uuid-1"
    assert result["template_name"] == "test-template"


def test_deploy_propagates_target_resolution_rejection(client, monkeypatch):
    _fake_cc_requests(monkeypatch, tags=[], members=[])
    with pytest.raises(cc_client.TargetResolutionRejected) as exc_info:
        client.deploy(INSTANCE, "tmpl-1")


def test_extract_deployment_id_takes_the_last_uuid_not_the_first(client):
    sentence = _deployment_id_field(
        "4019d92b-7c41-4fea-9267-d2ec9b137889",
        template_id="3c6511f2-17f7-4f62-962f-d7e1db78936e",
        device_uuid="2a979201-8f45-467e-82ea-51c85b97f952",
    )
    assert (
        cc_client._extract_deployment_id(sentence)
        == "4019d92b-7c41-4fea-9267-d2ec9b137889"
    )


def test_extract_deployment_id_rejects_a_response_with_no_uuid_at_all(client):
    with pytest.raises(cc_client.CatalystCenterError):
        cc_client._extract_deployment_id("no uuid anywhere in here")
