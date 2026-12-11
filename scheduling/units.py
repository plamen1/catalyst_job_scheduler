"""Job-id validation/generation and systemd timer/service unit-file
rendering.

docs/adr/0003: the root-mediated sudo helper (not built yet) "takes only
a validated job id and installs a fixed template unit" - this module is
that template and that validation, kept separate from the helper itself
so it's testable without root, sudo, or a real systemd. The helper's own
job (M3, not this module) is: validate a job id came from *this* module's
generator (or re-validate its shape) before ever writing it into a path
on disk, a unit name, or a command line.

Fire-time process chain (docs/adr/0003 Decision/docs/adr/0006 Decision 4,
revised by docs/adr/0008): the installed *timer* fires the *service*,
which runs directly as `gnoc-service` (docs/adr/0003's dedicated
execution identity) - no `sudo`, no re-escalation to root at all.
ADR-0008 retired the one reason `fire` ever needed root (`systemd-creds
decrypt` needing it): the credential is now an ansible-vault-encrypted
file, decrypted with this tool's own dedicated vault-pass
(docs/adr/0012), and `fire` never writes or removes a systemd unit
(only `arm`/`stop` do - the one thing that genuinely still needs root,
ADR-0003's own privilege boundary, unrelated to credentials).
`gnoc-service` joined `catalyst-job-vault` specifically so this unit
can decrypt its own credential without crossing a privilege boundary
at all. Because this unit no longer
calls `sudo`, it can set `NoNewPrivileges=true` (doc 14 §14.10's own
note: a unit whose `ExecStart=` calls `sudo` cannot set this - sudo is
setuid and NNP blocks exactly the privilege-elevation mechanism it
depends on; that constraint no longer applies here).

`RuntimeDirectory=`/`HOME=`/`ANSIBLE_LOCAL_TEMP=` (M4 follow-up,
2026-12-08): `gnoc-service` has no home directory at all
(--no-create-home, docs/adr/0003), and `ansible-vault` (this unit's
first real caller of `helper/vault_credential.py`) may need scratch
space under `~/.ansible/tmp` - unverified either way against a real
host. `RuntimeDirectory=` is systemd's own mechanism for this: it
creates `/run/catalyst-job-scheduler`, owned by `gnoc-service`, before
`ExecStart=` runs, and removes it after - no manual provisioning step,
no directory that has to exist in advance.

`LoadCredentialEncrypted=` (docs/adr/0014, 2026-12-11): replaces
ADR-0012's plaintext `/etc/catalyst-center-automation-svc/.vault_pass`
(group-gated, `catalyst-job-vault`) with a sealed
`vault_pass.cred` - systemd/PID1 itself decrypts it (host-key or TPM2,
whichever this host has) before `ExecStart=` ever runs, and exposes
the plaintext only inside `$CREDENTIALS_DIRECTORY/vault_pass`, a
private, memory-backed path scoped to this one unit instance, gone the
moment it exits. `gnoc-service` needs no group membership at all for
this anymore - systemd itself owns the decrypted copy to the right
user, no chmod/chown of our own involved. `helper/cli.py`'s
`build_context()` prefers `$CREDENTIALS_DIRECTORY/vault_pass` over its
old static-path default whenever `$CREDENTIALS_DIRECTORY` is set (i.e.
whenever this is actually running under a unit that declared this
directive) - see that module's own comment for the fallback this unit
doesn't need, written for the one caller that genuinely has no unit to
run under (`netauto-svc`'s direct `status`/`preview`/`list-templates`).
"""

from __future__ import annotations

import re
import secrets

# DNS-label-shaped: safe to embed in a unit name, a filesystem path
# component, and a sudoers command-line pattern alike, without quoting.
# Deliberately NOT accepting arbitrary text - a job id is a generated
# identifier (see generate_job_id), never typed by an operator.
_JOB_ID_PATTERN = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$")

_JOB_ID_PREFIX = "cj-"


def generate_job_id() -> str:
    return _JOB_ID_PREFIX + secrets.token_hex(6)


def validate_job_id(job_id: str) -> str:
    if not _JOB_ID_PATTERN.match(job_id):
        raise ValueError(
            f"invalid job id {job_id!r} - expected a lowercase "
            "alphanumeric/hyphen slug, as produced by generate_job_id()"
        )
    return job_id


def service_unit_name(job_id: str) -> str:
    return f"catalyst-job-{validate_job_id(job_id)}.service"


def timer_unit_name(job_id: str) -> str:
    return f"catalyst-job-{validate_job_id(job_id)}.timer"


# {job_id}/{on_calendar}/{helper_path} are the ONLY substitutions this
# template accepts (docs/adr/0003/0004) - job_id is validated above,
# on_calendar is rendered by scheduling.calendar.render_on_calendar from
# already-schema-validated Recurrence fields, and helper_path is a fixed,
# deployment-time constant (never operator input) - no free-text operator
# input ever reaches a unit file.
_TIMER_UNIT_TEMPLATE = """[Unit]
Description=catalyst_job_scheduler recurring job {job_id}

[Timer]
OnCalendar={on_calendar}
Persistent=false
Unit={service_unit}

[Install]
WantedBy=timers.target
"""

_SERVICE_UNIT_TEMPLATE = """[Unit]
Description=catalyst_job_scheduler fire {job_id}

[Service]
Type=oneshot
User=gnoc-service
NoNewPrivileges=true
RuntimeDirectory=catalyst-job-scheduler
Environment=HOME=/run/catalyst-job-scheduler
Environment=ANSIBLE_LOCAL_TEMP=/run/catalyst-job-scheduler/.ansible-tmp
LoadCredentialEncrypted=vault_pass:/etc/catalyst-center-automation-svc/vault_pass.cred
ExecStart={helper_path} fire {job_id}
"""


def render_timer_unit(job_id: str, on_calendar: str) -> str:
    validate_job_id(job_id)
    return _TIMER_UNIT_TEMPLATE.format(
        job_id=job_id, on_calendar=on_calendar, service_unit=service_unit_name(job_id)
    )


def render_service_unit(job_id: str, helper_path: str) -> str:
    validate_job_id(job_id)
    return _SERVICE_UNIT_TEMPLATE.format(job_id=job_id, helper_path=helper_path)
