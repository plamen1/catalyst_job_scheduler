import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from helper import netbox_registry, unit_install, vault_credential, webex_notify
from helper.cc_client import CatalystCenterAuthRejected, ResolvedTarget
from helper.cc_registry import CatalystCenterInstance
from helper.dispatch import (
    ALLOWED_VERBS,
    SWEEP_GRACE_PERIOD,
    HelperContext,
    HelperError,
    dispatch,
)
from jobstore import audit_log, store, watermark
from schema.models import JobRequest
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
        # automation-design doc 17/ADR-0007 - a ResolvedTarget now, not
        # a bare device dict, carrying the template's own human name too.
        self.resolve_target_device_result = ResolvedTarget(
            device={
                "hostname": "sw1",
                "managementIpAddress": "10.0.0.1",
                "reachabilityStatus": "Reachable",
            },
            template_name="Test VLAN Template",
        )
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
        vault_pass_path=tmp_path / ".vault_pass",
        webex_notify_path=tmp_path / "authentication" / "webex_notify.yml",
        webex_room_config_path=tmp_path / "config" / "webex_notify.yml",
        sweep_watermark_path=tmp_path / "var" / "sweep_watermark.json",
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


def test_allowed_verbs_matches_adr_0006_and_0015():
    assert set(ALLOWED_VERBS) == {
        "list-catalyst-centers",
        "list-templates",
        "list-jobs",
        "preview",
        "arm",
        "stop",
        "fire",
        "status",
        "refresh-registry",
        "sweep",
    }


# --- arm ---------------------------------------------------------------------


def test_arm_persists_job_and_writes_units(ctx):
    result = dispatch("arm", _arm_payload(), sudo_user="alice", ctx=ctx)
    job_id = result["job_id"]
    assert job_id.startswith("cj-")
    assert (ctx.units_dir / f"catalyst-job-{job_id}.timer").is_file()
    assert (ctx.units_dir / f"catalyst-job-{job_id}.service").is_file()
    assert audit_log.has_event(ctx.audit_log_path, job_id, "armed")


def test_arm_enables_the_job_timer(ctx, _fake_enable_job_timer):
    # Real-usage-caught gap (2026-12-24, tool owner directly: "tested
    # arm which apparently work but did not execute against the target
    # device"): writing the unit files alone never made systemd act on
    # them - confirmed on the real host via `systemctl status` showing
    # a freshly-armed job's own timer `disabled`/`Trigger: n/a`.
    # unit_install.enable_job_timer already existed for exactly this;
    # nothing ever called it.
    result = dispatch("arm", _arm_payload(), sudo_user="alice", ctx=ctx)
    assert _fake_enable_job_timer == [result["job_id"]]


def test_arm_wraps_systemctl_failure_as_helper_error(ctx, monkeypatch):
    def fail(job_id):
        raise unit_install.SystemctlError("'systemctl' not found on PATH")

    monkeypatch.setattr(unit_install, "enable_job_timer", fail)
    with pytest.raises(HelperError, match="could not enable the timer"):
        dispatch("arm", _arm_payload(), sudo_user="alice", ctx=ctx)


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


def test_arm_persists_who_and_sends_armed_webex_alert(ctx, _fake_webex):
    # docs/adr/0018 - the real human (captured upstream, at
    # netauto_bridge's own sudo hop) rides through on the job itself,
    # and triggers one Webex alert.
    payload = _arm_payload(who="nedplame")
    result = dispatch("arm", payload, sudo_user="netauto-svc", ctx=ctx)
    assert result["who"] == "nedplame"
    [event] = audit_log.events_for_job(ctx.audit_log_path, result["job_id"])
    assert event["who"] == "nedplame"
    assert _fake_webex == [("armed", result["job_id"], "netauto-svc", "nedplame")]


def test_arm_without_who_still_works_and_notifies(ctx, _fake_webex):
    # Optional field - an old caller (direct helper invocation, no
    # netauto_bridge in the loop) never supplies it.
    result = dispatch("arm", _arm_payload(), sudo_user="alice", ctx=ctx)
    assert result["who"] is None
    assert _fake_webex == [("armed", result["job_id"], "alice", None)]


