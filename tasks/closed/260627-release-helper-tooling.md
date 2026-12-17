Filed as: 260627-release-helper-tooling
FKA:
AKA: release scripts; release helper scripts; release automation helpers; release note scaffolding
Legacy index:

keywords: tooling, governance, inception, release, automation, cadence, docs

Related: `260627-release-process-and-weekly-release-lane`; `260628-project-checks-and-ci-posture`

# Release Helper Tooling

## Current Reality

TOAS now has a documented release process, release-review cadence, versioning
policy, and release-notes home.

That policy is durable enough to run manually, but the repetitive mechanics are
still easy to do inconsistently:

- scaffolding release notes
- scaffolding recurring release-review run records
- collecting the likely release slice since the last release tag
- validating that the release version, git tag, and note filename all match

## Desired Reality

TOAS should have a small set of helper scripts that make the release process
easy to execute consistently without hiding the release policy behind opaque
automation.

The goal is operator-assisting tooling, not a one-command black box release
pipeline.

## Scope

- identify the highest-value release helper scripts
- define where they should live and how they should be invoked
- prefer scaffolding/validation/reporting helpers over publish-time complexity
- keep helper outputs aligned with `docs/release-process.md`,
  `docs/releases/`, and `tasks/recurring/runs/`

## Non-Goals

- package publication or distribution automation
- CI workflow design (owned by `260628-project-checks-and-ci-posture`; the
  release-gate check spine these helpers report against is defined there)
- artifact signing or release hosting
- replacing the recurring release-review record with generated hidden state

## Known Facts

- `docs/release-process.md` defines the current release policy
- `docs/releases/README.md` defines the release-notes filename convention
- recurring maintenance records live under `tasks/recurring/runs/`
- the current policy makes the git tag exactly equal to the release version
  string

## Candidate Helpers

- release-note scaffold helper
- recurring release-review run scaffold helper
- release-candidate summary helper
- release tag/version/notes consistency checker

## Risks

- building too much automation before the manual release lane is proven once
- coupling helper behavior too tightly to details that may still evolve
- hiding important release judgments behind generated defaults

## Exit Evidence

- one focused helper-tooling task exists as the home for release ergonomics
- the task preserves the boundary between release policy and helper mechanics
- the task is ready to split into implementation slices once the first manual
  release-review run exposes the sharp edges

## Progress (2026-12-17)

Implemented the remaining bounded release-helper slice under `scripts/` aligned
with `docs/release-process.md`, `docs/releases/README.md`, and
`tasks/recurring/templates/release-review-weekly-tagged-lane.md`:

- `scripts/validate_release.py`: validates release version syntax
  (`EPOCH.MAJOR.MINOR.PATCH[-rN]`, no `v` prefix), `pyproject.toml`
  `[project].version` (reported and treated as independent of release tags by
  default; enforced with `--require-package-version-match`), exact git tag
  presence (and rejects `v<version>` aliases), `docs/releases/<version>.md`
  filename/H1/`Release date:`/body, and `tasks/recurring/runs/` review-record
  consistency. Supports single-release, `--all`, and `--json` modes.
- `scripts/scaffold_release_review.py`: scaffolds dated recurring
  release-review run records (`tasks/recurring/runs/YYYY-MM-DD-release-review-weekly-tagged-lane.md`)
  for `cut`, `deferred`, and `skipped` outcomes, composing with
  `scripts/release_tripwire.py` for factual slice counts and debt-gate state
  while keeping operator judgments explicit. Defaults to stdout dry-run and
  writes LF-only files with `--write` (refusing overwrite without `--force`).
- `scripts/release_tripwire.py`: added an optional `repo_root` parameter to
  `evaluate_tripwire()` (backward-compatible default `REPO_ROOT`) so release
  helpers and tests can compose with it against isolated repositories.
- `tests/test_release_helpers.py`: 21 unit and CLI tests covering version
  validation, artifact mismatch detection, strict package-version matching,
  `--all` / `--json` modes, review-record scaffolding (`cut`/`deferred`/overwrite
  guards/LF output), round-trip scaffold-to-validator consistency, and real-repo
  `validate_all_releases()`.

### Verification Evidence

- `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost uv run pytest tests/test_release_helpers.py -q --no-cov`: 21 passed.
- `uv run ruff check src tests scripts`: all checks passed.
- `uv run mypy`: no issues in 208 source files.
- `uv run python scripts/check_metrics.py`: passed (650 grandfathered entries, debt 459.72).
- End-to-end live-repo inspection:
  - `uv run python scripts/validate_release.py` passed for latest tag `0.0.7.0`.
  - `uv run python scripts/validate_release.py --all` passed across all 8 tagged releases (`0.0.0.0`..`0.0.7.0`).
  - `uv run python scripts/validate_release.py --version 0.0.7.0 --require-package-version-match` exited `1` reporting `pyproject.toml` `0.1.0` vs `0.0.7.0`.
  - `uv run python scripts/scaffold_release_review.py --version 0.0.8.0` and `--outcome deferred` produced clean, template-aligned Markdown on stdout.

## Release Note

Added transparent release-helper scripts (`scripts/validate_release.py` and `scripts/scaffold_release_review.py`) to validate release version/tag/notes/review-record consistency and scaffold recurring release-review run records.
