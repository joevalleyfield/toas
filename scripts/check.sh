#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

# Optional site-local pre-flight hook (e.g. declutter / cloud-drive boundary checks)
LOCAL_PRECHECK="${TOAS_LOCAL_PRECHECK:-${DEV_LOCAL_PRECHECK:-$HOME/.config/dev.local/check-pre.sh}}"
if [[ -f "$LOCAL_PRECHECK" ]]; then
    # shellcheck disable=SC1090
    source "$LOCAL_PRECHECK"
fi

# Use the portable runner so this script works in Codex Cloud and other clean
# environments. Local contributors may still invoke .codex-local/bin/uvt
# directly when they need the declutter-managed developer environment.
export COVERAGE_CORE="${COVERAGE_CORE:-sysmon}"
TIMING_REPORT="$(mktemp "${TMPDIR:-/tmp}/toas-pytest-timing.XXXXXX")"
trap 'rm -f "$TIMING_REPORT"' EXIT
PYTEST_WORKERS="${TOAS_PYTEST_WORKERS:-$(uv run python -c 'import os; n = os.cpu_count() or 1; print(min(max(1, n - 2 if n > 4 else n), 12))')}"
if [[ "$PYTEST_WORKERS" -gt 1 ]]; then
    uv run pytest -n "$PYTEST_WORKERS" --dist loadscope --timing-report="$TIMING_REPORT"
else
    uv run pytest --timing-report="$TIMING_REPORT"
fi
uv run python scripts/check_test_timing.py "$TIMING_REPORT"
uv run pytest tests/acceptance -m acceptance --no-cov -q
uv run ruff check src tests
uv run ruff format --check src tests
uv run mypy
uv run python tasks/scripts/sync_workboard.py --check
uv run python scripts/check_metrics.py
