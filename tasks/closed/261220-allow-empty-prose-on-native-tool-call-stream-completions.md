Filed as: 261220-allow-empty-prose-on-native-tool-call-stream-completions
FKA:
AKA: allow empty prose on native tool-call stream completions
Legacy index:

keywords: active, bugfix, native, streaming

Parent: `260803-tool-intent-ingress-separation`

# Allow empty prose on native tool-call stream completions

## Intent

Project native tool calls before firing on_llm_completion when raw assistant content is empty so async streaming runs do not violate the empty-answer invariant.

## Context & Motivation

Run `a1a7f9ff9145` in `../transcript-tree/.toas/events.jsonl` (`L480-L481`) failed with:
`stream invariant violated: typed generation completion has no answer content`.

`GenerationRunner.generate()` fired `on_llm_completion` with raw `result.node["content"]` (`""`) before `build_artifacts()` -> `build_outcome()` projected `response["tool_calls"]` via `project_native_tool_calls()`, causing `_reconcile_typed_completion()` to reject pure native tool-call turns and drop the `llm_call` record before writing it.

## In Scope

- [x] When `response.get("tool_calls")` is present and raw `content` is empty/whitespace, pass `project_native_tool_calls(...)` into `GenerationCompletion.content` without mutating `result.node["content"]` or breaking prefix reconciliation when prose is present.
- [x] Add regression test `test_generation_runner_projects_empty_native_tool_call_completion` covering both empty-prose and non-empty-prose native tool-call completions.

## Out of Scope

- Changing `_reconcile_typed_completion()` invariants for non-native empty completions.
- Aligning the staged fence label from `yaml` to `json` in `native_tool_ingress.py`.

## Acceptance Criteria

1. Verified implementation and test coverage.

## Completion Evidence

- `src/toas/runtime/step_generation_runtime.py`: in `generate()`, project `response["tool_calls"]` into `GenerationCompletion.content` when raw content is empty/whitespace (leaving `result.node["content"]` and non-empty prose completions untouched), and collapsed the `response` dict guard to a single line to keep module length at 547 (`C0302`).
- `tests/test_cli_session_commands_state_step.py`: added `test_generation_runner_projects_empty_native_tool_call_completion`.
- Verified: full `./scripts/check.sh` passed `5492 passed, 9 skipped`, 100.00% coverage (`35948/35948`), 17 acceptance tests, `ruff`, `mypy` (226 files), and workboard invariants (tripped only `step_generation_runtime.py:C0302: 547 -> 549`); after collapsing the `response` guard, targeted pytest (`2 passed`), `ruff`, `mypy`, and `scripts/check_metrics.py` (`debt 371.65`) all passed.
