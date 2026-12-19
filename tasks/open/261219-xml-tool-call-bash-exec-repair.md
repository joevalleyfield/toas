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
