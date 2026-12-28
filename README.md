# catalyst_job_scheduler

## Purpose

Triggers pre-defined Cisco Catalyst Center template-deployment jobs on a
recurring cadence (daily/weekly/monthly — weekly can also repeat every N
weeks instead of every week, see
[docs/adr/0022-weekly-recurrence-interval.md](docs/adr/0022-weekly-recurrence-interval.md))
until stopped. Replaces the
equivalent workflow GNOC currently runs by hand through Cisco Prime. An
operator picks a Catalyst Center instance (from a configured list) and a
template (from that Catalyst Center's own template catalog) — **not
switches**: each template already carries its own fixed, hardcoded set
of target switches inside Catalyst Center (see
[docs/adr/0004-recurring-jobs-and-template-owned-switches.md](docs/adr/0004-recurring-jobs-and-template-owned-switches.md)).
The tool installs a persistent, recurring systemd timer that keeps
firing on its own cadence until an operator runs `stop`, or (if given)
its own `recurrence.end_date` passes.

**v1 is recurring-only** — an immediate "run now" and a one-shot future
`schedule` are a deferred future feature, not built into this tool yet;
see [docs/adr/0005-recurring-only-v1-defer-one-shot-and-run-now.md](docs/adr/0005-recurring-only-v1-defer-one-shot-and-run-now.md).

## Owner

TODO — fill in once assigned. Same requirement as every other tool in
this design family (doc 06): this section must be filled in before the
tool is used outside its original author, including the on-call path
if a scheduled job fails or never fires.

## Risk tier

**High**, same as `aws_prefix_update`'s own `sync`/`rollback` — this is
a production-impacting config push against multiple devices in one run.

Unlike every other High-risk tool in this family, **this one
deliberately has no approval/override gate** — see
[docs/adr/0001-no-approval-gate-prime-parity.md](docs/adr/0001-no-approval-gate-prime-parity.md)
for why (parity with the existing Prime-based GNOC workflow, which has
none either) and what substitutes for it (account/group scoping, a hard
per-job switch-count cap, a protected-device deny-list, a dry-run/
preview step — guardrails doing the job an approval step would
otherwise do, doc 02 §D). Recurring jobs (added 2026-12-02, see
[docs/adr/0004-recurring-jobs-and-template-owned-switches.md](docs/adr/0004-recurring-jobs-and-template-owned-switches.md))
run indefinitely with no approval gate re-check per occurrence — ADR-0004
flags, but does not resolve, whether that still matches Prime's own
workflow once a push repeats rather than running once. Since v1 is
recurring-only ([ADR-0005](docs/adr/0005-recurring-only-v1-defer-one-shot-and-run-now.md)),
this is not one job shape among several — it is the only thing this
tool does. All executions also run under one shared, CC-local master
credential rather than per-operator identity — see
[ADR-0006](docs/adr/0006-authentication-architecture-master-credential-and-helper-mediated-access.md).
"Restricted to CLI templates only" is enforced by this tool's own
root-mediated helper (a fixed verb allowlist), not by Catalyst Center's
RBAC — Catalyst Center's own role system has no permission narrower
than "Device Provision: Write" that reaches template deployment at all.

## Requirements

This tool has **no Ansible role at all** (`docs/adr/0003`, amended by
`docs/adr/0006`; netauto's own `docs/adr/0001-python-helper-domain-kind.md`
is what lets it register as a `netauto` domain regardless) — unlike
`obj_fw_block`/`aws_prefix_update`/`netbox`, there is no
`cisco.catalystcenter` collection, no `ansible-lint`. All real Catalyst
Center API calls are mediated through this tool's own helper
(`helper/cc_client.py`), plain `requests` against Cisco's own
documented REST endpoints — not an Ansible httpapi connection, and
deliberately not the `cisco.catalystcenter` collection either
(`docs/adr/0010`, 2026-12-08: checked directly and found no confirmed
module for template preview or deployment-status polling, and
contradictory version-support docs). See `docs/ROADMAP.md`'s M4 entry
— `list-templates`/`preview`/`status`, target-device resolution
(`docs/adr/0011`), and `deploy()` itself (`docs/adr/0013`) are all
real now, confirmed against a live deploy 2026-12-09; M4 is complete.

**One deliberate, scoped exception** (`docs/adr/0009`, 2026-12-08):
`refresh-registry` shells out to the real `ansible-inventory` CLI
against `inventories/production/netbox_catalyst_centers.yml` (a real
`netbox.netbox.nb_inventory` plugin config) to populate
`config/catalyst_centers.json` from NetBox — this does add
`ansible-core`/`requirements.yml`/the `netbox.netbox` collection, but
only for this one verb, installed into this tool's own `.ansible/`
tree, never netauto's shared one. Every other verb still has zero
Ansible dependency.

- **Python 3.9+** (lowered from 3.10+ 2026-12-17, to match the
  automation VM's real `python3` — `requires-python` never actually
  needed 3.10, see `docs/ROADMAP.md`'s M7 entry), this repo's own
  `pydantic` dependency
  (`requirements.txt` for the live deployment venv;
  `requirements-dev.txt` for dev/lint/test tooling, which installs the
  same pin plus `pytest`/`black`/`mypy`/`bandit`/etc. — run
  `./scripts/setup-python-env.sh` to install the latter and activate
  the `pre-commit` git hook in one step).
- **Two accounts, three privilege tiers, one credential** (see
  "Service / deploy" below for the exact provisioning sequence;
  `docs/adr/0008` revised this from the original one-tier-root design):
  - `gnoc-service` — this tool's own dedicated execution identity
    (`docs/adr/0003`), created by `scripts/provision-accounts.sh`. No
    login shell, no home directory. Runs `fire` **directly, no
    `sudo`** (`docs/adr/0008`) — it's a member of `catalyst-job-vault`,
    this tool's own dedicated group (`docs/adr/0012`), and decrypts its
    own credential directly.
  - `netauto-svc` — netauto's own existing shared account (bootstrapped
    once per host by that repo's own `deploy/README.md`, not by
    anything here) — confirmed present, not created, by
    `scripts/provision-accounts.sh`. Runs `list-catalyst-centers`/
    `list-templates`/`preview`/`status` **directly, no `sudo`**
    (`docs/adr/0008`) — also added to `catalyst-job-vault`
    (`docs/adr/0012`).
  - **root** — mediates only `arm`/`stop` now (`deploy/sudoers.d/netauto-svc`,
    narrowed in `docs/adr/0008`) — writing/removing this job's systemd
    unit files, ADR-0003's own privilege boundary, unrelated to
    credentials. `deploy/sudoers.d/gnoc-service` no longer exists —
    `fire` doesn't cross into root at all anymore.
- **One CC-local master service credential per configured Catalyst
  Center instance** — not AD-backed, not a per-operator credential.
  Decided 2026-12-02 (`docs/adr/0006`), storage mechanism revised
  2026-12-08 (`docs/adr/0008`). **Both USERNAME and PASSWORD** live
  together in one ansible-vault-encrypted, git-tracked file,
  `config/catalyst_center_credentials.yml`, keyed by instance — the
  same ansible-vault pattern `aws_prefix_update`/`netbox` already use
  for their own device/API credentials, decrypted with this tool's
  own dedicated, randomly-generated vault-pass
  (`docs/adr/0012` — not automation-design's shared `vault-readers`/
  `/etc/automation-vault/vault-pass` design, which turned out to never
  have actually been migrated to on the real host). **The vault-pass
  itself is sealed at rest via `systemd-creds`** (`/etc/catalyst-
  center-automation-svc/vault_pass.cred`, `docs/adr/0014`, 2026-12-11)
  — a real plaintext-exposure incident on this same host (an ACL
  command meant for `var/` instead landed on the real system `/var`)
  is what prompted this: `systemd-creds` is back in this tool, but for
  a genuinely different reason than `docs/adr/0006`'s original,
  retired use (decrypting the device credential itself, which needed
  root) — this time sealing only the master vault-pass that unlocks
  the ansible-vault files, consumed via `LoadCredentialEncrypted=` for
  `fire`/`refresh-registry` and a fixed, wildcard-free `sudo -n
  systemd-creds decrypt` grant for `netauto-svc`'s own direct calls.
  See
  `config/catalyst_center_credentials.example.yml` for the shape and
  how to create the real file. The BASE URL for the same instance is
  **not** secret, and lives separately in the git-tracked
  `config/catalyst_centers.json` registry
  (`helper/cc_registry.py`, 2026-12-07,
  [docs/adr/0007](docs/adr/0007-catalyst-center-instance-registry-and-per-instance-credentials.md),
  reshaped 2026-12-08) —
  ships as `{}` until populated for real — automatically, from NetBox,
  by `refresh-registry` (`docs/adr/0009`, see "Service / deploy"
  below); never hand-edited (see `config/catalyst_centers.example.json`
  for the shape it documents, not a template to copy by hand). TLS
  verification
  (one fixed enterprise CA bundle + a verify toggle, currently `false`
  pending that certificate's real installation — see "Service /
  deploy" step 6 below) is `config/tls_policy.json`
  (`helper/tls_policy.py`, `docs/adr/0008`) — consumed for real by
  every live Catalyst Center call as of `docs/adr/0010`'s
  `RequestsCatalystCenterClient`. `JobRequest` only ever carries
  the instance *key*; the helper resolves it against the registry and
  rejects an unknown one, so a request can never redirect the master
  credential at a URL/username of its own choosing. Operators are
  never prompted for a Catalyst Center password. **The real Catalyst
  Center client this credential authenticates against is not built yet
  (M4)** — it will mint a fresh bearer token on every single helper
  invocation (Basic Auth, the decrypted username + password) and hold
  it in memory only, never cached to disk. Every CC-dependent verb
  fails loudly naming M4 until it exists.
- Two-machine split, same shape as every sibling tool, different
  reason: `pytest`/schema work happens on the Windows dev machine (no
  `sudo`, no `systemd`, no real Catalyst Center there at all); real
  verification (`ansible-vault` availability, the sudoers grant, the
  actual systemd units, a live Catalyst Center call) happens on the
  existing automation VM, not a separate Ansible/Molecule box — this
  tool has no Molecule scenario, since it has no Ansible role to test
  one against.

## Running

**Operator-facing, through `netauto`** (registered as a `kind=
"python_helper"` domain, netauto's own `docs/adr/0001-python-helper-domain-kind.md`
— wired 2026-12-03, M6). The real action names, matching
`netauto`'s own `registry.py` entry exactly:

```
netauto catalyst_job list-catalyst-centers
netauto catalyst_job list-templates   --request '{"catalyst_center": "<name>"}'
netauto catalyst_job preview          --request '{"catalyst_center": "<name>", "template_id": "<id>"}'
netauto catalyst_job arm              --request '{"catalyst_center": "<name>", "template_id": "<id>", "recurrence": {...}, "justification": "..."}'
netauto catalyst_job stop             --request '{"job_id": "<id>"}'
netauto catalyst_job status           --request '{"job_id": "<id>", "deployment_id": "<id>"}'
netauto catalyst_job list-jobs         [--all]
```

**`list-jobs` is active-only by default, as of `docs/adr/0019`** — a
job that's been `stop`ped or has expired is hidden unless `--all` is
passed; its full history always stays in `audit_log.jsonl` regardless
of this flag. Each entry's own `template_name`/`resolved_device`
(docs/adr/0019) and human-readable `schedule` are shown alongside the
existing `template_id`/`on_calendar`, falling back gracefully for a
job armed before those fields existed.

**`preview` resolves (and rejects on) the target device before
rendering any CLI content, as of `docs/adr/0020`** — it now returns
`{"template_name": ..., "resolved_device": ..., "preview": {...the
previous cliPreview response, unchanged...}}` instead of the bare
`cliPreview` response. `netauto`'s own `arm` command calls `preview`
for exactly this reason immediately after `catalyst_center`/
`template_id` are known, before any schedule prompt or the
confirmation itself — "Arm template 'X' on device 'Y' (dc) to run
daily at ..., indefinitely until stopped?" now names the real device,
not just the template id, closing a real gap: an operator previously
had no way to see which device an indefinite recurring job would
target until after answering "yes."

There is no `netauto catalyst_job fire` — `fire` is reachable only
through the fire-time systemd service unit's own direct invocation
(`gnoc-service`, no `sudo` at all as of `docs/adr/0008`), never through
`netauto`/`netauto-svc` — deliberately excluded from `action_tags` for
exactly this reason (see that registry entry's own comment).

`stop` cancels all future occurrences of a recurring job; if a run is
actively mid-push to Catalyst Center when `stop` is called, that run is
allowed to finish — `stop` never aborts a live deploy (tool-owner
decision, ADR-0004). **Known gap**: `stop` does not yet disable the
job's own systemd timer unit (M3's own tracked TODO,
`helper/unit_install.py`'s `disable_job_timer`, not yet wired into
`helper/dispatch.py`'s stop handler) — a race `fire`'s own job-status
check backstops but doesn't close. An immediate "run now" and a
one-shot future `schedule` are a deferred future feature — see
[ADR-0005](docs/adr/0005-recurring-only-v1-defer-one-shot-and-run-now.md).

**`list-catalyst-centers` is real today** — it's a local read of
`config/catalyst_centers.json` (ADR-0007), not a live Catalyst Center
call, so it works once that registry has real entries (empty today —
returns `[]`). **`list-templates`/`preview`/`status` are real as of
`docs/adr/0010`** (2026-12-08) — plain `requests` calls against
Catalyst Center's documented REST API (`helper/cc_client.py`'s
`RequestsCatalystCenterClient`), confirmed against a real instance
2026-12-09 (`docs/adr/0013` — a full `deploy()` call, end to end,
against a real test switch). **`list-templates` only ever returns
one, tool-owner-created Catalyst Center project's templates** — never
every project in the instance (`helper/cc_client.py`'s
`TEMPLATE_PROJECT_NAME`, filtered client-side on each template's own
`projectName` field) — set to the real project's exact name
(`"Auto-Switchport-VLAN-Change"`) as of 2026-12-08, no longer the
placeholder.

**Target-device resolution is real too, as of `docs/adr/0011`** —
every template must carry exactly one Catalyst Center tag (confirmed
via the tool owner's own Postman testing, including tags with
`dynamicRules`), which must resolve to exactly one device with
`reachabilityStatus: "Reachable"` (hardcoded for v1 — offline devices
are never eligible, multiple online devices is rejected, not
expanded-to, until a later decision). **`arm` now makes this same
live call too** — a template with no tag, or a tag that doesn't
resolve cleanly, is rejected the moment an operator picks it, not
discovered at the job's first scheduled occurrence (a genuinely new
dependency: `arm` now needs Catalyst Center reachable to create a job
at all). **`fire`'s own live push is real too, as of `docs/adr/0013`**
— the deploy POST (confirmed `targetInfo` shape, `forcePushTemplate`/
`isComposite` both hardcoded) and the completion poll (`_handle_fire`
polls `status()` to an actual terminal state before ever writing
`completed`, never off the POST alone) are both built and confirmed
against a live deploy, 2026-12-09. A rejected guardrail still writes a
dedicated `rejected` audit event (with `guard` naming which one);
anything else still writes the `failed` catch-all rather than risking
an unrecorded occurrence. `stop` is fully real, and `arm` already
rejects an unknown `catalyst_center` against the registry at creation
time, not only when the job finally fires.

**`refresh-registry` is also real today** (`docs/adr/0009`) — populates
`config/catalyst_centers.json` from NetBox (`inventories/production/netbox_catalyst_centers.yml`,
devices with role `net-catalyst-center`). Not reachable through
`netauto` — it's root-run, triggered only by its own dedicated daily
timer (`deploy/systemd/catalyst-job-registry-refresh.{timer,service}`),
the same shape as `fire`'s own unit, for the same reason (writing
`config/catalyst_centers.json` needs root; this has nothing to do with
`netauto`/human invocation at all).

