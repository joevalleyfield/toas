Filed as: 261225-transcript-authoritative-native-tool-result-projection
FKA:
AKA: native tool results; edited tool results; partial native batch projection; identical repeated native attempts
Legacy index:

keywords: runtime, implementation, active, contract, tooling, native, projection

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

## Contract

1. **Remove the `events.jsonl` execution/digest gate** in
   `src/toas/runtime/native_tool_results.py`:
   - Do not require a unique `execution_id` or matching `tool_request` /
     `tool_result` `transcript_digest` records in `events.jsonl` before
     projecting native tool results.
   - Use the working transcript's `### RESULT` turns directly as the content
     sent for each `call_id` (preserving edited, faked, and identical repeated
     results on the native lane).
2. **Match `### RESULT` turns across mid-batch grants and retries**:
   - After an eligible native assistant turn (whose `llm_call.response` holds
     `tool_calls` and provider correlation fields such as Gemini
     `thoughtSignature` / `item_id`), collect following `### RESULT` turns
     before the next assistant turn (skipping intervening control/grant/retry
     scaffolding turns such as `/shell add ...` or `/run ...`).
   - Map `### RESULT` turns with an operation tag (`.oN`) to that 1-based call
     slot, with **last result wins** when an operation was retried or granted
     and re-executed.
   - Map untagged `### RESULT` turns (e.g., hand-authored/faked results) by
     position into remaining call slots in order.
   - Preserve any trailing non-result `## TOAS:USER` prose as the ordinary
     following `role: user` message.
3. **Synthesize unrun trailing calls at projection time**:
   - When a multi-call native batch stopped early (e.g., error at `o4` of 6
     and the operator chose not to recover `o5..o6`), synthesize a native tool
     result such as `"Not executed (stopped at earlier failure)."` for each
     remaining `call_id` at projection time (visible in
     `toas llm-input --envelope`) without mutating `session.md`.
4. **Preserve real wire boundaries**:
   - Keep native projection gated on `advertised_names` and supported providers
     (`openai`, `openai-responses`, `gemini-rest`) plus valid unique `call_id`s
     and Gemini `thoughtSignature` preservation.
   - Keep the boundary for mutated assistant tool calls explicit: edited
     *results* work on all three providers; mutated *assistant calls* on Gemini
     cannot reuse the original `thoughtSignature` and remain textual unless
     separately addressed.

## Acceptance

- Editing or hand-authoring `### RESULT` text after a native assistant turn
  projects the edited text on the native tool-result lane across `openai`,
  `openai-responses`, and `gemini-rest` (verified via `toas llm-input --envelope`
  and loopback `toas step`).
- Repeating a deterministic native batch (identical outputs) stays on the
  native tool-result lane without requiring an explicit transcript selector.
- A multi-call native batch that hits a grant denial mid-batch (grant +
  continue) and stops at a later unrecovered failure projects the final result
  for each attempted call and a projection-time `"Not executed ..."` result for
  unrun trailing `call_id`s on the native lane, keeping trailing user prose as
  a normal user message.
- `docs/capabilities.md` and `tasks/open/260803-tool-intent-ingress-separation.md`
  reflect the transcript-authoritative contract, and full `./scripts/check.sh`
  passes at 100.00% coverage.
