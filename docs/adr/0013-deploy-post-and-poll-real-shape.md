# ADR-0013: `deploy()`'s real POST/response shape, template-variable params, and the completion poll

- **Status:** Accepted, tool-owner-confirmed 2026-12-09. Builds the one
  remaining gap [ADR-0010](0010-m4-catalyst-center-http-client.md) and
  [ADR-0011](0011-template-tag-required-single-device-hardcode.md)
  both left open - the actual deploy POST body, the response shape,
  and the completion check - against a real, successful deploy, not a
  guess. `DEPLOY_PATH`'s own `v2` (ADR-0010's best guess from Cisco's
  docs) is corrected to `v1` here; neither ADR's own body is rewritten,
  only this status line points here.
- **Date:** 2026-12-09.
- **Owner:** see README.md's own Owner section (TODO once assigned).

## Context

Two rounds of real Postman testing against the live instance, both
pasted into `tshoot/log_output.txt`:

1. A real deploy (`test-VLAN-Change_2`, against the test switch
   `inmum-rel-5fdc-test-sw01`) - confirmed the POST body, the
   response, and the separate status-check response, end to end,
   completing in 4 seconds.
2. A second capture adding a `params` object inside `targetInfo[0]` -
   tool-owner-confirmed: these are REAL Catalyst Center template
   variables (the template itself defines 4 user variables), not this
   tool's own audit metadata, already tested working. They get
   rendered into the device's own running-config (an interface
   description) so a network engineer reading `show run` later can
   see which automation, user, template, and time changed it, without
   needing this tool's own audit log at all.

