# Exclude `archive/*` Tags from Release Checks and Fix Windows `shell_grants` Coverage

Status: CLOSED
Date: 2026-12-24
Parent: `260627-release-process-and-weekly-release-lane`
Keywords: release, ci, tags, archive, windows, coverage

## Problem

Pushing `main` (`ea130ed0`) to GitHub surfaced two CI failures:

1. **Both `ubuntu-24.04` and `windows-2022`** failed `tests/test_release_helpers.py::test_validate_all_releases_passes_on_real_repo` because non-release `archive/*` tags (`archive/push-mlpszprtmspr`, `archive/push-wkwwxunomlmk`) were treated as release tags by `scripts/validate_release.py`, `scripts/release_tripwire.py`, `scripts/draft_release_notes.py`, and `scripts/check_metrics.py`. Because their `creatordate` was newer than `0.0.12.0`, `release_tripwire.py`, `draft_release_notes.py`, and `check_metrics.py` also resolved the wrong latest release tag.
2. **`windows-2022`** missed 1 statement (`src/toas/shell_grants.py:25`, `_is_windows_path_token`) because its sole caller at line 357 short-circuited on `if _WINDOWS or _is_windows_path_token(...)`, leaving the helper unreachable on `win32` and dropping coverage to 99%.

## Changes

- Added `NON_RELEASE_TAG_PREFIXES = ("archive/",)`, `is_non_release_tag()`, and `list_release_tags()` in `scripts/validate_release.py` and excluded `archive/*` tags from release discovery, validation, and default-tag lookup while still flagging malformed release tags like `v0.0.2.0`.
- Excluded `archive/*` tags from latest-tag lookups in `scripts/release_tripwire.py`, `scripts/draft_release_notes.py`, and `scripts/check_metrics.py`.
- Documented the `archive/*` non-release tag cut-out in `docs/release-process.md`.
- Added regression coverage in `tests/test_release_helpers.py` for `archive/*` tags newer than the latest release tag.
- Removed the dead-on-Windows `_is_windows_path_token` helper in `src/toas/shell_grants.py` and inlined the drive/UNC check at its sole call site so `win32` reaches 100% statement coverage.

## Verification

- `uv run pytest tests/test_release_helpers.py tests/test_shell_grants.py --no-cov -q`
- `uv run python scripts/release_tripwire.py`
- `uv run python scripts/validate_release.py --all`
- `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh`

## Release Note

Excluded non-release `archive/*` git tags from release validation, tripwire, release-note drafting, and metrics burn-down checks, and removed a `win32`-unreachable helper in `shell_grants.py` to restore 100% Windows CI coverage.
