# Pipeline: refresh-registry

## Purpose

Keeps this tool's own list of device systems it can manage up to date
automatically, by pulling the current list from the source of truth
once a day, instead of relying on anyone to update it by hand.

## Scope

- Covers refreshing the list only. Does not touch any job, schedule,
  or device.
- Any change found is applied immediately on this same run — there is
  no "hold for someone to approve it first" step.
- If the source of truth can't be reached, or returns something this
  tool doesn't recognize, nothing is changed — the existing,
  already-working list is left exactly as it was.
- There's currently no alert raised specifically for this check's own
  outcome — only a summary returned to whatever invoked it directly.
  Tracked as a known gap, not yet addressed.

## Operation

![Pipeline: refresh-registry - fetch, diff, overwrite, adopt-and-notify](../images/refresh-registry-pipeline-flow.png)

*Source: [`docs/diagrams/generate_diagrams.py`](../diagrams/generate_diagrams.py) (function `draw_refresh_registry_pipeline`).*

1. Runs automatically once a day.
2. Pulls the current list of device systems from the source of truth.
3. If that pull fails for any reason, stops here and changes
   nothing — the tool keeps using whatever list it already had.
4. Otherwise, compares the new list against what it already had, and
   works out what was added, removed, or changed.
5. Replaces its own stored list with the new one. Any change —
   including a device system's own connection details changing —
   takes effect immediately on this same run, not after a separate
   approval step.

## Execution

Runs automatically once a day under this tool's own highest level of
access on the system it runs on — it doesn't need to borrow any other
account's access to do this one task.

## End states

| Outcome | What you'd actually see | What it means |
|---|---|---|
| Refreshed, no changes | A summary showing zero added/removed/changed | Normal — the list was already up to date |
| Refreshed, with changes | A summary listing what was added/removed/changed | Normal — the list has been updated to match the source of truth; changes are already in effect |
| Failed to refresh | No alert today (see Scope above); the existing list is left untouched | The source of truth couldn't be reached or returned something unexpected; nothing was changed, so there's no immediate risk, but the list may now be stale until this succeeds on a later run |

---

### Technical references

[ADR-0009](../adr/0009-netbox-sourced-instance-registry-refresh.md)
(this check's own design).
