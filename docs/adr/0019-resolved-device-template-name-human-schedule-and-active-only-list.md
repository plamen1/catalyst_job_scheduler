# ADR-0019: Capture resolved device + template name, human-readable schedule, active-only `list-jobs`, and standardized notification format

- **Status:** Accepted, tool-owner-directed 2026-12-24, implemented in the
  same session. Builds on [ADR-0011](0011-template-tag-required-single-device-hardcode.md)
  (the exactly-one-device resolution this ADR surfaces rather than
  changes), [ADR-0018](0018-who-attribution-and-widened-webex-scope.md)
  (the Webex scope/plumbing this ADR's message rewrite sits inside), and
  automation-design's [doc 17](../../../automation-design/docs/17-notification-message-standards.md)/
  [ADR-0007](../../../automation-design/docs/adr/0007-notification-message-content-and-format-standard.md)
  (the fleet-wide content/format standard this is the first adoption of).
  Further amended by [ADR-0022](0022-weekly-recurrence-interval.md)
  (2026-12-26) — `describe_recurrence()` (this ADR's Decision item 4)
  gains wording for weekly's new `interval` field; everything else here
  is unchanged.
- **Date:** 2026-12-24.
- **Owner:** see README.md's own Owner section (TODO once assigned).

## Context

The tool owner, directly, after reviewing real `list-jobs`/Webex output:

> "The list-jobs shows active AND stopped jobs. At one point that will
> increase I think we should list only the active jobs... Next I would
> like for you to revise the syslog and webex format for the messages
> similarly to what AWS_prefix and Netbox have... Make sure when
> formating the message for Webex and Syslog that holds the template ID,
> attach also the template name because its more user friendly. Can we
> also pull the actual devices based off the tag the template belongs to
> in the arm flag as a resolved list of devices similarly like aws_prefix
> resolves the cloud routers AND also attach those same devices to the
> webex/syslog messages? Also convert the schedule from `*-*-*` into the
> equivalent daily/weekly/monthly keywords for the messages."

Four separate gaps, confirmed against the real code before writing
anything, per doc 11 §11.0.1:

1. **`list-jobs` only grows noisier over time.** `_handle_list_jobs`
   returned every job regardless of status; full history already lives
   in `audit_log.jsonl` regardless of what this one read-path shows.
2. **catalyst_job_scheduler's Webex/syslog *content* was ad hoc.**
   `aws_prefix_update/SERVICE_NOTIFY.yml` and `netbox/scripts/
   sync_summary_notify.py` both already use a proven
   `**Headline**` + `- Field: value` bullet shape (confirmed by the
   tool owner's own 2026-10-08 feedback that ad hoc prose "looked
   inconsistent with every other Webex post this tool sends"). There was
   no fleet-wide doc for message *content* the way
   [doc 13](../../../automation-design/docs/13-syslog-audit-forwarding.md)
   exists for the syslog *wire envelope* — doc 13 is scoped to
   PRI/HOSTNAME/APP-NAME/STRUCTURED-DATA/MSG only, never payload fields
   or Webex markdown. automation-design's new doc 17/ADR-0007 (written
   this same session) fills that gap; this ADR is catalyst_job_scheduler
   adopting it.
3. **The template name and resolved device were fetched, then
   discarded.** `helper/cc_client.py`'s `resolve_target_device()` already
   makes a template-detail GET (to read `tags`) that also contains the
   template's own `name` field — never read. Its return value (the
   device dict) was itself discarded by `_handle_arm`, which only ever
   called it for its validation side-effect (ADR-0011's exactly-one-
   device rule). Both values were available for free; nothing new needed
   fetching.
4. **`schema/models.py`'s `Recurrence` already carries clean structured
   fields** (`frequency`/`weekdays`/`day_of_month`/`time`/`timezone`)
   *before* `scheduling/calendar.py::render_on_calendar` flattens them
   into the systemd `OnCalendar=` string shown in messages today. A
   human-readable schedule can be built directly from those fields,
   never by re-parsing the rendered string.

A clarifying question was resolved before scoping device capture: does
template-tag resolution query the full tag membership (like
`aws_prefix_update` resolves its cloud routers), or something narrower?
Confirmed via `cc_client.py`: `resolve_target_device()` calls the same
`GET /tag/{tagId}/member` mechanism, gets the full device list for the
tag, filters to `reachabilityStatus == "Reachable"`, then raises
`TargetResolutionRejected("multiple_target_devices", ...)` if more than
one online device survives. A job that successfully arms is therefore
*guaranteed* to resolve to exactly one device already — there was never
a "list of devices" being silently narrowed to one without the caller's
knowledge; a tag with 2+ online devices simply cannot arm at all.

## Decision

1. **`list-jobs` is active-only by default; `--all` opts back in.**
   `helper/dispatch.py::_handle_list_jobs` now skips any job whose
   `store.job_status(...)` isn't `"active"` unless the caller passes
   `{"all": true}`. `helper/cli.py` and `netauto_bridge/translate.py`
   both gained their own `list-jobs [--all]` handling (previously a bare
   no-args verb in both). `netauto`'s own `catalyst_job list-jobs` Typer
   command gained a matching `--all` option; its internal `_fetch_jobs`
   (used by `stop`'s own interactive/validation path) always requests
   `all=true` regardless, since `stop`'s own `_resolve_target_jobs`
   already filters to `status == "active"` for the picker itself, but
   its explicit `--job-id` validation needs the FULL list to still
   report an already-stopped job by name as "known" rather than
   "unknown" — unchanged wording from before this ADR. Full history
   stays in `audit_log.jsonl` unconditionally either way.
2. **`resolve_target_device()` returns a `ResolvedTarget` (device +
   template name), not just the device.** `cc_client.py` gained
   `class ResolvedTarget(NamedTuple): device: Dict[str, Any];
   template_name: str` — reusing the template-detail GET's own `name`
   field already in hand, rather than a second API call. `deploy()`'s
   call site and the `CatalystCenterClient` Protocol were updated to
   match.
3. **`JobRequest` gains two new optional, display-only fields:
   `resolved_device`, `template_name`.** Populated once, at `arm` time,
   via `request.model_copy(update={...})` immediately after
   `resolve_target_device()` succeeds — *before* `store.create_job(...)`
   persists the job — so every downstream read (the stored job file, the
   `armed` audit event, every later `stop`/`fire`/sweep action against
   that same job) reuses this one arm-time snapshot. **Never re-resolved
   or read back to decide which device to act against** — `fire` still
   always re-resolves live against Catalyst Center at fire time
   (ADR-0011's own freshness guarantee is unchanged); these two fields
   are for messages only. Optional, so a job armed before this ADR still
   loads.
4. **A new `describe_recurrence()` in `scheduling/calendar.py`** builds
   `"daily at 14:00 America/New_York"` / `"weekly on Mon, Wed at ..."` /
   `"monthly on day 15 at ..."` directly from `Recurrence`'s own
   structured fields — never by parsing `render_on_calendar()`'s output.
   Computed once at `arm` time and passed into the armed Webex alert and
   `list-jobs`' own output as `schedule`; `on_calendar` (the raw systemd
   string) stays in `list-jobs`' output unchanged, for anyone who needs
   the literal unit expression.
5. **Every Webex message is rewritten to automation-design doc 17's
   headline+bullets shape**, carrying template name alongside template
   id (`` `VLAN Prune v3` (`vlan-prune-v3`) ``, falling back to the bare
   id for a pre-ADR job with no name captured) and the resolved device,
   where known, per doc 17 §17.3.1's own worked examples.
   `helper/webex_notify.py`'s `send_armed_alert`/`send_stopped_alert`/
   `send_fire_outcome_alert`/`send_missed_job_alert` all gained the new
   kwargs; syslog needed no wire-format change at all (doc 13's envelope
   is untouched) — `append_event`'s existing `**extra: Any` passthrough
   means the same new fields on every audit-event call site
   (`jobstore/store.py`, `helper/dispatch.py`) automatically enrich the
   forwarded syslog MSG too.
6. **ADR-0011's one-device-per-template rule stays exactly as-is.** This
   ADR surfaces the single device `resolve_target_device()` already
   guarantees exists; it does not open up multi-device execution. Per
   the tool owner's own explicit scoping decision: *"Keep one device per
   template for now but we have to verify if there are special cases
   that have more than one and we might need to add it as a next tagged
   release."* Tracked as a ROADMAP verification item (production tag
   audit), not designed or built here.

## Alternatives considered

- **A second Catalyst Center call to fetch the template name separately**
  — rejected; the template-detail GET `resolve_target_device()` already
  makes (to read `tags`) returns `name` in the same response. A second
  call would be a redundant round-trip for data already in hand.
- **Re-parsing the rendered `OnCalendar=` string for a human-readable
  schedule** — rejected; `Recurrence`'s own structured fields
  (`frequency`/`weekdays`/`day_of_month`/`time`/`timezone`) are available
  before rendering and are the actual source of truth: parsing the
  rendered string would be deriving a fact from its own derived form.
- **Relaxing ADR-0011 to resolve/act against multiple devices per
  template** — rejected for this release; explicitly deferred per the
  tool owner's own decision above, pending a production tag-membership
  audit.
- **A fleet-wide ADR only, no new automation-design doc** — rejected;
  confirmed with the tool owner via `AskUserQuestion` that message
  *content*/*format* deserved its own standalone doc (doc 17) mirroring
  doc 13's shape, referenced from doc 11, with its own skeleton template
  — not folded into an ADR's prose alone, the same reasoning doc
  06/11/13 already apply to every other fleet-wide building block.

## Consequences

- `helper/cc_client.py` gains `ResolvedTarget`; `deploy()` and the
  `CatalystCenterClient` Protocol updated to match.
- `schema/models.py`/`schema/schema.json` gain `resolved_device`,
  `template_name` (both optional, display-only, no new validator beyond
  the existing `extra="forbid"` shape check).
- `scheduling/calendar.py` gains `describe_recurrence()`.
- `helper/dispatch.py`: `_handle_arm` captures and persists both new
  fields and the human schedule; `_handle_stop`, `_handle_fire` (all
  eight audit/Webex call sites), `_handle_list_jobs`, and
  `_sweep_one_job` all carry them through from the already-loaded job,
  with no new Catalyst Center calls anywhere outside `arm`/`fire`'s own
  existing ones.
- `helper/webex_notify.py`: every `send_*_alert` function's signature
  and message body changed to the doc 17 shape.
- `helper/cli.py`, `netauto_bridge/translate.py`: `list-jobs` gained its
  own `[--all]` handling, no longer a bare no-args verb.
- `netauto`'s own `src/netauto/cli.py` needs its own release for the
  `--all` flag and `_format_job_label`'s display update — tracked there,
  not part of this repo's release.
- README's Inputs table and Webex/syslog/list-jobs sections, and
  `docs/ROADMAP.md`, need updating — build-time deliverables, not
  drafted by this ADR (see ROADMAP's own dated entry for the production
  multi-device-tag verification follow-up).
- Real-host-unverified: whether any real Catalyst Center tag resolves to
  more than one online device today — the question the ROADMAP
  verification item exists to answer before any future release
  considers relaxing ADR-0011.
