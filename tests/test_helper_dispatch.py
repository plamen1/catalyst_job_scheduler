import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from helper import netbox_registry
from helper.cc_client import CatalystCenterAuthRejected
from helper.cc_registry import CatalystCenterInstance
from helper.dispatch import ALLOWED_VERBS, HelperContext, HelperError, dispatch
from jobstore import audit_log
from scheduling.calendar import occurrence_key

FAKE_INSTANCE = CatalystCenterInstance(
    key="dc-east",
    base_url="https://cc-east.example.com",
)


class FakeCCClient:
    def __init__(self):
        # docs/adr/0013 - deploy_result now carries the real shape
        # (deployment_id, not a bare "devices" list); status_result
        # defaults to an already-terminal "SUCCESS" so every existing
        # arm/fire test that doesn't care about polling specifically
        # keeps passing without ever actually sleeping.
        self.deploy_result = {
            "deployment_id": "dep-1",
            "template_name": "vlan-prune-v3",
            "device_id": "sw1",
        }
        self.deploy_raises = None
        self.templates = [{"id": "vlan-prune-v3"}]
        self.list_templates_raises = None
        self.preview_result = {"would_change": ["sw1"]}
        self.preview_raises = None
        self.status_result = {
            "status": "SUCCESS",
            "devices": [{"device": "sw1", "status": "SUCCESS"}],
        }
        self.status_raises = None
        # A queue of status_result-shaped dicts, consumed one per poll
        # attempt before falling back to status_result - lets a test
        # exercise "polled N times before reaching a terminal state"
        # without monkeypatching cc_client internals.
        self.status_results_queue: list = []
        # docs/adr/0011 - defaults to "resolves fine", so every existing
        # arm/fire test that doesn't care about this keeps passing.
        self.resolve_target_device_result = {
            "hostname": "sw1",
            "managementIpAddress": "10.0.0.1",
            "reachabilityStatus": "Reachable",
        }
        self.resolve_target_device_raises = None

    def list_templates(self, instance):
        if self.list_templates_raises is not None:
            raise self.list_templates_raises
        return self.templates

    def preview(self, instance, template_id):
        if self.preview_raises is not None:
            raise self.preview_raises
        return self.preview_result

    def resolve_target_device(self, instance, template_id):
        if self.resolve_target_device_raises is not None:
            raise self.resolve_target_device_raises
        return self.resolve_target_device_result

    def deploy(self, instance, template_id):
        if self.deploy_raises is not None:
            raise self.deploy_raises
        return self.deploy_result

    def status(self, instance, deployment_id):
        if self.status_raises is not None:
            raise self.status_raises
        if self.status_results_queue:
            return self.status_results_queue.pop(0)
        return self.status_result


@pytest.fixture
def ctx(tmp_path):
    return HelperContext(
        jobs_dir=tmp_path / "jobs",
        audit_log_path=tmp_path / "audit_log.jsonl",
        claims_dir=tmp_path / "claims",
        units_dir=tmp_path / "units",
        helper_path="/opt/x/bin/catalyst-job-helper",
        cc_client=FakeCCClient(),
        registry={"dc-east": FAKE_INSTANCE},
        registry_path=tmp_path / "config" / "catalyst_centers.json",
    )


def _future(minutes=10):
    return datetime.now(timezone.utc) + timedelta(minutes=minutes)


def _arm_payload(**overrides):
    base = dict(
        catalyst_center="dc-east",
        template_id="vlan-prune-v3",
        recurrence={"frequency": "daily", "time": "02:00", "timezone": "UTC"},
        justification="nightly prune",
    )
    base.update(overrides)
    return base


# --- allowlist / sudo_user guard --------------------------------------------


def test_unknown_verb_rejected(ctx):
    with pytest.raises(HelperError, match="unknown verb"):
        dispatch("nuke", {}, sudo_user="alice", ctx=ctx)


