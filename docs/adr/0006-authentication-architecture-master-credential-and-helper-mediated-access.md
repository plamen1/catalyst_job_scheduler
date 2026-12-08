# ADR-0006: Authentication architecture — one CC-local master credential per instance, mediated entirely through the root-helper

- **Status:** Accepted, tool-owner-directed 2026-12-02, pre-implementation
  (amends status lines on
  [ADR-0001](0001-no-approval-gate-prime-parity.md) and
  [ADR-0003](0003-initial-job-account-and-ha-scoping.md) — their bodies
  are left as the original record per automation-design doc 06
  §6.2/§6.3's decision/finding split; only status lines point here).
  **2026-12-08:** Decision items 2 ("the only credential... both the
  live, creation-time lookups and the fire-time deploy/status calls" —
  i.e. the helper mediates every live call) and 4 (`systemd-creds`,
  "stored separately from `vault-readers`") revised by
  [ADR-0008](0008-vault-backed-credentials-and-privilege-split-execution.md) —
  the credential is now ansible-vault-encrypted, decrypted directly by
  whichever account is running (no longer root-only), and only
  `arm`/`stop` still cross into root at all. This body is left as the
  original record; read ADR-0008 for what actually holds today.
- **Date:** 2026-12-02.
- **Owner:** see README.md's own Owner section (TODO once assigned).

## Context

The tool owner asked directly how authentication should work: `netauto-operators`
need to be able to create recurring jobs, individual operators wanted a say in
using their own credentials, and the job has to keep running, unattended, after
the operator who created it has logged off — with the credential kept hidden
from users. This needed resolving before any executor code gets written, not
discovered mid-build.

**What's actually possible was checked against Cisco's own docs, not assumed:**

- Catalyst Center's Intent API has no stable personal "API key" concept distinct
  from an account's own password. Auth is Basic Auth (username:password) against
  `POST /dna/system/api/v1/auth/token`, returning a bearer token with a lifetime
  measured in an hour or so (documented explicitly for older releases; not
  independently reconfirmed for 3.2.3). Any identity that fires a recurring job
  needs its password durably available at fire time, no matter whose identity
  it is — a weekly or monthly job always outlives the token.
- GNOC engineers' real Catalyst Center logins are **AD-backed** (tool-owner
  confirmed). Storing an individual operator's AD password indefinitely for
  unattended reuse means: it goes stale on AD's own rotation schedule with no
  warning, a stale retry risks locking the operator's real enterprise account,
  and departing/role-changed staff keep a live credential pushing config until
  someone remembers to revoke it. None of this is a storage-mechanism problem —
  encrypting the password at rest better doesn't fix any of it.
- Catalyst Center's documented custom-role system (checked against the admin
  guide published specifically for release **3.2.x**, an exact version match)
  has **no standalone "Template" permission.** Template capability only exists
  as a dependency of **Network Provision > Device Provision**, a materially
  broader grant — the guide's own description covers "Application Policy,
  Application Visibility, Cloud, Site-to-Site VPN, Network/Application
  Telemetry, Security Service Insertion, Stealthwatch, and Umbrella
  provisioning" — and its *recommended* dependencies include **Plug and Play:
  Write** (device onboarding). **Catalyst Center cannot restrict a role to "CLI
  templates only."** Per-operator credentials would not have bought finer RBAC
  granularity than a shared account — every account hits the same
  Device-Provision-Write-or-nothing ceiling.

## Decision

