import pytest

from helper import webex_notify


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
