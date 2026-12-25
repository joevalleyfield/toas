Filed as: 261224-native-repeated-attempt-correlation
FKA:
AKA: repeated native attempts; adopted execution selection; multiple execution occurrences
Legacy index:

keywords: runtime, hardening, active, contract, tooling, native, correlation

Parent: `260803-tool-intent-ingress-separation`
Related: `261128-native-tool-result-correlation`

# Correlate the adopted execution across repeated native tool attempts

## Intent

Project the provider-native tool-call envelope and correlated tool results when a native batch has multiple execution attempts in durable history and the active working transcript adopts one complete, unedited execution occurrence.

## Problem & Reproduction

Currently, `_correlate_batch` in `src/toas/runtime/native_tool_results.py` rejects any source message with `len(requests) != 1` or `len(results) != len(plan)`. When a native tool-call batch is executed twice with different outcomes (for example, running `echo` + `read_file` once with `sample result`, then changing `sample.txt` to `newer result` and stepping the same frontier again, as exercised in `tests/test_cli_session_commands.py::test_native_tool_result_round_trip_on_step_wire[repeated]`), adopting either the older or newer rendered result blocks falls back to the ordinary text projection instead of projecting native tool messages.

## In Scope

- Select the unique complete execution occurrence (`execution_id`) whose recorded `tool_request` plan and ordered `tool_result` records (`operation_index`, `tool_name`, `transcript_digest`) match the native call batch and the adopted result blocks in the working transcript, across the shared correlation boundary (`src/toas/runtime/native_tool_results.py`, serving `openai`, `openai-responses`, and `gemini-rest`).
- Preserve textual fallback whenever adoption is ambiguous (for example, identical results across multiple attempts where more than one complete occurrence matches, or missing/partial/edited/reordered results, or changed plan/schemas).
- Verify adopting each distinct attempt in turn (older attempt and newer attempt) against the outgoing provider request (`messages` / `input` / Gemini `contents`) and recorded `llm_call` audit, including verifying that identical-output repeated attempts stay textual when disambiguation by adopted result alone is ambiguous.
- Reconcile `docs/capabilities.md`, `tasks/open/260803-tool-intent-ingress-separation.md`, and `tasks/WORKBOARD.md`.

## Out of Scope

- Adding an explicit transcript selector syntax for disambiguating identical-output repeated attempts (leave textual fallback for ambiguous occurrences unless operator direction arrives).
- Broad shared conformance harness work (`260803-tool-intent-ingress-separation` obligation 2) or adapter boundary refactors (`obligation 3`).

## Acceptance Criteria

1. Running the same native call batch twice with different results and adopting each result set in turn correlates natively on the next generation step across the shared correlation path (`project_native_tool_results`), sending the original provider call envelope and the adopted result blocks for the matching `execution_id` in both outgoing provider request and `llm_call` audit.
2. Adopting results when multiple complete execution attempts match identically (ambiguous occurrence) or when results/plans are edited, partial, reordered, or unadvertised preserves ordinary textual fallback.
3. Existing and new tests, `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh` (100% coverage, acceptance, ruff, mypy, workboard, design metrics), and end-to-end CLI/projection inspection pass.
