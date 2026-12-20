Filed as: 261219-surface-gemini-finishmessage-and-classify-malformed-function-calls-as-transient
FKA:
AKA: surface gemini finishmessage and classify malformed function calls as transient
Legacy index:

keywords: active, bugfix, gemini-rest, finish-reason, malformed-function-call, diagnostics

Related: `260803-tool-intent-ingress-separation`

# Surface Gemini finishMessage and classify malformed function calls as transient

## Intent

Preserve Gemini candidate finishMessage diagnostics and classify MALFORMED_FUNCTION_CALL and UNEXPECTED_TOOL_CALL as transient generation errors instead of permanent errors.

## Context & Motivation

Observed twice on 2026-12-19 in `../transcript-tree/.toas/session-261219-1706-pick-next-open-task-from-workboard.md` (`run 4e04967467d7` and `run 2f82bb9a9a2f`) using `gemini-4-helium` (`api_protocol=gemini-rest`) in the text-callable lane (neither `tools` nor `toolConfig` sent):

- Both failures occurred immediately after a `shell_script` `RESULT` turn with `finishReason: "MALFORMED_FUNCTION_CALL"`.
- Re-running on the same frontier after the first failure immediately succeeded, showing the failure is a stochastic decode hiccup rather than a permanent request/policy error.
- `GeminiRESTDriver` in `src/toas/llm.py` currently raises `PermanentGenerationError(f"Gemini generation stopped: {finish_reason}")` in both streaming and non-streaming paths, dropping any `candidate.finishMessage` diagnostic and short-circuiting retries even when `generation.max_retries > 0`.

## In Scope

- [x] Extract a shared Gemini finish-reason diagnostic helper in `src/toas/llm_gemini_wire.py` that preserves non-empty `candidate["finishMessage"]` alongside `finishReason`.
- [x] Converge `GeminiRESTDriver` streaming and non-streaming finish-reason checks in `src/toas/llm.py` onto one helper that raises `TransientGenerationError` for `MALFORMED_FUNCTION_CALL` and `UNEXPECTED_TOOL_CALL`, while keeping policy/other abnormal finish reasons (`SAFETY`, `RECITATION`, etc.) as `PermanentGenerationError`.
- [x] Add unit tests in `tests/test_llm.py` covering streaming and non-streaming `finishMessage` preservation and transient vs. permanent `finishReason` classification.
- [x] Default `gemini-rest` requests without explicit `tools`/`toolConfig` to `toolConfig: {"functionCallingConfig": {"mode": "NONE"}}` via `apply_gemini_tool_config()` in `src/toas/llm_gemini_wire.py`.
- [x] Add empty-completion guard in `GeminiRESTDriver` (`resolve_gemini_completion()` + `format_empty_gemini_completion_detail()` in `src/toas/llm_gemini_wire.py`) to promote non-empty `reasoning_content` to `reasoning_fallback` or raise `TransientGenerationError` with `finishReason` and usage counts instead of crashing `_reconcile_typed_completion` without an `llm_call` audit record.
- [x] Add strict `MALFORMED_FUNCTION_CALL` fence recovery (`recover_malformed_function_call_fence()` in `src/toas/llm_gemini_wire.py`) for non-native `gemini-rest` calls when `finishMessage` ends with a complete TOAS action fence (`exec`/`write`/`replace`), preserving `TransientGenerationError` for native-tool calls, empty stubs, and non-action/non-tail blocks.
- [x] Persist recovery provenance (`kind`, `finish_reason`, and exact unmolested `raw_finish_message`) on `llm_call.payload["recovery"]` in `events.jsonl` whenever fence recovery fires.
- [x] Follow-up: evaluated prompt wording on live `gemini-4-helium` (`code-fences`), aligned `src/toas/assets/prompts/protocol/action-lane-fence-read_v1.txt` with `action-lane_v2.txt` to prohibit provider-native tool/function calls and `<tool_call>` XML in the text-callable lane, and cross-referenced native-tool advertisement + harvesting (`src/toas/runtime/model_invocation_contracts.py`, `src/toas/runtime/native_tool_ingress.py`) to [`260803-tool-intent-ingress-separation`](../open/260803-tool-intent-ingress-separation.md) (and closed children [`261118-native-tool-response-harvest`](261118-native-tool-response-harvest.md), [`261202-advertise-gemini-rest-native-tools`](261202-advertise-gemini-rest-native-tools.md), [`261216-gemini-rest-native-result-correlation`](261216-gemini-rest-native-result-correlation.md)).

