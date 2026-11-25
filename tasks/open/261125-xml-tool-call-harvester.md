# 261125-xml-tool-call-harvester

Filed as: 261125-xml-tool-call-harvester
FKA:
AKA: qwen xml tool_call harvester; xml tool call extraction
Legacy index:

## Goal

Harvest XML `<tool_call>` blocks emitted literally in assistant responses (such as Qwen `<tool_call><function=read_file><path>...</path></function></tool_call>` and `<parameter=...>` variants) into executable TOAS tool plans during frontier intent arbitration and `/extract`.

## Acceptance Criteria

- Extract `<tool_call>` blocks with `<function=name>` using either `<key>value</key>` or `<parameter=key>value</parameter>` arguments, plus JSON-bodied `<tool_call>` blocks and untagged `<function=shell>` scripts.
- Ignore `<tool_call>` blocks inside markdown fences or `[[inert]]` regions.
- Wire extraction into `intent_arbitration_edges._plan_candidates_from_content` and `frontier_resolution.extract_frontier_assistant_candidates`.
- Verify 100% coverage on the new module and passing targeted tests, plus end-to-end verification against the `read_file` call shape from `~/Documents/.toas/session-261125-1254-heartbeat.md`.

## Progress

- Implemented `src/toas/runtime/xml_tool_call_lanes.py` and wired it into `intent_arbitration_edges.py` and `frontier_resolution.py`.
