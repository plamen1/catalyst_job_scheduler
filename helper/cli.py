"""The argv/environment boundary for the root-mediated helper - the
actual program sudoers authorizes. Parses argv into (verb, args),
reads $SUDO_USER (set by sudo itself before this process ever runs -
docs/adr/0006 item 7), decrypts the master credential when the verb
actually needs one, and turns a HelperError into a clean nonzero exit
instead of a stack trace - this runs as root; it must never print more
than the verb itself decided to return.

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

from helper import credential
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


# Verbs that need a live Catalyst Center client at all - "stop" is pure
# audit-log/bookkeeping and never touches the credential or Catalyst
# Center, so a stop call should not fail just because the credential
# file is missing or systemd-creds isn't supported on this host.
_NEEDS_CC_CLIENT = (
    "list-catalyst-centers",
    "list-templates",
    "preview",
    "fire",
    "status",
)


def build_context(
    verb: str, *, repo_root: Path, credential_path: Path
) -> HelperContext:
    # NotImplementedCatalystCenterClient until M4 exists - every verb in
    # _NEEDS_CC_CLIENT still decrypts the credential for real (so that
    # path is exercised end to end) even though nothing downstream can
    # use the secret yet; the decrypted value is discarded immediately,
    # never logged.
    if verb in _NEEDS_CC_CLIENT:
        credential.decrypt_master_credential(credential_path)
    cc_client = NotImplementedCatalystCenterClient()

    return HelperContext(
        jobs_dir=repo_root / "var" / "jobs",
        audit_log_path=repo_root / "var" / "audit_log.jsonl",
        claims_dir=repo_root / "var" / "claims",
        units_dir=Path("/etc/systemd/system"),
        helper_path=str(repo_root / "bin" / "catalyst-job-helper"),
        cc_client=cc_client,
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
    credential_path = Path(
        os.environ.get(
            "CATALYST_JOB_CREDENTIAL",
            "/etc/credstore.encrypted/catalyst_job_master_credential",
        )
    )

    try:
        ctx = build_context(verb, repo_root=repo_root, credential_path=credential_path)
        result = dispatch(verb, args, sudo_user=sudo_user, ctx=ctx)
    except (HelperError, credential.CredentialDecryptError) as exc:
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
