Filed as: 261204-skill-delegated-isolated-inference
FKA:
AKA: skill-delegated isolated inference worker
Legacy index:

keywords: active, feature, skills, delegation, inference-worker, context-isolation, permissions, handoff

Related: `261106-standard-agent-skills-integration`; `261106-skill-specialization-and-script-distillation`; `260509-multi-operator-orchestration`; `260626-transcript-parallelism-design-pressures`; `260626-events-jsonl-multiplicity-and-merge-provenance`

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
- The worker starts with an isolated conversation state: parent transcript,
  journal, and prior turns are omitted from the initial prompt. Nested
  delegation and recursive stepping are prohibited.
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

## Settled Design Decisions (Slice 1)

1. **D1. Invocation shape (`decided` — Slice 1)**:
   - Expose a dedicated `delegate_skill` tool in `src/toas/tools.py` (`REGISTRY["delegate_skill"]`) while preserving `skill` / `activate_skill` untouched as synchronous in-thread guidance loaders.
   - Extend `Skill` in `src/toas/skills/discovery.py` with `SkillDelegationMetadata(delegatable=True, allowed_tools=(), max_turns=None)` parsed from optional frontmatter keys (`delegatable`, `allowed_tools`, `max_turns`). Setting `delegatable: false` opts a skill out of delegation (returns terminal `blocked`).
2. **D2. Context packet schema (`decided` — Slice 1)**:
   - `delegate_skill` takes explicit `task` (required), optional `inputs` (JSON-sanitized mapping), and optional `context_files` (workspace-relative paths or `{path, start_line, end_line}` range selectors).
   - Packet text is sanitized (control characters stripped, bounded length) and workspace-bounded. The initial packet excludes implicit parent history. Subsequent file reads follow workspace authority.
3. **D3. Worker trace persistence (`decided` — updated in Slice 2)**:
   - Each run gets a unique `run_id` (`dsw_<12 hex>`) and returns a compact structured `tool_result` handoff (`status`, `summary`, `outputs`, `turns_used`, `allowed_tools`, `diagnostics`, and optional `trace_path`).
   - Internal worker turns stay out of parent `events.jsonl` and `session.md`. When `.toas/` is present (or when `persist_trace=True` is passed explicitly; suppressible with `persist_trace=False`), an append-only LF JSONL trace is persisted at `.toas/delegations/<run_id>.jsonl` recording `start`, per-turn `turn` (request summary, response, tool outcomes/errors), and terminal `handoff`, referenced by `trace_path` + `run_id` in the returned `tool_result`.
4. **D4. Write isolation (`decided` — Slice 1)**:
   - Slice 1 defaults to read-only: the hard ceiling is `READ_ONLY_DELEGATION_TOOLS = {"read_file", "search", "find", "get_structure", "code_survey"}`, monotonically narrowed by `parent_allowed_tools`, `skill.delegation.allowed_tools`, and caller `allowed_tools`. Disallowed tools are stripped at policy resolution and rejected without execution if emitted by the worker model. Write-capable delegation (scoped path writes or `jj` scratch worktrees) is deferred to Slice 2.

## Progress & Slice 1 Implementation (2026-12-17)

- [x] Document current `skill` baseline and mismatch in codebase.
- [x] Define R1–R7 requirements and settle Slice 1 design decisions (D1–D4).
- [x] Implement Slice 1 (explicit `delegate_skill` boundary + isolated read-only inference worker):
  - `src/toas/skills/discovery.py`: added `SkillDelegationMetadata` (`delegatable`, `allowed_tools`, `max_turns`) and `_parse_delegation_metadata`.
  - `src/toas/runtime/delegated_skill_worker.py`: implemented isolated worker (`run_delegated_skill`, `run_delegate_skill_tool`, `resolve_delegation_policy`, `parse_context_packet`, `build_worker_messages`, `delegated_model_runner`) reusing `toas.llm.call_backend`, `toas.graph.extract_plan`, and `toas.tools` read-only execution with explicit terminal states (`completed`, `blocked`, `failed`, `timed_out`).
  - `src/toas/tools.py`: wired thin `REGISTRY["delegate_skill"]` dispatch.
  - `src/toas/capability_prompts.py`: added `delegate_skill` summary/shape hint (and converted `tool_summary` / `_tool_shape_hint` to lookup tables, resolving 6 metric entries).
  - Tests: `tests/test_delegated_skill_worker.py`, `tests/test_skills_discovery.py`, `tests/test_skills_tools.py` (100.00% coverage across touched modules; 310 tests passing across skill/tool/prompt suites; `ruff` and `mypy` clean; end-to-end rendered `tool_result` inspected).
