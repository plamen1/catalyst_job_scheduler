"""Every Webex call this tool makes (docs/adr/0015, widened by
docs/adr/0018 beyond the original missed-job-only scope). Deliberately
plain `requests` (already a dependency, `cc_client.py`), not the
`cisco.webexteamsapp`/any Ansible collection - this tool has been
Ansible-free since M7 (ADR-0003/0006).

Same endpoint/payload shape `aws_prefix_update`/`obj_fw_block` already
use (`SERVICE_NOTIFY.yml`'s own Webex task) - `POST
https://webexapis.com/v1/messages`, `Authorization: Bearer
<webex_bot_token>`, `{"roomId": ..., "markdown": ...}`, retried the
same 3 times on a non-200 - reused, not re-derived, since this tool
posts into the same bot/room those two already do (ADR-0015 Decision
item 6). No TLS-policy wrapping needed - unlike `cc_client.py`'s calls
against Catalyst Center's internally-signed server, Webex's own API is
public-CA-signed, so plain `requests`' default `verify=True` is
correct as-is.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, FrozenSet, List, Optional

import requests
import yaml

_WEBEX_MESSAGES_URL = "https://webexapis.com/v1/messages"
_RETRIES = 3
_RETRY_DELAY_SECONDS = 2.0
_TIMEOUT_SECONDS = 10.0
_PLACEHOLDER = "CHANGE-ME"

# docs/adr/0018 - the go-live-then-shrink plan: every outcome an
# operator actually needs to see while this tool is new, read from
# `config/webex_notify.yml`'s own `notify_actions` key (ADR-0016's
# plain-config precedent) so shrinking this later to
# missed/armed/stopped is a config commit, never a code change. This
# default applies only when that key is absent from the file entirely
# (an old config predating this field) - the committed file itself
# always lists this same set explicitly.
DEFAULT_NOTIFY_ACTIONS: FrozenSet[str] = frozenset(
    {
        "armed",
        "stopped",
        "completed",
        "failed",
        "credential_invalid",
        "configuration_error",
        "rejected",
        "missed",
    }
)


class WebexNotifyError(Exception):
    """Either the Webex API call itself failed after every retry (a
    network error, a non-200 response, an unreachable host), or
    `load_room_id` below couldn't produce a usable room id -
    `helper/dispatch.py`'s `_handle_sweep` treats both the same way
    (record the error, still write the keyed `missed` audit record).
    Never includes `bot_token` in its own message - this may be
    printed on failure and may reach a log (same "never log the real
    secret" discipline `SERVICE_NOTIFY.yml`'s own `no_log: true`
    already enforces for the identical call in the Ansible-driven
    tools).
    """


def load_room_id(path: Path) -> str:
    """Reads the NOT-secret `webex_room_id` from the plain, committed
    `config/webex_notify.yml` (docs/adr/0016, superseding ADR-0015's
    original "both fields behind the vault" shape) - a room id grants
    no capability on its own without the bot token, so it gets the
    same `config/`-not-`authentication/` treatment
    `config/tls_policy.json` already does: plain `yaml.safe_load`, no
    `ansible-vault` call, hand-editable with an ordinary `git commit`.
    """
    try:
        data: Any = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise WebexNotifyError(f"could not read {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise WebexNotifyError(f"{path}'s content is not a mapping")
    room_id = data.get("webex_room_id")
    if not isinstance(room_id, str) or not room_id or room_id == _PLACEHOLDER:
        raise WebexNotifyError(f"{path} has no real webex_room_id set yet")
    return room_id


def load_notify_actions(path: Path) -> FrozenSet[str]:
    """Reads the NOT-secret `notify_actions` list from the same plain
    `config/webex_notify.yml` `load_room_id` already reads (docs/adr/
    0018) - the go-live-then-shrink knob: absent entirely (an old file
    predating this field), falls back to `DEFAULT_NOTIFY_ACTIONS`;
    present but empty sends nothing at all, a deliberate way to turn
    Webex off without touching code.
    """
    try:
        data: Any = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise WebexNotifyError(f"could not read {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise WebexNotifyError(f"{path}'s content is not a mapping")
    actions = data.get("notify_actions")
    if actions is None:
        return DEFAULT_NOTIFY_ACTIONS
    if not isinstance(actions, list) or not all(isinstance(a, str) for a in actions):
        raise WebexNotifyError(f"{path}'s notify_actions must be a list of strings")
    return frozenset(actions)


def _post_message(bot_token: str, room_id: str, markdown: str, *, what: str) -> None:
    """The one retry loop every send_*_alert function below shares -
    factored out of the original `send_missed_job_alert` (docs/adr/
    0015) once docs/adr/0018 added several more message types that all
    need the identical POST/retry/error shape, differing only in
    `markdown` and the error message's own description of what failed.
    """
    last_exc: Exception | None = None
    for attempt in range(1, _RETRIES + 1):
        try:
            response = requests.post(
                _WEBEX_MESSAGES_URL,
                headers={"Authorization": f"Bearer {bot_token}"},
                json={"roomId": room_id, "markdown": markdown},
                timeout=_TIMEOUT_SECONDS,
            )
        except requests.RequestException as exc:
            last_exc = exc
        else:
            if response.status_code == 200:
                return
            last_exc = WebexNotifyError(
                f"Webex API returned {response.status_code} (expected 200)"
            )
        if attempt < _RETRIES:
            time.sleep(_RETRY_DELAY_SECONDS)
    raise WebexNotifyError(
        f"failed to post {what} after {_RETRIES} attempts"
    ) from last_exc


def _attribute(who: Optional[str], requester: str) -> str:
    """`who` (docs/adr/0018 - the real human, asserted via $SUDO_USER at
    netauto_bridge's own sudo hop) is preferred; `requester` (always
    `netauto-svc` today, ADR-0006 item 7's sudo-verified field) is the
    fallback for a job armed before `who` existed, or armed outside
    netauto entirely (direct helper invocation, local dev/testing).
    """
    return who or requester


def _template_label(template_id: str, template_name: Optional[str]) -> str:
    """automation-design doc 17/ADR-0007 - name alongside id, never the
    id alone, whenever a name is available (it's `None` only for a job
    armed before this field existed)."""
    if template_name:
        return f"`{template_name}` (`{template_id}`)"
    return f"`{template_id}`"


def _bullets(lines: List[str]) -> str:
    return "\n".join(f"- {line}" for line in lines if line)


def send_missed_job_alert(
    bot_token: str,
    room_id: str,
    *,
    job_id: str,
    occurrence_time: str,
    requester: str,
    who: Optional[str] = None,
    template_id: Optional[str] = None,
    template_name: Optional[str] = None,
) -> None:
    """A job missed its scheduled occurrence (docs/adr/0015 Decision
    item 7 - still the only Webex message the missed-job sweep itself
    ever sends; ADR-0018 widened the TOOL's overall Webex scope, not
    this one call's own shape). Deliberately does not mention
    "reschedule manually" (ADR-0002's original wording) - this job is
    recurring; its next occurrence fires on its own regardless of this
    one being missed, so the message says so instead of implying an
    action that isn't actually needed.

    Format: automation-design doc 17 SS17.3.1's own worked example.
    """
    attributed_to = _attribute(who, requester)
    lines = [f"Armed by: `{attributed_to}`"]
    if template_id:
        lines.append(f"Template: {_template_label(template_id, template_name)}")
    lines.append(f"Occurrence: `{occurrence_time}`")
    lines.append(
        "No late/catch-up run was fired (docs/adr/0002). Next occurrence, "
        "if any, is unaffected."
    )
    message = (
        f"**catalyst_job_scheduler job missed its occurrence `[{job_id}]`**\n"
        f"{_bullets(lines)}"
    )
    _post_message(bot_token, room_id, message, what=f"missed-job alert for {job_id!r}")


def send_armed_alert(
    bot_token: str,
    room_id: str,
    *,
    job_id: str,
    requester: str,
    who: Optional[str],
    catalyst_center: str,
    template_id: str,
    template_name: Optional[str],
    resolved_device: Optional[str],
    schedule: str,
    justification: str,
) -> None:
    """docs/adr/0018 - a new recurring job was armed. Format:
    automation-design doc 17 SS17.3.1's own worked example."""
    attributed_to = _attribute(who, requester)
    lines = [
        f"Armed by: `{attributed_to}`",
        f"Template: {_template_label(template_id, template_name)}",
        f"Catalyst Center: `{catalyst_center}`",
    ]
    if resolved_device:
        lines.append(f"Target device: `{resolved_device}`")
    lines.append(f"Schedule: {schedule}")
    lines.append(f"Justification: {justification}")
    message = f"**catalyst_job_scheduler job armed `[{job_id}]`**\n{_bullets(lines)}"
    _post_message(bot_token, room_id, message, what=f"armed alert for {job_id!r}")


def send_stopped_alert(
    bot_token: str,
    room_id: str,
    *,
    job_id: str,
    requester: str,
    who: Optional[str],
    template_id: Optional[str] = None,
    template_name: Optional[str] = None,
    resolved_device: Optional[str] = None,
) -> None:
    """docs/adr/0018 - a job was stopped; `who` here is who issued THIS
    stop, never the job's own arm-time attribution (a different human
    may stop a job than armed it) - `_attribute`'s own `requester`
    fallback still applies when stop's own `who` wasn't supplied.
    Format: automation-design doc 17 SS17.3.1's own worked example.
    """
    attributed_to = _attribute(who, requester)
    lines = [f"Stopped by: `{attributed_to}`"]
    if template_id:
        lines.append(f"Template: {_template_label(template_id, template_name)}")
    if resolved_device:
        lines.append(f"Target device: `{resolved_device}`")
    lines.append("No future occurrences will fire.")
    message = f"**catalyst_job_scheduler job stopped `[{job_id}]`**\n{_bullets(lines)}"
    _post_message(bot_token, room_id, message, what=f"stopped alert for {job_id!r}")


def send_fire_outcome_alert(
    bot_token: str,
    room_id: str,
    *,
    job_id: str,
    requester: str,
    who: Optional[str],
    status: str,
    occurrence_time: str,
    deployment_id: Optional[str] = None,
    detail: Optional[str] = None,
    template_id: Optional[str] = None,
    template_name: Optional[str] = None,
    resolved_device: Optional[str] = None,
) -> None:
    """docs/adr/0018 - one message per occurrence's own terminal outcome
    (`completed`, or one of the four failure actions) - never for
    `missed` (the sweep's own exclusive alert, ADR-0015 item 4) or for
    the `skipped`/`already_claimed` non-events. `who` is always the
    job's own arm-time attribution here (`request.who`) - fire has no
    human in the loop of its own to attribute to.

    Format: automation-design doc 17 SS17.3.1's own worked example - a
    trailing `STATUS` word in the headline, since this verb's own
    headline names the subject ("job fired"), not the outcome.
    """
    attributed_to = _attribute(who, requester)
    lines = [f"Armed by: `{attributed_to}`"]
    if template_id:
        lines.append(f"Template: {_template_label(template_id, template_name)}")
    if resolved_device:
        lines.append(f"Target device: `{resolved_device}`")
    lines.append(f"Occurrence: `{occurrence_time}`")
    if status == "completed":
        lines.append(f"Deployment: `{deployment_id}`")
    else:
        if deployment_id:
            lines.append(f"Deployment: `{deployment_id}`")
        if detail:
            lines.append(f"Detail: {detail}")
    message = (
        f"**catalyst_job_scheduler job fired `[{job_id}]`** — {status.upper()}\n"
        f"{_bullets(lines)}"
    )
    _post_message(
        bot_token,
        room_id,
        message,
        what=f"fire-outcome ({status}) alert for {job_id!r}",
    )
