Filed as: 261223-support-vimr-in-toas-edit-and-toas-new-edit
FKA:
AKA: support vimr in toas edit and toas new --edit
Legacy index:

keywords: active, feature, vim, nvim, cli

Related: `261223-extend-editor-capability-to-neovim-via-extracted-transport-layer`

# Support VimR in toas edit and toas new --edit

## Intent

Recognize vimr as a Neovim editor in cli_session_files.py and inject --nvim and --cur-env ahead of bundled plugin and g:toas_cmd launch args

## Context & Motivation

VimR embeds Neovim (`has('nvim') == 1`), so `vim/autoload/toas/transport.vim` already handles VimR once the plugin is loaded. However, `src/toas/cli_session_files.py` only recognized `vim`, `gvim`, and `nvim`, so `TOAS_EDITOR=vimr` skipped bundled `runtimepath` and `g:toas_cmd` injection. In addition, the `vimr` CLI wrapper silently ignores Neovim flags like `--cmd` and `-c` unless `--nvim` is passed, and spawns the background `nvim` process without the invoking shell environment unless `--cur-env` is passed.

## In Scope

- [x] Recognize `vimr` in `_is_vim_editor()` in `src/toas/cli_session_files.py`.
- [x] Inject `--nvim` (if not already present) and `--cur-env` (if none of `--cur-env`, `-n`, `-s` are already present, respecting `vimr`'s mutually exclusive CLI group) ahead of `_vim_launch_args(...)`.
- [x] Add unit tests in `tests/test_cli_session_files.py` covering `vimr` recognition and flag injection cases.

## Out of Scope

- VimR-specific plugin transport changes (unnecessary because VimR embeds Neovim with `has('nvim') == 1`).

## Acceptance Criteria

1. `toas edit` and `toas new --edit` with `TOAS_EDITOR=vimr` inject `--nvim --cur-env --cmd ... -c ...` without duplicating user-supplied flags or conflicting with `-n`/`-s`.
2. Verified end-to-end with `TOAS_EDITOR="vimr --dry-run" uv run toas edit` and full `./scripts/check.sh`.
