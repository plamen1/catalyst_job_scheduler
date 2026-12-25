# Pipeline: refresh-registry (ADR-0009)

## What it does

Daily, `catalyst-job-registry-refresh.timer` runs `_handle_refresh_registry`
as **root** (no `sudo` needed — it's already root). Fetches the
current Catalyst Center instance list from NetBox
(`role: 'net-catalyst-center'` in `query_filters`, via
`ansible-inventory`) and overwrites `config/catalyst_centers.json` with
it.

## Execution flow

![Pipeline: refresh-registry - fetch, diff, overwrite, adopt-and-notify](../images/refresh-registry-pipeline-flow.png)

*Source: [`docs/diagrams/generate_diagrams.py`](../diagrams/generate_diagrams.py) (function `draw_refresh_registry_pipeline`).*

### Fetch

`netbox_registry.fetch_registry_from_netbox()` — the real, committed
`inventories/production/netbox_catalyst_centers.yml` is consumed
as-is, not re-derived (verified for real 2026-12-23, see
[`docs/findings/netbox-registry-refresh.md`](../findings/netbox-registry-refresh.md)).

### Fail loud, write nothing

On any `NetboxRefreshError`, this verb writes **nothing** — the
existing, already-working registry file is left untouched. There is no
partial-write risk here.

### Diff, then overwrite

Computes `added`/`removed`/`changed` (base_url) keys against the
in-memory registry this invocation started with, then overwrites
`config/catalyst_centers.json` wholesale with the fetched result.

**"Adopt-and-notify," not "hold-until-accepted"** — a changed
`base_url` for an already-known key is applied **immediately**. The
returned summary (`added`/`removed`/`changed`/`total`) is today's only
"notice" of a registry change; there is no Webex/audit forwarding for
this verb's own summary yet (tracked in `docs/ROADMAP.md`).

## What this does NOT do

- No Webex or audit-log entry for the refresh itself — only the
  returned JSON summary, read by whoever (or whatever) invoked this
  verb directly.
- No "hold for operator acceptance" step — any change found in NetBox
  takes effect on this same run.
