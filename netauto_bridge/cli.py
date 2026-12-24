"""The real I/O boundary: runs as `netauto-svc`, after `translate.py`
reshapes netauto's own call into `helper/cli.py`'s own argv shape.

**Two paths, not one (docs/adr/0008).** `arm`/`stop` are the only
verbs that still need root (writing/removing systemd unit files,
ADR-0003's privilege boundary) - this process re-escalates via `sudo`
for exactly those two, authorized by its own dedicated sudoers file
(not the shared `netauto-operators`/`netauto-admins` rule - see
docs/ROADMAP.md's M6 entry), never `SETENV` (same reasoning as
automation-design doc 14 §14.4's own launcher). Every other verb
(`list-catalyst-centers`/`list-templates`/`preview`/`status`) needs no
root crossing of its OWN - this process invokes the helper directly,
with no `sudo` anywhere in that call, which also means `$SUDO_USER` is
never reset away from whatever this process's own environment already
carries. `netauto-svc` reads the two ENCRYPTED credential files
directly as a `catalyst-job-vault` member (docs/adr/0012); the vault-
PASS that decrypts them is sealed (docs/adr/0014) and reached through
a single, fixed, wildcard-free `sudo` grant instead
(`bin/catalyst-job-vault-pass-script`, invoked internally by
`ansible-vault` itself, not by this module) - `netauto-svc` is not a
member of any group that can read the vault-pass directly anymore.

Not wired to a real installed path anywhere yet - no sudoers file, no
real `/opt/automation/catalyst_job_scheduler` checkout. `netauto`'s own
`registry.py` points its `catalyst_job` domain's `entry_point` at this
module's eventual installed location (M7's job).
"""

from __future__ import annotations

import getpass
import os
import subprocess  # nosec
import sys
from typing import List

from netauto_bridge.translate import (
    TranslateError,
    parse_netauto_argv,
    translate_to_helper_args,
)

DEFAULT_HELPER_PATH = "/opt/automation/catalyst_job_scheduler/bin/catalyst-job-helper"
DEFAULT_SUDO_BIN = "sudo"

# The only two verbs that still cross into root (docs/adr/0008) -
# writing/removing a systemd unit file, ADR-0003's own privilege
# boundary, unrelated to credentials. Every other verb this module
# forwards runs the helper directly, as netauto-svc.
_ROOT_MEDIATED_VERBS = ("arm", "stop")

# docs/adr/0018 - the verbs that need the real human's own identity
# attached (`who`), captured HERE because this is the one point in the
# whole chain where it's both still available AND ships inside this
# repo's own tag-pinned release (no netauto-side version-skew risk;
# see docs/adr/0018's own rationale). Same set as _ROOT_MEDIATED_VERBS
# today, kept separate since the two lists exist for unrelated reasons
# and aren't guaranteed to stay identical forever.
_WHO_CAPTURED_VERBS = ("arm", "stop")


def _capture_who() -> str:
    """The real human who invoked `netauto`, recovered from $SUDO_USER -
    set by the FIRST, human->netauto-svc sudo hop (netauto's own
    `netauto-launcher.sh` explicitly re-exports it so it survives into
    this process's environment) and still present here, before the
    SECOND hop this module performs below (netauto-svc->root) strips
    it (that hop's own sudoers grant carries no SETENV, deliberately -
    see deploy/sudoers.d/netauto-svc). Falls back to the OS user for a
    raw, non-sudo invocation (local dev/testing) - same fallback shape
    automation-design doc 14 §14.5's own `actual_who` fact uses.
    """
    return os.environ.get("SUDO_USER") or getpass.getuser()


def build_command(
    argv: List[str],
    *,
    helper_path: str = DEFAULT_HELPER_PATH,
    sudo_bin: str = DEFAULT_SUDO_BIN,
) -> List[str]:
    """Pure reshaping, plus one environment read (docs/adr/0018) for the
    two verbs that need it - the actual command this process runs,
    with or without `sudo` depending on the verb. Separated from
    main() so it's testable without a real subprocess.
    """
    action, _env_name, request = parse_netauto_argv(argv)
    if action in _WHO_CAPTURED_VERBS:
        request = dict(request)
        request["who"] = _capture_who()
    helper_args = translate_to_helper_args(action, request)
    if action in _ROOT_MEDIATED_VERBS:
        return [sudo_bin, helper_path, *helper_args]
    return [helper_path, *helper_args]


def main(argv: List[str]) -> int:
    try:
        cmd = build_command(argv)
    except TranslateError as exc:
        print(f"usage error: {exc}", file=sys.stderr)
        return 2

    # Real subprocess I/O - unverified against a real host (no sudo on
    # this dev machine), same status as every other subprocess call in
    # this project. Inherits stdio so the helper's own stdout/stderr
    # reach netauto's caller unchanged.
    result = subprocess.run(cmd)  # nosec
    return result.returncode


def run() -> None:
    """Zero-arg entry point for `[project.scripts]` (pyproject.toml)."""
    sys.exit(main(sys.argv[1:]))


if __name__ == "__main__":
    run()
