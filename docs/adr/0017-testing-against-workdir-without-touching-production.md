# ADR-0017: How `-workdir` testing stays isolated from the live production path

- **Status:** Accepted, 2026-12-23.
- **Date:** 2026-12-23.
- **Owner:** see README.md's own Owner section.
- **See also:** [ADR-0001](0001-no-approval-gate-prime-parity.md) (no
  approval gate - relevant to why `arm` has no dry-run mode either),
  [ADR-0008](0008-vault-backed-credentials-and-privilege-split-execution.md),
  [ADR-0014](0014-sealed-vault-pass-systemd-creds-vault-openbao-fork-point.md),
  `docs/findings/netbox-registry-refresh.md` and
  `docs/findings/deploy-and-release.md` (the real-run bugs that
  surfaced the facts this ADR records).

## Context

Real question, asked directly while testing `v0.1.8`/`v0.1.9` on the
real host: `catalyst_job_scheduler-workdir` exists specifically so
ordinary dev work (edits, `git checkout <tag>`, credential testing)
never touches the pinned, symlinked live release
(`/opt/automation/catalyst_job_scheduler`) or the production job
store. But `netauto` is what every operator actually types, and
`netauto`'s own `registry.py` hardcodes the `catalyst_job` domain's
`repo_path` to the live symlink - so does pointing `netauto` at
`-workdir` for a test run actually work, and if it did, would it risk
writing real state into production?

**First answer given this session turned out wrong, and matters enough
to record precisely rather than silently correct in conversation.**
`netauto/src/netauto/registry.py`'s `_catalyst_job_repo_path()` does
have an `NETAUTO_CATALYST_JOB_REPO` environment override (and every
other domain has its own `NETAUTO_<X>_REPO` equivalent) - this looked
like exactly the mechanism needed. It is not, for two independent
reasons, either one sufficient on its own to make this not work:

1. **The production `netauto` command never lets this override survive
   the call.** `netauto` is a thin wrapper that re-execs via
   `sudo -u netauto-svc` into a root-owned launcher
   (`netauto/deploy/netauto-launcher.sh`), authorized by a sudoers rule
   with **no `SETENV`** (`netauto/deploy/sudoers.d/netauto-operators`) -
   by deliberate design, automation-design doc 14 §14.4: letting a
   caller pass arbitrary environment variables through `sudo` is
   `PYTHONPATH`/`LD_PRELOAD`-style code execution as `netauto-svc`, or
   forged `$SUDO_USER` attribution. The launcher sets only
   `ANSIBLE_VAULT_PASSWORD_FILE`/`ANSIBLE_COLLECTIONS_PATH`/`HOME`/
   `PATH`/`SUDO_USER` itself, hardcoded. Any `NETAUTO_CATALYST_JOB_REPO=...`
   set in the calling shell is simply gone by the time anything runs.
