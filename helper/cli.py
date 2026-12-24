"""The argv/environment boundary for this tool's helper. Parses argv
into (verb, args), resolves the invoking identity (see
`_resolve_sudo_user` below), loads the Catalyst Center instance
registry when the verb actually needs one (docs/adr/0007 - the actual
master-credential decrypt happens later, inside the real M4 client,
once it knows WHICH instance's credential entry to open), and turns a
HelperError into a clean nonzero exit instead of a stack trace.

**Not uniformly root anymore (docs/adr/0008).** Only `arm`/`stop`
genuinely need root (writing/removing systemd unit files, ADR-0003's
privilege boundary) and reach this program through `sudo`, so
`$SUDO_USER` is set for them. `list-catalyst-centers`/`list-templates`/
`preview`/`status`/`fire` need no root at all now that the credential
is ansible-vault-encrypted, not `systemd-creds`-encrypted - they run
this program directly, as `netauto-svc` or `gnoc-service`, with no
`sudo` anywhere in their chain, so `$SUDO_USER` is never set for them.
`_resolve_sudo_user` falls back to the real OS user in that case -
still a meaningful, attributable identity (`netauto-svc`/
`gnoc-service`), never "nobody."

Two call shapes, matching how the two sudoers lines (now `arm`/`stop`
only) and the four direct-invocation verbs actually invoke this (see
docs/ROADMAP.md's M3 entry):
  <helper> fire <job_id>              - the fire-time service unit's
                                         ExecStart= (scheduling/units.py),
                                         no sudo
  <helper> stop <job_id>              - via sudo (netauto-svc -> root)
  <helper> status <job_id> <deployment_id>
  <helper> list-catalyst-centers
  <helper> list-templates --request '{"catalyst_center": "..."}'
  <helper> preview --request '{"catalyst_center": "...", "template_id": "..."}'
  <helper> arm --request '{"catalyst_center": "...", ...}'   (full JobRequest, minus requester) - via sudo
  <helper> refresh-registry            - root-run, own timer (docs/adr/0009), no sudo needed (already root)
  <helper> sweep                       - gnoc-service's own 5-minute timer (docs/adr/0015), no sudo

Not wired to a real, deployed path anywhere yet - no sudoers file, no
real ansible-vault-encrypted credential file, no real Catalyst Center
client (M4). This is the program those pieces will eventually point at.
"""

from __future__ import annotations

import getpass
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

from helper import cc_registry, netbox_registry, vault_credential
from helper import cc_client as cc_client_module
from helper.cc_client import RequestsCatalystCenterClient
from helper.dispatch import HelperContext, HelperError, dispatch

_POSITIONAL_JOB_ID_VERBS = ("fire",)
_STOP_VERB = "stop"
_LIST_JOBS_VERB = "list-jobs"
_NO_ARGS_VERBS = ("list-catalyst-centers", "refresh-registry", "sweep")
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

    if verb == _STOP_VERB:
        # docs/adr/0018 - `who` is a second, OPTIONAL positional (never
        # required - fire's own shape above stays untouched; fire has
        # no caller-supplied `who` of its own at all, it inherits the
        # job's own arm-time attribution from storage instead).
        if len(rest) not in (1, 2):
            raise UsageError(f"usage: <helper> {verb} <job_id> [who]")
        payload: Dict[str, Any] = {"job_id": rest[0]}
        if len(rest) == 2:
            payload["who"] = rest[1]
        return verb, payload

    if verb == _LIST_JOBS_VERB:
        # automation-design doc 17/ADR-0007 - active-only by default;
        # `--all` (the only flag this verb accepts) also shows stopped/
        # expired jobs. Full history still lives in audit_log.jsonl
        # regardless of this flag.
        if rest not in ([], ["--all"]):
            raise UsageError(f"usage: <helper> {verb} [--all]")
        return verb, {"all": True} if rest else {}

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
# "refresh-registry" needs it too (docs/adr/0009) - it diffs the
# existing registry against what NetBox returns before overwriting it.
_NEEDS_REGISTRY = (
    "list-catalyst-centers",
    "list-templates",
    "preview",
    "arm",
    "fire",
    "status",
    "refresh-registry",
)


