import pytest

from helper import webex_notify


def test_load_room_id_reads_real_value(tmp_path):
    path = tmp_path / "webex_notify.yml"
    path.write_text("webex_room_id: real-room-id\n", encoding="utf-8")
    assert webex_notify.load_room_id(path) == "real-room-id"


@pytest.mark.parametrize(
    "contents",
    [
        "webex_room_id: CHANGE-ME\n",
        "webex_room_id: ''\n",
        "some_other_field: x\n",
        "not even a mapping\n- a\n- list\n",
    ],
)
def test_load_room_id_rejects_placeholder_or_missing_value(tmp_path, contents):
    path = tmp_path / "webex_notify.yml"
    path.write_text(contents, encoding="utf-8")
    with pytest.raises(webex_notify.WebexNotifyError):
        webex_notify.load_room_id(path)


def test_load_room_id_raises_when_file_missing(tmp_path):
    with pytest.raises(webex_notify.WebexNotifyError):
        webex_notify.load_room_id(tmp_path / "does-not-exist.yml")


def test_load_notify_actions_reads_the_committed_list(tmp_path):
    path = tmp_path / "webex_notify.yml"
    path.write_text(
        "webex_room_id: x\nnotify_actions:\n  - armed\n  - missed\n",
        encoding="utf-8",
    )
    assert webex_notify.load_notify_actions(path) == frozenset({"armed", "missed"})


def test_load_notify_actions_defaults_when_key_absent(tmp_path):
    # docs/adr/0018 - an old config file predating this field.
    path = tmp_path / "webex_notify.yml"
    path.write_text("webex_room_id: x\n", encoding="utf-8")
    assert webex_notify.load_notify_actions(path) == webex_notify.DEFAULT_NOTIFY_ACTIONS


def test_load_notify_actions_empty_list_means_nothing_sent(tmp_path):
    path = tmp_path / "webex_notify.yml"
    path.write_text("webex_room_id: x\nnotify_actions: []\n", encoding="utf-8")
    assert webex_notify.load_notify_actions(path) == frozenset()


def test_load_notify_actions_rejects_non_list(tmp_path):
    path = tmp_path / "webex_notify.yml"
    path.write_text("webex_room_id: x\nnotify_actions: not-a-list\n", encoding="utf-8")
    with pytest.raises(webex_notify.WebexNotifyError):
        webex_notify.load_notify_actions(path)


def test_load_notify_actions_raises_when_file_missing(tmp_path):
    with pytest.raises(webex_notify.WebexNotifyError):
        webex_notify.load_notify_actions(tmp_path / "does-not-exist.yml")


class _FakeResponse:
    def __init__(self, status_code):
        self.status_code = status_code


def test_send_missed_job_alert_succeeds_on_200(monkeypatch):
    calls = []

    def _fake_post(url, *, headers, json, timeout):
        calls.append((url, headers, json, timeout))
        return _FakeResponse(200)

    monkeypatch.setattr(webex_notify.requests, "post", _fake_post)
    webex_notify.send_missed_job_alert(
        "fake-token",
        "fake-room",
        job_id="cj-aaa",
        occurrence_time="2026-01-01T02:00:00Z",
        requester="alice",
    )
    assert len(calls) == 1
    url, headers, body, _timeout = calls[0]
    assert url == webex_notify._WEBEX_MESSAGES_URL
    assert headers["Authorization"] == "Bearer fake-token"
    assert body["roomId"] == "fake-room"
    assert "cj-aaa" in body["markdown"]
    assert "2026-01-01T02:00:00Z" in body["markdown"]
    assert "alice" in body["markdown"]  # tool-owner's own attribution requirement


