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
- [ ] Follow-up: observe whether `toolConfig: NONE` eliminates `MALFORMED_FUNCTION_CALL` in live text-callable sessions; evaluate retry defaults or `finishMessage` recovery only if it still recurs.

## Evidence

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
