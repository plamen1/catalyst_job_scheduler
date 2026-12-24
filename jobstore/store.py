"""One immutable definition file per job - a `JobRequest` serialized to
disk once, at arm time, never mutated afterward. Status (`active`/
`stopped`/`expired`) is DERIVED from the audit log (`audit_log.py`),
not tracked as a second, independently-writable field here - a status
field living in two places is exactly the kind of "two writers
disagree" bug this avoids by construction.
"""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from jobstore import audit_log
from schema.models import JobRequest, check_arm_constraints

_TERMINAL_ACTIONS = (audit_log.ACTION_STOPPED, audit_log.ACTION_EXPIRED)


def _job_path(jobs_dir: Path, job_id: str) -> Path:
    return jobs_dir / f"{job_id}.json"


def create_job(
    jobs_dir: Path,
    audit_log_path: Path,
    job_id: str,
    request: JobRequest,
    *,
    now: Optional[datetime] = None,
) -> None:
    """Validate arm-time constraints, persist the job definition, then
    write its `armed` audit event - in that order, so a rejected arm
    never reaches disk, and an `armed` event is never written for a job
    that wasn't actually persisted.
    """
    check_arm_constraints(request.recurrence, now=now)

    path = _job_path(jobs_dir, job_id)
    if path.exists():
        raise FileExistsError(f"job id {job_id!r} already exists")

    jobs_dir.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".json.tmp")
    tmp_path.write_text(request.model_dump_json(), encoding="utf-8")
    os.replace(tmp_path, path)  # atomic on both POSIX and Windows

    audit_log.append_event(
        audit_log_path,
        action=audit_log.ACTION_ARMED,
        job_id=job_id,
        requester=request.requester,
        catalyst_center=request.catalyst_center,
        template_id=request.template_id,
        justification=request.justification,
        who=request.who,
        # automation-design doc 17/ADR-0007 - the device/name `arm`
        # already resolved via the template's tag (docs/adr/0011),
        # carried into the request before this call so it's in both
        # the stored job file and this audit record, not just one.
        resolved_device=request.resolved_device,
        template_name=request.template_name,
    )


def load_job(jobs_dir: Path, job_id: str) -> Optional[JobRequest]:
    """Deserializes unconditionally - deliberately does NOT re-run
    arm-time constraints (schema/models.py's check_arm_constraints is
    only ever called from create_job above). A stored job's start_date
    may have already started, or its end_date may have already elapsed
    (that is what "it started"/"it ended" means) - re-checking either
    against the current wall clock here would make a perfectly normal
    stored job fail to load.
    """
    path = _job_path(jobs_dir, job_id)
    if not path.is_file():
        return None
    return JobRequest.model_validate_json(path.read_text(encoding="utf-8"))


def load_all_job_ids(jobs_dir: Path) -> List[str]:
    if not jobs_dir.is_dir():
        return []
    return sorted(path.stem for path in jobs_dir.glob("*.json"))


def job_status(audit_log_path: Path, job_id: str) -> str:
    """'active', 'stopped', or 'expired' - derived from this job's own
    audit events, last terminal event wins (the file is append-only, so
    "last" means "most recent" - same convention netauto/audit_log.py
    already uses for "last real entry" against a different project's
    file).
    """
    status = "active"
    for event in audit_log.events_for_job(audit_log_path, job_id):
        action = event.get("action")
        if action in _TERMINAL_ACTIONS:
            status = action
    return status