def test_send_missed_job_alert_retries_then_raises_on_persistent_non_200(monkeypatch):
    calls = []
    monkeypatch.setattr(webex_notify.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(
        webex_notify.requests,
        "post",
        lambda *a, **k: calls.append(1) or _FakeResponse(500),
    )
    with pytest.raises(webex_notify.WebexNotifyError):
        webex_notify.send_missed_job_alert(
            "fake-token",
            "fake-room",
            job_id="cj-aaa",
            occurrence_time="x",
            requester="alice",
        )
    assert len(calls) == webex_notify._RETRIES


def test_send_missed_job_alert_retries_then_raises_on_request_exception(monkeypatch):
    monkeypatch.setattr(webex_notify.time, "sleep", lambda _seconds: None)

    def _raise(*args, **kwargs):
        raise webex_notify.requests.RequestException("boom")

    monkeypatch.setattr(webex_notify.requests, "post", _raise)
    with pytest.raises(webex_notify.WebexNotifyError):
        webex_notify.send_missed_job_alert(
            "fake-token",
            "fake-room",
            job_id="cj-aaa",
            occurrence_time="x",
            requester="alice",
        )


def test_send_missed_job_alert_succeeds_after_one_retry(monkeypatch):
    responses = iter([_FakeResponse(500), _FakeResponse(200)])
    monkeypatch.setattr(webex_notify.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(webex_notify.requests, "post", lambda *a, **k: next(responses))
    webex_notify.send_missed_job_alert(
        "fake-token",
        "fake-room",
        job_id="cj-aaa",
        occurrence_time="x",
        requester="alice",
    )  # must not raise


def test_send_missed_job_alert_prefers_who_over_requester(monkeypatch):
    # docs/adr/0018 - requester is always "netauto-svc" by construction
    # (ADR-0006 item 7); who is the real human, and must win when set.
    calls = []
    monkeypatch.setattr(
        webex_notify.requests,
        "post",
        lambda url, *, headers, json, timeout: calls.append(json) or _FakeResponse(200),
    )
    webex_notify.send_missed_job_alert(
        "fake-token",
        "fake-room",
        job_id="cj-aaa",
        occurrence_time="x",
        requester="netauto-svc",
        who="nedplame",
    )
    assert "nedplame" in calls[0]["markdown"]
    assert "netauto-svc" not in calls[0]["markdown"]


def test_send_missed_job_alert_falls_back_to_requester_when_who_is_none(monkeypatch):
    calls = []
    monkeypatch.setattr(
        webex_notify.requests,
        "post",
        lambda url, *, headers, json, timeout: calls.append(json) or _FakeResponse(200),
    )
    webex_notify.send_missed_job_alert(
        "fake-token",
        "fake-room",
        job_id="cj-aaa",
        occurrence_time="x",
        requester="netauto-svc",
    )
    assert "netauto-svc" in calls[0]["markdown"]


def test_send_armed_alert_includes_who_template_name_device_and_schedule(monkeypatch):
    calls = []
    monkeypatch.setattr(
        webex_notify.requests,
        "post",
        lambda url, *, headers, json, timeout: calls.append(json) or _FakeResponse(200),
    )
    webex_notify.send_armed_alert(
        "fake-token",
        "fake-room",
        job_id="cj-aaa",
        requester="netauto-svc",
        who="nedplame",
        catalyst_center="dc-east",
        template_id="vlan-prune-v3",
        template_name="VLAN Prune v3",
        resolved_device="sw1",
        schedule="daily at 02:00 UTC",
        justification="nightly prune",
    )
    assert len(calls) == 1
    body = calls[0]["markdown"]
    for expected in (
        "cj-aaa",
        "nedplame",
        "vlan-prune-v3",
        "VLAN Prune v3",
        "sw1",
        "dc-east",
        "daily at 02:00 UTC",
        "nightly prune",
    ):
        assert expected in body


def test_send_armed_alert_falls_back_to_bare_template_id_without_a_name(monkeypatch):
    calls = []
    monkeypatch.setattr(
        webex_notify.requests,
        "post",
        lambda url, *, headers, json, timeout: calls.append(json) or _FakeResponse(200),
    )
    webex_notify.send_armed_alert(
        "fake-token",
        "fake-room",
        job_id="cj-aaa",
        requester="netauto-svc",
        who=None,
        catalyst_center="dc-east",
        template_id="vlan-prune-v3",
        template_name=None,
        resolved_device=None,
        schedule="daily at 02:00 UTC",
        justification="nightly prune",
    )
    assert "vlan-prune-v3" in calls[0]["markdown"]


def test_send_stopped_alert_uses_stop_times_own_who(monkeypatch):
    calls = []
    monkeypatch.setattr(
        webex_notify.requests,
        "post",
        lambda url, *, headers, json, timeout: calls.append(json) or _FakeResponse(200),
    )
    webex_notify.send_stopped_alert(
        "fake-token", "fake-room", job_id="cj-aaa", requester="alice", who="bob"
    )
    assert "bob" in calls[0]["markdown"]


def test_send_stopped_alert_includes_template_and_device_when_known(monkeypatch):
    calls = []
    monkeypatch.setattr(
        webex_notify.requests,
        "post",
        lambda url, *, headers, json, timeout: calls.append(json) or _FakeResponse(200),
    )
    webex_notify.send_stopped_alert(
        "fake-token",
        "fake-room",
        job_id="cj-aaa",
        requester="alice",
        who="bob",
        template_id="vlan-prune-v3",
        template_name="VLAN Prune v3",
        resolved_device="sw1",
    )
    body = calls[0]["markdown"]
    assert "VLAN Prune v3" in body
    assert "sw1" in body


def test_send_fire_outcome_alert_completed_includes_deployment_id(monkeypatch):
    calls = []
    monkeypatch.setattr(
        webex_notify.requests,
        "post",
        lambda url, *, headers, json, timeout: calls.append(json) or _FakeResponse(200),
    )
    webex_notify.send_fire_outcome_alert(
        "fake-token",
        "fake-room",
        job_id="cj-aaa",
        requester="alice",
        who=None,
        status="completed",
        occurrence_time="2026-01-01T02:00:00Z",
        deployment_id="dep-1",
    )
    assert "dep-1" in calls[0]["markdown"]
    assert "alice" in calls[0]["markdown"]


def test_send_fire_outcome_alert_failure_includes_detail(monkeypatch):
    calls = []
    monkeypatch.setattr(
        webex_notify.requests,
        "post",
        lambda url, *, headers, json, timeout: calls.append(json) or _FakeResponse(200),
    )
    webex_notify.send_fire_outcome_alert(
        "fake-token",
        "fake-room",
        job_id="cj-aaa",
        requester="alice",
        who=None,
        status="credential_invalid",
        occurrence_time="2026-01-01T02:00:00Z",
        detail="401 unauthorized",
    )
    assert "CREDENTIAL_INVALID" in calls[0]["markdown"]
    assert "401 unauthorized" in calls[0]["markdown"]


def test_send_fire_outcome_alert_includes_template_name_and_device(monkeypatch):
    calls = []
    monkeypatch.setattr(
        webex_notify.requests,
        "post",
        lambda url, *, headers, json, timeout: calls.append(json) or _FakeResponse(200),
    )
    webex_notify.send_fire_outcome_alert(
        "fake-token",
        "fake-room",
        job_id="cj-aaa",
        requester="alice",
        who=None,
        status="completed",
        occurrence_time="2026-01-01T02:00:00Z",
        deployment_id="dep-1",
        template_id="vlan-prune-v3",
        template_name="VLAN Prune v3",
        resolved_device="sw1",
    )
    body = calls[0]["markdown"]
    assert "VLAN Prune v3" in body
    assert "sw1" in body
    assert "COMPLETED" in body


def test_send_missed_job_alert_includes_template_name_when_known(monkeypatch):
    calls = []
    monkeypatch.setattr(
        webex_notify.requests,
        "post",
        lambda url, *, headers, json, timeout: calls.append(json) or _FakeResponse(200),
    )
    webex_notify.send_missed_job_alert(
        "fake-token",
        "fake-room",
        job_id="cj-aaa",
        occurrence_time="2026-01-01T02:00:00Z",
        requester="alice",
        template_id="vlan-prune-v3",
        template_name="VLAN Prune v3",
    )
    assert "VLAN Prune v3" in calls[0]["markdown"]
