Filed as: 260626-transcript-parallelism-design-pressures
FKA:
AKA: transcript parallelism; queue-shaped projections; coordinator and workers
Legacy index:

keywords: docs, exploration, inception, research, projection, transcript, orchestration, queue, boundaries

Parent: `260614-architecture-follow-through-coordination`
Related: `261204-skill-delegated-isolated-inference`; `561`; `260509-multi-operator-orchestration`; `260524-exploratory-work-representation-model`; `260626-events-jsonl-multiplicity-and-merge-provenance`; `261229-waiting-run-board-cancel-and-recovery`

# Transcript Parallelism Design Pressures

## Current Reality

TOAS supports concurrent working transcripts (target use case of 2–6 lanes) over one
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

## Interactive coordination complete — 2026-12-29

Each transcript has an independent submission, run identity and recovery
target. The board projects live slot ownership and waiting state. One host
serializes execution while admitting multiple runs. The journal records
each run's lifecycle and completed transcript. Watcher state and board rows
are views of those facts.

The [waiting and cancellation follow-on](261229-waiting-run-board-cancel-and-recovery.md)
closed in ccffbc9a. On the integrated checkout, Vim showed A holding the
slot and B waiting for A. Cancelling hidden B left A running and made B
cancelled. Reopened A recovered its reply and continued. B's edited retry
ran independently. The journal recorded both waiting cancellations, no
completion for either cancelled run, and separate successful retries.
The LSP test covered the same workflow, including detached cancellation.

[Warm editor reads](261229-route-toasrecoverystate-over-warm-host-daemon-rpc.md)
in c7a2ef67 closed a remaining way to repeat the command at the cursor.
Vim and Neovim refused the ready input even with a later draft, read A
while B was executing, and recovered A explicitly. Three shell results
matched three effects across the two transcripts. Deliberate branching
from an adopted result preserved the tail.

## Parked research

Revisit cohort, barrier and exception views, scouting-to-procedure bridges
and durable packet or claim records when a scripted batch needs coordination
beyond the board, coordination_state and delegate_skill. The
[design notes](../../docs/notes/2026-07-05-transcript-parallel-capability-seams.md)
retain the options. The operator accepted shared-journal capacity for this
workload. Separate journal merging needs a distinct import or contention case.

## Release Note

none