2. **Even without that, it would do nothing for this domain
   specifically.** `catalyst_job`'s own entry point
   (`netauto_bridge/cli.py`, invoked by
   `bin/catalyst-job-netauto-entrypoint`) has its own
   `DEFAULT_HELPER_PATH = "/opt/automation/catalyst_job_scheduler/bin/catalyst-job-helper"` -
   a literal hardcoded string, read from no environment variable and
   never parameterized by `netauto`'s own `repo_path`. Every verb this
   module forwards (`list-catalyst-centers`/`list-templates`/`preview`/
   `status`/`arm`/`stop`) always executes the **live** release's
   `bin/catalyst-job-helper`, regardless of what `registry.py`'s
   `repo_path` resolves to. `NETAUTO_CATALYST_JOB_REPO` genuinely is a
   dev-machine-only knob (`registry.py`'s own comment on the equivalent
   `_fw_repo_path()`: "for local/dev checkouts... cloned as a sibling
   directory on a dev machine") - it was never wired to redirect a real
   deployed invocation at all, for any domain, not just this one.

**Separately, even setting aside whether `netauto` can be redirected at
all: `arm` is not a safe thing to "test" regardless of which checkout
runs it.** `helper/cli.py`'s `build_context()` hardcodes
`units_dir=Path("/etc/systemd/system")` - the real host's real
systemd, with no environment override anywhere. `arm` always writes a
real, enabled timer+service unit there
(`helper/unit_install.write_job_units`), with
`ExecStart={helper_path} fire {job_id}` pointing at whichever
`catalyst-job-helper` actually ran. There is no dry-run/check-mode flag
on `arm` anywhere in `helper/cli.py`/`helper/dispatch.py`. If that
timer is ever allowed to actually fire, it is a real deployment to a
real Catalyst Center device - "testing" cannot make this action itself
safe; only *not letting it fire* can.

## Decision

**Bypass `netauto` entirely for `-workdir` testing - it was never
built to redirect at this tool's own checkout, and no fix to that is
planned.** The supported way to exercise `catalyst_job_scheduler`'s own
code/config changes in `-workdir` without the live release or its
shared production state being touched:

```bash
cd /opt/automation/catalyst_job_scheduler-workdir
sudo ./bin/catalyst-job-helper list-catalyst-centers --env production --request '{}'
sudo ./bin/catalyst-job-helper list-templates --env production --request '{"catalyst_center": "inmum-catalyst-center"}'
sudo ./bin/catalyst-job-helper preview --env production --request '{...}'
```

Run directly, as root (`sudo`), never through `netauto`/
`netauto_bridge`. This is safe for every verb **except `arm`/`stop`**
because:

- `-workdir`'s own `var/` and `config/catalyst_centers.json` are
  **not** symlinked into `/opt/automation/shared/catalyst_job_scheduler/` -
  that symlinking only ever happens for a release `deploy.sh` clones
  under `releases/catalyst_job_scheduler/<tag>/`
  (`scripts/deploy.sh`'s own header comment: "Ordinary git work
  continues in catalyst_job_scheduler-workdir exactly as it always
  has"). Reads/writes against `-workdir`'s copies of these paths are
  fully disconnected from the live release's job store, audit log, and
  registry.
- Running as root sidesteps every ownership/ACL question this ADR
  would otherwise have to re-derive for an ad-hoc dev checkout
  (`-workdir` is an ordinary, non-privilege-separated `git clone`,
  unlike the live release - see `docs/adr/0008`'s precedent in
  `aws_prefix_update` for the equivalent "workdir stays unlocked"
  decision in a sibling project).

**`arm` stays genuinely untestable in isolation, and that is accepted,
not fixed here.** The only mitigation already in the code: `stop`
marks a job stopped in the job store even though it does not disable
the generated timer unit (`helper/dispatch.py`'s own documented
`_handle_stop` gap, tracked in `docs/ROADMAP.md` M3), and `_handle_fire`
checks job status before doing anything and skips a stopped job as a
no-op. So `arm` → immediately `stop`, before the scheduled time, will
not push anything real to a device - but it does install a real
systemd unit on the real host for that window, and leaves an orphaned
one behind afterward (`systemctl disable --now <unit>` + delete the
unit files, by hand - no automation for this yet). **Use `preview`
instead of `arm` whenever the actual question is "would this template/
device/tag resolve and deploy correctly"** - it is the tool's own
purpose-built, non-committing dry-run against the real Catalyst Center
API (ADR-0010/ADR-0013), with zero systemd or job-store side effects.
Reserve `arm` for when a real, scheduled job is actually intended.

## Alternatives considered

- **Add a `CATALYST_JOB_HELPER_PATH`/`CATALYST_JOB_REPO`-style
  override to `netauto_bridge/cli.py`, and get `NETAUTO_CATALYST_JOB_REPO`
  SETENV'd through sudo.** Rejected: SETENV is rejected fleet-wide by
  automation-design doc 14 §14.4 for exactly the reason given there
  (arbitrary env passthrough as `netauto-svc` is code execution as that
  account) - carving out one variable for this domain only would be a
  narrower version of the same hole, and still wouldn't make `arm`
  itself safe to test even if it worked.
- **A `--dry-run`/`--check` flag on `arm` that validates without
  writing a unit.** Genuinely useful, not built here - out of scope for
  this ADR (which records how testing works *today*, against the real
  code that exists), worth its own future ADR if the tool owner wants
  it; noted in `docs/ROADMAP.md`.
- **Give `-workdir` the same privilege-separated ownership the live
  release has**, so testing doesn't need `sudo`/root at all. Rejected,
  same reasoning as `aws_prefix_update`'s ADR-0008 precedent: that
  would force every ordinary `git commit` in `-workdir` through `sudo`
  too, for no real security gain (nothing in `-workdir` is reachable by
  anyone without real host access in the first place).

## Consequences

- Nobody should set `NETAUTO_CATALYST_JOB_REPO` expecting it to affect
  a real `netauto catalyst_job ...` invocation on this host - it
  silently does nothing, for the two independent reasons in Context.
  Any future README/runbook text for this tool must not suggest it
  does.
- `-workdir` testing for `list-catalyst-centers`/`list-templates`/
  `preview`/`status` is safe today, by construction (no shared-state
  symlink), without needing any new code.
- `arm`/`stop` have no safe isolated test path and are not expected to
  get one without further work (see "Alternatives considered" above);
  anyone testing scheduling behavior needs to accept a real, if
  short-lived and harmless-if-stopped-in-time, systemd unit on the real
  host.
