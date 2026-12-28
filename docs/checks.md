# TOAS Check Posture

Status: CURRENT
Normative Scope: routine verification, CI posture, check tiers
Task Link: `260628-project-checks-and-ci-posture`; `261021-cross-platform-github-ci`

## Purpose

This document is the canonical home for TOAS routine verification.

TOAS uses both an operator-run local check spine (`scripts/check.sh`) and
automated cross-platform GitHub Actions CI (`.github/workflows/ci.yml` for
Ubuntu/Windows and `.github/workflows/ci-macos.yml` for macOS, sharing
`.github/workflows/_checks.yml`). In
release-process language, "green CI" means the routine check set below has
passed for the candidate state.

## Spine Decision

The current gated spine is:

- local entrypoint: `scripts/check.sh`
- portable runner: `uv`
- local wrapper: `./.codex-local/bin/uvt` (developer-machine only)
- hosted CI: `.github/workflows/ci.yml` (Ubuntu and Windows) and
  `.github/workflows/ci-macos.yml` (macOS), sharing `.github/workflows/_checks.yml`

The check script uses portable `uv` directly so it can run in Codex Cloud and
CI runners. The local wrapper remains available for contributors whose machine
has the declutter-managed environment it expects.

## Routine Check Set

Run the routine check set before release tags and after changes that touch
shared runtime, CLI, graph, projection, or test-harness behavior:

```bash
scripts/check.sh
```

The routine set is gated:

- `uv run pytest`
- `uv run pytest tests/acceptance -m acceptance --no-cov -q`
- `uv run ruff check src tests`
- `uv run mypy`

The default pytest run excludes acceptance and vim experiment tests through
`pyproject.toml` addopts, and enforces full package coverage with
`--cov-fail-under=100` and `--cov-max-missing-files=0`.

The acceptance command is replay-only by default, deterministic, and does not
require a live model backend.

## On-Demand Checks

Use `-n 12` during iteration to speed up the main pytest suite (~18s total across all four stages vs ~62s serial; keep `scripts/check.sh` as the gated spine):

```bash
uv run pytest -n 12 -q
uv run pytest tests/acceptance -m acceptance --no-cov -q
uv run ruff check src tests
uv run mypy
```

Under `-n 12`, `tests/vim/test_vim_terminal.py` emits `os.forkpty()` multi-threaded
`DeprecationWarning`s; if it ever flakes, pass `--ignore=tests/vim` to `-n 12`
and run `tests/vim` serially.

Use targeted coverage while developing narrow refactor slices:

```bash
uv run python scripts/targeted_coverage.py \
  --cov toas.runtime.local_request_handler_edges \
  --fail-under 100 \
  --max-missing-files 0 \
  -- tests/test_runtime_local_request_handler_edges.py -q
```

Use live or hybrid acceptance runs only when changing live-generation behavior
or intentionally refreshing acceptance captures:

```bash
uv run pytest tests/acceptance -m acceptance --no-cov \
  --acceptance-backend-mode=live_only
```

Use the local CI mimic before pushing CI-sensitive changes (packaging,
release helpers, checkout/git assumptions, or lockfile updates) to exercise
the hosted `.github/workflows/ci.yml` sequence inside a fresh shallow clone
with an isolated `HOME`, clean `uv sync --locked` environment, Vader fetch,
and wheel install smoke:

```bash
scripts/ci_mimic.sh                # exact CI parity (shallow clone + tags, serial pytest)
scripts/ci_mimic.sh --include-dirty -j 12   # faster pre-commit check with local edits
scripts/ci_mimic.sh --no-tags      # simulate a shallow checkout without git tags
```

## Hosted CI Posture

Hosted CI is implemented via `.github/workflows/ci.yml` (Ubuntu and Windows)
and `.github/workflows/ci-macos.yml` (macOS), both calling the shared
`.github/workflows/_checks.yml` reusable workflow on pull requests and pushes
to primary/working branches (isolating hosted macOS arm64 runner capacity
timeouts from the primary Linux/Windows workflow):

- **Runners**: the "big three" platforms — `ubuntu-latest`, `windows-latest`, and
  `macos-latest`.
- **Runtime and Caching Strategy**: Node 24-native actions pinned by commit SHA
  (kept current via `.github/dependabot.yml`), Python 3.12 via
  `actions/setup-python`, `astral-sh/setup-uv` with caching, deterministic
  lockfile installation via `uv sync --locked`, prebuilt Jujutsu (`jj`) via
  `taiki-e/install-action`, and native Vim with channel/job support via
  `rhysd/action-setup-vim`.
- **Mirrored Checks**: all four gated routine checks run in discrete steps
  matching `scripts/check.sh` (`uv run pytest` with 100% statement coverage,
  `uv run pytest tests/acceptance -m acceptance --no-cov -q`, `uv run ruff check src tests`,
  and `uv run mypy`).
- **Shell**: executed via `bash` on all platforms (Git Bash on Windows) for
  consistent execution semantics.
- **MSYS Vim**: one Windows-only acceptance smoke starts Git's bundled Vim in
  a login shell and exercises the native TOAS host. The local invocation is
  documented in [Vim verification drivers](../tests/vim/README.md).
