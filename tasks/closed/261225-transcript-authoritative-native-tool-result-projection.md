Filed as: 261225-transcript-authoritative-native-tool-result-projection
FKA:
AKA: native tool results; edited tool results; partial native batch projection; identical repeated native attempts
Legacy index:

keywords: runtime, implementation, historical, contract, tooling, native, projection

Parent: `260803-tool-intent-ingress-separation`
Depends on: `261128-native-tool-result-correlation`; `261224-native-repeated-attempt-correlation`

# Project native tool results from the working transcript

## Intent

Keep native tool-call batches on the provider's native tool-result lane
(`role: tool`, `function_call_output`, `functionResponse`) under transcript
supremacy rather than gating native projection on forensic `events.jsonl`
execution matching.

An operator has no obligation to send unedited execution output back to the
model: editing, trimming, or hand-authoring `### RESULT` turns, re-running a
deterministic batch with identical output, granting and continuing mid-batch,
or stopping after an unrecovered error should all stay on the native
tool-result lane whenever the provider wire contract can be satisfied.

## Delivered

- **Removed `events.jsonl` execution/digest gating** in
  `src/toas/runtime/native_tool_results.py`: `project_native_tool_results()`
  reads `llm_call.response` only for the assistant turn's native `tool_calls`
  and provider correlation fields (`id`, `item_id`, `thought_signature`,
  `reasoning_items`), then collects tool outputs directly from the working
  transcript's `### RESULT` / `## RESULT` turns (`_parse_result_turn`,
  `_collect_batch_outputs`, `_scaffolding_next_slot`).
- **Mid-batch grant/retry handling & unrun tail stubs:**
  - Maps `.oN`-tagged `### RESULT` turns to their 1-based slot (last result
    wins on retry) and untagged `### RESULT` turns positionally, skipping
    intervening `/shell`, `/run`, `Shell policy:`, `TOAS:CONTROL`, and
    error-triggered direct retry scaffolding turns without swallowing
    independent trailing user commands or prose.
  - Synthesizes `UNRUN_NATIVE_TOOL_RESULT` (`"Not executed (stopped at earlier
    failure)."`) for any unrun trailing `call_id`s at projection time (visible
    in `toas llm-input --envelope`) without mutating `session.md`.
- **Preserved wire boundaries:** omitted batches (zero `### RESULT` turns),
  mutated assistant plans, duplicate/malformed calls, unadvertised tools, and
  non-native lanes continue to fall back to ordinary text projection.
- **Metrics improvement:** extracted `_project_batch()`, removing the
  `project_native_tool_results:R0914` violation from `scripts/metrics_baseline.json`
  (506 grandfathered entries, debt `287.12`).
- Reconciled `docs/capabilities.md`,
  `tasks/open/260803-tool-intent-ingress-separation.md`, and `tasks/WORKBOARD.md`.

## Verification

- Updated and expanded OpenAI Chat Completions, OpenAI Responses, and Gemini
  REST correlation tests in `tests/test_cli_session_commands.py` and
  `tests/test_openai_responses.py`, including edited/faked `### RESULT` turns,
  identical repeated attempts, 6-call mid-batch grant + `/run p1.o2..` +
  unrecovered error tail synthesis, `.oN` last-wins, and non-swallowing of
  independent user `$ ls`.
- Targeted coverage (`scripts/targeted_coverage.py --cov toas.runtime.native_tool_results`):
  135 passed, 100.00% coverage (124 statements, 0 missed).
- Fresh-process isolated CLI probe (`uv run toas step` / `flip-view` /
  `llm-input --envelope` against a loopback OpenAI endpoint) verified a 6-call
  native batch with edited `c1` (`"The sky is pink."`), mid-batch shell allowlist
  denial -> `flip-view grant-session` -> `/shell add printf` + `/run p1.o2..` on
  `c2`, `c3` ok, `c4` error, synthesized `"Not executed (stopped at earlier
  failure)."` on `c5..c6`, and trailing user prose `"What happened?"`.
- Full `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh`
  passed (pytest 100.00% coverage, timing ratchet, acceptance, Ruff, mypy,
  workboard invariants, and metrics ratchet).

## Release Note

Native tool-result projection now follows the working transcript directly
across OpenAI Chat Completions, OpenAI Responses, and Gemini REST: edited or
hand-authored `### RESULT` turns, identical repeated runs, mid-batch
grant/retry sequences, and unrun trailing calls (synthesized at projection
time) all stay on the native tool-result lane.