def test_empty_sudo_user_rejected(ctx):
    with pytest.raises(HelperError, match="sudo_user is required"):
        dispatch("list-catalyst-centers", {}, sudo_user="", ctx=ctx)


def test_allowed_verbs_matches_adr_0006():
    assert set(ALLOWED_VERBS) == {
        "list-catalyst-centers",
        "list-templates",
        "preview",
        "arm",
        "stop",
        "fire",
        "status",
        "refresh-registry",
    }


# --- arm ---------------------------------------------------------------------


def test_arm_persists_job_and_writes_units(ctx):
    result = dispatch("arm", _arm_payload(), sudo_user="alice", ctx=ctx)
    job_id = result["job_id"]
    assert job_id.startswith("cj-")
    assert (ctx.units_dir / f"catalyst-job-{job_id}.timer").is_file()
    assert (ctx.units_dir / f"catalyst-job-{job_id}.service").is_file()
    assert audit_log.has_event(ctx.audit_log_path, job_id, "armed")


def test_arm_stamps_requester_from_sudo_user_not_payload(ctx):
    # ADR-0006 item 7 - even if a caller tried to pass its own requester,
    # arm must ignore it and use sudo_user instead.
    payload = _arm_payload(requester="someone-else")
    result = dispatch("arm", payload, sudo_user="alice", ctx=ctx)
    [event] = audit_log.events_for_job(ctx.audit_log_path, result["job_id"])
    assert event["requester"] == "alice"


def test_arm_rejects_invalid_recurrence(ctx):
    payload = _arm_payload(
        recurrence={"frequency": "weekly", "time": "02:00", "timezone": "UTC"}
    )
    with pytest.raises(HelperError, match="invalid job request"):
        dispatch("arm", payload, sudo_user="alice", ctx=ctx)


def test_arm_rejects_start_date_too_close(ctx):
    payload = _arm_payload(
        recurrence={
            "frequency": "daily",
            "time": "02:00",
            "timezone": "UTC",
            "start_date": _future(minutes=1).isoformat(),
        }
    )
    with pytest.raises(HelperError, match="invalid job request"):
        dispatch("arm", payload, sudo_user="alice", ctx=ctx)


def test_arm_rejects_unknown_catalyst_center(ctx):
    # docs/adr/0007 - rejected at arm time, not only discovered at fire
    # time; no job/units/audit event created.
    payload = _arm_payload(catalyst_center="dc-nonexistent")
    with pytest.raises(HelperError, match="unknown catalyst_center"):
        dispatch("arm", payload, sudo_user="alice", ctx=ctx)
    assert not ctx.jobs_dir.is_dir() or list(ctx.jobs_dir.glob("*")) == []


def test_arm_rejects_template_with_no_tag(ctx):
    # docs/adr/0011 - arm makes the same live call fire will, so a
    # misconfigured template is caught immediately, not at the job's
    # first scheduled occurrence. No job/units created on rejection.
    from helper.cc_client import TargetResolutionRejected

    ctx.cc_client.resolve_target_device_raises = TargetResolutionRejected(
        "no_template_tag", "template 'vlan-prune-v3' has no tag"
    )
    with pytest.raises(HelperError, match="no tag"):
        dispatch("arm", _arm_payload(), sudo_user="alice", ctx=ctx)
    assert not ctx.jobs_dir.is_dir() or list(ctx.jobs_dir.glob("*")) == []


def test_arm_rejects_template_resolving_to_multiple_devices(ctx):
    from helper.cc_client import TargetResolutionRejected

    ctx.cc_client.resolve_target_device_raises = TargetResolutionRejected(
        "multiple_target_devices", "resolved to 2 online devices"
    )
    with pytest.raises(HelperError, match="2 online devices"):
        dispatch("arm", _arm_payload(), sudo_user="alice", ctx=ctx)
    assert not ctx.jobs_dir.is_dir() or list(ctx.jobs_dir.glob("*")) == []


# --- stop ----------------------------------------------------------------


