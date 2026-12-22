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

1. **Primary pressure — `/v1/responses` transport:**
   Running native function tools with non-`none` `reasoning_effort` against an OpenAI model on `/v1/chat/completions` returned:

   ```text
   Function tools with reasoning_effort are not supported for this model in /v1/chat/completions. To use function tools, use /v1/responses or set reasoning_effort to 'none'.
   ```

   TOAS currently hardcodes `f"{settings.llm_base_url.rstrip('/')}/chat/completions"` in `src/toas/llm_harness.py:257` and has no `/v1/responses` path. This also supplies the concrete endpoint requirement awaited by `261214-model-input-reasoning-roundtrip` for opaque provider reasoning items.

2. **Adjacent seam — `unrecognizedProperty: thinking` on OpenAI-compatible endpoints:**
   When `generation.thinking_mode == "enabled"` and `generation.thinking_budget_tokens > 0`, `src/toas/backend_policy.py:41-46` emits `{"thinking": {"budget_tokens": ...}}` verbatim into `extra_body`. Only `src/toas/llm_gemini_wire.py:91-93` translates `"thinking"` to `generationConfig.thinkingConfig.thinkingBudget`. Workaround: set `thinking_budget_tokens = 0`.

3. **Adjacent seam — per-endpoint / per-target native-lane configuration:**
   `capability_advertisement.lane`, `capability_advertisement.native_tools`, `prompt.ingress`, and `extraction.native_call_view` only live at operator config layers (`global`/`user`/`workspace`/`session`), not on `EndpointCatalogEntry` or `TargetCatalogEntry` (`TargetGenerationOverrides` only covers `generation.*`). Operators switching between native-capable and text-callable targets must flip `capability_advertisement.lane` manually.

## Next Action

- Elaborate the `/v1/responses` protocol/transport contract (including native tool call/result correlation and opaque reasoning roundtrip under `261214-model-input-reasoning-roundtrip`) before implementation.
- Keep the two adjacent seams (`thinking_budget_tokens` translation/suppression on OpenAI-compatible endpoints and target/endpoint-scoped native-lane settings) independently split or scoped cleanly once prioritized.