def test_arm_surfaces_notify_error_without_failing(ctx, monkeypatch):
    # docs/adr/0018 - Webex is best-effort; a send failure must not
    # block the arm itself (the timer is already live by this point).
    monkeypatch.setattr(
        webex_notify,
        "send_armed_alert",
        lambda *a, **k: (_ for _ in ()).throw(webex_notify.WebexNotifyError("boom")),
    )
    result = dispatch("arm", _arm_payload(), sudo_user="alice", ctx=ctx)
    assert result["job_id"]
    assert "boom" in result["notify_error"]


def test_arm_persists_resolved_device_and_template_name(ctx):
    # automation-design doc 17/ADR-0007 - previously resolve_target_device's
    # own return value was discarded entirely; now it's captured onto
    # the stored job, not just echoed in the arm result.
    result = dispatch("arm", _arm_payload(), sudo_user="alice", ctx=ctx)
    assert result["resolved_device"] == "sw1"
    assert result["template_name"] == "Test VLAN Template"
    stored = store.load_job(ctx.jobs_dir, result["job_id"])
    assert stored.resolved_device == "sw1"
    assert stored.template_name == "Test VLAN Template"
    [event] = audit_log.events_for_job(ctx.audit_log_path, result["job_id"])
    assert event["resolved_device"] == "sw1"
    assert event["template_name"] == "Test VLAN Template"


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


def test_stop_removes_the_job_timer(ctx, _fake_disable_and_remove_job_timer):
    # Real-usage finding (2026-12-24, tool owner directly: "I see the
    # job that i stoped remained as a unit... it should be
    # automatically cleaned once we stop it"). stop/disable alone left
    # the unit files on disk forever - this is the fix.
    armed = dispatch("arm", _arm_payload(), sudo_user="alice", ctx=ctx)
    job_id = armed["job_id"]
    dispatch("stop", {"job_id": job_id}, sudo_user="alice", ctx=ctx)
    assert _fake_disable_and_remove_job_timer == [job_id]


def test_stop_accepts_who_separately_from_arm_time_attribution(ctx, _fake_webex):
    # docs/adr/0018 - a different human may stop a job than armed it;
    # stop's own `who` is never the job's arm-time attribution.
    armed = dispatch(
        "arm", _arm_payload(who="nedplame"), sudo_user="netauto-svc", ctx=ctx
    )
    job_id = armed["job_id"]
    result = dispatch(
        "stop",
        {"job_id": job_id, "who": "someoneelse"},
        sudo_user="netauto-svc",
        ctx=ctx,
    )
    assert result["who"] == "someoneelse"
    events = audit_log.events_for_job(ctx.audit_log_path, job_id)
    stopped = [e for e in events if e["action"] == "stopped"][0]
    assert stopped["requester"] == "netauto-svc"
    assert stopped["who"] == "someoneelse"
    assert ("armed", job_id, "netauto-svc", "nedplame") in _fake_webex
    assert ("stopped", job_id, "netauto-svc", "someoneelse") in _fake_webex


def test_stop_without_who_still_works(ctx, _fake_webex):
    armed = dispatch("arm", _arm_payload(), sudo_user="alice", ctx=ctx)
    job_id = armed["job_id"]
    result = dispatch("stop", {"job_id": job_id}, sudo_user="alice", ctx=ctx)
    assert result["who"] is None
    assert ("stopped", job_id, "alice", None) in _fake_webex


def test_stop_rejects_non_string_who(ctx):
    armed = dispatch("arm", _arm_payload(), sudo_user="alice", ctx=ctx)
    job_id = armed["job_id"]
    with pytest.raises(HelperError, match="who must be a string"):
        dispatch("stop", {"job_id": job_id, "who": 123}, sudo_user="alice", ctx=ctx)


def test_stop_rejects_malformed_who(ctx):
    # Same username-shape validator schema/models.py's own `who` field
    # uses (docs/adr/0018) - stop's own `who` never passes through
    # JobRequest, so this is validated separately, by hand.
    armed = dispatch("arm", _arm_payload(), sudo_user="alice", ctx=ctx)
    job_id = armed["job_id"]
    with pytest.raises(HelperError, match="invalid who"):
        dispatch(
            "stop",
            {"job_id": job_id, "who": "not a valid username"},
            sudo_user="alice",
            ctx=ctx,
        )


