# Release Review Weekly Tagged Lane: 2026-12-26

Template: `tasks/recurring/templates/release-review-weekly-tagged-lane.md`
Outcome: `cut`
Candidate version: `0.0.14.0`
Git tag: `0.0.14.0`
Release notes: `docs/releases/0.0.14.0.md`

## Trigger and scope

The twentieth closure triggered review at `ac1f4bdc`, with 54 commits
and 20 features or fixes since `0.0.13.0`. Parallel editing, explicit
recovery, transcript-driven native results and output protection warrant
a minor release within epoch 0.

Reviewed `uv run python scripts/draft_release_notes.py --version 0.0.14.0`
against the changes and all closures, including the extension and rollover
work. The vision and roadmap still fit. The workboard tracks the distinct
question of cross-process visibility. The standalone board reads the local
process's run table. The editor's board showed active then ready while a
separate CLI reported zero throughout. The capabilities guide now spells
out that boundary.

## Verification

- macOS, Python 3.12.13, eight workers, `./scripts/check.sh` on the code
  candidate with the follow-on task. The remaining changes are documentation,
  workboard and release records. 5,992 passed, 9 skipped, 40,961 statements at 100%
  coverage. Acceptance 18 passed, 1 skipped. Timing, Ruff, formatting,
  mypy, workboard and metrics passed. VS Code extension tests passed.
- `uv run python scripts/check_metrics.py --release-gate` passed against
  `0.0.13.0`, debt 259.76 vs 277.51 maximum.
- Inspected real stdio LSP with a delayed loopback model. Identical replies
  on separate surfaces retained distinct reasoning. A prompt edit left the
  recorded answer available for inspection after reopening. Ambiguous matches
  offered recovery commands. The next step used the edited transcript.
  See the [task](../../closed/261226-inspect-edited-run-provenance.md).
- Hosted CI, native Windows, MSYS, Linux and the GUI extension remain
  unverified for this tag.

The release commit adds the reviewed notes and this record. Validate the
tag, package and review with
`uv run python scripts/validate_release.py --version 0.0.14.0 --require-tag --require-review-record --require-package-version-match`
and the history with `uv run python scripts/validate_release.py --all`.
