# Findings: `helper/cc_client.py`'s `preview()`

Real-run bugs and build notes for the `preview` Catalyst Center call -
not design decisions (ADR-0013 already covers the `params` shape
itself; this is a bug in which calls actually sent them), per
automation-design doc 06 §6.3.

## `preview` never sent `params` at all (2026-12-23)

Real gap, found via `netauto`'s new interactive template picker
(`tshoot/log_output.txt`): the first real `preview` call against a
live instance came back with

```
{"templateId": "...", "cliPreview": "int gi1/0/43\ndescription \"[NETAUTO: VLAN_CHANGE TMPL: BY: AT:]\" \n", "deviceId": null, "validationErrors": [{"type": "DATA_MISSING", "message": "Mandatory param missing automation_vm"}, {"type": "DATA_MISSING", "message": "Mandatory param missing template"}, {"type": "DATA_MISSING", "message": "Mandatory param missing username"}]}
```

Root cause: ADR-0013 already established that every template on this
project expects 4 real Catalyst Center template variables
(`automation_vm`/`template`/`username`/`time`), rendered into the
device's own running-config as an audit trail - `deploy()` already
built and sent this `params` dict correctly (confirmed against a live
deploy 2026-12-09). `preview()` never did - its own PUT body was just
`{"templateId": template_id}`, so Catalyst Center rendered the
template with all 4 fields empty and rejected it with the
`DATA_MISSING` errors above. The rendered `cliPreview` itself still
came back (Catalyst Center renders best-effort even with validation
errors), which is why this was easy to miss without reading
`validationErrors` closely.

Fixed same day: extracted `deploy()`'s own param-building logic
(GET the template for its name, decrypt the instance credential for
`username`, compute `time` from the host's local zone) into a shared
`_resolve_template_params()`, called by both `preview()` and
`deploy()` now. `preview()` does NOT also call
`resolve_target_device()` the way `deploy()` does - deliberately:
`preview` is the tool meant to catch a template/device setup problem
*before* arming, so it can't itself depend on that resolution already
succeeding (confirmed by a dedicated test, and by the real log: the
device didn't need to resolve at all for `cliPreview` to render
correctly with `deviceId: null`).

**Also resolves a related, pre-existing ROADMAP T1 uncertainty**: the
code's own comment said deviceId-less preview was "unverified against
a real instance." It's now verified - the real response above rendered
real CLI content with no `deviceId` sent and Catalyst Center's own
response showing `"deviceId": null`.

**Confirmed fixed on the real host, 2026-12-24**: `v0.1.10` deployed
(`tshoot/log_output.txt`, symlink switched 03:10), then the exact same
template (`TEST_VLAN_CHANGE` / `1eb3d00f-...`) previewed again through
the same `netauto catalyst_job preview` picker:

```
{"templateId": "1eb3d00f-ad7c-4c8a-b2d9-34914c3c28a6", "cliPreview": "int gi1/0/43\ndescription \"[NETAUTO:asbcolnai01 VLAN_CHANGE TMPL:TEST_VLAN_CHANGE BY:netauto-svc AT:Dec 24 2026 03:11 EST]\" \n", "deviceId": null, "validationErrors": []}
```

All 4 params (`automation_vm`/`template`/`username`/`time`) are now
populated in the rendered CLI comment and `validationErrors` is empty.
Same host, same template, run minutes apart - the only variable that
changed was the `v0.1.10` deploy.
