Filed as: 261205-vim-syntax-and-folding-for-transcript-subchannels
FKA:
AKA: vim syntax and folding for transcript subchannels
Legacy index:

keywords: active, feature, subchannel, vim, syntax, folding

Parent: `261205-inline-transcript-subchannels`
Depends on: `261205-transcript-channel-block-parsing-and-rendering`

# Vim syntax and folding for transcript subchannels

## Intent

Extend vim/syntax/toas_transcript.vim and vim/plugin/toas.vim to highlight and fold ## TOAS:CHANNEL blocks and scoped ### TOAS:* headers.

## Context & Motivation

Supports **D1** in the editor by extending `vim/syntax/toas_transcript.vim` and `vim/plugin/toas.vim` alongside existing `## TOAS:THINKING` and `### RESULT` handling.

Exact regexes should match the final marker syntax landed in `261205-transcript-channel-block-parsing-and-rendering`.

## In Scope

- [ ] Highlight `## TOAS:CHANNEL ...`, `## /TOAS:CHANNEL`, and scoped `### TOAS:USER` / `### TOAS:ASSISTANT` headers in `vim/syntax/toas_transcript.vim`.
- [ ] Support folding/collapsing closed `## TOAS:CHANNEL ...` ... `## /TOAS:CHANNEL` blocks in `vim/plugin/toas.vim` (reusing existing transcript fold/highlight patterns).

## Out of Scope

- New Vim RPC commands or channel-creation keybindings unless needed after basic syntax/folding lands.

## Acceptance Criteria

1. `## TOAS:CHANNEL` blocks and scoped `### TOAS:*` turns highlight and fold cleanly in Vim without breaking existing `## TOAS:*` or `### RESULT` rules.