1. **One CC-local master service credential per Catalyst Center instance** —
   not AD-backed, not shared across instances. CC-local means its password only
   rotates when this program decides to rotate it, a planned operation like
   every other vault-encrypted service credential already in this program
   (`netbox_corp_api_token`, `aws-prefix-svc`'s own credential), not an AD
   surprise. If, as the user's own "pick which Catalyst Center from which
   region" phrasing suggests, each region has its own Catalyst Center instance,
   **one account per instance already gives region-scoping for free** — no
   access-group/site-scoping trick is needed on top of that. This is stated
   conditionally on that topology being confirmed when the role is actually
   provisioned, not assumed here.
2. **This is the only credential this tool's code ever touches.** It is used
   for every Catalyst Center API call this tool makes — both the live,
   creation-time lookups (listing configured Catalyst Centers, listing a CC's
   own template catalog, running the preview call) and the fire-time
   deploy/status calls. Per-operator credentials are not used anywhere, for the
   reasons in Context, not because CC RBAC made them redundant.
3. **Stored separately from the existing `vault-readers` shared vault-password**
   (automation-design ADR-0005, 2026-11-26) — that group already holds three
   *other* service accounts (`netbox-automation-svc`, `netauto-svc`,
   `aws-prefix-svc`). Encrypting this tool's CC credential with that same
   shared vault password would let any of those three decrypt it, and adding
   `gnoc-service` to `vault-readers` to let it decrypt this one would let
   `gnoc-service` decrypt *their* files too. Use a vault ID scoped to this tool
   alone, or (preferred, see item 4) a `systemd-creds`-encrypted file — not the
   shared vault-pass.
4. **One authoritative storage mechanism: a `systemd-creds`-encrypted,
   host-bound file, decrypted only by the root-mediated helper.** `netauto`'s
   human-invoked CLI needs this secret for creation-time lookups (an
   interactive, sudo'd call path), and the fire-time systemd unit needs it too
   — the same dual interactive/service-invoked shape automation-design's own
   ADR-0005 hit for `netauto-svc`, and rejected plain `LoadCredentialEncrypted=`
   for specifically because it only covers a unit's own cgroup at start time,
   not an ad-hoc sudo'd call. Rather than layering two mechanisms, **both call
   sites go through the same root-mediated helper** (ADR-0003's own helper,
   whose scope this ADR extends — see Consequences), which is the only code
   path that ever runs `systemd-creds decrypt` against the file, whether
   servicing an interactive creation-time request or building the fire-time
   unit. The decrypted secret never reaches the operator's own process or the
   fire-time unit's own environment directly.
5. **What actually delivers the user's "restricted to CLI templates" request is
   the helper's own fixed verb allowlist, not Catalyst Center's RBAC** — Context
   already established CC cannot enforce that granularity. The helper exposes
   exactly: list-catalyst-centers, list-templates, preview, arm (create a
   recurring job), stop, fire (the fire-time deploy call), status (the
   fire-time post-deploy poll). Every verb takes validated arguments and returns
   only the fields the CLI actually needs — never the raw token, never a generic
   "make an arbitrary CC API call" passthrough. This is enforced in this tool's
   own code, unconditionally, regardless of what the master account's CC-side
   role nominally allows.
   **Correction, 2026-12-03**: the list above originally read "list-
   catalyst-centers, list-templates, preview, arm, stop" and called that
   "exactly" the allowlist, while Decision item 2 (unchanged, see above)
   already said the same helper mediates "the fire-time deploy/status
   calls" too. `fire`/`status` were missing from the list itself — an
   oversight caught before M3 (the helper) was ever built, not a changed
   decision. Fixed by adding them above; nothing else in this ADR changes.
6. **The master account's own CC-side role is still scoped as narrowly as
   Catalyst Center allows, as defense in depth, not as the primary
   control** — Device Provision: Write (the only path to Template capability),
   attempting to decline the Plug and Play: Write *recommended* dependency
   (the 3.2.x admin guide says overriding a recommended dependency only
   triggers a warning, not a block) — **unverified whether template deploy
   still works without it; test on a real/lab instance before relying on
   this.**
7. **`requester` must be stamped from the invoking OS identity (`SUDO_USER`),
   not trusted as free text** — more important now than when ADR-0003 first
   named this field, because Catalyst Center's *own* audit log will show the
   master service account as the actor for every single push, regardless of
   who requested it. This tool's own `audit_log.jsonl` (doc 13) is the only
   place real per-human attribution lives; it must not depend on an
   unauthenticated, operator-typed string.
8. **A rejected auth call at fire time (e.g. the master password was rotated on
   the Catalyst Center side without the credential file being updated in
   lockstep — an operational mistake, not an AD surprise, now that the account
   is CC-local) writes a distinct `credential_invalid` audit event**, alerts
   once via Webex, and does not retry — same "fail loud, not silent" discipline
   as everything else in this tool, now scoped to one deliberately-managed
   rotation case instead of N AD-driven ones.

## Alternatives considered

- **Each operator's own AD credential, stored indefinitely (original "Option
  B").** Raised directly by the tool owner, then set aside once the AD
  rotation/lockout/offboarding risk was made concrete, and once it was
  confirmed Catalyst Center's RBAC can't give per-operator credentials any
  finer-grained safety than the shared account gets anyway.
- **Operator's own credential, live at creation-time only, never stored
  ("Option C").** Would have been a reasonable middle ground; superseded by the
  tool owner's direct instruction to use one master credential and shrink its
  CC-side RBAC scope instead.
- **A plain environment variable for the stored credential.** Rejected
  outright — `/proc/<pid>/environ` is readable by the owning account, inherited
  by every child process, and routinely leaks into `ps` output and verbose
  logs. systemd's own documentation built credential files specifically to
  replace this pattern.
- **Encrypt the CC credential with the existing shared `vault-readers`
  password.** Rejected — see Decision item 3; it widens, not narrows, which
  accounts can decrypt which secrets, repeating the exact class of finding
  automation-design's own ADR-0005 flagged (what each account's *own*
  vault-encrypted files happen to carry) rather than fixing it.
- **Site-scoped Catalyst Center access groups (role + site) as the region-
  scoping mechanism**, instead of one CC-local account per instance. Set aside
  as likely unnecessary if each region genuinely has its own CC instance (item
  1), and left as a fallback only if that topology assumption turns out wrong —
  its own Intent-API-vs-site-scoping interaction is unresolved anyway (see
  Still open).

## Consequences

- **ADR-0003's root-mediated helper changes scope.** It no longer only "takes a
  validated job id and installs a fixed template unit" — it is now also the
  sole mediator of every live Catalyst Center API call this tool makes, through
  the fixed verb allowlist in Decision item 5, and the sole decryptor of the
  master credential. Its privilege footprint is larger than ADR-0003 originally
  described; this is deliberate, not scope creep, since the alternative (the
  credential reachable from the operator's own process) is exactly what
  "credentials hidden from users" rules out.
- **ADR-0001's permission model gains a second axis.** ADR-0001 scoped
  permission entirely through OS-level account/group membership
  (`netauto-operators`). This ADR adds Catalyst Center's own RBAC as a second,
  defense-in-depth layer on the master account itself — but per Decision item
  6, this second layer is **not** load-bearing for ADR-0001's own substitute
  guardrails (switch-count cap, deny-list, preview). Those are still enforced
  entirely in this tool's own code, not by Catalyst Center's role system.
- **Operator-facing behavior**: `netauto catalyst_job recur`/`list`/`stop` never
  prompt for a Catalyst Center password. Every live CC interaction (even
  listing templates) goes through the helper. This is a deliberate UX
  consequence of Decision item 2 the tool owner should confirm matches
  expectations once the CLI is actually built.
- Tests/schema: **none** — this ADR is entirely about execution/credential
  architecture, not `JobRequest`'s shape. No changes to `schema/models.py`.

## Still open, deliberately not decided here

- **Headline caveat, not a footnote: whether Catalyst Center's role-based
  Deny/Read/Write actually gates the Intent API (REST) at all, or only GUI
  visibility.** The 3.2.x admin guide defines "Deny" only as "the user... cannot
  view this feature in the GUI" and does not map any permission category to any
  specific REST endpoint. **If role scoping turns out to have no effect on API
  calls, Decision item 6 is cosmetic**, and 100% of this tool's "templates
  only" enforcement rests on the helper's verb allowlist alone (which was
  always the primary control, per item 5 — but this would mean item 6 buys
  nothing extra). Verify on a lab instance: create a Device-Provision-Write-only
  role, attempt a template-deploy-v2 call under it, see what actually happens.
- Whether "Intent API" is a child of "Extensions" in the 3.2.x permission
  hierarchy, and if so, whether that inherits Extensions' documented
  site-scoping restriction ("cannot be assigned to a site-scoped access group
  if set to Read/Write") — checked twice against the fetched page text,
  genuinely unresolved from it either time. Matters only if the access-group
  site-scoping fallback (Alternatives) ever gets used.
- Whether Device Provision: Write can be granted while declining the Plug and
  Play: Write recommended dependency without breaking template deploy —
  untested (Decision item 6).
- Whether Catalyst Center enforces any password-expiry policy on CC-local
  accounts by default — not asserted either way; check before assuming
  "CC-local" fully means "rotates only when we choose."
- Whether the real automation VM's systemd version supports `systemd-creds` —
  same "verify against the real host" bucket as the already-open
  non-UTC-`OnCalendar=`-timezone-rendering question (see
  [ADR-0004](0004-recurring-jobs-and-template-owned-switches.md)/ROADMAP).
- How many real Catalyst Center instances/regions exist today, and whether
  "one CC-local account per instance" alone settles the region-scoping
  question — operational detail to confirm when the first real instance is
  provisioned, not a blocker on this ADR.
