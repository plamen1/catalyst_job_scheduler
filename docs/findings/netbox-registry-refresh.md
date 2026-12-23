# Findings: `refresh-registry` / `helper/netbox_registry.py`

Real-run bugs and build notes for the one Ansible-dependent verb in
this tool (`refresh-registry`, docs/adr/0009) - not design decisions
(no alternative was weighed for any of these), per automation-design
doc 06 §6.3.

## Missing `pytz` dependency makes every refresh silently find zero devices (2026-12-23)

Real gap, found during the first real end-to-end test on the
automation VM. `netauto catalyst_job list-catalyst-centers` kept
returning `{"catalyst_centers": []}`, and
`catalyst-job-registry-refresh.service` kept logging a clean
`{"status": "refreshed", "added": [], "removed": [], "changed": [],
"total": 0}` on every single run - no error anywhere, despite:

- the real NetBox read-only token being confirmed valid and correctly
  scoped,
- both real Catalyst Center devices (`usvax-catalyst-center`,
  `inmum-catalyst-center`) confirmed to have the right NetBox role
  (`net-catalyst-center`), `status: active`, a primary IP, and the
  `cf_field_base_url` custom field populated,
- `authentication/netbox_auth.yml`'s decrypted content confirmed
  byte-identical between the live `v0.1.4` release, the `-workdir`
  checkout, and a `v0.1.4` tag checkout,
- the `systemd-creds`-mediated vault password (docs/adr/0014)
  confirmed working via `ansible-vault view`/`decrypt` directly.

None of that was the problem. **`ansible_collections.netbox.netbox`'s
`nb_inventory` plugin requires the `pytz` Python package at runtime
(for parsing NetBox's timestamp fields), and `requirements.txt` never
listed it.** `requirements.yml`'s `ansible-galaxy collection install`
only installs the collection's own Ansible-side content - it never
installs a collection's Python package dependencies, and nothing in
`scripts/deploy.sh`/`setup-python-env.sh` did that separately either.
So this tool's own venv (dev and every real deploy, `v0.1.0` through
`v0.1.4`) has never had `pytz`, and `nb_inventory` has never actually
been able to parse the inventory file at all.

The reason this surfaced as a clean, error-free `total: 0` instead of
a loud failure: when every inventory plugin fails to parse a source,
`ansible-inventory` still exits `0` and prints a valid-but-empty
fallback (`{"_meta": {"hostvars": {}}, "all": {"children":
["ungrouped"]}}`) with only a `[WARNING]`, not a raised error.
`netbox_registry.fetch_registry_from_netbox`'s own `subprocess.run(...,
check=True)` sees exit `0` and valid JSON, so it never raises
`NetboxRefreshError` - and its own `_meta.hostvars` check (deliberately
written to treat a real, empty "role filter matched nothing yet"
result as legitimate, not an error - see that function's docstring)
has no way to distinguish "the plugin genuinely found zero matching
devices" from "the plugin never actually ran at all." Confirmed by
reproducing the exact `"pytz must be installed to use this plugin"`
traceback directly (`ansible-inventory -vvv` against the real
inventory file), and by confirming `pytz` is absent from a venv built
straight from this repo's own `requirements.txt`.

Fixed same day: `pytz>=2021.1` added to `requirements.txt`. No code
change needed in `helper/netbox_registry.py` itself - confirmed on the
real VM that installing `pytz` into the already-deployed `v0.1.4`
venv immediately fixed `refresh-registry` (`total: 2`, both devices
populated into `config/catalyst_centers.json`), without touching
`authentication/netbox_auth.yml`, the inventory file, NetBox
permissions, or anything in docs/adr/0014's `systemd-creds` mechanism.

A secondary, unrelated drift was also found while troubleshooting this
(not yet fixed): the live `v0.1.4` release's
`inventories/production/netbox_catalyst_centers.yml` has `group_by:
[sites, tags]`, missing `manufacturers`, which every tagged release
(`v0.1.0` through `v0.1.4`) has in git. `group_by` only affects
inventory grouping, not which hosts get returned, so it's unrelated to
this bug - but it means something hand-edited that file on the live
host outside of `deploy.sh` at some point. Worth a follow-up `diff`
against git before the next deploy, not urgent.
