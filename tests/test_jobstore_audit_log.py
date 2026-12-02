import json

import pytest

from jobstore import audit_log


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