def build_context(verb: str, *, repo_root: Path, registry_path: Path) -> HelperContext:
    # docs/adr/0007 - loaded once per invocation; empty for "stop".
    registry = (
        cc_registry.load_registry(registry_path) if verb in _NEEDS_REGISTRY else {}
    )

    # Absolute paths into THIS tool's own venv, not bare names resolved
    # via PATH - docs/adr/0009 added ansible-core/the netbox.netbox
    # collection to this venv specifically, but relying on PATH to find
    # them would break for `fire`'s own systemd unit, which sets no
    # PATH at all (unlike `refresh-registry`'s own unit, which does).
    # Still overridable, for tests and for a deployment layout that
    # genuinely differs.
    venv_bin = repo_root / ".venv" / "bin"
    # docs/adr/0014 (supersedes ADR-0012's plaintext .vault_pass, same
    # one-key-per-tool isolation kept): no plaintext master password
    # sits on disk anywhere anymore. Three ways this resolves, checked
    # in order:
    #   1. CATALYST_JOB_VAULT_PASS set explicitly - an override, for
    #      tests or an unusual deployment; always wins outright.
    #   2. CREDENTIALS_DIRECTORY set (systemd sets this automatically
    #      for any unit declaring LoadCredential=/LoadCredentialEncrypted=,
    #      see scheduling/units.py's fire-time unit and deploy/systemd/
    #      catalyst-job-registry-refresh.service) - systemd/PID1 has
    #      already decrypted the sealed vault-pass into
    #      $CREDENTIALS_DIRECTORY/vault_pass, a private, memory-backed
    #      path scoped to this one unit instance; read it from there.
    #   3. Neither is set - this is netauto-svc's own direct,
    #      non-unit invocation (status/preview/list-templates,
    #      docs/adr/0008 - no systemd unit to hang a credential on at
    #      all). Falls back to bin/catalyst-job-vault-pass-script - an
    #      ansible-vault "vault password script" (executable bit set,
    #      ansible-core's own documented mechanism): ansible-vault runs
    #      it and uses its stdout as the password, and that script's
    #      own job is a single `sudo -n systemd-creds decrypt` call
    #      against the one fixed, wildcard-free sudoers grant
    #      deploy/sudoers.d/netauto-svc adds for exactly this.
    _credentials_dir = os.environ.get("CREDENTIALS_DIRECTORY")
    _default_vault_pass_path = (
        str(Path(_credentials_dir) / "vault_pass")
        if _credentials_dir
        else str(repo_root / "bin" / "catalyst-job-vault-pass-script")
    )
    vault_pass_path = Path(
        os.environ.get("CATALYST_JOB_VAULT_PASS", _default_vault_pass_path)
    )
    cc_credentials_path = Path(
        os.environ.get(
            "CATALYST_JOB_CREDENTIALS",
            str(repo_root / "config" / "catalyst_center_credentials.yml"),
        )
    )
    tls_policy_path = Path(
        os.environ.get(
            "CATALYST_JOB_TLS_POLICY", str(repo_root / "config" / "tls_policy.json")
        )
    )
    # docs/adr/0015 - "sweep" only; resolved unconditionally like every
    # other path default above (cheap, no file I/O at resolution time),
    # not verb-gated here either.
    webex_notify_path = Path(
        os.environ.get(
            "CATALYST_JOB_WEBEX_NOTIFY",
            str(repo_root / "authentication" / "webex_notify.yml"),
        )
    )
    # docs/adr/0016 - the NOT-secret counterpart, config/ not
    # authentication/ (same category as tls_policy_path above).
    webex_room_config_path = Path(
        os.environ.get(
            "CATALYST_JOB_WEBEX_ROOM_CONFIG",
            str(repo_root / "config" / "webex_notify.yml"),
        )
    )
    sweep_watermark_path = repo_root / "var" / "sweep_watermark.json"
    ansible_vault_bin = os.environ.get(
        "CATALYST_JOB_ANSIBLE_VAULT_BIN", str(venv_bin / "ansible-vault")
    )
    ansible_inventory_bin = os.environ.get(
        "CATALYST_JOB_ANSIBLE_INVENTORY_BIN", str(venv_bin / "ansible-inventory")
    )

    # M4 - constructed unconditionally (cheap: no file I/O at
    # construction time, see cc_client.py's own docstring), so there is
    # no verb-gating needed here to keep `arm`/`stop`/`refresh-registry`
    # from ever touching the credential/TLS-policy files.
    cc_client = RequestsCatalystCenterClient(
        vault_pass_path=vault_pass_path,
        credentials_path=cc_credentials_path,
        tls_policy_path=tls_policy_path,
        ansible_vault_bin=ansible_vault_bin,
        # docs/adr/0011 - falls back to cc_client.py's own hardcoded
        # constant (the real, intended default) when unset; the env
        # var exists only for tests/an unusual deployment, same
        # "default + override" shape as ansible_vault_bin above.
        template_project_name=os.environ.get(
            "CATALYST_JOB_TEMPLATE_PROJECT", cc_client_module.TEMPLATE_PROJECT_NAME
        ),
    )

    # docs/adr/0009 - only "refresh-registry" uses these two; every
    # other verb gets None and never looks at them. Unset env vars
    # leave the None default, so a deployment that never configures
    # refresh-registry gets a clean HelperError (dispatch.py's own
    # check) instead of a guessed, likely-wrong path.
    netbox_inventory_env = os.environ.get("CATALYST_JOB_NETBOX_INVENTORY")
    netbox_auth_env = os.environ.get("CATALYST_JOB_NETBOX_AUTH")
    ansible_collections_env = os.environ.get("CATALYST_JOB_ANSIBLE_COLLECTIONS")

    return HelperContext(
        jobs_dir=repo_root / "var" / "jobs",
        audit_log_path=repo_root / "var" / "audit_log.jsonl",
        claims_dir=repo_root / "var" / "claims",
        units_dir=Path("/etc/systemd/system"),
        helper_path=str(repo_root / "bin" / "catalyst-job-helper"),
        cc_client=cc_client,
        registry=registry,
        registry_path=registry_path,
        netbox_inventory_path=(
            Path(netbox_inventory_env) if netbox_inventory_env else None
        ),
        netbox_auth_path=Path(netbox_auth_env) if netbox_auth_env else None,
        ansible_collections_path=(
            Path(ansible_collections_env) if ansible_collections_env else None
        ),
        vault_pass_path=vault_pass_path,
        cc_credentials_path=cc_credentials_path,
        tls_policy_path=tls_policy_path,
        ansible_vault_bin=ansible_vault_bin,
        ansible_inventory_bin=ansible_inventory_bin,
        webex_notify_path=webex_notify_path,
        webex_room_config_path=webex_room_config_path,
        sweep_watermark_path=sweep_watermark_path,
    )


def _resolve_sudo_user() -> str:
    """The invoking identity to attribute this action to. `$SUDO_USER`
    (set by sudo itself) when a verb actually went through sudo
    (`arm`/`stop`); otherwise (docs/adr/0008 - `list-catalyst-centers`/
    `list-templates`/`preview`/`status`/`fire` all run this program
    directly now) falls back to the real OS user running this process -
    `netauto-svc` or `gnoc-service`, never empty. This is not a weaker
    attribution than before: `fire`'s old `fired_by` was always
    literally `"gnoc-service"` anyway (sudoers only ever let that one
    account invoke it), achieved via `$SUDO_USER` purely incidentally.
    """
    return os.environ.get("SUDO_USER") or getpass.getuser()


def main(argv: List[str]) -> int:
    try:
        verb, args = parse_argv(argv)
    except UsageError as exc:
        print(f"usage error: {exc}", file=sys.stderr)
        return 2

    sudo_user = _resolve_sudo_user()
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
        vault_credential.CredentialDecryptError,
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
