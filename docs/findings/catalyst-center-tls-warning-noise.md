# Findings: repeated TLS-disabled warning noise

Not a design decision (ADR-0008 already covers `verify: false` itself
and the requirement to flag it loudly) - this is about how noisy that
flagging actually is in practice, per automation-design doc 06 §6.3.

## urllib3's own warning drowned out useful output (2026-12-24)

Real-usage finding, via `netauto`'s new per-template summary line
(`tshoot/log_output.txt`): once `preview`'s missing-params bug (see
[catalyst-center-preview-params.md](catalyst-center-preview-params.md))
was fixed and confirmed on the real host, the tool owner reported the
fix's own confirming output was hard to actually see - "it gets
smothered after the TLS errors."

Root cause: `helper/cc_client.py`'s own `_verify_param()` already
prints one deliberate, clear line to stderr every time `verify` is
`False` (ADR-0008's "loudly flagged, not silent" requirement). But a
single `preview` call makes 2-3 separate HTTP requests under the hood
(mint a token, GET the template for its name, the verb's own
PUT/GET) - `requests`'s own `verify=False` plumbing makes `urllib3`
raise its own `InsecureRequestWarning` independently on *every one* of
them, each printed as a 2-line traceback-style block. One `preview`
call therefore produced up to 7 lines of warning noise (1 deliberate +
up to 3 x 2 duplicate) between the operator-relevant lines (the
template picker's own summary line, then the actual `cliPreview`
result) - visually burying both.

Fixed: `_verify_param()` now also calls
`urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)`
the same moment it prints its own warning. Safe specifically because
that one print already satisfies the loud-flagging requirement on
every call where `verify` is `False` - urllib3's copy carried no
information ours didn't, just duplicated it per HTTP call. `urllib3`
added to `requirements.txt` explicitly (was already present
transitively via `requests`, now imported directly too).
