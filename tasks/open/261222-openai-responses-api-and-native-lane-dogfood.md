Filed as: 261222-openai-responses-api-and-native-lane-dogfood
FKA:
AKA: openai responses api; native lane dogfood friction
Legacy index:

keywords: transport, config, runtime, inception, contract, usability, native, responses-api

Parent: `260803-tool-intent-ingress-separation`
Related: `261214-model-input-reasoning-roundtrip`; `261220-separate-operator-llm-and-comms-views-for-staged-tool-calls`

# OpenAI `/v1/responses` transport and native-lane dogfood seams

## Intent

Track the transport and config gaps uncovered while dogfooding `capability_advertisement.lane = "native"` + `extraction.native_call_view = "python"` on an OpenAI model via an OpenAI-compatible gateway (2026-12-22):

1. **Primary pressure — `/v1/responses` transport (delivered & verified 2026-12-22):**
   Running native function tools with non-`none` `reasoning_effort` against an OpenAI model on `/v1/chat/completions` returned:

   ```text
   Function tools with reasoning_effort are not supported for this model in /v1/chat/completions. To use function tools, use /v1/responses or set reasoning_effort to 'none'.
   ```

   **Delivered:** Registered `"openai-responses"` (`OpenAIResponsesDriver` in `src/toas/llm.py` backed by `src/toas/llm_responses_wire.py`) supporting non-streaming and SSE streaming `/v1/responses` calls (`reasoning: {"effort": ...}`, `max_output_tokens`, `include=["reasoning.encrypted_content"]` when `store` is not `true`, normalized `usage`, `on_delta`/`on_reasoning_delta`, error classification), flat Responses native schemas (`{type: "function", name, description, parameters, strict: false}`, `tool_choice: "auto"`), `apply_effort_mapping` support, opaque `reasoning_items` capture under `storage.reasoning_retention` (`full`/`presence`/`none`), and Responses `input` projection (`reasoning`, `function_call`, `function_call_output` items) in `project_native_tool_results` and `toas llm-input --envelope` (preserving text fallback on edits/partial batches/mismatches and cross-provider switching). Covered by `tests/test_openai_responses.py` including fresh-process CLI loopback `/v1/responses` non-streaming and streaming verification.

2. **Adjacent seam — `unrecognizedProperty: thinking` on OpenAI-compatible endpoints (open):**
   When `generation.thinking_mode == "enabled"` and `generation.thinking_budget_tokens > 0`, `src/toas/backend_policy.py:41-46` emits `{"thinking": {"budget_tokens": ...}}` verbatim into `extra_body`. Only `src/toas/llm_gemini_wire.py:91-93` translates `"thinking"` to `generationConfig.thinkingConfig.thinkingBudget` (while `openai-responses` drops it as a chat-completions-only key). Workaround: set `thinking_budget_tokens = 0`.

3. **Adjacent seam — per-endpoint / per-target native-lane configuration (open):**
   `capability_advertisement.lane`, `capability_advertisement.native_tools`, `prompt.ingress`, and `extraction.native_call_view` only live at operator config layers (`global`/`user`/`workspace`/`session`), not on `EndpointCatalogEntry` or `TargetCatalogEntry` (`TargetGenerationOverrides` only covers `generation.*`). Operators switching between native-capable and text-callable targets must flip `capability_advertisement.lane` manually.

## Next Action

- Address the two remaining adjacent seams independently once prioritized:
  - `thinking_budget_tokens` translation/suppression on OpenAI-compatible endpoints (`src/toas/backend_policy.py`).
  - Target/endpoint-scoped native-lane settings (`capability_advertisement.lane`, `capability_advertisement.native_tools`, `prompt.ingress`, `extraction.native_call_view`).
