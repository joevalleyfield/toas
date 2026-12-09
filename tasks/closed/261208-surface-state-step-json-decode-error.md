Filed as: 261208-surface-state-step-json-decode-error
FKA:
AKA: state-step JSONDecodeError unwrapping; invalid state-step JSON response error
Legacy index:

keywords: active, bugfix, runtime, ux, state-step

# Surface inner JSONDecodeError and location on invalid state-step responses

Stop swallowing candidate `json.JSONDecodeError`s in `_parse_state_response_details` (`src/toas/runtime/state_step.py`) and stop emitting `: line 1 column 1 (char 0)` when no JSON candidate was found.

## Observed Failure

In `.toas/session-261208-1851-create-a-scratch-workspace.md`, a fenced JSON `state_patch` had an unquoted `"step": 4b` on line 46 of the JSON block, but `_parse_state_response_details` swallowed the `JSONDecodeError` and raised `no valid state-step JSON proposal found in response: line 1 column 1 (char 0)`.

## Scope

1. Track the best/deepest `json.JSONDecodeError` from candidate JSON blocks (fenced JSON blocks or raw `{...}` proposals) in `_parse_state_response_details`, map its offset to the full response, and chain/surface `exc.msg`, response line/col, and the offending line snippet.
2. Omit the bogus `: line 1 column 1 (char 0)` suffix when no JSON candidate was present.

## Acceptance

- Invalid JSON inside a fenced or raw state-step proposal surfaces the inner `JSONDecodeError.msg`, exact response line/column, and offending snippet.
- Pure-prose responses without JSON candidates report `no valid state-step JSON proposal found in response` without `: line 1 column 1 (char 0)`.
- `./scripts/check.sh` passes with 100.00% statement coverage, Ruff, and mypy.

## Progress

- **2026-12-08:** Added `StateProposalDecodeError(json.JSONDecodeError)` and `_decode_error_snippet` in `src/toas/runtime/state_step.py`:
  - `_parse_state_response_details` now tracks the highest-priority/deepest `json.JSONDecodeError` on candidate JSON objects, maps its offset to the full response, and raises `StateProposalDecodeError` chaining the original `JSONDecodeError` with `exc.msg`, response line/col, and the offending line snippet.
  - Pure-prose responses without JSON candidates omit `: line 1 column 1 (char 0)`.
  - Verified on the rejected response in `.toas/session-261208-1851-create-a-scratch-workspace.md`, plus `267 passed` (`100.00%` statement coverage on `toas.runtime.state_step`, `2090` stmts, `0` missed), `ruff`, and `mypy`.