def test_stop_wraps_systemctl_failure_as_helper_error(ctx, monkeypatch):
    armed = dispatch("arm", _arm_payload(), sudo_user="alice", ctx=ctx)
    job_id = armed["job_id"]

    def fail(units_dir, job_id):
        raise unit_install.SystemctlError("'systemctl' not found on PATH")

    monkeypatch.setattr(unit_install, "disable_and_remove_job_timer", fail)
    with pytest.raises(HelperError, match="could not remove its timer unit"):
        dispatch("stop", {"job_id": job_id}, sudo_user="alice", ctx=ctx)
    # The audit event itself must already be durable - the job is
    # logically stopped even though cleanup failed.
    assert store.job_status(ctx.audit_log_path, job_id) == "stopped"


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
    # Real-usage-caught gap (2026-12-24): `failed` already carried this
    # top-level, our-own-normalized key - `completed` didn't, leaving
    # it only reachable via `result`'s own raw `deploymentId`. list-jobs
    # (below) is the real consumer of this field now.
    completed = audit_log.events_for_job(ctx.audit_log_path, job_id)[2]
    assert completed["deployment_id"] == ctx.cc_client.deploy_result["deployment_id"]


def test_fire_completed_sends_exactly_one_webex_alert(ctx, _fake_webex):
    # docs/adr/0018 - one message per terminal outcome; never a second
    # one for the intermediate `fired` claim event.
    armed = dispatch(
        "arm", _arm_payload(who="nedplame"), sudo_user="netauto-svc", ctx=ctx
    )
    job_id = armed["job_id"]
    now = datetime(2027, 1, 1, 2, 0, tzinfo=timezone.utc)
    dispatch("fire", {"job_id": job_id}, sudo_user="gnoc-service", ctx=ctx, now=now)
    fire_sent = [s for s in _fake_webex if s[0] == "fire"]
    assert fire_sent == [("fire", job_id, "netauto-svc", "nedplame", "completed")]


def test_fire_missed_sends_no_webex_alert(ctx, _fake_webex):
    # ADR-0015 item 4 - the sweep is the sole missed-alerter; the
    # late-start guard inside _handle_fire must never send its own.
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
    assert [s for s in _fake_webex if s[0] == "fire"] == []


def test_fire_failed_sends_webex_alert(ctx, monkeypatch, _fake_webex):
    monkeypatch.setattr("helper.dispatch.time.sleep", lambda seconds: None)
    ctx.cc_client.status_result = {"status": "FAILURE", "devices": []}
    armed = dispatch("arm", _arm_payload(), sudo_user="alice", ctx=ctx)
    job_id = armed["job_id"]
    now = datetime(2027, 1, 1, 2, 0, tzinfo=timezone.utc)
    dispatch("fire", {"job_id": job_id}, sudo_user="gnoc-service", ctx=ctx, now=now)
    assert [s for s in _fake_webex if s[0] == "fire"] == [
        ("fire", job_id, "alice", None, "failed")
    ]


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


# --- docs/adr/0022: weekly recurrence `interval` ("every N weeks") --------


def _biweekly_arm_payload(**overrides):
    # 2030-01-07/14/21 are real, pinned Mondays - far enough in the
    # future that MIN_SCHEDULING_LEAD is trivially satisfied at arm time
    # regardless of when this test actually runs.
    base = _arm_payload(
        recurrence={
            "frequency": "weekly",
            "weekdays": ["mon"],
            "time": "02:00",
            "timezone": "UTC",
            "interval": 2,
            "start_date": "2030-01-07T00:00:00Z",
        }
    )
    base.update(overrides)
    return base


def test_fire_on_off_interval_week_is_skipped_with_no_audit_event_or_alert(
    ctx, _fake_webex
):
    armed = dispatch("arm", _biweekly_arm_payload(), sudo_user="alice", ctx=ctx)
    job_id = armed["job_id"]
    off_week = datetime(2030, 1, 14, 2, 0, tzinfo=timezone.utc)  # anchor + 1 week

    result = dispatch(
        "fire", {"job_id": job_id}, sudo_user="gnoc-service", ctx=ctx, now=off_week
    )

    assert result == {
        "job_id": job_id,
        "status": "skipped",
        "reason": "off_interval_week",
    }
    actions = [
        e["action"] for e in audit_log.events_for_job(ctx.audit_log_path, job_id)
    ]
    assert actions == ["armed"]  # fire added nothing
    assert [s for s in _fake_webex if s[0] == "fire"] == []  # no fire-outcome alert


