# ADR-0016: `webex_room_id` and the syslog destination move to plain, committed `config/` files

- **Status:** Accepted, tool-owner-directed 2026-12-21.
  Amends [ADR-0015](0015-missed-job-sweep-and-webex-only-notifier.md)
  Decision items 6 and 8 — ADR-0015's own body is left as the original
  record (doc 06 §6.2 — ADRs are never edited after acceptance); this
  ADR is what actually changes those two items. ADR-0015's code had
  only just landed on `main` (same day) when this was raised, before
  any real deploy of M5 ever happened — amended here rather than
  reworked silently inside that same commit.

## Context

While preparing to actually run M5 on the real host for the first
time, the tool owner asked where `webex_room_id` and the syslog
destination (`syslog_host`/`syslog_port`/`reporting_host`) should
come from, pointing at `aws_prefix_update`'s own
`inventories/production/group_vars/all/{WEBEX_CHAT,SYSLOG}.yml` as
the fleet's existing precedent.

Checking that precedent directly (not assumed): `aws_prefix_update`'s
`WEBEX_CHAT.yml` only wraps `webex_bot_token` in an inline `!vault`
block; `webex_room_id`/`webex_approvers` sit next to it in the clear,
in the same file — `docs/adr/0008-workdir-credential-files-world-
readable.md` in that repo states the reasoning explicitly: "Vault
encryption already protects the actual secrets... anything else
plaintext in these files being filesystem-readable... is an accepted,
deliberate gap, not something to narrow." `SYSLOG.yml` is plain
throughout — `syslog_host`/`syslog_port`/`reporting_host` are not
secrets in that project's own model either.

That inline-`!vault`-within-an-otherwise-plain-file shape only works
because `aws_prefix_update` is Ansible-role-driven: `ansible-playbook`
itself transparently decrypts an inline `!vault` scalar while loading
`group_vars`, as part of its own variable-resolution pipeline.
`catalyst_job_scheduler` has been Ansible-free for its own execution
since M7 (ADR-0003/0006) — it never calls `ansible-playbook`, only
shells out to the `ansible-vault`/`ansible-inventory` CLI binaries as
narrow utilities (`helper/vault_credential.py`'s own docstring: "this
tool has been Ansible-free since M7... and pulling in `ansible-core`
just for this one call would reverse that"). A plain `yaml.safe_load`
has no `!vault` constructor registered; a file mixing plain fields
with one inline-vaulted field would need either a new `ansible-core`
library dependency (reversing that stated position) or a bespoke
partial-decrypt scheme — real new complexity, not a drop-in copy of
the other project's file.

`inventories/production/` specifically was also checked against this
tool's own existing use of that directory name:
`inventories/production/netbox_catalyst_centers.yml` is the NetBox
dynamic-inventory **plugin config** `ansible-inventory` consumes
directly (ADR-0009) — a different purpose than a stash of arbitrary
app settings. Reusing the directory name for unrelated config would
conflate the two.

## Decision

1. **`webex_room_id` moves to a new, plain, committed
   `config/webex_notify.yml`** — `authentication/webex_notify.yml`
   (ADR-0015 item 6) now holds `webex_bot_token` alone, still
   whole-file `ansible-vault`-encrypted, still the one real secret.
   `config/webex_notify.yml` gets the exact same non-secret treatment
   `config/tls_policy.json` already has: `yaml.safe_load`, no vault
   call, hand-editable with an ordinary `git commit`, left at its
   default `0644` by `scripts/deploy.sh`'s generic pass (not narrowed
   — nothing in it is secret). `helper/vault_credential.py`'s
   `decrypt_webex_credential` now returns the bot token alone (`str`,
   not a tuple); `helper/webex_notify.py` gained `load_room_id(path)`,
   a plain YAML read with no `ansible-vault` subprocess at all.
