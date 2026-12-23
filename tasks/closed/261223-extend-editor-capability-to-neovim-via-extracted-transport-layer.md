Filed as: 261223-extend-editor-capability-to-neovim-via-extracted-transport-layer
FKA:
AKA: extend editor capability to neovim via extracted transport layer
Legacy index:

keywords: active, feature, neovim, vim, transport, editor

# Extend editor capability to Neovim via extracted transport layer

## Intent

Support Neovim alongside Vim by extracting job/channel transport into vim/autoload/toas/transport.vim, enabling nvim in toas edit/new --edit, and adding Neovim test verification.

## Context & Motivation

`vim/plugin/toas.vim` previously depended directly on Vim-only job and channel APIs (`job_start`, `job_status`, `job_stop`, `job_info`, `job_getchannel`, `ch_open`, `ch_status`, `ch_sendraw`, `ch_readraw`, `ch_close`, `ch_setoptions`), and `src/toas/cli_session_files.py` excluded `nvim` from automatic bundled plugin and `g:toas_cmd` injection. Rather than growing `vim/plugin/toas.vim` with scattered `has('nvim')` branches, extract the editor-specific transport surface into `vim/autoload/toas/transport.vim`.

## In Scope

- [x] Extract Vim/Neovim job, channel, outline-job, and RPC socket transport into `vim/autoload/toas/transport.vim` (shrinking `vim/plugin/toas.vim` by 113 net lines).
- [x] Auto-source `autoload/toas/transport.vim` relative to `plugin/toas.vim` so direct `:source` (without `runtimepath`) and `:ToasReload` work seamlessly in both Vim and Neovim.
- [x] Bundle `vim/autoload/toas/*.vim` in `pyproject.toml` wheel data-files.
- [x] Enable `nvim` in `toas edit` / `toas new --edit` (`src/toas/cli_session_files.py`).
- [x] Add Neovim integration tests (`tests/test_neovim_integration.py`) and parameterize CLI launch tests for both `vim` and `nvim`.

## Out of Scope

- Separate Neovim-native Lua UI (extmarks, Treesitter queries, floating windows) — deferred as an optional future enhancement.

## Acceptance Criteria

1. `vim/plugin/toas.vim` has zero direct `job_*`/`ch_*` calls and delegates editor transport to `vim/autoload/toas/transport.vim`.
2. `toas edit` and `toas new --edit` inject the bundled `vim/` runtimepath and `g:toas_cmd` when `TOAS_EDITOR`/`EDITOR` resolves to `nvim`.
3. Full `./scripts/check.sh` passes, including `tests/test_neovim_integration.py`, parameterized `vim`/`nvim` launcher tests, and all 38 Vader unit specs under both `vim` and `nvim`.
