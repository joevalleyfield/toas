Filed as: 261221-python-toolset-recovery-fidelity
FKA:
AKA: python toolset retry and remainder
Legacy index:

keywords: runtime, implementation, active, correctness, tools

Parent: `261220-separate-operator-llm-and-comms-views-for-staged-tool-calls`

# Preserve Python toolset retry and remainder semantics

## Intent

A Python toolset call that fails must retain its typed arguments, intention and execution controls when the operator retries it or advances the staged remainder. The current parser leaves `continue_on_error` inside tool arguments, where the batch executor cannot see it, and the recovery renderer omits normalized top-level controls.

Verified on baseline `be9fb6fe` with ordinary CLI step: an assistant Python toolset batch containing a missing-file read (`max_lines=1`, `spill_mode="tail"`) followed by a write of `"````\\nvalue"` produces a retry and inert remainder using three-backtick fences. The journal places the spill settings under `args`.

## Acceptance

- Normalize executable Python call controls and preserve them on both active retry and staged remainder materialization, retaining the existing declarative call syntax and typed literal arguments.
- Size recovery delimiters for the rendered payload.
- Exercise failure, fresh-process retry and staged execution, inspecting session output, tool effects and durable journal prefix.
- Preserve transcript authority and independent native operator-view design decisions.