def test_stop_unknown_job_rejected(ctx):
    with pytest.raises(HelperError, match="no such job"):
        dispatch("stop", {"job_id": "cj-missing"}, sudo_user="alice", ctx=ctx)


def test_stop_writes_event_with_original_requester_and_stopped_by(ctx):
    armed = dispatch("arm", _arm_payload(), sudo_user="alice", ctx=ctx)
    job_id = armed["job_id"]
    dispatch("stop", {"job_id": job_id}, sudo_user="bob", ctx=ctx)
    events = audit_log.events_for_job(ctx.audit_log_path, job_id)
    stopped = [e for e in events if e["action"] == "stopped"][0]
    assert stopped["requester"] == "alice"
    assert stopped["stopped_by"] == "bob"


# --- fire ------------------------------------------------------------------


def test_fire_unknown_job_rejected(ctx):
    with pytest.raises(HelperError, match="no such job"):
        dispatch("fire", {"job_id": "cj-missing"}, sudo_user="gnoc-service", ctx=ctx)


def test_fire_success_writes_fired_then_completed(ctx):
    armed = dispatch(
        "arm",
        _arm_payload(
            recurrence={"frequency": "daily", "time": "02:00", "timezone": "UTC"}
        ),
        sudo_user="alice",
        ctx=ctx,
    )
    job_id = armed["job_id"]
    now = datetime(2027, 1, 1, 2, 0, tzinfo=timezone.utc)

    result = dispatch(
        "fire", {"job_id": job_id}, sudo_user="gnoc-service", ctx=ctx, now=now
    )

    assert result["status"] == "completed"
    actions = [
        e["action"] for e in audit_log.events_for_job(ctx.audit_log_path, job_id)
    ]
    assert actions == ["armed", "fired", "completed"]
    fired = audit_log.events_for_job(ctx.audit_log_path, job_id)[1]
    assert fired["requester"] == "alice"
    assert fired["fired_by"] == "gnoc-service"
    assert fired["occurrence_time"] == occurrence_key(now)


def test_fire_polls_through_non_terminal_statuses_before_completed(ctx, monkeypatch):
    # docs/adr/0013 - a successful deploy POST is not completion;
    # _handle_fire has to poll status() to an actual terminal state.
    # Queue two non-terminal reads before the fake's own default
    # ("SUCCESS") - confirms the loop actually keeps polling rather
    # than trusting the first response, and that it sleeps between
    # attempts (mocked out here so the test doesn't take real seconds).
    sleeps = []
    monkeypatch.setattr(
        "helper.dispatch.time.sleep", lambda seconds: sleeps.append(seconds)
    )
    ctx.cc_client.status_results_queue = [
        {"status": "IN_PROGRESS"},
        {"status": "IN_PROGRESS"},
    ]
    armed = dispatch("arm", _arm_payload(), sudo_user="alice", ctx=ctx)
    now = datetime(2027, 1, 1, 2, 0, tzinfo=timezone.utc)

    result = dispatch(
        "fire", {"job_id": armed["job_id"]}, sudo_user="gnoc-service", ctx=ctx, now=now
    )

    assert result["status"] == "completed"
    assert len(sleeps) == 2


def test_fire_writes_failed_on_explicit_failure_status_not_completed(ctx, monkeypatch):
    monkeypatch.setattr("helper.dispatch.time.sleep", lambda seconds: None)
    ctx.cc_client.status_result = {"status": "FAILURE", "devices": []}
    armed = dispatch("arm", _arm_payload(), sudo_user="alice", ctx=ctx)
    now = datetime(2027, 1, 1, 2, 0, tzinfo=timezone.utc)

    result = dispatch(
        "fire", {"job_id": armed["job_id"]}, sudo_user="gnoc-service", ctx=ctx, now=now
    )

    assert result["status"] == "failed"
    actions = [
        e["action"]
        for e in audit_log.events_for_job(ctx.audit_log_path, armed["job_id"])
    ]
    assert actions == ["armed", "fired", "failed"]