def test_fire_on_off_interval_week_skipped_even_hours_late(ctx):
    # The day-based check, not FIRE_TOLERANCE's 5-minute window, is what
    # must catch this - a late wake on an off week is still an off week,
    # never a missed real occurrence.
    armed = dispatch("arm", _biweekly_arm_payload(), sudo_user="alice", ctx=ctx)
    job_id = armed["job_id"]
    off_week_late = datetime(2030, 1, 14, 23, 0, tzinfo=timezone.utc)

    result = dispatch(
        "fire", {"job_id": job_id}, sudo_user="gnoc-service", ctx=ctx, now=off_week_late
    )

    assert result == {
        "job_id": job_id,
        "status": "skipped",
        "reason": "off_interval_week",
    }
    actions = [
        e["action"] for e in audit_log.events_for_job(ctx.audit_log_path, job_id)
    ]
    assert actions == ["armed"]


def test_fire_on_real_interval_week_occurrence_still_fires(ctx):
    armed = dispatch("arm", _biweekly_arm_payload(), sudo_user="alice", ctx=ctx)
    job_id = armed["job_id"]
    on_week = datetime(2030, 1, 7, 2, 0, tzinfo=timezone.utc)  # the anchor itself

    result = dispatch(
        "fire", {"job_id": job_id}, sudo_user="gnoc-service", ctx=ctx, now=on_week
    )

    assert result["status"] == "completed"
    actions = [
        e["action"] for e in audit_log.events_for_job(ctx.audit_log_path, job_id)
    ]
    assert actions == ["armed", "fired", "completed"]


def test_fire_on_next_real_interval_week_also_fires(ctx):
    armed = dispatch("arm", _biweekly_arm_payload(), sudo_user="alice", ctx=ctx)
    job_id = armed["job_id"]
    next_on_week = datetime(2030, 1, 21, 2, 0, tzinfo=timezone.utc)  # anchor + 2 weeks

    result = dispatch(
        "fire", {"job_id": job_id}, sudo_user="gnoc-service", ctx=ctx, now=next_on_week
    )

    assert result["status"] == "completed"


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


def test_list_jobs_empty_when_no_jobs(ctx):
    assert dispatch("list-jobs", {}, sudo_user="alice", ctx=ctx) == {"jobs": []}


def test_list_jobs_includes_armed_job_with_no_deployment_yet(ctx):
    armed = dispatch("arm", _arm_payload(), sudo_user="alice", ctx=ctx)

    result = dispatch("list-jobs", {}, sudo_user="alice", ctx=ctx)

    assert result["jobs"] == [
        {
            "job_id": armed["job_id"],
            "status": "active",
            "catalyst_center": "dc-east",
            "template_id": "vlan-prune-v3",
            "template_name": "Test VLAN Template",
            "resolved_device": "sw1",
            "on_calendar": armed["on_calendar"],
            "schedule": "daily at 02:00 UTC",
            "justification": "nightly prune",
            "requester": "alice",
            "who": None,
            "last_deployment_id": None,
            "last_fired_at": None,
        }
    ]


def test_list_jobs_surfaces_last_deployment_id_after_a_real_fire(ctx):
    # Real-usage-caught gap (2026-12-24): "the status flag requires
    # job-id and deployment-id .. where do we get deployment-id?" -
    # this is the fix, `list-jobs` is the first place that's ever
    # discoverable without reading the raw audit log by hand.
    armed = dispatch("arm", _arm_payload(), sudo_user="alice", ctx=ctx)
    now = datetime(2027, 1, 1, 2, 0, tzinfo=timezone.utc)
    dispatch(
        "fire", {"job_id": armed["job_id"]}, sudo_user="gnoc-service", ctx=ctx, now=now
    )

    result = dispatch("list-jobs", {}, sudo_user="alice", ctx=ctx)

    job = result["jobs"][0]
    assert job["status"] == "active"
    assert job["last_deployment_id"] == "dep-1"
    assert job["last_fired_at"] is not None


