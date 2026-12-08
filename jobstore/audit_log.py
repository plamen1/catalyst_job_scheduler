"""The durable, append-only JSONL audit trail (docs/adr/0002/0003/0004/
0006), same structured-record shape every other tool in this program
already writes (automation-design doc 13 - "same structured format
every other audit write in this project uses, not a parallel,
tool-specific shape").

Event vocabulary (the `action` field): `armed` (ADR-0002, job accepted),
`fired` (ADR-0003, claimed and dispatched to Catalyst Center),
`completed` (this module's own addition - `fired` alone can't tell a
crash mid-push apart from success; `completed` carries the per-device
outcome ADR-0003 planned), `missed` (ADR-0002, late-start guard or
sweep), `expired` (ADR-0004, `end_date` passed), `stopped` (ADR-0004's
`stop` command - carries both the job's original `requester` and a
separate `stopped_by`), `rejected` (real as of ADR-0011 - `fire`'s
`TargetResolutionRejected` catch, `guard` naming which one: no tag on
the template, more than one tag, zero online devices under its tag, or
more than one - `cc_client.TargetResolutionRejected`'s own docstring
has the full list; matching house convention, doc 13's `--msgid` is
always the record's own `action`), `credential_invalid` (ADR-0006, a
rejected fire-time auth call), `configuration_error` (ADR-0007, `fire`
found no registry entry for the job's own `catalyst_center` - the
instance was removed/renamed between `arm` and `fire`; same fail-loud,
never-retried discipline as `credential_invalid`, just a config-drift
cause instead of a credential-rotation one), `failed` (ADR-0010's own
catch-all in `_handle_fire` - any OTHER failure reaching the live
Catalyst Center call after `fired` was already written: a bad
credential decrypt, a malformed TLS policy, a connection/timeout error,
an unparseable response, or `deploy()`'s own not-yet-built deploy-POST/
poll step. Distinct from `credential_invalid` (a clean auth rejection),
`configuration_error` (the instance itself vanished), and `rejected`
(a known, anticipated guardrail) - this is "something else went
wrong," never retried either).
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

ACTION_ARMED = "armed"
ACTION_FIRED = "fired"
ACTION_COMPLETED = "completed"
ACTION_MISSED = "missed"
ACTION_EXPIRED = "expired"
ACTION_STOPPED = "stopped"
ACTION_REJECTED = "rejected"
ACTION_CREDENTIAL_INVALID = "credential_invalid"
ACTION_CONFIGURATION_ERROR = "configuration_error"
ACTION_FAILED = "failed"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def append_event(
    audit_log_path: Path,
    *,
    action: str,
    job_id: str,
    requester: str,
    timestamp: Optional[str] = None,
    **extra: Any,
) -> str:
    """Append one audit record; returns the EXACT serialized line
    written. The future syslog forwarder (M5) must forward these exact
    bytes rather than re-serializing - doc 13.5's own "read back the
    line just written" rule, applied here so the local file and the
    Splunk copy can never independently drift.

    `action`/`job_id`/`requester` are required, not just convention:
    doc 13's `--msgid` is always the record's own `action`, and the
    tool owner's own requirement (2026-12-03) is real per-human
    attribution on every notification - making both structurally
    mandatory here keeps that true by construction.
    """
    if not action or not job_id or not requester:
        raise ValueError("audit event requires non-empty action, job_id, and requester")
    record: Dict[str, Any] = {
        "timestamp": timestamp or _utc_now_iso(),
        "action": action,
        "job_id": job_id,
        "requester": requester,
    }
    record.update(extra)
    line = json.dumps(record)

    audit_log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(audit_log_path, "a", encoding="utf-8") as handle:
        handle.write(line + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    return line


def iter_events(audit_log_path: Path) -> Iterator[Dict[str, Any]]:
    """Yield every well-formed record, in file order. A malformed line
    is skipped, not raised on - one corrupted line (e.g. a crash
    mid-write) must not make every other record unreadable. Mirrors
    netauto/audit_log.py's own tolerant-reader convention for the same
    class of file, in a different project.
    """
    if not audit_log_path.is_file():
        return
    with open(audit_log_path, "r", encoding="utf-8") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict):
                yield record


def events_for_job(audit_log_path: Path, job_id: str) -> List[Dict[str, Any]]:
    return [
        event for event in iter_events(audit_log_path) if event.get("job_id") == job_id
    ]


def has_event(
    audit_log_path: Path,
    job_id: str,
    action: str,
    occurrence_time: Optional[str] = None,
) -> bool:
    """Read-side convenience for display/tests - NOT the duplicate-call
    guard itself. A read-then-decide check here would race; that guard
    is `jobstore.claims.claim_occurrence`'s atomic marker file.
    """
    for event in events_for_job(audit_log_path, job_id):
        if event.get("action") != action:
            continue
        if (
            occurrence_time is not None
            and event.get("occurrence_time") != occurrence_time
        ):
            continue
        return True
    return False
