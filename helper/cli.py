"""The argv/environment boundary for the root-mediated helper - the
actual program sudoers authorizes. Parses argv into (verb, args),
reads $SUDO_USER (set by sudo itself before this process ever runs -
docs/adr/0006 item 7), loads the Catalyst Center instance registry when
the verb actually needs one (docs/adr/0007 - the actual master-
credential decrypt happens later, inside the real M4 client, once it
knows WHICH instance's file to open), and turns a HelperError into a
clean nonzero exit instead of a stack trace - this runs as root; it
must never print more than the verb itself decided to return.

Two call shapes, matching how the two sudoers lines actually invoke
this (see docs/ROADMAP.md's M3 entry):
  <helper> fire <job_id>              - the fire-time service unit's
                                         ExecStart= (scheduling/units.py)
  <helper> stop <job_id>
  <helper> status <job_id> <deployment_id>
  <helper> list-catalyst-centers
  <helper> list-templates --request '{"catalyst_center": "..."}'
  <helper> preview --request '{"catalyst_center": "...", "template_id": "..."}'
  <helper> arm --request '{"catalyst_center": "...", ...}'   (full JobRequest, minus requester)

Not wired to a real, deployed path anywhere yet - no sudoers file, no
real systemd-creds-encrypted credential file, no real Catalyst Center
client (M4). This is the program those pieces will eventually point at.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

from helper import cc_registry, credential
from helper.cc_client import NotImplementedCatalystCenterClient
from helper.dispatch import HelperContext, HelperError, dispatch

_POSITIONAL_JOB_ID_VERBS = ("fire", "stop")
_NO_ARGS_VERBS = ("list-catalyst-centers",)
_STATUS_VERB = "status"


class UsageError(ValueError):
    """Malformed argv - never reaches dispatch() at all."""


def parse_argv(argv: List[str]) -> Tuple[str, Dict[str, Any]]:
    if not argv:
        raise UsageError("usage: <helper> <verb> [args...]")
    verb, rest = argv[0], argv[1:]

    if verb in _POSITIONAL_JOB_ID_VERBS:
        if len(rest) != 1:
            raise UsageError(f"usage: <helper> {verb} <job_id>")
        return verb, {"job_id": rest[0]}

    if verb == _STATUS_VERB:
        if len(rest) != 2:
            raise UsageError(f"usage: <helper> {verb} <job_id> <deployment_id>")
        return verb, {"job_id": rest[0], "deployment_id": rest[1]}

    if verb in _NO_ARGS_VERBS:
        if rest:
            raise UsageError(f"usage: <helper> {verb}")
        return verb, {}

    # arm / list-templates / preview: a JSON payload via --request.
    if len(rest) != 2 or rest[0] != "--request":
        raise UsageError(f"usage: <helper> {verb} --request '<json>'")
    try:
        payload = json.loads(rest[1])
    except ValueError as exc:
        raise UsageError(f"--request is not valid JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise UsageError("--request must be a JSON object")
    return verb, payload


# Verbs that touch a catalyst_center at all - "stop" is pure audit-log/
# bookkeeping and never needs the registry; building its context should
# not fail just because the registry file is missing or malformed.
_NEEDS_REGISTRY = (
    "list-catalyst-centers",
    "list-templates",
    "preview",
    "arm",
    "fire",
    "status",
)


def build_context(verb: str, *, repo_root: Path, registry_path: Path) -> HelperContext:
    # docs/adr/0007 - loaded once per invocation; empty for "stop".
    # NotImplementedCatalystCenterClient until M4 exists - every other
    # verb's registry lookup (dispatch.py's own _resolve_instance) still
    # runs for real against this, even though nothing downstream can
    # make a live call with the resolved instance yet.
    registry = (
        cc_registry.load_registry(registry_path) if verb in _NEEDS_REGISTRY else {}
    )
    cc_client = NotImplementedCatalystCenterClient()

    return HelperContext(
        jobs_dir=repo_root / "var" / "jobs",
        audit_log_path=repo_root / "var" / "audit_log.jsonl",
        claims_dir=repo_root / "var" / "claims",
        units_dir=Path("/etc/systemd/system"),
        helper_path=str(repo_root / "bin" / "catalyst-job-helper"),
        cc_client=cc_client,
        registry=registry,
    )


def main(argv: List[str]) -> int:
    try:
        verb, args = parse_argv(argv)
    except UsageError as exc:
        print(f"usage error: {exc}", file=sys.stderr)
        return 2

    sudo_user = os.environ.get("SUDO_USER", "")
    repo_root = Path(
        os.environ.get("CATALYST_JOB_REPO", "/opt/automation/catalyst_job_scheduler")
    )
    # docs/adr/0007 - non-secret, git-tracked (default: the checkout's
    # own config/catalyst_centers.json, not under /etc like the
    # credential files it points at - see that ADR's Alternatives for
    # why this one doesn't need the extra provisioning step).
    registry_path = Path(
        os.environ.get(
            "CATALYST_JOB_REGISTRY", str(repo_root / "config" / "catalyst_centers.json")
        )
    )

    try:
        ctx = build_context(verb, repo_root=repo_root, registry_path=registry_path)
        result = dispatch(verb, args, sudo_user=sudo_user, ctx=ctx)
    except (
        HelperError,
        credential.CredentialDecryptError,
        cc_registry.RegistryError,
    ) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(result))
    return 0


def run() -> None:
    """Zero-arg entry point for `[project.scripts]` (pyproject.toml) -
    setuptools' console-script wrapper calls this with no arguments.
    """
    sys.exit(main(sys.argv[1:]))


if __name__ == "__main__":
    run()