def test_list_jobs_hides_stopped_jobs_by_default(ctx):
    # automation-design doc 17/ADR-0007, tool-owner finding 2026-12-24:
    # this list only grows noisier as stopped/expired jobs accumulate -
    # full history still lives in audit_log.jsonl regardless.
    armed = dispatch("arm", _arm_payload(), sudo_user="alice", ctx=ctx)
    dispatch("stop", {"job_id": armed["job_id"]}, sudo_user="alice", ctx=ctx)

    result = dispatch("list-jobs", {}, sudo_user="alice", ctx=ctx)

    assert result["jobs"] == []


def test_list_jobs_all_flag_still_shows_stopped_jobs(ctx):
    armed = dispatch("arm", _arm_payload(), sudo_user="alice", ctx=ctx)
    dispatch("stop", {"job_id": armed["job_id"]}, sudo_user="alice", ctx=ctx)

    result = dispatch("list-jobs", {"all": True}, sudo_user="alice", ctx=ctx)

    assert result["jobs"][0]["status"] == "stopped"


def test_list_jobs_default_still_shows_active_jobs_alongside_hidden_stopped_ones(ctx):
    stopped = dispatch("arm", _arm_payload(), sudo_user="alice", ctx=ctx)
    dispatch("stop", {"job_id": stopped["job_id"]}, sudo_user="alice", ctx=ctx)
    active = dispatch("arm", _arm_payload(), sudo_user="alice", ctx=ctx)

    result = dispatch("list-jobs", {}, sudo_user="alice", ctx=ctx)

    assert [job["job_id"] for job in result["jobs"]] == [active["job_id"]]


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
    assert result == {
        "template_name": "Test VLAN Template",
        "resolved_device": "sw1",
        "preview": {"would_change": ["sw1"]},
    }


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


def test_preview_rejects_before_rendering_cli_when_target_resolution_fails(ctx):
    from helper.cc_client import TargetResolutionRejected

    # Also set a DIFFERENT preview_raises so the test can tell which
    # client call actually happened - if `cc_client.preview()` had been
    # reached, this exception's own message ("would not reach this")
    # would show up instead of resolve_target_device's.
    ctx.cc_client.resolve_target_device_raises = TargetResolutionRejected(
        "zero_online_devices", "no online device under this template's tag"
    )
    ctx.cc_client.preview_raises = RuntimeError("would not reach this")
    with pytest.raises(HelperError, match="no online device under this template's tag"):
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


# --- sweep (docs/adr/0015) ---------------------------------------------------


def _daily_job_request(**overrides):
    base = dict(
        catalyst_center="dc-east",
        template_id="vlan-prune-v3",
        recurrence={"frequency": "daily", "time": "02:00", "timezone": "UTC"},
        justification="nightly prune",
        requester="alice",
    )
    base.update(overrides)
    return JobRequest.model_validate(base)


def _create_job(ctx, job_id, *, armed_at="2025-12-01T00:00:00Z", **overrides):
    """Writes the job file + its own `armed` audit event directly
    (bypassing `store.create_job`'s own `_utc_now_iso()` stamp) so
    tests can control the job's armed time independently of real
    wall-clock "now" - docs/adr/0015's armed-time clamp
    (`_handle_sweep`'s own `_last_event_timestamp` call) is exactly
    what every test below that passes a non-default `armed_at`
    exercises.
    """
    request = _daily_job_request(**overrides)
    ctx.jobs_dir.mkdir(parents=True, exist_ok=True)
    (ctx.jobs_dir / f"{job_id}.json").write_text(
        request.model_dump_json(), encoding="utf-8"
    )
    audit_log.append_event(
        ctx.audit_log_path,
        action=audit_log.ACTION_ARMED,
        job_id=job_id,
        requester=request.requester,
        timestamp=armed_at,
    )
    return request


@pytest.fixture(autouse=True)
def _fake_enable_job_timer(monkeypatch):
    """`_handle_arm` now calls `unit_install.enable_job_timer` for real
    (2026-12-24 fix - see test_arm_enables_the_job_timer below) - a
    real `systemctl` subprocess call this dev machine (and CI) has no
    systemd to run at all. Faked out globally, same shape as
    `_fake_webex` below; tests that care about the call itself override
    this via their own monkeypatch.setattr(unit_install, ...) call,
    same pattern _fake_webex's own callers use for `sent`.
    """
    calls = []
    monkeypatch.setattr(
        unit_install, "enable_job_timer", lambda job_id: calls.append(job_id)
    )
    return calls


