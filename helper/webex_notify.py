"""The one Webex call this tool makes (docs/adr/0015) - a missed-job
alert, posted by `helper/dispatch.py`'s `_handle_sweep`. Deliberately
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
from typing import Any

import requests
import yaml

_WEBEX_MESSAGES_URL = "https://webexapis.com/v1/messages"
_RETRIES = 3
_RETRY_DELAY_SECONDS = 2.0
_TIMEOUT_SECONDS = 10.0
_PLACEHOLDER = "CHANGE-ME"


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


def send_missed_job_alert(
    bot_token: str,
    room_id: str,
    *,
    job_id: str,
    occurrence_time: str,
    requester: str,
) -> None:
    """Posts the one Webex message type this tool ever sends
    (docs/adr/0015 Decision item 7) - a job missed its scheduled
    occurrence. Deliberately does not mention "reschedule manually"
    (ADR-0002's original wording) - this job is recurring; its next
    occurrence fires on its own regardless of this one being missed,
    so the message says so instead of implying an action that isn't
    actually needed.

    `requester` is the job's own original arm-time requester (the
    account that ran `arm`, not `gnoc-service` - the sweep itself is
    never the "who" a reader would ask about a job) - every Webex/
    syslog message carrying real per-human attribution is the tool
    owner's own standing requirement (2026-12-03, docs/ROADMAP.md).
    """
    message = (
        f"catalyst_job_scheduler: job `{job_id}` (armed by `{requester}`) "
        f"missed its scheduled occurrence at `{occurrence_time}` - no "
        "late/catch-up run was fired (docs/adr/0002). Its next "
        "occurrence, if any, is unaffected and will fire normally; "
        "investigate only if this miss itself is unexpected."
    )
    last_exc: Exception | None = None
    for attempt in range(1, _RETRIES + 1):
        try:
            response = requests.post(
                _WEBEX_MESSAGES_URL,
                headers={"Authorization": f"Bearer {bot_token}"},
                json={"roomId": room_id, "markdown": message},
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
        f"failed to post missed-job alert for {job_id!r} after {_RETRIES} attempts"
    ) from last_exc
