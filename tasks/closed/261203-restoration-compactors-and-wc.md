Filed as: 261203-restoration-compactors-and-wc
FKA:
AKA: files to restore compactors; restoration wc comments
Legacy index:

keywords: closed, session, continuation, compaction, config, shell

# Per-filetype restoration compactors and wc comments

## Intent

Reduce upfront context bloat during session continuation (`Files to Restore`) by supporting per-filetype structural compactors (e.g. `rg -n -A3 "def |class |import" {file}` for `.py`) with a global toggle, appending `wc`-style file count comments (`# <lines> lines, <words> words, <bytes> bytes`), and stripping unquoted trailing `# ...` comments when stepping `$ ...` user shell commands.

## Status

Closed (2026-12-03). Implemented and verified:
- Added `session.restoration_compaction` (default `true`) and `session.restoration_compactors` (defaulting `py` to `'rg -n -A3 "def |class |import" {file}'`) in `src/toas/config.py`, `src/toas/config_parsing.py`, and `src/toas/config_overrides.py`.
- Updated `restoration_commands` and `_continuation_inputs` in `src/toas/runtime/session_rotation.py` to apply configured per-extension compactors (keeping `AGENTS.md` as `cat AGENTS.md`) and append `wc` bash comments for existing workspace files.
- Updated `shell_argv_from_command` and `_scan_shell_line` in `src/toas/shell_intent.py` to handle unquoted `# ...` shell comments cleanly when executing or scanning `$ ...` user commands.
- Documented behavior in `docs/compaction-projections.md` and added unit tests in `tests/test_config.py`, `tests/test_runtime_session_rotation.py`, and `tests/test_shell_intent.py`.

## Verification

- `uv run python scripts/targeted_coverage.py --cov toas.runtime.session_rotation --cov toas.shell_intent --cov toas.config_parsing --fail-under 100 --max-missing-files 0 -- tests/test_runtime_session_rotation.py tests/test_shell_intent.py tests/test_config.py -q`: 179 passed, 100.00% coverage.
- `uv run python scripts/targeted_coverage.py --cov toas.shell_intent --fail-under 100 --max-missing-files 0 -- tests/test_shell_intent.py tests/test_runtime_intent_arbitration_edges.py -q`: 54 passed, 100.00% coverage.
