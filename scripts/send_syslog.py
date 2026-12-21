#!/usr/bin/env python3
"""Forward one audit record to a centralized syslog collector (Splunk),
RFC 5424 format, over UDP. Standalone stdlib-only script (no ansible-core
import), invoked via ansible.builtin.command with the JSON payload piped
in on stdin - not passed as a CLI arg, to avoid shell-quoting risk with
a payload that can contain quotes/newlines (justification text, etc.).

Copied largely as-is from netbox/scripts/send_syslog.py (2026-12-21,
docs/adr/0015 - this project's first adoption of doc 13) -
automation-design's fleet-wide audit-logging schema (docs/13-syslog-
audit-forwarding.md) is meant to be applied consistently across every
project, not re-derived per repo. Only this docstring's provenance note
was adapted; format_rfc5424()/build_datagram()/send()/main() are
unchanged. Invoked here from jobstore/audit_log.py's
forward_to_syslog() directly (not via an Ansible task - this tool has
been Ansible-free since M7, ADR-0003/0006), with the EXACT line
append_event() already wrote piped in on stdin verbatim, never
re-serialized (that function's own docstring commitment).

HOSTNAME vs. target_host, explicitly not the same thing (the same
real-usage correction obj_fw_block's own history records - see that
repo's docs/ROADMAP.md "Fleet-wide centralized audit logging" entry):
RFC 5424's HOSTNAME field identifies who is *sending* the message - the
automation VM - not what the message is about. Splunk should always see
every message as coming from one consistent reporting host, with which
cloud router the record actually concerns carried as its own field
(STRUCTURED-DATA's target_host param) - the same way any fleet-
monitoring tool reports "from the collector, about the target," not one
syslog HOSTNAME per managed device. `--hostname` is the reporting host
(the automation VM, `reporting_host` in group_vars - not auto-detected,
since delegate_to: localhost doesn't gather controller facts by default
and this project would rather have it explicit than guessed);
`--target-host` is the device the task actually ran against
(`inventory_hostname`).

UDP, fire-and-forget on purpose, same reasoning as obj_fw_block: the
local audit_log.jsonl file this repo already writes on every run
(success, no-op, guard-rejected, or request_posted) stays the
authoritative, always-written record regardless of what happens on the
wire - this is a best-effort secondary copy for centralized search, not
the sole record.

Message-size capping (2026-10-05, real-usage-caught): a real send
against a real network path failed outright with
`[Errno 90] Message too long` forwarding a `request_posted` record -
that record deliberately carries the FULL, uncapped added/removed
prefix list (request_binding.py needs the complete diff later, unlike
the Webex message, which is capped via format_prefix_summary), and a
large real diff's JSON serialization is easily tens of kilobytes,
far past what a real UDP path actually carries (loopback testing never
would have caught this - it tolerates much larger datagrams than a
real network path does). RFC 5424 SS6.1 only guarantees RECEIVERS
support messages of >=2048 octets - a receiver-capability floor, not a
sender-side network-path guarantee, and it does nothing once the OS
itself refuses to put an oversized datagram on the wire at all.
main() now truncates the payload (never the header/structured-data)
so the full message fits within MAX_MESSAGE_BYTES before ever calling
send() - see _truncate_payload()'s own docstring. A truncated, clearly
-marked record reaching Splunk beats the record silently never
arriving at all; the local audit_log.jsonl file stays the complete,
untruncated, authoritative copy regardless (this is only ever the
best-effort secondary copy degrading further under its own
"best-effort" banner, never silently losing the record outright).

format_rfc5424()/build_datagram()/_truncate_payload() are pure
functions, unit-tested directly (tests/test_send_syslog.py) without
opening a real socket - same pytest-tier pattern as every
filter_plugins/*.py in this repo.
"""

from __future__ import annotations

import argparse
import socket
import sys
from datetime import datetime, timezone

NILVALUE = "-"
# Conservative default, not a measured value for any specific network -
# comfortably under standard Ethernet's 1500-byte MTU (1472 usable after
# IP/UDP headers) with margin for real-world VPN/tunnel overhead that
# can shrink the effective path MTU well below that. Override via
# --max-bytes for a deployment with a known-safe different path MTU.
MAX_MESSAGE_BYTES = 1024


