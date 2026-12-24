# Findings: `arm` wrote unit files but never enabled them

Not a design decision (M1/M3 already decided the timer+service unit
shape, and ADR-0003 already decided root mediates `arm` - this is a
bug in what `arm` actually did with that), per automation-design
doc 06 §6.3.

## `_handle_arm` never called `enable_job_timer` (2026-12-24)

Real gap, tool owner directly, after the first real end-to-end
`arm`/`stop` test the day before: "tested arm which apparently work
but did not execute against the target device." `arm` itself
"succeeded" - it returned a clean `{"job_id": ..., "on_calendar": ...}`
and the audit log shows `armed` - but the job's own systemd timer never
actually ran. `systemctl status` on it (`tshoot/log_output.txt`)
confirmed why:

```
○ catalyst-job-cj-d91d128bff2c.timer - catalyst_job_scheduler recurring job cj-d91d128bff2c
     Loaded: loaded (/etc/systemd/system/catalyst-job-cj-d91d128bff2c.timer; disabled; preset: disabled)
     Active: inactive (dead)
    Trigger: n/a
```

`disabled` and `Trigger: n/a` - systemd never scheduled anything for
it, because nothing ever told it to. Root cause, found by reading
`helper/dispatch.py`'s `_handle_arm` directly: it calls
`unit_install.write_job_units(...)` (renders and writes the timer and
service unit files to disk) and then returns - it never calls
`unit_install.enable_job_timer(job_id)`, even though that function
already existed (`daemon-reload`, then `systemctl enable --now` the
timer) specifically for this. Writing a unit file to
`/etc/systemd/system/` has no effect on its own; systemd has to be
told to pick it up and activate it. This was flagged in `unit_install.py`'s
own module docstring as "real process I/O this dev machine has no
systemd to verify against" - true, but the gap was never actually
wired in, not just unverified.

Fixed same day: `_handle_arm` now calls `unit_install.enable_job_timer(job_id)`
right after `write_job_units`, wrapping a `SystemctlError` into
`HelperError` so a failure here surfaces cleanly instead of as a raw
traceback. Tests mock this out via a new autouse fixture
(`_fake_enable_job_timer` in `tests/test_helper_dispatch.py`) - real
`systemctl` calls still can't run on this dev machine (or CI), so
every existing `arm` test is unaffected; a dedicated
`test_arm_enables_the_job_timer` asserts the real call happens, and
`test_arm_wraps_systemctl_failure_as_helper_error` covers the error
path.

## `stop` left the unit files behind too (2026-12-24, same day)

Fixed in the same session, after the tool owner tested `stop` on a
real, now-correctly-enabled job and noticed the opposite side of this
same gap: "I see the job that i stoped remained as a unit... I am
assuming it should be automatically cleaned once we stop it from
netauto but it's not." `_handle_stop` wrote the `stopped` audit event
but never called `unit_install.disable_job_timer` at all - a stopped
job's timer unit stayed `enabled` and could, per the existing
ROADMAP-documented race, still fire once more (`_handle_fire`'s own
`job_status` check being the only backstop).

Fixed with a new `unit_install.disable_and_remove_job_timer` (disable
--now, delete both unit files via a new `remove_job_units`, then
daemon-reload so systemd fully forgets the job), wired into
`_handle_stop` right after the audit write. Deliberately never
touches a currently-running `.service` invocation - an in-flight fire
still finishes, same guarantee the docstring already gave.

**Scoped deliberately smaller than it could be**: a job that reaches
its own natural end (`recurrence.end_date` passing, with no explicit
`stop`) does NOT get the same cleanup here. That turned out to be a
much bigger, separate gap on investigation: `ACTION_EXPIRED` and
`job_status() == "expired"` exist in the schema/audit vocabulary, and
`scheduling/calendar.next_occurrence` could detect it, but nothing in
the running code ever calls it or writes that event - a job past its
own `end_date` just keeps its timer sitting there, undetected, today.
Building expiry detection (deciding where it lives - most likely the
periodic `sweep` tick, since that already reads every job's audit
history on a schedule) plus cleanup for it is intentionally deferred
as its own piece of work, not bundled into this fix.
