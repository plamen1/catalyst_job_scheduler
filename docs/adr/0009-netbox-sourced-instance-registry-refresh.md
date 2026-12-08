# ADR-0009: NetBox-sourced instance registry, refreshed via a dedicated root-run verb

- **Status:** Accepted, tool-owner-directed 2026-12-08, pre-M4. Narrows
  [ADR-0007](0007-catalyst-center-instance-registry-and-per-instance-credentials.md)
  Decision item 1 (how `config/catalyst_centers.json` gets populated)
  and [ADR-0008](0008-vault-backed-credentials-and-privilege-split-execution.md)
  Decision item 8 (NetBox as the registry's source of truth, deferred
  there) — their bodies are left as the original record; only status
  lines point here. **Same day:**
  [ADR-0012](0012-dedicated-vault-pass-not-shared.md) replaces the
  shared `/etc/automation-vault/vault-pass` this ADR's own
  `authentication/netbox_auth.yml` decrypt assumed with this tool's
  own dedicated, randomly-generated key - no change to this ADR's own
  Decision, just where the password that unlocks the token comes from.
- **Date:** 2026-12-08.
- **Owner:** see README.md's own Owner section (TODO once assigned).

## Context

ADR-0008 deferred the actual NetBox ingestion, waiting on the tool
owner's own inventory file. That file landed as two commits on `main`:
`inventories/production/netbox_catalyst_centers.yml` (a real
`netbox.netbox.nb_inventory` plugin config - devices with role
`net-catalyst-center`, `base_url` composed from the NetBox custom field
`cf_field_base_url`) and a follow-up fixing its token from the
write-capable `netbox_corp_api_token` to the dedicated read-only
`netbox_corp_api_read_token`.

