"""Atomic `(job_id, occurrence_time)` claim - ADR-0003/0004's
duplicate-call prevention, implemented as a real mutex rather than a
read-the-log-then-append race.

`os.open(..., O_CREAT | O_EXCL)` is atomic on both POSIX and Windows -
unlike `fcntl.flock`, which does not exist on Windows at all, so this
needs to be exercised here, on this dev machine, not deferred until
there's a Linux host to test against. A claim is never released once
taken: each `(job_id, occurrence_time)` pair fires at most once, ever,
by design (ADR-0002 - "late is worse than never," never retried).

`audit_log.py` stays the authoritative, human-readable record of WHAT
happened; this module only answers WHO GOT THERE FIRST. Winning a claim
writes nothing to the audit trail by itself - ADR-0003's "claim, then
act" still means write `fired` immediately after a successful claim,
before the Catalyst Center call, not instead of it.
"""

from __future__ import annotations

import os
from pathlib import Path


def _claim_path(claims_dir: Path, job_id: str, occurrence_key: str) -> Path:
    # ":" is illegal in a Windows filename - occurrence_key's rendered
    # form (scheduling.calendar.occurrence_key) has two of them
    # ("...T02:00:00Z"). Stripped defensively here too, so a future
    # change to that format can't silently break this on Windows.
    safe_key = occurrence_key.replace(":", "")
    return claims_dir / f"{job_id}__{safe_key}.claim"


def claim_occurrence(claims_dir: Path, job_id: str, occurrence_key: str) -> bool:
    """Try to claim `(job_id, occurrence_key)`. Returns True if this
    call won the claim, False if something else already holds it.
    """
    claims_dir.mkdir(parents=True, exist_ok=True)
    path = _claim_path(claims_dir, job_id, occurrence_key)
    try:
        fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    os.close(fd)
    return True


def is_claimed(claims_dir: Path, job_id: str, occurrence_key: str) -> bool:
    return _claim_path(claims_dir, job_id, occurrence_key).is_file()
