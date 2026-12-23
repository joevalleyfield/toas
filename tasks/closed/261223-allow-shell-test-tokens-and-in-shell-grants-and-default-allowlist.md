Filed as: 261223-allow-shell-test-tokens-and-in-shell-grants-and-default-allowlist
FKA:
AKA: allow shell test tokens [ and [[ in shell grants and default allowlist
Legacy index:

keywords: active, bugfix, shell, grants, policy

# Allow shell test tokens [ and [[ in shell grants and default allowlist

## Intent

Allow POSIX [ and bash [[ test tokens in ShellGrantParser and the default shell allowed_commands list alongside test.

## Context & Motivation

`ShellScriptCommandSegmenter` skips shell control keywords (`if`, `elif`, `while`), so scripts using `if [ -f ... ]` or `if [[ -d ... ]]` emit `[` / `[[` as leading command tokens. Although `"test"` was in the default `shell.allowed_commands` allowlist, `"["` and `"[["` were missing and `ShellGrantParser._parse_exact` rejected them via `_EXACT_RE`.

## In Scope

- [x] Accept `[` and `[[` as exact shell grants in `src/toas/shell_grants.py`.
- [x] Include `"["` and `"[["` in default `shell.allowed_commands` across `src/toas/config.py`, `src/toas/assets/config/defaults.toml`, and `src/toas/tools.py`.
- [x] Add unit and `shell_script` execution tests in `tests/test_shell_grants.py` and `tests/test_tools.py`.

## Out of Scope

- Broader shell parser redesign or allowing arbitrary punctuation tokens as exact grants.

## Acceptance Criteria

1. `parse_shell_grant("[")` and `parse_shell_grant("[[")` succeed and match via `shell_command_allowed`.
2. `shell_script` executes `if [ -d . ]; then ...; fi` under default policy without disallowing `[`.
3. Full `./scripts/check.sh` passes.
