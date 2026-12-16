Filed as: 261215-vim-toas-reload-and-syntax-commands
FKA:
AKA: add ToasReload and ToasSyntax commands in Vim
Legacy index:

keywords: vim, ergonomics, reload, syntax, workflow

# Add `:ToasReload` and `:ToasSyntax` commands in Vim

## Intent

Let the operator reload TOAS (Vim plugin, transcript syntax, and active backend) from inside Vim without quitting and reopening the editor, and apply transcript syntax on demand without enabling channel folds. Retire `:ToasRestart` in favor of the single mode-aware `:ToasReload` command.

## Operator scenario

When iterating on TOAS Python code, `vim/plugin/toas.vim`, or `vim/syntax/toas_transcript.vim`, the operator currently has to source the plugin and syntax files manually and restart Vim to pick up changes. `:ToasRestart` only recycled the legacy daemon and left the default `local_host` job running.

## Acceptance criteria

- `:ToasSyntax` applies or reloads `vim/syntax/toas_transcript.vim` in the current buffer using the path relative to `vim/plugin/toas.vim` (working without `rtp` or a plugin manager) and leaves `foldmethod` unchanged.
- `:ToasChannelFolds` continues to apply syntax and enable channel folds using the shared syntax helper.
- `:ToasReload` tears down live runtime state and recycles the active backend for `g:toas_transport_mode` (stops `s:toas_host_job` in `local_host` mode; cycles `toas daemon stop`/`start` in `rpc_local_backend` mode), re-sources `vim/plugin/toas.vim` without hitting `E127`, preserves user `g:toas_*` configuration, and refreshes `toas_transcript` syntax in open transcript buffers.
- `:ToasReload!` additionally eager-starts the local host in `local_host` mode.
- `:ToasRestart` is retired.
- Headless Vim tests verify `:ToasSyntax`, `:ToasReload` (plugin re-source, live host job termination, syntax refresh across open buffers, config preservation), and `:ToasRestart` removal.

## Resolution

Implemented in `vim/plugin/toas.vim` with headless Vim coverage in `tests/vim/reload_and_syntax.vim` and `tests/test_vim_reload_and_syntax.py`:

- Added `:ToasSyntax` (`s:toas_apply_syntax()`) to apply or reload `vim/syntax/toas_transcript.vim` relative to `toas.vim` without altering `foldmethod`; shared by `:ToasChannelFolds`.
- Added `:ToasReload` / `:ToasReload!` (`s:toas_reload_begin()` → `unlet! g:loaded_toas_plugin` → `:source` → `s:toas_reload_finish()`) for mode-aware backend recycle, plugin re-source without `E127`, user config preservation, and visible transcript syntax refresh.
- Fixed `s:toas_reset_runtime_state()` to stop `s:toas_host_job` via `s:toas_host_reset('reset')`.
- Retired `:ToasRestart` / `ToasRestart()`.
- Verified via live Vim inspection and `./scripts/check.sh` (5004 passed, 100.00% coverage, 17 acceptance tests, ruff, mypy, workboard invariants, metrics ratchet).
