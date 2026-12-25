Filed as: 261225-ingress-blocked-channel-and-authority-conformance
FKA:
AKA: blocked channels; executable fences; explicit user authority; shared conformance
Legacy index:

keywords: runtime, implementation, historical, contract, ingress, authority, parity

Parent: `260803-tool-intent-ingress-separation`
Depends on: `261224-independent-tool-ingress`; `261225-preserve-continued-plan-progress`

# Compare blocked native channels, executable fences, and explicit user authority

## Intent

Verify and reconcile conformance across TOAS ingress and authority boundaries
for the same underlying action from `session.md` through `events.jsonl` and
the next model request (`toas llm-input --envelope` / `llm_call.payload`):

1. **Blocked native channels and executable text alternatives**:
   - Native channel blocked/suppressed via `capability_advertisement.lane`
     (`text-callable` / `none`), `extraction.model_tool_acceptance` (`text` /
     `none`), empty `native_tools`, or a provider HTTP 400 rejecting native tool
     schemas followed by explicit text fallback.
   - Equivalent text encodings (`yaml`, `json` / `json exec`, `python exec
     toolset=toas`, XML `<tool_call>`, `bash exec`, `python exec` fences).
   - Compare staging vs inertness, suppression/fallback diagnostics, and
     next-request projection (textual vs correlated native).
2. **Assistant grants vs explicit user authority**:
   - Compare allowed and grant-gated/workspace-bounded actions across assistant
     turns (native `exec`/`shell_script`, YAML/JSON/toolset/XML, `bash exec` /
     `python exec`, `/run pN --bounded`, `toas flip-view`) and explicit user
     authority (`USER` `$ ...`, `USER` `bash exec` / `python exec`, `USER`
     `json exec` / `yaml`, `USER /run pN`, `CONTROL /run pN`).
   - Verify source attribution, normalized operands, authority/grant enforcement,
     first-failure / denial recovery and retry authority, durable
     `tool_request`/`tool_result`/`command_request`/`command_result` records,
     and next-request projection.

## Findings and fixes

### 1. Blocked native channels & text alternatives

Fresh `TOAS_RPC_MODE=off` CLI probes across loopback OpenAI Chat Completions,
OpenAI Responses, and Gemini REST endpoints confirmed:

- `lane = "text-callable"` / `"none"` sends no `tools` (`mode = "NONE"` on
  Gemini REST); `lane = "native"` with `native_tools = []` fails pre-connect
  with an explicit permanent `llm_call` error; HTTP 400 rejecting native tool
  schemas records a permanent `llm_call` failure without mutating the transcript
  so switching to `lane = "text-callable"` + `model_tool_acceptance = "text"`
  issues a clean schema-free request on re-step.
- Under `model_tool_acceptance = "text"`, `yaml`, `json exec`, `python exec
  toolset=toas`, XML `<tool_call>` (including malformed XML fence repair),
  `bash exec`, and `python exec` all stage and execute equivalently, while plain
  `json` fences stay inert. Under `none`, all active forms (and competing text
  under `native`) wrap in `inert` with explicit `# [IGNORED]` diagnostics.
- Only advertised native calls accepted under `both`/`native` set
  `native_tool_round_trip = true` and correlate into `role: tool` /
  `function_call_output` / `functionResponse`; unadvertised native calls,
  text-accepted replies, and language fences stay textual.

### 2. Assistant grants vs explicit user authority (2 conformance defects fixed)

- **Single-command `TOAS:CONTROL` command audit (`src/toas/runtime/session_step_edges.py`)**:
  `stitch_frontier_records()` previously gated single-operator-command
  persistence on `frontier["role"] != "user"`, so `## TOAS:CONTROL\n\n/run p1`
  and `/run p1 --bounded` persisted the `control` message and projected
  `### RESULT` under `## TOAS:USER` without writing `command_request` /
  `command_result` records (even though multi-command `TOAS:CONTROL` turns
  wrote them). Updated to allow `{"user", "control"}`.
- **Disallow frontier `toas flip-view` parity (`src/toas/runtime/disallow_frontier_views.py`)**:
  - Auto-staged single-call shell disallow turns (`$ ...` or `yaml` emitted for
    native `exec`/`shell_script`, authored `yaml`, `json exec`, `python exec
    toolset=toas`, and XML `<tool_call>`) previously failed `toas flip-view`
    with `cannot flip an edited disallow turn without discarding changes`.
    Unmodified auto-staged disallow turns now flip cleanly across `run`,
    `grant-session`, `grant-workspace`, `edit`, and `bounded` while edited turns
    still reject.
  - `.toas/policy.py` executable-grant denials (`disallows runtime: ... (grant
    policy ...)`) previously missed `_preceding_disallow_result()`, causing
    `toas flip-view` to fall back to the assistant turn and `toas flip-view
    bounded` to fail. Policy denials now cycle `run -> bounded -> edit` and
    reject `grant-session`/`grant-workspace` with an explicit diagnostic
    (matching LSP code actions).
- **Verified authority & recovery alignment**:
  - Direct `USER` turns (`$ ...`, `bash exec`, `python exec`, `json exec`,
    `yaml`, `python exec toolset=toas`, XML `<tool_call>`) execute with
    unbounded user authority (`origin_role="user"`, bypassing shell grants,
    `.toas/policy.py`, and workspace/timeout bounds).
  - `USER /run pN` and `CONTROL /run pN` execute shell calls with user authority
    and bypass `.toas/policy.py` for executable scripts while keeping workspace
    bounds and assistant timeouts on non-shell calls; `/run pN --bounded`
    retains workspace/timeout bounds while authorizing commands and executables
    and preserves `--bounded` across remaining tail references.

## Verification

- `tests/test_staged_call_views.py`, `tests/test_lsp_adapter.py`, and
  `tests/test_cli.py` cover auto-staged disallow flipping, `.toas/policy.py`
  disallow cycling and LSP actions, `TOAS:CONTROL /run` durable
  `command_request`/`command_result` persistence and `llm-input` projection,
  and native shell disallow flipping to `--bounded`.
- Fresh CLI probes re-verified `CONTROL /run` (plain and `--bounded`), native
  `shell_script` disallow flipping, and `.toas/policy.py` disallow flipping.
- Full `./scripts/check.sh` passed with 100.00% coverage, acceptance tests,
  `ruff`, `mypy`, workboard invariants, and design-metrics ratchet.

## Release Note

`toas flip-view` now flips unmodified auto-staged disallow turns (including
native and structured tool-call shell denials) and `.toas/policy.py` grant
denials, and single-command `TOAS:CONTROL` turns such as `CONTROL /run` now
record durable `command_request` and `command_result` entries alongside
`TOAS:USER`.
