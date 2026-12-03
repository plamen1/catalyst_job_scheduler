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
    """Counterpart for `stop` - NOT yet called from helper.dispatch's own
    stop handler (M3's own known gap, see docs/ROADMAP.md): a stopped
    job's timer unit stays enabled until this is wired in, so a already-
    stopped job's timer can still fire once more before this runs.
    dispatch._handle_fire's own job_status check is the backstop for
    that race in the meantime, not a substitute for actually disabling
    the timer.
    """
    _run_systemctl(
        "disable",
        "--now",
        sched_units.timer_unit_name(job_id),
        systemctl_bin=systemctl_bin,
    )
