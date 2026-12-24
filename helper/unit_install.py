"""Writes the rendered timer+service unit files (scheduling/units.py's
templates) to a real systemd unit directory, and the systemctl calls
that make them live. File-writing is pure enough to unit-test with
tmp_path; the systemctl half is real process I/O this dev machine has
no systemd to verify against (same "flagged, not assumed" status as
scheduling/calendar.py's non-UTC OnCalendar= timezone question).
"""

from __future__ import annotations

import subprocess  # nosec
from pathlib import Path
from typing import Tuple

from scheduling import units as sched_units


def write_job_units(
    units_dir: Path, job_id: str, on_calendar: str, helper_path: str
) -> Tuple[Path, Path]:
    """Renders and writes this job's timer+service unit pair. Returns
    (timer_path, service_path). Overwrites if either already exists -
    job ids are generated, never reused (scheduling.units.generate_job_id),
    so this should never collide with an existing job's own units in
    practice; it's not guarded against here because a job id collision
    would be a bug in the generator, not a case this function should
    paper over.
    """
    units_dir.mkdir(parents=True, exist_ok=True)
    on_cal_rendered = sched_units.render_timer_unit(job_id, on_calendar)
    service_rendered = sched_units.render_service_unit(job_id, helper_path)

    timer_path = units_dir / sched_units.timer_unit_name(job_id)
    service_path = units_dir / sched_units.service_unit_name(job_id)
    timer_path.write_text(on_cal_rendered, encoding="utf-8")
    service_path.write_text(service_rendered, encoding="utf-8")
    return timer_path, service_path


class SystemctlError(Exception):
    """A systemctl call itself failed - distinct from a bad unit file,
    which would already have been caught by write_job_units' own
    templates being fixed/validated input.
    """


def _run_systemctl(*args: str, systemctl_bin: str = "systemctl") -> None:
    try:
        # Same reasoning as credential.py's own systemd-creds call:
        # fixed argument list, no shell=True, args built entirely from
        # this module's own validated job_id/unit names, never
        # operator-typed text.
        subprocess.run(  # nosec
            [systemctl_bin, *args], check=True, capture_output=True, text=True
        )
    except FileNotFoundError as exc:
        raise SystemctlError(f"{systemctl_bin!r} not found on PATH") from exc
    except subprocess.CalledProcessError as exc:
        raise SystemctlError(
            f"systemctl {' '.join(args)} failed (exit {exc.returncode}): "
            f"{exc.stderr.strip() if exc.stderr else '(no stderr)'}"
        ) from exc


def enable_job_timer(job_id: str, *, systemctl_bin: str = "systemctl") -> None:
    """daemon-reload (unit files changed on disk) then enable --now the
    timer. Real systemd process I/O - not unit-tested, not verified
    against a real host, same status as netauto.dispatch.run()'s own
    ansible-playbook call.
    """
    _run_systemctl("daemon-reload", systemctl_bin=systemctl_bin)
    _run_systemctl(
        "enable",
        "--now",
        sched_units.timer_unit_name(job_id),
        systemctl_bin=systemctl_bin,
    )


def disable_job_timer(job_id: str, *, systemctl_bin: str = "systemctl") -> None:
    """Counterpart for `stop` (now wired into `_handle_stop` - see
    `disable_and_remove_job_timer` below). disable --now the timer -
    never touches the `.service` unit's own running state, so an
    in-flight fire still finishes; dispatch._handle_fire's own
    job_status check is the backstop for the narrow race between a
    stop landing and an occurrence already claimed just before it.
    """
    _run_systemctl(
        "disable",
        "--now",
        sched_units.timer_unit_name(job_id),
        systemctl_bin=systemctl_bin,
    )


def remove_job_units(units_dir: Path, job_id: str) -> None:
    """Deletes this job's timer+service unit files if present - the
    file-I/O counterpart to write_job_units, same testable-with-
    tmp_path shape. Missing files are not an error - stop should
    still succeed if a unit was already removed by some earlier,
    partially-failed attempt.
    """
    (units_dir / sched_units.timer_unit_name(job_id)).unlink(missing_ok=True)
    (units_dir / sched_units.service_unit_name(job_id)).unlink(missing_ok=True)


def disable_and_remove_job_timer(
    units_dir: Path, job_id: str, *, systemctl_bin: str = "systemctl"
) -> None:
    """`stop`'s own full counterpart to `arm`'s write_job_units +
    enable_job_timer pair (real-usage finding, tool owner, 2026-12-24:
    "I see the job that i stopped remained as a unit... it should be
    automatically cleaned once we stop it"). disable --now the timer,
    delete both unit files, then daemon-reload so systemd fully
    forgets the job - without that last reload systemd keeps reporting
    it as loaded-but-not-found instead of simply gone. Deliberately
    never touches a currently-running `.service` invocation (same
    guarantee `disable_job_timer` already gives) - deleting its unit
    file while it runs does not stop it; the process already holds
    whatever it needs.
    """
    disable_job_timer(job_id, systemctl_bin=systemctl_bin)
    remove_job_units(units_dir, job_id)
    _run_systemctl("daemon-reload", systemctl_bin=systemctl_bin)