### Service / deploy (M7 — not yet run on any real host)

Unlike every sibling tool, this one does **not** depend on
automation-design's shared vault-password bootstrap at all —
`docs/adr/0012` (2026-12-08) gives this tool its own dedicated,
randomly-generated vault-pass instead, created by step 2 below, not a
fleet-wide prerequisite. **`docs/adr/0014` (2026-12-11) takes that one
step further: the vault-pass itself is never written to disk as
plaintext at all** — `systemd-creds` seals it at rest, and the real
password only ever exists in memory, briefly, while something is
actually asking systemd to unseal it. This was prompted by a real
finding, not a hypothetical: a permission/ACL command meant for this
tool's own `var/` runtime-state directory instead landed on the real
system `/var` (see `docs/adr/0014`'s own Context) — the kind of
mistake that, against a plaintext vault-pass file, hands out the
master key outright with no further step needed. Sealing it means the
identical class of mistake, aimed at the vault-pass file itself,
leaks nothing.

**`scripts/deploy.sh` clones a specific git *tag*, completely
independent of any local working-directory edits** — every config/
credential change below has to be **committed, pushed, and included
in a tag** before `deploy.sh` can pick it up; editing a file locally
and running `deploy.sh` does nothing by itself. Steps 1 and 3 below
don't have to happen in that numeric order — this repo's own real
history has step 3's commit landed before step 1's — only that
everything you want included in a given deploy is actually pushed to
`main` before you cut the tag that covers it.

One-time, in this order. Step 1 just needs a checkout with push
access; steps 2 onward are on the automation VM, as root (step 3
specifically needs step 2's vault-pass file to already exist, so don't
reorder them):

**1. Fill in the real, non-secret config** — already done on `main`
   (commit `0647bca`, `TEMPLATE_PROJECT_NAME` is
   `"Auto-Switchport-VLAN-Change"`) — shown here for the record and
   for redoing this on a different Catalyst Center instance, not a
   step you still need to run. Commit, then push.
   `config/catalyst_centers.json` itself needs NO manual edit here —
   it ships as `{}` and that's correct as-is; its `base_url` entries
   are pulled and composed automatically from NetBox by
   `refresh-registry` (step 5), never hand-typed (ADR-0007/0009 - the
   whole point of sourcing it from NetBox was to avoid a hand-
   maintained file going stale):

```bash
# helper/cc_client.py's TEMPLATE_PROJECT_NAME (ADR-0011 item 5) - set
# to the real, dedicated Catalyst Center project's exact, case-
# sensitive name. (A quick CATALYST_JOB_TEMPLATE_PROJECT env var
# override exists for ad-hoc testing without a redeploy - see
# helper/cli.py's build_context - but the real, lasting fix is this
# constant, committed and tagged like any other code change.)
$EDITOR helper/cc_client.py

git add helper/cc_client.py
git commit -m "Real Catalyst Center template project name"
git push origin main
# Cut a new tag covering this once it's pushed (not necessarily v0.1.0 -
# check `git tag -l` for whatever's already been cut; this step's own
# commit can land in ANY tag, including one that already has step 3's
# secrets in it from earlier - there's no required ordering between
# the two).
```

**2. Accounts, this tool's own dedicated vault-pass, and sudoers, on
   the VM, as root** — `scripts/provision-accounts.sh` runs all of
   this for you; the literal commands it runs are shown below in full
   (automation-design [doc 06 §6.1](https://github.com/plamen1/automation-design/blob/main/docs/06-documentation-standards.md#61-per-tool-readme-required-every-tool) —
   "the commands/steps themselves... stay, in full, because they're
   part of *doing* the install"), not a second, parallel manual path —
   run the script, don't retype these by hand:

```bash
./scripts/provision-accounts.sh
```

What that script actually does, in order:

```bash
# Creates gnoc-service (--system, no home, no login shell) if it
# doesn't already exist (docs/adr/0003).
useradd --system --no-create-home --shell /usr/sbin/nologin gnoc-service

# catalyst-job-vault (docs/adr/0012) still exists, but its job shrinks
# to gating read access to the two ENCRYPTED credential files (step 3
# below) now - docs/adr/0014 moves the vault-PASS itself off plain
# group-gated permissions entirely (see the sealed version just below).
groupadd --system catalyst-job-vault
usermod -aG catalyst-job-vault gnoc-service
usermod -aG catalyst-job-vault netauto-svc

# Creates this tool's own dedicated vault-pass - a NEW, randomly-
# generated key, unique to this tool, SEALED at rest (docs/adr/0014) -
# only if one doesn't already exist (never overwrites - rotation is a
# deliberate, separate step). Piped straight into systemd-creds; never
# touches disk as plaintext, not even transiently.
mkdir -p /etc/catalyst-center-automation-svc
openssl rand -base64 48 | systemd-creds encrypt --name=vault_pass - /etc/catalyst-center-automation-svc/vault_pass.cred

# Final ownership/mode - root:root, 0600/0700, no group or ACL grant
# of any kind. Nothing but root (and, through it, systemd's own
# LoadCredentialEncrypted= machinery) needs to touch this file or
# directory directly - the one way anything else reaches the real
# password is the single, fixed sudoers grant installed below.
chown root:root /etc/catalyst-center-automation-svc /etc/catalyst-center-automation-svc/vault_pass.cred
chmod 0700 /etc/catalyst-center-automation-svc
chmod 0600 /etc/catalyst-center-automation-svc/vault_pass.cred
```

```bash
# Also confirms netauto-svc already exists (netauto's own bootstrap,
# not created here), then installs the sudoers grants - arm/stop
# (ADR-0008) PLUS the one fixed, wildcard-free systemd-creds decrypt
# grant docs/adr/0014 adds for netauto-svc's own direct, non-unit
# status/preview/list-templates calls - always validated before
# installing:
visudo -cf deploy/sudoers.d/netauto-svc
install -m 0440 -o root -g root deploy/sudoers.d/netauto-svc   /etc/sudoers.d/catalyst-job-netauto-svc
```

**2a. Verify with functional probes, not a visual check** — `ls -ld`/
   `getfacl` can both look right while a mask entry quietly suppresses
   the real grant (automation-design
   [doc 15 §15.5](https://github.com/plamen1/automation-design/blob/main/docs/15-directory-layout-and-file-permissions.md#155-reference-commands)).
   There's no plaintext file to `cat` anymore (docs/adr/0014) — confirm
   through the real mechanism instead: the two accounts that need the
   password should get it back from the actual decrypt path, and an
   arbitrary account should get nothing at all from either the sealed
   file directly or the sudo-gated script. Substitute a real
   `netauto-operators` member for `OPERATOR` below, never leave a
   `<...>`-bracketed placeholder in a pasted command (bash parses `<`
   as input redirection, so a literal placeholder silently never
   reaches `sudo` at all and prints a false pass):

```bash
# netauto-svc's own real decrypt path (docs/adr/0014) - the exact
# command the sudoers grant above authorizes, same one
# bin/catalyst-job-vault-pass-script wraps for ansible-vault's own
# benefit once this tool is actually deployed (step 4) - tested
# directly here since nothing's deployed to $LIVE yet at this point in
# the flow. sudo -n, so a missing/misconfigured grant fails loud
# instead of hanging.
sudo -u netauto-svc sudo -n /usr/bin/systemd-creds decrypt --name=vault_pass /etc/catalyst-center-automation-svc/vault_pass.cred >/dev/null \
  && echo "confirmed: netauto-svc can decrypt the vault-pass via the sudo-gated grant" \
  || echo "netauto-svc still can't - check /etc/sudoers.d/catalyst-job-netauto-svc was installed"

# gnoc-service never uses the script at all in real life - it gets the
# password from systemd's own LoadCredentialEncrypted= inside the
# fire-time unit (scheduling/units.py), which only exists while that
# unit is actually running. Confirm the SEALED file itself instead:
# gnoc-service should NOT be able to read or decrypt it directly.
sudo -u gnoc-service cat /etc/catalyst-center-automation-svc/vault_pass.cred >/dev/null 2>&1 \
  && echo "gnoc-service can read the sealed file directly - unexpected, check chown/chmod (should be root:root)" \
  || echo "confirmed: gnoc-service cannot read the sealed file directly (expected - it only ever sees the decrypted value inside its own unit's \$CREDENTIALS_DIRECTORY)"

OPERATOR=nedplame2   # <- replace with a real netauto-operators member on this host
sudo -u "$OPERATOR" cat /etc/catalyst-center-automation-svc/vault_pass.cred >/dev/null 2>&1 \
  && echo "netauto-operators can read the sealed ciphertext - not itself a secret leak (useless without systemd's own key), but still check chown/chmod" \
  || echo "confirmed: netauto-operators has no access to the sealed file (expected)"
sudo -u "$OPERATOR" sudo -n /usr/bin/systemd-creds decrypt --name=vault_pass /etc/catalyst-center-automation-svc/vault_pass.cred >/dev/null 2>&1 \
  && echo "netauto-operators can run the decrypt command via sudo - that's a real gap, check /etc/sudoers.d/catalyst-job-netauto-svc only grants netauto-svc" \
  || echo "confirmed: netauto-operators cannot invoke the decrypt command (expected)"
ls -ld /etc/catalyst-center-automation-svc   # confirm no "other" bits remain (0700)
```

**3. Create the three secret files** — whole-file `ansible-vault`-
   encrypted against the vault-pass step 2 just created, same pattern
   every sibling tool uses, just with this tool's own key instead of a
   shared one. Run this as root (same account as step 2) — `ansible-
   vault`'s `--vault-password-file` accepts an executable "vault
   password script" and runs it, using its stdout as the password
   (ansible-core's own documented mechanism, not something built for
   this tool); `bin/catalyst-job-vault-pass-script` is that script, and
   its own `sudo -n systemd-creds decrypt` call succeeds trivially for
   root (sudo as root is a no-op) the same way it does for netauto-svc
   via the dedicated grant step 2 installed:

```bash
# config/catalyst_center_credentials.yml - username+password per
# instance, keyed by that instance's own NetBox device hostname (the
# SAME key refresh-registry will resolve config/catalyst_centers.json
# under, ADR-0008's own "key = NetBox device name" decision - you
# already know this hostname from NetBox itself, no need to have run
# refresh-registry first to find it out). See
# config/catalyst_center_credentials.example.yml for the shape:
cp config/catalyst_center_credentials.example.yml config/catalyst_center_credentials.yml
$EDITOR config/catalyst_center_credentials.yml
ansible-vault encrypt --vault-password-file bin/catalyst-job-vault-pass-script \
    config/catalyst_center_credentials.yml

# authentication/netbox_auth.yml - the read-only NetBox token
# refresh-registry needs to actually populate config/catalyst_centers.json
# (step 5) - see authentication/netbox_auth.example.yml:
cp authentication/netbox_auth.example.yml authentication/netbox_auth.yml
$EDITOR authentication/netbox_auth.yml
ansible-vault encrypt --vault-password-file bin/catalyst-job-vault-pass-script \
    authentication/netbox_auth.yml

# authentication/webex_notify.yml (docs/adr/0015/0016, M5) - the bot
# TOKEN only now, not the room id (see the room id step right below -
# docs/adr/0016 split the two: the room id isn't actually secret, so
# it doesn't need to go through ansible-vault at all). Reuses the
# fleet's EXISTING Webex bot (the same one aws_prefix_update's/
# obj_fw_block's own SERVICE_NOTIFY.yml already posts with) - ask
# whoever owns that bot for the token, don't mint a new one for this
# tool. See authentication/webex_notify.example.yml:
cp authentication/webex_notify.example.yml authentication/webex_notify.yml
$EDITOR authentication/webex_notify.yml
ansible-vault encrypt --vault-password-file bin/catalyst-job-vault-pass-script \
    authentication/webex_notify.yml

git add config/catalyst_center_credentials.yml authentication/netbox_auth.yml authentication/webex_notify.yml
git commit -m "Real Catalyst Center credential + NetBox read token + Webex bot token (encrypted)"
git push origin main
git tag v0.1.0 && git push origin v0.1.0   # check `git tag -l` first - don't recut a version that already exists
```

**3a. Fill in the two NOT-secret config files (docs/adr/0016, M5)** —
   `webex_room_id` and the syslog destination are plain, committed
   settings, not vault material (a room id/syslog target grant no
   capability on their own) — edit and commit like any other config
   change, no `ansible-vault`, no root required, no VM session needed
   at all (this can be done from any checkout with push access, same
   as step 1):

```bash
# config/webex_notify.yml - the room the sweep's Webex alert posts
# into (the bot TOKEN itself stays in step 3's vault-encrypted
# authentication/webex_notify.yml - this is only the room id):
$EDITOR config/webex_notify.yml   # webex_room_id: CHANGE-ME -> the real room id

# config/syslog.json - where jobstore/audit_log.py's forward_to_syslog()
# sends its copy of every audit event (docs/adr/0015/0016) - leave the
# CHANGE-ME placeholders in place and forwarding simply stays a no-op
# (see "Syslog forwarding" below) until a real collector exists:
$EDITOR config/syslog.json   # syslog_host/reporting_host: CHANGE-ME -> real values

git add config/webex_notify.yml config/syslog.json
git commit -m "Real Webex room id + syslog destination (non-secret)"
git push origin main
# Cut into whichever tag covers this deploy - no required ordering
# against steps 1/3 above, same as step 1's own note.
```

**4. Deploy whichever tag actually has what you need in it** — check
   `git tag -l` on the target machine (or `git ls-remote --tags`) for
   the real current list rather than assuming a version number; `v0.1.0`
   below is this repo's own first real tag as of 2026-12-09, not a
   fixed convention:

```bash
sudo CATALYST_JOB_SCHEDULER_REPO_URL=<url> ./scripts/deploy.sh v0.1.0   # clones, builds .venv, installs bin/ wrappers + requirements.yml's collections
```

`deploy.sh`'s own generic code-tree pass sets everything to
`0755`/`0644` — world-readable — before this tool's own two real
secrets are re-narrowed. The literal commands it runs for that, shown
here in full for the same reason as step 2 above (not a step to run by
hand — `deploy.sh` already does this on every tag, automatically):

```bash
# authentication/ is narrowed as a WHOLE directory - every file under
# it is credential-shaped (docs/adr/0012's own catalyst-job-vault
# group, not root:root - the same two accounts step 2 already set up).
chown -R root:catalyst-job-vault "$CHECKOUT_DIR/authentication"
find "$CHECKOUT_DIR/authentication" -type d -exec chmod 0750 {} +
find "$CHECKOUT_DIR/authentication" -type f -exec chmod 0640 {} +

# config/catalyst_center_credentials.yml is narrowed by FILE, not by
# sweeping config/ - that directory also holds genuinely non-secret
# catalyst_centers.json/tls_policy.json that doc 15 says shouldn't be
# locked down with no security benefit.
chown root:catalyst-job-vault "$CHECKOUT_DIR/config/catalyst_center_credentials.yml"
chmod 0640 "$CHECKOUT_DIR/config/catalyst_center_credentials.yml"
```

**4a. Verify with functional probes, same reasoning as step 2a** — the
   code-tree directory itself (`config/`) stays `0755`/world-
   traversable on purpose (it also holds genuinely non-secret files -
   `catalyst_centers.json`, `tls_policy.json` - that don't need
   locking down), so only the two real secrets' own file/directory
   modes matter here, not `config/`'s own:

```bash
LIVE=/opt/automation/catalyst_job_scheduler
sudo -u gnoc-service cat "$LIVE/config/catalyst_center_credentials.yml" >/dev/null \
  && echo "confirmed: gnoc-service can read the credential file" \
  || echo "gnoc-service still can't read it - check deploy.sh's narrowing step ran"
sudo -u netauto-svc cat "$LIVE/authentication/netbox_auth.yml" >/dev/null \
  && echo "confirmed: netauto-svc can read the NetBox token file" \
  || echo "netauto-svc still can't read it - check deploy.sh's narrowing step ran"
sudo -u gnoc-service cat "$LIVE/authentication/webex_notify.yml" >/dev/null \
  && echo "confirmed: gnoc-service can read the Webex notify file (docs/adr/0015 - the sweep decrypts this itself)" \
  || echo "gnoc-service still can't read it - check deploy.sh's narrowing step ran"

OPERATOR=nedplame2   # <- replace with a real netauto-operators member on this host
sudo -u "$OPERATOR" cat "$LIVE/config/catalyst_center_credentials.yml" 2>/dev/null \
  && echo "netauto-operators can still READ the credential file - check deploy.sh's chown/chmod actually ran for this release" \
  || echo "confirmed: netauto-operators has no access to the credential file (expected)"
```

**4b. `var/`'s own runtime-state permissions — this is the one place
   this tool actually needs an ACL, not just `chown`/`chmod`.**

   **Where `/opt/automation/shared/catalyst_job_scheduler` actually
   comes from, so this isn't a path that just appears from nowhere**:
   `scripts/deploy.sh` does a **tag-pinned, fresh-clone-per-release**
   deploy (`releases/catalyst_job_scheduler/<tag>/`, a brand new
   checkout every time, the live path just a symlink pointed at
   whichever release is current — see that script's own header
   comment, "What it does"). If `var/` (the job store, claims, audit
   log) lived as an ordinary directory *inside* each release's own
   checkout, every single redeploy would start with an empty `var/` —
   wiping job history and the audit log on every tag — and an older
   release kept around for `rollback.sh` would carry its own stale,
   diverging copy. So `deploy.sh` pulls `var/` out of the release
   structure entirely, into ONE permanent location every release, past
   and present, symlinks into instead
   (`$BASE_DIR/shared/$REPO_NAME` = `/opt/automation/shared/
   catalyst_job_scheduler` — Capistrano's "shared directories"
   pattern, doc 11 §11.4). This is real data that already exists the
   moment anything has fired or been armed — not a placeholder, and
   not something you create by hand; `deploy.sh` creates it on the
   first deploy and never again afterward.

   The permission problem itself: this directory is owned
   `gnoc-service:gnoc-service`, `2750`/`0644` — a plain owner/group/
   other mode can express exactly one user plus one group, and this
   path needs THREE independent grants: `gnoc-service` (owner, read+
   write), `netauto-svc` (`status` calls `store.load_job()` directly,
   no sudo — needs read), and `netauto-operators` (human visibility
   into audit/job state — needs read). Joining `netauto-svc` to
   `gnoc-service`'s own group would also hand it `gnoc-service`'s
   write access, not just read, and joining it to `netauto-operators`
   would conflate two genuinely different trust tiers (doc 14 §14.2) —
   an ACL is the actual tool for "more than one identity needs its own
   distinct grant on the same path," not a workaround (automation-design
   [doc 15 §15.5](https://github.com/plamen1/automation-design/blob/main/docs/15-directory-layout-and-file-permissions.md#155-reference-commands)).
   `deploy.sh` sets this on every tag, automatically — shown here
   against the REAL underlying directory, the same one `deploy.sh`
   itself operates on directly (not through the release's own `var/`
   symlink — setting permissions on a symlink's target vs. the symlink
   itself is exactly the kind of ambiguity worth avoiding, so this
   mirrors the script's own commands exactly rather than an equivalent-
   looking variant):

```bash
SHARED=/opt/automation/shared/catalyst_job_scheduler   # deploy.sh's own SHARED_DIR, see above for why this exists at all
# Real-usage-caught gap (2026-12-11): an unset/empty $SHARED here
# silently turns every command below into one against the REAL system
# /var instead - bash does not error on an unset variable by default.
# A copy-pasted setfacl -R against /var happened exactly this way on
# this host once already (see docs/adr/0014's Context) - refuse up
# front rather than let it happen again.
: "${SHARED:?SHARED must be set to the real shared path, not /var}"
[ -d "$SHARED/var" ] || { echo "refusing: $SHARED/var doesn't exist - check SHARED is set correctly above, don't proceed" >&2; exit 1; }
chown -R gnoc-service:gnoc-service "$SHARED/var"
find "$SHARED/var" -mindepth 1 -maxdepth 1 -type d -exec chmod 2750 {} +
find "$SHARED/var" -type f -exec chmod 0644 {} +
setfacl -R -m g:netauto-operators:rX "$SHARED/var"
setfacl -R -d -m g:netauto-operators:rX "$SHARED/var"
setfacl -R -m u:netauto-svc:rX "$SHARED/var"
setfacl -R -d -m u:netauto-svc:rX "$SHARED/var"
```

Verify through the LIVE path instead (`/opt/automation/
catalyst_job_scheduler`, the same stable path `netauto`/the sudoers
grants point at) — reading through its own `var/` symlink to the real
directory above is unambiguous, and this is the path anything actually
invoking this tool would use, not `$SHARED` directly. A visual check
(`getfacl`) can look right while the mask entry suppresses the real
grant, so confirm functionally:

```bash
LIVE=/opt/automation/catalyst_job_scheduler
sudo -u netauto-svc cat "$LIVE/var/jobs/"* >/dev/null 2>&1 \
  && echo "confirmed: netauto-svc can read var/jobs (status will work)" \
  || echo "netauto-svc still can't read var/jobs - 'netauto catalyst_job status ...' will fail; check the setfacl above ran"
OPERATOR=nedplame2   # <- replace with a real netauto-operators member on this host
sudo -u "$OPERATOR" cat "$LIVE/var/audit_log.jsonl" >/dev/null 2>&1 \
  && echo "confirmed: netauto-operators can read the audit log" \
  || echo "netauto-operators still can't read it - check the setfacl above ran"
```

**If `var/jobs/` is still empty** (no job has ever been armed on this
host yet), the first probe above has nothing to `cat` — that's
expected, not a failure; re-run it after the first real `arm`, or
substitute `ls -la "$LIVE/var/jobs"` to confirm traversal access alone
in the meantime.

**5. Populate `config/catalyst_centers.json` for real** — install and
   enable the daily timer, then trigger one refresh immediately rather
   than waiting for its first `03:00` tick (this is the ONLY mechanism
   that populates the registry's `base_url` entries - see step 1's own
   note; there is no supported hand-editing path):

```bash
sudo cp deploy/systemd/catalyst-job-registry-refresh.service deploy/systemd/catalyst-job-registry-refresh.timer \
    /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now catalyst-job-registry-refresh.timer
# Or run it once, immediately, the same call the timer makes:
sudo /opt/automation/catalyst_job_scheduler/bin/catalyst-job-helper refresh-registry
```

**6. Install the enterprise CA bundle and flip TLS verification on —
   do this once the tool is otherwise confirmed working against the
   real Catalyst Center instance with `verify: false`, not before.**
   `config/tls_policy.json` ships `"verify": false` deliberately
   (`docs/adr/0008`/`0010`), a temporary, loudly-flagged placeholder,
   not a permanent default — every real Catalyst Center instance is
   signed by the same enterprise CA (automation-design
   [doc 15 §15.7](https://github.com/plamen1/automation-design/blob/main/docs/15-directory-layout-and-file-permissions.md#157-a-fourth-category-tls-certificate-trust-material-not-secret)'s
   generalized pattern, originated here). The bundle itself is public
   certificate material, not a secret — no vault, no restrictive mode:

```bash
# On the VM, as root - get the real enterprise root/intermediate cert
# (PEM) from whoever manages internal CA distribution first; this repo
# doesn't ship one.
sudo mkdir -p /etc/ssl/catalyst_job
sudo chown root:root /etc/ssl/catalyst_job
sudo chmod 0755 /etc/ssl/catalyst_job
sudo install -m 0644 -o root -g root <the-real-enterprise-ca.pem> /etc/ssl/catalyst_job/enterprise-ca.pem

# Confirm it's actually readable - world-readable on purpose (doc 15
# §15.7: public cert material, locking it down gains nothing and
# risks an operator being unable to diagnose a TLS failure):
sudo -u gnoc-service cat /etc/ssl/catalyst_job/enterprise-ca.pem >/dev/null \
  && echo "confirmed: gnoc-service can read the CA bundle" \
  || echo "gnoc-service still can't read it - check the chmod/chown above"
```

```bash
# Back in a checkout with push access - flip the toggle once (and
# only once) the cert above is actually installed on every host this
# tool runs on. This is the entire remaining step; no code change.
$EDITOR config/tls_policy.json   # "verify": false -> true

git add config/tls_policy.json
git commit -m "Enable TLS verification against the installed enterprise CA bundle"
git push origin main
git tag v0.1.5 && git push origin v0.1.5   # v0.1.1-v0.1.4 already cut - check git tag -l first.
# This reservation was bumped twice now: v0.1.2 -> v0.1.3 (2026-12-17,
# dodging the requires-python collision), then v0.1.3 -> v0.1.5
# (2026-12-21, v0.1.3 got used for ADR-0016's config split instead -
# v0.1.4 is that fix). See docs/ROADMAP.md's own dated entry.
sudo CATALYST_JOB_SCHEDULER_REPO_URL=<url> ./scripts/deploy.sh v0.1.5
```

**7. Install the missed-job sweep's own timer (docs/adr/0015, M5)** —
   needs step 3's `authentication/webex_notify.yml` (bot token) to
   already exist and be readable by `gnoc-service` (step 4a above),
   AND step 3a's `config/webex_notify.yml` to have a real
   `webex_room_id` (not the `CHANGE-ME` placeholder), before its first
   tick does anything useful; either one missing/unconfigured just
   shows up as `errors` in its own output (`_handle_sweep` never
   crashes over it), not a hard prerequisite, but there is nothing for
   it to usefully alert on without both:

```bash
sudo cp deploy/systemd/catalyst-job-missed-sweep.service deploy/systemd/catalyst-job-missed-sweep.timer \
    /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now catalyst-job-missed-sweep.timer
```

   **Verify through the real path, not a hand-run `ansible-vault
   view` as root** (that would prove the ciphertext is decryptable,
   not that `gnoc-service`'s own unit can actually do it end to end —
   the whole point of the sealed-vault-pass/`LoadCredentialEncrypted=`
   chain, docs/adr/0014, is that root's own easy path and
   `gnoc-service`'s real path are NOT the same thing):

```bash
sudo systemctl start catalyst-job-missed-sweep.service   # runs one tick immediately, same ExecStart= the timer uses
sudo journalctl -u catalyst-job-missed-sweep.service -n 20 --no-pager
# Expect a clean oneshot exit (status=0/SUCCESS) and no
# "CredentialDecryptError"/"WebexNotifyError" text in the log - on an
# otherwise-idle host with no missed occurrences yet, that's the
# entire observable result (no Webex message, no new `missed` audit
# line) - this confirms the UNIT itself runs end to end, not that a
# real alert has ever actually fired.
```

`deploy/sudoers.d/gnoc-service` no longer exists (`docs/adr/0008`) —
`fire` runs directly as `gnoc-service`, never through `sudo`, so there
is nothing for a sudoers grant to authorize. `refresh-registry`
(`docs/adr/0009`) needs no sudoers grant either — its own timer (or the
manual invocation above) runs it directly as root.

`scripts/deploy.sh` creates this release's own `.venv` (one per
project, never shared with `netauto`'s own — doc 11 §11.2 step 7) and
installs `bin/catalyst-job-helper`/`bin/catalyst-job-netauto-entrypoint`
(both `root:root`, `0755` — what the sudoers grant and `netauto`'s own
`entry_point` actually invoke) at the stable
`/opt/automation/catalyst_job_scheduler` path. `scripts/rollback.sh`
repoints that path at an already-deployed tag without re-cloning.

**Not yet confirmed: whether `netauto` itself is pointed at this real
checkout path** (its own `registry.py` entry/`entry_point` config,
M6 — a separate repo, not re-described here) — check that directly
before expecting `netauto catalyst_job ...` to work end to end.

**The Catalyst Center side is confirmed for real** (`docs/adr/0013`,
2026-12-09) — a full `deploy()` call, end to end against a real test
switch, including the completion poll. **This tool's own real-host
deployment is NOT yet confirmed**, separately — the `v0.1.0`
`scripts/deploy.sh` attempt on the automation VM failed creating its
own `.venv` (`pyproject.toml`'s `requires-python = ">=3.10"` not
satisfied by whatever `python3` resolved to there — the automation
VM's real Python, doc 11 §11.4's own documented finding, is 3.9). That
floor was never actually required by anything in this codebase or its
dependencies (checked, not assumed — see `pyproject.toml`'s own
comment) and was lowered to `>=3.9` on 2026-12-17, so this specific
failure shouldn't recur under `v0.1.1`+ — still genuinely unconfirmed
against the real VM until a deploy actually completes there.
`ansible-vault` availability, whether `sudo` from inside a systemd
unit needs `requiretty` disabled, and the sudoers grant itself remain
unverified until that's resolved and a deploy actually completes.

**M5 (the missed-job sweep + Webex notifier, docs/adr/0015) is real
code with a passing test suite.** **2026-12-25, tool-owner scoping
call**: this verb's own real-host confirmation is not being pursued as
a tracked blocker - the sweep never acts against a missed job beyond
sending one Webex alert (no retry, no auto-stop, no catch-up fire,
ADR-0002/0015 unchanged), so there is no further remediation behavior
whose real-host mechanics would need separate verification. See
[`docs/pipelines/missed-job-sweep.md`](docs/pipelines/missed-job-sweep.md)
for the full flow.

**8. Activate the pre-commit hook — the FINAL step, run last, after
   every doc/pipeline/diagram above is already in place** (automation-
   design [doc 11 §11.2 step 8](https://github.com/plamen1/automation-design/blob/main/docs/11-project-template.md#112-build-order):
   version-control hygiene comes after documentation in the build
   order, not before). `.pre-commit-config.yaml`/`.secrets.baseline`
   existing in this repo does nothing on their own — the git hook only
   actually runs on a commit in a clone where this has been executed:

```bash
./scripts/setup-python-env.sh
```

   Run this in **every clone that will ever commit to this repo**,
   including whichever checkout is used to push the tag `deploy.sh`
   pulls onto the automation VM — not just a one-time laptop setup
   step. It installs `requirements-dev.txt` (`pytest`/`black`/`mypy`/
   `bandit`/`detect-secrets`/etc.) into this repo's own `.venv` and runs
   `pre-commit install`, registering the hook at `.git/hooks/pre-commit`.
   **Status**: activated on this tool's own dev clone 2026-12-25 (2
   `detect-secrets` findings reviewed, both confirmed false positives —
   see `docs/ROADMAP.md`'s T1 entry); **not yet run on the real
   automation VM checkout** — do this before or alongside the next
   `scripts/deploy.sh` run there, same "flag it, don't claim it"
   real-host-verification rule as every other M7 item above.

## Inputs

Mirrors `schema/models.py`'s `JobRequest` — see that file for the
authoritative definition (doc 04 §4.2: the schema is the single source
of truth, this table must not diverge from it). There is no `switches`
field — each template already carries its own fixed target switches in
Catalyst Center (ADR-0004). There is no `run_trigger`/`scheduled_time`
either — v1 is recurring-only, so every job has a `recurrence`
([ADR-0005](docs/adr/0005-recurring-only-v1-defer-one-shot-and-run-now.md)).
Both `JobRequest` and `Recurrence` reject any field not listed below
(`extra="forbid"`) — a stale caller passing a pre-ADR-0005 field is
rejected loudly, not silently ignored.

| Field | Type | Required? | Notes |
|---|---|---|---|
| `catalyst_center` | string | yes | Chosen from netauto's configured list; re-validated live at dispatch time |
| `template_id` | string | yes | Chosen from that Catalyst Center's own template catalog |
| `recurrence` | object | yes | See `Recurrence` below |
| `justification` | string | yes | Free text, rejected if it contains Jinja template delimiters |
| `requester` | string | yes | The GNOC engineer's identity |
| `who` | string | no | The real human who ran `arm` (docs/adr/0018) - captured from `$SUDO_USER` at `netauto_bridge`'s own sudo hop, payload-asserted (NOT sudo-verified like `requester` - see ADR-0006 item 7), same bare-username allowlist as `requester`. Optional so a job armed before this field existed still loads |
| `resolved_device` | string | no | System-populated (docs/adr/0019, never caller-supplied) - the single device `arm` resolved via the template's own tag (ADR-0011), captured at arm time for display in `list-jobs`/Webex/syslog. Never read back to decide which device to act against - `fire` always re-resolves live. Optional so a job armed before this field existed still loads |
| `template_name` | string | no | System-populated (docs/adr/0019, never caller-supplied) - the template's own human-readable name, read off the same template-detail lookup `arm` already makes (ADR-0011). Optional so a job armed before this field existed still loads |

### `Recurrence`

| Field | Type | Required? | Notes |
|---|---|---|---|
| `frequency` | `daily` \| `weekly` \| `monthly` | yes | |
| `time` | string | yes | 24h `HH:MM`, local to `timezone` |
| `timezone` | string | yes | IANA name (e.g. `America/New_York`) — no implicit UTC |
| `weekdays` | list of strings | required if `weekly`, forbidden otherwise | Subset of mon–sun, no duplicates |
| `day_of_month` | int | required if `monthly`, forbidden otherwise | 1–28 (capped below 29–31 — see `schema/models.py`'s comment) |
| `interval` | int | no, `weekly` only | "Every N weeks" instead of every week (e.g. `2` = biweekly); 2–52; requires `start_date` to anchor which calendar week is "week 0" ([ADR-0022](docs/adr/0022-weekly-recurrence-interval.md)) |
| `start_date` | datetime | no | First eligible occurrence; must be ≥2 minutes in the future (`MIN_SCHEDULING_LEAD`) if given; omit to start at the next cadence match. A naive (no-timezone) value means wall-clock time AT THIS RECURRENCE'S OWN SITE (`timezone` above), not UTC (ADR-0022) |
| `end_date` | datetime | no | Last eligible occurrence; omit for indefinite until `stop` |

## What it changes

Pushes a pre-defined Catalyst Center template to whatever fixed set of
switches that template already targets inside Catalyst Center — this
tool never resolves or acts on a device outside the template's own
scope, and there is no fleet-wide or site-wide implicit scope beyond
what the chosen template itself does (ADR-0004). Device-level outcome
(which switches actually succeeded vs. failed within a run) is tracked
per device — see Audit log below. `MAX_SWITCHES_PER_JOB` and the
protected-device deny-list are enforced against the template's own
live-resolved device list at dispatch time, not against anything in
this schema — TODO once the executor exists, see ADR-0004's open
questions.

## Rollback procedure

**No automated rollback exists, deliberately — see
[ADR-0021](docs/adr/0021-no-deny-list-snapshot-rollback-or-negative-molecule-scenario.md),
2026-12-25.** Unlike `aws_prefix_update`'s inverse-the-delta model, this
tool tracks no special "undo" relationship between templates. An
operator who needs to undo a pushed change arms (or runs) the inverse
CLI template through the normal `arm` path, the same way as any other
change — there is no dedicated rollback verb, no pre-change snapshot,
and no backup taken before a push.

## Audit log

**Built (M2/M3)**, real for `armed`/`stopped`/`fired`/`missed`/
`completed`/`rejected`/`credential_invalid`/`configuration_error`/
`failed` — see
[docs/adr/0002-no-catchup-firing-on-missed-window.md](docs/adr/0002-no-catchup-firing-on-missed-window.md)
and its ADR-0004/0005/0006/0007/0010/0011 amendments for the full
event vocabulary. `rejected` (ADR-0011, real as of this change) is a
KNOWN, anticipated guardrail — no tag on the template, an ambiguous
tag, zero or multiple online devices under it — with `guard` naming
which one. `failed` (ADR-0010) is `fire`'s own separate catch-all for anything
else that can go wrong after `fired` is written (a bad credential
decrypt, a connection error, an unparseable response) - also reused
by the completion poll itself (ADR-0013) for an explicit deploy
`FAILURE` or a poll budget exhausted with no terminal state ever
seen, rather than a second, parallel outcome - distinct from
`rejected` (a known guardrail), `credential_invalid` (a clean auth
rejection), and `configuration_error` (the instance itself vanished).
Written to `var/audit_log.jsonl` (`jobstore/audit_log.py`, doc 13's
fixed schema — not `output_files/`, this tool has no Ansible role or
`output_files/` convention). `armed` is written once at job creation;
each occurrence writes its own `fired`/`missed`/`completed`/
`credential_invalid` keyed by `(job_id, occurrence_time)` — the
recurring job's own systemd unit stays installed between occurrences,
so this log remains the source of truth for "what happened, and when."

**`missed` now has two independent writers (docs/adr/0015, M5)**: the
original late-start guard inside `fire` (`_handle_fire`, ADR-0002) —
reactive, fires in-band when an occurrence runs too late to honor, and
writes an UNKEYED record (no `occurrence_time` — `resolve_occurrence`
already returned `None`, so there is no occurrence to key against) —
and the new missed-job sweep (`_handle_sweep`, its own systemd timer,
`gnoc-service`) — proactive, catches an occurrence that never fired at
all (the VM was down, the timer unit itself was never installed, etc.)
and writes a KEYED record (`occurrence_time` set). Only the sweep's
own write ever triggers its `missed` Webex alert (ADR-0015 item 4,
unchanged by ADR-0018 below); the guard's write never did and still
doesn't. Forwarded to syslog as of this change — see below.

**Real-human attribution (`who`, docs/adr/0018)** rides on every audit
record for a job that carries it: `armed`, `fired`, `stopped`,
`missed`, `completed`, `rejected`, `credential_invalid`,
`configuration_error`, and `failed` all include `who` (`null` for a
job armed before this field existed, or armed outside `netauto`
entirely). `stop`'s own `who` is a SEPARATE value from the job's
arm-time `who` — a different human may stop a job than armed it;
`_handle_stop`'s own `stopped` event carries the job's original
`requester` plus `stopped_by` (the sudo-verified identity that ran
`stop`, unchanged since ADR-0004) AND its own `who`, which is the
stop call's own, separately-supplied attribution — never the job's
arm-time `who`.

## Webex notifications

**Widened beyond missed-only as of docs/adr/0018** (superseding
ADR-0015 Decision items 4 and 7): `armed`, `stopped`, `completed`,
`failed`, `credential_invalid`, `configuration_error`, `rejected`, and
`missed` (still sent only by the sweep, never by `fire`'s own
late-start guard) each trigger one Webex message, keyed to the real
human via `who` (falling back to `requester` for an old job). `fire`
alerts on its own terminal **outcome** only — one message per
occurrence, never a second one for the intermediate `fired` claim
event, and never for `missed`/`skipped`/`already_claimed`. `expired`
is not in this list — there is no expiry-detection mechanism built
yet (deferred, its own task).

**Message content/format follows automation-design doc 17/ADR-0007
as of docs/adr/0019** — a `**headline** / - Field: value` bullet
shape (the same convention `aws_prefix_update`/`netbox` already use),
replacing the original one-line prose. Every message names the
template by name alongside its id (falling back to the bare id for a
pre-ADR-0019 job with no name captured), the resolved target device
where known, and (for `armed`) a human-readable `daily`/`weekly`/
`monthly` schedule instead of the raw systemd `OnCalendar=` string —
see `helper/webex_notify.py`'s `send_*_alert` functions.

**Which actions actually send is config-driven**, not fixed in code:
`config/webex_notify.yml`'s own `notify_actions` list (plain,
non-secret, same ADR-0016 treatment as `webex_room_id` in the same
file) — ships today with the full go-live set above. Shrinking this
later (the tool owner's own stated plan, once the tool has been live
long enough: "shrink... to only MISSED/ARM/STOP") is a one-line edit
to that file on the real host, never a code change or a release.
Webex sending is always best-effort: a failed send never blocks
`arm`/`stop`/`fire`'s own real action, and surfaces as a `notify_error`
string on that call's own return value instead of raising.

## Syslog forwarding

**Built (M5)**, real, but only once an operator configures it —
`jobstore/audit_log.py`'s `forward_to_syslog()` is called inline from
`append_event()` itself (not via an Ansible task — there is none to
wire it into), with the EXACT line just written piped to a vendored
copy of [doc 13](https://github.com/plamen1/automation-design/blob/main/docs/13-syslog-audit-forwarding.md)'s
`send_syslog.py` (`scripts/send_syslog.py`, copied as-is) — never
re-serialized, so the local file and the syslog copy can never
independently drift.

**Source of the destination values, in order (docs/adr/0016)**: the
`SYSLOG_HOST`/`SYSLOG_PORT`/`REPORTING_HOST` env vars, if `SYSLOG_HOST`
AND `REPORTING_HOST` are BOTH set (an escape hatch for an ad-hoc run,
and what every test in `test_jobstore_audit_log.py` uses); otherwise
the plain, committed **`config/syslog.json`** (step 3a above) — not
secret, same `config/`-not-`authentication/` treatment
`config/tls_policy.json` already gets. **It is a no-op until one of
those two actually resolves** — `config/syslog.json` ships with
`CHANGE-ME` placeholders, which count the same as "not configured at
all," and **no unit file in this repo sets the env vars either**: not
the fire-time unit (`scheduling/units.py`), not
`catalyst-job-registry-refresh.service`, not
`catalyst-job-missed-sweep.service`. Fill in step 3a's real values
once a real collector exists — never commit real values via the env-
var path (there's nothing to commit there anyway; that path is
process-environment-only).

**`arm`/`stop` are the one exception — they cannot reach a syslog
collector at all, by construction, regardless of how `config/syslog.json`
is filled in** — they run through the `netauto-svc` sudo-mediated path
(`docs/adr/0008`), and that sudoers grant has no `SETENV`
(deliberately — doc 14 §14.4). This only matters for the ENV-VAR
override path (an interactive operator's own `SYSLOG_HOST`/
`REPORTING_HOST` never reaches the root-owned launcher either way);
`config/syslog.json` is a plain file read directly off disk, so
`arm`/`stop` read the SAME file `fire`/`refresh-registry`/`sweep` do —
once it's filled in, **every** verb forwards, `arm`/`stop` included.

## Repository layout

```
schema/            JobRequest (schema/models.py), schema.json export
scheduling/        Recurrence -> OnCalendar= rendering, occurrence math,
                    job-id generation, the two fixed unit-file templates
jobstore/          audit_log.py (now also forwards to syslog inline,
                    M5), claims.py (the atomic (job_id,
                    occurrence_time) mutex), store.py, watermark.py
                    (the sweep's own "swept up to" marker, M5)
helper/            This tool's helper (docs/adr/0003/0006/0007/0008/0009) -
                    dispatch.py (fixed verb allowlist, now including
                    `sweep` - M5), vault_credential.py
                    (sole ansible-vault decrypt site - also decrypts
                    authentication/webex_notify.yml now, M5),
                    webex_notify.py (Webex POSTs for armed/stopped/
                    fire-outcomes/missed, docs/adr/0018 - started as
                    just the sweep's one missed-job POST, M5),
                    tls_policy.py
                    (fixed CA bundle/verify toggle), cc_registry.py
                    (the non-secret instance registry), netbox_registry.py
                    (refresh-registry's own ansible-inventory call,
                    ADR-0009 - the one Ansible dependency in this tool),
                    unit_install.py, cc_client.py (M4 complete,
                    ADR-0010/0011/0013 - plain requests against
                    Catalyst Center's REST API; list-templates/preview/
                    status/deploy all real, confirmed against a live
                    deploy), cli.py - only
                    arm/stop actually need root now (ADR-0008);
                    refresh-registry needs root too, for an unrelated
                    reason (ADR-0009); sweep needs no root/sudo at all
                    (gnoc-service, same as fire - ADR-0015)
config/            catalyst_centers.json (real, non-secret per-instance
                    registry - ships as {}, refreshed from NetBox by
                    refresh-registry), catalyst_centers.example.json,
                    catalyst_center_credentials.yml (real, ansible-vault-
                    encrypted username+password per instance - does not
                    exist until a real instance is provisioned),
                    catalyst_center_credentials.example.yml, tls_policy.json,
                    tls_policy.example.json, webex_notify.yml (real,
                    plain, non-secret webex_room_id - ships with a
                    CHANGE-ME placeholder, ADR-0016 - plus
                    notify_actions, the config-driven alert-scope list,
                    docs/adr/0018), syslog.json (real,
                    plain, non-secret syslog_host/syslog_port/
                    reporting_host - ships with CHANGE-ME placeholders,
                    ADR-0015/0016)
authentication/    netbox_auth.yml (real, ansible-vault-encrypted NetBox
                    read-only token - does not exist until created,
                    ADR-0009), netbox_auth.example.yml, webex_notify.yml
                    (real, ansible-vault-encrypted Webex bot token ONLY
                    - the room id lives in config/webex_notify.yml
                    instead, ADR-0016 - does not exist until created,
                    ADR-0015), webex_notify.example.yml
inventories/       production/netbox_catalyst_centers.yml - the real
                    netbox.netbox.nb_inventory plugin config
                    refresh-registry runs as-is (ADR-0009)
netauto_bridge/    The unprivileged netauto <-> helper reshaping layer
                    (M6) - translate.py (pure), cli.py (sudo only for
                    arm/stop, direct invocation for everything else -
                    ADR-0008)
bin/               catalyst-job-helper, catalyst-job-netauto-entrypoint -
                    the two thin wrappers the sudoers grant and
                    netauto's own entry_point actually invoke
deploy/
  sudoers.d/        netauto-svc only (arm/stop) - gnoc-service/
                    refresh-registry/sweep need no sudoers grant at all
                    (ADR-0008/0009/0015)
  systemd/          catalyst-job-registry-refresh.{service,timer} -
                    refresh-registry's own daily root-run timer (ADR-0009);
                    catalyst-job-missed-sweep.{service,timer} - the
                    sweep's own 5-minute gnoc-service-run timer (ADR-0015)
tests/             pytest unit tests for every module above, plus a
                    vendored-as-is test_send_syslog.py (doc 13, M5)
scripts/           setup-python-env.sh, deploy.sh, rollback.sh,
                    provision-accounts.sh, send_syslog.py (doc 13's
                    RFC 5424/UDP forwarder, vendored as-is, M5)
requirements.yml    Galaxy collections (netbox.netbox only, ADR-0009 -
                    the one Ansible dependency this tool has)
docs/
  adr/             Architecture Decision Records
  ROADMAP.md        maturity tracked against doc 10's T1-T5
```

## Related design documentation

- [automation-design](https://github.com/plamen1/automation-design) —
  the standard this tool is built against.
- [docs/adr/0001-no-approval-gate-prime-parity.md](docs/adr/0001-no-approval-gate-prime-parity.md)
- [docs/adr/0002-no-catchup-firing-on-missed-window.md](docs/adr/0002-no-catchup-firing-on-missed-window.md)
- [docs/adr/0003-initial-job-account-and-ha-scoping.md](docs/adr/0003-initial-job-account-and-ha-scoping.md)
- [docs/adr/0004-recurring-jobs-and-template-owned-switches.md](docs/adr/0004-recurring-jobs-and-template-owned-switches.md)
- [docs/adr/0005-recurring-only-v1-defer-one-shot-and-run-now.md](docs/adr/0005-recurring-only-v1-defer-one-shot-and-run-now.md)
- [docs/adr/0006-authentication-architecture-master-credential-and-helper-mediated-access.md](docs/adr/0006-authentication-architecture-master-credential-and-helper-mediated-access.md)
- [docs/adr/0007-catalyst-center-instance-registry-and-per-instance-credentials.md](docs/adr/0007-catalyst-center-instance-registry-and-per-instance-credentials.md)
- [docs/adr/0008-vault-backed-credentials-and-privilege-split-execution.md](docs/adr/0008-vault-backed-credentials-and-privilege-split-execution.md)
- [docs/adr/0009-netbox-sourced-instance-registry-refresh.md](docs/adr/0009-netbox-sourced-instance-registry-refresh.md)
- [docs/adr/0010-m4-catalyst-center-http-client.md](docs/adr/0010-m4-catalyst-center-http-client.md)
- [docs/adr/0011-template-tag-required-single-device-hardcode.md](docs/adr/0011-template-tag-required-single-device-hardcode.md)
- [docs/adr/0012-dedicated-vault-pass-not-shared.md](docs/adr/0012-dedicated-vault-pass-not-shared.md)
- [docs/adr/0013-deploy-post-and-poll-real-shape.md](docs/adr/0013-deploy-post-and-poll-real-shape.md)
- [docs/adr/0014-sealed-vault-pass-systemd-creds-vault-openbao-fork-point.md](docs/adr/0014-sealed-vault-pass-systemd-creds-vault-openbao-fork-point.md)
- [docs/adr/0015-missed-job-sweep-and-webex-only-notifier.md](docs/adr/0015-missed-job-sweep-and-webex-only-notifier.md)
- [docs/adr/0016-webex-room-id-and-syslog-destination-split-to-plain-config.md](docs/adr/0016-webex-room-id-and-syslog-destination-split-to-plain-config.md)
- [docs/adr/0017-testing-against-workdir-without-touching-production.md](docs/adr/0017-testing-against-workdir-without-touching-production.md)
- [docs/adr/0018-who-attribution-and-widened-webex-scope.md](docs/adr/0018-who-attribution-and-widened-webex-scope.md)
- [docs/adr/0019-resolved-device-template-name-human-schedule-and-active-only-list.md](docs/adr/0019-resolved-device-template-name-human-schedule-and-active-only-list.md)
- [docs/adr/0020-preview-resolves-target-device-arm-shows-it-before-confirming.md](docs/adr/0020-preview-resolves-target-device-arm-shows-it-before-confirming.md)
- [docs/adr/0021-no-deny-list-snapshot-rollback-or-negative-molecule-scenario.md](docs/adr/0021-no-deny-list-snapshot-rollback-or-negative-molecule-scenario.md)
- [docs/ROADMAP.md](docs/ROADMAP.md) — maturity tracked against
  [doc 10](https://github.com/plamen1/automation-design/blob/main/docs/10-implementation-roadmap.md)'s
  T1–T5 checkboxes.
- [docs/architecture.md](docs/architecture.md) + [docs/pipelines/](docs/pipelines/)
  + [docs/demo-scenarios.md](docs/demo-scenarios.md) — written
  2026-12-25, per
  [doc 11 §11.3](https://github.com/plamen1/automation-design/blob/main/docs/11-project-template.md#113-the-diagrampipeline-doc-requirement-mandatory).
