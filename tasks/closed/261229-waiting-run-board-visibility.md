Filed as: 261229-waiting-run-board-visibility
FKA:
AKA: waiting run board visibility; queued run stall; host lock cancel disambiguation
Legacy index:

keywords: runtime, surface, active, usability, concurrency, transcript, watch, cancel

Parent: `260626-transcript-parallelism-design-pressures`
Related: `261228-journal-isolation-and-chdir-lock`

# Distinguish waiting runs from stalled runs on the control-plane board

## Intent

Let operators see when a concurrent surface run is waiting for another surface's active host step versus actively executing or stalling, and tell cleanly which run to cancel to unblock the host or drop from the queue.

## Context

`261228-journal-isolation-and-chdir-lock` closed host-level workspace isolation by serializing synchronous mutations and cold async steps behind `_PROCESS_STATE` / `request_workdir`, while `control_plane.create_and_register_surface_run` continues to admit concurrent runs on distinct surfaces (`session_path`).

Today, a second run admitted while another surface is executing emits `syncing` before waiting on `_PROCESS_STATE` inside `request_workdir`:

- Because `syncing` is not a stream activity event in `activity_health.py`, `build_activity_health` reports `state="idle"`, `phase="unknown"`, and after `idle_warning_ms` (5s) `severity="warning"`.
- `control_plane.py` (`_active_run_detail`) renders that waiting run as `running Ns  syncing` and then `running Ns  syncing (idle Ns)`, indistinguishable from a stalled step.
- Neither the waiting row nor the executing row identifies that the second run is queued behind the active host holder, so an operator inspecting `toas board`, `:ToasBoard`, or the VS Code sidebar cannot reliably tell which run owns the host execution slot (which to cancel to unblock the host) versus which is merely waiting.
- `docs/capabilities.md` currently notes: "A waiting run appears as running on the board."

## Acceptance

- While surface A holds the host execution scope (for example generating from the model or running a tool) and surface B is admitted and waiting on the host lock:
  - The control-plane snapshot and rendered board (`toas board`, `--json`, Vim `:ToasBoard`, LSP/VS Code consumers) distinguish a waiting run from an executing or stalled run and do not emit a false `idle Ns` stall warning while queued behind another run.
  - The board indicates what the waiting run is waiting on (or which surface/run holds the host execution slot) so an operator can tell which run to cancel to unblock execution versus which to cancel from the queue.
- Existing admission, watch, stream, and independent cancellation contracts hold:
  - Duplicate active runs on the same `(workdir, session_path)` are still rejected.
  - Cancelling a waiting run records cancellation without running transcript/tool work; cancelling the executing run allows a waiting run to proceed.
  - Watch/stream/Vim/LSP/VS Code consumers remain compatible (including cross-process journal projection where applicable).
- Update `docs/capabilities.md` to reflect the shipped waiting-run visibility and inspect actual rendered board output from a real multi-surface waiting scenario.
- Pass `env NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost ./scripts/check.sh`.

## Completion evidence

- `src/toas/runtime/request_ops.py`: Added `ProcessSlotHolder` and `current_process_slot_holder()`, wired `on_wait` / `owner` through `request_workdir` / `_acquire_process_slot` and `handle_default_op` so any waiting caller learns the active holder without changing `_PROCESS_STATE` mutual exclusion.
- `src/toas/runtime/async_step_runtime_worker.py`, `src/toas/runtime/event_classification.py`, `src/toas/runtime/async_activity_store_impl.py`: Emits ephemeral `waiting` stream events with holder metadata when a worker waits on `_PROCESS_STATE` (`phase="waiting"`, `waiting_on`), and enters `syncing` with a fresh `execution_started_at` only after acquiring the host execution slot.
- `src/toas/runtime/activity_health.py`: Added `"waiting_for_host"` to `HEALTH_REASONS`; `build_activity_health` reports `state="idle"`, `severity="info"`, `phase="waiting"`, `reason="waiting_for_host"` while queued (never emitting false `idle Ns` stall warnings), and bases post-queue idle timing on `execution_started_at`.
- `src/toas/runtime/control_plane.py`, `src/toas/runtime/control_plane_render.py`, `src/toas/runtime/control_plane_journal.py`: Exposes `execution_state` (`"executing"` / `"waiting"`), `holding_host_slot`, and `waiting_on` in snapshot JSON; renders `[host slot]` on the active slot holder and `waiting <dur>  waiting for <target>` on queued runs; sorts the slot holder first in the active tier; flags multi-run serialization on the same live `host_pid` in cross-process journal projection.
- Consumers & docs: Updated `src/toas/lsp/progress.py` (`waiting for <target>...`), `src/toas/lsp/board.py` (slot-holder-first active sort), `vim/autoload/toas/board.vim` (`waiting <dur>` state label), `vscode/extension.js` (`waiting <dur>` state label + `clock` icon), and `docs/capabilities.md`.
- Verified live `toas board` / `--json` / `--local` output on a 3-surface waiting scenario (1 executing `[host slot]`, 2 queued `waiting 8s  waiting for .toas/a.md (alpha) [...]` past the 5s warning threshold with zero `(idle Ns)` warning, cancelling one waiting run without execution, then completing the second after releasing the holder).
- Verification in scratch workspace (`PYTHONPATH="$PWD/src"` `uv run --no-sync`):
  - Targeted 100.00% coverage (`1049/1049` stmts, 0 missing) across `control_plane`, `control_plane_render`, `control_plane_journal`, `activity_health`, and `async_step_runtime_worker` (`144 passed`).
  - Targeted test sweep (`tests/test_control_plane.py`, `tests/test_daemon_ops.py`, `tests/test_daemon_facade_process.py`, `tests/test_runtime_activity_health.py`, `tests/test_runtime_event_classification.py`, `tests/test_lsp_adapter.py`, `tests/test_host_workspace_isolation.py`, `tests/test_run_recovery.py`, `tests/test_cli.py`): `492 passed`.
  - `node vscode/test_extension.js` passed; `pytest tests/vim`: `15 passed, 1 skipped`; `pytest tests/acceptance`: `18 passed, 1 skipped`.
  - Full `pytest -n 12 --dist loadscope --ignore=tests/vim`: `6003 passed, 9 skipped` with 100% coverage on all modified modules (15 scratch-workspace environment failures only from non-colocated `.git`-absent `test_release_helpers.py` and untracked `.agents/skills` in `test_skills_*` / `test_daemon.py` / `test_prompts.py`).
  - `ruff check src tests`, `ruff format --check src tests`, `mypy` (283 source files), `tasks/scripts/sync_workboard.py --check`, and `scripts/check_metrics.py` (ratcheted `scripts/metrics_baseline.json`) all pass.

## Release Note

Concurrent runs waiting on a busy host execution slot now render as `waiting` with the blocking surface or request rather than false `idle` stall warnings, while the executing run carries `[host slot]` so operators can cleanly tell which run to cancel to unblock execution versus drop from the queue.
