Filed as: 261219-xml-tool-call-bash-exec-repair
FKA:
AKA: malformed xml tool_call bash exec repair; qwen xml fence misfire
Legacy index:

keywords: runtime, investigation, active, usability, transcript

Related: `260803-tool-intent-ingress-separation`; `260412-json-callable-lane-parser-and-policy`

# Repair/Normalize Malformed `<tool_call><function=bash exec>` Misfires

## Intent

When a local model in `code-fences` mode slips into malformed XML tool-call
syntax with a fence verb in `<function=...>`, provide a clean, invariant-safe
recovery path that turns the misfire into valid ` ```bash exec ` fence syntax
without silently mutating prior durable history or breaking transcript supremacy.

## Observation

Observed in `/Users/tim/Documents/Projects/transcript-tree/.toas/session-261219-0805-day-resolution-timing.md`
with `Qwen 4 A3B Q8_K_XL` at 24.6k context:

1. Mashed verb with omitted opening `<parameter>` tag:

   ```xml
   <tool_call>
   <function=bash exec>
   head -50 README.md
   </parameter>
   </function>
   </tool_call>
   ```

2. Dropped closing `>` and backtick close:

   ```text
   <tool_call>
   <function=bash exec sections=xtrace
   grep -rn "group" src/transcript_tree/toas_config.py
   cat src/transcript_tree/toas_config.py | head -30
   ```
   ```

Neither matches `src/toas/runtime/xml_tool_call_lanes.py` or markdown fence
extraction, so TOAS treated the turn as plain assistant prose and projected a
blank `## TOAS:USER` turn.

## Design Question to Settle

Operator preference in intake: normalize the projected assistant turn into a
valid ` ```bash exec ` fence so the model sees clean fence syntax going forward.

Reconcile how this fits TOAS invariants:
- Never mutate `session.md` silently behind the operator's back or mutate prior
  durable history.
- Distinguish:
  1. **Generation-time projection normalization** (raw model text retained in
     `llm_call`; projected `## TOAS:ASSISTANT` output emits normalized
     ` ```bash exec ` fence for the operator to adopt/step), and
  2. **Frontier repair / `/extract`** when an unexecuted malformed `<tool_call>`
     turn is already present in `session.md` (emitting an explicit repair turn
     or `/extract` projection without mutating prior aligned entries).

## Resolution (2026-12-19)

Settled and implemented both recovery paths in accordance with TOAS invariants:

1. **Shared XML fence-verb misfire normalizer (`src/toas/runtime/xml_tool_call_lanes.py`)**:
   - `extract_malformed_xml_fence_repairs` and `normalize_xml_fence_tool_calls`
     detect unprotected `<tool_call>` blocks whose `<function=<lang> <verbs> [attrs...]>`
     header specifies a known fence language (or `runtime=...`) and fence verb
     (`exec`, `write`, `replace`).
   - Handles omitted opening `<parameter>` + trailing `</parameter></function></tool_call>`,
     dropped `>` + stray closing backticks (` ``` `), `<parameter=...>` wrappers,
     inline/single-line forms, inner fenced blocks (here-docs) by sizing outer
     backticks dynamically, and boundary stops (`<tool_call>`, `## TOAS:`, `[[inert]]`),
     while ignoring protected markdown fences and `[[inert]]...[[/inert]]` spans.
2. **Generation-time projection normalization (`src/toas/runtime/step_generation_runtime.py`)**:
   - `GenerationRunner.build_outcome` preserves raw model text in `llm_call.response`
     (`response_content`) and passes `raw_content` to `on_llm_completion` (keeping
     streaming delta reconciliation intact), while normalizing the projected
     assistant `node["content"]` (and setting `projection_replaces_answer=True`
     when modified) across both ordinary and channel generation.
   - Normalized `## TOAS:ASSISTANT` stdout and the durable `assistant` message
     event match byte-for-byte so adopting stdout aligns cleanly via LCP on the
     next `toas step` without executing anything prematurely.
3. **Frontier repair, `/extract`, `/run`, and near-miss diagnostics**:
   - `src/toas/runtime/frontier_resolution.py` integrates repaired fence candidates
     into `extract_frontier_assistant_candidates` (defaulting to the valid
     ` ```<lang> exec ` fence in `auto` shape, or YAML/shell under `--shape`/`--verbose`).
   - `src/toas/runtime/step_runtime.py` (`_frontier_callable_near_miss_error`) emits
     an explicit `[ERROR]` diagnostic with an inert `toas-output` repair preview
     and `/extract` hint instead of a blank `## TOAS:USER` turn when stepping an
     unexecuted malformed assistant frontier.
   - `src/toas/runtime/source_reference_operations.py` points `/run` on unexecuted
     malformed XML fence-verb assistant turns to `/extract`.
   - `docs/capabilities.md` updated with a brief factual note on malformed XML
     fence-verb normalization and `/extract` repair.

## Release Note

Malformed `<tool_call><function=<lang> exec ...>` model misfires now normalize into executable Markdown fences on generation (retaining raw output in `llm_call`) and can be diagnosed on step or repaired from existing transcripts via `/extract`.
