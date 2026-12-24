Filed as: 261224-consolidate-step-option-threading-across-operator-api-and-cli-session-commands
FKA:
AKA: consolidate step option threading across operator_api and cli_session_commands
Legacy index:

keywords: active, refactor, runtime, metrics, burndown, boundaries

Parent: `260614-architecture-follow-through-coordination`
Related: `260627-release-process-and-weekly-release-lane`; `261223-decompose-state-step-burndown`

# Consolidate step option threading across operator_api and cli_session_commands

## Intent

Collapse duplicate 27-argument step option bags and circular state-step imports across operator_api.py, cli_session_commands.py, and runtime/step_options.py, shedding >= 11 design-metric debt points to clear the 0.0.13.0 burn-down ceiling (<= 308.73).

## Context & Motivation

`uv run python scripts/release_tripwire.py` reports repo debt at `319.58` vs. the next release burn-down ceiling `<= 308.73` (need `>= 10.85` shed), with `src/toas/cli_session_commands.py` (`20.67`, #1) and `src/toas/operator_api.py` (`18.00`, #3) at the top of the debt list:

1. **Duplicate 27–28 parameter bags and kwarg forwarding**: `operator_api.step_once`, `operator_api.step_bounded`, `cli_session_commands.run_step`, and `cli_session_commands._run_state_step` repeat the same flat `preview_*`, `stream_*`, `on_llm_*`, `on_projection_*`, and targeting parameters. `step_once` spends 26 branches packing them back into a `kwargs` dict; `cli_session_commands.run_step` unpacks them only to re-pack `PreviewOptions`, `StreamCallbacks`, and `StreamOptions` (or re-forward them to `step_bounded` / `_run_state_step`).
2. **Pass-through state-step wrapper & circular imports**: `cli_session_commands._run_state_step` is a 27-arg pass-through to `cli_state_step.run_state_step(StateStepRequest(...))`. State-step-only helpers (`_state_input_is_result_only`, `_resolve_state_input_turns`, `_approve_pending_shell_commands`, `_close_state_episode_handoff`) live in `cli_session_commands.py`, forcing `cli_state_step.py` (6 sites) and `cli_state_projection.py` (1 site) into circular `from . import cli_session_commands as cli_mod` imports.
3. **Manual kwargs assembly**: `cli_session_commands._build_step_kwargs` uses a 14-branch `if name in params` cascade, and `_persist_step_outputs` duplicates a 16-arg pass-through to `persist_step_outputs_runtime`.

## In Scope

- [x] Extend `src/toas/runtime/step_options.py` with cohesive typed step invocation option objects built on `PreviewOptions`, `StreamCallbacks`, and `StreamOptions` (with table-driven `kwargs` parsing/forwarding that still rejects unexpected keyword arguments with `TypeError`), and thread them across `operator_api.step_once`, `operator_api.step_bounded`, `cli_session_commands.run_step`, and `src/` callers (`cli.py`, `runtime/offline_runner.py`, `runtime/command_decision_handoff.py`, `runtime/async_step_runtime_worker.py`).
- [x] Delete the 27-arg pass-through `_run_state_step` wrapper in `cli_session_commands.py` (`run_step` constructs `StateStepRequest` and calls `cli_state_step.run_state_step` directly), relocate the state-step-only helpers (`_state_input_is_result_only`, `_resolve_state_input_turns`, `_approve_pending_shell_commands`, `_close_state_episode_handoff`) out of `cli_session_commands.py` into a focused `<= 500`-line module with zero new design-metric violations, and remove all circular `cli_session_commands` imports from `cli_state_step.py` and `cli_state_projection.py`.
- [x] Simplify `cli_session_commands.run_step`, `_build_step_kwargs` (table-driven parameter mapping), and `_persist_step_outputs`, keeping `cli_session_commands.py` `<= 500` lines.
- [x] Update any test call sites that directly exercised removed/relocated private `_` helpers (`_run_state_step`, `_resolve_state_input_turns`, `_approve_pending_shell_commands`, `_persist_step_outputs`) to the owning module or public seam.
- [x] Run `uv run python scripts/check_metrics.py --update-ratchet` and verify `uv run python scripts/check_metrics.py --release-gate` passes (`<= 308.73`).

## Out of Scope

- Changing step semantics, transcript syntax, durable event schemas, or public CLI flags.
- Refactoring `src/toas/runtime/step_runtime.py` or `step_state_once` (separate slices if needed).

## Acceptance Criteria

1. `cli_session_commands.py` and any newly extracted helper module are `<= 500` lines with zero new Pylint design-metric violations, and `cli_state_step.py` / `cli_state_projection.py` have zero circular imports of `cli_session_commands`.
2. `operator_api.step_once`, `operator_api.step_bounded`, and `cli_session_commands.run_step` share typed option objects from `runtime/step_options.py` while preserving flat-kwarg public/test compatibility and strict unknown-kwarg rejection.
3. `uv run python scripts/check_metrics.py --release-gate` exits 0 (`debt <= 308.73`).
4. `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh` passes completely (100.00% coverage, acceptance suite, Ruff, mypy, workboard invariants, metrics ratchet), plus live CLI inspection (`toas step --preview-request`, `toas step` in a temp workspace).

## Release Note

none — internal burn-down refactor.
