Filed as: 261229-route-toasflipview-over-warm-host-daemon-rpc-and-add-keybinding
FKA:
AKA: route toasflipview over warm host/daemon rpc and add keybinding
Legacy index:

keywords: active, perf, vim, rpc, flip-view

# Route ToasFlipView over warm host/daemon RPC and add keybinding

## Intent

Eliminate cold-start subprocess latency in Vim :ToasFlipView (especially on Windows/Trellix/MSYS) by adding a flip_view RPC op on the persistent host/daemon channel with CLI fallback, avoiding redundant full syntax reloads when toas_transcript syntax is already active, and binding <leader>f to :ToasFlipView.

## Context & Motivation

`:ToasFlipView` previously ran `s:toas_system_with_input(s:toas_shell_cmd(...))`, spawning a shell, launcher, and cold Python interpreter (~384 files imported before dispatch) plus reloading `toas_transcript.vim` and its 6 `syn include` language files from disk on every flip. On Windows with on-access AV (e.g. Trellix) and MSYS `fork()` emulation, that caused multi-second stalls.

## In Scope

- [x] Extract `flip_view_document(...)` in `src/toas/runtime/staged_call_views.py` without touching process cwd.
- [x] Add `flip_view` payload validator (`request_contract.py`) and direct lock-free op handler (`request_handlers.py`) usable over both `local_host` and `daemon` RPC.
- [x] Route `ToasFlipView` in `vim/plugin/toas.vim` over `s:toas_request('flip_view', ...)` with semantic-error short-circuiting and subprocess CLI fallback when transport is unavailable or lacks `flip_view`.
- [x] Skip full `s:toas_apply_syntax()` reload in `ToasFlipView` when `b:current_syntax ==# 'toas_transcript'`, calling `b:toas_refresh_fences()` incrementally instead.
- [x] Bind `nnoremap <silent> <leader>f :ToasFlipView<CR>` and document it in `README.md`.

## Out of Scope

- Moving `:ToasOutline` and `ToasRecoveryState` onto warm RPC (tracked in `261229-route-toasoutline-over-warm-host-daemon-rpc` and `261229-route-toasrecoverystate-over-warm-host-daemon-rpc`).

## Acceptance Criteria

1. `daemon.handle_request` validates and serves `flip_view` requests and returns `op_error` on invalid payloads or non-flippable turns.
2. Vim and Neovim `:ToasFlipView` tests verify `<leader>f`, warm `local_host` transport, syntax preservation, and CLI fallback on transport unavailability.
3. `./scripts/check.sh` passes with 100% coverage, ruff, mypy, workboard invariants, and metric ratchet.
