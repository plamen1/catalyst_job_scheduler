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

**Related, still-open, NOT fixed in this same pass**: `stop` still
never calls `unit_install.disable_job_timer` - a stopped job's timer
unit stays enabled (now that `arm` actually enables it for real, this
matters more than it did when the gap was purely theoretical).
`_handle_fire`'s own `job_status` check is still the only backstop
against that race - see docs/ROADMAP.md's own M3 entry for the
original note.
