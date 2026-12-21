Filed as: 261221-vim-python-toolset-and-inert-block-parity
FKA:
AKA: vim parity for python toolset and adaptive inert block_id fences
Legacy index:

keywords: surface, implementation, active, usability, vim, syntax, native, python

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
