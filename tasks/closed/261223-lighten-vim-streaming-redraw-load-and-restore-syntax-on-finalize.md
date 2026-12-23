Filed as: 261223-lighten-vim-streaming-redraw-load-and-restore-syntax-on-finalize
FKA:
AKA: lighten vim streaming redraw load and restore syntax on finalize
Legacy index:

keywords: active, bugfix, vim, streaming, performance, syntax, redrawtime

# Lighten Vim streaming redraw load and restore syntax on finalize

## Intent

Coalesce Vim streaming buffer renders, patch run regions incrementally instead of full delete/reinsert, and automatically restore transcript syntax highlighting on run finalization to prevent and recover from redrawtime trips.

## Context & Motivation

During high-rate streaming in Vim transcripts (`vim/syntax/toas_transcript.vim`
with `syn sync fromstart`), `s:toas_watch_tick` mutated the buffer at 1–10 ms
intervals and `s:toas_replace_buffer_region` unconditionally ran `deletebufline`
+ `appendbufline` across the entire run region on every tick (even for elapsed
header updates). This starved Vim's redraw loop and tripped `'redrawtime'`
(`redrawtime exceeded, syntax highlighting disabled`), leaving syntax disabled
after the run settled.

## In Scope

- [x] Incremental prefix/suffix/single-line buffer patching in `s:toas_replace_buffer_region` and shared header formatting (`s:toas_render_run_header_lines`)
- [x] Render-cadence coalescing in `s:toas_watch_tick` (`g:toas_watch_render_interval_ms`, default 60 ms) while preserving zero-latency first-token renders per turn and immediate terminal/projection flushes
- [x] Automatic transcript syntax restore (`s:toas_restore_transcript_syntax` with `redraw!`) on run finalization in `s:toas_finalize_terminal_run_region`
- [x] Targeted Vader tests covering render coalescing, mark-preserving incremental patching, and post-finalize syntax restore

## Out of Scope

- Changing `vim/syntax/toas_transcript.vim` sync strategy (`syn sync fromstart`); revisit only if live sessions still trip `'redrawtime'` after cutting 100 Hz full-region rewrites.

## Acceptance Criteria

1. Rapid streaming bursts coalesce buffer mutations to `g:toas_watch_render_interval_ms` without losing bytes or delaying first-token/terminal renders.
2. Tail appends and header-only updates patch only changed lines, preserving marks on unchanged middle lines.
3. Finalizing a run in a `toas_transcript` buffer restores syntax highlighting (`s:toas_apply_syntax()` + `redraw!`).
4. Full `./scripts/check.sh` passes.
