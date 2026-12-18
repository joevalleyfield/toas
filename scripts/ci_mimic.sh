#!/usr/bin/env bash
# Local mimic of .github/workflows/ci.yml.
#
# Creates a fresh shallow clone of HEAD in a temporary directory with an
# isolated HOME, clean .venv (uv sync --locked), CI=true, and runs the exact
# hosted CI check sequence (including Vader fetch and wheel build smoke).
#
# Usage:
#   scripts/ci_mimic.sh [options]
#
# Options:
#   --no-tags          Omit git tags (mimics actions/checkout@v4 default)
#   --include-dirty    Overlay tracked modifications and untracked files onto clone
#   --workers N, -j N  Run main pytest with -n N (default: 1, serial like CI)
#   --pytest-args STR  Extra arguments passed to the main pytest invocation
#   --skip-pytest      Skip the main pytest suite (still runs acceptance/lint/etc.)
#   --keep             Preserve the temporary workspace directory on exit
#   -h, --help         Show this help text
set -euo pipefail

REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"

FETCH_TAGS=1
INCLUDE_DIRTY=0
WORKERS=1
PYTEST_EXTRA_ARGS=""
SKIP_PYTEST=0
KEEP_TMP=0

while [[ $# -gt 0 ]]; do
    case "$1" in
        --no-tags)
            FETCH_TAGS=0
            shift
            ;;
        --include-dirty)
            INCLUDE_DIRTY=1
            shift
            ;;
        --workers|-j)
            WORKERS="$2"
            shift 2
            ;;
        --pytest-args)
            PYTEST_EXTRA_ARGS="$2"
            shift 2
            ;;
        --skip-pytest)
            SKIP_PYTEST=1
            shift
            ;;
        --keep)
            KEEP_TMP=1
            shift
            ;;
        -h|--help)
            sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'
            exit 0
            ;;
        *)
            echo "Unknown option: $1" >&2
            exit 2
            ;;
    esac
done

# Resolve uv cache/python locations before isolating HOME so we don't re-download
# wheels or CPython on every local mimic run.
RESOLVED_UV_CACHE_DIR="${UV_CACHE_DIR:-$(uv cache dir)}"
RESOLVED_UV_PYTHON_INSTALL_DIR="${UV_PYTHON_INSTALL_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/uv/python}"

WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/toas-ci-mimic.XXXXXX")"
CLONE_DIR="$WORK_DIR/repo"
FAKE_HOME="$WORK_DIR/home"
mkdir -p "$FAKE_HOME"

cleanup() {
    if [[ "$KEEP_TMP" == "1" ]]; then
        echo "[ci-mimic] keeping workspace: $WORK_DIR"
    else
        rm -rf "$WORK_DIR"
    fi
}
trap cleanup EXIT

echo "[ci-mimic] workspace: $WORK_DIR"
echo "[ci-mimic] shallow clone (depth=1, fetch_tags=$FETCH_TAGS) from $REPO_ROOT"
git clone --quiet --depth=1 --no-tags "file://$REPO_ROOT" "$CLONE_DIR"
if [[ "$FETCH_TAGS" == "1" ]]; then
    git -C "$CLONE_DIR" fetch --quiet --tags --depth=1
fi

DIRTY_FILES="$(git -C "$REPO_ROOT" status --porcelain)"
if [[ -n "$DIRTY_FILES" ]]; then
    if [[ "$INCLUDE_DIRTY" == "1" ]]; then
        echo "[ci-mimic] overlaying uncommitted working-tree changes onto clone"
        while IFS= read -r -d '' rel; do
            if [[ -e "$REPO_ROOT/$rel" ]]; then
                mkdir -p "$CLONE_DIR/$(dirname -- "$rel")"
                cp -p "$REPO_ROOT/$rel" "$CLONE_DIR/$rel"
            else
                rm -f "$CLONE_DIR/$rel"
            fi
        done < <(
            {
                git -C "$REPO_ROOT" diff --name-only -z HEAD
                git -C "$REPO_ROOT" ls-files --others --exclude-standard -z
            }
        )
    else
        echo "[ci-mimic] note: source repo has uncommitted changes (not in HEAD); pass --include-dirty to overlay them"
    fi
fi

# Strip developer-local overrides that could mask missing deps or env assumptions.
unset UV_PROJECT_ENVIRONMENT VIRTUAL_ENV TOAS_VADER_DIR TOAS_RPC_MODE \
      TOAS_PYTEST_WORKERS TOAS_LOCAL_PRECHECK DEV_LOCAL_PRECHECK

export HOME="$FAKE_HOME"
export XDG_CONFIG_HOME="$FAKE_HOME/.config"
export XDG_CACHE_HOME="$FAKE_HOME/.cache"
export UV_CACHE_DIR="$RESOLVED_UV_CACHE_DIR"
export UV_PYTHON_INSTALL_DIR="$RESOLVED_UV_PYTHON_INSTALL_DIR"
export UV_PYTHON="3.12"
export CI="true"
export GITHUB_ACTIONS="true"
export NO_PROXY="127.0.0.1,localhost"
export no_proxy="127.0.0.1,localhost"

cd "$CLONE_DIR"

echo "[ci-mimic] configuring isolated git and jj identity"
git config --global user.name "GitHub Actions"
git config --global user.email "actions@github.com"
if command -v jj >/dev/null 2>&1; then
    jj config set --user user.name "GitHub Actions"
    jj config set --user user.email "actions@github.com"
fi

echo "[ci-mimic] uv sync --locked"
uv sync --locked

UNAME_S="$(uname -s)"
if [[ "$UNAME_S" != MINGW* && "$UNAME_S" != MSYS* && "$UNAME_S" != CYGWIN* ]]; then
    echo "[ci-mimic] fetch vader.vim"
    if [[ -d "$REPO_ROOT/tests/vendor/vader.vim/.git" ]]; then
        VADER_REPO_URL="file://$REPO_ROOT/tests/vendor/vader.vim" bash scripts/fetch_vader.sh
    else
        bash scripts/fetch_vader.sh
    fi
fi

if [[ "$SKIP_PYTEST" == "0" ]]; then
    PYTEST_CMD=(uv run pytest -o timeout=60)
    if [[ "$WORKERS" -gt 1 ]]; then
        PYTEST_CMD+=(-n "$WORKERS")
    fi
    if [[ -n "$PYTEST_EXTRA_ARGS" ]]; then
        # shellcheck disable=SC2206
        EXTRA_ARR=($PYTEST_EXTRA_ARGS)
        PYTEST_CMD+=("${EXTRA_ARR[@]}")
    fi
    echo "[ci-mimic] ${PYTEST_CMD[*]}"
    "${PYTEST_CMD[@]}"
fi

echo "[ci-mimic] acceptance scenarios"
uv run pytest tests/acceptance -m acceptance --no-cov -q

echo "[ci-mimic] ruff"
uv run ruff check src tests

echo "[ci-mimic] mypy"
uv run mypy

echo "[ci-mimic] workboard invariants"
uv run python tasks/scripts/sync_workboard.py --check

echo "[ci-mimic] code-quality metrics ratchet"
uv run python scripts/check_metrics.py

echo "[ci-mimic] wheel build and clean install smoke"
uv build --wheel --out-dir dist-smoke
uv run --isolated --no-project --with dist-smoke/toas-*.whl toas --help > /dev/null
rm -rf dist-smoke

echo "[ci-mimic] PASS"
