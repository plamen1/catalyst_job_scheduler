"""The real I/O boundary: re-escalates via `sudo` into the root-mediated
helper (`helper/cli.py`), after `translate.py` reshapes netauto's own
call into that program's argv shape. Runs as `netauto-svc` - this
process itself never touches a credential or a privileged path; `sudo`
is what crosses into root, authorized by its own dedicated sudoers file
(not the shared `netauto-operators`/`netauto-admins` rule - see
docs/ROADMAP.md's M6 entry), never `SETENV` (same reasoning as
automation-design doc 14 §14.4's own launcher).

Not wired to a real installed path anywhere yet - no sudoers file, no
real `/opt/automation/catalyst_job_scheduler` checkout. `netauto`'s own
`registry.py` points its `catalyst_job` domain's `entry_point` at this
module's eventual installed location (M7's job).
"""

from __future__ import annotations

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


def build_sudo_command(
    argv: List[str],
    *,
    helper_path: str = DEFAULT_HELPER_PATH,
    sudo_bin: str = DEFAULT_SUDO_BIN,
) -> List[str]:
    """Pure - the actual shape of the sudo call this process makes.
    Separated from main() so it's testable without a real subprocess.
    """
    action, _env_name, request = parse_netauto_argv(argv)
    helper_args = translate_to_helper_args(action, request)
    return [sudo_bin, helper_path, *helper_args]


def main(argv: List[str]) -> int:
    try:
        cmd = build_sudo_command(argv)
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