2. **The syslog destination moves to a new, plain, committed
   `config/syslog.json`** — `{"syslog_host", "syslog_port",
   "reporting_host"}`, same non-secret treatment as item 1.
   `jobstore/audit_log.py`'s `forward_to_syslog` now resolves its
   destination via `_resolve_syslog_settings()`: the `SYSLOG_HOST`/
   `SYSLOG_PORT`/`REPORTING_HOST` env vars win when `SYSLOG_HOST` AND
   `REPORTING_HOST` are both set (kept as the quick override every
   test in `test_jobstore_audit_log.py` already uses, and an escape
   hatch for an ad-hoc run); otherwise falls back to
   `config/syslog.json`. A leftover `CHANGE-ME` placeholder in that
   file counts as "not configured," same as the file not existing.
3. **Real, if secondary, consequence of item 2**: `arm`/`stop` can
   now actually reach a syslog collector, which they could not under
   ADR-0015's pure-env-var design — that path runs through
   `netauto-svc`'s sudo-mediated launcher (ADR-0008), whose sudoers
   grant has no `SETENV` (doc 14 §14.4), so an operator's own shell
   env never reached it. `config/syslog.json` is a plain file read
   directly off disk by `append_event` regardless of which account or
   path called it, so once it's filled in, every verb that writes an
   audit event forwards — not just `fire`/`refresh-registry`/`sweep`.
4. **Both new files ship with `CHANGE-ME` placeholders**, committed as
   real (not `.example.`) files — unlike the two-step `cp *.example.*
   && $EDITOR && ansible-vault encrypt` dance the two still-secret
   files need, these are edited and committed directly, no vault
   step, no VM session required at all (can be done from any checkout
   with push access). README gained step "3a" for this.

## Alternatives considered

- **Literally adopt `inventories/production/group_vars/all/` as the
  directory name, with inline `!vault`** — rejected: would need a new
  `ansible-core` library dependency to parse the `!vault` tag outside
  an `ansible-playbook` run, reversing this tool's own stated
  Ansible-free-since-M7 position for no real benefit over a plain
  `config/` file plus the already-working whole-file-vault mechanism.
- **Leave `webex_room_id`/syslog destination where ADR-0015 put them**
  (room id behind the same whole-file vault as the bot token; syslog
  destination env-var-only) — rejected: neither value is secret, so
  gating ordinary edits behind a vault decrypt/edit/re-encrypt cycle
  (room id) or making `arm`/`stop` structurally unable to forward at
  all (syslog) cost real ergonomics for no security benefit.
- **A single combined `config/notify.json`** for both room id and
  syslog destination — rejected: unrelated concerns (Webex vs.
  syslog) with unrelated consumers (`helper/webex_notify.py` vs.
  `jobstore/audit_log.py`); two small files, each read by exactly the
  module that needs it, costs nothing and avoids a false coupling.

## Consequences

- `authentication/webex_notify.example.yml` simplified to
  `webex_bot_token` only.
- New: `config/webex_notify.yml`, `config/syslog.json` (both real,
  committed, placeholder values).
- `helper/vault_credential.py::decrypt_webex_credential` now returns
  `str`, not `Tuple[str, str]`.
- `helper/webex_notify.py` gained `load_room_id`.
- `jobstore/audit_log.py` gained `_resolve_syslog_settings`,
  `_SYSLOG_CONFIG_PATH`.
- `helper/dispatch.py`'s `HelperContext` gained `webex_room_config_path`;
  `helper/cli.py`'s `build_context` resolves it
  (`CATALYST_JOB_WEBEX_ROOM_CONFIG` env override, default
  `config/webex_notify.yml`).
- README's "Service / deploy" section gained step "3a"; "Syslog
  forwarding" section rewritten for the new source-of-truth order and
  the `arm`/`stop` consequence (item 3 above).
- Still true, unchanged from ADR-0015: the sweep is the only thing
  that ever sends a Webex message; syslog forwarding carries every
  audit action, not just `missed`.
