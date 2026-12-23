Filed as: 261222-openai-responses-api-and-native-lane-dogfood
FKA:
AKA: openai responses api; native lane dogfood friction
Legacy index:

keywords: transport, config, runtime, historical, contract, usability, native, responses-api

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

2. **Adjacent seam — `unrecognizedProperty: thinking` on OpenAI-compatible endpoints (delivered & verified 2026-12-23):**
   When `generation.thinking_mode == "enabled"` and `generation.thinking_budget_tokens > 0`, `src/toas/backend_policy.py` emits `{"thinking": {"budget_tokens": ...}}` into `extra_body` as a provider-neutral budget carrier. `src/toas/llm_gemini_wire.py` translates `"thinking.budget_tokens"` to `generationConfig.thinkingConfig.thinkingBudget`, and `src/toas/llm_responses_wire.py` drops `"thinking"`, while `OpenAIDriver` (`provider = "openai"`) previously forwarded `{"thinking": {"budget_tokens": ...}}` verbatim to `/v1/chat/completions`.

   **Delivered:** Added `_sanitize_openai_chat_extra_body` in `src/toas/llm.py` at the `OpenAIDriver.call` wire boundary (covering both non-streaming and SSE streaming) to strip `budget_tokens` from `extra_body["thinking"]` (dropping empty `"thinking"` / empty `extra_body`) while preserving `NO_THINKING` (`chat_template_kwargs.enable_thinking = False`), explicit `[llm.effort_mappings]` paths such as `thinking.effort`, `gemini-rest` `thinkingBudget` translation, and `openai-responses` omission of `thinking`. Documented the provider behavior in `docs/capabilities.md` and `src/toas/assets/help/config.yaml`.

   **Verified:** Targeted unit tests in `tests/test_llm.py` and fresh-process CLI loopback tests (`toas step`, non-streaming and SSE streaming) in `tests/test_target_coupled_generation_settings.py` verified exact HTTP JSON wire payloads across `openai` (`thinking_mode="enabled"` + `thinking_budget_tokens=1024`, `thinking.effort` mapping, and `thinking_mode="disabled"`), `openai-responses`, and `gemini-rest` routes, alongside `toas step --preview-request-pretty` and `/config values generation.thinking_budget_tokens` inspection.

3. **Adjacent seam — per-endpoint / per-target native-lane configuration (delivered 2026-12-23):**
   `capability_advertisement.lane`, `capability_advertisement.native_tools`, `prompt.ingress`, and `extraction.native_call_view` only live at operator config layers (`global`/`user`/`workspace`/`session`), not on `EndpointCatalogEntry` or `TargetCatalogEntry` (`TargetGenerationOverrides` only covers `generation.*`). Operators switching between native-capable and text-callable targets previously had to flip `capability_advertisement.lane` manually.

   **Delivered:** Sparse `[llm.wire.native_lanes.endpoints.ID]` / `[llm.wire.native_lanes.targets.ID]` TOML tables overlay lane, native_tools, ingress and native_call_view after ordinary operator settings. Targets inherit endpoint values and can explicitly set an empty tools list. Fresh-process requests, staged call projection, newly rendered prompts and model-input envelope use branch-selected route settings. Prior authored prompts and staged plans remain transcript-controlled. Ordinary session coverage includes non-streaming and SSE loopback fresh-process requests, native Python plan staging and execution, opaque reasoning/result carry, branch edit fallback, switch to text-callable and switch back to native, prompt rendering for both lanes, config capture and journal-prefix checks. Full check: 5608 passed, 47 skipped, 100% coverage, 17 acceptance tests, Ruff, mypy, workboard and design-metric ratchet passed. Dedicated side-channel tool visibility retains its own channel policy.

## Release Note

Added native OpenAI `/v1/responses` transport (`openai-responses`) with opaque reasoning continuity and sparse per-endpoint/per-target native-lane configuration (`[llm.wire.native_lanes]`), and prevented OpenAI-compatible Chat Completions routes from sending unsupported `thinking.budget_tokens` payloads when `generation.thinking_mode = "enabled"` and `generation.thinking_budget_tokens > 0`. Explicit `[llm.effort_mappings]` wire paths (such as `thinking.effort`), `NO_THINKING` (`thinking_mode = "disabled"`), and `gemini-rest` `thinkingBudget` translation continue to work as configured.