## Evidence

### Additional `MALFORMED_FUNCTION_CALL` captures (2026-12-19)

3. `run f0a12bef47f8` (event 433, back-to-back after `20d40f77f226`, `error_class: "transient"`): 3rd capture of a self-corrected ```` ```bash exec ```` fence inside `finishMessage`:

````text
Gemini generation stopped: MALFORMED_FUNCTION_CALL: Malformed function call: call:bash exec
rg -n "202[0-9]-|1689009" tests/test_transcript_tree.py | head -n 40
```
```````
Wait, I need to emit the bash exec block properly as a markdown fence. Let me do that cleanly. ```bash exec
rg -n "202[0-9]-|1689009|assert.*== \"20" tests/test_transcript_tree.py
```
````

1. `run d5c4f3d2dbed` (event 422, `error_class: "transient"`): repeated the self-correction pattern inside the native call token:

````text
Gemini generation stopped: MALFORMED_FUNCTION_CALL: Malformed function call: call:bash exec
cat README.md
rg -n "noise_rules|rules|init|scan" tests/test_transcript_tree.py | head -n 40
```
Wait — remember to emit normal markdown code fences, not `<tool_call>` syntax. Let's emit a proper `bash exec` fence. ```bash exec
cat README.md
rg -n "def test_" tests/test_transcript_tree.py
```
````

2. `run 20d40f77f226` (event 430, post-reload onto `srtxoppq` with `toolConfig: NONE`, `error_class: "transient"`):

```text
Gemini generation stopped: MALFORMED_FUNCTION_CALL: Malformed function call: call:default_api:shell_script{command:``}
```

Key takeaways from these captures:
- `toolConfig: {"functionCallingConfig": {"mode": "NONE"}}` does **not** mask `<|call|>` at decode time on `gemini-4-helium`.
- `finishMessage` recovery can only salvage self-corrected fence captures (`e737227afd2c`, `d5c4f3d2dbed`), not empty stubs (`20d40f77f226`), though salvaging self-corrected fences avoids paying for a second input read when a valid fence is already present.

### Empty completion under `toolConfig: NONE` (2026-12-19)

In `../transcript-tree/.toas/events.jsonl` (`run 011811d734f5`), after enabling `toolConfig: NONE`, `gemini-4-helium` ran for 12s with `thinking=on` and returned empty answer content without `tool_calls`. Because `GeminiRESTDriver` lacked an empty-content guard, `_reconcile_typed_completion` raised `RuntimeError: stream invariant violated: typed generation completion has no answer content` before any `llm_call` audit entry was recorded.

### Live `toolConfig: NONE` probe (2026-12-19)

Probed `https://generativelanguage.googleapis.com/v1beta/models/gemini-4-helium`:
- `:generateContent` with `toolConfig: {"functionCallingConfig": {"mode": "NONE"}}` and no `tools` → HTTP 200.
- `:generateContent` with `toolConfig: {"functionCallingConfig": {"mode": "NONE"}}` and `tools: []` → HTTP 200.
- `:streamGenerateContent?alt=sse` with `toolConfig: {"functionCallingConfig": {"mode": "NONE"}}` and no `tools` → HTTP 200.
- `:generateContent` with `toolConfig: {"functionCallingConfig": {"mode": "NONE"}}` + `thinkingConfig: {"thinkingBudget": 128}` → HTTP 200, `finishReason: STOP`, clean ```` ```bash exec ```` output.

### Live `finishMessage` capture (2026-12-19)

After landing the `finishMessage` surfacing fix, `gemini-4-helium` reproduced `MALFORMED_FUNCTION_CALL` in `../transcript-tree/.toas/events.jsonl` (`error_class: "transient"`):

````text
Gemini generation stopped: MALFORMED_FUNCTION_CALL: Malformed function call: call:bash
exec
```
```
WAIT, no tool_call XML, use ```bash exec! ```bash exec
cat scripts/run-catchup.sh
nl -ba tests/test_transcript_tree.py | sed -n '555,585p'
nl -ba src/transcript_tree/rules.py | sed -n '121,170p'
rg -n "created_at=" src/transcript_tree/adapters.py
```
````

