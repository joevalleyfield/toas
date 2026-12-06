Filed as: 261205-vim-syntax-and-folding-for-transcript-subchannels
FKA:
AKA: vim syntax and folding for transcript subchannels
Legacy index:

keywords: surface, implementation, historical, usability, subchannel, vim, syntax, folding

Parent: `261205-inline-transcript-subchannels`
Depends on: `261205-transcript-channel-block-parsing-and-rendering`

# Vim syntax and folding for transcript subchannels

## Intent

Extend vim/syntax/toas_transcript.vim and vim/plugin/toas.vim to highlight and fold ## TOAS:CHANNEL blocks and scoped ### TOAS:* headers.

## Context & Motivation

Supports **D1** in the editor by extending `vim/syntax/toas_transcript.vim` and `vim/plugin/toas.vim` alongside existing `## TOAS:THINKING` and `### RESULT` handling.

Exact regexes should match the final marker syntax landed in `261205-transcript-channel-block-parsing-and-rendering`.

## In Scope

Claimed for the PM-engineering cycle on baseline `6bedee70`.

- [x] Highlight `## TOAS:CHANNEL ...`, `## /TOAS:CHANNEL`, and scoped `### TOAS:USER` / `### TOAS:ASSISTANT` headers in `vim/syntax/toas_transcript.vim`.
- [x] Support folding/collapsing closed `## TOAS:CHANNEL ...` ... `## /TOAS:CHANNEL` blocks in `vim/plugin/toas.vim` (reusing existing transcript fold/highlight patterns).

## Out of Scope

- New Vim RPC commands or channel-creation keybindings unless needed after basic syntax/folding lands.

## Acceptance Criteria

1. `## TOAS:CHANNEL` blocks and scoped `### TOAS:*` turns highlight and fold cleanly in Vim without breaking existing `## TOAS:*` or `### RESULT` rules.

## Completion evidence

`:ToasChannelFolds` enables local folding and transcript highlighting. Use
`zc` and `zo` for closed channels and `zx` after changing a closer. A draft
keeps its scoped highlighting while open; its lines stay outside the fold.

Verified with MacVim 9.2 in an isolated workspace based on `6bedee70`.
`tests/vim/channel_folds.vim` checks scoped headings, fold endpoints, adjacent
channels, fenced and projected-thinking lookalikes, YAML delegation, normal
main headings and RESULT display, closure and reopening, syntax reload, window
option scope, and unchanged transcript text. Direct Vim replay also passed the
existing syntax probe assertions. The PM fixture independently reported
closed ranges 4–21 and 22–25 and an unfolded draft.

`./scripts/check.sh` passed 4,375 tests with nine skips and 100% statement
coverage, plus 17 acceptance cases, Ruff, and mypy. Verified with a
loopback-capable isolated Python environment pointed at the scratch source.
