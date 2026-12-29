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
