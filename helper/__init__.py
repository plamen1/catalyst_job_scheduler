"""The root-mediated sudo helper (docs/adr/0003, scope grown by
docs/adr/0006): the ONE program, root-owned, that this tool lets touch
anything privileged - systemd-creds decrypt, writing/enabling real
systemd unit files, and (once M4 exists) every live Catalyst Center API
call. Reached two ways, never any other: an operator's `netauto
catalyst_job <verb>` (via netauto-svc, see netauto's own ADR-0001 for
the python_helper domain kind that gets it here) for the creation-time
verbs, and the fire-time systemd service unit's own
`ExecStart=/usr/bin/sudo <helper> fire <job_id>` (as gnoc-service) for
`fire` alone (scheduling/units.py's _SERVICE_UNIT_TEMPLATE). Two
separate sudoers files enforce which caller may reach which verbs - see
docs/ROADMAP.md's M3 entry for the exact lines, not yet installed on a
real host.

- dispatch.py: the fixed verb allowlist and the actual logic per verb -
  pure enough to unit-test with fake directories and a fake Catalyst
  Center client, no real sudo/systemd/HTTP involved.
- cc_client.py: the Catalyst Center client interface this tool's code
  calls through - a real HTTP implementation is M4, not this module;
  NotImplementedCatalystCenterClient raises clearly in the meantime so
  a CC-dependent verb fails loud, never silently.
- credential.py: the sole `systemd-creds decrypt` call site (ADR-0006
  Decision item 4) - wired into cli.py's real bootstrap, not into
  dispatch.py directly, so dispatch's own tests never need to touch it.
- unit_install.py: writes the rendered timer+service unit files
  (scheduling/units.py's templates) to the real systemd unit directory,
  and the systemctl daemon-reload/enable calls around that - the
  file-writing half is unit-tested with tmp_path; the systemctl half is
  real I/O, unverified against a real host, same as netauto's own
  dispatch.run().
- cli.py: the argv/environment boundary - parses sys.argv into
  (verb, args), reads SUDO_USER, builds the real HelperContext, and
  turns a HelperError into a clean nonzero exit instead of a stack
  trace (this runs as root; it must never print more than the verb
  itself decided to return).
"""
