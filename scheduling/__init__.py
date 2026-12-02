"""Pure scheduling logic for catalyst_job_scheduler - no systemd, sudo, or
Catalyst Center I/O here (see each module's own docstring). Kept separate
from the root-mediated helper (not built yet - see docs/adr/0003/0006) so
the calendar math and unit-file rendering can be fully unit-tested on any
platform, including this dev machine, which has no systemd/Linux VM at
all (see docs/ROADMAP.md's own "verify against the real host" caveats -
this package is deliberately NOT one of the things that needs that).
"""
