# Release Review Weekly Tagged Lane: 2026-12-23

Template: `tasks/recurring/templates/release-review-weekly-tagged-lane.md`
Outcome: `cut`
Candidate version: `0.0.12.0`
Git tag: `0.0.12.0`
Release notes: `docs/releases/0.0.12.0.md`

## Trigger and scope

Reconciled primary candidate combining `main*` (`8e02e957` + `48bf05ce` doc
alignment) and `default@` (`cd627103`, Vim streaming performance and VimR
support), plus closing `261223-linux-xtrace-shell-runtime`. Release tripwire:
DUE (24 closed tasks >= 20; 25 `feat`/`fix` commits since `0.0.11.0` on
2026-12-22). The design-debt gate is ready (`319.59` vs target `<= 333.14`,
7.33% reduction >= 3.4%).

The minor version advances within epoch 0 because this slice adds compatible
operator capabilities in the editor, model routes, and staged call views.

## Review

- Reviewed the release process, checks, vision, roadmap, capability reference,
  workboard, closure notes, and feature/fix inventory. The vision and roadmap
  retain their strategic direction. The workboard rotates `### Current focus`
  to record the `0.0.12.0` release cut and remaining open queue.
- Generated the raw draft with
  `uv run python scripts/draft_release_notes.py --version 0.0.12.0` and
  distilled `docs/releases/0.0.12.0.md`, covering all 24 closures (including
  closures without `## Release Note` sections) and shipped `feat`/`fix`/`perf`
  work across the reconciled line.
- Aligned `README.md` and `docs/capabilities.md` with the bundled Neovim and
  VimR launchers (`toas new --edit` / `toas edit`), `:ToasOutline` / `toas
  outline`, `:ToasFlipView`, and `:ToasRecover`.
- Closed `261223-linux-xtrace-shell-runtime` as already implemented and
  verified on Ubuntu (`abc877b9`, merged via `d1ef250c`).
- No known unresolved regression in the candidate state. Cross-route plaintext
  reasoning transfer and Windows path normalization in `/shell add` /
  `/workspace add` remain open tasks.

## Verification

- Full `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh`
  passed on macOS (Python 3.12.13) on the tagged candidate: 5,761 passed,
  9 skipped, 100.00% statement coverage (37,733 statements, zero missed),
  17/17 acceptance tests, timing ratchet, Ruff, mypy (241 source files),
  workboard invariants, and design-metric ratchet (522 grandfathered entries,
  debt `319.59`). Hosted CI checks for this exact candidate are pending.
- `uv run python scripts/check_metrics.py --release-gate` passed against
  `0.0.11.0` (debt `319.59`; 7.33% reduction, required >= 3.4%).
- End-to-end CLI/editor trials verified `uv run toas outline --turns`,
  `TOAS_EDITOR="echo" uv run toas edit`, and `vimr` launch flag injection
  (`--nvim --cur-env --cmd ...`) via `cli_session_files.run_new`.
- `uv run python scripts/validate_release.py --version 0.0.12.0 --require-tag --require-review-record --require-package-version-match`
  and `uv run python scripts/validate_release.py --all` passed after tagging.

## Publication

The reviewed gate is green. The release tag is `0.0.12.0`; after tagging,
validate the artifacts with
`uv run python scripts/validate_release.py --version 0.0.12.0 --require-tag --require-review-record --require-package-version-match`
and the complete release history with `uv run python scripts/validate_release.py --all`.
The release is a local tagged checkpoint with notes and a review record.