def test_fire_writes_failed_when_poll_budget_exhausted_without_terminal_status(
    ctx, monkeypatch
):
    # Never reaches SUCCESS or FAILURE - a genuinely stuck/unrecognized
    # deploy. Must still produce a closing `failed` event, not hang or
    # silently report `completed`.
    monkeypatch.setattr("helper.dispatch.time.sleep", lambda seconds: None)
    ctx.cc_client.status_result = {"status": "IN_PROGRESS"}
    armed = dispatch("arm", _arm_payload(), sudo_user="alice", ctx=ctx)
    now = datetime(2027, 1, 1, 2, 0, tzinfo=timezone.utc)

    result = dispatch(
        "fire", {"job_id": armed["job_id"]}, sudo_user="gnoc-service", ctx=ctx, now=now
    )

    assert result["status"] == "failed"
    assert result["result"]["status"] == "IN_PROGRESS"


def test_fire_outside_tolerance_writes_missed(ctx):
    armed = dispatch(
        "arm",
        _arm_payload(
            recurrence={"frequency": "daily", "time": "02:00", "timezone": "UTC"}
        ),
        sudo_user="alice",
        ctx=ctx,
    )
    job_id = armed["job_id"]
    way_off = datetime(2027, 1, 1, 14, 0, tzinfo=timezone.utc)  # noon off from 02:00

    result = dispatch(
        "fire", {"job_id": job_id}, sudo_user="gnoc-service", ctx=ctx, now=way_off
    )

    assert result["status"] == "missed"
    actions = [
        e["action"] for e in audit_log.events_for_job(ctx.audit_log_path, job_id)
    ]
    assert actions == ["armed", "missed"]


def test_fire_second_call_for_same_occurrence_is_already_claimed(ctx):
    armed = dispatch(
        "arm",
        _arm_payload(
            recurrence={"frequency": "daily", "time": "02:00", "timezone": "UTC"}
        ),
        sudo_user="alice",
        ctx=ctx,
    )
    job_id = armed["job_id"]
    now = datetime(2027, 1, 1, 2, 0, tzinfo=timezone.utc)

    first = dispatch(
        "fire", {"job_id": job_id}, sudo_user="gnoc-service", ctx=ctx, now=now
    )
    second = dispatch(
        "fire", {"job_id": job_id}, sudo_user="gnoc-service", ctx=ctx, now=now
    )

    assert first["status"] == "completed"
    assert second["status"] == "already_claimed"
    actions = [
        e["action"] for e in audit_log.events_for_job(ctx.audit_log_path, job_id)
    ]
    assert actions == ["armed", "fired", "completed"]  # unchanged by the second call


def test_fire_skips_without_audit_event_when_job_already_stopped(ctx):
    armed = dispatch(
        "arm",
        _arm_payload(
            recurrence={"frequency": "daily", "time": "02:00", "timezone": "UTC"}
        ),
        sudo_user="alice",
        ctx=ctx,
    )
    job_id = armed["job_id"]
    dispatch("stop", {"job_id": job_id}, sudo_user="alice", ctx=ctx)
    now = datetime(2027, 1, 1, 2, 0, tzinfo=timezone.utc)

    result = dispatch(
        "fire", {"job_id": job_id}, sudo_user="gnoc-service", ctx=ctx, now=now
    )

    assert result == {"job_id": job_id, "status": "skipped", "reason": "stopped"}
    actions = [
        e["action"] for e in audit_log.events_for_job(ctx.audit_log_path, job_id)
    ]
    assert actions == ["armed", "stopped"]  # fire added nothing


def test_fire_credential_rejected_writes_credential_invalid_not_completed(ctx):
    ctx.cc_client.deploy_raises = CatalystCenterAuthRejected("password rotated")
    armed = dispatch(
        "arm",
        _arm_payload(
            recurrence={"frequency": "daily", "time": "02:00", "timezone": "UTC"}
        ),
        sudo_user="alice",
        ctx=ctx,
    )
    job_id = armed["job_id"]
    now = datetime(2027, 1, 1, 2, 0, tzinfo=timezone.utc)

    result = dispatch(
        "fire", {"job_id": job_id}, sudo_user="gnoc-service", ctx=ctx, now=now
    )

    assert result["status"] == "credential_invalid"
    actions = [
        e["action"] for e in audit_log.events_for_job(ctx.audit_log_path, job_id)
    ]
    assert actions == ["armed", "fired", "credential_invalid"]