@pytest.fixture(autouse=True)
def _fake_disable_and_remove_job_timer(monkeypatch):
    """`_handle_stop`'s own counterpart to `_fake_enable_job_timer`
    above (2026-12-24 fix - see test_stop_removes_the_job_timer
    below): `unit_install.disable_and_remove_job_timer` is also real
    systemctl process I/O, faked out globally the same way.
    """
    calls = []
    monkeypatch.setattr(
        unit_install,
        "disable_and_remove_job_timer",
        lambda units_dir, job_id: calls.append(job_id),
    )
    return calls


@pytest.fixture(autouse=True)
def _fake_webex(monkeypatch):
    monkeypatch.setattr(
        vault_credential, "decrypt_webex_credential", lambda *a, **k: "fake-token"
    )
    monkeypatch.setattr(webex_notify, "load_room_id", lambda *a, **k: "fake-room")
    # docs/adr/0018 - the committed config/webex_notify.yml doesn't
    # exist in these tests' own temp ctx at all; defaulting to the real
    # module's own DEFAULT_NOTIFY_ACTIONS here (rather than hitting a
    # FileNotFoundError that _notify_webex would otherwise swallow into
    # a `notify_error` on every single arm/stop/fire result) keeps
    # these tests exercising the SEND path, same as before this ADR.
    monkeypatch.setattr(
        webex_notify,
        "load_notify_actions",
        lambda *a, **k: webex_notify.DEFAULT_NOTIFY_ACTIONS,
    )
    sent = []
    monkeypatch.setattr(
        webex_notify,
        "send_missed_job_alert",
        lambda *a, job_id, occurrence_time, requester, who=None, **k: sent.append(
            ("missed", job_id, occurrence_time, requester, who)
        ),
    )
    monkeypatch.setattr(
        webex_notify,
        "send_armed_alert",
        lambda *a, job_id, requester, who, **k: sent.append(
            ("armed", job_id, requester, who)
        ),
    )
    monkeypatch.setattr(
        webex_notify,
        "send_stopped_alert",
        lambda *a, job_id, requester, who, **k: sent.append(
            ("stopped", job_id, requester, who)
        ),
    )
    monkeypatch.setattr(
        webex_notify,
        "send_fire_outcome_alert",
        lambda *a, job_id, requester, who, status, **k: sent.append(
            ("fire", job_id, requester, who, status)
        ),
    )
    return sent


def test_sweep_first_run_never_backfills_and_sets_watermark(ctx, _fake_webex):
    _create_job(ctx, "cj-aaa")
    now = datetime(2026, 1, 2, 3, 0, 0, tzinfo=timezone.utc)
    result = dispatch("sweep", {}, sudo_user="gnoc-service", ctx=ctx, now=now)
    assert result == {"status": "swept", "alerted": [], "errors": []}
    assert _fake_webex == []
    loaded = watermark.load_watermark(
        ctx.sweep_watermark_path, now=datetime(1970, 1, 1, tzinfo=timezone.utc)
    )
    assert loaded == now - SWEEP_GRACE_PERIOD


def test_sweep_detects_missed_occurrence_and_alerts_once(ctx, _fake_webex):
    _create_job(ctx, "cj-aaa")
    watermark.save_watermark(
        ctx.sweep_watermark_path, datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
    )
    now = datetime(
        2026, 1, 1, 3, 0, 0, tzinfo=timezone.utc
    )  # grace already passed 02:00
    result = dispatch("sweep", {}, sudo_user="gnoc-service", ctx=ctx, now=now)
    assert result["alerted"] == [
        {"job_id": "cj-aaa", "occurrence_time": "2026-01-01T02:00:00Z"}
    ]
    assert result["errors"] == []
    assert _fake_webex == [("missed", "cj-aaa", "2026-01-01T02:00:00Z", "alice", None)]
    assert audit_log.has_event(
        ctx.audit_log_path, "cj-aaa", "missed", "2026-01-01T02:00:00Z"
    )


def test_sweep_does_not_realert_on_a_later_tick(ctx, _fake_webex):
    _create_job(ctx, "cj-aaa")
    watermark.save_watermark(
        ctx.sweep_watermark_path, datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
    )
    first_now = datetime(2026, 1, 1, 3, 0, 0, tzinfo=timezone.utc)
    dispatch("sweep", {}, sudo_user="gnoc-service", ctx=ctx, now=first_now)
    assert len(_fake_webex) == 1

    second_now = first_now + timedelta(minutes=5)
    dispatch("sweep", {}, sudo_user="gnoc-service", ctx=ctx, now=second_now)
    assert len(_fake_webex) == 1  # same occurrence never re-alerted