def _escape_sd_value(value: str) -> str:
    """RFC 5424 §6.3.3: a PARAM-VALUE must have '\\', '"', and ']'
    backslash-escaped. Today's inputs (device hostnames) never contain
    these, but a formatter that only works by accident on today's inputs
    is exactly the class of bug this schema keeps finding the hard way -
    escape properly regardless.
    """
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("]", "\\]")


def format_rfc5424(
    payload: str,
    hostname: str,
    app_name: str,
    target_host: str | None = None,
    msgid: str = NILVALUE,
    facility: int = 16,  # local0 - "locally defined" per RFC 5424 §6.2.1, no
    # single standard facility fits "this application's own audit trail"
    # better than that catch-all
    severity: int = 6,  # informational - these are audit records, not
    # device-health signals; a rejected/guard-blocked run still isn't an
    # error in the syslog sense (nothing broke), just a policy decision,
    # so severity doesn't change 6->rejected vs 6->success
    timestamp: str | None = None,
) -> str:
    """Build one RFC 5424 syslog message: <PRI>VERSION TIMESTAMP HOSTNAME
    APP-NAME PROCID MSGID STRUCTURED-DATA MSG.

    `hostname` is the reporting host (the automation VM sending this
    message) - see the module docstring for why that's deliberately not
    the same thing as `target_host` (the device the record is about),
    which is carried in STRUCTURED-DATA instead, not the HOSTNAME field.

    `payload` is the exact JSON string this repo's own audit_log.jsonl
    line already contains - the syslog copy and the local file carry
    identical content, not two independently-maintained shapes.
    """
    pri = facility * 8 + severity
    ts = (
        timestamp
        or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    )
    procid = NILVALUE
    if target_host:
        # SD-ID "audit@32473" - 32473 is RFC 5424 §7.2.2's own example
        # Private Enterprise Number, reused here (as its own examples
        # anticipate) rather than registering a real one for one custom
        # field - Splunk and every other RFC-5424-aware collector parses
        # this shape regardless of whose PEN it is.
        structured_data = f'[audit@32473 target_host="{_escape_sd_value(target_host)}"]'
    else:
        structured_data = NILVALUE
    header = f"<{pri}>1 {ts} {hostname} {app_name} {procid} {msgid} {structured_data}"
    return f"{header} {payload}"


def build_datagram(message: str) -> bytes:
    """UDP syslog is one message per datagram - no RFC 6587 TCP framing
    needed, unlike a stream transport. UTF-8 per RFC 5424's own BOM-
    prefixed-UTF-8 recommendation for the MSG part; kept simple (no BOM)
    since the collector (Splunk) doesn't require it.
    """
    return message.encode("utf-8")


def send(host: str, port: int, datagram: bytes, timeout: float = 2.0) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(timeout)
        sock.sendto(datagram, (host, port))


