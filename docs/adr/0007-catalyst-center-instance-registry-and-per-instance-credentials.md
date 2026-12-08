# ADR-0007: Catalyst Center instance registry — non-secret config split from the per-instance password

- **Status:** Accepted, tool-owner-directed 2026-12-07, pre-M4.
  **2026-12-08:** Decision items 1 (`ca_bundle`/`credential_file` as
  per-instance registry fields) and 3 (`systemd-creds`, one file per
  instance) revised by
  [ADR-0008](0008-vault-backed-credentials-and-privilege-split-execution.md) -
  `ca_bundle` became a single fixed policy value, not per-instance;
  `username`+`password` both moved into one ansible-vault-encrypted
  file, replacing `systemd-creds` entirely. This body is left as the
  original record; read ADR-0008 for what actually holds today.
  Decision item 1's other half (how the registry file is *populated*)
  is further narrowed by
  [ADR-0009](0009-netbox-sourced-instance-registry-refresh.md) -
  `config/catalyst_centers.json` now refreshes from NetBox via a
  dedicated `refresh-registry` verb, not hand-editing alone.
  **Correction, 2026-12-08** ([ADR-0010](0010-m4-catalyst-center-http-client.md)):
  Decision item 7 ("TLS verification... is mandatory - `verify=False`
  is not an acceptable shortcut") is, in practice, already revised by
  ADR-0008's `config/tls_policy.json` shipping `verify: false` -
  ADR-0008's own Status line never named item 7 as something it
  touched; noted properly only once ADR-0010 actually wired that file
  into a real call. Not re-litigated, just correctly attributed.
- **Date:** 2026-12-07.
- **Owner:** see README.md's own Owner section (TODO once assigned).

## Context

The tool owner asked directly: how is the master credential's
*username* supplied, and how does the timed API key actually get
generated? Checking the existing code against ADR-0006 found both
questions genuinely unanswered, not just unimplemented:

- `scripts/provision-credential.sh` prompted for exactly one secret
  string; `helper/credential.py`'s `decrypt_master_credential()`
  returned raw decrypted text with no structure. Nothing anywhere held
  a username, a base URL, or a CA bundle for any Catalyst Center
  instance.
- A second, more fundamental gap surfaced underneath it:
  [ADR-0006](0006-authentication-architecture-master-credential-and-helper-mediated-access.md)
  Decision item 1 already said **"one CC-local master service
  credential *per Catalyst Center instance*"**, but the code only ever
  supported **one** encrypted credential file, full stop -
  `provision-credential.sh`'s output path was a single hardcoded
  default, not something keyed by instance. There was also nowhere
  that mapped the opaque `catalyst_center` string a `JobRequest` carries
  to an actual base URL. ADR-0006 decided the *storage mechanism* for
  the password; it never decided where any of this other per-instance
  information lives.

## Decision

1. **A new, non-secret, git-tracked registry file,
   `config/catalyst_centers.json`.** One entry per Catalyst Center
   instance: `{"<key>": {"base_url", "username", "ca_bundle",
   "credential_file"}}` (`helper/cc_registry.py`'s
   `CatalystCenterInstance`). Ships as `{}` until real instances are
   known (an M4-blocking input, unchanged); `config/
   catalyst_centers.example.json` documents the shape.
2. **`JobRequest.catalyst_center` keeps its existing shape - a bare
   opaque string, the registry key - and carries nothing else.** No
   schema change. An operator-shaped request can never supply a URL,
   username, or file path directly; the helper resolves the key against
   the registry itself (`helper/dispatch.py`'s `_resolve_instance`),
   and rejects an unknown key outright. This matters: if a request
   could carry its own URL, anyone who could shape that JSON could
   redirect the master password at a host they control.
3. **The password remains the only thing ever stored encrypted
   (ADR-0006 Decision item 4), now genuinely one file per instance** -
   named by that instance's own `credential_file` field, fixing the gap
   in Context. `scripts/provision-credential.sh` now takes an
   `<instance-key>` argument and writes to
   `/etc/credstore.encrypted/catalyst_job_master_credential__<instance-key>`
   (soft-warns, does not block, if that key isn't yet in the registry -
   the two files are provisioned independently, with no fixed
   ordering).
4. **`cc_client.CatalystCenterClient`'s Protocol methods
   (`list_templates`/`preview`/`deploy`/`status`) now take an
   already-resolved `CatalystCenterInstance`, never a bare
   `catalyst_center` string.** Registry resolution (and its one
   failure mode) happens exactly once, in `dispatch.py` - M4's real
   implementation receives everything it needs (`base_url`/`username`/
   `ca_bundle`/`credential_file`) already resolved, and never has to
   load the registry itself.
5. **`list-catalyst-centers` is no longer part of the `CatalystCenterClient`
   Protocol at all.** It was never a live Catalyst-Center-side call to
   begin with - "listing configured Catalyst Centers" (ROADMAP's own
   M3 phrasing) always meant local config. `dispatch.py` now answers it
   directly from `HelperContext.registry` (key + `base_url` only -
   never username/CA bundle/credential path). **Real today, not
   blocked on M4.**
6. **The real M4 HTTP client mints a fresh bearer token on every single
   helper invocation** (`POST /dna/system/api/v1/auth/token`, Basic
   Auth using the resolved `username` + the password decrypted from
   `credential_file` at that moment) **and keeps it in memory only** -
   never written to disk, never cached or reused across invocations.
   This directly answers the "how do we generate the timed key"
   half of the tool owner's question: there is no refresh/reuse logic
   to build, because each sudo'd call is already one-shot (ADR-0006/
   0003) and the token's lifetime only has to outlive that one call.
7. **TLS verification against the registry's own `ca_bundle` is
   mandatory for the real M4 client - `verify=False` is not an
   acceptable shortcut.** A self-signed lab Catalyst Center makes this
   tempting; doing it anyway would hand the Basic Auth credential to
   anyone who can intercept the connection. Provisioning the actual CA
   bundle file at the path a registry entry names is deferred until a
   real instance exists to provision one for (no script for this yet).
8. **An instance that was armed against, then removed/renamed in the
   registry before it ever fires, writes a new, distinct
   `configuration_error` audit event** (`jobstore/audit_log.py`) rather
   than letting the lookup failure escape `_handle_fire` as a raw,
   uncaught exception - same fail-loud, never-retried discipline as
   `credential_invalid`, just a config-drift cause instead of a
   credential-rotation one. (Every other call site that resolves the
   registry - `arm`, `list-templates`, `preview`, `status` - fails
   before any side effect exists yet, so a plain rejected `HelperError`
   is enough there; only `fire` has already written `fired` by the time
   it resolves the instance.)

## Alternatives considered

- **Bundle username + password together inside one systemd-creds-
  encrypted JSON blob per instance**, instead of splitting them across
  the registry and the credential file. Would rotate the whole auth
  pair in one provisioning run, with no risk of the two drifting apart.
  Rejected in favor of the split: the base URL has to live in *some*
  non-secret config regardless (there is no live CC-side lookup for
  it), and once that config exists, keeping the rarely-changing
  username there too, alongside the file path it tells you to use, is
  simpler to read and review than diffing an encrypted file to confirm
  what changed. Accepted trade-off: username and password can now
  drift across two files if someone rotates only one by hand -
  mitigated, not eliminated, by `provision-credential.sh`'s own
  registry-presence warning.
- **Store the registry outside git, under `/etc`, like the credential
  file.** Rejected - it's non-secret, so there's no confidentiality
  reason to keep it out of the checkout, and a git-tracked file goes
  through the same code review and tagged-release process as
  everything else this tool does, which matters more here than
  confidentiality: the real risk is a *writable* registry pointing the
  master credential at an attacker-controlled host, not a *readable*
  one. (`scripts/deploy.sh`'s existing, unmodified ownership rules
  already make the deployed file `root:$ADMIN_GROUP 0644` - read-only
  for `netauto-operators`/`gnoc-service`/`netauto-svc`, writable only
  by root - so this needed no new provisioning step.)

## Consequences

- `cc_client.CatalystCenterClient`'s Protocol signature changed from
  M3's original shape (bare `catalyst_center: str` arguments). No real
  implementation existed yet to break; `NotImplementedCatalystCenterClient`
  and its tests were updated in the same change.
- `HelperContext` gained a `registry` field. `cli.py`'s
  `build_context()` dropped the M3-era placeholder that eagerly
  decrypted-and-discarded a single global credential path "to exercise
  the path" - that placeholder assumed one global file, which no longer
  exists, and was never load-bearing (nothing downstream could use the
  secret before M4 anyway).
- `scripts/deploy.sh`/`rollback.sh` need no changes - `config/
  catalyst_centers.json` is an ordinary tracked file, caught by the
  generic chmod/chown loop already in place.
- ROADMAP's M4 entry now has a concrete shape to build against: resolve
  instance → decrypt that instance's password → mint a token → make
  the call → let the token go out of scope.

## Still open, deliberately not decided here

- The real instance list itself - keys, base URLs, usernames (an
  M4-blocking input named before this ADR; this ADR now also says
  exactly what shape to supply it in).
- Whether `systemd-creds`'s `--name=` binding would still add anything
  on top of the swap protection one-file-per-instance naming already
  gives informally - check `man systemd-creds` on the real host
  (ADR-0006's own open item, narrowed here).
- How/when the CA bundle referenced by `ca_bundle` actually gets
  provisioned onto the host - no script exists for this yet, deferred
  until a real instance needs one.
- Whether a real M4 implementation should warn (or refuse to start)
  when `ca_bundle` doesn't exist on disk, versus just letting the
  eventual HTTPS call fail - not designed yet, M4's own problem.
