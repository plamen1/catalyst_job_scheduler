"""Job persistence and audit trail for catalyst_job_scheduler (M2).

Three independent, individually-testable pieces, none of which touch
systemd, sudo, or Catalyst Center:

- `audit_log`: the durable `armed`/`fired`/`missed`/`expired`/`stopped`/
  `completed`/`rejected`/`credential_invalid` trail (docs/adr/0002/0003/
  0004/0006) - an append-only JSONL file, same shape every other tool in
  this program already writes (automation-design doc 13).
- `claims`: the atomic "has this (job_id, occurrence) already fired"
  mutex (docs/adr/0003/0004's duplicate-call prevention) - a marker
  file, not a read-the-log-then-write-the-log race.
- `store`: one immutable definition file per job, status derived from
  the audit log rather than a second mutable copy.

All three take their base directory as a parameter - nothing here reads
a real deployment path. The root-mediated helper (M3) is what will wire
these to `/var/lib/catalyst_job_scheduler/` (or wherever doc 15's
directory-layout convention places it) - not decided yet.
"""