def test_fire_catch_all_writes_failed_not_credential_invalid(ctx):
    # M4 follow-up - anything OTHER than a clean auth rejection (a
    # connection error, a bad credential decrypt, deploy()'s own
    # not-yet-built NotImplementedError, a plain bug) must still close
    # the occurrence's audit trail - "fired" was already written.
    ctx.cc_client.deploy_raises = ConnectionError("no route to host")
    armed = dispatch(
        "arm",
        _arm_payload(
            recurrence={"frequency": "daily", "time": "02:00", "timezone": "UTC"}
        ),
        sudo_user="alice",
        ctx=ctx,
    )
    job_id = armed["job_id"]
    now = datetime(2027, 1, 1, 2, 0, tzinfo=timezone.utc)

    result = dispatch(
        "fire", {"job_id": job_id}, sudo_user="gnoc-service", ctx=ctx, now=now
    )

    assert result["status"] == "failed"
    events = audit_log.events_for_job(ctx.audit_log_path, job_id)
    actions = [e["action"] for e in events]
    assert actions == ["armed", "fired", "failed"]


def test_fire_target_resolution_rejected_writes_rejected_with_guard(ctx):
    # docs/adr/0011 - distinct from the generic "failed" catch-all: a
    # KNOWN, anticipated guardrail (no tag / ambiguous tag / zero or
    # multiple online devices), not a connection error or a bug.
    from helper.cc_client import TargetResolutionRejected

    armed = dispatch(
        "arm",
        _arm_payload(
            recurrence={"frequency": "daily", "time": "02:00", "timezone": "UTC"}
        ),
        sudo_user="alice",
        ctx=ctx,
    )
    job_id = armed["job_id"]
    ctx.cc_client.deploy_raises = TargetResolutionRejected(
        "zero_online_devices", "tag resolved to zero online devices"
    )
    now = datetime(2027, 1, 1, 2, 0, tzinfo=timezone.utc)

    result = dispatch(
        "fire", {"job_id": job_id}, sudo_user="gnoc-service", ctx=ctx, now=now
    )

    assert result["status"] == "rejected"
    events = audit_log.events_for_job(ctx.audit_log_path, job_id)
    actions = [e["action"] for e in events]
    assert actions == ["armed", "fired", "rejected"]
    assert events[-1]["guard"] == "zero_online_devices"
    assert events[-1]["detail"] == "tag resolved to zero online devices"


def test_fire_configuration_error_if_catalyst_center_removed_after_arm(ctx):
    # docs/adr/0007 - the instance existed at arm time but is gone by
    # fire time (removed/renamed in the registry); distinct from
    # credential_invalid, and must not escape as a raw HelperError (the
    # "fired" event was already written - there must be a closing one).
    armed = dispatch(
        "arm",
        _arm_payload(
            recurrence={"frequency": "daily", "time": "02:00", "timezone": "UTC"}
        ),
        sudo_user="alice",
        ctx=ctx,
    )
    job_id = armed["job_id"]
    ctx.registry = {}
    now = datetime(2027, 1, 1, 2, 0, tzinfo=timezone.utc)

    result = dispatch(
        "fire", {"job_id": job_id}, sudo_user="gnoc-service", ctx=ctx, now=now
    )

    assert result["status"] == "configuration_error"
    actions = [
        e["action"] for e in audit_log.events_for_job(ctx.audit_log_path, job_id)
    ]
    assert actions == ["armed", "fired", "configuration_error"]


# --- list-catalyst-centers / list-templates / preview / status -------------


