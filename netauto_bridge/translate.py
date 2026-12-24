"""Pure reshaping logic - no subprocess, no sudo, no environment reads.
Isolated here so it's testable directly, the same split `helper/
dispatch.py` (logic) vs. `helper/cli.py` (I/O boundary) already uses.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Tuple

# Verbs whose only argument is a bare job_id (or job_id + deployment_id),
# taken positionally from the request payload - matches helper/cli.py's
# own _POSITIONAL_JOB_ID_VERBS/_STATUS_VERB parsing exactly, since that's
# the thing on the other end of the sudo call this module builds. `stop`
# is handled separately below (docs/adr/0018) - its own `who` key is
# OPTIONAL, unlike every key here, which this dict's own all-required
# handling can't express.
_POSITIONAL_KEYS: Dict[str, Tuple[str, ...]] = {
    "fire": ("job_id",),
    "status": ("job_id", "deployment_id"),
}
_NO_ARGS_VERBS = ("list-catalyst-centers",)


class TranslateError(ValueError):
    """Malformed input from netauto's own dispatch call, or a request
    payload missing a field the target verb requires - never reaches
    the root helper or a sudo call at all.
    """


def parse_netauto_argv(argv: List[str]) -> Tuple[str, str, Dict[str, Any]]:
    """Parses netauto.dispatch.build_command()'s one uniform call shape:
    `<action> --env <name> --request '<json>'`. Returns (action,
    env_name, request_dict).
    """
    if len(argv) != 5 or argv[1] != "--env" or argv[3] != "--request":
        raise TranslateError(
            "usage: <entrypoint> <action> --env <name> --request '<json>'"
        )
    action, _, env_name, _, request_json = argv
    try:
        request = json.loads(request_json)
    except ValueError as exc:
        raise TranslateError(f"--request is not valid JSON: {exc}") from exc
    if not isinstance(request, dict):
        raise TranslateError("--request must be a JSON object")
    return action, env_name, request


def translate_to_helper_args(action: str, request: Dict[str, Any]) -> List[str]:
    """Reshapes (action, request) into the exact argv `helper/cli.py`'s
    own `parse_argv()` expects for that same action - see that module
    for the authoritative shape this must keep matching.
    """
    if action in _NO_ARGS_VERBS:
        return [action]
    if action == "list-jobs":
        # automation-design doc 17/ADR-0007 - `all` is OPTIONAL here,
        # matching helper/cli.py's own `list-jobs [--all]` shape exactly.
        return [action, "--all"] if request.get("all") else [action]
    if action == "stop":
        # docs/adr/0018 - `who` is OPTIONAL here (an old caller, or one
        # that never went through netauto_bridge's own $SUDO_USER
        # capture, still works - matches helper/cli.py's own `stop
        # <job_id> [who]` shape exactly).
        job_id = request.get("job_id")
        if not isinstance(job_id, str) or not job_id:
            raise TranslateError("'job_id' is required for action 'stop'")
        values = [job_id]
        who = request.get("who")
        if who is not None:
            if not isinstance(who, str) or not who:
                raise TranslateError(
                    "'who' must be a non-empty string when provided for action 'stop'"
                )
            values.append(who)
        return [action, *values]
    if action in _POSITIONAL_KEYS:
        values = []
        for key in _POSITIONAL_KEYS[action]:
            value = request.get(key)
            if not isinstance(value, str) or not value:
                raise TranslateError(f"{key!r} is required for action {action!r}")
            values.append(value)
        return [action, *values]
    # arm / list-templates / preview: the helper's own --request form.
    return [action, "--request", json.dumps(request)]
