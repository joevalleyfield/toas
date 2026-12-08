Filed as: 261204-state-step-native-tool-call-fallback
Related: `260926-state-step-requirements`, `261111-state-transition-fluidity`, `261204-state-response-diagnostics-and-prose`
keywords: state-step, tool-calls, xml, priors, llm, ergonomics

# Accept `<tool_call>` (and native tool-call priors) in state-step responses

Status: DONE

## Implementation (2026-12-08)

- `_parse_native_tool_calls` in `src/toas/runtime/state_step.py` extracts XML
  `<tool_call><function=...><parameter=...>` and JSON `<tool_call>{...}` blocks,
  defaults `state_patch={}` (or merges a companion `state_patch` object), and
  retains leading prose as `## TOAS:ASSISTANT`.
- `_format_response_preview` shows head + tail (`120 + ... + 120`) and
  `[contains <tool_call>]` when unparseable responses exceed 240 chars.
- Verified in `tests/test_state_step.py::test_parse_state_response_native_tool_call_fallback`.

## Context (observed 2026-12-04 in `brlcad`)

Modern agentically trained models (`Qwen3.8-27B`, etc.) have strong priors to
emit prose followed by `<tool_call><function=...><parameter=...>...</function></tool_call>`
blocks rather than packaging everything into a single JSON
`{"state_patch": ..., "tool_calls": [...]}` envelope.

In `brlcad/.toas/session-261204-1818-build-brlcad.md` (`run_id: 7d148ba16d0c`),
the model produced helpful prose followed by `<tool_call><function=capability_help>...`,
which `state_step` rejected with `no valid state-step JSON proposal found`
(and truncated the `<tool_call>` off the 240-char `response preview=`).

## Direction

Let the model's agentic priors work for us rather than against us:
1. **Parse `<tool_call>` blocks in `state_step`**:
   - Extract `<tool_call><function=name><parameter=k>v</parameter>...</function></tool_call>`
     (and any companion JSON `state_patch` if present, or default `state_patch={}`
     when only prose + `<tool_call>` are emitted).
   - Retain any leading prose as `## TOAS:ASSISTANT` (via the prose-retention
     path) and stage the extracted calls as `pending_tools`.
2. **Better error preview when unparseable**:
   - Surface `<tool_call>` presence / tail snippet when `content` exceeds the
     240-char preview window so failures are never opaque in the transcript.
