from datetime import datetime, timedelta, timezone

import pytest

from jobstore import audit_log, store
from schema.models import (
    JobRequest,
    MIN_SCHEDULING_LEAD,
    Recurrence,
    RecurrenceFrequency,
)


def _daily(**overrides):
    base = dict(frequency=RecurrenceFrequency.DAILY, time="02:00", timezone="UTC")
    base.update(overrides)
    return Recurrence(**base)


def _job(**overrides):
    base = dict(
        catalyst_center="dc-east",
        template_id="vlan-prune-v3",
        recurrence=_daily(),
        justification="nightly prune",
        requester="gnoc.engineer",
    )
    base.update(overrides)
    return JobRequest(**base)


def _dirs(tmp_path):
    return tmp_path / "jobs", tmp_path / "audit_log.jsonl"


def test_create_job_persists_and_writes_armed_event(tmp_path):
    jobs_dir, log_path = _dirs(tmp_path)
    req = _job()
    store.create_job(jobs_dir, log_path, "cj-abc", req)

    loaded = store.load_job(jobs_dir, "cj-abc")
    assert loaded is not None
    assert loaded.catalyst_center == req.catalyst_center
    assert loaded.requester == req.requester

    events = audit_log.events_for_job(log_path, "cj-abc")
    assert len(events) == 1
    assert events[0]["action"] == "armed"
    assert events[0]["requester"] == "gnoc.engineer"


def test_create_job_writes_who_on_the_armed_event(tmp_path):
    # docs/adr/0018 - the real human (captured upstream, at
    # netauto_bridge's own sudo hop) must reach the armed audit event.
    jobs_dir, log_path = _dirs(tmp_path)
    req = _job(who="nedplame")
    store.create_job(jobs_dir, log_path, "cj-abc", req)

    [event] = audit_log.events_for_job(log_path, "cj-abc")
    assert event["who"] == "nedplame"

    loaded = store.load_job(jobs_dir, "cj-abc")
    assert loaded.who == "nedplame"


def test_create_job_rejects_duplicate_job_id(tmp_path):
    jobs_dir, log_path = _dirs(tmp_path)
    req = _job()
    store.create_job(jobs_dir, log_path, "cj-abc", req)
    with pytest.raises(FileExistsError):
        store.create_job(jobs_dir, log_path, "cj-abc", req)


def test_create_job_enforces_arm_constraints(tmp_path):
    jobs_dir, log_path = _dirs(tmp_path)
    too_soon = datetime.now(timezone.utc) + timedelta(minutes=1)
    req = _job(recurrence=_daily(start_date=too_soon))
    with pytest.raises(ValueError, match="at least"):
        store.create_job(jobs_dir, log_path, "cj-abc", req)
    # Rejected arm must not persist a job file or write an armed event.
    assert store.load_job(jobs_dir, "cj-abc") is None
    assert audit_log.events_for_job(log_path, "cj-abc") == []


def test_load_job_returns_none_when_missing(tmp_path):
    jobs_dir, _ = _dirs(tmp_path)
    assert store.load_job(jobs_dir, "cj-does-not-exist") is None


def test_load_job_reloads_even_after_start_and_end_dates_pass(tmp_path):
    # The whole point of moving arm-time checks out of Recurrence's own
    # validator: a stored job whose window has already elapsed must
    # still deserialize cleanly (see schema/models.py's
    # check_arm_constraints docstring). Writes the job file directly
    # (bypassing store.create_job, which would itself refuse a
    # past-dated end_date via check_arm_constraints) to simulate a job
    # that was validly armed in the past and is only being reloaded now.
    jobs_dir, _ = _dirs(tmp_path)
    jobs_dir.mkdir(parents=True)
    past_start = datetime.now(timezone.utc) - timedelta(days=30)
    past_end = past_start + timedelta(days=1)
    req = _job(recurrence=_daily(start_date=past_start, end_date=past_end))
    (jobs_dir / "cj-abc.json").write_text(req.model_dump_json(), encoding="utf-8")

    loaded = store.load_job(jobs_dir, "cj-abc")
    assert loaded is not None
    assert loaded.recurrence.end_date == past_end


def test_load_all_job_ids_sorted(tmp_path):
    jobs_dir, log_path = _dirs(tmp_path)
    store.create_job(jobs_dir, log_path, "cj-bbb", _job())
    store.create_job(jobs_dir, log_path, "cj-aaa", _job())
    assert store.load_all_job_ids(jobs_dir) == ["cj-aaa", "cj-bbb"]


def test_load_all_job_ids_empty_when_dir_missing(tmp_path):
    jobs_dir = tmp_path / "does-not-exist"
    assert store.load_all_job_ids(jobs_dir) == []


def test_job_status_active_by_default(tmp_path):
    jobs_dir, log_path = _dirs(tmp_path)
    store.create_job(jobs_dir, log_path, "cj-abc", _job())
    assert store.job_status(log_path, "cj-abc") == "active"


def test_job_status_stopped_after_stopped_event(tmp_path):
    jobs_dir, log_path = _dirs(tmp_path)
    store.create_job(jobs_dir, log_path, "cj-abc", _job())
    audit_log.append_event(
        log_path,
        action=audit_log.ACTION_STOPPED,
        job_id="cj-abc",
        requester="gnoc.engineer",
        stopped_by="other.engineer",
    )
    assert store.job_status(log_path, "cj-abc") == "stopped"


def test_job_status_expired_after_expired_event(tmp_path):
    jobs_dir, log_path = _dirs(tmp_path)
    store.create_job(jobs_dir, log_path, "cj-abc", _job())
    audit_log.append_event(
        log_path,
        action=audit_log.ACTION_EXPIRED,
        job_id="cj-abc",
        requester="gnoc.engineer",
    )
    assert store.job_status(log_path, "cj-abc") == "expired"


def test_job_status_ignores_non_terminal_events(tmp_path):
    jobs_dir, log_path = _dirs(tmp_path)
    store.create_job(jobs_dir, log_path, "cj-abc", _job())
    audit_log.append_event(
        log_path,
        action=audit_log.ACTION_FIRED,
        job_id="cj-abc",
        requester="gnoc.engineer",
    )
    audit_log.append_event(
        log_path,
        action=audit_log.ACTION_COMPLETED,
        job_id="cj-abc",
        requester="gnoc.engineer",
    )
    assert store.job_status(log_path, "cj-abc") == "active"