def test_list_catalyst_centers_reads_registry(ctx):
    # docs/adr/0007 - a pure local registry read now, never cc_client.
    result = dispatch("list-catalyst-centers", {}, sudo_user="alice", ctx=ctx)
    assert result == {
        "catalyst_centers": [{"key": "dc-east", "base_url": FAKE_INSTANCE.base_url}]
    }


def test_list_templates_requires_catalyst_center(ctx):
    with pytest.raises(HelperError, match="'catalyst_center' is required"):
        dispatch("list-templates", {}, sudo_user="alice", ctx=ctx)


def test_list_templates_rejects_unknown_catalyst_center(ctx):
    with pytest.raises(HelperError, match="unknown catalyst_center"):
        dispatch(
            "list-templates",
            {"catalyst_center": "dc-nonexistent"},
            sudo_user="alice",
            ctx=ctx,
        )


def test_list_templates_delegates_to_client(ctx):
    result = dispatch(
        "list-templates", {"catalyst_center": "dc-east"}, sudo_user="alice", ctx=ctx
    )
    assert result == {"templates": [{"id": "vlan-prune-v3"}]}


def test_list_templates_wraps_cc_client_failure_as_helper_error(ctx):
    from helper.cc_client import CatalystCenterError

    ctx.cc_client.list_templates_raises = CatalystCenterError("connection reset")
    with pytest.raises(HelperError, match="list-templates failed"):
        dispatch(
            "list-templates", {"catalyst_center": "dc-east"}, sudo_user="alice", ctx=ctx
        )


def test_preview_requires_both_fields(ctx):
    with pytest.raises(HelperError, match="'template_id' is required"):
        dispatch("preview", {"catalyst_center": "dc-east"}, sudo_user="alice", ctx=ctx)


def test_preview_rejects_unknown_catalyst_center(ctx):
    with pytest.raises(HelperError, match="unknown catalyst_center"):
        dispatch(
            "preview",
            {"catalyst_center": "dc-nonexistent", "template_id": "vlan-prune-v3"},
            sudo_user="alice",
            ctx=ctx,
        )


def test_preview_delegates_to_client(ctx):
    result = dispatch(
        "preview",
        {"catalyst_center": "dc-east", "template_id": "vlan-prune-v3"},
        sudo_user="alice",
        ctx=ctx,
    )
    assert result == {"would_change": ["sw1"]}


def test_preview_wraps_cc_client_failure_as_helper_error(ctx):
    from helper import vault_credential

    ctx.cc_client.preview_raises = vault_credential.CredentialDecryptError(
        "bad vault pass"
    )
    with pytest.raises(HelperError, match="preview failed"):
        dispatch(
            "preview",
            {"catalyst_center": "dc-east", "template_id": "vlan-prune-v3"},
            sudo_user="alice",
            ctx=ctx,
        )


def test_status_unknown_job_rejected(ctx):
    with pytest.raises(HelperError, match="no such job"):
        dispatch(
            "status",
            {"job_id": "cj-missing", "deployment_id": "dep-1"},
            sudo_user="alice",
            ctx=ctx,
        )


def test_status_delegates_to_client(ctx):
    armed = dispatch("arm", _arm_payload(), sudo_user="alice", ctx=ctx)
    result = dispatch(
        "status",
        {"job_id": armed["job_id"], "deployment_id": "dep-1"},
        sudo_user="alice",
        ctx=ctx,
    )
    assert result == ctx.cc_client.status_result


def test_status_wraps_cc_client_failure_as_helper_error(ctx):
    import requests

    armed = dispatch("arm", _arm_payload(), sudo_user="alice", ctx=ctx)
    ctx.cc_client.status_raises = requests.ConnectionError("reset")
    with pytest.raises(HelperError, match="status failed"):
        dispatch(
            "status",
            {"job_id": armed["job_id"], "deployment_id": "dep-1"},
            sudo_user="alice",
            ctx=ctx,
        )


