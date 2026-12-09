# ADR-0010: M4 — plain REST Catalyst Center client, `deploy()` deferred

- **Status:** Accepted, tool-owner-directed 2026-12-08, pre-M4-exit.
  Fulfills [ADR-0006](0006-authentication-architecture-master-credential-and-helper-mediated-access.md)
  Decision item 2/8, [ADR-0007](0007-catalyst-center-instance-registry-and-per-instance-credentials.md)
  Decision item 6, and [ADR-0008](0008-vault-backed-credentials-and-privilege-split-execution.md)'s
  own stubbed-client shape - none of their bodies are revised by
  building what they already specified. **One correction**: ADR-0007
  Decision item 7 ("TLS verification... is mandatory - `verify=False`
  is not an acceptable shortcut") is, in practice, revised by
  ADR-0008's `config/tls_policy.json` shipping `verify: false` - that
  ADR's own Status line never named item 7 as something it touched.
  Noted here, now that this build is the first thing to actually wire
  `tls_policy.json` into a real call; ADR-0007's body is left as the
  original record. **Same day:** the target-device source this ADR's
  own "Still open" section left unresolved is answered by
  [ADR-0011](0011-template-tag-required-single-device-hardcode.md) -
  Catalyst Center's own per-template tags, confirmed via the tool
  owner's Postman testing. **Also same day:** Decision item 9's own
  `vault_pass_path` now resolves to this tool's own dedicated key, not
  automation-design's shared `/etc/automation-vault/vault-pass` - see
  [ADR-0012](0012-dedicated-vault-pass-not-shared.md); the field rename
  itself (`netbox_vault_pass_path` → `vault_pass_path`) is unaffected.
  **2026-12-09:** this ADR's own title ("`deploy()` deferred") and
  `DEPLOY_PATH`'s `v2` guess are both superseded by
  [ADR-0013](0013-deploy-post-and-poll-real-shape.md) - `deploy()` is
  real now, confirmed against a live deploy, and the real path is
  `v1`.
- **Date:** 2026-12-08.
- **Owner:** see README.md's own Owner section (TODO once assigned).

## Context

Tool owner asked directly why the `cisco.catalystcenter` Ansible
collection would be used at all instead of Catalyst Center's own plain
REST API - the right question. Checked properly before answering:
`cisco.catalystcenter.configuration_template_deploy` exists, but no
confirmed module exists for template preview or deployment-status
polling (the status module only exists in `cisco.dnac`, deprecated and
being removed from Ansible 14), and the collection's own documentation
contradicts itself about which Catalyst Center version it supports.
Confirmed: build M4 as plain `requests` against Cisco's own documented
endpoints, same as `netbox`'s own `netbox_site_client.py` precedent.

While building, found Catalyst Center's deploy v2 API requires an
explicit `targetInfo` device array on every call (ROADMAP's own
2026-12-02 research already flagged this; still unresolved) and is
**asynchronous** - the `POST` returns a `taskId`, not a `deploymentId`;
the real `deploymentId` has to be looked up via `GET /dna/intent/api/v1/task/{taskId}`
(only forum-documented, not in Cisco's official docs - unverified).
Neither of these blocks building `list_templates`/`preview`/`status`,
but both block `deploy()` specifically.

## Decision

1. **`helper/cc_client.py`'s `RequestsCatalystCenterClient`** replaces
   `NotImplementedCatalystCenterClient` (deleted) as the real M4
   implementation - plain `requests`, no Ansible collection. Mints a
   fresh bearer token on every call (`POST /dna/system/api/v1/auth/token`,
   Basic Auth, ADR-0007 item 6), via Cisco's documented endpoints:
   - `list_templates`: `GET /dna/intent/api/v1/template-programmer/template`
   - `preview`: `PUT /dna/intent/api/v1/template-programmer/template/preview`
     (`deviceId` omitted - optional per docs, but whether preview is
     actually useful/side-effect-free with no device context is
     unverified; not asserted as working here)
   - `status`: `GET /dna/intent/api/v1/template-programmer/template/deploy/status/{deployment_id}`
2. **`deploy()` is deliberately not built** - raises `NotImplementedError`
   naming the real blocker (the undecided `targetInfo` device source),
   not a generic "M4 not done" message. Building it needs: (a) the
   tool owner's answer on where the device list comes from (NetBox tag/
   custom field, a local mapping file, or a `JobRequest` field - asked
   separately, not resolved in this ADR), and (b) the async poll-to-
   terminal-state design the Context section above found, once (a) is
   answered.
3. **`_handle_fire` gains a catch-all.** Previously, only
   `CatalystCenterAuthRejected` was caught after `fired` was written -
   a credential decrypt failure, a malformed TLS policy file, a
   connection/timeout error, or `deploy()`'s own `NotImplementedError`
   could all escape uncaught, leaving that occurrence's audit trail
   with no closing event (exactly what ADR-0002 exists to prevent). A
   bare `except Exception`, deliberate and commented as such (nowhere
   else in this codebase), now writes a new `failed` audit action with
   `detail=str(exc)` and returns cleanly. `list-templates`/`preview`/
   `status` get the equivalent fix via a shared `_call_cc_client`
   wrapper that turns the same failure modes into a clean `HelperError`
   instead of a bare traceback.
4. **TLS verification is wired for real**, not just a dormant config
   file: `requests`' own `verify=` is the registry's `ca_bundle` path
   when `tls_policy.json`'s `verify` is `true`, `False` when it isn't -
   with a stderr warning on every single call while it's off, so a
   disabled check can never go unnoticed in normal operation.
5. **Credential/TLS-policy paths are resolved lazily, inside each
   CC-calling method, never eagerly at client construction.** This
   keeps `arm`/`stop`/`refresh-registry` from ever touching the
   credential or TLS-policy file at all, with no separate verb-gating
   needed in `cli.py`'s `build_context` to enforce that - the client
   object itself is cheap and side-effect-free to construct for every
   verb.
6. **`ansible_vault_bin`/`ansible_inventory_bin` default to this tool's
   own venv (absolute paths), not bare names resolved via `PATH`.**
   `fire`'s own systemd unit sets no `PATH` at all (unlike
   `refresh-registry`'s unit, which does) - relying on `PATH` would
   have broken `vault_credential.py`'s first real caller. Found by
   re-reading the fire-time unit directly, not assumed.
7. **`helper/vault_credential.py`'s defensive `HOME`/`ANSIBLE_LOCAL_TEMP`
   env vars are passed through from the caller's own environment only,
   never defaulted to a shared path like bare `/tmp` here** - an
   earlier draft of this change did default to `/tmp`, and `bandit`'s
   own B108 check caught it immediately as the hardcoded-shared-tmp-
   directory pattern it exists to flag. Fixed by not inventing a
   default at all; `scheduling/units.py`'s fire-time unit sets a real,
   non-shared one instead (see item 8).
8. **The fire-time service unit gains `RuntimeDirectory=catalyst-job-scheduler`**
   plus `Environment=HOME=`/`ANSIBLE_LOCAL_TEMP=` pointing into it -
   `gnoc-service` has no home directory at all, and `ansible-vault`
   (this unit's first real caller of `vault_credential.py`) may need
   scratch space under `~/.ansible/tmp`; unverified either way.
   `RuntimeDirectory=` is systemd's own mechanism for this - creates
   and owns `/run/catalyst-job-scheduler` automatically, no manual
   provisioning step.
9. **`HelperContext.netbox_vault_pass_path` renamed to `vault_pass_path`,
   shared by both `refresh-registry` (ADR-0009) and the CC client** -
   it's the same file (automation-design's shared
   `/etc/automation-vault/vault-pass`, ADR-0005) either way, so one
   field, not two.

## Alternatives considered

See Context - the `cisco.catalystcenter` collection was the real
alternative considered, rejected on confirmed coverage/version grounds,
not a style preference.

## Consequences

- `helper/cc_client.py` fully rewritten; `tests/test_helper_cc_client.py`
  rewritten to match (real HTTP mocking via monkeypatched `requests`,
  not a "raises NotImplementedError" stub check).
- `jobstore/audit_log.py` gains `ACTION_FAILED = "failed"`.
- `requirements.txt` gains `requests` (previously only an indirect
  dependency via `pynetbox`, now imported directly too).
- M4 is NOT closed by this ADR - `deploy()` is the one method still
  blocking it, and that block is now precisely scoped (one open
  question, one design to finish once it's answered) rather than "the
  whole client isn't built yet."

## Still open, deliberately not decided here

- Where `deploy()`'s target-device list (`targetInfo`) comes from -
  asked of the tool owner, not yet answered.
- The async deploy-poll design itself (`taskId` → `task` →
  `deploymentId` → poll `status` to a terminal state, with a timeout) -
  sketched in Context, not built; the `taskId`→`deploymentId` step is
  only forum-documented, needs confirming against a real instance.
- Whether `list_templates`'s real response shape matches this client's
  `isinstance(result, list)` vs. `result.get("response", [])` guess -
  unverified against a real instance (two API versions were found
  during research, v1 and v2, with possibly different envelope shapes).
- Whether `ansible-vault view` genuinely needs `HOME`/`ANSIBLE_LOCAL_TEMP`
  at all - items 7/8 above are defensive, not confirmed necessary.
