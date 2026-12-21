"""Unit tests for send_syslog.py's pure formatting logic - no real
socket opened, same tier every other pure module in this repo is
tested at (pytest only, no device/Ansible needed).

Mirrors netbox/tests/test_send_syslog.py exactly (same script, copied
largely as-is - see send_syslog.py's own module docstring); app_name
in the test data stays "aws_prefix_update" since these tests exercise
format_rfc5424()'s own generic behavior, not this project's specific
usage - see tests/test_jobstore_audit_log.py for this tool's own
app_name ("catalyst_job_scheduler").
"""

import importlib.util
import re
from pathlib import Path
from unittest.mock import patch

_MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "send_syslog.py"
_spec = importlib.util.spec_from_file_location("send_syslog", _MODULE_PATH)
send_syslog = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(send_syslog)

format_rfc5424 = send_syslog.format_rfc5424
_truncate_payload = send_syslog._truncate_payload
MAX_MESSAGE_BYTES = send_syslog.MAX_MESSAGE_BYTES
build_datagram = send_syslog.build_datagram
main = send_syslog.main

SAMPLE_PAYLOAD = '{"action": "sync", "devices": ["eve-ng-nxos-automte-2"]}'


def test_hostname_is_the_reporting_host_not_the_target_device():
    # Real-usage correction (obj_fw_block's own history, carried
    # forward here): HOSTNAME must always be the automation VM (the
    # reporting host) - never the device the record is about, which is
    # target_host instead. Splunk should see every message as coming
    # from one consistent HOSTNAME, with target_host carried separately.
    msg = format_rfc5424(
        SAMPLE_PAYLOAD,
        hostname="automation-vm-01",
        app_name="aws_prefix_update",
        target_host="eve-ng-nxos-automte-2",
        timestamp="2026-09-30T12:00:00.000Z",
    )
    fields = msg.split(" ", 6)
    assert fields[2] == "automation-vm-01"  # HOSTNAME
    assert "eve-ng-nxos-automte-2" not in fields[2]


def test_target_host_appears_in_structured_data_not_hostname():
    msg = format_rfc5424(
        SAMPLE_PAYLOAD,
        hostname="automation-vm-01",
        app_name="aws_prefix_update",
        target_host="eve-ng-nxos-automte-2",
        msgid="sync",
        timestamp="2026-09-30T12:00:00.000Z",
    )
    assert msg == (
        "<134>1 2026-09-30T12:00:00.000Z automation-vm-01 aws_prefix_update - sync "
        '[audit@32473 target_host="eve-ng-nxos-automte-2"] ' + SAMPLE_PAYLOAD
    )


def test_structured_data_is_nilvalue_when_no_target_host_given():
    msg = format_rfc5424(
        SAMPLE_PAYLOAD,
        "automation-vm-01",
        "aws_prefix_update",
        timestamp="2026-09-30T12:00:00.000Z",
    )
    fields = msg.split(" ", 6)
    assert fields[6].startswith("- ")  # STRUCTURED-DATA is nilvalue, then MSG


def test_target_host_value_is_escaped_for_structured_data():
    # RFC 5424 SS6.3.3: '\', '"', ']' must be backslash-escaped inside a
    # PARAM-VALUE - a hostname containing one of these is implausible
    # today but a formatter that only works by accident on today's
    # inputs is exactly the class of bug this schema keeps finding.
    msg = format_rfc5424(
        SAMPLE_PAYLOAD,
        "automation-vm-01",
        "aws_prefix_update",
        target_host='weird]host"name',
        timestamp="2026-09-30T12:00:00.000Z",
    )
    assert 'target_host="weird\\]host\\"name"' in msg


def test_pri_is_facility_times_8_plus_severity():
    # local0 (16) * 8 + informational (6) = 134 - the default facility/
    # severity this schema uses for every audit record, success or
    # rejected alike (see the module docstring for why).
    msg = format_rfc5424(
        SAMPLE_PAYLOAD,
        "automation-vm-01",
        "aws_prefix_update",
        timestamp="2026-09-30T12:00:00.000Z",
    )
    assert msg.startswith("<134>1 ")


def test_custom_facility_and_severity_change_pri():
    msg = format_rfc5424(
        SAMPLE_PAYLOAD,
        "automation-vm-01",
        "aws_prefix_update",
        facility=4,
        severity=3,
        timestamp="2026-09-30T12:00:00.000Z",
    )
    assert msg.startswith("<35>1 ")  # 4*8+3


def test_default_timestamp_is_real_utc_iso8601_with_z_suffix():
    msg = format_rfc5424(SAMPLE_PAYLOAD, "automation-vm-01", "aws_prefix_update")
    ts = msg.split(" ")[1]
    assert re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$", ts)


