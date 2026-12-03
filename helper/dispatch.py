"""The fixed verb allowlist (docs/adr/0006 Decision item 5) and the real
logic behind each verb - the part of the root-mediated helper that's
actually worth unit-testing, kept independent of argv parsing (cli.py)
and real subprocess/credential I/O (credential.py, unit_install.py's
systemctl half) so it can be exercised here with tmp_path directories
and a fake Catalyst Center client.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from jobstore import audit_log, claims, store
from schema.models import JobRequest
from scheduling import calendar as sched_calendar
from scheduling import units as sched_units

from helper.cc_client import CatalystCenterAuthRejected, CatalystCenterClient

ALLOWED_VERBS = (
    "list-catalyst-centers",
    "list-templates",
    "preview",
    "arm",
    "stop",
    "fire",
    "status",
)

# ADR-0002's late-start tolerance, applied here at fire time via
# resolve_occurrence. Provisional - ADR-0003's own Consequences flags the
# real sweep cadence/grace-period as still open, pending a real
# executor's typical deploy+poll duration. Revisit then, not guessed
# tighter or looser here without that data.
FIRE_TOLERANCE = timedelta(minutes=5)


class HelperError(ValueError):
    """A rejected verb or argument. cli.py turns this into a clean
    nonzero exit and message - this process runs as root; it must never
    let a bare traceback reach whoever invoked sudo.
    """


@dataclass
class HelperContext:
    """Everything dispatch() needs beyond the verb/args themselves -
    bundled so the function signature doesn't grow one parameter per
    dependency. cli.py builds the real one (real paths, the real
    cc_client once M4 exists); tests build it from tmp_path fixtures and
    a fake cc_client.
    """

    jobs_dir: Path
    audit_log_path: Path
    claims_dir: Path
    units_dir: Path
    helper_path: str
    cc_client: CatalystCenterClient


def dispatch(
    verb: str,
    args: Dict[str, Any],
    *,
    sudo_user: str,
    ctx: HelperContext,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    if verb not in ALLOWED_VERBS:
        raise HelperError(
            f"unknown verb {verb!r} - allowed: {', '.join(ALLOWED_VERBS)}"
        )
    if not sudo_user:
        # ADR-0006 item 7: requester/attribution comes from the invoking
        # OS identity, never free text - an empty value here means
        # something upstream failed to set $SUDO_USER, not "attribute
        # this to nobody."
        raise HelperError("sudo_user is required - refusing to attribute this action")
    return _HANDLERS[verb](args, sudo_user=sudo_user, ctx=ctx, now=now)


def _require_str(args: Dict[str, Any], key: str) -> str:
    value = args.get(key)
    if not isinstance(value, str) or not value:
        raise HelperError(f"{key!r} is required")
    return value


def _handle_arm(
    args: Dict[str, Any], *, sudo_user: str, ctx: HelperContext, now: Optional[datetime]
) -> Dict[str, Any]:
    # ADR-0006 item 7: requester is stamped from sudo_user, never taken
    # from the caller's own payload, even if the payload already has one.
    payload = dict(args)
    payload["requester"] = sudo_user
    try:
        request = JobRequest(**payload)
    except (
        Exception
    ) as exc:  # pydantic ValidationError, or check_arm_constraints' ValueError
        raise HelperError(f"invalid job request: {exc}") from exc

    job_id = sched_units.generate_job_id()
    try:
        store.create_job(ctx.jobs_dir, ctx.audit_log_path, job_id, request, now=now)
    except ValueError as exc:
        raise HelperError(f"invalid job request: {exc}") from exc

    on_calendar = sched_calendar.render_on_calendar(request.recurrence)
    from helper import (
        unit_install,
    )  # local import - keeps dispatch importable with no systemctl on PATH

    unit_install.write_job_units(ctx.units_dir, job_id, on_calendar, ctx.helper_path)
    return {"job_id": job_id, "on_calendar": on_calendar}


def _handle_stop(
    args: Dict[str, Any], *, sudo_user: str, ctx: HelperContext, now: Optional[datetime]
) -> Dict[str, Any]:
    job_id = _require_str(args, "job_id")
    request = store.load_job(ctx.jobs_dir, job_id)
    if request is None:
        raise HelperError(f"no such job: {job_id!r}")
    audit_log.append_event(
        ctx.audit_log_path,
        action=audit_log.ACTION_STOPPED,
        job_id=job_id,
        requester=request.requester,
        stopped_by=sudo_user,
    )
    # Known gap (docs/ROADMAP.md M3 entry): this does not yet call
    # unit_install.disable_job_timer - the timer unit stays enabled.
    # _handle_fire's own job_status check below is today's only backstop
    # against that race, not a substitute for actually disabling it.
    return {"job_id": job_id, "status": "stopped"}


def _handle_fire(
    args: Dict[str, Any], *, sudo_user: str, ctx: HelperContext, now: Optional[datetime]
) -> Dict[str, Any]:
    job_id = _require_str(args, "job_id")
    request = store.load_job(ctx.jobs_dir, job_id)
    if request is None:
        raise HelperError(f"no such job: {job_id!r}")

    status = store.job_status(ctx.audit_log_path, job_id)
    if status != "active":
        # Already stopped/expired - see _handle_stop's own note on why
        # this race is still possible. Deliberately writes no new audit
        # event: nothing actually happened, and "missed" would wrongly
        # imply a legitimate occurrence was skipped.
        return {"job_id": job_id, "status": "skipped", "reason": status}

    moment = now if now is not None else datetime.now(timezone.utc)
    occurrence = sched_calendar.resolve_occurrence(
        request.recurrence, moment, FIRE_TOLERANCE
    )
    if occurrence is None:
        # ADR-0002: not a legitimate occurrence running a little late -
        # refuse and record it, never run anyway.
        audit_log.append_event(
            ctx.audit_log_path,
            action=audit_log.ACTION_MISSED,
            job_id=job_id,
            requester=request.requester,
        )
        return {"job_id": job_id, "status": "missed"}

    occurrence_key = sched_calendar.occurrence_key(occurrence)
    won = claims.claim_occurrence(ctx.claims_dir, job_id, occurrence_key)
    if not won:
        # ADR-0003's "claim, then act": something already claimed this
        # exact occurrence - never fire a second time for the same instant.
        return {"job_id": job_id, "status": "already_claimed"}

    audit_log.append_event(
        ctx.audit_log_path,
        action=audit_log.ACTION_FIRED,
        job_id=job_id,
        requester=request.requester,
        occurrence_time=occurrence_key,
        fired_by=sudo_user,
    )

    try:
        result = ctx.cc_client.deploy(request.catalyst_center, request.template_id)
    except CatalystCenterAuthRejected as exc:
        # ADR-0006 item 8: fail loud, no retry.
        audit_log.append_event(
            ctx.audit_log_path,
            action=audit_log.ACTION_CREDENTIAL_INVALID,
            job_id=job_id,
            requester=request.requester,
            occurrence_time=occurrence_key,
            detail=str(exc),
        )
        return {"job_id": job_id, "status": "credential_invalid"}

    audit_log.append_event(
        ctx.audit_log_path,
        action=audit_log.ACTION_COMPLETED,
        job_id=job_id,
        requester=request.requester,
        occurrence_time=occurrence_key,
        result=result,
    )
    return {"job_id": job_id, "status": "completed", "result": result}


def _handle_list_catalyst_centers(
    args: Dict[str, Any], *, sudo_user: str, ctx: HelperContext, now: Optional[datetime]
) -> Dict[str, Any]:
    return {"catalyst_centers": ctx.cc_client.list_catalyst_centers()}


def _handle_list_templates(
    args: Dict[str, Any], *, sudo_user: str, ctx: HelperContext, now: Optional[datetime]
) -> Dict[str, Any]:
    catalyst_center = _require_str(args, "catalyst_center")
    return {"templates": ctx.cc_client.list_templates(catalyst_center)}


def _handle_preview(
    args: Dict[str, Any], *, sudo_user: str, ctx: HelperContext, now: Optional[datetime]
) -> Dict[str, Any]:
    catalyst_center = _require_str(args, "catalyst_center")
    template_id = _require_str(args, "template_id")
    return ctx.cc_client.preview(catalyst_center, template_id)


def _handle_status(
    args: Dict[str, Any], *, sudo_user: str, ctx: HelperContext, now: Optional[datetime]
) -> Dict[str, Any]:
    job_id = _require_str(args, "job_id")
    deployment_id = _require_str(args, "deployment_id")
    request = store.load_job(ctx.jobs_dir, job_id)
    if request is None:
        raise HelperError(f"no such job: {job_id!r}")
    return ctx.cc_client.status(request.catalyst_center, deployment_id)


_HANDLERS = {
    "arm": _handle_arm,
    "stop": _handle_stop,
    "fire": _handle_fire,
    "list-catalyst-centers": _handle_list_catalyst_centers,
    "list-templates": _handle_list_templates,
    "preview": _handle_preview,
    "status": _handle_status,
}
