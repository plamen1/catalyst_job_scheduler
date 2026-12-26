"""The fixed verb allowlist (docs/adr/0006 Decision item 5) and the real
logic behind each verb - the part of this tool's helper that's
actually worth unit-testing, kept independent of argv parsing (cli.py)
and real subprocess/credential I/O (vault_credential.py, netbox_registry.py,
unit_install.py's systemctl half) so it can be exercised here with
tmp_path directories and a fake Catalyst Center client.

Every verb that touches a `catalyst_center` resolves it against
`cc_registry.py`'s own registry (docs/adr/0007) before it reaches the
real `cc_client` (M4) - `arm` at creation time, the rest right before
use.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, cast

import requests

from jobstore import audit_log, claims, store, watermark
from schema.models import JobRequest, validate_who
from scheduling import calendar as sched_calendar
from scheduling import units as sched_units

from helper import (
    cc_registry,
    netbox_registry,
    tls_policy,
    vault_credential,
    webex_notify,
)
from helper.cc_client import (
    CatalystCenterAuthRejected,
    CatalystCenterClient,
    CatalystCenterError,
    TargetResolutionRejected,
)
from helper.cc_registry import CatalystCenterInstance
from helper.vault_credential import CredentialDecryptError
from helper.webex_notify import WebexNotifyError

ALLOWED_VERBS = (
    "list-catalyst-centers",
    "list-templates",
    "list-jobs",
    "preview",
    "arm",
    "stop",
    "fire",
    "status",
    "refresh-registry",
    "sweep",
)

# ADR-0002's late-start tolerance, applied here at fire time via
# resolve_occurrence.
FIRE_TOLERANCE = timedelta(minutes=5)

# docs/adr/0015 - the missed-job sweep's own grace period: an expected
# occurrence isn't treated as missed until this long past it, derived
# from FIRE_TOLERANCE above (not guessed) - an occurrence can
# legitimately still fire up to FIRE_TOLERANCE late, so the sweep must
# wait at least that long, plus a buffer for the sweep's own 5-minute
# cadence (deploy/systemd/catalyst-job-missed-sweep.timer) to actually
# observe the outcome before alerting on it.
SWEEP_GRACE_PERIOD = FIRE_TOLERANCE + timedelta(minutes=5)

# docs/adr/0013 - polling cadence/budget for a deploy to reach a
# terminal state. The one real deploy this is built from completed in
# 4 seconds; these defaults (60s total budget) are untested against a
# genuinely slow or hung one - revisit once real timing data from more
# than one real deploy exists, not guessed tighter or looser here.
DEPLOY_POLL_INTERVAL_SECONDS = 2.0
DEPLOY_POLL_MAX_ATTEMPTS = 30
# Only these two are confirmed-real terminal values (2026-12-09
# Postman testing only ever saw "SUCCESS") - anything else, including
# an unrecognized string, is treated as still in progress and polled
# again rather than guessed in either direction. If the attempt budget
# runs out before either appears, _poll_deployment_status returns
# whatever the last observed status was, unresolved - _handle_fire
# treats that the same as an explicit "FAILURE" (fails loud, never
# silently "completed").
_DEPLOY_TERMINAL_STATUSES = frozenset({"SUCCESS", "FAILURE"})


def _poll_deployment_status(
    cc_client: CatalystCenterClient,
    instance: CatalystCenterInstance,
    deployment_id: str,
) -> Dict[str, Any]:
    """Standing requirement (docs/ROADMAP.md, tool-owner-stated
    2026-12-08): `fire` must never write `completed` off the strength
    of a successful deploy POST alone - it has to poll the deploy
    status endpoint to an actual terminal state. This is that poll;
    `_handle_fire` is the only caller.
    """
    status: Dict[str, Any] = {}
    for _ in range(DEPLOY_POLL_MAX_ATTEMPTS):
        status = cc_client.status(instance, deployment_id)
        if status.get("status") in _DEPLOY_TERMINAL_STATUSES:
            return status
        time.sleep(DEPLOY_POLL_INTERVAL_SECONDS)
    return status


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
    # docs/adr/0007 - the non-secret Catalyst Center instance registry,
    # loaded once per invocation (cli.py's build_context). Empty for
    # verbs that never touch a catalyst_center at all ("stop").
    registry: Dict[str, CatalystCenterInstance]
    # docs/adr/0009 - where `registry` was loaded from, so
    # `refresh-registry` knows where to write the updated file back to.
    # Only `refresh-registry` reads this; every other verb ignores it.
    registry_path: Path
    # docs/adr/0009 - `refresh-registry` only. None for every other
    # verb (never touched), and for `refresh-registry` itself in any
    # deployment that hasn't set these up yet - checked explicitly in
    # `_handle_refresh_registry`, not defaulted to a guessed path here.
    netbox_inventory_path: Optional[Path] = None
    netbox_auth_path: Optional[Path] = None
    ansible_collections_path: Optional[Path] = None
    ansible_inventory_bin: str = "ansible-inventory"
    # This tool's own dedicated vault-pass, a randomly-generated key
    # unique to this tool (docs/adr/0012, superseding ADR-0008's
    # "join the shared vault-readers group" design) - decrypts BOTH
    # authentication/netbox_auth.yml (docs/adr/0009) and
    # config/catalyst_center_credentials.yml (docs/adr/0008); one
    # field, not two, since it's the same file either way.
    # `refresh-registry` passes it to `netbox_registry.py`;
    # `list-templates`/`preview`/`fire`/`status` pass it on, lazily,
    # through `cc_client.RequestsCatalystCenterClient`.
    vault_pass_path: Optional[Path] = None
    # docs/adr/0008/M4 - `cc_client.py`'s own two inputs, read lazily
    # inside each CC-calling method, never eagerly here - a verb that
    # never actually calls Catalyst Center (`arm`/`stop`/
    # `refresh-registry`) never touches either file, with no verb-
    # gating needed to keep that true.
    cc_credentials_path: Optional[Path] = None
    tls_policy_path: Optional[Path] = None
    ansible_vault_bin: str = "ansible-vault"
    # docs/adr/0015 - "sweep" only; None for every other verb, same
    # lazy/verb-gated shape as cc_credentials_path above. The watermark
    # lives in var/ (already shared/persisted across releases, doc 11
    # §11.4's Capistrano-style "shared directories" pattern) next to
    # jobs/claims/audit_log.jsonl - not a new persistence mechanism.
    webex_notify_path: Optional[Path] = None
    # docs/adr/0016 - the NOT-secret counterpart to webex_notify_path
    # above: config/webex_notify.yml's plain webex_room_id, read via
    # helper/webex_notify.py's own load_room_id, never through
    # vault_credential.py at all.
    webex_room_config_path: Optional[Path] = None
    sweep_watermark_path: Optional[Path] = None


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


def _resolve_instance(
    ctx: HelperContext, catalyst_center: str
) -> CatalystCenterInstance:
    """Shared registry lookup for every call site where failing loudly
    and aborting outright (no partial audit write yet) is the right
    response - `arm`/`list-templates`/`preview`/`status`. `fire` does
    NOT use this: by the time it needs the instance, `fired` has already
    been written, so it catches `cc_registry.RegistryError` itself and
    records `configuration_error` instead of letting this escape as a
    bare `HelperError` with no closing event (docs/adr/0007).
    """
    try:
        return cc_registry.resolve_instance(ctx.registry, catalyst_center)
    except cc_registry.RegistryError as exc:
        raise HelperError(str(exc)) from exc


# Every failure mode a live Catalyst Center call can raise, for the
# THREE verbs that aren't job-scoped audit events (`list-templates`/
# `preview`/`status`) - `fire` handles these itself, separately, since
# it needs a closing audit event instead of a clean exit code.
_CC_CLIENT_ERRORS = (
    CatalystCenterError,
    vault_credential.CredentialDecryptError,
    tls_policy.TlsPolicyError,
    requests.RequestException,
)


def _call_cc_client(verb: str, fn: Any, *args: Any) -> Any:
    """Wraps a `ctx.cc_client` call for the non-`fire` verbs - turns
    every real-world failure (bad credential, bad TLS policy file,
    connection/timeout error, a rejected auth call) into a clean
    `HelperError` instead of a bare traceback reaching whoever invoked
    this. `CatalystCenterAuthRejected` is a `CatalystCenterError`
    subclass, so it's covered here too - there is no job-scoped
    `credential_invalid` audit event to write for an ad-hoc
    `list-templates`/`preview`/`status` call, only `fire`'s own.
    """
    try:
        return fn(*args)
    except _CC_CLIENT_ERRORS as exc:
        raise HelperError(f"{verb} failed: {exc}") from exc


def _notify_webex(
    ctx: HelperContext, action: str, send: Callable[[str, str], None]
) -> Optional[str]:
    """docs/adr/0018 - best-effort Webex notification shared by
    `arm`/`stop`/`fire`'s own terminal outcomes. Silently a no-op (not
    an error) when Webex isn't configured at all (`vault_pass_path`/
    `webex_notify_path`/`webex_room_config_path` unset) - unlike
    `_handle_sweep`, which hard-requires it (ADR-0015, that verb has no
    other job), these three verbs' own real job (creating/stopping/
    firing a job) must never be blocked by a notification channel
    that was never set up. Returns an error string, never raises - the
    caller surfaces it in its own return dict (`notify_error`) rather
    than failing the action itself, mirroring `_handle_sweep`'s own
    `errors` list (never retried, never allowed to mask the real
    audit write that already happened).
    """
    if (
        ctx.vault_pass_path is None
        or ctx.webex_notify_path is None
        or ctx.webex_room_config_path is None
    ):
        return None
    try:
        notify_actions = webex_notify.load_notify_actions(ctx.webex_room_config_path)
        if action not in notify_actions:
            return None
        bot_token = vault_credential.decrypt_webex_credential(
            ctx.vault_pass_path,
            ctx.webex_notify_path,
            ansible_vault_bin=ctx.ansible_vault_bin,
        )
        room_id = webex_notify.load_room_id(ctx.webex_room_config_path)
        send(bot_token, room_id)
        return None
    except (CredentialDecryptError, WebexNotifyError) as exc:
        return str(exc)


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

    # docs/adr/0007 - reject an unknown catalyst_center at arm time, not
    # only when the job finally fires. No side effect yet (no job
    # created, no audit event) if this rejects.
    instance = _resolve_instance(ctx, request.catalyst_center)

    # docs/adr/0011 - reject at arm time if the chosen template can't
    # resolve to exactly one online device (no tag, more than one tag,
    # zero or more than one online device under its tag) - the same
    # live call `fire` will make later, run here too so a misconfigured
    # template/tag is caught immediately, not discovered at the job's
    # first scheduled occurrence. This is a NEW dependency: arm now
    # needs Catalyst Center reachable to create a job at all, which it
    # never did before - deliberate, not an accident.
    target = _call_cc_client(
        "arm", ctx.cc_client.resolve_target_device, instance, request.template_id
    )
    # automation-design doc 17/ADR-0007 - capture what was just
    # resolved instead of discarding it (previously this call's return
    # value was thrown away entirely). `hostname` is the human-facing
    # device identity; `instanceUuid` is the fallback for the rare case
    # a real device entry somehow has no hostname.
    resolved_device = target.device.get("hostname") or target.device.get("instanceUuid")
    request = request.model_copy(
        update={
            "resolved_device": resolved_device,
            "template_name": target.template_name,
        }
    )

    job_id = sched_units.generate_job_id()
    try:
        store.create_job(ctx.jobs_dir, ctx.audit_log_path, job_id, request, now=now)
    except ValueError as exc:
        raise HelperError(f"invalid job request: {exc}") from exc

    on_calendar = sched_calendar.render_on_calendar(request.recurrence)
    human_schedule = sched_calendar.describe_recurrence(request.recurrence)
    from helper import (
        unit_install,
    )  # local import - keeps dispatch importable with no systemctl on PATH

    unit_install.write_job_units(ctx.units_dir, job_id, on_calendar, ctx.helper_path)
    # Real-usage-caught gap (2026-12-24, tool owner directly: "tested
    # arm which apparently work but did not execute against the target
    # device"): writing the unit files alone does not make systemd act
    # on them - `enable_job_timer` (daemon-reload, then `enable --now`)
    # already existed for exactly this, but nothing ever called it, so
    # every armed job's timer sat on disk `disabled`/`Trigger: n/a`
    # forever (confirmed on the real host: `systemctl status` on a
    # freshly-armed job's own `.timer` unit).
    try:
        unit_install.enable_job_timer(job_id)
    except unit_install.SystemctlError as exc:
        raise HelperError(
            f"arm succeeded but could not enable the timer: {exc}"
        ) from exc

    # docs/adr/0018 - only after the timer is actually live, same
    # "don't notify on a half-finished arm" reasoning as the systemctl
    # call right above.
    notify_error = _notify_webex(
        ctx,
        audit_log.ACTION_ARMED,
        lambda bot_token, room_id: webex_notify.send_armed_alert(
            bot_token,
            room_id,
            job_id=job_id,
            requester=request.requester,
            who=request.who,
            catalyst_center=request.catalyst_center,
            template_id=request.template_id,
            template_name=request.template_name,
            resolved_device=request.resolved_device,
            schedule=human_schedule,
            justification=request.justification,
        ),
    )
    result: Dict[str, Any] = {
        "job_id": job_id,
        "on_calendar": on_calendar,
        "who": request.who,
        "resolved_device": request.resolved_device,
        "template_name": request.template_name,
    }
    if notify_error:
        result["notify_error"] = notify_error
    return result


def _handle_stop(
    args: Dict[str, Any], *, sudo_user: str, ctx: HelperContext, now: Optional[datetime]
) -> Dict[str, Any]:
    job_id = _require_str(args, "job_id")
    # docs/adr/0018 - who issued THIS stop (never the job's own arm-time
    # `who`/`requester` - a different human may stop a job than armed
    # it). Optional/payload-asserted, same trust model as `JobRequest`'s
    # own `who` field - validated with the exact same username-shape
    # rule, reused rather than re-derived, since it never passes
    # through JobRequest itself (stop's own wire shape is positional,
    # not the --request JSON form, see helper/cli.py's parse_argv).
    stop_who = args.get("who")
    if stop_who is not None:
        if not isinstance(stop_who, str):
            raise HelperError("who must be a string when provided")
        try:
            validate_who(stop_who)
        except ValueError as exc:
            raise HelperError(f"invalid who: {exc}") from exc
    request = store.load_job(ctx.jobs_dir, job_id)
    if request is None:
        raise HelperError(f"no such job: {job_id!r}")
    audit_log.append_event(
        ctx.audit_log_path,
        action=audit_log.ACTION_STOPPED,
        job_id=job_id,
        requester=request.requester,
        stopped_by=sudo_user,
        who=stop_who,
        # automation-design doc 17/ADR-0007 - the job's own arm-time
        # snapshot, not a fresh Catalyst Center call (stop never needs
        # one); consistent with how `who`/`catalyst_center`/`template_id`
        # already describe this job as of when it was armed.
        resolved_device=request.resolved_device,
        template_name=request.template_name,
    )
    from helper import (
        unit_install,
    )  # local import - keeps dispatch importable with no systemctl on PATH

    # Real-usage finding (2026-12-24, tool owner directly: "I see the
    # job that i stoped remained as a unit... it should be
    # automatically cleaned once we stop it"). The audit event above
    # already makes this job logically "stopped" - _handle_fire's own
    # job_status check refuses to run it regardless of what happens
    # below - but a SystemctlError here still surfaces as an error
    # (same treatment as arm's own enable_job_timer call), since the
    # operator needs to know the unit cleanup itself didn't complete
    # and may need a retry, even though the job itself is already safe.
    try:
        unit_install.disable_and_remove_job_timer(ctx.units_dir, job_id)
    except unit_install.SystemctlError as exc:
        raise HelperError(
            f"job stopped but could not remove its timer unit: {exc}"
        ) from exc

    notify_error = _notify_webex(
        ctx,
        audit_log.ACTION_STOPPED,
        lambda bot_token, room_id: webex_notify.send_stopped_alert(
            bot_token,
            room_id,
            job_id=job_id,
            requester=request.requester,
            who=stop_who,
            template_id=request.template_id,
            template_name=request.template_name,
            resolved_device=request.resolved_device,
        ),
    )
    result: Dict[str, Any] = {"job_id": job_id, "status": "stopped", "who": stop_who}
    if notify_error:
        result["notify_error"] = notify_error
    return result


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

    # docs/adr/0022 - a weekly recurrence with `interval` set still has
    # systemd waking this path every week (Design decision 1: the
    # interval is never encoded into OnCalendar=) - on an "off" week,
    # that's an expected non-occurrence, not a missed real one. Checked
    # BEFORE resolve_occurrence, which has no interval awareness of its
    # own reason to reject this week: it would otherwise see no nearby
    # candidate and record a spurious ACTION_MISSED/alert for a week
    # nothing was ever scheduled to happen. No audit event, no alert -
    # same no-op shape as the already-stopped check just above.
    if sched_calendar.is_off_interval_week(request.recurrence, moment):
        return {"job_id": job_id, "status": "skipped", "reason": "off_interval_week"}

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
            who=request.who,
            resolved_device=request.resolved_device,
            template_name=request.template_name,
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
        who=request.who,
        resolved_device=request.resolved_device,
        template_name=request.template_name,
    )

    try:
        instance = cc_registry.resolve_instance(ctx.registry, request.catalyst_center)
    except cc_registry.RegistryError as exc:
        # docs/adr/0007 - the instance this job was armed against is
        # gone from the registry by the time it fired (removed/renamed).
        # A distinct outcome from credential_invalid: this is a config-
        # drift mistake, not a rejected auth call - same fail-loud,
        # never-retried discipline either way.
        audit_log.append_event(
            ctx.audit_log_path,
            action=audit_log.ACTION_CONFIGURATION_ERROR,
            job_id=job_id,
            requester=request.requester,
            occurrence_time=occurrence_key,
            detail=str(exc),
            who=request.who,
            resolved_device=request.resolved_device,
            template_name=request.template_name,
        )
        notify_error = _notify_webex(
            ctx,
            audit_log.ACTION_CONFIGURATION_ERROR,
            lambda bot_token, room_id: webex_notify.send_fire_outcome_alert(
                bot_token,
                room_id,
                job_id=job_id,
                requester=request.requester,
                who=request.who,
                status="configuration_error",
                occurrence_time=occurrence_key,
                detail=str(exc),
                template_id=request.template_id,
                template_name=request.template_name,
                resolved_device=request.resolved_device,
            ),
        )
        fire_result: Dict[str, Any] = {
            "job_id": job_id,
            "status": "configuration_error",
        }
        if notify_error:
            fire_result["notify_error"] = notify_error
        return fire_result

    try:
        result = ctx.cc_client.deploy(instance, request.template_id)
        # docs/adr/0013 - a successful POST is not completion; poll to
        # an actual terminal state before this try block's own success
        # path below is allowed to write `completed`. Any exception
        # polling itself raises falls into the same catch-all `failed`
        # handling below as a deploy()-time exception always has.
        final_status = _poll_deployment_status(
            ctx.cc_client, instance, result["deployment_id"]
        )
    except CatalystCenterAuthRejected as exc:
        # ADR-0006 item 8: fail loud, no retry.
        audit_log.append_event(
            ctx.audit_log_path,
            action=audit_log.ACTION_CREDENTIAL_INVALID,
            job_id=job_id,
            requester=request.requester,
            occurrence_time=occurrence_key,
            detail=str(exc),
            who=request.who,
            resolved_device=request.resolved_device,
            template_name=request.template_name,
        )
        notify_error = _notify_webex(
            ctx,
            audit_log.ACTION_CREDENTIAL_INVALID,
            lambda bot_token, room_id: webex_notify.send_fire_outcome_alert(
                bot_token,
                room_id,
                job_id=job_id,
                requester=request.requester,
                who=request.who,
                status="credential_invalid",
                occurrence_time=occurrence_key,
                detail=str(exc),
                template_id=request.template_id,
                template_name=request.template_name,
                resolved_device=request.resolved_device,
            ),
        )
        fire_result = {"job_id": job_id, "status": "credential_invalid"}
        if notify_error:
            fire_result["notify_error"] = notify_error
        return fire_result
    except TargetResolutionRejected as exc:
        # docs/adr/0011 - a KNOWN, anticipated guardrail (no tag,
        # ambiguous tag, zero/multiple online devices) rejected this,
        # not a connection error or a bug - distinct from both
        # `credential_invalid` (an auth rejection) and the catch-all
        # `failed` below. Reuses `rejected`/`guard`, already reserved
        # in jobstore/audit_log.py's own docstring for exactly this
        # ("M4's switch-count-cap/deny-list guardrail rejections").
        audit_log.append_event(
            ctx.audit_log_path,
            action=audit_log.ACTION_REJECTED,
            job_id=job_id,
            requester=request.requester,
            occurrence_time=occurrence_key,
            guard=exc.guard,
            detail=str(exc),
            who=request.who,
            resolved_device=request.resolved_device,
            template_name=request.template_name,
        )
        notify_error = _notify_webex(
            ctx,
            audit_log.ACTION_REJECTED,
            lambda bot_token, room_id: webex_notify.send_fire_outcome_alert(
                bot_token,
                room_id,
                job_id=job_id,
                requester=request.requester,
                who=request.who,
                status="rejected",
                occurrence_time=occurrence_key,
                detail=str(exc),
                template_id=request.template_id,
                template_name=request.template_name,
                resolved_device=request.resolved_device,
            ),
        )
        fire_result = {"job_id": job_id, "status": "rejected"}
        if notify_error:
            fire_result["notify_error"] = notify_error
        return fire_result
    except Exception as exc:  # noqa: BLE001 - deliberate, see below
        # `fired` has ALREADY been written above - letting ANYTHING
        # else escape here (a bad credential decrypt, a malformed TLS
        # policy, a connection/timeout error, an unparseable response,
        # or a genuine bug in deploy()/the poll loop itself) would
        # leave this occurrence's audit trail with no closing event at
        # all - a silent miss, exactly what ADR-0002 exists to prevent.
        # A bare `except Exception` is deliberate ONLY here, for that
        # one reason; nowhere else in this codebase does this.
        audit_log.append_event(
            ctx.audit_log_path,
            action=audit_log.ACTION_FAILED,
            job_id=job_id,
            requester=request.requester,
            occurrence_time=occurrence_key,
            detail=str(exc),
            who=request.who,
            resolved_device=request.resolved_device,
            template_name=request.template_name,
        )
        notify_error = _notify_webex(
            ctx,
            audit_log.ACTION_FAILED,
            lambda bot_token, room_id: webex_notify.send_fire_outcome_alert(
                bot_token,
                room_id,
                job_id=job_id,
                requester=request.requester,
                who=request.who,
                status="failed",
                occurrence_time=occurrence_key,
                detail=str(exc),
                template_id=request.template_id,
                template_name=request.template_name,
                resolved_device=request.resolved_device,
            ),
        )
        fire_result = {"job_id": job_id, "status": "failed"}
        if notify_error:
            fire_result["notify_error"] = notify_error
        return fire_result

    # docs/adr/0013 - the deploy POST succeeding is not completion;
    # only an explicit, polled "SUCCESS" is. Anything else (an
    # explicit "FAILURE", or the poll budget running out before
    # either terminal value ever appeared) is a real failure, not a
    # silent "completed" - same `failed` action the exception path
    # above uses, so there's one outcome vocabulary for "the push
    # itself didn't work," not two.
    if final_status.get("status") != "SUCCESS":
        audit_log.append_event(
            ctx.audit_log_path,
            action=audit_log.ACTION_FAILED,
            job_id=job_id,
            requester=request.requester,
            occurrence_time=occurrence_key,
            detail=(
                "deploy did not reach a confirmed SUCCESS status "
                f"(last observed: {final_status.get('status')!r})"
            ),
            deployment_id=result["deployment_id"],
            result=final_status,
            who=request.who,
            resolved_device=request.resolved_device,
            template_name=request.template_name,
        )
        notify_error = _notify_webex(
            ctx,
            audit_log.ACTION_FAILED,
            lambda bot_token, room_id: webex_notify.send_fire_outcome_alert(
                bot_token,
                room_id,
                job_id=job_id,
                requester=request.requester,
                who=request.who,
                status="failed",
                occurrence_time=occurrence_key,
                deployment_id=result["deployment_id"],
                detail=f"last observed status: {final_status.get('status')!r}",
                template_id=request.template_id,
                template_name=request.template_name,
                resolved_device=request.resolved_device,
            ),
        )
        fire_result = {
            "job_id": job_id,
            "status": "failed",
            "result": final_status,
        }
        if notify_error:
            fire_result["notify_error"] = notify_error
        return fire_result

    audit_log.append_event(
        ctx.audit_log_path,
        action=audit_log.ACTION_COMPLETED,
        job_id=job_id,
        requester=request.requester,
        occurrence_time=occurrence_key,
        # Real-usage-caught gap (2026-12-24): the `failed` write above
        # already carries this top-level, our-own-normalized key - this
        # one didn't, leaving `deployment_id` only reachable by digging
        # into `result`'s own raw, camelCase `deploymentId` field.
        # `list-jobs` (helper/dispatch.py's own `_handle_list_jobs`) is
        # the real reason this needs to be consistent: it surfaces each
        # job's own last deployment_id so an operator can actually run
        # `status --job-id ... --deployment-id ...` without reading the
        # raw audit log file by hand.
        deployment_id=result["deployment_id"],
        result=final_status,
        who=request.who,
        resolved_device=request.resolved_device,
        template_name=request.template_name,
    )
    notify_error = _notify_webex(
        ctx,
        audit_log.ACTION_COMPLETED,
        lambda bot_token, room_id: webex_notify.send_fire_outcome_alert(
            bot_token,
            room_id,
            job_id=job_id,
            requester=request.requester,
            who=request.who,
            status="completed",
            occurrence_time=occurrence_key,
            deployment_id=result["deployment_id"],
            template_id=request.template_id,
            template_name=request.template_name,
            resolved_device=request.resolved_device,
        ),
    )
    fire_result = {
        "job_id": job_id,
        "status": "completed",
        "result": final_status,
    }
    if notify_error:
        fire_result["notify_error"] = notify_error
    return fire_result


def _handle_list_catalyst_centers(
    args: Dict[str, Any], *, sudo_user: str, ctx: HelperContext, now: Optional[datetime]
) -> Dict[str, Any]:
    # docs/adr/0007 - a pure local registry read, never a live Catalyst
    # Center call, so this is real today rather than blocked on M4.
    # base_url only - username/password (docs/adr/0008's credential
    # file) stay internal, never echoed back through the CLI.
    return {
        "catalyst_centers": [
            {"key": key, "base_url": instance.base_url}
            for key, instance in sorted(ctx.registry.items())
        ]
    }


def _handle_list_templates(
    args: Dict[str, Any], *, sudo_user: str, ctx: HelperContext, now: Optional[datetime]
) -> Dict[str, Any]:
    catalyst_center = _require_str(args, "catalyst_center")
    instance = _resolve_instance(ctx, catalyst_center)
    templates = _call_cc_client(
        "list-templates", ctx.cc_client.list_templates, instance
    )
    return {"templates": templates}


def _handle_list_jobs(
    args: Dict[str, Any], *, sudo_user: str, ctx: HelperContext, now: Optional[datetime]
) -> Dict[str, Any]:
    """Enumerate every job this tool knows about - a pure local read of
    `jobs_dir`/`audit_log_path` (`store.load_all_job_ids`/`job_status`
    already existed; this is their first CLI-facing consumer), never a
    live Catalyst Center call, same tier as `list-catalyst-centers`.

    `last_deployment_id`/`last_fired_at` are this job's own most recent
    `completed`/`failed` audit event - real-usage-caught gap (2026-12-24,
    tool owner directly: "the status flags requires job-id and
    deployment-id .. where do we get deployment-id?"): there was
    previously no way to discover one short of reading the raw audit
    log file by hand. `None` until this job has actually fired at least
    once - `status` has nothing to poll yet for a job that's only ever
    been `armed`.

    Active-only by default (automation-design doc 17/ADR-0007, tool-
    owner finding 2026-12-24: this list will only grow noisier as
    stopped/expired jobs accumulate, and their full history already
    lives in `audit_log.jsonl` regardless) - pass `all` (truthy) to see
    every job regardless of status.
    """
    include_all = bool(args.get("all"))
    jobs = []
    for job_id in store.load_all_job_ids(ctx.jobs_dir):
        request = store.load_job(ctx.jobs_dir, job_id)
        if request is None:
            continue  # raced with a delete between list() and load() - skip, not fatal
        status = store.job_status(ctx.audit_log_path, job_id)
        if not include_all and status != "active":
            continue
        last_deployment_id: Optional[str] = None
        last_fired_at: Optional[str] = None
        for event in audit_log.events_for_job(ctx.audit_log_path, job_id):
            if event.get("action") not in (
                audit_log.ACTION_COMPLETED,
                audit_log.ACTION_FAILED,
            ):
                continue
            deployment_id = event.get("deployment_id")
            if deployment_id:
                last_deployment_id = deployment_id
                last_fired_at = event.get("timestamp")
        jobs.append(
            {
                "job_id": job_id,
                "status": status,
                "catalyst_center": request.catalyst_center,
                "template_id": request.template_id,
                "template_name": request.template_name,
                "resolved_device": request.resolved_device,
                "on_calendar": sched_calendar.render_on_calendar(request.recurrence),
                "schedule": sched_calendar.describe_recurrence(request.recurrence),
                "justification": request.justification,
                "requester": request.requester,
                "who": request.who,
                "last_deployment_id": last_deployment_id,
                "last_fired_at": last_fired_at,
            }
        )
    return {"jobs": jobs}


def _handle_preview(
    args: Dict[str, Any], *, sudo_user: str, ctx: HelperContext, now: Optional[datetime]
) -> Dict[str, Any]:
    catalyst_center = _require_str(args, "catalyst_center")
    template_id = _require_str(args, "template_id")
    instance = _resolve_instance(ctx, catalyst_center)
    # docs/adr/0011 - resolve (and reject on) the template's target
    # device FIRST, the same rule `arm` enforces, so a misconfigured
    # template/tag is caught here too, before any CLI content is even
    # rendered. automation-design doc 17/ADR-0007 - this is also what
    # lets a caller (netauto's `arm` confirmation) show the real
    # resolved device before anyone is asked to confirm anything,
    # rather than only discovering it after a job already exists.
    target = _call_cc_client(
        "preview", ctx.cc_client.resolve_target_device, instance, template_id
    )
    resolved_device = target.device.get("hostname") or target.device.get("instanceUuid")
    rendered = _call_cc_client("preview", ctx.cc_client.preview, instance, template_id)
    return {
        "template_name": target.template_name,
        "resolved_device": resolved_device,
        "preview": rendered,
    }


def _handle_status(
    args: Dict[str, Any], *, sudo_user: str, ctx: HelperContext, now: Optional[datetime]
) -> Dict[str, Any]:
    job_id = _require_str(args, "job_id")
    deployment_id = _require_str(args, "deployment_id")
    request = store.load_job(ctx.jobs_dir, job_id)
    if request is None:
        raise HelperError(f"no such job: {job_id!r}")
    instance = _resolve_instance(ctx, request.catalyst_center)
    return _call_cc_client("status", ctx.cc_client.status, instance, deployment_id)


def _handle_refresh_registry(
    args: Dict[str, Any], *, sudo_user: str, ctx: HelperContext, now: Optional[datetime]
) -> Dict[str, Any]:
    """docs/adr/0009 - fetches the current Catalyst Center instance list
    from NetBox and overwrites `ctx.registry_path` with it. Root-run
    (it writes a file inside this tool's own root:$ADMIN_GROUP-owned
    checkout) - same tier as `arm`/`stop`, for the same unrelated-to-
    credentials reason (file-write privilege, not secret access).

    "Adopt-and-notify", not "hold-until-accepted" (raised, not yet
    reconsidered, while scoping ADR-0008/0009): a changed `base_url`
    for an already-known key is applied immediately; the summary this
    returns is today's only "notice" (M5's Webex/audit forwarding
    doesn't exist yet). Fails loud and writes NOTHING on any error -
    `netbox_registry.fetch_registry_from_netbox` raising leaves the
    existing, already-working registry file untouched.
    """
    if ctx.netbox_inventory_path is None or ctx.netbox_auth_path is None:
        raise HelperError(
            "refresh-registry is not configured - "
            "CATALYST_JOB_NETBOX_INVENTORY/CATALYST_JOB_NETBOX_AUTH not set"
        )
    try:
        fetched = netbox_registry.fetch_registry_from_netbox(
            ctx.netbox_inventory_path,
            ctx.netbox_auth_path,
            vault_pass_path=ctx.vault_pass_path,
            ansible_inventory_bin=ctx.ansible_inventory_bin,
            collections_path=ctx.ansible_collections_path,
        )
    except netbox_registry.NetboxRefreshError as exc:
        raise HelperError(str(exc)) from exc

    old_keys = set(ctx.registry)
    new_keys = set(fetched)
    added = sorted(new_keys - old_keys)
    removed = sorted(old_keys - new_keys)
    changed = sorted(
        key for key in old_keys & new_keys if ctx.registry[key].base_url != fetched[key]
    )

    payload = {key: {"base_url": base_url} for key, base_url in sorted(fetched.items())}
    ctx.registry_path.parent.mkdir(parents=True, exist_ok=True)
    ctx.registry_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    return {
        "status": "refreshed",
        "added": added,
        "removed": removed,
        "changed": changed,
        "total": len(fetched),
    }


def _last_event_timestamp(
    ctx: HelperContext, job_id: str, action: str
) -> Optional[datetime]:
    matches = [
        event
        for event in audit_log.events_for_job(ctx.audit_log_path, job_id)
        if event.get("action") == action
    ]
    if not matches:
        return None
    return datetime.fromisoformat(matches[-1]["timestamp"].replace("Z", "+00:00"))


def _sweep_one_job(
    job_id: str,
    *,
    ctx: HelperContext,
    window_start: datetime,
    window_end_ceiling: datetime,
    webex_credential: List[Optional[Tuple[str, str]]],
    alerted: List[Dict[str, str]],
    errors: List[Dict[str, str]],
) -> None:
    """One job's own slice of `_handle_sweep` below - split out so the
    caller can wrap it in one `try`/`except` per job (a corrupt job
    file or an unparseable audit timestamp must not take down every
    OTHER job's own check this same tick). `webex_credential` is a
    single-slot, list-boxed cache (`[None]` until the first alert this
    tick needs it) shared across every job in one sweep run - the
    credential is the same for all of them, decrypted at most once.
    """
    request = store.load_job(ctx.jobs_dir, job_id)
    if request is None:
        return  # raced with a delete between list() and load() - skip, not fatal

    # docs/adr/0015 - a job can never have missed an occurrence that
    # fell before it was even armed. Without this clamp, a job armed
    # at 02:01 with a daily 02:00 cadence and no explicit start_date
    # would see today's 02:00 as "expected" on its very next sweep
    # tick and alert on an occurrence that could never have fired.
    armed_at = _last_event_timestamp(ctx, job_id, audit_log.ACTION_ARMED)
    if armed_at is None:
        raise HelperError(f"job {job_id!r} has no armed event in its audit log")
    job_window_start = max(window_start, armed_at)

    status = store.job_status(ctx.audit_log_path, job_id)
    window_end = window_end_ceiling
    if status == "stopped":
        # docs/adr/0015 Decision item 2 - clamp to the job's own stop
        # time, or every occurrence after a stop would wrongly alert
        # (stop does not disable the generated timer unit, _handle_stop's
        # own known gap above).
        stopped_at = _last_event_timestamp(ctx, job_id, audit_log.ACTION_STOPPED)
        if stopped_at is not None:
            window_end = min(window_end, stopped_at)
    elif status == "expired":
        expired_at = _last_event_timestamp(ctx, job_id, audit_log.ACTION_EXPIRED)
        if expired_at is not None:
            window_end = min(window_end, expired_at)

    if job_window_start >= window_end:
        return

    expected = sched_calendar.expected_occurrences(
        request.recurrence, job_window_start, window_end
    )
    already_handled = audit_log.occurrence_times_with_outcome(
        ctx.audit_log_path, job_id
    )
    for occurrence in expected:
        occurrence_key = sched_calendar.occurrence_key(occurrence)
        if occurrence_key in already_handled:
            continue

        try:
            if webex_credential[0] is None:
                if (
                    ctx.vault_pass_path is None
                    or ctx.webex_notify_path is None
                    or ctx.webex_room_config_path is None
                ):
                    raise HelperError(
                        "sweep is not configured - vault_pass_path/"
                        "webex_notify_path/webex_room_config_path not set"
                    )
                bot_token = vault_credential.decrypt_webex_credential(
                    ctx.vault_pass_path,
                    ctx.webex_notify_path,
                    ansible_vault_bin=ctx.ansible_vault_bin,
                )
                room_id = webex_notify.load_room_id(ctx.webex_room_config_path)
                webex_credential[0] = (bot_token, room_id)
            # webex_credential[0] is set unconditionally just above;
            # mypy can't narrow through a list subscript on its own.
            bot_token, room_id = cast(Tuple[str, str], webex_credential[0])
            webex_notify.send_missed_job_alert(
                bot_token,
                room_id,
                job_id=job_id,
                occurrence_time=occurrence_key,
                requester=request.requester,
                who=request.who,
                template_id=request.template_id,
                template_name=request.template_name,
            )
        except (CredentialDecryptError, WebexNotifyError, HelperError) as exc:
            # Alert failed - still write the keyed `missed` record below
            # regardless (dedup must hold even when Webex itself is
            # down; see ADR-0015 Decision item 4 - this tool never
            # retries a failed notification).
            errors.append(
                {
                    "job_id": job_id,
                    "occurrence_time": occurrence_key,
                    "detail": str(exc),
                }
            )

        audit_log.append_event(
            ctx.audit_log_path,
            action=audit_log.ACTION_MISSED,
            job_id=job_id,
            requester=request.requester,
            occurrence_time=occurrence_key,
            who=request.who,
            resolved_device=request.resolved_device,
            template_name=request.template_name,
        )
        alerted.append({"job_id": job_id, "occurrence_time": occurrence_key})


def _handle_sweep(
    args: Dict[str, Any], *, sudo_user: str, ctx: HelperContext, now: Optional[datetime]
) -> Dict[str, Any]:
    """docs/adr/0015 - the missed-job sweep. Runs as `gnoc-service`, on
    its own 5-minute systemd timer (deploy/systemd/
    catalyst-job-missed-sweep.timer), never via `arm`/`stop`'s sudo
    path. For every still-relevant job, finds any expected occurrence
    (per `scheduling.calendar.expected_occurrences`) with NO matching
    audit outcome at all, alerts exactly once via Webex, and writes its
    own KEYED `missed` record (`occurrence_time` set, unlike the
    late-start guard's own reactive write in `_handle_fire` above) so
    the same gap is never re-alerted on a later tick.

    Deliberately never raises HelperError for a single job's own
    detection/decrypt/Webex failure - one bad job or one Webex outage
    must not stop the sweep from checking every OTHER job this same
    tick (`errors` in the returned summary surfaces it instead, same
    "never a silent skip" discipline as every other verb here, just
    without failing the whole invocation over one occurrence).
    """
    moment = now if now is not None else datetime.now(timezone.utc)
    window_end_ceiling = moment - SWEEP_GRACE_PERIOD
    watermark_path = ctx.sweep_watermark_path
    if watermark_path is None:
        raise HelperError("sweep is not configured - no watermark path set")
    window_start = watermark.load_watermark(watermark_path, now=moment)

    alerted: List[Dict[str, str]] = []
    errors: List[Dict[str, str]] = []
    webex_credential: List[Optional[Tuple[str, str]]] = [None]

    for job_id in store.load_all_job_ids(ctx.jobs_dir):
        try:
            _sweep_one_job(
                job_id,
                ctx=ctx,
                window_start=window_start,
                window_end_ceiling=window_end_ceiling,
                webex_credential=webex_credential,
                alerted=alerted,
                errors=errors,
            )
        except (ValueError, HelperError) as exc:
            # A corrupt job file (pydantic's own ValidationError IS a
            # ValueError), an unparseable audit timestamp, or a missing
            # armed event for this one job - never let it take down
            # every OTHER job's own check this same tick.
            errors.append({"job_id": job_id, "occurrence_time": "", "detail": str(exc)})

    watermark.save_watermark(watermark_path, window_end_ceiling)
    return {"status": "swept", "alerted": alerted, "errors": errors}


_HANDLERS = {
    "arm": _handle_arm,
    "stop": _handle_stop,
    "fire": _handle_fire,
    "list-catalyst-centers": _handle_list_catalyst_centers,
    "list-templates": _handle_list_templates,
    "list-jobs": _handle_list_jobs,
    "preview": _handle_preview,
    "refresh-registry": _handle_refresh_registry,
    "sweep": _handle_sweep,
    "status": _handle_status,
}
