Filed as: 261204-skill-delegated-isolated-inference
FKA:
AKA: skill-delegated isolated inference worker
Legacy index:

keywords: active, feature, skills, delegation, inference-worker, context-isolation, permissions, handoff

Related: `261106-standard-agent-skills-integration`; `261106-skill-specialization-and-script-distillation`; `260509-multi-operator-orchestration`

# Skill-delegated isolated inference worker

## Intent

Allow a skill invocation to delegate a bounded task to an isolated inference worker with a curated context packet, explicit permissions, and structured handoff.

## Context & Motivation

Currently, invoking `skill` or `activate_skill` (`src/toas/tools.py`,
`src/toas/skills/runtime.py`) is a synchronous, single-turn text loader:
`activate_skill()` reads `SKILL.md`, formats `Scope`, `Source`, `Aliases`,
`Companion Scripts`, and `Invocation Arguments`, and returns the full
instructions in `content` to the parent conversation.

When a caller or model passes a prose task in `arguments` (for example, asking
`record-task` to inspect repo conventions, update an open task file, and sync
the workboard), `skill` simply echoes `Invocation Arguments` above
`## Instructions` back into the main thread. The main assistant still has to
read the instructions and execute every step in the primary conversation's
reasoning budget.

Distinguishing **skill guidance activation** from **isolated inference
delegation** lets a bounded task be handed off to a separate inference worker
with a curated context packet, explicit workspace/tool permissions, and a
structured return contract—without consuming the main thread's reasoning budget
or exposing uncurated parent-thread context.

### Current Codebase Baseline (Observed 2026-12-04)

- `src/toas/skills/runtime.py` (`activate_skill`, `render_skills_catalog`):
  loads `SKILL.md` into the parent `tool_result` only; no worker execution.
- `src/toas/skills/discovery.py` (`Skill`): parses `name`, `description`,
  `aliases`, `metadata`, and `scripts`; no delegation mode, permission profile,
  or return contract fields.
- `src/toas/tools.py` (`_run_skill`, `REGISTRY["skill"]` /
  `REGISTRY["activate_skill"]`): accepts `name` and `arguments: str`; no
  context-packet, budget, or permission parameters.
- `src/toas/capability_prompts.py`: advertises `skill`/`activate_skill` purely
  as `"activate an agent skill on-demand to load its instructions and companion scripts"`.
- `src/toas/runtime/async_step_runtime_worker.py`: runs async `step` for the
  main session, not an isolated delegated sub-worker.

## Requirements

### R1. Guidance Activation vs. Delegated Execution Boundary
- Preserve existing in-thread `skill` / `activate_skill` guidance activation.
- Provide an explicit, unambiguous contract for delegated execution so callers
  and models never confuse loading procedural instructions with spawning an
  isolated worker.

### R2. Curated & Sanitized Context Packet (No Implicit Parent Leakage)
- The worker starts from an isolated conversation state with **no** implicit
  access to parent `events.jsonl`, `session.md`, or prior turns.
- Context passed to the worker must be explicitly selected and sanitized before
  delegation (e.g., task brief/arguments, explicit file/range references or
  snippets, structured inputs).

### R3. Explicit Workspace & Tool Permissions
- Each delegated invocation must specify (or resolve from skill + policy) an
  explicit capability set: allowed tools, path read/write scope, and shell
  command policy.
- Effective worker permissions must be **narrowed** against the parent's
  effective policy (never privilege escalation).

### R4. Bounded Scope, Budget & Completion Contract
- The worker runs under its own inference/turn/token/timeout budget,
  independent of the parent step's `max_turns` and context window.
- Completion criteria and terminal states (`completed`, `blocked`, `failed`,
  `cancelled`, `timed_out`) must be explicit.

### R5. Structured Artifact & Result Handoff
- The worker returns a compact, structured `tool_result` to the parent:
  outcome status, concise summary, created/modified artifact paths, structured
  output fields (when declared), and bounded diagnostics.
- Full internal worker turns/reasoning remain isolated from the parent
  transcript.

### R6. Durable History, Provenance & Failure/Cancellation Semantics
- Parent `events.jsonl` records the delegation `tool_request` and `tool_result`
  (including worker run/provenance ID if a separate worker trace is retained)
  without polluting parent message-event numbering.
- Worker failure, timeout, or cancellation must return an explicit failure/partial
  outcome to the parent without corrupting parent transcript alignment or
  silently retrying side effects.

### R7. Domain Ownership (`docs/runtime-ownership.md`)
- Skill discovery/frontmatter parsing stays in `src/toas/skills/`.
- Isolated worker orchestration belongs in a focused `src/toas/runtime/`
  module (not in `tools.py` or `step.py`).
- Permission narrowing belongs in Effective Policy And Authority (`config.py` /
  policy reducers).
- Model calls reuse `src/toas/llm.py` transport without duplicating provider
  shaping/audit logic.

## Open Design Decisions

Before opening implementation follow-ons, settle:

1. **D1. Invocation shape**: Separate tool (e.g. `delegate_skill`), an explicit
   `skill(..., delegate=True)` parameter, or skill frontmatter-declared
   `execution: isolated` / `delegatable: true`?
2. **D2. Context packet schema**: How are selected inputs passed (inline
   text/structured dict, workspace path/range selectors, or both) and what
   sanitization/redaction hook applies?
3. **D3. Worker trace persistence**: Ephemeral in-memory run with durable parent
   `tool_result` summary vs. separate worker artifact/sub-journal referenced by
   run ID?
4. **D4. Write isolation**: Direct workspace writes under scoped path
   permissions vs. isolated scratch/worktree (e.g. `jj` workspace) with
   explicit merge/handoff?

## In Scope (Requirements Parent)

- [x] Document current `skill` baseline and mismatch in codebase.
- [x] Define R1–R7 requirements and open design decisions (D1–D4).
- [ ] Settle D1–D4 with operator and split into bounded implementation
  follow-on tasks.

## Out of Scope

- Implicitly sharing full parent conversation history with delegated workers.
- Unbounded autonomous loops or hidden background execution outside durable
  TOAS history/control semantics.

## Acceptance Criteria

1. Design contract (R1–R7) and decisions (D1–D4) are agreed and unambiguous.
2. Follow-on implementation tasks are opened with clear runtime/policy/tool
   ownership, bounded scope, and 100%-coverage test stories.