def test_sweep_skips_occurrence_with_an_existing_outcome(ctx, _fake_webex):
    _create_job(ctx, "cj-aaa")
    audit_log.append_event(
        ctx.audit_log_path,
        action=audit_log.ACTION_FIRED,
        job_id="cj-aaa",
        requester="alice",
        occurrence_time="2026-01-01T02:00:00Z",
    )
    watermark.save_watermark(
        ctx.sweep_watermark_path, datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
    )
    now = datetime(2026, 1, 1, 3, 0, 0, tzinfo=timezone.utc)
    result = dispatch("sweep", {}, sudo_user="gnoc-service", ctx=ctx, now=now)
    assert result["alerted"] == []
    assert _fake_webex == []


def test_sweep_respects_the_grace_period(ctx, _fake_webex):
    _create_job(ctx, "cj-aaa")
    watermark.save_watermark(
        ctx.sweep_watermark_path, datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
    )
    # Only 1 minute past the 02:00 occurrence - well inside SWEEP_GRACE_PERIOD,
    # not missed yet.
    now = datetime(2026, 1, 1, 2, 1, 0, tzinfo=timezone.utc)
    result = dispatch("sweep", {}, sudo_user="gnoc-service", ctx=ctx, now=now)
    assert result["alerted"] == []
    assert _fake_webex == []


def test_sweep_clamps_to_the_jobs_own_stop_time(ctx, _fake_webex):
    _create_job(ctx, "cj-aaa")
    audit_log.append_event(
        ctx.audit_log_path,
        action=audit_log.ACTION_STOPPED,
        job_id="cj-aaa",
        requester="alice",
        stopped_by="alice",
        timestamp="2026-01-01T01:00:00Z",  # before the 02:00 occurrence
    )
    watermark.save_watermark(
        ctx.sweep_watermark_path, datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
    )
    now = datetime(2026, 1, 1, 3, 0, 0, tzinfo=timezone.utc)
    result = dispatch("sweep", {}, sudo_user="gnoc-service", ctx=ctx, now=now)
    assert result["alerted"] == []
    assert _fake_webex == []


def test_sweep_records_errors_and_still_dedupes_when_webex_fails(ctx, monkeypatch):
    _create_job(ctx, "cj-aaa")
    monkeypatch.setattr(
        vault_credential, "decrypt_webex_credential", lambda *a, **k: "fake-token"
    )

    def _raise(*args, **kwargs):
        raise webex_notify.WebexNotifyError("webex is down")

    monkeypatch.setattr(webex_notify, "send_missed_job_alert", _raise)
    watermark.save_watermark(
        ctx.sweep_watermark_path, datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
    )
    now = datetime(2026, 1, 1, 3, 0, 0, tzinfo=timezone.utc)
    result = dispatch("sweep", {}, sudo_user="gnoc-service", ctx=ctx, now=now)
    assert len(result["errors"]) == 1
    assert result["errors"][0]["job_id"] == "cj-aaa"
    # The keyed `missed` record is still written even though the alert
    # itself failed - dedup must hold regardless of Webex's own uptime.
    assert audit_log.has_event(
        ctx.audit_log_path, "cj-aaa", "missed", "2026-01-01T02:00:00Z"
    )


def test_sweep_raises_when_watermark_path_not_configured(ctx):
    ctx.sweep_watermark_path = None
    with pytest.raises(HelperError, match="watermark"):
        dispatch("sweep", {}, sudo_user="gnoc-service", ctx=ctx)


