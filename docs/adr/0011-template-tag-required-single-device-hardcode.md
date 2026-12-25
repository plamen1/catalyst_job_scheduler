# ADR-0011: Device resolution via Catalyst Center template tags — a tag is mandatory, exactly one online device, hardcoded

- **Status:** Accepted, tool-owner-directed 2026-12-08, pre-M4-exit.
  Resolves [ADR-0010](0010-m4-catalyst-center-http-client.md)'s own
  "Still open" item (`deploy()`'s target-device source) and
  [ADR-0007](0007-catalyst-center-instance-registry-and-per-instance-credentials.md)/
  ROADMAP's 2026-12-02 "protected-device deny-list source-of-truth"
  question, for the device-list half only. **2026-12-09:**
  [ADR-0013](0013-deploy-post-and-poll-real-shape.md) is `deploy()`
  actually using this method's own returned device (`instanceUuid`) in
  the real POST, confirmed against a live deploy - previously called
  here only for its validation side effect, the return value discarded.
- **Date:** 2026-12-08.
- **Owner:** see README.md's own Owner section (TODO once assigned).

## Context

ADR-0010 left `deploy()` unbuilt specifically because this tool had no
decided source for the `targetInfo` device list Catalyst Center's
deploy v2 API requires on every call. Resolved over several turns with
the tool owner, grounded in their own Postman testing against the real
instance (not guessed from docs alone):

1. Catalyst Center templates attach to **Network Profiles**, which are
   assigned to **Sites** - but a profile's site scope can be as broad
   as an entire floor/site, resolving far more devices than one
   template should ever target.
2. The tool owner's own plan: **tag specific switches directly**, tying
   each one to the CLI template it belongs to - narrower and more
   precise than the profile/site path. Confirmed via Postman:
   `GET /dna/intent/api/v1/template-programmer/template/{templateId}`
   returns the template's own `tags` array directly (flat body); a tag
   can carry `dynamicRules` (e.g. `hostname ILIKE '%pattern%'`) that
   auto-populate membership, not just manual per-device assignment;
   `GET /dna/intent/api/v1/tag/{tagId}/member?memberType=networkdevice`
   returns the resolved device list for that tag, each device carrying
   a `reachabilityStatus` field (`"Reachable"` confirmed for an online
   device).
3. Several other real templates in the same instance already carry
   their own distinct tags (`cloud-dmvpn-hub`, `branch-router-dmvpn-spoke`,
   etc.) - this is an established, pre-existing convention in this
   Catalyst Center, not something being introduced for the first time.
4. Tool owner's own operational description of the GUI deploy flow
   also confirmed `forcePushTemplate` (a real boolean in the deploy v2
   body) is very likely the "ignore compliance baseline mismatch and
   deploy anyway" option, and that "deploy for NOW" lands the push in
   Catalyst Center's own task monitor for immediate execution -
   matching the async `taskId`→`deploymentId`→poll design ADR-0010
   already flagged as a research finding, now tool-owner-confirmed
   independently.

Tool owner's explicit decisions from this same discussion:
- **Every template must have exactly one tag.** Not optional, not a
  fallback to profile/site resolution - if an operator picks a
  template with no tag, that has to be caught and surfaced, not
  silently handled some other way.
- **A tag must resolve to exactly one online device.** Hardcoded for
  v1 - "the intent for this to work only with tags... the intent is to
  perform execution against 1 device on a schedule basis." Expanding
  to multiple devices per template is an explicit future decision, not
  something to allow by accident now.
- **Offline devices are never eligible**, full stop - "if a device is
  offline we have to manually fix, we shouldn't retrieve offline
  devices for the template execution." Not retried, not warned-and-
  included - excluded entirely from consideration.

## Decision

1. **`helper/cc_client.py` gains `resolve_target_device(instance, template_id)`**,
   a new method on the `CatalystCenterClient` Protocol (not a new CLI
   verb - used internally by both `arm` and `deploy`). Looks up the
   template's own tags; requires exactly one; looks up that tag's
   device members; filters to `reachabilityStatus == "Reachable"`;
   requires exactly one such device remains. Any violation raises the
   new `TargetResolutionRejected(guard, message)`, a `CatalystCenterError`
   subclass carrying which of four guards fired: `no_template_tag`,
   `ambiguous_template_tag`, `zero_online_devices`,
   `multiple_target_devices`.
2. **`arm` now calls `resolve_target_device` too, discarding the
   result** - a genuinely new dependency (arm previously made zero
   live Catalyst Center calls; it needs CC reachable now) accepted
   deliberately so a misconfigured template (no tag, or a tag that
   doesn't resolve cleanly) is rejected the moment an operator picks
   it, not discovered at the job's first scheduled occurrence, days or
   weeks later. No side effect on rejection (same "fail before any
   job/unit/audit write exists" pattern ADR-0007 already established
   for the registry check).
3. **`fire` distinguishes three outcomes now, not two**:
   `CatalystCenterAuthRejected` → `credential_invalid` (unchanged);
   `TargetResolutionRejected` → the new, dedicated `rejected` audit
   action with `guard` set to the specific reason (reusing vocabulary
   `jobstore/audit_log.py` already reserved for exactly this -
   "M4's switch-count-cap/deny-list guardrail rejections" - never
   actually exercised until now); anything else → ADR-0010's existing
   `failed` catch-all. A known, anticipated guardrail rejection is
   deliberately NOT the same audit outcome as an unexpected failure -
   operationally, "this template needs a tag fixed" and "something
   broke" call for different responses.
4. **`deploy()` calls `resolve_target_device` first, now for real** -
   if it raises, `deploy()` propagates it unchanged (letting `fire`'s
   new branch above catch it). If it succeeds, `deploy()` still raises
   `NotImplementedError` for the remaining, not-yet-built piece: the
   actual deploy POST body (`targetInfo`'s exact field shape,
   `forcePushTemplate`'s confirmed semantics) and the async poll loop -
   neither has been exercised against a real deploy call yet, only
   the lookups. This is real, incremental progress, not a relabeling:
   `arm`'s guardrail and `fire`'s `rejected` outcome are fully working
   today; only the push itself remains.

**Decision item 5, added same day**: `list_templates` only returns
templates belonging to **one Catalyst Center project, created
specifically for this tool's own use** - never every project in the
instance. Tool owner's own words: "The project will be specifically
created for that purpose so only the select list of templates will be
returned." Filtered client-side on the `projectName` field every
template entry already carries (confirmed via the same Postman
testing - no separate "list projects" call needed to resolve a name
to an id first). `RequestsCatalystCenterClient.TEMPLATE_PROJECT_NAME`
is a literal code constant (matching the same "hardcode it" phrasing
already used for items 1/2 above), overridable via
`CATALYST_JOB_TEMPLATE_PROJECT` for tests/an unusual deployment - the
real project doesn't exist yet, so this ships as a clearly-marked
placeholder (`"CHANGE-ME-ONCE-PROJECT-EXISTS"`) pending the tool owner
creating it and confirming the exact, case-sensitive name.

## Alternatives considered

- **Keep the Network Profile → Site → device-match path as the real
  mechanism**, with tags as a secondary filter. Rejected - tool owner's
  own direction was tags as the primary and only mechanism ("the
  intent for this to work only with tags"), specifically because
  profile/site scope is too broad on its own.
- **Let `arm` skip this check and defer everything to `fire`.**
  Rejected - catching a bad template/tag setup at the moment an
  operator picks it is strictly more useful than waiting for the
  job's first scheduled occurrence, and costs only one extra API call
  at arm time, which already happens to be exactly the same call
  `fire` would make anyway.
- **Treat "multiple online devices" as a count to deploy to, not an
  error.** Rejected for v1, explicitly - tool owner: "we can expand it
  later but intent is to perform execution against 1 device."

## Consequences

- `helper/cc_client.py`: new `TEMPLATE_DETAIL_PATH`/`TAG_PATH`
  constants, `TargetResolutionRejected`, `resolve_target_device`;
  `CatalystCenterClient` Protocol gains the new method.
- `helper/dispatch.py`: `_handle_arm` now resolves and keeps `instance`
  (previously resolved-then-discarded) and calls `resolve_target_device`
  through the existing `_call_cc_client` wrapper; `_handle_fire` gains
  the new `TargetResolutionRejected` branch, ordered before the
  existing catch-all.
- `jobstore/audit_log.py`'s `rejected` action is real now, not just
  reserved vocabulary - `guard` is one of the four values
  `TargetResolutionRejected` defines.
- `FakeCCClient` (tests) gains `resolve_target_device`, defaulting to
  "resolves fine" so every pre-existing `arm`/`fire` test keeps
  passing unchanged.

## Still open, deliberately not decided here

- The actual deploy POST body shape (`targetInfo`'s exact fields -
  likely `id`/`type` keyed off `instanceUuid`, unconfirmed) and
  `forcePushTemplate`'s precise semantics - tool owner is continuing
  Postman verification before this gets built.
- The async `taskId`→`deploymentId`→poll flow's exact response field
  names - sketched in ADR-0010, still unverified against a real
  deploy call specifically (only lookups tested so far).
- Whether `managementState == "Managed"` should also gate device
  eligibility alongside `reachabilityStatus == "Reachable"` - not yet
  asked.
- The real project's exact, case-sensitive name - `TEMPLATE_PROJECT_NAME`
  ships as an obvious placeholder until the tool owner creates the
  project and confirms it.
- Expanding beyond exactly one device per template - explicitly
  deferred, not designed. **Settled 2026-12-25**: re-raised in
  [ADR-0019](0019-resolved-device-template-name-human-schedule-and-active-only-list.md)
  as a verification item ("keep one device per template for now but we
  have to verify if there are special cases that have more than one"),
  then checked against the real host - every template's own tag
  resolves to exactly one `Reachable` device in production, none
  resolve to more than one. This rule stays as the real, confirmed
  behavior, not an untested assumption; no multi-device work is planned
  on this account.
