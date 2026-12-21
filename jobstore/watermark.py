"""The missed-job sweep's own "swept up to" marker (docs/adr/0015
Decision item 5) - one small file inside the already-existing, already-
shared `var/` tree, read/written only by the sweep itself.

Exists specifically to avoid an alert storm on the sweep's first-ever
run: without it, a job armed months ago with a long recurrence history
would have every one of its past gaps evaluated against the audit log
in a single tick, and genuinely missed occurrences from long ago would
all alert at once. `load_watermark` returns `now` when the file doesn't
exist yet - the very first tick only ever looks forward from the
moment the sweep started existing, never backfills history.

Chosen over a bounded lookback window (ADR-0015's own Alternatives):
a window has a ceiling on how long an outage it can still catch, and
ADR-0002's sweep exists specifically for the case where the automation
VM itself was down - an outage of unknown length. A persistent
watermark has no such ceiling.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path


def load_watermark(path: Path, *, now: datetime) -> datetime:
    """Returns the stored "swept up to" timestamp, or `now` if the file
    doesn't exist yet (first-ever run) or is unreadable/malformed - a
    corrupted watermark file must never crash the sweep or, worse,
    silently resolve to the epoch and replay all history. Failing
    forward to `now` is the same "don't backfill" safety the missing-
    file case already has, not a weaker fallback.
    """
    if not path.is_file():
        return now
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return datetime.fromisoformat(data["swept_until"])
    except (OSError, ValueError, KeyError, TypeError):
        return now


def save_watermark(path: Path, when: datetime) -> None:
    if when.tzinfo is None:
        raise ValueError("when must be timezone-aware")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(
        json.dumps({"swept_until": when.astimezone(timezone.utc).isoformat()}),
        encoding="utf-8",
    )
    tmp_path.replace(path)  # atomic on both POSIX and Windows, same as store.create_job
