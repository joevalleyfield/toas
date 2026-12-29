Filed as: 260626-transcript-parallelism-design-pressures
FKA:
AKA: transcript parallelism; queue-shaped projections; coordinator and workers
Legacy index:

keywords: docs, exploration, inception, research, projection, transcript, orchestration, queue, boundaries

Parent: `260614-architecture-follow-through-coordination`
Related: `261204-skill-delegated-isolated-inference`; `561`; `260509-multi-operator-orchestration`; `260524-exploratory-work-representation-model`; `260626-events-jsonl-multiplicity-and-merge-provenance`; `261229-waiting-run-board-cancel-and-recovery`

# Transcript Parallelism Design Pressures

## Current Reality

TOAS supports bounded-N concurrent working transcripts (2–6 lanes) over one
workspace `toas host` (plus `toas lsp` / VS Code and Vim `:ToasBoard`) without
introducing hidden loops or separate packet/claim storage:

- **Shared-journal capacity is settled:** `260626-events-jsonl-multiplicity-and-merge-provenance`
  verified 255 message writes/s across 8 continuous writers (`29.51 ms` p95 lock
  wait), so parallel coordination proceeds over shared `events.jsonl` without
  making journal merging a prerequisite.
- **Control plane, recovery, and waiting-run visibility shipped:**
  - `261225-control-plane-snapshot-and-per-surface-concurrency` — pure-Python
    board snapshot, per-surface concurrency guard, `toas board`
  - `261225-vim-parallel-surfaces-and-control-plane-board` — Vim multi-buffer
    runs and `:ToasBoard` vsplit
  - `261225-lsp-multi-uri-runs-and-editor-sidebar` — `toas lsp` per-URI runs
    and VS Code / Helix sidebar
  - `261226-recover-closed-editor-runs` & `261226-inspect-edited-run-provenance`
    — surface-scoped `:ToasRecover` / `toas.recover` / `toas recover` and
    provenance inspection
  - `261226-pin-async-surface-target`, `261226-lsp-explicit-command-targets`,
    & `261226-lsp-host-request-identity` — pinned admission targets, explicit
    LSP command URIs, and pinned concurrent parentage
  - `261226-board-host-visibility` & `261226-board-journal-live-run-visibility`
    — daemon RPC attachment, `Scope:` reporting, and cross-process journal run
    projection
  - `261229-waiting-run-board-visibility` — `[host slot]` holder marking and
    `waiting <dur>  waiting for <target>` disambiguation without false `idle`
    stall warnings

## Reconciliation & Active Gap (2026-12-29)

Cross-checking the shipped waiting-run board against Vim/LSP cancellation and
editor recovery turned up concrete gaps in the "identify waiting transcript,
cancel it, and continue/recover the other transcript" workflow:

- Opened `261229-waiting-run-board-cancel-and-recovery` to fix Vim hidden/closed
  buffer cancellation and board refresh, `b:toas_board_workdir` /
  `g:toas_active_run_id` handling on board cancel, and LSP `controlPlaneChanged`
  notifications on `waiting`/`syncing` transitions, with end-to-end Vim and LSP
  verification.

## Remaining Prospective Scope (Conditional)

Big-N uniform scripted passes (cohort/barrier/exception-lane projections,
scouting-to-procedure bridges, and durable packet/claim records) remain parked
until an operator workflow demands them beyond interactive 2–6 lane coordination
and existing `coordination_state` / `delegate_skill` surfaces. See
`docs/notes/2026-07-05-transcript-parallel-capability-seams.md`.

## Exit Criteria

Keep this parent light as the coordination reference for parallel transcript
surfaces. Close it once interactive multi-transcript board, cancel, and recovery
semantics are reconciled (after `261229-waiting-run-board-cancel-and-recovery`)
and any remaining big-N cohort/packet ideas either have a concrete consumer or
are explicitly parked.
