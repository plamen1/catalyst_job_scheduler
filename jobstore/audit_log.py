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
import subprocess  # nosec
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Set, Tuple

# jobstore/ sits one level under the repo root, same as scripts/ -
# docs/adr/0015 vendors send_syslog.py from doc 13 rather than
# re-deriving it (same file aws_prefix_update/obj_fw_block/netbox each
# already vendor, copied as-is per that file's own provenance note).
_SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
_SYSLOG_APP_NAME = "catalyst_job_scheduler"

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
    forward_to_syslog(line, action)
    return line


_SYSLOG_CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "syslog.json"
_SYSLOG_PLACEHOLDER = "CHANGE-ME"


def _resolve_syslog_settings() -> Optional[Tuple[str, str, str]]:
    """(host, port, reporting_host), or `None` if forwarding isn't
    configured yet. `SYSLOG_HOST`/`SYSLOG_PORT`/`REPORTING_HOST` env
    vars win when BOTH `SYSLOG_HOST` and `REPORTING_HOST` are set -
    the override every test in this file uses, and a quick escape
    hatch for an ad-hoc run without touching the committed file.
    Otherwise falls back to the plain, committed `config/syslog.json`
    (docs/adr/0016) - non-secret, same `config/`-not-`authentication/`
    treatment `config/tls_policy.json` already gets. Leftover
    `CHANGE-ME` placeholders in that file count as "not configured
    yet," same as the file not existing at all.
    """
    host = os.environ.get("SYSLOG_HOST")
    reporting_host = os.environ.get("REPORTING_HOST")
    if host or reporting_host:
        if not host or not reporting_host:
            return None
        return host, os.environ.get("SYSLOG_PORT", "514"), reporting_host

    if not _SYSLOG_CONFIG_PATH.is_file():
        return None
    try:
        data = json.loads(_SYSLOG_CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    host = data.get("syslog_host")
    reporting_host = data.get("reporting_host")
    if (
        not isinstance(host, str)
        or not host
        or host == _SYSLOG_PLACEHOLDER
        or not isinstance(reporting_host, str)
        or not reporting_host
        or reporting_host == _SYSLOG_PLACEHOLDER
    ):
        return None
    return host, str(data.get("syslog_port", 514)), reporting_host


def forward_to_syslog(line: str, action: str) -> None:
    """Best-effort secondary copy of the EXACT line `append_event` just
    wrote (docs/adr/0015/0016) - never re-serialized, per this
    function's own docstring commitment above. Silently a no-op until
    `_resolve_syslog_settings` above finds something configured (no
    deployment has configured this yet); a forwarding failure is
    logged to stderr and otherwise swallowed, never allowed to fail
    the caller's own run - the local file above is already the
    authoritative record regardless of whether this secondary copy
    ever arrives. This tool has no per-device `target_host` concept (a
    job names a `catalyst_center`/template, never a single managed
    switch), so every message's STRUCTURED-DATA is doc 13's own
    nilvalue.
    """
    settings = _resolve_syslog_settings()
    if settings is None:
        return
    host, port, reporting_host = settings
    try:
        subprocess.run(  # nosec
            [
                sys.executable,
                str(_SCRIPTS_DIR / "send_syslog.py"),
                "--host",
                host,
                "--port",
                port,
                "--hostname",
                reporting_host,
                "--app-name",
                _SYSLOG_APP_NAME,
                "--msgid",
                action,
            ],
            input=line,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        print(
            f"audit_log: syslog forwarding failed (non-fatal): {exc}", file=sys.stderr
        )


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


def occurrence_times_with_outcome(audit_log_path: Path, job_id: str) -> Set[str]:
    """Every `occurrence_time` already recorded for this job, whichever
    action wrote it - `fired`/`completed`/`configuration_error`/
    `credential_invalid`/`rejected`/`failed`, or the missed-job sweep's
    own keyed `missed` write (`docs/adr/0015`). An occurrence whose key
    appears here has already been handled; `helper/dispatch.py`'s
    `_handle_sweep` never alerts on it twice.

    The late-start guard's own reactive `missed` write
    (`docs/adr/0002`, `helper/dispatch.py`'s `_handle_fire`) carries no
    `occurrence_time` at all and deliberately never appears here - see
    ADR-0015 Decision item 4 for why that's by design, not a gap: the
    sweep is the only thing that ever sends a Webex alert, and adding a
    key to the guard's own write would make the sweep treat that
    occurrence as already resolved and skip alerting on it entirely.
    """
    return {
        event["occurrence_time"]
        for event in events_for_job(audit_log_path, job_id)
        if isinstance(event.get("occurrence_time"), str)
    }
