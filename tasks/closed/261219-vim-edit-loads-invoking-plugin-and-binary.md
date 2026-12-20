Filed as: 261219-vim-edit-loads-invoking-plugin-and-binary
FKA:
AKA: toas edit vim plugin; toas new --edit vim runtimepath; g:toas_cmd
Legacy index:

keywords: vim, cli, ergonomics, historical

# Ensure `toas edit` / `toas new --edit` Load the Invoking `toas` Plugin and Binary in Vim

## Intent

When `toas edit` or `toas new --edit` launches `vim` or `gvim` (not `nvim`), ensure the `vim/plugin/toas.vim` associated with the invoking `toas` binary is loaded—force-reloading it if `vimrc` already loaded a different checkout's plugin—and set `g:toas_cmd` for that Vim session so host/CLI calls use the invoking `toas` binary.

Loading `vim/plugin/toas.vim` directly outside `toas edit` / `toas new --edit` remains unchanged (no reverse lock-in).

## Scope

- `vim/plugin/toas.vim`:
  - Export `g:toas_plugin_path` alongside `s:toas_plugin_path`.
  - Add `s:toas_cmd()` (honors `g:toas_cmd` when set as a list, otherwise preserves the existing `executable('toas') ? ['toas'] : [exepath('python3'), '-m', 'toas.cli']` fallback) and `s:toas_shell_cmd(args)`.
  - Route host launch, sync/async CLI fallbacks, `toas host stop`, and `toas daemon start/stop/status` through those helpers.
- `src/toas/cli_session_files.py`:
  - Match `vim` / `gvim` (including `.exe` on Windows) in `_open_in_editor`.
  - Locate the bundled `vim/` directory next to the package (no-op when absent).
  - Resolve the invoking `toas` command list (`[resolved_argv0]` when it is a real `toas` executable, otherwise `[sys.executable, '-m', 'toas.cli']`).
  - Pass `--cmd` to prepend `vim/` to `&runtimepath` and set `g:toas_cmd`, plus `-c` to force-reload `vim/plugin/toas.vim` if the pre-loaded `g:toas_plugin_path` does not match.
- `pyproject.toml`:
  - Package `vim/plugin/toas.vim`, `vim/syntax/*.vim`, and `vim/after/syntax/*.vim` via `[tool.setuptools.data-files]` under `share/toas/vim/...` (excluding the `toas_stdio_contract.vim` prototype).
- Tests:
  - Unit tests in `tests/test_cli_session_files.py` covering Vim launch args, non-Vim editors (including `nvim`), missing `vim/` dir, wheel `sys.prefix/share/toas/vim` fallback, and Windows paths.
  - Real Vim verification test covering fresh load, force-reload when a different plugin is pre-loaded, and `g:toas_cmd` wiring.

## Status

- Implemented and verified (2026-12-19). Closed.
  - `tests/test_cli_session_files.py`: 31 passed, 100.00% coverage on `toas.cli_session_files` (includes real Vim force-reload test and wheel `data-files` fallback test).
  - `uv build --wheel`: verified all 4 `.vim` files land in `toas-0.1.0.data/data/share/toas/vim/{plugin,syntax,after/syntax}/`.
  - `tests/test_vim_reload_and_syntax.py`, `tests/test_vim_channel_folds.py`, `tests/test_vim_step_trailing_blank_line.py`: 3 passed.
  - `ruff check`, `mypy`, and `scripts/check_metrics.py`: passed.

Landed in `9b8a4eeb` and verified in the integrated `e3fe1dd7` full check (5,445 passed, nine skipped, 100% coverage; real Vim reload test included).

## Release Note

`toas edit` and `toas new --edit` now load the invoking installation’s bundled Vim plugin and route subsequent TOAS calls through that installation.
