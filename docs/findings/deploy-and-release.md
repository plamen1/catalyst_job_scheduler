# Findings: `scripts/deploy.sh` and release/shared-state handling

Real-run bugs and build notes for `scripts/deploy.sh`'s own
tag-pinned-release mechanism — not design decisions (no alternative
was weighed for this one), per automation-design doc 06 §6.3. See
`aws_prefix_update`'s own `docs/findings/deploy-and-release.md` for
the sibling precedent this follows.

## `config/catalyst_centers.json` was never added to `SHARED_PATHS` (2026-12-23)

Real gap, found immediately after fixing the missing-`pytz` bug (see
[netbox-registry-refresh.md](netbox-registry-refresh.md)) — once
`refresh-registry` could actually populate `config/catalyst_centers.json`
for real, the very next `deploy.sh v0.1.7` run (needed to ship an
unrelated credentials fix) **wiped it straight back to the empty `{}`
git places there by default**. `netauto catalyst_job
list-catalyst-centers` went from showing both real instances back to
`{"catalyst_centers": []}` immediately after that redeploy.

Root cause: `deploy.sh`'s `SHARED_PATHS="var"` only ever covered
`var/` (jobs/claims/audit log) - exactly the same class of
runtime-generated state as `config/catalyst_centers.json`
(written by `refresh-registry`, ADR-0009), but nobody had added it to
that mechanism when ADR-0009 built `refresh-registry` out. Every
`deploy.sh` run clones a brand-new release directory from git, so
anything not pulled into the shared, persistent `shared/$REPO_NAME/`
tree gets git's own tracked copy instead — the committed placeholder,
in this case. Same "copy taken at deploy time goes stale, and pruning
an old release deletes it outright" failure mode `deploy.sh`'s own
header comment already describes for `var/`, just never extended to
cover this second real piece of runtime state.

Fixed same day: added a second, file-aware mechanism
(`SHARED_FILES="config/catalyst_centers.json"`, with its own
seed-once-then-symlink loop mirroring `SHARED_PATHS`'s, since a plain
file can't pass that loop's own `-d`/`ls -A` directory checks or
survive an `mkdir -p` on its own path).

**Second gap, caught before any real deploy, not after:** the first
cut of this fix did *not* extend the ownership/ACL loops
(`chown -R "$SVC_USER"`, the two `setfacl -R` passes for
`$OPERATOR_GROUP`/`netauto-svc`) to the new `config/` directory — they
still only iterated `$SHARED_PATHS`. That would have been a real,
deploy-blocking regression: the script's own *unconditional*
`find "$SHARED_DIR" -mindepth 1 -maxdepth 1 -type d -exec chmod 2750`
pass strips "other" access from every top-level `shared/` directory
regardless, `config/` included, so without an explicit ACL grant
`config/` would have ended up `root:root 2750` with no entry for
`netauto-svc` at all — `list-catalyst-centers`/`arm`/`status` would
have hard-failed with Permission Denied the first time anyone actually
used `v0.1.8`, since the directory's own missing "other" execute bit
blocks traversal before the file's own `0644` mode is ever checked.
Fixed by having each `SHARED_FILES` entry's parent directory go
through the exact same `chown -R`/`setfacl -R` treatment a
`SHARED_PATHS` entry already gets (`SHARED_FILE_DIRS`, derived from
`dirname` on each `SHARED_FILES` entry) — not a special case, so this
holds for any future file added to `SHARED_FILES` too.

Not yet verified against a real redeploy with this fix in place
(the bug was found and fixed the same session it was discovered;
the next real `deploy.sh` run on the automation VM will be the first
real confirmation that `config/catalyst_centers.json` actually
survives it, and that `netauto-svc` can still read it afterward).