def _truncate_payload(payload: str, overhead: int, max_bytes: int) -> str:
    """Shrink `payload` (the audit record's own JSON string) so a
    rebuilt RFC 5424 message - this much payload plus `overhead` bytes
    of header/structured-data - fits within `max_bytes` total, instead
    of failing outright with EMSGSIZE once handed to a real socket. See
    the module docstring's "Message-size capping" section for the real
    send this was found from.

    Returns `payload` unchanged if it already fits - this is a no-op
    for the overwhelming majority of records (most audit entries are
    small; only a handful of fields, like request_posted's uncapped
    added/removed lists, can ever grow large enough to matter).

    The result is deliberately NOT guaranteed to still be valid JSON -
    a byte-level cut has no way to respect JSON's own token boundaries
    without this script knowing the payload's field names (which would
    make it project-specific, defeating the whole "copy as-is across
    every project" point of this schema - see automation-design's
    docs/13-syslog-audit-forwarding.md). Splunk's own ingestion treats
    the MSG field as text regardless of whether it happens to parse as
    JSON, and the trailing marker makes "this copy is incomplete"
    obvious to a human reading it either way - the local
    audit_log.jsonl file is the one place a full, always-valid record
    is guaranteed to exist.
    """
    budget = max_bytes - overhead
    payload_bytes = payload.encode("utf-8")
    if len(payload_bytes) <= budget:
        return payload
    if budget <= 0:
        # overhead alone already meets or exceeds max_bytes - nothing
        # fits, not even a marker. Only reachable with a misconfigured
        # --max-bytes set unrealistically close to the header's own
        # size; a real header+structured-data is ~150-250 bytes, far
        # under any sane --max-bytes value.
        return ""
    marker = "...[truncated, see local audit_log.jsonl for the full record]"
    marker_bytes = marker.encode("utf-8")
    if len(marker_bytes) >= budget:
        # budget can't even fit the marker alone - shrink the marker
        # itself rather than return something that still exceeds
        # budget (advisor()-caught before this ever hit a real send:
        # the earlier max(0, budget - len(marker_bytes)) left `keep` at
        # 0 here but still appended the FULL marker, silently violating
        # the "never exceed budget" contract this function exists for).
        return marker_bytes[:budget].decode("utf-8", errors="ignore")
    keep = budget - len(marker_bytes)
    # errors="ignore": a byte-level cut can land mid-UTF-8-codepoint;
    # drop a partial trailing codepoint rather than raising.
    return payload_bytes[:keep].decode("utf-8", errors="ignore") + marker


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True)
    parser.add_argument("--port", type=int, default=514)
    parser.add_argument(
        "--hostname",
        required=True,
        help=(
            "RFC 5424 HOSTNAME field - the reporting host (the automation "
            "VM), never the target device"
        ),
    )
    parser.add_argument(
        "--target-host",
        default=None,
        help="The device this record is actually about - carried in STRUCTURED-DATA, not HOSTNAME",
    )
    parser.add_argument(
        "--app-name",
        required=True,
        help="RFC 5424 APP-NAME field - the fixed per-project identifier",
    )
    parser.add_argument(
        "--msgid",
        default=NILVALUE,
        help="RFC 5424 MSGID field - e.g. the audit record's action",
    )
    parser.add_argument(
        "--max-bytes",
        type=int,
        default=MAX_MESSAGE_BYTES,
        help=(
            "cap the full message (header + payload) to this many bytes, "
            "truncating the payload if needed, rather than risk EMSGSIZE "
            "on a real network path (default: %(default)s)"
        ),
    )
    args = parser.parse_args(argv)

    payload = sys.stdin.read().strip()
    if not payload:
        print("send_syslog: empty payload on stdin, nothing to send", file=sys.stderr)
        return 1

    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    message = format_rfc5424(
        payload,
        args.hostname,
        args.app_name,
        args.target_host,
        args.msgid,
        timestamp=ts,
    )
    datagram = build_datagram(message)
    if len(datagram) > args.max_bytes:
        # Same timestamp on the rebuild (captured once, above) - a
        # truncated-and-resent message still reports the same moment
        # the original attempt would have, not a few milliseconds later.
        #
        # This subtraction is only correct because format_rfc5424
        # appends `payload` to the header verbatim, as "{header} {payload}"
        # - one separating space, no escaping/transformation of payload
        # itself. If format_rfc5424 ever changes that (e.g. starts
        # escaping payload content), this needs to change alongside it -
        # it is not deriving the header's length any other way.
        overhead = len(datagram) - len(payload.encode("utf-8"))
        payload = _truncate_payload(payload, overhead, args.max_bytes)
        message = format_rfc5424(
            payload,
            args.hostname,
            args.app_name,
            args.target_host,
            args.msgid,
            timestamp=ts,
        )
        datagram = build_datagram(message)
    try:
        send(args.host, args.port, datagram)
    except OSError as exc:
        # A Splunk/network outage must not fail a change that already
        # succeeded, or fail the (already-written) local audit log -
        # the calling Ansible task is expected to ignore_errors on this,
        # same as the existing Webex-notify tasks' outage handling.
        print(
            f"send_syslog: failed to send to {args.host}:{args.port}: {exc}",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
