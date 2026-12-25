Filed as: 261225-control-plane-snapshot-and-per-surface-concurrency
FKA:
AKA: control-plane snapshot and per-surface concurrency
Legacy index:

keywords: active, feature, runtime, implementation, contract, async, transport, projection, transcript

Parent: `260626-transcript-parallelism-design-pressures`
Blocks: `261225-vim-parallel-surfaces-and-control-plane-board`; `261225-lsp-multi-uri-runs-and-editor-sidebar`
Related: `561`; `260716-coordination-state-records-projection`

# Control-Plane Snapshot and Per-Surface Concurrency

## Intent

Implement Slice 1 (pure-Python core) of TOAS's parallel control-plane for bounded-N concurrent working transcripts: record normalized workspace-relative `session_path` on `AsyncRun`, enforce one active run per surface while allowing concurrent runs across surfaces in a single workspace `toas host`, build a runtime-owned read-only `control_plane_snapshot` joining live `_RUNS` with explicit `surface_bind` aliases and optional `coordination_state` records, and expose it via `toas host` RPC and a thin CLI view.

## Context & Motivation

TOAS already has durable surface bindings (`surface_bind` / `surface_select` / `surface_rebind` / `surface_guardrail`), append-only `coordination_state` records, and a `toas host serve --stdio-json` server whose `stream_subscribe` already runs per-subscription daemon threads under a shared `write_lock`.