- [x] Implement Slice 2 (durable worker trace persistence + `capability_help` discoverability):
  - `src/toas/runtime/delegated_skill_worker.py`: added append-only LF JSONL trace persistence under `.toas/delegations/<run_id>.jsonl` (`_TraceWriter`, `_resolve_trace_writer`, `DelegationPolicy.persist_trace`, `DelegatedWorkerResult.trace_path`), auto-enabled when `.toas/` exists and explicitly toggleable via `persist_trace`, recording `start`, per-turn `turn` (bounded request summary, response, tool outcomes/errors), and terminal `handoff` without touching parent `events.jsonl` or `session.md`.
  - `src/toas/assets/help/delegate_skill.yaml` & `src/toas/tools_cluster/capability_help_ops.py`: added packaged `delegate_skill` help asset documenting the delegation contract, read-only tool ceiling, context packet schema, budget/terminal states, and `run_id`/`trace_path` handoff; converted `tool_summary` and static tool detail branches to lookup tables (resolving 5 Pylint metric baseline entries).
  - Tests & verification: added public-seam tests in `tests/test_delegated_skill_worker.py` and `tests/test_tools_capability_help_ops.py` (100.00% coverage across both touched modules, 479/479 statements; 241 tests passing across skill/tool/help suites; `ruff` and `mypy` clean; end-to-end rendered `tool_result`, `.toas/delegations/<run_id>.jsonl`, and `capability_help("delegate_skill")` inspected).
- [x] Slice 3a: resolve the active workspace/session model route and intersect the read-only worker tools with explicit parent `hidden_tools`, skill metadata and caller selection. Enforce the active skill allowlist/denylist. `profile` and `lane` remain advertisement choices. Verified configured endpoint/target/model/key and transcript `/endpoint`/`/model`, hidden tools and skill lists through normal step and direct plan tests; 5,256 tests, 47 skips, 100% coverage, 17 acceptance scenarios, Ruff, mypy, workboard and design metrics passed.
- [x] Slice 3b disposition (operator-confirmed, 2026-12-18): **Dropped** as a filesystem-read-ban blocker. R2 is about **prompt/context isolation** (not implicitly injecting parent turns into the worker's initial prompt, which already holds) plus an implementation-level **recursion guard** (preventing unbounded nested delegation or stepping the active session)—not an adversarial symlink/`rg` filesystem ban on reading `session.md` or `events.jsonl`.
- [x] Slice 3c: write-capable delegation in current and isolated workspaces, with effective policy integration, recursion guard, and explicit artifact handoff.

Decided (cycle): `write_enabled: true` plus explicit `allowed_tools` enables file tools and `exec`, intersected with parent hidden tools, skill metadata, and caller choices. `workspace` may point to an existing directory within the parent write authority, such as a separately provisioned jj workspace. It defaults to the current workspace. The handoff reports the execution workspace and file-tool artifact paths; shell artifacts are declared in worker outputs. Parent executable grants are retained. File-tool writes to the active transcript and journal are blocked, and child TOAS CLI invocation and nested delegation are rejected. An executable granted by the parent retains its usual side-effect authority.

Verified through normal CLI `step --session active.md` with a controlled model route in both workspace modes: the worker wrote `task.md`, the result included its workspace and artifact, a custom transcript write and a nested delegation were rejected, the initial request omitted the parent canary, and parent durable history had one delegation result with a separate trace. Direct-plan verification confirmed parent-hidden tools and executable grants and the child CLI recursion guard.

Remaining R4/R6 obligation: existing timeout checks occur between worker turns and after inference returns; hard request cancellation and independent output-token budgets remain unimplemented. Keep the task open until those terminal semantics are settled.

## Slice 3c current scope (operator-confirmed 2026-12-18)

R2 concerns initial inference isolation and preventing recursive execution.
Ordinary filesystem access follows explicit workspace policy. An earlier probe
showed that reading a custom transcript through a symlink could expose parent
text on later worker turns; the operator explicitly dropped a read-ban as a
requirement. Active transcript and journal writes through file tools remain
protected. Workspace isolation refers to the location of edits and is a separate
choice from initial model context.

## Workspace mode decision (2026-12-17)

Operator-confirmed: support both shared current-workspace execution for routine
work such as recording a task, and isolated workspace execution when the work
warrants it. Workspace isolation and inference/context isolation are independent
choices. Both modes retain the requirements for explicit authority, narrowed
permissions, bounded execution, and a durable handoff. The choice of workspace
mode belongs to the contract for the delegated work.

The June 26 architecture tasks capture the broader coordination and history
problem behind this feature. See
`260626-transcript-parallelism-design-pressures` for bounded child work and
coordinator visibility, and `260626-events-jsonl-multiplicity-and-merge-provenance`
for separately durable histories and provenance. The current delegated worker
already returns a bounded result and optional trace reference; a workspace
handoff does not by itself require merging worker message histories. Revisit
journal integration when a concrete worker continuation or history-import
workflow calls for it.

## Out of Scope

- Implicitly sharing full parent conversation history with delegated workers.
- Unbounded autonomous loops or hidden background execution outside durable
  TOAS history/control semantics.

## Acceptance Criteria

1. Design contract (R1–R7) and decisions (D1–D4) are agreed and unambiguous.
2. Follow-on implementation tasks are opened with clear runtime/policy/tool
   ownership, bounded scope, and 100%-coverage test stories.
