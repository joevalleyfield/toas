Filed as: 261221-vim-python-toolset-and-inert-block-parity
FKA:
AKA: vim parity for python toolset and adaptive inert block_id fences
Legacy index:

keywords: surface, implementation, historical, usability, vim, syntax, native, python

Parent: `261220-separate-operator-llm-and-comms-views-for-staged-tool-calls`
Related: `260813-transcript-highlighting-design`; `261221-python-toolset-recovery-fidelity`

# Vim parity for Python toolset and adaptive inert block_id fences

## Intent

Give Vim operators full syntax highlighting and frontier tool-name detection when using `extraction.native_call_view = "python"` (`<lang> inert block_id=...` + `python exec toolset=...`) or Python toolset recovery (`python staged toolset=...` with adaptive backtick delimiters).

## Context

`extraction.native_call_view = "python"` (`2420f8c2`) and Python toolset recovery fidelity (`37611a48`) render staged native calls and recovery remainders using:
- `<lang> inert block_id=bN` fences (sized with adaptive backticks `>= 3` via `sized_backtick_fence`)
- `python exec toolset=<ns>` and `python staged toolset=<ns>` fences (sized with adaptive backticks `>= 3`)

Currently in Vim:
1. `vim/syntax/toas_transcript.vim` only delegates fixed-3-backtick `yaml`, `toml`, `inert`, and adaptive `json`/`json exec` fences (plus `kind=file` nested inside sectioned output). Adaptive-backtick `python exec toolset=...`, `python staged toolset=...`, `<lang> inert block_id=...`, and adaptive `yaml`/`toml`/`inert` fences fall back to plain `toasBacktickFence` (`contains=NONE`) with no syntax delegation or delimiter highlighting.
2. `vim/plugin/toas.vim` (`s:toas_extract_frontier_tool_name_from_lines`) only extracts frontier tool names from `yaml`, `json exec`, and `$ ...` shell lines, returning `''` for `python exec toolset=...` fences.

## Acceptance Criteria

1. `vim/syntax/toas_transcript.vim` delegates Python syntax and delimiter highlighting (`toasFenceDelimiter`) for `python exec toolset=...` and `python staged toolset=...` fences across adaptive backtick lengths (`>= 3`), including inside `toasTranscriptChannel`, while resetting cleanly at `## TOAS:<ROLE>` markers.
2. `vim/syntax/toas_transcript.vim` recognizes `<lang> inert block_id=...` fences across adaptive backtick lengths (`>= 3`), delegating recognized embedded syntaxes (`python`, `yaml`, `toml`, `json`, etc.) and using `toasFenceDelimiter` / `NONE` for unrecognized languages without premature closing on shorter inner backtick runs.
3. Adaptive `>= 3` backtick `yaml`, `toml`, and `inert` fences match with matching closing delimiter length (`\z1`).
4. `vim/plugin/toas.vim` (`s:toas_extract_frontier_tool_name_from_lines`) detects the active tool name from `python exec toolset=...` fences (both single-line and multiline, including adaptive backtick fences) while keeping `<lang> inert ...` and `python staged toolset=...` non-executable.
5. Vader (`tests/vim/transcript_syntax_probe.vader`) and Python/Vim plugin projection tests cover all new syntax and frontier detection cases, and full `./scripts/check.sh` passes.

## Resolution (2026-12-21)

Implemented full Vim syntax and frontier tool-name parity for `extraction.native_call_view = "python"` and Python toolset recovery:

- **[`vim/syntax/toas_transcript.vim`](../../vim/syntax/toas_transcript.vim)**:
  - Replaced hardcoded 3-backtick `yaml`, `toml`, `inert` regions and the separate `toasJsonFence` region with a unified adaptive (`\z(\`\{3,}\)` -> `\z1\`*[ \t]*$`) table defining both main-turn regions (with `## TOAS:<ROLE>` recovery reset) and `toasChannel*` channel-isolated regions (`contained containedin=toasTranscriptChannel`).
  - Added `toasPythonToolsetFence` / `toasChannelPythonToolsetFence` delegating `@toasPython` with `toasFenceDelimiter` for `python exec toolset=...` and `python staged toolset=...` (including `toolsets=...`).
  - Added `toasInertBlockFence` / `toasChannelInertBlockFence` (`contains=NONE`, `matchgroup=toasFenceDelimiter`) for `<lang> inert block_id=...` across unrecognized languages (`markdown`, `text`, `bash`, etc.), followed by language-delegating `toasInertBlock{Python,Yaml,Toml,Json}Fence` / `toasChannelInertBlock*Fence` variants.
- **[`vim/plugin/toas.vim`](../../vim/plugin/toas.vim)**:
  - Added `s:toas_parse_python_toolset_header` and updated `s:toas_extract_frontier_tool_name_from_lines` to recognize `python exec toolset=...` / `toolsets=...` (case-insensitive header verbs/keys, adaptive backticks `>= 3`) and extract the first `<ns>.<tool_name>(` call matching a declared toolset across single-line and multiline calls, taking the last active frontier intent.
  - Kept `python staged toolset=...` and `<lang> inert ...` (including `yaml inert block_id=...` and `json inert block_id=...`) non-executable as `'other'`.
  - Verified `vim/after/syntax/markdown.vim` and `s:toas_is_transcript_buffer()` require no changes.
- **Verification**:
  - Inspected live headless Vim `synstack` output on real `render_python_toolset_calls(..., extract_blocks=True)` and `staged=True` transcripts containing nested 3-backtick Markdown/code inside 4/5-backtick `inert block_id=` fences, `python exec toolset=toas`, unclosed turn recovery, and `## TOAS:CHANNEL` isolation.
  - Added Vader syntax tests to `tests/vim/transcript_syntax_probe.vader` and Vim plugin frontier tests to `tests/vim/vim_plugin_local_host_projection_cases.py` and `tests/test_vim_plugin_local_host_projection_cases.py`.
  - Targeted Vim suite (`test_vim_vader_unit.py`, `test_vim_reload_and_syntax.py`, `test_vim_plugin_local_host_projection_cases.py` with `TOAS_VADER_DIR`) passed: 71 passed.
  - All verification gates passed in the scratch workspace (5,520 passed, 9 skipped, 100.00% coverage across 36,083 statements, test timing gate OK, 17 acceptance tests, Ruff, mypy, workboard invariants, and design-metric ratchet); `tests/test_release_helpers.py::test_validate_all_releases_passes_on_real_repo` failed in the non-colocated `jj` scratch workspace solely because `git tag` requires `.git` (full `./scripts/check.sh` to be re-run in the colocated primary checkout on consolidation).

## Release Note

Vim transcript highlighting and frontier tool detection now support `python exec toolset=...`, `python staged toolset=...`, `<lang> inert block_id=...`, and adaptive backtick lengths (`>= 3`) for `yaml`, `toml`, `json`, and `inert` fences, keeping shorter nested backtick runs intact inside blocks and channels.