A real-host deploy ATTEMPT also failed the same session (`scripts/
deploy.sh` aborted creating `.venv`, `pyproject.toml`'s `requires-
python = ">=3.10"` not satisfied by whatever `python3` resolved to on
the VM) - unrelated to this ADR's own subject (the Catalyst Center API
itself, not this tool's own packaging), tracked separately in
`docs/ROADMAP.md`, not resolved here.

## Decision

1. **`DEPLOY_PATH` is `v1`, not `v2`.** `POST /dna/intent/api/v1/
   template-programmer/template/deploy` - `v2` was ADR-0010's own
   documented guess, never exercised until now; corrected, not
   reverted as a "fix" to that ADR's body.
2. **The POST body**, confirmed exactly:
   ```json
   {
     "forcePushTemplate": true,
     "isComposite": false,
     "templateId": "<template_id>",
     "targetInfo": [
       {
         "id": "<device's own instanceUuid>",
         "type": "MANAGED_DEVICE_UUID",
         "params": {
           "automation_vm": "<this process's own hostname>",
           "template": "<the template's own name field>",
           "username": "<the decrypted CC credential's own username>",
           "time": "<local date/time/tz, tool-owner-confirmed format>"
         }
       }
     ]
   }
   ```
   `forcePushTemplate: true` and `isComposite: false` are hardcoded,
   unconditional - no composite-template support exists or is planned
   (doc 11 §11.5's "don't build for a hypothetical future requirement"
   applies here directly). `targetInfo`'s device `id` is
   `resolve_target_device()`'s own returned device's `instanceUuid` -
   that method's return value is now actually USED by `deploy()`
   (previously called and discarded, since nothing after it was built
   yet).
3. **The 4 `params` fields and exactly how each is sourced** - all
   real Catalyst Center template variables, tool-owner-confirmed, not
   guessed:
   - `automation_vm` - `socket.gethostname()`, read fresh at deploy
     time (whichever host `fire` actually runs on).
   - `template` - the template's own `name` field, fetched via one
     more `GET .../template/{id}` call. Deliberately a SECOND call to
     the same endpoint `resolve_target_device()` already makes
     internally, not a change to that method's own return type -
     `arm()` also depends on `resolve_target_device()` and discards
     its return value entirely; changing what it returns to smuggle
     the template name through would ripple into that call site and
     every existing test asserting its exact return shape, for a cost
     (one extra cheap, read-only GET, once per `fire`) not worth
     avoiding that.
   - `username` - the SAME Catalyst Center credential's own username
     `_authenticated_session()` already decrypts for Basic Auth,
     re-decrypted independently inside `deploy()` rather than changing
     `_authenticated_session()`'s own return signature (used by 4
     other methods, several tested directly against its current
     `-> requests.Session` shape). A second `ansible-vault view` call
     costs a fraction of a second, once per `fire` - cheaper than the
     blast radius of a signature change.
   - `time` - `datetime.now().astimezone().strftime("%b %d %Y %H:%M
     %Z")`, tool-owner-confirmed format (e.g. `Dec 09 2026 15:36
     EST`), using the automation host's own configured local timezone,
     never UTC or a hardcoded business timezone. **Confirmed
     separately, same session**: `%Z`'s own output is platform-
     dependent - this dev machine's Windows Python prints a full name
     (`FLE Standard Time`), not a short abbreviation. The real
     automation VM is Linux; what it actually prints there is
     unverified - flagged in `docs/ROADMAP.md`, not assumed.
4. **The response's `deploymentId` field is a free-text sentence, not
   a clean UUID** - confirmed exactly:
   ```
   Deployment of  Template: <templateId>.ApplicableTargets:
   [<deviceId>]Template Deployemnt Id: <realDeploymentId>
   ```
   (Cisco's own typo, "Deployemnt" - preserved verbatim, it's their
   API's exact text.) `_extract_deployment_id()` pulls the LAST UUID-
   shaped substring out of that sentence via regex, not the first -
   `templateId`/`deviceId` both appear earlier in the same string.
   Raises `CatalystCenterError` if the field contains no UUID at all,
   rather than returning a wrong one silently.
5. **No `taskId` indirection needed after all** - simpler than ADR-
   0010's own forum-sourced guess ("POST returns a `taskId`, the real
   `deploymentId` needs a task lookup"). The real response IS the
   deployment id (embedded as above), synchronously, on the same call.
6. **`status()` itself needed no changes** - its assumed shape
   (top-level `status`, a `devices[]` array with per-device `status`/
   `detailedStatusMessage`) is now confirmed exactly against a real
   `SUCCESS` response.
7. **Polling to a terminal state lives in `_handle_fire`
   (`helper/dispatch.py`), not inside `deploy()` itself.** `deploy()`
   stays a single POST, returning immediately with the extracted
   `deployment_id` - the standing requirement (tool-owner-stated,
   2026-12-08, `docs/ROADMAP.md`) that `fire` must never write
   `completed` off a successful POST alone is met by a NEW
   `_poll_deployment_status()` helper in `dispatch.py`, called right
   after `deploy()` succeeds, before any audit event newer than
   `fired` is written. Kept out of `deploy()` itself so `status()`
   stays the one method both this poll AND an operator's own manual
   `status` verb call go through - no duplicated polling logic.
8. **Terminal states: only `"SUCCESS"`/`"FAILURE"` are treated as
   terminal** - only `"SUCCESS"` was actually observed in the one real
   test; `"FAILURE"` is included defensively (the obvious Cisco-
   convention counterpart) but UNCONFIRMED against a real failing
   deploy. Any other value, including one never seen before, is
   treated as "still in progress" and polled again - never guessed as
   either outcome. If the poll budget (`DEPLOY_POLL_MAX_ATTEMPTS`,
   `DEPLOY_POLL_INTERVAL_SECONDS` - 30 attempts × 2s = 60s, both
   module constants in `dispatch.py`, no env override, same pattern as
   `FIRE_TOLERANCE`) runs out before a terminal value appears, the
   last observed status is returned as-is and `_handle_fire` treats
   that the same as an explicit `"FAILURE"` - fails loud, never
   silently reports `completed`.

## Alternatives considered

- **Poll inside `deploy()` itself, returning only once terminal.**
  Rejected - `status()` needs to exist independently anyway for the
  operator-facing manual `status` verb (already built, used directly
  by `netauto-svc`); keeping the poll in `dispatch.py` lets both paths
  share the exact same `status()` call instead of duplicating polling
  logic in two places.
- **Change `resolve_target_device()`'s return type to also carry the
  template detail**, avoiding deploy()'s second GET for the name.
  Rejected - `arm()` depends on this method too and discards its
  return value entirely; several existing tests assert its exact
  current return shape (`Dict[str, Any]`, the device alone). The cost
  of a redundant, cheap, read-only GET once per `fire` is smaller than
  the blast radius of changing a method both verbs already depend on.
- **Hardcode `time`'s timezone to a fixed business timezone** (e.g.
  always Eastern) instead of the host's own local one. Rejected,
  tool-owner's own choice - the automation host's own configured
  timezone is the source of truth; if that's ever wrong, it should be
  visibly wrong in the rendered CLI (a loud, diagnosable symptom), not
  silently papered over by a hardcoded value that happens to usually
  be right.

## Consequences

- `helper/cc_client.py`: `DEPLOY_PATH` corrected to `v1`; new
  `_extract_deployment_id()`/`_UUID_RE`; `deploy()` fully built
  (previously `NotImplementedError`).
- `helper/dispatch.py`: new `_poll_deployment_status()`,
  `DEPLOY_POLL_INTERVAL_SECONDS`/`DEPLOY_POLL_MAX_ATTEMPTS`/
  `_DEPLOY_TERMINAL_STATUSES`; `_handle_fire` now polls before writing
  `completed`, and writes `failed` (not `completed`) on an explicit
  `FAILURE` or an exhausted poll budget - reusing the existing `failed`
  action, not a new one.
- 6 new/changed tests (251 total, up from 245). `black`/`mypy`/
  `bandit` clean.
- **Real, written-down limitation**: the only real deploy tested so
  far completed in 4 seconds and returned `"SUCCESS"` cleanly - the
  60-second poll budget, the 2-second interval, and the `"FAILURE"`
  terminal-state string are all UNTESTED against a genuinely slow or
  actually-failing deploy. Revisit once one happens for real, not
  guessed tighter or looser here.
- **Still open, not resolved here**: whether `%Z`'s actual output on
  the real (Linux) automation VM renders something sensible into the
  device's own interface description - confirmed only that it's
  platform-dependent (this dev machine's Windows Python prints a full
  name, not an abbreviation); the real VM is unverified. Tracked in
  `docs/ROADMAP.md`, not assumed either way.
- **Unrelated, found the same session, tracked separately**: the real
  `scripts/deploy.sh` run that prompted this testing session failed on
  `pyproject.toml`'s own `requires-python = ">=3.10"` during `.venv`
  creation - a packaging/Python-version issue on the automation VM,
  nothing to do with this ADR's own subject (the Catalyst Center API).
  Tracked in `docs/ROADMAP.md`'s own M7 entry, not fixed here.