def test_msgid_defaults_to_nilvalue():
    msg = format_rfc5424(
        SAMPLE_PAYLOAD,
        "automation-vm-01",
        "aws_prefix_update",
        timestamp="2026-09-30T12:00:00.000Z",
    )
    fields = msg.split(" ", 6)
    assert fields[5] == "-"  # MSGID


def test_payload_is_appended_verbatim_not_reformatted():
    msg = format_rfc5424(
        SAMPLE_PAYLOAD,
        "automation-vm-01",
        "aws_prefix_update",
        target_host="eve-ng-nxos-automte-2",
        timestamp="2026-09-30T12:00:00.000Z",
    )
    assert msg.endswith(SAMPLE_PAYLOAD)


def test_build_datagram_is_utf8_encoded_bytes():
    datagram = build_datagram(
        "<134>1 2026-09-30T12:00:00.000Z host aws_prefix_update - - - hello"
    )
    assert isinstance(datagram, bytes)
    assert datagram.decode("utf-8").endswith("hello")


def test_main_sends_one_udp_datagram_with_expected_args(monkeypatch, capsys):
    sent = {}

    def fake_send(host, port, datagram, timeout=2.0):
        sent["host"] = host
        sent["port"] = port
        sent["datagram"] = datagram

    monkeypatch.setattr(send_syslog, "send", fake_send)
    monkeypatch.setattr(
        "sys.stdin", type("_S", (), {"read": staticmethod(lambda: SAMPLE_PAYLOAD)})()
    )

    rc = main(
        [
            "--host",
            "splunk.example.com",
            "--port",
            "514",
            "--hostname",
            "automation-vm-01",
            "--target-host",
            "eve-ng-nxos-automte-2",
            "--app-name",
            "aws_prefix_update",
        ]
    )

    assert rc == 0
    assert sent["host"] == "splunk.example.com"
    assert sent["port"] == 514
    decoded = sent["datagram"].decode("utf-8")
    assert SAMPLE_PAYLOAD in decoded
    assert "automation-vm-01" in decoded
    assert 'target_host="eve-ng-nxos-automte-2"' in decoded


def test_main_works_without_target_host(monkeypatch):
    sent = {}

    def fake_send(host, port, datagram, timeout=2.0):
        sent["datagram"] = datagram

    monkeypatch.setattr(send_syslog, "send", fake_send)
    monkeypatch.setattr(
        "sys.stdin", type("_S", (), {"read": staticmethod(lambda: SAMPLE_PAYLOAD)})()
    )

    rc = main(
        [
            "--host",
            "splunk.example.com",
            "--hostname",
            "automation-vm-01",
            "--app-name",
            "aws_prefix_update",
        ]
    )

    assert rc == 0
    assert b"target_host" not in sent["datagram"]


def test_main_returns_nonzero_on_empty_stdin(monkeypatch):
    monkeypatch.setattr(
        "sys.stdin", type("_S", (), {"read": staticmethod(lambda: "   ")})()
    )
    rc = main(
        [
            "--host",
            "splunk.example.com",
            "--hostname",
            "automation-vm-01",
            "--app-name",
            "aws_prefix_update",
        ]
    )
    assert rc == 1


def test_main_returns_nonzero_and_does_not_raise_on_socket_error(monkeypatch):
    def raising_send(host, port, datagram, timeout=2.0):
        raise OSError("network unreachable")

    monkeypatch.setattr(send_syslog, "send", raising_send)
    monkeypatch.setattr(
        "sys.stdin", type("_S", (), {"read": staticmethod(lambda: SAMPLE_PAYLOAD)})()
    )

    rc = main(
        [
            "--host",
            "splunk.example.com",
            "--hostname",
            "automation-vm-01",
            "--app-name",
            "aws_prefix_update",
        ]
    )
    assert rc == 1


def test_send_uses_sock_dgram_udp():
    with patch("socket.socket") as mock_socket_cls:
        mock_sock = mock_socket_cls.return_value.__enter__.return_value
        send_syslog.send("host", 514, b"payload")
        mock_socket_cls.assert_called_once_with(
            send_syslog.socket.AF_INET, send_syslog.socket.SOCK_DGRAM
        )
        mock_sock.sendto.assert_called_once_with(b"payload", ("host", 514))


# --- _truncate_payload / message-size capping (2026-10-05 real send found this) ---


def test_truncate_payload_leaves_small_payload_unchanged():
    payload = '{"action": "sync"}'
    assert _truncate_payload(payload, overhead=100, max_bytes=1024) == payload


def test_truncate_payload_shrinks_oversized_payload():
    payload = "x" * 2000
    result = _truncate_payload(payload, overhead=100, max_bytes=1024)
    assert len(result.encode("utf-8")) <= 1024 - 100
    assert result.endswith(
        "...[truncated, see local audit_log.jsonl for the full record]"
    )
    assert len(result) < len(payload)


