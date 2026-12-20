Filed as: 261218-ci-checkout-tags-and-local-mimic
FKA:
AKA: ci shallow clone tags; local ci mimic; validate_all_releases ci failure
Legacy index:

keywords: ci, tooling, release, verification, testing

Related: `260627-release-process-and-weekly-release-lane`; `261021-cross-platform-github-ci`

# CI Tag Checkout Assumption and Local CI Mimic

Fix the cross-platform GitHub Actions CI failure caused by shallow tagless
checkouts and provide a local CI mimic script that reproduces the hosted
runner environment.

## Problem

`tests/test_release_helpers.py::test_validate_all_releases_passes_on_real_repo`
failed across `ubuntu-24.04`, `macos-15`, and `windows-2022` in GitHub Actions
because `actions/checkout@v4` defaults to `fetch-depth: 1` and
`fetch-tags: false`, while `validate_all_releases(repo_root=REPO_ROOT)`
assumes local git tags are present for every `docs/releases/*.md` file. Local
`scripts/check.sh` passed because developer working copies carry full git tags,
untracked local state, and an already-synced environment.

## Resolution

- Set `fetch-tags: true` on `actions/checkout@v4` in `.github/workflows/ci.yml`
  so hosted CI fetches release tags and enforces real tag consistency.
- Add `require_tag: bool = True` to `scripts/validate_release.py:validate_all_releases`
  and update `test_validate_all_releases_passes_on_real_repo` to relax only the
  tag-presence check on shallow tagless checkouts while reporting per-version
  validation errors on failure.
- Add `scripts/ci_mimic.sh` (documented in `docs/checks.md`) to run the hosted
  `.github/workflows/ci.yml` check sequence inside a fresh shallow clone with
  isolated `HOME`, clean `uv sync --locked`, Vader fetch, and wheel install
  smoke.

## Progress

- 2026-12-18: Updated `.github/workflows/ci.yml`, `scripts/validate_release.py`,
  `tests/test_release_helpers.py`, `scripts/ci_mimic.sh`, and `docs/checks.md`.
- 2026-12-18: Fixed remaining cross-OS CI failures from run `50345128386`:
  - Ubuntu Vim 9.1 `session_rotate_action.vader` (`g:ToasTestInputFn` seam in `vim/plugin/toas.vim`).
  - macOS `streaming_dual_consumer_race.vader` (bounded wait for first 20ms timer tick).
  - Windows CRLF live stream chunks (`shell_streaming.py:_emit_stream_chunk`),
    Windows drive-letter/backslash shell grants (`shell_grants.py`), and
    Windows `NUL` `isatty()` parity (`test_shell_lane_spawn_parity.py`).
  - Locked in improved design-metric ceilings (`scripts/metrics_baseline.json`).
- 2026-12-20: Hosted GitHub Actions CI run `50352977192` on `origin/main` (`a0f97c82`) passed across `check (ubuntu-24.04)`, `check (macos-15)`, and `check (windows-2022)`.

## Release Note

Fixed cross-platform GitHub Actions CI shallow-tag checkouts and platform test/path parity across Ubuntu, macOS, and Windows, and added `scripts/ci_mimic.sh` for local CI reproduction.
