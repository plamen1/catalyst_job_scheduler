import json

import pytest

from jobstore import audit_log


@pytest.fixture(autouse=True)
def _clear_syslog_env(tmp_path, monkeypatch):
    # Hermetic regardless of the host's own shell OR the real,
    # committed config/syslog.json's own contents -
    # _resolve_syslog_settings' no-op gate (nothing configured) must
    # be the default for every test in this file unless a test
    # explicitly configures one or the other itself, same convention
    # netbox's own audit_log tests already use for the identical gate.
    monkeypatch.delenv("SYSLOG_HOST", raising=False)
    monkeypatch.delenv("SYSLOG_PORT", raising=False)
    monkeypatch.delenv("REPORTING_HOST", raising=False)
    monkeypatch.setattr(
        audit_log, "_SYSLOG_CONFIG_PATH", tmp_path / "does-not-exist-syslog.json"
    )


def test_append_event_returns_exact_line_written(tmp_path):
    path = tmp_path / "audit_log.jsonl"
    line = audit_log.append_event(
        path, action=audit_log.ACTION_ARMED, job_id="cj-abc", requester="gnoc.engineer"
    )
    assert path.read_text(encoding="utf-8") == line + "\n"
    record = json.loads(line)
    assert record["action"] == "armed"
    assert record["job_id"] == "cj-abc"
    assert record["requester"] == "gnoc.engineer"
    assert "timestamp" in record


def test_append_event_includes_extra_fields(tmp_path):
    path = tmp_path / "audit_log.jsonl"
    line = audit_log.append_event(
        path,
        action=audit_log.ACTION_STOPPED,
        job_id="cj-abc",
        requester="gnoc.engineer",
        stopped_by="other.engineer",
    )
    record = json.loads(line)
    assert record["stopped_by"] == "other.engineer"


@pytest.mark.parametrize(
    "kwargs",
    [
        dict(action="", job_id="cj-abc", requester="gnoc.engineer"),
        dict(action="armed", job_id="", requester="gnoc.engineer"),
        dict(action="armed", job_id="cj-abc", requester=""),
    ],
)
def test_append_event_rejects_missing_required_fields(tmp_path, kwargs):
    path = tmp_path / "audit_log.jsonl"
    with pytest.raises(ValueError):
        audit_log.append_event(path, **kwargs)


def test_append_event_appends_multiple_lines_in_order(tmp_path):
    path = tmp_path / "audit_log.jsonl"
    audit_log.append_event(path, action="armed", job_id="cj-abc", requester="a")
    audit_log.append_event(path, action="fired", job_id="cj-abc", requester="a")
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert json.loads(lines[0])["action"] == "armed"
    assert json.loads(lines[1])["action"] == "fired"


def test_iter_events_empty_when_file_missing(tmp_path):
    path = tmp_path / "does-not-exist.jsonl"
    assert list(audit_log.iter_events(path)) == []


def test_iter_events_skips_malformed_lines(tmp_path):
    path = tmp_path / "audit_log.jsonl"
    audit_log.append_event(path, action="armed", job_id="cj-abc", requester="a")
    with open(path, "a", encoding="utf-8") as handle:
        handle.write("not json at all\n")
        handle.write("\n")  # blank line, also skipped
    audit_log.append_event(path, action="fired", job_id="cj-abc", requester="a")
    events = list(audit_log.iter_events(path))
    assert [e["action"] for e in events] == ["armed", "fired"]


def test_events_for_job_filters_by_job_id(tmp_path):
    path = tmp_path / "audit_log.jsonl"
    audit_log.append_event(path, action="armed", job_id="cj-aaa", requester="a")
    audit_log.append_event(path, action="armed", job_id="cj-bbb", requester="a")
    events = audit_log.events_for_job(path, "cj-aaa")
    assert len(events) == 1
    assert events[0]["job_id"] == "cj-aaa"


def test_has_event_true_when_present(tmp_path):
    path = tmp_path / "audit_log.jsonl"
    audit_log.append_event(path, action="stopped", job_id="cj-aaa", requester="a")
    assert audit_log.has_event(path, "cj-aaa", "stopped") is True
    assert audit_log.has_event(path, "cj-aaa", "expired") is False


def test_has_event_matches_occurrence_time(tmp_path):
    path = tmp_path / "audit_log.jsonl"
    audit_log.append_event(
        path,
        action="fired",
        job_id="cj-aaa",
        requester="a",
        occurrence_time="2026-01-01T02:00:00Z",
    )
    assert audit_log.has_event(path, "cj-aaa", "fired", "2026-01-01T02:00:00Z") is True
    assert audit_log.has_event(path, "cj-aaa", "fired", "2026-01-02T02:00:00Z") is False