def test_sweep_records_error_and_still_dedupes_when_room_id_not_configured(
    ctx, monkeypatch
):
    # config/webex_notify.yml still has its CHANGE-ME placeholder (room
    # id not filled in yet) - docs/adr/0016's own "the room id is a
    # separate, independently-configurable file from the bot token."
    _create_job(ctx, "cj-aaa")
    monkeypatch.setattr(
        vault_credential, "decrypt_webex_credential", lambda *a, **k: "fake-token"
    )

    def _raise(*args, **kwargs):
        raise webex_notify.WebexNotifyError("no real webex_room_id set yet")

    monkeypatch.setattr(webex_notify, "load_room_id", _raise)
    watermark.save_watermark(
        ctx.sweep_watermark_path, datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
    )
    now = datetime(2026, 1, 1, 3, 0, 0, tzinfo=timezone.utc)
    result = dispatch("sweep", {}, sudo_user="gnoc-service", ctx=ctx, now=now)
    assert len(result["errors"]) == 1
    assert result["errors"][0]["job_id"] == "cj-aaa"
    assert audit_log.has_event(
        ctx.audit_log_path, "cj-aaa", "missed", "2026-01-01T02:00:00Z"
    )


def test_sweep_never_alerts_on_an_occurrence_from_before_the_job_was_armed(
    ctx, _fake_webex
):
    # Armed at 02:01 on 2026-01-01 - AFTER that day's 02:00 occurrence
    # already passed. That occurrence could never have fired; the
    # sweep must never treat it as missed regardless of how far back
    # the watermark itself reaches.
    _create_job(ctx, "cj-aaa", armed_at="2026-01-01T02:01:00Z")
    watermark.save_watermark(
        ctx.sweep_watermark_path, datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
    )
    now = datetime(2026, 1, 1, 3, 0, 0, tzinfo=timezone.utc)
    result = dispatch("sweep", {}, sudo_user="gnoc-service", ctx=ctx, now=now)
    assert result["alerted"] == []
    assert result["errors"] == []
    assert _fake_webex == []


def test_sweep_alerts_on_the_next_occurrence_after_being_armed_late(ctx, _fake_webex):
    # Armed at 02:01 on 2026-01-01 - the NEXT day's 02:00 occurrence
    # (2026-01-02) is after the job existed and is fair game.
    _create_job(ctx, "cj-aaa", armed_at="2026-01-01T02:01:00Z")
    watermark.save_watermark(
        ctx.sweep_watermark_path, datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
    )
    now = datetime(2026, 1, 2, 3, 0, 0, tzinfo=timezone.utc)
    result = dispatch("sweep", {}, sudo_user="gnoc-service", ctx=ctx, now=now)
    assert result["alerted"] == [
        {"job_id": "cj-aaa", "occurrence_time": "2026-01-02T02:00:00Z"}
    ]
    assert _fake_webex == [("missed", "cj-aaa", "2026-01-02T02:00:00Z", "alice", None)]


def test_sweep_one_corrupt_job_does_not_stop_the_others(ctx, _fake_webex):
    _create_job(ctx, "cj-good")
    ctx.jobs_dir.mkdir(parents=True, exist_ok=True)
    (ctx.jobs_dir / "cj-bad.json").write_text("not valid json at all", encoding="utf-8")
    watermark.save_watermark(
        ctx.sweep_watermark_path, datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
    )
    now = datetime(2026, 1, 1, 3, 0, 0, tzinfo=timezone.utc)
    result = dispatch("sweep", {}, sudo_user="gnoc-service", ctx=ctx, now=now)
    assert result["alerted"] == [
        {"job_id": "cj-good", "occurrence_time": "2026-01-01T02:00:00Z"}
    ]
    assert len(result["errors"]) == 1
    assert result["errors"][0]["job_id"] == "cj-bad"


def test_sweep_records_error_for_a_job_missing_its_own_armed_event(ctx, _fake_webex):
    request = _daily_job_request()
    ctx.jobs_dir.mkdir(parents=True, exist_ok=True)
    (ctx.jobs_dir / "cj-aaa.json").write_text(
        request.model_dump_json(), encoding="utf-8"
    )
    # No `armed` event written at all - anomalous, but must not crash
    # the whole tick (same discipline as the corrupt-job-file case).
    watermark.save_watermark(
        ctx.sweep_watermark_path, datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
    )
    now = datetime(2026, 1, 1, 3, 0, 0, tzinfo=timezone.utc)
    result = dispatch("sweep", {}, sudo_user="gnoc-service", ctx=ctx, now=now)
    assert result["alerted"] == []
    assert _fake_webex == []
    assert len(result["errors"]) == 1
    assert result["errors"][0]["job_id"] == "cj-aaa"
    assert "no armed event" in result["errors"][0]["detail"]