def test_status_rejects_if_catalyst_center_removed_after_arm(ctx):
    armed = dispatch("arm", _arm_payload(), sudo_user="alice", ctx=ctx)
    ctx.registry = {}
    with pytest.raises(HelperError, match="unknown catalyst_center"):
        dispatch(
            "status",
            {"job_id": armed["job_id"], "deployment_id": "dep-1"},
            sudo_user="alice",
            ctx=ctx,
        )


# --- refresh-registry (docs/adr/0009) ---------------------------------------


def test_refresh_registry_rejects_if_not_configured(ctx):
    # netbox_inventory_path/netbox_auth_path both None by default.
    with pytest.raises(HelperError, match="not configured"):
        dispatch("refresh-registry", {}, sudo_user="root", ctx=ctx)


def test_refresh_registry_writes_new_file_and_reports_diff(ctx, monkeypatch):
    ctx.netbox_inventory_path = Path(
        "/opt/x/inventories/production/netbox_catalyst_centers.yml"
    )
    ctx.netbox_auth_path = Path("/opt/x/authentication/netbox_auth.yml")

    def fake_fetch(inventory_path, auth_vars_path, **kwargs):
        assert inventory_path == ctx.netbox_inventory_path
        assert auth_vars_path == ctx.netbox_auth_path
        return {
            "dc-east": "https://cc-east.example.com",  # unchanged
            "dc-west": "https://cc-west.example.com",  # added
        }

    monkeypatch.setattr(netbox_registry, "fetch_registry_from_netbox", fake_fetch)

    result = dispatch("refresh-registry", {}, sudo_user="root", ctx=ctx)

    assert result == {
        "status": "refreshed",
        "added": ["dc-west"],
        "removed": [],
        "changed": [],
        "total": 2,
    }
    written = json.loads(ctx.registry_path.read_text(encoding="utf-8"))
    assert written == {
        "dc-east": {"base_url": "https://cc-east.example.com"},
        "dc-west": {"base_url": "https://cc-west.example.com"},
    }


def test_refresh_registry_reports_removed_and_changed(ctx, monkeypatch):
    ctx.netbox_inventory_path = Path("/opt/x/inv.yml")
    ctx.netbox_auth_path = Path("/opt/x/auth.yml")

    def fake_fetch(inventory_path, auth_vars_path, **kwargs):
        return {
            "dc-east": "https://cc-east-NEW.example.com"
        }  # base_url changed, dc-west gone

    ctx.registry["dc-west"] = FAKE_INSTANCE  # pretend a second instance existed before
    monkeypatch.setattr(netbox_registry, "fetch_registry_from_netbox", fake_fetch)

    result = dispatch("refresh-registry", {}, sudo_user="root", ctx=ctx)

    assert result["removed"] == ["dc-west"]
    assert result["changed"] == ["dc-east"]
    assert result["added"] == []


def test_refresh_registry_raises_on_fetch_failure_and_writes_nothing(
    ctx, monkeypatch, tmp_path
):
    ctx.netbox_inventory_path = Path("/opt/x/inv.yml")
    ctx.netbox_auth_path = Path("/opt/x/auth.yml")
    existing_path = tmp_path / "config" / "catalyst_centers.json"
    existing_path.parent.mkdir(parents=True)
    existing_path.write_text(
        '{"dc-east": {"base_url": "https://old.example.com"}}', encoding="utf-8"
    )
    ctx.registry_path = existing_path

    def fake_fetch(inventory_path, auth_vars_path, **kwargs):
        raise netbox_registry.NetboxRefreshError("NetBox unreachable")

    monkeypatch.setattr(netbox_registry, "fetch_registry_from_netbox", fake_fetch)

    with pytest.raises(HelperError, match="NetBox unreachable"):
        dispatch("refresh-registry", {}, sudo_user="root", ctx=ctx)

    # Untouched - fail loud, no partial/guessed write.
    assert existing_path.read_text(encoding="utf-8") == (
        '{"dc-east": {"base_url": "https://old.example.com"}}'
    )