This raised a real implementation choice: `nb_inventory` is an Ansible
dynamic-inventory plugin, and this tool has had no Ansible dependency
at all since M7 (ADR-0003/0006) - every other NetBox-touching tool in
this program (`netbox`'s own item-20 orchestrator) actually queries
NetBox through a plain `requests`-based client
(`scripts/netbox_site_client.py`), not through `nb_inventory`, even
though it's an Ansible-native tool itself. Reimplementing the
plugin's own filter/compose logic in plain Python was the option that
kept this tool fully Ansible-free; invoking the real plugin via
`ansible-inventory --list` was the option that reused the tool
owner's own file exactly, at the cost of a real, new dependency.
Tool owner's direction, having been asked directly: **"Leave the
plugin as is it's not going to hurt anybody"** - consume the real
plugin, accept the dependency.

## Decision

1. **`helper/netbox_registry.py` shells out to `ansible-inventory --list`**
   against `inventories/production/netbox_catalyst_centers.yml`
   exactly as committed, passing the (ansible-vault-encrypted)
   `authentication/netbox_auth.yml` as extra-vars
   (`-e "@authentication/netbox_auth.yml"`) - the same mechanism
   `netbox`'s own `netbox-site-revise@.service` already uses on a real
   host to resolve the identical token, not an untested alternative
   (group_vars/host_vars placement relative to the inventory file,
   which this ADR's own first draft assumed might be needed before
   checking the sibling repo's own working unit).
2. **`ansible-core` + the `netbox.netbox` collection are now real
   dependencies, scoped to exactly this one verb.** `requirements.txt`
   gains `ansible-core`/`pynetbox`; a new `requirements.yml` names the
   collection, installed into this tool's own `.ansible/collections`
   directory (never netauto's shared one, doc 11 §11.2 step 7's
   per-project isolation) by `scripts/deploy.sh`. Every other verb in
   this tool still has zero Ansible dependency - this is a bounded
   exception, not a reversal of ADR-0003/0006/M7's "no Ansible role."
3. **A new fixed verb, `refresh-registry`** (ADR-0006 Decision item 5's
   allowlist grows to eight entries). Root-run, same tier as `arm`/
   `stop` and for the same reason - it overwrites
   `config/catalyst_centers.json`, a file only root can write
   (`root:$ADMIN_GROUP 0644` inside the checkout) - unrelated to
   credentials. Reached only through its own dedicated systemd timer
   (`deploy/systemd/catalyst-job-registry-refresh.{timer,service}`,
   daily, root, no `User=` line), not through `netauto`/`sudo` at all -
   same shape as `netbox`'s own item-20 `site-revise` tick.
4. **Fail loud, write nothing on any failure.** A missing `base_url`
   custom field on any matched device, a non-`https://` `base_url`, a
   bad vault password, or `ansible-inventory` itself failing all raise
   before `config/catalyst_centers.json` is touched - the existing,
   already-working registry file is left exactly as it was. Hard-
   rejecting a non-`https://` value specifically guards against Basic
   Auth ever being sent in cleartext once M4's real client exists.
5. **"Adopt-and-notify," not "hold-until-accepted."** A changed
   `base_url` for an already-known key is applied immediately; the
   verb's own return value (`added`/`removed`/`changed`/`total`) is
   today's only notice - M5's Webex/audit forwarding doesn't exist
   yet, so there is no real sink to notify through. Revisit once M5
   exists, not designed further here.
6. **Key = NetBox device name**, unchanged from ADR-0008's own
   decision - `ansible-inventory --list`'s `_meta.hostvars` keys are
   exactly that.

## Alternatives considered

- **A plain `requests`-based client, matching `netbox_site_client.py`'s
  own shape**, re-deriving the plugin's `role`/`has_primary_ip`/
  `status` filters and `custom_fields.cf_field_base_url` mapping
  directly. Would have kept this tool fully Ansible-free. Rejected -
  tool owner's own direction, given directly, to consume the real
  file instead of reimplementing it; re-deriving NetBox's own
  collection logic by hand also risks silently drifting from whatever
  the maintained collection actually does as NetBox versions change.
- **A full `ansible-playbook` call** (mirroring `netbox`'s own
  `SiteScheduleRevise.yml`, which wraps a Python script rather than
  invoking `nb_inventory` directly). Unnecessary here - there is no
  Python script on the other end to hand a resolved token to;
  `ansible-inventory --list` already returns the fully resolved
  `_meta.hostvars` structure this module needs, with no playbook
  required.

## Consequences

- `helper/dispatch.py`'s `ALLOWED_VERBS` and `HelperContext` both grow
  (`registry_path`, and `netbox_inventory_path`/`netbox_auth_path`/
  `ansible_collections_path`/`ansible_inventory_bin`/
  `netbox_vault_pass_path`, all `None`/defaulted for every verb except
  `refresh-registry`). `helper/cli.py`'s `build_context()` reads five
  new, all-optional env vars for these.
- `requirements.txt`/`requirements.yml` reference ADR-0008's own README
  note ("this tool has no Ansible role at all") needs a footnote, not a
  retraction - true of every verb except this one.
- `scripts/deploy.sh` gained one step: installing `requirements.yml`'s
  collections into this tool's own `.ansible/collections`, root-owned,
  right after the existing `.venv` creation step.
- No change to `deploy/sudoers.d/` - `refresh-registry` never crosses
  into `sudo` at all, reached only via its own timer.
- `authentication/netbox_auth.yml` (does not exist in the repo yet,
  same status as `config/catalyst_center_credentials.yml` before a
  real instance existed) needs creating and `ansible-vault encrypt`-ing
  before `refresh-registry` can run for real - see
  `authentication/netbox_auth.example.yml`.

## Still open, deliberately not decided here

- Whether `netbox_catalyst_centers.yml`'s `ansible_network_os:
  tags[0].slug` / `proxy: tags[2].slug` compose expressions (positional
  tag indexing) are reliable on the real NetBox instance - not this
  tool's own concern functionally (only `base_url` is consumed here),
  flagged only because positional indexing into an unordered-by-
  guarantee list is fragile in general.
- Adopt-and-notify vs. hold-until-accepted for a changed `base_url` on
  an existing key - raised in ADR-0008, still not reconsidered.
- The device-role filter's query parameter (`role=`) is now exercised
  exactly as written in the committed inventory file, not re-derived -
  still unverified against the real NetBox instance until
  `refresh-registry` actually runs there.
- M4's real client still needs building - `config/catalyst_centers.json`
  now has a real (if not yet exercised) path to real data, which
  narrows M4's remaining blocking input to the credential call itself.
