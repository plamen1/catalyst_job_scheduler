"""The unprivileged bridge between `netauto` and the root-mediated
helper (`helper/`) - M6, `netauto`'s own wiring for this tool.

Runs as `netauto-svc` (the identity `netauto`'s existing sudo-mediated
wrapper already lands an operator's call at - see netauto's own
`docs/adr/0001-python-helper-domain-kind.md` for the `kind=
"python_helper"` domain this is the `entry_point` for). This package
owns NOTHING privileged itself - no credential, no systemd-creds, no
direct Catalyst Center call. Its only job is reshaping `netauto.
dispatch.build_command()`'s one uniform call shape
(`<entry_point> <action> --env <name> --request '<json>'`) into
whatever shape `helper/cli.py`'s own verb-specific argv parser actually
expects, then re-escalating via `sudo` into that root-owned program -
exactly the second hop ADR-0006 item 4 describes ("netauto's human-
invoked CLI needs this secret for creation-time lookups, an
interactive, sudo'd call path").

- `translate.py`: pure argv/JSON reshaping - testable with no
  subprocess/sudo involved.
- `cli.py`: the real `sudo <helper> ...` subprocess call - real I/O,
  unverified against a real host like everything else that shells out
  in this project.
"""
