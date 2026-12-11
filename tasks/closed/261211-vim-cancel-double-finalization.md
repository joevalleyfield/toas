Filed as: 261211-vim-cancel-double-finalization
FKA:
AKA: vim TOAS:RUN cancel wipes bounded multi-step turns
Legacy index:

keywords: surface, hardening, historical, correctness, vim, cancel, multi-step

# Preserve accumulated multi-step turns on Vim cancel double-finalization

Status: CLOSED — cancellation and undo checkpoints verified on 2026-12-11

## Pressure

When cancelling a bounded multi-step run in Vim while an LLM turn is hanging:

1. `s:toas_watch_tick` can observe `status: cancelled` while `ToasCancel` is waiting on the `cancel` request, render the accumulated turns, and call `s:toas_finalize_terminal_run_region` -> `s:toas_stop_run_watcher`, which deletes `s:toas_run_projection_text`, `s:toas_run_text`, and `s:toas_run_tool_text` while leaving `s:toas_run_buffers` and `s:toas_run_kind` (`'llm'`) intact.
2. When `ToasCancel` then returns `status: cancelled`, it calls `s:toas_finalize_terminal_run_region` a second time. Because `s:toas_run_display_text` returns `"## TOAS:ASSISTANT\n"` (non-empty) for an `'llm'` run even when all text dicts are empty, backfill is skipped and `s:toas_replace_run_region` overwrites the entire `## TOAS:RUN` section with `status: cancelled` and an empty `## TOAS:ASSISTANT` block.

## Acceptance

- [x] `s:toas_finalize_terminal_run_region` is idempotent and re-entrancy-guarded (`s:toas_run_finalized` / `s:toas_run_finalizing`).
- [x] `s:toas_watch_tick` and `ToasCancel` skip re-rendering/re-finalizing an already finalized run.
- [x] Backfill checks actual accumulated content (`s:toas_run_has_content`) rather than `s:toas_run_display_text ==# ''`.
- [x] Vader regression test `tests/vim/streaming_local_host_cancel_double_finalization_preserves_multistep.vader` passes alongside all `streaming_local_host_cancel_*.vader` tests.
- [x] Multi-step projection compaction (`status == 'running' && projection_changed`) and terminal `failed`/`cancelled` replacements break the undo group (`let &undolevels = &undolevels`, `join_undo = 0`) so `undo` steps back cleanly instead of collapsing into the pre-run state (`tests/vim/streaming_local_host_multistep_cancel_undo_checkpoints.vader`).
- [x] Full `./scripts/check.sh` passes after undo checkpoint changes.

## Verification

The regression calls the timer watcher inside the pending `:ToasCancel` RPC
and inspects the lines between the run markers. On 45230ef7, the watcher first
rendered the completed command and RESULT, then the cancel reply replaced them
with an empty assistant block. With the fix, the full Vim buffer was the same
before and after the reply, the command and RESULT remained inside the run,
and the authored file was unchanged. The RPC fixture supplies deterministic
responses and does not execute tools or write a journal.

The undo replay restored the running second turn, the first turn's raw
stream, and the authored pre-run buffer in three steps. Both cases failed
against 45230ef7 and passed with the fix. The primary checkout passed all
19 cancellation Vader cases (73 assertions). The matching scratch
implementation passed `./scripts/check.sh` on Python 3.13 with 4,843 tests,
nine skips, 100% coverage, 17 acceptance cases, Ruff, and mypy.
