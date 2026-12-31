Filed as: 261230-mcp-bounded-dispatch
FKA:
AKA: MCP action authority
Legacy index:
keywords: runtime, implementation, follow-on, correctness, mcp, policy, authority
Parent: `261229-toas-mcp-server-adapter`
Depends on: `261230-mcp-workspace-inspection`

# Dispatch bounded TOAS work over MCP

## Intent

Let an external client submit and observe a bounded local model task in
the pinned workspace. Start with one policy-gated delegation or step and
its cancellation path. Trace authority from admission through execution,
continuation and recovery before choosing the public operation.

## Acceptance

Exercise the actual host and external client. A permitted request yields
an inspectable outcome and durable records. A denied or unavailable
policy fails closed and exposes the block for human review. Check direct
shell shorthand, `USER /run`, approval, existing grants, edited plans and
automatic continuation for bypasses. Keep human authority explicit.
Bound the run and verify cancellation ownership and clean EOF teardown.
Resolve any new authority decision with the operator before enabling it.

## Delivered

Added policy-gated bounded task dispatch (`toas_offline_run`), status polling (`toas_run_status`), and cancellation (`toas_cancel`) to `toas mcp serve`, backed by runtime admission, policy-gated execution, and process-owned run tracking:

- **Runtime admission and dispatch ownership (`src/toas/runtime/mcp_dispatch_admission.py`, `src/toas/runtime/mcp_dispatch.py`, `src/toas/operator_api.py`, `src/toas/mcp.py`):**
  - Pinned-workspace admission requires valid, non-symlink, regular single-link `.toas/policy.py` (or workspace-confined `runtime.policy_module`); missing, malformed, or escaping policies fail closed and persist a durable `policy_unavailable` Layer-3 block to `events.jsonl` without invoking the model.
  - Bounds `max_turns` (`1..8`, default `4`), restricts optional `session_path` to clean direct `.toas/<name>.md` files (defaulting to `.toas/mcp-<run_id>.md`), rejects control/slash-spoofing payloads, tracks server-owned active runs via `AsyncRun`, refuses to cancel runs owned by other processes, and cancels owned active runs + child process groups on stdin EOF.
- **Policy-gated execution & bypass resistance (`src/toas/runtime/policy_loader.py`, `src/toas/runtime/delegation_guard.py`, `src/toas/runtime/step_options.py`, `src/toas/runtime/frontier_user_execution.py`, `src/toas/runtime/frontier_consequences.py`, `src/toas/runtime/frontier_plan_execution.py`, `src/toas/runtime/step_runtime.py`, `src/toas/runtime/offline_runner.py`, `src/toas/cli_session_commands.py`, `src/toas/tools.py`, `src/toas/tools_cluster/execution.py`):**
  - Enforces strict workspace-confined policy loading, disables `$ ...`, `USER /run`, slash commands, `/approve`, `/decision allow`, `/shell allow`, `/env use|set`, `/state`, `/step N`, session shell grants, transcript environment modifiers, writes to `.toas/` outside `.toas/scratch/`, and `procedure` policy bypasses under `policy_gated=True`.
  - Pauses on denied model tool requests with a durable Layer-3 `block` observable via `toas_run_status` / `toas://board` for explicit human CLI review (`toas offline resume`), without exposing `toas_offline_resume` or automatic continuation over MCP.
- **Docs & verification (`docs/capabilities.md`, `tests/test_mcp.py`, `tests/test_mcp_dispatch.py`, `tests/test_mcp_dispatch_unit.py`):** Documented bounded MCP dispatch and added end-to-end stdio subprocess + SSE host tests and unit coverage across admission, bypass resistance, `.toas/` write protection, turn limits, cancellation ownership, and EOF teardown.

## Release Note

`toas mcp serve` now supports bounded, policy-gated task dispatch via `toas_offline_run`, live and durable status inspection via `toas_run_status`, and server-owned run cancellation via `toas_cancel`. Runs fail closed when `.toas/policy.py` is absent or invalid, block human-only shell/environment/approval bypasses, pause on denied commands for explicit human CLI `toas offline resume` review, and clean up active child process groups on EOF.