def test_truncate_payload_result_fits_exact_budget():
    # The budget itself (max_bytes - overhead) must never be exceeded,
    # whatever the original payload size - this is what stands between
    # a real send and a repeat of the real EMSGSIZE failure.
    payload = "y" * 50000
    overhead = 200
    max_bytes = 1024
    result = _truncate_payload(payload, overhead, max_bytes)
    assert len(result.encode("utf-8")) <= max_bytes - overhead


def test_truncate_payload_never_exceeds_budget_even_when_marker_does_not_fit():
    # Pathological (overhead alone nearly exhausts max_bytes) but the
    # function's own contract - never exceed budget - must still hold,
    # even when the marker itself doesn't fit. advisor()-caught before
    # merge: the original implementation's max(0, ...) left `keep` at
    # 0 here but still appended the FULL ~60-byte marker, silently
    # exceeding budget=4.
    payload = "z" * 100
    overhead = 1020
    max_bytes = 1024
    result = _truncate_payload(payload, overhead, max_bytes)
    assert len(result.encode("utf-8")) <= max_bytes - overhead


def test_truncate_payload_returns_empty_when_overhead_alone_exceeds_budget():
    payload = "z" * 100
    assert _truncate_payload(payload, overhead=2000, max_bytes=1024) == ""


def test_truncate_payload_keeps_a_detail_field_that_sorts_before_a_huge_devices_field():
    # scripts/audit_log.py serializes with json.dumps(..., sort_keys=True),
    # so a record's fields land in alphabetical order in the payload this
    # function truncates from the front. "detail" (added 2026-11-30 so a
    # large site's completion record still carries its own device-count
    # headline after truncation - see scripts/sync_summary_notify.py) sorts
    # before "devices" (the field truncation historically ate first on a
    # large site) - 'detail' < 'devices' at the third character ('t' < 'v').
    # This is what makes that fix actually survive truncation on the wire,
    # not just in the local, untruncated audit_log.jsonl copy.
    import json

    headline = (
        "Site ashburn-colo: 0 error(s) across 1 device(s), 99 with no push summary."
    )
    record = {
        "action": "sync_completed",
        "detail": headline,
        "devices": {
            f"host{i}": {"errors": 0, "objects": {"vlans": {"added": 1}}}
            for i in range(500)
        },
        "environment": "production",
        "target_host": "ashburn-colo",
        "timestamp": "2026-11-30T07:44:41.000Z",
    }
    payload = json.dumps(record, sort_keys=True)
    result = _truncate_payload(payload, overhead=200, max_bytes=1024)
    assert len(result.encode("utf-8")) <= 1024 - 200
    assert headline in result


def test_truncate_payload_does_not_split_mid_utf8_codepoint(monkeypatch):
    # A multi-byte UTF-8 character landing exactly on the cut boundary
    # must not raise UnicodeDecodeError - errors="ignore" is what this
    # exercises for real, not just in principle.
    payload = "a" * 50 + "é" * 50  # e-acute, 2 bytes each in UTF-8
    result = _truncate_payload(payload, overhead=10, max_bytes=61)
    assert isinstance(result, str)


def test_main_truncates_before_sending_when_message_would_exceed_max_bytes(monkeypatch):
    sent = {}

    def fake_send(host, port, datagram, timeout=2.0):
        sent["datagram"] = datagram

    monkeypatch.setattr(send_syslog, "send", fake_send)
    large_payload = (
        '{"action": "request_posted", "device_added": ["'
        + ("1.2.3.4/32," * 2000)
        + '"]}'
    )
    monkeypatch.setattr(
        "sys.stdin", type("_S", (), {"read": staticmethod(lambda: large_payload)})()
    )

    rc = send_syslog.main(
        [
            "--host",
            "splunk.example.com",
            "--hostname",
            "automation-vm-01",
            "--app-name",
            "aws_prefix_update",
            "--msgid",
            "request_posted",
            "--max-bytes",
            "1024",
        ]
    )

    assert rc == 0
    assert len(sent["datagram"]) <= 1024
    assert b"truncated" in sent["datagram"]


def test_main_does_not_truncate_small_payload(monkeypatch):
    sent = {}

    def fake_send(host, port, datagram, timeout=2.0):
        sent["datagram"] = datagram

    monkeypatch.setattr(send_syslog, "send", fake_send)
    monkeypatch.setattr(
        "sys.stdin", type("_S", (), {"read": staticmethod(lambda: SAMPLE_PAYLOAD)})()
    )

    rc = send_syslog.main(
        [
            "--host",
            "splunk.example.com",
            "--hostname",
            "automation-vm-01",
            "--app-name",
            "aws_prefix_update",
        ]
    )

    assert rc == 0
    assert SAMPLE_PAYLOAD.encode("utf-8") in sent["datagram"]
    assert b"truncated" not in sent["datagram"]
