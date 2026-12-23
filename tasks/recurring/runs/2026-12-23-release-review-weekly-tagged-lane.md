# Release Review Weekly Tagged Lane: 2026-12-23

Template: `tasks/recurring/templates/release-review-weekly-tagged-lane.md`
Outcome: `cut`
Candidate version: `0.0.12.0`
Git tag: `0.0.12.0`
Release notes: `docs/releases/0.0.12.0.md`

## Trigger and scope

The `main` candidate starts at `8e02e957`. Release tripwire: DUE (21 closed
tasks >= 20; 59 commits including 25 `feat`/`fix` since `0.0.11.0` on
2026-12-22). The design-debt gate is ready (`319.59` vs target `<= 333.14`,
7.33% reduction >= 3.4%).

The minor version advances within epoch 0 because this slice adds compatible
operator capabilities in the editor, model routes, and staged call views.

## Review

- Reviewed the release process, checks, vision, roadmap, capability reference,
  workboard, closure notes and feature/fix inventory. The vision and roadmap
  retain their strategic direction. The workboard records the release focus.
- Generated the raw draft with
  `uv run python scripts/draft_release_notes.py --version 0.0.12.0`.
  Distilled the release notes from that draft, covering all 21 closures,
  including 11 without closure-time release notes, and shipped features/fixes.
- Aligned README and capabilities with the bundled Neovim launcher, outline
  navigation, staged presentation flipping and streaming marker recovery.
- No known unresolved regression in the checked candidate. The separate default
  line's later streaming-performance commits are outside this review window.
  Cross-route plaintext reasoning transfer remains an open task.

## Verification

- Full `./scripts/check.sh` passed on macOS (Python 3.12.13) in an isolated
  candidate workspace with the real `main` Git history available to release
  checks. 5,716 passed, 47 skipped, 100.00% statement coverage (37,726 statements,
  zero missed); 17/17 acceptance tests; timing ratchet, Ruff, mypy (241 source
  files), workboard invariants and design-metric ratchet (522 grandfathered
  entries, debt 319.59). Hosted checks for this exact candidate are pending.
- `uv run python scripts/check_metrics.py --release-gate` passed against
  `0.0.11.0` (debt `319.59`; 7.33% reduction, required >= 3.4%).
- An actual `toas outline` CLI trial and independent headless Vim and Neovim
  sessions displayed the same folded `Review deployment [bravo–charlie]` outline
  with separate child items, including an intention tail inside an inert native
  prose fence. Selecting `Verify release [charlie]` in each editor jumped to
  the exact authored assistant header on line 10. The supplied transcript's
  SHA-256 was unchanged.

## Publication

The reviewed gate is green. The release tag is `0.0.12.0`; after tagging,
validate the artifacts with
`uv run python scripts/validate_release.py --version 0.0.12.0 --require-tag --require-review-record --require-package-version-match`
and the complete release history with `uv run python scripts/validate_release.py --all`.
The release is a local tagged checkpoint with notes and a review record.
