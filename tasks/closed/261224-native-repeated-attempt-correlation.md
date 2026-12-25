Filed as: 261224-native-repeated-attempt-correlation
FKA:
AKA: repeated native attempts; adopted execution selection; multiple execution occurrences
Legacy index:

keywords: runtime, hardening, historical, contract, tooling, native, correlation

Parent: `260803-tool-intent-ingress-separation`
Related: `261128-native-tool-result-correlation`

# Correlate the adopted execution across repeated native tool attempts

## Intent

Project the provider-native tool-call envelope and correlated tool results when a native batch has multiple execution attempts in durable history and the active working transcript adopts one complete, unedited execution occurrence.

## Problem & Reproduction

Currently, `_correlate_batch` in `src/toas/runtime/native_tool_results.py` rejects any source message with `len(requests) != 1` or `len(results) != len(plan)`. When a native tool-call batch is executed twice with different outcomes (for example, running `echo` + `read_file` once with `sample result`, then changing `sample.txt` to `newer result` and stepping the same frontier again, as exercised in `tests/test_cli_session_commands.py::test_native_tool_result_round_trip_on_step_wire[repeated]`), adopting either the older or newer rendered result blocks falls back to the ordinary text projection instead of projecting native tool messages.

## Delivered

Decided (cycle): Grouped `tool_request` and `tool_result` records in `src/toas/runtime/native_tool_results.py` by `execution_id` via `_validated_batch_plan`, `_execution_matches`, and `_select_matching_execution`, serving the shared `project_native_tool_results` boundary across `openai`, `openai-responses`, and `gemini-rest`.

- Validates call IDs, normalized native plan, advertised tool names, adopted message count, and `"user"` roles once in `_validated_batch_plan`.
- Evaluates each `execution_id` that has a single `tool_request` matching the normalized plan and a complete ordered sequence of `tool_result` records (`operation_index`, `tool_name`, `transcript_digest`).
- Correlates natively (`_render_correlated_batch`) if and only if **exactly one** complete execution occurrence matches the adopted transcript results; falls back to `project_text` when zero or multiple complete occurrences match (such as identical-output repeated attempts), or when attempts are partial, edited, reordered, or corrupt.
- Removed the `_correlate_batch:R0911` entry from `scripts/metrics_baseline.json` via `scripts/check_metrics.py --update-ratchet` (net improvement, zero new violations).
- Reconciled `docs/capabilities.md`, `tasks/open/260803-tool-intent-ingress-separation.md`, and `tasks/WORKBOARD.md`.

## Verification

- `tests/test_cli_session_commands.py`:
  - `test_native_tool_result_round_trip_on_step_wire` (`repeated`, `repeated_newer`, `repeated_sse`, `repeated_ambiguous`)
  - `test_gemini_native_result_correlation_scenarios` (`repeated_older`, `repeated_newer`, `repeated_ambiguous`)
  - `test_project_native_tool_results_handles_partial_and_corrupt_repeated_occurrences`
- `tests/test_openai_responses.py`:
  - `test_responses_native_repeated_attempts_correlate_adopted_or_stay_textual` (`distinct`, `ambiguous`)
- Targeted coverage check (`scripts/targeted_coverage.py --cov toas.runtime.native_tool_results`): 43 passed, 100.00% coverage.
- End-to-end fresh-process CLI inspection (`toas step` and `toas llm-input <id> --envelope` against a loopback OpenAI endpoint): recorded two distinct `execution_id`s on the same staged batch (`older-attempt-data` and `newer-attempt-data`), verified adopting the older attempt sent `['user', 'assistant', 'tool', 'user']` with `older-attempt-data` in both outgoing wire request and `llm_call` audit plus `## TOAS:TOOL (call_id=call_1)` in `toas llm-input --envelope`, and verified branching to adopt the newer attempt sent `newer-attempt-data` in outgoing wire request, `llm_call` audit, and `toas llm-input --envelope`.
- Full suite run (`env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh`): pytest reported 5,850 passed, 48 skipped, 100.00% statement coverage (38,961 statements, 0 missed), with 1 pre-existing workspace-environment failure in `tests/test_release_helpers.py::test_validate_all_releases_passes_on_real_repo` because `git tag` fails in a `.git`-less `jj` secondary workspace (`fatal: not a git repository`).
- Subsequent stage checks passed: `pytest tests/acceptance -m acceptance --no-cov -q` (18 passed, 1 skipped), `ruff check src tests`, `ruff format --check src tests`, `mypy` (255 source files), `tasks/scripts/sync_workboard.py --check`, and `scripts/check_metrics.py` (508 grandfathered entries, debt 287.28).

## Release Note

Native tool-result correlation now selects the uniquely matching complete execution attempt adopted in the working transcript across Chat Completions, Responses API, and Gemini REST, while keeping ambiguous identical-output repeated attempts and partial or edited batches in ordinary text projection.