This confirms the model sampled its native `call:` control token (`call:bash\nexec`) in the text-callable lane, caught itself mid-stream, and emitted a valid ```` ```bash exec ```` fence while still trapped inside the native call token — causing Gemini's server to abort the candidate.

## Out of Scope

- Changing `generation.max_retries` defaults or adding automatic retry overrides.
- Sending `toolConfig: {"functionCallingConfig": {"mode": "NONE"}}` when native tools are not advertised (deferred until live endpoint behavior is tested after collecting `finishMessage` data).

## Acceptance Criteria

1. Both streaming and non-streaming `GeminiRESTDriver` paths include trimmed `candidate["finishMessage"]` in the raised error when present, and preserve the existing `Gemini generation stopped: <reason>` message when absent.
2. `MALFORMED_FUNCTION_CALL` and `UNEXPECTED_TOOL_CALL` raise `TransientGenerationError`; policy blocks (`SAFETY`, `RECITATION`, etc.) continue raising `PermanentGenerationError`.
3. `./scripts/check.sh` passes with 100% coverage and clean metrics/workboard checks.

## Verification — 2026-12-20 Live `gemini-4-helium` Trial & Prompt Parity

- **Controlled short multi-turn baseline (`code-fences`, `toolConfig: NONE`)**: 6 disposable `/tmp` episodes (3 with `thinking_mode = "disabled"`, `profile = "core"`, 35 `llm_call`s; 3 with `thinking_mode = "enabled"`, `thinking_budget_tokens = 1024`, `profile = "full"`, 33 `llm_call`s) produced `0/68` `MALFORMED_FUNCTION_CALL` errors, `0/68` recoveries, `0/68` XML/call leaks, and `0/68` native `tool_calls`.
- **Exact 45k-token `RESULT`-frontier reproduction (`transcript-tree` line 2836, `thinking_mode = "enabled"`, `profile = "full"`, `toolConfig: NONE`)**:
  - Baseline `code-fences` (10 runs): `1/10` failed (`run 7`: `MALFORMED_FUNCTION_CALL: Malformed function call: call:default_api:shell_script{command:``}`, `error_class = "transient"`), `9/10` clean.
  - Candidate wording prohibiting native function calls and `` `<tool_call>` `` XML (15 runs): `0/15` failed (all 15 exited `0`), `1/15` triggered `MALFORMED_FUNCTION_CALL` and auto-recovered cleanly via `recover_malformed_function_call_fence()` (`run 9`: `call:default_api:call_mcp_tool` -> `bash exec`), and `1/15` emitted an unsolicited native `functionCall` (`run 8`: `shell_exec({})`, staged by `project_native_tool_calls()`).
- **Conclusion & fix**: `gemini-4-helium` retains a low-rate (~7–13%) stochastic `<|call|>` decode prior in long `RESULT`-heavy contexts even under `toolConfig: NONE`, making the runtime defenses (`toolConfig: NONE`, `TransientGenerationError`, `finishMessage` surfacing, and tail fence recovery) necessary regardless of seed prompt wording. Updating `src/toas/assets/prompts/protocol/action-lane-fence-read_v1.txt` closes the asymmetry with `action-lane_v2.txt` by explicitly prohibiting provider-native tool/function-call syntax and `` `<tool_call>` `` XML in the text-callable fence lane.
- **Post-fix live verification (`code-fences`, `thinking_mode = "enabled"`, `profile = "full"`)**: 2 fresh multi-turn CLI episodes (`23` `llm_call`s, `13/15` tool executions OK where the 2 failures were pre-fix test assertions in the fixture) completed with `0` `MALFORMED_FUNCTION_CALL` errors, `0` recoveries, `0` XML/call leaks, and `0` unsolicited native calls; `toas step --preview-request-pretty` and `toas prompt code-fences` / `toas prompt protocol/action-lane-fence-read_v1` confirmed the rendered instruction.
- **Native advertisement + harvesting ownership**: Native schema advertisement (`build_native_tool_advertisement()` in `src/toas/runtime/model_invocation_contracts.py`), inbound harvesting (`project_native_tool_calls()` in `src/toas/runtime/native_tool_ingress.py`), and Gemini REST `thoughtSignature`/`id` round-tripping (`src/toas/llm_gemini_wire.py`) are already implemented and owned under [`260803-tool-intent-ingress-separation`](../open/260803-tool-intent-ingress-separation.md) (including preferred native-call step projection).

## Release Note

Preserve Gemini REST `finishMessage` diagnostics, classify `MALFORMED_FUNCTION_CALL` and `UNEXPECTED_TOOL_CALL` as transient errors, default unconfigured `gemini-rest` requests to `toolConfig: NONE`, guard empty completions, recover tail action fences from `MALFORMED_FUNCTION_CALL`, and align `code-fences` prompt guidance against native/XML tool calls.