def test_occurrence_times_with_outcome_collects_every_keyed_action(tmp_path):
    path = tmp_path / "audit_log.jsonl"
    audit_log.append_event(
        path,
        action="fired",
        job_id="cj-aaa",
        requester="a",
        occurrence_time="2026-01-01T02:00:00Z",
    )
    audit_log.append_event(
        path,
        action="completed",
        job_id="cj-aaa",
        requester="a",
        occurrence_time="2026-01-01T02:00:00Z",
    )
    audit_log.append_event(
        path,
        action="configuration_error",
        job_id="cj-aaa",
        requester="a",
        occurrence_time="2026-01-02T02:00:00Z",
    )
    # Unkeyed - the late-start guard's own reactive `missed` write
    # (docs/adr/0002) must never appear here.
    audit_log.append_event(path, action="missed", job_id="cj-aaa", requester="a")
    assert audit_log.occurrence_times_with_outcome(path, "cj-aaa") == {
        "2026-01-01T02:00:00Z",
        "2026-01-02T02:00:00Z",
    }


def test_occurrence_times_with_outcome_empty_for_unknown_job(tmp_path):
    path = tmp_path / "audit_log.jsonl"
    assert audit_log.occurrence_times_with_outcome(path, "cj-aaa") == set()


def test_forward_to_syslog_noop_without_env(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(
        audit_log.subprocess, "run", lambda *a, **k: calls.append((a, k))
    )
    audit_log.forward_to_syslog('{"action": "armed"}', "armed")
    assert calls == []


def test_forward_to_syslog_forwards_exact_line_when_configured(tmp_path, monkeypatch):
    monkeypatch.setenv("SYSLOG_HOST", "syslog.example.net")
    monkeypatch.setenv("REPORTING_HOST", "catalyst-job-scheduler-vm")
    calls = []

    def _fake_run(args, **kwargs):
        calls.append((args, kwargs))

        class _Result:
            returncode = 0

        return _Result()

    monkeypatch.setattr(audit_log.subprocess, "run", _fake_run)
    line = '{"action": "missed", "job_id": "cj-aaa"}'
    audit_log.forward_to_syslog(line, "missed")
    assert len(calls) == 1
    args, kwargs = calls[0]
    assert str(audit_log._SCRIPTS_DIR / "send_syslog.py") in args
    assert "--host" in args and "syslog.example.net" in args
    assert "--msgid" in args and "missed" in args
    assert kwargs["input"] == line  # exact bytes, never re-serialized


def test_forward_to_syslog_swallows_subprocess_errors(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SYSLOG_HOST", "syslog.example.net")
    monkeypatch.setenv("REPORTING_HOST", "catalyst-job-scheduler-vm")

    def _raise(*args, **kwargs):
        raise OSError("boom")

    monkeypatch.setattr(audit_log.subprocess, "run", _raise)
    audit_log.forward_to_syslog('{"action": "armed"}', "armed")  # must not raise
    assert "non-fatal" in capsys.readouterr().err


def test_forward_to_syslog_falls_back_to_config_file(tmp_path, monkeypatch):
    config_path = tmp_path / "syslog.json"
    config_path.write_text(
        json.dumps(
            {
                "syslog_host": "syslog.example.net",
                "syslog_port": 514,
                "reporting_host": "catalyst-job-scheduler-vm",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(audit_log, "_SYSLOG_CONFIG_PATH", config_path)
    calls = []

    def _fake_run(args, **kwargs):
        calls.append((args, kwargs))

        class _Result:
            returncode = 0

        return _Result()

    monkeypatch.setattr(audit_log.subprocess, "run", _fake_run)
    line = '{"action": "missed", "job_id": "cj-aaa"}'
    audit_log.forward_to_syslog(line, "missed")
    assert len(calls) == 1
    args, kwargs = calls[0]
    assert "syslog.example.net" in args
    assert "catalyst-job-scheduler-vm" in args
    assert kwargs["input"] == line


@pytest.mark.parametrize(
    "config",
    [
        {},
        {"syslog_host": "CHANGE-ME", "reporting_host": "catalyst-job-scheduler-vm"},
        {"syslog_host": "syslog.example.net", "reporting_host": "CHANGE-ME"},
        "not even a mapping",
    ],
)
def test_forward_to_syslog_noop_on_unconfigured_or_placeholder_config_file(
    tmp_path, monkeypatch, config
):
    config_path = tmp_path / "syslog.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setattr(audit_log, "_SYSLOG_CONFIG_PATH", config_path)
    calls = []
    monkeypatch.setattr(
        audit_log.subprocess, "run", lambda *a, **k: calls.append((a, k))
    )
    audit_log.forward_to_syslog('{"action": "armed"}', "armed")
    assert calls == []


def test_forward_to_syslog_env_override_requires_both_vars(tmp_path, monkeypatch):
    # Only SYSLOG_HOST set, REPORTING_HOST not - touching either env
    # knob opts out of the config-file fallback entirely, and a
    # partial override is refused rather than silently forwarding
    # with a missing hostname.
    monkeypatch.setenv("SYSLOG_HOST", "syslog.example.net")
    config_path = tmp_path / "syslog.json"
    config_path.write_text(
        json.dumps({"syslog_host": "other-host", "reporting_host": "other-reporting"}),
        encoding="utf-8",
    )
    monkeypatch.setattr(audit_log, "_SYSLOG_CONFIG_PATH", config_path)
    calls = []
    monkeypatch.setattr(
        audit_log.subprocess, "run", lambda *a, **k: calls.append((a, k))
    )
    audit_log.forward_to_syslog('{"action": "armed"}', "armed")
    assert calls == []
