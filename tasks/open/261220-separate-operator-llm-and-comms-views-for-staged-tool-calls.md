Filed as: 261220-separate-operator-llm-and-comms-views-for-staged-tool-calls
FKA:
AKA: separate operator, llm, and comms views for staged tool calls
Legacy index:

keywords: active, refactor, native, prompts, design

Parent: `260803-tool-intent-ingress-separation`

# Separate operator, LLM, and comms views for staged tool calls

## Intent

Replace the yaml-over-JSON carrier smell in native_tool_ingress.py and frame operator, LLM, and comms tool-call surfaces as stateful partial views over events.jsonl with GetPut, PutGet-by-meaning, faithfulness gating, and adaptive outer backticks.

## Context & Motivation

`src/toas/runtime/native_tool_ingress.py` (`L36-L39`) currently stages provider-native tool calls by emitting `json.dumps(plan, ...)` inside a hardcoded `` ```yaml `` fence:

- **Carrier smell:** JSON is dumped under a `yaml` fence label solely because the structured-call execution lane (`src/toas/runtime/frontier_resolution.py:30`, `src/toas/runtime/intent_arbitration_edges.py:20`) only recognizes `` ```yaml `` fences, even though `toolset_fence_lanes.py` and `retry_materialization.py` already handle `json`.
- **Inaccurate comment / latent breakage:** The comment at `native_tool_ingress.py:37` claims `json.dumps` escapes backticks; it does not, and the hardcoded 3-backtick fence can break when native `write_file` arguments contain triple-backtick markdown.
- **Conflated views:** Staged tool calls currently mix comms encoding (provider JSON), LLM context replay, and operator editing syntax (`session.md`) into one representation.

See `docs/terminology.md` ("Stateful View Terms") for the self-contained vocabulary (`referent`, `partial view`, `GetPut`, `PutGet-by-meaning`, `faithfulness gate`, `opaque carrier` / `carrier smell`).

## In Scope

- [ ] Immediate seam: align `native_tool_ingress.py` with an honest `` ```json `` fence (and adaptive outer backticks) and teach the structured-call lane to accept `` ```json `` alongside `` ```yaml `` — or offer an explicit operator presentation choice (`json` vs real `yaml`).
- [ ] Design frame: define staged tool calls as three aliasing partial views over `events.jsonl` (operator view in `session.md`, LLM view in `llm-input`, comms view on the wire), bound by `GetPut`, `PutGet-by-meaning`, and a faithfulness gate on edits.
- [ ] Future follow-on spike: explore a human-shaped operator view (signature line + typed inline scalars + adaptive syntax-highlighted body fences) backed by round-trip tests and explicit opaque carriers only where needed.

## Out of Scope

- Requiring stateless byte-for-byte bijection across operator, LLM, and comms views.
- Changing non-native `text-callable` YAML authoring syntax.

## Acceptance Criteria

1. Staged native tool calls no longer emit JSON under a `yaml` fence label, and outer backtick length adapts to inner runs.
2. Operator, LLM, and comms view responsibilities and `GetPut` / `PutGet-by-meaning` / faithfulness-gate contracts are captured cleanly for follow-on implementation slices.
