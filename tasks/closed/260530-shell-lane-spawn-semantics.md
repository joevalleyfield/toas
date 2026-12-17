Filed as: 660-shell-lane-spawn-semantics-unification-follow-up
FKA: 660-shell-lane-spawn-semantics-unification-follow-up
AKA: shell spawn; lane semantics; stdin policy
Legacy index: 660

keywords: runtime, hardening, parked, compatibility, shell, spawn

# Shell Lane Spawn Semantics Unification

Track and defer a focused cleanup to eliminate unintended behavior differences between assistant and user shell execution lanes by centralizing spawn semantics behind explicit policy flags.

## Why

Recent investigation under `571` found a deterministic lane split:
- Assistant lane shell calls could hang for commands like `rg ...` when no explicit path was provided.
- User lane calls for the same command shape completed immediately.

Root cause was implicit stdin inheritance from different runtime call chains. Assistant lane inherited a non-terminal stdin context that allowed stdin-reading behavior; user lane did not present the same effective stdin mode.

Immediate mitigation is landed (`stdin=subprocess.DEVNULL` for assistant lane subprocess launch), but the deeper issue remains: lane behavior divergence is still partly driven by call-chain transport context instead of explicit policy.

## Scope

- Document current spawn semantics for user vs assistant shell execution:
  - stdin/stdout/stderr bindings
  - env normalization and overrides
  - timeout behavior
  - streaming vs buffered execution
- Design a shared shell spawn launcher seam used by both lanes.
- Keep lane differences explicit and policy-driven only (authorization, cwd limits, timeout caps, env restrictions).
- Preserve current user-facing contracts while removing implicit fd inheritance differences.
- Add regression coverage asserting parity for non-policy behavior across lanes.

## Non-Goals

- Broad tool-policy redesign.
- Reworking transcript/result projection formats.
- Large runtime ownership refactors outside this shell seam.

## Done When

- A shared spawn seam is adopted by both user and assistant shell paths.
- Non-policy lane parity tests cover stdin-sensitive commands (including ripgrep call shapes without explicit search paths).
- Any intentional lane difference is documented as explicit policy, not transport inheritance.

## Notes

- This is intentionally deferred. The tactical fix is sufficient for now, and this issue exists to avoid losing the architectural cleanup.
- 2026-05-30 streaming follow-through (571 contract intent):
  - We confirmed a protocol-semantics regression where daemon async stdout was being emitted unconditionally as `llm_delta` (`lane=llm_answer`) before tool parsing, causing mixed-lane stream payloads.
  - That mixed raw channel obscured tool-lane deltas in Vim and created subscribe/watch ambiguity when chunk-only progression occurred without explicit event progression.
  - Landed cleanup:
    - Removed unconditional raw stdout -> `llm_delta` emission in daemon async runner.
    - Kept only source-anchored semantic emission paths:
      - llm callbacks -> `llm_*` lane/phase events
      - tool/result parse path -> `tool_progress`/`tool_done`
    - Host subscribe now projects daemon chunk progression into push-event deltas for compatibility transport continuity, while semantic lane separation is preserved at source.
  - Outcome: tool streaming resumed in Vim on real repro path after source cleanup.
- 2026-12-17 spawn semantics unification:
  - **Shared spawn launcher seam** (`src/toas/tools_cluster/shell_streaming.py`):
    - Introduced `ShellSpawnSpec`, `build_popen_kwargs`, `build_captured_run_kwargs`, and `spawn_shell_process` so all three execution modes (streaming `Popen`, live-time-limit captured `Popen`, and synchronous captured `subprocess.run`) enforce identical non-policy spawn invariants: explicit `stdin=DEVNULL` when no `input` is supplied (never inheriting parent stdin fd), explicit UTF-8 byte piping when `input` is supplied, binary pipe I/O (`text=False`), explicit `cwd`, and explicit complete `env`.
  - **Explicit lane policy table** (`src/toas/tools_cluster/shell_ops.py`):
    - Declared `ShellLanePolicy` and `SHELL_LANE_POLICIES` (`assistant` vs `user`) as the explicit policy boundary for `default_timeout_s` (`5` vs `None`), `restrict_cwd_to_workspace` (`True` vs `False`), `enforce_command_grants` (`True` vs `False`), `stream_stdout_override` (`None` vs `True`), and `record_diagnostics` (`True` vs `False`).
  - **Unified env override & unset semantics**:
    - Extracted `_apply_env_overrides` and routed both caller `env` and `current_environment_overrides()` through it in `prepare_launch`.
    - Updated `run_user_shell` to pass `env_overrides` directly into `run_subprocess` -> `prepare_launch`, fixing a silent divergence where `env_overrides={"VAR": None}` previously copied `os.environ` in `build_env_with_overrides` and then had `VAR` restored when `prepare_launch` merged `os.environ` back in. Windows case-insensitive override/unset handling now applies identically across both lanes.
  - **Regression coverage** (`tests/test_shell_lane_spawn_parity.py`):
    - Added lane-parity tests covering explicit `ShellLanePolicy` / `ShellSpawnSpec` contracts, stdin EOF behavior across assistant (captured, streaming, live-time-limit) and user (streaming, redirected) lanes, real `rg` without an explicit search path across `exec` / `shell_script` / user lanes, explicit LF-preserving stdin payloads, and env override/unset parity (including Windows case-insensitive unset).
  - **Verification**:
    - `targeted_coverage.py` on `toas.tools_cluster.shell_ops` and `toas.tools_cluster.shell_streaming`: **100.00%** (721/721 stmts, 378 passed, 8 skipped).
    - `uv run ruff check src tests`: passed.
    - `uv run mypy`: passed (208 source files).
    - `uv run python scripts/check_metrics.py`: passed (650 grandfathered entries, debt 459.72).