What is missing at the runtime/host boundary is a shared, client-agnostic control-plane contract that Vim (client #1), `toas lsp` (Helix, VS Code / Antigravity), and CLI transcripts can all consume without duplicating joins or inventing sidecar state.

The everyday 90% use case is small bounded-N concurrent working transcripts (2–6 active lanes driven side-by-side). Big-N uniform scripted passes are better served by batch LLM submission rather than interactive cohort herding, so `coordination_state` is treated as an optional overlay rather than a mandatory centerpiece.

## Converged Design & Invariants

- **Durable vs. ephemeral truth:**
  - Durable truth stays in hot `events.jsonl` (`surface_bind`, `coordination_state`). Do **not** add packet/claim durable records in this slice.
  - Ephemeral live truth stays in `_RUNS` inside the per-workspace `toas host`.
  - Never decompress cold `.gz` history segments to build the control-plane snapshot; read hot `events.jsonl` only (`read_log`).
- **Surface identity:**
  - Key live runs by normalized workspace-relative `session_path`.
  - Attach `surface_id` only from explicit `surface_bind` records as a shorter/convenient alias when present.
  - Explicit-path parallel operations **never** read global `surface_select` and **never** auto-write `surface_bind`.
- **Concurrency rule:**
  - **1 active run per normalized `session_path`** (reject a second `step_async` for the same surface while a run is active).
  - Concurrent runs across distinct surfaces in the same workspace host are allowed.
  - (Same-surface concurrent branching via auto-spawning a new surface/channel is a separate future UI workflow.)
- **No hidden loop:**
  - Control-plane updates are **push-to-view / read-only**. Child transitions never auto-append to a coordinating transcript and never auto-step it.
- **3-tier attention classification (computed, read-only):**
  1. **Attention (`attention`):** live run `failed` or `cancelled`, OR durable `coordination_state` in `blocked`, `off_track`, or `reached_barrier`.
  2. **Active (`active`):** live run `running` (with elapsed time and optional current phase/detail).
  3. **Ready / Idle (`ready` / `idle`, muted):** live run `succeeded` ("ready for more", not an alarm — stays listed in the host snapshot rather than disappearing) or bound surface with no recent run.
- **Stateless host snapshot:**
  - Report terminal runs still in `_RUNS` with `run_id` and `updated_at` (no per-client seen/dismissed cursor state in `toas host`). Editor clients track locally dismissed `run_id`s.
- **Disk-first background completion:**
  - Background runs without a live streaming subscriber must still persist their finalized output cleanly to `events.jsonl` and the target session file on disk.

## Owning Seams

- **Activity Lifecycle (`src/toas/runtime/async_activity_store*`):** Add normalized workspace-relative `session_path` (and optional live `phase`/`detail`) to `AsyncRun`; enforce 1 active run per `(workdir, session_path)`.
- **Runtime Control-Plane (`src/toas/runtime/control_plane.py`):** Read-only `build_control_plane_snapshot(workdir)` joining `_RUNS`, hot `surface_bindings`, and optional `latest_coordination_states` into deterministic 3-tier sorted rows (`attention` → `active` → `ready` → `idle`).
- **Host RPC (`src/toas/runtime/request_contract.py`, `request_handlers.py`, `session_host_process.py`):** Expose `control_plane_snapshot` (and lightweight `control_plane_subscribe` / coarse transition notification if clean under the existing stream bridge, or document the hook cleanly for Slice 2).
- **Thin CLI (`src/toas/cli_*`):** Add a thin CLI view (e.g. `toas board` / `toas control-plane`, supporting plain text and `--json`) delegating to the runtime snapshot / host RPC.

## In Scope

- [x] Store normalized workspace-relative `session_path` on `AsyncRun` (`run.meta["session_path"]`) in `step_async`.
- [x] Enforce 1 active run per `(workdir, session_path)` while allowing concurrent runs across distinct surfaces in one workspace host.
- [x] Verified background `step_async` persistence seam: `run_step` always persists durable messages to `events.jsonl` without a streaming subscriber while leaving the working `.toas/*.md` file untouched unless an explicit session update runs (preventing clobbering unsaved editor buffers; Slice 2 Vim hidden-buffer completion can append/reload explicitly).
- [x] Implement read-only `build_control_plane_snapshot` in `src/toas/runtime/control_plane.py` (hot `read_log` only, 3-tier classification, optional `surface_id` alias, optional `coordination_state` overlay, optional live `detail`/`phase`).
- [x] Expose `control_plane_snapshot` over `toas host` RPC (`request_contract.py`, `request_handlers.py`).
- [x] Expose a thin CLI board view (`toas board [--json] [--workdir <path>]`) over the same snapshot contract (`cli_control_plane.py`, `cli_dispatch.py`).
- [x] Cover concurrency guard, snapshot join, 3-tier sorting, host RPC, and CLI rendering through public seams at 100% coverage (`tests/test_control_plane.py`).

## Progress

- 2026-12-25: Implemented Slice 1 pure-Python control-plane core (`src/toas/runtime/control_plane.py`, `src/toas/cli_control_plane.py`, `src/toas/runtime/request_contract.py`, `src/toas/runtime/request_handlers.py`, `src/toas/runtime/async_step_runtime_worker.py`, `src/toas/cli_dispatch.py`, `tests/test_control_plane.py`). Verified live `toas board` and `toas board --json` output, 100.00% coverage, ruff, mypy, workboard invariants, and improved Pylint metrics ratchet.

## Release Note

Added the parallel control-plane core: per-surface run concurrency in `toas host`, a read-only `control_plane_snapshot` RPC op joining live runs with explicit `surface_bind` aliases and optional `coordination_state` records over hot `events.jsonl`, and a thin `toas board` CLI view.

## Out of Scope

- Vim plugin multi-buffer tracking and control-plane vsplit (`261225-vim-parallel-surfaces-and-control-plane-board`).
- `toas lsp` multi-URI `_active_runs`, per-`workdir` host bridge, and VS Code/Antigravity sidebar (`261225-lsp-multi-uri-runs-and-editor-sidebar`).
- New durable packet/claim record schemas or batch LLM submission.
- Auto-spawning a new surface/channel on same-buffer branching.

## Acceptance Criteria

1. Starting `step_async` for two distinct `.toas/*.md` paths in one workspace host runs both concurrently; starting a second `step_async` for an already-active `session_path` fails closed with an explicit error naming the active `run_id`.
2. `control_plane_snapshot` returns deterministic 3-tier rows joining live `_RUNS` (keyed by normalized `session_path`) with explicit `surface_bind` aliases and optional `latest_coordination_states` from hot `events.jsonl` without reading cold `.gz` segments, reading global `surface_select`, or mutating durable state.
3. Live `succeeded` runs appear in the muted `ready` tier (not `attention`); `failed`/`cancelled` runs and `blocked`/`off_track`/`reached_barrier` coordination states appear in `attention`.
4. Background `step_async` completion persists output to `events.jsonl` and the session file on disk without requiring an attached streaming subscriber.
5. `toas host` RPC and the thin CLI view both return/render the snapshot cleanly, and `./scripts/check.sh` passes with 100% coverage.
