# Release Review Weekly Tagged Lane: 2026-12-25

Template: `tasks/recurring/templates/release-review-weekly-tagged-lane.md`
Outcome: `cut`
Candidate version: `0.0.13.0`
Git tag: `0.0.13.0`
Release notes: `docs/releases/0.0.13.0.md`

## Trigger and scope

The twentieth closure triggered review at `5f961d47` on main, 44 commits
and 16 feature or fix commits since `0.0.12.0`. The new Helix workflow,
independent tool acceptance and opt-in reasoning transfer warrant a minor
release within epoch 0.

Reviewed the projected notes from
`uv run python scripts/draft_release_notes.py --version 0.0.13.0` against
the shipped changes and all 20 closures. The notes combine the Helix
exploration, transport, progress and action work. The README and capabilities
now link to the Helix setup guide. The vision and roadmap still fit the
operator workflow. The workboard retains cross-lane conformance and the
decision about ambiguous repeated attempts under 260803.

The shared step options in `7a93785d` preserve flat callback arguments and
remove circular imports. Release tooling excludes archive tags. CI excludes
temporary push bookmarks and enforces Ruff formatting. No known unresolved
regression in this candidate.

## Verification

- On macOS with Python 3.12.13, `./scripts/check.sh` passed with local
  loopback access and nine workers. 5,890 passed, 9 skipped, 38,961 statements
  at 100% coverage. Acceptance 18 passed, 1 skipped. Timing, Ruff, formatting,
  mypy (255 files), workboard and metrics passed. The initial sandboxed run
  could not bind the test servers. The full run passed twice with local access.
- `uv run python scripts/check_metrics.py --release-gate` passed against
  `0.0.12.0`, debt 287.28 vs 308.73 maximum, a 10.11% reduction.
- Inspected `toas lsp --help` and fresh CLI recovery through YAML, JSON,
  Python toolset and XML. A corrected read promoted the remaining echo
  for the next step in each case. The [Helix trial](../../closed/261224-toas-lsp-frontier-stage-and-surface-progress.md)
  and [Windows path checks](../../closed/261223-windows-paths-in-shell-and-workspace-add.md)
  cover the underlying features. Hosted CI for this tag remains pending.

The checkpoint is local. Validate the exact tag and review record with
`uv run python scripts/validate_release.py --version 0.0.13.0 --require-tag --require-review-record --require-package-version-match`
and the full history with `uv run python scripts/validate_release.py --all`.
