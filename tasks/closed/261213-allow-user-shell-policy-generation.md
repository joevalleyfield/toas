Filed as: 261213-allow-user-shell-policy-generation
FKA:
AKA: allow generation on user shell policy declarations
Legacy index:

keywords: active, bugfix, policy, shell, generation, transcript, fallback

# Allow generation on USER shell policy declarations

## Intent

Remove the shell_declaration_events(frontier) guard in _handle_user_generation_fallback so a USER turn containing only Shell policy declarations proceeds to inference instead of returning empty consequences (and causing Vim to render a blank TOAS:ASSISTANT). CONTROL declarations remain non-generating and excluded from model input.

## Context & Motivation

Commit `6569c497` (`fix(policy): apply session shell grants from adopted declarations`) added `or shell_declaration_events(frontier)` to `_handle_user_generation_fallback` in `src/toas/runtime/step_runtime.py`. The pre-edit matrix (`session-shell-declaration-preedit-matrix.md`) recommended sync-only behavior without rationale, and in practice it stopped post-grant steps with empty consequences (making Vim render a blank `## TOAS:ASSISTANT`) — including when an operator tails a `/shell add ...` grant onto an unbounded retry. `## TOAS:CONTROL` already handles quiet, model-hidden declarations.

## In Scope

- [x] Remove `shell_declaration_events(frontier)` guard from `_handle_user_generation_fallback` in `src/toas/runtime/step_runtime.py`
- [x] Update `test_session_shell_declaration_requires_adoption_and_survives_branch_edit` in `tests/test_cli.py` to assert `USER` declarations generate while `CONTROL` declarations remain excluded from `llm_input_messages`

## Out of Scope

- Changing whether `_project_session_shell_acknowledgments` emits `TOAS:USER` vs `TOAS:CONTROL`
- Changing `vim/plugin/toas.vim` empty-run rendering

## Acceptance Criteria

1. Stepping a `## TOAS:USER` `Shell policy: ...` frontier calls generation and passes the declaration in model input.
2. Stepping a `## TOAS:CONTROL` `Shell policy: ...` declaration keeps it out of model input and applies the grant without extra mutation requests.
3. Full test suite (100% coverage), acceptance tests, `tests/vim`, `ruff`, and `mypy` pass.

## Verification

- `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost uv run pytest -n 12 --ignore=tests/vim -q`: 4853 passed, 8 skipped, 100.00% coverage (18.43s)
- `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost uv run pytest tests/vim --no-cov -q`: 4 passed, 1 skipped (1.90s)
- `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost uv run pytest tests/acceptance -m acceptance --no-cov -q`: 17 passed (1.55s)
- `uv run ruff check src tests`: All checks passed
- `uv run mypy`: Success: no issues found in 192 source files

## Release Note

Fixed `## TOAS:USER` `Shell policy:` declarations to proceed to model generation instead of returning empty consequences while keeping `## TOAS:CONTROL` declarations non-generating and excluded from model input.
