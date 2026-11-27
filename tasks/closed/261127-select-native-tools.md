Filed as: 261127-select-native-tools
FKA:
AKA: native advertisement selection
Legacy index:

keywords: runtime, implementation, active, native, tooling
Parent: `260803-tool-intent-ingress-separation`

# Select registry tools for native advertisement

The first live probe used echo. The operator flagged that its choice was
hard-coded into product configuration. Accept an explicit list of registry
tool names and intersect it with effective profile visibility. Default to no
schemas and continue honoring existing native_echo opt-ins. Derive schemas
from registry argument metadata. Preserve inbound staging, execution
authority, and separate operator steps.

Verify actual request and audit fields for multiple selections, including a
visible tool other than echo and an excluded tool.

## Completion evidence

Closed 2026-11-27. The new list takes precedence over the shipped echo
boolean, including when the list is empty. Tool filtering uses the same
profile and hidden-tool settings as the textual capability catalog. Sent
schemas and their config source remain in the model-call audit.

- Live JSON and SSE against local llama.cpp Qwen3.8-27B selected
  `read_file, search` in the core profile and hid `search`. Both captured
  requests sent only `read_file` with typed arguments and `tool_choice: auto`.
  Each first step staged one editable native call and kept the matching
  audit fields. Each second step returned the fixture content and wrote
  one request and result without another inference.
- CLI wire tests also covered multiple advertised tools, duplicate and
  hidden selections, the disabled default, the legacy opt-in, an empty
  override, unsupported transport, and provider error audit.
- 4,238 tests passed, 9 skipped, 100.00% statement coverage. All 17
  acceptance scenarios, Ruff, and mypy passed.
